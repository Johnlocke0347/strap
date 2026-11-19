"""Fair-play, secret hygiene, line-ending, and submission.yaml contract checks."""

from __future__ import annotations

import ast
import pathlib
import re
import shutil
import subprocess

import yaml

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


def test_lf_line_endings_on_scripts_and_docs() -> None:
    """Confirms LF line endings on shell scripts, YAML configs, eval modules, and docs."""
    targets = [
        REPO_ROOT / "RUNBOOK.md",
        REPO_ROOT / "PLAN.md",
        REPO_ROOT / "OPEN_QUESTIONS.md",
        REPO_ROOT / "PROGRESS.md",
    ]
    for folder in (REPO_ROOT / "scripts", REPO_ROOT / "eval", REPO_ROOT / "tests"):
        targets.extend(
            sorted(
                p
                for p in folder.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
            )
        )
    for path in targets:
        raw = path.read_bytes()
        assert b"\r" not in raw, f"CR byte found in {path}; expected LF only"


def test_aistudio_proxy_yaml_and_vm_scripts() -> None:
    """Validates LiteLLM AI Studio YAML, secret hygiene, and bash -n syntax on VM scripts."""
    proxy_yaml = REPO_ROOT / "scripts" / "litellm_aistudio.yaml"
    cfg = yaml.safe_load(proxy_yaml.read_text(encoding="utf-8"))
    models = {item["model_name"]: item["litellm_params"] for item in cfg["model_list"]}
    assert "gemini-3.8-flash" in models
    assert models["gemini-3.8-flash"]["model"] == "gemini/gemini-3.8-flash"
    assert models["gemini-3.8-flash"]["api_key"] == "os.environ/GEMINI_API_KEY"
    assert "gemini-3.8-flash-judge" in models
    assert cfg["general_settings"]["master_key"] == "os.environ/MODEL_PROXY_KEY"

    setup_sh = REPO_ROOT / "scripts" / "setup_vm.sh"
    proxy_sh = REPO_ROOT / "scripts" / "start_aistudio_proxy.sh"
    setup_text = setup_sh.read_text(encoding="utf-8")
    proxy_text = proxy_sh.read_text(encoding="utf-8")

    for sh_text in (setup_text, proxy_text):
        assert "set -euo pipefail" in sh_text
        for pat in SECRET_PATTERNS:
            assert not pat.search(sh_text)

    assert "HF_TOKEN" in setup_text
    assert "harbor==0.20.0" in setup_text
    assert "google-research/ple" in setup_text
    assert "HARNESS_REPO_URL" in setup_text

    bash_candidates = [
        p
        for p in (
            shutil.which("bash"),
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Users\ZAT\AppData\Local\hermes\git\bin\bash.exe",
        )
        if p and pathlib.Path(p).is_file()
    ]
    working_bash: str | None = None
    for candidate in bash_candidates:
        probe = subprocess.run([candidate, "-c", "true"], capture_output=True)
        if probe.returncode == 0:
            working_bash = candidate
            break

    assert working_bash is not None, "Expected a working bash binary for syntax validation"
    syntax = subprocess.run(
        [working_bash, "-n", str(setup_sh), str(proxy_sh)],
        capture_output=True,
        text=True,
    )
    assert syntax.returncode == 0, syntax.stderr
