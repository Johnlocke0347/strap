"""Tests for IFC parity, explicit path & container validator, AI Studio routing, and preflight."""

from __future__ import annotations

import json
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
import yaml

from eval.mock_env import (
    MockEvaluator,
    MockOpenAIServer,
    MockResponseSpec,
    start_harness_subprocess,
)
from eval.verifier_parser import parse_telemetry_from_transcript
from harness import hooks, ifc_validate
from scripts import analyze as analyze_script
from scripts import collect_results as collect_script
from scripts import preflight as preflight_script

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

VALID_IFC = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('model.ifc','2026-11-21T00:00:00',(''),(''),'','','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#1=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
#5=IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.);
#6=IFCUNITASSIGNMENT((#1,#5));
#2=IFCPROJECT('1lXF4C$jXBsAD$f8IpBH0l',#3,'ValidProj',$,$,$,$,(#4),#6);
#3=IFCOWNERHISTORY(#7,#8,$,.ADDED.,$,$,$,0);
#4=IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,#9,$);
#7=IFCPERSONANDORGANIZATION(#10,#11,$);
#8=IFCAPPLICATION(#11,'1.0','Test','Test');
#9=IFCAXIS2PLACEMENT3D(#12,#13,#14);
#10=IFCPERSON($,'Eng',$,$,$,$,$,$);
#11=IFCORGANIZATION($,'Org',$,$,$);
#12=IFCCARTESIANPOINT((0.,0.,0.));
#13=IFCDIRECTION((0.,0.,1.));
#14=IFCDIRECTION((1.,0.,0.));
#15=IFCBUILDING('107qwQvHb1puCtejP3qw6s',#3,'B1',$,$,#16,#17,$,.ELEMENT.,$,$,$);
#16=IFCLOCALPLACEMENT($,#9);
#17=IFCPRODUCTDEFINITIONSHAPE($,$,(#18));
#18=IFCSHAPEREPRESENTATION(#4,'Body','SweptSolid',(#19));
#19=IFCEXTRUDEDAREASOLID(#20,#9,#13,9.);
#20=IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,#21);
#21=IFCINDEXEDPOLYCURVE(#22,(IFCLINEINDEX((1,2,3,4,1))),$);
#22=IFCCARTESIANPOINTLIST2D(((0.,0.),(10.,0.),(10.,10.),(0.,10.)));
#23=IFCRELAGGREGATES('0wwycbEKfAaAnqlHQK9hBC',#3,$,$,#2,(#15));
ENDSEC;
END-ISO-10303-21;
"""


def test_ifc_validator_tier0_and_autofix_parity(tmp_path: pathlib.Path) -> None:
    """Bad IFC flags units+no_body+guids; autofix repairs units/guids; valid IFC passes."""
    bad_path = tmp_path / "bad.ifc"
    bad_path.write_text(BAD_IFC, encoding="utf-8")

    rep_bad = ifc_validate.report(str(bad_path), display_path="out/a.ifc", tier0_only=True)
    assert rep_bad["ok"] is False
    assert rep_bad["tier1_ifcopenshell"] == "unavailable"
    codes = {e["code"] for e in rep_bad["errors"]}
    assert {
        "units:not_unit_assignment",
        "guid:invalid",
        "geometry:no_body",
        "placement:missing",
    } <= codes

    fixed_text, log = ifc_validate.autofix(BAD_IFC)
    assert any("UnitsInContext -> #6" in entry for entry in log)
    fixed_path = tmp_path / "fixed.ifc"
    fixed_path.write_text(fixed_text, encoding="utf-8")

    rep_fixed = ifc_validate.report(str(fixed_path), tier0_only=True)
    assert rep_fixed["ok"] is False
    fixed_codes = {e["code"] for e in rep_fixed["errors"]}
    assert "units:not_unit_assignment" not in fixed_codes
    assert "guid:invalid" not in fixed_codes
    assert "geometry:no_body" in fixed_codes

    valid_path = tmp_path / "valid.ifc"
    valid_path.write_text(VALID_IFC, encoding="utf-8")
    assert ifc_validate.main(["--tier0-only", str(valid_path)]) == 0
    assert ifc_validate.main(["--tier0-only", str(bad_path)]) == 1


def test_real_failed_and_canary_ifc_parity_when_cached(tmp_path: pathlib.Path) -> None:
    """Verifies Tier 0 parity on cached failed model.ifc and official canary model.ifc."""
    saved_bad = pathlib.Path(
        "/home/vscode/.cache/plebench/runs/phase1-openrouter-smoke/ple_run_1/artifacts/"
        "data-center-site-model/files/app/files/frontier__DCBim__p6_002/submission/model.ifc"
    )
    canary = pathlib.Path(
        "/home/vscode/.cache/plebench/tasks/e0c21fa558c3127785656398e3b3bd7da5e5a5a6/tasks/"
        "data-center-site-model/tests/canary/model.ifc"
    )
    if saved_bad.is_file():
        rep_bad = ifc_validate.report(str(saved_bad), tier0_only=True)
        assert rep_bad["ok"] is False
        assert {"units:not_unit_assignment", "geometry:no_body", "guid:invalid"} <= {
            e["code"] for e in rep_bad["errors"]
        }
        fixed_text, _ = ifc_validate.autofix(saved_bad.read_text(encoding="utf-8"))
        fixed_p = tmp_path / "saved_fixed.ifc"
        fixed_p.write_text(fixed_text, encoding="utf-8")
        rep_fixed = ifc_validate.report(str(fixed_p), tier0_only=True)
        assert rep_fixed["ok"] is False
        assert "geometry:no_body" in {e["code"] for e in rep_fixed["errors"]}

    if canary.is_file():
        rep_canary = ifc_validate.report(str(canary), tier0_only=True)
        assert rep_canary["ok"] is True
        assert rep_canary["errors"] == []


async def test_validate_ifc_requires_explicit_path_and_no_instruction_sniffing(
    tmp_path: pathlib.Path,
) -> None:
    """Confirms validate_ifc requires path and validate_gate ignores untouched instruction IFC."""
    assert not hasattr(hooks, "DEFAULT_IFC_PATH")
    assert "path" in hooks.VALIDATE_IFC_TOOL["function"]["parameters"]["required"]

    ifc_dir = tmp_path / "untouched"
    (ifc_dir / "out").mkdir(parents=True)
    (ifc_dir / "out" / "notes.txt").write_text("non-ifc workspace\n", encoding="utf-8")

    # Even though instruction mentions .ifc, workspace has no .ifc files -> gate skips!
    def stop_without_touch(_req: dict[str, Any], _idx: int) -> MockResponseSpec:
        return MockResponseSpec(text="Did not write any IFC file.", finish_reason="stop")

    async with MockOpenAIServer(stop_without_touch) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate"},
        ) as (ws_url, _):
            out = await MockEvaluator().run_session(
                ws_url,
                instruction="Inspect out/bad.ifc and explain what is missing.",
                workdir=ifc_dir,
            )

    assert out.ended_type == "done"
    telem = parse_telemetry_from_transcript("\n".join(out.logs))
    assert telem["repair_attempts"] == 0
    assert telem["turns"] == 1


async def test_serve_mode_explicit_path_and_validate_gate(tmp_path: pathlib.Path) -> None:
    """Confirms baseline vs validate vs validate_gate on touched arbitrary path."""
    work_dir = tmp_path / "work"
    (work_dir / "custom_out").mkdir(parents=True)
    (work_dir / "custom_out" / "campus.ifc").write_text(BAD_IFC, encoding="utf-8")
    prompts: list[str] = []

    def responder(req: dict[str, Any], idx: int) -> MockResponseSpec:
        prompts.append(str(req["messages"][-1]["content"]))
        if idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {"name": "validate_ifc", "arguments": '{"path":"custom_out/campus.ifc"}'}
                ],
                finish_reason="tool_calls",
            )
        if idx == 1:
            return MockResponseSpec(text="Attempt early stop.", finish_reason="stop")
        if idx == 2:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps(
                            {"path": "custom_out/campus.ifc", "content": VALID_IFC}
                        ),
                    }
                ],
                finish_reason="tool_calls",
            )
        return MockResponseSpec(text="Fixed custom_out/campus.ifc.", finish_reason="stop")

    async with MockOpenAIServer(responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={
                "HARNESS_MODE": "validate_gate",
                "VALIDATOR_WHERE": "serve",
                "HARNESS_ROUTER": "openrouter",
                "HARNESS_ROUTE_TIER": "free",
            },
        ) as (ws_url, _):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Validate and fix the IFC file.",
                workdir=work_dir,
            )

    assert outcome.ended_type == "done"
    assert "repair attempt 1/5" in prompts[2]
    assert "geometry:no_body" in prompts[2]
    telem = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telem["validate_ifc_calls"] == 1
    assert telem["repair_attempts"] == 1
    assert telem["validator_where"] == "serve"
    assert telem["router"] == "openrouter"
    assert telem["route_tier"] == "free"


async def test_container_validator_mode_injects_script_runs_bash_and_gates(
    tmp_path: pathlib.Path,
) -> None:
    """VALIDATOR_WHERE=container writes script to container, hides validate_ifc tool, and gates."""
    work_dir = tmp_path / "container_mode"
    work_dir.mkdir()
    seen_tools: list[list[str]] = []
    seen_sys: list[str] = []
    bash_outputs: list[str] = []
    prompts: list[str] = []

    def responder(req: dict[str, Any], idx: int) -> MockResponseSpec:
        seen_tools.append([t["function"]["name"] for t in req.get("tools") or []])
        seen_sys.append(str(req["messages"][0]["content"]))
        prompts.append(str(req["messages"][-1]["content"]))
        if idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps({"path": "out/site.ifc", "content": BAD_IFC}),
                    }
                ],
                finish_reason="tool_calls",
            )
        if idx == 1:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "bash",
                        "arguments": json.dumps(
                            {
                                "command": (
                                    f"python3 {hooks.CONTAINER_VALIDATOR_PATH} "
                                    "--tier0-only out/site.ifc"
                                )
                            }
                        ),
                    }
                ],
                finish_reason="tool_calls",
            )
        if idx == 2:
            bash_outputs.append(str(req["messages"][-1]["content"]))
            return MockResponseSpec(text="Trying to finish invalid.", finish_reason="stop")
        if idx == 3:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps({"path": "out/site.ifc", "content": VALID_IFC}),
                    }
                ],
                finish_reason="tool_calls",
            )
        return MockResponseSpec(text="Valid IFC written.", finish_reason="stop")

    async with MockOpenAIServer(responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate", "VALIDATOR_WHERE": "container"},
        ) as (ws_url, _):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Build a valid IFC.",
                workdir=work_dir,
            )

    assert outcome.ended_type == "done"
    assert "validate_ifc" not in seen_tools[0]
    assert hooks.CONTAINER_VALIDATOR_PATH in seen_sys[0]
    assert bash_outputs and '"ok": false' in bash_outputs[0]
    assert "repair attempt 1/5" in prompts[3]
    assert hooks.CONTAINER_VALIDATOR_PATH in prompts[3]
    telem = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telem["validator_where"] == "container"
    assert telem["validate_ifc_calls"] == 1
    assert telem["repair_attempts"] == 1


async def test_max_turns_cap_stops_cleanly(tmp_path: pathlib.Path) -> None:
    """Confirms MAX_TURNS stops the loop cleanly after N completed model turns."""

    def always_bash(_req: dict[str, Any], idx: int) -> MockResponseSpec:
        return MockResponseSpec(
            tool_calls=[{"name": "bash", "arguments": json.dumps({"command": f"echo {idx}"})}],
            finish_reason="tool_calls",
        )

    async with MockOpenAIServer(always_bash) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={"MAX_TURNS": "2"},
        ) as (ws_url, _):
            outcome = await MockEvaluator().run_session(
                ws_url, instruction="Keep running bash.", workdir=tmp_path
            )

    assert outcome.ended_type == "done"
    assert len(oai.requests) == 2
    telem = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telem["turns"] == 2
    assert telem["finish_reason"] == "max_turns"


def test_pinned_proxy_yamls_free_paid_and_aistudio() -> None:
    """Confirms pinned proxy YAMLs (including Cerebras) have no fallbacks & valid submission."""
    cases = [
        (
            "litellm_pinned.yaml",
            "gemma-4-26b",
            "gemma-4-26b-judge",
            "openrouter/google/gemma-4-26b-a4b-it:free",
            "os.environ/OPENROUTER_API_KEY",
            2,
        ),
        (
            "litellm_pinned_paid.yaml",
            "gemma-4-26b",
            "gemma-4-26b-judge",
            "openrouter/google/gemma-4-26b-a4b-it",
            "os.environ/OPENROUTER_API_KEY",
            2,
        ),
        (
            "litellm_pinned_aistudio.yaml",
            "gemma-4-26b",
            "gemma-4-26b-judge",
            "gemini/gemma-4-26b-a4b-it",
            "os.environ/GEMINI_API_KEY",
            2,
        ),
        (
            "litellm_pinned_cerebras.yaml",
            "gpt-oss-120b",
            "gpt-oss-120b-judge",
            "cerebras/gpt-oss-120b",
            "os.environ/CEREBRAS_API_KEY",
            4,
        ),
    ]
    for fname, alias, judge_alias, expected_target, expected_key, max_retries in cases:
        pinned = yaml.safe_load((REPO_ROOT / "scripts" / fname).read_text(encoding="utf-8"))
        router = pinned.get("router_settings") or {}
        assert "fallbacks" not in router
        assert pinned["litellm_settings"]["num_retries"] <= max_retries
        models = {m["model_name"]: m["litellm_params"] for m in pinned["model_list"]}
        assert models[alias]["model"] == expected_target
        assert models[alias]["api_key"] == expected_key
        assert models[judge_alias]["model"] == expected_target

    cerebras_cfg = yaml.safe_load(
        (REPO_ROOT / "scripts" / "litellm_pinned_cerebras.yaml").read_text(encoding="utf-8")
    )
    c_params = cerebras_cfg["model_list"][0]["litellm_params"]
    assert c_params["rpm"] == 5
    assert c_params["tpm"] == 30000
    assert c_params["extra_headers"]["X-Cerebras-3rd-Party-Integration"] == "litellm"

    sub = yaml.safe_load((REPO_ROOT / "submission.yaml").read_text(encoding="utf-8"))
    assert sub["model_api"] == "google-cloud/gpt-oss-120b"
    assert sub["env"]["COMPACT_AT_TOKENS"] == "150000"
    assert sub["env"]["MAX_OUTPUT_TOKENS"] == "32000"
    assert "MAX_TURNS" not in sub["env"]
    assert "REASONING_EFFORT" not in sub["env"]

    exp_env = preflight_script.parse_env_file(REPO_ROOT / "scripts" / "exp_cerebras.conf")
    assert exp_env["COMPACT_AT_TOKENS"] == "48000"
    assert exp_env["MAX_OUTPUT_TOKENS"] == "12288"
    assert exp_env["MAX_TURNS"] == "40"
    assert exp_env["REASONING_EFFORT"] == "medium"
    reqs = (REPO_ROOT / "harness" / "requirements.txt").read_text(encoding="utf-8")
    assert "ifcopenshell" in reqs


def test_collect_and_analyze_exclude_infra_and_price_tiers(tmp_path: pathlib.Path) -> None:
    """Excludes infra_error trials and prices free-aistudio as $0."""
    trials = [
        (
            "baseline",
            "t1",
            {"combined_score": 0.0, "valid": 0.0, "verdict": "EXTRACTION_FAILED"},
            {
                "model": "gemma-4-26b",
                "infra_error": True,
                "infra_error_status": 429,
                "router": "openrouter",
                "route_tier": "free",
            },
        ),
        (
            "baseline",
            "t2",
            {"combined_score": 0.25, "valid": 0.0, "verdict": "INFEASIBLE"},
            {
                "model": "gemma-4-26b",
                "infra_error": False,
                "router": "google-direct",
                "route_tier": "free-aistudio",
                "input_tokens": 5000,
                "output_tokens": 500,
            },
        ),
        (
            "validate_gate",
            "t3",
            {"combined_score": 1.0, "valid": 1.0, "verdict": "FEASIBLE"},
            {
                "model": "gemma-4-26b",
                "infra_error": False,
                "router": "openrouter",
                "route_tier": "paid",
                "input_tokens": 1000,
                "output_tokens": 500,
            },
        ),
    ]
    jsonl_path = tmp_path / "trials.jsonl"
    for arm, name, metrics, telem in trials:
        arm_dir = tmp_path / arm / name
        (arm_dir / "verifier").mkdir(parents=True)
        (arm_dir / "agent").mkdir(parents=True)
        (arm_dir / "verifier" / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
        (arm_dir / "agent" / "log.txt").write_text(
            f"[TELEMETRY_SUMMARY] {json.dumps(telem)}\n", encoding="utf-8"
        )
    all_rows: list[dict[str, Any]] = []
    for arm in ("baseline", "validate_gate"):
        rows = collect_script.collect_rows(str(tmp_path / arm), arm)
        all_rows.extend(rows)
        with jsonl_path.open("a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    assert all_rows[1]["cost_est_usd"] == 0.0
    assert all_rows[2]["cost_est_usd"] > 0.0
    summary = analyze_script.analyze_files([str(jsonl_path)])
    assert "Excluded infra_error trials total: 1" in summary
    assert "validate_gate vs baseline (excl. infra_error): gate pass 1/1 vs 0/1" in summary


def test_preflight_quota_gate_and_proxy_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    """Confirms quota gate blocks <60 free requests and proxy preflight returns model string."""
    calls: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            calls.append(self.path)
            status = 200 if len(calls) == 1 else 429
            body = {"model": "gemma-4-26b"} if status == 200 else {"error": "rate_limit"}
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    with monkeypatch.context() as mc:
        mc.setattr(
            preflight_script,
            "_http_json",
            lambda *_a, **_kw: (
                200,
                {
                    "data": {
                        "is_free_tier": True,
                        "free_model_daily_requests": {"used": 5, "limit": 50, "remaining": 45},
                    }
                },
            ),
        )
        with pytest.raises(preflight_script.PreflightError):
            preflight_script.check_openrouter_key_quota("dummy-key", min_free_requests=60)

        paid_ok = preflight_script.check_openrouter_key_quota(
            "dummy-key", min_free_requests=60, route_tier="paid"
        )
        assert paid_ok["free_model_daily_requests"]["remaining"] == 45

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        res = preflight_script.preflight_proxy_completion(base, "sk-test", "gemma-4-26b")
        assert res["returned_model"] == "gemma-4-26b"
        with pytest.raises(preflight_script.PreflightError) as exc_info:
            preflight_script.preflight_proxy_completion(base, "sk-test", "gemma-4-26b")
        assert exc_info.value.status_code == 429
    finally:
        srv.shutdown()
        srv.server_close()


def test_scale_parity_bad_and_good_ifc(tmp_path: pathlib.Path) -> None:
    """Confirms Tier-0 scale check passes normal metre IFC and flags bad-scale IFCs."""
    good_p = tmp_path / "good.ifc"
    good_p.write_text(VALID_IFC, encoding="utf-8")
    good_rep = ifc_validate.report(str(good_p), tier0_only=True)
    assert good_rep["ok"] is True

    bad_huge_ifc = VALID_IFC.replace(
        "((0.,0.),(10.,0.),(10.,10.),(0.,10.))",
        "((0.,0.),(10000.,0.),(10000.,10000.),(0.,10000.))",
    ).replace(",9.);", ",9000.);")
    assert bad_huge_ifc != VALID_IFC
    huge_p = tmp_path / "huge.ifc"
    huge_p.write_text(bad_huge_ifc, encoding="utf-8")
    huge_rep = ifc_validate.report(str(huge_p), tier0_only=True)
    assert huge_rep["ok"] is False
    assert any(e["code"] == "scale:scale_implausible" for e in huge_rep["errors"])

    bad_tiny_ifc = VALID_IFC.replace(
        "((0.,0.),(10.,0.),(10.,10.),(0.,10.))",
        "((0.,0.),(0.01,0.),(0.01,0.01),(0.,0.01))",
    )
    assert bad_tiny_ifc != VALID_IFC
    tiny_p = tmp_path / "tiny.ifc"
    tiny_p.write_text(bad_tiny_ifc, encoding="utf-8")
    tiny_rep = ifc_validate.report(str(tiny_p), tier0_only=True)
    assert tiny_rep["ok"] is False
    assert any(e["code"] == "scale:scale_implausible" for e in tiny_rep["errors"])

    ratio_rep = ifc_validate.report(str(good_p), tier0_only=True, ref_extent=320.0)
    assert ratio_rep["ok"] is False
    assert any(e["code"] == "scale:scale_implausible" for e in ratio_rep["errors"])


async def test_validate_gate_blocks_readonly_session_with_bad_existing_ifc(
    tmp_path: pathlib.Path,
) -> None:
    """A session that only read_file's a bad existing model.ifc must still be gated."""
    work_dir = tmp_path / "readonly_gate"
    (work_dir / "submission").mkdir(parents=True)
    (work_dir / "submission" / "model.ifc").write_text(BAD_IFC, encoding="utf-8")

    prompts: list[str] = []

    def responder(req: dict[str, Any], idx: int) -> MockResponseSpec:
        prompts.append(str(req["messages"][-1]["content"]))
        if idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {"name": "read_file", "arguments": json.dumps({"path": "submission/model.ifc"})}
                ],
                finish_reason="tool_calls",
            )
        if idx == 1:
            return MockResponseSpec(
                text="Left submission/model.ifc unchanged.", finish_reason="stop"
            )
        if idx == 2:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps(
                            {"path": "submission/model.ifc", "content": VALID_IFC}
                        ),
                    }
                ],
                finish_reason="tool_calls",
            )
        return MockResponseSpec(text="Repaired submission/model.ifc.", finish_reason="stop")

    async with MockOpenAIServer(responder) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gpt-oss-120b",
            base_url=oai.base_url,
            extra_env={
                "HARNESS_MODE": "validate_gate",
                "VALIDATOR_WHERE": "container",
                "COMPACT_AT_TOKENS": "48000",
                "MAX_OUTPUT_TOKENS": "12288",
                "MAX_TURNS": "40",
                "REASONING_EFFORT": "medium",
            },
        ) as (ws_url, _):
            outcome = await MockEvaluator().run_session(
                ws_url,
                instruction="Inspect and finalize deliverables.",
                workdir=work_dir,
            )

    assert outcome.ended_type == "done"
    assert "repair attempt 1/5" in prompts[2]
    telem = parse_telemetry_from_transcript("\n".join(outcome.logs))
    assert telem["repair_attempts"] == 1
    assert telem["compact_at_tokens"] == 48000
    assert telem["max_output_tokens"] == 12288
    assert telem["max_turns"] == 40
    assert telem["reasoning_effort"] == "medium"
