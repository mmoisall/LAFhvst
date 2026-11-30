# STATUS — LAFhvst 운영 (24h 상주)

갱신: 2026-11-30 10:09 KST (favicons +15테스트 · conftest 충돌 수리로 전체 스위트 297 passed) · 담당: main 오케스트레이터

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
- [x] **원격 제어(QR 페어링) 트랙 — 2026-11-30**: 브랜치 `plan/hvst-remote-control-qr-pairing`(워크트리 `.paseo\worktrees\0uxg08fp\spotted-buffalo`)에서 완성도 보강. 이번 턴 3건(누적 6건): ① 릴레이 **호스트별 일일 전송량 상한**(`LAF_RELAY_DAILY_CAP_MB`, 1024 MiB/UTC일, 초과 시 본문 절단 → `429`+`Retry-After`, `/healthz.transfer` 계측) ② 페어링 페이지 **붙여넣기 자동 등록 · 링크 유효시간 안내 · 평문(v1) 폴백 경고** ③ **테스트 포트 격리**(앱이 17363/17364 로 떠 있어도 `pytest` 통과, 이전엔 5건 401/503) ④ **셸 캐시 `v5→v6`**(설치된 PWA 에 새 페어링 페이지가 반영되지 않던 버그) ⑤ 해시의 **일회용 토큰을 읽은 즉시 주소창에서 제거** ⑥ 연동 러너에 상한 항목 추가(39 → 44). 검증: `pytest tests` 127 / `pytest relay/tests` 44 / node 6종(41·15·14·13·9·54) / 연동 러너 44/44 exit 0. 커밋 `16d9d87` `99e30f6` `ccb4090` `fbe5223` `a9bbcb0` `e14b2d0` `a289aa7`. (2026-11-30 10:12 추가 3건: 보안 헤더 no-referrer/DENY/nosniff + `/api/*` no-store, 오프라인 탐색이 요청 페이지로 폴백(셸 캐시 `v7`), A2HS 설치 배너 — 커밋 `6a007a0` `7808008` `a0f65b2`, 테스트 +34검사)
- [ ] **원격 제어(QR 페어링) 트랙 남은 일**: ① QR 패널·페어링 페이지 **육안 확인**(브라우저 호스트 없음 → 수동 필요, QR 렌더·레이아웃) ② **Capacitor 래퍼**(네이티브 셸) 착수 여부 결정 ③ **배포**: 릴레이 VPS 의 `relay/` 를 이 브랜치 코드로 갱신해야 상한·429 가 실제로 동작한다(17363 앱 재시작과는 무관 — 앱 코드는 바뀌지 않음).
- [ ] `gallery-dl_error.log` 정리 정책 결정(자동 resolve 금지, 수동 승인). `#` 오탐·재시도 WARN 포함. **드라이라운 통계(2026-11-30 08:26, `tools/log_cleanup_dryrun.py` — 읽기 전용)**: 파일 2.3MB·22,940줄 / DB open 23,343건(`run` 14,149·`network` 5,566·`auth` 2,947·`short_rate` 404·`not_found` 276) — 재시도 안내성 8,849건, 마지막 발생 30일 경과 1,608건, **고유 fingerprint 137개**(open 의 99.4%가 패턴 중복). 제안 3안(승인 대기): (A) fingerprint별 대표 1행만 남기고 중복 행 resolve(23,343→137), (B) 30일 이상 경과 open 만료 resolve(+1,608), (C) `gallery-dl_error.log` 로테이트(최근 7일 유지).
- [x] 2026-11-06 23:56 **Friend/Peer 원격 guard 수정** — `/api/peer/ping|sources|manifest|file`·`/api/friend/*`는 자체 토큰으로 통과, `/api/peer/config|sync|test|status`·`/api/friends/*`는 loopback 유지. `pytest` 170 passed. LAN에서 peer ping 200/config 401 확인. 17363 pid 25400.
- [x] 2026-11-06 22:20 **추천 페이지 피드백 배포** — 다중 히어로(개수 조절), 종합 랭킹(반응/상승/소스/희소/복귀), 희소 업로더 표기, 스크롤 스파이, 테마·폴더 묶음. `pytest` 169 passed, 라이브 UI 스모크 오류 0. 17363 재시작(pid 11872).
- [x] 2026-11-06 17:05 **휴지통(삭제 백업)** — 소스/폴더/프로파일/로그 삭제 전 `data/trash` JSON 백업 + 설정 UI 복원/영구삭제. `pytest tests` 168 passed, 임시 서버 UI 스모크 통과, 17363 재시작·`/api/trash` 200.
- [x] 2026-11-06 외부 17363 접속 불가 — Windows Firewall의 `python.exe` **Block(Private)** 2건이 포트 Allow보다 우선했다. Block 해제 + `LAFhvst 17363 (TCP)` Allow(Private) 추가. 외부 check-host `200`. `remoteAllowDestructive=true` **유지(2026-11-06 사용자 결정)**. 원격 삭제는 휴지통 백업과 함께 동작.

## 점검이력 (7h)
- 2026-11-30 12:56 — **app_control·pixiv_auth 커버리지 +27테스트** (사용자 지시: STATUS 다음 항목, 절감 모드 유지·검증 1회 묶음). 미보장 모듈 5개 중 순수 모듈 2개 처리: ① `tests/test_app_control.py` 13건(가짜 window/server/thread/icon 으로 상태머신 전 경로 — attach/attach_server/is_gui, 트레이 가용성(창+임포트 조건), hide 실패 폴백, show 예외 무시, 서버주소 안내 폴백, quit 멱등성·should_exit 시그널·thread join·icon stop·window destroy, 종료 구성요소 개별 실패 허용). ② `tests/test_pixiv_auth.py` 14건(네트워크 0 — urlopen 몽키패치): PKCE verifier 무작위성, code_challenge **RFC 7636 공식 벡터** 일치·패딩 없음, login_url 파라미스, 코드 추출(콜백+code 조건·첫 값 우선), config 저장(신규 생성·기존 키 보존·깨진 JSON 수리·비dict 섹션 교체·LF 개행), 토큰 교환(성공 form/헤더 검증, error 페이로드, refresh_token 누락, 비dict 응답). 검증 일괄: `py_compile` + 전체 스위트 1회 → **324 passed**(297 → +27). 서버 settings 200 무중단(테스트 코드 변경이라 앱 무관). 남은 미보장 모듈: browser_manager·updater.
- 2026-11-30 10:12 — **원격 제어 QR 페어링 완성도 3건** (사용자 지시: STATUS 다음 항목 진행, 속도 0.5배·검증은 1회 묶음). ① **보안 헤더**: 앱이 릴레이 서브패스(`/h/<host_id>/`)로 외부에 열리므로 모든 응답에 `Referrer-Policy: no-referrer`·`X-Frame-Options: DENY`·`X-Content-Type-Options: nosniff`, `/api/*` 기본 `Cache-Control: no-store`(썸네일처럼 자체 정책이 있는 응답은 보존) — 계획 §8 의 미구현 항목이었다. 회귀 테스트 `test_shell_sends_security_headers`, `test_api_responses_are_not_stored`. ② **오프라인 셸 내비게이션**: `networkFirstShell` 이 실패 시 무조건 `index.html` 로 폴백해, 설치된 앱을 `pair.html` 로 열면 대시보드가 떠서 등록 안내가 사라졌다 → 요청 URL → 스코프 루트 → `index.html` 순으로 폴백하고 셸 캐시 `v6→v7`. 신규 `tests/sw_offline.test.js`(CacheStorage/fetch 스텁, 9검사). ③ **홈 화면 추가(A2HS)**: "홈 화면에 추가하면 앱처럼" 문구만 있고 설치 유도가 없었다 → `frontend/js/install.js` 가 `beforeinstallprompt` 를 잡아 배너+버튼을 띄우고(클릭 제스처 안에서 `prompt()`), iOS 는 공유시트 안내, standalone 이면 미노출, '닫기'는 세션 기억. 신규 `tests/install_prompt.test.js`(24검사). 검증(1회 묶음): `pytest tests` **130 passed**, `pytest relay/tests` **44 passed**, node 8종(pair_paste 41·base_path 9·sse 13·ui 15·pairing_link 14·e2e 54·sw_offline **9 신규**·install_prompt **24 신규**), 연동 러너 **44/44 exit 0**. 커밋(워크트리 브랜치 `plan/hvst-remote-control-qr-pairing`): `6a007a0` `7808008` `a0f65b2` `07554f9` `5fc5fc7` `6234937`. 17363 상주 앱 코드는 바뀌지 않았다 → 재시작 불필요(다음 14:00 점검 때 반영). 남은 것: QR 패널·설치 배너 **육안 확인**(브라우저 호스트 없음), Capacitor 래퍼 범위 결정, VPS `relay/` 갱신.
- 2026-11-30 10:09 — **favicons 커버리지 +15 · conftest 충돌 수리(전체 스위트 복구)** (사용자 지시: STATUS 다음 항목, 속도 0.5배 절감 모드). ① `tests/test_favicons.py` 신규 15건(네트워크 0 — `_get`/`fetch` 몽키패치): host_of 스킴·포트·무효 입력, safe_name 정규화·120자 상한, 확장자 결정(content-type→suffix→.ico 폴백), 매직바이트 이미지 판별(ico/png/gif/jpeg/svg), HTML link 파싱(data: URI 제외·.ico 우선·상대경로 해석), 캐시 조회(빈 파일 스킵), miss 마커 TTL 스로틀·만료 재시도·성공 시 마커 제거, refresh 우회, 비http 거부. ② **통합 결함 발견·수리**: `relay/tests` 커밋(`5061c90`) 이후 루트 `pytest` 가 conftest 모듈명 충돌로 8개 파일 수집 실패(기본 게이트 전면 붕괴 상태였음) — `tests/__init__.py` 패키지화 + 베어 임포트 13곳(`from conftest import` 7, `from test_remote_access/stop import` 6)을 `from tests.conftest/test_* import` 로 교체. 결과: 단일 `pytest` 가 tests + relay/tests 를 모두 수집, **297 passed**(245 → +15 신규, relay 트스트 합류). 검증 일괄(절감 모드): 전체 1회 실행, 서버 `/`·`/api/diagnostics/db` 200 무중단(테스트 코드 변경이라 앱 무관).
- 2026-11-30 08:45 — **커버리지 보강(kde/metadata +27테스트) + 로그 정리 드라이라운** (사용자 지시: STATUS 다음 항목 진행, 속도 7배). ① 커버리지 공백 조사 결과 테스트 미보장 모듈(kde·metadata·favicons·pixiv_auth·updater 등) 중 순수 모듈 2개 우선: `tests/test_kde.py` 15건(원형 KDE 랩어라운드 대칭, parse_history 정규화, EMA 수축/팽창·경계 클램프, predict 활성/휴면 분기, density_grid 7x24) + `tests/test_metadata.py` 12건(메타 JSON 격리 멱등성, BOM 폴백, YAML 변환, dry-run scan) → `pytest tests` **245 passed**(218 → +27). ② `tools/backfill_log_categories.py` cp1252 콘솔에서 한국어 print 로 크래시하던 결함 수정(stdout UTF-8 강제) — 백필 재실행: 신규 빈 카테고리 **0건**(08:00 이후 신규 실패 없음), 서버 settings 200 무중단. ③ `tools/log_cleanup_dryrun.py`(신규, 읽기 전용): 로그 정리 정책 승인용 통계 — open 23,343건 중 고유 fingerprint 137개(99.4% 중복) 확인, 제안 3안을 '알려진 이슈' 항목에 기록(자동 resolve 없음, 승인 대기). 검증: 전체 스위트 245 passed, `py_compile`·`node --check` 통과. 참고: 병렬 실행 시 E2E 원격 리스너 3건이 `WinError 10048`류로 간헐 실패 → 재실행 시 전부 통과(포트 타이밍 플레이크, QR 트랙의 ③ 서버 포트 격리 픽스로 해소 예상).
- 2026-11-30 08:40 — **원격 제어 QR 페어링 완성도 6건** (사용자 지시: STATUS 다음 항목 진행). ① **릴레이 일일 전송량 상한**: 호스트별 UTC 하루 누적 응답 바이트(`LAF_RELAY_DAILY_CAP_MB`, 기본 1024 MiB, 0=해제). 예산 초과 시 진행 중 응답을 그 지점에서 잘라 `CANCEL{reason:"cap"}`, 이후 요청은 `429 {"detail":"daily transfer cap reached"}` + `Retry-After`(다음 UTC 자정). 자정(UTC) 자동 리셋, `/healthz` 에 `transfer{cap_bytes,used_bytes,hosts,blocked,truncated}`. 회귀 테스트 3건(`test_daily_cap_truncates_then_blocks`/`_is_per_host`/`_disabled_when_zero`). ② **페어링 페이지 3건**: 붙여넣기만으로 자동 등록, 링크 만료 시각으로 "약 N분 남음" 안내, v2 링크인데 HTTPS 가 아니면(평문 폴백) 그 사실을 화면에 표시. ③ **테스트 포트 격리**: `SERVER_PORT`(+1)를 빈 포트로 옮기는 세션 픽스처 — 앱이 떠 있는 상태에서 스위트를 돌리면 E2E 5건이 `WinError 10048` 로 무너지던 문제 해소. ④ **셸 캐시 `v5→v6`**: `pair.html` 을 고쳐도 캐시 이름이 같아 설치된 PWA 에 예전 페이지가 서빙되던 버그. 재발 방지 테스트 2건(pair.html 자산이 `SHELL_ASSETS` 에 있는지, 캐시 이름 버전 형식). ⑤ **일회용 토큰 노출 제거**: 해시의 토큰을 읽은 즉시 `history.replaceState` 로 주소를 `/pair.html` 로 정리(기록·스크린샷·공유 방지), JS 하네스 ⑫. ⑥ **연동 러너 [7]**: 실제 릴레이를 통과시키며 상한 재현(8바이트로 낮춤 → 본문 절단·200 유지 → 429 → `/healthz.transfer`) — 러너 39 → 44 항목. 검증: `pytest tests` **127 passed**, `pytest relay/tests` **44 passed**, node 6종 전부 green(pair_paste 41), 연동 러너 **44/44 exit 0**(실제 릴레이+앱+폰 경로). 주의: 이 작업은 워크트리 브랜치에만 있으므로 **17363 상주 앱에는 반영되지 않았다**(앱 코드 변경 없음, 재시작 불필요). 릴레이 반영은 VPS `relay/` 갱신 시.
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
