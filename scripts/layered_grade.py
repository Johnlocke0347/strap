#!/usr/bin/env python3
"""Grades finished trial `model.ifc` deliverables raw vs `--autofix` using the offline verifier."""

from __future__ import annotations

import argparse
import glob
import json
import pathlib
import subprocess
import sys
import tempfile
from collections import Counter
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness import ifc_validate  # noqa: E402

DEFAULT_GRADER_VENV = pathlib.Path("/tmp/offline_grader_venv")


def ensure_grader_python(
    wheels_dir: pathlib.Path, venv_dir: pathlib.Path = DEFAULT_GRADER_VENV
) -> pathlib.Path:
    """Returns Python 3.11 interpreter with offline grader wheels installed."""
    py = venv_dir / "bin" / "python"
    if py.is_file():
        return py
    subprocess.run(["uv", "venv", "--python", "3.11", str(venv_dir)], check=True)
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(py),
            "--no-index",
            "--find-links",
            str(wheels_dir),
            "ifcopenshell",
            "shapely",
            "numpy",
        ],
        check=True,
    )
    return py


def grade_ifc_offline(
    ifc_path: pathlib.Path,
    evaluator_script: pathlib.Path,
    grader_python: pathlib.Path,
) -> dict[str, Any]:
    """Runs `evaluate.py` in a disposable working directory and parses `metrics.json`."""
    with tempfile.TemporaryDirectory(prefix="layered_grade_") as td:
        proc = subprocess.run(
            [str(grader_python), str(evaluator_script), str(ifc_path.resolve())],
            cwd=td,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        mpath = pathlib.Path(td) / "metrics.json"
        if not mpath.is_file():
            return {
                "verdict": "GRADER_ERROR",
                "combined_score": 0.0,
                "valid": 0.0,
                "gate_errors": [f"exit={proc.returncode}"],
            }
        raw = json.loads(mpath.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {"verdict": "GRADER_ERROR", "gate_errors": []}


def grade_trial_ifc_layered(
    ifc_path: pathlib.Path,
    *,
    arm: str,
    evaluator_script: pathlib.Path,
    grader_python: pathlib.Path,
) -> dict[str, Any]:
    """Grades both raw `ifc_path` and its `ifc_validate.autofix()` version offline."""
    raw_metrics = grade_ifc_offline(ifc_path, evaluator_script, grader_python)
    raw_text = ifc_path.read_text(encoding="utf-8", errors="replace")
    fixed_text, fix_log = ifc_validate.autofix(raw_text)
    with tempfile.TemporaryDirectory(prefix="layered_autofix_") as td:
        fixed_path = pathlib.Path(td) / "model_autofix.ifc"
        fixed_path.write_text(fixed_text, encoding="utf-8", newline="\n")
        fixed_metrics = grade_ifc_offline(fixed_path, evaluator_script, grader_python)
    return {
        "arm": arm,
        "ifc_path": str(ifc_path),
        "raw_verdict": raw_metrics.get("verdict"),
        "raw_score": float(raw_metrics.get("combined_score") or 0.0),
        "raw_gate_errors": raw_metrics.get("gate_errors") or [],
        "autofix_changes": fix_log,
        "autofix_verdict": fixed_metrics.get("verdict"),
        "autofix_score": float(fixed_metrics.get("combined_score") or 0.0),
        "autofix_gate_errors": fixed_metrics.get("gate_errors") or [],
    }


def _find_evaluator_and_wheels(search_root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    evals = sorted(search_root.glob("**/tests/evaluator/frontier_eval/evaluate.py"))
    wheels = sorted(search_root.glob("**/tests/grader_wheels"))
    if not evals or not wheels:
        raise FileNotFoundError(f"Could not find evaluator/grader_wheels under {search_root}")
    return evals[0], wheels[0]


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    ap = argparse.ArgumentParser(description="Layered raw vs autofix offline verifier grading.")
    ap.add_argument("runs_dir", help="Root directory containing trial deliverables")
    ap.add_argument("--arm", default="", help="Optional arm label override")
    ap.add_argument("--evaluator", default="", help="Path to frontier_eval/evaluate.py")
    ap.add_argument("--wheels-dir", default="", help="Path to grader_wheels directory")
    ap.add_argument("--out", default="", help="Optional JSONL output path")
    args = ap.parse_args(argv)

    root = pathlib.Path(args.runs_dir)
    if args.evaluator and args.wheels_dir:
        eval_script = pathlib.Path(args.evaluator)
        wheels_dir = pathlib.Path(args.wheels_dir)
    else:
        eval_script, wheels_dir = _find_evaluator_and_wheels(root)
    grader_py = ensure_grader_python(wheels_dir)

    ifc_files = sorted(
        pathlib.Path(p)
        for p in glob.glob(str(root / "**" / "deliverables" / "**" / "model.ifc"), recursive=True)
    )
    rows: list[dict[str, Any]] = []
    for ifc_path in ifc_files:
        inferred = (
            ifc_path.parts[len(root.parts)]
            if len(ifc_path.parts) > len(root.parts)
            else "unknown"
        )
        arm = args.arm or inferred
        row = grade_trial_ifc_layered(
            ifc_path, arm=arm, evaluator_script=eval_script, grader_python=grader_py
        )
        rows.append(row)
        print(
            f"{row['arm']:<16} raw={row['raw_verdict']} ({row['raw_score']:.3f}) "
            f"{row['raw_gate_errors']} -> autofix={row['autofix_verdict']} "
            f"({row['autofix_score']:.3f}) {row['autofix_gate_errors']} "
            f"fixes={len(row['autofix_changes'])}"
        )

    if args.out:
        out_p = pathlib.Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with out_p.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    raw_counts = Counter((r["arm"], r["raw_verdict"]) for r in rows)
    fix_counts = Counter((r["arm"], r["autofix_verdict"]) for r in rows)
    print(
        f"SUMMARY n={len(rows)} raw_verdicts={dict(raw_counts)} "
        f"autofix_verdicts={dict(fix_counts)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
