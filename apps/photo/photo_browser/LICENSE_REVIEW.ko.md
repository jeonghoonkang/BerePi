# Photo Browser 직접 연동 제한 검토

2026년 12월 25일 · 대한민국 법 기준 · 검토 대상은 공개 `master`의 [558b66e9d](https://github.com/jeonghoonkang/BerePi/commit/558b66e9d2da6e1b184b6564c9a5d4de956c7899)와 로컬의 [한영 라이선스 초안](LICENSE)이다. 이 문서는 배포 판단을 위한 검토 기록이며 이용 조건을 추가하지 않는다.

## 판단

**권리자가 조건을 정할 수 있는 새 배포본에서 직접 연동을 무료 개인 사용 범위에서 제외하고, 이에 동의한 이용자에게 사전 서면 허가를 요구하는 방식은 가능하다.** 여기서 “상업적 사용”은 이 계약에서 정한 분류다. 개인의 비영리 행위가 법률상 당연히 영리 행위가 되거나, 호출 한 번으로 저작권 침해가 성립한다는 판단은 아니다. 특정 Photoshop 플러그인의 실제 동작을 조사한 결과도 아니다.

| 가정한 사례 | 제3조 적용 판단 |
|---|---|
| 이용자가 Photoshop 플러그인에서 검색 버튼을 눌러 Photo Browser API가 반환한 경로나 태그를 가져온다. | 새 조건에 동의한 이용자는 수익이 없어도 연동 전에 허가를 받아야 한다. 자동 호출도 같다. |
| 개인이 기존 사진이나 이미 내보낸 목록을 수동으로 연다. 이 과정에 Photo Browser 호출이 없다. | 직접 연동에 해당하지 않는다. 고객 사진 관리처럼 사업 목적이면 별도의 일반 상업적 사용 조항을 검토한다. |
| 독립 개발자가 호환 플러그인을 작성했지만 Photo Browser 코드를 포함하지 않았고 이용 조건에도 동의하지 않았다. | 고객의 동의만으로 개발자나 Adobe에 계약 의무를 부과할 수 있다고 단정할 수 없다. 개발자의 실제 설치·복제·배포 및 별도 계약을 확인한다. |
| 기존 BSD 사본으로 같은 검색을 수행한다. | 그 사본에 부여된 BSD 권리와 고지 의무를 확인한다. 새 파일만으로 직접 연동 제한을 소급하지 않는다. 별도로 동의한 서비스 계약이 있다면 해당 서비스 범위에서 검토한다. |

## 판단 근거와 한계

1. [저작권법 제46조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1033063209)는 저작재산권자가 이용 방법과 조건의 범위를 정할 근거다. 적법하게 설치한 뒤 사용 조건을 위반한 경우에는 계약상 책임과 복제권 침해를 구별해야 한다. [대법원 2017. 11. 23. 선고 2015다1017 등](https://www.law.go.kr/LSW/precInfoP.do?precSeq=186280)은 통상적인 실행에 수반되는 복제까지 침해로 보지 않았다. 반면 [대법원 2018. 11. 15. 선고 2016다20916](https://www.scourt.go.kr/sjudge/1542610301024_155141.pdf)은 추가 라이선스를 확보하는 효과가 있는 독립적 경제 가치의 일시적 복제를 다르게 판단했다. 두 판결 모두 이 앱의 API 호출 자체를 판단한 판결은 아니다.
2. [저작권법 제2조·제101조의2부터 제101조의4](https://www.law.go.kr/LSW/lsLinkProc.do?chrClsCd=010202&joLnkStr=%EC%A0%9C46%EC%A1%B0&lsNm=%EC%A0%80%EC%9E%91%EA%B6%8C%EB%B2%95&mode=11)에 비추어 구체적인 코드 표현, 인터페이스의 규약, 사적 복제 및 호환을 위한 제한적인 역분석을 구분해야 한다. 모든 API가 보호 대상에서 제외된다거나 모든 호환 작업이 허용된다고 단정할 수 없다. 개별 파일 경로나 태그를 반환했다는 사실만으로 개발자가 그 데이터의 권리를 취득하지 않는다. 대량·반복 추출은 투자 주체와 추출 범위 등에 따라 [데이터베이스제작자의 권리](https://law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1020155805)를 따로 검토해야 한다.
3. 사업자와 고객 사이의 약관에 해당한다면 [약관법 제3조](https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1029708921)의 명시·설명 의무와 [제6조](https://www.law.go.kr/LSW/lsLinkProc.do?chrClsCd=010202&datClsCd=010102&joNo=000600000&lsNm=%EC%95%BD%EA%B4%80%EC%9D%98+%EA%B7%9C%EC%A0%9C%EC%97%90+%EA%B4%80%ED%95%9C+%EB%B2%95%EB%A5%A0&mode=10&print=print)의 공정성이 쟁점이다. “무료 개인 사용” 안내만 본 이용자는 비영리 플러그인 호출에 별도 허가가 필요하다는 점을 예상하기 어렵다. 별도 강조와 동의 기록이 있어도 불공정한 조항의 효력이 보장되지는 않는다.

## 배포와 기여 이력

- [최초 확인 커밋](https://github.com/jeonghoonkang/BerePi/commit/db65c603b8697447eac0dc2c5ece1a8825c4de20)부터 위 기준 커밋까지 `apps/photo_browser`와 `apps/photo/photo_browser`를 수정한 커밋은 중복 제거 후 134개였다. 2026년 12월 5일 `ea48f3147`에서 `apps/photo`로 옮겼다가 `9460d70a1`에서 현재 경로로 이동했고, 사이에 해당 경로를 수정한 별도 커밋은 없었다.
- 134개 모두 [최상위 LICENSE](https://github.com/jeonghoonkang/BerePi/blob/558b66e9d2da6e1b184b6564c9a5d4de956c7899/LICENSE)의 Git 객체가 `ba4b3427e026cdd47161639cce8705115a177584`로 동일했다. 앱 전용 라이선스 이력은 찾지 못했다. 별도 약정이 없는 기존 공개본은 [BSD 2-Clause](https://opensource.org/license/bsd-2-clause)에 따라 상업적 이용과 재배포가 허용된 것으로 보는 것이 타당하다. 재배포 시 소스 또는 바이너리 배포 자료에 저작권 표시, 조건과 면책문을 보존해야 한다.
- 조회 시 공개 [릴리스](https://github.com/jeonghoonkang/BerePi/releases)와 [태그](https://github.com/jeonghoonkang/BerePi/tags)는 각각 0개였다. Git을 통한 공개 이력은 별도로 존재한다. [앱 표시 버전](https://github.com/jeonghoonkang/BerePi/blob/558b66e9d2da6e1b184b6564c9a5d4de956c7899/apps/photo/photo_browser/version_info.py)은 `2026.11.11.1`이다. 개별 다운로드, 외부 설치본, 비공개 계약 및 배포 패키지에 실제로 포함된 고지는 확인하지 못했다.
- Git 작성자 표기는 `jeonghoonkang` 114건, `Jeonghoon Kang` 19건, `TinyOS Lover (3PO_Kang)` 1건이다. 마지막 표기의 [커밋](https://github.com/jeonghoonkang/BerePi/commit/cff8f99c9e6f34fb12638464f92afe86c66a1896)은 요약 문서에 이미지 링크를 추가했다. GitHub 공개 커밋 API에서 두 경로의 SHA 집합을 대조했고, 134개 모두 작성자 계정이 `jeonghoonkang`으로 연결됐다. 계정 연결은 단독 저작권의 증명이 아니다.
- 저장소에서 해당 앱에 대한 기여자 계약이나 양도 증빙을 찾지 못했다. [저작권법 제9조·제45조·제48조](https://www.law.go.kr/LSW/lsLinkProc.do?chrClsCd=010202&joLnkStr=%EC%A0%9C46%EC%A1%B0&lsNm=%EC%A0%80%EC%9E%91%EA%B6%8C%EB%B2%95&mode=11)에 따라 업무상저작물, 양도 계약, 공동저작물 해당 여부를 구별해야 한다. 별도 권리자의 BSD 기여분을 조건에 맞게 포함하는 것과 그 부분의 기존 권리까지 제한하는 것은 다르다. [GitHub 약관 D.5·D.6](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service#d-user-generated-content)상 공개 저장소 내 열람·포크와 기여 당시 적용된 라이선스도 고려해야 한다. 외부 라이브러리, 샘플 사진, 첨부 이미지의 권리와 개별 기여 당시의 계약 원문까지 확인한 것은 아니다.

## 배포 전 조치

1. 새 조건으로 제공할 코드와 기존 BSD·제3자 부분을 구분하고 필요한 권한과 고지를 확보한다. 최초 적용 커밋, 새 버전, 라이선스 전문과 배포 파일 해시를 함께 기록한다. 상위 저장소 안내에도 앱별 적용 범위를 명시하거나 별도 배포한다.
2. 설치·연동을 허용하기 전에 비영리 직접 호출도 별도 허가 대상이라는 점을 눈에 띄게 설명한다. 동의 주체, 시각, 적용 버전 및 동의한 문안을 확인할 수 있게 한다. 서비스 운영자와 호출자가 다르면 각 계약 상대를 확인한다. 약관 동의 자체가 연동에 대한 서면 허가는 아니다.
3. 현재 변경은 문서 고지에 한정된다. 이용자의 실제 동의, 유료 제품의 무료판·복합 제품 분류, 해외 고객의 준거법과 강행규정은 확인되지 않았다. 실제 유료 계약이나 분쟁 대응 전에는 권리 증빙, 배포 과정과 호출 방식을 갖추어 해당 관할의 법률 검토를 받는 것이 좋다.
