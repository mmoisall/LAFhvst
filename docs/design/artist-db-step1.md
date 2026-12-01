# 작가(아티스트) DB 1단계 — 스키마 · legacy 임포터 · 단부루/e621 임포터 설계

확정 기준: 2026-12-01 사용자 정정(지역=태그, source 필수, 상태=enum, legacy 매핑 갱신).
구현: `core/models.py`(Artist/ArtistAccount/ArtistTag) · `core/artists.py` · `tests/test_artists.py`.
DB 반영은 `database.init_db()` 의 `create_all` 로 서버 기동 시 추가된다(기존 테이블 무변경).

## 1. 스키마

| 테이블 | 핵심 필드 | 규칙 |
| --- | --- | --- |
| `artists` | `name`, `dedupe_key`(unique), `status`, `status_changed_at`, `status_reason`, `confidence`, `source`, `review_status`, `note` | `status` = ACTIVE / ENDED / DELETED / RISK 단일값·상호배타, 기계가 갱신 |
| `artist_accounts` | `artist_id`, `site`, `account_key`(unique with site), `url`, `display_name`, `confidence`, `source`, `review_status` | 계정 1개는 작가 1명 소유. 자동 병합이 남의 계정을 빼앗지 않는다 |
| `artist_tags` | `artist_id`, `namespace`, `value`(unique with artist+ns), `source`, `confidence` | 지역은 `namespace='region'` |

### 지역 = 태그

- 고정 어휘: `한국 / 일본 / 중국 / 기타아시아 / 서양 / 기타` (`artists.REGION_VALUES`).
- **"미분류"는 값이 아니다.** 지역 미상 = 태그 없음. 조회는 태그 부재(`unclassified_artists`)로 한다. 나중에 확정되면 태그만 추가하면 되고, "미분류" 태그가 남는 문제가 원천적으로 없다.
- 어휘 밖의 값은 `normalize_region` 이 `ValueError` 를 낸다(조용히 "기타"로 뭉개지 않는다). `미분류`/빈 값/`?`/`unknown` 은 `None`(태그 없음).

### source 필수

- `human` = 사람 확정, `auto` = 자동 분류 워커의 **제안**.
- `auto` 제안은 확정 태그와 구분된다: `pending_tags()` 가 검토 대기열이고, `approve_tag()` 가 `source='human'` 으로 전환한다. `reject_tag()` 는 행을 지운다(제안은 확정 태그가 아니므로 흔적을 남기지 않는다).
- 사람 확정 지역 태그가 이미 있으면 `set_region(source='auto')` 는 아무 것도 하지 않는다 — 제안이 확정값을 덮으면 검토 대기열이 무의미해진다.
- 계정·작가 레코드도 `source` / `review_status`(pending/approved/rejected) / `confidence`(0..1) 를 같이 가진다.

### 상태 = enum (태그 금지)

- `artists.status` 한 컬럼. RISK=수집주기 단축 트리거, ENDED·DELETED=수집 중단 트리거(`status_allows_collection`).
- 태그 namespace 로 상태를 넣는 경로는 `_check_namespace` 가 막는다(`status`/`review`/`state` 예약).

## 2. legacy_artist_sheet.csv 매핑

| 시트 분류 | 지역 태그 | 상태 |
| --- | --- | --- |
| `a.a` | 한국 | ACTIVE |
| `a.b` | 기타아시아 → 일본계면 일본, 신호가 상충하면 태그 없음 | ACTIVE |
| `a.c` | 서양 | ACTIVE |
| `aa`(ECT) | 없음 | ACTIVE |
| `f.*` | 기존 지역값 유지 | ENDED |
| `!` 표시 | 유지 | RISK(분류 상태를 덮는다) |

- 일본계 판별(`detect_asia_region`): 계정명 가나 문자, 이름의 `日本`/`japan`, pixiv·nijie·fanbox 계정(픽시브 숫자 ID). 일본 신호와 한국 신호가 **동시에** 보이면 상충 = 애매 → 지역 태그 없음. 어느 신호도 없으면 기본 기타아시아.
- 열 인식: 헤더 한/영 힌트(분류·작가명·계정·지역·비고) → 실패 시 첫 데이터 행에서 분류 코드·이름 열을 추정. 분류 코드를 모르는 행은 이름/계정만 넣고 `unknown_category` 로 보고한다(데이터 유실 방지).
- 반환값은 검토용 요약: `imported / created / matched / accounts / regions / statuses / ambiguous / unknown_region / unknown_category / account_conflicts / errors`.
- 실행: `.venv\Scripts\python.exe tools\import_artist_sheet.py <csv> [--dry-run]`. `--dry-run` 은 롤백하고 요약만 낸다. 재실행은 멱등(dedupe_key·계정 unique 기준).

## 3. 단부루 / e621 임포터 설계

보루 둘 다 작가를 **태그**로 식별한다(단부루 category=1 artist, e621 `artist` 카테고리). 그래서 계정 테이블을 그대로 쓴다: `site='danbooru'|'e621'`, `account_key=<태그명>`.

1. **수집 단위**: 작가 태그 1개 = `artist_accounts` 1행 + `artists` 1행(이름은 태그 → `_` 를 공백으로, `other_names`/`aliases` 는 note 에 보관).
2. **출처 표기**: 보루에서 온 작가·계정·지역은 전부 `source='auto'`, `review_status='pending'`. 사람이 승인해야 `human`.
3. **신뢰도**: `confidence = min(1.0, log10(1 + post_count) / 4)` — 게시물 수 기반. 지역 태그 제안은 계정명·위키 문장에서 어휘 매칭될 때만 만들고 `confidence` 를 낮게(0.4) 준다.
4. **지역 추론 금지 기본값**: 근거가 없으면 지역 태그를 만들지 않는다("미분류" 금지 원칙과 동일).
5. **증분 커서**: 보루 API `/tags.json?search[category]=1&search[id_gt]=<cursor>&limit=1000`(단부루), e621 은 `/tags.json?search[category]=1&search[id_gt]=<cursor>`. 커서는 앱 설정(`AppSetting` 키 `artistImport:danbooru:cursor` / `...:e621:cursor`)에 남기고 1회 실행당 상한(예: 5,000 태그)을 둔다.
6. **레이트 리밋**: 단부루는 User-Agent 필수 + 초당 1요청 이하, e621 은 2req/s 이하. 실패는 `error_logger` 로 남기고 커서를 전진시키지 않는다.
7. **중복 병합 규칙**: `dedupe_key` 가 같으면 기존 작가에 계정만 붙인다. 다른 작가가 이미 가진 계정은 건너뛰고 `account_conflicts` 로 보고한다(자동 이동 금지).
8. **1단계 경계**: 스키마·임포터(legacy)까지. 보루 임포터는 위 규칙으로 **설계만 확정**하고, 자동 분류 워커·주기 수집 트리거(RISK 단축 / ENDED·DELETED 중단)는 2단계에서 붙인다. API 노출(`/api/artists`)도 2단계.
