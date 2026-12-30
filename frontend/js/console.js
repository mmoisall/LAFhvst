(function (window, document) {
  "use strict";

  // 예전 홈의 최상위 "소스 콘솔" 패널을 DB 탭 부가기능으로 옮긴 화면.
  // /api/console/sources 는 표 한 장에 필요한 컬럼만 내려준다(전체 소스 dict 는 509KB).
  // 필터·정렬은 한 번 받은 목록에서 클라이언트가 처리한다 — 220행이라 재요청이 더 비싸다.
  var CYC_LABEL = { 0: "수동", 1: "고정", 2: "지능형" };

  var state = {
    items: [],
    loaded: false,
    loading: false,
    q: "",
    site: "",
    status: "",
    sort: "name",
    open: false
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

  function fmtStamp(value) {
    if (!value) {
      return "-";
    }
    var text = String(value).replace("T", " ");
    return text.length >= 16 ? text.slice(5, 16) : text;
  }

  function fillSelect(select, values, label) {
    if (!select) {
      return;
    }
    var keep = select.value;
    var parts = ['<option value="">' + label + "</option>"];
    values.forEach(function (value) {
      parts.push('<option value="' + esc(value) + '">' + esc(value) + "</option>");
    });
    select.innerHTML = parts.join("");
    if (keep) {
      select.value = keep;
    }
  }

  function filtered() {
    var needle = state.q.trim().toLowerCase();
    var rows = state.items.filter(function (item) {
      if (state.site && item.site !== state.site) {
        return false;
      }
      if (state.status && item.status !== state.status) {
        return false;
      }
      if (!needle) {
        return true;
      }
      return (
        item.name.toLowerCase().indexOf(needle) !== -1 ||
        item.key.toLowerCase().indexOf(needle) !== -1 ||
        item.url.toLowerCase().indexOf(needle) !== -1 ||
        item.site.toLowerCase().indexOf(needle) !== -1
      );
    });
    if (state.sort === "site") {
      rows.sort(function (a, b) {
        return (a.site + "\u0000" + a.name).localeCompare(b.site + "\u0000" + b.name);
      });
    } else if (state.sort === "run") {
      rows.sort(function (a, b) {
        return String(b.recent_run_at || "").localeCompare(String(a.recent_run_at || ""));
      });
    } else if (state.sort === "status") {
      rows.sort(function (a, b) {
        return (a.status + "\u0000" + a.name).localeCompare(b.status + "\u0000" + b.name);
      });
    } else {
      rows.sort(function (a, b) {
        return a.name.toLowerCase().localeCompare(b.name.toLowerCase());
      });
    }
    return rows;
  }

  function siteCell(site) {
    if (!site) {
      return "-";
    }
    if (window.DBExplorer && window.DBExplorer.siteChipHtml) {
      return window.DBExplorer.siteChipHtml(site) + " " + esc(site);
    }
    return esc(site);
  }

  function render() {
    var table = byId("consoleTable");
    var body = table ? table.querySelector("tbody") : null;
    if (!body) {
      return;
    }
    var rows = filtered();
    var empty = byId("consoleEmpty");
    if (empty) {
      empty.classList.toggle("hidden", rows.length > 0);
    }
    body.innerHTML = rows.map(function (item) {
      var tone = item.status === "ACTIVE" ? "" : " is-muted";
      return '<tr data-source-id="' + item.id + '">' +
        '<td class="console-name">' + esc(item.name || item.key) +
        (item.key ? ' <span class="muted console-mono">@' + esc(item.key) + "</span>" : "") +
        "</td>" +
        '<td class="console-site">' + siteCell(item.site) + "</td>" +
        "<td>" + esc(CYC_LABEL[item.cyc] || "-") + "</td>" +
        '<td><span class="console-badge' + tone + '">' + esc(item.status || "-") + "</span></td>" +
        '<td class="console-mono">' + esc(fmtStamp(item.recent_run_at)) + "</td>" +
        "</tr>";
    }).join("");
    var summary = byId("consoleSummary");
    if (summary) {
      summary.textContent = rows.length === state.items.length
        ? "소스 " + rows.length + "개"
        : rows.length + " / " + state.items.length + "개 표시";
    }
  }

  function load(force) {
    if (state.loading || (state.loaded && !force)) {
      render();
      return Promise.resolve();
    }
    state.loading = true;
    var summary = byId("consoleSummary");
    if (summary) {
      summary.textContent = "불러오는 중…";
    }
    return window.API.getConsoleSources().then(function (data) {
      state.items = (data && data.items) || [];
      state.loaded = true;
      fillSelect(byId("consoleSite"), (data && data.sites) || [], "사이트 전체");
      fillSelect(byId("consoleStatus"), (data && data.statuses) || [], "상태 전체");
      render();
    }).catch(function (error) {
      if (summary) {
        summary.textContent = error.message || "소스 목록을 불러오지 못했습니다.";
      }
    }).finally(function () {
      state.loading = false;
    });
  }

  function openSourceModal(sourceId) {
    window.API.getSource(sourceId).then(function (source) {
      if (source && window.Modals && window.Modals.openSource) {
        window.Modals.openSource(source);
      }
    }).catch(function (error) {
      if (window.Toast && window.Toast.show) {
        window.Toast.show(error.message || "소스를 불러오지 못했습니다.", "error");
      }
    });
  }

  function openSite(site) {
    state.site = site || "";
    // 사이트 목록은 첫 로드에서 채워진다. 그 전에 값을 넣으면 빈 select 라 지워지므로
    // 로드가 끝난 뒤에 고른다.
    return Promise.resolve(open()).then(function () {
      var select = byId("consoleSite");
      if (select) {
        select.value = state.site;
      }
      render();
    });
  }

  function open() {
    var panel = byId("dbSourceConsole");
    var explorer = byId("explorerMainView");
    var toolbar = byId("dbToolbar");
    var statusBar = byId("dbStatusBar");
    if (!panel) {
      return Promise.resolve();
    }
    state.open = true;
    panel.classList.remove("hidden");
    if (window.ArtistTags && window.ArtistTags.close) {
      window.ArtistTags.close();
    }
    if (explorer) {
      explorer.classList.add("hidden");
    }
    if (toolbar) {
      toolbar.classList.add("hidden");
    }
    if (statusBar) {
      statusBar.classList.add("hidden");
    }
    var loading = load();
    var search = byId("consoleSearch");
    if (search) {
      search.focus();
    }
    return loading;
  }

  function close() {
    var panel = byId("dbSourceConsole");
    var explorer = byId("explorerMainView");
    var toolbar = byId("dbToolbar");
    var statusBar = byId("dbStatusBar");
    state.open = false;
    if (panel) {
      panel.classList.add("hidden");
    }
    if (explorer) {
      explorer.classList.remove("hidden");
    }
    if (toolbar) {
      toolbar.classList.remove("hidden");
    }
    if (statusBar) {
      statusBar.classList.remove("hidden");
    }
  }

  function bind() {
    var openBtn = byId("dbConsoleOpenBtn");
    if (openBtn) {
      openBtn.addEventListener("click", function (event) {
        event.stopPropagation();
        open();
      });
    }
    var closeBtn = byId("consoleCloseBtn");
    if (closeBtn) {
      closeBtn.addEventListener("click", close);
    }
    var search = byId("consoleSearch");
    if (search) {
      var timer = null;
      search.addEventListener("input", function () {
        window.clearTimeout(timer);
        timer = window.setTimeout(function () {
          state.q = search.value;
          render();
        }, 150);
      });
    }
    var site = byId("consoleSite");
    if (site) {
      site.addEventListener("change", function () {
        state.site = site.value;
        render();
      });
    }
    var status = byId("consoleStatus");
    if (status) {
      status.addEventListener("change", function () {
        state.status = status.value;
        render();
      });
    }
    var sort = byId("consoleSort");
    if (sort) {
      sort.addEventListener("change", function () {
        state.sort = sort.value;
        render();
      });
    }
    var table = byId("consoleTable");
    if (table) {
      table.addEventListener("click", function (event) {
        var row = event.target.closest ? event.target.closest("tr[data-source-id]") : null;
        if (!row) {
          return;
        }
        openSourceModal(parseInt(row.getAttribute("data-source-id"), 10));
      });
    }
    // 캡처 단계에서 받는다. modals.js 의 Escape 핸들러가 먼저 돌아 모달을 닫아 버리면
    // 아래 검사가 항상 false 가 되어 콘솔까지 같이 닫힌다.
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !state.open) {
        return;
      }
      // 모달이 떠 있으면 Escape 는 모달만 닫는다. 콘솔은 그 뒤에도 남아야
      // 소스를 훑다가 하나 열고 닫는 흐름이 끊기지 않는다.
      if (document.querySelector(".modal:not(.hidden)")) {
        return;
      }
      close();
    }, true);
  }

  function init() {
    if (!byId("dbSourceConsole")) {
      return;
    }
    bind();
  }

  window.SourceConsole = {
    init: init,
    open: open,
    close: close,
    openSite: openSite,
    isOpen: function () {
      return Boolean(state.open);
    },
    // 모달에서 저장이 끝나면 modals.js 가 이걸로 표를 다시 읽는다.
    refresh: function () {
      return load(true);
    }
  };

  // app.js 의 탭 모듈 부팅 목록에 넣지 않는다 — 바인딩만 하면 되고 요청은 열 때 나간다.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(window, document);
