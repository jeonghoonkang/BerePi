# Reliable Layer

`server_routing.py`의 `route_prompt(handler, payload)`를 감싸는 표준 라이브러리 기반 계층입니다.

## 기능

- 원본 prompt 보존 및 내부 제어 필드의 backend 전달 차단
- `remember: true`인 경우에만 사용자별 SQLite 기억 저장
- 기억을 명확한 경계로 prompt/messages에 추가
- timeout, 연결 오류, HTTP 408/425/429/5xx 재시도
- exponential backoff + jitter, 전체 deadline, 최대 시도 횟수
- `preparing`, `dispatching`, `retrying`, `completed`, `failed` 이벤트

## 기존 서버 연결

```python
from reliable_layer.adapter import route_reliably

if payload.get("reliable") is True:
    result = route_reliably(self, payload, route_prompt, app_dir=APP_DIR)
else:
    result = route_prompt(self, payload)
self.write_json(result)
```

동기 JSON API는 중간 HTTP 메시지를 전달할 수 없습니다. `ProgressEvent`를 SSE, WebSocket,
job-event API 또는 로그 callback에 연결해야 호출자가 실시간 진행 상태를 받을 수 있습니다.

## 요청 예시

```json
{"user_id":"user-123","prompt":"한국어로 답해주세요","reliable":true,"remember":true,
 "memory_content":"한국어 답변 선호","use_memory":true}
```

이 어댑터 자체는 자연어에서 기억 의사를 추측하지 않습니다. API 호출자가 `remember: true`로 사용자 동의를 전달해야 합니다. 서버의 `route_prompt`에는 별도로 `기억해 …` / `기억내용` 명령이 연결되어 있어 일반 생성 API에서도 명시적인 기억 저장·조회가 가능합니다. 기본 SQLite 파일과 사용자 ID 구분은 공유합니다. 서버의 저장 경로를 `LLM_ROUTING_MEMORY_DB`로 변경하면 어댑터도 같은 경로의 `ExplicitMemoryStore`를 주입해야 같은 기억을 사용합니다.

## 환경 변수

`LLM_RELIABLE_MAX_ATTEMPTS`, `LLM_RELIABLE_BASE_BACKOFF`, `LLM_RELIABLE_MAX_BACKOFF`,
`LLM_RELIABLE_TOTAL_DEADLINE`, `LLM_RELIABLE_MEMORY_ENABLED`, `LLM_RELIABLE_MAX_MEMORIES`,
`LLM_RELIABLE_MAX_MEMORY_CHARS`, `LLM_RELIABLE_RETRY_MESSAGE`를 지원합니다.


## 기억 저장 파일 크기

`ExplicitMemoryStore`는 SQLite 파일마다 실제 크기 최대 2MiB를 적용합니다.
용량이 부족하면 기본 파일명 뒤에 `.part-000001` 번호를 붙인 SQLite 파일로 이어서 저장합니다.
하나의 큰 기억도 여러 파일로 나누고 조회 시 재조립하므로 원문을 자르지 않습니다.
삭제 후에는 파일별로 공간을 회수하며 이름과 번호를 유지합니다. 완전히 빈 파일은 삭제하지 않고
0바이트로 보관합니다. 조회·재시작 시에도 빈 상태를 유지하고, 다음 쓰기에서만 구조를 재생성합니다.
새 파일을 만들기 전에 기존 작은 파일과 빈 파일의 공간을 재사용합니다.
사용자별 조회·삭제 확인도 모든 파일에 걸쳐 적용하며, 기존 단일 DB는 자동 변환합니다.
Linux/macOS의 파일 잠금을 사용하며, 백업·복원은 서버를 정지한 뒤 기본 DB와 모든 분할 파일을 함께 처리하세요.
