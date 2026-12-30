"""/browse 목록 로딩 인디케이터(#brLoading) 프런트엔드 계약 테스트.

load(reset) 이 #brLoading 을 표시/숨기고, #brStage 에 aria-busy 를 설정하며,
#brRefreshBtn·#brMoreBtn 을 busy 동안 disabled 하는 계약을 고정한다.

서버를 기동하거나 DB에 접근하지 않는다. load()/setListLoading()/setListButtonsDisabled()
는 Node VM에서 실제 코드를 실행하고, 문서·CSS 계약은 소스에서 직접 검증한다.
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


def test_br_loading_markup_in_browse_html():
    """#brLoading 이 #brStage 안에 목록보다 전에 있고 role=status·aria-live를 갖는다."""
    html = _read("browse.html")
    assert 'id="brLoading"' in html
    # #brStage 안에 있고 #brList 보다前に 위치해야 한다.
    stage_start = html.index('id="brStage"')
    loading_pos = html.index('id="brLoading"')
    list_pos = html.index('id="brList"')
    assert stage_start < loading_pos < list_pos
    # role="status" + aria-live="polite"
    loading_tag = html[loading_pos - 200 : loading_pos + 400]
    assert 'role="status"' in loading_tag
    assert 'aria-live="polite"' in loading_tag
    # 스피너 span 과 텍스트가 있다.
    assert "br-spinner" in loading_tag
    assert "br-loading-text" in loading_tag
    # 처음에는 hidden 이다.
    assert "br-loading hidden" in loading_tag or 'class="br-loading hidden"' in loading_tag


def test_br_loading_css_contract():
    """browse.css 에 .br-loading·.br-spinner·@keyframes·reduced-motion 폴백이 있다."""
    css = _read("css", "browse.css")
    assert ".br-loading" in css
    assert ".br-loading.hidden" in css
    assert ".br-spinner" in css
    assert "@keyframes br-spin" in css
    assert "prefers-reduced-motion" in css
    # Existing theme variables are used (no hardcoded colors except fallbacks).
    assert "var(--accent" in css
    assert "var(--muted" in css
    assert "var(--panel" in css


def test_list_loading_functions_exist_in_browse_js():
    """setListLoading·setListButtonsDisabled 와 aria-busy 처리가 browse.js 에 있다."""
    script = _read("js", "browse.js")
    assert "function setListLoading(visible, isMore)" in script
    assert "function setListButtonsDisabled(disabled)" in script
    assert 'stage.setAttribute("aria-busy", "true")' in script
    assert 'stage.removeAttribute("aria-busy")' in script
    assert '"다음 목록을 불러오는 중…"' in script
    assert '"목록을 불러오는 중…"' in script
    # load() 가 두 헬퍼를 호출한다.
    load = script[script.index("function load(reset)") : script.index("function loadSites()")]
    assert "setListLoading(true, !reset)" in load
    assert "setListButtonsDisabled(true)" in load
    assert "setListLoading(false, false)" in load
    assert "setListButtonsDisabled(false)" in load


def test_version_tokens_match_shell_cache():
    """Independent page asset tokens stay in sync with the shell cache."""
    html = _read("browse.html")
    assert "js/browse.js?v=16" in html
    assert "css/browse.css?v=13" in html
    worker = _read("sw.js")
    assert 'var SHELL_CACHE = "lafhvst-shell-v140";' in worker


def test_list_loading_state_contract_execute_in_node():
    """load() 의 show/hide·pending·more disabled 계약을 Node VM에서 실제 코드로 검증."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the list-loading contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = ("setListLoading", "setListButtonsDisabled", "load")
    functions = "\n".join(_extract_function(source, name) for name in names)
    # load() 는 PAGE 상수를 참조한다. 소스에서 추출해 sandbox 에 주입한다.
    import re as _re
    page_match = _re.search(r"var PAGE = (\d+);", source)
    assert page_match, "PAGE declaration not found in browse.js"
    page_value = page_match.group(1)

    harness = r"""
const vm = require("vm");
// FUNCTIONS_PLACEHOLDER 는 아래에서 실제 함수 코드로 치환된다.

// --- 가짜 DOM 엘리먼트 ---
function makeEl(id) {
  const classes = new Set();
  const attrs = {};
  const el = {
    id: id,
    disabled: false,
    _textEl: { textContent: "" },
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
    },
    setAttribute: function (name, value) { attrs[name] = String(value); },
    removeAttribute: function (name) { delete attrs[name]; },
    getAttribute: function (name) { return attrs[name]; },
    querySelector: function (sel) {
      if (sel === ".br-loading-text") return el._textEl;
      return null;
    }
  };
  return el;
}

const els = {
  brLoading: makeEl("brLoading"),
  brStage: makeEl("brStage"),
  brRefreshBtn: makeEl("brRefreshBtn"),
  brMoreBtn: makeEl("brMoreBtn")
};
// #brLoading 은 처음에 hidden 이다.
els.brLoading.classList.toggle("hidden", true);

const state = {
  busy: false,
  loadSeq: 0,
  pending: null,
  offset: 0,
  items: [],
  total: 0,
  sources: [],
  site: "dcinside",
  sourceId: "",
  query: "",
  tag: "",
  sort: "latest",
  layout: "board",
  loaded: false
};

const fetchResolvers = [];
const sandbox = {
  PAGE: PAGE_VALUE_PLACEHOLDER,
  state: state,
  byId: function (id) { return els[id] || null; },
  window: {
    Promise: Promise,
    API: {
      getBrowsePosts: function () {
        return new Promise(function (resolve, reject) {
          fetchResolvers.push({ resolve: resolve, reject: reject });
        });
      }
    }
  },
  renderSourceOptions: function () {},
  syncShell: function () {},
  render: function () {},
  // load() 의 append 분기·옵저버 재연결은 이 테스트의 범위 밖이므로 스텁한다.
  renderAppend: function () {},
  resetInfiniteObserver: function () {},
  toast: function () {},
  setTimeout: setTimeout,
  clearTimeout: clearTimeout
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

function tick() {
  return new Promise(function (resolve) { setTimeout(resolve, 0); });
}

(async function () {
  // --- 1) reset 로드 시작: 로딩 표시 + aria-busy + 버튼 disabled ---
  const p1 = sandbox.load(true);
  await tick();
  if (els.brLoading.classList.contains("hidden")) {
    throw new Error("loading should be visible during reset load");
  }
  if (els.brStage.getAttribute("aria-busy") !== "true") {
    throw new Error("aria-busy should be true during load, got: " + els.brStage.getAttribute("aria-busy"));
  }
  if (!els.brRefreshBtn.disabled) throw new Error("refresh should be disabled during load");
  if (!els.brMoreBtn.disabled) throw new Error("more should be disabled during load");
  if (els.brLoading._textEl.textContent !== "목록을 불러오는 중…") {
    throw new Error("reset text mismatch: " + els.brLoading._textEl.textContent);
  }
  if (fetchResolvers.length !== 1) throw new Error("expected 1 fetch, got " + fetchResolvers.length);

  // --- 2) busy 중 load(false) → pending 큐잉, 로딩 유지 ---
  sandbox.load(false);
  if (!state.pending) throw new Error("pending should be set while busy");
  if (els.brLoading.classList.contains("hidden")) {
    throw new Error("loading should stay visible while a pending reload is queued");
  }

  // --- 3) 첫 요청 성공 → pending 이 처리되어 두 번째 로드 시작, 로딩 유지 ---
  fetchResolvers[0].resolve({ items: [{ source_id: 1, post_id: "1" }], total: 10, sources: [] });
  await p1;
  await tick();
  await tick();
  if (state.busy !== true) throw new Error("should be busy with the pending load");
  if (els.brLoading.classList.contains("hidden")) {
    throw new Error("loading should stay visible for the pending load");
  }
  if (els.brLoading._textEl.textContent !== "다음 목록을 불러오는 중…") {
    throw new Error("more text mismatch: " + els.brLoading._textEl.textContent);
  }
  if (!els.brRefreshBtn.disabled || !els.brMoreBtn.disabled) {
    throw new Error("buttons should stay disabled during pending load");
  }
  if (fetchResolvers.length !== 2) throw new Error("expected 2 fetches, got " + fetchResolvers.length);

  // --- 4) 두 번째 요청 성공 → 로딩 숨김 + aria-busy 제거 + 버튼 재활성화 ---
  fetchResolvers[1].resolve({ items: [{ source_id: 1, post_id: "2" }], total: 10, sources: [] });
  await tick();
  await tick();
  await tick();
  if (state.busy !== false) throw new Error("should not be busy after all loads complete");
  if (!els.brLoading.classList.contains("hidden")) {
    throw new Error("loading should be hidden after completion with no pending");
  }
  if (els.brStage.getAttribute("aria-busy") !== undefined) {
    throw new Error("aria-busy should be removed after completion");
  }
  if (els.brRefreshBtn.disabled) throw new Error("refresh should be re-enabled after completion");
  if (els.brMoreBtn.disabled) throw new Error("more should be re-enabled after completion");

  // --- 5) more 로드(text)= "다음 목록을 불러오는 중…" ---
  state.items = [{ source_id: 1, post_id: "1" }];
  state.total = 10;
  state.offset = 1;
  const p5 = sandbox.load(false);
  await tick();
  if (els.brLoading.classList.contains("hidden")) {
    throw new Error("loading should be visible during more load");
  }
  if (els.brLoading._textEl.textContent !== "다음 목록을 불러오는 중…") {
    throw new Error("more load text mismatch: " + els.brLoading._textEl.textContent);
  }
  fetchResolvers[2].resolve({ items: [{ source_id: 1, post_id: "2" }], total: 10, sources: [] });
  await p5;
  await tick();
  await tick();
  if (!els.brLoading.classList.contains("hidden")) {
    throw new Error("loading should be hidden after more load completes");
  }

  console.log("All list-loading contract checks passed");
})().catch(function (error) {
  console.error(error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
"""
    # FUNCTIONS_PLACEHOLDER·PAGE_VALUE_PLACEHOLDER 를 실제 값으로 치환한다.
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    harness = harness.replace("PAGE_VALUE_PLACEHOLDER", page_value)
    result = subprocess.run(
        [node, "-e", harness],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
