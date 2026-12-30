"""/browse 상세 내비게이션의 Back/Forward 친화 해시(#/post/<sourceId>/<postId>) 계약 테스트.

History 계약을 고정한다:

1) 상세 해시는 네임스페이스 #/post/<sourceId>/<postId> 만 쓰고, 페어링 해시(#t=…) 등
   다른 해시는 읽히지도, 쓰이지도 않는다.
2) 목록에서 상세를 열면 history.state 에 brBrowseDetail 마커를 단 entry 를 하나 push 하고,
   상세 안의 이전/다음(stepDetail) 은 현재 detail entry 를 replaceState 로 교체한다.
3) X·Esc·episode «목록으로» 는 requestCloseDetail(): 현재 entry 가 browse-detail entry 이면
   history.back() 으로 목록으로 돌아가고, deep link entry(마커 없음) 이면 페이지를 떠나지
   않고 상세만 닫고 해시를 replaceState 로 지운다.
4) popstate/hashchange 는 push 없이 URL 상세 상태를 적용한다(Back 은 상세를 먼저 닫고,
   Forward 는 다시 연다). 목록 items·필터·offset·스크롤은 그대로 유지한다.
5) 초기 로드는 detail deep link 를 열고 목록은 백그라운드로 로드한다. 잘못된 ID 는
   페이지를 깨지 않는다.
6) Esc 는 라이트박스를 먼저 닫고, 그다음 상세를 닫는다.

서버를 기동하거나 DB에 접근하지 않는다. 해시·history 조정 함수는 Node VM에서 실제 코드를
실행하고(가짜 window.history/location), 정적 계약은 소스에서 직접 검증한다.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
BROWSE_JS = FRONTEND / "js" / "browse.js"


def _read(*parts: str) -> str:
    return (FRONTEND / Path(*parts)).read_text(encoding="utf-8")


def _extract_function(source: str, name: str) -> str:
    """Extract one top-level function for the small Node VM contract harness."""
    start = source.index("function " + name + "(")
    opening = source.index("{", start)
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError("function body is not closed: " + name)


def test_detail_hash_namespaced_and_pairing_hash_untouched():
    """#/post/ 네임스페이스만 사용하고 #t= 페어링 해시는 browse.js 에서 건드리지 않는다."""
    script = _read("js", "browse.js")
    assert '"#/post/"' in script
    assert "function detailHash(sourceId, postId)" in script
    assert "function parseDetailHash(hash)" in script
    # 페어링 해시(#t=…) 를 browse.js 가 읽거나 쓰지 않는다(api.js 가 pair.html 로 보낸다).
    assert "#t=" not in script
    # history.state 마커와 push/replace/back 이 연결되어 있다.
    assert "brBrowseDetail" in script
    assert "window.history.pushState" in script
    assert "window.history.replaceState" in script
    assert "window.history.back()" in script
    # popstate·hashchange 둘 다 URL 적용에 연결된다.
    assert '"popstate"' in script
    assert '"hashchange"' in script


def test_close_and_keyboard_routing_static():
    """X· episod «목록으로»·Esc 가 requestCloseDetail() 을 쓰고, Esc 는 라이트박스 우선."""
    script = _read("js", "browse.js")

    # detail 바의 닫기(X)·episode «목록으로» 버튼이 requestCloseDetail() 을 호출한다.
    bind_detail = script[
        script.index("function bindDetail()") : script.index("function mediaLightboxOpen()")
    ]
    assert bind_detail.count("requestCloseDetail();") == 2
    assert "closeDetail();" not in bind_detail

    # Esc: 라이트박스가 열려 있으면 넘기고(db.js 가 닫음), 아니면 requestCloseDetail().
    bind_keys = script[
        script.index("function bindKeys()") : script.index("function init()")
    ]
    escape = bind_keys[bind_keys.index('event.key === "Escape"') :]
    assert "lightboxOpen" in escape
    assert escape.index("lightboxOpen") < escape.index("requestCloseDetail();")
    assert "!state.selected || lightboxOpen" in escape

    # 필터·사이트·정렬 변경은 history.back() 없이 detailed 를 닫고 해시를 정리한다.
    assert "function closeDetailAndClearHash()" in script
    for marker in (
        "function applyTagFilter(tag)",
        "function clearTagFilter()",
        "function selectSite(site)",
        "function bindToolbar()",
    ):
        assert marker in script
    assert script.count("closeDetailAndClearHash();") >= 5


def test_search_change_closes_detail_before_reload_execute_in_node():
    """검색 input 변경이 closeDetailAndClearHash() → load(true) 순서로 상세를 닫는다.

    bindToolbar() 을 Node VM에서 실제 코드로 실행하고, 디바운스 setTimeout 을 즉시
    실행하는 가짜로 대체해 검색·소스·정렬 변경의 닫기/리로드 순서를 검증한다.
    """
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the search-change routing harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    bind_toolbar = _extract_function(source, "bindToolbar")

    harness = r"""
const vm = require("vm");

function makeEl(id) {
  const listeners = {};
  return {
    id: id,
    value: "",
    listeners: listeners,
    addEventListener: function (name, fn) { listeners[name] = fn; }
  };
}

const els = {
  brSourceSelect: makeEl("brSourceSelect"),
  brSortSelect: makeEl("brSortSelect"),
  brSearchInput: makeEl("brSearchInput"),
  brRefreshBtn: makeEl("brRefreshBtn"),
  brMoreBtn: makeEl("brMoreBtn"),
  brToolbarExtra: makeEl("brToolbarExtra")
};

const calls = [];
const sandbox = {
  state: { timer: null, query: "" },
  byId: function (id) { return els[id] || null; },
  window: {
    // 디바운스 setTimeout 을 즉시 실행해 순서를 동기적으로 검증한다.
    setTimeout: function (fn) { fn(); return 1; },
    clearTimeout: function () {}
  },
  closeDetailAndClearHash: function () { calls.push("closeDetailAndClearHash"); },
  load: function (reset) { calls.push("load:" + reset); },
  loadMore: function () {}
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

sandbox.bindToolbar();

// --- 검색 input: closeDetailAndClearHash() 가 load(true) 보다 먼저 ---
els.brSearchInput.value = "테스트";
els.brSearchInput.listeners.input();
if (calls.join(",") !== "closeDetailAndClearHash,load:true") {
  throw new Error("search change must close the detail before load(true): " + calls.join(","));
}
if (sandbox.state.query !== "테스트") throw new Error("query must be updated before reload");

// --- 소스·정렬 변경도 같은 순서(회귀 방지) ---
calls.length = 0;
els.brSourceSelect.value = "42";
els.brSourceSelect.listeners.change();
if (calls.join(",") !== "closeDetailAndClearHash,load:true") {
  throw new Error("source change must close the detail before load(true): " + calls.join(","));
}
calls.length = 0;
els.brSortSelect.value = "views";
els.brSortSelect.listeners.change();
if (calls.join(",") !== "closeDetailAndClearHash,load:true") {
  throw new Error("sort change must close the detail before load(true): " + calls.join(","));
}

console.log("All search-change routing checks passed");
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(bind_toolbar))
    result = subprocess.run(
        [node, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_history_coordination_execute_in_node():
    """push on open·replace on prev/next·close via back·popstate apply·deep-link close."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the browse-history contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "esc",
        "detailHash",
        "parseDetailHash",
        "historySignature",
        "markHistorySignature",
        "openDetail",
        "isCurrentDetailRequest",
        "closeDetail",
        "requestCloseDetail",
        "closeDetailAndClearHash",
        "applyUrlDetail",
        "bindHistory",
        "stepDetail",
        "handleRowActivate",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    # lastHistorySig 는 모듈 최상위 var 이다. 추출 코드 앞에 선언을 붙여 주입한다.
    functions = "var lastHistorySig = '';\n" + functions

    harness = r"""
const vm = require("vm");

const historyLog = [];
const apiCalls = [];
const windowListeners = {};
let historyState = null;
const location = { hash: "", pathname: "/browse", search: "" };

function setHashFromUrl(url) {
  const i = String(url).indexOf("#");
  location.hash = i >= 0 ? String(url).slice(i) : "";
}

function makeEl(id) {
  const classes = new Set();
  return {
    id: id,
    innerHTML: "",
    classList: {
      add: function (c) { classes.add(c); },
      remove: function (c) { classes.delete(c); },
      toggle: function (c, force) { if (force) classes.add(c); else classes.delete(c); },
      contains: function (c) { return classes.has(c); }
    },
    setAttribute: function () {},
    getAttribute: function () { return null; }
  };
}

const els = { brDetail: makeEl("brDetail"), brWorkspace: makeEl("brWorkspace") };

const sandbox = {
  window: {
    location: location,
    history: {
      get state() { return historyState; },
      pushState: function (s, title, url) {
        historyLog.push(["push", s, url]);
        historyState = s;
        setHashFromUrl(url);
      },
      replaceState: function (s, title, url) {
        historyLog.push(["replace", s, url]);
        historyState = s;
        setHashFromUrl(url);
      },
      back: function () { historyLog.push(["back"]); }
    },
    API: {
      getBrowsePost: function (sourceId, postId) {
        apiCalls.push([String(sourceId), String(postId)]);
        return Promise.resolve({
          source_id: sourceId, post_id: postId, layout: "board", media: [], comments: []
        });
      }
    },
    Promise: Promise,
    addEventListener: function (name, fn) { windowListeners[name] = fn; }
  },
  document: { body: { classList: { add: function () {}, remove: function () {} } } },
  state: {
    detailSeq: 0,
    selected: null,
    detail: null,
    nav: { prev: null, next: null },
    items: []
  },
  byId: function (id) { return els[id] || null; },
  isDrawer: function () { return false; },
  markSelected: function () {},
  renderDetail: function () {},
  resetInfiniteObserver: function () {}
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

function countOp(op) {
  return historyLog.filter(function (e) { return e[0] === op; }).length;
}

// --- 1) parseDetailHash: #/post/ 네임스페이스만 인식, 페어링·다른 해시는 무시 ---
const parsed = sandbox.parseDetailHash("#/post/1/2");
if (!parsed || parsed.sourceId !== "1" || parsed.postId !== "2") {
  throw new Error("parseDetailHash mismatch: " + JSON.stringify(parsed));
}
if (sandbox.parseDetailHash("#t=abc") !== null) throw new Error("pairing hash must be ignored");
if (sandbox.parseDetailHash("#/post/1") !== null) throw new Error("incomplete hash must be ignored");
if (sandbox.parseDetailHash("#/post/a/b/c") !== null) throw new Error("extra segment must be ignored");
if (sandbox.parseDetailHash("") !== null) throw new Error("empty hash must be ignored");
if (sandbox.parseDetailHash("#/post/%EC%9D%B4/2").sourceId !== "이") {
  throw new Error("encoded sourceId must be decoded");
}

// --- 2) 목록에서 상세 열기: 마커를 단 entry 를 정확히 하나 push ---
const row = {
  getAttribute: function (name) {
    return name === "data-source-id" ? "1" : "a";
  }
};
sandbox.handleRowActivate({ target: { closest: function () { return row; } } });
if (countOp("push") !== 1) throw new Error("list click must push exactly one entry");
const push = historyLog.filter(function (e) { return e[0] === "push"; })[0];
if (!push[1] || push[1].brBrowseDetail !== true) throw new Error("push must carry the marker");
if (push[2] !== "#/post/1/a") throw new Error("push hash mismatch: " + push[2]);
if (location.hash !== "#/post/1/a") throw new Error("location hash must follow the push");
if (apiCalls.length !== 1 || apiCalls[0][0] !== "1" || apiCalls[0][1] !== "a") {
  throw new Error("detail fetch mismatch: " + JSON.stringify(apiCalls));
}
if (!sandbox.state.selected || sandbox.state.selected.postId !== "a") {
  throw new Error("detail must be selected");
}

// --- 3) 상세 안의 다음: 현재 detail entry 를 replace (push 없이) ---
sandbox.state.nav = { prev: null, next: { sourceId: 1, postId: "b" } };
sandbox.stepDetail(1);
if (countOp("replace") !== 1) throw new Error("prev/next must replaceState once");
if (countOp("push") !== 1) throw new Error("prev/next must not push a new entry");
if (location.hash !== "#/post/1/b") throw new Error("replace hash mismatch: " + location.hash);

// --- 4) X 닫기: 현재 entry 가 browse-detail entry 이면 history.back() ---
sandbox.requestCloseDetail();
if (countOp("back") !== 1) throw new Error("close must call history.back() for a marker entry");
// popstate 가 올 때까지 상세는 직접 닫히지 않는다(Back 이 상세를 먼저 닫는다).
if (sandbox.state.selected === null) throw new Error("close must be applied by popstate");

// --- 5) popstate(Back): 해시가 목록으로 → 상세를 닫는다(push 없이) ---
historyState = null;
location.hash = "";
sandbox.applyUrlDetail();
if (sandbox.state.selected !== null) throw new Error("Back must close the detail first");
if (countOp("push") !== 1) throw new Error("popstate apply must not push");

// --- 6) popstate(Forward): detail 해시 → 상세를 다시 연다(push 없이) ---
historyState = { brBrowseDetail: true };
location.hash = "#/post/1/b";
sandbox.applyUrlDetail();
if (!sandbox.state.selected || sandbox.state.selected.postId !== "b") {
  throw new Error("Forward must reopen the detail");
}
if (countOp("push") !== 1) throw new Error("Forward apply must not push");

// --- 7) popstate·hashchange 중복 이벤트는 한 번만 적용 ---
const apiBefore = apiCalls.length;
sandbox.applyUrlDetail();
if (apiCalls.length !== apiBefore) throw new Error("duplicate events must apply only once");

// --- 8) deep link 닫기: 마커가 없는 entry → 페이지를 떠나지 않고 닫고 해시 replace ---
historyState = null;
location.hash = "#/post/9/z";
sandbox.state.selected = { sourceId: 9, postId: "z" };
const backsBefore = countOp("back");
sandbox.requestCloseDetail();
if (countOp("back") !== backsBefore) throw new Error("deep-link close must not history.back()");
if (sandbox.state.selected !== null) throw new Error("deep-link close must close the detail");
const lastReplace = historyLog[historyLog.length - 1];
if (lastReplace[0] !== "replace" || lastReplace[2] !== "/browse") {
  throw new Error("deep-link close must replaceState the hash away: " + JSON.stringify(lastReplace));
}
if (location.hash !== "") throw new Error("hash must be stripped without leaving the page");

// --- 9) 필터 변경: history.back() 없이 닫고 해시만 정리 ---
historyState = { brBrowseDetail: true };
location.hash = "#/post/3/c";
sandbox.state.selected = { sourceId: 3, postId: "c" };
sandbox.closeDetailAndClearHash();
if (sandbox.state.selected !== null) throw new Error("filter change must close the detail");
if (countOp("back") !== backsBefore) throw new Error("filter change must not history.back()");
const filterReplace = historyLog[historyLog.length - 1];
if (filterReplace[0] !== "replace" || filterReplace[2] !== "/browse") {
  throw new Error("filter change must strip the detail hash: " + JSON.stringify(filterReplace));
}

// --- 10) 초기 deep link: 상세를 열고 push 하지 않는다(목록은 별도 로드) ---
historyLog.length = 0;
apiCalls.length = 0;
historyState = null;
location.hash = "#/post/7/q";
sandbox.applyUrlDetail();
if (apiCalls.length !== 1 || apiCalls[0][0] !== "7" || apiCalls[0][1] !== "q") {
  throw new Error("deep link must open the detail: " + JSON.stringify(apiCalls));
}
if (countOp("push") !== 0) throw new Error("deep-link apply must not push");
if (!sandbox.state.selected || sandbox.state.selected.postId !== "q") {
  throw new Error("deep link must select the detail");
}

// --- 11) bindHistory: popstate·hashchange 둘 다 applyUrlDetail 에 연결 ---
sandbox.bindHistory();
if (typeof windowListeners.popstate !== "function") throw new Error("popstate must be bound");
if (typeof windowListeners.hashchange !== "function") throw new Error("hashchange must be bound");
historyState = null;
location.hash = "#/post/5/e";
windowListeners.popstate();
if (!sandbox.state.selected || sandbox.state.selected.postId !== "e") {
  throw new Error("popstate handler must apply the URL detail state");
}

// --- 12) 이미 상세가 열린 상태에서 다른 행 클릭 → push 가 아니라 replace ---
historyLog.length = 0;
sandbox.state.selected = { sourceId: 1, postId: "a" }; // 상세가 열려 있는 상태
const row2 = {
  getAttribute: function (name) {
    return name === "data-source-id" ? "2" : "c";
  }
};
sandbox.handleRowActivate({ target: { closest: function () { return row2; } } });
if (countOp("push") !== 0) {
  throw new Error("clicking another row while a detail is open must not push a new entry");
}
if (countOp("replace") !== 1) {
  throw new Error("clicking another row while a detail is open must replace the detail entry");
}
if (location.hash !== "#/post/2/c") throw new Error("replace hash mismatch: " + location.hash);

// --- 13) 상세가 닫힌 상태에서 행 클릭 → push ---
historyLog.length = 0;
sandbox.state.selected = null;
sandbox.handleRowActivate({ target: { closest: function () { return row2; } } });
if (countOp("push") !== 1) throw new Error("clicking a row with no detail open must push");
if (countOp("replace") !== 0) throw new Error("clicking a row with no detail open must not replace");

// --- 14) 직접 deep link entry 에서 replace 로 이동한 뒤 닫기: back() 없이 닫고 해시 제거 ---
// (회귀: replace 가 deep link entry 에 brBrowseDetail 마커를 씌우면 requestCloseDetail()
//  이 history.back() 을 타게 된다. state 를 그대로 유지해야 한다.)
historyLog.length = 0;
apiCalls.length = 0;
historyState = null;
location.hash = "#/post/7/q";
sandbox.state.selected = null;
sandbox.applyUrlDetail(); // deep link 를 연다(push 없이, entry state 는 null 유지)
if (!sandbox.state.selected || sandbox.state.selected.postId !== "q") {
  throw new Error("deep link must open the detail");
}
if (countOp("push") !== 0) throw new Error("deep-link apply must not push");
if (historyState !== null) throw new Error("deep-link entry must keep history.state null");

// deep link entry 에서 다른 상세로 replace 모드 이동(stepDetail)
sandbox.state.nav = { prev: null, next: { sourceId: 7, postId: "r" } };
sandbox.stepDetail(1);
if (countOp("replace") !== 1) throw new Error("stepDetail must replaceState once");
if (countOp("push") !== 0) throw new Error("stepDetail must not push");
if (location.hash !== "#/post/7/r") throw new Error("replace hash mismatch: " + location.hash);
// deep link entry 는 마커 없이(null) 유지되어야 한다.
if (historyState !== null) {
  throw new Error("replace on a deep-link entry must keep history.state null, got "
    + JSON.stringify(historyState));
}

// 닫기: back() 없이 상세를 닫고 해시를 strip 해야 한다.
sandbox.requestCloseDetail();
if (countOp("back") !== 0) {
  throw new Error("deep-link entry close must not history.back(): " + JSON.stringify(historyLog));
}
if (sandbox.state.selected !== null) throw new Error("detail must close");
const stripped = historyLog[historyLog.length - 1];
if (stripped[0] !== "replace" || stripped[2] !== "/browse") {
  throw new Error("deep-link close must strip the hash via replaceState: " + JSON.stringify(stripped));
}
if (location.hash !== "") throw new Error("hash must be stripped");

// --- 15) 목록에서 열린 entry(마커 있음) 의 replace 는 마커를 유지하고 back() 으로 닫는다 ---
historyLog.length = 0;
historyState = null;
location.hash = "";
sandbox.state.selected = null;
const row3 = {
  getAttribute: function (name) {
    return name === "data-source-id" ? "3" : "m";
  }
};
sandbox.handleRowActivate({ target: { closest: function () { return row3; } } }); // push + 마커
if (countOp("push") !== 1) throw new Error("list click must push");
if (!historyState || historyState.brBrowseDetail !== true) {
  throw new Error("list-opened entry must carry the marker");
}
sandbox.state.nav = { prev: null, next: { sourceId: 3, postId: "n" } };
sandbox.stepDetail(1); // replace — 마커 유지
if (countOp("replace") !== 1) throw new Error("stepDetail must replaceState once");
if (!historyState || historyState.brBrowseDetail !== true) {
  throw new Error("replace on a list-opened entry must keep the marker");
}
sandbox.requestCloseDetail();
if (countOp("back") !== 1) {
  throw new Error("list-opened entry close must history.back(): " + JSON.stringify(historyLog));
}

console.log("All browse-history contract checks passed");
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
