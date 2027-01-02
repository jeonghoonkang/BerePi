# LLM Routing

외부에서 들어오는 prompt 요청을 여러 LLM 서버 중 하나로 전달하고, 받은 결과를 요청한 클라이언트로 되돌려주는 라우팅 서버입니다.
Ollama, OpenAI 호환 API, vLLM을 지원합니다.

## 설치 및 Gemma4 모델 설정

처음 설치할 때는 [설치 안내 — install.md](install.md)를 순서대로 진행하세요.
Ubuntu/macOS 준비, Python 가상환경, Ollama와 Gemma4 설치, 원격 모델 연결,
systemd 자동 실행, PDF 처리와 문제 해결 방법을 설명합니다.

라우터는 모델 요청을 중계합니다. 모델 다운로드와 추론은 별도 Ollama/Gemma/vLLM 서버에서 실행합니다.
라우터 컴퓨터에 GPU가 없어도 원격 GPU 서버에 연결할 수 있습니다.

| 구성 요소 | 기본 포트 | 역할 |
| --- | --- | --- |
| LLM Routing | `4004` | 관리 화면·프롬프트 API·대상 선택 |
| Ollama | `11434` | Gemma4 등 모델 저장·추론 |
| 저장소의 Gemma4 웹/API 서버 (선택) | `8082` | Ollama 앞의 인증·큐·Telegram 연동 |

### 라우터 빠른 설치

아래 명령은 Bash 기준입니다. Python 3.10 이상이 필요합니다. Ubuntu에서는 먼저
`sudo apt install git curl python3 python3-venv python3-pip poppler-utils`를 실행합니다.
이미 저장소가 있다면 clone을 생략하고 실제 `llm_routing` 폴더로 이동하세요.

```bash
git clone https://github.com/jeonghoonkang/BerePi.git
cd BerePi/apps/deeplearning/LLM/llm_routing
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -c 'import getpass; from pathlib import Path; Path("admin_password.conf").write_text(getpass.getpass("라우터 관리 비밀번호: ") + "\n")'
chmod 600 admin_password.conf
LLM_ROUTING_HOST=127.0.0.1 bash start.sh
tail -n 50 logs/server.log
```

터미널에서 `bash run.sh` 또는 `bash start.sh`로 서버를 시작하면 접속 주소 아래에 사이트 접속 암호가 평문으로 표시됩니다. 암호가 여러 개면 첫 번째만 표시합니다. 표준 출력을 파일이나 파이프로 보내면 암호를 표시하지 않으며 `logs/server.log`에도 기록하지 않습니다. 화면 공유 중에는 주의하세요.


비밀번호 설정 명령은 최초 설치용이며 기존 파일이 있다면 내용을 바꿉니다.
로컬 접속 주소는 `http://127.0.0.1:4004`입니다. SSH 접속 중이라면 서버의 loopback 주소는
현재 PC의 주소와 다르므로 [SSH 터널·LAN 접속](install.md#4-관리-화면-접속)을 참고하세요.

### Gemma4 준비 및 라우터 등록

**모델을 실행할 컴퓨터**에 [Ollama](https://docs.ollama.com/quickstart)를 설치하고 실행한 후:

```bash
ollama pull gemma4:31b
ollama list
curl -fsS http://127.0.0.1:11434/api/tags
```

리소스가 제한된 장비에서는 `gemma4:e2b`처럼 더 작은 태그를 선택할 수 있습니다.
다운로드할 모델은 [공식 Gemma4 모델 목록](https://ollama.com/library/gemma4)에서 확인하고,
실제 RAM·VRAM과 컨텍스트 길이에 맞게 선택하세요. 라우터에 적는 모델명은 `ollama list`와 일치해야 합니다.

관리 화면의 **LLM 리스트**에서 다음 내용을 입력하고 **모델 조회 → 모델 선택 → 저장**합니다.

| 항목 | 같은 컴퓨터의 Ollama | 별도 Gemma4 웹/API 서버 |
| --- | --- | --- |
| 이름 | `Local Gemma4` | `Remote Gemma4` |
| IP/호스트 | `127.0.0.1` | 라우터에서 접속 가능한 모델 서버 주소 |
| PORT | `11434` | `8082` 또는 실제 서비스 포트 |
| Backend Type | `ollama` | `ollama` |
| 모델 | `gemma4:31b` 또는 실제 설치 태그 | 해당 서버가 제공하는 모델명 |
| 접근 ID / PASS | 기본 로컬 Ollama는 빈칸 | 모델 서버의 `api_key.conf` 사용자·비밀번호 |
| 활성화 | 켬 | 켬 |

다른 컴퓨터의 Ollama에 직접 연결한다면 `127.0.0.1` 대신 그 모델 서버의 주소를 사용합니다.
원격 리스닝·연결 확인과 기존 Gemma 서버 설치는 [install.md](install.md)에 설명되어 있습니다.
Qwen·Llama 등도 모델 서버에 먼저 설치하고 같은 방식으로 등록합니다.
**프롬프트 테스트**에서 대상 서버와 모델을 선택하고 `한국어로 한 문장 인사해 주세요`를 전송해 확인하세요.

### 실행 중 접속 설정 변경

로그인 후 화면 상단 **접속 설정**에서 변경 대상을 선택합니다. 현재 사이트의 첫 번째 메인 암호로 확인하고 새 암호를 두 번 입력합니다. 새 암호는 앞뒤 공백 없이 12~128자이며 사이트와 중계 계정은 서로 다르게 설정합니다. 저장 즉시 적용됩니다.

- **사이트 접속 메인 암호**를 변경하면 모든 웹 세션이 종료됩니다. 새 암호로 로그인하고 이전 암호를 사용하던 API 클라이언트도 갱신하세요. 파일의 두 번째 줄 이후 보조 암호는 유지합니다. 환경변수 `LLM_ROUTING_ADMIN_PASSWORD`가 지정돼 있으면 메인 암호는 해당 환경에서 변경하세요.
- **Multi-connect 전용 ID 및 암호**는 연결을 받는 서버에서 설정합니다. 전용 ID는 콜론을 제외한 1~64자입니다. 저장하면 이 서버로 들어오는 Multi-connect 요청에는 전용 계정만 허용합니다. 전용 계정은 모델 조회, 직접 연결된 GPU 상태 조회와 중계 실행에 사용하며 관리자 로그인은 허용하지 않습니다. 전용 계정 설정 전에는 기존 메인 암호 방식이 유지됩니다.
- 양쪽 라우터를 업데이트하고, 연결을 보내는 쪽의 **LLM 리스트 → 편집**에서 접근 ID와 PASS를 갱신한 뒤 모델 조회와 저장을 실행하세요. 계정 변경 시 연결된 각 클라이언트에서 반복합니다.
- 웹에서 변경한 메인 암호와 전용 암호는 각각 `admin_password.conf`와 대상 설정 파일 옆 `relay_credentials.json`에 솔트를 포함한 해시로 저장합니다. 웹에서 변경한 사이트 암호는 시작 로그에 표시되지 않습니다. 연결을 보내는 서버의 `llm_targets.json`에는 재인증에 필요한 암호가 평문으로 저장되므로 파일과 백업 접근을 제한하고 SSH 터널 등 암호화된 연결을 사용하세요.

### 두 머신의 LLM Routing 연결 (Multi-connect)

2번 머신의 **LLM 리스트**에 1번 라우터 한 대만 등록할 수 있습니다. 1번 라우터는 기존 GPU 서버 목록과 우선순위를 사용하며, 기존 클라이언트의 요청도 계속 받습니다.

```text
웹 / Telegram / API → 2번 라우터 ─┐
                                ├→ 1번 라우터 → Ollama / Gemma / vLLM
기존 클라이언트 ─────────────────┘
```

1. 1번에서 실제 모델 서버를 등록하고 **프롬프트 테스트**로 응답을 확인합니다. 2번에서 1번의 라우터 포트로 접속할 수 있어야 합니다. 1번이 로컬 주소에만 바인딩되어 있다면 [LAN 접속 또는 SSH 터널](install.md#4-관리-화면-접속)을 사용하세요.
2. 2번의 **LLM 리스트 → 신규 입력**에서 아래와 같이 등록합니다.

| 항목 | 2번에 입력할 값 |
| --- | --- |
| 종류 | `LLM Routing (Multi-connect)` (`api_type`은 `llm_routing`) |
| 이름 | 예를 들어 `1번 라우터` |
| IP 주소 | 1번의 호스트 또는 IP만 입력 (예시 `192.168.1.10`) |
| PORT | 1번의 라우터 포트 (기본 `4004`) |
| 접근 ID / PASS | 1번의 전용 ID와 암호. 미설정 서버에서는 ID를 비우고 메인 암호 입력 |
| 모델 | 빈칸 또는 `auto`로 두면 1번에서 자동 선택 |

3. **모델 조회 → 저장**을 누릅니다. 모든 요청을 1번으로 보내려면 2번에서는 이 항목만 **사용**으로 둡니다. **프롬프트 테스트**에서 짧은 질문을 보내 실제 모델명과 원격 실행 대상을 확인합니다.

2번은 1번의 `/api/status`에서 사용 가능한 서버를 확인하고 `/api/generate`로 요청을 보냅니다. HTTP로 1번의 암호와 프롬프트가 전달되므로 신뢰할 수 있는 내부망이나 SSH 터널을 사용하세요. 2번의 사용자 ID와 API 번호는 1번으로 보내지 않습니다. 기억 명령은 2번에서 처리하고, 답변에 필요한 기억 문맥과 첨부 내용은 프롬프트에 포함될 수 있습니다. 두 머신의 DB는 독립적입니다. 같은 Telegram 봇은 한 머신에서만 수신하세요.

기존 상세 상태 API에 `metrics`와 `dispatch_eligible`이 있는 1번도 자동 선택으로 연결할 수 있습니다. 양쪽을 업데이트하면 중계 요청을 받은 1번은 직접 연결된 모델 서버만 사용하며, 지정한 모델이 등록된 서버를 우선합니다. 자기 자신이나 다른 라우터로 재중계하지 않습니다. 1번이 중단되면 2번에 등록한 유일한 대상도 사용할 수 없습니다.

#### 2번에서 1번의 GPU 서버 목록과 연결 상태 확인

2번 웹의 **LLM 리스트 → 원격 GPU 서버 연결 상태**에서 **Multi-connect 라우터**로 1번을 선택하세요. 이 영역은 2번에서 사용 중인 Multi-connect 항목이 있을 때 표시됩니다.

- **전체 서버**는 1번에 직접 등록한 서버를 사용 중지 항목까지 표시합니다. **GPU 서버**에서 개별 항목을 선택하면 해당 서버만 보입니다. 이 선택은 조회용이며 프롬프트를 보낼 대상은 바뀌지 않습니다.
- **상태 새로고침**을 누르면 1번의 상세 상태를 다시 가져옵니다. API 번호, 주소, 모델, GPU, 연결 상태와 마지막 확인 시각(KST)을 표시합니다. 1번의 상태 확인 주기 안에는 같은 결과가 표시될 수 있습니다. 연결 정상은 모델 서버의 응답 상태이며 실제 추론이나 GPU 사용 여부를 검사하지 않습니다.
- 2번은 저장된 암호로 1번의 `/api/status`를 조회합니다. 1번에서 로그인한 사용자의 상세 응답으로 `targets`와 `metrics`를 제공하면 1번을 업데이트하거나 GPU 서버를 2번에 다시 등록할 필요가 없습니다.

## 기능

- **선택한 분류 이름 변경**: 분류 필터에서 기존 이름을 선택하고 새 이름을 입력하면 현재 기억 ID 범위의 해당 TXT 메모를 모든 페이지에서 찾아 반영합니다. 유형 필터와 관계없이 삭제 예정 항목도 포함하며 원문·기억 ID·등록 시각·삭제 예정 표시는 유지합니다. 전체 기억 ID를 조회 중이면 여러 사용자에 적용될 수 있으므로 확인창의 기억 ID 범위·건수를 확인하세요. 기존 새 분류가 있으면 병합 안내를 표시합니다. 상위 이름 `업무`를 `회사`로 바꾸면 `업무/출장`도 `회사/출장`으로 함께 변경합니다. 분류 경로 단위로 일치시키므로 `업무외` 등은 변경하지 않습니다. 두 단계 분류를 선택하면 해당 경로만 변경합니다. 하위 분류가 있는데 상위를 두 단계 이름으로 바꿔 세 단계가 되는 변경은 사전에 거절합니다. 사진 OCR·미분류는 대상에서 제외합니다. 확인 이후 메모나 대상 분류가 바뀌면 다시 확인해야 합니다. 오류가 나면 이미 반영된 항목이 있을 수 있으므로 새로고침 후 남은 분류를 확인하세요.

- 기억 목록에서 현재 페이지의 TXT 여러 건을 체크한 뒤 **선택한 TXT 분류 변경**을 누르면 기존 분류·새 분류·미분류를 선택할 수 있습니다. **선택한 TXT에 적용**에서 건수와 분류를 확인한 뒤 각 항목의 분류만 변경합니다. 원문·기억 ID·등록 시각·삭제 예정 표시는 유지하며, OCR이 함께 선택되어 있으면 진행하지 않습니다. 다른 페이지의 항목은 포함하지 않습니다. 처리 중 충돌·오류가 나면 완료 건수를 표시하고 중단하며 이미 변경한 항목은 유지됩니다. 현재 분류 필터에서 제외되는 항목은 새로고침 후 목록에서 사라집니다.

### 텍스트 기억의 한 단계·두 단계 분류

텔레그램 또는 프롬프트 테스트에서 다음처럼 저장합니다.

```text
기억해 분류 논문 메타데이터 기반 검색 방법 비교
기억해 분류 업무/출장 오사카호텔 지급신청
기억해 분류 업무/보고서 금요일까지 결과보고서 제출
기억해 분류 개인/건강 정기검진 예약
기억해 보고서 제출
```

분류 문법은 **`기억해 분류 논문 내용`**(한 단계) 또는 **`기억해 분류 업무/출장 내용`**(두 단계)입니다. 각 이름은 공백 없이
1~64자로 입력하며 `/`는 두 단계 사이에 한 번만 사용합니다. 세 단계 이상은 지원하지 않습니다. `.`·`..` 및 역슬래시는
분류명으로 사용할 수 없습니다. `미분류`는 예약된 이름이며, 분류 없는 저장은 기존 `기억해 내용` 명령을 사용하세요. 이름 뒤의 메모 내용은 여러 줄도 가능합니다.
분류는 원문과 별도의 메타데이터에 저장되고, 새 분류는 첫 메모 저장 시 자동으로 나타납니다.
기존 메모는 수정·이동하지 않으며 **미분류**로 표시합니다. 분류 없이 저장하려면
`기억해 보고서 제출`처럼 입력하세요. `기억해 분류`로 시작하는 명령은 분류 문법으로 해석합니다.

웹 **기억 → 분류**에서 전체 분류, 미분류 또는 `업무/출장` 등의 경로를 선택하세요.
상위 분류는 하위 분류의 메모만 있어도 선택지에 나타나며 상위 선택 시 하위 경로까지 조회합니다. 기억 ID·유형·분류 필터를 함께 적용하며 페이지 수와 건수는 선택한 분류를 기준으로 계산합니다.
분류 선택지는 현재 기억 ID·유형 범위의 분류와 건수를 보여줍니다. 삭제 예정 일괄 삭제도
선택한 분류 안에서만 실행됩니다(상위 분류를 선택하면 하위 포함). 원본DB 조회·요약 버튼과 텔레그램 기억 조회·아침 알림은
기존처럼 해당 기억 ID의 전체 내용을 대상으로 하며, 분류 이름 일괄 변경은 **선택한 분류 이름 변경** 버튼을 사용하고, 개별 TXT 메모는 항목의 **수정** 버튼에서 분류를 변경할 수 있습니다.

- 기억 관리의 **원본DB 기억내용 보기**는 관리할 기억 ID의 저장 원문을 LLM 호출 없이 별도 출력창에 표시합니다. **기억내용 요약**은 기존 LLM 요약 경로를 호출하고 다른 출력창에 결과를 표시합니다. 두 출력창에는 조회한 기억 ID를 함께 보여주며, 원본은 Markdown/HTML로 해석하지 않고 그대로 표시합니다.

- 기억 목록의 TXT 항목에서 **수정**을 누르면 여러 줄 편집창과 저장·취소 버튼과 분류 선택창이 나타납니다. 기존 분류를 선택하거나 **새 분류 입력**에서 `논문` 또는 `업무/출장`처럼 새 경로를 입력할 수 있고, **미분류**로 변경할 수도 있습니다. 저장 시 기존 기억 ID·등록 시각·삭제 예정 표시는 유지하고 원문과 선택한 분류를 함께 변경합니다. 현재 분류 필터와 다른 분류로 옮기면 저장 후 목록에서 제외됩니다. 빈 내용, 보관 한도 초과, 편집 중 다른 요청이 바꾼 내용의 덮어쓰기는 거절합니다. 수정된 할 일은 이후 조회·아침 알림에도 반영됩니다. 사진 OCR 항목 편집은 지원하지 않습니다.

- 기억 목록의 **선택한 TXT·OCR 삭제전 표시**는 선택한 현재 페이지 항목을 삭제 예정으로 저장하고 회색 배경·취소선으로 표시합니다. 표시만으로 원문이나 OCR 파일을 삭제하지 않으며, 기억 조회·알림에도 실제 삭제 전까지 남아 있습니다. 유형의 **삭제 예정**으로 모아볼 수 있습니다.
- **삭제 예정 내용 삭제**는 확인 후 현재 기억 ID·유형 필터에 해당하는 삭제 예정 항목을 모든 페이지에서 삭제합니다. 전체 기억 조회에서는 여러 기억 ID가 포함될 수 있습니다. TXT 기억은 삭제하며 사진 기억은 원본을 유지한 채 OCR 내용·TXT만 삭제합니다. 기존 **선택한 TXT·OCR 삭제**는 즉시 선택 삭제 기능으로 유지됩니다.

### 매일 할 일 알림 (기본 오전 7시)

텔레그램에서 `명령어` 또는 `/help`를 입력하면 질문·OCR·기억·사진·파일 선택·아침 알림 명령 목록을 보여줍니다. 그룹에서는 `@봇이름 명령어`처럼 멘션하거나 봇 메시지에 답장하세요. 목록 조회에는 LLM을 호출하지 않습니다.

텔레그램 허용 사용자로 등록하고 수신 기능을 시작한 다음, 봇과의 **개인 채팅**에서 사용합니다.

```text
기억해 보고서 제출
아침알림 켜기
아침알림 상태
아침알림 끄기
```

- 웹의 **텔레그램 → 매일 할 일 알림 시각 (KST)**에서 시각을 정하고 **저장·적용**을 누르세요. 기본은 **07:00**, 입력 범위는 **00:00~23:59**입니다. 설정은 서버에 저장되고 재시작 후에도 유지되며, 알림을 신청한 모든 개인 채팅에 공통 적용됩니다. 알림은 매일 설정 시각(KST, UTC+9)에 신청한 개인 채팅으로 전송합니다. 해당 봇·사용자·채팅의 `기억해` 할 일만 포함하고 사진 OCR 기억이나 다른 사용자의 기억은 제외합니다. 별도 LLM 호출 없이 원문 목록을 보내며 할 일이 없으면 없다고 알립니다. 날짜별 할 일 자동 판별이나 완료 처리는 하지 않습니다.
- 설정 시각 이후 신청하면 다음 날부터 알립니다. 설정 시각 전에 신청하면 당일부터 알립니다. 그룹·토픽에서는 신청할 수 없습니다. 설정과 마지막 예약 날짜는 봇별 Telegram 상태 파일에 저장합니다.
- 라우터와 Telegram 수신 기능이 계속 실행 중이어야 합니다. 처리 중인 요청이 있으면 지연될 수 있고, 설정 시각 이후 재시작하면 그날 아직 예약하지 않은 알림을 한 번 보충합니다. 과거 날짜 알림을 몰아서 보내지는 않습니다.
- 시각을 변경해도 당일 이미 예약·발송한 알림은 다시 보내지 않습니다. 아직 예약하지 않았고 새 시각이 이미 지났으면 다음 수신 주기에 당일 알림을 보충합니다. 전송 대기 중인 기존 알림은 취소하지 않습니다.
- 전송 대기 내용을 디스크에 저장하여 재시작 후 재시도하고 같은 날짜를 다시 예약하지 않습니다. Telegram 전송 성공 직후 디스크 기록 전에 프로세스가 중단되거나 통신 결과를 잃으면 중복 수신 가능성은 있습니다. 허용 사용자·채팅에서 제외하면 전송하지 않습니다.
- 여러 라우터에서 같은 봇을 동시에 수신하지 마세요. 예약한 서버 한 곳에서 해당 봇을 실행하세요. 실제 알림은 배포 후 개인 채팅에서 `아침알림 켜기`를 보내야 활성화됩니다.

- 우측 상단 **재시작** 버튼은 `git pull --ff-only` 후 서버를 정상 종료하고 `bash run.sh`로 다시 실행합니다. 업데이트 실패 시 기존 서버를 유지하고 오류를 표시합니다.
- **텔레그램** 탭에서 봇 토큰·허용 사용자·라우팅 대상을 설정하고 텍스트 프롬프트를 수신해 LLM 응답을 회신합니다. 연결 확인, 수신 시작·중지, 상태 조회를 지원합니다. 아래 "라우터 내장 텔레그램"을 참고하세요.
- `기억해 내일 보고서 제출`로 할 일을 영구 저장하고, `기억내용`으로 LLM 요약을 받습니다. `기억킬 보고서`는 삭제 대상을 보여주고 사용자 확인 후 삭제합니다. 일반 질문에는 같은 기억 ID의 최근 기억을 시스템 메시지로 전달합니다. 아래의 "명시적 할 일 기억"을 참고하세요.
- 프롬프트 테스트에서 PDF·HWPX·이미지·UTF-8 텍스트 파일을 첨부할 수 있습니다. JPG/JPEG·PNG·GIF에 `이 문서를 요약해 주세요`처럼 현재 요청에 `문서`를 입력하면 문서 읽기·요약 모드로 처리합니다. 그 외 이미지는 일반 사진 입력입니다. 클립보드 이미지 붙여넣기·미리보기·개별 삭제·전체 삭제도 지원합니다.
- 첨부는 최대 10개·합계 20 MiB입니다. PNG/JPEG/WebP/GIF 이미지는 비전 지원 Ollama/OpenAI/vLLM 모델에 전달하고, 텍스트 파일은 이름과 함께 현재 프롬프트에 포함합니다. 전송과 전체 모델 비교 모두 적용되며, 히스토리를 켜도 현재 이미지가 유지됩니다. 이미지 미지원 모델은 처리에 실패할 수 있습니다. 현재 Bedrock/Google AI Studio 연결은 이미지 요청을 명시적인 오류로 처리합니다.
- 첨부 원본과 파일 내용은 웹 UI의 대화 히스토리 저장에서 제외하며, 후속 요청에 필요하면 다시 첨부해야 합니다. 첨부는 삭제할 때까지 다음 전송에도 포함됩니다. 모델 서버 자체 로그·저장 정책은 별도로 적용됩니다.
- 웹 UI에서 LLM 리스트 관리: IP 주소, PORT, 모델 이름, GPU 정보, GPU 종류, 접근 ID, PASS
- 각 LLM 상태 표시: GPU 정보, uptime, 처리 prompt 수, queue 상태, pending queue 수, 평균 응답시간
- 서비스 탭: 접속한 prompt 클라이언트 수, 클라이언트별 요청 prompt 수, 초당 질의 수
- 로컬머신 탭: 현재 시스템 CPU 상태, GPU 상태, 접근 로그
- 프롬프트 테스트 탭: 단일 대상 테스트와 활성화된 전체 LLM 대상의 동일 prompt 응답/소요 시간 비교
- API 라우팅: `POST /api/generate` 요청을 Ollama, OpenAI API, vLLM OpenAI 호환 서버로 전달

## PDF·HWPX 및 이미지 문서 처리 (Telegram 등 외부 클라이언트)

`POST /api/generate`의 `files` 입력을 라우터에서 모델 입력으로 변환합니다.
PDF는 서버의 Poppler `pdfinfo`·`pdftotext`로 기존 텍스트를 추출하므로 OCR을 거절해도
원래 요청과 문서 내용을 Ollama/OpenAI/vLLM 및 텍스트 클라우드 모델에 함께 전달합니다.
Ubuntu 서버에서는 `sudo apt install poppler-utils`로 설치합니다.

```json
{"prompt":"첨부 문서 요약해 주세요", "ocr_reply":"아니요",
 "files":[{"name":"document.pdf", "content_base64":"PDF 파일의 Base64"}]}
```

파일의 실제 시그니처를 기준으로 PDF·HWPX·PNG/JPEG/GIF/WebP·UTF-8 텍스트를 구분합니다.
HWPX는 ZIP 내부 `mimetype`과 `Contents/section*.xml`을 검사하고 섹션 번호 순서로
본문·표의 텍스트를 추출합니다. 별도 한컴 프로그램은 필요하지 않습니다.
HWP 바이너리(`.hwp`)는 HWPX로 변환해야 합니다. 그림·서식·병합 셀의 시각적 재현은 지원하지 않습니다.
PDF 원본이나 일반 바이너리의 Base64를 텍스트 모델에 문서 대신 전달하지 않습니다.
`files`는 최대 10개, 원본 파일 바이트 합계 20 MiB까지 허용합니다.
PDF가 20페이지를 넘으면 라우터가 최대 20페이지 구간으로 자동 분할해 순서대로 처리하고,
구간별 중간 요약을 합쳐 문서 전체의 최종 요약을 반환합니다. 예를 들어 45페이지는
1–20, 21–40, 41–45페이지의 세 구간을 처리한 뒤 전체 요약을 한 번 더 생성합니다.
여러 PDF를 첨부하면 모든 PDF와 다른 첨부의 참고 내용도 함께 종합합니다.
중간 요약이 길면 단계적으로 압축하며, 일부 구간만 성공한 결과를 전체 요약으로 반환하지 않습니다.
응답에는 처리 페이지·구간 수와 `pdf_summary` 메타데이터를 포함합니다.
추출 텍스트 한도는 구간당 UTF-8 120,000바이트이며 초과 구간은 페이지 단위로 더 작게 나눕니다.
한 페이지가 한도를 넘거나 도구·모델 처리에 실패하면 해당 파일과 페이지 범위를 오류에 표시합니다.
분할 요청과 최종 통합은 기존 라우팅·큐·모델 선택을 사용하며, 요청 제한 시간은 각 호출에 적용됩니다.
페이지가 많을수록 여러 차례 모델을 호출하므로 전체 처리에는 더 오래 걸릴 수 있습니다.
이미지는 기존 `images` 경로를 사용하므로 비전 모델이 필요합니다.
PDF에 텍스트가 없으면 `pdftoppm`으로 페이지 이미지를 만들어 문서 처리 지시와 함께 전달합니다.
스캔 PDF와 이미지 문서에는 비전 모델이 필요합니다. 변환 도구가 없으면 오류로 원인을 알립니다.
일부 페이지만 스캔된 PDF나 도표의 시각적 분석은 웹의 PDF 페이지 분석 또는 명시적 OCR 경로를 사용하세요.

| 첨부 | 처리 기준 | 요청 예 |
| --- | --- | --- |
| PDF | 파일 자체로 문서 인식 | `첨부 파일 요약해 주세요` |
| HWPX | 파일 자체로 문서 인식, 본문 텍스트 추출 | `회의록의 결정을 정리해 주세요` |
| JPG/JPEG·PNG·GIF | 현재 요청에 `문서`가 있을 때 문서 모드 | `이 문서에서 날짜와 금액을 읽어 주세요` |
| 일반 이미지 | `문서`가 없으면 기존 사진 입력 유지 | `사진을 설명해 주세요` |

파일명·이전 대화·첨부 텍스트의 `문서`라는 말로 이미지 문서 모드를 켜지 않습니다.
`문서가 아닙니다` 같은 부정 표현은 문서 모드에서 제외합니다.

Telegram 수신·회신과 파일·사진 업로드는 `llm_routing/telegram_bridge.py`가 처리합니다.
파일 설명에 원래 요청을 적어 보내면 라우터가 OCR 확인을 회신합니다.
`OCR 실행`은 이미지·PDF의 글자를 읽는 지시를 추가하고 PDF 페이지를 이미지로 변환합니다.
`아니오`(또는 `아니요`)와 60초 무응답은 OCR 지시 없이 원래 요청과 파일을 처리합니다.
OCR 거절도 PDF 텍스트 추출이나 기존 스캔 문서 읽기를 막지는 않습니다. 비전 모델이 필요한 경우가 있습니다.
`취소`는 해당 파일 요청을 취소합니다. OCR 확인 텍스트를 별도 LLM 질문으로 보내지 않습니다.
공통 문서 처리 구현은 `../server/document_support.py`입니다. 라우터와 Gemma 서버,
Telegram 봇을 업데이트할 때 이 공통 파일도 포함하고 각 프로세스를 재시작하세요.

검증: `python3 -m unittest test_attachment_inputs test_server_routing -q`.

## 프롬프트 테스트: 서버별 모델 선택과 이미지 전송

### 모델·GPU 연결 신호등

**프롬프트 테스트 / 이미지 OCR / 이미지 생성 / GCP 테스트**에 모델·GPU 연결 표시가
각각 있습니다. 초록색은 확인된 정상, 빨간색은 연결 실패, 회색은 확인 중·정보 미제공을
뜻합니다. 표시 옆에 마지막 확인 시각·다음 확인 시각·현재 확인 간격을 보여 줍니다.
신호등 버튼을 누르면 즉시 다시 확인합니다.

자동 선택에서는 모델 상태를 **전체 정상(초록) / 일부 정상(11/12, 노랑) /
전체 실패(빨강)**로 구분합니다. 일부 정상은 사용 가능한 후보가 있다는 뜻이며,
나머지 후보의 실패를 전체 서버 연결 실패로 표시하지 않습니다.
GPU도 정상·실패·미확인 개수를 별도로 표시합니다. **미확인은 회색**이며 연결 실패와
다릅니다. 일부 GPU만 정상이면 노란색으로 정상 비율과 실패·미확인 개수를 보여 줍니다.
모델 전체 정상이어도 GPU 정보가 부족하면 GPU 표시는 미확인일 수 있습니다.

- 처음에는 즉시 확인하고 이후 기본 5초마다 검사합니다.
- 현재 간격에서 5회 연속 정상이면 성공 횟수를 초기화하고 간격을 두 배로 늘립니다.
  정상 유지 시 `5초 → 10초 → 20초 → 40초 → …`입니다.
- 실패·시간 초과·로컬 GPU 미확인은 5초 간격과 연속 정상 0회로 즉시 복귀합니다.
- 서버·모델 선택을 변경하거나 수동 확인하면 해당 상태를 초기화하고 즉시 검사합니다.
  네 탭은 각각 독립된 간격을 사용하며, 주기적인 화면 갱신이 간격을 초기화하지 않습니다.
- 검사가 진행 중일 때 같은 모니터의 다음 검사를 겹쳐 실행하지 않습니다.

실제 프롬프트 생성이나 GPU 모델 적재를 유발하지 않는 상태 조회입니다.
Ollama는 `/api/tags`로 선택 모델 존재를, `/api/ps`의 `size_vram` 또는 서버가 제공하는
GPU 장치 목록으로 GPU 연결을 확인합니다. 모델 미적재·GPU 정보 미제공은 회색으로
표시하며 GPU가 있다고 추정해 초록색을 켜지 않습니다. CPU 적재가 확인되면 빨간색입니다.
OpenAI/vLLM도 모델 목록과 서버가 제공하는 실제 GPU 정보만 사용합니다.
GPU 정보를 제공하지 않는 서버는 모델 표시만 초록색일 수 있습니다.

FLUX는 모델 캐시 준비와 Metal GPU 사용 가능 여부를 조회합니다. 적용하려면 FLUX도
업데이트·재시작하세요. GCP는 생성 요청 대신 인증된 모델 메타데이터 GET으로 확인하며,
실제 GPU 장치 정보는 API에서 제공하지 않으므로 **클라우드 관리**로 표시합니다.
GCP는 모델 API가 정상이면 연속 정상 검사로 취급하며 하드웨어 상태를 보장하지 않습니다.

UI의 일반 상태 갱신은 `/api/status?probe=0`으로 캐시 상태만 읽으므로 10초 화면 갱신이
위 확인 간격을 우회하지 않습니다. 기존 `/api/status`의 직접 호출 동작은 유지합니다.
상태 확인 API는 로그인 세션이 필요한 `POST /api/connection-status`이며 서버 저장 인증을
사용합니다. 배포 시 `server_routing.py`와 `connection_monitor.js`, `connection_status.py`를
함께 업데이트하세요.

### 회신의 이미지·영상·Mermaid 미리보기

프롬프트 테스트 회신은 Markdown 본문과 함께 다음 형식을 표시합니다.

- 이미지: `![설명](https://example.com/result.jpg)` 또는 이미지 파일의 직접 URL.
  PNG/JPEG/WebP/GIF/AVIF URL, PNG/JPEG/WebP/GIF의 base64 data URL을 지원합니다.
- 영상: `[영상](https://example.com/result.mp4)` 또는 MP4/WebM/OGV/OGG/MOV 직접 URL.
  재생 버튼을 누르면 재생하며, 실제 재생 가능 여부는 브라우저의 코덱 지원에 따릅니다.
- 도표: `mermaid` 언어를 지정한 코드 블록. 예:

  ````text
  ```mermaid
  flowchart LR
    A[입력] --> B[모델 처리] --> C[회신]
  ```
  ````

**미리보기 / Markdown / 복사** 전환과 원본 JSON 응답은 유지됩니다.
Mermaid는 로컬에 포함한 12.4.1 번들을 필요할 때 불러오며 CDN 접속이 필요 없습니다.
문법 오류나 로딩 실패 시 원문을 남깁니다. 모델이 반환한 임의 HTML은 실행하지 않습니다.
도표는 [Mermaid의 strict 설정](https://mermaid.js.org/config/schema-docs/config.html#securitylevel)으로 렌더링합니다.
미디어 URL은 브라우저에서 접근 가능해야 하고 HTTPS 화면에서는 HTTPS URL을 사용하는 것이 좋습니다.
LLM이 URL이나 Mermaid 코드만 반환해도 표시할 수 있지만, 이 기능 자체가 일반 텍스트 모델에
이미지·영상 생성 기능을 추가하지는 않습니다.

배포 시 `response_renderer.js`와 `vendor/mermaid/`도 함께 복사하세요.
추가 검증: `node --test test_response_renderer.js`.

검증: `node --test test_connection_monitor.js test_prompt_model_ui.js` 및
`python3 -m unittest test_connection_status test_server_routing test_image_generation cloud_gcp.test_client -q`.

### 서버별 모델 선택과 이미지 첨부

1. **프롬프트 테스트**에서 대상 서버를 선택하면 해당 서버의 모델 목록을 자동 조회합니다.
2. **사용할 모델**에서 이번 요청에 사용할 모델을 선택합니다. 마지막 선택은 브라우저에
   서버별로 기억되며, LLM 리스트에 등록한 기본 모델 설정은 변경하지 않습니다.
3. 프롬프트를 입력하고 필요하면 캡처 이미지를 Cmd+V/Ctrl+V로 붙여넣거나
   **클립보드 이미지 가져오기** 또는 파일 선택으로 첨부한 뒤 **전송**을 누릅니다.
   예: 이미지를 붙여넣고 `이 사진의 장면을 설명하고 보이는 글자를 읽어 주세요.` 입력.

텍스트 프롬프트와 첨부 이미지, 선택한 모델을 하나의 요청으로 전달합니다.
이미지만 첨부하고 프롬프트를 비우면 `첨부 이미지를 설명해 주세요.`를 사용합니다.
이미지를 읽으려면 비전 지원 모델을 선택해야 하며, 모델 목록 조회 자체는 비전 지원을
검증하지 않습니다. 이미지 첨부는 삭제하기 전까지 다음 전송에도 포함됩니다.

모델 다운로드 후에는 **모델 목록 새로고침**을 누르세요. 조회 중이거나 실패한 경우
단일 전송을 진행하지 않으며, 서버를 바꾸면 이전 서버의 모델 선택을 제거합니다.
주기적인 상태 갱신은 현재 선택한 모델을 초기화하지 않습니다.
**자동 선택**은 라우터가 선택한 서버의 등록 모델을 사용하고,
Google AI Studio는 별도 설정에 등록된 모델을 사용합니다.
**전체 모델 비교**는 기존처럼 각 대상의 등록 모델로 비교하며,
이번에 고른 단일 서버용 모델은 다른 대상에 적용하지 않습니다.

MacBook 64GB의 Qwen 서버를 사용할 때는 해당 서버를 선택하고
`qwen3.8:27b-q4_K_M`을 고릅니다. 모델 조회가 실패하면
[Qwen 실행 및 연결 오류 확인](../server/Qwen38-flashnext/README.md)을 참고하세요.

검증 명령 (`llm_routing` 디렉토리에서 실행, UI 동작 테스트는 Node.js 필요):

```bash
python3 -m unittest test_server_routing -q
node --test test_prompt_model_ui.js
```

## 이미지 생성 / JPG 다운로드

MacBook Pro 64GB에서 Qwen과 FLUX를 함께 쓰려면
[통합 실행 안내](../server/Qwen38-flashnext/README.md)를 따라
`run_mac_with_flux.sh 26000 26010 --setup`을 최초 실행합니다.
Qwen이 이미 실행 중이면 `run_flux_mac.sh 26010 --setup`으로 FLUX만 시작할 수 있습니다.
이후 실행에는 `--setup`을 생략합니다.

라우터를 재시작하고 **이미지 생성** 탭에서 Mac 서버 IP·FLUX 포트(기본 `26010`)와
Mac의 `flux_api_key.conf` 내용을 입력하여 **연결 저장 및 확인**을 누릅니다.
등록된 Qwen 서버를 선택한 뒤 **주소 적용**으로 IP를 가져올 수도 있습니다.
그림 설명·해상도·선택적 seed를 입력하고 **이미지 생성**을 누르면 완료 후 미리보기와
**JPG 다운로드** 링크가 표시됩니다. 초기 해상도는 512×512이며 최대 1024×1024입니다.
FLUX 서버 시작 시 필요한 모델을 다운로드하며 진행률은 해당 Mac의 CLI에 표시됩니다.
`FLUX API ready`를 확인한 후 연결하세요. 생성 시 모델 적재에도 시간이 필요하며,
**최근 생성 확인**으로 브라우저
새로고침 후 마지막 작업 상태를 다시 조회할 수 있습니다.

이 기능은 텍스트 모델 자동 라우팅과 별도이며, Qwen 프롬프트 테스트에 “그려 줘”라고
입력하는 것만으로 이미지 생성 요청으로 바뀌지는 않습니다.
첫 요청은 텍스트로 새 그림을 만들고, 이후 요청은 이전 결과 JPG를 기준으로 편집할 수 있습니다.

### 이전 그림·프롬프트로 여러 턴 이어가기

라우터와 Mac의 FLUX 서버를 모두 업데이트·재시작하고 브라우저를 새로고침하세요.
이미지 생성 연결 확인에서 **이전 그림 이어서 수정 지원**이 표시되는지 확인합니다.

1. 첫 프롬프트 `한옥 마당에 빨간 고양이를 그려 주세요.`를 입력하고 생성합니다.
2. 기본으로 켜진 **이전 생성 그림·프롬프트 이어서 사용**을 유지합니다.
3. 다음 프롬프트에 `고양이를 파란색으로 바꾸고 배경은 유지해 주세요.`를 입력합니다.
   직전 JPG와 이전 지시 문맥을 FLUX 편집 모드에 전달합니다.
4. 완료되면 새 그림이 다음 턴의 기준이 됩니다. 수정 지시를 계속 입력할 수 있습니다.

**그림 대화 이력**에서 각 턴의 프롬프트·그림·JPG 다운로드를 볼 수 있습니다.
**이 그림에서 이어하기**는 해당 턴을 기준으로 분기하고, **프롬프트 불러오기**는
해당 지시문을 입력칸에 복사하여 재사용·수정합니다. 체크를 끄면 기준 이미지 없이
새 그림을 생성합니다. **새 그림 대화 시작**은 현재 브라우저의 이력과 기준을 초기화하며
Mac에 저장된 결과 파일을 삭제하지 않습니다.

브라우저는 FLUX 서버 IP·포트별로 최근 30개 결과의 ID와 프롬프트를 기억합니다.
이미지 원본은 브라우저 저장소에 넣지 않고 인증된 라우터 URL로 표시합니다.
FLUX는 완료 결과의 프롬프트·부모 작업 ID·이력을 `<작업ID>.json`에 저장하므로
재시작 후에도 완료된 결과에서 이어갈 수 있습니다. 실행 중이던 작업은 재시작 후 복구하지 않습니다.

FLUX 자체가 대화 상태를 기억하는 방식은 아닙니다. 매 턴 이전 JPG와 최신 수정 지시를
명시적으로 전달하며, 이력은 최근 최대 8개·총 6000자로 제한하고 편집 프롬프트에는
최근 이전 지시 최대 1500자를 문맥으로 추가합니다. 최신 수정 지시를 우선합니다.
여러 번 편집하면 모델 특성상 원본의 세부 표현이 달라질 수 있습니다.

연결 설정은 `image_generation_settings.json`에 권한 `600`으로 저장합니다.
API 키는 브라우저로 다시 반환하지 않으며 저장 후 입력칸은 비웁니다.
API 키는 최소 5자이며, Mac의 `flux_api_key.conf`와 동일한 값을 입력해야 합니다.
설정 파일은 Git에서 제외합니다. `LLM_ROUTING_IMAGE_CONFIG`로 저장 위치를 바꿀 수 있습니다.
이미지와 로그는 Mac의 `flux_outputs/`에 남고, 라우터는 인증된 세션을 통해 JPG를 중계합니다.
최대 작업 시간은 FLUX 서버 기준 30분이며 동시 생성 중 추가 요청은 거절됩니다.

API (라우터 로그인 세션 필요):

- `GET/POST /api/image-generation/settings`: 연결 조회/저장 (키는 반환하지 않음)
- `GET /api/image-generation/health`: FLUX API 연결 확인 (실제 모델 추론 검증은 별도)
- `POST /api/image-generation/jobs`: `prompt`, `width`, `height`, 선택적 `seed`, `parent_job_id`로 비동기 생성/편집
- `GET /api/image-generation/jobs/<id>`: 실행/완료/실패 상태
- `GET /api/image-generation/images/<id>.jpg`: 이미지 미리보기
- `GET /api/image-generation/images/<id>.jpg?download=1`: JPG 첨부 다운로드

검증: `python3 -m unittest test_image_generation test_server_routing -q` 및
`node --test test_prompt_model_ui.js`. JPG 변환 통합 테스트에는 Pillow가 필요하며
설치되지 않은 환경에서는 이미지 변환·편집 통합 테스트를 건너뜁니다. 통합 테스트는 모의 MFLUX와
실제 HTTP·JPG 변환을 사용하며 실제 모델 추론 성능 검증을 대신하지 않습니다.

## 실행

```bash
cd /Users/tinyos/devel_opment/BerePi/apps/deeplearning/LLM/llm_routing
chmod +x run.sh start.sh stop.sh pull_and_start.sh
./run.sh
```

백그라운드 실행:

```bash
./start.sh
./stop.sh
```

Git에서 현재 브랜치의 최신 코드를 fast-forward 방식으로 받은 뒤 백그라운드로
시작하려면 다음 스크립트를 사용합니다. `git pull`이 실패하면 서비스는 시작되지
않습니다.

```bash
./pull_and_start.sh
```

기본 포트는 `4004`입니다.

### curl로 모델 / GPU 개수와 상세 상태 조회

Bash, curl, Python 3.6 이상에서 실행합니다. 별도 Python 패키지는 필요 없습니다.

```bash
bash list_models_gpus.sh                         # http://127.0.0.1:4004
bash list_models_gpus.sh http://10.0.0.24:4004     # 원격 라우터 주소
bash list_models_gpus.sh http://10.0.0.24:4004 --json
```

등록·활성·배정 가능 대상 수, 사용 가능한 고유 모델명과 대상 ID, 명시적으로 선택된 GPU 목록과
개수를 출력합니다. 이어서 각 대상의 주소, 모델, API 종류, GPU 설정, 배정 가능 여부를 표시합니다.
상세 인증 응답에서는 GPU 정보, 상태, uptime, 처리·대기 큐 수, 누적 요청 수, 평균·최근 응답시간,
마지막 상태 확인 시각 및 오류도 출력합니다.

상세 정보는 라우터 비밀번호를 환경 변수로 전달하세요. 백엔드 Gemma 사용자 비밀번호와는 다릅니다.

```bash
read -r -s -p 'Routing password: ' LLM_ROUTING_PASSWORD
export LLM_ROUTING_PASSWORD
bash list_models_gpus.sh http://10.0.0.24:4004
unset LLM_ROUTING_PASSWORD
```

내부적으로 `curl /api/status`를 호출합니다. 인증 없는 응답은 공개 요약이므로 상세 항목이 제한되며,
잘못된 비밀번호도 서버 구현에 따라 공개 요약으로 응답합니다. 출력에 `공개 응답` 안내가 나오면 인증을
확인하세요. 비밀번호는 curl 인자가 아닌 표준입력 설정으로 전달하고, 대상의 인증정보 필드는 출력하지 않습니다.
`LLM_ROUTING_URL`로 기본 URL, `LLM_ROUTING_STATUS_TIMEOUT`으로 조회 제한 시간(기본 120초)을 지정할 수 있습니다.

집계 기준:

- 사용 가능은 서버의 `dispatch_eligible=true` 기준이며, 큐가 비어 있다는 뜻은 아닙니다.
- API 상태는 서버의 health 검사 주기에 따라 캐시될 수 있습니다. 미확인을 사용 가능으로 추정하지 않습니다.
- 모델 개수는 등록된 모델명의 중복을 제거한 수입니다. 백엔드의 모든 설치 모델 목록은 아닙니다.
- GPU는 배정 가능한 대상의 명시된 번호/UUID를 `host + GPU ID` 기준으로 중복 제거합니다.
  포트만 다른 동일 호스트의 같은 GPU는 한 개입니다. 호스트 별칭이 다르면 중복될 수 있습니다.
- `auto`, `all`, 미지정 설정은 실제 GPU 수를 알 수 없어 미확인 대상으로 별도 표시합니다.
  CPU와 클라우드 대상은 GPU 수에 넣지 않습니다. 이 API만으로 전체 물리 GPU 개수를 확정하지 않습니다.

Windows에서는 WSL로 실행할 수 있습니다.

```powershell
wsl -d Ubuntu-18.04 -- bash /mnt/e/devel/BerePi/apps/deeplearning/LLM/llm_routing/list_models_gpus.sh http://10.0.0.24:4004
```

조회·집계 테스트: `python3 -m unittest test_list_models_gpus -v`

```bash
LLM_ROUTING_PORT=4005 ./run.sh
```

웹 UI:

```text
http://SERVER_IP:4004
```

프롬프트 테스트 탭에서 `전송`은 선택한 대상 또는 자동 선택 대상으로 prompt를 1회 보냅니다. `대화 히스토리 기억`을 선택하면 모델 선택과 관계없이 최신 메시지 1,000개를 `prompt_test_history.json`에 유지하여 다음 요청에 함께 전송합니다. 1,000개를 초과한 이전 메시지는 JSONL 텍스트 형식의 `prompt_test_history_backup.txt`로 이동하며, 현재 기록 1,000개와 백업 9,000개를 합쳐 최대 10,000개까지만 보존합니다. 체크를 해제하면 기록 사용과 추가만 중단하며 저장 파일은 유지됩니다. `백업 포함 전체 지우기`를 누르면 현재 기록과 백업이 모두 초기화됩니다. `전체 모델 비교`는 활성화된 모든 LLM 대상 queue에 동일 prompt를 한 번에 넣고, 각 모델별 수신 내용과 소요 시간을 표로 비교합니다. 비교 실행 시 기존 히스토리는 입력 문맥으로 사용할 수 있지만 모델별 응답이 다르므로 비교 결과 자체는 히스토리에 추가하지 않습니다. 비교 결과의 GPU 칸에는 저장된 `selected_gpu_label`이 있으면 선택된 system device label을 우선 표시합니다.

히스토리 파일 위치는 각각 `LLM_ROUTING_PROMPT_TEST_HISTORY`, `LLM_ROUTING_PROMPT_TEST_HISTORY_BACKUP` 환경 변수로 변경할 수 있습니다.

관리 화면의 `히스토리` 탭은 현재 기록과 백업 기록을 합쳐 최신순으로 표시합니다. 사용자/어시스턴트 메시지는 개별 항목으로 구분되며 한 페이지에 25개씩 이전/다음 버튼으로 조회할 수 있습니다.

## 관리 화면 접근 Password 적용 방법

처음 LLM Routing 페이지에 접속하면 password 입력 화면이 표시됩니다. 관리 화면 password는 `admin_password.conf` 파일 또는 `LLM_ROUTING_ADMIN_PASSWORD` 환경 변수로 적용할 수 있습니다.

### 1. password 파일로 적용

`llm_routing` 디렉터리에서 원하는 password를 `admin_password.conf`에 저장합니다.

```bash
cd /Users/tinyos/devel_opment/BerePi/apps/deeplearning/LLM/llm_routing
echo 'my-secret-password' > admin_password.conf
chmod 600 admin_password.conf
```

서비스를 재시작합니다.

```bash
./stop.sh
./start.sh
```

이후 브라우저에서 `http://SERVER_IP:4004`에 접속하고, 위에서 저장한 `my-secret-password`를 입력합니다.

`admin_password.conf` 파일이 없으면 서버 첫 실행 시 기본값 `change-me-now`로 자동 생성됩니다. 운영 전에 반드시 원하는 password로 변경하세요.

### 2. 환경 변수로 임시 적용

파일을 변경하지 않고 실행할 때만 password를 지정할 수도 있습니다.

```bash
LLM_ROUTING_ADMIN_PASSWORD='my-secret-password' ./run.sh
```

백그라운드 실행에 적용하려면 다음처럼 실행합니다.

```bash
LLM_ROUTING_ADMIN_PASSWORD='my-secret-password' ./start.sh
```

환경 변수 값이 있으면 `admin_password.conf`보다 우선 적용됩니다.

## Prompt API

외부 머신에서는 LLM Routing 서버의 `4004` 포트로 prompt를 전송합니다. prompt 클라이언트용 API도 관리 화면과 같은 password가 필요합니다. 외부 클라이언트는 `Authorization: Bearer <password>` 또는 `X-LLM-Routing-Password: <password>` 헤더를 보내야 합니다.

지원 endpoint:

- `POST /api/generate`: 기본 LLM Routing generate API
- `POST /generate`: `/api/generate`와 동일한 alias
- `POST /api/chat`: chat 클라이언트용 alias
- `POST /v1/chat/completions`: OpenAI 호환 chat completions API
- `POST /api/generate/stream`: `dispatch_info`를 먼저 보내는 SSE API

기존 prompt endpoint에 `"stream": true`를 보내도 SSE로 응답합니다. 첫 이벤트는 라우팅
대상을 확정한 `dispatch_info`, 두 번째 이벤트는 LLM의 `response`, 마지막 이벤트는
`done`입니다. 실패한 경우 `response` 대신 `error` 이벤트를 보냅니다.

```bash
curl -N -X POST http://127.0.0.1:4004/api/generate/stream \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{"client_id":"client-a","prompt":"hello"}'
```

```text
event: dispatch_info
data: {"dispatch_info":{"status":"selected","model_number":1,"target":{...}}}

event: response
data: {"ok":true,"response":"...",...}

event: done
data: {"ok":true}
```

자동 대상 선택:

```bash
curl -X POST http://127.0.0.1:4004/api/generate \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{"client_id":"client-a","prompt":"hello"}'
```

`/generate` alias:

```bash
curl -X POST http://127.0.0.1:4004/generate \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{"client_id":"client-a","prompt":"hello"}'
```

특정 LLM 대상 지정:

```bash
curl -X POST http://127.0.0.1:4004/api/generate \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{"client_id":"client-a","target_id":"TARGET_ID","prompt":"hello"}'
```

Google AI Studio도 일반 generate API에서 전용 `target_id`로 지정할 수 있습니다.

```bash
curl -X POST http://127.0.0.1:4004/api/generate \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{"client_id":"client-a","target_id":"google-ai-studio-endpoint","prompt":"Gemma 4로 답변해줘"}'
```

이 ID는 `/api/status`의 `google_ai_studio.target_id`에서도 확인할 수 있습니다.

각 GPU 대상에는 고정 `api_number`가 부여되며 관리 화면의 **API 번호** 열에서
확인할 수 있습니다. 번호를 지정하면 자동 유휴 GPU 선택 대신 해당 GPU의 큐로
직접 전송하며, 실패해도 다른 GPU로 자동 우회하지 않습니다.

URL로 GPU API 번호 지정:

```bash
curl -X POST http://127.0.0.1:4004/api/generate/2 \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{"client_id":"client-a","prompt":"GPU API 2에서 실행"}'
```

JSON 필드로 GPU API 번호 지정:

```bash
curl -X POST http://127.0.0.1:4004/api/generate \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{"client_id":"client-a","api_number":2,"prompt":"GPU API 2에서 실행"}'
```

스트리밍 직접 호출은 `/api/generate/2/stream`을 사용합니다. `gpu_number`,
`target_number`, `model_number`도 `api_number`의 별칭으로 인식합니다. 번호를
생략하면 기존처럼 동작 중이지 않은 GPU를 우선하여 자동 선택합니다.

다른 머신에서 호출할 때는 `127.0.0.1` 대신 LLM Routing 서버 IP 또는 DNS 이름을 사용합니다.

```bash
curl -X POST http://LLM_ROUTING_SERVER_IP:4004/api/generate \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{
    "client_id": "my-client-01",
    "prompt": "GPU 서버 상태를 한 문장으로 요약해줘",
    "timeout": 180
  }'
```

Python 예제:

```python
import requests

url = "http://LLM_ROUTING_SERVER_IP:4004/api/generate"
payload = {
    "client_id": "python-client-01",
    "prompt": "오늘 처리할 작업 우선순위를 정리해줘",
    # "target_id": "TARGET_ID",  # 특정 LLM으로 보낼 때만 사용
    "timeout": 180,
}

response = requests.post(
    url,
    json=payload,
    headers={"Authorization": "Bearer my-secret-password"},
    timeout=200,
)
response.raise_for_status()
data = response.json()

print("dispatch:", data.get("dispatch_info"))
print("target:", data.get("target_name"))
print("model:", data.get("model"))
print("seconds:", data.get("response_seconds"))
print("answer:", data.get("response"))
```

라우팅 대상은 요청을 받은 직후 결정되며, 첫 JSON 응답의 `dispatch_info`에 선택 상태,
활성 모델 번호와 대상 상세 정보가 포함됩니다. 기존 `llm_dispatch_model_number` 및
`llm_dispatch_target` 필드도 호환성을 위해 함께 제공됩니다.

JavaScript fetch 예제:

```javascript
const response = await fetch("http://LLM_ROUTING_SERVER_IP:4004/api/generate", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "Authorization": "Bearer my-secret-password"
  },
  body: JSON.stringify({
    client_id: "web-client-01",
    prompt: "이 문장을 영어로 번역해줘: 안녕하세요",
    timeout: 180
  })
});

if (!response.ok) {
  throw new Error(await response.text());
}

const data = await response.json();
console.log(data.response);
```

OpenAI 호환 API 예제:

```bash
curl -X POST http://LLM_ROUTING_SERVER_IP:4004/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer my-secret-password' \
  -d '{
    "model": "auto",
    "messages": [
      {"role": "user", "content": "LLM Routing 상태를 짧게 요약해줘"}
    ],
    "temperature": 0.2
  }'
```

OpenAI 호환 응답의 `routing` 필드에는 실제 사용된 target, IP/PORT, GPU 정보가 포함됩니다.

요청 필드:

- `prompt`: 전송할 prompt 문자열
- `client_id`: 호출한 외부 클라이언트 이름 또는 ID
- `target_id`: 특정 LLM 대상에 보낼 때 사용합니다. 생략하면 자동 선택합니다.
- `timeout`: backend LLM 응답 대기 시간입니다. 초 단위입니다.

현재 `/api/generate`는 활성화된 LLM target마다 별도 queue와 worker를 사용합니다. target은 등록된 모델/GPU 조합으로 취급되며, 각 target queue는 기본 최대 10개 prompt를 보관합니다. 자동 선택 요청은 idle target을 우선 선택하고, 모든 target이 처리 중이면 queue 여유가 있으며 pending/active 부하가 가장 낮은 target으로 들어갑니다. target worker가 queue에서 prompt를 하나씩 꺼내 backend LLM으로 전송합니다.

HTTP 응답은 queue에 넣은 뒤 해당 prompt 처리가 완료될 때까지 기다렸다가 반환합니다. 모든 target queue가 가득 차면 `429 Too Many Requests`를 반환합니다. target별 queue 최대 길이는 `LLM_ROUTING_QUEUE_MAX_PER_TARGET` 환경 변수로 변경할 수 있습니다.

Ollama 또는 OpenAI/vLLM 호환 target으로 요청을 보내기 전에는 backend가 실제로
지원하는 모델 목록을 확인합니다. Ollama는 `/api/tags`(필요하면 `/health`),
OpenAI/vLLM 호환 backend는 `/v1/models`를 사용합니다. 요청 모델(예:
`gemma4:31b`)이 목록에 없으면 다음 순서로 설치된 모델을 선택합니다.

1. target에 설정된 모델이 실제 목록에 있으면 해당 모델
2. 요청 모델과 같은 계열의 모델(예: `gemma4:27b`)
3. backend가 반환한 첫 번째 지원 모델

따라서 특정 오류 문구(`The model ... does not exist`)에 의존하지 않고 요청 전에
대체 모델을 결정합니다. 모델 목록은 기본 30초 동안 캐시하며
`LLM_ROUTING_MODEL_LIST_CACHE_SECONDS`로 변경할 수 있습니다. 목록 조회가 실패하거나
빈 목록이면 결과를 캐시하지 않습니다. 응답의 `model`은 실제 호출 모델이며,
`requested_model`, `configured_model`, `model_fallback_applied`, `supported_models`로
선택 근거를 확인할 수 있습니다.

응답 예:

```json
{
  "ok": true,
  "target_id": "TARGET_ID",
  "target_name": "Local Ollama",
  "target_host": "127.0.0.1",
  "target_port": 11434,
  "target_url": "http://127.0.0.1:11434",
  "api_type": "ollama",
  "model": "llama3.1",
  "gpu_type": "NVIDIA",
  "gpu_info": "RTX 5090",
  "selected_gpu": "0",
  "response_seconds": 1.23,
  "response": "...",
  "raw": {}
}
```

## 로컬머신 WebDAV 상태 전송

LLM Routing 서버는 현재 모델/GPU 선택 상태를 주기적으로 WebDAV에 업로드할 수 있습니다. 설정 구조는 `apps/tinyGW/pulsedav/sender.py`가 사용하는 PulseDAV 설정과 유사합니다.

예시 파일을 복사해서 실제 설정을 만듭니다. 실제 password가 들어가는 `webdav_settings.json`은 gitignore 대상입니다.

```bash
cd /Users/tinyos/devel_opment/BerePi/apps/deeplearning/LLM/llm_routing
cp webdav_settings.example.json webdav_settings.json
```

`webdav_settings.json`을 수정합니다.

```json
{
  "enabled": true,
  "schedule": {
    "interval_minutes": 30
  },
  "report": {
    "filename": "llm_routing_status.md"
  },
  "webdav": {
    "hostname": "https://nextcloud.example.com:443",
    "root": "/remote.php/dav/files/username",
    "sub": ["gpu", "llm-routing"],
    "username": "username",
    "password": "app-password-or-token",
    "verify_ssl": true
  }
}
```

서비스를 재시작하면 즉시 1회 전송하고, 이후 `schedule.interval_minutes` 간격으로 상태 파일을 업로드합니다. 설정값이 1440분보다 크더라도 하루에 한 번 이상 전송되도록 최대 대기 시간은 1440분으로 제한됩니다. 전송 파일명은 `report.filename` 뒤에 날짜와 시간이 붙은 `llm_routing_status_YYYYMMDD_HHMMSS.md` 형식으로 생성됩니다. 같은 원격 디렉토리에 90일 이상 지난 상태 파일이 있으면 새 파일을 전송하면서 함께 삭제합니다.

```bash
./stop.sh
./start.sh
```

저장 경로는 PulseDAV와 동일하게 `tinyGW/<sub>/<호스트명>/llm_routing_status_YYYYMMDD_HHMMSS.md` 형식입니다. `webdav.sub`가 배열이면 각 `sub` 경로마다 같은 상태 파일을 업로드합니다. 업로드되는 상태 파일에는 호스트명, 대표 IP, IPv4 목록, 서비스 URL이 함께 기록됩니다. 로컬머신 탭의 `LLM Routing WebDAV 전송` 영역에서 마지막 전송 시각, 저장 경로, 오류 메시지를 확인할 수 있습니다.

## 설정 파일

LLM 대상 목록은 `llm_targets.json`에 저장됩니다. 처음 실행하면 샘플 대상이 비활성 상태로 생성됩니다.

```json
{
  "targets": [
    {
      "id": "local-ollama",
      "name": "Local Ollama",
      "host": "127.0.0.1",
      "port": 11434,
      "proxy_port": 4011,
      "model": "llama3.1",
      "api_type": "ollama",
      "gpu_info": "RTX 5090",
      "gpu_type": "NVIDIA",
      "selected_gpu": "0",
      "access_id": "",
      "password": "",
      "enabled": true
    }
  ]
}
```

`api_type`은 `ollama`, `openai`, `vllm`을 지원합니다.

`ollama` target에 `proxy_port`를 지정하면 LLM Routing 서버가 별도 Ollama 호환 reverse proxy 포트를 엽니다. 예를 들어 위 설정은 `http://LLM_ROUTING_SERVER_IP:4011/api/tags`, `http://LLM_ROUTING_SERVER_IP:4011/api/generate`, `http://LLM_ROUTING_SERVER_IP:4011/api/chat` 요청을 `http://127.0.0.1:11434`로 전달합니다. `proxy_port`가 `0`이거나 비어 있으면 프록시 포트를 열지 않습니다.

```bash
curl http://LLM_ROUTING_SERVER_IP:4011/api/tags

curl -X POST http://LLM_ROUTING_SERVER_IP:4011/api/generate \
  -H 'Content-Type: application/json' \
  -d '{"model":"llama3.1","prompt":"hello","stream":false}'
```

프록시 bind 주소는 기본적으로 `LLM_ROUTING_HOST`와 같으며, `LLM_ROUTING_PROXY_HOST` 환경 변수로 따로 지정할 수 있습니다. 프록시 backend 요청 timeout은 `LLM_ROUTING_PROXY_TIMEOUT`으로 조정합니다.

## Backend Type

- `llm_routing`은 다른 LLM Routing의 API를 사용합니다. [두 머신 연결 방법](#두-머신의-llm-routing-연결-multi-connect)을 참고하세요.
- `ollama`: `http://HOST:PORT/api/generate`와 `http://HOST:PORT/api/tags`를 사용합니다. `/api/tags`가 없는 Gemma4OllamaServer 형태는 `/health`의 `models`, GPU, queue 정보를 fallback으로 사용합니다.
- `openai`: `http://HOST:PORT/v1/chat/completions`와 `http://HOST:PORT/v1/models`를 사용합니다.
- `vllm`: vLLM의 OpenAI 호환 서버 기준으로 `http://HOST:PORT/v1/chat/completions`, `http://HOST:PORT/v1/models`, `http://HOST:PORT/health`, `http://HOST:PORT/metrics`를 사용합니다.

GPU가 2개 이상 있는 서버는 LLM 리스트 화면에서 IP/PORT를 입력한 뒤 `모델 조회`를 누르면 `/health`의 GPU 목록을 읽어 `GPU 자동 선택` 드롭다운에 표시합니다. 특정 GPU를 선택하고 저장하면 prompt 전송 시 `selected_gpu` 값이 backend로 전달됩니다. 자동 배정을 쓰려면 `GPU 자동 선택` 상태로 저장하세요.

OpenAI/vLLM 타입의 상태 확인은 `tospark_client`와 같은 probe 방식을 사용합니다. `/health`, `/v1/models`, `/metrics`를 확인하고, vLLM의 `vllm:num_requests_running`, `vllm:num_requests_waiting` metric이 있으면 active/pending queue 상태에 반영합니다.

OpenAI/vLLM 타입에서 `password` 또는 `access_id` 값이 있으면 `Authorization: Bearer ...` 헤더로 전달합니다. Ollama 타입에서 `access_id` 값이 있으면 Basic Auth로 전달합니다. `keti-ev1.iptime.org:8082`처럼 `/api/generate`가 401을 반환하는 서버는 대상 설정에 접근 ID와 PASS를 입력해야 합니다.

vLLM 예:

```json
{
  "targets": [
    {
      "id": "vllm-gpu-1",
      "name": "vLLM GPU 1",
      "host": "192.168.0.10",
      "port": 8000,
      "model": "Qwen/Qwen2.5-32B-Instruct",
      "api_type": "vllm",
      "gpu_info": "4x RTX 5090",
      "gpu_type": "NVIDIA",
      "access_id": "",
      "password": "",
      "enabled": true
    }
  ]
}
```
## 연속 오류 모델 자동 전환

각 target의 backend 요청이 연속 3회 실패하면 해당 target의 `model`을 장애
모델로 표시합니다. 이후 자동 선택 요청은 장애 모델과 다른 `model` 값을 가진
정상 target으로 같은 payload를 전달합니다. 요청에 `target_id`가 지정되어
있어도 지정 대상이 연속 오류 기준에 도달했고 다른 모델이 사용 가능하면 자동
전환합니다.

성공한 backend 요청은 해당 target의 연속 오류 횟수를 0으로 초기화합니다.
다른 모델이 없거나 모든 대체 target의 queue가 가득 찬 경우에는 요청을 완전히
차단하지 않기 위해 기존 후보 중에서 선택합니다.

전환 기준은 환경변수로 변경할 수 있습니다.

```bash
export LLM_ROUTING_FAILOVER_AFTER_ERRORS=3
bash run.sh
```

응답에는 `failover_applied`, `failover_from_models`,
`failover_after_errors` 필드가 포함되어 실제 전환 여부를 확인할 수 있습니다.

한 요청의 backend 호출이 실패하면 라우터는 설정 순서상 다음에 있는 서로 다른
모델을 호출합니다. 같은 `model` 값은 한 요청에서 한 번만 호출하므로 모든 후보가
실패해도 처음 모델로 돌아가 반복하지 않습니다. HTTP 401/403 또는 잘못된 API
password/key 오류는 인증 실패로 분류됩니다.

다음 모델이 성공하면 응답의 `model_failures`에 앞선 실패 모델과 실패 유형이,
`routing_messages`에 인증 정보(암호) 오류 및 다음 모델 호출 안내가 포함됩니다.
모든 모델이 실패하면 HTTP 502 응답에 `all_models_failed: true`,
`execution_stopped: true`, `last_model`, `model_failures`, `routing_messages`가
포함되며 마지막 모델에서 실행을 중지합니다.

### `available_targets=unknown` 대상 제외

라우터는 target의 `/health`, `/api/tags` 또는 `/v1/models` 응답에서 사용 가능한
target/model 수를 확인합니다. 상태 응답에 가용성을 판정할 정보가 없어
`available_targets=unknown`이거나 값이 `0`인 target은 prompt queue에 넣지
않습니다.

`target_id`로 해당 target을 직접 지정해도 가용성이 확인된 다른 모델이 있으면
그 모델로 전환합니다. 대체 target도 없으면 backend에 전송하지 않고
`No LLM targets have known positive availability` 오류를 반환합니다.

상태 API의 target metric에서 `available_targets`와 `dispatch_eligible` 필드로
전송 가능 여부를 확인할 수 있습니다.
### 재전송 모델 timeout 단축

라우터 프로세스가 시작된 뒤 특정 `model`에 처음 prompt를 전달할 때는 요청의
기존 timeout을 그대로 사용합니다. 같은 `model`에 두 번째 이후 prompt를
전달할 때는 backend timeout을 최대 100초로 제한합니다. 따라서 최초 요청이
600초라면 이후 요청은 100초로 전송되며, 원래 요청 timeout이 100초보다
짧으면 그 값을 유지합니다.

기준 시간은 환경변수로 변경할 수 있습니다.

```bash
export LLM_ROUTING_REPEATED_MODEL_TIMEOUT=100
bash run.sh
```

응답의 `requested_backend_timeout_seconds`, `backend_timeout_seconds`,
`model_dispatch_attempt`, `repeated_model_timeout_applied` 필드에서 적용 결과를
확인할 수 있습니다.
## AWS Bedrock cloud routing

Existing routing endpoints continue to use the targets in `llm_targets.json`.
Only `POST /api/bedrock/generate` sends a request to AWS Bedrock through the
Converse API. Install the dependency and provide credentials before starting
the routing server:

```bash
python -m pip install -r requirements.txt
export AWS_ACCESS_KEY_ID="..."
export AWS_SECRET_ACCESS_KEY="..."
# Temporary credentials only:
export AWS_SESSION_TOKEN="..."
bash run.sh
```

Alternatively, put a Bedrock API key in `AWS_BEARER_TOKEN_BEDROCK`. Runtime
settings are in `cloud_bedrock/bedrock_settings.json`; the committed template
is `cloud_bedrock/bedrock_settings.example.json`. The real settings file is
git-ignored and contains environment-variable names, never secret values.
Use `LLM_ROUTING_BEDROCK_CONFIG` to load a settings file from another path.

```bash
curl -X POST http://SERVER_IP:4004/api/bedrock/generate \
  -H 'Content-Type: application/json' \
  -H 'X-LLM-Routing-Password: YOUR_ROUTING_PASSWORD' \
  -d '{"prompt":"hello from Bedrock"}'
```

`POST /api/generate`, `/generate`, `/api/chat`, and
`/v1/chat/completions` retain their existing target-based behavior.

## Google AI Studio endpoint

`POST /api/gcp/generate` is an independent endpoint for models available through
the Google AI Studio Gemini API. It does not change the existing target routing
or the AWS Bedrock endpoint. API-key configuration and instructions are in
`cloud_gcp/README.md`.

```bash
curl -X POST http://SERVER_IP:4004/api/gcp/generate \
  -H 'Content-Type: application/json' \
  -H 'X-LLM-Routing-Password: YOUR_ROUTING_PASSWORD' \
  -d '{"prompt":"hello from Google AI Studio"}'
```


## 명시적 할 일 기억

### 기억 탭

관리자 로그인 후 **기억** 탭에서 프롬프트 명령을 직접 입력하지 않고도 같은 기억을 관리할 수 있습니다.
기억 ID는 프롬프트 테스트와 공유하며, ID를 바꾸면 해당 ID의 목록을 불러옵니다.
저장된 원문은 최신순으로 25개씩 표시하며 이전·다음 페이지로 이동합니다.

- **기억해 · 저장**: 입력한 내용을 새 기억으로 저장합니다.
- **기억내용 · 요약**: 자동 선택된 LLM으로 전체 기억을 요약합니다.
- 항목별 **삭제**: 해당 항목 하나만 미리 보여주고 확인 후 삭제합니다. 같은 문장이 여러 건이어도 선택한 항목만 대상으로 삼습니다.
- **기억킬 · 찾아서 삭제**: 입력한 문구가 포함된 항목을 보여주고 확인 후 삭제합니다. ‘전체’로 전체 항목을 선택할 수 있습니다.

공유 저장소 전체의 파일 수·총 용량·빈 파일 수와 파일별 크기도 표시합니다.
목록의 항목 수는 현재 기억 ID 기준이며 저장 용량 표시는 전체 공유 저장소 기준입니다.
목록 조회·저장·삭제는 모델 연결 없이 동작하고, 요약에는 LLM 연결이 필요합니다.

관리 API는 관리자 로그인이 필요합니다. 목록은 `GET /api/memories?user_id=ID&page=1`,
작업은 `POST /api/memories`의 `user_id`와 `action`으로 요청합니다.
`action`은 `remember`, `summary`, `delete_preview`, `delete_confirm`, `delete_cancel`을 지원합니다.
삭제 확인·취소는 미리보기에서 반환한 `token`을 보내야 하며, 바로 삭제하는 작업은 제공하지 않습니다.

### 프롬프트 명령

프롬프트 테스트의 입력창에서 다음과 같이 사용합니다.

```text
기억해 내일 오전 10시에 보고서 제출
기억해: 다음 주 회의 자료 준비
기억내용
기억검색 베트남
기억검색 명함 홍길동
기억검색 영수증 2026년 페이지 2
기억킬 보고서
```

텔레그램과 웹 **프롬프트 테스트**에서 `기억검색` 또는 `기억 검색` 뒤에 검색어를 입력하세요.
웹 **기억 관리**에서는 관리할 기억 ID를 선택하고 검색란에 검색어만 입력해도 됩니다.
같은 ID의 모든 분류와 분할 DB에서 분류명, 텍스트, 사진 메모·OCR, 명함 SQL 필드를 LLM 호출 없이 조회합니다.
공백으로 구분한 단어가 모두 포함된 항목을 최근 수정순으로 10건씩 표시합니다. 긴 본문은 검색어 주변을 발췌합니다.
사진 원본이 남아 있으면 텔레그램에 함께 보내며 웹에서는 미리보기와 다운로드를 제공합니다.

`기억해` 뒤의 텍스트 전체를 할 일 한 항목으로 저장합니다. 여러 줄도 그대로 보관합니다.
`기억내용` 또는 `기억 내용`만 입력하면 같은 기억 ID의 저장 내용을 LLM이 요약하여 반환합니다.
모든 항목을 요약 대상으로 사용하며, 긴 내용은 8,000자 단위로 나누어 요약합니다.
요약은 원본 기억을 변경하지 않습니다. LLM 연결이 실패하면 오류를 반환하고 원본은 유지합니다.
같은 저장 명령을 새로 보내면 별도 항목이 추가됩니다. 대화 히스토리의 과거 저장 명령을 다시 실행하지는 않습니다.
할 일 완료 처리나 예약 실행은 하지 않습니다.

저장과 확인 후 삭제는 라우터가 SQLite 파일에서 직접 처리하므로 LLM 연결이 없어도 동작하고 모델 호출 횟수는 0입니다.
기억내용 요약에는 연결된 LLM이 필요하며, 기억이 비어 있으면 LLM 호출 없이 빈 목록을 안내합니다.
일반 질문에는 최근 20개, 내용 합계 최대 4,000자의 기억을 참고용 시스템 메시지로 자동 추가합니다.
OpenAI/vLLM에는 system 메시지, Ollama에는 `/api/generate`의 `system`,
Bedrock에는 system, Google AI Studio에는 systemInstruction으로 전달합니다.
현재 요청을 우선하고 저장된 할 일을 자동 실행하지 않도록 지시합니다.
요청에 `"use_memory": false`를 넣으면 그 일반 질문에 기억을 전달하지 않습니다.
기억 명령 자체는 이 옵션과 관계없이 처리합니다.

### 확인 후 기억 삭제

`기억킬 보고서`처럼 삭제할 기억에 포함된 문구를 입력합니다. 대소문자와 연속 공백 차이를 무시하여
문구가 포함된 **기억 항목 전체**를 찾습니다. 의미 추론으로 대상을 자동 선택하지 않으므로
찾지 못하면 더 짧은 공통 문구를 입력하세요. `기억킬 전체`는 해당 기억 ID의 전체 항목을 후보로 표시합니다.

첫 요청은 삭제할 항목의 원문과 확인 코드를 반환하며, 아직 아무것도 삭제하지 않습니다.
웹의 프롬프트 테스트에서 전송하면 삭제 대상이 확인 창에 표시되고, **확인**을 눌렀을 때만 삭제합니다.
**취소**를 누르면 삭제 요청을 취소합니다. API/SSE/전체 모델 비교에서는 응답을 확인한 뒤 다음 명령을 보냅니다.

```text
기억킬 확인 <응답에 표시된 확인코드>
기억킬 취소 <응답에 표시된 확인코드>
```

확인 코드는 같은 기억 ID에서만 사용할 수 있고, 10분간 유효하며 한 번만 사용할 수 있습니다.
확인 요청은 DB에 저장되어 서버 재시작 후에도 유효 시간 내에 처리할 수 있습니다.
삭제 대상은 처음 미리보기에서 보여준 항목으로 고정됩니다. 그 뒤 새로 추가된 비슷한 기억은 삭제하지 않습니다.
미리보기 이후 대상 원문이 변경되면 삭제하지 않고 다시 확인하도록 안내합니다.

웹 UI의 **기억 ID**는 처음 전송할 때 생성되어 브라우저 localStorage에 보관됩니다.
모델을 바꾸거나 서버를 재시작해도 같은 기억을 조회합니다. 다른 브라우저나 기기에서 같은 목록을 사용하려면
같은 기억 ID를 입력하세요. 브라우저 저장소를 지우기 전 ID를 보관하세요.
대화 히스토리 체크박스 및 히스토리 삭제와 별개로 저장되며, 히스토리 삭제로 할 일 기억은 지워지지 않습니다.
기억 ID는 조회 범위 구분자이며, 별도 사용자 계정 인증을 대신하지 않습니다. 기존 API/관리자 인증이 적용됩니다.

API는 고정된 `user_id`를 사용하며, 없으면 `client_id`를 사용합니다. 둘 다 없으면 기억 명령은 오류를 반환합니다.
IP 주소나 전체 공유 ID를 자동으로 사용하지 않습니다.

```json
{"user_id":"my-todos","prompt":"기억해 내일 보고서 제출"}
```

```json
{"user_id":"my-todos","prompt":"기억내용"}
```

일반 생성 API, 번호별 생성 API, OpenAI 호환 API, SSE, Bedrock/GCP 전용 API와 전체 모델 비교에서 처리합니다.
전체 모델 비교에서도 저장은 한 번만 수행합니다.

기본 기억 저장소는 `reliable_layer/data/memory/`입니다. 공통 `index.sqlite3`의
`categories` 테이블이 분류 이름과 상대 경로를 연결하고 `settings.json`에 분류별 한도를 보관합니다.
미분류는 `default/memory.sqlite3`, 명함은 `명함/memory.sqlite3`,
하위 분류는 `업무/출장/memory.sqlite3`처럼 처음 저장할 때 생성됩니다.
파일시스템 예약 이름은 충돌 방지를 위해 해시 디렉터리로 변환합니다.
이전 전역 한도 설정은 기본 DB 옆과 사진 보관소 루트에서 유지합니다.

### 구형 SQLite에서 안전하게 전환하기

`git pull`은 실행 중인 프로세스나 DB를 즉시 교체하지 않습니다. 새 버전의 서버가 시작될 때
기억 DB를 검사하고 필요한 경우 한 번만 이전합니다. 운영 서버에서는 동일한 사용자와 환경 변수
(`LLM_ROUTING_MEMORY_DB`, `LLM_ROUTING_HOST`, `LLM_ROUTING_PORT`)를 유지하세요.

```bash
# llm_routing 디렉터리에서 실행
git pull --ff-only
bash run.sh --check-memory     # 저장소 검사만 수행. 이전하지 않음
# 위 검사가 성공한 뒤 진행 중인 작업이 끝나면 구형 서버를 종료
bash stop.sh                    # start.sh로 시작한 경우에만 사용
bash start.sh                   # 검사 → 필요시 백업·변환 → 검증 → 서비스 시작
```

포그라운드로 실행한 구형 서버는 원래 터미널에서 Ctrl+C로, systemd 서비스는 해당 관리 도구로
종료하세요. 다른 포트·컨테이너 등 같은 저장소에 쓰는 프로세스도 모두 중지해야 합니다.
서버를 올리지 않고 변환만 하려면 종료 후 `bash run.sh --migrate-memory`를 실행하세요.
이 명령도 포트를 잠시 확보하지만 HTTP나 텔레그램을 시작하지 않습니다.

- 사전 검사는 SQLite 구조·무결성과 신규 전환에 필요한 공간을 확인합니다. 원본을 보존하고
  별도 백업과 새 사본을 만들므로 추가로 기존 데이터의 약 2배와 16 MiB 이상의 여유 공간이 필요합니다.
- 실제 시작 시 PID·전용 잠금 및 포트를 확인하고, 이전 중에는 기존 DB 쓰기와 사진 저장소를 잠급니다.
  임시 폴더에서 기억, 삭제 확인 요청, 사진 및 OCR을 옮겨 검증합니다. 원본은 유지하고
  `memory.backup-<고유값>/`에 백업한 뒤 임시 폴더를 `memory/`로 전환합니다.
  `memory/migration.json`에 버전, 백업 이름, 원본 비교 정보를 남깁니다.
- 이미 새 구조이면 재이전하지 않습니다. 이전 기록 생성 후 구형 DB에 다시 쓰면 다음 시작 시
  충돌을 감지하고 중단합니다. 기존 기록 파일이 없는 이전 버전의 새 저장소는 비교할 기준이 없습니다.
- 오류가 나면 `logs/server.log`를 확인하세요. 구형 데이터 변경 경고가 나오면 두 저장소와 백업을
  보존하고 변경 내역을 먼저 확인하세요. 새 폴더를 지워 강제로 재이전하면 새 기억이 유실될 수 있습니다.
  이전 파일과 백업에는 이후 삭제가 반영되지 않으므로 별도 접근·보관 정책을 적용하세요.
- 새 코드로 실행 중인 웹 재시작 기능은 업데이트 후 종료 전에 사전 검사를 수행합니다.
  처음 업데이트하는 구형 프로세스에는 이 절차가 없으므로 위 수동 검사 절차를 권장합니다.

### 기억 DB 수동 백업 및 복원

1. 로그인 후 **기억 → 기억 DB 백업 및 복원 → 지금 백업**을 누릅니다.
2. 목록에서 시각(KST), 종류, 커밋, 경로를 확인하세요. 수동 백업, 복원 전 자동 백업, 구형 DB 이전 백업을 선택할 수 있습니다.
3. **접속 메인 암호**를 입력하고 **선택한 백업으로 복원**을 누른 뒤 확인합니다.
4. 복원 직전으로 되돌리려면 완료 메시지의 경로와 일치하는 **복원 전 자동** 항목을 선택해 다시 복원합니다.

- **ZIP 다운로드**는 로그인한 상태에서 선택한 백업 전체를 내려받습니다. 모든 사용자의 데이터가 포함된 암호화되지 않은 ZIP이므로 안전하게 보관하세요.
- **LLM 서버 목록도 함께 백업**합니다. 현재 `LLM_ROUTING_CONFIG` 설정 파일(기본 `llm_targets.json`)과, 존재하는 경우 같은 위치의 `.priorities.json` 모델 우선순위 파일을 ZIP 내부 `<백업 ID>/routing/llm_targets.json`, `<백업 ID>/routing/llm_targets.priorities.json`으로 저장합니다. 서버 목록·접속 정보·목록 이력이 포함되며, 백업 목록과 ZIP 미리보기에 서버 수가 표시됩니다. 설정 파일이 없거나 JSON 형식이 잘못되면 백업을 중단합니다. 복원 전 자동 백업에도 현재 서버 설정을 포함합니다.
- **DB 복원 시 현재 LLM 서버 설정은 유지**합니다. 서버 설정을 복원하려면 ZIP을 선택해 **ZIP 미리보기**를 실행한 후 **LLM 설정만 선택 복원**에서 **LLM 서버 목록**, **모델 우선순위**를 선택하세요. 접속 메인 암호를 다시 입력하고 **선택한 LLM 설정 복원**을 누르면 현재 DB와 서버 설정을 자동 백업한 뒤 선택한 파일만 적용합니다. 기억 DB와 선택하지 않은 설정은 유지합니다. 설정이 없는 구형 ZIP이나 자동 백업 실패 시 적용하지 않습니다. 우선순위만 복원할 때는 현재 서버 ID와 일치해야 순위가 적용됩니다. 처리 중인 요청은 기존 설정을 사용할 수 있고 이후 요청부터 복원된 설정을 읽습니다. ZIP에 서버 접속 암호가 포함될 수 있습니다. 이전 백업과 구형 DB 전용 CLI 백업에는 이 설정이 없을 수 있습니다.
- **선택한 백업 삭제**는 접속 메인 암호를 입력하고 확인하면 서버에서 해당 백업만 영구 삭제합니다. 현재 기억과 다른 백업은 유지됩니다.

선택한 기억 ID나 분류 필터에 관계없이 **모든 사용자의 기억**을 교체합니다. 분할 DB, 사진 원본,
OCR TXT, 메타데이터, 분류별·공통 기억 보관 설정이 대상입니다. 기존 코드 이력은 유지하고 복원 이력을 추가합니다.
텔레그램 계정 설정, 접속 암호, 대화 히스토리, 문서 보관소와 서버 코드는 복원 범위에 포함되지 않습니다.

백업은 저장소 옆 `memory.backup-<고유값>/`에 생성합니다. 사진을 포함하므로 디스크 여유 공간을 확인하세요.
복원에는 선택한 백업의 임시 사본과 현재 상태의 자동 백업 공간이 필요합니다. 백업은 자동 삭제되지 않습니다.
새 백업은 SHA-256과 SQLite 구조를 검사합니다. 기존 구형 이전 백업은 별도의 체크섬이 없어 임시 폴더에서
이전 및 DB 검증을 수행합니다. 서버가 안전한 디렉터리 교체를 지원하지 않거나 검증·자동 백업이 실패하면
교체하지 않습니다. 사진 OCR이 진행 중이면 완료 후 다시 시도하세요. 작업 중 기억 접근이 지연될 수 있습니다.

### 다운로드한 백업 ZIP 업로드·복원

1. **기억 → 기억 DB 백업 및 복원 → 다운로드한 백업 ZIP**에서 이 화면의 ZIP 다운로드로 받은 파일을 선택하세요.
2. **복원 확인용 접속 메인 암호**를 입력하고 **ZIP 미리보기**를 누릅니다. 임시 사본에서 검증하여 백업 생성 시각(KST), 저장된 메모 수(사진 OCR 포함), 기억 ID 수를 표시합니다. 생성 시각 정보가 없는 구형 백업은 정보 없음으로 표시합니다. 현재 DB와 서버 백업 목록은 변경하지 않습니다.
3. 내용을 확인한 뒤 메인 암호를 다시 입력하고 **확인한 ZIP으로 복원**을 누릅니다. 로그인 세션만으로 복원하지 않습니다. 미리보기 후 파일을 바꾸면 다시 미리보기해야 하며 서버도 ZIP 해시를 비교합니다. 모든 사용자의 현재 기억을 교체한다는 확인창을 확인하세요. ZIP 구조·체크섬·SQLite DB를 임시 폴더에서 검증한 뒤 현재 DB를 **복원 전 자동 백업**으로 보존하고 기존 안전한 디렉터리 교체 절차로 복원합니다.
4. 완료 메시지의 자동 백업 경로를 확인하세요. 되돌리려면 백업 목록에서 해당 **복원 전 자동** 백업을 선택하여 복원할 수 있습니다.

ZIP 파일은 최대 **2 GiB**, 압축 해제 내용은 최대 **20 GiB**, 항목 수는 최대 **100,000개**입니다. 미리보기와 실제 복원에서 각각 ZIP을 업로드합니다. 브라우저는 바이너리를 직접 업로드하고 서버는 파일로 받아 전체 ZIP을 메모리에 올리지 않습니다. 업로드 도중 창을 닫지 마세요. 리버스 프록시를 사용하면 업로드 크기·요청 대기 시간 제한도 맞춰야 합니다.
다운로드 시 생성된 최상위 백업 폴더명과 내부 저장소 구조를 그대로 유지해야 합니다. 같은 저장소 이름을 사용하는 호환 서버에서 받은 백업도 사용할 수 있지만, 임의로 압축한 다른 ZIP은 지원하지 않습니다.
경로 탈출·링크·특수 파일·중복 경로·암호화 ZIP과 손상된 체크섬/DB는 거절합니다. 검증 또는 자동 백업이 실패하면 현재 DB를 교체하지 않습니다. 업로드한 ZIP과 임시 추출 폴더는 처리 후 제거하며, 현재 DB의 자동 백업은 서버에 남깁니다. 업로드 파일 자체를 새로운 수동 백업으로 등록하지는 않습니다.
현재 목록 백업과 동일하게 모든 기억 ID의 DB·사진·OCR TXT·메타데이터·한도를 복원하며, 사진 OCR 작업 중에는 완료 후 다시 시도하세요. 실제 디렉터리 교체는 기존과 같이 Linux/macOS에서 지원합니다.

### 기억 DB와 코드 버전 대조

일반 실행·`run.sh`·`start.sh`·업데이트 후 재실행은 모두 `server_routing.py`의 같은 시작 경로를 거칩니다. 프로세스 잠금과 포트 예약 후 필수 DB 검사를 끝내기 전에는 HTTP 요청 수신·Telegram 수신·백그라운드 작업을 시작하지 않습니다. `--check-memory`는 읽기 전용 검사 후 종료하고, `--migrate-memory`는 백업·이전·검증까지만 실행하며 서버는 시작하지 않습니다. `--memory-history`는 별도의 읽기 전용 이력 조회입니다.

매번 SQLite 구조·무결성·분할 문서·분류 폴더·저장소 버전·이전 후 구형 DB 변경 여부를 확인합니다. DB 구조 관련 코드 파일의 지문과 기대 `LAYOUT_VERSION`을 마지막 성공 기록 `memory/schema-check.json`과 비교해 변경 여부를 출력하지만 **코드가 같아도 전체 검사를 생략하지 않습니다**. 새 코드의 기대 규격과 DB 버전이 다르면 자동으로 버전을 덮어쓰지 않고 시작을 차단합니다. 구조를 바꾸는 코드는 `LAYOUT_VERSION`과 호환 이전 절차를 함께 관리해야 하며, 지원하지 않는 새 규격까지 임의 변환하지는 않습니다.

터미널에는 구형 백업 경로, 대상 파일별 복사·대조, 백업 완료/실패, 임시 DB 이전, 사진·OCR 이전, 최종 검증, 준비 완료가 순서대로 표시됩니다. 오류 시 중단 단계와 원본/백업 보존 여부가 출력됩니다. `start.sh`는 시작 중 로그를 터미널과 `logs/server.log`에 함께 보여주고, `run.sh`는 실시간으로 직접 출력합니다. CLI 세 도구는 진행 로그를 stderr, 최종 JSON 결과는 stdout에 출력하므로 결과 파일을 저장해도 터미널 진행 상태를 확인할 수 있습니다.

```text
[기억 DB] 시작 필수 검사 · 원본 기준=... · 저장소=...
[기억 DB] DB 구조 코드=변경 감지/최초 검사 · 기대 규격=1 · 코드 지문=...
[기억 DB] 구조 검사 통과 · 구형 DB 이전 필요 ...
[기억 DB] 구형 백업 시작 · 경로=.../memory.backup-... · 대상 N개
[기억 DB] 구형 백업 완료 · 경로=.../memory.backup-...
[기억 DB] 임시 DB 이전 시작 · 경로=...
[기억 DB] DB 이전 완료 · 저장소=... · 원본 백업=...
[기억 DB] 준비 완료 · 기억 N건 · .../memory
```

구형 DB를 처음 여는 경우에는 **사전 검사·잠금 확보 → 구형 파일 백업 및 사본 대조 → 임시 DB 이전·검증 → 새 저장소 확정** 순서로 실행합니다. 분할 SQLite와 WAL/SHM/저널, 사진·OCR·한도 설정을 함께 백업하고 `migration-code.json`까지 저장한 뒤에야 이전용 임시 DB를 만듭니다. 백업 복사·대조·정보 저장에 실패하면 이전을 시작하지 않습니다. 불완전한 임시 백업은 정리하며 원본은 유지합니다. 백업이 완료된 뒤 이전에서 실패하면 완료된 백업을 남기므로 재시도 시 백업이 추가될 수 있습니다. 이미 새 `memory/`가 있는 경우 재시작마다 구형 백업을 반복하지 않습니다.

로그인 후 **기억 → DB 코드 버전 및 마이그레이션 이력**에서 전체 저장소의 이력을
최신순으로 10건씩 조회합니다. 작업 유형으로 필터링하고 커밋을 펼쳐 전체 해시를 확인하세요.
커밋 일시와 DB 기록 일시는 한국 시간(KST)으로 표시합니다. 백업 경로는 라우터 서버의
절대 경로입니다. 폴더 존재 여부만 표시하며 백업 내용의 무결성을 보증하지 않습니다.
백업을 옮겼다면 이력 새로고침으로 상태를 갱신하세요.

```bash
# 서버를 켜거나 DB를 변환하지 않고 최신 기록부터 JSON으로 조회
bash run.sh --memory-history
```

`memory/index.sqlite3`의 `db_code_history` 테이블에 생성(`create`), 구형 DB 이전(`migration`),
서버 시작 또는 수동 이전 명령의 DB 검증 완료(`validated`) 때마다 행을 추가합니다.
`validated`는 DB 검증 성공을 뜻하며 HTTP 서버의 기동 성공 여부는 서버 로그에서 확인합니다.

- `commit_hash`는 실행 코드의 전체 HEAD 해시, `committed_at`은 Git 커밋 시각(시간대 포함),
  `recorded_at`은 이력 기록 시각(UTC), `layout_version`은 저장 구조 버전입니다.
- `git_url`은 origin 주소에서 사용자 인증 정보, 쿼리와 프래그먼트를 제외합니다.
  `dirty=1`이면 llm_routing 디렉터리에 미커밋 변경이 있어 해당 커밋만으로 완전히 재현할 수 없습니다.
  Git 정보가 없을 때는 확인할 수 없는 값을 NULL로 기록합니다.
- `backup`은 최초 이전 시 만든 원본 백업 폴더명입니다. 새 백업의 `migration-code.json`은
  **이전을 수행한 코드**를 기록합니다. 구형 파일 작성 당시의 커밋은 추정하지 않습니다.
  기능 적용 이전의 DB는 다음 검증 시점부터 이력이 쌓입니다.

복원 시에는 먼저 서버를 정지하고 현재 저장소 전체를 별도로 복사하세요. 이력의 커밋을
`git show --no-patch <commit_hash>`로 확인하고 별도 작업 폴더에 해당 버전을 준비합니다.
복구용 DB 사본을 지정해 `bash run.sh --check-memory`로 구조를 확인한 뒤
`bash run.sh --migrate-memory`로 검증합니다. 이력 자체에는 기억 내용이나 소스 코드가 없으므로
DB 백업과 Git 저장소를 함께 보관하세요.

**기억 탭 → 분류별 저장 현황**에서 모든 기억 ID의 분류별 DB 경로와 기억 개수, 사진 원본,
OCR TXT, 메타데이터, 전체 사용량을 확인합니다. 분할 파일을 펼치면 각각의 경로가 표시됩니다.
전체 사용량은 파일 크기 합계입니다. 한도 적용량은 본문과 원본 사진만 계산합니다.
표는 목록을 불러오거나 한도를 저장할 때 갱신됩니다. 텔레그램으로 추가한 뒤에는 사용량 새로고침을 누르세요.

**기억 탭 → 분류별 보관 한도**에서 경로(미분류는 빈칸), 개수, 용량(MiB)을 입력하고
메인 암호로 저장합니다. 0은 해당 분류 제한 없음입니다. 정확히 같은 경로의 모든 사용자가
저장한 기억 개수와 UTF-8 본문(사진 OCR 포함) 및 보관 중인 원본 이미지 바이트를 합산합니다.
OCR TXT 사본, DB 부가 공간과 백업은 중복 계산하지 않습니다. 초과 시 새 저장·이동을 거절합니다.
이와 별개로 전체 사진 보관 한도 및 기존 자동 정리 정책도 적용됩니다.

각 SQLite 저장 파일의 실제 크기를 **최대 2MiB (2,097,152바이트, 약 2MB)**로 제한합니다.
내용·메타데이터·DB 구조에 필요한 공간까지 포함하여 다음 쓰기가 제한을 넘으면
`memory.part-000001.sqlite3`, `memory.part-000002.sqlite3`처럼 새 파일에 이어서 저장합니다.
저장량이 커져도 오래된 기억을 자동 삭제하지 않습니다.

`기억킬` 확인 후에는 삭제된 공간을 회수하여 각 파일의 실제 크기를 줄입니다.
내용이 남아 있는 파일은 기존 이름과 번호를 유지한 채 작은 크기로 보관하며,
다른 파일의 내용을 옮겨 합치거나 파일 번호를 다시 붙이지 않습니다.
기억 조각과 삭제 확인 정보가 모두 비어 있는 파일은 삭제하지 않고 **정확히 0바이트**로 유지합니다.
조회와 서버 재시작은 빈 파일의 크기를 늘리지 않습니다. 새 기억을 저장할 때는 기존의 작은 파일과
0바이트 파일부터 다시 사용하고, 이 파일들에 저장할 공간이 없을 때 새 번호의 파일을 만듭니다.
0바이트 파일은 빈 저장 공간으로 취급하며, 실제 쓰기가 필요할 때만 SQLite 구조를 다시 생성합니다.

한 건의 기억이나 삭제 확인 스냅샷이 2MiB보다 커도 바이트 단위 조각으로 나누어 저장하고,
조회할 때 하나의 원문으로 복원합니다. 한글·이모지·메타데이터와 항목 ID를 그대로 유지합니다.
`기억내용` 요약과 `기억킬`의 사용자 확인은 모든 분할 파일을 대상으로 동작합니다.
삭제 요청을 승인한 뒤 파일 사이에서 작업이 중단되면 다음 실행 시 승인된 삭제를 마저 완료합니다.
여러 서버 프로세스의 동시 접근은 같은 `.lock` 파일로 조정합니다 (Linux/macOS).

기존 단일 DB는 이전용 사본에서만 테이블을 변환합니다. 설정 예시인
`LLM_ROUTING_MEMORY_DB=/영구/저장소/explicit_memory.sqlite3`를 유지하면 새 경로는
`/영구/저장소/memory/`입니다. 다른 사용자 지정 파일명은 충돌을 피하기 위해
`<파일명>.memory/`를 사용합니다(`memory.sqlite3`도 기본 경로 사용).
서버가 내용을 보관하고 필요할 때 모델에 전송합니다. 컨테이너에서는 상위 저장 경로를
영구 볼륨에 두고 서버를 정지한 상태에서 새 저장소 전체를 함께 백업·복원하세요.
기억 DB는 Git에서 제외되므로 코드를 복제하거나 푸시하는 것으로 기억 데이터가 백업되지는 않습니다.

## 라우터 내장 텔레그램

관리자 로그인 후 **텔레그램** 탭에서 라우터에 직접 연결되는 봇을 설정합니다.
현재 라우터의 `route_prompt`와 큐로 텍스트와 파일을 처리합니다.
기존 `../5090/run_gemma4_ollama/server/telegram/bot.py`, `run_bot.sh`,
Gemma 서버의 자동 시작과 웹 시작·재시작 API는 별도 수신을 실행하지 않도록 비활성화했습니다.

**기존 배포 전환:** 먼저 실행 중인 별도 Gemma 봇(수동 실행·systemd·cron 포함)을 중지하고,
Gemma 서버에도 변경 코드를 적용해 재시작한 뒤 라우터를 재시작하세요.
이미 실행 중인 이전 버전이나 다른 장비의 봇은 코드 수정만으로 종료되지 않습니다.
토큰·허용 사용자·대상 모델은 라우터의 텔레그램 탭에 설정합니다.
기존 Gemma 설정 파일을 자동으로 실행하거나 토큰을 복사하지 않습니다.

1. [BotFather](https://t.me/BotFather)에서 만든 봇 토큰을 탭에 입력하고 **저장·적용**합니다.
2. **저장된 토큰 연결 확인**으로 봇 이름과 webhook 사용 여부를 확인합니다. 이 버튼은 `getMe`와 `getWebhookInfo`만 호출하며 메시지는 보내지 않습니다.
3. **수신 시작** 후 봇에게 `/id`를 보냅니다. 회신된 사용자 ID를 **허용 사용자 ID 관리**에 메모와 함께 입력하고 **추가**를 누릅니다.
4. 필요하면 허용 채팅 ID, 라우팅 대상과 모델을 지정합니다. 비워 둔 대상은 자동 라우팅, 비워 둔 모델은 해당 서버의 기본 모델을 사용합니다.
5. 개인 채팅에 질문을 보내거나 `/ask 질문`으로 요청합니다. 수신 상태·처리 건수·메시지 전송 건수와 오류는 탭에서 확인합니다.

허용 사용자 목록이 비어 있으면 프롬프트를 실행하지 않습니다. `/id`, `/start`, `/help`는 사용법을 회신하고, 일반 질문에는 사용자 ID 등록 안내 오류를 회신합니다.
허용 채팅 ID를 지정하면 해당 개인/그룹 채팅에서만 처리합니다. 그룹에서는 `@봇이름 질문`,
`/ask@봇이름 질문` 또는 봇 회신에 대한 답장으로 요청하세요.
멘션 앞의 중복 `@` 오타(`@@봇이름 질문`, `/ask@@봇이름 질문`)도 인식합니다.
봇 이름 뒤의 공백·탭·줄바꿈을 지원하며, 다른 봇 이름이나 비슷한 이름의 접두어는 일치시키지 않습니다.
그룹의 일반 텍스트가 봇까지 전달되려면 BotFather의 그룹 privacy 설정도 확인해야 합니다.
지원 입력은 텍스트·PDF·HWPX·이미지·UTF-8 텍스트 파일입니다. 텍스트 질문은 독립적으로 처리합니다.
파일 또는 사진에는 설명(예: `내용 요약해주세요`)을 붙이세요. 설명이 없으면 기본 파일 설명 요청을 사용합니다.
라우터의 OCR 확인에 `OCR 실행`/`네`/`예` 또는 `아니오`/`아니요`로 답할 수 있습니다.
60초 무응답은 다음 수신 주기에 OCR 지시 없이 처리하며, `취소`는 LLM 호출 없이 요청을 취소합니다.
대기는 봇·사용자·채팅·토픽별로 분리되며 새 파일은 같은 범위의 이전 대기를 교체합니다.
그룹의 파일은 캡션에 봇을 멘션하거나 봇 메시지에 답장으로 보내세요. 같은 사용자의 확인은 멘션 없이도 인식합니다.
다른 토픽·채팅·사용자의 확인은 기존 요청에 적용하지 않습니다. 최대 128건을 대기할 수 있습니다.
파일 ID·원래 요청·만료 시각만 `telegram_state.json`에 저장해 재시작 후 이어서 확인/처리합니다.
다운로드·생성 전에 대기를 소비하므로 중간에 중단된 파일은 다시 보내야 합니다.
파일 원본은 상태 파일이나 수신 기록에 저장하지 않으며 처리할 때 Telegram에서 다운로드합니다.
파일은 20 MiB 한도를 유지합니다. PDF는 최대 20페이지씩 자동 분할하고 전체 내용을 종합해 회신합니다.
OCR 실행 시 각 구간을 이미지로 읽고, OCR 거절 시 텍스트를 추출하며 텍스트가 없는 페이지는 비전 모델로 읽습니다.
일반 텍스트는 구간당 120,000바이트 한도를 적용합니다.
OCR 확인·최종 회신·다운로드/모델 오류에는 모두 라우터 IP와 봇 이름이 붙고 웹 내역에 표시됩니다.

**기억 명령**도 같은 채팅에서 사용할 수 있습니다.

`기억해`, `기억내용`(또는 `기억 내용`), `기억킬` 명령은 처리 전에
“기억 명령을 접수했습니다. 처리 중이니 잠시 기다려 주세요.”라는 안내를 먼저 보냅니다.
`/ask 기억내용`과 그룹의 봇 멘션·답장도 동일하게 동작하며, 처리 결과나 오류는 별도 메시지로 회신합니다.
접수 안내에도 라우터 IP와 봇 이름을 표시합니다. 웹의 수신 내역에는 안내의 전송 상태·오류와 최종 결과를 구분해 표시합니다.
안내 전송이 실패해도 명령 처리는 계속하며, 최종 결과는 기존 전송 재시도를 사용합니다.

```text
기억해 내일 보고서 제출
기억내용
기억킬 보고서
```

`기억킬`의 미리보기만으로 삭제하지 않습니다. 삭제 대상과 “삭제할 내용이 확실합니까?”가 표시되면 요청자가 같은 채팅·토픽에서 10분 안에 **삭제** 또는 **취소**를 누릅니다. 버튼은 한 번만 사용할 수 있습니다.

일반 질문을 답장으로 보내면 같은 봇·채팅·토픽에서 보관한 답장 경로의 원문과 회신을 시간순으로 전달합니다. 예를 들어 영어 답변에 “한글로 번역”이라고 답장할 수 있습니다. 기록이 없으면 Telegram이 제공한 직전 메시지의 텍스트나 캡션을 사용합니다. 이전 첨부 파일 자체는 다시 보내지 않습니다.
기억 ID는 `telegram:봇ID:사용자ID:채팅ID:토픽ID`이며, `/id` 회신에 표시됩니다.
이 ID를 웹의 기억 탭에 입력하면 같은 기억 목록을 관리할 수 있습니다.

내장 봇은 [Telegram Bot API](https://core.telegram.org/bots/api#getupdates)의 long polling을 사용합니다.
외부에서 접속할 webhook URL이나 추가 수신 포트를 열 필요 없이 서버에서 Telegram HTTPS 연결이 가능하면 됩니다.
같은 토큰으로 실행 중인 기존 봇은 중지하고, webhook이 설정되어 있으면 운영자가 해제한 뒤 사용하세요.
연결 확인은 기존 webhook을 자동 삭제하지 않습니다.

긴 응답은 3,800 UTF-16 코드 단위 이하로 분할하여 일반 텍스트로 회신합니다.
분할 메시지는 같은 채팅·토픽과 원본 요청에 답장하며 순서대로 전송합니다.
전송 제한/일시 오류가 나면 미전송 응답을 디스크에 유지하고 재시도하며 LLM은 다시 호출하지 않습니다.
사용자가 봇을 차단한 경우와 같이 회신할 수 없는 채팅은 오류를 기록하고 다른 요청 처리를 계속합니다.

프롬프트는 한 번에 하나씩 처리합니다. 처리 시작 전에 update ID를 저장하여 재시작 후
기억 저장·삭제 명령을 중복 실행하지 않습니다. **처리 시작 기록 후 결과를 저장하기 전에 프로세스가 종료되면
해당 질문을 자동 재실행하지 않으므로 사용자가 다시 보내야 합니다.** 네트워크 단절 시 회신의 완전한 exactly-once 전송을 보장하지는 않습니다.
수신 중지는 새 요청을 막고 진행 중인 생성은 즉시 강제 종료하지 않습니다. 생성된 회신은 보관했다가 같은 봇으로 수신을 다시 켜면 전송합니다.
현재 프로세스의 처리/전송 건수는 서버 재시작 시 초기화됩니다.

설정과 수신 위치·미전송 회신은 다음 파일에 저장합니다.

- `telegram_settings.json`: 봇 토큰과 허용 ID·모델 설정
- `telegram_state.json`: 마지막 처리 update ID와 미전송 회신
- `telegram_state.json.poll.lock`: 같은 저장소를 사용하는 중복 수신 프로세스 방지
- `telegram_messages.json`: 최근 300건의 수신·회신·오류와 TXT 보관 목록
- `telegram_messages_archive/`: 2MiB 단위로 분리한 이전 기록 TXT
- `telegram_messages.json.lock`: 내역 파일의 프로세스 간 접근 조정

설정/상태는 권한 `0600`으로 원자적으로 저장하고 Git에서 제외합니다. 웹 상태 응답에는 토큰을 반환하지 않습니다.
토큰 입력란을 비워 저장하면 기존 토큰을 유지합니다. 새 토큰을 적용하면 해당 봇의 update ID를 별도로 처리합니다.
`telegram_settings.example.json`은 토큰 없는 초기 설정 예시입니다.

환경 변수:

- `LLM_ROUTING_TELEGRAM_CONFIG`: 설정 파일 경로
- `LLM_ROUTING_TELEGRAM_STATE`: 상태 파일 경로
- `LLM_ROUTING_TELEGRAM_BOT_TOKEN`: 파일에 토큰이 없을 때 사용할 토큰
- `LLM_ROUTING_TELEGRAM_HISTORY`: 수신·회신 내역 파일 경로
- `LLM_ROUTING_TELEGRAM_REPLY_IP`: 회신에 표시할 라우터 IP (비워 두면 서버 네트워크에서 확인한 기본 IP)

서버 시작·재시작 시 봇 토큰이 설정되어 있으면 저장된 `enabled` 값이 false여도 수신을 자동 시작합니다.
웹의 **수신 중지**는 현재 서버 실행 중에 적용되며, 다음 서버 재시작 때는 다시 자동 시작합니다.
토큰이 없으면 API를 호출하지 않고 **봇 토큰 설정 대기** 상태로 기다립니다.
토큰·허용 사용자/메모·모델·수신 위치와 미전송 회신은 보존하며, 환경 변수로만 설정한 토큰을 파일에 복사하지 않습니다.
`bash run.sh`, `start.sh`, 웹 재시작 버튼으로 실행하는 경우 모두 같은 시작 처리를 사용합니다.
관리 API `GET /api/telegram`, `POST /api/telegram/settings`, `POST /api/telegram/test`는 모두 관리자 로그인이 필요합니다.
이 코드는 표준 라이브러리만 사용하므로 별도 Telegram Python 패키지를 설치하지 않아도 됩니다.

## 웹에서 업데이트 후 재시작

관리자 로그인 후 페이지 우측 상단의 **재시작** 버튼을 누르면 다음 순서로 처리합니다.

1. 현재 앱 디렉터리에서 `git pull --ff-only`를 실행합니다.
2. 업데이트가 성공하면 `run.sh`와 서버 코드의 문법을 확인합니다.
3. HTTP 서버와 프록시를 종료하고 텔레그램 수신을 정리합니다.
4. 같은 프로세스에서 `bash run.sh`를 실행합니다. 기존 PID, host·port 환경과 표준 출력 로그 연결을 유지합니다.
5. 브라우저가 새 서버 인스턴스를 확인하면 페이지를 다시 불러옵니다. 로그인 세션은 초기화되므로 다시 로그인해야 할 수 있습니다.

작업 중에는 버튼을 비활성화하며 동시에 들어온 요청도 같은 작업으로 처리합니다.
업데이트 단계의 오류나 제한 시간 초과, 문법 검사 실패가 발생하면 기존 서버를 종료하지 않습니다.
로컬 변경과 원격 변경이 충돌하면 Git 오류를 표시하며 자동 stash·reset·merge를 하지 않습니다.
페이지에 단계와 오류를 표시하고 상세 실행 결과는 `logs/restart.log`에 남깁니다.
`LLM_ROUTING_LOG_DIR`를 지정했다면 해당 로그 디렉터리를 사용합니다.

Git 인증은 서버 프로세스의 기존 SSH 키 또는 credential 설정을 사용합니다.
웹 작업에서 대화형 비밀번호 입력은 받지 않으며 `git pull`은 최대 120초 동안 기다립니다.
새 코드를 실행할 의존성과 Git 인증은 서버에 준비되어 있어야 합니다.
재시작 시 처리 중인 요청은 중단될 수 있습니다. 프로세스 교체 뒤 새 코드 실행이 실패하면
`restart.log`와 기존 서버 실행 로그를 확인하고 수동으로 `bash run.sh`를 실행하세요.

관리 API는 `POST /api/server/restart`(업데이트·재시작 요청),
`GET /api/server/restart`(진행 상태)이며 모두 관리자 로그인이 필요합니다.
요청 본문에서 실행 명령이나 경로를 받지 않습니다.
공개 `/health`의 `instance_id`는 재시작 전후 프로세스를 구분하기 위한 값입니다.

이 버튼 코드를 처음 배포할 때는 기존 실행 서버를 한 번 수동 재시작해야 새 버튼과 API가 반영됩니다.


### 텔레그램 수신 내역과 식별 정보

텔레그램 탭의 **수신 메시지와 회신**에서 보낸 사람·사용자 ID·채팅/토픽·봇 이름·수신 원문과
회신 미리보기를 확인합니다. 처리 중, 회신 완료, 허용 안 됨, 처리 제외, LLM 오류,
전송 재시도·실패 등을 구분하여 표시합니다. 그룹에서 봇을 부르지 않은 메시지도 수신된 경우 제외 사유를 남깁니다.
탭을 연 동안 5초마다 바뀐 내역을 확인하며, 25개씩 페이지를 이동할 수 있습니다.

웹에는 최근 최대 **300건**만 표시합니다. 300건을 넘어간 오래된 기록은
`telegram_messages_archive/telegram_messages.000001.txt`처럼 번호가 붙은 UTF-8 TXT로 보관합니다.
TXT는 파일당 실제 크기 **최대 2MiB(2,097,152바이트)**로 분리합니다.
웹 기록 JSON과 보관 TXT의 합계는 **최대 300MiB(314,572,800바이트)**로 관리하며,
한도를 넘으면 번호가 가장 오래된 TXT부터 삭제합니다. 웹에는 TXT 기록을 다시 합쳐 표시하지 않습니다.

웹 회신 미리보기는 최대 8,000자이고 긴 경우 일부 미리보기임을 표시합니다.
새로 저장한 회신은 내역 저장소와 TXT에는 전체 내용을 보관하며, Telegram의 실제 분할 회신도 자르지 않습니다.
기존 버전에서 이미 미리보기로 잘라 저장한 과거 기록의 누락된 내용은 복원할 수 없습니다.
300건의 활성 JSON은 2MiB보다 커질 수 있으며, 이 크기도 전체 300MiB 한도에 포함됩니다.
탭에서 웹 JSON·TXT·전체 사용량, 자동 정리된 파일 수와 TXT 파일별 크기를 확인할 수 있습니다.
파일은 권한 0600으로 저장하고 Git에서 제외하며, 관리자 로그인 없이 조회할 수 없습니다.
봇 토큰 형태의 문자열과 현재 봇 토큰은 기록과 오류·회신에서 마스킹합니다.

일반 회신, 기억 명령 결과, ID·사용법 안내와 오류 회신 모두 다음 식별 정보를 포함합니다.
분할 회신의 각 메시지에도 같은 정보를 넣습니다.

```text
라우터 IP: 192.168.1.10:4004
봇: BerePi Router (@my_router_bot)
LLM 주소: 192.168.1.20:26000

ok
```

LLM을 호출한 경우 선택된 모델 서버의 주소를 함께 표시합니다. 기억 저장·삭제나 입력 오류처럼
LLM을 호출하지 않는 경우에도 라우터 IP와 봇 이름은 표시합니다.
NAT·리버스 프록시 환경에서 다른 주소를 표시하려면 `LLM_ROUTING_TELEGRAM_REPLY_IP`를 지정하세요.
공인 IP를 외부 서비스에서 자동 조회하지 않습니다.

LLM 제한 시간 초과, 실패 응답, 빈 응답, 알 수 없는 명령과 지원하지 않는 입력은 같은 채팅으로 오류를 회신합니다.
허용되지 않은 채팅에는 전송하지 않고 웹에 거부 사유를 표시합니다.
Telegram 자체의 인증·통신·전송 오류로 회신이 불가능한 경우에는 웹의 오류/전송 상태를 확인하세요.
일시 오류는 저장된 회신을 재시도하며 LLM을 다시 실행하지 않습니다.
재시작 후 미전송 회신은 이어 보내고, 복구할 회신이 없는 진행 중 기록은 중단 오류로 표시합니다.

**웹페이지에 표시되는 테스트 절차:**

1. 토큰 저장 → 연결 확인 → 수신 시작 후, 표시된 봇 링크를 엽니다.
2. `/id`를 보내 받은 사용자 ID와 관리용 메모를 입력하고 **추가**를 누릅니다.
3. `/ask 다른 내용 없이 ok만 회신해 주세요`를 전송합니다. IP·봇 이름과 `ok` 회신, 웹 수신/회신 기록을 확인합니다.
4. `/unknown`으로 입력 오류 회신과 웹 오류 표시를 확인합니다. 이 테스트는 LLM을 호출하지 않습니다.
5. 그룹에서는 `@봇이름 질문` 또는 `/ask@봇이름 질문`을 사용합니다.

수신 내역 API는 `GET /api/telegram/messages?page=1`이며 관리자 로그인이 필요합니다.


### 허용 사용자 ID와 메모 관리

텔레그램 탭의 **허용 사용자 ID 관리**에서 다음 작업을 수행합니다.

- **추가**: `/id`에서 확인한 숫자 ID 하나와 메모를 입력합니다. 같은 ID는 중복 추가할 수 없습니다.
- **리스트 확인**: 허용 사용자 수와 ID·메모를 표로 확인합니다. **목록 새로고침**으로 다시 불러올 수 있습니다.
- **메모 수정**: 행의 버튼을 누르면 해당 ID의 메모를 편집할 수 있습니다. **메모 수정 저장**으로 반영하며 빈 메모도 저장할 수 있습니다.
- **삭제**: 해당 ID의 허용과 관리용 메모를 제거합니다.

작업은 즉시 저장되며 별도의 봇 설정 저장이나 서버 재시작이 필요하지 않습니다.
대기 중인 getUpdates 요청이 있더라도 수신 메시지를 처리할 때 최신 허용 목록을 다시 확인합니다.
메모는 최대 1,000자, 여러 줄을 지원하는 관리자용 정보이며 LLM 요청에 포함하지 않습니다.
목록 갱신은 작성 중인 메모를 덮어쓰지 않으며, 봇 토큰·모델 설정 저장도 사용자 목록을 덮어쓰지 않습니다.

기존 `allowed_user_ids` 목록은 그대로 읽어 오고 메모가 없던 사용자는 빈 메모로 표시합니다.
ID와 메모는 `telegram_settings.json`에 저장되어 재시작 후에도 유지됩니다.
사용자 편집은 환경 변수에만 있는 봇 토큰을 파일로 복사하지 않습니다.

```json
{
  "allowed_user_ids": ["123456789", "987654321"],
  "allowed_user_notes": {
    "123456789": "운영 관리자",
    "987654321": "개발 서버 테스트 담당"
  }
}
```

관리자 전용 API:

- `GET /api/telegram/users`: ID·메모 목록 조회
- `POST /api/telegram/users`: `action` (`add`, `update`, `delete`), `user_id`, `note`로 항목 관리

```json
{"action":"add","user_id":"123456789","note":"운영 관리자"}
```

기존 설정 API의 `allowed_user_ids` 일괄 변경도 지원합니다. 남아 있는 ID의 메모는 유지하고,
목록에서 제거한 ID의 메모는 함께 제거합니다. 메모를 추가해도 해당 ID를 별도로 허용 목록에 등록하지 않으면 권한이 부여되지 않습니다.


### 텔레그램 TXT 보관과 용량 관리

TXT는 UTF-8 JSON Lines 형식으로 수신 원문·회신·오류·사용자/채팅/봇 정보와 보관 시각을 저장합니다.
`snapshot`은 웹에서 빠진 기록이며, 이미 TXT로 이동한 항목의 늦은 회신·상태 변경은
`update` 이벤트에 해당 항목의 최신 전체 내용을 덧붙입니다.
한 기록이 2MiB를 넘으면 여러 파일에 이어서 저장하되 UTF-8 문자를 중간에서 자르지 않습니다.
전체 기록을 읽을 때는 파일 번호 순으로 이어서 읽으세요. 용량 제한으로 가장 오래된 파일이 정리되면
남은 첫 파일의 앞부분이 기록 중간에서 시작할 수 있습니다.

TXT를 먼저 디스크에 저장한 뒤 최근 기록 JSON을 교체하므로 중단 시 원본이 먼저 사라지지 않습니다.
실패한 쓰기의 미완료 꼬리와 파일은 다음 접근에서 정리하며, 정리가 중단되었더라도 최신 JSON의
보관 목록을 기준으로 다시 처리합니다. 오래된 파일 삭제는 JSON의 새 보관 목록이 저장된 뒤 실행합니다.
보관 파일의 용량 한도와 전체 내역 크기는 저장 작업 완료 상태를 기준으로 적용합니다.

기존 `telegram_messages.json`의 기록은 그대로 읽어 오며, 300건을 넘는 시점부터 자동으로 TXT에 이동합니다.
백업·복원할 때는 서버를 정지하고 **JSON과 TXT 보관 폴더를 함께** 처리하세요.
JSON에는 TXT의 보관 목록이 있으므로 TXT만 복사해서 JSON을 대체할 수는 없습니다.
`LLM_ROUTING_TELEGRAM_HISTORY`로 경로를 바꾸면 같은 디렉터리에 `<JSON 파일명에서 확장자를 뺀 이름>_archive` 폴더를 사용합니다.
이 300MiB 한도는 수신·회신 내역 JSON과 TXT 보관에 적용되며, 봇 설정이나 미전송 회신 캐시·기억 DB는 별도입니다.

### 기억 원본 조회

`기억내용 원본` 또는 `기억 내용 원본`은 같은 기억 ID의 저장된 원문을 LLM 호출 없이 반환합니다.
저장 형식은 기존 SQLite를 유지합니다. 항목의 원문과 줄바꿈을 보존하고, 텔레그램에서는 긴 회신을 여러 메시지로 나눕니다.
기존 `기억내용`은 LLM 요약으로 동작합니다. 원본 조회도 먼저 접수 안내를 보냅니다.

기억 조회 명령에는 “기억 내용을 확인 중입니다. 잠시 기다려 주세요.”라는 안내를 먼저 회신합니다.
변경 코드를 실행 서버에 반영하고 라우터를 재시작해야 새 안내가 적용됩니다.

`기억해 내용`에는 “기억하겠습니다. 저장 중이니 잠시 기다려 주세요.”를 먼저 보내고, 저장 성공 또는 오류를 별도로 회신합니다.

`저장킬`은 `기억킬`의 별칭입니다. 삭제 요청에는 확인 중이라는 안내를 먼저 보내며, 승인 명령에는 삭제 진행 안내를 보냅니다. 실제 삭제는 기존 확인 코드 검증 후에만 실행합니다. 취소 명령은 취소 처리 안내를 보냅니다.

봇 멘션·답장 없이 받은 일반 그룹 메시지(처리 제외)는 수신 후 8일이 지나면 최근 목록과 TXT 보관에서 자동 제거합니다. 정리는 수신 루프 또는 웹 내역 조회 시 최대 한 시간 간격으로 수행하며, 정상 요청·회신과 다른 오류 기록은 이 만료 대상에 포함하지 않습니다.

### 텔레그램 사진 기억 및 검색

사진·캡처에 `기억해` 또는 `기억해 영수증`이라는 설명을 붙여 보내면 OCR 확인 없이
먼저 “사진으로 저장하겠습니다.”라고 알린 뒤 비전 모델로 글자를 추출하고, 원본 이미지와 OCR TXT를 별도 파일로 저장합니다.
사진을 먼저 보낸 경우 OCR 확인 대기 중 같은 사용자·채팅·토픽에서 `기억해`를 보내도 됩니다.
JPG·PNG·GIF·WebP, 원본 최대 20 MiB를 지원하며 OCR에는 이미지 지원 모델이 필요합니다.
OCR 실패 시 기억으로 등록하지 않고 임시 원본을 제거하며 오류를 회신합니다.

`기억사진`으로 전체 목록을, `기억사진 영수증`으로 관련 사진을 조회합니다. 한 번에 최근 사진 10장씩 보내며 `기억사진 페이지 2`, `기억사진 영수증 페이지 2`로 다음 페이지를 볼 수 있습니다. 기존 `사진 검색 영수증` 또는 `사진 내용에서 영수증 검색해줘`도 지원합니다.
OCR 원문과 사진 설명에서 공백으로 구분한 모든 검색어가 포함된 항목을 찾아,
OCR 내용과 해당 사진 원본을 회신합니다. 자연어 의미 검색이 아닌 대소문자 무관 부분 문자열 검색입니다.
검색은 같은 기억 ID 범위에서 수행하며, 결과가 없으면 안내합니다.
사진도 `기억내용 원본` 및 기존 기억 탭에서 OCR 원문을 조회할 수 있습니다.

각 분류 아래의 `images/<사용자 해시>/`, `ocr/<사용자 해시>/`, `metadata/<사용자 해시>/`에 원본과 OCR TXT, 연결 정보를 나누어 저장합니다. 사용자 폴더명은 기존 기억 ID의 SHA-256 해시입니다.
이미지 파일은 DB의 2 MiB 분할 대상에 포함하지 않습니다. 백업 시 전체 memory 디렉터리를 함께 보관하세요.
사진 OCR 결과는 최근 1,000건, TXT 파일당 최대 2MiB·총 500MiB, 사진 원본은 총 10GiB로 문서 보관소와 동일한 기준을 적용합니다. 사진 보관소 한도는 문서 보관소와 별도로 집계합니다. 한도를 넘으면 오래된 것부터 정리합니다. 원본만 용량 정리된 경우 OCR TXT와 기억은 남으며 조회 시 재업로드를 안내합니다. 처리 중인 사진 원본은 1시간 동안 용량 정리에서 보호합니다.

`기억사진 삭제 영수증`은 원본·OCR TXT·기억을 함께 삭제하고, `기억사진 원본삭제 영수증`은 OCR TXT와 기억을 남기고 원본만 삭제합니다. `영수증` 대신 `전체`도 사용할 수 있습니다. 먼저 대상과 범위를 표시하고 `기억사진 삭제확인 확인코드`를 받은 뒤 실행합니다. `기억사진 삭제취소 확인코드`로 취소하며 코드는 같은 기억 ID에서만 10분간 유효합니다. 기존 `기억킬` 확인 삭제도 연결된 사진 원본과 OCR TXT를 함께 정리합니다. 기존 사진 기억은 조회·삭제 시 ID를 유지한 채 별도 TXT 보관으로 이전합니다.
사진 검색 전송 실패는 웹 수신 내역의 전송 오류에 표시되며, 검색 명령을 다시 보내면 재시도할 수 있습니다.

### PDF 처리 진행 및 최종 통합 재시도

텔레그램은 PDF의 전체 페이지 수와 처리 완료 페이지·구간 수, 각 구간의 시작·완료,
최종 통합의 시도 번호와 실패 원인을 별도 진행 메시지로 보냅니다. 안내 전송 오류는 처리를 중단하지 않습니다.
최종 통합은 기본 최대 3회, 모델 호출당 600초를 사용하며 기존 반복 모델의 100초 단축 제한을 적용하지 않습니다.
환경 변수 `LLM_ROUTING_PDF_FINAL_ATTEMPTS`(1~5), `LLM_ROUTING_PDF_FINAL_TIMEOUT`(180~1800초)으로 조절합니다.
대체 모델이 있으면 한 시도 안에서도 순서대로 호출하므로 전체 시도 시간은 더 길어질 수 있습니다.
모든 최종 시도가 실패하면 완료된 모든 구간의 중간 요약과 상세 오류를 회신하며,
최종 통합 미완료 및 `pdf_summary.complete=false`로 표시합니다.
원인 오류 체인·대상별 실패 사유를 보존하고 비밀번호·토큰 등의 노출을 줄이도록 가립니다.

## 파일 요약·정보 추출 탭

관리자 로그인 후 **파일 요약·추출** 탭에서 파일 하나를 선택하고 전체 요약 또는 정보 추출을 실행합니다.
정보 추출은 `날짜, 담당자, 금액, 마감일을 표로 추출하고 근거 페이지 표시`처럼 항목을 입력합니다.
대상 서버·모델·호출 제한 시간을 선택할 수 있으며, 비워 둔 대상은 자동 라우팅합니다.
지원 형식은 기존 첨부 처리와 같은 PDF·HWPX·PNG/JPEG/GIF/WebP·UTF-8 텍스트이며 파일당 최대 20MiB입니다.
PDF 텍스트 추출은 서버 Poppler, 이미지와 스캔 PDF는 비전 모델이 필요합니다.
20페이지 초과 PDF는 자동으로 구간 처리합니다. 정보 추출 작업은 각 구간에서 추출한 필드값과
근거 페이지를 다시 요약하지 않고 합쳐서 반환합니다. 요약 작업은 기존 최종 통합·재시도를 사용합니다.

작업은 백그라운드에서 실행하며 최대 4건까지 접수합니다. 페이지를 새로 열어도 최근 작업의
진행 상황을 다시 조회할 수 있습니다. 서버 프로세스가 종료되어 중단된 작업은 오류로 표시하며 다시 업로드해야 합니다.
중간 결과만 얻은 PDF는 **최종 통합 미완료**로 구분해 저장합니다.
저장된 결과는 페이지별 목록에서 원문 보기·TXT 다운로드·원본 다운로드를 제공합니다.

- 결과는 **최근 1,000건**, TXT 합계 **500MiB** 이내로 보관합니다. 어느 한도를 먼저 넘든 오래된 결과 전체를 제거합니다.
- 결과 원문은 UTF-8 `.txt`로 저장합니다. 파일당 최대 **2MiB**이며 큰 결과는 여러 파일에 나누고 조회·다운로드 시 복원합니다.
- 업로드 원본은 합계 **10GiB** 이내로 보관하며, 한도 초과 시 업로드 순서가 오래된 원본부터 삭제합니다.
- 처리 중인 원본은 삭제하지 않습니다. 보호된 원본 때문에 새 업로드가 한도에 들어오지 않으면 오류로 안내합니다.
- 원본 자동 정리와 결과 보관은 별개입니다. 원본이 삭제되어도 결과 TXT는 유지하며 UI에 **원본 자동 정리됨**을 표시합니다.
- 저장 용량과 자동 정리 건수는 탭에서 확인할 수 있습니다. 이 보관소는 기존 `기억해` 기억 ID와 별도로 관리하는 관리자 공용 문서 보관소입니다.

기본 저장 위치는 `document_library_data/`이며 `LLM_ROUTING_DOCUMENT_DIR`로 변경할 수 있습니다.
`uploads/`는 원본, `results/`는 TXT, `index.json`은 작업·보관 인덱스입니다.
보관 데이터는 Git에서 제외합니다. 백업·복원 시 라우터를 정지하고 이 디렉터리 전체를 함께 보관하세요.
새 API는 관리자 세션 인증을 사용하며 `/api/documents`, `/api/documents/jobs`,
`/api/documents/jobs/<id>`, `/api/documents/results/<id>`,
`/api/documents/results/<id>/download`, `/api/documents/uploads/<id>`로 접근합니다.

## 서비스 탭의 실행 요청·GPU 표시

**서비스 → 현재 LLM 요청과 실행 GPU**에서 이 라우터의 요청 큐에 들어간 작업을 확인합니다.
모델별 Active 집계와 별개로 요청 프롬프트, 기능·PDF 구간/시도 단계, 호출 서버,
라우터에 설정된 GPU 번호·이름, 실제 호출 직전에 결정된 모델명, 모델 호출 시작 시각,
경과 시간과 큐 대기 시간을 표시합니다. 모델 호출 전에는 전처리·모델 선택 상태로 구분합니다.
요청 목록은 2초마다, 화면의 경과 시간은 매초 갱신합니다.

프롬프트 테스트/API, 전체 모델 비교, 텔레그램, 기억 요약, 파일 요약·정보 추출,
PDF 구간·최종 통합, 이미지 OCR·사진 기억, GCP·Bedrock 호출을 기능별로 집계합니다.
로컬에서 끝나는 기억 저장·원본 조회·삭제는 GPU 모델을 호출하지 않으므로 실행 LLM 목록에 나타나지 않습니다.
최근 완료·오류 요청은 최대 50건을 서버 메모리에 유지하며 재시작하면 초기화됩니다.
프롬프트는 현재 사용자 메시지의 텍스트를 최대 8,000자까지 표시하고 잘린 경우 표시합니다.
이미지 바이너리나 대화 전체·시스템 메시지를 표시하지 않으며, 알려진 서버 암호와 토큰 표기를 가립니다.

이 목록은 관리자 세션이 필요한 `GET /api/service/activity`에서만 제공합니다.
일반 API 비밀번호로 조회하는 공개 상태 응답에는 요청 프롬프트를 추가하지 않습니다.
GPU 표시는 라우터 선택 설정 기준입니다. 모델 서버가 자동 배치하는 실제 장치 번호나,
이 라우터를 거치지 않고 모델 서버에 직접 보낸 요청의 프롬프트는 확인할 수 없습니다.
실제 GPU가 확인되지 않는 경우 **서버 자동 선택**으로 표시합니다.

파일 요약·추출 목록의 **삭제** 버튼은 확인 창 승인 후 해당 결과 TXT와 업로드 원본을 함께 삭제합니다. 처리 중인 원본은 보호하며, 원본이 이미 자동 정리된 결과도 삭제할 수 있습니다.

**원본만 삭제**는 업로드 파일만 제거하고 요청 프롬프트·요약/추출 결과 TXT·저장 기록을 유지합니다. **전체 삭제**는 기존처럼 결과와 원본을 함께 제거합니다. 각 버튼에서 삭제 범위를 확인한 뒤 실행합니다.

저장된 요약·추출 결과 목록에는 실행 시작·종료 시각, 전처리·큐 대기를 포함한 작업 소요 시간, 사용 모델과 GPU·서버 조합을 보관합니다. PDF 구간과 재시도에서 사용한 모델 조합도 수집하며, 기존 기록에 없던 실행 시간·GPU는 미기록으로 표시합니다. GPU 정보는 라우터 선택 설정 기준이고 서버 자동 배치는 구분합니다.

### 저장된 원본을 파일명으로 재사용

관리자 로그인 상태의 프롬프트 테스트에서 `보고서.hwpx의 담당자와 날짜를 추출해 주세요`처럼
저장된 원본 파일명을 입력하면 파일을 다시 첨부하지 않고 처리합니다.
파일 요약·추출 탭에서도 파일을 선택하지 않고 요청 내용에 파일명을 적어 재처리할 수 있습니다.
한글 파일명은 NFC/NFD 정규화로 비교하며, 같은 이름의 원본이 여러 개면 업로드 시각·크기·ID를 확인하고 번호를 선택합니다.
원본이 삭제된 파일명은 재업로드를 안내합니다. 기존 요약 TXT를 원본 대신 사용하지 않습니다.
재사용은 관리자 공용 문서 보관소에 한하며, 일반 API 비밀번호만으로 공용 원본 접근을 허용하지 않습니다. 텔레그램에서는 아래 허용 목록을 통해 접근합니다.

### 텔레그램에서 저장 원본 재사용

허용된 사용자 ID는 `보고서.hwpx 내용을 요약해 주세요`처럼 파일명을 보내 관리자 문서 보관소의 원본을 재사용할 수 있습니다.
한글 NFC/NFD 차이를 정규화합니다. 동명 원본이 여러 개면 업로드 시각·크기·ID 목록을 회신하며,
같은 사용자·채팅·토픽에서 `파일선택 1`처럼 번호로 선택합니다. `파일선택 취소`로 취소할 수 있고 10분간 유효합니다.
선택 대기는 서버 재시작 후에도 유지하지만, 만료·취소 후 자동으로 실행하지 않습니다.
삭제된 원본이나 선택 중 삭제된 파일은 다시 업로드하도록 안내하며 다른 동명 파일로 임의 대체하지 않습니다.
이 기능은 허용된 텔레그램 사용자에게 관리자 공용 원본 보관소 접근을 제공합니다. 기존 사용자·채팅 허용 목록을 먼저 확인하세요.

문서 처리 결과 제목과 저장된 요약·추출 결과 목록에는 모델이 보고한 출력 토큰 수를 표시합니다. OpenAI 계열 `usage.completion_tokens`/`usage.output_tokens`와 Ollama `eval_count`를 저장합니다. 긴 PDF는 성공한 구간·중간 통합·최종 통합 호출의 출력 토큰을 합산합니다. 호출 중 사용량이 미제공된 경우와 기존 기록은 `미기록`으로 표시하며 문자 수로 추정하지 않습니다.

텔레그램 탭의 **사진 기억 보관 한도**에서 보관 건수, TXT 파일당 MiB, TXT 전체 MiB, 사진 원본 전체 MiB를 조정할 수 있습니다. **한도 변경**을 누르면 접속 메인 암호 입력란이 열리고, **암호 확인·적용** 시마다 서버에서 메인 암호를 다시 검증합니다. 로그인 세션만으로 변경할 수 없으며 암호는 설정 파일에 저장하지 않습니다. 한도는 사진 보관소의 `limits.json`에 저장되어 재시작 후에도 유지됩니다. 한도를 낮추면 오래된 자료부터 즉시 정리하고 큰 TXT는 새 파일당 한도로 다시 나눕니다. 처리 중인 원본 보호로 즉시 정리되지 않은 용량은 다음 저장·조회 시 재정리됩니다.

기억 탭의 **해야 할 일 기억 보관 한도**에서는 공용 기억 DB의 파일당 용량과 할 일 원문 전체 용량(MiB)을 변경합니다. 원문 전체 용량은 모든 기억 ID의 텍스트를 합산하며 사진 OCR은 제외하고, `0`은 기존과 같은 무제한입니다. 전체 한도를 초과하면 새 할 일 저장만 거절합니다. 기존 할 일은 자동 삭제하지 않으며 `기억킬`의 확인 삭제를 통해 관리합니다. 파일당 한도는 64KiB~64MiB이고 사진 OCR을 포함한 공용 기억 DB에 적용됩니다. 기존 DB 파일보다 낮은 한도는 거절하므로 먼저 기억 삭제로 실제 파일 용량을 줄여야 합니다. 작은 파일·0바이트 파일을 유지하는 기존 정책은 그대로 적용합니다.

파일 요약·정보 추출 탭의 **문서 요약·추출 보관 한도**에서는 보관 건수, TXT 파일당 MiB, TXT 전체 MiB, 원본 전체 MiB를 변경합니다. 적용 시 오래된 결과·원본을 정리하고 기존 TXT를 새 파일당 한도로 재분할합니다. 결과 ID와 원문 내용은 유지합니다. 처리 중인 원본은 보호하며 해당 용량보다 낮게 변경하려면 작업 완료 후 다시 시도해야 합니다. 두 설정 모두 매 변경마다 접속 메인 암호를 요구하며 로그인 세션이나 API 비밀번호만으로는 변경할 수 없습니다. 암호를 저장하지 않고, 할 일 설정은 기억 DB 옆 `<DB파일명>.limits.json`, 문서 설정은 문서 보관소의 `limits.json`에 저장되어 재시작 후에도 적용됩니다.

### 통합 호출 히스토리

관리자 히스토리 탭은 적용 이후 라우터의 모델 실행 시도와 Ollama 프록시의 생성·채팅 요청을 최근 10,000건까지 로그 디렉터리의 `calls.sqlite3`에 보관합니다. 최신 사용자 프롬프트와 회신 또는 오류를 25건씩 조회합니다. 경로와 작업 필터는 겹칠 수 있습니다. 텔레그램 사진 기억 OCR은 텔레그램과 이미지 OCR에서 모두 찾을 수 있습니다. PDF 분할과 모델 전환은 호출별로 기록합니다. 원본 첨부 파일과 인증 헤더는 저장하지 않습니다.

프롬프트 테스트의 대화 문맥 사용 및 초기화와 독립적으로 기록합니다. 이전 대화는 ‘웹 대화 기록 (기존 히스토리)’에서 조회합니다. 모델을 호출하지 않는 기억 명령이나 봇 안내는 텔레그램 탭에서 확인합니다.

### 텔레그램 명함 저장

- 사진 또는 앨범 첫 사진의 설명에 `기억해 명함 "https://example.org/event"`를 입력하면 첨부 사진별로 OCR을 수행합니다. URL은 출처로만 저장하며 생략할 수 있습니다. 같은 앨범의 설명 없는 후속 사진에만 첫 명령을 적용합니다.
- 사진 없이 위 명령을 보내면 공개 HTTP(S) 이미지 또는 정적 HTML(최대 2 MiB)에서 중복 주소를 제외하고 10장씩 처리합니다. 남은 사진은 매번 확인 후 가져옵니다. 같은 채팅·토픽에서 요청자가 1시간 이내에 회신 아래 **명함 계속** 또는 **명함 중지** 버튼을 누르세요. 같은 명령을 직접 입력해도 됩니다. 버튼은 한 번만 사용할 수 있습니다. 새 URL 수집을 시작하면 기존 대기 목록을 대체합니다. 중지하거나 시간이 지나도 이미 저장한 사진은 유지됩니다. 내부망, 로그인, 자바스크립트 실행은 지원하지 않습니다. 이미지당 최대 20 MiB이며 명함 여부는 모델이 판별합니다.
- 명함 분류 SQLite의 `business_cards`에 원문, 이름, 회사명, 직급, 전화번호, 이메일, 주소, 출처 URL 및 가져온 이미지 URL을 보관합니다. URL 전체가 저장되므로 인증 토큰이 포함된 주소는 사용하지 마세요.
- `기억사진 명함 홍길동`으로 검색하거나 기억 관리 탭의 명함 분류에서 확인합니다. OCR 삭제 시 명함 필드도 삭제됩니다.


### 구형 DB 백업·복원 CLI (util)

#### Git clone 없이 curl로 CLI 받기

`util/download_legacy_db_tools.sh`가 CLI 세 파일과 필수 `reliable_layer` 모듈·README를 함께 받습니다. CLI Python 파일 하나만 다운로드하면 공통 모듈이 없어 실행되지 않으므로 이 스크립트를 사용하세요. Linux/macOS의 Bash, curl, Python 3.10 이상이 필요하며 Git·pip 설치는 필요하지 않습니다.

```bash
mkdir -p "$HOME/llm-db-tool-download"
cd "$HOME/llm-db-tool-download"

curl --fail --show-error --location --retry 3 \
  'https://raw.githubusercontent.com/jeonghoonkang/BerePi/master/apps/deeplearning/LLM/llm_routing/util/download_legacy_db_tools.sh' \
  --output download_legacy_db_tools.sh

bash download_legacy_db_tools.sh --dest "$HOME/llm-memory-tools"

python3 "$HOME/llm-memory-tools/util/backup_legacy_db.py" --help
python3 "$HOME/llm-memory-tools/util/restore_legacy_db.py" --help
python3 "$HOME/llm-memory-tools/util/migrate_legacy_backup.py" --help
```

기본은 `master`이며 GitHub API로 커밋 SHA를 조회한 뒤 모든 파일을 그 커밋에서 받습니다. 브랜치·태그·40자리 커밋 SHA를 `--ref`로 지정할 수도 있습니다. 지정한 버전에는 CLI 및 공통 모듈이 있어야 합니다. 설치 경로가 이미 있으면 중단하므로 다시 받을 때는 `--dest "$HOME/llm-memory-tools-v2"`처럼 새 경로를 지정하세요. 다운로드 파일 목록·커밋은 설치 폴더의 `DOWNLOAD_INFO.json`에 기록됩니다. 스크립트는 Python 문법만 검사하고 다운로드한 DB 명령을 자동 실행하지 않습니다. GitHub API 접근 제한 또는 다운로드 오류가 나면 설치하지 않고 중단합니다.

저장소가 이미 있다면 다음처럼 바로 실행할 수도 있습니다.

```bash
cd ~/devel_opment/BerePi/apps/deeplearning/LLM/llm_routing
bash util/download_legacy_db_tools.sh --dest "$HOME/llm-memory-tools"
```

다운로드가 끝나면 아래 CLI 예제의 `python3 util/...` 대신 `python3 "$HOME/llm-memory-tools/util/..."` 경로를 사용하세요. DB와 ZIP 경로는 실제 서버 위치로 지정하고, 작업 전에 해당 DB를 사용하는 서버를 종료해야 합니다.

세 실행 파일은 `apps/deeplearning/LLM/llm_routing/util/`에 있습니다. Linux/macOS에서 Python 3.10 이상으로 사용하며 외부 Python 패키지는 필요하지 않습니다. CLI는 웹 로그인 대신 로컬 파일 권한으로 동작합니다. 실행 전 해당 DB를 사용하는 구형 서버·현재 라우터·사진 OCR 작업을 모두 종료하세요. `--server-stopped`는 종료 여부를 사용자가 확인했다는 표시이며 DB·파일 잠금도 확인합니다. 복원에는 `--yes`도 필요합니다.

지원하는 구형 원본은 `explicit_memories` 테이블 또는 분할 `memory_documents` 구조의 SQLite입니다. `--source`와 같은 이름 계열의 `.part-*`, `.category-*` 분할 DB, `*_photos/` 사진·OCR·메타데이터와 `.limits.json`을 함께 처리합니다. 파일명은 원래 DB 이름을 유지해야 합니다. 임의의 SQL 덤프나 다른 프로그램 DB는 지원하지 않습니다.

**1. 구형 규격 그대로 백업**

```bash
cd /실제/저장소/BerePi/apps/deeplearning/LLM/llm_routing
python3 util/backup_legacy_db.py \
  --source /srv/old-memory/explicit_memory.sqlite3 \
  --output /srv/backups/legacy-memory.zip \
  --server-stopped
```

원본 테이블을 새 규격으로 변환하지 않습니다. SQLite 백업 API로 사본을 만들고 사본에서만 이전 검증을 수행합니다. 생성 시각·체크섬·원본 DB 이름을 ZIP에 기록하고 메모 수를 출력합니다. 이미 존재하는 출력 파일은 덮어쓰지 않습니다. 새 구조 `memory/`가 함께 있다면 이 명령은 **남아 있는 구형 파일만** 백업하며 `current_layout_exists: true`를 출력합니다. 현재 운영 중인 새 DB를 백업하려면 웹의 지금 백업을 사용하세요. 생성 ZIP도 2 GiB 한도입니다.

**2. 구형 백업을 구형 규격 그대로 복원**

```bash
python3 util/restore_legacy_db.py \
  --backup /srv/backups/legacy-memory.zip \
  --source /srv/restored-old/explicit_memory.sqlite3 \
  --server-stopped --yes
```

대상은 구형 DB 전용 디렉터리여야 합니다. 기존 구형 DB가 있으면 대상 디렉터리의 옆에 `restored-old.before-restore-<고유값>.zip`으로 먼저 자동 백업합니다. 검증 후 폴더를 교체하며 원래 테이블·분할 파일 규격을 유지합니다. 새 규격 `memory/`나 다른 업무 파일이 있는 디렉터리는 거절합니다. 앱 코드 디렉터리 자체를 대상으로 지정하지 마세요. 복원 후 이 데이터를 새 라우터로 열면 자동 이전될 수 있으므로 구형 규격을 유지하려면 구형 프로그램에서 사용하세요.

**3. 구형 백업을 새 규격으로 이전·복원**

```bash
python3 util/migrate_legacy_backup.py \
  --backup /srv/backups/legacy-memory.zip \
  --source /srv/new-memory/explicit_memory.sqlite3 \
  --server-stopped --yes
```

ZIP 검증 후 임시 사본을 현재의 분류별 `memory/` 구조로 변환합니다. 대상의 현재 상태는 일반 복원과 동일하게 `memory.backup-<고유값>/`에 자동 백업한 뒤 교체합니다. 신규 대상이면 빈 저장소를 생성하고, 기존 구형 대상이면 먼저 안전한 자동 이전 절차로 보존합니다. 원본 ZIP과 원본 구형 DB는 변경하지 않습니다. 두 복원 CLI는 위 1번에서 생성한 ZIP 및 기존 웹의 **구형 DB 이전 백업**에서 다운로드한 ZIP을 지원합니다. 새 규격 백업을 구형 규격으로 역변환하지는 않습니다.

출력은 생성 시각·건수·자동 백업 경로 등을 포함한 JSON이며 실패 시 종료 코드 1입니다. 각 파일의 `--help`로 옵션을 확인할 수 있습니다. 충분한 여유 공간을 준비하세요. CLI는 서버의 데이터 디렉터리에 직접 접근하므로 신뢰할 수 있는 로컬 관리자만 실행해야 합니다.

#### tinyos 계정의 실제 저장소 경로로 실행하는 예

먼저 DB를 사용하는 LLM Routing·구형 서버·OCR 작업을 종료하세요. `--server-stopped` 옵션이 서버를 자동으로 종료해 주지는 않습니다. 아래 예시는 같은 Bash 세션에서 순서대로 실행합니다.

```bash
ROUTING_DIR="$HOME/devel_opment/BerePi/apps/deeplearning/LLM/llm_routing"
LEGACY_DB="${LLM_ROUTING_MEMORY_DB:-$ROUTING_DIR/reliable_layer/data/explicit_memory.sqlite3}"
BACKUP_ZIP="$HOME/llm-memory-backups/legacy-memory-$(date +%Y%m%d_%H%M%S).zip"

cd "$ROUTING_DIR"
mkdir -p "$HOME/llm-memory-backups"
```

`LLM_ROUTING_MEMORY_DB` 환경 변수가 현재 셸에 설정되어 있으면 그 값을 사용하고, 없으면 라우터 기본 경로를 사용합니다. systemd 등 별도 실행 환경에서 DB 경로를 지정했다면 `LEGACY_DB`를 그 경로로 직접 바꾸세요. 이 경로의 **구형 SQLite 파일이 실제로 있어야** 1번을 실행할 수 있습니다.

**1) 구형 DB 백업 ZIP 생성**

```bash
python3 util/backup_legacy_db.py \
  --source "$LEGACY_DB" \
  --output "$BACKUP_ZIP" \
  --server-stopped
```

결과 JSON의 `backup`, `created`, `memory_count`를 확인하세요. 이미 새 규격으로 운영 중인 경우 남아 있는 구형 파일만 백업하며, 현재 새 DB 전체 백업은 웹에서 실행해야 합니다.

**2) 위 ZIP을 별도 디렉터리에 구형 규격으로 복원**

```bash
python3 util/restore_legacy_db.py \
  --backup "$BACKUP_ZIP" \
  --source "$HOME/llm-memory-restored-old/$(basename "$LEGACY_DB")" \
  --server-stopped --yes
```

원본 저장소 대신 별도의 구형 DB 전용 디렉터리에 복원합니다. 이 대상에 기존 구형 DB가 있으면 자동 백업 ZIP을 만든 뒤 교체합니다.

**3) 위 ZIP을 현재 라우터 DB 경로에 새 규격으로 복원**

```bash
python3 util/migrate_legacy_backup.py \
  --backup "$BACKUP_ZIP" \
  --source "$LEGACY_DB" \
  --server-stopped --yes
```

3번은 현재 라우터의 기억을 실제로 교체합니다. 결과 JSON의 `automatic_backup` 경로를 보관하세요. 먼저 시험만 하려면 3번의 `--source`를 `"$HOME/llm-memory-restored-new/$(basename "$LEGACY_DB")"`로 바꾸면 됩니다. 검증 후 운영 DB에 적용하고 LLM Routing을 다시 시작하세요.

이미 보관한 ZIP을 사용한다면 위 준비 단계의 `BACKUP_ZIP`을 해당 파일의 절대 경로로 지정하고 1번을 건너뛰세요. ZIP 내부 원본 DB 이름과 복원 대상 DB의 파일명은 같아야 합니다.
