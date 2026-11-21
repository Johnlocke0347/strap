"""Modular hook interfaces for baseline, validate, and validate_gate harness modes."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Awaitable, Callable
from typing import Any

SUPPORTED_MODES: tuple[str, ...] = ("baseline", "validate", "validate_gate")
MAX_REPAIR_ATTEMPTS: int = 5
DEFAULT_IFC_PATH: str = "submission/model.ifc"

VALIDATE_IFC_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "validate_ifc",
        "description": (
            "Validate an IFC deliverable file in the container (STEP syntax, UnitsInContext, "
            "GlobalIds, dangling references, ObjectPlacement, Body geometry representation, "
            "and IfcOpenShell extraction/schema checks). Returns JSON with ok, errors, warnings."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Container path to the IFC file (default: submission/model.ifc)."
                    ),
                },
            },
            "required": [],
        },
    },
}


@dataclasses.dataclass
class HarnessHooks:
    """Extension hooks invoked around the agent loop."""

    mode: str = "baseline"
    max_repair_attempts: int = MAX_REPAIR_ATTEMPTS
    repair_attempts: int = 0
    last_ifc_path: str | None = None

    def system_prompt_suffix(self) -> str:
        """Returns optional single-line system prompt addition for non-baseline modes."""
        if self.mode in ("validate", "validate_gate"):
            return (
                "\n- Use the validate_ifc tool (default path: submission/model.ifc) to verify "
                "STEP syntax, UnitsInContext, GlobalIds, ObjectPlacement, and tessellatable Body "
                "geometry before finishing."
            )
        return ""

    async def on_task_start(self, session: Any, instruction: str) -> str:
        """Transforms or augments the task prompt before the first model call."""
        _ = session
        return instruction

    async def on_tool_result(
        self,
        session: Any,
        tool_name: str,
        args: dict[str, Any],
        result: str,
    ) -> str:
        """Tracks the most recently validated or written IFC path for gate enforcement."""
        _ = session
        if self.mode != "baseline" and tool_name in ("validate_ifc", "write_file", "edit_file"):
            raw_path = args.get("path")
            if isinstance(raw_path, str):
                cleaned = raw_path.strip()
                if cleaned.lower().endswith(".ifc"):
                    self.last_ifc_path = cleaned
        return result

    async def on_before_final(
        self,
        session: Any,
        candidate_summary: str,
        *,
        validate_fn: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        telemetry: Any | None = None,
    ) -> str | None:
        """Optionally intercepts completion in `validate_gate` mode until IFC passes or cap hits."""
        _ = candidate_summary
        if self.mode != "validate_gate" or validate_fn is None:
            return None

        target_path = self.last_ifc_path or DEFAULT_IFC_PATH
        rep = await validate_fn(target_path)
        errors = rep.get("errors") or []
        missing_default = (
            self.last_ifc_path is None
            and ".ifc" not in (getattr(session, "instruction", "") or "").lower()
            and any(isinstance(e, dict) and e.get("code") == "file:missing" for e in errors)
        )
        if missing_default:
            return None

        if rep.get("ok"):
            return None

        if self.repair_attempts >= self.max_repair_attempts:
            await session.log(
                f"validate_gate: repair cap ({self.max_repair_attempts}) reached; allowing finish"
            )
            return None

        self.repair_attempts += 1
        if telemetry is not None:
            telemetry.record_repair_attempt()
        await session.log(
            f"validate_gate: blocking finish (attempt {self.repair_attempts}/"
            f"{self.max_repair_attempts}) on {target_path}"
        )
        report_json = json.dumps(rep, indent=1)
        if len(report_json) > 12_000:
            report_json = report_json[:12_000] + "\n... [truncated]"
        return (
            f"Before finishing, `{target_path}` failed `validate_ifc` "
            f"(repair attempt {self.repair_attempts}/{self.max_repair_attempts}). "
            "Fix every error below and call `validate_ifc` again before your final answer:\n"
            f"```json\n{report_json}\n```"
        )

    def extra_tools(self) -> list[dict[str, Any]]:
        """Returns additional OpenAI function tool specs for active mode."""
        if self.mode in ("validate", "validate_gate"):
            return [VALIDATE_IFC_TOOL]
        return []


def load_hooks(mode: str | None = None) -> HarnessHooks:
    """Instantiates `HarnessHooks` for `mode` or `HARNESS_MODE` (default: baseline)."""
    resolved = (mode if mode is not None else os.environ.get("HARNESS_MODE", "baseline")).strip()
    if not resolved:
        resolved = "baseline"
    if resolved in SUPPORTED_MODES:
        return HarnessHooks(mode=resolved)
    raise ValueError(
        f"Unsupported HARNESS_MODE {resolved!r}; expected one of {SUPPORTED_MODES}"
    )
