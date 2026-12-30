/* LAFhvst 원격 제어 PWA 서비스 워커.
 *
 * 원칙
 * - 앱 셸(정적 자산)만 캐시한다. API JSON 응답은 절대 캐시하지 않는다(인증/권한 문제).
 * - 썸네일 이미지(GET, image/*)만 캐시해 릴레이 대역폭을 줄인다(개수 상한 + 오래된 것부터 제거).
 * - 탐색(navigation)은 네트워크 우선, 실패 시 캐시된 셸로 폴백한다.
 *
 * 참고: 서비스 워커는 보안 컨텍스트(https 또는 localhost)에서만 등록된다.
 * 릴레이(https)로 접속하면 동작하고, 같은 네트워크의 http 접속에서는 등록되지 않는다.
 *
 * 셸(HTML/JS/CSS)을 바꾼 릴리스에서는 SHELL_CACHE 버전을 올려야 한다.
 * (캐시 이름이 같으면 activate 가 이전 셸을 지우지 않아 예전 JS 가 계속 서빙된다)
 */

// 셸이 바뀐 병합 릴리스: v24(UI 병합) 를 넘어 v25 로 올린다(기기 감사·이름 변경, api.js ?v=85, remote.js ?v=84, style.css ?v=85).
// v28: api.js 에 인증 미디어 경로(requestBlob) 추가 — 썸네일을 기기 토큰으로 받아온다.
// v29: db.js ?v=89 — 터치 UI 를 기기 단위로 고정(마우스 PC 는 데스크톱 컨트롤 유지).
// v30: db.js ?v=90 — 폴더 이름 한 번 누르기로 바로 진입(더블탭 → 메뉴 2단계 제거).
// v31: db.js ?v=91 — 사이트 칩 아이콘을 번들 아이콘(icons/sites/*.png)으로 폴백.
// v32: db.js ?v=94 — 칩 정사각 폭을 인라인으로도 지정(옛 style.css 를 물고 있는 기기 대응).
// v33: db.js ?v=95 — 아이콘이 있으면 글자 배지 노드를 만들지 않는다(아이콘 뒤 글자 레이어 제거).
// v34: db.js ?v=96 — 원격 칩 아이콘도 `/api/favicon`(서버가 호스트 캐시를 내려준다)을 쓴다.
// v35: db.js ?v=97 — 파비콘 URL 에 `&v=2`, 기기에 남은 저해상도 응답(max-age)을 갈아낸다.
// v38: db.js ?v=99 — 메뉴를 띄운 탭의 잔여 click 이 항목을 즉시 실행하던 문제 수정.
// v39: db.js ?v=100 — 메뉴가 올라온 직후 잠깐 입력을 막고, 터치에서 항목 hover 눌림이 남지 않게 한다.
// v40: db.js ?v=101, style.css ?v=98 — 메뉴 뒤 전면 레이어로 바깥 클릭이 페이지(행·버튼)로 새지 않게 막는다.
// v41: db.js ?v=102 — 메뉴가 열린 동안 입력을 창 단계에서 선점해, 탭이 뒤쪽 행·썸네일로 새지 않게 한다.
// v42: app.js ?v=86, nav.js ?v=86 — 탭 모듈을 그 탭을 처음 열 때 초기화한다(부팅 때 모든 탭의
//      데이터를 받아오면 보이는 탭의 첫 요청이 서버 큐 뒤로 밀린다).
// v43: api.js ?v=89, home.js ?v=86, recommend.js ?v=51 — 이미지 로딩을 공용
//      헬퍼(API.attachImage)로 통일. 원격에서 401 로 비어 있던 DB 썸네일·라이트박스·인기 카드도 뜬다.
// v44: db.js ?v=104 — 더블탭으로 메뉴를 띄운 뒤 다음 터치가 그 행을 끌고 가던 문제(살아남은
//      Sortable 지연 드래그 타이머)를 메뉴를 열 때 취소한다.
// v45: db.js ?v=106 — 상태 열이 생애주기 enum(정상/종료/계정 소실)을 보여주고 실행 상태는 run_status 로 분리.
// v46: modals.js ?v=85, home.js ?v=87 — 소스 편집 모달에서 수집 상태를 직접 바꾸고, 중지 알림을
//      홈 알림 이력에 남기며 새 알림은 토스트로 띄운다.
// v47: api.js ?v=90 — 최근 알림 기록 조회/비우기 API.
// v48: app.js ?v=87, nav.js ?v=87 — 설정 모달에서 자동 중지 소스를 정상으로 되돌리고,
//      웹훅이 없어도 남는 최근 알림 기록과 트레이 로컬 알림 설정을 보여준다.
// v49: app.js ?v=88 — 설정 모달의 소스 상태 목록에서 정상/종료/계정 소실을 직접 고른다.
// v50: db.js ?v=107, style.css ?v=99 — 터치는 마지막으로 탭한 행에만 설정/수집 버튼을 띄우고,
//      그 버튼을 누른 탭은 더블탭 판정에서 뺀다(아이패드 사파리에서 버튼 click 이 취소되던 문제).
// v51: modals.js ?v=86, profiles.js ?v=88 — config 자격증명 사이트(e621)는 프로파일 카드에
//      '브라우저 열기' 대신 API 키 입력 버튼을 띄운다.
// v53: api.js ?v=92, modals.js ?v=87, profiles.js ?v=89 — 합동 프로파일도 사이트 디폴트로
//      지정/해제하고, 디폴트가 합동이면 그 멤버 계정들로 수집한다.
// v56: app.js ?v=91 — 설정에 이그레스 예산 게이트(켜기/끄기, 기준 비율)를 추가한다.
// v57: home.js ?v=89 — 작업 큐에 쿨다운으로 지연된 항목을 "지연"으로 표시한다.
// v58: db.js ?v=108, profiles.js ?v=92 — inkbunny 사이트 칩 배지·홈 링크 추가.
// v60: recommend.js ?v=52, recommend.css ?v=51 — 썸네일 로드 실패 시 그라데이션 목업
//      플레이트(SVG 데이터 URI)를 그리지 않고 타일 배경만 남긴다.
// v61: 셸 프리캐시 키에서 `?v=` 쿼리를 뗀다 — index.html 은 `css/style.css?v=101` 처럼 요청하는데
//      프리캐시는 쿼리 없이 저장해 키가 어긋났다(오프라인 셸 미스 + 캐시가 배포마다 증가).
// v62: db.js ?v=110 — 소스 링크에서 트위터 핸들 즉시 갱신(bindTwitterLinkRefresh 를 init 에서 호출).
// v63: 프리캐시 목록을 index.html 의 실제 로드 목록과 맞춘다(예전에는 JS 8개만 담아, 오프라인에서
//      셸이 뜨는 순간 modals.js·db.js·profiles.js 등이 없어 부팅이 실패했다).
// v64: db.js ?v=111(검색 디바운스) · home.js ?v=90(작은따옴표 이스케이프).
// v65: 모달 6개에 role="dialog" aria-modal aria-labelledby 를 붙임(index.html 변경).
// v66: db.js ?v=112, api.js ?v=95 — DB 탭 '삭제됨 저장소'([DELETED]) 열기.
// v67: db.js ?v=113, style.css ?v=102 — 그 항목을 DB 헤더 우상단 점세개 메뉴로 옮긴다.
// v68: home.js ?v=91, api.js ?v=96, console.js, style.css ?v=103 — 홈을 분할 관제(타임라인
//      최상단 + KPI 3 + 최근 수집 + 접힘 묶음)로 재구성하고, 소스 콘솔을 DB 탭으로 내린다.
// v69: home.js ?v=92, style.css ?v=104 — 피드 한 줄 접힘(같은 게시물 여러 장), 접힘 안
//      select 폭 제한, 로그 폴백 추이의 '신규 0개' 오표기 제거.
// v70: home.js ?v=93, style.css ?v=105 — 폰에서 소스 콘솔 검색창이 DB 툴바 규칙에 숨던 문제,
//      지난 소스의 '0초 남음' 표기.
// v71: console.js ?v=2 — 모달을 Escape 로 닫을 때 소스 콘솔까지 같이 닫히던 문제.
// v72: style.css ?v=106 — "지금" 대기열이 좁은 칸에서 행 중간에 잘리던 것, 배지 줄바꿈.
// v73: style.css ?v=107 — 넓은 화면에서 친구 탭 패널이 활성 탭이 아닐 때도 홈 아래에 붙던 것.
// v74: modals.js ?v=88, api.js ?v=97, style.css ?v=108 — 태그 입력 자동완성
//      (`/api/tags` 어휘를 입력 칸 아래에 제안).
// v75: app.js ?v=93, db.js ?v=114 — 탐색기 열기 버튼(설정 '종료 소스' 행, 우클릭 메뉴,
//      '🗂️ 삭제됨 저장소')이 원격 기기에서 403 을 받아 실패 토스트·서버 경고를 남기던 것.
// v76: db.js ?v=115, home.js ?v=94, api.js ?v=98, style.css ?v=109 — 최근 수집 타일을
//      공용 라이트박스(db.js)로 열고, 게시일/수집한 순 정렬 토글을 붙인다.
// v77: profiles.js ?v=94 — kemono 사이트 홈 링크를 pawchive.pw 로 바꾼다.
// v78: db.js, style.css — 태그 칩을 검색어 대입에서 facet 필터로 바꾼다(칩 다중 선택 AND,
//      Alt/Shift 클릭 제외, '해제' 버튼).
// v79: artists.js 신규, api.js ?v=99, db.js ?v=117 — 작가 태그 화면(지역·등급·검토 대기열).
// v80: modals.js ?v=89, style.css ?v=111 — 편집 창 태그 자동완성에 그 소스 게시물 태그를
//      채우고, 태그를 고친 저장만 작가 값으로 되돌린다(역방향 미러).
// v81: 프리캐시 목록에 js/artists.js 를 넣는다 — index.html 은 부르는데 목록에 없어
//      오프라인 셸에서만 그 파일이 빠졌다.
// v82: modals.js ?v=90, style.css ?v=112 — 태그 입력에 상속 범위 토글(자체/1단계/전체)을
//      붙여 `.ih`/`.iih` 접미사를 손으로 치지 않아도 되게 한다.
// v83: home.js ?v=95 — 최근 수집 타일을 행 배수로 받아 마지막 줄 빈 칸을 없애고, 썸네일이
//      깨진 칸은 다음 항목으로 메운다(부족하면 상한 내에서 더 받아 다시 그린다).
// v84: posts.js 신규(글 본문·댓글 뷰어 탭), nav.js ?v=88, router.js ?v=85, app.js ?v=95,
//      api.js ?v=102, style.css ?v=115 — 프리캐시 목록에도 js/posts.js 를 넣는다.
// v85: 테마 12종(nord·dracula·gruvbox·ocean·sakura·solarized 추가) · CSS 토큰화(원격
//      ui/style-versions 병합) — themes.css ?v=85, theme.js ?v=85, recommend.css ?v=52.
// v86: 태그 facet·라이트박스·소스 콘솔 반영 — db.js ?v=118, api.js ?v=103, app.js ?v=96,
//      style.css ?v=116.
// v87: posts.js ?v=2 — 상세의 작성자가 `[object Object]` 로 찍히던 것을 고친다.
// v89: posts.js ?v=3 — 상세에 조회·추천·비추를 보여 준다(비추 칸이 없는 갤러리는 생략).
// v90: app.js ?v=97 — 확인완료 목록에 행 위임을 붙인다('되돌리기'·'휴지통으로' 무반응 수정).
// v91: db.js ?v=119 — 확인완료 행에 이유 툴팁을 단다(배지가 긴 URL 뒤로 밀려 잘릴 때).
// v92: 종료 소스 행에 부모 폴더를 보여 준다(app.js · style.css).
// v93: home.js ?v=99, style.css ?v=118, source-card.js — 실행 행을 시계형 게이지로 바꾸고,
//      소스를 누르면 요약 카드(대표 이미지·링크)가 뜬다. 사이트 이름 옆에 아이콘.
// v94: 사이트 아이콘을 남은 자리(분포 막대·동시 실행 설정·추천 필터·큐 행)에 붙이고,
//      요약 카드 대표 이미지를 잘라내지 않는다(home.js ?v=100 · app.js ?v=100 · style.css ?v=119).
// v95: 홈 바로가기 링크에도 사이트 아이콘(home.js ?v=101 · style.css ?v=120).
// v96: 라이트박스에 게시물 묶음 이동을 넣는다 — 좌우 버튼은 장 넘김(게시물 경계를 지나면
//      다음 게시물로 이어짐), '이전/다음 게시물' 버튼(Shift+←/→, PageUp/Down)은 묶음 건너뛰기.
//      최근 수집은 게시물 전체를 앨범으로 열고 여러 장짜리는 그 자리에서 펼친다
//      (db.js ?v=121 · home.js ?v=102 · style.css ?v=121).
// v97: 글 뷰어를 메인 탭에서 떼어 독립 문서 posts.html 로 옮긴다(내비의 Posts 는 새 탭 링크).
//      토스트를 js/toast.js 로 분리해 셸과 posts.html 이 함께 쓴다
//      (nav.js ?v=89 · router.js ?v=86 · app.js ?v=101 · style.css ?v=122).
// v98: 내비에서 Posts 를 없애고 홈 '빠른 링크' 맨 앞으로 옮긴다 — 그 폴드는 기본으로
//      펼쳐 둔다(home.js ?v=103 · nav.js ?v=90).
// v99: 소스 카드에 수집 조건(키 스펙) 한 줄을 보여 준다(source-card.js ?v=2).
// v101: 확인완료 소스를 휴지통과 같은 방식의 독립 문서(confirmed.html)로 옮긴다.
//       설정 카드 푸터에 새 탭 링크를 두고, 그 문서의 'DB 위치'는 `./?source=<id>`
//       딥링크로 DB 탭의 해당 소스를 연다(app.js ?v=102).
// v103: 대체경로 정리가 다른 아이템과 함께 쓰는 폴더를 건너뛴다 — cmb 평탄화 이름도
//       원본으로 인정해, 정리 후 재동기화가 같은 파일을 다시 만들지 않는다(db.js ?v=122).
// v105: 최근 수집 정렬을 버튼 하나로 접는다 — 라벨은 게시순/수집순 두 글자이고,
//       메타는 건수만 센다(home.js ?v=105 · style.css ?v=123).
// v106: 글 뷰어가 동영상 첨부를 <video> 로 재생한다(api.js ?v=104 · posts.js ?v=5 ·
//       style.css ?v=124). 이미지 격자와 라이트박스는 그대로다.
// v107: 추천 페이지에서 게시물을 볼 때 '소스 편집'으로 그 소스 설정을 바로 연다 —
//       독립 문서라 편집 창 DOM 이 없어 `./?source=<id>&edit=1` 딥링크로 넘기고
//       app.js 가 DB 탭 이동 뒤 편집 창까지 띄운다(recommend.js ?v=57 · app.js ?v=104).
// v108: 추천 페이지의 '민감 포함'을 끄면 explicit 등급 게시물을 싣지 않는다. 성인 전용
//       사이트(e621·inkbunny 등)의 등급 미상 행도 함께 빠지고, 체크 상태는 서버 기본값에
//       기대지 않고 항상 명시해 보낸다(recommend.js ?v=58).
// v110: 밝은 테마에서 홈 칩·활동 배지·콘솔 배지의 글자가 반투명 배경에 묻히던 것 — 글자색을
//       테마 토큰(--accent-soft-text 등)으로 돌리고 밝은 테마에 진한 값을 준다
//       (style.css ?v=125 · themes.css ?v=86).
// v111: DB 탭 브레드크럼 바 전체가 드롭 영역이 된다 — 조각 사이 여백·구분선 위에 놓아도
//       가장 가까운 상위 폴더로 이동하고, 드래그 중 대상 조각이 강조된다
//       (db.js ?v=123 · style.css ?v=126).
// v112: 아이템 위에 놓기 — 고스트가 자리를 차지해 드롭 시점에 포인터 아래에 끌고 있던 행이
//       오더라도, 드래그 중 Sortable 이 알려준 형제 행을 대상으로 쓴다. 폴더 행 위에 놓으면
//       그 폴더로 들어가고, 폴더가 아닌 행 위에 놓으면 아무 일도 하지 않는다(db.js ?v=124).
// v113: 드롭 대상 = 드래그 중 강조된 폴더 행 하나. 폴더끼리만 이동하고 소스끼리는 무동작이며,
//       그리드·컴팩트에도 강조를 표시한다. 여러 개를 선택해 끌면 전부 이동한다.
//       (db.js ?v=125 · style.css ?v=127)
// v114: 독립 열람 페이지(/browse) 자산을 셸 프리캐시에 추가(browse.html · css/browse.css ·
//       js/browse.js). 이 자산들은 런타임 첫 fetch 로 SHELL_CACHE 에 들어갈 수 있어,
//       본문이 바뀌면 버전을 올려 예전 파일을 계속 서빙하지 않게 한다.
// v115: /browse 소스 편집 딥링크를 pathname 에 맞춰 수정 — /browse/(끝 슬래시)는 ../?source=<id>&edit=1, /browse·/browse.html 은 ./?source=<id>&edit=1 (js/browse.js ?v=4 · browse.html).
// v116: /browse/(trailing slash) 를 precache browse.html 로 직접 서빙하지 않고 오프라인에서
//       scopeUrl("browse") 로 302 리다이렉트한다(server 의 /browse/ → ../browse 302 와 짝).
//       js/browse.js ?v=5 — VIDEO_EXT 에 mkv·avi 추가.
// v117: Keep E2E envelopes on the shared API mount so relay subpaths do not lose /h/<host>.
// v118: api.js now forwards direct pairing links (#t=... or ?t=...) on any page to pair.html.
// v119: /browse 날짜 칸이 올해가 아닌 기록은 연도까지 보여 준다(YYYY.MM.DD) — 오늘 HH:MM, 올해 MM.DD 유지(js/browse.js ?v=6 · browse.html).
// v120: DB missing badge/state label renamed to "구조" (db.js ?v=126).
// v121: /browse booru tag panel and episode vertical reader (js/browse.js ?v=7 · css/browse.css ?v=3).
// v122: /browse list loading indicator and busy button states (js/browse.js ?v=8 · css/browse.css ?v=4).
// v123: /browse infinite scroll sentinel + Back/Forward-friendly detail hash
//       #/post/<sourceId>/<postId> (js/browse.js ?v=9 · css/browse.css ?v=5 · browse.html).
// v124: /browse 다중 사이트 토글 칩 + 통합 피드/그리드(mixed) 전환
//       (js/browse.js ?v=10 · css/browse.css ?v=6 · browse.html).
// v125: trash.html·js/trash-page.js 프리캐시 추가, 클린 URL(/posts·/recommend·/trash·/confirmed) 매핑 추가.
// v126: /browse 넓은 화면비(landscape >= 600px) 스플릿뷰 지원 및 회전 시 스크롤 잠금 동기화
//       (js/browse.js ?v=12 · css/browse.css ?v=8 · browse.html).
// v127: /browse 스크롤 다운 시 상단바 숨김, 스크롤 업 시 상단바 복귀
//       (js/browse.js ?v=13 · css/browse.css ?v=9 · browse.html).
// v128: /browse 추천(For You)·랜덤 정렬과 세션 시드, «새로 섞기»·«안 본 글» 필터
//       (js/browse.js ?v=14 · css/browse.css ?v=10 · js/api.js ?v=105 · browse.html).
// v129: /browse 로컬 좋아요·북마크·숨김 피드백과 취향 필터
//       (js/browse.js ?v=15 · css/browse.css ?v=11 · js/api.js ?v=106 · browse.html).
// v130: /browse 상단바 재노출 시 --br-topbar-offset 으로 스플릿뷰 상세·태그 패널 가림 방지
//       (js/browse.js ?v=16 · css/browse.css ?v=12 · browse.html).
// v131: /browse 플로팅 상단바를 추천탭 스타일(투명 판 + 플로팅 알약·컨트롤)로 변경
//       (css/browse.css ?v=13 · browse.html).
// v132: 종료·소실 소스 빠른 처리 동선(홈 배너 + 빠른 처리 모달 + DB 빠른 필터 + confirmed 탭/일괄/단축키)
//       (style.css ?v=132 · db.js ?v=127 · home.js ?v=131 · app.js ?v=105).
// v135: 원격 Android 브라우저에서 '폴더 열기' 시 LAF 갤러리 네트워크 딥링크로 열기
//       (api.js ?v=107 · remote.js ?v=86 · db.js ?v=128 · app.js ?v=108 · source-card.js ?v=4 · confirmed-page.js ?v=5).
// v138: 프로파일 실행 랜덤화 옵션(전역 기본값 + 프로파일/그룹 개별 설정)
//       (style.css ?v=137 · app.js ?v=109 · profiles.js ?v=130).
// v139: 소스 일괄 추가 모달 및 캐시 버전 동기화
//       (style.css ?v=138 · api.js ?v=108 · db.js ?v=130 · modals.js ?v=131).
// v140: 리스트 번들 내보내기/가져오기 연동 및 홈 10분 온보딩 가이드 카드
//       (style.css ?v=139 · api.js ?v=109 · db.js ?v=131 · home.js ?v=132 · modals.js ?v=132).
var SHELL_CACHE = "lafhvst-shell-v140";
// v2: 예전 번들 폴백이 `/api/favicon` URL 로 캐시해 둔 저해상도 아이콘을 버린다.
var IMAGE_CACHE = "lafhvst-img-v2";
var IMAGE_LIMIT = 150;
var CACHE_PREFIX = "lafhvst-";

// 서비스 워커의 스코프가 곧 앱의 base 다. 앱은 서브패스(릴레이 `/h/<host_id>/`)에 마운트될 수
// 있으므로 셸 자산은 **스코프 상대**로 계산한다(루트 절대 경로는 그 배포에서 404 가 된다).
var SCOPE_URL = self.registration.scope;

function scopeUrl(relative) {
  return new URL(relative, SCOPE_URL).href;
}

/** 셸 자산의 캐시 키: `?v=<n>` 쿼리를 떼고 저장·조회한다.
 *
 * index.html 은 `css/style.css?v=101` 처럼 `?v=` 로 캐시를 갈아내고, 프리캐시는 쿼리 없는 URL 로
 * 저장한다. 쿼리가 키에 남으면 같은 파일이 요청/프리캐시에서 다른 키가 되어 오프라인 셸이 빗나가고
 * SHELL_CACHE 가 배포마다 자란다. 셸 내용이 바뀌면 아래 SHELL_CACHE 버전을 올려 갈아낸다.
 */
function shellCacheKey(url) {
  var key = new URL(url);
  key.search = "";
  return key.href;
}

/** 스코프를 뺀 앱 내부 경로: "/h/<host_id>/api/x" → "/api/x" (루트 스코프면 그대로). */
function relativePath(pathname) {
  var base = new URL(SCOPE_URL).pathname.replace(/\/$/, "");
  if (base && pathname.indexOf(base) === 0) {
    return pathname.slice(base.length) || "/";
  }
  return pathname;
}

var SHELL_ASSETS = [
  "",
  "index.html",
  "pair.html",
  "posts.html",
  "confirmed.html",
  "browse.html",
  "recommend.html",
  "trash.html",
  "css/style.css",
  "css/themes.css",
  "css/recommend.css",
  "css/browse.css",
  "js/vendor/Sortable.min.js",
  "js/api.js",
  "js/e2e.js",
  "js/pairing.js",
  "js/toast.js",
  "js/app.js",
  "js/remote.js",
  "js/install.js",
  "js/nav.js",
  "js/peer.js",
  "js/theme.js",
  "js/sites.js",
  "js/help.js",
  "js/urlsync.js",
  "js/router.js",
  "js/modals.js",
  "js/db.js",
  "js/posts.js",
  "js/browse.js",
  "js/confirmed-page.js",
  "js/console.js",
  "js/artists.js",
  "js/profiles.js",
  "js/rules.js",
  "js/watcher.js",
  "js/logs.js",
  "js/trash.js",
  "js/trash-page.js",
  "js/source-card.js",
  "js/home.js",
  "js/update.js",
  "js/recommend.js",
  "manifest.webmanifest",
  "icons/icon-192.png"
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(SHELL_CACHE).then(function (cache) {
      return Promise.all(
        SHELL_ASSETS.map(function (url) {
          var target = shellCacheKey(scopeUrl(url));
          return cache.add(new Request(target, { cache: "reload" })).catch(function () {
            return null; // 개별 실패는 무시한다(오프라인 셸은 최선 노력)
          });
        })
      );
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys.map(function (key) {
          if (key.indexOf(CACHE_PREFIX) === 0 && key !== SHELL_CACHE && key !== IMAGE_CACHE) {
            return caches.delete(key);
          }
          return null;
        })
      );
    }).then(function () {
      return self.clients.claim();
    })
  );
});

function isImageRequest(request, url) {
  if (request.method !== "GET" || url.origin !== self.location.origin) {
    return false;
  }
  var path = relativePath(url.pathname);
  if (path.indexOf("/api/") !== 0) {
    return false;
  }
  if (path.indexOf("/api/pair/") === 0 || path.indexOf("/api/remote/") === 0) {
    return false;
  }
  if (request.destination === "image") {
    return true;
  }
  return /(thumbnail|images\/\d+|favicon)/.test(path);
}

function trimCache(cache, limit) {
  return cache.keys().then(function (keys) {
    if (keys.length <= limit) {
      return null;
    }
    return Promise.all(
      keys.slice(0, keys.length - limit).map(function (key) {
        return cache.delete(key);
      })
    );
  });
}

function cacheFirstImage(request) {
  return caches.open(IMAGE_CACHE).then(function (cache) {
    return cache.match(request).then(function (cached) {
      if (cached) {
        return cached;
      }
      return fetch(request).then(function (response) {
        var type = response.headers.get("content-type") || "";
        if (response.ok && type.indexOf("image/") === 0) {
          cache.put(request, response.clone()).then(function () {
            return trimCache(cache, IMAGE_LIMIT);
          });
        }
        return response;
      });
    });
  });
}

// Clean URLs do not have their own cache entry: `/browse` is served from the
// precached browse.html. Keep the lookup scope-relative so relay `/h/<host>/` mounts
// resolve to the same deployment, and leave every other page's fallback unchanged.
// `/browse/` (trailing slash) is deliberately NOT mapped: the server answers it with
// a 302 to `../browse`, and serving browse.html under the `/browse/` URL would make
// relative deep links (./?source=...) resolve inside /browse/ and break.
var NAVIGATION_SHELL_ROUTES = {
  "/browse": "browse.html",
  "/browse.html": "browse.html",
  "/posts": "posts.html",
  "/posts.html": "posts.html",
  "/recommend": "recommend.html",
  "/recommend.html": "recommend.html",
  "/trash": "trash.html",
  "/trash.html": "trash.html",
  "/confirmed": "confirmed.html",
  "/confirmed.html": "confirmed.html"
};

function navigationShellAsset(request) {
  var url = new URL(request.url);
  return NAVIGATION_SHELL_ROUTES[relativePath(url.pathname)] || "";
}

function defaultShellFallback() {
  return caches.match(SCOPE_URL).then(function (shell) {
    return shell || caches.match(scopeUrl("index.html"));
  });
}

// Offline fallback for the trailing-slash `/browse/`: answer with a 302 to the
// clean scope-relative `/browse` instead of any cached HTML. This runs BEFORE the
// exact cache lookup so stale browse.html entries cached under the `/browse/` URL
// can never be served; the browser then re-requests `/browse`, which resolves
// through the normal precache mapping above (relay `/h/<host>/` scope preserved).
function trailingSlashBrowseRedirect(request) {
  var url = new URL(request.url);
  if (relativePath(url.pathname) === "/browse/") {
    return Response.redirect(scopeUrl("browse"), 302);
  }
  return null;
}

function networkFirstShell(request) {
  return fetch(request).catch(function () {
    // 오프라인에서도 **요청한 페이지**를 보여준다. 셸 캐시에 pair.html 이 있으므로
    // 설치된 앱을 페어링 화면으로 열어도 대시보드로 튕기지 않는다(등록 안내가 사라지던 문제).
    var redirect = trailingSlashBrowseRedirect(request);
    if (redirect) {
      return redirect;
    }
    return caches.match(request).then(function (exact) {
      if (exact) {
        return exact;
      }
      var asset = navigationShellAsset(request);
      if (asset) {
        return caches.match(scopeUrl(asset)).then(function (cached) {
          return cached || defaultShellFallback();
        });
      }
      return defaultShellFallback();
    });
  });
}

self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET") {
    return;
  }
  var url;
  try {
    url = new URL(request.url);
  } catch (error) {
    return;
  }
  if (url.origin !== self.location.origin) {
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(networkFirstShell(request));
    return;
  }
  if (isImageRequest(request, url)) {
    event.respondWith(cacheFirstImage(request));
    return;
  }
  var path = relativePath(url.pathname);
  if (path.indexOf("/api/") === 0) {
    return; // API JSON 은 캐시하지 않는다(기본 네트워크 경로)
  }
  if (/^\/(css|js|icons|assets)\//.test(path)) {
    // 요청에 붙은 `?v=` 는 캐시 키에서 뺀다(프리캐시 항목과 같은 키로 맞춘다).
    var shellKey = shellCacheKey(request.url);
    event.respondWith(
      caches.match(shellKey).then(function (cached) {
        if (cached) {
          return cached;
        }
        return fetch(request).then(function (response) {
          if (response.ok) {
            caches.open(SHELL_CACHE).then(function (cache) {
              cache.put(shellKey, response.clone());
            });
          }
          return response;
        });
      })
    );
  }
});
