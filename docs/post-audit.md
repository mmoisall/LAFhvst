# 과거 재조회 감사 (post audit)

수집은 "새 게시물이 있는가"만 본다. 이 감사는 반대 방향으로, **이미 받아 둔 게시물이
아직 원격에 있는가**를 주기적으로 확인한다. 목록만 조회하고 파일을 받지 않으므로
(`gallery-dl -J`) 사이트 요청 수십 건이면 한 소스를 훑는다.

- 구현: `core/post_audit.py`
- 스키마: `sources.audit_*`(`audit_post_cost` 포함), 테이블 `post_missing`
- 실행: `scheduler.py` 의 틱 → `server._audit_tick`
- API: `GET /api/agent/audit`, `POST /api/sources/{id}/audit`, `POST /api/audit/missing/{id}/ignore`

## 수집을 밀어내지 않는 규칙

1. 수집이 하나라도 돌고 있으면(`_active`/`_running` 비어 있지 않음) 감사를 시작하지 않는다.
2. 사이트 슬롯(`siteConcurrency`)이 가득 찼으면 그 사이트는 건너뛴다.
3. 슬롯은 0.5초만 기다려 본다. 못 잡으면 이번 틱을 그대로 넘긴다(대기하지 않는다).
4. 계정이 쿨다운/잠금이면 `deferred` 로 빠진다 — 수집과 같은 계정 선택 규칙을 쓴다.
5. 수집 컬럼(`run_status`, `last_attempt_at`)은 감사가 **건드리지 않는다**. 감사가
   마지막 실행 시각을 갱신하면 스케줄러의 수집 간격 판정이 밀려 실제 수집이 영영 돌지 않는다.
6. 한 틱은 소스 **1건**만 실행한다. 예산이 없어 `deferred` 되는 소스는 `audit_head_at`
   이 그대로라 후보 목록 앞자리를 계속 차지하므로, 틱마다 시작 자리를 민다
   (`due_source_ids(offset=...)`, 끝을 넘으면 앞으로 돌아온다). 회전이 없으면 한 사이트의
   예산 소진이 다른 사이트 감사를 통째로 막는다.

## 예산

```
window = learned_capacity - recent_usage                       # 15분 윈도우 여유
egress = egress_capacity * egressHeadroomRatio - egress_usage   # 사이트+프록시 공유 여유
pool   = min(window, egress)
pool  *= 0.5 + 0.5 * min(1, observations / 50)                  # 관측이 적으면 상한을 덜 믿는다
allowed = pool * auditBudgetShare                               # 기본 0.15
posts  = (allowed - 3) / cost                                   # 고정비용 3요청
```

- `cost` 는 게시물 1건당 요청 수다. 사이트 편차가 커서 **실측으로 보정**한다
  (`sources.audit_post_cost`, EMA α=0.5, 하한 0.02 / 상한 2.0):

  | 사이트 | 실측 | 비고 |
  |---|---|---|
  | e621 | ~0.1 이하 | 한 요청에 320건 |
  | twitter | ~0.04 | UserByScreenName + UserPhotoTimeline 로 50건 |
  | furaffinity | **~1.0** | 게시물마다 요청이 나간다 |

  실측값이 없으면 0.1 로 시작한다. furaffinity 를 0.1 로 두면 예산 46요청에 60건을
  요청해 실제 63요청이 나간다(실측 확인). 학습 후에는 43건으로 줄어 예산 안에 들어온다.
- `allowed < 3` 이면 그 소스는 감사하지 않고 `deferred(audit_budget)` 로 넘긴다.
- 실행 뒤 **실제 요청 수**(`-v` 로그의 응답 줄 수)를 `profile_add_usage` 와
  `egress_record_success` 에 적립하고 `profile_learning_events` 에 `actor='audit'` 로 남긴다.
  적립하지 않으면 감사 트래픽이 학습에 안 보이고, 429 가 나면 수집이 억울하게 감점된다.
- **429 를 맞으면 성공으로 적립하지 않는다.** 수집과 같은 순서로 압력을 남긴다:
  `profile_add_usage` → `profile_apply_rate_limit` → (그룹이면) `group_register_rate_limit`
  → `egress_record_pressure`, 학습 이벤트는 `kind='rate_limit'`(`actor='audit'`).
  이때 프로파일이 쿨다운에 들어가고, 쿨다운 동안 감사는 `deferred(profile_unavailable)` 이다.
- 요청 간격은 수집과 같은 학습 밴드를 `--sleep-request` 로 주입한다(사이트 하드 한도 포함).

### 계정 없는 소스(익명 감사)

소스 대부분은 명시 프로파일도 사이트 디폴트도 없이, gallery-dl 설정 파일의
크레덴셜만으로 수집된다(twitter 102개, naver·kemono·tumblr 등). 이 소스들은 15분
윈도우 여유를 알 수 없으므로 **이그레스 여유만** 예산으로 쓴다.

```
egress  = egress_capacity * egressHeadroomRatio - egress_usage   # 사이트+프록시
pool    = egress * (0.5 + 0.5 * min(1, egress_observations / 50))
allowed = pool * auditBudgetShare
```

- 이그레스 학습 행이 없으면 기본 상한(500)으로 만든 뒤 신뢰도 0.5 로 절반만 인정한다
  (관측 0 인 프로파일을 다루는 방식과 같다). 행을 만들지 않으면 예산이 0 으로 고정되어
  그 사이트는 영영 감사되지 않는다.
- 요청 간격은 이그레스에 학습된 `pace_seconds` 만 쓴다. 프로파일 학습은 건드리지 않는다.
- 사용량 적립도 이그레스에만 한다(`egress_record_success_for_site`). 프로파일 학습
  이벤트를 만들지 않으므로 계정 학습이 익명 트래픽으로 오염되지 않는다.
- 쿠키·프록시·clearance UA 는 프로파일이 없으므로 붙이지 않는다(설정 파일 값이 적용된다).
- 대신 **익명 429 는 이그레스 압력으로 기록되지 않는다**(`egress_record_pressure` 가
  프로파일을 요구한다). 감사는 그 소스를 이번 틱에서 빼는 것으로 그친다.

이 경로가 없으면 프로파일 없는 소스가 전부 `deferred(profile_unavailable)` 로 빠져
유효 프로파일이 없는 50개 소스가 영원히 감사되지 않는다(실측: 색인 보유 20개가 전부 막혀 있었다).

설정(모두 `app_settings`):

| 키 | 기본 | 의미 |
|---|---|---|
| `auditEnabled` | `true` | 감사 on/off |
| `auditBudgetShare` | `0.15` | 여유분 중 감사 몫 |
| `auditHeadCount` | `60` | head 패스 게시물 수 |
| `auditSweepCount` | `200` | sweep 패스 게시물 수 |
| `auditHeadMinutes` | `1440` | head 주기(분) |
| `auditSweepMinutes` | `360` | sweep 주기(분) |

## 패스

- **head**: `--post-range 1-N`. 최근 삭제를 빨리 잡는다(기본 하루 1회).
- **sweep**: `audit_cursor` 다음 위치부터 N개. 끝에 닿으면 커서를 0으로 되돌려 반복한다
  (기본 6시간마다). twitter 105개 소스 전체 1회 순회는 대략 하루~이틀.
- **verify**: 의심 건만 게시물 URL 로 1회 확인(실행당 최대 3건).

첫 감사에서 비교 대상이 비어 있으면(색인 행 0) 디스크를 한 번 훑어 `post_index` 를
만든다(`_bootstrap_index`). 감사는 `post_index` 를 기준으로 비교하므로 색인이 없으면
아무것도 잡지 못한다. 스캔은 소스당 1회만 하고 `sources.audit_indexed_at` 에 시각을
남겨 반복하지 않는다.

## 판정 — "삭제"가 아니라 "원격 소실"

| 상태 | 조건 | 동작 |
|---|---|---|
| `suspect` | 원격 목록에서 누락(반복돼도 유지) | 기록만 |
| `gone` | **단건 확인(`_verify_post`)이 없음을 확인** | `[RESCUED]` 격리 + 알림(`notifyOnPostMissing`) |
| `restored` | 다시 목록에 나타남 | 상태만 갱신(격리본은 남긴다) |
| `ignored` | 사용자가 무시 | 알림·집계 제외 |

목록 누락만으로는 `gone` 으로 올리지 않는다. 목록이 ID 연속 구간이 아닌 사이트
(예: tumblr 예약·소급 게시)에서는 멀쩡한 게시물이 반복해서 누락으로 잡히고, 누락
횟수로 격리·알림을 내보내면 오탐이 그대로 사용자에게 간다(tumblr head 1회에 84건,
sweep 1회에 122건 오탐 실측). 누락이 반복된 건은 verify 순서에서 앞으로 당겨진다
(`checks DESC`).

누락 판정은 **원격 목록이 덮는 기간 안**의 로컬 게시물만 대상으로 한다(경계 ±2시간).
그러지 않으면 head 패스(최신 60건)가 과거 게시물 수만 건을 한꺼번에 소실로 표시한다.
목록이 ID 내림차순인데 날짜가 어긋나는 사이트를 위해, 게시물 ID 가 목록의 가장 오래된
항목보다 작으면 날짜 창에 걸려도 판정하지 않는다(목록 끝까지 본 경우는 예외).

`gone` 은 삭제·비공개·밴·태그 이탈을 구분할 수 없으므로 UI 문구도 "원격 소실"이다.
로컬 파일은 지우지 않는다.

## 격리 폴더 `[RESCUED]`

```
<저장소 루트의 부모>/[RESCUED]/<저장소 루트 기준 상대경로>/<소스 폴더 기준 상대경로>
```

```
D:/LAF/[HVST]/[Artist]/_ 3GS/pixiv - x/a.jpg
→ D:/LAF/[RESCUED]/[Artist]/_ 3GS/pixiv - x/a.jpg
```

- `[RESCUED]` 는 저장소 루트(`[HVST]`)의 **형제**이고, 루트 기준 경로를 그대로 재현한다.
  격리본이 `[HVST]` 트리에 섞이지 않으므로 폴더 파일 수·색인·수집 스캔에 끼어들지 않는다.
- 하드링크는 같은 볼륨에서만 되므로 루트와 같은 볼륨일 때만 성립한다. 루트를 모르거나
  (상대 경로) 소스가 루트 밖이면 `<save_path>/[RESCUED]/<소스 폴더명>` 으로 물러선다.
- `post_missing.archived_rel` 은 격리 루트 기준 상대경로라 배치가 바뀌어도 그대로 유효하다.
  기존 `[RESCUED]` 를 옮긴 이력은 `backups/deleted-mirror-move-*.csv`(`src,dst,size,ino`)에 있다.
- 파일마다 `os.link` 를 먼저 시도하고, 실패하면 `copy2` 로 대체한다(방식은
  `post_missing.archive_method` 에 `link`/`copy` 로 남는다). 둘 다 실패하면 건너뛰고
  `archived_rel` 을 비워 둔다 — 격리는 보조 수단이고 판정을 되돌릴 이유는 아니다.
- `.metadata/` 사이드카도 같은 트리에 함께 넣는다.
- 알림 문구는 **실제로 복제된 파일 수**를 말한다. 로컬 파일을 찾지 못하면 복제를
  건너뛰었다고 알린다(격리 실패를 성공으로 보고하지 않는다).
- 목록 API 가 게시물을 하나도 안 주는 소스는 `audit_state='unsupported'` 로 7일 제외한다.

## 평탄화 뷰(cmB)에서 감추기

격리는 하드링크라 원본 폴더의 파일을 지우지 않는다. 하위폴더를 평탄화하는 cmb 는 원본
폴더를 그대로 훑으므로, 격리한 게시물이 평탄화 뷰에 계속 보였다. 그래서 감사가
`gone` 으로 올린 게시물의 파일은 cmb 동기화·정리에서 뺀다.

- 목록은 `post_audit.hidden_rels(source_dir, source_id, save_path, root_path)` 가 만든다.
  `gone` 행의 `media_rel` 에 더해, 격리 저장소(`archive_root`)를 훑어 같은 `post_id` 를
  가진 파일을 모두 채운다 — 멀티 이미지 게시물은 `media_rel` 한 줄로 다 덮이지 않는다.
- 정책은 `server._cmb_hidden_rels` 가 정한다: **cmb 에만** 적용하고 alt 는 그대로 둔다
  (alt 는 원본 구조의 반영본이다). `alt_paths.sync`/`prune` 은 `skip_rels` 로 목록만 받는다.
- `restored` 로 내려간 행은 다시 내보낸다. `ignored`(사용자가 무시)는 감춤 대상이 아니다.
- cmb 쪽에 이미 있던 사본은 `prune` 이 지운다. 내보내지 않는 파일을 "원본에 없다"로
  판정하는 기존 규칙을 그대로 쓰므로, 감춤을 적용한 뒤 한 번 정리를 돌려야 과거 사본이
  사라진다.

## 열어 보기

DB 탭 헤더 우상단 `⋮ → 🗂️ 구조된 저장소`가 `POST /api/library/reveal-rescued`
를 부르면 탐색기로 격리 루트를 연다. `[RESCUED]` 는 저장소 루트의 형제라 DB 폴더 행이
없으므로, 서버가 `models.library_root` 로 루트를 찾아 경로를 계산한다(로컬 전용, 원격 403).

- 격리본이 아직 없으면 없는 폴더를 만들지 않고 가장 가까운 상위 폴더를 열며 `exists=false`
  로 답한다(UI 는 "아직 구조된 저장소가 없습니다" 로 알린다).
- 루트를 모르면(루트 행 없음·상대 경로) 열 대상이 없으므로 404 다.

## API

`GET /api/agent/audit?source_id=&state=&limit=`

```json
{
  "counts": {"suspect": 3, "gone": 11},
  "sources": [{"source_id": 166, "source_name": "...", "suspect": 0, "gone": 2}],
  "items": [{"post_id": "...", "state": "gone", "post_url": "...", "archived_rel": "..."}],
  "budgets": [{"profile_id": 4, "capacity": 500, "usage": 12, "egress": 440, "allowed": 62}],
  "runner": {"enabled": true, "running": [], "last": {"status": "ok", "requests": 1}},
  "settings": {"auditBudgetShare": 0.15}
}
```

`POST /api/sources/{id}/audit` 는 같은 예산·가용성 판정을 그대로 적용해 즉시 1회 돌린다.
