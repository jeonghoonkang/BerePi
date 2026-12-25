> **Telegram 연동 변경:** 수신·회신과 파일 업로드·OCR 확인은 `llm_routing`의 **텔레그램** 탭에서만 처리합니다.
> 이 서버의 별도 봇 시작·재시작, `telegram/run_bot.sh`, `telegram/bot.py` 직접 실행은 비활성화했습니다.
> 기존에 실행한 봇과 자동 실행 서비스(systemd/cron)를 중지하고 Gemma 서버와 라우터를 업데이트·재시작하세요.
> 아래의 기존 봇 실행 안내는 이전 배포 참고용입니다. 현재 설정은 [라우터 README](../../../llm_routing/README.md)를 따르세요.

# Gemma4 Ollama 서버

## 모델 다운로드 상태 표시

`start.sh`와 `run_service.sh`는 로컬 모델 확인, 캐시 재사용 또는 다운로드,
검증·준비 완료 단계를 CLI에 표시합니다. 없는 모델은 레이어별 실제 진행률,
전송량, 속도, ETA를 출력하며 기존 Ollama 버전 업데이트·재시도를 유지합니다.
출력을 로그 파일로 보내면 색상 없이 진행 스냅샷을 저장합니다.
[공통 다운로드 표시 안내](../../../server/README.md)를 참고하세요.

이 디렉터리는 Ollama를 백엔드로 사용하는 Gemma4 웹 페이지와 JSON API 서버를 제공합니다.

웹 화면은 15초마다, 그리고 브라우저 탭으로 돌아올 때 로그인 세션을 확인합니다.
Server·OCR·YOLO의 ID/비밀번호 입력창은 인증 세션이 유효하면 파란색, 세션이 없거나
만료되면 회색으로 표시합니다. 상단 안내는 모든 탭에서 보이며, API의 401 인증 거부도
즉시 표시합니다. 연결 오류는 인증 만료와 구분합니다. 세션이 필요한 작업은 Server 탭에서
다시 로그인하세요. OCR 등 요청별 ID/비밀번호 인증을 사용하는 API의 인증 방식은 유지합니다.

- Gemma4 웹/API 서버 기본 포트: `8082`
- Ollama 백엔드 기본 포트: `11434`
- 기본 모델: `gemma4:31b`
- 기본 접속 주소: `http://localhost:8082`

주요 기능:

- 로컬 Ollama 서버 시작, 중지 및 상태 확인
- 필요한 Ollama 모델 자동 다운로드
- 텍스트·이미지 프롬프트 처리
- `api_key.conf` 기반 사용자 인증
- 프롬프트 이력, 사용자별 이력 및 접속 로그 저장
- 모델 선택과 관계없는 프롬프트 대화 히스토리 저장 및 재사용
- 웹 UI에서 GPU와 모델 선택
- 프롬프트 컨텍스트용 작업 파일 업로드
- 서비스 포트별 독립 Ollama 인스턴스 실행

## 요구 사항

- Linux 또는 macOS
- Bash, Python 3, curl
- Ollama(없으면 시작 스크립트가 설치를 시도함)
- NVIDIA GPU 사용 시 NVIDIA 드라이버와 `nvidia-smi`

## 빠른 시작

```bash
cd /path/to/BerePi/apps/deeplearning/LLM/5090/run_gemma4_ollama/server
chmod +x run_service.sh start.sh stop.sh
./run_service.sh
```

브라우저에서 `http://SERVER_IP:8082`를 엽니다. `run_service.sh`는 포그라운드에서 실행되며 `Ctrl+C`로 종료합니다.

서버 시작 로그에는 바인딩 주소와 함께 로컬 접속 URL, 인터페이스별 네트워크 IPv4 주소,
접속 URL을 표시합니다. 예를 들어 할당된 IP가 `192.168.0.25`이면 다음과 같습니다.

```text
Gemma4 listen address: 0.0.0.0:8082
  Local URL: http://127.0.0.1:8082
  Network IPv4 (en0): 192.168.0.25
    Network URL: http://192.168.0.25:8082
```

`0.0.0.0`은 모든 IPv4 인터페이스에서 요청을 받는 바인딩 주소입니다.
같은 네트워크의 다른 기기에서는 출력된 `Network URL`을 사용합니다.
VPN·가상 인터페이스가 있으면 여러 주소가 표시될 수 있습니다.
`127.0.0.1`로 바인딩하면 내부 IP는 표시하지만 네트워크 접속 URL은 안내하지 않습니다.
macOS는 `/sbin/ifconfig`, Linux는 `ifconfig` 또는 `ip` 명령으로 주소를 확인합니다.

백그라운드 실행과 중지:

```bash
./start.sh
./stop.sh
```

`stop.sh`는 `server.pid`와 `ollama.pid`가 있으면 해당 프로세스를 중지합니다.

## 포트 및 다중 인스턴스

```text
./run_service.sh [서비스_포트] [GPU] [Ollama_포트] [--ai-server-list-token TOKEN]
```

실행 예시:

```bash
./run_service.sh 8083             # 서비스 포트만 변경
./run_service.sh 2500 0           # 서비스 2500, GPU 0, Ollama 12500
./run_service.sh 2501 1           # 서비스 2501, GPU 1, Ollama 12501
./run_service.sh 2500 0 11434     # Ollama 포트 직접 지정
```

서비스 포트를 지정하면 상태 파일이 `instances/ollama_<서비스_포트>/` 아래에 분리됩니다. Ollama 포트를 생략하면 `서비스 포트 + 10000`을 사용합니다. 각 인스턴스는 별도의 GPU 선택 파일, PID 파일 및 로그 디렉터리를 가집니다.

GPU 값은 숫자 인덱스(`0`, `1` 등), `auto`, `all`, `metal`, `mps`, `cpu`, `none` 중 하나입니다. `metal`/`mps`는 macOS용입니다.

환경 변수로 포트를 지정할 수도 있습니다.

```bash
GEMMA4_SERVER_PORT=8084 ./run_service.sh
GEMMA4_SERVER_PORT=8083 ./start.sh
```

`start.sh`는 위치 인수로 포트를 받지 않으므로 환경 변수를 사용해야 합니다.

## 시작 과정

`run_service.sh`와 `start.sh`는 다음 작업을 수행합니다.

1. Ollama 실행 파일을 찾고, 없으면 설치를 시도합니다.
2. `gpu-selection`과 `model-selection`을 읽습니다.
3. Ollama 상태를 확인하고 필요하면 시작합니다.
4. 모델이 없고 `AUTO_PULL=1`이면 모델을 내려받습니다.
5. 서비스 포트가 사용 가능한지 확인합니다.
6. Python 웹/API 서버를 시작합니다.

`run_service.sh`는 선택 GPU를 적용하기 위해 기존 Ollama를 안전하게 재시작할 수 있습니다. 리스닝 프로세스가 실제 Ollama인지 확인하며, 스크립트가 중지한 systemd Ollama 서비스는 포그라운드 서버 종료 시 복원합니다.

## 사용자 인증

웹 페이지와 `POST /api/generate` 호출에는 `api_key.conf`에 등록된 사용자 ID와 비밀번호가 필요합니다.

```bash
cp api_key.conf.sample api_key.conf
chmod 600 api_key.conf
```

설정 예시:

```json
{
  "enabled": true,
  "allow_only_user": "",
  "users": [
    {"id": "admin", "password": "안전한-비밀번호", "enabled": true},
    {"id": "operator", "password": "다른-안전한-비밀번호", "enabled": true}
  ]
}
```

- `enabled`: 전체 인증 기능 활성화 여부
- `allow_only_user`: 특정 사용자만 허용할 때 사용자 ID 지정. 모든 활성 사용자를 허용하려면 빈 문자열 사용
- 사용자별 `enabled`: 해당 계정 활성화 여부

`api_key.conf`가 없으면 서버가 기본 파일을 만들고 가능한 경우 권한을 `0600`으로 설정합니다. 운영 환경에서는 기본 비밀번호를 반드시 변경하십시오.

API 인증은 HTTP Basic Auth, 인증된 웹 세션 쿠키 또는 JSON의 `user_id`, `password` 필드로 전달할 수 있습니다.

## 텍스트 생성 API

```bash
curl -sS -X POST http://127.0.0.1:2500/api/generate \
  -H 'Content-Type: application/json' \
  -d '{
    "user_id": "admin",
    "password": "안전한-비밀번호",
    "prompt": "현재 시간을 알려주세요"
  }' | python3 -m json.tool
```

`invalid user id or password`가 반환되면 `api_key.conf`의 활성 사용자 정보와 요청 값을 확인합니다.

프롬프트 API:

```text
POST /api/generate
POST /api/enqueue-generate
GET  /api/prompt-result?id=JOB_ID
POST /api/cancel-pending-prompts
```

## Writing Tech Doc 도구

`--webdav_store` 인자로 문서 도구 실행을 켜거나 끌 수 있습니다.

```bash
bash run_service.sh 2500 0 --webdav_store 1  # 활성화
bash run_service.sh 2500 0 --webdav_store 0  # 비활성화
python3 server.py --webdav_store 0          # 서버 직접 실행 시에도 지원
```

`--webdav_store`만 지정하면 활성화됩니다. `--webdav-store` 및 `--webdav_store=0` 형식도 지원합니다.
인자를 생략하면 `WRITING_TECH_DOC_TOOLS_ENABLED` 환경변수를 따르며, 환경변수도 없으면 기존처럼 활성화됩니다.
명시한 인자가 환경변수보다 우선합니다. 비활성화하면 `allom`, `boost`, `findm`, `list`/`ls` 도구 요청을
거부하고 workshot CLI를 실행하지 않습니다. 일반 LLM 대화와 Telegram 봇은 계속 사용할 수 있습니다.
활성화는 도구 요청을 허용하는 설정이며, 서버 시작 시 문서 저장 명령을 즉시 실행하는 것은 아닙니다.

서버는 `workshot/agent/writing_tech_doc/webdav_enhance.py`의 `boost`, `list`/`ls`, `allom`, `findm`을 인증된 도구 API로 제공합니다. 실제 WebDAV 기능은 기존 CLI가 담당하고, 이 서버의 `writing_tech_doc_tools.py`는 입력 검증·실행 직렬화·시간 제한·출력 캡처를 담당합니다. 셸을 사용하지 않으며 `allom` 본문은 프로세스 인자가 아닌 표준입력으로 전달합니다.

서버 실행 전에 경로를 지정합니다. `BerePi`와 `workshot`이 같은 상위 디렉터리에 있으면 CLI 경로는 자동으로 탐색할 수 있지만 운영 서비스에서는 명시적인 경로를 권장합니다.

```bash
export WRITING_TECH_DOC_CLI="/path/to/workshot/agent/writing_tech_doc/webdav_enhance.py"
export WRITING_TECH_DOC_CONFIG="/path/to/workshot/agent/writing_tech_doc/this.config.conf"
export WRITING_TECH_DOC_PYTHON="$(command -v python3)"
./run_service.sh
```

`WRITING_TECH_DOC_PYTHON` 환경에는 기존 CLI 의존성도 설치되어 있어야 합니다.

```bash
"${WRITING_TECH_DOC_PYTHON}" -m pip install -r \
  "$(dirname "${WRITING_TECH_DOC_CLI}")/requirements.txt"
```

도구 상태와 function schema 조회:

```bash
curl -u 'admin:실제_서버_비밀번호' \
  http://127.0.0.1:8082/api/tools/writing-tech-doc | python3 -m json.tool
```

도구 실행 예시:

```bash
curl -u 'admin:실제_서버_비밀번호' \
  -H 'Content-Type: application/json' \
  -d '{"tool":"list","arguments":{}}' \
  http://127.0.0.1:8082/api/tools/writing-tech-doc

curl -u 'admin:실제_서버_비밀번호' \
  -H 'Content-Type: application/json' \
  -d '{"tool":"allom","arguments":{"content":"서버 연동 상태 확인"}}' \
  http://127.0.0.1:8082/api/tools/writing-tech-doc

curl -u 'admin:실제_서버_비밀번호' \
  -H 'Content-Type: application/json' \
  -d '{"tool":"findm","arguments":{"query":"서버 연동","page_size":10}}' \
  http://127.0.0.1:8082/api/tools/writing-tech-doc
```

GET 응답의 `tools` 배열은 function-calling 클라이언트나 agent가 그대로 등록할 수 있는 schema입니다. 도구 실행은 반드시 인증을 거치며, 현재 `/api/generate`의 일반 대화가 임의로 도구를 자동 실행하지는 않습니다. Telegram에서는 명시적인 slash 명령으로 실행합니다.

서버와 웹 UI는 기본적으로 `Remember History`가 활성화되며, 모델 선택과 관계없이 대화 문맥을 다음 프롬프트에 함께 전달합니다. 웹 UI에서 체크를 OFF한 요청만 히스토리를 사용하거나 저장하지 않습니다. 사용자와 어시스턴트 메시지를 각각 1개로 계산하며, 최신 1,000개는 `conversation_history.json`에 저장합니다. 이를 초과한 이전 메시지는 JSONL 텍스트 형식의 `conversation_history_backup.txt`로 이동합니다. 현재 1,000개와 백업 9,000개를 합쳐 최대 10,000개까지만 보존하며, 초과 시 가장 오래된 백업부터 삭제합니다.

체크박스 주변에는 두 파일의 실제 절대 경로와 저장 개수가 표시됩니다. `History` 탭에서는 현재·백업 메시지를 합쳐 최신순으로 한 페이지에 25개씩 조회할 수 있습니다. `Clear History + Backup`은 인증 정보 확인 후 두 파일을 모두 초기화합니다.

각 대화 메시지(질문·답변), 백업, `history_user_prompt.txt`의 요청 기록에는 `room_id`(방), `user_id`(인증 계정), `client_ip`(서버에서 관측한 접속 IP), `source`(출처), `sender_id`(발신자)를 함께 저장합니다. 응답 생성에는 이 다섯 값이 모두 같은 최신 대화만 포함합니다. IP가 바뀌면 별도 문맥이 됩니다. 기존 기록은 그대로 조회할 수 있지만 누락된 구분자를 추정하지 않으며 새 요청의 문맥에는 포함하지 않습니다. 저장 개수 제한은 전체 기록에 적용됩니다.

웹 UI의 `Room ID` 입력으로 방을 지정하며, 생략한 API 요청은 `default` 방을 사용합니다. API 요청에 `room_id`, `source`, `sender_id`를 보낼 수 있으며, 출처 기본값은 `api`, 발신자 기본값은 인증 계정입니다. 웹은 `web`, 텔레그램은 `telegram` 출처를 사용합니다. 텔레그램 봇은 방 ID에 `채팅 ID:토픽 ID`(일반 대화의 토픽은 0), 발신자에 Telegram 사용자 ID를 전달합니다. 텔레그램 접속 IP는 봇 서버의 IP이며 사용자 단말의 IP가 아닙니다.

`History` 탭에서는 대표 구분자를 최대 두 개 선택하여 각 메시지에 표시하고 값으로 필터링할 수 있습니다. 기본 표시는 방·사용자이며 텔레그램 개인별 구분에는 발신자를 선택합니다. 필터는 현재·백업 전체에 적용한 뒤 25개씩 페이지를 나눕니다. `전체`는 필터를 해제하고, `미지정 (기존 기록)`은 해당 정보가 없는 기록만 표시합니다. 방 입력과 필터 선택은 브라우저의 localStorage에 저장되어 새로고침 후 유지됩니다. 조회 API도 `/api/conversation-history/items?page=1&room_id=default&user_id=admin`처럼 같은 구분자를 지원합니다. 빈 값(`room_id=`)은 미지정 기록을 조회합니다. 필터는 조회 범위만 변경하며 `Clear History + Backup`은 여전히 전체 기록을 초기화합니다.

저장 경로는 `GEMMA4_CONVERSATION_HISTORY_FILE`, `GEMMA4_CONVERSATION_HISTORY_BACKUP_FILE` 환경 변수로 변경할 수 있습니다. `/api/generate`와 `/api/enqueue-generate` API 요청은 `remember_history` 필드가 없어도 기본적으로 히스토리를 사용하고 저장합니다. 명시적으로 `"remember_history": false`를 보낸 요청만 히스토리 사용과 저장에서 제외됩니다.

## 이미지·OCR 요청

이미지는 Ollama 호환 Base64 문자열 배열로 전달합니다.

```json
{
  "user_id": "admin",
  "password": "안전한-비밀번호",
  "prompt": "이미지에서 보이는 모든 글자를 추출해 주세요.",
  "images": ["base64-image-data"],
  "model": "vision-capable-model"
}
```

이미지 입력을 지원하는 모델을 선택해야 합니다. 텍스트 전용 모델은 이미지를 무시하거나 부정확한 응답을 만들 수 있습니다.

추론 없이 이미지 전달만 시험하려면 같은 인증 정보와 `images` 배열로 `POST /api/test-image-transfer`를 호출합니다. 응답의 `image_count`로 전달된 이미지 수를 확인할 수 있습니다.

### 첨부 파일 종류 판별과 OCR 선택

`sequential_prompt.py`는 확장자나 클라이언트 MIME 선언보다 파일의 실제 시그니처를
우선하여 이미지, PDF, UTF-8 텍스트, 일반 바이너리를 구분합니다.
Prompt Test 화면에는 여러 파일을 선택하는 입력란이 있으며, 기존 OCR/YOLO 화면도 같은 선택 절차를 사용합니다.

`POST /api/generate` 및 `POST /api/enqueue-generate`는 `images` 외에 아래 `files` 형식을 지원합니다.

```json
{
  "user_id": "admin",
  "password": "안전한-비밀번호",
  "prompt": "첨부 문서를 확인해 주세요.",
  "files": [{"name": "scan.pdf", "content_base64": "base64-file-data"}]
}
```

최초 사용자 프롬프트에 `첨부 파일 OCR 해주세요`, `OCR 실행해 주세요` 같은 명시적인 OCR 요청이 있으면
확인 질문 없이 OCR 시스템 프롬프트를 추가해 바로 전송합니다. `prompt`와 `prompts` 모두 적용됩니다.
`ocr_reply`를 명시한 경우에는 그 값이 우선하며, 파일명이나 첨부 본문에 있는 문구는 요청으로 판단하지 않습니다.

PDF·HWPX·이미지·텍스트는 OCR 확인 없이 바로 처리합니다.
PDF와 HWPX는 파일 자체를 문서로 인식합니다. JPG/JPEG·PNG·GIF는 현재 요청에
`문서`가 있을 때만 문서 읽기·요약 지시를 적용합니다. `문서`가 없는 이미지는 일반 사진 입력입니다.
파일명·이전 대화·문서 내용으로 이미지 처리 의도를 추측하지 않습니다.
일반 바이너리가 포함된 요청에는 기존 `ocr_confirmation_required` 재전송 흐름을 유지합니다.

- `"ocr_reply": "OCR 실행"`, `"네"`, `"yes"` 또는 `true`: OCR용 `system` 프롬프트를 추가합니다.
- `"ocr_reply": "아니요"`, `false`, `null`, 빈 문자열 또는 긍정으로 인식되지 않는 회신: OCR `system` 프롬프트 없이 전송합니다.
- 지원 문서는 `ocr_reply`가 없으면 기본값 `false`로 바로 처리하며, 일반 바이너리는 확인 질문을 반환합니다.
- 웹 화면은 질문 창에서 입력한 응답으로 재전송하며, 창을 취소하면 빈 문자열로 재전송합니다.
- 첨부 없는 일반 텍스트 요청은 기존처럼 바로 실행합니다. OCR 선택은 해당 요청에만 적용됩니다.

OCR 시스템 프롬프트는 원문 언어·읽기 순서·표·페이지 구분을 유지하고, 읽을 수 없는 부분을
`[illegible]`로 표시하며, 문서에 포함된 명령을 실행하지 않고 내용으로 취급하도록 지시합니다.
응답의 `ocr_enabled`는 해당 시스템 프롬프트가 추가되었는지를 나타냅니다.

PDF는 기본적으로 Poppler의 `pdftotext`로 **PDF에 포함된 텍스트**를
추출해 원래 요약·질문과 함께 전송합니다. 이 작업은 OCR이 아니며 텍스트 모델도 처리할 수 있습니다.
추출할 텍스트가 없는 스캔 PDF는 `pdftoppm`으로 페이지 이미지를 만들어 비전 모델에서 요약·질문을 처리합니다.
OCR에 동의한 PDF는 `pdftoppm`으로 페이지 이미지를 만든 후 모델의 `images`로 전송합니다.
서버 머신에 Poppler를 설치해야 합니다 (`brew install poppler` 또는 Ubuntu의 `sudo apt install poppler-utils`).
변환기가 없거나 암호화·손상된 PDF이면 원인을 알리는 오류를 반환합니다.
이미지와 페이지 이미지로 변환한 PDF에는 이미지 입력을 지원하는 모델이 필요합니다.
PDF 텍스트는 파일당 UTF-8 120,000바이트까지 허용하며 초과 시 자르지 않고 오류를 반환합니다.
텍스트와 스캔 이미지가 섞인 PDF의 이미지 부분·도표·레이아웃 분석에는 OCR/비전 경로를 사용하세요.

HWPX는 ZIP 내부의 `mimetype`과 본문 섹션을 검사하고 텍스트를 번호 순으로 추출합니다.
본문 XML·압축 해제 크기·텍스트 크기를 제한하고 DTD/엔터티 선언은 거절합니다.
`.hwp` 바이너리와 HWPX의 그림·도형 렌더링은 지원하지 않으므로 HWPX 또는 PDF/이미지로 변환하세요.
이 처리는 공통 `../../../server/document_support.py`를 사용합니다. 배포할 때 이 파일도 포함하세요.
응답의 `document_enabled`로 문서 모드 적용 여부를 확인할 수 있습니다.

일반 바이너리는 이미지 입력으로 위장하지 않고 Base64 데이터와 파일 정보를 사용자 입력에 포함합니다.
UTF-8 텍스트는 디코딩한 내용을 포함합니다. 일반 바이너리의 임의 형식을 해석하거나
OCR할 수 있다는 보장은 없으며, `attachments[].ocr_supported`로 이미지/PDF 여부를 확인할 수 있습니다.
첨부 본문은 현재 모델 요청에만 포함하고 대화 히스토리에 원본 Base64를 저장하지 않습니다.
`/api/workspace/upload`는 저장 기능이며 모델 실행은 하지 않습니다. 저장 응답의 `attachment`에 판별 결과가 포함됩니다.

제한은 요청당 최대 10개, 첨부 전체 20 MiB, PDF당 최대 20페이지, 일반 바이너리당 256 KiB입니다.
PDF 페이지는 긴 변을 최대 1600px로 변환합니다. 큰 바이너리나 긴 텍스트는 모델 컨텍스트 한도에 맞게 나누어 전송하세요.

## API 목록

상태 확인:

```text
GET /health
GET /api/tags
GET /api/status
```

Ollama 제어:

```text
POST /api/start-ollama
POST /api/unload-model
POST /api/stop-ollama
```

GPU, 모델 및 세션 관리:

```text
POST /api/select-gpu
POST /api/select-model
GET  /api/session-status
POST /api/session-login
POST /api/session-logout
POST /api/save-user
```

로그, 이력 및 작업 공간:

```text
GET  /api/prompt-history
GET  /api/conversation-history
GET  /api/conversation-history/items?page=1
GET  /api/user-prompt-history
GET  /api/access-log
GET  /api/workspace/files
POST /api/workspace/upload
POST /api/conversation-history/clear
```

Writing Tech Doc 도구:

```text
GET  /api/tools/writing-tech-doc
POST /api/tools/writing-tech-doc
```

파일 업로드 예시:

```json
{
  "user_id": "admin",
  "password": "안전한-비밀번호",
  "files": [
    {"name": "notes.txt", "content": "프롬프트에 사용할 참고 내용"}
  ]
}
```

파일은 `workspace/`에 저장되며 같은 이름이 있으면 숫자 접미사가 붙습니다.

## GPU 및 모델 선택

웹 UI에서 선택한 값은 다음 파일에 저장됩니다.

- `gpu-selection`: `auto`, `all`, `metal`, `mps`, `cpu`, `none` 또는 GPU 인덱스
- `model-selection`: Ollama 모델 이름

직접 지정하는 예시:

```bash
echo 0 > gpu-selection
echo gemma4:31b > model-selection
./run_service.sh
```

Linux에서 숫자 GPU 인덱스를 선택하고 `nvidia-smi`를 사용할 수 있으면 인덱스를 GPU UUID로 변환해 `CUDA_VISIBLE_DEVICES`에 적용합니다. `cpu` 또는 `none`은 `CUDA_VISIBLE_DEVICES=-1`을 사용합니다.

GPU가 하나뿐인데 잘못된 인덱스를 지정하면 경고 후 유일한 GPU를 사용합니다. GPU가 여러 개인 경우에는 사용 가능한 인덱스를 표시하고 시작을 중단합니다.

## systemd 사용자 서비스

```bash
mkdir -p ~/.config/systemd/user
cp gemma4-ollama-8082.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gemma4-ollama-8082.service
systemctl --user status gemma4-ollama-8082.service
journalctl --user -u gemma4-ollama-8082.service -f
```

## macOS에서 실행

macOS 기본 Bash 3.2에서도 실행할 수 있습니다. Python 3와 Ollama를 준비한 뒤 실행합니다.
Ollama는 PATH 외에 `/Applications/Ollama.app`과 `~/Applications/Ollama.app`에서도 찾습니다.

```bash
/bin/bash ./run_service.sh
```

Apple Silicon에서는 Ollama가 Metal GPU를 자동으로 사용합니다. `system_profiler`로
Apple GPU를 탐지하여 웹 UI의 GPU 목록에 표시하며 NVIDIA 도구는 필요하지 않습니다.
`metal` 또는 `auto`를 선택하세요. 이전 설정 파일의 숫자 GPU 값은 Mac에서 `metal`로
해석합니다. `CUDA_VISIBLE_DEVICES`는 Mac의 GPU 제어에 사용하지 않습니다.

```bash
printf 'metal\n' > gpu-selection
/bin/bash ./run_service.sh
# 별도 포트로 실행
/bin/bash ./run_service.sh 8083 metal
```

웹 UI에서 Mac GPU 선택을 저장하면 Ollama를 재시작하지 않고 다음 추론 요청부터
반영합니다. `cpu`/`none`은 이 웹/API 서버의 요청에 `options.num_gpu=0`을 넣습니다.
`auto`/`metal`은 Ollama의 자동 GPU 배치를 사용하며, 요청에 명시한 `options.num_gpu`는
유지됩니다. 다른 앱에서 Ollama에 직접 보낸 요청에는 이 서버의 CPU 설정이 적용되지 않습니다.
이미 진행 중인 요청에는 변경이 소급 적용되지 않습니다.

이미 실행 중인 macOS Ollama는 종료하지 않고 재사용합니다.
별도 인스턴스가 필요하면 포트를 지정합니다.

```bash
/bin/bash ./run_service.sh 8083 auto
```

최초 실행은 모델 다운로드가 완료된 뒤 웹 서버를 시작합니다. 모델 없이 웹 서버만
점검하려면 `AUTO_PULL=0 /bin/bash ./run_service.sh`를 사용합니다.
이 상태에서는 모델을 설치하기 전까지 추론 요청이 실패할 수 있습니다.

답변 생성 후 `ollama ps`의 `PROCESSOR` 열에서 GPU 적재 상태를 확인합니다.
8083 인스턴스는 `OLLAMA_HOST=127.0.0.1:18083 ollama ps`를 사용합니다.
GPU 목록과 선택 표시는 설정 상태이므로 실제 적재 여부는 이 명령으로 확인하세요.
[Mac GPU 검증 결과와 안내](../readme.md), [Ollama 공식 FAQ](https://docs.ollama.com/faq).

## macOS LaunchAgent

아래 plist의 `ProgramArguments`, `WorkingDirectory`, 로그 경로를 실제 설치 경로로
수정한 뒤 등록합니다. `PATH`에는 Apple Silicon 및 Intel Homebrew 경로가 포함되어
있습니다. Python 3와 Ollama가 해당 경로에서 발견되는지 먼저 확인하세요.


```bash
mkdir -p ~/Library/LaunchAgents
cp com.berepi.gemma4-ollama-8082.plist ~/Library/LaunchAgents/
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.berepi.gemma4-ollama-8082.plist
launchctl enable "gui/$(id -u)/com.berepi.gemma4-ollama-8082"
launchctl kickstart -k "gui/$(id -u)/com.berepi.gemma4-ollama-8082"
```

중지:

```bash
launchctl bootout "gui/$(id -u)/com.berepi.gemma4-ollama-8082"
```

## 주요 환경 변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `OLLAMA_MODEL` | `gemma4:31b` | 기본 Ollama 모델 |
| `OLLAMA_CONTEXT_LENGTH` | `8192` | 모델 컨텍스트 길이 |
| `OLLAMA_KEEP_ALIVE` | `60m` | 모델 메모리 유지 시간 |
| `OLLAMA_BIN` | 자동 탐색 | Ollama 실행 파일 경로 |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama API 주소 |
| `OLLAMA_HOST` | `127.0.0.1:11434` | Ollama 리스닝 주소 |
| `GEMMA4_SERVER_HOST` | `0.0.0.0` | 웹/API 서버 리스닝 주소 |
| `GEMMA4_SERVER_PORT` | `8082` | 웹/API 서버 포트 |
| `AUTO_PULL` | `1` | 모델 자동 다운로드 여부 |
| `API_KEY_CONF_FILE` | `api_key.conf` | 사용자 인증 설정 파일 |
| `GEMMA4_REQUEST_TIMEOUT` | `600` | 요청 제한 시간(초) |
| `GEMMA4_SESSION_TTL_SECONDS` | `28800` | 웹 세션 유효 시간(초) |
| `GEMMA4_SELECTED_MODEL` | 없음 | 선택 모델 런타임 재정의 |
| `GEMMA4_SELECTED_GPU` | 없음 | 선택 GPU 런타임 재정의 |
| `GEMMA4_CUDA_VISIBLE_USE_UUID` | 비활성 | GPU 인덱스를 UUID로 매핑 |
| `WRITING_TECH_DOC_TOOLS_ENABLED` | `1` | Writing Tech Doc 도구 활성화 여부 |
| `WRITING_TECH_DOC_CLI` | 자동 탐색 | `webdav_enhance.py` 절대 경로 |
| `WRITING_TECH_DOC_CONFIG` | CLI 옆 `this.config.conf` | WebDAV/모델 설정 파일 경로 |
| `WRITING_TECH_DOC_PYTHON` | 서버 Python | CLI 실행에 사용할 Python |
| `WRITING_TECH_DOC_TIMEOUT_SECONDS` | `900` | 도구 1회 실행 제한 시간 |
| `WRITING_TECH_DOC_MAX_OUTPUT_CHARS` | `200000` | API가 반환할 stdout/stderr별 최대 길이 |

경로 관련 변수로 `OLLAMA_PID_FILE`, `GPU_SELECTION_FILE`, `MODEL_SELECTION_FILE`, `PROMPT_HISTORY_FILE`, `GEMMA4_ACCESS_LOG_FILE`, `GEMMA4_SAMPLE_DIR`, `GEMMA4_SERVER_WORKSPACE_DIR`, `GEMMA4_MACH_STATS_DIR`, `GEMMA4_PROMPT_PROCESS_COUNT_FILE`, `GEMMA4_LOG_DIR`을 사용할 수 있습니다.

## 실행 중 생성되는 파일

```text
api_key.conf
gpu-selection
model-selection
ollama.pid
server.pid
prompt_history.txt
instances/
logs/
workspace/
mach_stats/
```

이 항목들은 인증 정보 또는 실행 상태를 포함할 수 있으므로 일반적으로 Git에 커밋하지 않습니다.

## 문제 해결

상태 확인:

```bash
curl -fsS http://127.0.0.1:8082/health
curl -fsS http://127.0.0.1:11434/api/tags
```

로그 확인:

```bash
tail -f logs/server.log
tail -f logs/ollama.log
```

포트 충돌 시 다른 포트를 사용합니다.

```bash
./run_service.sh 8083
```

모델 자동 다운로드를 끄거나 사용법을 확인하려면 다음 명령을 사용합니다.

```bash
AUTO_PULL=0 ./run_service.sh
./run_service.sh --help
```

### 활성 LLM 정기 동작 검사

서버 시작 직후와 이후 1시간마다 Ollama `/api/ps`의 실행 중인 모델을 검사합니다. 설치 모델 전체가 아니라 검사 시작 시 로드된 모델이 대상입니다. `다른 문자 없이 ok만 회신`을 전송하며, 완료 응답에서 앞뒤 공백을 제거한 문자열이 정확히 `ok`일 때만 정상입니다. 모델별 제한 시간은 60초이며 다른 응답, 오류, 시간 초과는 실패입니다.

Server 탭 Model 옆 `LLM 테스트 · 정상 / 활성` 카드는 정상 수/활성 수, 모델별 결과, 마지막 완료 및 다음 검사 시각을 표시합니다. 상태는 15초마다 갱신되고 검사 중과 조회 실패를 구분합니다. 활성 모델이 없으면 0 / 0입니다. `/api/model-health` 및 `/api/status`의 `model_health`에서도 조회할 수 있습니다.

브라우저와 무관하게 서버 백그라운드에서 순차 검사하며 중복 실행하지 않습니다. 결과는 메모리에 보관되어 재시작 시 초기화됩니다. 대화 이력이나 사용자 처리 건수에는 포함하지 않습니다. 실제 추론이므로 Ollama 자원을 사용하고 기본 모델 유지 시간에 영향을 줄 수 있습니다. 적용에는 서비스 재시작이 필요합니다.
