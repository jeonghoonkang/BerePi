# BerePi 영상 변환

[Ubuntu 22.04에 Caddy 2 설치 및 외부 브라우저 인증서 등록](#도메인-없이-외부-ip로-ssh-터미널-사용하기)

macOS·Linux에서 Python 3.10 이상으로 실행합니다. 저장소 루트에서 `cd apps/video/convert`로 이동한 뒤 두 실행 방식 중 하나를 선택하세요.

### HTTPS 프록시와 변환 서비스 함께 실행

Caddy 2를 설치한 뒤 `bash run_proxy.sh`를 실행하면 외부 IP와 HTTPS 포트를 묻습니다. 첫 실행의 기본 포트는 7077이며, 다음부터는 마지막으로 시작에 성공한 IP와 포트가 기본값입니다. 외부 포트를 8443으로 바꾸려면 다음 명령을 실행하세요.

```bash
BEREPI_PORT=8443 bash run_proxy.sh
```

`run_proxy.sh`는 위 예시를 먼저 표시하고 입력을 마치면 실제 사용할 포트를 알려 줍니다. 내부에서 `run.sh`를 자동으로 호출하므로 따로 실행할 필요가 없습니다. Ctrl+C를 누르면 두 프로세스가 함께 종료됩니다.

### 변환 서비스만 실행

`run.sh`를 직접 실행하면 먼저 HTTPS 프록시 실행 방법을 안내한 뒤 변환 서비스만 시작합니다.

```bash
./run.sh
```

[http://127.0.0.1:5070](http://127.0.0.1:5070)에서 엽니다. 첫 실행 시 프로젝트의 `.venv`에 Flask를 설치합니다. PATH에 FFmpeg와 ffprobe가 없으면 static-ffmpeg로 실행 파일을 다운로드합니다. 시스템 FFmpeg를 사용할 때는 libx264와 AAC가 포함된 빌드가 필요합니다.

기본 탐색 범위는 홈 폴더입니다. 외장 디스크 등을 사용하려면 입력과 출력을 모두 포함하는 시작 폴더를 지정합니다.

```bash
./run.sh --root "/Volumes/Media" --port 5071
```

## FFmpeg 자동 호환성 검사

서버 시작 시 임시 폴더에서 4프레임 영상과 무음을 만들어 H.264 인코딩, 구간 병합, AAC 저장을 시험합니다. ffprobe로 최종 MP4의 프레임 수와 코덱, 재생 시간을 확인합니다. 원본 미디어를 읽거나 명령 기록에 시험 작업을 남기지 않습니다.

- 프레임 시각을 유지하기 위해 먼저 `-fps_mode passthrough`를 시험하고 실패하면 `-vsync 0`을 시도합니다. 두 방식 모두 실패하면 `-enc_time_base 1:90000`을 빼고 다시 검사합니다.
- AAC 인코더가 실험적 기능으로 분류된 환경에서는 `-strict -2`를 시도합니다. 필요하면 `-movflags +faststart`도 제외합니다.
- 시작 로그와 웹의 **변환 설정**에서 선택된 버전 및 옵션을 확인할 수 있습니다. 실행 중에는 검사 결과를 재사용합니다. FFmpeg를 교체했다면 서버를 재시작하세요.
- 영상 인코딩 옵션이 달라진 경우 이전 옵션으로 저장한 구간은 재사용하지 않습니다. 필수 인코더나 필터가 없어 모든 조합이 실패하면 원인과 함께 시작을 중단합니다.

## 변환과 재시작

1. **찾아보기**로 영상 하나를 선택하거나 폴더 안에서 **이 폴더 선택**을 누릅니다. 폴더는 하위 폴더까지 검색합니다. 경로를 직접 입력할 수도 있습니다. 상대 경로는 시작 폴더 기준입니다.
2. 출력 폴더를 지정합니다. 단일 입력은 새 `.mp4` 파일 경로도 입력할 수 있습니다. 비워 두면 파일 옆 또는 선택한 폴더 안의 `mp4/`에 저장합니다. 일괄 변환은 하위 폴더 구조를 유지합니다. 출력 이름이 겹치면 먼저 생성된 파일을 유지하고 나머지는 건너뜁니다.
3. **변환 시작**을 누릅니다. 브라우저를 닫아도 서버에서 변환이 계속됩니다. 전체 진행률은 파일별 동일 가중치이며 파일마다 영상 처리 90%, 음성 처리와 최종 저장 10%로 계산합니다. 종료 예상 시각은 처리 속도에 따라 달라집니다. 파일 길이가 제각각인 폴더에서는 오차가 클 수 있습니다.
4. 웹에서 **일시 중지**를 누르거나 터미널에서 Ctrl+C로 서버를 중단합니다. 서버를 종료했다면 같은 명령으로 다시 실행하고 **이어서 변환**을 누릅니다. 이전 작업은 히스토리에서 **불러오기** 후 시작합니다.

출력 폴더의 숨김 폴더 `.convert-…`에 완료된 30초 영상 구간을 저장합니다. 같은 원본 경로·크기·수정 시각·inode와 변환 설정일 때 재사용합니다. 진행 중이던 구간과 최종 음성 처리 단계는 다시 실행합니다. 완성 후 구간 파일을 제거합니다. 변환 중에는 구간과 최종 파일을 함께 저장할 여유 공간 및 하드 링크를 지원하는 파일시스템이 필요합니다. 작업을 포기한 경우 서버를 종료하고 해당 임시 폴더를 정리할 수 있습니다.

최근 입력 경로 10개와 최근 작업 10개는 `~/.berepi-video/state.json`에 저장합니다. 각 작업에는 입력·출력, 상태, 마지막 FFmpeg 명령과 최근 오류가 포함됩니다. 실제 명령에는 임시 경로가 포함되므로 재실행은 화면의 **불러오기**를 사용하세요.

## 지원 범위

- MKV, AVI, FLV, WMV, MOV, MTS, M2TS, RVMB, RMVB, SKM, WebM, MPG, MPEG, TS, 3GP, M4V를 대소문자 구분 없이 검색합니다. 재생 시간 확인과 구간 탐색이 가능한 영상이 필요합니다.
- `setup/howto/media/video_convert.sh`의 기본값을 따라 H.264, CRF 18, fast, 2 스레드, AAC 192 kbps를 사용합니다. 첫 영상과 첫 음성 트랙만 저장하며 무음 영상도 지원합니다. 자막과 추가 트랙은 제외합니다.
- 기본 실행은 로컬 전용이며 한 번에 작업 하나를 처리합니다. 외부 연결은 아래 옵션으로 활성화합니다.

## 테스트

```bash
.venv/bin/python -m unittest -v
```

실제 구간 변환 테스트에는 PATH에 ffmpeg와 ffprobe가 필요합니다. 실행 스크립트로 설치한 static-ffmpeg를 쓰는 경우 아래 명령을 사용합니다.

```bash
.venv/bin/python -c 'import static_ffmpeg, unittest; static_ffmpeg.add_paths(); unittest.main(module=None, argv=["unittest", "-v"])'
```

## MP4 파일 관리

**입력 위치**, **출력 위치**, **폴더 선택**으로 현재 폴더의 MP4 목록과 크기 합계를 확인합니다. 하위 폴더와 심볼릭 링크는 포함하지 않습니다. 파일을 체크하면 선택한 용량 합계를 표시합니다. 이동 확인 후 OS 휴지통으로 보냅니다. 실제 디스크 공간은 OS 휴지통을 비워야 확보됩니다.

**휴지통 · 복원 기록**에서 원래 위치로 복원합니다. 이 앱으로 해당 폴더에서 이동한 파일만 표시합니다. 원래 이름을 다른 파일이 사용 중이면 덮어쓰지 않습니다. 기록은 `~/.berepi-video/trash.json`에 남으며 OS에서 직접 복원하거나 휴지통을 비운 파일도 기록이 남을 수 있습니다. 휴지통을 비운 후에는 복원할 수 없습니다.

변환 작업 중에는 이동과 복원을 중지합니다. macOS는 Foundation을 사용하며 터미널의 휴지통 접근 권한이 필요할 수 있습니다. Linux는 데스크톱 세션과 `gio trash --list`, `--restore` 지원이 필요합니다. 휴지통을 지원하지 않는 환경에서는 영구 삭제로 대체하지 않습니다.

## 변환 결과 비교와 원본 복원

**변환 결과 비교**에서 원본과 MP4의 변환 당시 용량을 확인합니다. 압축률은 `(원본 크기 − MP4 크기) ÷ 원본 크기 × 100`으로 계산하며 커진 경우 증가율을 표시합니다. 새로 완료된 변환 기록은 `~/.berepi-video/results.sqlite3`에 저장하며 명령 기록 10건 제한과 별개입니다.

원본을 선택하고 **선택한 원본 휴지통으로 이동**을 누르면 MP4는 남습니다. **원본 휴지통 → 원본 복원**으로 되돌릴 수 있습니다. 이동 전 양쪽 파일의 경로와 크기, 수정 시각 및 inode를 다시 확인합니다. 기존 출력 때문에 건너뛴 파일이나 이전 버전에서 변환해 완료 기록이 없는 파일은 새로 등록되지 않습니다. 원본을 이동하기 전에 영상과 음성을 확인하세요.

## 다른 기기에서 접속

```bash
./run.sh --host 0.0.0.0 --root "/Volumes/Media"
```

서버의 모든 IPv4 인터페이스에서 연결을 받습니다. 다른 기기에서는 `http://서버의-IP:5070/`을 사용합니다. 계정은 `berepi`이며 서버에서 `cat ~/.berepi-video/network-password`로 최초 실행 때 생성된 비밀번호를 확인합니다. 로그인한 사용자는 지정한 폴더의 파일 변환과 휴지통 이동·복원을 할 수 있습니다. 서버 자체의 localhost와 127.0.0.1 접속에는 로그인이 필요 없습니다.

기본 연결은 HTTP이며 로그인 정보와 파일 경로가 암호화되지 않습니다. 신뢰할 수 있는 내부망이나 VPN에서 사용하고 인터넷에 포트를 직접 공개하지 마세요. 외부 접속을 끄려면 서버를 중단하고 `./run.sh`로 재시작합니다.

## 허용할 디렉터리 심볼릭 링크 설정

기본 설정은 `symlinks.example.json`에 있는 기존 WebDAV 링크입니다. 다른 링크를 추가하려면 `apps/video/convert`에서 다음 명령으로 개인 설정을 만듭니다. `symlinks.json`은 Git에서 제외됩니다.

```bash
cp -n symlinks.example.json symlinks.json
nano symlinks.json
```

예를 들어 `/home/tinyos/movies`가 `/mnt/media/movies`를 가리키는 경우 다음과 같이 두 항목을 함께 작성합니다.

```json
{
  "symlinks": [
    {"link": "/home/tinyos/webdav", "target": "/var/www/html/webdav"},
    {"link": "/home/tinyos/movies", "target": "/mnt/media/movies"}
  ]
}
```

- `link`는 시작 폴더 아래 실제로 존재하는 디렉터리 링크의 절대 경로입니다. 하위 폴더의 링크도 등록할 수 있습니다.
- `target`은 실제 대상 디렉터리의 절대 경로입니다. Linux에서 `readlink -f /home/tinyos/movies`로 확인할 수 있습니다. 설정 파일은 링크를 생성하지 않습니다.
- 개인 설정은 기본 목록을 대체합니다. WebDAV도 사용할 경우 위와 같이 해당 항목을 유지하세요. `{"symlinks":[]}`로 모든 추가 링크를 끌 수 있습니다.
- 허용한 대상 폴더 전체가 탐색·변환·휴지통 작업 범위에 포함됩니다. 서버 계정에는 상위 폴더 탐색, 입력 읽기, 출력 쓰기 권한이 필요합니다.

설정을 변경한 뒤 서버를 중지하고 다시 시작합니다.

```bash
bash run.sh --root /home/tinyos --port 7077 --host 0.0.0.0
```

다른 설정 파일을 사용하려면 위 명령에 `--config /home/tinyos/video-links.json`을 추가합니다. 시작 로그에서 허용된 링크를 확인하세요. 링크가 없거나 실제 대상이 다르면 해당 항목을 제외합니다. JSON 형식이 잘못되거나 직접 지정한 설정 파일이 없으면 시작하지 않습니다.

**찾아보기**에서 링크를 선택하거나 입력 경로를 직접 지정하세요. 링크를 열면 실제 경로가 표시되고 **상위 폴더**는 링크가 있는 폴더로 돌아갑니다. 상위 폴더 일괄 변환은 링크를 따라가지 않으므로 변환할 링크를 직접 선택하세요.

## SSH 터미널과 실행 시간

상단 **SSH 터미널**에서 IPv4 또는 IPv6 주소, 포트(기본 22), SSH 사용자명을 입력하고 **SSH 연결**을 누릅니다. 변환 서버에 설치된 OpenSSH 클라이언트가 대상에 연결합니다. 서버 자신의 SSH 서비스에 접속하려면 `127.0.0.1`을 사용합니다. 웹 서버 로그인과 대상 SSH 계정은 별개입니다.

첫 접속 시 호스트 키 지문을 확인한 후 터미널에 `yes`를 입력합니다. 확인한 키는 서버의 `~/.berepi-video/ssh_known_hosts`에 기록합니다. 비밀번호나 키보드 대화식 인증을 사용하며 서버의 개인 키와 SSH 에이전트는 사용하지 않습니다. 공개 키만 허용하는 대상에는 이 터미널로 로그인할 수 없습니다. 터미널 입력과 출력은 앱의 명령 히스토리에 기록하지 않습니다.

- 로컬에서는 `http://127.0.0.1:7077`로 접속할 수 있습니다. 다른 컴퓨터에서 HTTP로 직접 접속하면 터미널이 비활성화됩니다.
- 기존 HTTP 서버를 사용할 때는 접속하는 컴퓨터에서 아래 터널을 열고 브라우저로 `http://127.0.0.1:17077`을 방문합니다. `server.example`은 변환 서버의 실제 주소로 바꿉니다.

```bash
ssh -N -L 127.0.0.1:17077:127.0.0.1:7077 tinyos@server.example
```

- 외부에서 HTTPS로 직접 접속할 때는 서버 주소에 유효한 인증서 체인과 개인 키를 서버에 준비하고 다음과 같이 실행합니다.

```bash
bash run.sh --host 0.0.0.0 --port 7077 --cert /path/to/fullchain.pem --key /path/to/privkey.pem
```

SSH 연결은 변환 서버에서 시작되므로 해당 서버에서 접근 가능한 네트워크에 연결할 수 있습니다. 신뢰하는 사용자에게만 앱 접근을 허용하세요. 대상 SSH 계정의 권한은 영상 변환기의 시작 폴더 설정과 별개입니다.

**MP4 변환**과 **SSH 터미널**은 탭을 전환해도 동작합니다. 각각 시작 시각과 경과 시간(시:분:초)을 표시합니다. 변환은 실행 또는 재시작마다 시간을 측정하고 완료·중단된 작업은 명령 히스토리에 경과 시간을 남깁니다. SSH는 연결 요청부터 로그인 시간을 포함해 측정하고 종료 후 마지막 시간을 화면에 유지합니다. `exit` 또는 **연결 종료**로 종료합니다. 페이지를 닫거나 새로고침하면 SSH 연결도 종료됩니다. 서버는 최대 4개의 세션을 허용하고 브라우저와 90초 이상 통신이 끊기거나 15분간 입력이 없는 세션을 정리합니다.

터미널 화면은 로컬에 포함된 @xterm/xterm 5.5.0과 @xterm/addon-fit 0.10.0으로 표시합니다. 라이선스는 `static/vendor/xterm/`에 있습니다.

## 도메인 없이 외부 IP로 SSH 터미널 사용하기

외부 브라우저는 HTTPS로 Caddy에 접속하고, 변환 앱은 서버 내부에서 SSH 대상에 연결합니다. 브라우저가 SSH 대상과 같은 네트워크에 있을 필요는 없습니다.

```text
외부 브라우저 → https://외부IP:7077 → Caddy → 127.0.0.1:17078 → 변환 앱 → 내부 SSH 대상:22
```

아래의 `203.0.113.10`은 예시입니다. **웹 서버에 접속할 때는 실제 외부 IP를 사용하고, 내부 SSH 대상 주소는 로그인 후 터미널에 입력하세요.**

### 1. Ubuntu 22.04 서버에 Caddy 2 설치

이미 `caddy version`에서 최신 안정판 2.x가 표시되면 2단계로 넘어갑니다. 처음 설치하는 경우 [Caddy 공식 설치 안내](https://caddyserver.com/docs/install#debian-ubuntu-raspbian)에 따라 안정판 APT 저장소를 등록합니다.

```bash
sudo apt update
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https \
  ca-certificates curl gnupg openssl openssh-client python3-venv

curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
  | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
  | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
sudo chmod 0644 /usr/share/keyrings/caddy-stable-archive-keyring.gpg \
  /etc/apt/sources.list.d/caddy-stable.list

sudo apt update
sudo apt install -y caddy
caddy version
```

패키지 설치 시 기본 `caddy.service`가 자동으로 시작됩니다. BerePi는 프로젝트의 [Caddyfile](Caddyfile)로 전용 프로세스를 실행합니다. **다른 웹사이트가 기본 Caddy 서비스를 사용하지 않는 경우에만** 다음 명령으로 기본 서비스를 중지할 수 있습니다. 기존 Apache나 WebDAV는 그대로 두세요.

```bash
sudo systemctl disable --now caddy
```

### 2. Ubuntu 서버에서 HTTPS 프록시 시작

기존 `run.sh` 프로세스를 Ctrl+C로 종료합니다. 영상 파일에 접근할 수 있는 일반 사용자 계정으로 실행하세요. `sudo`로 실행하면 인증서와 설정이 다른 사용자 홈에 생성될 수 있습니다.

```bash
cd ~/BerePi/apps/video/convert
bash run_proxy.sh
```

IP 입력란에는 `https://`와 포트를 뺀 외부 IP만 입력하고, 포트 입력란에는 숫자를 입력합니다. 이전에 `203.0.113.10`과 `8443`으로 실행했다면 아래와 같이 표시됩니다. 각 항목에서 **Enter**를 누르면 대괄호 안의 값을 유지하고, 새 값을 입력하면 해당 항목만 변경합니다.

```text
웹 서버 외부 IP (포트 제외) [203.0.113.10]:
외부 HTTPS 포트 [8443]:
```

- 명령행 IP와 `BEREPI_PORT`는 저장값보다 우선합니다. `BEREPI_PORT`를 지정하면 포트 질문을 건너뜁니다. IP를 인자로 전달하거나 비대화형으로 실행하면 질문 없이 지정한 값과 저장된 기본값을 사용합니다. 저장된 IP가 없는 비대화형 실행에는 IP 인자가 필요합니다.
- HTTPS 응답 확인 후 실행 계정의 `~/.berepi-video/proxy/last-address`에 외부 IP와 포트 한 쌍만 저장합니다. 잘못된 입력이나 시작 실패로 이전 값이 바뀌지 않습니다. 초기화하려면 서버를 중지한 뒤 이 파일만 삭제하세요. 내부 포트 `BEREPI_BACKEND_PORT`는 저장하지 않습니다.

IP를 명령에 직접 지정하는 예시입니다.

```bash
bash run_proxy.sh 203.0.113.10 --root /home/tinyos
```

- 실행 창은 열어 두세요. Ctrl+C를 누르면 프록시와 앱이 함께 종료됩니다.
- 기본 포트로 공유기를 사용한다면 외부 TCP 7077을 Ubuntu 서버의 내부 IP와 TCP 7077로 전달합니다. 가능하면 방화벽이나 VPN으로 접속 기기를 제한하세요. 내부 앱 포트 17078과 SSH 포트 22는 이 기능을 위해 외부에 개방할 필요가 없습니다.
- 외부 HTTPS 포트만 바꾸려면 아래 예시를 사용합니다. 공유기의 포트 전달 규칙도 TCP 8443으로 맞추고 브라우저에서 `https://외부IP:8443/#ssh`를 엽니다.

```bash
BEREPI_PORT=8443 bash run_proxy.sh
```

내부 앱 포트도 바꿔야 한다면 `BEREPI_PORT=8443 BEREPI_BACKEND_PORT=17079 bash run_proxy.sh`처럼 지정합니다.

서버의 다른 터미널에서 수신 상태를 확인합니다. 기본 설정에서는 Caddy가 7077에서, 앱이 `127.0.0.1:17078`에서 수신합니다.

```bash
sudo ss -lntp | grep -E ':(7077|17078)\b'
```

### 3. 공개 인증서 복사 및 SHA-256 지문 확인

Caddy는 자체 인증기관(CA)을 만듭니다. [Caddy의 내부 인증서 안내](https://caddyserver.com/docs/automatic-https#local-https)에 따라 외부 브라우저가 실행되는 기기마다 최초 한 번 이 CA를 신뢰하도록 등록합니다.

**Ubuntu 서버에서** 프록시를 실행한 사용자로 아래 명령을 실행합니다. Windows와 macOS에서 같은 파일을 사용할 수 있도록 공개 인증서를 DER 형식으로 내보냅니다.

```bash
CA="$HOME/.berepi-video/proxy/data/caddy/pki/authorities/local/root.crt"
openssl x509 -in "$CA" -noout -fingerprint -sha256
openssl x509 -in "$CA" -outform DER -out "$HOME/BerePi-Caddy-Root.cer"
sha256sum "$HOME/BerePi-Caddy-Root.cer"
```

**외부 기기에는 `BerePi-Caddy-Root.cer`만 전달하세요.** 기존에 신뢰하는 SFTP·HTTPS WebDAV 또는 USB를 사용합니다. 개인 키인 `root.key`, `intermediate.key`와 CA 디렉터리 전체를 복사하지 마세요.

기존 SSH 접속 경로가 있다면 외부 컴퓨터의 다운로드 폴더에서 다음 명령으로 가져올 수도 있습니다. `tinyos@server.example`은 실제 서버 계정과 주소로 바꾸세요.

```bash
scp tinyos@server.example:BerePi-Caddy-Root.cer .
```

외부 기기에서 아래 명령으로 파일 해시를 확인하고, **서버 터미널의 `sha256sum` 값과 64자리 전체가 일치할 때만** 등록합니다. 대소문자는 무관합니다. 루트 CA를 등록하면 해당 CA가 서명한 다른 사이트 인증서도 신뢰할 수 있으므로 서버의 개인 키를 보호하세요.

**macOS 터미널**

```bash
shasum -a 256 ~/Downloads/BerePi-Caddy-Root.cer
```

**Windows PowerShell**

```powershell
Get-FileHash -Algorithm SHA256 -Path "$HOME\Downloads\BerePi-Caddy-Root.cer"
```

### 4. 외부 기기에 인증서 등록

사용 중인 운영체제에 해당하는 절차만 진행합니다. 등록 후 브라우저를 완전히 종료했다가 다시 실행하세요.

#### macOS에서 Safari 또는 Chrome 사용

1. Spotlight에서 **키체인 접근**을 열고 **로그인** 키체인을 선택합니다.
2. **파일 → 항목 가져오기**에서 `BerePi-Caddy-Root.cer`를 선택합니다.
3. 가져온 Caddy 루트 인증서를 더블클릭하고 **신뢰**를 펼칩니다.
4. **SSL(Secure Sockets Layer)** 항목을 **항상 신뢰**로 설정합니다. 창을 닫고 Mac 사용자 인증을 완료합니다.

[Apple 키체인 신뢰 설정 안내](https://support.apple.com/ko-kr/guide/keychain-access/kyca11871/mac)

#### Windows에서 Edge 또는 Chrome 사용

1. `BerePi-Caddy-Root.cer`를 더블클릭한 뒤 **인증서 설치 → 현재 사용자**를 선택합니다.
2. **모든 인증서를 다음 저장소에 저장 → 찾아보기 → 신뢰할 수 있는 루트 인증 기관**을 선택합니다.
3. **다음 → 마침**을 누르고 확인한 인증서인지 대조한 뒤 승인합니다.

대신 [Microsoft의 Import-Certificate](https://learn.microsoft.com/en-us/powershell/module/pki/import-certificate) 명령으로 현재 사용자 저장소에 등록할 수 있습니다.

```powershell
Import-Certificate -FilePath "$HOME\Downloads\BerePi-Caddy-Root.cer" -CertStoreLocation "Cert:\CurrentUser\Root"
```

#### Firefox 사용

Windows와 macOS에서는 먼저 운영체제에 등록한 인증서로 접속해 봅니다. Firefox가 신뢰하지 않으면 **설정 → 개인 정보 및 보안 → 인증서 → 인증서 보기 → 인증 기관 → 가져오기**에서 확인한 파일을 선택하고 웹사이트 식별을 위한 신뢰를 허용합니다. [Mozilla 인증기관 설정 안내](https://support.mozilla.org/en-US/kb/setting-certificate-authorities-firefox)

### 5. HTTPS 로그인과 SSH 접속 확인

1. 브라우저에서 실행 로그의 `https://외부IP:7077/#ssh`를 엽니다. **인증서 경고가 남아 있으면 로그인하지 마세요.**
2. 웹 계정은 `berepi`입니다. Ubuntu 서버에서 아래 명령으로 프록시 전용 비밀번호를 확인합니다. 기존 HTTP 접속용 비밀번호와 별개입니다.
3. **SSH 터미널**에 내부 SSH 대상의 IP(예: `192.168.0.19`), 포트(기본 `22`), 사용자명(예: `tinyos`)을 입력하고 **SSH 연결**을 누릅니다. 처음 접속할 때는 대상 서버의 SSH 호스트 키 지문도 별도로 대조한 뒤 SSH 계정으로 로그인합니다.

```bash
cat ~/.berepi-video/proxy/network-password
```

| 증상 | 확인할 사항 |
|---|---|
| 인증기관을 신뢰할 수 없음 | 현재 프록시가 사용하는 CA의 지문과 외부 기기에 등록한 인증서가 일치하는지 확인합니다. |
| 인증서 주소 불일치 | 브라우저의 외부 IP와 프록시 시작 시 지정한 IP를 비교합니다. IP가 변경됐다면 새 IP로 다시 실행합니다. |
| HTTPS 연결 실패 | 기존 HTTP 앱이 종료됐는지, Caddy가 7077을 수신하는지, 포트 전달과 방화벽 설정이 맞는지 확인합니다. |
| HTTP 403 또는 502 | 시작 로그의 HTTPS 주소로 접속했는지, 내부 앱이 지정된 루프백 포트에서 실행 중인지 확인합니다. |
| 웹 로그인 후 SSH 시간 초과 | Ubuntu 웹 서버에서 내부 SSH 대상까지의 연결과 SSH 서비스 상태를 확인합니다. |

Caddy 데이터 디렉터리를 유지하면 서버를 재시작하거나 사이트 인증서가 갱신돼도 동일한 CA를 재사용합니다. CA가 교체되면 기존 신뢰 항목을 제거하고 새 지문부터 다시 확인하세요.
