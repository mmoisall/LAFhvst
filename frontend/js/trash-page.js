(function (window, document) {
  "use strict";

  // 설정의 휴지통 카드(js/trash.js)와 같은 백업 목록을 독립 문서에서 다룬다.
  // 이 페이지는 index.html 의 스크립트를 물려받지 못하므로 표시·배선을 여기서 갖는다.

  var KIND_LABEL = {
    source: "소스",
    folder: "폴더",
    profile: "프로파일",
    log: "로그",
    logs: "로그",
    batch: "일괄 삭제"
  };

  // 상태 줄은 "요약(개수·용량)" 과 "방금 한 일" 을 함께 보여 준다.
  // 목록을 다시 읽을 때마다 방금 한 일이 지워지면 복원 결과를 놓친다.
  var summary = "";
  var notice = "";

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
    var status = byId("trashPageStatus");
    if (status) {
      status.textContent = text;
    }
  }

  function paint() {
    setStatus([summary, notice].filter(Boolean).join(" · "));
  }

  function fmtCounts(counts) {
    var labels = [];
    Object.keys(counts || {}).forEach(function (key) {
      labels.push((KIND_LABEL[key] || key) + " " + counts[key]);
    });
    return labels.length ? labels.join(" · ") : "-";
  }

  function fmtSize(value) {
    var size = Number(value || 0);
    if (size >= 1024 * 1024) {
      return (size / (1024 * 1024)).toFixed(1) + " MB";
    }
    if (size >= 1024) {
      return Math.round(size / 1024) + " KB";
    }
    return size + " B";
  }

  // 매니페스트의 created_at 은 시간대가 붙지 않은 로컬 시각 문자열이다.
  // Date 로 파싱하면 실행 환경에 따라 흔들리므로 잘라서 보여 준다.
  function fmtWhen(value) {
    var text = String(value || "");
    return text.length < 16 ? (text || "-") : text.slice(0, 10) + " " + text.slice(11, 16);
  }

  function render(result) {
    var list = byId("trashPageList");
    var empty = byId("trashPageEmpty");
    if (!list) {
      return;
    }
    var items = (result && result.items) || [];
    var totalSize = 0;
    list.innerHTML = items.map(function (item) {
      totalSize += Number(item.size || 0);
      var meta = esc(fmtWhen(item.created_at)) + " · " + esc(fmtCounts(item.counts)) +
        " · " + esc(fmtSize(item.size));
      if (item.retention) {
        meta += " · " + esc(item.retention);
      }
      return '<div class="trash-row' + (item.prunable ? " trash-row-prunable" : "") + '">' +
        '<div class="trash-main">' +
        "<b>" + esc(KIND_LABEL[item.kind] || item.kind) + "</b>" +
        '<span class="trash-meta">' + meta + "</span>" +
        (item.prunable ? '<span class="trash-prunable">다음 정리에서 삭제</span>' : "") +
        "</div>" +
        '<div class="trash-actions">' +
        '<button class="btn btn-sm primary" type="button" data-trash-action="restore" ' +
        'data-trash-id="' + esc(item.id) + '">복원</button>' +
        '<button class="btn btn-sm danger" type="button" data-trash-action="delete" ' +
        'data-trash-id="' + esc(item.id) + '">영구 삭제</button>' +
        "</div></div>";
    }).join("");
    if (empty) {
      empty.classList.toggle("hidden", Boolean(items.length));
    }
    var total = Number((result && result.total) || 0);
    var candidates = Number((result && result.candidates) || 0);
    summary = total ? total + "개 · " + fmtSize(totalSize) : "";
    if (candidates) {
      summary += (summary ? " · " : "") + "정리 후보 " + candidates + "개";
    }
    paint();
  }

  function load(message) {
    var refresh = byId("trashPageRefresh");
    notice = message || "";
    if (refresh) {
      refresh.disabled = true;
    }
    setStatus("불러오는 중…");
    window.API.getTrash().then(function (result) {
      render(result);
    }).catch(function (error) {
      // 오류일 때 "백업된 항목이 없습니다" 로 보이면 빈 목록과 구분되지 않는다.
      var list = byId("trashPageList");
      var empty = byId("trashPageEmpty");
      if (list) {
        list.innerHTML = "";
      }
      if (empty) {
        empty.classList.add("hidden");
      }
      summary = "";
      notice = error.message || "휴지통을 불러오지 못했습니다.";
      paint();
    }).then(function () {
      if (refresh) {
        refresh.disabled = false;
      }
    });
  }

  // 보관 정책을 지금 적용한다. 되돌릴 수 없으므로 지울 건수를 먼저 받아 묻는다.
  function prune() {
    var button = byId("trashPagePrune");
    if (button) {
      button.disabled = true;
    }
    var release = function () {
      if (button) {
        button.disabled = false;
      }
    };
    window.API.pruneTrash(true).then(function (plan) {
      var count = ((plan && plan.candidates) || []).length;
      if (!count) {
        notice = "정리할 백업이 없습니다.";
        paint();
        return null;
      }
      if (!window.confirm("보관 정책에 따라 " + count + "개를 영구 삭제할까요? " +
        "복원할 수 없습니다. (다운로드한 파일은 지우지 않습니다)")) {
        return null;
      }
      return window.API.pruneTrash(false).then(function (done) {
        load(((done && done.removed) || 0) + "개를 정리했습니다.");
      });
    }).catch(function (error) {
      notice = error.message || "정리하지 못했습니다.";
      paint();
    }).then(release);
  }

  function restore(button, id) {
    button.disabled = true;
    window.API.restoreTrash(id).then(function (result) {
      var count = (result && result.restored) || 0;
      load(count ? count + "개 항목을 복원했습니다." : "복원할 항목이 없었습니다.");
    }).catch(function (error) {
      button.disabled = false;
      notice = error.message || "복원하지 못했습니다.";
      paint();
    });
  }

  function destroy(button, id) {
    if (!window.confirm("이 백업을 영구 삭제할까요? 복원할 수 없습니다. (다운로드한 파일은 지우지 않습니다)")) {
      return;
    }
    button.disabled = true;
    window.API.deleteTrash(id).then(function () {
      load("백업을 삭제했습니다.");
    }).catch(function (error) {
      button.disabled = false;
      notice = error.message || "삭제하지 못했습니다.";
      paint();
    });
  }

  function handleClick(event) {
    var button = event.target.closest("button[data-trash-action]");
    if (!button) {
      return;
    }
    var id = button.getAttribute("data-trash-id");
    if (!id) {
      return;
    }
    if (button.getAttribute("data-trash-action") === "restore") {
      restore(button, id);
      return;
    }
    destroy(button, id);
  }

  function init() {
    var refresh = byId("trashPageRefresh");
    if (refresh) {
      refresh.addEventListener("click", function () {
        load("");
      });
    }
    var pruneBtn = byId("trashPagePrune");
    if (pruneBtn) {
      pruneBtn.addEventListener("click", prune);
    }
    var list = byId("trashPageList");
    if (list) {
      list.addEventListener("click", handleClick);
    }
    if (!window.API || !window.API.getTrash) {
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
