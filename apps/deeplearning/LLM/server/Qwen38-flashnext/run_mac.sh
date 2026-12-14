#!/usr/bin/env bash
# Native Ollama server for Apple Silicon MacBook Pro (including late 2024).
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/command_history.sh"
source "${SCRIPT_DIR}/../service_address.sh"
source "${SCRIPT_DIR}/../model_progress.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") [port] [--dry-run]

Starts native Ollama with Apple GPU acceleration. Default port: 26000.
Auto model: RAM >=32 GiB: Qwen3.8 27B; >=16 GiB: Qwen3 8B; else: Qwen3 4B.
Flash-Next 125B is never selected automatically.
Stop with Ctrl+C. Models remain in ~/.ollama/models.

Examples:
  ./$(basename "$0") --dry-run
  ./$(basename "$0") 26001
  MODEL=qwen3:8b ./$(basename "$0")

Environment:
  MODEL                  Override the automatic model choice
  OLLAMA_BIN             Path to a native ollama executable
  BIND_HOST              Listen address (default: 0.0.0.0; LAN access enabled)
  OLLAMA_CONTEXT_LENGTH  Context tokens (default: 4096; <16 GiB: 2048)
  OLLAMA_KEEP_ALIVE      Idle model retention (default: 5m)
EOF
}

PORT=26000
port_set=0
dry_run=0
for arg in "$@"; do
  case "$arg" in
    -h|--help) usage; exit 0 ;;
    --dry-run) dry_run=1 ;;
    *)
      if (( port_set )) || [[ ! "$arg" =~ ^[0-9]{1,5}$ ]]; then
        usage >&2
        exit 2
      fi
      PORT=$((10#$arg))
      port_set=1
      ;;
  esac
done
if (( PORT < 1 || PORT > 65535 )); then
  echo "[ERROR] Invalid port: $PORT" >&2
  exit 2
fi
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "[ERROR] Run from a native arm64 terminal on an Apple Silicon Mac." >&2
  exit 1
fi
mac_version="$(sw_vers -productVersion)"
if (( ${mac_version%%.*} < 14 )); then
  echo "[ERROR] macOS 14 or newer is required." >&2
  exit 1
fi
ram_bytes="$(sysctl -n hw.memsize)"
[[ "$ram_bytes" =~ ^[0-9]+$ ]] || { echo "[ERROR] Cannot detect RAM." >&2; exit 1; }
ram_gib=$((ram_bytes / 1073741824))
if (( ram_gib >= 32 )); then
  default_model=qwen3.8:27b-q4_K_M
elif (( ram_gib >= 16 )); then
  default_model=qwen3:8b
else
  default_model=qwen3:4b
fi
MODEL="${MODEL:-$default_model}"
default_context=4096
if (( ram_gib < 16 )); then default_context=2048; fi
export OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-$default_context}"
if [[ ! "$OLLAMA_CONTEXT_LENGTH" =~ ^[1-9][0-9]{0,6}$ ]]; then
  echo "[ERROR] OLLAMA_CONTEXT_LENGTH must be a positive integer." >&2
  exit 2
fi
case "$MODEL" in
  qwen3.8-flash-next*)
    if (( ram_gib < 128 )); then
      echo "[ERROR] Flash-Next 125B is too large for this default setup (${ram_gib} GiB RAM)." >&2
      echo "[INFO] Use MODEL=$default_model instead." >&2
      exit 2
    fi
    echo "[WARN] Flash-Next is experimental here; even 128 GiB may be insufficient at runtime." >&2
    ;;
esac
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_MAX_LOADED_MODELS=1
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-5m}"
BIND_HOST="${BIND_HOST:-0.0.0.0}"
if [[ "$BIND_HOST" != 127.0.0.1 && "$BIND_HOST" != 0.0.0.0 ]]; then
  echo "[ERROR] BIND_HOST must be 127.0.0.1 or 0.0.0.0." >&2
  exit 2
fi
echo "[INFO] macOS $mac_version / ${ram_gib} GiB unified memory"
echo "[INFO] Model: $MODEL; context: $OLLAMA_CONTEXT_LENGTH; parallel requests: 1"
echo "[INFO] API: http://${BIND_HOST}:${PORT}; OpenAI API: http://127.0.0.1:${PORT}/v1"
if (( dry_run )); then exit 0; fi

if [[ -z "${OLLAMA_BIN:-}" ]]; then
  OLLAMA_BIN="$(command -v ollama || true)"
  if [[ -z "$OLLAMA_BIN" ]]; then
    for candidate in /Applications/Ollama.app/Contents/Resources/ollama \
      "$HOME/Applications/Ollama.app/Contents/Resources/ollama"; do
      if [[ -x "$candidate" ]]; then OLLAMA_BIN="$candidate"; break; fi
    done
  fi
fi
if [[ -z "$OLLAMA_BIN" || ! -x "$OLLAMA_BIN" ]]; then
  echo "[ERROR] Install/update native Ollama from https://ollama.com/download/mac" >&2
  echo "[INFO] Homebrew alternative: brew install ollama" >&2
  exit 1
fi
command -v lsof >/dev/null || { echo "[ERROR] lsof is required." >&2; exit 1; }
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "[ERROR] Port $PORT is occupied. Choose another port; existing services are left running." >&2
  exit 1
fi

export OLLAMA_HOST="${BIND_HOST}:${PORT}"
record_command env "OLLAMA_HOST=$OLLAMA_HOST" "OLLAMA_CONTEXT_LENGTH=$OLLAMA_CONTEXT_LENGTH" "$OLLAMA_BIN" serve
"$OLLAMA_BIN" serve &
server_pid=$!
cleanup() {
  kill "$server_pid" 2>/dev/null || true
  wait "$server_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# The daemon inherits the bind address; subsequent CLI calls use loopback.
export OLLAMA_HOST="127.0.0.1:${PORT}"
ready=0
for ((attempt=0; attempt<60; attempt++)); do
  if ! kill -0 "$server_pid" 2>/dev/null; then
    echo "[ERROR] Ollama server exited during startup; see output above." >&2
    exit 1
  fi
  if "$OLLAMA_BIN" list >/dev/null 2>&1; then ready=1; break; fi
  sleep 1
done
if (( ready == 0 )); then
  echo "[ERROR] Ollama did not become ready within 60 seconds." >&2
  exit 1
fi
pretty_ensure_model "$OLLAMA_BIN" "$MODEL"
echo "[INFO] Ready. The first request loads the model into memory. Stop with Ctrl+C."
echo "[INFO] GPU check: OLLAMA_HOST=127.0.0.1:${PORT} \"$OLLAMA_BIN\" ps"
print_service_address "$PORT" "$BIND_HOST" "$(detect_local_ips)"
wait "$server_pid"
