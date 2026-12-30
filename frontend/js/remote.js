(function (window, document) {
  "use strict";

  var state = { status: null, refreshTimer: null, countdownTimer: null, qrKey: "", expiryRefreshAt: 0 };
  // 만료된 링크를 다시 받아오는 최소 간격(1초 타이머가 매초 요청하지 않게).
  var EXPIRY_REFRESH_MS = 10000;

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

  function fmtTime(value) {
    if (!value) {
      return "없음";
    }
    var date = new Date(value);
    if (isNaN(date.getTime())) {
      return "없음";
    }
    return date.toLocaleString();
  }

  function toast(message, kind) {
    if (window.Toast && window.Toast.show) {
      window.Toast.show(message, kind || "info");
    }
  }

  function isRemoteDevice() {
    return Boolean(state.status && state.status.device);
  }

  function isAndroidBrowser() {
    return /Android/i.test(navigator.userAgent || "");
  }

  // 데스크톱 전용 기능(탐색기 열기)은 원격 기기에서 서버가 403 으로 막는다. 그대로 호출하면
  // 실패 토스트가 뜨고 서버 로그에 미해결 에러가 쌓이므로, 부르기 전에 막고 이유를 알린다.
  var LOCAL_ONLY_MESSAGE = "원격 접속에서는 저장 폴더를 열 수 없습니다.";

  function blockIfRemote() {
    if (!isRemoteDevice()) {
      return false;
    }
    toast(LOCAL_ONLY_MESSAGE, "info");
    return true;
  }

  // 원격 Android 폰 브라우저에서는 PC 탐색기 대신 LAF 갤러리 네트워크 저장소 딥링크로 연다.
  function handleReveal(kind, id) {
    if (!isRemoteDevice()) {
      return false;
    }
    if (!isAndroidBrowser() || !window.API || !window.API.getRemoteNetworkLink) {
      toast(LOCAL_ONLY_MESSAGE, "info");
      return true;
    }
    window.API.getRemoteNetworkLink(kind, id).then(function (result) {
      if (result && result.deep_link) {
        toast("LAF 갤러리에서 폴더를 엽니다…", "info");
        window.location.href = result.deep_link;
        return;
      }
      toast("네트워크 저장소 링크를 만들 수 없습니다. 테일스케일 연결을 확인하세요.", "info");
    }).catch(function (error) {
      toast((error && error.message) || "폴더 링크를 가져오지 못했습니다.", "error");
    });
    return true;
  }

  // 다른 모듈(DB·설정)이 같은 판정을 쓰도록 노출한다.
  window.RemoteMode = {
    isActive: isRemoteDevice,
    isAndroid: isAndroidBrowser,
    blockLocalOnly: blockIfRemote,
    handleReveal: handleReveal
  };

  function renderDevices(devices) {
    var host = byId("remoteDeviceList");
    if (!host) {
      return;
    }
    if (!devices || !devices.length) {
      host.innerHTML = '<p class="muted">등록된 기기가 없습니다.</p>';
      return;
    }
    host.innerHTML = devices.map(function (device) {
      var actions = isRemoteDevice()
        ? ""
        : '<div class="remote-device-actions">' +
            '<button class="btn" type="button" data-rename="' + device.id + '">이름 변경</button>' +
            '<button class="btn danger" type="button" data-revoke="' + device.id + '">회수</button>' +
          '</div>';
      return '<div class="remote-device">' +
        '<div><b>' + escapeHtml(device.name) + '</b>' +
        '<span class="muted"> · ' + escapeHtml(device.role) + '</span></div>' +
        '<div class="muted">마지막 접속 ' + escapeHtml(fmtTime(device.last_seen_at)) +
        (device.last_ip ? ' · ' + escapeHtml(device.last_ip) : "") + '</div>' +
        actions +
        '</div>';
    }).join("");
    Array.prototype.forEach.call(host.querySelectorAll("[data-rename]"), function (button) {
      button.addEventListener("click", function () {
        renameDevice(button.getAttribute("data-rename"), button);
      });
    });
    Array.prototype.forEach.call(host.querySelectorAll("[data-revoke]"), function (button) {
      button.addEventListener("click", function () {
        revokeDevice(button.getAttribute("data-revoke"), button);
      });
    });
  }

  function renderCountdown() {
    var el = byId("remotePairMeta");
    if (!el) {
      return;
    }
    var pair = state.status && state.status.pair;
    if (!pair) {
      el.textContent = "활성 페어링 링크 없음";
      return;
    }
    var left = Math.max(0, Math.round(pair.expires_at - Date.now() / 1000));
    if (left <= 0) {
      el.textContent = "페어링 링크 만료됨 · 새 링크를 발급하는 중…";
      refreshExpiredLink();
      return;
    }
    var minutes = Math.floor(left / 60);
    var seconds = left % 60;
    el.textContent = "링크 유효 시간 " + minutes + ":" + (seconds < 10 ? "0" : "") + seconds;
  }

  function render(status) {
    state.status = status;
    var remote = isRemoteDevice();
    document.body.classList.toggle("remote-mode", remote);

    var stateText = byId("remoteStateText");
    var toggleBtn = byId("remoteToggleBtn");
    var qr = byId("remoteQrImg");
    var qrFallback = byId("remoteQrFallback");
    var linkBox = byId("remoteLinkText");
    var urlText = byId("remoteUrlText");
    var relayInput = byId("remoteRelayUrlInput");
    var actions = byId("remoteLocalActions");

    if (relayInput && document.activeElement !== relayInput) {
      relayInput.value = status.relay_url || "";
    }
    if (actions) {
      actions.classList.toggle("hidden", remote);
    }
    if (stateText) {
      if (remote) {
        stateText.textContent = "원격 기기로 접속 중입니다. 이 화면에서는 조회·실행·정지만 가능합니다.";
      } else if (!status.enabled) {
        stateText.textContent = "원격 접속이 꺼져 있습니다.";
      } else if (status.running) {
        stateText.textContent = "원격 접속 켜짐 · 전송: " + (status.transport || "-") +
          (status.error ? " · 오류: " + status.error : "");
      } else {
        stateText.textContent = "원격 접속이 켜져 있지만 전송 연결이 없습니다." +
          (status.error ? " · " + status.error : "");
      }
    }
    if (toggleBtn) {
      toggleBtn.textContent = status.enabled ? "원격 접속 끄기" : "원격 접속 켜기";
      toggleBtn.classList.toggle("danger", Boolean(status.enabled));
      toggleBtn.classList.toggle("primary", !status.enabled);
    }
    if (urlText) {
      urlText.textContent = status.url || status.public_url || "-";
    }
    if (linkBox) {
      linkBox.value = status.pair ? status.pair.link : "";
    }
    if (qr) {
      // QR 생성이 실패하면(segno 미설치 503, 링크 만료 404) 깨진 이미지 대신 안내를 띄운다.
      qr.onerror = function () {
        qr.classList.add("hidden");
        if (qrFallback) {
          qrFallback.classList.remove("hidden");
        }
      };
      qr.onload = function () {
        if (qrFallback) {
          qrFallback.classList.add("hidden");
        }
      };
      if (status.pair) {
        var qrKey = window.API.remoteQrUrl(status.pair.expires_at);
        if (state.qrKey !== qrKey) {
          state.qrKey = qrKey;
          qr.src = qrKey;
        }
        qr.classList.remove("hidden");
      } else {
        state.qrKey = "";
        qr.removeAttribute("src");
        qr.classList.add("hidden");
        if (qrFallback) {
          qrFallback.classList.add("hidden");
        }
      }
    }
    renderCountdown();
    renderDevices(status.devices || []);
  }

  var REQUEST_TIMEOUT_MS = 8000;

  // 8초 타임아웃짜리 요청은 그동안 버튼이 살아 있다. 회수·재발급은 되돌릴 수 없으므로
  // 같은 동작이 두 번 나가지 않게 잠그고, 버튼도 누를 수 없게 그린다.
  var busyActions = Object.create(null);

  function runBusy(key, button, action) {
    if (busyActions[key]) {
      return Promise.resolve(null);
    }
    busyActions[key] = true;
    if (button) {
      button.disabled = true;
    }
    return action().then(function (value) {
      busyActions[key] = false;
      if (button) {
        button.disabled = false;
      }
      return value;
    }, function (error) {
      busyActions[key] = false;
      if (button) {
        button.disabled = false;
      }
      throw error;
    });
  }

  function withTimeout(promise, label) {
    // 요청이 영구 대기(차단/프록시/서버 무응답)하면 사용자에게 이유를 보여준다.
    return new Promise(function (resolve, reject) {
      var timer = window.setTimeout(function () {
        reject(new Error((label || "요청") + " 응답 없음(차단되었거나 서버가 응답하지 않습니다)"));
      }, REQUEST_TIMEOUT_MS);
      promise.then(function (value) {
        window.clearTimeout(timer);
        resolve(value);
      }, function (error) {
        window.clearTimeout(timer);
        reject(error);
      });
    });
  }

  function setStateText(text) {
    var el = byId("remoteStateText");
    if (el) {
      el.textContent = text;
    }
  }

  function refresh() {
    return withTimeout(window.API.remoteStatus(), "상태 조회")
      .then(render)
      .catch(function (error) {
        setStateText(error.message || "원격 접속 상태를 불러오지 못했습니다.");
      });
  }

  function refreshExpiredLink() {
    // 원격 접속이 켜져 있으면 서버가 상태 조회 때 만료된 링크를 자동 재발급한다.
    // (설정 화면이 "만료됨" 에서 멈춰 기기를 추가할 수 없는 막다른 길을 없앤다.)
    if (!state.status || !state.status.enabled) {
      return;
    }
    var now = Date.now();
    if (now - state.expiryRefreshAt < EXPIRY_REFRESH_MS) {
      return;
    }
    state.expiryRefreshAt = now;
    refresh();
  }

  function applyResult(payload) {
    return refresh().then(function () {
      if (payload && payload.pair) {
        toast("페어링 링크가 준비되었습니다. QR을 스캔하세요.", "success");
      }
    });
  }

  function saveRelayUrl() {
    var input = byId("remoteRelayUrlInput");
    if (!input) {
      return Promise.resolve();
    }
    return window.API.saveSettings({ remoteRelayUrl: input.value.trim() });
  }

  function toggleRemote() {
    var enabled = Boolean(state.status && state.status.enabled);
    runBusy("toggle", byId("remoteToggleBtn"), function () {
      setStateText(enabled ? "원격 접속을 끄는 중…" : "원격 접속을 켜는 중…");
      var action = enabled
        ? withTimeout(window.API.remoteDisable(), "원격 접속 끄기")
        : withTimeout(saveRelayUrl(), "설정 저장").then(function () {
            return withTimeout(window.API.remoteEnable(), "원격 접속 켜기");
          });
      return action.then(function (payload) {
        return applyResult(payload);
      });
    }).catch(function (error) {
      setStateText(error.message || "원격 접속 설정 실패");
      toast(error.message || "원격 접속 설정 실패", "error");
    });
  }

  function rotate() {
    runBusy("rotate", byId("remoteRotateBtn"), function () {
      return withTimeout(window.API.remoteRotate(), "QR 재발급").then(function (payload) {
        return applyResult(payload);
      });
    }).catch(function (error) {
      setStateText(error.message || "QR 재발급 실패");
      toast(error.message || "QR 재발급 실패", "error");
    });
  }

  /**
   * 링크를 클립보드로 복사한다. 데스크톱 앱은 보통 `http://192.168.x.x`(보안 컨텍스트 아님)
   * 로 열려 `navigator.clipboard` 가 없다 → 예전에는 prompt 창에 링크를 띄우는 것뿐이라
   * 실질적으로 복사가 되지 않았다. execCommand('copy') 로 실제 복사를 시도한다.
   */
  function copyText(text) {
    if (window.navigator && window.navigator.clipboard && window.navigator.clipboard.writeText) {
      return window.navigator.clipboard.writeText(text);
    }
    var box = byId("remoteLinkText");
    if (box && document.execCommand) {
      try {
        box.focus();
        box.select();
        if (document.execCommand("copy")) {
          return Promise.resolve("execCommand");
        }
      } catch (error) {
        /* 아래 폴백으로 넘어간다 */
      }
    }
    return Promise.reject(new Error("clipboard-unavailable"));
  }

  function copyLink() {
    var pair = state.status && state.status.pair;
    if (!pair) {
      toast("활성 페어링 링크가 없습니다.", "error");
      return;
    }
    copyText(pair.link).then(function () {
      toast("페어링 링크를 복사했습니다.", "success");
    }, function () {
      // 자동 복사가 막혀 있으면 링크를 선택해 두고 직접 복사하도록 안내한다.
      var box = byId("remoteLinkText");
      if (box) {
        try {
          box.focus();
          box.select();
        } catch (error) {
          /* 선택 실패는 무시 */
        }
      }
      toast("자동 복사가 막혀 있습니다. 선택된 링크를 Ctrl+C 로 복사하세요.", "info");
    });
  }

  function renameDevice(id, button) {
    var devices = (state.status && state.status.devices) || [];
    var current = "";
    devices.forEach(function (device) {
      if (String(device.id) === String(id)) {
        current = device.name || "";
      }
    });
    var next = window.prompt("이 기기의 이름 (기기 목록에서 구분하는 데 씁니다)", current);
    if (next === null) {
      return;
    }
    next = next.trim();
    if (!next || next === current) {
      return;
    }
    runBusy("rename:" + id, button, function () {
      return withTimeout(window.API.remoteRenameDevice(id, next), "기기 이름 변경").then(function () {
        toast("기기 이름을 바꿨습니다.", "success");
        refresh();
      });
    }).catch(function (error) {
      toast(error.message || "기기 이름 변경 실패", "error");
    });
  }

  function revokeDevice(id, button) {
    if (!window.confirm("이 기기의 원격 접속을 회수할까요?")) {
      return;
    }
    runBusy("revoke:" + id, button, function () {
      return withTimeout(window.API.remoteRevokeDevice(id), "기기 회수").then(function () {
        toast("기기를 회수했습니다.", "success");
        refresh();
      });
    }).catch(function (error) {
      toast(error.message || "기기 회수 실패", "error");
    });
  }

  function revokeAllDevices() {
    var count = (state.status && state.status.devices ? state.status.devices.length : 0);
    if (!count) {
      toast("회수할 기기가 없습니다.", "info");
      return;
    }
    if (!window.confirm("등록된 기기 " + count + "대의 원격 접속을 모두 회수할까요?\n회수된 기기는 다시 페어링해야 합니다.")) {
      return;
    }
    runBusy("revokeAll", byId("remoteRevokeAllBtn"), function () {
      return withTimeout(window.API.remoteRevokeAllDevices(), "전체 회수").then(function (payload) {
        toast((payload && payload.revoked ? payload.revoked : count) + "대를 회수했습니다.", "success");
        refresh();
      });
    }).catch(function (error) {
      toast(error.message || "전체 회수 실패", "error");
    });
  }

  function settingsVisible() {
    var panel = byId("view-settings");
    return Boolean(panel && panel.classList.contains("active"));
  }

  function init() {
    var toggleBtn = byId("remoteToggleBtn");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", toggleRemote);
    }
    var rotateBtn = byId("remoteRotateBtn");
    if (rotateBtn) {
      rotateBtn.addEventListener("click", rotate);
    }
    var copyBtn = byId("remoteCopyLinkBtn");
    if (copyBtn) {
      copyBtn.addEventListener("click", copyLink);
    }
    var revokeAllBtn = byId("remoteRevokeAllBtn");
    if (revokeAllBtn) {
      revokeAllBtn.addEventListener("click", revokeAllDevices);
    }
    refresh();
    state.countdownTimer = window.setInterval(function () {
      // 남은 시간은 설정 화면에서만 보인다. 백그라운드·다른 탭에서 1초마다 DOM 을 만지지 않는다.
      if (document.hidden || !settingsVisible()) {
        return;
      }
      renderCountdown();
    }, 1000);
    state.refreshTimer = window.setInterval(function () {
      if (document.hidden || !settingsVisible()) {
        return;
      }
      refresh();
    }, 20000);
  }

  window.RemotePanel = {
    init: init,
    refresh: refresh
  };
})(window, document);
