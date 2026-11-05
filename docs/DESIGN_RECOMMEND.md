# LAFhvst 디자인 언어 감사 및 `/recommend` 전면 재설계 리포트

> **작성일**: 2026-11-04  
> **대상**: `C:\Users\HUN\HUNcod\LAFhvst`  
> **산출물**:
> - 디자인 토큰 시스템: [`docs/design/tokens.css`](./design/tokens.css)
> - 프로토타입 A (Discovery Feed): [`docs/design/concept-a.html`](./design/concept-a.html)
> - 프로토타입 B (Magazine / Editorial): [`docs/design/concept-b.html`](./design/concept-b.html)
> - 프로토타입 C (Research Workbench): [`docs/design/concept-c.html`](./design/concept-c.html)
> - 스크린샷 에셋: [`docs/design/assets/`](./design/assets/)  
> *(주의: 모든 프로토타입은 오프라인 자립 실행되며, 개인정보/민감정보가 없는 순수 목업 데이터를 사용합니다. 프로덕션 `frontend/` 및 `server.py`는 수정하지 않았습니다.)*

---

## 1. Phase 1 — 전체 웹 UI 디자인 감사 및 `/recommend` 문제 진단

### 1-1. 전체 페이지 공통 컴포넌트 인벤토리 (`index.html`, `recommend.html`, `pair.html`)

| 컴포넌트 분류 | 주요 셀렉터 및 위치 | 현재 상태 및 일관성 문제 |
|---|---|---|
| **네비게이션 (App Shell)** | `.bottom-nav`, `.nav-track`, `.nav-btn`, `.nav-ball` (`style.css:1262-1315`) | 메인 SPA(`Home/DB/Profiles/Rules/Log/Friend/Settings`)는 하단 플로팅 알약 네비게이션을 공유하나, `/recommend`(`recommend.html`)는 새 탭 독립 문서로 분리되면서 **홈/DB 복귀 링크와 하단 네비게이션이 모두 단절**됨. |
| **표면/배경 & 보더** | `:root` (`style.css:1-17`), `.widget`, `.settings-card`, `.rec-card` | `--panel-2: #1f2937`와 `--border: #1f2937`이 **동일한 색상 코드**를 사용하여, `--panel-2` 배경을 쓰는 입력창·배지(`.rec-chip`, `.stat-badge`, `.setting-row select`)의 테두리가 배경에 묻혀 보이지 않음. 또한 미디어 배경(`#0b1220`), 유리 패널(`rgba(17,24,39,0.92~0.98)`)이 하드코딩됨. |
| **시맨틱 컬러 (3색 상속 체계)** | `--accent`(`#f97316`), `--inherited`(`#22c55e`), `--inherited-lite`(`#5eead4`), `--override`(`#7dd3fc`) | LAFhvst 고유의 **디폴트/상속(teal)/오버라이드(sky)** 3색 규칙은 매우 훌륭하나, 과거 테마 잔재인 `var(--accent, #7dd3fc)` 폴백(`style.css:119,209,214,276`)과 하드코딩된 `rgba(125,211,252,0.25)` 때문에 스위치·스피너는 하늘색, 버튼·네비게이션은 주황색으로 갈라짐. |
| **툴바 & 필터 바** | `.db-toolbar` (`style.css:530`), `.profile-toolbar` (`:1647`), `.log-toolbar` (`:2467`), `.rec-header` (`recommend.css:8`) | DB 탭은 모바일 검색 토글(`.db-search-toggle`)과 더보기 메뉴(`.db-more-btn`)로 반응형 축약을 구현했으나, `/recommend`와 `/log`는 모든 셀렉트·입력·체크박스·버튼을 단순 `flex-wrap`으로 나열해 태블릿/모바일에서 상단 스티키 영역이 과밀해짐. |
| **카드 (Card)** | `.widget` (`style.css:86`), `.db-grid-card` (`:2166`), `.profile-card` (`:1670`), `.rec-card` (`recommend.css:108`) | 라운드 값이 `12px`/`14px`/`16px`로 혼재. `.db-grid-card`는 `.site-chip`(파비콘+사이트 컬러)을 쓰지만 `.rec-card`는 회색 텍스트(`.rec-sub`)만 표기해 시각적 인지가 느림. |
| **배지 & 칩 (Badge/Chip)** | `.badge`, `.tag-chip`, `.status-badge`, `.site-chip`, `.rec-chip` | 패딩(`1px 6px` ~ `3px 9px`), 폰트 크기(`10px` ~ `12px`)가 제각각이며, 숫자 지표에 `font-variant-numeric: tabular-nums`가 누락되어 자릿수 변화 시 레이아웃이 흔들림. |
| **모달 & 팝오버** | `.modal` (`style.css:1317`), `.rec-modal` (`recommend.css:267`), `.help-popover` (`:2812`) | Z-index가 `2`, `4`, `5`, `20`, `40`, `60`, `500`, `600`, `1000`, `2000`, `2500`, `3000`, `3500`, `9999`로 산재. 특히 `.rec-modal`(`z-index: 60`)은 `.more-menu`(`60`)와 같은 층위이며, 키보드 포커스 트랩 및 카드 `:focus-visible` 스타일이 없음. |
| **빈 상태 & 로딩** | `.empty-tip` (`style.css:1047`), `.rec-empty` (`recommend.css:217`) | DB 탭(`.empty-tip`)은 중앙 정렬 + 즉시 행동 버튼(`.empty-actions`)을 제공하지만, `/recommend`(`.rec-empty`)는 단순 점선 박스 텍스트만 띄우며 로딩 중 스켈레톤 UI가 없어 레이아웃 시프트(CLS)가 발생함. |

---

### 1-2. 추천 페이지(`/recommend`) 심층 감사 — UI/UX 및 실제 데이터 결합 문제 6가지

실제 코드(`frontend/recommend.*`, `core/post_index.py`)와 라이브 API(`GET /api/recommendations?days=30`)를 대조 감사한 결과, 단순 스타일 문제를 넘어 **콘텐츠 구조와 데이터 파이프라인의 결합 결함**이 확인되었습니다.

1. **[치명적 데이터 버그] 인기글 점수(`engagement`)가 항상 `0`, 정규화 점수(`score`)가 전부 `1.0`으로 고정됨**
   - **근거**: `core/post_index.py:29-36`의 `DEFAULT_WEIGHTS`는 단수 키(`"like"`, `"retweet"`, `"bookmark"`, `"reply"`, `"quote"`, `"view"`)를 쓰는데, `core/post_index.py:43-50`의 `_METRIC_KEYS`와 DB 컬럼은 복수 키(`"likes"`, `"retweets"`, `"bookmarks"` 등)를 사용합니다.
   - `_row_engagement()`(`post_index.py:229-232`)가 복수 키 dict를 `_engagement(counts, weights)`에 넘기므로 `counts.get(field, 0)`이 항상 `0`을 반환합니다. 그 결과 모든 인기글의 게이지 바(`.rec-gauge`)가 100%로 고정되고 변별력을 상실했습니다.
2. **사이트 간 메타데이터 비대칭과 "반응 지표 없음" 칩 도배**
   - **근거**: 현재 라이브 DB 기준 최근 30일 게시물 `269건` 중 반응 지표 보유분 `124건(46.1%)`이 **전부 Twitter**입니다(Bluesky 57건, Pixiv 50건, Tumblr 29건, DeviantArt 9건은 `has_engagement=false`).
   - 현재 UI(`recommend.js:65-68`)는 지표가 없으면 무조건 `<span class="rec-chip">반응 지표 없음</span>`을 찍고, 정작 DB에 들어있는 **`post.title`(작품 제목)과 `post.tags`(태그 배열)는 카드에서 완전히 버립니다.**
3. **3개 평면 섹션(`최근글` → `인기글` → `드문 업로더`)의 단조로운 나열과 중복**
   - 첫 화면에 들어왔을 때 시선을 잡아주는 하이라이트(Hero)가 없고, 똑같은 `1:1` 정사각형 썸네일 그리드가 최대 48개씩 세 번 반복되어 스크롤 피로도가 극심합니다.
4. **드문 업로더(`rare_uploaders`) 클릭 시 검색 실패 및 비희소 업로더 혼입**
   - **근거 1**: `section_rare_uploaders`(`post_index.py:603-629`)가 `is_rare` 불리언을 계산만 하고 필터링하지 않아 `is_rare: false`인 일반 업로더까지 섹션에 섞여 나옵니다.
   - **근거 2**: 업로더 카드 클릭 시(`recommend.js:303-307`) `recQuery.value = uploader.dataset.uploader`로 숫자 ID(예: `89447404`)나 `did:plc:...`를 검색창에 넣는데, 서버 `_window_rows`(`post_index.py:474-477`)는 `uploader_name`, `title`, `post_id`, `site`만 검색하고 **`uploader_key`를 검색하지 않아 결과가 0건**이 됩니다.
5. **URL 형태 업로더 이름 노출 및 깨진 원문 링크**
   - `title_as_name`이 적용되기 전의 소스(`https://bsky.app/profile/did:plc:...`)가 그대로 `uploader_name`에 노출되어 카드 제목이 URL로 잘리고, `_post_url` 템플릿과 합쳐져 `https://bsky.app/profile/https://bsky.app/...` 형태의 깨진 링크가 생성됩니다.
6. **모바일/태블릿 필터 과밀 및 접근성 누락**
   - 상단 `.rec-header`가 `position: sticky`인데 모바일(`390px`)에서 제목 + 상태줄 + 셀렉트 2개 + 검색창 + 체크박스 + 버튼 2개가 4~5줄로 늘어나 화면의 35% 이상을 가립니다.
   - `.rec-card`와 `.rec-uploader`에 `tabindex="0"` 및 키보드 Enter/Space 핸들러가 없어 키보드 탐색이 불가능합니다.

---

## 2. Phase 2 — 콘텐츠 구성 3안 및 비교 매트릭스

### 2-1. 3개 콘셉트 요약 ("누가 · 언제 · 왜 보는가")

| 구분 | Concept A: **Discovery Feed** | Concept B: **Magazine / Editorial** | Concept C: **Research Workbench** |
|---|---|---|---|
| **파일 경로** | [`docs/design/concept-a.html`](./design/concept-a.html) | [`docs/design/concept-b.html`](./design/concept-b.html) | [`docs/design/concept-c.html`](./design/concept-c.html) |
| **핵심 페르소나** | 일상적으로 수집 결과를 확인하는 **데일리 아카이브 사용자** | 주말/여유 시간에 수집된 작품을 감상하는 **컬렉터·감상자** | 수백 개 소스와 수만 건 인덱스를 관리·분석하는 **파워유저·아키비스트** |
| **언제 / 왜 보는가** | 자동 수집이 끝난 직후, **"오늘 내 아카이브에 어떤 주목할 작품과 귀환 작가가 들어왔는지"** 30초 안에 파악하기 위해 | 축적된 일러스트/만화/레퍼런스를 **아트북·화보집처럼 테마별로 음미**하고 몰입 감상하기 위해 | 사이트별 반응 편차, 메타데이터 누락(`filename`), 희소 주기를 비교하고 **선택 소스를 일괄 백필/수집**하기 위해 |
| **핵심 콘텐츠 구성** | ① **오늘의 발견 Hero** (최고 백분위 + 장기 공백 귀환)<br>② **방금 수집된 내 소스 새 글** 미니 스택<br>③ **메타 커버리지 안내 바**<br>④ **인기 급상승** (태그·제목 폴백 포함)<br>⑤ **숨은 보석 업로더** (최근작 3장 미니 스트립)<br>⑥ **최신 아카이브 타임라인** | ① **매거진 마스트헤드** (Issue # · 다이제스트)<br>② **비대칭 벤토 커버 화보 (5-Grid Spread)**<br>③ **테마 & DB 폴더별 큐레이션 컬렉션 3선**<br>④ **이달의 귀환 작가 아틀리에** (10주 업로드 리듬 도트)<br>⑤ **주간 다이제스트 갤러리 (4:5 아트 프레임)** | ① **좌측 저장된 뷰 (Saved Views 5종)** + **실시간 가중치 슬라이더**<br>② **상단 KPI 텔레메트리 카드 4종**<br>③ **일괄 작업 바** (`gallery-dl -j` 백필 / 즉시 수집 / DB 열기)<br>④ **고밀도 정렬 테이블 ⇄ 3열 비교 보드**<br>⑤ **우측 상시 고정 Inspector 패널** |

---

### 2-2. 기존 API vs 신규 API 필요 항목 구분

| 기능 / 데이터 요소 | 적용 콘셉트 | API 구분 | 근거 및 구현 방법 |
|---|---|---|---|
| 기간·사이트·검색·민감 필터 및 3대 섹션(`recent`, `popular`, `rare_uploaders`, `stats`) | A, B, C 공통 | **[기존 API]** | `GET /api/recommendations` 그대로 사용 (`core/post_index.py`의 단·복수 키 버그 수정 시 즉시 정상 점수 반환) |
| 카드 내 작품 제목(`title`), 태그(`tags[]`), 다중 미디어 수(`media_count`), 출처(`origin`) | A, B, C 공통 | **[기존 API]** | 이미 `_row_to_dict()`(`post_index.py:520-545`)가 반환 중이나 현재 프론트(`recommend.js`)가 렌더링하지 않던 필드 |
| 반응 가중치 실시간 시뮬레이션 (`Like`, `RT`, `BM`, `View`) | C (선택적 A) | **[기존 API]** | 프론트엔드에서 이미 내려받은 `likes/retweets/bookmarks/views`로 즉시 재계산 가능, 영구 반영은 기존 `POST /api/settings` (`recommendWeight*`) 사용 |
| 소속 폴더명(`folder_name`) 및 상위 상속 태그(`.ih`) 표시/클러스터링 | A, B, C | **[신규 필드 제안]** | `_row_to_dict`에서 `source_id`로 `Source.folder_id` 이름을 조인해 `folder_name` 1개 필드만 추가 (기존 계약 하위 호환 100%) |
| 드문 업로더 카드 내 **최근 게시물 썸네일 3장(`recent_thumbs`)** | A, B | **[신규 필드 제안]** | `section_rare_uploaders`에서 `best` 1건 외에 `items[:3]`의 썸네일/ID 배열 `recent_posts` 추가 |
| 내 소스 새 글 (최근 수집 실행 기준 `fresh_drops`) | A | **[신규 필드 제안]** | `Source.recent_run_at` 또는 `PostIndex.indexed_at` 최근 24시간 필터 섹션 추가 |
| 선택 소스 일괄 `gallery-dl -j` 메타데이터 백필 | C (및 A 배너) | **[신규 API 제안]** | `docs/RECOMMEND_PAGE_PLAN.md` §3·§5에 기획된 `POST /api/recommendations/backfill` (`{source_ids: [...]}`) 구현 |

---

### 2-3. 콘셉트 비교 매트릭스 (5대 지표, 5점 만점)

| 평가 항목 | Concept A: **Discovery Feed** | Concept B: **Magazine / Editorial** | Concept C: **Research Workbench** | 비교 해설 |
|---|:---:|:---:|:---:|---|
| **1. 발견성 (Discoverability)** | **5.0 / 5** | 4.5 / 5 | 3.5 / 5 | A는 히어로 스포트라이트 + 방금 수집된 새 글 + 희소 작가 3장 프리뷰로 첫 5초 내 발견성이 가장 높음. |
| **2. 정보 밀도 (Information Density)** | 4.0 / 5 | 3.0 / 5 | **5.0 / 5** | C는 한 화면에서 10개 컬럼과 우측 인스펙터를 동시에 비교 가능. B는 비주얼 감상 위주라 텍스트 밀도는 낮음. |
| **3. 구현 난이도 (Implementation Ease)** | **4.5 / 5** (쉬움) | 3.5 / 5 (중간) | 3.0 / 5 (높음) | A는 기존 `/api/recommendations` 응답 구조를 거의 그대로 활용 가능. B는 컬렉션 클러스터링, C는 배치 백필 API 연동이 추가됨. |
| **4. 모바일/태블릿 대응력** | **5.0 / 5** | 4.0 / 5 | 3.0 / 5 | A는 알약형 필터 스트립 + 2열 카드 그리드로 `390px` 모바일에서도 앱처럼 자연스러움. C의 다중 컬럼 테이블은 데스크톱 지향적임. |
| **5. 유지보수성 & 디자인 일관성** | **5.0 / 5** | 4.0 / 5 | 4.0 / 5 | A는 메인 앱(`index.html`)의 `.widget`, `.site-chip`, `.bottom-nav` 디자인 언어와 가장 매끄럽게 통합됨. |
| **종합 점수** | **23.5 / 25 (1위)** | 19.0 / 25 | 18.5 / 25 | **Concept A 기본 채택 + Concept C의 핵심 유틸리티(커버리지 배너·인스펙터 액션) 결합 권장** |

---

### 2-4. 프로토타입 스크린샷 증거 (`docs/design/assets/`)

#### Concept A — Discovery Feed (Desktop `1440px` & Mobile `390px`)
- Desktop: `docs/design/assets/concept-a-desktop.png`
- Mobile: `docs/design/assets/concept-a-mobile.png`
- Detail Modal: `docs/design/assets/concept-a-modal.png`

![Concept A Desktop](./design/assets/concept-a-desktop.png)

#### Concept B — Magazine / Editorial (Desktop `1440px` & Mobile `390px`)
- Desktop: `docs/design/assets/concept-b-desktop.png`
- Mobile: `docs/design/assets/concept-b-mobile.png`

![Concept B Desktop](./design/assets/concept-b-desktop.png)

#### Concept C — Research Workbench (Desktop `1440px` & Mobile `390px`)
- Desktop: `docs/design/assets/concept-c-desktop.png`
- Mobile: `docs/design/assets/concept-c-mobile.png`

![Concept C Desktop](./design/assets/concept-c-desktop.png)

---

## 3. Phase 3 — 최종 추천안 선정 및 이유

### 추천안: **Concept A (Discovery Feed) 기반 + Concept C의 "메타 커버리지 배너 & 소스 액션 브릿지" 결합안**

1. **LAFhvst의 핵심 사용 주기와 정확히 맞물림**: 사용자는 스케줄러나 수동 수집 후 *"무엇이 새로 들어왔고, 어떤 작품이 반응이 좋으며, 간만에 올라온 작가가 누구인가"*를 확인하려 `/recommend`를 엽니다. Concept A의 **[오늘의 발견 Hero + 내 소스 새 글]** → **[인기 급상승]** → **[숨은 보석 업로더 (3장 미니 스트립)]** → **[최신 타임라인]** 구조가 이 흐름을 가장 직관적으로 해결합니다.
2. **현재 DB의 불완전한 메타데이터 커버리지(46.1%)에서도 깨지지 않는 카드 설계**: 반응 지표가 없는 Pixiv/Bluesky/Tumblr 게시물도 `반응 지표 없음`이라는 죽은 문구 대신 **작품 제목(`title`), 해시태그(`tags`), 다중 미디어 배지(`1/N장`), 사이트 컬러 배지(`.site-chip`)**로 풍성하게 표현됩니다.
3. **최소 백엔드 변경으로 최대 체감 효과 달성**: 기존 `GET /api/recommendations` 계약을 전혀 깨지 않으면서, `core/post_index.py`의 가중치 키 매핑 수정(5줄)과 `folder_name`·`recent_thumbs` 보강만으로 즉시 프로덕션 적용이 가능합니다.

---

## 4. 추천안의 상세 화면 구성 · 컴포넌트 · 상태 · 반응형 규칙

### 4-1. 화면 레이아웃 및 컴포넌트 명세
1. **통합 상단 헤더 (`.rec-header`)**:
   - **1행**: `← 홈 대시보드` 복귀 버튼 + 페이지 타이틀(`오늘의 발견`) + 실시간 색인 요약(`최근 30일 · 색인 11,992건 · 지표 보유 124건`) + 우측 `↻ 새로고침` / `⚡ 색인 갱신` 버튼.
   - **2행**: 가로 스크롤 가능한 **기간 알약 탭**(`7일/30일/90일/1년/전체`) + **사이트 컬러 도트 알약**(`전체`, `Twitter`, `Bluesky`, `Pixiv`, `Tumblr`) + 우측 검색창(`작가명, 제목, 태그, 게시물 ID`) + `민감 포함` 토글.
2. **상단 히어로 존 (`.hero-grid`)**:
   - 좌측(`1.65fr`): **Spotlight 카드** — 기간 내 최고 백분위 작품 또는 희소 귀환 작가의 대표작. `백분위 점수`, `♥/RT/★`, `미디어 장수`, `[작품 상세 보기]`, `[이 작가만 모아보기]` 액션 제공.
   - 우측(`1fr`): **방금 수집된 내 소스 새 글 (`.hero-side`)** — 최근 수집된 3~4건을 컴팩트 리스트로 노출하고 `NEW +N장` 배지 표시.
3. **메타데이터 커버리지 안내 바 (`.coverage-bar`)**:
   - `stats.window_with_engagement / stats.window_posts` 비율이 80% 미만일 때만 자동 노출되어 왜 일부 사이트가 인기글에서 적은지 설명하고 백필 가이드를 안내.
4. **인기 급상승 & 최신 타임라인 카드 (`.card`)**:
   - `4:3` 썸네일(`#080d16` 레터박스 배경) + 좌상단 순위 배지(`#1`~`#10`) + 우상단 다중 미디어 배지(`1/4장`)
   - 카드 본문: **1줄** `업로더명` + `.site-chip` / **2줄** `post.title` (없으면 생략) / **3줄** `게시일 · 소속 폴더` / **4줄** `#태그` 최대 3개 / **하단** 백분위·반응 칩 + 게이지 바.
5. **드문 업로더 카드 (`.uploader-card`)**:
   - 업로더 대표 썸네일(56×56) + 업로더명 + `.site-chip` + `희소도 N%` 배지(`--domain-inherited-prop` teal 컬러) + `30일간 N건 · 중앙 간격 N일` + **하단 3열 미니 썸네일 스트립**.
   - 클릭 시 숫자 ID가 아닌 `uploader_key` 및 `uploader_name` 정확 필터로 해당 작가의 게시물을 즉시 필터링.
6. **상세 모달 (`.modal-dialog`)**:
   - 대표 이미지 뷰어(다중 미디어일 경우 이전/다음 전환 지원 예고) + 메타데이터 표 + **`[DB에서 이 소스 열기]`**(`/?tab=db&locate=<source_id>`) + **`[원문 사이트 열기 ↗]`**.

### 4-2. 상태(State) 규칙
- **로딩 상태 (Loading)**: 첫 진입 및 필터 전환 시 기존 화면 높이를 유지하는 `.skeleton-pulse` 쉬머 카드(4~6개)를 표시해 레이아웃 점프 방지.
- **빈 상태 (Empty)**:
  - 전체 색인이 0건일 때: *"아직 색인된 게시물이 없습니다"* + **`[⚡ 지금 전체 색인 생성]`** Primary CTA 버튼.
  - 검색/사이트 필터 결과가 0건일 때: *"조건에 맞는 게시물이 없습니다"* + **`[필터 초기화]`** 버튼.
  - 인기글만 0건일 때: *"이 사이트/기간에는 반응 지표(좋아요·RT)가 포함된 메타데이터가 없습니다"* + `[최근글로 대신 보기]` 폴백.
- **에러 상태 (Error)**: 상단 상태줄에만 작게 찍히던 에러를 `.state-box.error` 배너 + `[다시 시도]` 버튼으로 명확히 노출.

### 4-3. 반응형 브레이크포인트 규칙 (`1440px` / `1024px` / `390px`)
- **`≥ 1280px` (Desktop Wide, `1440px` 기준)**:
  - 컨테이너 최대 폭 `1680px` (`--container-wide`), 좌우 패딩 `24px`.
  - `.hero-grid`: `1.65fr : 1fr` 2열 배치.
  - `.card-grid`: `repeat(auto-fill, minmax(220px, 1fr))` → 5~6열.
  - `.uploader-grid`: `repeat(auto-fill, minmax(320px, 1fr))` → 3~4열.
- **`721px ~ 1080px` (Tablet, `1024px` 기준)**:
  - `.hero-grid`: `1fr` 1열 스택(Spotlight 하단에 내 소스 새 글 가로 배치).
  - `.card-grid`: 3~4열 자동 배치.
- **`≤ 720px` (Mobile, `390px` 기준)**:
  - 상단 기간/사이트 알약 바는 `overflow-x: auto` 단일 가로 스크롤 줄로 압축하여 스티키 헤더 높이를 `110px` 이내로 제한.
  - `.hero-spotlight`: 이미지 상단 + 텍스트 하단 1열 스택.
  - `.card-grid`: **`repeat(2, minmax(0, 1fr))` 2열 고정** (`gap: 10px`) — 모바일에서도 한눈에 4개 이상의 작품을 비교 가능.
  - 상세 모달: 1열 바텀시트 스타일 스크롤 모달로 전환.

---

## 5. Phase 4 — 프로덕션 구현 계획 및 예상 규모

사용자 승인 후 실제 구현 시 아래 3단계(총 예상 수정량 **약 450~550줄**, 백엔드/프론트엔드 기존 계약 100% 호환)로 안전하게 진행할 수 있습니다.

### Step 1: `core/post_index.py` 데이터 정합성 버그 수정 (필수 선행, ~45줄)
- **파일**: `core/post_index.py`
- **변경 내용**:
  1. `_row_engagement()`에서 `DEFAULT_WEIGHTS` 단수 키(`like`, `retweet`...)와 ORM 복수 컬럼(`likes`, `retweets`...) 매핑 불일치 즉시 수정 → 인기글 점수(`engagement`, `score`) 즉시 정상화.
  2. `section_rare_uploaders()`에서 `if not is_rare: continue` 필터 적용 (단, 희소 업로더가 0명일 때만 상위 희소도 순 폴백) 및 각 업로더의 최근 게시물 최대 3건(`recent_posts`) 반환 추가.
  3. `_window_rows()` 검색 조건에 `or needle in (row.uploader_key or "").lower()` 추가 → 업로더 클릭 시 검색 0건 버그 해결.
  4. `_post_url()` 및 `_uploader_of()`에서 `uploader_name`이 `http://`/`https://` URL 형태일 때 마지막 경로 세그먼트/핸들을 추출해 깨진 이중 URL 방지.

### Step 2: 디자인 토큰 도입 및 공통 스타일 정비 (~120줄)
- **파일**: `frontend/css/tokens.css` (또는 `style.css` 상단 `:root` 통합), `frontend/css/style.css`
- **변경 내용**:
  1. `docs/design/tokens.css`의 표면 계층(`--bg-surface-1/2/3`)과 `--border-default`(`#263349`)를 반영해 `--panel-2 === --border` 충돌 해소.
  2. `style.css` 내 레거시 `var(--accent, #7dd3fc)` 하늘색 잔재를 정리하고 상속 3색 토큰으로 일원화.

### Step 3: 추천 페이지(`frontend/recommend.*`) 재구현 (~320줄)
- **파일**: `frontend/recommend.html`, `frontend/css/recommend.css`, `frontend/js/recommend.js`
- **변경 내용**:
  1. 선택된 콘셉트(기본 추천: **Concept A**) 마크업 및 스타일 적용.
  2. 키보드 접근성(`tabindex="0"`, `Enter`/`Space` 모달 오픈, `Escape` 닫기, `:focus-visible` 링) 완비.
  3. 상세 모달에서 `[DB에서 이 소스 열기]` 딥링크 및 다중 미디어 정보 표시.
  4. `frontend/index.html` 및 `recommend.html`의 `?v=` 캐시 버전을 일괄 bump.

### 리스크 및 완화 대책
- **리스크 1 (기존 캐시 충돌)**: PWA 서비스워커(`sw.js`) 및 브라우저 캐시로 인해 구버전 CSS가 남을 수 있음 → `?v=` 쿼리 스트링 일괄 증가로 해결.
- **리스크 2 (메타데이터 없는 구형 라이브러리)**: 파일명 파싱만 된 게시물이 대다수인 환경에서 인기글 섹션이 비어 보일 수 있음 → Concept A의 `.coverage-bar` 안내와 태그/제목 기반 카드 폴백으로 빈약함 해소.

---

## 6. 사용자 선택이 필요한 지점 (Decision Points)

프로덕션 반영에 앞서 아래 3가지를 결정해 주시면 즉시 구현에 착수하겠습니다.

1. **콘셉트 선택**:
   - **안 A (권장)**: `Discovery Feed` (`docs/design/concept-a.html`) — 히어로 스포트라이트 + 내 소스 새 글 + 개선된 인기/희소/최신 피드
   - **안 B**: `Magazine / Editorial` (`docs/design/concept-b.html`) — 비대칭 벤토 화보 + 태그/폴더 테마 컬렉션 중심
   - **안 C**: `Research Workbench` (`docs/design/concept-c.html`) — 좌측 프리셋 뷰 + 가중치 슬라이더 + 고밀도 분석 테이블 & 우측 인스펙터
   - **하이브리드 (A + C 일부)**: 평상시엔 **안 A**로 보되, 상단 토글로 **안 C의 테이블/가중치 뷰**로 전환 가능하게 구성
2. **네비게이션 통합 방식**:
   - 현행처럼 `/recommend`를 **독립 새 탭 문서**로 유지하되 상단 복귀 버튼 + 하단 앱 네비게이션 브릿지만 넣을지, 아니면 `index.html` 내부의 **정식 탭(`view-recommend`)** 으로 완전히 합칠지 선택.
3. **라이트 테마 지원 여부**:
   - `tokens.css`에 준비된 `[data-theme="light"]` 토글을 실제 헤더/설정에 노출할지, 다크 전용으로 유지할지 선택.

---

## 7. 프로덕션 반영 완료 (Step 0 데이터 정합성 + Step 1 A+C 구조 & B 비주얼)

사용자 결정(**정보 구조: A + C 유틸리티**, **비주얼 스타일: B 매거진 에디토리얼**)에 따라 프로덕션 구현 및 검증을 완료했습니다.

### 7-1. Step 0 — 데이터 파이프라인 버그 5건 수정 (`core/post_index.py`, `server.py`, `tests/test_post_index.py`)
1. **단·복수 가중치 매핑 정상화**: `_METRIC_ALIASES`를 통해 `DEFAULT_WEIGHTS`(`like`, `retweet`, `bookmark`, `reply`, `quote`, `view`)와 ORM 컬럼(`likes`, `retweets` 등)을 양방향 매핑하여 `engagement > 0` 및 사이트 내 백분위 `score(0..1)` 변별력을 복구했습니다.
2. **희소 업로더 필터 및 폴백**: `section_rare_uploaders`에서 `is_rare=True`인 업로더만 선별하되, 해당 업로더가 0명일 때는 희소도(`rarity`) 상위 순으로 안전하게 폴백합니다. 또한 대표작 외 최근작 최대 3장 스트립(`recent_thumbs`, `recent_posts`)을 하위 호환 필드로 추가했습니다.
3. **`uploader_key` 및 태그 검색 포함**: `_window_rows` 검색 대상에 `row.uploader_key`와 `row.tags`를 추가해 숫자 ID/DID 기반 작가 필터링이 즉시 동작합니다.
4. **URL 형태 업로더명 및 이중 URL 정규화**: `_clean_uploader_name` 및 `_clean_post_url`을 도입해 `https://bsky.app/profile/did:plc:...` 형태의 업로더명에서 핸들을 추출하고 깨진 이중 URL 생성을 방지했습니다.
5. **카드 메타데이터 및 내 소스 새 글(`fresh_drops`)**: 카드에서 `title`, `tags`, `media_count`, `folder_name`을 실제로 렌더링하고, 소스별 최신 수집 게시물을 중복 없이 추출하는 `section_fresh_drops`를 추가했습니다.

### 7-2. Step 1 — 프로덕션 `/recommend` 구현 (`frontend/recommend.html`, `frontend/css/recommend.css`, `frontend/js/recommend.js`)
- **A+C 정보 구조**: 에디토리얼 마스트헤드/KPI 요약 → 오늘의 발견 Hero + 내 소스 새 글 → 메타데이터 커버리지 배너 & 백필/수집 유틸리티 서랍(C 유틸) → 인기 급상승 → 숨은 보석 3장 스트립 → 최신 아카이브 타임라인.
- **B 매거진 비주얼**: 대형 타이포 마스트헤드, `1.65fr : 1fr` 비대칭 벤토 히어로, `01~04` 섹션 킥커, `4:5`·`16:9` 혼합 비율 카드 리듬, 오프라인 자립 SVG 플레이트 폴백.
- **검증 스크린샷 (`docs/design/impl/`, 개인정보 보호용 목업 플레이트 표시)**:
  - Desktop (`1440px`): [`docs/design/impl/recommend-1440.png`](./design/impl/recommend-1440.png)
  - Tablet (`1024px`): [`docs/design/impl/recommend-1024.png`](./design/impl/recommend-1024.png)
  - Mobile (`390px`): [`docs/design/impl/recommend-390.png`](./design/impl/recommend-390.png)
  - Detail Modal (`1440px`): [`docs/design/impl/recommend-modal-1440.png`](./design/impl/recommend-modal-1440.png)
