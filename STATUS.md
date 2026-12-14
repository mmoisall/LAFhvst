# STATUS — LAFhvst 운영 (24h 상주)

갱신: 2026-11-13 07:30 KST (07:30 점검) · 담당: main 오케스트레이터

## 요약 (5줄)
- 현재: 정상(pid 29828). settings/diag 200 — `checkout 13,907,058 / checkin 13,907,056`(차이 2 = 진행 요청), `slow 0`, `NullPool`. 스케줄러 0/8, 큐 0.
- 다음: 14:00 점검. 재시작 불필요.
- 검증: pool `slow 0`(장기 점유 0)·세션 나이 ≤3.2s. `in_use` 2~3은 브라우저 폴링(`/api/settings`·`/api/watcher/status|events`) 때문이며 누수 아님 — server.out에서 확인.
- **오류 기준선**: `server.err` 4줄(기동만), 신규 500/QueuePool/크래시 **0**. `server.out` 500 0.
- 블로커/리스크: **미커밋 36건**(HEAD `c18f64f`) — 배포는 워킹트리 기준, 커밋 전 체크아웃/리셋 금지.

## 주의: 동시 작업
- 2026-11-08 14:00 기준 DB pool 수정 코드가 **커밋되지 않은 상태**로 17363에 배포됨: `core/database.py`(NullPool+통계)·`core/gdl_executor.py`·`core/models.py`·`core/utils.py`·`core/post_index.py`·`server.py`(`/api/diagnostics/db`)·`tests/test_database_pool.py` 등, 함께 `trash`·recommend·peer guard 변경도 미커밋. 담당 에이전트가 커밋할 때까지 본 오케스트레이터는 STATUS.md 외 파일을 수정하지 않는다.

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

## UI 스타일 버전 작업 이력 (branch ui/style-versions, 담당: UI 전담 에이전트)
- 2026-11-30 08:25 KST — 미커밋 WIP 정리 + 개선안 6건을 1버전=1커밋로 반영. 런북 준수: dark 기본 테마 100% 보존(fallback/스코프 Aeron), 로컬 검증은 18080 별도 포트만 사용, 운영 서버 17363·data·lafhvst.db 미접속.
  - `121c4eb` 설정 테마 카드 6종 미리보기 스와치 + light/paper 그림자 토큰 2차 + app.js 모듈 init try/catch 화 + 캐시 v68
  - `550028f` 주황 하드코딩 17곳 → --accent-soft/border/glow/flash 토큰, --shadow-lightbox 신설, oled/neon/terminal 그림자·글로우 토큰 + 캐시 v69
  - `4244a81` ::selection 토큰화(dark는 시스템 기본), 비-dark 전용 얇은 스크롤바, 키보드 :focus-visible 아ウト라인, prefers-reduced-motion対応 + 캐시 v70
  - `b525574` 모달·라이트박스 --bg-backdrop, .btn:hover --border-strong, 행 hover --row-hover 등 토큰화 + 캐시 v71
  - `7ff42c8` 비-dark 전용 호버 마이크로 인터랙션(위젯 리프트·버튼·DB카드) — `[data-theme]:not([data-theme=dark])` 스코프 + 캐시 v72
  - `3c7c184` 테마 스와치 키보드 내비(화살표/Home/End)·lafhvst:themechange 이벤트 + 캐시 v73
- 2026-11-30 10:11 KST — 개선안 v7 반영 (절감 모드: 검증 1회 묶음). 상태색 시맨틱 토큰화.
  - `1ff7e82` style.css 상태색 하드코딩 25곳 → --success/warn/danger-soft/border/soft-text/strong 토큰 + --progress-gradient (dark는 fallback이라 100% 동일), 비-dark 5테마에 테마별 상태색 정의 + 캐시 v74·sw v13
  - 검증: `node --check` JS 통과, CSS brace 균형(559/559·8/8), 18080 로컬 스모크 1회 — 전 리소스 200 + v74·신규 토큰 확인. 미커밋 0.
  - 검증: `node --check` 전체 JS 통과, CSS brace 균형(559/559·8/8), 18080 로컬 스모크 전 페이지 200 + 토큰/버전 참조 확인. 미커밋 0.
- 2026-11-30 12:59 KST — 개선안 v8 반영 (절감 모드: 검증 1회 묶음). 보조 시맨틱 컬러 토큰화.
  - `450e98c` style.css 잔여 하드코딩 18곳 → --override-soft/soft-faint/border/ring/gradient, --inherited-lite-soft/border, --discord/soft/border, --muted, --faint, --resizer, --table-line, --chip-border, --panel-glass, --qr-bg 토큰 (dark는 fallback이라 100% 동일, style.css 내 raw 컬러 0건), 비-dark 5테마에 테마별 16종 정의(terminal 그린 모노톤·neon 퍼플 글로우) + 캐시 v75·sw v14
  - 검증: `node --check` 전체 JS 통과, CSS brace 균형(559/559·8/8), 18080 로컬 스모크 1회 — index 200 + ?v=75 확인(v74 잔여 0) + 전 리소스 200 + 신규 토큰/사용 확인. 미커밋 0.

- 2026-11-30 14:00 KST — 개선안 v9~v11 반영 (속도 정책 2배: 검증 자유 수행). 모션·모서리 반경·z-index 스케일 토큰화 — style.css 내 하드코딩 리터럴 0건.
  - `f893447` (v9) transition/animation 18줄 → --dur-fast/med/base/slow/slower/spin/flash, --ease/--ease-linear 토큰 (:root 정의=현행값이라 dark 100% 동일) + 캐시 v76·sw v15
  - `26cc020` (v10) border-radius 97줄 → --radius-xs/sm/md/lg/xl/2xl/3xl/4xl/pill/full 토큰 + 캐시 v77·sw v16
  - `a5eee1f` (v11) z-index 19줄 → --z-0..--z-9999 레이어 토큰 + 캐시 v78·sw v17
  - 검증: `node --check` JS 통과, CSS brace 균형(559/559·8/8), 18080 로컬 스모크 — 전 리소스 10개 200 + index ?v=78 x21(v77 잔여 0) + 신규 토큰 정의/사용 확인 + sw shell-v17. 미커밋 0.
- 2026-11-30 19:57 KST — 개선안 v12~v16 반영 (속도 정책 2배: 검증 자유 수행). style.css 잔여 수치 리터럴 스케일 토큰화 — 타이포/간격/크기까지 하드코딩 0건.
  - `ecfe149` (v12) font-size 124곳·font-weight 37곳·letter-spacing 13곳·line-height 5곳 → --fs-3xs..4xl/display, --fw-*, --ls-*, --lh-* 토큰 + 캐시 v79·sw v18
  - `2f6f910` (v13) margin/padding/gap 계열 300+ 라인 px → --sp-1..--sp-120 토큰(복합값·calc 내부 포함) + 캐시 v80·sw v19
  - `9460ef2` (v14) border 계열 101곳·opacity 16곳·backdrop blur 6곳 → --bw-thin/thick/accent/heavy, --op-*, --blur-* 토큰 + 캐시 v81·sw v20
  - `edec8c4` (v15) width/height/min/max 69곳·top/left/right/bottom 14곳·flex 내 px 9곳 → --sz-*, --pos-* 토큰 + 캐시 v82·sw v21
  - `4442692` (v16) transform 9곳(키프레임 rotate 포함, text-transform 제외) → --tf-lift/shift/none-x/center-y/offset/spin 토큰 + 캐시 v83·sw v22
  - 검증: `node --check` JS 통과, CSS brace 균형(559/559·8/8), 18080 로컬 스모크 — 전 리소스 200 + index ?v=83 x21(구버전 잔여 0) + 신규 토큰 정의/사용 확인 + sw shell-v22. 미커밋 0.

- 2026-12-01 10:27 KST — 개선안 v17 반영 (절감 모드: 검증 1회 묶음). 토큰 이름 충돌(회귀) 수정 + 페이지 캐시 버전 정합.
  - **발견(회귀)**: `recommend.css`의 `:root`가 `--radius-xs/sm/md/lg/xl/pill`을 style.css와 다른 값(6/8/10/14/18/9999px)으로 재정의. `/recommend`는 `style.css → recommend.css` 순으로 로드되므로 v10 반경 토큰화 이후 이 페이지의 style.css 규칙(버튼·모달·카드 등)이 전부 부풀려진 반경으로 렌더되고 있었다. v10~v16 검증이 `node --check`/brace/200 응답 위주라 놓친 항목.
  - `(v17)` `recommend.css` 자체 반경 토큰 41참조를 `--rec-radius-*`로 네임스페이스 분리(정의 6 + 사용 35). 값·용도 100% 동일 → recommend 페이지 자체 룩 불변, style.css 규칙은 의도한 스케일로 복귀. dark 기본 테마는 `index.html`이 recommend.css를 로드하지 않으므로 무영향.
  - `(v17)` 캐시 버전 정합: `recommend.html`·`pair.html`이 각각 `?v=48`·`?v=73`에 멈춰 있어 구버전 CSS/JS가 서빙될 수 있었다 → `?v=84`로 통일(index/캐시 규칙과 동일), `sw.js` `lafhvst-shell-v22`→`v23`.
  - 검증: `pytest tests -q` **163 passed**, `py_compile` OK, `node --check` 전체 JS 통과, CSS brace 균형(559/559·8/8·189/189), 18080 로컬 정적 스모크 — 11개 리소스 전부 200 + recommend.css `--rec-radius-` 41/`--radius-` 0 + index `?v=84` x21 + sw `shell-v23`. 미커밋 0, 17363·data 미접속.


- 2026-12-01 10:41 KST — 개선안 v18 반영 (절감 모드: 검증 1회 묶음). recommend.css 컴포넌트 리터럴 토큰화.
  - `(v18)` recommend.css `:root` 밖 raw 컬러 13줄·모션 리터럴 8줄 → `--rec-wash-accent/inherited`, `--rec-hero-deep`, `--rec-uploader-deep`, `--rec-badge-new-bg/text/border`, `--rec-text-pure`, `--rec-gauge-end`, `--rec-strip-empty-bg`, `--rec-state-bg`, `--rec-danger-border/soft`, `--rec-dur-140/150/180/240/280`, `--rec-dur-shimmer` (값 100% 현행 유지, 렌더 변화 0). `:root` 밖 raw 컬러 0건(감소: 13→0), `prefers-reduced-motion`의 `0.01ms`만 의도적 리터럴로 잔존.
  - 캐시 v85·sw shell-v24. 파일 개행 CRLF 정규화(LF 혼입 21줄 → 0).
  - 검증: `pytest tests -q` **163 passed**, `py_compile` OK, `node --check` 전체 JS 통과, CSS brace 균형(559/559·8/8·189/189), 18080 로컬 스모크 — 7개 리소스 200 + index `?v=85` x21(v84 잔여 0) + recommend.css 신규 토큰 50참조 + sw `shell-v24`.

- 2026-12-01 11:24 KST — 개선안 v19 반영 (절감 모드: 게이트 1회 묶음). recommend.css 수치 리터럴 토큰화 + 스케일 확장.
  - `(v19)` recommend.css `:root` 밖 px 리터럴 296곳 치환 → 선언 리터럴 301 → 2(`env(safe-area-inset-bottom, 0px)` 폴백). `margin: -1px`(.sr-only 클립용) 1건은 의도적 잔존, `@media` 전제 2곳은 `var()` 미지원이라 리터럴 유지.
  - style.css `:root`에 확장 스텝 추가(기존 정의 불변, 순수 추가): `--fs-10_5/11_5/12_5/13_5/14_5/19/21/22/24/34`, `--sp-15/26/30/38/96`, `--sz-1/4/11/22/52/56/88/130/224/280/360/980`, `--blur-8/16`, `--radius-20/--radius-4`, `--tf-shift-2/--tf-lift-3`.
  - **회귀 차단**: `--radius-xs..xl`은 `themes.css`가 paper(2/3/4/5/6px)·terminal(0/2/2/3/4px) 테마에서 재정의한다. recommend.html은 `style.css → recommend.css → themes.css` 순으로 로드해 테마 값이 최종 승리하므로, 리터럴을 `--radius-sm`으로 바꾸면 paper에서 4px→3px로 바뀐다. 초안의 `.wb-util-card code` 치환 1건이 검증 스크립트에 적발되어 테마 불변 신규 토큰 `--radius-4`로 교체. recommend.css 본문은 테마 가변 토큰을 신규 참조하지 않는다(0건).
  - 검증: **var() 전개 선언값 대조** — 캐스케이드 순서(themes 마지막) 기준 924개 선언 전수 비교, 해석값 diff 0 / 선언 수 동일 / 미정의 토큰 참조 0. `node --check` JS 21파일 실패 0, `pytest tests -q` **163 passed**, CSS brace 균형 559/559·189/189, CRLF 단일(LF 혼입 0). 18080 스모크는 정적 값 대조로 대체해 생략(서버 기동 없음).
  - 캐시 v86(3페이지 31참조, v85 잔여 0)·sw `shell-v25`.

- 2026-12-01 18:11 KST — 개선안 v20 반영 (절감 모드: 게이트 1회 묶음). pair.html 인라인 스타일 리터럴 토큰화.
  - `(v20)` `pair.html` 인라인 `<style>` px 리터럴 16 → 0 (14줄). `--sz-420`(max-width), `--sp-40/20/16/12/10/8`, `--bw-thin`, `--fs-20/--fs-lg/--fs-sm`, `--sz-72`(min-height), `--radius-10`. `calc(40px + var(--safe-bottom))`는 `calc(var(--sp-40) + ...)`로 유지.
  - style.css 추가분: `--sp-40`, `--sz-72`, `--sz-420`, `--fs-20`, `--radius-10` (모두 themes.css 미정의 → 테마 불변, 기존 값 불변).
  - `border-radius: 10px`는 `--radius-xl`(10px) 대신 `--radius-10` 사용 — `--radius-xl`은 paper(6px)/terminal(4px) 테마에서 재정의되므로 v19와 동일한 회귀를 피한다.
  - 검증: pair.html 캐스케이드(style → themes) 기준 34개 선언 var() 전개 대조 **diff 0**, 미정의 토큰 0. `node --check` JS 21파일 실패 0, `pytest tests -q` **163 passed**, brace 559/559·189/189·72/72, CRLF 단일.
  - 캐시 v87(31참조, v86 잔여 0)·sw `shell-v26`. 잔여 raw px는 `themes.css`(테마 정의 원본 151)와 `recommend.css`의 `env()` 폴백 2건·`.sr-only` `-1px` 1건뿐.
- 2026-12-14 13:41 KST — 요청 반영 (v21). 테마 6종 추가 — 총 12종.
  - `(v21)` `themes.css` 신규 `[data-theme]` 6블록: `nord`(북유럽 블루그레이)·`dracula`(바이올렛 나이트)·`gruvbox`(레트로 웜)·`ocean`(딥 씨 블루)·`sakura`(벚꽃 핑크·라이트)·`solarized`(솔라라이즈드 라이트). 기존 6블록은 1줄도 변경 없음(diff 684줄 전부 추가).
  - 신규 블록은 기존 테마 변수 union **104개 전부**를 명시 정의(폴백 의존 0). dark는 26개만 덮어쓰고 style.css `:root`에 의존하는 구조인데, 신규 테마는 이를 따르지 않아 하위 변수 누락 시 일부 컴포넌트만 다크 기본색으로 남는 사고를 원천 차단한다.
  - `theme.js` `THEMES`에 6항목(id/label/short/metaColor/swatch) 추가 → 설정 셀렉트·스와치 칩·`theme-color` 메타 자동 반영(HTML 수정 불필요, 스와치는 `flex-wrap`이라 12개도 줄바꿈).
  - 검증: ① 변수 집합 대조 — CSS 12블록 ↔ JS 12 id 일치·중복 0, 신규 6블록 각 104/104 선언·중복 0·`#hex`/괄호 형식 오류 0. ② 명암비(WCAG) — 신규 6종 전부 본문 4.5:1·muted 3:1·액센트 위 텍스트 4.5:1 통과(최저 sakura 액센트 4.60, solarized 5.44). ③ `node --check` JS 21파일 실패 0. ④ `pytest tests -q` **163 passed**. ⑤ brace 559/559·189/189·14/14·72/72, CRLF 단일.
  - 캐시 v88(3페이지 31참조, v87 잔여 0)·sw `shell-v27`. 17363·`data/` 미접속, 서버 재시작 없음.
## 점검이력 (7h)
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
