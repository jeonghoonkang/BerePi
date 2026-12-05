# 사진 관련 앱

| 디렉토리 | 용도 |
| --- | --- |
| [photo_browser](photo_browser/README.md) | 사진·동영상 스캔, JSON DB, 관리 라이브러리 및 웹 브라우저 |
| [category](category/README.md) | 이미지 분류 기능 개발 |
| `forks/image-categorizer` | image-categorizer upstream 원본 서브모듈 |

Photo Browser는 `apps/photo/photo_browser`에서 실행합니다. 저장소 루트 기준 예:

```bash
python3 apps/photo/photo_browser/app.py --help
python3 apps/photo/photo_browser/cli.py --history
```

설치·실행·DB 관리 방법은 [Photo Browser README](photo_browser/README.md)를 참고하세요.

기존 운영 DB를 계속 사용하려면 새 코드에서도 `--db /기존/DB/경로`를 명시하세요. Git에서 제외된 DB·관리 라이브러리·가상환경은 다른 서버의 `git pull`로 자동 이동되지 않습니다. 기존 db-prune 계획을 이어갈 때도 계획에 기록된 DB 경로를 유지합니다.
