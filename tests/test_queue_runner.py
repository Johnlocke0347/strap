"""Tests for quota-aware persistent queue runner (`scripts/queue_runner.py`)."""

from __future__ import annotations

import datetime
import json
import pathlib
from typing import Any

import pytest

from scripts import preflight as preflight_script
from scripts import queue_runner


def test_interleaved_queue_order_five_per_arm() -> None:
    """Confirms validate/validate_gate use container and optional validate_serve is LAST."""
    q = queue_runner.build_interleaved_queue()
    assert len(q) == 15
    assert [(x["run_id"], x["arm"], x["validator_where"]) for x in q[:6]] == [
        (1, "baseline", "serve"),
        (1, "validate", "container"),
        (1, "validate_gate", "container"),
        (2, "baseline", "serve"),
        (2, "validate", "container"),
        (2, "validate_gate", "container"),
    ]
    assert all(x["status"] == "pending" for x in q)

    q_with_serve = queue_runner.build_interleaved_queue(
        arms=("validate_serve", "baseline", "validate", "validate_gate"),
        trials_per_arm=2,
    )
    assert len(q_with_serve) == 8
    actual_order = [
        (x["run_id"], x["arm"], x["harness_mode"], x["validator_where"])
        for x in q_with_serve
    ]
    assert actual_order == [
        (1, "baseline", "baseline", "serve"),
        (1, "validate", "validate", "container"),
        (1, "validate_gate", "validate_gate", "container"),
        (2, "baseline", "baseline", "serve"),
        (2, "validate", "validate", "container"),
        (2, "validate_gate", "validate_gate", "container"),
        (1, "validate_serve", "validate", "serve"),
        (2, "validate_serve", "validate", "serve"),
    ]


def test_queue_quota_gate_429_15min_and_three_failures_until_midnight(
    tmp_path: pathlib.Path,
) -> None:
    """Tests <40 quota block, 429/503/402 15-min sleep without retry, and 3x -> 00:00 UTC."""
    sleeps: list[float] = []
    now_fixed = datetime.datetime(2026, 11, 21, 22, 30, 0, tzinfo=datetime.UTC)
    preflight_calls = 0

    def fake_preflight(_item: dict[str, Any]) -> None:
        nonlocal preflight_calls
        preflight_calls += 1
        if preflight_calls == 1:
            raise preflight_script.PreflightError("HTTP 429 throttled", status_code=429)
        if preflight_calls == 2:
            raise preflight_script.PreflightError("HTTP 503 unavailable", status_code=503)
        if preflight_calls == 3:
            raise preflight_script.PreflightError("remaining=35 < required 40", status_code=None)

    def fake_trial(item: dict[str, Any]) -> pathlib.Path:
        tdir = tmp_path / "runs" / str(item["trial_id"])
        (tdir / "verifier").mkdir(parents=True, exist_ok=True)
        (tdir / "agent").mkdir(parents=True, exist_ok=True)
        (tdir / "verifier" / "metrics.json").write_text(
            json.dumps(
                {
                    "combined_score": 1.0,
                    "valid": 1.0,
                    "verdict": "FEASIBLE",
                    "gate_errors": [],
                }
            ),
            encoding="utf-8",
        )
        telem = {
            "model": "gemma-4-26b",
            "model_requested": "gemma-4-26b",
            "model_returned": "gemma-4-26b",
            "response_models_seen": ["gemma-4-26b"],
            "router": "openrouter",
            "route_tier": "free",
            "infra_error": False,
        }
        (tdir / "agent" / "log.txt").write_text(
            f"[TELEMETRY_SUMMARY] {json.dumps(telem)}\n",
            encoding="utf-8",
        )
        return tdir

    state_dir = tmp_path / "state"
    state = queue_runner.run_queue(
        state_dir,
        arms=("baseline", "validate"),
        trials_per_arm=1,
        preflight_fn=fake_preflight,
        trial_fn=fake_trial,
        sleep_fn=lambda s: sleeps.append(s),
        now_fn=lambda: now_fixed,
    )

    assert len(sleeps) == 3
    assert sleeps[0] == 900.0
    assert sleeps[1] == 900.0
    assert sleeps[2] == pytest.approx(5400.0)
    assert state["consecutive_infra_failures"] == 0
    assert all(q["status"] == "completed" for q in state["queue"])

    attempts = [
        json.loads(ln)
        for ln in (state_dir / "attempts.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [a["outcome"] for a in attempts] == [
        "infra_backoff",
        "infra_backoff",
        "infra_backoff",
        "completed",
        "completed",
    ]
    assert attempts[2]["backoff_kind"] == "utc_midnight"

    trials = [
        json.loads(ln)
        for ln in (state_dir / "trials.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [t["arm"] for t in trials] == ["baseline", "validate"]


def test_queue_resumes_interrupted_in_progress_trial(tmp_path: pathlib.Path) -> None:
    """Confirms interrupted `in_progress` trials reset to `pending` on restart without drops."""
    state_dir = tmp_path / "resume"
    state_path = state_dir / "queue_state.json"
    q = queue_runner.build_interleaved_queue(arms=("baseline", "validate"), trials_per_arm=1)
    q[0]["status"] = "completed"
    q[1]["status"] = "in_progress"
    queue_runner.atomic_write_json(
        state_path,
        {
            "created_at": "2026-11-21T00:00:00+00:00",
            "updated_at": "2026-11-21T00:01:00+00:00",
            "consecutive_infra_failures": 0,
            "route_tier": "free",
            "router": "openrouter",
            "queue": q,
        },
    )

    seen: list[str] = []

    def run_remaining(item: dict[str, Any]) -> pathlib.Path:
        seen.append(str(item["trial_id"]))
        tdir = tmp_path / "runs" / str(item["trial_id"])
        (tdir / "verifier").mkdir(parents=True, exist_ok=True)
        (tdir / "agent").mkdir(parents=True, exist_ok=True)
        (tdir / "verifier" / "metrics.json").write_text(
            json.dumps({"combined_score": 0.5, "valid": 1.0, "verdict": "FEASIBLE"}),
            encoding="utf-8",
        )
        return tdir

    resumed = queue_runner.run_queue(
        state_dir,
        arms=("baseline", "validate"),
        trials_per_arm=1,
        preflight_fn=lambda _it: None,
        trial_fn=run_remaining,
        sleep_fn=lambda _s: None,
    )
    assert seen == ["validate__data-center-site-model__r1"]
    assert all(x["status"] == "completed" for x in resumed["queue"])


def test_queue_dry_run_mock_executes_real_harnesses(tmp_path: pathlib.Path) -> None:
    """Runs `--dry-run-mock` across container arms plus optional trailing `validate_serve`."""
    state_dir = tmp_path / "dry"
    rc = queue_runner.main(
        [
            "--dry-run-mock",
            "--trials-per-arm",
            "1",
            "--include-validate-serve",
            "--state-dir",
            str(state_dir),
        ]
    )
    assert rc == 0
    state = json.loads((state_dir / "queue_state.json").read_text(encoding="utf-8"))
    assert len(state["queue"]) == 4
    expected_arms = ["baseline", "validate", "validate_gate", "validate_serve"]
    assert [x["arm"] for x in state["queue"]] == expected_arms
    assert all(x["status"] == "completed" for x in state["queue"])
    trials = [
        json.loads(ln)
        for ln in (state_dir / "trials.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(trials) == 4
    assert [t["arm"] for t in trials] == expected_arms
    assert [t["validator_where"] for t in trials] == ["serve", "container", "container", "serve"]
    assert all(t["model_returned"] == "gpt-oss-120b" for t in trials)


def test_queue_10x3_plus_5_validate_serve_and_daily_token_sleep(tmp_path: pathlib.Path) -> None:
    """Confirms 10x3 + 5 validate_serve ordering and daily_tokens_remaining < 150000 sleep."""
    q = queue_runner.build_interleaved_queue(
        arms=("baseline", "validate", "validate_gate", "validate_serve"),
        trials_per_arm=10,
        validate_serve_trials=5,
    )
    assert len(q) == 35
    assert [x["arm"] for x in q[:30]] == ["baseline", "validate", "validate_gate"] * 10
    assert [x["arm"] for x in q[30:]] == ["validate_serve"] * 5
    assert all(x["validator_where"] == "container" for x in q[:30] if x["arm"] != "baseline")
    assert all(x["validator_where"] == "serve" for x in q[30:])

    sleeps: list[float] = []
    budget_calls = 0

    def fake_budget() -> dict[str, Any]:
        nonlocal budget_calls
        budget_calls += 1
        if budget_calls == 1:
            return {
                "daily_tokens_remaining": 120_000,
                "reset_tokens_day_sec": 3600.0,
                "headers": {},
            }
        return {"daily_tokens_remaining": 800_000, "reset_tokens_day_sec": None, "headers": {}}

    def fake_trial(item: dict[str, Any]) -> pathlib.Path:
        tdir = tmp_path / "runs" / str(item["trial_id"])
        (tdir / "verifier").mkdir(parents=True, exist_ok=True)
        (tdir / "agent").mkdir(parents=True, exist_ok=True)
        (tdir / "verifier" / "metrics.json").write_text(
            json.dumps({"combined_score": 0.5, "valid": 1.0, "verdict": "FEASIBLE"}),
            encoding="utf-8",
        )
        return tdir

    st_dir = tmp_path / "daily_gate"
    queue_runner.run_queue(
        st_dir,
        arms=("baseline",),
        trials_per_arm=1,
        preflight_fn=lambda _it: None,
        daily_budget_fn=fake_budget,
        min_daily_tokens=150_000,
        trial_fn=fake_trial,
        sleep_fn=lambda s: sleeps.append(s),
    )
    assert sleeps == [3600.0]
    attempts = [
        json.loads(ln)
        for ln in (st_dir / "attempts.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert attempts[0]["outcome"] == "daily_budget_sleep"
    assert attempts[0]["daily_tokens_remaining_before"] == 120_000
    assert attempts[1]["outcome"] == "completed"
    assert attempts[1]["daily_tokens_remaining_before"] == 800_000
    assert attempts[1]["daily_tokens_remaining_after"] == 800_000
