# STATUS — LAFhvst 운영 (24h 상주)

갱신: 2026-11-30 08:25 KST (오류 로그 카테고리 분류 보강·백필 완료) · 담당: main 오케스트레이터

## 요약 (5줄)
- 현재: 정상(pid 24500). settings/diag 200 — `checkout 113,909 == checkin 113,909`, `in_use 0`, `slow 0`, `NullPool`. 
- 다음: 14:00 점검. 재시작 불필요(서버는 계속 워킹트리 기준, 코드 변화 없음).
- **커밋 정리 완료(2026-11-30 00:55)**: 미커밋 36건을 논리 8커밋으로 확정(HEAD `21d66b4`), 워킹트리 클린. 이제 배포 코드 = HEAD.
- **오류 기준선**: `server.err` 기동 로그만, 신규 500/QueuePool/크래시 **0**. 커밋 전후 `pytest` 192 passed 동일.
- 블로커/리스크: 없음. Twitter 보호계정(236) 인증은 외부 조건, `gallery-dl_error.log` 정리 정책은 여전히 승인 대기.

## 주의: 동시 작업
- ~~2026-11-08 14:00 기준 DB pool 수정 코드 미커밋 상태 배포~~ → **2026-11-30 00:55 해소**: `tools/_commit_split.py`(담당 에이전트가 남긴 분할 계획)을 실행해 6개 논리 커밋(twitter keys / NullPool+session-outside I/O / trash / recommend / peer guard / UI) 확정, 누락 hunk 2건(post_index twitter URL, docs)은 별도 커밋. 헬퍼 스크립트는 사용 후 삭제.

## 즉시 조치 완료
1. **Friends/Peer 작업 병합**: grand-dog 워크트리(base `427a31d`, +2,810줄, 미커밋) → `friends-wip.patch` 보존 후 main 기준 새 워크트리(`.paseo/worktrees/grand-dog-v2`)에 `git apply --3way` 재적용. 충돌 3파일(server.py 6블록, index.html, style.css) 해소.
2. **인증/권한/전송 테스트 추가**: `tests/test_peer_api.py` (29건) — 토큰 403/401, 소유자/친구 역할, 5종 권한 게이트, 경로 탈출 차단, sha1/크기 검증, 초대→요청→수락 핸드셰이크, 실제 uvicorn HTTP 왕복(ping/manifest/download/upload).
3. 전체 스위트 153 passed → `git merge --no-ff` (`9b96c81`). 셸 캐시 `v3→v4`, 자산 `?v=64→65`, `peer.js` 셸 캐시 등록.
4. **문서/도구 커밋 결정**: `docs/HANDOFF.md`, `docs/RECOMMEND_PAGE_PLAN.md`, `tools/server_autostart.ps1` 는 운영에 유용 → 커밋(비밀값 없음 확인). `friends-wip.patch` 는 병합 성공으로 삭제(재생성: `git diff 427a31d..9f683f8`).
5. **대시보드 큐 오표기 수정**(`eb50546`): `_running` 이 세마포어 대기까지 포함해 "동시 130/8" 로 보이던 문제. `_active`(세마포어 보유) 분리 → `scheduler.running`/`running_sources` 는 실제 실행 수, 큐는 `running|queued`, 홈 목록은 대기 행에 스피너 없이 `대기` 배지. 자산 `?v=66`, 셸 캐시 `v5`.
6. **상주 워치독**: 작업 스케줄러에 `LAFhvst Server Watchdog`(5분 간격, `tools\server_autostart.ps1`) 등록. 포트가 이미 LISTENING 이면 즉시 종료(중복 기동 없음, 실행 확인). 2026-10-19 이후 서버가 조용히 죽어 2주간 백로그가 쌓인 재발 방지.
7. `STATUS.md`(본 문서) 고정 + 7h 하트비트(`lafhvst-7h-ops`, KST 기준 `0 */7` — 21:00→00:00 간격만 3h).

## 베이스라인 (2026-11-03 20:29 기동 직후)
| 항목 | 값 |
| --- | --- |
| 서버 | pid 6640, `0.0.0.0:17363`, `/api/settings` 200, `/api/dashboard/live` 200 |
| `log/server.err` | 기동 로그만(오류 없음, 200B) |
| DB open 로그 | 5,554건 (`run` 2,651 / system 1,605 / `auth` 948 / `network` 165 / `short_rate` 24) |
| 최신 오류 | `twitter AuthRequired: authenticated cookies needed` (소스 55/65/67, 20:30) |
| 소스 상태 | 217개 중 `error` 131, `running` 8 |
| 스케줄러 | enabled, 동시 8, `_running` 130(대기 포함) — 재시작 후 밀린 due 백로그 |
| 감시자 | headless 실행 중 (twitter, pixiv) |
| 디스크 | C: 305G 여유(68%), D: 541G 여유(71%) |
| DB | 8.9MB, WAL 정상 |

판정: **코드 오류 없음.** Twitter 는 자격증명 문제(사용자 조치). 나머지 open 로그는 과거 누적분(정리 정책은 사용자 승인 필요).

## 7h 운영 런북
1. **점검(읽기 전용)**
   - `GET /api/settings`, `GET /api/dashboard/live` → 200/스케줄러·큐·미해결 수.
   - `log/server.err` 마지막 100줄, `log/gallery-dl_error.log` 마지막 50줄.
   - DB: `select category,status,count(*) from gdl_error_logs where status='open' group by 1,2` + 최근 1시간 신규.
   - 디스크 여유(C/D), `tasklist /FI "IMAGENAME eq gallery-dl.exe"` 개수 ≤ maxConcurrency.
2. **수정 기준** — 코드/설정 오류로 원인이 확정되고 재현 가능하면 직접 수정. 판단 불가/외부(사이트·계정) 문제면 격리 후 보고.
   - 금지: `data\`, `lafhvst.db` 삭제, 타 저장소 수정, 17363 비-LAFhvst 프로세스 kill, 비밀값 커밋.
3. **검증 게이트**(변경 시 필수): `.venv\Scripts\python.exe -m pytest tests -q` → `py_compile server.py main.py scheduler.py` → `node --check frontend/js/*.js` → 서버 기동 후 `/api/settings` 200.
4. **재시작 절차** — 기본은 "수집 0일 때만". 단, 새 코드 반영이 밀리면 **다음 14:00 슬롯에 통제 재시작**한다(아래 §참고 2: 스케줄러 off → active stop → gallery-dl 0 → kill/재기동 → 검증 → on).
   - `curl /api/dashboard/live | queue 길이 0` 및 `tasklist` gallery-dl 0 확인.
   - `netstat -ano | findstr :17363` 로 pid 확인(LAFhvst python 인지 확인) → `taskkill /PID <pid> /F`.
   - `tools\server_autostart.ps1` 실행(로그 회전 + 백그라운드 기동) → `GET /api/settings` 200, `netstat` LISTENING 확인.
   - 워치독이 5분 내 자동 기동하므로 수동 실행은 즉시 반영이 필요할 때만 한다(포트 선점 시 스크립트가 스스로 종료).
   - 재기동 후 `_running` 백로그가 다시 쌓이는지 확인(정상: 마지막 시도가 오래된 소스만).
5. **롤백**: 문제 커밋이면 `git revert <hash>`(또는 `git reset --hard <직전 정상>` 후 재기동). DB 스키마는 `core/database.py` `_MIGRATIONS` 가 forward-only 이므로 DB 백업(`lafhvst.db` + `-wal`) 없이 되돌리지 않는다.
6. **시간 규칙**: KST 15:00–19:00 신규 작업/장기 실행 금지, 14:30 체크포인트. 상주 서버는 계속 구동.

## 알려진 이슈 / 다음 작업
- [x] `scheduler.running` 이 대기 작업까지 포함해 130으로 표시(실제 프로세스 8) — `_active` 분리(`eb50546`). 2026-11-04 14:00 재시작으로 **17363 에 반영 완료**.
- [x] Friends/Peer 기능 프로덕션 반영 — 14:00 재시작 후 `/api/friends`·`/api/peer/config` 200, `peer.js?v=66` 확인.
- [x] Twitter 쿠키 재로그인(프로필 1) — 2026-11-06 16:48 갱신, `cookies.txt` 2,668B, 프로필 `정상`, `gallery-dl --simulate` exit 0. 다음 실제 수집에서 최종 확인.
- [ ] `gallery-dl_error.log` 537KB / open 로그 12,734건 정리 정책 결정(자동 resolve 금지, 수동 승인). `#` 오탐·재시도 WARN 포함.
- [x] 2026-11-06 23:56 **Friend/Peer 원격 guard 수정** — `/api/peer/ping|sources|manifest|file`·`/api/friend/*`는 자체 토큰으로 통과, `/api/peer/config|sync|test|status`·`/api/friends/*`는 loopback 유지. `pytest` 170 passed. LAN에서 peer ping 200/config 401 확인. 17363 pid 25400.
- [x] 2026-11-06 22:20 **추천 페이지 피드백 배포** — 다중 히어로(개수 조절), 종합 랭킹(반응/상승/소스/희소/복귀), 희소 업로더 표기, 스크롤 스파이, 테마·폴더 묶음. `pytest` 169 passed, 라이브 UI 스모크 오류 0. 17363 재시작(pid 11872).
- [x] 2026-11-06 17:05 **휴지통(삭제 백업)** — 소스/폴더/프로파일/로그 삭제 전 `data/trash` JSON 백업 + 설정 UI 복원/영구삭제. `pytest tests` 168 passed, 임시 서버 UI 스모크 통과, 17363 재시작·`/api/trash` 200.
- [x] 2026-11-06 외부 17363 접속 불가 — Windows Firewall의 `python.exe` **Block(Private)** 2건이 포트 Allow보다 우선했다. Block 해제 + `LAFhvst 17363 (TCP)` Allow(Private) 추가. 외부 check-host `200`. `remoteAllowDestructive=true` **유지(2026-11-06 사용자 결정)**. 원격 삭제는 휴지통 백업과 함께 동작.
- [x] 2026-11-30 08:30 **peer/친구 동기화 완성도 4건** (담당: peer 에이전트, 브랜치 `build-hvst-peer-metadata-gap-filler`, main 병합 `ff50243` 후 진행).
  - **① 큰 파일 이어받기(Range)**: `/api/peer/file` 이 구간 요청을 그대로 처리(Starlette FileResponse 206, `X-LAF-Sha1`·`X-LAF-Size` 유지). 클라이언트는 `.part` 잔여물이 있으면 `Range: bytes=N-` 으로 이어받고 전체 크기·sha1(헤더 + 매니페스트)로 검증 후 원자적 교체. 일시 오류는 `.part` 를 남겨 재시도에서 재개하고, 무결성 실패는 잔여물을 버리고 처음부터 1회 재시도. 상대가 Range 를 무시해 200 으로 전체를 보내도 자동으로 처음부터 덮어쓴다.
  - **② 전송 해시 캐시**: `/api/peer/file` 이 요청마다 전체 파일 sha1 을 다시 계산하던 비용 제거 — `(실경로, 크기, 수정시각)` 키의 캐시(최대 2,048개)를 매니페스트 메타 해시와 공유. 파일이 바뀌면 자동 무효화.
  - **③ 자동 동기화에서 소스 편입 차단**: 주기(자동) 동기화는 상대에게만 있는 소스를 만들지 않는다(수동 실행 전용). 보고서에 `adopt_disabled` 사유 문구와 `auto` 플래그를 남기고 UI 에 함께 표시 — 남의 아카이브가 내 소스 목록에 조용히 늘어나지 않는다.
  - **④ `.part` 잔여물 정리**: 7일 이상 손대지 않은 `*.part*` 를 소스 동기화 때 정리하고 건수를 보고서(`잔여물 정리`)에 표시. 전송 중 파일은 수정 시각이 방금이라 대상이 아니다.
  - **⑤ 친구 카드에 최근 동기화 결과**: 친구 동기화가 끝나면 당김/밀어줌/충돌/이어받기/오류/용량과 첫 오류 문구를 요약해 `friendReport:<id>` 로 저장(설정 테이블, 재기동 후에도 유지). `/api/friends` 의 각 친구에 `last_report` 로 실려 카드 메타 줄에 "최근 동기화 당김 3 · 밀어줌 1" 처럼 표시 — 이전에는 시각만 보였다.
  - 검증: `pytest tests` **278 passed**(main 218 + peer 신규 60), `py_compile`·`node --check frontend/js/*.js`·`node --check frontend/sw.js` 통과. 자산 `peer.js?v=70`, 셸 캐시 `lafhvst-shell-v7`. **17363 반영은 다음 통제 재시작 시**(현재 워킹트리는 별도 브랜치라 배포와 분리).
  - 다음 후보: 업로드(밀어주기) 방향 이어받기, `/gaps` 소스 필터 UI 노출, 친구 자동 동기화 주기 알림.
- [x] 2026-11-30 12:10 **peer/친구 동기화 완성도 4건(2차)** (담당: peer 에이전트, 브랜치 `build-hvst-peer-metadata-gap-filler`). 위 "다음 후보" 3건 + 소스 필터 UI 를 처리.
  - **① 밀어주기(업로드) 방향 이어 올리기**: `/api/peer/file` POST 가 `offset` 을 받아 `.part.<sha1 앞 12자>` 에 이어 쓰고, 마지막에 전체 크기·sha1 을 검증한 뒤 원자적으로 교체한다. 새 `GET /api/peer/resume` 이 상대가 이미 받아 둔 바이트 수(완료 시 `done`)를 알려주며 `allow_upload` 권한을 요구한다. 클라이언트는 전송이 실패하면 남은 바이트만 다시 보내고(`resumed` 로 보고), 위치가 어긋나면(409/400) 처음부터 한 번만 재시도한다. 이어 올리기를 모르는 예전 피어에서도 같은 경로로 자동 복구된다. 수신 실패로 남은 조각은 지우지 않고 보존하며(7일 후 자동 정리), 무결성·크기 실패만 폐기한다.
  - **② 끊김 재시도의 전송 위치 보존**: `PeerClient._request` 가 스트림 본문을 재시도할 때 늘 맨 앞(0)으로 되돌리던 것을 첫 전송 위치로 되돌리도록 수정 — 이어 올리기 요청이 앞에서부터 다시 전송되어 내용이 어긋나던 결함.
  - **③ 자동 동기화 예정 시각 안내**: `/api/friends` 응답에 `next_auto_sync` 추가(전역 `friendAutoSync` + 친구 `auto_sync`/`auto_hours`/`last_sync_at` 로 계산). 친구 카드 메타 줄에 "다음 자동 동기화 …" 로 표시하고, 자동 동기화가 꺼져 있으면 표시하지 않는다.
  - **④ `/gaps` 소스 필터 UI**(후보 2번): 공백 미리보기 패널에 소스 칩(비교 대상이 2곳 이상일 때)을 두고 고른 소스만 비교하도록 `sites` 필터를 호출한다(`API.friendGaps(id, sites)`). 선택 상태는 패널 상태에 남아 다시 그려도 유지되고, "전체 소스" 로 초기화한다.
  - 검증: `pytest tests` **284 passed**(신규 6건: 오프셋 이어 쓰기·409 위치 불일치·`/api/peer/resume` 상태·권한·클라이언트 재개·`next_auto_sync`), `py_compile`(server/main/scheduler/core.peer_sync/테스트), `node --check frontend/js/peer.js`·`api.js`·`sw.js` 통과. 자산 `api.js?v=68`·`peer.js?v=71`, 셸 캐시 `lafhvst-shell-v8`. **17363 반영은 다음 통제 재시작 시**(현재 워킹트리는 배포 코드와 분리, 운영 서버와 data 폴더 미접촉).
  - 다음 후보: 이어 올리기 사전 프로브(재기동 뒤 남은 조각 즉시 재개), `/gaps` 필터 선택 요약 문구, 친구 동기화 실패 토스트/배지, 업로드 이어 올리기 진행률 표시.
- [x] 2026-11-30 14:40 **peer/친구 동기화 완성도 3건(3차)** (담당: peer 에이전트, 브랜치 `build-hvst-peer-metadata-gap-filler`). 위 "다음 후보" 중 3건 처리.
  - **① 이어 올리기 사전 프로브**: `PeerClient.upload` 가 보내기 전에 상대의 잔여 조각을 먼저 물어본다(`GET /api/peer/resume`). 재기동·중단 뒤에도 첫 시도부터 남은 바이트만 보내므로 실패를 한 번 겪지 않고, 상대가 이미 같은 파일을 온전히 갖고 있으면(매니페스트만 낡은 경우) 본문을 보내지 않고 건너뛴다(보고서 `건너뜀`). 왕복 비용 때문에 `RESUME_PROBE_MIN`(1 MiB) 이상만 프로브하고, `/api/peer/resume` 을 모르는 예전 피어(400/404/405/501)는 `_resume_api=False` 로 기억해 다시 묻지 않는다. `resume_offset` 은 `resume_state` 위임으로 바뀌어 재시도 경로도 동일한 상태를 공유한다.
  - **② 친구 동기화 실패 알림(토스트 + 카드 배지)**: 동기화가 실행 중 → 종료로 바뀌는 순간(같은 보고서는 한 번만) 실패·오류가 있으면 `동기화 실패 N곳 · 오류 M건 — 첫 오류` 토스트를 띄운다. 성공은 알리지 않는다(카드·보고서로 충분). 친구 카드 머리에는 최근 결과가 실패면 "동기화 실패", 오류만 있으면 "오류 N" 배지가 붙고 `title` 에 첫 오류 문구가 실린다.
  - **③ `/gaps` 필터 선택 요약 문구**: 소스 칩 옆에 "N / M 소스만 비교 중"(선택 없으면 "모든 소스 비교")을 표시해 지금 어떤 범위를 비교 중인지 보이게 했다.
  - 검증(1회 묶음): `pytest tests` **288 passed**(신규 4건: 큰 파일 사전 프로브 재개, 이미 온전한 파일 건너뛰기, 작은 파일 프로브 생략, 미지원 피어 1회만 프로브), `py_compile`(server/main/scheduler/core.peer_sync), `node --check frontend/js/peer.js`·`sw.js` 통과. 자산 `peer.js?v=72`, 셸 캐시 `lafhvst-shell-v9`. **17363 반영은 다음 통제 재시작 시**, 운영 서버와 `data\` 미접촉.
  - 작업 중 실수 기록: `Set-Content -NoNewline` 로 `frontend/index.html`·`sw.js` 줄바꿈이 뭉개져 HEAD 판본으로 되돌린 뒤 해당 2건만 `edit` 로 다시 적용했다(잃은 작업 없음).
  - 다음 후보: 업로드 이어 올리기 진행률/속도 표시, 건너뛴 파일 목록을 보고서 카드에 접어서 보여주기, `/gaps` 필터를 서버에 저장(친구별 기억), 동기화 중 취소 버튼.
- [x] 2026-11-30 16:20 **peer/친구 동기화 완성도 3건(4차)** (담당: peer 에이전트, 브랜치 `build-hvst-peer-metadata-gap-filler`). 위 "다음 후보" 중 3건 처리.
  - **① 동기화 중지(취소)**: `sync_peer(..., should_stop=)` 가 소스·파일 경계에서 멈춘다 — 진행 중인 파일 전송은 끝까지 보내고 다음 경계에서 중단하므로 반쪽 파일을 남기지 않는다. `POST /api/friends/sync/stop` 이 실행 중일 때만 `stop_requested` 를 세우고(`/api/friends/status` 의 `sync.stopping` 으로 노출), `_peer_start_sync` 가 시작·종료 시 플래그를 초기화한다. 보고서에는 `cancelled`/`cancel_note` 가 실리고 진행 박스에는 "중지 중…" 으로 비활성화되는 `동기화 중지` 버튼이 새로 붙는다. 여러 피어를 순차 처리할 때는 노드 사이에서도 멈춘다.
  - **② 건너뛴 파일 목록**: 사전 프로브로 "이미 상대에 있음" 판정된 파일을 소스별 `skipped_samples`(최대 20)로 남기고, 보고서 카드에 "건너뛴 파일 N" 접이식 목록(소스:키 / 경로 · 용량)으로 표시한다. 친구 카드 요약에도 `건너뜀 N` 이 들어간다.
  - **③ `/gaps` 필터 기억**: 미리보기에서 고른 소스 필터를 `friendGaps:<id>` 로 저장(설정 테이블, 재기동 후 유지)하고 `/api/friends` 의 각 친구에 `gaps_sites` 로 실어, 패널을 다시 열면 마지막 선택 그대로 비교한다.
  - 검증(1회 묶음): `pytest tests` **293 passed**(신규 5건: 중지 요청 시 경계 정지·정상 진행, stop 엔드포인트 플래그/상태 노출, 피어 사이 중지, `gaps_sites` 기억), `py_compile`, `node --check frontend/js/peer.js`·`api.js`·`sw.js` 통과. 자산 `api.js?v=69`·`peer.js?v=73`, 셸 캐시 `lafhvst-shell-v10`.
  - 기존 테스트의 `fake_sync` 스텁이 새 `should_stop` 인자를 받도록 시그니처를 맞췄다(테스트 코드만 수정, 동작 변화 없음).
  - 다음 후보: 업로드 방향 진행률(전송 바이트 기준) 표시, 중지 후 재개 지점 안내 문구, `/api/peer/sync` 수동 모드에도 중지 버튼 연결, 소스별 마지막 성공 시각 기록.
- [x] 2026-11-30 18:00 **peer/친구 동기화 완성도 3건(5차)** (담당: peer 에이전트, 브랜치 `build-hvst-peer-metadata-gap-filler`). 위 "다음 후보" 중 3건 처리.
  - **① 전송 진행률(바이트 기준)**: `PeerClient.download`/`upload` 가 `on_bytes(done, total)` 콜백을 받아 옮기는 동안 진행 바이트를 알린다(다운로드는 읽기 루프에서, 업로드는 `_ProgressReader` 로 감싸 `read` 시점에 계산 — `tell`/`seek` 을 그대로 넘겨 재시도 위치 보존이 계속 동작한다). `sync_peer` 는 이를 `phase=pull|push` 이벤트의 `bytes_done`/`bytes_total` 로 실어 보내고, 콜백은 `BYTES_EMIT_SECONDS`(0.5s)로 제한한다. UI 진행 박스는 파일 개수 대신 **끝난 파일 + 현재 파일 전송 비율**로 막대를 채우고 "3.2 MB / 12 MB (27%)" 를 함께 보여준다. 이어 올리기(offset)에서도 진행률은 전체 파일 크기 기준이다.
  - **② 중지 후 남은 작업·재개 안내**: 중지 시 `pending_files`/`pending_sources` 를 세어 `cancel_note` 를 "남은 소스 N개, 남은 파일 M개는 건너뜀" 으로 구체화하고, `resume_hint`("다시 동기화하면 남은 N개 파일부터 이어서 진행합니다(부분 전송은 보존)")를 보고서 카드에 함께 표시한다. 남은 작업이 없으면 안내를 넣지 않는다.
  - **③ 수동(피어 목록) 동기화 중지 버튼**: `POST /api/peer/sync/stop` 을 추가(친구 탭과 같은 `_PEER_STATE` 플래그). 피어 목록 툴바에 실행 중에만 나타나는 `동기화 중지` 버튼과 진행 문구 줄을 붙였고, 버튼은 누르면 "중지 중…" 으로 비활성화된다. 진행 상태는 친구 탭과 같은 상태를 쓰므로 두 탭 어디서든 같은 동기화를 멈출 수 있다.
  - 검증(1회 묶음): `pytest tests` **300 passed**(신규 7건: 업로드 진행률·이어 올리기 진행률 기준·다운로드 진행률·동기화 이벤트의 바이트 진행률·중지 문구/재개 안내·중지 시 남은 소스 집계·수동 중지 엔드포인트), `py_compile`, `node --check frontend/js/peer.js`·`api.js`·`app.js`·`sw.js` 통과. 자산 `api.js?v=70`·`peer.js?v=74`, 셸 캐시 `lafhvst-shell-v11`. **17363 반영은 다음 통제 재시작 시**, 운영 서버와 `data\` 미접촉.
  - 다음 후보: 소스별 마지막 성공 시각 기록(카드·보고서), 중지 후 남은 작업만 재실행하는 "이어서 동기화" 버튼, 진행률 추세(속도 MB/s·남은 시간) 표시, 친구 자동 동기화 실패 시 재시도 간격 조정.

## 점검이력 (7h)
- 2026-11-30 08:25 — **오류 로그 카테고리 분류 보강 + 레거시 백필** (사용자 지시: 완성도 향상, 2~3건). 진단: open 로그 9,055건이 category='' 로 기록됨 — `models.mark_source_failure` 가 원시 행을 category/scope/fingerprint 없이 insert하는 것이 원인. 조치: ① `mark_source_failure` 가 level/scope('source')/category/fingerprint/last_at 을 채우도록 수정(server `_db_mark_failure` 가 `classify_category` 결과 전달), ② `classify_category` 에 실측 미분류 패턴 반영(403 Forbidden→auth, age-restricted→auth, Cloudflare challenge·451→network, 'could not be found'→not_found, 파일명 내 큰 숫자의 상태코드 오판 방지), ③ `tools/backfill_log_categories.py`(멱등) 실행으로 레거시 12,436행 일괄 재분류 — 빈 카테고리 0건, open 분포 run 14,149/network 5,566/auth 2,947/short_rate 404/not_found 276. 신규 `tests/test_error_logger.py` 26건 추가 → `pytest` **218 passed**. 서버 무중단(settings/live 200). 코드 반영은 다음 14:00 통제 재시작 시(그 전 새 실패 행은 백필 스크립트 재실행으로 커버, 멱등).
- 2026-11-30 00:55 — **미커밋 36건 커밋 정리 완료** (사용자 지시: 완성도 향상). `pytest` 192 passed·`py_compile`·`node --check` 게이트 통과 후 `tools/_commit_split.py`(기존 분할 계획) 실행: `308d122` twitter handle(id)/directory_key/링크 갱신, `9c95d7c` NullPool+세션 밖 I/O+`/api/diagnostics/db`, `42671d3` 휴지통 백업/복원, `a2776a4` 추천 종합 랭킹/컬렉션, `934869e` peer guard 통과, `4d8d5dc` 로그 상세/설정 TOC UI, `20e4802` twitter 숫자 author 게시물 URL, `21d66b4` docs·.gitignore(`lafhvst.db.before-*`·`o.json` 무시). 워킹트리 클린 = 배포 코드와 HEAD 일치. 서버 무중단(파일 미수정, 인덱스만), settings/diag 200(pid 24500, pool `checkout==checkin 113,909`, `slow 0`) 확인. 3주간 이어진 "커밋 전 체크아웃/리셋 금지" 주의 해제.
- 2026-11-28 14:30 — settings/live/diag 200, pid 18996. 스케줄러 1/8·큐 1, pool `checkout 38,960,794`/`checkin 38,960,793`·`in_use 1`·`slow 0`(max 9), unresolved 21,108. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close. 조치 없음.
- 2026-11-28 07:30 — settings/live/diag 200, pid 18996. 스케줄러 1/8·큐 1, watcher running(events 2·downloads 0), pool `checkout=checkin 33,051,455`·`in_use 0`·`slow 0`(max 9), unresolved 20,807. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-28 00:30 — settings/live/diag 200, pid 18996. 스케줄러 1/8·큐 1, watcher running(events 2·downloads 0), pool `checkout=checkin 27,140,060`·`in_use 0`·`slow 0`(max 9), unresolved 20,514. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-27 21:30 — settings/live/diag 200, pid 18996. 스케줄러 5/8·큐 5, watcher running(events 2·downloads 0), pool `checkout 24,602,611`/`checkin 24,602,610`·`in_use 1`·`slow 0`(max 9), unresolved 20,307. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-27 14:30 — settings/live/diag 200, pid 18996. 스케줄러 2/8·큐 2, pool `checkout=checkin 18,686,654`·`in_use 0`·`slow 0`(max 7), unresolved 19,889. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close. 조치 없음.
- 2026-11-27 07:30 — settings/live/diag 200, pid 18996. 스케줄러 1/8·큐 1, watcher running(events 2·downloads 0), pool `checkout=checkin 12,755,666`·`in_use 0`·`slow 0`(max 7), unresolved 19,660. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-27 00:30 — settings/live/diag 200, pid 18996. 스케줄러 2/8·큐 2, watcher running(events 2·downloads 0), pool `checkout=checkin 6,819,497`·`in_use 0`·`slow 0`(max 7), unresolved 19,440. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-26 21:30 — settings/live/diag 200, pid 18996. 스케줄러 5/8·큐 5, watcher running(events 2·downloads 0), pool `checkout=checkin 4,273,587`·`in_use 0`·`slow 0`(max 7), unresolved 19,244. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-26 07:30 — settings/live/diag 200, pid 13012. 스케줄러 0/8·큐 0, watcher running(events 2·downloads 0), pool `checkout=checkin 9,595,564`·`in_use 0`·`slow 0`(max 14), unresolved 18,536. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-26 00:30 — settings/live/diag 200, pid 13012. 스케줄러 1/8·큐 1, watcher running(events 2·downloads 0), pool `checkout=checkin 3,687,743`·`in_use 0`·`slow 0`(max 14), unresolved 18,261. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-25 21:30 — settings/live/diag 200, pid 13012(08:08 기동). 스케줄러 2/8·큐 2, watcher running(events 2·downloads 0), pool `checkout 1,152,783`/`checkin 1,152,782`·`in_use 1`·`slow 0`(max 14), unresolved 18,060. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-25 07:30 — settings/live/diag 200, pid 23808(06:23 재기동). 스케줄러 0/8·큐 0, pool `checkout=checkin 3,732,845`·`in_use 0`·`slow 0`(max 13), unresolved 16,579. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-25 00:30 — settings/live/diag 200, pid 14572. 스케줄러 2/8·큐 2, pool `checkout=checkin 3,021,100`·`in_use 0`·`slow 0`(max 13), unresolved 16,302. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-24 21:30 — settings/live/diag 200, pid 14572. 스케줄러 7/8·큐 7, pool `checkout=checkin 2,717,342`·`in_use 0`·`slow 0`(max 13), unresolved 16,124. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-24 14:30 — settings/live/diag 200, pid 14572. 스케줄러 2/8·큐 2, pool `checkout=checkin 1,992,987`·`in_use 0`·`slow 0`(max 13), unresolved 15,922. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close. 조치 없음.
- 2026-11-24 07:30 — settings/live/diag 200, pid 14572. 스케줄러 0/8·큐 0, pool `checkout=checkin 1,214,542`·`in_use 0`·`slow 0`(max 13), unresolved 15,709. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-24 00:30 — settings/live/diag 200, pid 14572. 스케줄러 2/8·큐 2, pool `checkout=checkin 502,025`·`in_use 0`·`slow 0`(max 13), unresolved 15,488. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-23 21:30 — settings/live/diag 200, pid 14572(재기동). 스케줄러 6/8·큐 6, pool `checkout=checkin 193,050`·`in_use 0`·`slow 0`(max 13), unresolved 15,384. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-23 14:30 — settings/live/diag 200, pid 7260. 스케줄러 2/8·큐 2, pool `checkout=checkin 6,955,280`·`in_use 0`·`slow 0`(max 8), unresolved 14,463. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-23 07:30 — settings/live/diag 200, pid 7260. 스케줄러 0/8·큐 0, pool `checkout=checkin 6,258,147`·`in_use 0`·`slow 0`(max 8), unresolved 14,242. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-23 00:30 — settings/live/diag 200, pid 7260. 스케줄러 2/8·큐 2, pool `checkout=checkin 5,561,031`·`in_use 0`·`slow 0`(max 8), unresolved 14,045. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-22 21:30 — settings/live/diag 200, pid 7260. 스케줄러 7/8·큐 7, pool `checkout=checkin 5,259,652`·`in_use 0`·`slow 0`(max 7), unresolved 13,925. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-22 14:30 — settings/live/diag 200, pid 7260. 스케줄러 3/8·큐 3, pool `checkout=checkin 4,555,752`·`in_use 0`·`slow 0`(max 7), unresolved 13,714. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-22 07:30 — settings/live/diag 200, pid 7260. 스케줄러 3/8·큐 3, pool `checkout=checkin 3,856,263`·`in_use 0`·`slow 0`(max 7), unresolved 13,501. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-22 00:30 — settings/live/diag 200, pid 7260. 스케줄러 2/8·큐 2, pool `checkout=checkin 3,158,134`·`in_use 0`·`slow 0`(max 7), unresolved 13,279. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-21 21:30 — settings/live/diag 200, pid 7260. 스케줄러 8/8·큐 9, pool `checkout=checkin 2,856,121`·`in_use 0`·`slow 0`(max 7), unresolved 13,175. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-20 14:30 — settings/live/diag 200, pid 11564. 스케줄러 0/8·큐 0, pool `checkout=checkin 27,369,225`·`in_use 0`·`slow 0`, unresolved 12,266. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-20 07:30 — settings/live/diag 200, pid 11564. 스케줄러 1/8·큐 1, pool `checkout=checkin 26,670,591`·`in_use 0`·`slow 0`, unresolved 12,041. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-20 00:30 — settings/live/diag 200, pid 11564. 스케줄러 2/8·큐 2, pool `checkout=checkin 25,972,157`·`in_use 0`·`slow 0`, unresolved 11,861. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-19 21:30 — settings/live/diag 200, pid 11564. 스케줄러 8/8·큐 9 running/queued, pool `checkout=checkin 25,671,219`·`in_use 0`·`slow 0`, unresolved 11,764. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-19 14:30 — settings/live/diag 200, pid 11564. 스케줄러 1/8·큐 1, pool `checkout 24,964,967 / checkin 24,964,966`(diff 1, in_use 1, slow 0), unresolved 11,607. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-19 07:30 — settings/live/diag 200, pid 11564. 스케줄러 1/8·큐 1, pool `checkout=checkin 24,263,833`·`in_use 0`·`slow 0`, unresolved 11,453. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-19 00:30 — settings/live/diag 200, pid 11564. 스케줄러 3/8·큐 3, pool `checkout=checkin 23,564,946`·`in_use 0`·`slow 0`, unresolved 11,305. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-18 21:30 — settings/live/diag 200, pid 11564. 스케줄러 8/8·큐 8 running + 1 queued → 21:35 **7 running/0 queued**로 감소, pool `checkout=checkin 23,259,943`·`in_use 0`·`slow 0`, unresolved 11,238. `server.err` 4줄(기동만), 500 0. `gallery-dl_error.log` 21:34–21:35 갱신 → 작업 진행 중, 정체 아님. 조치 없음.
- 2026-11-18 14:30 — settings/live/diag 200, pid 11564. 스케줄러 0/8·큐 0, pool `checkout=checkin 22,555,552`·`in_use 0`·`slow 0`, unresolved 11,083. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-18 07:30 — settings/live/diag 200, pid 11564. 스케줄러 0/8·큐 0, pool `checkout=checkin 21,854,008`·`in_use 0`·`slow 0`, unresolved 10,933. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-18 00:30 — settings/live/diag 200, pid 11564. 스케줄러 4/8·큐 4, pool `checkout=checkin 21,157,484`·`in_use 0`·`slow 0`, unresolved 10,783. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-17 21:30 — settings/live/diag 200, pid 11564. 스케줄러 6/8·큐 6, pool `checkout=checkin 20,854,085`·`in_use 0`·`slow 0`, unresolved 10,685. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-17 14:30 — settings/live/diag 200, pid 11564. 스케줄러 1/8·큐 1, pool `checkout 20,151,649 / checkin 20,151,647`(diff 2, in_use 2, slow 0), unresolved 10,509. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-17 07:30 — settings/live/diag 200, pid 11564. 스케줄러 2/8·큐 2, pool `checkout=checkin 19,454,611`·`in_use 0`·`slow 0`, unresolved 10,359. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-17 00:30 — settings/live/diag 200, pid 11564. 스케줄러 2/8·큐 2, pool `checkout=checkin 18,755,744`·`in_use 0`·`slow 0`, unresolved 10,203. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-16 21:30 — settings/live/diag 200, pid 11564. 스케줄러 7/8·큐 7, pool `checkout=checkin 18,454,894`·`in_use 0`·`slow 0`, unresolved 10,147. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-16 14:30 — settings/live/diag 200, pid 11564. 스케줄러 2/8·큐 2, pool `checkout=checkin 17,745,047`·`in_use 0`·`slow 0`, unresolved 9,990. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-16 07:30 — settings/live/diag 200, pid 11564. 스케줄러 0/8·큐 0, pool `checkout=checkin 17,044,991`·`in_use 0`·`slow 0`, unresolved 9,840. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-16 00:30 — settings/live/diag 200, pid 11564. 스케줄러 2/8·큐 2, pool `checkout=checkin 16,345,278`·`in_use 0`·`slow 0`, unresolved 9,699. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-15 21:30 — settings/live/diag 200, pid 11564. 스케줄러 4/8·큐 4, pool `checkout=checkin 16,042,332`·`in_use 0`·`slow 0`, unresolved 9,592. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-15 14:30 — settings/live/diag 200, pid 11564. 스케줄러 2/8·큐 2, pool `checkout 11,901,254 / checkin 11,901,253`(diff 1, in_use 1, slow 0), unresolved 9,425. `server.err` 4줄(기동만), `server.out` 500 0. MuMu main close, VM off·adb 기기 없음. 조치 없음.
- 2026-11-15 07:30 — settings/live/diag 200, pid 11564. 스케줄러 1/8·큐 1, pool `checkout 6,779,745 / checkin 6,779,744`(diff 1, in_use 1, slow 0), unresolved 9,284. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-15 00:30 — settings/live/diag 200, pid 11564(22:13 재기동). 스케줄러 2/8·큐 2, pool `checkout 1,651,297 / checkin 1,651,296`(diff 1, in_use 1, slow 0), unresolved 9,116. `server.err` 4줄(기동만), `server.out` 500 0. 조치 없음.
- 2026-11-14 21:30 — settings/live/diag 200, pid 4520. 스케줄러 5/8·큐 5, pool `checkout=checkin 18,125,276`·`in_use 0`·`slow 2`, unresolved 9,086. `server.err` 6줄: 기동 4 + DB 커넥션 39.8s/39.6s 보유 경고 2. `server.out` 500 0, QueuePool/크래시 0. 조치 없음(장기 점유 경고 관찰).
- 2026-11-14 14:30 — settings/live/diag 200, pid 4520. pool `checkout 13,137,334 / checkin 13,137,333`(diff 1, in_use 1, slow 0). 스케줄러 0/8, 큐 0, 감시자 running(downloads 0). `server.err` 4줄(기동만, 500/QueuePool 0). unresolved 14,408(누적 백로그). `gallery-dl_error.log` 1.54MB, 최근 항목 info. 디스크 C 250.9G/D 537.5G. 14:30 MuMu main close, VM off. 코드 변경 없음.
- 2026-11-13 07:30 재확인 — settings/diag 200, pid 29828. pool 3회 샘플 `in_use 1→2→3→2→2`, 세션 나이 ≤3.2s, `slow 0` → 장기 점유/누수 없음. 원인은 UI 폴링(`/api/settings`·`/api/watcher/status`·`/api/watcher/events?since=2`)이 `server.out`에 연속 기록됨. 스케줄러 0/8, 큐 0, gallery-dl 0. `server.err` 4줄 유지. 조치 없음.
- 2026-11-13 07:00 #39 — settings/diag 200. **pool**: `checkout 13,289,035 == checkin 13,289,035`, `in_use 0`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 4줄(기동만, reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.45MB. 디스크 C 679G·D 538G. 코드 변경 없음.
  - open 12,762→13,035(최근 7h: run 211 / system 87 / network 18 / short_rate 3). `auth` 신규 0건, 신규 `#` 0건. 소스 done 153 / error 63 / running 1.
- 2026-11-13 00:30 재확인 — settings/diag 200, pid 29828 유지. pool `checkout 5,969,838 / checkin 5,969,837`(차이 1 = 진행 수집), `in_use 1`(0.8s), `slow 0`, `max_in_use 11`. 스케줄러 1/8, 큐 1, gallery-dl 1. `server.err` 4줄 유지(신규 500/QueuePool/크래시 0). 최근 1h run 28 / system 9 / network 1. 조치 없음.
- 2026-11-13 00:01 #38 — settings/diag 200. **pool**: 첫 샘플 `in_use 1`(0.0s) → 5초 후 `checkout 5,368,483 == checkin 5,368,483`, `in_use 0`, `slow 0`, `open_connections []` → 누수 아님. 스케줄러 1/8, 큐 1, gallery-dl 1. `server.err` 4줄(기동만, reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.43MB. 디스크 C 677G·D 538G. 코드 변경 없음.
  - open 12,596→12,734(최근 3h: run 127 / system 46 / network 10 / short_rate 2 / auth 1). auth 1 = `[twitter] AuthorizationError: bokchoe's Tweets are protected`(source 236, 보호 계정 — 외부 조건). 신규 `#` 0건. 소스 done 147 / error 64 / idle 5 / running 1.
- 2026-11-12 21:00 #37 — **19:37 재기동 확인**(pid 29828). settings/diag 200. **pool**: `checkout 1,751,166 / checkin 1,751,165`(차이 1 = 진행 요청), `in_use 1`, `slow 0`, `NullPool`. 스케줄러 7/8, 큐 7(대기 0), gallery-dl 7. `server.err` 4줄(기동만, reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.42MB. 디스크 C 677G·D 538G. 코드 변경 없음.
  - open 12,283→12,596(최근 7h: run 252 / system 95 / network 21 / short_rate 2). `auth` 0건, 신규 `#` 0건. 소스 done 141 / error 64 / idle 5 / running 7. 미커밋 36건(타 에이전트 WIP) — 미개입.
- 2026-11-12 14:00 #36 — settings/diag 200. **pool**: 첫 샘플 `in_use 2`(진행 요청 2~3초) → 8초 후 `checkout 3,059,615 == checkin 3,059,615`, `in_use 0`, `slow 0`, `open_connections []` → 누수 아님. `max_in_use 17`. 스케줄러 0/8, 큐 0, gallery-dl 0. `server.err` 4줄(기동만, 신규 reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.40MB. 디스크 C 677G·D 538G. 코드 변경 없음.
  - open 11,979→12,283(최근 7h: run 188 / system 109 / network 20 / short_rate 3 / remote 1). `remote` 1건 = INFO "원격 기기를 등록했습니다". `auth` 0건, 신규 `#` 0건. 소스 done 149 / error 64.
- 2026-11-12 07:00 #35 — **05:18 재기동 확인**(pid 18752, 자동 기동). settings/diag 200. **pool**: `checkout 170,630 == checkin 170,630`, `in_use 0`, `slow 0`, `open_connections []`(카운터 리셋). 스케줄러 1/8, 큐 1, gallery-dl 1. `server.err` 4줄(기동만, proactor reset 0, 앱 오류 0), `server.out` 500 0. `gallery-dl_error.log` 1.37MB. 디스크 C 677G·D 538G. 코드 변경 없음.
  - open 11,676→11,979(최근 7h: run 165 / system 125 / network 17 / short_rate 3). `auth` 0건, 신규 `#` 0건. 소스 done 148 / error 64 / idle 4 / running 1.
- 2026-11-12 00:00 #34 — settings/diag 200. **pool**: `checkout 24,322,669 == checkin 24,322,669`, `in_use 0`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 3/8, 큐 3(대기 0), gallery-dl 2. `server.err` 28줄 그대로(신규 reset 0, 앱 500/QueuePool/크래시 0), `server.out` 500 0. `gallery-dl_error.log` 1.36MB. 디스크 C 678G/253G(73%) — 3h 증가 1G. 코드 변경 없음.
  - open 11,520→11,676(최근 3h: run 139 / system 54 / network 11 / short_rate 2). `auth` 0건, 신규 `#` 0건. 소스 done 151 / error 64 / running 2.
- 2026-11-11 21:00 #33 — settings/diag 200. **pool**: `checkout 24,020,339 == checkin 24,020,339`, `in_use 0`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 8/8 + 대기 2(`queued` 정상), gallery-dl 8. `server.err` 28줄 그대로(신규 reset 0, 앱 500/QueuePool/크래시 0), `server.out` 500 0. `gallery-dl_error.log` 1.34MB. 디스크 C 677G/254G(73%) — 증가폭 3G로 안정. 코드 변경 없음.
  - open 11,212→11,520(최근 7h: run 215 / system 88 / network 20 / short_rate 3 / title 1). `auth` 0건, 신규 `#` 0건. 소스 done 146 / error 63 / running 8.
- 2026-11-11 14:01 #32 — settings/diag 200. **pool**: `checkout 23,324,565 == checkin 23,324,565`, `in_use 0`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 1/8, 큐 1, gallery-dl 1. `server.err` 28줄 그대로(신규 reset 0, 앱 500/QueuePool/크래시 0), `server.out` 500 0. `gallery-dl_error.log` 1.32MB. 코드 변경 없음.
  - open 10,924→11,212(최근 7h: run 206 / system 73 / network 20 / short_rate 2). `auth` 0건, 신규 `#` 0건. 소스 done 152 / error 64 / running 1.
  - **디스크 경고**: C: 680G 사용/251G 여유(74%), 7h 전 616G/315G 대비 64G 증가. LAF 저장소 1.5G·Temp 2.4G·다운로드 루트 `D:/LAF`(불변) → LAF 외부 요인. 데이터 손상/오류 징후 없음.
- 2026-11-11 07:00 #31 — settings/diag 200. **pool**: `checkout 22,627,607 == checkin 22,627,607`, `in_use 0`, `max_in_use 14`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 1/8, 큐 1(대기 0), gallery-dl 1. `server.err` 28줄 그대로(신규 reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.30MB. 디스크 C 315G·D 538G. 코드 변경 없음.
  - open 10,640→10,924(최근 7h: run 179 / system 89 / network 19 / short_rate 3). `auth` 0건, 신규 `#` 0건. 소스 done 152 / error 64 / running 1.
- 2026-11-11 00:01 #30 — settings/diag 200. **pool**: `checkout 21,931,418 == checkin 21,931,418`, `in_use 0`, `max_in_use 14`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 28줄 그대로(신규 reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.28MB. 디스크 C 315G·D 538G. 코드 변경 없음.
  - open 10,455→10,640(최근 3h: run 145 / system 63 / network 11 / short_rate 1 / title 1). `auth` 0건, 신규 `#` 0건. 소스 done 151 / error 64 / running 2.
- 2026-11-10 21:00 #29 — settings/diag 200. **pool**: `checkout 21,626,653 == checkin 21,626,653`, `in_use 0`, `max_in_use 14`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 8/8 + 대기 4(`queued` 상태 정상 노출), gallery-dl 7. `server.err` 28줄 그대로(신규 reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.26MB. 디스크 C 315G·D 538G. 코드 변경 없음.
  - open 10,112→10,455(최근 7h: run 214 / system 134 / network 16 / short_rate 3). `auth` 0건, 신규 `#` 0건. 소스 done 147 / error 62 / running 8.
- 2026-11-10 14:00 #28 — settings/diag 200. **pool**: `checkout 20,313,564 == checkin 20,313,564`, `in_use 0`, `max_in_use 14`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 1/8, 큐 1(대기 0), gallery-dl 1. `server.err` 28줄 그대로(신규 reset 0), `server.out` 500 0. `gallery-dl_error.log` 1.24MB. 디스크 C 317G·D 538G. 코드 변경 없음, 재시작 불필요.
  - open 9,773→10,112(최근 7h: run 203 / system 135 / network 20 / short_rate 3 / title 1). `auth` 0건, 신규 `#` 0건. 소스 done 153 / error 63 / running 1.
  - 14:30 체크포인트: 1차 샘플 `in_use 1`(0.1s 진행 요청) → 2차 `checkout 20,365,187 == checkin 20,365,187`, `in_use 0`, `slow 0`, `open_connections []`. 스케줄러 2/8, 큐 2, gallery-dl 2. `server.err` 28줄 그대로(proactor reset만), 앱 500 0. 15:00–19:00 LAF 17363 단독 유지.
- 2026-11-10 07:00 #27 — settings/diag 200. **pool**: `checkout 19,612,854 == checkin 19,612,854`, `in_use 0`, `max_in_use 14`, `slow 0`, `open_connections []` → 누수 0. 스케줄러 1/8, 큐 1(대기 0), gallery-dl 1. `server.err` 28줄 변화 없음(신규 reset 0, 앱 오류 0), `server.out` 500 0. `gallery-dl_error.log` 1.22MB. 디스크 C 318G·D 538G. 코드 변경 없음.
  - open 9,492→9,773(최근 7h: run 169 / system 103 / network 18 / short_rate 3). `auth` 0건, 신규 `#` 0건. 소스 done 153 / error 63 / running 1.
  - 07:30 재확인: `checkout 19,664,704 == checkin 19,664,704`, `in_use 0`, `slow 0`, `open_connections []`. 스케줄러 1/8, 큐 1, gallery-dl 1. `server.err` 28줄 그대로(신규 reset 0), 앱 500/QueuePool/크래시 0.
- 2026-11-10 00:00 #26 — settings/diag 200. **pool**: `checkout 18,915,812 == checkin 18,915,812`, `in_use 0`, `max_in_use 14`, `slow 0`, `open_connections []`, `NullPool` → 누수 0. 스케줄러 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 28줄 = 기동 4 + proactor `ConnectionReset` trace 3건(클라이언트 종료, 앱 오류 0), `server.out` 500 0. `gallery-dl_error.log` 1.20MB. 디스크 C 313G·D 539G. 코드 변경 없음.
  - open 9,303→9,492(최근 3h: run 166 / system 65 / network 12 / short_rate 1). `auth` 0건, 신규 `#` 0건. 소스 done 152 / error 63 / running 2.
  - 00:30 재확인: `checkout 18,966,687 == checkin 18,966,687`, `in_use 0`, `slow 0`. 신규 `ConnectionResetError` 1건 추가 판정 — 전부 proactor `_call_connection_lost`(클라이언트가 응답 전 연결 종료)이며 앱 예외/500/QueuePool 아님. 동일 pid 23288 계속 LISTENING. 오류 기준선 갱신 완료.
- 2026-11-09 21:00 #25 — settings/diag 200. **pool**: 초기 스냅샷 `in_use 1`(진행 요청) → 30·40초 샘플에서 `checkout 16,990,123 == checkin 16,990,123`, `in_use 0`, `slow 0`, `open_connections []` → 누수 아님. 스케줄러 6/8, 큐 6(대기 0), gallery-dl 6. `server.err` 4줄(오류 0), `server.out` 500 0. `gallery-dl_error.log` 1.19MB. 디스크 C 314G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 8,984→9,303(최근 7h: run 209 / system 113 / network 20 / short_rate 3 / title 1). `auth` 0건, 신규 `#` 0건. 소스 done 144 / error 66 / running 6.
- 2026-11-09 14:00 #24 — settings/diag 200. **pool**: `checkout 11,776,990 == checkin 11,776,990`, `in_use 0`, `max_in_use 14`, `slow 0`, `open_connections []`, `NullPool` → 누수 0. 스케줄러 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 4줄(오류 0), `server.out` 500 0. `gallery-dl_error.log` 1.16MB. 디스크 C 314G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 8,676→8,984(최근 7h: run 200 / system 94 / network 21 / short_rate 3). `auth` 0건, 신규 `#` 0건. 소스 done 148 / error 64 / running 2.
  - 14:30 체크포인트: `checkout 12,154,599 == checkin 12,154,599`, `in_use 0`, `slow 0`, `open_connections []`. 스케줄러 1/8, 큐 1, gallery-dl 1. `server.err` 오류 0, 500/QueuePool **0**. 15:00–19:00 조용한 구간: LAF만 유지, 신규 작업 없음.
- 2026-11-09 07:00 #23 — settings/diag 200. **pool**: `checkout 6,542,935 == checkin 6,542,935`, `in_use 0`, `max_in_use 7`, `slow 0`, `open_connections []`, `NullPool` → 7h 동안 누수 0. 스케줄러 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 4줄(오류 0), `server.out` 500 0. `gallery-dl_error.log` 1.14MB. 디스크 C 314G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 8,424→8,676(최근 7h: run 180 / system 64 / network 19 / short_rate 2). `auth` 0건, 신규 `#` 0건. 소스 done 147 / error 65 / running 2.
  - 07:30 재확인: `checkout 6,919,081 == checkin 6,919,081`, `in_use 0`, `slow 0`, `open_connections []`. 스케줄러 3/8, 큐 3, watcher 정상(twitter·pixiv). `server.err` 오류 0, 500/QueuePool **0**.
- 2026-11-09 00:04 #22 — 재부팅 후 자동 기동 확인(pid 23288, 22:13 기동). settings/diag 200. **pool**: `checkout 1,317,809 / checkin 1,317,808`(차이 1), `in_use 1`, `max_in_use 6`, `slow 0`, `open_connections 1(5s)`, `NullPool`. 스케줄러 0/8, 큐 0(gallery-dl 0). `server.err` 4줄(오류 0), `server.out` 500/502/503 0. `gallery-dl_error.log` 1.12MB. 디스크 C 314G(67%, 15G 증가)·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 8,287→8,424(최근 7h: run 265 / system 102 / network 25 / short_rate 4). `auth` 0건, 신규 `#` 0건. 소스 done 145 / error 65 / idle 7.
  - 00:30 재확인: `checkout 1,647,895 == checkin 1,647,895`, `in_use 0`, `slow 0`, `open_connections []`. 스케줄러 1/8, 큐 1, watcher 정상(twitter·pixiv), `server.err` 오류 0, 500/QueuePool **0**. 재부팅 후 누수·재발 없음.
- 2026-11-08 21:02 #21 — settings/diag 200. **pool**: `checkout 5,281,838 / checkin 5,281,837`(차이 1 = 진행 중 요청), `in_use 1`, `max_in_use 11`, `slow 0`, `open_connections 1(0.5s)` → 누수 없음. 스케줄러 active 8/8, 큐 8(대기 0), gallery-dl 8. `server.err` 4줄(오류 0), `server.out` 500/502/503 0. `gallery-dl_error.log` 1.11MB. 디스크 C 299G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 7,983→8,287(최근 7h: run 219 / system 93 / network 22 / short_rate 2). `auth` 0건 유지, 신규 `#` 0건. 잔존: age-restricted 33, wixmp 403 11, reset 9.
  - 21:30 재확인: `checkout 5,643,063 == checkin 5,643,063`, `in_use 0`, `slow 0`, `open_connections []`. 스케줄러 3/8, gallery-dl 3, `server.err` 오류 0, 500/QueuePool **0**. 14:00 재시작 후 누수·재발 없음.
- 2026-11-08 14:00 #20 — **DB pool 수정 통제 재시작 완료**. 사전: settings 200, 큐 4(active 4), gallery-dl 4, diag 404(구코드).
  1. `pytest tests -q` **177 passed**(실제 워킹트리).
  2. `scheduler off` → 소스 188·211·262·266 stop(261은 이미 종료) → 큐 0, gallery-dl 0.
  3. pid 31280(`main.py --serve`) 확인 → kill → `server_autostart.ps1` → **pid 5508**, settings 200.
  4. `/api/diagnostics/db` **200**: `{"pool":"NullPool","checkout":13,"checkin":13,"in_use":0,"max_in_use":1,"slow":0}` → 재개 후 `checkout 8251 / checkin 8250 / in_use 1 / max_in_use 4 / slow 0`.
  5. `scheduler on` → active 1/8, 큐 1(233) `running`, gallery-dl 1. `server.err` 기동 4줄(오류 0).
  - 잔여: 변경분 미커밋(HEAD `96ed8c7`). 담당 에이전트 커밋 필요.
- 2026-11-08 07:00 #19 — settings/live 200, pid 31280, 스케줄러 active 1/8, 큐 1(대기 0), gallery-dl 1. `server.err` 4줄(기동만), `server.out` 500/502/503 **0건**, `QueuePool`/`Traceback` 0. `gallery-dl_error.log` 1.07MB. 디스크 C 298G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 7,440→7,702(최근 7h: run 187 / system 68 / network 22 / short_rate 3). **`auth` 0건 유지**. 신규 `#` 0건. 잔존: age-restricted 27, reset 18, e621 451 9. DB pool 작업(타 에이전트) 미커밋 상태 지속 — 미개입.
- 2026-11-08 00:08 #18 — settings/live 200, pid 31280, 스케줄러 active 4/8, 큐 4(대기 0), gallery-dl 5(기동 중 피크). `server.err` 4줄(기동만, 오류 0). `gallery-dl_error.log` 1.04MB. 디스크 C 297G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 7,261→7,440(최근 3h: run 144 / system 61 / network 12 / short_rate 1). **`auth` 0건 유지**. 신규 `#` 0건. 잔존: age-restricted 18, wixmp 403 11, e621 451 4, reset 8. 타 에이전트 미커밋 14건 계속(미개입).
- 2026-11-07 21:02 #17 — settings/live 200, pid 31280(20:20 타 에이전트 재기동), 스케줄러 active 8/8, 큐 8(대기 0), gallery-dl 8. `server.err` 4줄(기동만, 오류 0). `gallery-dl_error.log` 1.03MB. 디스크 C 297G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 6,949→7,261(최근 7h: run 216 / system 107 / network 21 / short_rate 3). **`auth` 0건 유지**. 잔존: age-restricted 28, wixmp 403 18, e621 451 12, danbooru reset 9. 신규 `#` 0건. 타 에이전트 미커밋 14건 계속(미개입).
- 2026-11-07 14:02 #16 — settings/live 200, pid 25400, 스케줄러 active 3/8, 큐 3(대기 0), gallery-dl 3. `server.err` 4줄(기동만, 오류 0). `gallery-dl_error.log` 1.01MB. 디스크 C 298G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 6,644→6,949(최근 7h: run 203 / system 105 / network 17 / short_rate 3). **`auth` 0건 유지**. 잔존: age-restricted 33, wixmp 403 18, e621 451 8, danbooru reset 7. 신규 `#` 0건. 타 에이전트 미커밋 14건 계속(미개입).
- 2026-11-07 07:00 #15 — settings/live 200, pid 25400, 스케줄러 active 3/8, 큐 3(대기 0), gallery-dl 3. `server.err` 4줄(기동만, 오류 0). `gallery-dl_error.log` 988KB. 디스크 C 298G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 6,509→6,644(최근 7h: run 213 / system 106 / network 18 / short_rate 3 / title 1). **`auth` 0건 유지**. 잔존은 age-restricted 31, wixmp 403 18, e621 451 10, danbooru reset 9. 신규 `#` 0건. 타 에이전트 미커밋 파일 14건 계속 진행 중(미개입).
- 2026-11-07 00:00 #14 — settings/live 200, pid 25400(23:55 타 에이전트 재기동), 스케줄러 active 3/8, 큐 3(대기 0), gallery-dl 3. `server.err` 4줄(기동만, 오류 0). `gallery-dl_error.log` 967KB. 디스크 C 300G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 6,835→6,509(최근 3h: run 158 / system 53 / network 11 / title 9 / short_rate 1). **`auth` 0건** — Twitter 쿠키 재로그인(11-06 16:48) 이후 인증 오류 소멸, 남은 건 age-restricted(NotFound)와 외부 451/403/reset. 신규 `#` 0건.
- 2026-11-06 21:00 #13 — settings/live 200, pid 14780(17:02 타 에이전트 재기동), 스케줄러 **active 8/8 + 대기 20**, `server.err` 4줄(기동만, proactor reset 0). `gallery-dl_error.log` 956KB. 디스크 C 301G·D 539G. 워치독 Ready. 코드 변경 없음.
  - open 11,744→6,835(08:00 이후 5,494건 resolved). 신규 `#` 0건, 잔여 open `#` 101건은 11-04 03:01 이전 생성분. `title` 카테고리 9건 신규(타 에이전트 인덱싱 작업).
- 2026-11-06 14:02 #12 — settings/live 200, 스케줄러 active 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 44줄(기동 4 + proactor reset 5, 앱 오류 0). `gallery-dl_error.log` 924KB. 디스크 C 301G·D 541G. 워치독 Ready. 코드 변경 없음.
  - open 11,106→11,744(최근 7h: run 325 / system 193 / auth 105 / network 24 / short_rate 2). `#` 오탐 0건 유지. untracked `docs/design/impl/*.png` 12건 미개입.
- 2026-11-06 07:00 #11 — settings/live 200, 스케줄러 active 1/8, 큐 1(대기 0), gallery-dl 1. `server.err` 44줄(기동 4 + proactor reset 5, 앱 오류 0). `gallery-dl_error.log` 877KB. 디스크 C 301G·D 541G. 워치독 Ready. 코드 변경 없음.
  - open 10,522→11,106(최근 7h: run 310 / system 156 / auth 96 / network 22 / short_rate 3). `#` 오탐 0건 유지.
- 2026-11-06 00:00 #10 — settings/live 200, 스케줄러 active 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 44줄(기동 4 + proactor reset 5, 앱 오류 0). `gallery-dl_error.log` 831KB. 디스크 C 301G·D 541G. 워치독 Ready. 코드 변경 없음.
  - open 10,199→10,522(최근 3h: run 191 / system 98 / auth 50 / network 11 / short_rate 1). `#` 오탐 0건 유지.
- 2026-11-05 21:00 #9 — settings/live 200, 스케줄러 active 4/8, 큐 4(대기 0), gallery-dl 4. `server.err` 3.5KB(기동 4줄 + `_ProactorBasePipeTransport._call_connection_lost` reset 5건, 앱 오류 0). `gallery-dl_error.log` 806KB. 디스크 C 300G·D 541G. 워치독 Ready. 코드 변경 없음.
  - open 9,689→10,199(최근 7h: run 369 / system 232 / auth 120 / network 24 / short_rate 3). `#` 오탐 0건 유지. `docs/design/impl/*.png` 는 타 에이전트 산출물로 미개입.
- 2026-11-05 16:24 **추천 페이지 백엔드/UI 반영 재시작** (`768533d`·`5ede043`): scheduler off → 소스 266 stop → gallery-dl 0 → pid 26304 kill → autostart(pid 7884) → settings 200 → scheduler on. 검증: popular `engagement` 12223.39/4797.77/…·`score` 1.0/0.9888/0.9775(고정 아님), `rare_uploaders` 12명 전부 `is_rare=true`, `q=Butterchalk` recent 3·`q=89447404` recent 3, `/recommend` 200 + 헤드리스 실측(hero/fresh 4장/KPI 12k·41.6%/콘솔 오류 0), `server.err` 앱 오류 0(구클라이언트 reset 1건은 asyncio proactor 무해).
- 2026-11-05 14:00 #8 — settings/live 200, 스케줄러 active 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 201B(기동 로그만). `gallery-dl_error.log` 752KB. 디스크 C 301G·D 541G. 워치독 Ready. 코드 변경 없음, 재시작 불필요(이미 신코드).
  - open 8,894→9,466(최근 7h: run 289 / system 176 / auth 94 / network 20 / short_rate 3). `#` 오탐 0건 유지. untracked `docs/` 산출물 미개입.
- 2026-11-05 07:00 #7 — settings/live 200, 스케줄러 active 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 201B(기동 로그만). `gallery-dl_error.log` 710KB. 디스크 C 299G·D 541G. 워치독 Ready. 코드 변경 없음.
  - open 8,257→8,894(최근 7h: run 320 / system 208 / auth 102 / network 18 / short_rate 3). `#` 오탐 0건 유지. untracked `docs/DESIGN_RECOMMEND.md`·`docs/design/` 는 사용자 산출물로 미개입.
- 2026-11-05 00:00 #6 — settings/live 200, 스케줄러 active 2/8, 큐 2(대기 0), gallery-dl 2. `server.err` 201B(기동 로그만). `gallery-dl_error.log` 664KB. 디스크 C 301G·D 541G. 워치독 Ready. 코드 변경 없음.
  - open 7,954→8,257(최근 3h: run 176 / system 92 / auth 48 / network 12 / short_rate 1). `#` 오탐 0건 유지.
  - 저장소에 untracked `docs/DESIGN_RECOMMEND.md`, `docs/design/` 발견 — 사용자/타 작업 산출물로 보고 건드리지 않음.
- 2026-11-04 21:00 #5 — settings/live 200, 스케줄러 active 5/8, 큐 5(대기 0), gallery-dl 5. `server.err` 201B(기동 로그만). `gallery-dl_error.log` 641KB. 디스크 C 301G·D 541G. 워치독 Ready. 코드 변경 없음.
  - **수정 효과 확인**: 재시작(05:00 UTC) 이후 `#` 계열 오탐 **0건**(직전 7h 8건). `scheduler` 카테고리 2건은 재시작 절차의 toggle 기록(INFO/resolved).
  - open 7,181→7,954(신규: run 400 / system 242 / auth 126 / network 25 / short_rate 3). run 353건은 재시도 WARN으로 실패 1건당 2행 — 집계 정책 미정 유지.
- 2026-11-04 14:00 #4 — **통제 재시작 완료**. 사전: settings/live 200, 큐 2(active 2, gallery-dl 2), open 7,181.
  1. `POST /api/scheduler/toggle {"enabled":false}` → `{"ok":true,"enabled":false}`.
  2. active 소스 189·266 `stop` → `{"ok":true,"stopping":true}` → 5초 후 큐 0, gallery-dl 0.
  3. 리스너 pid 6640 확인(`python.exe main.py --serve`) → `taskkill /F` → 포트 free.
  4. `tools\server_autostart.ps1` → exit 0, 새 리스너 pid 26304, `/api/settings` 200.
  5. 신코드 확인: `/api/friends` 200, `/api/peer/config` 200, `peer.js?v=66`.
  6. `{"enabled":true}` 재개 → 30초 tick 후 source 255 `running`, `scheduler.running`=1(≤8), gallery-dl 1. `queued` 상태 필드도 응답에 노출.
  - `server.err` 교체 후 오류 0(기동 로그 3줄). open 7,181은 재시작 전 누적분 그대로(자동 삭제 없음).
- 2026-11-04 07:00 #3 — `/api/settings` 200, `/api/dashboard/live` 200. 큐 2(active 2), open 5,921→6,524(최근 7h: run 324 / system 190 / auth 94 / network 19 / short_rate 2). `server.err` 200B. `gallery-dl_error.log` 537KB. 디스크 C 304G·D 541G. 워치독 Ready. 코드 변경 없음.
  - 관찰: open 6,524 중 **3,021건이 `WARN` "동일 오류 재시도 N/M"** — 실패 1건이 (재시도 WARN 2 + system ERROR 1 + auth ERROR 1)로 4행 적재되어 "미해결 에러"가 부풀려짐. 오탐은 아니므로 이번엔 변경하지 않음(레벨 INFO 하향 또는 대시보드 집계 분리 중 선택 필요).
  - `#` 계열 오탐 89행은 14:00 재시작 전까지 계속 누적(구코드).
- 2026-11-04 00:00 #2 — `/api/settings` 200, `/api/dashboard/live` 200. 큐 91→3(active 3, gallery-dl 2), open 5,630→5,921(최근 3h: run 170 / system 111 / auth 42 / network 9 / short_rate 2 / title 1, 해결 57). `server.err` 200B. `gallery-dl_error.log` 493KB. 디스크 C 303G·D 541G.
  - **수정** `09a7490`: gallery-dl `# <path>`(건너뜀 표시)을 오류로 저장하던 문제 + HTTP 코드 부분문자열 매칭(`042915`→`429`) 오탐. `tests/test_gdl_parse.py` 5건 추가, 전체 158 passed. 17363 반영은 14:00 재시작 시.
  - 기존에 이미 저장된 `#` 계열 오탐 행은 삭제하지 않음(로그 정리 정책 승인 대기).
- 2026-11-03 21:00 #1 — `/api/settings` 200, `/api/dashboard/live` 200. 큐 91(구코드라 전부 `running` 표기, 실제 gallery-dl 8), open 5,554→5,630(최근 1h: run 156 / auth 61 / system 69 / network 2 / title 1). `log/server.err` 200B(기동 로그만), `gallery-dl_error.log` 473KB(단일 URL 수집 재시도 로그). 디스크 C 304G·D 541G. 워치독 Ready(21:03 차기). 코드 오류 없음 → 변경/재시작 없음.

## 참고
- 2026-11-05 16:25 추천 페이지 백엔드 반영 재시작(PID 7884, scheduler on): `/api/recommendations` engagement 분산 확인(예: likes 8451 → engagement 12223.39), rare_uploaders 전부 `is_rare=true`, uploader_key 검색(89447404) 3건 반환. 프론트 `/recommend` 새 UI 라이브.
1. `lafhvst-7h-ops` 하트비트 유지: KST 00/07/14/21시 hvst 전용 점검(런북 §7h).
2. 재시작 정책: "수집 0"을 무기한 대기하지 않고 **다음 14:00 슬롯에 통제 재시작** — `POST /api/scheduler/toggle {"enabled":false}` → active 소스 `POST /api/sources/{id}/stop` → gallery-dl 0 확인 → 17363 pid 확인 후 kill → `tools\server_autostart.ps1` → `/api/settings` 200 + `scheduler.running ≤ 8`(실제 동시수) 확인 → `{"enabled":true}` 재개. 실패 시 즉시 scheduler 재개 후 BLOCKED 보고. 사용자가 그 전에 재부팅하면 로그온 자동 시작으로 새 코드가 올라오므로 재시작 생략. Twitter 프로필 1 재로그인은 최상단 블로커로 유지(사용자 조치).
- 자동 시작: `tools\server_autostart.ps1` + 사용자 Startup `LAFhvst Server.lnk`.
- 상주 워치독: `schtasks /Query /TN "LAFhvst Server Watchdog"` (5분 간격, 중복 기동 없음). 해제: `schtasks /Delete /TN "LAFhvst Server Watchdog" /F`.
- worktree: `.paseo\worktrees\grand-dog-v2`(브랜치 `friends/peer-sync`, main 에 병합됨) / 구 `.paseo\worktrees\0uxg08fp\grand-dog` 는 보존(미커밋 상태 그대로, 병합으로 내용 중복).
