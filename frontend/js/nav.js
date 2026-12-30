(function (window, document) {
  "use strict";

  var VIEW_IDS = {
    home: "view-home",
    db: "view-db",
    profiles: "view-profiles",
    rules: "view-rules",
    log: "view-log",
    settings: "view-settings",
    peer: "view-peer"
  };

  function panels() {
    return document.querySelectorAll(".tab-panel");
  }

  function buttons() {
    return document.querySelectorAll(".nav-btn");
  }

  function tabButtons() {
    return Array.prototype.filter.call(buttons(), function (button) {
      return Boolean(button.dataset.tab && VIEW_IDS[button.dataset.tab]);
    });
  }

  function navTrack() {
    return document.getElementById("navTrack");
  }

  function tabOfPanel(panelId) {
    var found = null;
    Object.keys(VIEW_IDS).forEach(function (tab) {
      if (VIEW_IDS[tab] === panelId) {
        found = tab;
      }
    });
    return found;
  }

  /**
   * 탭 상태를 마크업에 반영한다. 활성 탭만 탭 순서에 남기고(roving tabindex),
   * 선택 상태는 aria-selected 로 알린다. 반환값은 활성 버튼(공 이동용).
   */
  function syncTabs(name) {
    var activeButton = null;
    Array.prototype.forEach.call(buttons(), function (button) {
      var isActive = button.dataset.tab === name;
      button.classList.toggle("active", isActive);
      button.setAttribute("aria-selected", isActive ? "true" : "false");
      button.setAttribute("tabindex", isActive ? "0" : "-1");
      if (isActive) {
        activeButton = button;
      }
    });
    return activeButton;
  }

  /** 화살표는 포커스만 옮긴다(수동 활성화). 탭을 바꿀 때마다 각 화면이 데이터를 다시 읽기 때문이다. */
  function moveFocus(list, index) {
    var next = list[(index + list.length) % list.length];
    list.forEach(function (button) {
      button.setAttribute("tabindex", button === next ? "0" : "-1");
    });
    next.focus();
  }

  function onTrackKeydown(event) {
    var list = tabButtons();
    var index = -1;
    list.forEach(function (button, position) {
      if (button === event.target) {
        index = position;
      }
    });
    if (index < 0) {
      return;
    }
    if (event.key === "ArrowRight") {
      event.preventDefault();
      moveFocus(list, index + 1);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      moveFocus(list, index - 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      moveFocus(list, 0);
    } else if (event.key === "End") {
      event.preventDefault();
      moveFocus(list, list.length - 1);
    }
  }

  /** 하단 내비를 WAI-ARIA 탭 패턴으로 노출한다 — 마크업은 그대로 두고 속성만 채운다. */
  function setupTabs() {
    var track = navTrack();
    if (track) {
      track.setAttribute("role", "tablist");
      track.setAttribute("aria-label", "주요 화면");
      track.addEventListener("keydown", onTrackKeydown);
    }
    Array.prototype.forEach.call(buttons(), function (button) {
      var tab = button.dataset.tab;
      if (!tab || !VIEW_IDS[tab]) {
        return;
      }
      button.id = "navTab-" + tab;
      button.setAttribute("role", "tab");
      button.setAttribute("aria-controls", VIEW_IDS[tab]);
    });
    Array.prototype.forEach.call(panels(), function (panel) {
      var tab = tabOfPanel(panel.id);
      if (!tab) {
        return;
      }
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", "navTab-" + tab);
    });
    var active = document.querySelector(".nav-btn.active");
    syncTabs(active && active.dataset.tab ? active.dataset.tab : "home");
  }

  function moveBall(button) {
    var ball = document.querySelector(".nav-ball");
    if (!ball || !button || !button.offsetWidth) {
      return;
    }
    ball.style.width = button.offsetWidth + "px";
    ball.style.height = button.offsetHeight + "px";
    ball.style.transform =
      "translate(" + (button.offsetLeft - 6) + "px, " + (button.offsetTop - 6) + "px)";
  }

  function switchPage(name) {
    var targetId = VIEW_IDS[name];
    if (!targetId) {
      return;
    }

    Array.prototype.forEach.call(panels(), function (panel) {
      var isActive = panel.id === targetId;
      panel.classList.toggle("active", isActive);
      panel.classList.toggle("hidden", !isActive);
    });

    var activeButton = syncTabs(name);

    moveBall(activeButton);

    document.body.classList.toggle("db-view", name === "db");
    document.body.classList.toggle("home-view", name === "home");

    // 지연 초기화 대상 탭(app.js 의 ModuleBoot)은 처음 열 때 여기서 깨운다.
    // 그 모듈의 init 이 곧바로 자기 데이터를 읽으므로, 방금 깨운 경우 refresh 는 부르지 않는다.
    var justStarted = Boolean(window.ModuleBoot && window.ModuleBoot.ensure(name));

    if (!justStarted && name === "home" && window.Home && window.Home.refresh) {
      window.Home.refresh();
    }
    if (!justStarted && name === "profiles" && window.Profiles && window.Profiles.refresh) {
      window.Profiles.refresh();
    }
    if (!justStarted && name === "rules" && window.Rules && window.Rules.refresh) {
      window.Rules.refresh();
    }
    if (!justStarted && name === "log" && window.Logs && window.Logs.refresh) {
      window.Logs.refresh();
    }
    if (name === "settings" && window.Watcher && window.Watcher.refreshStatus) {
      window.Watcher.refreshStatus();
    }
    if (name === "settings" && window.SettingsTools) {
      if (window.SettingsTools.refreshNotify) {
        window.SettingsTools.refreshNotify();
      }
      if (window.SettingsTools.refreshSourceStatuses) {
        window.SettingsTools.refreshSourceStatuses();
      }
    }
    if (!justStarted && name === "peer" && window.Peer && window.Peer.refresh) {
      window.Peer.refresh();
    }
  }

  function init() {
    setupTabs();
    Array.prototype.forEach.call(buttons(), function (button) {
      button.addEventListener("click", function () {
        if (window.Router && window.Router.go) {
          // 해시 라우팅: 주소 갱신 + 뒤로/앞으로 히스토리 기록
          window.Router.go(button.dataset.tab);
          return;
        }
        switchPage(button.dataset.tab);
      });
    });
    moveBall(document.querySelector(".nav-btn.active"));
    var active = document.querySelector(".tab-panel.active");
    document.body.classList.toggle("home-view", !active || active.id === VIEW_IDS.home);
    if (typeof window.addEventListener === "function") {
      window.addEventListener("resize", function () {
        moveBall(document.querySelector(".nav-btn.active"));
      });
    }
  }

  window.switchPage = switchPage;
  window.Nav = {
    init: init,
    switchPage: switchPage
  };
})(window, document);
