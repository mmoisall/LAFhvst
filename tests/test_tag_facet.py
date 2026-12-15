"""DB 뷰 태그 facet — 배선 계약(동작은 tests/ui_tag_filter.test.js 가 본다).

예전에는 태그 칩을 누르면 검색창에 태그 이름을 넣었다. 그 방식은 부분 일치라서
``region:kr`` 의 ``kr`` 이 이름·메모까지 걸리고, 두 태그를 함께 좁힐 수 없다.
facet 은 ``effective_tags``(상속 포함)의 정확 일치로 걸고 제외도 받는다.
"""

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_filter_bar_sits_between_status_bar_and_list():
    markup = _read("index.html")

    bar_at = markup.index('id="dbTagFilters"')
    assert markup.rfind('id="dbStatusBar"', 0, bar_at) > 0
    assert markup.index('id="explorerMainView"') > bar_at


def test_chip_click_filters_instead_of_filling_the_search_box():
    script = _read("js", "db.js")

    assert "function matchesTagFilter(item)" in script
    assert "function toggleTagFilter(name, exclude)" in script
    assert "function renderTagFilters()" in script
    assert 'toggleTagFilter(chip.dataset.tag, event.altKey || event.shiftKey)' in script
    # 예전 동작(검색창 덮어쓰기)이 남아 있으면 두 방식이 서로를 덮어쓴다.
    assert 'byId("dbSearchInput").value = chip.dataset.tag' not in script
    # 상태는 아이템(폴더·소스)이 아니라 뷰 상태에 있다.
    assert "tagFilter: { include: [], exclude: [] }" in script
    assert "renderTagFilters();" in script


def test_filter_bar_styles_are_defined():
    style = _read("css", "style.css")

    for token in (".db-tag-filters {", ".db-tag-filter,", ".db-tag-filter.is-excluded {",
                  ".db-tag-filter-clear {", ".db-tag-filter-label {"):
        assert token in style, token
