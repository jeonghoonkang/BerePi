#!/usr/bin/env bash
# Start native Qwen and FLUX together; stop only processes started here.
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/command_history.sh"
QWEN_PORT="${1:-26000}"
FLUX_PORT="${2:-26010}"
if [[ "$QWEN_PORT" == --help || "$QWEN_PORT" == -h ]]; then
  echo "Usage: $0 [qwen_port=26000] [flux_port=26010] [--setup|--dry-run]"; exit 0
fi
if (( $# > 3 )); then echo "Too many arguments" >&2; exit 2; fi
option="${3:-}"
if [[ -n "$option" && "$option" != --setup && "$option" != --dry-run ]]; then
  echo "Invalid option: $option" >&2; exit 2
fi
for port in "$QWEN_PORT" "$FLUX_PORT"; do
  if [[ ! "$port" =~ ^[0-9]{1,5}$ ]] || (( 10#$port < 1 || 10#$port > 65535 )); then
    echo "Invalid port: $port" >&2; exit 2
  fi
done
QWEN_PORT=$((10#$QWEN_PORT)); FLUX_PORT=$((10#$FLUX_PORT))
if (( QWEN_PORT == FLUX_PORT )); then echo "Qwen and FLUX ports must differ." >&2; exit 2; fi
"${SCRIPT_DIR}/run_mac.sh" "$QWEN_PORT" --dry-run
if [[ "$option" == --dry-run ]]; then
  exec "${SCRIPT_DIR}/run_flux_mac.sh" "$FLUX_PORT" --dry-run
fi
ram_bytes="$(sysctl -n hw.memsize)"
if (( ram_bytes < 64 * 1073741824 )); then
  echo "[ERROR] This combined launcher requires at least 64 GiB RAM. Use the individual launchers on smaller Macs." >&2
  exit 1
fi
qwen_pid=""
flux_pid=""
cleanup() {
  trap - EXIT INT TERM
  for pid in "$qwen_pid" "$flux_pid"; do
    if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; fi
  done
  for pid in "$qwen_pid" "$flux_pid"; do
    if [[ -n "$pid" ]]; then wait "$pid" 2>/dev/null || true; fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
flux_args=("$FLUX_PORT")
if [[ "$option" == --setup ]]; then flux_args+=(--setup); fi
"${SCRIPT_DIR}/run_flux_mac.sh" "${flux_args[@]}" &
flux_pid=$!
OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-1m}" "${SCRIPT_DIR}/run_mac.sh" "$QWEN_PORT" &
qwen_pid=$!
echo "[INFO] Qwen port: $QWEN_PORT; FLUX port: $FLUX_PORT. Ctrl+C stops both."
while kill -0 "$qwen_pid" 2>/dev/null && kill -0 "$flux_pid" 2>/dev/null; do sleep 1; done
echo "[ERROR] One service exited; stopping the companion service." >&2
exit 1
