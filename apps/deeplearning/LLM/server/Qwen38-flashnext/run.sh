#!/usr/bin/env bash
# DGX Spark: Ollama Qwen3.8-Flash-Next server.
set -euo pipefail

SCRIPT_VERSION="1.1.0"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/command_history.sh"
source "${SCRIPT_DIR}/../service_address.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") [port]

Starts an Ollama NVIDIA GPU container and downloads Qwen3.8-Flash-Next.
Default port: 26000. Stop with Ctrl+C.

Examples:
  $(basename "$0")
  $(basename "$0") 26001
  IMAGE=ollama/ollama:latest $(basename "$0") 26001

Environment:
  IMAGE                  Ollama image (default: ollama/ollama:latest)
  MODEL                  Model (default: qwen3.8-flash-next:125b-a6b-q4_K_M)
  MODEL_VOLUME           Persistent Docker volume (default: ollama-qwen38)
  OLLAMA_CONTEXT_LENGTH  Context tokens (default: 4096)
  OLLAMA_NUM_PARALLEL    Parallel requests (default: 1)
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi
if [[ $# -gt 1 ]]; then
  usage >&2
  exit 2
fi

PORT="${1:-26000}"
# Limit digit count before arithmetic; interpret leading zeros as decimal.
if [[ ! "$PORT" =~ ^[0-9]{1,5}$ ]]; then
  echo "[ERROR] Invalid port: $PORT" >&2
  exit 2
fi
PORT=$((10#$PORT))
if (( PORT < 1 || PORT > 65535 )); then
  echo "[ERROR] Invalid port: $PORT" >&2
  exit 2
fi

MODEL="${MODEL:-qwen3.8-flash-next:125b-a6b-q4_K_M}"
case "$MODEL" in
  *mlx*|*nvfp4*)
    echo "[ERROR] Select a CUDA-compatible GGUF tag; the published MLX/NVFP4 tags are for Apple MLX." >&2
    exit 2
    ;;
esac

command -v docker >/dev/null 2>&1 || {
  echo "[ERROR] Docker and NVIDIA Container Toolkit must be installed." >&2
  exit 1
}
DOCKER=(docker)
if (( EUID != 0 )); then
  DOCKER=(sudo docker)
fi

echo "[INFO] $(basename "$0") version ${SCRIPT_VERSION}"
echo "[INFO] Model: ${MODEL}; API: http://0.0.0.0:${PORT}"
echo "[INFO] Default Q4_K_M download is about 120GB; leave room for runtime memory and KV cache."

# Match dgx_spark/server/run.sh: foreground GPU container, host networking,
# configurable port/image. Model files persist after the container is removed.
LOCAL_IPS="$(detect_local_ips)"
DOCKER_INTERACTIVE=(-i)
if [[ -t 0 && -t 1 ]]; then DOCKER_INTERACTIVE+=(-t); fi
server_command=("${DOCKER[@]}" run --rm "${DOCKER_INTERACTIVE[@]}" \
  --name "qwen38-flashnext-${PORT}" \
  --gpus all \
  --network host \
  -e OLLAMA_HOST="0.0.0.0:${PORT}" \
  -e OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-4096}" \
  -e OLLAMA_NUM_PARALLEL="${OLLAMA_NUM_PARALLEL:-1}" \
  -e OLLAMA_MAX_LOADED_MODELS=1 \
  -e MODEL="${MODEL}" \
  -e API_PORT="${PORT}" \
  -e LOCAL_IPS="${LOCAL_IPS}" \
  -v "${SCRIPT_DIR}/../service_address.sh:/opt/berepi/service_address.sh:ro" \
  -v "${SCRIPT_DIR}/../model_progress.sh:/opt/berepi/model_progress.sh:ro" \
  -v "${SCRIPT_DIR}/../model_progress.py:/opt/berepi/model_progress.py:ro" \
  -v "${MODEL_VOLUME:-ollama-qwen38}:/root/.ollama" \
  --entrypoint /bin/bash \
  "${IMAGE:-ollama/ollama:latest}" -c '
set -euo pipefail
ollama serve &
server_pid=$!
cleanup() {
  kill "$server_pid" 2>/dev/null || true
  wait "$server_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap "exit 130" INT
trap "exit 143" TERM

# The CLI connects through loopback while the daemon listens on all interfaces.
export OLLAMA_HOST="127.0.0.1:${API_PORT}"
ready=0
for ((attempt=0; attempt<60; attempt++)); do
  kill -0 "$server_pid" 2>/dev/null || {
    echo "[ERROR] Ollama server exited during startup." >&2
    exit 1
  }
  if ollama list >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if (( ready == 0 )); then
  echo "[ERROR] Ollama did not become ready within 60 seconds." >&2
  exit 1
fi
source /opt/berepi/model_progress.sh
pretty_ensure_model ollama "$MODEL"
echo "[INFO] Model available. Ready for requests on port ${API_PORT}."
echo "[INFO] The first request loads the model; inspect GPU allocation with ollama ps."
source /opt/berepi/service_address.sh
print_service_address "$API_PORT" 0.0.0.0 "$LOCAL_IPS"
wait "$server_pid"
')
record_command "${server_command[@]}"
exec "${server_command[@]}"
