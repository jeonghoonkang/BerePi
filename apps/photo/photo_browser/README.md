# BerePi Photo Browser

**[Photo Browser 독립 라이선스](LICENSE)** · [English license](LICENSE#photo-browser-personal-use-license)

개인의 비상업적 사용은 무료입니다. 상업적 사용과 유·무료 재배포에는 각각 저작권자의 사전 서면 허가가 필요합니다.

**직접 연동 예외** — 이 라이선스에 동의한 이용자가 Photoshop 등 외부 상업용 소프트웨어에서 Photo Browser를 직접 호출하거나 연결해 결과를 가져오면 개인이 수익을 얻지 않아도 상업적 사용 허가가 필요합니다. 플러그인의 검색 버튼으로 태그를 가져오는 경우도 포함합니다. 연동 없이 개인 사진을 따로 열거나 기존 내보내기 목록을 수동으로 읽는 행위만으로는 직접 연동에 해당하지 않습니다.

이 조건은 권리자가 이 라이선스로 제공할 권한이 있는 부분에 적용됩니다. 이전 BSD 2-Clause 배포본에 대해 이미 부여된 권리와 다른 권리자의 라이선스는 유지됩니다. 자세한 적용 범위는 [라이선스 제1·3·5조](LICENSE)를 확인하세요.

사진·동영상을 스캔하여 JSON으로 등록하고, 월별 병합 복사·이벤트/태그 편집·검색·휴지통 복원을 제공하는 앱입니다. 기존 폴더 탐색 화면도 유지합니다.

웹페이지 맨 위에는 **서버 내부 IP와 외부 IP**를 표시합니다. 내부 IP는 서버의 호스트 이름과 기본 네트워크 경로에서 감지한 주소이며, 여러 주소가 있으면 함께 표시합니다. 외부 IP는 서버에서 HTTPS `https://api.ipify.org`를 조회한 공인 IP입니다. 접속한 브라우저의 IP가 아닙니다. NAT·VPN·프록시 환경에서는 인터넷 통신에 사용되는 출구 IP가 표시되며, 해당 주소로 외부에서 접속할 수 있다는 의미는 아닙니다.

IP 조회는 페이지 표시 후 백그라운드에서 실행합니다. 외부 조회 타임아웃은 4초이고, 성공 결과는 10분 동안 캐시하며 실패 시 1분 뒤 재시도합니다. 화면은 조회 중에는 약 1초, 이후에는 약 1분 간격으로 상태를 확인합니다. 인터넷 연결이나 조회 서비스에 문제가 있으면 외부 IP를 `조회 불가`로 표시하고 나머지 앱 기능은 계속 사용할 수 있습니다. 주소 조회 API는 `GET /api/server-network`이며 기존 앱 인증 설정을 따릅니다.

지원 형식은 사진 **JPG/JPEG, PNG, GIF, WebP**, 동영상 **MP4, MOV, AVI**입니다. 기존 폴더 탐색과 라이브러리 소스 스캔·DB 등록·병합 복사에 동일하게 적용되며 확장자 대소문자는 구분하지 않습니다. 동영상 메타데이터 추출에는 `ffprobe`가 필요합니다. 웹 화면의 동영상 재생 가능 여부는 브라우저와 파일의 코덱에 따라 달라지며, 앱은 재생용 형식 변환을 수행하지 않습니다.

## 구성과 처리 흐름

```text
로컬 / WebDAV / HTTP 목록
  → 파일 목록 집계 → 메타데이터·SHA-256 분석 → 월별 JSON 발행
  → 월별 병합 미리보기 → 검증 후 복사
  → 이벤트·태그·사람 지정 → 검색·브라우징
  → 휴지통 이동 → 복원 또는 확인 후 영구 삭제
```

스캔·JSON 생성과 실제 병합 복사는 각각 중지 후 이어하기를 지원합니다. 스캔만 실행하면 사진을 복사하지 않으며, 관리 디렉토리에 모으려면 별도로 병합 복사를 실행해야 합니다.

| 파일 | 역할 |
| --- | --- |
| `app.py` | 서버 실행, 기존 폴더 탐색 및 미디어 제공 |
| `server_tls.py` | 인증서·개인 키 기반 내장 HTTPS 구성과 TLS 오류 차단 |
| `library.py` | JSON 저장, 메타데이터, 원격 접근, 병합, 휴지통·복원 |
| `merge_history.py` | 병합 전후 디렉토리 집계, 실행별 JSON·HTML 보고서 |
| `scan_engine.py` | 전체 목록 집계, 진행률, 체크포인트, 중지·이어하기, 용량 검사 |
| `backup.py` | DB·관리 파일 폴더/ZIP 백업, 해시 검증, 새 경로 복원 |
| `analysis_skills.py` | 사진·문서 페르소나, 프롬프트 생성, 유형별 응답 검증·저장 |
| `library_api.py` | 라이브러리 API, 백그라운드 작업, 인증·변경 요청 검사 |
| `templates/index.html` | 화면 구성 |
| `static/library.js` | 라이브러리·설정·진행률·휴지통 화면 동작 |
| `static/app.js` | 기존 폴더 탐색 화면 동작 |
| `config.example.json` | 로컬·WebDAV 설정 예시 |

## 목차

- [설치 및 실행](#설치-및-실행)
- [공인 IP 접속과 TCP 7078 포트포워딩](#공인-ip로-접속하기-tcp-7078-예시)
- [라이브러리 사용 순서](#라이브러리-사용-순서)
- [사진·명함·견적서 분석 Skill](#사진명함견적서-분석-skill)
- [병합 결과 백업과 다른 장치로 이전](#병합-결과-백업과-다른-장치로-이전)
- [백업·복원 상세 가이드](backup_restore.md)
- [지능형 갤러리 설계: 태그 관리·Gemma 설명·검색](intelligent_photo_gallery_design.md)
- [설정 항목](#설정-항목)
- [진행률·중지·이어하기](#오래-걸리는-스캔-진행률중지이어하기)
- [API 사용 예시](#api-사용-예시)
- [기존 Apache 서버 활용](#기존-apache-7080-서버-활용)
- [문제 해결과 백업](#문제-해결과-백업)
- [검증](#검증)

## 설치 및 실행

저장소 루트에서 실행합니다. Python 3.10 이상이 필요합니다.

```bash
python3 -m venv apps/photo/photo_browser/.venv
apps/photo/photo_browser/.venv/bin/pip install -r apps/photo/photo_browser/requirements.txt
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/app.py --directory "$HOME/Pictures"
```

브라우저: <http://127.0.0.1:7081/>

### Raspberry Pi / Linux에서 경로를 분리하는 예

다음 디렉토리는 미리 준비하고 서버 실행 계정에 원본 읽기, DB·관리 디렉토리 쓰기 권한을 부여합니다.

```text
/data/incoming/       원본 사진·동영상
/data/photo_library/  관리 복사본
/data/photo_db/       JSON DB와 체크포인트
```

```bash
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/app.py \
  --root /data --directory /data/incoming --db /data/photo_db
```

접속 후 관리 디렉토리를 `/data/photo_library`로 저장하고, 소스에는 `/data/incoming`을 등록합니다. 동영상 촬영 정보도 읽으려면 `ffprobe -version`으로 도구가 실행되는지 확인하세요.

### Apache 없이 HTTPS 연결하기

내장 서버도 인증서와 개인 키를 사용해 HTTPS로 실행할 수 있습니다. **인증과 암호화는 별도**입니다. 암호 설정 파일이 없어도 라이브러리는 잠기지만, 로그인 암호를 네트워크에서 보호하려면 HTTPS로 접속해야 합니다.

```bash
# 저장소 루트에서, 실제 도메인/IP에 맞는 PEM 인증서와 키 지정
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/app.py \
  --host 0.0.0.0 --port 7443 --root /data --directory /data/incoming --db /data/photo_db \
  --https --certfile /data/photo_tls/fullchain.pem --keyfile /data/photo_tls/privkey.pem
```

브라우저에서는 `https://서버주소:7443/`로 접속합니다. 인증서의 도메인/IP가 접속 주소와 일치해야 하며, 브라우저가 신뢰하는 CA의 인증서 또는 기기에 적절히 설치한 사설 CA 인증서를 사용하세요. 인증서 발급·갱신은 별도로 수행하고 갱신 후 서버를 다시 시작합니다. 자체 서명 인증서는 자동으로 브라우저의 신뢰를 얻지 못하며 경고를 무시하는 운영을 권장하지 않습니다.

`--certfile`·`--keyfile`만 함께 지정해도 HTTPS를 사용합니다. `--https`만 지정하거나 인증서·키 중 하나가 없거나 잘못된 경우 **서버를 시작하지 않으며 HTTP로 자동 전환하지 않습니다.** TLS 최소 버전은 1.2이며 HTTPS 모드에서는 Secure 로그인 쿠키를 자동으로 켭니다. 암호화된 개인 키의 암호는 서버 시작 전 `PHOTO_BROWSER_TLS_KEY_PASSWORD` 환경변수로 전달할 수 있으며 로그나 명령행 인수에 기록하지 않습니다. TLS 옵션을 생략하면 HTTP이므로 HTTPS가 필요한 배포에서는 옵션을 생략하지 마세요.

이 옵션은 기존 Flask/Werkzeug 내장 서버에 TLS를 추가합니다. HTTPS를 켜도 내장 서버가 운영용 서버가 되는 것은 아니므로 상시 인터넷 공개에는 운영용 WSGI 서버를 사용하세요. [Werkzeug TLS 지원](https://werkzeug.palletsprojects.com/en/stable/serving/)과 [Flask 운영 배포 안내](https://flask.palletsprojects.com/en/stable/deploying/)를 참고하세요.

Linux/Raspberry Pi에서는 **Apache 없이 Gunicorn 자체 TLS**로 운영할 수도 있습니다. 예시는 저장소 루트 기준이며 기존 단일 워커 설계에 맞춰 프로세스는 1개로 유지합니다.

```bash
apps/photo/photo_browser/.venv/bin/python -m pip install gunicorn
export PHOTO_BROWSER_ROOT=/data
export PHOTO_BROWSER_START=/data/incoming
export PHOTO_BROWSER_DB=/data/photo_db
export PHOTO_BROWSER_COOKIE_SECURE=1
apps/photo/photo_browser/.venv/bin/gunicorn --chdir apps/photo/photo_browser \
  --workers 1 --threads 8 --bind 0.0.0.0:7443 \
  --certfile /data/photo_tls/fullchain.pem --keyfile /data/photo_tls/privkey.pem \
  'app:create_app()'
```

Gunicorn은 `app.py`의 CLI를 거치지 않으므로 Secure 쿠키 환경변수를 명시합니다. 인증서를 읽을 수 있는 일반 서비스 계정으로 실행하고 개인 키 파일의 접근 권한을 제한하세요. Gunicorn은 선택 설치 항목이며 Windows용 실행 방식은 아닙니다. 설정과 TLS 옵션은 [Gunicorn 공식 설정](https://gunicorn.org/reference/settings/)을 참고하세요.

### Windows PowerShell

저장소 루트에서 실행합니다. 아래 `E:/photos`와 하위 경로는 실제 사용할 경로로 바꾸세요. 소스 디렉토리는 미리 만들어 두어야 합니다.

```powershell
py -3 -m venv apps/photo/photo_browser/.venv
.\apps\photo\photo_browser\.venv\Scripts\python.exe -m pip install -r apps/photo/photo_browser/requirements.txt
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/app.py `
  --root E:/photos --directory E:/photos/incoming --db E:/photos/photo_db
```

관리 디렉토리는 `E:/photos/photo_library`, 소스는 `E:/photos/incoming`처럼 따로 지정합니다. 가상환경 활성화 없이 위 실행 파일을 직접 호출할 수 있습니다. Windows에서도 동영상 메타데이터를 읽으려면 `ffprobe.exe`가 PATH에 있어야 합니다.

### 여러 디렉토리를 통합 소스로 지정

`--directory`를 여러 번 지정하면 각 디렉토리를 같은 JSON DB의 소스로 등록합니다.
첫 번째 디렉토리는 기존 폴더 탐색의 시작 경로가 됩니다.

```bash
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/app.py \
  --root /data --db /data/photo_db \
  --directory /data/photos --directory /data/phone --directory /data/camera
```

실행 시 여러 소스의 사진·동영상이 하나의 라이브러리로 통합된다는 안내와 함께,
디렉토리마다 다음 정보를 터미널에 출력합니다.

- `[기존 등록]` 또는 `[신규 추가]`: 현재 DB의 소스 설정 기준으로 구분합니다.
- 경로, 소스 ID, 하위 폴더 포함 여부
- 지원 미디어 파일 수, 사진·동영상별 개수, 총 용량
- 이전 스캔 상태·처리 개수·DB 반영 여부 또는 스캔 기록 없음
- 전체 소스의 파일 수·용량 합계와 집계 오류

기존 소스의 ID·분류·소유자·재귀 설정은 유지합니다. 새 소스는 경로를 기반으로 생성한
ID와 `family` 분류, `default` 소유자, 하위 폴더 포함 설정으로 저장합니다.
같은 경로를 반복 지정하면 한 번만 등록하며, 다른 기존 소스도 유지합니다.
모든 입력 경로는 존재하는 디렉토리이고 `--root` 안에 있어야 합니다.
DB나 관리 디렉토리 및 그 하위 폴더는 소스로 지정할 수 없습니다.

집계는 지원 미디어를 대상으로 하며, 심볼릭 링크·DB·관리 디렉토리 내부는 제외합니다.
기존 소스에 하위 폴더 제외 설정이 있으면 해당 설정대로 집계합니다.
읽기 오류가 발생하면 불완전한 집계라고 표시합니다. 큰 디렉토리는 시작 시 집계에 시간이 걸릴 수 있습니다.
합계는 중복 제거 전 소스별 수치로, 상하위 소스 경로가 겹치면 같은 파일이 중복 집계될 수 있습니다.

**소스 등록은 스캔·병합 완료를 의미하지 않습니다.** 시작 시에는 등록과 용량 집계만 수행하며,
웹의 `소스·스캔·병합`에서 각 소스를 스캔하면 통합 라이브러리에 등록됩니다.
그다음 병합을 실행하면 관리 디렉토리로 복사합니다.
`--directory` 하나만 지정하거나 생략하면 기존처럼 탐색 시작 폴더만 설정합니다.

### 비밀번호와 원격 인증 환경변수

다음 값은 예시이므로 실제 운영 값으로 바꿉니다. 설정 후 같은 셸에서 서버를 실행하세요.

```bash
export PHOTO_BROWSER_PASSWORD='change-this-password'
export NAS_PHOTOS_USER='photo-user'
export NAS_PHOTOS_PASSWORD='change-this-remote-password'
```

```powershell
$env:PHOTO_BROWSER_PASSWORD = 'change-this-password'
$env:NAS_PHOTOS_USER = 'photo-user'
$env:NAS_PHOTOS_PASSWORD = 'change-this-remote-password'
```

브라우저 상단 로그인 입력창에는 `PHOTO_BROWSER_PASSWORD` 값을 입력합니다. 파일에 암호를 저장하면 파일 설정이 이 환경변수보다 우선합니다. API 클라이언트는 기존처럼 임의 사용자 이름의 HTTP Basic 인증도 사용할 수 있습니다. `NAS_PHOTOS_*`는 소스의 `credential_ref`가 `NAS_PHOTOS`일 때 사용합니다. 이 인증 값은 서버 프로세스가 시작할 때 전달되는 환경에 있어야 하며, 서비스나 Gunicorn으로 실행한다면 해당 서비스 환경에도 설정합니다.

### 상단 GUI 로그인과 암호 설정 파일

서버를 시작하면 **현재 DB 디렉토리의 `auth.json`**이 자동 생성됩니다. 암호가 설정되어 있으면 로그인 전에는 로그인 화면만 보이고 사진·경로·API는 로그인 후 사용할 수 있습니다. 상단 입력창에 비밀번호를 넣고 **로그인**을 누르세요. 로그인 후에는 **비밀번호 변경**에서 새 암호와 확인 값을 입력하고 **저장**할 수 있습니다. 사진의 사용자 ID(owner_id)와 별개인 공용 비밀번호 방식이며 개인별 계정은 만들지 않습니다.

최초 암호를 정하는 방법은 두 가지입니다.

1. **GUI에서 저장:** 서버의 `DB/auth.json`을 열어 `setup_token`을 확인합니다. 상단 초기 설정 화면의 **초기 설정 키**, **새 비밀번호**, **새 비밀번호 확인**에 입력한 뒤 **저장**합니다. 초기 키를 모르는 방문자는 첫 암호를 임의로 설정할 수 없습니다. 파일·환경변수 어느 쪽에도 암호가 없으면 **초기 설정 화면만 열리고 사진·경로·보호 API는 잠깁니다.** 저장이 완료되면 라이브러리 화면으로 이동합니다.
2. **파일에 직접 입력:** 기존 `auth.json` 객체에 `"password": "원하는 8자 이상의 비밀번호"` 필드를 추가하고 서버를 다시 시작합니다. 처음 준비하는 경우 [auth.example.json](auth.example.json)의 빈 `password` 값을 채워 `DB/auth.json`으로 사용할 수도 있습니다. 빈 예제 그대로는 서버가 시작되지 않습니다. 기존 파일이 있다면 통째로 교체하기보다 `password` 필드만 추가하세요.

직접 입력한 `password`는 읽을 때 해시로 변환하고 평문 필드를 제거합니다. GUI 저장도 해시만 기록합니다. 비밀번호는 공백만으로 구성할 수 없으며 8~128자입니다. 저장할 때 새 인증 버전을 발급해 **다른 브라우저의 기존 로그인은 무효화**하고 저장한 현재 세션은 유지합니다. 암호를 변경해도 기존 `PHOTO_BROWSER_PASSWORD` 값으로 우회할 수 없습니다. 기존 환경변수 암호는 파일에 해시가 없을 때만 사용합니다.

`auth.json`에는 `password_hash`, `session_secret`, `credential_version`, 초기 설정용 `setup_token`과 서버 측 `sessions` 기록이 들어갑니다. 세션 기록에는 무작위 세션 ID의 SHA-256과 만료 시각만 저장합니다. 상태 API는 이 값들을 반환하지 않습니다. 파일은 서비스 계정만 읽고 쓸 수 있도록 생성하며 POSIX에서는 권한 `600`을 사용합니다. 세션은 HttpOnly·SameSite=Lax 쿠키로 관리하고 로그인 후 최대 12시간에 만료됩니다. 상단 로그아웃은 서버 기록에서도 해당 세션을 제거하므로 로그아웃 전 복사한 쿠키를 다시 사용해도 인증되지 않습니다. 다른 브라우저의 별도 세션은 유지하며, 암호 변경 시에는 모두 무효화합니다. 활성 세션은 최대 256개입니다. 반복 로그인 실패는 IP별로 1분에 5회까지 허용합니다.

암호 인증을 사용한 라이브러리에는 `DB/auth.required` 표식도 남깁니다. 이후 `auth.json`이 삭제되거나 암호 값이 비면 인증 없는 모드로 돌아가지 않고 접근을 차단합니다. 서버 재시작도 같은 규칙을 적용하므로 정상 설정 파일을 백업에서 복구해야 합니다. 이전 버전의 서버 기록 없는 쿠키는 업그레이드 후 다시 로그인해야 합니다. 새 라이브러리도 처음부터 잠금 상태이며 초기 암호를 저장하기 전에는 라이브러리에 접근할 수 없습니다.

외부 접속은 HTTPS로 운영하세요. HTTPS를 사용하는 배포에서는 서버 시작 전 `PHOTO_BROWSER_COOKIE_SECURE=1`을 지정하면 Secure 쿠키를 사용합니다. 이 옵션을 일반 HTTP 로컬 접속에 켜면 브라우저가 로그인 쿠키를 보내지 않을 수 있습니다. 인증 설정은 DB 백업·복원에 포함되므로 백업 파일도 접근을 제한하세요. 환경변수 암호는 백업 파일에 따로 수집하지 않습니다.

| API | 기능 |
| --- | --- |
| `GET /api/auth/status` | 암호 설정 여부·현재 로그인 상태만 조회 |
| `POST /api/auth/login` | `password`로 로그인 |
| `POST /api/auth/setup` | 암호 미설정 때만 `setup_token`, `password`, `confirm_password`로 초기 저장 |
| `POST /api/auth/password` | 로그인 후 `password`, `confirm_password`로 변경·저장 |
| `POST /api/auth/logout` | 현재 브라우저 로그아웃 |

변경 API에는 기존과 같이 `X-Photo-Browser: 1`과 동일 Origin 검사를 적용합니다. 브라우저의 별도 HTTP Basic 팝업 대신 상단 GUI를 사용하며, API에서 직접 Basic 인증 헤더를 보내는 기존 클라이언트는 유지합니다.

다른 기기에서도 연결하려면 `--host 0.0.0.0`을 추가합니다. 포트는 `--port 7081`로 변경할 수 있습니다. `--directory` 폴더는 실제 존재하는 경로를 지정하세요. 미지정 시 사용자 홈에서 시작합니다.

```bash
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/app.py \
  --host 0.0.0.0 --port 7081 --root /data --directory /data/photos
```

`--root`는 앱이 접근할 수 있는 **최상위 폴더**입니다. 사진이 있는 폴더 자체 또는 그 상위 폴더를 지정할 수 있습니다. `--directory`는 앱을 열었을 때 **처음 표시할 사진 폴더**이며, 작업 파일이나 관리 복사본을 저장하는 디렉토리가 아닙니다. 위 예시에서는 `/data/photos`에서 탐색을 시작하고 `/data` 내부의 다른 폴더로 이동할 수 있습니다.

사진의 관리 복사본을 저장할 **관리 디렉토리**(`managed_root`)는 앱의 `소스·스캔·병합` 설정에서 별도로 지정합니다. `--directory`를 하나만 지정하면 스캔 소스로 자동 등록되지 않습니다. 여러 번 지정하면 앞서 설명한 대로 각 경로를 소스로 등록합니다.

`--root` 기본값은 `/`이므로 앱 실행 계정이 읽을 수 있는 경로를 탐색할 수 있습니다. 공유 서버에서는 공개할 폴더를 `--root`로 제한하세요. 기존 폴더 탐색은 파일을 변경하지 않으며, 라이브러리의 삭제는 관리 복사본만 대상으로 합니다.

## 라이브러리 사용 순서

### 소스·분류·사용자 현황 탭

상단 **소스·분류·사용자 현황** 탭이나 같은 이름의 패널 제목을 누르면 DB 요약을 접고 펼칠 수 있습니다. 기존 화면을 유지한 채 상단에서 현황을 확인합니다. 펼친 동안 약 5초마다 새 상태를 조회하며 **DB 다시 읽기**로 모든 현재 청크를 강제로 다시 집계할 수 있습니다. 접힌 동안에는 자동 집계를 요청하지 않습니다.

- 등록 소스 수와 DB에 기록된 소스 수, 활성 분류·사용자 ID 수, 활성 미디어 수를 표시합니다. 제목의 소스 수는 설정·DB에 존재하는 소스 ID의 합집합입니다.
- 소스별 표는 **설정된 분류·사용자 ID**와 **실제 DB 항목의 분류·사용자 ID 목록**을 나란히 표시합니다. 현재 설정에서 해제된 소스도 DB에 기록이 있으면 별도 표시하고, 아직 스캔하지 않은 등록 소스는 0건으로 표시합니다.
- 조합별 표는 **소스 ID × 분류 × 사용자 ID**별 항목 수·원본 파일 수·관리 파일 수·디렉토리 수·항목 용량을 표시합니다. 소스·분류·사용자 ID로 검색하고 100개 조합씩 더 볼 수 있습니다.

여기서 사용자 ID는 `classification.owner_id`이며 로그인 계정이나 사진에 태그한 `person_ids`와 구분합니다. 한 소스에 여러 분류·소유자가 존재하면 여러 조합 행과 배열형 목록으로 반환하므로 단일 설정값으로 축약하지 않습니다. 향후 다중 분류·사용자 입력을 지원할 때도 이 조합 구조로 현황을 확장할 수 있습니다. **이번 현황 기능은 병합 설정의 다중 입력이나 파일 재분류를 자동 실행하지 않습니다.**

집계는 `config.json`, `index.json`과 **현재 인덱스가 참조하는 모든 미디어 청크**를 읽습니다. 과거 세대 JSON, 스캔 저널, 작업 보고서를 다시 합산하지 않아 이중 집계를 방지합니다. 비활성 미디어는 별도 건수로 표시하고 표의 파일·용량 집계는 활성 항목 기준입니다. 관리 파일은 `available`로 기록된 관리 위치를 집계합니다. 원본의 `missing` 기록 수는 별도로 표시합니다.

파일 수는 고유 기록 경로 수이고, 디렉토리 수는 그 파일들의 **고유 직계 부모 경로 수**입니다. 디스크나 원격 서버를 실제 탐색하지 않으므로 빈 폴더·상위 폴더 전체 개수나 현재 파일 존재 여부를 보장하지 않습니다. 용량은 항목의 논리적 크기 합계이며 물리 디스크 사용량과 다릅니다. 같은 항목·관리 파일이 여러 소스·조합에 연결될 수 있어 **행 합계가 전체 고유 합계와 다를 수 있습니다.** 소스 연결이 없는 활성 항목도 조합 표에서 숨기지 않고 표시합니다.

`GET /api/library-summary`는 `sources`의 배열형 `category_ids`·`owner_ids`, 조합별 `groups`, 전체 고유 `totals`와 집계 시각을 반환합니다. `?refresh=1`은 캐시를 건너뜁니다. 설정이나 현재 청크 세대가 바뀌면 캐시를 갱신하며, 기존 인증과 `Cache-Control: no-store`를 따릅니다. 집계 실패 시 이전 표시가 최신이 아닐 수 있다는 경고를 보여주며 사진·설정·DB를 변경하지 않습니다.

### 공인 IP로 접속하기: TCP 7078 예시

서버의 `apps/photo/photo_browser` 디렉토리에서 다음과 같이 실행합니다. 기존 서버가 실행 중이면
`Ctrl+C`로 종료한 후, 비밀번호를 설정한 같은 터미널에서 다시 실행하세요.

```bash
cd /home/tinyos/devel/BerePi/apps/photo/photo_browser
export PHOTO_BROWSER_PASSWORD='여기에-길고-추측하기-어려운-비밀번호'
python3 app.py \
  --host 0.0.0.0 --port 7078 --root / \
  --directory /var/www/html/webdav/media/tinymooo_photo
```

필요한 패키지가 가상환경에 설치되어 있다면 `python3` 대신 `.venv/bin/python`을 사용합니다.
위 비밀번호는 예시 문자열을 실제 사용할 값으로 바꾸세요. 브라우저 상단 로그인 입력창에
`PHOTO_BROWSER_PASSWORD`에 설정한 값을 입력합니다(파일에 저장한 암호가 있으면 그 값이 우선).
환경변수를 변경하면 서버를 재시작하세요. 로그인 정보는 HTTP만으로 암호화되지
않으므로 인터넷에 지속 공개할 때는 아래 Apache 구성 등을 통해 HTTPS로 제공하세요.

`--host 0.0.0.0`은 서버의 모든 IPv4 인터페이스에서 연결을 받는 설정입니다.
`192.168.x.x` 주소만 허용한다는 의미가 아닙니다. 시작 로그에 다음 주소가 함께 나올 수 있습니다.

```text
Running on all addresses (0.0.0.0)
Running on http://127.0.0.1:7078
Running on http://192.168.x.x:7078
```

여기서 `192.168.x.x`는 서버의 내부 주소를 보여 주는 안내입니다. 앱에는 접속 클라이언트를
192 대역으로 제한하는 규칙이 없습니다. 반대로 `127.0.0.1`에서만 대기한다면 외부 접속은
포트포워딩을 설정해도 불가능합니다. `--root /`의 "허용된 루트"는 **파일시스템 접근 범위**이며
접속 IP 대역 설정이 아닙니다. 운영 시에는 필요한 원본·DB·관리 폴더가 포함되는 범위로 제한하세요.

#### 공유기 포트포워딩

공유기에는 다음과 같이 설정합니다. `192.168.x.x`는 실제 서버의 내부 IPv4 주소로 바꿉니다.

| 항목 | 설정 |
| --- | --- |
| 프로토콜 | TCP |
| 외부 포트 | 7078 |
| 내부 목적지 IP | 서버의 내부 IPv4 주소 (`hostname -I`로 확인) |
| 내부 목적지 포트 | 7078 |

서버의 내부 IP가 바뀌지 않도록 DHCP 예약 등을 설정합니다. 외부에서는 `http://공인IP:7078/`로
접속하며, 브라우저가 자동으로 HTTPS로 바꾸지 않았는지 확인하세요. 위 명령은 HTTP 서버를
실행하므로 HTTPS 주소로 직접 연결할 수 없습니다. `0.0.0.0`은 브라우저 접속 주소가 아닙니다.

#### 포트포워딩을 설정했는데도 연결되지 않을 때

1. **서버가 실제로 외부 인터페이스에서 대기하는지 확인합니다.** Linux 서버에서 실행합니다.

   ```bash
   sudo ss -ltnp 'sport = :7078'
   curl --connect-timeout 5 -I http://127.0.0.1:7078/
   ```

   `ss`의 로컬 주소가 `0.0.0.0:7078`이면 모든 IPv4 인터페이스에서 대기 중입니다.
   `127.0.0.1:7078`이면 실행 명령에 `--host 0.0.0.0`을 추가하세요.
   암호 설정 후 `/`는 로그인 화면을 `200`으로 반환하고, `/api/config` 같은 보호 API는
   인증이 없으면 `401 Unauthorized`를 반환합니다.
   비밀번호를 직접 명령에 적지 않고 인증까지 확인하려면 다음 명령을 실행해 프롬프트에서 입력합니다.

   ```bash
   curl --connect-timeout 5 -I -u photo http://127.0.0.1:7078/api/config
   ```

2. **같은 LAN의 다른 기기에서 `http://서버내부IP:7078/`로 접속합니다.** 서버 내부에서만
   접속된다면 바인딩·서버 방화벽·내부 네트워크를 먼저 확인합니다. Ubuntu에서 UFW를 사용한다면
   아래 명령으로 상태를 확인하고, 활성화된 경우 필요한 TCP 포트를 허용합니다.

   ```bash
   sudo ufw status
   sudo ufw allow 7078/tcp
   ```

3. **휴대폰 Wi-Fi를 끄고 이동통신망에서 공인 IP로 시험합니다.** 같은 공유기 안에서 공인 IP로
   접속하는 것은 NAT loopback/hairpin 기능에 따라 실패할 수 있습니다. 내부에서 공인 IP 접속만
   실패하고 이동통신망에서는 성공하면 앱의 IP 제한 문제가 아닙니다.

4. **LAN 접속은 되지만 외부에서만 실패하면 공유기·상위 네트워크를 확인합니다.** 포트포워딩의
   목적지 IP가 현재 서버 IP인지, 내부·외부 포트가 모두 7078인지 확인합니다. 공유기의 WAN IPv4와
   접속에 사용하는 공인 IPv4도 비교하세요. 이중 NAT이면 상위 공유기에서도 전달 설정이 필요할 수
   있습니다. WAN 주소가 사설 주소 또는 `100.64.0.0/10` 범위라면 상위 NAT/CGNAT 가능성이 있어
   해당 공유기의 포트포워딩만으로는 해결되지 않을 수 있습니다. VPN·클라우드 환경에서는 출구
   공인 IP와 수신 가능한 IP가 다를 수 있으며, 보안 그룹·네트워크 방화벽도 확인해야 합니다.

5. **요청이 서버까지 도착하는지 확인합니다.** 외부 기기에서 접속하면서 서버에서 실행합니다.

   ```bash
   sudo tcpdump -ni any 'tcp port 7078'
   ```

   외부 요청 패킷이 보이지 않으면 서버 앞단의 포워딩·공인 IP·상위 네트워크를 우선 확인합니다.
   패킷이 보이는데 응답이 없으면 서버의 대기 주소·방화벽·응답 경로를 확인합니다.
   `Connection refused`는 대기 프로세스 부재나 명시적 거절, 시간 초과는 패킷 차단·잘못된 전달
   경로 등의 가능성이 있습니다. `401`은 인증 요구이고 `403`은 HTTP 요청이 서버에 도착한 뒤
   거부된 상태이므로 연결 시간 초과와 구분하세요.

### 가로 단계 진행 표시

화면 상단의 **사진 병합 단계**에서 다음 네 단계를 가로로 확인할 수 있습니다. 작은 화면에서는 단계 목록을 좌우로 스크롤하세요. 단계 버튼을 누르면 해당 설정·작업 위치로 이동하며 작업을 자동 실행하지는 않습니다.

| 단계 | 완료 판정과 표시 |
| --- | --- |
| 1. ID·소스 설정 | 소스 ID·카테고리·소유자와 관리 루트 설정 확인. 기본 분류·소유자 값도 유효한 설정으로 사용 |
| 2. 스캔·JSON 생성 | 현재 설정에 맞는 모든 등록 소스의 목록 집계·파일 처리가 오류 없이 완료되어야 완료. 소스별 완료 수와 파일 처리 수·백분율 표시 |
| 3. DB 구성·반영 | 해당 스캔의 월별 JSON·`index.json` 발행이 모두 끝나야 완료. 스캔 후 자동으로 수행되며 별도의 DB 생성 버튼은 없음 |
| 4. 관리 디렉토리 병합 | 현재 활성 항목 모두에 현재 분류/소유자/연월 경로의 사용 가능한 관리 복사본이 DB에 등록되어야 완료. 복사 수와 등록 수 표시 |

색상은 **초록=완료, 파랑=진행 중, 주황=확인 필요, 빨강=실패, 회색=대기**입니다. 색상 외에도 기호·상태 문구를 함께 표시합니다. 목록 집계와 DB 발행처럼 정확한 비율이 없는 동안은 미확정 진행 막대를 표시합니다. 일부 파일 오류, 중지, 공간 부족은 전체 완료로 표시하지 않으며 기존 작업 내역에서 원인과 이어하기를 확인할 수 있습니다. 활성 파일이 없는 경우에는 병합할 대상이 없다는 안내를 표시합니다.

설정·스캔 체크포인트·현재 JSON 카탈로그·병합 작업 기록을 읽어 약 **2초마다** 갱신하므로 새로고침 후에도 상태를 복원합니다. CLI에서 끝낸 스캔·병합 기록도 반영합니다. 소스 추가·변경, 재스캔, 분류 경로 변경 시 필요한 단계가 다시 대기/확인 상태로 계산됩니다. 웹서버 재시작으로 중단된 웹 작업은 중단 상태로 표시하며, CLI 강제 종료 시에는 마지막 저장 상태가 남을 수 있습니다.

전체 퍼센트는 각 단계를 같은 비중으로 계산한 **단계 기준 진행률**이며 남은 시간 예측이 아닙니다. 병합 완료 역시 **DB에 등록된 복사 상태** 기준으로, 폴링마다 모든 파일을 다시 읽어 무결성을 검사하지 않습니다. 실제 파일 누락·내용 확인은 정밀 파일 확인 또는 CLI `compare`로 수행하세요. 네트워크·조회 오류가 나면 이전 표시가 최신이 아닐 수 있다는 경고를 보여줍니다.

`GET /api/workflow`는 `steps`, `completed_steps`, `total_steps`, `percent`, `note`를 반환하며 기존 인증과 `Cache-Control: no-store`를 적용합니다. 상태 조회는 사진이나 DB를 변경하지 않습니다. 카탈로그와 병합 세션 집계는 변경된 세대·기록만 다시 읽어 반복 조회 비용을 줄입니다.

### 사진·동영상 다운로드

라이브러리 갤러리의 체크박스로 파일을 선택하고 **선택 파일 다운로드**를 누릅니다. 한 개는 원래 이름의 개별 파일로, 여러 개는 ZIP으로 내려받습니다. 현재 페이지 전체 선택을 사용할 수 있으며 한 번에 최대 100개를 지원합니다. 상세 미리보기의 **이 파일 다운로드**로도 받을 수 있습니다. 페이지·필터 변경 시 선택은 기존 방식대로 초기화됩니다.

ZIP은 서버의 백그라운드 워커가 `db/downloads` 아래에 생성하므로 다른 작업이 있으면 대기합니다. 준비 후 브라우저의 기본 다운로드로 전송하며 전체 ZIP을 브라우저 메모리에 미리 올리지 않습니다. 사진·동영상은 재압축하지 않고 원본 바이트로 보존하며, ZIP 안에서 이름이 겹치면 `_중복`, `_중복_2`로 구분합니다. 관리 복사본이 있으면 우선 사용하고 없으면 등록된 원본에서 읽습니다. 원격 파일도 지원하며 ZIP 준비 중 크기·SHA-256이 스캔 정보와 다르면 오류로 중단하고 재스캔을 안내합니다. 일부 파일을 조용히 누락한 ZIP은 제공하지 않습니다.

다운로드 링크는 준비 완료 후 **1시간** 유효하며 작업 내역 카드에서도 다시 받을 수 있습니다. 만료된 ZIP과 메타데이터는 다음 ZIP 준비·만료 링크 조회 시 정리하며, 유휴 상태에서 정기 삭제하는 기능은 아닙니다. ZIP 디스크 공간은 기본 `scan_min_free_mb` 여유 기준과 선택 파일 용량을 고려하고, 원격 임시 다운로드 디스크도 검사합니다. 디스크 부족·파일 누락·준비 오류 시 임시 ZIP은 제거하며 원본과 분류 정보는 변경하지 않습니다. ZIP 파일은 DB 백업에 꼭 포함할 필요가 없습니다. 이미 준비된 ZIP은 원본의 휴지통 이동과 별개로 만료 시까지 유지됩니다.

### 파일 업로드

상단 **파일 업로드** 탭에서 웹서버의 저장 디렉토리를 입력하고 사진·동영상 파일을 선택한 뒤 **업로드 시작**을 누르세요. **현재 탐색 경로 사용**으로 현재 경로 설정 값을 가져올 수 있습니다. 저장 위치는 `--root` 안의 **로컬/마운트 디렉토리**여야 합니다. 없는 경로를 입력한 경우 **디렉토리 생성**을 누르면 필요한 상위 폴더까지 함께 만듭니다. 생성한 경로는 업로드 저장 위치에 자동으로 적용되고, **저장 폴더 탐색**으로 바로 열 수 있습니다. 이미 있는 디렉토리는 그대로 사용하며, 같은 경로에 파일이 있으면 오류를 표시하고 보존합니다. 업로드 중에는 디렉토리 생성 버튼을 사용할 수 없습니다. 브라우저가 있는 컴퓨터의 파일을 서버로 전송하며 원격 HTTP/WebDAV URL로 직접 업로드하지는 않습니다.

- 한 번에 최대 **100개**를 순서대로 전송합니다. 현재 파일의 바이트 진행률과 각 파일의 성공·실패·미전송 상태를 표시합니다.
- 기본 파일당 한도는 **4096 MiB (4 GiB)**입니다. 서버 시작 전 `PHOTO_BROWSER_UPLOAD_MAX_MB` 환경변수를 1 이상의 정수로 지정해 변경할 수 있습니다. 예: PowerShell `$env:PHOTO_BROWSER_UPLOAD_MAX_MB='8192'`, Linux `export PHOTO_BROWSER_UPLOAD_MAX_MB=8192`. 서버 재시작 후 적용됩니다. 일반 JSON API 요청 한도는 기존 **2 MiB**를 유지합니다. Flask **3.1 이상**이 필요하므로 변경된 `requirements.txt`로 의존성을 갱신하세요.
- 지원 확장자는 `.jpg`, `.jpeg`, `.png`, `.gif`, `.webp`, `.mp4`, `.mov`, `.avi`입니다. 확장자와 빈 파일 여부를 검사하며 파일 내용의 디코딩 검증은 하지 않습니다.
- 파일 이름이 겹치면 `_중복`, `_중복_2` 등을 붙여 모두 보존합니다. 같은 내용이라도 업로드 시에는 별도 파일로 저장하며 기존 파일을 덮어쓰지 않습니다. 파일명에 사용할 수 없는 문자는 정리합니다. 브라우저가 제공하는 원본 수정 시각을 유지해 기존 폴더 탐색의 날짜 그룹에도 반영합니다.
- 임시 파일에 블록 단위로 저장하고 전송이 완료된 후 최종 이름으로 공개합니다. 같은 디렉토리 내 하드 링크 생성을 지원하는 저장소가 필요하며, 지원하지 않거나 권한이 없으면 해당 파일을 오류로 표시합니다. 설정의 `scan_min_free_mb`를 안전 여유 공간으로 사용하며, 전송 전 남은 파일 용량과 전송 중 디스크 여유 공간을 검사합니다. 전송 실패·연결 끊김·용량 부족 시 임시 파일을 정리합니다. 서버 프로세스 강제 종료 시 남은 `.photo-upload-*.part`는 완성된 사진으로 표시되지 않으며, 실행 중인 업로드가 없는지 확인한 뒤 정리할 수 있습니다.
- **현재 파일 완료 후 중지**는 현재 전송·저장을 마친 뒤 나머지 파일을 전송하지 않습니다. 성공한 파일은 그대로 남습니다. 재시도할 때 실패·미전송 파일만 다시 선택하세요. 연결이 끊긴 경우에는 서버 저장 여부가 불확실할 수 있으므로 저장 폴더를 먼저 확인하세요.

완료 후 **저장 폴더 탐색**으로 업로드한 사진을 확인할 수 있습니다. 업로드 자체는 라이브러리 JSON을 생성하지 않습니다. 이벤트·태그로 관리하려면 해당 폴더를 소스로 등록하고 **스캔 / JSON 생성**을 실행하세요.

디렉토리 생성은 `POST /api/uploads/directory`에 JSON `{"directory":"서버 경로"}`와 `X-Photo-Browser: 1` 헤더를 전송합니다. 생성 시 201, 기존 폴더이면 200과 `directory`, `created`를 반환합니다. 허용된 루트 밖의 경로는 거부하며, 쓰기 권한 오류는 409로 응답합니다.

업로드 설정은 `GET /api/uploads/settings`, 업로드는 `POST /api/uploads?directory=<서버 디렉토리>&name=<파일명>&modified=<원본 수정 Unix 밀리초>`를 사용합니다. 요청 본문에는 **파일 1개의 원본 바이트**를 넣고 `Content-Type: application/octet-stream`, `X-Photo-Browser: 1`을 지정합니다. `modified`는 선택 항목입니다. 성공 시 HTTP 201과 저장 경로·파일명·크기·SHA-256·이름 변경 여부를 반환합니다. 기존 인증과 Origin 검사를 적용하며, 크기 초과는 413, 디스크 공간 부족은 507로 응답합니다. 리버스 프록시에서도 큰 요청을 허용하고 전송 시간 제한을 맞춰야 합니다. Apache/Nginx 등 앞단에서 차단하면 앱에 도달하기 전에 실패할 수 있습니다.

**기존 폴더 탐색에서도 다운로드할 수 있습니다.** 스캔 시작으로 폴더를 조회한 다음 사진·동영상 카드의 체크박스를 선택하고 **선택 파일 다운로드**를 누르세요. 1개는 원본 파일, 여러 개는 ZIP으로 받습니다. **표시된 파일 선택**은 현재 화면에 표시한 파일 중 앞의 최대 100개를 선택합니다. 미리보기의 **이 파일 다운로드**로도 개별 원본을 받을 수 있습니다. 폴더·날짜·형식 변경 또는 다음 파일 불러오기로 결과를 다시 조회하면 선택은 초기화됩니다. 불러온 결과를 100개 더 표시할 때는 기존 선택을 유지합니다.

라이브러리 등록이나 JSON 스캔 저장 없이 현재 허용된 루트 안의 파일을 읽습니다. ZIP은 기존 라이브러리 다운로드와 동일하게 중복 이름 보존, 디스크 공간 검사, 작업 진행 표시, 1시간 유효 링크를 적용합니다. 폴더 파일에는 저장된 SHA-256이 없으므로 요청 시 파일 크기·수정 시각·파일 식별 정보를 기록하고 ZIP 준비 전후에 변경 여부를 확인합니다. 파일 누락·변경 시 전체 ZIP 준비가 실패하며 원본은 변경하지 않습니다. 개별 수신은 `GET /media?path=<경로>&download=1`, ZIP 준비는 `POST /api/folder-downloads`에 `{"paths":["절대경로1","절대경로2"]}`를 전송하며 `job_id`로 진행 상태를 조회합니다.

개별 파일은 `GET /api/library/<media_id>/file?download=1`, ZIP 준비는 `POST /api/downloads`에 `{"ids":["미디어ID1","미디어ID2"]}`, ZIP 수신은 `GET /api/downloads/<download_id>`를 사용합니다. ZIP 준비 응답은 `job_id`를 반환하고 기존 작업 조회 API로 상태를 확인합니다. 모든 요청은 앱의 기존 인증과 로컬·원격 경로 제한을 따릅니다. 휴지통·영구 삭제 항목은 새 다운로드 준비 대상에서 제외됩니다.

### 작업 시작·완료 시각과 TXT 보관

작업 내역 카드에 스캔·병합 등 작업의 **시작 시각**, **완료 / 종료 시각**, **경과 시간**을 한국 시간(KST)으로 표시합니다. 완료된 카드의 제목에도 완료 시각을 표시하므로 카드를 접어도 확인할 수 있습니다. 진행 중에는 종료 시각 대신 진행 중이라고 표시하며, 과거 기록에 시각이 없으면 임의로 추정하지 않고 `기록 없음`으로 표시합니다. 병합을 이어한 경우 이번 실행의 시작 시각과 최초 병합 시작을 함께 표시하며, 병합 경과 시간에는 중지·대기 시간이 포함됩니다.

작업이 종료되면 카드의 **보관 (TXT)** 버튼을 누를 수 있습니다. UTF-8 TXT 파일에 작업 ID·종류·소스·상태, 등록·시작·종료·보관 시각, 처리 개수·진행률·오류·마지막 처리 파일과 전체 작업 JSON을 저장합니다. 파일은 **서버의** `DB/job-archives/작업ID.txt`에 생성되며, 버튼 아래에 전체 경로를 표시합니다. 예를 들어 DB가 `/data/photo_db`라면 `/data/photo_db/job-archives/작업ID.txt`입니다. 브라우저 컴퓨터로 자동 다운로드하는 기능은 아닙니다.

보관 경로는 작업 기록에도 저장하여 페이지 새로고침·서버 재시작 후 다시 표시합니다. 같은 작업을 다시 보관하면 같은 TXT 파일을 갱신하며, 기존 작업 내역과 사진·DB의 미디어 정보는 유지합니다. 대기·진행·중지 요청 중인 작업은 종료 후 보관할 수 있습니다. 저장 오류가 발생하면 실패 내용을 표시하고 재시도할 수 있습니다.

API는 `POST /api/jobs/작업ID/archive`이며 기존 비밀번호 인증·변경 요청 헤더·동일 Origin 검사를 적용합니다. 응답의 `path`는 서버의 TXT 절대 경로, `saved_at`은 보관 시각입니다.

### CLI에서 설정·스캔 상태 확인 및 병합

웹에서 저장한 DB를 서버 없이도 조회하고 병합할 수 있습니다. 저장소 루트에서 서버와 동일한 `--db`, `--root`를 지정하세요. Python 3.10 이상과 위 설치 환경을 사용합니다.

```bash
# 저장된 설정과 실제 DB·허용 루트 확인
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data config

# 등록된 모든 소스의 최신 스캔 상태·처리 수·오류·JSON 발행 여부 확인
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data status
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data status --source-id local_photos

# 대상 경로 미리보기 후 전체 병합 복사 실행
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data merge --preview
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data merge

# 일부 항목만 병합하거나 중지한 병합 이어하기
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data merge --media-id MEDIA_ID
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data merge --resume MERGE_ID

# 최신 병합 상태·진행률·현재 처리 파일 조회
python3 apps/photo/photo_browser/cli.py --db /data/photo_db merge-status

# 2초마다 갱신 (Ctrl+C로 조회 종료, 병합은 계속 실행)
python3 apps/photo/photo_browser/cli.py --db /data/photo_db merge-status --watch

# 특정 병합을 5초마다 조회
python3 apps/photo/photo_browser/cli.py --db /data/photo_db merge-status --merge-id MERGE_ID --watch --interval 5

# 원본과 관리 복사본의 파일 수·용량·SHA-256 비교
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data compare
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data compare --source-id local_photos

# 빠른 크기 비교 (동일 크기의 내용 손상은 검출하지 못함)
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data compare --quick
```

`merge-status`는 웹·CLI 병합이 저장한 최신 진행 기록을 JSON으로 출력합니다.
`items[0]`의 `status`, `processed`, `total`, `percent`, `current_file`, `current_action`으로
상태·파일 개수 기준 진행률·현재 작업을 확인하세요. 목록 집계 등 전체 개수가 아직 정해지지 않은
단계에서는 `total`과 `percent`가 `null`일 수 있습니다. 완료 후 `current_file`은 마지막 처리 파일입니다.
기록이 없으면 `items: []`와 안내 메시지를 출력합니다. 특정 ID가 없으면 오류로 종료합니다.

조회는 DB나 관리 폴더를 수정하지 않으며, 쓰기 잠금 없이 동작하므로 병합 중에도 사용할 수 있습니다.
`--root` 지정과 서버 실행은 필요하지 않습니다. `--watch`는 완료 후에도 계속 갱신하며,
`--merge-id`를 생략하면 새 병합 기록이 생겼을 때 최신 기록으로 전환합니다.
기본 간격은 2초이고 `--interval`에는 0보다 큰 초 단위 값을 지정합니다.

이번 버전부터 웹·CLI 병합은 `DB/merge-progress/`에 약 1초 간격과 주요 복사·검증 단계 전후에
진행 정보를 저장합니다. 기존 실행의 경우 `DB/merges/` 체크포인트와 `DB/jobs/` 작업 기록도 조회합니다.
출력의 `record_type`, `record_file`, `updated_at`에서 기록 출처와 갱신 시점을 확인할 수 있습니다.
이 값은 마지막으로 저장된 상태이며 프로세스 생존 여부를 확인하는 기능은 아닙니다.
강제 종료된 프로세스의 기록은 `running`으로 남아 있을 수 있습니다.
손상된 기록은 건너뛰고 `errors`에 표시합니다.

출력은 JSON입니다. `status`의 `scan_complete`는 스캔 완료와 월별 JSON 발행을 모두 확인하며, 개별 파일 실패는 `error_count`와 `scan.errors`에서 확인합니다. 아직 스캔하지 않은 소스는 `not_scanned`입니다. `running`은 마지막 저장 상태이므로 강제 종료 후에도 남을 수 있습니다. 실시간 서버 작업 상태는 웹 화면에서 확인하세요.

`--db`를 생략하면 `PHOTO_BROWSER_DB`, 환경변수도 없으면 `apps/photo/photo_browser/db`를 사용합니다. 기존 설정이 없는 DB는 오류로 처리합니다. 원격 병합에는 서버와 같은 인증 환경변수를 설정해야 합니다. 병합은 동기 실행되며 종료할 때 결과와 `merge_id`를 출력합니다. `Ctrl+C`는 현재 파일 처리 후 중지 상태를 저장합니다. 중지·복사 오류는 종료 코드 1, 정상 완료와 조회는 0을 반환합니다. 원본은 유지하며 기존 대상 파일의 내용이 다르면 `_중복`, `_중복_2` 등의 이름으로 별도 복사합니다. 서버가 실행 중이어도 사용할 수 있지만 다른 쓰기 작업과 겹치면 기존 DB 잠금에 의해 거부됩니다.

`compare`는 원본 디렉토리를 다시 탐색하고 DB에 등록된 활성 원본·관리 복사본과 비교합니다. `sources`에는 소스별 실제 미디어 파일 수·총 바이트와 DB의 활성 항목 수·바이트를, `managed`에는 관리 디렉토리 전체 미디어 파일 수·총 바이트와 비교한 고유 복사본 수·바이트를 출력합니다. `--source-id`로 제한해도 `managed.file_count`와 `managed.total_bytes`는 전체 관리 디렉토리 집계입니다. 스캔과 같은 확장자만 대상으로 하며 AppleDouble(`._*`), 심볼릭 링크, DB·관리 디렉토리 및 `.trash`는 원본 탐색에서 제외합니다. 텍스트 파일 등은 집계하지 않습니다.

기본 검증은 현재 원본과 관리 복사본의 크기·SHA-256이 스캔 당시 값과 같은지 확인합니다. 파일 수가 같더라도 내용이 다르면 실패합니다. 중복 원본이 하나의 관리 복사본을 공유하거나 휴지통 처리한 항목이 있으면 단순 합계가 달라질 수 있으므로, 합계의 일치만으로 성공을 판정하지 않습니다. 비활성 원본은 복사 검증에서 제외하고 `excluded_inactive_count`로 표시합니다. 추가로 남아 있는 관리 파일은 전체 집계에 포함하되 복사 실패로 판정하지 않습니다.

`ok: true` 및 종료 코드 0은 선택한 소스에서 문제를 발견하지 않았다는 뜻입니다. 문제는 `issues`에 원본 누락·변경, 미스캔 파일(`not_scanned`), 미등록 복사본(`copy_not_registered`), 복사본 누락·접근 실패, 내용 불일치(`copy_mismatch`) 등으로 표시하며 종료 코드 1을 반환합니다. `verified_item_count`는 원본과 하나 이상의 등록된 복사본이 검증을 통과한 항목 수입니다. 파일과 메타데이터를 수정하지 않으며, 서버 작업과 겹치지 않도록 DB 작업 잠금을 획득합니다. 외부 프로그램의 파일 변경까지 막지는 않으므로 원본 파일 변경이 없는 동안 실행하세요. 원격 소스는 목록을 다시 읽고 파일을 내려받아 비교하므로 인증 환경변수·네트워크와 임시 공간이 필요하고 시간이 걸릴 수 있습니다.

1. `소스·스캔·병합`에서 **관리 디렉토리**를 먼저 저장합니다. `--root` 안에 있으며 DB와 분리된 경로를 지정하세요.
2. 소스 ID, 프로토콜, 경로, 카테고리, 소유자 ID를 등록합니다. 추가 디렉토리도 별도 소스로 등록할 수 있습니다.
3. `스캔 / JSON 생성`으로 등록합니다. 로컬 증분 스캔은 용량·수정 시각이 같은 항목의 재분석을 생략합니다. `처음부터 전체 재스캔`은 목록·해시·메타데이터를 처음부터 다시 읽습니다. 중지한 스캔은 `중단 지점부터 이어하기`로 재개합니다.
4. `전체 병합 미리보기`의 대상 경로를 확인하고 `전체 병합 실행`을 누릅니다. 소스 원본은 유지합니다.
5. 라이브러리에서 사진을 선택해 이벤트 이름, 태그, 사람 ID, 카테고리, 소유자를 지정합니다. 체크한 필드만 **교체**하며 쉼표로 여러 값을 입력합니다. 재스캔해도 입력값을 보존합니다.
6. 이벤트·태그·사람·카테고리·소유자·날짜 범위 필터를 조합합니다. 하루만 검색하려면 시작일과 종료일을 같게 설정합니다. 사진을 누르면 파일 경로, 촬영 위치, 날짜 근거, 검증 결과 등 상세 JSON을 확인할 수 있습니다.
7. `정밀 파일 확인`은 선택 파일의 존재·용량·SHA-256을 확인합니다. 원격 파일은 내려받아 검사하므로 시간이 걸릴 수 있습니다.

기본 DB는 `apps/photo/photo_browser/db`입니다. `--db` 또는 `PHOTO_BROWSER_DB`로 바꿀 수 있습니다. 서버를 중지한 상태에서 `config.example.json`을 DB의 `config.json`으로 복사해 경로를 수정해도 됩니다. Windows에서는 `E:/photos`처럼 경로를 지정할 수 있습니다. 프론트엔드에 입력하는 경로는 서버의 경로입니다.

### 저장 경로의 구분

| 경로 | 용도 | 예시 |
| --- | --- | --- |
| 허용 루트 `--root` | 로컬 파일 접근을 허용할 경계 | `/data` |
| 시작 폴더 `--directory` | 앱을 열었을 때 처음 표시할 폴더 | `/data/photos` |
| 소스 `sources[].root` | 원본을 읽을 디렉토리 또는 원격 URL | `/data/incoming` |
| 관리 경로 `managed_root` | 병합 복사본과 `.trash` 보관 | `/data/photo_library` |
| DB `--db` | 설정, 인덱스, 메타데이터, 체크포인트 보관 | `/data/photo_db` |

**입력 소스 사진 디렉토리**는 `소스·스캔·병합 → 소스 등록`에서 경로(`sources[].root`)로 지정합니다. `/data/photos1`, `/data/photos2`처럼 여러 원본 폴더를 별도 소스로 등록한 뒤 각각 스캔할 수 있습니다. `--directory`는 화면의 탐색 시작 위치만 지정하며 병합 입력 소스를 등록하지 않습니다.

**출력 디렉토리와 병합 파일이 생성되는 디렉토리는 관리 디렉토리(`managed_root`)를 뜻합니다.** `소스·스캔·병합 → 관리 디렉토리`에서 `/data/photo_library` 같은 경로를 입력하고 저장하세요. 별도의 `--output` 실행 옵션은 없습니다. 실제 사진·동영상 복사본은 다음 구조로 생성됩니다.

```text
/data/photo_library/카테고리/소유자/연도/월/원본파일명
# 예: /data/photo_library/family/default/2026/10/IMG_0001.jpg
```

촬영 날짜가 없는 파일은 연도와 월에 `unknown/unknown`을 사용합니다. 병합은 여러 사진을 한 파일로 합치는 작업이 아니라, 원본 파일을 유지하면서 위 폴더 구조에 복사하는 작업입니다. 같은 DB와 관리 디렉토리를 유지하면 기존 사진은 그대로 두고 새 사진을 추가합니다. 새 소스 사진과 크기·SHA-256이 같은 관리 사진은 검증 후 재사용합니다. 대상 경로에 같은 내용(SHA-256)의 파일이 있으면 재사용합니다. 내용이 다르면 기존 파일을 덮어쓰지 않고 `사진_중복.jpg`, `사진_중복_2.jpg`처럼 접미사와 번호를 붙여 모두 보존합니다. 이름 충돌을 해결한 항목은 정상 복사로 기록하며, 실제 읽기·쓰기·검증 실패만 오류로 기록합니다.

`--db`는 설정·인덱스·메타데이터·체크포인트 등 JSON 파일의 저장 위치입니다. 사진 복사본은 DB가 아니라 관리 디렉토리에 저장됩니다. 프론트엔드의 **현재 경로 설정**에서 입력 소스, 출력 관리 디렉토리, DB 경로와 각 역할을 확인할 수 있습니다.

관리 경로는 허용 루트 내부의 별도 하위 디렉토리여야 하며 DB와 서로 포함 관계가 될 수 없습니다. 관리 경로 자체나 DB를 스캔 소스로 지정하지 마세요. 상위 디렉토리를 스캔할 때는 관리 경로·DB·디렉토리 심볼릭 링크를 순회 대상에서 제외합니다. DB는 별도 디스크에 지정할 수도 있지만, 관리 복사본과 로컬 소스는 허용 루트 안에 있어야 합니다.

최초 자동 생성되는 관리 경로는 기본적으로 `DB 상위 디렉토리/library`입니다. 제한된 `--root`를 사용했다면 이 기본 경로가 허용 루트 밖일 수 있으므로, 첫 스캔 전에 설정 화면에서 실제 경로를 저장하세요.

### 권장 폴더 배치

원본 사진, 병합 복사본, JSON DB를 같은 상위 폴더 아래의 서로 분리된 폴더에 두면 역할을 구분하기 쉽습니다.

```text
/data/photo_system/
├── originals/                 # 입력 원본
│   ├── phone/
│   ├── camera/
│   └── old_backup/
├── photo_library/             # 병합 복사본 출력
│   └── family/default/2026/10/IMG_0001.jpg
└── db/                        # JSON 설정·메타데이터·작업 기록
```

저장소 루트에서 다음과 같이 실행합니다.

```bash
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/app.py \
  --root /data/photo_system \
  --directory /data/photo_system/originals \
  --db /data/photo_system/db
```

`소스·스캔·병합`에서 관리 디렉토리를 `/data/photo_system/photo_library`로 저장하고, 아래 원본 폴더들을 별도 소스로 등록한 다음 각각 스캔하고 병합합니다.

| 소스 ID | 원본 경로 |
| --- | --- |
| `phone` | `/data/photo_system/originals/phone` |
| `camera` | `/data/photo_system/originals/camera` |
| `old_backup` | `/data/photo_system/originals/old_backup` |

`originals` 전체를 소스로 등록했다면 그 하위의 `phone` 등을 다시 별도 소스로 등록하는 중첩은 피하세요. DB와 관리 디렉토리는 서로 포함되지 않게 유지합니다. 백업할 때는 관리 복사본과 DB를 함께 보관해야 앱에서 추가한 태그와 원본·복사본 위치 관계도 복원할 수 있습니다. 앱에서 입력한 태그는 JSON DB에 저장되며 사진 파일 내부에 새로 기록되지 않습니다.

### JSON 경로 설계 권장안 (향후 개선)

**현재 구현은 사진 항목의 `locations`에 절대 경로와 URI를 저장합니다.** 병합 복사가 성공하면 같은 사진 항목에 `role: managed` 위치가 추가되며 원본 위치와 공통 태그·촬영 정보는 유지됩니다. 아래 상대 경로 구조는 아직 구현되지 않은 개선 제안입니다. 적용하려면 경로를 읽고 쓰는 코드와 기존 DB를 함께 변환해야 하므로 기존 JSON만 직접 수정하지 마세요.

장기적으로는 설정에 실제 저장 위치인 절대 경로를 모으고, 개별 사진에는 기준점과 상대 경로를 저장하는 구성을 권장합니다. 다음은 필요한 필드만 발췌한 설정 예시입니다.

```json
{
  "managed_root": "/data/photo_system/photo_library",
  "sources": [
    {
      "source_id": "phone",
      "protocol": "file",
      "root": "/data/photo_system/originals/phone"
    }
  ]
}
```

개별 사진 항목의 제안 구조는 다음과 같습니다.

```json
{
  "media_id": "고유ID",
  "sha256": "파일내용해시",
  "classification": {
    "tags": ["가족", "여행"]
  },
  "locations": [
    {
      "role": "source",
      "source_id": "phone",
      "relative_path": "DCIM/IMG_0001.jpg"
    },
    {
      "role": "managed",
      "relative_path": "family/default/2026/10/IMG_0001.jpg"
    }
  ]
}
```

원본은 `source_id`에 해당하는 소스의 `root`와 상대 경로를 합쳐 찾고, 관리 복사본은 `managed_root`와 상대 경로를 합쳐 찾도록 합니다. 태그 등 공통 메타데이터는 사진 항목 한 곳에서 관리합니다. 이 구조에서는 저장 장치나 상위 폴더가 바뀌어도 설정의 기준 경로만 변경할 수 있습니다. 구현 시 상대 경로가 기준 폴더 밖으로 벗어나지 않도록 검증하고, 원격 소스 URL 처리와 기존 절대 경로 DB의 변환도 함께 지원해야 합니다.

### JSON 구조 예시 (현재 구현)

월별 청크는 `schema_version`, `item_count`, `items`를 포함합니다. 다음은 핵심 필드만 발췌한 예시이며, 실제 파일에는 수정 시각·해상도·검증 결과 등이 추가됩니다.

```json
{
  "schema_version": 1,
  "item_count": 1,
  "items": [
    {
      "media_id": "9b43f64a446b4178aa4aa18ade9f707a",
      "name": "IMG_1234.jpg",
      "media_type": "image",
      "size_bytes": 4281530,
      "sha256": "SHA-256 해시 문자열",
      "classification": {
        "category_id": "family",
        "owner_id": "person001",
        "person_ids": ["person001", "person002"],
        "events": ["제주도 가족여행"],
        "tags": ["여행", "바다"]
      },
      "capture": {
        "captured_at": "2026-10-20T15:30:00+09:00",
        "date_key": "2026-10-20",
        "date_basis": "exif.DateTimeOriginal",
        "location": null
      },
      "locations": [
        {
          "source_id": "local_photos",
          "role": "source",
          "protocol": "file",
          "location_type": "local",
          "host": "raspberrypi",
          "path": "/data/incoming/IMG_1234.jpg",
          "uri": "file:///data/incoming/IMG_1234.jpg",
          "status": "available"
        }
      ],
      "lifecycle": {"status": "active"}
    }
  ]
}
```

`owner_id`는 저장 경로를 나누는 소유자이고, `person_ids`는 사진과 관련된 사람들입니다. 이벤트는 현재 별도 이벤트 사전 ID가 아닌 **사진별 이름 배열**로 저장합니다. 이벤트 이름·태그·사람 ID는 정확히 일치하는 값으로 필터링하며, 이름 전체 변경은 해당 사진들을 선택해 일괄 편집합니다.

```text
db/
  config.json
  index.json                      # 현재 세대의 JSON 목록·날짜 범위·필터 인덱스
  media/family/person001/2026/10/
    media_<세대ID>_000001.json     # 같은 월의 미디어 최대 100개
    media_<세대ID>_000002.json
  duplicates/<세대ID>.json         # 동일 파일 및 촬영 시각·GPS 후보
  duplicates/latest.json          # 최신 중복 목록 경로
  scans/<스캔ID>.json
  scans/sessions/<소스ID>.json     # 최신 스캔 세션 참조
  scans/sessions/<스캔ID>/
    state.json                    # 진행률·중지 사유·여유 공간
    inventory.jsonl               # 발견한 파일 목록
    results.jsonl                 # 완료한 파일의 메타데이터·오류 저널
  plans/<작업ID>.json
  reports/merges/<보고서ID>.txt                  # 병합 재사용 파일별 경로와 해시
  reports/merges/<UTC시각>_<보고서ID>.json          # 상세 병합 보고서
  reports/merges/<UTC시각>_<보고서ID>.html          # 사람이 읽는 보고서
  reports/merges/<UTC시각>_<보고서ID>.summary.json  # 웹 목록용 요약
  jobs/<작업ID>.json
  trash/<휴지통ID>.json
  cache/                          # 원격 미리보기 캐시

관리 디렉토리/
  family/person001/2026/10/사진.jpg
  family/person001/2026/10/사진_중복.jpg
  .trash/<휴지통ID>/family/person001/2026/10/사진.jpg
```

각 미디어에는 고유 `media_id`, 이벤트 이름 목록(`classification.events`), 태그, 사람 ID, 촬영 정보, 파일 크기, SHA-256, 원본과 관리 복사본 목록(`locations`), 검증 결과, 삭제 상태를 기록합니다. 각 물리적 원본은 별도 항목으로 추적하며, 동일 내용은 중복 그룹으로 연결합니다. 같은 월·분류·소유자의 동일 파일명 후보에서 SHA-256이 같으면 관리 복사본을 재사용합니다. 원본 파일명을 우선 사용하고, 다른 내용의 파일과 이름이 겹치면 `_중복`, `_중복_2` 등의 접미사를 확장자 앞에 붙입니다. 원래 이름은 JSON의 `name`에 유지하며 실제 저장 위치는 `locations`에 기록합니다.

JSON은 임시 파일 작성 후 교체하고, 모든 청크가 완성된 후 `index.json`을 교체합니다. 이전 세대 JSON은 장애 복구를 위해 남습니다. 직접 `media` 아래 모든 파일을 합산하지 말고 **index.json에 기재된 청크만** 읽으세요. 현재 버전은 자동 정리 기능이 없으므로 대규모 라이브러리에서는 이전 세대와 캐시의 디스크 사용량을 관리해야 합니다. 필터 검색은 인덱스에서 청크를 좁힌 뒤 해당 JSON을 읽습니다. 전용 DB 검색 엔진은 아닙니다.

### 원격 소스

- **WebDAV**: Depth 1 PROPFIND로 하위 디렉토리를 순회하고 미디어를 GET으로 내려받아 분석합니다.
- **HTTP**: 소스 루트의 `manifest.json` 목록을 사용합니다. 일반 HTML 디렉토리 목록은 지원하지 않습니다. 아래 예시에서 실제 URL은 `<소스 루트>/camera/photo.jpg`입니다.

```json
{
  "files": [
    {"path": "camera/photo.jpg", "modified": "2026-10-20T12:00:00+09:00"},
    {"path": "camera/clip.mp4", "modified": "2026-10-20T12:01:00+09:00"}
  ]
}
```

원격 인증은 `credential_ref`에 `NAS_PHOTOS`를 지정하면 `NAS_PHOTOS_USER`, `NAS_PHOTOS_PASSWORD` 환경변수를 사용합니다. 비밀번호는 JSON에 저장하지 않습니다. 인증은 HTTP Basic이므로 원격 운영에는 HTTPS를 사용하세요. 저장소 바깥 URL과 리디렉션은 허용하지 않습니다. 원격 스캔은 현재 매번 파일을 다운로드합니다. 소스 등록을 해제하면 해당 원격 소스를 통한 재다운로드도 불가능하므로 필요한 병합을 먼저 완료하세요.

### 촬영 날짜·위치와 중복

라이브러리는 사진 EXIF `DateTimeOriginal`과 GPS, 동영상 `ffprobe` 메타데이터를 읽습니다. 동영상 분석에는 시스템의 `ffprobe`가 필요합니다(예: Raspberry Pi에서 `sudo apt install ffmpeg`). 도구가 없거나 메타데이터가 손상된 경우 오류를 기록하고 나머지 파일 정보를 저장합니다.

로컬 날짜는 촬영일 → 실제 생성일(운영체제가 제공할 때) → 수정일 순서입니다. Linux ctime은 생성일로 사용하지 않습니다. EXIF 시간대가 없으면 시각을 추정하지 않고 `timezone_status: unknown`으로 기록하며 원래 촬영일로 분류합니다. 원격 파일은 촬영일이 없으면 서버의 수정일을 사용하고, 그것도 없으면 `unknown/unknown`에 분류합니다. GPS가 없는 사진은 촬영 위치가 `null`입니다.

스캔은 GPS 좌표를 소수점 3자리로 반올림해 위치 태그(예: `37.567, 126.978`)를 만들고, 미디어 JSON의 `classification.location_tags`에 저장합니다. 원본 좌표(`capture.location`)와 사용자가 입력한 일반 태그는 유지합니다. GPS가 없는 항목은 위치 태그를 만들지 않습니다. 아래의 위치 조회 서버를 설정하지 않으면 좌표는 서버 밖으로 전송하지 않습니다. 이전 DB에 GPS가 이미 있으면 바로 위치로 검색할 수 있고, 다음 스캔에서 위치 태그가 저장됩니다.

라이브러리 탭의 **위치**에서 태그를 선택하면 해당 위치의 사진·동영상만 표시합니다. 각 항목의 **태그·DB 정보** 버튼으로 태그, GPS, 미디어 ID 등을 확인하고, **DB 원본 JSON 보기**를 펼쳐 전체 기록을 확인할 수 있습니다.

#### 국가·도시·구·동 이름으로 검색

Nominatim은 **Docker로 실행**합니다. 호스트에 PostgreSQL·PostGIS·Nominatim Python 패키지를 직접 설치하는 스크립트와 비도커 서버 실행 옵션은 제거했습니다. 로컬 Docker Engine 또는 Docker Desktop을 먼저 실행하고, 현재 사용자로 `docker info`가 정상 동작하는지 확인하세요.

Photo Browser와 독립적으로 운영하려면 [Nominatim Docker 서비스](nominatim/README.md#docker-독립-서비스)를 사용할 수 있습니다. `python3 apps/photo/photo_browser/nominatim/docker_service.py init`으로 설정을 생성한 뒤 `up`으로 실행하고 `check`로 준비 상태를 확인합니다. 독립 서비스 연결 시 `--nominatim-docker` 없이 조회 URL만 설정합니다.

```bash
python3 apps/photo/photo_browser/app.py --nominatim-docker
```

기존 `--host`, `--port`, `--root`, `--db`, `--directory` 옵션과 함께 사용할 수 있습니다. 기본 [Docker 이미지](https://github.com/mediagis/nominatim-docker)는 `mediagis/nominatim:5.3`입니다. 최초 실행 시 한국 지도를 내려받아 가져오며, 지도 DB는 Docker 영구 볼륨에 보존합니다. 다음 실행은 같은 볼륨의 DB를 재사용합니다. 호스트에는 PostgreSQL 포트를 공개하지 않고 조회 API만 `127.0.0.1:8080`에 연결합니다.

- `--nominatim-image`: Docker 이미지 (기본 `mediagis/nominatim:5.3`)
- `--nominatim-volume`: 지도 DB named volume (기본 `photo-browser-nominatim-5-3`)
- `--nominatim-pbf-url`: 최초 가져올 지도 HTTPS URL (기본 한국 Geofabrik 추출본)
- `--nominatim-port`: 로컬 조회 포트 (기본 8080)
- `--nominatim-ready-timeout`: 준비 대기 시간, 초 단위 (기본 7200)

Photo Browser 웹서버는 지도 준비를 기다리지 않고 시작합니다. **Nominatim** 전용 탭에서 사전 점검, 지도 다운로드 진행률·예상 남은 시간, DB 구축 단계, 준비 여부, 오류와 최근 로그를 확인하세요. 탭을 열면 2초마다 갱신하고, 실행 중 서비스 상태는 서버에서 3초마다 확인합니다. Nominatim 시작 오류가 나도 웹 화면은 유지됩니다. 위치 태그 조회는 준비 완료 후 사용하고, 준비 전에 스캔했다면 다시 스캔하세요. 시작한 컨테이너는 정상 종료나 Photo Browser 강제 종료 시 별도 감시 프로세스가 Docker API로 중지·제거합니다. 지도 볼륨은 삭제하지 않습니다. 같은 설정의 이미 실행 중인 관리 컨테이너는 재사용하고 종료 관리에서 제외합니다. Docker 데몬이 응답하지 않는 동안에는 컨테이너 정리가 지연될 수 있습니다.

이미지나 지도 범위가 달라지면 새 `--nominatim-volume`을 지정하세요. 다른 설정·관리되지 않은 볼륨, 다른 프로세스의 포트는 덮어쓰지 않고 오류를 표시합니다. [자세한 Docker 사용법](nominatim/README.md)을 참고하세요. 이 기능의 종료 감시는 Linux/macOS에서 지원합니다.

Docker 동시 실행 옵션 없이 이미 운영 중인 조회 API에 연결하려면 `PHOTO_BROWSER_REVERSE_GEOCODER_URL`을 설정할 수 있습니다. 이는 API 연결만 수행하며 서버를 설치·실행·종료하지 않습니다. `--nominatim-docker`와 함께 이 변수를 사용한다면 Docker가 사용하는 로컬 주소와 일치시켜야 합니다.

소스의 **스캔 / JSON 생성**과 실제 **병합**에서는 이름 태그가 아직 없는 GPS 좌표만 조회 서버로 전송합니다. 병합 미리보기는 조회하지 않습니다. 기존 GPS가 있으면 일반 스캔으로 이름을 채울 수 있습니다. 국가·도시·구·동 등 서버가 반환한 이름을 `capture.place`와 `classification.location_tags`에 저장합니다. 예를 들어 지도 데이터가 해당 이름을 반환하면 `한국`, `서울특별시`, `송파구`, `잠실동`을 위치 필터에서 선택하거나 검색창에 입력할 수 있습니다. 도로명과 번지는 태그에 넣지 않습니다. 동 이름의 표기와 상세 수준은 조회 서버의 지도 데이터에 따릅니다.

언어는 **영어 기본, 한국(KR)만 한국어** 정책을 사용합니다. 먼저 영어로 조회해 국가를 확인하고, 국가 코드가 `KR`이면 같은 좌표를 한국어로 조회합니다. 예를 들어 한국은 `한국 · 서울특별시 · 송파구 · 잠실동`, 미국은 `United States · New York · Manhattan`과 같은 이름을 저장합니다. 국가 코드는 대문자 ISO 2자리 형식으로 `capture.place.country_code`에, 요청 언어는 `capture.place.language`에 `ko` 또는 `en`으로 저장합니다. 국가 코드를 반환하지 않으면 추측하지 않고 `null`로 저장하며 영어를 요청합니다. 영어 번역이 없는 이름은 지도 서버의 원래 이름으로 반환될 수 있습니다.

이전 언어 정책의 캐시는 새 캐시와 구분합니다. 이미 저장된 이름은 다음 일반 스캔이나 실제 병합에서 새 정책으로 갱신하며, 조회 서버가 없거나 오류가 나면 기존 이름과 GPS를 보존합니다. 사진별 **태그·DB 정보**에도 국가 코드와 조회 언어를 표시합니다.

같은 좌표의 조회 결과는 `DB/location-cache/`에 저장하여 재사용합니다. 조회가 실패하면 작업 내역에 안내하고 남은 스캔을 계속합니다. 서버 설정을 해제해도 이미 저장된 이름과 GPS는 유지됩니다. 대량 스캔을 위해 [공개 Nominatim 서버](https://operations.osmfoundation.org/policies/nominatim/)는 사용하지 않습니다. 지도 데이터: [© OpenStreetMap 기여자](https://www.openstreetmap.org/copyright).


### 탭별 실행 시각과 최근 기록

탭 메뉴 아래에 현재 탭의 최근 작업과 시작·종료 시각을 한국 시간으로 표시합니다. **최근 실행 기록 5개**를 펼치면 최신순으로 최대 5회의 작업명, 상태와 시각을 볼 수 있습니다. 실행 중에는 **시작 시각**과 **경과 시간**을 함께 표시합니다. 완료하거나 중지하면 종료 시각과 해당 실행의 **소요 시간**을 표시합니다. 서버 중단으로 종료 시각을 알 수 없으면 **기록 없음**으로 표시합니다.

스캔·병합·유사 사진 검사·삭제·복원 등의 백그라운드 작업은 실제 작업 시간을 기록합니다. 탐색·검색·문서 열기 등은 서버 요청 처리 시간을 기록합니다. 업로드는 파일별로 기록합니다. 작업 상태 자동 조회는 실행 횟수에 포함하지 않습니다. 탭 상단의 작업 상태는 3초마다 조회하며, 서버 시각을 기준으로 경과 시간을 매초 갱신합니다.

전체 건수를 알 수 있는 작업은 처리 건수와 진행률을 막대로 표시합니다. 파일 목록을 만드는 중에는 발견한 수를 표시하고, 전체 건수가 확정되면 비율을 계산합니다. **유사 사진 찾기**에서는 검사 버튼 아래에서도 시간을 볼 수 있습니다. **전체 소스** 진행률은 이전 검사분을 포함하며 **이번 검사** 진행률은 현재 회차만 계산합니다. 예를 들어 12만 장 중 이전에 5만 장을 검사하고 이번 회차에 5만 장을 더 처리했다면 이번 회차는 100%, 전체는 83.3%입니다.

요약 기록은 `DB/tab-runs.json`에 저장하며 재시작 후에도 유지됩니다. 탭별 5회 제한은 화면용 요약에 적용합니다. 작업 보고서, 삭제 이력, 복원 파일은 각 기능의 보관 정책을 따릅니다.

### 중복 파일 선택 삭제와 복원

| 탭 | 삭제 대상 | 복원 위치 |
| --- | --- | --- |
| **중복 파일** | 라이브러리 항목과 해당 항목만 사용하는 관리 복사본 | **방금 삭제한 항목 복원** 또는 **휴지통 → 복원** |
| **유사 사진 찾기** | 선택한 소스의 실제 원본 파일 | **원본 삭제 이력만 보기 → 복원 선택 → 선택 복원** |

**중복 파일**에서 SHA-256이 같은 그룹의 항목을 직접 체크하거나 **그룹별 첫 항목 남기고 일괄 선택**을 누릅니다. 일괄 선택은 화면에 접힌 그룹까지 포함합니다. **선택 삭제**를 누르고 확인하면 한 번에 최대 3,000개를 휴지통으로 옮깁니다. 각 그룹에 한 개 이상을 남겨야 합니다. 원본 소스 파일과 다른 활성 항목이 공유하는 관리 파일은 유지됩니다. 촬영 시각과 GPS가 비슷한 후보는 일괄 삭제할 수 없습니다.

### 휴지통·복구·영구 삭제

일반 삭제는 **관리 복사본만** 관리 디렉토리의 `.trash`로 이동하고 라이브러리에서 숨깁니다. 복사 전 항목은 목록에서만 숨깁니다. 로컬·원격 소스 원본은 삭제하지 않으며, 재스캔해도 같은 소스 경로의 삭제 기록을 보존합니다. 다른 활성 항목이 공유 중인 관리 파일은 유지합니다.

삭제 직후 `실행 취소` 또는 휴지통의 `복원`을 사용할 수 있습니다. 복원 경로에 파일이 있으면 덮어쓰지 않고 충돌을 안내합니다. 영구 삭제는 **대상 확인 → 일회용 확인 문구 입력 → 최종 확인**을 거칩니다. 자동 영구 삭제는 하지 않습니다. 영구 삭제 후에도 소스 원본과 JSON 삭제 기록은 남습니다. 원격 미리보기 캐시와 이전 세대 메타데이터도 자동 삭제 대상이 아닙니다.

다른 휴지통 항목이 동일한 관리 파일을 공유하면 그 항목의 복원 가능성을 유지하기 위해 실제 바이트는 보존합니다. 마지막 참조 항목까지 영구 삭제할 때 해당 휴지통 파일을 제거합니다.

파일 이동 전 휴지통 기록을 저장합니다. 실패 또는 중단된 `moving`, `recovery_required`, `restoring` 항목은 휴지통에서 복원을 시도할 수 있습니다. `db/.write.lock`은 운영체제 파일 잠금을 사용하므로 프로세스 종료 시 잠금이 해제됩니다. 파일 자체는 남아도 정상이며 실행 중 삭제하지 마세요. 병합 중단 후 재실행하면 이미 검증된 해시 경로의 파일을 재사용합니다. 디스크 장애 중에는 DB와 관리 디렉토리를 함께 백업한 뒤 복구하세요.

이벤트·카테고리 편집은 JSON을 갱신합니다. 이미 복사한 파일의 물리적 이동은 자동 실행하지 않습니다. 분류를 바꾼 뒤 병합을 재실행해도 내용이 동일하면 기존 관리 경로를 유지합니다. 관리 복사본이 등록된 뒤 관리 루트를 바꾸는 기능은 제공하지 않습니다.

### 접근 및 실행 방식

기본 서버는 localhost에 바인딩됩니다. `DB/auth.json` 또는 `PHOTO_BROWSER_PASSWORD`로 암호를 설정하면 상단 GUI의 세션 로그인으로 페이지·API·미디어를 보호합니다. 직접 인증 헤더를 보내는 Basic API 클라이언트도 지원합니다(사용자 이름은 임의 입력). 로그인 화면·정적 자산·로그인 상태/로그인·초기 설정 경로만 공개합니다. 외부 연결에는 HTTPS 또는 Apache 인증을 사용하고 접근 가능한 경로를 `--root`로 제한하세요. 변경 API는 `X-Photo-Browser: 1` 헤더와 동일 Origin 검사를 요구합니다.

작업은 단일 백그라운드 워커에서 순서대로 실행되며 상태를 폴링합니다. **서버 프로세스는 1개**로 운영하세요. 작업 상태는 `db/jobs`에 저장하며 페이지를 새로고침해도 실행 중인 작업의 상태 표시와 중지 버튼을 복원합니다. 서버 재시작 시 실행 중이던 작업은 `interrupted`로 표시하고 사용자가 이어하기를 선택하도록 합니다. 영구 삭제 확인 토큰은 메모리에만 있으므로 재시작하면 다시 확인해야 합니다.

### 오래 걸리는 스캔: 진행률·중지·이어하기

- **목록 집계**: 이미지·동영상 경로만 먼저 탐색합니다. 집계 중에는 발견한 파일 수를 표시하며, 집계가 끝난 뒤 정확한 전체 개수와 처리 진행률(처리/전체, %)을 표시합니다. 처음 연결한 디렉토리의 정확한 전체 개수를 탐색 없이 즉시 알 수는 없습니다.
- **파일 분석**: 현재 경로, 신규·갱신·변경 없음·제외·오류 개수를 표시합니다. 해시 계산은 블록 단위로 중지 요청을 확인하며, 원격 다운로드도 블록 단위로 확인합니다.
- **중지하고 저장**: 진행 카드의 버튼을 누르면 완료한 파일의 저널과 진행 상태를 저장하고 워커를 종료합니다. 충분한 공간이 있으면 완료 부분의 월별 JSON도 발행합니다. 원본과 이벤트·태그는 지우지 않습니다.
- **중단 지점부터 이어하기**: 같은 소스의 저장된 목록과 결과를 읽어 다음 미처리 파일부터 시작합니다. 중단 당시 처리 중이던 파일은 다시 처리합니다. 목록 집계 중 멈췄다면 목록 탐색을 다시 하되 이미 기록한 경로는 중복 추가하지 않습니다. 원격 다운로드의 바이트 위치까지 재개하는 기능은 아닙니다.
- **처음부터 전체 재스캔**: 새 세션에서 목록과 메타데이터·해시를 전부 다시 조사합니다. 기존 이벤트·태그·삭제 기록은 유지합니다. 이전 중간 세션 대신 새 세션이 최신 이어하기 대상이 됩니다.
- **디스크 용량 감시**: 스캔 시작 전·각 파일 처리 전·해시/원격 다운로드 중·JSON 발행 중에 DB 디스크 여유 공간을 확인합니다. 원격 다운로드는 임시 디스크도 따로 확인합니다. 기본 안전 여유 공간은 **512 MiB**이며 설정 화면 또는 `config.json`의 `scan_min_free_mb`로 변경할 수 있습니다(최소 32 MiB). 안전 여유 공간 외에 남은 파일의 JSON 예상 용량과 결과 발행 예상 용량도 고려합니다.
- **공간 부족 일시 정지**: `paused_low_space`로 작업을 종료하고 여유/예상 필요 용량을 경고합니다. 자동으로 재개하지 않으며, 공간을 확보한 다음 이어하기를 누르세요. 월별 JSON을 발행할 공간이 부족해도 결과 저널을 남기므로 재분석 없이 발행부터 이어할 수 있습니다. 단, 디스크가 실제로 완전히 찼거나 쓰기 장애가 나면 마지막으로 정상 저장한 저널까지만 복구할 수 있습니다.

목록과 처리 결과는 100개 또는 약 1초 간격으로 flush/fsync하고 중지·일시 정지 시에도 저장합니다. 비정상 종료 후에는 정상 기록된 JSONL 행까지만 재사용하고 마지막 불완전한 행은 잘라냅니다. 처리 목록은 해당 스캔의 스냅샷이므로 스캔 도중 새로 추가한 파일은 다음 신규 스캔에서 발견합니다. 중지된 동안 소스 설정을 변경했다면 처음부터 재스캔하세요. 네트워크 응답이나 `ffprobe` 호출을 기다리는 동안의 중지는 해당 호출 종료/타임아웃 이후 반영될 수 있습니다(원격 요청 타임아웃 60초, ffprobe 30초).

스캔 제어 API 예시(변경 요청에는 `X-Photo-Browser: 1` 헤더 필요):

```text
POST /api/scan                    {"source_id":"local_photos","mode":"incremental"}
POST /api/scan                    {"source_id":"local_photos","mode":"resume"}
POST /api/scan                    {"source_id":"local_photos","mode":"restart"}
GET  /api/jobs                    최근 작업 목록
GET  /api/jobs/<job_id>           진행률·현재 파일·디스크·상태
POST /api/jobs/<job_id>/stop      저장 후 중지 요청
GET  /api/scans                   소스별 최신 체크포인트
```

이 중지·이어하기·진행률·공간 감시는 스캔 및 JSON 생성 작업에 적용됩니다. 병합 복사와 정밀 검사는 기존 방식으로 실행합니다.

#### 실행 방식 선택

| 화면 버튼 / API 모드 | 동작 | 기존 정보 |
| --- | --- | --- |
| 스캔 / JSON 생성 / `incremental` | 새 목록 집계 후 로컬 용량·수정 시각이 바뀐 파일을 분석 | 이벤트·태그·삭제 상태 유지 |
| 중단 지점부터 이어하기 / `resume` | 최신 세션의 미처리 파일부터 계속 | 기존 전체 개수와 처리 결과 사용 |
| 처음부터 전체 재스캔 / `restart` | 새 세션에서 목록·메타데이터·해시를 전부 재검사 | 기존 이벤트·태그·삭제 상태 유지 |

`incremental`도 새 세션을 만듭니다. 중단한 작업을 이어가려면 반드시 `resume`을 선택하세요. `resume`은 이전 세션의 전체 검사 여부를 그대로 사용합니다. 이미 완료한 세션은 이어할 수 없으며, 새 파일을 찾으려면 신규 스캔을 실행합니다.

#### 상태와 진행률 해석

| `status` | 의미 | 다음 동작 |
| --- | --- | --- |
| `queued` | 다른 작업 종료를 기다림 | 대기 또는 중지 요청 |
| `running` | 목록 집계·분석·JSON 발행 중 | 진행 카드 확인 |
| `stopping` | 중지 요청 접수, 처리 정리·저장 중 | 저장 완료까지 대기 |
| `stopped` | 사용자 요청으로 저장 후 중지 | 이어하기 또는 처음부터 실행 |
| `paused_low_space` | 여유 공간 부족 예상 또는 쓰기 공간 부족 | 공간 확보 후 이어하기 |
| `interrupted` | 서버 재시작으로 실행 작업이 중단됨 | 이어하기 |
| `failed` | 처리 또는 저장 중 오류 | 원인 해결 후 이어하기 또는 재스캔 |
| `completed` | 작업 종료 | 오류 목록과 발행 여부 확인 |

스캔의 `phase`는 `listing`(목록 집계), `processing`(분석), `publishing`(월별 JSON 발행), `done`(완료)으로 구분합니다. 처리 비율이 100%여도 JSON 발행이 남을 수 있으므로 `completed`와 `published: true`까지 확인하세요. 개별 파일 오류가 있어도 스캔은 `completed`로 종료될 수 있으며, 오류 파일은 신규 스캔으로 다시 검사합니다. 완료 세션의 `resume`으로 오류 파일만 재시도하는 기능은 없습니다.

`processed`에는 신규·갱신·변경 없음·삭제 상태로 제외한 항목·오류 항목이 모두 포함됩니다. 스캔 중 결과는 저널에 쌓이며, 일반 라이브러리 화면에는 월별 JSON이 발행된 시점에 반영됩니다. 공간 부족으로 `published: false`라면 처리 결과가 사라진 것이 아니라 발행이 보류된 상태일 수 있습니다.

용량 예상은 남은 파일당 약 16 KiB의 JSON 여유와 최소 작업 여유를 고려합니다. 최종 발행 전에는 전체 메타데이터 직렬화 크기도 반영합니다. 이 값은 사진을 모두 병합 복사할 때 필요한 용량의 계산값이 아닙니다. 여유 공간 기준을 낮추기보다 DB·임시 디스크의 실제 사용량을 먼저 확인하세요.

## 사진·명함·견적서 분석 Skill

명함·견적서도 지원 이미지로 업로드·스캔·병합한 뒤 목적에 맞는 페르소나를 적용할 수 있습니다. 현재 구현은 **프로필 선택 → 프롬프트/요청 생성 → 별도로 얻은 모델 응답 검증·저장**입니다. LLM 서버 자동 호출·인증·분석 워커와 설명 검색은 후속 연결 대상입니다. 프로필 선택으로 외부에 이미지를 자동 전송하지 않으며 PDF·동영상·여러 페이지 문서 통합은 지원하지 않습니다.

### 페르소나와 어댑터

| Skill ID | 역할 | 유형별 추출 정보 |
| --- | --- | --- |
| `photo_docent` | 갤러리 도슨트 | 장면, 보이는 인물 묘사, 위치 묘사 |
| `business_card` | 명함 기록 담당자 | 이름, 회사, 부서, 직책, 전화, 이메일, 웹사이트, 주소 |
| `quotation` | 구매 검토 담당자 | 공급자·수신자, 견적번호, 발행일·유효기한, 품목·수량·단가, 세금·합계, 결제 조건 |
| `document` | 일반 문서 기록 담당자 | 문서 종류, 문서에 적힌 날짜, 핵심 사항 |

**Skill 프로필**은 역할·목표·추가 지침·버전을, **문서 유형 어댑터**는 추출 규칙과 JSON Schema를 담당합니다. 서로 다른 구매팀 페르소나를 같은 `quotation` 어댑터에 연결하는 방식으로 확장합니다. 모델 서버별 전송은 별도 레이어로 연결해야 합니다.

공통 응답 필드는 `title`, `description`, `suggested_tags`, `ocr_text`, `warnings`, `extracted`이며 마지막 필드만 유형별 구조가 다릅니다. 알 수 없는 추출값은 규격에 따라 `null` 또는 빈 배열로 남깁니다. 금액·수량은 `₩1,234,500`, `1` 같은 문자열로 보존하고 자동 합산이나 세금 추정을 하지 않습니다. 문서 발행일과 사진 촬영일도 구분합니다. 스키마 검증이 내용의 정확성까지 보장하지 않으므로 결과는 `unreviewed`로 저장합니다.

### 웹 사용 순서

1. 라이브러리에서 이미지 한 개를 선택하고 **분석 Skill · 사진/명함/견적서**를 누릅니다.
2. 프로필, 모델 이름, 추가 요청을 입력하고 **프롬프트 준비**를 누릅니다.
3. 이미지 해시를 확인한 뒤 역할별 `system`, 입력 문맥 `prompt`, 출력 `format`을 표시합니다. 이 미리보기의 `images`는 비어 있습니다. 모델을 별도로 사용할 때는 해당 이미지도 함께 첨부하세요.
4. 모델이 반환한 **결과 객체 JSON만** 붙여넣고 **응답 검증·저장**을 누릅니다. 서버가 `response` 안에 JSON 문자열을 반환했다면 그 문자열 안의 객체를 사용합니다.
5. 기존 분석 결과에서 프로필·시각·검토 상태·오래된 결과(`stale`)를 확인합니다.

동일 해시의 관리 복사본을 우선 사용하므로 원본이 오프라인이어도 준비할 수 있습니다. JPEG·PNG·WebP·GIF를 지원하고 이미지당 20 MiB, 응답당 256 KiB로 제한합니다. 실제 모델의 이미지 형식 지원 여부는 별도로 확인하세요.

### CLI와 사용자 페르소나 등록

```bash
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data skills

# 예제 JSON을 복사해 역할·목표·지침을 편집한 뒤 등록
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data \
  skill-save --file apps/photo/photo_browser/analysis_skill.example.json

# 프롬프트 미리보기 (기본 이미지 미포함)
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data \
  analysis-prepare --media-id MEDIA_ID --skill business_card \
  --instruction '회사와 연락처를 중심으로 정리해 주세요.'

# 원본 이미지 Base64를 포함한 Ollama 호환 요청 내보내기 (호출 없음)
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data \
  analysis-prepare --media-id MEDIA_ID --skill equipment_purchasing \
  --model gemma4:31b --include-image > prepared-request.json

# 별도로 모델을 호출해 받은 결과 객체를 검증·저장
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data \
  analysis-save --request-id REQUEST_ID --file model-result.json
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data \
  analysis-results --media-id MEDIA_ID
```

출력 묶음의 `request_id`를 응답 저장에 사용합니다. **모델 요청 본문은 묶음 내부의 `request` 객체**이며 `model`, `stream`, `system`, `prompt`, `format`, `images`를 포함합니다. 인증 게이트웨이가 Ollama와 같은 계약을 지원한다고 가정하지 마세요. 연동 요구사항은 [지능형 갤러리 설계](intelligent_photo_gallery_design.md)의 7장을 참고하세요.

[analysis_skill.example.json](analysis_skill.example.json)을 복사해 새로운 `skill_id`, `label`, `persona`, `objectives`, `instructions`를 지정하고 `adapter`는 위 4종 중에서 선택합니다. 기존 기본 Skill은 덮어쓸 수 없으며 사용자 Skill 변경 시 `version`을 높여야 합니다. 정의는 JSON 데이터로만 처리하고 사용자 Python·셸·도구 코드를 실행하지 않습니다. 사용자 프로필 등록은 현재 CLI에서 제공합니다.

### 저장 구조와 API

```text
db/ai/
  skills/<skill_id>.json                 사용자 페르소나
  requests/<request_id>.json             Skill·규격·모델·문맥 스냅샷
  runs/<media_id>/<run_id>.json          분석 결과와 입력 fingerprint
```

명시적 입력 문맥에는 현재 DB의 이벤트·태그·사람 ID와 스캔 당시 촬영 시각·날짜 근거를 넣습니다. 내부 경로·인증값·정확한 GPS는 넣지 않으며 사람 ID를 이름이나 얼굴과 자동 대응하지 않습니다. 이미지 속 글자·사용자 추가 요청은 시스템 지침과 분리해 데이터로 전달합니다. `--include-image` 출력에는 원본 이미지와 EXIF 개인정보가 포함될 수 있으므로 보관·전달 범위를 확인하세요. DB 요청 기록에는 Base64를 저장하지 않습니다.

분석은 사진 파일·촬영 시각·사용자 태그를 덮어쓰지 않으며 추천 태그도 자동 적용하지 않습니다. 사진 해시·태그·Skill·어댑터 계약이 바뀐 요청의 응답은 저장을 거부하고 이전 결과는 `stale: true`로 표시합니다. 한 사진에 여러 Skill의 결과를 보관할 수 있고 `db/ai`는 기존 전체 DB 백업·복원에 포함됩니다. 결과의 일반 검색·벡터 검색 연동은 아직 포함하지 않습니다.

| API | 동작 |
| --- | --- |
| `GET /api/analysis/skills` | 프로필과 출력 Schema 조회 |
| `POST /api/analysis/prepare` | `media_id`, `skill_id`, `instruction`, `model`로 준비. 웹 응답은 이미지 미포함 |
| `POST /api/analysis/results` | `request_id`, `result`로 응답 검증·저장 |
| `GET /api/analysis/<media_id>/results` | 결과 이력과 stale 상태 조회 |

기존 인증·변경 요청 헤더·Origin 검사와 DB 쓰기 잠금을 적용합니다.

## 병합 결과 백업과 다른 장치로 이전

백업 범위, 원본과 managed의 차이, DB 예제, ZIP 이전·복원 절차와 공간 사용에 대한 자세한 설명은 [백업·복원 상세 가이드](backup_restore.md)를 참고하세요.

CLI로 **JSON DB 전체와 관리 디렉토리 전체(휴지통 포함)**를 하나의 **ZIP 압축 파일 또는 백업 폴더**에 저장하고 다른 장치의 새 경로로 복원할 수 있습니다. 사진뿐 아니라 이벤트·태그·촬영 정보·병합 보고서·스캔 체크포인트도 함께 보존합니다. 일반 파일과 기존 캐시·다운로드 ZIP도 포함하며 `.write.lock` 파일은 제외합니다. 심볼릭 링크나 일반 파일이 아닌 항목은 오류로 처리합니다. 외장 디스크나 마운트된 NAS에 직접 저장하거나, 완성된 ZIP 파일/백업 폴더를 다른 장치로 복사할 수 있습니다. `.zip`으로 끝나는 대상은 자동으로 ZIP 압축을 사용하며, 그 외에는 기존 폴더 백업 형식을 유지합니다. `--format zip` 또는 `--format directory`로 명시할 수도 있습니다.

### ZIP 파일 하나로 다른 시스템에 이전하기

서버의 쓰기 작업을 중지하고, 아래 경로를 실제 설정으로 바꿔 저장소 루트에서 실행합니다. ZIP 경로는 DB·managed 및 원본 스캔 디렉토리 밖에 두고, 기존 파일이 없는 새 이름을 지정하세요.

```bash
# DB의 설정에서 managed 경로를 자동으로 읽어 ZIP에 함께 저장
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data \
  backup --format zip --destination /backup/photo-library-20261022.zip

# 압축을 별도로 풀지 않고 파일 목록·크기·SHA-256 검증
python3 apps/photo/photo_browser/cli.py backup-check --backup /backup/photo-library-20261022.zip

# ZIP 파일 하나를 새 장치에 복사
scp -p /backup/photo-library-20261022.zip user@new-host:/backup/

# 새 장치에서 다시 검증한 뒤 새 디렉토리에 복원
python3 apps/photo/photo_browser/cli.py backup-check --backup /backup/photo-library-20261022.zip
python3 apps/photo/photo_browser/cli.py restore \
  --backup /backup/photo-library-20261022.zip --destination /data/restored-photos

# 복원 결과의 새 DB·managed 경로로 실행
python3 apps/photo/photo_browser/app.py --root /data/restored-photos \
  --directory /data/restored-photos/managed --db /data/restored-photos/db
```

PowerShell에서는 설치한 가상환경의 Python을 사용합니다. 예시 경로를 실제 경로로 바꾸세요.

```powershell
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/cli.py --db E:/photo_db --root E:/ backup --destination F:/backups/photo-library-20261022.zip
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/cli.py backup-check --backup F:/backups/photo-library-20261022.zip
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/cli.py restore --backup F:/backups/photo-library-20261022.zip --destination E:/restored-photos
```

ZIP에는 `manifest.json`, `db/`, `managed/`가 들어갑니다. manifest에는 **원래 DB 경로·managed 경로·허용 루트·원본 소스 위치**, 백업 시간, 파일별 상대 경로·크기·수정 시각·SHA-256을 기록합니다. 원격 인증 비밀번호/환경변수는 새로 수집하지 않습니다. DB 안의 기존 설정·기록은 그대로 포함됩니다. 복원 시 DB와 managed 참조를 새 경로로 연결하며, 원본 소스 위치는 원래 값을 유지합니다.

ZIP은 ZIP64와 무손실 DEFLATE 압축을 사용하며, 사진을 재인코딩하지 않습니다. 이미 압축된 사진·동영상은 용량 감소가 작을 수 있습니다. 결과의 `total_bytes`는 원본 파일 합계, `archive_bytes`는 실제 ZIP 크기입니다. 큰 원본을 메모리에 모두 올리거나 별도 전체 사본을 만들지 않고 블록 단위로 압축·검증·복원합니다. 생성 완료 후 ZIP을 다시 열어 SHA-256을 검증한 다음 성공을 반환합니다. 복원 시 원본 수정 시각을 manifest에서 읽어 적용합니다. 일반 압축 해제만으로는 DB 내부 경로를 갱신할 수 없으므로 앱의 `restore` 명령을 사용하세요.

앱에서 생성한 ZIP만 지원합니다. 암호화 ZIP, 링크·특수 파일, 중복 경로, manifest에 없는 파일, 경로 이탈 항목은 거부합니다. manifest 크기 한도는 64 MiB입니다. ZIP 생성 전에는 압축 전 파일 총량에 여유분을 더한 공간을 보수적으로 요구하고, 압축 중에도 디스크 공간을 확인합니다. 복원에는 압축 해제 후 크기에 해당하는 공간이 필요합니다. 오류·일반 중단 시 이번에 생성한 ZIP 또는 복원 폴더를 제거하며 기존 백업을 덮어쓰지 않습니다. 강제 종료로 남은 미완성 ZIP은 이어쓰지 않고 새 이름으로 다시 생성하세요. **원본 소스 파일은 ZIP에도 포함하지 않으므로 관리 복사본 누락 수가 0인지 확인하세요.**

아래는 압축하지 않는 폴더 형식의 백업·이전 절차입니다.

### 1. 백업 전 준비

아래 명령은 저장소 루트에서 실행합니다. 설치한 Python 가상환경을 사용하고 예시 경로는 실제 서버 설정으로 바꾸세요. 기존 장치의 DB는 `/data/photo_db`, 허용 루트는 `/data`, 백업 저장소는 `/backup`인 예입니다.

1. 필요한 사진의 스캔과 병합을 완료합니다. 실행 중인 작업은 **중지하고 저장** 후 종료 상태를 확인합니다.
2. 일관된 백업을 위해 웹서버와 외부 파일 변경 작업을 중지합니다. 서버를 켠 상태도 지원하지만 다른 쓰기 작업과 충돌하면 백업이 거부됩니다.
3. `/backup` 상위 경로를 준비하고 쓰기 권한·여유 공간을 확인합니다. DB와 관리 파일의 복사량 외에도 여유 공간이 필요합니다.
4. 백업 대상 `/backup/photo-library-20261022`는 미리 만들지 않습니다. 실행마다 날짜나 번호가 다른 새 경로를 사용하세요.

### 2. 기존 장치에서 백업 생성

```bash
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data \
  backup --destination /backup/photo-library-20261022
```

반환 JSON에서 `status: "completed"`와 `active_items_without_managed_copy: 0`을 확인합니다. 후자가 0보다 크면 관리 복사본이 없는 사진이 있으므로 필요한 병합을 마친 뒤 다른 새 폴더로 백업하세요. 오류가 발생했다면 다음 단계로 진행하지 않습니다.

### 3. 백업 검증 후 다른 장치로 전송

```bash
python3 apps/photo/photo_browser/cli.py backup-check --backup /backup/photo-library-20261022
```

`status: "verified"`와 파일 수·총 바이트를 확인합니다. `backup-check`는 기존 DB나 실행 중인 서버 없이 백업 폴더만으로 검사합니다.

외장 디스크를 사용하면 `photo-library-20261022` 폴더 전체를 새 장치에 연결하거나 복사하세요. SSH가 가능한 Linux/macOS 장치 간에는 다음처럼 전송할 수 있습니다. `user@new-host`는 실제 계정·호스트로 바꾸고 새 장치의 `/backup`은 미리 준비하세요. 같은 이름의 대상 백업 폴더가 없는 상태에서 실행합니다.

```bash
scp -rp /backup/photo-library-20261022 user@new-host:/backup/
```

`manifest.json`, `db/`, `managed/`를 모두 옮겨야 합니다. `managed/.trash` 등 숨김 파일·폴더도 포함하세요. **전송 후 새 장치에서 같은 `backup-check` 명령을 다시 실행**해 전송 누락·손상이 없는지 확인합니다. 외장 디스크에 직접 백업했다면 별도 네트워크 전송 없이 그 경로를 다음 단계의 `--backup`으로 지정하면 됩니다.

### 4. 새 장치에서 새 경로로 복원

새 장치에 저장소 코드와 [설치 및 실행](#설치-및-실행)의 Python 의존성을 준비한 뒤 실행합니다. `/data` 상위 디렉토리의 쓰기 권한과 복원 용량을 확보하고, `/data/restored-photos` 자체는 미리 생성하지 마세요. 복원 명령에는 이전 장치의 `--db`·`--root`가 필요하지 않습니다.

```bash
python3 apps/photo/photo_browser/cli.py restore \
  --backup /backup/photo-library-20261022 --destination /data/restored-photos
```

성공하면 `status: "completed"`와 새 `db`, `managed_root`, `root`를 반환하고 `/data/restored-photos/restore.json`을 생성합니다. 복원 도중 파일별 무결성을 확인하며 DB의 관리 파일 참조도 새 경로로 갱신합니다. 실패한 경우 출력 오류를 해결하고 다른 새 경로에서 재시도하세요.

### 5. 복원된 설정 확인과 서버 실행

```bash
# 반환된 새 경로로 설정 확인
python3 apps/photo/photo_browser/cli.py --db /data/restored-photos/db \
  --root /data/restored-photos config

# 복원 완료 후 서버 시작
python3 apps/photo/photo_browser/app.py --root /data/restored-photos \
  --directory /data/restored-photos/managed --db /data/restored-photos/db
```

브라우저에서 <http://127.0.0.1:7081/>에 접속해 사진·동영상 열기, 이벤트·태그 검색, 휴지통 목록을 확인하세요. 기존 서버가 같은 장치의 7081 포트를 사용 중이면 종료하거나 새 서버에 `--port 7082`를 지정합니다. 파일 암호는 복원된 `DB/auth.json`에 포함됩니다. 환경변수 암호만 사용했다면 실행 전에 `PHOTO_BROWSER_PASSWORD`를 별도로 설정하세요.

원본 소스를 옮기지 않아도 관리 복사본이 있는 사진은 열 수 있습니다. `compare`는 **현재 원본과의 대조**이므로 원본이 연결되지 않은 장치에서는 누락을 보고할 수 있습니다. 백업 파일 검증은 `backup-check`, 복원 완료 여부는 `restore` 결과와 실제 라이브러리 열기로 확인하세요. 원본까지 재연결한 뒤 필요하면 `compare`를 실행합니다.

### Windows PowerShell 예시

설치한 가상환경의 Python을 직접 사용합니다. 아래 `E:/photo_db`, `E:/`, `F:/backups`, `E:/restored-photos`는 실제 경로로 바꾸고, 백업·복원 대상 폴더는 존재하지 않아야 합니다. 장치 간 전송과 성공 결과 확인은 위 절차와 같습니다.

```powershell
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/cli.py --db E:/photo_db --root E:/ backup --destination F:/backups/photo-library-20261022
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/cli.py backup-check --backup F:/backups/photo-library-20261022
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/cli.py restore --backup F:/backups/photo-library-20261022 --destination E:/restored-photos
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/app.py --root E:/restored-photos --directory E:/restored-photos/managed --db E:/restored-photos/db
```

### 저장 구조와 보존 범위

백업 결과는 다음 구조입니다. `manifest.json`은 모든 복사가 성공한 뒤 기록하며 파일별 상대 경로·크기·수정 시각·SHA-256과 이전 DB·관리 루트를 포함합니다.

```text
photo-library-20261022/
  manifest.json
  db/          설정·카탈로그·체크포인트·보고서 등
  managed/     실제 관리 사진·동영상·휴지통 등

restored-photos/
  restore.json 복원 결과와 실행 경로 안내
  db/          새 경로로 갱신된 DB
  managed/     검증하여 복원한 관리 파일
```

백업은 파일을 복사하고 원본·사본의 SHA-256을 비교합니다. 등록된 사용 가능한 관리 복사본이 없거나 스캔 값과 다르면 실패하며, DB 전체 목록·수정 상태가 복사 중 바뀐 경우도 실패합니다. 아직 병합하지 않아 관리 복사본이 없는 활성 항목의 수는 `active_items_without_managed_copy`로 알립니다. **이 값이 0보다 크면 해당 항목의 메타데이터만 포함되며 원본 사진 바이트는 백업되지 않습니다.** 먼저 필요한 병합을 완료하고 백업하세요.

`backup-check`는 파일 목록·크기·SHA-256을 다시 확인합니다. `restore`도 각 파일을 검증한 뒤 새 DB와 관리 경로를 연결합니다. 카탈로그의 관리 `path`·`uri`, 휴지통의 이동 경로, 병합 체크포인트와 JSON 보고서의 DB·관리 경로를 갱신합니다. 사진 파일은 재인코딩하거나 EXIF를 쓰지 않습니다. 폴더 백업은 `copy2`로 파일 수정 시각을 보존하며 ZIP 복원은 manifest에 기록한 수정 시각을 적용합니다. 목적 파일시스템에 따라 시각 정밀도·권한 보존 범위는 달라질 수 있으며 생성 시각 보존은 보장하지 않습니다. 사용자 분류·촬영 정보는 유지합니다. 과거 HTML 보고서와 일반 텍스트 경로 히스토리는 당시 내용 그대로 보존하므로 이전 경로가 표시될 수 있습니다.

원본 소스 폴더와 원격 인증 환경변수, 앱 실행 코드·Python 환경은 백업 대상이 아닙니다. 새 장치에도 앱과 의존성을 설치하고 인증 값을 별도로 설정하세요. 원본 소스 경로·URI는 유지하며 관리 복사본만으로도 사진을 열 수 있습니다. 원본을 다시 스캔·병합하려면 원본 경로를 새 장치에 연결하고 필요하면 설정의 소스 경로와 서버 허용 루트를 조정하세요. 소스 설정을 바꾸면 이전 스캔 세션 이어하기 대신 새 스캔이 필요할 수 있습니다.

### 오류 처리와 재실행

| 증상 | 확인·처리 방법 |
| --- | --- |
| 대상 디렉토리가 이미 존재함 | 기존 데이터를 보존하고 다른 새 대상 경로를 지정합니다. 빈 폴더도 대상으로 사용할 수 없습니다. |
| 다른 작업이 실행 중임 | 웹의 스캔·병합·검증 등 작업이 끝난 후 재실행합니다. `.write.lock` 파일을 삭제해 해결하지 마세요. |
| 파일 목록·무결성 검사 실패 | 완성된 백업 폴더 전체를 옮겼는지 확인합니다. 원본 백업에서도 실패하면 기존 라이브러리에서 새 백업을 생성합니다. |
| 디스크 공간 부족 | 대상 디스크에 DB와 관리 파일을 함께 저장할 공간을 확보한 뒤 새 경로로 재실행합니다. |
| 심볼릭 링크 발견 | 링크로 연결한 외부 파일은 자동 수집하지 않습니다. 백업할 실제 DB·관리 파일 구성을 확인한 뒤 다시 실행합니다. |
| 강제 종료 후 미완성 폴더가 남음 | 이어하기는 지원하지 않으므로 다른 새 경로로 다시 실행합니다. 기존 완료 백업은 유지합니다. |

폴더 백업·복원 대상은 **존재하지 않는 새 디렉토리**, ZIP 백업 대상은 **존재하지 않는 새 파일**이어야 하며 기존 라이브러리를 덮어쓰지 않습니다. DB·관리 루트와 백업은 서로 포함되지 않는 별도 경로를 사용하고, 백업 폴더를 원본 스캔 경로 아래에 두지 마세요. 실패·일반 중단 시 이번에 생성한 출력 폴더만 정리합니다. 완료된 백업에는 `manifest.json`, 완료된 복원에는 `restore.json`이 있습니다. 정상은 종료 코드 0, 검증·복사 오류는 1, `Ctrl+C` 중단은 130입니다.

백업 시 기존 DB 작업 잠금을 획득하므로 웹서버의 다른 쓰기 작업과 충돌하면 거부합니다. 가장 안정적인 이전 절차는 기존 서버·외부 파일 변경을 중지한 후 백업하고 검증하는 것입니다. 새 경로 복원이므로 기존 서버는 계속 실행할 수 있지만 복원이 완료되기 전에는 복원 대상 서버를 시작하지 마세요. 백업 자체도 검사 중 수정하지 마세요. 성공한 백업과 기존 데이터는 복원 성공을 확인할 때까지 보관하세요.

## 설정 항목

### DB와 관리 디렉토리 위치 찾기

앱 시작 및 설정 저장 시 DB의 `config.json`과 DB·관리 폴더 양쪽의
`.photo-browser-location.json`을 하나의 저장 작업으로 갱신합니다. 관리 폴더가 없으면 생성합니다.
두 안내 파일은 동일한 `pair_id`와 `saved_at`을 가지며, `config.json`에도
`pair_id`와 `pair_saved_at`을 저장합니다. 기존 ID는 재시작·관리 경로 변경 시 유지하고,
ID 없는 기존 설정에는 자동으로 ID를 부여합니다. 변경이 없으면 파일을 다시 쓰지 않습니다.

서로 다른 ID의 DB와 관리 폴더는 연결을 거부합니다. ID 없는 기존 관리 폴더에 다른 DB의
경로가 기록되어 있어도 연결을 거부합니다. 같은 관리 폴더를 저장하는 프로세스끼리는 잠금으로 직렬화합니다.
DB가 다른 여러 라이브러리에는 각각 별도의 관리 폴더를 지정하세요.

각 안내 파일에는 `db`, `managed_root` 절대 경로와 파일 위치 기준의
`db_relative`, `managed_root_relative` 상대 경로가 들어 있습니다.
Windows에서 서로 다른 드라이브에 있으면 상대 경로는 `null`입니다.
예를 들어 `cat /data/photo_library/.photo-browser-location.json`으로 짝의 경로와 ID를 확인합니다.

여러 파일·디스크에 걸친 물리적 동시 쓰기는 불가능하므로 DB의
`.photo-browser-pair-pending.json`에 저장할 내용을 먼저 기록합니다. 일반 저장 오류는 이전
설정으로 되돌리고, 프로세스 중단으로 남은 작업은 다음 앱/CLI 시작 시 완료합니다.
완료 후 중단 복구 기록은 삭제합니다. ID와 경로 기록은 자동 사진 복구를 수행하지 않습니다.
백업 복원 시 원본과 분리된 새 짝 ID를 생성하고 두 경로를 함께 다시 기록합니다.

### 여러 소스와 DB·managed 연결 이력

여러 등록 소스(`sources[]`)는 하나의 DB·managed 쌍(`pair_id`)으로 연결됩니다.
연결 이력은 DB와 관리 폴더 각각의 `.photo-browser-pair-history/`에 이벤트별 JSON으로 저장합니다.
각 이벤트에는 고유 `event_id`, UTC `recorded_at`, 변경 사유(`reason`),
변경 전·후(`before`/`after`)의 `pair_id`, DB·managed 경로, 전체 소스 목록을 기록합니다.
소스 정보에는 ID·프로토콜·경로·분류·소유자·재귀 옵션만 포함하며 인증정보는 제외합니다.

최초 시작·기존 설정의 최초 이력 생성, 설정 변경, 소스 ID 변경·등록 해제,
백업 복원을 기록합니다. 변경 없는 재시작은 중복 기록하지 않습니다.
이력 파일도 설정 및 양쪽 위치 파일과 같은 저장 작업에 포함하므로, 이력 저장이 실패하면
설정 변경도 되돌립니다. 중단 복구 시 같은 이벤트 ID를 사용합니다.

조회 방법:

```sh
python cli.py --db /data/photo_db --root /data pair-history
```

웹 API는 `GET /api/pair-history`이며 기존 인증 정책을 따릅니다.
최근 100개를 최신순으로 반환하고 `total`에 전체 기록 수를 제공합니다.
손상된 이력은 덮어쓰지 않고 `errors`에 표시합니다. 원본 JSON은 삭제 없이 보관합니다.
DB 설정이 손상되어 서버를 시작할 수 없어도 양쪽의 이력 파일을 직접 읽어
과거 소스와 경로 연결을 확인할 수 있습니다. 이력은 자동 복구 명령을 실행하지 않습니다.
백업 복원 시 과거 이력은 당시 경로와 ID를 보존하고 새 쌍 생성 이벤트를 추가합니다.
기능 추가 이전의 변경 내역은 소급해서 복원할 수 없습니다.

`config.example.json`을 참고해 프론트엔드에서 저장하거나, 서버를 중지한 상태에서 `db/config.json`을 편집합니다. 설정 변경만으로 스캔이 자동 시작되지는 않습니다.

| 설정 | 기본값 / 규칙 |
| --- | --- |
| `schema_version` | 현재 `1` |
| `managed_root` | 로컬 관리 복사본 저장 경로 |
| `scan_min_free_mb` | 기본 `512`; `32`~`1048576` 범위의 정수, 단위 MiB |
| `sources` | 여러 저장소 설정 목록 |
| `sources[].source_id` | 중복되지 않는 소스 ID |
| `sources[].protocol` | `file`, `webdav`, `http`; 생략 시 `file` |
| `sources[].root` | 로컬 경로 또는 쿼리·인증정보 없는 HTTP(S) URL |
| `sources[].category` | 기본 `family` |
| `sources[].owner_id` | 기본 `default` |
| `sources[].recursive` | 기본 `true`; HTTP는 manifest에 나열된 미디어를 처리 |
| `sources[].credential_ref` | 원격 Basic 인증 환경변수 접두사, 선택 사항 |

소스·카테고리·소유자 ID는 문자·숫자·밑줄·하이픈으로 1~80자이며 경로 구분자는 사용할 수 없습니다. Windows 예약 장치 이름도 허용하지 않습니다. 이벤트·태그·사람 목록은 각 필드 최대 100개, 각 값 최대 200자입니다.

| 실행 인수 | 환경변수 | 기본값 |
| --- | --- | --- |
| `--root` | `PHOTO_BROWSER_ROOT` | `/` |
| `--directory` | `PHOTO_BROWSER_START` | 사용자 홈; 허용 루트 밖이면 허용 루트로 조정 |
| `--db` | `PHOTO_BROWSER_DB` | 앱 디렉토리의 `db` |
| `--host` | 없음 | `127.0.0.1` |
| `--port` | 없음 | `7081` |
| 없음 | `PHOTO_BROWSER_PASSWORD` | 미설정 시 앱 자체 인증 없음 |

명령행으로 지정한 경로가 해당 환경변수보다 우선합니다. `--directory`는 기존 폴더 탐색의 시작 경로이며 **스캔 소스 등록을 대신하지 않습니다**. Windows에서 `/` 기본 루트는 실행 드라이브의 루트로 해석되므로 운영 시 `--root`를 명시하는 편이 좋습니다.

## API 사용 예시

아래는 서버 로컬에서 실행하는 Bash 예시입니다. 비밀번호를 설정한 서버에서는 각 요청에 `--user "user:$PHOTO_BROWSER_PASSWORD"`를 추가합니다. Apache 경유 시 기본 URL에 `/photo-browser`를 포함하세요. PowerShell에서는 `curl` 별칭 대신 `curl.exe`를 사용하거나 `Invoke-RestMethod`로 JSON을 전송합니다.

```bash
# 스캔 시작: 응답의 job_id를 보관합니다.
curl --fail-with-body -X POST http://127.0.0.1:7081/api/scan \
  -H 'Content-Type: application/json' -H 'X-Photo-Browser: 1' \
  --data '{"source_id":"local_photos","mode":"incremental"}'

# JOB_ID를 위 응답의 실제 값으로 바꿉니다.
curl --fail-with-body http://127.0.0.1:7081/api/jobs/JOB_ID

# 저장 후 중지 요청. 응답 직후가 아니라 stopped 상태가 된 뒤 중지가 완료됩니다.
curl --fail-with-body -X POST http://127.0.0.1:7081/api/jobs/JOB_ID/stop \
  -H 'X-Photo-Browser: 1'

# 중단한 세션 이어하기
curl --fail-with-body -X POST http://127.0.0.1:7081/api/scan \
  -H 'Content-Type: application/json' -H 'X-Photo-Browser: 1' \
  --data '{"source_id":"local_photos","mode":"resume"}'
```

스캔·병합·검사 시작은 HTTP `202`와 `job_id`를 반환합니다. `202`는 완료가 아니라 접수를 뜻하므로 작업 상태를 확인해야 합니다. 작업 실행 중 발생한 오류는 HTTP `200`인 상태 조회 응답 안의 `status`, `error`, `result.warning`, `result.errors`에 기록될 수 있습니다.

| API | 기능 |
| --- | --- |
| `GET /api/config`, `PUT /api/config` | 전체 설정 읽기·저장 |
| `GET /api/library` | 미디어 검색 및 페이지 조회 |
| `GET /api/library/<media_id>` | 상세 정보 |
| `GET /api/library/<media_id>/file` | 이미지·동영상 제공 |
| `PATCH /api/library` | `ids`와 `changes`로 분류 일괄 교체 |
| `GET /api/facets` | 현재 이벤트·태그·사람·카테고리·소유자 목록 |
| `POST /api/merge` | `{"preview":true}` 미리보기 또는 `false` 복사 실행; 선택 `ids` 지원 |
| `POST /api/verify` | `{"ids":["미디어ID"],"full":true}` 정밀 검사 |
| `GET /api/duplicates` | 확정 중복·후보 그룹 |
| `GET /api/trash`, `POST /api/trash` | 휴지통 조회·`ids` 항목 이동 |
| `POST /api/trash/<trash_id>/restore` | 복원 |
| `POST /api/trash/<trash_id>/prepare` | 영구 삭제용 토큰·확인 문구 발급 |
| `POST /api/trash/<trash_id>/purge` | `token`, `phrase` 검증 후 영구 삭제 |

`GET /api/library`는 `event`, `tag`, `location`, `person`, `category`, `owner`, `from`, `to`, `type`, `q`, `offset`, `limit`를 지원합니다. `type`은 `image` 또는 `video`, `limit`은 최대 100입니다. 날짜 범위는 양 끝 날짜를 포함합니다. 영구 삭제 확인 토큰은 5분 동안 유효하며 한 번 사용하면 소모됩니다. 프론트엔드에서는 대상 목록 확인·문구 입력·최종 확인 절차를 추가로 제공합니다.

## 기존 폴더 탐색

### 카테고리·소유자를 포함한 출력 경로

현재 경로 설정의 **출력 디렉토리 (관리 디렉토리)**에는 관리 루트와 소스별 전체 출력 경로를 함께 표시합니다. 예를 들어 관리 루트가 `/data/library`, 카테고리가 `family`, 소유자가 `tinyos`라면 `/data/library/family/tinyos`를 표시하며, 실제 파일은 그 아래 `연도/월/파일명`으로 저장합니다. 소스가 여러 개이면 각각의 ID와 출력 경로를 모두 표시합니다. 같은 분류·소유자는 같은 경로가 표시됩니다.

소스 카드에도 **관리 출력 경로**를 표시하고, 서버 시작 로그에는 `관리 출력 [소스 ID]`를 출력합니다. 설정을 저장하거나 Update로 소스를 추가하면 화면의 경로도 갱신됩니다. 표시 경로는 현재 소스 설정의 신규 사진 기본값 기준이며, 이미 등록된 사진에 별도 분류·소유자를 지정했다면 실제 저장 위치는 병합 미리보기로 확인하세요.

### 디렉토리 경로 히스토리

Update 또는 기존 폴더 탐색의 스캔 시작으로 사진 조회가 성공하면, 서버의 **`db/history.txt`**에 경로와 날짜·시간(KST), 하위 폴더 포함 여부를 저장합니다. 실제 위치는 `--db`로 지정한 DB 아래입니다. UTF-8 JSON Lines 형식으로 한 줄에 방문 기록 하나를 저장하며 최근 **1,000개**를 유지합니다. 초과하면 가장 오래된 기록부터 제거합니다. 같은 경로라도 다시 Update한 방문은 별도 시각으로 기록하고, 다음 묶음 불러오기·필터 변경·실패한 조회는 추가하지 않습니다.

상단 **경로 히스토리**를 펼쳐 날짜·시간과 경로를 확인하고, 항목을 선택한 뒤 **선택 경로 적용**을 누르면 저장된 하위 폴더 옵션과 함께 다시 불러옵니다. 히스토리 조회 자체는 사진 스캔을 시작하지 않습니다. 서버 재시작이나 브라우저 새로고침 후에도 유지되며, 새 페이지의 기본 입력값은 기존처럼 `--directory`입니다. 히스토리는 같은 DB를 사용하는 접속자들이 공유합니다.

```json
{"id":"방문ID","recorded_at":"2026-10-22T15:30:00.123456+09:00","path":"/data/photos","recursive":true}
```

`GET /api/directory-history`로 최신순 기록을 조회하고 `POST /api/directory-history`에 `path`, `recursive`를 전달해 기록합니다. 변경 API의 인증·요청 헤더와 허용 루트 검사를 적용합니다. 현재 허용 루트 밖의 과거 기록은 화면 목록에서 제외합니다. 히스토리 저장 실패는 사진 표시를 막지 않고 별도 오류로 안내하며, 임시 파일 교체 방식으로 이전 정상 기록을 보존합니다. 손상된 JSON 행은 조회 시 건너뛰고 다음 저장 전 원본을 `history.corrupt.<ID>.txt`로 백업합니다. 이 백업은 1,000개 제한 대상이 아니므로 필요시 별도로 관리하세요.

상단 **현재 경로 설정 → 소스로 적용할 디렉토리**에는 처음 접속할 때 `--directory`의 시작 경로가 표시됩니다. 경로를 수정하고 **소스 추가 / Update**를 누르면 그 디렉토리를 병합 입력 소스로 등록하고 `소스·스캔·병합` 화면으로 이동합니다. Enter와 경로 히스토리의 **선택 경로 적용**도 같은 동작을 수행합니다.

- 새 경로는 별도 소스 ID로 추가하며, 기존 소스 ID·경로·스캔 기록·관리 복사본을 유지합니다.
- 이미 등록된 경로는 기존 소스를 재사용하며, 분류·소유자·하위 폴더 포함 설정을 유지합니다.
- 새 소스는 CLI 다중 디렉토리 등록과 동일하게 경로 기반 ID, `family` 분류, `default` 소유자, 하위 폴더 포함으로 등록합니다. 등록 후 소스 폼에서 분류·소유자를 조정할 수 있습니다.
- 상단 소스 경로 요약과 저장소 목록을 즉시 갱신하고, 선택한 소스의 설정을 등록 폼에 불러옵니다. 폴더 탐색 결과도 갱신하며 날짜·형식 필터는 초기화하고 하위 폴더 옵션은 해당 소스 설정을 따릅니다.

예를 들어 `tinymooo_photo` 소스의 병합을 마친 뒤 `/var/www/html/webdav/media/photo`를 Update하면 두 소스가 함께 남습니다. 새 소스의 **스캔 / JSON 생성**을 실행하고 병합 미리보기·병합을 진행하면 같은 DB와 관리 폴더에서 기존 사진을 재사용하고 새 사진을 추가합니다. Update는 소스 등록과 폴더 미리보기까지 수행하며, 스캔·병합을 자동 실행하지 않습니다.

허용 루트 밖, 없는 경로, 파일 경로, DB·관리 폴더 및 그 하위 경로는 등록하지 않습니다. 진행 중인 작업이 있으면 완료하거나 중지한 뒤 Update하세요. 서버 실행 인수와 관리 폴더는 변경하지 않으며, 새 소스 등록은 DB에 저장되어 재시작 후에도 유지됩니다. 새 페이지의 입력 기본값은 서버의 `--directory`입니다. 기존 폴더 탐색 탭에서 직접 탐색하는 동작은 소스를 자동 등록하지 않습니다.

`POST /api/sources/register-directory`에 `{"path":"/data/next-photos"}`를 전달하면 동일한 등록 동작을 수행합니다. 응답은 `source`와 `added`이며 신규 추가는 HTTP 201, 기존 소스 재사용은 HTTP 200입니다. 기존 앱 인증과 변경 요청 헤더·동일 Origin 검사를 적용합니다.

- 경로 직접 입력, 상위 폴더 및 하위 폴더 이동
- 날짜별 그룹과 날짜 필터 (**서버 현지 시간의 파일 수정일 기준**, EXIF 촬영일 아님)
- 하위 폴더 포함 재귀 검색, 이미지/동영상 필터
- 이미지/GIF 원본 미리보기, MP4 재생 및 구간 요청(Range) 지원
- 클릭해서 확대, 좌우 버튼/방향키로 이동, Esc로 닫기
- 100개씩 표시, 검색 결과 최대 20,000개 (도달 시 안내)

## 기존 Apache 7080 서버 활용

Apache는 웹페이지 요청을 Python 앱으로 전달합니다. **정적 HTML 복사만으로는 시스템 폴더를 스캔할 수 없으므로 Python 서버도 함께 실행해야 합니다.** 기존 Apache의 포트나 DocumentRoot를 변경할 필요가 없습니다.

먼저 위의 독립 서버를 `127.0.0.1:7081`에서 실행합니다. 지속 운영에는 같은 가상환경에 Gunicorn을 설치해 사용할 수 있습니다 (Linux/macOS).

```bash
apps/photo/photo_browser/.venv/bin/pip install gunicorn
cd apps/photo/photo_browser
PHOTO_BROWSER_ROOT=/data PHOTO_BROWSER_START=/data/photos \
  .venv/bin/gunicorn --bind 127.0.0.1:7081 --workers 1 --threads 4 --timeout 120 'app:create_app()'
```

Apache의 **기존 7080 VirtualHost 블록 안에** 다음을 추가합니다. 같은 내용은 `apache/photo-browser.conf`에도 있습니다. 해당 파일을 VirtualHost 안에서 절대 경로로 `Include`해도 됩니다.

```apache
RedirectMatch 302 ^/photo-browser$ /photo-browser/
ProxyPreserveHost On
ProxyPass        /photo-browser/ http://127.0.0.1:7081/
ProxyPassReverse /photo-browser/ http://127.0.0.1:7081/
```

기존에 `ProxyPass / ...` 규칙이 있다면 위 규칙을 그보다 먼저 배치하세요. `proxy`, `proxy_http`, `alias` 모듈이 필요합니다. Debian/Ubuntu에서는:

```bash
sudo a2enmod proxy proxy_http alias
sudo apachectl configtest
sudo systemctl reload apache2
```

macOS/Homebrew 등에서는 Apache 설정의 해당 `LoadModule`을 활성화하고, 해당 설치 방식의 재시작 명령을 사용하세요. 설정 문법 검사는 `apachectl configtest`입니다.

접속: `http://서버주소:7080/photo-browser/`

페이지의 경로는 **Python 서버가 실행되는 시스템의 경로**입니다. 접속한 PC의 디렉토리는 서버에서 볼 수 없습니다. 파일 읽기 권한 역시 Python 실행 계정 기준입니다. Apache 설정 예시만 제공하며 시스템 설정을 자동 변경하지 않습니다.

## 동작 참고

### 소스 스캔 중 다른 분류·ID의 동일 파일 확인

스캔은 두 단계로 확인합니다. **1차 소스 구성 비교**에서는 파일 내용을 읽기 전에 상대 디렉토리 구조(폴더별 지원 미디어 파일 수 포함), 전체 파일 수, 전체 용량을 기존 소스의 활성 DB 기록과 비교합니다. 세 조건이 모두 같으면 `구성 일치 · 동일 소스 후보`, 다르면 `구성 다름 · 별도 소스 추정`으로 분류합니다. 등록만 했거나 용량·상대 경로 정보가 부족하면 `비교 정보 부족`으로 표시합니다. 파일이 없는 빈 폴더와 지원하지 않는 파일은 구성 비교에 포함하지 않습니다.

**2차 파일 내용 비교**는 1차 분류 이후 수행합니다. 구성 일치는 내용까지 같다는 의미가 아니므로 해시 검증을 생략하지 않으며, 별도 소스로 추정되어도 일부 파일이 겹칠 수 있어 다른 소스의 해시 비교를 유지합니다. 소스 ID를 자동 합치거나 파일을 자동 제외하지 않습니다. 작업 카드의 상세보기에서 현재 소스·비교 소스별 디렉토리 수, 파일 수, 전체 용량과 1차 판정을 확인할 수 있습니다. 목록 수집 시 확인한 용량은 스캔 인벤토리에 저장하여 재사용합니다. 1차 비교는 기존 소스의 디스크를 다시 순회하지 않고 DB의 마지막 스캔 기록을 기준으로 합니다.

소스 파일을 스캔하면 SHA-256과 파일 크기를 기존 활성 사진·동영상 DB와 비교합니다. 파일 이름이 달라도 내용이 같고 **소스 ID·카테고리·소유자 ID 중 하나라도 다르면** 작업 카드에 `다른 분류·ID의 동일 파일` 수를 표시합니다. 같은 사진 ID 자신과 휴지통·비활성 항목은 비교에서 제외합니다. 증분 스캔에서 변경 없는 파일은 저장된 해시를 재사용합니다.

작업 카드의 **다른 소스·카테고리·소유자 ID에 동일 파일 · 상세보기**를 펼치면 기존 사진 ID, 카테고리·소유자, 소스 ID, 관리 파일 경로를 확인할 수 있습니다. 관리 복사본이 없는 DB 등록 항목과, 경로는 등록되어 있지만 현재 파일이 없거나 존재 확인이 실패한 항목을 구분합니다. 기존 파일의 현재 내용을 다시 해시 검사하는 기능은 아니므로 비교 기준은 마지막 스캔의 DB 기록입니다.

스캔 결과 저널에 확인 내역을 저장하므로 중지·이어하기·서버 재시작 후에도 확인할 수 있습니다. 목록은 스캔 파일 100개씩 조회하며, 한 파일에 기존 일치 항목이 50개를 넘으면 전체 일치 수와 처음 50개를 표시합니다. 조회 API는 `GET /api/scans/<scan_id>/duplicates?offset=0`이며 기존 로그인 보호를 적용합니다. 원본 등록과 병합은 기존 절차대로 수행하므로 상세 결과를 확인한 뒤 필요한 병합 대상을 선택하세요.

### 태그·위치 정보의 청크 단위 저장

일반 태그(이벤트·사람 목록 포함)를 편집하거나 Nominatim 행정구역 이름·`no_gps` 태그를 보완하면 **변경된 사진이 들어 있는 JSON 청크만 새 파일로 저장**합니다. 한 청크의 여러 사진을 수정해도 해당 청크는 한 번만 쓰며, 변경 없는 청크와 중복 후보 인덱스는 그대로 재사용합니다. 실제 값이 같으면 사진의 수정 버전과 인덱스도 갱신하지 않습니다. 이미 병합한 파일을 빠르게 재사용하는 중 위치 이름만 보완하는 경우도 부분 저장을 적용합니다.

새 청크의 준비가 끝난 후 `index.json`을 한 번에 교체하므로 저장 도중 오류가 나도 기존 인덱스·청크로 읽을 수 있습니다. 태그 삭제 시 마지막 사용 여부와 비활성 사진을 구분해 검색용 태그 목록도 갱신합니다. 이전 세대 파일은 기존 복구 정책에 따라 유지하며 자동 삭제하지 않습니다. 현재 DB는 서로 다른 세대의 청크를 함께 참조할 수 있으므로 항상 현재 `index.json`에 지정된 경로를 기준으로 읽고 백업하세요.

인덱스에 청크별 사진 ID 목록을 저장하여 사진 ID 조회와 태그 편집 때 해당 청크를 바로 찾습니다. 인덱스가 변경되지 않으면 파싱 결과도 메모리에서 재사용합니다. 이전 DB는 최초 접근 때 기존 청크를 한 번 읽어 조회 정보를 만들고, 실제 태그 변경을 저장할 때 인덱스에 이 정보를 보완합니다. 이후 재시작해도 다른 사진 청크를 전부 읽지 않고 ID를 찾을 수 있습니다.

소스 스캔에서 GPS 좌표·사진 내용이 바뀌거나, 카테고리·소유자·날짜·등록 상태 또는 관리 복사본 위치가 변경되는 작업은 기존 전체 저장 경로를 사용합니다. Nominatim 대상 사진을 선별하는 과정과 통계 집계는 여전히 필요한 사진 DB를 읽지만, 결과 저장 시 변경 없는 청크는 다시 쓰지 않습니다.

GIF는 원본 애니메이션으로 표시합니다. MP4 목록은 재생 버튼으로 표시하고 클릭 시 동영상을 로드합니다. MP4 내부 코덱이 브라우저에서 지원되어야 재생됩니다. 이미지는 별도 축소 파일 없이 원본을 지연 로딩하므로 큰 이미지가 많으면 전송량이 늘어날 수 있습니다. 재귀 검색은 요청마다 다시 수행합니다.

라이브러리 스캔은 JPG/JPEG, PNG, GIF, WebP, MP4, MOV를 지원합니다. 기존 폴더 탐색은 JPG/JPEG, PNG, GIF, MP4를 지원합니다. MOV도 실제 재생 여부는 브라우저와 내부 코덱에 따라 달라집니다.

## 문제 해결과 백업

### Problem: db-prune-plan 실행 중 `database is locked`로 중단

다음처럼 약 1,045만 개를 검사한 뒤 SQLite 잠금 오류로 중단될 수 있습니다.

```text
plan: 10,455,003 · media/family/tinyos/2005/08/media_....json
plan: 10,455,103 · media/family/tinyos/2005/08/media_....json
plan: 10,455,192 · media/family/tinyos/2005/08/media_....json
오류: database is locked
```

이는 정상 완료가 아니라 종료 코드 `1`의 오류 종료입니다. 다른 프로세스의 SQLite 사용 등으로 잠금을 확보하지 못한 상태이며, 메시지만으로 정확한 원인을 확정할 수는 없습니다. `db-prune-plan`은 계획만 생성하므로 이 단계에서는 사진이나 과거 JSON을 삭제하지 않습니다.

**해결 요약:** 기존 계획 파일을 보존하고, 해당 파일을 사용 중인 다른 작업을 확인·종료한 뒤 같은 DB·계획·검사 범위로 `--resume`을 실행합니다. Linux에서는 `lsof`로 사용 프로세스를 확인할 수 있습니다. SQLite의 `-journal`, `-wal`, `-shm` 파일을 임의로 지우지 마세요.

```bash
DB=/home/tinyos/devel/BerePi/apps/photo/photo_browser/db
PLAN=/var/tmp/photo-db-prune.sqlite
lsof "$PLAN"

# 기존 계획의 상태 확인: 다른 계획 생성/적용 작업이 끝난 뒤 실행
python3 apps/photo/photo_browser/cli.py db-prune-status --plan "$PLAN"

# 기존 명령이 기본 범위(media)를 사용한 경우
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --resume --under media
```

검사 결과는 100개마다 저장하므로 저장된 항목은 건너뛰고 마지막 미저장 항목은 다시 검사합니다. 재실행할 때 임시 인덱스 구성과 파일 목록 순회는 다시 수행합니다. `--resume` 없이 기존 계획 경로를 지정하면 덮어쓰지 않고 오류가 나며, 새 계획 경로를 지정하면 처음부터 검사합니다. DB·참조 기록·대상 범위가 바뀌면 이어하기가 거부됩니다. 삭제를 이미 시작한 계획은 `db-prune-apply`로 이어가야 합니다.

**시간과 속도:** 표시 개수는 이번 실행의 처리 개수이며 전체 개수가 아닙니다. 남은 시간은 대략 `남은 파일 수 ÷ 초당 처리 개수`에 초기 준비 시간을 더해 추정합니다. 100만 개가 남았을 때 초당 20개면 약 13.9시간, 100개면 약 2.8시간입니다. 기존 계획을 재사용하고 계획 SQLite·임시 작업 공간을 로컬 SSD에 두면 도움이 될 수 있습니다. 새 계획에서는 `--under`로 필요한 기간만 검사할 수 있지만 기존 계획의 범위를 변경할 수는 없습니다. `--max-files`는 이번 작업량만 제한하며 전체 처리 속도를 높이지 않습니다.

### 일반 문제와 백업

| 증상 | 확인 및 해결 |
| --- | --- |
| 집계 중에 전체 개수·백분율이 나오지 않음 | 목록 탐색 단계입니다. 발견 개수는 표시하며 집계 완료 후 전체 개수를 확정합니다. |
| 중지를 눌렀는데 바로 끝나지 않음 | `stopping` 상태인지 확인합니다. 네트워크·동영상 분석 호출이나 JSON 저장이 끝날 때까지 기다립니다. |
| 이어하기 버튼이 비활성화됨 | 아직 저장된 세션이 없거나 실행 중·완료 상태일 수 있습니다. 작업 상태 새로고침 후 확인합니다. |
| 소스 설정이 변경되었다는 오류 | 중단 당시 설정과 현재 설정이 다릅니다. 원래 소스 설정으로 되돌리거나 처음부터 재스캔합니다. |
| 100%인데 라이브러리에 보이지 않음 | `phase`, `published`, `warning`을 확인합니다. JSON 발행이 진행 중이거나 공간 부족으로 보류되었을 수 있습니다. |
| 디스크 여유가 있어도 일시 정지함 | 설정된 안전 여유 공간 외에 남은 JSON·발행 예상 용량도 필요합니다. 원격 스캔은 임시 디스크도 확인합니다. |
| 미디어가 없거나 날짜가 예상과 다름 | 지원 확장자, 서버 파일 권한, 촬영 정보 유무와 `capture.date_basis`를 확인합니다. 기존 폴더 화면은 수정일 기준입니다. |
| 원격 HTTP 스캔이 실패함 | 루트 아래 `manifest.json`, 상대 경로, 인증 환경변수와 리디렉션 여부를 확인합니다. |
| 수정 요청이 403으로 거절됨 | 변경 API 헤더와 Origin을 확인합니다. Apache 경유 시 `ProxyPreserveHost On`을 적용합니다. |
| 복원 경로 충돌 | 원래 위치에 다른 파일이 생겼는지 확인합니다. 기존 파일을 별도로 보존하고 충돌을 해소한 뒤 복원합니다. |
| 휴지통을 비워도 공간이 적게 늘어남 | 원본·다른 항목과 공유 중인 파일·이전 JSON 세대·원격 캐시는 남아 있습니다. |

백업 전에는 스캔의 `중지하고 저장`을 누르고 상태가 종료되었는지 확인한 다음 서버를 중지합니다. **DB 전체와 관리 디렉토리 전체(`.trash` 포함)**를 함께 백업하세요. DB에는 인덱스뿐 아니라 진행 저널·휴지통 복구 경로도 있으므로 `index.json`만 복사해서는 복구할 수 없습니다. 인증 환경변수와 원격 원본은 별도로 보존합니다.

복구할 때는 우선 같은 경로에 DB와 관리 디렉토리를 복원하고, 동일한 `--root`·`--db` 설정으로 서버를 시작합니다. 저장된 작업 상태를 확인한 후 이어하기 또는 휴지통 복원을 선택합니다. 원본 경로나 호스트를 바꾼 경우에는 기존 체크포인트를 그대로 재사용하기보다 소스를 다시 등록해 재스캔합니다.

자동 정리 명령은 제공하지 않습니다. 실행 중인 DB의 세대 JSON·저널·휴지통 기록을 임의로 삭제하지 마세요. 특히 `index.json`이 참조하는 청크, 이어할 세션의 `inventory.jsonl`·`results.jsonl`, 복원 전 휴지통 파일과 기록은 보존해야 합니다.

## 검증

### Python·JavaScript 통합 실행

Python 3.11 이상과 Node.js 24를 준비하고 저장소 루트에서 실행합니다. Python은 기존
`unittest`를 사용하고 JavaScript는 Node 기본 모듈만 사용하므로 pytest나 npm 패키지를 추가 설치하지 않습니다.

```bash
python3 -m venv apps/photo/photo_browser/.venv
apps/photo/photo_browser/.venv/bin/python -m pip install -r apps/photo/photo_browser/requirements.txt

# Python 전체 테스트와 test*.js를 모두 실행
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/scripts/run_tests.py

# 특정 언어만 실행
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/scripts/run_tests.py --suite python
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/scripts/run_tests.py --suite javascript
```

Windows PowerShell에서는 다음과 같이 실행합니다.

```powershell
py -3.11 -m venv apps/photo/photo_browser/.venv
.\apps\photo\photo_browser\.venv\Scripts\python.exe -m pip install -r apps/photo/photo_browser/requirements.txt
.\apps\photo\photo_browser\.venv\Scripts\python.exe apps/photo/photo_browser/scripts/run_tests.py
```

실행기는 호출한 위치와 무관하게 Photo Browser 디렉토리에서 테스트합니다. Python 실패 후에도
JavaScript를 모두 실행하며, 전체 성공은 종료 코드 0, 실패·시간 초과·Node 누락은 1, Ctrl+C 중단은 130입니다.
기본 제한은 Python 전체 900초, 각 JavaScript 파일 60초입니다. 시간 초과 시 실행기가 띄운 테스트 프로세스와
자식 프로세스만 종료합니다. 언어별 실행 시 해당 언어에 필요한 도구만 준비하면 됩니다.

```bash
# 제한 시간과 결과 위치 지정
apps/photo/photo_browser/.venv/bin/python apps/photo/photo_browser/scripts/run_tests.py \
  --python-timeout 1200 --javascript-timeout 90 --report-dir /var/tmp/photo-browser-test-results
```

기본 결과는 `apps/photo/photo_browser/.test-results/summary.json`과 같은 폴더의 `python.log`,
`test_*_ui.log` 등입니다. JSON에는 명령·종료 코드·실행 시간·성공/실패·로그 경로를 기록하며 상세 테스트 이름과
traceback은 로그에 남습니다. 테스트 중에는 로그 파일을 직접 확인할 수 있고, 실패하면 마지막 로그 일부를 콘솔에도 표시합니다.
기본 결과 디렉토리는 Git에서 제외됩니다.

자식 테스트 프로세스에는 별도 임시 HOME·DB·기본 경로를 전달하고 사용자의 `PHOTO_BROWSER_*` 및
`TELEGRAM_*` 환경변수를 제거한 뒤 테스트용 경로를 지정합니다. 실제 운영 DB·로그인 암호·Telegram 설정을
테스트 기본값으로 넘기지 않으며, 부모 터미널의 환경은 변경하지 않습니다. 각 기능 테스트도 임시 디렉토리와
로컬 모의 서버를 사용합니다. Bash·OpenSSL 같은 선택 도구가 없으면 해당 통합 테스트는 skip될 수 있으므로 로그의 skip 사유를 확인하세요.

### push·PR 자동 실행

`.github/workflows/photo-browser-tests.yml`은 모든 push, PR 생성·수정 및 수동 `workflow_dispatch`에서
Ubuntu runner의 Python 3.11·Node.js 24로 같은 통합 실행기를 호출합니다. Photo Browser의 `requirements.txt`를
설치하고 pip 캐시를 사용합니다. 다른 앱의 테스트를 수집하지 않으며 별도 운영 서버나 사진 저장소를 연결하지 않습니다.
실패를 무시하지 않으며 성공·실패 모두 `photo-browser-test-results` artifact에 결과 JSON과 로그를 14일 보관합니다.

1. 로컬 테스트를 실행하고 변경을 커밋·push합니다.
2. GitHub의 **Actions → Photo Browser Tests**에서 실행 결과와 artifact를 확인합니다.
3. Actions가 제한돼 있다면 **Settings → Actions → General**에서 이 워크플로와 공식 액션 사용을 허용합니다.
4. 테스트 실패 시 병합도 막으려면 브랜치 보호 또는 ruleset의 필수 상태 검사에 **photo-browser-tests**를 추가합니다.

별도 PAT·운영 비밀번호·Telegram 토큰은 필요하지 않습니다. 자동 실행 설정과 필수 검사 설정은 별개이며,
저장소 설정을 변경하는 단계는 이 코드가 자동 수행하지 않습니다. 기존 `.github/workflows/pythonapp.yml`은
다른 저장소 전체 검사이므로 그대로 유지되며, 새 Photo Browser 검사와 별도로 실행됩니다.
CI는 Linux를 기준으로 검증합니다. Windows 전체 실행에는 POSIX 권한·Linux 메모리 지표·경로·타임스탬프를
가정하는 기존 테스트의 실패가 남아 있으며 실행기는 이를 성공으로 바꾸지 않습니다. JSON 결과와 로그에서 실패와 skip 사유를 확인하세요.

### Python 또는 개별 JavaScript 직접 실행

```bash
cd apps/photo/photo_browser
.venv/bin/python -m unittest discover -v
```

Windows에서는 저장소 루트에서 다음과 같이 실행합니다.

```powershell
.\apps\photo\photo_browser\.venv\Scripts\python.exe -m unittest discover -s apps/photo/photo_browser -v
```

`test_app.py`는 기존 폴더 탐색·파일 제공·경로 경계를, `test_library.py`는 월별 분할·병합 검증·모의 HTTP/WebDAV·휴지통을, `test_scan_engine.py`는 중지·이어하기·전체 재스캔·용량 부족·저널 손상·별도 프로세스 강제 종료 후 복구를 검사합니다. 테스트는 임시 디렉토리와 로컬 모의 서버를 사용하며 실제 사진 저장소나 원격 계정에 연결하지 않습니다.

`test_workflow.py`는 설정·다중 소스 스캔·DB 발행·부분 병합·오류·재시작·캐시 무효화를 검사합니다. 단계 표시 스크립트의 완료·미확정 진행·조회 실패·복구 동작은 Node.js가 설치된 개발 환경에서 `node apps/photo/photo_browser/test_workflow_ui.js`로 검사할 수 있습니다(저장소 루트 기준, 외부 패키지 불필요). Node.js는 서버 실행에는 필요하지 않습니다.

### 폴더 스캔 개수 제한

`--limit 100`을 추가하면 **기존 폴더 탐색**에서 스캔 시작을 누를 때마다
지원 사진·동영상을 최대 100개까지만 수집하고 중단합니다. 하위 폴더 포함에도
같은 한도가 적용됩니다. 기본값은 20000이며 1 이상의 정수만 허용합니다.
전체를 스캔한 뒤 100개를 표시하는 방식이 아니라 탐색 중 먼저 찾은 100개를
수집한 후 수정일순으로 표시합니다. 소스·스캔·병합의 JSON 라이브러리 스캔에는
적용되지 않습니다. 실행만으로 자동 스캔을 시작하지 않습니다.

```bash
cd ~/devel_opment/BerePi/apps/photo/photo_browser
.venv/bin/python app.py --host 0.0.0.0 \
  --root "$HOME/bk_dir/tinyosmooo_photo/BK" \
  --directory "$HOME/bk_dir/tinyosmooo_photo/BK/photo" --limit 100
```

### 추가 병합에서 기존 파일 빠르게 건너뛰기

같은 DB·관리 디렉토리로 병합을 다시 실행하면, 이전 검증 기록의 SHA-256과 현재 사진 DB의 SHA-256이 같고 관리 파일의 **크기·수정 시각(ns)**이 그대로인 항목은 해시 재계산과 복사를 건너뜁니다. `_중복` 이름으로 저장한 파일도 같은 방식으로 재사용합니다. 관리 경로·분류·소유자·날짜·원본 파일명이 달라졌거나, 관리 파일이 변경·누락되었거나 DB에 검증 기준이 없으면 기존 해시 검사·안전한 복사 절차를 적용합니다. 내용이 다른 기존 파일은 덮어쓰지 않고 별도 이름으로 보존합니다.

추가한 원본과 변경한 원본은 먼저 해당 소스를 스캔해서 DB에 반영한 뒤 병합하세요. 이전 버전으로 병합해 확인 기준이 없는 파일은 최초 한 번 해시를 검사하고 기준을 저장하므로, 그다음 실행부터 빠르게 건너뜁니다. 크기와 수정 시각을 동일하게 유지한 내용 변경은 이 빠른 검사로 발견할 수 없습니다. 전체 SHA-256 확인이 필요하면 `python3 cli.py --db /실제/DB/경로 compare`를 사용하세요.

결과·HTML 보고서·`merge-status`에 `빠른 건너뛰기` 수(`fast_skipped_count`)를 표시하며 기존 파일 재사용 수에 포함됩니다. 건너뛴 항목만 처리하는 동안에는 사진 DB 세대를 다시 저장하지 않습니다. 용량 확인과 실제 병합의 해시 결과도 파일 상태가 같은 동안 재사용합니다. 보고서용 파일 목록·크기 집계와 상태 확인은 계속 수행합니다.

### 웹에서 병합 후 중복 처리와 원본 대조

**소스·스캔·병합 → 월별 병합 복사 → 병합 후 중복 검사와 원본 대조**에서 확인합니다.
선택 범위 병합 실행, 병합 이어하기 또는 하위 폴더 새 파일 스캔·병합이 완료되면 검사를 시작합니다.
미리보기, 복사 중단, 공간 부족으로 일시 정지한 작업과 CLI 병합에서는 자동으로 시작하지 않습니다.

1. 관리 디렉토리 전체의 지원 사진·동영상을 하위 폴더까지 조사합니다. 휴지통, 링크와 `._` 메타데이터는 제외합니다. 같은 크기의 파일은 SHA-256을 새로 계산해 내용까지 같은 사본만 묶습니다. DB 미등록 파일도 검사합니다.
2. 중복이 있으면 선택을 기다립니다. **모두 삭제에서 제외하고 대조**를 누르면 모든 사본을 보존합니다. 삭제할 경로만 체크하고 **선택 사본 휴지통 이동 후 대조**를 누르면 확인 창이 뜹니다. 선택은 여러 페이지에 걸쳐 적용되며 체크하지 않은 사본은 그대로 둡니다. 중복이 없으면 곧바로 대조합니다.
3. 이동 전에 선택한 사본과 남길 사본의 파일 상태, 내용, DB 연결을 다시 확인합니다. 그룹마다 검증된 DB 등록 사본이 하나 이상 남아야 합니다. DB 미등록, 내용 불일치, 한 항목에 여러 관리 경로가 연결된 경우 등은 조회만 가능합니다. 선택한 경로와 연결된 DB 항목은 함께 휴지통으로 옮기며 **휴지통** 탭에서 복원할 수 있습니다. 소스 파일은 그대로 둡니다.
4. 처리 후 관리 폴더와 이번 병합 범위의 실제 소스를 다시 읽습니다. 소스의 재귀 설정과 지원 확장자를 따르며 전체 소스 병합은 전체 등록 소스를 대조합니다. 스캔 이후 추가된 파일도 포함합니다. 원격 소스는 다시 내려받으므로 네트워크 사용량이 늘어납니다. 복사 시 빠르게 건너뛴 파일도 최종 대조에서 다시 해시하므로 대용량 라이브러리에서는 시간이 걸립니다.

결과 버튼을 눌러 건별 경로와 사유를 확인하세요.

- **예정 경로에 보존**과 **다른 경로에 보존**은 크기와 SHA-256이 같은 관리 파일을 확인한 경우입니다. 여러 원본이 관리 파일 한 개를 공유할 수 있습니다.
- **누락**은 동일한 내용의 사본을 찾지 못한 원본입니다. **오류**에는 원본 유실, 읽기 실패, 검사 도중 파일 변경, 병합 오류 등이 표시됩니다. 오류가 있으면 전체 보존을 확정하지 않습니다.
- **병합 제외·비활성 원본**과 **미스캔 원본**은 보존·누락·오류와 겹치는 별도 목록입니다. 비활성 원본도 내용이 남아 있어야 보존으로 판정합니다. **검사 대상 외 파일**에는 로컬에서 지원하지 않는 확장자, 파일 링크, `._` 파일이 표시됩니다. 제외된 하위 디렉토리 내부는 탐색하지 않습니다.
- **중복 사본**에서 삭제 제외와 실제 휴지통 이동을 구분합니다. 삭제 제외는 이번 검사에만 적용합니다.

최신 검사 목록은 DB 디렉토리의 `merge-review.sqlite`에 저장합니다. 페이지를 다시 열어도 선택 대기 상태가 유지되며, 아직 제출하지 않은 체크 표시는 초기화됩니다. 새 검사가 시작되면 이전 목록을 교체합니다. 조회 후 설정이나 사본이 변경되어 이동이 거부되거나 검사가 중단된 경우 다시 병합해 검사하세요.

### 병합 중지와 이어하기

병합 실행 화면에는 이번 실행의 소요 시간(분·초 및 소수 분), 최근 100개 파일의 복사·검증 처리 시간, 예상 남은 시간·총소요 시간과 파일 처리 종료 예상 시각(KST)을 표시합니다. 표본이 모이기 전에는 `예상 시간 계산 중`을 표시하며, 이후 최근 최대 100개의 처리 속도로 계속 갱신합니다. 빠른 건너뛰기는 별도로 측정하여 복사·검증 속도를 과도하게 빠르게 계산하지 않습니다. 체크포인트 DB 저장 시간도 측정에 포함합니다.

예상 시간은 현재 실행의 남은 파일 처리 기준이며 파일 크기·디스크·네트워크·Nominatim 조회 속도에 따라 달라집니다. 파일 처리 후 최종 DB·보고서 정리 시간은 추가로 걸릴 수 있습니다. 이어하기는 남은 파일로 표본을 새로 수집하며 이전 중지 시간은 이번 실행 소요 시간에 포함하지 않습니다. `merge-status --watch`에서도 `eta_sample_files`, `eta_sample_seconds`, `merge_elapsed_seconds`, `estimated_remaining_seconds`, `estimated_total_seconds`, `estimated_finish_at`을 확인할 수 있습니다.

전체 병합 실행 중 작업 카드의 **중지하고 저장**을 누르면 현재 파일의 복사·검증을
마친 후 진행 상태와 관리 복사본 정보를 저장합니다. 중지된 카드의 **병합 이어하기**로
남은 파일을 처리할 수 있으며 서버 재시작 후에도 사용할 수 있습니다.
진행 상태는 DB의 `merges/`에 저장됩니다. 실행 중에는 DB 변경이 있을 때 25개마다 체크포인트를 저장하고, 빠른 건너뛰기만 처리할 때는 1,000개마다 진행 상태를 저장합니다. 중지·완료 시에는 항상 저장하며,
강제 종료 후 이어갈 때 마지막 체크포인트 이후 파일은 다시 확인하고 같은 내용이면
재사용합니다. 관리 디렉토리를 변경한 작업은 이어갈 수 없습니다.

병합 체크포인트에서는 **내용이 변경된 항목이 속한 JSON 청크만** 새 파일로 저장합니다.
변경이 없는 청크는 기존 경로를 그대로 참조하며 파일 내용과 수정 시각도 유지합니다.
모든 항목을 빠르게 건너뛰어 DB 변경이 없으면 미디어 JSON과 `index.json`도 다시 저장하지 않습니다.
병합에서 파일 해시·촬영 좌표가 변경되지 않으므로 중복 인덱스도 재사용합니다.
여유 공간 계산에는 전체 카탈로그의 반복 저장량 대신 변경 대상 청크의 예상 저장량을 반영합니다.

새 청크를 모두 저장한 뒤 `index.json`을 원자적으로 교체합니다. 저장 도중 실패하면 이전 인덱스는 유지되며,
이어하기에서 복사된 파일을 다시 검증하여 재사용합니다. 실제로 변경된 청크의 이전 버전과 실패 중 생성된
미참조 청크는 남을 수 있으므로 필요하면 아래 과거 세대 정리 CLI로 검사하세요.
이 최적화는 병합 체크포인트에 적용되며, 스캔 등 전체 카탈로그를 저장하는 다른 작업은 별도입니다.

### 기존 폴더 탐색에서 전체 개수·용량 확인과 추가 불러오기

`스캔 시작`을 누르면 선택 폴더의 지원 미디어 전체 개수와 총 파일 용량을 집계합니다. `하위 폴더 포함`을 선택하면 하위 폴더도 집계하며, 읽지 못한 항목은 합계에서 제외하고 별도로 안내합니다. 총 용량은 원본 사진·동영상의 파일 크기 합계이며 브라우저 메모리나 전송량을 뜻하지 않습니다.

파일 목록은 `--limit`(기본 20,000개) 단위로 가져옵니다. **다음 N개 불러오기**로 남은 목록을 추가 조회할 수 있고, 화면에는 전체 개수·총 용량·불러온 개수·남은 개수가 표시됩니다. 전체 개수가 불러올 수 있는 최종 개수이며, 정확히 한도만큼 있는 경우에는 추가 버튼이 표시되지 않습니다. **불러온 결과 100개 더 표시**는 이미 가져온 목록의 화면 표시만 늘립니다. 날짜·형식 필터는 현재 불러온 목록에 적용됩니다.

추가 조회마다 전체 파일 수와 용량을 다시 확인하므로 큰 폴더에서는 시간이 걸릴 수 있습니다. 조회 중 파일이 추가·삭제·이동되면 묶음 사이에 누락이나 중복이 생길 수 있으므로 `스캔 시작`으로 갱신하세요. 이 기능은 폴더 조회이며 라이브러리 스캔·JSON 등록·병합 복사를 실행하지 않습니다.

### 미디어 라이브러리의 기준 날짜 탐색

`미디어 라이브러리`의 **기준 날짜**를 선택하면 해당 날짜의 사진·동영상을 먼저 표시합니다. 선택일 당일의 파일 전체와, 선택일 이전·이후에서 시간상 가까운 파일을 각각 최대 `--limit ÷ 2`개(소수점 버림)씩 조회 범위에 포함합니다. 기본 `--limit 20000`이면 이전 최대 10,000개 + 당일 전체 + 이후 최대 10,000개입니다. 날짜를 알 수 없는 항목은 기준 날짜 탐색에서 제외합니다.

화면은 100개씩 조회하며 **이전**은 더 최근 시간으로, **다음**은 더 과거 시간으로 이동합니다. 기준 날짜의 첫 화면은 당일 파일부터 시작하고, 당일 파일이 없으면 가까운 이전 날짜부터 표시합니다. 이전 날짜 파일도 없으면 이후 날짜의 가까운 파일을 표시합니다. 개수 안내에는 당일 개수, 전후 포함 개수와 전체 후보 수, 각 방향의 최대 개수가 표시됩니다. 시작일·종료일과 태그 등 다른 검색 조건도 함께 적용되므로 범위를 좁히면 전후 파일이 제외될 수 있습니다. 기준 날짜를 비우면 일반 목록으로 돌아갑니다. 이 기능은 기존 DB를 조회하며 원본 스캔이나 병합 복사를 실행하지 않습니다.

### 기존 사진의 소스 분류 적용과 병합 미리보기

소스 등록 폼의 카테고리·소유자는 신규 사진의 기본값입니다. 기존 사진까지 변경하려면 다음 순서를 사용하세요.

1. 소스의 `설정 불러오기`로 값을 불러온 뒤 카테고리·소유자를 수정하고 `등록 / 같은 ID 수정`으로 저장합니다.
2. 해당 소스의 **기존 사진에 카테고리·소유자 적용**을 누릅니다. 해당 소스에 연결된 기존 활성 사진의 두 분류 값을 교체합니다. 개별 수정한 분류도 교체하므로 확인창에서 적용 값을 확인하세요. 태그·이벤트·사람과 원본·관리 복사본 경로는 유지합니다.
3. **전체 병합 미리보기**를 누릅니다. 저장된 설정과 현재 DB 분류를 다시 읽어 새 미리보기를 생성합니다. 이전 미리보기 JSON은 과거 기록으로 남습니다.
4. 작업 결과 JSON의 `settings`에서 허용 루트·DB·관리 경로·소스 설정·출력 구조를, `operations`에서 사진별 입력 위치·카테고리·소유자·날짜·출력 경로를 확인합니다. `operations[].original_destination`은 원래 예정 경로, `destination`은 충돌을 해결한 실제 예정 경로입니다. 이름이 바뀌면 `renamed: true`, `rename_reason: "name_collision"`을 기록하며, `renamed_count`로 구분된 항목 수를 표시합니다. `destination_conflicts`는 자동 이름 구분 후에도 남은 충돌 목록입니다.
5. 경로와 경고를 확인한 뒤 **전체 병합 실행**을 누릅니다. 실행 시점의 설정과 분류로 다시 계산합니다.

미저장 폼 값은 적용되지 않습니다. 갱신은 실제 사진 복사·이동을 하지 않으며, 이미 생성된 `family` 등의 복사본도 자동 이동·삭제하지 않습니다. 분류가 달라져도 같은 내용의 관리 파일이 있으면 해당 파일을 재사용합니다. 예정 경로와 실제 보관 경로가 다를 수 있습니다. 경로 미리보기는 실제 파일의 해시·접근 권한·디스크 용량 전체를 검증하는 기능은 아닙니다.

### 사진 목록 조회를 생략하고 소스 설정 열기

`http://서버주소:7081/?panel=sources`로 접속하면 소스 설정 화면을 먼저 열며 초기 사진 목록과 필터 목록 조회를 생략합니다. 작업 완료 후에도 라이브러리 탭이 숨겨져 있으면 사진 목록을 자동 조회하지 않습니다. 소스 설정 저장과 확인을 위한 경로이며, Python 세그멘테이션 오류의 근본 해결을 의미하지는 않습니다. 미디어 라이브러리 탭을 선택하면 사진 조회를 실행합니다.

### 병합 실행 전 공간 검사

전체 병합 실행과 이어하기는 사진을 복사하기 전에 새 출력 파일의 총 바이트와 디스크 여유 공간을 검사합니다. 같은 소스 안에서도 사진·동영상의 크기와 SHA-256이 같은 항목은 파일명과 분류가 달라도 복사 용량을 한 번만 계산합니다. 기존 파일의 SHA-256과 비교해 같은 내용이면 신규 용량에서 제외하고, 다른 내용이면 자동으로 구분한 새 경로의 파일 크기를 포함합니다. 미리보기도 동일한 이름 선택 규칙으로 경로를 표시하지만, 그 이후 디스크 상태가 바뀌면 실행 시 다시 이름을 선택합니다.

DB의 세대별 JSON·체크포인트·보고서 증가 예상량과 설정된 최소 여유 공간도 포함합니다. 출력과 DB가 같은 디스크면 합산하고, 다른 디스크면 각각 검사합니다. 원격 소스는 임시 다운로드에 필요한 공간도 검사합니다. 부족하면 **공간 부족 · 실행 안 함**으로 표시하고 경고창에 여유·필요 용량을 알립니다. 이 경우 새 사진 복사나 병합 DB 반영은 시작하지 않으며 작업 결과 기록만 남습니다. 결과의 `disk_space`에 계산 내역을 제공합니다. DB 증가량은 보수적인 추정이며 실행 중 다른 프로그램이 사용한 공간이나 실제 파일 크기 변경까지 예약·보장하지는 않습니다.

### 병합 실행 보고서

병합 진행 카드에는 **최초 병합 시작 시각(KST)**과 **시작 후 경과 시간**을 표시하며 실행 중에는 1초마다 갱신합니다. 새로고침·이어하기에도 최초 시작 시각을 유지하고 종료된 작업의 시간은 종료 시점에서 멈춥니다. 이어하기의 경과 시간에는 중지·대기 시간도 포함되며, 각 실행의 실제 소요 시간은 실행별 보고서의 `duration_seconds`로 확인합니다. 이전 버전 기록에 시작 시각이 없으면 같은 병합 ID의 작업 접수/시작 기록 중 가장 이른 시각을 사용합니다.

**선택 범위 병합 실행**과 **병합 이어하기**는 `db/reports/merges` 아래에 JSON, HTML 보고서와 재사용 기록 TXT를 저장합니다. 실제 DB 경로를 `--db`로 지정했다면 그 디렉토리 아래에 생성됩니다. 소스·스캔·병합 화면의 **병합 보고서 기록**에서 과거 실행을 조회하고 **재사용 기록 TXT**, **HTML 보고서 보기**, **JSON 다운로드**를 선택할 수 있습니다. 작업 내역의 해당 병합 카드에도 보고서 링크를 표시합니다. CLI 병합도 같은 보고서를 저장하며 반환 JSON의 `history_report.files`에 실제 저장 경로를 제공합니다.

**재사용 기록 TXT**는 `<DB>/reports/merges/<보고서 ID>.txt`에 자동 저장됩니다. 같은 관리 파일을 가리키는 항목끼리 모아 보관 파일명, 보관 경로, 원본 파일명 순으로 정렬합니다. 각 항목에서 원본 경로, 분류에 따른 예정 경로, 실제 보관 경로를 줄별로 비교할 수 있습니다. 빠른 건너뛰기 항목의 SHA-256은 이전 검증값입니다. 이어하기 보고서에는 이번 실행분만 들어갑니다. 자동 TXT는 병합 보고서와 같은 보관 기준을 따르며, 이전 버전 보고서에는 TXT가 없을 수 있습니다.

| 내용 | 저장 필드와 해석 |
| --- | --- |
| 실행 시간 | `started_at`, `finished_at`, `duration_seconds`; 작업 실행 시작부터 전후 집계 완료까지. 대기열 대기 시간은 제외 |
| 입력과 출력 | `managed_root`, `db`, `source_settings`, `sources`; 소스 ID·원본 루트·프로토콜·호스트와 카테고리·소유자별 대상 수 |
| 이번 처리 수 | `summary.target_count`, `processed_count`, `copied_count`, `reused_count`, `error_count`, `skipped_count` |
| 동일 내용 중복 | `reused_count`는 기존 파일을 실제로 재사용한 항목 수. `identical_content_duplicate_count`는 이번 대상 안에서 같은 스캔 SHA-256이 반복된 항목 수이며 재사용 수와 별도 지표 |
| 이름 중복 처리 | `renamed_copied_count`, `renamed_files`; 내용이 달라 새 이름으로 실제 복사한 항목의 원본 위치·변경 전 경로·새 저장 경로·용량. 이미 구분된 이름의 파일을 재사용한 수는 `renamed_reused_count` |
| 병합 전 상태 | `before`: 파일·하위 디렉토리 수, 용량, 디렉토리별 직접/하위 포함 집계, 파일별 상대 경로·크기·수정 시각, 볼륨 여유 공간 |
| 병합 후 상태 | `after`: 동일한 방식의 집계 |
| 실제 변화 | `delta`: 추가·제거·크기/수정 시각 변경 파일 수와 목록, 전체 파일 수·용량 증감 |
| 파일별 실행 내역 | `operations`: 이번 실행에서 처리한 항목의 ID·원본·저장 경로·상태·오류 |

JSON의 시각은 시간대가 포함된 UTC ISO 형식이며 HTML에는 한국 표준시(KST)로 표시합니다. HTML 보고서는 외부 스크립트나 인터넷 연결 없이 열 수 있습니다.

중지한 실행과 이어한 실행은 **각각 다른 `report_id`**를 가지며 **같은 `merge_id`**로 연결됩니다. 각 보고서의 파일 수와 복사 수는 이번 실행 범위만 집계합니다. `summary.previous_processed_count`는 이전 실행까지 처리한 수이고 `session_target_count`는 병합 세션 전체 대상 수입니다. 병합 체크포인트의 `history_report_ids`에서도 연결된 보고서를 확인할 수 있습니다. 미리보기는 실제 실행 보고서를 만들지 않으며 기존 `plans` 기록만 저장합니다.

전후 상태는 파일 내용을 전부 다시 읽는 대신 경로·크기·수정 시각을 조사합니다. 용량은 **논리적 파일 크기 합계(bytes)**이며 실제 할당 블록·압축·중복 제거된 물리 용량과 다를 수 있습니다. 볼륨의 사용량·여유 공간은 별도로 저장합니다. 미디어 외 일반 파일도 집계하지만 `.trash` 디렉토리, 심볼릭 링크, 숨김 `.part` 임시 파일은 제외합니다. 빈 디렉토리도 구성에 포함합니다. 조회 권한 오류 등은 `errors`와 `complete: false`로 남기므로 불완전한 집계를 확정값으로 사용하지 마세요.

보고서용 집계 때문에 병합 전후에 관리 디렉토리를 각각 한 번씩 순회하며, 진행 카드에 **보고서용 관리 디렉토리 집계 중**으로 표시합니다. 다른 프로그램이 동시에 파일을 추가·삭제하면 전후 변화에도 반영됩니다. 따라서 `delta.added_count`(실제 디렉토리의 추가 경로 수)와 `summary.copied_count`(이번 작업의 성공 복사 수)를 구분해 확인하세요.

공간 부족으로 시작하지 못한 실행과 저장 후 중지한 실행도 해당 상태로 보고서를 남깁니다. 실행을 시작할 때 초기 보고서를 저장하고 종료 시 갱신하므로 프로세스가 비정상 종료되면 `running` 상태의 불완전한 보고서가 남을 수 있습니다. 보고서 저장 자체가 실패하면 실행 결과의 `history_report_error`와 경고를 확인하세요. 이전 버전의 병합 기록을 자동으로 보고서로 변환하거나 오래된 보고서를 자동 삭제하지는 않습니다. 보고서에도 전체 파일 목록이 저장되므로 DB 공간과 백업에 포함하세요.

보고서 API는 앱의 기존 인증을 따릅니다.

```text
GET /api/merge-reports?offset=0&limit=20         보고서 요약 목록(최대 100개/요청)
GET /api/merge-reports/<report_id>/txt           재사용 기록 TXT 보기
GET /api/merge-reports/<report_id>/html          HTML 보기
GET /api/merge-reports/<report_id>/json          JSON 보기
GET /api/merge-reports/<report_id>/json?download=1  JSON 다운로드
```

### 기존 관리 라이브러리에 소스 추가하기

**소스·스캔·병합**에서 새 소스를 등록하거나 기존 폴더에 사진을 추가하고, 그 소스를 스캔한 뒤 병합을 실행합니다. **유사 사진 검색은 선택 사항입니다.** 같은 소스 안에서도 크기와 SHA-256이 같은 사진·동영상은 한 번만 복사합니다. 미리보기와 실행에서 관리 루트 전체의 활성 관리 파일과 DB에 등록되지 않은 지원 형식의 미디어를 확인합니다. 휴지통, 심볼릭 링크, 임시 파일은 제외합니다. DB 미등록 파일은 크기가 일치할 때만 해시를 계산합니다. 새로 연결할 원본은 실행 시 다시 확인하며 스캔 이후 내용이 바뀌었다면 오류로 기록합니다. 원격 원본은 이때 임시 다운로드가 필요할 수 있습니다. 관리 파일의 실제 내용을 검증한 뒤 재사용하므로 파일명·소스·분류가 달라도 추가 복사하지 않습니다. 각 소스의 DB 항목과 분류는 별도로 유지하고 실제 파일 경로는 기존 관리 경로를 공유합니다. 화면만 비슷한 사진은 자동으로 병합에서 제외하지 않습니다.

**같은 소스 또는 여러 소스를 처음 병합하는 경우**에도 크기와 SHA-256이 같은 사진·동영상은 관리 파일 하나를 공유합니다. 소스별로 병합 명령을 따로 내려도 이 기준이 같습니다. 유사 사진 검색 DB는 필수 조건이 아닙니다. 예를 들어 A 소스의 `first.png`와 B 소스의 `backup.png`가 동일한 사진이면 첫 번째로 복사에 성공한 파일을 검증한 뒤 다음 항목에서 재사용합니다. 두 원본 경로와 DB의 소스별 분류는 유지됩니다. 이전에 저장된 관리 파일을 소급해 삭제하지 않습니다.

1. **유사 사진 찾기**에서 소스를 선택해 **내용 동일**과 **화면 유사 후보**를 미리 확인할 수 있습니다. 중복 복사를 방지하기 위해 소스 원본을 직접 삭제할 필요는 없습니다.
2. **소스·스캔·병합**에서 변경된 각 소스에 **스캔 / JSON 생성**을 실행합니다. 병합은 일반 스캔에서 저장한 파일 크기와 SHA-256을 사용합니다. 완료된 유사 사진 검색 결과가 있으면 자동으로 함께 참조합니다.
3. **전체 소스 → 선택 범위 병합 미리보기**에서 동일 사진의 출력 경로가 같은지 확인한 뒤 **선택 범위 병합 실행**을 누릅니다. 중간에 멈춰도 이어하기에서 앞서 복사한 파일을 검증해 재사용합니다.

같은 소스를 다시 적용하면 검증한 관리 파일의 크기와 수정 시각이 같은 경우 빠르게 건너뜁니다. 변경 없는 스캔은 미디어 JSON을 다시 발행하지 않습니다. 성공한 스캔은 재개용 목록을 정리하고 중복 조회 내역을 유지합니다. 완료 기록 보관 기준은 아래와 같습니다.

- 소스별 스캔, 병합 미리보기, 병합 실행은 각각 **내용이 다른 최신 두 결과**만 보관합니다. 전체 병합과 소스별 병합은 별도 범위입니다. 처리 시각과 작업 ID만 바뀌면 최신 결과로 갱신하며 같은 내용을 반복해도 직전의 서로 다른 결과를 밀어내지 않습니다. 전체 재스캔과 사진 선택 병합도 이 기준을 따릅니다.
- 병합 작업 카드의 **이번에 복사한 파일 용량**은 새로 복사한 사진·동영상의 바이트 합계입니다. 0이어도 DB와 실행 로그의 크기는 달라질 수 있습니다. 최소 여유 공간, 임시 파일, 신규 사진 및 변경된 원본 보존을 위한 용량이 필요합니다.
- 새 스캔·병합에서 발행한 미디어 JSON과 중복 인덱스는 현재와 직전 상태의 파일을 재사용합니다. `db/run-versions/catalog.json`에 직전 참조를 기록하고 완료된 병합의 임시 체크포인트 중 더 이상 참조되지 않는 청크를 정리합니다. 개별 사진의 파일 수를 두 장으로 제한하는 기능은 아닙니다.
- 원본·관리 사진, 사용자가 보관한 TXT, 실패·중지·이어하기 기록, 복구 참조, 기존 버전에서 만든 추적되지 않는 파일은 이 정리 대상에서 제외합니다. 기존 DB의 과거 JSON은 별도 `db-prune` 검증 절차로 확인하세요. 이력 보관은 전체 DB 백업을 대체하지 않습니다.

### 파일 이동과 반복 병합

같은 소스 범위 안에서 기존 경로가 사라지고 SHA-256·크기가 같은 파일이 새 경로에 있으면, 일치하는 이전 항목이 하나인 경우 기존 미디어 ID의 원본 경로·파일명·수정 시각을 갱신합니다. 태그·이벤트·소유자·분류·촬영 정보와 기존 managed 사본은 유지합니다. 스캔 후 병합해도 managed 파일을 추가 복사하지 않습니다. 기존 경로가 남아 있으면 복사본으로 취급합니다. 이전 동일 항목이 여러 개이거나 다른 소스로 이동한 경우는 자동으로 ID를 합치지 않으며, 원본 경로 점검에서 확인할 수 있습니다.

일반 병합에서 분류만 변경해도 내용이 같은 기존 managed 파일을 재사용합니다. 실제 파일 경로는 최초 저장 경로에 남을 수 있으며, 분류 폴더 자체를 변경할 때는 **카테고리 통합**의 이동 계획을 사용합니다. 원본 파일 자체를 이동하는 기능은 아닙니다.

변경 없는 반복 실행은 카탈로그 세대를 새로 만들거나 locations를 계속 추가하지 않습니다. 성공 이력은 기존의 최신 두 내용 버전 보관 정책을 재사용합니다. 실행 시각·소요 시간 등 최신 상태 기록의 바이트 수는 달라질 수 있지만 동일 작업의 기록 파일 수는 누적되지 않습니다. 실패·중지 기록과 사용자가 명시적으로 보관한 TXT, 과거 버전의 미추적 파일은 별도 보존 대상입니다.

### 중복·유사 기능 점검과 통합 방향

| 기능 | 겹치는 부분 / 차이 | 적용 및 권장 통합 방법 |
|---|---|---|
| 일반 병합 / 유사 검색 결과를 활용한 병합 | 모두 동일 내용의 managed 파일을 재사용 | 소스·검색 이력에 관계없이 SHA-256·크기로 판단하도록 통합 적용. 유사 검색은 설명·대상 경로 선택의 보조 정보로 유지 |
| 중복 파일 / managed 내부중복 삭제 | 같은 휴지통 트랜잭션 사용. DB 항목 단위와 실제 파일 경로 단위의 차이 | 메뉴를 하나로 통합 적용. 두 조회 방식은 한 화면에서 구분하고 기존 공통 `Library.trash`와 복원을 유지 |
| 병합 후 자동 중복 검사 / managed 전체 검사 | 디스크 목록·크기·SHA-256 비교와 삭제 전 재검증이 겹침 | 이미 공통 `managed_inventory`, `inventory_groups`, `catalog_copies`, `checked_copy` 사용. 자동 검사는 원본 대조까지 이어지므로 진입점은 유지. 추가 통합 시 검사 결과 저장 모델·목록 UI부터 공통화 권장 |
| 소스 사진 비교 / 선택 범위 중복 DB 정리 | 소스·카테고리 범위와 내용 키 비교가 겹침 | 비교는 읽기, DB 정리는 되돌릴 수 있는 비활성 보관. 동일 범위 선택과 비교 결과를 공유하는 방향 권장 |
| 중복 소스 찾기 / 소스 사진 비교 | 소스별 파일 목록과 내용 비교가 겹침 | 공통 비교 엔진 권장. 등록 해제는 별도 소스 설정 작업이므로 정리 실행은 구분 |
| 원본 경로 점검·수동 복구 / 스캔 중 이동 감지 | 동일 파일의 새 위치를 찾고 경로를 고침 | 스캔에서 단일 일치 이동을 자동 반영하도록 적용. 모호한 후보는 기존 수동 복구 유지. 경로 검증·참조 갱신 함수를 추가 공통화 권장 |
| 카테고리 통합 / 일반 병합 | managed 경로 선택과 충돌 검사가 겹침 | 복사 대신 기존 사본 재사용 적용. 카테고리 통합은 실제 이동·분류 변경이므로 별도 계획·실행 흐름 유지 |
| 유사 사진 찾기 / 확정 중복 정리 | 결과 목록은 비슷하지만 판정과 원본 삭제 효과가 다름 | 화면 유사도만으로 자동 공유·삭제하지 않음. SHA-256 확정 중복만 공통 정리 흐름에 연결하는 방향 권장 |

### 사진 크기 통계와 저장 가능한 사진 수

상단 **저장 공간 사용 현황 → 사진 크기 분포와 새 시스템용 통계**에서 평균·최대 크기와 구간별 사진 수·비율을 확인합니다. **용량 다시 집계**로 현재 폴더를 집계합니다. 동영상과 휴지통은 표본에서 제외합니다. 관리 사진 통계를 우선하고, 없을 때는 스캔한 소스 사진도 사용합니다. 여러 번 스캔해도 이전 표본에 같은 사진 수를 계속 더하지 않습니다.

저장 파일은 `DB/storage-usage/photo-profile.json`입니다. **통계 JSON 내보내기**로 파일을 받은 뒤 새 시스템의 **통계 가져오기**에서 선택합니다. 파일명, 사진 경로, 사진 자체는 전송되지 않습니다. CLI에서도 실행할 수 있습니다.

기존 시스템에서 통계를 집계하고 내보냅니다.

```bash
python3 cli.py --db /home/tinyos/devel/BerePi/apps/photo_browser/db storage-usage --refresh --export-profile photo-profile.json
```

새 시스템에 JSON 파일을 복사한 후 해당 시스템의 DB 경로로 가져옵니다.

```bash
python3 cli.py --db /data/photo_browser/db storage-usage --import-profile photo-profile.json
python3 cli.py --db /data/photo_browser/db storage-usage
```

추가 예상 장수는 관리 폴더가 위치한 디스크의 현재 여유 공간에서 설정한 최소 여유 공간을 빼고, 평균 사진 크기로 나눈 값입니다. 표본의 최대 크기로 계산한 장수도 함께 표시합니다. 관리 경로 설정 전에는 DB 옆 `library`를 기준으로 계산합니다. 가져온 통계와 실제 표본이 모두 없으면 장당 5 MiB를 가정합니다. DB·임시 파일·동영상·휴지통의 용량은 예측에서 제외됩니다. 실제 병합 전에는 대상 파일별로 필요한 용량을 다시 확인합니다.

### 중복 파일·managed 정리

기존 **중복 파일**과 **managed 내부중복 삭제** 메뉴를 **중복 파일·managed 정리** 탭으로 통합했습니다. 상단은 DB 기준 동일 항목 정리, 하단은 디스크의 managed 사본 검사입니다. 하단에서 검사 범위를 선택합니다. 검사만 실행하면 사진은 이동하지 않습니다.

| 버튼 | 검사 대상 |
|---|---|
| **managed 전체 사진 중복 검사** | 현재 관리 디렉토리와 모든 하위 폴더의 사진. 소스 등록이나 유사 사진 검색 이력 없이 사용할 수 있습니다. |
| **중복 사본 검색** | 유사 사진 찾기에서 두 개 이상 소스에 걸쳐 발견된 동일 사진의 관리 사본 |
| **managed에 없는 소스 중복 사진 검색** | 소스 간 동일 사진 중 관리 사본이 없거나 확인되지 않는 사진 |

전체 검사는 디스크에서 JPG, JPEG, PNG, GIF, WebP 파일을 찾습니다. 동영상, 심볼릭 링크, `.trash` 폴더는 건너뜁니다. 크기가 같은 경로끼리 SHA-256을 비교해 내용이 같은 사진을 묶습니다. 같은 크기의 다른 파일이 없으면 해시 계산을 생략합니다. **전체 해시 다시 계산**을 켜면 크기가 고유한 사진까지 모두 다시 읽습니다.

관리 DB에 등록되지 않았거나 DB와 내용이 다른 사진도 중복 결과에 경로를 표시합니다. 이 파일은 조회만 가능합니다. 한 그룹에 DB와 일치하는 사본이 두 장 이상이면 보관할 사본을 한 장 이상 남기고 **선택한 사본 휴지통으로 이동**을 누를 수 있습니다. 이동 후 같은 범위를 자동으로 다시 검사합니다.

#### 관리 폴더의 경로별 중복 정리

1. **managed 전체 사진 중복 검사** 또는 **중복 사본 검색**을 누릅니다. 확인된 동일 사본 중 하위 폴더 구조나 파일명이 일치하는 경로를 묶습니다. 예를 들어 `family/tinyos/2024/02`와 `photo_box/tinyos/2024/02`는 `family`와 `photo_box` 경로 조합으로 표시합니다.
2. **경로별 일괄 정리**에서 휴지통으로 보낼 경로와 보관 경로를 선택합니다. **일괄 이동 미리보기**에서 이동 파일 수·용량·연결된 DB 항목 수와 파일별 이동·보관 경로를 확인합니다.
3. **미리보기의 사본을 일괄 휴지통으로 이동**을 누릅니다. 작업이 시작되면 서버가 양쪽 사본의 SHA-256과 DB 항목을 다시 확인하고 미리보기와 일치하는 중복만 이동합니다. 선택한 경로의 고유 사진과 소스 원본은 유지됩니다. 이동한 파일과 연결된 DB 항목은 **휴지통**에서 한꺼번에 복원할 수 있습니다.

두 중복 검사는 검사 범위, 최근 검사 시작 시각, 검사 대상·확인 수, 해시 계산·재사용 수, 소요 시간과 완료 상태를 DB의 `managed-duplicate-scan.sqlite`에 저장합니다. 탭을 다시 열거나 같은 DB로 서버를 재시작해도 지난 검사를 확인할 수 있습니다. 전체 검사의 대상 수는 관리 폴더에서 찾은 사진 경로 수이고, 소스 기반 검사의 대상 수는 관리 DB에서 비교 가능한 중복 후보 경로 수입니다.

**검사별 처리 파일 목록**을 펼치고 **검사 일시**를 선택하면 당시 처리한 경로가 100개씩 표시됩니다. 경로를 누르면 검사 시각, 연결된 DB 항목 ID, DB에 기록된 크기와 SHA-256, 검사에서 확인한 SHA-256을 볼 수 있습니다. 해시 계산·재사용, DB 일치, 제외 사유와 읽기 오류를 구분합니다. 목록의 총건수는 확인 수와 오류 수의 합입니다. **DB 일치**는 해당 사본이 DB에 기록된 내용과 일치한다는 뜻입니다. 다른 사본이 없으면 중복 그룹에 표시되지 않습니다.

목록은 이 기능을 적용한 뒤 실행한 검사부터 같은 SQLite 파일에 압축해 누적합니다. 이전 검사 목록은 새 검사나 휴지통 이동 후에도 남습니다. 진행 중에는 **목록 새로고침**으로 최근 저장분을 확인하세요. 100개를 처리하거나 파일 확인 후 마지막 저장에서 1초 이상 지났을 때 진행 상황과 목록을 함께 저장합니다. 정상 중지 시 남은 내역도 저장하며, 서버가 갑자기 종료되면 마지막 저장 지점까지 남습니다.

**검사별 처리 파일 목록**을 처음 열면 기록이 있는 최근 완료 검사를 우선 표시합니다. 새 검사가 0개로 표시되더라도 이전 검사 목록을 볼 수 있습니다. 새로고침하면 선택한 검사와 페이지를 유지합니다. 진행 중인 검사로 바꾸려면 **검사 일시**에서 해당 항목을 선택하세요.

다음 검색에서는 현재 참조와 파일 상태를 확인합니다. 경로, 파일 식별 정보, 크기, 수정·상태 변경 시각이 같은 사본은 저장된 SHA-256을 재사용하고, 새로 추가되거나 파일 상태가 바뀐 사본은 해시를 다시 계산합니다. 완료 후 같은 범위의 이전 완료 검사와 비교합니다. 파일을 읽을 수 없거나 검사 중 중단되면 미완료로 표시하고 마지막 완료 기록을 함께 보여줍니다. **전체 해시 다시 계산**을 선택하면 현재 비교 대상 전체의 해시를 새로 계산합니다. 삭제 미리보기와 실제 이동에서는 검사 캐시를 사용하지 않습니다.

#### 검사 목록 TXT 보관함

- **managed 전체 사진 중복 검사** 또는 **중복 사본 검색**이 완료되거나 중지 또는 실패로 종료되면 서버가 `<DB>/managed-duplicate-history/YYYYMMDD-HHMMSS-names-작업ID.txt`에 검사 전체 목록을 자동 저장합니다. 파일명은 검사 시작 시각(한국 시간)을 기준으로 하며, 직전 기록과 같은 초이거나 시계가 뒤로 간 경우 직전 파일명보다 1초 뒤로 정렬합니다. UTF-8 고정폭 글꼴로 열면 열이 정렬됩니다.
- **같은 파일명 비교**에서는 폴더가 달라도 파일명이 같으면 한 그룹으로 모읍니다. 대소문자를 구분하고 한글의 유니코드 조합 차이는 통일합니다. 표에는 확인한 SHA-256의 앞 12자만 표시하고, 실제 내용 일치 여부는 전체 해시로 판단합니다. 확인한 해시가 서로 다르면 ‘내용 다름’, 비교에 필요한 해시가 부족하면 ‘내용 확인 불가’로 표시합니다.
- **파일별 상세 기록**에서는 원래 검사 번호로 모든 파일의 전체 경로, 검사 시각, 결과, 크기, DB 항목 ID, 해시, 오류를 확인합니다. DB와 확인 해시가 일치하면 전체 값을 한 번만 표시합니다. 같은 이름이 없는 파일도 여기에 포함합니다.
- 이전 버전에서 SQLite에 저장한 검사나 서버 강제 종료로 중단된 검사는 **검사 일시 → 선택 검사 TXT 저장**으로 마지막 저장 지점까지 보관하세요. 진행 중인 검사는 종료 후 저장할 수 있습니다. 기존 탭 구분 TXT는 보존합니다. SQLite 목록이 남아 있으면 새 형식으로 별도 저장하며 다시 누르면 동일한 새 형식 파일을 사용합니다.
- **검사 목록 TXT 보관함**에서 보관 파일을 선택한 뒤 **TXT 보기** 또는 **TXT 다운로드**를 누릅니다. 서버 저장 경로도 표시됩니다. 보관함은 SQLite와 별개로 TXT 파일을 읽습니다. 목록에 경로와 DB 정보가 포함되므로 다운로드한 파일의 접근 권한에 유의하세요.
- TXT는 자동 삭제되지 않으며 사진 파일 자체는 포함하지 않습니다. 자동 저장에 실패하면 저장 공간이나 쓰기 권한을 확인하고 **선택 검사 TXT 저장**으로 다시 시도하세요.

#### 기능별 TXT 형식 자동 갱신

- 검사 실행 시 **managed 전체**와 **소스 간 동일 사진**을 구분해 같은 범위의 최신 파일만 확인합니다. 작업 보관함은 작업 종류와 소스 ID, 병합 재사용 기록은 전체 병합 또는 해당 소스별로 구분합니다. 목록 조회와 다운로드만 하면 변환하지 않습니다.
- 이전 검사표(탭 구분 10열·11열)와 버전 표시가 없는 비교 목록은 원본을 보존하고 새 형식으로 한 번 저장합니다. 예를 들어 `20261224-235959-abc.txt`에서 `20261225-000000-names-abc.txt`를 만듭니다. 새 파일의 수정 시각도 원본보다 1초 뒤로 설정합니다. 본문의 검사 시작·종료 시각은 유지합니다.
- 실행 결과의 **기준 TXT**에서 사용한 이전 파일을 확인하세요. 완료된 검사 양쪽에 목록 지문이 있으면 기록 순서, 경로, 크기, DB 항목 ID, 확인한 해시를 비교합니다. 이 비교만으로 사진 내용이 같다고 확정하지 않습니다. 해시 재사용과 휴지통 이동 전 확인은 기존 파일 검증 절차를 따릅니다.
- `job-archives` 및 `reports/merges`의 구형 보관 TXT에는 원본 수정 시각보다 1초 뒤의 한국 시각으로 `.v2.YYYYMMDD-HHMMSS.txt`를 붙입니다. 작업 기록과 병합 보고서 다운로드는 변환본을 사용합니다. 원본과 변환본은 같은 폴더에 남습니다. 인식할 수 없는 형식, 검사 건수 불일치, 저장 실패 등은 경고하고 해당 기록을 기준으로 사용하지 않습니다.
- 경로 방문 기록 `history.txt`와 서버 실행 기록 `server-history.txt`는 각각 다음 기록을 쓸 때 기존 자료를 `.v1.시각.txt`로 보존하고 1초 뒤의 `.v2.시각.txt`를 만듭니다. 변환한 내용에 새 항목을 더해 기존 경로에서 최근 1,000건을 유지합니다. 서버 시작 시 모든 검사·작업 기록을 일괄 변환하지 않습니다.
- 브라우저에 바로 내려받는 유사 사진 경로 목록은 서버에 저장하지 않습니다. 실행 이벤트 JSONL, 복구용 저널, DB 정리 진행 로그 등은 각 기능의 기존 형식과 보존 정책을 따릅니다.

#### TXT 변환 단계와 오류 확인

- 앱 버전과 TXT 버전을 따로 관리합니다. 10열 검사표는 v0 → v1 → v2 순으로 필드를 보완한 뒤 최종 파일만 저장합니다. 현재 형식이면 다시 저장하지 않습니다.
- 소요 시간이 비어 있으면 기존 시작·종료 시각으로 계산합니다. 경로나 작업 ID처럼 추정할 수 없는 필수값이 없으면 변환을 보류합니다. 경고에 표시된 파일명, 행 번호, 버전 단계와 필드를 확인하세요. 원본을 그대로 두고 오류 원인을 해결한 뒤 재시도하세요.
- 형식 변경을 위한 [TXT 규격과 단계별 변환 지침](TXT_MIGRATIONS.md)에 각 버전의 빈값 처리, 검증 순서와 테스트 방법을 정리했습니다.

### 유사 사진 찾기

1. **소스·스캔·병합**에서 업로드 대상 폴더를 로컬 소스로 등록합니다. **유사 사진 찾기**에서 비교할 소스를 하나 이상 선택합니다. **두 개 이상** 선택하면 서로 다른 소스 ID의 원본끼리 비교합니다. **한 개** 선택하면 그 소스 안에서 경로가 다른 원본끼리 비교합니다. 병합된 관리 폴더는 항상 제외합니다. 등록한 폴더를 직접 읽으므로 새 사진을 먼저 병합할 필요가 없습니다. 원격 URL과 동영상은 제외합니다.
2. **한 번에 검사할 사진**을 지정하고 **검색 시작 · 이어서 검사**를 누릅니다. 기본값과 상한은 소스 사진 50,000장입니다. **중지하고 저장** 후에도 같은 소스 조합으로 같은 버튼을 누르면 이어서 검사합니다.
3. **내용 동일**은 SHA-256이 같다는 뜻입니다. **화면 유사 후보**는 크기가 바이트 단위로 같고 방향을 보정한 화면의 종횡비 차이가 2% 이내이며 32×32 축소본의 RGB 각 채널 오차(RMS)가 10 이하인 사진입니다. 움직이는 이미지는 파일 내용이 동일할 때만 묶습니다. 파일 크기가 다른 재압축본은 제외되며 비슷한 구도의 다른 사진도 후보에 포함될 수 있습니다.
4. 사진을 눌러 크게 보고 경로를 비교합니다. 관리 파일은 삭제 대상으로 선택할 수 없습니다. **이 원본 삭제…**를 누른 뒤 남겨 둘 원본을 고르고 **원본 1장 삭제**를 확인하면 선택한 **소스 원본을 휴지통으로 옮깁니다**. 이동 직전에 원본과 남길 파일을 검증합니다. 여러 소스를 비교한 경우 다른 소스에서 남길 원본을 선택해야 합니다. **원본 삭제 이력만 보기**에서 삭제 경로와 복원용 파일을 확인할 수 있습니다. 관리 복사본과 기존 라이브러리 JSON은 그대로 유지되므로 삭제한 소스 경로는 이후 경로 점검에서 누락으로 표시될 수 있습니다.

매번 폴더 목록과 파일 상태를 확인하지만 같은 소스 조합에서는 새 파일, 변경된 파일, 이전 검사에서 남은 파일만 처리합니다. 크기가 같은 파일이 처음 나타날 때 기존 사진의 비교 정보도 한 번 계산합니다. 관리 사진을 추가하거나 변경해도 유사 사진을 다시 검사하지 않습니다. 소스 조합을 바꾸면 해당 조합의 결과를 별도로 만들며 기존에 계산한 사진 정보는 재사용합니다. 이미지 읽기에 실패한 파일은 수정 후 다시 검사합니다.

**남은 사진 자동 이어서 검사**를 켠 작업은 Photo Browser 내장 서버가 같은 DB로 다시 시작되면 자동으로 이어서 검사합니다. 서버는 기존 소스 조합과 회차 설정을 사용해 파일 목록을 확인하고, SQLite에 저장된 검사 결과를 재사용합니다. 강제 종료 시 마지막 저장 이후 처리한 일부 사진을 다시 검사할 수 있습니다. 사용자가 **중지하고 저장**으로 중지한 검사는 직접 다시 시작해야 합니다. 소스 경로, 하위 폴더 포함 여부 또는 관리 폴더가 변경된 경우 작업 기록에 재개 보류 사유가 표시됩니다.

저장 위치는 **실행 시 지정한 DB 폴더의 상위 경로**입니다. 예를 들어 `--db /data/photo_browser/db`이면 다음 두 폴더를 사용합니다.

- `/data/photo_browser/similar_find/similar_db/`에 라이브러리별 SQLite 파일을 두고 경로, 파일 상태, 해시, 비교용 특징, 그룹과 삭제 상태를 기록합니다. **검색할 때 사진 파일을 복사하지 않습니다.** 미리보기와 큰 사진은 소스 원본에서 직접 읽으므로 원본 폴더가 연결되어 있어야 합니다.
- `/data/photo_browser/similar_find/trash/`는 처음 삭제할 때 생성합니다. 삭제 이력에서는 이곳의 사진을 엽니다. 일반 스캔과 유사 사진 검색은 `similar_find`를 입력에서 제외합니다.

**기존 관리 사진 비교 방식에서 업데이트한 경우** 서버를 재시작하고 소스를 선택해 새로 검색하세요. 이전 방식의 비교 결과와 남은 수는 새 검사에 포함되지 않습니다. 변경 없는 원본의 해시·비교 정보와 이전 원본 삭제 이력은 유지합니다.

#### 유사 사진 검색 DB를 참고해 병합하기

1. **유사 사진 찾기**에서 소스를 선택하고 **전체 검사 완료**까지 실행합니다. 한 번에 5만 장씩 검사한다면 **남은 사진 자동 이어서 검사**를 사용하거나, 남은 사진이 없을 때까지 이어서 검사하세요. 원본을 삭제할 필요가 없습니다.
2. 같은 `--db`로 **소스·스캔·병합 → 스캔 / JSON 생성**을 실행해 새 사진이나 변경된 원본을 일반 라이브러리 DB에 반영합니다. 이미 최신 상태라면 이 단계를 생략할 수 있습니다.
3. **선택 범위 병합 미리보기**에서 병합 대상 수와 관리 경로 수, **유사 사진 DB** 항목의 검색 번호·결과 버전·일치 장수를 확인합니다. 예를 들어 같은 소스에 이름이 다른 동일 사진 두 장이 있으면 병합 대상은 2개, 관리 경로는 1개로 표시됩니다.
4. **선택 범위 병합 실행**을 누릅니다. 실행과 이어하기는 검색 DB를 다시 읽고 관리 파일의 실제 내용을 검증합니다. 기존에 병합한 파일과 소스별 원본·분류·DB 항목은 유지합니다. 이미 따로 저장된 관리 파일을 소급해서 삭제하지 않습니다.

검색 DB는 `--db`의 상위 폴더에 있는 `similar_find/similar_db/<라이브러리 식별값>.sqlite`입니다. 별도 옵션 없이 읽기 전용으로 참조합니다. 소스 조합별 최신 실행 번호를 기준으로 전체 검사가 끝난 **내용 동일** 그룹만 사용합니다. 소스 ID와 경로, 현재 파일 상태, 크기, 일반 DB와 검색 DB의 SHA-256이 일치해야 합니다. **화면 유사 후보**만으로 파일을 공유하지 않습니다.

검색 DB가 없거나 손상된 경우, 최신 검색이 미완료된 경우, 원본 또는 등록 설정이 달라진 경우에는 해당 검색 결과를 적용하지 않고 일반 병합 규칙을 사용합니다. 일반 병합에서도 같은 소스와 서로 다른 소스 모두에서 내용이 일치하는 관리 파일을 재사용합니다. 대조가 끝난 뒤 병합 도중 원본이 변경되면 해당 항목을 오류로 기록합니다. 원본을 다시 스캔하고 유사 사진 검색을 갱신하세요.

병합 결과 JSON의 `similar_db`에는 적용한 검색 번호와 요약이, 해당 작업 항목의 `similar_match`에는 검색 번호·결과 버전·그룹 ID가 기록됩니다. 병합 HTML 보고서에서도 요약을 확인할 수 있습니다.

#### 유사 사진 검색 실행 기록

**유사 사진 찾기 → 검색 실행 기록**에서 선택한 소스 조합의 누적 횟수와 기록을 확인합니다. **모든 소스 조합**을 선택하면 등록을 해제했거나 경로를 바꾼 소스의 과거 기록도 볼 수 있습니다. **더 오래된 기록**, **더 최근 기록**, **최신 기록**은 실행 번호를 기준으로 이동합니다. 기록을 펼쳐도 현재 비교 결과나 삭제 선택은 바뀌지 않습니다.

- **검색 번호**는 전용 DB에서 검색을 시작할 때 한 번 부여합니다. 변경된 사진이 없어도 새 번호가 생깁니다. 자동으로 여러 회차를 처리하면 한 번의 실행으로 집계하고, 중지한 뒤 다시 시작하면 새 번호를 부여합니다.
- **조합별 회차**와 **직전 검색 번호**는 같은 소스 ID·경로·하위 폴더 설정과 관리 경로를 기준으로 연결합니다. 소스를 선택한 순서는 영향을 주지 않습니다.
- **결과 버전**은 완료된 회차의 사진 ID와 그룹 구성이 직전 완료 결과와 같으면 유지됩니다. 결과가 A → A → B → A 순으로 바뀌면 v1 → v1 → v2 → v3으로 기록됩니다. 첫 번째와 마지막 A의 결과 식별값은 같습니다. 중지·실패·강제 중단된 실행은 횟수에 포함하고 결과 버전은 부여하지 않습니다.
- **시간**은 서버의 UTC 시각을 저장하고 화면에는 한국 시간으로 표시합니다. 정렬은 실행 번호를, 소요 시간은 시스템 시계 조정의 영향을 받지 않는 타이머를 사용합니다. 이전 기록보다 시작 시각이 이르거나 실행 도중 시각 차이가 감지되면 경고합니다. 강제 종료 후에는 마지막 저장 시점과 처리량을 표시하며 종료 시각을 추정하지 않습니다.
- 각 항목을 펼치면 원본 경로, 검사 단위, 처리·일치·잔여 수, 결과 그룹 수, 앱 버전, 확인 가능한 Git 커밋과 작업 ID를 볼 수 있습니다.

기록은 `similar_find/similar_db/*.sqlite`의 `scan_runs`에 실행당 요약 한 건으로 저장합니다. 최근 5건 표시 및 완료 작업 JSON 정리와 독립적으로 유지됩니다. 과거 사진 파일이나 그룹별 전체 목록을 복제하지 않으며, 기록 기능을 적용하기 전의 실행 횟수는 소급 집계하지 않습니다. 서버 이전 시 전용 DB도 함께 보존하세요.

#### 중복 경로 TXT 다운로드

**유사 사진 찾기**에서 검사했던 소스 조합을 선택하고 **중복 경로 TXT 다운로드**를 누릅니다. 저장된 결과 전체에서 동일한 내용(SHA-256과 파일 크기)을 가진 원본의 절대 경로를 `duplicate-paths.txt`에 한 줄씩 저장합니다. 여러 소스를 선택했으면 두 곳 이상의 소스에 같은 내용이 있는 경우를 포함합니다. 이 목록에는 그룹에서 보존할 원본도 포함됩니다. 화면만 유사한 파일과 삭제 이력은 제외합니다. 기존 검색 DB를 읽으므로 다시 검사할 필요가 없습니다.

#### 이전 버전의 photos 복사본 정리

**`similar_find/photos/`를 직접 삭제하지 마세요.** 이전에 삭제한 원본을 복원할 때 이곳의 파일이 필요할 수 있습니다. 서버를 업데이트해도 자동으로 정리되지 않습니다.

1. 원본 저장 장치를 연결하고 **유사 사진 찾기 → 기존 복사본 정리 → 정리 미리보기**를 누릅니다. 현재 DB의 전체 소스와 이전 관리 사진 복사본을 검사합니다. 탭의 소스 선택과 관계없이 실행됩니다.
2. 정리 가능 장수와 파일 크기 합계, 제외 건수와 사유 예시를 확인합니다. 현재 DB가 소유한 복사본 중 등록 경로에 원본이 그대로 있고 두 파일의 SHA-256이 DB 기록과 일치하는 경우만 포함됩니다. 삭제 이력에 필요한 파일, 미등록 파일, 링크, 하위 폴더, 원본이 없거나 변경된 파일은 유지합니다.
3. **확인한 복사본 정리…**를 누르고 확인하면 미리보기 대상만 다시 검증해 복사본을 **영구 삭제**합니다. 미리보기 이후 바뀐 파일은 건너뜁니다. 소스 원본, 관리 파일과 휴지통은 건드리지 않습니다. 중지한 경우 새 미리보기로 남은 파일을 확인하세요.

#### 소스 원본 선택 삭제와 일괄 복원

결과 화면에서 **내용 동일**과 **화면 유사 후보**를 각각 조회합니다. **화면 유사 후보**에서 사진을 눌러 원본을 비교한 뒤 **이 원본 삭제…**를 누릅니다. 남길 사진을 지정하고 삭제를 확인하면 원본 한 장이 휴지통으로 이동합니다. **원본 삭제 이력**에서 복원할 수 있습니다.

1. **유사 사진 찾기**에서 검사한 소스 조합을 선택합니다. **내용 동일** 그룹에서 **삭제 선택**을 체크합니다. 페이지를 이동해도 선택은 유지됩니다. **동일 원본 일괄 선택**은 전체 결과에서 최대 3,000장을 선택합니다. 소스 ID·경로 순으로 첫 원본을 남기며, 여러 소스를 비교하면 첫 소스의 원본을 모두 남깁니다. **화면 유사 후보**는 개별 확인 후 한 장씩만 삭제할 수 있습니다.
2. **선택 삭제**를 누르고 삭제 경로와 보존 경로를 확인한 뒤 확정합니다. **소스 원본을 휴지통으로 옮깁니다.** 서버가 원본과 보존할 파일을 검증하며, 보존할 파일이 삭제 목록에도 있으면 거부합니다. 중지하면 이미 처리한 파일은 삭제 이력에서 복원할 수 있습니다.
3. 같은 소스 조합에서 **원본 삭제 이력**을 선택합니다. 한 장씩 **복원 선택**하거나 **삭제 원본 일괄 선택**으로 최근 삭제한 순서대로 최대 3,000장을 선택하고 **선택 복원**을 누릅니다. 3,000장은 한 번에 처리하는 수량입니다. 3,000장이 넘으면 일괄 선택과 복원을 반복하세요. 휴지통은 보관 수량이나 기간에 따라 자동으로 비우지 않습니다.
4. 원본 폴더에 쓰기 권한과 여유 공간이 있어야 합니다. 같은 경로에 파일이 있거나 보관본 검증에 실패하면 해당 파일은 덮어쓰지 않고 사유를 표시합니다. 원본 폴더가 연결되어 있는지 확인한 뒤 실패한 항목만 다시 선택하세요. 같은 파일시스템에서 가능한 경우 하드 링크를 만들고 검증한 뒤 기존 경로를 제거합니다. 서로 다른 디스크 등 복사가 필요한 경우 스캔 최소 여유 공간을 확보할 수 있는지 확인하고 새 파일의 해시가 일치해야 이동을 마칩니다.

**백업 시** 전용 DB, 휴지통과 이전 버전의 복원용 파일이 들어 있는 `similar_find/` 전체를 보존하세요. 같은 디스크의 휴지통으로 옮기면 저장 공간이 바로 늘어나지 않습니다. 복원하면 해당 휴지통 파일은 원래 경로로 돌아갑니다. 이전 버전의 `photos/`에서 복원한 경우 기존 보관본은 별도 정리 전까지 유지됩니다.

#### 관리 사진이 10만 장 이상일 때 기존 소스 다시 검사하기

이미 병합한 원본 폴더가 서버에 남아 있으면 **재등록·재업로드·일반 스캔·재병합 없이** 웹 화면에서 바로 비교할 수 있습니다. `similar_find`는 결과를 저장하는 폴더입니다. 검색은 **유사 사진 찾기** 탭에서 실행합니다.

1. **현재 경로 설정 및 DB 보관 정책**에서 기존 JSON DB와 관리 디렉토리를 확인합니다. 예전 DB가 `/home/tinyos/devel/BerePi/apps/photo_browser/db`에 있다면 서버를 다시 시작할 때 기존 실행 명령에 `--db /home/tinyos/devel/BerePi/apps/photo_browser/db`를 지정합니다. 이미 이 DB로 실행 중이면 그대로 사용합니다.
2. **유사 사진 찾기 → 비교할 로컬 소스**에서 이전에 병합한 원본 폴더 두 개 이상을 함께 선택합니다. 예를 들어 `134server`와 `bigsoft`를 선택하면 두 소스에 공통으로 있는 사진을 찾습니다. `134server`만 선택하면 해당 소스 내부의 중복을 찾습니다. **관리 폴더 (비교 제외)** 경로는 소스로 추가하지 마세요. 목록에 원본이 없으면 기존 DB와 원본 경로를 확인한 뒤 미등록 폴더만 **소스·스캔·병합**에서 등록합니다.
3. **한 번에 검사할 사진**을 `50000`으로 두고 **검색 시작 · 이어서 검사**를 누릅니다. 선택한 원본 폴더의 파일 목록을 확인합니다. 소스 두 곳에 각각 6만 장이 있으면 합계 12만 장이 검사 대상이며 관리 폴더의 사진 수는 포함되지 않습니다.
4. 기본 설정에서는 **이번 회차 완료** 후 남은 수를 확인하고 **이어서 검사**를 누릅니다. 마지막 저장 시점의 남은 수는 소스 조합별로 유지됩니다. 시작 전에 **남은 사진 자동 이어서 검사**를 선택하면 서버가 처음 확인한 목록을 기준으로 다음 회차까지 계속 처리합니다. 탭을 닫아도 실행되며 **중지하고 저장**으로 멈출 수 있습니다. 실행 중 새로 추가된 파일은 다음 검색에서 확인합니다. **남은 사진 0장**이면 아래 결과에서 **내용 동일**과 **화면 유사 후보**의 경로를 확인합니다. **이미지 읽기 실패**가 있으면 해당 파일을 점검합니다.

**5만 장 제한은 선택한 소스에서 검사가 필요한 사진에만 적용됩니다.** 이미 병합했어도 유사 사진 전용 DB에서 처음 검사하는 소스는 비교 정보를 새로 만듭니다. 검색 도중 파일이 바뀌지 않는 경우의 예입니다.

| 관리 사진 | 검사 대기 소스 사진 | 검색 버튼을 누르는 횟수 | 회차별 남은 사진 |
| ---: | ---: | ---: | --- |
| 120,000장 | 30,000장 | 1회 | 0장 |
| 120,000장 | 120,000장 | 3회 | 70,000장 → 20,000장 → 0장 |

이후 같은 원본 폴더에 사진을 추가하면 같은 소스 조합으로 다시 검색하세요. 변경이 없으면 **이번 검사 대상 없음**이어도 이전 결과를 볼 수 있습니다. 검색만으로 원본을 삭제하거나 관리 파일을 변경하지 않습니다. 검색 시 추가 공간은 전용 DB에 사용합니다. 위 DB 예시에서는 `/home/tinyos/devel/BerePi/apps/photo_browser/similar_find/` 아래에 저장되며 **유사 사진 찾기** 탭 상단에 결과 저장 폴더, 휴지통과 전용 DB 파일의 전체 경로가 표시됩니다.

### 중복 소스 찾기

**중복 소스 찾기** 탭의 **중복 소스 검색**은 서로 다른 소스 ID의 스캔된 활성 미디어를 비교합니다. 상대 경로 목록·각 파일의 크기·파일 수·총 바이트가 모두 같으면 중복 후보로 표시하며, 마지막 스캔의 SHA-256까지 같은지도 별도로 표시합니다. 파일 내용이 다르면 같은 크기와 이름만으로 동일한 사진이라고 판단하지 마세요. 비어 있는 소스는 후보에서 제외합니다. 실제 디스크를 재검색하는 기능이 아니므로 각 소스를 최신 상태로 스캔한 뒤 사용하세요. 지원 미디어만 비교하며 일반 문서 등은 비교하지 않습니다.

그룹에서 유지할 소스를 선택하고 **소스 해제·관리 복사본 삭제**를 누르면 비교 조건을 다시 검사한 뒤 해당 소스 전용 관리 복사본을 영구 삭제하고 소스 등록을 해제합니다. 원본은 보존하며 다른 소스가 참조하는 공유 관리 파일은 삭제하지 않습니다. 전용 사진 항목은 DB에 보존하되 라이브러리·병합 대상에서 제외합니다. 소스를 다시 등록하고 스캔하면 원본에서 복사할 수 있습니다. 삭제 내역과 변경 전 항목은 `db/source_cleanup`에 기록하며 일부 삭제가 실패하면 소스 등록을 유지하고 오류를 표시합니다. 대량 정리는 백그라운드 작업으로 실행합니다. 실행 중인 작업이 있거나 비교 결과가 바뀌었으면 등록 해제를 거부합니다. 파일 목록은 100개씩 펼쳐 확인할 수 있습니다.


## 향후 구현 방향: 지능형 사진 갤러리

다음은 **아직 구현하지 않은 설계**입니다. [intelligent_photo_gallery_design.md](intelligent_photo_gallery_design.md)에 데이터 포맷·API·화면·저장 및 검색 연결을 정리했습니다. 기존 [spec.md의 메타데이터 관리 제안](spec.md#10-향후-제안-메타데이터-관리-기능)을 다음 순서로 구체화합니다.

1. **태그 데이터 포맷 정의:** 이벤트·사람·장소·일반 태그 사전과 ID, 사진별 연결, 사용자 설명, 출처·revision·변경 이력을 정의합니다.
2. **태그 입력·수정·삭제·관리:** 기존 라이브러리에 개별/일괄 추가·교체·제거, 사전 관리, 변경 이력·취소와 검색을 제공합니다. 사진 원본·촬영 정보·파일 수정 시각은 유지합니다.
3. **Gemma 4 31B 설명 생성과 검색:** 사용자 annotation·추출한 EXIF와 원본 이미지 바이트(또는 동일 SHA-256의 관리 복사본)를 `gemma4:31b`에 전송합니다. 도슨트 시스템 프롬프트로 한 줄 제목·2~3문장의 해요체 설명·추천 태그를 JSON으로 받고, 사용자 입력과 분리해 사진 ID·파일 해시·입력 문맥·모델 버전과 함께 저장합니다. 확인되지 않은 장소·역사 정보는 단정하지 않으며 키워드 검색에서 의미 검색으로 확장합니다. 실제 전송과 구현은 별도 개발 단계에서 진행합니다.


## 작업 화면의 파일 경로와 처리 단계

작업 진행 카드에는 경로의 역할과 처리 동작을 함께 표시합니다. 화면은 폴링으로 갱신되므로 **현재 또는 가장 최근 보고된 처리 정보**이며 모든 파일의 순간적인 단계를 보여주는 것은 아닙니다. 완료·중단된 작업에는 마지막 처리 정보를 표시합니다.

| 표시 역할/동작 | 경로의 의미 |
| --- | --- |
| 원본 소스 파일 · 스캔 분석 | 로컬 원본 경로 또는 원격 URI. 메타데이터·해시·변경 여부를 조사하며 병합 복사가 아님 |
| 내용 비교 대상 · 기존 관리 파일 | 관리 디렉토리에 이미 존재하는 파일. 스캔 SHA-256과 비교해 재사용 또는 중복 이름을 결정하며 캐시된 해시를 사용할 수 있음 |
| 복사 대상 · 여유 공간 계산 | 신규 복사량을 계산하는 관리 저장 예정 경로. 아직 복사 중이라는 뜻이 아님 |
| 원본 소스 파일 · 읽기 | 복사할 원본을 읽거나 원격 파일을 임시 수신 중 |
| 복사 대상 · 복사 중 | 표시 경로는 최종 관리 위치이며 실제 바이트는 검증용 임시 파일에 복사 중 |
| 복사 검증 대상 · 임시 파일 | `.part` 임시 복사본의 SHA-256을 확인 중. 최종 관리 경로를 별도 표시 |
| 복사 대상 · 최종 저장 | 검증된 복사본을 관리 경로에 게시 중 |
| 복사 완료 / 기존 파일 재사용 | 해당 대상의 처리 결과. 지금 복사하고 있다는 뜻이 아님. 재사용은 새 복사를 하지 않음 |
| 병합 미리보기 저장 예정 경로 | 실행 시 저장할 관리 대상이며 실제 복사는 하지 않음 |
| 보고서 집계 대상 · 관리 디렉토리 | 병합 전후 보고서용 파일 수·용량 집계. 사진 파일 하나의 복사 상태가 아님 |
| ZIP에 담는 미디어 이름 | 다운로드 ZIP에 넣는 항목의 원래 이름이며 서버의 전체 파일 경로가 아님 |

병합 중에는 원본 소스와 최종 관리 경로를 함께 표시합니다. 경로의 역할과 동작은 진행 JSON의 `current_file_role`, `current_action`에 저장하며 `source_file`, `target_file`로 두 위치를 구분합니다. 체크포인트에도 마지막 처리 대상을 남깁니다. 기존 `current_file` 필드는 호환성을 위해 유지합니다.

이전 버전으로 시작한 병합 기록에는 역할·동작 필드가 없습니다. 이 경우 **최근 보고된 관리 대상 경로**로 표시하고, 당시 비교·복사·완료 중 어느 단계인지는 알 수 없다고 안내합니다. 실행 중인 서버는 새 코드로 자동 변경되지 않으므로 스캔·병합을 중지하고 저장한 뒤 서버 재시작 및 이어하기를 통해 새 표시를 적용하세요.


## 웹 상단·CLI 시작 시 저장 공간 표시

웹 상단의 **저장 공간 사용 현황**에서 다음 정보를 확인할 수 있습니다.

- 라이브러리 DB 전체 파일 용량·파일 할당량: 설정·카탈로그·이전 JSON 세대·다운로드·캐시·로그 포함.
- 원본 소스 폴더 용량·파일 할당량: 등록한 로컬·마운트 경로의 전체 파일 기준. 사진 외 파일과 하위 폴더도 포함하며, 겹치는 소스 루트와 하드링크는 중복 제외합니다. 소스 하위에 있는 DB·관리 경로는 제외합니다.
- 관리 라이브러리 용량·파일 할당량: 현재 사진과 휴지통·카테고리 복구 보관함·관리 메타데이터 포함. 하드링크로 같은 내용을 보관한 파일은 한 번만 계산합니다.
- 라이브러리 저장소의 사용 가능 공간과 파일시스템별 전체·사용 중·사용 가능 공간·사용률. 같은 파일시스템에 DB·소스·라이브러리가 있으면 표에 한 번만 표시합니다.

파일 용량은 파일 내용의 논리 크기이며, 할당량은 운영체제가 제공하는 파일 블록 크기를 사용합니다. 블록 정보를 제공하지 않는 환경은 논리 크기 추정이라고 표시합니다. 파일시스템 메타데이터·예약 공간·다른 앱의 데이터·압축이나 공유 블록 때문에 이 세 폴더의 합계가 디스크 전체 사용량과 같지는 않습니다. 서로 다른 볼륨도 같은 저장 풀을 공유할 수 있으므로 여유 공간을 무조건 합산하지 않고 파일시스템별로 확인합니다. 하위 마운트에서 발견한 다른 파일시스템도 별도로 표시합니다.

폴더 전체 집계는 백그라운드에서 수행해 화면 요청을 기다리게 하지 않으며, 기본 30초 캐시와 최근 집계 시각을 표시합니다. 화면은 5초마다 갱신하며 **용량 다시 집계**로 수동 갱신을 요청할 수 있습니다. 최초 집계 중에는 ‘미집계’라고 표시합니다. 없는 소스·권한 문제·WebDAV/HTTP 저장소의 실제 용량은 확인 불가 또는 부분 집계로 표시하며 0으로 간주하지 않습니다. 복사 작업과 동시에 집계하면 시점에 따른 차이가 있을 수 있습니다.

웹서버와 CLI는 시작 부분에 저장 공간 요약을 stderr로 출력합니다. 디스크 전체·여유 공간은 시작 시 조회하고 폴더 용량은 최근 완료된 캐시와 집계 시각을 사용합니다. CLI는 캐시가 없으면 백그라운드 초기 집계를 최대 0.5초 기다려 빠르게 완료된 수치를 표시합니다. 아직 끝나지 않았으면 ‘미집계’라고 표시하며, 전체 집계는 아래 명령으로 요청할 수 있습니다. 웹서버는 백그라운드 집계가 끝나면 터미널에 완료 요약도 출력합니다. CLI의 stdout JSON은 그대로 유지됩니다.

```bash
# 최근 폴더 집계와 현재 파일시스템 용량 조회
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db storage-usage
# 최초 집계 또는 실제 폴더 전체 재집계·캐시 갱신
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db storage-usage --refresh
```

**DB 구성과 증감**은 웹 상단과 `storage-usage` 결과의 `db_breakdown`, `db_growth`에서 확인합니다. 현재 인덱스가 사용하는 미디어 JSON, 미참조 미디어 JSON, 기타 파일의 논리 크기를 집계합니다. 미참조 파일에는 복구용 기록이 포함될 수 있으므로 삭제 가능량은 DB Prune 계획에서 확인하세요.

한국 시간 기준 하루 첫 정상 집계값을 최대 31일간 보관합니다. 오늘·7일 전·30일 전의 첫 집계와 최근 용량의 차이를 표시하며 해당 날짜에 기록이 없으면 기준 기록 없음으로 표시합니다. 오늘 증가량이 100 MiB 이상이면서 10% 이상이면 급증 경고가 표시됩니다. 서버 시작과 웹 사용량 조회, CLI의 `storage-usage --refresh`가 기록을 갱신합니다.

작업별 실행 로그의 `db_json_write_delta_bytes`는 해당 작업에서 DB에 새로 쓰거나 교체한 JSON의 크기 차이를 바이트로 합산합니다. 별도 삭제나 SQLite·저널 등의 증감까지 포함한 전체 변화는 폴더 집계에서 확인하세요.

스캔·분류 변경·휴지통 복원 등으로 목록을 저장할 때 기존 미디어 JSON과 동일한 묶음은 재사용합니다. 변경 사항이 없는 재스캔에서는 기존 항목의 `last_seen_at`과 버전을 유지합니다. 최근 스캔 시각은 스캔 작업 기록에서 확인하세요.

전체 재집계는 대용량 디렉토리에서 시간이 걸릴 수 있습니다. 캐시는 `DB/storage-usage/cache.json`에 저장되며 백업과 같은 기록 잠금을 사용합니다. 일반 CLI 조회의 시작 안내·빠른 초기 집계는 메모리에서만 수행해 조회 명령 때문에 DB JSON을 변경하지 않습니다. CLI 캐시 저장은 `storage-usage --refresh`로 요청합니다. `/api/storage-usage`는 기존 로그인 정책으로 보호됩니다.

## DB 원본 경로 조회·이동/누락 감시

사진 DB의 `locations` 중 `role: source` 항목에는 소스 ID와 원본 `path`/`uri`가 저장됩니다. 사진 상세 창의 **원본 위치 확인**으로 DB 경로와 현재 접근 상태를 보고, **원본 폴더로 이동**으로 서버의 디렉토리 트리를 열 수 있습니다. 사용자 PC의 탐색기를 여는 기능은 아닙니다.

`python3 apps/photo/photo_browser/app.py`로 시작하면 브라우저를 열지 않아도 백그라운드에서 기본 **5초 간격**으로 등록된 로컬·마운트 소스의 원본 경로를 점검합니다. 웹 상단에 미해결 건수와 마지막 완료 시각을 표시하고, **원본 경로 점검** 탭에서 문제별 최초·최근 관측 시각과 반복 횟수를 확인합니다. 웹 상태는 2초 간격으로 갱신합니다. 파일 수·스토리지 응답 시간만큼 점검 시간이 추가되므로 운영체제 이벤트와 동시에 알리는 방식은 아닙니다. 연결이 끊긴 네트워크 파일시스템의 응답을 기다리면 더 늦어질 수 있습니다.

파일을 찾을 수 없음, 원본 루트 접근 불가, 권한 문제, 파일 크기·내용 변경 등을 구분합니다. 없어진 파일을 무조건 ‘이동’으로 판정하지 않으며 이동·삭제·장치 미연결 가능성을 안내합니다. 소스 루트가 연결되지 않은 동안에는 기존 개별 파일 문제가 해결됐다고 처리하지 않습니다. WebDAV·HTTP 원본은 이 파일시스템 경로 감시 대상에서 제외합니다.

발생·상태 변경·해결은 서버 실행 터미널(stderr)에 표시하고, 같은 미해결 문제가 계속되면 기본 **60초마다** 시각·경로·증상·경과 시간을 반복 기록합니다. 설정 예시는 다음과 같습니다.

```bash
python3 apps/photo/photo_browser/app.py --source-check-interval 5 --source-log-interval 60
# 자동 감시를 끄고 화면의 ‘지금 경로 점검’만 사용
python3 apps/photo/photo_browser/app.py --source-check-interval 0
```

`create_app()`만 사용하는 별도 WSGI 배포에서는 아래 CLI의 `source-health --watch`를 별도 프로세스로 실행하거나 `app.extensions['source_health'].running(...)` 컨텍스트를 서버 수명에 맞춰 관리하세요. 웹 화면에 자동 감시 실행 여부도 표시합니다.

영구 기록은 다음 경로에 저장되며 서버·CLI 재시작 후에도 유지됩니다.

| 경로 | 내용 |
| --- | --- |
| `DB/source-path-health/state.json` | 현재 미해결 문제, 최초·최근 관측 시각, 횟수 |
| `DB/source-path-health/summary.json` | 마지막 완료 시각과 미해결·해결/종료 건수 |
| `DB/source-path-health/events/YYYY-MM-DD.jsonl` | 한국 날짜별 발생·미해결 반복·해결 이벤트 |
| `DB/source-path-health/resolved/<issue_id>.json` | 해결 또는 DB 참조 정리로 종료된 문제의 개별 이력 |

원래 경로에 정상 파일이 돌아오거나 검증한 새 DB 경로가 확인되면 해결 리스트에 저장합니다. 항목 휴지통 처리·소스 해제·DB 참조 삭제 등으로 점검 대상에서 빠진 경우에는 **참조 정리로 종료**라고 구분하며 파일이 복구됐다고 표시하지 않습니다. 복구 기록과 로그는 DB 백업에 포함합니다. 백업 중에는 별도 잠금으로 점검 기록 쓰기를 잠시 미루므로 백업 도중 로그 변경 때문에 백업이 깨지지 않습니다. 일반 스캔 중에도 점검·기록할 수 있습니다.

### 이동 후보 검색과 검증 후 원본 경로 변경

미해결 항목의 **이동 파일 후보 찾기**는 같은 소스의 현재 등록 루트 안에서 크기·SHA-256이 같은 파일을 찾습니다. 한 번에 최대 20,000개·약 5초·10개 후보로 제한하며, 제한 도달 시 전체 검색이 아니라고 표시합니다. 장치의 블로킹 I/O 때문에 시간 제한보다 늦게 끝날 수 있습니다. 다른 디스크나 등록 범위 밖으로 이동한 파일은 자동으로 찾지 않습니다.

후보는 원본이 이동한 파일일 수도, 동일 내용의 다른 복사본일 수도 있습니다. 사용자가 경로를 선택하거나 직접 입력하고 **경로 검증·DB 반영**을 누르면 크기·SHA-256을 재검증한 뒤 해당 사진의 원본 위치만 수정합니다. 사진 ID·촬영 정보·태그와 관리 복사본은 유지하며 파일을 물리적으로 이동하지 않습니다. 잘못된 내용, 다른 소스 범위, DB·관리 복사본 경로는 거부합니다. 소스 폴더 전체가 이동했다면 먼저 기존 소스 ID의 루트 설정을 수정하고 파일별 경로를 검증하세요.

정기 점검은 정상 파일을 매번 모두 해시하지 않습니다. 크기·수정 시각·실행 중 관측한 파일 식별자 변경을 기준으로 필요할 때 해시합니다. 크기와 수정 시각까지 강제로 유지한 내용 변조의 완전한 검사는 기존 전체 무결성 비교 기능을 사용하세요.

### CLI에서 원본 위치와 경로 문제 확인

```bash
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db original-paths --media-id MEDIA_ID
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db source-health --check
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db source-health --watch --interval 5 --log-interval 60
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db source-health --resolved
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db source-path-find --issue-id ISSUE_ID
python3 apps/photo/photo_browser/cli.py --db /srv/photos/db source-path-repair --issue-id ISSUE_ID --path /srv/originals/new/photo.jpg
```

허용 범위를 제한했다면 CLI에도 서버와 같은 `--root`를 지정하세요. CLI는 서버가 없어도 동작하며 웹과 같은 DB의 미해결·해결 이력을 사용합니다. JSON 결과는 stdout, 반복 문제 안내는 stderr에 출력합니다. 단순 조회는 감시를 시작하지 않으며 `--check` 또는 `--watch`로 점검합니다.

## 기준 디렉토리와 하위 폴더별 소스 관리

실행할 때 `--directory`를 지정하는 것과 별개로, **소스·스캔·병합 → 기준 디렉토리의 하위 폴더를 소스로 관리**에서 서버의 기준 경로를 저장할 수 있습니다.

1. 기준 경로와 새 소스에 적용할 카테고리·소유자 ID를 입력하고 **기준 경로 저장 · 하위 폴더 등록**을 누릅니다.
2. 기준 경로 바로 아래의 각 폴더가 하나의 소스가 됩니다. 예를 들어 `/photos/inbox/가족`, `/photos/inbox/여행`은 소스 ID `가족`, `여행`으로 등록됩니다. 각 소스 안의 더 깊은 하위 폴더는 해당 소스의 스캔 범위에 포함됩니다.
3. **새 파일 스캔·병합**을 누르면 해당 기준 경로의 하위 소스들을 순서대로 증분 스캔한 뒤, 각 소스만 라이브러리 관리 디렉토리로 복사합니다. 다른 소스의 파일은 병합하지 않습니다. 작업 내역에서 진행 상황과 결과를 확인할 수 있습니다.
4. 사용자가 같은 폴더에 사진을 추가하면 같은 버튼을 다시 누르세요. 같은 경로의 기존 소스 ID와 분류·소유자·재귀 설정은 유지하며 새 파일을 반영합니다. 정상적인 기존 관리 파일은 증분 병합에서 재사용합니다. 새 하위 폴더도 실행 시 발견해 등록합니다. 자동 주기 실행은 하지 않습니다.

소스 ID의 공백·기호는 밑줄로 정리합니다. 같은 이름의 ID가 이미 다른 경로에 사용됐으면 경로 기반 구분자를 붙여 충돌을 피합니다. 이미 등록한 경로에 수동 ID가 있다면 폴더 이름으로 강제 변경하지 않고 기존 ID를 재사용합니다. 카테고리·소유자 입력값은 새로 등록되는 소스에만 적용합니다.

기준 경로 바로 안의 파일은 이 기능의 등록 대상이 아닙니다. 필요하면 기존 소스 등록 폼으로 기준 경로 자체를 별도 등록하세요. 숨김 폴더, 심볼릭 링크, DB·관리 디렉토리와 겹치는 폴더는 제외합니다. 하위 폴더가 잠시 없어져도 기존 소스 등록과 관리 사진을 자동 삭제하지 않습니다. 폴더의 이름·경로를 바꾸면 새 경로의 소스로 취급하며, 기존 기록은 남깁니다.

설정은 `config.json`의 `source_folder_roots`에 저장해 서버 재시작 후에도 사용할 수 있습니다. 이미 등록한 소스 목록은 기존 `sources`에 유지됩니다. **현재 파일 완료 후 중지**는 기존 중지 기능과 연결되며, 일부 소스가 완료된 뒤 중지할 수 있습니다. 다시 실행하면 증분 스캔·병합으로 이어서 반영합니다. 스캔 오류가 있는 소스는 병합하지 않고 오류를 표시하며, 공간 부족이면 배치를 중지합니다. 원본 파일은 삭제하지 않습니다.

## 원본·라이브러리 디렉토리 트리

상단의 **디렉토리 트리** 탭에서 다음 범위를 선택합니다.

- **원본 소스 폴더:** 등록한 로컬·마운트 소스 ID별로 실제 원본 디렉토리를 펼칩니다. 원본 디렉토리에 접근할 수 있어야 합니다.
- **라이브러리 관리 폴더:** 원본 연결과 독립적으로 관리 디렉토리의 카테고리·소유자·연도·월 구조를 펼칩니다.

폴더 이름을 누르면 바로 아래 하위 폴더와 그 폴더 안의 사진·동영상을 보여줍니다. 이미지를 누르면 확대해서 보고 다운로드할 수 있습니다. 이 화면은 실제 디렉토리 탐색이므로 원본에 새로 넣은 사진은 스캔 전에도 보일 수 있습니다. 라이브러리 검색에 등록·복사하려면 **새 파일 스캔·병합**을 실행하세요.

트리는 펼친 폴더만 읽고, 하위 폴더와 사진 목록을 각각 100개 단위로 추가 표시합니다. 숨김 경로·링크·DB와 관리 휴지통은 탐색하지 않습니다. 등록한 소스나 관리 루트 밖의 경로로 이동할 수 없으며 기존 로그인 정책이 적용됩니다. WebDAV·HTTP JSON 소스는 이 로컬 디렉토리 트리에서 제외합니다. 외부에서 파일을 추가하거나 병합한 뒤에는 **트리 새로고침**을 누르세요.

주요 API:

| API | 기능 |
| --- | --- |
| `GET /api/source-folders` | 저장한 기준 디렉토리와 등록된 하위 소스 조회 |
| `POST /api/source-folders` | `root`, `category`, `owner_id`로 기준 경로 저장·하위 소스 등록 |
| `POST /api/source-folders/sync` | `root` 범위의 수동 증분 스캔·병합 작업 시작 |
| `GET /api/directory-tree/roots` | 등록된 로컬 소스와 관리 트리 루트 조회 |
| `GET /api/directory-tree` | `scope`, `source_id`, `path`, `kind`, `offset`으로 한 단계 목록 조회 |
| `GET /api/directory-tree/media` | 선택 범위 안의 미디어 보기·다운로드 |

## 실행 버전 확인

웹페이지 맨 위(로그인 화면·라이브러리·작업 내역)에 버전 번호, 버전 기준일과 Git 커밋·커밋 시각을 표시합니다. 현재 버전은 `2026.11.11.1`이며 기준일은 빌드 시각이 아닌 해당 버전을 정한 날짜입니다. Git이 없는 배포 폴더에서도 버전과 기준일은 표시됩니다. 추적 중인 Photo Browser 파일에 수정이 있으면 미커밋 변경 표시를 추가합니다.

웹서버와 CLI는 시작 시 버전을 터미널에 출력하고, 실행 중에는 기본 30분마다 한국 시각과 함께 다시 출력합니다. 표시 정보는 시작 시 고정되므로 실행 중 `git pull`을 해도 새 코드를 실행 중인 것으로 표시하지 않습니다. 업데이트 후 서버를 재시작하세요. CLI의 안내는 stderr에 출력해 stdout의 JSON을 그대로 사용할 수 있습니다.

```bash
python3 apps/photo/photo_browser/app.py --version
python3 apps/photo/photo_browser/cli.py --version
# 10분마다 재출력 (기본 1800초, 0이면 시작 시에만 출력)
python3 apps/photo/photo_browser/app.py --version-log-interval 600
python3 apps/photo/photo_browser/cli.py --version-log-interval 600 merge-status --watch
```

다음 배포 버전을 만들 때 `version_info.py`의 `VERSION`과 `RELEASE_DATE`를 함께 갱신하세요. 같은 버전 내 코드 차이는 Git 커밋으로 구분합니다.

## managed 파일의 카테고리 통합

**카테고리 통합** 탭은 source 원본 대신 **이미 병합된 managed 파일**만 읽어 카테고리와 실제 저장 경로를 함께 통합합니다. 원본 서버·NAS가 오프라인이거나 ZIP 백업을 새 서버로 복원한 경우에도 검증 가능한 managed 복사본이 있으면 사용할 수 있습니다. source를 다시 등록하거나 managed를 원본 소스로 스캔할 필요가 없습니다.

사용 순서:

1. **카테고리 통합** 탭에서 **소스 ID · 카테고리 · 사용자(소유자 ID)** 필터로 범위를 좁힌 뒤 조합별 파일 수를 확인하고 통합할 조합들을 체크합니다. 필터 변경 시 체크 선택과 기존 미리보기를 초기화합니다. 같은 카테고리여도 특정 소스·소유자만 선택할 수 있습니다. 사용자 구분은 사람 태그가 아닌 소유자 ID 기준입니다. 한 카테고리의 이름/위치 변경도 가능합니다.

2. 통합 대상 카테고리 ID를 입력합니다. 예: `family_A`, `family_B` → `family`. 기존 카테고리로도 합칠 수 있으며 대상 카테고리를 함께 체크해도 대상 자체는 변경 대상에서 제외합니다.
3. **통합 미리보기**로 사진 수, 복사 없는 경로 전환 예상 수, 신규 복사 파일 수·예상 용량, 입력 managed와 새 출력 경로를 확인합니다. 관리 복사본이 없는 활성 사진이 하나라도 있으면 미리보기를 거부합니다. 미리보기는 사진이나 DB 분류를 바꾸지 않지만 실행 계획 JSON은 저장합니다.
4. **미리본 통합 실행**으로 파일 내용을 SHA-256 검증하고 새 경로를 연결한 뒤 DB의 카테고리와 managed 위치를 갱신합니다. 같은 파일시스템의 독립된 관리 파일은 하드 링크를 사용해 사진·동영상 내용을 다시 복사하지 않습니다. 다른 파일시스템, 링크 미지원 저장소, 다른 항목이나 원본이 참조하는 공유 경로는 검증 후 복사합니다.
5. 라이브러리 탭에서 새 카테고리를 선택해 확인합니다. **통합 기록 · 복구**에서 JSON 기록, 이어하기, 되돌리기를 사용할 수 있습니다.

선택한 조합들은 OR 조건으로 합치고, 각 조합 안의 소스·카테고리·소유자는 모두 일치해야 합니다. 여러 소스에 연결된 동일 DB 항목은 한 번만 처리하며 그 항목의 카테고리가 함께 바뀝니다. 소스 연결이 없는 복원 항목도 별도 조합으로 표시합니다. 선택 범위는 통합 기록의 `source_selections`에 저장되며 실제 실행·이어하기에서도 유지됩니다. 기존 카테고리 전체 선택 API와 이전 통합 기록도 지원합니다.

출력 구조는 `managed_root/통합카테고리/기존소유자/연도/월/파일명`입니다. media_id, 태그·이벤트·사람, 소유자, 촬영 정보·날짜, 원본 source 위치는 유지합니다. 파일 내용과 수정 시각도 보존합니다. 기존 source 설정의 카테고리는 수정하지 않으므로 이후 **소스의 기존 사진에 카테고리·소유자 적용**을 실행하면 해당 설정으로 분류가 다시 바뀔 수 있습니다.

같은 저장 경로의 SHA-256이 같으면 기존 파일을 재사용하고, 내용이 다르면 `_중복`, `_중복_2` 등으로 구분합니다. 대상 내용이 미리보기 이후 바뀌면 실행 시 충돌 이름을 다시 결정하며 실제 결과는 기록에 남습니다. 사진 목록·태그·분류·위치가 미리보기 이후 바뀌면 기존 계획을 거부하고 새 미리보기를 요구합니다.

**새 경로 연결(필요 시 복사)·검증 → 전체 대상의 DB 반영 → 이전 관리 경로 보관** 순서입니다. 중간에 중단돼도 기존 DB 경로가 유효하도록 DB 반영 전에는 이전 경로를 유지합니다. 이전 관리 파일은 다음 경로로 보관하며 자동 영구 삭제하지 않습니다.

```text
managed_root/.trash/category-merges/<operation_id>/<이전 상대 경로>
```

일반 사진 휴지통 목록과는 별도인 통합 복구 보관함입니다. 다른 사진 항목이나 원본 위치가 같은 파일을 참조하면 그 파일은 이전 위치에 남깁니다. 디렉토리 전체를 통째로 옮기지 않으며 DB에 등록되지 않은 추가 파일·빈 폴더는 건드리지 않습니다. 기존 카테고리의 빈 디렉토리는 남을 수 있습니다.

**같은 파일시스템에서 링크가 가능하면 파일 용량만큼의 추가 공간을 쓰지 않습니다.** 새 경로와 복구 보관 경로는 같은 파일 내용을 공유하며, 사진 파일 내용의 독립 백업은 아닙니다. 따라서 외부 프로그램이 파일을 제자리에서 덮어쓰면 연결된 보관 파일 내용도 함께 바뀝니다. 내용 변경은 검증 시 감지하며 카테고리 되돌리기가 파일 편집까지 복원하지는 않습니다. 별도 백업을 유지하세요. 미리보기의 경로 전환 수는 파일시스템 기준 예상치이며 실제 링크를 지원하지 않으면 복사로 전환되어 추가 공간이 필요합니다. 복사·DB 예상 증가량과 `scan_min_free_mb`를 고려해 시작 전 공간을 검사하고, 실제 복사 중에도 여유 공간을 확인합니다. 링크 방식도 SHA-256 검증을 위해 파일을 읽으므로 소요 시간이 0이 되지는 않습니다.

실행 중 **중지하고 저장**은 현재 파일 작업을 마치고 다음 안전 지점에서 중지합니다. DB 반영 전 중지하면 기존 분류·위치를 유지하고, 반영 후 보관 단계에서 중지하면 새 분류·위치를 유지합니다. 완료된 복사본은 남겨 이어하기에서 재사용합니다. 중지 후 **통합 이어하기**로 같은 기록을 재실행하세요. 미리보기와 되돌리기는 별도 중지 버튼을 제공하지 않습니다.

실행 기록은 `db/category_merges/<operation_id>.json`, 파일별 복구 저널은 같은 이름의 `.jsonl`에 저장합니다. 복사·DB 반영·보관 단계와 이전/이후 항목, 실제 출력·보관 경로, 오류를 기록합니다. 진행률의 파일 처리 수는 복사 대상 기준이며 100% 이후에도 DB 반영·이전 파일 보관이 진행될 수 있습니다. `완료` 상태를 확인하세요. 서버 재시작 시 실행 중 작업은 interrupted로 표시하며 이 탭의 기록에서 이어하기 또는 되돌리기를 선택합니다.

**통합 되돌리기**는 보관한 파일을 이전 위치로 복원한 뒤 DB 분류·위치를 이전 상태로 되돌립니다. 이번 작업이 새로 만든 대상 파일은 다른 참조가 없을 때 `.trash/category-merges/<operation_id>/undo/` 아래에 보관합니다. 기존부터 존재해 재사용한 파일은 제거하지 않습니다. 이후 사진을 수정하거나 다른 통합을 적용했으면 자동 되돌리기가 변경을 덮어쓰지 않도록 거부합니다. 되돌리기 중 오류도 기록을 보존하며 같은 되돌리기를 다시 요청해 복구할 수 있습니다.

파일시스템 변경과 JSON DB 교체는 하나의 트랜잭션이 아니므로 단계별 저널로 복구합니다. 복사 실패 시 원본·기존 관리 파일을 유지하고, DB 반영 후 실패하면 새 복사본을 통해 사진을 계속 열 수 있습니다. 프로세스가 새 복사본 게시 직후 저널 기록 전에 강제 종료되면 관리 폴더에 미참조 복사본이 남을 수 있습니다. 소유 여부가 불확실한 파일은 자동 삭제하지 않습니다. 오류 기록과 파일 상태를 점검하세요.

DB 전체와 managed 전체를 백업하면 이 기록과 복구 보관함도 포함합니다. 새 경로 복원 후에도 원본 없이 통합/되돌리기를 할 수 있으며 기존 백업의 경로 변환을 적용합니다. 보관함을 수동 삭제하면 되돌리기가 불가능할 수 있으므로 복구 필요 여부를 확인하세요.

주요 API(변경 요청에는 기존 인증·Origin 검사와 `X-Photo-Browser: 1` 적용):

| API | 기능 |
| --- | --- |
| `GET /api/category-merges/categories` | `items`: 활성 카테고리와 사진 수, `groups`: 소스·카테고리·소유자 조합별 사진 수 |
| `POST /api/category-merges/preview` | `{"selections":[{"source_id":"nas","category":"family_A","owner_id":"alice"}],"target_category":"family"}`로 선택 조합 미리보기. 기존 `categories` 목록 방식도 지원 |
| `GET /api/category-merges` | 통합 기록 요약 |
| `GET /api/category-merges/<operation_id>` | 이전/이후 DB 항목·경로·보관 목록을 포함한 JSON 기록 |
| `POST /api/category-merges/<operation_id>/run` | 계획 실행·이어하기 |
| `POST /api/category-merges/<operation_id>/undo` | 되돌리기·되돌리기 복구 재시도 |
| `POST /api/jobs/<job_id>/stop` | 카테고리 통합 실행 중지 요청 |

미리보기·실행·되돌리기 응답은 HTTP 202의 `job_id`를 반환하고 기존 작업 조회 API로 확인합니다. 카테고리 통합과 기존 스캔·병합·다른 파일 작업은 동시에 시작하지 않도록 작업 실행을 제한합니다.


### 워크플로 카드의 DB 전체 용량

상단 **DB 구성·반영** 카드에 DB 디렉토리 전체 용량과 파일 수를 표시합니다. 현재 index가 참조하는 JSON뿐 아니라 이전 JSON 세대, 캐시, 다운로드 ZIP, 작업 기록, 임시 파일 등 DB 아래의 모든 일반 파일을 포함합니다. managed 사진 디렉토리는 포함하지 않습니다. 파일 크기 합계이므로 파일시스템의 실제 할당 용량과는 다를 수 있으며 하드 링크가 여러 경로에 있으면 각 파일 경로의 크기를 합산합니다.

큰 DB의 전체 탐색이 2초마다 실행되지 않도록 백그라운드에서 약 30초 간격으로 집계하고 캐시합니다. 첫 조회에는 `집계 중`, 갱신 중에는 이전 값과 `갱신 중`을 표시합니다. 워크플로 새로고침 버튼은 용량 재집계를 요청하며 완료 결과는 다음 상태 조회에 반영됩니다. 링크·Windows junction·읽지 못한 항목은 제외하고 일부 제외 또는 조회 실패를 표시합니다. 크기 영역에 마우스를 올리면 집계 기준과 마지막 집계 시각을 확인할 수 있습니다. 실행 중 파일이 생성·삭제되면 순간적인 크기는 달라질 수 있습니다. 용량 집계 상태는 DB 발행 완료 여부나 단계 진행률을 변경하지 않습니다.


## 선택 소스만 병합하기

새 소스를 추가한 뒤 **스캔 / JSON 생성**을 실행하고, 해당 소스 행의 **이 소스 병합 미리보기 / 이 소스 병합 실행**을 사용하면 그 소스의 스캔된 활성 미디어만 병합합니다. 월별 병합 영역의 **병합 대상 소스**에서도 선택할 수 있습니다. 첫 화면에서는 마지막으로 등록된 소스를 선택하며, 소스 설정 불러오기·디렉토리 Update·스캔 실행 시에도 해당 소스를 병합 대상으로 선택합니다. 이후 새로고침에서는 현재 선택을 유지합니다.

예를 들어 앞의 두 소스에 82,070개와 36,008개가 있고 세 번째 소스에 5,000개가 있다면 세 번째 소스 병합의 대상 수는 5,000개입니다. **전체 소스 (기존 소스 포함)**를 명시적으로 선택했을 때만 전체 활성 미디어가 대상입니다. 기존 파일은 빠른 재사용 검사를 적용할 수 있지만 대상 수에는 포함됩니다.

소스 등록은 파일 스캔을 대신하지 않습니다. 소스별 현황의 활성 항목이 0개라면 먼저 해당 소스의 스캔·JSON 발행을 완료하세요. 선택 소스의 활성 파일이 없으면 오류로 안내하며 **전체 소스로 자동 전환하지 않습니다.**

선택 범위는 용량 확인·파일 비교·복사·미리보기·처리 개수·예상 시간에 적용합니다. 다른 소스의 DB 항목과 관리 복사본은 유지합니다. 단, 같은 관리 출력 경로에 기존 파일이 있으면 다른 소스가 만든 파일도 내용 비교하여 재사용하거나 충돌 이름을 결정할 수 있습니다. DB 전체를 일관되게 보존하기 위한 메타데이터 읽기와 DB 증가 용량 계산은 여전히 필요합니다.

병합 전후 **보고서용 관리 디렉토리 집계**는 관리 루트 전체를 조사하는 별도 단계입니다. 이 단계의 집계 파일 수는 선택 소스의 복사 대상 수와 다릅니다. 보고서에는 병합 범위와 선택 소스의 처리 결과를 기록하되 관리 루트의 전후 스냅샷은 전체를 유지합니다.

작업 카드와 API 결과에 소스 범위를 표시하고, 체크포인트에는 `scope`와 `scope_source_id`를 저장합니다. **이어하기는 처음 실행한 소스와 대상 ID 목록을 유지**하며 현재 화면의 선택으로 범위를 바꾸지 않습니다. 이전 버전의 전체 병합 작업도 이어하면 기존 전체 범위를 유지합니다. 기존 전체 작업을 세 번째 소스 전용으로 바꾸려면 중지하고 저장한 뒤 새 소스 병합을 시작하세요.

```json
{"source_id":"photo_sonno","preview":false}
```

위 본문을 `POST /api/merge`에 전송하면 해당 소스만 실행합니다. `source_id`를 생략하면 기존 API의 전체 범위를 유지합니다. `ids`와 소스를 함께 지정하면 두 범위의 교집합을 처리합니다. CLI도 지원합니다.

```bash
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data merge --source-id photo_sonno --preview
python3 apps/photo/photo_browser/cli.py --db /data/photo_db --root /data merge --source-id photo_sonno
```

## 소스·카테고리별 사진 비교

**소스 사진 비교** 탭에서 A와 B의 소스 ID, 카테고리(또는 전체 카테고리)를 각각 선택하고 **선택 범위 비교**를 실행합니다. 예를 들어 `134server / photo_box`와 `bigsoft / photo_box`를 비교할 수 있습니다. 현재 설정에서 해제됐어도 DB에 남아 있는 소스는 `(DB 기록)`으로 표시합니다.

비교는 현재 DB의 활성 항목에 저장된 **SHA-256과 파일 크기**를 사용하며 실제 사진을 열거나 해시를 재계산하지 않습니다. 누락으로 표시된 원본도 포함하고 비활성·휴지통 항목은 제외합니다. 동일 해시·크기는 동일 바이너리 기준이며 리사이즈·편집된 유사 사진은 별개입니다. 원본 서버에 연결할 수 없어도 비교할 수 있지만 현재 디스크의 실재 여부·내용을 검증하는 기능은 아닙니다.

- 동일 내용, A에만 있는 내용, B에만 있는 내용, 유효한 해시가 없는 항목을 구분합니다.
- 내용 집합이 같은지와 내용별 등록 개수까지 같은지를 별도로 판정합니다. 대상이 비어 있거나 해시가 부족하면 전체 동일로 판정하지 않습니다.
- 공통 원본 경로, 공통 관리 경로, 동일 DB 항목 ID, 누락 표시 원본 항목 수를 집계합니다. 경로는 기존 현황과 동일하게 URI/경로 기준으로 중복 제거합니다.
- 같은 원본 경로에 서로 다른 해시·크기가 기록된 경우 별도 집계합니다. 경로가 같다는 사실만으로 같은 사진이라고 판정하지 않습니다.
- 결과 표에서 파일명을 펼치면 원본 경로·상태, 관리 경로, 소유자, DB 항목 ID를 확인할 수 있습니다. SHA-256·크기별 내용 그룹을 100개씩 표시하며 그룹당 각 측의 처음 20개 항목을 보여줍니다. 전체 항목은 JSON 다운로드에서 확인합니다.

비교는 기존 단일 백그라운드 작업 큐에서 실행하므로 스캔·병합이 실행 중이면 그 뒤에서 대기합니다. 비교 중 원본이나 카탈로그를 수정하지 않으며 결과만 `db/source_comparisons/<comparison_id>.json`에 저장합니다. 조회 조건 변경 시 기존 결과 화면을 숨기고 새 비교를 요구합니다. 서버 재시작으로 중단된 비교는 다시 실행하세요. API로 저장된 결과를 다시 조회·다운로드할 수 있습니다.

| API | 기능 |
|---|---|
| `POST /api/source-comparisons` | `{"left":{"source_id":"134server","category":"photo_box"},"right":{"source_id":"bigsoft","category":"photo_box"}}`로 비교 작업 시작. 카테고리 `null`은 해당 소스 전체. 기존 인증·Origin 검사 및 `X-Photo-Browser: 1` 적용 |
| `GET /api/jobs/<job_id>` | 비교 대기·진행·완료 상태와 결과 ID 조회 |
| `GET /api/source-comparisons/<comparison_id>?status=all&offset=0&limit=100` | 결과 요약과 페이지 조회. 구분: `all`, `same`, `left_only`, `right_only`, `unknown`, `conflict` |
| `GET /api/source-comparisons/<comparison_id>/download` | 표시 제한 없는 전체 비교 JSON 다운로드 |

## 소스·카테고리 범위의 중복 DB 항목 정리

**소스 사진 비교** 탭 아래의 **선택 범위의 중복 DB 항목 정리**를 사용합니다. 기존 **중복 소스 찾기 → 소스 해제·관리 복사본 삭제**와 달리 소스 등록이나 사진 파일을 삭제하지 않습니다.

1. **정리할 범위**에서 `134server / photo_box`를 선택합니다.
2. **유지할 범위**에서 `bigsoft / photo_box`를 선택합니다.
3. **DB 정리 미리보기**로 대상 수, 제외 사유, 정리·유지 DB 항목 ID, SHA-256, 원본·관리 경로를 확인합니다. 미리보기는 카탈로그를 변경하지 않습니다.
4. **미리본 중복 DB 항목 정리 실행**을 누르고 확인합니다. 같은 DB 해시·크기의 별도 항목만 비활성 보관합니다. `134server / family`, 유지측 항목 및 원본·관리 파일은 그대로 유지됩니다.
5. **DB 정리 기록 · 되돌리기**에서 대상 확인 또는 **DB 정리 되돌리기**를 실행합니다.

소스 ID와 특정 카테고리를 모두 선택해야 하며 전체 카테고리 정리는 허용하지 않습니다. 활성 항목 중 유효한 SHA-256·크기가 유지측 항목과 같은 경우만 처리합니다. 실제 파일을 읽어 재검증하지 않으며, 누락 표시 원본도 DB 비교에 포함합니다. 유지측에 없는 내용, 해시 정보 부족 항목, 양쪽 공통 DB ID, 여러 소스 연결 항목은 제외합니다.

정리측의 `lifecycle.status`를 `duplicate_archived`로 바꾸고 `duplicate_of`, `cleanup_id`, 보관 시각을 남깁니다. 활성 현황·라이브러리·일반 병합 대상에서는 제외되며 비활성 항목 수에는 포함됩니다. 태그·이벤트·소유자와 경로는 복구용으로 보존하고, 유지측 메타데이터로 자동 병합하지 않습니다. 파일 공간이나 전체 JSON 레코드 수를 줄이는 기능은 아닙니다. 원래 레코드를 유지하므로 같은 소스를 재스캔해도 자동으로 활성 복원하지 않습니다.

미리보기 후 정리·유지 범위의 DB가 바뀌면 실행을 거부하고 새 미리보기를 요구합니다. 정리 후 대상 항목이 편집·재스캔되어 달라지면 기존 기록으로 덮어쓰지 않도록 되돌리기를 거부합니다. 다른 카테고리에 대한 변경은 유지됩니다.

기록은 `db/duplicate_cleanups/<operation_id>.json`에 저장합니다. 변경 전·후 스냅샷을 DB 반영 전에 저장하고 기존 원자적 카탈로그 발행 방식으로 반영합니다. 서버 중단 시 기록의 **미리본 DB 정리 실행 / 복구** 또는 **DB 정리 되돌리기**로 재요청합니다. DB가 변경 전인지 변경 후인지 검사하여 중복 적용하지 않습니다. 정리 작업과 다른 서버 파일 작업은 동시에 시작할 수 없습니다.

선택 목록은 `GET /api/source-comparisons/options` 전용 API로 페이지 초기 진입부터 불러오며 DB에만 남은 소스도 표시합니다. 소스별 카테고리를 연동하고 조회 실패를 화면에 표시합니다. **선택 목록 새로고침**으로 재시도할 수 있고, UI·스타일에 캐시 버전을 적용합니다.

| API | 기능 |
|---|---|
| `GET /api/source-comparisons/options` | 소스·카테고리 선택 목록 |
| `POST /api/duplicate-db-cleanups/preview` | `{"remove":{"source_id":"134server","category":"photo_box"},"keep":{"source_id":"bigsoft","category":"photo_box"}}`로 미리보기 시작 |
| `GET /api/duplicate-db-cleanups` | 정리·되돌리기 기록 목록 |
| `GET /api/duplicate-db-cleanups/<operation_id>?offset=0` | 기록 및 100개씩 대상 항목 조회 |
| `POST /api/duplicate-db-cleanups/<operation_id>/run` | 미리본 DB 정리 실행 또는 중단된 반영 확인·완료 |
| `POST /api/duplicate-db-cleanups/<operation_id>/undo` | 변경 전 항목 복원 또는 중단된 복구 완료 |

변경 API에는 기존 인증·Origin 검사 및 `X-Photo-Browser: 1`이 적용됩니다. 시작 응답의 `job_id`로 작업 조회 API에서 완료 여부를 확인합니다. 파일 영구 삭제 API는 사용하지 않습니다.

DB 정리 미리보기·완료·되돌리기 및 기록의 대상 확인 화면에는 **DB 정리 정보 요약** 박스를 표시합니다. 왼쪽에는 유지측 항목 수, 정리측에서 활성 상태로 남는 수, 정리하지 않는 사유, 같은 소스의 다른 카테고리별 보존 항목 수를 표시합니다. 오른쪽에는 활성 목록에서 제외되어 비활성 보관되는 중복 항목 수, 보존 메타데이터, `duplicate_cleanups/<operation_id>.json` 복구 기록 경로와 되돌리기 방법을 표시합니다. 수치는 미리보기 시점 기준이며, 실제 사진 파일을 백업·이동·삭제하는 기능과 구분해 안내합니다. 이전 기록에 다른 카테고리 집계가 없으면 해당 상세 수치는 표시하지 않습니다.

## managed 파일 전용 탭

상단의 **managed 파일** 탭은 현재 관리 디렉토리에 `role=managed`, `status=available`로 등록된 로컬 복사본이 있는 활성 DB 항목만 표시합니다. 일반 라이브러리와 검색·태그·이벤트·날짜·분류·소유자 필터, 페이지 이동, 선택·다운로드·분류 편집 화면을 공유합니다. 탭 전환 시 선택 항목은 초기화됩니다. 직접 열려면 `/?panel=managed`를 사용할 수 있습니다.

관리 디렉토리 밖의 과거 경로, `.trash` 아래 경로, 비활성 DB 항목과 stale 관리 위치는 제외합니다. DB 기준 조회이므로 디스크에 등록되지 않은 추가 파일을 자동 검색하지 않으며, 공유 관리 파일을 참조하는 별도 DB 항목은 각각 표시될 수 있습니다. 현재 관리 루트를 화면에 표시합니다.

이 탭의 썸네일·상세 이미지/동영상·개별 다운로드에는 `managed_only=1`을 적용하고 ZIP 다운로드 요청에는 `managed_only: true`를 전달합니다. 관리 복사본이 없거나 실제 파일이 사라졌으면 오류로 처리하며 원본 파일로 대체하지 않습니다. 원본만 있는 항목을 보려면 일반 **라이브러리** 탭을 사용하세요.

| API | 기능 |
|---|---|
| `GET /api/library?managed_only=1` | 검색·날짜·페이지 계산 전에 관리 복사본이 있는 활성 항목으로 제한 |
| `GET /api/library/<media_id>/file?managed_only=1` | 관리 복사본만 표시. 없으면 404 |
| `GET /api/library/<media_id>/file?managed_only=1&download=1` | 관리 복사본만 개별 다운로드 |
| `POST /api/downloads` | `{"ids":["..."],"managed_only":true}`로 관리 복사본만 ZIP 준비. 조건에 맞지 않는 선택은 거부 |

사진 팝업에서는 **← 이전 / 다음 →** 버튼 또는 키보드 **← / →**로 현재 검색·정렬 순서의 사진·동영상을 이동하고 **ESC**로 닫습니다. 라이브러리·managed 팝업은 100개 페이지 경계를 넘으면 같은 필터로 인접 목록을 추가 조회하며, 전체 검색 결과의 첫 항목과 마지막 항목에서는 이동 버튼을 비활성화합니다. managed 전용 조건과 태그·DB 정보 표시 상태도 유지합니다. 기존 폴더 탐색 팝업은 불러온 필터 결과 안에서 순환합니다. 동영상 컨트롤이나 입력 요소에 포커스가 있을 때는 좌우 키를 가로채지 않습니다. 팝업을 닫으면 미디어를 해제하며 늦게 도착한 목록 응답으로 다시 열리지 않습니다.

## 웹페이지에서 실행 명령 그대로 서버 재시작

상단 버전 정보 옆의 **웹서버 재시작** 버튼을 누르고 확인하면, Python 실행 파일·인터프리터 옵션·명령행 인자·작업 디렉토리·초기 환경변수를 유지하여 다시 실행합니다. 예를 들어 `python3 -u apps/photo/photo_browser/app.py --host 0.0.0.0 --port 7081 --root /data --db /data/db --directory /data/photos`로 시작했다면 같은 옵션으로 재실행합니다. 브라우저에서 실행할 명령을 입력받거나 셸로 실행하지 않습니다.

- 직접 `python app.py ...`로 실행한 서버에서 지원합니다. 외부 WSGI/Gunicorn 등으로 `create_app()`을 실행한 경우에는 버튼을 비활성화하고 서비스 관리자를 사용하도록 안내합니다.
- 로그인·Origin·`X-Photo-Browser: 1` 검사를 적용하고, 다른 접속자도 영향을 받으므로 확인 창을 표시합니다.
- 자동 이어서 검사가 켜진 유사 사진 검색 중에는 **웹서버 재시작**을 사용할 수 있습니다. 서버는 검사 내용을 저장한 뒤 재시작하고 같은 소스 조합으로 자동 재개합니다. 다른 대기·실행·중지 처리 중 작업이 있으면 HTTP 409로 거부합니다. 해당 작업의 완료를 기다리거나 **중지하고 저장 → 중지됨 확인 → 서버 재시작** 순서로 진행하세요.
- 접수 후 새 변경 요청을 차단하고 기존 HTTP 요청(업로드·다운로드 포함)을 정리한 뒤 수명주기 컨텍스트를 종료합니다. Nominatim Docker를 함께 관리했다면 기존 종료 절차 후 같은 옵션으로 다시 시작합니다.
- DB·managed 파일은 초기화하지 않습니다. 여러 `--directory` 등록 등 원래 시작 시 동작도 다시 실행됩니다. 프론트엔드에서 바꾼 DB 설정과 최초 명령행 옵션이 다르면 재시작 때 명령행 옵션의 시작 동작이 다시 적용될 수 있습니다.
- 모든 접속자의 연결이 잠시 끊어집니다. 요청한 페이지는 새 서버의 인스턴스 ID를 확인하면 같은 URL로 자동 새로고침합니다. 최대 5분간 재연결을 시도하며 시작 작업이 오래 걸리거나 실패하면 서버 로그를 확인하고 새로고침하세요.

`GET /api/server-lifecycle`은 지원 여부·재시작 대기 여부·인스턴스 ID를 반환합니다. `POST /api/server-restart`는 서버에 보존된 명령만 사용하며 접수 시 HTTP 202를 반환합니다. 전체 명령행·환경변수 값은 API에 노출하지 않습니다. 버튼을 사용하려면 이 버전으로 한 번 서버를 수동 재실행해야 합니다.

## CLI: DB 내부 JSON 내용·분류별 용량 진단 (읽기 전용)

DB 파일의 중복 용량을 확인하고 과거 JSON을 제거하는 작업의 실행 로그는 [로그 확인 방법 → DB prune](#db-prune-logs)을 참고하세요.

현재 사진 수와 JSON 용량만 확인하려면 `db-photo-summary`를 실행합니다.

```bash
python3 apps/photo/photo_browser/cli.py --db "$DB" db-photo-summary
```

현재 `index.json`이 가리키는 청크만 읽습니다. 활성 사진은 고유 `media_id` 기준으로 집계합니다. 활성 사진이 하나 이상 담긴 청크의 수와 용량을 표시하고, 동영상 전용 청크를 포함한 전체 현재 청크 집계도 함께 표시합니다. 사진과 동영상이 같은 청크에 있으면 파일 전체 크기를 계산합니다. 누락된 청크가 있거나 집계 중 인덱스가 바뀌면 오류를 표시합니다.

운영 서버에서 `db-audit`를 실행하면 현재 참조 청크와 미참조 미디어 JSON, 중복 정보, 스캔 저널, 병합 보고서, 복구 기록, 원격 캐시, 다운로드 ZIP, AI 결과, 기타 파일을 분류하여 파일 수·JSON 수·논리 용량·할당량·비율과 큰 파일 목록을 출력합니다. 기존 `storage-usage`는 DB·원본·관리 루트 전체의 용량을 비교하고, `db-audit`는 **DB 내부에서 무엇이 큰지** 분석합니다.

```bash
# DB 내부 전체 집계 + 현재 JSON의 사진·동영상/활성·비활성 항목 요약
python3 apps/photo/photo_browser/cli.py --db /home/tinyos/devel/BerePi/apps/photo/photo_browser/db db-audit

# 현재 청크 내용 요약은 생략하고 파일 크기만 집계, 큰 파일 30개 표시
python3 apps/photo/photo_browser/cli.py --db /data/photo_db db-audit --sizes-only --top 30

# 결과를 JSON 보고서로 저장: 보고서 파일은 DB 밖에 두는 것을 권장
python3 apps/photo/photo_browser/cli.py --db /data/photo_db db-audit --format json > db-audit-report.json

# 10만 파일까지만 시험 집계: 전체 용량으로 해석하면 안 됨
python3 apps/photo/photo_browser/cli.py --db /data/photo_db db-audit --sizes-only --max-files 100000

# 현재 인덱스 내용 미리보기: 배열당 처음 5개 표시
python3 apps/photo/photo_browser/cli.py --db /data/photo_db db-show --file index.json --limit 5

# index.json에서 확인한 현재 청크의 사진 정보 보기 (경로는 실제 값으로 교체)
python3 apps/photo/photo_browser/cli.py --db /data/photo_db db-show --file media/family/tinyos/2024/01/media_ID_000001.json --limit 3
```

대용량 동작과 결과 해석:

- 과거 JSON 수백만 개는 내용을 열지 않고 파일 메타데이터만 읽습니다. 기본 내용 요약은 현재 `index.json`이 참조하는 청크만 읽어 전체 DB 기록 수, 고유 media_id 수, 사진·동영상 수, 활성·비활성 수, 활성 소스·카테고리별 개수를 집계합니다. 물리적인 원본 사진을 다시 세거나 해시를 계산하지 않습니다.
- 진행 상황은 기본 5초 간격으로 stderr에 표시합니다(`--progress-interval`). 사전 전체 개수 집계로 디렉토리를 두 번 읽지 않으며, 전체 파일 수는 종료 후 확정합니다. Ctrl+C를 누르면 집계한 부분까지 출력하고 종료 코드 130을 반환합니다. 재실행은 처음부터 집계하며 이어하기는 지원하지 않습니다.
- 파일 목록 전체를 메모리에 보관하지 않고 디렉토리 단위로 순회하며 큰 파일 목록은 `--top` 개수로 제한합니다. 심볼릭 링크·정션은 따라가지 않습니다. 용량은 경로별 합계이므로 하드링크를 중복 계산할 수 있고, `st_blocks` 미지원 환경의 할당량은 논리 용량으로 추정합니다.
- 현재/미참조 구분은 파일명이나 날짜가 아닌 **시작 시점 index.json의 실제 참조 경로** 기준입니다. 부분 갱신에서는 오래된 식별자의 파일도 현재 청크일 수 있습니다. 미참조는 삭제 허가 판정이 아니며, 이 명령은 파일 삭제·정리·DB 마이그레이션·캐시 기록을 수행하지 않습니다.
- 인덱스를 읽지 못하면 미디어 파일을 ‘확인 불가’로 분류합니다. 집계 중 인덱스 변경, 참조 파일 누락, 읽기 오류, `--max-files` 제한 등은 부분 결과로 표시하고 종료 코드 2를 반환합니다. 정상 집계는 0, 요청·파일 형식 오류는 1입니다. 오류 상세는 최대 20개만 표시합니다. 정확한 비교가 필요하면 스캔·병합이 멈춘 상태에서 실행하세요.
- 현재 인덱스·청크 하나당 읽기 한도는 기본 32 MiB이며 `db-audit --max-json-mib`로 조정합니다. `db-show`는 기본 1 MiB 한도이며 `--max-bytes`로 늘릴 수 있습니다. JSONL은 `--limit`개 레코드까지만 읽습니다. 인증 관련 필드와 URL 자격증명은 내용 미리보기에서 가립니다.

기존 `--root`는 이 진단에 필요하지 않습니다. `--db`로 명시한 디렉토리 안의 상대 경로만 조회하며, 존재하지 않는 DB를 생성하거나 라이브러리 쓰기 잠금을 만들지 않습니다.

## CLI: 검증된 과거 미디어 JSON 삭제

DB 파일 중복 용량 확인/제거를 위한 DB prune 절차입니다. 오래 걸리는 실행의 현재 단계·경로·진행률은 [로그 확인 방법 → DB prune](#db-prune-logs)에서 확인하세요.

`db-audit`의 ‘과거 세대 후보’는 삭제 가능 판정이 아닙니다. 새 명령은 **검사·계획 → 확인 → 재검증·삭제** 순서로 처리합니다. 삭제는 `DB/media/` 아래의 과거 JSON만 대상으로 하며 현재 DB 청크, 설정·작업·복구 기록, 실제 원본·managed 사진 파일은 삭제하지 않습니다. 삭제한 과거 JSON 자체를 되살리는 기능은 없으므로 세대별 이력을 보관해야 한다면 별도 백업을 먼저 확보하세요.

삭제 후보 인정 조건:

- 현재 `index.json` 참조가 없고, DB의 다른 JSON/JSONL(스캔·병합·보고서·카테고리 통합·DB 정리·복구 기록 등)에서도 미디어 JSON 경로를 참조하지 않아야 합니다. 참조 기록의 JSON 문자열은 스트리밍 검사하며 Unicode 이스케이프 경로도 해석합니다.
- 과거 청크의 **모든 항목**에 현재 DB의 동일 media_id가 있어야 합니다. SHA-256·크기·촬영/EXIF·카테고리·소유자·태그·이벤트·사람·원본/관리 위치 등 과거의 비어 있지 않은 정보가 현재 정보에 포함되어야 합니다. 과거에만 있는 값이나 서로 다른 값은 보존 사유가 됩니다.
- revision, last_seen_at, verification 및 위치의 status/verified_at/merge_verification 같은 처리·검증 이력은 비교에서 제외합니다. 나머지 lifecycle 상태와 메타데이터는 비교합니다. 태그 등의 배열은 과거 값이 현재 배열에 포함되는지 확인합니다.
- 항목마다 **실제 로컬 원본과 현재 managed 파일 양쪽**이 존재하고, 파일 크기와 SHA-256이 현재 DB와 일치해야 합니다. 현재 managed 루트 밖·휴지통·심볼릭 링크·정션은 사용하지 않습니다. HTTP/WebDAV 원본을 자동 다운로드하지 않으므로 로컬 원본을 검증할 수 없으면 해당 청크는 남깁니다.
- 파일명·용량만으로 삭제하지 않습니다. 중복 이미지가 다른 media_id에만 있거나 원본이 없고 managed만 있는 경우에도 자동 삭제하지 않습니다.

### 시간 단위로 plan과 apply를 번갈아 실행하기

수백만 개를 모두 plan한 뒤 삭제할 필요는 없습니다. `db_prune.sh cycle`은 **일부 검사 → 확인 후 일부 삭제 → 종료**를 한 번 수행합니다.
다음에도 같은 계획 경로로 실행하면 기록을 이어갑니다. 무한 반복하지는 않으며, **cycle 종료 후에는 이전 명령으로 서버를 자동 재실행**합니다.

```bash
DB=/home/tinyos/devel/BerePi/apps/photo_browser/db  # 실제 운영 DB 경로 유지
PLAN=/var/tmp/photo-db-small-batches.sqlite

# 첫 회: plan 50분 + apply 10분으로 작업 시간을 배분
bash apps/photo/photo_browser/db_prune.sh cycle --db "$DB" --plan "$PLAN" \
  --plan-seconds 3000 --apply-seconds 600

# 이후: plan 5분 + apply 5분씩, 필요할 때 같은 명령 재실행
bash apps/photo/photo_browser/db_prune.sh cycle --db "$DB" --plan "$PLAN" \
  --plan-seconds 300 --apply-seconds 300

# 정리 후에도 서버를 중지 상태로 유지하고 싶을 때
bash apps/photo/photo_browser/db_prune.sh cycle --db "$DB" --plan "$PLAN" \
  --plan-seconds 300 --apply-seconds 300 --no-restart-server

# plan만 1시간 실행하려면
bash apps/photo/photo_browser/db_prune.sh plan --db "$DB" --plan /var/tmp/photo-db-one-hour.sqlite \
  --all --plan-seconds 3600
```

- `cycle`은 기본 plan 3,600초, apply 600초이며 개수 제한은 없습니다. `--max-files 1000`을 추가하면 시간과 개수 중 먼저 도달한 한도로 중단합니다. 기존 run/plan/apply의 기본 개수 한도 1,000개는 유지합니다.
- 기존 계획에 `pending` 또는 `deleting` 후보가 있으면 **새 plan을 생략하고 apply부터** 이어갑니다. 후보를 모두 처리한 뒤 다음 cycle에서 plan을 추가합니다. 취소한 삭제도 같은 방식으로 이어집니다.
- 시간 제한 plan은 전체 JSON 개수를 미리 세지 않습니다. SQLite의 디렉토리 대기 목록과 기존 검사 기록을 사용해 완료한 디렉토리는 다시 순회하지 않습니다. 중단한 디렉토리 안에서는 목록을 다시 읽되 이미 검사한 JSON 내용은 읽지 않습니다.
- 한 계획에 검사·보존·삭제 기록이 누적됩니다. 후보 처리가 끝났을 때만 `--resume --continue-plan`으로 추가 검사를 허용하므로, 적용 중인 후보와 새 검사가 섞이지 않습니다. 기존 계획도 이어서 쓸 수 있으며 시간 제한 모드에 처음 들어갈 때 디렉토리 대기 목록을 구성합니다.
- 파일 해시 도중 시간이 끝나면 불완전한 검증 결과를 삭제 근거로 사용하지 않습니다. 해당 JSON은 다음 실행에서 재검증합니다. apply 도중 예약된 `deleting` 행도 기존 복구 절차로 처리합니다.
- 시간은 각 Python 작업 시작부터 측정하지만, **필수 사전 검증은 끝까지 수행**한 뒤 중단 여부를 판단합니다. OS 파일 읽기·SQLite 작업·마지막 결과 집계도 즉시 끊지 않으므로 정확히 1시간에 강제 종료하는 기능은 아닙니다. 사전 검증만으로 한도가 소진되면 검사/삭제 0개로 상태를 저장할 수 있습니다. 검증 캐시는 다음 실행에서도 재사용합니다. 확인 입력을 기다린 시간은 별도이며 plan과 apply의 한도는 각각 적용됩니다.
- `partial`·`partial_apply`와 종료 코드 2는 저장된 부분 완료입니다. 결과와 진행 로그의 `last_plan_slice` / `last_apply_slice`에서 `stop_reason: time_limit`과 처리 개수를 확인합니다. `completed`는 **현재까지 계획에 담긴 후보의 apply 완료**이며, `slice_discovery_complete: false`이면 아직 전체 검사 범위가 남아 있습니다.
- 완료한 디렉토리는 같은 작업에서 다시 찾지 않으므로, 작업 도중 서버를 띄워 새 파일·DB 정보가 추가되거나 복구 참조가 바뀌면 기존 fingerprint 검증이 그대로 적용됩니다. DB/참조 변경은 기존처럼 거부하며 새 계획 또는 `db-prune-refresh`가 필요합니다. 보존 판정 항목의 재평가나 새 범위의 전체 탐색은 새 계획을 사용하세요.
- 실행 조건 확인, plan_id 입력을 통한 삭제 확인, 원본·managed 검증은 유지합니다. 다른 CLI 작업을 종료한 상태에서 사용하세요.

#### 짧은 정리 후 서버 자동 재실행

`cycle`의 기본 흐름은 **실행 명령 확보 → 서버 정상 종료 → 짧은 plan/apply → 잠금 해제 확인 → 서버 재실행·준비 확인**입니다.
서버는 plan과 apply 사이에 재시작하지 않습니다. 새로 시작한 서버는 백그라운드로 실행되므로 정리 명령이 종료돼도 계속 서비스를 제공합니다.

- **최초 한 번은 이 버전으로 서버를 직접 실행**해야 합니다. `.server-runtime`과 `server-history.txt`에 Python 실행 파일·실행 인수·작업 디렉토리·프로세스 시작 시각을 보관합니다. 기록이 없거나 이전 형식이면 서버를 중지하기 전에 정리를 거부합니다. 이 경우 먼저 새 버전 서버를 실행하거나 `--no-restart-server`로 기존 오프라인 작업만 수행하세요.
- 실행 중인 서버는 PID·프로세스 생성 시각·실제 명령·작업 디렉토리를 대조한 후 환경변수를 읽어 **정리를 감독하는 프로세스의 메모리에만** 유지합니다. 인증 환경변수를 JSON·히스토리에 추가 저장하지 않습니다. 이미 서버를 직접 종료한 경우에는 저장된 명령과 현재 터미널의 환경변수를 사용하므로 원격 소스 인증 등 필요한 환경변수를 같은 사용자 환경에 준비하세요. DB 경로는 정리 대상 DB로 유지합니다.
- 정상 완료·시간 한도 종료(`2`)·삭제 취소·정리 오류 모두 정리 프로세스 종료 후 서비스 복구를 시도합니다. Ctrl+C도 작업이 저장·종료된 뒤 복구를 시도합니다. 강제 프로세스 종료, 전원 차단, 남아 있는 DB 쓰기 잠금까지 해결하는 기능은 아니며, 이런 경우 직접 상태를 확인해야 합니다.
- 서버가 이미 정상 실행 중이면 중복 실행하지 않습니다. 재시작이 실패하면 성공으로 표시하지 않으며, 시작 로그 경로를 안내합니다. 시작 프로세스의 로그는 DB 밖의 `<DB 이름>.runtime-logs/server-restarts/날짜_시간.log`에 저장됩니다.
- 서버 준비 대기는 기본 120초이며 `--server-start-timeout 600`으로 늘릴 수 있습니다. 오래 걸리는 초기화가 제한 시간을 넘으면 프로세스를 강제로 죽이지 않고 로그 확인을 안내합니다. 서버 종료·필수 검증·결과 집계·재시작 시간은 짧은 처리 한도 외에 더 걸릴 수 있습니다.
- `run`, `plan`, `apply`는 기존처럼 자동 재실행하지 않으며 `--restart-server`를 붙이면 같은 복구 기능을 사용할 수 있습니다. Python CLI를 직접 실행한 경우에는 자동 재실행하지 않습니다. `status` 조회는 서버를 실행하지 않습니다.
- systemd/Gunicorn 등 외부 서비스 관리자 대신 내장 서버의 이전 Python 명령을 실행하는 기능입니다. 서비스 관리자가 자동 재시작하도록 설정한 서버는 해당 관리자 정책과 겹치지 않도록 직접 관리하세요.
- 서버 사용 중 병합·업로드·태그 수정으로 DB/참조가 바뀌면 다음 정리의 기존 계획이 거부될 수 있습니다. **자동 서버 복구와 계획 갱신은 별개**이며, 필요한 경우 기존처럼 `db-prune-refresh` 또는 새 계획을 사용합니다.

```bash
# 기본 cycle: 최대 5분 검사 + 최대 5분 삭제 후 서버 자동 실행
bash apps/photo/photo_browser/db_prune.sh cycle --db "$DB" --plan "$PLAN" \
  --plan-seconds 300 --apply-seconds 300 --server-start-timeout 120

# plan만 짧게 실행하고 서버 복구
bash apps/photo/photo_browser/db_prune.sh plan --db "$DB" --plan /var/tmp/short-plan.sqlite \
  --all --plan-seconds 300 --restart-server
```

개별 CLI로도 같은 흐름을 실행할 수 있습니다.

```bash
# 1. 처음 일부 plan (초 단위)
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --max-seconds 3600

# 2. 출력된 plan_id로 일부 apply, 남은 후보가 있으면 같은 명령 반복
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-apply \
  --plan "$PLAN" --server-stopped --confirm PLAN_ID --max-seconds 300

# 3. pending/deleting이 0개인 경우에만 같은 계획에 추가 검사
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --resume --continue-plan --max-seconds 300
```

### 실행 순서

`--server-stopped`는 대상 DB를 사용하는 내장 Photo Browser 서버를 확인하고, 실행 중이면 **작업 중지·저장 후 정상 종료하도록 허용**하는 옵션입니다. 단순한 사용자 확인 표식에서 서버 종료 요청 기능으로 확장되었습니다. 다른 CLI 작업은 먼저 직접 종료하세요. 정리 CLI는 서버 종료를 확인한 뒤 서버 잠금·DB 쓰기 잠금·경로 점검 기록 잠금을 확보하며, 아직 실행·대기 상태인 작업 기록이 있으면 정리를 거부합니다.

#### 서버 자동 종료와 로컬 실행 기록

- 이 기능을 적용한 코드로 `python3 apps/photo/photo_browser/app.py ...`를 한 번 실행해야 합니다. 이미 실행 중인 이전 버전 프로세스에는 새 종료 기능이 자동으로 반영되지 않으므로 최초 한 번은 직접 종료·재실행하세요.
- 내장 서버는 DB의 `.server.lock`을 서버 및 백그라운드 서비스가 모두 종료될 때까지 보유합니다. `.server-runtime`에는 해당 실행의 PID·고유 인스턴스 ID·DB·시작 시각·실행 파일·작업 디렉토리·호스트·포트를 기록합니다.
- `server-history.txt`에는 시작·종료 기록을 날짜·시간과 함께 JSON Lines로 저장하며 **최신 1,000개 기록**을 유지합니다. 환경변수와 암호는 기록하지 않습니다. 현재 실행 기록이 사라졌으면 이 히스토리의 마지막 실행 기록을 확인합니다. 터미널의 `.bash_history`나 임의의 PID만으로 종료 대상을 추측하지 않습니다.
- CLI는 `.server-stop-request`로 **해당 DB와 인스턴스에만** 종료를 요청합니다. 서버는 새 변경 요청을 차단하고 스캔·병합 등에 중지 신호를 전달합니다. 중지 훅이 없는 작업은 완료를 기다립니다. 체크포인트·작업 기록 저장, 진행 중 HTTP 처리, 백그라운드 서비스 종료 후 서버 잠금을 해제합니다. 기존 중지 작업을 자동 재개하지는 않습니다.
- PID를 강제 종료하거나 같은 이름의 다른 프로세스를 종료하지 않습니다. 종료 대기는 기본 **120초**이며 `--server-stop-timeout 600`처럼 조정할 수 있습니다. 제한 시간 초과 시 정리하지 않고 오류로 종료합니다. 이미 접수한 서버의 정상 종료는 계속 진행될 수 있습니다.
- 서버 잠금이 사용 중인데 유효한 실행 기록을 찾지 못하면 정리하지 않습니다. 외부 WSGI/Gunicorn 및 systemd 등의 서비스 관리자에 대한 자동 중지 명령은 실행하지 않습니다. 관리자가 서버를 자동 재시작하도록 설정했다면 먼저 해당 서비스를 중지하세요. 다른 프로세스의 DB 쓰기 잠금과 복구 참조 검증도 계속 적용합니다.
- 현재 실행/종료 요청/히스토리는 제어 기록이며 미디어 청크가 아닙니다. 과거 JSON 삭제 계획의 미디어 참조·내용 비교에는 사용하지 않습니다. 실행·정리 명령은 해당 DB 파일을 읽고 쓸 수 있는 로컬 사용자로 실행하세요.

```bash
# 실행 중인 대상 내장 서버를 정상 종료한 뒤 최대 1,000개 검사 (삭제하지 않음)
python3 apps/photo/photo_browser/cli.py --db /data/photo_db db-prune-plan \
  --plan /var/tmp/photo-db-prune.sqlite --server-stopped \
  --server-stop-timeout 600 --max-files 1000

# 날짜·시간별 서버 시작/종료 히스토리 확인
tail -n 10 /data/photo_db/server-history.txt
```

운영 서버의 BerePi 저장소에서 실행합니다.

```bash
DB=/home/tinyos/devel/BerePi/apps/photo/photo_browser/db
PLAN=/var/tmp/photo-db-prune.sqlite

# 1. 처음에는 작은 범위/개수로 검사합니다. 이 단계는 과거 JSON을 삭제하지 않습니다.
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --max-files 1000

# 2. 통과·보존 사유, 파일 수·논리 용량, 샘플, plan_id를 확인합니다.
python3 apps/photo/photo_browser/cli.py db-prune-status --plan "$PLAN"

# 3. 출력된 apply_command_posix를 복사해 실행하거나 아래 PLAN_ID를 실제 값으로 교체합니다.
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-apply \
  --plan "$PLAN" --server-stopped --confirm PLAN_ID --max-files 1000

# 4. 삭제 결과 확인. 남은 pending/deleting은 같은 apply 명령으로 이어서 처리합니다.
python3 apps/photo/photo_browser/cli.py db-prune-status --plan "$PLAN"

# 5. 정리 후 다시 용량을 집계합니다.
python3 apps/photo/photo_browser/cli.py --db "$DB" db-audit --sizes-only
```

처음부터 전체 범위를 검사하려면 `db-prune-plan`의 `--max-files`를 생략합니다. 특정 월만 검사하려면 `--under media/photo_box/tinyos/2024/01`처럼 실제 존재하는 경로를 지정하세요. 부분 계획을 삭제 전에 더 검사하려면 동일한 계획·범위로 `db-prune-plan --plan "$PLAN" --server-stopped --resume --max-files 1000`을 실행합니다. `--under`를 사용했다면 이어하기에도 같은 값을 지정합니다. 삭제를 시작한 계획은 미처리 후보를 먼저 apply한 후 `--resume --continue-plan`으로 추가 검사하거나 위 cycle 흐름을 사용하세요.

### 한 번의 명령으로 검사·확인·삭제하기 (`db_prune.sh`)

여러 CLI 명령을 매번 입력하는 대신 Linux 서버에서 아래 스크립트를 실행할 수 있습니다.
현재 작업 디렉토리와 관계없이 스크립트 위치의 `cli.py`를 호출하며, 기본 DB는 스크립트 옆 `db`입니다.
대상 내장 서버의 확인·정상 종료는 스크립트가 요청합니다. 다른 CLI 작업은 먼저 종료하세요.

```bash
# 기본: 최대 1,000개 검사 → 결과 표시 → plan_id 입력 시에만 삭제
bash /home/tinyos/devel/BerePi/apps/photo/photo_browser/db_prune.sh

# 경로를 직접 지정할 때 (공백이 있는 경로도 지원)
bash apps/photo/photo_browser/db_prune.sh \
  --db /home/tinyos/devel/BerePi/apps/photo/photo_browser/db \
  --plan /var/tmp/photo-db-prune.sqlite --max-files 1000
```

처음에는 서버 자동 종료 허용에 `yes`를 입력합니다. 검사 결과의 `counts.pending`·용량·보존 사유를
확인한 뒤 표시된 `plan_id`를 입력하면 재검증 후 삭제합니다. Enter 또는 다른 값을 입력하면
삭제하지 않고 계획만 보존합니다. 실행 중인 내장 서버를 정상 종료하도록 요청하며, 기본 run은 정리 후 서버를 자동으로 시작하지 않습니다. cycle은 자동 재실행하고, 다른 동작에는 `--restart-server`로 요청할 수 있습니다.
`--server-stopped`는 서버 자동 종료 허용 질문만 생략하며 삭제 확인은 생략하지 않습니다.
`--server-stop-timeout 600`으로 종료 대기를 늘릴 수 있습니다.

```bash
# 검사만 수행, 삭제하지 않음
bash apps/photo/photo_browser/db_prune.sh plan --plan /var/tmp/photo-db-test.sqlite

# 기존 계획 결과만 보기 (서버 종료 확인이나 삭제 질문 없음)
bash apps/photo/photo_browser/db_prune.sh status --plan /var/tmp/photo-db-test.sqlite

# 삭제 시작 전: 같은 계획을 최대 1,000개 더 검사
# --under를 지정했던 계획은 같은 --under 값을 사용
bash apps/photo/photo_browser/db_prune.sh plan --resume --plan /var/tmp/photo-db-test.sqlite

# 기존 계획의 미처리 후보 삭제 / 중단된 삭제 이어하기 (다시 결과와 plan_id 확인)
bash apps/photo/photo_browser/db_prune.sh apply --plan /var/tmp/photo-db-test.sqlite

# 처음부터 개수 제한 없이 전체 검사 → 결과 확인 후 전체 후보 삭제
# 대용량 DB는 오래 걸리며 실제 원본·managed의 SHA-256도 검증
bash apps/photo/photo_browser/db_prune.sh --all --plan /var/tmp/photo-db-full.sqlite

# 특정 월만 검사, Python 실행 파일 지정
PYTHON=/path/to/venv/bin/python3 bash apps/photo/photo_browser/db_prune.sh plan \
  --under media/photo_box/tinyos/2024/01 --plan /var/tmp/photo-db-month.sqlite
```

기본 `run`에서 계획 파일이 이미 있으면 **기존 계획을 재사용**하며 덮어쓰거나 자동으로 검사를
추가하지 않습니다. `--resume`은 삭제 시작 전 검사 이어하기이고, `apply`는 이미 계획에 들어 있는
미처리 후보의 삭제 이어하기입니다. 삭제를 시작한 계획의 추가 검사는 미처리 후보가 없을 때만
cycle 또는 `--resume --continue-plan`으로 허용합니다. 스크립트는 계획 파일을 자동 삭제하지 않습니다.

`--max-files`는 이번 검사와 삭제 각각의 한도이며 기본 1,000개입니다. `--all`은 두 한도를 해제합니다.
한도 도달로 부분 처리된 경우 종료 코드 `2`는 실패가 아닌 부분 완료를 뜻하며, 실제 오류는 즉시 중단합니다.
스크립트 내부에서는 계획 생성의 부분 완료 뒤에도 결과 확인과 삭제 확인을 진행합니다.
`DB`, `PHOTO_BROWSER_DB`, `PLAN`, `PYTHON` 환경변수도 지원하고 명령행 경로 옵션이 우선합니다.
예: `DB=/data/photo_db PLAN=/var/tmp/my-plan.sqlite bash apps/photo/photo_browser/db_prune.sh`.
현재 청크와 원본·managed 사진은 삭제하지 않으며, 기존 CLI의 보호 참조·메타데이터·실제 파일 검증을
그대로 사용합니다. 정리 후 전체 용량을 확인하려면 `cli.py --db "$DB" db-audit --sizes-only`를 별도로 실행하세요.

### DB 보관 정책과 자동 정리

웹 화면 **현재 경로 설정 및 DB 보관 정책 → DB 보관 정책**에서 값을 확인하고 저장합니다. 기본값은 꺼짐, 보관 30일, 폴더별 최소 3세대, 실행 간격 24시간, DB 디스크 경고 80%입니다. 사용률 경고는 정리를 실행하는 조건과 독립적입니다.

- **검사만**을 선택하면 다음 실행에서 검증된 후보의 수와 논리 용량을 기록합니다. 웹에서 최근 결과를 확인할 수 있습니다.
- **검증 후 자동 삭제**를 선택하고 저장을 확인하면 이후 실행마다 새 계획을 만들고 원본과 관리 파일의 SHA-256을 재검증한 뒤 과거 JSON을 영구 삭제합니다. 삭제 용량은 파일의 논리 크기 합계입니다.
- 현재 인덱스와 작업·복구 기록이 참조하는 파일은 보호합니다. 검증을 통과한 과거 미디어 JSON을 폴더별로 묶어 파일명의 세대 ID와 최종 수정 시각을 기준으로 최신 세대와 보관 기간 안의 세대를 유지합니다. 세대 ID를 식별할 수 없는 파일도 보관합니다. 기존 수동 `db-prune-plan` 및 `db-prune-apply`는 별도 절차로 실행됩니다.

내장 서버는 시작 전에 실행 간격이 지났는지 확인합니다. 대규모 DB에서는 검사가 끝날 때까지 웹 시작이 늦어질 수 있습니다. 주기적으로 실행하려면 별도 터미널에서 아래 `--watch` 명령을 유지하세요. 1분마다 실행 시점을 확인하고 서버나 다른 작업이 잠금을 사용 중이면 다음 점검으로 미룹니다. 상시 가동 환경에서는 서버를 멈추는 정비 시간이 필요합니다.

```bash
# 설정 및 최근 결과 조회
python3 apps/photo/photo_browser/cli.py --db "$DB" db-retention
# 저장한 모드로 즉시 한 번 실행 (자동 삭제 모드에서는 실제 삭제)
python3 apps/photo/photo_browser/cli.py --db "$DB" db-retention --run
# 오프라인 정리 예약 실행
python3 apps/photo/photo_browser/cli.py --db "$DB" db-retention --watch
```

DB 폴더 옆의 `<DB 이름>.retention/policy.json`에 설정을 저장하며 `history.json`에 최근 100회의 결과를 남깁니다. 예약 실행은 매번 새 임시 계획을 사용합니다.

### DB prune 상태 조회 진행 화면과 최종 plan_id

상태 조회가 끝나면 JSON 아래에 **삭제 대기 JSON 개수·예상 삭제 용량·누적 삭제 용량**을 사람이 읽기 쉬운 단위와 바이트로 다시 출력합니다. 마지막 줄의 `plan_id` 표시는 유지합니다. stdout JSON에서는 `deletion.pending_files`, `deletion.pending_bytes`, `deletion.pending_human`, `deletion.deleted_bytes`로 확인할 수 있습니다.

예상 삭제 용량은 계획의 `pending`·`deleting` JSON 논리 크기 합계이며 보존 JSON은 제외합니다. 실제 삭제 때 재검증 결과가 달라지거나 파일이 이미 없거나 파일시스템에 스냅샷 등이 있으면 실제 확보되는 공간은 다를 수 있습니다. 사진 원본·관리 사진의 용량은 포함하지 않습니다.

큰 계획 파일은 `db-prune-status`로 결과를 집계할 때도 시간이 걸립니다. 일반 터미널에서는 기본으로 상단 고정 화면을 표시하고 별도 heartbeat가 기본 5초마다 단계·경과 시간·RAM을 갱신합니다. 전체 개수를 확인하는 동안에는 `전체 수 확인 중`으로 표시하며, 확인 후에는 1,000개 단위로 실제 처리 건수·진행률·현재 집계 단계의 예상 종료 시간을 표시합니다. 개수 확인 전에는 퍼센트와 ETA를 임의로 계산하지 않습니다.

```bash
python3 apps/photo/photo_browser/cli.py db-prune-status \
  --plan /var/tmp/photo-db-prune.sqlite --progress-display pretty --progress-interval 5
```

상태 조회는 계획을 읽기 전용으로 열고, 파일 수·용량·사유·샘플을 한 번의 제한된 배치 순회에서 집계합니다. 서버 종료·사진 해시 검사·삭제는 하지 않으며 조회용 진행 로그 파일도 만들지 않습니다. 파이프·파일 출력에서는 stdout JSON을 그대로 유지하고 진행 상황은 stderr에 표시합니다.

상태 조회뿐 아니라 검사·삭제도 정상 반환하면 최종 줄에 `plan_id: 실제_ID`를 다시 출력합니다. 이 줄은 터미널 복원과 종료 알림 시도 후 **stderr**로 출력하므로, Bash 도우미와 `json.load` 등 stdout JSON 소비 방식은 유지됩니다. `--count-only`처럼 계획 ID가 없는 결과에는 표시하지 않습니다.

### DB prune apply 진행률과 전체 완료 예상

```bash
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-apply \
  --plan "$PLAN" --confirm "$PLAN_ID" --server-stopped \
  --progress-display pretty --progress-interval 5
```

상단 화면과 기존 진행 로그에 다음 정보를 표시합니다.

- 이번 실행의 삭제 대상 개수·예상 JSON 용량 (`--max-files`를 쓰면 이번 한도에 맞춘 값)
- 준비·현재 DB 검증, 파일 검증·삭제, 최종 결과 집계 단계
- 파일 처리 건수·진행률과 최종 집계 자체의 처리 건수·진행률
- 시작부터의 경과 시간, 전체 예상 소요 시간(분), 남은 시간(분), 작업 종료 예상 시각

서버 정상 종료와 현재 DB·복구 참조 확인 중에도 기본 5초마다 갱신합니다. 준비 단계는 아래 사전 검증 진행 화면에서 자체 작업량·ETA를 표시하고, 아직 삭제 처리 속도 표본이 없는 동안에는 삭제까지 포함한 전체 작업 ETA와 구분합니다. 파일 처리가 시작되어 최근 완료 표본이 모이면 준비에 이미 쓴 시간과 남은 파일 처리 시간, 최종 집계 예상 시간을 합쳐 종료 시각을 계산합니다.

최종 집계 예상은 이전 apply에서 측정한 시간이 있으면 재사용하고, 처음에는 이번 계획 통계 SQL 순회 시간의 2배를 초기 추정으로 사용합니다. 이는 보장 시간이 아닌 휴리스틱입니다. 최종 집계가 시작되면 실제 1,000개 배치의 처리 속도로 남은 시간을 다시 계산하며 오래 멈춘 I/O에서는 ETA를 해제하고 재산정을 기다립니다. 파일 진행률이 100%여도 최종 결과 집계가 남아 있으면 전체 작업은 아직 끝난 것이 아닙니다. Telegram 전송 대기는 별도이며 최대 15초가 추가될 수 있습니다.

진행 로그에는 `apply_scope_files`, `apply_scope_bytes`, `apply_run_files`, `apply_run_bytes`, `apply_stage`, `apply_summary_total`, `apply_summary_processed`, `apply_finalize_baseline_source`, `estimated_total_seconds`, `estimated_total_minutes`, `estimated_remaining_seconds`, `estimated_finish_at`을 기록합니다. 기존 로그 순환 개수·용량 제한은 유지합니다. 완료 요약의 용량은 실제 계획 상태를 다시 집계한 결과입니다.

### apply 사전 검증의 진행률과 예상 시간

apply를 시작하면 삭제 건수와 별도로 사전 검증 진행을 표시합니다. 초기에는 `처리 0/? (미확정)` 대신 **사전 검증 1/4: 계획·삭제 대상 확인**, **2/4: 검증 목록 수집**, **3/4: 참조 기록 검증**, **4/4: 현재 DB 검증·인덱스 구성**을 표시합니다.

목록 수집 중에는 확인한 경로 수와 시작 이후 경과 시간을 표시합니다. 아직 발견하지 않은 파일의 개수나 크기를 알 수 없어 이 구간에는 파일 퍼센트와 ETA를 임의로 생성하지 않습니다. 수집이 끝나면 참조 기록과 현재 미디어 청크의 파일 수·크기를 집계하여 **검증 파일 수, 바이트 기준 작업량, 작업률, 사전 검증 전체 예상 소요·남은 시간·완료 시각**을 표시합니다. 별도 옵션 없이 기존 `--progress-display pretty --progress-interval 5`에 적용됩니다.

```text
단계: 사전 검증 3/4 · 참조 기록 검증 · 작업량 128.00 MiB/512.00 MiB (25.00%)
사전 검증 파일 120/500개 · 현재 DB 항목 0개
사전 검증 용량: 논리 512.00 MiB · 디스크 513.00 MiB
duplicates JSON 디스크 480.00 MiB · 현재 파일 8.00 MiB
사전 검증 종료 예상: 2026-12-06T10:30:00+09:00 · 남은 4.50분
사전 검증 예상 소요 6.00분 · 남은 4.50분
```

참조 파일은 최대 1 MiB 블록을 해시·스캔할 때마다 작업량을 갱신합니다. 현재 DB JSON은 항목을 SQLite에 적재하는 진행에 파일 크기를 비례 배분합니다. 따라서 바이트 작업량은 물리 디스크 읽기 용량 자체가 아닌 **검증 작업량의 추정 기준**이며, 파일 수 기준 완료율과 다를 수 있습니다. 최근 작업량·시간으로 남은 작업을 추정하고 참조 검사에서 현재 DB 검사로 넘어갈 때 속도 표본을 다시 수집합니다. 처리 속도가 달라지면 ETA를 보정하고, 오랫동안 진전이 없으면 예측을 해제합니다.

검증 목록 수집 후 **논리 용량과 디스크 할당 용량**, `duplicates` JSON의 디스크 합계, 현재 처리 파일의 논리 크기를 표시합니다. 디스크 용량은 `du`처럼 파일의 `st_blocks × 512`로 계산합니다. 검증 대상 JSON/JSONL만 합산하므로 디렉토리 자체·다른 파일·하드링크 중복 제외를 포함하는 `du -sh "$DB/duplicates"` 결과와 차이가 날 수 있습니다. 할당 정보를 제공하지 않는 시스템에서는 논리 크기로 추정하며 `~`를 붙입니다. 기존 목록 수집의 stat 정보를 재사용하므로 용량 표시 때문에 추가 탐색을 하지 않습니다. 경로 앞의 작업량은 누적 검증 작업량이며, `현재 파일`은 해당 파일 하나의 크기입니다.

진행 로그에도 `prep_allocated_bytes`, `prep_allocation_estimated`, `prep_duplicates_files`, `prep_duplicates_bytes`, `prep_duplicates_allocated_bytes`, `prep_current_file`, `prep_current_file_bytes`를 저장합니다.

사전 검증 건수는 삭제 처리 건수와 합산하지 않습니다. 검증 완료 후에는 실제 소요 시간을 남기고 삭제 대상 진행률로 전환합니다. 삭제·최종 집계까지의 전체 작업 ETA는 삭제 처리 속도 표본이 모이면 계산하며, 실제 사전 검증에 이미 쓴 시간을 전체 예상 소요 시간에 포함합니다. 재개 실행도 사전 검증을 수행하며, 검증 결과 재사용 여부는 아래 사전 검증 JSON 캐시 정책을 따릅니다.

진행 로그에는 `prep_step`, `prep_label`, `prep_discovered_paths`, `prep_total_files`, `prep_processed_files`, `prep_total_bytes`, `prep_processed_bytes`, `prep_percent`, `prep_items_processed`, `prep_elapsed_seconds`, `prep_estimated_total_seconds`, `prep_remaining_seconds`, `prep_estimated_finish_at`, `prep_completed`, `prep_estimate_status`를 함께 기록합니다. 기존 최대 5개 순환 로그 정책은 유지합니다.

### 사전 검증 JSON 캐시와 전체 재검증

`db-prune-plan`, `db-prune-refresh`, `db-prune-apply`는 기본적으로 사전 검증 결과를 **`$DB/.prune-preflight.sqlite`** 한 파일에 저장합니다. 해시·추출한 복구 참조·현재 사진 항목을 파일별로 저장하며, 재사용 시 현재 사진 항목은 JSON을 다시 파싱하지 않고 SQLite에서 복원합니다. `index.json`과 `config.json`은 초기 경로·현재 청크 목록 확인을 위해 계속 읽습니다. 전체 파일 목록 탐색·stat 조회·SQLite 복원 시간은 남습니다.

장치·inode·논리 크기·나노초 mtime·ctime이 모두 일치하고 파서 버전·DB 경로·읽기 한도가 같을 때만 재사용합니다. inode·시각 정보가 부족하면 다시 읽습니다. 신규·변경 파일은 해시와 내용 검증을 다시 수행하고, 기존에 추출한 참조·사진 항목을 파일 단위로 교체합니다. 삭제되거나 현재 인덱스에서 빠진 파일의 정보는 다음 실행에 복원하지 않고 캐시에서도 제거합니다. 현재 DB의 중복 사진 ID 검사는 재사용 경로에서도 유지합니다.

실행은 서버·쓰기 잠금 안에서 진행하고 파일 검증 전후 식별 정보를 비교합니다. 파일 단위 트랜잭션으로 완료한 캐시만 재사용하므로 중단된 파일은 다음 실행에 다시 검사합니다. 저장된 추출 결과에는 체크섬을 두며, 캐시 손상·파서 버전 변경 시 전체 재검증으로 재구축합니다. 디스크 부족·입출력 실패 등은 삭제를 진행하지 않고 오류로 중단합니다. 이 캐시는 삭제 승인 정보가 아니며, 계획 ID·현재 참조 보호·후보 JSON·실제 사진 검증은 계속 적용합니다.

**최초 실행은 캐시 구축 때문에 기존처럼 오래 걸릴 수 있습니다.** 이후 변경이 적으면 큰 참조 JSON의 읽기·파싱을 생략합니다. 화면과 진행 로그에는 재사용·내용 재검증 파일 수를 표시하며, 로그 필드는 `prep_cache_reused_files`, `prep_cache_rechecked_files`, `prep_cache_file`입니다. 캐시가 재사용된 바이트도 완료 작업량에 포함하므로 진행률은 실제 디스크 읽기량과 다릅니다.

이전 형식 계획의 전체 해시는 원문 바이트를 이어서 계산한 값이어서 파일별 SHA-256만으로 재현할 수 없습니다. **기존 계획을 그대로 apply/resume하면 기존 전체 읽기를 유지합니다.** 새 계획·새 갱신 계획은 `fingerprint_version: 2`의 파일별 해시 목록을 사용합니다. 기존 32시간 계획을 재사용하려면 원래 계획에서 `db-prune-refresh`로 새 파일을 만들면 됩니다. 새 갱신 계획의 이후 재개·적용부터 증분 사전 검증을 사용할 수 있습니다. 기존 계획의 ID·해시를 강제로 바꾸지 않습니다.

```bash
DB=/home/tinyos/devel/BerePi/apps/photo_browser/db
CLI=/home/tinyos/devel/BerePi/apps/photo/photo_browser/cli.py
OLD_PLAN=/var/tmp/photo-db-prune.sqlite
NEW_PLAN=/var/tmp/photo-db-prune-cached.sqlite

# 기존 계획은 보존하고 새 계획으로 갱신. 기본값이 증분 사전 검증입니다.
python3 "$CLI" --db "$DB" db-prune-refresh \
  --from-plan "$OLD_PLAN" --plan "$NEW_PLAN" \
  --server-stopped --progress-display pretty

# 출력 계획 생성 이후 갱신이 중단된 경우
python3 "$CLI" --db "$DB" db-prune-refresh \
  --from-plan "$OLD_PLAN" --plan "$NEW_PLAN" --resume \
  --server-stopped --progress-display pretty

# 전체 사전 검증을 강제하려면 위 plan/refresh/apply 명령에 추가
# --full-preflight

# 새 계획의 plan_id를 확인한 뒤 전체 사전 검증으로 적용하는 예
NEW_ID='새_plan_id'
python3 "$CLI" --db "$DB" db-prune-apply \
  --plan "$NEW_PLAN" --confirm "$NEW_ID" \
  --server-stopped --progress-display pretty --full-preflight
```

`--full-preflight`는 캐시 재사용을 끄고 모든 사전 검증 JSON을 다시 읽어 캐시도 갱신합니다. 삭제 대상 후보와 실제 사진까지 모두 재검증하려면 apply의 기존 `--reverify-all`을 사용하며, 이 옵션은 이제 전체 사전 검증도 포함합니다. 파일 시각을 임의로 복원하는 관리자 작업이나 속성 정보가 신뢰되지 않는 NFS/SMB 등에서는 `--full-preflight`를 사용하세요. 속성 기반 재사용은 매번 모든 원문을 해시하는 것과 동일한 변경 감지 보장을 제공하지 않습니다.

캐시는 사진 정보를 포함하므로 일반 사용자 읽기 권한을 제한합니다(0600). 실행을 모두 중지한 뒤 캐시 SQLite를 삭제하면 다음 실행에서 재구축할 수 있으며 기존 계획은 유지됩니다. 삭제된 행의 공간은 SQLite가 재사용하므로 캐시 파일 크기가 즉시 줄지는 않습니다.

### 기존 계획·검증 캐시로 삭제 대기 후보만 갱신

**실행 전 확인** — `db-prune-plan`, `db-prune-refresh`, `db-prune-apply`는 매번 DB와 계획 경로, 검사 범위, 파일 수 제한, 서버 종료 허용, 메모리·로그·알림 등 해당 명령의 적용값을 터미널에 표시합니다. 계획 생성, `--count-only` 개수 조회, 계획 갱신, 삭제 적용은 각각 독립적으로 이력을 비교합니다. `db-prune-apply`는 `--confirm` 계획 ID와 `--reverify-all`도 표시하며 실행 승인 후 기존 계획 ID 검증을 거칩니다. `db_prune.sh`에서도 기존 서버 종료 허용 및 삭제 ID 확인과 별도로 각 CLI 작업을 승인해야 합니다. 같은 DB의 직전 승인 조건과 달라진 값은 화살표로 표시합니다. 다른 DB로 전환하거나 처음 쓰는 조건이면 별도로 알립니다. `y`, `yes`, `예`, `네` 중 하나를 입력해야 진행합니다. Enter, Ctrl+C 또는 입력 종료는 서버 종료 요청과 계획 생성 전에 취소합니다(종료 코드 130). 표준 출력을 파일로 저장해도 확인 문구는 stderr에 표시됩니다.

기존 갱신 기록은 유지되며 각 명령의 승인·취소와 실행 결과는 사용자별 `~/.photo_browser/refresh-history.sqlite3`에 건수 제한 없이 저장합니다. 취소한 설정은 이후 비교 기준에서 제외합니다. 기존 `--history`는 DB별 최근 명령 100건을 조회합니다.

기존 계획 생성에 오래 걸렸고 이후 DB가 변경되어 `apply` 또는 `plan --resume`이 거부된다면 `db-prune-refresh`를 사용합니다. **원래 계획을 변경하지 않고 새 SQLite 파일로 복사**한 뒤 새 `plan_id`와 현재 DB 파일별 스냅샷을 저장합니다. 이전 버전 계획에 파일별 스냅샷이 없어도 갱신할 수 있습니다.

- 기존의 `eligible`이면서 `pending`/`deleting`인 후보만 현재 DB 기준으로 재검증합니다. 과거 JSON의 계획 당시 SHA-256이 같은지, 현재 메타데이터가 과거 정보를 포함하는지, 복구 참조로 보호되는지, 원본·관리 사진이 검증되는지를 확인합니다.
- `kept`·`kept_after_change` 및 삭제·누락 확인이 끝난 기록은 그대로 보존합니다. 새로 생긴 JSON이나 기존 계획에서 검사하지 않은 파일은 추가로 수집하지 않으므로, 전체 DB의 새 삭제 가능 파일을 찾으려면 별도 전체 계획이 필요합니다.
- 기존 `physical_checks` 해시 검증 캐시를 복사합니다. 사진의 예상 SHA-256, 장치·inode·크기·mtime·ctime이 일치할 때만 검증 결과를 재사용하며, 변경된 사진은 다시 해시 검사합니다. 과거 JSON의 메타데이터 포함 여부는 현재 DB로 다시 확인합니다.
- 새 계획을 만드는 갱신 작업은 실제 JSON·사진을 삭제하지 않습니다. 변경·오류·보호 대상은 보존하며, 누락된 후보는 누락 상태로 기록합니다. 갱신 완료 전 `apply`는 거부합니다.

```bash
# 실행 중인 plan 작업은 Ctrl+C 한 번 후 종료를 기다립니다.
# 저장소 루트에서 업데이트. 기존 DB·계획 파일은 유지합니다.
git pull
DB=/home/tinyos/devel/BerePi/apps/photo_browser/db
CLI=/home/tinyos/devel/BerePi/apps/photo/photo_browser/cli.py
OLD_PLAN=/var/tmp/photo-db-prune.sqlite
NEW_PLAN=/var/tmp/photo-db-prune-refreshed.sqlite

# NEW_PLAN은 존재하지 않는 새 경로여야 합니다.
python3 "$CLI" --db "$DB" db-prune-refresh \
  --from-plan "$OLD_PLAN" --plan "$NEW_PLAN" \
  --server-stopped --progress-display pretty

# 중단되거나 --max-files로 부분 갱신한 경우, 같은 원본·출력으로 재개
python3 "$CLI" --db "$DB" db-prune-refresh \
  --from-plan "$OLD_PLAN" --plan "$NEW_PLAN" --resume \
  --server-stopped --progress-display pretty

# 새 계획의 삭제 예정 용량·최종 plan_id 확인
python3 "$CLI" --db "$DB" db-prune-status \
  --plan "$NEW_PLAN" --progress-display pretty

# 갱신 완료 후 출력된 새 ID로 적용
NEW_ID='출력된_새_plan_id'
python3 "$CLI" --db "$DB" db-prune-apply \
  --plan "$NEW_PLAN" --confirm "$NEW_ID" \
  --server-stopped --progress-display pretty
```

`--resume`은 새 출력 계획이 만들어진 후의 갱신 중단에 사용합니다. 초기 SQLite 복사 중 중단되어 출력 파일이 없다면 `--resume` 없이 처음 갱신 명령을 실행하세요. 출력 계획은 고유 ID·갱신 대기 상태를 저장한 뒤에만 게시되며 원래 계획을 덮어쓰지 않습니다. 재개 중 현재 DB가 다시 변경됐다면 중단하고, 원래 계획에서 다른 출력 파일명으로 갱신하세요. 완료한 갱신 계획은 `--resume`하지 않고 `status` 확인 후 적용합니다.

진행 화면·5초 로그·RAM 표시·ETA·종료 알림은 기존 prune 명령과 같습니다. 검증 준비 단계의 용량과 진행률을 먼저 표시하며, 후보 재검증 단계에서는 이번 갱신 대상 수와 처리율·예상 종료 시간을 표시합니다. 결과에는 `refresh_source_plan`, `refresh_source_plan_id`, `refresh_total_files`, `refresh_processed_files`, `refresh_remaining_files`, `last_refresh_verification`을 포함합니다. 해시 재사용 건수는 `media_hash_reused`, 실제 재해시 건수는 `media_rehashed`입니다. 사전 검증은 위 JSON 캐시 정책을 따르며, 최초 구축·이전 형식 계획·전체 재검증에서는 전체 읽기가 필요합니다. 캐시가 있어도 파일 탐색·속성 확인·SQLite 복원과 삭제 대기 후보 재검증 시간은 남습니다.

`db-prune-plan --plan 기존파일`을 `--resume` 없이 실행하면 기존 파일을 덮어쓰지 않고 **사전 검증 전에 즉시 오류**를 출력합니다. DB 변경 후의 갱신에는 위 `db-prune-refresh`를 사용하세요.

### 사전 검증 실패 시 변경 파일 진단

새로 생성하는 계획은 검증 대상 파일별 **DB 상대 경로, 역할(`reference` 또는 `current`), 논리 크기, SHA-256**을 계획 SQLite의 `reference_snapshot` 테이블에 저장합니다. 대상은 기존 전체 검증 해시에 포함되는 참조 JSON/JSONL 및 현재 인덱스의 미디어 청크입니다. 원본 사진·관리 사진의 바이너리는 이 스냅샷에 저장하지 않습니다. 해시는 기존 읽기 과정에서 함께 계산하며 파일을 다시 읽지 않습니다. 목록과 비교는 SQLite 및 순차 읽기로 처리합니다.

`db-prune-apply` 또는 `db-prune-plan --resume`에서 전체 검증 해시가 달라지면 **삭제를 시작하지 않고** 추가(`added`)·삭제(`removed`)·내용 변경(`content_changed`) 건수와 파일명을 출력합니다. 크기가 같더라도 SHA-256이 다르면 내용 변경으로 진단하며, 수정 시각만 바뀐 파일은 내용 변경으로 취급하지 않습니다. 화면에는 최대 20건을 표시하고, 전체 내역은 계획 파일 옆에 고유 이름의 `계획파일명.changes-*.jsonl`로 저장합니다.

```text
변경 진단: 추가 1개 · 삭제 0개 · 내용 변경 1개
전체 변경 내역(JSONL): /var/tmp/photo-db-prune-new.sqlite.changes-xxxx.jsonl
추가 [reference]: "sources/new.json"
내용 변경 [reference]: "config.json"
```

보고서 각 줄에는 `path`, `role`, `reason`, `before`, `after`가 있으며 이전·현재의 `size`와 `sha256`을 확인할 수 있습니다. 진행 로그의 `reference_diagnostics`에도 건수와 보고서 경로를 저장하며 종료 요약에 보고서 경로를 출력합니다. 보고서는 실패마다 별도로 생성되며 자동 삭제하지 않습니다. 진단은 변경 원인 프로세스나 사용자까지 추적하지 않으며, 잘못된 JSON·읽기 실패 등으로 검증 목록 구성이 완료되지 못한 경우에는 해당 오류가 우선 출력됩니다.

**이전 버전에서 만든 계획에는 파일별 스냅샷이 없습니다.** 전체 해시가 일치하면 기존처럼 사용할 수 있지만, 불일치하면 상세 진단 불가 안내 후 중단합니다. 과거 기준 정보를 현재 값으로 덮어쓰지 않습니다. 상세 진단을 사용하려면 기존 계획을 보존하고 새 파일명으로 계획을 생성해야 합니다.

```bash
# BerePi 저장소 루트에서 실행. 기존 DB 경로는 그대로 유지합니다.
git pull
DB=/home/tinyos/devel/BerePi/apps/photo_browser/db
PLAN="/var/tmp/photo-db-prune-$(date +%Y%m%d-%H%M%S).sqlite"

# 새 계획 생성 전 서버와 다른 DB 수정 작업을 중지하세요.
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --progress-display pretty

# 삭제 예정 용량과 마지막 줄의 plan_id 확인
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-status \
  --plan "$PLAN" --progress-display pretty

# 확인한 새 계획 ID를 입력. 불일치 시 변경 진단이 자동 실행됩니다.
PLAN_ID='위에서_확인한_새_plan_id'
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-apply \
  --plan "$PLAN" --confirm "$PLAN_ID" --server-stopped --progress-display pretty

# 오류 출력의 실제 보고서 경로를 지정해 전체 변경 목록 확인
cat /var/tmp/photo-db-prune-new.sqlite.changes-xxxx.jsonl
```

별도의 진단 옵션은 필요하지 않습니다. 사전 검증은 위 JSON 캐시 정책을 따릅니다. 변경 파일 진단 자체가 검증을 생략하지는 않습니다. 변경을 확인한 뒤에는 DB 수정 작업을 중지한 상태에서 새 계획을 생성하고 그 계획 ID로 적용하세요. 새 계획 생성에는 기존과 같은 검증 시간이 필요합니다.

### DB prune apply 중단 후 재개와 누적 처리 수

`db-prune-apply`는 같은 DB·계획·확인 ID로 다시 실행하면 **파일별 상태에 따라 미처리 대상부터 자동 재개**합니다. 삭제 완료·누락 확인·적용 중 보존 판정이 확정된 행은 건너뜁니다. 새 계획을 만들거나 `--resume`을 붙일 필요가 없습니다. 서버 종료 확인과 현재 DB·복구 참조 검증은 재개 시에도 수행합니다.

```bash
# 중단 후에도 이 apply 명령을 그대로 다시 실행
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-apply \
  --plan "$PLAN" --confirm "$PLAN_ID" --server-stopped \
  --progress-display pretty --progress-interval 5
```

상단의 삭제 대상 줄 바로 위에 누적 처리 수를 표시하며, 재개한 실행에는 이전 상태를 추가로 표시합니다. 예:

```text
이전 실행 재개 · 직전 실행 처리 2,000개 · 중단 시 미확정 100개 (재확인)
현재까지 처리 7,030개 · 이전 실행까지 7,000개 + 이번 실행 30개
이번 삭제 대상 5,000개 · 예상 용량 1.25 GiB
```

처리 수는 실제 삭제뿐 아니라 삭제 대상의 재검증 후 보존·이미 없음 확정도 포함합니다. 처음 계획을 만들 때부터 보존 판정된 JSON은 apply 처리 수에 포함하지 않습니다. 이전·누적 수는 계획 SQLite의 파일별 확정 상태를 기준으로 계산하고, 직전 처리 실행의 기준점은 `last_apply_run`에 보관합니다. 진행 로그에는 `apply_previous_processed_files`, `apply_previous_run_files`(이전 버전 기록에 기준점이 있으면 제공), `apply_previous_inflight_files`, `apply_cumulative_processed_files`, `apply_remaining_scope_files`, `apply_resuming`을 기록합니다.

매 배치 최대 100개를 삭제 중 상태로 먼저 기록한 뒤 처리하고, 처리 결과와 실행 체크포인트를 함께 커밋합니다. Ctrl+C·SIGTERM·처리 오류에서는 현재 배치의 확정 결과도 저장합니다. Ctrl+C·SIGTERM은 원래 종료 코드 130·143을 유지하며, 다음 실행은 저장된 결과를 사용합니다. 강제 종료·전원 차단에서는 최신 커밋 이후 작업이 확정되지 않을 수 있습니다. 이 경우 삭제 중이던 행을 `미확정`으로 따로 표시하고 실제 JSON의 존재·내용을 재확인하여 복구합니다. 삭제가 이미 끝난 JSON을 다시 삭제하지 않으며 완료 여부를 임의로 추정하지 않습니다.

최종 결과 집계 도중 중단되었다면, 다음 실행에서 파일 처리는 확정된 상태를 유지하고 결과 집계를 다시 완료합니다. 기록된 체크포인트와 파일 상태가 다르면 파일별 확정 상태를 우선합니다.

### DB prune 대상 JSON 개수만 확인

아래 명령은 **BerePi 저장소 루트**에서 실행합니다. `$DB`는 실제 JSON DB 폴더로 바꾸고, `$PLAN`은 새 계획을 만들 때는 새 파일 경로, 이어서 실행할 때는 기존 계획 경로를 지정하세요. 계획 파일은 DB·소스·관리 디렉토리 밖에 둡니다.

```bash
DB=/실제/DB/경로
PLAN=/var/tmp/photo-db-prune.sqlite
```

검사·삭제 전에 `--count-only`로 `--under` 범위(기본 `media`)의 전체 JSON 파일 수를 확인할 수 있습니다. 대상 JSON 내용을 읽거나 사진 해시를 계산하지 않으며 서버 종료와 `--plan` 지정도 필요하지 않습니다. 현재·보호 청크도 포함하므로 **삭제 가능한 파일 수와는 다릅니다**. 서버 실행 중에는 집계 도중 파일이 변경되어 이후 검사 개수와 달라질 수 있습니다. RAM·집계 진행 상황과 별도 `photo-db-prune-count-<DB식별자>.progress.log`도 표시합니다.

```bash
# media 아래 JSON 전체 개수만 확인 (계획 파일 불필요)
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --count-only --progress-display pretty --progress-interval 5

# 특정 범위의 JSON 개수만 확인
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --count-only --under media/photo_box/tinyos/2024/01 --progress-display pretty

# 중단한 검사 계획에서 전체·이미 검사한 개수·남은 개수 확인
# 아래 media는 기존 계획의 --under 값과 같아야 함
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --count-only --plan "$PLAN" --resume --under media --progress-display pretty
```

stdout JSON 결과에서 다음 항목을 확인합니다.

| 항목 | 의미 |
| --- | --- |
| `total_json_files` | 지정 범위에서 발견한 전체 JSON 파일 수 |
| `already_planned_json_files` | `--resume`일 때 기존 계획에 기록된 현재 파일 수 (일반 조회는 0) |
| `remaining_json_files` | 전체에서 이미 기록된 파일을 제외한 남은 검사 대상 수 |
| `invocation_json_files` | 남은 대상에 `--max-files` 한도를 적용한 이번 검사 대상 수 |
| `progress_log` | 집계 진행 로그의 실제 경로 |

전체 집계는 `--max-files`와 무관하게 끝까지 진행합니다. 이어하기 조회에는 기존 계획과 동일한 `--under`를 지정하세요. 삭제를 시작한 계획은 `db-prune-status --plan "$PLAN"`에서 미처리 삭제 후보를 확인합니다. 실제 계획 생성 시에는 기존처럼 `--plan`과 `--server-stopped`를 지정합니다.

#### 두 터미널에서 계획 생성과 개수 조회를 동시에 실행하기

두 터미널을 모두 BerePi 저장소 루트에서 열고, 각각 같은 실제 DB 경로를 지정합니다.

**터미널 1 — 정리 계획 생성.** DB·원본·관리 폴더 밖에 아직 존재하지 않는 계획 파일 경로를 지정합니다. `--server-stopped`는 해당 DB를 사용하는 내장 웹 서버의 정상 종료를 허용합니다. 이 단계는 삭제 후보를 검사해 계획을 저장합니다.

```bash
DB=/실제/DB/경로
PLAN=/var/tmp/photo-db-prune.sqlite
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --under media
```

**터미널 2 — 전체 개수 조회.** 터미널 1에서 검사가 진행되는 동안 아래 명령을 실행합니다.

```bash
DB=/실제/DB/경로
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --count-only --under media
```

두 번째 명령은 계획 파일을 열거나 DB 잠금을 잡지 않습니다. 결과의 `total_json_files`는 현재 `media` 아래의 전체 JSON 파일 수이며, 삭제 후보 수는 터미널 1의 계획 결과에서 확인합니다. 같은 디스크를 동시에 읽으므로 검사 속도는 느려질 수 있습니다.

#### 계획을 이어서 검사할 때 진행률 읽기

`db-prune-plan`은 첫 전체 집계가 끝나면 대상 JSON 수를 계획 파일에 저장합니다. `--resume`으로 재개하면 다시 집계한 뒤 터미널과 진행 로그에 다음과 같이 표시합니다.

```text
단계: plan · 처리 10,000/300,000 (3.33%)
최초 1,000,000 · 현재 전체 1,000,000 · 이전 완료 700,000
누적 완료 710,000 (71.00%) · 남은 290,000개
```

누적 진행률은 현재 범위에 있는 이전 완료 파일과 이번에 검사한 파일을 합해 현재 전체 수로 나눕니다. 최초 개수가 없는 기존 계획은 첫 재개 시점의 전체 수를 저장하고 `최초(재집계)`로 표시합니다. `--max-files`를 사용해도 전체 수를 확인하기 위해 범위 전체를 먼저 열거합니다. 단계별 처리율과 종료 예상 시각은 이번 실행 범위 기준입니다.

### DB prune 자동 메모리 관리

`db-prune-plan`과 `db-prune-apply`는 옵션 없이도 자동 메모리 예산을 사용합니다. 전체 사진 메타데이터·보호 경로·정렬할 참조 경로는 임시 SQLite에 저장하고, 최근 사진 조회·청크 판정·파일 검증 결과만 하나의 바이트 단위 LRU 캐시에 보관합니다. 사진 파일 해시는 1 MiB씩 읽습니다. 임시 SQLite는 시스템 임시 폴더에 생성되어 정상 종료·오류·Ctrl+C 시 제거되며 충분한 디스크 여유가 필요합니다. 강제 종료로 남은 임시 폴더는 실행 중인 작업이 없는지 확인한 후 제거할 수 있습니다. 영구 SQLite 계획은 그대로 유지합니다.

초기 예산은 실제 가용 메모리에서 안전 여유(실행 한도의 5%, 최소 32 MiB·최대 512 MiB)를 제외한 값의 20%입니다. 실행 한도의 10%, 기본 최대 1 GiB도 함께 적용하며 메모리를 미리 할당하지 않습니다. Linux는 `MemAvailable`, 현재 cgroup과 확인 가능한 상위 cgroup의 v1/v2 한도·사용량, v2 `memory.high`, 프로세스 주소 공간 제한을 함께 확인합니다. macOS는 `vm_stat`의 여유·비활성·추측 페이지를 이용한 보수적 추정값, Windows는 시스템 가용 RAM·주소 공간을 사용합니다. Windows Job Object 등 별도 실행 제한은 자동 감지하지 않습니다. 지표 확인이 불가능하면 최대 32 MiB로 제한하고 자동 확대하지 않습니다.

약 2초 간격으로 상태를 확인합니다. 메모리 압력이 높거나 안전 예산이 기존보다 20% 이상 줄면 캐시를 빠르게 축소하고, 30초 동안 안정적이면 최대 32 MiB씩 확대합니다. Linux PSI `full avg10 >= 1` 또는 `some avg10 >= 10`도 축소 조건입니다. 예산에는 SQLite 두 연결의 페이지 캐시 목표 합계 1 MiB를 우선 배정하고 남은 범위를 Python 캐시로 사용합니다. Python 객체 크기와 컨테이너 비용을 추정하며, 단일 항목이 예산보다 크면 캐시에 넣지 않습니다. SQLite mmap은 끄고 임시 정렬은 디스크를 사용합니다.

```bash
# 새 계획 생성: 자동 RAM 예산 + 상단 RAM/캐시 표시, 5초마다 갱신
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --progress-display pretty --progress-interval 5

# 사용자 상한 지정 예시: 캐시를 최대 256 MiB까지 사용 (자동 안전 범위도 적용)
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --memory-budget-mib 256 --progress-display pretty

# 중단한 검사 이어하기: 기존 계획 경로와 기존 --under를 사용
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --resume --under media \
  --memory-budget-mib 256 --progress-display pretty

# 계획 상태·plan_id 확인 후, 미처리 삭제 후보 실행 또는 삭제 이어하기
python3 apps/photo/photo_browser/cli.py db-prune-status --plan "$PLAN"
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-apply \
  --plan "$PLAN" --confirm "출력된_plan_id" --server-stopped \
  --memory-budget-mib 256 --progress-display pretty

# Bash 도우미에서도 RAM 상한·상단 표시 사용 가능 (검사·계획만 수행)
bash apps/photo/photo_browser/db_prune.sh plan --db "$DB" --plan "$PLAN" \
  --memory-budget-mib 256 --progress-display pretty
```

위 명령들은 용도별 예시입니다. 새 계획 생성은 존재하지 않는 계획 경로를 사용하고, 기존 검사 계획은 `--resume`으로 이어갑니다. 삭제를 시작한 계획은 `db-prune-apply`로 이어가며 `--resume`을 붙이지 않습니다. `--server-stopped`는 내장 서버의 정상 종료를 허용하는 옵션입니다. RAM 지표는 실행 중인 CLI 프로세스의 값이며, 수정된 화면은 새로 실행한 명령부터 적용됩니다.

상단에는 다음과 같이 RAM과 캐시가 별도 줄로 표시됩니다(숫자는 예시).

```text
RAM 사용(RSS): 384.0 MiB · 가용: 4,096.0 MiB
캐시: 96.0/256.0 MiB · automatic_initial
```

RSS는 프로세스가 실제로 사용하는 물리 메모리이며, 캐시 사용량보다 클 수 있습니다. 가용 메모리는 실행 환경의 제한을 반영한 추가 사용 가능량입니다. 지표를 읽을 수 없거나 캐시 예산을 준비 중이면 `?`로 표시합니다. 기본 `auto`도 일반 터미널에서는 같은 상단 표시를 사용하며, 파이프·파일 출력에서는 고정 화면 대신 stderr 진행 로그를 사용합니다. JSON 개수 확인의 `--count-only`는 `cli.py`에서 사용하며 Bash 도우미에는 해당 옵션을 전달하지 않습니다.

`db-prune-apply`와 `db_prune.sh`에도 `--memory-budget-mib`를 사용할 수 있습니다. 이는 **캐시 상한이며 전체 프로세스 RAM의 강제 제한이 아닙니다**. 현재 인덱스와 JSON 청크는 한 파일씩 제한적으로 파싱하며 `--max-json-mib`도 유지됩니다. JSON은 파일 크기의 8배와 32 MiB 여유를 기준으로 메모리 확보 가능성을 사전 검사합니다. 이는 추정치이므로 Python 객체·할당기·OS 사용량까지 정확히 보장하지는 않습니다. 캐시를 비워도 RAM이 즉시 OS에 반환되지 않을 수 있습니다. 가용 메모리가 8 MiB 미만이거나 JSON 파싱 여유가 부족하면 오류로 중단하며, 같은 계획을 plan의 `--resume` 또는 apply로 이어서 실행할 수 있습니다. 계획 생성 이전에 중단되었다면 새 계획 명령을 실행하세요.

기존 5초 진행 로그의 `memory` 객체에는 `rss_bytes`, `total_bytes`, `available_bytes`, `effective_limit_bytes`, `cache_budget_bytes`, `cache_used_bytes`, `sqlite_cache_limit_bytes`, `cache_entries`, `cache_hits`, `cache_misses`, `cache_evictions`, PSI 값, `metrics_source`, `adjustment`, `critical`을 기록합니다. 상단 고정 화면은 로그 경로 바로 아래에 **RAM 사용(RSS)·가용 메모리**와 **캐시 사용량/예산**을 각각 전용 줄로 계속 표시합니다. 초기 준비·서버 종료 대기 단계부터 표시하며, 긴 파일 처리 중에도 기본 5초마다 갱신합니다(`--progress-interval`로 조정). 일반 stderr 출력에도 같은 메모리 정보를 표시합니다. 로그 순환 개수·용량 제한은 그대로 적용됩니다.

### 로그 확인 방법

<a id="db-prune-logs"></a>

#### DB prune · DB 파일 중복 용량 확인/제거

**터미널에서는 pretty stdout 화면이 자동 적용됩니다.** 상단 10줄(계획 집계 완료 후 12줄)에 로그 파일 경로·RAM 사용량·캐시 사용량·시작/현재 시각·단계·처리 경로·진행률·경과 시간·종료 예상을 고정하고, 일반 stdout/stderr 출력과 최종 결과는 그 아래에서 스크롤합니다. 기본 5초 주기 로그 기록 때 상단 표시도 갱신됩니다. 처리 항목은 직전에 표시한 항목과 최신 항목, 두 줄을 유지합니다. 새 항목은 아래에 나타나고 기존 항목은 위로 이동하며 가장 오래된 항목은 사라집니다. 각 줄 맨 앞에는 이번 실행의 파일 처리 개수를 표시합니다(이어하기 시 0부터 시작, 해시 바이트 수와 구분). 같은 파일·개수의 반복 갱신은 이전 항목을 밀어내지 않습니다. 이 두 줄은 화면 갱신 시점의 상태이며 모든 파일의 개별 이력은 아닙니다. plain 출력도 맨 앞에 파일 처리 개수를 표시합니다. 종료·오류·Ctrl+C 시 스크롤 영역과 출력 스트림을 복원합니다. 좁은 화면·ANSI 미지원 터미널에서는 일반 출력으로 전환합니다.

```bash
# 터미널 상단 고정 화면 명시 (TTY에서 사용)
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --progress-display pretty

# 기존 stderr 진행 로그 방식 사용
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --progress-display plain
```

기본 `--progress-display auto`는 stdout/stderr가 모두 터미널일 때 상단 고정 화면을 사용합니다. 파이프·파일 저장에서는 stdout JSON을 유지하며, `pretty`를 지정해도 stdout이 터미널이 아니면 ANSI 코드를 출력하지 않습니다. 화면 표시 방식과 무관하게 진행 로그 파일은 계속 자동 저장합니다. `db_prune.sh`에도 같은 옵션을 사용할 수 있습니다.

`db-prune-plan`과 `db-prune-apply`는 시작부터 진행 로그를 자동 저장하고, 별도 스레드에서 기본 **5초마다** stderr와 파일에 현재 상태를 기록합니다. 검사 대상이 1,000개 이상이어도 자동 저장하며 작은 작업에도 적용합니다. 해시 읽기·디렉토리 순회·참조 검사에 오래 걸려 콜백이 오지 않아도 마지막 단계·처리 경로와 현재 시각·경과 시간을 출력합니다. 정상·부분 완료, 오류, Ctrl+C 때도 종료 상태를 기록합니다. stdout은 최종 JSON 결과로 유지합니다.

**로그 저장 옵션은 필수가 아닙니다.** 아래처럼 기존 검사 명령만 실행해도 자동 저장됩니다. 이 명령은 검사·삭제 계획만 만들며 실제 JSON을 삭제하지 않습니다. `--server-stopped`는 실행 중인 해당 DB의 내장 서버를 작업 중지·저장 후 정상 종료하도록 허용합니다.

```bash
DB=/실제/DB/경로
PLAN=/var/tmp/photo-db-prune.sqlite
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped
```

기본 파일은 계획 파일과 같은 폴더의 `photo-db-prune-<DB경로 식별자>.progress.log`이며 시작 안내와 결과의 `progress_log`에 정확한 경로를 출력합니다. 같은 DB·폴더에서는 새 계획 이름을 써도 로그 파일 이름을 재사용합니다. 기본은 **현재 파일과 `.1`~`.4`, 총 최대 5개**로 순환하며 파일당 1 MiB, 전체 약 5 MiB로 제한합니다. `--progress-log-files 1`은 이력을 누적하지 않고 현재 상태 JSON 한 개만 원자적으로 덮어쓰며 기존 순환 백업을 제거합니다. 중복 기록 방지를 위한 `.lock` 파일은 별도이며 0바이트(Windows는 최대 1바이트)입니다.

```bash
# 진행 이력을 최대 5개 파일로 유지 (검사·계획만 수행)
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --progress-interval 5 \
  --progress-log /var/tmp/photo-db-prune.progress.log --progress-log-files 5

# 현재 상태 한 파일만 유지
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped \
  --progress-log /var/tmp/photo-db-prune.progress.log --progress-log-files 1

# 실행 중 다른 터미널에서 확인 (순환으로 파일이 교체되어도 추적)
tail -F /var/tmp/photo-db-prune.progress.log
```

**로그 파일 위치는 실행 시작 시 stderr에 출력됩니다.** 예를 들어 위의 1개 파일 모드는 다음처럼 표시됩니다.

```text
DB prune 진행 로그: /var/tmp/photo-db-prune.progress.log · 최대 1개 파일
```

경로를 지정하지 않았으면 시작 안내에 나온 실제 `photo-db-prune-<DB경로 식별자>.progress.log` 경로로 `tail -F`를 실행하세요. 최종 JSON의 `progress_log`에도 같은 경로가 있습니다. 현재 상태 1개 파일 모드에서는 다음처럼 JSON을 보기 좋게 확인할 수도 있습니다.

```bash
python3 -m json.tool /var/tmp/photo-db-prune.progress.log

# SQLite 계획에 저장된 검사·보존·삭제 건수도 별도 조회
python3 apps/photo/photo_browser/cli.py db-prune-status --plan "$PLAN"
```

apply에도 같은 로그 옵션을 지정할 수 있으며 `db_prune.sh`도 `--progress-log`, `--progress-log-files`, `--progress-log-mib`, `--progress-interval`을 전달합니다. `--progress-log-mib`는 순환 파일 하나의 크기 한도(1~64 MiB, 기본 1)입니다. 로그는 DB·원본·관리 디렉토리 밖에 저장하며 기존 일반 파일을 로그로 덮어쓰지 않습니다. 필수 로그를 만들거나 계속 저장할 수 없으면 오류로 중단합니다. 상태 조회 전용 `db-prune-status`는 로그를 생성하거나 변경하지 않습니다.

각 줄은 JSON으로 시작·현재·종료 시각(KST), 실행 상태, 단계, 처리 경로, 단계별 수치, 이번 실행의 JSON 처리 수·전체 수·진행률, 경과 초·분, 예상 남은 시간·총소요·종료 시각을 기록합니다. 예상은 최근 최대 100개 완료 항목의 처리 속도로 계산하며 기본 10개 표본부터 표시합니다. 참조 확인·대상 개수 집계처럼 전체 수가 아직 없거나 표본이 부족하면 `null`과 계산 대기 사유를 기록합니다. 현재 단계가 기존 속도보다 오래 걸리면 예상 시각을 확정하지 않고 재산정을 기다립니다.

plan은 대상 JSON 수를 먼저 집계한 뒤 검증하며, resume에서는 이미 계획에 기록된 경로를 빼고 셉니다. `--max-files`를 지정하면 **이번 실행 한도 기준** 진행률·예상 시간입니다. 부분 완료의 100%는 DB 전체 정리가 끝났다는 뜻이 아닙니다. apply의 수치는 삭제뿐 아니라 재검증 후 보존·부재 확인까지 포함한 처리 후보 수입니다. 사전 참조 확인 등 전체 실행의 모든 단계를 합친 확정 종료 시각은 보장하지 않습니다.

### 결과와 주의 사항

#### plan 검증 결과 재사용으로 apply 속도 개선

현재 버전에서 만든 계획은 과거 JSON의 파일 상태(장치·파일 ID·크기·수정 시각·ctime),
현재 사진 항목과의 연결, 실제 원본·managed 파일의 SHA-256 검증 기록을 SQLite 계획 안에 저장합니다.
같은 사진 묶음의 연결 정보는 공유 저장하여 과거 JSON마다 전체 항목 목록을 반복 저장하지 않습니다.

`db-prune-apply`는 기본적으로 이 기록을 재사용합니다. 현재 DB·설정·작업/복구 참조의 내용은
매 실행마다 검사하며, 계획 이후 변경됐으면 삭제하지 않습니다. 이 검사를 통과한 뒤에는:

- 파일 상태가 같은 과거 JSON은 다시 읽거나 파싱하지 않고 plan의 메타데이터 비교 결과를 재사용합니다.
- 해당 사진의 원본·managed 경로와 존재·일반 파일 여부·링크/정션 여부·허용 위치·파일 상태는 다시 확인합니다.
  저장된 상태가 같은 실제 사진은 SHA-256 계산을 생략하고, 변경된 사진만 내용을 다시 읽습니다.
- JSON의 파일 상태가 달라졌으면 내용을 읽어 계획의 SHA-256과 비교합니다. 내용이 달라진 JSON은 삭제하지 않습니다.
  내용은 같고 시각만 바뀌었으면 메타데이터와 실제 사진 검증 후 삭제할 수 있습니다.
- 실제 사진이 달라져 해시가 일치하지 않거나 원본/managed를 검증할 수 없으면 과거 JSON을 보존합니다.
  삭제 직전 과거 JSON의 파일 상태도 다시 확인합니다.

검증 기록은 계획에 남으므로 apply를 중단하고 다시 실행할 때도 재사용합니다. 기존 명령을 그대로
사용하면 적용됩니다. **이전 버전에서 이미 만든 계획에는 JSON 상태와 연결 기록이 없으므로 해당 항목은
전체 검증으로 처리**합니다. 기존 계획을 삭제하거나 수천만 개를 다시 plan할 필요는 없으며, 새 계획부터
모든 최적화 기록이 저장됩니다. 파일 ID가 제공되지 않는 경우에도 내용 검증으로 처리합니다.

파일 상태 비교는 파일시스템의 변경 정보에 의존합니다. 외부 도구가 내용과 변경 정보를 함께 복원하거나
신뢰할 수 없는 타임스탬프를 제공하는 저장소라면 아래 옵션으로 기존처럼 내용을 모두 검증하세요.

```bash
# 검증 캐시를 사용하지 않고 JSON과 실제 사진 내용을 다시 확인
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-apply \
  --plan "$PLAN" --server-stopped --confirm PLAN_ID --reverify-all

# 셸 스크립트에서도 같은 옵션 지원
bash apps/photo/photo_browser/db_prune.sh apply --reverify-all --db "$DB" --plan "$PLAN"
```

apply 결과와 `db-prune-status`의 `last_apply_verification`은 마지막 실행의
`json_reused`(내용 읽기 생략), `json_revalidated`(내용 재검증), `media_hash_reused`(저장된 사진 해시 검증 재사용),
`media_rehashed`(실제 사진 해시 재계산) 횟수를 표시합니다. 사진 해시 수치는 실제 파일 검증 기준이며,
같은 실행 안에서 메모리 캐시로 재사용한 반복 호출은 별도로 더하지 않습니다.
현재 DB·참조 확인, 파일 상태 조회, SQLite 갱신과 실제 unlink는 여전히 필요하므로 즉시 완료를 보장하지 않습니다.

- `counts.pending`: 삭제 전 검증을 통과한 후보 수·논리 용량. `counts.kept`: 보호 참조·고유 메타데이터·검증 불가 등으로 남긴 수입니다. `reason_labels`, `kept_samples`에서 사유를 확인합니다.
- `counts.deleted`: 삭제 완료. `recovered_deleted`: 중단 후 삭제 중 상태와 파일 부재를 확인해 정리한 기록. `already_missing`: CLI가 삭제하기 전에 이미 없었던 파일. `kept_after_change`: 계획 후 JSON 또는 실제 사진 검증 조건이 달라져 남긴 파일입니다.
- 계획은 DB·원본·managed 밖의 **단일 SQLite 파일**로 저장합니다. 수백만 개 후보를 메모리에 보관하지 않으며 검증 결과·삭제 상태를 디스크에 기록합니다. 계획 자체에도 디스크 공간이 필요합니다. 큰 규모에서는 계획 파일이 수 GiB가 될 수 있으므로 여유 공간을 확보하세요.
- plan은 실제 SHA-256을 위해 소스와 managed를 모두 읽으므로 시간이 오래 걸릴 수 있습니다. apply는 저장된 파일 상태가 같으면 검증 기록을 재사용하고, 변경되었거나 기록이 없는 파일만 내용을 읽습니다. 파일과 외부 NAS가 작업 도중 변경되지 않도록 유지하세요.
- 진행 상황은 stderr에 표시합니다. Ctrl+C 시 검사된 계획 또는 삭제된 부분을 저장합니다. 같은 apply 명령 재실행은 미처리 후보부터 진행하고, 삭제 중 끊긴 기록도 확인합니다. 예기치 않은 오류로 중단되어도 계획 파일을 버리지 말고 상태부터 조회하세요.
- 검사 후 삭제 실행 시 현재 인덱스·현재 청크·설정·작업/복구 기록을 다시 검사합니다. 이 정보가 계획 시점과 달라졌으면 전체 삭제를 거부하고 새 계획을 요구합니다. 각 후보와 실제 사진의 파일 상태를 확인하며, 바뀐 경우 내용을 다시 검증합니다. 후보 내용만 바뀌었거나 파일이 사라진 경우 해당 파일은 보존/부재 상태로 기록합니다.
- 삭제 작업은 현재 DB를 다시 저장하거나 소스·managed를 변경하지 않습니다. 논리 용량과 실제 확보 공간은 하드링크·파일시스템 특성 때문에 다를 수 있습니다. 진행 중 사진 파일을 별도로 이동·수정하지 마세요.
- `--max-json-mib`는 청크와 참조 문자열의 읽기 한도이며 기본 64 MiB입니다. 현재 미디어 메타데이터와 보호 참조는 임시 SQLite 인덱스에 저장하고, 항목·내용 비교·해시·검증 연결 정보의 메모리 캐시는 `--memory-budget-mib`의 적응형 예산을 공유합니다. 과거 세대 전체를 메모리에 올리지는 않습니다.

위 정리 명령은 `--server-stopped`로 대상 내장 서버의 정상 종료를 요청합니다. 자동 종료를 지원하지 않는 서비스와 다른 CLI 작업은 직접 종료하세요. 정리 후 웹서버를 다시 시작하여 사진 조회·검색과 필요한 이어하기/되돌리기를 확인하세요. 현재 병합은 변경된 청크만 저장하지만 기존에 누적된 과거 세대를 자동으로 삭제하지는 않습니다. 이전 버전에서 누적된 파일과 실제 변경으로 남은 이전 청크는 이 CLI에서 별도로 검증·정리합니다.

### 과거 메타데이터 차이 보고서와 검토 후 정리

`historical_metadata_not_covered`로 보존된 과거 JSON을 `db-metadata-review`로 비교할 수 있습니다.
기존 prune 계획을 읽기 전용으로 사용하고, 별도 SQLite 보고서와 같은 이름의 `.json` 보고서를 생성합니다.
이 단계는 과거 JSON을 삭제하지 않으며 실제 사진 해시를 다시 계산하지 않습니다.
현재 DB·작업·복구 참조가 일관되어야 하므로 review와 apply는 기존 prune과 같이 서버를 중단하고 잠금을 확보합니다.
`--server-stopped`는 대상 내장 서버의 정상 종료를 허용하며, 완료 후 자동으로 서버를 재시작하지는 않습니다.

```bash
# 저장소 루트에서 실행. 운영 중인 DB 경로는 실제 설정에 맞추세요.
CLI=apps/photo/photo_browser/cli.py
DB=/home/tinyos/devel/BerePi/apps/photo_browser/db
PLAN=/var/tmp/photo-db-prune-cached.sqlite
REPORT=/var/tmp/photo-metadata-review.sqlite
BACKUP=/data/photo-json-history-backup

# 1. 작은 범위부터 진단: 최대 1,000개, 최대 10분
python3 "$CLI" --db "$DB" db-metadata-review \
  --from-plan "$PLAN" --report "$REPORT" --server-stopped \
  --max-files 1000 --max-seconds 600

# 같은 보고서에 이어서 진단. 두 제한 중 먼저 도달하면 저장 후 종료합니다.
python3 "$CLI" --db "$DB" db-metadata-review \
  --from-plan "$PLAN" --report "$REPORT" --server-stopped \
  --resume --max-seconds 600

# 2. 보고서 검토: SQLite 경로 뒤에 .json을 붙입니다.
python3 -m json.tool "$REPORT.json" | less
```

JSON 보고서의 `summary`에는 `report_id`, 검사 완료 여부(`complete`), 분류별 수·용량,
핵심 일치 후보(`counts.pending`)와 보존 사유(`reasons`)가 있습니다.
`pending`은 메타데이터 기준 후보이며 실제 파일 검증을 마쳤다는 뜻은 아닙니다.
`differences`에는 다음 내용이 저장됩니다.

| 항목 | 의미 |
| --- | --- |
| `field` | `classification.category_id`, `classification.tags[]`, `locations[].path` 등 차이가 난 필드 |
| `kind` | 값 변경, 타입 변경, 필드 누락, 과거 목록 요소 누락, 현재 항목 부재 |
| `occurrences` | 해당 필드·유형 차이의 발생 건수. 여러 과거 세대에서 같은 사진이 반복 집계될 수 있음 |
| `json_files` | 해당 차이가 있는 JSON 파일 수. 한 파일은 여러 필드에 포함될 수 있음 |
| `examples` | 과거 JSON 경로, `media_id`, 과거 값(`old`), 현재 값(`current`) |

예제는 필드·유형별 기본 3개(`--examples 1~20`)이며, 값이 2,000자를 넘으면 `truncated` 표시와 함께 잘립니다.
태그 목록은 순서에 관계없이 과거 요소가 현재에 포함되는지 비교합니다. 위치 목록은 같은 역할의 현재 위치가
하나로 특정될 때만 `locations[].path`처럼 내부 차이도 표시하고, 여러 후보가 있으면 목록 전체를 예제로 남깁니다.
기존 prune처럼 `revision`, `last_seen_at`, 최상위 `verification`, 위치별 `status`·`verified_at`·`merge_verification`은 제외합니다.
필드별 건수의 합은 서로 다른 JSON 파일 수와 같지 않습니다. 보고서는 예제만 담으며 과거 정보 전체 보존은 백업 모드를 사용하세요.

**정리 기준:** 같은 `media_id`의 `SHA-256`과 `size_bytes`까지 같아야 합니다.
apply에서는 현재 원본과 available 상태 managed 파일의 실제 크기·SHA-256도 확인합니다.
청크 안의 모든 사진이 조건을 만족해야 그 과거 JSON을 정리합니다. 현재 항목 부재, 핵심 필드 불일치,
현재 인덱스·작업·복구 기록의 참조가 있는 청크는 보존합니다.
유지하는 최신 기록은 파일 수정 시각이 아니라 **현재 `index.json`이 참조하는 청크**입니다.
사진별 최신 기록이 여러 청크에 나뉘어 있어도 현재 청크 모두를 유지하며 현재 DB를 다시 저장하지 않습니다.

**삭제 직전 사진–현재 JSON 매칭 검사:** 현재 인덱스와 참조 청크의 해시를 사전 검증 결과와 대조하고,
각 과거 사진의 `media_id`가 어느 현재 청크에 남아 있는지 임시 SQLite 매핑으로 확인합니다.
그 현재 항목의 `SHA-256`·크기와 실제 원본·available managed 사진의 크기·SHA-256이 일치해야 합니다.
원본과 managed 각각 검증 가능한 로컬 파일이 하나 이상 있어야 하며 원격만 있거나 파일이 없으면 삭제하지 않습니다.
사진 해시는 검증된 파일의 상태가 같을 때 캐시를 재사용합니다. 현재 인덱스·청크도 상태가 같으면 검증된 해시를 재사용하고,
상태가 달라졌으면 내용을 다시 읽어 기존 해시와 비교합니다. 파일마다 사진 전체를 무조건 재해시하는 방식은 아닙니다.
사진 검증이 끝난 뒤 인덱스·해당 청크·사진 경로의 링크 여부와 파일 상태를 다시 확인하며,
백업 보관 시에는 백업 후 JSON 제거 직전에도 매칭 검사를 반복합니다. 외부 프로그램으로 파일을 변경하지 마세요.
하나라도 불일치·누락·검증 중 변경이 있으면 미처리 JSON을 유지하고 중단합니다.
보고서 SQLite의 각 `entries.match_evidence`에 검증 시각, 매칭 사진 수, 현재 인덱스 해시,
남겨 둔 청크 경로·해시와 매칭 증거 해시를 기록합니다. JSON 보고서에는 `match_examples`로 최대 3개 예제를 표시하고,
apply 매칭 실패 시 `last_match_failure`에 대상 경로와 원인을 남깁니다.

```bash
# 3. 보고서 검토 후, 출력된 실제 report_id를 지정합니다.
REPORT_ID=보고서에_표시된_report_id

# 권장: 과거 JSON을 복사·SHA 검증한 뒤 DB 안의 과거 사본만 제거합니다.
python3 "$CLI" --db "$DB" db-metadata-apply \
  --report "$REPORT" --confirm "$REPORT_ID" --accept-metadata-loss \
  --mode backup --backup-dir "$BACKUP" --server-stopped --max-seconds 600

# 백업 없이 과거 JSON을 영구 삭제하려는 경우에만 사용합니다.
# 위 backup 실행과 같은 보고서의 모드를 바꿀 수는 없습니다.
python3 "$CLI" --db "$DB" db-metadata-apply \
  --report "$REPORT" --confirm "$REPORT_ID" --accept-metadata-loss \
  --mode delete --server-stopped --max-seconds 600
```

`--accept-metadata-loss`는 과거 태그·분류·경로 등 현재와 다른 기록을 활성 DB 밖으로 제외하는 승인을 뜻합니다.
사진 바이너리, 원본 파일, managed 파일과 현재 인덱스·청크는 삭제하지 않습니다.
백업은 `$BACKUP/$REPORT_ID/media/...`에 원래 DB 상대 경로로 저장합니다.
백업은 압축하지 않으므로 같은 파일시스템에 보관하면 백업 삭제 전까지 전체 공간이 줄지 않습니다.
보고서 SQLite와 `.json` 파일도 함께 보관하세요. SQLite에는 파일별 해시·정리 상태·백업 시각이 기록됩니다.
과거 JSON을 원래 DB 상대 경로로 복사하면 그 과거 기록 파일을 다시 보관할 수 있지만,
이것만으로 현재 인덱스나 사진의 최신 분류를 과거 상태로 되돌리는 것은 아닙니다.

apply를 같은 인수로 다시 실행하면 완료한 항목은 건너뛰고 미처리·중단된 항목을 확인하여 이어갑니다.
review는 최대 100개 단위로 진행 위치와 집계를 함께 저장하며 Ctrl+C 시 마지막 저장 이후 최대 99개는 다시 검사할 수 있습니다.
시간 제한·개수 제한은 종료 코드 2, Ctrl+C는 130이며, 제한 없이 해당 범위를 마치면 0입니다.
시간 한도에는 사전 검사 시간이 포함되며 사전 검사·단일 JSON 처리는 한도를 초과할 수 있습니다.
현재 DB·설정·참조가 변경되면 기존 보고서의 review 재개와 apply는 거부하므로 새 보고서 경로로 다시 진단하세요.
진단 일부만 마친 보고서도 그때까지 확인된 후보에 apply할 수 있습니다.
계획·보고서·백업 경로는 DB·원본·managed와 겹치지 않아야 하며 링크·정션은 거부합니다.
파일이 바뀌거나 검증·백업에 실패하면 중단하며 미처리 원본 JSON을 보존합니다.

```bash
# 4. 백업 시각 기준 30일 이상 지난 파일의 삭제 미리보기 (실제 삭제 없음)
python3 "$CLI" --db "$DB" db-metadata-backup-purge \
  --report "$REPORT" --older-than-days 30 --max-files 1000

# 미리보기 확인 후 해당 백업만 영구 삭제
python3 "$CLI" --db "$DB" db-metadata-backup-purge \
  --report "$REPORT" --older-than-days 30 --max-files 1000 --confirm "$REPORT_ID" --server-stopped
```

백업 정리는 자동 예약되지 않으며 원하는 시점에 위 명령으로 실행합니다. 최소 보관 기간은 1일입니다.
파일 수정 시각 대신 백업 작업 기록의 UTC 시각을 기준으로 합니다. 보고서에 기록된 경로와 해시가 일치하는
백업만 삭제하며 다른 파일·디렉토리를 재귀 삭제하지 않습니다. 보고서 자체도 남습니다.
미리보기는 서버를 켠 상태에서 실행할 수 있으며 기간·백업 해시 기준 후보만 보여 줍니다.
실제 백업 삭제는 **그 시점의 현재 JSON과 실제 원본·managed 사진이 여전히 일치하는지** 위 매칭 검사를 다시 수행하므로
`--server-stopped`가 필요합니다. 대상 내장 서버를 정상 종료하고 잠금을 확보하며 자동 재시작하지 않습니다.
백업 이후 현재 태그·분류가 바뀌어도 핵심 필드와 실제 사진이 일치하면 삭제할 수 있지만,
현재 항목이나 실제 사진이 사라졌거나 바뀌었다면 백업을 보존합니다.
같은 보고서의 apply와 백업 삭제는 보고서 잠금으로 동시 실행을 막습니다.

## 원격 클라이언트 업로드 전 중복 확인

[client_preprep 사용법](client_preprep/README.md): 클라이언트에서 여러 사진 폴더의
SQLite 목록을 생성하고 SHA-256/크기만 서버에 보내 기존 DB의 동일 파일과 로컬 중복을
확인합니다. 원본 업로드 없이 업로드 후보 보고서를 만들 수 있습니다.

### DB prune 종료 요약과 telegram-send 알림

24시간 이상 걸린 작업은 기존 총 시간·소수 분과 함께 일 단위도 표시합니다. 예: `소요 시간: 41시간 34분 37초 (1일 17시간 34분 37초 · 2494.62분)`. 터미널과 telegram-send 메시지에 동일하게 적용됩니다.

검사·개수 조회·삭제가 끝나면 stdout의 최종 JSON과 별도로 stderr에 종료 요약을 출력합니다. 상단 고정 화면을 복원한 뒤 **종료 상태, 시작·종료 시각, 소요 시간, 처리 건수, 보존 사유, 실제 진행 로그 경로**를 다시 출력하므로 긴 결과 JSON 뒤에서도 경로를 확인할 수 있습니다. `ready`는 검사 완료·삭제 대기이며 실제 삭제 완료를 뜻하지 않습니다. `historical_metadata_not_covered`는 보존 사유로 표시합니다.

진행 로그의 마지막 JSON 레코드에도 `result_summary.counts`, `result_summary.reasons`, 종료 시각이 저장됩니다. 최종 stdout JSON의 `completion`에도 같은 종료 레코드가 포함됩니다.

```bash
# 마지막 종료 상태·결과 요약 확인 (출력된 실제 경로를 사용)
tail -n 1 /var/tmp/photo-db-prune-c230e1966a50.progress.log | python3 -m json.tool

# 기본: 종료 요약을 telegram-send로 전송
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --resume

# 전송을 끄고 터미널 요약·로그만 유지
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --resume --no-telegram-send
```

같은 사용자 계정에서 `telegram-send`를 설치하고 `telegram-send --configure`로 수신 대상 설정을 마쳐 두세요. 설치·설정 방법은 [telegram-send 공식 안내](https://github.com/rahiel/telegram-send)를 참고하세요. 기존 실행 명령에도 종료 알림이 기본 적용되며 `db-prune-apply`, `--count-only`에도 적용합니다. Bash 도우미도 각 검사·삭제 명령 종료 시 알림을 보내고 `--no-telegram-send`로 비활성화할 수 있습니다. `db-prune-status` 단순 조회는 전송하지 않습니다.

알림은 완료·부분 완료·오류·Ctrl+C·SIGTERM 종료 시 한 번 시도합니다. SIGKILL·전원 차단은 알릴 수 없습니다. 설정이 없거나 실행 파일을 찾지 못하거나 15초 안에 전송되지 않으면 stderr에 안내하고 실행 로그에 `notification_failed`를 남깁니다. 알림 실패는 원래 검사·삭제 결과와 종료 코드를 바꾸지 않습니다. 메시지는 최대 3,500자로 요약하고 로그 파일 전체는 전송하지 않습니다. 기존 `--notify-telegram`을 명시한 경우에는 아래 Bot API 방식을 사용하며 `telegram-send`로 중복 전송하지 않습니다.

### 전체 실행 명령 기록과 Bash 히스토리 전달

`app.py`의 서버 시작 명령도 `cli.py`와 같은 기록 모듈·SQLite 저장소를 사용합니다. 서버와 CLI를 합쳐 DB별 최근 **100개**를 보관하며, 두 진입점에서 같은 목록을 조회합니다. 별도 기록 기능을 중복 구현하지 않습니다.

```bash
# 서버 실행: 명령·인수·작업 디렉토리를 시작 시 즉시 기록
python3 apps/photo/photo_browser/app.py \
  --db /기존/DB/경로 --directory /var/www/html/webdav/media/tinymooo_photo \
  --port 7078 --root / --host 0.0.0.0 --nominatim-docker

# 서버·Docker를 시작하지 않고 같은 DB의 실행 기록만 조회
python3 apps/photo/photo_browser/app.py --db /기존/DB/경로 --history
python3 apps/photo/photo_browser/cli.py --db /기존/DB/경로 --history
```

`--db`를 생략하면 두 프로그램 모두 `PHOTO_BROWSER_DB` 또는 새 코드 옆 기본 DB를 기준으로 조회하므로, 기존 DB를 사용 중이면 같은 `--db`를 지정하세요. 로그인에 쓰는 `PHOTO_BROWSER_PASSWORD` 등 환경변수의 값은 자동 기록하지 않습니다. 명령을 다시 실행할 때 비밀번호 환경변수는 별도로 설정해야 합니다. 서버가 시작 도중 실패해도 시작 명령은 남고, `--history` 조회는 새 항목을 만들지 않습니다.

`source`나 Bash 보조 함수 없이 다음 명령만으로 최근 서버·CLI 실행 명령 100개를 최신순으로 조회할 수 있습니다. `apps/photo/photo_browser` 디렉토리에서는 `python3 cli.py --history`로 실행하세요.

```bash
# BerePi 저장소 루트에서 기본 DB의 최근 명령 조회
python3 apps/photo/photo_browser/cli.py --history

# 운영 DB를 명시하여 조회
python3 apps/photo/photo_browser/cli.py --db /home/tinyos/devel/BerePi/apps/photo/photo_browser/db --history
```

명령 히스토리는 `<DB 이름>.runtime-logs/command-history.sqlite`에 실행 시작 날짜·시각과 명령을 같은 항목으로 최근 **100개**까지 보관합니다. 101번째부터 가장 오래된 명령을 제거합니다. 첫 적용 시 기존 실행 로그의 최근 100개를 가져옵니다. `command-history --limit` 범위는 1~100입니다. 일별 실행 감사 로그(JSONL)는 별도 기록으로 기존 보존 방식을 유지합니다.

`--history`와 `command-history --format text`는 항목마다 `[2026-12-18T09:15:30+09:00] cd ... && python3 ...`처럼 저장된 시작 시각과 명령을 한 줄로 표시합니다. 시각은 기록 당시 시간대 오프셋을 포함합니다. 시각이 없는 이전 항목은 `[시각 기록 없음]`으로 표시합니다. 명령만 복사해 실행하려면 `command-history --format shell`을 사용하세요. 조회 자체는 기록하거나 실행하지 않습니다. `--history`는 하위 명령과 함께 사용하지 않으며 `command-history`의 `--limit`·`--format`으로 상세 조회할 수 있습니다.

`app.py`와 `cli.py`는 유효한 명령을 실행할 때 실제 Python 실행 파일·스크립트 경로·전체 인수를 stderr에 출력하고, DB 옆 `<DB 이름>.runtime-logs/YYYY-MM-DD.jsonl`의 시작·종료 기록에 `command` 객체로 저장합니다. DB prune은 진행 로그와 최종 결과의 `completion.command`에도 저장합니다. 기존 명령 그대로 사용할 수 있습니다.

```bash
DB=/home/tinyos/devel/BerePi/apps/photo/photo_browser/db
PLAN=/var/tmp/photo-db-prune.sqlite
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
  --plan "$PLAN" --server-stopped --resume

# 같은 DB에서 최근 실행 명령 5개 조회 (조회 명령 자체는 새로 기록하지 않음)
python3 apps/photo/photo_browser/cli.py --db "$DB" command-history --limit 5

# 가장 최근 명령을 작업 디렉토리 복원까지 포함한 Bash 문장으로 출력
python3 apps/photo/photo_browser/cli.py --db "$DB" command-history --limit 1 --format shell
```

`command.argv`는 실제 전달된 인수 배열이며 `$DB`, `$PLAN`은 값으로 확장되어 있습니다. `command.command_posix`는 이를 셸 따옴표로 재구성한 명령, `command.cwd`는 원래 작업 디렉토리, `command.replay_posix`는 해당 디렉토리로 이동한 후 실행하는 문장입니다. 조회 결과를 확인한 뒤 직접 실행하세요. `--token`, `--password`, `--api-key` 같은 민감 인수는 마스킹하므로 다시 실행할 때 필요한 값을 넣어야 합니다. 이 기능을 적용한 뒤 새로 시작하는 명령부터 저장되며, 과거 실행 로그에 없던 전체 인수를 복구하지는 못합니다.

**선택 사항: Bash 입력 원문까지 기록하기.** 일반 실행·`--history` 조회에는 아래 설정이 필요하지 않습니다. 입력 원문과 실제 실행 인수는 다릅니다. Python은 부모 Bash의 메모리 내 히스토리를 직접 조회할 수 없습니다. `DB=...; PLAN=...;`와 `$DB` 표현까지 포함한 입력 원문도 원하면, Bash에서 보조 함수를 불러와 실행하세요.

```bash
source apps/photo/photo_browser/cli_history.bash

# 가상환경을 사용한다면 필요에 따라 Python 경로 지정
# export PHOTO_BROWSER_PYTHON=/path/to/venv/bin/python3

DB=/home/tinyos/devel/BerePi/apps/photo/photo_browser/db; PLAN=/var/tmp/photo-db-prune.sqlite; photo_browser_cli --db "$DB" db-prune-plan --plan "$PLAN" --server-stopped --resume
```

함수는 현재 Bash의 `history 1`을 `PHOTO_BROWSER_SHELL_COMMAND` 환경변수로 자식 프로세스에 전달합니다. 원문이 전달되면 `command.shell_command`와 `shell_command_source: "bash_history"`로 구분해 저장합니다. `cli.py`는 전달받은 원문을 한 번 소비하여 다른 자식 실행에 그대로 상속되지 않게 합니다. 보조 함수는 로그인 설정·히스토리 파일·트랩을 변경하지 않습니다.

원문 전달은 **대화형 Bash에서 history가 켜져 있고 `HISTCONTROL`, `HISTIGNORE`가 비어 있을 때** 사용합니다. 필터가 현재 입력을 생략하면 `history 1`이 이전 명령일 수 있기 때문입니다. 기존 히스토리 정책을 바꿔도 되는 환경에서 원문 기록이 필요하다면, 실행 전에 별도 줄로 다음과 같이 설정할 수 있습니다.

```bash
HISTCONTROL=''
HISTIGNORE=''
set -o history
```

위 조건을 만족하지 않거나 Bash 이외의 셸이면 원문을 생략하고 실제 인수를 계속 기록합니다(`shell_command_source: "not_available"`). Bash 원문은 최대 16,384자이며 민감한 환경변수 대입·옵션 값은 마스킹합니다. 히스토리 문자열은 기록·조회용으로만 사용합니다. Python을 직접 호출한 경우 Bash의 `.bash_history` 파일을 추측해서 읽지 않으며, `command-history --format shell`은 항상 실제 인수에서 재구성한 명령을 출력합니다.

### 실행 및 명령 로그

`app.py`와 `cli.py`는 DB 디렉토리 옆의 `<DB 이름>.runtime-logs/YYYY-MM-DD.jsonl`에
시작·종료 시각(현지 시간대 포함), PID, 실행 ID, 종료 사유와 코드를 기록합니다.
Ctrl+C는 `ctrl_c`, SIGTERM은 `sigterm`으로 표시합니다. 강제 종료(SIGKILL)나 전원 차단은
종료 레코드를 남길 수 없습니다. 같은 실행 ID로 시작과 종료를 연결할 수 있습니다.

CLI 명령과 웹 변경 요청(POST/PUT/PATCH/DELETE)은 시작·끝의 프로세스 메모리(RSS),
시스템 RAM 사용률, 프로세스 CPU 시간, 시스템 네트워크 송수신 누적 바이트를 기록합니다.
종료 시 구간 평균 CPU 사용률(코어 하나가 100%)과 네트워크 바이트 차이도 기록합니다.
웹에서 백그라운드 작업을 시작하면 요청 기록은 HTTP 응답 시점까지이며, 스캔·병합 등의 작업은 작업 ID로 실행 전체 구간을 별도로 기록합니다.
동시 작업의 CPU와 같은 장치의 다른 네트워크 트래픽도 측정값에 포함됩니다.
웹 요청은 경로 패턴만 기록하며, 서버·CLI는 실행 이름과 마스킹된 실제 실행 인수·작업 디렉토리를 함께 기록합니다. 자원 측정에는
`python3 -m pip install -r requirements.txt`로 설치하는 psutil을 사용합니다.

DB 정리 검사(`db-prune-plan`, `--count-only` 포함)와 적용(`db-prune-apply`)의 종료
레코드에는 결과 JSON 또는 오류 내용도 기록합니다. 실행 환경에 `TELEGRAM_BOT_TOKEN`과
`TELEGRAM_CHAT_ID`를 설정한 뒤 `--notify-telegram`을 붙이면 완료, 부분 완료, 실패,
중단 시 종료 코드·소요 시간·결과 건수를 Telegram으로 보냅니다.

```bash
python3 apps/photo/photo_browser/cli.py --db "$DB" db-prune-plan \
    --plan "$PLAN" --server-stopped --notify-telegram
```

알림 전송 실패는 같은 실행 ID의 `notification_failed` 레코드로 남으며 명령의 종료 코드는 유지됩니다.
