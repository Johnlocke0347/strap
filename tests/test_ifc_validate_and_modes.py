"""Tests for harness/ifc_validate.py, HARNESS_MODE modes, telemetry, and pinned proxy."""

from __future__ import annotations

import json
import pathlib
from typing import Any

import yaml

from eval.mock_env import (
    MockEvaluator,
    MockOpenAIServer,
    MockResponseSpec,
    start_harness_subprocess,
)
from eval.verifier_parser import parse_telemetry_from_transcript
from harness import ifc_validate

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

BAD_IFC = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('model.ifc','2026-11-20T00:00:00',(''),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
#5=IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.);
#6=IFCUNITASSIGNMENT((#1,#5));
#2=IFCPROJECT('bad_proj',#3,'P6',$,$,$,$,(#4),#5);
#3=IFCOWNERHISTORY(#7,#8,$,.ADDED.,$,$,$,0);
#4=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,#9,$);
#7=IFCPERSONANDORGANIZATION(#10,#11,$);
#8=IFCAPPLICATION(#11,'1.0','Test','Test');
#9=IFCAXIS2PLACEMENT3D(#12,$,$);
#10=IFCPERSON($,'Eng',$,$,$,$,$,$);
#11=IFCORGANIZATION($,'Org',$,$,$);
#12=IFCCARTESIANPOINT((0.,0.,0.));
#15=IFCBUILDING('DH_P1',#3,'DH',$,$,$,$,$,.ELEMENT.,$,$,$);
#16=IFCRELAGGREGATES('placeholder',#3,$,$,#2,(#15));
#17=IFCCARTESIANPOINTLIST2D(((0,0),(10,0),(10,10),(0,10)));
ENDSEC;
END-ISO-10303-21;
"""


def test_ifc_validator_flags_bad_units_and_guids_then_passes_after_autofix(
    tmp_path: pathlib.Path,
) -> None:
    """Confirms validator flags UnitsInContext & GlobalIds on bad IFC and passes after autofix."""
    bad_path = tmp_path / "bad.ifc"
    bad_path.write_text(BAD_IFC, encoding="utf-8")

    rep_bad = ifc_validate.report(str(bad_path), display_path="submission/model.ifc")
    assert rep_bad["ok"] is False
    assert rep_bad["file"] == "submission/model.ifc"
    codes = {e["code"] for e in rep_bad["errors"]}
    assert "units:not_unit_assignment" in codes
    assert "guid:invalid" in codes
    warn_codes = {w["code"] for w in rep_bad["warnings"]}
    assert "step:integer_for_real" in warn_codes

    fixed_text, log = ifc_validate.autofix(BAD_IFC)
    assert any("UnitsInContext -> #6" in entry for entry in log)
    fixed_path = tmp_path / "fixed.ifc"
    fixed_path.write_text(fixed_text, encoding="utf-8")

    rep_fixed = ifc_validate.report(str(fixed_path))
    assert rep_fixed["ok"] is True
    assert rep_fixed["errors"] == []
    assert rep_fixed["warnings"] == []


async def test_baseline_mode_excludes_validate_ifc_and_keeps_prompt(
    tmp_path: pathlib.Path,
) -> None:
    """Confirms baseline mode exposes only the 4 base tools and unchanged system prompt."""
    seen_tools: list[list[str]] = []
    seen_sys: list[str] = []

    def responder(req: dict[str, Any], _idx: int) -> MockResponseSpec:
        seen_tools.append([t["function"]["name"] for t in req.get("tools") or []])
        seen_sys.append(str(req["messages"][0]["content"]))
        return MockResponseSpec(text="Baseline complete.", finish_reason="stop")

    async with MockOpenAIServer(responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemini-3.8-flash",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "baseline"},
        ) as (ws_url, _):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Build submission/model.ifc.",
                workdir=tmp_path,
            )

    assert outcome.ended_type == "done"
    assert "validate_ifc" not in seen_tools[0]
    assert "validate_ifc" not in seen_sys[0]
    telem = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telem["harness_mode"] == "baseline"
    assert telem["response_model"] == "gemini-3.8-flash"
    assert telem["validate_ifc_calls"] == 0
    assert telem["repair_attempts"] == 0


async def test_validate_mode_exposes_tool_and_allows_finish_even_if_invalid(
    tmp_path: pathlib.Path,
) -> None:
    """Confirms validate mode exposes validate_ifc, reads from container, and does not block."""
    ifc_file = tmp_path / "submission" / "model.ifc"
    ifc_file.parent.mkdir(parents=True, exist_ok=True)
    ifc_file.write_text(BAD_IFC, encoding="utf-8")

    seen_tools: list[list[str]] = []
    seen_sys: list[str] = []
    tool_outputs: list[str] = []

    def responder(req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        seen_tools.append([t["function"]["name"] for t in req.get("tools") or []])
        seen_sys.append(str(req["messages"][0]["content"]))
        if call_idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {"name": "validate_ifc", "arguments": '{"path":"submission/model.ifc"}'}
                ],
                finish_reason="tool_calls",
            )
        tool_outputs.append(str(req["messages"][-1]["content"]))
        return MockResponseSpec(text="Finished without repairing.", finish_reason="stop")

    async with MockOpenAIServer(responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemini-3.8-flash",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate"},
        ) as (ws_url, _):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Inspect submission/model.ifc.",
                workdir=tmp_path,
            )

    assert outcome.ended_type == "done"
    assert "validate_ifc" in seen_tools[0]
    assert "validate_ifc" in seen_sys[0]
    assert tool_outputs and "units:not_unit_assignment" in tool_outputs[0]
    telem = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telem["harness_mode"] == "validate"
    assert telem["validate_ifc_calls"] == 1
    assert telem["repair_attempts"] == 0


async def test_validate_gate_blocks_until_repaired_and_logs_telemetry(
    tmp_path: pathlib.Path,
) -> None:
    """Confirms validate_gate refuses done on invalid IFC, prompts repair, then allows done."""
    ifc_file = tmp_path / "submission" / "model.ifc"
    ifc_file.parent.mkdir(parents=True, exist_ok=True)
    ifc_file.write_text(BAD_IFC, encoding="utf-8")
    fixed_text, _ = ifc_validate.autofix(BAD_IFC)

    prompts_seen: list[str] = []

    def responder(req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        prompts_seen.append(str(req["messages"][-1]["content"]))
        if call_idx == 0:
            return MockResponseSpec(text="All done!", finish_reason="stop")
        if call_idx == 1:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps(
                            {"path": "submission/model.ifc", "content": fixed_text}
                        ),
                    }
                ],
                finish_reason="tool_calls",
            )
        return MockResponseSpec(
            text="Repaired and verified submission/model.ifc.", finish_reason="stop"
        )

    async with MockOpenAIServer(responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemini-3.8-flash",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate"},
        ) as (ws_url, _):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Deliver valid IFC at submission/model.ifc.",
                workdir=tmp_path,
            )

    assert outcome.ended_type == "done"
    assert "repair attempt 1/5" in prompts_seen[1]
    assert "units:not_unit_assignment" in prompts_seen[1]
    telem = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telem["harness_mode"] == "validate_gate"
    assert telem["repair_attempts"] == 1
    assert telem["response_model"] == "gemini-3.8-flash"


async def test_validate_gate_caps_at_five_repairs_and_skips_non_ifc(
    tmp_path: pathlib.Path,
) -> None:
    """Confirms 5-attempt cap in validate_gate and non-blocking behavior on non-IFC tasks."""
    bad_dir = tmp_path / "bad_task"
    bad_ifc = bad_dir / "submission" / "model.ifc"
    bad_ifc.parent.mkdir(parents=True, exist_ok=True)
    bad_ifc.write_text(BAD_IFC, encoding="utf-8")

    calls_seen = 0

    def stub_responder(_req: dict[str, Any], _idx: int) -> MockResponseSpec:
        nonlocal calls_seen
        calls_seen += 1
        return MockResponseSpec(text="Claiming done anyway.", finish_reason="stop")

    async with MockOpenAIServer(stub_responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemini-3.8-flash",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate"},
        ) as (ws_url, _):
            out_cap = await MockEvaluator().run_session(
                ws_url,
                instruction="Deliver submission/model.ifc.",
                workdir=bad_dir,
            )

    assert out_cap.ended_type == "done"
    assert calls_seen == 6
    telem_cap = parse_telemetry_from_transcript("\n".join(out_cap.logs))
    assert telem_cap["repair_attempts"] == 5

    plain_dir = tmp_path / "plain_task"
    plain_dir.mkdir()

    def plain_responder(_req: dict[str, Any], idx: int) -> MockResponseSpec:
        if idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {"name": "write_file", "arguments": '{"path":"hello.txt","content":"hi"}'}
                ],
                finish_reason="tool_calls",
            )
        return MockResponseSpec(text="Wrote hello.txt.", finish_reason="stop")

    async with MockOpenAIServer(plain_responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemini-3.8-flash",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate"},
        ) as (ws_url, _):
            out_plain = await MockEvaluator().run_session(
                ws_url,
                instruction="Write hello.txt.",
                workdir=plain_dir,
            )

    assert out_plain.ended_type == "done"
    telem_plain = parse_telemetry_from_transcript("\n".join(out_plain.logs))
    assert telem_plain["repair_attempts"] == 0


def test_pinned_proxy_yaml_has_no_fallbacks_and_matches_submission() -> None:
    """Confirms pinned YAML routes gemma-4-26b via OpenRouter with zero fallbacks."""
    pinned_text = (REPO_ROOT / "scripts" / "litellm_pinned.yaml").read_text(encoding="utf-8")
    pinned = yaml.safe_load(pinned_text)
    assert "router_settings" not in pinned or "fallbacks" not in pinned.get("router_settings", {})
    models = {m["model_name"]: m["litellm_params"] for m in pinned["model_list"]}
    assert models["gemma-4-26b"]["model"] == "openrouter/google/gemma-4-26b-a4b-it:free"
    assert models["gemma-4-26b"]["api_key"] == "os.environ/OPENROUTER_API_KEY"
    assert models["gemma-4-26b-judge"]["model"] == "openrouter/google/gemma-4-26b-a4b-it:free"
    assert models["gemma-4-26b-judge"]["api_key"] == "os.environ/OPENROUTER_API_KEY"

    sub = yaml.safe_load((REPO_ROOT / "submission.yaml").read_text(encoding="utf-8"))
    assert sub["model_api"] == "google-cloud/gemma-4-26b"

    reqs = (REPO_ROOT / "harness" / "requirements.txt").read_text(encoding="utf-8")
    assert "ifcopenshell" in reqs
