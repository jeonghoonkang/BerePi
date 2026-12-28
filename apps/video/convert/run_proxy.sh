#!/usr/bin/env bash
# Run the HTTPS gateway on the same host as the converter.
set -euo pipefail
echo 'HTTPS 프록시 실행 예시 (외부 포트 8443)'
echo 'BEREPI_PORT=8443 bash run_proxy.sh'
cd "$(dirname "$0")"
umask 077
base="$HOME/.berepi-video/proxy"
settings="$base/last-address"
saved_ip=''
saved_port=7077
if [[ -f "$settings" ]]; then
    if read -r ip port extra < "$settings" && [[ -z "$extra" && "$ip" =~ ^[0-9a-fA-F:.]+$ && "$port" =~ ^[0-9]{1,5}$ ]]; then
        saved_ip="$ip"
        saved_port="$port"
    else
        echo '이전 접속 설정을 읽을 수 없어 기본값을 사용합니다.' >&2
    fi
fi

address="$saved_ip"
port="${BEREPI_PORT:-$saved_port}"
if [[ $# -gt 0 && "$1" != --* ]]; then
    address="$1"
    shift
elif [[ -t 0 ]]; then
    read -r -p "웹 서버 외부 IP (포트 제외)${saved_ip:+ [$saved_ip]}: " input
    address="${input:-$saved_ip}"
    if [[ -z "${BEREPI_PORT:-}" ]]; then
        read -r -p "외부 HTTPS 포트 [$saved_port]: " input
        port="${input:-$saved_port}"
    fi
fi
if [[ -z "$address" ]]; then
    echo "사용법: bash run_proxy.sh 외부IP [--root 디렉터리] [--config 설정파일]" >&2
    exit 2
fi
command -v caddy >/dev/null || { echo "Caddy 2를 먼저 설치하세요." >&2; exit 1; }
export BEREPI_BACKEND_PORT="${BEREPI_BACKEND_PORT:-17078}"
endpoint=$(python3 - "$address" "$port" "$BEREPI_BACKEND_PORT" <<'PY'
from ipaddress import ip_address
import sys
try:
    host = ip_address(sys.argv[1])
    port, backend = map(int, sys.argv[2:])
except ValueError:
    sys.exit('외부 IP와 포트 번호를 확인하세요.')
if host.is_unspecified or '%' in str(host) or not (0 < port <= 65535 and 0 < backend <= 65535) or port == backend:
    sys.exit('외부 IP 및 포트 설정을 확인하세요.')
name = f'[{host}]' if host.version == 6 else str(host)
print(host, port, f'https://{name}' + (f':{port}' if port != 443 else ''))
PY
)
read -r BEREPI_IP BEREPI_PORT BEREPI_ORIGIN <<< "$endpoint"
export BEREPI_IP BEREPI_PORT BEREPI_ORIGIN
echo "이번 실행의 HTTPS 포트는 ${BEREPI_PORT}입니다."
for option in "$@"; do
    case "$option" in
        --host*|--port*|--proxy*|--cert*|--key*) echo "호스트와 포트는 프록시가 지정합니다." >&2; exit 2;;
    esac
done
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
    # Verify the local gateway even when the public address is behind NAT.
    if [[ -s "$ca" ]] && [[ $(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' \
        --max-time 2 --cacert "$ca" --connect-to "::127.0.0.1:$BEREPI_PORT" \
        "$BEREPI_ORIGIN/") == 401 ]]; then
        break
    fi
    sleep 1
done
if (( n >= 30 )); then echo "HTTPS 프록시 시작 확인 실패" >&2; exit 1; fi
# Keep the last working pair intact if validation or startup fails.
tmp=$(mktemp "$settings.XXXXXX")
printf '%s %s\n' "$BEREPI_IP" "$BEREPI_PORT" > "$tmp"
mv -f "$tmp" "$settings"
echo "외부 접속: $BEREPI_ORIGIN/#ssh"
echo "접속 기기에 전달할 공개 인증서: $ca"
openssl x509 -in "$ca" -noout -fingerprint -sha256
while kill -0 "$backend" 2>/dev/null && kill -0 "$gateway" 2>/dev/null; do sleep 1; done
exit 1
