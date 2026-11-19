"""Structured per-trial logging, split-aware aggregation, and report formatting."""

from __future__ import annotations

import dataclasses
import datetime
import json
import math
import pathlib
import statistics
from typing import Any


@dataclasses.dataclass
class TrialRecord:
    """Single task trial record logged across baseline and later harness phases."""

    experiment_id: str
    phase: str
    harness_mode: str
    git_commit: str
    model_api: str
    task_id: str
    split: str
    run_idx: int
    timestamp_utc: str
    score: float
    reward: float | None
    measured: bool
    status: str
    gate_pass: bool | None
    input_tokens: int
    cache_read_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float | None
    cost_is_estimated: bool
    wall_time_sec: float | None
    tool_calls_total: int | None
    tool_calls_by_name: dict[str, int] = dataclasses.field(default_factory=dict)
    turns: int | None = None
    compactions: int | None = None
    retries: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serializes record into a JSON-compatible dict."""
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrialRecord:
        """Deserializes a `TrialRecord` from a dict parsed from JSONL."""
        return cls(
            experiment_id=str(data["experiment_id"]),
            phase=str(data["phase"]),
            harness_mode=str(data["harness_mode"]),
            git_commit=str(data["git_commit"]),
            model_api=str(data["model_api"]),
            task_id=str(data["task_id"]),
            split=str(data["split"]),
            run_idx=int(data["run_idx"]),
            timestamp_utc=str(data["timestamp_utc"]),
            score=float(data["score"]),
            reward=None if data.get("reward") is None else float(data["reward"]),
            measured=bool(data["measured"]),
            status=str(data["status"]),
            gate_pass=data.get("gate_pass"),
            input_tokens=int(data.get("input_tokens") or 0),
            cache_read_tokens=int(data.get("cache_read_tokens") or 0),
            output_tokens=int(data.get("output_tokens") or 0),
            total_tokens=int(data.get("total_tokens") or 0),
            cost_usd=None if data.get("cost_usd") is None else float(data["cost_usd"]),
            cost_is_estimated=bool(data.get("cost_is_estimated", True)),
            wall_time_sec=(
                None if data.get("wall_time_sec") is None else float(data["wall_time_sec"])
            ),
            tool_calls_total=(
                None if data.get("tool_calls_total") is None else int(data["tool_calls_total"])
            ),
            tool_calls_by_name={
                str(k): int(v) for k, v in (data.get("tool_calls_by_name") or {}).items()
            },
            turns=None if data.get("turns") is None else int(data["turns"]),
            compactions=None if data.get("compactions") is None else int(data["compactions"]),
            retries=None if data.get("retries") is None else int(data["retries"]),
        )


def utc_now_iso() -> str:
    """Returns current UTC ISO-8601 timestamp string."""
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def append_trial_jsonl(log_dir: pathlib.Path, record: TrialRecord) -> pathlib.Path:
    """Appends `record` to `log_dir / 'trials.jsonl'`."""
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "trials.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record.to_dict(), sort_keys=True) + "\n")
    return path


def load_trials_jsonl(path: pathlib.Path) -> list[TrialRecord]:
    """Loads `TrialRecord` objects from a JSONL file."""
    records: list[TrialRecord] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped:
            records.append(TrialRecord.from_dict(json.loads(stripped)))
    return records


def _mean_opt(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 6)


def _aggregate_subset(records: list[TrialRecord]) -> dict[str, Any]:
    """Aggregates metrics across trials, computing run-level mean & std over tasks."""
    if not records:
        return {
            "n_tasks": 0,
            "n_trials": 0,
            "runs_per_task": 0,
            "mean_score": 0.0,
            "std_across_runs": None,
            "gate_measured_count": 0,
            "gate_pass_rate": None,
            "mean_input_tokens": 0.0,
            "mean_cache_read_tokens": 0.0,
            "mean_output_tokens": 0.0,
            "mean_total_tokens": 0.0,
            "mean_cost_usd": None,
            "total_cost_usd": None,
            "cost_is_estimated": True,
            "mean_wall_time_sec": None,
            "mean_tool_calls": None,
            "per_task": {},
        }

    by_task: dict[str, list[TrialRecord]] = {}
    by_run: dict[int, list[TrialRecord]] = {}
    for rec in records:
        by_task.setdefault(rec.task_id, []).append(rec)
        by_run.setdefault(rec.run_idx, []).append(rec)

    per_task: dict[str, dict[str, Any]] = {}
    task_mean_scores: list[float] = []
    for tid in sorted(by_task):
        t_recs = sorted(by_task[tid], key=lambda r: r.run_idx)
        scores = [r.score for r in t_recs]
        gates = [r.gate_pass for r in t_recs if r.gate_pass is not None]
        costs = [r.cost_usd for r in t_recs if r.cost_usd is not None]
        times = [r.wall_time_sec for r in t_recs if r.wall_time_sec is not None]
        tcalls = [float(r.tool_calls_total) for r in t_recs if r.tool_calls_total is not None]
        mean_task_score = sum(scores) / len(scores)
        task_mean_scores.append(mean_task_score)
        per_task[tid] = {
            "split": t_recs[0].split,
            "runs": len(t_recs),
            "mean_score": round(mean_task_score, 6),
            "min_score": round(min(scores), 6),
            "max_score": round(max(scores), 6),
            "std_score": round(statistics.stdev(scores), 6) if len(scores) > 1 else 0.0,
            "gate_passes": sum(1 for g in gates if g),
            "gate_measured": len(gates),
            "gate_pass_rate": round(sum(1 for g in gates if g) / len(gates), 6) if gates else None,
            "mean_total_tokens": round(sum(r.total_tokens for r in t_recs) / len(t_recs), 2),
            "mean_cost_usd": _mean_opt(costs),
            "mean_wall_time_sec": _mean_opt(times),
            "mean_tool_calls": _mean_opt(tcalls),
        }

    run_means = [
        sum(r.score for r in recs) / len(recs)
        for _, recs in sorted(by_run.items())
        if recs
    ]
    std_runs = round(statistics.stdev(run_means), 6) if len(run_means) > 1 else 0.0

    all_gates = [r.gate_pass for r in records if r.gate_pass is not None]
    all_costs = [r.cost_usd for r in records if r.cost_usd is not None]
    all_times = [r.wall_time_sec for r in records if r.wall_time_sec is not None]
    all_tcalls = [float(r.tool_calls_total) for r in records if r.tool_calls_total is not None]

    mean_score = sum(task_mean_scores) / len(task_mean_scores)
    return {
        "n_tasks": len(by_task),
        "n_trials": len(records),
        "runs_per_task": round(len(records) / len(by_task), 2),
        "mean_score": round(mean_score, 6),
        "std_across_runs": std_runs,
        "gate_measured_count": len(all_gates),
        "gate_pass_rate": (
            round(sum(1 for g in all_gates if g) / len(all_gates), 6) if all_gates else None
        ),
        "mean_input_tokens": round(sum(r.input_tokens for r in records) / len(records), 2),
        "mean_cache_read_tokens": round(
            sum(r.cache_read_tokens for r in records) / len(records), 2
        ),
        "mean_output_tokens": round(sum(r.output_tokens for r in records) / len(records), 2),
        "mean_total_tokens": round(sum(r.total_tokens for r in records) / len(records), 2),
        "mean_cost_usd": _mean_opt(all_costs),
        "total_cost_usd": round(sum(all_costs), 6) if all_costs else None,
        "cost_is_estimated": any(r.cost_is_estimated for r in records),
        "mean_wall_time_sec": _mean_opt(all_times),
        "mean_tool_calls": _mean_opt(all_tcalls),
        "per_task": per_task,
    }


def aggregate_trials(records: list[TrialRecord]) -> dict[str, Any]:
    """Aggregates `records` overall and segmented by split (`dev_tune`, `held_out`, `mock`)."""
    splits: dict[str, list[TrialRecord]] = {}
    for rec in records:
        splits.setdefault(rec.split, []).append(rec)

    meta = {
        "experiment_id": records[0].experiment_id if records else "",
        "phase": records[0].phase if records else "",
        "harness_mode": records[0].harness_mode if records else "",
        "model_api": records[0].model_api if records else "",
        "git_commit": records[0].git_commit if records else "",
    }
    return {
        "meta": meta,
        "overall": _aggregate_subset(records),
        "by_split": {s: _aggregate_subset(recs) for s, recs in sorted(splits.items())},
    }


def _fmt_pct(val: float | None) -> str:
    if val is None or math.isnan(val):
        return "n/a"
    return f"{val * 100:.1f}%"


def _fmt_usd(val: float | None, estimated: bool = True) -> str:
    if val is None:
        return "n/a"
    prefix = "~$" if estimated else "$"
    return f"{prefix}{val:.4f}"


def format_summary_markdown(summary: dict[str, Any]) -> str:
    """Formats an aggregated experiment summary dict into readable Markdown."""
    meta = summary["meta"]
    overall = summary["overall"]
    lines = [
        f"# Evaluation Summary — {meta.get('experiment_id') or 'experiment'}",
        "",
        f"- **Phase:** `{meta.get('phase')}` | **Mode:** `{meta.get('harness_mode')}`",
        f"- **Model:** `{meta.get('model_api')}` | **Commit:** `{meta.get('git_commit')}`",
        f"- **Tasks:** {overall['n_tasks']} | **Trials:** {overall['n_trials']}",
        "",
        "## Split Summary",
        "",
        (
            "| Split | Tasks | Trials | Mean Score | Std (Runs) | Gate Pass Rate | "
            "Mean Tokens | Mean Cost | Mean Time (s) | Mean Tool Calls |"
        ),
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    rows: list[tuple[str, dict[str, Any]]] = [("overall", overall)]
    for split_name, sub in summary["by_split"].items():
        rows.append((split_name, sub))

    for label, sub in rows:
        tcalls = f"{sub['mean_tool_calls']:.1f}" if sub["mean_tool_calls"] is not None else "n/a"
        wtime = (
            f"{sub['mean_wall_time_sec']:.2f}" if sub["mean_wall_time_sec"] is not None else "n/a"
        )
        std_val = (
            f"{sub['std_across_runs']:.4f}" if sub["std_across_runs"] is not None else "n/a"
        )
        lines.append(
            f"| `{label}` | {sub['n_tasks']} | {sub['n_trials']} | "
            f"{sub['mean_score']:.4f} | {std_val} | {_fmt_pct(sub['gate_pass_rate'])} | "
            f"{sub['mean_total_tokens']:.0f} | "
            f"{_fmt_usd(sub['mean_cost_usd'], bool(sub.get('cost_is_estimated', True)))} | "
            f"{wtime} | {tcalls} |"
        )

    lines.extend(["", "## Per-Task Averages", ""])
    lines.append(
        "| Task ID | Split | Runs | Mean Score | Min..Max | Gate Pass | "
        "Mean Tokens | Mean Time (s) | Mean Tool Calls |"
    )
    lines.append("|---|---|---:|---:|---|---:|---:|---:|---:|")
    for tid, tdata in overall["per_task"].items():
        tcalls = (
            f"{tdata['mean_tool_calls']:.1f}" if tdata["mean_tool_calls"] is not None else "n/a"
        )
        wtime = (
            f"{tdata['mean_wall_time_sec']:.2f}"
            if tdata["mean_wall_time_sec"] is not None
            else "n/a"
        )
        lines.append(
            f"| `{tid}` | `{tdata['split']}` | {tdata['runs']} | "
            f"{tdata['mean_score']:.4f} | {tdata['min_score']:.3f}..{tdata['max_score']:.3f} | "
            f"{_fmt_pct(tdata['gate_pass_rate'])} | {tdata['mean_total_tokens']:.0f} | "
            f"{wtime} | {tcalls} |"
        )
    return "\n".join(lines) + "\n"


def write_experiment_summary(
    log_dir: pathlib.Path,
    records: list[TrialRecord],
) -> tuple[pathlib.Path, pathlib.Path]:
    """Writes `summary.json` and `summary.md` under `log_dir`."""
    log_dir.mkdir(parents=True, exist_ok=True)
    summary = aggregate_trials(records)
    json_path = log_dir / "summary.json"
    md_path = log_dir / "summary.md"
    json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(format_summary_markdown(summary), encoding="utf-8")
    return json_path, md_path


def format_model_comparison_table(summaries: list[dict[str, Any]], split: str = "overall") -> str:
    """Renders a cross-model Markdown comparison table for baseline model selection."""
    lines = [
        (
            "| Model | Split | Runs | Mean Score | Gate Pass Rate | Mean Tokens | "
            "Mean Cost ($) | Mean Time (s) | Mean Tool Calls |"
        ),
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for summary in summaries:
        meta = summary.get("meta", {})
        sub = (
            summary.get("overall", {})
            if split == "overall"
            else summary.get("by_split", {}).get(split, {})
        )
        if not sub:
            continue
        tcalls = (
            f"{sub['mean_tool_calls']:.1f}" if sub.get("mean_tool_calls") is not None else "n/a"
        )
        wtime = (
            f"{sub['mean_wall_time_sec']:.1f}"
            if sub.get("mean_wall_time_sec") is not None
            else "n/a"
        )
        lines.append(
            f"| `{meta.get('model_api', 'unknown')}` | `{split}` | "
            f"{sub.get('runs_per_task', 0)} | {sub.get('mean_score', 0.0):.4f} | "
            f"{_fmt_pct(sub.get('gate_pass_rate'))} | {sub.get('mean_total_tokens', 0.0):.0f} | "
            f"{_fmt_usd(sub.get('mean_cost_usd'), bool(sub.get('cost_is_estimated', True)))} | "
            f"{wtime} | {tcalls} |"
        )
    return "\n".join(lines) + "\n"
