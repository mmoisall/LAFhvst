(function (window, document) {
  "use strict";

  var state = {
    sources: [],
    selected: null,
    statusTimer: null,
    liveTimer: null,
    trendMode: "daily",
    live: null
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function esc(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtRemaining(totalSeconds) {
    var seconds = Math.max(0, Math.floor(totalSeconds || 0));
    if (seconds < 60) {
      return seconds + "초 남음";
    }
    var minutes = Math.floor(seconds / 60);
    if (minutes < 60) {
      return minutes + "분 남음";
    }
    var hours = Math.floor(minutes / 60);
    var rem = minutes % 60;
    return hours + "시간 " + rem + "분 남음";
  }

  function fmtDuration(totalSeconds) {
    var s = Math.max(0, Math.floor(totalSeconds || 0));
    var h = Math.floor(s / 3600);
    var m = Math.floor((s % 3600) / 60);
    var sec = s % 60;
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    return pad(h) + ":" + pad(m) + ":" + pad(sec);
  }

  // ---------------------------------------------------------------- KDE
  function loadKde(sourceId) {
    return window.API.getSourceKde(sourceId).then(function (data) {
      state.selected = data;
      renderSummary(data);
      renderHeatmap(data);
    }).catch(function (error) {
      var summary = byId("kdeSummary");
      if (summary) {
        summary.textContent = error.message || "KDE 로드 실패";
      }
    });
  }

  function loadSources() {
    return window.API.getSources().then(function (list) {
      state.sources = list || [];
      var select = byId("kdeSourceSelect");
      if (!select) {
        return;
      }
      select.innerHTML = "";
      var scheduled = state.sources.filter(function (source) {
        return source.cyc_option === 2;
      });
      var pool = scheduled.length ? scheduled : state.sources;
      pool.forEach(function (source) {
        var option = document.createElement("option");
        option.value = String(source.id);
        option.textContent = source.name || source.url;
        select.appendChild(option);
      });
      if (pool.length) {
        select.value = String(pool[0].id);
        loadKde(pool[0].id);
      } else {
        var summary = byId("kdeSummary");
        if (summary) {
          summary.textContent = "등록된 소스가 없습니다.";
        }
        var heat = byId("kdeHeatmap");
        if (heat) {
          heat.innerHTML = "";
        }
      }
    }).catch(function () {});
  }

  function renderSummary(data) {
    var prediction = data.prediction || {};
    var summary = byId("kdeSummary");
    if (!summary) {
      return;
    }
    summary.textContent =
      "[" + data.name + "] 예측 주기 " + (data.learned_upload_cycle || 0) + "분 · " +
      (prediction.label || "-") +
      " · 다음 대기 " + (prediction.next_wait || 0) + "분" +
      " · 이력 " + (data.history_count || 0) + "건" +
      (data.cyc_option === 2 ? "" : " (지능형 모드 아님)");
  }

  function heatColor(value) {
    var a = Math.min(1, Math.max(0, value));
    var r = Math.round(17 + (249 - 17) * a);
    var g = Math.round(24 + (115 - 24) * a);
    var b = Math.round(39 + (22 - 39) * a);
    return "rgb(" + r + "," + g + "," + b + ")";
  }

  function renderHeatmap(data) {
    var container = byId("kdeHeatmap");
    if (!container) {
      return;
    }
    var grid = data.grid || [];
    var days = data.days || ["월", "화", "수", "목", "금", "토", "일"];
    var cell = 16;
    var gap = 2;
    var left = 28;
    var top = 16;
    var width = left + 24 * (cell + gap);
    var height = top + 7 * (cell + gap);
    var parts = [];
    for (var hour = 0; hour < 24; hour += 3) {
      parts.push('<text x="' + (left + hour * (cell + gap) + cell / 2) +
        '" y="' + (top - 5) + '" text-anchor="middle" class="kde-axis">' + hour + "</text>");
    }
    for (var day = 0; day < 7; day += 1) {
      parts.push('<text x="' + (left - 6) + '" y="' +
        (top + day * (cell + gap) + cell / 2 + 4) +
        '" text-anchor="end" class="kde-axis">' + days[day] + "</text>");
      for (var h = 0; h < 24; h += 1) {
        var value = (grid[day] && grid[day][h]) || 0;
        parts.push('<rect x="' + (left + h * (cell + gap)) +
          '" y="' + (top + day * (cell + gap)) +
          '" width="' + cell + '" height="' + cell + '" rx="3" fill="' + heatColor(value) +
          '"><title>' + days[day] + " " + h + "시 · " + Math.round(value * 100) + "%</title></rect>");
      }
    }
    container.innerHTML = '<svg viewBox="0 0 ' + width + " " + height +
      '" class="kde-svg" preserveAspectRatio="xMinYMin meet">' + parts.join("") + "</svg>";
  }

  function setupServerModeButton() {
    var btn = byId("serverModeBtn");
    if (!btn) {
      return;
    }
    function attach() {
      var api = window.pywebview && window.pywebview.api;
      if (api && api.hide_to_tray) {
        btn.hidden = false;
        btn.onclick = function () {
          api.hide_to_tray();
        };
      } else {
        btn.hidden = true;
      }
    }
    if (window.pywebview && window.pywebview.api) {
      attach();
    } else {
      window.addEventListener("pywebviewready", attach);
    }
  }

  // ------------------------------------------------------- Master control
  function renderMaster(live) {
    var sched = (live && live.scheduler) || {};
    var watcher = (live && live.watcher) || {};
    var schedEl = byId("masterSchedulerToggle");
    if (schedEl) {
      schedEl.checked = sched.enabled === true;
    }
    var watchEl = byId("masterWatcherToggle");
    if (watchEl) {
      watchEl.checked = watcher.running === true;
      watchEl.disabled = watcher.available === false;
      if (watcher.available === false) {
        watchEl.title = "playwright 미설치";
      } else {
        watchEl.title = "";
      }
    }
    var status = byId("masterStatus");
    if (status) {
      var siteLimits = sched.siteConcurrency || {};
      var siteRunning = sched.siteRunning || {};
      var siteNames = Object.keys(siteLimits).sort();
      var siteText = siteNames.slice(0, 3).map(function (name) {
        return name + " " + (siteRunning[name] || 0) + "/" + siteLimits[name];
      }).join(", ");
      if (siteNames.length > 3) {
        siteText += " 외 " + (siteNames.length - 3);
      }
      status.textContent =
        "스케줄러 " + (sched.enabled ? "ON" : "OFF") +
        " · 동시 " + (sched.running || 0) + "/" + (sched.maxConcurrency || 0) +
        (siteText ? " (" + siteText + ")" : "") +
        " · 감시자 " + (watcher.running ? "ON" : "OFF") +
        (watcher.available === false ? " (미설치)" : "");
    }
  }

  // --------------------------------------------------------- Trend chart
  function renderTrend(live) {
    var trend = (live && live.trend) || {};
    var daily = trend.daily || [];
    var monthly = trend.monthly || [];
    var rows = state.trendMode === "monthly" ? monthly : daily;
    var keyField = state.trendMode === "monthly" ? "month" : "date";
    var max = 1;
    rows.forEach(function (row) { max = Math.max(max, row.count || 0); });
    var total = rows.reduce(function (acc, row) { return acc + (row.count || 0); }, 0);
    var totalEl = byId("trendTotal");
    if (totalEl) {
      totalEl.textContent = (state.trendMode === "monthly" ? "월별 최근 " : "최근 30일 ") +
        total + "건";
    }
    var chart = byId("trendChart");
    if (!chart) {
      return;
    }
    if (!rows.length) {
      chart.innerHTML = '<p class="muted">데이터 없음</p>';
      return;
    }
    chart.innerHTML = rows.map(function (row) {
      var count = row.count || 0;
      var h = count > 0 ? Math.max(4, Math.round((count / max) * 100)) : 2;
      var label = row[keyField] || "";
      return '<div class="trend-bar' + (count ? "" : " zero") +
        '" style="height:' + h + '%" title="' + esc(label) + " · " + count + '건"></div>';
    }).join("");
  }

  // -------------------------------------------------------- Live queue
  function queueProgress(item) {
    var downloaded = Math.max(0, Number(item.downloaded) || 0);
    var percent = (item.percent == null) ? null : Math.max(0, Math.min(99, item.percent));
    var label = "↓ " + downloaded + "개" + (percent == null ? "" : " · " + percent + "%");
    var fill = percent == null
      ? ""
      : '<span class="queue-bar-fill" style="width:' + percent + '%"></span>';
    return '<span class="queue-progress">' +
      '<span class="queue-bar' + (percent == null ? " indeterminate" : "") + '">' + fill + '</span>' +
      '<span class="queue-stat">' + label + '</span>' +
      '</span>';
  }

  // 쿨다운 때문에 이번 주기를 건너뛴 항목의 해제 안내. 지연 항목이 아니면 빈 문자열.
  function deferredHint(item) {
    if (!item || item.state !== "deferred") {
      return "";
    }
    var at = String(item.resume_at || "").replace("T", " ");
    var clock = at.length >= 16 ? at.slice(11, 16) : at;
    return clock ? clock + " 해제 예정" : "해제 대기";
  }

  function renderQueue(live) {
    var box = byId("liveQueueList");
    if (!box) {
      return;
    }
    var queue = (live && live.queue) || [];
    var deferred = (live && live.deferred) || [];
    var items = queue.concat(deferred);
    if (!items.length) {
      box.innerHTML = '<p class="muted">진행 중인 작업이 없습니다.</p>';
      return;
    }
    box.innerHTML = items.map(function (item) {
      var stopping = item.stopping === true;
      var isRunning = item.state === "running";
      var deferredUntil = deferredHint(item);
      var badge = stopping
        ? '<span class="badge">정지 중</span>'
        : (isRunning
          ? '<span class="badge">진행</span>'
          : (deferredUntil
            ? '<span class="badge" title="' + esc(deferredUntil) + '">지연</span>'
            : '<span class="badge">대기</span>'));
      var stopBtn = (stopping || deferredUntil)
        ? ""
        : '<button class="btn btn-sm danger" type="button" data-stop-id="' + esc(item.id) +
          '" title="수집 정지">■</button>';
      return '<div class="queue-item">' +
        (isRunning ? '<span class="mini-spinner"></span>' : '') +
        '<span class="queue-name">' + esc(item.name || item.id) + '</span>' +
        (isRunning ? queueProgress(item) : '') +
        badge + stopBtn + '</div>';
    }).join("");
  }

  function bindQueueStop() {
    var box = byId("liveQueueList");
    if (!box) {
      return;
    }
    box.addEventListener("click", function (event) {
      var button = event.target.closest ? event.target.closest("[data-stop-id]") : null;
      if (!button) {
        return;
      }
      event.stopPropagation();
      window.API.stopSource(button.getAttribute("data-stop-id")).then(function () {
        if (window.Toast && window.Toast.show) {
          window.Toast.show("수집 정지를 요청했습니다.", "info");
        }
        refresh();
      }).catch(function (error) {
        if (window.Toast && window.Toast.show) {
          window.Toast.show(error.message || "정지 요청 실패", "error");
        }
      });
    });
  }

  function renderNextScheduled(live) {
    var next = (live && live.next) || [];
    var first = next[0];
    var valueEl = byId("nextScheduledValue");
    var metaEl = byId("nextScheduledMeta");
    if (!valueEl) {
      return;
    }
    if (!first) {
      valueEl.textContent = "-";
      if (metaEl) {
        metaEl.textContent = "예약된 소스가 없습니다.";
      }
      return;
    }
    valueEl.textContent = fmtRemaining(first.due_in || 0);
    var running = (first.state === "running");
    if (metaEl) {
      metaEl.textContent = (first.name || "") +
        (first.label ? " · " + first.label : "") +
        (running ? " (진행 중)" : "");
    }
  }

  function renderActiveSources(live) {
    var valueEl = byId("activeSourcesValue");
    var metaEl = byId("activeSourcesMeta");
    if (!valueEl) {
      return;
    }
    valueEl.textContent = String(live.active_sources || 0);
    if (metaEl) {
      metaEl.textContent = "자동 " + (live.active_sources || 0) +
        " · 수동 " + (live.manual_sources || 0) +
        " · 전체 " + (live.total_sources || 0);
    }
  }

  function renderErrors(live) {
    var valueEl = byId("unresolvedErrorsValue");
    if (!valueEl) {
      return;
    }
    var count = live.unresolved_errors || 0;
    valueEl.textContent = String(count);
    valueEl.classList.toggle("danger", count > 0);
    var card = byId("widgetErrors");
    if (card) {
      card.classList.toggle("widget-clickable", true);
    }
  }

  function renderProfiles(live) {
    var box = byId("profileCooldownList");
    if (!box) {
      return;
    }
    var profiles = (live && live.profiles) || [];
    if (!profiles.length) {
      box.innerHTML = '<p class="muted">쿨다운 중인 프로파일 없음</p>';
      return;
    }
    box.innerHTML = profiles.map(function (p) {
      var ratio = Math.round((p.usage_ratio || 0) * 100);
      var cooling = p.cooldown_seconds > 0;
      var statusText = cooling
        ? "쿨다운 " + fmtDuration(p.cooldown_seconds)
        : (p.probe_pending ? "프로브 대기" : "정상");
      var statusClass = cooling ? "danger" : "";
      return '<div class="profile-row">' +
        '<div class="profile-top">' +
        '<span>' + esc(p.name || ("#" + p.id)) +
        (p.site ? ' <span class="muted">(' + esc(p.site) + ")</span>" : "") + "</span>" +
        '<span class="badge ' + statusClass + '">' + esc(statusText) + "</span>" +
        "</div>" +
        '<div class="progress-bar"><div class="progress-fill" style="width:' + ratio +
        '%"></div></div>' +
        '<div class="muted" style="font-size:11px;margin-top:4px">사용 ' +
        (p.recent_usage_count || 0) + " / 한도 " + (p.learned_capacity || 0) +
        (p.last_error_kind ? " · " + esc(p.last_error_kind) : "") + "</div>" +
        "</div>";
    }).join("");
  }

  function renderHotPicks(live) {
    var track = byId("hotPicksTrack");
    if (!track) {
      return;
    }
    var picks = (live && live.hot_picks) || [];
    if (!picks.length) {
      track.innerHTML = '<p class="muted">표시할 항목이 없습니다.</p>';
      return;
    }
    track.innerHTML = picks.map(function (p) {
      // 원격(기기 토큰)에서는 `<img src>` 가 401 이라 공용 클라이언트가 blob 으로 물려준다.
      return '<a class="hot-card" href="#" data-source-id="' + p.source_id + '">' +
        '<img class="hot-thumb" loading="lazy" data-media-path="' + esc(p.thumbnail) +
        '" alt="' + esc(p.name || "") + '" onerror="this.style.opacity=0.2">' +
        '<div class="hot-meta"><span class="hot-name">' + esc(p.name || "") + "</span>" +
        '<span class="muted">' + (p.image_count || 0) + "개</span></div></a>";
    }).join("");
    if (window.API && window.API.attachImages) {
      window.API.attachImages(track);
    }
  }

  // 처음 렌더는 기준선만 잡는다 — 과거 알림을 새 것처럼 띄우지 않는다.
  var seenAlertKeys = null;

  function alertKey(alert) {
    return String(alert.id) + "|" + String(alert.last_at || "");
  }

  function renderAlerts(live) {
    var box = byId("alertHistoryList");
    if (!box) {
      return;
    }
    var alerts = (live && live.recent_alerts) || [];
    var keys = alerts.map(alertKey);
    if (seenAlertKeys) {
      alerts.forEach(function (alert, index) {
        if (seenAlertKeys.indexOf(keys[index]) === -1 && window.Toast) {
          window.Toast.show(
            alert.message || "새 알림",
            alert.level === "ERROR" ? "error" : "info"
          );
        }
      });
    }
    seenAlertKeys = keys;
    if (!alerts.length) {
      box.innerHTML = '<p class="muted">알림 없음</p>';
      return;
    }
    box.innerHTML = alerts.map(function (a) {
      var cls = a.level === "ERROR" ? "error" : (a.status === "resolved" ? "done" : "");
      var ts = (a.last_at || "").replace("T", " ").slice(0, 19);
      return '<div class="alert-item ' + cls + '">' +
        esc(a.message || "") +
        '<span class="alert-ts">' + esc(ts) + "</span></div>";
    }).join("");
  }

  // --------------------------------------------------------- Quick links
  var DEFAULT_LINKS = [
    { label: "X (Twitter)", url: "https://x.com" },
    { label: "Pixiv", url: "https://www.pixiv.net" },
    { label: "Bluesky", url: "https://bsky.app" },
    { label: "Tumblr", url: "https://www.tumblr.com" }
  ];

  function sourceOpenUrl(source) {
    var site = String((source && source.site) || "").toLowerCase();
    var key = String((source && source.key) || "").replace(/^@/, "");
    var pair = key.match(/^([A-Za-z0-9_]{1,15})\s*\(\s*(\d+)\s*\)$/);
    if (site === "twitter" || site === "x") {
      if (pair) return "https://x.com/" + pair[1];
      if (/^\d+$/.test(key)) return "https://x.com/i/user/" + key;
    }
    return (source && source.url) || "";
  }

  function renderQuickLinks() {
    var box = byId("quickLinksList");
    if (!box) {
      return;
    }
    var links = DEFAULT_LINKS.slice();
    state.sources.slice(0, 2).forEach(function (source) {
      var url = sourceOpenUrl(source);
      if (url) {
        links.unshift({ label: source.name || url, url: url });
      }
    });
    box.innerHTML = links.slice(0, 5).map(function (link) {
      return '<a class="quick-link" href="' + esc(link.url) +
        '" target="_blank" rel="noopener">' + esc(link.label) +
        "<span>↗</span></a>";
    }).join("");
  }

  function setupDiscord() {
    var link = byId("discordLink");
    if (!link) {
      return;
    }
    var url = (window.AppSettings && window.AppSettings.discordUrl) || "";
    if (url) {
      link.href = url;
      link.classList.remove("disabled");
    } else {
      link.href = "https://discord.com";
    }
  }

  function renderLive(live) {
    state.live = live;
    renderMaster(live);
    renderTrend(live);
    renderQueue(live);
    renderNextScheduled(live);
    renderActiveSources(live);
    renderErrors(live);
    renderProfiles(live);
    renderHotPicks(live);
    renderAlerts(live);
  }

  function loadLive() {
    return window.API.getDashboardLive().then(function (live) {
      renderLive(live);
    }).catch(function () {});
  }

  // SSE: 대시보드/감시 이벤트를 밀어받는다. 연결 중에는 폴링을 건너뛴다(배터리/대역폭).
  var eventStream = null;
  var eventStreamLive = false;

  function startEventStream() {
    if (!window.API.openEventStream) {
      return;
    }
    eventStream = window.API.openEventStream({
      onOpen: function () {
        eventStreamLive = true;
      },
      onClose: function () {
        eventStreamLive = false;
      },
      onEvent: function (name, payload) {
        if (name === "dashboard" && payload) {
          renderLive(payload);
        } else if (name === "watcher" && window.Watcher && window.Watcher.refreshStatus) {
          window.Watcher.refreshStatus();
        }
      }
    });
  }

  // --------------------------------------------------- Recommendation widget
  function refreshRecommend() {
    var meta = byId("recommendWidgetMeta");
    if (!meta) {
      return;
    }
    window.API.getRecommendStatus().then(function (stats) {
      var last = stats.last_indexed_at
        ? String(stats.last_indexed_at).replace("T", " ").slice(0, 16)
        : "없음";
      meta.textContent = "색인 " + (stats.indexed_posts || 0) + "건 · 소스 " +
        (stats.indexed_sources || 0) + "개 · 마지막 색인 " + last;
    }).catch(function () {
      meta.textContent = "색인 정보를 불러오지 못했습니다.";
    });
  }

  function openRecommend() {
    window.open("/recommend", "_blank", "noopener");
  }

  // ------------------------------------------------------- Interactions
  function quickDownload() {
    var input = byId("quickUrlInput");
    var btn = byId("quickDownloadBtn");
    var status = byId("quickStatus");
    var url = input ? input.value.trim() : "";
    var idleStatus = "DB에 등록하지 않고 즉시 1회 수집합니다.";
    if (!url) {
      if (status) {
        status.textContent = idleStatus;
      }
      if (window.Toast) {
        window.Toast.show("수집할 URL을 입력하세요.", "error");
      }
      if (input) {
        input.focus();
      }
      return;
    }
    if (btn) {
      btn.disabled = true;
      btn.textContent = "수집 중…";
      btn.setAttribute("aria-busy", "true");
    }
    if (status) {
      status.textContent = "수집 중…";
    }
    window.API.quickDownload({ url: url }).then(function (result) {
      var ok = result && result.ok;
      var count = result && result.yaml_count ? "YAML " + result.yaml_count : "";
      var firstError = result && result.errors && result.errors.length ? result.errors[0] : "";
      var msg = ok
        ? "빠른 수집 완료" + (count ? " · " + count : "")
        : "빠른 수집 실패" + (firstError ? " · " + firstError : "");
      if (status) {
        status.textContent = idleStatus;
      }
      if (window.Toast) {
        window.Toast.show(msg, ok ? "success" : "error");
      }
      if (input && ok) {
        input.value = "";
      }
    }).catch(function (error) {
      if (status) {
        status.textContent = idleStatus;
      }
      if (window.Toast) {
        window.Toast.show(error.message || "빠른 수집 실패", "error");
      }
    }).finally(function () {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "수집";
        btn.removeAttribute("aria-busy");
      }
    });
  }

  function bindControls() {
    var recommendBtn = byId("recommendOpenBtn");
    if (recommendBtn) {
      recommendBtn.addEventListener("click", openRecommend);
    }
    var quickBtn = byId("quickDownloadBtn");
    if (quickBtn) {
      quickBtn.addEventListener("click", quickDownload);
    }
    var quickInput = byId("quickUrlInput");
    if (quickInput) {
      quickInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          quickDownload();
        }
      });
    }
    var schedToggle = byId("masterSchedulerToggle");
    if (schedToggle) {
      schedToggle.addEventListener("change", function () {
        window.API.schedulerToggle(schedToggle.checked).then(function () {
          loadLive();
        }).catch(function (error) {
          schedToggle.checked = !schedToggle.checked;
          if (window.Toast) {
            window.Toast.show(error.message || "전환 실패", "error");
          }
        });
      });
    }
    var watchToggle = byId("masterWatcherToggle");
    if (watchToggle) {
      watchToggle.addEventListener("change", function () {
        window.API.watcherToggle(watchToggle.checked).then(function () {
          loadLive();
        }).catch(function (error) {
          watchToggle.checked = !watchToggle.checked;
          if (window.Toast) {
            window.Toast.show(error.message || "전환 실패", "error");
          }
        });
      });
    }
    var trendButtons = document.querySelectorAll("[data-trend]");
    Array.prototype.forEach.call(trendButtons, function (button) {
      button.addEventListener("click", function () {
        Array.prototype.forEach.call(trendButtons, function (b) {
          b.classList.toggle("active", b === button);
        });
        state.trendMode = button.dataset.trend === "monthly" ? "monthly" : "daily";
        if (state.live) {
          renderTrend(state.live);
        }
      });
    });
    var errCard = byId("widgetErrors");
    if (errCard) {
      function openLogs() {
        if (window.Router && window.Router.go) {
          window.Router.go("log");
        } else if (window.Nav && window.Nav.switchPage) {
          window.Nav.switchPage("log");
        }
      }
      errCard.addEventListener("click", openLogs);
      errCard.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openLogs();
        }
      });
    }
    var hotTrack = byId("hotPicksTrack");
    if (hotTrack) {
      hotTrack.addEventListener("click", function (event) {
        var card = event.target.closest ? event.target.closest(".hot-card") : null;
        if (!card) {
          return;
        }
        event.preventDefault();
        var sourceId = parseInt(card.dataset.sourceId, 10);
        var match = state.sources.filter(function (s) { return s.id === sourceId; })[0];
        if (match && window.Modals && window.Modals.openSource) {
          window.Modals.openSource(match);
        } else if (window.Router && window.Router.go) {
          window.Router.go("db");
        } else if (window.Nav) {
          window.Nav.switchPage("db");
        }
      });
    }
  }

  function init() {
    var select = byId("kdeSourceSelect");
    if (select) {
      select.addEventListener("change", function () {
        loadKde(parseInt(select.value, 10));
      });
    }
    setupServerModeButton();
    setupDiscord();
    bindControls();
    bindQueueStop();
    loadSources().then(renderQuickLinks);
    loadLive();
    startEventStream();
    refreshRecommend();
    if (!state.liveTimer) {
      state.liveTimer = window.setInterval(function () {
        if (document.hidden || eventStreamLive) {
          return;
        }
        loadLive();
      }, 4000);
    }
  }

  window.Home = {
    init: init,
    refresh: function () {
      loadLive();
      refreshRecommend();
    },
    reload: loadSources
  };
})(window, document);
