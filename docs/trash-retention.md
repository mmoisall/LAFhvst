# 휴지통 보관 정책과 종료 소스 '확인완료'

삭제 전 백업(`data/trash`)의 보관 규칙과, 설정 > 종료 소스의 '확인' 동작 계약이다.
구현은 `core/trash.py`, `core/models.py`(`confirmed_at`), `frontend/js/app.js`,
`frontend/js/trash.js`, `frontend/js/trash-page.js` 에 있다.

## 보관 정책

예전에는 "30일 또는 100개"를 넘기면 무조건 지웠다. 그런데 백업 한 건은 1~2KB
매니페스트라 30일이 오기 전에 100개 상한이 먼저 걸린다(실측: 이틀치 로그 백업으로
100건). 정작 오래된 백업은 남을 기회 없이 사라졌으므로, 나이 구간별로 남기는 밀도를
낮춘다.

| 나이 | 남기는 규칙 | 대략 상한 |
| --- | --- | --- |
| 7일 이내 | 전부 | 200 |
| 7~30일 | 하루 1건 | 24 |
| 30~180일 | 주 1건 | 21 |
| 180일 초과 | 월 1건 | 연 12 |

- 같은 버킷(하루/주/월)에서는 **가장 최근 1건**을 남긴다.
- 가장 최근 백업 1건은 나이와 무관하게 항상 남는다 — 휴지통이 통째로 비면 방금 지운
  항목을 되돌릴 방법이 없다.
- 30일 이내라도 200개를 넘으면 넘긴 만큼 오래된 것부터 지운다.
- `prune()` 은 휴지통 폴더의 파일, 이름 규칙(`[A-Za-z0-9._-]+`) 밖 항목은 건드리지 않는다.

### 판정은 한 곳에서

`trash.retention_plan(entries, now)` 가 유일한 판정기다.

- `list_items()` 가 같은 함수로 `prunable`(다음 정리에 지워질 항목)을 표시한다.
- `prune()` 이 그 목록대로 지운다.
- 두 곳이 갈라지면 화면의 "다음 정리에서 삭제" 표시가 거짓말이 된다.

### 언제 도는가

1. 백업을 새로 만들 때(`trash.create`).
2. 앱 기동 시 1회(`server.lifespan`). 잘 쓰지 않는 앱도 오래된 백업을 정리한다.
3. 화면에서 '지금 정리' / '정리' 를 누를 때 — 먼저 `dry_run` 으로 건수를 받아 묻고 지운다.

## API

`GET /api/trash?limit=50` (manage 스코프)

```json
{
  "items": [{"id": "...", "kind": "source", "created_at": "...", "counts": {},
             "size": 1433, "age_days": 10.0, "retention": "하루 1건", "prunable": false}],
  "total": 100,
  "candidates": 3,
  "retention": [{"label": "최근 7일 전부", "days": 7.0, "bucket": null, "quota": 200}]
}
```

`POST /api/trash/prune?dry_run=true|false` (manage 스코프)

지우지 않고 세기만 하려면 `dry_run=true`. 응답은 `{ok, dry_run, kept, removed, candidates}`.

## 종료 소스 '확인완료'

행의 '확인'은 소스를 **지우지 않는다**. `sources.confirmed_at` 도장만 남겨 목록에서
'확인완료' 묶음으로 옮긴다(`PUT /api/sources/{id}` `{"confirmed": true|false}`).

- 상태(`status`)·수집 여부·다운로드 파일은 그대로다. 수집 중단은 계속 유지된다.
- 되돌리기는 확인완료 행의 '되돌리기'(`confirmed: false`)다. 그래서 '확인'은 묻지 않는다.
- 실제로 치우려면 확인완료 행의 '휴지통으로'를 쓴다 — `DELETE /api/sources/{id}`
  (백업 스냅샷 + DB 행 삭제, 파일은 남음). 이 경로만 한 번 묻는다.
- **상태가 바뀌면 확인은 자동으로 풀린다**(`set_source_status`, 자동 복귀 포함). 이전
  상태에 대한 확인은 의미가 없고, 남겨 두면 다시 멈춘 소스가 확인 대상에서 숨는다.
- 휴지통에서 복원한 소스는 정상(ACTIVE)으로 돌아오므로 `confirmed_at` 도 비운다.
- 같은 요청에 상태와 확인을 함께 보내면 확인이 이긴다(상태 처리가 먼저 확인을 지운다).

DB 탭은 확인완료 소스를 회색(`.db-item.confirmed-row`, `status-confirmed` 배지)으로
그린다. 수집 여부는 그대로라 생애주기 배지만으로는 구분되지 않기 때문이다.
