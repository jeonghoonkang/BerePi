# Qwen / DGX Spark · MacBook Pro / Ollama

Qwen 시작 시 로컬 모델이 있으면 다운로드 생략을 표시하고, 없으면 다운로드 단계·
레이어별 진행률·속도·남은 시간·검증 결과를 출력합니다. Docker의 Python 없는
최소 Ollama 이미지에서는 Ollama 기본 진행 표시를 사용합니다.
[공통 다운로드 표시 안내](../README.md)를 참고하세요.

서비스 시작 안내 마지막에 로컬 시스템의 IPv4 주소, `PORT`, 접근 URL,
OpenAI API URL을 출력합니다. 주소는 컨테이너가 아닌 호스트에서 확인하며,
여러 네트워크 인터페이스가 있으면 여러 주소가 표시될 수 있습니다.
Mac 기본 설정은 `0.0.0.0`으로 모든 IPv4 인터페이스에서 접속을 받으며,
로컬 IP와 LAN 접근 URL을 출력합니다. IP 자동 감지에 실패해도 서비스 실행은 계속합니다.
공통 출력 함수는 상위 디렉토리의 `service_address.sh`를 사용하므로
실행 스크립트와 함께 유지하세요.

## MacBook Pro 14형 (2024년 11월, Apple Silicon)

### Qwen + FLUX.2 Klein 4B 함께 실행 (64GB 이상)

대화·이미지 분석은 Ollama Qwen, 새 그림 생성은 별도 MFLUX 서버가 담당합니다.
최초 한 번은 Python 3.11 이상과 네이티브 Ollama를 준비한 뒤 다음처럼 실행합니다.
`--setup`은 `.venv-flux`에 의존성을 설치한 다음 두 서비스를 시작합니다.

```bash
cd apps/deeplearning/LLM/server/Qwen38-flashnext
./run_mac_with_flux.sh 26000 26010 --setup  # 최초 설치 + 함께 실행
# 이후에는
./run_mac_with_flux.sh 26000 26010
```

기본 바인딩은 두 서버 모두 `0.0.0.0`입니다. Ctrl+C로 이 명령이 시작한 두 서버를
종료하며, 같은 포트의 기존 서비스는 재사용하거나 강제 종료하지 않습니다.
Qwen을 이미 실행 중이면 기존 터미널에서 종료한 후 통합 스크립트를 실행하거나,
다른 터미널에서 아래 명령으로 FLUX만 추가합니다.

```bash
./run_flux_mac.sh 26010 --setup  # 최초 설치가 끝났다면 --setup 생략
./run_mac_with_flux.sh 26000 26010 --dry-run  # 실행/설치 없이 구성 확인
```

FLUX는 **4비트 양자화·4단계·기본 512×512·동시 생성 1개**로 실행합니다.
작업마다 MFLUX 자식 프로세스를 시작하고 끝나면 종료하여 모델 메모리를 반환합니다.
반복 생성 시 적재 시간이 다시 필요하지만 Qwen과 공유 메모리를 사용하는 데 유리합니다.
통합 실행의 Qwen 유휴 적재 시간은 기본 1분이며 `OLLAMA_KEEP_ALIVE`로 조정합니다.
실제 여유 메모리는 다른 앱과 생성 해상도에 따라 달라집니다. 처음에는 512×512로
확인하세요. 현재 개발 환경은 8GB이므로 64GB 장비의 실제 모델 추론은 미검증입니다.

FLUX 서버 시작 시 4비트 모델 캐시를 확인하고, 없는 Hugging Face 모델 파일을
다운로드합니다. 파일별 진행률은 실행 중인 CLI에 실시간 표시되며,
`flux_outputs/startup-model.log`에도 저장됩니다. 캐시 준비 작업은 모델을 한 번
적재해 확인한 뒤 종료하여 메모리를 반환합니다. 이후 `FLUX API ready`가 표시되면
라우터에서 연결할 수 있습니다. 설치·다운로드는 인터넷과 충분한 디스크 공간이
필요하며, 이미 받은 모델은 Hugging Face 캐시에서 재사용합니다.
이미지 생성 중 적재·진행 로그도 CLI와 `flux_outputs/<작업ID>.log`에 함께 표시합니다.

```text
[INFO] Checking FLUX.2 Klein 4B model cache; missing files will download below.
... Hugging Face 파일 다운로드 진행률 ...
[INFO] FLUX model cache ready. Preparation worker exited and released model memory.
[INFO] FLUX API ready: 0.0.0.0:26010; model cache prepared: True.
```

`--setup`의 Python 의존성 설치 로그와 위 모델 다운로드 로그는 별도 단계입니다.
직접 `flux_server.py --skip-model-prepare ...`로 실행하는 경우에만 캐시 준비를
첫 생성 요청으로 미룹니다. 이 경우에도 다운로드 진행률은 CLI와 작업 로그에 표시합니다.
기본 FLUX API 키는 최초 시작 시 권한 `600`인 `flux_api_key.conf`에 자동 생성됩니다.

```bash
cat flux_api_key.conf  # 이 값을 라우터의 이미지 생성 설정 API Key에 입력
```

API 키는 최소 5자를 사용할 수 있습니다. 직접 지정하려면 FLUX를 종료한 뒤
`flux_api_key.conf` 내용을 원하는 5자 이상의 키로 변경하고 다시 실행하세요.
라우터의 이미지 생성 연결 설정에도 같은 키를 입력하고 저장합니다.
파일이 없을 때 자동 생성하는 키는 기존처럼 긴 임의 문자열을 사용합니다.

`llm_routing`을 재시작하고 브라우저를 새로고침한 뒤 **이미지 생성** 탭에서:

1. 등록한 Mac Qwen 서버를 선택하고 **주소 적용**을 누르거나 Mac 실제 IP를 입력합니다.
2. FLUX PORT `26010`, 위 API 키를 입력하고 **연결 저장 및 확인**을 누릅니다.
3. 그림 설명을 입력하고 **이미지 생성**을 누릅니다.
4. 완료된 그림을 미리 보고 **JPG 다운로드**를 누릅니다.

이후 **이전 생성 그림·프롬프트 이어서 사용**을 켠 채 다음 수정 지시를 입력하면,
직전 JPG와 앞선 프롬프트 문맥을 FLUX 편집 모드에 전달합니다. 예를 들어 첫 턴에
`빨간 고양이를 그려 주세요.`, 다음 턴에 `고양이를 파란색으로 바꿔 주세요.`를 입력합니다.
각 결과는 다음 턴의 기준이 되며 **그림 대화 이력**에서 이전 결과를 선택해 분기하거나
프롬프트를 다시 불러올 수 있습니다. **새 그림 대화 시작**은 브라우저 이력·기준만
초기화합니다. 업데이트 적용에는 라우터와 FLUX 서버를 모두 재시작해야 합니다.

라우터가 같은 Mac에서 실행 중이면 IP는 `127.0.0.1`이어도 됩니다.
FLUX 포트를 바꿨다면 라우터 설정도 같은 포트로 변경하세요.
Qwen의 `26000`과 FLUX의 `26010`은 서로 다른 API이며, FLUX를 대화 모델 목록에
등록하지 않습니다. 프롬프트 테스트는 기존처럼 Qwen 대화/이미지 분석에 사용합니다.

브라우저를 새로고침했거나 연결이 끊겼다면 같은 FLUX 연결 설정에서 **최근 생성 확인**을
누르면 마지막 작업을 다시 조회할 수 있습니다. 완료된 작업은 `<작업ID>.json`에
메타데이터를 저장해 서비스 재시작 후에도 복원하고 이어서 편집할 수 있습니다.
완료된 JPG·생성 프롬프트·진단 로그는 `flux_outputs/`에 남습니다. 자동 삭제하지 않으므로
필요 없는 결과는 직접 정리하세요. 라우터는 로그인한 사용자에게만 생성·미리보기·다운로드를
허용하고, FLUX는 API 키를 검사합니다. 두 서비스는 신뢰할 수 있는 LAN에서 사용하세요.

환경 변수: `FLUX_PYTHON`(최초 설치용 Python), `FLUX_VENV`(가상환경),
`FLUX_KEY_FILE`(키 파일), `FLUX_OUTPUT_DIR`(생성 결과), `BIND_HOST`(접속 범위).
설치 의존성은 `requirements-flux.txt`에 지정하며, 실행 기반은
[MFLUX FLUX.2 안내](https://github.com/mflux-community/mflux/blob/main/src/mflux/models/flux2/README.md)와
[공식 Klein 4B 모델](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)을 참고합니다.

### Qwen만 실행

Mac용 실행 파일은 `run_mac.sh`입니다. macOS 14 이상에서 네이티브 Ollama를
실행하여 Apple GPU를 사용합니다. Docker Desktop의 macOS GPU 패스스루는
지원되지 않으므로 Docker 대신 네이티브 실행을 사용합니다.
먼저 [Ollama for Mac](https://ollama.com/download/mac)을 설치하거나
`brew install ollama`로 CLI를 설치하세요. 스크립트는 소프트웨어를 자동 설치하지 않습니다.

```bash
cd apps/deeplearning/LLM/server/Qwen38-flashnext
./run_mac.sh --dry-run  # 실제 Mac의 RAM, 선택 모델, 포트 확인 (다운로드/서버 실행 없음)
./run_mac.sh           # 기본 0.0.0.0:26000, 로컬 및 LAN 접속
./run_mac.sh 26001     # 포트 변경
```

칩 등급과 메모리 옵션이 다양하므로 모델은 총 통합 메모리를 기준으로 선택합니다.
다음 기준은 OS와 다른 앱의 메모리 여유를 고려한 보수적인 기본값이며,
실제 여유 메모리와 성능을 보장하는 기준은 아닙니다.

| 통합 메모리 | 자동 선택 모델 | 모델 파일 크기 | 기본 컨텍스트 |
| --- | --- | --- | --- |
| 16GB 미만 | `qwen3:4b` | 약 2.5GB | 2048 |
| 16GB 이상, 32GB 미만 (24GB 포함) | `qwen3:8b` | 약 5.2GB | 4096 |
| 32GB 이상 (36·48·64·128GB 포함) | `qwen3.8:27b-q4_K_M` | 약 18GB | 4096 |

**Qwen3.8-Flash-Next 125B와 위 소형 모델은 서로 다른 모델입니다.**
Flash-Next는 자동 선택하지 않습니다. 명시적으로 지정해도 128GB 미만에서는
다운로드 전에 거부하며, 128GB에서도 적재 성공은 보장하지 않습니다.
MacBook에서 사용할 모델을 직접 고르려면 다음처럼 실행합니다.

```bash
MODEL=qwen3:8b ./run_mac.sh
MODEL=qwen3.8:27b-q4_K_M OLLAMA_CONTEXT_LENGTH=2048 ./run_mac.sh 26001
# 이 Mac에서만 접속하도록 제한할 때
BIND_HOST=127.0.0.1 ./run_mac.sh
```

기본 실행은 다른 컴퓨터의 `llm_routing`에서 접속할 수 있도록 LAN 접속을
허용합니다. 접속 주소에는 `0.0.0.0` 대신 시작 로그의 실제 Mac IP를 사용하세요.
Ollama 자체 인증은 없으므로 접근 범위는 방화벽이나 인증 프록시로 관리합니다.

동시 요청과 최대 적재 모델 수는 1개로 제한합니다. 기존 모델은 재사용하며,
없는 모델만 다운로드합니다. 모델 파일은 기본적으로 `~/.ollama/models`에 남습니다.
Ctrl+C로 이번 스크립트가 시작한 서버를 종료합니다. 이미 같은 포트를 쓰는 서비스는
중지하지 않고 포트 변경을 안내합니다. Ollama 앱의 기본 11434 서버에서 모델을
적재하고 있다면 공유 메모리를 추가로 쓰므로 앱에서 해당 작업을 종료하세요.
모델 저장 경로는 `OLLAMA_MODELS`, 유휴 적재 시간은 `OLLAMA_KEEP_ALIVE`로 지정합니다.

다른 터미널에서 다음 명령으로 API와 GPU 적재를 확인합니다.

```bash
curl http://127.0.0.1:26000/api/tags
OLLAMA_HOST=127.0.0.1:26000 ollama ps
curl http://127.0.0.1:26000/api/chat -d '{
  "model": "qwen3:8b",
  "messages": [{"role": "user", "content": "한국어로 자기소개해 주세요."}],
  "stream": false
}'
```

요청의 `model`은 시작 로그에 출력된 실제 모델명으로 바꾸세요.
첫 요청에서 모델이 적재되고, `ollama ps`의 `PROCESSOR` 열에서 GPU 사용 여부를
확인할 수 있습니다. OpenAI 호환 주소는 `http://127.0.0.1:26000/v1`입니다.
스크립트 구성은 검증했지만 해당 MacBook의 실제 모델 추론 성능은 미검증입니다.

근거: [Ollama macOS 요구사항](https://docs.ollama.com/macos),
[Docker 제약 및 GPU 확인](https://docs.ollama.com/faq),
[Qwen3.8 태그](https://ollama.com/library/qwen3.8/tags),
[Qwen3 8B](https://ollama.com/library/qwen3:8b),
[Qwen3 4B](https://ollama.com/library/qwen3:4b).

## llm_routing 연결 및 가용성 오류 확인

MacBook 64GB에서 기본 실행한 Qwen 서버는 라우터 웹 화면의 **LLM 리스트**에
다음 값으로 등록합니다. 라우터 기본 주소는 `http://<라우터-IP>:4004`입니다.

| 항목 | 설정값 |
| --- | --- |
| IP 주소 | 시작 로그에 출력된 MacBook 실제 IP (같은 컴퓨터의 라우터라면 `127.0.0.1`) |
| PORT | `26000` (실행 시 지정한 포트) |
| API 종류 | `ollama` |
| 모델 | `qwen3.8:27b-q4_K_M` (시작 로그 또는 모델 조회 결과의 실제 이름) |
| 접근 ID / PASS | 빈칸 (별도 인증 프록시를 사용하는 경우 해당 인증값) |

IP 주소 입력란에는 `http://`, 포트, `/v1`을 붙이지 않습니다.
**모델 조회 → 모델 선택 → 사용 체크 → 저장** 후 프롬프트 테스트를 실행하세요.
DGX Spark Qwen도 같은 방식으로 등록하며 모델명은
`qwen3.8-flash-next:125b-a6b-q4_K_M`을 사용합니다.

다음 오류는 추론 실패가 아니라 라우터의 사전 가용성 확인 단계에서 발생합니다.

```text
Requested target Macbook ... is not available (available_targets=unknown).
No eligible fallback model exists.
```

- `available_targets=unknown`: 라우터가 대상의 가용 모델 수를 확인하지 못했습니다.
  Ollama 대상은 `/api/tags` 응답을 확인하며, 접속 실패나 인식할 수 없는 응답 등이 원인입니다.
- `prompt_forward_count=0`: MacBook Qwen에 프롬프트를 전달하지 않았습니다.
- `No eligible fallback model exists`: 대신 사용할 다른 대상도 없습니다.

확인은 다음 순서로 진행합니다.

1. MacBook의 기존 스크립트 서버를 `Ctrl+C`로 종료하고 `./run_mac.sh 26000`으로
   다시 시작합니다. 변경된 기본값은 `0.0.0.0`입니다. 이전 스크립트를 사용하는
   경우에는 `BIND_HOST=0.0.0.0 ./run_mac.sh 26000`으로 실행합니다.
   별도로 설정한 `BIND_HOST=127.0.0.1` 환경 변수가 있으면 해제하거나 덮어쓰세요.
2. **라우터가 실행 중인 컴퓨터에서** 다음 명령으로 접속을 확인합니다.
   `<MAC_IP>`는 MacBook 시작 로그의 실제 IP로 바꿉니다.

   ```bash
   curl --connect-timeout 5 --max-time 10 http://<MAC_IP>:26000/api/tags
   ```

3. 아래 결과에 따라 확인한 뒤 라우터에서 모델을 다시 조회·저장하고 테스트합니다.

| 결과 | 확인할 사항 |
| --- | --- |
| `models`가 포함된 JSON 반환 | 네트워크 연결 정상. 라우터의 IP·포트·API 종류·모델명 확인 |
| `Connection refused` | 서버 미실행, 포트 오류, `127.0.0.1` 전용 바인딩 여부 |
| 시간 초과 | IP 오류, Mac 방화벽, 서로 다른 네트워크 또는 접근 제한 여부 |
| HTTP 401/403 | 인증 프록시·접근 권한 확인 |
| `models: []` | 모델 다운로드 완료 여부 확인 (정상 파싱되면 가용 수는 `unknown` 대신 `0`) |

`/api/tags`는 모델 목록 조회이므로 첫 추론의 메모리 적재 성공까지 보장하지는
않습니다. 접속이 정상인데도 `unknown`이면 라우터 대상의 상태/최근 오류 메시지와
위 `curl` 응답을 함께 확인하세요.

## DGX Spark

`../../dgx_spark/server/run.sh` 형식을 참고한 Docker 실행 스크립트입니다.
DGX Spark에서 Docker, NVIDIA 드라이버, NVIDIA Container Toolkit을 준비한 뒤 실행합니다.
호스트에 Ollama를 별도로 설치하거나 `hf_key.txt`를 만들 필요는 없습니다.

```bash
cd apps/deeplearning/LLM/server/Qwen38-flashnext
./run.sh          # 기본 포트 26000
./run.sh 26001    # 포트 지정
./run.sh --help
```

일반 사용자 실행 시 참고 스크립트처럼 `sudo docker`를 사용합니다.
컨테이너는 포그라운드에서 실행되며 Ctrl+C로 종료합니다. 다른 터미널에서도
`sudo docker stop qwen38-flashnext-26000`으로 종료할 수 있습니다.
종료 시 컨테이너는 삭제되지만 모델은 Docker 볼륨 `ollama-qwen38`에 보존됩니다.
같은 포트로 중복 실행하면 Docker가 컨테이너 이름 충돌 오류를 반환합니다.

## 모델과 메모리

기본 모델은 `qwen3.8-flash-next:125b-a6b-q4_K_M`입니다.
[공식 태그 목록](https://ollama.com/library/qwen3.8-flash-next/tags) 기준 모델 파일만
약 120GB이므로, DGX Spark의 128GB 공유 메모리에서 OS·실행 버퍼·KV 캐시까지
수용할 수 있는지는 실제 적재 검증이 필요합니다. 이 스크립트가 단일 Spark에서
모델 전체의 GPU 적재나 추론 성공을 보장하지는 않습니다.
디스크에도 다운로드 공간을 충분히 확보하세요.

기본 컨텍스트는 4096, 동시 요청 수와 최대 적재 모델 수는 각각 1입니다.
메모리 부족 시 컨텍스트를 줄이고 다른 GPU 작업을 종료한 뒤 다시 확인하세요.
공식 `125b-mlx`와 `125b-a6b-nvfp4` 태그는 MLX로 표시되어 있어 NVIDIA 실행용으로
선택하지 않습니다. 이 스크립트는 해당 태그를 거부합니다.

```bash
OLLAMA_CONTEXT_LENGTH=2048 ./run.sh 26001
# 검증한 이미지 버전이나 CUDA 호환 모델 태그를 지정할 수 있습니다.
IMAGE=ollama/ollama:latest MODEL=qwen3.8-flash-next:125b-a6b-q4_K_M ./run.sh
```

이미지를 갱신하려면 실행 전 `sudo docker pull ollama/ollama:latest`를 사용합니다.
모델 다운로드가 끝나면 요청을 받을 수 있으며 실제 메모리 적재는 첫 추론 요청에서
수행합니다. 최초 응답에는 다운로드와 별도로 모델 적재 시간이 필요합니다.

## API 확인

```bash
curl http://127.0.0.1:26000/api/tags

curl http://127.0.0.1:26000/api/chat -d '{
  "model": "qwen3.8-flash-next:125b-a6b-q4_K_M",
  "messages": [{"role": "user", "content": "한국어로 자기소개해 주세요."}],
  "stream": false
}'

sudo docker exec -e OLLAMA_HOST=127.0.0.1:26000 \
  qwen38-flashnext-26000 ollama ps
```

포트를 변경했다면 위 명령의 포트와 컨테이너 이름도 변경합니다.
OpenAI 호환 API 주소는 `http://<DGX-SPARK-IP>:26000/v1`입니다.
서버는 `0.0.0.0`에 바인딩하며 자체 인증 없이 접근되므로 외부 접근 범위는
호스트 방화벽이나 인증 프록시로 제한하세요.

참고:

- [Ollama Docker / NVIDIA 설정](https://docs.ollama.com/docker)
- [Ollama GPU 지원 — GB10 (DGX Spark)](https://docs.ollama.com/gpu)
- [Qwen 모델 카드](https://huggingface.co/Qwen/Qwen3.8-Flash-Next)

### 실행 명령 기록

네 실행 스크립트는 호출한 파일명과 인자를 같은 디렉터리의 `history.cmd.txt`에 저장합니다. 실제 Docker, Ollama 또는 FLUX 서버를 시작할 때에는 서버 명령도 별도 줄에 기록합니다. 통합 실행기의 내부 스크립트 호출은 중복 기록을 생략합니다. 가장 최근 500개 명령을 오래된 순서로 보관합니다. 인자는 Bash에서 다시 사용할 수 있도록 인용하며 원래 입력한 공백이나 따옴표 표기는 달라질 수 있습니다.

```bash
python3 flux_server.py --history
# 또는
./run_mac.sh --history
```

조회는 서버를 시작하지 않으며 기록에 추가되지 않습니다.
