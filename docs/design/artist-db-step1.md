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

- 고정 어휘 259값 (`artists.REGION_VALUES`): 국가 250(ISO 3166-1 249 + 코소보 `xk`; 남극 `aq` 는 대륙 값 `antarctica` 와 같은 대상이라 제외) + 대륙 8(`asia` `europe` `africa` `north-america` `south-america` `oceania` `antarctica` `etc`) + 묶음 1(`west`). 별칭 813개 — 코드·한국어·영어 이름이 같은 값으로 접힌다.
- `asia` = 대륙만 아는 경우, `asia-etc` = 아시아인데 국가 미상. `asia-etc` 는 `region_closure` 가 `asia` 를 파생하므로 `asia` 필터가 둘 다 잡고, `asia-etc` 필터는 기타아시아만 잡는다.
- 중복 허용: 국가 여럿(이중 국적)은 그대로 둔다. **같은 사실을 두 번 말하는 조합**만 저장 전 `collapse_region_values` 가 접는다 — 국가가 있으면 그 대륙 제거, 실제 아시아 국가가 있으면 `asia-etc` 제거, 값이 여럿이면 `etc` 제거. 값 상한은 없다(`CLASSIFICATION_CARDINALITY = {rating: 1, region: None}`).
- **"미분류"는 값이 아니다.** 지역 미상 = 태그 없음. 조회는 태그 부재(`unclassified_artists`)로 한다. 나중에 확정되면 태그만 추가하면 되고, "미분류" 태그가 남는 문제가 원천적으로 없다.
- 어휘 밖의 값은 `normalize_region` 이 `ValueError` 를 낸다(조용히 "기타"로 뭉개지 않는다). `미분류`/빈 값/`?`/`unknown` 은 `None`(태그 없음).

### source 필수

- `human` = 사람 확정, `auto` = 자동 분류 워커의 **제안**.
- `auto` 제안은 확정 태그와 구분된다: `pending_tags()` 가 검토 대기열이고, `approve_tag()` 가 `source='human'` 으로 전환한다. `reject_tag()` 는 행을 지운다(제안은 확정 태그가 아니므로 흔적을 남기지 않는다).
- 사람 확정 지역 태그가 이미 있으면 `set_region(source='auto')` 는 아무 것도 하지 않는다 — 제안이 확정값을 덮으면 검토 대기열이 무의미해진다.
- 자동 경로는 교체(`set_region`)가 아니라 **가산**인 `propose_region()` 을 쓴다: 기존 값은 지우지 않고 없는 값만 `source='auto'` 로 더하며, 기존 값과 합쳐 접은 뒤 남은 것만 제안한다(확정 국가의 파생 대륙이 값으로 굳지 않게). 승인 전 제안은 소스 태그에 미러되지 않는다.
- 제안 근거(`detect_region_guess`): 이름 표기의 가나/한글 신호만 쓴다. 플랫폼(pixiv 등)은 국적 근거가 아니므로 제외하고, 근거가 없으면 제안하지 않는다(`asia-etc` 추측 금지). 첫 호출자는 `import_source_ratings`(confidence 0.4).
- 검토는 `approve_region_proposal()` 이 맡는다: 승인 시 확정 전환과 소스 태그 미러를 **그 시점에** 맞춘다. 그 사이 다른 확정 값이 생겨 제안이 상위 단계로 붕괴하면 승인하지 않고 `implied` 로 돌려준다(파생 대륙을 저장 값으로 굳히지 않기 위해). CLI 는 `tools/review_region_proposals.py`(목록·승인·반려, 기본 dry-run).
- **폴더는 지역 근거가 아니다**: `[K]`/`[A]`/`[W]` 는 2026-12-11 에 `[Artist]` 컨테이너 하나로 합쳤고, 폴더 이름을 읽어 지역을 확정하던 경로(`detect_region_from_folder`·`source_region`·`apply_region_from_folders`·`tools/set_region_by_folder.py`)는 제거했다. 폴더는 이관 시점의 1회 입력이었고, 이후 분류는 태그(`artist_tags`, namespace='region')가 맡는다. 확정 값은 `source='human'` 이라 폴더를 옮겨도 유지되고, 새로 수집한 작가는 이름 표기 제안(`propose_region`) → `tools/review_region_proposals.py` 승인 경로로만 채운다.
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

## 4. `[K]`/`[A]`/`[W]` 폴더 행 제거 (2026-12-11) — 롤백 포함

`[Artist]` 통합 후 세 폴더는 DB·디스크 모두 빈 껍데기였다(소스 0, 자식 0). 태그가 지역 정본이 된 뒤로는 UI 에 빈 그룹으로 남는 것 외 의미가 없어 DB 행 3개만 지웠다.

| id | 이름 | parent_id | 소스 | 자식 |
| --- | --- | --- | --- | --- |
| 5 | `[K]` | 1 `D:/LAF/[HVST]` | 0 | 0 |
| 37 | `[A]` | 1 | 0 | 0 |
| 42 | `[W]` | 1 | 0 | 0 |

- 삭제는 SQL `WHERE` 가드(이름 일치 + 자식 0 + 소스 0)를 통과한 행만 지웠다. 코드 경로 수정은 없다 — DB 행 정리만 한 작업이다.
- 디스크 디렉터리 `D:\LAF\[HVST]\[K]`, `[A]`, `[W]` 는 **빈 상태로 그대로 남겼다**(삭제하지 않음). 롤백 시 재생성 불필요.
- `models.delete_folder` 가 하는 `reactive_rules.target_folder_id` NULL 처리는 대상 0건이었다.
- 검증: 삭제 후 `sources` 219행(폴더 지정 218), 고아 소스·고아 폴더 0, `artists` 196, 지역 태그 163, `/api/folders` 82행 — 삭제 외 변화 없음.

### 롤백

1. **전체 되돌리기** — 삭제 직전 스냅샷 `lafhvst.db.before-kaw-folder-remove-20261211-2018`(repo 루트, `folders` 85행, `PRAGMA quick_check=ok`, SQLite backup API 로 WAL 반영 상태를 뜬 것). 앱 종료 → `lafhvst.db` 교체 → `lafhvst.db-wal`·`lafhvst.db-shm` 삭제 → 재기동.
2. **행 3개만 되돌리기** — 원본 id·`created_at` 그대로 재삽입:

```sql
INSERT INTO folders
  (id, name, parent_id, config, cyc_option, cyc, log_level, tag_list, memo,
   created_at, profile_group_id, order_index, profile_id)
VALUES
  (5,  '[K]', 1, '{"date_mode": "incremental"}', 2, 1, 'INFO', '', NULL,
   '2026-10-04 02:03:48.829369', NULL, NULL, NULL),
  (37, '[A]', 1, '{"date_mode": "incremental"}', 2, 1, 'INFO', '', NULL,
   '2026-10-04 02:03:48.933345', NULL, NULL, NULL),
  (42, '[W]', 1, '{"date_mode": "incremental"}', 2, 1, 'INFO', '', NULL,
   '2026-10-04 02:03:48.948936', NULL, NULL, NULL);
```

`DELETE /api/folders/{id}`(휴지통 백업) 경로는 이번에 쓰지 않았다. 그 복원은 `parent_id` 를 스냅샷 내부에서만 매핑하므로 `[HVST]`(id 1)가 스냅샷에 없으면 루트로 복원되고 id 도 새로 발급된다. 위 SQL 은 id·부모를 원본대로 되돌린다.

## 5. 대체경로 트리 `D:\LAF\[cmb]` · `D:\LAF\[alt]` 매니페스트 · 복원 (2026-12-11)

두 트리는 `[Artist]` 통합 전 구조를 그대로 비추는 구형 대체경로 미러다. 매니페스트를 뜬 뒤 삭제했다가 같은 매니페스트로 **전량 복원**했고, 현재 상태는 작업 전과 같다(경로·파일 수·크기 불일치 0).

| 트리 | 파일 | 용량 | 구성 |
| --- | --- | --- | --- |
| `D:\LAF\[cmb]` | 43,581 | 40.74 GiB | 작가별 평탄화 묶음 `_ X_co` 28개 (트리 직속) |
| `D:\LAF\[alt]` | 10,635 | 4.11 GiB | 소스 구조 유지 사본 6개 (트리 직속) — `_ 타라코드`, `_ Nundang`, `_ elele`, `_ hikari`, `_ southway`, `_ 리코더방문판매원` |

- **중복 실태**(`[HVST]` 293,238개 대조): `[cmb]` 43,578개가 `[HVST]` 와 동일 inode, 3개는 이름·크기 동일 사본 → 고유 파일 0. `[alt]` 는 5,071개 하드링크 + 5,560개 사본이고 나머지 4개는 이름만 달라 매칭이 안 됐을 뿐 내용이 `[HVST]` 에 있다(아래 표). 두 트리 44.85 GiB 중 실제 추가 점유는 약 1.58 GiB.
- **DB 무관**: `folders`(1건)·`sources`(9건) 의 `alt_paths`·`cmb_paths` 는 모두 빈 배열이고 `resolve_targets` 는 `<원본 폴더>_alt|_cmb` 파생값만 만든다. `_ X_co` 의 `_co` 접미사는 현재 코드에 없는 옛 명명이다.
- **매니페스트**: `backups/mirror-cmb-alt-manifest-20261211-2024.csv` (54,216행, 컬럼 `kind,deleted_path,size,twin,twin_path`). `twin`(`hardlink`/`copy`/`none`)과 원본 경로가 남아 있어 배치를 그대로 재현할 수 있다.
- **복원 검증**: 43,581 / 10,635개, 누락 0 · 추가 0 · 크기 불일치 0. `[HVST]` 293,239개(구제 1개 포함), `folders` 82 · `sources` 219 · `artists` 196 · `artist_tags` 323 불변.
- **유일본 1개 구제**: `[alt]\[K]\_ Nundang\...\2024-06-04 054103 - ndfrskr - twitter - 1797866131639902569-1(GPNNrPUbMAALPlK).jpg` (419,703 B, SHA1 `DD17870C…`) → `[Artist]\_ Nundang\twitter - 1519639968553246723 - Nundang(ndfrskr)\` 에 같은 이름으로 복사(해시 일치). 같은 게시물의 `-2` mp4 만 `[Artist]` 에 있어 이 이미지가 실제로 빠져 있었다. 이 사본은 그대로 둔다.

### 복원 절차

1. 매니페스트를 읽어 `twin_path` 로 하드링크, 실패하면 `copy2` 로 폴백:

```python
import csv, os, shutil
with open('backups/mirror-cmb-alt-manifest-20261211-2024.csv', encoding='utf-8') as f:
    for row in csv.DictReader(f):
        twin = row['twin_path']
        if not twin:
            continue
        os.makedirs(os.path.dirname(row['deleted_path']), exist_ok=True)
        try:
            os.link(twin, row['deleted_path'])
        except OSError:
            shutil.copy2(twin, row['deleted_path'])
```

2. `twin` 이 `none` 인 4행은 이름만 다른 동일 내용 파일이라 아래 표의 경로를 `twin_path` 로 지정해야 한다(해시 일치 확인 완료).

| 매니페스트 4행의 원본 | 지정할 경로 |
| --- | --- |
| `[alt]\[1]\_ 타라코드\기타 복구\Ep2kXTQXUAwwRXq.jpg` | `D:\LAF\Ep2kXTQXUAwwRXq.jpg` |
| `[alt]\[K]\_ elele\231__elele4343_…1487267015136264193…jpg` | `[Artist]\_ elele\twitter - …- elele(elele4343)\2022-01-29 033103 - …-1(FKPVb8BagAILavn).jpg` |
| `[alt]\[K]\_ hikari\…1890769058217300011-1(Gj1cbcAaEAAap8m).jpg.part` | `[Artist]\_ hikari\twitter - …- 어쩌고청년(ciyberpuppy)\…same….jpg` |
| `[alt]\[K]\_ Nundang\…1904053322962842026-1(GmyOZVJbwAA8Gmp).jpg.part` | `[Artist]\_ Nundang\twitter - …- 눈당(MUGOFISH)\…same….jpg` |

3. 앱의 대체경로 동기화로는 재현되지 않는다. 그 경로는 아이템별 `<원본>_alt|_cmb` 만 만들기 때문에 두 트리의 `[K]`/`[A]`/`[W]`/`[1]` 계층은 복원되지 않는다.

### 그룹 계층 제거 (2026-12-11)

`[1]`·`[A]`·`[K]`·`[W]`·`[[3D` 는 `[Artist]` 통합으로 근거가 사라진 옛 구분이다. `[Artist]` 이관과 같은 방식으로 작가 폴더를 트리 루트로 올리고 빈 그룹 디렉터리를 지웠다 — `[cmb]` 28개, `[alt]` 6개 이동, 파일 수 43,581 / 10,635 불변(경로가 한 단계 짧아졌을 뿐 누락·추가·크기 불일치 0). 그룹 이름이 작가 폴더 이름과 겹치지 않아 치환 충돌은 없었다.

`[Artist]` 안으로 더 옮길지는 미정이다. 옮기면 `_ X_co` 28개가 `[Artist]` 의 DB 폴더 66개와 짝이 맞지 않는 미등록 디렉터리로 섞이고, `[alt]` 의 5개는 동명 작가 폴더에 병합되면서 옛 이름의 소스 폴더가 병렬로 늘어난다(`_ Nundang` 기준 하위 15개 중 11개가 `[Artist]` 의 이름과 다름).

## 6. 태그 조회·편집 경로 (2026-12-14)

### 미러 방향

진실은 `artist_tags`(namespace `region`/`rating`)이고 `sources.tag_list` 는 파생 사본이다. 저장할 때 `artists.sync_source_tags` 가 작가 값으로 소스를 덮는다(`update_source` 도 이름·사이트·키·태그를 받으면 마지막에 다시 부른다).

역방향은 `artists.adopt_source_tags` 이고 **부르는 쪽이 명시할 때만** 돈다(`payload["adopt_tags"]`). 소스 저장 경로 전체에 걸면 위 계약이 깨지고, 동기화·이관이 만든 소스까지 남의 작가 값(지역·등급)을 바꾼다. 프런트는 편집 창에서 태그 칸을 손으로 고쳤을 때만 플래그를 세운다(`modals.js`).

- 상속 표기(`.ih`/`.iih`)는 adopt 대상이 아니다. 부모에서 물려받은 표시일 뿐이라 값으로 굳히면 자식 소스 하나를 저장할 때마다 부모 지역이 그 작가 값이 된다(`_adopted_values` 가 `scope != 'self'` 를 뺀다).
- 토큰 부재는 해제가 아니다. 태그 칸을 비워도 작가 값은 남는다 — 해제는 `clear_region`/`clear_rating` 몫이다.

### HTTP

| 엔드포인트 | 하는 일 |
| --- | --- |
| `GET /api/tags` | 자동완성 어휘 — `folders`·`sources` 의 `tag_list` 빈도 + 아직 안 쓴 분류 태그(`count` 0) |
| `GET /api/sources/{id}/post-tags` | 편집 창 보조 어휘 — 그 소스 게시물의 `post_index` 태그(태그를 안 싣는 사이트는 빈 배열) |
| `GET /api/artists` | 작가 보드 — 지역·등급·검토 대기열(`artists.tag_board`) |
| `PUT /api/artists/{id}/region` · `/rating` | 확정 값 교체(빈 목록·미분류 표기는 해제), 소스 미러는 `set_region`/`set_rating` 이 맞춘다 |
| `POST /api/artists/pending/{tag_id}/approve` · `/reject` | `auto` 제안 승인(human 전환) / 반려(행 삭제) |

### 화면

- DB 헤더 `⋮` → 작가 태그(`frontend/js/artists.js`): 대기열 승인·반려, 지역 필터(`지역 전체`/`지역 없음`/값별), 이름·지역 검색, 정렬(이름·지역·등급·소스).
- 태그 입력 자동완성(`frontend/js/modals.js`): 접두사 일치 우선 → 부분 일치, 지역 태그는 한국어 이름 병기, `↑`/`↓`·`Enter`·`Tab`·`Esc`.
- 상속 범위 토글(`.tag-scope`): 입력 칸 아래 `자체`/`1단계`/`전체` 세 버튼. 고른 값은 다음에 고르는 태그의 접미사(`""`/`.ih`/`.iih`)이고, 캐럿이 안에 있는 이미 친 토큰의 접미사도 즉시 바꾼다(겹쳐 붙이지 않고 뗀 뒤 다시 붙인다). 목록에서 고른 이름에 이미 접미사가 있으면 토글이 `자체`일 때만 그것을 존중한다. 판정 정본은 `utils.parse_tag`·`resolve_effective_tags` 이고 화면은 접미사만 다룬다(`tests/ui_tag_scope.test.js` 가 문자열 일치까지 확인).
- 태그 facet 필터(`#dbTagFilters`, `frontend/js/db.js`): 칩 클릭 = 포함(AND), `Shift`/`Alt`+클릭 = 제외. 판정은 `effective_tags`(상속 포함) 정확 일치이고 이름·메모 부분일치는 보지 않는다.
