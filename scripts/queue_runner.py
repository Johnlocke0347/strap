#!/usr/bin/env python3
"""Quota-aware, crash-resumable sequential trial queue runner using preflight & collect_results."""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import analyze as analyze_script  # noqa: E402
from scripts import collect_results as collect_script  # noqa: E402
from scripts import preflight as preflight_script  # noqa: E402

DEFAULT_ARMS: tuple[str, ...] = ("baseline", "validate", "validate_gate")
OPTIONAL_EXTRA_ARM: str = "validate_serve"


def resolve_arm_config(arm: str) -> tuple[str, str]:
    """Maps a queue arm label to `(harness_mode, validator_where)`."""
    mapping = {
        "baseline": ("baseline", "serve"),
        "validate": ("validate", "container"),
        "validate_gate": ("validate_gate", "container"),
        "validate_serve": ("validate", "serve"),
    }
    if arm not in mapping:
        raise ValueError(f"Unsupported queue arm {arm!r}; expected one of {tuple(mapping)}")
    return mapping[arm]
DEFAULT_TASK: str = "data-center-site-model"
DEFAULT_TRIALS_PER_ARM: int = 5
DEFAULT_MIN_FREE_REQUESTS: int = 40
DEFAULT_MIN_DAILY_TOKENS: int = 150_000
INFRA_BACKOFF_SECONDS: float = 15.0 * 60.0
INFRA_STATUSES: tuple[int, ...] = (402, 429, 503)


def utc_now() -> datetime.datetime:
    """Returns timezone-aware current UTC datetime."""
    return datetime.datetime.now(datetime.UTC)


def seconds_until_next_utc_midnight(now: datetime.datetime | None = None) -> float:
    """Computes positive seconds remaining until the next 00:00:00 UTC rollover."""
    cur = now or utc_now()
    if cur.tzinfo is None:
        cur = cur.replace(tzinfo=datetime.UTC)
    cur_utc = cur.astimezone(datetime.UTC)
    next_midnight = (cur_utc + datetime.timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return max(1.0, (next_midnight - cur_utc).total_seconds())


def build_interleaved_queue(
    arms: tuple[str, ...] = DEFAULT_ARMS,
    trials_per_arm: int = DEFAULT_TRIALS_PER_ARM,
    task: str = DEFAULT_TASK,
    *,
    validate_serve_trials: int | None = None,
) -> list[dict[str, Any]]:
    """Builds round-robin interleaved queue, always placing `validate_serve` LAST."""
    primary_arms = [a for a in arms if a != OPTIONAL_EXTRA_ARM]
    tail_arms = [a for a in arms if a == OPTIONAL_EXTRA_ARM]
    tail_count = trials_per_arm if validate_serve_trials is None else validate_serve_trials
    queue: list[dict[str, Any]] = []

    def _make_item(arm: str, run_id: int) -> dict[str, Any]:
        harness_mode, validator_where = resolve_arm_config(arm)
        return {
            "trial_id": f"{arm}__{task}__r{run_id}",
            "arm": arm,
            "harness_mode": harness_mode,
            "validator_where": validator_where,
            "run_id": run_id,
            "task": task,
            "status": "pending",
            "attempts": 0,
            "last_status": None,
            "last_error": None,
            "run_dir": None,
        }

    for run_id in range(1, trials_per_arm + 1):
        for arm in primary_arms:
            queue.append(_make_item(arm, run_id))
    for run_id in range(1, tail_count + 1):
        for arm in tail_arms:
            queue.append(_make_item(arm, run_id))
    return queue


def atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    """Writes JSON atomically via same-directory temp file + `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".queue_state_", suffix=".tmp", dir=str(path.parent))
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def append_jsonl(path: pathlib.Path, rows: list[dict[str, Any]]) -> None:
    """Appends one or more JSON dictionaries as JSONL lines."""
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


def load_or_init_state(
    state_path: pathlib.Path,
    *,
    arms: tuple[str, ...] = DEFAULT_ARMS,
    trials_per_arm: int = DEFAULT_TRIALS_PER_ARM,
    validate_serve_trials: int | None = None,
    task: str = DEFAULT_TASK,
    route_tier: str = "free",
    router: str = "openrouter",
    now_fn: Callable[[], datetime.datetime] = utc_now,
) -> dict[str, Any]:
    """Loads existing queue state (resetting interrupted `in_progress` items) or creates one."""
    if state_path.is_file():
        raw_state = json.loads(state_path.read_text(encoding="utf-8"))
        state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
        changed = False
        for item in state.get("queue", []):
            if item.get("status") == "in_progress":
                item["status"] = "pending"
                item["last_error"] = "interrupted_before_completion"
                changed = True
        if changed:
            state["updated_at"] = now_fn().isoformat()
            atomic_write_json(state_path, state)
        return state

    ts = now_fn().isoformat()
    state = {
        "created_at": ts,
        "updated_at": ts,
        "route_tier": route_tier,
        "router": router,
        "consecutive_infra_failures": 0,
        "queue": build_interleaved_queue(
            arms=arms,
            trials_per_arm=trials_per_arm,
            validate_serve_trials=validate_serve_trials,
            task=task,
        ),
    }
    atomic_write_json(state_path, state)
    return state


def default_preflight_check(
    route_tier: str,
    model_name: str,
    env_values: dict[str, str],
    *,
    min_free_requests: int = DEFAULT_MIN_FREE_REQUESTS,
) -> None:
    """Runs quota check (requiring >=40 on OpenRouter free) and single proxy completion probe."""
    if route_tier == "free":
        preflight_script.check_openrouter_key_quota(
            env_values.get("OPENROUTER_API_KEY", ""),
            min_free_requests=min_free_requests,
            route_tier="free",
            enforce_free_batch_min=True,
        )
    elif route_tier == "paid":
        preflight_script.check_openrouter_key_quota(
            env_values.get("OPENROUTER_API_KEY", ""),
            min_free_requests=min_free_requests,
            route_tier="paid",
            enforce_free_batch_min=False,
        )

    base_url = env_values.get("MODEL_PROXY_URL", "") or env_values.get("OPENAI_BASE_URL", "")
    api_key = env_values.get("MODEL_PROXY_KEY", "") or env_values.get("OPENAI_API_KEY", "")
    if not base_url or not api_key:
        raise preflight_script.PreflightError(
            "MODEL_PROXY_URL and MODEL_PROXY_KEY are required before launching a trial."
        )
    preflight_script.preflight_proxy_completion(base_url, api_key, model_name)


def _prepare_arm_clone(
    repo_root: pathlib.Path,
    arm: str,
    *,
    clone_root: pathlib.Path,
    router: str,
    route_tier: str,
    harness_mode: str,
    validator_where: str,
    exp_overrides: dict[str, str] | None = None,
) -> pathlib.Path:
    import re as _re

    arm_dir = clone_root / arm
    if (arm_dir / ".git").is_dir():
        return arm_dir
    clone_root.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "clone", "--quiet", str(repo_root), str(arm_dir)],
        check=True,
    )
    sub_path = arm_dir / "submission.yaml"
    txt = sub_path.read_text(encoding="utf-8")
    sub_name = f"ple-agent-harness-{arm.replace('_', '-')}"
    txt = txt.replace("name: ple-agent-harness", f"name: {sub_name}", 1)
    ov = exp_overrides or {}
    if ov.get("MODEL_API"):
        txt = _re.sub(
            r"^model_api:.*$", f"model_api: {ov['MODEL_API']}", txt, count=1, flags=_re.M
        )
    extra_lines: list[str] = [
        f'  HARNESS_MODE: "{harness_mode}"',
        f'  VALIDATOR_WHERE: "{validator_where}"',
        f'  HARNESS_ROUTER: "{router}"',
        f'  HARNESS_ROUTE_TIER: "{route_tier}"',
    ]
    for k in ("COMPACT_AT_TOKENS", "MAX_OUTPUT_TOKENS", "MAX_TURNS", "REASONING_EFFORT"):
        val = ov.get(k)
        if not val:
            continue
        if _re.search(rf"^  {k}:", txt, flags=_re.M):
            txt = _re.sub(rf"^  {k}:.*$", f'  {k}: "{val}"', txt, count=1, flags=_re.M)
        else:
            extra_lines.append(f'  {k}: "{val}"')
    txt = txt.replace('  HARNESS_MODE: "baseline"', "\n".join(extra_lines), 1)
    sub_path.write_text(txt, encoding="utf-8", newline="\n")
    subprocess.run(["git", "-C", str(arm_dir), "add", "submission.yaml"], check=True)
    subprocess.run(
        ["git", "-C", str(arm_dir), "commit", "-q", "-m", f"Queue arm {arm}"],
        check=True,
    )
    return arm_dir


def default_live_trial_executor(
    item: dict[str, Any],
    state_dir: pathlib.Path,
    env_values: dict[str, str],
    *,
    ple_kit_dir: pathlib.Path,
    repo_root: pathlib.Path,
    env_file: pathlib.Path | None,
    router: str,
    route_tier: str,
    validator_where: str,
    exp_overrides: dict[str, str] | None = None,
) -> pathlib.Path:
    """Runs one single PLE Harbor trial sequentially via `eval/run.py`."""
    arm = str(item["arm"])
    trial_id = str(item["trial_id"])
    task = str(item["task"])
    harness_mode, resolved_where = resolve_arm_config(arm)
    arm_validator_where = (
        resolved_where
        if arm in ("baseline", "validate", "validate_gate", "validate_serve")
        else validator_where
    )
    state_dir = state_dir.resolve()
    arm_dir = _prepare_arm_clone(
        repo_root,
        arm,
        clone_root=state_dir / "arm_clones",
        router=router,
        route_tier=route_tier,
        harness_mode=harness_mode,
        validator_where=arm_validator_where,
        exp_overrides=exp_overrides,
    )
    out_dir = state_dir / "runs" / trial_id
    out_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "uv",
        "run",
        "python",
        "eval/run.py",
        str(arm_dir),
        "--tasks",
        task,
        "--attempts",
        "1",
        "--no-export",
        "--out",
        str(out_dir),
    ]
    if env_file is not None:
        cmd.extend(["--env-file", str(env_file)])

    run_env = {**os.environ, **env_values}
    run_env.pop("VIRTUAL_ENV", None)
    subprocess.run(cmd, cwd=str(ple_kit_dir), env=run_env, check=False)
    return out_dir


def run_queue(
    state_dir: pathlib.Path,
    *,
    arms: tuple[str, ...] = DEFAULT_ARMS,
    trials_per_arm: int = DEFAULT_TRIALS_PER_ARM,
    validate_serve_trials: int | None = None,
    task: str = DEFAULT_TASK,
    route_tier: str = "free",
    router: str = "openrouter",
    preflight_fn: Callable[[dict[str, Any]], None] | None = None,
    daily_budget_fn: Callable[[], dict[str, Any]] | None = None,
    min_daily_tokens: int = DEFAULT_MIN_DAILY_TOKENS,
    trial_fn: Callable[[dict[str, Any]], pathlib.Path] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], datetime.datetime] = utc_now,
    max_sleep_cycles: int | None = None,
) -> dict[str, Any]:
    """Processes pending trials one at a time with preflight gating and quota/429 backoff."""
    state_path = state_dir / "queue_state.json"
    attempts_path = state_dir / "attempts.jsonl"
    trials_path = state_dir / "trials.jsonl"

    state = load_or_init_state(
        state_path,
        arms=arms,
        trials_per_arm=trials_per_arm,
        validate_serve_trials=validate_serve_trials,
        task=task,
        route_tier=route_tier,
        router=router,
        now_fn=now_fn,
    )
    sleep_cycles = 0

    while True:
        pending = [it for it in state["queue"] if it["status"] == "pending"]
        if not pending:
            break
        item = pending[0]
        item["status"] = "in_progress"
        item["attempts"] = int(item.get("attempts") or 0) + 1
        state["updated_at"] = now_fn().isoformat()
        atomic_write_json(state_path, state)

        infra_status: int | None = None
        infra_reason: str | None = None
        rows: list[dict[str, Any]] = []
        run_dir: pathlib.Path | None = None
        daily_before: int | None = None
        daily_after: int | None = None

        if daily_budget_fn is not None:
            try:
                budget_before = daily_budget_fn()
                state["last_daily_budget"] = budget_before
                raw_rem = budget_before.get("daily_tokens_remaining")
                daily_before = int(raw_rem) if raw_rem is not None else None
                if daily_before is not None and daily_before < min_daily_tokens:
                    item["status"] = "pending"
                    item["last_status"] = None
                    item["last_error"] = (
                        f"daily_tokens_remaining={daily_before} < {min_daily_tokens}"
                    )
                    reset_sec = budget_before.get("reset_tokens_day_sec")
                    wait_sec = (
                        float(reset_sec)
                        if isinstance(reset_sec, (int, float)) and reset_sec > 0
                        else seconds_until_next_utc_midnight(now_fn())
                    )
                    append_jsonl(
                        attempts_path,
                        [
                            {
                                "ts_utc": now_fn().isoformat(),
                                "trial_id": item["trial_id"],
                                "arm": item["arm"],
                                "run_id": item["run_id"],
                                "attempt": item["attempts"],
                                "outcome": "daily_budget_sleep",
                                "daily_tokens_remaining_before": daily_before,
                                "sleep_sec": round(wait_sec, 1),
                                "headers": budget_before.get("headers") or {},
                            }
                        ],
                    )
                    state["updated_at"] = now_fn().isoformat()
                    atomic_write_json(state_path, state)
                    sleep_cycles += 1
                    if max_sleep_cycles is not None and sleep_cycles > max_sleep_cycles:
                        break
                    sleep_fn(wait_sec)
                    continue
            except preflight_script.PreflightError as exc:
                infra_status = exc.status_code
                infra_reason = str(exc)

        if infra_reason is None:
            try:
                if preflight_fn is not None:
                    preflight_fn(item)
            except preflight_script.PreflightError as exc:
                infra_status = exc.status_code
                infra_reason = str(exc)

        if infra_reason is None:
            if trial_fn is None:
                raise RuntimeError("trial_fn is required when preflight passes.")
            run_dir = trial_fn(item)
            rows = collect_script.collect_rows(str(run_dir), str(item["arm"]))
            infra_rows = [r for r in rows if r.get("infra_error")]
            if infra_rows:
                first_infra = infra_rows[0]
                raw_st = first_infra.get("infra_error_status")
                infra_status = int(raw_st) if isinstance(raw_st, int) else 429
                infra_reason = str(
                    first_infra.get("infra_error_detail") or f"trial infra_error {infra_status}"
                )
            elif not rows:
                infra_status = 503
                infra_reason = f"no metrics.json produced under {run_dir}"

        if infra_reason is not None:
            # Do NOT immediately retry: reset to pending and back off.
            item["status"] = "pending"
            item["last_status"] = infra_status
            item["last_error"] = infra_reason[:300]
            state["consecutive_infra_failures"] = int(
                state.get("consecutive_infra_failures") or 0
            ) + 1
            consec = state["consecutive_infra_failures"]
            if consec >= 3:
                wait_sec = seconds_until_next_utc_midnight(now_fn())
                backoff_kind = "utc_midnight"
            else:
                wait_sec = INFRA_BACKOFF_SECONDS
                backoff_kind = "15min"

            append_jsonl(
                attempts_path,
                [
                    {
                        "ts_utc": now_fn().isoformat(),
                        "trial_id": item["trial_id"],
                        "arm": item["arm"],
                        "run_id": item["run_id"],
                        "attempt": item["attempts"],
                        "outcome": "infra_backoff",
                        "backoff_kind": backoff_kind,
                        "status_code": infra_status,
                        "consecutive_infra_failures": consec,
                        "sleep_sec": wait_sec,
                        "detail": infra_reason[:300],
                    }
                ],
            )
            state["updated_at"] = now_fn().isoformat()
            atomic_write_json(state_path, state)

            sleep_cycles += 1
            if max_sleep_cycles is not None and sleep_cycles > max_sleep_cycles:
                break
            sleep_fn(wait_sec)
            if consec >= 3:
                state["consecutive_infra_failures"] = 0
                state["updated_at"] = now_fn().isoformat()
                atomic_write_json(state_path, state)
            continue

        if daily_budget_fn is not None:
            try:
                budget_after = daily_budget_fn()
                state["last_daily_budget"] = budget_after
                raw_after = budget_after.get("daily_tokens_remaining")
                daily_after = int(raw_after) if raw_after is not None else None
            except preflight_script.PreflightError:
                daily_after = None

        # Completed without infra error.
        state["consecutive_infra_failures"] = 0
        item["status"] = "completed"
        item["last_status"] = 200
        item["last_error"] = None
        item["run_dir"] = str(run_dir)
        item["daily_tokens_remaining_before"] = daily_before
        item["daily_tokens_remaining_after"] = daily_after
        append_jsonl(trials_path, rows)
        append_jsonl(
            attempts_path,
            [
                {
                    "ts_utc": now_fn().isoformat(),
                    "trial_id": item["trial_id"],
                    "arm": item["arm"],
                    "run_id": item["run_id"],
                    "attempt": item["attempts"],
                    "outcome": "completed",
                    "status_code": 200,
                    "consecutive_infra_failures": 0,
                    "sleep_sec": 0.0,
                    "daily_tokens_remaining_before": daily_before,
                    "daily_tokens_remaining_after": daily_after,
                    "run_dir": str(run_dir),
                }
            ],
        )
        state["updated_at"] = now_fn().isoformat()
        atomic_write_json(state_path, state)

    return state


def run_dry_run_mock(
    state_dir: pathlib.Path,
    *,
    trials_per_arm: int = 1,
    arms: tuple[str, ...] = DEFAULT_ARMS,
    task: str = DEFAULT_TASK,
) -> dict[str, Any]:
    """Exercises queue + real harness subprocesses against local MockOpenAIServer (0 API calls)."""
    from eval.mock_env import (
        MockEvaluator,
        MockOpenAIServer,
        MockResponseSpec,
        start_harness_subprocess,
    )

    mock_runs_dir = state_dir / "mock_runs"

    async def _run_one_mock(item: dict[str, Any]) -> pathlib.Path:
        trial_id = str(item["trial_id"])
        arm = str(item["arm"])
        tdir = mock_runs_dir / trial_id
        workdir = tdir / "workdir"
        agent_dir = tdir / "agent"
        verifier_dir = tdir / "verifier"
        workdir.mkdir(parents=True, exist_ok=True)
        agent_dir.mkdir(parents=True, exist_ok=True)
        verifier_dir.mkdir(parents=True, exist_ok=True)

        harness_mode, validator_where = resolve_arm_config(arm)

        def responder(_req: dict[str, Any], idx: int) -> MockResponseSpec:
            if idx == 0:
                return MockResponseSpec(
                    tool_calls=[{"name": "bash", "arguments": '{"command":"echo dry-run"}'}],
                    finish_reason="tool_calls",
                )
            return MockResponseSpec(text=f"Mock complete for {arm}.", finish_reason="stop")

        async with MockOpenAIServer(responder) as oai:
            async with start_harness_subprocess(
                REPO_ROOT,
                model_name="gpt-oss-120b",
                base_url=oai.base_url,
                extra_env={
                    "HARNESS_MODE": harness_mode,
                    "VALIDATOR_WHERE": validator_where,
                    "MAX_TURNS": "8",
                    "HARNESS_ROUTER": "mock",
                    "HARNESS_ROUTE_TIER": "free",
                },
            ) as (ws_url, _):
                outcome = await MockEvaluator().run_session(
                    ws_url,
                    instruction="Write a short engineering summary.",
                    workdir=workdir,
                )

        (agent_dir / f"{arm}.txt").write_text("\n".join(outcome.logs) + "\n", encoding="utf-8")
        (verifier_dir / "metrics.json").write_text(
            json.dumps(
                {
                    "combined_score": 1.0 if outcome.ended_type == "done" else 0.0,
                    "valid": 1.0 if outcome.ended_type == "done" else 0.0,
                    "verdict": "FEASIBLE" if outcome.ended_type == "done" else "ERROR",
                    "gate_errors": [],
                }
            ),
            encoding="utf-8",
        )
        return tdir

    return run_queue(
        state_dir,
        arms=arms,
        trials_per_arm=trials_per_arm,
        task=task,
        route_tier="free",
        router="mock",
        preflight_fn=lambda _item: None,
        trial_fn=lambda item: asyncio.run(_run_one_mock(item)),
        sleep_fn=lambda _sec: None,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for quota-aware interleaved queue runner."""
    ap = argparse.ArgumentParser(description="Persistent interleaved queue runner.")
    ap.add_argument("--state-dir", default="logs/phase2-gate-exp")
    ap.add_argument("--arms", default="baseline,validate,validate_gate")
    ap.add_argument(
        "--include-validate-serve",
        action="store_true",
        help="Append optional `validate_serve` (VALIDATOR_WHERE=serve) arm at the end of queue.",
    )
    ap.add_argument("--trials-per-arm", type=int, default=DEFAULT_TRIALS_PER_ARM)
    ap.add_argument("--validate-serve-trials", type=int, default=None)
    ap.add_argument("--task", default=DEFAULT_TASK)
    ap.add_argument("--model", default="gpt-oss-120b")
    ap.add_argument(
        "--route-tier",
        choices=("free", "paid", "free-aistudio", "free-cerebras"),
        default="free",
    )
    ap.add_argument("--validator-where", choices=("serve", "container"), default="container")
    ap.add_argument("--min-free-requests", type=int, default=DEFAULT_MIN_FREE_REQUESTS)
    ap.add_argument("--min-daily-tokens", type=int, default=DEFAULT_MIN_DAILY_TOKENS)
    ap.add_argument("--env-file", default="/tmp/ple-pinned-proxy.env")
    ap.add_argument("--exp-env-file", default="", help="Optional experiment override env file")
    ap.add_argument("--ple-kit-dir", default="/home/vscode/ple-workspace/ple")
    ap.add_argument("--dry-run-mock", action="store_true", help="Run against local mock server")
    ap.add_argument("--execute", action="store_true", help="Run live Harbor trials")
    args = ap.parse_args(argv)

    state_dir = pathlib.Path(args.state_dir).resolve()
    arm_list = [a.strip() for a in args.arms.split(",") if a.strip()]
    if args.include_validate_serve and OPTIONAL_EXTRA_ARM not in arm_list:
        arm_list.append(OPTIONAL_EXTRA_ARM)
    arms = tuple(arm_list)

    if args.dry_run_mock:
        state = run_dry_run_mock(
            state_dir,
            trials_per_arm=args.trials_per_arm,
            arms=arms,
            task=args.task,
        )
        completed = sum(1 for q in state["queue"] if q["status"] == "completed")
        print(f"DRY_RUN_MOCK completed={completed}/{len(state['queue'])} state_dir={state_dir}")
        trials_file = state_dir / "trials.jsonl"
        if trials_file.is_file():
            print(analyze_script.analyze_files([str(trials_file)]))
        return 0

    if not args.execute:
        print(
            "Pass --dry-run-mock for offline mock verification or --execute to run live trials.",
            file=sys.stderr,
        )
        return 2

    env_file = pathlib.Path(args.env_file) if args.env_file else None
    env_values = {
        **preflight_script.parse_env_file(pathlib.Path.home() / ".env"),
        **preflight_script.parse_env_file(REPO_ROOT / ".env"),
        **os.environ,
        **preflight_script.parse_env_file(env_file),
    }
    if args.route_tier == "free-aistudio":
        router = "google-direct"
    elif args.route_tier == "free-cerebras":
        router = "cerebras"
    else:
        router = "openrouter"

    exp_env_path = pathlib.Path(args.exp_env_file) if args.exp_env_file else None
    exp_overrides = preflight_script.parse_env_file(exp_env_path) if exp_env_path else {}
    daily_fn: Callable[[], dict[str, Any]] | None = None
    if args.route_tier == "free-cerebras":
        def _check_daily() -> dict[str, Any]:
            return preflight_script.check_cerebras_rate_limits(
                env_values.get("CEREBRAS_API_KEY", ""),
                model=args.model,
                min_daily_tokens=args.min_daily_tokens,
                enforce_min=False,
            )

        daily_fn = _check_daily

    state = run_queue(
        state_dir,
        arms=arms,
        trials_per_arm=args.trials_per_arm,
        validate_serve_trials=args.validate_serve_trials,
        task=args.task,
        route_tier=args.route_tier,
        router=router,
        preflight_fn=lambda _it: default_preflight_check(
            args.route_tier,
            args.model,
            env_values,
            min_free_requests=args.min_free_requests,
        ),
        daily_budget_fn=daily_fn,
        min_daily_tokens=args.min_daily_tokens,
        trial_fn=lambda it: default_live_trial_executor(
            it,
            state_dir,
            env_values,
            ple_kit_dir=pathlib.Path(args.ple_kit_dir),
            repo_root=REPO_ROOT,
            env_file=env_file,
            router=router,
            route_tier=args.route_tier,
            validator_where=args.validator_where,
            exp_overrides=exp_overrides,
        ),
    )
    completed = sum(1 for q in state["queue"] if q["status"] == "completed")
    print(f"QUEUE_DONE completed={completed}/{len(state['queue'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
