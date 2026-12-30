(function (window, document) {
  "use strict";

  // Independent browsing page (new tab). The server normalizes one row per post
  // (core/browse.py) and this file paints the site bar, the list and the detail pane.
  // Phase 2 supports dcinside(board)·twitter/bluesky(timeline)·pixiv(gallery); other
  // sites come back with supported:false and stay disabled. Phase 3 adds booru
  // (e621·danbooru·gelbooru·sankaku·rule34.paheal: category tag panel + thumbnail
  // grid) and episode (naverwebtoon: episode cards + vertical media reader).
  // The list renders per `data-preset` layout: the board table stays for dcinside,
  // timeline/gallery/booru/episode use cards in #brCards. All dynamic text goes
  // through esc(); post_url is http(s) only.

  var PAGE = 50;
  // dcinside attachments mix images and videos — a <video> source in an <img> is a broken tile.
  // mkv/avi 도 <video> 로 렌더한다. 썸네일 엔드포인트 방어(isThumbnailMediaUrl)는 유지한다.
  var VIDEO_EXT = /\.(mp4|webm|mov|m4v|mkv|avi)$/i;
  var DEFAULT_SITE = "dcinside";
  var MAX_DEPTH = 4;
  var PRESET_LABEL = {
    board: "게시판",
    timeline: "타임라인",
    gallery: "갤러리",
    booru: "보드",
    episode: "에피소드",
    mixed: "통합 피드"
  };
  var RATING_LABEL = { safe: "안전", questionable: "주의", explicit: "성인" };
  // booru 태그 카테고리 표시명. 실제 카테고리 키가 목록에 없으면 키 원문을 그대로 쓴다.
  var TAG_CATEGORY_LABEL = {
    artist: "작가",
    character: "캐릭터",
    copyright: "저작권",
    species: "종",
    general: "일반",
    metadata: "메타",
    lore: "세계관",
    family: "가족",
    triangle: "관계"
  };
  // 태그 패널이 로드된 아이템에서 모으는 태그 수 상한(카테고리당).
  var TAG_GROUP_CAP = 60;
  // 반응 지표 칩. 사이트가 그 칸을 기록하지 않으면 서버가 0 을 보내 칩이 그려지지 않는다.
  var METRIC_CHIPS = [
    ["likes", "♥"],
    ["retweets", "RT"],
    ["replies", "댓글"],
    ["quotes", "인용"],
    ["bookmarks", "북마크"],
    ["views", "조회"]
  ];
  // 이미 열어 본 글(source_id:post_id) 기록. localStorage 키 하나에 최근 것만 남긴다.
  var SEEN_STORAGE_KEY = "lafhvst-browse-seen-v1";
  var SEEN_MAX_ITEMS = 2000;
  // «안 본 글» 필터로 가려진 만큼 다음 페이지를 이어 받는 상한(연속 요청 폭주 방지).
  var UNSEEN_AUTO_FILL_MAX = 3;

  var state = {
    sites: [],
    site: DEFAULT_SITE,
    // 다중 사이트 선택(최소 1개). `state.site` 는 하위 호환 필드로, 1개만 선택했을 때만
    // 그 사이트가 들어가고 2개 이상이면 빈 문자열이다.
    selectedSites: [],
    // `layout === "mixed"` 에서만 유효한 통합 뷰 모드(feed | grid). 전환은 API 재요청 없이
    // 이미 받은 items 로만 다시 그린다.
    mixedView: "feed",
    layout: "board",
    sourceId: "",
    sort: "latest",
    // 로컬 피드백 필터(«전체 보기»/좋아요/북마크/숨김 관리). 빈 문자열이면 전체 보기이며,
    // 값은 그대로 GET /api/browse/posts 의 only 파라미터가 된다.
    only: "",
    // 시드 기반 정렬(foryou·random)의 세션 시드. 서버가 같은 시드로 페이지를 이어 주므로
    // 무한 스크롤에서도 중복·누락이 없다. 정렬을 바꾸면 비우고, 새로 섞으면 새로 발급한다.
    seed: "",
    // 이미 열어 본 글만 보기 필터(툴바 «안 본 글»).
    unseenOnly: false,
    // 최근 본 글 키 목록(오래된 것 → 최신)과 그 조회용 사전.
    seenOrder: [],
    seenMap: {},
    // 한 번의 필터 사용에서 자동 보충한 횟수(UNSEEN_AUTO_FILL_MAX 상한).
    unseenFillCount: 0,
    query: "",
    // booru 태그 필터. 평면 tags 의 대소문자 무시 정확히 일치(서버 계약).
    tag: "",
    items: [],
    total: 0,
    offset: 0,
    limit: PAGE,
    sources: [],
    selected: null,
    detail: null,
    detailSeq: 0,
    lightboxSourceId: null,
    nav: { prev: null, next: null },
    timer: null,
    busy: false,
    loaded: false,
    // append(load(false)) 이 빈 페이지를 반환하면 자동 로딩을 멈추고
    // «더 보기» 수동 재시도만 남긴다(no infinite request loop).
    stalled: false,
    // load() 가 busy 중에 들어온 사이트·필터 변경이 드롭되지 않도록 하는
    // 요청 세대(loadSeq) 와 대기 리로드(pending).
    loadSeq: 0,
    pending: null
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(message, type) {
    if (window.Toast) {
      window.Toast.show(message, type);
    }
  }

  // Only http(s) links become anchors — a record's post_url is external data.
  function safeUrl(value) {
    var url = String(value || "").trim();
    return /^https?:\/\//i.test(url) ? url : "";
  }

  function pad2(value) {
    var text = String(value);
    return text.length < 2 ? "0" + text : text;
  }

  // Records keep a timezone-less local stamp (`2026-12-13T07:31:11`). Parsing with Date
  // shifts the day depending on the host, so slice the string instead.
  function fmtStamp(value) {
    var text = String(value || "");
    if (text.length < 16) {
      return text || "-";
    }
    return text.slice(0, 10) + " " + text.slice(11, 16);
  }

  function todayKey() {
    var now = new Date();
    return now.getFullYear() + "-" + pad2(now.getMonth() + 1) + "-" + pad2(now.getDate());
  }

  // Board/card date column: HH:MM for today, MM.DD for another day this year,
  // YYYY.MM.DD for any other year; the full stamp goes in the title.
  function dateCell(value) {
    var text = String(value || "");
    var title = fmtStamp(text);
    if (text.length < 16) {
      return { label: text || "-", title: title };
    }
    var day = text.slice(0, 10);
    var today = todayKey();
    var label;
    if (day === today) {
      label = text.slice(11, 16);
    } else if (day.slice(0, 4) === today.slice(0, 4)) {
      label = day.slice(5, 7) + "." + day.slice(8, 10);
    } else {
      label = day.slice(0, 4) + "." + day.slice(5, 7) + "." + day.slice(8, 10);
    }
    return { label: label, title: title };
  }

  // The list sends the author as a string; the detail sends {name, id, ip}.
  function authorLabel(item) {
    var author = item && item.author;
    if (author && typeof author === "object") {
      return author.name || author.id || "익명";
    }
    return author || (item && item.author_id) || "익명";
  }

  // Handles look like handles (letters), not numeric user ids — numeric ids are not @handles.
  function handleLabel(item) {
    var author = item && item.author;
    var id = author && typeof author === "object" ? author.id : item && item.author_id;
    id = String(id || "").trim();
    return /[A-Za-z]/.test(id) ? id : "";
  }

  function commentAuthor(comment) {
    var nick = String(comment.nick || "").trim();
    if (nick) {
      return nick;
    }
    var uid = String(comment.uid || "").trim();
    if (uid) {
      return uid;
    }
    var ip = String(comment.ip || "").trim();
    return ip ? ip + " (IP)" : "익명";
  }

  function commentText(comment) {
    var text = String(comment.text || "").trim();
    if (text) {
      return text;
    }
    if (comment.deleted) {
      return "(삭제된 댓글)";
    }
    if (comment.dccon) {
      return "(디시콘)";
    }
    return "(내용 없음)";
  }

  var SPLIT_MEDIA_QUERY = "(min-width: 1024px), (min-width: 600px) and (orientation: landscape)";

  function isSplitLayout() {
    if (window.matchMedia) {
      return window.matchMedia(SPLIT_MEDIA_QUERY).matches;
    }
    return window.innerWidth >= 1024 ||
      (window.innerWidth >= 600 && window.innerWidth > window.innerHeight);
  }

  function isDrawer() {
    return !isSplitLayout();
  }

  function syncDrawerScrollLock() {
    if (!document.body || !document.body.classList) {
      return;
    }
    if (state.selected && isDrawer()) {
      document.body.classList.add("br-lock-scroll");
    } else {
      document.body.classList.remove("br-lock-scroll");
    }
  }

  function queryParam(name) {
    var match = new RegExp("[?&]" + name + "=([^&]*)").exec(String(window.location.search || ""));
    if (!match) {
      return "";
    }
    try {
      return decodeURIComponent(match[1]).trim();
    } catch (error) {
      return "";
    }
  }

  // ------------------------------------------------------------- site bar

  function siteEntry(site) {
    var found = null;
    state.sites.forEach(function (entry) {
      if (!found && String(entry.site) === String(site)) {
        found = entry;
      }
    });
    return found;
  }

  function siteTitle(entry) {
    var label = PRESET_LABEL[entry.layout] || "게시판";
    return entry.supported
      ? entry.site + " · " + label + " · 기록 " + (entry.record_count || 0) + "건"
      : entry.site + " · " + label + " · 아직 지원 안 함";
  }

  // /api/browse/sites 순서를 유지한 지원 사이트 이름 목록.
  function supportedSiteNames() {
    var names = [];
    state.sites.forEach(function (entry) {
      if (entry.supported) {
        names.push(String(entry.site));
      }
    });
    return names;
  }

  // 지원 사이트가 전부 선택되어 있는지(«전체» 칩 활성 조건).
  function selectionIsAll() {
    var names = supportedSiteNames();
    if (!names.length || state.selectedSites.length !== names.length) {
      return false;
    }
    for (var i = 0; i < names.length; i += 1) {
      if (state.selectedSites.indexOf(names[i]) < 0) {
        return false;
      }
    }
    return true;
  }

  // 선택된 사이트들의 레이아웃이 한 종류면 그 레이아웃, 섞이면 mixed(통합 피드).
  // 서버 응답의 layout 이 비어 있어도 선택 상태만으로 화면을 결정할 수 있게 한다.
  function computeLayout(sites) {
    var layouts = [];
    (sites || []).forEach(function (site) {
      var entry = siteEntry(site);
      var layout = String((entry && entry.layout) || "").trim();
      if (layout && layouts.indexOf(layout) < 0) {
        layouts.push(layout);
      }
    });
    if (!layouts.length) {
      return "board";
    }
    return layouts.length === 1 ? layouts[0] : "mixed";
  }

  function normalizeSelection(sites) {
    var wanted = {};
    (sites || []).forEach(function (site) {
      var text = String(site || "").trim().toLowerCase();
      if (text) {
        wanted[text] = true;
      }
    });
    var names = [];
    state.sites.forEach(function (entry) {
      if (entry.supported && wanted[String(entry.site).toLowerCase()]) {
        names.push(String(entry.site));
      }
    });
    return names;
  }

  // 카드 사이트 배지. 여러 사이트를 한 목록에 섞을 때만 붙인다.
  function sitePillHtml(item) {
    var site = String((item && item.site) || "").trim();
    if (!site || !state.selectedSites || state.selectedSites.length < 2) {
      return "";
    }
    return '<span class="br-site-pill" data-site-pill="' + esc(site) + '">' +
      esc(site) + "</span>";
  }

  function renderSiteBar() {
    var bar = byId("brSiteBar");
    if (!bar) {
      return;
    }
    if (!state.sites.length) {
      bar.innerHTML = '<span class="br-site-empty">사이트 목록을 불러오는 중…</span>';
      return;
    }
    var chips = [];
    var supported = supportedSiteNames();
    // 지원 사이트가 2개 이상일 때만 «전체» 칩을 둔다(1개뿐이면 같은 칩이 중복된다).
    if (supported.length > 1) {
      var allActive = selectionIsAll();
      chips.push('<button class="br-site-chip br-site-chip-all' +
        (allActive ? " is-active" : "") + '" type="button"' +
        ' aria-pressed="' + (allActive ? "true" : "false") + '"' +
        ' data-site-all="1" title="지원 사이트 전체 선택">' +
        '<span class="br-site-name">전체</span>' +
        (allActive ? '<span class="br-site-count">' + esc(supported.length) + "</span>" : "") +
        "</button>");
    }
    state.sites.forEach(function (entry) {
      var isSupported = Boolean(entry.supported);
      var name = String(entry.site);
      var active = isSupported && state.selectedSites.indexOf(name) >= 0;
      var classes = "br-site-chip";
      if (active) {
        classes += " is-active";
      }
      if (!isSupported) {
        classes += " is-disabled";
      }
      var count = entry.record_count || 0;
      chips.push('<button class="' + classes + '" type="button"' +
        ' aria-pressed="' + (active ? "true" : "false") + '"' +
        (isSupported ? "" : ' disabled aria-disabled="true"') +
        ' data-site="' + esc(name) + '"' +
        ' title="' + esc(siteTitle(entry)) + '">' +
        '<span class="br-site-name">' + esc(name) + "</span>" +
        (count ? '<span class="br-site-count">' + esc(count) + "</span>" : "") +
        (isSupported ? "" : '<span class="br-site-badge">준비 중</span>') +
        "</button>");
    });
    bar.innerHTML = chips.join("");
  }

  // 통합 뷰 전환 버튼(#brViewToggle)의 is-active·aria-pressed 를 state 에 맞춘다.
  function syncViewToggle() {
    var toggle = byId("brViewToggle");
    if (!toggle) {
      return;
    }
    var buttons = toggle.querySelectorAll("[data-br-view]");
    Array.prototype.forEach.call(buttons, function (button) {
      var active = String(button.getAttribute("data-br-view")) === state.mixedView;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function syncShell() {
    var layout = state.layout || "board";
    var shell = byId("brShell");
    if (shell) {
      // 다중 선택은 쉼표 목록으로 노출한다(api.js·서버 계약과 같은 표기).
      shell.setAttribute("data-site",
        (state.selectedSites || []).join(",") || state.site || DEFAULT_SITE);
      shell.setAttribute("data-preset", layout);
      if (layout === "mixed") {
        shell.setAttribute("data-mixed-view", state.mixedView);
      } else {
        shell.removeAttribute("data-mixed-view");
      }
    }
    var stage = byId("brStage");
    if (stage) {
      stage.setAttribute("data-preset", layout);
      if (layout === "mixed") {
        stage.setAttribute("data-mixed-view", state.mixedView);
      } else {
        stage.removeAttribute("data-mixed-view");
      }
    }
    var toggle = byId("brViewToggle");
    if (toggle) {
      toggle.classList.toggle("hidden", layout !== "mixed");
    }
    var tag = byId("brPresetTag");
    if (tag) {
      tag.textContent = layout === "mixed" && state.mixedView === "grid"
        ? "통합 그리드"
        : (PRESET_LABEL[layout] || "게시판");
    }
    syncViewToggle();
  }

  // `feed` | `grid` — 이미 받아 둔 items 로만 다시 그린다(추가 API 요청 없음).
  function setMixedView(view) {
    var next = view === "grid" ? "grid" : "feed";
    if (state.mixedView === next) {
      syncViewToggle();
      return;
    }
    state.mixedView = next;
    syncShell();
    render();
  }

  // ------------------------------------------------------- toolbar + list

  function renderSourceOptions() {
    var select = byId("brSourceSelect");
    if (!select) {
      return;
    }
    var options = ['<option value="">전체 소스</option>'];
    // 여러 사이트를 섞으면 소스 이름만으로 사이트를 구분할 수 없어 [site] 접두사를 붙인다.
    var prefixSite = Boolean(state.selectedSites && state.selectedSites.length > 1);
    state.sources.forEach(function (source) {
      // /api/browse/sites sends record_count/post_count, /api/browse/posts sends count.
      var count = source.count;
      if (count === undefined || count === null) {
        count = source.record_count;
      }
      if (count === undefined || count === null) {
        count = source.post_count;
      }
      var label = source.source_name || source.site || "";
      if (prefixSite && source.site) {
        label = "[" + source.site + "] " + label;
      }
      options.push(
        '<option value="' + esc(source.source_id) + '">' +
        esc(label) +
        (count === undefined || count === null ? "" : " (" + esc(count) + ")") +
        "</option>"
      );
    });
    select.innerHTML = options.join("");
    select.value = state.sourceId ? String(state.sourceId) : "";
  }

  function renderCount() {
    var node = byId("brCount");
    if (!node) {
      return;
    }
    if (!state.total) {
      node.textContent = "";
      return;
    }
    var shown = state.unseenOnly ? visibleItems(state.items).length : state.items.length;
    node.textContent = shown < state.total
      ? shown + " / " + state.total + "건"
      : state.total + "건";
  }

  // ------------------------------------------------- 시드 정렬 (foryou·random)

  // 서버가 시드로 결정적 정렬을 하는 정렬만 «새로 섞기» 가 의미를 갖는다.
  function isSeededSort(sort) {
    return sort === "foryou" || sort === "random";
  }

  // 6바이트 난수를 12자 hex 로. crypto 가 없는 환경은 시각+난수로 폴백한다.
  function generateSeed() {
    if (window.crypto && typeof window.crypto.getRandomValues === "function") {
      var bytes = new Uint8Array(6);
      window.crypto.getRandomValues(bytes);
      return Array.prototype.map.call(bytes, function (byte) {
        return ("0" + byte.toString(16)).slice(-2);
      }).join("");
    }
    return Date.now().toString(36) + Math.floor(Math.random() * 1679616).toString(36);
  }

  // «새로 섞기» 는 시드 기반 정렬에서만 의미가 있고, «안 본 글» 은 항상 보이되
  // 눌린 상태를 액센트로 보여 준다.
  function syncFeedControls() {
    var shuffle = byId("brShuffleBtn");
    if (shuffle) {
      shuffle.classList.toggle("hidden", !isSeededSort(state.sort));
    }
    var unseen = byId("brUnseenBtn");
    if (unseen) {
      unseen.classList.toggle("is-active", Boolean(state.unseenOnly));
      unseen.setAttribute("aria-pressed", state.unseenOnly ? "true" : "false");
    }
  }

  // 같은 조건을 새 순서로 다시 받는다. 시드만 갈아 끼우고 첫 페이지부터 다시 읽는다.
  function shuffleFeed() {
    state.seed = generateSeed();
    state.unseenFillCount = 0;
    closeDetailAndClearHash();
    load(true);
  }

  // «안 본 글» 토글: 이미 받아 둔 목록은 즉시 다시 그리고, 보이는 글이 모자라면
  // 다음 페이지를 이어 받는다(fillUnseen).
  function toggleUnseenOnly() {
    state.unseenOnly = !state.unseenOnly;
    state.unseenFillCount = 0;
    syncFeedControls();
    if (!state.loaded) {
      return;
    }
    render();
    fillUnseen();
  }

  // ------------------------------------------------------ 이미 본 글 기록

  function seenKey(sourceId, postId) {
    return String(sourceId) + ":" + String(postId);
  }

  // localStorage 의 기록을 state 로 복원한다. 값이 깨졌거나 저장소를 못 쓰면 빈 기록으로
  // 시작한다(프라이빗 모드 등에서 페이지가 죽지 않게).
  function loadSeenMap() {
    var list;
    try {
      list = JSON.parse(window.localStorage.getItem(SEEN_STORAGE_KEY) || "[]");
    } catch (error) {
      list = null;
    }
    if (!Array.isArray(list)) {
      list = [];
    }
    var map = {};
    var order = [];
    list.forEach(function (entry) {
      var key = String(entry || "");
      if (!key || map[key]) {
        return;
      }
      map[key] = true;
      order.push(key);
    });
    // 예전 기록이 상한을 넘었으면 최근 것만 남긴다.
    if (order.length > SEEN_MAX_ITEMS) {
      order = order.slice(order.length - SEEN_MAX_ITEMS);
      map = {};
      order.forEach(function (key) {
        map[key] = true;
      });
    }
    state.seenMap = map;
    state.seenOrder = order;
    return order;
  }

  // 최근 SEEN_MAX_ITEMS 건만 남겨 저장한다. 실패는 조용히 무시한다.
  function saveSeenList(list) {
    var capped = (list || []).slice(-SEEN_MAX_ITEMS);
    try {
      window.localStorage.setItem(SEEN_STORAGE_KEY, JSON.stringify(capped));
    } catch (error) {
      /* 저장 실패(사생활 보호 모드 등)는 무시한다 */
    }
    return capped;
  }

  function isPostSeen(sourceId, postId) {
    return Boolean(state.seenMap && state.seenMap[seenKey(sourceId, postId)]);
  }

  // 렌더된 행/카드에 .is-seen 을 반영한다(markSelected 와 같은 후처리).
  function markRowsSeen() {
    var rows = document.querySelectorAll("#brList .br-item, #brCards .br-item");
    Array.prototype.forEach.call(rows, function (row) {
      row.classList.toggle("is-seen", isPostSeen(
        row.getAttribute("data-source-id"),
        row.getAttribute("data-post-id")
      ));
    });
  }

  // 상세를 연 글을 «본 글» 로 남긴다. 목록은 다시 그리지 않고 지금 화면의 행/카드에만
  // 표시를 갱신한다(다음 렌더는 아이템에서 같은 값을 계산한다).
  function markPostSeen(sourceId, postId) {
    var key = seenKey(sourceId, postId);
    if (!key || key === ":") {
      return;
    }
    state.seenMap = state.seenMap || {};
    state.seenOrder = state.seenOrder || [];
    state.seenMap[key] = true;
    state.seenOrder = state.seenOrder.filter(function (entry) {
      return entry !== key;
    });
    state.seenOrder.push(key);
    if (state.seenOrder.length > SEEN_MAX_ITEMS) {
      state.seenOrder = saveSeenList(state.seenOrder);
      var kept = {};
      state.seenOrder.forEach(function (entry) {
        kept[entry] = true;
      });
      state.seenMap = kept;
    } else {
      saveSeenList(state.seenOrder);
    }
    markRowsSeen();
  }

  // 필터가 켜져 있으면 이미 본 글을 뺀 목록을, 꺼져 있으면 원본을 그대로 준다.
  // 숨김 피드백은 «숨김 관리»(state.only === "hidden")에서만 남기고, 그 밖의 목록에서는
  // 가린다 — 토글 직후 재요청 없이 화면에서 즉시 빠지고, 되돌리면 같은 경로로 돌아온다.
  function visibleItems(items) {
    var list = items || [];
    return list.filter(function (item) {
      var hidden = Boolean(item && item.feedback && item.feedback.hidden);
      if (state.only === "hidden" ? !hidden : hidden) {
        return false;
      }
      return !state.unseenOnly || !isPostSeen(item && item.source_id, item && item.post_id);
    });
  }

  // «안 본 글» 필터가 켜진 동안 목록이 한 페이지에 못 미치면 다음 페이지를 이어 받는다.
  // 연속 UNSEEN_AUTO_FILL_MAX 회까지만 시도해 요청이 무한히 이어지지 않게 한다.
  function fillUnseen() {
    if (!state.unseenOnly || state.busy || !state.loaded || state.stalled) {
      return window.Promise.resolve();
    }
    if (state.unseenFillCount >= UNSEEN_AUTO_FILL_MAX) {
      return window.Promise.resolve();
    }
    if (state.items.length >= state.total) {
      return window.Promise.resolve();
    }
    if (visibleItems(state.items).length >= state.limit) {
      return window.Promise.resolve();
    }
    state.unseenFillCount += 1;
    // 다음 페이지는 지금까지 받은 만큼 뒤에서 시작한다(loadMore 와 같은 규칙).
    state.offset = state.items.length;
    return load(false);
  }

  // ------------------------------------------------------------ chips

  function ratingBadge(item) {
    var rating = String((item && item.rating) || "").toLowerCase();
    if (!RATING_LABEL[rating]) {
      return "";
    }
    return '<span class="br-chip br-rating is-' + esc(rating) + '">' +
      esc(RATING_LABEL[rating]) + "</span>";
  }

  function metricChipsHtml(item) {
    var parts = [];
    METRIC_CHIPS.forEach(function (pair) {
      var value = parseInt(item[pair[0]], 10) || 0;
      if (!value) {
        return;
      }
      parts.push(
        '<span class="br-chip"><span class="br-chip-icon" aria-hidden="true">' +
        pair[1] + "</span>" + esc(value) + "</span>"
      );
    });
    return parts.length ? '<div class="br-chips">' + parts.join("") + "</div>" : "";
  }

  function tagsHtml(item) {
    var tags = (item && item.tags) || [];
    if (!tags.length) {
      return "";
    }
    var shown = tags.slice(0, 6).map(function (tag) {
      return '<span class="br-chip br-tag">#' + esc(tag) + "</span>";
    });
    if (tags.length > 6) {
      shown.push('<span class="br-chip">+' + esc(tags.length - 6) + "</span>");
    }
    return '<div class="br-chips br-tags">' + shown.join("") + "</div>";
  }

  // ------------------------------------------- feedback (♥ 좋아요·★ 북마크·숨김)

  // 피드백은 서버(core/browse.py)가 (site, post_id) 행으로 저장하고, 목록·상세 아이템마다
  // {"liked","bookmarked","hidden"} dict 를 실어 보낸다. 반면 POST /api/browse/feedback 의
  // 응답은 세 플래그가 평면으로 오므로 두 모양을 모두 받는다. dict 가 없는 아이템(구 응답·
  // 축소된 계약 하네스)은 세 플래그가 모두 false 인 것과 같게 다룬다.
  function itemFeedback(item) {
    var fb = (item && item.feedback) || item || {};
    return {
      liked: Boolean(fb.liked),
      bookmarked: Boolean(fb.bookmarked),
      hidden: Boolean(fb.hidden)
    };
  }

  // 카드·행·상세 바가 함께 쓰는 버튼 묶음. opts 는 축약 표시 여부다(카드·행 true, 상세 바
  // false — true/false 와 {compact: bool} 둘 다 받는다). 상세 바는 «숨김/숨김 해제»
  // 텍스트를 써서 닫기(✕)와 헷갈리지 않게 한다.
  function feedbackActionsHtml(item, opts) {
    var fb = itemFeedback(item);
    var compact = Boolean(opts && typeof opts === "object" ? opts.compact : opts);
    var attrs = ' data-site="' + esc(item && item.site) + '"' +
      ' data-source-id="' + esc(item && item.source_id) + '"' +
      ' data-post-id="' + esc(item && item.post_id) + '"';
    var likeLabel = fb.liked ? "좋아요 해제" : "좋아요";
    var bookLabel = fb.bookmarked ? "북마크 해제" : "북마크";
    var hideLabel = fb.hidden && !compact ? "숨김 해제" : "숨김";
    return '<div class="br-fb-actions' + (compact ? " is-compact" : "") +
      '" role="group" aria-label="반응">' +
      '<button class="br-fb-btn' + (fb.liked ? " is-liked" : "") + '" type="button"' +
        ' data-br-fb="liked"' + attrs + ' aria-pressed="' + (fb.liked ? "true" : "false") + '"' +
        ' title="' + esc(likeLabel) + '" aria-label="' + esc(likeLabel) + '">♥</button>' +
      '<button class="br-fb-btn' + (fb.bookmarked ? " is-bookmarked" : "") + '" type="button"' +
        ' data-br-fb="bookmarked"' + attrs +
        ' aria-pressed="' + (fb.bookmarked ? "true" : "false") + '"' +
        ' title="' + esc(bookLabel) + '" aria-label="' + esc(bookLabel) + '">★</button>' +
      '<button class="br-fb-btn' + (fb.hidden ? " is-hidden" : "") + '" type="button"' +
        ' data-br-fb="hidden"' + attrs + ' aria-pressed="' + (fb.hidden ? "true" : "false") + '"' +
        ' title="' + esc(hideLabel) + '">' + esc(hideLabel) + "</button>" +
    "</div>";
  }

  // 버튼 하나가 들고 있는 (site, source_id, post_id). 같은 키로 목록 아이템과 상세를 찾는다.
  function feedbackTarget(button) {
    return {
      site: String((button && button.getAttribute("data-site")) || ""),
      sourceId: String((button && button.getAttribute("data-source-id")) || ""),
      postId: String((button && button.getAttribute("data-post-id")) || "")
    };
  }

  function sameFeedbackTarget(item, target) {
    if (!item || !target || !target.postId) {
      return false;
    }
    if (String(item.post_id === null || item.post_id === undefined ? "" : item.post_id) !==
        target.postId) {
      return false;
    }
    // source_id 는 두 쪽에 다 있을 때만 비교한다(색인 폴백 상세는 비어 있을 수 있다).
    if (target.sourceId && item.source_id !== null && item.source_id !== undefined &&
        String(item.source_id) !== target.sourceId) {
      return false;
    }
    return !(target.site && item.site && String(item.site) !== target.site);
  }

  function feedbackItemIndex(target) {
    var found = -1;
    (state.items || []).forEach(function (item, index) {
      if (sameFeedbackTarget(item, target)) {
        found = index;
      }
    });
    return found;
  }

  // 버튼이 가리키는 대상의 현재 피드백. 상세가 그 글이면 상세를 먼저 본다.
  function feedbackSource(target) {
    if (state.detail && sameFeedbackTarget(state.detail, target)) {
      return state.detail;
    }
    var index = feedbackItemIndex(target);
    return index >= 0 ? state.items[index] : null;
  }

  // 낙관적 반영 → 목록·상세를 다시 그린다. 숨김은 visibleItems 가 걸러 내므로 state.items 는
  // 그대로 두고 화면에서만 빼며, 실패 롤백도 같은 경로로 되돌아온다.
  function applyFeedback(target, feedback) {
    var stored = itemFeedback(feedback);
    var index = feedbackItemIndex(target);
    if (index >= 0) {
      state.items[index].feedback = {
        liked: stored.liked,
        bookmarked: stored.bookmarked,
        hidden: stored.hidden
      };
    }
    var detailHit = Boolean(state.detail && sameFeedbackTarget(state.detail, target));
    if (detailHit) {
      state.detail.feedback = {
        liked: stored.liked,
        bookmarked: stored.bookmarked,
        hidden: stored.hidden
      };
    }
    // 기본 목록에서 숨긴 글은 상세까지 닫는다(목록에서 사라진 글을 계속 띄우지 않는다).
    if (detailHit && stored.hidden && state.only !== "hidden") {
      requestCloseDetail();
    }
    render();
    if (detailHit && state.detail) {
      renderDetail(state.detail);
    }
  }

  // 버튼 클릭 → 즉시 반영(낙관적) → 서버 저장 → 실패하면 되돌리고 토스트.
  function toggleFeedback(button) {
    var field = String((button && button.getAttribute("data-br-fb")) || "");
    if (["liked", "bookmarked", "hidden"].indexOf(field) < 0) {
      return;
    }
    var target = feedbackTarget(button);
    if (!target.postId || !window.API || typeof window.API.setBrowseFeedback !== "function") {
      return;
    }
    var before = itemFeedback(feedbackSource(target));
    var next = {
      liked: before.liked,
      bookmarked: before.bookmarked,
      hidden: before.hidden
    };
    next[field] = !before[field];
    applyFeedback(target, next);
    window.API.setBrowseFeedback({
      site: target.site,
      post_id: target.postId,
      // 서버는 int | None 을 받는다 — 숫자가 아니면 null 로 보낸다.
      source_id: /^\d+$/.test(target.sourceId) ? parseInt(target.sourceId, 10) : null,
      liked: next.liked,
      bookmarked: next.bookmarked,
      hidden: next.hidden
    }).then(function (saved) {
      // 서버가 확정한 값(전부 false 면 행 삭제)을 그대로 따른다.
      applyFeedback(target, saved);
    }).catch(function (error) {
      applyFeedback(target, before);
      toast(error && error.message ? error.message : "반응을 저장하지 못했습니다.", "error");
    });
  }

  // ------------------------------------------------- booru tag panel

  function tagCategoryLabel(category) {
    var key = String(category || "").trim().toLowerCase();
    return TAG_CATEGORY_LABEL[key] || String(category || "");
  }

  // 로드된 아이템의 tag_groups 를 카테고리별로 모은다. 카테고리가 없는 기록(평면
  // 태그만 있는 gelbooru·rule34.paheal 폴백 등)이 있으면 카테고리를 지어내지 않고
  // 라벨 없는 하나의 칩 묶음으로만 보여준다.
  function collectTagGroups() {
    var grouped = {};
    var flat = {};
    var hasGroups = false;
    state.items.forEach(function (item) {
      var groups = item && item.tag_groups;
      if (groups && typeof groups === "object") {
        Object.keys(groups).forEach(function (key) {
          var tags = groups[key];
          if (!Array.isArray(tags) || !tags.length) {
            return;
          }
          hasGroups = true;
          var bucket = grouped[key] || (grouped[key] = {});
          tags.forEach(function (tag) {
            var text = String(tag || "").trim();
            if (text) {
              bucket[text] = true;
            }
          });
        });
      }
      ((item && item.tags) || []).forEach(function (tag) {
        var text = String(tag || "").trim();
        if (text) {
          flat[text] = true;
        }
      });
    });
    var result = [];
    if (hasGroups) {
      Object.keys(grouped).sort().forEach(function (key) {
        result.push({
          key: key,
          label: tagCategoryLabel(key),
          tags: Object.keys(grouped[key]).sort().slice(0, TAG_GROUP_CAP)
        });
      });
    } else {
      var tags = Object.keys(flat).sort();
      if (tags.length) {
        result.push({ key: "", label: "", tags: tags.slice(0, TAG_GROUP_CAP) });
      }
    }
    return result;
  }

  function renderTagPanel() {
    var panel = byId("brTagPanel");
    var workspace = byId("brWorkspace");
    var show = state.layout === "booru";
    if (workspace) {
      workspace.classList.toggle("has-tags", show);
    }
    if (!panel) {
      return;
    }
    panel.classList.toggle("hidden", !show);
    if (!show) {
      panel.innerHTML = "";
      return;
    }
    var groups = collectTagGroups();
    if (!groups.length) {
      panel.innerHTML = '<p class="br-tag-empty">표시할 태그가 없습니다.</p>';
      return;
    }
    var html = '<div class="br-tag-panel-head">' +
      '<span class="br-tag-panel-title">태그 필터</span>' +
      (state.tag
        ? '<button class="btn btn-sm" type="button" data-br-tag-clear>필터 해제</button>'
        : "") +
      "</div>";
    html += groups.map(function (group) {
      var chips = group.tags.map(function (tag) {
        var active = state.tag &&
          String(tag).toLowerCase() === String(state.tag).toLowerCase();
        return '<button class="br-tag-btn' + (active ? " is-active" : "") + '" type="button"' +
          ' data-br-tag="' + esc(tag) + '">#' + esc(tag) + "</button>";
      }).join("");
      return '<section class="br-tag-group">' +
        (group.label ? '<h3 class="br-tag-cat">' + esc(group.label) + "</h3>" : "") +
        '<div class="br-tag-chips">' + chips + "</div>" +
      "</section>";
    }).join("");
    panel.innerHTML = html;
  }

  // 툴바의 활성 태그 칩 + 해제 버튼 (#brToolbarExtra).
  function renderTagFilterChip() {
    var extra = byId("brToolbarExtra");
    if (!extra) {
      return;
    }
    if (!state.tag) {
      extra.innerHTML = "";
      return;
    }
    extra.innerHTML = '<span class="br-chip br-tag-active">태그 #' + esc(state.tag) + "</span>" +
      '<button class="btn btn-sm" type="button" data-br-tag-clear>필터 해제</button>';
  }

  function applyTagFilter(tag) {
    var text = String(tag || "").trim();
    if (!text) {
      return;
    }
    state.tag = text;
    closeDetailAndClearHash();
    renderTagPanel();
    renderTagFilterChip();
    load(true);
  }

  function clearTagFilter() {
    if (!state.tag) {
      return;
    }
    state.tag = "";
    closeDetailAndClearHash();
    renderTagPanel();
    renderTagFilterChip();
    load(true);
  }

  // --------------------------------------------------------- board table

  function rowHtml(item) {
    var date = dateCell(item.date);
    var mediaCount = parseInt(item.media_count, 10) || 0;
    var total = parseInt(item.comment_total, 10) || 0;
    var collected = parseInt(item.comments_collected, 10) || 0;
    var recommend = parseInt(item.recommend, 10) || 0;
    var views = parseInt(item.views, 10) || 0;
    // 행/카드는 렌더 시점의 state 로 «본 글» 과 추천 이유를 스스로 계산한다.
    var seen = state.seenMap && state.seenMap[item.source_id + ":" + item.post_id];
    var reason = state.sort === "foryou" && item.feed_reason
      ? '<span class="br-chip br-reason-chip' +
        (item.feed_reason === "취향" ? " is-taste" : "") + '">' +
        esc(item.feed_reason) + "</span>"
      : "";
    // 피드백 버튼은 카드 렌더러를 최소 샌드박스에서 추출해 실행하는 계약 하네스에서도
    // 깨지지 않도록 존재 여부를 먼저 확인한다(없으면 버튼 없이 그린다).
    var fbActions = typeof feedbackActionsHtml === "function"
      ? feedbackActionsHtml(item, true)
      : "";

    var badges = reason;
    if (mediaCount > 0) {
      badges += '<span class="br-media-badge">🖼 ' + esc(mediaCount) + "</span>";
    }
    if (total > 0 || collected > 0) {
      var label = collected > 0 && total > collected
        ? "[" + collected + "/" + total + "]"
        : "[" + (total || collected) + "]";
      badges += '<span class="br-comment-badge">' + esc(label) + "</span>";
    }

    var uid = String(item.author_id || "").trim();
    var ip = String(item.author_ip || "").trim();

    return '<tr class="br-item br-board-row' + (seen ? " is-seen" : "") +
      '" role="button" tabindex="0"' +
      ' data-source-id="' + esc(item.source_id) + '" data-post-id="' + esc(item.post_id) + '">' +
      '<td class="br-col-num">' + esc(item.post_id) + "</td>" +
      '<td class="br-col-title">' +
        '<div class="br-title-wrap">' +
          '<span class="br-title-text">' + esc(item.title || "(제목 없음)") + "</span>" +
          (badges ? '<span class="br-badges">' + badges + "</span>" : "") +
        "</div>" +
        fbActions +
      "</td>" +
      '<td class="br-col-author">' +
        '<div class="br-author-cell">' +
          '<span class="br-author-name">' + esc(authorLabel(item)) + "</span>" +
          (uid ? '<span class="br-gonik-dot" title="고정닉" aria-hidden="true"></span>' : "") +
          (ip ? '<span class="br-author-ip">(' + esc(ip) + ")</span>" : "") +
        "</div>" +
      "</td>" +
      '<td class="br-col-date" title="' + esc(date.title) + '">' + esc(date.label) + "</td>" +
      '<td class="br-col-views">' + esc(views) + "</td>" +
      '<td class="br-col-recommend"><span class="br-recommend' +
        (recommend > 0 ? " is-hot" : "") + '">' + esc(recommend) + "</span></td>" +
      "</tr>";
  }

  // ------------------------------------------------- timeline/gallery cards

  function cardHtml(item) {
    if (state.layout === "mixed") {
      // 이종 레이아웃 혼합: 통합 피드(기본) ↔ 통합 그리드 수동 전환.
      return state.mixedView === "grid" ? mixedGridCardHtml(item) : mixedFeedCardHtml(item);
    }
    if (state.layout === "booru") {
      // booru 는 갤러리와 같은 썸네일 카드(등급·지표 유지)를 그리드에서 쓴다.
      return galleryCardHtml(item, "br-card-booru");
    }
    if (state.layout === "episode") {
      return episodeCardHtml(item);
    }
    return state.layout === "gallery" ? galleryCardHtml(item) : timelineCardHtml(item);
  }

  // 통합 피드 카드 — 사이트 배지 + 작성자/날짜 + 제목·본문 미리보기 + 미디어 + 지표.
  // 여러 사이트를 시간순으로 섞어도 한눈에 출처를 알 수 있게 배지를 맨 앞에 둔다.
  function mixedFeedCardHtml(item) {
    var date = dateCell(item.date);
    var title = String(item.title || "").trim();
    var body = String(item.body || item.preview || "").trim();
    var handle = handleLabel(item);
    var seen = state.seenMap && state.seenMap[item.source_id + ":" + item.post_id];
    var reason = state.sort === "foryou" && item.feed_reason
      ? '<span class="br-chip br-reason-chip' +
        (item.feed_reason === "취향" ? " is-taste" : "") + '">' +
        esc(item.feed_reason) + "</span>"
      : "";
    // 피드백 버튼은 카드 렌더러를 최소 샌드박스에서 추출해 실행하는 계약 하네스에서도
    // 깨지지 않도록 존재 여부를 먼저 확인한다(없으면 버튼 없이 그린다).
    var fbActions = typeof feedbackActionsHtml === "function"
      ? feedbackActionsHtml(item, true)
      : "";
    var thumb = item.thumbnail
      ? '<img class="br-card-thumb" alt="' + esc(title) + '" loading="lazy" decoding="async"' +
        ' data-media-path="' + esc(item.thumbnail) + '">'
      : "";
    var text = body
      ? '<p class="br-card-body">' + esc(body) + "</p>"
      : (title ? "" : '<p class="br-card-body is-empty">#' + esc(item.post_id) + "</p>");
    return '<article class="br-item br-card br-card-mixed-feed' + (seen ? " is-seen" : "") +
      '" role="button" tabindex="0"' +
      ' data-source-id="' + esc(item.source_id) + '" data-post-id="' + esc(item.post_id) + '">' +
      '<div class="br-card-head">' +
        sitePillHtml(item) +
        reason +
        '<span class="br-card-author">' + esc(authorLabel(item)) + "</span>" +
        (handle ? '<span class="br-card-handle">@' + esc(handle) + "</span>" : "") +
        '<span class="br-card-date" title="' + esc(date.title) + '">' + esc(date.label) + "</span>" +
      "</div>" +
      (title ? '<p class="br-card-title">' + esc(title) + "</p>" : "") +
      (thumb
        ? '<div class="br-card-media">' + thumb + ratingBadge(item) + cardMediaBadge(item) + "</div>"
        : "") +
      text +
      tagsHtml(item) +
      metricChipsHtml(item) +
      fbActions +
    "</article>";
  }

  // 통합 그리드 카드 — 갤러리 타일과 같은 그리드. 썸네일이 없는 글은 깨진 빈 타일 대신
  // 제목·본문 미리보기 박스(.br-card-text-preview)로 그린다.
  function mixedGridCardHtml(item) {
    var date = dateCell(item.date);
    var title = String(item.title || "").trim();
    var body = String(item.body || item.preview || "").trim();
    var seen = state.seenMap && state.seenMap[item.source_id + ":" + item.post_id];
    var reason = state.sort === "foryou" && item.feed_reason
      ? '<span class="br-chip br-reason-chip' +
        (item.feed_reason === "취향" ? " is-taste" : "") + '">' +
        esc(item.feed_reason) + "</span>"
      : "";
    // 피드백 버튼은 카드 렌더러를 최소 샌드박스에서 추출해 실행하는 계약 하네스에서도
    // 깨지지 않도록 존재 여부를 먼저 확인한다(없으면 버튼 없이 그린다).
    var fbActions = typeof feedbackActionsHtml === "function"
      ? feedbackActionsHtml(item, true)
      : "";
    var thumb = item.thumbnail
      ? '<img class="br-card-thumb" alt="' + esc(title || body) + '" loading="lazy"' +
        ' decoding="async" data-media-path="' + esc(item.thumbnail) + '">'
      : "";
    var preview = "";
    if (!thumb) {
      if (title) {
        preview += '<p class="br-card-title">' + esc(title) + "</p>";
      }
      preview += '<p class="br-card-text-preview' + (body ? "" : " is-empty") + '">' +
        esc(body || "#" + item.post_id) + "</p>";
    }
    return '<article class="br-item br-card br-card-mixed-grid' + (seen ? " is-seen" : "") +
      '" role="button" tabindex="0"' +
      ' data-source-id="' + esc(item.source_id) + '" data-post-id="' + esc(item.post_id) + '">' +
      '<div class="br-card-head">' +
        sitePillHtml(item) +
        reason +
        '<span class="br-card-date" title="' + esc(date.title) + '">' + esc(date.label) + "</span>" +
      "</div>" +
      (thumb
        ? '<div class="br-card-media">' + thumb + ratingBadge(item) + cardMediaBadge(item) + "</div>"
        : preview) +
      (thumb && title ? '<p class="br-card-title">' + esc(title) + "</p>" : "") +
      tagsHtml(item) +
      metricChipsHtml(item) +
      fbActions +
    "</article>";
  }

  function cardMediaBadge(item) {
    var count = parseInt(item.media_count, 10) || 0;
    return count > 1 ? '<span class="br-media-badge">🖼 ' + esc(count) + "</span>" : "";
  }

  function timelineCardHtml(item) {
    var date = dateCell(item.date);
    var body = String(item.body || item.preview || "").trim();
    var handle = handleLabel(item);
    var seen = state.seenMap && state.seenMap[item.source_id + ":" + item.post_id];
    var reason = state.sort === "foryou" && item.feed_reason
      ? '<span class="br-chip br-reason-chip' +
        (item.feed_reason === "취향" ? " is-taste" : "") + '">' +
        esc(item.feed_reason) + "</span>"
      : "";
    // 피드백 버튼은 카드 렌더러를 최소 샌드박스에서 추출해 실행하는 계약 하네스에서도
    // 깨지지 않도록 존재 여부를 먼저 확인한다(없으면 버튼 없이 그린다).
    var fbActions = typeof feedbackActionsHtml === "function"
      ? feedbackActionsHtml(item, true)
      : "";
    var thumb = item.thumbnail
      ? '<img class="br-card-thumb" alt="" loading="lazy" decoding="async"' +
        ' data-media-path="' + esc(item.thumbnail) + '">'
      : "";
    return '<article class="br-item br-card br-card-timeline' + (seen ? " is-seen" : "") +
      '" role="button" tabindex="0"' +
      ' data-source-id="' + esc(item.source_id) + '" data-post-id="' + esc(item.post_id) + '">' +
      (thumb ? '<div class="br-card-media">' + thumb + cardMediaBadge(item) + "</div>" : "") +
      '<div class="br-card-main">' +
        '<div class="br-card-head">' +
          sitePillHtml(item) +
          reason +
          '<span class="br-card-author">' + esc(authorLabel(item)) + "</span>" +
          (handle ? '<span class="br-card-handle">@' + esc(handle) + "</span>" : "") +
          '<span class="br-card-date" title="' + esc(date.title) + '">' + esc(date.label) + "</span>" +
        "</div>" +
        (body
          ? '<p class="br-card-body">' + esc(body) + "</p>"
          : '<p class="br-card-body is-empty">#' + esc(item.post_id) + "</p>") +
        metricChipsHtml(item) +
        fbActions +
      "</div>" +
    "</article>";
  }

  // variant 는 카드 클래스 접미어(갤러리는 br-card-gallery, booru 는 br-card-booru).
  function galleryCardHtml(item, variant) {
    var date = dateCell(item.date);
    var title = String(item.title || item.body || "").trim() || "#" + item.post_id;
    var seen = state.seenMap && state.seenMap[item.source_id + ":" + item.post_id];
    var reason = state.sort === "foryou" && item.feed_reason
      ? '<span class="br-chip br-reason-chip' +
        (item.feed_reason === "취향" ? " is-taste" : "") + '">' +
        esc(item.feed_reason) + "</span>"
      : "";
    // 피드백 버튼은 카드 렌더러를 최소 샌드박스에서 추출해 실행하는 계약 하네스에서도
    // 깨지지 않도록 존재 여부를 먼저 확인한다(없으면 버튼 없이 그린다).
    var fbActions = typeof feedbackActionsHtml === "function"
      ? feedbackActionsHtml(item, true)
      : "";
    var thumb = item.thumbnail
      ? '<img class="br-card-thumb" alt="' + esc(title) + '" loading="lazy" decoding="async"' +
        ' data-media-path="' + esc(item.thumbnail) + '">'
      : '<div class="br-card-thumb is-empty" aria-hidden="true">🖼</div>';
    return '<article class="br-item br-card ' + (variant || "br-card-gallery") +
      (seen ? " is-seen" : "") + '" role="button" tabindex="0"' +
      ' data-source-id="' + esc(item.source_id) + '" data-post-id="' + esc(item.post_id) + '">' +
      '<div class="br-card-media">' + thumb + ratingBadge(item) + cardMediaBadge(item) + "</div>" +
      '<div class="br-card-main">' +
        '<p class="br-card-title">' + esc(title) + "</p>" +
        '<div class="br-card-head">' +
          sitePillHtml(item) +
          reason +
          '<span class="br-card-author">' + esc(authorLabel(item)) + "</span>" +
          '<span class="br-card-date" title="' + esc(date.title) + '">' + esc(date.label) + "</span>" +
        "</div>" +
        tagsHtml(item) +
        metricChipsHtml(item) +
        fbActions +
      "</div>" +
    "</article>";
  }

  // --------------------------------------------- episode cards (naverwebtoon)

  // 회차 라벨: 작품명 · N화 — 부제. 회차 메타가 빈 인덱스 폴백은 #post_id 로 폴백.
  function episodeTitle(item) {
    var comic = String(item.comic || "").trim();
    var episode = String(item.episode || "").trim();
    var title = String(item.title || "").trim();
    var head = [];
    if (comic) {
      head.push(comic);
    }
    if (episode) {
      head.push(episode + "화");
    }
    var label = head.join(" · ");
    if (title) {
      return label ? label + " — " + title : title;
    }
    return label || "#" + item.post_id;
  }

  function episodeCardHtml(item) {
    var date = dateCell(item.date);
    var title = episodeTitle(item);
    var seen = state.seenMap && state.seenMap[item.source_id + ":" + item.post_id];
    var reason = state.sort === "foryou" && item.feed_reason
      ? '<span class="br-chip br-reason-chip' +
        (item.feed_reason === "취향" ? " is-taste" : "") + '">' +
        esc(item.feed_reason) + "</span>"
      : "";
    // 피드백 버튼은 카드 렌더러를 최소 샌드박스에서 추출해 실행하는 계약 하네스에서도
    // 깨지지 않도록 존재 여부를 먼저 확인한다(없으면 버튼 없이 그린다).
    var fbActions = typeof feedbackActionsHtml === "function"
      ? feedbackActionsHtml(item, true)
      : "";
    var thumb = item.thumbnail
      ? '<img class="br-card-thumb" alt="' + esc(title) + '" loading="lazy" decoding="async"' +
        ' data-media-path="' + esc(item.thumbnail) + '">'
      : '<div class="br-card-thumb is-empty" aria-hidden="true">🖼</div>';
    return '<article class="br-item br-card br-card-episode' + (seen ? " is-seen" : "") +
      '" role="button" tabindex="0"' +
      ' data-source-id="' + esc(item.source_id) + '" data-post-id="' + esc(item.post_id) + '">' +
      '<div class="br-card-media">' + thumb + cardMediaBadge(item) + "</div>" +
      '<div class="br-card-main">' +
        '<p class="br-card-title">' + esc(title) + "</p>" +
        '<div class="br-card-head">' +
          sitePillHtml(item) +
          reason +
          '<span class="br-card-author">' + esc(authorLabel(item)) + "</span>" +
          '<span class="br-card-date" title="' + esc(date.title) + '">' + esc(date.label) + "</span>" +
        "</div>" +
        metricChipsHtml(item) +
        fbActions +
      "</div>" +
    "</article>";
  }

  function render() {
    var isBoard = state.layout === "board";
    // «안 본 글» 필터가 켜져 있으면 이미 본 글을 빼고 그린다(지우지 않고 숨기기만).
    var shown = visibleItems(state.items);
    var boardWrap = byId("brList");
    var cards = byId("brCards");
    if (boardWrap) {
      boardWrap.classList.toggle("hidden", !isBoard);
    }
    if (cards) {
      cards.classList.toggle("hidden", isBoard);
      if (!isBoard) {
        cards.innerHTML = shown.map(cardHtml).join("");
        if (window.API && window.API.attachImages) {
          window.API.attachImages(cards);
        }
      }
    }
    if (isBoard) {
      var body = byId("brListBody");
      if (body) {
        body.innerHTML = shown.map(rowHtml).join("");
      }
    }
    var empty = byId("brEmpty");
    if (empty) {
      empty.classList.toggle("hidden", shown.length > 0);
      if (!state.loaded) {
        empty.textContent = "글 기록이 없습니다. 수집이 한 번 돌면 채워집니다.";
      } else if (!shown.length && state.unseenOnly && state.items.length) {
        empty.textContent = "안 본 글이 없습니다. «안 본 글» 을 끄면 이미 본 글도 보입니다.";
      } else {
        empty.textContent = "조건에 맞는 글 기록이 없습니다.";
      }
    }
    // «더 보기» 버튼·무한 스크롤 센서 표시는 syncInfiniteUI 가 담당한다.
    syncInfiniteUI();
    renderCount();
    renderTagPanel();
    renderTagFilterChip();
    syncFeedControls();
    markSelected();
  }

  function markSelected() {
    var rows = document.querySelectorAll("#brList .br-item, #brCards .br-item");
    Array.prototype.forEach.call(rows, function (row) {
      var same = state.selected &&
        String(row.getAttribute("data-source-id")) === String(state.selected.sourceId) &&
        String(row.getAttribute("data-post-id")) === String(state.selected.postId);
      row.classList.toggle("is-selected", Boolean(same));
      row.setAttribute("aria-current", same ? "true" : "false");
    });
  }

  // -------------------------------------------------------------- detail

  // Index-only rows can still have a video filename while their URL is the
  // thumbnail endpoint. That endpoint returns an image, never a playable video;
  // keep it in the image/lightbox path until the backend returns /media/0.
  function isThumbnailMediaUrl(path) {
    return /(?:^|\/)api\/posts\/\d+\/thumbnail(?:[/?#]|$)/i.test(String(path || ""));
  }

  function isVideoMedia(entry, path, name) {
    var label = String(name || path || "").replace(/[?#].*$/, "").trim();
    var declared = String((entry && (entry.type || entry.media_type)) || "").toLowerCase();
    var declaredVideo = declared.indexOf("video") === 0;
    return Boolean(path) && (declaredVideo || VIDEO_EXT.test(label)) &&
      !isThumbnailMediaUrl(path);
  }

  function mediaHtml(detail) {
    var media = detail.media || [];
    if (!media.length) {
      return "";
    }
    return '<div class="br-media">' + media.map(function (entry, index) {
      entry = entry || {};
      var path = String(entry.url || "");
      var name = String(entry.name || "");
      if (isVideoMedia(entry, path, name)) {
        return '<figure class="br-media-item">' +
          '<video class="br-media-video" controls preload="metadata"' +
            ' data-media-path="' + esc(path) + '" aria-label="' + esc(name) + '"></video>' +
          (name ? '<figcaption class="br-media-name">' + esc(name) + "</figcaption>" : "") +
          "</figure>";
      }
      // A thumbnail fallback stays an <img>, so the existing MediaLightbox
      // image-list contract is unchanged (videos never enter that list).
      return '<figure class="br-media-item">' +
        '<img class="br-media-img" alt="' + esc(name) + '" loading="lazy"' +
          ' data-media-path="' + esc(path) + '" data-media-name="' + esc(name) + '"' +
          ' data-media-index="' + esc(index) + '">' +
        (name ? '<figcaption class="br-media-name">' + esc(name) + "</figcaption>" : "") +
        "</figure>";
    }).join("") + "</div>";
  }

  function commentsHtml(detail) {
    var comments = detail.comments || [];
    var total = parseInt(detail.comment_total, 10) || 0;
    var head = '<div class="br-comments-head">댓글 ' + esc(comments.length) +
      (total > comments.length ? " / " + esc(total) : "") + "</div>";
    if (!comments.length) {
      return head + '<p class="br-comments-empty">기록된 댓글이 없습니다.</p>';
    }
    var rows = comments.map(function (comment) {
      var depth = Math.min(Math.max(0, parseInt(comment.depth, 10) || 0), MAX_DEPTH);
      var classes = "br-comment";
      if (depth > 0) {
        classes += " is-reply";
      }
      if (comment.deleted) {
        classes += " is-deleted";
      }
      return '<li class="' + classes + '" style="--br-depth:' + depth + '">' +
        '<div class="br-comment-head">' +
          (depth > 0 ? '<span class="br-comment-arrow" aria-hidden="true">↳</span>' : "") +
          '<span class="br-comment-author">' + esc(commentAuthor(comment)) + "</span>" +
          (comment.dccon && !comment.deleted ? '<span class="br-dccon-badge">디시콘</span>' : "") +
          '<span class="br-comment-date">' + esc(String(comment.date || "")) + "</span>" +
        "</div>" +
        '<div class="br-comment-text">' + esc(commentText(comment)) + "</div>" +
        "</li>";
    }).join("");
    return head + '<ul class="br-comments">' + rows + "</ul>";
  }

  // The server pins prev/next to the latest-first order of the same source. An
  // explicit null means "no neighbour"; only an absent field may be reconstructed
  // from the loaded rows (the fields are not interchangeable with missing data).
  function hasOwnField(object, field) {
    return Object.prototype.hasOwnProperty.call(object, field);
  }

  function serverNavTarget(detail, field) {
    var postId = detail[field];
    if (postId === null || postId === undefined || postId === "") {
      return null;
    }
    return { sourceId: detail.source_id, postId: postId };
  }

  function navTargets(detail) {
    var sourceId = detail.source_id;
    var prevProvided = hasOwnField(detail, "prev_post_id");
    var nextProvided = hasOwnField(detail, "next_post_id");
    var prev = prevProvided ? serverNavTarget(detail, "prev_post_id") : null;
    var next = nextProvided ? serverNavTarget(detail, "next_post_id") : null;
    if (prevProvided && nextProvided) {
      return { prev: prev, next: next };
    }
    var index = -1;
    for (var i = 0; i < state.items.length; i += 1) {
      if (String(state.items[i].source_id) === String(sourceId) &&
          String(state.items[i].post_id) === String(detail.post_id)) {
        index = i;
        break;
      }
    }
    if (index < 0) {
      return { prev: prev, next: next };
    }
    if (!prevProvided && index > 0) {
      prev = {
        sourceId: state.items[index - 1].source_id,
        postId: state.items[index - 1].post_id
      };
    }
    if (!nextProvided && index < state.items.length - 1) {
      next = {
        sourceId: state.items[index + 1].source_id,
        postId: state.items[index + 1].post_id
      };
    }
    return { prev: prev, next: next };
  }

  // withBack 는 episode 레이아웃의 "목록으로" 버튼을 단다(상세 닫기 = 목록 복귀).
  // item 은 상세 응답이며, 있으면 액션 줄 맨 앞에 좋아요·북마크·숨김 버튼을 붙인다
  // (숨김은 «숨김/숨김 해제» 텍스트라 닫기 ✕ 와 구분된다).
  function detailBarHtml(nav, url, sourceId, withBack, item) {
    return '<div class="br-detail-bar">' +
        '<div class="br-detail-nav">' +
          (withBack
            ? '<button class="btn btn-sm" type="button" data-br-back title="목록으로">≡ 목록</button>'
            : "") +
          '<button class="btn btn-sm" type="button" data-br-prev title="이전 글 (Alt+←)"' +
            (nav.prev ? "" : " disabled") + ">‹ 이전</button>" +
          '<button class="btn btn-sm" type="button" data-br-next title="다음 글 (Alt+→)"' +
            (nav.next ? "" : " disabled") + ">다음 ›</button>" +
        "</div>" +
        '<div class="br-detail-actions">' +
          (item && typeof feedbackActionsHtml === "function"
            ? feedbackActionsHtml(item, false)
            : "") +
          (url ? '<a class="btn btn-sm" href="' + esc(url) +
            '" target="_blank" rel="noopener noreferrer">원문 열기</a>' : "") +
          '<a class="btn btn-sm" href="' + esc(sourceEditHref(sourceId)) +
            '" title="소스 편집">소스 편집</a>' +
          '<button class="btn btn-sm br-detail-close" type="button" data-br-close' +
            ' title="닫기 (Esc)" aria-label="닫기">✕</button>' +
        "</div>" +
      "</div>";
  }

  // dcinside board 상세 — Phase 1 렌더를 그대로 유지.
  function boardDetailHtml(detail) {
    var author = detail.author || {};
    var authorName = String(author.name || author.id || "").trim() || "익명";
    var html = '<header class="br-detail-head">' +
        '<h2 class="br-detail-title">' + esc(detail.title || "(제목 없음)") + "</h2>" +
        '<div class="br-detail-meta">' +
          '<span class="br-detail-author">' + esc(authorName) +
            (author.id ? '<span class="br-gonik-badge">고닉</span>' : "") +
            (author.ip ? ' <span class="br-author-ip">(' + esc(author.ip) + ")</span>" : "") +
          "</span>" +
          '<span class="br-detail-stat">' + esc(fmtStamp(detail.date)) + "</span>" +
          '<span class="br-detail-stat">조회 ' + esc(detail.views || 0) + "</span>" +
          '<span class="br-detail-stat">추천 ' + esc(detail.recommend || 0) + "</span>" +
          (detail.dislike === null || detail.dislike === undefined
            ? ""
            : '<span class="br-detail-stat">비추 ' + esc(detail.dislike) + "</span>") +
          '<span class="br-detail-stat">댓글 ' + esc(detail.comment_total || 0) + "</span>" +
        "</div>" +
        (detail.collected_at
          ? '<div class="br-detail-collected">수집 ' + esc(fmtStamp(detail.collected_at)) + "</div>"
          : "") +
      "</header>";

    html += mediaHtml(detail);
    html += '<div class="br-detail-body">' + esc(detail.body || "(본문 없음)") + "</div>";
    html += commentsHtml(detail);
    return html;
  }

  // timeline/gallery 상세 — 정규화된 지표·태그·등급을 칩으로 그린다. 기록이 없는
  // post_index 폴백 상세(has_record:false)도 같은 틀로 그린다(본문·댓글은 비어 있음).
  function feedDetailHtml(detail) {
    var author = detail.author || {};
    var authorName = String(author.name || author.id || "").trim() || "익명";
    var handle = handleLabel(detail);
    var date = fmtStamp(detail.date);
    var isGallery = detail.layout === "gallery";
    var title = String(detail.title || "").trim();
    var body = String(detail.body || "").trim();

    var html = '<header class="br-detail-head br-detail-feed">' +
      (isGallery && title
        ? '<h2 class="br-detail-title">' + esc(title) + "</h2>"
        : "") +
      '<div class="br-detail-meta">' +
        '<span class="br-detail-author">' + esc(authorName) +
          (handle ? ' <span class="br-detail-handle">@' + esc(handle) + "</span>" : "") +
        "</span>" +
        (date && date !== "-" ? '<span class="br-detail-stat">' + esc(date) + "</span>" : "") +
        ratingBadge(detail) +
        (detail.sensitive ? '<span class="br-chip is-sensitive">민감</span>' : "") +
      "</div>" +
      (!isGallery
        ? ""
        : (!title
            ? '<h2 class="br-detail-title">' + esc(authorName) + "</h2>"
            : "")) +
      metricChipsHtml(detail) +
      tagsHtml(detail) +
    "</header>";

    html += mediaHtml(detail);
    if (body) {
      html += '<div class="br-detail-body">' + esc(body) + "</div>";
    } else if (!isGallery) {
      html += '<div class="br-detail-body is-empty">#' + esc(detail.post_id) + "</div>";
    }
    if (detail.has_record === false) {
      html += '<p class="br-detail-note">글 기록 파일이 없어 색인 정보만 표시합니다.</p>';
    }
    // timeline/gallery 상세도 댓글을 렌더한다(보드 상세는 이미 commentsHtml 을 쓴다).
    var commentTotal = parseInt(detail.comment_total, 10) || 0;
    if ((detail.comments && detail.comments.length) || commentTotal > 0) {
      html += commentsHtml(detail);
    }
    return html;
  }

  // booru 상세의 카테고리별 태그. 클릭하면 그 태그로 목록 필터를 건다.
  // tag_groups 가 비어 있는 기록(평면 태그만)은 카테고리를 지어내지 않고 아무것도 렌더하지 않는다.
  function tagGroupsHtml(detail) {
    var groups = detail && detail.tag_groups;
    if (!groups || typeof groups !== "object") {
      return "";
    }
    var keys = Object.keys(groups).filter(function (key) {
      return Array.isArray(groups[key]) && groups[key].length;
    });
    if (!keys.length) {
      return "";
    }
    return '<div class="br-tag-groups">' + keys.map(function (key) {
      var chips = groups[key].map(function (tag) {
        return '<button class="br-tag-btn" type="button" data-br-tag="' + esc(tag) + '">' +
          "#" + esc(tag) + "</button>";
      }).join("");
      return '<section class="br-tag-group">' +
        '<h3 class="br-tag-cat">' + esc(tagCategoryLabel(key)) + "</h3>" +
        '<div class="br-tag-chips">' + chips + "</div>" +
      "</section>";
    }).join("") + "</div>";
  }

  // booru 상세 — 카테고리별 태그 + 기존 메타·미디어·댓글을 현재 detail pane 에.
  function booruDetailHtml(detail) {
    var author = detail.author || {};
    var authorName = String(author.name || author.id || "").trim() || "익명";
    var title = String(detail.title || "").trim();
    var body = String(detail.body || "").trim();
    var date = fmtStamp(detail.date);

    var html = '<header class="br-detail-head br-detail-feed">' +
      (title ? '<h2 class="br-detail-title">' + esc(title) + "</h2>" : "") +
      '<div class="br-detail-meta">' +
        '<span class="br-detail-author">' + esc(authorName) + "</span>" +
        (date && date !== "-" ? '<span class="br-detail-stat">' + esc(date) + "</span>" : "") +
        ratingBadge(detail) +
        (detail.sensitive ? '<span class="br-chip is-sensitive">민감</span>' : "") +
      "</div>" +
      metricChipsHtml(detail) +
      tagGroupsHtml(detail) +
    "</header>";

    html += mediaHtml(detail);
    if (body) {
      html += '<div class="br-detail-body">' + esc(body) + "</div>";
    }
    if (detail.has_record === false) {
      html += '<p class="br-detail-note">글 기록 파일이 없어 색인 정보만 표시합니다.</p>';
    }
    var commentTotal = parseInt(detail.comment_total, 10) || 0;
    if ((detail.comments && detail.comments.length) || commentTotal > 0) {
      html += commentsHtml(detail);
    }
    return html;
  }

  // episode 상세 — 회차 미디어를 카드 그리드가 아닌 세로 스크롤 뷰어로 렌더한다.
  // 이미지·동영상은 기존 mediaHtml 안전 처리를 재사용한다(MediaLightbox 계약 유지).
  function episodeDetailHtml(detail) {
    var author = detail.author || {};
    var authorName = String(author.name || author.id || "").trim() || "익명";
    var date = fmtStamp(detail.date);
    var body = String(detail.body || "").trim();

    var html = '<header class="br-detail-head br-detail-episode">' +
      '<h2 class="br-detail-title">' + esc(episodeTitle(detail)) + "</h2>" +
      '<div class="br-detail-meta">' +
        (detail.comic ? '<span class="br-chip">' + esc(detail.comic) + "</span>" : "") +
        (detail.episode ? '<span class="br-chip">회차 ' + esc(detail.episode) + "</span>" : "") +
        '<span class="br-detail-author">' + esc(authorName) + "</span>" +
        (date && date !== "-" ? '<span class="br-detail-stat">' + esc(date) + "</span>" : "") +
      "</div>" +
      metricChipsHtml(detail) +
    "</header>";

    var media = mediaHtml(detail);
    if (media) {
      html += '<div class="br-episode-viewer">' + media + "</div>";
    }
    if (body) {
      html += '<div class="br-detail-body">' + esc(body) + "</div>";
    }
    if (detail.has_record === false) {
      html += '<p class="br-detail-note">글 기록 파일이 없어 색인 정보만 표시합니다.</p>';
    }
    var commentTotal = parseInt(detail.comment_total, 10) || 0;
    if ((detail.comments && detail.comments.length) || commentTotal > 0) {
      html += commentsHtml(detail);
    }
    return html;
  }

  function renderDetail(detail) {
    var box = byId("brDetail");
    if (!box) {
      return;
    }
    var url = safeUrl(detail.post_url);
    var sourceId = detail.source_id === null || detail.source_id === undefined
      ? ""
      : String(detail.source_id);
    var nav = navTargets(detail);
    state.nav = nav;

    var content;
    if (detail.layout === "booru") {
      content = booruDetailHtml(detail);
    } else if (detail.layout === "episode") {
      content = episodeDetailHtml(detail);
    } else {
      content = detail.layout && detail.layout !== "board"
        ? feedDetailHtml(detail)
        : boardDetailHtml(detail);
    }

    box.innerHTML = detailBarHtml(nav, url, sourceId, detail.layout === "episode", detail) +
      content;
    box.scrollTop = 0;
    if (window.API && window.API.attachImages) {
      window.API.attachImages(box);
    }
  }

  function isCurrentDetailRequest(seq, sourceId, postId) {
    return seq === state.detailSeq && Boolean(state.selected) &&
      String(state.selected.sourceId) === String(sourceId) &&
      String(state.selected.postId) === String(postId);
  }

  // --------------------------------------------------- detail history

  // 상세 해시는 네임스페이스(#/post/<sourceId>/<postId>) 만 쓴다. 페어링 해시나 다른
  // 해시는 이 정규식에 걸리지 않으므로 읽히지도, 쓰이지도 않는다.
  function detailHash(sourceId, postId) {
    return "#/post/" + encodeURIComponent(String(sourceId)) + "/" +
      encodeURIComponent(String(postId));
  }

  function parseDetailHash(hash) {
    var match = /^#\/post\/([^/?#]+)\/([^/?#]+)$/.exec(String(hash || ""));
    if (!match) {
      return null;
    }
    var sourceId;
    var postId;
    try {
      sourceId = decodeURIComponent(match[1]);
      postId = decodeURIComponent(match[2]);
    } catch (error) {
      return null;
    }
    if (!sourceId || !postId) {
      return null;
    }
    return { sourceId: sourceId, postId: postId };
  }

  // history.state 시그니처. 우리가 pushState/replaceState 를 할 때마다 갱신해 두면,
  // popstate/hashchange 핸들러가 자기 자신의 쓰기에 반응하지 않고, 브라우저 Back/Forward
  // 탐색에만 반응한다(같은 탐색에 popstate·hashchange 가 둘 다 와도 한 번만 적용된다).
  var lastHistorySig = "";

  function historySignature() {
    var stateText;
    try {
      stateText = JSON.stringify(window.history.state);
    } catch (error) {
      stateText = String(window.history.state);
    }
    return String(window.location.hash || "") + "|" + stateText;
  }

  function markHistorySignature() {
    lastHistorySig = historySignature();
  }

  function openDetail(sourceId, postId, historyMode) {
    var seq = ++state.detailSeq;
    // historyMode: «push» 목록에서 상세 열기(하나의 entry 를 추가하고 brBrowseDetail 마커 기록),
    // «replace» 상세 안의 이전/다음·다른 행 이동(현재 detail entry 를 교체), 없으면 URL
    // 적용만(popstate·deep link).
    // replace 는 기존 entry 의 state 를 그대로 유지한다. deep link entry(history.state=null)
    // 에 마커를 씌우면 requestCloseDetail() 이 history.back() 을 타게 되어 목록이 아니라
    // 이전 entry 로 나가므로, 마커가 있는 entry(목록에서 열린 상세)는 마커를 유지하고
    // deep link entry 는 마커 없이(null) 유지한다.
    if (historyMode === "push") {
      window.history.pushState({ brBrowseDetail: true }, "", detailHash(sourceId, postId));
      markHistorySignature();
    } else if (historyMode === "replace") {
      var currentState = window.history.state;
      window.history.replaceState(currentState || null, "", detailHash(sourceId, postId));
      markHistorySignature();
    }
    state.selected = { sourceId: sourceId, postId: postId };
    state.detail = null;
    state.nav = { prev: null, next: null };
    var box = byId("brDetail");
    var workspace = byId("brWorkspace");
    if (workspace) {
      workspace.classList.add("has-detail");
    }
    if (box) {
      box.classList.remove("hidden");
      box.innerHTML = '<div class="br-detail-bar"><div class="br-detail-nav"></div>' +
        '<div class="br-detail-actions">' +
          '<button class="btn btn-sm br-detail-close" type="button" data-br-close' +
            ' title="닫기 (Esc)" aria-label="닫기">✕</button>' +
        "</div></div>" +
        '<p class="br-detail-loading">불러오는 중…</p>';
    }
    if (isDrawer()) {
      document.body.classList.add("br-lock-scroll");
    } else {
      document.body.classList.remove("br-lock-scroll");
    }
    markSelected();

    window.API.getBrowsePost(sourceId, postId).then(function (detail) {
      // Both identifiers and the request generation must match. In particular,
      // the same post id can exist under two different sources.
      if (!isCurrentDetailRequest(seq, sourceId, postId)) {
        return;
      }
      state.detail = detail;
      // 열어 본 글은 «안 본 글» 필터의 근거가 된다(localStorage 최근 2,000건).
      markPostSeen(sourceId, postId);
      renderDetail(detail);
    }).catch(function (error) {
      if (!isCurrentDetailRequest(seq, sourceId, postId)) {
        return;
      }
      if (box) {
        box.innerHTML = '<div class="br-detail-bar"><div class="br-detail-nav"></div>' +
          '<div class="br-detail-actions">' +
            '<button class="btn btn-sm br-detail-close" type="button" data-br-close' +
              ' title="닫기 (Esc)" aria-label="닫기">✕</button>' +
          "</div></div>" +
          '<p class="br-detail-loading">' +
          esc(error && error.message ? error.message : "글을 불러오지 못했습니다.") + "</p>";
      }
    });
  }

  function closeDetail() {
    // Invalidate an in-flight detail response even when the same post is reopened later.
    state.detailSeq += 1;
    state.selected = null;
    state.detail = null;
    state.nav = { prev: null, next: null };
    var box = byId("brDetail");
    if (box) {
      box.classList.add("hidden");
      box.innerHTML = "";
    }
    var workspace = byId("brWorkspace");
    if (workspace) {
      workspace.classList.remove("has-detail");
    }
    document.body.classList.remove("br-lock-scroll");
    markSelected();
    // 상세가 닫히면 센서가 다시 보이므로 자동 로딩을 재개한다.
    resetInfiniteObserver();
  }

  // X·Esc·episode «목록으로» 가 호출한다. 현재 entry 가 우리가 push 한 browse-detail
  // entry(history.state 마커 + detail 해시) 이면 history.back() 으로 목록 entry 로
  // 돌아가고, deep link entry(마커가 없는) 이면 페이지를 떠나지 않고 상세만 닫은 뒤
  // 해시를 replaceState 로 지운다.
  function requestCloseDetail() {
    var historyState = window.history.state;
    if (historyState && historyState.brBrowseDetail &&
        parseDetailHash(window.location.hash)) {
      window.history.back();
      return;
    }
    closeDetail();
    if (parseDetailHash(window.location.hash)) {
      window.history.replaceState(null, "",
        window.location.pathname + window.location.search);
      markHistorySignature();
    }
  }

  // 필터·사이트·검색·정렬 변경처럼 목록을 다시 로드할 때는 history.back() 을 쓰지 않는다
  // (이전 entry 가 다른 detail deep link 일 수 있다). 상세를 닫고, detail 해시가
  // 남았다면 같은 entry 에서 replaceState 로 지운다.
  function closeDetailAndClearHash() {
    closeDetail();
    if (parseDetailHash(window.location.hash)) {
      window.history.replaceState(null, "",
        window.location.pathname + window.location.search);
      markHistorySignature();
    }
  }

  // popstate/hashchange 가 적용하는 URL 상세 상태. push 를 하지 않고, 목록 items·필터·
  // offset·스크롤을 그대로 둔 채 상세만 열고 닫는다(load(true) 를 호출하지 않는다).
  function applyUrlDetail() {
    var sig = historySignature();
    if (sig === lastHistorySig) {
      return; // 우리가 방금 pushState/replaceState 했거나 중복 이벤트
    }
    markHistorySignature();
    var target = parseDetailHash(window.location.hash);
    if (target) {
      if (state.selected &&
          String(state.selected.sourceId) === String(target.sourceId) &&
          String(state.selected.postId) === String(target.postId)) {
        return; // 이미 같은 상세가 열려 있음
      }
      openDetail(target.sourceId, target.postId);
      return;
    }
    if (state.selected) {
      closeDetail(); // Back 이 detail 을 먼저 닫는다
    }
  }

  function bindHistory() {
    var onChange = function () {
      applyUrlDetail();
    };
    window.addEventListener("popstate", onChange);
    window.addEventListener("hashchange", onChange);
  }

  function stepDetail(delta) {
    var target = delta < 0 ? state.nav.prev : state.nav.next;
    if (!target) {
      return;
    }
    // 상세 안의 이전/다음은 현재 detail entry 를 교체한다(새 entry 를 추가하지 않는다).
    openDetail(target.sourceId, target.postId, "replace");
  }

  function openMedia(box, img) {
    if (!window.MediaLightbox || !window.MediaLightbox.open) {
      return;
    }
    state.lightboxSourceId = state.detail && state.detail.source_id !== null &&
      state.detail.source_id !== undefined ? state.detail.source_id : null;
    var images = box.querySelectorAll(".br-media-img");
    // 상세 응답의 site 가 정확하다(다중 선택에서는 state.site 가 빈 문자열이다).
    var siteLabel = (state.detail && state.detail.site) || state.site;
    var list = Array.prototype.map.call(images, function (node) {
      return {
        src: node.getAttribute("data-media-path") || "",
        site: siteLabel,
        uploader: state.detail ? authorLabel(state.detail) : "",
        when: state.detail ? fmtStamp(state.detail.date) : "",
        postUrl: state.detail ? safeUrl(state.detail.post_url) : "",
        sourceId: state.detail ? state.detail.source_id : null
      };
    }).filter(function (item) {
      return Boolean(item.src);
    });
    var index = Array.prototype.indexOf.call(images, img);
    window.MediaLightbox.open(list, index < 0 ? 0 : index);
  }

  // /browse/ ends with a slash, so the browser resolves ./?source= against
  // /browse/ itself and the DB deep link is never reached — step up one level
  // with ../ instead. /browse (no trailing slash) and /browse.html resolve ./
  // against the parent directory, so they keep ./ . Relay mounts
  // (/h/<host>/browse/) stay inside the same deployment because the segment
  // is relative to the current path.
  function sourceEditHref(sourceId) {
    var pathname = String((window.location && window.location.pathname) || "");
    var prefix = /\/browse\/$/.test(pathname) ? "../?source=" : "./?source=";
    return prefix + encodeURIComponent(String(sourceId)) + "&edit=1";
  }

  function bindLightboxSourceEdit() {
    var box = byId("imageLightbox");
    if (!box) {
      return;
    }
    // browse.html is an independent document and has no Modals instance. Keep
    // the shared lightbox markup intact, but handle its source button here and
    // use the same app-relative deep link as the recommend page. Capture phase
    // stops db.js's Modals-only handler from also receiving this click.
    box.addEventListener("click", function (event) {
      var action = event.target.closest ? event.target.closest("[data-lb='source']") : null;
      if (!action) {
        return;
      }
      var sourceId = state.lightboxSourceId;
      if (sourceId === null || sourceId === undefined || sourceId === "") {
        sourceId = state.detail ? state.detail.source_id : "";
      }
      if (sourceId === null || sourceId === undefined || sourceId === "") {
        return;
      }
      event.preventDefault();
      if (event.stopImmediatePropagation) {
        event.stopImmediatePropagation();
      } else {
        event.stopPropagation();
      }
      if (window.MediaLightbox && window.MediaLightbox.close) {
        window.MediaLightbox.close();
      }
      window.location.href = sourceEditHref(sourceId);
    }, true);
  }

  // ---------------------------------------------------------------- load

  // 썸네일·상세 이미지가 404 등으로 실패하면 깨진 이미지 아이콘 대신 빈 타일을 그린다.
  // API.attachImages 가 src 를 채운 뒤 실패하는 이벤트라 error 는 버블링되지 않아
  // 캡처 단계에서 잡는다. 라이트박스(#imageLightbox) 이미지는 이 범위에서 제외해
  // MediaLightbox 계약을 유지한다. 실패한 상세 이미지는 라이트박스 목록에서도 빠진다.
  function bindImageFallback() {
    document.addEventListener("error", function (event) {
      var img = event.target;
      if (!img || img.tagName !== "IMG" || img.classList.contains("is-broken")) {
        return;
      }
      if (!img.closest("#brStage") && !img.closest("#brDetail")) {
        return;
      }
      img.classList.add("is-broken");
      var tile = document.createElement("div");
      tile.className = "br-card-thumb is-empty";
      tile.setAttribute("aria-hidden", "true");
      tile.textContent = "🖼";
      if (img.parentNode) {
        img.parentNode.replaceChild(tile, img);
      }
    }, true);
  }

  // 목록 로딩 인디케이터(#brLoading) 표시/숨김과 #brStage aria-busy 를 관리한다.
  // reset(처음·새로고침·필터 변경)과 more(다음 페이지)를 구분해 문구를 바꾼다.
  function setListLoading(visible, isMore) {
    var loading = byId("brLoading");
    if (loading) {
      loading.classList.toggle("hidden", !visible);
      var text = loading.querySelector(".br-loading-text");
      if (text) {
        text.textContent = isMore ? "다음 목록을 불러오는 중…" : "목록을 불러오는 중…";
      }
    }
    var stage = byId("brStage");
    if (stage) {
      if (visible) {
        stage.setAttribute("aria-busy", "true");
      } else {
        stage.removeAttribute("aria-busy");
      }
    }
  }

  // 새로고침·더 보기 버튼을 busy 동안 disabled 한다. render() 가 items >= total
  // 에 따른 hidden 클래스는 별도로 관리하므로 disabled 와 충돌하지 않는다.
  function setListButtonsDisabled(disabled) {
    var refresh = byId("brRefreshBtn");
    var more = byId("brMoreBtn");
    if (refresh) {
      refresh.disabled = disabled;
    }
    if (more) {
      more.disabled = disabled;
    }
  }

  // ------------------------------------------------------- infinite scroll

  var infiniteObserver = null;

  // «더 보기» 버튼(#brMoreBtn) 과 IntersectionObserver 가 공유하는 다음 페이지 요청.
  // state.loaded · !state.busy · items.length < total · 상세/라이트박스 닫힘 만 요청한다.
  function loadMore() {
    if (!state.loaded || state.busy || state.items.length >= state.total) {
      return window.Promise.resolve();
    }
    if (state.selected || mediaLightboxOpen()) {
      // 상세 드로어·라이트박스 열림 중에는 자동 로딩을 일시정지한다.
      return window.Promise.resolve();
    }
    state.offset = state.items.length;
    return load(false);
  }

  // 센서·«더 보기» 버튼 표시 상태. 목록 끝(items >= total) 과 빈 페이지 반복(stalled)
  // 에서는 센서를 숨기고, stalled 중에도 «더 보기» 는 수동 재시도로 남긴다.
  function syncInfiniteUI() {
    var hasMore = state.loaded && state.items.length < state.total;
    var sentinel = byId("brInfiniteSentinel");
    if (sentinel) {
      sentinel.classList.toggle("hidden", !hasMore || state.stalled);
    }
    var more = byId("brMoreBtn");
    if (more) {
      more.classList.toggle("hidden", !hasMore);
    }
  }

  // IntersectionObserver 재연결. observe() 직후 현재 교차 상태를 바로 통지하므로,
  // 로드 완료·상세 닫기 직후에 호출하면 센서가 여전히 보이는 동안 다음 페이지를 이어서
  // 받아온다(Twitter 식 viewport 채우기). IntersectionObserver 가 없는 브라우저는
  // disconnect 만 하고 #brMoreBtn 수동 버튼 폴백만 남긴다.
  function resetInfiniteObserver() {
    if (infiniteObserver) {
      infiniteObserver.disconnect();
      infiniteObserver = null;
    }
    var sentinel = byId("brInfiniteSentinel");
    if (!sentinel || typeof window.IntersectionObserver !== "function") {
      return;
    }
    infiniteObserver = new window.IntersectionObserver(function (entries) {
      for (var i = 0; i < entries.length; i += 1) {
        if (!entries[i].isIntersecting) {
          continue;
        }
        if (state.stalled) {
          return; // 빈 페이지가 반복되면 자동 로딩 정지 — «더 보기» 수동 재시도만
        }
        loadMore();
        return;
      }
    }, { rootMargin: "600px 0px", threshold: 0 });
    infiniteObserver.observe(sentinel);
  }

  // append(load(false)) 렌더: 기존 행/카드·이미지 노드·스크롤 위치를 유지하고
  // 새 행/카드만 붙인다. API.attachImages 는 새 카드에만 호출한다(보드 행은 이미지가 없음).
  function renderAppend(newItems) {
    if (state.unseenOnly) {
      // 안 본 글 필터가 켜져 있으면 붙인 뒤 일부를 숨기는 대신 전체를 다시 그린다
      // (보충 로드는 최대 UNSEEN_AUTO_FILL_MAX 회라 다시 그리는 비용이 작다).
      render();
      return;
    }
    var isBoard = state.layout === "board";
    if (isBoard) {
      var body = byId("brListBody");
      if (body && newItems.length) {
        body.insertAdjacentHTML("beforeend", newItems.map(rowHtml).join(""));
      }
    } else {
      var cards = byId("brCards");
      if (cards && newItems.length) {
        var before = cards.children.length;
        cards.insertAdjacentHTML("beforeend", newItems.map(cardHtml).join(""));
        if (window.API && window.API.attachImages) {
          for (var i = before; i < cards.children.length; i += 1) {
            window.API.attachImages(cards.children[i]);
          }
        }
      }
    }
    renderCount();
    renderTagPanel();
    renderTagFilterChip();
    markSelected();
    syncInfiniteUI();
  }

  // 라이트박스(#imageLightbox) 의 class 변경을 지켜보다가 닫히면 자동 로딩을 재개한다.
  // (상세 드로어는 closeDetail() 이 resetInfiniteObserver() 로 재개한다.)
  function bindLightboxResume() {
    var box = byId("imageLightbox");
    if (!box || typeof window.MutationObserver !== "function") {
      return;
    }
    var observer = new window.MutationObserver(function () {
      if (!mediaLightboxOpen()) {
        resetInfiniteObserver();
      }
    });
    observer.observe(box, { attributes: true, attributeFilter: ["class"] });
  }

  // load() 는 요청 세대(loadSeq) 로 낡은 응답을 폐기하고, busy 중 변경은 pending
  // 리로드로 미룬다 — 사이트·필터 변경이 조용히 드롭되지 않게 한다.
  function load(reset) {
    if (state.busy) {
      state.loadSeq += 1; // 진행 중 응답은 폐기 대상
      state.pending = { reset: Boolean(reset) };
      // 대기 리로드가 queued 되어 있으므로 로딩 인디케이터를 켠 채 유지한다.
      setListLoading(true, !reset);
      return window.Promise.resolve();
    }
    state.busy = true;
    if (reset) {
      state.offset = 0;
      state.items = [];
      state.stalled = false;
      state.unseenFillCount = 0;
      // 리셋 로드에서는 목록을 비우고 옵저버를 재연결한다(사이트·소스·검색·정렬·태그
      // 변경도 모두 load(true) 를 통해 이 경로를 탄다).
      resetInfiniteObserver();
    }
    // 시드 기반 정렬(foryou·random)은 이 요청에서 쓸 시드를 확정한다. 다음 페이지도 같은
    // 시드로 이어 받아야 중복·누락이 없고, 그 밖의 정렬은 시드를 쓰지 않는다.
    if (state.sort === "foryou" || state.sort === "random") {
      if (!state.seed) {
        state.seed = generateSeed();
      }
    } else {
      state.seed = "";
    }
    var seq = ++state.loadSeq;
    setListLoading(true, !reset);
    setListButtonsDisabled(true);
    return window.API.getBrowsePosts({
      // 다중 선택은 쉼표 목록 하나로 보낸다(api.js 는 site 파라미터만 전달하고,
      // 서버는 쉼표 목록을 sites 로 정규화한다).
      site: (state.selectedSites || []).join(",") || state.site,
      sourceId: state.sourceId,
      q: state.query,
      tag: state.tag,
      sort: state.sort,
      seed: state.seed,
      // 로컬 피드백 필터(«전체 보기»면 빈 값 → api.js 가 파라미터를 생략한다).
      only: state.only,
      limit: PAGE,
      offset: state.offset
    }).then(function (result) {
      if (seq !== state.loadSeq) {
        return; // 더 새로운 요청이 대기 중 — 이 응답은 폐기
      }
      var items = (result && result.items) || [];
      // append 가 빈 페이지를 반환하면 자동 로딩을 멈추고 «더 보기» 수동 재시도만 남긴다.
      state.stalled = !reset && items.length === 0;
      state.items = reset ? items : state.items.concat(items);
      state.total = (result && result.total) || 0;
      state.sources = (result && result.sources) || [];
      // 서버가 시드를 발급했으면(=요청에 없었으면) 그 값을 이어 쓴다.
      if (result && result.seed) {
        state.seed = result.seed;
      }
      if (result && result.layout) {
        state.layout = result.layout;
      }
      state.loaded = true;
      renderSourceOptions();
      syncShell();
      if (reset) {
        render();
      } else {
        // append 는 기존 노드를 유지한 채 새 행/카드만 붙인다(renderAppend).
        renderAppend(items);
      }
    }).catch(function (error) {
      if (seq !== state.loadSeq) {
        return;
      }
      state.loaded = true;
      // "더 보기"(reset=false) 실패는 현재 목록을 지우지 않는다. 사용자가
      // 이미 본 items·total·sources를 그대로 두고 다시 시도할 수 있게 한다.
      if (reset) {
        state.items = [];
        state.total = 0;
        state.sources = [];
      }
      renderSourceOptions();
      render();
      toast(error && error.message ? error.message : "글 목록을 불러오지 못했습니다.", "error");
    }).then(function () {
      state.busy = false;
      if (state.pending) {
        var pending = state.pending;
        state.pending = null;
        // 대기 리로드가 곧 시작되므로 로딩 인디케이터와 버튼 disabled 를 유지한다.
        load(pending.reset);
        return;
      }
      // 더 이상 대기 요청이 없다 — 로딩 인디케이터를 숨기고 버튼을 복구한다.
      setListLoading(false, false);
      setListButtonsDisabled(false);
      // 로드가 끝난 뒤 옵저버를 재연결해 센서가 아직 보이는 동안 다음 페이지를 이어받는다.
      resetInfiniteObserver();
      // «안 본 글» 필터로 가려진 만큼 보이는 글이 모자라면 다음 페이지를 이어 받는다.
      if (state.unseenOnly) {
        fillUnseen();
      }
    });
  }

  // ------------------------------------------------------ site selection

  // 선택 상태만 갱신한다(URL·목록 로드 없음). 실제로 바뀌었으면 true.
  function setSelection(sites) {
    var next = normalizeSelection(sites);
    if (!next.length) {
      return false;
    }
    if (next.join(",") === state.selectedSites.join(",")) {
      return false;
    }
    state.selectedSites = next;
    // state.site 는 1개 선택일 때만 값이 있는 하위 호환 필드다.
    state.site = next.length === 1 ? next[0] : "";
    state.layout = computeLayout(next);
    // 새 선택에 속하지 않는 소스 필터는 해제한다(다른 사이트의 소스로 조회되지 않게).
    if (state.sourceId) {
      var keepSource = false;
      state.sources.forEach(function (source) {
        if (String(source.source_id) === String(state.sourceId)) {
          keepSource = next.indexOf(String(source.site || "")) >= 0;
        }
      });
      if (!keepSource) {
        state.sourceId = "";
        var select = byId("brSourceSelect");
        if (select) {
          select.value = "";
        }
      }
    }
    // 태그 필터는 booru 전용이다 — 선택에 booru 가 없으면 해제한다.
    var hasBooru = false;
    next.forEach(function (site) {
      var entry = siteEntry(site);
      if (entry && entry.layout === "booru") {
        hasBooru = true;
      }
    });
    if (!hasBooru) {
      state.tag = "";
    }
    return true;
  }

  // 선택 변경 → 상세 닫기 · URL 동기화 · 사이트 바/셸 갱신 · 목록 재조회.
  function applySiteSelection(sites) {
    if (!setSelection(sites)) {
      renderSiteBar();
      syncShell();
      return;
    }
    closeDetailAndClearHash();
    syncSiteUrl();
    renderSiteBar();
    syncShell();
    load(true);
  }

  // 칩 토글: 이미 선택된 칩은 해제하되 마지막 1개는 유지한다(최소 1개 보장).
  function toggleSite(site) {
    var entry = siteEntry(site);
    if (!entry || !entry.supported) {
      return;
    }
    var name = String(entry.site);
    var current = state.selectedSites.slice();
    var index = current.indexOf(name);
    if (index >= 0) {
      if (current.length <= 1) {
        return;
      }
      current.splice(index, 1);
    } else {
      current.push(name);
    }
    applySiteSelection(current);
  }

  // «전체» 칩: 지원 사이트 전체를 선택한다.
  function selectAllSites() {
    var names = supportedSiteNames();
    if (!names.length) {
      return;
    }
    applySiteSelection(names);
  }

  // 단일 사이트 선택(하위 호환). 다중 선택 UI 는 toggleSite/selectAllSites 가 담당한다.
  function selectSite(site) {
    var entry = siteEntry(site);
    if (!entry || !entry.supported) {
      return;
    }
    // 태그 필터는 booru 사이트 전용이므로 사이트를 옮기면 해제한다.
    state.tag = "";
    applySiteSelection([entry.site]);
  }

  // 선택 상태 → URL 쿼리. 1개는 ?site=<name>, 전체는 ?sites=all, 그 외 ?sites=a,b.
  function siteQueryString() {
    var names = state.selectedSites;
    if (!names.length) {
      return "";
    }
    if (names.length === 1) {
      return "site=" + encodeURIComponent(names[0]);
    }
    if (selectionIsAll()) {
      return "sites=all";
    }
    return "sites=" + names.map(function (site) {
      return encodeURIComponent(site);
    }).join(",");
  }

  // 쿼리만 replaceState 로 갱신한다. 상세 해시(#/post/…)는 그대로 보존한다.
  function syncSiteUrl() {
    if (typeof window.history.replaceState !== "function") {
      return;
    }
    var query = siteQueryString();
    var url = String(window.location.pathname || "") + (query ? "?" + query : "");
    if (window.location.hash) {
      url += window.location.hash;
    }
    window.history.replaceState(window.history.state, "", url);
    markHistorySignature();
  }

  // ?sites= / ?site= 를 지원 사이트 선택 목록으로 해석한다. `all` 은 지원 사이트 전체,
  // 쉼표 목록은 유효한 지원 사이트만 남긴다(모르는 이름은 조용히 버린다).
  function requestedSites() {
    var raw = (queryParam("sites") || queryParam("site") || "").toLowerCase();
    if (!raw) {
      return [];
    }
    return normalizeSelection(raw === "all" ? supportedSiteNames() : raw.split(","));
  }

  function loadSites() {
    var bar = byId("brSiteBar");
    if (bar) {
      bar.innerHTML = '<span class="br-site-empty">사이트 목록을 불러오는 중…</span>';
    }
    return window.API.getBrowseSites().then(function (result) {
      state.sites = (result && result.sites) || [];
      var picks = requestedSites();
      if (!picks.length) {
        // 유효한 사이트가 없으면 첫 번째 지원 사이트 하나로 폴백한다.
        var names = supportedSiteNames();
        picks = names.length ? [names[0]] : [];
      }
      if (picks.length) {
        setSelection(picks);
        // URL 이 실제 선택과 어긋났다면(미지원 이름·대소문자 등) 정리한다.
        syncSiteUrl();
      }
      renderSiteBar();
      syncShell();
      return load(true);
    }).catch(function (error) {
      // A failed site list still leaves the default board reachable.
      renderSiteBar();
      syncShell();
      toast(error && error.message ? error.message : "사이트 목록을 불러오지 못했습니다.", "error");
      return load(true);
    });
  }

  // -------------------------------------------------------------- wiring

  function handleRowActivate(event) {
    var row = event.target.closest(".br-item");
    if (!row) {
      return;
    }
    // 목록에서 상세를 열면 history entry 를 push 한다. 이미 상세가 열려 있는 상태(데스크톱
    // 분할 창)에서 다른 행을 클릭하면 현재 detail entry 를 replace 해서, history 가
    // 자라지 않고 Back 이 이전 detail 이 아니라 목록으로 돌아오게 한다.
    var mode = state.selected ? "replace" : "push";
    openDetail(row.getAttribute("data-source-id"), row.getAttribute("data-post-id"), mode);
  }

  function bindToolbar() {
    var source = byId("brSourceSelect");
    if (source) {
      source.addEventListener("change", function () {
        state.sourceId = source.value;
        closeDetailAndClearHash();
        load(true);
      });
    }
    var sort = byId("brSortSelect");
    if (sort) {
      sort.addEventListener("change", function () {
        state.sort = sort.value || "latest";
        // 정렬을 바꾸면 시드를 버린다 — load() 가 시드 기반 정렬에서 새 시드를 발급한다.
        state.seed = "";
        closeDetailAndClearHash();
        load(true);
      });
    }
    // «새로 섞기» — 시드 기반 정렬에서만 보이지만, 다른 정렬에서 눌려도 새 시드만 버린다.
    var shuffle = byId("brShuffleBtn");
    if (shuffle) {
      shuffle.addEventListener("click", function () {
        shuffleFeed();
      });
    }
    // 피드백 필터(«전체 보기»/좋아요/북마크/숨김 관리) — 소스·정렬 변경과 같은 규칙으로
    // 상세를 닫고 해시를 정리한 뒤 목록을 다시 받는다.
    var only = byId("brOnlySelect");
    if (only) {
      only.addEventListener("change", function () {
        state.only = String(only.value || "");
        closeDetailAndClearHash();
        load(true);
      });
    }
    // «안 본 글» — 이미 받아 둔 목록을 즉시 다시 거른다.
    var unseen = byId("brUnseenBtn");
    if (unseen) {
      unseen.addEventListener("click", function () {
        toggleUnseenOnly();
      });
    }
    var search = byId("brSearchInput");
    if (search) {
      search.addEventListener("input", function () {
        window.clearTimeout(state.timer);
        state.timer = window.setTimeout(function () {
          state.query = search.value.trim();
          // 검색어 변경도 소스·정렬·태그와 같이 상세를 닫고 해시를 정리한 뒤 리로드한다.
          closeDetailAndClearHash();
          load(true);
        }, 300);
      });
    }
    var refresh = byId("brRefreshBtn");
    if (refresh) {
      refresh.addEventListener("click", function () {
        load(true);
      });
    }
    var more = byId("brMoreBtn");
    if (more) {
      // IntersectionObserver 폴백·수동 재시도 모두 loadMore() 를 공유한다.
      more.addEventListener("click", function () {
        loadMore();
      });
    }
    // 툴바의 활성 태그 칩 해제 버튼 (#brToolbarExtra).
    var extra = byId("brToolbarExtra");
    if (extra) {
      extra.addEventListener("click", function (event) {
        if (event.target.closest("[data-br-tag-clear]")) {
          clearTagFilter();
        }
      });
    }
  }

  // 혼합 뷰 전환(#brViewToggle). API 재요청 없이 이미 받은 items 로만 다시 그린다.
  function bindViewToggle() {
    var toggle = byId("brViewToggle");
    if (!toggle) {
      return;
    }
    toggle.addEventListener("click", function (event) {
      var button = event.target.closest("[data-br-view]");
      if (!button) {
        return;
      }
      setMixedView(button.getAttribute("data-br-view"));
    });
  }

  // booru 태그 패널: 카테고리별 태그 버튼 → 태그 필터 적용, 해제 버튼 → 필터 해제.
  function bindTagPanel() {
    var panel = byId("brTagPanel");
    if (!panel) {
      return;
    }
    panel.addEventListener("click", function (event) {
      var tagBtn = event.target.closest("[data-br-tag]");
      if (tagBtn) {
        applyTagFilter(tagBtn.getAttribute("data-br-tag"));
        return;
      }
      if (event.target.closest("[data-br-tag-clear]")) {
        clearTagFilter();
      }
    });
  }

  // 좋아요·북마크·숨김 버튼은 목록(#brStage)과 상세 바(#brDetail) 양쪽에 있다.
  // 캡처 단계에서 먼저 잡아 카드/행 열림(handleRowActivate)과 상세 핸들러로 번지지 않게 한다.
  function bindFeedback() {
    var shell = byId("brShell");
    if (!shell) {
      return;
    }
    shell.addEventListener("click", function (event) {
      var button = event.target.closest("[data-br-fb]");
      if (!button) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      toggleFeedback(button);
    }, true);
  }

  function bindList() {
    var siteBar = byId("brSiteBar");
    if (siteBar) {
      siteBar.addEventListener("click", function (event) {
        var chip = event.target.closest(".br-site-chip");
        if (!chip || chip.disabled) {
          return;
        }
        // «전체» 칩은 지원 사이트 전체 선택, 개별 칩은 토글이다.
        if (chip.getAttribute("data-site-all")) {
          selectAllSites();
          return;
        }
        toggleSite(chip.getAttribute("data-site"));
      });
    }
    // 보드 표와 카드(#brCards)가 #brStage 안에서 data-preset 레이아웃에 따라 스위치된다.
    var stage = byId("brStage");
    if (stage) {
      stage.addEventListener("click", handleRowActivate);
      stage.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" && event.key !== " ") {
          return;
        }
        // 피드백 버튼의 키보드 활성화는 버튼이 직접 처리한다(행 열기로 번지지 않게).
        if (event.target.closest("[data-br-fb]")) {
          return;
        }
        if (!event.target.closest(".br-item")) {
          return;
        }
        event.preventDefault();
        handleRowActivate(event);
      });
    }
  }

  function bindDetail() {
    var box = byId("brDetail");
    if (!box) {
      return;
    }
    box.addEventListener("click", function (event) {
      if (event.target.closest("[data-br-close]")) {
        requestCloseDetail();
        return;
      }
      if (event.target.closest("[data-br-back]")) {
        // episode 의 "목록으로" — detail 을 닫아 목록으로 복귀.
        requestCloseDetail();
        return;
      }
      if (event.target.closest("[data-br-prev]")) {
        stepDetail(-1);
        return;
      }
      if (event.target.closest("[data-br-next]")) {
        stepDetail(1);
        return;
      }
      // booru 상세의 카테고리별 태그 버튼 → 태그 필터 적용.
      var tagBtn = event.target.closest("[data-br-tag]");
      if (tagBtn) {
        applyTagFilter(tagBtn.getAttribute("data-br-tag"));
        return;
      }
      if (event.target.closest("[data-br-tag-clear]")) {
        clearTagFilter();
        return;
      }
      var img = event.target.closest(".br-media-img");
      if (img) {
        openMedia(box, img);
      }
    });
  }

  function mediaLightboxOpen() {
    return Boolean(window.MediaLightbox && window.MediaLightbox.isOpen &&
      window.MediaLightbox.isOpen());
  }

  function bindKeys() {
    // Capture phase lets this handler yield before db.js's lightbox keydown
    // listener, regardless of which one was bound first.
    document.addEventListener("keydown", function (event) {
      var lightboxOpen = mediaLightboxOpen();
      if (event.key === "Escape") {
        // 라이트박스가 먼저 닫히고, 그다음 상세를 닫는다.
        if (!state.selected || lightboxOpen) {
          return;
        }
        requestCloseDetail();
        return;
      }
      if (lightboxOpen && event.altKey &&
          (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
        // db.js owns image arrows while its lightbox is open. Do not also step
        // the browse detail (or prevent the event) on Alt+Arrow.
        return;
      }
      // 상세가 닫혀 있으면 브라우저 기본 뒤로/앞으로 가기를 그대로 둔다.
      if (!state.selected || !event.altKey || event.ctrlKey || event.metaKey) {
        return;
      }
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        stepDetail(-1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        stepDetail(1);
      }
    }, true);
  }

  var TOPBAR_SCROLL_DELTA = 8;
  var TOPBAR_FLOAT_AT = 8;

  function computeTopbarState(currentY, lastY, currentlyHidden, hideThreshold, lockVisible) {
    var y = Math.max(0, Number(currentY) || 0);
    var prev = Math.max(0, Number(lastY) || 0);
    var floating = y > TOPBAR_FLOAT_AT;
    if (lockVisible || y <= TOPBAR_FLOAT_AT) {
      return { hidden: false, floating: floating, nextLastY: y };
    }
    var delta = y - prev;
    if (Math.abs(delta) < TOPBAR_SCROLL_DELTA) {
      return { hidden: Boolean(currentlyHidden), floating: floating, nextLastY: prev };
    }
    if (delta > 0 && y > Math.max(Number(hideThreshold) || 0, 48)) {
      return { hidden: true, floating: floating, nextLastY: y };
    }
    if (delta < 0) {
      return { hidden: false, floating: floating, nextLastY: y };
    }
    return { hidden: Boolean(currentlyHidden), floating: floating, nextLastY: y };
  }

  function computeTopbarOffset(hidden, topbarHeight) {
    if (hidden) {
      return 0;
    }
    return Math.max(0, Math.round(Number(topbarHeight) || 0));
  }

  function bindTopbarScroll() {
    var topbar = byId("brTopbar");
    if (!topbar) {
      return;
    }
    var shell = byId("brShell") || document.documentElement;
    var lastY = window.scrollY || window.pageYOffset || 0;
    var hidden = false;

    function syncOffset() {
      if (!shell || !shell.style) {
        return;
      }
      var h = topbar.offsetHeight || 0;
      shell.style.setProperty("--br-topbar-offset", computeTopbarOffset(hidden, h) + "px");
    }

    function apply(nextHidden, floating) {
      hidden = nextHidden;
      topbar.classList.toggle("is-hidden", nextHidden);
      topbar.classList.toggle("is-floating", floating);
      syncOffset();
    }

    function onScroll() {
      var currentY = window.scrollY || window.pageYOffset || 0;
      var active = document.activeElement;
      var focusedInside = Boolean(active && topbar.contains(active));
      var lockVisible = focusedInside ||
        Boolean(document.body && document.body.classList.contains("br-lock-scroll"));
      var threshold = topbar.offsetHeight || 96;
      var next = computeTopbarState(currentY, lastY, hidden, threshold, lockVisible);
      lastY = next.nextLastY;
      apply(next.hidden, next.floating);
    }

    topbar.addEventListener("focusin", function () {
      if (hidden) {
        apply(false, (window.scrollY || window.pageYOffset || 0) > TOPBAR_FLOAT_AT);
      }
    });
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", syncOffset);
    if (typeof ResizeObserver === "function") {
      try {
        var ro = new ResizeObserver(syncOffset);
        ro.observe(topbar);
      } catch (_err) {
        // ResizeObserver unavailable in restricted environments; window resize handles it.
      }
    }
    onScroll();
  }

  function bindLayoutSync() {
    if (window.matchMedia) {
      var mql = window.matchMedia(SPLIT_MEDIA_QUERY);
      if (mql && typeof mql.addEventListener === "function") {
        mql.addEventListener("change", syncDrawerScrollLock);
      } else if (mql && typeof mql.addListener === "function") {
        mql.addListener(syncDrawerScrollLock);
      }
    }
    window.addEventListener("resize", syncDrawerScrollLock);
  }

  function init() {
    bindToolbar();
    bindList();
    bindViewToggle();
    bindTagPanel();
    bindFeedback();
    bindDetail();
    bindLightboxSourceEdit();
    bindKeys();
    bindImageFallback();
    bindHistory();
    bindLightboxResume();
    bindLayoutSync();
    bindTopbarScroll();
    resetInfiniteObserver();
    var sort = byId("brSortSelect");
    if (sort) {
      sort.value = state.sort;
    }
    var onlySelect = byId("brOnlySelect");
    if (onlySelect) {
      onlySelect.value = state.only;
    }
    // 이미 본 글 기록(localStorage)을 복원하고 툴바 두 버튼의 상태를 맞춘다.
    loadSeenMap();
    syncFeedControls();
    if (!window.API || !window.API.getBrowsePosts) {
      return;
    }
    loadSites();
    // detail deep link(#/post/<sourceId>/<postId>): 상세를 열고, 목록은 loadSites() 가
    // 백그라운드에서 로드한다. 잘못된 ID 는 상세 pane 의 오류 메시지로만 남는다.
    applyUrlDetail();
  }

  window.Browse = {
    init: init,
    refresh: function () {
      return load(true);
    }
  };
})(window, document);
