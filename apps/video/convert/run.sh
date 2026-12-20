#!/usr/bin/env bash
set -euo pipefail
if [[ -z "${BEREPI_ORIGIN:-}" ]]; then
    echo 'HTTPS 프록시와 변환 서비스를 함께 실행하려면 run.sh 대신 아래 명령을 사용하세요.'
    echo '  bash run_proxy.sh  # 기본 포트 7077'
    echo '  BEREPI_PORT=8443 bash run_proxy.sh'
    echo '지금은 변환 서비스만 시작합니다.'
fi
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
