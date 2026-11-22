#!/usr/bin/env python3
"""OpenRouter key quota gate and proxy single-completion preflight checks."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
from typing import Any

INFRA_STATUSES = (402, 429, 503)


class PreflightError(RuntimeError):
    """Raised when quota or proxy preflight fails."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def parse_env_file(path: pathlib.Path | None) -> dict[str, str]:
    """Parses simple `KEY=VALUE` lines from an optional env file."""
    if path is None or not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _http_json(
    url: str,
    headers: dict[str, str],
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout_sec: float = 15.0,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), json.loads(body)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"raw": raw[:300]}
        return int(exc.code), parsed if isinstance(parsed, dict) else {"raw": str(parsed)}
    except OSError as exc:
        raise PreflightError(f"Network error contacting {url}: {exc}") from exc


def check_openrouter_key_quota(
    api_key: str | None = None,
    *,
    min_free_requests: int = 60,
    route_tier: str = "free",
    enforce_free_batch_min: bool = True,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Queries OpenRouter `/api/v1/key` and enforces free-tier minimum request budget."""
    raw = api_key if api_key is not None else os.environ.get("OPENROUTER_API_KEY", "")
    resolved = raw.strip()
    if not resolved:
        raise PreflightError("OPENROUTER_API_KEY is missing; cannot verify OpenRouter quota.")

    status, payload = _http_json(
        "https://openrouter.ai/api/v1/key",
        {"Authorization": f"Bearer {resolved}"},
        method="GET",
        timeout_sec=timeout_sec,
    )
    if status != 200:
        raise PreflightError(
            f"OpenRouter /api/v1/key failed with HTTP {status}: {str(payload)[:250]}",
            status_code=status,
        )

    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        raise PreflightError(f"Unexpected OpenRouter /api/v1/key response: {payload}")

    is_free = bool(data.get("is_free_tier"))
    limit_remaining = data.get("limit_remaining")
    free_daily = data.get("free_model_daily_requests")
    free_dict = free_daily if isinstance(free_daily, dict) else {}
    remaining = free_dict.get("remaining")
    used = free_dict.get("used")
    limit = free_dict.get("limit")

    summary = {
        "is_free_tier": is_free,
        "limit": data.get("limit"),
        "limit_remaining": limit_remaining,
        "free_model_daily_requests": {
            "used": used,
            "limit": limit,
            "remaining": remaining,
        },
        "usage": data.get("usage"),
        "usage_daily": data.get("usage_daily"),
    }
    print(f"OPENROUTER_KEY_STATUS: {json.dumps(summary)}", flush=True)

    if enforce_free_batch_min and (route_tier == "free" or (is_free and route_tier != "paid")):
        if not isinstance(remaining, int) or remaining < min_free_requests:
            raise PreflightError(
                f"Refusing free-tier batch: free_model_daily_requests.remaining={remaining} "
                f"< required {min_free_requests} (used={used}, limit={limit})."
            )
    return summary



def check_cerebras_rate_limits(
    api_key: str,
    *,
    model: str = "gpt-oss-120b",
    min_daily_tokens: int = 150_000,
    enforce_min: bool = False,
    api_base: str = "https://api.cerebras.ai/v1",
    timeout_sec: int = 30,
) -> dict[str, Any]:
    """Probes Cerebras directly (`max_tokens=1`) and parses all `x-ratelimit-*` headers."""
    cleaned = api_key.strip()
    if not cleaned:
        raise PreflightError("CEREBRAS_API_KEY is missing for Cerebras rate-limit probe.")
    url = api_base.rstrip("/") + "/chat/completions"
    payload = json.dumps(
        {
            "model": model,
            "max_tokens": 1,
            "messages": [{"role": "user", "content": "Hi"}],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {cleaned}",
            "Content-Type": "application/json",
            "User-Agent": "strap-preflight/1.0",
        },
        method="POST",
    )
    status = 0
    raw_headers: dict[str, str] = {}
    body_text = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            status = int(resp.status)
            raw_headers = {k.lower(): v for k, v in resp.headers.items()}
            body_text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        raw_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        body_text = exc.read().decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        raise PreflightError(f"Cerebras rate-limit probe failed: {exc}") from exc

    rl_headers = {
        k: v
        for k, v in sorted(raw_headers.items())
        if k.startswith("x-ratelimit-") or k == "retry-after"
    }

    def _int_hdr(name: str) -> int | None:
        raw = rl_headers.get(name)
        if raw is None:
            return None
        try:
            return int(float(raw.strip()))
        except ValueError:
            return None

    def _float_hdr(name: str) -> float | None:
        raw = rl_headers.get(name)
        if raw is None:
            return None
        try:
            return float(raw.strip())
        except ValueError:
            return None

    rem_day = _int_hdr("x-ratelimit-remaining-tokens-day")
    lim_day = _int_hdr("x-ratelimit-limit-tokens-day")
    rem_req_day = _int_hdr("x-ratelimit-remaining-requests-day")
    rem_min = _int_hdr("x-ratelimit-remaining-tokens-minute")
    reset_day = _float_hdr("x-ratelimit-reset-tokens-day")
    print(
        f"CEREBRAS_RATELIMIT http={status} remaining_tokens_day={rem_day} "
        f"limit_tokens_day={lim_day} remaining_requests_day={rem_req_day} "
        f"remaining_tokens_minute={rem_min}"
    )
    info: dict[str, Any] = {
        "http_status": status,
        "daily_tokens_remaining": rem_day,
        "daily_tokens_limit": lim_day,
        "daily_requests_remaining": rem_req_day,
        "minute_tokens_remaining": rem_min,
        "reset_tokens_day_sec": reset_day,
        "headers": rl_headers,
    }
    if status in (402, 429, 503):
        raise PreflightError(
            f"Cerebras probe HTTP {status}: {body_text[:200]}", status_code=status
        )
    if status >= 400:
        raise PreflightError(
            f"Cerebras probe HTTP {status}: {body_text[:200]}", status_code=status
        )
    if enforce_min and rem_day is not None and rem_day < min_daily_tokens:
        raise PreflightError(
            f"Cerebras daily tokens remaining ({rem_day}) < required {min_daily_tokens}.",
            status_code=None,
        )
    return info


def preflight_proxy_completion(
    base_url: str,
    api_key: str,
    model: str,
    *,
    timeout_sec: float = 45.0,
) -> dict[str, Any]:
    """Sends one tiny chat completion through the proxy and returns the response model string."""
    base = base_url.rstrip("/")
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply OK"}],
        "max_tokens": 8,
    }
    status, body = _http_json(
        url, headers, method="POST", payload=payload, timeout_sec=timeout_sec
    )
    if status != 200:
        tag = "INFRA_ERROR " if status in INFRA_STATUSES else ""
        raise PreflightError(
            f"{tag}Proxy preflight failed with HTTP {status}: {str(body)[:300]}",
            status_code=status,
        )
    returned_model = body.get("model")
    if not isinstance(returned_model, str) or not returned_model.strip():
        raise PreflightError(f"Proxy preflight response missing 'model': {str(body)[:250]}")
    print(
        f"PREFLIGHT_OK requested_model={model} returned_model={returned_model!r}",
        flush=True,
    )
    return {"requested_model": model, "returned_model": returned_model, "status": status}


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for OpenRouter quota and proxy preflight verification."""
    ap = argparse.ArgumentParser(description="Preflight quota & proxy model verification.")
    ap.add_argument("--env-file", default="", help="Optional env file path")
    ap.add_argument("--check-quota", action="store_true", help="Query OpenRouter /api/v1/key")
    ap.add_argument("--check-proxy", action="store_true", help="Send one tiny proxy completion")
    ap.add_argument("--all", action="store_true", help="Run both quota and proxy checks")
    ap.add_argument(
        "--check-cerebras-limits",
        action="store_true",
        help="Print Cerebras x-ratelimit-* headers",
    )
    ap.add_argument("--model", default="gpt-oss-120b", help="Model name sent to proxy")
    ap.add_argument(
        "--route-tier",
        choices=("free", "paid", "free-aistudio", "free-cerebras"),
        default="free",
    )
    ap.add_argument("--min-free-requests", type=int, default=60)
    ap.add_argument(
        "--smoke",
        action="store_true",
        help="Smoke mode: print OpenRouter quota without enforcing >=60 free requests.",
    )
    args = ap.parse_args(argv)

    env_path = pathlib.Path(args.env_file) if args.env_file else None
    env_values = {
        **parse_env_file(pathlib.Path.home() / ".env"),
        **os.environ,
        **parse_env_file(env_path),
    }
    run_quota = args.check_quota or args.all
    run_proxy = args.check_proxy or args.all
    if not run_quota and not run_proxy:
        run_quota = True
        run_proxy = True

    try:
        if run_quota and args.route_tier in ("free", "paid"):
            check_openrouter_key_quota(
                env_values.get("OPENROUTER_API_KEY", ""),
                min_free_requests=args.min_free_requests,
                route_tier=args.route_tier,
                enforce_free_batch_min=not args.smoke,
            )
        if args.check_cerebras_limits:
            info = check_cerebras_rate_limits(
                env_values.get("CEREBRAS_API_KEY", ""), model=args.model
            )
            for k, v in info["headers"].items():
                print(f"  {k}: {v}")
        if run_proxy:
            base_url = (
                env_values.get("MODEL_PROXY_URL", "")
                or env_values.get("OPENAI_BASE_URL", "")
            )
            api_key = (
                env_values.get("MODEL_PROXY_KEY", "")
                or env_values.get("OPENAI_API_KEY", "")
            )
            if not base_url or not api_key:
                raise PreflightError(
                    "MODEL_PROXY_URL and MODEL_PROXY_KEY are required for --check-proxy."
                )
            preflight_proxy_completion(base_url, api_key, args.model)
    except PreflightError as exc:
        print(f"PREFLIGHT_ABORT: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
