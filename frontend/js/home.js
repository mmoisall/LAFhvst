(function (window, document) {
  "use strict";

  var state = {
    sources: [],
    selected: null,
    statusTimer: null,
    liveTimer: null,
    clockTimer: null,
    activityTimer: null,
    trendMode: "daily",
    recentSort: "posted",
    recentItems: [],
    recentPool: [],
    recentWanted: 0,
    recentFetch: 0,
    recentPage: 0,
    recentTotal: 0,
    recentExhausted: false,
    recentFilling: false,
    recentResizeTimer: null,
    recentResizeBound: false,
    postMedia: {},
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

  // Only http(s) links become anchors — a source's url is external data.
  function safeUrl(value) {
    var url = String(value || "").trim();
    return /^https?:\/\//i.test(url) ? url : "";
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

  function fmtNumber(value) {
    return String(Math.round(Number(value) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }

  // 시계 표기(경과·평소 소요). 분을 넘기면 시:분:초로 늘어난다.
  function fmtShortClock(totalSeconds) {
    var total = Math.max(0, Math.round(Number(totalSeconds) || 0));
    var minutes = Math.floor(total / 60);
    var rest = total % 60;
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    if (minutes < 60) {
      return minutes + ":" + pad(rest);
    }
    return Math.floor(minutes / 60) + ":" + pad(minutes % 60) + ":" + pad(rest);
  }

  // 사이트 아이콘. 칩 렌더러는 db.js 하나만 둔다(번들 아이콘 → 라이브 파비콘 → 글자 배지
  // 순서의 폴백을 그쪽이 이미 처리한다). 여기서는 화면마다 마크업이 갈라지지 않게 감싼다.
  function siteChip(site, url) {
    var name = String(site || "").trim();
    if (!name) {
      return "";
    }
    if (window.DBExplorer && window.DBExplorer.siteChipHtml) {
      return window.DBExplorer.siteChipHtml(name, url);
    }
    return '<span class="site-chip">' + esc(name) + "</span>";
  }

  function parseStamp(value) {
    if (!value) {
      return null;
    }
    var text = String(value).replace(" ", "T");
    var date = new Date(text);
    return isNaN(date.getTime()) ? null : date;
  }

  // 타임라인 시각은 "방금/12분 전/어제 18:20" 으로 줄인다. 오늘 것만 시계를 보여준다.
  function fmtWhen(value) {
    var date = parseStamp(value);
    if (!date) {
      return "-";
    }
    var now = new Date();
    var diff = Math.floor((now.getTime() - date.getTime()) / 1000);
    if (diff >= 0 && diff < 60) {
      return "방금";
    }
    if (diff >= 60 && diff < 3600) {
      return Math.floor(diff / 60) + "분 전";
    }
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    var clock = pad(date.getHours()) + ":" + pad(date.getMinutes());
    if (date.toDateString() === now.toDateString()) {
      return clock;
    }
    if (diff >= 0 && diff < 6 * 86400) {
      return Math.floor(diff / 86400) + "일 전";
    }
    return (date.getMonth() + 1) + "/" + date.getDate();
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

  // 히트맵 색은 테마 토큰을 따른다: 낮은 값 = --panel-2, 높은 값 = --accent 사이 선형 보간.
  // (구버전 하드코딩 다크 팔레트는 폴백으로만 남긴다 — 밝은 테마에서 판이 까맣게 뜨던 원인)
  var HEAT_FALLBACK_LOW = [17, 24, 39];
  var HEAT_FALLBACK_HIGH = [249, 115, 22];
  // 마지막으로 그린 KDE 데이터. 테마가 바뀌면 같은 데이터로 다시 칠한다.
  var lastKdeData = null;

  function parseColorTuple(value) {
    var text = String(value == null ? "" : value).trim();
    if (!text) {
      return null;
    }
    var hex = text.match(/^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/);
    if (hex) {
      var body = hex[1];
      if (body.length === 3) {
        body = body.charAt(0) + body.charAt(0) + body.charAt(1) + body.charAt(1) +
          body.charAt(2) + body.charAt(2);
      }
      return [
        parseInt(body.slice(0, 2), 16),
        parseInt(body.slice(2, 4), 16),
        parseInt(body.slice(4, 6), 16)
      ];
    }
    var rgb = text.match(/^rgba?\(\s*([0-9.]+)[\s,]+([0-9.]+)[\s,]+([0-9.]+)/i);
    if (rgb) {
      var parts = [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])];
      if (parts.every(function (part) { return isFinite(part); })) {
        return parts.map(function (part) { return Math.round(part); });
      }
    }
    return null;
  }

  function heatPalette() {
    var fallback = { low: HEAT_FALLBACK_LOW, high: HEAT_FALLBACK_HIGH };
    if (typeof window.getComputedStyle !== "function" || !document.documentElement) {
      return fallback;
    }
    var style = window.getComputedStyle(document.documentElement);
    if (!style || typeof style.getPropertyValue !== "function") {
      return fallback;
    }
    return {
      low: parseColorTuple(style.getPropertyValue("--panel-2")) || HEAT_FALLBACK_LOW,
      high: parseColorTuple(style.getPropertyValue("--accent")) || HEAT_FALLBACK_HIGH
    };
  }

  function heatColor(value, palette) {
    var mix = palette || heatPalette();
    var a = Math.min(1, Math.max(0, value));
    var r = Math.round(mix.low[0] + (mix.high[0] - mix.low[0]) * a);
    var g = Math.round(mix.low[1] + (mix.high[1] - mix.low[1]) * a);
    var b = Math.round(mix.low[2] + (mix.high[2] - mix.low[2]) * a);
    return "rgb(" + r + "," + g + "," + b + ")";
  }

  function renderHeatmap(data) {
    var container = byId("kdeHeatmap");
    if (!container) {
      return;
    }
    lastKdeData = data;
    var palette = heatPalette();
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
          '" width="' + cell + '" height="' + cell + '" rx="3" fill="' + heatColor(value, palette) +
          '"><title>' + days[day] + " " + h + "시 · " + Math.round(value * 100) + "%</title></rect>");
      }
    }
    container.innerHTML = '<svg viewBox="0 0 ' + width + " " + height +
      '" class="kde-svg" preserveAspectRatio="xMinYMin meet">' + parts.join("") + "</svg>";
  }

  // 테마 전환 시 히트맵을 같은 데이터로 다시 칠한다. 색이 CSS 토큰에서 오므로 다시 읽어야
  // 하고, 다른 탭에서 바꾼 경우도 theme.js 가 이 이벤트를 쏜다.
  function bindThemeRefresh() {
    if (!document.addEventListener) {
      return;
    }
    document.addEventListener("lafhvst:themechange", function () {
      if (lastKdeData) {
        renderHeatmap(lastKdeData);
      }
    });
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
  function chip(text, tone, live) {
    return '<span class="home-chip' + (tone ? " is-" + tone : "") + '">' +
      (live ? '<i class="dot live"></i>' : "") + text + "</span>";
  }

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
      watchEl.title = watcher.available === false ? "playwright 미설치" : "";
    }
    var deferred = (live && live.deferred) || [];
    var chips = byId("nowChips");
    if (chips) {
      var parts = [
        chip(
          "스케줄러 " + (sched.enabled ? "가동" : "정지"),
          sched.enabled ? "accent" : "",
          sched.enabled
        ),
        chip("<b>" + (sched.running || 0) + "</b> / " + (sched.maxConcurrency || 0) + " 동시 실행", ""),
        chip(
          "감시자 " + (watcher.running ? "켜짐" : "꺼짐") +
            (watcher.available === false ? " (미설치)" : ""),
          watcher.running ? "ok" : ""
        ),
        chip(
          "지연 <b>" + deferred.length + "</b>",
          deferred.length ? "warn" : ""
        )
      ];
      chips.innerHTML = parts.join("");
    }
    var status = byId("masterStatus");
    if (status) {
      status.textContent =
        "자동 " + (live.active_sources || 0) +
        " · 수동 " + (live.manual_sources || 0) +
        " · 전체 " + (live.total_sources || 0);
    }
    var summary = byId("nowSummary");
    if (summary) {
      summary.textContent = "소스 " + (live.total_sources || 0) + "개 · 실행 " +
        (live.running_sources || 0) + "개";
    }
  }

  // --------------------------------------------------------- Site slots
  function siteEntries(live) {
    var limits = ((live && live.scheduler) || {}).siteConcurrency || {};
    var running = ((live && live.scheduler) || {}).siteRunning || {};
    // 사이트별 소스 수와 다음 순번 — 게이지만 있으면 "0/1" 이 무슨 뜻인지 알 수 없다.
    var counts = {};
    ((live && live.site_counts) || []).forEach(function (row) {
      counts[String(row.site || "").toLowerCase()] = Number(row.count) || 0;
    });
    var nextDue = {};
    ((live && live.next) || []).forEach(function (row) {
      var key = String(row.site || "").toLowerCase();
      if (!key || nextDue[key] != null) {
        return; // next 는 due_in 오름차순이라 첫 값이 가장 이른 순번이다
      }
      nextDue[key] = Number(row.due_in);
    });
    return Object.keys(limits).sort().map(function (site) {
      return {
        site: site,
        cap: Number(limits[site]) || 0,
        used: Number(running[site]) || 0,
        sources: Number(counts[String(site).toLowerCase()]) || 0,
        due: nextDue[String(site).toLowerCase()]
      };
    });
  }

  function gauge(ratio, tone) {
    var width = Math.max(0, Math.min(100, Math.round((ratio || 0) * 100)));
    return '<span class="home-gauge' + (tone ? " is-" + tone : "") +
      '"><i style="width:' + width + '%"></i></span>';
  }

  function renderSiteSlots(live) {
    var box = byId("siteSlots");
    if (!box) {
      return;
    }
    var rows = siteEntries(live);
    if (!rows.length) {
      box.innerHTML = '<p class="muted home-empty">제한된 사이트가 없습니다.</p>';
      return;
    }
    box.innerHTML = rows.slice(0, 8).map(function (row) {
      var ratio = row.cap ? row.used / row.cap : 0;
      var meta = ["소스 " + fmtNumber(row.sources)];
      meta.push(row.due == null
        ? "다음 순번 없음"
        : (row.due > 0 ? fmtRemaining(row.due) : "곧 시작"));
      return '<div class="home-slot' + (row.used ? " is-busy" : "") + '"' +
        ' data-slot-site="' + esc(row.site) + '"' +
        ' role="button" tabindex="0"' +
        ' title="' + esc(row.site) + " · 동시 실행 " + row.used + "/" + (row.cap || "∞") +
        " · " + esc(meta.join(" · ")) + '">' +
        '<span class="home-slot-head">' + siteChip(row.site) +
        '<span class="home-slot-site">' + esc(row.site) + "</span></span>" +
        gauge(ratio, row.used ? "warn" : "cool") +
        '<span class="home-slot-num">' + row.used + "/" + (row.cap || "∞") + "</span>" +
        '<span class="home-slot-meta">' + esc(meta.join(" · ")) + "</span>" +
        "</div>";
    }).join("");
  }

  function renderBlocked(live) {
    var valueEl = byId("blockedValue");
    var metaEl = byId("blockedMeta");
    if (!valueEl) {
      return;
    }
    var deferred = (live && live.deferred) || [];
    valueEl.textContent = String(deferred.length);
    valueEl.classList.toggle("danger", deferred.length > 0);
    if (metaEl) {
      if (!deferred.length) {
        metaEl.textContent = "쿨다운으로 밀린 소스 없음";
      } else {
        var first = deferred[0];
        var resume = String(first.resume_at || "").replace("T", " ");
        metaEl.textContent = (first.name || "") + (resume ? " · " + resume.slice(11, 16) : "");
      }
    }
  }

  // --------------------------------------------------------- Trend chart
  // 축 라벨은 폭을 아끼려고 줄인다: 일간 2026-08-14 → 08-14, 월간 2026-08 → 26.08.
  function axisLabel(label, monthly) {
    var text = String(label || "");
    if (!text) {
      return "";
    }
    if (monthly) {
      var month = text.match(/^(\d{4})-(\d{2})/);
      return month ? month[1].slice(2) + "." + month[2] : text;
    }
    var day = text.match(/^(\d{4})-(\d{2})-(\d{2})/);
    return day ? day[2] + "-" + day[3] : text;
  }

  function renderTrend(live) {
    var trend = (live && live.trend) || {};
    var monthly = state.trendMode === "monthly";
    var rows = (monthly ? trend.monthly : trend.daily) || [];
    var keyField = monthly ? "month" : "date";
    var max = 1;
    rows.forEach(function (row) { max = Math.max(max, row.count || 0); });
    var runs = rows.reduce(function (acc, row) { return acc + (row.count || 0); }, 0);
    var files = rows.reduce(function (acc, row) { return acc + (row.files || 0); }, 0);
    var totalEl = byId("trendTotal");
    if (totalEl) {
      // 로그 폴백은 new_files 를 모른다 — "신규 0개"로 오독되지 않게 생략한다.
      totalEl.textContent = (monthly ? "최근 12개월 · " : "최근 30일 · ") +
        "실행 " + fmtNumber(runs) + "회" +
        (trend.source === "run_history" ? " · 신규 " + fmtNumber(files) + "개" : "");
    }
    var coverageEl = byId("trendCoverage");
    if (coverageEl && !monthly) {
      var activeDays = trend.active_days || 0;
      coverageEl.textContent = "값 있는 날 " + activeDays + "/" + rows.length + "일";
    } else if (coverageEl) {
      coverageEl.textContent = "";
    }
    // 로그 병합 집계로 폴백한 경우에만 안내한다. run_history 가 차면 사라진다.
    var noteEl = byId("trendNote");
    if (noteEl) {
      if (trend.source === "log") {
        noteEl.textContent = "아직 실행 이력이 없어 예전 로그 집계로 표시합니다. " +
          "로그는 같은 소스의 성공을 1행으로 합쳐 실행 단위 시계열이 없습니다 — " +
          "다음 수집부터 실행마다 1행이 쌓여 이 공백이 채워집니다.";
        noteEl.classList.remove("hidden");
      } else {
        noteEl.classList.add("hidden");
      }
    }
    var chart = byId("trendChart");
    if (!chart) {
      return;
    }
    if (!rows.length) {
      chart.innerHTML = '<p class="muted">데이터 없음</p>';
      return;
    }
    var bars = rows.map(function (row) {
      var count = row.count || 0;
      var h = count > 0 ? Math.max(4, Math.round((count / max) * 100)) : 2;
      var label = row[keyField] || "";
      var title = label + " · " + count + "회";
      if (row.files) {
        title += " · 신규 " + row.files + "개";
      }
      return '<div class="trend-bar' + (count ? "" : " zero") +
        '" style="height:' + h + '%" title="' + esc(title) + '"></div>';
    }).join("");
    // Y축: 최대/중간/0. 가운데 눈금이 양끝과 겹치면(최대가 1인 경우 등) 빈 칸으로 둔다.
    var midValue = Math.round(max / 2);
    var yTicks = [
      fmtNumber(max),
      midValue > 0 && midValue < max ? fmtNumber(midValue) : "",
      "0"
    ];
    // X축: 시작·중간·끝. 같은 지점을 두 번 쓰지 않는다(행이 1개면 시작 라벨만 남는다).
    var lastIndex = rows.length - 1;
    var seenIndex = {};
    var xTicks = [0, Math.floor(lastIndex / 2), lastIndex].map(function (index) {
      if (index < 0 || seenIndex[index]) {
        return "";
      }
      seenIndex[index] = true;
      return axisLabel((rows[index] || {})[keyField], monthly);
    });
    function axisSpans(ticks) {
      return ticks.map(function (tick) {
        return "<span>" + esc(tick) + "</span>";
      }).join("");
    }
    chart.innerHTML = '<div class="trend-plot">' +
      '<div class="trend-y-axis" aria-hidden="true">' + axisSpans(yTicks) + "</div>" +
      '<div class="trend-main">' +
      '<div class="trend-bars">' + bars + "</div>" +
      '<div class="trend-x-axis" aria-hidden="true">' + axisSpans(xTicks) + "</div>" +
      "</div></div>";
  }

  // ------------------------------------------------- 접힘 묶음(구성/분포)
  // `site` 는 사이트 분포 줄에서만 넘어온다(주기 구성 줄은 라벨이 사이트가 아니다).
  function barRow(label, value, max, tone, site) {
    var ratio = max ? value / max : 0;
    return '<div class="home-bar-row">' +
      '<span class="home-bar-label">' + (site ? siteChip(site) : "") + esc(label) + "</span>" +
      gauge(ratio, tone || "cool") +
      '<span class="home-bar-num">' + fmtNumber(value) + "</span>" +
      "</div>";
  }

  function renderComposition(live) {
    var cycles = (live && live.cycle_counts) || {};
    var smart = Number(cycles.smart) || 0;
    var fixed = Number(cycles.fixed) || 0;
    var manual = Number(cycles.manual) || 0;
    var max = Math.max(smart, fixed, manual, 1);
    var box = byId("cycleBars");
    if (box) {
      box.innerHTML =
        barRow("지능형", smart, max, "ok") +
        barRow("고정", fixed, max, "warn") +
        barRow("수동", manual, max, "cool");
    }
    var meta = byId("compositionMeta");
    if (meta) {
      meta.textContent = "지능형 " + smart + " · 고정 " + fixed + " · 수동 " + manual;
    }
    var activeMeta = byId("activeSourcesMeta");
    if (activeMeta) {
      activeMeta.textContent = "자동 수집 대상 " + (live.active_sources || 0) +
        " / 전체 " + (live.total_sources || 0);
    }
  }

  function renderSites(live) {
    var rows = (live && live.site_counts) || [];
    var box = byId("siteBars");
    var meta = byId("sitesMeta");
    if (!box) {
      return;
    }
    if (!rows.length) {
      box.innerHTML = '<p class="muted home-empty">등록된 사이트가 없습니다.</p>';
      if (meta) {
        meta.textContent = "-";
      }
      return;
    }
    var max = rows.reduce(function (acc, row) { return Math.max(acc, row.count || 0); }, 1);
    box.innerHTML = rows.map(function (row) {
      return barRow(row.site || "기타", row.count || 0, max, "", row.site);
    }).join("");
    if (meta) {
      meta.textContent = "상위 " + rows.length + "개 사이트";
    }
  }

  // -------------------------------------------------------- Live queue
  // --------------------------------------------------- 실행 행: 시계형 게이지
  // 항목 수를 아는 실행은 드물다(대부분 expected=0). 그때는 서버가 "평소 소요 대비 경과"를
  // percent 로 내려준다. 둘 다 없을 때만 무한 회전으로 떨어뜨린다 — 예전 76px 막대는
  // 진행률도 경과도 없어서 행마다 같은 그림이었다.
  function queueRing(item) {
    var percent = (item.percent == null) ? null : Math.max(0, Math.min(99, item.percent));
    var indeterminate = percent == null;
    var pct = indeterminate ? 25 : percent;
    return '<span class="queue-ring' + (indeterminate ? " is-indeterminate" : "") +
      '" style="--pct:' + pct + '">' +
      (indeterminate ? "" : '<span class="queue-ring-text">' + pct + "%</span>") +
      "</span>";
  }

  // 행 아랫줄: 받은 수 · 경과 · 남은 시간 · 평소 소요.
  function queueFacts(item) {
    var facts = [];
    var downloaded = Number(item.downloaded) || 0;
    var expected = Number(item.expected) || 0;
    facts.push(expected ? "↓ " + downloaded + " / " + expected : "↓ " + downloaded + "개");
    if (item.elapsed != null) {
      facts.push({ text: fmtShortClock(item.elapsed) + " 경과", clock: true });
    }
    if (item.eta != null) {
      facts.push("약 " + fmtRemaining(item.eta).replace(" 남음", "") + " 남음");
    } else if (item.typical_seconds) {
      facts.push("평소 " + fmtShortClock(item.typical_seconds));
    }
    return '<span class="queue-meta">' + facts.map(function (fact) {
      var text = typeof fact === "string" ? fact : fact.text;
      var attr = typeof fact === "string" ? "" : ' data-elapsed-label="1"';
      return "<span" + attr + ">" + esc(text) + "</span>";
    }).join("") + "</span>";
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
      // 아이콘은 이름 앞에 둔다. 트위터 아이콘(✕)이 '진행'·'정지' 버튼 옆에 붙으면 닫기 버튼으로 읽힌다.
      var head = '<span class="queue-line">' +
        siteChip(item.site) +
        '<span class="queue-name">' + esc(item.name || item.id) + "</span></span>";
      var body = isRunning
        ? queueFacts(item)
        : (deferredUntil
          ? '<span class="queue-meta"><span>' + esc(deferredUntil) + "</span></span>"
          : "");
      return '<div class="queue-item' + (isRunning ? " is-live" : "") + '"' +
        ' data-source-id="' + esc(item.id) + '"' +
        (isRunning ? ' data-elapsed="' + (item.elapsed || 0) + '"' : "") +
        (isRunning && item.typical_seconds
          ? ' data-typical="' + item.typical_seconds + '"'
          : "") +
        (isRunning && item.eta != null ? ' data-eta="' + item.eta + '"' : "") +
        ' role="button" tabindex="0"' +
        ' title="' + esc(item.name || item.id) + ' — 소스 요약 보기">' +
        (isRunning ? queueRing(item) : '<span class="queue-ring is-idle"></span>') +
        '<span class="queue-main">' + head + body + "</span>" +
        badge + stopBtn + "</div>";
    }).join("");
  }

  // 서버 스냅숏은 3초 간격이다. 그 사이에 시계가 멈춰 보이면 "안 도는 것"처럼 읽히므로
  // 1초마다 제자리에서 숫자만 올린다(마크업을 다시 만들지 않아 포커스가 유지된다).
  function tickQueueClocks() {
    var box = byId("liveQueueList");
    if (!box || document.hidden) {
      return;
    }
    var rows = box.querySelectorAll(".queue-item[data-elapsed]");
    for (var i = 0; i < rows.length; i += 1) {
      var row = rows[i];
      var elapsed = (parseInt(row.getAttribute("data-elapsed"), 10) || 0) + 1;
      row.setAttribute("data-elapsed", String(elapsed));
      var label = row.querySelector("[data-elapsed-label]");
      if (label) {
        label.textContent = fmtShortClock(elapsed) + " 경과";
      }
      var typical = parseInt(row.getAttribute("data-typical"), 10) || 0;
      var ring = row.querySelector(".queue-ring");
      if (!ring || !typical || ring.classList.contains("is-indeterminate")) {
        continue;
      }
      var percent = Math.max(0, Math.min(99, Math.round((elapsed * 100) / typical)));
      ring.style.setProperty("--pct", percent);
      var text = ring.querySelector(".queue-ring-text");
      if (text) {
        text.textContent = percent + "%";
      }
    }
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
    // due_in 은 0 에서 잘린다(이미 지난 소스). "0초 남음" 은 오독되므로 "지금" 으로 쓴다.
    var seconds = Number(first.due_in) || 0;
    valueEl.textContent = seconds > 0 ? fmtRemaining(seconds) : "지금";
    var running = (first.state === "running");
    if (metaEl) {
      metaEl.innerHTML = (first.site ? siteChip(first.site) + " " : "") +
        esc(first.name || "") +
        (first.label ? " · " + esc(first.label) : "") +
        (running ? " (진행 중)" : "");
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
    var meta = byId("profilesMeta");
    var profiles = (live && live.profiles) || [];
    if (meta) {
      meta.textContent = profiles.length ? profiles.length + "개 쿨다운/대기" : "정상";
    }
    if (!box) {
      return;
    }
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
        (p.site ? " " + siteChip(p.site) : "") + "</span>" +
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

  // ------------------------------------------------------ 최근 수집 타일
  // 정렬은 두 가지다: posted(게시일 최신순) / collected(방금 내려받은 순). 게시일 하나만
  // 쓰면, 날짜를 못 읽어 파일 mtime 으로 채워진 행이 "최신" 자리를 차지한다.
  var RECENT_SORT_STORAGE = "laf.home.recentSort";

  function readRecentSort() {
    try {
      return window.localStorage.getItem(RECENT_SORT_STORAGE) === "collected"
        ? "collected"
        : "posted";
    } catch (error) {
      return "posted";
    }
  }

  function recentWhen(item) {
    if (state.recentSort === "collected" && item.collected_at) {
      return item.collected_at;
    }
    return item.posted_at;
  }

  // 타일 수는 "행을 꽉 채우는" 열 배수로 받는다. 18칸을 5열에 넣으면 마지막 줄이 3칸만 차
  // 빈자리가 남는다. 열 수는 auto-fill 이라 폭마다 다르므로 렌더 직전에 잰다.
  var RECENT_TILES = 18;
  var RECENT_TILES_MAX = 60; // /api/home/recent limit 상한
  var RECENT_SPARE = 6; // 썸네일 깨짐으로 빈 칸이 생길 때 메울 예비분

  function recentColumns() {
    var box = byId("recentTiles");
    var tracks = box
      ? String(window.getComputedStyle(box).gridTemplateColumns || "").trim()
      : "";
    var count = tracks ? tracks.split(/\s+/).length : 0;
    return count > 0 ? count : 5;
  }

  // 5열·18칸 → 20칸(4줄), 3열 → 18칸(6줄). 상한(60)을 넘지 않는다.
  function recentTarget() {
    var cols = recentColumns();
    return Math.min(RECENT_TILES_MAX, Math.ceil(RECENT_TILES / cols) * cols);
  }

  function recentTileMarkup(item, index) {
    // 원격(기기 토큰)에서는 `<img src>` 가 401 이라 공용 클라이언트가 blob 으로 물려준다.
    return '<a class="home-tile" href="#" data-tile-index="' + index +
      '" title="' + esc(item.uploader || item.site) + '">' +
      '<img loading="lazy" alt="" data-media-path="' + esc(item.thumbnail) + '">' +
      (item.media_count > 1
        ? '<span class="home-tile-count">' + item.media_count + "</span>"
        : "") +
      '<span class="home-tile-meta">' +
      '<span class="home-tile-site">' + siteChip(item.site) + "</span>" +
      '<span class="home-tile-time">' + esc(fmtWhen(recentWhen(item))) + "</span>" +
      "</span></a>";
  }

  // 정렬 기준은 토글 버튼 하나가 보여준다. 라벨은 두 글자짜리 현재 기준이고, 메타는 건수만 센다.
  function syncRecentSortToggle() {
    var toggle = byId("recentSortToggle");
    if (!toggle) {
      return;
    }
    var collected = state.recentSort === "collected";
    toggle.classList.toggle("active", collected);
    toggle.setAttribute("aria-pressed", collected ? "true" : "false");
    toggle.title = collected
      ? "수집순 · 내려받은 시각 기준 (클릭하면 게시순)"
      : "게시순 · 게시일 최신 기준 (클릭하면 수집순)";
    var label = byId("recentSortLabel");
    if (label) {
      label.textContent = collected ? "수집순" : "게시순";
    }
  }

  function syncRecentMeta() {
    var meta = byId("recentMeta");
    if (meta) {
      var shown = state.recentItems.length;
      meta.textContent = shown ? shown + "건" : "";
    }
    syncRecentSortToggle();
  }

  // 한 페이지 = 행을 꽉 채운 타일 묶음. 서버가 준 전체 건수로 페이지 수를 만든다 —
  // "다음"이 언제 끝인지 알아야 마지막 페이지에서 멈출 수 있다.
  function recentPageCount(total) {
    var size = state.recentWanted || recentTarget();
    var count = typeof total === "number" ? total : state.recentTotal || 0;
    return Math.max(1, Math.ceil(count / size));
  }

  function syncRecentPager() {
    var pager = byId("recentPager");
    if (!pager) {
      return;
    }
    var pages = recentPageCount();
    pager.hidden = pages <= 1;
    var label = byId("recentPageMeta");
    if (label) {
      label.textContent = state.recentPage + 1 + " / " + pages + " 페이지";
    }
    var prev = byId("recentPrev");
    if (prev) {
      prev.disabled = state.recentPage <= 0;
    }
    var next = byId("recentNext");
    if (next) {
      next.disabled = state.recentPage >= pages - 1;
    }
  }

  function goRecentPage(page) {
    if (page < 0 || page > recentPageCount() - 1 || page === state.recentPage) {
      return;
    }
    loadRecent(undefined, page).then(function () {
      // 페이지를 넘기면 새 타일은 위쪽에 그려진다. 지금 위치에서 보이지 않으면 끌어 올린다.
      var box = byId("recentTiles");
      if (box && box.getBoundingClientRect().top < 0) {
        box.scrollIntoView({ block: "start", behavior: "smooth" });
      }
    });
  }

  function paintRecentTiles() {
    var box = byId("recentTiles");
    if (!box) {
      return;
    }
    box.innerHTML = state.recentItems.map(recentTileMarkup).join("");
    if (window.API && window.API.attachImages) {
      window.API.attachImages(box);
    }
    watchRecentThumbs(box);
  }

  // 썸네일이 깨지면 그 타일은 빈 상자로 남는다. 실패한 칸은 걷어내고 다음 항목으로 메운다.
  function watchRecentThumb(img) {
    if (!img || img.getAttribute("data-recent-watch")) {
      return;
    }
    img.setAttribute("data-recent-watch", "1");
    img.addEventListener("error", function () {
      dropRecentTile(img);
    });
  }

  function watchRecentThumbs(root) {
    Array.prototype.forEach.call(
      root.querySelectorAll("img[data-media-path]"),
      watchRecentThumb
    );
  }

  function reindexRecentTiles() {
    var box = byId("recentTiles");
    if (!box) {
      return;
    }
    Array.prototype.forEach.call(box.querySelectorAll(".home-tile"), function (tile, index) {
      tile.setAttribute("data-tile-index", index);
    });
  }

  function appendRecentTile(item) {
    var box = byId("recentTiles");
    if (!box) {
      return;
    }
    box.insertAdjacentHTML("beforeend", recentTileMarkup(item, state.recentItems.length));
    state.recentItems.push(item);
    var tile = box.lastElementChild;
    var img = tile ? tile.querySelector("img[data-media-path]") : null;
    if (img) {
      watchRecentThumb(img);
      if (window.API && window.API.attachImage) {
        window.API.attachImage(img);
      }
    }
  }

  function dropRecentTile(img) {
    var tile = img && img.closest ? img.closest(".home-tile") : null;
    // 이미 걷어낸 타일의 늦은 error 는 무시한다. 다시 그린 뒤 살아 있는 목록에서 엉뚱한
    // 항목을 지우면 타일과 state.recentItems 의 대응이 어긋나 클릭이 다른 게시물을 연다.
    if (!tile || !tile.parentNode) {
      return;
    }
    var index = parseInt(tile.getAttribute("data-tile-index"), 10);
    if (!isNaN(index)) {
      state.recentItems.splice(index, 1);
    }
    if (tile.parentNode) {
      tile.parentNode.removeChild(tile);
    }
    reindexRecentTiles();
    var spare = state.recentPool.shift();
    if (spare) {
      appendRecentTile(spare);
      syncRecentMeta();
      return;
    }
    syncRecentMeta();
    // 예비분까지 소진했고 서버가 더 줄 수 있으면 상한 안에서 한 번 더 크게 받아 다시 그린다.
    if (
      !state.recentFilling &&
      state.recentItems.length < state.recentWanted &&
      state.recentFetch < RECENT_TILES_MAX &&
      !state.recentExhausted
    ) {
      loadRecent(Math.min(RECENT_TILES_MAX, state.recentFetch + state.recentWanted));
    }
  }

  function renderRecent(items, wanted) {
    var box = byId("recentTiles");
    var empty = byId("recentEmpty");
    if (!box) {
      return;
    }
    var target = wanted || recentTarget();
    state.recentWanted = target;
    state.recentItems = items.slice(0, target);
    state.recentPool = items.slice(target);
    if (empty) {
      empty.hidden = items.length > 0;
      if (!items.length) {
        empty.textContent = "최근 수집 항목이 없습니다.";
      }
    }
    syncRecentMeta();
    if (!items.length) {
      box.innerHTML = "";
      syncRecentPager();
      return;
    }
    paintRecentTiles();
    syncRecentPager();
  }

  function loadRecent(limit, page) {
    if (state.recentFilling) {
      return Promise.resolve();
    }
    var wanted = recentTarget();
    if (typeof page === "number" && page >= 0) {
      state.recentPage = page;
    }
    state.recentWanted = wanted;
    // 페이지 경계는 화면 열 수에서 나온다. 폭이 바뀌면 같은 페이지 번호가 다른 위치를 가리키지만
    // (더 이전/더 최근) 순서는 유지된다 — 빈 페이지보다 낫다.
    var offset = state.recentPage * wanted;
    var fetchCount = Math.max(
      wanted,
      Math.min(RECENT_TILES_MAX, limit || wanted + RECENT_SPARE)
    );
    state.recentFilling = true;
    return window.API.getHomeRecent(fetchCount, state.recentSort, offset).then(function (data) {
      var items = (data && data.items) || [];
      var total = parseInt((data && data.total) || 0, 10);
      if (!isNaN(total)) {
        state.recentTotal = total;
      }
      // 마지막 페이지를 보던 중 목록이 줄어(삭제·재색인) 빈 페이지가 되면 끝 페이지로 물러난다.
      if (!items.length && state.recentPage > 0) {
        state.recentFilling = false;
        return loadRecent(limit, recentPageCount() - 1);
      }
      state.recentFetch = fetchCount;
      // 요청보다 적게 왔다는 건 서버에 더 없다는 뜻이다. 이때는 빈 칸을 채우려 재요청하지 않는다.
      state.recentExhausted = items.length < fetchCount;
      renderRecent(items, wanted);
    }).catch(function () {
      var empty = byId("recentEmpty");
      if (empty) {
        empty.hidden = false;
        empty.textContent = "최근 수집을 불러오지 못했습니다.";
      }
    }).then(function () {
      state.recentFilling = false;
    });
  }

  // 타일 클릭 = 크게 보기. 소스 편집은 라이트박스 하단 버튼으로 한 단계 안쪽에 있다.
  //
  // 목록 전체를 게시물 단위 묶음(group)으로 넘긴다. 예전에는 여러 장짜리 게시물을 누르면
  // 그 게시물의 이미지만 담아 열어서, 좌우 버튼이 같은 게시물 안에서만 돌았다(다음 게시물로
  // 갈 방법이 없어짐). 지금은 좌우 = 장 넘김(경계를 지나면 다음 게시물로 이어짐),
  // 게시물 버튼 = 게시물 건너뛰기로 두 동작이 겹치지 않는다.
  function recentLightboxItems() {
    return state.recentItems.map(function (item) {
      return {
        src: item.thumbnail,
        site: item.site,
        uploader: item.uploader,
        when: fmtWhen(recentWhen(item)),
        postUrl: item.post_url || "",
        sourceId: item.source_id || null,
        postId: item.id,
        group: "post:" + item.id,
        // 여러 장짜리는 대표 한 장만 들고 있다가 열 때 나머지를 받는다.
        more: (item.media_count || 0) > 1
      };
    });
  }

  function recentById(id) {
    for (var i = 0; i < state.recentItems.length; i += 1) {
      if (String(state.recentItems[i].id) === String(id)) {
        return state.recentItems[i];
      }
    }
    return null;
  }

  function expandRecentPost(entry) {
    var item = recentById((entry.ref && entry.ref.postId) || entry.postId);
    if (!item) {
      return Promise.resolve([]);
    }
    return loadPostMedia(item);
  }

  function openRecentLightbox(index) {
    if (!window.MediaLightbox || !state.recentItems.length) {
      return;
    }
    window.MediaLightbox.open(recentLightboxItems(), index || 0, {
      expand: expandRecentPost
    });
  }

  // 여러 장인 게시물의 이미지 목록. 라이트박스가 묶음을 펼칠 때 부른다.
  // 게시물 단위 묶음은 서버가 파일명으로 다시 만든다.
  function loadPostMedia(item) {
    var key = String(item.id);
    if (state.postMedia[key]) {
      return Promise.resolve(state.postMedia[key]);
    }
    if (!window.API || !window.API.getPostMedia) {
      return Promise.resolve([]);
    }
    return window.API.getPostMedia(item.id).then(function (data) {
      var list = ((data && data.items) || []).map(function (entry) {
        return {
          src: entry.url,
          site: (data && data.site) || item.site,
          uploader: (data && data.uploader) || item.uploader,
          when: fmtWhen(recentWhen(item)),
          postUrl: (data && data.post_url) || item.post_url || "",
          sourceId: item.source_id || null
        };
      });
      state.postMedia[key] = list;
      return list;
    }).catch(function () {
      // 실패는 캐시하지 않는다 — 다음 클릭에서 다시 시도한다.
      return [];
    });
  }

  // ---------------------------------------------------------- 활동 피드
  function renderActivity(data) {
    var feed = byId("activityFeed");
    if (!feed) {
      return;
    }
    var items = (data && data.items) || [];
    if (!items.length) {
      feed.innerHTML = '<li class="home-feed-empty">수집 기록이 없습니다.</li>';
      return;
    }
    var limit = window.innerWidth <= 760 ? 8 : 12;
    var shown = items.slice(0, limit);
    feed.innerHTML = shown.map(function (item) {
      var text = item.text || "";
      var isNew = (item.new_files || 0) > 0;
      return "<li" + (item.source_id
        ? ' class="home-feed-row" data-source-id="' + esc(item.source_id) + '"' +
          ' role="button" tabindex="0" title="소스 요약 보기"'
        : "") + ">" +
        '<span class="home-feed-at" title="' + esc(item.at || "") + '">' +
        esc(fmtWhen(item.at)) + "</span>" +
        '<span class="home-feed-kind' + (item.tone ? " is-" + esc(item.tone) : "") + '"' +
        ' title="' + esc(item.kind) + '">' + esc(item.kind) + "</span>" +
        '<span class="home-feed-body">' +
        '<span class="home-feed-src">' + esc(item.source || "-") +
        (item.site ? " " + siteChip(item.site) : "") + "</span>" +
        (text
          ? '<span class="home-feed-text' + (isNew ? " is-new" : "") + '">' + esc(text) + "</span>"
          : "") +
        "</span></li>";
    }).join("") + (items.length > limit
      ? '<li class="home-feed-empty">외 ' + (items.length - limit) + "건</li>"
      : "");
  }

  function loadActivity() {
    return window.API.getHomeActivity(30).then(renderActivity).catch(function () {});
  }

  // 처음 렌더는 기준선만 잡는다 — 과거 알림을 새 것처럼 띄우지 않는다.
  var seenAlertKeys = null;

  function alertKey(alert) {
    return String(alert.id) + "|" + String(alert.last_at || "");
  }

  function renderAlerts(live) {
    var box = byId("alertHistoryList");
    var meta = byId("alertsMeta");
    var alerts = (live && live.recent_alerts) || [];
    if (meta) {
      meta.textContent = alerts.length ? alerts.length + "건" : "없음";
    }
    if (!box) {
      return;
    }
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
  // 앱 자체 화면으로 가는 링크. 목록 맨 앞에 고정한다 — 글 뷰어는 하단 내비 탭이 아니라
  // 여기서 새 탭으로 열린다.
  var INTERNAL_LINKS = [
    { label: "글 본문 · 댓글", url: "posts", icon: "📄", internal: true }
  ];

  var DEFAULT_LINKS = [
    { label: "X (Twitter)", url: "https://x.com", site: "twitter" },
    { label: "Pixiv", url: "https://www.pixiv.net", site: "pixiv" },
    { label: "Bluesky", url: "https://bsky.app", site: "bluesky" },
    { label: "Tumblr", url: "https://www.tumblr.com", site: "tumblr" }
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

  /** 릴레이 서브패스(`/h/<host_id>/`)에서도 같은 문서로 간다 — 상대 경로는 한 단계 어긋난다. */
  function appUrl(path) {
    return (window.LAF_BASE || "") + "/" + path;
  }

  function renderQuickLinks() {
    var box = byId("quickLinksList");
    if (!box) {
      return;
    }
    var links = INTERNAL_LINKS.slice();
    state.sources.slice(0, 2).forEach(function (source) {
      var url = safeUrl(sourceOpenUrl(source));
      if (url) {
        links.push({ label: source.name || url, url: url, site: source.site });
      }
    });
    links = links.concat(DEFAULT_LINKS);
    box.innerHTML = links.slice(0, 5).map(function (link) {
      var icon = link.icon
        ? '<span class="type-icon" aria-hidden="true">' + link.icon + "</span>"
        : siteChip(link.site);
      var label = '<span class="quick-link-label">' + icon + esc(link.label) + "</span>" +
        "<span>↗</span>";
      var href = link.internal ? appUrl(link.url) : safeUrl(link.url);
      return href
        ? '<a class="quick-link" href="' + esc(href) + '" target="_blank" rel="noopener">' +
          label + "</a>"
        : '<span class="quick-link">' + label + "</span>";
    }).join("");
  }

  function setupDiscord() {
    var link = byId("discordLink");
    if (!link) {
      return;
    }
    var url = safeUrl((window.AppSettings && window.AppSettings.discordUrl) || "");
    if (url) {
      link.href = url;
      link.classList.remove("disabled");
    } else {
      link.href = "https://discord.gg/atA5n2TN2P";
    }
  }

  function renderStoppedBanner(live) {
    var banner = byId("homeStoppedBanner");
    var text = byId("homeStoppedText");
    if (!banner || !text) {
      return;
    }
    var stopped = (live && live.stopped_sources) || {};
    var unconfirmed = Number(stopped.unconfirmed) || 0;
    var ended = Number(stopped.ended) || 0;
    var deleted = Number(stopped.deleted) || 0;
    if (unconfirmed <= 0) {
      banner.classList.add("hidden");
      return;
    }
    text.textContent = "미확인 종료·소실 소스 " + unconfirmed + "건 (소실 " + deleted + " · 종료 " + ended + ")";
    banner.classList.remove("hidden");
  }

  var ONBOARDING_DISMISSED_KEY = "lafhvst-onboarding-dismissed";

  function isOnboardingDismissed() {
    try {
      return window.localStorage.getItem(ONBOARDING_DISMISSED_KEY) === "1";
    } catch (error) {
      return false;
    }
  }

  function renderOnboardingCard(live) {
    var card = byId("homeOnboardingCard");
    if (!card) {
      return;
    }
    var total = Number(live && live.total_sources);
    if (!isFinite(total)) {
      total = state.sources ? state.sources.length : -1;
    }
    var shouldShow = total === 0 && !isOnboardingDismissed();
    card.classList.toggle("hidden", !shouldShow);
  }

  function openTab(tab) {
    if (window.Router && window.Router.go) {
      window.Router.go(tab);
    } else if (window.Nav && window.Nav.switchPage) {
      window.Nav.switchPage(tab);
    }
  }

  function renderLive(live) {
    state.live = live;
    renderStoppedBanner(live);
    renderOnboardingCard(live);
    renderMaster(live);
    renderQueue(live);
    renderSiteSlots(live);
    renderNextScheduled(live);
    renderBlocked(live);
    renderErrors(live);
    renderTrend(live);
    renderComposition(live);
    renderSites(live);
    renderProfiles(live);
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

  // 다른 모듈(watcher.js)이 자기 폴링을 멈출지 판단하는 신호. body 에 실어 두면
  // 각 모듈이 Home 내부 상태를 몰라도 된다.
  function setEventStreamLive(live) {
    eventStreamLive = live;
    if (document.body && document.body.dataset) {
      document.body.dataset.sseLive = live ? "1" : "0";
    }
  }

  // 홈 탭이 화면에 떠 있는지. 탭을 벗어난 동안 1초 시계·30초 갱신을 돌리면
  // 보이지 않는 DOM 만 다시 그리고 네트워크를 쓴다(Nav 가 비활성 패널에 hidden 을 준다).
  function isHomeActive() {
    var panel = byId("view-home");
    if (!panel || !panel.classList) {
      return true;
    }
    return !panel.classList.contains("hidden") && panel.classList.contains("active");
  }

  function startEventStream() {
    if (!window.API.openEventStream) {
      return;
    }
    eventStream = window.API.openEventStream({
      onOpen: function () {
        setEventStreamLive(true);
      },
      onClose: function () {
        setEventStreamLive(false);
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
    window.open(appUrl("recommend"), "_blank", "noopener");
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
    var stoppedOpenBtn = byId("homeStoppedOpenBtn");
    if (stoppedOpenBtn) {
      stoppedOpenBtn.addEventListener("click", function () {
        if (window.SourceStatusModal && window.SourceStatusModal.open) {
          window.SourceStatusModal.open("need");
        }
      });
    }
    var onboardDismissBtn = byId("homeOnboardingDismissBtn");
    if (onboardDismissBtn) {
      onboardDismissBtn.addEventListener("click", function () {
        try {
          window.localStorage.setItem(ONBOARDING_DISMISSED_KEY, "1");
        } catch (error) {
          /* 저장 실패는 무시 */
        }
        var card = byId("homeOnboardingCard");
        if (card) {
          card.classList.add("hidden");
        }
      });
    }
    var onboardSettingsBtn = byId("onboardOpenSettingsBtn");
    if (onboardSettingsBtn) {
      onboardSettingsBtn.addEventListener("click", function () {
        openTab("settings");
      });
    }
    var onboardProfilesBtn = byId("onboardOpenProfilesBtn");
    if (onboardProfilesBtn) {
      onboardProfilesBtn.addEventListener("click", function () {
        openTab("profiles");
      });
    }
    var onboardBulkBtn = byId("onboardOpenBulkBtn");
    if (onboardBulkBtn) {
      onboardBulkBtn.addEventListener("click", function () {
        if (window.Modals && window.Modals.openBulkAdd) {
          window.Modals.openBulkAdd(null);
        }
      });
    }
    var onboardDbBtn = byId("onboardOpenDbBtn");
    if (onboardDbBtn) {
      onboardDbBtn.addEventListener("click", function () {
        openTab("db");
      });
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
    // 최근 수집 정렬: 게시순 ↔ 수집순. 버튼 하나를 눌러 뒤집고, 선택은 다음 방문까지 남긴다.
    state.recentSort = readRecentSort();
    syncRecentSortToggle();
    var sortToggle = byId("recentSortToggle");
    if (sortToggle) {
      sortToggle.addEventListener("click", function () {
        state.recentSort = state.recentSort === "collected" ? "posted" : "collected";
        try {
          window.localStorage.setItem(RECENT_SORT_STORAGE, state.recentSort);
        } catch (error) {
          /* 저장 실패는 무시(사생활 모드) */
        }
        syncRecentMeta();
        // 정렬이 바뀌면 "최근"의 기준 자체가 바뀐다 — 페이지를 처음으로 되돌린다.
        loadRecent(undefined, 0);
      });
    }
    var recentPrev = byId("recentPrev");
    if (recentPrev) {
      recentPrev.addEventListener("click", function () {
        goRecentPage(state.recentPage - 1);
      });
    }
    var recentNext = byId("recentNext");
    if (recentNext) {
      recentNext.addEventListener("click", function () {
        goRecentPage(state.recentPage + 1);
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
    var tileBox = byId("recentTiles");
    if (tileBox) {
      tileBox.addEventListener("click", function (event) {
        var card = event.target.closest ? event.target.closest(".home-tile") : null;
        if (!card) {
          return;
        }
        event.preventDefault();
        openRecentLightbox(parseInt(card.getAttribute("data-tile-index"), 10) || 0);
      });
    }
    bindSourceCardLinks();
  }

  // 소스 요약 카드로 가는 두 입구(실행 행·활동 피드). 둘 다 data-source-id 만 붙는다.
  function bindSourceCardLinks() {
    var openCard = function (event) {
      var node = event.target.closest
        ? event.target.closest("[data-source-id]")
        : null;
      if (!node) {
        return;
      }
      // 정지 버튼은 자기 일만 한다(행 클릭으로 새지 않게).
      if (event.target.closest("[data-stop-id]")) {
        return;
      }
      if (event.type === "keydown" &&
        event.key !== "Enter" && event.key !== " ") {
        return;
      }
      if (event.type === "keydown") {
        event.preventDefault();
      }
      if (!window.SourceCard || !window.SourceCard.open) {
        return;
      }
      window.SourceCard.open(node.getAttribute("data-source-id"));
    };
    ["liveQueueList", "activityFeed"].forEach(function (id) {
      var box = byId(id);
      if (!box) {
        return;
      }
      box.addEventListener("click", openCard);
      box.addEventListener("keydown", openCard);
    });

    // 사이트 슬롯은 소스 하나가 아니라 묶음이다 — 소스 콘솔을 그 사이트로 걸러 연다.
    var slots = byId("siteSlots");
    if (slots) {
      slots.addEventListener("click", function (event) {
        var slot = event.target.closest
          ? event.target.closest("[data-slot-site]")
          : null;
        if (!slot || !window.SourceConsole) {
          return;
        }
        openSiteSources(slot.getAttribute("data-slot-site"));
      });
      slots.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" && event.key !== " ") {
          return;
        }
        var slot = event.target.closest
          ? event.target.closest("[data-slot-site]")
          : null;
        if (!slot || !window.SourceConsole) {
          return;
        }
        event.preventDefault();
        openSiteSources(slot.getAttribute("data-slot-site"));
      });
    }
  }

  function openSiteSources(site) {
    if (!site || !window.SourceConsole || !window.SourceConsole.open) {
      return;
    }
    if (window.Router && window.Router.go) {
      window.Router.go("db");
    } else if (window.Nav && window.Nav.switchPage) {
      window.Nav.switchPage("db");
    }
    window.SourceConsole.open();
    var select = byId("consoleSite");
    if (select) {
      select.value = site;
      select.dispatchEvent(new window.Event("change"));
    }
  }

  // /api/sources 는 509KB(220건)다. 첫 페인트를 막지 않도록 유휴 시간에 받는다.
  function loadSourcesWhenIdle() {
    var run = function () { loadSources().then(renderQuickLinks); };
    if (window.requestIdleCallback) {
      window.requestIdleCallback(run, { timeout: 3000 });
    } else {
      window.setTimeout(run, 1200);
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
    bindThemeRefresh();
    bindControls();
    bindQueueStop();
    loadSourcesWhenIdle();
    loadLive();
    loadActivity();
    loadRecent();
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
    // 시계 게이지는 1초마다 돈다. 서버 스냅숏(3초)만 기다리면 초침이 끊겨 보인다.
    if (!state.clockTimer) {
      state.clockTimer = window.setInterval(function () {
        if (document.hidden || !isHomeActive()) {
          return;
        }
        tickQueueClocks();
      }, 1000);
    }
    // 타임라인은 실행 단위 기록이라 대시보드보다 느리게 갱신해도 된다(30초).
    if (!state.activityTimer) {
      state.activityTimer = window.setInterval(function () {
        if (document.hidden || !isHomeActive()) {
          return;
        }
        loadActivity();
        loadRecent();
      }, 30000);
    }
    // 열 수(auto-fill)가 바뀌면 타일 수가 행 배수에서 어긋나 마지막 줄이 빈다.
    if (!state.recentResizeBound) {
      state.recentResizeBound = true;
      window.addEventListener("resize", function () {
        if (state.recentResizeTimer) {
          window.clearTimeout(state.recentResizeTimer);
        }
        state.recentResizeTimer = window.setTimeout(function () {
          state.recentResizeTimer = null;
          if (recentTarget() === state.recentWanted) {
            return;
          }
          loadRecent();
        }, 250);
      });
    }
  }

  window.Home = {
    init: init,
    refreshLive: loadLive,
    refresh: function () {
      loadLive();
      loadActivity();
      loadRecent();
      refreshRecommend();
    },
    reload: loadSources
  };
})(window, document);
