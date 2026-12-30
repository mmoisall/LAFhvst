"""booru·episode 프런트엔드 레이아웃(/browse) 계약 테스트.

Phase 3 프런트엔드(js/browse.js·css/browse.css·browse.html)의 계약을 고정한다:

1) booru: 카테고리별 태그 패널(#brTagPanel) · 태그 필터(tag 상태·API 전달·해제) ·
   썸네일 그리드 카드 · 카테고리별 태그를 보여주는 상세.
2) episode: 회차 카드(comic/episode/title/date·썸네일) · 세로 스크롤 미디어
   뷰어가 있는 상세 · "목록으로" 버튼 · 이전/다음 내비게이션 유지.
3) 기존 board/timeline/gallery 렌더와 라이트박스·소스 편집 계약을 깨지 않는다.

서버를 기동하거나 DB에 접근하지 않는다. 렌더 함수는 Node VM에서 실제 코드를
실행하고, 문서·CSS·연결 계약은 소스에서 직접 검증한다.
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


def test_booru_episode_render_functions_execute_in_node():
    """Render functions produce the booru/episode markup with escaping intact."""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        pytest.skip("Node.js is required for the browser-function contract harness")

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
        "timelineCardHtml",
        "episodeTitle",
        "episodeCardHtml",
        "cardHtml",
        "isThumbnailMediaUrl",
        "isVideoMedia",
        "mediaHtml",
        "commentAuthor",
        "commentText",
        "commentsHtml",
        "tagCategoryLabel",
        "collectTagGroups",
        "tagGroupsHtml",
        "booruDetailHtml",
        "episodeDetailHtml",
        "sourceEditHref",
        "detailBarHtml",
    )
    functions = "\n".join(_extract_function(source, name) for name in names)
    declarations = "\n".join(
        _extract_var(source, name)
        for name in (
            "VIDEO_EXT",
            "MAX_DEPTH",
            "RATING_LABEL",
            "METRIC_CHIPS",
            "TAG_CATEGORY_LABEL",
            "TAG_GROUP_CAP",
        )
    )
    harness = r"""
const vm = require("vm");
// 가짜 Date: 오늘을 2026-01-15 로 고정해 dateCell 이 실제 날짜에 의존하지 않게 한다.
function FakeDate() {
  return {
    getFullYear: function () { return 2026; },
    getMonth: function () { return 0; },
    getDate: function () { return 15; }
  };
}
const sandbox = {
  Date: FakeDate,
  state: { items: [], tag: "", layout: "board" },
  window: { location: { pathname: "/browse" } }
};
vm.createContext(sandbox);
vm.runInContext(%s, sandbox);
vm.runInContext(%s, sandbox);

// --- episodeTitle: comic · N화 — 부제, 빈 메타는 #post_id 폴백 ---
const t1 = sandbox.episodeTitle({comic: "꿈의 기업", episode: "1", title: "프롤로그", post_id: "1"});
if (t1 !== "꿈의 기업 · 1화 — 프롤로그") throw new Error("episodeTitle mismatch: " + t1);
const t2 = sandbox.episodeTitle({comic: "", episode: "", title: "", post_id: "42"});
if (t2 !== "#42") throw new Error("episodeTitle fallback mismatch: " + t2);
const t3 = sandbox.episodeTitle({comic: "만화", episode: "", title: "본편", post_id: "7"});
if (t3 !== "만화 — 본편") throw new Error("episodeTitle no-episode mismatch: " + t3);

// --- cardHtml dispatch: booru·episode 카드는 기존 레이아웃을 침범하지 않는다 ---
sandbox.state.layout = "booru";
const booruCard = sandbox.cardHtml({source_id: 1, post_id: "9", title: "t", tags: [], thumbnail: ""});
if (booruCard.indexOf("br-card-booru") < 0) throw new Error("booru card class missing");
sandbox.state.layout = "episode";
const epCard = sandbox.cardHtml({source_id: 1, post_id: "9", comic: "C", episode: "2", title: "T", tags: []});
if (epCard.indexOf("br-card-episode") < 0) throw new Error("episode card class missing");
if (epCard.indexOf("C · 2화 — T") < 0) throw new Error("episode card title missing: " + epCard);
sandbox.state.layout = "gallery";
if (sandbox.cardHtml({source_id: 1, post_id: "1"}).indexOf("br-card-gallery") < 0) {
  throw new Error("gallery card regressed");
}
sandbox.state.layout = "timeline";
if (sandbox.cardHtml({source_id: 1, post_id: "1"}).indexOf("br-card-timeline") < 0) {
  throw new Error("timeline card regressed");
}

// 동적 텍스트는 esc() 로 이스케이프된다.
sandbox.state.layout = "episode";
const xss = sandbox.cardHtml({source_id: 1, post_id: "1", comic: "<script>alert(1)</script>", episode: "", title: ""});
if (xss.indexOf("<script>") >= 0 || xss.indexOf("&lt;script&gt;") < 0) {
  throw new Error("episode card did not escape the comic field");
}

// --- collectTagGroups: 카테고리별 집계, 카테고리 발명 금지 ---
sandbox.state.items = [
  {tags: ["anthro", "woobin94"], tag_groups: {general: ["anthro"], artist: ["woobin94"]}},
  {tags: ["hi_res"], tag_groups: {general: ["hi_res"]}}
];
const groups = sandbox.collectTagGroups();
const keys = groups.map(function (g) { return g.key; }).sort();
if (keys.join(",") !== "artist,general") throw new Error("tag group keys mismatch: " + keys);
const artist = groups.filter(function (g) { return g.key === "artist"; })[0];
if (artist.label !== "작가" || artist.tags.join(",") !== "woobin94") {
  throw new Error("artist group mismatch: " + JSON.stringify(artist));
}
// 매핑에 없는 카테고리 키는 원문을 라벨로 쓴다.
sandbox.state.items = [{tags: ["x"], tag_groups: {uploader: ["x"]}}];
const g2 = sandbox.collectTagGroups();
if (g2[0].label !== "uploader") throw new Error("unknown category must keep its raw key");

// 평면 태그만 있는 기록(빈 tag_groups): 카테고리를 지어내지 않고 라벨 없는 한 묶음.
sandbox.state.items = [{tags: ["b", "a"], tag_groups: {}}];
const g3 = sandbox.collectTagGroups();
if (g3.length !== 1 || g3[0].key !== "" || g3[0].label !== "" || g3[0].tags.join(",") !== "a,b") {
  throw new Error("flat-only fallback mismatch: " + JSON.stringify(g3));
}
sandbox.state.items = [];
if (sandbox.collectTagGroups().length !== 0) throw new Error("empty items must give no groups");

// --- tagGroupsHtml (상세): 클릭 가능한 카테고리별 태그 버튼 ---
const tg = sandbox.tagGroupsHtml({tag_groups: {artist: ["woobin94"], general: ["anthro"]}});
if (tg.indexOf('data-br-tag="woobin94"') < 0 || tg.indexOf("작가") < 0) {
  throw new Error("tagGroupsHtml missing tag buttons or category label");
}
if (sandbox.tagGroupsHtml({tag_groups: {}}) !== "") {
  throw new Error("empty tag_groups must render no categories");
}
if (sandbox.tagGroupsHtml({}) !== "") throw new Error("missing tag_groups must render nothing");

// --- booruDetailHtml: 카테고리별 태그 + 기존 메타·미디어·본문 ---
const bd = sandbox.booruDetailHtml({
  source_id: 1, post_id: "100", layout: "booru",
  author: {name: "AverageFurryPoster", id: "1000794", ip: ""},
  title: "", body: "post description", date: "2026-01-01T00:00:00",
  rating: "questionable", sensitive: false, likes: 110, comment_total: 0,
  tags: ["anthro"], tag_groups: {artist: ["woobin94"]},
  media: [{index: 0, name: "a.jpg", url: "/api/post-records/1/100/media/0"}],
  has_record: true
});
if (bd.indexOf('data-br-tag="woobin94"') < 0) throw new Error("booru detail missing categorized tags");
if (bd.indexOf("br-media-img") < 0) throw new Error("booru detail missing media");
if (bd.indexOf("post description") < 0) throw new Error("booru detail missing body");
if (bd.indexOf("주의") < 0) throw new Error("booru detail missing rating chip");
// 평면 태그만 있는 상세는 카테고리 헤더를 지어내지 않는다.
const bdFlat = sandbox.booruDetailHtml({
  source_id: 1, post_id: "1", author: {}, tag_groups: {}, tags: ["a"], media: [], has_record: false
});
if (bdFlat.indexOf("br-tag-cat") >= 0) throw new Error("flat-only booru detail invented a category");

// --- episodeDetailHtml: 세로 스크롤 뷰어(이미지·동영상 안전 처리 유지) ---
const ed = sandbox.episodeDetailHtml({
  source_id: 1, post_id: "1", layout: "episode",
  comic: "꿈의 기업", episode: "1", title: "프롤로그",
  author: {name: "문지현", id: "", ip: ""}, date: "2016-11-14T10:56:18",
  media: [
    {index: 0, name: "1.jpg", url: "/api/post-records/1/1/media/0"},
    {index: 1, name: "2.mp4", url: "/api/post-records/1/1/media/1"}
  ],
  has_record: true
});
if (ed.indexOf("br-episode-viewer") < 0) throw new Error("episode detail missing vertical viewer");
if (ed.indexOf("br-media-img") < 0 || ed.indexOf("<video") < 0) {
  throw new Error("episode viewer must keep image+video handling");
}
if (ed.indexOf("꿈의 기업 · 1화 — 프롤로그") < 0) throw new Error("episode detail title mismatch");

// 썸네일 엔드포인트 방어는 뷰어에서도 유지된다(동영상이 되지 않는다).
const edThumb = sandbox.episodeDetailHtml({
  source_id: 1, post_id: "2", layout: "episode", author: {},
  media: [{index: 0, name: "movie.mp4", url: "/api/posts/7/thumbnail"}],
  has_record: false
});
if (edThumb.indexOf("<video") >= 0) throw new Error("thumbnail endpoint became a video");

// --- detailBarHtml: episode 만 "목록으로" 버튼, 소스 편집 링크는 유지 ---
sandbox.window.location.pathname = "/browse";
const barBack = sandbox.detailBarHtml({prev: null, next: null}, "", 42, true);
if (barBack.indexOf("data-br-back") < 0) throw new Error("episode bar must have a back-to-list button");
const barNoBack = sandbox.detailBarHtml({prev: null, next: null}, "", 42);
if (barNoBack.indexOf("data-br-back") >= 0) throw new Error("non-episode bar must not have a back button");
if (barNoBack.indexOf('href="./?source=42&amp;edit=1"') < 0) {
  throw new Error("source edit link regressed");
}
""" % (json.dumps(declarations), json.dumps(functions))
    result = subprocess.run(
        [node, "-e", harness], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_tag_filter_and_layout_wiring_contracts():
    """load() 는 tag 를 API 에 전달하고, 사이트 전환·렌더·바인딩 계약을 고정한다."""
    script = _read("js", "browse.js")

    # load() 는 API.getBrowsePosts({tag}) 로 태그 필터를 전달한다.
    load = script[script.index("function load(reset)") : script.index("function loadSites()")]
    assert "tag: state.tag" in load

    # state 는 태그 필터를 갖고, 사이트를 옮기면 booru 전용 필터를 해제한다.
    assert 'tag: ""' in script
    select = script[
        script.index("function selectSite(site)") : script.index(
            "// -------------------------------------------------------------- wiring"
        )
    ]
    assert 'state.tag = "";' in select

    # 태그 패널·필터 액션·바인딩이 연결되어 있다.
    assert "function collectTagGroups()" in script
    assert "function renderTagPanel()" in script
    assert "function renderTagFilterChip()" in script
    assert "function applyTagFilter(tag)" in script
    assert "function clearTagFilter()" in script
    assert "function bindTagPanel()" in script
    assert "bindTagPanel();" in script
    assert "data-br-tag-clear" in script
    assert "data-br-back" in script

    # render() 는 목록과 함께 태그 패널·활성 태그 칩을 refres한다.
    render = script[script.index("function render()") : script.index("function markSelected()")]
    assert "renderTagPanel();" in render
    assert "renderTagFilterChip();" in render

    # 상세 디스패치는 board/feed 를 유지하고 booru·episode 만 분기한다.
    detail = script[
        script.index("function renderDetail(detail)") : script.index(
            "function isCurrentDetailRequest"
        )
    ]
    assert 'detail.layout === "booru"' in detail
    assert 'detail.layout === "episode"' in detail
    assert "feedDetailHtml(detail)" in detail
    assert "boardDetailHtml(detail)" in detail


def test_browse_html_and_css_layout_contracts():
    """browse.html 은 태그 패널을 갖고 캐시 버전 토큰·라이트박스는 변하지 않는다."""
    html = _read("browse.html")
    css = _read("css", "browse.css")

    # 태그 패널 컨테이너가 workspace 안에 있다.
    assert 'id="brTagPanel"' in html
    assert html.index('id="brTagPanel"') < html.index('id="brStage"')

    # Independent page asset tokens must stay in sync with the shell cache.
    assert "js/browse.js?v=16" in html
    assert "css/browse.css?v=13" in html

    # 공유 라이트박스 마크업은 posts.html 과 동일해야 한다.
    assert _lightbox_markup(html) == _lightbox_markup(_read("posts.html"))

    # CSS: booru 그리드·태그 패널·episode 뷰어 셀렉터와 390px 안전 그리드 패턴.
    assert '.br-stage[data-preset="booru"] .br-cards' in css
    assert "minmax(min(160px, 100%), 1fr)" in css
    assert ".br-tag-panel" in css
    assert ".br-tag-btn" in css
    assert ".br-workspace.has-tags.has-detail" in css
    assert ".br-card-episode" in css
    assert ".br-episode-viewer" in css
