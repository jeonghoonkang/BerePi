# Qwen / DGX Spark · MacBook Pro / Ollama

서비스 시작 안내 마지막에 로컬 시스템의 IPv4 주소, `PORT`, 접근 URL,
OpenAI API URL을 출력합니다. 주소는 컨테이너가 아닌 호스트에서 확인하며,
여러 네트워크 인터페이스가 있으면 여러 주소가 표시될 수 있습니다.
Mac 기본 설정은 로컬 접속 전용이므로 LAN 주소 대신 로컬 URL과 LAN 활성화
방법을 안내합니다. IP 자동 감지에 실패해도 서비스 실행은 계속합니다.
공통 출력 함수는 상위 디렉토리의 `service_address.sh`를 사용하므로
실행 스크립트와 함께 유지하세요.

## MacBook Pro 14형 (2024년 11월, Apple Silicon)

Mac용 실행 파일은 `run_mac.sh`입니다. macOS 14 이상에서 네이티브 Ollama를
실행하여 Apple GPU를 사용합니다. Docker Desktop의 macOS GPU 패스스루는
지원되지 않으므로 Docker 대신 네이티브 실행을 사용합니다.
먼저 [Ollama for Mac](https://ollama.com/download/mac)을 설치하거나
`brew install ollama`로 CLI를 설치하세요. 스크립트는 소프트웨어를 자동 설치하지 않습니다.

```bash
cd apps/deeplearning/LLM/server/Qwen38-flashnext
./run_mac.sh --dry-run  # 실제 Mac의 RAM, 선택 모델, 포트 확인 (다운로드/서버 실행 없음)
./run_mac.sh           # 기본 포트 26000, 로컬 접속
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
# LAN 공개가 필요할 때 (인증 프록시/방화벽은 별도 구성)
BIND_HOST=0.0.0.0 ./run_mac.sh
```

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
