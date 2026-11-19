#!/usr/bin/env bash
# Start a local LiteLLM proxy backed by Google AI Studio (`GEMINI_API_KEY`).
# Serves OpenAI-compatible and Gemini endpoints on http://0.0.0.0:4000 so
# Dockerized harness containers (via host.docker.internal) can run local smoke tests.
#
# Required env vars:
#   GEMINI_API_KEY   - Google AI Studio API key (kept outside git)
#   MODEL_PROXY_KEY  - Local bearer secret shared between kit/eval and LiteLLM
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_PATH="${LITELLM_CONFIG:-${SCRIPT_DIR}/litellm_aistudio.yaml}"
HOST="${MODEL_PROXY_HOST:-0.0.0.0}"
PORT="${MODEL_PROXY_PORT:-4000}"

: "${GEMINI_API_KEY:?Set GEMINI_API_KEY (from Google AI Studio) before starting the proxy}"
: "${MODEL_PROXY_KEY:?Set MODEL_PROXY_KEY (e.g. export MODEL_PROXY_KEY=\$(openssl rand -hex 24))}"

if [[ ! -f "${CONFIG_PATH}" ]]; then
  echo "ERROR: LiteLLM config not found at ${CONFIG_PATH}" >&2
  exit 1
fi

echo "Starting AI Studio LiteLLM proxy on http://${HOST}:${PORT} using ${CONFIG_PATH}"
echo "In another terminal, export MODEL_PROXY_URL=http://localhost:${PORT}"
exec uv run --no-project --python 3.11 --with 'litellm[proxy,google]==1.90.0' \
  litellm --config "${CONFIG_PATH}" --host "${HOST}" --port "${PORT}"
