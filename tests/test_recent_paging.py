"""최근 수집 위젯의 페이지 넘김.

배경: 위젯은 한 번에 18~60건만 그려서 그보다 오래된 게시물은 앱에서 볼 방법이 없었다.
"최근 수집"이 곧 접근 가능한 범위였고, 그 아래는 폴더 탐색기로 내려가야 했다.

계약:

- ``/api/home/recent`` 는 ``offset`` 을 받아 건너뛴 지점부터 같은 정렬로 돌려준다.
- 응답 ``total`` 은 목록과 같은 조건의 전체 건수다 — 프론트가 페이지 수를 계산해
  마지막 페이지에서 "다음"을 잠근다.
- 썸네일을 만들 수 없는 행(``source_id`` NULL)은 목록과 ``total`` 양쪽에서 빠진다.
  그런 행은 항상 404 라 타일 자리만 차지하고 페이지마다 예비분 재요청을 유발한다.
- 위젯 하단에 이전/다음 화살표가 있고, 첫 페이지에서 이전이 마지막 페이지에서 다음이
  잠긴다. 한 페이지뿐이면 화살표 줄 자체를 숨긴다.
- 정렬을 바꾸면 1페이지로 돌아간다(기준 자체가 바뀐다).
- 자동 갱신이나 ``Home.refresh`` 는 보던 페이지를 유지한다 — 30초마다 1페이지로 튀면
  이전 페이지를 읽을 수 없다.
"""

import re
from datetime import datetime, timedelta
from pathlib import Path

from core import database, models

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def _home_script():
    return _read("frontend", "js", "home.js")


def _session():
    return database.SessionLocal()


def _seed_posts(count):
    """게시물 ``count`` 건을 만들고 그 소스 id 를 돌려준다."""
    session = _session()
    try:
        # 지우기와 넣기를 같은 트랜잭션에 두면 유닛오브워크가 INSERT 를 먼저 보내
        # (site, post_id) 유니크 제약에 걸린다. 정리는 따로 커밋한다.
        for row in session.execute(models.select(models.PostIndex)).scalars().all():
            session.delete(row)
        session.commit()
        source = models.Source(
            name="페이지 소스",
            site="pixiv",
            key="paging",
            url="https://example.invalid/paging",
        )
        session.add(source)
        session.commit()
        base = datetime.now() - timedelta(days=1)
        for index in range(count):
            session.add(
                models.PostIndex(
                    source_id=source.id,
                    site="pixiv",
                    uploader_key="k%d" % index,
                    uploader_name="p%d" % index,
                    post_id="pg-%d" % index,
                    posted_at=base + timedelta(minutes=index),
                    collected_at=base + timedelta(minutes=index),
                    media_rel="%d.jpg" % index,
                )
            )
        session.commit()
        return source.id
    finally:
        session.close()


def test_home_recent_pages_with_offset(local_client):
    """offset 으로 넘기면 이전 페이지와 겹치지 않고 순서대로 이어진다."""
    _seed_posts(7)

    first = local_client.get(
        "/api/home/recent", params={"limit": 3, "offset": 0}
    ).json()
    second = local_client.get(
        "/api/home/recent", params={"limit": 3, "offset": 3}
    ).json()
    third = local_client.get(
        "/api/home/recent", params={"limit": 3, "offset": 6}
    ).json()

    assert first["total"] == 7
    assert first["offset"] == 0
    assert [item["uploader"] for item in first["items"]] == ["p6", "p5", "p4"]
    assert [item["uploader"] for item in second["items"]] == ["p3", "p2", "p1"]
    assert [item["uploader"] for item in third["items"]] == ["p0"]

    ids = [item["id"] for page in (first, second, third) for item in page["items"]]
    assert len(ids) == len(set(ids)) == 7, "페이지 사이에 같은 게시물이 겹치면 안 된다"


def test_offset_past_the_end_returns_empty_but_keeps_total(local_client):
    """마지막 페이지를 넘겨도 total 은 남는다 — 페이지 수 표기가 0 으로 무너지면 안 된다."""
    _seed_posts(4)

    beyond = local_client.get(
        "/api/home/recent", params={"limit": 3, "offset": 99}
    ).json()
    assert beyond["items"] == []
    assert beyond["total"] == 4


def test_negative_offset_is_clamped(local_client):
    _seed_posts(4)

    first = local_client.get(
        "/api/home/recent", params={"limit": 3, "offset": 0}
    ).json()
    negative = local_client.get(
        "/api/home/recent", params={"limit": 3, "offset": -5}
    ).json()
    assert negative["items"] == first["items"]


def test_rows_without_a_source_are_not_tiles(local_client):
    """소스가 끊긴(``source_id`` NULL) 고아 색인 행은 썸네일이 항상 404 다.

    그런 행이 타일 자리를 차지하면 페이지마다 빈 칸이 생기고, 위젯이 예비분을 받아
    메우느라 같은 페이지를 두 번 요청한다. 목록에서 빼고 ``total`` 에서도 뺀다.
    """
    _seed_posts(3)
    session = _session()
    try:
        session.add(
            models.PostIndex(
                site="dcinside",
                uploader_key="orphan",
                uploader_name="orphan",
                post_id="pg-orphan",
                posted_at=datetime.now(),
                collected_at=datetime.now(),
                media_rel="orphan.jpg",
                source_id=None,
            )
        )
        session.commit()
    finally:
        session.close()

    payload = local_client.get(
        "/api/home/recent", params={"limit": 10, "offset": 0}
    ).json()
    assert payload["total"] == 3, "썸네일을 만들 수 없는 행은 전체 건수에서 빠진다"
    assert all(item["source_id"] for item in payload["items"])


def test_api_forwards_offset():
    api = _read("frontend", "js", "api.js")
    assert '"&offset=" + (offset || 0)' in api


def test_widget_requests_the_page_window():
    script = _home_script()
    assert "state.recentPage * wanted" in script, "페이지 번호를 offset 으로 환산해야 한다"
    assert "getHomeRecent(fetchCount, state.recentSort, offset)" in script
    assert re.search(r"recentPage: 0", script), "페이지 상태가 있어야 한다"
    assert re.search(r"recentTotal: 0", script), "전체 건수를 담을 상태가 있어야 한다"


def test_pager_arrows_exist_and_lock_at_the_ends():
    html = _read("frontend", "index.html")
    for element_id in ("recentPager", "recentPrev", "recentNext", "recentPageMeta"):
        assert 'id="%s"' % element_id in html, "%s 가 위젯에 있어야 한다" % element_id
    script = _home_script()
    assert "prev.disabled = state.recentPage <= 0" in script
    assert "next.disabled = state.recentPage >= pages - 1" in script
    assert "pager.hidden = pages <= 1" in script, "한 페이지뿐이면 화살표 줄을 숨긴다"


def test_sort_change_returns_to_the_first_page():
    script = _home_script()
    assert "loadRecent(undefined, 0)" in script


def test_sort_is_a_single_toggle_button():
    """정렬은 버튼 하나로 뒤집는다.

    두 버튼을 늘어놓으면 헤더 폭을 다 먹고, 라벨과 메타가 같은 말을 두 번 한다
    ("18건 · 수집한 순"). 라벨이 곧 현재 기준이고 메타는 건수만 센다.
    """
    html = _read("frontend", "index.html")
    assert 'id="recentSortToggle"' in html
    assert 'id="recentSortLabel"' in html
    assert 'aria-pressed="false"' in html, "토글 상태를 보조기기에도 알려야 한다"
    assert "data-recent-sort" not in html, "두 버튼 묶음은 없어야 한다"
    script = _home_script()
    assert "state.recentSort === \"collected\" ? \"posted\" : \"collected\"" in script, \
        "한 버튼이 두 기준을 번갈아 가리켜야 한다"
    assert 'toggle.setAttribute("aria-pressed"' in script
    assert "state.recentSort = readRecentSort()" in script, "선택은 다음 방문까지 남는다"


def test_refresh_keeps_the_current_page():
    """페이지는 인자로만 바뀐다 — 갱신 호출이 1페이지로 되돌리면 이전 페이지를 못 읽는다."""
    script = _home_script()
    assert 'if (typeof page === "number" && page >= 0)' in script
    assert "recentPage = 0" not in script or "loadRecent(undefined, 0)" in script
