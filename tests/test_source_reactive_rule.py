"""Tests for source-linked reactive rules (SPEC Section 3 & 4, Worker 1)."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from core import browser_watcher, database, models, remote_access


# ---------------------------------------------------------------------------
# suggest_reactive_keywords
# ---------------------------------------------------------------------------


def test_suggest_keywords_twitter_skips_numeric_user_id():
    source = {
        "site": "twitter",
        "name": "GAMOU(gamou131)",
        "key": "1695494457855270912",
        "url": "https://x.com/gamou131",
    }
    keywords = models.suggest_reactive_keywords(source)
    assert keywords == ["gamou131", "GAMOU"]
    assert "1695494457855270912" not in keywords


def test_suggest_keywords_twitter_reserved_paths_and_fullwidth_parens():
    source = {
        "site": "twitter",
        "name": "ArtistName（my_handle）",
        "key": "1234567890123456789",
        "url": "https://twitter.com/intent/follow",
    }
    keywords = models.suggest_reactive_keywords(source)
    assert "intent" not in keywords
    assert "1234567890123456789" not in keywords
    assert keywords == ["my_handle", "ArtistName"]


def test_suggest_keywords_skips_urls_short_tokens_and_deduplicates():
    source = {
        "site": "naver",
        "name": "https://blog.naver.com/idohj",
        "key": "idohj",
        "url": "https://blog.naver.com/idohj",
    }
    assert models.suggest_reactive_keywords(source) == ["idohj"]

    short = {"site": "pixiv", "name": "A", "key": "b", "url": "https://www.pixiv.net/users/1"}
    assert models.suggest_reactive_keywords(short) == []

    dup = {
        "site": "twitter",
        "name": "Foo(FOO)",
        "key": "foo",
        "url": "https://x.com/foo",
    }
    assert models.suggest_reactive_keywords(dup) == ["foo"]


def test_suggest_keywords_caps_at_four_and_supports_orm_object():
    obj = models.Source(
        site="twitter",
        name="Alpha(beta) (gamma)",
        key="delta_key",
        url="https://x.com/epsilon",
    )
    keywords = models.suggest_reactive_keywords(obj)
    assert len(keywords) == 4
    assert keywords == ["epsilon", "beta", "gamma", "Alpha"]


# ---------------------------------------------------------------------------
# Schema / migration
# ---------------------------------------------------------------------------


def test_reactive_rules_schema_has_source_id_column_and_index():
    with database.engine.connect() as conn:
        cols = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(reactive_rules)")
        }
        indexes = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA index_list(reactive_rules)")
        }
    assert "source_id" in cols
    assert "ix_reactive_rules_source_id" in indexes


# ---------------------------------------------------------------------------
# CRUD & ON DELETE SET NULL
# ---------------------------------------------------------------------------


def _make_folder_and_source(session, *, name="GAMOU(gamou131)", key="1695494457855270912"):
    folder = models.Folder(name="TestFolder")
    session.add(folder)
    session.commit()
    session.refresh(folder)

    source = models.Source(
        folder_id=folder.id,
        site="twitter",
        name=name,
        key=key,
        url="https://x.com/gamou131",
    )
    session.add(source)
    session.commit()
    session.refresh(source)
    return folder, source


def test_source_reactive_rule_crud_and_on_delete_set_null():
    session = database.get_session()
    try:
        folder, source = _make_folder_and_source(session)

        assert models.get_reactive_rule_for_source(session, source.id) is None
        assert models.upsert_reactive_rule_for_source(session, 999999, {}) is None

        created = models.upsert_reactive_rule_for_source(session, source.id, {})
        assert created is not None
        assert created["source_id"] == source.id
        assert created["source_name"] == source.name
        assert created["site"] == "twitter"
        assert created["target_folder_id"] == folder.id
        assert created["is_active"] is True
        assert created["keyword_pattern"] == ["gamou131", "GAMOU"]

        fetched = models.get_reactive_rule_for_source(session, source.id)
        assert fetched["id"] == created["id"]

        updated = models.upsert_reactive_rule_for_source(
            session,
            source.id,
            {"keyword_pattern": "alpha, beta\ngamma", "is_active": False, "name": "Custom Rule"},
        )
        assert updated["id"] == created["id"]
        assert updated["name"] == "Custom Rule"
        assert updated["is_active"] is False
        assert updated["keyword_pattern"] == ["alpha", "beta", "gamma"]

        # Empty keyword_pattern falls back to suggested keywords
        reset_kw = models.upsert_reactive_rule_for_source(
            session, source.id, {"keyword_pattern": "   "}
        )
        assert reset_kw["keyword_pattern"] == ["gamou131", "GAMOU"]

        # Deleting the source keeps the rule with source_id=NULL (ON DELETE SET NULL)
        session.delete(source)
        session.commit()

        rule_after = models.get_reactive_rule(session, created["id"])
        assert rule_after is not None
        assert rule_after["source_id"] is None
        assert rule_after["source_name"] is None
        assert any(r["id"] == created["id"] for r in models.list_reactive_rules(session))

        # Cleanup
        assert models.delete_reactive_rule(session, created["id"]) is True
        assert models.delete_reactive_rule_for_source(session, source.id) == 0
    finally:
        session.close()


# ---------------------------------------------------------------------------
# browser_watcher._trigger_download integration
# ---------------------------------------------------------------------------


def test_trigger_download_prefers_source_directory_and_profile(monkeypatch, tmp_path):
    watcher = browser_watcher.BrowserWatcher()
    source_dir = str(tmp_path / "source-dir")
    captured = {}

    monkeypatch.setattr(
        browser_watcher,
        "_db_source_download_info",
        lambda sid: {
            "id": sid,
            "site": "twitter",
            "download_directory": source_dir,
            "effective_profile_id": 77,
            "effective_profile_group_id": None,
            "folder_id": 10,
        },
    )
    monkeypatch.setattr(
        browser_watcher,
        "_db_profile_by_id",
        lambda pid: {
            "id": pid,
            "name": "source-prof",
            "site": "twitter",
            "context_dir": str(tmp_path / "ctx"),
            "proxy_url": "http://127.0.0.1:8888",
            "cookie_path": str(tmp_path / "missing.txt"),
        },
    )
    monkeypatch.setattr(
        browser_watcher,
        "_db_folder_save_path",
        lambda fid: pytest.fail("folder fallback should not be called when source_dir exists"),
    )
    monkeypatch.setattr(
        browser_watcher,
        "_db_profile_for_site",
        lambda site: pytest.fail("site profile fallback should not be called when source profile exists"),
    )

    async def fake_run_gdl(url, directory, options=None):
        captured["url"] = url
        captured["directory"] = directory
        captured["options"] = list(options or [])
        return {"ok": True}

    monkeypatch.setattr(browser_watcher.gdl_executor, "run_gdl", fake_run_gdl)
    refresh_source_mock = AsyncMock()
    refresh_folder_mock = AsyncMock()
    monkeypatch.setattr(watcher, "_refresh_post_index_source", refresh_source_mock)
    monkeypatch.setattr(watcher, "_refresh_post_index", refresh_folder_mock)

    rule = {"id": 1, "name": "GAMOU", "source_id": 55, "target_folder_id": 10}

    async def _run():
        await watcher._trigger_download(
            rule, "https://x.com/gamou131/status/1", "twitter", "gamou131", "text"
        )
        await asyncio.sleep(0)

    asyncio.run(_run())

    assert captured["directory"] == source_dir
    assert any("http://127.0.0.1:8888" in opt for opt in captured["options"])
    refresh_source_mock.assert_awaited_once_with(55)
    refresh_folder_mock.assert_not_awaited()


# ---------------------------------------------------------------------------
# API endpoints & RBAC
# ---------------------------------------------------------------------------


def test_source_reactive_rule_api_crud_and_404(local_client):
    session = database.get_session()
    try:
        _, source = _make_folder_and_source(session, name="ApiArtist(api_art)")
        source_id = source.id
    finally:
        session.close()

    try:
        # 404 for unknown source
        assert local_client.get("/api/sources/999999/reactive-rule").status_code == 404
        assert local_client.post("/api/sources/999999/reactive-rule", json={}).status_code == 404

        # GET before creation returns rule=None + suggested_keywords
        resp = local_client.get(f"/api/sources/{source_id}/reactive-rule")
        assert resp.status_code == 200
        body = resp.json()
        assert body["source_id"] == source_id
        assert body["site"] == "twitter"
        assert body["rule"] is None
        assert "gamou131" in body["suggested_keywords"]
        assert "api_art" in body["suggested_keywords"]
        assert isinstance(body["watcher_running"], bool)

        # POST creates rule
        resp = local_client.post(
            f"/api/sources/{source_id}/reactive-rule",
            json={"keyword_pattern": ["api_art", "ApiArtist"]},
        )
        assert resp.status_code == 200
        created = resp.json()
        assert created["ok"] is True
        assert created["rule"]["source_id"] == source_id
        assert created["rule"]["keyword_pattern"] == ["api_art", "ApiArtist"]

        # GET returns created rule
        resp = local_client.get(f"/api/sources/{source_id}/reactive-rule")
        assert resp.status_code == 200
        assert resp.json()["rule"]["id"] == created["rule"]["id"]

        # DELETE removes rule
        resp = local_client.delete(f"/api/sources/{source_id}/reactive-rule")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "deleted": 1}

        # GET after delete returns rule=None
        resp = local_client.get(f"/api/sources/{source_id}/reactive-rule")
        assert resp.status_code == 200
        assert resp.json()["rule"] is None
    finally:
        session = database.get_session()
        try:
            models.delete_reactive_rule_for_source(session, source_id)
            src = session.get(models.Source, source_id)
            if src is not None:
                session.delete(src)
                session.commit()
        finally:
            session.close()


def test_source_reactive_rule_rbac(remote_client, monkeypatch):
    import server

    session = database.get_session()
    try:
        _, source = _make_folder_and_source(session, name="RbacArtist(rbac_art)")
        source_id = source.id
    finally:
        session.close()

    server.SETTINGS["remoteEnabled"] = True
    headers = {"Authorization": "Bearer test-view-token"}
    viewer_device = {"id": "dev-1", "name": "viewer-device", "role": "view", "scopes": ["view"]}
    monkeypatch.setattr(
        remote_access,
        "verify",
        lambda token: viewer_device if token == "test-view-token" else None,
    )

    try:
        # Unauthenticated remote requests denied
        assert remote_client.get(f"/api/sources/{source_id}/reactive-rule").status_code == 401
        assert remote_client.post(f"/api/sources/{source_id}/reactive-rule", json={}).status_code == 401
        assert remote_client.delete(f"/api/sources/{source_id}/reactive-rule").status_code == 401

        # View-only device can GET, cannot POST or DELETE
        assert remote_client.get(f"/api/sources/{source_id}/reactive-rule", headers=headers).status_code == 200
        assert (
            remote_client.post(f"/api/sources/{source_id}/reactive-rule", json={}, headers=headers).status_code
            == 403
        )
        assert remote_client.delete(f"/api/sources/{source_id}/reactive-rule", headers=headers).status_code == 403
    finally:
        session = database.get_session()
        try:
            models.delete_reactive_rule_for_source(session, source_id)
            src = session.get(models.Source, source_id)
            if src is not None:
                session.delete(src)
                session.commit()
        finally:
            session.close()
