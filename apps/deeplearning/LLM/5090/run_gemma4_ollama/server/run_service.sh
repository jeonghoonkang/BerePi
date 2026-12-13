#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${APP_DIR}/../../../server/model_progress.sh"

usage() {
  cat <<EOF
Usage: $(basename "$0") [service_port] [gpu] [ollama_port] [--ai-server-list-token TOKEN] [--webdav_store [0|1]]

Starts the Gemma4 service. When service_port is provided, a separate Ollama
instance is created under instances/ollama_<service_port>. GPU may be a device
index such as 0 or 1, or auto/all/metal/mps/cpu/none. If ollama_port is omitted, it
defaults to service_port + 10000.
--webdav_store 1 enables writing-tech-doc tools; 0 disables them.
With no value, --webdav_store enables the tools. When omitted, the
WRITING_TECH_DOC_TOOLS_ENABLED environment setting is preserved (default: enabled).

Examples:
  $(basename "$0")
  $(basename "$0") 2500 0
  $(basename "$0") 2501 1
  $(basename "$0") 2500 0 11434
  $(basename "$0") 2500 0 --webdav_store 1
  $(basename "$0") 2500 0 --webdav_store 0
  $(basename "$0") --ai-server-list-token ghp_xxx
  $(basename "$0") 8083 --ai-server-list-token ghp_xxx
  GEMMA4_SERVER_PORT=8084 $(basename "$0")
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

AI_SERVER_LIST_TOKEN_ARG=""
PORT_ARG=""
GPU_ARG=""
OLLAMA_PORT_ARG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --webdav_store|--webdav-store)
      export WRITING_TECH_DOC_TOOLS_ENABLED=1
      case "${2:-}" in
        0|1) export WRITING_TECH_DOC_TOOLS_ENABLED="$2"; shift ;;
      esac
      shift
      ;;
    --webdav_store=*|--webdav-store=*)
      webdav_store_value="${1#*=}"
      if [[ "${webdav_store_value}" != "0" && "${webdav_store_value}" != "1" ]]; then
        echo "--webdav_store expects 0 or 1" >&2
        exit 2
      fi
      export WRITING_TECH_DOC_TOOLS_ENABLED="${webdav_store_value}"
      shift
      ;;
    --ai-server-list-token)
      if [[ -z "${2:-}" ]]; then
        echo "--ai-server-list-token requires a token value" >&2
        usage >&2
        exit 2
      fi
      AI_SERVER_LIST_TOKEN_ARG="$2"
      shift 2
      ;;
    --ai-server-list-token=*)
      AI_SERVER_LIST_TOKEN_ARG="${1#*=}"
      shift
      ;;
    -*)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      if [[ -z "${PORT_ARG}" ]]; then
        PORT_ARG="$1"
      elif [[ -z "${GPU_ARG}" ]]; then
        GPU_ARG="$1"
      elif [[ -z "${OLLAMA_PORT_ARG}" ]]; then
        OLLAMA_PORT_ARG="$1"
      else
        echo "Unexpected argument: $1" >&2
        usage >&2
        exit 2
      fi
      shift
      ;;
  esac
done

if [[ -n "${PORT_ARG}" ]]; then
  if [[ ! "${PORT_ARG}" =~ ^[0-9]+$ ]] || (( "${PORT_ARG}" < 1 || "${PORT_ARG}" > 65535 )); then
    echo "Invalid port: ${PORT_ARG}" >&2
    usage >&2
    exit 2
  fi
  export GEMMA4_SERVER_PORT="${PORT_ARG}"
fi

if [[ -n "${GPU_ARG}" ]] && [[ ! "${GPU_ARG}" =~ ^[0-9]+$|^(auto|all|cpu|none|metal|mps)$ ]]; then
  echo "Invalid GPU selection: ${GPU_ARG}. Use a GPU index, auto, all, metal, mps, cpu, or none." >&2
  exit 2
fi

if [[ "${GPU_ARG}" == "metal" || "${GPU_ARG}" == "mps" ]] && [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Metal/MPS selection requires macOS." >&2
  exit 2
fi

if [[ -n "${OLLAMA_PORT_ARG}" ]]; then
  if [[ ! "${OLLAMA_PORT_ARG}" =~ ^[0-9]+$ ]] || (( OLLAMA_PORT_ARG < 1 || OLLAMA_PORT_ARG > 65535 )); then
    echo "Invalid Ollama port: ${OLLAMA_PORT_ARG}" >&2
    exit 2
  fi
fi

if [[ -n "${PORT_ARG}" ]]; then
  INSTANCE_DIR="${GEMMA4_INSTANCE_DIR:-${APP_DIR}/instances/ollama_${PORT_ARG}}"
  LOG_DIR="${GEMMA4_LOG_DIR:-${INSTANCE_DIR}/logs}"
  GPU_SELECTION_FILE="${GPU_SELECTION_FILE:-${INSTANCE_DIR}/gpu-selection}"
  MODEL_SELECTION_FILE="${MODEL_SELECTION_FILE:-${INSTANCE_DIR}/model-selection}"
  OLLAMA_PID_FILE="${OLLAMA_PID_FILE:-${INSTANCE_DIR}/ollama.pid}"
  effective_ollama_port="${OLLAMA_PORT_ARG:-$((PORT_ARG + 10000))}"
  if (( effective_ollama_port > 65535 )); then
    echo "Derived Ollama port is invalid: ${effective_ollama_port}. Pass ollama_port explicitly." >&2
    exit 2
  fi
  export OLLAMA_BASE_URL="${OLLAMA_BASE_URL:-http://127.0.0.1:${effective_ollama_port}}"
  export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:${effective_ollama_port}}"
else
  INSTANCE_DIR="${APP_DIR}"
  LOG_DIR="${GEMMA4_LOG_DIR:-${APP_DIR}/logs}"
  GPU_SELECTION_FILE="${GPU_SELECTION_FILE:-${APP_DIR}/gpu-selection}"
  MODEL_SELECTION_FILE="${MODEL_SELECTION_FILE:-${APP_DIR}/model-selection}"
  OLLAMA_PID_FILE="${OLLAMA_PID_FILE:-${APP_DIR}/ollama.pid}"
  export OLLAMA_BASE_URL="${OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
  export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"
fi
mkdir -p "${LOG_DIR}" "$(dirname "${GPU_SELECTION_FILE}")" "$(dirname "${OLLAMA_PID_FILE}")"
if [[ -n "${GPU_ARG}" ]]; then
  printf '%s\n' "${GPU_ARG}" > "${GPU_SELECTION_FILE}"
fi

export OLLAMA_MODEL="${OLLAMA_MODEL:-gemma4:31b}"
export OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-8192}"
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-60m}"
export GEMMA4_SERVER_HOST="${GEMMA4_SERVER_HOST:-0.0.0.0}"
export GEMMA4_SERVER_PORT="${GEMMA4_SERVER_PORT:-8082}"
export OLLAMA_PID_FILE
export GPU_SELECTION_FILE
export MODEL_SELECTION_FILE
export GEMMA4_LOG_DIR="${LOG_DIR}"

OLLAMA_PID=""
SERVER_PID=""
OLLAMA_USER_SERVICE_WAS_ACTIVE=0
OLLAMA_SYSTEM_SERVICE_STOP_MODE=""

port_is_open() {
  python3 - "$1" <<'PY'
import socket
import sys

port = int(sys.argv[1])
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.settimeout(1)
    raise SystemExit(0 if sock.connect_ex(("127.0.0.1", port)) == 0 else 1)
PY
}

port_owner() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"${port}" -sTCP:LISTEN 2>/dev/null || true
    return 0
  fi
  if command -v ss >/dev/null 2>&1; then
    ss -ltnp "sport = :${port}" 2>/dev/null || true
    return 0
  fi
  if command -v netstat >/dev/null 2>&1; then
    netstat -ltnp 2>/dev/null | awk -v port=":${port}" '$4 ~ port "$"'
  fi
}

server_is_healthy() {
  curl -fsS --max-time 2 "http://127.0.0.1:${GEMMA4_SERVER_PORT}/health" >/dev/null 2>&1
}

ensure_server_port_available() {
  if ! port_is_open "${GEMMA4_SERVER_PORT}"; then
    return 0
  fi

  if server_is_healthy; then
    echo "Gemma4 service is already running at http://127.0.0.1:${GEMMA4_SERVER_PORT}"
    echo "To restart it, stop the existing service first:"
    echo "  ${APP_DIR}/stop.sh"
    exit 0
  fi

  echo "Port ${GEMMA4_SERVER_PORT} is already in use, so Gemma4 service cannot start." >&2
  echo "Process using the port:" >&2
  port_owner "${GEMMA4_SERVER_PORT}" >&2
  echo "Use another port, for example:" >&2
  echo "  bash ${APP_DIR}/run_service.sh 8083" >&2
  exit 1
}

find_ollama_bin() {
  if [[ -n "${OLLAMA_BIN:-}" ]] && [[ -x "${OLLAMA_BIN}" ]]; then
    printf '%s\n' "${OLLAMA_BIN}"
    return 0
  fi

  if command -v ollama >/dev/null 2>&1; then
    command -v ollama
    return 0
  fi

  for candidate in /usr/local/bin/ollama /opt/homebrew/bin/ollama \
    /Applications/Ollama.app/Contents/Resources/ollama \
    "${HOME}/Applications/Ollama.app/Contents/Resources/ollama"; do
    if [[ -x "${candidate}" ]]; then
      printf '%s\n' "${candidate}"
      return 0
    fi
  done

  return 1
}

install_ollama() {
  if ! command -v curl >/dev/null 2>&1; then
    echo "Ollama is not installed, and curl is required to install it." >&2
    exit 1
  fi

  echo "${1:-Installing Ollama...}"
  curl -fsSL https://ollama.com/install.sh | sh
}

if ! OLLAMA_BIN="$(find_ollama_bin)"; then
  install_ollama "Ollama is not installed. Installing Ollama..."
  if ! OLLAMA_BIN="$(find_ollama_bin)"; then
    echo "Ollama installation finished, but the ollama command was not found." >&2
    exit 1
  fi
fi
export OLLAMA_BIN

cleanup() {
  # Only stop children owned by this invocation.
  local pid
  for pid in "${SERVER_PID}"; do
    [[ -n "${pid}" ]] && kill "${pid}" 2>/dev/null || true
  done
  for _ in {1..10}; do
    local running=0
    for pid in "${SERVER_PID}"; do
      if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
        running=1
      fi
    done
    (( running == 0 )) && break
    sleep 1
  done
  for pid in "${SERVER_PID}"; do
    if [[ -n "${pid}" ]]; then
      kill -KILL "${pid}" 2>/dev/null || true
      wait "${pid}" 2>/dev/null || true
    fi
  done
  if [[ -n "${OLLAMA_PID}" ]] && kill -0 "${OLLAMA_PID}" 2>/dev/null; then
    kill "${OLLAMA_PID}" 2>/dev/null || true
  fi
  rm -f "${OLLAMA_PID_FILE}"
  restore_managed_ollama_services
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

restore_managed_ollama_services() {
  if (( OLLAMA_USER_SERVICE_WAS_ACTIVE == 1 )); then
    echo "Restoring previously active user Ollama service..."
    systemctl --user start ollama.service >/dev/null 2>&1 || {
      echo "Warning: could not restore user ollama.service." >&2
    }
  fi

  case "${OLLAMA_SYSTEM_SERVICE_STOP_MODE}" in
    direct)
      echo "Restoring previously active system Ollama service..."
      systemctl --no-ask-password start ollama.service >/dev/null 2>&1 || {
        echo "Warning: could not restore system ollama.service." >&2
      }
      ;;
    sudo)
      echo "Restoring previously active system Ollama service..."
      sudo -n systemctl start ollama.service >/dev/null 2>&1 || {
        echo "Warning: run 'sudo systemctl start ollama.service' to restore the service." >&2
      }
      ;;
    sudo-interactive)
      echo "Restoring previously active system Ollama service..."
      if [[ -t 0 ]]; then
        sudo systemctl start ollama.service || {
          echo "Warning: run 'sudo systemctl start ollama.service' to restore the service." >&2
        }
      else
        echo "Warning: run 'sudo systemctl start ollama.service' to restore the service." >&2
      fi
      ;;
  esac
}

stop_ollama_pid() {
  local pid="$1"
  if [[ ! "${pid}" =~ ^[0-9]+$ ]] || ! kill -0 "${pid}" 2>/dev/null; then
    return 0
  fi

  local command_name
  command_name="$(ps -p "${pid}" -o comm= 2>/dev/null | xargs || true)"
  if [[ "$(basename "${command_name}")" != "ollama" ]]; then
    echo "Refusing to stop PID ${pid}: process is '${command_name:-unknown}', not ollama." >&2
    return 1
  fi

  echo "Stopping Ollama daemon PID ${pid}..."
  kill "${pid}" 2>/dev/null || true
  for _ in {1..10}; do
    if ! kill -0 "${pid}" 2>/dev/null; then
      return 0
    fi
    sleep 1
  done

  echo "Ollama PID ${pid} did not stop after 10 seconds; sending SIGKILL." >&2
  kill -9 "${pid}" 2>/dev/null || true
  for _ in {1..5}; do
    if ! kill -0 "${pid}" 2>/dev/null; then
      return 0
    fi
    sleep 1
  done
  echo "Ollama PID ${pid} is still running." >&2
  return 1
}

stop_loaded_ollama_models() {
  local model_name
  local found=0
  while read -r model_name; do
    [[ -z "${model_name}" || "${model_name}" == "NAME" ]] && continue
    found=1
    echo "Unloading Ollama model ${model_name}..."
    "${OLLAMA_BIN}" stop "${model_name}" >/dev/null 2>&1 || {
      echo "Warning: ollama stop ${model_name} failed; continuing with daemon shutdown." >&2
    }
  done < <("${OLLAMA_BIN}" ps 2>/dev/null | awk 'NR > 1 {print $1}' || true)

  if (( found == 0 )); then
    "${OLLAMA_BIN}" stop "${OLLAMA_MODEL}" >/dev/null 2>&1 || true
  fi
}

stop_managed_ollama_services() {
  if ! command -v systemctl >/dev/null 2>&1; then
    return 0
  fi

  if systemctl --user is-active --quiet ollama.service 2>/dev/null; then
    echo "Stopping active user ollama.service to prevent automatic restart..."
    if ! systemctl --user stop ollama.service; then
      echo "Could not stop user ollama.service." >&2
      return 1
    fi
    OLLAMA_USER_SERVICE_WAS_ACTIVE=1
  fi

  if systemctl is-active --quiet ollama.service 2>/dev/null; then
    echo "Stopping active system ollama.service to prevent automatic restart..."
    if systemctl --no-ask-password stop ollama.service 2>/dev/null; then
      OLLAMA_SYSTEM_SERVICE_STOP_MODE="direct"
    elif command -v sudo >/dev/null 2>&1 && sudo -n systemctl stop ollama.service 2>/dev/null; then
      OLLAMA_SYSTEM_SERVICE_STOP_MODE="sudo"
    elif command -v sudo >/dev/null 2>&1 && [[ -t 0 && -t 1 ]]; then
      echo "Administrator permission is required to restart Ollama with the selected GPU."
      if sudo systemctl stop ollama.service; then
        OLLAMA_SYSTEM_SERVICE_STOP_MODE="sudo-interactive"
      else
        echo "Could not stop system ollama.service." >&2
        return 1
      fi
    else
      cat >&2 <<'EOF'
Cannot stop the system-managed ollama.service without permission.
Run this once, then retry run_service.sh:
  sudo systemctl stop ollama.service
For unattended execution, allow non-interactive service control for this deployment user.
EOF
      return 1
    fi
  fi
}

ollama_listener_pids() {
  local host_port="${OLLAMA_BASE_URL#*://}"
  host_port="${host_port%%/*}"
  local port="${host_port##*:}"
  [[ "${port}" =~ ^[0-9]+$ ]] || port="11434"

  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -t -iTCP:"${port}" -sTCP:LISTEN 2>/dev/null | sort -u
    return 0
  fi
  if command -v ss >/dev/null 2>&1; then
    ss -ltnp "sport = :${port}" 2>/dev/null \
      | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' \
      | sort -u
    return 0
  fi

  echo "Cannot identify the Ollama listener safely: install lsof or iproute2 (ss)." >&2
  return 1
}

wait_until_ollama_stops() {
  for _ in {1..10}; do
    if ! curl -fsS --max-time 2 "${OLLAMA_BASE_URL}/api/tags" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done

  echo "Ollama is still reachable at ${OLLAMA_BASE_URL} after restart attempt." >&2
  return 1
}

stop_all_ollama_processes() {
  local -a candidate_pids=()
  local pid

  if curl -fsS --max-time 2 "${OLLAMA_BASE_URL}/api/tags" >/dev/null 2>&1; then
    stop_loaded_ollama_models
    stop_managed_ollama_services
  fi

  if [[ -n "${OLLAMA_PID}" ]]; then
    candidate_pids+=("${OLLAMA_PID}")
    OLLAMA_PID=""
  fi

  if [[ -f "${OLLAMA_PID_FILE}" ]]; then
    pid="$(cat "${OLLAMA_PID_FILE}")"
    [[ -n "${pid}" ]] && candidate_pids+=("${pid}")
    rm -f "${OLLAMA_PID_FILE}"
  fi

  if curl -fsS --max-time 2 "${OLLAMA_BASE_URL}/api/tags" >/dev/null 2>&1; then
    while read -r pid; do
      [[ -n "${pid}" ]] && candidate_pids+=("${pid}")
    done < <(ollama_listener_pids)
  fi

  if (( ${#candidate_pids[@]} > 0 )); then
    while read -r pid; do
      [[ -n "${pid}" ]] && stop_ollama_pid "${pid}"
    done < <(printf '%s\n' "${candidate_pids[@]}" | sort -nu)
  fi

  wait_until_ollama_stops
}

wait_for_ollama() {
  for _ in {1..30}; do
    if curl -fsS --max-time 2 "${OLLAMA_BASE_URL}/api/tags" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done

  echo "Ollama did not become reachable at ${OLLAMA_BASE_URL}" >&2
  return 1
}

cuda_device_for_gpu_selection() {
  local selected="$1"
  if ! command -v nvidia-smi >/dev/null 2>&1; then
    printf '%s\n' "${selected}"
    return 0
  fi

  local index uuid
  local -a gpu_indexes=()
  local -a gpu_uuids=()
  while IFS=, read -r index uuid; do
    index="$(echo "${index}" | xargs)"
    uuid="$(echo "${uuid}" | xargs)"
    [[ -z "${index}" || -z "${uuid}" ]] && continue
    gpu_indexes+=("${index}")
    gpu_uuids+=("${uuid}")
    if [[ "${index}" == "${selected}" && -n "${uuid}" ]]; then
      printf '%s\n' "${uuid}"
      return 0
    fi
  done < <(nvidia-smi --query-gpu=index,uuid --format=csv,noheader,nounits 2>/dev/null || true)

  if (( ${#gpu_indexes[@]} == 0 )); then
    echo "Warning: nvidia-smi did not return a GPU list; using gpu-selection=${selected} as CUDA_VISIBLE_DEVICES." >&2
    printf '%s\n' "${selected}"
    return 0
  fi

  if [[ "${selected}" =~ ^[0-9]+$ ]] && (( ${#gpu_indexes[@]} == 1 )); then
    echo "Warning: gpu-selection=${selected} is unavailable; using the only installed GPU index ${gpu_indexes[0]}." >&2
    printf '%s\n' "${gpu_uuids[0]}"
    return 0
  fi

  if [[ "${selected}" =~ ^[0-9]+$ ]]; then
    echo "Invalid gpu-selection=${selected}. Available GPU indexes: ${gpu_indexes[*]:-none}" >&2
    return 1
  fi

  printf '%s\n' "${selected}"
}

apply_gpu_selection() {
  local selected="auto"
  if [[ -f "${GPU_SELECTION_FILE}" ]]; then
    selected="$(tr -d '[:space:]' < "${GPU_SELECTION_FILE}")"
  fi

  if [[ "$(uname -s)" == "Darwin" ]]; then
    unset CUDA_VISIBLE_DEVICES
    echo "macOS: Ollama uses Apple Metal automatically; CPU selection is applied per API request."
    return 0
  fi
  if [[ "${selected}" == "metal" || "${selected}" == "mps" ]]; then
    echo "Metal/MPS selection requires macOS." >&2
    return 1
  fi

  case "${selected}" in
    ""|"auto"|"all")
      unset CUDA_VISIBLE_DEVICES
      ;;
    "cpu"|"none")
      export CUDA_VISIBLE_DEVICES="-1"
      ;;
    *)
      local cuda_device
      cuda_device="$(cuda_device_for_gpu_selection "${selected}")" || return 1
      export CUDA_VISIBLE_DEVICES="${cuda_device}"
      ;;
  esac
}

apply_model_selection() {
  if [[ -f "${MODEL_SELECTION_FILE}" ]]; then
    local selected
    selected="$(tr -d '[:space:]' < "${MODEL_SELECTION_FILE}")"
    if [[ -n "${selected}" ]]; then
      export OLLAMA_MODEL="${selected}"
    fi
  fi
}

start_ollama_if_needed() {
  if curl -fsS --max-time 2 "${OLLAMA_BASE_URL}/api/tags" >/dev/null 2>&1; then
    if [[ "$(uname -s)" == "Darwin" ]]; then
      echo "Using existing Ollama at ${OLLAMA_BASE_URL} (macOS)."
      echo "GPU selection for this existing instance is managed by Ollama."
      return 0
    fi
    echo "Existing Ollama is running at ${OLLAMA_BASE_URL}; restarting it to apply gpu-selection."
    restart_started_ollama
    return
  fi

  apply_gpu_selection
  "${OLLAMA_BIN}" serve >> "${LOG_DIR}/ollama.log" 2>&1 &
  OLLAMA_PID="$!"
  echo "${OLLAMA_PID}" > "${OLLAMA_PID_FILE}"
  wait_for_ollama
}

restart_started_ollama() {
  stop_all_ollama_processes
  apply_gpu_selection
  "${OLLAMA_BIN}" serve >> "${LOG_DIR}/ollama.log" 2>&1 &
  OLLAMA_PID="$!"
  echo "${OLLAMA_PID}" > "${OLLAMA_PID_FILE}"
  wait_for_ollama
}

pull_ollama_model() {
  local output_file
  output_file="$(mktemp)"

  if pretty_pull_model "${OLLAMA_BIN}" "${OLLAMA_MODEL}" 2>&1 | tee "${output_file}"; then
    rm -f "${output_file}"
    return 0
  fi

  if grep -qi "requires a newer version of Ollama" "${output_file}"; then
    rm -f "${output_file}"
    install_ollama "Ollama is too old for ${OLLAMA_MODEL}. Updating Ollama..."
    if ! OLLAMA_BIN="$(find_ollama_bin)"; then
      echo "Ollama update finished, but the ollama command was not found." >&2
      exit 1
    fi
    export OLLAMA_BIN
    restart_started_ollama
    pretty_pull_model "${OLLAMA_BIN}" "${OLLAMA_MODEL}"
    return
  fi

  rm -f "${output_file}"
  return 1
}

model_is_installed() {
  local model_name="$1"
  local installed_name
  while read -r installed_name; do
    if [[ "${installed_name}" == "${model_name}" ]]; then
      return 0
    fi
    if [[ "${model_name}" != *:* && "${installed_name}" == "${model_name}:latest" ]]; then
      return 0
    fi
  done < <("${OLLAMA_BIN}" list 2>/dev/null | awk 'NR > 1 {print $1}')

  return 1
}

ensure_ollama_model() {
  model_stage CHECK "${OLLAMA_MODEL} · checking local model files"
  if model_is_installed "${OLLAMA_MODEL}"; then
    model_stage CACHED "${OLLAMA_MODEL} · already installed; download skipped"
    return 0
  fi

  pull_ollama_model
}

apply_model_selection
echo "Gemma4 instance: service_port=${GEMMA4_SERVER_PORT}, ollama=${OLLAMA_BASE_URL}, gpu=$(tr -d '[:space:]' < "${GPU_SELECTION_FILE}" 2>/dev/null || echo auto)"
echo "Instance files: ${INSTANCE_DIR}"
start_ollama_if_needed

if [[ "${AUTO_PULL:-1}" == "1" ]]; then
  ensure_ollama_model
fi

ensure_server_port_available
SERVER_ARGS=()
if [[ -n "${AI_SERVER_LIST_TOKEN_ARG}" ]]; then
  SERVER_ARGS+=(--ai-server-list-token "${AI_SERVER_LIST_TOKEN_ARG}")
fi
# The web server owns the bot so UI controls and automatic startup share one process.
export TELEGRAM_AUTO_START="${TELEGRAM_ENABLED:-1}"
python3 "${APP_DIR}/server.py" ${SERVER_ARGS[@]+"${SERVER_ARGS[@]}"} &
SERVER_PID="$!"
wait "${SERVER_PID}"
