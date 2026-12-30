# LAFhvst

<a id="english"></a>
**English** | [한국어](#korean)

---

## English

A local backup & listing management tool for personal collectors with peer gap-recovery (Peer Sync),
built on FastAPI + pywebview. It uses
[gallery-dl](https://github.com/mikf/gallery-dl) as a backend to periodically collect media from
multiple sites, and manages the folder/source tree, profiles, scheduler, watcher, logs, and
alternate-path sync from a single local web UI.

### Supported Sites

- **Official Core 4 + DCInside**: `twitter`, `pixiv`, `bluesky`, `e621`, and `dcinside`
- **Other sites**: best-effort pass-through via `gallery-dl`

### Features

- **Source / Folder management**: manage site+key sources and the folders that group them in a tree
- **Bulk listing import**: add multiple sources at once from a URL list, browser bookmarks HTML, or
  a listing bundle JSON with preview and deduplication
- **Privacy-safe listing bundles (`lafhvst-list-v1.json`)**: export and import folder/source lists
  without credentials, cookies, tokens, local absolute paths, config, private memos, or error logs
- **Canonical source identity & immutable folders**: consistent source keys (including numeric IDs
  and domain aliases) and stable folder naming for seamless Peer Sync matching
- **First-run onboarding checklist**: dismissible 4-step checklist on the Home screen when the
  database is empty (save folder check, optional Core profile login, bulk add, first run)
- **Scheduler**: periodic runs, cycles, relearn-based upload-cycle estimation
- **Profiles & execution randomization**: per-site login sessions (Playwright persistent context),
  profile groups, and global/per-profile/group cycle jitter and inter-run delay
- **Watcher**: periodically refreshes site sessions and collects events
- **Reactive Rules**: keyword-pattern based auto-classification rules
- **Alternate paths (alt/cmb)**: sync original folders via hardlink/copy, flat merge, prune
- **Friends**: invite-link friendship between two instances, presence sharing, per-friend
  permissions, mutual gap fill and "collect now" requests
- **Peer sync**: two instances that archived the same source compare manifests and transfer the
  missing files to each other (both directions, sha1-verified)
- **Log / error analysis**: collect, classify, and track resolution of gallery-dl error logs
- **Explorer**: server file browsing, batch move/edit/delete/run, thumbnails
- **Remote control (QR pairing)**: control the server from a phone through a self-hosted relay
  (`relay/`) — no port forwarding; device tokens, scoped permissions, revocable devices
- **HVST migration**: the old `hvst.db` → `lafhvst.db` tool lives in a separate repo
  [mmoisall/LAF](https://github.com/mmoisall/LAF)

### Requirements

- Windows (pywebview desktop window), Python 3.11+
- Dependencies: see `requirements.txt` (FastAPI, uvicorn, pywebview, SQLAlchemy, APScheduler,
  gallery-dl, playwright, Pillow, segno, websockets)

### Install

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

### Run

```bash
python main.py            # desktop window + local server (default port 17363)
python main.py --serve    # server only, no window (or LAF_NO_GUI=1)
```

On start, the local (`http://127.0.0.1:17363`) and same-network addresses are printed to the console.

### Remote access (QR pairing)

Control the running server from a phone without port forwarding. The PC opens an **outbound**
WebSocket to your own relay (`relay/`), so the phone reaches the app at a stable public URL.

1. Deploy the relay: see [`relay/README.md`](relay/README.md) (VPS + domain + Caddy TLS).
2. Settings → **원격 접속 (QR 페어링)**: enter the relay address, press **원격 접속 켜기**.
3. Scan the QR (or send the pairing link) on the phone. `/pair.html` claims a one-time token and
   stores the device token in `localStorage`.

Behaviour:

- Every non-loopback request (LAN **and** relay) requires a paired device token. The desktop window
  (loopback) is unaffected.
- Destructive actions (delete / move / reset / log clear) are refused for remote devices unless
  **원격 파괴적 작업 허용** is enabled.
- `reveal` (open Explorer) and profile login launch are desktop-only.
- Remote clients receive the 400px thumbnail path only (`THUMBNAIL_MAX_PX`).
- Pairing tokens are single-use, expire after 5 minutes, and rotate after each successful pairing.
  While remote access stays on, an expired link is reissued the next time the panel refreshes, so the
  settings card never gets stuck on "expired". The device list, per-device revoke and
  **기기 모두 회수** (revoke every device at once) live in the same settings card.
- `원격 접속 끄기` stops the relay connection immediately (the public URL becomes unavailable).
- **Stop a running collection** from the phone: the home *Live queue* widget and the DB source row show
  a `■` button while a source is running (`POST /api/sources/{id}/stop`). Cancelling does not count as
  a failure and leaves only an INFO log.
- **Install as an app (PWA)**: over the relay (https) the browser offers "Add to Home screen" —
  manifest, icons and a service worker are served by the app itself. The service worker caches the
  shell and 400px thumbnails only; API JSON is never cached. It does not register over plain-http LAN.
- **Live updates (SSE)**: `GET /api/events` pushes dashboard changes and watcher events over one
  connection; the home screen skips its 4s polling while the stream is connected and falls back to
  polling when it drops. Watcher events carry an SSE `id`, so a reconnect continues from
  `Last-Event-ID` (no duplicated or lost events). A revoked device token stops the stream and
  returns to the pairing screen.
- **Notifications (webhook)**: Settings → **알림 (웹훅)** — set a URL (ntfy / Discord / Slack /
  Telegram or a plain JSON/text endpoint), choose the body format, and toggle success/failure
  alerts. **테스트 전송** sends one immediately. Duplicate alerts are throttled per
  source+kind (`notifyMinIntervalSec`); cancelled runs never notify.
- **End-to-end encryption (E2E)**: the relay (and anything terminating TLS in front of it) only
  forwards opaque envelopes — request paths, headers and the device token live inside an
  AES-256-GCM payload. Keys are negotiated per device (ECDH P-256 + HKDF-SHA256) during pairing, and
  the app's public key travels in the QR/pairing link. Replayed envelopes are rejected.
  While E2E is active the phone polls instead of using SSE (an envelope is a single round trip).
  Requires `cryptography` on the PC; if it is missing the app still runs with plaintext (v1) pairing.
- Protocol contract: [`relay/protocol.md`](relay/protocol.md) (v1 frames + §9 E2E v2). Design notes:
  [`docs/remote-access-plan.md`](docs/remote-access-plan.md).
- Integration testing (relay + agent + phone end-to-end): [`tests/integration/README.md`](tests/integration/README.md)
  — `python tests/integration/local_relay.py` and `node tests/integration/phone_webcrypto.js`.

### EXE (Releases)

Download `LAFhvst-<version>-win64.zip` from
[Releases](https://github.com/mmoisall/LAFhvst/releases), unzip and run. Data (`lafhvst.db`,
`data/`, `log/`) is created next to the exe, so you can move/back up the whole folder.

| Executable | Description |
| --- | --- |
| `LAFhvst.exe` | Desktop window (GUI). Tray support |
| `LAFhvst-server.exe` | Windowless server (console). Shows banner/logs, exit with `Ctrl+C` |
| `gallery-dl.exe` | Bundled gallery-dl (used automatically) |

- Server port: `--port 17363` or the `LAF_PORT` env var
- Requirements: Windows 10/11, WebView2 runtime (preinstalled)
- Profile login / watcher: system Chrome or Edge
- Pixiv ugoira (webm) conversion: system ffmpeg (only that step is skipped if missing)

#### Tray / Server mode

- Window **X (close)** → hides to tray instead of quitting; the server keeps running
- Home top-right **"Server mode"** button → same (hide to tray)
- Tray icon **right-click** → `Open` / `Server address` / `Quit`
- Fully quit via the tray menu **Quit**
- Settings → "Close to tray (keep server)" toggles this behavior (off = X quits)

Build from source:

```powershell
./build.ps1 -Version 0.1.2
# output: dist/LAFhvst-0.1.2-win64.zip
```

### Updates

On startup the app checks GitHub Releases for a new version. See **Settings → Updates**:

- **Check for updates on start** (on by default)
- **Auto update (download & install)**: automatically download, install, and restart
  (packaged exe only)
- **Check now** button

When a new version exists, a banner appears on the Home screen and can be applied with
**Install update**. The update quits the app, replaces files, and restarts; data (`data/`,
`lafhvst.db`, `log/`) is preserved. When running from source, only the check works and install is
disabled.

Release notes are composed by the release workflow from [`docs/release-notes.md`](docs/release-notes.md)
(curated highlights + breaking-change/migration notes) followed by the commit list since the previous
tag. **Update `docs/release-notes.md` before pushing a `v*` tag** — auto-generated notes alone miss
migration steps. Tag format: `v0.2.0` (the workflow passes the version to `build.ps1`).

### Data & settings

Created automatically on first run.

| Path | Description |
| --- | --- |
| `lafhvst.db` | SQLite database (accounts / profiles / sources / logs) |
| `data/gallery-dl.conf` | App-specific gallery-dl config (seeded from global config, secrets stripped) |
| `data/profiles/` | Playwright login profiles (contains cookies/sessions) |
| `data/watcher/` | Per-site session watch directory |
| `data/thumbnails/` | Thumbnail cache |
| `log/` | gallery-dl logs |

Copy `gallery-dl.conf.example` to `data/gallery-dl.conf` to preset per-site directory/filename
rules. It is auto-created on first run even if you don't copy it.

> `data/`, `log/`, `*.db*`, and downloaded media are excluded via `.gitignore`. They contain
> credentials (cookies/sessions) — never commit them.

### Friends (invite link · presence · mutual gap fill)

Connect to another LAFhvst user like a game friend list. There is no central server: the two
instances talk to each other directly.

1. **Node A** → **Friend** tab: set the node name and **my address** (the address the other side
   can reach — LAN IP, Tailscale, DDNS; leave empty to auto-detect), then **초대 링크 만들기**.
   Copy the link (or the code) and send it to your friend.
2. **Friend**: open the link (their own app; the payload rides in the URL fragment) or paste the
   code into **초대 코드로 요청 보내기** → a friend request is sent to A.
3. **Node A** → **요청** card → **수락**. Both sides become friends and exchange tokens
   automatically (no manual address/token entry).
4. Afterwards you get, per friend: presence badge (online / offline / 상태 비공개), their source
   count and **소스 보기**, **공백 미리보기** (what each side is missing, per source),
   **동기화** (fills both directions), **자료 요청** (ask them to collect a source or URL right now,
   on their machine, into their archive) and **삭제** (unfriend; the other side is notified).

Per-friend permissions — what you expose to that friend:

| Permission | Effect |
| --- | --- |
| 접속 상태 공유 (`share_status`) | online status, running jobs, source count |
| 소스 현황 공유 (`share_sources`) | source list + manifests (enables gap comparison) |
| 자료 내려주기 (`share_files`) | let them download files from your archive |
| 자료 받기 (`allow_upload`) | let them push files into your archive |
| 수집 요청 허용 (`allow_requests`) | let them ask you to collect a source/URL now |

- Tokens are per friend ("my token" for them, "their token" for you), so deleting a friend revokes
  access immediately. Invite links are single-use and expire (default 24h).
- Every received file is re-indexed (recommendation page) and, if configured, alt paths are
  re-synced. Transfers carry a sha1 header and are verified before an atomic rename.
- Security: friend/peer requests are authenticated by those tokens; the configuration and sync
  APIs (`/api/friends*`, `/api/peer/config`, `/api/peer/sync`, …) are **loopback-only**, so manage
  friends from the machine running the app.
- The **고급 · 수동 피어 등록** section inside the same page is the old manual address+token form.

### Peer sync (fill gaps between two instances)

Two LAFhvst instances that archived the **same source** (`site` + `key`) can compare their archives
and transfer the files each side is missing — in both directions, from one action.

Open the **Peer** tab on node A:

1. **내 노드 (My node)** — set the node name, then **재생성** to mint a peer API token (the peer API
   is disabled while the token is empty). Copy the token and the LAN address shown there.
2. On node B do the same (it needs its own token).
3. **피어 목록** on A: add `name` = B, `address` = `http://<B-ip>:17363`, `token` = B's token, then
   **저장**. Register A on B the same way.
4. **테스트** verifies the connection, **미리보기** shows the plan (pull/push/conflict counts per
   source) without transferring anything, **동기화** performs the actual bidirectional sync.
   **전체 동기화** runs all enabled peers.
5. **옵션**: sha1 verification (on by default), *remote wins on conflict*, interval-based auto sync,
   and alt-path resync after receiving files.

How it works / limits:

- Files are matched per source by **relative path + size** (media plus the matching
  `.metadata/<rel>.json`). Sources are matched by `site`+`key`, so folder names, root folders and
  display names may differ between the two machines — but both must use the same gallery-dl
  filename/directory templates, otherwise paths will not line up.
- Same path + same size is assumed identical; a same-size-but-different-content file is not
  detected. Different size at the same path is reported as a **conflict** and skipped unless
  *remote wins on conflict* is enabled.
- Every transfer carries a sha1 header that the receiver verifies before an atomic rename, so
  interrupted transfers never leave partial files (`.part` leftovers are cleaned up).
- Received media/metadata is re-indexed immediately (recommendation page) and, if author
  configured, alt paths are re-synced.
- The peer API (`/api/peer/*`) requires the shared token; the configuration/sync APIs are
  loopback-only, so configure peers from the machine running the app. The transfer is always
  initiated by the node you press **동기화** on, so only that node needs to reach the other
  (works over LAN, Tailscale, or a port forward; Windows Firewall may need to allow the port).

### 휴지통 (삭제 백업)

소스·폴더·프로파일·로그를 삭제하기 전에 `data/trash/`에 JSON 백업을 남긴다. 폴더 삭제는 하위 폴더/소스/로그까지 함께 백업하며, 실패하면 삭제를 중단한다.

- 설정 → **휴지통 (삭제 백업)**에서 최근 백업 목록을 보고 **복원** 또는 **영구 삭제**할 수 있다.
- 보관: 최근 30일 / 최대 100개. 복원은 새 ID로 행을 다시 만들며, 참조 대상(폴더/프로파일)이 없으면 해당 참조는 비운다.
- 파일 자체는 삭제 API가 건드리지 않으므로 백업 대상은 DB 행이다. `alt-prune`처럼 실제 파일을 지우는 별도 작업은 이 백업에 포함되지 않는다.

### Recommendations (추천 페이지)

`/recommend` 에서 수집 인덱스를 기반으로 발견물을 랭킹한다. 기준은 반응(좋아요/조회)
백분위, 상승 속도, 소스 내 순위, 업로더 희소도, 오랜 공백 후 복귀 점수를 합성한 종합
점수이며, 개별 게시물에 점수 내역이 함께 표시된다.

- 상단 히어로 갤러리 개수는 직접 조절할 수 있고 설정에 저장된다.
- **컬렉션** 섹션이 폴더별·`#테마` 태그별로 게시물을 묶어 보여준다.
- 희소 업로더(작품 수가 적은 업로더) 배지가 상단에 표시된다.
- 인덱스는 수집/새로고침 시 자동 갱신되며 `POST /api/recommendations/refresh` 로 수동 재구축할 수 있다.

### Legacy HVST migration (separate repo)

The tool that migrates the legacy HVST (`LAFhvst old`) `hvst.db` to the current `lafhvst.db` is
maintained in a separate repository **mmoisall/LAF**.

- Repo: https://github.com/mmoisall/LAF (`hvst_import/`)
- Usage: `python import_hvst.py --lafhvst "<path to LAFhvst>" --db "<path to hvst.db>" --apply`

### Directory structure

```
LAFhvst/
├─ main.py            # entry point (server thread + pywebview window)
├─ server.py          # FastAPI app and REST API
├─ scheduler.py       # APScheduler-based scheduling
├─ requirements.txt
├─ core/              # domain logic
│  ├─ models.py       # SQLAlchemy models
│  ├─ database.py     # engine / session / migrations
│  ├─ gdl_executor.py # gallery-dl execution/config
│  ├─ browser_manager.py / browser_watcher.py
│  ├─ alt_paths.py    # alternate-path sync
│  ├─ peer_sync.py    # peer sync: two-instance archive gap fill
│  ├─ friends.py      # friends: invite link, presence, per-friend permissions
│  ├─ app_control.py  # GUI tray / window & server lifecycle
│  ├─ updater.py      # GitHub Releases update check/apply
│  ├─ version.py      # app version
│  ├─ kde.py, sites.py, site_url.py, utils.py, error_logger.py
├─ frontend/          # static web UI (HTML/CSS/JS)
├─ assets/            # icons (icon.png, LAFhvst.ico)
├─ packaging/         # PyInstaller spec / icon generation
└─ build.ps1          # EXE build script
```

> The legacy HVST migration tool lives in a separate repo
> [mmoisall/LAF](https://github.com/mmoisall/LAF).

### License

[MIT](LICENSE) © 2026 mmoisall

---

<a id="korean"></a>
[English](#english) | **한국어**

## 한국어

개인 수집가를 위한 로컬 백업·리스팅 관리 및 지인 간 결손 복구(Peer Sync) 도구 (FastAPI + pywebview).
[gallery-dl](https://github.com/mikf/gallery-dl)을
백엔드로 사용해 여러 사이트의 미디어를 주기적으로 수집하고, 폴더/소스 트리, 프로필, 스케줄러,
감시(watcher), 로그, 대체경로 동기화를 하나의 로컬 웹 UI에서 관리한다.

### 지원 사이트

- **공식 지원 (Core 4 + DCInside)**: `twitter`, `pixiv`, `bluesky`, `e621`, `dcinside`
- **그 외 사이트**: `gallery-dl` 기본 통과(best-effort)

### 주요 기능

- **소스/폴더 관리**: 사이트·키 기반 소스와 이를 묶는 폴더를 트리로 관리
- **일괄 리스팅 임포트**: URL 목록·브라우저 북마크 HTML·리스트 번들 JSON을 미리보기·중복 제거와 함께 일괄 등록
- **프라이버시 안전 리스트 번들 (`lafhvst-list-v1.json`)**: 자격증명·쿠키·토큰·로컬 절대경로·설정·비공개 메모·오류 로그를 제외한 폴더/소스 목록 내보내기·가져오기
- **정규 소스 식별자 및 불변 폴더 정책**: 숫자 ID·도메인 별칭까지 정규화하고 표시명 변경 시 폴더 분리를 방지해 Peer Sync 매칭 일관성 유지
- **첫 실행 10분 온보딩 체크리스트**: 빈 DB 상태에서 홈 상단에 닫기 가능한 4단계 안내 카드 표시(저장 폴더 확인 · Core 프로파일 로그인(선택) · 일괄 추가 · 첫 수집 실행)
- **스케줄러**: 주기 실행, 사이클, 재학습(relearn) 기반 업로드 주기 추정
- **프로필 및 실행 랜덤화**: 사이트별 로그인 세션(Playwright persistent context), 프로필 그룹, 전역 기본값 및 프로필/그룹별 주기 지터·실행 간 지연
- **Watcher**: 사이트 세션을 주기적으로 새로고침하며 이벤트 수집
- **Reactive Rules**: 키워드 패턴 기반 자동 분류 규칙
- **대체경로(alt/cmb)**: 원본 폴더를 하드링크/복사로 동기화, 평탄 병합, prune
- **친구(friend)**: 초대 링크로 두 인스턴스를 친구로 연결, 접속 상태 공유, 친구별 권한,
  상호 공백 채우기·수집 요청
- **피어 동기화(peer)**: 같은 소스를 아카이빙한 두 인스턴스가 매니페스트를 비교해 서로 없는
  파일을 양방향으로 전송(sha1 검증)
- **로그/오류 분석**: gallery-dl 오류 로그 수집·분류·해결 상태 관리
- **탐색기(Explorer)**: 서버 파일 탐색, 배치 이동/편집/삭제/실행, 썸네일
- **HVST 이관**: 구형 `hvst.db` → `lafhvst.db` 이관 도구는 별도 저장소 [mmoisall/LAF](https://github.com/mmoisall/LAF) 참고

### 요구 사항

- Windows (pywebview 기반 데스크톱 창), Python 3.11+
- 의존성: `requirements.txt` 참고 (FastAPI, uvicorn, pywebview, SQLAlchemy, APScheduler, gallery-dl, playwright, Pillow)

### 설치

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

### 실행

```bash
python main.py            # 데스크톱 창 + 로컬 서버 (기본 포트 17363)
python main.py --serve    # 창 없이 서버만 실행 (또는 LAF_NO_GUI=1)
```

실행하면 로컬(`http://127.0.0.1:17363`) 및 동일 네트워크 주소가 콘솔에 표시된다.

### 원격 접속 (QR 페어링)

포트포워딩 없이 휴대폰에서 실행 중인 서버를 제어한다. PC가 **아웃바운드** WebSocket으로 자체
릴레이(`relay/`)에 연결하므로, 폰은 고정된 공개 주소로 앱에 도달한다.

1. 릴레이 배포: [`relay/README.md`](relay/README.md) 참고 (VPS + 도메인 + Caddy TLS).
2. 설정 → **원격 접속 (QR 페어링)**: 릴레이 주소를 넣고 **원격 접속 켜기**.
3. 폰으로 QR 스캔(또는 페어링 링크 전달) → `/pair.html` 이 1회용 토큰을 소비하고 기기 토큰을
   `localStorage` 에 저장한다.

동작 규칙:

- loopback 이 아닌 모든 요청(같은 네트워크 **및** 릴레이)은 페어링된 기기 토큰이 필요하다.
  데스크톱 창(loopback)은 영향받지 않는다.
- 파괴적 작업(삭제/이동/초기화/로그 비우기)은 **원격 파괴적 작업 허용**을 켜지 않으면 원격
  기기에서 거부된다.
- `reveal`(탐색기 열기), 프로파일 로그인 실행은 데스크톱 전용이다.
- 원격 클라이언트에는 400px 축소본 경로만 제공된다 (`THUMBNAIL_MAX_PX`).
- 페어링 토큰은 1회용·5분 만료이며 기기 등록 성공 시 자동 회전한다. 원격 접속이 켜져 있는 동안
  링크가 만료되면 설정 화면을 다시 조회할 때 자동으로 재발급되어, 카드가 "만료됨" 에서 멈추지
  않는다. 기기 목록·기기별 회수·**기기 모두 회수** 버튼은 같은 설정 카드에 있다.
- **원격 접속 끄기**는 릴레이 연결을 즉시 종료한다(공개 주소 사용 불가).
- **실행 중 수집 정지**: 폰에서 홈 *작업 큐* 위젯과 DB 소스 행에 `■` 버튼이 표시된다
  (`POST /api/sources/{id}/stop`). 취소는 실패로 기록되지 않고 INFO 로그만 남는다.
- **앱처럼 설치(PWA)**: 릴레이(https)로 접속하면 브라우저가 "홈 화면에 추가"를 제공한다.
  매니페스트·아이콘·서비스 워커를 앱이 직접 서빙한다. 서비스 워커는 셸과 400px 썸네일만
  캐시하고 API JSON 은 캐시하지 않는다. 평문 http(LAN) 접속에서는 등록되지 않는다.
- **실시간 갱신(SSE)**: `GET /api/events` 가 대시보드 변화와 감시 이벤트를 한 연결로 밀어준다.
  연결 중에는 홈 화면의 4초 폴링을 건너뛰고, 끊기면 폴링으로 자동 복귀한다. 감시 이벤트에는
  `id` 가 붙어 재연결 시 `Last-Event-ID` 로 이어받으므로 같은 이벤트가 두 번 오거나 유실되지
  않는다. 기기가 회수되면 스트림을 멈추고 페어링 화면으로 돌아간다.
- **알림(웹훅)**: 설정 → **알림 (웹훅)** 에서 URL(ntfy / Discord / Slack / Telegram 또는 일반
  JSON·텍스트 엔드포인트)과 본문 형식, 완료/실패 알림 여부를 지정한다. **테스트 전송**으로 즉시
  확인할 수 있다. 같은 소스·같은 종류의 알림은 `notifyMinIntervalSec` 로 억제하고, 취소된
  실행은 알림을 보내지 않는다.
- **종단간 암호화(E2E)**: 릴레이(와 그 앞단의 TLS 종단)는 **불투명한 봉투**만 중계한다 — 요청 경로·
  헤더·기기 토큰이 모두 AES-256-GCM 암호문 안에 있다. 키는 페어링 시 기기별로 합의하며
  (ECDH P-256 + HKDF-SHA256), 앱 공개키는 QR/페어링 링크로 전달된다. 재전송된 봉투는 거부된다.
  E2E 사용 중에는 폰이 SSE 대신 폴링한다(봉투는 단일 왕복이므로). PC 에 `cryptography` 가
  필요하며, 없으면 평문(v1) 페어링으로 동작한다.
- 프로토콜 계약: [`relay/protocol.md`](relay/protocol.md) (v1 프레임 + §9 E2E v2) · 설계 기록:
  [`docs/remote-access-plan.md`](docs/remote-access-plan.md).
- 연동 테스트(릴레이+에이전트+폰 전체 경로): [`tests/integration/README.md`](tests/integration/README.md)
  — `python tests/integration/local_relay.py`, `node tests/integration/phone_webcrypto.js`.

### EXE (Releases)

[Releases](https://github.com/mmoisall/LAFhvst/releases)에서 `LAFhvst-<버전>-win64.zip`을 받아
압축을 풀고 실행한다. 데이터(`lafhvst.db`, `data/`, `log/`)는 exe 옆에 생성되므로 폴더째로
이동/백업할 수 있다.

| 실행 파일 | 설명 |
| --- | --- |
| `LAFhvst.exe` | 데스크톱 창(GUI). 트레이 상주 지원 |
| `LAFhvst-server.exe` | 창 없는 서버(콘솔). 배너/로그 표시, `Ctrl+C` 종료 |
| `gallery-dl.exe` | 내장 gallery-dl (자동 사용) |

- 서버 포트: `--port 17363` 또는 `LAF_PORT` 환경변수
- 요구 환경: Windows 10/11, WebView2 런타임(기본 탑재)
- 프로필 로그인/감시 기능: 시스템 Chrome 또는 Edge 필요
- 픽시브 ugoira(webm) 변환: 시스템 ffmpeg 필요(없으면 해당 변환만 생략)

#### 트레이 · 서버 모드

- 창의 **X(닫기)** → 앱 종료 대신 **트레이로 숨김**, 서버는 계속 실행
- 홈 화면 우상단 **"서버 모드"** 버튼 → 동일하게 트레이로 숨김
- 트레이 아이콘 **우클릭** → `열기` / `서버 주소` / `종료`
- 완전 종료는 트레이 메뉴의 **종료**
- 설정 → "창 닫으면 트레이로 (서버 유지)" 로 동작 on/off (끄면 X 시 종료)

소스에서 직접 빌드:

```powershell
./build.ps1 -Version 0.1.2
# 산출물: dist/LAFhvst-0.1.2-win64.zip
```

### 업데이트

앱 시작 시 GitHub Releases에서 새 버전을 확인한다. 자세한 동작은 **설정 → 업데이트**:

- **시작 시 업데이트 확인** (기본 on)
- **자동 업데이트 (다운로드·설치)**: 새 버전이 있으면 자동 다운로드·설치 후 재시작 (패키징 exe 전용)
- **지금 확인** 버튼

새 버전이 있으면 홈 화면에 배너가 표시되고 **업데이트 설치**로 즉시 적용할 수 있다.
업데이트는 앱을 종료한 뒤 파일을 교체하고 재시작하며, 데이터(`data/`, `lafhvst.db`, `log/`)는
보존된다. 소스 실행에서는 확인만 되고 설치는 비활성화된다.

릴리스 노트는 릴리스 워크플로가 [`docs/release-notes.md`](docs/release-notes.md)(사람이 관리하는
하이라이트 + 호환성 변화/마이그레이션 안내)와 직전 태그 이후 커밋 목록을 합쳐 만든다.
**`v*` 태그를 푸시하기 전에 `docs/release-notes.md` 를 갱신**해야 한다 — 자동 생성 노트만으로는
마이그레이션 단계가 누락된다. 태그 형식: `v0.2.0`(워크플로가 버전을 `build.ps1` 에 전달).

### 데이터 및 설정

최초 실행 시 아래가 자동 생성된다.

| 경로 | 설명 |
| --- | --- |
| `lafhvst.db` | SQLite 데이터베이스 (계정/프로필/소스/로그) |
| `data/gallery-dl.conf` | 앱 전용 gallery-dl 설정 (전역 설정을 시크릿 제거 후 seed) |
| `data/profiles/` | Playwright 로그인 프로필 (쿠키/세션 포함) |
| `data/watcher/` | 사이트별 세션 감시용 디렉터리 |
| `data/thumbnails/` | 썸네일 캐시 |
| `log/` | gallery-dl 로그 |

`gallery-dl.conf.example`를 `data/gallery-dl.conf`로 복사하면 사이트별 저장 폴더/파일명 규칙을
미리 지정할 수 있다. 복사하지 않아도 최초 실행 시 자동 생성된다.

> `data/`, `log/`, `*.db*`, 다운로드 결과물은 `.gitignore`로 제외된다. 쿠키·세션 등 자격증명이
> 포함되므로 절대 커밋하지 않는다.

### 친구 (초대 링크 · 상태 공유 · 상호 공백 채우기)

게임 친구 목록처럼 다른 LAFhvst 사용자와 연결한다. 중앙 서버는 없고 두 인스턴스가 직접 통신한다.

1. **노드 A** → **Friend** 탭: 노드 이름과 **내 주소**(상대가 접속할 주소 — LAN IP, Tailscale,
   DDNS. 비우면 자동 추정)를 설정하고 **초대 링크 만들기**. 링크(또는 코드)를 복사해 친구에게
   전달한다.
2. **친구**: 링크를 열거나(자기 앱에서. 페이로드는 URL 프래그먼트에 실린다) **초대 코드로 요청
   보내기**에 코드를 붙여넣는다 → A에게 친구 요청이 전송된다.
3. **노드 A** → **요청** 카드 → **수락**. 양쪽이 자동으로 친구가 되고 토큰을 교환한다(주소/토큰을
   직접 입력하지 않는다).
4. 이후 친구별로: 접속 상태 배지(온라인/오프라인/상태 비공개), 상대 소스 수와 **소스 보기**,
   **공백 미리보기**(소스별로 서로 없는 파일), **동기화**(양방향 채우기), **자료 요청**(상대에게
   지금 이 소스/URL을 수집해 달라고 요청 — 상대 PC에서 실행되어 상대 아카이브에 저장),
   **삭제**(친구 해제, 상대에게도 통보).

친구별 권한 — 내가 그 친구에게 공개/허용하는 범위:

| 권한 | 효과 |
| --- | --- |
| 접속 상태 공유 (`share_status`) | 접속 상태·진행 중 작업·소스 수 공유 |
| 소스 현황 공유 (`share_sources`) | 소스 목록·매니페스트 공유(공백 비교 가능) |
| 자료 내려주기 (`share_files`) | 내 아카이브에서 파일 내려주기 허용 |
| 자료 받기 (`allow_upload`) | 상대가 내 아카이브로 파일 전송 허용 |
| 수집 요청 허용 (`allow_requests`) | 상대가 지금 수집해 달라고 요청 허용 |

- 토큰은 친구별로 발급된다("내 토큰"은 상대가 쓰고, "상대 토큰"은 내가 쓴다). 친구를 삭제하면
  즉시 권한이 회수된다. 초대 링크는 1회용이며 만료된다(기본 24시간).
- 수신한 파일은 즉시 재색인되고(추천 페이지), 설정되어 있으면 대체경로도 재동기화된다. 전송에는
  sha1 헤더가 붙고 수신 측 검증 후 원자적으로 교체된다.
- 보안: 친구/피어 요청은 토큰으로 인증하며, 설정·실행 API(`/api/friends*`, `/api/peer/config`,
  `/api/peer/sync` …)는 **loopback 전용**이다. 앱이 도는 PC에서 관리한다.
- 같은 페이지의 **고급 · 수동 피어 등록**은 기존 주소+토큰 직접 입력 방식이다.

### 피어 동기화 (두 인스턴스의 공백 채우기)

같은 소스(`site`+`key`)를 아카이빙한 두 LAFhvst 인스턴스가 각자의 아카이브를 비교해 서로 없는
파일을 한 번의 실행으로 양방향 전송한다.

노드 A에서 **Peer** 탭을 연다:

1. **내 노드** — 노드 이름을 정하고 **재생성**으로 피어 API 토큰을 만든다(토큰이 비어 있으면
   피어 API는 비활성). 토큰과 표시된 LAN 주소를 복사한다.
2. 노드 B에서도 동일하게 자기 토큰을 만든다.
3. A의 **피어 목록**에 `이름`=B, `주소`=`http://<B-주소>:17363`, `토큰`=B의 토큰을 넣고 **저장**.
   B에도 A를 같은 방식으로 등록한다.
4. **테스트**는 연결 확인, **미리보기**는 전송 없이 계획(당김/밀어줌/충돌 건수)만 계산,
   **동기화**는 실제 양방향 전송을 수행한다. **전체 동기화**는 활성 피어 전체를 실행한다.
5. **옵션**: sha1 무결성 검증(기본 on), 충돌 처리(건너뛰기/원격 우선/로컬 우선),
   상대에게만 있는 소스도 내 목록에 만들기, 주기 자동 동기화, 수신 후 대체경로 재동기화.

동작 방식 / 제약:

- 파일은 소스별 **상대경로 + 크기**로 매칭한다(미디어 + 대응하는 `.metadata/<rel>.json`).
  소스는 `site`+`key` 로 매칭하므로 루트 폴더·표시 이름·저장 폴더명이 서로 달라도 된다. 단,
  두 인스턴스가 **같은 gallery-dl 파일명/디렉터리 템플릿**을 써야 경로가 일치한다.
- 경로와 크기가 같으면 동일 파일로 본다. 단, `.metadata/*.json` 은 1MB 이하일 때 내용 sha1 까지
  비교해 태그·메모만 고친 파일도 잡는다. 같은 경로의 내용이 다르면 **충돌**이고, 처리 방식은
  옵션에서 고른다: 건너뛰기(기본) / 원격 우선 / 로컬 우선. 로컬 우선은 상대가 "자료 받기"를
  허용해야 한다.
- 옵션 **상대에게만 있는 소스도 만들기**를 켜면, 상대에게만 있는 소스를 내 목록에 새로 만들고
  전체 아카이브를 받아온다(상대가 "소스 현황 공유"와 "자료 내려주기"를 허용해야 함). 미리보기는
  만들어질 소스와 받을 파일 수·용량만 보여주고 아무것도 만들지 않는다.
- 모든 전송은 sha1 헤더를 함께 보내고 수신 측이 검증한 뒤 원자적으로 교체하므로 중단되어도
  부분 파일이 남지 않는다(`.part` 잔여물 정리).
- 수신한 미디어/메타데이터는 즉시 재색인되고(추천 페이지), 설정되어 있으면 대체경로도 재동기화한다.
- 피어 API(`/api/peer/*`)는 공유 토큰이 필요하고, 설정/실행 API는 loopback 전용이므로 앱이 도는
  PC에서 설정한다. 전송은 항상 **동기화**를 누른 쪽이 시작하므로 그 노드만 상대에 접속할 수 있으면
  된다(같은 LAN, Tailscale, 포트포워딩 모두 가능. Windows 방화벽에서 포트 허용이 필요할 수 있음).

### 휴지통 (삭제 백업)

소스·폴더·프로파일·로그를 삭제하기 전에 `data/trash/`에 JSON 백업을 남긴다. 폴더 삭제는
하위 폴더/소스/로그까지 함께 백업하며, 백업에 실패하면 삭제를 중단한다.

- 설정 → **휴지통 (삭제 백업)**에서 최근 백업 목록을 보고 **복원** 또는 **영구 삭제**할 수 있다.
- 보관 기준은 최근 30일 / 최대 100개이고, 복원은 새 ID로 행을 다시 만든다.
- 백업 대상은 DB 행이다(파일 자체는 삭제 API가 건드리지 않는다).

### 추천 페이지

`/recommend` 에서 수집 인덱스 기반으로 발견물을 랭킹한다. 종합 점수는 반응 백분위·상승
속도·소스 내 순위·업로더 희소도·장기 공백 후 복귀를 합성하며, 게시물별 점수 내역이 함께
표시된다.

- 히어로 갤러리 개수는 조절할 수 있고 설정에 저장된다.
- **컬렉션** 섹션이 폴더별·`#테마` 태그별로 게시물을 묶는다.
- 수집/새로고침 시 인덱스가 자동 갱신되며 `POST /api/recommendations/refresh`로 재구축할 수 있다.

### 구형 HVST 이관 (별도 저장소)

구형 HVST(=`LAFhvst old`)의 `hvst.db` 를 현재 `lafhvst.db` 로 이관하는 도구는
별도 저장소 **mmoisall/LAF** 에서 관리한다.

- 저장소: https://github.com/mmoisall/LAF (`hvst_import/`)
- 사용: `python import_hvst.py --lafhvst "<LAFhvst 경로>" --db "<hvst.db 경로>" --apply`

### 디렉터리 구조

```
LAFhvst/
├─ main.py            # 진입점 (서버 스레드 + pywebview 창)
├─ server.py          # FastAPI 앱 및 REST API
├─ scheduler.py       # APScheduler 기반 스케줄링
├─ requirements.txt
├─ core/              # 도메인 로직
│  ├─ models.py       # SQLAlchemy 모델
│  ├─ database.py     # 엔진/세션/마이그레이션
│  ├─ gdl_executor.py # gallery-dl 실행/설정
│  ├─ browser_manager.py / browser_watcher.py
│  ├─ alt_paths.py    # 대체경로 동기화
│  ├─ peer_sync.py    # 피어 동기화(두 인스턴스 공백 채우기)
│  ├─ friends.py      # 친구: 초대 링크·접속 상태·친구별 권한
│  ├─ app_control.py  # GUI 트레이/창·서버 생명주기
│  ├─ updater.py      # GitHub Releases 업데이트 확인/적용
│  ├─ version.py      # 앱 버전
│  ├─ kde.py, sites.py, site_url.py, utils.py, error_logger.py
├─ frontend/          # 정적 웹 UI (HTML/CSS/JS)
├─ assets/            # 아이콘 (icon.png, LAFhvst.ico)
├─ packaging/         # PyInstaller 스펙 / 아이콘 생성
└─ build.ps1          # EXE 빌드 스크립트
```

> 구형 HVST 이관 도구는 별도 저장소 [mmoisall/LAF](https://github.com/mmoisall/LAF) 에 있습니다.

### 라이선스

[MIT](LICENSE) © 2026 mmoisall
