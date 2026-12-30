"""/browse 다중 사이트 선택·통합 피드(mixed) 프런트엔드 계약 테스트.

계약을 고정한다:

1) 사이트 바는 항상 토글 칩이다. 지원 사이트가 2개 이상이면 맨 앞에 «전체» 칩
   (data-site-all)이 붙고, 개별 칩은 aria-pressed 로 선택 상태를 알린다.
2) 개별 칩 클릭은 토글이다. 이미 선택된 칩은 해제하되 마지막 1개는 유지한다(최소 1개).
   «전체» 칩은 지원 사이트 전체를 선택한다.
3) 선택 조합 → 레이아웃: 1종류면 그 레이아웃(동일 레이아웃 다중 포함), 2종류 이상이면
   mixed(통합 피드). mixed 에서만 #brViewToggle 이 보이고, feed ↔ grid 전환은 이미
   받아 둔 items 로만 다시 그린다(추가 API 요청 없음).
4) mixed 카드는 사이트 배지(.br-site-pill)를 달고, 썸네일 없는 글은 텍스트 미리보기
   박스(.br-card-text-preview)로 그린다. 무한스크롤 append 는 새 카드만 붙인다.
5) URL 동기화: 1개 ?site=, 전체 ?sites=all, 그 외 ?sites=a,b. 초기 로드는
   ?sites= / ?site=(쉼표 목록·all)을 해석하고 미지원 이름은 버린다.
6) 기존 단일 사이트 계약(?site=dcinside, board 표)은 그대로 유지된다.

서버를 기동하거나 DB에 접근하지 않는다. 선택·렌더·URL 함수는 Node VM에서 실제 코드를
실행하고, 문서·CSS 계약은 소스에서 직접 검증한다.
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


def _extract_var(source: str, name: str) -> str:
    """Extract one top-level `var NAME = <literal>;` declaration (no `;` inside)."""
    match = re.search(r"^  var " + re.escape(name) + r" = .*?;", source, re.S | re.M)
    assert match, "var declaration not found: " + name
    return match.group(0)


def _node() -> str:
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the browse multi-site contract harness")
    return node


def _run(node: str, harness: str) -> None:
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_view_toggle_markup_in_toolbar():
    """#brViewToggle 이 #brToolbar 안에 있고 기본 hidden, feed 가 기본 활성이다."""
    html = _read("browse.html")
    toolbar = html.index('class="br-toolbar"')
    toggle = html.index('id="brViewToggle"')
    refresh = html.index('id="brRefreshBtn"')
    assert toolbar < toggle < refresh, "#brViewToggle 은 툴바 안, 새로고침 앞에 있어야 한다"

    block = html[toggle - 120 : html.index("</div>", html.index('data-br-view="grid"'))]
    assert "br-view-toggle hidden" in block
    assert 'role="group"' in block
    assert 'aria-label="보기 방식"' in block
    assert 'data-br-view="feed"' in block
    assert 'data-br-view="grid"' in block
    assert 'aria-pressed="true"' in block
    assert 'aria-pressed="false"' in block
    # 피드가 기본 선택이다.
    assert 'class="btn btn-sm is-active" type="button" data-br-view="feed"' in block

    # 사이트 바는 탭이 아니라 토글 그룹이다.
    assert 'id="brSiteBar" role="group"' in html


def test_mixed_css_contract():
    """browse.css: 전환 버튼·사이트 배지·mixed 피드/그리드·390px 대응."""
    css = _read("css", "browse.css")
    assert ".br-view-toggle" in css
    assert ".br-view-toggle.hidden" in css
    assert ".br-view-toggle .btn.is-active" in css
    assert ".br-site-pill" in css
    assert ".br-site-chip-all" in css
    assert ".br-card-mixed-feed" in css
    assert ".br-card-mixed-grid" in css
    assert ".br-card-text-preview" in css
    assert ".br-card-text-preview.is-empty" in css

    # mixed 그리드는 갤러리와 같은 반응형 타일이고, 390px(<=767px)에서 더 좁은 타일을 쓴다.
    mixed = css[css.index('.br-stage[data-preset="mixed"][data-mixed-view="grid"] .br-cards') :]
    assert "minmax(min(180px, 100%), 1fr)" in mixed
    assert "minmax(min(140px, 100%), 1fr)" in mixed
    # 테마 토큰만 쓴다(하드코딩 색상은 폴백으로만).
    assert "var(--accent" in css
    assert "var(--panel-2)" in css
    assert "var(--muted" in css


def test_selection_toggle_execute_in_node():
    """토글 칩·«전체» 칩·최소 1개 유지·레이아웃 판정을 실제 코드로 검증한다."""
    node = _node()
    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "esc",
        "siteEntry",
        "supportedSiteNames",
        "selectionIsAll",
        "computeLayout",
        "normalizeSelection",
        "sitePillHtml",
        "setSelection",
        "applySiteSelection",
        "toggleSite",
        "selectAllSites",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)

    harness = r"""
const vm = require("vm");

const SITES = [
  {site: "dcinside", layout: "board", supported: true, record_count: 100},
  {site: "twitter", layout: "timeline", supported: true, record_count: 50},
  {site: "bluesky", layout: "timeline", supported: true, record_count: 20},
  {site: "pixiv", layout: "gallery", supported: true, record_count: 10},
  {site: "e621", layout: "booru", supported: true, record_count: 5},
  {site: "danbooru", layout: "booru", supported: true, record_count: 3},
  {site: "naverwebtoon", layout: "episode", supported: true, record_count: 1},
  {site: "instagram", layout: "gallery", supported: false, record_count: 0}
];

const state = {
  sites: SITES,
  site: "dcinside",
  selectedSites: [],
  layout: "board",
  sourceId: "",
  sources: [],
  tag: ""
};

const calls = [];
const sandbox = {
  state: state,
  byId: function () { return null; },
  closeDetailAndClearHash: function () { calls.push("close"); },
  syncSiteUrl: function () { calls.push("url"); },
  renderSiteBar: function () { calls.push("bar"); },
  syncShell: function () { calls.push("shell"); },
  load: function (reset) { calls.push("load:" + reset); }
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

function selected() { return state.selectedSites.join(","); }

// --- 지원 사이트 목록: 미지원은 제외, /api/browse/sites 순서 유지 ---
if (sandbox.supportedSiteNames().join(",") !==
    "dcinside,twitter,bluesky,pixiv,e621,danbooru,naverwebtoon") {
  throw new Error("supportedSiteNames mismatch: " + sandbox.supportedSiteNames().join(","));
}

// --- 레이아웃 판정: 단일 → 해당 layout, 동일 layout 다중 → 공용, 이종 → mixed ---
const layoutCases = [
  [["dcinside"], "board"],
  [["twitter"], "timeline"],
  [["twitter", "bluesky"], "timeline"],
  [["e621", "danbooru"], "booru"],
  [["pixiv"], "gallery"],
  [["naverwebtoon"], "episode"],
  [["dcinside", "twitter"], "mixed"],
  [["dcinside", "twitter", "pixiv"], "mixed"],
  [[], "board"]
];
layoutCases.forEach(function (testCase) {
  const got = sandbox.computeLayout(testCase[0]);
  if (got !== testCase[1]) {
    throw new Error("computeLayout(" + JSON.stringify(testCase[0]) + ") = " + got);
  }
});

// --- 초기 선택: 1개 선택이면 state.site 하위 호환 필드가 채워진다 ---
if (!sandbox.setSelection(["dcinside"])) throw new Error("initial selection must change state");
if (selected() !== "dcinside") throw new Error("initial selection mismatch: " + selected());
if (state.site !== "dcinside") throw new Error("single selection must fill state.site");
if (state.layout !== "board") throw new Error("single dcinside must stay board");
if (sandbox.setSelection(["dcinside"])) throw new Error("identical selection must be a no-op");

// --- 개별 칩 토글: 미선택 → 추가, 2개 이상이면 mixed ---
sandbox.toggleSite("twitter");
if (selected() !== "dcinside,twitter") throw new Error("toggle add failed: " + selected());
if (state.layout !== "mixed") throw new Error("board+timeline must be mixed: " + state.layout);
if (state.site !== "") throw new Error("multi selection must empty state.site");

// --- 같은 레이아웃 다중으로 바꾸면 mixed 가 아니라 공용 레이아웃 ---
sandbox.toggleSite("dcinside"); // twitter 만 남는다
if (selected() !== "twitter") throw new Error("toggle remove failed: " + selected());
if (state.layout !== "timeline") throw new Error("single timeline mismatch: " + state.layout);
if (state.site !== "twitter") throw new Error("single selection must restore state.site");
sandbox.toggleSite("bluesky");
if (selected() !== "twitter,bluesky") throw new Error("second timeline add failed: " + selected());
if (state.layout !== "timeline") {
  throw new Error("twitter+bluesky must stay timeline: " + state.layout);
}

// --- 마지막 1개는 해제되지 않는다 ---
sandbox.setSelection(["twitter"]);
calls.length = 0;
sandbox.toggleSite("twitter");
if (selected() !== "twitter") throw new Error("the last selected site must not be removed");
if (calls.length !== 0) throw new Error("refused toggle must not reload: " + calls.join(","));

// --- 미지원 사이트 칩은 무시된다 ---
calls.length = 0;
sandbox.toggleSite("instagram");
if (selected() !== "twitter") throw new Error("unsupported site must be ignored");
if (calls.length !== 0) throw new Error("unsupported toggle must not reload");

// --- «전체» 칩: 지원 사이트 전체 선택, state.site 는 빈 문자열 ---
sandbox.selectAllSites();
if (selected() !== "dcinside,twitter,bluesky,pixiv,e621,danbooru,naverwebtoon") {
  throw new Error("select all mismatch: " + selected());
}
if (!sandbox.selectionIsAll()) throw new Error("selectionIsAll must be true after select all");
if (state.site !== "") throw new Error("all-selection must empty state.site");
calls.length = 0;
sandbox.selectAllSites(); // 이미 전체 — 재조회하지 않고 표시만 새로 고친다
if (calls.indexOf("load:true") >= 0) {
  throw new Error("select all twice must not reload: " + calls.join(","));
}
sandbox.setSelection(["dcinside"]);
if (sandbox.selectionIsAll()) throw new Error("partial selection must not be all");

// --- 선택 변경 순서: 상세 닫기 → URL → 사이트 바 → 셸 → 목록 재조회 ---
calls.length = 0;
sandbox.toggleSite("twitter");
if (calls.join(",") !== "close,url,bar,shell,load:true") {
  throw new Error("selection change order mismatch: " + calls.join(","));
}

// --- 태그 필터는 booru 가 빠지면 해제된다 ---
state.tag = "anthro";
state.sourceId = "7";
state.sources = [{source_id: 7, site: "e621"}, {source_id: 1, site: "dcinside"}];
sandbox.setSelection(["e621"]);
if (state.tag !== "anthro") throw new Error("booru selection must keep the tag filter");
sandbox.setSelection(["twitter"]);
if (state.tag !== "") throw new Error("non-booru selection must clear the tag filter");

// --- 새 선택에 없는 소스 필터는 해제된다 ---
state.sourceId = "7";
sandbox.setSelection(["e621"]);
sandbox.setSelection(["dcinside"]);
if (state.sourceId !== "") throw new Error("source outside the selection must be cleared");
state.sourceId = "1";
state.sources = [{source_id: 1, site: "dcinside"}, {source_id: 2, site: "twitter"}];
sandbox.setSelection(["dcinside", "twitter"]);
if (state.sourceId !== "1") throw new Error("source inside the selection must be kept");
sandbox.setSelection(["twitter"]);

// --- 사이트 배지: 다중 선택일 때만, 마크업은 이스케이프된다 ---
sandbox.setSelection(["dcinside"]);
if (sandbox.sitePillHtml({site: "dcinside"}) !== "") {
  throw new Error("single selection must not render a site pill");
}
sandbox.setSelection(["dcinside", "twitter"]);
const pill = sandbox.sitePillHtml({site: "twitter"});
if (pill.indexOf('data-site-pill="twitter"') < 0 || pill.indexOf("br-site-pill") < 0) {
  throw new Error("multi selection pill mismatch: " + pill);
}
if (sandbox.sitePillHtml({}) !== "") throw new Error("items without site must have no pill");
if (sandbox.sitePillHtml({site: "<x>"}).indexOf("&lt;x&gt;") < 0) {
  throw new Error("site pill must escape the site name");
}

console.log("All multi-site selection checks passed");
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    _run(node, harness)


def test_mixed_cards_and_view_toggle_execute_in_node():
    """mixed 피드/그리드 카드·뷰 전환·syncShell 표시 계약을 실제 코드로 검증한다."""
    node = _node()
    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "esc",
        "pad2",
        "fmtStamp",
        "todayKey",
        "dateCell",
        "authorLabel",
        "handleLabel",
        "ratingBadge",
        "metricChipsHtml",
        "tagsHtml",
        "cardMediaBadge",
        "sitePillHtml",
        "mixedFeedCardHtml",
        "mixedGridCardHtml",
        "cardHtml",
        "syncViewToggle",
        "syncShell",
        "setMixedView",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    declarations = "\n".join(
        _extract_var(source, name)
        for name in ("RATING_LABEL", "METRIC_CHIPS", "PRESET_LABEL")
    )

    harness = r"""
const vm = require("vm");

function FakeDate() {
  return {
    getFullYear: function () { return 2026; },
    getMonth: function () { return 0; },
    getDate: function () { return 15; }
  };
}

function makeNode(id) {
  const classes = new Set();
  const attrs = {};
  const node = {
    id: id,
    _query: {},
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
    getAttribute: function (name) {
      return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
    },
    querySelectorAll: function (selector) { return node._query[selector] || []; }
  };
  return node;
}

const feedBtn = makeNode("feed");
feedBtn.setAttribute("data-br-view", "feed");
const gridBtn = makeNode("grid");
gridBtn.setAttribute("data-br-view", "grid");

const shell = makeNode("brShell");
const stage = makeNode("brStage");
const toggleEl = makeNode("brViewToggle");
toggleEl._query["[data-br-view]"] = [feedBtn, gridBtn];
const presetTag = makeNode("brPresetTag");
presetTag.textContent = "";

const els = {
  brShell: shell,
  brStage: stage,
  brViewToggle: toggleEl,
  brPresetTag: presetTag
};

const state = {
  layout: "mixed",
  mixedView: "feed",
  selectedSites: ["dcinside", "twitter"],
  site: "",
  mixedItems: []
};

let renderCalls = 0;
let apiCalls = 0;

const sandbox = {
  Date: FakeDate,
  state: state,
  byId: function (id) { return els[id] || null; },
  render: function () { renderCalls += 1; },
  load: function () { apiCalls += 1; },
  window: { location: { pathname: "/browse", search: "", hash: "" } }
};
vm.createContext(sandbox);
vm.runInContext(DECLARATIONS_PLACEHOLDER, sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

// --- cardHtml 디스패치: mixed 는 피드가 기본, grid 는 그리드 카드 ---
const item = {
  source_id: 1, post_id: "100", site: "twitter", author: "tester",
  date: "2026-01-15T07:31:11", title: "제목", body: "본문 미리보기",
  thumbnail: "/api/posts/7/thumbnail", media_count: 3, likes: 4
};
const feedCard = sandbox.cardHtml(item);
if (feedCard.indexOf("br-card-mixed-feed") < 0) {
  throw new Error("mixed layout must render a feed card by default");
}
if (feedCard.indexOf('data-site-pill="twitter"') < 0) {
  throw new Error("mixed feed card must carry the site pill: " + feedCard);
}
if (feedCard.indexOf("br-card-author") < 0 || feedCard.indexOf("본문 미리보기") < 0) {
  throw new Error("mixed feed card must show author and body preview");
}
if (feedCard.indexOf("data-source-id=\"1\"") < 0 || feedCard.indexOf('data-post-id="100"') < 0) {
  throw new Error("mixed feed card must keep the detail identifiers");
}
if (feedCard.indexOf("br-media-badge") < 0) throw new Error("mixed feed card lost the media badge");

state.mixedView = "grid";
const gridCard = sandbox.cardHtml(item);
if (gridCard.indexOf("br-card-mixed-grid") < 0) {
  throw new Error("mixedView=grid must render a grid card");
}
if (gridCard.indexOf('data-site-pill="twitter"') < 0) {
  throw new Error("mixed grid card must carry the site pill");
}

// 썸네일 없는 텍스트 글: 빈 타일 대신 텍스트 미리보기 박스.
const textItem = {
  source_id: 1, post_id: "7", site: "dcinside", author: "익명",
  date: "2026-01-15T07:31:11", title: "", body: "본문만 있는 글", thumbnail: ""
};
const textCard = sandbox.cardHtml(textItem);
if (textCard.indexOf("br-card-text-preview") < 0) {
  throw new Error("thumbnail-less grid card must use the text preview box: " + textCard);
}
if (textCard.indexOf("is-empty\" aria-hidden=\"true\"") >= 0) {
  throw new Error("text-only grid card must not render an empty tile");
}
const emptyCard = sandbox.cardHtml({
  source_id: 1, post_id: "8", site: "twitter", date: "", thumbnail: "", title: "", body: ""
});
if (emptyCard.indexOf("is-empty") < 0) throw new Error("bodyless card must fall back to #post_id");

// 동적 텍스트는 esc() 로 이스케이프된다.
const xss = sandbox.cardHtml({
  source_id: 1, post_id: "1", site: "<script>", author: "<b>",
  title: "<script>alert(1)</script>", body: "x", thumbnail: ""
});
if (xss.indexOf("<script>") >= 0 || xss.indexOf("&lt;script&gt;") < 0) {
  throw new Error("mixed card must escape dynamic text");
}

// --- syncShell: mixed 에서만 전환 버튼이 보이고 data-mixed-view 가 붙는다 ---
state.mixedView = "feed";
sandbox.syncShell();
if (shell.getAttribute("data-preset") !== "mixed") throw new Error("shell preset must be mixed");
if (stage.getAttribute("data-preset") !== "mixed") throw new Error("stage preset must be mixed");
if (shell.getAttribute("data-mixed-view") !== "feed") throw new Error("shell mixed view mismatch");
if (toggleEl.classList.contains("hidden")) {
  throw new Error("the view toggle must be visible in mixed layout");
}
if (presetTag.textContent !== "통합 피드") {
  throw new Error("preset tag mismatch: " + presetTag.textContent);
}
if (!feedBtn.classList.contains("is-active") || feedBtn.getAttribute("aria-pressed") !== "true") {
  throw new Error("feed button must be pressed by default");
}
if (gridBtn.classList.contains("is-active") || gridBtn.getAttribute("aria-pressed") !== "false") {
  throw new Error("grid button must not be pressed in feed mode");
}

// --- setMixedView: 재렌더만 하고 API 는 부르지 않는다 ---
sandbox.setMixedView("grid");
if (state.mixedView !== "grid") throw new Error("setMixedView must switch to grid");
if (renderCalls !== 1) throw new Error("setMixedView must re-render once");
if (apiCalls !== 0) throw new Error("setMixedView must not request the API");
if (presetTag.textContent !== "통합 그리드") {
  throw new Error("grid preset tag mismatch: " + presetTag.textContent);
}
if (!gridBtn.classList.contains("is-active") || gridBtn.getAttribute("aria-pressed") !== "true") {
  throw new Error("grid button must become pressed");
}
if (shell.getAttribute("data-mixed-view") !== "grid") {
  throw new Error("shell must follow the grid mode");
}
sandbox.setMixedView("grid"); // 같은 모드 재클릭 — 재렌더하지 않는다
if (renderCalls !== 1) throw new Error("same view must not re-render");
sandbox.setMixedView("feed");
if (renderCalls !== 2 || state.mixedView !== "feed") {
  throw new Error("setMixedView must go back to feed");
}

// --- 단일 사이트 레이아웃에서는 전환 버튼이 숨는다 ---
state.layout = "board";
shell.setAttribute("data-mixed-view", "feed");
sandbox.syncShell();
if (shell.getAttribute("data-preset") !== "board") throw new Error("board preset regressed");
if (shell.getAttribute("data-mixed-view") !== null) {
  throw new Error("non-mixed layout must drop data-mixed-view");
}
if (!toggleEl.classList.contains("hidden")) {
  throw new Error("the view toggle must hide outside the mixed layout");
}
if (presetTag.textContent !== "게시판") {
  throw new Error("board preset tag mismatch: " + presetTag.textContent);
}

console.log("All mixed card / view toggle checks passed");
"""
    harness = harness.replace("DECLARATIONS_PLACEHOLDER", json.dumps(declarations))
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    _run(node, harness)


def test_append_and_url_sync_execute_in_node():
    """mixed append(새 카드만)·URL 동기화·쿼리 복원을 실제 코드로 검증한다."""
    node = _node()
    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "queryParam",
        "siteEntry",
        "supportedSiteNames",
        "selectionIsAll",
        "normalizeSelection",
        "siteQueryString",
        "syncSiteUrl",
        "requestedSites",
        "renderAppend",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)

    harness = r"""
const vm = require("vm");

function makeNode(id) {
  const classes = new Set();
  const attrs = {};
  const node = {
    id: id,
    children: [],
    innerHTML: "",
    _query: {},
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
    getAttribute: function (name) {
      return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
    },
    querySelectorAll: function (selector) { return node._query[selector] || []; },
    insertAdjacentHTML: function (position, html) {
      if (position !== "beforeend") throw new Error("append must use beforeend: " + position);
      const count = (html.match(/<article/g) || []).length;
      for (let i = 0; i < count; i += 1) {
        appended += 1;
        node.children.push(makeNode("append" + appended));
      }
    }
  };
  return node;
}

let appended = 0;
const cards = makeNode("brCards");
cards.children.push(makeNode("existing")); // 이미 그려진 카드 1장
const listBody = makeNode("brListBody");
const els = { brCards: cards, brListBody: listBody };

const state = {
  layout: "mixed",
  mixedView: "feed",
  selectedSites: ["dcinside", "twitter"],
  site: "",
  items: [{}, {}],
  total: 4
};

const attached = [];
const historyLog = [];
let historyState = null;
const location = { pathname: "/browse", search: "", hash: "" };

const sandbox = {
  state: state,
  byId: function (id) { return els[id] || null; },
  esc: function (value) { return String(value === null || value === undefined ? "" : value); },
  cardHtml: function (item) { return '<article data-post-id="' + item + '"></article>'; },
  rowHtml: function () { return "<tr></tr>"; },
  renderCount: function () {},
  renderTagPanel: function () {},
  renderTagFilterChip: function () {},
  markSelected: function () {},
  syncInfiniteUI: function () {},
  markHistorySignature: function () {},
  renderSiteBar: function () {},
  syncShell: function () {},
  load: function () {},
  closeDetailAndClearHash: function () {},
  setSelection: function () { return true; },
  window: {
    location: location,
    history: {
      get state() { return historyState; },
      replaceState: function (nextState, title, url) {
        historyLog.push(url);
        historyState = nextState;
        const q = String(url).indexOf("?");
        const h = String(url).indexOf("#");
        location.search = q >= 0 ? String(url).slice(q, h >= 0 ? h : undefined) : "";
        location.hash = h >= 0 ? String(url).slice(h) : "";
      }
    },
    API: {
      attachImages: function (node) { attached.push(node.id); }
    }
  }
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

// --- 1) mixed append 는 #brCards 에 새 카드만 beforeend 로 붙인다 ---
sandbox.renderAppend([{ site: "twitter" }, { site: "twitter" }]);
if (cards.children.length !== 3) {
  throw new Error("append must only add the new cards, got " + cards.children.length);
}
if (attached.join(",") !== "append1,append2") {
  throw new Error("attachImages must run for the new cards only: " + attached.join(","));
}
if (listBody.innerHTML !== "") throw new Error("mixed layout must not touch the board table");

// --- 2) board 레이아웃 append 는 표 본문에만 붙는다 ---
state.layout = "board";
attached.length = 0;
sandbox.renderAppend([{}, {}]);
if (cards.children.length !== 3) throw new Error("board append must not touch #brCards");

// --- 3) URL 동기화: 1개 ?site=, 전체 ?sites=all, 부분 다중 ?sites=a,b ---
const sites = [
  {site: "dcinside", layout: "board", supported: true},
  {site: "twitter", layout: "timeline", supported: true},
  {site: "bluesky", layout: "timeline", supported: true},
  {site: "instagram", layout: "gallery", supported: false}
];
state.sites = sites;
state.selectedSites = ["dcinside"];
if (sandbox.siteQueryString() !== "site=dcinside") {
  throw new Error("single selection query mismatch: " + sandbox.siteQueryString());
}
sandbox.syncSiteUrl();
if (historyLog[historyLog.length - 1] !== "/browse?site=dcinside") {
  throw new Error("single selection URL mismatch: " + historyLog[historyLog.length - 1]);
}
state.selectedSites = ["dcinside", "twitter"];
if (sandbox.siteQueryString() !== "sites=dcinside,twitter") {
  throw new Error("multi selection query mismatch: " + sandbox.siteQueryString());
}
// 상세 해시는 보존된다.
location.hash = "#/post/1/a";
sandbox.syncSiteUrl();
if (historyLog[historyLog.length - 1] !== "/browse?sites=dcinside,twitter#/post/1/a") {
  throw new Error("detail hash must be preserved: " + historyLog[historyLog.length - 1]);
}
location.hash = "";
state.selectedSites = ["dcinside", "twitter", "bluesky"];
if (sandbox.siteQueryString() !== "sites=all") {
  throw new Error("all-supported selection must use sites=all: " + sandbox.siteQueryString());
}
// replaceState 는 history entry 를 늘리지 않는다(state 는 그대로 전달).
if (historyState !== null) throw new Error("replaceState must keep the entry state");

// --- 4) 쿼리 복원: all / 쉼표 목록 / ?site= / 미지원 이름 제거 / 폴백 ---
location.search = "?sites=all";
if (sandbox.requestedSites().join(",") !== "dcinside,twitter,bluesky") {
  throw new Error("?sites=all mismatch: " + sandbox.requestedSites().join(","));
}
location.search = "?sites=unknown,twitter";
if (sandbox.requestedSites().join(",") !== "twitter") {
  throw new Error("unsupported names must be dropped: " + sandbox.requestedSites().join(","));
}
location.search = "?site=dcinside,twitter";
if (sandbox.requestedSites().join(",") !== "dcinside,twitter") {
  throw new Error("?site= comma list mismatch: " + sandbox.requestedSites().join(","));
}
location.search = "?site=TWITTER";
if (sandbox.requestedSites().join(",") !== "twitter") {
  throw new Error("the query must be case-insensitive: " + sandbox.requestedSites().join(","));
}
location.search = "?sites=unknown";
if (sandbox.requestedSites().length !== 0) {
  throw new Error("only-unsupported query must resolve to an empty selection");
}
location.search = "";
if (sandbox.requestedSites().length !== 0) {
  throw new Error("missing query must resolve to an empty selection");
}

console.log("All append / URL sync checks passed");
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    _run(node, harness)


def test_multi_site_wiring_static_contract():
    """load·openMedia·renderSourceOptions·태그 패널·토글 바인딩의 정적 계약."""
    script = _read("js", "browse.js")

    # 추가 API 파라미터 없이 site 하나에 쉼표 목록을 담아 보낸다.
    load = script[script.index("function load(reset)") : script.index("function loadSites()")]
    assert 'site: (state.selectedSites || []).join(",") || state.site,' in load

    # 선택 상태·뷰 모드·레이아웃 판정 헬퍼가 있다.
    for name in (
        "function supportedSiteNames()",
        "function selectionIsAll()",
        "function computeLayout(sites)",
        "function normalizeSelection(sites)",
        "function sitePillHtml(item)",
        "function setSelection(sites)",
        "function applySiteSelection(sites)",
        "function toggleSite(site)",
        "function selectAllSites()",
        "function setMixedView(view)",
        "function syncViewToggle()",
        "function bindViewToggle()",
        "function siteQueryString()",
        "function syncSiteUrl()",
        "function requestedSites()",
        "function mixedFeedCardHtml(item)",
        "function mixedGridCardHtml(item)",
    ):
        assert name in script, name
    assert "bindViewToggle();" in script
    assert 'mixed: "통합 피드"' in script
    assert 'selectedSites: []' in script
    assert 'mixedView: "feed"' in script

    # 사이트 바 클릭: «전체» 칩 → selectAllSites, 개별 칩 → toggleSite.
    bind_list = script[
        script.index("function bindList()") : script.index("function bindDetail()")
    ]
    assert 'chip.getAttribute("data-site-all")' in bind_list
    assert "selectAllSites();" in bind_list
    assert "toggleSite(chip.getAttribute(\"data-site\"));" in bind_list
    assert "selectSite(chip.getAttribute(\"data-site\"));" not in bind_list

    # 카드·셸: mixed 전환은 hidden·data-mixed-view·«통합 그리드» 라벨로 표현된다.
    assert 'toggle.classList.toggle("hidden", layout !== "mixed");' in script
    assert 'shell.setAttribute("data-mixed-view", state.mixedView);' in script
    assert 'stage.setAttribute("data-mixed-view", state.mixedView);' in script
    assert '"통합 그리드"' in script

    # 라이트박스 표기는 상세 응답의 site 를 우선한다(다중 선택에서 state.site 는 빈 값).
    open_media = script[script.index("function openMedia(box, img)") : script.index(
        "function sourceEditHref(sourceId)"
    )]
    assert "(state.detail && state.detail.site) || state.site" in open_media

    # 소스 드롭다운은 다중 선택에서 [site] 접두사를 붙인다.
    source_options = script[
        script.index("function renderSourceOptions()") : script.index("function renderCount()")
    ]
    assert 'label = "[" + source.site + "] " + label;' in source_options

    # 태그 패널은 booru 레이아웃에서만 보인다(단일 booru·booru 끼리 다중 모두 포함).
    tag_panel = script[
        script.index("function renderTagPanel()") : script.index("function renderTagFilterChip()")
    ]
    assert 'var show = state.layout === "booru";' in tag_panel

    # 초기 로드는 ?sites= / ?site= 를 모두 읽는다.
    load_sites = script[script.index("function loadSites()") : script.index(
        "// -------------------------------------------------------------- wiring"
    )]
    assert "requestedSites()" in load_sites
