"""Unified offline mock and PLE dev-set evaluation runner."""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from typing import Any

import yaml

from eval.logging_utils import (
    TrialRecord,
    aggregate_trials,
    append_trial_jsonl,
    format_summary_markdown,
    write_experiment_summary,
)
from eval.mock_env import run_mock_round
from eval.pricing import ModelPricing, estimate_cost_usd, load_pricing
from eval.splits import select_split
from eval.verifier_parser import parse_ple_run_dir
from scripts.preflight import (
    PreflightError,
    check_openrouter_key_quota,
    preflight_proxy_completion,
)

DEFAULT_MAX_COST_USD = 5.0
EXIT_BUDGET_EXCEEDED = 3


def _git_head_short(repo_root: pathlib.Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--short", "HEAD"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=True,
        )
        return proc.stdout.strip() or "uncommitted"
    except (OSError, subprocess.CalledProcessError):
        return "uncommitted"


def _read_submission_meta(entry_dir: pathlib.Path) -> tuple[str, str, str]:
    sub_path = entry_dir / "submission.yaml"
    data = yaml.safe_load(sub_path.read_text(encoding="utf-8"))
    name = str(data.get("name") or "ple-agent-harness")
    model_api = str(data.get("model_api") or "")
    env_cfg = data.get("env") if isinstance(data.get("env"), dict) else {}
    harness_mode = str(env_cfg.get("HARNESS_MODE") or "baseline")
    return name, model_api, harness_mode


def _parse_env_file(path: pathlib.Path | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if path is None or not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip("'\"")
    return out


def detect_ple_kit_dir(
    entry_dir: pathlib.Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    candidate_roots: Sequence[pathlib.Path] | None = None,
) -> pathlib.Path:
    """Resolves PLE kit path from `PLE_KIT_DIR`, Codespaces/VM locations, or `../ple-kit`."""
    env_map = os.environ if env is None else env
    override = env_map.get("PLE_KIT_DIR", "").strip()
    if override:
        return pathlib.Path(override).expanduser().resolve()

    if candidate_roots is not None:
        candidates = [pathlib.Path(p).expanduser().resolve() for p in candidate_roots]
    else:
        parent = (
            entry_dir.expanduser().resolve().parent
            if entry_dir is not None
            else pathlib.Path(__file__).resolve().parents[2]
        )
        candidates = [
            pathlib.Path("/workspaces/ple-kit"),
            pathlib.Path.home() / "ple-workspace" / "ple",
            parent / "ple-kit",
        ]

    for cand in candidates:
        resolved = cand.expanduser().resolve()
        if resolved.is_dir():
            return resolved
    return candidates[-1].expanduser().resolve()


def _ple_subprocess_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copies `base_env` with `VIRTUAL_ENV` stripped so `uv run` uses the PLE kit venv."""
    env_dict = dict(os.environ if base_env is None else base_env)
    env_dict.pop("VIRTUAL_ENV", None)
    return env_dict


def _is_within_dir(path: pathlib.Path, root: pathlib.Path) -> bool:
    """Returns True if `path` equals or lies inside `root`."""
    resolved_path = path.expanduser().resolve()
    resolved_root = root.expanduser().resolve()
    return resolved_path == resolved_root or resolved_root in resolved_path.parents


def resolve_ple_run_out_root(
    out_dir: pathlib.Path,
    entry_dir: pathlib.Path,
    *,
    env: Mapping[str, str] | None = None,
) -> pathlib.Path:
    """Returns an `eval/run.py` `--out` root guaranteed to stay outside `entry_dir`."""
    resolved_entry = entry_dir.expanduser().resolve()
    resolved_out = out_dir.expanduser().resolve()
    if not _is_within_dir(resolved_out, resolved_entry):
        return resolved_out

    env_map = os.environ if env is None else env
    env_override = env_map.get("PLE_RUN_OUT_DIR", "").strip()
    if env_override:
        cand = pathlib.Path(env_override).expanduser().resolve()
        if not _is_within_dir(cand, resolved_entry):
            return cand

    home_cache = (pathlib.Path.home() / ".cache" / "plebench" / "runs").resolve()
    if not _is_within_dir(home_cache, resolved_entry):
        return home_cache
    return (pathlib.Path(tempfile.gettempdir()) / "plebench-runs").resolve()


def _validate_entry_spec(ple_kit_dir: pathlib.Path, entry_dir: pathlib.Path) -> int:
    """Validates submission.yaml using official kit CLI (POSIX) or kit.spec (Windows)."""
    if sys.platform != "win32" and (ple_kit_dir / "kit" / "__main__.py").is_file():
        validate_cmd = [
            "uv",
            "run",
            "--project",
            str(ple_kit_dir),
            "python",
            "-m",
            "kit",
            "validate",
            str(entry_dir),
        ]
        v_proc = subprocess.run(
            validate_cmd,
            cwd=str(ple_kit_dir),
            env=_ple_subprocess_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        print(v_proc.stdout.strip())
        return int(v_proc.returncode)
    if (ple_kit_dir / "kit" / "spec.py").is_file():
        sys.path.insert(0, str(ple_kit_dir))
        try:
            from kit import spec  # type: ignore[import-not-found]

            sub = spec.load(entry_dir)
            print(
                f"ok (kit.spec): {sub.name}, {sub.model.api} "
                f"(full `kit validate` CLI requires POSIX/WSL2 due to fcntl)"
            )
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"submission.yaml validation failed: {exc}", file=sys.stderr)
            return 1
        finally:
            if str(ple_kit_dir) in sys.path:
                sys.path.remove(str(ple_kit_dir))
    return 0


def _ple_preflight_issues(
    ple_kit_dir: pathlib.Path,
    model_api: str,
    env_values: dict[str, str],
) -> list[str]:
    issues: list[str] = []
    if not (ple_kit_dir / "eval" / "run.py").is_file():
        issues.append(f"PLE kit not found at {ple_kit_dir} (missing eval/run.py)")
    if shutil.which("docker") is None:
        issues.append("docker CLI not found (eval/run.py requires Linux/WSL2 Docker)")
    if shutil.which("harbor") is None:
        issues.append(
            "harbor CLI not found (install via: uv tool install harbor==0.20.0 --with websockets)"
        )
    if not (env_values.get("HF_TOKEN") or env_values.get("HUGGING_FACE_HUB_TOKEN")):
        issues.append(
            "HF_TOKEN not set (needed to download gated google/physical-engineerings-last-exam)"
        )
    if model_api.startswith("google-cloud/"):
        if not (env_values.get("MODEL_PROXY_URL") and env_values.get("MODEL_PROXY_KEY")):
            issues.append(
                "MODEL_PROXY_URL and MODEL_PROXY_KEY not set (needed for google-cloud/<id> proxy)"
            )
    return issues


def format_run_cost_line(
    run_idx: int,
    total_runs: int,
    records: list[TrialRecord],
    *,
    cumulative_cost_usd: float,
    max_cost_usd: float,
) -> str:
    """Formats a single-line per-run cost and token usage summary for stdout."""
    run_cost = sum(float(r.cost_usd or 0.0) for r in records)
    in_tok = sum(r.input_tokens for r in records)
    cache_tok = sum(r.cache_read_tokens for r in records)
    out_tok = sum(r.output_tokens for r in records)
    return (
        f"[cost] run {run_idx}/{total_runs}: "
        f"run=${run_cost:.6f} cumulative=${cumulative_cost_usd:.6f} / cap=${max_cost_usd:.2f} "
        f"(in={in_tok}, cache={cache_tok}, out={out_tok})"
    )


def estimate_results_json_cost(
    results_json_path: pathlib.Path,
    *,
    default_model: str,
    pricing: dict[str, ModelPricing],
) -> float:
    """Reads partial or completed `results.json` and returns estimated USD cost."""
    try:
        raw = json.loads(results_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return 0.0
    if not isinstance(raw, dict):
        return 0.0
    model_name = str(raw.get("model") or default_model)
    tasks = raw.get("tasks")
    if not isinstance(tasks, list):
        return 0.0
    total = 0.0
    for item in tasks:
        if not isinstance(item, dict):
            continue
        tokens = item.get("tokens")
        if not isinstance(tokens, dict):
            continue
        in_tok = int(tokens.get("input") or 0)
        cache_tok = int(tokens.get("cache") or 0)
        out_tok = int(tokens.get("output") or 0)
        cost, _ = estimate_cost_usd(
            model_name,
            in_tok,
            out_tok,
            cache_tok,
            pricing=pricing,
        )
        if cost is not None:
            total += cost
    return round(total, 6)


def _terminate_subprocess_gracefully(proc: subprocess.Popen[Any]) -> None:
    """Stops a running subprocess, avoiding SIGINT console-group broadcast on Windows."""
    if proc.poll() is not None:
        return
    try:
        if os.name != "nt":
            proc.send_signal(signal.SIGINT)
        else:
            proc.terminate()
        proc.wait(timeout=10.0)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=5.0)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        try:
            proc.kill()
            proc.wait(timeout=5.0)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _run_ple_subprocess_with_budget(
    cmd: list[str],
    *,
    cwd: pathlib.Path,
    run_out: pathlib.Path,
    default_model: str,
    pricing: dict[str, ModelPricing],
    spent_so_far_usd: float,
    max_cost_usd: float,
    poll_sec: float = 5.0,
    env: Mapping[str, str] | None = None,
) -> tuple[int, bool, float]:
    """Runs `eval/run.py` while polling `results.json` against `max_cost_usd`."""
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=_ple_subprocess_env(env))
    results_path = run_out / "results.json"
    try:
        while True:
            try:
                returncode = proc.wait(timeout=poll_sec)
                run_est_cost = estimate_results_json_cost(
                    results_path,
                    default_model=default_model,
                    pricing=pricing,
                )
                exceeded = (spent_so_far_usd + run_est_cost) > max_cost_usd
                return (returncode, exceeded, run_est_cost)
            except subprocess.TimeoutExpired:
                run_est_cost = estimate_results_json_cost(
                    results_path,
                    default_model=default_model,
                    pricing=pricing,
                )
                if (spent_so_far_usd + run_est_cost) > max_cost_usd:
                    _terminate_subprocess_gracefully(proc)
                    rc = proc.returncode if proc.returncode is not None else EXIT_BUDGET_EXCEEDED
                    return (rc, True, run_est_cost)
    except KeyboardInterrupt:
        _terminate_subprocess_gracefully(proc)
        raise


def _run_ple_mode(args: argparse.Namespace, repo_root: pathlib.Path) -> int:
    entry_dir = pathlib.Path(args.entry).expanduser().resolve()
    ple_kit_dir = (
        pathlib.Path(args.ple_kit_dir).expanduser().resolve()
        if args.ple_kit_dir
        else detect_ple_kit_dir(entry_dir)
    )
    _name, model_api, harness_mode = _read_submission_meta(entry_dir)
    pricing = load_pricing(pathlib.Path(args.pricing_file) if args.pricing_file else None)
    git_commit = _git_head_short(repo_root)

    if args.tasks:
        tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    else:
        tasks = select_split(args.split)

    env_file = pathlib.Path(args.env_file).expanduser().resolve() if args.env_file else None
    env_values = {**os.environ, **_parse_env_file(env_file)}
    issues = _ple_preflight_issues(ple_kit_dir, model_api, env_values)

    v_rc = _validate_entry_spec(ple_kit_dir, entry_dir)
    if v_rc != 0:
        return v_rc

    out_dir_resolved = pathlib.Path(args.out_dir).expanduser().resolve()
    log_dir = out_dir_resolved / args.experiment_id
    ple_out_root = resolve_ple_run_out_root(out_dir_resolved, entry_dir)
    planned_cmds: list[list[str]] = []
    for run_idx in range(1, args.runs + 1):
        run_out = ple_out_root / args.experiment_id / f"ple_run_{run_idx}"
        cmd = [
            "uv",
            "run",
            "python",
            "eval/run.py",
            str(entry_dir),
            "--tasks",
            ",".join(tasks),
            "--out",
            str(run_out),
        ]
        if env_file is not None:
            cmd.extend(["--env-file", str(env_file)])
        if not (args.export_final and run_idx == args.runs):
            cmd.append("--no-export")
        if args.rebuild and run_idx == 1:
            cmd.append("--rebuild")
        planned_cmds.append(cmd)

    if args.dry_run:
        print(
            f"[dry-run] entry={entry_dir} ple_kit_dir={ple_kit_dir} "
            f"ple_out_root={ple_out_root} model={model_api} mode={harness_mode} "
            f"split={args.split} tasks={len(tasks)} runs={args.runs} "
            f"max_cost_usd=${args.max_cost_usd:.2f}"
        )
        for idx, cmd in enumerate(planned_cmds, 1):
            print(f"[dry-run] run {idx}: {' '.join(shlex.quote(c) for c in cmd)}")
        if issues:
            print("[dry-run] pre-flight blockers (see OPEN_QUESTIONS.md):")
            for item in issues:
                print(f"  - {item}")
        else:
            print("[dry-run] all pre-flight checks satisfied.")
        return 0

    if issues:
        print(
            "Cannot run live PLE dev eval on this host; missing prerequisites:",
            file=sys.stderr,
        )
        for item in issues:
            print(f"  - {item}", file=sys.stderr)
        print(
            "Resolve the blockers in OPEN_QUESTIONS.md or pass --dry-run / --mode mock.",
            file=sys.stderr,
        )
        return 2

    skip_preflight = bool(getattr(args, "skip_preflight", False))
    route_tier = str(getattr(args, "route_tier", "free"))
    min_free_requests = int(getattr(args, "min_free_requests", 60))
    if (
        not skip_preflight
        and route_tier in ("free", "paid")
        and env_values.get("OPENROUTER_API_KEY")
    ):
        try:
            check_openrouter_key_quota(
                env_values["OPENROUTER_API_KEY"],
                min_free_requests=min_free_requests,
                route_tier=route_tier,
                enforce_free_batch_min=True,
            )
        except PreflightError as exc:
            print(f"PREFLIGHT_ABORT: {exc}", file=sys.stderr)
            return 2

    all_records: list[TrialRecord] = []
    cumulative_cost_usd = 0.0
    budget_exceeded = False
    for run_idx, cmd in enumerate(planned_cmds, 1):
        if (
            not skip_preflight
            and model_api.startswith("google-cloud/")
            and env_values.get("MODEL_PROXY_URL")
            and env_values.get("MODEL_PROXY_KEY")
        ):
            proxy_model = model_api.split("/", 1)[1]
            try:
                preflight_proxy_completion(
                    env_values["MODEL_PROXY_URL"],
                    env_values["MODEL_PROXY_KEY"],
                    proxy_model,
                )
            except PreflightError as exc:
                print(
                    f"PREFLIGHT_ABORT before run {run_idx}: {exc}",
                    file=sys.stderr,
                )
                return 2
        if cumulative_cost_usd > args.max_cost_usd:
            budget_exceeded = True
            print(
                f"ABORT: Cumulative estimated cost ${cumulative_cost_usd:.6f} exceeded cap "
                f"${args.max_cost_usd:.2f} before run {run_idx}.",
                file=sys.stderr,
            )
            break
        print(
            f"=== Starting PLE run {run_idx}/{args.runs} ({len(tasks)} tasks) ===",
            flush=True,
        )
        run_out = pathlib.Path(cmd[cmd.index("--out") + 1])
        returncode, exceeded, run_est_cost = _run_ple_subprocess_with_budget(
            cmd,
            cwd=ple_kit_dir,
            run_out=run_out,
            default_model=model_api,
            pricing=pricing,
            spent_so_far_usd=cumulative_cost_usd,
            max_cost_usd=args.max_cost_usd,
            poll_sec=args.budget_poll_sec,
        )
        if returncode != 0 and not exceeded:
            print(
                f"eval/run.py exited with status {returncode} on run {run_idx}",
                file=sys.stderr,
            )
        if (run_out / "results.json").is_file():
            records = parse_ple_run_dir(
                run_out,
                experiment_id=args.experiment_id,
                phase=args.phase,
                harness_mode=harness_mode,
                git_commit=git_commit,
                run_idx=run_idx,
                pricing=pricing,
            )
            for rec in records:
                append_trial_jsonl(log_dir, rec)
            all_records.extend(records)
            run_cost = sum(float(r.cost_usd or 0.0) for r in records)
            cumulative_cost_usd = round(cumulative_cost_usd + run_cost, 6)
            print(
                format_run_cost_line(
                    run_idx,
                    args.runs,
                    records,
                    cumulative_cost_usd=cumulative_cost_usd,
                    max_cost_usd=args.max_cost_usd,
                ),
                flush=True,
            )
        else:
            cumulative_cost_usd = round(cumulative_cost_usd + run_est_cost, 6)
            print(
                f"[cost] run {run_idx}/{args.runs}: run=${run_est_cost:.6f} "
                f"cumulative=${cumulative_cost_usd:.6f} / cap=${args.max_cost_usd:.2f} "
                "(no results.json)",
                flush=True,
            )

        if exceeded or cumulative_cost_usd > args.max_cost_usd:
            budget_exceeded = True
            print(
                f"ABORT: Estimated cost ${cumulative_cost_usd:.6f} exceeded cap "
                f"${args.max_cost_usd:.2f} during run {run_idx}.",
                file=sys.stderr,
            )
            break

    if all_records:
        json_path, md_path = write_experiment_summary(log_dir, all_records)
        print(format_summary_markdown(aggregate_trials(all_records)))
        print(f"Logs written to {json_path} and {md_path}")
        print(f"Raw PLE run outputs written under {ple_out_root / args.experiment_id}")
    elif not budget_exceeded:
        print("No trial results were produced.", file=sys.stderr)
        return 1

    return EXIT_BUDGET_EXCEEDED if budget_exceeded else 0


def build_arg_parser() -> argparse.ArgumentParser:
    """Constructs CLI argument parser for `python -m eval.runner`."""
    default_id = f"eval-{datetime.datetime.now(datetime.UTC).strftime('%Y%m%d-%H%M%S')}"
    ap = argparse.ArgumentParser(
        description="Run offline mock or official PLE harness evaluations."
    )
    ap.add_argument(
        "--mode",
        choices=("mock", "ple"),
        default="mock",
        help="Execution mode: 'mock' (offline testbed) or 'ple' (official Harbor kit).",
    )
    ap.add_argument(
        "--runs",
        type=int,
        default=3,
        help="Number of repeated runs per task (default: 3).",
    )
    ap.add_argument(
        "--split",
        choices=("dev_tune", "held_out", "all"),
        default="dev_tune",
        help="Dev task split when --mode ple is used without --tasks.",
    )
    ap.add_argument("--tasks", default="", help="Optional comma-separated list of task IDs.")
    ap.add_argument("--entry", default=".", help="Path to submission entry directory.")
    ap.add_argument(
        "--ple-kit-dir",
        default="",
        help=(
            "Path to cloned google-research/ple directory "
            "(auto-detects PLE_KIT_DIR, /workspaces/ple-kit, ~/ple-workspace/ple, ../ple-kit)."
        ),
    )
    ap.add_argument(
        "--env-file",
        default="",
        help="Optional env file for MODEL_PROXY_* / HF_TOKEN.",
    )
    ap.add_argument(
        "--pricing-file",
        default="",
        help="Optional JSON override for token pricing.",
    )
    ap.add_argument(
        "--experiment-id",
        default=default_id,
        help="Experiment identifier under logs/.",
    )
    ap.add_argument(
        "--phase",
        default="phase1-baseline",
        help="Phase label recorded in logs.",
    )
    ap.add_argument(
        "--out-dir",
        default="logs",
        help="Root log directory (default: logs).",
    )
    ap.add_argument("--rebuild", action="store_true", help="Pass --rebuild on first PLE run.")
    ap.add_argument(
        "--export-final",
        action="store_true",
        help="Allow final PLE run to export artifacts/ into entry (default keeps --no-export).",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate entry & print planned PLE run commands without calling Docker or APIs.",
    )
    ap.add_argument(
        "--max-cost-usd",
        type=float,
        default=DEFAULT_MAX_COST_USD,
        help="Abort evaluation if cumulative estimated cost exceeds this USD cap (default: 5.0).",
    )
    ap.add_argument(
        "--budget-poll-sec",
        type=float,
        default=5.0,
        help="Seconds between live PLE results.json budget watchdog checks (default: 5.0).",
    )
    ap.add_argument(
        "--route-tier",
        choices=("free", "paid", "free-aistudio", "free-cerebras"),
        default="free",
        help="OpenRouter routing tier for quota preflight (default: free).",
    )
    ap.add_argument(
        "--min-free-requests",
        type=int,
        default=60,
        help="Minimum remaining OpenRouter free daily requests for a batch (default: 60).",
    )
    ap.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Skip live OpenRouter quota / proxy completion preflight.",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_arg_parser().parse_args(argv)
    if args.runs < 1:
        print("--runs must be >= 1", file=sys.stderr)
        return 2
    if args.max_cost_usd <= 0:
        print("--max-cost-usd must be > 0", file=sys.stderr)
        return 2
    if args.budget_poll_sec <= 0:
        print("--budget-poll-sec must be > 0", file=sys.stderr)
        return 2

    repo_root = pathlib.Path(args.entry).resolve()
    if args.mode == "ple":
        return _run_ple_mode(args, repo_root)

    task_ids = [t.strip() for t in args.tasks.split(",") if t.strip()] if args.tasks else None
    git_commit = _git_head_short(repo_root)
    pricing = load_pricing(pathlib.Path(args.pricing_file) if args.pricing_file else None)
    log_dir = pathlib.Path(args.out_dir).resolve() / args.experiment_id
    all_records: list[TrialRecord] = []
    cumulative_cost_usd = 0.0
    budget_exceeded = False

    for run_idx in range(1, args.runs + 1):
        round_records, run_cost_usd, exceeded = asyncio.run(
            run_mock_round(
                repo_root,
                task_ids=task_ids,
                run_idx=run_idx,
                experiment_id=args.experiment_id,
                phase=args.phase,
                git_commit=git_commit,
                pricing=pricing,
                max_cost_usd=args.max_cost_usd,
                spent_so_far_usd=cumulative_cost_usd,
                on_record=lambda rec: append_trial_jsonl(log_dir, rec),
            )
        )
        all_records.extend(round_records)
        cumulative_cost_usd = round(cumulative_cost_usd + run_cost_usd, 6)
        print(
            format_run_cost_line(
                run_idx,
                args.runs,
                round_records,
                cumulative_cost_usd=cumulative_cost_usd,
                max_cost_usd=args.max_cost_usd,
            ),
            flush=True,
        )
        if exceeded or cumulative_cost_usd > args.max_cost_usd:
            budget_exceeded = True
            print(
                f"ABORT: Estimated cost ${cumulative_cost_usd:.6f} exceeded cap "
                f"${args.max_cost_usd:.2f} during mock run {run_idx}.",
                file=sys.stderr,
            )
            break

    if all_records:
        json_path, md_path = write_experiment_summary(log_dir, all_records)
        print(format_summary_markdown(aggregate_trials(all_records)))
        print(f"Logs written to {json_path} and {md_path}")
    return EXIT_BUDGET_EXCEEDED if budget_exceeded else 0


if __name__ == "__main__":
    raise SystemExit(main())
