
### MAC OSX very fast running speed (as of 2027.1.1)

(macOS) 터널
ssh -D 1080 -N -o ExitOnForwardFailure=yes tinyos@net.addr.org -p PORT

(macOS) 크롬브라우저 실행 

<code>
open -na "Google Chrome" --args \
  --proxy-server="socks5://127.0.0.1:1080" \
  --host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE 127.0.0.1" \
  --user-data-dir="/tmp/chrome-socks-1080"
</code>

<code>
네, 가능합니다. **기존 SSH 22200 연결 하나로 22204 포트도 함께 전달할 수 있습니다.** 공유기에 22204 포트를 추가로 개방할 필요도 없습니다.

### 1. 현재 사용 중인 명령어

```bash
ssh -D 1080 -N -o ExitOnForwardFailure=yes tinyos@keties.iptime.org -p 22200
```

현재는 SOCKS 프록시만 설정되어 있습니다.

### 2. 권장 명령어

기존 SSH를 `Ctrl+C`로 종료하고 아래 명령어로 실행하세요.

```bash
ssh -p 22200 \
    -D 1080 \
    -L 127.0.0.1:22204:10.0.0.93:22204 \
    -N \
    -o ExitOnForwardFailure=yes \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    tinyos@keties.iptime.org
```

기존 SOCKS 프록시도 그대로 유지됩니다.

### 3. 연결 구조

```text
Mac
 ├── 1080  → SOCKS 프록시
 └── 22204 → LLM Routing
       │
       ▼
 SSH keties.iptime.org:22200
       │
       ▼
 Ubuntu 10.0.0.93:22204
```

### 4. 웹페이지 접속

SSH 연결을 유지한 상태에서 Mac 브라우저로 접속하세요.

**[http://127.0.0.1:22204](http://127.0.0.1:22204)**

다른 터미널에서 확인할 수도 있습니다.

```bash
curl http://127.0.0.1:22204/health
```

### 5. 여러 포트도 동시에 연결 가능

```bash
ssh -p 22200 \
    -D 1080 \
    -L 22204:10.0.0.93:22204 \
    -L 4004:10.0.0.64:4004 \
    -L 26000:10.0.0.90:26000 \
    -N -o ExitOnForwardFailure=yes \
    tinyos@keties.iptime.org
```

각 내부 서버에 SSH 접속 서버가 접근할 수 있어야 합니다.

참고로 화면의 `Connection refused`는 SSH가 무조건 22200으로 접속해서 발생하는 오류가 아닙니다. SSH 터널을 통해 요청한 목적지에서 연결을 거부했다는 의미입니다.

**현재 구성에서는 SSH 터널을 활용하는 방식을 권장합니다.** 외부에 LLM Routing 관리 페이지를 직접 공개하지 않아도 됩니다.
</code>

(예제 주소)
chrome://net-internals/#proxy

---
old
---- 

### X forwarding for RaspberryPi (Xserver) (Xwindow)
- https://www.raspberrypi.org/documentation/remote-access/ssh/unix.md



- https://www.xquartz.org/ 가 설치되어 있어야 함
- ssh -Y tinyos@**.**.**.** xeyes
  - 동작 안함 (2022.6.11) ssh -X ids@xxx.xxx.xxx.xxx -vvv -p72 xeyes

<pre> 
~/.xsession
startxfce4
</pre>

---

<pre>
( 이제는 아래 내용 사용하지 않아도 됨. )

OSX 터미널을 열어,

$ cd ~/.ssh
(만약 이 폴더가 없으면 ssh-keygen 명령을 수행하면 자동으로 만들어 진다)

$ vi config
host X11ubuntu
       Hostname ubuntu
       Port 22
       ForwardAgent yes
       ForwardX11 yes
</pre>

### 포트 확인
- netstat -tnlp
- nmap localhost

### Windows10 (WSL2) 설치, 실행 방법 (2021.8)
- (중요) VcXserv 실행시 Disable access contorl 을 체크해 줘야 함
- 아래처럼 방화벽 설청 필요

#### WSL Access via firewall
- "Firewall & Network Protection" >> advanced settings
- New Rule
- Protocol and Ports
  - ![포트 설정](res/2021-08-04-18-09-55.png)
- 해당 아이피 오픈
  - WSL2 는 가상머신에서 실행되고 있기 때문에, 해당 아이피를 확인(ifconfig)하여 마지막에 /12 추가함
  - ![아이피오픈](res/2021-08-04-18-10-59.png)
  - <pre> export DISPLAY=$(awk '/nameserver / {print $2; exit}' /etc/resolv.conf 2>/dev/null):0 </pre>
  - <pre>export LIBGL_ALWAYS_INDIRECT=1 </pre>

#### 우분투 터미널 WSL2 에서 사용하기 위한 설정

  - Windows10 에서 설정
    - 제어판\시스템 및 보안\Windows Defender 방화벽
    - VcXsrv (또는 Xming) windows xserver 는 모두 허용으로 바꾸어야 함
    ![방화벽 설정](res/win_defender.png)

- 로컬 윈도우즈에 xming 이나 X11 server가 설치되어 있어야 함 (VcXsrv 추천)
- ssh -Yf id@ipaddress {실행할 SW}
