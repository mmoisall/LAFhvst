# STATUS — LAFhvst 운영 (24h 상주)

갱신: 2026-11-03 21:0x KST · 담당: main 오케스트레이터

## 요약 (5줄)
- 현재: 서버 정상(pid 6640, `127.0.0.1:17363` GET `/api/settings`·`/api/dashboard/live` 200). 소스 217/폴더 83.
- 다음: 재시작 백로그(130건 대기, 실제 동시 8) 소진 확인 → 트위터 쿠키 재로그인 안내 → 7h 점검 루프.
- 검증: `pytest tests -q` 153 passed(브랜치 워크트리), main 재실행 152 passed + 1 flaky(단독 재실행 통과), `py_compile`/`node --check` OK, Friend 탭 브라우저 실측.
- 블로커: Twitter `AuthRequired`(프로파일 1 쿠키 만료, 2026-10-12 이후) — 사용자 재로그인 필요. 서버 재시작은 수집 소진 후.
- 최근커밋: `9b96c81` merge friends/peer-sync (+ `9f683f8`).

## 즉시 조치 완료
1. **Friends/Peer 작업 병합**: grand-dog 워크트리(base `427a31d`, +2,810줄, 미커밋) → `friends-wip.patch` 보존 후 main 기준 새 워크트리(`.paseo/worktrees/grand-dog-v2`)에 `git apply --3way` 재적용. 충돌 3파일(server.py 6블록, index.html, style.css) 해소.
2. **인증/권한/전송 테스트 추가**: `tests/test_peer_api.py` (29건) — 토큰 403/401, 소유자/친구 역할, 5종 권한 게이트, 경로 탈출 차단, sha1/크기 검증, 초대→요청→수락 핸드셰이크, 실제 uvicorn HTTP 왕복(ping/manifest/download/upload).
3. 전체 스위트 153 passed → `git merge --no-ff` (`9b96c81`). 셸 캐시 `v3→v4`, 자산 `?v=64→65`, `peer.js` 셸 캐시 등록.
4. **문서/도구 커밋 결정**: `docs/HANDOFF.md`, `docs/RECOMMEND_PAGE_PLAN.md`, `tools/server_autostart.ps1` 는 운영에 유용 → 커밋(비밀값 없음 확인). `friends-wip.patch` 는 병합 성공으로 삭제(재생성: `git diff 427a31d..9f683f8`).
5. `STATUS.md`(본 문서) 고정.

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
4. **재시작 절차**(수집 0일 때만)
   - `curl /api/dashboard/live | queue 길이 0` 및 `tasklist` gallery-dl 0 확인.
   - `netstat -ano | findstr :17363` 로 pid 확인(LAFhvst python 인지 확인) → `taskkill /PID <pid> /F`.
   - `tools\server_autostart.ps1` 실행(로그 회전 + 백그라운드 기동) → `GET /api/settings` 200, `netstat` LISTENING 확인.
   - 재기동 후 `_running` 백로그가 다시 쌓이는지 확인(정상: 마지막 시도가 오래된 소스만).
5. **롤백**: 문제 커밋이면 `git revert <hash>`(또는 `git reset --hard <직전 정상>` 후 재기동). DB 스키마는 `core/database.py` `_MIGRATIONS` 가 forward-only 이므로 DB 백업(`lafhvst.db` + `-wal`) 없이 되돌리지 않는다.
6. **시간 규칙**: KST 15:00–19:00 신규 작업/장기 실행 금지, 14:30 체크포인트. 상주 서버는 계속 구동.

## 알려진 이슈 / 다음 작업
- [ ] `scheduler.running` 이 대기 작업까지 포함해 130으로 표시(실제 프로세스 8). 대시보드 표기 개선 후보(`_running` vs semaphore 보유 집합 분리).
- [ ] Twitter 쿠키 재로그인(프로필 1, `data/profiles/prof_twi_1/cookies.txt` 2026-10-12) — 사용자 작업.
- [ ] 재시작 백로그 소진 후 Friends 기능 프로덕션 반영(현재 17363 은 병합 전 코드).
- [ ] `gallery-dl_error.log` 453KB / open 로그 5,554건 정리 정책 결정(자동 resolve 금지, 수동 승인).

## 참고
- 자동 시작: `tools\server_autostart.ps1` + 사용자 Startup `LAFhvst Server.lnk`.
- worktree: `.paseo\worktrees\grand-dog-v2`(브랜치 `friends/peer-sync`, main 에 병합됨) / 구 `.paseo\worktrees\0uxg08fp\grand-dog` 는 보존(미커밋 상태 그대로, 병합으로 내용 중복).
