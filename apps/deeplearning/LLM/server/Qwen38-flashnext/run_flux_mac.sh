#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/command_history.sh"
source "${SCRIPT_DIR}/../service_address.sh"
PORT=26010
port_set=0
setup=0
dry_run=0
for arg in "$@"; do
  case "$arg" in
    --setup) setup=1 ;;
    --dry-run) dry_run=1 ;;
    -h|--help)
      echo "Usage: $0 [port] [--setup] [--dry-run]"
      echo "Default: FLUX.2 Klein 4B, 4-bit, 0.0.0.0:26010. --setup installs isolated MFLUX dependencies."
      exit 0 ;;
    *)
      if (( port_set )) || [[ ! "$arg" =~ ^[0-9]{1,5}$ ]]; then echo "Invalid argument: $arg" >&2; exit 2; fi
      PORT=$((10#$arg)); port_set=1 ;;
  esac
done
if (( PORT < 1 || PORT > 65535 )); then echo "Invalid port: $PORT" >&2; exit 2; fi
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "[ERROR] Native Apple Silicon macOS is required." >&2; exit 1
fi
BIND_HOST="${BIND_HOST:-0.0.0.0}"
if [[ "$BIND_HOST" != 0.0.0.0 && "$BIND_HOST" != 127.0.0.1 ]]; then
  echo "[ERROR] BIND_HOST must be 0.0.0.0 or 127.0.0.1." >&2; exit 2
fi
VENV="${FLUX_VENV:-${SCRIPT_DIR}/.venv-flux}"
PYTHON="${FLUX_PYTHON:-python3}"
KEY_FILE="${FLUX_KEY_FILE:-${SCRIPT_DIR}/flux_api_key.conf}"
OUTPUT_DIR="${FLUX_OUTPUT_DIR:-${SCRIPT_DIR}/flux_outputs}"
echo "[INFO] FLUX.2 Klein 4B: 4-bit / 4 steps / one generation at a time."
echo "[INFO] API key: $KEY_FILE; JPG output: $OUTPUT_DIR"
print_service_address "$PORT" "$BIND_HOST" "$(detect_local_ips)" imagegen
if (( dry_run )); then exit 0; fi
if (( setup )); then
  echo "[INFO] Installing FLUX Python dependencies (this is separate from model download)..."
  "$PYTHON" -c 'import sys; assert sys.version_info >= (3,11), "Python 3.11+ required"'
  if [[ ! -x "$VENV/bin/python" ]]; then "$PYTHON" -m venv "$VENV"; fi
  "$VENV/bin/python" -m pip install -r "${SCRIPT_DIR}/requirements-flux.txt"
  echo "[INFO] FLUX Python dependencies installed."
fi
if [[ ! -x "$VENV/bin/python" ]]; then
  echo "[ERROR] Run $0 --setup once to install MFLUX." >&2; exit 1
fi
"$VENV/bin/python" -c 'import importlib.util; assert importlib.util.find_spec("mflux"), "Run with --setup to install MFLUX"'
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "[ERROR] Port $PORT is occupied; existing service is left running." >&2; exit 1
fi
echo "[INFO] Preparing FLUX model cache. Download progress will appear in this terminal."
exec "$VENV/bin/python" -u "${SCRIPT_DIR}/flux_server.py" --host "$BIND_HOST" --port "$PORT" \
  --key-file "$KEY_FILE" --output-dir "$OUTPUT_DIR"
