#!/usr/bin/env python3
"""CLI entrypoint delegating to `harness.ifc_validate` (single source of truth)."""

from __future__ import annotations

import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.ifc_validate import (  # noqa: E402
    autofix,
    check_tier0,
    check_tier1,
    main,
    report,
)

__all__ = ["autofix", "check_tier0", "check_tier1", "main", "report"]

if __name__ == "__main__":
    raise SystemExit(main())
