#!/usr/bin/env bash
# Run the HTTPS gateway on the same host as the converter.
set -euo pipefail
echo 'HTTPS 프록시 실행 예시 (외부 포트 8443)'
echo 'BEREPI_PORT=8443 bash run_proxy.sh'
echo "이번 실행의 HTTPS 포트는 ${BEREPI_PORT:-7077}입니다."
cd "$(dirname "$0")"
umask 077
if [[ $# -lt 1 && -t 0 ]]; then
    read -r -p '브라우저에서 사용하는 웹 서버 IP (포트 제외): ' address
    set -- "$address"
fi
if [[ $# -lt 1 ]]; then
    echo "사용법: bash run_proxy.sh 외부IP [--root 디렉터리] [--config 설정파일]" >&2
    exit 2
fi
command -v caddy >/dev/null || { echo "Caddy 2를 먼저 설치하세요." >&2; exit 1; }
export BEREPI_BACKEND_PORT="${BEREPI_BACKEND_PORT:-17078}"
export BEREPI_ORIGIN
BEREPI_ORIGIN=$(python3 - "$1" "${BEREPI_PORT:-7077}" "$BEREPI_BACKEND_PORT" <<'PY'
from ipaddress import ip_address
import sys
host = ip_address(sys.argv[1])
port, backend = map(int, sys.argv[2:])
if host.is_unspecified or '%' in str(host) or not (0 < port <= 65535 and 0 < backend <= 65535) or port == backend:
    sys.exit('외부 IP 및 포트 설정을 확인하세요.')
name = f'[{host}]' if host.version == 6 else str(host)
print(f'https://{name}' + (f':{port}' if port != 443 else ''))
PY
)
export BEREPI_IP="$1"
shift
for option in "$@"; do
    case "$option" in
        --host*|--port*|--proxy*|--cert*|--key*) echo "호스트와 포트는 프록시가 지정합니다." >&2; exit 2;;
    esac
done
base="$HOME/.berepi-video/proxy"
export XDG_DATA_HOME="$base/data" XDG_CONFIG_HOME="$base/config"
mkdir -p "$base"
ca="$XDG_DATA_HOME/caddy/pki/authorities/local/root.crt"
caddy adapt --config Caddyfile >/dev/null
if curl --noproxy '*' -s -o /dev/null --max-time 2 "http://127.0.0.1:$BEREPI_BACKEND_PORT/"; then
    echo "내부 포트 $BEREPI_BACKEND_PORT 사용 중" >&2
    exit 1
fi
backend=''
gateway=''
cleanup() {
    if [[ -n "$gateway" ]]; then kill -TERM "$gateway" 2>/dev/null || true; fi
    if [[ -n "$backend" ]]; then kill -INT "$backend" 2>/dev/null || true; fi
    wait || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM
# Reset SIGINT in the background app so shutdown still pauses active conversions.
python3 -c 'import os,signal,sys; signal.signal(signal.SIGINT,signal.SIG_DFL); os.execvp("bash", ["bash","run.sh",*sys.argv[1:]])' \
    "$@" --host 127.0.0.1 --port "$BEREPI_BACKEND_PORT" --proxy-origin "$BEREPI_ORIGIN" &
backend=$!
for ((n=0;n<120;n++)); do
    kill -0 "$backend" 2>/dev/null || exit 1
    if [[ $(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 1 "http://127.0.0.1:$BEREPI_BACKEND_PORT/") == 403 ]]; then
        break
    fi
    sleep 1
done
if (( n >= 120 )); then echo "변환 서버 시작 시간 초과" >&2; exit 1; fi
caddy run --config Caddyfile &
gateway=$!
for ((n=0;n<30;n++)); do
    kill -0 "$gateway" 2>/dev/null || exit 1
    if [[ -s "$ca" ]]; then break; fi
    sleep 1
done
echo "외부 접속: $BEREPI_ORIGIN/#ssh"
echo "접속 기기에 전달할 공개 인증서: $ca"
openssl x509 -in "$ca" -noout -fingerprint -sha256
while kill -0 "$backend" 2>/dev/null && kill -0 "$gateway" 2>/dev/null; do sleep 1; done
exit 1
