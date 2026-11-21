"""End-to-end offline tests for harness/serve.py over WebSocket Protocol v1."""

from __future__ import annotations

import json
import pathlib
from typing import Any

from eval.mock_env import (
    MOCK_TASKS,
    MockEvaluator,
    MockMCPServer,
    MockOpenAIServer,
    MockResponseSpec,
    start_harness_subprocess,
)
from eval.verifier_parser import parse_telemetry_from_transcript

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


async def test_smoke_write_file_and_telemetry(tmp_path: pathlib.Path) -> None:
    """Verifies write_file tool call, usage frames, JSONL logging, and telemetry."""
    spec = MOCK_TASKS["mock-smoke-hello"]
    workdir = tmp_path / "work"
    workdir.mkdir()
    jsonl_log = tmp_path / "telemetry" / "session.jsonl"

    async with MockOpenAIServer(spec.make_responder("UNUSED")) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="mock-model",
            base_url=oai.base_url,
            extra_env={"TELEMETRY_LOG_PATH": str(jsonl_log)},
        ) as (ws_url, _port):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction=spec.instruction,
                workdir=workdir,
            )

    assert outcome.ended_type == "done"
    score, gate_pass = spec.grade(outcome, "UNUSED")
    assert score == 1.0
    assert gate_pass is True
    assert len(outcome.usage_events) == 2

    telemetry = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telemetry["turns"] == 2
    assert telemetry["tool_calls_total"] == 1
    assert telemetry["tool_calls_by_name"] == {"write_file": 1}
    assert telemetry["input_tokens"] == 350
    assert telemetry["cache_read_tokens"] == 170
    assert telemetry["output_tokens"] == 50
    assert telemetry["finish_reason"] == "normal"

    records = [json.loads(line) for line in jsonl_log.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["turns"] == 2


async def test_mcp_direct_secret_word(tmp_path: pathlib.Path) -> None:
    """Verifies direct MCP tool discovery and invocation over Protocol v1 http frames."""
    spec = MOCK_TASKS["mock-mcp-secret"]
    workdir = tmp_path / "work"
    workdir.mkdir()
    secret = "PLE-MCP-42"
    tools = [
        {
            "name": "secret_word",
            "description": "Returns the secret word.",
            "inputSchema": {"type": "object", "properties": {}},
        }
    ]
    async with (
        MockMCPServer(tools, {"secret_word": lambda _args: secret}) as mcp,
        MockOpenAIServer(spec.make_responder(secret)) as oai,
        start_harness_subprocess(
            REPO_ROOT,
            model_name="mock-model",
            base_url=oai.base_url,
        ) as (ws_url, _port),
    ):
        outcome = await MockEvaluator().run_session(
            ws_url,
            instruction=spec.instruction,
            workdir=workdir,
            mcp_servers=[{"name": "apps", "url": mcp.url, "transport": "streamable-http"}],
        )

    assert outcome.ended_type == "done"
    score, gate_pass = spec.grade(outcome, secret)
    assert score == 1.0
    assert gate_pass is True
    assert mcp.calls == [("secret_word", {})]


async def test_mcp_large_catalog_find_and_call(tmp_path: pathlib.Path) -> None:
    """Verifies >128 MCP tools switch harness to mcp_find + mcp_call discovery mode."""
    workdir = tmp_path / "work"
    workdir.mkdir()
    tools = [
        {
            "name": f"dummy_tool_{i}",
            "description": f"Auxiliary helper tool {i}",
            "inputSchema": {"type": "object", "properties": {}},
        }
        for i in range(132)
    ]
    tools.append(
        {
            "name": "lookup_voltage_limit",
            "description": "Looks up governing voltage drop limit percentage.",
            "inputSchema": {
                "type": "object",
                "properties": {"feeder": {"type": "string"}},
                "required": ["feeder"],
            },
        }
    )

    def _respond(_req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        if call_idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {"name": "mcp_find", "arguments": json.dumps({"query": "voltage limit"})}
                ]
            )
        if call_idx == 1:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "mcp_call",
                        "arguments": json.dumps(
                            {
                                "tool": "apps__lookup_voltage_limit",
                                "arguments": {"feeder": "F-01"},
                            }
                        ),
                    }
                ]
            )
        return MockResponseSpec(text="Found voltage limit via mcp_find + mcp_call.")

    async with (
        MockMCPServer(
            tools,
            {"lookup_voltage_limit": lambda args: f"{args.get('feeder')}: max_vdrop_pct=3.0"},
        ) as mcp,
        MockOpenAIServer(_respond) as oai,
        start_harness_subprocess(
            REPO_ROOT,
            model_name="mock-model",
            base_url=oai.base_url,
        ) as (ws_url, _port),
    ):
        outcome = await MockEvaluator().run_session(
            ws_url,
            instruction="Use MCP to find voltage limit for F-01.",
            workdir=workdir,
            mcp_servers=[{"name": "apps", "url": mcp.url, "transport": "streamable-http"}],
        )

    assert outcome.ended_type == "done"
    assert mcp.calls == [("lookup_voltage_limit", {"feeder": "F-01"})]
    first_tool_names = [t["function"]["name"] for t in oai.requests[0]["tools"]]
    assert "mcp_find" in first_tool_names
    assert "mcp_call" in first_tool_names
    telemetry = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telemetry["mcp_server_count"] == 1
    assert telemetry["mcp_tool_count"] == 133


async def test_bash_read_and_edit_file(tmp_path: pathlib.Path) -> None:
    """Verifies bash execution plus read_file and edit_file tools inside workdir."""
    workdir = tmp_path / "work"
    workdir.mkdir()
    (workdir / "notes.txt").write_text("status=DRAFT\nlimit=100\n", encoding="utf-8")

    def _respond(_req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        if call_idx == 0:
            return MockResponseSpec(
                tool_calls=[{"name": "read_file", "arguments": json.dumps({"path": "notes.txt"})}]
            )
        if call_idx == 1:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "edit_file",
                        "arguments": json.dumps(
                            {
                                "path": "notes.txt",
                                "old_text": "status=DRAFT",
                                "new_text": "status=FINAL",
                            }
                        ),
                    }
                ]
            )
        if call_idx == 2:
            cmd = "python -c \"print(open('/app/notes.txt').read().strip())\""
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "bash",
                        "arguments": json.dumps({"command": cmd}),
                    }
                ]
            )
        return MockResponseSpec(text="Verified edited notes.txt.")

    async with (
        MockOpenAIServer(_respond) as oai,
        start_harness_subprocess(
            REPO_ROOT,
            model_name="mock-model",
            base_url=oai.base_url,
        ) as (ws_url, _port),
    ):
        outcome = await MockEvaluator().run_session(
            ws_url,
            instruction="Update notes.txt from DRAFT to FINAL and verify.",
            workdir=workdir,
        )

    assert outcome.ended_type == "done"
    assert (workdir / "notes.txt").read_text(encoding="utf-8") == "status=FINAL\nlimit=100\n"
    telemetry = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telemetry["tool_calls_by_name"] == {"bash": 1, "edit_file": 1, "read_file": 1}


async def test_transient_502_retry_recovery(tmp_path: pathlib.Path) -> None:
    """Verifies harness retries transient HTTP 502 and records retry count."""
    workdir = tmp_path / "work"
    workdir.mkdir()

    def _respond(_req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        if call_idx == 0:
            return MockResponseSpec(
                status=502,
                error_body={"error": {"message": "bad gateway", "type": "server_error"}},
            )
        return MockResponseSpec(text="Recovered after 502.")

    async with (
        MockOpenAIServer(_respond) as oai,
        start_harness_subprocess(
            REPO_ROOT,
            model_name="mock-model",
            base_url=oai.base_url,
        ) as (ws_url, _port),
    ):
        outcome = await MockEvaluator().run_session(
            ws_url,
            instruction="Reply once ready.",
            workdir=workdir,
        )

    assert outcome.ended_type == "done"
    assert "Recovered" in outcome.final_message
    assert len(oai.requests) == 2
    telemetry = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telemetry["retries"] == 1
    assert telemetry["turns"] == 1


async def test_infra_error_aborts_immediately_on_429_503_402(tmp_path: pathlib.Path) -> None:
    """Verifies 429/503/402 immediately abort as INFRA_ERROR without sleeping/retrying."""
    for status in (429, 503, 402):
        workdir = tmp_path / f"work_{status}"
        workdir.mkdir()

        def _respond(_req: dict[str, Any], _call_idx: int, code: int = status) -> MockResponseSpec:
            return MockResponseSpec(
                status=code,
                error_body={"error": {"message": f"upstream {code}", "type": "infra_error"}},
            )

        async with (
            MockOpenAIServer(_respond) as oai,
            start_harness_subprocess(
                REPO_ROOT,
                model_name="mock-model",
                base_url=oai.base_url,
            ) as (ws_url, _port),
        ):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Reply once ready.",
                workdir=workdir,
            )

        assert outcome.ended_type == "error"
        assert len(oai.requests) == 1
        transcript = "\n".join(outcome.logs)
        assert f"INFRA_ERROR status={status}" in transcript
        telemetry = parse_telemetry_from_transcript(transcript)
        assert telemetry["infra_error"] is True
        assert telemetry["infra_error_status"] == status
        assert telemetry["finish_reason"] == "infra_error"
        assert telemetry["retries"] == 0


async def test_claude_cache_control_and_argon_effort(tmp_path: pathlib.Path) -> None:
    """Verifies Claude cache_control marks + max effort vs Argon high effort."""
    for model_name, expected_effort, expect_cache in [
        ("claude-opus-5-5", "max", True),
        ("gemini-4-argon", "high", False),
    ]:
        workdir = tmp_path / model_name
        workdir.mkdir()

        def _respond(_req: dict[str, Any], call_idx: int) -> MockResponseSpec:
            if call_idx == 0:
                return MockResponseSpec(
                    tool_calls=[
                        {
                            "name": "write_file",
                            "arguments": json.dumps({"path": "out.txt", "content": "ok\n"}),
                        }
                    ]
                )
            return MockResponseSpec(text="Done.")

        async with (
            MockOpenAIServer(_respond) as oai,
            start_harness_subprocess(
                REPO_ROOT,
                model_name=model_name,
                base_url=oai.base_url,
            ) as (ws_url, _port),
        ):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Write out.txt.",
                workdir=workdir,
            )

        assert outcome.ended_type == "done"
        req_msgs = oai.requests[-1]["messages"]
        assert oai.requests[-1]["reasoning_effort"] == expected_effort
        if expect_cache:
            assert req_msgs[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
            assert req_msgs[-1]["content"][0]["cache_control"] == {"type": "ephemeral"}
        else:
            assert isinstance(req_msgs[0]["content"], str)


async def test_graceful_cancel_handling(tmp_path: pathlib.Path) -> None:
    """Verifies mid-stream cancel sends done cleanly within the evaluator grace window."""
    workdir = tmp_path / "cancel_work"
    workdir.mkdir()

    def _slow_respond(_req: dict[str, Any], _call_idx: int) -> MockResponseSpec:
        return MockResponseSpec(text="Partial slow response.", delay_sec=10.0)

    async with (
        MockOpenAIServer(_slow_respond) as oai,
        start_harness_subprocess(
            REPO_ROOT,
            model_name="mock-model",
            base_url=oai.base_url,
        ) as (ws_url, _port),
    ):
        outcome = await MockEvaluator().run_session(
            ws_url,
            instruction="Slow task to cancel.",
            workdir=workdir,
            timeout_sec=300,
            cancel_after_sec=0.5,
        )

    assert outcome.ended_type == "done"
    assert outcome.final_message
    assert outcome.wall_time_sec < 6.0
