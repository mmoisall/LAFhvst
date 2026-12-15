"""최근 수집 위젯이 빈 칸을 남기지 않는지(홈 타일).

배경: 타일 수가 18 로 고정돼 있었다. 그리드는 ``auto-fill`` 이라 넓은 화면에서 5열이
되는데 18칸은 4줄에 3칸만 차 마지막 줄에 빈자리 2개가 남았다. 썸네일이 404 인 행도
그대로 그려져 빈 상자(깨진 이미지)가 칸을 차지했다.

계약:

- 타일 수는 화면의 실제 열 수 배수로 올림해 요청한다(5열 → 20칸, 3열 → 18칸).
- 상한은 ``/api/home/recent`` 의 ``limit`` 클램프(60)와 같다 — 넘겨 요청해도 잘린다.
- 썸네일이 실패한 타일은 걷어내고, 미리 받아 둔 예비분으로 메운다. 예비분이 없고
  서버에 더 있으면 상한 안에서 한 번 더 크게 받아 다시 그린다.
- 응답이 요청보다 적으면(서버에 더 없음) 재요청하지 않는다 — 무한 왕복 방지.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def _home_script():
    return _read("frontend", "js", "home.js")


def test_recent_tiles_are_requested_in_whole_rows():
    """18 고정 요청이면 5열에서 마지막 줄이 빈다 — 열 배수로 올려 받아야 한다."""
    script = _home_script()
    assert "getHomeRecent(18," not in script, "타일 수를 18 로 고정하면 5열에서 빈 칸이 남는다"
    assert "RECENT_TILES = 18" in script
    assert "Math.ceil(RECENT_TILES / cols) * cols" in script, "행 배수 올림 계산이 있어야 한다"
    assert "getComputedStyle(box).gridTemplateColumns" in script, "열 수는 CSS 그리드에서 잰다"


def test_recent_tile_cap_matches_server_clamp():
    """위젯이 상한을 넘겨 요청하면 서버가 잘라 응답해 '더 없음' 판정이 어긋난다."""
    script = _home_script()
    match = re.search(r"RECENT_TILES_MAX = (\d+)", script)
    assert match, "RECENT_TILES_MAX 상수가 있어야 한다"
    front_cap = int(match.group(1))
    server = _read("server.py")
    clamp = re.search(r"def home_recent\(.*?\n\s*limit = max\(1, min\(int\(limit\), (\d+)\)\)", server, re.S)
    assert clamp, "home_recent 의 limit 클램프를 찾지 못했다"
    assert front_cap == int(clamp.group(1)), (front_cap, clamp.group(1))


def test_broken_thumbnail_is_replaced_by_the_next_item():
    """썸네일 실패를 방치하면 그 칸이 빈 상자로 남는다(스크린샷의 빈 타일)."""
    script = _home_script()
    assert 'img.addEventListener("error", function () {' in script
    assert "dropRecentTile(img)" in script
    assert 'tile.parentNode.removeChild(tile)' in script, "실패한 타일은 걷어내야 한다"
    assert "state.recentPool.shift()" in script, "예비분에서 다음 항목을 당겨 채운다"
    assert "reindexRecentTiles()" in script, "라이트박스 색인이 어긋나면 안 된다"


def test_recent_refetch_stops_when_server_has_no_more():
    """요청보다 적게 왔는데 또 요청하면 같은 목록을 무한히 다시 받는다."""
    script = _home_script()
    assert "state.recentExhausted = items.length < fetchCount" in script
    assert "!state.recentExhausted" in script
    assert "state.recentFetch < RECENT_TILES_MAX" in script


def test_recent_columns_change_refills_the_grid():
    """폭이 바뀌어 열 수가 달라지면 행 배수가 어긋난다 — 다시 채워야 한다."""
    script = _home_script()
    assert 'window.addEventListener("resize"' in script
    assert "recentTarget() === state.recentWanted" in script
