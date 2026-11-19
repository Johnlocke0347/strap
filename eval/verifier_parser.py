"""Offline parser for official PLE eval outputs, transcripts, and verifiers."""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any

from eval.logging_utils import TrialRecord, utc_now_iso
from eval.pricing import ModelPricing, estimate_cost_usd
from eval.splits import task_split

TELEMETRY_PREFIX = "[TELEMETRY_SUMMARY] "

_TOOL_LINE_RE = re.compile(
    r"^(?:.*?\b)?(bash|read_file|write_file|edit_file|mcp_find|mcp_call|[a-z0-9_]+__[a-z0-9_]+)\s+\{"
)


def parse_telemetry_from_transcript(transcript_text: str) -> dict[str, Any]:
    """Extracts telemetry JSON or falls back to counting tool lines in transcript."""
    parsed: dict[str, Any] | None = None
    for line in transcript_text.splitlines():
        idx = line.find(TELEMETRY_PREFIX)
        if idx == -1:
            continue
        payload = line[idx + len(TELEMETRY_PREFIX) :].strip()
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if isinstance(obj, dict):
            parsed = obj
    if parsed is not None:
        return parsed

    counts: dict[str, int] = {}
    for line in transcript_text.splitlines():
        match = _TOOL_LINE_RE.match(line.strip())
        if match:
            name = match.group(1)
            counts[name] = counts.get(name, 0) + 1
    if not counts:
        return {}
    return {
        "tool_calls_total": sum(counts.values()),
        "tool_calls_by_name": counts,
    }


def _gate_from_dict(data: dict[str, Any]) -> bool | None:
    for key in ("gate_pass", "hard_gate_pass", "all_hard_passed"):
        if isinstance(data.get(key), bool):
            return bool(data[key])
    if "G" in data and isinstance(data["G"], (int, float)) and not isinstance(data["G"], bool):
        return bool(int(data["G"]) == 1)
    if (
        "hard_failed" in data
        and isinstance(data["hard_failed"], (int, float))
        and not isinstance(data["hard_failed"], bool)
    ):
        return int(data["hard_failed"]) == 0
    items = data.get("items")
    if isinstance(items, list) and items:
        item_gates: list[bool] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("gate_pass"), bool):
                item_gates.append(bool(item["gate_pass"]))
            elif "G" in item and isinstance(item["G"], (int, float)):
                item_gates.append(int(item["G"]) == 1)
        if item_gates and len(item_gates) == len(items):
            return all(item_gates)
    return None


def extract_gate_pass(verifier_dir: pathlib.Path) -> bool | None:
    """Extracts hard safety/feasibility gate pass/fail if recorded by verifier."""
    if not verifier_dir.is_dir():
        return None
    grade_json = verifier_dir / "grade.json"
    if grade_json.is_file():
        try:
            data = json.loads(grade_json.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            data = None
        if isinstance(data, dict):
            gate = _gate_from_dict(data)
            if gate is not None:
                return gate

    stdout_path = verifier_dir / "test-stdout.txt"
    if stdout_path.is_file():
        text = stdout_path.read_text(encoding="utf-8", errors="replace")
        for line in reversed(text.splitlines()):
            stripped = line.strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                try:
                    obj = json.loads(stripped)
                except ValueError:
                    obj = None
                if isinstance(obj, dict):
                    gate = _gate_from_dict(obj)
                    if gate is not None:
                        return gate
        gate_match = re.findall(r"\b(?:gate_pass|G)\s*[=:]\s*(True|False|0|1)\b", text)
        if gate_match:
            val = gate_match[-1]
            return val in ("True", "1")
    return None


def _find_transcript(trial_dir: pathlib.Path, submission_name: str) -> str:
    agent_dir = trial_dir / "agent"
    if not agent_dir.is_dir():
        return ""
    preferred = agent_dir / f"{submission_name}.txt"
    if preferred.is_file():
        return preferred.read_text(encoding="utf-8", errors="replace")
    for candidate in sorted(agent_dir.glob("*.txt")):
        return candidate.read_text(encoding="utf-8", errors="replace")
    return ""


def parse_ple_run_dir(
    run_dir: pathlib.Path,
    *,
    experiment_id: str,
    phase: str,
    harness_mode: str,
    git_commit: str,
    run_idx: int,
    pricing: dict[str, ModelPricing] | None = None,
) -> list[TrialRecord]:
    """Parses `results.json` and trial artifacts from one `eval/run.py` directory."""
    results_path = run_dir / "results.json"
    data = json.loads(results_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise ValueError(f"Unexpected results.json schema at {results_path}")

    submission_name = str(data.get("submission") or "harness")
    model_api = str(data.get("model") or "")
    timestamp = str(data.get("date") or utc_now_iso())

    records: list[TrialRecord] = []
    for row in data["tasks"]:
        if not isinstance(row, dict):
            continue
        task_id = str(row["id"])
        trial_rel = str(row.get("trial") or "")
        trial_dir = (run_dir / trial_rel) if trial_rel else None

        raw_tokens = row.get("tokens")
        tokens_obj: dict[str, Any] = raw_tokens if isinstance(raw_tokens, dict) else {}
        input_tokens = int(tokens_obj.get("input") or 0)
        cache_tokens = int(tokens_obj.get("cache") or 0)
        output_tokens = int(tokens_obj.get("output") or 0)

        telemetry_data: dict[str, Any] = {}
        gate_pass: bool | None = None
        if trial_dir is not None and trial_dir.is_dir():
            transcript = _find_transcript(trial_dir, submission_name)
            if transcript:
                telemetry_data = parse_telemetry_from_transcript(transcript)
            gate_pass = extract_gate_pass(trial_dir / "verifier")

        if input_tokens == 0 and telemetry_data.get("input_tokens"):
            input_tokens = int(telemetry_data["input_tokens"])
        if cache_tokens == 0 and telemetry_data.get("cache_read_tokens"):
            cache_tokens = int(telemetry_data["cache_read_tokens"])
        if output_tokens == 0 and telemetry_data.get("output_tokens"):
            output_tokens = int(telemetry_data["output_tokens"])

        cost_usd, cost_estimated = estimate_cost_usd(
            model_api,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_tokens,
            pricing=pricing,
        )
        wall_sec_raw = row.get("seconds")
        wall_sec = (
            float(wall_sec_raw)
            if wall_sec_raw is not None
            else (
                None
                if telemetry_data.get("wall_time_sec") is None
                else float(telemetry_data["wall_time_sec"])
            )
        )
        tool_calls_total = (
            None
            if telemetry_data.get("tool_calls_total") is None
            else int(telemetry_data["tool_calls_total"])
        )
        raw_by_name = telemetry_data.get("tool_calls_by_name")
        tool_calls_by_name = (
            {str(k): int(v) for k, v in raw_by_name.items()}
            if isinstance(raw_by_name, dict)
            else {}
        )

        records.append(
            TrialRecord(
                experiment_id=experiment_id,
                phase=phase,
                harness_mode=harness_mode,
                git_commit=git_commit,
                model_api=model_api,
                task_id=task_id,
                split=task_split(task_id),
                run_idx=run_idx,
                timestamp_utc=timestamp,
                score=float(row.get("score") or 0.0),
                reward=None if row.get("reward") is None else float(row["reward"]),
                measured=bool(row.get("measured", False)),
                status=str(row.get("status") or ""),
                gate_pass=gate_pass,
                input_tokens=input_tokens,
                cache_read_tokens=cache_tokens,
                output_tokens=output_tokens,
                total_tokens=input_tokens + output_tokens,
                cost_usd=cost_usd,
                cost_is_estimated=cost_estimated,
                wall_time_sec=wall_sec,
                tool_calls_total=tool_calls_total,
                tool_calls_by_name=tool_calls_by_name,
                turns=None if telemetry_data.get("turns") is None else int(telemetry_data["turns"]),
                compactions=(
                    None
                    if telemetry_data.get("compactions") is None
                    else int(telemetry_data["compactions"])
                ),
                retries=(
                    None
                    if telemetry_data.get("retries") is None
                    else int(telemetry_data["retries"])
                ),
            )
        )
    return records
