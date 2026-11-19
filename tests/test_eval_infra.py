"""Tests for split integrity, pricing, verifier parsing, logging, and runner CLI."""

from __future__ import annotations

import json
import os
import pathlib
import sys

import pytest

from eval.logging_utils import (
    TrialRecord,
    aggregate_trials,
    append_trial_jsonl,
    format_model_comparison_table,
    load_trials_jsonl,
    write_experiment_summary,
)
from eval.pricing import DEFAULT_PRICING, estimate_cost_usd, load_pricing
from eval.runner import (
    EXIT_BUDGET_EXCEEDED,
    _run_ple_subprocess_with_budget,
    detect_ple_kit_dir,
    resolve_ple_run_out_root,
)
from eval.runner import main as runner_main
from eval.splits import (
    ALL_DEV_TASKS,
    DEV_TUNE_TASKS,
    HELD_OUT_TASKS,
    assert_not_held_out_for_inspection,
    select_split,
    task_split,
    verify_against_dev_set_yaml,
)
from eval.verifier_parser import (
    extract_gate_pass,
    parse_ple_run_dir,
    parse_telemetry_from_transcript,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PLE_DEV_SET = REPO_ROOT.parent / "ple-kit" / "eval" / "dev_set.yaml"


def test_splits_alignment_and_firewall() -> None:
    """Verifies exact 6 held-out / 23 dev-tune split and inspection guard."""
    assert len(ALL_DEV_TASKS) == 29
    assert len(HELD_OUT_TASKS) == 6
    assert len(DEV_TUNE_TASKS) == 23
    assert set(HELD_OUT_TASKS).isdisjoint(set(DEV_TUNE_TASKS))
    assert set(select_split("all")) == set(ALL_DEV_TASKS)
    assert task_split("wind-diaphragm-shear") == "held_out"
    assert task_split("lv-cable-sizing") == "dev_tune"
    assert task_split("mock-smoke-hello") == "mock"

    with pytest.raises(PermissionError):
        assert_not_held_out_for_inspection("wind-diaphragm-shear")
    assert_not_held_out_for_inspection("lv-cable-sizing")

    if PLE_DEV_SET.is_file():
        verify_against_dev_set_yaml(PLE_DEV_SET)


def test_pricing_estimation_and_override(tmp_path: pathlib.Path) -> None:
    """Verifies uncached/cached input token pricing math and JSON overrides."""
    cost, est = estimate_cost_usd(
        "google-cloud/claude-opus-5-5",
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=800_000,
    )
    assert est is True
    # 200k uncached * $4/M + 800k cached * $0.20/M + 100k output * $20/M = 0.8 + 0.16 + 2.0 = 2.96
    assert cost == pytest.approx(2.96)
    assert "gemini-4-argon" in DEFAULT_PRICING

    override_file = tmp_path / "pricing.json"
    override_file.write_text(
        json.dumps(
            {
                "google-cloud/gemini-4-argon": {
                    "input_per_m": 2.0,
                    "cache_read_per_m": 0.5,
                    "output_per_m": 10.0,
                    "verified": True,
                }
            }
        ),
        encoding="utf-8",
    )
    table = load_pricing(override_file)
    c2, est2 = estimate_cost_usd(
        "google-cloud/gemini-4-argon",
        input_tokens=500_000,
        output_tokens=50_000,
        cache_read_tokens=100_000,
        pricing=table,
    )
    assert est2 is False
    # 400k * $2/M + 100k * $0.5/M + 50k * $10/M = 0.8 + 0.05 + 0.5 = 1.35
    assert c2 == pytest.approx(1.35)


def test_verifier_parser_transcript_and_results_json(tmp_path: pathlib.Path) -> None:
    """Verifies parsing synthetic eval/run.py results.json, transcripts, and grade.json."""
    run_dir = tmp_path / "run1"
    t1_agent = run_dir / "attempt1" / "jobs" / "dev" / "lv-cable-sizing__abc" / "agent"
    t1_ver = run_dir / "attempt1" / "jobs" / "dev" / "lv-cable-sizing__abc" / "verifier"
    t2_agent = run_dir / "attempt1" / "jobs" / "dev" / "solar-supplemental-review__def" / "agent"
    t2_ver = run_dir / "attempt1" / "jobs" / "dev" / "solar-supplemental-review__def" / "verifier"
    for d in (t1_agent, t1_ver, t2_agent, t2_ver):
        d.mkdir(parents=True)

    (t1_agent / "ple-agent-harness.txt").write_text(
        'bash {"command": "ls"}\n'
        '[TELEMETRY_SUMMARY] {"turns": 4, "tool_calls_total": 7, '
        '"tool_calls_by_name": {"bash": 4, "read_file": 3}, '
        '"input_tokens": 1000, "cache_read_tokens": 500, "output_tokens": 200, '
        '"compactions": 1, "retries": 0}\n',
        encoding="utf-8",
    )
    (t1_ver / "grade.json").write_text(
        json.dumps({"items": [{"G": 1}, {"G": 0}]}), encoding="utf-8"
    )
    # Fallback transcript parsing when [TELEMETRY_SUMMARY] is absent
    (t2_agent / "ple-agent-harness.txt").write_text(
        'read_file {"path": "a.md"}\napps__list_emails {}\n', encoding="utf-8"
    )
    (t2_ver / "test-stdout.txt").write_text("Rubric graded 0.72\n", encoding="utf-8")

    results_payload = {
        "submission": "ple-agent-harness",
        "model": "google-cloud/claude-opus-5-5",
        "date": "2026-11-19T12:00:00Z",
        "tasks": [
            {
                "id": "lv-cable-sizing",
                "score": 0.36,
                "reward": 0.36,
                "measured": True,
                "status": "ok",
                "seconds": 42.5,
                "trial": "attempt1/jobs/dev/lv-cable-sizing__abc",
                "tokens": {"input": 1000, "cache": 500, "output": 200},
            },
            {
                "id": "solar-supplemental-review",
                "score": 0.72,
                "reward": 0.72,
                "measured": True,
                "status": "ok",
                "seconds": 18.0,
                "trial": "attempt1/jobs/dev/solar-supplemental-review__def",
                "tokens": {"input": 800, "cache": 0, "output": 150},
            },
        ],
    }
    (run_dir / "results.json").write_text(json.dumps(results_payload), encoding="utf-8")

    records = parse_ple_run_dir(
        run_dir,
        experiment_id="exp-1",
        phase="phase1-baseline",
        harness_mode="baseline",
        git_commit="abc123",
        run_idx=1,
    )
    assert len(records) == 2
    assert records[0].gate_pass is False
    assert records[0].tool_calls_total == 7
    assert records[0].turns == 4
    assert records[1].gate_pass is None
    assert records[1].tool_calls_total == 2

    fb = parse_telemetry_from_transcript('bash {"command":"x"}\nwrite_file {"path":"y"}\n')
    assert fb["tool_calls_total"] == 2
    assert extract_gate_pass(t1_ver) is False
    assert extract_gate_pass(t2_ver) is None


def test_logging_aggregation_and_comparison_table(tmp_path: pathlib.Path) -> None:
    """Verifies JSONL persistence, 3-run split aggregation, and model comparison table."""
    log_dir = tmp_path / "exp"
    recs: list[TrialRecord] = []
    for r_idx, (s_dev, s_ho) in enumerate([(0.40, 0.20), (0.60, 0.40), (0.50, 0.30)], 1):
        recs.append(
            TrialRecord(
                experiment_id="exp-a",
                phase="phase1-baseline",
                harness_mode="baseline",
                git_commit="abc",
                model_api="google-cloud/gemini-4-argon",
                task_id="lv-cable-sizing",
                split="dev_tune",
                run_idx=r_idx,
                timestamp_utc="2026-11-19T12:00:00Z",
                score=s_dev,
                reward=s_dev,
                measured=True,
                status="ok",
                gate_pass=r_idx >= 2,
                input_tokens=1000,
                cache_read_tokens=200,
                output_tokens=200,
                total_tokens=1200,
                cost_usd=0.01,
                cost_is_estimated=True,
                wall_time_sec=10.0,
                tool_calls_total=5,
            )
        )
        recs.append(
            TrialRecord(
                experiment_id="exp-a",
                phase="phase1-baseline",
                harness_mode="baseline",
                git_commit="abc",
                model_api="google-cloud/gemini-4-argon",
                task_id="wind-diaphragm-shear",
                split="held_out",
                run_idx=r_idx,
                timestamp_utc="2026-11-19T12:00:00Z",
                score=s_ho,
                reward=s_ho,
                measured=True,
                status="ok",
                gate_pass=False,
                input_tokens=800,
                cache_read_tokens=0,
                output_tokens=100,
                total_tokens=900,
                cost_usd=0.005,
                cost_is_estimated=True,
                wall_time_sec=8.0,
                tool_calls_total=3,
            )
        )

    for rec in recs:
        append_trial_jsonl(log_dir, rec)
    loaded = load_trials_jsonl(log_dir / "trials.jsonl")
    assert len(loaded) == 6

    json_path, md_path = write_experiment_summary(log_dir, loaded)
    summary = json.loads(json_path.read_text(encoding="utf-8"))
    assert summary["by_split"]["dev_tune"]["mean_score"] == pytest.approx(0.5)
    assert summary["by_split"]["dev_tune"]["gate_pass_rate"] == pytest.approx(2 / 3)
    assert summary["by_split"]["held_out"]["mean_score"] == pytest.approx(0.3)
    assert summary["by_split"]["held_out"]["gate_pass_rate"] == pytest.approx(0.0)
    assert md_path.is_file()

    table = format_model_comparison_table([aggregate_trials(loaded)], split="dev_tune")
    assert "google-cloud/gemini-4-argon" in table
    assert "0.5000" in table


def test_runner_cli_mock_and_ple_dry_run(tmp_path: pathlib.Path) -> None:
    """Verifies eval.runner --mode mock (2 runs) and --mode ple --dry-run."""
    rc_mock = runner_main(
        [
            "--mode",
            "mock",
            "--tasks",
            "mock-smoke-hello,mock-sizing-pass",
            "--runs",
            "2",
            "--experiment-id",
            "cli-mock-test",
            "--out-dir",
            str(tmp_path),
            "--entry",
            str(REPO_ROOT),
        ]
    )
    assert rc_mock == 0
    summary = json.loads((tmp_path / "cli-mock-test" / "summary.json").read_text(encoding="utf-8"))
    assert summary["overall"]["n_tasks"] == 2
    assert summary["overall"]["n_trials"] == 4
    assert summary["overall"]["mean_score"] == pytest.approx(1.0)
    assert summary["overall"]["gate_pass_rate"] == pytest.approx(1.0)

    rc_dry = runner_main(
        [
            "--mode",
            "ple",
            "--split",
            "dev_tune",
            "--runs",
            "3",
            "--dry-run",
            "--entry",
            str(REPO_ROOT),
        ]
    )
    assert rc_dry == 0


def test_runner_mock_cost_printout_and_spending_cap(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verifies per-run [cost] stdout line, invalid cap exit 2, and $ cap abort exit 3."""
    rc_bad_cap = runner_main(["--mode", "mock", "--max-cost-usd", "0"])
    assert rc_bad_cap == 2

    pricing_path = tmp_path / "pricing.json"
    pricing_path.write_text(
        json.dumps(
            {
                "mock-model": {
                    "input_per_m": 100000.0,
                    "cache_read_per_m": 0.0,
                    "output_per_m": 100000.0,
                    "verified": True,
                }
            }
        ),
        encoding="utf-8",
    )
    rc_abort = runner_main(
        [
            "--mode",
            "mock",
            "--tasks",
            "mock-smoke-hello,mock-sizing-pass",
            "--runs",
            "2",
            "--max-cost-usd",
            "0.01",
            "--pricing-file",
            str(pricing_path),
            "--experiment-id",
            "cap-abort-test",
            "--out-dir",
            str(tmp_path),
            "--entry",
            str(REPO_ROOT),
        ]
    )
    captured = capsys.readouterr()
    assert rc_abort == EXIT_BUDGET_EXCEEDED
    assert "[cost] run 1/2:" in captured.out
    assert "cap=$0.01" in captured.out
    assert "ABORT: Estimated cost" in captured.err

    trials = load_trials_jsonl(tmp_path / "cap-abort-test" / "trials.jsonl")
    assert 1 <= len(trials) < 4


def test_ple_subprocess_budget_watchdog_aborts_on_results_json(
    tmp_path: pathlib.Path,
) -> None:
    """Verifies live results.json watchdog interrupts eval subprocess once cap is exceeded."""
    run_out = tmp_path / "ple_run_1"
    run_out.mkdir(parents=True)
    fake_eval = tmp_path / "fake_ple_eval.py"
    fake_eval.write_text(
        "\n".join(
            [
                "import json, pathlib, sys, time",
                "out = pathlib.Path(sys.argv[1])",
                "payload = {",
                '    "model": "google-cloud/claude-opus-5-5",',
                '    "tasks": [{',
                '        "id": "data-center-site-model",',
                '        "tokens": {"input": 2000000, "cache": 0, "output": 200000},',
                "    }],",
                "}",
                '(out / "results.json").write_text(json.dumps(payload), encoding="utf-8")',
                "time.sleep(30)",
            ]
        ),
        encoding="utf-8",
    )

    _, exceeded, est_cost = _run_ple_subprocess_with_budget(
        [sys.executable, str(fake_eval), str(run_out)],
        cwd=tmp_path,
        run_out=run_out,
        default_model="google-cloud/claude-opus-5-5",
        pricing=DEFAULT_PRICING,
        spent_so_far_usd=0.0,
        max_cost_usd=5.0,
        poll_sec=0.1,
    )
    assert exceeded is True
    assert est_cost > 5.0


def test_detect_ple_kit_dir_priority(tmp_path: pathlib.Path) -> None:
    """Verifies PLE_KIT_DIR env override and candidate_roots fallback priority."""
    p1 = tmp_path / "missing-kit"
    p2 = tmp_path / "second-kit"
    p3 = tmp_path / "third-kit"
    p2.mkdir()
    p3.mkdir()

    chosen = detect_ple_kit_dir(env={}, candidate_roots=(p1, p2, p3))
    assert chosen == p2.resolve()

    override_dir = tmp_path / "custom-kit"
    chosen_env = detect_ple_kit_dir(
        env={"PLE_KIT_DIR": str(override_dir)},
        candidate_roots=(p1, p2, p3),
    )
    assert chosen_env == override_dir.resolve()

    fallback = detect_ple_kit_dir(env={}, candidate_roots=(p1, tmp_path / "still-missing"))
    assert fallback == (tmp_path / "still-missing").resolve()


def test_ple_subprocess_strips_virtual_env_and_uses_ple_cwd(tmp_path: pathlib.Path) -> None:
    """Confirms eval/run.py subprocesses clear VIRTUAL_ENV and use ple_kit_dir as cwd."""
    ple_dir = tmp_path / "ple-kit-fake"
    ple_dir.mkdir()
    run_out = tmp_path / "ext-out"
    run_out.mkdir()
    probe = tmp_path / "probe_env.py"
    probe.write_text(
        "\n".join(
            [
                "import json, os, pathlib, sys",
                "out = pathlib.Path(sys.argv[1])",
                'data = {"cwd": os.getcwd(), "has_virtual_env": "VIRTUAL_ENV" in os.environ}',
                '(out / "probe.json").write_text(json.dumps(data), encoding="utf-8")',
            ]
        ),
        encoding="utf-8",
    )

    rc, exceeded, _ = _run_ple_subprocess_with_budget(
        [sys.executable, str(probe), str(run_out)],
        cwd=ple_dir,
        run_out=run_out,
        default_model="google-cloud/claude-opus-5-5",
        pricing=DEFAULT_PRICING,
        spent_so_far_usd=0.0,
        max_cost_usd=5.0,
        poll_sec=0.1,
        env={**os.environ, "VIRTUAL_ENV": str(tmp_path / "wrong-venv")},
    )
    assert rc == 0
    assert exceeded is False
    observed = json.loads((run_out / "probe.json").read_text(encoding="utf-8"))
    assert pathlib.Path(observed["cwd"]).resolve() == ple_dir.resolve()
    assert observed["has_virtual_env"] is False


def test_ple_default_out_path_stays_outside_entry_dir(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Confirms --mode ple places --out strictly outside the submission entry directory."""
    resolved_default = resolve_ple_run_out_root(REPO_ROOT / "logs", REPO_ROOT, env={})
    assert resolved_default != REPO_ROOT.resolve()
    assert REPO_ROOT.resolve() not in resolved_default.parents

    external = tmp_path / "ple-runs"
    assert resolve_ple_run_out_root(external, REPO_ROOT, env={}) == external.resolve()

    rc_dry = runner_main(
        [
            "--mode",
            "ple",
            "--tasks",
            "data-center-site-model",
            "--runs",
            "1",
            "--dry-run",
            "--entry",
            str(REPO_ROOT),
        ]
    )
    assert rc_dry == 0
    stdout = capsys.readouterr().out
    assert "ple_out_root=" in stdout
    out_token = [line for line in stdout.splitlines() if "[dry-run] run 1:" in line][0]
    after_out = out_token.split("--out ", 1)[1].split(" --", 1)[0].strip().strip("'\"")
    planned_out = pathlib.Path(after_out).resolve()
    assert planned_out != REPO_ROOT.resolve()
    assert REPO_ROOT.resolve() not in planned_out.parents
