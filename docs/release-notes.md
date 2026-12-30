## 하이라이트 (v0.5.0)

LAFhvst v0.5.0은 개인 수집가를 위한 로컬 백업·리스팅 관리 및 지인 간 결손 복구(Peer Sync) 워크플로를 더 쉽게 시작하고 공유할 수 있도록 정리한 릴리스입니다.

### 초간편 일괄 리스팅 & 리스트 번들

- **일괄 추가 모달 (`POST /api/sources/bulk/preview`, `POST /api/sources/bulk`)**: URL 목록, 브라우저 북마크 HTML, 리스트 번들 JSON을 붙여넣거나 드롭해 미리보기·중복 스킵 후 한 번에 등록할 수 있습니다.
- **프라이버시 안전 리스트 번들 (`GET /api/lists/export`, `POST /api/lists/import`)**: `lafhvst-list-v1.json` 형식으로 폴더 트리와 소스 목록을 내보내고 가져옵니다. 프로파일·쿠키·인증 토큰·로컬 절대경로·설정·비공개 메모·오류 로그는 포함하지 않습니다.

### 정규 소스 식별자 & Peer Sync 호환성

- `core/source_identity.py`로 사이트 별칭·핸들/숫자 ID 정규화를 통합하고, 표시명 변경 시 디스크 폴더가 갈라지지 않는 불변 폴더 정책을 고정했습니다.
- `core/peer_sync.py`가 정규 식별자 기준으로 소스를 매칭하도록 보강해, 번들로 가져온 소스도 추후 Peer Sync에서 바로 이어집니다. (DB 스키마 변경 0건)

### 첫 실행 온보딩 · 공식 지원 사이트 · 실행 랜덤화

- **10분 온보딩 체크리스트**: 빈 DB 상태에서 홈 상단에 닫기 가능한 4단계 안내 카드(저장 폴더 확인 · Core 프로파일 로그인(선택) · 일괄 추가 · 첫 수집 실행)를 표시합니다.
- **공식 지원 사이트 명시**: Core 4(`twitter`, `pixiv`, `bluesky`, `e621`) + `dcinside`를 공식 지원으로 정리하고, 나머지 사이트는 `gallery-dl` 기본 통과(best-effort)로 안내합니다.
- **프로필 실행 랜덤화**: 전역 기본값과 프로필/그룹별 주기 지터·실행 간 지연을 지원해 수집 스케줄을 안정적으로 분산할 수 있습니다.

### English summary

LAFhvst v0.5.0 streamlines local backup, listing management, and peer gap-recovery (Peer Sync) for personal collectors.

- **Bulk listing import**: paste or drop URL lists, browser bookmarks HTML, or listing bundle JSON with preview and deduplication (`POST /api/sources/bulk/preview`, `POST /api/sources/bulk`).
- **Privacy-safe listing bundles (`lafhvst-list-v1.json`)**: export and import folder trees and source lists (`GET /api/lists/export`, `POST /api/lists/import`) while excluding credentials, cookies, tokens, local absolute paths, config, private memos, and error logs.
- **Canonical source identity & immutable folders**: unified canonical key normalization (`core/source_identity.py`) and stable folder naming upgraded Peer Sync matching without any DB schema changes.
- **Onboarding, supported sites & execution randomization**: added a dismissible 4-step first-run onboarding checklist on an empty DB, documented official support for Core 4 (`twitter`, `pixiv`, `bluesky`, `e621`) + `dcinside` (other sites best-effort via `gallery-dl`), and added global/per-profile/group cycle jitter and inter-run delay.

## 하이라이트 (v0.4.2)

### 감시 브라우저 기동 크래시 수정

- `launch_ephemeral_browser()`가 컨텍스트 전용 옵션(`locale`, `timezone_id`, `user_agent`)을 `BrowserType.launch()`에 직접 넘겨 `watcher crashed: BrowserType.launch() got an unexpected keyword argument 'locale'` 에러로 크래시되던 문제를 수정했습니다.
- 해당 옵션과 스텔스 초기화 스크립트를 `browser.new_context()` 단계로 옮겨 감시 브라우저가 정상 기동되도록 했습니다.

### English summary

- **Fix watcher browser crash**: moved context-only options (`locale`, `timezone_id`, `user_agent`) and the stealth init script out of `BrowserType.launch()` into `browser.new_context()`.

## 하이라이트 (v0.4.1)

### 서버 기동 타임아웃 수정

- 기동 시 `cleanup_previous_browsers()`와 `watcherAutoStart` 브라우저 기동이 포트 바인딩 전(`lifespan`)을 막아 `LAFhvst server did not start on port 17363`으로 종료되던 문제를 수정했습니다.
- 브라우저 정리·감시 기동을 백그라운드 태스크(`_startup_browser_services`)로 분리하고 `wait_for_server()` 기본 타임아웃을 30초로 늘려 서버가 빠르게 열리도록 했습니다.

### English summary

- **Fix startup timeout**: moved stale browser cleanup and `watcherAutoStart` launch into a background task so HTTP port binding is no longer blocked, and raised the default `wait_for_server()` timeout to 30s.

## 하이라이트 (v0.4.0)

### 탐색 피드 (`/browse`)

- 멀티 사이트(디시인사이드·트위터·픽시브·블루스카이·텀블러·e621 등) 게시물을 한 화면에서 훑어보는 독립 문서 `/browse`를 추가했습니다.
- 최신순·조회·추천·댓글 외에 **추천 (For You)**·**랜덤** 피드 모드, **새로 섞기**, **안 본 글만 보기**, 좋아요·북마크·숨김 피드백과 필터(`only`)를 지원합니다.
- 카드·게시판 레이아웃 전환, 무한 스크롤, 읽음 이력 기록을 포함합니다.

### 종료·소실 소스 처리 UI 개선

- 홈 빠른 처리 모달, 설정 > 종료 소스, `/confirmed` 일괄 처리 페이지의 각 행에 **소스 위치 열기**·**소스 링크 열기** 액션과 최근 수집 짤 **썸네일 미리보기**를 추가했습니다.

### 저장소 정리·감사·보안·알림 확장

- **저장소 정리(`core/storage_gc.py`, `tools/reclaim_library.py`)**: 오래된 캐시·파생물 정리 및 라이브러리 용량 회수 도구를 추가했습니다.
- **디스코드 리포트(`core/discord_report.py`)** 및 **네트워크 링크(`core/network_link.py`)**: 수집 현황 리포트 전송과 원격 링크 관리를 확장했습니다.
- **원격 소실 감사·보안**: 원격 격리 폴더를 `[RESCUED]`로 정리하고 디시인사이드 감사·수집 프로파일·E2E/미디어 인증 및 UI 성능을 보강했습니다.

### English summary

- **Browse feed (`/browse`)**: multi-site browsing page with `For You` and `Random` feed modes, shuffle, unseen filter, like/bookmark/hide feedback, board/card layout toggle, and infinite scroll.
- **Ended/missing source management**: added open-folder / open-link actions and recent thumbnail previews on ended-source rows across the home quick modal, Settings, and `/confirmed`.
- **Storage GC, Discord reports, audit & security**: added storage garbage collection (`core/storage_gc.py`, `tools/reclaim_library.py`), Discord reporting (`core/discord_report.py`), network link helpers (`core/network_link.py`), `[RESCUED]` store handling, and security/UI performance hardening.

## 하이라이트 (v0.3.1)

### 디스코드 초대 링크

- 홈 '빠른 링크' 의 디스코드 주소 기본값을 초대 링크(`https://discord.gg/atA5n2TN2P`)로 바꿨습니다.
  기존 기본값 `https://discord.com` 은 초대가 아니라 디스코드 홈으로 열렸습니다.
- 이미 실행 중인 설치본은 설정값(`discordUrl`)이 비어 있으면 새 기본값을 쓰므로, 업데이트 후
  바로 초대 링크로 연결됩니다.

### 디시 글 기록 수집 옵션

- 글 기록에서 본문·댓글·지표를 각각 수집할지 소스 설정으로 고를 수 있습니다.
- 댓글 수집에서 지정한 작성자를 배제할 수 있습니다.

## 하이라이트 (v0.3.0)

### 인기글·반응 지표 확장

- 추천 페이지의 인기글이 twitter·dcinside·instagram 외에도 **pixiv·bluesky·tumblr·e621·baraag** 지표를
  반영하게 했습니다. 사이트별 메타데이터 키(`likeCount`, `total_bookmarks`, `note_count`,
  `fav_count`, `score` dict 등)를 매핑하고, 텀블러 노트(좋아요+리블로그 합계)는 따로 세어
  `recommendWeightNote` 가중치로 조정할 수 있습니다.
- 기존 색인 71,144행을 백필해 인기글 후보가 7,127 → 8,595건으로 늘었습니다.

### 폴더 이름 단일화 (e621 · bluesky)

- 태그 보드(e621/e926)와 블루스카이는 폴더를 `사이트 - 키/핸들` 두 조각으로 통일합니다.
  소스 이름이 게시물 본문으로 바뀌어도 폴더가 갈라지지 않습니다.
- 이름 후보에서 BBCode·마크다운 링크·URL 단독 문자열을 거부하고, e621은 `tags_artist` 태그를
  이름 근거로 씁니다. 본문에서 뽑은 후보는 3회 연속 관측해야만 반영합니다.
- 갈라진 기존 폴더를 정규 폴더로 병합하는 복구 도구(`tools/repair_tag_board_names.py`,
  `tools/repair_bluesky_names.py`)를 포함합니다. 병합은 내용이 같은 파일만 지우고 충돌은
  `.dup`으로 보존해 삭제되는 파일이 없습니다.

### 원격 소실 감사 오탐 수정

- X 게시물 URL을 표시명이 아니라 핸들로 만들고(`x.com/<handle>/status/<id>`), 파일명이
  들어간 깨진 URL 행은 `unverifiable` 상태로 분리해 집계에서 뺍니다.
- 목록이 비정상적으로 짧게 와 색인 대부분이 누락으로 잡히는 패스(누락 50건 이상 + 로컬의
  50% 이상)는 신뢰 실패로 보고 결과를 폐기합니다.
- 검증 불가로 판정된 1만 6천 건을 `ignored`로 정리하고, 홈 피드는 최근 7일·소스당 한 줄로
  접어 한 소스가 피드를 독점하지 않게 했습니다.

### 추천 페이지 UX

- 라이트박스에서 **소스 편집** 버튼으로 해당 소스 설정 창을 바로 엽니다.
- **민감 포함**을 끄면 explicit 등급 게시물과 성인 전용 사이트의 등급 미상 글도 목록에서
  빠집니다.

### 디시inside 확장

- 비디오 첨부를 수집하고, 삭제된 첨부는 외부 아카이브에서 복구해 뷰어에서 재생합니다.
- 수집 조건에 개념글·회차당 추가 확인 페이지·말머리 없음·말머리별 추천 하한을 추가하고,
  조건을 메모가 아니라 키 스펙으로 관리합니다. 소스별 추가 페이지 기본값은 3입니다.
- 아카이브 동기화/번호 수집 도구와 크리덴셜 파일(`gitignored`) 기반 인증을 추가했습니다.

### 기타 UI

- 글 뷰어를 독립 문서로 분리해 하단 내비에 추가, 라이트박스는 게시물 단위로 넘기기.
- 홈에서 소스 이름을 누르면 요약 카드, 실행 중인 소스에 시계형 진행 게이지와 남은 시간 표시.
- 종료 소스 행에 부모 폴더 표시, 확인완료 소스를 휴지통처럼 독립 문서(`/confirmed`)로 열기.
- 설정에서 수집 상한·정체 상한을 바꿀 수 있고(0=무제한), 상한으로 끊긴 실행은 재시도하지
  않고 미완료로 기록합니다. 실행 기록을 시작 시점부터 남기고, 취소/실패 건의 파일 수도
  폴더 증분 대신 실제 기록으로 셉니다.

### English summary

- **Engagement metrics widened**: recommendations now rank pixiv, bluesky, tumblr, e621 and baraag
  posts too, mapping site-specific metadata keys (`likeCount`, `total_bookmarks`, `note_count`,
  `fav_count`, dict `score`). Tumblr notes (likes+reblogs combined) are counted separately with a
  `recommendWeightNote` weight. Backfilled 71k indexed rows; eligible posts 7,127 → 8,595.
- **Folder names unified for tag boards and bluesky**: `site - key/handle` two-part folders, so a
  source name change never splits folders. BBCode/markdown-link/URL-only strings are rejected as
  name candidates; e621 uses the `tags_artist` tag, and text-derived candidates need 3 consecutive
  observations. Repair tools merge split legacy folders without deleting files (conflicts kept as
  `.dup`).
- **Remote-loss audit false positives fixed**: X post URLs are built with the handle, broken
  file-name URLs become `unverifiable`, and a listing pass missing 50+ posts or 50%+ of the local
  index is discarded as untrusted. 16k unverifiable rows moved to `ignored`; the home feed shows
  the last 7 days, one line per source.
- **Recommend page UX**: a "edit source" button opens that source's settings directly from the
  lightbox; with "include sensitive" off, explicit-rated and adult-site unrated posts are hidden.
- **DCInside**: video attachments are collected and purged ones recovered from an external
  archive; collection conditions gained concept-post/headless options, per-head recommend floors,
  and per-source extra pages (default 3); archive sync/number-collect tools with credential-file auth.
- **Misc UI**: post viewer as a standalone page, per-post lightbox navigation, source summary card
  on home, spinner-style progress gauge for running sources, parent folder on ended-source rows,
  standalone `/confirmed` document, configurable collect/stall caps (0 = unlimited) with
  no-retry-on-cap runs recorded as incomplete, and run history written at start with per-run file
  counts.

## 하이라이트 (v0.2.1)

### 대체경로(alt/cmb) 루트 설정

- 설정 → **대체경로 루트 (alt/cmb)** 카드에서 `alt 루트`·`cmb 루트`를 직접 지정할 수 있습니다.
  루트를 지정하면 아이템의 alt/cmb 값이 다음처럼 해석됩니다.
  - `default` → `<루트>\<아이템 이름>\하위...`
  - `dup` → `<루트>\dup\하위...`
  - `D:\special` 같은 절대 경로 → 그 경로
  - 비움 → 예전 규칙 그대로(`<원본 폴더>_alt` / `_cmb`, 루트 무시)
- 아이템 이름을 바꾸면 `default` 대상 폴더만 새 이름으로 따라 옮겨집니다(상대·절대 경로는 고정 위치).

### 갤러리 게시물 지표

- 게시물 페이지의 조회·추천이 전부 `0` 으로 남던 파싱 버그를 고쳤습니다. 상단 요약이 `<td>` 가 아니라
  `<span>` 으로 오는 응답을 `<td>` 만 찾던 파서가 놓치고 있었습니다.
- 비추천 수를 함께 수집·표시합니다. 그 칸을 주지 않는 갤러리(마이너 갤러리)는 `비추 0` 이라는 거짓
  정보를 만들지 않고 칸을 생략합니다.

### UI 수정

- 확인완료 묶음의 `되돌리기`·`휴지통으로`·상태 변경이 눌러도 무반응이던 문제를 고쳤습니다
  (행 이벤트 위임이 확인필요 목록에만 붙어 있었습니다).
- DB 뷰의 확인완료 행에 이유 툴팁을 달았습니다. 배지가 긴 URL 뒤로 밀려 잘려도 회색 이유를 읽을 수 있습니다.

### English summary

- **Alt/combo roots are configurable**: `alt 루트` / `cmb 루트` in Settings. An item value of `default`
  resolves to `<root>\<item name>`, a relative name to `<root>\<name>`, an absolute path to itself, and an
  empty value keeps the legacy `<source>_alt` / `_cmb` folder.
- **DCInside post metrics**: views/recommend were always 0 because the parser only matched `<td>` cells
  while post pages use `<span>`. Fixed, and the dislike count is collected and shown only for galleries
  that provide it.
- Confirmed-source rows now respond to undo/trash/status changes again, and carry a tooltip explaining
  the grey state.

## 하이라이트 (v0.2.0)

### 원격 제어 (신규)

- **포트포워딩 없이 QR/페어링 링크로 휴대폰에서 제어**: PC가 자체 릴레이(`relay/`)에 아웃바운드 `wss`로
  연결하고, 폰은 고정된 공개 주소로 접속합니다. 공유기 설정·고정 IP·DDNS가 필요 없습니다.
- **기기 토큰 인증**: 페어링 토큰은 5분 만료·1회용이며 등록 성공 시 자동 회전합니다. 기기 목록과
  회수(revoke)를 설정 화면에서 관리합니다.
- **권한 스코프**: 기본 원격 권한은 조회+제어. 파괴적 작업(삭제/이동/초기화/로그 비우기)은
  **원격 파괴적 작업 허용**을 켜야 가능합니다. `reveal`(탐색기 열기)과 프로파일 로그인 실행은
  데스크톱 전용입니다.
- **실행 중 수집 정지**: 홈 작업 큐와 DB 소스 행의 `■` 버튼으로 취소할 수 있습니다(취소는 실패로
  기록되지 않습니다).
- **실시간 갱신(SSE)**: `GET /api/events`가 대시보드 변화와 감시 이벤트를 한 연결로 밀어줍니다.
- **앱처럼 설치(PWA)**: 릴레이(https) 접속 시 홈 화면에 추가할 수 있습니다. 서비스 워커는 셸과
  400px 썸네일만 캐시하고 API 응답은 캐시하지 않습니다.
- **릴레이 보호 장치**: 호스트당 요청 비율(기본 600/분)과 일일 응답 전송량(기본 1024 MiB/UTC일)에
  상한을 두어, 한 기기(또는 탈취된 토큰)가 릴레이 트래픽을 독점하지 못하게 합니다. 초과 시
  `429` + `Retry-After`이며 다른 호스트는 영향을 받지 않습니다. 운영 중 지표는 `/healthz`에서 봅니다.
- **알림(웹훅)**: 수집 완료/실패를 ntfy·Discord·Slack·Telegram 또는 일반 JSON/텍스트 엔드포인트로
  받을 수 있습니다(중복 억제, 테스트 전송 버튼 제공).
- **종단간 암호화(E2E)**: 릴레이(및 그 앞단의 TLS 종단)는 **불투명한 봉투**만 중계합니다 — 요청
  경로·헤더·기기 토큰이 모두 AES-256-GCM 암호문 안에 있습니다. 키는 페어링 시 기기별로 합의하며
  (ECDH P-256 + HKDF-SHA256), 앱 공개키는 QR/페어링 링크로 전달됩니다. 재전송된 봉투는 거부됩니다.
  E2E 사용 중에는 실시간 푸시(SSE) 대신 폴링합니다.

### UI · 테마

- **테마 12종**: 기존 6종에 nord·dracula·gruvbox·ocean·sakura·solarized 를 더하고, 색을 CSS 토큰으로
  정리해 시트마다 중복 정의하던 값을 걷어냈습니다(원격 `ui/style-versions` 병합).
- **휴지통·확인완료 페이지**를 독립 문서로 붙이고, 하단 내비를 탭 패턴으로 바꿔 좁은 화면에서도
  버튼이 잘리지 않게 했습니다.
- 게시물 상세의 작성자가 `[object Object]` 로 찍히던 문제, 소스 상태 행 버튼 순서, DB 뷰의 태그
  facet·라이트박스, 태그 입력 자동완성을 정리했습니다.

### ⚠️ 호환성 변화 (중요)

- **인증 도입으로 원격 접근 정책이 바뀌었습니다.** 이전에는 같은 네트워크(LAN)에서 인증 없이
  접속할 수 있었지만, 이제 loopback(데스크톱 창)을 제외한 **모든 요청에 페어링된 기기 토큰이
  필요**합니다.
  - 데스크톱 앱 창은 영향을 받지 않습니다.
  - LAN 브라우저·스크립트로 쓰던 경우: **설정 → 원격 접속 → 원격 접속 켜기 → QR/페어링 링크**로
    기기를 등록한 뒤 `Authorization: Bearer <기기 토큰>`을 붙여야 합니다.
- 원격에서 썸네일은 400px 축소본으로만 제공됩니다.

### 설치 / 업데이트

- zip을 풀고 실행하면 데이터(`data/`, `lafhvst.db`, `log/`)는 기존과 동일하게 보존됩니다.
- **릴레이 서버는 앱 zip에 포함되지 않습니다.** 별도 배포가 필요합니다 → `relay/README.md`
  (VPS + 도메인 + Caddy TLS + systemd).
- 신규 런타임 의존성: `segno`(QR 생성), `websockets`(릴레이 연결).

### English summary

- **Remote control without port forwarding**: the desktop app opens an outbound `wss` tunnel to your
  own relay (`relay/`); phones connect to a stable public URL and pair via QR/pairing link.
- **Breaking change**: every non-loopback request (LAN **and** relay) now requires a paired device
  token. The desktop window is unaffected. Register a device under Settings → 원격 접속.
- Destructive actions are opt-in for remote devices; `reveal` and profile login launch stay
  desktop-only. Running collections can be stopped from the phone.
- Adds SSE live updates (`/api/events`), PWA install over the relay, and webhook notifications.
- **End-to-end encryption**: the relay only forwards opaque envelopes — paths, headers and the device
  token stay inside an AES-256-GCM payload (ECDH P-256 + HKDF-SHA256, keys negotiated during pairing).
  Replayed envelopes are rejected; SSE is replaced by polling while E2E is active.
- The relay server is **not** shipped in the app zip — deploy it separately (`relay/README.md`).
