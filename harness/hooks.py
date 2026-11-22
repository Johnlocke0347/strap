"""Modular hook interfaces for baseline, validate, and validate_gate harness modes."""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import posixpath
import re
from collections.abc import Awaitable, Callable
from typing import Any

SUPPORTED_MODES: tuple[str, ...] = ("baseline", "validate", "validate_gate")
SUPPORTED_VALIDATOR_WHERE: tuple[str, ...] = ("serve", "container")
MAX_REPAIR_ATTEMPTS: int = 5
CONTAINER_VALIDATOR_PATH: str = "/tmp/strap_ifc_validate.py"
_IFC_TOKEN_RE = re.compile(r"[^\s'\"`;&|<>()]+\.ifc\b", re.IGNORECASE)
_BASH_MUTATION_RE = re.compile(
    r"(?:>>?|\btee\b|\bcp\b|\bmv\b|\btouch\b|\bwrite|\bopen\(|\.save\(|-o\b|--out\b|"
    + re.escape(CONTAINER_VALIDATOR_PATH)
    + r")",
    re.IGNORECASE,
)
_REFERENCE_DIR_NAMES: frozenset[str] = frozenset(
    {"docs", "doc", "examples", "example", "reference", "references"}
)

VALIDATE_IFC_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "validate_ifc",
        "description": (
            "Validate an IFC deliverable file at an explicit container path (STEP syntax, "
            "UnitsInContext, GlobalIds, dangling references, ObjectPlacement, Body geometry "
            "representation, scale plausibility, and IfcOpenShell extraction/schema checks). "
            "Returns JSON."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Explicit container path to the .ifc file to validate.",
                },
            },
            "required": ["path"],
        },
    },
}


def _norm_ifc_path(path: str) -> str:
    """Normalizes a POSIX IFC path while keeping relative vs absolute form."""
    cleaned = path.strip()
    if not cleaned:
        return ""
    norm = posixpath.normpath(cleaned)
    return norm[2:] if norm.startswith("./") else norm


def _is_reference_ifc_path(path: str) -> bool:
    """Returns True for documentation/example `.ifc` paths rather than deliverables."""
    parts = [p.lower() for p in _norm_ifc_path(path).split("/") if p]
    return any(part in _REFERENCE_DIR_NAMES for part in parts[:-1])


def _extract_ifc_tokens_from_bash(command: str) -> tuple[list[str], bool]:
    """Returns `(ifc_tokens, is_mutation)` extracted from a bash command string."""
    tokens: list[str] = [str(tok).strip() for tok in _IFC_TOKEN_RE.findall(command)]
    return tokens, bool(_BASH_MUTATION_RE.search(command))


@dataclasses.dataclass
class HarnessHooks:
    """Extension hooks invoked around the agent loop."""

    mode: str = "baseline"
    validator_where: str = "serve"
    max_repair_attempts: int = MAX_REPAIR_ATTEMPTS
    repair_attempts: int = 0
    last_ifc_path: str | None = None
    touched_ifc_paths: list[str] = dataclasses.field(default_factory=list)
    written_ifc_paths: list[str] = dataclasses.field(default_factory=list)

    def _record_ifc(self, path: str, *, written: bool) -> None:
        norm = _norm_ifc_path(path)
        if not norm or not norm.lower().endswith(".ifc"):
            return
        if not written and _is_reference_ifc_path(norm):
            return
        if norm not in self.touched_ifc_paths:
            self.touched_ifc_paths.append(norm)
        if written and norm not in self.written_ifc_paths:
            self.written_ifc_paths.append(norm)
        self.last_ifc_path = norm

    def system_prompt_suffix(self) -> str:
        """Returns optional single-line system prompt addition for non-baseline modes."""
        if self.mode not in ("validate", "validate_gate"):
            return ""
        if self.validator_where == "container":
            return (
                f"\n- Before finishing, validate any .ifc file you create or edit by running "
                f"`python3 {CONTAINER_VALIDATOR_PATH} --tier0-only <path>` via bash."
            )
        return (
            "\n- Call validate_ifc(path=...) with the explicit path to any .ifc file you create "
            "or edit to check STEP syntax, units, GlobalIds, placement, Body geometry, and scale "
            "before finishing."
        )

    async def on_task_start(self, session: Any, instruction: str) -> str:
        """Uploads pure-Python Tier-0 validator into container when VALIDATOR_WHERE=container."""
        if self.mode in ("validate", "validate_gate") and self.validator_where == "container":
            validator_src = pathlib.Path(__file__).with_name("ifc_validate.py").read_bytes()
            await session.write_file(CONTAINER_VALIDATOR_PATH, validator_src)
        return instruction

    async def on_tool_result(
        self,
        session: Any,
        tool_name: str,
        args: dict[str, Any],
        result: str,
        *,
        telemetry: Any | None = None,
    ) -> str:
        """Tracks read/written `.ifc` paths (file-type keyed) and container validator calls."""
        _ = session
        if self.mode == "baseline":
            return result
        if tool_name in ("validate_ifc", "write_file", "edit_file"):
            raw_path = args.get("path")
            if isinstance(raw_path, str):
                self._record_ifc(raw_path, written=True)
        elif tool_name == "read_file":
            raw_path = args.get("path")
            if isinstance(raw_path, str):
                self._record_ifc(raw_path, written=False)
        elif tool_name == "bash":
            cmd = str(args.get("command") or "")
            if CONTAINER_VALIDATOR_PATH in cmd and telemetry is not None:
                telemetry.record_validate_ifc()
            tokens, is_mutation = _extract_ifc_tokens_from_bash(cmd)
            for tok in tokens:
                self._record_ifc(tok, written=is_mutation)
        return result

    async def on_before_final(
        self,
        session: Any,
        candidate_summary: str,
        *,
        validate_fn: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        discover_fn: Callable[[], Awaitable[list[str]]] | None = None,
        telemetry: Any | None = None,
    ) -> str | None:
        """Intercepts finish in `validate_gate` for all touched or discovered `.ifc` files."""
        _ = candidate_summary
        if self.mode != "validate_gate" or validate_fn is None:
            return None

        candidates: list[str] = []
        seen: set[str] = set()

        def _add_candidate(raw: str, *, allow_ref: bool = False) -> None:
            norm = _norm_ifc_path(raw)
            if not norm or not norm.lower().endswith(".ifc"):
                return
            if not allow_ref and _is_reference_ifc_path(norm):
                return
            if norm not in seen:
                seen.add(norm)
                candidates.append(norm)

        for p in self.written_ifc_paths:
            _add_candidate(p, allow_ref=True)
        for p in self.touched_ifc_paths:
            _add_candidate(p, allow_ref=False)
        if self.last_ifc_path:
            _add_candidate(self.last_ifc_path, allow_ref=False)
        if discover_fn is not None:
            for discovered in await discover_fn():
                _add_candidate(discovered, allow_ref=False)

        if not candidates:
            return None

        failures: list[tuple[str, dict[str, Any]]] = []
        for target_path in candidates:
            rep = await validate_fn(target_path)
            if not rep.get("ok"):
                failures.append((target_path, rep))

        if not failures:
            return None

        if self.repair_attempts >= self.max_repair_attempts:
            await session.log(
                f"validate_gate: repair cap ({self.max_repair_attempts}) reached; allowing finish"
            )
            return None

        self.repair_attempts += 1
        if telemetry is not None:
            telemetry.record_repair_attempt()
        failed_paths = ", ".join(p for p, _ in failures)
        await session.log(
            f"validate_gate: blocking finish (attempt {self.repair_attempts}/"
            f"{self.max_repair_attempts}) on {failed_paths}"
        )
        payload: Any = failures[0][1] if len(failures) == 1 else [r for _, r in failures]
        report_json = json.dumps(payload, indent=1)
        if len(report_json) > 12_000:
            report_json = report_json[:12_000] + "\n... [truncated]"
        first_path = failures[0][0]
        recheck_hint = (
            f"run `python3 {CONTAINER_VALIDATOR_PATH} --tier0-only {first_path}` via bash"
            if self.validator_where == "container"
            else f"call `validate_ifc(path={first_path!r})`"
        )
        return (
            f"Before finishing, `{failed_paths}` failed IFC validation "
            f"(repair attempt {self.repair_attempts}/{self.max_repair_attempts}). "
            f"Fix every error below and {recheck_hint} again before your final answer:\n"
            f"```json\n{report_json}\n```"
        )

    def extra_tools(self) -> list[dict[str, Any]]:
        """Exposes `validate_ifc` only when mode is validate/validate_gate and where=serve."""
        if self.mode in ("validate", "validate_gate") and self.validator_where == "serve":
            return [VALIDATE_IFC_TOOL]
        return []


def load_hooks(
    mode: str | None = None,
    validator_where: str | None = None,
) -> HarnessHooks:
    """Instantiates `HarnessHooks` for `HARNESS_MODE` and `VALIDATOR_WHERE`."""
    resolved_mode = (
        mode if mode is not None else os.environ.get("HARNESS_MODE", "baseline")
    ).strip() or "baseline"
    if resolved_mode not in SUPPORTED_MODES:
        raise ValueError(
            f"Unsupported HARNESS_MODE {resolved_mode!r}; expected one of {SUPPORTED_MODES}"
        )
    resolved_where = (
        validator_where
        if validator_where is not None
        else os.environ.get("VALIDATOR_WHERE", "serve")
    ).strip() or "serve"
    if resolved_where not in SUPPORTED_VALIDATOR_WHERE:
        raise ValueError(
            f"Unsupported VALIDATOR_WHERE {resolved_where!r}; "
            f"expected one of {SUPPORTED_VALIDATOR_WHERE}"
        )
    return HarnessHooks(mode=resolved_mode, validator_where=resolved_where)
