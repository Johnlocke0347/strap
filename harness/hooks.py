"""Modular hook interfaces for Phase 1 baseline and future harness extensions."""

from __future__ import annotations

import dataclasses
import os
from typing import Any

SUPPORTED_MODES: tuple[str, ...] = ("baseline",)


@dataclasses.dataclass
class HarnessHooks:
    """Extension hooks invoked around the agent loop (no-op in baseline mode)."""

    mode: str = "baseline"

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
        """Observes or post-processes one tool result string."""
        _ = (session, tool_name, args)
        return result

    async def on_before_final(
        self,
        session: Any,
        candidate_summary: str,
    ) -> str | None:
        """Optional pre-finalization check; return a follow-up prompt or None to finish."""
        _ = (session, candidate_summary)
        return None

    def extra_tools(self) -> list[dict[str, Any]]:
        """Returns additional OpenAI tool specs registered in later phases."""
        return []


def load_hooks(mode: str | None = None) -> HarnessHooks:
    """Instantiates `HarnessHooks` for `mode` or `HARNESS_MODE` (default: baseline)."""
    resolved = (mode if mode is not None else os.environ.get("HARNESS_MODE", "baseline")).strip()
    if not resolved:
        resolved = "baseline"
    if resolved == "baseline":
        return HarnessHooks(mode="baseline")
    raise ValueError(
        f"Unsupported HARNESS_MODE {resolved!r}; expected one of {SUPPORTED_MODES}"
    )
