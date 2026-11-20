"""Fair-play, secret hygiene, line-ending, and submission.yaml contract checks."""

from __future__ import annotations

import ast
import json
import os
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
        clean_env = dict(os.environ)
        clean_env.pop("VIRTUAL_ENV", None)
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
            cwd=str(PLE_KIT_DIR),
            env=clean_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert proc.returncode == 0, proc.stdout
        assert "ok: ple-agent-harness" in proc.stdout


def _find_working_bash() -> str | None:
    """Returns a bash executable that can run scripts (filtering out unconfigured WSL shims)."""
    candidates = [
        p
        for p in (
            shutil.which("bash"),
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Users\ZAT\AppData\Local\hermes\git\bin\bash.exe",
        )
        if p and pathlib.Path(p).is_file()
    ]
    for candidate in candidates:
        probe = subprocess.run([candidate, "-c", "true"], capture_output=True)
        if probe.returncode == 0:
            return candidate
    return None


def test_lf_line_endings_on_scripts_and_docs() -> None:
    """Confirms LF line endings on shell scripts, configs, eval modules, and docs."""
    targets = [
        REPO_ROOT / ".devcontainer" / "Dockerfile",
        REPO_ROOT / ".devcontainer" / "devcontainer.json",
        REPO_ROOT / ".gitignore",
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
    """Validates LiteLLM OpenRouter/Gemini fallback config, whitespace strip, and bash syntax."""
    proxy_yaml = REPO_ROOT / "scripts" / "litellm_aistudio.yaml"
    cfg = yaml.safe_load(proxy_yaml.read_text(encoding="utf-8"))
    models = {item["model_name"]: item["litellm_params"] for item in cfg["model_list"]}

    assert models["gemini-3.8-flash"]["model"] == "openrouter/qwen/qwen3-coder:free"
    assert models["gemini-3.8-flash"]["api_key"] == "os.environ/OPENROUTER_API_KEY"
    assert models["gemini-3.8-flash-judge"]["model"] == "openrouter/qwen/qwen3-coder:free"
    assert models["gemini-3.8-flash-judge"]["api_key"] == "os.environ/OPENROUTER_API_KEY"
    assert models["gemini-fallback"]["model"] == "gemini/gemini-2.5-flash"
    assert models["gemini-fallback"]["api_key"] == "os.environ/GEMINI_API_KEY"

    litellm_cfg = cfg["litellm_settings"]
    assert litellm_cfg["drop_params"] is True
    assert litellm_cfg["num_retries"] == 4
    assert litellm_cfg["request_timeout"] == 180

    router_cfg = cfg["router_settings"]
    assert router_cfg["num_retries"] == 4
    fallbacks = router_cfg["fallbacks"]
    assert {"gemini-3.8-flash": ["gemini-fallback"]} in fallbacks
    assert {"gemini-3.8-flash-judge": ["gemini-fallback"]} in fallbacks

    assert cfg["general_settings"]["master_key"] == "os.environ/MODEL_PROXY_KEY"

    setup_sh = REPO_ROOT / "scripts" / "setup_vm.sh"
    proxy_sh = REPO_ROOT / "scripts" / "start_aistudio_proxy.sh"
    setup_text = setup_sh.read_text(encoding="utf-8")
    proxy_text = proxy_sh.read_text(encoding="utf-8")

    for sh_text in (setup_text, proxy_text):
        assert "set -euo pipefail" in sh_text
        for pat in SECRET_PATTERNS:
            assert not pat.search(sh_text)

    assert "tr -d '[:space:]'" in proxy_text
    assert "OPENROUTER_API_KEY" in proxy_text
    assert "GEMINI_API_KEY" in proxy_text

    assert "HF_TOKEN" in setup_text
    assert "harbor==0.20.0" in setup_text
    assert "google-research/ple" in setup_text
    assert "HARNESS_REPO_URL" in setup_text

    working_bash = _find_working_bash()
    assert working_bash is not None, "Expected a working bash binary for syntax validation"
    syntax = subprocess.run(
        [working_bash, "-n", str(setup_sh), str(proxy_sh)],
        capture_output=True,
        text=True,
    )
    assert syntax.returncode == 0, syntax.stderr

    # Must fail cleanly when neither key is set (or keys contain only whitespace).
    empty_env = dict(os.environ)
    empty_env["OPENROUTER_API_KEY"] = "   \n\t "
    empty_env["GEMINI_API_KEY"] = " \r "
    empty_env["MODEL_PROXY_KEY"] = "local-test-token"
    missing_proc = subprocess.run(
        [working_bash, str(proxy_sh)],
        env=empty_env,
        capture_output=True,
        text=True,
    )
    assert missing_proc.returncode != 0
    assert "OPENROUTER_API_KEY" in missing_proc.stderr
    assert "GEMINI_API_KEY" in missing_proc.stderr


def test_devcontainer_json_and_codespace_script() -> None:
    """Validates GitHub Codespaces Dockerfile, devcontainer.json, and setup_codespace.sh."""
    dc_path = REPO_ROOT / ".devcontainer" / "devcontainer.json"
    cfg = json.loads(dc_path.read_text(encoding="utf-8"))

    assert "image" not in cfg
    assert cfg["build"]["dockerfile"] == "Dockerfile"

    dockerfile_path = REPO_ROOT / ".devcontainer" / "Dockerfile"
    dockerfile_text = dockerfile_path.read_text(encoding="utf-8")
    assert "FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm" in dockerfile_text
    assert "rm -f /etc/apt/sources.list.d/yarn.list" in dockerfile_text

    assert cfg["hostRequirements"]["cpus"] == 4
    assert cfg["hostRequirements"]["memory"] == "16gb"

    features = cfg["features"]
    dind = features["ghcr.io/devcontainers/features/docker-in-docker:2"]
    assert dind["moby"] is False
    assert dind["dockerDashComposeVersion"] == "v2"
    assert "ghcr.io/devcontainers-extra/features/uv:1" in features

    secrets = cfg["secrets"]
    assert "HF_TOKEN" in secrets
    assert "OPENROUTER_API_KEY" in secrets
    assert "GEMINI_API_KEY" in secrets
    assert cfg["postCreateCommand"] == "bash scripts/setup_codespace.sh"

    cs_sh = REPO_ROOT / "scripts" / "setup_codespace.sh"
    cs_text = cs_sh.read_text(encoding="utf-8")
    assert "set -euo pipefail" in cs_text
    assert "fail()" in cs_text
    assert "https://astral.sh/uv/install.sh" in cs_text
    assert ".bashrc" in cs_text
    assert "$HOME/.local/bin" in cs_text
    assert "harbor==0.20.0" in cs_text
    assert "google-research/ple" in cs_text
    assert "HF_TOKEN" in cs_text
    assert "GEMINI_API_KEY" in cs_text
    for pat in SECRET_PATTERNS:
        assert not pat.search(cs_text)

    runbook_text = (REPO_ROOT / "RUNBOOK.md").read_text(encoding="utf-8")
    for pat in SECRET_PATTERNS:
        assert not pat.search(runbook_text)

    working_bash = _find_working_bash()
    assert working_bash is not None, "Expected a working bash binary for syntax validation"
    syntax = subprocess.run(
        [working_bash, "-n", str(cs_sh)],
        capture_output=True,
        text=True,
    )
    assert syntax.returncode == 0, syntax.stderr


def test_gitignore_blocks_datasets_keys_logs_but_allows_artifacts() -> None:
    """Confirms .gitignore excludes secrets/datasets/logs while preserving artifacts/."""
    should_ignore = [
        ".env",
        ".env.local",
        "local.env",
        "my.env",
        "cert.pem",
        "private.key",
        "service_credentials.json",
        "client_secret.json",
        ".secrets/token",
        "logs/test.log",
        "debug.log",
        "runs/r1/results.json",
        "jobs/j1/log.txt",
        "tasks/t1/data.pdf",
        "datasets/d1/file.csv",
        "data/raw.bin",
        ".huggingface/token",
        "ple/eval/run.py",
        "ple-kit/kit/check.py",
        "weights.pt",
        "model.safetensors",
    ]
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-z", "--stdin"],
        input=("\0".join(should_ignore) + "\0").encode("utf-8"),
        capture_output=True,
    )
    assert proc.returncode in (0, 1)
    ignored = {p for p in proc.stdout.decode("utf-8").split("\0") if p}
    missing = set(should_ignore) - ignored
    assert ignored == set(should_ignore), f"Unignored sensitive paths: {missing}"

    must_allow = [
        "logs/.gitkeep",
        "artifacts",
        "artifacts/data-center-site-model/model.ifc",
        "artifacts/task/run.log",
    ]
    proc_allow = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-z", "--stdin"],
        input=("\0".join(must_allow) + "\0").encode("utf-8"),
        capture_output=True,
    )
    assert proc_allow.returncode in (0, 1)
    wrongly_ignored = {p for p in proc_allow.stdout.decode("utf-8").split("\0") if p}
    assert not wrongly_ignored, f"Must not ignore artifacts or .gitkeep: {wrongly_ignored}"
