(function (window, document) {
  "use strict";

  var state = {
    lastSeq: 0, primed: false, statusTimer: null, busy: false, sseTicks: 0,
    history: [], filter: "all", status: null
  };

  var HISTORY_MAX = 100;
  var FEED_MAX = 50;
  var BADGES = {
    monitoring: { label: "감시", cls: "info" },
    cookie_reloaded: { label: "쿠키갱신", cls: "info" },
    auth_expired: { label: "세션만료", cls: "warn" },
    detected: { label: "감지", cls: "active" },
    started: { label: "수집중", cls: "active" },
    done: { label: "완료", cls: "ok" },
    error: { label: "오류", cls: "warn" }
  };
  var FILTERS = {
    all: null,
    activity: { detected: 1, started: 1, done: 1 },
    warn: { error: 1, auth_expired: 1 }
  };

  var POLL_MS = 4000;
  // SSE(/api/events)가 살아 있는 동안 폴링은 백업일 뿐이다. 30초에 한 번만 확인한다.
  var SSE_BACKUP_EVERY = Math.round(30000 / POLL_MS);

  function byId(id) {
    return document.getElementById(id);
  }

  function showToast(message, type) {
    if (window.Toast) {
      window.Toast.show(message, type);
    }
  }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(value) {
    var url = String(value || "");
    return /^https?:\/\//i.test(url) ? url : "";
  }

  function siteLabel(event) {
    return event.site_label || event.site || "알림";
  }

  function formatTime(ts) {
    var m = /T(\d{2}:\d{2}:\d{2})/.exec(String(ts || ""));
    return m ? m[1] : "";
  }

  function recentAuthExpired(site) {
    for (var i = state.history.length - 1; i >= 0; i -= 1) {
      var ev = state.history[i];
      if (ev.site === site) {
        if (ev.status === "auth_expired") {
          return true;
        }
        if (ev.status === "cookie_reloaded") {
          return false;
        }
      }
    }
    return false;
  }

  function renderMonitor() {
    var card = byId("watcherMonitorCard");
    if (!card) {
      return;
    }
    var status = state.status;
    var badge = byId("watcherMonitorBadge");
    var summary = byId("watcherMonitorSummary");
    var label = "상태 확인 실패";
    var cls = "off";
    var summaryText = "";
    if (status) {
      if (!status.available) {
        label = "미설치";
        summaryText = "Playwright 미설치";
      } else if (!status.running) {
        label = "중지됨";
        summaryText = "중지됨";
      } else {
        label = "실행 중";
        cls = "on";
        summaryText = "실행 중 · " + (status.headless ? "Headless" : "UI");
      }
      summaryText += " · 다운로드 " + (status.downloads || 0) + "건 · 이벤트 " + (status.events || 0) + "건";
    }
    if (badge) {
      badge.textContent = label;
      badge.className = "watcher-badge " + cls;
    }
    if (summary) {
      summary.textContent = summaryText;
    }

    var chips = byId("watcherSiteChips");
    if (chips) {
      var sites = (status && status.sites) || [];
      var profiles = (status && status.profiles) || {};
      chips.innerHTML = sites.map(function (site) {
        var profile = profiles[site];
        var name = profile && profile.name ? profile.name : "프로파일 없음";
        var warn = recentAuthExpired(site) || !profile;
        return '<span class="watcher-site-chip' + (warn ? " warn" : "") + '">' +
          escapeHtml(site) + " · " + escapeHtml(name) + "</span>";
      }).join("");
    }

    var buttons = card.querySelectorAll("button[data-watcher-filter]");
    Array.prototype.forEach.call(buttons, function (btn) {
      var on = btn.getAttribute("data-watcher-filter") === state.filter;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });

    var list = byId("watcherEventList");
    var empty = byId("watcherEventEmpty");
    if (!list) {
      return;
    }
    var allowed = FILTERS[state.filter] || null;
    var shown = [];
    for (var i = state.history.length - 1; i >= 0 && shown.length < FEED_MAX; i -= 1) {
      var ev = state.history[i];
      if (!allowed || allowed[ev.status]) {
        shown.push(ev);
      }
    }
    list.innerHTML = shown.map(function (ev) {
      var b = BADGES[ev.status] || { label: ev.status || "이벤트", cls: "info" };
      var url = safeUrl(ev.url);
      var message = ev.message || ev.text || "";
      return '<li class="watcher-event">' +
        '<span class="watcher-event-time">' + escapeHtml(formatTime(ev.ts)) + "</span>" +
        '<span class="watcher-badge ' + b.cls + '">' + escapeHtml(b.label) + "</span>" +
        '<span class="watcher-event-site">' + escapeHtml(siteLabel(ev)) + "</span>" +
        (ev.rule_name ? '<span class="watcher-event-rule">' + escapeHtml(ev.rule_name) + "</span>" : "") +
        (ev.keyword ? '<span class="keyword-chip">' + escapeHtml(ev.keyword) + "</span>" : "") +
        (message ? '<span class="watcher-event-msg">' + escapeHtml(message) + "</span>" : "") +
        (url ? '<a class="watcher-event-link" href="' + escapeHtml(url) +
          '" target="_blank" rel="noopener noreferrer">링크</a>' : "") +
        "</li>";
    }).join("");
    if (empty) {
      empty.classList.toggle("hidden", shown.length > 0);
    }
  }

  function renderStatus(status) {
    var text = byId("watcherStateText");
    if (!text) {
      return;
    }
    if (!status) {
      text.textContent = "상태 확인 실패";
      return;
    }
    if (!status.available) {
      text.textContent = "Playwright 미설치 — pip install playwright && playwright install chromium";
      return;
    }
    if (!status.running) {
      text.textContent = "중지됨";
      return;
    }
    var mode = status.headless ? "백그라운드(Headless)" : "UI 표시 모드";
    var sites = (status.sites || []).join(", ") || "지정 없음";
    text.textContent = "실행 중 · " + mode + " · 감시: " + sites;
  }

  // 자동 시작 토글 값은 초기 1회만 읽는다. 예전에는 4초 상태 폴링마다 `/api/settings` 를
  // 연쇄 호출했다(대시보드가 켜져 있는 동안 설정 전체를 계속 다시 받았다).
  function loadAutoStartSetting() {
    return window.API.getSettings().then(function (settings) {
      var auto = byId("watcherAutoStartToggle");
      if (auto && settings && document.activeElement !== auto) {
        auto.checked = Boolean(settings.watcherAutoStart);
      }
    }).catch(function () {});
  }

  function fetchStatus() {
    return window.API.getWatcherStatus().then(function (status) {
      state.status = status;
      renderStatus(status);
      renderMonitor();
    }).catch(function () {
      state.status = null;
      renderStatus(null);
      renderMonitor();
    });
  }

  function rulesTabOpen() {
    var view = byId("view-rules");
    return Boolean(view && view.classList.contains("active"));
  }

  function refreshStatus() {
    var status = fetchStatus();
    if (rulesTabOpen()) {
      pollEvents();
    }
    return status;
  }

  function refreshMonitor() {
    return Promise.all([fetchStatus(), pollEvents()]);
  }

  function handleEvent(event) {
    if (!event) {
      return;
    }
    if (event.status === "detected") {
      showToast(
        "🔔 [" + siteLabel(event) + "] '" + (event.keyword || "") + "' 키워드 알림 감지! 즉시 수집 시작",
        "success"
      );
    } else if (event.status === "auth_expired") {
      showToast(
        "⚠️ [" + siteLabel(event) + "] 로그인 세션 만료 감지 — 프로파일 탭에서 재로그인하세요",
        "error"
      );
    } else if (event.status === "error" && event.rule_id) {
      showToast(
        "⚠️ [" + siteLabel(event) + "] '" + (event.keyword || "") + "' 수집 실패: " + (event.message || ""),
        "error"
      );
    }
  }

  function pollEvents() {
    return window.API.getWatcherEvents(state.lastSeq).then(function (result) {
      var events = (result && result.events) || [];
      if (result && typeof result.last === "number") {
        state.lastSeq = result.last;
      } else if (events.length) {
        state.lastSeq = events[events.length - 1].seq;
      }
      var fresh = [];
      events.forEach(function (ev) {
        if (!ev) {
          return;
        }
        for (var i = 0; i < state.history.length; i += 1) {
          if (state.history[i].seq === ev.seq) {
            return;
          }
        }
        state.history.push(ev);
        fresh.push(ev);
      });
      if (state.history.length > HISTORY_MAX) {
        state.history = state.history.slice(state.history.length - HISTORY_MAX);
      }
      var wasPrimed = state.primed;
      state.primed = true;
      if (wasPrimed) {
        fresh.forEach(handleEvent);
      }
      renderMonitor();
    }).catch(function () {});
  }

  function setBusy(busy) {
    state.busy = busy;
    ["watcherOpenBtn", "watcherHeadlessBtn", "watcherStopBtn",
      "rulesWatcherOpenBtn", "rulesWatcherHeadlessBtn", "rulesWatcherStopBtn"].forEach(function (id) {
      var btn = byId(id);
      if (btn) {
        btn.disabled = busy;
      }
    });
  }

  function toggle(payload, message, type) {
    if (state.busy) {
      return Promise.resolve();
    }
    setBusy(true);
    return window.API.toggleWatcher(payload).then(function (result) {
      showToast(message, type || "success");
      return refreshStatus();
    }).catch(function (error) {
      var text = error.message || "감시 브라우저 제어 실패";
      showToast(text, "error");
      var hint = byId("watcherHint");
      if (hint && text.indexOf("playwright") >= 0) {
        hint.textContent = "Playwright 미설치: pip install playwright && playwright install chromium";
      }
    }).then(function () {
      setBusy(false);
    });
  }

  function openHeadful() {
    return toggle(
      { enabled: true, headless: false },
      "감시 브라우저를 UI 표시 모드로 열었습니다. 로그인/캡차를 완료하세요.",
      "success"
    );
  }

  function goHeadless() {
    return toggle(
      { enabled: true, headless: true },
      "백그라운드(Headless) 감시로 전환했습니다.",
      "success"
    );
  }

  function stopWatcher() {
    return toggle({ enabled: false }, "감시 브라우저를 중지했습니다.", "info");
  }

  function saveAutoStart() {
    var auto = byId("watcherAutoStartToggle");
    if (!auto) {
      return;
    }
    window.API.saveSettings({ watcherAutoStart: auto.checked }).catch(function (error) {
      // 저장되지 않은 값을 체크된 채로 두면 다음 실행에서 설정과 화면이 어긋난다.
      auto.checked = !auto.checked;
      showToast((error && error.message) || "설정 저장 실패", "error");
    });
  }

  // 홈이 SSE 연결 상태를 `document.body.dataset.sseLive` 로 알려준다.
  function sseLive() {
    return Boolean(document.body && document.body.dataset && document.body.dataset.sseLive === "1");
  }

  function init() {
    var openBtn = byId("watcherOpenBtn");
    if (openBtn) {
      openBtn.addEventListener("click", openHeadful);
    }
    var headlessBtn = byId("watcherHeadlessBtn");
    if (headlessBtn) {
      headlessBtn.addEventListener("click", goHeadless);
    }
    var stopBtn = byId("watcherStopBtn");
    if (stopBtn) {
      stopBtn.addEventListener("click", stopWatcher);
    }
    var auto = byId("watcherAutoStartToggle");
    if (auto) {
      auto.addEventListener("change", saveAutoStart);
    }
    var rulesOpen = byId("rulesWatcherOpenBtn");
    if (rulesOpen) {
      rulesOpen.addEventListener("click", openHeadful);
    }
    var rulesHeadless = byId("rulesWatcherHeadlessBtn");
    if (rulesHeadless) {
      rulesHeadless.addEventListener("click", goHeadless);
    }
    var rulesStop = byId("rulesWatcherStopBtn");
    if (rulesStop) {
      rulesStop.addEventListener("click", stopWatcher);
    }
    var rulesRefresh = byId("rulesWatcherRefreshBtn");
    if (rulesRefresh) {
      rulesRefresh.addEventListener("click", refreshMonitor);
    }
    var filterBtns = document.querySelectorAll("#watcherMonitorCard button[data-watcher-filter]");
    Array.prototype.forEach.call(filterBtns, function (btn) {
      btn.addEventListener("click", function () {
        state.filter = btn.getAttribute("data-watcher-filter") || "all";
        renderMonitor();
      });
    });
    refreshStatus();
    pollEvents();
    loadAutoStartSetting();
    if (!state.statusTimer) {
      state.statusTimer = window.setInterval(function () {
        // 백그라운드 탭은 그려지지도, 토스트가 보이지도 않는다.
        if (document.hidden) {
          return;
        }
        if (sseLive()) {
          // SSE 가 감시 이벤트를 밀어주고 홈은 그것으로 상태를 갱신한다. 폴링은
          // 스트림이 조용히 끊긴 경우를 위한 백업이므로 30초에 한 번만 돈다.
          state.sseTicks += 1;
          if (state.sseTicks % SSE_BACKUP_EVERY !== 0) {
            return;
          }
          pollEvents();
          return;
        }
        state.sseTicks = 0;
        pollEvents();
        refreshStatus();
      }, POLL_MS);
    }
  }

  window.Watcher = {
    init: init,
    refreshStatus: refreshStatus,
    refreshMonitor: refreshMonitor,
    poll: pollEvents
  };
})(window, document);
