(function (window, document) {
  "use strict";

  var KIND_LABEL = {
    source: "소스",
    folder: "폴더",
    profile: "프로파일",
    log: "로그",
    logs: "로그",
    batch: "일괄 삭제"
  };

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

  function toast(message, type) {
    if (window.Toast && window.Toast.show) {
      window.Toast.show(message, type);
    }
  }

  // 휴지통은 설정을 열 때마다 읽지 않는다. 기본은 접힌 드롭다운이고, 버튼을 눌러 펼칠 때만
  // 한 번 조회한다(목록이 길어 설정 화면이 통째로 길어지던 문제 + 탭 이동마다 나가던 요청).
  var expanded = false;
  var loaded = false;

  function setExpanded(next) {
    expanded = Boolean(next);
    var body = byId("trashBody");
    var toggle = byId("trashToggleBtn");
    var refresh = byId("trashRefreshBtn");
    var pruneBtn = byId("trashPruneBtn");
    var status = byId("trashStatusText");
    if (body) {
      body.classList.toggle("hidden", !expanded);
    }
    if (toggle) {
      toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      toggle.textContent = expanded ? "목록 접기" : "목록 보기";
    }
    if (refresh) {
      refresh.classList.toggle("hidden", !expanded);
    }
    if (pruneBtn) {
      pruneBtn.classList.toggle("hidden", !expanded);
    }
    if (!expanded && status) {
      status.textContent = "";
    }
  }

  function toggle() {
    setExpanded(!expanded);
    if (expanded && !loaded) {
      load();
    }
  }

  function render(result) {
    var list = byId("trashList");
    var empty = byId("trashEmpty");
    var status = byId("trashStatusText");
    if (!list) {
      return;
    }
    var items = (result && result.items) || [];
    list.innerHTML = items.map(function (item) {
      var meta = esc(item.created_at || "-") + " · " + esc(fmtCounts(item.counts)) +
        " · " + esc(fmtSize(item.size));
      if (item.retention) {
        meta += " · " + esc(item.retention);
      }
      return '<div class="trash-row' + (item.prunable ? " trash-row-prunable" : "") + '">' +
        '<div class="trash-main">' +
        '<b>' + esc(KIND_LABEL[item.kind] || item.kind) + '</b>' +
        '<span class="trash-meta">' + meta + '</span>' +
        (item.prunable ? '<span class="trash-prunable">다음 정리에서 삭제</span>' : "") +
        '</div>' +
        '<div class="trash-actions">' +
        '<button class="btn btn-sm primary" type="button" data-trash-action="restore" data-trash-id="' + esc(item.id) + '">복원</button>' +
        '<button class="btn btn-sm danger" type="button" data-trash-action="delete" data-trash-id="' + esc(item.id) + '">영구 삭제</button>' +
        '</div></div>';
    }).join("");
    if (status) {
      var parts = [];
      var total = Number((result && result.total) || 0);
      if (total) {
        parts.push(total + "개");
      }
      var candidates = Number((result && result.candidates) || 0);
      if (candidates) {
        parts.push("정리 후보 " + candidates + "개");
      }
      status.textContent = parts.join(" · ");
    }
    if (empty) {
      empty.classList.toggle("hidden", Boolean(items.length));
    }
  }

  function load() {
    var status = byId("trashStatusText");
    if (status) {
      status.textContent = "불러오는 중…";
    }
    window.API.getTrash().then(function (result) {
      loaded = true;
      render(result);
    }).catch(function (error) {
      if (status) {
        status.textContent = "";
      }
      toast(error.message || "휴지통을 불러오지 못했습니다.", "error");
    });
  }

  // 보관 정책(최근 7일 전부 → 하루/주/월 1건)을 지금 적용한다. 되돌릴 수 없으므로
  // 먼저 지울 건수를 받아(dry_run) 묻고 나서 지운다.
  function prune() {
    var button = byId("trashPruneBtn");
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
        toast("정리할 백업이 없습니다.", "info");
        return null;
      }
      if (!window.confirm("보관 정책에 따라 " + count + "개를 영구 삭제할까요? " +
        "복원할 수 없습니다. (다운로드한 파일은 지우지 않습니다)")) {
        return null;
      }
      return window.API.pruneTrash(false).then(function (done) {
        toast(((done && done.removed) || 0) + "개를 정리했습니다.", "success");
        load();
      });
    }).catch(function (error) {
      toast(error.message || "정리하지 못했습니다.", "error");
    }).then(release);
  }

  function handleClick(event) {
    var button = event.target.closest("button[data-trash-action]");
    if (!button) {
      return;
    }
    var id = button.getAttribute("data-trash-id");
    var action = button.getAttribute("data-trash-action");
    if (!id) {
      return;
    }
    button.disabled = true;
    if (action === "restore") {
      window.API.restoreTrash(id).then(function () {
        toast("복원했습니다.", "success");
        load();
      }).catch(function (error) {
        button.disabled = false;
        toast(error.message || "복원 실패", "error");
      });
      return;
    }
    if (!window.confirm("이 백업을 영구 삭제할까요? 복원할 수 없습니다.")) {
      button.disabled = false;
      return;
    }
    window.API.deleteTrash(id).then(function () {
      toast("백업을 삭제했습니다.", "success");
      load();
    }).catch(function (error) {
      button.disabled = false;
      toast(error.message || "삭제 실패", "error");
    });
  }

  // 다른 화면(종료 소스 행의 '확인')이 보관 직후 이 목록을 다시 읽게 한다.
  // 접힌 상태에서는 읽지 않는다 — "펼 때 한 번만 조회한다"는 규칙을 그대로 둔다.
  window.TrashPanel = {
    refreshIfOpen: function () {
      if (expanded) {
        load();
      }
    }
  };

  function init() {
    var refresh = byId("trashRefreshBtn");
    var list = byId("trashList");
    var toggleBtn = byId("trashToggleBtn");
    var pruneBtn = byId("trashPruneBtn");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", toggle);
    }
    if (refresh) {
      refresh.addEventListener("click", load);
    }
    if (pruneBtn) {
      pruneBtn.addEventListener("click", prune);
    }
    if (list) {
      list.addEventListener("click", handleClick);
    }
    var settingsNav = document.querySelector('[data-tab="settings"]');
    if (settingsNav) {
      settingsNav.addEventListener("click", function () {
        // 접힌 상태에서는 아무것도 읽지 않는다(설정 탭을 오갈 때마다 나가던 요청 제거).
        if (!expanded) {
          return;
        }
        window.setTimeout(load, 50);
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(window, document);
