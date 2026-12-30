# 기획: 추천 탭 트위터형 무한스크롤 피드

> 대상: `C:\Users\HUN\HUNcod\LAFhvst` (branch main, `0f776f6`)
> 목적: 추천 탭에 **한 줄 타임라인**(트위터형)을 붙여, 기간·사이트·검색 필터를 건 상태로
> 끝까지 스크롤하며 훑을 수 있게 한다. 현행 5섹션 다이제스트는 그대로 둔다.
> 본 문서는 구현 전 기획/설계서다. 구현은 별도 세션에서 진행.

---

## 0. 요약

- 지금 추천 페이지는 **한 번에 전부 계산하는 다이제스트**다. 스크롤로 이어 보려면
  기존 `/api/recommendations` 를 재사용할 수 없다(전체 기간 실측 1.8초, 10만 행 파이썬 적재).
- 새 엔드포인트 `GET /api/recommendations/feed` 를 **키셋(커서) 페이지네이션**으로 추가한다.
  실측 페이지 응답 0.1~3ms — 기존 창 스캔(945ms) 대비 3자릿수 차이다.
- 페이지는 새 모드 2개로 나눈다: `피드`(기본) / `다이제스트`(현행). URL 로 상태를 고정한다.
- 카드는 트위터처럼 `작성자 · 사이트 · 상대시각 → 본문 → 미디어 → 지표/태그` 순.
  30일 창 실측 기준 **제목(본문) 78%·반응지표 99.6%** 가 채워져 있어 빈 카드가 거의 없다.
- 다중 이미지(30일 17%)는 카드가 화면에 들어올 때 `/api/posts/{id}/media` 를 1회
  지연 호출해 그린다. 서버 응답에 형제 파일을 넣으면 콜드 250~400ms 가 붙는다(실측).

---

## 1. 현재 상태 (실측 근거)

| 항목 | 사실 | 근거 |
|---|---|---|
| 인덱스 규모 | `post_index` **108,665행**. 30일 1,427 · 90일 3,873 · 1년 13,795 · 전체 104,265(민감 제외) | `lafhvst.db` 직접 집계 |
| 현행 응답 비용 | 30일 160ms · 90일 220ms · 1년 370ms · **전체 1.8초**(창 945ms + 섹션 868ms) | `window_rows`+섹션 4종 계측 |
| 창 로딩 방식 | `_window_rows` 가 기간 내 **전 행을 ORM 객체로 적재** 후 파이썬에서 정렬·필터·랭킹 | `core/post_index.py:1121` |
| 키셋 페이지 | `posted_at DESC, id DESC` + `ix_post_index_posted_at` → **0.1~3ms** | `EXPLAIN` + 실측 |
| 검색 | 6컬럼 `lower(...) LIKE` 전체 스캔 **15ms**(108k) | 실측 |
| 반응순 정렬 | 가중합 식 정렬 30일 2ms · 1년 7ms · 전체 **49ms** | 실측 |
| 미디어 | 색인은 대표 1개(`media_rel`)만. 형제는 조회 시 디렉터리 재스캔 | `post_index.media_rels_of_post` |
| 형제 확장 비용 | 24행 확장 콜드 **252ms**(9디렉터리) · 다중 행만 409ms · 웜 0.1ms. 그룹 캐시 TTL 30초·상한 48 | 실측, `_MEDIA_GROUP_CACHE` |
| 창 내 텍스트 | 제목 1,116/1,427(78%) · 태그 157(11%) · 반응지표 1,421(99.6%) · 다중 미디어 243(17%) · 업로더 84명 | 실측 |
| 제목 길이 | p50 15자 · p95 144자 · 최대 796자, 205건이 줄바꿈 포함 | 실측 |
| 카드 렌더 | `postCard()` 가 그리드 카드 HTML 문자열 생성, 모달은 `openModal` + `/media` 넘김 | `frontend/js/recommend.js:380,978` |
| 썸네일 인증 | 원격에서는 `<img>` 401 → `window.API.attachImages` 가 objectURL | `frontend/js/api.js` |
| 셸 캐시 | `sw.js` SHELL_CACHE v110, `?v=` 리터럴을 테스트가 고정 | `tests/test_media_auth.py:95`, `test_recommend_source_edit.py:68` |

**핵심 제약**: 현행 API 는 "창 전체 계산"이라 무한스크롤에 붙이면 뒤로 갈수록 같은 비용을
반복한다. 피드는 **같은 비용의 페이지**를 무한히 내주는 구조여야 한다.

---

## 2. 목표 / 비목표

목표

1. 필터를 건 상태로 끝까지 스크롤(끊김 없이 이어짐, 중복·누락 0).
2. 한 페이지 응답 < 50ms, 전체 기간에서도 < 300ms.
3. 카드 한 장에서 "누가 · 언제 · 무슨 글 · 몇 장짜리 · 반응" 이 한눈에.
4. 새 글이 색인되는 중에도 읽던 목록이 흔들리지 않는다.

비목표

- 좋아요/저장 등 **로컬 상호작용 상태**(새 테이블) — P3 이후, 별도 판단.
- 서버 푸시(SSE)로 새 글을 밀어 넣기 — 폴링으로 충분.
- 다이제스트 섹션 제거·개편.

---

## 3. UX 설계

### 3-1. 모드 전환

```
추천 탭
├─ 피드      ← 새 기본값. 한 줄 타임라인 + 무한스크롤
└─ 다이제스트  ← 현행 5섹션(히어로·인기·희소·컬렉션·타임라인)
```

- 헤더의 기간 알약·사이트·검색·민감 체크는 **양쪽 모드가 공유**한다(이미 있는 컨트롤 재사용).
- 모드에 따라 숨김: 피드에서는 KPI 칩·섹션 스파이·히어로/커버리지 섹션을 감춘다.
- URL: `recommend?mode=feed&days=30&site=twitter&q=&sensitive=0`. 뒤로가기로 복원.

### 3-2. 카드

```
┌──────────────────────────────────────────────────────────┐
│ (G) 사이트 - 이름                    @uploader_key · 3시간 전 │
│                                                          │
│ 본문 텍스트(제목). pre-wrap, 12줄 클램프 + "더 보기"          │
│                                                          │
│ ┌──────────────────────────────────────────────┐         │
│ │  이미지 (max-height 510px, object-fit contain) │  1/4    │
│ └──────────────────────────────────────────────┘         │
│ #태그 #태그 +3                                            │
│ ♥ 12  RT 3  ★ 1  조회 1.2k  ·  폴더 트위터/퍼리  ·  연작 4장 │
└──────────────────────────────────────────────────────────┘
```

- 작성자 라벨은 프로젝트 규칙대로 `사이트 - 이름`(예: `twitter - GAMOU`). 아바타는
  편지 아이콘(이니셜 원) + 사이트 파비콘 배지로 대체한다(업로더 아바타 데이터 없음).
- 상대 시각(`3시간 전`) + 절대 시각 툴팁. 제목이 없으면 `#post_id` 한 줄로 대체.
- 지표는 `has_engagement` 일 때만. 없으면 `연작 N장`/`태그 N개`(현행 `metricsChips` 폴백).
- 미디어 배치: 1장 = 폭 전체, 2장 = 2열, 3장 = 1+2, 4장 이상 = 2×2(+`+N`). 최대 4장.
- 카드 클릭 → 현행 상세 모달(`openModal`) 재사용: 미디어 넘김·원문 열기·소스 편집·
  즉시 수집·색인 갱신·이 작가만 보기 그대로.
- 액션(카드 우상단 또는 모달): 작가 필터, 사이트 필터, 태그 → 검색어, 원문 열기.

### 3-3. 스크롤 · 상태

| 상태 | 화면 |
|---|---|
| 첫 로드 | 스켈레톤 카드 6장 |
| 더 불러오는 중 | 하단 스피너 1줄(`aria-busy`) |
| 끝 | `최근 30일 1,427건 모두 봤습니다` + 기간 넓히기 버튼 |
| 빈 결과 | "조건에 맞는 게시물 없음" + 필터 초기화 |
| 오류 | 인라인 오류 카드 + `다시 시도`(그 자리에서 같은 커서 재요청) |
| 상한 도달 | 자동 로드 중단 → `계속 불러오기` 버튼(자동 30페이지 = 720장) |

- 트리거: 리스트 끝 sentinel + `IntersectionObserver`(`rootMargin: 800px`). 중복 요청은
  `state.loading`/`state.cursor` 로 차단하고, 필터 변경 시 진행 중 요청을 abort 한다.
- `새 게시물 N개` 알약: 스크롤이 맨 위(`scrollY < 200`)일 때만 60초 주기로
  `since=<맨 위 posted_at>` 조회. 클릭하면 목록에 prepend 하고 **보던 위치를 유지**한다.
- 읽음 표식(P2): `localStorage` 에 필터별 마지막 본 `post_id` 를 남겨 재방문 시
  `여기까지 읽음` 구분선을 그린다.

### 3-4. 모바일

- 360px 폭에서 카드 패딩 12px, 텍스트 15px/1.45, 이미지 폭 100%.
- 하단 내비(`rec-bottom-nav`)는 그대로. 무한스크롤과 겹치지 않게 `padding-bottom: 72px`.
- 상단 compact 헤더(현행 `setCompact`)를 피드에서도 그대로 쓴다.

---

## 4. API 설계

### 4-1. `GET /api/recommendations/feed`

| 파라미터 | 기본 | 의미 |
|---|---|---|
| `days` | 설정 `recommendRangeDays`(30) | 0 = 전체 |
| `site` | `""` | 사이트 필터 |
| `q` | `""` | 제목·작성자·키·post_id·사이트·태그 LIKE (15ms/108k) |
| `include_sensitive` | 설정값 | `visible_clause` 적용 |
| `sort` | `posted` | `posted`(최신순) / `engagement`(반응순) |
| `limit` | 24 (최대 50) | 페이지 크기 |
| `cursor` | 없음 | 불투명 문자열(§4-2) |
| `since` | 없음 | 이 시각 **이후** 글만(새 글 알약). `limit ≤ 10` |

응답

```json
{
  "items": [ { "id": 1, "source_id": 55, "source_name": "GAMOU", "site": "twitter",
    "uploader": "gamou131", "uploader_name": "GAMOU", "post_id": "1709...", "url": "https://x.com/...",
    "posted_at": "2026-12-19T21:09:40", "title": "...", "tags": ["..."], "media_count": 4,
    "likes": 12, "retweets": 3, "bookmarks": 1, "views": 1200, "notes": 0,
    "has_engagement": true, "sensitive": false, "engagement": 23.2, "score": null,
    "folder_name": "트위터/퍼리", "thumbnail": "/api/posts/1/thumbnail" } ],
  "next_cursor": "eyJ2IjoxLCJzIjoicG9zdGVkIiwidCI6IjIwMjYtMTItMTlUMjE6MDk6NDAiLCJpIjoxLCJmIjoiYWIxMmNkMzQifQ",
  "has_more": true,
  "total": 1427,
  "sort": "posted",
  "cursor_reset": false,
  "filters": {"days": 30, "site": null, "q": null, "include_sensitive": false},
  "generated_at": "2026-12-20T09:12:33"
}
```

- `total` 은 **커서가 없을 때만** 센다(`select count(*)` 같은 조건). 이후 페이지는 생략.
- `has_more` 는 `limit+1` 조회로 판정한다(별도 count 없음).
- `since` 모드 응답은 `{items, new_count}` 이고 `next_cursor`/`total` 을 넣지 않는다.

### 4-2. 커서

`base64url(json)` — `{"v":1,"s":"posted|engagement","t":"<posted_at 또는 점수>","i":<id>,"f":"<filter hash 8hex>"}`

- `f` = `days|site|q|include_sensitive|sort|weights_hash` 의 sha1 앞 8자.
  **필터가 바뀐 커서는 무시**하고 1페이지를 주며 `cursor_reset: true` 로 알린다
  (필터를 바꾸면 기준 자체가 달라지므로 이어 붙이면 목록이 섞인다).
- 형식이 깨진 커서는 `400 invalid cursor`(프론트는 1페이지로 재시작).
- 정렬 규칙은 **항상 `(기준, id DESC)` 2단**이다. 동률 `posted_at` 이 흔하고(같은 초 다건),
  `id` 없이는 페이지 경계에서 중복·누락이 생긴다.

### 4-3. 쿼리 규칙 (구현)

```python
base = (select(PostIndex)
        .where(PostIndex.posted_at.is_not(None))
        .where(PostIndex.media_rel.is_not(None))
        .where(PostIndex.source_id.is_not(None))      # 썸네일 404 고아 행 제외
        .where(visible_clause(include_sensitive) or true()))
# posted
stmt = base.order_by(PostIndex.posted_at.desc(), PostIndex.id.desc()).limit(limit + 1)
if cursor:  # 키셋
    stmt = stmt.where(or_(PostIndex.posted_at < t,
                          and_(PostIndex.posted_at == t, PostIndex.id < i)))
# engagement
score = (PostIndex.likes*W.like + PostIndex.retweets*W.retweet + PostIndex.bookmarks*W.bookmark
         + PostIndex.replies*W.reply + PostIndex.quotes*W.quote
         + PostIndex.views*W.view + PostIndex.notes*W.note)
stmt = base.order_by(score.desc(), PostIndex.id.desc()).limit(limit + 1)
# 커서: or_(score < t, and_(score == t, PostIndex.id < i))
```

- 행 → dict 는 기존 `_row_to_dict` 재사용(+`source_name`). 새 직렬화기를 만들지 않는다.
- **형제 미디어를 응답에 넣지 않는다.** 실측 콜드 252~409ms 이고 그룹 캐시 상한(48)이
  창 내 업로더 수(84)보다 작아 계속 재스캔된다. 프론트가 카드 진입 시 1회 지연 조회한다.

### 4-4. 인덱스(선택)

현재 `ix_post_index_posted_at` 만으로도 0.1~3ms 가 나온다. 동률이 많은 기간에서 정렬
임시 B-tree 를 없애려면 `(posted_at, id)` 복합 인덱스를 쓰면 되고, 이미 멱등 생성
경로가 있다 — `core/database.py` 의 `_INDEXES` 튜플에
`("ix_post_index_posted_id", "post_index", "posted_at, id")` 한 줄을 더하면
부트 시 `CREATE INDEX IF NOT EXISTS` 로 기존 설치에도 적용된다(`database.py:271-292,414-421`).
모델 쪽 `PostIndex.__table_args__` 에도 같은 `Index(...)` 를 넣어 신규 설치와 맞춘다.
파괴적 변경이 아니므로 **P1 에서 측정 후 넣어도 되고, 생략해도 동작한다**.

---

## 5. 백엔드 구현

| 파일 | 변경 |
|---|---|
| `core/post_index.py` | `feed_page(session, *, days, site, query, include_sensitive, sort, limit, cursor, since, weights) -> dict` 추가. `_feed_clause`, `_cursor_encode/decode`, `_filter_hash` 는 모듈 내부 함수. 기존 섹션 함수는 손대지 않는다 |
| `server.py` | `@app.get("/api/recommendations/feed")` 라우트 1개. `recommendations()` 와 같은 `_session()`·설정 읽기·`weights_from_settings` 재사용. `since` 모드는 여기서 분기 |
| `server.py` | `static_cache_control` 은 `/api/` 가 이미 `no-store` 라 수정 불필요 |

계약 고정

- 기존 `/api/recommendations` 응답 키(`recent/popular/rare_uploaders/...`)를 **바꾸지 않는다**.
- 새 라우트는 `days/site/q/include_sensitive` 를 **기존과 같은 의미**로 해석한다
  (`q` 만 차이가 있다: 현행은 파이썬 부분일치, 피드는 SQL LIKE — `%`·`_`·`\` 이스케이프
  필수, 한글은 `lower()` 무영향).
- 인증·원격 서브패스는 기존 `/api/` 규칙을 그대로 탄다(추가 작업 없음).

---

## 6. 프론트엔드 구현

| 파일 | 변경 |
|---|---|
| `frontend/recommend.html` | 모드 토글(피드/다이제스트), `<section id="recFeed">`(툴바 + 리스트 + 센티널), `<script src="js/recommend-feed.js?v=1">` 추가. 다이제스트 섹션은 `data-mode="digest"` 로 묶어 숨김 처리 |
| `frontend/js/recommend-feed.js` | 신규 IIFE `window.RecFeed = {init, reset, setMode}`. 상태(`filters, sort, cursor, hasMore, loading, ids`)·IO·prepend·캡·스크롤 복원·에러 재시도 |
| `frontend/js/recommend.js` | 모드 전환 훅만: 피드 모드에서 기존 `load()` 를 부르지 않고 `RecFeed.init()` 위임. `openModal`·`normalizePost`·`mediaNeedsAuth` 는 `window.RecShared` 로 노출해 재사용 |
| `frontend/css/recommend.css` | `.rec-feed*`, `.feed-card*`, `.feed-media*`, `.feed-newpill`, `.feed-sentinel` (약 250~300줄) |
| `frontend/sw.js` | `SHELL_CACHE` v110 → v111, precache 에 `js/recommend-feed.js` 추가 |
| `frontend/recommend.html` | `?v=` bump: `recommend.css`, `recommend.js`, `api.js`(변경 시) |
| `tests/test_media_auth.py`, `tests/test_recommend_source_edit.py` | 고정 리터럴(`js/recommend.js?v=`, `SHELL_CACHE`) 갱신 |

상세 동작

1. 첫 진입: URL 파싱 → 필터 반영 → `request("/api/recommendations/feed?...")` → 렌더 → IO 시작.
2. 추가 로드: `next_cursor` 로 같은 요청. 받은 `items` 에서 **이미 그린 `id` 는 버린다**(방어).
3. 다중 미디어: `media_count > 1` 카드가 IO 로 보이면 `/api/posts/{id}/media` 1회 →
   `items[0..3].url` 로 그리드 교체. 실패하면 대표 썸네일 1장 유지(빈 칸 만들지 않는다).
4. 이미지: `loading="lazy" decoding="async"` + `data-media-path` → `API.attachImages(batch)`.
   원격에서는 축소본(`full=1` 은 모달에서만).
5. 스크롤 복원: `sessionStorage["rec-feed:<filterKey>"] = {cursor, hasMore, ids, scrollY}`.
   뒤로가기/모드 왕복 시 복원(P2). 복원이 실패하면 1페이지부터.
6. 상한: 자동 30페이지(720장) 후 버튼. DOM 은 카드 1장 ≈ 15~25 노드 → 720장 ≈ 1.5만 노드.

---

## 7. 성능 예산 (실측 기반)

| 구간 | 목표 | 실측/근거 |
|---|---|---|
| 피드 1페이지(30일) | < 50ms | 키셋 0.1ms + 직렬화 24행 |
| 피드 1페이지(전체) | < 300ms | 키셋 0.1ms + LIKE 15ms + count 1회 |
| 반응순 1페이지(전체) | < 200ms | 식 정렬 49ms |
| 썸네일 | 카드당 1요청, 뷰포트 근처만 | `loading=lazy` + TTL 이미지 캐시 |
| 형제 미디어 | 카드 진입 시 1요청 | 콜드 30~50ms/디렉터리(카드 1장 기준) |
| DOM | ≤ 720 카드 | 30페이지 캡 |

**금지**: 피드 경로에서 `window_rows`/`section_*` 호출(전체 기간 1.8초).

---

## 8. 테스트

`tests/test_recommend_feed.py` (신규, `local_client` 픽스처)

1. 7건 시드 → 24개 limit 으로 page1/page2 가 **겹치지 않고 내림차순**으로 이어진다.
2. `posted_at` 동률 3건 → `id DESC` 로 갈리고 페이지 경계에서 중복·누락이 없다.
3. 필터(`site`/`q`/`include_sensitive`)를 걸어도 페이지를 넘겨도 같은 조건이 유지된다.
4. `cursor` 위조/쓰레기 → 400. 다른 필터의 커서 → 1페이지 + `cursor_reset: true`.
5. `source_id`/`media_rel` NULL 행과 `posted_at` NULL 행이 빠진다.
6. 정확히 `limit` 건일 때 `has_more == False`.
7. `sort=engagement` 이 점수 내림차순이고, 동점 구간에서도 커서가 이어진다.
8. `since` 는 그 시각 이후만 주고 `new_count` 가 맞는다.
9. 응답에 `recent/popular` 키가 없다(기존 계약과 섞이지 않는다).
10. `q` 에 `%`·`_` 를 넣어도 리터럴로 취급된다.

`tests/ui_recommend_feed.test.js` (신규, node 실행 — 기존 `ui_*.test.js` 방식으로 함수 추출)

- 커서 파싱 실패 시 1페이지 폴백, `cursor_reset` 처리
- 병합 시 중복 `id` 제거, prepend 후 보던 위치 유지 계산
- 상한(720) 도달 시 자동 로드 중단

회귀

- `tests/test_media_auth.py`, `test_recommend_source_edit.py` 리터럴 갱신
- 기존 `test_recommend_*`(가시성/원격/공유 컨텍스트) 전부 통과 → 다이제스트 무회귀
- `.\.venv\Scripts\python.exe -m pytest` 전체 통과

---

## 9. 단계

| 단계 | 범위 | 완료 기준 |
|---|---|---|
| **P0** | `/api/recommendations/feed`(posted·필터·커서) + 피드 모드·카드·무한스크롤·상태 4종 | 30일 스크롤이 끊김 없이 이어지고, 기존 다이제스트 회귀 없음 |
| **P1** | 반응순 키셋, `since` 새 글 알약, 다중 이미지 지연 로드, 카드 액션(작가/사이트/태그), URL 상태 동기화 | 다중 이미지 카드가 4장까지 보이고 전체 넘김 동작 |
| **P2** | 읽음 표식, 스크롤 복원, 민감 블러, 키보드(`j/k`, 모달 `←/→`), 상한/계속 보기 | 뒤로가기 복원, a11y 점검 |
| **P3**(선택) | 로컬 저장/좋아요(새 테이블), 피드 검색 하이라이트 | 스키마 변경은 백업 + 되돌리기 절차 동봉 |

---

## 10. 수용 기준

1. 30일 필터에서 첫 페이지가 50ms 이내(서버 처리), 스크롤 추가 페이지도 동일.
2. 전체 기간에서도 1페이지가 300ms 이내 — `window_rows` 를 쓰지 않는다.
3. 페이지 경계에서 중복·누락 0건(동률 `posted_at` 포함).
4. 새 글이 색인되는 중에도 읽던 위치와 목록이 흔들리지 않는다.
5. 카드에 `사이트 - 이름`·상대시각·본문(없으면 post_id)·미디어·지표가 모두 나온다.
6. 다중 이미지 게시물은 카드에서 최대 4장, 모달에서 전체 넘김.
7. 360px 폭에서 가로 스크롤이 생기지 않는다.
8. 다이제스트 모드는 변경 전과 동일하게 동작한다(기존 테스트 통과).

---

## 11. 리스크 / 확인 필요

리스크

- `q` LIKE 는 인덱스를 못 타 108k 전 스캔(15ms). 한 페이지당 1회라 허용하지만
  검색어가 흔한 단어이고 기간이 전체면 누적된다 → `total` 은 첫 페이지에서만 센다.
- 콜드 형제 확장(30~50ms/디렉터리)과 `_MEDIA_GROUP_CACHE` 상한 48 은 서버 응답에 넣지
  않는 이유다. 나중에 서버로 옮기려면 TTL·상한을 먼저 늘려야 한다.
- 제목이 796자·줄바꿈 포함 → `white-space: pre-wrap` + 12줄 클램프 + `esc()` 필수.
- IO 중복 발화, 필터 연타, 느린 응답 → `loading`·`cursor`·`AbortController` 3중 방어.
- 셸 캐시: JS/CSS 변경 시 `SHELL_CACHE` 와 `?v=` 를 올리지 않으면 PWA 가 옛 스크립트를 문다.

확인 필요 (구현 전 결정)

1. **피드를 기본 화면**으로 둘지, 다이제스트를 기본으로 두고 피드를 탭으로 둘지.
2. 기간 기본값 30일 유지 여부. `전체`(104k)까지 무한스크롤을 허용할지, 1년 상한을 둘지.
3. 반응순 정렬(P1)이 실제로 필요한지 — 트위터식은 최신순 하나로 충분할 수도 있다.
4. 로컬 좋아요/저장(P3)이 필요한지 — 필요하면 `post_saved` 테이블과 백업 절차가 붙는다.
5. 이미지 크롭(타일 채움) vs 원본 비율(contain + 최대 높이) — 작품 잘림 허용 여부.
