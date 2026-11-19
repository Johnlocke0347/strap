"""Unified offline mock and PLE dev-set evaluation runner."""

from __future__ import annotations

import argparse
import asyncio
import datetime
import os
import pathlib
import shlex
import shutil
import subprocess
import sys

import yaml

from eval.logging_utils import (
    TrialRecord,
    aggregate_trials,
    append_trial_jsonl,
    format_summary_markdown,
    write_experiment_summary,
)
from eval.mock_env import run_mock_suite
from eval.pricing import load_pricing
from eval.splits import select_split
from eval.verifier_parser import parse_ple_run_dir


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
            validate_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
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


def _run_ple_mode(args: argparse.Namespace, repo_root: pathlib.Path) -> int:
    entry_dir = pathlib.Path(args.entry).resolve()
    ple_kit_dir = pathlib.Path(args.ple_kit_dir).resolve()
    _name, model_api, harness_mode = _read_submission_meta(entry_dir)
    pricing = load_pricing(pathlib.Path(args.pricing_file) if args.pricing_file else None)
    git_commit = _git_head_short(repo_root)

    if args.tasks:
        tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    else:
        tasks = select_split(args.split)

    env_file = pathlib.Path(args.env_file).resolve() if args.env_file else None
    env_values = {**os.environ, **_parse_env_file(env_file)}
    issues = _ple_preflight_issues(ple_kit_dir, model_api, env_values)

    v_rc = _validate_entry_spec(ple_kit_dir, entry_dir)
    if v_rc != 0:
        return v_rc

    log_dir = pathlib.Path(args.out_dir).resolve() / args.experiment_id
    planned_cmds: list[list[str]] = []
    for run_idx in range(1, args.runs + 1):
        run_out = log_dir / f"ple_run_{run_idx}"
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
            f"[dry-run] entry={entry_dir} model={model_api} mode={harness_mode} "
            f"split={args.split} tasks={len(tasks)} runs={args.runs}"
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

    all_records: list[TrialRecord] = []
    for run_idx, cmd in enumerate(planned_cmds, 1):
        print(
            f"=== Starting PLE run {run_idx}/{args.runs} ({len(tasks)} tasks) ===",
            flush=True,
        )
        proc = subprocess.run(cmd, cwd=str(ple_kit_dir))
        if proc.returncode != 0:
            print(
                f"eval/run.py exited with status {proc.returncode} on run {run_idx}",
                file=sys.stderr,
            )
        run_out = pathlib.Path(cmd[cmd.index("--out") + 1])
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

    if not all_records:
        print("No trial results were produced.", file=sys.stderr)
        return 1

    json_path, md_path = write_experiment_summary(log_dir, all_records)
    print(format_summary_markdown(aggregate_trials(all_records)))
    print(f"Logs written to {json_path} and {md_path}")
    return 0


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
        default=str(pathlib.Path(__file__).resolve().parents[2] / "ple-kit"),
        help="Path to cloned google-research/ple directory.",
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
    return ap


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_arg_parser().parse_args(argv)
    if args.runs < 1:
        print("--runs must be >= 1", file=sys.stderr)
        return 2

    repo_root = pathlib.Path(args.entry).resolve()
    if args.mode == "ple":
        return _run_ple_mode(args, repo_root)

    task_ids = [t.strip() for t in args.tasks.split(",") if t.strip()] if args.tasks else None
    git_commit = _git_head_short(repo_root)
    records = asyncio.run(
        run_mock_suite(
            repo_root,
            task_ids=task_ids,
            runs=args.runs,
            experiment_id=args.experiment_id,
            phase=args.phase,
            git_commit=git_commit,
        )
    )
    log_dir = pathlib.Path(args.out_dir).resolve() / args.experiment_id
    for rec in records:
        append_trial_jsonl(log_dir, rec)
    json_path, md_path = write_experiment_summary(log_dir, records)
    print(format_summary_markdown(aggregate_trials(records)))
    print(f"Logs written to {json_path} and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
