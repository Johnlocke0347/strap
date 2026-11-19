#!/usr/bin/env bash
# Idempotent setup script for GitHub Codespaces (Debian/Ubuntu Dev Container).
# Expects Docker-in-Docker and uv via .devcontainer/devcontainer.json.
# Installs Harbor, Python 3.11 + 3.12, clones google-research/ple OUTSIDE this
# repository (so `kit check` never warns about a nested competition clone),
# syncs both uv environments, and authenticates Hugging Face if $HF_TOKEN is set.
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HARNESS_DIR="${HARNESS_DIR:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
PLE_DIR="${PLE_DIR:-$HOME/ple-workspace/ple}"
PLE_REPO_URL="${PLE_REPO_URL:-https://github.com/google-research/ple.git}"

echo "==> [1/5] Checking OS tools (jq, curl, openssl)..."
if ! command -v jq >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y jq
fi

echo "==> [2/5] Checking uv and installing Python 3.11 + 3.12 + harbor==0.20.0..."
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

uv python install 3.11 3.12
uv tool install --python 3.12 --force --with websockets harbor==0.20.0

echo "==> [3/5] Cloning google-research/ple outside harness at ${PLE_DIR}..."
mkdir -p "$(dirname "${PLE_DIR}")"
if [[ ! -d "${PLE_DIR}/.git" ]]; then
  git clone "${PLE_REPO_URL}" "${PLE_DIR}"
else
  echo "PLE repo already present at ${PLE_DIR}"
fi

echo "==> [4/5] Syncing Python environments..."
(
  cd "${PLE_DIR}"
  uv sync
)
(
  cd "${HARNESS_DIR}"
  uv sync --dev
)

echo "==> [5/5] Checking Codespaces secrets & Hugging Face auth..."
if [[ -n "${HF_TOKEN:-}" ]]; then
  (
    cd "${PLE_DIR}"
    uv run hf auth login --token "${HF_TOKEN}"
  )
  HF_STATUS="set (authenticated)"
else
  echo "WARNING: HF_TOKEN is not set in this shell." >&2
  echo "  Add HF_TOKEN and GEMINI_API_KEY under GitHub -> Settings -> Codespaces -> Secrets," >&2
  echo "  grant access to this repository, rebuild/restart the Codespace, and re-run this script." >&2
  HF_STATUS="MISSING"
fi

if [[ -n "${GEMINI_API_KEY:-}" ]]; then
  GEMINI_STATUS="set"
else
  GEMINI_STATUS="MISSING"
fi

echo ""
echo "Codespace setup summary:"
echo "  Harness dir:     ${HARNESS_DIR}"
echo "  PLE dir:         ${PLE_DIR}"
echo "  Docker:          $(docker --version 2>/dev/null || echo 'starting daemon / not ready yet')"
echo "  uv:              $(uv --version)"
echo "  Harbor:          $(harbor --version 2>/dev/null || echo 'installed in ~/.local/bin')"
echo "  HF_TOKEN:        ${HF_STATUS}"
echo "  GEMINI_API_KEY:  ${GEMINI_STATUS}"
echo ""
echo "Next: Follow Option A in ${HARNESS_DIR}/RUNBOOK.md."
