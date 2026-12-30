(function (window, document) {
  "use strict";

  var POLL_MS = 5000;
  var FAST_POLL_MS = 1500;
  var INVITE_FRAGMENT = "friend-invite";

  var PHASE_LABEL = {
    starting: "준비",
    connect: "연결",
    compare: "비교",
    source: "소스",
    done: "완료",
    error: "오류"
  };

  var FALLBACK_PERMISSIONS = [
    { key: "share_status", label: "접속 상태 공유" },
    { key: "share_sources", label: "소스 현황 공유" },
    { key: "share_files", label: "자료 내려주기" },
    { key: "allow_upload", label: "자료 받기" },
    { key: "allow_requests", label: "수집 요청 허용" }
  ];

  var PERMISSION_KEYS = FALLBACK_PERMISSIONS.map(function (item) {
    return item.key;
  });

  var state = {
    overview: null,   // GET /api/friends
    status: null,     // GET /api/friends/status (마지막 응답)
    config: null,     // GET /api/peer/config (고급: 수동 피어)
    presence: {},     // friend id → presence
    rows: {},
    panels: {},       // friend id → {sources, gaps, collect, perms} 패널 상태(재렌더 시 복원)
    loaded: false,
    tokenVisible: false,
    preview: null,
    inviteResult: null,
    seenRequestIds: null,
    syncRun: false,   // 직전 폴링에서 동기화가 실행 중이었는지
    reportAt: "",     // 이미 알린 보고서 시각(토스트 중복 방지)
    pollCount: 0,
    timer: null,
    interval: 0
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

  function fmtEpoch(value) {
    var seconds = Number(value || 0);
    if (!seconds) {
      return "-";
    }
    return fmtTime(seconds * 1000);
  }

  function fmtNumber(value) {
    var n = Number(value || 0);
    return n.toLocaleString();
  }

  function fmtBytes(value) {
    var n = Number(value || 0);
    if (n < 1024) {
      return n + " B";
    }
    var units = ["KB", "MB", "GB", "TB"];
    var i = -1;
    do {
      n /= 1024;
      i += 1;
    } while (n >= 1024 && i < units.length - 1);
    return n.toFixed(1) + " " + units[i];
  }

  function fmtDuration(value) {
    var seconds = Math.max(0, Math.round(Number(value) || 0));
    if (seconds < 60) {
      return seconds + "초";
    }
    var minutes = Math.floor(seconds / 60);
    if (minutes < 60) {
      return minutes + "분 " + (seconds % 60) + "초";
    }
    return Math.floor(minutes / 60) + "시간 " + (minutes % 60) + "분";
  }

  function maskToken(token) {
    var text = String(token || "");
    if (!text) {
      return "(없음)";
    }
    if (text.length <= 4) {
      return "••••";
    }
    return text.slice(0, 4) + "••••••••";
  }

  function fmtRemaining(expiresAt) {
    var remain = Number(expiresAt || 0) - Date.now() / 1000;
    if (!isFinite(remain) || remain <= 0) {
      return "만료됨";
    }
    var hours = Math.floor(remain / 3600);
    var minutes = Math.floor((remain % 3600) / 60);
    if (hours >= 24) {
      var days = Math.floor(hours / 24);
      return days + "일 " + (hours % 24) + "시간 남음";
    }
    if (hours > 0) {
      return hours + "시간 " + minutes + "분 남음";
    }
    if (minutes > 0) {
      return minutes + "분 남음";
    }
    return "1분 미만 남음";
  }

  function fallbackCopy(text, done) {
    var input = document.createElement("textarea");
    input.value = text;
    input.setAttribute("readonly", "");
    input.style.position = "fixed";
    input.style.opacity = "0";
    document.body.appendChild(input);
    input.select();
    var ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (error) {
      ok = false;
    }
    document.body.removeChild(input);
    if (ok) {
      done();
    } else {
      showToast("복사에 실패했습니다.", "error");
    }
  }

  function copyText(text, message) {
    if (!text) {
      return;
    }
    function done() {
      showToast(message || "복사했습니다.", "success");
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(function () {
        fallbackCopy(text, done);
      });
    } else {
      fallbackCopy(text, done);
    }
  }

  function setChecked(id, value) {
    var el = byId(id);
    if (el) {
      el.checked = value === true;
    }
  }

  function setSelected(id, value) {
    var el = byId(id);
    if (el) {
      el.value = value || "skip";
    }
  }

  function selectedValue(id, fallback) {
    var el = byId(id);
    return (el && el.value) || fallback;
  }

  // ---- 데이터 조회 ------------------------------------------------------

  function findFriend(id) {
    var list = (state.overview && state.overview.friends) || [];
    for (var i = 0; i < list.length; i += 1) {
      if (String(list[i].id) === String(id)) {
        return list[i];
      }
    }
    return null;
  }

  function permissionMeta() {
    var meta = state.overview && state.overview.permissions_meta;
    return (meta && meta.length) ? meta : FALLBACK_PERMISSIONS;
  }

  function presenceEnabled() {
    var settings = (state.overview && state.overview.settings) || {};
    return settings.presence_enabled !== false;
  }

  function presenceOf(id) {
    if (Object.prototype.hasOwnProperty.call(state.presence, String(id))) {
      return state.presence[String(id)] || {};
    }
    var friend = findFriend(id);
    return (friend && friend.presence) || {};
  }

  function presenceState(presence) {
    var data = presence || {};
    if (data.token_invalid) {
      return { key: "token", label: "재연결 필요" };
    }
    if (data.hidden) {
      return { key: "hidden", label: "상태 비공개" };
    }
    if (data.online) {
      return { key: "online", label: "온라인" };
    }
    if (data.checked_at || data.error) {
      return { key: "offline", label: "오프라인" };
    }
    return { key: "unknown", label: presenceEnabled() ? "확인 중" : "확인 안 됨" };
  }

  function badge(text, cls) {
    return '<span class="friend-badge ' + cls + '">' + escapeHtml(text) + "</span>";
  }

  function allowsHtml(presence) {
    var data = presence || {};
    if (data.token_invalid) {
      return badge("친구가 내 토큰을 모릅니다 · 다시 초대 필요", "off");
    }
    if (data.hidden) {
      return badge("상태 비공개", "off");
    }
    if (!data.online) {
      return badge("허용 범위 확인 안 됨", "idle");
    }
    var allows = data.allows || {};
    var parts = [];
    if (allows.share_status === false) {
      parts.push(badge("상태 비공개", "off"));
    }
    if (allows.share_sources === false) {
      parts.push(badge("소스 비공개", "off"));
    }
    parts.push(badge(allows.share_files ? "자료 받기 허용" : "자료 받기 불가", allows.share_files ? "on" : "off"));
    parts.push(badge(allows.allow_upload ? "자료 보내기 허용" : "자료 보내기 불가", allows.allow_upload ? "on" : "off"));
    parts.push(badge(allows.allow_requests ? "수집 요청 허용" : "수집 요청 불가", allows.allow_requests ? "on" : "off"));
    return parts.join("");
  }

  function syncRunning() {
    return Boolean(state.status && state.status.sync && state.status.sync.running);
  }

  // ---- 내 노드 ----------------------------------------------------------

  function renderNodeInfo() {
    var overview = state.overview || {};
    var node = overview.node || {};
    var settings = overview.settings || {};

    var nameInput = byId("friendNodeNameInput");
    if (nameInput && document.activeElement !== nameInput) {
      nameInput.value = node.name || "";
    }
    var urlInput = byId("friendNodeUrlInput");
    if (urlInput && document.activeElement !== urlInput) {
      urlInput.value = settings.node_url || "";
    }
    var idText = byId("friendNodeIdText");
    if (idText) {
      idText.textContent = node.node_id || "-";
    }
    var autoUrl = byId("friendNodeAutoUrl");
    if (autoUrl) {
      autoUrl.textContent = node.url || "(자동 주소 없음)";
    }

    var urls = [];
    [node.url, node.local_url].concat(node.urls || []).forEach(function (url) {
      if (url && urls.indexOf(url) < 0) {
        urls.push(url);
      }
    });
    var urlsEl = byId("friendNodeUrlsText");
    if (urlsEl) {
      urlsEl.textContent = urls.length ? urls.join("\n") : "주소 후보 없음";
    }
  }

  function saveNodeName() {
    var input = byId("friendNodeNameInput");
    var name = input ? input.value.trim() : "";
    if (!name) {
      showToast("노드 이름을 입력하세요.", "info");
      return;
    }
    window.API.friendSettingsSave({ name: name }).then(function (result) {
      if (state.overview && result && result.settings) {
        state.overview.node = state.overview.node || {};
        state.overview.node.name = result.settings.name || name;
      }
      renderNodeInfo();
      showToast("노드 이름이 저장되었습니다.", "success");
    }).catch(function (error) {
      showToast(error.message || "노드 이름 저장 실패", "error");
    });
  }

  function saveNodeUrl() {
    var input = byId("friendNodeUrlInput");
    var url = input ? input.value.trim() : "";
    window.API.friendSettingsSave({ node_url: url }).then(function (result) {
      if (state.overview && result && result.settings) {
        state.overview.settings = state.overview.settings || {};
        state.overview.settings.node_url = result.settings.node_url || "";
      }
      renderNodeInfo();
      showToast(url ? "접속 주소가 저장되었습니다." : "접속 주소를 비웠습니다(자동 선택).", "success");
    }).catch(function (error) {
      showToast(error.message || "접속 주소 저장 실패", "error");
    });
  }

  // ---- 초대 -------------------------------------------------------------

  function inviteList() {
    return (state.overview && state.overview.invites) || [];
  }

  function shortCode(code) {
    var text = String(code || "");
    return text.length > 8 ? text.slice(0, 8) : text;
  }

  function renderInviteResult() {
    var box = byId("friendInviteResult");
    if (!box) {
      return;
    }
    var data = state.inviteResult;
    if (!data) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML =
      '<p class="friend-hint">아래 링크(또는 코드)를 상대에게 보내세요. 상대가 자기 PC에서 열면 이 노드로 친구 요청을 보냅니다.</p>' +
      '<input class="friend-link-input" type="text" readonly value="' + escapeHtml(data.link || "") + '">' +
      '<div class="friend-invite-line">' +
        '<span class="friend-field-label">코드</span>' +
        '<code class="peer-mono-inline" title="' + escapeHtml(data.code || "") + '">' + escapeHtml(data.code || "-") + "</code>" +
        '<button class="btn btn-sm" type="button" data-action="copy-link">링크 복사</button>' +
        '<button class="btn btn-sm" type="button" data-action="copy-code">코드 복사</button>' +
        '<span class="muted" data-exp="' + escapeHtml(String(data.expires_at || 0)) + '">' +
          escapeHtml(fmtRemaining(data.expires_at)) + "</span>" +
        '<button class="btn btn-sm" type="button" data-action="dismiss-result">닫기</button>' +
      "</div>";
  }

  function renderInvites() {
    var box = byId("friendInviteList");
    if (!box) {
      return;
    }
    var list = inviteList();
    if (!list.length) {
      box.innerHTML = '<p class="muted">사용 가능한 초대가 없습니다.</p>';
      return;
    }
    box.innerHTML = list.map(function (item) {
      var label = item.memo || item.label || "";
      return '<div class="friend-invite-row" data-invite="' + escapeHtml(item.code || "") + '">' +
        '<code class="peer-mono-inline friend-invite-code" title="' + escapeHtml(item.code || "") + '">' +
          escapeHtml(shortCode(item.code)) + "</code>" +
        '<span class="friend-invite-memo">' + escapeHtml(label || "(메모 없음)") + "</span>" +
        '<span class="muted" data-exp="' + escapeHtml(String(item.expires_at || 0)) + '">' +
          escapeHtml(fmtRemaining(item.expires_at)) + "</span>" +
        '<button class="btn btn-sm danger" type="button" data-action="revoke-invite" data-code="' +
          escapeHtml(item.code || "") + '">취소</button>' +
        "</div>";
    }).join("");
  }

  function updateInviteTimes() {
    var nodes = document.querySelectorAll("#view-peer [data-exp]");
    Array.prototype.forEach.call(nodes, function (el) {
      el.textContent = fmtRemaining(el.dataset.exp);
    });
  }

  function createInvite() {
    var hoursEl = byId("friendInviteHours");
    var memoEl = byId("friendInviteMemo");
    var hours = hoursEl ? parseFloat(hoursEl.value) : 24;
    if (isNaN(hours) || hours <= 0) {
      hours = 24;
    }
    window.API.friendInvite({
      hours: hours,
      memo: memoEl ? memoEl.value.trim() : ""
    }).then(function (result) {
      state.inviteResult = result;
      renderInviteResult();
      updateInviteTimes();
      if (memoEl) {
        memoEl.value = "";
      }
      showToast("초대 링크를 만들었습니다.", "success");
      return loadOverview();
    }).catch(function (error) {
      showToast(error.message || "초대 링크 생성 실패", "error");
    });
  }

  function revokeInvite(code) {
    if (!window.confirm("이 초대를 취소할까요?")) {
      return;
    }
    window.API.friendInviteRevoke(code).then(function (result) {
      if (state.overview) {
        state.overview.invites = (result && result.invites) || [];
      }
      renderInvites();
      showToast("초대를 취소했습니다.", "success");
    }).catch(function (error) {
      showToast(error.message || "초대 취소 실패", "error");
    });
  }

  function extractInviteCode(raw) {
    var text = String(raw || "").trim();
    if (!text) {
      return "";
    }
    var marker = INVITE_FRAGMENT + "=";
    var at = text.indexOf(marker);
    if (at >= 0) {
      text = text.slice(at + marker.length);
    } else if (text.charAt(0) === "#") {
      text = text.slice(1);
    }
    return text.split(/[#?&\s]/)[0];
  }

  function setOpenResult(message, type) {
    var el = byId("friendOpenResult");
    if (!el) {
      return;
    }
    if (!message) {
      el.classList.add("hidden");
      el.textContent = "";
      el.className = "friend-open-result hidden";
      return;
    }
    el.className = "friend-open-result " + (type || "info");
    el.textContent = message;
    el.classList.remove("hidden");
  }

  function openInvite() {
    var input = byId("friendOpenCodeInput");
    var code = extractInviteCode(input ? input.value : "");
    if (!code) {
      showToast("초대 코드 또는 링크를 입력하세요.", "info");
      setOpenResult("초대 코드 또는 링크를 입력하세요.", "error");
      return;
    }
    setOpenResult("요청을 보내는 중…", "info");
    window.API.friendOpen(code).then(function (result) {
      if (result && result.status === "already_friends") {
        setOpenResult("이미 친구입니다.", "info");
      } else {
        setOpenResult("요청을 보냈습니다. 상대가 수락하면 친구가 됩니다.", "success");
      }
      if (input) {
        input.value = "";
      }
      showToast("친구 요청을 보냈습니다.", "success");
      return loadOverview();
    }).catch(function (error) {
      setOpenResult(error.message || "친구 요청 전송 실패", "error");
      showToast(error.message || "친구 요청 전송 실패", "error");
    });
  }

  // ---- 요청 -------------------------------------------------------------

  function requestRowHtml(item, direction) {
    var actions = direction === "in"
      ? '<button class="btn btn-sm primary" type="button" data-action="accept" data-id="' + escapeHtml(item.id) + '">수락</button>' +
        '<button class="btn btn-sm danger" type="button" data-action="reject" data-id="' + escapeHtml(item.id) + '">거절</button>'
      : '<button class="btn btn-sm" type="button" data-action="cancel" data-id="' + escapeHtml(item.id) + '">취소</button>';
    var meta = [];
    if (item.url) {
      meta.push(item.url);
    }
    meta.push("요청 " + fmtTime(item.created_at));
    if (item.memo) {
      meta.push("메모: " + item.memo);
    }
    return '<article class="friend-request-row">' +
      '<div class="friend-request-main">' +
        "<b>" + escapeHtml(item.name || item.node_id || "(이름 없음)") + "</b>" +
        '<div class="muted friend-request-meta">' + escapeHtml(meta.join(" · ")) + "</div>" +
      "</div>" +
      '<div class="friend-request-actions">' + actions + "</div>" +
      "</article>";
  }

  function updateRequestBadge(count) {
    var badgeEl = byId("friendNavBadge");
    if (!badgeEl) {
      return;
    }
    var value = Number(count || 0);
    badgeEl.textContent = value > 99 ? "99+" : String(value);
    badgeEl.classList.toggle("hidden", value === 0);
  }

  function trackIncomingRequests(incoming) {
    var ids = incoming.map(function (item) {
      return String(item.id);
    });
    updateRequestBadge(ids.length);
    if (state.seenRequestIds === null) {
      state.seenRequestIds = {};
      ids.forEach(function (id) {
        state.seenRequestIds[id] = true;
      });
      return;
    }
    incoming.forEach(function (item) {
      var id = String(item.id);
      if (!state.seenRequestIds[id]) {
        state.seenRequestIds[id] = true;
        showToast("새 친구 요청: " + (item.name || item.node_id || item.url || "(이름 없음)"), "info");
      }
    });
  }

  function renderRequests() {
    var list = ((state.overview && state.overview.requests) || []).filter(function (item) {
      return item.status === "pending";
    });
    var incoming = list.filter(function (item) {
      return item.direction === "in";
    });
    var outgoing = list.filter(function (item) {
      return item.direction === "out";
    });
    trackIncomingRequests(incoming);

    var inBlock = byId("friendRequestsIn");
    var inList = byId("friendRequestsInList");
    if (inBlock && inList) {
      inBlock.classList.toggle("hidden", incoming.length === 0);
      inList.innerHTML = incoming.map(function (item) {
        return requestRowHtml(item, "in");
      }).join("");
    }

    var outBlock = byId("friendRequestsOut");
    var outList = byId("friendRequestsOutList");
    if (outBlock && outList) {
      outBlock.classList.toggle("hidden", outgoing.length === 0);
      outList.innerHTML = outgoing.map(function (item) {
        return requestRowHtml(item, "out");
      }).join("");
    }

    var empty = byId("friendRequestsEmpty");
    if (empty) {
      empty.classList.toggle("hidden", list.length > 0);
    }
  }

  function acceptRequest(id) {
    window.API.friendRequestAccept(id).then(function (result) {
      if (result && result.ok) {
        showToast("친구 요청을 수락했습니다.", "success");
      } else {
        showToast((result && result.error) || "수락했지만 상대에게 알리지 못했습니다.", "error");
      }
      return reload();
    }).catch(function (error) {
      showToast(error.message || "수락 실패", "error");
    });
  }

  function rejectRequest(id) {
    window.API.friendRequestReject(id).then(function () {
      showToast("요청을 거절했습니다.", "success");
      return reload();
    }).catch(function (error) {
      showToast(error.message || "거절 실패", "error");
    });
  }

  function cancelRequest(id) {
    window.API.friendRequestCancel(id).then(function () {
      showToast("보낸 요청을 취소했습니다.", "success");
      return reload();
    }).catch(function (error) {
      showToast(error.message || "취소 실패", "error");
    });
  }

  // ---- 친구 목록 --------------------------------------------------------

  function friendRowHtml(friend) {
    var permissions = friend.permissions || {};
    var options = friend.options || {};
    var permHtml = permissionMeta().map(function (meta) {
      return '<label class="friend-perm"><span>' + escapeHtml(meta.label) + "</span>" +
        '<input type="checkbox" data-action="perm" data-key="' + escapeHtml(meta.key) + '"' +
        ' aria-label="' + escapeHtml(meta.label) + '"' +
        (permissions[meta.key] ? " checked" : "") + "></label>";
    }).join("");
    var hours = options.auto_hours != null ? options.auto_hours : 6;
    var tokenBadge = friend.has_token ? "" : badge("상대 토큰 없음", "warn");

    return '<header class="friend-card-head">' +
        '<div class="friend-title">' +
          '<input class="friend-name-input" type="text" data-action="rename" aria-label="친구 이름"' +
            ' value="' + escapeHtml(friend.name || "") + '" placeholder="이름">' +
          '<span class="friend-url muted">' + escapeHtml(friend.url || "-") + "</span>" +
        "</div>" +
        '<div class="friend-head-badges">' +
          '<span class="friend-presence" data-ref="presence">확인 중</span>' +
          '<span class="friend-badge hidden" data-ref="report-badge"></span>' +
          tokenBadge +
        "</div>" +
      "</header>" +
      '<p class="friend-meta muted" data-ref="meta"></p>' +
      '<div class="friend-allows" data-ref="allows"></div>' +
      '<p class="friend-error hidden" data-ref="error"></p>' +
      '<details class="friend-perms">' +
        "<summary>권한 · 자동 동기화 <span class=\"muted\">(변경하면 바로 저장됩니다)</span></summary>" +
        '<div class="friend-perm-grid">' + permHtml + "</div>" +
        '<div class="friend-options-row">' +
          '<label class="friend-perm"><span>자동 동기화</span>' +
            '<input type="checkbox" data-action="auto-sync" aria-label="자동 동기화"' +
            (options.auto_sync ? " checked" : "") + "></label>" +
          '<label class="friend-perm"><span>주기 (시간)</span>' +
            '<input type="number" class="friend-hours-input" data-action="auto-hours"' +
            ' aria-label="동기화 주기 (시간)" min="0.25" step="0.25" value="' +
              escapeHtml(String(hours)) + '"></label>' +
        "</div>" +
      "</details>" +
      '<div class="friend-actions">' +
        '<button class="btn btn-sm" type="button" data-action="refresh">↻ 새로고침</button>' +
        '<button class="btn btn-sm" type="button" data-action="sources">소스 보기</button>' +
        '<button class="btn btn-sm" type="button" data-action="gaps">공백 미리보기</button>' +
        '<button class="btn btn-sm primary" type="button" data-action="sync">동기화</button>' +
        '<button class="btn btn-sm" type="button" data-action="collect">자료 요청</button>' +
        '<button class="btn btn-sm danger" type="button" data-action="delete">삭제</button>' +
      "</div>" +
      '<div class="friend-panel hidden" data-ref="sources"></div>' +
      '<div class="friend-panel hidden" data-ref="gaps"></div>' +
      '<div class="friend-collect hidden" data-ref="collect">' +
        '<div class="friend-collect-grid">' +
          '<input type="text" data-ref="site" aria-label="요청 사이트" placeholder="site (예: arcalive)">' +
          '<input type="text" data-ref="key" aria-label="요청 키" placeholder="key (예: 12345)">' +
          '<input type="text" data-ref="url" aria-label="요청 주소" placeholder="또는 주소 하나만 입력">' +
          '<input type="text" data-ref="message" aria-label="요청 메모" placeholder="메모 (선택)">' +
        "</div>" +
        '<div class="friend-collect-actions">' +
          '<button class="btn btn-sm primary" type="button" data-action="collect-send">요청 보내기</button>' +
          '<button class="btn btn-sm" type="button" data-action="collect-close">닫기</button>' +
        "</div>" +
      "</div>";
  }

  function cacheRow(article, friend) {
    var id = String(friend.id);
    state.rows[id] = {
      el: article,
      presence: article.querySelector('[data-ref="presence"]'),
      meta: article.querySelector('[data-ref="meta"]'),
      allows: article.querySelector('[data-ref="allows"]'),
      error: article.querySelector('[data-ref="error"]'),
      reportBadge: article.querySelector('[data-ref="report-badge"]'),
      sources: article.querySelector('[data-ref="sources"]'),
      gaps: article.querySelector('[data-ref="gaps"]'),
      collect: article.querySelector('[data-ref="collect"]'),
      perms: article.querySelector("details.friend-perms"),
      syncBtn: article.querySelector('button[data-action="sync"]')
    };
    var details = state.rows[id].perms;
    if (details) {
      details.addEventListener("toggle", function () {
        panelState(id).perms = details.open;
      });
    }
  }

  // ---- 패널 상태(접속 상태 폴링으로 행이 다시 그려져도 유지) --------------
  function panelState(id) {
    var key = String(id);
    if (!state.panels[key]) {
      state.panels[key] = {};
    }
    return state.panels[key];
  }

  function panelEl(id, name) {
    var row = state.rows[String(id)];
    return row ? row[name] : null;
  }

  function writePanel(id, name, html) {
    var entry = panelState(id)[name] || {};
    entry.open = true;
    entry.html = html;
    panelState(id)[name] = entry;
    var el = panelEl(id, name);
    if (el) {
      el.innerHTML = html;
      el.classList.remove("hidden");
    }
  }

  function closePanel(id, name) {
    panelState(id)[name] = { open: false, html: "" };
    var el = panelEl(id, name);
    if (el) {
      el.innerHTML = "";
      el.classList.add("hidden");
    }
  }

  function restorePanels(id) {
    var cached = state.panels[String(id)];
    var row = state.rows[String(id)];
    if (!cached || !row) {
      return;
    }
    ["sources", "gaps"].forEach(function (name) {
      var entry = cached[name];
      if (!entry || !entry.open || !row[name]) {
        return;
      }
      row[name].classList.remove("hidden");
      row[name].innerHTML = entry.html || "";
    });
    var collect = cached.collect;
    if (collect && row.collect) {
      row.collect.classList.toggle("hidden", !collect.open);
    }
    if (row.perms && cached.perms != null) {
      row.perms.open = Boolean(cached.perms);
    }
  }

  function renderFriends() {
    var list = byId("friendList");
    if (!list) {
      return;
    }
    var friends = (state.overview && state.overview.friends) || [];
    state.rows = {};
    list.innerHTML = "";
    friends.forEach(function (friend) {
      var article = document.createElement("article");
      article.className = "friend-card";
      article.dataset.id = String(friend.id);
      article.innerHTML = friendRowHtml(friend);
      list.appendChild(article);
      cacheRow(article, friend);
    });
    var empty = byId("friendEmpty");
    if (empty) {
      empty.classList.toggle("hidden", friends.length > 0);
    }
    friends.forEach(function (friend) {
      applyPresence(friend.id);
      restorePanels(friend.id);
    });
  }

  function friendReportText(report) {
    if (!report || !report.at) {
      return "";
    }
    var bits = [];
    if (report.pull) {
      bits.push("당김 " + fmtNumber(report.pull));
    }
    if (report.push) {
      bits.push("밀어줌 " + fmtNumber(report.push));
    }
    if (report.conflicts) {
      bits.push("충돌 " + fmtNumber(report.conflicts));
    }
    if (report.resumed) {
      bits.push("이어전송 " + fmtNumber(report.resumed));
    }
    if (report.skipped) {
      bits.push("건너뜀 " + fmtNumber(report.skipped));
    }
    if (report.errors) {
      bits.push("오류 " + fmtNumber(report.errors));
    }
    var head = report.ok === false
      ? "최근 동기화 실패"
      : (report.cancelled ? "최근 동기화 중지" : "최근 동기화");
    var text = head +
      (bits.length ? " " + bits.join(" · ") : " (변경 없음)");
    if (report.error) {
      text += " — " + report.error;
    }
    return text;
  }

  function applyPresence(id) {
    var row = state.rows[String(id)];
    if (!row) {
      return;
    }
    var friend = findFriend(id) || {};
    var presence = presenceOf(id);
    var info = presenceState(presence);

    if (row.presence) {
      row.presence.className = "friend-presence friend-presence-" + info.key;
      row.presence.textContent = info.label;
    }

    if (row.meta) {
      var parts = [];
      if (friend.last_seen) {
        parts.push("마지막 접속 " + fmtTime(friend.last_seen));
      }
      if (presence.checked_at) {
        parts.push("마지막 확인 " + fmtEpoch(presence.checked_at));
      }
      var status = presence.status || {};
      if (presence.online && !presence.hidden && status.sources != null) {
        parts.push("상대 소스 " + fmtNumber(status.sources) + "개");
      }
      if (friend.last_sync_at) {
        parts.push("마지막 동기화 " + fmtTime(friend.last_sync_at));
      }
      if (friend.last_report) {
        parts.push(friendReportText(friend.last_report));
      }
      if (friend.next_auto_sync) {
        parts.push("다음 자동 동기화 " + fmtTime(friend.next_auto_sync));
      }
      row.meta.textContent = parts.length ? parts.join(" · ") : "확인 기록이 없습니다.";
    }

    if (row.reportBadge) {
      var report = friend.last_report || null;
      var bad = Boolean(report && (report.ok === false || report.errors));
      row.reportBadge.className = "friend-badge" + (bad ? (report.ok === false ? " off" : " warn") : " hidden");
      row.reportBadge.textContent = bad
        ? (report.ok === false ? "동기화 실패" : "오류 " + fmtNumber(report.errors))
        : "";
      row.reportBadge.title = bad && report.error ? String(report.error) : "";
    }

    if (row.allows) {
      row.allows.innerHTML = allowsHtml(presence);
    }

    if (row.error) {
      if (presence.error) {
        row.error.textContent = presence.error;
        row.error.classList.remove("hidden");
      } else {
        row.error.textContent = "";
        row.error.classList.add("hidden");
      }
    }

    if (row.syncBtn) {
      row.syncBtn.disabled = syncRunning();
    }
  }

  function applyAllPresence() {
    Object.keys(state.rows).forEach(function (id) {
      applyPresence(id);
    });
  }

  function collectPermissions(article) {
    var result = {};
    PERMISSION_KEYS.forEach(function (key) {
      result[key] = true;
    });
    var boxes = article.querySelectorAll('input[data-action="perm"]');
    Array.prototype.forEach.call(boxes, function (box) {
      result[box.dataset.key] = box.checked;
    });
    return result;
  }

  function saveFriendSettings(id, article, message) {
    var hoursInput = article.querySelector('input[data-action="auto-hours"]');
    var autoBox = article.querySelector('input[data-action="auto-sync"]');
    var hours = hoursInput ? parseFloat(hoursInput.value) : 6;
    if (isNaN(hours) || hours < 0.25) {
      hours = 6;
      if (hoursInput) {
        hoursInput.value = "6";
      }
    }
    var payload = {
      permissions: collectPermissions(article),
      options: {
        auto_sync: Boolean(autoBox && autoBox.checked),
        auto_hours: hours
      }
    };
    window.API.friendUpdate(id, payload).then(function (result) {
      var friend = findFriend(id);
      if (friend && result && result.friend) {
        friend.permissions = result.friend.permissions || friend.permissions;
        friend.options = result.friend.options || friend.options;
      }
      if (message) {
        showToast(message, "success");
      }
    }).catch(function (error) {
      showToast(error.message || "친구 설정 저장 실패", "error");
    });
  }

  function renameFriend(id, input) {
    var name = input.value.trim();
    window.API.friendUpdate(id, { name: name }).then(function (result) {
      var friend = findFriend(id);
      if (friend && result && result.friend) {
        friend.name = result.friend.name;
      }
      showToast("이름이 저장되었습니다.", "success");
    }).catch(function (error) {
      showToast(error.message || "이름 저장 실패", "error");
      var friend = findFriend(id);
      if (friend && input) {
        input.value = friend.name || "";
      }
    });
  }

  function refreshFriend(id) {
    showToast("접속 상태를 확인하는 중…", "info");
    window.API.friendRefresh(id).then(function (result) {
      state.presence[String(id)] = (result && result.presence) || {};
      applyPresence(id);
      var presence = (result && result.presence) || {};
      var info = presenceState(presence);
      showToast("접속 상태: " + info.label, presence.online ? "success" : "info");
    }).catch(function (error) {
      showToast(error.message || "접속 상태 확인 실패", "error");
    });
  }

  function toggleSources(id) {
    if (!panelEl(id, "sources")) {
      return;
    }
    var entry = panelState(id).sources;
    if (entry && entry.open) {
      closePanel(id, "sources");
      return;
    }
    writePanel(id, "sources", '<p class="muted">소스 목록을 불러오는 중…</p>');
    window.API.friendSources(id).then(function (result) {
      if (!result || result.hidden) {
        writePanel(id, "sources", '<p class="muted">상대가 소스 현황 공유를 꺼 두었습니다.</p>');
        return;
      }
      if (result.error) {
        writePanel(id, "sources", '<p class="friend-error-text">' + escapeHtml(result.error) + "</p>");
        return;
      }
      var sources = result.sources || [];
      if (!sources.length) {
        writePanel(id, "sources", '<p class="muted">공유된 소스가 없습니다.</p>');
        return;
      }
      writePanel(id, "sources", '<ul class="friend-source-list">' + sources.map(function (item) {
        var label = String(item.site || "") + (item.key ? ":" + item.key : "");
        return "<li>" + escapeHtml(item.name || label) +
          ' <span class="muted">' + escapeHtml(label) + "</span>" +
          '<span class="friend-badge ' + (item.exists ? "on" : "off") + '">' +
            (item.exists ? "보관 있음" : "없음") + "</span></li>";
      }).join("") + "</ul>");
    }).catch(function (error) {
      writePanel(id, "sources", '<p class="friend-error-text">' + escapeHtml(error.message || "소스 조회 실패") + "</p>");
    });
  }

  function gapReports(payload) {
    var report = payload && payload.report;
    if (!report) {
      return [];
    }
    if (Array.isArray(report)) {
      return report;
    }
    if (Array.isArray(report.reports)) {
      return report.reports;
    }
    if (report.sources || report.peer) {
      return [report];
    }
    return [];
  }

  function gapSourceKeys(entry, reports) {
    var known = entry.keys || [];
    var index = {};
    known.forEach(function (item) {
      index[item.key] = true;
    });
    reports.forEach(function (report) {
      ((report && report.sources) || []).forEach(function (source) {
        var key = String(source.site || "") + (source.key ? ":" + source.key : "");
        if (!source.key || index[key]) {
          return;
        }
        index[key] = true;
        known.push({ key: key, name: source.name || key });
      });
    });
    return known;
  }

  // 소스가 둘 이상이면 공백 비교 대상을 골라 볼 수 있게 한다(서버 `sites` 필터).
  function gapFilterHtml(entry) {
    var keys = entry.keys || [];
    if (keys.length < 2) {
      return "";
    }
    var active = entry.sites || [];
    var chips = ['<button type="button" class="btn btn-sm' + (active.length ? "" : " primary") +
      '" data-action="gap-site" data-site="">전체 소스</button>'];
    keys.forEach(function (item) {
      var on = active.indexOf(item.key) !== -1;
      chips.push('<button type="button" class="btn btn-sm' + (on ? " primary" : "") +
        '" data-action="gap-site" data-site="' + escapeHtml(item.key) + '">' +
        escapeHtml(item.name || item.key) + "</button>");
    });
    return '<div class="gap-filter">' + chips.join("") +
      '<span class="muted">' +
      (active.length
        ? "· " + fmtNumber(active.length) + " / " + fmtNumber(keys.length) + " 소스만 비교 중"
        : "· 모든 소스 비교") +
      "</span></div>";
  }

  function loadGaps(id, sites) {
    var panels = panelState(id);
    var entry = panels.gaps || {};
    entry.sites = sites || [];
    panels.gaps = entry;
    writePanel(id, "gaps", '<p class="muted">공백을 비교하는 중…</p>');
    window.API.friendGaps(id, entry.sites).then(function (result) {
      if (!result || (!result.report && !result.reports)) {
        var message = (result && result.error) ||
          (result && result.hidden ? "상대가 소스 현황 공유를 꺼 두었습니다." : "공백을 비교할 수 없습니다.");
        writePanel(id, "gaps", '<p class="friend-error-text">' + escapeHtml(message) + "</p>");
        return;
      }
      var reports = gapReports(result);
      if (!reports.length) {
        writePanel(id, "gaps", '<p class="muted">비교 결과가 없습니다.</p>');
        return;
      }
      entry.keys = gapSourceKeys(entry, reports);
      var filter = gapFilterHtml(entry);
      // 일부 소스에서만 오류가 난 경우에도 나머지 비교 결과는 보여준다.
      var note = result.error
        ? '<p class="friend-error-text">' + escapeHtml(result.error) + "</p>"
        : "";
      writePanel(id, "gaps", filter + note + reports.map(reportCardHtml).join(""));
    }).catch(function (error) {
      writePanel(id, "gaps", '<p class="friend-error-text">' + escapeHtml(error.message || "공백 비교 실패") + "</p>");
    });
  }

  function toggleGapSite(id, site) {
    var entry = panelState(id).gaps || {};
    var active = (entry.sites || []).slice();
    if (!site) {
      active = [];
    } else {
      var index = active.indexOf(site);
      if (index === -1) {
        active.push(site);
      } else {
        active.splice(index, 1);
      }
    }
    loadGaps(id, active);
  }

  function toggleGaps(id) {
    if (!panelEl(id, "gaps")) {
      return;
    }
    var entry = panelState(id).gaps;
    if (entry && entry.open) {
      closePanel(id, "gaps");
      return;
    }
    var friend = findFriend(id) || {};
    loadGaps(id, (entry && entry.sites) || friend.gaps_sites || []);
  }

  function startFriendSync(id) {
    window.API.friendSync(id, { dry_run: false }).then(function () {
      showToast("동기화를 시작했습니다.", "info");
      return loadStatus();
    }).catch(function (error) {
      showToast(error.message || "동기화 시작 실패", "error");
    });
  }

  function deleteFriend(id) {
    var friend = findFriend(id) || {};
    var label = friend.name || friend.url || ("#" + id);
    if (!window.confirm("[" + label + "] 친구를 삭제할까요?\n\n상대에게도 삭제가 알려집니다.")) {
      return;
    }
    window.API.friendDelete(id, true).then(function (result) {
      showToast(result && result.notified
        ? "친구를 삭제하고 상대에게 알렸습니다."
        : "친구를 삭제했습니다. (상대 알림은 실패)", "success");
      return reload();
    }).catch(function (error) {
      showToast(error.message || "친구 삭제 실패", "error");
    });
  }

  function toggleCollect(id) {
    var el = panelEl(id, "collect");
    if (!el) {
      return;
    }
    var open = el.classList.contains("hidden");
    el.classList.toggle("hidden", !open);
    panelState(id).collect = { open: open };
  }

  function sendCollect(id) {
    var row = state.rows[String(id)];
    if (!row || !row.collect) {
      return;
    }
    var site = row.collect.querySelector('[data-ref="site"]');
    var key = row.collect.querySelector('[data-ref="key"]');
    var url = row.collect.querySelector('[data-ref="url"]');
    var message = row.collect.querySelector('[data-ref="message"]');
    var payload = {
      site: site ? site.value.trim() : "",
      key: key ? key.value.trim() : "",
      url: url ? url.value.trim() : "",
      message: message ? message.value.trim() : ""
    };
    if (!payload.url && !(payload.site && payload.key)) {
      showToast("site+key 또는 주소를 입력하세요.", "info");
      return;
    }
    window.API.friendRequestCollect(id, payload).then(function (result) {
      var remote = (result && result.remote) || {};
      var detail = remote.source || remote.directory || "";
      showToast("수집 요청을 보냈습니다." + (detail ? " (" + detail + ")" : ""), "success");
      [site, key, url, message].forEach(function (input) {
        if (input) {
          input.value = "";
        }
      });
      row.collect.classList.add("hidden");
      panelState(id).collect = { open: false };
    }).catch(function (error) {
      showToast(error.message || "수집 요청 실패", "error");
    });
  }

  function handleFriendListClick(event) {
    var button = event.target.closest("button[data-action]");
    if (!button) {
      return;
    }
    var article = button.closest(".friend-card");
    if (!article) {
      return;
    }
    var id = article.dataset.id;
    var action = button.dataset.action;
    if (action === "refresh") {
      refreshFriend(id);
    } else if (action === "sources") {
      toggleSources(id);
    } else if (action === "gaps") {
      toggleGaps(id);
    } else if (action === "gap-site") {
      toggleGapSite(id, button.dataset.site || "");
    } else if (action === "sync") {
      startFriendSync(id);
    } else if (action === "collect") {
      toggleCollect(id);
    } else if (action === "collect-send") {
      sendCollect(id);
    } else if (action === "collect-close") {
      toggleCollect(id);
    } else if (action === "delete") {
      deleteFriend(id);
    }
  }

  function handleFriendListChange(event) {
    var target = event.target;
    var article = target.closest ? target.closest(".friend-card") : null;
    if (!article) {
      return;
    }
    var id = article.dataset.id;
    var action = target.dataset ? target.dataset.action : "";
    if (action === "rename") {
      renameFriend(id, target);
    } else if (action === "perm" || action === "auto-sync" || action === "auto-hours") {
      saveFriendSettings(id, article, "친구 설정을 저장했습니다.");
    }
  }

  // ---- 진행 / 결과 ------------------------------------------------------

  function renderProgress(sync) {
    var box = byId("friendProgress");
    var running = Boolean(sync && sync.running);
    var stopping = Boolean(sync && sync.stopping);
    if (box) {
      box.classList.toggle("hidden", !running);
    }
    var stopBtn = byId("friendStopBtn");
    if (stopBtn) {
      stopBtn.classList.toggle("hidden", !running);
      stopBtn.disabled = stopping;
      stopBtn.textContent = stopping ? "중지 중…" : "동기화 중지";
    }
    // 피어(기기) 탭에서 시작한 동기화도 같은 상태를 쓴다 — 중지 버튼을 함께 노출한다.
    var peerStop = byId("peerStopBtn");
    if (peerStop) {
      peerStop.classList.toggle("hidden", !running);
      peerStop.disabled = stopping;
      peerStop.textContent = stopping ? "중지 중…" : "동기화 중지";
    }
    var line = byId("peerProgressLine");
    if (!running) {
      if (line) {
        line.classList.add("hidden");
        line.textContent = "";
      }
      return;
    }
    var progress = (sync && sync.progress) || {};
    var parts = [];
    var phase = PHASE_LABEL[progress.phase] || progress.phase;
    if (phase) {
      parts.push("[" + phase + "]");
    }
    if (progress.message) {
      parts.push(progress.message);
    }
    if (progress.site || progress.key) {
      parts.push(String(progress.site || "") + (progress.key ? ":" + progress.key : ""));
    }
    var files = Number(progress.total || 0);
    var doneFiles = Number(progress.done || 0);
    if (files) {
      parts.push(fmtNumber(doneFiles) + " / " + fmtNumber(files));
    }
    var bytesDone = Number(progress.bytes_done || 0);
    var bytesTotal = Number(progress.bytes_total || 0);
    var transfer = bytesTotal > 0 && progress.phase !== "compare" && progress.phase !== "source";
    var ratio = files > 0 ? doneFiles / files : 0;
    if (transfer) {
      var inner = Math.min(1, bytesDone / bytesTotal);
      parts.push(fmtBytes(bytesDone) + " / " + fmtBytes(bytesTotal) + " (" + Math.round(inner * 100) + "%)");
      var rate = Number(progress.bytes_per_sec || 0);
      var eta = Number(progress.eta_seconds || 0);
      if (rate > 0) {
        parts.push(fmtBytes(rate) + "/s");
        if (eta > 0) {
          parts.push("남은 " + fmtDuration(eta));
        }
      }
      // 전체 진행률 = 끝난 파일 + 지금 파일의 전송 비율
      var base = Math.max(0, doneFiles - 1);
      ratio = files > 0 ? (base + inner) / files : inner;
    }
    var text = parts.join(" ") || "동기화 진행 중…";
    var label = byId("friendProgressText");
    if (label) {
      label.textContent = text;
    }
    if (line) {
      line.textContent = text;
      line.classList.remove("hidden");
    }
    var bar = byId("friendProgressBar");
    if (bar) {
      bar.style.width = Math.min(100, Math.round(ratio * 100)) + "%";
    }
  }

  function renderLastSync() {
    var el = byId("friendLastSyncText");
    if (!el) {
      return;
    }
    var value = (state.status && state.status.sync && state.status.sync.last_sync_at) || "";
    el.textContent = value ? fmtTime(value) : "없음";
  }

  function reportTotalsHtml(report) {
    var totals = report.totals || {};
    var adopted = (report.adopted || []).length;
    return '<div class="peer-report-totals">' +
      "<span>당김 <b>" + fmtNumber(totals.pull) + "</b></span>" +
      "<span>밀어줌 <b>" + fmtNumber(totals.push) + "</b></span>" +
      (totals.resumed ? "<span>이어전송 <b>" + fmtNumber(totals.resumed) + "</b></span>" : "") +
      (totals.skipped ? "<span>건너뜀 <b>" + fmtNumber(totals.skipped) + "</b></span>" : "") +
      (totals.cleaned ? "<span>잔여물 정리 <b>" + fmtNumber(totals.cleaned) + "</b></span>" : "") +
      "<span>충돌 <b>" + fmtNumber(totals.conflicts) + "</b></span>" +
      (adopted ? "<span>새 소스 <b>" + fmtNumber(adopted) + "</b></span>" : "") +
      "<span>오류 <b>" + fmtNumber(totals.errors) + "</b></span>" +
      "<span>용량 " + fmtBytes(totals.bytes) + "</span>" +
      "</div>";
  }

  function conflictActionLabel(action) {
    if (action === "pull") {
      return "원격 우선";
    }
    if (action === "push") {
      return "로컬 우선";
    }
    return "건너뜀";
  }

  function conflictDetail(sample) {
    var reason = sample.reason === "meta"
      ? "메타데이터 내용 다름"
      : fmtBytes(sample.local_size) + " ↔ " + fmtBytes(sample.remote_size);
    return reason + " · " + conflictActionLabel(sample.action);
  }

  function sampleListHtml(entry, field, label) {
    var samples = entry[field] || [];
    if (!samples.length) {
      return "";
    }
    var total = field === "pull_samples" ? entry.pull : entry.push;
    var metaCount = field === "pull_samples" ? entry.pull_meta : entry.push_meta;
    var heading = label + " " + fmtNumber(total) +
      (metaCount ? " · 메타 " + fmtNumber(metaCount) : "");
    return '<details class="peer-samples"><summary>' + escapeHtml(heading) + "</summary><ul>" +
      samples.map(function (item) {
        return "<li>" + escapeHtml(item.rel) +
          ' <span class="muted">' + escapeHtml(item.kind === "meta" ? "메타데이터" : "미디어") +
          " · " + fmtBytes(item.size) + "</span></li>";
      }).join("") + "</ul></details>";
  }

  function sourceRowHtml(entry) {
    var errors = entry.errors || [];
    var errHtml = "-";
    if (errors.length) {
      errHtml = '<details class="peer-errors"><summary>오류 ' + fmtNumber(errors.length) + "</summary><ul>" +
        errors.map(function (item) {
          return "<li>" + escapeHtml(item) + "</li>";
        }).join("") + "</ul></details>";
    }
    var samples = entry.conflict_samples || [];
    var conflictHtml = "";
    if (samples.length) {
      conflictHtml = '<details class="peer-conflicts"><summary>충돌 샘플 ' + fmtNumber(samples.length) + "</summary><ul>" +
        samples.map(function (sample) {
          return "<li>" + escapeHtml(sample.rel) +
            ' <span class="muted">(' + escapeHtml(conflictDetail(sample)) + ")</span></li>";
        }).join("") + "</ul></details>";
    }
    var gapHtml = sampleListHtml(entry, "pull_samples", "당길 파일") +
      sampleListHtml(entry, "push_samples", "보낼 파일");
    var label = String(entry.site || "") + (entry.key ? ":" + entry.key : "");
    var adoptedBadge = entry.adopted
      ? ' <span class="peer-badge preview">새 소스</span>'
      : "";
    var conflictCell = fmtNumber(entry.conflicts);
    if (entry.conflicts_resolved) {
      conflictCell += ' <span class="muted">(해결 ' + fmtNumber(entry.conflicts_resolved) + ")</span>";
    }
    return "<tr>" +
      '<td class="peer-src-name"><div>' + escapeHtml(entry.name || label) + adoptedBadge + "</div>" +
        '<div class="muted">' + escapeHtml(label) + "</div>" + gapHtml + conflictHtml + "</td>" +
      "<td>" + fmtNumber(entry.pull) + "</td>" +
      "<td>" + fmtNumber(entry.push) + "</td>" +
      "<td>" + conflictCell + "</td>" +
      "<td>" + fmtNumber(entry.same) + "</td>" +
      "<td>" + fmtBytes(entry.bytes) + "</td>" +
      "<td>" + errHtml + "</td>" +
      "</tr>";
  }

  function matchListHtml(items, emptyText) {
    if (!items || !items.length) {
      return '<p class="muted">' + escapeHtml(emptyText) + "</p>";
    }
    return '<ul class="peer-unmatched-list">' + items.map(function (item) {
      var label = String(item.site || "") + (item.key ? ":" + item.key : "");
      return "<li>" + escapeHtml(item.name || label) +
        ' <span class="muted">' + escapeHtml(label) + "</span></li>";
    }).join("") + "</ul>";
  }

  function reportCardHtml(report) {
    var peer = report.peer || {};
    var badgeHtml = report.dry_run
      ? '<span class="peer-badge preview">미리보기</span>'
      : report.cancelled
        ? '<span class="peer-badge preview">중지됨</span>'
        : '<span class="peer-badge ' + (report.ok ? "ok" : "err") + '">' +
          (report.ok ? "성공" : "오류") + "</span>";
    var times = "시작 " + escapeHtml(fmtTime(report.started_at)) +
      (report.finished_at ? " · 종료 " + escapeHtml(fmtTime(report.finished_at)) : "");
    var sources = report.sources || [];
    // 상대가 이미 갖고 있어 건너뛴 파일(매니페스트만 낡았던 경우)을 접어서 보여준다.
    var skippedRows = [];
    sources.forEach(function (source) {
      (source.skipped_samples || []).forEach(function (sample) {
        skippedRows.push(
          String(source.site || "") + (source.key ? ":" + source.key : "") + " / " +
          String((sample && sample.rel) || "") +
          ((sample && sample.size) ? " · " + fmtBytes(sample.size) : "")
        );
      });
    });
    var skippedHtml = skippedRows.length
      ? '<details class="peer-unmatched"><summary>건너뛴 파일 ' +
        fmtNumber(report.totals && report.totals.skipped) + "</summary><ul>" +
        skippedRows.map(function (line) {
          return "<li>" + escapeHtml(line) + "</li>";
        }).join("") + "</ul></details>"
      : "";
    var tableHtml = sources.length
      ? '<div class="peer-src-wrap"><table class="peer-src-table"><thead><tr>' +
        "<th>소스</th><th>당김</th><th>밀어줌</th><th>충돌</th><th>동일</th><th>용량</th><th>오류</th>" +
        "</tr></thead><tbody>" + sources.map(sourceRowHtml).join("") + "</tbody></table></div>"
      : '<p class="muted">비교한 소스가 없습니다.</p>';

    var topErrors = report.errors || [];
    var errorsHtml = topErrors.length
      ? '<details class="peer-errors" open><summary>오류 ' + fmtNumber(topErrors.length) +
        "</summary><ul>" + topErrors.map(function (item) {
          return "<li>" + escapeHtml(item) + "</li>";
        }).join("") + "</ul></details>"
      : "";

    var adopted = report.adopted || [];
    var adoptedHtml = adopted.length
      ? '<details class="peer-unmatched" open><summary>새로 만든 소스 ' + fmtNumber(adopted.length) +
        (report.dry_run ? " (미리보기)" : "") + "</summary>" +
        matchListHtml(adopted, "없음") + "</details>"
      : "";
    var policyText = report.conflict
      ? "충돌 처리: " + conflictActionLabel(report.conflict) +
        (report.conflict_note ? " · " + report.conflict_note : "") +
        (report.adopt_disabled ? " · " + report.adopt_disabled : "")
      : (report.adopt_disabled || "");
    if (report.cancel_note) {
      policyText = (policyText ? policyText + " · " : "") + report.cancel_note;
    }
    // 중지된 친구 동기화는 남은 소스만 다시 실행할 수 있게 버튼을 붙인다.
    var resumeBtnHtml = "";
    var resumeMatch = /^friend:(\d+)$/.exec(String(peer.id || ""));
    if (resumeMatch && report.cancelled && (report.pending_keys || []).length) {
      resumeBtnHtml = '<button class="btn peer-resume-btn" type="button" data-friend="' +
        resumeMatch[1] + '">' +
        "이어서 동기화 (" + fmtNumber(report.pending_keys.length) + " 소스)</button>";
    }

    return '<article class="peer-report-card">' +
      '<header class="peer-report-head"><div><b>' +
        escapeHtml(peer.name || peer.url || "(알 수 없음)") + "</b>" +
        (peer.url ? ' <span class="muted">' + escapeHtml(peer.url) + "</span>" : "") +
        (peer.version ? ' <span class="muted">v' + escapeHtml(peer.version) + "</span>" : "") +
      "</div>" + badgeHtml + "</header>" +
      '<p class="muted peer-report-time">' + times + "</p>" +
      reportTotalsHtml(report) +
      (policyText ? '<p class="muted">' + escapeHtml(policyText) + "</p>" : "") +
      (report.resume_hint ? '<p class="muted">' + escapeHtml(report.resume_hint) + "</p>" : "") +
      (resumeBtnHtml ? '<p class="peer-resume-row">' + resumeBtnHtml + "</p>" : "") +
      errorsHtml +
      adoptedHtml +
      skippedHtml +
      tableHtml +
      '<details class="peer-unmatched"><summary>한쪽에만 있는 소스 (로컬 ' +
        fmtNumber((report.unmatched_local || []).length) + " · 원격 " +
        fmtNumber((report.unmatched_remote || []).length) + ")</summary>" +
        "<h4>로컬에만 있음</h4>" + matchListHtml(report.unmatched_local, "없음") +
        "<h4>원격에만 있음</h4>" + matchListHtml(report.unmatched_remote, "없음") +
      "</details>" +
      "</article>";
  }

  function renderReports(container, reports, emptyText) {
    if (!container) {
      return;
    }
    var list = reports || [];
    container.innerHTML = list.length
      ? list.map(reportCardHtml).join("")
      : '<p class="muted">' + escapeHtml(emptyText || "결과가 없습니다.") + "</p>";
  }

  // 동기화가 끝났을 때 실패만 알린다(성공은 카드·보고서로 충분하다).
  function notifySyncResult(wrap) {
    var reports = (wrap && wrap.reports) || [];
    if (!reports.length) {
      if (wrap && wrap.error) {
        showToast("동기화 실패: " + wrap.error, "error");
      }
      return;
    }
    var failed = 0;
    var errors = 0;
    var first = "";
    reports.forEach(function (item) {
      var data = item || {};
      if (data.ok === false) {
        failed += 1;
      }
      errors += Number((data.totals && data.totals.errors) || 0);
      if (!first) {
        var list = data.errors || [];
        if (list.length) {
          first = String(list[0]);
        }
      }
    });
    if (!failed && !errors) {
      return;
    }
    var label = failed ? "동기화 실패 " + fmtNumber(failed) + "곳" : "동기화 완료";
    if (errors) {
      label += " · 오류 " + fmtNumber(errors) + "건";
    }
    showToast(label + (first ? " — " + first : ""), "error");
  }

  function renderReport(sync) {
    var box = byId("friendReport");
    if (!box) {
      return;
    }
    var wrap = (sync && sync.report) || null;
    if (!wrap) {
      box.innerHTML = '<p class="muted">아직 동기화 기록이 없습니다.</p>';
      return;
    }
    if (wrap.error && !wrap.reports) {
      box.innerHTML = '<p class="peer-error-text">' + escapeHtml(wrap.error) + "</p>";
      return;
    }
    renderReports(box, wrap.reports, "아직 동기화 기록이 없습니다.");
  }

  // ---- 옵션 -------------------------------------------------------------

  function renderFriendOptions() {
    var settings = (state.overview && state.overview.settings) || {};
    setChecked("friendPresenceToggle", settings.presence_enabled !== false);
    setChecked("friendAutoSyncToggle", settings.auto_sync);
    setChecked("friendVerifyToggle", settings.verify);
    setSelected("friendConflictSelect", settings.conflict || (settings.overwrite ? "pull" : "skip"));
    setChecked("friendAdoptToggle", settings.adopt === true);
    setChecked("friendSyncAltToggle", settings.sync_alt !== false);
  }

  function saveFriendOptions() {
    window.API.friendSettingsSave({
      presence_enabled: byId("friendPresenceToggle").checked,
      auto_sync: byId("friendAutoSyncToggle").checked,
      verify: byId("friendVerifyToggle").checked,
      conflict: selectedValue("friendConflictSelect", "skip"),
      adopt: byId("friendAdoptToggle").checked,
      sync_alt: byId("friendSyncAltToggle").checked
    }).then(function (result) {
      if (state.overview && result && result.settings) {
        state.overview.settings = result.settings;
      }
      renderFriendOptions();
      renderManualOptions();
      applyAllPresence();
      showToast("옵션이 저장되었습니다.", "success");
      return loadStatus();
    }).catch(function (error) {
      showToast(error.message || "옵션 저장 실패", "error");
    });
  }

  // ---- 고급: 수동 피어 --------------------------------------------------

  function renderToken(token) {
    var enabled = Boolean(token);
    var display = byId("peerTokenText");
    if (display) {
      display.textContent = enabled
        ? (state.tokenVisible ? token : maskToken(token))
        : "(비활성)";
    }
    var toggleBtn = byId("peerTokenToggleBtn");
    if (toggleBtn) {
      toggleBtn.hidden = !enabled;
      toggleBtn.textContent = state.tokenVisible ? "숨기기" : "표시";
    }
    var copyBtn = byId("peerTokenCopyBtn");
    if (copyBtn) {
      copyBtn.hidden = !enabled;
    }
    var regenBtn = byId("peerTokenRegenBtn");
    if (regenBtn) {
      regenBtn.hidden = !enabled;
    }
    var warning = byId("peerTokenWarning");
    if (warning) {
      warning.classList.toggle("hidden", enabled);
    }
  }

  function copyToken() {
    var token = (state.config && state.config.token) || "";
    copyText(token, "토큰을 복사했습니다.");
  }

  function nodeRow(node, index) {
    var tr = document.createElement("tr");
    tr.dataset.index = String(index);

    var nameTd = document.createElement("td");
    nameTd.textContent = node.name || "(이름 없음)";
    tr.appendChild(nameTd);

    var urlTd = document.createElement("td");
    urlTd.className = "peer-url-cell";
    urlTd.textContent = node.url || "-";
    tr.appendChild(urlTd);

    var tokenTd = document.createElement("td");
    tokenTd.className = "peer-token-cell";
    tokenTd.textContent = maskToken(node.token);
    tokenTd.title = node.token ? "토큰이 설정됨" : "토큰 없음";
    tr.appendChild(tokenTd);

    var useTd = document.createElement("td");
    var label = document.createElement("label");
    label.className = "toggle-switch";
    var checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = node.enabled !== false;
    checkbox.dataset.action = "toggle";
    checkbox.setAttribute("aria-label", "피어 사용");
    var slider = document.createElement("span");
    slider.className = "toggle-slider";
    label.appendChild(checkbox);
    label.appendChild(slider);
    useTd.appendChild(label);
    tr.appendChild(useTd);

    var actionsTd = document.createElement("td");
    var actions = document.createElement("div");
    actions.className = "peer-actions";
    [
      { action: "test", text: "테스트" },
      { action: "preview", text: "미리보기" },
      { action: "sync", text: "동기화" },
      { action: "delete", text: "삭제", danger: true }
    ].forEach(function (spec) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn-sm" + (spec.danger ? " danger" : "");
      button.dataset.action = spec.action;
      button.textContent = spec.text;
      actions.appendChild(button);
    });
    actionsTd.appendChild(actions);
    tr.appendChild(actionsTd);
    return tr;
  }

  function renderManualNodes() {
    var body = byId("peerTableBody");
    if (!body) {
      return;
    }
    var nodes = (state.config && state.config.nodes) || [];
    body.innerHTML = "";
    nodes.forEach(function (node, index) {
      body.appendChild(nodeRow(node, index));
    });
    var wrap = byId("peerTableWrap");
    if (wrap) {
      wrap.classList.toggle("hidden", nodes.length === 0);
    }
    var empty = byId("peerEmpty");
    if (empty) {
      empty.classList.toggle("hidden", nodes.length > 0);
    }
  }

  function renderManualOptions() {
    var config = state.config || {};
    setChecked("peerVerifyToggle", config.verify);
    setSelected("peerConflictSelect", config.conflict || (config.overwrite ? "pull" : "skip"));
    setChecked("peerAdoptToggle", config.adopt === true);
    setChecked("peerAutoSyncToggle", config.auto_sync);
    setChecked("peerSyncAltToggle", config.sync_alt);
    var hours = byId("peerAutoSyncHours");
    if (hours && document.activeElement !== hours) {
      hours.value = config.auto_sync_hours != null ? config.auto_sync_hours : 6;
    }
  }

  function renderPreview() {
    var box = byId("peerPreview");
    if (!box) {
      return;
    }
    if (!state.preview) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML = '<div class="peer-preview-head"><b>미리보기 결과</b>' +
      '<button type="button" class="btn btn-sm" data-action="preview-close">닫기</button></div>';
    var list = document.createElement("div");
    box.appendChild(list);
    renderReports(list, state.preview.reports,
      "비교할 수 있는 피어가 없습니다. '사용' 상태인 피어가 필요합니다.");
  }

  function copyNodes(nodes) {
    return (nodes || []).map(function (node) {
      return {
        id: node.id,
        name: node.name,
        url: node.url,
        token: node.token,
        enabled: node.enabled !== false
      };
    });
  }

  function saveConfig(payload, successMessage) {
    return window.API.peerConfigSave(payload).then(function (config) {
      state.config = config;
      renderToken(config.token || "");
      renderManualNodes();
      renderManualOptions();
      if (successMessage) {
        showToast(successMessage, "success");
      }
      return config;
    }).catch(function (error) {
      showToast(error.message || "피어 설정 저장 실패", "error");
      return null;
    });
  }

  function persistNodes(nodes, successMessage) {
    var expected = nodes.length;
    return saveConfig({ nodes: nodes }, null).then(function (config) {
      if (!config) {
        return null;
      }
      if ((config.nodes || []).length < expected) {
        showToast("주소 형식이 올바르지 않아 일부 피어가 저장되지 않았습니다.", "info");
      } else if (successMessage) {
        showToast(successMessage, "success");
      }
      return config;
    });
  }

  function saveManualOptions() {
    var hoursEl = byId("peerAutoSyncHours");
    var hours = hoursEl ? parseFloat(hoursEl.value) : 6;
    if (isNaN(hours) || hours < 0.25) {
      hours = 6;
    }
    saveConfig({
      verify: byId("peerVerifyToggle").checked,
      conflict: selectedValue("peerConflictSelect", "skip"),
      adopt: byId("peerAdoptToggle").checked,
      auto_sync: byId("peerAutoSyncToggle").checked,
      auto_sync_hours: hours,
      sync_alt: byId("peerSyncAltToggle").checked
    }, "옵션이 저장되었습니다.").then(function (config) {
      if (config) {
        if (state.overview && state.overview.settings) {
          state.overview.settings.verify = config.verify;
          state.overview.settings.conflict = config.conflict;
          state.overview.settings.adopt = config.adopt;
          state.overview.settings.sync_alt = config.sync_alt;
        }
        renderFriendOptions();
      }
    });
  }

  function regenerateToken(confirmFirst) {
    if (confirmFirst && !window.confirm(
      "토큰을 재생성할까요?\n\n이 토큰을 사용하던 피어는 더 이상 연결할 수 없으니, 각 피어에 새 토큰을 다시 등록해야 합니다."
    )) {
      return;
    }
    window.API.peerTokenRegenerate().then(function (config) {
      state.config = config;
      state.tokenVisible = false;
      renderToken(config.token || "");
      showToast("토큰이 재생성되었습니다.", "success");
    }).catch(function (error) {
      showToast(error.message || "토큰 재생성 실패", "error");
    });
  }

  function nodeAt(index) {
    var nodes = (state.config && state.config.nodes) || [];
    return nodes[index] || null;
  }

  function testNode(node) {
    showToast("연결 테스트 중…", "info");
    window.API.peerTest(node.id).then(function (result) {
      if (result && result.ok) {
        var parts = [];
        if (result.name) {
          parts.push(result.name);
        }
        if (result.version) {
          parts.push("v" + result.version);
        }
        if (result.node_id) {
          parts.push(result.node_id);
        }
        showToast("연결 성공: " + (parts.join(" · ") || node.url), "success");
      } else {
        showToast("연결 실패: " + ((result && result.error) || "알 수 없는 오류"), "error");
      }
    }).catch(function (error) {
      showToast(error.message || "연결 테스트 실패", "error");
    });
  }

  function previewNode(node) {
    var box = byId("peerPreview");
    if (box) {
      box.classList.remove("hidden");
      box.innerHTML = '<p class="muted">미리보기 중…</p>';
    }
    window.API.peerSync({ node_id: node.id, dry_run: true }).then(function (result) {
      state.preview = { at: new Date().toISOString(), reports: (result && result.reports) || [] };
      renderPreview();
    }).catch(function (error) {
      state.preview = null;
      renderPreview();
      showToast(error.message || "미리보기 실패", "error");
    });
  }

  function startManualSync(payload) {
    window.API.peerSync(payload).then(function () {
      showToast("동기화를 시작했습니다.", "info");
      return loadStatus();
    }).catch(function (error) {
      showToast(error.message || "동기화 시작 실패", "error");
    });
  }

  function deleteNode(node, index) {
    if (!window.confirm("[" + (node.name || node.url) + "] 피어를 목록에서 삭제할까요?")) {
      return;
    }
    var nodes = copyNodes(state.config && state.config.nodes);
    nodes.splice(index, 1);
    persistNodes(nodes, "삭제되었습니다.");
  }

  function handleTableClick(event) {
    var button = event.target.closest("button[data-action]");
    if (!button) {
      return;
    }
    var row = button.closest("tr[data-index]");
    if (!row) {
      return;
    }
    var index = parseInt(row.dataset.index, 10);
    var node = nodeAt(index);
    if (!node) {
      return;
    }
    var action = button.dataset.action;
    if (action === "test") {
      testNode(node);
    } else if (action === "preview") {
      previewNode(node);
    } else if (action === "sync") {
      startManualSync({ node_id: node.id, dry_run: false });
    } else if (action === "delete") {
      deleteNode(node, index);
    }
  }

  function handleTableChange(event) {
    var checkbox = event.target.closest('input[data-action="toggle"]');
    if (!checkbox) {
      return;
    }
    var row = checkbox.closest("tr[data-index]");
    if (!row) {
      return;
    }
    var index = parseInt(row.dataset.index, 10);
    if (!nodeAt(index)) {
      return;
    }
    var nodes = copyNodes(state.config && state.config.nodes);
    nodes[index].enabled = checkbox.checked;
    persistNodes(nodes, null);
  }

  function addNode() {
    var nameEl = byId("peerAddName");
    var urlEl = byId("peerAddUrl");
    var tokenEl = byId("peerAddToken");
    var url = urlEl ? urlEl.value.trim() : "";
    if (!url) {
      showToast("피어 주소를 입력하세요.", "info");
      return;
    }
    var nodes = copyNodes(state.config && state.config.nodes);
    nodes.push({
      name: nameEl ? nameEl.value.trim() : "",
      url: url,
      token: tokenEl ? tokenEl.value.trim() : "",
      enabled: true
    });
    persistNodes(nodes, "피어가 추가되었습니다.").then(function (config) {
      if (!config) {
        return;
      }
      if (nameEl) {
        nameEl.value = "";
      }
      if (urlEl) {
        urlEl.value = "";
      }
      if (tokenEl) {
        tokenEl.value = "";
      }
    });
  }

  function saveNodesNow() {
    persistNodes(copyNodes(state.config && state.config.nodes), "피어 목록이 저장되었습니다.");
  }

  // ---- 로드/폴링 --------------------------------------------------------

  function loadConfig() {
    return window.API.peerConfig().then(function (config) {
      state.config = config;
      renderToken(config.token || "");
      renderManualNodes();
      renderManualOptions();
      return config;
    }).catch(function (error) {
      showToast(error.message || "피어 설정 로드 실패", "error");
      return null;
    });
  }

  function idsChanged() {
    var known = (state.overview && state.overview.friends) || [];
    var ids = Object.keys(state.presence);
    if (known.length !== ids.length) {
      return true;
    }
    return known.some(function (friend) {
      return !Object.prototype.hasOwnProperty.call(state.presence, String(friend.id));
    });
  }

  function loadOverview() {
    return window.API.friendOverview().then(function (overview) {
      state.overview = overview || {};
      state.loaded = true;
      renderNodeInfo();
      renderInvites();
      renderRequests();
      renderFriendOptions();
      renderFriends();
      applyAllPresence();
      updateInviteTimes();
      renderInviteResult();
      return overview;
    }).catch(function (error) {
      showToast(error.message || "친구 정보를 불러오지 못했습니다.", "error");
      return null;
    });
  }

  function typingInsidePanel() {
    var active = document.activeElement;
    var panel = byId("view-peer");
    if (!active || !panel || !panel.contains(active)) {
      return false;
    }
    return active.tagName === "INPUT" || active.tagName === "TEXTAREA" || active.tagName === "SELECT";
  }

  function loadStatus() {
    return window.API.friendStatus().then(function (status) {
      state.status = status || {};
      var map = {};
      (state.status.friends || []).forEach(function (item) {
        map[String(item.id)] = item.presence || {};
      });
      state.presence = map;
      var sync = state.status.sync || {};
      var wrap = sync.report || null;
      var reportAt = String((wrap && wrap.at) || "");
      if (state.syncRun && !sync.running && reportAt && reportAt !== state.reportAt) {
        notifySyncResult(wrap);
      }
      state.syncRun = Boolean(sync.running);
      if (reportAt) {
        state.reportAt = reportAt;
      }
      renderProgress(state.status.sync);
      renderReport(state.status.sync);
      renderLastSync();
      applyAllPresence();
      updateInviteTimes();
      state.pollCount += 1;
      // 새 요청/초대를 잡기 위해 가끔 전체 정보를 다시 읽는다(입력 중이면 건너뜀).
      var periodic = state.pollCount % 4 === 0 && state.overview && !typingInsidePanel();
      if (!state.overview || idsChanged() || periodic) {
        loadOverview();
      }
      ensurePolling();
      return state.status;
    }).catch(function () {
      // 일시적 오류(서버 재시작 등)에도 폴링은 유지한다.
      ensurePolling();
      return null;
    });
  }

  function panelActive() {
    var panel = byId("view-peer");
    return Boolean(panel && panel.classList.contains("active"));
  }

  function pollingWanted() {
    return !document.hidden && panelActive();
  }

  function stopPolling() {
    if (state.timer) {
      window.clearInterval(state.timer);
      state.timer = null;
    }
    state.interval = 0;
  }

  function pollTick() {
    if (!pollingWanted()) {
      stopPolling();
      return;
    }
    loadStatus();
  }

  function ensurePolling() {
    if (!pollingWanted()) {
      stopPolling();
      return;
    }
    var interval = syncRunning() ? FAST_POLL_MS : POLL_MS;
    if (state.timer && state.interval === interval) {
      return;
    }
    stopPolling();
    state.interval = interval;
    state.timer = window.setInterval(pollTick, interval);
  }

  function refreshPage() {
    loadConfig();
    loadOverview().then(function () {
      return loadStatus();
    });
    ensurePolling();
  }

  function reload() {
    return loadOverview().then(function () {
      return loadStatus();
    });
  }

  function handleVisibilityChange() {
    if (pollingWanted()) {
      loadStatus();
      ensurePolling();
    } else {
      stopPolling();
    }
  }

  // ---- 초기화 -----------------------------------------------------------

  function bindIdentity() {
    var nameSave = byId("friendNodeNameSaveBtn");
    if (nameSave) {
      nameSave.addEventListener("click", saveNodeName);
    }
    var nameInput = byId("friendNodeNameInput");
    if (nameInput) {
      nameInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          saveNodeName();
        }
      });
    }
    var urlSave = byId("friendNodeUrlSaveBtn");
    if (urlSave) {
      urlSave.addEventListener("click", saveNodeUrl);
    }
    var urlInput = byId("friendNodeUrlInput");
    if (urlInput) {
      urlInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          saveNodeUrl();
        }
      });
    }
    bindNodeCopy(byId("friendNodeIdText"), "노드 ID");
    bindNodeCopy(byId("friendNodeAutoUrl"), "자동 주소");
    bindNodeCopy(byId("friendNodeUrlsText"), "주소 후보");
  }

  function bindNodeCopy(el, label) {
    if (!el) {
      return;
    }
    el.classList.add("copyable");
    // 클릭만으로는 키보드 사용자가 복사할 수 없다 — 포커스 대상으로 만들고 Enter/Space 를 받는다.
    el.setAttribute("tabindex", "0");
    el.setAttribute("role", "button");
    el.title = "클릭하거나 Enter 로 " + label + " 복사";
    function copy() {
      var text = (el.textContent || "").trim();
      if (!text || text === "-") {
        return;
      }
      copyText(text, label + "를 복사했습니다.");
    }
    el.addEventListener("click", copy);
    el.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" && event.key !== " ") {
        return;
      }
      event.preventDefault();
      copy();
    });
  }

  function bindInvites() {
    var create = byId("friendInviteCreateBtn");
    if (create) {
      create.addEventListener("click", createInvite);
    }
    var list = byId("friendInviteList");
    if (list) {
      list.addEventListener("click", function (event) {
        var button = event.target.closest('button[data-action="revoke-invite"]');
        if (button) {
          revokeInvite(button.dataset.code || "");
        }
      });
    }
    var result = byId("friendInviteResult");
    if (result) {
      result.addEventListener("click", function (event) {
        var button = event.target.closest("button[data-action]");
        if (!button) {
          return;
        }
        var action = button.dataset.action;
        if (action === "copy-link") {
          copyText((state.inviteResult && state.inviteResult.link) || "", "링크를 복사했습니다.");
        } else if (action === "copy-code") {
          copyText((state.inviteResult && state.inviteResult.code) || "", "코드를 복사했습니다.");
        } else if (action === "dismiss-result") {
          state.inviteResult = null;
          renderInviteResult();
        }
      });
    }
    var open = byId("friendOpenBtn");
    if (open) {
      open.addEventListener("click", openInvite);
    }
    var openInput = byId("friendOpenCodeInput");
    if (openInput) {
      openInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          openInvite();
        }
      });
    }
  }

  function bindRequests() {
    var card = byId("friendRequestsCard");
    if (!card) {
      return;
    }
    card.addEventListener("click", function (event) {
      var button = event.target.closest("button[data-action]");
      if (!button) {
        return;
      }
      var id = button.dataset.id;
      var action = button.dataset.action;
      if (action === "accept") {
        acceptRequest(id);
      } else if (action === "reject") {
        rejectRequest(id);
      } else if (action === "cancel") {
        cancelRequest(id);
      }
    });
  }

  function bindFriends() {
    var list = byId("friendList");
    if (!list) {
      return;
    }
    list.addEventListener("click", handleFriendListClick);
    list.addEventListener("change", handleFriendListChange);
  }

  function bindOptions() {
    var save = byId("friendOptionsSaveBtn");
    if (save) {
      save.addEventListener("click", saveFriendOptions);
    }
    var stop = byId("friendStopBtn");
    if (stop) {
      stop.addEventListener("click", stopFriendSync);
    }
    var reportBox = byId("friendReport");
    if (reportBox) {
      reportBox.addEventListener("click", handleReportClick);
    }
  }

  function stopFriendSync() {
    window.API.friendSyncStop().then(function (result) {
      if (result && result.ok) {
        showToast("중지 요청을 보냈습니다. 진행 중인 파일을 마저 보낸 뒤 멈춥니다.", "info");
      } else {
        showToast((result && result.error) || "중지할 동기화가 없습니다.", "info");
      }
      return loadStatus();
    }).catch(function (error) {
      showToast(error.message || "중지 요청 실패", "error");
    });
  }

  function stopPeerSync() {
    window.API.peerSyncStop().then(function (result) {
      if (result && result.ok) {
        showToast("중지 요청을 보냈습니다. 진행 중인 파일을 마저 보낸 뒤 멈춥니다.", "info");
      } else {
        showToast((result && result.error) || "중지할 동기화가 없습니다.", "info");
      }
      return loadStatus();
    }).catch(function (error) {
      showToast(error.message || "중지 요청 실패", "error");
    });
  }

  function resumeKeysFor(friendId) {
    // 중지된 마지막 보고서가 남긴 소스 키 — 이어서 동기화의 필터로 쓴다.
    var sync = (state.status && state.status.sync) || {};
    var wrap = sync.report || {};
    var target = "friend:" + friendId;
    var keys = [];
    (wrap.reports || []).some(function (report) {
      var peer = (report && report.peer) || {};
      if (peer.id === target && report.cancelled && (report.pending_keys || []).length) {
        keys = report.pending_keys.slice();
        return true;
      }
      return false;
    });
    return keys;
  }

  function resumeFriendSync(button) {
    var friendId = parseInt(button.getAttribute("data-friend"), 10);
    if (!friendId) {
      return;
    }
    var keys = resumeKeysFor(friendId);
    if (!keys.length) {
      showToast("이어서 진행할 소스가 없습니다. 다시 동기화해 주세요.", "info");
      return;
    }
    button.disabled = true;
    window.API.friendSync(friendId, { sites: keys }).then(function (result) {
      if (result && result.ok) {
        showToast("남은 " + fmtNumber(keys.length) + "개 소스를 이어서 동기화합니다.", "info");
      } else if (result && result.error) {
        showToast(result.error, "error");
      }
      return reload();
    }).catch(function (error) {
      button.disabled = false;
      showToast(error.message || "이어서 동기화 실패", "error");
    });
  }

  function handleReportClick(event) {
    var target = event.target;
    var button = target && target.closest ? target.closest(".peer-resume-btn") : null;
    if (button) {
      resumeFriendSync(button);
    }
  }

  function bindAdvanced() {
    var toggle = byId("peerTokenToggleBtn");
    if (toggle) {
      toggle.addEventListener("click", function () {
        state.tokenVisible = !state.tokenVisible;
        renderToken((state.config && state.config.token) || "");
      });
    }
    var copy = byId("peerTokenCopyBtn");
    if (copy) {
      copy.addEventListener("click", copyToken);
    }
    var regen = byId("peerTokenRegenBtn");
    if (regen) {
      regen.addEventListener("click", function () {
        regenerateToken(true);
      });
    }
    var create = byId("peerTokenCreateBtn");
    if (create) {
      create.addEventListener("click", function () {
        regenerateToken(false);
      });
    }
    var body = byId("peerTableBody");
    if (body) {
      body.addEventListener("click", handleTableClick);
      body.addEventListener("change", handleTableChange);
    }
    var add = byId("peerAddBtn");
    if (add) {
      add.addEventListener("click", addNode);
    }
    var save = byId("peerSaveNodesBtn");
    if (save) {
      save.addEventListener("click", saveNodesNow);
    }
    var syncAll = byId("peerSyncAllBtn");
    if (syncAll) {
      syncAll.addEventListener("click", function () {
        startManualSync({ dry_run: false });
      });
    }
    var peerStop = byId("peerStopBtn");
    if (peerStop) {
      peerStop.addEventListener("click", stopPeerSync);
    }
    var preview = byId("peerPreview");
    if (preview) {
      preview.addEventListener("click", function (event) {
        var button = event.target.closest('button[data-action="preview-close"]');
        if (button) {
          state.preview = null;
          renderPreview();
        }
      });
    }
    var optionsSave = byId("peerOptionsSaveBtn");
    if (optionsSave) {
      optionsSave.addEventListener("click", saveManualOptions);
    }
    var refresh = byId("peerRefreshBtn");
    if (refresh) {
      refresh.addEventListener("click", refreshPage);
    }
  }

  function prefillInviteFromHash() {
    var hash = window.location.hash || "";
    var marker = INVITE_FRAGMENT + "=";
    if (hash.indexOf(marker) < 0) {
      return;
    }
    var input = byId("friendOpenCodeInput");
    if (input) {
      input.value = extractInviteCode(hash);
    }
  }

  function init() {
    bindIdentity();
    bindInvites();
    bindRequests();
    bindFriends();
    bindOptions();
    bindAdvanced();
    document.addEventListener("visibilitychange", handleVisibilityChange);
    prefillInviteFromHash();
    refreshPage();
  }

  window.Peer = {
    init: init,
    refresh: refreshPage,
    render: renderReport
  };
})(window, document);
