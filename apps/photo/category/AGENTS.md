# 작업 위치와 원본

- 이미지 분류 기능의 개발과 수정은 `apps/photo/category`에서 진행한다.
- `apps/photo/forks/image-categorizer`는 upstream 원본 보관용 Git 서브모듈이다. 일반 기능 수정은 이곳에 적용하지 않는다.
- 원본: https://github.com/DrBenedictPorkins/image-categorizer
- 도입 커밋: `386fd89cc049bba836cfa3ee6fbda1dbc60261ed`
- 실행 코드, 템플릿, 설정 예시, 의존성 파일과 LICENSE를 가져왔다.
- upstream README.md와 SETUP.md를 참고용으로 보존했다. 이 문서의 샘플과 docs 경로는 `../forks/image-categorizer/`를 기준으로 찾는다.
- `.git`, 샘플 이미지, docs, 과거 실험 코드(sundry)는 작업 디렉터리에 포함하지 않았다.
- 상위 AGENTS.md의 변경 기록 규칙을 따른다.

원본까지 함께 받을 때는 저장소 루트에서 `git submodule update --init -- apps/photo/forks/image-categorizer`를 실행한다.
