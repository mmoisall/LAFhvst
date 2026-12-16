(function (window, document) {
  "use strict";

  // 설정 카드(js/app.js)의 '확인완료' 묶음과 같은 소스를 독립 문서에서 다룬다.
  // 휴지통(trash.html)과 같은 구성이되, 이 문서는 확인을 되돌리거나 휴지통으로 보관만
  // 한다 — '확인' 자체는 설정의 종료 소스 목록에서 한다.
  // 이 페이지는 index.html 의 스크립트를 물려받지 못하므로 표시·배선을 여기서 갖는다.

  var STATUS_LABEL = {
    ACTIVE: "정상",
    ENDED: "종료",
    DELETED: "계정 소실"
  };

  var notice = "";
  var total = 0;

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

  function paint() {
    var head = total ? total + "개" : "";
    setStatus([head, notice].filter(Boolean).join(" · ") || "확인완료한 소스가 없습니다.");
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
  // (js/app.js 의 sourceStatusFolderLabel 과 같은 규칙 — 독립 문서라 그 파일을 못 쓴다.)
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
      // 구분자 치환은 글자 수를 바꾸지 않으므로 원본에서 같은 위치를 잘라 낸다.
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
  // 직접 지정한 상태를 구분해 보여 준다(섞이면 원인을 오해한다).
  function autoReason(reason) {
    var text = String(reason || "");
    return text.indexOf("auto: ") === 0 ? text.slice(6) : "";
  }

  function rowHtml(item) {
    var id = esc(item.id);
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
    // 링크는 앵커로 둔다(가운데 클릭·새 창 열기가 브라우저 기본 동작을 그대로 탄다).
    var link = url
      ? '<a class="btn btn-sm" href="' + esc(url) + '" target="_blank" rel="noopener" ' +
        'title="' + esc(url) + '" aria-label="소스 링크 열기">링크 열기</a>'
      : '<button class="btn btn-sm" type="button" disabled ' +
        'title="이 소스에는 열 주소가 없습니다" aria-label="소스 링크 열기">링크 열기</button>';
    return '<div class="trash-row" data-source-id="' + id + '">' +
      '<div class="trash-main">' +
      "<b>" + esc(headline(item)) + "</b>" +
      '<span class="trash-meta">' + esc(meta.join(" · ")) + "</span>" +
      folderLine(item) +
      "</div>" +
      '<div class="trash-actions">' +
      link +
      // 메인 앱은 DB 탭으로 전환해 그 소스로 이동한다. 이 문서에는 앱 셸이 없으므로
      // 부팅 딥링크(`./?source=<id>`)로 넘긴다 — app.js 가 그 쿼리를 읽어 DB 탭을 연다.
      '<a class="btn btn-sm" href="./?source=' + id + '" target="_blank" rel="noopener" ' +
      'title="DB 탭에서 이 소스를 찾아갑니다" aria-label="소스 DB 위치">DB 위치</a>' +
      '<button class="btn btn-sm" type="button" data-source-reveal="' + id + '" ' +
      'title="저장 폴더를 탐색기로 엽니다" aria-label="소스 폴더 열기">폴더 열기</button>' +
      '<button class="btn btn-sm" type="button" data-source-unconfirm="' + id + '" ' +
      'title="확인을 되돌려 확인 대상으로 돌려놓습니다" aria-label="확인완료 되돌리기">되돌리기</button>' +
      '<button class="btn btn-sm danger" type="button" data-source-archive="' + id + '" ' +
      'data-source-name="' + esc(headline(item)) + '" ' +
      'title="이 소스를 휴지통에 보관합니다(다운로드한 파일은 그대로 남습니다)" ' +
      'aria-label="소스를 휴지통에 보관">휴지통으로</button>' +
      "</div></div>";
  }

  function render(items) {
    var list = byId("confirmedList");
    var empty = byId("confirmedEmpty");
    if (!list) {
      return;
    }
    total = items.length;
    list.innerHTML = items.map(rowHtml).join("");
    if (empty) {
      empty.classList.toggle("hidden", Boolean(items.length));
    }
    paint();
  }

  // 확인 시각이 최근인 것이 위로 — 설정 카드가 '확인'을 누른 순서와 눈이 맞는다.
  function sortByConfirmed(items) {
    return items.slice().sort(function (left, right) {
      return String(right.confirmed_at || "").localeCompare(String(left.confirmed_at || ""));
    });
  }

  function load(message) {
    var refresh = byId("confirmedRefresh");
    notice = message || "";
    if (refresh) {
      refresh.disabled = true;
    }
    setStatus("불러오는 중…");
    window.API.getSources().then(function (sources) {
      var done = (sources || []).filter(function (item) {
        return item && item.confirmed_at &&
          (item.status === "ENDED" || item.status === "DELETED");
      });
      render(sortByConfirmed(done));
    }).catch(function (error) {
      // 오류일 때 "확인완료한 소스가 없습니다" 로 보이면 빈 목록과 구분되지 않는다.
      var list = byId("confirmedList");
      var empty = byId("confirmedEmpty");
      if (list) {
        list.innerHTML = "";
      }
      if (empty) {
        empty.classList.add("hidden");
      }
      total = 0;
      notice = error.message || "확인완료 목록을 불러오지 못했습니다.";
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

  function undoConfirm(button) {
    var sourceId = button.getAttribute("data-source-unconfirm");
    if (!sourceId) {
      return;
    }
    button.disabled = true;
    window.API.updateSource(sourceId, { confirmed: false }).then(function () {
      toast("확인 대상으로 되돌렸습니다.", "success");
      load("확인 대상으로 되돌렸습니다.");
    }).catch(function (error) {
      button.disabled = false;
      notice = error.message || "되돌리지 못했습니다.";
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
    // 탐색기 열기는 로컬(loopback) 전용이라 원격 기기에서는 서버가 403 을 준다.
    // index.html 처럼 RemoteMode 가 있으면 미리 막고, 없으면 서버 메시지를 그대로 띄운다.
    if (window.RemoteMode && window.RemoteMode.blockLocalOnly) {
      if (window.RemoteMode.blockLocalOnly()) {
        return;
      }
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

  function handleClick(event) {
    var target = event.target.closest("button");
    if (!target) {
      return;
    }
    if (target.getAttribute("data-source-reveal")) {
      reveal(target);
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

  function init() {
    var refresh = byId("confirmedRefresh");
    if (refresh) {
      refresh.addEventListener("click", function () {
        load("");
      });
    }
    var list = byId("confirmedList");
    if (list) {
      list.addEventListener("click", handleClick);
    }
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
