"""Local launcher history shared by Qwen and FLUX on Linux and macOS."""
import argparse
from collections import deque
import fcntl
import os
from pathlib import Path
import shlex
import sys
import tempfile

HISTORY = Path(__file__).resolve().with_name("history.cmd.txt")
LIMIT = 500


def quote_argument(value):
    # Keep multiline Docker entrypoints on one physical line, replayable in Bash.
    if any(c in value for c in "\r\n"):
        escaped = value.replace("\\", "\\\\").replace("'", "\\'").replace("\r", "\\r").replace("\n", "\\n")
        return "$'" + escaped + "'"
    return shlex.quote(value)


def record(arguments):
    command = " ".join(quote_argument(value) for value in arguments) + "\n"
    lock = HISTORY.with_suffix(".lock")
    with open(lock, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            with HISTORY.open(encoding="utf-8") as source:
                entries = deque(source, maxlen=LIMIT)
        except FileNotFoundError:
            entries = deque(maxlen=LIMIT)
        entries.append(command)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=HISTORY.parent, delete=False) as dest:
            try:
                dest.writelines(entries)
                dest.flush()
                os.fsync(dest.fileno())
                os.replace(dest.name, HISTORY)
            finally:
                Path(dest.name).unlink(missing_ok=True)


def show_history():
    try:
        sys.stdout.write(HISTORY.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print("저장된 실행 기록이 없습니다.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--record"] and len(sys.argv) > 2:
        record(sys.argv[2:])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--history", action="store_true", required=True)
        parser.parse_args()
        show_history()
