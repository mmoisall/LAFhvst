(function (window, document) {
  "use strict";

  // 주소 해시 기반 라우팅: F5/재접속 시 마지막 화면 복원,
  // 브라우저(및 마우스 X버튼) 뒤로/앞으로를 탭 전환·DB 폴더 이동에 그대로 적용.
  // 형식: #/home, #/db, #/db/<folderId>, #/profiles, #/rules, #/log, #/peer, #/settings
  // (`#/posts` 는 없다 — 글 뷰어는 독립 문서 posts.html 로 옮겨 새 탭에서 연다.)
  // peer.js 의 친구 초대 해시(#friend-invite=...) 등 알 수 없는 해시는 건드리지 않는다.

  var VALID_TABS = {
    home: true,
    db: true,
    profiles: true,
    rules: true,
    log: true,
    settings: true,
    peer: true
  };

  var pendingResolve = null;

  function parseHash() {
    var raw = (window.location.hash || "").replace(/^#\/?/, "");
    if (!raw) {
      return null;
    }
    var parts = raw.split("/").filter(function (part) {
      return part.length > 0;
    });
    var tab = parts[0];
    if (!VALID_TABS[tab]) {
      return null;
    }
    var folderId = null;
    if (tab === "db" && parts.length > 1) {
      var value = parseInt(parts[1], 10);
      folderId = isNaN(value) ? null : value;
    }
    return { tab: tab, folderId: folderId };
  }

  function hashFor(route) {
    if (route.tab === "db" && route.folderId !== null && route.folderId !== undefined) {
      return "#/db/" + route.folderId;
    }
    return "#/" + route.tab;
  }

  function applyRoute(route) {
    if (window.Nav && window.Nav.switchPage) {
      window.Nav.switchPage(route.tab);
    }
    if (route.tab === "db" && window.DBExplorer && window.DBExplorer.routeLoad) {
      return window.DBExplorer.routeLoad(route.folderId);
    }
    return window.Promise.resolve();
  }

  function settle(promise) {
    if (!pendingResolve) {
      return;
    }
    var resolve = pendingResolve;
    pendingResolve = null;
    window.Promise.resolve(promise).then(resolve, resolve);
  }

  function onHashChange() {
    var route = parseHash();
    if (!route) {
      return;
    }
    settle(applyRoute(route));
  }

  function go(tab, folderId) {
    var route = { tab: VALID_TABS[tab] ? tab : "home", folderId: null };
    if (route.tab === "db") {
      if (folderId === undefined) {
        // 폴더 미지정: 현재 보던 폴더 유지. 없으면 마지막에 본 폴더 복원.
        var current = null;
        if (window.DBExplorer && window.DBExplorer.getCurrentFolderId) {
          current = window.DBExplorer.getCurrentFolderId();
        }
        if ((current === null || current === undefined) &&
          window.DBExplorer && window.DBExplorer.getSavedFolderId) {
          current = window.DBExplorer.getSavedFolderId();
        }
        if (current !== null && current !== undefined) {
          route.folderId = current;
        }
      } else if (folderId !== null) {
        route.folderId = folderId;
      }
      // folderId === null: 명시적 루트
    }
    var hash = hashFor(route);
    if (window.location.hash === hash) {
      return applyRoute(route);
    }
    var promise = new window.Promise(function (resolve) {
      pendingResolve = resolve;
    });
    window.location.hash = hash;
    return promise;
  }

  function dbGo(folderId) {
    return go("db", folderId);
  }

  function back() {
    window.history.back();
  }

  function forward() {
    window.history.forward();
  }

  function init() {
    window.addEventListener("hashchange", onHashChange);
    var route = parseHash();
    if (route && (route.tab !== "home" || route.folderId !== null)) {
      applyRoute(route);
    }
  }

  window.Router = {
    init: init,
    go: go,
    dbGo: dbGo,
    back: back,
    forward: forward
  };
})(window, document);
