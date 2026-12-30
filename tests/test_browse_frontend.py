"""독립 열람 페이지(/browse)의 프런트엔드 계약 테스트.

이 테스트는 서버를 기동하거나 DB에 접근하지 않는다. 미디어/내비게이션 로직은
Node VM에서 실제 함수 코드를 실행하고, 독립 문서·CSS·서비스 워커의 계약은
소스에서 직접 검증한다.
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


def _lightbox_markup(html: str) -> str:
    match = re.search(r'<div id="imageLightbox".*?\n  </div>', html, re.S)
    assert match, "imageLightbox markup not found"
    return match.group(0)


def test_media_and_navigation_contracts_execute_in_node():
    """Thumbnail videos stay images; explicit null navigation stays null."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the browser-function contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "esc",
        "isThumbnailMediaUrl",
        "isVideoMedia",
        "mediaHtml",
        "hasOwnField",
        "serverNavTarget",
        "navTargets",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    # VIDEO_EXT 는 하드코딩하지 않고 소스의 실제 정규식 리터럴을 꺼내 주입한다.
    video_ext = re.search(r"var VIDEO_EXT = (/[^;]+/[a-z]*);", source)
    assert video_ext, "VIDEO_EXT declaration not found in browse.js"
    harness = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1], "utf8");
function extract(name) {
  const start = source.indexOf("function " + name + "(");
  if (start < 0) throw new Error("missing function " + name);
  const opening = source.indexOf("{", start);
  let depth = 0;
  for (let i = opening; i < source.length; i += 1) {
    if (source[i] === "{") depth += 1;
    if (source[i] === "}") {
      depth -= 1;
      if (depth === 0) return source.slice(start, i + 1);
    }
  }
  throw new Error("unclosed function " + name);
}
const sandbox = {
  VIDEO_EXT: %s,
  state: { items: [] }
};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);

const thumbnail = sandbox.mediaHtml({media: [
  {name: "movie.mp4", url: "/api/posts/7/thumbnail"}
]});
if (thumbnail.indexOf("<video") >= 0) throw new Error("thumbnail became a video");
if (thumbnail.indexOf("br-media-img") < 0) throw new Error("thumbnail image fallback missing");
const playable = sandbox.mediaHtml({media: [
  {name: "movie.mp4", url: "/api/post-records/7/9/media/0"}
]});
if (playable.indexOf("<video") < 0) throw new Error("real media/0 video was not preserved");
// mkv/avi also render as <video> (VIDEO_EXT contract).
const mkv = sandbox.mediaHtml({media: [
  {name: "movie.mkv", url: "/api/post-records/7/9/media/0"}
]});
if (mkv.indexOf("<video") < 0) throw new Error("mkv was not rendered as a video");
const avi = sandbox.mediaHtml({media: [
  {name: "movie.avi", url: "/api/post-records/7/9/media/0"}
]});
if (avi.indexOf("<video") < 0) throw new Error("avi was not rendered as a video");
// The thumbnail-endpoint defense still applies to the new extensions.
const mkvThumbnail = sandbox.mediaHtml({media: [
  {name: "movie.mkv", url: "/api/posts/7/thumbnail"}
]});
if (mkvThumbnail.indexOf("<video") >= 0) throw new Error("mkv thumbnail became a video");
if (mkvThumbnail.indexOf("br-media-img") < 0) throw new Error("mkv thumbnail image fallback missing");

sandbox.state.items = [
  {source_id: 1, post_id: "1"},
  {source_id: 1, post_id: "2"},
  {source_id: 1, post_id: "3"}
];
let nav = sandbox.navTargets({source_id: 1, post_id: "2", prev_post_id: null, next_post_id: null});
if (nav.prev !== null || nav.next !== null) throw new Error("explicit null was refilled");
nav = sandbox.navTargets({source_id: 1, post_id: "2"});
if (!nav.prev || nav.prev.postId !== "1" || !nav.next || nav.next.postId !== "3") {
  throw new Error("missing fields did not use loaded-list fallback");
}
nav = sandbox.navTargets({source_id: 1, post_id: "2", prev_post_id: null});
if (nav.prev !== null || !nav.next || nav.next.postId !== "3") {
  throw new Error("one explicit null was refilled while the other field was absent");
}
""" % (video_ext.group(1), json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness, str(BROWSE_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_detail_response_uses_generation_and_both_identifiers():
    script = _read("js", "browse.js")
    assert "seq === state.detailSeq" in script
    assert "String(state.selected.sourceId) === String(sourceId)" in script
    assert "String(state.selected.postId) === String(postId)" in script
    assert "state.detailSeq += 1" in script


def test_more_failure_only_clears_on_reset():
    script = _read("js", "browse.js")
    load = script[script.index("function load(reset)") : script.index("function loadSites()")]
    catch = load[load.index("}).catch(function (error)") :]
    assert "if (reset)" in catch
    assert catch.index("if (reset)") < catch.index("state.items = []")
    assert "state.total = 0" in catch and "state.sources = []" in catch


def test_lightbox_source_edit_uses_deep_link_without_changing_shared_markup():
    browse_html = _read("browse.html")
    posts_html = _read("posts.html")
    assert _lightbox_markup(browse_html) == _lightbox_markup(posts_html)
    script = _read("js", "browse.js")
    assert "function sourceEditHref(sourceId)" in script
    assert "window.location.href = sourceEditHref(sourceId);" in script
    # detail 바의 소스 편집 링크도 같은 헬퍼를 사용해야 라이트박스와 일관된다.
    assert "esc(sourceEditHref(sourceId))" in script
    assert "bindLightboxSourceEdit" in script
    assert "stopImmediatePropagation" in script
    assert "Modals.openSource" not in script


def test_lightbox_arrows_are_left_to_db_lightbox():
    script = _read("js", "browse.js")
    assert "function mediaLightboxOpen()" in script
    assert "lightboxOpen && event.altKey" in script
    assert 'event.key === "ArrowLeft"' in script
    assert 'event.key === "ArrowRight"' in script


def test_toolbar_width_and_detail_shadow_tokens():
    css = _read("css", "browse.css")
    toolbar = css[css.index(".br-toolbar select") : css.index(".br-toolbar-extra")]
    assert "min-width: 0" in toolbar
    assert "max-width: 100%" in toolbar
    assert "box-shadow: var(--shadow-lg, 0 18px 44px rgba(0, 0, 0, 0.45));" in css


def test_service_worker_maps_clean_browse_route_within_scope():
    worker = _read("sw.js")
    assert '"/browse": "browse.html"' in worker
    assert '"/browse.html": "browse.html"' in worker
    # /browse/ (trailing slash) must NOT be precache-mapped: it 302-redirects offline.
    routes = worker[
        worker.index("var NAVIGATION_SHELL_ROUTES") : worker.index("function navigationShellAsset")
    ]
    assert '"/browse/"' not in routes
    assert "function trailingSlashBrowseRedirect(request)" in worker
    assert 'relativePath(url.pathname) === "/browse/"' in worker
    assert 'Response.redirect(scopeUrl("browse"), 302)' in worker
    assert "relativePath(url.pathname)" in worker
    assert "caches.match(scopeUrl(asset))" in worker
    assert "defaultShellFallback" in worker


def test_service_worker_offline_browse_and_other_fallback_execute():
    """Execute the real fallback functions with a relay-scope cache stub."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the service-worker contract harness")
    worker = _read("sw.js")
    names = (
        "scopeUrl",
        "relativePath",
        "navigationShellAsset",
        "defaultShellFallback",
        "trailingSlashBrowseRedirect",
        "networkFirstShell",
    )
    functions = "\n".join(_extract_function(worker, name) for name in names)
    harness = r"""
const vm = require("vm");
const responses = {
  "https://relay.test/h/host/browse.html": {page: "browse"},
  "https://relay.test/h/host/index.html": {page: "index"},
  // Old wrongly-cached HTML under the trailing-slash URL — must never be served.
  "https://relay.test/h/host/browse/": {page: "stale-browse-html"}
};
const requested = [];
const sandbox = {
  URL: URL,
  Response: {
    redirect: function (url, status) {
      return {redirect: url, status: status};
    }
  },
  SCOPE_URL: "https://relay.test/h/host/",
  NAVIGATION_SHELL_ROUTES: {
    "/browse": "browse.html",
    "/browse.html": "browse.html"
  },
  caches: {
    match: function (key) {
      const url = typeof key === "string" ? key : key.url;
      requested.push(url);
      return Promise.resolve(responses[url]);
    }
  },
  fetch: function () { return Promise.reject(new Error("offline")); }
};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);
(async function () {
  // /browse/ offline → 302 to the clean scope URL, BEFORE the exact cache lookup,
  // so the stale /browse/ HTML entry above is bypassed.
  const slash = await sandbox.networkFirstShell({
    url: "https://relay.test/h/host/browse/"
  });
  if (!slash || slash.status !== 302 || slash.redirect !== "https://relay.test/h/host/browse") {
    throw new Error("/browse/ did not 302-redirect to scope /browse: " + JSON.stringify(slash));
  }
  if (requested.indexOf("https://relay.test/h/host/browse/") >= 0) {
    throw new Error("stale /browse/ cache entry was consulted before the redirect");
  }
  requested.length = 0;
  const browse = await sandbox.networkFirstShell({
    url: "https://relay.test/h/host/browse"
  });
  if (!browse || browse.page !== "browse") throw new Error("offline /browse did not use browse.html");
  requested.length = 0;
  const file = await sandbox.networkFirstShell({
    url: "https://relay.test/h/host/browse.html"
  });
  if (!file || file.page !== "browse") throw new Error("offline /browse.html did not use browse.html");
  requested.length = 0;
  const other = await sandbox.networkFirstShell({
    url: "https://relay.test/h/host/posts"
  });
  if (!other || other.page !== "index") throw new Error("other page lost its shell fallback");
  if (requested.indexOf("https://relay.test/h/host/browse.html") >= 0) {
    throw new Error("other page incorrectly used the browse route");
  }
})().catch(function (error) {
  console.error(error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
""" % json.dumps(functions)
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_lightbox_source_and_keyboard_handlers_execute():
    """The independent page handles source edit and yields lightbox arrows."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the lightbox contract harness")
    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "sourceEditHref",
        "bindLightboxSourceEdit",
        "mediaLightboxOpen",
        "bindKeys",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    harness = r"""
const vm = require("vm");
const boxListeners = {};
const documentListeners = {};
const box = {
  addEventListener: function (name, fn, capture) {
    boxListeners[name] = {fn: fn, capture: capture};
  }
};
const sandbox = {
  state: {
    lightboxSourceId: 42,
    detail: {source_id: 42},
    selected: {sourceId: 1, postId: 1},
    nav: {prev: null, next: null}
  },
  window: {
    location: {href: ""},
    MediaLightbox: {
      isOpen: function () { return true; },
      close: function () {}
    }
  },
  document: {
    addEventListener: function (name, fn, capture) {
      documentListeners[name] = {fn: fn, capture: capture};
    }
  },
  byId: function (id) { return id === "imageLightbox" ? box : null; },
  steps: [],
  stepDetail: function (delta) { sandbox.steps.push(delta); },
  closeDetail: function () {}
};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);

sandbox.bindLightboxSourceEdit();
let prevented = 0;
let stopped = 0;
const action = {};
boxListeners.click.fn({
  target: {closest: function () { return action; }},
  preventDefault: function () { prevented += 1; },
  stopImmediatePropagation: function () { stopped += 1; },
  stopPropagation: function () {}
});
if (sandbox.window.location.href !== "./?source=42&edit=1") {
  throw new Error("lightbox source edit did not use the deep link");
}
if (prevented !== 1 || stopped !== 1 || boxListeners.click.capture !== true) {
  throw new Error("lightbox source click was not isolated from db.js");
}

sandbox.bindKeys();
let keyPrevented = 0;
const keyEvent = {
  key: "ArrowLeft",
  altKey: true,
  preventDefault: function () { keyPrevented += 1; }
};
documentListeners.keydown.fn(keyEvent);
if (sandbox.steps.length !== 0 || keyPrevented !== 0) {
  throw new Error("browse handled Alt+Arrow while the lightbox was open");
}
sandbox.window.MediaLightbox.isOpen = function () { return false; };
documentListeners.keydown.fn(keyEvent);
if (sandbox.steps.length !== 1 || sandbox.steps[0] !== -1 || keyPrevented !== 1) {
  throw new Error("browse Alt+Arrow stopped working after the lightbox closed");
}
""" % json.dumps(functions)
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_source_edit_href_pathname_contract():
    """/browse/(끝 슬래시) 는 ../?source= 로 한 단계 올라가고, /browse·/browse.html
    과 릴레이 /h/<host>/ 마운트는 ./?source= 를 유지한다. detail 바 링크도 같은
    헬퍼를 사용해야 라이트박스 소스 편집과 일관된다."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the source-edit href contract harness")
    source = BROWSE_JS.read_text(encoding="utf-8")
    names = ("esc", "sourceEditHref", "detailBarHtml")
    functions = "\n".join(_extract_function(source, name) for name in names)
    harness = r"""
const vm = require("vm");
const sandbox = {
  window: { location: { pathname: "" } }
};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);

const cases = [
  ["/browse/", "../?source=42&edit=1"],
  ["/h/host/browse/", "../?source=42&edit=1"],
  ["/browse", "./?source=42&edit=1"],
  ["/browse.html", "./?source=42&edit=1"],
  ["/h/host/browse", "./?source=42&edit=1"],
  ["/h/host/browse.html", "./?source=42&edit=1"]
];
for (const testCase of cases) {
  sandbox.window.location.pathname = testCase[0];
  const href = sandbox.sourceEditHref(42);
  if (href !== testCase[1]) {
    throw new Error(testCase[0] + " -> " + href + " (expected " + testCase[1] + ")");
  }
}

// detail 바의 소스 편집 링크도 같은 헬퍼를 쓴다(esc 가 & 를 &amp; 로 처리).
sandbox.window.location.pathname = "/browse/";
const slashBar = sandbox.detailBarHtml({prev: null, next: null}, "", 42);
if (slashBar.indexOf('href="../?source=42&amp;edit=1"') < 0) {
  throw new Error("detail bar /browse/ link mismatch: " + slashBar);
}
sandbox.window.location.pathname = "/browse.html";
const fileBar = sandbox.detailBarHtml({prev: null, next: null}, "", 42);
if (fileBar.indexOf('href="./?source=42&amp;edit=1"') < 0) {
  throw new Error("detail bar /browse.html link mismatch: " + fileBar);
}
""" % json.dumps(functions)
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_date_cell_shows_year_for_records_outside_current_year():
    """dateCell 계약: 오늘 HH:MM, 올해 다른 날 MM.DD, 다른 해 YYYY.MM.DD.

    가짜 Date 를 Node VM 샌드박스에 주입해 실제 현재 연도에 의존하지 않으며,
    기록 날짜는 문자열 슬라이스로만 해석한다(Date 파싱 금지).
    """
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the date-cell contract harness")
    source = BROWSE_JS.read_text(encoding="utf-8")
    names = ("pad2", "fmtStamp", "todayKey", "dateCell")
    functions = "\n".join(_extract_function(source, name) for name in names)
    harness = r"""
const vm = require("vm");
// 가짜 Date: 오늘을 2026-01-15 로 고정한다(실제 현재 연도 의존 없음).
function FakeDate() {
  return {
    getFullYear: function () { return 2026; },
    getMonth: function () { return 0; },
    getDate: function () { return 15; }
  };
}
const sandbox = { Date: FakeDate };
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);

function label(value) {
  return sandbox.dateCell(value).label;
}

// 오늘 → HH:MM
if (label("2026-01-15T07:31:11") !== "07:31") {
  throw new Error("today must be HH:MM, got " + label("2026-01-15T07:31:11"));
}
// 올해의 다른 날 → MM.DD
if (label("2026-03-02T10:20:30") !== "03.02") {
  throw new Error("same-year day must be MM.DD, got " + label("2026-03-02T10:20:30"));
}
// 지난 해 → YYYY.MM.DD
if (label("2025-12-31T23:59:59") !== "2025.12.31") {
  throw new Error("previous-year day must show the year, got " + label("2025-12-31T23:59:59"));
}
// 다음 해 → YYYY.MM.DD
if (label("2027-01-01T00:00:00") !== "2027.01.01") {
  throw new Error("next-year day must show the year, got " + label("2027-01-01T00:00:00"));
}
// 다른 해지만 오늘과 같은 월일 → 연도 표시
if (label("2025-01-15T07:31:11") !== "2025.01.15") {
  throw new Error("other-year same month-day must show the year, got " + label("2025-01-15T07:31:11"));
}
// 잘못된·짧은 입력은 원문을 그대로 반환
if (label("2026-01") !== "2026-01") {
  throw new Error("short input must pass through, got " + label("2026-01"));
}
if (label("") !== "-") {
  throw new Error("empty input must be -, got " + label(""));
}
// title 은 전체 스탬프를 유지
const cell = sandbox.dateCell("2025-12-31T23:59:59");
if (cell.title !== "2025-12-31 23:59") {
  throw new Error("title must keep the full stamp, got " + cell.title);
}
""" % json.dumps(functions)
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_wide_aspect_split_view_css_and_js_contract():
    """Wide aspect ratios (>=600px landscape) use split view alongside >=1024px desktop."""
    css = _read("css", "browse.css")
    script = _read("js", "browse.js")

    assert "@media (min-width: 1024px), (min-width: 600px) and (orientation: landscape)" in css
    assert "@media (max-width: 599px), (max-width: 1023px) and (orientation: portrait)" in css
    assert ".br-workspace.has-tags.has-detail .br-tag-panel" in css
    assert "grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);" in css

    assert 'var SPLIT_MEDIA_QUERY = "(min-width: 1024px), (min-width: 600px) and (orientation: landscape)";' in script
    assert "function isSplitLayout()" in script
    assert "function syncDrawerScrollLock()" in script
    assert "bindLayoutSync();" in script


def test_wide_aspect_split_layout_executes_in_node():
    """isSplitLayout/isDrawer/syncDrawerScrollLock distinguish wide landscape vs narrow portrait."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the split-layout contract harness")

    script = _read("js", "browse.js")
    names = ("isSplitLayout", "isDrawer", "syncDrawerScrollLock")
    functions = "\n".join(
        [
            'var SPLIT_MEDIA_QUERY = "(min-width: 1024px), (min-width: 600px) and (orientation: landscape)";',
            *(_extract_function(script, name) for name in names),
        ]
    )
    harness = r"""
const vm = require("vm");
const classes = new Set();
const sandbox = {
  window: { innerWidth: 390, innerHeight: 844 },
  document: {
    body: {
      classList: {
        add: (c) => classes.add(c),
        remove: (c) => classes.delete(c)
      }
    }
  },
  state: { selected: { sourceId: "1", postId: "2" } }
};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);

// 1) 390x844 portrait phone -> drawer + lock scroll
if (sandbox.isSplitLayout() !== false || sandbox.isDrawer() !== true) {
  throw new Error("390x844 must be drawer");
}
sandbox.syncDrawerScrollLock();
if (!classes.has("br-lock-scroll")) throw new Error("portrait drawer must lock scroll");

// 2) 844x390 landscape phone -> split view + unlock scroll
sandbox.window.innerWidth = 844;
sandbox.window.innerHeight = 390;
if (sandbox.isSplitLayout() !== true || sandbox.isDrawer() !== false) {
  throw new Error("844x390 landscape must be split view");
}
sandbox.syncDrawerScrollLock();
if (classes.has("br-lock-scroll")) throw new Error("landscape split must unlock scroll");

// 3) 768x1024 portrait tablet -> drawer
sandbox.window.innerWidth = 768;
sandbox.window.innerHeight = 1024;
if (sandbox.isSplitLayout() !== false || sandbox.isDrawer() !== true) {
  throw new Error("768x1024 portrait must be drawer");
}

// 4) 1024x1280 wide desktop -> split view
sandbox.window.innerWidth = 1024;
sandbox.window.innerHeight = 1280;
if (sandbox.isSplitLayout() !== true || sandbox.isDrawer() !== false) {
  throw new Error("1024px+ must be split view");
}

// 5) 560x320 too-narrow landscape -> drawer
sandbox.window.innerWidth = 560;
sandbox.window.innerHeight = 320;
if (sandbox.isSplitLayout() !== false || sandbox.isDrawer() !== true) {
  throw new Error("<600px landscape must remain drawer");
}
""" % json.dumps(functions)
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_browse_topbar_scroll_reveal_contract():
    """Topbar wraps header/site-bar/toolbar and reveals again on scroll up."""
    html = _read("browse.html")
    css = _read("css", "browse.css")
    script = _read("js", "browse.js")

    assert 'class="br-topbar" id="brTopbar"' in html
    assert html.index('id="brTopbar"') < html.index('class="br-header"')
    assert html.index('class="br-toolbar"') < html.index('id="brWorkspace"')

    assert ".br-topbar {" in css
    assert "position: sticky;" in css
    assert ".br-topbar.is-hidden" in css
    assert ".br-topbar.is-floating" in css
    assert ".br-topbar.is-floating .br-site-bar" in css
    assert "background: transparent;" in css
    assert "--br-topbar-offset" in css
    assert "calc(var(--br-topbar-offset, 0px) + var(--sp-12))" in css

    assert "function computeTopbarState(" in script
    assert "function computeTopbarOffset(" in script
    assert "function bindTopbarScroll()" in script
    assert 'setProperty("--br-topbar-offset"' in script
    assert "bindTopbarScroll();" in script


def test_browse_topbar_scroll_state_executes_in_node():
    """computeTopbarState hides on scroll down past threshold and reveals on scroll up."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the topbar scroll contract harness")

    script = _read("js", "browse.js")
    functions = "\n".join(
        [
            "var TOPBAR_SCROLL_DELTA = 8;",
            "var TOPBAR_FLOAT_AT = 8;",
            _extract_function(script, "computeTopbarState"),
            _extract_function(script, "computeTopbarOffset"),
        ]
    )
    harness = r"""
const vm = require("vm");
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);

// 1) Near top -> visible, not floating
let s = sandbox.computeTopbarState(0, 0, false, 120, false);
if (s.hidden !== false || s.floating !== false) throw new Error("top must be visible");

// 2) Scroll down below threshold -> still visible, floating
s = sandbox.computeTopbarState(80, 0, false, 120, false);
if (s.hidden !== false || s.floating !== true) throw new Error("above threshold must stay visible");

// 3) Scroll down past threshold -> hidden
s = sandbox.computeTopbarState(200, 80, false, 120, false);
if (s.hidden !== true || s.floating !== true) throw new Error("scroll down past threshold must hide");

// 4) Tiny jitter while hidden -> stay hidden, preserve prev Y for accumulation
s = sandbox.computeTopbarState(196, 200, true, 120, false);
if (s.hidden !== true || s.nextLastY !== 200) throw new Error("small jitter must not toggle");

// 5) Continued scroll up past delta -> reveal immediately
s = sandbox.computeTopbarState(188, s.nextLastY, s.hidden, 120, false);
if (s.hidden !== false || s.floating !== true) throw new Error("scroll up must reveal topbar");

// 6) Locked visible (focus inside search/select or drawer open) -> never hide on scroll down
s = sandbox.computeTopbarState(400, 188, false, 120, true);
if (s.hidden !== false) throw new Error("locked topbar must remain visible");

// 7) Topbar offset reserves exact height while visible and collapses to 0 when hidden
if (sandbox.computeTopbarOffset(false, 174.6) !== 175) {
  throw new Error("visible topbar must report rounded height offset");
}
if (sandbox.computeTopbarOffset(true, 174.6) !== 0) {
  throw new Error("hidden topbar must report 0 offset");
}
""" % json.dumps(functions)
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------- Phase 4
# 추천(For You)·랜덤 정렬(세션 시드)과 «안 본 글» 필터의 프런트엔드 계약.


def test_feed_mode_controls_and_version_tokens():
    """browse.html: foryou·random 옵션, «새로 섞기»·«안 본 글» 버튼, 자산 버전."""
    html = _read("browse.html")
    assert '<option value="foryou">추천 (For You)</option>' in html
    assert '<option value="random">랜덤</option>' in html
    # 기존 4개 정렬은 그대로 남고, 새 옵션은 최신순 뒤에 붙는다.
    assert html.index('<option value="latest">최신순</option>') < html.index(
        '<option value="foryou">'
    )
    for value in ("views", "recommend", "comments"):
        assert '<option value="%s">' % value in html, value

    assert 'id="brShuffleBtn"' in html
    assert "br-shuffle-btn hidden" in html
    assert 'id="brUnseenBtn"' in html
    assert 'aria-pressed="false" title="아직 열지 않은 글만 보기"' in html

    # 두 버튼 모두 툴바 안, «새로고침» 앞에 있다(#brViewToggle 계약과 같은 순서 규칙).
    toolbar = html.index('class="br-toolbar"')
    refresh = html.index('id="brRefreshBtn"')
    assert toolbar < html.index('id="brShuffleBtn"') < refresh
    assert toolbar < html.index('id="brUnseenBtn"') < refresh

    # 독립 문서 자산 버전은 셸 캐시와 함께 올라간다.
    assert "js/api.js?v=109" in html
    assert "js/browse.js?v=16" in html
    assert "css/browse.css?v=13" in html
    worker = _read("sw.js")
    assert 'var SHELL_CACHE = "lafhvst-shell-v140";' in worker


def test_api_client_forwards_the_seed_query_parameter():
    """api.js 의 getBrowsePosts 가 seed 를 쿼리로 넘긴다(다음 페이지가 같은 순서)."""
    script = _read("js", "api.js")
    start = script.index("getBrowsePosts: function (options)")
    browse = script[start : script.index("getBrowsePost: function (sourceId, postId)")]
    assert "if (opts.seed) {" in browse
    assert 'params.push("seed=" + encodeURIComponent(opts.seed));' in browse
    # api.js 버전 토큰이 바뀌면 다른 페이지도 같이 올라가야 한다.
    for page in ("index.html", "posts.html", "recommend.html", "trash.html", "confirmed.html"):
        assert "js/api.js?v=109" in _read(page), page


def test_feed_mode_css_uses_existing_tokens():
    """새 UI 클래스는 browse.css 의 기존 토큰만 쓴다."""
    css = _read("css", "browse.css")
    for selector in (
        ".br-shuffle-btn",
        ".br-unseen-btn.is-active",
        ".br-reason-chip",
        ".br-board-row.is-seen",
        ".br-card.is-seen",
    ):
        assert selector in css, selector

    unseen = css[css.index(".br-unseen-btn.is-active") : css.index(".br-reason-chip")]
    assert "var(--accent)" in unseen
    assert "var(--accent-soft" in unseen
    seen = css[css.index(".br-card.is-seen {") :]
    assert "var(--muted)" in seen


def test_seed_and_seen_state_contract():
    """browse.js: 시드 상태·본 글 기록 상수·«안 본 글» 자동 보충 상한."""
    script = _read("js", "browse.js")
    assert 'var SEEN_STORAGE_KEY = "lafhvst-browse-seen-v1";' in script
    assert "var SEEN_MAX_ITEMS = 2000;" in script
    assert "var UNSEEN_AUTO_FILL_MAX = 3;" in script
    for name in (
        "isSeededSort",
        "generateSeed",
        "seenKey",
        "loadSeenMap",
        "saveSeenList",
        "markPostSeen",
        "isPostSeen",
        "visibleItems",
        "syncFeedControls",
        "toggleUnseenOnly",
        "shuffleFeed",
        "fillUnseen",
    ):
        assert "function " + name + "(" in script, name
    for field in (
        'seed: ""',
        "unseenOnly: false",
        "seenOrder: []",
        "seenMap: {}",
        "unseenFillCount: 0",
    ):
        assert field in script, field

    # load() 는 시드를 실어 보내고 서버가 돌려준 시드를 이어 쓴다.
    load = script[script.index("function load(reset)") : script.index("function loadSites()")]
    assert "seed: state.seed," in load
    assert "state.seed = result.seed;" in load
    assert "state.seed = generateSeed();" in load
    # 자동 보충은 상한 상수로만 멈춘다.
    assert "if (state.unseenFillCount >= UNSEEN_AUTO_FILL_MAX) {" in script
    assert "state.unseenFillCount += 1;" in script
    # 상세를 열면 본 글로 기록한다.
    open_detail = script[script.index("function openDetail(") : script.index("function closeDetail(")]
    assert "markPostSeen(sourceId, postId);" in open_detail

    # 정렬 변경은 시드를 버리고(load 가 새로 발급), 새로 섞기는 즉시 새 시드를 쓴다.
    assert 'state.seed = "";\n        closeDetailAndClearHash();' in script
    assert "state.seed = generateSeed();\n    state.unseenFillCount = 0;" in script


def test_seen_storage_and_unseen_filter_execute_in_node():
    """loadSeenMap/saveSeenList/markPostSeen/visibleItems 를 실제 코드로 검증한다."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the seen-post contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "seenKey",
        "loadSeenMap",
        "saveSeenList",
        "isPostSeen",
        "markPostSeen",
        "markRowsSeen",
        "visibleItems",
        "generateSeed",
        "isSeededSort",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    declarations = "\n".join(
        _extract_var(source, name) for name in ("SEEN_STORAGE_KEY", "SEEN_MAX_ITEMS")
    )
    seen_max = re.search(r"var SEEN_MAX_ITEMS = (\d+);", source)
    assert seen_max, "SEEN_MAX_ITEMS declaration not found"
    assert seen_max.group(1) == "2000"

    harness = r"""
const vm = require("vm");

function makeStorage(initial, options) {
  const opts = options || {};
  const data = Object.assign({}, initial || {});
  return {
    data: data,
    getItem: function (key) {
      if (opts.failGet) throw new Error("storage blocked");
      return Object.prototype.hasOwnProperty.call(data, key) ? data[key] : null;
    },
    setItem: function (key, value) {
      if (opts.failSet) throw new Error("storage blocked");
      data[key] = String(value);
    },
    removeItem: function (key) { delete data[key]; }
  };
}

const storage = makeStorage();
const sandbox = {
  state: { seenMap: {}, seenOrder: [], unseenOnly: false },
  window: { localStorage: storage, crypto: undefined },
  document: { querySelectorAll: function () { return []; } }
};
vm.createContext(sandbox);
vm.runInContext(DECLARATIONS_PLACEHOLDER, sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

const key = sandbox.SEEN_STORAGE_KEY;
if (key !== "lafhvst-browse-seen-v1") throw new Error("storage key mismatch: " + key);

// --- 1) 복원: 최근 순서 유지, 중복 제거 ---
storage.data[key] = JSON.stringify(["1:2", "1:2", "3:4"]);
let order = sandbox.loadSeenMap();
if (order.join(",") !== "1:2,3:4") throw new Error("order mismatch: " + order.join(","));
if (!sandbox.isPostSeen("1", "2") || sandbox.isPostSeen("9", "9")) {
  throw new Error("isPostSeen mismatch");
}
if (sandbox.seenKey(1, "2") !== "1:2") throw new Error("seenKey mismatch");

// --- 2) 깨진 JSON / 저장소 예외는 빈 기록으로 시작한다 ---
storage.data[key] = "{oops";
if (sandbox.loadSeenMap().length !== 0) throw new Error("broken JSON must reset the map");
sandbox.window.localStorage = makeStorage({}, { failGet: true });
if (sandbox.loadSeenMap().length !== 0) throw new Error("blocked storage must reset the map");

// --- 3) markPostSeen: 중복 없이 기록하고 즉시 저장 ---
sandbox.window.localStorage = storage;
delete storage.data[key];
sandbox.state.seenMap = {};
sandbox.state.seenOrder = [];
sandbox.markPostSeen(1, 7);
sandbox.markPostSeen(1, 7);
if (sandbox.state.seenOrder.join(",") !== "1:7") {
  throw new Error("markPostSeen must not duplicate: " + sandbox.state.seenOrder.join(","));
}
if (JSON.parse(storage.data[key]).join(",") !== "1:7") {
  throw new Error("markPostSeen must persist immediately");
}

// --- 4) 저장 실패(사생활 보호 모드)는 조용히 무시한다 ---
sandbox.window.localStorage = makeStorage({}, { failSet: true });
sandbox.markPostSeen(2, 8);
if (!sandbox.isPostSeen(2, 8)) throw new Error("in-memory record must survive a failed write");
sandbox.window.localStorage = storage;

// --- 5) 상한 2000건: 오래된 키부터 버린다 ---
sandbox.state.seenMap = {};
sandbox.state.seenOrder = [];
for (let i = 0; i < 2005; i += 1) sandbox.markPostSeen(1, i);
if (sandbox.state.seenOrder.length !== 2000) {
  throw new Error("seen order must cap at 2000, got " + sandbox.state.seenOrder.length);
}
if (sandbox.state.seenOrder[0] !== "1:5" || sandbox.state.seenOrder[1999] !== "1:2004") {
  throw new Error("cap must keep the newest keys: " + sandbox.state.seenOrder[0]);
}
if (sandbox.state.seenMap["1:0"] || !sandbox.state.seenMap["1:2004"]) {
  throw new Error("dropped keys must leave the lookup map");
}
if (JSON.parse(storage.data[key]).length !== 2000) {
  throw new Error("storage must keep at most 2000 keys");
}

// --- 6) 안 본 글 필터는 켜져 있을 때만 이미 본 글을 뺀다 ---
sandbox.state.seenMap = { "1:2": true };
sandbox.state.seenOrder = ["1:2"];
const items = [
  { source_id: 1, post_id: "2" },
  { source_id: 1, post_id: "3" }
];
sandbox.state.unseenOnly = false;
if (sandbox.visibleItems(items).length !== 2) throw new Error("filter off must keep every item");
sandbox.state.unseenOnly = true;
const filtered = sandbox.visibleItems(items);
if (filtered.length !== 1 || filtered[0].post_id !== "3") {
  throw new Error("filter on must drop seen items");
}
if (sandbox.visibleItems(null).length !== 0) throw new Error("null items must stay empty");

// --- 7) 시드: 매번 다른 값, 시드 기반 정렬 판정 ---
const seedA = String(sandbox.generateSeed());
const seedB = String(sandbox.generateSeed());
if (seedA === seedB) throw new Error("generateSeed must not repeat");
if (!/^[0-9a-z]+$/i.test(seedA)) throw new Error("unexpected seed format: " + seedA);
if (!sandbox.isSeededSort("foryou") || !sandbox.isSeededSort("random")) {
  throw new Error("foryou/random must be seeded sorts");
}
if (sandbox.isSeededSort("latest") || sandbox.isSeededSort("views")) {
  throw new Error("the original sorts must not be seeded");
}

console.log("All seen-post contract checks passed");
"""
    harness = harness.replace("DECLARATIONS_PLACEHOLDER", json.dumps(declarations))
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_feed_reason_chip_and_seen_class_execute_in_node():
    """foryou 정렬에서만 추천 이유 칩을, 이미 본 글에만 .is-seen 을 붙인다."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the feed-reason contract harness")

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
        "galleryCardHtml",
        "rowHtml",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    declarations = "\n".join(
        _extract_var(source, name) for name in ("RATING_LABEL", "METRIC_CHIPS")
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
const sandbox = {
  Date: FakeDate,
  state: { seenMap: { "1:7": true }, sort: "foryou" }
};
vm.createContext(sandbox);
vm.runInContext(DECLARATIONS_PLACEHOLDER, sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

const item = { source_id: 1, post_id: "7", title: "제목", feed_reason: "발굴" };
const card = sandbox.galleryCardHtml(item);
if (card.indexOf("is-seen") < 0) throw new Error("seen card lost .is-seen: " + card);
if (card.indexOf('br-reason-chip">발굴<') < 0) {
  throw new Error("reason chip missing on the card: " + card);
}
const row = sandbox.rowHtml(item);
if (row.indexOf("br-board-row is-seen") < 0) throw new Error("seen row lost .is-seen: " + row);
if (row.indexOf('br-reason-chip">발굴<') < 0) throw new Error("reason chip missing on the row: " + row);

// 안 본 글에는 .is-seen 이 없다.
const fresh = sandbox.galleryCardHtml({ source_id: 2, post_id: "7", title: "제목" });
if (fresh.indexOf("is-seen") >= 0) throw new Error("unseen card must not be marked");

// 다른 정렬에서는 추천 이유를 그리지 않는다(foryou 전용).
sandbox.state.sort = "latest";
const plain = sandbox.galleryCardHtml(item);
if (plain.indexOf("br-reason-chip") >= 0) {
  throw new Error("reason chip must be foryou-only: " + plain);
}
sandbox.state.sort = "foryou";

// feed_reason 은 외부 데이터라 이스케이프한다.
const xss = sandbox.rowHtml({ source_id: 1, post_id: "1", title: "t", feed_reason: "<b>x</b>" });
if (xss.indexOf("<b>x</b>") >= 0 || xss.indexOf("&lt;b&gt;") < 0) {
  throw new Error("feed_reason must be escaped: " + xss);
}

console.log("All feed-reason contract checks passed");
"""
    harness = harness.replace("DECLARATIONS_PLACEHOLDER", json.dumps(declarations))
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_seeded_load_and_unseen_fill_cap_execute_in_node():
    """load() 가 시드를 싣고, «안 본 글» 자동 보충이 3회에서 멈춘다."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the seeded-load contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = ("load", "generateSeed", "seenKey", "isPostSeen", "visibleItems", "fillUnseen")
    functions = "\n".join(_extract_function(source, name) for name in names)
    page_match = re.search(r"var PAGE = (\d+);", source)
    assert page_match, "PAGE declaration not found in browse.js"
    fill_match = re.search(r"var UNSEEN_AUTO_FILL_MAX = (\d+);", source)
    assert fill_match, "UNSEEN_AUTO_FILL_MAX declaration not found in browse.js"
    assert fill_match.group(1) == "3"

    harness = r"""
const vm = require("vm");
const PAGE = PAGE_VALUE_PLACEHOLDER;
const UNSEEN_AUTO_FILL_MAX = FILL_VALUE_PLACEHOLDER;

const state = {
  busy: false,
  loadSeq: 0,
  pending: null,
  offset: 0,
  items: [],
  total: 0,
  sources: [],
  selectedSites: [],
  site: "dcinside",
  sourceId: "",
  query: "",
  tag: "",
  sort: "random",
  seed: "",
  unseenOnly: false,
  seenOrder: [],
  seenMap: {},
  unseenFillCount: 0,
  limit: PAGE,
  layout: "board",
  loaded: false,
  stalled: false,
  selected: null
};

const apiCalls = [];
const fetchResolvers = [];
const sandbox = {
  PAGE: PAGE,
  UNSEEN_AUTO_FILL_MAX: UNSEEN_AUTO_FILL_MAX,
  state: state,
  byId: function () { return null; },
  window: {
    Promise: Promise,
    API: {
      getBrowsePosts: function (options) {
        apiCalls.push(options);
        return new Promise(function (resolve, reject) {
          fetchResolvers.push({ resolve: resolve, reject: reject });
        });
      }
    }
  },
  setListLoading: function () {},
  setListButtonsDisabled: function () {},
  resetInfiniteObserver: function () {},
  renderSourceOptions: function () {},
  syncShell: function () {},
  render: function () {},
  renderAppend: function () {},
  toast: function () {}
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

function tick() {
  return new Promise(function (resolve) { setTimeout(resolve, 0); });
}

function page(first, count, total, seedValue) {
  const items = [];
  for (let i = 0; i < count; i += 1) {
    items.push({ source_id: 1, post_id: String(first + i) });
  }
  return { items: items, total: total, sources: [], layout: "timeline", seed: seedValue };
}

(async function () {
  // --- 1) 시드 기반 정렬은 시드를 발급해 보내고, 응답 시드를 이어 쓴다 ---
  const first = sandbox.load(true);
  await tick();
  if (apiCalls.length !== 1) throw new Error("expected one request, got " + apiCalls.length);
  if (apiCalls[0].sort !== "random") throw new Error("sort must be forwarded");
  if (!apiCalls[0].seed) throw new Error("seeded sort must issue a seed");
  fetchResolvers[0].resolve({ items: [], total: 0, sources: [], seed: "srv123" });
  await first;
  await tick();
  if (state.seed !== "srv123") {
    throw new Error("the response seed must be kept: " + state.seed);
  }

  // --- 2) 시드 기반이 아닌 정렬은 시드를 싣지 않는다 ---
  state.sort = "latest";
  state.seed = "srv123";
  const second = sandbox.load(true);
  await tick();
  if (apiCalls[1].seed) throw new Error("latest must not send a seed: " + apiCalls[1].seed);
  fetchResolvers[1].resolve({ items: [], total: 0, sources: [] });
  await second;
  await tick();

  // --- 3) «안 본 글» 자동 보충은 UNSEEN_AUTO_FILL_MAX 회에서 멈춘다 ---
  state.sort = "random";
  state.seed = "seed-x";
  state.unseenOnly = true;
  state.loaded = true;
  state.items = [];
  state.total = 400;
  state.offset = 0;
  state.unseenFillCount = 0;
  state.seenMap = {};
  for (let i = 0; i < 400; i += 1) state.seenMap["1:" + i] = true;

  const before = fetchResolvers.length;
  sandbox.fillUnseen();
  await tick();
  for (let index = before; index < before + 10 && index < fetchResolvers.length; index += 1) {
    fetchResolvers[index].resolve(page(index * PAGE, PAGE, 400, "seed-x"));
    await tick();
    await tick();
    await tick();
  }
  const requests = fetchResolvers.length - before;
  if (requests !== UNSEEN_AUTO_FILL_MAX) {
    throw new Error("auto fill must stop after " + UNSEEN_AUTO_FILL_MAX + " pages, got " + requests);
  }
  if (state.unseenFillCount !== UNSEEN_AUTO_FILL_MAX) {
    throw new Error("fill counter mismatch: " + state.unseenFillCount);
  }
  if (state.items.length !== PAGE * UNSEEN_AUTO_FILL_MAX) {
    throw new Error("each fill must append one page, got " + state.items.length);
  }
  if (sandbox.visibleItems(state.items).length !== 0) {
    throw new Error("every auto-filled item was already seen");
  }
  // 보충 요청도 같은 시드로 이어 받는다(중복·누락 방지).
  for (let i = before; i < fetchResolvers.length; i += 1) {
    if (apiCalls[i].seed !== "seed-x") {
      throw new Error("fill request lost the seed: " + apiCalls[i].seed);
    }
  }
  if (apiCalls[before + 1].offset !== PAGE || apiCalls[before + 2].offset !== PAGE * 2) {
    throw new Error("fill offsets must follow items.length");
  }

  // --- 4) 필터를 끄면 이미 받은 목록이 그대로 보인다 ---
  state.unseenOnly = false;
  if (sandbox.visibleItems(state.items).length !== state.items.length) {
    throw new Error("filter off must restore every item");
  }

  console.log("All seeded-load contract checks passed");
})().catch(function (error) {
  console.error(error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    harness = harness.replace("PAGE_VALUE_PLACEHOLDER", page_match.group(1))
    harness = harness.replace("FILL_VALUE_PLACEHOLDER", fill_match.group(1))
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------- Phase 3
# 로컬 좋아요·북마크·숨김(피드백)과 취향 학습(«취향» 칩)의 프런트엔드 계약.


def test_feedback_filter_control_and_version_tokens():
    """browse.html: #brOnlySelect 4개 옵션 + 자산 버전 + 셸 캐시 동기화."""
    html = _read("browse.html")
    assert 'id="brOnlySelect"' in html
    assert 'aria-label="피드백 필터"' in html
    for value, label in (
        ("", "전체 보기"),
        ("liked", "좋아요"),
        ("bookmarked", "북마크"),
        ("hidden", "숨김 관리"),
    ):
        assert '<option value="%s">%s</option>' % (value, label) in html, label

    # 정렬 셀렉트 바로 뒤, 검색 입력 앞에 둔다.
    assert html.index('id="brSortSelect"') < html.index('id="brOnlySelect"')
    assert html.index('id="brOnlySelect"') < html.index('id="brSearchInput"')

    assert "js/api.js?v=109" in html
    assert "js/browse.js?v=16" in html
    assert "css/browse.css?v=13" in html
    worker = _read("sw.js")
    assert 'var SHELL_CACHE = "lafhvst-shell-v140";' in worker


def test_api_client_forwards_only_and_posts_feedback():
    """api.js: only 파라미터와 POST /api/browse/feedback."""
    script = _read("js", "api.js")
    browse = script[
        script.index("getBrowsePosts: function (options)") : script.index(
            "setBrowseFeedback: function (payload)"
        )
    ]
    assert "if (opts.only) {" in browse
    assert 'params.push("only=" + encodeId(opts.only));' in browse
    feedback = script[
        script.index("setBrowseFeedback: function (payload)") : script.index(
            "getSourcePostTags: function (id, limit)"
        )
    ]
    assert 'request("/api/browse/feedback", { method: "POST", body: payload || {} })' in feedback
    # api.js 토큰이 바뀌면 다른 페이지도 같이 올라가야 한다.
    for page in ("index.html", "posts.html", "recommend.html", "trash.html", "confirmed.html"):
        assert "js/api.js?v=109" in _read(page), page


def test_browse_js_feedback_state_and_bindings():
    """browse.js: only 상태·필터 바인딩·토글 핸들러·숨김 목록 제외."""
    script = _read("js", "browse.js")
    assert 'only: ""' in script
    for name in (
        "itemFeedback",
        "feedbackActionsHtml",
        "feedbackTarget",
        "sameFeedbackTarget",
        "feedbackItemIndex",
        "feedbackSource",
        "applyFeedback",
        "toggleFeedback",
        "bindFeedback",
    ):
        assert "function " + name + "(" in script, name
    assert "bindFeedback();" in script

    # load() 는 only 를 API 로 넘긴다.
    load = script[script.index("function load(reset)") : script.index("function loadSites()")]
    assert "only: state.only," in load

    # 툴바 필터 변경은 상세를 닫고 목록을 다시 받는다(소스·정렬과 같은 규칙).
    toolbar = script[
        script.index("function bindToolbar()") : script.index("function bindViewToggle()")
    ]
    assert 'byId("brOnlySelect")' in toolbar
    assert "state.only = String(only.value" in toolbar
    assert "closeDetailAndClearHash();" in toolbar
    assert "load(true);" in toolbar

    # 버튼 클릭은 캡처 단계에서 잡아 카드/행 열림으로 번지지 않게 한다.
    bind = script[script.index("function bindFeedback()") : script.index("function bindList()")]
    assert "[data-br-fb]" in bind
    assert "event.stopPropagation();" in bind
    assert "}, true);" in bind

    # 숨김은 visibleItems 가 걸러 내고, 상세 바 버튼은 «숨김/숨김 해제» 텍스트를 쓴다.
    visible = script[script.index("function visibleItems(") : script.index("function fillUnseen()")]
    assert "item.feedback && item.feedback.hidden" in visible
    assert 'state.only === "hidden"' in visible
    bar = script[script.index("function detailBarHtml(") : script.index("function boardDetailHtml(")]
    assert "feedbackActionsHtml(item, false)" in bar
    assert 'fb.hidden && !compact ? "숨김 해제" : "숨김"' in script


def test_feedback_css_uses_existing_tokens():
    """새 피드백 클래스는 browse.css 의 기존 토큰만 쓴다."""
    css = _read("css", "browse.css")
    for selector in (
        ".br-fb-actions {",
        ".br-fb-btn {",
        ".br-fb-btn.is-liked,",
        ".br-fb-btn.is-bookmarked {",
        ".br-fb-btn.is-hidden {",
        ".br-reason-chip.is-taste {",
    ):
        assert selector in css, selector

    start = css.index(".br-fb-actions {")
    block = css[start : css.index("@media (max-width: 767px)", start)]
    assert "var(--accent)" in block
    assert "var(--danger)" in block
    assert "var(--panel-2)" in block
    assert "var(--radius-pill)" in block
    # 상세 바 액션 줄 안에서는 오른쪽 자동 여백을 끈다.
    assert ".br-detail-actions .br-fb-actions {" in block
    assert ".br-col-title .br-fb-actions {" in block


def test_feedback_actions_and_toggle_execute_in_node():
    """feedbackActionsHtml/toggleFeedback: 낙관적 반영·확정·롤백·상세 닫기."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the feedback contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "esc",
        "itemFeedback",
        "feedbackActionsHtml",
        "feedbackTarget",
        "sameFeedbackTarget",
        "feedbackItemIndex",
        "feedbackSource",
        "applyFeedback",
        "toggleFeedback",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    harness = r"""
const vm = require("vm");

const posted = [];
const pending = [];
const renders = [];
const reRendered = [];
const toasts = [];
let closed = 0;

function makeButton(attrs) {
  return {
    getAttribute: function (name) {
      return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
    }
  };
}

const state = {
  items: [],
  detail: null,
  only: "",
  unseenOnly: false,
  selected: null
};

const sandbox = {
  state: state,
  window: {
    API: {
      setBrowseFeedback: function (payload) {
        posted.push(payload);
        return new Promise(function (resolve, reject) {
          pending.push({ resolve: resolve, reject: reject });
        });
      }
    }
  },
  render: function () { renders.push(1); },
  renderDetail: function (detail) { reRendered.push(detail); },
  requestCloseDetail: function () { closed += 1; },
  toast: function (message, type) { toasts.push([message, type]); }
};
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

function tick() {
  return new Promise(function (resolve) { setTimeout(resolve, 0); });
}

(async function () {
  // --- 1) feedback 이 없는 아이템(축소된 계약)도 예외 없이 세 버튼을 그린다 ---
  const empty = sandbox.feedbackActionsHtml({}, true);
  if (empty.indexOf('data-br-fb="liked"') < 0 ||
      empty.indexOf('data-br-fb="bookmarked"') < 0 ||
      empty.indexOf('data-br-fb="hidden"') < 0) {
    throw new Error("missing feedback buttons: " + empty);
  }
  if (empty.indexOf("is-liked") >= 0) throw new Error("empty item must not look liked");
  if (empty.indexOf('aria-pressed="false"') < 0) {
    throw new Error("aria-pressed must be false by default");
  }
  if (sandbox.feedbackActionsHtml(null, true).indexOf("br-fb-actions") < 0) {
    throw new Error("null item must still render the action group");
  }

  // --- 2) 눌린 상태는 클래스 + aria-pressed + 식별 속성으로 남는다 ---
  const liked = sandbox.feedbackActionsHtml(
    {source_id: 7, post_id: "9", site: "pixiv", feedback: {liked: true, bookmarked: true}},
    true
  );
  if (liked.indexOf("is-liked") < 0 || liked.indexOf("is-bookmarked") < 0) {
    throw new Error("active flags lost their classes: " + liked);
  }
  if (liked.indexOf('aria-pressed="true"') < 0) throw new Error("aria-pressed not raised");
  if (liked.indexOf('data-site="pixiv"') < 0) throw new Error("data-site missing");
  if (liked.indexOf('data-source-id="7"') < 0) throw new Error("data-source-id missing");
  if (liked.indexOf('data-post-id="9"') < 0) throw new Error("data-post-id missing");

  // --- 3) 숨김 라벨: 카드는 «숨김», 상세 바는 «숨김 해제» ---
  const detailBar = sandbox.feedbackActionsHtml({feedback: {hidden: true}}, false);
  if (detailBar.indexOf("is-compact") >= 0) throw new Error("detail bar must not be compact");
  if (detailBar.indexOf("숨김 해제") < 0) throw new Error("detail bar must offer 숨김 해제");
  if (detailBar.indexOf("is-hidden") < 0) throw new Error("hidden flag lost its class");
  const cardBar = sandbox.feedbackActionsHtml({feedback: {hidden: true}}, true);
  if (cardBar.indexOf("is-compact") < 0) throw new Error("card actions must be compact");
  if (cardBar.indexOf("숨김 해제") >= 0) {
    throw new Error("card actions must keep the short 숨김 label");
  }

  // --- 4) 낙관적 토글 → 서버 확정 ---
  state.items = [
    {source_id: 7, post_id: "9", site: "pixiv",
     feedback: {liked: false, bookmarked: false, hidden: false}}
  ];
  const likeButton = makeButton({
    "data-br-fb": "liked",
    "data-source-id": "7",
    "data-post-id": "9",
    "data-site": "pixiv"
  });
  sandbox.toggleFeedback(likeButton);
  if (!state.items[0].feedback.liked) throw new Error("like must apply optimistically");
  if (renders.length === 0) throw new Error("optimistic apply must redraw the list");
  if (posted.length !== 1) throw new Error("expected one POST, got " + posted.length);
  if (posted[0].liked !== true || posted[0].post_id !== "9") {
    throw new Error("payload mismatch: " + JSON.stringify(posted[0]));
  }
  if (posted[0].source_id !== 7) {
    throw new Error("source_id must be sent as a number: " + JSON.stringify(posted[0].source_id));
  }
  if (posted[0].site !== "pixiv") throw new Error("site must be forwarded");
  pending[pending.length - 1].resolve({
    site: "pixiv", post_id: "9", source_id: 7,
    liked: true, bookmarked: false, hidden: false
  });
  await tick();
  if (!state.items[0].feedback.liked) throw new Error("server confirmation dropped the like");

  // --- 5) 실패하면 되돌리고 토스트한다 ---
  const bookmarkButton = makeButton({
    "data-br-fb": "bookmarked",
    "data-source-id": "7",
    "data-post-id": "9",
    "data-site": "pixiv"
  });
  sandbox.toggleFeedback(bookmarkButton);
  if (!state.items[0].feedback.bookmarked) throw new Error("bookmark must apply optimistically");
  pending[pending.length - 1].reject(new Error("저장 실패"));
  await tick();
  if (state.items[0].feedback.bookmarked) throw new Error("failed toggle must roll back");
  if (!state.items[0].feedback.liked) throw new Error("rollback must keep the other flags");
  if (toasts.length !== 1 || toasts[0][1] !== "error") {
    throw new Error("failed toggle must toast an error: " + JSON.stringify(toasts));
  }

  // --- 6) 기본 목록에서 숨기면 그 글의 상세를 닫는다 ---
  state.detail = {
    source_id: 7, post_id: "9", site: "pixiv",
    feedback: {liked: true, bookmarked: false, hidden: false}
  };
  state.only = "";
  const hideButton = makeButton({
    "data-br-fb": "hidden",
    "data-source-id": "7",
    "data-post-id": "9",
    "data-site": "pixiv"
  });
  sandbox.toggleFeedback(hideButton);
  if (state.detail.feedback.hidden !== true) throw new Error("detail feedback not updated");
  if (state.items[0].feedback.hidden !== true) throw new Error("list feedback not updated");
  if (closed !== 1) throw new Error("hiding from the default list must close the detail");
  if (reRendered.length !== 1) throw new Error("open detail must be redrawn after the toggle");
  pending[pending.length - 1].resolve({
    site: "pixiv", post_id: "9", source_id: 7,
    liked: true, bookmarked: false, hidden: true
  });
  await tick();

  // --- 7) 숨김 관리 목록에서는 숨김을 풀어도 상세를 닫지 않는다 ---
  state.only = "hidden";
  const closedBefore = closed;
  const showButton = makeButton({
    "data-br-fb": "hidden",
    "data-source-id": "7",
    "data-post-id": "9",
    "data-site": "pixiv"
  });
  sandbox.toggleFeedback(showButton);
  if (state.items[0].feedback.hidden !== false) throw new Error("unhide must apply optimistically");
  if (closed !== closedBefore) {
    throw new Error("unhide in the hidden filter must keep the detail open");
  }
  pending[pending.length - 1].resolve({
    site: "pixiv", post_id: "9", source_id: 7,
    liked: true, bookmarked: false, hidden: false
  });
  await tick();

  // --- 8) 알 수 없는 버튼·API 부재는 조용히 무시한다 ---
  const before = posted.length;
  sandbox.toggleFeedback(makeButton({"data-br-fb": "unknown", "data-post-id": "9"}));
  sandbox.toggleFeedback(makeButton({"data-br-fb": "liked", "data-post-id": ""}));
  sandbox.window.API = undefined;
  sandbox.toggleFeedback(makeButton({"data-br-fb": "liked", "data-post-id": "9"}));
  if (posted.length !== before) throw new Error("unexpected POST for an unknown action");

  console.log("All feedback contract checks passed");
})().catch(function (error) {
  console.error(error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_hidden_feedback_rows_drop_from_the_list_execute_in_node():
    """visibleItems: 숨긴 글은 기본 목록에서 빠지고 «숨김 관리»에서만 남는다."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the hidden-feedback contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = ("seenKey", "isPostSeen", "visibleItems")
    functions = "\n".join(_extract_function(source, name) for name in names)
    harness = r"""
const vm = require("vm");
const state = { seenMap: {}, unseenOnly: false, only: "" };
const sandbox = { state: state };
vm.createContext(sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

const items = [
  {source_id: 1, post_id: "1", feedback: {hidden: false}},
  {source_id: 1, post_id: "2", feedback: {hidden: true}},
  {source_id: 1, post_id: "3"}
];
let shown = sandbox.visibleItems(items);
if (shown.length !== 2 || shown[0].post_id !== "1" || shown[1].post_id !== "3") {
  throw new Error("hidden row must drop from the default list: " +
    shown.map(function (i) { return i.post_id; }).join(","));
}

// 숨김 관리 필터에서는 숨긴 글만 남는다.
state.only = "hidden";
shown = sandbox.visibleItems(items);
if (shown.length !== 1 || shown[0].post_id !== "2") {
  throw new Error("hidden filter must keep only hidden rows");
}

// «안 본 글» 필터와 겹쳐도 각각 적용된다.
state.unseenOnly = true;
state.seenMap = { "1:2": true };
if (sandbox.visibleItems(items).length !== 0) {
  throw new Error("seen hidden row must drop from the hidden filter too");
}
state.seenMap = {};
state.unseenOnly = false;
state.only = "";
if (sandbox.visibleItems(items).length !== 2) throw new Error("filters must reset");
if (sandbox.visibleItems(null).length !== 0) throw new Error("null items must stay empty");

console.log("All hidden-feedback contract checks passed");
"""
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_taste_reason_chip_and_card_actions_execute_in_node():
    """feed_reason «취향» 은 .is-taste 로, 카드는 피드백 버튼을 함께 그린다."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the taste-chip contract harness")

    source = BROWSE_JS.read_text(encoding="utf-8")
    names = (
        "esc",
        "pad2",
        "fmtStamp",
        "todayKey",
        "dateCell",
        "authorLabel",
        "ratingBadge",
        "metricChipsHtml",
        "tagsHtml",
        "cardMediaBadge",
        "sitePillHtml",
        "itemFeedback",
        "feedbackActionsHtml",
        "galleryCardHtml",
        "rowHtml",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    declarations = "\n".join(
        _extract_var(source, name) for name in ("RATING_LABEL", "METRIC_CHIPS")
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
const sandbox = {
  Date: FakeDate,
  state: { seenMap: {}, sort: "foryou" }
};
vm.createContext(sandbox);
vm.runInContext(DECLARATIONS_PLACEHOLDER, sandbox);
vm.runInContext(FUNCTIONS_PLACEHOLDER, sandbox);

const taste = sandbox.galleryCardHtml(
  {source_id: 1, post_id: "7", title: "제목", feed_reason: "취향", feedback: {liked: true}}
);
if (taste.indexOf("br-reason-chip is-taste") < 0) {
  throw new Error("taste reason lost .is-taste: " + taste);
}
if (taste.indexOf('data-br-fb="liked"') < 0 || taste.indexOf("is-liked") < 0) {
  throw new Error("card must carry the feedback buttons: " + taste);
}
const tasteRow = sandbox.rowHtml(
  {source_id: 1, post_id: "7", title: "제목", feed_reason: "취향"}
);
if (tasteRow.indexOf("br-reason-chip is-taste") < 0) {
  throw new Error("board row lost the taste chip: " + tasteRow);
}
if (tasteRow.indexOf('data-br-fb="hidden"') < 0) {
  throw new Error("board row must carry the feedback buttons");
}

// 다른 이유(인기·발굴·최신·추천)는 채운 칩이 아니다.
const hot = sandbox.galleryCardHtml({source_id: 1, post_id: "7", title: "제목", feed_reason: "인기"});
if (hot.indexOf("is-taste") >= 0) throw new Error("only 취향 carries .is-taste: " + hot);
if (hot.indexOf('br-reason-chip">인기<') < 0) throw new Error("reason chip regressed: " + hot);

console.log("All taste-chip contract checks passed");
"""
    harness = harness.replace("DECLARATIONS_PLACEHOLDER", json.dumps(declarations))
    harness = harness.replace("FUNCTIONS_PLACEHOLDER", json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr

