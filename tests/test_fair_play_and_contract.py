"""Fair-play, secret hygiene, line-ending, and submission.yaml contract checks."""

from __future__ import annotations

import ast
import pathlib
import re
import subprocess

from eval.splits import ALL_DEV_TASKS

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
HARNESS_DIR = REPO_ROOT / "harness"
PLE_KIT_DIR = REPO_ROOT.parent / "ple-kit"

SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}"),
)


def test_harness_fair_play_and_no_leakage() -> None:
    """Ensures harness/ never imports eval/tests/kit or embeds dev task IDs/graders."""
    forbidden_imports = {"eval", "tests", "kit"}
    forbidden_strings = ("artifacts/", "paper_score", "criteria.json", *ALL_DEV_TASKS)

    for py_file in sorted(HARNESS_DIR.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert top not in forbidden_imports, f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                assert top not in forbidden_imports, f"{py_file} imports from {node.module}"
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                for bad in forbidden_strings:
                    assert bad not in node.value, f"{py_file} references {bad!r}"

        for pat in SECRET_PATTERNS:
            assert not pat.search(text), f"Potential secret pattern in {py_file}"


def test_lf_line_endings_on_harness_and_submission() -> None:
    """Confirms LF line endings required by google-research/ple Linux container checks."""
    targets = [REPO_ROOT / "submission.yaml", REPO_ROOT / "pyproject.toml"]
    targets.extend(
        sorted(
            p
            for p in HARNESS_DIR.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
        )
    )
    for path in targets:
        raw = path.read_bytes()
        assert b"\r" not in raw, f"CR byte found in {path}; expected LF only"


def test_official_kit_validate_passes() -> None:
    """Validates submission.yaml with official google-research/ple spec (and CLI on POSIX)."""
    if not (PLE_KIT_DIR / "kit" / "spec.py").is_file():
        return
    import sys

    sys.path.insert(0, str(PLE_KIT_DIR))
    try:
        from kit import spec  # type: ignore[import-not-found]

        sub = spec.load(REPO_ROOT)
        assert sub.name == "ple-agent-harness"
        assert spec.local_only(sub.model) == ""
    finally:
        sys.path.remove(str(PLE_KIT_DIR))

    if sys.platform != "win32":
        proc = subprocess.run(
            [
                "uv",
                "run",
                "--project",
                str(PLE_KIT_DIR),
                "python",
                "-m",
                "kit",
                "validate",
                str(REPO_ROOT),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout
        assert "ok: ple-agent-harness" in proc.stdout
