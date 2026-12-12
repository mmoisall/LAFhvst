"""오프라인 셸 프리캐시 정합 테스트.

과거에는 `sw.js` 의 `SHELL_ASSETS` 가 16개(JS 8개)뿐인데 `index.html` 은 JS 20개를
불러, 오프라인에서 셸이 뜨는 순간 `modals.js`·`db.js`·`profiles.js` 등이 없어 부팅이
실패했다. 목록이 다시 어긋나지 않도록 index.html 의 실제 로드 목록과 비교한다.
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def _index_assets() -> set:
    html = _read("index.html")
    assets = set()
    for match in re.finditer(r'<script[^>]+src="([^"]+)"', html):
        assets.add(match.group(1).split("?")[0])
    for match in re.finditer(r'<link[^>]+href="([^"]+)"', html):
        href = match.group(1).split("?")[0]
        if href.endswith(".css"):
            assets.add(href)
    return assets


def _shell_assets() -> list:
    script = _read("sw.js")
    block = script.split("var SHELL_ASSETS = [", 1)[1].split("];", 1)[0]
    return re.findall(r'"([^"]*)"', block)


def test_every_index_asset_is_precached():
    missing = sorted(_index_assets() - set(_shell_assets()))
    assert not missing, "index.html 이 부르는데 프리캐시에 없는 자산: " + ", ".join(missing)


def test_precached_assets_exist_and_have_no_version_query():
    for asset in _shell_assets():
        if not asset:
            continue
        assert "?" not in asset, "프리캐시 키에 쿼리가 남으면 캐시 키가 어긋난다: " + asset
        path = os.path.join(FRONTEND, *asset.split("/"))
        assert os.path.exists(path), "프리캐시 목록에 없는 파일: " + asset


def test_shell_cache_busting_key_strips_query():
    script = _read("sw.js")
    assert "function shellCacheKey" in script
    assert "key.search = \"\";" in script
