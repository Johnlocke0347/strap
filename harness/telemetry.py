"""Structured, secret-free session telemetry for the PLE agent harness."""

from __future__ import annotations

import dataclasses
import json
import pathlib
import time
from typing import Any

TELEMETRY_PREFIX = "[TELEMETRY_SUMMARY] "


@dataclasses.dataclass
class SessionTelemetry:
    """Tracks turns, tool calls, tokens, retries, compactions, validator use, and routing."""

    model: str
    harness_mode: str = "baseline"
    validator_where: str = "serve"
    router: str = "unknown"
    route_tier: str = "unknown"
    compact_at_tokens: int | None = None
    max_output_tokens: int | None = None
    max_turns: int | None = None
    reasoning_effort: str | None = None
    started_monotonic: float = dataclasses.field(default_factory=time.monotonic)
    response_model: str | None = None
    response_models_seen: list[str] = dataclasses.field(default_factory=list)
    turns: int = 0
    tool_calls_total: int = 0
    tool_calls_by_name: dict[str, int] = dataclasses.field(default_factory=dict)
    validate_ifc_calls: int = 0
    repair_attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    compactions: int = 0
    retries: int = 0
    infra_error: bool = False
    infra_error_status: int | None = None
    infra_error_detail: str | None = None
    mcp_server_count: int = 0
    mcp_tool_count: int = 0
    finish_reason: str = "normal"

    def record_turn(self) -> None:
        """Increments completed model turn count."""
        self.turns += 1

    def record_response_model(self, model_id: str | None) -> bool:
        """Records the backend model string returned by the proxy.

        Returns True the first time a previously unseen model ID is observed.
        """
        cleaned = (model_id or "").strip()
        if not cleaned:
            return False
        self.response_model = cleaned
        if cleaned not in self.response_models_seen:
            self.response_models_seen.append(cleaned)
            return True
        return False

    def record_tool_call(self, name: str) -> None:
        """Records one tool invocation by tool function name."""
        self.tool_calls_total += 1
        self.tool_calls_by_name[name] = self.tool_calls_by_name.get(name, 0) + 1

    def record_validate_ifc(self) -> None:
        """Increments agent-initiated `validate_ifc` tool call count."""
        self.validate_ifc_calls += 1

    def record_repair_attempt(self) -> None:
        """Increments harness-enforced IFC repair attempt count."""
        self.repair_attempts += 1

    def record_usage(
        self,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int = 0,
    ) -> None:
        """Accumulates model token usage reported for one completion call."""
        self.input_tokens += max(0, int(input_tokens))
        self.output_tokens += max(0, int(output_tokens))
        self.cache_read_tokens += max(0, int(cache_read_tokens))

    def record_compaction(self) -> None:
        """Records a context compaction event."""
        self.compactions += 1

    def record_retry(self) -> None:
        """Records a transient model-call retry."""
        self.retries += 1

    def record_infra_error(self, status_code: int, detail: str = "") -> None:
        """Marks the session as aborted due to an upstream infrastructure HTTP error."""
        self.infra_error = True
        self.infra_error_status = int(status_code)
        cleaned = detail.strip()
        self.infra_error_detail = cleaned[:300] if cleaned else None
        self.finish_reason = "infra_error"

    def wall_time_sec(self) -> float:
        """Returns elapsed session wall time in seconds."""
        return round(max(0.0, time.monotonic() - self.started_monotonic), 3)

    def to_dict(self) -> dict[str, Any]:
        """Serializes telemetry fields without any task prompt or file contents."""
        return {
            "model": self.model,
            "model_requested": self.model,
            "response_model": self.response_model,
            "model_returned": self.response_model,
            "response_models_seen": list(self.response_models_seen),
            "router": self.router,
            "route_tier": self.route_tier,
            "harness_mode": self.harness_mode,
            "validator_where": self.validator_where,
            "compact_at_tokens": self.compact_at_tokens,
            "max_output_tokens": self.max_output_tokens,
            "max_turns": self.max_turns,
            "reasoning_effort": self.reasoning_effort,
            "wall_time_sec": self.wall_time_sec(),
            "turns": self.turns,
            "tool_calls_total": self.tool_calls_total,
            "tool_calls_by_name": dict(sorted(self.tool_calls_by_name.items())),
            "validate_ifc_calls": self.validate_ifc_calls,
            "repair_attempts": self.repair_attempts,
            "input_tokens": self.input_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "compactions": self.compactions,
            "retries": self.retries,
            "infra_error": self.infra_error,
            "infra_error_status": self.infra_error_status,
            "infra_error_detail": self.infra_error_detail,
            "mcp_server_count": self.mcp_server_count,
            "mcp_tool_count": self.mcp_tool_count,
            "finish_reason": self.finish_reason,
        }

    def format_log_line(self) -> str:
        """Formats the structured telemetry line emitted to session.log."""
        return f"{TELEMETRY_PREFIX}{json.dumps(self.to_dict(), sort_keys=True)}"

    def maybe_write_jsonl(self, path: str | None) -> bool:
        """Appends telemetry JSONL if `path` is set and writable; safe on read-only FS."""
        if not path:
            return False
        try:
            target = pathlib.Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(self.to_dict(), sort_keys=True) + "\n")
            return True
        except OSError:
            return False
