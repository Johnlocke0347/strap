#!/usr/bin/env bash
# Start a local LiteLLM proxy backed primarily by OpenRouter (`OPENROUTER_API_KEY`)
# with automatic fallback to Google AI Studio (`GEMINI_API_KEY`).
# Serves OpenAI-compatible and Gemini endpoints on http://0.0.0.0:4000 so
# Dockerized harness containers (via host.docker.internal) can run local smoke tests.
#
# Required env vars:
#   OPENROUTER_API_KEY and/or GEMINI_API_KEY - provider key(s), kept outside git
#   MODEL_PROXY_KEY                          - local bearer secret shared with LiteLLM
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_PATH="${LITELLM_CONFIG:-${SCRIPT_DIR}/litellm_aistudio.yaml}"
HOST="${MODEL_PROXY_HOST:-0.0.0.0}"
PORT="${MODEL_PROXY_PORT:-4000}"

if [[ -n "${OPENROUTER_API_KEY:-}" ]]; then
  OPENROUTER_API_KEY="$(printf '%s' "${OPENROUTER_API_KEY}" | tr -d '[:space:]')"
  export OPENROUTER_API_KEY
fi
if [[ -n "${GEMINI_API_KEY:-}" ]]; then
  GEMINI_API_KEY="$(printf '%s' "${GEMINI_API_KEY}" | tr -d '[:space:]')"
  export GEMINI_API_KEY
fi
if [[ -n "${MODEL_PROXY_KEY:-}" ]]; then
  MODEL_PROXY_KEY="$(printf '%s' "${MODEL_PROXY_KEY}" | tr -d '[:space:]')"
  export MODEL_PROXY_KEY
fi

if [[ -z "${OPENROUTER_API_KEY:-}" && -z "${GEMINI_API_KEY:-}" ]]; then
  echo "ERROR: Set OPENROUTER_API_KEY and/or GEMINI_API_KEY before starting the proxy." >&2
  exit 1
fi
: "${MODEL_PROXY_KEY:?Set MODEL_PROXY_KEY (e.g. export MODEL_PROXY_KEY=\$(openssl rand -hex 24))}"

if [[ ! -f "${CONFIG_PATH}" ]]; then
  echo "ERROR: LiteLLM config not found at ${CONFIG_PATH}" >&2
  exit 1
fi

OPENROUTER_STATUS=$([[ -n "${OPENROUTER_API_KEY:-}" ]] && echo "set" || echo "unset")
GEMINI_STATUS=$([[ -n "${GEMINI_API_KEY:-}" ]] && echo "set" || echo "unset")
echo "Starting dev LiteLLM proxy on http://${HOST}:${PORT} using ${CONFIG_PATH}"
echo "Providers: OPENROUTER_API_KEY=${OPENROUTER_STATUS}, GEMINI_API_KEY=${GEMINI_STATUS}"
echo "In another terminal, export MODEL_PROXY_URL=http://localhost:${PORT}"
exec uv run --no-project --python 3.11 --with 'litellm[proxy,google]==1.90.0' \
  litellm --config "${CONFIG_PATH}" --host "${HOST}" --port "${PORT}"
