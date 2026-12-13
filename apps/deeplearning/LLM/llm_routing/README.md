# LLM Routing

외부에서 들어오는 prompt 요청을 여러 LLM 서버 중 하나로 전달하고, 받은 결과를 요청한 클라이언트로 되돌려주는 라우팅 서버입니다.
openai, ollama api 를 지원 합니다. 

## 기능

- 프롬프트 테스트에서 캡처 이미지를 Ctrl+V/Cmd+V로 붙여넣거나 이미지·UTF-8 텍스트 파일을 업로드할 수 있습니다. 클립보드 읽기 버튼은 HTTPS/localhost와 브라우저 권한이 필요하며, 일반 붙여넣기도 지원합니다. 첨부 목록에서 미리보기·개별 삭제·전체 삭제가 가능합니다.
- 첨부는 최대 10개·합계 20 MiB입니다. PNG/JPEG/WebP/GIF 이미지는 비전 지원 Ollama/OpenAI/vLLM 모델에 전달하고, 텍스트 파일은 이름과 함께 현재 프롬프트에 포함합니다. 전송과 전체 모델 비교 모두 적용되며, 히스토리를 켜도 현재 이미지가 유지됩니다. 이미지 미지원 모델은 처리에 실패할 수 있습니다. 현재 Bedrock/Google AI Studio 연결은 이미지 요청을 명시적인 오류로 처리합니다.
- 첨부 원본과 파일 내용은 웹 UI의 대화 히스토리 저장에서 제외하며, 후속 요청에 필요하면 다시 첨부해야 합니다. 첨부는 삭제할 때까지 다음 전송에도 포함됩니다. 모델 서버 자체 로그·저장 정책은 별도로 적용됩니다.
- 웹 UI에서 LLM 리스트 관리: IP 주소, PORT, 모델 이름, GPU 정보, GPU 종류, 접근 ID, PASS
- 각 LLM 상태 표시: GPU 정보, uptime, 처리 prompt 수, queue 상태, pending queue 수, 평균 응답시간
- 서비스 탭: 접속한 prompt 클라이언트 수, 클라이언트별 요청 prompt 수, 초당 질의 수
- 로컬머신 탭: 현재 시스템 CPU 상태, GPU 상태, 접근 로그
- 프롬프트 테스트 탭: 단일 대상 테스트와 활성화된 전체 LLM 대상의 동일 prompt 응답/소요 시간 비교
- API 라우팅: `POST /api/generate` 요청을 Ollama, OpenAI API, vLLM OpenAI 호환 서버로 전달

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
