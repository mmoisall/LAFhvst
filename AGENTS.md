# LAFhvst — 에이전트 지침

FastAPI + pywebview 데스크톱 앱(Windows, Python 3.11+). gallery-dl을 백엔드로 여러 사이트의 미디어를 주기 수집하고, 폴더·소스 트리·스케줄러·로그·원격 제어를 로컬 웹 UI에서 관리한다. `C:\Users\HUN\.pi\agent\AGENTS.md`의 공통 규칙 위에 이 파일이 적용된다.

## 환경

- 가상환경은 `.venv`. 항상 `.\.venv\Scripts\python.exe`로 실행하고 전역 python을 쓰지 않는다.
- 런타임 의존성 `requirements.txt`, 개발용은 `requirements-dev.txt`(`-r requirements.txt` + pytest·httpx).

## 검증

- 테스트: `.\.venv\Scripts\python.exe -m pytest` (현재 552건 수집).
- `tests/conftest.py`가 `server` import **전에** `LAF_DB_PATH`를 임시 경로로 지정한다. `server`를 먼저 import하는 테스트를 새로 만들면 실제 `lafhvst.db`를 건드린다.
- GUI 없이 띄우려면 `LAF_NO_GUI=1`.

## DB

- SQLite 단일 파일 `lafhvst.db`(gitignore 대상). 스키마를 바꾸기 전 `lafhvst.db.before-<작업명>`으로 복사해 두는 관례가 있다.
- 파괴적 마이그레이션은 백업을 남기고 진행하고, 되돌리는 방법을 결과에 함께 적는다.

## 구조

- `server.py`: FastAPI 라우트 대부분을 담은 단일 파일(약 230KB). 새 기능도 보통 여기에 붙는다.
- `core/`: database·browser_manager·gdl_executor·sites·post_index·remote_*·trash·notifier 등 백엔드 모듈.
- `frontend/` 웹 UI, `relay/` QR 페어링용 자체 릴레이, `tools/` 일회성 백필·점검 스크립트, `tests/` pytest.
- `data/`, `log/`, `relay/data/`, 다운로드 폴더(`<site> - <key> - <name>`)는 런타임 산출물이라 gitignore 대상이다.

## 소스 지칭

- 소스를 가리킬 때 숫자 id만 쓰지 않는다. 사용자는 id를 외우지 않으므로 항상 `사이트 - 이름`으로 쓰고, id는 필요할 때 괄호로 덧붙인다.
  - O: `twitter - GAMOU (소스 55)`, `pixiv - taracod (소스 60)`, `twitter - 쌈바챠✍`
  - X: `55`, `164가 실패`, `소스 60`, `그 소스`
- `name`이 URL이거나 비어 있으면 그대로 인용한다(`naver - https://blog.naver.com/idohj`). 이름으로 식별이 안 되면 `url` 또는 `key`를 함께 적는다.
- 목록·표에서는 `사이트 - 이름` 컬럼을 기본으로 두고 id는 마지막 열에 둔다.
- 코드·로그·테스트 출력의 원본 id는 그대로 인용해도 된다. 이 규칙은 사람이 읽는 문장에 적용된다.

## 빌드

- `.\build.ps1 -Version x.y.z` → `core/version.py` 갱신, PyInstaller onedir 빌드, `dist\LAFhvst-<version>-win64.zip` 생성.

## 에이전트 조율 (페이싱 학습)

- 프로파일별 요청 간격·랜덤 지연·쿨다운 패턴 학습값과 개입 기록은 `docs/agent-pacing.md` 계약을 따른다.
- 읽기: `GET /api/agent/pacing`(`cursor` 증분), 개입: `POST /api/profiles/{id}/pacing`, 판단 근거는 `POST /api/agent/journal`.
- 개입은 학습값을 덮지 않고 `pace_override` 로 우선 적용되며, `actor`/`reason` 이 이벤트·일지에 남는다.

## 과거 재조회 감사 (원격 소실)

- 스케줄러 틱이 수집 큐가 빈 뒤에만 감사 1건을 돌린다(`core/post_audit.py`). 예산·판정 규칙은 `docs/post-audit.md`.
- 읽기: `GET /api/agent/audit`, 즉시 실행: `POST /api/sources/{id}/audit`, 무시: `POST /api/audit/missing/{id}/ignore`.
- 감사 트래픽은 `profile_add_usage`/`egress_record_success` 에 적립되고 학습 이벤트에 `actor='audit'` 로 남는다.
- `gone` 은 "삭제"가 아니라 "원격 목록에서 사라짐"이다. 로컬 파일은 지우지 않고 `[DELETED]` 에 하드링크로 보관한다.

## 커밋

- 제목은 한국어 한 줄, 접두사 없이 변경 요약. 예) `픽시브 게시물 등급(xRestrict)을 판정 근거로 반영`.

## 스크래치 파일

- 저장소 루트의 `_tmp_*.py`, `_tmp_*.json`, `_tmp_*.txt`는 일회성 조사 스크래치다. 새로 만들 때도 `_tmp_` 접두사를 쓰고 커밋에 포함하지 않는다.
