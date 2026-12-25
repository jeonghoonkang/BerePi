# LLM Routing 설치 및 모델 연결

이 안내는 Ubuntu/Linux와 macOS의 Bash 기준입니다. 라우터와 모델 서버를 같은 컴퓨터에
설치하거나, 라우터는 별도 컴퓨터에서 실행하고 GPU 서버의 모델을 연결할 수 있습니다.
기능별 API와 설정은 [README.md](README.md)를 참고하세요.

## 1. 구성 선택

```text
브라우저 / API 클라이언트
    → LLM Routing :4004
        → Ollama :11434 (Gemma4, Qwen, Llama 등)
        → Gemma4 웹/API 서버 :8082 → 그 서버의 Ollama
        → OpenAI 호환 / vLLM 서버
```

라우터 설치만으로 모델이 다운로드되거나 추론 서버가 시작되지는 않습니다.
한 개의 Ollama 서버에 여러 모델을 설치할 수 있으며, 서로 다른 기본 모델을 자동 라우팅
후보로 쓰려면 동일 호스트·포트에 모델명과 ID를 달리한 대상을 각각 등록합니다.

## 2. 운영체제 준비 및 코드 받기

Python 3.10 이상, Git, curl, Bash가 필요합니다. GPU 드라이버와 추론에 필요한 메모리는
모델 서버에서 준비합니다. 라우터 자체에는 CUDA 또는 Ollama가 필수는 아닙니다.

Ubuntu:

```bash
sudo apt update
sudo apt install -y git curl python3 python3-venv python3-pip poppler-utils
python3 --version
```

macOS에서 Homebrew를 사용하는 경우:

```bash
brew install git python poppler
python3 --version
```

`poppler-utils` / `poppler`는 서버 API의 PDF 텍스트 추출에 필요합니다.

처음 받는 경우 원하는 상위 폴더에서 실행합니다.

```bash
git clone https://github.com/jeonghoonkang/BerePi.git
cd BerePi/apps/deeplearning/LLM/llm_routing
```

이미 코드가 있다면 실제 설치 경로로 이동합니다. 아래 `/path/to`는 설치 위치로 바꾸세요.

```bash
cd /path/to/BerePi/apps/deeplearning/LLM/llm_routing
```

## 3. Python 환경과 라우터 첫 실행

`llm_routing` 폴더에서 실행합니다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

`requirements.txt`에는 AWS 연결용 `boto3`가 포함됩니다. 설치 명령을 완료해 전체 의존성을 준비합니다.
처음 설치할 때 관리 화면·Prompt API에서 사용할 비밀번호를 입력합니다.
기존 `admin_password.conf`가 있으면 아래 명령은 그 비밀번호를 교체하므로 새 설치에만 사용하세요.

```bash
python -c 'import getpass; from pathlib import Path; Path("admin_password.conf").write_text(getpass.getpass("라우터 관리 비밀번호: ") + "\n")'
chmod 600 admin_password.conf
LLM_ROUTING_HOST=127.0.0.1 bash start.sh
tail -n 50 logs/server.log
```

첫 실행 시 `llm_targets.json`이 없으면 비활성 샘플 대상을 생성합니다.
관리 화면에 접속한 뒤 실제 모델 서버를 등록하고 활성화해야 프롬프트를 처리할 수 있습니다.
비밀번호 파일이 없을 때 자동 생성되는 기본값은 `change-me-now`이므로, 위에서 먼저 설정합니다.

| 파일·설정 | 용도 |
| --- | --- |
| `admin_password.conf` | 라우터 관리 화면·Prompt API 비밀번호 |
| `llm_targets.json` | 연결할 모델 서버·모델명·접근 정보 |
| `server.pid` | `start.sh` / `stop.sh`가 관리하는 라우터 PID |
| `logs/server.log` | 라우터 시작·실행 로그 |
| `LLM_ROUTING_HOST` / `LLM_ROUTING_PORT` | 리스닝 주소 / 포트, 스크립트 기본값 `0.0.0.0` / `4004` |
| `LLM_ROUTING_CONFIG` | 대상 목록 JSON 경로 변경 |
| `LLM_ROUTING_ADMIN_PASSWORD` | 파일보다 우선하는 비밀번호 환경 변수 |

스크립트는 현재 `PATH`의 `python3`를 사용합니다. 새 터미널에서 시작·재시작할 때에도
먼저 `source .venv/bin/activate`를 실행하세요. 일반 `.env` 파일은 자동으로 읽지 않습니다.

## 4. 관리 화면 접속

서버 컴퓨터에서 브라우저를 열면 `http://127.0.0.1:4004`에 접속합니다.
SSH로 서버를 관리하고 있다면 **현재 PC의 새 터미널**에서 다음 터널을 유지합니다.
포트 `7022`와 계정·주소는 실제 SSH 접속 정보로 바꾸세요.

```bash
ssh -N -L 14004:127.0.0.1:4004 -p 7022 USER@SERVER_HOST
```

현재 PC의 브라우저에서 `http://127.0.0.1:14004`를 열고 라우터 비밀번호로 로그인합니다.

LAN에서 직접 접속하도록 운영할 때는 라우터 시작 시 바인딩 주소를 지정합니다.

```bash
source .venv/bin/activate
bash stop.sh
LLM_ROUTING_HOST=0.0.0.0 bash start.sh
```

이때 접속 URL은 `http://ROUTER_LAN_IP:4004`입니다. 방화벽 접근 범위는 사용할 LAN/VPN으로
제한하고, 인터넷 접속에는 HTTPS 리버스 프록시 또는 SSH 터널을 사용하세요.

## 5. 모델 서버 A: Ollama에 Gemma4 설치

이 절의 명령은 **모델을 실행할 컴퓨터**에서 실행합니다.

Ubuntu/Linux의 공식 설치 방법:

```bash
curl -fsSL https://ollama.com/install.sh -o /tmp/ollama-install.sh
sh /tmp/ollama-install.sh
sudo systemctl enable --now ollama
ollama --version
```

macOS는 [공식 다운로드](https://ollama.com/download)에서 Ollama를 설치하고 앱을 실행합니다.
서버가 아직 실행 중이 아니면 별도 터미널에서 `ollama serve`를 실행할 수도 있습니다.
이미 서버가 실행 중이면 같은 주소에서 `ollama serve`를 중복 실행하지 마세요.

사용할 모델 한 개를 선택해 받습니다. 다음은 이 저장소의 Gemma 서버 기본 모델 예입니다.

```bash
ollama pull gemma4:31b
ollama list
ollama run gemma4:31b '한국어로 한 문장 인사해 주세요.'
```

메모리가 제한된 장비라면 `gemma4:e2b`처럼 더 작은 태그를 선택할 수 있습니다.
정확한 태그는 [공식 Gemma4 목록](https://ollama.com/library/gemma4)에서 확인하세요.
필요한 RAM·VRAM은 모델 크기·양자화·컨텍스트 길이·동시 요청 수에 따라 달라집니다.
모델 목록 조회 성공만으로 GPU 적재나 이미지 처리까지 검증되는 것은 아닙니다.

모델 서버 자체에서 직접 API를 확인합니다.

```bash
curl -fsS http://127.0.0.1:11434/api/tags
curl -fsS http://127.0.0.1:11434/api/generate \
  -H 'Content-Type: application/json' \
  -d '{"model":"gemma4:31b","prompt":"한국어로 한 문장 인사해 주세요.","stream":false}'
ollama ps
```

### 다른 컴퓨터의 라우터에서 Ollama 연결

라우터와 모델 서버가 다르면 모델 서버의 Ollama가 라우터에서 접속 가능한 주소로 리스닝해야 합니다.
Linux의 systemd Ollama는 모델 서버에서 다음 명령으로 설정합니다.

```bash
sudo systemctl edit ollama.service
```

편집기에 다음 내용을 저장합니다. `MODEL_LAN_IP`는 모델 서버가 실제로 가진 LAN IP로 바꾸세요.

```ini
[Service]
Environment="OLLAMA_HOST=MODEL_LAN_IP:11434"
```

```bash
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

**라우터 컴퓨터**에서 `curl -fsS http://MODEL_LAN_IP:11434/api/tags`로 확인합니다.
기본 로컬 Ollama API는 인증 없이 동작하므로 접근은 라우터의 LAN/VPN IP로 제한합니다.
macOS의 바인딩 설정은 [Ollama 환경 변수 안내](https://docs.ollama.com/faq)를 참고하세요.

## 6. 모델 서버 B: 저장소의 Gemma4 웹/API 서버 연결

이미 인증·큐·Telegram 기능이 있는 Gemma 서버를 쓴다면 11434 대신 그 서버의 서비스 포트에 연결합니다.
[Gemma4 서버 README](../5090/run_gemma4_ollama/server/README.md)에 전체 설치 방법이 있습니다.

모델 서버에서:

```bash
cd /path/to/BerePi/apps/deeplearning/LLM/5090/run_gemma4_ollama/server
cp api_key.conf.sample api_key.conf
chmod 600 api_key.conf
```

복사 명령은 최초 설치용입니다. 기존 인증 파일이 있으면 덮어쓰지 말고 편집합니다.
`api_key.conf`의 `users`에 실제 사용할 ID·비밀번호를 설정한 후 실행합니다.

```bash
bash start.sh
```

기본 모델은 `gemma4:31b`, 서비스 포트는 `8082`입니다.
다른 모델은 Gemma 서버 UI에서 선택하거나 해당 서버의 `model-selection`에 설치된 모델명을 저장합니다.
Gemma 실행 스크립트는 기존 `model-selection`이 있으면 `OLLAMA_MODEL` 환경 변수보다 우선합니다.
다중 인스턴스의 파일·Ollama 포트는 인스턴스별로 분리되므로 해당 서버 README를 따르세요.

라우터에 등록할 때 Backend Type은 **`ollama`**, PORT는 **`8082`**,
접근 ID와 PASS는 **Gemma 서버의 `api_key.conf` 값**을 사용합니다.
라우터 관리 비밀번호와 Gemma 서버 사용자 비밀번호는 서로 다른 설정입니다.

## 7. 라우터에 모델 등록

### 관리 화면에서 등록

1. 라우터 관리 화면의 **LLM 리스트**를 엽니다.
2. 이름과 **모델 서버**의 호스트·PORT·Backend Type을 입력합니다. 호스트에 `http://` 또는 API 경로를 붙이지 않습니다.
3. 인증이 필요한 서버면 접근 ID·PASS를 입력합니다.
4. **모델 조회**를 누르고 서버가 반환한 모델명을 선택합니다.
5. GPU 선택 기능을 지원하는 백엔드면 GPU를 선택합니다. 표준 Ollama의 GPU 배치는 Ollama 실행 환경에서 설정합니다.
6. 활성화한 뒤 저장합니다. **프롬프트 테스트**에서 대상과 모델을 선택해 실제 응답을 확인합니다.

| 연결할 서버 | Backend Type | PORT 예 | 모델명 / 인증 |
| --- | --- | --- | --- |
| 표준 Ollama | `ollama` | `11434` | `ollama list`에 나온 이름 / 기본 로컬 구성은 인증 빈칸 |
| 저장소의 Gemma4 API | `ollama` | `8082` | 해당 서버 모델명 / `api_key.conf`의 ID·비밀번호 |
| vLLM | `vllm` | `8000` | `/v1/models`의 ID / 필요 시 PASS에 Bearer 토큰 |
| 그 외 OpenAI 호환 서버 | `openai` | 실제 서버 포트 | `/v1/models`의 ID / 필요 시 PASS에 Bearer 토큰 |

현재 일반 대상의 base URL은 `http://호스트:포트`로 구성됩니다.
`api.openai.com` 같은 HTTPS 외부 API를 호스트 칸에 넣는 방식은 이 설정 형식에 맞지 않습니다.
AWS Bedrock과 Google AI Studio는 README의 별도 클라우드 설정을 사용하세요.

### JSON으로 등록하는 예

기존 `llm_targets.json`이 있다면 다른 대상을 유지하고 `targets` 배열에 추가합니다.
다음은 라우터와 같은 컴퓨터의 표준 Ollama를 사용하는 최소 예입니다.

```json
{
  "targets": [
    {
      "id": "local-gemma4",
      "name": "Local Gemma4",
      "host": "127.0.0.1",
      "port": 11434,
      "proxy_port": 0,
      "model": "gemma4:31b",
      "api_type": "ollama",
      "access_id": "",
      "password": "",
      "enabled": true
    }
  ]
}
```

`id`는 대상마다 고유하게 정합니다. `proxy_port: 0`이면 별도의 역방향 프록시 포트를 열지 않습니다.
수동 편집 후 JSON 문법을 확인하고 라우터를 재시작합니다.

```bash
python -m json.tool llm_targets.json > /dev/null
bash stop.sh && LLM_ROUTING_HOST=127.0.0.1 bash start.sh
```

Qwen·Llama 등 다른 모델은 모델 서버에서 원하는 태그를 `ollama pull 모델명`으로 설치한 뒤
위 설정의 `model`을 `ollama list`의 정확한 값으로 지정합니다.
UI에서 **모델 목록 새로고침**을 눌러 다운로드한 모델을 확인할 수 있습니다.
한 번의 프롬프트에 사용할 모델 선택과 대상에 저장하는 기본 모델은 구분됩니다.

## 8. 연결 및 API 확인

라우터 폴더에서 모델/GPU 상태를 조회합니다. 자세한 상태에는 라우터 비밀번호가 필요합니다.

```bash
read -r -s -p '라우터 비밀번호: ' LLM_ROUTING_PASSWORD
printf '\n'
export LLM_ROUTING_PASSWORD
bash list_models_gpus.sh http://127.0.0.1:4004
unset LLM_ROUTING_PASSWORD
```

프롬프트 API 예입니다. `YOUR_ROUTER_PASSWORD`는 실제 라우터 비밀번호로,
`target_id`는 등록한 대상 ID로 바꿉니다. 자동 대상 선택은 `target_id`를 생략합니다.

```bash
curl -fsS http://127.0.0.1:4004/api/generate \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer YOUR_ROUTER_PASSWORD' \
  -d '{"target_id":"local-gemma4","client_id":"install-check","prompt":"한국어로 한 문장 인사해 주세요."}'
```

응답의 `ok`, `response`, `model`, `target_id`를 확인합니다.
모델이 보이지만 응답이 실패하면 먼저 모델 서버에 직접 생성 요청을 보내서 확인하세요.

## 9. PDF·HWPX 요약·이미지 문서·Telegram

PDF 텍스트 추출 도구는 **파일을 처리할 서버**에 설치되어 있어야 합니다.

```bash
command -v pdfinfo
command -v pdftotext
command -v pdftoppm
```

라우터 `/api/generate`에 `files`로 보낸 PDF는 기존 텍스트를 추출해 원래 요청과 함께 전달합니다.
이 경로는 OCR이 아니므로 텍스트 모델도 사용할 수 있습니다.
텍스트가 없는 PDF는 페이지 이미지로 변환해 문서 읽기·요약 지시와 함께 비전 모델에 전달합니다.
HWPX는 본문·표의 텍스트를 추출합니다. Python 표준 라이브러리를 사용하며 별도 한컴 설치는 필요하지 않습니다.
JPG/JPEG·PNG·GIF는 `이 문서를 요약해 주세요`처럼 현재 요청에 `문서`를 입력하면 문서 모드로 처리합니다.
파일명이나 이전 대화에만 `문서`가 있는 경우에는 일반 이미지로 유지합니다.
이미지·스캔 PDF의 문자나 도표를 읽으려면 이미지 입력을 지원하는 모델이 필요합니다.
텍스트 모델을 등록하는 것만으로 비전 기능이 생기지는 않습니다.

Telegram 봇 기본 구성은 라우터가 아닌 **Gemma 서버의 `/api/enqueue-generate`**로 연결됩니다.
문서 처리는 `llm_routing/attachment_inputs.py`, Gemma 서버의 `sequential_prompt.py`,
Telegram의 `bot.py`, 공통 `../server/document_support.py`를 함께 배포해야 하며,
라우터·Gemma 서버·Telegram 봇을 각각 재시작합니다. 봇 연결 주소를 바꿀 때 `/api/enqueue-generate`와
결과 조회 API는 Gemma 서버용이라는 점을 확인하세요. 라우터에는 같은 큐 API가 없습니다.
설정 파일은 [Telegram 안내](../5090/run_gemma4_ollama/server/telegram/README.md)를 참고하세요.

HWPX 파일은 최대 20 MiB, ZIP 항목은 2048개·압축 해제 합계 32 MiB·본문 XML은 섹션당 4 MiB로 제한합니다.
추출 텍스트 한도는 UTF-8 120,000바이트입니다. 손상·암호화·비어 있는 문서는 오류로 안내합니다.
`.hwp`는 `.hwpx`로 변환해야 하며, HWPX에 들어 있는 그림·도형을 읽으려면 PDF나 이미지로 변환하세요.

## 10. 중지·재시작·업데이트

`start.sh`로 실행한 라우터는 설치 폴더에서 다음과 같이 재시작합니다.

```bash
source .venv/bin/activate
bash stop.sh && LLM_ROUTING_HOST=127.0.0.1 bash start.sh
tail -n 50 logs/server.log
```

LAN 직접 접속 운영이면 시작 명령의 `LLM_ROUTING_HOST`를 실제 운영값으로 지정합니다.
중지는 `bash stop.sh`, 포그라운드 실행은 `bash run.sh`입니다.
모델 서버는 별도 프로세스이므로 이 명령으로 재시작되지 않습니다.

업데이트할 때는 로컬 변경을 먼저 확인합니다. pull이 실패하면 배포를 중단하고 원인을 해결합니다.

```bash
git status --short
git pull --no-rebase --ff-only
```

pull 성공 후 `source .venv/bin/activate`, `python -m pip install -r requirements.txt`를 실행하고 재시작합니다.
`pull_and_start.sh`는 pull 후 시작만 하므로 실행 중인 프로세스를 재시작하는 용도와 구분합니다.

## 11. Linux 부팅 시 자동 실행 (선택)

먼저 수동 실행으로 모델 연결까지 확인합니다. 아래 `tinyos`와 `/home/tinyos/BerePi`는
실제 서비스 계정·저장소 경로로 모두 바꾸세요. 예제는 시스템 서비스입니다.

`/etc/systemd/system/llm-routing.service`:

```ini
[Unit]
Description=LLM Routing
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=tinyos
WorkingDirectory=/home/tinyos/BerePi/apps/deeplearning/LLM/llm_routing
Environment=LLM_ROUTING_HOST=127.0.0.1
Environment=LLM_ROUTING_PORT=4004
ExecStart=/home/tinyos/BerePi/apps/deeplearning/LLM/llm_routing/.venv/bin/python /home/tinyos/BerePi/apps/deeplearning/LLM/llm_routing/server_routing.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

스크립트로 실행해 둔 라우터를 먼저 종료한 뒤 systemd로 전환합니다.

```bash
bash stop.sh
sudo systemctl daemon-reload
sudo systemctl enable --now llm-routing.service
sudo systemctl status llm-routing.service --no-pager
```

이후 재시작은 `sudo systemctl restart llm-routing.service`, 로그는
`sudo journalctl -u llm-routing.service -n 50 --no-pager`를 사용합니다.
systemd 실행은 `server.pid`를 만들지 않으므로 `stop.sh`로 제어하지 않습니다.
이 서비스 파일은 라우터만 시작하며 Ollama/Gemma 서버의 자동 실행은 별도로 설정합니다.

## 12. 문제 해결

| 증상 | 확인할 내용 |
| --- | --- |
| `ModuleNotFoundError` | `.venv` 활성화 후 `python -m pip install -r requirements.txt`; systemd의 Python 절대경로 확인 |
| 4004 포트 사용 중 | 스크립트와 systemd 중복 실행 여부, `logs/server.log` 또는 journal 확인 |
| 브라우저에서 접속 불가 | 서버 바인딩·포트·SSH 터널·방화벽 확인; `127.0.0.1`은 각 컴퓨터 자신을 의미 |
| 모델 목록이 비어 있음 | 라우터 컴퓨터에서 모델 서버 `/api/tags` 또는 `/v1/models` 접근 확인 |
| 모델 서버 응답 401 | Gemma의 접근 ID/PASS 또는 OpenAI 호환 서버의 Bearer 토큰 확인 |
| 라우터 API 응답 401 | 라우터의 관리 비밀번호를 인증 헤더로 보내는지 확인 |
| 모델을 찾지 못함 | 모델 서버의 `ollama list`와 등록된 모델 태그 비교; 정확한 태그를 다운로드 |
| 이미지/PDF를 읽지 못함 | PDF 텍스트 추출과 비전 입력을 구분하고 Poppler 설치·모델 비전 지원 확인 |
| Ollama 메모리 부족·timeout | 더 작은 모델·짧은 컨텍스트·낮은 동시성으로 모델 서버에서 먼저 실행 확인 |
| 라우터 재시작 후 Telegram 동작이 동일 | 봇이 연결하는 Gemma 서버 코드·프로세스도 업데이트했는지 확인 |

## 공식 설치 자료

- [Ollama Linux 설치](https://docs.ollama.com/linux)
- [Ollama 시작하기](https://docs.ollama.com/quickstart)
- [Ollama 환경 변수·원격 바인딩](https://docs.ollama.com/faq)
- [Gemma4 모델·태그](https://ollama.com/library/gemma4)
