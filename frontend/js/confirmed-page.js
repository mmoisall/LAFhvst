(function (window, document) {
  "use strict";

  // 종료·계정 소실 소스를 '미확인' / '확인완료' 탭으로 나누어 독립 문서에서 관리한다.
  // 이 페이지는 index.html 의 스크립트를 물려받지 못하므로 표시·배선을 여기서 갖는다.

  var STATUS_LABEL = {
    ACTIVE: "정상",
    ENDED: "종료",
    DELETED: "계정 소실"
  };

  var notice = "";
  var total = 0;
  var activeTab = "unconfirmed";
  var allStopped = [];
  var currentItems = [];
  var selectedIds = {};
  var focusedIndex = -1;
  var bulkBusy = false;

  function byId(id) {
    return document.getElementById(id);
  }

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function setStatus(text) {
    var status = byId("confirmedStatus");
    if (status) {
      status.textContent = text;
    }
  }

  function emptyMessage() {
    return activeTab === "confirmed"
      ? "확인완료한 소스가 없습니다. 미확인 탭에서 확인을 누르면 여기로 옮겨집니다."
      : "미확인 종료·소실 소스가 없습니다.";
  }

  function paint() {
    var head = total ? total + "개" : "";
    setStatus([head, notice].filter(Boolean).join(" · ") || emptyMessage());
  }

  function fmtDateTime(value) {
    if (!value) {
      return "-";
    }
    var date = new Date(value);
    if (isNaN(date.getTime())) {
      return String(value);
    }
    return date.toLocaleString();
  }

  function headline(item) {
    var name = item.name || ("소스 #" + item.id);
    return item.site ? item.site + " - " + name : name;
  }

  // 'parent folder' — 다운로드 폴더를 담고 있는 폴더(save_path). 루트는 모든 소스가
  // 공유해 구분에 도움이 안 되므로 루트 아래 이름만 보여 주고 전체 경로는 title 에 둔다.
  function folderLabel(item) {
    var parent = String((item && item.save_path) || "").trim();
    if (!parent) {
      return "";
    }
    var root = String((item && item.root_name) || "").trim();
    if (!root) {
      return parent;
    }
    var flat = function (text) {
      return text.replace(/\\/g, "/").replace(/\/+$/, "");
    };
    var base = flat(root);
    if (flat(parent) === base) {
      return parent;
    }
    if (flat(parent).indexOf(base + "/") === 0) {
      return parent.slice(base.length + 1);
    }
    return parent;
  }

  function folderLine(item) {
    var label = folderLabel(item);
    if (!label) {
      return "";
    }
    var parent = String((item && item.save_path) || "").trim();
    return '<span class="trash-folder" title="' +
      esc(parent ? "부모 폴더: " + parent : "저장 폴더를 찾을 수 없습니다") + '">' +
      esc(label) + "</span>";
  }

  // 트위터 키(`핸들 (id)`·숫자 ID)는 url 컬럼이 비어 있다. DB 목록과 같은 규칙을 쓰도록
  // js/db.js 의 sourceUrl 을 빌려 쓰고, 없을 때만 url 컬럼으로 물러난다.
  function sourceUrl(item) {
    if (window.DBExplorer && window.DBExplorer.sourceUrl) {
      return window.DBExplorer.sourceUrl(item);
    }
    return (item && item.url) || "";
  }

  // 설정 카드와 같은 문구 규칙 — 서버가 'auto: <사유>' 로 남긴 자동 판정과 사용자가
  // 직접 지정한 상태를 구분해 보여 준다.
  function autoReason(reason) {
    var text = String(reason || "");
    return text.indexOf("auto: ") === 0 ? text.slice(6) : "";
  }

  function statusSelectHtml(item) {
    var id = esc(item.id);
    var current = item.status || "ACTIVE";
    var options = ["ACTIVE", "ENDED", "DELETED"].map(function (value) {
      return '<option value="' + value + '"' +
        (value === current ? " selected" : "") + ">" +
        esc(STATUS_LABEL[value] || value) + "</option>";
    }).join("");
    return '<select class="btn btn-sm" data-source-status-id="' + id + '" ' +
      'aria-label="소스 상태 변경">' + options + "</select>";
  }

  function rowHtml(item, index) {
    var id = esc(item.id);
    var rawId = String(item.id);
    var checked = Boolean(selectedIds[rawId]);
    var focused = index === focusedIndex;
    var url = sourceUrl(item);
    var auto = autoReason(item.status_reason);
    var meta = [
      auto ? "자동 판정" : "직접 지정",
      auto || item.status_reason || STATUS_LABEL[item.status] || item.status
    ];
    if (item.status_changed_at) {
      meta.push(fmtDateTime(item.status_changed_at) + " 변경");
    }
    if (item.confirmed_at) {
      meta.push(fmtDateTime(item.confirmed_at) + " 확인");
    }
    var link = url
      ? '<a class="btn btn-sm" href="' + esc(url) + '" target="_blank" rel="noopener" ' +
        'title="' + esc(url) + '" aria-label="소스 링크 열기">링크 열기</a>'
      : '<button class="btn btn-sm" type="button" disabled ' +
        'title="이 소스에는 열 주소가 없습니다" aria-label="소스 링크 열기">링크 열기</button>';

    var tailActions = activeTab === "confirmed"
      ? '<button class="btn btn-sm" type="button" data-source-unconfirm="' + id + '" ' +
        'title="확인을 되돌려 미확인 대상으로 돌려놓습니다" aria-label="확인완료 되돌리기">되돌리기</button>' +
        '<button class="btn btn-sm danger" type="button" data-source-archive="' + id + '" ' +
        'data-source-name="' + esc(headline(item)) + '" ' +
        'title="이 소스를 휴지통에 보관합니다(다운로드한 파일은 그대로 남습니다)" ' +
        'aria-label="소스를 휴지통에 보관">휴지통으로</button>'
      : '<button class="btn btn-sm primary" type="button" data-source-confirm="' + id + '" ' +
        'title="확인완료 탭으로 옮깁니다(상태·수집·파일은 그대로)" aria-label="소스 확인">확인</button>' +
        statusSelectHtml(item);

    var thumbSrc = "/api/sources/" + encodeURIComponent(item.id) + "/thumbnail";

    return '<div class="trash-row' + (focused ? " is-focused" : "") + '" data-source-id="' + id + '">' +
      '<input type="checkbox" class="confirmed-check" data-source-check="' + id + '"' +
      (checked ? " checked" : "") + ' aria-label="' + esc(headline(item)) + ' 선택">' +
      '<div class="trash-main has-thumb">' +
      '<img class="source-status-thumb" data-media-path="' + esc(thumbSrc) +
      '" alt="" decoding="async">' +
      '<div class="source-status-info">' +
      "<b>" + esc(headline(item)) + "</b>" +
      '<span class="trash-meta">' + esc(meta.join(" · ")) + "</span>" +
      folderLine(item) +
      "</div></div>" +
      '<div class="trash-actions">' +
      link +
      // 메인 앱은 DB 탭으로 전환해 그 소스로 이동한다. 이 문서에는 앱 셸이 없으므로
      // 부팅 딥링크(`./?source=<id>`)로 넘긴다 — app.js 가 그 쿼리를 읽어 DB 탭을 연다.
      '<a class="btn btn-sm" href="./?source=' + id + '" target="_blank" rel="noopener" ' +
      'title="DB 탭에서 이 소스를 찾아갑니다" aria-label="소스 DB 위치">DB 위치</a>' +
      '<button class="btn btn-sm" type="button" data-source-reveal="' + id + '" ' +
      'title="저장 폴더를 탐색기로 엽니다" aria-label="소스 폴더 열기">폴더 열기</button>' +
      tailActions +
      "</div></div>";
  }

  function sortByConfirmed(items) {
    return items.slice().sort(function (left, right) {
      return String(right.confirmed_at || "").localeCompare(String(left.confirmed_at || ""));
    });
  }

  function sortByChanged(items) {
    return items.slice().sort(function (left, right) {
      return String(right.status_changed_at || "").localeCompare(String(left.status_changed_at || ""));
    });
  }

  function getTabItems(tab) {
    if (tab === "confirmed") {
      return sortByConfirmed(allStopped.filter(function (item) {
        return Boolean(item.confirmed_at);
      }));
    }
    return sortByChanged(allStopped.filter(function (item) {
      return !item.confirmed_at;
    }));
  }

  function getSelectedIdList() {
    return currentItems
      .map(function (item) { return String(item.id); })
      .filter(function (id) { return Boolean(selectedIds[id]); });
  }

  function updateTabUi() {
    var unconfirmedCount = allStopped.filter(function (item) {
      return !item.confirmed_at;
    }).length;
    var confirmedCount = allStopped.filter(function (item) {
      return Boolean(item.confirmed_at);
    }).length;

    var tabUnconf = byId("tabCountUnconfirmed");
    var tabConf = byId("tabCountConfirmed");
    if (tabUnconf) {
      tabUnconf.textContent = String(unconfirmedCount);
    }
    if (tabConf) {
      tabConf.textContent = String(confirmedCount);
    }

    var buttons = document.querySelectorAll(".confirmed-tabs [data-tab]");
    Array.prototype.forEach.call(buttons, function (btn) {
      var isActive = btn.getAttribute("data-tab") === activeTab;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", isActive ? "true" : "false");
    });

    var bulkUnconf = byId("confirmedBulkUnconfirmed");
    var bulkConf = byId("confirmedBulkConfirmed");
    if (bulkUnconf) {
      bulkUnconf.classList.toggle("hidden", activeTab !== "unconfirmed");
    }
    if (bulkConf) {
      bulkConf.classList.toggle("hidden", activeTab !== "confirmed");
    }
  }

  function updateBulkBar() {
    var selected = getSelectedIdList();
    var count = selected.length;
    var countEl = byId("confirmedSelectedCount");
    if (countEl) {
      countEl.textContent = count + "개 선택";
    }

    var selectAll = byId("confirmedSelectAll");
    if (selectAll) {
      selectAll.disabled = currentItems.length === 0 || bulkBusy;
      selectAll.checked = currentItems.length > 0 && count === currentItems.length;
      selectAll.indeterminate = count > 0 && count < currentItems.length;
    }

    var disableBulk = count === 0 || bulkBusy;
    ["confirmedBulkConfirm", "confirmedBulkRestore", "confirmedBulkUnconfirm", "confirmedBulkArchive"].forEach(function (id) {
      var btn = byId(id);
      if (btn) {
        btn.disabled = disableBulk;
      }
    });
  }

  function applyFocusClass(scroll) {
    var list = byId("confirmedList");
    if (!list) {
      return;
    }
    var rows = list.querySelectorAll(".trash-row");
    Array.prototype.forEach.call(rows, function (row, idx) {
      var focused = idx === focusedIndex;
      row.classList.toggle("is-focused", focused);
      if (focused && scroll && row.scrollIntoView) {
        row.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function attachThumbs(container) {
    if (!container) {
      return;
    }
    var imgs = container.querySelectorAll("img.source-status-thumb");
    Array.prototype.forEach.call(imgs, function (img) {
      img.addEventListener("load", function () {
        img.classList.add("is-loaded");
      }, { once: true });
      img.addEventListener("error", function () {
        img.classList.remove("is-loaded");
        img.remove();
      }, { once: true });
    });
    if (window.API && window.API.attachImages) {
      window.API.attachImages(container);
    }
    Array.prototype.forEach.call(imgs, function (img) {
      if (img.complete && img.naturalWidth > 0) {
        img.classList.add("is-loaded");
      }
    });
  }

  function render() {
    var list = byId("confirmedList");
    var empty = byId("confirmedEmpty");
    currentItems = getTabItems(activeTab);

    // 현재 탭에 없는 선택 ID 제거
    var valid = {};
    currentItems.forEach(function (item) {
      var key = String(item.id);
      if (selectedIds[key]) {
        valid[key] = true;
      }
    });
    selectedIds = valid;

    if (currentItems.length === 0) {
      focusedIndex = -1;
    } else if (focusedIndex >= currentItems.length) {
      focusedIndex = currentItems.length - 1;
    }

    updateTabUi();

    if (list) {
      total = currentItems.length;
      list.innerHTML = currentItems.map(rowHtml).join("");
      attachThumbs(list);
    }
    if (empty) {
      empty.textContent = emptyMessage();
      empty.classList.toggle("hidden", Boolean(currentItems.length));
    }
    updateBulkBar();
    paint();
  }

  function setTab(tab) {
    var next = tab === "confirmed" ? "confirmed" : "unconfirmed";
    if (activeTab === next) {
      return;
    }
    activeTab = next;
    selectedIds = {};
    focusedIndex = -1;
    notice = "";
    try {
      var url = new URL(window.location.href);
      if (activeTab === "confirmed") {
        url.searchParams.set("tab", "confirmed");
      } else {
        url.searchParams.delete("tab");
      }
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    } catch (e) {
      // ignore history errors in restricted environments
    }
    render();
  }

  function load(message) {
    var refresh = byId("confirmedRefresh");
    notice = message || "";
    if (refresh) {
      refresh.disabled = true;
    }
    setStatus("불러오는 중…");
    window.API.getSources().then(function (sources) {
      allStopped = (sources || []).filter(function (item) {
        return item && (item.status === "ENDED" || item.status === "DELETED");
      });
      render();
    }).catch(function (error) {
      var list = byId("confirmedList");
      var empty = byId("confirmedEmpty");
      if (list) {
        list.innerHTML = "";
      }
      if (empty) {
        empty.classList.add("hidden");
      }
      allStopped = [];
      currentItems = [];
      selectedIds = {};
      focusedIndex = -1;
      total = 0;
      updateTabUi();
      updateBulkBar();
      notice = error.message || "소스 목록을 불러오지 못했습니다.";
      paint();
    }).then(function () {
      if (refresh) {
        refresh.disabled = false;
      }
    });
  }

  function toast(text, kind) {
    if (window.Toast && window.Toast.show) {
      window.Toast.show(text, kind);
    }
  }

  function confirmOne(button) {
    var sourceId = button.getAttribute("data-source-confirm");
    if (!sourceId) {
      return;
    }
    button.disabled = true;
    window.API.updateSource(sourceId, { confirmed: true }).then(function () {
      toast("확인완료 탭으로 옮겼습니다.", "success");
      load("확인완료 탭으로 옮겼습니다.");
    }).catch(function (error) {
      button.disabled = false;
      notice = error.message || "확인 처리하지 못했습니다.";
      paint();
    });
  }

  function undoConfirm(button) {
    var sourceId = button.getAttribute("data-source-unconfirm");
    if (!sourceId) {
      return;
    }
    button.disabled = true;
    window.API.updateSource(sourceId, { confirmed: false }).then(function () {
      toast("미확인 대상으로 되돌렸습니다.", "success");
      load("미확인 대상으로 되돌렸습니다.");
    }).catch(function (error) {
      button.disabled = false;
      notice = error.message || "되돌리지 못했습니다.";
      paint();
    });
  }

  function changeStatus(selectEl) {
    var sourceId = selectEl.getAttribute("data-source-status-id");
    var nextStatus = selectEl.value;
    if (!sourceId || !nextStatus) {
      return;
    }
    selectEl.disabled = true;
    window.API.updateSource(sourceId, { status: nextStatus }).then(function () {
      toast("상태를 변경했습니다.", "success");
      load("상태를 변경했습니다.");
    }).catch(function (error) {
      selectEl.disabled = false;
      notice = error.message || "상태를 변경하지 못했습니다.";
      paint();
    });
  }

  // DELETE 가 먼저 휴지통 스냅샷을 만들고 DB 행만 지운다(다운로드한 파일은 그대로).
  // 실수로 누르면 목록에서 사라지므로 한 번 묻는다.
  function archive(button) {
    var sourceId = button.getAttribute("data-source-archive");
    if (!sourceId) {
      return;
    }
    var name = button.getAttribute("data-source-name") || "이 소스";
    var question = name + " 소스를 휴지통에 보관할까요?\n" +
      "다운로드한 파일은 그대로 남고, 휴지통에서 복원할 수 있습니다. " +
      "백업은 보관 정책(최근 7일 전부, 이후 하루/주/월 1건)에 따라 정리됩니다.";
    if (!window.confirm(question)) {
      return;
    }
    button.disabled = true;
    window.API.deleteSource(sourceId).then(function () {
      toast("휴지통에 보관했습니다.", "success");
      load("휴지통에 보관했습니다.");
    }).catch(function (error) {
      button.disabled = false;
      notice = error.message || "휴지통에 보관하지 못했습니다.";
      paint();
    });
  }

  function reveal(button) {
    var sourceId = button.getAttribute("data-source-reveal");
    if (!sourceId) {
      return;
    }
    if (window.RemoteMode && window.RemoteMode.handleReveal) {
      if (window.RemoteMode.handleReveal("source", sourceId)) {
        return;
      }
    } else if (window.RemoteMode && window.RemoteMode.blockLocalOnly) {
      if (window.RemoteMode.blockLocalOnly()) {
        return;
      }
    } else if (window.API && window.API.mediaNeedsAuth && window.API.mediaNeedsAuth() &&
               /Android/i.test(navigator.userAgent || "") && window.API.getRemoteNetworkLink) {
      button.disabled = true;
      window.API.getRemoteNetworkLink("source", sourceId).then(function (result) {
        button.disabled = false;
        if (result && result.deep_link) {
          toast("LAF 갤러리에서 폴더를 엽니다…", "info");
          window.location.href = result.deep_link;
        } else {
          toast("네트워크 저장소 링크를 만들 수 없습니다. 테일스케일 연결을 확인하세요.", "info");
        }
      }).catch(function (error) {
        button.disabled = false;
        notice = error.message || "폴더 링크를 가져오지 못했습니다.";
        paint();
      });
      return;
    }
    button.disabled = true;
    window.API.revealSource(sourceId).then(function () {
      button.disabled = false;
      toast("탐색기를 열었습니다.", "success");
    }).catch(function (error) {
      button.disabled = false;
      notice = error.message || "탐색기를 열 수 없습니다.";
      paint();
    });
  }

  function runBulk(ids, worker, label) {
    if (!ids.length || bulkBusy) {
      return;
    }
    bulkBusy = true;
    updateBulkBar();
    var ok = 0;
    var failed = 0;
    var chain = Promise.resolve();
    ids.forEach(function (id) {
      chain = chain.then(function () {
        return worker(id).then(function () {
          ok += 1;
        }).catch(function () {
          failed += 1;
        });
      });
    });
    chain.then(function () {
      bulkBusy = false;
      selectedIds = {};
      var msg = failed
        ? label + ": " + ok + "건 성공 · " + failed + "건 실패"
        : label + ": " + ok + "건 완료";
      toast(msg, failed ? "warn" : "success");
      load(msg);
    });
  }

  function bulkConfirm() {
    var ids = getSelectedIdList();
    runBulk(ids, function (id) {
      return window.API.updateSource(id, { confirmed: true });
    }, "일괄 확인");
  }

  function bulkRestore() {
    var ids = getSelectedIdList();
    runBulk(ids, function (id) {
      return window.API.updateSource(id, { status: "ACTIVE" });
    }, "일괄 정상 복구");
  }

  function bulkUnconfirm() {
    var ids = getSelectedIdList();
    runBulk(ids, function (id) {
      return window.API.updateSource(id, { confirmed: false });
    }, "일괄 되돌리기");
  }

  function bulkArchive() {
    var ids = getSelectedIdList();
    if (!ids.length) {
      return;
    }
    var question = "선택한 " + ids.length + "개 소스를 휴지통에 보관할까요?\n" +
      "다운로드한 파일은 그대로 남고, 휴지통에서 복원할 수 있습니다.";
    if (!window.confirm(question)) {
      return;
    }
    runBulk(ids, function (id) {
      return window.API.deleteSource(id);
    }, "일괄 휴지통 보관");
  }

  function handleClick(event) {
    var row = event.target.closest(".trash-row");
    if (row) {
      var list = byId("confirmedList");
      if (list) {
        var rows = Array.prototype.slice.call(list.querySelectorAll(".trash-row"));
        var idx = rows.indexOf(row);
        if (idx >= 0) {
          focusedIndex = idx;
          applyFocusClass(false);
        }
      }
    }

    var target = event.target.closest("button");
    if (!target) {
      return;
    }
    if (target.getAttribute("data-source-reveal")) {
      reveal(target);
      return;
    }
    if (target.getAttribute("data-source-confirm")) {
      confirmOne(target);
      return;
    }
    if (target.getAttribute("data-source-unconfirm")) {
      undoConfirm(target);
      return;
    }
    if (target.getAttribute("data-source-archive")) {
      archive(target);
    }
  }

  function handleChange(event) {
    var target = event.target;
    if (!target) {
      return;
    }
    var checkId = target.getAttribute("data-source-check");
    if (checkId) {
      if (target.checked) {
        selectedIds[checkId] = true;
      } else {
        delete selectedIds[checkId];
      }
      updateBulkBar();
      return;
    }
    if (target.getAttribute("data-source-status-id")) {
      changeStatus(target);
    }
  }

  function isEditableElement(el) {
    if (!el) {
      return false;
    }
    var tag = String(el.tagName || "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(el.isContentEditable);
  }

  function focusedRowElement() {
    if (focusedIndex < 0) {
      return null;
    }
    var list = byId("confirmedList");
    if (!list) {
      return null;
    }
    var rows = list.querySelectorAll(".trash-row");
    return rows[focusedIndex] || null;
  }

  function handleKeydown(event) {
    if (event.ctrlKey || event.metaKey || event.altKey) {
      return;
    }
    if (isEditableElement(event.target)) {
      return;
    }
    if (!currentItems.length) {
      return;
    }

    var key = event.key;
    var lower = String(key || "").toLowerCase();

    if (lower === "j" || key === "ArrowDown") {
      event.preventDefault();
      focusedIndex = focusedIndex < 0 ? 0 : Math.min(currentItems.length - 1, focusedIndex + 1);
      applyFocusClass(true);
      return;
    }
    if (lower === "k" || key === "ArrowUp") {
      event.preventDefault();
      focusedIndex = focusedIndex < 0 ? 0 : Math.max(0, focusedIndex - 1);
      applyFocusClass(true);
      return;
    }

    var row = focusedRowElement();
    if (!row) {
      return;
    }

    if (key === " ") {
      event.preventDefault();
      var check = row.querySelector("[data-source-check]");
      if (check) {
        check.checked = !check.checked;
        var cid = check.getAttribute("data-source-check");
        if (check.checked) {
          selectedIds[cid] = true;
        } else {
          delete selectedIds[cid];
        }
        updateBulkBar();
      }
      return;
    }
    if (lower === "o") {
      var link = row.querySelector('a[aria-label="소스 링크 열기"]');
      if (link && link.click) {
        link.click();
      }
      return;
    }
    if (lower === "f") {
      var revealBtn = row.querySelector("[data-source-reveal]");
      if (revealBtn && !revealBtn.disabled) {
        revealBtn.click();
      }
      return;
    }
    if (lower === "c") {
      var actionBtn = activeTab === "confirmed"
        ? row.querySelector("[data-source-unconfirm]")
        : row.querySelector("[data-source-confirm]");
      if (actionBtn && !actionBtn.disabled) {
        actionBtn.click();
      }
    }
  }

  function initialTabFromQuery() {
    try {
      var params = new URLSearchParams(window.location.search || "");
      return params.get("tab") === "confirmed" ? "confirmed" : "unconfirmed";
    } catch (e) {
      return "unconfirmed";
    }
  }

  function init() {
    activeTab = initialTabFromQuery();

    var refresh = byId("confirmedRefresh");
    if (refresh) {
      refresh.addEventListener("click", function () {
        load("");
      });
    }

    var tabButtons = document.querySelectorAll(".confirmed-tabs [data-tab]");
    Array.prototype.forEach.call(tabButtons, function (btn) {
      btn.addEventListener("click", function () {
        setTab(btn.getAttribute("data-tab"));
      });
    });

    var selectAll = byId("confirmedSelectAll");
    if (selectAll) {
      selectAll.addEventListener("change", function () {
        if (selectAll.checked) {
          currentItems.forEach(function (item) {
            selectedIds[String(item.id)] = true;
          });
        } else {
          selectedIds = {};
        }
        render();
      });
    }

    var bindBulk = function (id, fn) {
      var el = byId(id);
      if (el) {
        el.addEventListener("click", fn);
      }
    };
    bindBulk("confirmedBulkConfirm", bulkConfirm);
    bindBulk("confirmedBulkRestore", bulkRestore);
    bindBulk("confirmedBulkUnconfirm", bulkUnconfirm);
    bindBulk("confirmedBulkArchive", bulkArchive);

    var list = byId("confirmedList");
    if (list) {
      list.addEventListener("click", handleClick);
      list.addEventListener("change", handleChange);
    }

    document.addEventListener("keydown", handleKeydown);

    if (!window.API || !window.API.getSources) {
      setStatus("API 클라이언트를 불러오지 못했습니다. 새로고침해 주세요.");
      return;
    }
    load("");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(window, document);
