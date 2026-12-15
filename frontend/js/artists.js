(function (window, document) {
  "use strict";

  // 작가 태그 화면. 지역·등급의 저장 위치는 artist_tags 하나이고 sources.tag_list 는
  // 미러다 — 그래서 값을 고치는 곳은 여기 하나뿐이며, 저장하면 서버가 미러까지 맞춘다.
  // 목록은 196행 남짓이라 한 번 받아 클라이언트에서 거르고 정렬한다(console.js 와 같은 이유).
  var RATING_LABELS = { safe: "일반", questionable: "선정적", explicit: "노골적" };
  var RATING_RANK = { safe: 1, questionable: 2, explicit: 3 };
  var LEVEL_LABELS = { country: "국가", continent: "대륙", group: "묶음" };
  var NONE_VALUE = "__none__";

  var state = {
    items: [],
    regions: [],
    counts: null,
    pending: [],
    loaded: false,
    loading: false,
    q: "",
    region: "",
    sort: "name",
    open: false,
    editing: null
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

  function toast(message, type) {
    if (window.Toast && window.Toast.show) {
      window.Toast.show(message, type || "info");
    }
  }

  function splitTokens(text) {
    return String(text || "")
      .split(/[,，\n\r]/)
      .map(function (token) { return token.trim(); })
      .filter(function (token) { return token.length > 0; });
  }

  // 화면에는 한국어 이름으로 보여 주지만(한국), 서버·태그는 값(``kr``)을 쓴다.
  // 입력이 둘 중 어느 쪽이어도 값으로 맞춰 보낸다.
  function regionValues(text) {
    var lookup = {};
    state.regions.forEach(function (row) {
      lookup[String(row.value).toLowerCase()] = row.value;
      lookup[String(row.label).toLowerCase()] = row.value;
    });
    return splitTokens(text).map(function (token) {
      return lookup[token.toLowerCase()] || token;
    });
  }

  function filtered() {
    var needle = state.q.trim().toLowerCase();
    var rows = state.items.filter(function (item) {
      if (state.region === NONE_VALUE) {
        if (item.region && item.region.length) {
          return false;
        }
      } else if (state.region) {
        if (!item.region || item.region.indexOf(state.region) === -1) {
          return false;
        }
      }
      if (!needle) {
        return true;
      }
      var haystack = [item.name, item.region.join(" "), item.region_labels.join(" ")]
        .join(" ")
        .toLowerCase();
      return haystack.indexOf(needle) !== -1;
    });
    if (state.sort === "region") {
      rows.sort(function (a, b) {
        var av = a.region_labels.join(",") || "\uffff";
        var bv = b.region_labels.join(",") || "\uffff";
        return (av + "\u0000" + a.name).localeCompare(bv + "\u0000" + b.name);
      });
    } else if (state.sort === "rating") {
      rows.sort(function (a, b) {
        var av = RATING_RANK[String(b.rating)] || 0;
        var bv = RATING_RANK[String(a.rating)] || 0;
        return av - bv || a.name.localeCompare(b.name);
      });
    } else if (state.sort === "sources") {
      rows.sort(function (a, b) {
        return (b.source_count - a.source_count) || a.name.localeCompare(b.name);
      });
    } else {
      rows.sort(function (a, b) {
        return a.name.toLowerCase().localeCompare(b.name.toLowerCase());
      });
    }
    return rows;
  }

  function regionCell(item) {
    if (!item.region || !item.region.length) {
      return '<span class="artist-chip is-empty">미분류</span>';
    }
    return item.region.map(function (value, index) {
      var label = item.region_labels[index] || value;
      return '<span class="artist-chip" title="' + esc(value) + '">' + esc(label) + "</span>";
    }).join("");
  }

  function ratingCell(item) {
    if (!item.rating) {
      return '<span class="artist-chip is-empty">미분류</span>';
    }
    return '<span class="artist-chip" title="' + esc(item.rating) + '">' +
      esc(RATING_LABELS[item.rating] || item.rating) + "</span>";
  }

  function render() {
    var table = byId("artistTable");
    var body = table ? table.querySelector("tbody") : null;
    if (!body) {
      return;
    }
    var rows = filtered();
    var empty = byId("artistEmpty");
    if (empty) {
      empty.classList.toggle("hidden", rows.length > 0);
    }
    body.innerHTML = rows.map(function (item) {
      var tone = item.status === "ACTIVE" ? "" : " is-muted";
      var pending = item.pending && item.pending.length
        ? ' <span class="artist-chip is-pending">제안 ' + item.pending.length + "</span>"
        : "";
      return '<tr data-artist-id="' + item.id + '">' +
        '<td class="console-name">' + esc(item.name || "-") + pending + "</td>" +
        '<td class="artist-region-cell" data-field="region">' + regionCell(item) + "</td>" +
        '<td class="artist-rating-cell" data-field="rating">' + ratingCell(item) + "</td>" +
        '<td class="console-mono">' + Number(item.source_count || 0) + "</td>" +
        '<td class="console-mono">' + Number(item.account_count || 0) + "</td>" +
        '<td><span class="console-badge' + tone + '">' + esc(item.status || "-") + "</span></td>" +
        "</tr>";
    }).join("");
    renderPending();
    renderSummary(rows.length);
  }

  function renderSummary(visible) {
    var summary = byId("artistSummary");
    if (!summary || !state.counts) {
      return;
    }
    var counts = state.counts;
    var text = "작가 " + counts.artists +
      " · 지역 분류 " + (counts.artists - counts.unclassified) +
      " · 미분류 " + counts.unclassified;
    if (state.pending.length) {
      text += " · 검토 대기 " + state.pending.length;
    }
    if (visible !== state.items.length) {
      text = visible + " / " + state.items.length + " 표시 · " + text;
    }
    summary.textContent = text;
  }

  function renderPending() {
    var box = byId("artistPending");
    if (!box) {
      return;
    }
    box.classList.toggle("hidden", !state.pending.length);
    box.innerHTML = state.pending.map(function (row) {
      return '<div class="artist-pending-row">' +
        "<span>지역 제안</span>" +
        "<strong>" + esc(row.artist || "-") + "</strong>" +
        '<span class="artist-chip is-pending">' + esc(row.label) + " (" + esc(row.value) + ")</span>" +
        '<button class="btn btn-sm" type="button" data-approve="' + row.tag_id + '">승인</button>' +
        '<button class="btn btn-sm" type="button" data-reject="' + row.tag_id + '">반려</button>' +
        "</div>";
    }).join("");
  }

  function fillRegionFilter() {
    var select = byId("artistRegionFilter");
    if (!select) {
      return;
    }
    var keep = select.value;
    var parts = [
      '<option value="">지역 전체</option>',
      '<option value="' + NONE_VALUE + '">지역 없음</option>'
    ];
    state.regions.forEach(function (row) {
      var suffix = LEVEL_LABELS[row.level] ? " · " + LEVEL_LABELS[row.level] : "";
      parts.push('<option value="' + esc(row.value) + '">' + esc(row.label) + suffix + "</option>");
    });
    select.innerHTML = parts.join("");
    if (keep) {
      select.value = keep;
    }
  }

  function fillRegionDatalist() {
    var list = byId("artistRegionList");
    if (!list) {
      return;
    }
    // 입력은 한국어 이름으로 받는다. 값(``kr``)은 옵션 라벨에만 붙여 참고로 보여 준다.
    list.innerHTML = state.regions.map(function (row) {
      var hint = row.label + " (" + row.value + ")";
      return '<option value="' + esc(row.label) + '" label="' + esc(hint) + '"></option>';
    }).join("");
  }

  function load(force) {
    if (state.loading || (state.loaded && !force)) {
      render();
      return;
    }
    state.loading = true;
    var summary = byId("artistSummary");
    if (summary) {
      summary.textContent = "불러오는 중…";
    }
    window.API.getArtists().then(function (data) {
      state.items = (data && data.items) || [];
      state.regions = (data && data.regions) || [];
      state.counts = (data && data.counts) || null;
      state.pending = (data && data.pending) || [];
      state.loaded = true;
      fillRegionFilter();
      fillRegionDatalist();
      render();
    }).catch(function (error) {
      if (summary) {
        summary.textContent = error.message || "작가 목록을 불러오지 못했습니다.";
      }
    }).finally(function () {
      state.loading = false;
    });
  }

  function findItem(row) {
    var id = parseInt(row.getAttribute("data-artist-id"), 10);
    return state.items.filter(function (item) { return item.id === id; })[0] || null;
  }

  function saveRegion(id, values) {
    window.API.setArtistRegion(id, values).then(function () {
      load(true);
    }).catch(function (error) {
      toast(error.message || "지역을 저장하지 못했습니다.", "error");
      render();
    });
  }

  function saveRating(id, value) {
    window.API.setArtistRating(id, value).then(function () {
      load(true);
    }).catch(function (error) {
      toast(error.message || "등급을 저장하지 못했습니다.", "error");
      render();
    });
  }

  function beginRegionEdit(row) {
    var item = findItem(row);
    var cell = row.querySelector('[data-field="region"]');
    if (!item || !cell || state.editing) {
      return;
    }
    var input = document.createElement("input");
    input.className = "artist-edit-input";
    input.type = "text";
    input.setAttribute("list", "artistRegionList");
    input.setAttribute("placeholder", "지역 (쉼표로 여러 개)");
    input.value = item.region_labels.join(", ");
    cell.innerHTML = "";
    cell.appendChild(input);
    state.editing = { id: item.id, field: "region" };
    input.focus();
    input.select();

    function commit() {
      if (!state.editing) {
        return;
      }
      state.editing = null;
      saveRegion(item.id, regionValues(input.value));
    }

    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        commit();
      } else if (event.key === "Escape") {
        event.preventDefault();
        state.editing = null;
        render();
      }
    });
    input.addEventListener("blur", commit);
  }

  function beginRatingEdit(row) {
    var item = findItem(row);
    var cell = row.querySelector('[data-field="rating"]');
    if (!item || !cell || state.editing) {
      return;
    }
    var select = document.createElement("select");
    select.className = "artist-edit-select";
    var options = [["", "미분류"]].concat(
      Object.keys(RATING_LABELS).map(function (value) {
        return [value, RATING_LABELS[value]];
      })
    );
    select.innerHTML = options.map(function (pair) {
      return '<option value="' + esc(pair[0]) + '">' + esc(pair[1]) + "</option>";
    }).join("");
    select.value = item.rating || "";
    cell.innerHTML = "";
    cell.appendChild(select);
    state.editing = { id: item.id, field: "rating" };
    select.focus();

    select.addEventListener("change", function () {
      if (!state.editing) {
        return;
      }
      state.editing = null;
      saveRating(item.id, select.value || null);
    });
    select.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        event.preventDefault();
        state.editing = null;
        render();
      }
    });
    select.addEventListener("blur", function () {
      if (state.editing) {
        state.editing = null;
        render();
      }
    });
  }

  function resolvePending(tagId, approve) {
    var call = approve ? window.API.approveArtistTag : window.API.rejectArtistTag;
    call(tagId).then(function (result) {
      if (result && result.verdict === "implied") {
        toast("이미 다른 지역으로 확정되어 승인하지 않았습니다.", "warn");
      }
      load(true);
    }).catch(function (error) {
      toast(error.message || "제안을 처리하지 못했습니다.", "error");
    });
  }

  function open() {
    var panel = byId("dbArtistPanel");
    if (!panel) {
      return;
    }
    // 두 부가 화면이 같은 영역을 나눠 쓰므로 하나만 열린다.
    if (window.SourceConsole && window.SourceConsole.close) {
      window.SourceConsole.close();
    }
    state.open = true;
    panel.classList.remove("hidden");
    ["explorerMainView", "dbToolbar", "dbStatusBar"].forEach(function (id) {
      var node = byId(id);
      if (node) {
        node.classList.add("hidden");
      }
    });
    load();
    var search = byId("artistSearch");
    if (search) {
      search.focus();
    }
  }

  function close() {
    var panel = byId("dbArtistPanel");
    state.open = false;
    state.editing = null;
    if (panel) {
      panel.classList.add("hidden");
    }
    ["explorerMainView", "dbToolbar", "dbStatusBar"].forEach(function (id) {
      var node = byId(id);
      if (node) {
        node.classList.remove("hidden");
      }
    });
    render();
  }

  function bind() {
    var openBtn = byId("dbArtistOpenBtn");
    if (openBtn) {
      openBtn.addEventListener("click", function (event) {
        event.stopPropagation();
        open();
      });
    }
    var closeBtn = byId("artistCloseBtn");
    if (closeBtn) {
      closeBtn.addEventListener("click", close);
    }
    var search = byId("artistSearch");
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
    var filter = byId("artistRegionFilter");
    if (filter) {
      filter.addEventListener("change", function () {
        state.region = filter.value;
        render();
      });
    }
    var sort = byId("artistSort");
    if (sort) {
      sort.addEventListener("change", function () {
        state.sort = sort.value;
        render();
      });
    }
    var table = byId("artistTable");
    if (table) {
      table.addEventListener("click", function (event) {
        var row = event.target.closest ? event.target.closest("tr[data-artist-id]") : null;
        if (!row) {
          return;
        }
        if (event.target.closest('[data-field="region"]')) {
          beginRegionEdit(row);
        } else if (event.target.closest('[data-field="rating"]')) {
          beginRatingEdit(row);
        }
      });
    }
    var pending = byId("artistPending");
    if (pending) {
      pending.addEventListener("click", function (event) {
        var approve = event.target.closest("[data-approve]");
        if (approve) {
          resolvePending(parseInt(approve.getAttribute("data-approve"), 10), true);
          return;
        }
        var reject = event.target.closest("[data-reject]");
        if (reject) {
          resolvePending(parseInt(reject.getAttribute("data-reject"), 10), false);
        }
      });
    }
    // 캡처 단계에서 받는다 — modals.js 의 Escape 핸들러가 먼저 돌아 모달을 닫으면
    // 아래 검사가 항상 false 가 되어 화면까지 같이 닫힌다(console.js 와 같은 이유).
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !state.open) {
        return;
      }
      if (state.editing) {
        return;
      }
      if (document.querySelector(".modal:not(.hidden)")) {
        return;
      }
      close();
    }, true);
  }

  function init() {
    if (!byId("dbArtistPanel")) {
      return;
    }
    bind();
  }

  window.ArtistTags = {
    init: init,
    open: open,
    close: close,
    reload: function () {
      state.loaded = false;
      load();
    }
  };

  // app.js 의 탭 모듈 부팅 목록에 넣지 않는다 — 바인딩만 하면 되고 요청은 열 때 나간다.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(window, document);
