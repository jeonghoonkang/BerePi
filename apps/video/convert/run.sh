#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
    python3 -m venv .venv
fi
if ! .venv/bin/python -c 'import flask, waitress, cheroot, sys; sys.platform == "darwin" and __import__("Foundation")' 2>/dev/null; then
    .venv/bin/python -m pip install -r requirements.txt
fi
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
    echo '시스템 FFmpeg가 없어 가상환경에 static-ffmpeg를 준비합니다.'
    if [[ ! -x .venv/bin/static_ffmpeg_paths ]]; then
        .venv/bin/python -m pip install 'static-ffmpeg>=2.7,<4'
    fi
fi
exec .venv/bin/python app.py "$@"
