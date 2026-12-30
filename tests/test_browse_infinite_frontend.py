"""/browse 무한 스크롤(#brInfiniteSentinel + IntersectionObserver) 프런트엔드 계약 테스트.

Twitter 식 infinite scroll 계약을 고정한다:

1) #brInfiniteSentinel 이 #brStage 안에서 목록(#brList/#brCards) 뒤·«더 보기»(#brMoreBtn)
   앞에 있고, js/browse.js 가 loadMore() 를 #brMoreBtn 과 IntersectionObserver 가 공유한다.
2) 옵저버는 rootMargin 600px·threshold 0 이고, state.loaded · !state.busy ·
   items.length < total · 상세/라이트박스 닫힘 만 다음 페이지를 요청한다
   (offset = items.length). 빈 페이지가 반복되면(stalled) 자동 로딩을 멈춘다.
3) reset(load(true)) 은 items·offset 을 비우고 옵저버를 재연결하고, append(load(false)) 는
   renderAppend 로 새 행/카드만 붙인다(기존 노드·이미지는 유지, attachImages 는 새 카드에만).
4) IntersectionObserver 가 없는 브라우저는 #brMoreBtn 수동 버튼 폴백만 남는다.

서버를 기동하거나 DB에 접근하지 않는다. loadMore()/resetInfiniteObserver()/syncInfiniteUI()/
load() 는 Node VM에서 실제 코드를 실행하고, 문서·정적 계약은 소스에서 직접 검증한다.
"""

import json
import re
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


def test_sentinel_markup_inside_stage_before_more_button():
    """#brInfiniteSentinel 이 #brStage 안에서 목록 뒤에 있고 #brMoreBtn 앞에 있다."""
    html = _read("browse.html")
    assert 'id="brInfiniteSentinel"' in html
    stage_start = html.index('id="brStage"')
    sentinel_pos = html.index('id="brInfiniteSentinel"')
    cards_pos = html.index('id="brCards"')
    more_pos = html.index('id="brMoreBtn"')
    # #brStage 안에서, 목록 컨테이너(#brCards) 뒤 · «더 보기» 버튼 앞에 위치해야 한다.
    assert stage_start < cards_pos < sentinel_pos < more_pos
    # 처음에는 hidden (style.css 의 전역 .hidden 이 display:none !important 를 담당).
    sentinel_tag = html[sentinel_pos - 120 : sentinel_pos + 200]
    assert "hidden" in sentinel_tag
    assert 'aria-hidden="true"' in sentinel_tag


def test_infinite_scroll_static_contract():
    """browse.js 의 무한 스크롤 정적 계약: 공유 loadMore·옵저버 옵션·가드·append 렌더."""
    script = _read("js", "browse.js")
    assert "function loadMore()" in script
    assert "function resetInfiniteObserver()" in script
    assert "function syncInfiniteUI()" in script
    assert "function renderAppend(newItems)" in script
    # 옵저버 옵션: rootMargin 약 600px, threshold 0.
    assert "new window.IntersectionObserver" in script
    assert 'rootMargin: "600px 0px"' in script
    assert "threshold: 0" in script
    # loadMore 가 요청하는 조건과 offset = items.length.
    load_more = script[
        script.index("function loadMore()") : script.index("function syncInfiniteUI()")
    ]
    assert "state.loaded" in load_more
    assert "state.busy" in load_more
    assert "state.items.length >= state.total" in load_more
    assert "state.selected" in load_more
    assert "mediaLightboxOpen()" in load_more
    assert "state.offset = state.items.length;" in load_more
    assert "load(false)" in load_more
    # #brMoreBtn 클릭도 loadMore() 를 공유한다(폴백·수동 재시도).
    more_handler = script[
        script.index("function bindToolbar()") : script.index("function bindTagPanel()")
    ]
    assert "loadMore();" in more_handler
    # append 는 기존 노드에 beforeend 로만 붙이고 innerHTML 전체 교체를 쓰지 않는다.
    render_append = script[
        script.index("function renderAppend(newItems)") : script.index(
            "function bindLightboxResume()"
        )
    ]
    assert 'insertAdjacentHTML("beforeend"' in render_append
    assert "innerHTML" not in render_append
    # attachImages 는 #brCards 전체가 아니라 새 카드(children) 에만 호출한다.
    assert "window.API.attachImages(cards.children[i])" in render_append
    # reset(load(true)) 는 items·offset 을 비우고 옵저버를 재연결한다.
    load = script[script.index("function load(reset)") : script.index("function loadSites()")]
    reset_branch = load[load.index("if (reset) {") : load.index("var seq = ++state.loadSeq;")]
    assert "state.offset = 0;" in reset_branch
    assert "state.items = [];" in reset_branch
    assert "resetInfiniteObserver();" in reset_branch
    # append 분기는 renderAppend 를 쓰고, reset 분기는 render() 를 쓴다.
    assert "renderAppend(items);" in load
    assert re.search(r"if \(reset\) \{\s*render\(\);", load)
    # 빈 append(stalled) 시 자동 로딩 정지 표시가 있다.
    assert "state.stalled = !reset && items.length === 0;" in load
    # 센서·버튼 종료 숨김은 syncInfiniteUI 가 담당한다.
    sync = script[
        script.index("function syncInfiniteUI()") : script.index("function resetInfiniteObserver()")
    ]
    assert 'byId("brInfiniteSentinel")' in sync
    assert 'byId("brMoreBtn")' in sync
    assert "state.stalled" in sync


def test_load_more_and_observer_execute_in_node():
    """loadMore·resetInfiniteObserver·syncInfiniteUI 계약을 Node VM에서 실제 코드로 검증."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the infinite-scroll contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = ("loadMore", "resetInfiniteObserver", "syncInfiniteUI")
    functions = "\n".join(_extract_function(source, name) for name in names)
    # infiniteObserver 는 모듈 최상위 var 이다. 추출 코드 앞에 선언을 붙여 주입한다.
    functions = "var infiniteObserver = null;\n" + functions

    harness = r"""
const vm = require("vm");

function makeEl(id) {
  const classes = new Set();
  return {
    id: id,
    classList: {
      toggle: function (cls, force) {
        if (force === undefined) {
          if (classes.has(cls)) classes.delete(cls); else classes.add(cls);
        } else if (force) {
          classes.add(cls);
        } else {
          classes.delete(cls);
        }
      },
      contains: function (cls) { return classes.has(cls); }
    }
  };
}

const els = {
  brInfiniteSentinel: makeEl("brInfiniteSentinel"),
  brMoreBtn: makeEl("brMoreBtn")
};
els.brInfiniteSentinel.classList.toggle("hidden", true);
els.brMoreBtn.classList.toggle("hidden", true);

function FakeIntersectionObserver(callback, options) {
  this.callback = callback;
  this.options = options;
  this.observed = [];
  this.disconnected = false;
  FakeIntersectionObserver.instances.push(this);
}
FakeIntersectionObserver.prototype.observe = function (el) { this.observed.push(el); };
FakeIntersectionObserver.prototype.disconnect = function () { this.disconnected = true; };
FakeIntersectionObserver.instances = [];

const state = {
  loaded: true,
  busy: false,
  items: [{ post_id: "1" }, { post_id: "2" }],
  total: 5,
  offset: 0,
  stalled: false,
  selected: null
};

const loadCalls = [];
let lightboxOpen = false;

const sandbox = {
  state: state,
  byId: function (id) { return els[id] || null; },
  window: {
    Promise: Promise,
    IntersectionObserver: FakeIntersectionObserver
  },
  mediaLightboxOpen: function () { return lightboxOpen; },
  load: function (reset) {
    loadCalls.push({ reset: reset, offset: state.offset });
    return Promise.resolve();
  }
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

function fire(io, intersecting) {
  io.callback([{ isIntersecting: intersecting }]);
}

// --- 1) 옵저버 생성: rootMargin 600px·threshold 0, 센서를 observe ---
sandbox.resetInfiniteObserver();
if (FakeIntersectionObserver.instances.length !== 1) throw new Error("observer was not created");
const io = FakeIntersectionObserver.instances[0];
if (io.options.rootMargin !== "600px 0px") throw new Error("rootMargin mismatch: " + io.options.rootMargin);
if (io.options.threshold !== 0) throw new Error("threshold mismatch: " + io.options.threshold);
if (io.observed.length !== 1 || io.observed[0] !== els.brInfiniteSentinel) {
  throw new Error("sentinel was not observed");
}

// --- 2) 교차 1회 = 요청 1회, offset = items.length, append(load(false)) ---
fire(io, true);
if (loadCalls.length !== 1) throw new Error("one intersection must request one page, got " + loadCalls.length);
if (loadCalls[0].reset !== false) throw new Error("observer must request append (load(false))");
if (loadCalls[0].offset !== 2) throw new Error("offset must equal items.length, got " + loadCalls[0].offset);

// --- 3) busy 가드: busy 중 교차는 요청하지 않는다 ---
state.busy = true;
fire(io, true);
if (loadCalls.length !== 1) throw new Error("busy guard failed");
state.busy = false;

// --- 4) loaded 아님 / 목록 끝 / 상세 열림 / 라이트박스 열림 → 요청 없음 ---
state.loaded = false;
fire(io, true);
if (loadCalls.length !== 1) throw new Error("loaded guard failed");
state.loaded = true;
state.items = [{}, {}, {}, {}, {}]; // items.length >= total
fire(io, true);
if (loadCalls.length !== 1) throw new Error("end-of-list guard failed");
state.items = [{ post_id: "1" }, { post_id: "2" }];
state.selected = { sourceId: 1, postId: "a" }; // 상세 드로어 열림
fire(io, true);
if (loadCalls.length !== 1) throw new Error("detail-open guard failed");
state.selected = null;
lightboxOpen = true; // 라이트박스 열림
fire(io, true);
if (loadCalls.length !== 1) throw new Error("lightbox-open guard failed");
lightboxOpen = false;

// --- 5) 교차 아님(isIntersecting=false) 은 무시 ---
fire(io, false);
if (loadCalls.length !== 1) throw new Error("non-intersecting entry must be ignored");

// --- 6) stalled(빈 페이지 반복) 는 자동 로딩 정지 ---
state.stalled = true;
fire(io, true);
if (loadCalls.length !== 1) throw new Error("stalled must stop automatic loading");
state.stalled = false;

// --- 7) 재연결: 이전 옵저버는 disconnect, 새 옵저버 생성 ---
sandbox.resetInfiniteObserver();
if (!io.disconnected) throw new Error("old observer must be disconnected on reconnect");
if (FakeIntersectionObserver.instances.length !== 2) throw new Error("reconnect must create a new observer");

// --- 8) syncInfiniteUI: 목록 끝에서 센서·버튼 숨김, stalled 는 센서만 숨김 ---
state.items = [{}, {}, {}, {}, {}];
state.total = 5;
sandbox.syncInfiniteUI();
if (!els.brInfiniteSentinel.classList.contains("hidden")) throw new Error("sentinel must hide at end of list");
if (!els.brMoreBtn.classList.contains("hidden")) throw new Error("more button must hide at end of list");
state.items = [{ post_id: "1" }, { post_id: "2" }];
sandbox.syncInfiniteUI();
if (els.brInfiniteSentinel.classList.contains("hidden")) throw new Error("sentinel must show while more pages exist");
if (els.brMoreBtn.classList.contains("hidden")) throw new Error("more button must show while more pages exist");
state.stalled = true;
sandbox.syncInfiniteUI();
if (!els.brInfiniteSentinel.classList.contains("hidden")) throw new Error("stalled must hide the sentinel");
if (els.brMoreBtn.classList.contains("hidden")) throw new Error("stalled must keep the manual retry button");
state.stalled = false;

// --- 9) 폴백: IntersectionObserver 가 없으면 예외 없이 건너뛰고 loadMore 는 그대로 동작 ---
sandbox.window.IntersectionObserver = undefined;
sandbox.resetInfiniteObserver(); // throw 하면 안 된다
if (FakeIntersectionObserver.instances.length !== 2) throw new Error("no observer may be created without IntersectionObserver");
sandbox.loadMore();
if (loadCalls.length !== 2) throw new Error("loadMore (manual button fallback) must still request the next page");
if (loadCalls[1].offset !== 2) throw new Error("fallback offset must equal items.length");

console.log("All infinite-scroll contract checks passed");
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_load_append_vs_reset_rendering_execute_in_node():
    """load() 의 append 는 renderAppend(새 항목만)·reset 은 render() 전체를 호출한다."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the load() append/reset harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    load = _extract_function(source, "load")
    page_match = re.search(r"var PAGE = (\d+);", source)
    assert page_match, "PAGE declaration not found in browse.js"
    page_value = page_match.group(1)

    harness = r"""
const vm = require("vm");

const state = {
  busy: false,
  loadSeq: 0,
  pending: null,
  offset: 0,
  items: [{ source_id: 1, post_id: "1" }],
  total: 3,
  sources: [],
  site: "dcinside",
  sourceId: "",
  query: "",
  tag: "",
  sort: "latest",
  layout: "board",
  loaded: true,
  stalled: false
};

const apiCalls = [];
const resolvers = [];
let renderCalls = 0;
const appendCalls = [];

const sandbox = {
  PAGE: PAGE_VALUE_PLACEHOLDER,
  state: state,
  byId: function () { return null; },
  window: {
    Promise: Promise,
    API: {
      getBrowsePosts: function (options) {
        apiCalls.push(options);
        return new Promise(function (resolve, reject) {
          resolvers.push({ resolve: resolve, reject: reject });
        });
      }
    }
  },
  setListLoading: function () {},
  setListButtonsDisabled: function () {},
  resetInfiniteObserver: function () {},
  renderSourceOptions: function () {},
  syncShell: function () {},
  render: function () { renderCalls += 1; },
  renderAppend: function (items) { appendCalls.push(items); },
  toast: function () {}
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

function tick() {
  return new Promise(function (resolve) { setTimeout(resolve, 0); });
}

(async function () {
  // --- 1) append(load(false)): offset=items.length, renderAppend 에 새 항목만 ---
  state.offset = 1; // loadMore() 가 items.length 로 설정하는 값
  const p1 = sandbox.load(false);
  await tick();
  if (apiCalls.length !== 1) throw new Error("expected one API request");
  if (apiCalls[0].offset !== 1) throw new Error("append must request offset=items.length, got " + apiCalls[0].offset);
  resolvers[0].resolve({
    items: [{ source_id: 1, post_id: "2" }, { source_id: 1, post_id: "3" }],
    total: 3,
    sources: []
  });
  await p1;
  await tick();
  await tick();
  if (appendCalls.length !== 1) throw new Error("append must call renderAppend once");
  if (appendCalls[0].length !== 2) {
    throw new Error("renderAppend must receive only the new items, got " + appendCalls[0].length);
  }
  if (renderCalls !== 0) throw new Error("append must not re-render the whole list");
  if (state.items.length !== 3) throw new Error("items must be old.concat(new)");
  if (state.stalled !== false) throw new Error("non-empty append must clear stalled");

  // --- 2) reset(load(true)): offset 0·items 비움, render() 전체 렌더 ---
  const p2 = sandbox.load(true);
  await tick();
  if (apiCalls[1].offset !== 0) throw new Error("reset must request offset 0");
  if (state.items.length !== 0) throw new Error("reset must clear items at start");
  resolvers[1].resolve({ items: [{ source_id: 1, post_id: "9" }], total: 5, sources: [] });
  await p2;
  await tick();
  await tick();
  if (renderCalls !== 1) throw new Error("reset must call render() once");
  if (appendCalls.length !== 1) throw new Error("reset must not call renderAppend");
  if (state.items.length !== 1 || state.items[0].post_id !== "9") {
    throw new Error("reset must replace items");
  }
  if (state.offset !== 0) throw new Error("reset must keep offset 0");

  // --- 3) 빈 append → stalled (자동 로딩 정지 신호) ---
  state.offset = 1; // items.length
  const p3 = sandbox.load(false);
  await tick();
  resolvers[2].resolve({ items: [], total: 5, sources: [] });
  await p3;
  await tick();
  await tick();
  if (state.stalled !== true) throw new Error("empty append must set stalled");
  if (appendCalls.length !== 2 || appendCalls[1].length !== 0) {
    throw new Error("empty append must still go through renderAppend with the empty page");
  }
  if (state.items.length !== 1) throw new Error("empty append must not change items");

  console.log("All load() append/reset checks passed");
})().catch(function (error) {
  console.error(error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(load))
    harness = harness.replace("PAGE_VALUE_PLACEHOLDER", page_value)
    result = subprocess.run(
        [node, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
