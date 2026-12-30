"""확인완료 관리 페이지(`/confirmed`)의 계약.

설정 카드의 확인완료 묶음은 접힌 목록이라, 확인을 되돌리거나 휴지통으로 보관하려면
폭을 다 쓰는 문서가 낫다. 휴지통(`/trash`)과 같은 방식으로 독립 문서를 열되,
이 문서도 앱 셸(`index.html`)의 스크립트를 물려받지 못하므로 기기 토큰을 붙이는
공용 클라이언트(`js/api.js`)를 스스로 로드해야 한다 — 없으면 원격에서 `/api/sources`
가 401 이라 "확인완료한 소스가 없습니다" 로 보인다.
"""

import os

from tests.conftest import pair_device

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def _stopped_source(client, name, status="ENDED"):
    created = client.post("/api/sources", json={"name": name, "url": "https://example.com/" + name})
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    assert client.put(f"/api/sources/{source_id}", json={"status": status}).status_code == 200
    return source_id


def test_page_is_served_and_revalidated(local_client):
    response = local_client.get("/confirmed")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers.get("cache-control") == "no-cache", response.headers


def test_page_is_public_remotely_but_source_api_is_not(remote_client, local_client):
    """문서만 공개다 — 소스 목록·되돌리기·보관은 여전히 manage 스코프를 요구한다."""
    pair_device(local_client, remote_client)
    assert remote_client.get("/confirmed").status_code == 200
    assert remote_client.get("/api/sources").status_code == 401


def test_page_loads_the_shared_client_before_its_script():
    html = _read("confirmed.html")
    api_pos = html.find("js/api.js")
    assert api_pos > 0, "confirmed.html must load js/api.js"
    assert html.find("js/e2e.js") > 0, "confirmed.html must load js/e2e.js"
    assert html.find("js/confirmed-page.js") > api_pos
    assert "js/api.js?v=" in html
    assert "js/confirmed-page.js?v=" in html


def test_page_script_uses_the_shared_client():
    """페이지 스크립트가 자체 fetch 로 우회하면 원격에서 토큰이 빠진다."""
    script = _read("js", "confirmed-page.js")
    assert "window.API" in script
    assert "fetch(" not in script
    for call in ("getSources", "updateSource", "deleteSource", "revealSource"):
        assert "API." + call in script, call


def test_page_url_rule_is_borrowed_not_copied():
    """트위터 키 → x.com 규칙은 DB 목록(db.js)이 갖는다. 네 번째 사본을 만들지 않는다."""
    script = _read("js", "confirmed-page.js")
    assert "DBExplorer.sourceUrl" in script
    assert "x.com/i/user" not in script


def test_the_window_only_lists_sources_that_are_stopped_and_confirmed():
    """확인 도장만 남은 정상 소스나, 도장 없는 종료 소스는 이 창에 오지 않는다."""
    script = _read("js", "confirmed-page.js")
    assert 'item.status === "ENDED" || item.status === "DELETED"' in script
    assert "item.confirmed_at" in script


def test_revert_and_archive_stay_behind_one_question():
    """되돌리기는 묻지 않고, 휴지통 보관(DELETE)은 한 번 묻는다."""
    script = _read("js", "confirmed-page.js")
    assert "confirmed: false" in script
    assert "API.deleteSource" in script
    assert "window.confirm(" in script


def test_settings_card_opens_the_page_in_a_new_tab():
    html = _read("index.html")
    assert 'href="confirmed" target="_blank" rel="noopener"' in html
    assert 'href="trash" target="_blank" rel="noopener"' in html
    assert "source-status-foot" in html


def test_db_locate_is_a_deep_link_resolved_by_the_shell():
    """이 문서에는 앱 셸이 없어 DB 탭으로 직접 전환할 수 없다 — 부팅 딥링크로 넘긴다."""
    script = _read("js", "confirmed-page.js")
    assert '"./?source=' in script
    shell = _read("js", "app.js")
    assert "function applySourceDeepLink()" in shell
    assert "applySourceDeepLink();" in shell
    assert "DBExplorer.goToSource" in shell
    assert "URLSearchParams" in shell


def test_shell_cache_carries_the_new_document():
    worker = _read("sw.js")
    assert '"confirmed.html"' in worker
    assert '"js/confirmed-page.js"' in worker


def test_confirmed_html_tabs_bulk_bar_and_versions():
    html = _read("confirmed.html")
    assert "css/style.css?v=134" in html
    assert "js/db.js?v=128" in html
    assert "js/confirmed-page.js?v=5" in html
    assert 'data-tab="unconfirmed"' in html
    assert 'data-tab="confirmed"' in html
    assert 'id="confirmedBulkBar"' in html
    assert 'id="confirmedSelectAll"' in html
    assert 'id="confirmedSelectedCount"' in html
    assert 'id="confirmedBulkConfirm"' in html
    assert 'id="confirmedBulkRestore"' in html
    assert 'id="confirmedBulkUnconfirm"' in html
    assert 'id="confirmedBulkArchive"' in html


def test_confirmed_script_supports_tabs_bulk_and_shortcuts():
    script = _read("js", "confirmed-page.js")
    # Tabs & query param
    assert 'params.get("tab") === "confirmed"' in script
    assert "data-source-check" in script
    assert "data-source-confirm" in script
    assert "data-source-status-id" in script
    # Bulk actions
    for fn_id in (
        "confirmedBulkConfirm",
        "confirmedBulkRestore",
        "confirmedBulkUnconfirm",
        "confirmedBulkArchive",
    ):
        assert fn_id in script, fn_id
    # Keyboard shortcuts
    assert "keydown" in script
    assert "is-focused" in script
    assert "scrollIntoView" in script
    assert "ArrowDown" in script
    assert "ArrowUp" in script
    assert 'key === " "' in script
    assert 'lower === "o"' in script
    assert 'lower === "f"' in script
    assert 'lower === "c"' in script
    assert "isContentEditable" in script


def test_dashboard_reports_stopped_sources_summary(local_client):
    _stopped_source(local_client, "ended-unconf", status="ENDED")
    _stopped_source(local_client, "deleted-unconf", status="DELETED")
    conf_id = _stopped_source(local_client, "ended-conf", status="ENDED")
    assert local_client.put(f"/api/sources/{conf_id}", json={"confirmed": True}).status_code == 200
    conf_del_id = _stopped_source(local_client, "deleted-conf", status="DELETED")
    assert local_client.put(f"/api/sources/{conf_del_id}", json={"confirmed": True}).status_code == 200
    active_resp = local_client.post("/api/sources", json={"name": "still-active", "url": "https://example.com/active"})
    assert active_resp.status_code == 201, active_resp.text

    import server

    dash = server._build_dashboard()
    summary = dash.get("stopped_sources")
    assert summary == {
        "unconfirmed": 2,
        "confirmed": 2,
        "ended": 1,
        "deleted": 1,
    }, summary
