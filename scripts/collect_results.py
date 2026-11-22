#!/usr/bin/env python3
"""collect_results.py - read verifier & telemetry outputs straight from trial dirs.

  python collect_results.py RUNS_DIR --arm baseline --out trials.jsonl [--append]

Finds every metrics.json under RUNS_DIR (verifier output), one row per trial,
merges sibling agent/[TELEMETRY_SUMMARY] + Harbor result.json telemetry,
and records routing provenance and INFRA_ERROR metadata.
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
from typing import Any

TELEMETRY_PREFIX = "[TELEMETRY_SUMMARY] "
DEFAULT_FLASH_RATES = (0.30, 0.03, 2.50)  # (input, cache_read, output) per 1M tokens
DEFAULT_GEMMA_RATES = (0.10, 0.01, 0.40)  # Google/Vertex provisional gemma-4-26b rates
OPENROUTER_PAID_GEMMA_RATES = (0.0675, 0.0375, 0.225)  # OpenRouter google/gemma-4-26b-a4b-it
DEFAULT_GPT_OSS_120B_RATES = (0.15, 0.015, 0.60)  # Provisional gpt-oss-120b reference rates
INFRA_LOG_RE = re.compile(r"INFRA_ERROR status=(\d+)|Error code: (402|429|503)\b")


def _parse_trial_telemetry(trial_dir: str) -> tuple[dict[str, Any], int | None]:
    parsed: dict[str, Any] = {}
    fallback_infra_status: int | None = None
    for txt in sorted(glob.glob(os.path.join(trial_dir, "agent", "*.txt"))):
        try:
            with open(txt, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = INFRA_LOG_RE.search(line)
                    if m and fallback_infra_status is None:
                        code = m.group(1) or m.group(2)
                        if code and code.isdigit():
                            fallback_infra_status = int(code)
                    idx = line.find(TELEMETRY_PREFIX)
                    if idx == -1:
                        continue
                    try:
                        obj = json.loads(line[idx + len(TELEMETRY_PREFIX) :].strip())
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        parsed = obj
        except OSError:
            continue
    return parsed, fallback_infra_status


def _parse_harbor_result(trial_dir: str) -> dict[str, Any]:
    rpath = os.path.join(trial_dir, "result.json")
    if not os.path.isfile(rpath):
        return {}
    try:
        with open(rpath, encoding="utf-8", errors="replace") as fh:
            raw = json.load(fh)
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _elapsed_sec(started: str | None, finished: str | None) -> float | None:
    if not started or not finished:
        return None
    try:
        t0 = datetime.datetime.fromisoformat(started.replace("Z", "+00:00"))
        t1 = datetime.datetime.fromisoformat(finished.replace("Z", "+00:00"))
        return round(max(0.0, (t1 - t0).total_seconds()), 3)
    except ValueError:
        return None


def _rates_for_model(
    model: str | None,
    *,
    router: str = "unknown",
    route_tier: str = "unknown",
) -> tuple[float, float, float]:
    if route_tier.startswith("free"):
        return (0.0, 0.0, 0.0)
    if "gpt-oss" in (model or "").lower():
        return DEFAULT_GPT_OSS_120B_RATES
    if "gemma" in (model or "").lower():
        if router == "openrouter" and route_tier == "paid":
            return OPENROUTER_PAID_GEMMA_RATES
        return DEFAULT_GEMMA_RATES
    return DEFAULT_FLASH_RATES


def _estimate_cost(
    in_tok: int,
    cache_tok: int,
    out_tok: int,
    model: str | None = None,
    *,
    router: str = "unknown",
    route_tier: str = "unknown",
) -> float:
    uncached = max(0, in_tok - min(in_tok, cache_tok))
    r_in, r_cache, r_out = _rates_for_model(model, router=router, route_tier=route_tier)
    return round(
        (uncached * r_in + min(in_tok, cache_tok) * r_cache + out_tok * r_out) / 1_000_000.0,
        6,
    )


def collect_rows(runs_dir: str, arm: str) -> list[dict[str, Any]]:
    """Collects per-trial rows from verifier + harness telemetry under `runs_dir`."""
    rows: list[dict[str, Any]] = []
    pattern = os.path.join(runs_dir, "**", "metrics.json")
    for mp in sorted(glob.glob(pattern, recursive=True)):
        try:
            with open(mp, encoding="utf-8", errors="replace") as fh:
                m = json.load(fh)
        except Exception as e:  # noqa: BLE001
            rows.append({"arm": arm, "path": mp, "error": f"unreadable: {e}"})
            continue

        trial_dir = os.path.dirname(os.path.dirname(mp))
        telem, fallback_infra_status = _parse_trial_telemetry(trial_dir)
        harbor_res = _parse_harbor_result(trial_dir)
        raw_ar = harbor_res.get("agent_result")
        agent_res: dict[str, Any] = raw_ar if isinstance(raw_ar, dict) else {}

        raw_in = telem.get("input_tokens")
        in_tok = int(raw_in if raw_in is not None else (agent_res.get("n_input_tokens") or 0))
        raw_cache = telem.get("cache_read_tokens")
        cache_tok = int(
            raw_cache if raw_cache is not None else (agent_res.get("n_cache_tokens") or 0)
        )
        raw_out = telem.get("output_tokens")
        out_tok = int(raw_out if raw_out is not None else (agent_res.get("n_output_tokens") or 0))

        wall = telem.get("wall_time_sec")
        if wall is None:
            raw_ae = harbor_res.get("agent_execution")
            ae: dict[str, Any] = raw_ae if isinstance(raw_ae, dict) else {}
            wall = _elapsed_sec(ae.get("started_at"), ae.get("finished_at"))

        gates = m.get("gate_errors") or []
        model_requested = telem.get("model_requested") or telem.get("model")
        model_returned = telem.get("model_returned") or telem.get("response_model")
        router = str(telem.get("router") or "unknown")
        route_tier = str(telem.get("route_tier") or "unknown")
        telem_infra = bool(telem.get("infra_error"))
        infra_status = telem.get("infra_error_status")
        if not telem_infra and fallback_infra_status is not None:
            telem_infra = True
            infra_status = fallback_infra_status
        model_for_cost = model_returned if isinstance(model_returned, str) else (
            model_requested if isinstance(model_requested, str) else None
        )

        rows.append(
            {
                "arm": arm,
                "path": os.path.dirname(mp),
                "score": m.get("combined_score"),
                "valid": m.get("valid"),
                "verdict": m.get("verdict"),
                "gate_errors": gates,
                "gate_pass": bool(m.get("valid") and float(m.get("valid")) > 0),
                "model_requested": model_requested,
                "model_returned": model_returned,
                "response_models_seen": telem.get("response_models_seen") or [],
                "router": router,
                "route_tier": route_tier,
                "validator_where": telem.get("validator_where"),
                "compact_at_tokens": telem.get("compact_at_tokens"),
                "max_output_tokens": telem.get("max_output_tokens"),
                "max_turns": telem.get("max_turns"),
                "reasoning_effort": telem.get("reasoning_effort"),
                "infra_error": telem_infra,
                "infra_error_status": infra_status,
                "infra_error_detail": telem.get("infra_error_detail"),
                "finish_reason": telem.get("finish_reason"),
                "validate_ifc_calls": int(telem.get("validate_ifc_calls") or 0),
                "repair_attempts": int(telem.get("repair_attempts") or 0),
                "input_tokens": in_tok,
                "cache_read_tokens": cache_tok,
                "output_tokens": out_tok,
                "wall_time_sec": wall,
                "tool_calls_total": telem.get("tool_calls_total"),
                "turns": telem.get("turns"),
                "cost_est_usd": _estimate_cost(
                    in_tok,
                    cache_tok,
                    out_tok,
                    model=model_for_cost,
                    router=router,
                    route_tier=route_tier,
                ),
            }
        )
    return rows


def main() -> None:
    """CLI entrypoint."""
    ap = argparse.ArgumentParser()
    ap.add_argument("runs_dir")
    ap.add_argument("--arm", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--append", action="store_true")
    a = ap.parse_args()

    rows = collect_rows(a.runs_dir, a.arm)
    infra_n = sum(1 for r in rows if r.get("infra_error"))
    with open(a.out, "a" if a.append else "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(f"{len(rows)} trial(s) ({infra_n} infra_error) -> {a.out}")


if __name__ == "__main__":
    main()
