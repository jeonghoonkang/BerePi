#!/usr/bin/env bash
#Author : Jeonghooon Kang (https://github.com/jeonghoonkang)

SCRIPT_VERSION="1.2.0"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../../server/service_address.sh"
echo "[INFO] $(basename "$0") version ${SCRIPT_VERSION}"

# 1. 스크립트의 현재 위치를 기준으로 hf_key.txt 경로 지정
KEY_FILE="$(dirname "$0")/hf_key.txt"


# # 2. 키 파일 존재 여부 검증 및 로드
if [ -f "$KEY_FILE" ]; then
   # 파일에서 토큰을 읽어오고 앞뒤 공백 제거(tr -d)
    export HF_TOKEN=$(cat "$KEY_FILE" | tr -d '\r\n ')
    echo "[INFO] hf_key.txt에서 Hugging Face 토큰을 성공적으로 로드했습니다."
else
    echo "[ERROR] hf_key.txt 파일을 찾을 수 없습니다. (경로: $KEY_FILE)"
    exit 1
fi

set -euo pipefail

usage() {
  cat <<EOF
Usage: $(basename "$0") [port]

Starts vLLM OpenAI-compatible Gemma 4 server.

Examples:
  $(basename "$0")
  $(basename "$0") 26001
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
if [[ ! "${PORT}" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
  echo "Invalid port: ${PORT}" >&2
  usage >&2
  exit 2
fi

# Resolve the snapshot before vLLM starts. Native HF progress is kept attached
# to the terminal; the serving container reuses the same host cache afterwards.
sudo docker run --rm -it --network host \
  -e HF_TOKEN="${HF_TOKEN}" \
  -e HF_HUB_DISABLE_PROGRESS_BARS=0 \
  -e PYTHONUNBUFFERED=1 \
  -v ~/.cache/huggingface:/root/.cache/huggingface \
  -v "${SCRIPT_DIR}/../../server/model_progress.py:/opt/berepi/model_progress.py:ro" \
  --entrypoint python3 \
  "${IMAGE:-vllm/vllm-openai:latest}" \
  -u /opt/berepi/model_progress.py huggingface --model google/gemma-4-31b-it

# Print access addresses after vLLM reports startup completion, while retaining
# foreground operation and Docker exit status through pipefail.
SERVICE_ADDRESS="$(print_service_address "$PORT" 0.0.0.0 "$(detect_local_ips)")"
sudo docker run --rm -it \
  --privileged \
  --gpus all \
  --network host \
  --ipc=host \
  -e HF_TOKEN="${HF_TOKEN}" \
  -e PYTHONPATH=/opt/berepi-ocr \
  -v "${SCRIPT_DIR}/sequential_prompt.py:/opt/berepi-ocr/sequential_prompt.py:ro" \
  -v ~/.cache/huggingface:/root/.cache/huggingface \
  "${IMAGE:-vllm/vllm-openai:latest}" \
  google/gemma-4-31b-it \
    --host 0.0.0.0 \
    --port "${PORT}" \
    --trust-remote-code \
    --middleware sequential_prompt.OCRPromptMiddleware \
    --gpu-memory-utilization 0.85 \
    --max-model-len 8192 \
    --max-num-seqs 16 \
    --dtype bfloat16 2>&1 | SERVICE_ADDRESS="$SERVICE_ADDRESS" awk '
      { print; fflush() }
      /Application startup complete/ && !reported {
        print ENVIRON["SERVICE_ADDRESS"]
        fflush()
        reported = 1
      }
    '
  
# vllm/vllm-openai:gemma4-cu130 \
# vllm/vllm-openai:latest \
# google/gemma-4-26b-a4b-it \

# MSI spark
#sudo  docker run --rm -it   --gpus all   -p 2****:2****   -v ~/.cache/huggingface:/root/.cache/huggingface   vllm/vllm-openai:gemma4-cu130   google/gemma-4-31b-it   --host 0.0.0.0   --port 2*****   --trust-remote-code --max-num-seqs 16 --kv-cache-dtype fp8
