(function (window, document) {
  "use strict";

  var MIN_COL_WIDTH = 48;

  function detectTouchMode() {
    try {
      if ((navigator.maxTouchPoints || 0) > 0) {
        return true;
      }
      if ("ontouchstart" in window) {
        return true;
      }
      if (window.matchMedia && window.matchMedia("(any-pointer: coarse)").matches) {
        return true;
      }
    } catch (error) {
      /* noop */
    }
    return false;
  }

  var touchMode = detectTouchMode();
  var touchUpgradeBound = false;
  var lastPointerType = "mouse";
  var touchUi = false;

  // 터치 UI 스위치. 기기 단위로 한 번만 정하고, 입력기 전환으로 뒤집지 않는다.
  // 데스크톱(주 입력이 마우스/정밀 포인터)은 터치스크린이 달려 있어도 켜지지 않는다.
  // touchMode(터치 능력)와 분리하는 이유: 능력만 보고 켜면 PC 의 컨트롤이 바뀐다.
  function applyTouchUi(active) {
    var next = Boolean(active);
    if (next === touchUi) {
      return;
    }
    touchUi = next;
    document.documentElement.classList.toggle("touch-ui", touchUi);
  }

  // 기기 판정: 주 입력이 거친 포인터(손가락·펜)일 때만 터치 UI.
  // 마우스가 주 입력인 PC 는 터치스크린이 달려 있어도 데스크톱 컨트롤을 그대로 쓴다.
  function shouldUseTouchUi() {
    return touchMode && !isFinePointer();
  }

  function upgradeTouchMode() {
    if (touchMode) {
      return;
    }
    touchMode = true;
    applyTouchUi(shouldUseTouchUi());
    if (sortableMain) {
      sortableMain.option("delay", 400);
      sortableMain.option("delayOnTouchOnly", true);
    }
    if (headerSortable && !headerDragging) {
      try {
        headerSortable.destroy();
      } catch (error) {
        /* noop */
      }
      headerSortable = null;
    }
  }

  function bindTouchUpgrade() {
    if (touchUpgradeBound) {
      return;
    }
    touchUpgradeBound = true;
    document.addEventListener("touchstart", upgradeTouchMode, { passive: true, capture: true });
    document.addEventListener("pointerdown", function (event) {
      lastPointerType = event.pointerType || "mouse";
      if (event.pointerType === "touch") {
        upgradeTouchMode();
      }
    }, true);

    function resetDragState() {
      if (!dragActive) {
        return;
      }
      dragActive = false;
      document.body.classList.remove("drag-active");
      clearHighlight();
      flushPending();
    }
    document.addEventListener("pointercancel", resetDragState, true);
    document.addEventListener("touchcancel", resetDragState, { passive: true, capture: true });
  }

  var COLUMNS = [
    { key: "id", label: "ID", className: "col-id", sortable: true, width: 64 },
    { key: "name", label: "이름 / URL", className: "col-name", sortable: true, width: 260 },
    { key: "site", label: "Site", className: "col-site", sortable: true, width: 120 },
    { key: "key", label: "Key / Count", className: "col-key", sortable: true, width: 150 },
    { key: "file_count", label: "파일 수", className: "col-filecount", sortable: true, width: 80 },
    { key: "cyc", label: "주기", className: "col-cyc", sortable: true, width: 80 },
    { key: "recent_file_mtime", label: "최근 파일", className: "col-file", sortable: true, width: 158 },
    { key: "recent_run_at", label: "최근 실행", className: "col-run", sortable: true, width: 158 },
    { key: "oldest_err_at", label: "최초 에러", className: "col-err", sortable: true, width: 158 },
    { key: "tags", label: "태그", className: "col-tags", sortable: true, width: 190 },
    { key: "status", label: "상태", className: "col-status", sortable: true, width: 96 }
  ];

  var LS = {
    sortCol: "lafhvst.sort.col",
    sortDir: "lafhvst.sort.dir",
    keepTop: "lafhvst.keepFoldersTop",
    colOrder: "lafhvst.col.order",
    colVis: "lafhvst.col.vis",
    colWidths: "lafhvst.col.widths",
    view: "lafhvst.db.view",
    manual: "lafhvst.db.manual",
    lastFolder: "lafhvst.db.lastFolder"
  };

  var VIEW_MODES = ["table", "grid", "compact"];

  var DEFAULT_ORDER = COLUMNS.map(function (column) { return column.key; });

  function read(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (error) {
      return null;
    }
  }

  function write(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (error) {
      return null;
    }
  }

  function readJson(key, fallback) {
    var raw = read(key);
    if (!raw) {
      return fallback;
    }
    try {
      return JSON.parse(raw);
    } catch (error) {
      return fallback;
    }
  }

  var state = {
    folderId: null,
    parentId: null,
    breadcrumb: [],
    folders: [],
    sources: [],
    selection: {},
    selectionMode: false,
    sortCol: read(LS.sortCol) || "name",
    sortDir: read(LS.sortDir) === "desc" ? "desc" : "asc",
    keepTop: read(LS.keepTop) !== "false",
    view: VIEW_MODES.indexOf(read(LS.view)) >= 0 ? read(LS.view) : "table",
    manualOrder: read(LS.manual) === "true",
    dragGroup: null,
    dragItem: null,
    colOrder: DEFAULT_ORDER.slice(),
    colVis: {},
    colWidths: {},
    // source_id -> 구조(suspect+gone) 건수. `/api/agent/audit` 한 번으로 채운다.
    missingCounts: {},
    missingItems: {},
    missingLoading: false,
    // 태그 facet. include 는 모두 있어야 하고(AND), exclude 는 하나라도 있으면 뺀다.
    // 이름·메모까지 걸리는 검색창과 달리 effective_tags(상속 포함)의 정확 일치다.
    tagFilter: { include: [], exclude: [] },
    // 미확인 종료·소실 소스 및 사이트별 평면 필터(전체 폴더 대상).
    stoppedOnly: false,
    allStoppedSources: [],
    allSources: [],
    siteFilter: ""
  };

  COLUMNS.forEach(function (column) { state.colWidths[column.key] = column.width; });

  (function restoreWidths() {
    var saved = readJson(LS.colWidths, null);
    if (saved && typeof saved === "object") {
      Object.keys(state.colWidths).forEach(function (key) {
        var value = Number(saved[key]);
        if (!isNaN(value) && value >= MIN_COL_WIDTH) {
          state.colWidths[key] = Math.round(value);
        }
      });
    }
  })();

  COLUMNS.forEach(function (column) { state.colVis[column.key] = true; });

  (function restoreColumns() {
    var savedOrder = readJson(LS.colOrder, null);
    if (Array.isArray(savedOrder)) {
      var valid = savedOrder.filter(function (key) {
        return DEFAULT_ORDER.indexOf(key) >= 0;
      });
      DEFAULT_ORDER.forEach(function (key) {
        if (valid.indexOf(key) < 0) {
          valid.push(key);
        }
      });
      state.colOrder = valid;
    }
    var savedVis = readJson(LS.colVis, null);
    if (savedVis && typeof savedVis === "object") {
      Object.keys(state.colVis).forEach(function (key) {
        if (typeof savedVis[key] === "boolean") {
          state.colVis[key] = savedVis[key];
        }
      });
    }
  })();

  function byId(id) {
    return document.getElementById(id);
  }

  function columnDef(key) {
    for (var i = 0; i < COLUMNS.length; i += 1) {
      if (COLUMNS[i].key === key) {
        return COLUMNS[i];
      }
    }
    return null;
  }

  var SITE_STYLES = {
    twitter: { label: "X", color: "#1d9bf0" },
    pixiv: { label: "P", color: "#0096fa" },
    bluesky: { label: "B", color: "#0a7aff" },
    tumblr: { label: "T", color: "#3a4a63" },
    instagram: { label: "IG", color: "#c13584" },
    naver: { label: "N", color: "#03c75a" },
    naverwebtoon: { label: "NW", color: "#00b34a" },
    deviantart: { label: "DA", color: "#05cc47" },
    artstation: { label: "AS", color: "#13aff0" },
    furaffinity: { label: "FA", color: "#ff8f00" },
    inkbunny: { label: "IB", color: "#0f7bb8" },
    e621: { label: "E6", color: "#152f56" },
    danbooru: { label: "DB", color: "#00659e" },
    gelbooru: { label: "GB", color: "#a9825f" },
    sankaku: { label: "SB", color: "#1f6feb" },
    baraag: { label: "BA", color: "#6b4fbb" },
    kemono: { label: "K", color: "#f96854" },
    "the-collection": { label: "TC", color: "#e91e63" },
    rule34: { label: "R34", color: "#8bc34a" },
    dcinside: { label: "DC", color: "#1c6fd6" }
  };

  // SITE_STYLES 에 없는(색·글자만 정의되지 않은) 번들 아이콘 사이트.
  var BUNDLED_SITES = { "rule34.paheal": true };

  function siteKey(site) {
    return String(site || "").toLowerCase().replace(/[^a-z0-9._-]+/g, "_").slice(0, 120) || "unknown";
  }

  // 알려진 사이트는 정적 아이콘을 번들한다(frontend/icons/sites/<site>.png, tools/fetch_site_icons.py).
  // `/api/favicon` 은 ISP·DPI 차단(연결 리셋/451)이나 원격 401 로 실패할 수 있어 그때 이 파일로 폴백한다.
  function bundledIconUrl(apiBase, site) {
    var key = siteKey(site);
    if (!SITE_STYLES[key] && !BUNDLED_SITES[key]) {
      return "";
    }
    return apiBase + "/icons/sites/" + key + ".png";
  }

  // 아이콘 상태 기억(src → "loaded" | "failed" | "bundled").
  // 목록을 다시 그릴 때 이미 성공/실패한 아이콘은 글자 배지를 다시 만들지 않고, 라이브 아이콘이
  // 실패한 사이트는 다음 렌더부터 번들 아이콘을 바로 쓴다(매 렌더 404 를 반복하지 않는다).
  var iconState = {};

  // 사이트 칩 이미지는 캡처 단계의 load/error 리스너 두 곳에서만 다룬다(인라인 핸들러 없음).
  // - load: 로딩 동안 깔아 둔 글자 배지를 걷어내고 타일을 아이콘 전용으로 바꾼다.
  // - error: 라이브 아이콘 실패 → 번들 아이콘 → 그것도 실패하면 img 를 지우고 글자 배지를 되돌린다.
  document.addEventListener("load", function (event) {
    var img = event.target;
    if (!img || img.tagName !== "IMG" || !img.classList || !img.classList.contains("site-chip-img")) {
      return;
    }
    var key = img.getAttribute("data-site-key");
    if (key) {
      iconState[key] = "loaded";
    }
    var chip = img.parentNode;
    if (!chip || !chip.classList) {
      return;
    }
    // 아이콘이 이미 타일을 덮었으므로 글자 노드를 남기지 않는다(투명 PNG 여도 두 겹으로 보이지 않게).
    var mono = chip.querySelector(".site-chip-mono");
    if (mono) {
      mono.remove();
    }
    chip.classList.add("site-chip-loaded");
  }, true);

  document.addEventListener("error", function (event) {
    var img = event.target;
    if (!img || img.tagName !== "IMG" || !img.classList || !img.classList.contains("site-chip-img")) {
      return;
    }
    var key = img.getAttribute("data-site-key");
    var fallback = img.getAttribute("data-site-icon");
    if (fallback) {
      // 라이브 아이콘은 이 기기·네트워크에서 못 받는다 → 다음 렌더부터는 번들 아이콘을 바로 쓴다.
      if (key) {
        iconState[key] = "bundled";
      }
      img.removeAttribute("data-site-icon");
      img.setAttribute("data-site-key", fallback);
      img.src = fallback;
      return;
    }
    if (key) {
      iconState[key] = "failed";
    }
    // 아이콘이 최종 실패했다 → 이때 비로소 글자 배지를 되돌린다.
    // 타일 폭(클래스·인라인)을 풀어야 두 글자 배지가 잘리지 않는다.
    var chip = img.parentNode;
    img.remove();
    if (chip && chip.classList) {
      chip.classList.remove("site-chip-icon");
      chip.classList.remove("site-chip-loaded");
      chip.style.width = "";
      chip.style.padding = "";
      var label = chip.getAttribute("data-site-label");
      if (label && !chip.querySelector(".site-chip-mono")) {
        var mono = document.createElement("span");
        mono.className = "site-chip-mono";
        mono.textContent = label;
        chip.appendChild(mono);
      }
    }
  }, true);

  function siteChipHtml(site, url) {
    var name = String(site || "").trim();
    if (!name) {
      return '<span class="type-icon" title="사이트 미상">🔗</span>';
    }
    var meta = SITE_STYLES[name.toLowerCase()];
    if (!meta) {
      var letters = name.replace(/[^a-z0-9]/gi, "").slice(0, 2).toUpperCase() || "?";
      var hue = 0;
      for (var i = 0; i < name.length; i += 1) {
        hue = (hue * 31 + name.charCodeAt(i)) % 360;
      }
      meta = { label: letters, color: "hsl(" + hue + ", 55%, 42%)" };
    }
    // 브라우저 탭 아이콘(파비콘)을 받아 그린다. 아이콘이 최종 실패할 때만 글자 배지로 폴백한다.
    // 원격(릴레이)에서도 같은 `/api/favicon` 을 쓴다 — `<img>` 는 Bearer 를 못 붙이지만 서버가
    // 호스트 캐시(PC 가 보는 그 파일)를 대신 내려주므로 기기마다 아이콘이 달라지지 않는다.
    var apiBase = (window.API && window.API.baseUrl) || window.location.origin;
    var bundled = bundledIconUrl(apiBase, name);
    // `&v=2`: 서버가 저해상도 아이콘을 내려주던 시절의 응답이 기기 HTTP 캐시(max-age)에
    // 남아 있지 않도록 URL 을 한 번 갈아준다(서버는 이 파라미터를 무시한다).
    var live = url && /^https?:\/\//i.test(url)
      ? apiBase + "/api/favicon?url=" + encodeURIComponent(url) + "&v=2"
      : "";
    var src = live || bundled;
    var fallback = live && bundled ? bundled : "";
    if (live && bundled && iconState[live] === "bundled") {
      // 라이브 아이콘이 이 기기에서 안 받아진 사이트 → 번들 아이콘으로 바로 간다.
      src = bundled;
      fallback = "";
    }
    if (src && iconState[src] === "failed") {
      src = "";
      fallback = "";
    }
    var loaded = Boolean(src) && iconState[src] === "loaded";
    var image = src
      ? '<img class="site-chip-img" alt="" loading="lazy" src="' + escapeHtml(src) +
        '" data-site-key="' + escapeHtml(src) + '"' +
        (fallback ? ' data-site-icon="' + escapeHtml(fallback) + '"' : "") + ">"
      : "";
    // 정사각 타일의 정본은 CSS(`.site-chip-icon`)지만, 원격 기기의 서비스 워커가 옛 style.css 를
    // 물고 있으면 글자 폭이 칩 폭이 된다("TC"·"E6" 같은 두 글자 사이트만 옆으로 늘어나던 문제).
    // 같은 값을 인라인으로도 적어 CSS 세대와 무관하게 정사각을 유지한다(실패 폴백에서 되돌린다).
    var tile = image ? ";width:var(--sz-20);padding:0" : "";
    // 아이콘이 오기 전에는 예전처럼 글자 배지가 즉시 보인다(빈 타일로 기다리지 않는다).
    // 아이콘이 로드되면 load 리스너가 글자를 걷어내고 아이콘만 남긴다.
    var mono = image && !loaded
      ? '<span class="site-chip-mono">' + escapeHtml(meta.label) + "</span>"
      : "";
    var labelAttr = image ? ' data-site-label="' + escapeHtml(meta.label) + '"' : "";
    return '<span class="site-chip' + (image ? " site-chip-icon" : "") +
      (loaded ? " site-chip-loaded" : "") +
      '" style="--site-color:' + meta.color + tile +
      '" title="' + escapeHtml(name) + '"' + labelAttr + ">" + mono + image + "</span>";
  }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Only http(s) links become anchors — a record's post_url/url is external data.
  function safeUrl(value) {
    var url = String(value || "").trim();
    return /^https?:\/\//i.test(url) ? url : "";
  }

  function fmtDate(value) {
    if (!value) {
      return "-";
    }
    var date = new Date(value);
    if (isNaN(date.getTime())) {
      return "-";
    }
    return date.toLocaleString();
  }

  function cycleLabel(item) {
    if (item.cyc_option === 0) {
      return "수동";
    }
    if (item.cyc_option === 2) {
      return "AI";
    }
    return (item.cyc || 1) + "h";
  }

  // 생애주기 상태(서버 enum) — 수집 여부를 결정하는 값. 실행 상태(run_status)와 별개.
  var LIFECYCLE_BADGES = {
    ACTIVE: { label: "정상", cls: "status-done" },
    ENDED: { label: "종료", cls: "status-idle" },
    DELETED: { label: "계정 소실", cls: "status-error" }
  };

  function statusBadge(item) {
    if ((item.run_status || "") === "running") {
      return '<span class="status-badge status-running">수집중</span>';
    }
    var status = String(item.status || "ACTIVE").toUpperCase();
    var badge = LIFECYCLE_BADGES[status] || { label: status, cls: "status-idle" };
    var title = item.status_reason ? ' title="' + escapeHtml(item.status_reason) + '"' : "";
    return '<span class="status-badge ' + badge.cls + '"' + title + ">" +
      escapeHtml(badge.label) + "</span>" + missingBadge(item) + confirmedBadge(item);
  }

  // 확인완료로 치운 종료 소스. 수집 여부(status)는 그대로라 생애주기 배지만으로는
  // 구분되지 않는다 — 행을 회색으로 죽이고(confirmed-row) 배지로 이유를 밝힌다.
  function confirmedBadge(item) {
    if (item.type !== "source" || !item.confirmed_at) {
      return "";
    }
    return '<span class="status-badge status-confirmed" ' +
      'title="확인완료 — 설정의 종료 소스 목록에서 확인완료로 옮긴 소스입니다(수집은 그대로 중단)">확인완료</span>';
  }

  function confirmedCls(item) {
    return item && item.type === "source" && item.confirmed_at ? " confirmed-row" : "";
  }

  // 배지는 이름 칸 끝에 붙어 긴 URL 뒤로 밀리면 잘린다. 회색만 보고 이유를 알 수
  // 없으니 행 자체에도 같은 설명을 달아 둔다(마우스를 올리면 읽힌다).
  function confirmedTitle(item) {
    if (!item || item.type !== "source" || !item.confirmed_at) {
      return "";
    }
    return ' title="확인완료 — 설정의 종료 소스 목록에서 확인완료로 옮긴 소스입니다(수집은 그대로 중단)"';
  }

  // 감사(core/post_audit)가 감지한 "구조" 건수. 삭제가 아니라 원격 목록에서
  // 사라졌다는 뜻이므로 문구도 "구조"로 쓴다(비공개·밴과 구분할 수 없다).
  function missingBadge(item) {
    if (item.type !== "source") return "";
    var count = Number(state.missingCounts[item.id] || 0);
    if (!count) return "";
    return '<button type="button" class="status-badge status-missing" data-missing-source="' +
      escapeHtml(item.id) + '" title="원격 목록에서 사라진 게시물 보기">구조 ' +
      escapeHtml(count) + "</button>";
  }

  // 배지용 건수만 받는다(limit=1). 실패는 조용히 무시한다 — 감사는 부가 기능이다.
  function loadAuditCounts() {
    if (!window.API || !window.API.getAudit) return Promise.resolve();
    return window.API.getAudit({ limit: 1 }).then(function (data) {
      var counts = {};
      (data.sources || []).forEach(function (row) {
        var total = Number(row.gone || 0) + Number(row.suspect || 0);
        if (row.source_id && total > 0) counts[row.source_id] = total;
      });
      state.missingCounts = counts;
      render();
    }).catch(function () {});
  }

  var MISSING_STATE_LABEL = {
    suspect: { label: "의심", cls: "status-idle" },
    gone: { label: "구조", cls: "status-error" },
    restored: { label: "복구", cls: "status-done" },
    ignored: { label: "무시", cls: "status-idle" }
  };

  function closeMissingDialog() {
    var node = byId("auditDialog");
    if (node && node.parentNode) node.parentNode.removeChild(node);
  }

  function missingRowHtml(item) {
    var meta = MISSING_STATE_LABEL[item.state] || { label: item.state, cls: "status-idle" };
    var posted = item.posted_at ? item.posted_at.replace("T", " ").slice(0, 16) : "";
    var postUrl = safeUrl(item.post_url);
    var link = postUrl
      ? '<a href="' + escapeHtml(postUrl) + '" target="_blank" rel="noreferrer">' +
        escapeHtml(item.post_id) + "</a>"
      : escapeHtml(item.post_id);
    var archived = item.archived_rel
      ? '<span class="muted" title="' + escapeHtml(item.archived_rel) + '">' +
        (item.archive_method === "copy" ? "복사본" : "격리됨") + "</span>"
      : '<span class="muted">파일 없음</span>';
    var ignore = item.state === "ignored"
      ? ""
      : '<button type="button" class="link-btn" data-ignore-missing="' +
        escapeHtml(item.id) + '">무시</button>';
    return "<li>" +
      '<span class="status-badge ' + meta.cls + '">' + escapeHtml(meta.label) + "</span>" +
      '<span class="audit-post">' + link + "</span>" +
      '<span class="muted">' + escapeHtml(posted) + "</span>" +
      archived + ignore +
      "</li>";
  }

  function openMissingDialog(sourceId) {
    closeMissingDialog();
    var host = document.createElement("div");
    host.id = "auditDialog";
    host.className = "audit-backdrop";
    host.innerHTML = '<div class="audit-panel">' +
      '<header><strong>구조</strong>' +
      '<button type="button" class="link-btn" data-close-audit="1">닫기</button></header>' +
      '<p class="muted">원격 목록에서 사라진 게시물입니다. 삭제·비공개·태그 이탈을 구분할 수 ' +
      '없으므로 "구조"로 표시합니다. 로컬 파일은 지우지 않고 [RESCUED] 폴더에 ' +
      '하드링크로 보관합니다.</p>' +
      '<ul class="audit-list"><li class="muted">불러오는 중…</li></ul>' +
      "</div>";
    document.body.appendChild(host);
    window.API.getAudit({ sourceId: sourceId, limit: 200 }).then(function (data) {
      var list = host.querySelector(".audit-list");
      if (!list) return;
      var rows = (data.items || []).filter(function (item) {
        return item.state !== "restored";
      });
      list.innerHTML = rows.length
        ? rows.map(missingRowHtml).join("")
        : '<li class="muted">구조 항목이 없습니다.</li>';
    }).catch(function (error) {
      var list = host.querySelector(".audit-list");
      if (list) list.innerHTML = '<li class="muted">' + escapeHtml(error.message || "조회 실패") + "</li>";
    });
  }

  function bindAuditUi() {
    document.addEventListener("click", function (event) {
      var target = event.target;
      if (!target || !target.closest) return;
      var badge = target.closest("[data-missing-source]");
      if (badge) {
        event.preventDefault();
        event.stopPropagation();
        openMissingDialog(badge.getAttribute("data-missing-source"));
        return;
      }
      if (target.closest("[data-close-audit]")) {
        closeMissingDialog();
        return;
      }
      var ignore = target.closest("[data-ignore-missing]");
      if (ignore) {
        event.preventDefault();
        var id = ignore.getAttribute("data-ignore-missing");
        window.API.ignoreMissing(id).then(function () {
          var row = ignore.parentNode;
          if (row) row.parentNode.removeChild(row);
        }).catch(function () {});
      }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closeMissingDialog();
    });
  }

  function itemKey(item) {
    return item.type + ":" + item.id;
  }

  // X/Twitter handles are not numeric. A numeric saved key is an internal user id;
  // x.com/<id> is a broken profile URL, so open the canonical /i/user/<id> route.
  function sourceUrl(item) {
    var site = String((item && item.site) || "").trim().toLowerCase();
    var key = String((item && item.key) || "").trim().replace(/^@/, "");
    var pair = key.match(/^([A-Za-z0-9_]{1,15})\s*\(\s*(\d+)\s*\)$/);
    if (site === "twitter" || site === "x") {
      if (pair) return "https://x.com/" + pair[1];
      if (/^\d+$/.test(key)) return "https://x.com/i/user/" + key;
    }
    return (item && item.url) || "";
  }

  function selectionSize() {
    return Object.keys(state.selection).length;
  }

  function selectionList() {
    return Object.keys(state.selection).map(function (key) {
      return state.selection[key];
    });
  }

  function saveSortPrefs() {
    write(LS.sortCol, state.sortCol);
    write(LS.sortDir, state.sortDir);
    write(LS.keepTop, state.keepTop ? "true" : "false");
  }

  function isUnconfirmedStopped(item) {
    return Boolean(item && (item.status === "ENDED" || item.status === "DELETED") && !item.confirmed_at);
  }

  function updateStoppedFilterChip() {
    var btn = byId("dbStoppedFilterBtn");
    var countEl = byId("dbStoppedFilterCount");
    var count = state.allStoppedSources.length;
    if (countEl) {
      countEl.textContent = String(count);
    }
    if (!btn) {
      return;
    }
    btn.classList.toggle("hidden", count === 0 && !state.stoppedOnly);
    btn.classList.toggle("is-active", state.stoppedOnly);
    btn.setAttribute("aria-pressed", state.stoppedOnly ? "true" : "false");
  }

  function updateSiteFilterOptions() {
    var select = byId("dbSiteFilter");
    if (!select) {
      return;
    }
    var counts = {};
    state.allSources.forEach(function (item) {
      var site = String(item.site || "").trim().toLowerCase();
      if (!site) {
        return;
      }
      counts[site] = (counts[site] || 0) + 1;
    });
    var sites = Object.keys(counts).sort();
    var current = state.siteFilter || "";
    var html = '<option value="">사이트 전체 (현재 폴더)</option>';
    sites.forEach(function (site) {
      var selected = site === current ? " selected" : "";
      html += '<option value="' + escapeHtml(site) + '"' + selected + ">" +
        escapeHtml(site) + " (" + counts[site] + ")</option>";
    });
    select.innerHTML = html;
    if (current && !counts[current]) {
      state.siteFilter = "";
    }
    select.value = state.siteFilter || "";
    select.classList.toggle("is-active", Boolean(state.siteFilter));
  }

  function loadStoppedCount(shouldRender) {
    if (!window.API || !window.API.getSources) {
      return Promise.resolve();
    }
    return window.API.getSources().then(function (sources) {
      state.allSources = (sources || []).map(function (item) {
        return Object.assign({}, item, { type: "source" });
      });
      state.allStoppedSources = state.allSources.filter(isUnconfirmedStopped);
      updateSiteFilterOptions();
      updateStoppedFilterChip();
      if (shouldRender) {
        render();
      }
    }).catch(function () {});
  }

  function visibleItems() {
    var query = (byId("dbSearchInput").value || "").trim().toLowerCase();
    var merged;
    if (state.stoppedOnly) {
      merged = state.allStoppedSources.slice();
    } else if (state.siteFilter) {
      merged = state.allSources.slice();
    } else {
      merged = state.folders.concat(state.sources);
    }
    if (state.siteFilter) {
      var targetSite = state.siteFilter.toLowerCase();
      merged = merged.filter(function (item) {
        return String(item.site || "").toLowerCase() === targetSite;
      });
    }
    if (state.tagFilter.include.length || state.tagFilter.exclude.length) {
      merged = merged.filter(matchesTagFilter);
    }
    if (query) {
      merged = merged.filter(function (item) {
        var haystack = [
          item.name,
          item.url,
          item.site,
          item.key,
          item.memo,
          (item.effective_tag_list || []).join(" ")
        ].join(" ").toLowerCase();
        return haystack.indexOf(query) >= 0;
      });
    }
    merged.sort(state.manualOrder ? compareManual : compareItems);
    return merged;
  }

  function compareManual(a, b) {
    if (a.type !== b.type) {
      return a.type === "folder" ? -1 : 1;
    }
    var ao = a.order_index === null || a.order_index === undefined ? Infinity : a.order_index;
    var bo = b.order_index === null || b.order_index === undefined ? Infinity : b.order_index;
    if (ao !== bo) {
      return ao - bo;
    }
    return a.id - b.id;
  }

  function sortValue(item, key) {
    switch (key) {
      case "id":
        return Number(item.id || 0);
      case "name":
        return String(item.name || item.url || "").toLowerCase();
      case "site":
        return String(item.site || "").toLowerCase();
      case "key":
        if (item.type === "folder") {
          return (item.sub_folder_count || 0) * 1000 + (item.item_count || 0);
        }
        return String(item.key || "").toLowerCase();
      case "file_count":
        return Number(item.file_count || 0);
      case "cyc":
        return Number(item.cyc || 0);
      case "recent_file_mtime":
        return item.recent_file_mtime ? Date.parse(item.recent_file_mtime) : 0;
      case "recent_run_at":
        return (item.last_attempt_at || item.recent_run_at)
          ? Date.parse(item.last_attempt_at || item.recent_run_at) : 0;
      case "oldest_err_at":
        return item.oldest_err_at ? Date.parse(item.oldest_err_at) : 0;
      case "tags":
        return (item.effective_tag_list || []).join(",").toLowerCase();
      case "status":
        return String(item.status || "").toLowerCase();
      default:
        return "";
    }
  }

  function compareItems(a, b) {
    if (state.keepTop && a.type !== b.type) {
      return a.type === "folder" ? -1 : 1;
    }
    var av = sortValue(a, state.sortCol);
    var bv = sortValue(b, state.sortCol);
    var result;
    if (typeof av === "number" && typeof bv === "number") {
      result = av - bv;
    } else {
      result = String(av) < String(bv) ? -1 : (String(av) > String(bv) ? 1 : 0);
    }
    if (result === 0) {
      result = a.type === b.type ? (a.id - b.id) : (a.type === "folder" ? -1 : 1);
    }
    return state.sortDir === "asc" ? result : -result;
  }

  function inheritedFlag(item, field) {
    return Boolean(item && item.inherited && item.inherited[field]);
  }

  function overriddenFlag(item, field) {
    return Boolean(item && item.overridden && item.overridden[field] && !inheritedFlag(item, field));
  }

  function inheritedSpan(text, inherited, title, overridden) {
    var cls = inherited ? ' class="is-inherited"' : (overridden ? ' class="is-overridden"' : "");
    var badge = inherited
      ? '<span class="inherited-badge" title="' + escapeHtml(title || "부모에게서 상속됨") + '">상속</span>'
      : (overridden ? '<span class="overridden-badge" title="직접 설정한 값">자체</span>' : "");
    return '<span' + cls + '>' + escapeHtml(text) + "</span>" + badge;
  }

  function tagChips(item) {
    var tags = item.effective_tags || [];
    return tags.map(function (tag) {
      var classes = "tag-chip" + (tag.inherited ? " inherited-active" : "");
      var title = tag.inherited ? "상속된 태그 (" + tag.scope + ")" : "자체 태그";
      title += " · 클릭: 태그로 필터 · Shift/Alt+클릭: 제외";
      return '<span class="' + classes + '" data-tag="' + escapeHtml(tag.name) + '" title="' +
        title + '">' + escapeHtml(tag.name) + "</span>";
    }).join("");
  }

  /** 태그 facet 판정 — effective_tags(상속 포함)의 정확 일치만 본다. */
  function matchesTagFilter(item) {
    var names = (item.effective_tags || []).map(function (tag) {
      return String(tag.name || "").toLowerCase();
    });
    var include = state.tagFilter.include;
    var exclude = state.tagFilter.exclude;
    for (var i = 0; i < include.length; i += 1) {
      if (names.indexOf(include[i]) === -1) {
        return false;
      }
    }
    for (var j = 0; j < exclude.length; j += 1) {
      if (names.indexOf(exclude[j]) !== -1) {
        return false;
      }
    }
    return true;
  }

  function toggleTagFilter(name, exclude) {
    var key = String(name || "").trim().toLowerCase();
    if (!key) {
      return;
    }
    var target = exclude ? state.tagFilter.exclude : state.tagFilter.include;
    var other = exclude ? state.tagFilter.include : state.tagFilter.exclude;
    var at = target.indexOf(key);
    if (at >= 0) {
      target.splice(at, 1);
    } else {
      var otherAt = other.indexOf(key);
      if (otherAt >= 0) {
        other.splice(otherAt, 1);
      }
      target.push(key);
    }
    render();
  }

  function renderTagFilters() {
    var bar = byId("dbTagFilters");
    if (!bar) {
      return;
    }
    var include = state.tagFilter.include;
    var exclude = state.tagFilter.exclude;
    if (!include.length && !exclude.length) {
      bar.classList.add("hidden");
      bar.innerHTML = "";
      return;
    }
    var parts = ['<span class="db-tag-filter-label">태그 필터</span>'];
    include.forEach(function (name) {
      parts.push('<button class="db-tag-filter" type="button" data-tag-filter="' +
        escapeHtml(name) + '" data-mode="include">' + escapeHtml(name) + " ×</button>");
    });
    exclude.forEach(function (name) {
      parts.push('<button class="db-tag-filter is-excluded" type="button" data-tag-filter="' +
        escapeHtml(name) + '" data-mode="exclude">− ' + escapeHtml(name) + " ×</button>");
    });
    parts.push('<button class="db-tag-filter-clear" type="button">해제</button>');
    bar.innerHTML = parts.join("");
    bar.classList.remove("hidden");
  }

  function cellHtml(item, key) {
    switch (key) {
      case "id":
        return '<td class="col-id">' + escapeHtml(item.id) + "</td>";
      case "name": {
        if (item.type === "folder") {
          var count = "📁 " + (item.sub_folder_count || 0) + " · 🔗 " + (item.item_count || 0);
          return '<td class="col-name"><div class="cell-name"><span class="type-icon">📁</span>' +
            '<span class="name-text folder-name">' + escapeHtml(item.name) +
            '</span><span class="count-badge">' + count + "</span></div></td>";
        }
        var label = item.name || item.url || "(이름 없음)";
        var sourceLink = safeUrl(sourceUrl(item));
        var nameHtml = sourceLink
          ? '<a class="source-link" href="' + escapeHtml(sourceLink) +
            '" target="_blank" rel="noreferrer"' +
            ((item.site || "").toLowerCase() === "twitter" || (item.site || "").toLowerCase() === "x"
              ? ' data-source-id="' + item.id + '" data-current-key="' +
                escapeHtml(item.key || "") + '" data-refresh-twitter="1"' : "") +
            ">" + escapeHtml(label) + "</a>"
          : '<span class="source-link">' + escapeHtml(label) + "</span>";
        return '<td class="col-name"><div class="cell-name">' + siteChipHtml(item.site, item.url) +
          nameHtml + "</div></td>";
      }
      case "site":
        // 사이트는 이름만 두면 어느 사이트인지 매번 읽어야 한다 — 아이콘 + 이름.
        return '<td class="col-site">' + (item.type === "folder"
          ? "-"
          : siteChipHtml(item.site, item.url) + " " + escapeHtml(item.site || "-")) +
          "</td>";
      case "key":
        if (item.type === "folder") {
          return "<td class=\"col-key\">-</td>";
        }
        return "<td class=\"col-key\">" + escapeHtml(item.key || "-") + "</td>";
      case "file_count":
        if (item.type === "folder") {
          return "<td class=\"col-filecount\">-</td>";
        }
        return '<td class="col-filecount">' + escapeHtml(item.file_count || 0) + "</td>";
      case "cyc": {
        var cycleInherited = inheritedFlag(item, "cyc");
        var cycleOverridden = overriddenFlag(item, "cyc");
        var cycleText = inheritedSpan(cycleLabel(item), cycleInherited, "부모 폴더에게서 상속된 주기", cycleOverridden);
        var ai = "";
        if (item.type === "source" && item.ai_state && item.ai_state.label) {
          var density = Number(item.ai_state.relative_density || 0);
          var aiClass = density >= 0.6 ? "ai-hot" : (density <= 0.2 ? "ai-cold" : "ai-mid");
          ai = ' <span class="ai-badge ' + aiClass + '" title="KDE 업로드 확률 예측">' +
            escapeHtml(item.ai_state.label) + "</span>";
        }
        return '<td class="col-cyc">' + cycleText + ai + "</td>";
      }
      case "recent_file_mtime":
        return "<td class=\"col-file\">" + escapeHtml(item.type === "source" ? fmtDate(item.recent_file_mtime) : "-") + "</td>";
      case "recent_run_at":
        return "<td class=\"col-run\">" + escapeHtml(item.type === "source" ? fmtDate(item.last_attempt_at || item.recent_run_at) : "-") + "</td>";
      case "oldest_err_at":
        return "<td class=\"col-err\">" + escapeHtml(item.type === "source" ? fmtDate(item.oldest_err_at) : "-") + "</td>";
      case "tags":
        return '<td class="col-tags"><div class="tag-container">' + tagChips(item) + "</div></td>";
      case "status": {
        if (item.type === "folder") {
          return '<td class="col-status">-</td>';
        }
        return '<td class="col-status">' + statusBadge(item) + "</td>";
      }
      default:
        return "<td></td>";
    }
  }

  function actionButtons(item) {
    var html = '<button class="btn btn-sm" type="button" data-action="edit" title="편집">⚙️</button>';
    if (item.type === "source") {
      html += '<button class="btn btn-sm" type="button" data-action="run" title="즉시 수집">⚡</button>';
      if (item.run_status === "running") {
        html += '<button class="btn btn-sm danger" type="button" data-action="stop" ' +
          'title="실행 중인 수집 정지">■</button>';
      }
    }
    // 저장 위치(폴더면 그 폴더의 상위 저장 경로)를 탐색기로 연다.
    // 아이콘은 우클릭 메뉴와 같은 규칙을 쓴다(소스 📂, 폴더 🗂️).
    html += '<button class="btn btn-sm" type="button" data-action="reveal" ' +
      'title="저장 위치 열기 (탐색기)" aria-label="저장 위치 열기">' +
      (item.type === "folder" ? "🗂️" : "📂") + "</button>";
    if (state.stoppedOnly && item.type === "source") {
      html += '<span class="db-inline-stopped-actions">' +
        '<button class="btn btn-sm" type="button" data-quick-confirm="' + escapeHtml(item.id) + '" title="확인완료로 옮기기">확인</button>' +
        '<button class="btn btn-sm primary" type="button" data-quick-restore="' + escapeHtml(item.id) + '" title="정상(ACTIVE)으로 복구">정상 복구</button>' +
        "</span>";
    }
    return html;
  }

  function actionHtml(item) {
    return '<td class="col-actions"><div class="row-actions">' + actionButtons(item) + "</div></td>";
  }

  function itemTitle(item) {
    return item.type === "folder"
      ? (item.name || "(이름 없음)")
      : (item.name || item.url || "(이름 없음)");
  }

  function inheritsAny(item) {
    var flags = (item && item.inherited) || {};
    return Boolean(flags.cyc || flags.log_level || flags.profile || flags.config || flags.save_path);
  }

  function overridesAny(item) {
    var flags = (item && item.overridden) || {};
    return Boolean(flags.cyc || flags.log_level || flags.profile || flags.config || flags.save_path);
  }

  function inheritedBadges(item) {
    var labels = { cyc: "주기", log_level: "로그", profile: "프로파일", config: "config", save_path: "경로" };
    var order = ["cyc", "log_level", "profile", "config", "save_path"];
    var html = order.filter(function (k) {
      return item.inherited && item.inherited[k];
    }).map(function (k) {
      return '<span class="inherited-badge">' + labels[k] + " 상속</span>";
    }).join("");
    html += order.filter(function (k) {
      return item.overridden && item.overridden[k] && !(item.inherited && item.inherited[k]);
    }).map(function (k) {
      return '<span class="overridden-badge">' + labels[k] + " 자체</span>";
    }).join("");
    return html;
  }

  function itemMeta(item) {
    if (item.type === "folder") {
      return "📁 " + (item.sub_folder_count || 0) + " · 🔗 " + (item.item_count || 0);
    }
    return (item.site || "-") + (item.key ? " · " + item.key : "") +
      " · 📄 " + (item.file_count || 0);
  }

  function statusHtml(item) {
    if (item.type !== "source") {
      return "";
    }
    return statusBadge(item);
  }

  function rowHtml(item, index) {
    var key = itemKey(item);
    var selected = state.selection[key] ? " selected-row" : "";
    var cells = state.colOrder.filter(function (columnKey) {
      return state.colVis[columnKey];
    }).map(function (columnKey) {
      return cellHtml(item, columnKey);
    }).join("");
    return '<tr class="db-item ' + item.type + '-row' + selected + confirmedCls(item) + '"' +
      confirmedTitle(item) + ' data-key="' + key +
      '" data-type="' + item.type + '" data-id="' + item.id + '">' +
      '<td class="col-seq">' + (index + 1) + "</td>" + cells +
      '<td class="col-filler"></td>' + actionHtml(item) + "</tr>";
  }

  function thumbEnabled() {
    var settings = window.AppSettings;
    return !(settings && settings.dbThumbnails === false);
  }

  function gridThumbHtml(item) {
    if (item.type !== "source" || !thumbEnabled()) {
      return "";
    }
    return '<div class="db-card-thumb" data-thumb-id="' + item.id +
      '" data-thumb-limit="4"><span class="db-thumb-placeholder">🖼</span></div>';
  }

  function compactThumbHtml(item) {
    if (item.type !== "source" || !thumbEnabled()) {
      return "";
    }
    return '<span class="db-compact-thumb" data-thumb-id="' + item.id +
      '" data-thumb-limit="1"><span class="db-thumb-placeholder">🖼</span></span>';
  }

  function gridCard(item, index) {
    var key = itemKey(item);
    var selected = state.selection[key] ? " selected-row" : "";
    var typeIcon = item.type === "folder" ? "📁" : siteChipHtml(item.site, item.url);
    var handle = state.manualOrder ? '<span class="drag-handle" title="드래그로 순서 변경">⠿</span>' : "";
    return '<article class="db-grid-card db-item' + selected + confirmedCls(item) + '"' +
      confirmedTitle(item) + ' data-key="' + key +
      '" data-type="' + item.type + '" data-id="' + item.id + '">' +
      '<div class="db-card-head">' + handle +
        '<span class="seq-badge">#' + (index + 1) + "</span>" +
        '<span class="id-badge">ID ' + escapeHtml(item.id) + "</span>" +
        statusHtml(item) +
      "</div>" +
      gridThumbHtml(item) +
      '<div class="db-card-title">' + typeIcon + " " + escapeHtml(itemTitle(item)) + "</div>" +
      '<div class="muted db-card-sub">' + escapeHtml(itemMeta(item)) + "</div>" +
      (inheritsAny(item) || overridesAny(item) ? '<div class="inherited-badges">' + inheritedBadges(item) + "</div>" : "") +
      '<div class="tag-container">' + tagChips(item) + "</div>" +
      '<div class="card-actions">' + actionButtons(item) + "</div>" +
      "</article>";
  }

  function compactRow(item, index) {
    var key = itemKey(item);
    var selected = state.selection[key] ? " selected-row" : "";
    var typeIcon = item.type === "folder" ? "📁" : siteChipHtml(item.site, item.url);
    var handle = state.manualOrder ? '<span class="drag-handle" title="드래그로 순서 변경">⠿</span>' : "";
    return '<div class="db-compact-row db-item' + selected + confirmedCls(item) + '"' +
      confirmedTitle(item) + ' data-key="' + key +
      '" data-type="' + item.type + '" data-id="' + item.id + '">' + handle +
      '<span class="seq-badge">#' + (index + 1) + "</span>" +
      '<span class="id-badge">' + escapeHtml(item.id) + "</span>" +
      compactThumbHtml(item) +
      '<span class="compact-title">' + typeIcon + " " + escapeHtml(itemTitle(item)) + "</span>" +
      '<span class="muted compact-meta">' + escapeHtml(itemMeta(item)) + "</span>" +
      (inheritsAny(item) || overridesAny(item) ? '<span class="inherited-badges">' + inheritedBadges(item) + "</span>" : "") +
      statusHtml(item) +
      '<span class="row-actions">' + actionButtons(item) + "</span>" +
      "</div>";
  }

  var thumbObserver = null;
  var thumbData = {};

  // 썸네일/미디어 목록 캐시 상한. 폴더를 오래 오가면 키가 무한히 쌓여(소스 수 × 파일 수)
  // 세션이 길어질수록 메모리를 먹었다. 넘치면 가장 먼저 들어온 키부터 버린다(FIFO).
  var CACHE_LIMIT = 300;

  function cacheStore(cache, key, value) {
    cache[key] = value;
    var keys = Object.keys(cache);
    var overflow = keys.length - CACHE_LIMIT;
    for (var i = 0; i < overflow; i += 1) {
      delete cache[keys[i]];
    }
  }

  function thumbCacheKey(id, item) {
    return id + ":" + (item ? (item.recent_file_mtime || item.recent_run_at || "") : "");
  }

  // 원격(기기 토큰)에서는 `<img src>` 가 401 이라 공용 클라이언트가 blob 으로 물려준다.
  function attachThumbs(node) {
    var imgs = node.querySelectorAll("img.db-thumb-img[data-media-path]");
    Array.prototype.forEach.call(imgs, function (img) {
      if (window.API && window.API.attachImage) {
        window.API.attachImage(img);
      } else {
        img.src = img.getAttribute("data-media-path");
      }
    });
  }

  function renderThumbNode(node, images, limit) {
    if (!images || !images.length) {
      return;
    }
    var picked = images.slice(0, limit);
    node.classList.add("has-thumb");
    node.dataset.count = String(picked.length);
    node.innerHTML = picked.map(function (image) {
      var src = image.url + "?v=" + encodeURIComponent(image.mtime || "");
      return '<img class="db-thumb-img" loading="lazy" draggable="false" alt="" data-media-path="' +
        escapeHtml(src) + '" data-media-name="' + escapeHtml(image.name || "") + '">';
    }).join("");
    attachThumbs(node);
  }

  function loadThumb(node) {
    var id = parseInt(node.dataset.thumbId, 10);
    var limit = parseInt(node.dataset.thumbLimit, 10) || 1;
    if (isNaN(id)) {
      return;
    }
    var item = itemByKey("source:" + id);
    var key = thumbCacheKey(id, item);
    if (thumbData[key]) {
      renderThumbNode(node, thumbData[key], limit);
      return;
    }
    window.API.getSourceImages(id, limit).then(function (result) {
      var images = (result && result.images) || [];
      cacheStore(thumbData, key, images);
      renderThumbNode(node, images, limit);
    }).catch(function () {});
  }

  // 모자이크는 4장까지만 그리지만, 확대 뷰에서는 최근 파일을 넘겨볼 수 있어야 한다.
  // 썸네일과 같은 엔드포인트를 상한(24)까지 받아 목록으로 쓴다.
  var sourceMediaCache = {};

  function sourceMediaItems(id, item) {
    var key = thumbCacheKey(id, item);
    if (sourceMediaCache[key]) {
      return Promise.resolve(sourceMediaCache[key]);
    }
    return window.API.getSourceImages(id, 24).then(function (result) {
      var images = (result && result.images) || [];
      var list = images.map(function (image) {
        return {
          src: image.url,
          name: image.name || "",
          site: (item && item.site) || "",
          uploader: (item && item.key) || "",
          when: item && item.recent_file_mtime ? fmtDate(item.recent_file_mtime) : "",
          postUrl: (item && item.post_url) || "",
          sourceId: id
        };
      });
      cacheStore(sourceMediaCache, key, list);
      return list;
    }).catch(function () {
      return [];
    });
  }

  function setupThumbnails() {
    var nodes = document.querySelectorAll(
      ".db-card-thumb[data-thumb-id], .db-compact-thumb[data-thumb-id]"
    );
    if (!nodes.length) {
      return;
    }
    if (!("IntersectionObserver" in window)) {
      Array.prototype.forEach.call(nodes, loadThumb);
      return;
    }
    if (!thumbObserver) {
      thumbObserver = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            thumbObserver.unobserve(entry.target);
            loadThumb(entry.target);
          }
        });
      }, { rootMargin: "120px" });
    }
    Array.prototype.forEach.call(nodes, function (node) {
      thumbObserver.observe(node);
    });
  }

  // ---------------------------------------------------------------- 라이트박스
  // DB 썸네일과 홈 타일이 함께 쓰는 확대 뷰. 한 장이 아니라 **목록 + 현재 위치**를 들고
  // 있어 좌우 넘김·캡션·액션이 된다. 원격(기기 토큰)에서는 원본(full=1)도 blob 으로 받는다.
  // group: 같은 게시물의 여러 장을 하나로 묶는 키. 넘길 때 이 안에서는 장을 바꾸고, 경계를
  // 넘어서면 다음/이전 게시물의 첫 장으로 이어진다(두 동작이 같은 버튼을 두고 다투지 않게).
  // more: 아직 펼치지 않은 묶음(대표 썸네일 한 장만 들고 있다). expand 로 나머지 장을 받는다.
  var lbState = { items: [], index: 0, url: "", zoomed: false, bound: false, expand: null };

  function lbBox() {
    return byId("imageLightbox");
  }

  function lbItem(raw) {
    var item = raw || {};
    var src = item.src || item.path || "";
    if (!src) {
      return null;
    }
    // 게시물 링크도 외부 데이터다. http(s) 가 아니면 링크를 비운다(테스트가 이 함수만
    // 떼어내 실행하므로 safeUrl 을 부르지 않고 같은 규칙을 여기 적는다).
    var postUrl = String(item.postUrl || "").trim();
    return {
      src: src,
      full: item.full || src + (src.indexOf("?") >= 0 ? "&" : "?") + "full=1",
      site: item.site || "",
      uploader: item.uploader || "",
      when: item.when || "",
      postUrl: /^https?:\/\//i.test(postUrl) ? postUrl : "",
      sourceId: item.sourceId || null,
      group: item.group == null ? "" : String(item.group),
      more: !!item.more,
      // 펼칠 때 원본 항목을 다시 찾을 수 있게 넘겨준 값을 그대로 들고 있는다.
      ref: item
    };
  }

  // 같은 group 키가 이어진 구간을 묶음으로 본다. 키가 없는 목록(DB 썸네일처럼 소스 한 곳의
  // 이미지만 늘어놓는 경우)은 전체가 한 묶음이 되어 예전과 똑같이 동작한다.
  function lbGroups() {
    var groups = [];
    lbState.items.forEach(function (item, index) {
      var last = groups[groups.length - 1];
      if (last && last.key === item.group) {
        last.end = index;
        return;
      }
      groups.push({ key: item.group, start: index, end: index });
    });
    return groups;
  }

  function lbGroupAt(index) {
    var groups = lbGroups();
    for (var i = 0; i < groups.length; i += 1) {
      if (index >= groups[i].start && index <= groups[i].end) {
        return { group: groups[i], at: i, count: groups.length };
      }
    }
    return null;
  }

  function releaseLightboxUrl() {
    if (!lbState.url) {
      return;
    }
    try {
      window.URL.revokeObjectURL(lbState.url);
    } catch (error) {
      /* 해제 실패는 무시 */
    }
    lbState.url = "";
  }

  function setLightboxImage(url) {
    var box = lbBox();
    var img = box ? box.querySelector("img") : null;
    if (!img) {
      return;
    }
    if (!window.API || !window.API.mediaNeedsAuth || !window.API.mediaNeedsAuth()) {
      img.src = url;
      return;
    }
    // 원격에서는 원본도 기기 토큰이 필요하다 — 썸네일과 같은 경로로 받아 물린다.
    window.API.requestBlob(url).then(function (blob) {
      releaseLightboxUrl();
      lbState.url = window.URL.createObjectURL(blob);
      img.src = lbState.url;
    }).catch(function () {
      img.src = url;
    });
  }

  function setLightboxText(selector, text) {
    var box = lbBox();
    var node = box ? box.querySelector(selector) : null;
    if (node) {
      node.textContent = text || "";
    }
  }

  function setLightboxLink(selector, href) {
    var box = lbBox();
    var node = box ? box.querySelector(selector) : null;
    if (!node) {
      return;
    }
    if (href) {
      node.setAttribute("href", href);
      node.hidden = false;
    } else {
      node.removeAttribute("href");
      node.hidden = true;
    }
  }

  // 위치 표시. 묶음이 여럿이면 "이미지 2 / 5 · 게시물 3 / 18" 로 두 단계를 함께 보여준다.
  // 묶음이 하나뿐이면(예전과 같은 평면 목록) 전체 위치만 남긴다 — 굳이 "게시물 1 / 1" 을 붙이지 않는다.
  function lbPosLabel(here, total) {
    if (!here) {
      return "";
    }
    var image = here.group.end - here.group.start + 1;
    if (here.count < 2) {
      return total > 1 ? lbState.index + 1 + " / " + total : "";
    }
    var label = "게시물 " + (here.at + 1) + " / " + here.count;
    if (image > 1) {
      label = "이미지 " + (lbState.index - here.group.start + 1) + " / " + image + " · " + label;
    }
    return label;
  }

  function renderLightbox() {
    var box = lbBox();
    var item = lbState.items[lbState.index];
    if (!box || !item) {
      return;
    }
    var img = box.querySelector("img");
    if (img) {
      img.classList.remove("is-zoomed");
      img.style.transformOrigin = "";
      img.alt = item.uploader || item.site || "";
    }
    lbState.zoomed = false;
    setLightboxImage(item.full);
    var total = lbState.items.length;
    var here = lbGroupAt(lbState.index);
    box.classList.toggle("is-single", total < 2);
    // 게시물이 하나뿐이면 넘어갈 곳이 없다 — 게시물 이동 버튼은 숨긴다.
    box.classList.toggle("is-single-group", !here || here.count < 2);
    setLightboxText(".lb-site", item.site);
    setLightboxText(".lb-uploader", item.uploader);
    setLightboxText(".lb-when", item.when);
    setLightboxText(".lb-pos", lbPosLabel(here, total));
    setLightboxLink(".lb-post", item.postUrl);
    setLightboxLink(".lb-save", item.full);
    var source = box.querySelector(".lb-source");
    if (source) {
      source.hidden = !item.sourceId;
    }
  }

  // options.expand(item) → Promise<items[]>: 아직 펼치지 않은 묶음을 그 자리에서 채운다.
  // 최근수집처럼 게시물마다 이미지 목록을 따로 받아야 하는 화면이 쓴다.
  function openLightbox(items, index, options) {
    var list = (Array.isArray(items) ? items : [items])
      .map(lbItem)
      .filter(function (item) { return item !== null; });
    if (!list.length) {
      return;
    }
    var start = Math.min(Math.max(parseInt(index, 10) || 0, 0), list.length - 1);
    var box = lbBox();
    if (!box) {
      window.open(list[start].full, "_blank");
      return;
    }
    lbState.items = list;
    lbState.index = start;
    lbState.expand = options && typeof options.expand === "function" ? options.expand : null;
    if (!lbState.bound) {
      bindLightbox();
      lbState.bound = true;
    }
    box.classList.remove("hidden");
    document.body.classList.add("lightbox-open");
    renderLightbox();
    // 연 게시물이 여러 장짜리면 펼친 뒤에 보여준다(대표 한 장만 보여주고 끝내지 않는다).
    lbExpandCurrent(false);
    var close = box.querySelector("[data-lb='close']");
    if (close && close.focus) {
      try {
        close.focus({ preventScroll: true });
      } catch (error) {
        /* 포커스 실패는 무시 */
      }
    }
  }

  function closeLightbox() {
    var box = lbBox();
    lbState.items = [];
    lbState.index = 0;
    lbState.zoomed = false;
    lbState.expand = null;
    document.body.classList.remove("lightbox-open");
    if (box) {
      box.classList.add("hidden");
      var img = box.querySelector("img");
      if (img) {
        img.classList.remove("is-zoomed");
        img.style.transformOrigin = "";
        img.removeAttribute("src");
      }
    }
    releaseLightboxUrl();
  }

  // 아직 펼치지 않은 묶음이면 expand 로 나머지 장을 받아 같은 자리에 끼워 넣는다.
  // landAtEnd 는 뒤로 넘어왔을 때(이전 게시물) 그 묶음의 마지막 장에서 시작하기 위한 것이다.
  function lbExpandCurrent(landAtEnd) {
    var item = lbState.items[lbState.index];
    if (!item || !item.more || !lbState.expand) {
      return Promise.resolve(false);
    }
    var index = lbState.index;
    var key = item.group;
    return Promise.resolve(lbState.expand(item)).then(function (raw) {
      var list = (Array.isArray(raw) ? raw : [])
        .map(lbItem)
        .filter(function (entry) { return entry !== null; });
      // 그 사이 목록이 바뀌었으면(닫았거나 다른 곳으로 넘어갔다) 손대지 않는다.
      if (lbState.items[index] !== item) {
        return false;
      }
      if (!list.length) {
        // 못 받았으면 다시 시도하지 않는다 — 그 자리는 한 장짜리 묶음으로 남는다.
        item.more = false;
        renderLightbox();
        return false;
      }
      list.forEach(function (entry) {
        entry.group = key;
        entry.more = false;
      });
      lbState.items = lbState.items
        .slice(0, index)
        .concat(list, lbState.items.slice(index + 1));
      lbState.index = landAtEnd ? index + list.length - 1 : index;
      renderLightbox();
      return true;
    }).catch(function () {
      item.more = false;
      renderLightbox();
      return false;
    });
  }

  // 좌우 넘김 = 사진 한 장씩. 게시물 경계를 지나면 다음 게시물의 첫 장으로 이어진다.
  function stepLightbox(delta) {
    var total = lbState.items.length;
    if (total < 2) {
      return;
    }
    // 끝에서 한 번 더 넘기면 반대편으로 감는다(18장을 훑을 때 방향을 바꿀 일이 없다).
    lbState.index = (lbState.index + delta + total) % total;
    renderLightbox();
    lbExpandCurrent(delta < 0);
  }

  // 게시물 이동 = 묶음 단위. 여러 장짜리 게시물을 통째로 건너뛴다.
  function stepLightboxGroup(delta) {
    var total = lbState.items.length;
    var here = lbGroupAt(lbState.index);
    if (total < 2 || !here || here.count < 2) {
      return;
    }
    var groups = lbGroups();
    var target = groups[(here.at + delta + groups.length) % groups.length];
    if (!target) {
      return;
    }
    lbState.index = delta > 0 ? target.start : target.end;
    renderLightbox();
    lbExpandCurrent(delta < 0);
  }

  function toggleLightboxZoom(event) {
    var box = lbBox();
    var img = box ? box.querySelector("img") : null;
    if (!img || !img.getAttribute("src")) {
      return;
    }
    lbState.zoomed = !lbState.zoomed;
    img.style.transformOrigin = "";
    if (lbState.zoomed && event && img.getBoundingClientRect) {
      // 확대 기준점을 누른 곳으로 옮긴다 — 2배 확대는 화면 밖으로 잘리기 쉽다.
      var rect = img.getBoundingClientRect();
      var x = rect.width ? (event.clientX - rect.left) / rect.width : 0.5;
      var y = rect.height ? (event.clientY - rect.top) / rect.height : 0.5;
      var clampedX = Math.min(1, Math.max(0, x)) * 100;
      var clampedY = Math.min(1, Math.max(0, y)) * 100;
      img.style.transformOrigin = clampedX + "% " + clampedY + "%";
    }
    img.classList.toggle("is-zoomed", lbState.zoomed);
  }

  function openLightboxSource(event) {
    if (event) {
      event.preventDefault();
      event.stopPropagation();
    }
    var item = lbState.items[lbState.index];
    if (!item || !item.sourceId || !window.Modals || !window.Modals.openSource) {
      return;
    }
    var sourceId = item.sourceId;
    closeLightbox();
    window.API.getSource(sourceId).then(function (source) {
      window.Modals.openSource(source);
    }).catch(function () {
      if (window.Toast) {
        window.Toast.show("소스 정보를 열지 못했습니다.", "error");
      }
    });
  }

  function bindLightbox() {
    var box = lbBox();
    if (!box) {
      return;
    }
    var touch = null;
    box.addEventListener("click", function (event) {
      var action = event.target.closest ? event.target.closest("[data-lb]") : null;
      if (action) {
        var name = action.getAttribute("data-lb");
        if (name === "close") {
          event.preventDefault();
          closeLightbox();
        } else if (name === "prev") {
          event.preventDefault();
          stepLightbox(-1);
        } else if (name === "next") {
          event.preventDefault();
          stepLightbox(1);
        } else if (name === "prev-group") {
          event.preventDefault();
          stepLightboxGroup(-1);
        } else if (name === "next-group") {
          event.preventDefault();
          stepLightboxGroup(1);
        } else if (name === "source") {
          openLightboxSource(event);
        }
        return;
      }
      if (event.target.closest && event.target.closest(".lb-bar")) {
        return;
      }
      // 배경(이미지 바깥)만 닫기 — 이미지 더블클릭은 확대라 두 번 클릭으로 닫히면 안 된다.
      if (event.target === box) {
        closeLightbox();
      }
    });
    box.addEventListener("dblclick", function (event) {
      if (event.target.tagName === "IMG") {
        event.preventDefault();
        toggleLightboxZoom(event);
      }
    });
    box.addEventListener("touchstart", function (event) {
      var point = event.touches && event.touches[0];
      touch = point ? { x: point.clientX, y: point.clientY } : null;
    }, { passive: true });
    box.addEventListener("touchend", function (event) {
      if (!touch) {
        return;
      }
      var point = event.changedTouches && event.changedTouches[0];
      var start = touch;
      touch = null;
      if (!point) {
        return;
      }
      var dx = point.clientX - start.x;
      var dy = point.clientY - start.y;
      if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) {
        stepLightbox(dx > 0 ? -1 : 1);
      } else if (dy > 90 && Math.abs(dy) > Math.abs(dx)) {
        closeLightbox();
      }
    }, { passive: true });
    document.addEventListener("keydown", function (event) {
      if (lbState.items.length === 0) {
        return;
      }
      if (event.key === "Escape") {
        closeLightbox();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        // Shift 를 누른 채면 게시물 단위로 건너뛴다 — 여러 장짜리를 통째로 지나갈 때 쓴다.
        if (event.shiftKey) {
          stepLightboxGroup(-1);
        } else {
          stepLightbox(-1);
        }
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        if (event.shiftKey) {
          stepLightboxGroup(1);
        } else {
          stepLightbox(1);
        }
      } else if (event.key === "PageUp") {
        event.preventDefault();
        stepLightboxGroup(-1);
      } else if (event.key === "PageDown") {
        event.preventDefault();
        stepLightboxGroup(1);
      }
    });
  }

  function bindThumbInteractions() {
    function handle(event) {
      var img = event.target.closest ? event.target.closest(".db-thumb-img") : null;
      if (!img) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      // blob 으로 물린 뒤에는 src 가 objectURL 이라 경로로 못 쓴다 — 원본 경로를 따로 들고 있는다.
      var path = img.getAttribute("data-media-path") || img.getAttribute("src") || "";
      var thumb = img.closest ? img.closest("[data-thumb-id]") : null;
      var id = thumb ? parseInt(thumb.getAttribute("data-thumb-id"), 10) : NaN;
      if (isNaN(id)) {
        openLightbox([{ src: path }], 0);
        return;
      }
      // 한 장씩 열면 같은 소스의 다른 장은 볼 방법이 없다 — 목록으로 열고 누른 장에서 시작한다.
      var name = img.getAttribute("data-media-name") || "";
      sourceMediaItems(id, itemByKey("source:" + id)).then(function (list) {
        if (list.length < 2) {
          openLightbox([{ src: path }], 0);
          return;
        }
        var start = 0;
        for (var i = 0; i < list.length; i += 1) {
          if (name && list[i].name === name) {
            start = i;
            break;
          }
        }
        openLightbox(list, start);
      });
    }
    document.addEventListener("click", handle, true);
    document.addEventListener("dblclick", handle, true);
  }

  function applyViewVisibility() {
    var wrap = document.querySelector("#explorerMainView .table-wrap");
    var alt = byId("dbAltView");
    var mainView = byId("explorerMainView");
    if (wrap) {
      wrap.classList.toggle("hidden", state.view !== "table");
    }
    if (alt) {
      alt.classList.toggle("hidden", state.view === "table");
    }
    if (mainView) {
      mainView.classList.remove("view-table", "view-grid", "view-compact");
      mainView.classList.add("view-" + state.view);
    }
    var manualChip = byId("manualOrderBtn");
    if (manualChip) {
      manualChip.classList.toggle("active", state.manualOrder);
    }
  }

  function render() {
    if (dragActive) {
      pendingRender = true;
      return;
    }
    renderBreadcrumb();
    renderHeader();
    updateStatusBar();
    renderTagFilters();
    applyViewVisibility();
    var items = visibleItems();
    var emptyTip = byId("emptyTip");
    var mainView = byId("explorerMainView");
    var tbody = document.querySelector("#itemTable tbody");
    var altView = byId("dbAltView");
    if (!items.length) {
      if (tbody) {
        tbody.innerHTML = "";
      }
      if (altView) {
        altView.innerHTML = "";
      }
      emptyTip.classList.remove("hidden");
      if (mainView) {
        mainView.classList.add("is-empty");
      }
      updateBatchBar();
      return;
    }
    emptyTip.classList.add("hidden");
    if (mainView) {
      mainView.classList.remove("is-empty");
    }
    if (state.view === "table") {
      if (altView) {
        altView.innerHTML = "";
      }
      tbody.innerHTML = items.map(rowHtml).join("");
    } else if (state.view === "grid") {
      tbody.innerHTML = "";
      altView.innerHTML = '<div class="db-grid">' + items.map(gridCard).join("") + "</div>";
    } else {
      tbody.innerHTML = "";
      altView.innerHTML = '<div class="db-compact">' + items.map(compactRow).join("") + "</div>";
    }
    ensureSortable();
    bindRowEvents();
    setupThumbnails();
    updateBatchBar();
  }

  function renderBreadcrumb() {
    var bar = byId("breadcrumbBar");
    bar.innerHTML = "";
    state.breadcrumb.forEach(function (crumb, index) {
      var isLast = index === state.breadcrumb.length - 1;
      var span = document.createElement("span");
      span.className = "breadcrumb-item" + (isLast ? " current" : "");
      span.textContent = crumb.id === null ? "루트" : crumb.name;
      span.dataset.crumbId = crumb.id === null ? "" : String(crumb.id);
      span.dataset.crumbName = crumb.id === null ? "루트" : (crumb.name || "");
      if (!isLast) {
        span.addEventListener("click", function () {
          navigateTo(crumb.id);
        });
        bar.appendChild(span);
        var sep = document.createElement("span");
        sep.className = "breadcrumb-sep";
        sep.textContent = "›";
        bar.appendChild(sep);
      } else {
        bar.appendChild(span);
      }
    });
    var upButton = byId("dbUpBtn");
    if (state.parentId === null) {
      upButton.disabled = true;
      upButton.classList.add("muted");
    } else {
      upButton.disabled = false;
      upButton.classList.remove("muted");
    }
  }

  function renderHeader() {
    var thead = document.querySelector("#itemTable thead");
    var html = state.colOrder.filter(function (key) {
      return state.colVis[key];
    }).map(function (key) {
      var def = columnDef(key);
      var width = state.colWidths[key] || def.width;
      var icon = state.sortCol === key ? (state.sortDir === "asc" ? " ▲" : " ▼") : "";
      return '<th class="' + def.className + ' resizable" data-key="' + key + '" style="width:' +
        width + 'px;">' + escapeHtml(def.label) +
        '<span class="sort-icon">' + icon + "</span>" +
        '<span class="resizer" title="드래그하여 폭 조절"></span></th>';
    }).join("");
    thead.innerHTML = '<tr><th class="col-seq" title="표시 순번">#</th>' + html +
      '<th class="col-filler"></th><th class="col-actions"></th></tr>';
    bindHeaderEvents();
    setupHeaderSortable();
  }

  function applySort(key) {
    if (state.manualOrder) {
      return;
    }
    if (state.sortCol === key) {
      state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
    } else {
      state.sortCol = key;
      state.sortDir = "asc";
    }
    saveSortPrefs();
    render();
  }

  var headerSortable = null;
  var headerDragging = false;
  var suppressSortClick = false;

  function isFinePointer() {
    try {
      return window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    } catch (error) {
      return true;
    }
  }

  function setupHeaderSortable() {
    if (headerSortable) {
      try {
        headerSortable.destroy();
      } catch (error) {
        /* noop */
      }
      headerSortable = null;
    }
    if (!window.Sortable || !isFinePointer() || touchMode) {
      return;
    }
    var row = document.querySelector("#itemTable thead tr");
    if (!row) {
      return;
    }
    headerSortable = window.Sortable.create(row, {
      animation: 150,
      delay: 300,
      delayOnTouchOnly: false,
      draggable: "th.resizable",
      filter: ".resizer",
      preventOnFilter: true,
      forceFallback: true,
      fallbackClass: "header-sortable-fallback",
      ghostClass: "header-sortable-ghost",
      onStart: function () {
        headerDragging = true;
        suppressSortClick = true;
      },
      onEnd: function () {
        headerDragging = false;
        window.setTimeout(function () {
          var keys = [];
          Array.prototype.forEach.call(row.querySelectorAll("th.resizable"), function (th) {
            if (th.dataset.key) {
              keys.push(th.dataset.key);
            }
          });
          if (!keys.length) {
            render();
            return;
          }
          var cursor = 0;
          var merged = state.colOrder.map(function (key) {
            if (state.colVis[key]) {
              return keys[cursor++] || key;
            }
            return key;
          });
          state.colOrder = merged;
          write(LS.colOrder, JSON.stringify(state.colOrder));
          render();
        }, 0);
      },
      onUnchoose: function () {
        headerDragging = false;
      }
    });
  }

  function bindHeaderEvents() {
    var headerRow = document.querySelector("#itemTable thead tr");
    var pressTimer = null;
    var startX = 0;
    var startY = 0;
    var longPressed = false;

    Array.prototype.forEach.call(headerRow.querySelectorAll("th.resizable"), function (th) {
      var resizer = th.querySelector(".resizer");
      if (!resizer) {
        return;
      }
      resizer.addEventListener("pointerdown", function (event) {
        event.stopPropagation();
        event.preventDefault();
        var startPosition = event.clientX;
        var startWidth = th.offsetWidth;
        var key = th.dataset.key;
        th.classList.add("resizing");
        function move(moveEvent) {
          var width = startWidth + (moveEvent.clientX - startPosition);
          if (width < MIN_COL_WIDTH) {
            width = MIN_COL_WIDTH;
          }
          th.style.width = width + "px";
          state.colWidths[key] = Math.round(width);
        }
        function up() {
          document.removeEventListener("pointermove", move);
          document.removeEventListener("pointerup", up);
          th.classList.remove("resizing");
          write(LS.colWidths, JSON.stringify(state.colWidths));
        }
        document.addEventListener("pointermove", move);
        document.addEventListener("pointerup", up);
      });
    });

    headerRow.addEventListener("pointerdown", function (event) {
      if (event.target.closest(".resizer")) {
        return;
      }
      startX = event.clientX;
      startY = event.clientY;
      longPressed = false;
      suppressSortClick = false;
      if (!touchMode && event.pointerType === "mouse") {
        return;
      }
      pressTimer = window.setTimeout(function () {
        longPressed = true;
        window.Modals.openColumns({ x: event.clientX, y: event.clientY });
      }, 450);
    });

    headerRow.addEventListener("pointermove", function (event) {
      if (pressTimer && (Math.abs(event.clientX - startX) > 10 || Math.abs(event.clientY - startY) > 10)) {
        window.clearTimeout(pressTimer);
        pressTimer = null;
      }
    });

    headerRow.addEventListener("pointerup", function (event) {
      if (pressTimer) {
        window.clearTimeout(pressTimer);
        pressTimer = null;
      }
      if (longPressed) {
        return;
      }
      if (suppressSortClick) {
        suppressSortClick = false;
        return;
      }
      if (headerDragging) {
        return;
      }
      var th = event.target.closest("th.resizable");
      if (th && th.dataset.key) {
        applySort(th.dataset.key);
      }
    });

    headerRow.addEventListener("contextmenu", function (event) {
      if (event.target.closest(".resizer")) {
        return;
      }
      event.preventDefault();
      window.Modals.openColumns({ x: event.clientX, y: event.clientY });
    });
  }

  function selectItem(item, selected) {
    var key = itemKey(item);
    if (selected) {
      state.selection[key] = { type: item.type, id: item.id };
      if (!state.selectionMode) {
        state.selectionMode = true;
        // 선택 모드에서는 행 버튼을 띄우지 않는다 (일괄 작업은 하단 바가 맡는다)
        setTouchActiveRow(null);
      }
    } else {
      delete state.selection[key];
      if (!selectionSize()) {
        state.selectionMode = false;
      }
    }
    updateRowSelection();
    updateBatchBar();
  }

  function clearSelection() {
    state.selection = {};
    state.selectionMode = false;
    updateRowSelection();
    updateBatchBar();
  }

  function updateRowSelection() {
    Array.prototype.forEach.call(document.querySelectorAll(".db-item"), function (row) {
      row.classList.toggle("selected-row", Boolean(state.selection[row.dataset.key]));
    });
  }

  function updateBatchBar() {
    var bar = byId("batchActionsBar");
    var count = selectionSize();
    byId("batchCount").textContent = count;
    if (count > 0) {
      bar.classList.remove("hidden");
      bar.scrollLeft = 0;
      populateMoveSelect();
    } else {
      bar.classList.add("hidden");
    }
  }

  function populateMoveSelect() {
    var select = byId("batchMoveSelect");
    window.API.getFolders().then(function (folders) {
      select.innerHTML = "";
      var rootOption = document.createElement("option");
      rootOption.value = "";
      rootOption.textContent = "루트로 이동";
      select.appendChild(rootOption);
      folders.forEach(function (folder) {
        var option = document.createElement("option");
        option.value = String(folder.id);
        option.textContent = folder.name;
        select.appendChild(option);
      });
    }).catch(function () {});
  }

  function itemByKey(key) {
    var parts = key.split(":");
    var id = parseInt(parts[1], 10);
    var pool = parts[0] === "folder"
      ? state.folders
      : ((state.stoppedOnly || state.siteFilter) ? state.allSources.concat(state.sources) : state.sources);
    return pool.filter(function (item) {
      return item.id === id;
    })[0] || null;
  }

  function openRow(row) {
    var item = itemByKey(row.dataset.key);
    if (!item) {
      return;
    }
    if (item.type === "folder") {
      navigateTo(item.id);
    } else {
      window.Modals.openSource(item);
    }
  }

  function updateStatusBar() {
    if (state.stoppedOnly) {
      var stoppedLabel = state.siteFilter
        ? "미확인 종료·소실 (" + state.siteFilter + ") " + visibleItems().length + "건"
        : "미확인 종료·소실 " + visibleItems().length + "건";
      byId("dbStatusCounts").textContent = stoppedLabel;
      updateStoppedFilterChip();
      return;
    }
    if (state.siteFilter) {
      byId("dbStatusCounts").textContent =
        state.siteFilter + " 전체 " + visibleItems().length + "건";
      updateStoppedFilterChip();
      return;
    }
    var text = "폴더 " + state.folders.length + " · 소스 " + state.sources.length;
    if (state.tagFilter.include.length || state.tagFilter.exclude.length) {
      text += " · 표시 " + visibleItems().length;
    }
    byId("dbStatusCounts").textContent = text;
    updateStoppedFilterChip();
  }

  function setLoading() {
    var visibleColumns = state.colOrder.filter(function (key) {
      return state.colVis[key];
    }).length + 3;
    document.querySelector("#itemTable tbody").innerHTML =
      '<tr><td class="loading-cell" colspan="' + visibleColumns + '">불러오는 중...</td></tr>';
    byId("emptyTip").classList.add("hidden");
    byId("dbStatusCounts").textContent = "불러오는 중...";
  }

  // 행 버튼(⚙️ 편집 / ⚡ 즉시 수집 / ■ 정지)의 실제 동작.
  // click 과 pointerup 좌표 양쪽에서 부르므로 한 제스처에서 두 번 실행되지 않도록 시각으로 막는다.
  function activateRowAction(row, button) {
    var action = button && button.dataset ? button.dataset.action : "";
    if (!action) {
      return false;
    }
    var item = itemByKey(row.dataset.key);
    if (!item) {
      return false;
    }
    var now = Date.now();
    if (row._actionAt && now - row._actionAt < ROW_ACTION_DEDUPE_MS) {
      return true;
    }
    row._actionAt = now;
    if (action === "edit") {
      if (item.type === "folder") {
        window.Modals.openFolder(item);
      } else {
        window.Modals.openSource(item);
      }
    } else if (action === "run") {
      window.API.downloadSource({ source_id: item.id }).then(function (result) {
        showToast("[" + item.name + "] 수집 시작", "info");
        watchSources((result && result.started) || [{ id: item.id, name: item.name }]);
        refresh();
      }).catch(function (error) {
        showToast(error.message || "수집 요청 실패", "error");
      });
    } else if (action === "stop") {
      window.API.stopSource(item.id).then(function (result) {
        if (result && result.ok) {
          showToast("[" + item.name + "] 정지를 요청했습니다.", "info");
        } else {
          showToast("실행 중인 수집이 아닙니다.", "info");
        }
        refresh();
      }).catch(function (error) {
        showToast(error.message || "정지 요청 실패", "error");
      });
    } else if (action === "reveal") {
      revealItemLocation(item, button);
    }
    return true;
  }

  // 저장 위치를 탐색기로 연다(로컬 접속 전용 엔드포인트). 응답 전 재클릭을 막고,
  // 실패는 토스트로 알린 뒤 버튼을 되돌린다(행은 다시 그리지 않는다).
  function revealItemLocation(item, button) {
    var kind = item.type === "folder" ? "folder" : "source";
    if (window.RemoteMode && (window.RemoteMode.handleReveal
      ? window.RemoteMode.handleReveal(kind, item.id)
      : window.RemoteMode.blockLocalOnly())) {
      return;
    }
    var call = item.type === "folder" ? window.API.revealFolder : window.API.revealSource;
    if (!call) {
      return;
    }
    button.disabled = true;
    call(item.id).then(function () {
      button.disabled = false;
      showToast("탐색기를 열었습니다.", "success");
    }).catch(function (error) {
      button.disabled = false;
      showToast(error.message || "탐색기를 열 수 없습니다.", "error");
    });
  }

  // 행·버튼·태그칩마다 리스너를 붙이면 render() 한 번에 (행 수 × 버튼/태그 수) 만큼
  // 새로 만들어졌다가 innerHTML 교체와 함께 버려진다. 목록 컨테이너(#itemTable tbody /
  // #dbAltView)에 한 번만 붙이고, 이벤트 대상에서 행을 찾아 처리한다(이벤트 위임).
  var itemDelegationBound = false;

  function itemRowAt(event) {
    var target = event.target;
    if (!target || !target.closest) {
      return null;
    }
    return target.closest(".db-item");
  }

  function onItemDblClick(event) {
    var row = itemRowAt(event);
    if (!row) {
      return;
    }
    // 터치에서는 더블탭이 dblclick 을 합성하므로 무시 (탭 진입·행 메뉴로 처리)
    // 판정은 능력(touchMode)이 아니라 "마지막으로 쓴 입력기" 기준이다
    if (lastPointerType !== "mouse") {
      return;
    }
    if (event.target.closest("a, button")) {
      return;
    }
    if (state.selectionMode) {
      return;
    }
    // 이름 한 번 누르기로 이미 진입했다면(같은 더블클릭의 두 번째 클릭) 다시 열지 않는다
    if (Date.now() < folderTapGuardUntil) {
      return;
    }
    openRow(row);
  }

  function onItemClick(event) {
    var row = itemRowAt(event);
    if (!row) {
      return;
    }
    var target = event.target;
    var quickConfirm = target.closest("button[data-quick-confirm]");
    if (quickConfirm) {
      event.stopPropagation();
      var confirmId = quickConfirm.getAttribute("data-quick-confirm");
      quickConfirm.disabled = true;
      window.API.updateSource(confirmId, { confirmed: true }).then(function () {
        showToast("확인완료로 옮겼습니다.", "success");
        loadStoppedCount(true);
        if (window.SettingsTools && window.SettingsTools.refreshSourceStatuses) {
          window.SettingsTools.refreshSourceStatuses();
        }
        if (window.Home && window.Home.refreshLive) {
          window.Home.refreshLive();
        } else if (window.Home && window.Home.refresh) {
          window.Home.refresh();
        }
      }).catch(function (error) {
        quickConfirm.disabled = false;
        showToast((error && error.message) || "확인완료로 옮기지 못했습니다.", "error");
      });
      return;
    }
    var quickRestore = target.closest("button[data-quick-restore]");
    if (quickRestore) {
      event.stopPropagation();
      var restoreId = quickRestore.getAttribute("data-quick-restore");
      quickRestore.disabled = true;
      window.API.updateSource(restoreId, { status: "ACTIVE" }).then(function () {
        showToast("정상(ACTIVE)으로 복구했습니다.", "success");
        loadStoppedCount(true);
        if (window.SettingsTools && window.SettingsTools.refreshSourceStatuses) {
          window.SettingsTools.refreshSourceStatuses();
        }
        if (window.Home && window.Home.refreshLive) {
          window.Home.refreshLive();
        } else if (window.Home && window.Home.refresh) {
          window.Home.refresh();
        }
      }).catch(function (error) {
        quickRestore.disabled = false;
        showToast((error && error.message) || "복구하지 못했습니다.", "error");
      });
      return;
    }
    // 행 안의 버튼·태그칩은 행 클릭으로 번지지 않는다(예전에는 각 요소의 stopPropagation 이 막았다).
    var button = target.closest("button[data-action]");
    if (button) {
      event.stopPropagation();
      // 버튼을 띄운 탭의 호환 click 이면 실행하지 않는다(새 제스처가 시작되면 pointerdown 이 지운다).
      if (row._revealAt && Date.now() - row._revealAt < REVEAL_GHOST_GUARD_MS) {
        row._revealAt = 0;
        return;
      }
      activateRowAction(row, button);
      return;
    }
    var chip = target.closest(".tag-chip");
    if (chip) {
      event.stopPropagation();
      // 예전에는 검색창에 태그 이름을 넣었다. 그 방식은 부분 일치라 "kr" 이 이름·메모
      // 까지 걸리고 두 태그를 함께 좁힐 수 없다 — 태그 facet 으로 바꾼다.
      toggleTagFilter(chip.dataset.tag, event.altKey || event.shiftKey);
      return;
    }
    if (target.closest("a, button, input, select, textarea, .tag-chip")) {
      return;
    }
    if (row.dataset.longPressed === "1") {
      row.dataset.longPressed = "";
      return;
    }
    if (!state.selectionMode) {
      // 폴더 이름은 터치에서 한 번 탭하면 바로 진입한다(더블탭 → 컨텍스트 메뉴 → '폴더 열기' 2단계 제거).
      // 마우스는 기존 그대로: 한 번 클릭은 무시하고 더블클릭으로 진입한다.
      // 터치는 pointerup 에서 먼저 처리하므로 여기서는 중복 진입만 막는다.
      if (row.dataset.type === "folder" && lastPointerType !== "mouse" && !dragActive &&
          Date.now() >= folderTapGuardUntil && target.closest(ROW_TAP_OPEN_TARGETS)) {
        event.preventDefault();
        folderTapGuardUntil = Date.now() + 350;
        openRow(row);
      }
      return;
    }
    var item = itemByKey(row.dataset.key);
    if (item) {
      selectItem(item, !state.selection[itemKey(item)]);
    }
  }

  // init() 에서 1회만 붙인다. 컨테이너는 render() 가 innerHTML 만 갈아 끼우므로 살아남는다.
  function bindItemDelegation() {
    if (itemDelegationBound) {
      return;
    }
    var boxes = [document.querySelector("#itemTable tbody"), byId("dbAltView")];
    var bound = 0;
    boxes.forEach(function (box) {
      if (!box) {
        return;
      }
      box.addEventListener("click", onItemClick);
      box.addEventListener("dblclick", onItemDblClick);
      bound += 1;
    });
    itemDelegationBound = bound > 0;
  }

  // click/dblclick/contextmenu 는 bindItemDelegation() 이 컨테이너에서 받는다. 여기서는
  // 행마다 상태(눌린 좌표·탭 시각)를 들고 있는 포인터만 행 단위로 붙인다.
  function bindRowEvents() {
    Array.prototype.forEach.call(document.querySelectorAll(".db-item"), function (row) {
      bindRowPointer(row);
    });
  }
  var rowPress = null;
  var rowPressGuardsBound = false;
  var ROW_LONG_PRESS_MS = 450;
  var ROW_PRESS_TOLERANCE_PX = 10;
  var ROW_PRESS_TOLERANCE_TOUCH_PX = 16;
  // 행 버튼을 띄운 탭의 호환 click 이 그 버튼을 누르는 것을 막는 시간 상한(새 탭이 오면 즉시 해제).
  var REVEAL_GHOST_GUARD_MS = 400;
  // 터치 보정(아이패드 사파리)이 탭을 행으로 되돌리면 버튼의 click 이 오지 않는다.
  // pointerup 좌표로 같은 동작을 실행할 때의 여유 폭과, 한 제스처의 중복 실행을 막는 창.
  var ROW_ACTION_TAP_SLOP_PX = 4;
  var ROW_ACTION_DEDUPE_MS = 700;
  // 터치에서 이름 칸 한 번 탭 = 폴더 진입 (더블탭 → 컨텍스트 메뉴 → '폴더 열기' 2단계를 없앤다)
  var folderTapGuardUntil = 0;
  var ROW_TAP_OPEN_TARGETS = ".folder-name, .db-card-title, .compact-title";
  var sortableMain = null;
  var dragActive = false;
  var crumbHover = null;
  // onUnchoose 가 onEnd 보다 먼저 와서 state.dragGroup 을 비운다. 드롭 시점에 함께 끌린
  // 항목 목록이 필요하므로, onStart 에서 잡아 둔 그룹을 onEnd 에서만 소비한다.
  var pendingGroup = null;
  var pendingRender = false;
  var pendingRefresh = false;

  function flushPending() {
    if (dragActive) {
      return;
    }
    if (pendingRefresh) {
      pendingRefresh = false;
      pendingRender = false;
      refresh();
      return;
    }
    if (pendingRender) {
      pendingRender = false;
      render();
    }
  }

  function cancelRowPress() {
    if (rowPress && rowPress.timer) {
      window.clearTimeout(rowPress.timer);
    }
    rowPress = null;
  }

  function rowStillUnderPointer(press) {
    if (!press || !press.row || !press.row.isConnected) {
      return false;
    }
    var element = document.elementFromPoint(press.x, press.y);
    if (!element) {
      // 렌더링되지 않는 상태(백그라운드 탭 등)에서는 판단 불가 → 스크롤/이동 가드에 맡긴다
      return true;
    }
    return element === press.row || press.row.contains(element);
  }

  // 롱프레스 취소 가드(문서 전역 1회 바인딩).
  //  - 손가락이 움직였거나(스크롤 포함) 스크롤 이벤트가 나면 취소
  //  - pointermove 는 행이 아니라 document(capture)에서 받는다: 스크롤로 행이
  //    손가락 밑에서 벗어나도 이벤트를 놓치지 않기 위함
  function bindRowPressGuards() {
    if (rowPressGuardsBound) {
      return;
    }
    rowPressGuardsBound = true;
    document.addEventListener("pointermove", function (event) {
      if (!rowPress || event.pointerId !== rowPress.pointerId) {
        return;
      }
      var limit = rowPress.touch ? ROW_PRESS_TOLERANCE_TOUCH_PX : ROW_PRESS_TOLERANCE_PX;
      if (Math.abs(event.clientX - rowPress.x) > limit ||
          Math.abs(event.clientY - rowPress.y) > limit) {
        cancelRowPress();
      }
    }, { passive: true, capture: true });
    document.addEventListener("pointerup", function (event) {
      if (rowPress && event.pointerId === rowPress.pointerId) {
        cancelRowPress();
      }
    }, { passive: true, capture: true });
    document.addEventListener("pointercancel", cancelRowPress, { passive: true, capture: true });
    // 행 바깥(툴바·여백)을 탭하면 마지막 행의 버튼도 내린다
    document.addEventListener("pointerdown", function (event) {
      if (event.pointerType === "mouse") {
        return;
      }
      var target = event.target;
      if (target && target.closest && target.closest(".db-item")) {
        return;
      }
      setTouchActiveRow(null);
    }, { passive: true, capture: true });
    document.addEventListener("scroll", cancelRowPress, { passive: true, capture: true });
    window.addEventListener("blur", cancelRowPress);
    window.addEventListener("resize", cancelRowPress);
  }

  // 손가락이 눌린 지점에서 임계값 안으로 떼졌는지(=스크롤·드래그가 아닌 탭인지) 판정한다.
  // rowPress 는 문서 전역 pointerup 가드가 먼저 비우므로, 행에 따로 남긴 눌림 좌표로 판정한다.
  function isTap(origin, event) {
    if (!origin || origin.pointerId !== event.pointerId) {
      return false;
    }
    var limit = origin.touch ? ROW_PRESS_TOLERANCE_TOUCH_PX : ROW_PRESS_TOLERANCE_PX;
    return Math.abs(event.clientX - origin.x) <= limit &&
      Math.abs(event.clientY - origin.y) <= limit;
  }

  // 터치에는 호버가 없으므로 "마지막으로 탭한 행" 하나를 기억해 그 행에만 버튼을 띄운다.
  // 선택 모드(selected-row)는 다중 선택용 상태라 버튼 노출 근거로 쓰지 않는다.
  function setTouchActiveRow(row) {
    Array.prototype.forEach.call(document.querySelectorAll(".db-item.touch-active"), function (el) {
      if (el !== row) {
        el.classList.remove("touch-active");
      }
    });
    if (row) {
      row.classList.add("touch-active");
      // 버튼이 손가락 밑에서 새로 나타나면 같은 탭의 호환 mouse 이벤트(pointerup 1~5ms 뒤)가
      // 그 버튼을 눌러버린다. 그 click 만 걸러내려고 노출 시각을 남긴다(다음 pointerdown 이 지운다).
      row._revealAt = Date.now();
    }
  }

  // 터치 보정이 탭을 행으로 되돌리면 event.target 이 버튼이 아니게 된다.
  // 눌린 좌표가 실제로 보이는 버튼 위인지 확인해 그 버튼을 알려준다.
  function rowActionButtonAt(row, x, y) {
    var buttons = row.querySelectorAll("button[data-action]");
    for (var i = 0; i < buttons.length; i++) {
      var rect = buttons[i].getBoundingClientRect();
      if (!rect.width || !rect.height) {
        continue;
      }
      if (x < rect.left - ROW_ACTION_TAP_SLOP_PX || x > rect.right + ROW_ACTION_TAP_SLOP_PX) {
        continue;
      }
      if (y < rect.top - ROW_ACTION_TAP_SLOP_PX || y > rect.bottom + ROW_ACTION_TAP_SLOP_PX) {
        continue;
      }
      // 아직 띄우지 않은 행의 버튼은 좌표가 겹쳐도 눌린 것이 아니다
      if (window.getComputedStyle(buttons[i]).pointerEvents === "none") {
        continue;
      }
      return buttons[i];
    }
    return null;
  }

  function bindRowPointer(row) {
    row.addEventListener("pointerdown", function (event) {
      row._tapOrigin = null;
      // 새 제스처가 시작됐으므로 직전 탭이 띄운 버튼에 대한 ghost click 차단은 해제한다.
      row._revealAt = 0;
      // 같은 제스처 안에서 버튼 동작이 두 번 실행되지 않게 하는 창도 함께 연다.
      row._actionAt = 0;
      if (event.button !== undefined && event.button !== 0) {
        return;
      }
      var item = itemByKey(row.dataset.key);
      if (!item) {
        return;
      }
      // 좌표는 행 안의 버튼·링크에서 시작한 탭도 기록한다(pointerup 에서 버튼 실행에 쓴다).
      row._tapOrigin = {
        pointerId: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        touch: event.pointerType === "touch",
        // 이름 칸만 즉시 진입 대상이다. 행의 나머지 영역은 더블탭 메뉴를 그대로 쓴다.
        inName: !!event.target.closest(ROW_TAP_OPEN_TARGETS)
      };
      // 행 안의 버튼·링크를 누른 제스처는 롱프레스 선택 대상이 아니다.
      if (event.target.closest("a, button, input, select, textarea, .tag-chip")) {
        return;
      }
      cancelRowPress();
      // 롱프레스 = 즉시 선택 모드 (움직이지 않아도 진입)
      var press = {
        item: item,
        row: row,
        pointerId: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        touch: event.pointerType === "touch",
        timer: null
      };
      press.timer = window.setTimeout(function () {
        var active = rowPress;
        rowPress = null;
        if (!active || active !== press) {
          return;
        }
        // 스크롤로 아이템이 손가락 밑에서 벗어났으면 선택하지 않는다
        if (!rowStillUnderPointer(press)) {
          return;
        }
        press.row.dataset.longPressed = "1";
        selectItem(press.item, true);
      }, ROW_LONG_PRESS_MS);
      rowPress = press;
    });
    row.addEventListener("pointerup", function (event) {
      var origin = row._tapOrigin;
      row._tapOrigin = null;
      cancelRowPress();
      if (event.pointerType === "mouse") {
        return;
      }
      if (dragActive) {
        return;
      }
      // 아이패드 사파리는 터치 보정으로 탭을 행으로 되돌려 버튼의 click 을 만들지 않는다.
      // 눌린 좌표가 보이는 버튼 위면 여기서 직접 실행한다(뒤따르는 click 은 activateRowAction 이 걸러낸다).
      if (isTap(origin, event)) {
        var pressedButton = rowActionButtonAt(row, event.clientX, event.clientY);
        if (pressedButton) {
          row._lastTap = 0;
          activateRowAction(row, pressedButton);
          return;
        }
      }
      if (row.dataset.longPressed === "1") {
        row.dataset.longPressed = "";
        return;
      }
      // 행 안의 버튼·링크를 누른 탭은 더블탭 판정에서 뺀다. 여기서 메뉴를 열며
      // preventDefault 를 부르면 WebKit 이 그 pointerup 의 기본 동작(호환 mouse 이벤트)을
      // 취소해 버튼의 click 이 아예 발생하지 않는다(아이패드 사파리에서 행 버튼이 안 눌리던 원인).
      if (event.target.closest("a, button, input, select, textarea, .tag-chip")) {
        row._lastTap = 0;
        return;
      }
      // 탭이 끝난 뒤에 버튼을 띄운다. 누르는 도중에 띄우면 손가락 밑에 버튼이 생겨 잘못 눌린다.
      // 롱프레스(선택 모드 진입)와 선택 모드 중의 탭은 위·아래 조건에서 걸러지므로 그때는 뜨지 않는다.
      if (!state.selectionMode && isTap(origin, event)) {
        setTouchActiveRow(row);
      }
      if (!state.selectionMode && Date.now() >= folderTapGuardUntil && isTap(origin, event) &&
          origin.inName) {
        var tapped = itemByKey(row.dataset.key);
        if (tapped && tapped.type === "folder") {
          // 더블탭이 두 단계를 연달아 파고들지 않도록 잠깐 잠근다
          folderTapGuardUntil = Date.now() + 350;
          openRow(row);
          return;
        }
      }
      var now = Date.now();
      if (row._lastTap && now - row._lastTap < 350) {
        // 터치 더블탭 → 모달 대신 컨텍스트 메뉴
        row._lastTap = 0;
        event.preventDefault();
        event.stopPropagation();
        var item = itemByKey(row.dataset.key);
        if (item) {
          openContextMenu({ clientX: event.clientX, clientY: event.clientY }, item);
        }
      } else {
        row._lastTap = now;
      }
    });
  }

  function clearRowHighlight() {
    Array.prototype.forEach.call(document.querySelectorAll(".drag-hover-row"), function (row) {
      row.classList.remove("drag-hover-row");
    });
  }

  function clearHighlight() {
    clearRowHighlight();
    crumbHover = null;
    Array.prototype.forEach.call(
      document.querySelectorAll(".breadcrumb-item.drag-hover-crumb"),
      function (crumb) {
        crumb.classList.remove("drag-hover-crumb");
      }
    );
  }

  function folderRowAt(x, y) {
    var element = document.elementFromPoint(x, y);
    if (!element || !element.closest) {
      return null;
    }
    return element.closest(".db-item[data-key][data-type='folder']") || null;
  }

  function crumbAt(x, y) {
    var element = document.elementFromPoint(x, y);
    if (!element || !element.closest) {
      return null;
    }
    var crumb = element.closest(".breadcrumb-item");
    if (crumb) {
      // 지금 보고 있는 폴더 자신에게는 놓을 수 없다(옮길 곳이 없다).
      return crumb.classList.contains("current") ? null : crumb;
    }
    var bar = element.closest(".breadcrumb-bar");
    if (!bar) {
      return null;
    }
    // 조각 사이 여백·구분선 위에 놓아도 가장 가까운 상위 폴더로 보낸다.
    // 조각 글자 폭이 24~80px 뿐이라 글자를 정확히 맞혀야만 이동하던 문제를 없앤다.
    var candidates = Array.prototype.filter.call(
      bar.querySelectorAll(".breadcrumb-item"),
      function (item) {
        return !item.classList.contains("current");
      }
    );
    if (!candidates.length) {
      return null;
    }
    var nearest = candidates[0];
    candidates.forEach(function (item) {
      if (x >= item.getBoundingClientRect().left) {
        nearest = item;
      }
    });
    return nearest;
  }

  // Sortable 은 삽입 위치가 바뀔 때만 onMove 를 부르고, 컨테이너 밖(브레드크럼·빈 영역)에서는
  // 아예 부르지 않는다. 그래서 브레드크럼 피드백과 '목록 밖으로 나감'은 여기서 판단한다.
  // 강조된 행이 곧 드롭 대상이므로(아래 resolveDropTarget), 목록을 벗어나면 강조를 끈다.
  function trackDropPointer(coords) {
    if (!coords) {
      return;
    }
    var crumb = crumbAt(coords.x, coords.y);
    if (crumb) {
      // 브레드크럼 위에서는 행 강조를 끈다 — 대상이 둘로 보이지 않게.
      clearRowHighlight();
      setCrumbHover(crumb);
      return;
    }
    setCrumbHover(null);
    var element = document.elementFromPoint(coords.x, coords.y);
    if (!element) {
      return;
    }
    // 목록 영역을 벗어났을 때만 강조를 끈다. 행 사이 여백까지 지우면, 고스트가 자리를
    // 옮기는 동안 포인터가 잠깐 빈 틈에 걸릴 때마다 대상이 사라져 드롭이 무동작이 된다.
    var list = state.view === "table" ? byId("itemTable") : byId("dbAltView");
    if (list && !list.contains(element)) {
      clearRowHighlight();
    }
  }

  function setCrumbHover(crumb) {
    if (crumb === crumbHover) {
      return;
    }
    if (crumbHover) {
      crumbHover.classList.remove("drag-hover-crumb");
    }
    crumbHover = crumb;
    if (crumbHover) {
      crumbHover.classList.add("drag-hover-crumb");
    }
  }

  function bindDropTracking() {
    function track(event) {
      if (!dragActive) {
        return;
      }
      trackDropPointer(pointerCoords(event));
    }
    document.addEventListener("mousemove", track, { passive: true, capture: true });
    document.addEventListener("touchmove", track, { passive: true, capture: true });
  }

  function applyDragSources(group) {
    Array.prototype.forEach.call(document.querySelectorAll(".db-item.drag-source"), function (el) {
      el.classList.remove("drag-source");
    });
    if (!group || !group.length) {
      return;
    }
    var keys = {};
    group.forEach(function (entry) {
      keys[entry.type + ":" + entry.id] = true;
    });
    Array.prototype.forEach.call(document.querySelectorAll(".db-item"), function (el) {
      if (keys[el.dataset.key]) {
        el.classList.add("drag-source");
      }
    });
  }

  function buildDragGroup(item) {
    if (!item) {
      return null;
    }
    var selected = state.selection[itemKey(item)] ? selectionList() : [];
    if (selected.length > 1) {
      var group = selected;
      if (state.manualOrder) {
        group = group.filter(function (entry) {
          return entry.type === item.type;
        });
      }
      if (group.length) {
        return group;
      }
    }
    return [{ type: item.type, id: item.id }];
  }

  var sortableContainer = null;

  function activeContainer() {
    if (state.view === "table") {
      return document.querySelector("#itemTable tbody");
    }
    var alt = byId("dbAltView");
    if (!alt) {
      return null;
    }
    return alt.querySelector(state.view === "grid" ? ".db-grid" : ".db-compact");
  }

  function ensureSortable() {
    if (!window.Sortable) {
      return;
    }
    var container = activeContainer();
    if (!container) {
      return;
    }
    if (sortableMain && sortableContainer === container) {
      return;
    }
    if (sortableMain) {
      try {
        sortableMain.destroy();
      } catch (error) {
        /* noop */
      }
      sortableMain = null;
    }
    sortableContainer = container;
    sortableMain = window.Sortable.create(container, {
      animation: 150,
      delay: touchMode ? 400 : 0,
      delayOnTouchOnly: true,
      touchStartThreshold: 10,
      forceFallback: true,
      fallbackClass: "sortable-fallback",
      ghostClass: "sortable-ghost",
      fallbackTolerance: 5,
      filter: "button, a, input, select, textarea, .tag-chip, img, .db-thumb-placeholder",
      preventOnFilter: true,
      scroll: true,
      scrollSensitivity: 55,
      scrollSpeed: 14,
      onStart: function (evt) {
        dragActive = true;
        crumbHover = null;
        cancelRowPress();
        var item = evt && evt.item ? itemByKey(evt.item.dataset.key) : null;
        if (touchMode && item && !state.selection[itemKey(item)]) {
          selectItem(item, true);
        }
        state.dragItem = item;
        state.dragGroup = buildDragGroup(item);
        pendingGroup = state.dragGroup;
        applyDragSources(state.dragGroup);
        if (state.dragGroup && state.dragGroup.length > 1) {
          document.body.classList.add("drag-multiple");
        }
        document.body.classList.add("drag-active");
      },
      onMove: function (evt) {
        clearRowHighlight();
        trackDropPointer(pointerCoords(evt.originalEvent));
        var related = evt.related;
        // related 는 리플로우 전에 계산된 '포인터 아래 행'이다. 폴더 행일 때만 강조하고,
        // 그 강조가 곧 드롭 대상이 된다(소스 위·빈 영역에서는 강조가 없다).
        if (!crumbHover && related && related.dataset && related !== evt.dragged &&
            related.dataset.type === "folder") {
          related.classList.add("drag-hover-row");
        }
        if (state.manualOrder && evt.dragged && evt.related &&
            evt.dragged.dataset.type !== evt.related.dataset.type) {
          // 수동 순서 모드에서도 폴더 위 드롭은 이동이다. 다만 종류가 다른 항목끼리는
          // 순서를 맞출 기준이 없으므로 고스트를 밀지 않는다.
          return false;
        }
        return true;
      },
      onEnd: function (evt) {
        dragActive = false;
        // 드롭 직후 따라오는 click 이 폴더 진입으로 이어지지 않게 잠깐 잠근다
        folderTapGuardUntil = Date.now() + 350;
        document.body.classList.remove("drag-active", "drag-multiple");
        applyDragSources(null);
        var group = pendingGroup || state.dragGroup;
        pendingGroup = null;
        state.dragGroup = null;
        state.dragItem = null;
        flushPending();
        handleSortEnd(evt, group);
        // 판정은 handleSortEnd 안에서 동기로 끝난다. 그 뒤에 강조를 지운다.
        clearHighlight();
      },
      onUnchoose: function () {
        dragActive = false;
        // onUnchoose 는 onEnd 보다 먼저 온다. 여기서 강조를 바로 지우면 onEnd 의 판정이
        // 대상을 잃으므로, 판정이 끝난 다음 틱에 지운다(취소 드래그도 함께 정리된다).
        window.setTimeout(clearHighlight, 0);
        document.body.classList.remove("drag-active", "drag-multiple");
        applyDragSources(null);
        state.dragGroup = null;
        state.dragItem = null;
        flushPending();
      }
    });
  }

  function pointerCoords(event) {
    if (!event) {
      return null;
    }
    if (event.changedTouches && event.changedTouches.length) {
      return { x: event.changedTouches[0].clientX, y: event.changedTouches[0].clientY };
    }
    if (event.touches && event.touches.length) {
      return { x: event.touches[0].clientX, y: event.touches[0].clientY };
    }
    if (typeof event.clientX === "number") {
      return { x: event.clientX, y: event.clientY };
    }
    return null;
  }

  function resolveCrumbTarget(evt) {
    var coords = pointerCoords(evt.originalEvent);
    if (!coords) {
      return null;
    }
    var crumb = crumbAt(coords.x, coords.y);
    if (!crumb) {
      return null;
    }
    var rawId = crumb.dataset.crumbId;
    return {
      kind: "crumb",
      id: rawId === "" ? null : parseInt(rawId, 10),
      name: crumb.dataset.crumbName || "루트"
    };
  }

  function folderTargetFromElement(element) {
    if (!element) {
      return null;
    }
    var folder = itemByKey(element.dataset.key);
    if (!folder) {
      return null;
    }
    return { kind: "folder", id: folder.id, name: folder.name || "폴더" };
  }

  function blockedDropFolders(evt, group) {
    var blocked = {};
    (group || []).forEach(function (entry) {
      if (entry && entry.type === "folder") {
        blocked[entry.id] = true;
      }
    });
    // 함께 끌린 그룹이 없어도, 끌고 있는 폴더 자신은 대상에서 제외한다.
    if (evt && evt.item && evt.item.dataset && evt.item.dataset.type === "folder") {
      var dragged = itemByKey(evt.item.dataset.key);
      if (dragged) {
        blocked[dragged.id] = true;
      }
    }
    return blocked;
  }

  function resolveDropTarget(evt, group) {
    var blocked = blockedDropFolders(evt, group);
    var crumb = resolveCrumbTarget(evt);
    if (crumb) {
      return crumb;
    }
    var coords = pointerCoords(evt.originalEvent);
    if (coords) {
      var row = folderRowAt(coords.x, coords.y);
      var target = folderTargetFromElement(row);
      if (target && !blocked[target.id]) {
        return target;
      }
    }
    // 리플로우 뒤에는 포인터 아래에 끌고 있던 행이 오므로, 드래그 중 강조된 행
    // (= 리플로우 전에 포인터가 가리키던 폴더)으로 판정한다. 강조가 없으면 이동 없음.
    var highlighted = document.querySelector(".drag-hover-row");
    var fromHighlight = folderTargetFromElement(highlighted);
    if (fromHighlight && !blocked[fromHighlight.id]) {
      return fromHighlight;
    }
    return null;
  }

  function dragGroupLabel(group) {
    if (!group || !group.length) {
      return "선택한 항목";
    }
    if (group.length > 1) {
      return "선택한 " + group.length + "개 항목";
    }
    var entry = group[0];
    var pool = entry.type === "folder" ? state.folders : state.sources;
    var item = pool.filter(function (candidate) {
      return candidate.id === entry.id;
    })[0];
    return "'" + ((item && (item.name || item.url)) || "항목") + "'";
  }

  function performMove(target, group) {
    if (!target || !group || !group.length) {
      render();
      return;
    }
    if (target.id === state.folderId) {
      render();
      return;
    }
    var selfDrop = group.some(function (entry) {
      return entry && entry.type === "folder" && entry.id === target.id;
    });
    if (selfDrop) {
      // 폴더를 자기 자신(또는 함께 끌린 폴더) 위로 놓은 경우 → 무시
      render();
      return;
    }
    var message = dragGroupLabel(group) + "을(를) '" + target.name + "'(으)로 이동할까요?";
    if (!window.confirm(message)) {
      render();
      return;
    }
    window.API.batchMove(group, target.id).then(function (result) {
      if (result && result.errors && result.errors.length) {
        window.alert(result.errors.join("\n"));
      }
      clearSelection();
      refresh();
    }).catch(function (error) {
      window.alert(error.message || "이동 실패");
      refresh();
    });
  }

  function performReorder(evt, item, group) {
    var container = evt.from || activeContainer();
    if (!container || !group || !group.length) {
      render();
      return;
    }
    if (evt.oldIndex === evt.newIndex) {
      render();
      return;
    }
    var type = item.type;
    var blockIds = [];
    group.forEach(function (entry) {
      if (entry.type === type && blockIds.indexOf(entry.id) < 0) {
        blockIds.push(entry.id);
      }
    });
    if (!blockIds.length) {
      render();
      return;
    }
    var blockSet = {};
    blockIds.forEach(function (id) {
      blockSet[id] = true;
    });
    var domIds = [];
    Array.prototype.forEach.call(container.querySelectorAll("[data-key]"), function (element) {
      var candidate = itemByKey(element.dataset.key);
      if (candidate && candidate.type === type && domIds.indexOf(candidate.id) < 0) {
        domIds.push(candidate.id);
      }
    });
    var orderedBlock = domIds.filter(function (id) {
      return blockSet[id];
    });
    var remaining = domIds.filter(function (id) {
      return !blockSet[id];
    });
    var anchorId = null;
    var seenDragged = false;
    var children = container.querySelectorAll("[data-key]");
    for (var i = 0; i < children.length; i += 1) {
      var candidate = itemByKey(children[i].dataset.key);
      if (!candidate || candidate.type !== type) {
        continue;
      }
      if (blockSet[candidate.id]) {
        if (candidate.id === item.id) {
          seenDragged = true;
        }
        continue;
      }
      if (seenDragged) {
        anchorId = candidate.id;
        break;
      }
    }
    var insertAt = remaining.length;
    if (anchorId !== null) {
      var pos = remaining.indexOf(anchorId);
      if (pos >= 0) {
        insertAt = pos;
      }
    }
    var finalIds = remaining.slice(0, insertAt).concat(orderedBlock, remaining.slice(insertAt));
    if (!finalIds.length) {
      render();
      return;
    }
    window.API.reorderExplorer(type, state.folderId, finalIds).then(function () {
      refresh();
    }).catch(function (error) {
      showToast(error.message || "순서 저장 실패", "error");
      refresh();
    });
  }

  function handleSortEnd(evt, group) {
    var item = itemByKey(evt.item.dataset.key);
    var groupItems = group && group.length
      ? group
      : (item ? [{ type: item.type, id: item.id }] : []);
    var target = resolveDropTarget(evt, groupItems);
    var moved = evt.oldIndex !== evt.newIndex;
    window.setTimeout(function () {
      if (!item || !groupItems.length) {
        render();
        return;
      }
      if (target) {
        performMove(target, groupItems);
        return;
      }
      if (state.manualOrder) {
        // 폴더·브레드크럼이 아닌 곳에 놓았을 때만 같은 종류끼리 순서를 바꾼다.
        performReorder(evt, item, groupItems);
        return;
      }
      // 폴더가 아닌 항목(소스) 위에 놓았거나 빈 영역이면 아무 것도 하지 않는다.
      if (moved) {
        refresh();
      } else {
        render();
      }
    }, 0);
  }

  var navHistory = [];
  var navIndex = -1;

  function navigateTo(folderId) {
    if (window.Router && window.Router.dbGo) {
      // 해시 라우팅: 주소 갱신 + 브라우저 뒤로/앞으로 히스토리에 기록
      return window.Router.dbGo(folderId);
    }
    navHistory = navHistory.slice(0, navIndex + 1);
    if (navIndex < 0 || navHistory[navIndex] !== folderId) {
      navHistory.push(folderId);
      navIndex = navHistory.length - 1;
    }
    return loadFolder(folderId);
  }

  function goHistory(step) {
    if (window.Router) {
      // 라우터 사용 중에는 브라우저 히스토리(탭 전환 포함)를 그대로 따라간다.
      if (step < 0) {
        window.history.back();
      } else {
        window.history.forward();
      }
      return Promise.resolve();
    }
    var next = navIndex + step;
    if (next < 0 || next >= navHistory.length) {
      return Promise.resolve();
    }
    navIndex = next;
    return loadFolder(navHistory[navIndex]);
  }

  function dbTabActive() {
    var panel = byId("view-db");
    return Boolean(panel && panel.classList.contains("active"));
  }

  function bindMouseNavigation() {
    document.addEventListener("mousedown", function (event) {
      if (event.button === 3 || event.button === 4) {
        event.preventDefault();
      }
    });
    document.addEventListener("mouseup", function (event) {
      if (!dbTabActive()) {
        return;
      }
      if (event.button === 3) {
        event.preventDefault();
        goHistory(-1);
      } else if (event.button === 4) {
        event.preventDefault();
        goHistory(1);
      }
    });
  }

  function readLastFolderId() {
    var raw = read(LS.lastFolder);
    if (!raw) {
      return null;
    }
    var value = parseInt(raw, 10);
    return isNaN(value) ? null : value;
  }

  function saveLastFolder() {
    if (state.folderId === null || state.folderId === undefined) {
      write(LS.lastFolder, "");
    } else {
      write(LS.lastFolder, String(state.folderId));
    }
  }

  function loadFolder(folderId, options) {
    var opts = options || {};
    setLoading();
    return window.API.getItems(folderId).then(function (data) {
      if (data.folder_id !== null && data.folder_id !== undefined && !data.folder) {
        throw new Error("folder not found");
      }
      state.folderId = data.folder_id;
      state.parentId = data.folder ? data.folder.parent_id : null;
      state.breadcrumb = data.breadcrumb || [];
      state.folders = data.folders || [];
      state.sources = data.sources || [];
      clearSelection();
      saveLastFolder();
      render();
      loadAuditCounts();
      loadStoppedCount(state.stoppedOnly || Boolean(state.siteFilter));
    }).catch(function (error) {
      if (opts.silent) {
        throw error;
      }
      window.alert(error.message || "탐색기 로드 실패");
    });
  }

  function restoreSession() {
    if (window.Router) {
      // 라우터가 초기 진입 경로(주소 해시)를 적용한다.
      return;
    }
    var savedId = readLastFolderId();
    if (savedId === null) {
      navigateTo(null);
      return;
    }
    navHistory = [savedId];
    navIndex = 0;
    loadFolder(savedId, { silent: true }).catch(function () {
      navHistory = [];
      navIndex = -1;
      navigateTo(null);
    });
  }

  // 라우터 경로 적용: 폴더 미지정(null)은 루트, 실패 시 루트로 복귀
  function routeLoad(folderId) {
    if (folderId !== null && folderId !== undefined) {
      return loadFolder(folderId, { silent: true }).catch(function () {
        showToast("폴더를 찾을 수 없어 루트로 이동합니다.", "error");
        return loadFolder(null, { silent: true });
      });
    }
    return loadFolder(null, { silent: true });
  }

  function refresh() {
    if (dragActive) {
      pendingRefresh = true;
      return Promise.resolve();
    }
    return loadFolder(state.folderId);
  }

  function handleBatchRun() {
    var items = selectionList();
    if (!items.length) {
      return;
    }
    window.API.batchRun(items).then(function (result) {
      clearSelection();
      refresh();
      var started = (result && result.started) || [];
      showToast(started.length + "개 소스 수집 시작", "info");
      watchSources(started);
    }).catch(function (error) {
      showToast(error.message || "일괄 수집 실패", "error");
    });
  }

  function showToast(message, type) {
    if (window.Toast) {
      window.Toast.show(message, type);
    }
  }

  function watchSources(started) {
    (started || []).forEach(function (entry) {
      if (entry.already_running) {
        return;
      }
      pollSource(entry.id, entry.name, 0);
    });
  }

  function pollSource(sourceId, name, attempt) {
    if (attempt > 150) {
      return;
    }
    window.setTimeout(function () {
      window.API.getSource(sourceId).then(function (source) {
        if (source.run_status === "done") {
          showToast("[" + (name || source.name) + "] 수집 완료", "success");
          refresh();
        } else if (source.run_status === "error") {
          showToast("[" + (name || source.name) + "] 수집 실패", "error");
          refresh();
        } else {
          pollSource(sourceId, name, attempt + 1);
        }
      }).catch(function () {
        pollSource(sourceId, name, attempt + 1);
      });
    }, 2000);
  }

  function handleBatchDelete() {
    var items = selectionList();
    if (!items.length) {
      return;
    }
    if (!window.confirm("선택한 " + items.length + "개 항목을 삭제하시겠습니까?")) {
      return;
    }
    window.API.batchDelete(items).then(function () {
      clearSelection();
      refresh();
    }).catch(function (error) {
      window.alert(error.message || "일괄 삭제 실패");
    });
  }

  function handleBatchMove() {
    var items = selectionList();
    var select = byId("batchMoveSelect");
    var value = select.value;
    var target = value === "" ? null : parseInt(value, 10);
    if (!items.length) {
      return;
    }
    var targetName = "루트";
    if (value !== "" && select.selectedIndex >= 0) {
      targetName = select.options[select.selectedIndex].textContent || "폴더";
    }
    if (!window.confirm("선택한 " + items.length + "개 항목을 '" + targetName + "'(으)로 이동할까요?")) {
      select.value = "";
      return;
    }
    window.API.batchMove(items, target).then(function (result) {
      if (result && result.errors && result.errors.length) {
        window.alert(result.errors.join("\n"));
      }
      clearSelection();
      refresh();
    }).catch(function (error) {
      window.alert(error.message || "일괄 이동 실패");
    });
  }

  function getColumnConfig() {
    return {
      order: state.colOrder.slice(),
      visibility: Object.assign({}, state.colVis)
    };
  }

  function setColumnConfig(config) {
    if (config.order) {
      state.colOrder = config.order.slice();
    }
    if (config.visibility) {
      state.colVis = Object.assign({}, config.visibility);
    }
    write(LS.colOrder, JSON.stringify(state.colOrder));
    write(LS.colVis, JSON.stringify(state.colVis));
    render();
  }

  function updateViewButtons() {
    ["table", "grid", "compact"].forEach(function (mode) {
      var id = "dbView" + mode.charAt(0).toUpperCase() + mode.slice(1);
      var btn = byId(id);
      if (btn) {
        btn.classList.toggle("active", state.view === mode);
      }
    });
  }

  function setView(mode) {
    if (VIEW_MODES.indexOf(mode) < 0 || state.view === mode) {
      return;
    }
    state.view = mode;
    write(LS.view, mode);
    updateViewButtons();
    closeMoreMenu();
    render();
  }

  function toggleManualOrder() {
    state.manualOrder = !state.manualOrder;
    write(LS.manual, state.manualOrder ? "true" : "false");
    var chip = byId("manualOrderBtn");
    if (chip) {
      chip.classList.toggle("active", state.manualOrder);
    }
    showToast(
      state.manualOrder
        ? "수동 순서 모드: 같은 종류끼리 드래그해 순서를 바꾸세요."
        : "수동 순서 모드를 해제했습니다.",
      "info"
    );
    render();
  }

  function closeMoreMenu() {
    var menu = byId("dbMoreMenu");
    var btn = byId("dbMoreBtn");
    if (menu) {
      menu.classList.remove("open");
    }
    if (btn) {
      btn.classList.remove("active");
    }
  }

  function toggleMoreMenu() {
    var menu = byId("dbMoreMenu");
    var btn = byId("dbMoreBtn");
    if (!menu) {
      return;
    }
    var open = !menu.classList.contains("open");
    menu.classList.toggle("open", open);
    if (btn) {
      btn.classList.toggle("active", open);
    }
  }

  // 헤더 우상단 점세개 메뉴. 툴바 더보기와 별개라 상태를 따로 다룬다.
  function closeHeaderMenu() {
    var menu = byId("dbHeaderMoreMenu");
    var btn = byId("dbHeaderMoreBtn");
    if (menu) {
      menu.classList.remove("open");
    }
    if (btn) {
      btn.classList.remove("active");
      btn.setAttribute("aria-expanded", "false");
    }
  }

  function toggleHeaderMenu() {
    var menu = byId("dbHeaderMoreMenu");
    var btn = byId("dbHeaderMoreBtn");
    if (!menu) {
      return;
    }
    var open = !menu.classList.contains("open");
    menu.classList.toggle("open", open);
    if (btn) {
      btn.classList.toggle("active", open);
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    }
  }

  function toggleSearchBar() {
    var toolbar = byId("dbToolbar");
    if (!toolbar) {
      return;
    }
    var open = !toolbar.classList.contains("search-open");
    toolbar.classList.toggle("search-open", open);
    var toggle = byId("dbSearchToggle");
    if (toggle) {
      toggle.classList.toggle("active", open);
    }
    if (open) {
      var input = byId("dbSearchInput");
      if (input) {
        input.focus();
      }
    }
  }

  // `[RESCUED]` 는 저장소 루트의 형제라 DB 폴더 행이 없다. 루트 기준 경로는 서버가 계산한다.
  function revealRescuedStore() {
    if (window.RemoteMode && (window.RemoteMode.handleReveal
      ? window.RemoteMode.handleReveal("rescued", null)
      : window.RemoteMode.blockLocalOnly())) {
      return;
    }
    window.API.revealRescuedStore().then(function (result) {
      if (result && result.exists === false) {
        showToast("아직 구조된 저장소가 없습니다. 상위 폴더를 열었습니다.", "info");
        return;
      }
      showToast("구조된 저장소를 열었습니다.", "success");
    }).catch(function (error) {
      showToast(error.message || "구조된 저장소를 열지 못했습니다.", "error");
    });
  }

  function wireToolbar() {
    var searchToggle = byId("dbSearchToggle");
    if (searchToggle) {
      searchToggle.addEventListener("click", toggleSearchBar);
    }
    // 태그 facet 바 — 칩을 누르면 그 태그만 걷어내고, '해제'는 전부 지운다.
    var tagBar = byId("dbTagFilters");
    if (tagBar) {
      tagBar.addEventListener("click", function (event) {
        if (event.target.closest(".db-tag-filter-clear")) {
          state.tagFilter.include = [];
          state.tagFilter.exclude = [];
          render();
          return;
        }
        var chip = event.target.closest("[data-tag-filter]");
        if (!chip) {
          return;
        }
        var name = chip.getAttribute("data-tag-filter");
        var exclude = chip.getAttribute("data-mode") === "exclude";
        toggleTagFilter(name, exclude);
      });
    }
    var moreBtn = byId("dbMoreBtn");
    if (moreBtn) {
      moreBtn.addEventListener("click", function (event) {
        event.stopPropagation();
        toggleMoreMenu();
      });
    }
    var menu = byId("dbMoreMenu");
    if (menu) {
      menu.addEventListener("click", function (event) {
        if (event.target.closest("button")) {
          closeMoreMenu();
        }
      });
    }
    var headerBtn = byId("dbHeaderMoreBtn");
    if (headerBtn) {
      headerBtn.addEventListener("click", function (event) {
        event.stopPropagation();
        toggleHeaderMenu();
      });
    }
    var headerMenu = byId("dbHeaderMoreMenu");
    if (headerMenu) {
      headerMenu.addEventListener("click", function (event) {
        if (event.target.closest("button")) {
          closeHeaderMenu();
        }
      });
    }
    var rescuedBtn = byId("dbRescuedOpenBtn");
    if (rescuedBtn) {
      rescuedBtn.addEventListener("click", revealRescuedStore);
    }
    document.addEventListener("click", function (event) {
      if (!event.target.closest("#dbMoreMenu") && !event.target.closest("#dbMoreBtn")) {
        closeMoreMenu();
      }
      if (!event.target.closest("#dbHeaderMoreMenu") && !event.target.closest("#dbHeaderMoreBtn")) {
        closeHeaderMenu();
      }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeMoreMenu();
        closeHeaderMenu();
      }
    });
  }

  function bindWheelHorizontalScroll() {
    var selector = ".db-row-actions, .batch-actions-bar, .breadcrumb-bar, .table-wrap";
    document.addEventListener("wheel", function (event) {
      if (!dbTabActive()) {
        return;
      }
      var target = event.target.closest ? event.target.closest(selector) : null;
      if (!target) {
        return;
      }
      if (target.scrollWidth <= target.clientWidth + 1) {
        return;
      }
      if (target.scrollHeight > target.clientHeight + 1) {
        return;
      }
      if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
        return;
      }
      var unit = 1;
      if (event.deltaMode === 1) {
        unit = 16;
      } else if (event.deltaMode === 2) {
        unit = target.clientWidth || 1;
      }
      target.scrollLeft += event.deltaY * unit;
      event.preventDefault();
    }, { passive: false });
  }

  function wireViewControls() {
    var map = { dbViewTable: "table", dbViewGrid: "grid", dbViewCompact: "compact" };
    Object.keys(map).forEach(function (id) {
      var btn = byId(id);
      if (btn) {
        btn.addEventListener("click", function () {
          setView(map[id]);
        });
      }
    });
    var manual = byId("manualOrderBtn");
    if (manual) {
      manual.addEventListener("click", toggleManualOrder);
      manual.classList.toggle("active", state.manualOrder);
    }
    updateViewButtons();
  }

  function bindTwitterLinkRefresh() {
    document.addEventListener("click", function (event) {
      var link = event.target.closest ? event.target.closest("a.source-link[data-refresh-twitter='1']") : null;
      if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
        return;
      }
      var id = parseInt(link.dataset.sourceId, 10);
      if (!id || !window.API || !window.API.refreshTwitterSource) {
        return;
      }
      event.preventDefault();
      // 응답의 url 도 외부 데이터다 — http(s) 가 아니면 기존 링크로만 연다.
      var current = safeUrl(link.getAttribute("href"));
      var win = current ? window.open("about:blank", "_blank") : null;
      window.API.refreshTwitterSource(id).then(function (result) {
        var url = safeUrl((result && result.url) || current);
        link.href = url;
        if (!url) {
          if (win) win.close();
        } else if (win) {
          win.location.href = url;
        } else {
          window.open(url, "_blank", "noopener");
        }
        if (result && result.key && result.key !== link.dataset.currentKey) {
          link.dataset.currentKey = result.key;
          var row = link.closest("tr");
          var keyCell = row ? row.querySelector(".col-key") : null;
          if (keyCell) keyCell.textContent = result.key;
          showToast("Twitter 핸들을 갱신했습니다.", "success");
        }
      }).catch(function () {
        if (win) win.location.href = current || "about:blank";
        else if (current) window.open(current, "_blank", "noopener");
      });
    });
  }

  function init() {
    var backButton = byId("dbBackBtn");
    if (backButton) {
      backButton.addEventListener("click", function () {
        window.history.back();
      });
    }
    var forwardButton = byId("dbFwdBtn");
    if (forwardButton) {
      forwardButton.addEventListener("click", function () {
        window.history.forward();
      });
    }
    byId("dbUpBtn").addEventListener("click", function () {
      if (state.parentId !== null) {
        navigateTo(state.parentId);
      }
    });
    byId("dbRefreshBtn").addEventListener("click", refresh);
    byId("newFolderBtn").addEventListener("click", function () {
      window.Modals.openFolder(null);
    });
    byId("newSourceBtn").addEventListener("click", function () {
      window.Modals.openSource(null);
    });
    var bulkAddBtn = byId("bulkAddBtn");
    if (bulkAddBtn) {
      bulkAddBtn.addEventListener("click", function () {
        if (window.Modals && window.Modals.openBulkAdd) {
          window.Modals.openBulkAdd(state.folderId);
        }
      });
    }
    var exportListBtn = byId("exportListBtn");
    if (exportListBtn) {
      exportListBtn.addEventListener("click", function () {
        if (!window.API || !window.API.exportListBundle) {
          return;
        }
        window.API.exportListBundle(state.folderId).then(function (bundle) {
          var json = JSON.stringify(bundle || {}, null, 2);
          var blob = new window.Blob([json], { type: "application/json;charset=utf-8" });
          var url = window.URL.createObjectURL(blob);
          var link = document.createElement("a");
          link.href = url;
          link.download = "lafhvst-list-v1.json";
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          window.URL.revokeObjectURL(url);
          var count = bundle && Array.isArray(bundle.sources) ? bundle.sources.length : 0;
          showToast("리스트 번들을 내보냈습니다 (" + count + "건).", "success");
        }).catch(function (error) {
          showToast((error && error.message) || "리스트 내보내기에 실패했습니다.", "error");
        });
      });
    }
    byId("emptyNewFolderBtn").addEventListener("click", function () {
      window.Modals.openFolder(null);
    });
    byId("emptyNewSourceBtn").addEventListener("click", function () {
      window.Modals.openSource(null);
    });
    // 검색은 한 글자마다 전체 목록(innerHTML)과 행당 리스너를 다시 만들었다. 250ms 로 묶어
    // 입력이 멈춘 뒤 한 번만 그린다(타이핑 중 재구성으로 포커스가 튀는 것도 막는다).
    var searchTimer = null;
    byId("dbSearchInput").addEventListener("input", function () {
      if (searchTimer !== null) {
        window.clearTimeout(searchTimer);
      }
      searchTimer = window.setTimeout(function () {
        searchTimer = null;
        render();
      }, 250);
    });
    byId("batchRunBtn").addEventListener("click", handleBatchRun);
    byId("batchDeleteBtn").addEventListener("click", handleBatchDelete);
    byId("batchMoveSelect").addEventListener("change", handleBatchMove);
    byId("batchCancelBtn").addEventListener("click", clearSelection);
    byId("batchEditBtn").addEventListener("click", function () {
      var items = selectionList();
      if (items.length) {
        window.Modals.openBatchEdit(items);
      }
    });
    var keepButton = byId("keepFoldersTopBtn");
    keepButton.classList.toggle("active", state.keepTop);
    keepButton.addEventListener("click", function () {
      state.keepTop = !state.keepTop;
      keepButton.classList.toggle("active", state.keepTop);
      saveSortPrefs();
      render();
    });
    // 터치 UI 는 기기 단위로 한 번만 정한다. 마우스가 주 입력인 PC 는 데스크톱 컨트롤 그대로.
    applyTouchUi(shouldUseTouchUi());
    bindTouchUpgrade();
    bindRowPressGuards();
    bindTwitterLinkRefresh();
    wireToolbar();
    wireViewControls();
    bindWheelHorizontalScroll();
    bindDropTracking();
    bindThumbInteractions();
    ensureSortable();
    bindContextMenu();
    bindItemDelegation();
    bindMouseNavigation();
    var siteFilter = byId("dbSiteFilter");
    if (siteFilter) {
      siteFilter.addEventListener("change", function () {
        state.siteFilter = (siteFilter.value || "").trim().toLowerCase();
        siteFilter.classList.toggle("is-active", Boolean(state.siteFilter));
        clearSelection();
        if (state.siteFilter && !state.allSources.length) {
          loadStoppedCount(true);
        } else {
          render();
        }
      });
    }
    var stoppedFilterBtn = byId("dbStoppedFilterBtn");
    if (stoppedFilterBtn) {
      stoppedFilterBtn.addEventListener("click", function () {
        state.stoppedOnly = !state.stoppedOnly;
        updateStoppedFilterChip();
        if (state.stoppedOnly) {
          loadStoppedCount(true);
        } else {
          render();
        }
      });
    }
    bindAuditUi();
    restoreSession();
  }

  var contextMenuEl = null;
  // 메뉴 아래를 덮는 입력 흡수 레이어. 뒤쪽 행·버튼이 클릭을 받지 않게 바깥 입력을 전부 여기서 받는다.
  var contextMenuBackdrop = null;
  var contextMenuOpenedAt = 0;
  // 메뉴가 열린 뒤 새 포인터다운이 있었는지. 없으면 그 클릭은 메뉴를 띄운 제스처의 잔여분이다.
  var contextMenuPressSeen = false;
  // 메뉴를 띄운 탭의 잔여 입력이 방금 올라온 항목에 닿지 않게 잠깐 입력을 막는다.
  // (터치에서 손가락이 시트 항목 위에 그대로 얹혀 눌린 것처럼 보이거나 실행되는 것을 막는다)
  var CONTEXT_MENU_INPUT_GUARD_MS = 260;

  // 메뉴가 열려 있는 동안의 입력은 창 단계에서 먼저 가로챈다.
  // 실기기에서 메뉴 레이어가 합성돼 탭이 뒤쪽 행·썸네일로 전달되면, 문서 단계에 먼저 등록된
  // 핸들러(썸네일 라이트박스, 행 pointerup 진입)가 그대로 실행되므로 창 단계에서 선점해야 막힌다.
  function attachContextMenuDismiss() {
    window.addEventListener("click", onWindowClickOutside, true);
    window.addEventListener("pointerdown", onWindowPointerOutside, true);
    window.addEventListener("pointerup", onWindowPointerOutside, true);
    document.addEventListener("keydown", onContextEscape, true);
  }

  function createContextMenuBackdrop() {
    var backdrop = document.createElement("div");
    backdrop.className = "context-menu-backdrop";
    // 배경 우클릭은 메뉴만 닫는다 (뒤쪽 행에 컨텍스트 메뉴가 겹쳐 열리지 않게)
    backdrop.addEventListener("contextmenu", function (event) {
      event.preventDefault();
      event.stopPropagation();
      closeContextMenu();
    });
    return backdrop;
  }

  function insideContextMenu(target) {
    return Boolean(contextMenuEl && contextMenuEl.contains(target));
  }

  // 메뉴 노드가 외부에서 사라졌으면 남은 입력 차단을 즉시 푼다. (차단이 남으면 페이지 전체가 죽는다)
  function contextMenuAlive() {
    if (contextMenuEl && !contextMenuEl.isConnected) {
      closeContextMenu();
    }
    return Boolean(contextMenuEl);
  }

  // 메뉴가 열린 뒤 새 입력이 있었는지 기록한다. 기록이 없으면 그 클릭은 메뉴를 띄운 제스처의 잔여분이다.
  function onWindowPointerOutside(event) {
    if (!contextMenuAlive()) {
      return;
    }
    contextMenuPressSeen = true;
    if (insideContextMenu(event.target)) {
      return;
    }
    // 바깥에서 시작한 포인터 입력은 페이지로 보내지 않는다. (뒤쪽 행 진입·롱프레스·버튼 실행 차단)
    event.stopPropagation();
  }

  // 좌표로 메뉴 항목을 찾는다. 플랫폼이 클릭을 뒤쪽 요소로 보낸 경우에도 눌린 항목을 되살린다.
  function contextItemAt(x, y) {
    if (!contextMenuEl) {
      return null;
    }
    var items = contextMenuEl.querySelectorAll(".context-item");
    for (var i = 0; i < items.length; i += 1) {
      var rect = items[i].getBoundingClientRect();
      if (x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom) {
        return items[i];
      }
    }
    return null;
  }

  // 메뉴 바깥 클릭은 메뉴만 닫고, 그 클릭은 아래 페이지로 넘기지 않는다.
  // (시트 뒤에 보이는 행이 함께 눌려 폴더로 진입하거나 행 버튼이 실행되던 문제)
  function onWindowClickOutside(event) {
    if (!contextMenuAlive()) {
      return;
    }
    if (insideContextMenu(event.target)) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (!contextMenuPressSeen) {
      // 메뉴를 띄운 제스처의 잔여 클릭: 포인터다운이 메뉴보다 먼저 지나갔으므로 새 제스처가 아니다.
      // 그대로 흘리면 뒤쪽 행·버튼이 실행되므로 메뉴는 유지한 채 클릭만 삼킨다.
      return;
    }
    if (Date.now() - contextMenuOpenedAt < CONTEXT_MENU_INPUT_GUARD_MS) {
      return;
    }
    // 클릭이 항목 위였는데 뒤쪽 요소로 전달된 경우: 눌린 항목을 대신 실행한다.
    var hit = contextItemAt(event.clientX, event.clientY);
    if (hit) {
      hit.click();
      return;
    }
    closeContextMenu();
  }

  function closeContextMenu() {
    if (contextMenuEl) {
      contextMenuEl.remove();
      contextMenuEl = null;
    }
    if (contextMenuBackdrop) {
      contextMenuBackdrop.remove();
      contextMenuBackdrop = null;
    }
    contextMenuPressSeen = false;
    window.removeEventListener("click", onWindowClickOutside, true);
    window.removeEventListener("pointerdown", onWindowPointerOutside, true);
    window.removeEventListener("pointerup", onWindowPointerOutside, true);
    document.removeEventListener("keydown", onContextEscape, true);
  }

  function onContextEscape(event) {
    if (event.key === "Escape") {
      closeContextMenu();
    }
  }

  function runSourceAction(action, item) {
    if (action === "run") {
      window.API.downloadSource({ source_id: item.id }).then(function (result) {
        showToast("[" + item.name + "] 수집 시작", "info");
        watchSources((result && result.started) || [{ id: item.id, name: item.name }]);
        refresh();
      }).catch(function (error) {
        showToast(error.message || "수집 요청 실패", "error");
      });
    } else if (action === "run-full") {
      window.API.downloadSource({ source_id: item.id, full: true }).then(function (result) {
        showToast("[" + item.name + "] 전체 수집 시작", "info");
        watchSources((result && result.started) || [{ id: item.id, name: item.name }]);
        refresh();
      }).catch(function (error) {
        showToast(error.message || "전체 수집 요청 실패", "error");
      });
    } else if (action === "alt-sync") {
      window.API.altSync("source", item.id, "both").then(function (result) {
        var rep = (result.reports || []).map(function (r) { return r.kind + ":" + (r.linked + r.copied); }).join(", ");
        showToast("대체경로 동기화 완료 (" + rep + ")", "success");
      }).catch(function (error) {
        showToast(error.message || "대체경로 동기화 실패", "error");
      });
    } else if (action === "alt-prune") {
      if (!window.confirm("원본에 없는 대체경로 파일을 제거할까요?")) {
        return;
      }
      window.API.altPrune(item.id, "both").then(function (result) {
        var reports = result.reports || [];
        var removed = reports.reduce(function (a, r) { return a + (r.removed || 0); }, 0);
        /* 다른 아이템과 함께 쓰는 폴더는 지우지 않고 건너뛴다(그쪽 파일이 사라지면 안 된다). */
        var skipped = reports.reduce(function (a, r) {
          return a + ((r.skipped_targets || []).length);
        }, 0);
        showToast(
          "대체경로 정리: " + removed + "개 제거" +
            (skipped ? " · 공유 폴더 " + skipped + "곳 건너뜀" : ""),
          "success"
        );
      }).catch(function (error) {
        showToast(error.message || "정리 실패", "error");
      });
    } else if (action === "relearn") {
      window.API.relearnSource(item.id).then(function (result) {
        showToast("KDE 재학습: 이벤트 " + (result.added || 0) + "건 반영 (이력 " + (result.history_count || 0) + ")", "success");
        refresh();
      }).catch(function (error) {
        showToast(error.message || "재학습 실패", "error");
      });
    } else if (action === "edit") {
      window.Modals.openSource(item);
    } else if (action === "reveal") {
      if (window.RemoteMode && (window.RemoteMode.handleReveal
        ? window.RemoteMode.handleReveal("source", item.id)
        : window.RemoteMode.blockLocalOnly())) {
        return;
      }
      window.API.revealSource(item.id).then(function () {
        showToast("탐색기를 열었습니다.", "success");
      }).catch(function (error) {
        showToast(error.message || "탐색기를 열 수 없습니다.", "error");
      });
    } else if (action === "locate") {
      highlightItem(itemKey(item));
    } else if (action === "open-url") {
      var openTarget = safeUrl(sourceUrl(item));
      if (openTarget) {
        window.open(openTarget, "_blank");
      }
    } else if (action === "copy-url") {
      copyText(sourceUrl(item));
    } else if (action === "delete") {
      if (!window.confirm("[" + (item.name || item.url) + "] 소스를 삭제할까요?")) {
        return;
      }
      window.API.deleteSource(item.id).then(function () {
        showToast("삭제되었습니다.", "success");
        refresh();
      }).catch(function (error) {
        showToast(error.message || "삭제 실패", "error");
      });
    }
  }

  function runFolderAction(action, item) {
    if (action === "edit") {
      window.Modals.openFolder(item);
    } else if (action === "reveal") {
      if (window.RemoteMode && (window.RemoteMode.handleReveal
        ? window.RemoteMode.handleReveal("folder", item.id)
        : window.RemoteMode.blockLocalOnly())) {
        return;
      }
      window.API.revealFolder(item.id).then(function () {
        showToast("탐색기를 열었습니다.", "success");
      }).catch(function (error) {
        showToast(error.message || "탐색기를 열 수 없습니다.", "error");
      });
    } else if (action === "open") {
      navigateTo(item.id);
    } else if (action === "alt-sync-folder") {
      window.API.altSync("folder", item.id, "both").then(function () {
        showToast("이 폴더의 대체경로 동기화 완료", "success");
      }).catch(function (error) {
        showToast(error.message || "대체경로 동기화 실패", "error");
      });
    } else if (action === "relearn-folder") {
      window.API.relearnFolder(item.id).then(function (result) {
        showToast("하위 재학습: 소스 " + (result.sources || 0) + "개, 이벤트 " + (result.added || 0) + "건", "success");
        refresh();
      }).catch(function (error) {
        showToast(error.message || "재학습 실패", "error");
      });
    } else if (action === "copy-path") {
      copyText(item.save_path || "");
    } else if (action === "delete") {
      if (!window.confirm("[" + item.name + "] 폴더를 삭제할까요?")) {
        return;
      }
      window.API.deleteFolder(item.id).then(function () {
        showToast("삭제되었습니다.", "success");
        refresh();
      }).catch(function (error) {
        showToast(error.message || "삭제 실패", "error");
      });
    }
  }

  function copyText(text) {
    if (!text) {
      return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        showToast("복사되었습니다.", "success");
      }).catch(function () {});
    } else {
      showToast(text, "info");
    }
  }

  // 메뉴를 띄우는 pointerup 은 아래에서 stopPropagation 으로 문서까지 전달되지 않는다.
  // 그 탓에 Sortable 이 지연 드래그 타이머를 무를 기회(document 의 pointerup)를 잃고,
  // 400ms 뒤 손가락이 없는데도 드래그가 시작돼 다음 터치가 그 행을 끌고 간다.
  // 메뉴를 열 때 대기 중인 드래그를 명시적으로 취소한다.
  function cancelPendingRowDrag() {
    if (dragActive || !sortableMain) {
      return;
    }
    if (typeof sortableMain._disableDelayedDrag === "function") {
      sortableMain._disableDelayedDrag();
      return;
    }
    // Sortable 내부 이름이 바뀐 버전을 만나도, 예약된 드래그는 시작되지 않게 타이머만이라도 끈다.
    clearTimeout(sortableMain._dragStartTimer);
  }

  function openContextMenu(event, item) {
    closeContextMenu();
    cancelPendingRowDrag();
    var entries;
    if (item.type === "source") {
      entries = [
        ["run", "⚡ 즉시 수집"],
        ["run-full", "🌐 전체 수집 (범위 없음)"],
        ["relearn", "🧠 KDE 재학습 (파일 mtime)"],
        ["alt-sync", "🔗 대체경로 동기화 (alt+cmb)"],
        ["alt-prune", "🧹 대체경로 정리"],
        ["edit", "⚙️ 편집"],
        ["reveal", "📂 폴더 열기 (탐색기)"],
        ["locate", "📍 위치로 이동"],
        ["open-url", "🔗 URL 열기"],
        ["copy-url", "📋 URL 복사"],
        ["delete", "🗑️ 삭제"]
      ];
    } else {
      entries = [
        ["open", "📂 폴더 열기 (진입)"],
        ["edit", "⚙️ 편집"],
        ["reveal", "🗂️ 저장 위치 열기 (탐색기)"],
        ["relearn-folder", "🧠 하위 전체 KDE 재학습"],
        ["alt-sync-folder", "🔗 대체경로 동기화 (이 폴더)"],
        ["copy-path", "📋 경로 복사"],
        ["delete", "🗑️ 삭제"]
      ];
    }
    var menu = document.createElement("div");
    menu.className = "context-menu";
    entries.forEach(function (entry) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "context-item" + (entry[0] === "delete" ? " danger" : "");
      button.textContent = entry[1];
      // 메뉴를 띄운 탭의 잔여 입력이 손가락 아래 새 항목에 도착해 즉시 실행되는 것을 막는다.
      // 항목 위에서 시작된 포인터 입력(또는 키보드 활성화)만 실행으로 인정한다.
      button.addEventListener("pointerdown", function () {
        if (Date.now() - contextMenuOpenedAt < CONTEXT_MENU_INPUT_GUARD_MS) {
          return;
        }
        button._pressAt = Date.now();
      });
      button.addEventListener("click", function (clickEvent) {
        clickEvent.stopPropagation();
        var pressedAt = button._pressAt || 0;
        button._pressAt = 0;
        // 메뉴가 올라온 직후의 입력은 띄운 제스처의 잔여분으로 보고 버린다.
        if (Date.now() - contextMenuOpenedAt < CONTEXT_MENU_INPUT_GUARD_MS) {
          return;
        }
        if (!pressedAt && clickEvent.detail !== 0) {
          return;
        }
        closeContextMenu();
        if (item.type === "source") {
          runSourceAction(entry[0], item);
        } else {
          runFolderAction(entry[0], item);
        }
      });
      menu.appendChild(button);
    });
    contextMenuOpenedAt = Date.now();
    contextMenuPressSeen = false;
    // 배경 레이어를 메뉴보다 먼저 넣어 메뉴가 위에 오게 한다.
    // 바깥 입력은 이 레이어가 받으므로 뒤쪽 행·버튼이 클릭을 받지 않는다.
    contextMenuBackdrop = createContextMenuBackdrop();
    document.body.appendChild(contextMenuBackdrop);
    document.body.appendChild(menu);
    // 잠깐 항목 입력만 막는다(바깥 입력은 배경 레이어가 흡수한다).
    menu.classList.add("is-fresh");
    window.setTimeout(function () {
      menu.classList.remove("is-fresh");
    }, CONTEXT_MENU_INPUT_GUARD_MS);
    if (touchUi && window.innerWidth <= 760) {
      // 좁은 터치 화면: 손가락이 닿는 하단 시트로 띄운다(좌표는 CSS 가 잡는다)
      menu.classList.add("sheet");
      contextMenuEl = menu;
      attachContextMenuDismiss();
      return;
    }
    var x = event.clientX;
    var y = event.clientY;
    var width = menu.offsetWidth;
    var height = menu.offsetHeight;
    x = Math.min(x, window.innerWidth - width - 8);
    y = Math.min(y, window.innerHeight - height - 8);
    menu.style.left = Math.max(8, x) + "px";
    menu.style.top = Math.max(8, y) + "px";
    contextMenuEl = menu;
    attachContextMenuDismiss();
  }

  function bindContextMenu() {
    var view = byId("explorerMainView");
    if (!view) {
      return;
    }
    view.addEventListener("contextmenu", function (event) {
      var el = event.target.closest ? event.target.closest(".db-item") : null;
      if (!el || !el.dataset.key) {
        return;
      }
      event.preventDefault();
      // 터치 롱프레스의 contextmenu 는 무시 (롱프레스는 DnD 전용)
      if (lastPointerType === "touch") {
        return;
      }
      var item = itemByKey(el.dataset.key);
      if (!item) {
        return;
      }
      openContextMenu(event, item);
    });
  }

  function highlightItem(itemKeyValue) {
    Array.prototype.forEach.call(document.querySelectorAll(".db-item"), function (el) {
      el.classList.toggle("locate-flash", el.dataset.key === itemKeyValue);
    });
    var target = document.querySelector('.db-item[data-key="' + itemKeyValue + '"]');
    if (target && target.scrollIntoView) {
      target.scrollIntoView({ block: "center", behavior: "smooth" });
    }
    window.setTimeout(function () {
      Array.prototype.forEach.call(document.querySelectorAll(".db-item.locate-flash"), function (el) {
        el.classList.remove("locate-flash");
      });
    }, 2600);
  }

  // 로그 등 외부에서 특정 소스의 위치(폴더)로 이동 + 하이라이트
  function goToSource(sourceId, openEditor) {
    return window.API.getSource(sourceId).then(function (source) {
      if (!source) {
        return;
      }
      var key = "source:" + source.id;
      return navigateTo(source.folder_id).then(function () {
        highlightItem(key);
        if (openEditor) {
          window.Modals.openSource(source);
        }
      });
    }).catch(function (error) {
      if (window.Toast) {
        window.Toast.show(error.message || "소스를 찾을 수 없습니다.", "error");
      }
    });
  }

  // 특정 폴더로 이동 (프로파일 등에서 폴더 위치로 이동)
  function goToFolder(folderId) {
    return navigateTo(folderId);
  }

  window.DBExplorer = {
    init: init,
    refresh: refresh,
    reload: refresh,
    render: render,
    loadFolder: loadFolder,
    routeLoad: routeLoad,
    getSavedFolderId: readLastFolderId,
    getCurrentFolderId: function () { return state.folderId; },
    getColumnConfig: getColumnConfig,
    sourceUrl: sourceUrl,
    setColumnConfig: setColumnConfig,
    getColumnDef: columnDef,
    goToSource: goToSource,
    goToFolder: goToFolder,
    siteChipHtml: siteChipHtml,
    statusBadge: statusBadge
  };
  window.DB = window.DBExplorer;
  // 화면마다 사이트 칩 마크업을 다시 만들지 않도록 전역 이름도 하나 둔다(홈·로그·규칙 등).
  window.siteChip = siteChipHtml;
  // 홈 타일처럼 다른 화면도 같은 확대 뷰를 쓴다(중복 구현 방지).
  window.MediaLightbox = {
    open: openLightbox,
    close: closeLightbox,
    step: stepLightbox,
    stepGroup: stepLightboxGroup,
    isOpen: function () { return lbState.items.length > 0; }
  };
})(window, document);
