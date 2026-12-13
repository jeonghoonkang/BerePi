#!/usr/bin/env bash
# Source this file; do not change the caller's shell flags or model selection.
MODEL_PROGRESS_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

model_stage() {
  local label="$1"
  shift
  if [[ -t 2 && -z "${NO_COLOR+x}" && "${TERM:-}" != dumb ]]; then
    printf '\033[36m[%10s]\033[0m %s\n' "$label" "$*" >&2
  else
    printf '[%10s] %s\n' "$label" "$*" >&2
  fi
}

pretty_pull_model() {
  local ollama_bin="$1" model="$2" result
  if command -v python3 >/dev/null 2>&1 && [[ -f "${MODEL_PROGRESS_DIR}/model_progress.py" ]]; then
    python3 -u "${MODEL_PROGRESS_DIR}/model_progress.py" ollama --model "$model"
    return $?
  fi
  # Minimal Ollama containers have no Python. Preserve Ollama's native byte
  # progress instead of installing a second runtime into the serving image.
  model_stage MODEL "$model"
  model_stage DOWNLOAD "Fetching model (Ollama native progress below)"
  if "$ollama_bin" pull "$model"; then
    model_stage READY "$model · download and verification complete"
  else
    result=$?
    model_stage ERROR "$model · download failed (exit $result)"
    return "$result"
  fi
}

pretty_ensure_model() {
  local ollama_bin="$1" model="$2"
  model_stage CHECK "$model · checking local model files"
  if "$ollama_bin" show "$model" >/dev/null 2>&1; then
    model_stage CACHED "$model · already installed; download skipped"
  else
    pretty_pull_model "$ollama_bin" "$model"
  fi
}
