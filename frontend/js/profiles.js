(function (window, document) {
  "use strict";

  var LS = {
    view: "lafhvst.profiles.view",
    manual: "lafhvst.profiles.manual"
  };
  var VIEW_MODES = ["grid", "compact"];

  function readLS(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (error) {
      return null;
    }
  }

  function writeLS(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (error) {
      /* noop */
    }
  }

  var state = {
    profiles: [],
    groups: [],
    events: {},
    loaded: false,
    reloadScheduled: false,
    view: VIEW_MODES.indexOf(readLS(LS.view)) >= 0 ? readLS(LS.view) : "grid",
    manualOrder: readLS(LS.manual) === "true"
  };

  var currentProfile = null;
  var currentGroup = null;
  // 모달을 연 요소를 기억해 닫을 때 포커스를 돌려준다(키보드 사용자가 맨 위로 튕기지 않게).
  var profileReturnFocus = null;
  var groupReturnFocus = null;
  var profileSaving = false;
  var groupSaving = false;
  var tickTimer = null;
  var profileSortable = null;
  var groupSortable = null;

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

  // 이전 포커스 대상이 재렌더로 DOM 에서 떨어졌으면 focus() 는 예외를 던진다.
  function restoreFocus(element) {
    if (element && element.isConnected && element.focus) {
      try {
        element.focus();
      } catch (error) {
        /* 떨어져 나간 노드는 무시한다 */
      }
    }
  }

  function parseTimestamp(value) {
    if (!value) {
      return null;
    }
    var parsed = Date.parse(value);
    if (!isNaN(parsed)) {
      return parsed;
    }
    var normalized = String(value).replace(/(\.\d{3})\d+/, "$1");
    parsed = Date.parse(normalized);
    return isNaN(parsed) ? null : parsed;
  }

  function formatDuration(totalSeconds) {
    var seconds = Math.max(0, Math.floor(totalSeconds));
    var hours = Math.floor(seconds / 3600);
    var minutes = Math.floor((seconds % 3600) / 60);
    var secs = seconds % 60;
    if (hours > 0) {
      return hours + "시간 " + minutes + "분";
    }
    if (minutes > 0) {
      return minutes + "분 " + secs + "초";
    }
    return secs + "초";
  }

  // 인증 문제(쿠키 누락 / pixiv 토큰 무효) → 카드 배지
  function formatRunRandomDelay(value) {
    var num = Number(value);
    if (!isFinite(num)) {
      return "";
    }
    return Math.abs(num - Math.round(num)) < 0.001 ? String(Math.round(num)) : num.toFixed(1);
  }

  function runRandomBadge(entity) {
    var rr = entity && entity.run_randomization;
    if (!rr || typeof rr !== "object") {
      return "";
    }
    if (rr.mode === "disabled") {
      return '<span class="stat-badge run-random-badge is-disabled" title="전역 설정과 무관하게 실행 랜덤화 비활성">랜덤 <b>끔</b></span>';
    }
    if (rr.mode !== "enabled") {
      return "";
    }
    var parts = [];
    if (rr.cycle_jitter_pct != null && rr.cycle_jitter_pct !== "") {
      parts.push("±" + Math.max(0, Math.min(50, Math.round(Number(rr.cycle_jitter_pct)))) + "%");
    }
    var hasMin = rr.delay_min != null && rr.delay_min !== "";
    var hasMax = rr.delay_max != null && rr.delay_max !== "";
    if (hasMin || hasMax) {
      var minText = hasMin ? formatRunRandomDelay(rr.delay_min) : "전역";
      var maxText = hasMax ? formatRunRandomDelay(rr.delay_max) : "전역";
      parts.push(minText + "-" + maxText + "s");
    }
    var text = parts.length ? parts.join(" · ") : "전역값";
    return '<span class="stat-badge run-random-badge" title="개별 실행 랜덤화 설정">랜덤 <b>' +
      escapeHtml(text) + "</b></span>";
  }

  function syncRunRandomFields(prefix) {
    var modeEl = byId(prefix + "RunRandomMode");
    var fieldsEl = byId(prefix + "RunRandomFields");
    if (!modeEl || !fieldsEl) {
      return;
    }
    fieldsEl.classList.toggle("hidden", modeEl.value !== "enabled");
  }

  function loadRunRandomForm(prefix, rr) {
    var modeEl = byId(prefix + "RunRandomMode");
    var jitterEl = byId(prefix + "CycleJitterPct");
    var minEl = byId(prefix + "RunDelayMin");
    var maxEl = byId(prefix + "RunDelayMax");
    var mode = "inherit";
    if (rr && typeof rr === "object" && (rr.mode === "enabled" || rr.mode === "disabled")) {
      mode = rr.mode;
    }
    if (modeEl) {
      modeEl.value = mode;
    }
    if (jitterEl) {
      jitterEl.value = (rr && rr.cycle_jitter_pct != null) ? String(rr.cycle_jitter_pct) : "";
    }
    if (minEl) {
      minEl.value = (rr && rr.delay_min != null) ? String(rr.delay_min) : "";
    }
    if (maxEl) {
      maxEl.value = (rr && rr.delay_max != null) ? String(rr.delay_max) : "";
    }
    syncRunRandomFields(prefix);
  }

  function readRunRandomForm(prefix) {
    var modeEl = byId(prefix + "RunRandomMode");
    var mode = modeEl ? modeEl.value : "inherit";
    if (mode === "disabled") {
      return { mode: "disabled" };
    }
    if (mode !== "enabled") {
      return { mode: "inherit" };
    }
    var result = { mode: "enabled" };
    var jitterEl = byId(prefix + "CycleJitterPct");
    var minEl = byId(prefix + "RunDelayMin");
    var maxEl = byId(prefix + "RunDelayMax");
    var jitterRaw = jitterEl ? jitterEl.value.trim() : "";
    var minRaw = minEl ? minEl.value.trim() : "";
    var maxRaw = maxEl ? maxEl.value.trim() : "";
    if (jitterRaw !== "") {
      var jitter = parseInt(jitterRaw, 10);
      if (!isNaN(jitter)) {
        result.cycle_jitter_pct = Math.max(0, Math.min(50, jitter));
      }
    }
    if (minRaw !== "") {
      var dMin = parseFloat(minRaw);
      if (!isNaN(dMin)) {
        result.delay_min = Math.max(0, Math.min(600, dMin));
      }
    }
    if (maxRaw !== "") {
      var dMax = parseFloat(maxRaw);
      if (!isNaN(dMax)) {
        result.delay_max = Math.max(0, Math.min(600, dMax));
      }
    }
    if (result.delay_min != null && result.delay_max != null && result.delay_max < result.delay_min) {
      result.delay_max = result.delay_min;
    }
    return result;
  }

  function cookieBadge(profile) {
    var status = profile.cookie_status;
    if (!status || !status.problem) {
      return "";
    }
    var tip = status.problem;
    var label = "⚠ 재로그인";
    if (status.problem_kind === "token") {
      label = "⚠ pixiv 토큰";
      tip += "\npixiv 는 gallery-dl config 의 refresh-token 으로 로그인합니다." +
        "\n`gallery-dl oauth:pixiv` 로 재발급하거나 값(전역 config)을 유효한 토큰으로 바꾸세요.";
    } else {
      if (status.updated_at) {
        tip += "\n마지막 갱신: " + String(status.updated_at).replace("T", " ").slice(0, 16);
      }
      tip += "\n프로파일을 '브라우저 열기 (로그인)'로 다시 로그인하세요.";
    }
    return '<span class="cookie-badge" title="' + escapeHtml(tip) + '">' + label + "</span>";
  }

  // 같은 브라우저 세션(context_dir)을 공유하는 프로파일 → 카드 배지
  function sessionBadge(profile) {
    var items = profile.session_shared_with || [];
    if (!items.length) {
      return "";
    }
    var names = items.map(function (item) {
      return (item.name || ("ID " + item.id)) + (item.site ? " (" + item.site + ")" : "");
    }).join(", ");
    var tip = "같은 브라우저 세션 공유: " + names +
      "\n한 번 로그인하면 이 세션을 쓰는 프로파일이 모두 인증됩니다.";
    return '<span class="session-badge" title="' + escapeHtml(tip) + '">세션 공유 ' +
      items.length + "</span>";
  }

  function statusClass(status) {
    if (status === "차단") {
      return "profile-status-blocked";
    }
    if (status === "잠금") {
      return "profile-status-locked";
    }
    return "profile-status-normal";
  }

  function lockTitle(profile) {
    if (!profile || !profile.locked_until) {
      return "";
    }
    var text = "잠금 해제 예정: " + String(profile.locked_until).replace("T", " ").slice(0, 16) +
      " (재로그인하면 즉시 해제)";
    return ' title="' + escapeHtml(text) + '"';
  }

  var SITE_HOME_URL = {
    twitter: "https://x.com",
    pixiv: "https://www.pixiv.net",
    bluesky: "https://bsky.app",
    tumblr: "https://www.tumblr.com",
    instagram: "https://www.instagram.com",
    naver: "https://blog.naver.com",
    naverwebtoon: "https://comic.naver.com",
    deviantart: "https://www.deviantart.com",
    artstation: "https://www.artstation.com",
    furaffinity: "https://www.furaffinity.net",
    inkbunny: "https://inkbunny.net",
    e621: "https://e621.net",
    danbooru: "https://danbooru.donmai.us",
    gelbooru: "https://gelbooru.com",
    sankaku: "https://sankakucomplex.com",
    baraag: "https://baraag.net",
    kemono: "https://pawchive.pw",
    "the-collection": "https://the-collection.booru.org",
    rule34: "https://rule34.xxx"
  };

  // 브라우저 쿠키 대신 gallery-dl config 자격증명으로 인증하는 사이트.
  // 이 사이트들은 '브라우저 열기' 대신 키 입력 버튼을 노출한다.
  var CONFIG_CREDENTIAL_SITES = {
    e621: true
  };

  function siteIconHtml(site) {
    if (!site || !(window.DBExplorer && window.DBExplorer.siteChipHtml)) {
      return "";
    }
    var url = SITE_HOME_URL[String(site).toLowerCase()] || "";
    return window.DBExplorer.siteChipHtml(site, url);
  }

  function kindLabel(kind) {
    if (kind === "rate_limit") {
      return "88 한도";
    }
    if (kind === "short_rate") {
      return "429 단기";
    }
    if (kind === "auth") {
      return "인증 필요";
    }
    return kind || "";
  }

  function sparkline(events) {
    var points = (events || []).slice().reverse();
    if (points.length < 2) {
      return "";
    }
    var values = points.map(function (event) {
      return Number(event.capacity_after || 0);
    });
    var min = Math.min.apply(null, values);
    var max = Math.max.apply(null, values);
    var span = Math.max(1, max - min);
    var width = 220;
    var height = 40;
    var step = width / (values.length - 1);
    var path = values.map(function (value, index) {
      var x = index * step;
      var y = height - ((value - min) / span) * (height - 6) - 3;
      return (index === 0 ? "M" : "L") + x.toFixed(1) + " " + y.toFixed(1);
    }).join(" ");
    var last = values[values.length - 1];
    return '<div class="sparkline-wrap" title="학습 곡선 (최근 ' + values.length +
      "회, 현재 " + last + ')">' +
      '<svg class="sparkline" viewBox="0 0 ' + width + " " + height +
      '" preserveAspectRatio="none"><path d="' + path + '"/></svg>' +
      '<span class="sparkline-range">' + min + " ~ " + max + "</span></div>";
  }

  function profileCard(profile, index) {
    var configCred = CONFIG_CREDENTIAL_SITES[String(profile.site || "").toLowerCase()];
    var ratio = Number(profile.usage_ratio || 0);
    var percent = Math.min(100, Math.max(0, Math.round(ratio * 100)));
    var barClass = percent >= 90 ? "danger" : (percent >= 70 ? "warn" : "");
    var cooldownText = profile.in_cooldown
      ? "쿨다운 해제까지 " + formatDuration(profile.cooldown_seconds || 0)
      : (profile.probe_pending ? "프로빙 대기" : "가용 (쿨다운 없음)");
    var cooldownClass = profile.in_cooldown ? "cooling" : "ready";
    var proxy = profile.proxy_url ? " · proxy" : "";
    var context = profile.context_dir || "";
    var rate = Number(profile.learned_rate_per_hour || 0);
    var kind = profile.last_error_kind ? kindLabel(profile.last_error_kind) : "";
    var paceBand = (profile.pace_band && profile.pace_band.length === 2) ? profile.pace_band : [0, 0];
    var paceLow = Number(paceBand[0] || 0);
    var paceHigh = Number(paceBand[1] || 0);
    var paceText = paceHigh > 0
      ? paceLow.toFixed(2) + "~" + paceHigh.toFixed(2) + "s"
      : "미학습";
    var jitterPct = Math.round(Number(profile.pace_jitter || 0) * 100);
    var pattern = profile.cooldown_pattern || {};
    var recovery = pattern.recovery || { samples: 0, mean_minutes: 0 };
    var recoveryText = recovery.samples
      ? Math.round(Number(recovery.mean_minutes || 0)) + "분"
      : "—";
    var override = profile.pace_override || null;
    var overrideBadge = override
      ? '<span class="stat-badge" title="' +
        escapeHtml((override.actor || "agent") + " · " + (override.reason || "페이싱 개입")) +
        '">개입 <b>' + escapeHtml(override.actor || "agent") + "</b></span>"
      : "";
    var handle = state.manualOrder
      ? '<span class="drag-handle" title="드래그로 순서 변경">⠿</span>'
      : "";
    return '<article class="profile-card' + (state.manualOrder ? " manual" : "") +
      '" data-id="' + profile.id + '" data-kind="profile">' +
      '<header class="profile-card-head">' + handle +
        '<span class="seq-badge">#' + ((index || 0) + 1) + "</span>" +
        '<span class="id-badge">ID ' + escapeHtml(profile.id) + "</span>" +
        '<h3>' + escapeHtml(profile.name || "(이름 없음)") + "</h3>" +
        '<span class="status-badge ' + statusClass(profile.status) + '"' + lockTitle(profile) + '>' +
          escapeHtml(profile.status || "정상") + "</span>" +
        cookieBadge(profile) +
        sessionBadge(profile) +
      "</header>" +
      '<p class="muted profile-meta profile-site">' + siteIconHtml(profile.site) + escapeHtml(profile.site || "사이트 미지정") + (profile.is_site_default ? '<span class="default-badge" title="사이트 디폴트">⭐</span>' : "") + proxy + "</p>" +
      '<div class="capacity-badges">' +
        '<span class="stat-badge">예측 한도 <b>' + escapeHtml(profile.learned_capacity) + "</b></span>" +
        '<span class="stat-badge">구간 <b>' + escapeHtml(profile.capacity_lo) + "-" + escapeHtml(profile.capacity_hi) + "</b></span>" +
        '<span class="stat-badge">사용 <b>' + escapeHtml(profile.recent_usage_count) + "</b></span>" +
        '<span class="stat-badge">잔여 <b>' + escapeHtml(profile.remaining_capacity) + "</b></span>" +
      "</div>" +
      '<div class="progress" title="' + percent + '%">' +
        '<span class="progress-fill ' + barClass + '" style="width:' + percent + '%;"></span>' +
      "</div>" +
      '<p class="cooldown-line ' + cooldownClass + '" data-cooldown="' +
        escapeHtml(profile.cooldown_until || "") + '">' + escapeHtml(cooldownText) + "</p>" +
      '<div class="capacity-badges">' +
        '<span class="stat-badge">신뢰도 <b>' + escapeHtml(Math.round((profile.confidence || 0) * 100)) + "%</b></span>" +
        '<span class="stat-badge">관측 <b>' + escapeHtml(profile.observations) + "</b></span>" +
        '<span class="stat-badge">속도 <b>' + escapeHtml(rate) + "/h</b></span>" +
        '<span class="stat-badge">안정 <b>' + escapeHtml(profile.success_streak) + "</b></span>" +
      "</div>" +
      '<div class="capacity-badges">' +
        '<span class="stat-badge" title="다음 요청까지의 학습 간격(무작위 범위)">간격 <b>' + escapeHtml(paceText) + "</b></span>" +
        '<span class="stat-badge" title="간격을 흔드는 랜덤 지연 폭">지터 <b>±' + jitterPct + "%</b></span>" +
        '<span class="stat-badge" title="쿨다운 패턴: 실측 회복 시간 평균">회복 <b>' + escapeHtml(recoveryText) + "</b></span>" +
        runRandomBadge(profile) +
        overrideBadge +
      "</div>" +
      '<p class="muted profile-foot">연속 오류 ' + escapeHtml(profile.consecutive_errors) +
        " · 쿨다운 기준 " + escapeHtml(profile.learned_cooldown_minutes) + "분" +
        (profile.observed_recovery_minutes ? " · 실측 회복 " + escapeHtml(profile.observed_recovery_minutes) + "분" : "") +
        (kind ? " · 최근 " + escapeHtml(kind) : "") + "</p>" +
      sparkline(state.events[profile.id]) +
      '<p class="muted profile-path" title="' + escapeHtml(context) + '">' + escapeHtml(context) + "</p>" +
      '<div class="card-actions">' +
        (configCred
          ? '<button class="btn btn-sm primary" type="button" data-action="site-keys" title="gallery-dl config 에 계정 자격증명(username · API Key)을 저장합니다">🔑 API 키</button>'
          : '<button class="btn btn-sm primary" type="button" data-action="launch">🖥 브라우저 열기 (로그인)</button>' +
            '<button class="btn btn-sm" type="button" data-action="add-session" title="같은 세션(로그인)에 다른 사이트 계정 추가">+ 사이트</button>') +
        (profile.site === "pixiv" ? '<button class="btn btn-sm" type="button" data-action="pixiv-token" title="pixiv refresh token 발급(브라우저 자동)">🔑 pixiv 토큰</button>' : "") +
        '<button class="btn btn-sm' + (profile.is_site_default ? " active-toggle" : "") + '" type="button" data-action="default" title="사이트 디폴트로 설정/해제">⭐</button>' +
        '<button class="btn btn-sm" type="button" data-action="edit" title="편집">⚙️</button>' +
        '<button class="btn btn-sm" type="button" data-action="reset" title="학습 초기화">♻️</button>' +
        '<button class="btn btn-sm danger" type="button" data-action="delete" title="삭제">🗑️</button>' +
      "</div>" +
    "</article>";
  }

  function groupCard(group, index) {
    var members = (group.profiles || []).map(function (profile) {
      return '<span class="member-chip ' + statusClass(profile.status) + '">' +
        escapeHtml(profile.name) + "</span>";
    }).join("");
    if (!members) {
      members = '<span class="muted">포함된 프로파일이 없습니다.</span>';
    }
    var egress = group.egress || null;
    var egressText = "";
    if (egress) {
      if (egress.in_cooldown) {
        egressText = "공유 대기 " + formatDuration(egress.cooldown_seconds || 0);
      } else if (egress.budget_limited) {
        egressText = "예산 소진 " + formatDuration(egress.window_remaining_seconds || 0);
      } else {
        egressText = "공유 " + (egress.usage || 0) + "/" + (egress.capacity || 0) + " (15분)";
      }
    }
    // 예산 소진도 사전 게이트로 수집을 막는다. 배지가 "준비"로 보이면 안 된다.
    var egressBudget = !!(
      !group.in_cooldown && egress && egress.budget_limited && !egress.in_cooldown
    );
    var cooldownText = group.in_cooldown
      ? "그룹 쿨다운 해제까지 " + formatDuration(group.cooldown_seconds || 0)
      : (egress && egress.in_cooldown
        ? "이그레스 한도 해제까지 " + formatDuration(egress.cooldown_seconds || 0)
        : (egressBudget
          ? "이그레스 예산 소진 · " + formatDuration(egress.window_remaining_seconds || 0) + " 후 재개"
          : (group.shared_limit ? "공유 한도 관리 중" : "독립 계정 운영")));
    var cooldownClass = (group.in_cooldown || (egress && (egress.in_cooldown || egressBudget)))
      ? "cooling" : "ready";
    var handle = state.manualOrder
      ? '<span class="drag-handle" title="드래그로 순서 변경">⠿</span>'
      : "";
    return '<article class="group-card' + (state.manualOrder ? " manual" : "") +
      '" data-id="' + group.id + '" data-kind="group">' +
      '<header class="group-card-head">' + handle +
        '<span class="seq-badge">#' + ((index || 0) + 1) + "</span>" +
        '<span class="id-badge">ID ' + escapeHtml(group.id) + "</span>" +
        '<h3>' + escapeHtml(group.name || "(이름 없음)") + "</h3>" +
        '<span class="count-badge">' + (group.profiles || []).length + "개 계정</span>" +
      "</header>" +
      '<p class="muted profile-meta profile-site">' + siteIconHtml(group.site) + escapeHtml(group.site || "사이트 미지정") + (group.is_site_default ? '<span class="default-badge" title="사이트 디폴트">⭐</span>' : "") + "</p>" +
      '<div class="capacity-badges">' +
        '<span class="stat-badge">동시 <b>' + escapeHtml(group.concurrent_limit) + "</b></span>" +
        '<span class="stat-badge">pace <b>' + escapeHtml(group.pace_seconds) + "s</b></span>" +
        '<span class="stat-badge">' + (group.shared_limit ? "공유 한도" : "독립") + "</span>" +
        runRandomBadge(group) +
        (egress
          ? '<span class="stat-badge" title="사이트 공유 한도 · 이그레스 ' +
            escapeHtml(egress.proxy || "직접 연결") + ' (설정된 프록시 없음 = 같은 IP)">' +
            escapeHtml(egressText) + (egress.shared ? " · 한도 공유" : "") + "</span>"
          : "") +
      "</div>" +
      '<p class="cooldown-line ' + cooldownClass + '" data-group-cooldown="' +
        escapeHtml(group.cooldown_until || "") + '"' +
        (egressBudget
          ? ' data-egress-budget="' +
            (Date.now() + (egress.window_remaining_seconds || 0) * 1000) + '"'
          : "") + '>' + escapeHtml(cooldownText) + "</p>" +
      '<div class="group-members">' + members + "</div>" +
      '<div class="card-actions">' +
        '<button class="btn btn-sm' + (group.is_site_default ? " active-toggle" : "") + '" type="button" data-action="default" title="사이트 디폴트로 설정/해제">⭐</button>' +
        '<button class="btn btn-sm" type="button" data-action="edit">⚙️ 편집</button>' +
        '<button class="btn btn-sm" type="button" data-action="reset" title="그룹 쿨다운 해제">♻️ 리셋</button>' +
        '<button class="btn btn-sm danger" type="button" data-action="delete">🗑️ 삭제</button>' +
      "</div>" +
    "</article>";
  }

  function profileCompactRow(profile, index) {
    var configCred = CONFIG_CREDENTIAL_SITES[String(profile.site || "").toLowerCase()];
    var percent = Math.min(100, Math.max(0, Math.round(Number(profile.usage_ratio || 0) * 100)));
    var handle = state.manualOrder ? '<span class="drag-handle">⠿</span>' : "";
    var cooldown = profile.in_cooldown
      ? "쿨다운 " + formatDuration(profile.cooldown_seconds || 0)
      : (profile.probe_pending ? "프로빙 대기" : "가용");
    return '<div class="profile-compact-row' + (state.manualOrder ? " manual" : "") +
      '" data-id="' + profile.id + '" data-kind="profile">' + handle +
      '<span class="seq-badge">#' + ((index || 0) + 1) + "</span>" +
      '<span class="id-badge">' + escapeHtml(profile.id) + "</span>" +
      '<span class="compact-title">' + escapeHtml(profile.name || "(이름 없음)") + "</span>" +
      '<span class="muted compact-meta profile-site">' + siteIconHtml(profile.site) + escapeHtml(profile.site || "-") + (profile.is_site_default ? '<span class="default-badge" title="사이트 디폴트">⭐</span>' : "") + "</span>" +
      '<span class="status-badge ' + statusClass(profile.status) + '"' + lockTitle(profile) + '>' +
        escapeHtml(profile.status || "정상") + "</span>" +
      cookieBadge(profile) +
      sessionBadge(profile) +
      '<span class="muted compact-meta">한도 ' + escapeHtml(profile.learned_capacity) +
        " · 사용 " + escapeHtml(profile.recent_usage_count) + " (" + percent + "%)</span>" +
      '<span class="cooldown-line ' + (profile.in_cooldown ? "cooling" : "ready") + '" data-cooldown="' +
        escapeHtml(profile.cooldown_until || "") + '">' +
        escapeHtml(cooldown) + "</span>" +
      '<span class="row-actions">' +
        (configCred
          ? '<button class="btn btn-sm primary" type="button" data-action="site-keys" title="API 키 입력">🔑</button>'
          : '<button class="btn btn-sm primary" type="button" data-action="launch" title="브라우저 열기">🖥</button>' +
            '<button class="btn btn-sm" type="button" data-action="add-session" title="같은 세션에 다른 사이트 추가">+ 사이트</button>') +
        (profile.site === "pixiv" ? '<button class="btn btn-sm" type="button" data-action="pixiv-token" title="pixiv 토큰 발급">🔑</button>' : "") +
        '<button class="btn btn-sm' + (profile.is_site_default ? " active-toggle" : "") + '" type="button" data-action="default" title="사이트 디폴트">⭐</button>' +
        '<button class="btn btn-sm" type="button" data-action="edit" title="편집">⚙️</button>' +
        '<button class="btn btn-sm" type="button" data-action="reset" title="초기화">♻️</button>' +
        '<button class="btn btn-sm danger" type="button" data-action="delete" title="삭제">🗑️</button>' +
      "</span></div>";
  }

  function groupCompactRow(group, index) {
    var handle = state.manualOrder ? '<span class="drag-handle">⠿</span>' : "";
    var cooldown = group.in_cooldown
      ? "쿨다운 " + formatDuration(group.cooldown_seconds || 0)
      : (group.shared_limit ? "공유 한도" : "독립");
    return '<div class="profile-compact-row' + (state.manualOrder ? " manual" : "") +
      '" data-id="' + group.id + '" data-kind="group">' + handle +
      '<span class="seq-badge">#' + ((index || 0) + 1) + "</span>" +
      '<span class="id-badge">' + escapeHtml(group.id) + "</span>" +
      '<span class="compact-title">' + escapeHtml(group.name || "(이름 없음)") + "</span>" +
      '<span class="muted compact-meta profile-site">' + siteIconHtml(group.site) + escapeHtml(group.site || "-") + (group.is_site_default ? '<span class="default-badge" title="사이트 디폴트">⭐</span>' : "") + "</span>" +
      '<span class="count-badge">' + (group.profiles || []).length + "개</span>" +
      // 쿨다운이 없으면 속성을 붙이지 않는다 — 빈 data-group-cooldown 은
      // updateGroupCountdowns 가 예산 0(data-egress-budget 없음)으로 읽어 재조회를 반복한다.
      '<span class="cooldown-line ' + (group.in_cooldown ? "cooling" : "ready") + '"' +
        (group.cooldown_until
          ? ' data-group-cooldown="' + escapeHtml(group.cooldown_until) + '"'
          : "") + ">" +
        escapeHtml(cooldown) + "</span>" +
      '<span class="row-actions">' +
        '<button class="btn btn-sm' + (group.is_site_default ? " active-toggle" : "") + '" type="button" data-action="default" title="사이트 디폴트">⭐</button>' +
        '<button class="btn btn-sm" type="button" data-action="edit">⚙️ 편집</button>' +
        '<button class="btn btn-sm" type="button" data-action="reset">♻️ 리셋</button>' +
        '<button class="btn btn-sm danger" type="button" data-action="delete">🗑️ 삭제</button>' +
      "</span></div>";
  }

  function render() {
    var compact = state.view === "compact";
    var grid = byId("profileGrid");
    if (grid) {
      grid.className = "profile-grid" + (compact ? " compact" : "");
      grid.innerHTML = (compact
        ? state.profiles.map(profileCompactRow)
        : state.profiles.map(profileCard)).join("");
    }
    var groupGrid = byId("groupGrid");
    if (groupGrid) {
      groupGrid.className = "group-grid" + (compact ? " compact" : "");
      groupGrid.innerHTML = (compact
        ? state.groups.map(groupCompactRow)
        : state.groups.map(groupCard)).join("");
    }
    var profileEmpty = byId("profileEmpty");
    if (profileEmpty) {
      profileEmpty.classList.toggle("hidden", state.profiles.length > 0);
    }
    var groupEmpty = byId("groupEmpty");
    if (groupEmpty) {
      groupEmpty.classList.toggle("hidden", state.groups.length > 0);
    }
    updateViewButtons();
    ensureSortables();
    updateCountdowns();
  }

  function updateCountdowns() {
    updateGroupCountdowns();
    var nodes = document.querySelectorAll("#profileGrid .cooldown-line[data-cooldown]");
    var needReload = false;
    Array.prototype.forEach.call(nodes, function (node) {
      var raw = node.getAttribute("data-cooldown");
      var line = node.closest(".profile-card");
      if (!raw) {
        node.textContent = "가용 (쿨다운 없음)";
        node.classList.remove("cooling");
        node.classList.add("ready");
        if (line) {
          var fill = line.querySelector(".progress-fill");
          if (fill) {
            fill.classList.remove("warn", "danger");
          }
        }
        return;
      }
      var target = parseTimestamp(raw);
      if (target === null) {
        return;
      }
      var remaining = (target - Date.now()) / 1000;
      if (remaining <= 0) {
        node.textContent = "가용 (쿨다운 해제됨)";
        node.classList.remove("cooling");
        node.classList.add("ready");
        needReload = true;
      } else {
        node.textContent = "쿨다운 해제까지 " + formatDuration(remaining);
        node.classList.add("cooling");
        node.classList.remove("ready");
      }
    });
    if (needReload && !state.reloadScheduled) {
      state.reloadScheduled = true;
      window.setTimeout(function () {
        state.reloadScheduled = false;
        load();
      }, 2500);
    }
  }

  function updateGroupCountdowns() {
    var nodes = document.querySelectorAll(
      "#groupGrid .cooldown-line[data-group-cooldown], #groupGrid .cooldown-line[data-egress-budget]"
    );
    var needReload = false;
    Array.prototype.forEach.call(nodes, function (node) {
      var raw = node.getAttribute("data-group-cooldown");
      if (!raw) {
        var budgetRaw = Number(node.getAttribute("data-egress-budget"));
        if (!isFinite(budgetRaw)) {
          return;
        }
        var budgetRemaining = (budgetRaw - Date.now()) / 1000;
        if (budgetRemaining <= 0) {
          node.textContent = "이그레스 예산 회복됨";
          node.classList.remove("cooling");
          node.classList.add("ready");
          needReload = true;
        } else {
          node.textContent = "이그레스 예산 소진 · " + formatDuration(budgetRemaining) + " 후 재개";
          node.classList.add("cooling");
          node.classList.remove("ready");
        }
        return;
      }
      var target = parseTimestamp(raw);
      if (target === null) {
        return;
      }
      var remaining = (target - Date.now()) / 1000;
      if (remaining <= 0) {
        node.textContent = "그룹 쿨다운 해제됨";
        node.classList.remove("cooling");
        node.classList.add("ready");
        needReload = true;
      } else {
        node.textContent = "그룹 쿨다운 해제까지 " + formatDuration(remaining);
        node.classList.add("cooling");
        node.classList.remove("ready");
      }
    });
    if (needReload && !state.reloadScheduled) {
      state.reloadScheduled = true;
      window.setTimeout(function () {
        state.reloadScheduled = false;
        load();
      }, 2500);
    }
  }

  function loadLearning(profiles) {
    // 프로파일마다 따로 받지 않고 한 번에 받는다(예전: 탭 진입마다 2+N 요청).
    // 학습 이벤트를 못 받아도 목록은 그려야 하므로 실패는 빈 값으로 흡수한다.
    return window.API.getAllProfileLearning(30).then(function (grouped) {
      var map = {};
      (profiles || []).forEach(function (profile) {
        map[profile.id] = (grouped && grouped[String(profile.id)]) || [];
      });
      state.events = map;
    }).catch(function () {
      var map = {};
      (profiles || []).forEach(function (profile) {
        map[profile.id] = [];
      });
      state.events = map;
    });
  }

  function load() {
    return Promise.all([
      window.API.getProfiles(),
      window.API.getProfileGroups()
    ]).then(function (results) {
      state.profiles = results[0] || [];
      state.groups = results[1] || [];
      state.loaded = true;
      return loadLearning(state.profiles);
    }).then(function () {
      render();
    }).catch(function (error) {
      showToast(error.message || "프로파일 로드 실패", "error");
    });
  }

  function profileById(id) {
    for (var i = 0; i < state.profiles.length; i += 1) {
      if (state.profiles[i].id === id) {
        return state.profiles[i];
      }
    }
    return null;
  }

  function groupById(id) {
    for (var i = 0; i < state.groups.length; i += 1) {
      if (state.groups[i].id === id) {
        return state.groups[i];
      }
    }
    return null;
  }

  function profileLabel(profile) {
    return (profile.name || ("ID " + profile.id)) +
      (profile.site ? " (" + profile.site + ")" : "");
  }

  function profilesWithContextDir(dir) {
    var key = String(dir || "").trim().toLowerCase();
    if (!key) {
      return [];
    }
    return state.profiles.filter(function (item) {
      return String(item.context_dir || "").toLowerCase() === key;
    });
  }

  // 이미 존재하는 세션(context_dir)을 골라 재사용할 수 있게 목록을 채운다.
  // 세션(경로) 단위로 묶어서, 같은 세션을 쓰는 프로파일이 여럿이면 한 항목으로 보여준다.
  function fillSessionPicker() {
    var pick = byId("profileSessionPick");
    if (!pick) {
      return;
    }
    var groups = {};
    var order = [];
    state.profiles.forEach(function (item) {
      var dir = String(item.context_dir || "");
      if (!dir) {
        return;
      }
      var key = dir.toLowerCase();
      if (!groups[key]) {
        groups[key] = { dir: dir, names: [] };
        order.push(key);
      }
      if (groups[key].names.length < 3) {
        groups[key].names.push(profileLabel(item));
      }
    });
    var options = ['<option value="">새 세션 (독립)</option>'];
    order.forEach(function (key) {
      var group = groups[key];
      var label = group.names.join(", ");
      options.push(
        '<option value="' + escapeHtml(group.dir) + '">' +
          escapeHtml(label) + (group.names.length >= 3 ? " ..." : "") +
        "</option>"
      );
    });
    pick.innerHTML = options.join("");
    pick.value = "";
  }

  function renderSessionHint() {
    var hint = byId("profileSessionHint");
    if (!hint) {
      return;
    }
    var dir = String(byId("profileContextDir").value || "").trim();
    if (!dir) {
      hint.textContent = "비워두면 이 프로파일 전용 세션이 만들어집니다." +
        " 다른 프로파일의 경로를 그대로 쓰면 그 로그인(세션)을 함께 씁니다.";
      return;
    }
    var shared = profilesWithContextDir(dir);
    if (!shared.length) {
      hint.textContent = "이 경로를 쓰는 프로파일이 없습니다. 저장하면 이 경로에 새 세션이 만들어집니다.";
      return;
    }
    hint.textContent = "같은 세션: " +
      shared.map(profileLabel).join(", ") + " — 로그인도 함께 공유합니다.";
  }

  function openSessionExtension(profile) {
    openProfileModal(null);
    byId("profileContextDir").value = profile.context_dir || "";
    byId("profileSessionPick").value = profile.context_dir || "";
    renderSessionHint();
    var siteInput = byId("profileSite");
    if (siteInput && siteInput.focus) {
      siteInput.focus();
    }
  }

  function openProfileModal(profile) {
    currentProfile = profile || null;
    profileReturnFocus = document.activeElement;
    byId("profileModalTitle").textContent = profile ? "단일 프로파일 편집" : "새 단일 프로파일";
    byId("profileName").value = profile ? (profile.name || "") : "";
    byId("profileSite").value = profile ? (profile.site || "") : "";
    byId("profileKey").value = profile ? (profile.account_key || "") : "";
    byId("profileUrl").value = profile ? (profile.account_url || "") : "";
    byId("profileContextDir").value = profile ? (profile.context_dir || "") : "";
    byId("profileProxy").value = profile ? (profile.proxy_url || "") : "";
    byId("profileStatus").value = profile ? (profile.status || "정상") : "정상";
    byId("profileCapacity").value = profile ? profile.learned_capacity : 500;
    byId("profileCooldownMinutes").value = profile ? profile.learned_cooldown_minutes : 15;
    byId("profilePaceSeconds").value = profile ? (profile.learned_pace_seconds || 0) : 0;
    byId("profilePaceJitter").value = profile ? (profile.learned_pace_jitter || 0.25) : 0.25;
    loadRunRandomForm("profile", profile && profile.run_randomization);
    if (window.SiteSuggestions) {
      window.SiteSuggestions.ensure();
    }
    if (window.UrlSync) {
      window.UrlSync.refresh();
    }
    // 편집할 때는 현재 경로를 그대로 쓰므로 선택 목록은 새 프로파일에서만 노출한다.
    var pickWrap = byId("profileSessionPickWrap");
    if (pickWrap) {
      pickWrap.classList.toggle("hidden", Boolean(profile));
    }
    fillSessionPicker();
    renderSessionHint();
    byId("profileModal").classList.remove("hidden");
  }

  function saveProfile() {
    if (profileSaving) {
      return;
    }
    var payload = {
      name: byId("profileName").value.trim(),
      site: byId("profileSite").value.trim() || null,
      account_key: byId("profileKey").value.trim() || null,
      account_url: byId("profileUrl").value.trim() || null,
      context_dir: byId("profileContextDir").value.trim(),
      proxy_url: byId("profileProxy").value.trim() || null,
      status: byId("profileStatus").value,
      learned_capacity: parseInt(byId("profileCapacity").value, 10) || 500,
      learned_cooldown_minutes: parseInt(byId("profileCooldownMinutes").value, 10) || 15,
      learned_pace_seconds: parseFloat(byId("profilePaceSeconds").value) || 0,
      learned_pace_jitter: parseFloat(byId("profilePaceJitter").value) || 0.25,
      run_randomization: readRunRandomForm("profile")
    };
    var action = currentProfile
      ? window.API.updateProfile(currentProfile.id, payload)
      : window.API.createProfile(payload);
    var button = byId("profileSave");
    profileSaving = true;
    if (button) {
      button.disabled = true;
    }
    action.then(function () {
      closeProfileModal();
      showToast("프로파일이 저장되었습니다.", "success");
      if (window.SiteSuggestions) {
        window.SiteSuggestions.invalidate();
      }
      load();
    }).catch(function (error) {
      showToast(error.message || "프로파일 저장 실패", "error");
    }).finally(function () {
      profileSaving = false;
      if (button) {
        button.disabled = false;
      }
    });
  }

  function closeProfileModal() {
    var modal = byId("profileModal");
    if (modal) {
      modal.classList.add("hidden");
    }
    var target = profileReturnFocus;
    profileReturnFocus = null;
    restoreFocus(target);
  }

  function closeGroupModal() {
    var modal = byId("groupModal");
    if (modal) {
      modal.classList.add("hidden");
    }
    var target = groupReturnFocus;
    groupReturnFocus = null;
    restoreFocus(target);
  }

  function openGroupModal(group) {
    currentGroup = group || null;
    groupReturnFocus = document.activeElement;
    byId("groupModalTitle").textContent = group ? "합동 프로파일 편집" : "새 합동 프로파일";
    byId("groupName").value = group ? (group.name || "") : "";
    byId("groupSite").value = group ? (group.site || "") : "";
    byId("groupKey").value = group ? (group.account_key || "") : "";
    byId("groupUrl").value = group ? (group.account_url || "") : "";
    byId("groupConcurrent").value = group ? (group.concurrent_limit || 1) : 1;
    byId("groupPace").value = group ? (group.pace_seconds || 0) : 0;
    byId("groupShared").checked = group ? Boolean(group.shared_limit) : true;
    loadRunRandomForm("group", group && group.run_randomization);
    if (window.SiteSuggestions) {
      window.SiteSuggestions.ensure();
    }
    if (window.UrlSync) {
      window.UrlSync.refresh();
    }
    var selected = {};
    ((group && group.profile_ids) || []).forEach(function (id) {
      selected[id] = true;
    });
    var container = byId("groupProfileList");
    if (!state.profiles.length) {
      container.innerHTML = '<p class="muted">먼저 단일 프로파일을 등록하세요.</p>';
    } else {
      container.innerHTML = state.profiles.map(function (profile) {
        var checked = selected[profile.id] ? " checked" : "";
        return '<label class="group-profile-item"><input type="checkbox" value="' +
          profile.id + '"' + checked + "> <span>" + escapeHtml(profile.name) +
          (profile.site ? " (" + escapeHtml(profile.site) + ")" : "") + "</span></label>";
      }).join("");
    }
    byId("groupModal").classList.remove("hidden");
  }

  function saveGroup() {
    if (groupSaving) {
      return;
    }
    var ids = [];
    Array.prototype.forEach.call(
      byId("groupProfileList").querySelectorAll("input[type=checkbox]"),
      function (box) {
        if (box.checked) {
          ids.push(parseInt(box.value, 10));
        }
      }
    );
    var payload = {
      name: byId("groupName").value.trim(),
      site: byId("groupSite").value.trim() || null,
      account_key: byId("groupKey").value.trim() || null,
      account_url: byId("groupUrl").value.trim() || null,
      profile_ids: ids,
      concurrent_limit: parseInt(byId("groupConcurrent").value, 10) || 1,
      pace_seconds: parseFloat(byId("groupPace").value) || 0,
      shared_limit: byId("groupShared").checked,
      run_randomization: readRunRandomForm("group")
    };
    var action = currentGroup
      ? window.API.updateProfileGroup(currentGroup.id, payload)
      : window.API.createProfileGroup(payload);
    var button = byId("groupSave");
    groupSaving = true;
    if (button) {
      button.disabled = true;
    }
    action.then(function () {
      closeGroupModal();
      showToast("합동 프로파일이 저장되었습니다.", "success");
      if (window.SiteSuggestions) {
        window.SiteSuggestions.invalidate();
      }
      load();
    }).catch(function (error) {
      showToast(error.message || "합동 프로파일 저장 실패", "error");
    }).finally(function () {
      groupSaving = false;
      if (button) {
        button.disabled = false;
      }
    });
  }

  var issuingPixivIds = Object.create(null);

  function issuePixivToken(profile) {
    var pid = String(profile && profile.id || "");
    if (pid && issuingPixivIds[pid]) {
      showToast("이미 pixiv 토큰 발급이 진행 중입니다.", "info");
      return;
    }
    if (!window.confirm("[" + (profile.name || profile.id) + "]\n\n" +
        "pixiv refresh token 을 발급합니다.\n" +
        "프로파일 브라우저가 열리고, 로그인되어 있으면 자동으로 완료됩니다.\n" +
        "(로그인 화면이 뜨면 로그인하세요. 로그인하면 자동으로 완료됩니다. 최대 10분)\n\n" +
        "진행할까요?")) {
      return;
    }
    if (pid) {
      issuingPixivIds[pid] = true;
    }
    showToast("pixiv 토큰 발급 중… (열린 창을 닫지 마세요)", "info");
    window.API.issuePixivToken(profile.id).then(function (result) {
      if (result && result.ok) {
        showToast("pixiv 토큰 발급 완료" + (result.user ? " · " + result.user : ""), "success");
      } else {
        showToast((result && result.error) || "pixiv 토큰 발급 실패", "error");
      }
      load();
    }).catch(function (error) {
      showToast(error.message || "pixiv 토큰 발급 실패", "error");
    }).finally(function () {
      if (pid) {
        delete issuingPixivIds[pid];
      }
    });
  }

  function launchProfile(profile) {
    showToast("[" + profile.name + "] 브라우저를 여는 중...", "info");
    window.API.launchProfile(profile.id).then(function (result) {
      if (result && result.blocked_by) {
        showToast(
          "같은 세션을 쓰는 [" + (result.blocked_by_name || ("ID " + result.blocked_by)) +
            "] 브라우저가 열려 있습니다. 그 창을 닫은 뒤 다시 시도하세요.",
          "info"
        );
      } else if (result && result.already_running) {
        showToast("이미 브라우저가 실행 중입니다.", "info");
      } else {
        showToast("브라우저에서 로그인/캡차를 완료한 뒤 창을 닫아주세요.", "success");
      }
    }).catch(function (error) {
      var message = error.message || "브라우저 실행 실패";
      showToast(message, "error");
      var hint = byId("playwrightHint");
      if (hint && message.indexOf("playwright") >= 0) {
        hint.textContent = "Playwright 미설치: pip install playwright && playwright install chromium";
      }
    });
  }

  function handleGridAction(event) {
    var button = event.target.closest("button[data-action]");
    if (!button) {
      return;
    }
    var card = button.closest(".profile-card, .group-card, .profile-compact-row");
    if (!card) {
      return;
    }
    var id = parseInt(card.dataset.id, 10);
    var action = button.dataset.action;
    var isProfile = card.dataset.kind === "profile" || card.classList.contains("profile-card");

    if (isProfile) {
      var profile = profileById(id);
      if (!profile) {
        return;
      }
      if (action === "launch") {
        launchProfile(profile);
      } else if (action === "add-session") {
        openSessionExtension(profile);
      } else if (action === "site-keys") {
        if (window.Modals && window.Modals.openSiteKeys) {
          window.Modals.openSiteKeys(profile.site);
        }
      } else if (action === "pixiv-token") {
        issuePixivToken(profile);
      } else if (action === "default") {
        var makeDefault = !profile.is_site_default;
        window.API.setProfileDefault(id, makeDefault).then(function () {
          showToast(
            makeDefault
              ? "[" + profile.name + "] 를 사이트 디폴트로 설정했습니다."
              : "[" + profile.name + "] 사이트 디폴트를 해제했습니다.",
            "success"
          );
          load();
        }).catch(function (error) {
          showToast(error.message || "사이트 디폴트 설정 실패", "error");
        });
      } else if (action === "edit") {
        openProfileModal(profile);
      } else if (action === "reset") {
        if (!window.confirm("[" + profile.name + "] 학습 데이터를 초기화할까요?")) {
          return;
        }
        window.API.resetProfile(id).then(function () {
          showToast("학습 데이터가 초기화되었습니다.", "success");
          load();
        }).catch(function (error) {
          showToast(error.message || "초기화 실패", "error");
        });
      } else if (action === "delete") {
        if (!window.confirm("[" + profile.name + "] 프로파일을 삭제할까요?")) {
          return;
        }
        window.API.deleteProfile(id).then(function () {
          showToast("삭제되었습니다.", "success");
          load();
        }).catch(function (error) {
          showToast(error.message || "삭제 실패", "error");
        });
      }
      return;
    }

    var group = groupById(id);
    if (!group) {
      return;
    }
    if (action === "edit") {
      openGroupModal(group);
    } else if (action === "default") {
      var makeGroupDefault = !group.is_site_default;
      window.API.setProfileGroupDefault(id, makeGroupDefault).then(function () {
        showToast(
          makeGroupDefault
            ? "[" + group.name + "] 를 사이트 디폴트로 설정했습니다."
            : "[" + group.name + "] 사이트 디폴트를 해제했습니다.",
          "success"
        );
        load();
      }).catch(function (error) {
        showToast(error.message || "사이트 디폴트 설정 실패", "error");
      });
    } else if (action === "reset") {
      window.API.resetProfileGroup(id).then(function () {
        showToast("그룹 쿨다운/pace가 초기화되었습니다.", "success");
        load();
      }).catch(function (error) {
        showToast(error.message || "그룹 리셋 실패", "error");
      });
    } else if (action === "delete") {
      if (!window.confirm("[" + group.name + "] 합동 프로파일을 삭제할까요?")) {
        return;
      }
      window.API.deleteProfileGroup(id).then(function () {
        showToast("삭제되었습니다.", "success");
        load();
      }).catch(function (error) {
        showToast(error.message || "삭제 실패", "error");
      });
    }
  }

  function bindModalDismiss() {
    var profileModal = byId("profileModal");
    if (profileModal) {
      profileModal.addEventListener("mousedown", function (event) {
        if (event.target === profileModal) {
          closeProfileModal();
        }
      });
    }
    var groupModal = byId("groupModal");
    if (groupModal) {
      groupModal.addEventListener("mousedown", function (event) {
        if (event.target === groupModal) {
          closeGroupModal();
        }
      });
    }
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape") {
        return;
      }
      var openProfile = profileModal && !profileModal.classList.contains("hidden");
      var openGroup = groupModal && !groupModal.classList.contains("hidden");
      if (!openProfile && !openGroup) {
        return;
      }
      // 이미 처리한 Escape 를 다른 문서 핸들러(modals.js)가 다시 처리하지 않게 막는다.
      event.stopPropagation();
      if (openProfile) {
        closeProfileModal();
      } else {
        closeGroupModal();
      }
    });
  }

  function setupSortable(container, instance, kind) {
    if (instance) {
      try {
        instance.destroy();
      } catch (error) {
        /* noop */
      }
      instance = null;
    }
    if (!container || !state.manualOrder || !window.Sortable) {
      return null;
    }
    return window.Sortable.create(container, {
      animation: 150,
      handle: ".drag-handle",
      draggable: "[data-id]",
      filter: "button, a, input, select, textarea",
      preventOnFilter: true,
      onEnd: function (evt) {
        handleReorder(kind, evt);
      }
    });
  }

  function ensureSortables() {
    profileSortable = setupSortable(byId("profileGrid"), profileSortable, "profile");
    groupSortable = setupSortable(byId("groupGrid"), groupSortable, "group");
  }

  function handleReorder(kind, evt) {
    var container = evt.from;
    if (!container) {
      return;
    }
    var ids = [];
    Array.prototype.forEach.call(container.querySelectorAll("[data-id]"), function (element) {
      var value = parseInt(element.dataset.id, 10);
      if (!isNaN(value) && ids.indexOf(value) < 0) {
        ids.push(value);
      }
    });
    if (!ids.length || evt.oldIndex === evt.newIndex) {
      load();
      return;
    }
    var action = kind === "group"
      ? window.API.reorderProfileGroups(ids)
      : window.API.reorderProfiles(ids);
    action.then(function () {
      load();
    }).catch(function (error) {
      showToast(error.message || "순서 저장 실패", "error");
      load();
    });
  }

  function updateViewButtons() {
    ["grid", "compact"].forEach(function (mode) {
      var id = "profilesView" + mode.charAt(0).toUpperCase() + mode.slice(1);
      var btn = byId(id);
      if (btn) {
        btn.classList.toggle("active", state.view === mode);
      }
    });
    var chip = byId("profilesManualBtn");
    if (chip) {
      chip.classList.toggle("active", state.manualOrder);
    }
  }

  function setView(mode) {
    if (VIEW_MODES.indexOf(mode) < 0 || state.view === mode) {
      return;
    }
    state.view = mode;
    writeLS(LS.view, mode);
    render();
  }

  function toggleManualOrder() {
    state.manualOrder = !state.manualOrder;
    writeLS(LS.manual, state.manualOrder ? "true" : "false");
    showToast(
      state.manualOrder
        ? "수동 순서 모드 ON: ⠿ 핸들을 드래그하세요."
        : "수동 순서 모드 OFF",
      "info"
    );
    render();
  }

  function wireViewControls() {
    var gridBtn = byId("profilesViewGrid");
    if (gridBtn) {
      gridBtn.addEventListener("click", function () {
        setView("grid");
      });
    }
    var compactBtn = byId("profilesViewCompact");
    if (compactBtn) {
      compactBtn.addEventListener("click", function () {
        setView("compact");
      });
    }
    var manualBtn = byId("profilesManualBtn");
    if (manualBtn) {
      manualBtn.addEventListener("click", toggleManualOrder);
    }
    updateViewButtons();
  }

  function init() {
    if (window.UrlSync) {
      window.UrlSync.bind({ url: "profileUrl", site: "profileSite", key: "profileKey" });
      window.UrlSync.bind({ url: "groupUrl", site: "groupSite", key: "groupKey" });
    }
    var newProfileBtn = byId("newProfileBtn");
    if (newProfileBtn) {
      newProfileBtn.addEventListener("click", function () {
        openProfileModal(null);
      });
    }
    var newGroupBtn = byId("newGroupBtn");
    if (newGroupBtn) {
      newGroupBtn.addEventListener("click", function () {
        openGroupModal(null);
      });
    }
    var refreshBtn = byId("profilesRefreshBtn");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", load);
    }
    var profileGrid = byId("profileGrid");
    if (profileGrid) {
      profileGrid.addEventListener("click", handleGridAction);
    }
    var groupGrid = byId("groupGrid");
    if (groupGrid) {
      groupGrid.addEventListener("click", handleGridAction);
    }
    var sessionPick = byId("profileSessionPick");
    if (sessionPick) {
      sessionPick.addEventListener("change", function () {
        byId("profileContextDir").value = sessionPick.value || "";
        renderSessionHint();
      });
    }
    var contextInput = byId("profileContextDir");
    if (contextInput) {
      contextInput.addEventListener("input", renderSessionHint);
    }
    var profileRunRandomMode = byId("profileRunRandomMode");
    if (profileRunRandomMode) {
      profileRunRandomMode.addEventListener("change", function () {
        syncRunRandomFields("profile");
      });
    }
    var groupRunRandomMode = byId("groupRunRandomMode");
    if (groupRunRandomMode) {
      groupRunRandomMode.addEventListener("change", function () {
        syncRunRandomFields("group");
      });
    }
    byId("profileSave").addEventListener("click", saveProfile);
    byId("profileCancel").addEventListener("click", closeProfileModal);
    byId("groupSave").addEventListener("click", saveGroup);
    byId("groupCancel").addEventListener("click", closeGroupModal);
    wireViewControls();
    bindModalDismiss();
    // 1초 카운트다운은 프로파일 탭이 보일 때만 의미가 있다. 다른 탭·백그라운드에서
    // DOM 을 다시 쓰거나 쿨다운 만료로 목록을 재조회하지 않는다(탭 진입 시 Nav 가 refresh 한다).
    if (!tickTimer) {
      tickTimer = window.setInterval(function () {
        if (document.hidden || !isProfilesActive()) {
          return;
        }
        updateCountdowns();
      }, 1000);
    }
    load();
  }

  function isProfilesActive() {
    var panel = byId("view-profiles");
    if (!panel || !panel.classList) {
      return true;
    }
    return !panel.classList.contains("hidden") && panel.classList.contains("active");
  }

  function focusProfile(profileId) {
    return load().then(function () {
      var card = document.querySelector('#profileGrid [data-id="' + profileId + '"]');
      if (!card) {
        showToast("해당 프로파일을 찾을 수 없습니다.", "info");
        return;
      }
      card.classList.add("locate-flash");
      if (card.scrollIntoView) {
        card.scrollIntoView({ block: "center", behavior: "smooth" });
      }
      window.setTimeout(function () {
        card.classList.remove("locate-flash");
      }, 2600);
      var profile = profileById(profileId);
      if (profile) {
        var mode = state.view === "compact" ? "compact" : "grid";
        if (mode === "grid") {
          openProfileModal(profile);
        }
      }
    });
  }

  window.Profiles = {
    init: init,
    refresh: load,
    render: render,
    focusProfile: focusProfile
  };
})(window, document);
