"""Tests for IFC parity validation, harness modes, routing, infra exclusion, and preflight."""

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
from harness import ifc_validate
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


def test_ifc_validator_flags_bad_units_no_body_guids_and_keeps_no_body_after_autofix(
    tmp_path: pathlib.Path,
) -> None:
    """Original failed IFC flags units + no_body + guids; autofix repairs units/guids only."""
    bad_path = tmp_path / "bad.ifc"
    bad_path.write_text(BAD_IFC, encoding="utf-8")

    rep_bad = ifc_validate.report(str(bad_path), display_path="submission/model.ifc")
    assert rep_bad["ok"] is False
    assert rep_bad["file"] == "submission/model.ifc"
    codes = {e["code"] for e in rep_bad["errors"]}
    expected_bad = {
        "units:not_unit_assignment",
        "guid:invalid",
        "geometry:no_body",
        "placement:missing",
    }
    assert expected_bad <= codes

    fixed_text, log = ifc_validate.autofix(BAD_IFC)
    assert any("UnitsInContext -> #6" in entry for entry in log)
    fixed_path = tmp_path / "fixed.ifc"
    fixed_path.write_text(fixed_text, encoding="utf-8")

    rep_fixed = ifc_validate.report(str(fixed_path))
    assert rep_fixed["ok"] is False
    fixed_codes = {e["code"] for e in rep_fixed["errors"]}
    assert "units:not_unit_assignment" not in fixed_codes
    assert "guid:invalid" not in fixed_codes
    assert "geometry:no_body" in fixed_codes
    assert "placement:missing" in fixed_codes

    valid_path = tmp_path / "valid.ifc"
    valid_path.write_text(VALID_IFC, encoding="utf-8")
    rep_valid = ifc_validate.report(str(valid_path))
    assert rep_valid["ok"] is True
    assert rep_valid["errors"] == []


def test_real_failed_and_canary_ifc_parity_when_cached(tmp_path: pathlib.Path) -> None:
    """Verifies parity on cached dev failed model.ifc, autofix, and official canary model.ifc."""
    saved_bad = pathlib.Path(
        "/home/vscode/.cache/plebench/runs/phase1-openrouter-smoke/ple_run_1/artifacts/"
        "data-center-site-model/files/app/files/frontier__DCBim__p6_002/submission/model.ifc"
    )
    canary = pathlib.Path(
        "/home/vscode/.cache/plebench/tasks/e0c21fa558c3127785656398e3b3bd7da5e5a5a6/tasks/"
        "data-center-site-model/tests/canary/model.ifc"
    )
    if saved_bad.is_file():
        rep_bad = ifc_validate.report(str(saved_bad))
        assert rep_bad["ok"] is False
        bad_codes = {e["code"] for e in rep_bad["errors"]}
        assert {"units:not_unit_assignment", "geometry:no_body", "guid:invalid"} <= bad_codes

        fixed_text, _ = ifc_validate.autofix(saved_bad.read_text(encoding="utf-8"))
        fixed_p = tmp_path / "saved_fixed.ifc"
        fixed_p.write_text(fixed_text, encoding="utf-8")
        rep_fixed = ifc_validate.report(str(fixed_p))
        assert rep_fixed["ok"] is False
        fixed_codes = {e["code"] for e in rep_fixed["errors"]}
        assert "units:not_unit_assignment" not in fixed_codes
        assert "guid:invalid" not in fixed_codes
        assert "geometry:no_body" in fixed_codes

    if canary.is_file():
        rep_canary = ifc_validate.report(str(canary))
        assert rep_canary["ok"] is True
        assert rep_canary["errors"] == []


async def test_baseline_and_validate_modes(tmp_path: pathlib.Path) -> None:
    """Confirms baseline excludes validate_ifc while validate exposes it and logs routing."""
    base_dir = tmp_path / "base"
    base_dir.mkdir()
    seen_tools: list[list[str]] = []
    seen_sys: list[str] = []

    def base_resp(req: dict[str, Any], _idx: int) -> MockResponseSpec:
        seen_tools.append([t["function"]["name"] for t in req.get("tools") or []])
        seen_sys.append(str(req["messages"][0]["content"]))
        return MockResponseSpec(text="Baseline complete.", finish_reason="stop")

    async with MockOpenAIServer(base_resp) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={
                "HARNESS_MODE": "baseline",
                "HARNESS_ROUTER": "openrouter",
                "HARNESS_ROUTE_TIER": "free",
            },
        ) as (ws_url, _):
            out = await MockEvaluator().run_session(ws_url, instruction="Run.", workdir=base_dir)

    assert out.ended_type == "done"
    assert "validate_ifc" not in seen_tools[0]
    assert "validate_ifc" not in seen_sys[0]
    telem = parse_telemetry_from_transcript("\n".join(out.logs))
    assert telem["harness_mode"] == "baseline"
    assert telem["model_requested"] == "gemma-4-26b"
    assert telem["model_returned"] == "gemma-4-26b"
    assert telem["router"] == "openrouter"
    assert telem["route_tier"] == "free"
    assert telem["infra_error"] is False
    assert telem["validate_ifc_calls"] == 0

    val_dir = tmp_path / "val"
    (val_dir / "submission").mkdir(parents=True)
    (val_dir / "submission" / "model.ifc").write_text(BAD_IFC, encoding="utf-8")
    tool_outputs: list[str] = []

    def val_resp(req: dict[str, Any], idx: int) -> MockResponseSpec:
        if idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {"name": "validate_ifc", "arguments": '{"path":"submission/model.ifc"}'}
                ],
                finish_reason="tool_calls",
            )
        tool_outputs.append(str(req["messages"][-1]["content"]))
        return MockResponseSpec(text="Finished.", finish_reason="stop")

    async with MockOpenAIServer(val_resp) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate"},
        ) as (ws_url, _):
            out2 = await MockEvaluator().run_session(ws_url, instruction="Check.", workdir=val_dir)

    assert out2.ended_type == "done"
    assert tool_outputs and "geometry:no_body" in tool_outputs[0]
    telem2 = parse_telemetry_from_transcript("\n".join(out2.logs))
    assert telem2["validate_ifc_calls"] == 1
    assert telem2["repair_attempts"] == 0


async def test_validate_gate_blocks_no_body_and_caps_at_five(tmp_path: pathlib.Path) -> None:
    """validate_gate refuses no_body until VALID_IFC is written, and caps at 5 repairs."""
    ifc_dir = tmp_path / "gate_fix"
    (ifc_dir / "submission").mkdir(parents=True)
    fixed_no_body, _ = ifc_validate.autofix(BAD_IFC)
    (ifc_dir / "submission" / "model.ifc").write_text(fixed_no_body, encoding="utf-8")
    prompts: list[str] = []

    def fix_resp(req: dict[str, Any], idx: int) -> MockResponseSpec:
        prompts.append(str(req["messages"][-1]["content"]))
        if idx == 0:
            return MockResponseSpec(text="Done!", finish_reason="stop")
        if idx == 1:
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
        return MockResponseSpec(text="Fixed Body and finished.", finish_reason="stop")

    async with MockOpenAIServer(fix_resp) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate"},
        ) as (ws_url, _):
            out = await MockEvaluator().run_session(
                ws_url, instruction="Deliver submission/model.ifc.", workdir=ifc_dir
            )

    assert out.ended_type == "done"
    assert "repair attempt 1/5" in prompts[1]
    assert "geometry:no_body" in prompts[1]
    telem = parse_telemetry_from_transcript("\n".join(out.logs))
    assert telem["repair_attempts"] == 1

    cap_dir = tmp_path / "gate_cap"
    (cap_dir / "submission").mkdir(parents=True)
    (cap_dir / "submission" / "model.ifc").write_text(BAD_IFC, encoding="utf-8")

    def always_stop(_req: dict[str, Any], _idx: int) -> MockResponseSpec:
        return MockResponseSpec(text="Still broken.", finish_reason="stop")

    async with MockOpenAIServer(always_stop) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate"},
        ) as (ws_url, _):
            out_cap = await MockEvaluator().run_session(
                ws_url, instruction="Deliver submission/model.ifc.", workdir=cap_dir
            )

    assert out_cap.ended_type == "done"
    telem_cap = parse_telemetry_from_transcript("\n".join(out_cap.logs))
    assert telem_cap["turns"] == 6
    assert telem_cap["repair_attempts"] == 5

    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    async with MockOpenAIServer(always_stop) as oai:
        async with start_harness_subprocess(
            REPO_ROOT,
            model_name="gemma-4-26b",
            base_url=oai.base_url,
            extra_env={"HARNESS_MODE": "validate_gate"},
        ) as (ws_url, _):
            out_plain = await MockEvaluator().run_session(
                ws_url, instruction="Write hello.txt.", workdir=plain_dir
            )
    assert out_plain.ended_type == "done"
    assert parse_telemetry_from_transcript("\n".join(out_plain.logs))["repair_attempts"] == 0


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


def test_pinned_proxy_yamls_have_no_fallbacks_and_paid_route_configured() -> None:
    """Confirms free & paid pinned proxy YAMLs use num_retries<=2 and zero fallbacks."""
    for fname, expected_target in (
        ("litellm_pinned.yaml", "openrouter/google/gemma-4-26b-a4b-it:free"),
        ("litellm_pinned_paid.yaml", "openrouter/google/gemma-4-26b-a4b-it"),
    ):
        pinned = yaml.safe_load((REPO_ROOT / "scripts" / fname).read_text(encoding="utf-8"))
        router = pinned.get("router_settings") or {}
        assert "fallbacks" not in router
        assert pinned["litellm_settings"]["num_retries"] <= 2
        models = {m["model_name"]: m["litellm_params"] for m in pinned["model_list"]}
        assert models["gemma-4-26b"]["model"] == expected_target
        assert models["gemma-4-26b"]["api_key"] == "os.environ/OPENROUTER_API_KEY"
        assert models["gemma-4-26b-judge"]["model"] == expected_target

    free_cfg = yaml.safe_load(
        (REPO_ROOT / "scripts" / "litellm_pinned.yaml").read_text(encoding="utf-8")
    )
    free_models = {m["model_name"]: m["litellm_params"] for m in free_cfg["model_list"]}
    assert free_models["gemma-4-26b-paid"]["model"] == "openrouter/google/gemma-4-26b-a4b-it"
    sub = yaml.safe_load((REPO_ROOT / "submission.yaml").read_text(encoding="utf-8"))
    assert sub["model_api"] == "google-cloud/gemma-4-26b"
    reqs = (REPO_ROOT / "harness" / "requirements.txt").read_text(encoding="utf-8")
    assert "ifcopenshell" in reqs


def test_collect_and_analyze_exclude_infra_error_trials(tmp_path: pathlib.Path) -> None:
    """Confirms infra_error trials are excluded from pass/score stats and counted separately."""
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
                "router": "openrouter",
                "route_tier": "free",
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
    for arm in ("baseline", "validate_gate"):
        rows = collect_script.collect_rows(str(tmp_path / arm), arm)
        with jsonl_path.open("a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    summary = analyze_script.analyze_files([str(jsonl_path)])
    assert "Excluded infra_error trials total: 1" in summary
    assert "baseline: 1 infra_error (statuses={'429': 1})" in summary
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
