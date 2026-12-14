# Sourced by the launchers with SCRIPT_DIR set.
record_command() {
  python3 "${SCRIPT_DIR}/command_history.py" --record "$@"
}

if [[ $# == 1 && $1 == --history ]]; then
  exec python3 "${SCRIPT_DIR}/command_history.py" --history
fi
if [[ -z "${QWEN_HISTORY_LAUNCHER:-}" ]]; then
  record_command "$0" "$@"
  export QWEN_HISTORY_LAUNCHER=1
fi
