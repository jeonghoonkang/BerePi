#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="${APP_DIR}/logs"
PID_FILE="${APP_DIR}/server.pid"
mkdir -p "${LOG_DIR}"

export LLM_ROUTING_HOST="${LLM_ROUTING_HOST:-0.0.0.0}"
export LLM_ROUTING_PORT="${LLM_ROUTING_PORT:-4004}"

if [[ -f "${PID_FILE}" ]] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
  echo "LLM Routing is already running with PID $(cat "${PID_FILE}")"
  exit 0
fi
rm -f "${PID_FILE}"

if python3 - "${LLM_ROUTING_PORT}" <<'PY'
import socket
import sys

port = int(sys.argv[1])
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.settimeout(1)
    raise SystemExit(0 if sock.connect_ex(("127.0.0.1", port)) == 0 else 1)
PY
then
  echo "Port ${LLM_ROUTING_PORT} is already in use." >&2
  exit 1
fi

cd "${APP_DIR}"
: > "${LOG_DIR}/server.log"
nohup python3 -u server_routing.py --host "${LLM_ROUTING_HOST}" --port "${LLM_ROUTING_PORT}" >> "${LOG_DIR}/server.log" 2>&1 &
pid=$!
echo "$pid" > "${PID_FILE}"
echo "LLM Routing PID $pid: 기억 DB 검사 및 서버 시작 중 (logs/server.log)"
printed_lines=0
show_startup_log() {
  local line_count
  line_count=$(( $(wc -l < "${LOG_DIR}/server.log") ))
  if (( line_count > printed_lines )); then
    sed -n "$((printed_lines + 1)),${line_count}p" "${LOG_DIR}/server.log"
    printed_lines=$line_count
  fi
}
while ! grep -q '^LLM Routing listening on ' "${LOG_DIR}/server.log"; do
  show_startup_log
  if ! kill -0 "$pid" 2>/dev/null; then
    if [[ "$(cat "${PID_FILE}" 2>/dev/null || true)" == "$pid" ]]; then
      rm -f "${PID_FILE}"
    fi
    show_startup_log >&2
    exit 1
  fi
  sleep 1
done
show_startup_log
echo "LLM Routing started at http://127.0.0.1:${LLM_ROUTING_PORT} with PID $pid"
if [[ -t 1 ]]; then
  python3 -c 'from server_routing import show_startup_password; show_startup_password()'
fi
