# 모델 다운로드 진행 표시

Qwen·Gemma 서버 시작 시 모델 확인·다운로드·검증·준비 상태를 CLI에 표시합니다.
공통 구현은 `model_progress.sh`와 `model_progress.py`입니다.

| 실행 경로 | 표시 방식 |
| --- | --- |
| `Qwen38-flashnext/run_mac.sh` | 로컬 모델 확인 → 캐시 재사용 또는 Ollama 스트리밍 다운로드 |
| `Qwen38-flashnext/run.sh` | 같은 단계. Python 없는 최소 컨테이너는 Ollama 기본 진행 표시 사용 |
| `../5090/run_gemma4_ollama/server/start.sh`, `run_service.sh` | 캐시 확인 및 Ollama 다운로드. 기존 자동 업데이트·재시도 유지 |
| `../dgx_spark/server/run.sh` | vLLM 시작 전 같은 이미지·HF 캐시를 사용하는 다운로드 컨테이너에서 파일 준비 |

Ollama 다운로드 예시 (수치는 출력 형식을 설명하기 위한 예):

```text
[   CHECK  ] qwen3.8:27b-q4_K_M · checking local model files
[  MODEL   ] qwen3.8:27b-q4_K_M
[ DOWNLOAD ] Missing local model: fetching manifest and model layers
[ DOWNLOAD ] abc123 [############------------]  50.0%  2.5 GiB / 5.0 GiB  50.0 MiB/s  ETA 00:51
[  VERIFY  ] verifying sha256 digest
[  READY   ] qwen3.8:27b-q4_K_M · download/verification complete · 103.2s
```

이미 설치된 Ollama 모델이면 `[CACHED] ... download skipped`가 표시됩니다.
진행률은 `/api/pull`이 전달하는 **각 모델 레이어의 실제 완료·전체 바이트**를 사용합니다.
전체 모델의 합산 진행률은 아닙니다. 속도·ETA는 수신한 바이트 증가량으로 계산하며
첫 이벤트나 아직 전송량 변화가 없는 단계에서는 ETA가 `--:--`로 표시됩니다.
터미널에서는 진행 행을 갱신하고 색상을 사용하며, 리다이렉트된 로그에는 ANSI 코드 없이
단계·진행 스냅샷을 줄 단위로 남깁니다. `NO_COLOR=1`이면 색상을 끕니다.

Hugging Face 다운로드는 라이브러리의 실제 파일별 진행률을 유지합니다.
기존 캐시 파일은 재사용하며, 다운로드 실패·중단 시 준비 완료로 표시하지 않습니다.
Docker 이미지 다운로드와 모델 파일 다운로드는 서로 다른 단계입니다.
Gemma vLLM 사전 다운로드가 실패하면 API 서버를 시작하지 않습니다.
이 사전 다운로드 변경은 단일 노드 `dgx_spark/server/run.sh`에 적용되며
멀티노드 스크립트의 실행 절차는 그대로입니다.

Mac/일반 호스트의 상세 Ollama 진행 표시에는 Python 3.9 이상이 필요합니다.
최소 Ollama 컨테이너처럼 Python이 없으면 추가 설치 없이 기본 Ollama CLI 표시를 사용합니다.
상위 공통 파일도 함께 배포하세요. Gemma 시작 스크립트만 단독 복사하면 공통 파일을 찾을 수 없습니다.

검증:

```bash
cd apps/deeplearning/LLM/server
python3 -m unittest test_model_progress -q
```
