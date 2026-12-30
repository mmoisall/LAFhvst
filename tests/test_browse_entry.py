"""Phase 1 홈 진입 링크(`/browse`) 계약 고정.

frontend/index.html 의 최근 수집 도구 영역(`home-recent-tools`)에
`recommendOpenBtn` 옆으로 열람 페이지 링크가 존재하고, href/target/rel
속성이 Phase 1 계약과 일치하는지 고정한다.
"""

import re
from pathlib import Path

INDEX_HTML = Path(__file__).resolve().parent.parent / "frontend" / "index.html"

LINK_PATTERN = re.compile(
    r'<a\s+class="btn"\s+href="\./browse"\s+target="_blank"\s+rel="noopener">열람 페이지 ↗</a>'
)


def _recent_tools_section(html: str) -> str:
    match = re.search(
        r'<div class="home-recent-tools">.*?</div>\s*</div>', html, re.DOTALL
    )
    assert match, "home-recent-tools 영역을 index.html에서 찾을 수 없다"
    return match.group(0)


def test_browse_entry_link_exists_next_to_recommend_open_btn():
    html = INDEX_HTML.read_text(encoding="utf-8")
    section = _recent_tools_section(html)
    assert LINK_PATTERN.search(section), (
        "최근 수집 도구 영역에 <a class=\"btn\" href=\"./browse\" "
        "target=\"_blank\" rel=\"noopener\">열람 페이지 ↗</a> 링크가 없다"
    )
    assert section.index("recommendOpenBtn") < section.index('href="./browse"'), (
        "열람 페이지 링크는 recommendOpenBtn 뒤에 위치해야 한다"
    )


def test_browse_entry_link_href_target_rel_contract():
    html = INDEX_HTML.read_text(encoding="utf-8")
    section = _recent_tools_section(html)
    # recent tools 영역의 anchors 중 ./browse 를 가리키는 것만 계약 검증
    browse_anchors = re.findall(r"<a\b[^>]*href=\"\./browse\"[^>]*>", section)
    assert len(browse_anchors) == 1, "href=\"./browse\" 앵커가 정확히 1개여야 한다"
    tag = browse_anchors[0]
    assert 'target="_blank"' in tag, "target=_blank 계약 위반"
    assert 'rel="noopener"' in tag, "rel=noopener 계약 위반"
    assert 'class="btn"' in tag, "class=btn 계약 위반"
