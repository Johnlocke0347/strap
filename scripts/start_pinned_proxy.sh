#!/usr/bin/env bash
set -euo pipefail

ROUTE="${OPENROUTER_ROUTE:-free}"
PORT="${PROXY_PORT:-4000}"
ENV_FILE="${PROXY_ENV_FILE:-/tmp/ple-pinned-proxy.env}"
LOG_FILE="${PROXY_LOG_FILE:-/tmp/litellm_pinned.log}"
PID_FILE="${PROXY_PID_FILE:-/tmp/litellm_pinned.pid}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --route)
      ROUTE="${2:?missing value for --route}"
      shift 2
      ;;
    --port)
      PORT="${2:?missing value for --port}"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
case "$ROUTE" in
  free)
    CONFIG_PATH="$SCRIPT_DIR/litellm_pinned.yaml"
    HARNESS_ROUTER="openrouter"
    HARNESS_ROUTE_TIER="free"
    NEED_KEY="OPENROUTER_API_KEY"
    ;;
  paid)
    CONFIG_PATH="$SCRIPT_DIR/litellm_pinned_paid.yaml"
    HARNESS_ROUTER="openrouter"
    HARNESS_ROUTE_TIER="paid"
    NEED_KEY="OPENROUTER_API_KEY"
    ;;
  free-aistudio)
    CONFIG_PATH="$SCRIPT_DIR/litellm_pinned_aistudio.yaml"
    HARNESS_ROUTER="google-direct"
    HARNESS_ROUTE_TIER="free-aistudio"
    NEED_KEY="GEMINI_API_KEY"
    ;;
  cerebras|free-cerebras)
    CONFIG_PATH="$SCRIPT_DIR/litellm_pinned_cerebras.yaml"
    HARNESS_ROUTER="cerebras"
    HARNESS_ROUTE_TIER="free-cerebras"
    NEED_KEY="CEREBRAS_API_KEY"
    ;;
  *)
    echo "Unsupported --route '$ROUTE' (expected 'free', 'paid', 'free-aistudio', or 'free-cerebras')" >&2
    exit 2
    ;;
esac

for candidate_env in "$HOME/.env" "$SCRIPT_DIR/../.env" "$ENV_FILE"; do
  if [[ -f "$candidate_env" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$candidate_env"
    set +a
  fi
done

if [[ -z "${MODEL_PROXY_KEY:-}" ]]; then
  MODEL_PROXY_KEY="$(python3 -c 'import secrets; print("sk-ple-" + secrets.token_hex(16))')"
fi
cat > "$ENV_FILE" <<ENVEOF
MODEL_PROXY_URL=http://localhost:${PORT}
MODEL_PROXY_KEY=${MODEL_PROXY_KEY}
HARNESS_ROUTER=${HARNESS_ROUTER}
HARNESS_ROUTE_TIER=${HARNESS_ROUTE_TIER}
ENVEOF
chmod 600 "$ENV_FILE"

export OPENROUTER_API_KEY="$(printf '%s' "${OPENROUTER_API_KEY:-}" | tr -d '[:space:]')"
export GEMINI_API_KEY="$(printf '%s' "${GEMINI_API_KEY:-}" | tr -d '[:space:]')"
export CEREBRAS_API_KEY="$(printf '%s' "${CEREBRAS_API_KEY:-}" | tr -d '[:space:]')"
export MODEL_PROXY_KEY
if [[ -z "${!NEED_KEY:-}" ]]; then
  echo "${NEED_KEY} is required in the environment for --route ${ROUTE}." >&2
  exit 1
fi

pkill -f "litellm --config" || true
sleep 1

setsid nohup uv run --offline --no-project --python 3.11 \
  --with 'litellm[proxy,google]==1.90.0' \
  litellm --config "$CONFIG_PATH" \
  --host 0.0.0.0 --port "$PORT" \
  </dev/null >"$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"

for i in $(seq 1 30); do
  CODE=$(curl -sS -o /tmp/v1_models.json -w "%{http_code}" \
    -H "Authorization: Bearer $MODEL_PROXY_KEY" \
    "http://127.0.0.1:${PORT}/v1/models" || echo "000")
  if [[ "$CODE" == "200" ]]; then
    BRIDGE_CODE=$(curl -sS -o /dev/null -w "%{http_code}" \
      -H "Authorization: Bearer $MODEL_PROXY_KEY" \
      "http://172.17.0.1:${PORT}/v1/models" || echo "000")
    echo "LiteLLM started cleanly (route=$ROUTE, pid=$(cat "$PID_FILE"), localhost=$CODE, docker_bridge=$BRIDGE_CODE)"
    exit 0
  fi
  sleep 1
done

echo "LiteLLM failed to become ready within 30s. Log tail:" >&2
tail -n 40 "$LOG_FILE" >&2 || true
exit 1
