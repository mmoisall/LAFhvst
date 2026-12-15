"""휴지통 관리 페이지(`/trash`)의 계약.

설정 카드의 목록은 접힌 드롭다운이라 백업을 훑고 복원하기엔 좁다. 폭을 다 쓰는
독립 문서를 `/trash` 로 열되, 이 문서도 앱 셸(`index.html`)의 스크립트를 물려받지
못하므로 기기 토큰을 붙이는 공용 클라이언트(`js/api.js`)를 스스로 로드해야 한다
(없으면 원격에서는 `/api/trash` 가 401 이라 "백업이 없다"로 보인다).
"""

import os

from tests.conftest import pair_device

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_page_is_served_and_revalidated(local_client):
    response = local_client.get("/trash")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers.get("cache-control") == "no-cache", response.headers


def test_page_is_public_remotely_but_trash_api_is_not(remote_client, local_client):
    """문서만 공개다 — 백업 목록·복원은 여전히 manage 스코프(기기 토큰)를 요구한다."""
    pair_device(local_client, remote_client)
    assert remote_client.get("/trash").status_code == 200
    assert remote_client.get("/api/trash").status_code == 401


def test_page_loads_the_shared_client_before_its_script():
    html = _read("trash.html")
    api_pos = html.find("js/api.js")
    assert api_pos > 0, "trash.html must load js/api.js"
    assert html.find("js/e2e.js") > 0, "trash.html must load js/e2e.js"
    assert html.find("js/trash-page.js") > api_pos, "js/api.js must load before js/trash-page.js"
    assert "js/api.js?v=" in html
    assert "js/trash-page.js?v=" in html


def test_page_script_uses_the_shared_client():
    """페이지 스크립트가 자체 fetch 로 우회하면 원격에서 토큰이 빠진다."""
    script = _read("js", "trash-page.js")
    assert "window.API" in script
    assert "fetch(" not in script
    for call in ("getTrash", "restoreTrash", "deleteTrash"):
        assert "API." + call in script, call


def test_settings_card_opens_the_page_in_a_new_tab():
    """카드 하단 버튼은 앵커다(PWA 새 탭·데스크톱 창의 새 창 경로를 그대로 탄다)."""
    html = _read("index.html")
    assert 'href="trash" target="_blank" rel="noopener"' in html
    assert "source-status-foot" in html


def test_permanent_delete_asks_first():
    """복원은 되돌릴 수 있지만 영구 삭제는 되돌릴 수 없다 — 확인 없이 지우지 않는다."""
    script = _read("js", "trash-page.js")
    assert "window.confirm(" in script
    assert 'data-trash-action="restore"' in script
    assert 'data-trash-action="delete"' in script
