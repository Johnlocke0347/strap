#!/usr/bin/env bash
# Idempotent Ubuntu VM bootstrap for Physical-Engineering's Last Exam (PLE).
# Installs Docker Engine, uv, Python 3.11 + 3.12, harbor==0.20.0 (+ websockets),
# clones google-research/ple and this harness repo side by side, syncs venvs,
# and authenticates Hugging Face CLI using $HF_TOKEN from the environment.
#
# Usage:
#   export HF_TOKEN="hf_..."
#   export HARNESS_REPO_URL="https://github.com/<you>/<your-harness-repo>.git"
#   bash scripts/setup_vm.sh
#
# Optional overrides:
#   WORKSPACE_DIR="$HOME/ple-workspace"
#   PLE_REPO_URL="https://github.com/google-research/ple.git"
set -euo pipefail

if [[ -z "${HF_TOKEN:-}" ]]; then
  echo "ERROR: HF_TOKEN is not set. Export your Hugging Face read token first:" >&2
  echo "  export HF_TOKEN=\"hf_<your_token>\"" >&2
  exit 1
fi

WORKSPACE_DIR="${WORKSPACE_DIR:-$HOME/ple-workspace}"
PLE_REPO_URL="${PLE_REPO_URL:-https://github.com/google-research/ple.git}"
PLE_DIR="${PLE_DIR:-$WORKSPACE_DIR/ple}"
HARNESS_REPO_URL="${1:-${HARNESS_REPO_URL:-}}"
HARNESS_DIR="${HARNESS_DIR:-$WORKSPACE_DIR/ple-agent-harness}"

if [[ ! -d "${HARNESS_DIR}/.git" && -z "${HARNESS_REPO_URL}" ]]; then
  echo "ERROR: HARNESS_REPO_URL is not set and ${HARNESS_DIR} is not already cloned." >&2
  echo "Set HARNESS_REPO_URL (or pass it as \$1) to your GitHub harness repo URL." >&2
  exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
  echo "ERROR: This script targets Ubuntu/Debian (apt-get not found)." >&2
  exit 1
fi

echo "==> [1/6] Installing OS prerequisites (curl, git, ca-certificates, jq, openssl)..."
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl git gnupg lsb-release jq openssl

echo "==> [2/6] Installing Docker Engine (if not already present)..."
if ! command -v docker >/dev/null 2>&1; then
  sudo install -m 0755 -d /etc/apt/keyrings
  . /etc/os-release
  DISTRO_ID="${ID:-ubuntu}"
  CODENAME="${VERSION_CODENAME:-$(lsb_release -cs)}"
  sudo curl -fsSL "https://download.docker.com/linux/${DISTRO_ID}/gpg" -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${DISTRO_ID} ${CODENAME} stable" | \
    sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
else
  echo "Docker already installed: $(docker --version)"
fi

if command -v systemctl >/dev/null 2>&1; then
  sudo systemctl enable --now docker || true
fi

if ! id -nG "$USER" | tr ' ' '\n' | grep -qx "docker"; then
  sudo usermod -aG docker "$USER"
  ADDED_DOCKER_GROUP=1
else
  ADDED_DOCKER_GROUP=0
fi

echo "==> [3/6] Installing uv and Python 3.11 + 3.12..."
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
else
  echo "uv already installed: $(uv --version)"
fi

if [[ -f "$HOME/.bashrc" ]] && ! grep -q 'HOME/.local/bin' "$HOME/.bashrc"; then
  printf '\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$HOME/.bashrc"
fi

uv python install 3.12 3.11

echo "==> [4/6] Installing harbor==0.20.0 (with websockets)..."
uv tool install --python 3.12 --force --with websockets harbor==0.20.0

echo "==> [5/6] Cloning google-research/ple and harness side-by-side in ${WORKSPACE_DIR}..."
mkdir -p "${WORKSPACE_DIR}"

if [[ ! -d "${PLE_DIR}/.git" ]]; then
  git clone "${PLE_REPO_URL}" "${PLE_DIR}"
else
  echo "PLE repo already present at ${PLE_DIR}"
fi

if [[ ! -d "${HARNESS_DIR}/.git" ]]; then
  git clone "${HARNESS_REPO_URL}" "${HARNESS_DIR}"
else
  echo "Harness repo already present at ${HARNESS_DIR}"
fi

echo "==> [6/6] Syncing Python environments and authenticating Hugging Face CLI..."
(
  cd "${PLE_DIR}"
  uv sync
  uv run hf auth login --token "${HF_TOKEN}"
)

(
  cd "${HARNESS_DIR}"
  uv sync --dev
)

echo ""
echo "Setup complete!"
echo "  PLE kit:     ${PLE_DIR}"
echo "  Harness:     ${HARNESS_DIR}"
echo "  Docker:      $(docker --version)"
echo "  uv:          $(uv --version)"
echo "  Harbor:      $(harbor --version 2>/dev/null || echo 'installed in ~/.local/bin')"
if [[ "${ADDED_DOCKER_GROUP}" -eq 1 ]]; then
  echo ""
  echo "IMPORTANT: Added ${USER} to the 'docker' group."
  echo "Log out and log back in (or run: newgrp docker) before running Docker commands."
fi
echo ""
echo "Next: Follow ${HARNESS_DIR}/RUNBOOK.md step-by-step."
