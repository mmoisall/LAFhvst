# 에이전트 조율 계약 — 프로파일 페이싱/쿨다운 학습

프로파일별 학습은 **한도(다운로드 수)** 만이 아니라 **요청 간격·랜덤 지연·쿨다운 패턴**까지 다룬다.
에이전트는 아래 API로 그 상태를 읽고, 개입하고, 자기 판단을 기록한다. 읽기는 인증 없이 되고
쓰기(POST/DELETE)는 `manage` 스코프가 필요하다.

## 학습 항목

| 항목 | 저장 위치 | 의미 |
| --- | --- | --- |
| `learned_capacity` | `profiles` | 15분 윈도우(`USAGE_WINDOW_MINUTES`) 안에 허용되는 요청 수 |
| `learned_pace_seconds` | `profiles` | 다음 요청까지의 평균 간격(초). 0 = 아직 관측 없음(첫 성공에서 채움) |
| `learned_pace_jitter` | `profiles` | 간격을 흔드는 랜덤 폭(±비율, 0.05~0.75) |
| `learned_cooldown_pattern` | `profiles` | 종류별 적용 시간 EMA, 실측 회복 EMA, 지터, 백오프 상한(JSON) |
| `pace_override` | `profiles` | 수동 개입(JSON). 학습값은 덮지 않고 우선 적용만 한다 |
| 학습 이벤트 | `profile_learning_events` | 무엇이 얼마나 바뀌었는지 before/after + `actor`/`reason` |
| 조율 일지 | `agent_journal` | 에이전트가 남기는 판단·근거(append-only) |

## 학습 규칙 (요약)

- `rate_limit`(코드88/429): 간격 ×1.6 (연속 위반 시 지수 확대, 최대 ×8), 지터 ×1.15.
- `short_rate`(429 단기): 간격 ×1.25 — 완만하게.
- `success`: 목표 간격 `900 / capacity` 로 완만히 수렴. 단, **실측 간격이 목표보다 느리면 줄이지 않는다**(근거 없이 빨라지지 않음).
- `stable`(연속 `STABLE_RUNS_TO_SCALE`회 성공): 간격 ×0.9, 지터 ×0.97.
- 쿨다운 = `learned_cooldown_minutes` × 2^min(연속오류-1, 백오프상한) × 지터(±`pattern.jitter`).

실행 경로에서 이 값은 gallery-dl `--sleep-request <min>-<max>` 로 전달된다
(`gdl_executor._pacing_band`). 소스 설정에 `--sleep-request` 가 직접 들어 있으면 그 값이
우선하고(학습 밴드 미주입), `sleep_request` 파라미터로 전달되면 더 느린 쪽으로 합쳐진다.
`--sleep`(다운로드 사이 간격)은 아이템 설정을 그대로 쓰며 학습 대상이 아니다.

## 엔드포인트

| 메서드 | 경로 | 용도 |
| --- | --- | --- |
| GET | `/api/profiles/{id}/pacing?history=20` | 실효 페이싱 + 최근 이벤트/일지 |
| GET | `/api/profiles/{id}/learning?limit=50` | 학습 이벤트 원장 |
| POST | `/api/profiles/{id}/pacing` | 개입(간격/지터/쿨다운 기준) |
| DELETE | `/api/profiles/{id}/pacing?actor=&reason=` | 개입 해제(학습값 복귀) |
| GET | `/api/agent/pacing` | 전 프로파일 스냅샷 + 증분 이벤트/일지 + 커서 |
| GET | `/api/agent/journal` | 일지 조회(`since_id` 커서) |
| POST | `/api/agent/journal` | 일지 기록(201) |

### 개입

```json
POST /api/profiles/2/pacing
{"pace_seconds": 5.0, "jitter": 0.2, "cooldown_minutes": 30,
 "expires_minutes": 60, "reason": "한도 근접", "actor": "agent"}
```

- `pace_seconds`/`jitter`/`cooldown_minutes` 중 준 값만 덮는다. `expires_at`(ISO) 또는
  `expires_minutes` 를 주면 만료 후 자동으로 학습값으로 돌아간다(만료된 개입은 무시).
- 개입은 `pace_override` 학습 이벤트와 일지에 `actor`/`reason` 과 함께 남는다.
- 학습값 자체는 보존되므로 `DELETE` 로 언제든 복귀할 수 있다.

### 읽기 · 커서

```json
GET /api/agent/pacing?since_event_id=120&since_journal_id=44&limit=100
```

응답: `profiles[]`(`effective`/`learned`/`override`/`cooldown_pattern`), `events[]`, `journal[]`,
`cursor{since_event_id, since_journal_id}`. 받은 `cursor` 를 다음 호출에 그대로 넘기면
새 관측만 온다(폴링용).

커서 없이 처음 호출하면 **최신 `limit` 건**을 준다(오래된 순 정렬). 이력 처음부터 받지 않으므로
첫 호출만으로 현재 페이싱을 판단할 수 있다.

### 일지 기록

```json
POST /api/agent/journal
{"profile_id": 2, "kind": "observation", "actor": "agent",
 "message": "쿨다운 2회 연속 증가 → 간격 상향", "payload": {"pace_seconds": 4.5}}
```

## 개입 판단 기준

- `effective.pace_source == "override"` 이면 이미 누군가 개입한 상태다. 덮어쓰기 전에
  `override.actor`/`reason`/`expires_at` 을 확인한다.
- `in_cooldown` 이고 `consecutive_errors` 가 늘고 있으면 간격을 올리되 `cooldown_minutes` 는
  한 번에 두 배 이상 올리지 않는다(백오프와 중첩된다).
- `learned.pace_target_seconds` 는 한도/윈도우로 계산한 이론값이다. 실효 간격이 그보다 크게
  높으면 과잉 학습일 수 있으므로 `DELETE` 로 학습값 복귀를 검토한다.
- 조치 후에는 반드시 일지를 남긴다. 일지가 없으면 다음 에이전트가 같은 판단을 반복한다.
