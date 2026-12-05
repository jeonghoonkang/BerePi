# Source this file from interactive Bash; it does not change traps or history settings.
_PHOTO_BROWSER_CLI_HISTORY_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd) || return

photo_browser_cli() {
    local photo_cli_dir photo_history_entry photo_shell_command=''
    photo_cli_dir=$_PHOTO_BROWSER_CLI_HISTORY_DIR
    # Ignore filters can omit the current line. Never substitute an older line.
    if [[ $- == *i* && -o history && -z ${HISTCONTROL-} && -z ${HISTIGNORE-} ]]; then
        photo_history_entry=$(HISTTIMEFORMAT= builtin history 1)
        if [[ $photo_history_entry =~ ^[[:space:]]*[0-9]+[[:space:]]+(.*)$ ]]; then
            photo_shell_command=${BASH_REMATCH[1]}
        fi
    fi
    PHOTO_BROWSER_SHELL_COMMAND="$photo_shell_command" \
    PHOTO_BROWSER_SHELL_COMMAND_SOURCE=bash_history \
        command "${PHOTO_BROWSER_PYTHON:-python3}" "$photo_cli_dir/cli.py" "$@"
}
