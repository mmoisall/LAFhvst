"""Tests for Track B-1 bulk listing parser, preview/commit API, and dedup options."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import server
from core import bulk_listing, models
from tests.conftest import LOCAL_CLIENT


@pytest.fixture()
def clean_db():
    session = server._session()
    try:
        session.execute(delete(models.Source))
        session.execute(delete(models.Folder))
        session.commit()
    finally:
        session.close()
    yield
    session = server._session()
    try:
        session.execute(delete(models.Source))
        session.execute(delete(models.Folder))
        session.commit()
    finally:
        session.close()


@pytest.fixture()
def client(clean_db):
    return TestClient(server.app, client=LOCAL_CLIENT)


def _create_existing_source(**kwargs) -> dict:
    session = server._session()
    try:
        return models.create_source(session, kwargs)
    finally:
        session.close()


def test_parse_urls_text_trims_and_splits():
    text = """
    https://x.com/gamou131,
    https://www.pixiv.net/users/12345;
    (https://bsky.app/profile/alice.bsky.social)
    not-a-url
    """
    parsed = bulk_listing.parse_urls_text(text)
    urls = [item["url"] for item in parsed]
    assert urls == [
        "https://x.com/gamou131",
        "https://www.pixiv.net/users/12345",
        "https://bsky.app/profile/alice.bsky.social",
        "not-a-url",
    ]


def test_parse_bookmarks_html_nested_and_ignored_schemes():
    html = """
    <!DOCTYPE NETSCAPE-Bookmark-file-1>
    <DL><p>
      <DT><H3>Bookmarks Bar</H3>
      <DL><p>
        <DT><H3>Artists</H3>
        <DL><p>
          <DT><A HREF="https://x.com/gamou131">GAMOU</A>
          <DT><A HREF="javascript:void(0)">JS Link</A>
          <DT><A HREF="chrome://settings">Chrome</A>
          <DT><A HREF="about:blank">About</A>
          <DT><A HREF="file:///C:/temp/a.html">File</A>
          <DT><A HREF="data:text/plain;base64,SGk=">Data</A>
          <DT><H3>Pixiv</H3>
          <DL><p>
            <DT><A HREF="https://www.pixiv.net/users/99999">taracod</A>
          </DL><p>
        </DL><p>
      </DL><p>
    </DL><p>
    """
    parsed = bulk_listing.parse_bookmarks_html(html)
    assert len(parsed) == 2
    assert parsed[0] == {
        "url": "https://x.com/gamou131",
        "name": "GAMOU",
        "folder_path": "Bookmarks Bar/Artists",
        "tags": [],
    }
    assert parsed[1] == {
        "url": "https://www.pixiv.net/users/99999",
        "name": "taracod",
        "folder_path": "Bookmarks Bar/Artists/Pixiv",
        "tags": [],
    }


def test_preview_text_dedup_aliases_and_invalid(client):
    _create_existing_source(
        name="GAMOU",
        site="twitter",
        key="gamou131(1695494457855270912)",
        url="https://x.com/gamou131",
    )
    _create_existing_source(
        name="KemonoArtist",
        site="kemono",
        key="patreon/user/42",
        url="https://kemono.cr/patreon/user/42",
    )

    text = "\n".join(
        [
            "https://x.com/gamou131",
            "https://twitter.com/i/user/1695494457855270912",
            "https://pawchive.pw/patreon/user/42",
            "https://x.com/newartist",
            "https://twitter.com/newartist/",
            "https://example.com/about",
            "https://x.com/",
            "not-a-url",
        ]
    )
    resp = client.post("/api/sources/bulk/preview", json={"text": text})
    assert resp.status_code == 200
    body = resp.json()
    counts = body["counts"]
    assert counts["new"] == 1
    assert counts["duplicate"] == 2
    assert counts["invalid"] == 3
    assert counts["deduped_in_input"] == 2
    assert counts["total"] == 6

    by_url = {item["url"]: item for item in body["items"]}
    assert by_url["https://x.com/gamou131"]["status"] == "duplicate"
    assert by_url["https://x.com/gamou131"]["duplicate_of"]["name"] == "GAMOU"
    assert by_url["https://x.com/gamou131"]["reason"] == "이미 등록된 소스"
    assert by_url["https://pawchive.pw/patreon/user/42"]["status"] == "duplicate"
    assert by_url["https://pawchive.pw/patreon/user/42"]["duplicate_of"]["name"] == "KemonoArtist"
    assert by_url["https://x.com/newartist"]["status"] == "new"
    assert by_url["https://x.com/newartist"]["site"] == "twitter"
    assert by_url["https://x.com/newartist"]["canonical_key"] == "newartist"
    assert by_url["https://example.com/about"]["status"] == "invalid"
    assert by_url["https://example.com/about"]["reason"] == "지원하지 않는 사이트 URL"
    assert by_url["https://x.com/"]["status"] == "invalid"
    assert by_url["not-a-url"]["status"] == "invalid"


def test_preview_bundle_json(client):
    _create_existing_source(
        name="existing-pixiv",
        site="pixiv",
        key="12345",
        url="https://www.pixiv.net/users/12345",
    )
    bundle = {
        "schema_version": 1,
        "sources": [
            {
                "site": "pixiv",
                "key": "12345",
                "name": "Duplicate Pixiv",
                "folder_path": "Pixiv",
                "tags": ["art"],
            },
            {
                "url": "https://www.pixiv.net/users/67890",
                "name": "Fresh Pixiv",
                "folder_path": "Pixiv/New",
                "tags": ["sketch", "color"],
            },
        ],
    }
    resp = client.post("/api/sources/bulk/preview", json={"bundle": bundle})
    assert resp.status_code == 200
    body = resp.json()
    assert body["counts"] == {
        "total": 2,
        "new": 1,
        "duplicate": 1,
        "invalid": 0,
        "deduped_in_input": 0,
    }
    assert body["items"][0]["status"] == "duplicate"
    assert body["items"][1]["status"] == "new"
    assert body["items"][1]["name"] == "Fresh Pixiv"
    assert body["items"][1]["folder_path"] == "Pixiv/New"
    assert body["items"][1]["tags"] == ["sketch", "color"]


def test_commit_bulk_sources_applies_folder_tags_skips_dups_and_queues(client, monkeypatch):
    existing = _create_existing_source(
        name="Existing",
        site="pixiv",
        key="111",
        url="https://www.pixiv.net/users/111",
    )
    session = server._session()
    try:
        folder = models.Folder(name="BulkFolder")
        session.add(folder)
        session.commit()
        session.refresh(folder)
        folder_id = folder.id
    finally:
        session.close()

    queued_calls: list[list[int]] = []

    def fake_start_collection(ids, overrides=None, scheduled=False):
        queued_calls.append(list(ids))
        return {"ok": True, "started": []}

    monkeypatch.setattr(server, "_start_collection", fake_start_collection)

    resp = client.post(
        "/api/sources/bulk",
        json={
            "items": [
                {"url": "https://www.pixiv.net/users/111", "name": "Dup DB"},
                {"url": "https://www.pixiv.net/users/222", "name": "New One", "tag_list": ["solo"]},
                {"url": "https://www.pixiv.net/users/222", "name": "Dup Batch"},
                {"url": "https://x.com/brandnew", "name": "Twitter New"},
                {"url": "https://example.com/nope", "name": "Bad Site"},
            ],
            "folder_id": folder_id,
            "tag_list": ["batch", "2026"],
            "queue_now": True,
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["counts"] == {"created": 2, "skipped": 3}
    assert body["queued"] == 2

    created = body["created"]
    assert [c["name"] for c in created] == ["New One", "Twitter New"]
    assert all(c["folder_id"] == folder_id for c in created)
    assert "batch" in created[0]["tag_list"]
    assert "2026" in created[0]["tag_list"]
    assert "solo" in created[0]["tag_list"]
    assert created[0]["directory_key"] == "222"
    assert created[0]["folder_name"] == "pixiv - 222"
    assert created[1]["directory_key"] == "brandnew"
    assert queued_calls == [[created[0]["id"], created[1]["id"]]]

    skipped = body["skipped"]
    assert skipped[0]["reason"] == "duplicate"
    assert skipped[0]["duplicate_of"]["id"] == existing["id"]
    assert skipped[1]["reason"] == "duplicate"
    assert skipped[1]["duplicate_of"]["id"] == created[0]["id"]
    assert skipped[2]["reason"] == "invalid"


def test_commit_bulk_sources_rolls_back_on_error(clean_db, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("forced failure")

    real_create = bulk_listing._create_source_in_txn
    calls = {"n": 0}

    def flaky_create(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            return boom()
        return real_create(*args, **kwargs)

    monkeypatch.setattr(bulk_listing, "_create_source_in_txn", flaky_create)

    session = server._session()
    try:
        with pytest.raises(RuntimeError, match="forced failure"):
            bulk_listing.commit_bulk_sources(
                session,
                [
                    {"url": "https://www.pixiv.net/users/333", "name": "First"},
                    {"url": "https://www.pixiv.net/users/444", "name": "Second"},
                ],
            )
        rows = session.execute(select(models.Source)).scalars().all()
        assert rows == []
    finally:
        session.close()


def test_single_create_source_on_duplicate_modes(client):
    first = client.post(
        "/api/sources",
        json={
            "name": "GAMOU",
            "site": "twitter",
            "key": "gamou131(1695494457855270912)",
            "url": "https://x.com/gamou131",
        },
    )
    assert first.status_code == 201
    first_id = first.json()["id"]
    assert "duplicate_warning" not in first.json()

    # on_duplicate="error" -> 409 Conflict
    err_resp = client.post(
        "/api/sources",
        json={
            "name": "GAMOU dup",
            "site": "twitter",
            "url": "https://twitter.com/gamou131",
            "on_duplicate": "error",
        },
    )
    assert err_resp.status_code == 409
    assert err_resp.json()["detail"]["duplicate_of"]["id"] == first_id

    # on_duplicate="return_existing" -> returns existing with duplicate=True
    ret_resp = client.post(
        "/api/sources",
        json={
            "name": "GAMOU dup",
            "site": "twitter",
            "url": "https://x.com/i/user/1695494457855270912",
            "on_duplicate": "return_existing",
        },
    )
    assert ret_resp.status_code == 201
    assert ret_resp.json()["id"] == first_id
    assert ret_resp.json()["duplicate"] is True

    # default on_duplicate="allow" -> creates and attaches duplicate_warning
    allow_resp = client.post(
        "/api/sources",
        json={
            "name": "GAMOU allowed dup",
            "site": "twitter",
            "url": "https://x.com/gamou131",
        },
    )
    assert allow_resp.status_code == 201
    allow_body = allow_resp.json()
    assert allow_body["id"] != first_id
    assert allow_body["duplicate_warning"] == {
        "id": first_id,
        "site": "twitter",
        "name": "GAMOU",
    }
