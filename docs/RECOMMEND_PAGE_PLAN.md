# 기획: 종합 추천 페이지 (최근글 · 인기글 · 드문 업로더)

> 대상: `C:\Users\HUN\HUNcod\LAFhvst` (branch main, `d4e3990`)
> 목적: **설정한 최근 기간(range)** 안의 게시물 메타데이터를 종합해
> ① 최근글 ② 인기글 ③ 드문 업로더의 게시물을 한 페이지에서 본다.
> 본 문서는 구현 전 기획/설계서다. 구현은 별도 세션에서 진행.

---

## 0. 요약

- **게시물 단위 인덱스 테이블(`post_index`)** 을 새로 만들고, gallery-dl 메타데이터를 여기에 적재한다.
- 적재 경로 3가지: (a) `.metadata/**/*.json` 로컬 스캔(즉시·오프라인), (b) `gallery-dl -j` 시뮬레이션 덤프(기간 전체 백필, 다운로드 없음), (c) 파일명 파싱(최후 폴백: 날짜/작성자/게시물ID).
- 랭킹: 인기 = 사이트별 반응 지표 가중합 → (사이트, 기간) 내 백분위 정규화. 드문 업로더 = 기간 내 게시 수/중앙 게시 간격.
- API 1개(`GET /api/recommendations`)로 3개 섹션을 한 번에 반환, 새 페이지 `view-recommend` + `recommend.js`.
- 설정: 기간(7/30/90/365/전체), 사이트 필터, 민감 포함, 최소 반응, 희소 기준, 자동 색인.

---

## 1. 현재 상태(근거)

| 항목 | 사실 | 위치 |
|---|---|---|
| 수집 메타 | gallery-dl `--write-info-json` = metadata PP `event=init, filename=info.json` → **디렉터리당 1개**(마지막 포스트 1건) | `.venv/.../gallery_dl/option.py:869-873, 898-902` |
| 미디어별 메타 | `-P metadata -O mode=json -O directory=.metadata` → `<미디어명>.json` 을 `.metadata/<상대경로>` 에 생성(다운로드된 파일에만) | `core/gdl_executor.py:136-143`, `postprocessor/metadata.py:130-139,214` |
| 실제 커버리지 | 소스 55(`gamou131`) `.metadata/` 에 `info.json` **1개뿐**(미디어별 JSON 없음) | `twitter - gamou131 - gamou131/.metadata/` |
| 메타 필드(트위터) | `tweet_id,date,user,content,lang,sensitive,favorite_count,retweet_count,reply_count,quote_count,bookmark_count,view_count,retweet_id,...` | 위 info.json |
| 파일명 규칙 | `{date:%Y-%m-%d %H%M%S} - {user[name]} - twitter - {tweet_id}-{num}({filename}).{ext}` / 디렉터리 `twitter - {user[id]} - {user[name]} - {user[nick]}` | `data/gallery-dl.conf` |
| 파일 mtime | 업로드 시각과 거의 일치(예: 파일명 `2023-09-16 133445` → mtime `2023-09-16 22:32:43`) | 실측 |
| 날짜 파서 | `utils.upload_time_from_info` / `_INFO_DATE_KEYS`(upload_date,date,created_at,published,taken_at,post_date,timestamp) | `core/utils.py:336-396` |
| 메타 JSON→시각 경로 | `_find_info_path` (이번에 신규 정의) `.metadata/<rel>*.json` → 레거시 사이드카 | `core/utils.py:400-424` |
| 인기/점수 로직 | **없음**. 유일한 유사 = `models.dashboard_hot_picks`(소스 최근성 기반, 점수 = `history_count*10+file_count`) | `core/models.py:2522` |
| 이미지 서빙/썸네일 | `utils.list_image_files`, `server.ensure_thumbnail`, `GET /api/sources/{id}/images[/{index}]` | `server.py:1331-1388` |
| 페이지 추가 패턴 | `<section id="view-*" class="tab-panel">` + `nav.js VIEW_IDS` + `window.<Page>` IIFE + `app.js init()` + `?v=` 일괄 bump | `frontend/index.html:11,540-551,916-930`, `frontend/js/nav.js:4-82`, `frontend/js/app.js:345-378` |
| 설정 | `app_settings` 테이블(AppSetting PK key/value), `DEFAULT_SETTINGS` | `core/models.py:349`, `server.py:84-117`, `core/models.py:356,373` |
| 스케줄러 | APScheduler 아님. 30초 asyncio 루프 + `alt_trigger` 패턴 | `scheduler.py:21,65,87`; `server.py:342` |
| 수집 성공 훅 지점 | `gdl_executor.run_gdl` 성공 블록, `collect_with_failover` 성공 블록, `server._collect_source` ok 분기 | `gdl_executor.py:220-235`, `:728-744`, `server.py:2036-2049` |

**핵심 제약**: 지금 구조로는 기존 라이브러리(111개 파일)의 게시물 메타데이터가 사실상 없다(디렉터리 info.json 1건). 인기/날짜를 파일명·mtime만으로 얻으면 반응 지표(좋아요 등)가 없으므로, **백필 경로(b)** 가 필수다.

---

## 2. 데이터 모델

### 2-1. 새 테이블 `post_index` (SQLAlchemy `Base`, `init_db` 의 `create_all` 로 생성)

```python
class PostIndex(Base):
    __tablename__ = "post_index"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True)
    site: Mapped[str] = mapped_column(String(200), default="", index=True)
    uploader_key: Mapped[str] = mapped_column(String(200), default="", index=True)   # source.key 우선, 없으면 info author
    uploader_name: Mapped[str] = mapped_column(String(255), default="")
    post_id: Mapped[str] = mapped_column(String(120), default="", index=True)
    post_url: Mapped[str] = mapped_column(String(1024), default="")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_count: Mapped[int] = mapped_column(Integer, default=0)
    tags: Mapped[str] = mapped_column(Text, default="[]")            # JSON array
    likes: Mapped[int] = mapped_column(Integer, default=0)
    retweets: Mapped[int] = mapped_column(Integer, default=0)
    replies: Mapped[int] = mapped_column(Integer, default=0)
    quotes: Mapped[int] = mapped_column(Integer, default=0)
    bookmarks: Mapped[int] = mapped_column(Integer, default=0)
    views: Mapped[int] = mapped_column(Integer, default=0)
    engagement: Mapped[float] = mapped_column(Float, default=0.0)     # 원시 가중합
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    media_rel: Mapped[str | None] = mapped_column(Text, nullable=True) # 대표 미디어 상대경로(썸네일용)
    source_mtime: Mapped[float] = mapped_column(Float, default=0.0)    # 증분 판정용(파일 mtime)
    missing: Mapped[bool] = mapped_column(Boolean, default=False)      # 파일 삭제 감지
    indexed_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    __table_args__ = (
        UniqueConstraint("site", "post_id", name="uq_post_index_site_post"),
        Index("ix_post_index_posted_site", "posted_at", "site"),
    )
```

- 새 테이블이라 `_MIGRATIONS` 불필요(`create_all` 이 생성). 기존 DB 호환 OK.
- 정렬/필터는 전부 SQL(`posted_at`, `engagement`) → 요청 시 파일 스캔 없음.

### 2-2. 정규화 규칙 (`core/post_index.py`, 신규)

- `post_id`: `tweet_id|id|post_id|media_id|illust_id|key` 순 첫 값.
- `posted_at`: `utils._parse_info_datetime` + `_INFO_DATE_KEYS`.
- 반응 지표: `favorite_count|like_count|likes|score` → likes, `retweet_count|reblogs`, `reply_count|comment_count`, `quote_count`, `bookmark_count|bookmarked_count`, `view_count|views`.
- `media_rel`: 소스 디렉터리 기준 상대경로(대표 1개). 게시물 1건 = 미디어 N개 → 1행(`media_count=N`).
- 사이트 어댑터: `twitter`/`pixiv` 우선, 그 외는 위 키 폴백. 없는 지표는 0.

### 2-3. 인기 점수

```
engagement = W.like*likes + W.rt*retweets + W.bm*bookmarks + W.reply*replies + W.quote*quotes + W.view*views
score_norm = percentile_rank(engagement) within (site, window)     # 0..1, 사이트 간 비교 공정
```
- 기본 가중치: like 1, rt 2, bookmark 2, reply 1, quote 1, view 0.001 (설정으로 노출).
- 반응 지표가 전부 0인 사이트/게시물: `score_norm` 대신 `rarity`/최근성으로 폴백.

### 2-4. 드문 업로더

업로더(=소스) 단위 집계:
```
posts_in_range, gap_median_hours, best_score
rare = (posts_in_range <= rareMaxPosts) or (gap_median_hours >= rareMinGapHours)
```
- 보조 신호: `Source.learned_upload_cycle`(KDE 분) — 인덱스가 비었을 때 프록시.
- 드문 업로더 섹션 = rare 업로더 카드 + 각 업로더의 대표 게시물(점수 desc, 동점 시 최신).

---

## 3. 적재 파이프라인

`core/post_index.py` (신규 모듈)

| 함수 | 역할 |
|---|---|
| `normalize_post(info, site, source) -> dict \| None` | gallery-dl info dict → post_index 행 dict |
| `iter_metadata_jsons(directory) -> Iterator[(path, dict)]` | `.metadata/**/*.json` 순회(디렉터리 `info.json` 포함, post_id 로 dedupe) |
| `parse_filename(path, site) -> dict \| None` | 파일명 폴백(날짜/작성자/post_id) — 메타 없을 때 |
| `refresh_source_index(session, source, prune=True) -> dict` | 로컬 스캔 → upsert(증분: `source_mtime` 비교), 파일 사라지면 `missing=True` |
| `refresh_all(session) -> dict` | 전체 소스 순회(수동/스케줄) |
| `backfill_source(session, source, days, profile_id=None) -> dict` | `gallery-dl -j` 시뮬레이션 덤프 파싱 → upsert (**다운로드 없음**) |
| `section_recent(session, days, limit, site=None, q=None, include_sensitive=False)` | 최근글 |
| `section_popular(session, days, limit, min_engagement=0, ...)` | 인기글(정규화 점수) |
| `section_rare_uploaders(session, days, ...)` | 드문 업로더 + 대표 게시물 |
| `stats(session, days)` | 색인 수/소스 수/마지막 색인 시각/커버리지 |

**백필 명령(핵심)**
```
gallery-dl --config data/gallery-dl.conf --cookies <profile cookie> \
  -j -D <source download_directory> \
  [--date-after <range start>] <source.url>
```
- `-j/--dump-json` = 다운로드 없이 NDJSON 출력(`option.py:388`). stdout 을 한 줄씩 `normalize_post`.
- 프로파일 쿠키/재시도/수면은 기존 `gdl_executor` 로직 재사용(신규 함수 `dump_gdl_json` 를 `gdl_executor.py` 에 추가).
- 레이트리밋: 기존 프로파일 로테이션/학습(`browser_manager`, `collect_with_failover`)을 그대로 태우거나, 백필은 수동 1회 + 저속 고정.

**훅**: 수집 성공 시(`gdl_executor.py:220-235`, `:728-744` 또는 `server.py:2036-2049`) 설정 `recommendAutoIndex=true` 면 `refresh_source_index` 호출(소스 단위, 실패는 로그만).

---

## 4. 설정 키 (`DEFAULT_SETTINGS` + `app_settings`)

| 키 | 기본 | 의미 |
|---|---|---|
| `recommendRangeDays` | 30 | 기본 조회 기간(7/30/90/365/0=전체) |
| `recommendIncludeSensitive` | false | 민감 게시물 포함 |
| `recommendMinEngagement` | 0 | 인기글 최소 반응(정규화 전 원시값) |
| `recommendWeightLike` | 1 | 가중치 |
| `recommendWeightRetweet` | 2 | |
| `recommendWeightBookmark` | 2 | |
| `recommendWeightReply` | 1 | |
| `recommendWeightQuote` | 1 | |
| `recommendWeightView` | 0.001 | |
| `recommendRareMaxPosts` | 3 | 기간 내 이 개수 이하면 "드문 업로더" |
| `recommendRareMinGapHours` | 168 | 중앙 게시 간격이 이 이상이면 "드문 업로더" |
| `recommendAutoIndex` | true | 수집 후 자동 색인 |
| `recommendBackfillDays` | 90 | `-j` 백필 범위 |
| `recommendLastBackfillAt` | null | 상태 표시/스로틀 |

---

## 5. API

| 엔드포인트 | 응답 |
|---|---|
| `GET /api/recommendations?days=30&site=&q=&limit=24&include_sensitive=0` | `{recent:[Post], popular:[Post], rare_uploaders:[Uploader], stats:{...}, generated_at}` |
| `GET /api/recommendations/status` | `{indexed_posts, indexed_sources, total_sources, coverage, last_indexed_at, backfilling}` |
| `POST /api/recommendations/refresh` `{scope:"index"\|"backfill", source_id?}` | `{ok, task:"..."} ` (비동기, 진행은 status 폴링) |
| `GET /api/posts/{post_index_id}/thumbnail?full=0` | 대표 미디어 FileResponse (`ensure_thumbnail` 재사용, realpath 검증은 `source_image` 와 동일) |
| `GET /api/posts/{post_index_id}/media/{n}` | 게시물 n번째 미디어 |

`Post` = `{id, source_id, site, uploader, uploader_name, post_id, url, posted_at, title, media_count, likes, retweets, bookmarks, views, score_norm, rarity, thumbnail, sensitive}`.

`Uploader` = `{source_id, name, site, posts_in_range, gap_median_hours, best_score, rarity, recent:[Post], thumbnail}`.

---

## 6. 프론트엔드

1. `index.html`: `<section id="view-recommend" class="tab-panel">` 추가(필터바 + 3섹션 + 상세 모달), `nav-track` 에 `<button class="nav-btn" data-tab="recommend">추천</button>`.
2. `nav.js`: `VIEW_IDS.recommend="view-recommend"`, `switchPage` 에 `window.Recommend.refresh()` 훅.
3. `frontend/js/recommend.js` (신규 IIFE, `window.Recommend={init,refresh}`):
   - 필터바: 기간 셀렉트(7/30/90/365/전체) · 사이트 · 검색 · 민감 포함 · 정렬 · **색인/백필 새로고침** 버튼(진행률 표시).
   - 섹션 ① 최근글: 카드 그리드(썸네일·업로더·날짜·♥/RT·사이트 배지).
   - 섹션 ② 인기글: 순위 배지 + `score_norm` 게이지.
   - 섹션 ③ 드문 업로더: 업로더 카드(게시 수·중앙 간격·대표작) → 클릭 시 해당 업로더 게시물.
   - 카드 클릭 → 상세 모달(본문/태그/미디어 N개/원문 링크/"소스 열기").
   - 빈 상태/로딩/백필 중 폴링(`/api/recommendations/status`).
4. `api.js`: `getRecommendations(params)`, `getRecommendStatus()`, `refreshRecommendations(body)`.
5. `app.js init()`: `window.Recommend.init()`.
6. `style.css`: `.recommend-*` (`.widget-grid/.widget/.span-2/.metric/.muted` 재사용, `.rec-card/.rec-rank/.rec-badge/.rec-gauge` 추가). 7번째 nav 버튼 폭 확인.
7. `?v=` 전체 bump(현재 44 → 45).

---

## 7. 성능/정확성 유의

- 요청 경로에서 파일 스캔 금지 → 전부 `post_index` SQL. 썸네일은 기존 `data/thumbnails` 캐시.
- 증분 색인: `(site, post_id)` unique + `source_mtime` 비교. 재색인 시 사라진 파일은 `missing=True`(기본 목록에서 제외).
- 사이트별 지표 편차 → 어댑터 + percentile 정규화로 완화. 지표 0이면 최근성/희소성 폴백.
- 타임존: 기존 관례대로 naive local 정규화.
- 리트윗 제외는 이미 config(`retweets:false`) — 중복 게시물 방지.
- 백필은 네트워크/레이트리밋 비용 큼 → 기본은 로컬 색인, 백필은 수동 버튼 + `recommendLastBackfillAt` 스로틀.

---

## 8. 단계(권장)

- **P0**: `post_index` 모델 + `core/post_index.py`(로컬 스캔/정규화/최근·인기 쿼리) + `GET /api/recommendations` + `view-recommend` 최근/인기 섹션.
- **P1**: `gallery-dl -j` 백필(`dump_gdl_json`) + 드문 업로더 섹션 + `/api/posts/{id}/thumbnail`.
- **P2**: 설정 UI(가중치/희소 기준/자동 색인) + 수집 성공 훅 + 스케줄 갱신(30초 루프의 alt_trigger 패턴).

## 9. 수용 기준

1. 기간을 7/30/90/365/전체로 바꾸면 3개 섹션이 즉시 갱신된다(파일 재스캔 없이 <300ms).
2. 인기글은 사이트가 섞여도 공정한 순위(백분위)로 나온다.
3. 드문 업로더는 기간 내 게시 수/간격 기준으로 식별되고, 그 업로더의 게시물을 볼 수 있다.
4. 백필 후 기존 라이브러리 게시물(예: 소스 55)의 날짜·반응 지표가 채워진다.
5. 메타데이터가 전혀 없는 소스도 파일명 폴백으로 최근글에 나타난다.

## 10. 리스크 / 미해결

- 트위터 등에서 `-j` 백필 시 API 제한(레이트리밋) — 프로파일 로테이션 재사용 필요.
- 사이트별 info 키 상이 → 어댑터 유지보수 필요.
- `-j` 출력량이 큰 소스는 메모리/시간 — 스트리밍 파싱 + 소스별 상한.
- 파일명 규칙은 `data/gallery-dl.conf` 에서 사용자가 바꿀 수 있음 → 파싱 실패 시 mtime 폴백.
