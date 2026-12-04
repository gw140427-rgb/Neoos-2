#!/usr/bin/env sh
# NeoOS-2 container entrypoint.
#
# One image, four services, one port:
#   NEOOS_SERVICE=podroid  컨테이너 패널 (기본)   · /health, /api/instances…
#   NEOOS_SERVICE=status   읽기 전용 상태 API     · /health, /api/status
#   NEOOS_SERVICE=mcp      MCP streamable-http    · /mcp
#   NEOOS_SERVICE=ai       /ai 채팅 백엔드         · /health, /chat
#
# PORT 규칙: PORT 가 있으면 그대로 쓴다. 없으면 Hugging Face Space(SPACE_ID 존재)는
# 7860, 그 밖의 호스트(EC2·Render·Railway·compose)는 8000.
set -eu

log() { printf '[neoos] %s\n' "$*" >&2; }

if [ -z "${PORT:-}" ]; then
  if [ -n "${SPACE_ID:-}" ]; then
    PORT=7860
  else
    PORT=8000
  fi
fi
export PORT
export HOST="${HOST:-0.0.0.0}"

SERVICE="${NEOOS_SERVICE:-podroid}"
DATA_DIR="${NEOOS_DATA_DIR:-/data}"
APP_DIR="${NEOOS_APP_DIR:-/app}"

case "$SERVICE" in
  podroid|status)
    if [ ! -S /var/run/docker.sock ]; then
      log "경고: /var/run/docker.sock 이 없습니다. $SERVICE 는 뜨지만 컨테이너 API 는"
      log "      docker_error 로 답합니다 (호스트 소켓을 마운트하거나, 이 호스트에서는"
      log "      NEOOS_SERVICE=ai 또는 mcp 를 쓰세요)."
    elif [ ! -w /var/run/docker.sock ]; then
      log "경고: /var/run/docker.sock 에 쓸 수 없습니다. 컨테이너 사용자(uid $(id -u))를"
      log "      호스트 docker 그룹에 넣어 주세요 (compose 의 group_add: DOCKER_GID)."
    fi
    ;;
  mcp)
    mkdir -p "$DATA_DIR" 2>/dev/null || true
    export NEOOS_DB_PATH="${NEOOS_DB_PATH:-$DATA_DIR/neoos.sqlite3}"
    export NEOOS_MCP_TRANSPORT="${NEOOS_MCP_TRANSPORT:-streamable-http}"
    if [ "$NEOOS_MCP_TRANSPORT" = "streamable-http" ] && [ -z "${NEOOS_MCP_TOKEN:-}" ]; then
      log "NEOOS_MCP_TOKEN 이 비어 있습니다. streamable-http 모드에서는 앱이 32자 이상의"
      log "토큰을 요구하며 종료합니다."
    fi
    log "SQLite: $NEOOS_DB_PATH"
    ;;
  ai)
    export NEO_PORT="$PORT"
    if [ -z "${AI_BASE_URL:-}" ]; then
      log "AI_BASE_URL 이 없습니다. 기본값(로컬 Ollama http://127.0.0.1:11434/v1)을 씁니다."
    fi
    ;;
  *)
    log "알 수 없는 NEOOS_SERVICE: $SERVICE (podroid | status | mcp | ai)"
    exit 2
    ;;
esac

log "service=$SERVICE host=$HOST port=$PORT"

case "$SERVICE" in
  podroid) exec python3 -u "$APP_DIR/podroid_vps_server.py" ;;
  status)  exec python3 -u "$APP_DIR/vps_server.py" ;;
  mcp)     exec python3 -u "$APP_DIR/neoos_mcp.py" ;;
  ai)      exec python3 -u "$APP_DIR/neo_ai_server.py" ;;
esac
