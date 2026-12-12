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

  function moveBall(button) {
    var ball = document.querySelector(".nav-ball");
    if (!ball || !button) {
      return;
    }
    ball.style.width = button.offsetWidth + "px";
    ball.style.transform = "translateX(" + (button.offsetLeft - 6) + "px)";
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

    var activeButton = null;
    Array.prototype.forEach.call(buttons(), function (button) {
      var isActive = button.dataset.tab === name;
      button.classList.toggle("active", isActive);
      if (isActive) {
        activeButton = button;
      }
    });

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
  }

  window.switchPage = switchPage;
  window.Nav = {
    init: init,
    switchPage: switchPage
  };
})(window, document);
