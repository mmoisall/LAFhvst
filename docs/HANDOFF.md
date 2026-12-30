# LAFhvst 작업 인수인계 (다른 세션 이어서 하기용)

> 프로젝트: `C:\Users\HUN\HUNcod\LAFhvst`
> 스택: gallery-dl 수집 엔진 + FastAPI 백엔드 + pywebview 데스크톱 UI
> 서버 실행: `python main.py --serve` (기본 http://127.0.0.1:17363)
> 전체 UI: `python main.py`
> 테스트: `.venv\Scripts\python.exe`, JS는 `node --check`, CSS는 중괄호 균형 확인

---

## 0. 한 줄 요약
구형 HVST를 현대화한 수집 매니저. 최근에는 **gdl 실행 옵션 제어(초단위 시점/수면/재시도/속도)**,
**메타데이터 JSON+YAML 격리 수집**, **상속 3색 표시**, **터치 DnD/컨텍스트 메뉴**, **대체경로(alt/cmb)**,
**통합 로그 탭**, **Settings 카드/모달 탭 UI**, **홈 대시보드 위젯 + 빠른 수집**, **게시물 추천 페이지**를 구현했다.
최근 세션: 게시물 추천 페이지(최근글/인기글/드문 업로더, 새 탭 `/recommend`) + 홈 위젯 유동 배치.
이전 세션: 홈 대시보드 위젯/빠른 수집/스케줄러 토글, `.metadata` 네이티브 격리(`-O` 플래그 정정),
YAML 토글 상속 버그 수정, 온라인 E2E 검증 완료.

---

## 1. 이번 세션에서 완료한 작업

### 1-1. 메타데이터 JSON + YAML 수집 (최근)
- **JSON(`.info.json`) 항상 생성 + YAML(`.yaml`) 선택 생성**
- `core/metadata.py` (신규)
  - `is_available()`, `to_yaml()`, `info_json_to_yaml()`, `convert_directory()`
  - `relocate_metadata(directory)`: 미디어 옆 JSON(`*.json`, `info.json`)을 `.metadata/<상대경로>`로 **이동 격리**
- `core/gdl_executor.py`
  - `build_command`: `--write-info-json` + `--postprocessor metadata -O mode=json -O directory=.metadata`
    → **미디어별 JSON + 루트 info.json 이 모두 `.metadata/` 로 직접 생성**됨
  - **중요(플래그 정정)**: 포스트프로세서 옵션은 `-O`(대문자) + **PP 이름 없는 평탄 키**를 써야 함.
    `-o metadata.mode=json`은 extractor 옵션으로 새서 무시되고(`-o`는 `ConfigParseAction` 분할),
    `-O metadata.directory=...`는 키가 그대로 들어가 `options["directory"]` 조회 실패함
    (`job.py:810-828`에서 `postprocessor-options`를 각 PP 옵션에 평탄 병합). json 모드는 기본값이라
    `-o metadata.mode=json`이 우연히 동작했던 것.
  - `run_gdl(..., metadata_yaml=False)`, `collect_with_failover(..., metadata_yaml=False)`
    성공 시 `relocate_metadata`(안전망, 이미 `.metadata`면 0건) → (옵션) `convert_directory`(YAML)
  - 오류 플래그 정정: `--sleep`(O), `--sleep-request min-max`(O), **`--http-timeout`**(O, `--timeout` 아님), `--retries`(O), `--limit-rate`(O)
- `server.py`: `DEFAULT_SETTINGS["itemMetadataYaml"]=False`; `_collect_source`가 `config.metadata_yaml`/전역 전달
- `core/models.py`: `item_gdl_defaults()`에 `metadata_yaml`
- `core/utils.py`, `core/alt_paths.py`: `.json`/`.yaml`/`.yml`은 미디어 카운트/스캔 제외, `.metadata` 폴더 제외, `_find_info_path()`
- 프론트: Settings "gallery-dl 기본 세팅" 카드 + 아이템 모달 "수집" 탭에 **YAML 토글**
- `requirements.txt`: `PyYAML>=6.0`
- **검증**: 오프라인(relocate/convert/roundtrip) + **온라인 E2E 완료**(소스 55 실수집 → `.metadata/info.json`+`info.yaml`, 미디어 옆 사이드카 JSON 없음, `yaml.safe_load` 라운드트립 일치)

### 1-1b. 이번 세션 버그수정
- `build_command`: `-o metadata.*` → **`-O mode=json -O directory=.metadata`** (위 참고). 이로써 `.metadata` 격리가 gallery-dl 네이티브로 처리되고, 기존 앱 후처리(`relocate_metadata`)는 안전망으로만 남음.
- `frontend/js/modals.js` YAML 토글 상속 버그: `loadGdlFields`가 `data.config`+전역값만 보던 것을 `data.effective_config.metadata_yaml` 우선으로 수정. `applyGdlConfig`는 실효값과 같으면 키를 쓰지 않아(=`delete`) 상속을 보존하고, 실제 변경 시에만 override 기록.
- 프론트 버전 bump `?v=41/38/39 → ?v=42` (index.html)

### 1-2. gdl 기본 세팅 (초단위 시점/수면/재시도/속도)
- 수집 시점 기준: `filter`(초단위 `datetime(...) <= date`) / `date-after`(일단위)
  - `utils.resolve_date_filter()`, `utils.resolve_date_after()`
- `sleep`, `sleep-request`(min-max), `retries`, `timeout`(`--http-timeout`), `limit-rate`
- 전역 디폴트 + 아이템 config override; `_sleep_request_value()`로 학습 pacing과 범위 결합
- 앱 전용 config: `data/gallery-dl.conf`(`ensure_app_config`, 전역 config 복사 시 **자격증명 제거**), 항상 `--config` 전달

### 1-3. 아이템 전역 디폴트 + 상속/오버라이드 3색
- 설정 키: `itemCycOption/itemCyc/itemLogLevel/itemConfig/itemRetryDelay/itemDateBasis/itemSleep*/itemRetries/itemTimeout/itemLimitRate/itemMetadataYaml`
- `models._compute_inherited` → `{inherited, overridden}` 반환
- 표시: **디폴트 무표시 / 상속 teal(`#5eead4`) / 자체 하늘(`#7dd3fc`)**
- site_default 프로파일은 상속 아님, 태그 상속색은 초록 유지
- **프로파일 자동 적용 순서**(`models._resolve_effective_profile`): ① 가장 가까운 명시 설정(자기 자신 → 상위 체인,
  단일/합동) ② **사이트 디폴트**(`is_site_default` 인 해당 사이트 단일 프로파일 → 합동 프로파일) ③ 없음.
  사이트 디폴트는 사이트당 1개이고, 단일/합동은 서로 배타적이다(하나를 지정하면 같은 사이트의 다른 디폴트가 풀린다).
  즉 모달에서 `상속 사용 (자동)`(빈 값)이면 상위에 명시가 없을 때 **사이트 디폴트**가 쓰인다
  (`profile_source: "site_default"`). 수집도 `source["effective_profile_id"]` 를 그대로 사용하고,
  합동 프로파일 디폴트면 `effective_profile_group_id` 로 그룹 페일오버를 탄다(server.py `_collect_source`).
  모달 프로파일 탭에 실제 적용될 프로파일을 `자동 적용: ⭐ 이름 (사이트) · 사이트 디폴트` 로 표시(`#entityProfileHint`).

### 1-4. 터치 인터랙션
- **롱프레스(450ms, 무이동) = 즉시 선택 모드** — 움직이지 않아도 진입한다(터치/마우스 공통).
  누른 채 움직이면(터치 16px·마우스 10px 초과) 롱프레스가 취소되고 그대로 DnD 가 시작된다.
  `db.js bindRowPointer` 의 `ROW_LONG_PRESS_MS`, `ROW_PRESS_TOLERANCE*_PX`.
- **롱프레스 취소 가드(스크롤 오인식 방지)** — `bindRowPressGuards()` 가 document 에 1회 바인딩:
  ① `pointermove` 를 **행이 아니라 document(capture)** 에서 받는다(스크롤로 행이 손가락 밑에서 벗어나도
  이벤트를 놓치지 않게) ② `scroll`(capture) 이벤트가 나면 즉시 취소(가로 스크롤 포함)
  ③ `pointercancel`·`pointerup`·`blur`·`resize` 에서 취소 ④ 타이머 만료 시 `elementFromPoint` 로
  그 자리에 **같은 행이 아직 있는지** 확인하고 아니면 선택하지 않는다(렌더링되지 않는 백그라운드에서는 판단 불가 → 통과).
  → 스크롤하면서 계속 누르고 있어도 선택 모드로 넘어가지 않는다.
- **폴더 자기 자신 위로 드롭 금지** — `resolveDropTarget` 이 드래그 그룹의 폴더 id 를 대상에서 제외하고
  `performMove` 가 한 번 더 막는다(예전에는 자기 자신에게 이동 확인창이 떴음).
- **브레드크럼 바 전체가 드롭 영역** — 조각 글자를 정확히 맞히지 않고 조각 사이 여백·구분선 위에
  놓아도 그 위치에서 가장 가까운(오른쪽으로 지나온) 상위 폴더로 이동한다. 지금 보고 있는 폴더
  조각(`.current`)은 대상이 아니다. `db.js crumbAt` 이 조각이 없으면 `.breadcrumb-bar` 안에서
  후보를 고르고, Sortable 이 컨테이너 밖에서 `onMove` 를 부르지 않아 비어 있던 드래그 피드백은
  `bindDropTracking()` 의 document 레벨 `mousemove`/`touchmove` 가 메운다(`.drag-hover-crumb`).
- **아이템 위에 놓기 = 그 폴더로 이동** — Sortable 의 `onMove` 가 주는 `evt.related` 는 리플로우
  전에 계산된 '포인터 아래 행'이다(드롭 시점의 좌표 히트테스트는 이미 끌고 있던 행이 잡힌다).
  그래서 `related` 가 폴더면 `.drag-hover-row` 로 강조하고, **강조된 행이 곧 드롭 대상**이다
  (`resolveDropTarget`). 폴더가 아닌 항목(소스) 위나 목록 밖에서는 강조가 없고, 놓아도 아무 일도
  일어나지 않는다 — 같은 종류끼리(소스→소스, 폴더→소스)는 무동작. 폴더→폴더만 이동한다.
  예전 `newIndex` 이웃 폴더 폴백은 지웠다(빈 영역에 놓으면 옆 폴더로 새던 경로).
  `onUnchoose` 가 `onEnd` 보다 먼저 오므로 강조 삭제는 `setTimeout(clearHighlight, 0)` 으로
  미룬다(즉시 지우면 판정이 대상을 잃는다). 강조는 그리드·컴팩트에도 표시한다.
- **수동 순서 모드** — 폴더·브레드크럼 위 드롭은 위와 같이 이동하고, 그 외에는 같은 종류끼리
  삽입 순서를 바꾼다(모드의 목적). 종류가 다른 항목 위에서는 고스트를 밀지 않는다.
- **여러 항목 드래그** — `onUnchoose` 가 `onEnd` 보다 먼저 와서 `state.dragGroup` 이 비므로,
  `onStart` 에서 잡아 둔 `pendingGroup` 을 `onEnd` 에서 소비한다. 2개를 선택해 폴더로 끌면
  2개 모두 이동한다(예전에는 마지막 1개만 이동).
- **더블탭 = 컨텍스트 메뉴** (모달 아님) — `dblclick` 핸들러에 `lastPointerType==="touch"` 가드
- 마우스 더블클릭/우클릭 기존 유지
- **모달 입력필드 초기화(빈칸 만들기)**: 데스크톱은 우클릭, 터치는 **2초 무이동 롱프레스**
  (`modals.js bindEntityFieldReset`: `FIELD_RESET_LONG_PRESS_MS=2000`, 10px 초과 이동·pointerup·pointercancel·scroll 시 취소,
  터치 제스처 중 도착하는 네이티브 `contextmenu` 는 무시해 2초 규칙을 보장)

### 1-5. 수집 실패 처리/로그
- `last_attempt_at` / `last_success_at` 분리; **성공 시에만** `recent_run_at`(=성공 기준시점) 갱신
- 동일오류 2회 나오기 전까지 **최대 2회(총 3회)** 재시도, `retry_delay`(기본 10초). rate_limit/429는 예외
- 소스 모달 오류로그 + 해결/무시/가이드
- 수집 시작 로그에 **실행 gdl 명령어 포함** (`$ gallery-dl ...`)

### 1-6. 대체경로(alt/cmb)
- `core/alt_paths.py`: alt=하위구조 유지 / cmb=평탄화 병합, **하드링크→복사 폴백**, 증분, cmb 충돌(동일=오래된 유지/상이=접두어)
- 아이템 config: `alt_paths`, `cmb_paths`, `alt_mode`, `alt_schedule`(manual/on_run/n_hours), `alt_interval_hours`
- 전역 루트 설정 `altRootDir`/`cmbRootDir`(Settings 카드 `대체경로 루트`). 아이템 값 해석: `default`→`<루트>/<아이템 이름>`, 상대 경로(`dup`)→`<루트>/dup`, 절대 경로는 그대로, 비움→`<원본>_alt`/`_cmb`(루트 미설정 시와 같은 규칙)
- 부모 변경 시 **실제 폴더 이동**(`models._move_real_directory`, rename→복사)
- API: `/alt-sync`, `/alt-prune`, `/alt-status`; 스케줄러 N시간 틱

### 1-7. UI/UX
- Settings: 카드형 섹션 + **플로팅 저장 버튼** + **변경 개수 표시("N개 변경됨")**
- 아이템 모달 내부 탭: `기본/수집/프로파일/대체경로/로그` (소스=5, 폴더=4, 일괄수정=탭 숨김)
- 프로파일/그룹/규칙 모달 섹션 카드, 넓은 화면 2컬럼
- 좁은 뷰 DB 양옆 꽉 채우기(테이블 edge-to-edge)
- **`?` 도움말 아이콘**: `frontend/js/help.js`(호버/클릭 팝오버, 바깥클릭/Esc 닫힘)
- `config.args` placeholder 제거 + **전역 기본 args 비움**(아이템 개별은 보존)

### 1-8. 구형 HVST 이관 도구
- `tools/hvst_import/` (UI + CLI), `tools/import_hvst.py`
- 폴더 주기 디폴트, 열/행 제외, 중복 skip, 자격증명 기본 제외

### 1-9. 기타
- 로그 탭(통합 로그, 상태 open/resolved/ignored, 가이드, 재시도)
- 소스 파일 수(`source_dict.file_count`, JSON/YAML 제외, 10초 캐시) + DB 열
- 프로파일 사이트 디폴트(단일·합동 모두), 단일/합동 프로파일 지정, 순서 DnD, 뷰 모드(테이블/그리드/컴팩트)

---

### 1-10. 홈 대시보드 12종 위젯 + 빠른 수집 (최근)
- `frontend/js/home.js` 전면 재작성: 홈에서 12개 위젯을 라이브 렌더 + 4초 폴링(탭 비활성 시 중단)
  - 빠른 수집(Quick Download), 마스터 컨트롤, 수집 추이(일간/월간 토글), 라이브 작업 큐,
    다음 순번, 모니터링 소스, 미해결 에러(클릭 → Log 이동), 프로파일 쿨다운·AI 학습,
    핫 갤러리(최근 수집), 빠른 링크, 커뮤니티(디스코드), 최근 알림 이력 + KDE 히트맵
- **백엔드 신규 엔드포인트**
  - `GET /api/dashboard/live` — 스케줄러/감시자/큐/다음순번/소스집계/추이/프로파일/핫픽/알림 종합
    (`models.dashboard_stats`, `models.dashboard_hot_picks`, `scheduler_status`, `browser_watcher.status`)
  - `POST /api/scheduler/toggle` — 스케줄러 on/off (`schedulerEnabled` 영속)
  - `POST /api/quick-download` — DB 등록 없이 URL 1건 즉시 수집(사이트 프로파일 쿠키 자동, `metadata_yaml` 반영)
- `frontend/js/api.js`: `getDashboardLive`/`schedulerToggle`/`quickDownload` 추가
- `frontend/js/app.js`: `window.AppSettings`/디스코드 URL 연동, 메타데이터 정리 액션
- 홈 마크업은 `index.html`의 `#homeWidgets` 그리드(`.widget`/`.span-2`/`.span-full`), 스타일은 `style.css` 위젯 섹션
- 프론트 에셋 버전 `?v=44` 일괄 bump

### 1-11. 게시물 추천 페이지 (신규)
- **홈 위젯**: `게시물 추천` 위젯(`#widgetRecommend`) → 버튼이 **새 탭**으로 `/recommend` 를 연다
  (`home.js openRecommend` → `window.open("/recommend","_blank","noopener")`, 위젯에 색인 요약 표시)
- **독립 페이지**: `frontend/recommend.html` + `js/recommend.js` + `css/recommend.css`
  (SPA와 분리된 문서, `server.py` 의 `GET /recommend` 가 서빙)
  - 3섹션: **최근글 / 인기글 / 드문 업로더**, 상단 필터(기간 7·30·90·365·전체, 사이트, 검색, 민감 포함, 색인 갱신)
  - 카드 클릭 → 상세 모달(대표 미디어 `?full=1`, 반응 지표, 태그, 원문 링크)
- **인덱스 엔진**: `core/post_index.py`
  - 소스 디렉터리를 1회 순회해 게시물 단위 행 생성. 메타데이터(`.metadata/*.json`)가 있으면
    반응 지표(좋아요/RT/북마크/조회)까지, 없으면 **파일명 파싱**(`{date} - {author} - {site} - {post_id}-{n}(...).ext`)
    → 날짜 없으면 mtime. 게시물 ID 로 미디어 여러 장을 1행으로 병합(`media_count`).
  - `refresh_source` / `refresh_all`(증분, 사라진 파일 prune), 섹션 쿼리, `stats`, `site_options`
- **테이블**: `post_index`(`core/models.py`) — `create_all` 로 생성(신규 테이블이라 `_MIGRATIONS` 불필요).
  `UniqueConstraint(site, post_id)`. **engagement 는 저장하지 않고** 조회 시 설정 가중치로 계산한다.
- **API**: `GET /api/recommendations?days&site&q&limit&include_sensitive`,
  `GET /api/recommendations/status`, `POST /api/recommendations/refresh{source_id?}`,
  `GET /api/posts/{row_id}/thumbnail[?full=1]`(realpath 검증, 외부 접속은 축소본)
- **설정**: `recommendRangeDays(30)`, `recommendIncludeSensitive(false)`, `recommendMinEngagement(0)`,
  `recommendRareMaxPosts(3)`, `recommendRareMinGapHours(168)`, `recommendAutoIndex(true)`,
  `recommendWeightLike/Retweet/Bookmark/Reply/Quote/View`
- **자동 색인**: 수집 성공 시 `recommendAutoIndex` 면 `_index_source_posts(source_id)` 호출(실패는 WARN 로그만)
- **인기글 폴백**: 반응 지표가 있는 게시물이 없으면 빈 상태 안내를 띄운다(지표는 수집 시 메타데이터가
  함께 저장되면 채워진다). 파일명만 있는 게시물은 `origin="filename"` 으로 표시.

### 1-11b. 아이템 옵션 상속/전역 선택 + 일괄 수정 수정
- **`config.__explicit` 규약**: 아이템 config 에 `"__explicit": ["cyc_option", ...]` 로 "직접 설정한 컬럼 필드"를 기록한다.
  키가 없으면 그 필드는 **상속**(상위 폴더 → 전역)을 따른다. (`models.EXPLICIT_KEY`, `explicit_fields()`, `with_explicit()`)
  - 레거시 호환: 마커가 없어도 컬럼 값이 전역 디폴트와 다르면 직접 설정으로 간주한다(기존 동작 유지).
  - `_compute_inherited` 가 `inherited`/`overridden` 에 더해 **`global`**(마커 있음 + 값 == 전역 디폴트)과
    **`effective`**(상속 시 실제 적용될 컬럼 값)를 반환. `folder_to_dict`/`source_to_dict` 는 `global`,
    `effective_columns`, `explicit_fields` 로 노출.
- **모달 선택지**: `cyc_option`·`log_level`(컬럼), `date_basis`·`date_mode`·`metadata_yaml`(config) 선택에
  **`상속 (현재: …)` / `전역 설정 (…)` / 실제값** 3상태를 추가. 값이 비어 있으면 상속이 선택되어 있고,
  상속 라벨에 실제 적용값이 보인다. 숫자 입력(retries/timeout/sleep-request/retry_delay)은 비우면 상속이며
  placeholder 가 `상속: <실효값>` 을 보여준다. YAML 토글은 체크박스 → 4상태 select 로 변경.
- **일괄 수정 버그 수정**: 기존에는 모달에 보이는 `주기 옵션`을 전송하지 않았고(`saveBatch` 가 cyc/log_level 만 전송),
  `cyc_option`/`log_level` 이 전역 디폴트로 미리 채워져 **메모만 바꿔도 주기/로그가 덮어써졌다**.
  → 모든 선택을 `변경 안 함` 기본값으로 두고 **변경한 필드만** 전송. `explicit_fields` 는 필드별 병합.
- **일괄 수정 적용 범위**: `적용 범위` 선택(선택한 항목만 / 하위 1~3단계 / 모든 하위) 추가.
  `BatchEditPayload.depth`(None=선택만, 0=모든 하위, n=n단계) → `models.expand_batch_items()` 가 폴더 하위의
  폴더·소스를 재귀 확장. 응답에 `selected`/`targets` 개수 포함.

### 1-11c. URL title 을 아이템 이름으로 (신규)
- **옵션(전역 디폴트 ON)**: `itemTitleAsName`, `itemNameUpdateOnCollect`
  - `title_as_name`: 수집된 메타데이터의 title 을 아이템 이름으로 사용
  - `name_update_on_collect`: 수집할 때마다 title 을 다시 확인해 바뀌었으면 이름 갱신(끄면 최초 1회만)
  - 아이템 모달 수집 탭에서 `상속 / 전역 설정 / 사용 / 사용 안 함` 로 아이템별 override 가능(config 키 `title_as_name`,
    `name_update_on_collect`). Settings "gallery-dl 기본 세팅" 카드에 전역 토글 2개.
- **title 추출**(`core/utils.py`): `title_from_info()` 가 작성자 표시명 우선
  (`user.nick`/`display_name`/`name` …) → 없으면 `title`/`description`/`content`.
  `item_title_from_directory()` 가 `.metadata/info.json` → 최신 미디어 JSON 순으로 찾는다.
- **수집 시 반영**(`server._apply_collected_title`, 수집 성공 훅에서 호출):
  1. title 추출 → 2. 이름과 다르면 **실제 폴더도 함께 rename**(`models.move_real_directory`) →
  3. `name` 갱신 → 4. `config.__title`(마지막 title) 과 `config.__name_history`
     (`[{at, from, to, moved}]`, 최근 20개) 에 **변경 이력 저장** → 5. `INFO` 로그.
  - 폴더 이동 실패 시 **이름도 바꾸지 않는다**(경로 불일치 방지) → `WARN` 로그.
  - **대상 이름의 폴더가 이미 있으면**(레거시 이관 데이터가 작가명 폴더로 이미 존재하는 경우가 대표적):
    파일을 옮기지 않고 **이름만 갱신**하고, 기존(URL 이름) 폴더의 내용을 목표 폴더로 **병합**한다
    (`models.merge_directory`) → 이후 수집이 레거시 폴더로 들어가 중복 폴더가 생기지 않는다. `INFO` 로그.
    - 병합 규칙: 없는 파일은 이동 / 내용이 같은 파일(해시 비교)은 원본 삭제 / 내용이 다르면 `<name>.dup<N>` 로 보존 /
      비게 된 폴더는 정리. (크기만 비교하면 내용이 다른 파일을 지울 수 있어 **해시 병행 비교**)
  - `title_as_name` 이 꺼져 있으면 아무 것도 하지 않는다.
- 모달 수집 탭에 최근 이름 변경 이력 3건을 표시(`#entityNameHistory`).
- 주의: 이름이 바뀌면 다운로드 폴더 경로(`<site> - <key> - <name>`)도 바뀌므로 반드시 폴더를 함께 이동한다.
  이미 폴더가 없는(미수집) 아이템은 이름만 갱신된다.
- **alt/cmb(대체경로)도 함께 갱신**(`server._relocate_alt_paths`): 파생 기본값(`<원본>_alt`/`_cmb`)과
  원본 하위·접두 경로는 새 이름 기준으로 치환하고 **실제 폴더도 rename** 한다. 사용자가 지정한 외부 경로는
  건드리지 않는다. 이동 결과는 `__name_history[].alt` 에 기록되고, 실패 시 WARN 로그만 남긴다.
  (`config.alt_paths`/`cmb_paths` 가 비어 있으면 파생값이므로 경로 문자열은 그대로 두고 폴더만 이동)

### 1-12. 홈 위젯 유동 배치
- `.widget-grid` 를 `repeat(auto-fit, minmax(min(100%,320px),1fr))` + `grid-auto-flow:dense` 로 변경
  → 화면 폭에 따라 1~4열로 유기적으로 재배치(실측: 480px=1열, 700px=2열, 1280px=3열, 1700px=4열)
- `.widget.span-2` 는 `@media (min-width:680px)` 에서만 2칸 스팬(1열일 때 깨지지 않음)
- `body.home-view` 를 `nav.js` 가 토글 → 홈에서만 `.app` 최대 폭 `min(1680px,100%)`

### 1-13. 좁은 뷰 이름 가림 해결 + 사이트 배지
- **좁은 뷰에서 폴더 이름이 개수에 가려지던 문제**: 컴팩트 행이 `이름(min-width:80px 로 강제 축소) + 개수(축소 불가)`
  로 경쟁해 이름만 잘렸다. 수정:
  - `.compact-title` 은 `flex:1 1 auto; min-width:0`(이름이 먼저 자리를 확보), `.compact-meta` 는 `flex:0 0 auto`.
  - **620px 이하**에서 `.db-compact-row` 가 `flex-wrap: wrap` 되고 개수(`compact-meta`)가 `order:30; flex-basis:100%`
    로 **아랫줄**로 내려간다 → 이름이 행 전체 폭을 쓴다(정보 손실 없음).
  - 테이블 뷰도 `.name-text{flex:1 1 auto;min-width:0}`, `.count-badge{flex:0 0 auto;white-space:nowrap}` 로
    정리해 이름이 먼저 줄어들고 배지는 유지된다.
  - 실측(430px): 컴팩트 이름 80px→115px·잘림 없음, 개수는 아랫줄(34px 아래)로 이동. 1400px 에서는 한 줄 유지.
- **PC 브라우저에서도 DB 좌우 끝까지**: `body.db-view .app { max-width:none; padding-left/right:10px }`
  (기존엔 `@media (max-width:900px)` 에서만 전체 폭이었음). 다른 탭(설정/프로필/로그)은 1220px 유지,
  홈은 `body.home-view` 의 `min(1680px,100%)` 유지. 900px 이하에서는 좌우 패딩 0 + 테이블 모서리 0(기존 동작).
  실측(1600px 뷰포트): DB 1585px / 설정·프로필·로그 1220px / 홈 1585px.
- **소스의 🔗 아이콘 → 사이트 배지 + 파비콘**: `db.js siteChipHtml(site, url)` 이 사이트 배지(`.site-chip`)를 만들고,
  소스 URL 이 있으면 **그 사이트의 파비콘(브라우저 탭 아이콘)** 을 `<img src="/api/favicon?url=…">` 로 덮어쓴다.
  로딩 실패 시 `onerror` 로 img 가 제거되어 글자 배지가 그대로 보인다(폴백).
  - 서버: `core/favicons.py` — `https://<host>/favicon.ico` → (실패 시) 홈페이지 HTML 의 `<link rel=...icon>`
    순으로 받아 `data/favicons/<host>.<ext>` 에 캐시. 실패 호스트는 `.miss` 마커로 **1시간 재시도 억제**.
    `GET /api/favicon?url=…[&refresh=1]` 이 캐시를 서빙(1일 캐시 헤더).
  - 사이트 미상이면 기존 🔗 유지. 테이블/그리드/컴팩트 뷰 이름 옆 모두 적용(`title` 에 사이트명).
  - 실측: x.com/.pixiv/bsky(HTML 경로)/tumblr/e621/blog.naver 캐시 생성, UI 에서 naturalWidth 32~48 로 로딩 확인,
    잘못된 호스트는 404 + 글자 배지 폴백 확인.

### 1-14. pixiv 인증(refresh-token) 진단·가이드
- **실제 원인(확정)**: gallery-dl 의 pixiv 추출기는 **쿠키가 아니라 config 의 `extractor.pixiv.refresh-token`**
  으로 로그인한다(`extractor/pixiv.py:1173` → `oauth.secure.pixiv.net/auth/token`). 값이 없으면
  `'refresh-token' required. Run gallery-dl oauth:pixiv`, 값이 무효면 **`AuthenticationError: Invalid refresh token`**.
  gallery-dl 은 `--config <앱 config>` 를 줘도 **전역 config(`%APPDATA%\gallery-dl\config.json`)를 먼저 로드**한 뒤
  앱 config 를 덮어쓴다(디버그 로그 `Configuration Files [...]` 로 확인). 이 PC 의 전역 config 에는
  `extractor.pixiv.refresh-token = "..."`(3자 플레이스홀더)가 있어 **모든 pixiv 수집이 실패**했다.
  → 앞선 "refresh_token 쿠키가 없다" 진단은 **틀렸다**(그 쿠키는 gallery-dl 이 쓰지 않음). `REQUIRED_COOKIES` 에서 pixiv 제거.
- **앱에서 토큰 발급(신규)**: `core/pixiv_auth.py` — gallery-dl 의 `oauth:pixiv` 와 같은 OAuth(PKCE) 흐름을
  **프로파일 브라우저로 자동 수행**한다(로그인 페이지의 콜백 URL 을 Playwright 로 가로채 `code` 를 얻으므로
  DevTools 복사가 필요 없다). 교환한 refresh-token 은 **앱 config(`data/gallery-dl.conf`)** 에 저장 → 전역 config 의
  잘못된 값보다 항상 우선한다. `POST /api/profiles/{id}/pixiv-token`, 프로파일 카드의 `🔑 pixiv 토큰` 버튼.
- **진단/가이드**
  1. `error_logger.guide_for` → `Invalid refresh token` 에 pixiv 전용 안내(oauth 재발급/전역 config 값 수정).
  2. `gdl_executor.pixiv_token_state()` — 전역→앱 순으로 refresh-token 을 읽어 `missing|placeholder|cache|set` 판정
     (24자 미만/공백/비ASCII 는 플레이스홀더로 간주).
  3. `server._warn_auth_setup`: 수집 시작 전에 pixiv 토큰 상태(또는 사이트 필수 쿠키)를 WARN 으로 기록(30분 스로틀,
     진단 실패는 try/except 로 무시).
  4. `GET /api/profiles`·`/api/profiles/{id}` 의 `cookie_status` 에 `problem`/`problem_kind`/`pixiv_token` 포함 →
     카드에 `⚠ pixiv 토큰`(토큰 문제) 또는 `⚠ 재로그인`(쿠키 문제) 배지.
- 주의: `browser_manager.to_netscape_cookies` 의 첫 줄 `# Netscape HTTP Cookie File` 은 필수(파서가 이 헤더를 요구).

### 1-15. 로그인 브라우저: 경고 배너 제거 + 창 크기 정상화
- **문제**: Playwright 기본값이 `chromiumSandbox=false` 라서 프로파일 브라우저가 항상 `--no-sandbox` 로 실행되고
  Chrome 이 "지원되지 않는 명령줄 플래그(--no-sandbox)" **노란 경고 배너**를 띄웠다. 또 프로파일 Preferences 에
  저장된 창 크기 때문에 로그인 창이 화면과 안 맞는 크기로 뜨는 경우가 있었다.
- **수정**(`core/browser_manager.py`)
  1. `build_launch_options` 에 `chromium_sandbox: True` → 실제 Chrome 과 동일하게 샌드박스 사용(경고 배너 제거).
     샌드박스 때문에 실행이 실패하면 **같은 채널에서 샌드박스만 끄고 1회 재시도**(`_try_launch_candidates`).
     `--disable-blink-features=AutomationControlled` 도 Chrome 이 "지원되지 않는 명령줄 플래그"로 지적하므로
     **제거**하고, 그 효과는 `_STEALTH_INIT_SCRIPT`(webdriver/languages/window.chrome/plugins/mimeTypes/permissions)로 대체.
     현재 우리가 넘기는 플래그는 `--no-first-run --no-default-browser-check --disable-infobars --start-maximized` 뿐이다.
  2. 실행 직후 `_maximize_window()` 가 CDP(`Browser.getWindowForTarget` → `Browser.setWindowBounds`
     `{"windowState": "maximized"}`)로 창을 최대화 → 저장된 크기와 무관하게 항상 화면에 맞게 뜬다(headful 전용).
- 실측: chrome 커맨드라인에 `--no-sandbox`·`--disable-blink-features`·`--enable-automation` **모두 없음** /
  `windowState: maximized` / `navigator.webdriver === None`, plugins>0, languages 스푸핑, `window.chrome.runtime` 유지 /
  헤드리스 실행도 동일.
- 참고: 이 PC(가상 디스플레이 640x1387 세로형)에서는 배너가 재현되지 않아 사용자 확인이 필요하다.
  다른 플래그 배너가 또 뜨면 그 플래그도 제거하거나 `--test-type`(Chrome 의 unsupported-flag 프롬프트 억제)을 검토.

### 1-16. 픽시브 오류 전면 재시도·검증 (신규)
- **토큰 발급 성공 확인**: 프로파일 `mmo` 에서 `🔑 pixiv 토큰` 흐름이 실제로 완료되어 앱 config
  (`data/gallery-dl.conf`)에 refresh-token(43자) 이 저장됨 → `pixiv_token_state()` = `set`/`source=app`,
  로그 `INFO auth · pixiv refresh token 발급 완료 (mmo)`.
- **인증 통과 실증**: `gallery-dl --config data/gallery-dl.conf --simulate --range 1 <pixiv url>` 이 exit 0 으로
  실제 작품 목록을 출력(이전엔 `AuthenticationError: Invalid refresh token`). 실수집도 성공(예: 소스 91
  `수집 완료 · 신규 21개`). → `Invalid refresh token` open 로그 **0건**(auth 계열은 전부 resolved).
- **실패했던 픽시브 소스 6개 재수집 결과**: 88→`hikari`(129), 60→`taracod`(555), 79→`elele`(140),
  72→`COGA`(426), 82→`HAN`(7), 91→`Butter Cat`. 이름 갱신 + 중복(URL 이름) 폴더 병합까지 완료
  (1-11c 의 대상 폴더 존재 케이스가 여기서 대량 발생 → 그 수정으로 해결).
- **소스 77(`users/80321961`)**: 실패 원인이 인증이 아니라 **삭제된 계정**
  (`User has left pixiv or the user ID does not exist.`) → 재시도 불가. 재시도 로그 11건을
  `해결(픽시브 계정 삭제됨)` 로 정리하고 **`cyc_option=0`(수동 전용)** 으로 전환해 스케줄 반복 실패를 중단.
- **계정 삭제 소스 일괄 수동 전환**: 같은 방식으로 `NotFoundError`(계정/블로그 삭제) 류가 쌓인 소스를 전부 찾아
  `cyc_option=0` + `config.__explicit` 에 `cyc_option` 마커까지 기록(모달에서 "직접 설정: 수동" 으로 보이게).
  대상(모두 `last_success_at=None`, 실제 gallery-dl 재실행으로 삭제 확인):
  | 소스 | 사이트 | 주소 | 확인 결과 |
  |---|---|---|---|
  | 75 | twitter | `x.com/intent/user?user_id=1369905032158580740` | NotFoundError |
  | 76 | twitter | `x.com/intent/user?user_id=1792201790924197889` | NotFoundError |
  | 87 | twitter | `x.com/intent/user?user_id=1675482497700995072` | NotFoundError |
  | 90 | tumblr | `tumblr.com/hydrabb` | NotFoundError |
  | 77 | pixiv | `pixiv.net/users/80321961` | User has left pixiv |
  - 검증: `scheduler.gather_due_ids()` 결과에 위 5개 **미포함**(스케줄 대상 205개), API `cyc_option=0`·`explicit_fields=['cyc_option']`.
  - 제외: `83`(tumblr `401 Unauthorized` — 삭제가 아니라 인증 문제), `70`(e621 `451` — 법적 차단).
- 남은 open 오류는 픽시브와 무관(tumblr 401 등 다른 사이트).

### 1-17. 전역 config 더미 자격증명 자동 우회 (tumblr·deviantart 401 해결)
- **원인(확정)**: 전역 config(`%APPDATA%\gallery-dl\config.json`)에 `tumblr.api-key/api-secret = "..."`,
  `deviantart.client-id/client-secret/refresh-token = "..."` 같은 **더미 값**이 들어 있다. gallery-dl 은 전역 config 를
  먼저 읽으므로 이 값들이 **내장 기본 자격증명을 가려** 인증이 깨진다(pixiv `refresh-token: "..."` 와 같은 패턴):
  - tumblr → `{'meta': {'status': 401, 'msg': 'Unauthorized'}}` (모든 tumblr 소스가 실패)
  - deviantart → `AuthenticationError: "The refresh_token is invalid." (invalid_request)`
- **수정(`core/gdl_executor.py`)** — `ensure_app_config()` 이 매 수집 때 `repair_placeholder_credentials()` 를 호출:
  1. `builtin_credentials(site)` — 설치된 gallery-dl 추출기 모듈에서 `API_KEY/API_SECRET/CLIENT_ID/CLIENT_SECRET`
     클래스 속성을 읽어 **내장 기본값**을 얻는다(버전이 올라가도 자동 추종, 하드코딩 없음).
  2. 적용 대상은 "실제 적용값(앱 → 전역 순)이 더미"일 때만. 사용자가 앱 config 에 넣은 실제 값은 유지.
     내장값이 없으면(로그인 기반 사이트) 손대지 않는다.
  3. 내장값이 없는 OAuth 토큰(`refresh-token`) 더미는 `"cache"` 로 되돌린다 → gallery-dl 이 캐시(없으면 공개 API)를 쓴다.
  4. 변경 시 앱 config 를 다시 쓰고 `INFO auth` 로 1줄 기록(멱등 — 이미 반영되면 아무 것도 안 함).
- **실측 검증**
  - tumblr: `han-l21-blog`, `taracod-01`, `zinfyu`, `1041uuu`, `dentyou`, `virteil` 모두 게시물 추출(200) 확인.
    앱 수집도 성공(`src 83 last_success_at` 기록, 401 open 로그 8건 자동 해결).
  - deviantart: `dentyou`·`theposearchives` 추출 확인, `src 150` 수집 성공(`last_success_at` + 이름 `dentyou` 로 갱신).
  - 앱 config 변경 내역: tumblr `api-key`/`api-secret`, deviantart `client-id`/`client-secret`(내장값), deviantart `refresh-token`=`cache`.
    pixiv 의 실제 refresh token(43자)은 그대로 유지됨.
- 주의: 전역 config 자체를 고치는 게 아니라 **앱 config 로 덮어쓰는** 방식이다(앱은 전역 config 를 수정하지 않는다는 원칙 유지).
  전역 config 를 직접 정리하면 더 깔끔하다(`sankaku.password`, `twitter.cookies.auth_token` 등 나머지 더미도 같은 유형).

### 1-18. 추천 인덱스(post_index) 충돌·레거시 ID 수정
- **증상**: `게시물 인덱스 갱신 실패: (sqlite3.IntegrityError) UNIQUE constraint failed: post_index.site, post_index.post_id`
  (소스 72·82 등, 색인 전체가 중단).
- **원인 2가지**
  1. `refresh_source` 가 기존 행을 `source_id` 로만 조회하는데 테이블 제약은 `(site, post_id)` **전역**
     → 같은 게시물이 다른 소스 폴더에도 있으면 INSERT 충돌.
  2. 더 근본적으로, 구형 HVST 파일명이 `{제목}-{n}({post_id}_p{page})` 라 **제목이 post_id 자리**에 들어가
     `무제`/`no title`/`練習` 같은 값으로 서로 다른 게시물이 한 키로 뭉쳤다(색인 139행이 비숫자 ID).
- **수정(`core/post_index.py`)**
  - `refresh_source`: (a) 전역 `(site, post_id)` 로 기존 행 조회(충돌 방지), (b) 자기 소스 행은 별도로 전부 조회해
    **prune 범위 유지**, (c) 다른 소스가 가진 행은 건드리지 않고 `skipped` 로 집계(출처/media_rel 불일치 방지).
  - `parse_filename`: 괄호 안이 `숫자`/`숫자_pN` 이고 앞부분이 순수 숫자가 아니면(레거시 배치) 그 숫자를 post_id 로 사용.
    앱 포맷(`<id>(<title>)`)은 앞부분이 숫자라 그대로 유지된다.
- **검증**: 전체 재색인 217소스 → `created=30 updated=4892 removed=30`, 총 4922행,
  **비숫자 post_id 0건 · (site,post_id) 중복 0건**. 레거시 pixiv 행들이 실제 작품 ID(예: 115297435)로 교체됨.
- **추가 수정**: `POST /api/recommendations/refresh {source_id}` 가 500 이었다 —
  `models.get_source()` 가 이미 `source_to_dict()` 결과(dict)인데 한 번 더 변환해
  `'dict' object has no attribute 'folder_id'` 발생(과거 로그 136·123 의 정체). dict 를 그대로 넘기도록 수정 →
  실측 `ok=true, found=34, updated=34` (200).

### 1-19. 전역 config 더미 자격증명 정리
- `%APPDATA%\gallery-dl\config.json` 에서 **더미 값만 11건 제거**(백업: 같은 폴더 `config.json.bak-<타임스탬프>`):
  `twitter.cookies.auth_token`, `pixiv.refresh-token`, `pixiv.cookies.PHPSESSID`, `tumblr.api-key/api-secret`,
  `deviantart.client-id/client-secret/refresh-token`, `sankaku.username/password`, `sankakucomplex.username/password`.
- 검증(전역 config **단독** 실행): tumblr → 내장 키로 정상 추출, deviantart → 공개 API 로 정상 추출,
  pixiv → `Run 'gallery-dl oauth:pixiv'` 안내(앱 config 의 실제 토큰이 공급되므로 정상 동작).
  앱 config 경로로는 tumblr·deviantart·pixiv 모두 정상.
- 이제 앱의 `repair_placeholder_credentials()` 는 할 일이 없다(멱등). 앱 config 에 기록된 내장값은 그대로 두어
  전역에 더미가 다시 생겨도 견딘다.

### 1-20. 사이트 자격증명 편집(로그 버튼) — tumblr 일일 한도 대응
- **증상**: tumblr 수집이 `[tumblr][info] Daily API rate limit exceeded` / `Aborting - Rate limit will reset at HH:MM`(429)로 실패.
- **원인**: tumblr 는 gallery-dl **내장** api-key/api-secret 으로 API 를 호출하는데, 그 키의 **일일 한도를 전 세계
  사용자가 공유**한다(gallery-dl 도 "본인 OAuth 앱을 등록하라"고 안내). 즉 자격증명 문제가 아니라 **쿼터 문제**다.
- **추가한 기능**(앱에서 바로 조치):
  - `core/gdl_executor.py`: `SITE_CREDENTIAL_KEYS`(tumblr/deviantart/pixiv), `credential_state()`(값 노출 없이
    app/global/builtin/missing + placeholder·custom 판정), `save_app_config_credentials()`, `write_app_config()`(원자적 교체).
  - `GET /api/site-credentials/{site}` / `POST`(값 저장·빈 값 삭제). 12자 미만·더미 값은 400, 저장 시 `INFO auth` 로그.
  - 로그 화면: 자격증명 관련 오류(**tumblr/deviantart**)에 `🔑 <site> 키` 버튼 → 모달에서 현재 상태
    ("gallery-dl 내장 키 사용 중 — 일일 한도 공유" 등) + 앱 등록 링크(tumblr: https://www.tumblr.com/oauth/apps) +
    **쓰기 전용 입력**(입력한 필드만 저장 → 값이 보이지 않는 상태에서 실수로 지워지지 않음).
  - `error_logger.guide_for`: tumblr 한도/401 오류에 전용 가이드(자격증명 가이드 `tumblr_credentials`).
- **검증(브라우저 실측, ?v=64)**: tumblr 필터 44행 중 25행에 버튼 표시 → 클릭 시 모달 제목/힌트/입력 2개/상태 라벨
  ("gallery-dl 내장 키 사용 중 — 여러 사용자가 일일 한도를 공유합니다") 확인. 짧은 값 저장 → 오류 토스트,
  정상 값 저장 → "tumblr 자격증명을 저장했습니다 · API Key, API Secret" 토스트 + 서버 로그(`INFO auth`),
  ESC·배경 클릭으로 닫힘. API 단독 검증: 짧은 값/더미 400, 미지원 사이트 404.
- 참고: 실제 한도 분리는 **사용자가 본인 tumblr OAuth 앱 키를 발급해 넣어야** 이뤄진다. 넣지 않으면 리셋(로그에 표시)까지
  대기하거나 다음 날 다시 시도하면 된다. dashboard 전용 블로그(403)는 access-token/access-token-secret 까지 필요.

### 1-21. 삭제/정지 계정 소스 수동 전환 (인증 문제와 구분)
- **구분 규칙(중요)**: `NotFoundError: Requested user could not be found` / `User has left pixiv` / `User is suspended`
  = **계정 없음(삭제·정지)** → 재시도 무의미 → **`sources.status=DELETED`**(`status_reason` 에 근거·확인일).
  `ENDED`(종료·휴면)는 계정이 살아 있으나 수집을 그만둘 때만 쓴다. 반대로 `AuthRequired: authenticated cookies needed`
  나 `'x' posts are private` 는 **인증/쿠키·비공개** 문제 → 손대지 않는다(쿠키 갱신으로 해결됨).
  - 근거(gallery-dl 코드): instagram 은 private 계정이면 `warning "...'s posts are private"` 로 **계속 진행**하고
    `NotFoundError` 는 404(미존재)일 때만 발생. twitter 도 `NotFoundError(...,"suspended")` 와 `AuthRequired("Protected Tweet")`
    를 분리한다.
- **수동 전환 16개**(+ 이전 5개 = 총 21개): twitter 98·99·102·103·104·110·123·170·174(정지)·175,
  instagram 161·164·185, pixiv 68·111·131 — 모두 개별 재실행으로 삭제/정지 확인.
  당시에는 상태 enum 이전이라 `cyc_option=0` + `config.__explicit` 마커를 썼고, 관련 open 로그 76건을
  `해결(계정 삭제/정지 …)` 처리했다. **2026-12-08 정정**: 수집 중단은 `status` 로만 표현한다 —
  pixiv 68·111·131 은 `ENDED`/`cyc_option=0` 이 아니라 `DELETED`(`auto: pixiv 조회 404(계정 없음)`)다.
- **제외(오탐 방지)**: `AuthRequired` 였던 twitter 14개(177·178·179·181·183·186·187·193·194·198·200·203·205·208)는
  실측 재실행에서 **모두 정상 게시물 반환** → 삭제 아님(당시 프로파일 쿠키 문제). 프로파일 1 의 쿠키 파일
  (`data/profiles/prof_twi_1/cookies.txt`)이 2026-10-12 19:14 에 갱신되어 해소됨. `cyc=2` 유지.
- 검증: `scheduler.gather_due_ids()` 에 21개 미포함(대상 69개), 전체 open 로그 209 → 117.

### 1-22. 사이트 공유 한도(이그레스) 학습 (신규)
- **문제**: 프록시가 없으면 여러 계정이 같은 IP 로 나가므로 사이트 한도는 계정 수만큼 늘지 않는다.
  그런데 학습은 계정별(`profiles.learned_capacity`)로만 쌓여, 계정 2개 그룹이 한 IP 한도를 2배로 계산했다.
- **이그레스 정의**: `(사이트, 프록시 키)`. 프록시 키는 ① 계정 `proxy_url` ② 없으면 `data/gallery-dl.conf`
  (전역 `%APPDATA%\gallery-dl\config.json` → 앱 config 순, 나중 값이 이김)의 `extractor.<site>.proxy`
  ③ 둘 다 없으면 `""`(직접 연결 = 같은 IP). 스킴·인증정보·끝 슬래시는 무시한다(`normalize_proxy_key`).
- **저장**: `egress_quotas` 테이블(사이트+프록시 unique). `capacity`(15분 예산) · `usage_count`/`window_started_at`
  (공유 카운터) · `cooldown_until` · `pace_seconds` · `pressure_streak`(공유 한도 증거 횟수) · `observations`.
- **학습**(`models.egress_record_*`, `core/gdl_executor.py`):
  - 성공 → 이그레스 usage 에 실제 소화량 누적. 공유 증거가 있는 이그레스만, 사용률 ≥85% 가 확인되면 상한 1.1배(비대칭).
  - 한도 초과(88/429) → 계정 학습은 그대로 하고, **최근 10분 안에 서로 다른 계정 2개 이상**이 터졌을 때만
    'IP 공유 한도'로 보고 상한을 실측 소화량까지 EMA 하향 + 쿨다운(5분×2^n, 최대 60분) + pace 상향(최대 10s).
    계정 1개만 터지면 계정 한도이므로 이그레스는 건드리지 않는다.
  - **kind 정규화**: 스트리밍 probe 가 stdout 의 한도 문구를 보고 프로세스를 끊으면 남은 stderr 에 근거가 없어
    `classify_error` 가 `other` 를 반환한다. 이 값이면 공유 증거 집계(`kind in ("rate_limit","short_rate")`)에서
    빠져 학습이 0 이 되므로, `rate_limited` 플래그가 참이면 `kind` 를 `rate_limit` 으로 올린다
    (`core/gdl_executor.py`, `collect_with_failover`). 계정·이그레스 학습이 같은 kind 를 본다.
- **적용**: `acquire_profile_for_group`/`acquire_single_profile` 이 이그레스 쿨다운이면 그 IP 로 나가지 않고,
  후보 정렬은 이그레스 사용률 → 계정 사용률 순. `seconds_until_next_available`/`single_profile_wait_seconds`
  가 이그레스 해제 시각까지 기다린다. `_pacing_band` 는 그룹 pace 와 이그레스 pace 를 **하한**으로만 쓴다.
- **노출**: `GET /api/egress-quotas`, `POST /api/egress-quotas/{id}/reset`(관리 권한), 합동 프로파일 카드에
  `공유 사용/예산 (15분)` 배지(계정이 모두 같은 이그레스일 때만 `group.egress` 제공).
- **사전 게이트**(`models._egress_budget_spent`): 학습 상한의 게이트 비율(설정 `egressHeadroomRatio`, 기본 0.9)을
  넘으면 윈도우가 돌 때까지 새 수집을 시작하지 않는다. 쿨다운은 이미 한도를 맞은 뒤에만 걸리므로, 남은 10% 는 사이트 자체
  카운팅과 계정 간 오차를 흡수하는 여유로 비워 둔다. `_egress_wait_seconds` 가 쿨다운·예산 소진 중 **늦게
  풀리는 쪽**을 반환하고, `acquire_*` 는 둘 다 '막힘'으로 본다(그룹·단일 경로 동일). 페이로드에는
  `budget_limited`·`blocked`·`headroom_ratio`·`gate_enabled` 가 추가된다. 게이트가 걸리면 수집기는 윈도우 종료까지
  슬립한다(기존 이그레스 쿨다운 대기와 같은 경로, 최대 15분).
- **게이트 설정**(`설정 → 수집 · 스케줄러`): `egressBudgetGate`(켜기/끄기, 기본 켜짐)와
  `egressHeadroomRatio`(0.5~1.0 로 클램프, 기본 0.9). 값은 `app_settings` 에 저장되고 판정마다 읽으므로
  재시작 없이 다음 판정부터 적용된다. 끄면 예산 사전 차단만 사라지고 쿨다운·학습은 그대로 동작한다.
- **한계**: gallery-dl 카테고리명과 사이트명이 다른 사이트는 config 프록시를 못 찾을 수 있다(그때는 계정 `proxy_url` 사용).

---

## 2. 현재 상태 / 주의사항
- **서버**: pid는 세션마다 달라짐. 재시작:
  ```
  Get-Process python | Where-Object { $_.Path -like "*LAFhvst*" } | Stop-Process -Force
  .\.venv\Scripts\python.exe main.py --serve
  ```
- **DB**: 구형 HVST 이관 완료 상태(폴더 83 / 소스 217). `gamou131`(id 55)은 루트 소스로 유지
- **버전**: `frontend/index.html` 기준 `?v=60` (일괄 bump 완료). 수정 시 전체 bump 권장
- **해결됨/주의**
  1. ~~`metadata.directory` 미지원~~ → **해결**. `-O mode=json -O directory=.metadata`(평탄 키)로 미디어별 `.json` + 루트 `info.json` 이 `.metadata/` 로 직접 생성됨. `relocate_metadata`는 안전망(대개 0건). 트위터는 미디어별 `<media>.jpg.json` + `.metadata/info.json`.
  2. **YAML 토글 E2E 검증 완료**: 오프라인 + 소스 55 온라인 실수집에서 `.metadata/info.json`·`info.yaml` 생성, 라운드트립 일치. 모달 `effective_config` 상속 표시도 수정됨.
  3. `data/gallery-dl.conf`가 생성되어 사용 중이며, 시스템 전역 config(`%APPDATA%\gallery-dl\config.json`)는 더 이상 수정하지 않음(복사 시 자격증명 제거).
- **알려진 한계**
  - `-O` 옵션은 활성화된 **모든** PP에 평탄 병합되므로, 사용자가 config에 다른 PP(예: ugoira)를 활성화하면 `directory=.metadata`가 그 PP에도 적용될 수 있음(현재 앱은 metadata/infojson만 활성).

---

## 3. 다음에 할 만한 것
- [x] YAML 토글 E2E: 소스 config `metadata_yaml:true`로 실제 수집 → `.metadata/*.yaml` 생성 + Settings/모달 토글 저장 반영
- [x] 서버 재시작 후 스모크: `py_compile`, `node --check`, CSS 균형, `/api/settings`·`/api/sources/55`·`alt-status`
- [x] `metadata.directory` 정식 지원 재확인 (`-O` 평탄 키로 동작)
- [x] 홈 대시보드 12종 위젯 + 빠른 수집/스케줄러 토글 구현, 정적검증(py/node/css) + 서버 기동 + `/api/dashboard/live`·위젯 렌더·페이지 이동 실측
- [x] 게시물 추천 페이지: `post_index` 색인(111파일→106게시물 병합) + 3섹션 API + `/recommend` 새 탭 페이지 + 홈 위젯, 실데이터·브라우저 실측
- [ ] 남은 사용자 UI 피드백 반영
- [x] **tumblr 401 (소스 83 등)** — 전역 config 더미 api-key 문제 해결(1-17). tumblr 10개 소스 전부 재게이트 열림
- [x] **deviantart** 도 같은 수정으로 해결(1-17)
- [x] **post_index UNIQUE 충돌 버그** — 수정 완료(1-18): 전역 키 조회 + prune 범위 복구 + 레거시 파일명 ID 파싱.
  전체 재색인 검증(4922행, 비숫자 ID 0·중복 0)
- [x] **전역 config 더미 자격증명 정리** — 11건 제거, 백업 보관(1-19)
- [x] **앱 로그 시각 규칙 확인(버그 아님)**: `gdl_error_logs.created_at` 은 `default=_utcnow`(UTC aware, `+00:00` 포함),
  `last_at`/`resolved_at` 은 `models._now()`(로컬 naive) 로 **규칙이 다르지만**, 프론트가 `new Date(value)` +
  `toLocaleString()` 으로 렌더하므로 오프셋 있는 값/없는 값 모두 정확히 표시된다(실측: 서버가 같은 순간에
  `created_at 01:52:44+00:00`, `last_at 10:52:44` 기록 → UI 동일 시각). 재시작 하위 에이전트 셸의 TZ 는 미설정(KST) 확인.
- [ ] **계정 삭제 소스 4곳(75·76·87·90)** 의 open 로그는 정리 완료(1-16) — 남은 open 은 e621 2곳뿐이며 VPN 필요
- [ ] (선택) `docs/`(`HANDOFF.md`·`RECOMMEND_PAGE_PLAN.md`) 가 아직 git 에 커밋되지 않음(untracked) — 저장소에 넣을지 결정
- [ ] (선택) 기존 대량 `.metadata` 일괄 정리/마이그레이션 액션
- [ ] (선택) 추천 인기글 채우기: `gallery-dl -j` 시뮬레이션 백필(다운로드 없이 반응 지표 수집) — 현재는 메타데이터 있는 게시물만 지표 보유

---

## 4. 핵심 파일 맵
- `core/`
  - `gdl_executor.py` — gdl 명령 조립/실행, 프로파일 로테이션/한도 학습, sleep/retry/timeout, 메타 후처리
  - `metadata.py` — JSON→YAML 변환, `.metadata` 격리 이동
  - `utils.py` — 날짜/시점 해석, 이미지/파일 스캔, 경로, 태그, 메타 이벤트
  - `models.py` — ORM, 컨텍스트/상속/오버라이드, 재정렬, 로그, 아이템 디폴트, 실제 이동, `post_index` 테이블
  - `post_index.py` — 게시물 인덱스 구축(메타데이터/파일명) + 최근글·인기글·드문 업로더 쿼리
  - `database.py` — 엔진/세션/마이그레이션
  - `alt_paths.py` — 대체경로 동기화/정리
  - `browser_manager.py` / `browser_watcher.py` — Playwright 세션/실시간 알림 감시
  - `error_logger.py` — 통합 로그
  - `kde.py` — 업로드 확률 예측
- `server.py` — FastAPI 엔드포인트(소스/폴더/프로파일/로그/규칙/감시/alt/relearn/settings)
- `scheduler.py` — 주기 스케줄러 + alt N시간 틱
- `frontend/`
  - `index.html`, `css/style.css`, `css/recommend.css`
  - `recommend.html` — 게시물 추천 독립 페이지(새 탭, `/recommend`)
  - `js/`: `app.js`, `db.js`, `modals.js`, `profiles.js`, `rules.js`, `watcher.js`, `logs.js`, `help.js`, `api.js`, `nav.js`, `home.js`, `recommend.js`, `sites.js`, `urlsync.js`
- 구형 HVST 이관 도구 — 별도 저장소 [mmoisall/LAF](https://github.com/mmoisall/LAF) (`hvst_import/`, 포터블 EXE 릴리즈)
- `docs/HANDOFF.md` — 본 문서, `docs/RECOMMEND_PAGE_PLAN.md` — 추천 페이지 기획서

---

## 5. 개발/검증 명령
```powershell
# Python 문법
.\.venv\Scripts\python.exe -m py_compile core\gdl_executor.py server.py
# JS 문법
node --check frontend\js\db.js
# CSS 균형: style.css 의 { } 개수 동일 확인
# 서버 기동
.\.venv\Scripts\python.exe main.py --serve
# UI
.\.venv\Scripts\python.exe main.py
```

---

## 6. 변경 시 유의
- 모든 프론트는 **id 기반** → 마크업 이동 시 id 누락/중복 금지
- API 응답 dict 키 변경 시 `db.js`/`modals.js`/`profiles.js` 동시 확인
- DB 스키마 변경 시 `core/database.py`의 `_MIGRATIONS` 추가(기존 DB 호환)
- 자격증명은 config에 저장하지 않고 **프로파일 `--cookies`** 로만 공급
- **gallery-dl CLI 플래그 혼동 주의**: extractor 옵션은 `-o key=value`(점 표기 분할), 포스트프로세서 옵션은 `-O key=value`(평탄 키). `-o metadata.mode=json`은 조용히 무시됨(과거 버그). PP 옵션 예: `-O mode=json -O directory=.metadata`
- `.metadata` 격리/미디어 카운트 제외 로직(`utils`, `alt_paths`)과 확장자 목록 동기화 유지
- **추천 페이지**: `post_index` 는 신규 테이블이라 `create_all` 로 생성된다(기존 DB 는 컬럼 추가만 `_MIGRATIONS`).
  반응 지표(engagement)는 저장하지 않고 조회 시 설정 가중치로 계산하므로, 가중치 변경은 재색인 없이 반영된다.
  파일명 파싱은 `data/gallery-dl.conf` 의 `filename` 포맷(`{date:%Y-%m-%d %H%M%S} - ...`)에 의존 →
  포맷을 바꾸면 `core/post_index.py` 의 `_FILENAME_HEAD`/`_FILENAME_TAIL` 도 함께 봐야 한다.
- **홈 위젯 유동 배치**: `.widget-grid` 의 `auto-fit` + `body.home-view` 클래스에 의존. 새 위젯은
  `class="widget span-2"` 만 주면 2열 이상에서 자동으로 2칸을 차지한다(1열에서는 자동 해제).
- **`config.__explicit`**: 컬럼 필드(cyc_option/log_level)의 "직접 설정" 표시. 값이 없으면 상속.
  컬럼 값을 바꾸는 새 기능을 추가할 때는 반드시 `__explicit` 마커도 함께 갱신해야 상속/전역 표시가 맞는다.
  `config` 를 통째로 교체하는 경로(예: `apply_batch_fields` 의 config 병합)는 마커를 잃지 않도록 주의.
  `__explicit` 키는 gallery-dl 옵션으로 전달되지 않는다(수집 파이프라인은 필요한 키만 개별 조회).

---

## 7. 운영: 서버 재시작 하위 에이전트

작업이 끝날 때마다 실행 중인 서버를 최신 코드로 반영하기 위해 **전용 하위 에이전트**를 둔다.

- 에이전트: `LAFhvst Server Restarter` (id `ff1bccea-82d7-4f87-8d0c-ee996bc086ea`, provider `omp`, mode `full`)
- 호출: `send_agent_prompt` 로 "서버 재시작" 요청 → 17363 포트 점유 프로세스 kill → `main.py --serve` 재기동 → `/api/settings`·`/api/dashboard/live` 200 확인 후 한 줄 보고
- 서버 실행 위치는 항상 메인 체크아웃 `C:\Users\HUN\HUNcod\LAFhvst` (`.venv`/`data`/`lafhvst.db` 가 있는 곳)
- 기동 후 **`write proc://lafhvst-server/mode` = `detached`** 로 전환한다 → 에이전트 생명주기와 무관하게 서버 유지(`read proc://lafhvst-server` 에 `persistent — detached` 표시). detached 전환 시 서비스가 재기동되므로 전환 후 헬스체크를 다시 한다.
- 수동 재시작(에이전트 없이):
  ```powershell
  netstat -ano | findstr :17363        # PID 확인
  taskkill /PID <pid> /F
  C:\Users\HUN\HUNcod\LAFhvst\.venv\Scripts\python.exe main.py --serve
  ```
- **권장 기동(출력 보존 + 감독 무관)**: 관리형 서비스(`proc://`)는 세션 정리 시 항목이 회수되어 2026-10-12 하루에
  **3회 조용히 종료**됐고 사후 로그가 남지 않았다. 아래처럼 **OS 프로세스로 직접** 띄우면 감독자와 무관하게 유지되고
  출력이 파일로 남는다(다음에 죽으면 `log/server.err` 에서 원인 확인).
  ```powershell
  $p = Start-Process -FilePath 'C:\Users\HUN\HUNcod\LAFhvst\.venv\Scripts\python.exe' `
        -ArgumentList 'main.py','--serve' -WorkingDirectory 'C:\Users\HUN\HUNcod\LAFhvst' -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput 'C:\Users\HUN\HUNcod\LAFhvst\log\server.out' `
        -RedirectStandardError  'C:\Users\HUN\HUNcod\LAFhvst\log\server.err'
  ```
  기동 확인: `GET /api/settings` 200 + `netstat -ano | findstr :17363` LISTENING. `Start-Process` 가 돌려주는 pid 는
  런처이고 실제 리스너 pid 는 다를 수 있으므로 netstat 로 확인한다.
- 주의: 포트 17363 을 LAFhvst 가 아닌 프로세스가 점유 중이면 죽이지 말고 보고할 것.
