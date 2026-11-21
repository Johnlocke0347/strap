#!/usr/bin/env python3
"""CLI entrypoint delegating to `harness.ifc_validate` (single source of truth)."""

from __future__ import annotations

import json
import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.ifc_validate import (  # noqa: E402
    autofix,
    check_tier0,
    check_tier1,
    report,
)

__all__ = ["autofix", "check_tier0", "check_tier1", "report"]


def main() -> None:
    """Runs IFC validator CLI on a STEP IFC file with optional `--autofix`."""
    if len(sys.argv) < 2:
        sys.exit("Usage: python scripts/ifc_validate.py <model.ifc> [--autofix out.ifc]")
    target = sys.argv[1]
    if "--autofix" in sys.argv:
        out_path = sys.argv[sys.argv.index("--autofix") + 1]
        fixed_text, fix_log = autofix(
            pathlib.Path(target).read_text(encoding="utf-8", errors="replace")
        )
        pathlib.Path(out_path).write_text(fixed_text, encoding="utf-8")
        print("autofix:", fix_log)
        target = out_path
    rep = report(target)
    print(json.dumps(rep, indent=1))
    sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main()
