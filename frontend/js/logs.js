(function (window, document) {
  "use strict";

  var state = {
    logs: [],
    stats: null,
    unresolvedOnly: false,
    loaded: false,
    timer: null,
    selectedId: null,
    bulkBusy: false,
    offset: 0,
    pageSize: 200,
    hasMore: false
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, type) {
    if (window.Toast) {
      window.Toast.show(message, type);
    }
  }

  // 사이트 이름 앞에 붙는 아이콘. 렌더러는 db.js 하나만 둔다(폴백 순서가 갈라지지 않게).
  function siteIcon(site) {
    if (!site || !window.DBExplorer || !window.DBExplorer.siteChipHtml) {
      return "";
    }
    return window.DBExplorer.siteChipHtml(site) + " ";
  }

  function fmtTime(value) {
    if (!value) {
      return "-";
    }
    var date = new Date(value);
    if (isNaN(date.getTime())) {
      return "-";
    }
    return date.toLocaleString();
  }

  var LEVEL_CLASS = {
    ERROR: "log-error",
    WARN: "log-warn",
    SUCCESS: "log-success",
    INFO: "log-info",
    DEBUG: "log-debug",
    SYSTEM: "log-info",
    GDL: "log-info",
    DB: "log-info"
  };

  var STATUS_LABEL = {
    open: "미해결",
    resolved: "해결",
    ignored: "무시"
  };

  function categoryLabel(category, scope) {
    var map = {
      run: "실행",
      system: "시스템",
      auth: "인증",
      rate_limit: "한도(88)",
      short_rate: "단기(429)",
      not_found: "없음(404)",
      network: "네트워크",
      browser: "브라우저",
      watcher: "감시",
      error: "오류"
    };
    return map[category] || category || scope || "기타";
  }

  var SCOPE_LABEL = {
    source: "아이템",
    profile: "프로파일",
    watcher: "감시",
    system: "시스템"
  };

  // 화면이 지금 미해결 로그를 보여주는 중인지(필터 상태).
  function showsOpenLogs() {
    if (state.unresolvedOnly) {
      return true;
    }
    var status = byId("logStatusFilter");
    return Boolean(status && status.value === "open");
  }

  function bulkVisible() {
    var open = (state.stats && state.stats.open) || 0;
    return showsOpenLogs() && open > 0;
  }

  // 일괄 해결은 목록을 좁히고 있는 필터(레벨·범위·검색어)를 그대로 조건으로 쓴다.
  function bulkFilters() {
    var params = {};
    var level = byId("logLevelFilter");
    var scope = byId("logScopeFilter");
    var query = byId("logSearchInput");
    if (level && level.value) {
      params.level = level.value;
    }
    if (scope && scope.value) {
      params.scope = scope.value;
    }
    if (query && query.value.trim()) {
      params.q = query.value.trim();
    }
    return params;
  }

  function filterSummary(params) {
    var parts = [];
    if (params.level) {
      parts.push("레벨 " + params.level);
    }
    if (params.scope) {
      parts.push("범위 " + (SCOPE_LABEL[params.scope] || params.scope));
    }
    if (params.q) {
      parts.push('"' + params.q + '" 검색');
    }
    return parts.length ? parts.join(" · ") : "전체";
  }

  function bulkBody(params, dryRun, resolution) {
    var body = { dry_run: Boolean(dryRun) };
    Object.keys(params).forEach(function (key) {
      body[key] = params[key];
    });
    if (resolution) {
      body.resolution = resolution;
    }
    return body;
  }

  // 건수를 먼저 세어(dry_run) 확인을 받은 뒤에만 실행한다 — 필터가 넓으면 한 번에 수백 건이 닫힌다.
  function bulkResolve() {
    if (state.bulkBusy) {
      return;
    }
    var params = bulkFilters();
    var summary = filterSummary(params);
    var note = "일괄 해결 (" + summary + ")";
    state.bulkBusy = true;
    renderStats();
    window.API.request("/api/logs/resolve-bulk", {
      method: "POST",
      body: bulkBody(params, true, null)
    }).then(function (preview) {
      var matched = (preview && preview.matched) || 0;
      if (matched < 1) {
        showToast("현재 필터에 미해결 로그가 없습니다.", "info");
        return null;
      }
      var message = "미해결 로그 " + matched + "건을 한 번에 해결 처리할까요?\n\n" +
        "필터: " + summary + "\n" +
        "메모: " + note + "\n\n" +
        "휴지통에 백업되므로 되돌릴 수 있습니다.";
      if (!window.confirm(message)) {
        return null;
      }
      return window.API.request("/api/logs/resolve-bulk", {
        method: "POST",
        body: bulkBody(params, false, note)
      }).then(function (result) {
        showToast(((result && result.resolved) || 0) + "건을 해결 처리했습니다.", "success");
        load();
        return null;
      });
    }).catch(function (error) {
      showToast(error.message || "일괄 해결 실패", "error");
    }).then(function () {
      state.bulkBusy = false;
      renderStats();
    });
  }

  function renderStats() {
    var bar = byId("logStatsBar");
    if (!bar) {
      return;
    }
    var s = state.stats || {};
    var levelEl = byId("logLevelFilter");
    var level = levelEl ? levelEl.value : "";
    var html =
      '<button class="log-stat open' + (state.unresolvedOnly ? " active" : "") +
        '" type="button" data-stat="open" aria-pressed="' + (state.unresolvedOnly ? "true" : "false") +
        '">미해결 <b>' + (s.open || 0) + "</b></button>" +
      '<button class="log-stat err' + (level === "ERROR" ? " active" : "") +
        '" type="button" data-stat="errors" aria-pressed="' + (level === "ERROR" ? "true" : "false") +
        '">오류 <b>' + (s.errors || 0) + "</b></button>" +
      '<button class="log-stat warn' + (level === "WARN" ? " active" : "") +
        '" type="button" data-stat="warnings" aria-pressed="' + (level === "WARN" ? "true" : "false") +
        '">경고 <b>' + (s.warnings || 0) + "</b></button>" +
      '<button class="log-stat" type="button" data-stat="all">전체 <b>' + (s.total || 0) + "</b></button>";
    if (bulkVisible()) {
      html += '<button class="log-stat bulk" type="button" data-bulk-resolve' +
        (state.bulkBusy ? " disabled" : "") +
        ' title="현재 필터에 걸린 미해결 로그를 모두 해결 처리">✔ 일괄 해결</button>';
    }
    bar.innerHTML = html;
  }

  function closeDetail() {
    state.selectedId = null;
    var box = byId("logDetail");
    if (box) {
      box.classList.add("hidden");
      box.innerHTML = "";
    }
    var rows = document.querySelectorAll(".log-row.selected");
    Array.prototype.forEach.call(rows, function (row) {
      row.classList.remove("selected");
    });
  }

  function detailOpen() {
    var box = byId("logDetail");
    return Boolean(box && !box.classList.contains("hidden"));
  }

  // 미해결 칩은 상태 필터를 따로 들고 있지 않다. 화면의 select 값과 어긋나면
  // 사용자가 필터를 "전체"로 바꿔도 계속 미해결만 보인다.
  function syncStatusFilter() {
    var status = byId("logStatusFilter");
    if (status) {
      status.value = state.unresolvedOnly ? "open" : "";
    }
  }

  function renderDetail(log) {
    var box = byId("logDetail");
    if (!box) {
      return;
    }
    if (!log) {
      closeDetail();
      return;
    }
    state.selectedId = log.id;
    var scope = log.source_name || log.scope || "시스템";
    var keySite = siteKeysSite(log);
    box.dataset.logId = String(log.id);
    box.dataset.sourceId = log.source_id || "";
    box.dataset.profileId = log.profile_id || "";
    box.innerHTML =
      '<div class="log-detail-head">' +
        '<div><span class="log-level">' + escapeHtml(log.level) + "</span>" +
        '<span class="log-cat">' + escapeHtml(categoryLabel(log.category, log.scope)) + "</span></div>" +
        '<button class="btn icon-btn" type="button" data-detail-close title="닫기" aria-label="닫기">✕</button>' +
      "</div>" +
      '<div class="log-detail-msg">' + escapeHtml(log.message) + "</div>" +
      '<dl class="log-detail-grid">' +
        "<div><dt>상태</dt><dd>" + escapeHtml(STATUS_LABEL[log.status] || log.status) + "</dd></div>" +
        "<div><dt>범위</dt><dd>" + escapeHtml(scope) + "</dd></div>" +
        "<div><dt>코드</dt><dd>" + escapeHtml(log.error_code || "-") + "</dd></div>" +
        "<div><dt>반복</dt><dd>×" + (log.repeat_count || 1) + "</dd></div>" +
        "<div><dt>최근</dt><dd>" + escapeHtml(fmtTime(log.last_at || log.created_at)) + "</dd></div>" +
        "<div><dt>최초</dt><dd>" + escapeHtml(fmtTime(log.created_at)) + "</dd></div>" +
      "</dl>" +
      (log.resolution ? '<p class="log-detail-resolution">해결: ' + escapeHtml(log.resolution) + "</p>" : "") +
      (keySite ? '<p class="field-help">자격증명 이슈: ' + siteIcon(keySite) + escapeHtml(keySite) + "</p>" : "") +
      '<div class="log-actions log-detail-actions">' + actionButtons(log) + "</div>";
    box.classList.remove("hidden");
    var rows = document.querySelectorAll(".log-row.selected");
    Array.prototype.forEach.call(rows, function (row) {
      row.classList.remove("selected");
    });
    var row = document.querySelector('.log-row[data-id="' + log.id + '"]');
    if (row) {
      row.classList.add("selected");
    }
  }

  function openDetail(log) {
    if (!log) {
      return;
    }
    renderDetail(log);
  }

  // 자격증명(앱/내장 키) 이슈 로그 → 로그에서 바로 입력할 수 있게 사이트를 돌려준다
  function siteKeysSite(log) {
    var text = ((log.message || "") + " " + (log.category || "")).toLowerCase();
    var category = (log.category || "").toLowerCase();
    if (text.indexOf("tumblr") >= 0 &&
        (category === "auth" || category === "rate_limit" || category === "short_rate" ||
         /rate limit|api-key|unauthorized|permission to view/.test(text))) {
      return "tumblr";
    }
    if (text.indexOf("deviantart") >= 0 &&
        (category === "auth" || /invalid|client-id|client_secret|401/.test(text))) {
      return "deviantart";
    }
    if (text.indexOf("gelbooru") >= 0 &&
        (category === "auth" ||
         /api-key|user-id|missing authentication|unauthorized|401/.test(text))) {
      return "gelbooru";
    }
    return null;
  }

  function actionButtons(log) {
    var actions = "";
    if (log.status === "open") {
      actions += '<button class="btn btn-sm primary" type="button" data-action="resolve" title="해결">✔ 해결</button>';
      actions += '<button class="btn btn-sm" type="button" data-action="ignore" title="무시">🚫 무시</button>';
      if (log.source_id) {
        actions += '<button class="btn btn-sm" type="button" data-action="retry" title="재시도">⚡ 재시도</button>';
      }
    }
    // 해결/무시된 로그를 다시 open 으로 되돌리는 API 는 없다(서버는 resolve/ignore/retry 만 지원).
    // 예전에는 모든 비-open 행에 '열기' 버튼을 띄워 눌러도 실패 토스트만 났다 → 버튼을 두지 않는다.
    if (log.source_id) {
      actions += '<button class="btn btn-sm" type="button" data-action="locate-source" title="DB에서 이 소스 위치로 이동">📍 소스 위치</button>';
    }
    if (log.profile_id) {
      actions += '<button class="btn btn-sm" type="button" data-action="locate-profile" title="이 프로파일 열기">👤 프로파일</button>';
    }
    var keySite = siteKeysSite(log);
    if (keySite) {
      actions += '<button class="btn btn-sm" type="button" data-action="site-keys" data-site="' +
        escapeHtml(keySite) + '" title="' + escapeHtml(keySite) +
        ' 자격증명 입력 (앱 config)">🔑 ' + siteIcon(keySite) + escapeHtml(keySite) + " 키</button>";
    }
    actions += '<button class="btn btn-sm" type="button" data-action="guide" title="해결 가이드">💡</button>';
    actions += '<button class="btn btn-sm danger" type="button" data-action="delete" title="삭제">🗑️</button>';
    return actions;
  }

  function logRow(log) {
    var levelClass = LEVEL_CLASS[log.level] || "log-info";
    var scopeLabel = log.source_name
      ? escapeHtml(log.source_name)
      : (log.scope === "watcher" ? "감시" : log.scope || "시스템");
    var actions = actionButtons(log);

    var repeat = (log.repeat_count || 1) > 1
      ? '<span class="log-repeat" title="반복 횟수">×' + log.repeat_count + "</span>"
      : "";
    var code = log.error_code
      ? '<span class="log-code">' + escapeHtml(log.error_code) + "</span>"
      : "";
    return '<article class="log-row ' + levelClass + '" data-id="' + log.id +
      '" data-source-id="' + (log.source_id || "") +
      '" data-profile-id="' + (log.profile_id || "") + '">' +
      '<div class="log-row-head">' +
        '<span class="log-level">' + escapeHtml(log.level) + "</span>" +
        '<span class="log-cat">' + escapeHtml(categoryLabel(log.category, log.scope)) + "</span>" +
        code + repeat +
        '<span class="log-status status-' + escapeHtml(log.status) + '">' +
          escapeHtml(STATUS_LABEL[log.status] || log.status) + "</span>" +
        '<span class="log-scope" title="아이템/범위">' + scopeLabel + "</span>" +
        '<span class="log-time">' + escapeHtml(fmtTime(log.last_at || log.created_at)) + "</span>" +
      "</div>" +
      '<div class="log-msg">' + escapeHtml(log.message) + "</div>" +
      (log.resolution ? '<div class="log-resolution">해결: ' + escapeHtml(log.resolution) + "</div>" : "") +
      '<div class="log-actions">' + actions + "</div>" +
      "</article>";
  }

  function render() {
    var list = byId("logList");
    if (list) {
      var html = state.logs.map(logRow).join("");
      if (state.hasMore) {
        html += '<div class="log-more"><button class="btn" type="button" data-log-more>더 보기</button></div>';
      }
      list.innerHTML = html;
    }
    var empty = byId("logEmpty");
    if (empty) {
      empty.classList.toggle("hidden", state.logs.length > 0);
    }
    var btn = byId("logUnresolvedBtn");
    if (btn) {
      btn.classList.toggle("active", state.unresolvedOnly);
    }
    renderStats();
    if (state.selectedId != null) {
      var selected = logById(state.selectedId);
      if (selected) {
        renderDetail(selected);
      } else {
        closeDetail();
      }
    }
  }

  function filters(append) {
    var params = { limit: state.pageSize, offset: append ? state.offset : 0 };
    var status = byId("logStatusFilter");
    var level = byId("logLevelFilter");
    var scope = byId("logScopeFilter");
    var query = byId("logSearchInput");
    if (state.unresolvedOnly) {
      params.status = "open";
    } else if (status && status.value) {
      params.status = status.value;
    }
    if (level && level.value) {
      params.level = level.value;
    }
    if (scope && scope.value) {
      params.scope = scope.value;
    }
    if (query && query.value.trim()) {
      params.q = query.value.trim();
    }
    return params;
  }

  function load(append) {
    if (append) {
      state.offset = state.logs.length;
    } else {
      state.offset = 0;
    }
    return window.API.getLogs(filters(append)).then(function (result) {
      var items = (result && result.items) || [];
      if (append) {
        state.logs = state.logs.concat(items);
      } else {
        state.logs = items;
      }
      state.stats = (result && result.stats) || null;
      state.hasMore = Boolean(result && result.has_more);
      state.loaded = true;
      render();
    }).catch(function (error) {
      showToast(error.message || "로그 로드 실패", "error");
    });
  }

  function loadMore() {
    return load(true);
  }

  function logById(id) {
    for (var i = 0; i < state.logs.length; i += 1) {
      if (state.logs[i].id === id) {
        return state.logs[i];
      }
    }
    return null;
  }

  function showGuide(log) {
    window.API.request("/api/logs/" + log.id).then(function (full) {
      var guide = (full && full.guide) || "추천 조치가 없습니다.";
      window.alert("[" + (log.category || log.scope) + "] 해결 가이드\n\n" + guide);
    }).catch(function () {
      window.alert("가이드를 불러오지 못했습니다.");
    });
  }

  function handleAction(event) {
    var button = event.target.closest("button[data-action]");
    if (!button) {
      return;
    }
    var row = button.closest(".log-row, .log-detail");
    if (!row) {
      return;
    }
    var id = parseInt(row.dataset.id || row.dataset.logId, 10);
    var log = logById(id);
    if (!log) {
      return;
    }
    var action = button.dataset.action;
    if (action === "resolve") {
      var note = window.prompt("해결 메모 (선택)", log.resolution || "");
      if (note === null) {
        return;
      }
      window.API.resolveLog(id, note).then(function () {
        showToast("해결 처리되었습니다.", "success");
        load();
      }).catch(function (error) {
        showToast(error.message || "해결 실패", "error");
      });
    } else if (action === "ignore") {
      window.API.ignoreLog(id).then(function () {
        showToast("무시 처리되었습니다.", "info");
        load();
      }).catch(function (error) {
        showToast(error.message || "무시 실패", "error");
      });
    } else if (action === "retry") {
      window.API.retryLog(id).then(function (result) {
        showToast("재시도를 시작했습니다.", "info");
        if (window.DBExplorer && window.DBExplorer.refresh) {
          window.DBExplorer.refresh();
        }
        load();
      }).catch(function (error) {
        showToast(error.message || "재시도 실패", "error");
      });
    } else if (action === "locate-source") {
      var sourceId = parseInt(row.dataset.sourceId, 10);
      if (!sourceId) {
        showToast("연결된 소스가 없습니다.", "info");
        return;
      }
      if (window.Nav && window.Nav.switchPage) {
        window.Nav.switchPage("db");
      }
      if (window.DBExplorer && window.DBExplorer.goToSource) {
        window.DBExplorer.goToSource(sourceId, false);
      }
    } else if (action === "locate-profile") {
      var profileId = parseInt(row.dataset.profileId, 10);
      if (!profileId) {
        showToast("연결된 프로파일이 없습니다.", "info");
        return;
      }
      if (window.Router && window.Router.go) {
        window.Router.go("profiles");
      } else if (window.Nav && window.Nav.switchPage) {
        window.Nav.switchPage("profiles");
      }
      if (window.Profiles && window.Profiles.focusProfile) {
        window.Profiles.focusProfile(profileId);
      }
    } else if (action === "site-keys") {
      var site = (button.dataset.site || "").toLowerCase();
      if (window.Modals && window.Modals.openSiteKeys) {
        window.Modals.openSiteKeys(site);
      }
    } else if (action === "guide") {
      showGuide(log);
    } else if (action === "delete") {
      if (!window.confirm("이 로그를 삭제할까요?")) {
        return;
      }
      window.API.deleteLog(id).then(function () {
        showToast("삭제되었습니다.", "success");
        load();
      }).catch(function (error) {
        showToast(error.message || "삭제 실패", "error");
      });
    }
  }

  function clearResolved() {
    if (!window.confirm("해결/무시된 로그를 모두 정리할까요?")) {
      return;
    }
    window.API.clearLogs({ status: "resolved" }).then(function () {
      return window.API.clearLogs({ status: "ignored" });
    }).then(function () {
      showToast("정리되었습니다.", "success");
      load();
    }).catch(function (error) {
      showToast(error.message || "정리 실패", "error");
    });
  }

  function applyStatFilter(stat) {
    var status = byId("logStatusFilter");
    var level = byId("logLevelFilter");
    var scope = byId("logScopeFilter");
    if (stat === "open") {
      state.unresolvedOnly = !state.unresolvedOnly;
    } else if (stat === "errors") {
      state.unresolvedOnly = false;
      if (level) {
        level.value = level.value === "ERROR" ? "" : "ERROR";
      }
    } else if (stat === "warnings") {
      state.unresolvedOnly = false;
      if (level) {
        level.value = level.value === "WARN" ? "" : "WARN";
      }
    } else {
      state.unresolvedOnly = false;
      if (status) { status.value = ""; }
      if (level) { level.value = ""; }
      if (scope) { scope.value = ""; }
    }
    syncStatusFilter();
    load();
  }

  function init() {
    var refresh = byId("logRefreshBtn");
    if (refresh) {
      refresh.addEventListener("click", load);
    }
    ["logStatusFilter", "logLevelFilter", "logScopeFilter"].forEach(function (id) {
      var el = byId(id);
      if (el) {
        el.addEventListener("change", load);
      }
    });
    var search = byId("logSearchInput");
    if (search) {
      search.addEventListener("input", function () {
        window.clearTimeout(state.timer);
        state.timer = window.setTimeout(load, 300);
      });
    }
    var unresolved = byId("logUnresolvedBtn");
    if (unresolved) {
      unresolved.addEventListener("click", function () {
        state.unresolvedOnly = !state.unresolvedOnly;
        syncStatusFilter();
        load();
      });
    }
    var clearBtn = byId("logClearResolvedBtn");
    if (clearBtn) {
      clearBtn.addEventListener("click", clearResolved);
    }
    var stats = byId("logStatsBar");
    if (stats) {
      stats.addEventListener("click", function (event) {
        var button = event.target.closest("[data-stat]");
        if (button) {
          applyStatFilter(button.dataset.stat);
          return;
        }
        if (event.target.closest("[data-bulk-resolve]")) {
          bulkResolve();
        }
      });
    }
    var list = byId("logList");
    if (list) {
      list.addEventListener("click", handleAction);
      list.addEventListener("click", function (event) {
        if (event.target.closest("[data-log-more]")) {
          loadMore();
          return;
        }
        if (event.target.closest("button[data-action]")) {
          return;
        }
        var row = event.target.closest(".log-row");
        if (row) {
          openDetail(logById(parseInt(row.dataset.id, 10)));
        }
      });
    }
    var detail = byId("logDetail");
    if (detail) {
      detail.addEventListener("click", function (event) {
        if (event.target.closest("[data-detail-close]")) {
          closeDetail();
          return;
        }
        handleAction(event);
      });
    }
    // 상세는 모달이 아니라 인라인 패널이라 Escape 를 아무도 닫아주지 않는다.
    if (document.addEventListener) {
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && detailOpen()) {
          closeDetail();
        }
      });
    }
    load();
  }

  window.Logs = {
    init: init,
    refresh: load,
    loadMore: loadMore,
    render: render,
    bulkResolve: bulkResolve
  };
})(window, document);
