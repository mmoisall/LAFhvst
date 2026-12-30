(function (window, document) {
  "use strict";

  // 홈 타임라인(실행 행·활동 피드)에서 소스 이름을 누르면 뜨는 요약 카드.
  // 편집 모달(modals.js)과 역할이 다르다 — 여기서는 "무엇을 모으는 소스인지"만 보여주고
  // 대표 이미지·최근 수집·경로·바로가기로 끝낸다. 폼을 열지 않으므로 한 번 더 눌러야
  // 편집으로 들어간다(실수로 값을 바꾸는 경로를 만들지 않는다).

  var CYC_LABEL = { 0: "수동", 1: "고정 주기", 2: "지능형" };
  var MODAL_ID = "sourceCardModal";

  var state = {
    id: null,
    source: null,
    images: [],
    loading: null,
    bound: false,
    pageTitle: null,
    previousFocus: null
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function esc(text) {
    return String(text === null || text === undefined ? "" : text)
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

  function siteChip(site, url) {
    if (!site) {
      return "";
    }
    if (window.DBExplorer && window.DBExplorer.siteChipHtml) {
      return window.DBExplorer.siteChipHtml(site, url);
    }
    return '<span class="site-chip">' + esc(site) + "</span>";
  }

  function statusBadge(source) {
    if (window.DBExplorer && window.DBExplorer.statusBadge) {
      return window.DBExplorer.statusBadge(source);
    }
    return '<span class="status-badge">' + esc(source.status || "-") + "</span>";
  }

  function stamp(value, withTime) {
    if (!value) {
      return "-";
    }
    var date = new Date(String(value).replace(" ", "T"));
    if (isNaN(date.getTime())) {
      return String(value);
    }
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    var day = date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate());
    if (!withTime) {
      return day;
    }
    return day + " " + pad(date.getHours()) + ":" + pad(date.getMinutes());
  }

  function relWhen(value) {
    if (!value) {
      return "-";
    }
    var date = new Date(String(value).replace(" ", "T"));
    if (isNaN(date.getTime())) {
      return "-";
    }
    var diff = Math.floor((Date.now() - date.getTime()) / 1000);
    if (diff < 0) {
      return stamp(value, true);
    }
    if (diff < 60) {
      return "방금";
    }
    if (diff < 3600) {
      return Math.floor(diff / 60) + "분 전";
    }
    if (diff < 86400) {
      return Math.floor(diff / 3600) + "시간 전";
    }
    if (diff < 86400 * 7) {
      return Math.floor(diff / 86400) + "일 전";
    }
    return stamp(value, false);
  }

  function minutes(value) {
    var total = Math.round(Number(value) || 0);
    if (!total) {
      return "-";
    }
    if (total < 60) {
      return total + "분";
    }
    var hours = Math.floor(total / 60);
    var rest = total % 60;
    return rest ? hours + "시간 " + rest + "분" : hours + "시간";
  }

  // 소스의 원본 주소. 트위터 키(`핸들(숫자)`)는 url 컬럼이 비어 있어 프로필 주소로 바꾼다
  // (app.js·db.js 와 같은 규칙).
  function openUrl(source) {
    if (window.DBExplorer && window.DBExplorer.sourceUrl) {
      var url = window.DBExplorer.sourceUrl(source);
      if (url) {
        return url;
      }
    }
    return (source && source.url) || "";
  }

  function imageNode(src, className) {
    return '<img class="' + className + '" loading="lazy" draggable="false" alt=""' +
      ' data-card-media="1" data-media-path="' + esc(src) + '">';
  }

  function heroHtml(source) {
    var list = state.images;
    if (!list.length) {
      return '<div class="sc-hero sc-hero-empty">' +
        '<span class="sc-hero-fallback">' + siteChip(source.site, openUrl(source)) +
        "<span>이미지 없음</span></span></div>";
    }
    var main = list[0];
    var thumbs = list.slice(1, 4).map(function (image, index) {
      return '<button class="sc-thumb" type="button" data-card-image="' + (index + 1) + '"' +
        ' aria-label="' + esc(image.name || "이미지") + '">' +
        imageNode(image.src, "sc-thumb-img") + "</button>";
    }).join("");
    return '<div class="sc-hero">' +
      '<button class="sc-hero-main" type="button" data-card-image="0"' +
      '  aria-label="대표 이미지 크게 보기">' +
      imageNode(main.src, "sc-hero-img") + "</button>" +
      (thumbs ? '<div class="sc-hero-thumbs">' + thumbs + "</div>" : "") +
      "</div>";
  }

  function factsHtml(source) {
    var ai = source.ai_state || {};
    var rows = [
      ["최근 수집", relWhen(source.recent_run_at)],
      ["마지막 성공", relWhen(source.last_success_at)],
      ["파일", (source.file_count || 0) + "개"],
      ["주기", CYC_LABEL[source.cyc_option || 0] +
        (source.cyc ? " · " + minutes(source.cyc) : "")],
      ["평소 업로드", source.learned_upload_cycle
        ? minutes(source.learned_upload_cycle) + " 간격"
        : "-"],
      ["AI 판단", ai.label || "-"]
    ];
    return '<dl class="sc-facts">' + rows.map(function (row) {
      return "<div><dt>" + esc(row[0]) + "</dt><dd>" + esc(row[1]) + "</dd></div>";
    }).join("") + "</dl>";
  }

  function pathRow(label, value) {
    if (!value) {
      return "";
    }
    return '<div class="sc-path"><span class="sc-path-label">' + esc(label) + "</span>" +
      '<span class="sc-path-value" title="' + esc(value) + '">' + esc(value) + "</span></div>";
  }

  function optionsHtml(source) {
    var config = source.effective_config || source.config || {};
    var altPaths = Array.isArray(config.alt_paths) ? config.alt_paths : [];
    var cmbPaths = Array.isArray(config.cmb_paths) ? config.cmb_paths : [];
    var tags = source.effective_tag_list || [];
    var chips = [];
    if (config.alt_mode) {
      chips.push('<span class="sc-chip">대체경로 ' + esc(config.alt_mode) + "</span>");
    }
    if (config.alt_schedule) {
      chips.push('<span class="sc-chip">동기화 ' + esc(config.alt_schedule) + "</span>");
    }
    if (altPaths.length) {
      chips.push('<span class="sc-chip">alt ' + altPaths.length + "개</span>");
    }
    if (cmbPaths.length) {
      chips.push('<span class="sc-chip">cmb ' + cmbPaths.length + "개</span>");
    }
    tags.slice(0, 6).forEach(function (tag) {
      chips.push('<span class="sc-chip is-tag">' + esc(tag) + "</span>");
    });
    var paths = pathRow("저장", source.download_directory || source.save_path) +
      (source.folder_name ? pathRow("폴더", source.folder_name) : "");
    return (chips.length ? '<div class="sc-chips">' + chips.join("") + "</div>" : "") +
      (paths ? '<div class="sc-paths">' + paths + "</div>" : "");
  }

  function renderFoot(source) {
    var foot = byId("sourceCardFoot");
    if (!foot) {
      return;
    }
    var url = safeUrl(openUrl(source));
    var link = url
      ? '<a class="btn primary" href="' + esc(url) + '" target="_blank" rel="noopener"' +
        ' title="' + esc(url) + '">원본 열기 ↗</a>'
      : '<button class="btn" type="button" disabled title="이 소스에는 열 주소가 없습니다">원본 열기</button>';
    foot.innerHTML = link +
      '<button class="btn" type="button" data-card-action="reveal">폴더 열기</button>' +
      '<button class="btn" type="button" data-card-action="locate">DB 위치</button>' +
      '<button class="btn" type="button" data-card-action="edit">편집</button>' +
      '<button class="btn" type="button" data-card-action="close">닫기</button>';
  }

  function render(source) {
    var body = byId("sourceCardBody");
    var title = byId("sourceCardName");
    if (!body) {
      return;
    }
    if (!source) {
      body.innerHTML = '<p class="muted">소스 정보를 불러오지 못했습니다.</p>';
      return;
    }
    if (title) {
      title.innerHTML = siteChip(source.site, openUrl(source)) + " " +
        '<span class="sc-name">' + esc(source.name || ("#" + source.id)) + "</span>" +
        statusBadge(source);
    }
    if (state.pageTitle === null) {
      state.pageTitle = document.title;
    }
    document.title = (source.name || "소스") + " · LAFhvst";
    body.innerHTML = heroHtml(source) +
      '<div class="sc-meta">' +
      '<span class="sc-key" title="소스 키">' + esc(source.key || source.site || "-") + "</span>" +
      '<span class="muted">ID ' + esc(source.id) + "</span>" +
      "</div>" +
      factsHtml(source) +
      optionsHtml(source) +
      (source.key_spec
        ? '<p class="sc-keys" title="수집 조건(키 스펙)">' + esc(source.key_spec) + "</p>"
        : "") +
      (source.memo ? '<p class="sc-memo">' + esc(source.memo) + "</p>" : "");
    if (window.API && window.API.attachImages) {
      window.API.attachImages(body);
    }
  }

  function openLightboxAt(index) {
    var list = state.images;
    if (!list.length || !window.MediaLightbox) {
      return;
    }
    var source = state.source || {};
    window.MediaLightbox.open(list.map(function (image) {
      return {
        src: image.src,
        name: image.name || "",
        site: source.site || "",
        uploader: source.name || "",
        when: stamp(source.recent_file_mtime, true),
        sourceId: source.id
      };
    }), index);
  }

  function refresh() {
    var id = state.id;
    if (!id) {
      return;
    }
    state.loading = window.API.getSource(id).then(function (source) {
      state.source = source;
      if (state.id !== id) {
        return null;
      }
      render(source);
      renderFoot(source);
      return window.API.getSourceImages(id, 4).then(function (result) {
        state.images = ((result && result.images) || []).map(function (image) {
          return {
            src: image.url + "?v=" + encodeURIComponent(image.mtime || ""),
            name: image.name || ""
          };
        });
        if (state.id === id) {
          render(state.source);
        }
      }).catch(function () {
        state.images = [];
        if (state.id === id) {
          render(state.source);
        }
      });
    }).catch(function () {
      if (state.id === id) {
        render(null);
      }
    });
    return state.loading;
  }

  var FOCUSABLE_SELECTOR = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

  function show() {
    var modal = byId(MODAL_ID);
    if (!modal) {
      return;
    }
    state.previousFocus = document.activeElement;
    modal.classList.remove("hidden");
    var items = typeof modal.querySelectorAll === "function"
      ? modal.querySelectorAll(FOCUSABLE_SELECTOR)
      : [];
    for (var i = 0; i < items.length; i++) {
      if (items[i].offsetParent !== null || items[i] === document.activeElement) {
        items[i].focus();
        break;
      }
    }
  }

  function close() {
    var modal = byId(MODAL_ID);
    if (modal) {
      modal.classList.add("hidden");
    }
    if (state.pageTitle !== null) {
      document.title = state.pageTitle;
      state.pageTitle = null;
    }
    state.id = null;
    state.source = null;
    state.images = [];
    if (state.previousFocus && state.previousFocus.isConnected && state.previousFocus.focus) {
      state.previousFocus.focus();
    }
    state.previousFocus = null;
  }

  function open(sourceId) {
    var id = parseInt(sourceId, 10);
    if (isNaN(id)) {
      return;
    }
    state.id = id;
    state.source = null;
    state.images = [];
    var title = byId("sourceCardName");
    var body = byId("sourceCardBody");
    var foot = byId("sourceCardFoot");
    if (title) {
      title.textContent = "소스";
    }
    if (body) {
      body.innerHTML = '<p class="muted">불러오는 중…</p>';
    }
    if (foot) {
      foot.innerHTML = "";
    }
    show();
    return refresh();
  }

  function action(name) {
    var source = state.source;
    if (!source) {
      return;
    }
    if (name === "close") {
      close();
      return;
    }
    if (name === "edit") {
      close();
      window.API.getSource(source.id).then(function (fresh) {
        if (window.Modals && window.Modals.openSource) {
          window.Modals.openSource(fresh || source);
        }
      }).catch(function () {
        if (window.Modals && window.Modals.openSource) {
          window.Modals.openSource(source);
        }
      });
      return;
    }
    if (name === "reveal") {
      if (window.RemoteMode && (window.RemoteMode.handleReveal
        ? window.RemoteMode.handleReveal("source", source.id)
        : window.RemoteMode.blockLocalOnly())) {
        return;
      }
      window.API.revealSource(source.id).then(function () {
        if (window.Toast) {
          window.Toast.show("탐색기를 열었습니다.", "success");
        }
      }).catch(function (error) {
        if (window.Toast) {
          window.Toast.show(error.message || "탐색기를 열 수 없습니다.", "error");
        }
      });
      return;
    }
    if (name === "locate") {
      close();
      if (window.Nav && window.Nav.switchPage) {
        window.Nav.switchPage("db");
      }
      if (window.DBExplorer && window.DBExplorer.goToSource) {
        window.DBExplorer.goToSource(source.id, false);
      }
    }
  }

  function bind() {
    if (state.bound) {
      return;
    }
    var modal = byId(MODAL_ID);
    if (!modal) {
      return;
    }
    state.bound = true;
    // 배경 클릭은 mousedown으로 분리 — 드래그 후 모달 밖에서 mouseup이 나면
    // click 이벤트가 modal 타겟으로 오지 않아 오작동으로 닫히는 것을 막는다.
    modal.addEventListener("mousedown", function (event) {
      if (event.target === modal) {
        close();
        return;
      }
    });
    modal.addEventListener("click", function (event) {
      var thumb = event.target.closest ? event.target.closest("[data-card-image]") : null;
      if (thumb) {
        event.preventDefault();
        openLightboxAt(parseInt(thumb.getAttribute("data-card-image"), 10) || 0);
        return;
      }
      var button = event.target.closest ? event.target.closest("[data-card-action]") : null;
      if (button) {
        event.preventDefault();
        action(button.getAttribute("data-card-action"));
      }
    });
    // 캡처 단계: modals.js 의 문서 핸들러보다 먼저 받아 이 카드만 닫는다.
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !state.id) {
        return;
      }
      // 라이트박스가 열려 있으면 이 카드의 Escape 는 무시한다.
      if (window.MediaLightbox && window.MediaLightbox.isOpen && window.MediaLightbox.isOpen()) {
        return;
      }
      event.stopPropagation();
      close();
    }, true);
  }

  window.SourceCard = {
    init: bind,
    open: open,
    close: close
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }
})(window, document);
