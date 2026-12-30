"""Tests for Track C-1 privacy-safe listing bundle export/import."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import server
from core import list_bundle, models, peer_sync, version
from tests.conftest import LOCAL_CLIENT

FORBIDDEN_KEYS = {
    "profile",
    "profiles",
    "profile_id",
    "profile_group_id",
    "cookie",
    "cookies",
    "token",
    "remote_token",
    "proxy_url",
    "context_dir",
    "save_path",
    "alt_paths",
    "cmb_paths",
    "download_directory",
    "config",
    "memo",
    "status_reason",
    "error_logs",
    "errors",
}


def _wipe_db() -> None:
    session = server._session()
    try:
        session.execute(delete(models.GdlErrorLog))
        session.execute(delete(models.Source))
        session.execute(delete(models.Folder))
        session.execute(delete(models.Profile))
        session.commit()
    finally:
        session.close()


@pytest.fixture()
def clean_db():
    _wipe_db()
    yield
    _wipe_db()


@pytest.fixture()
def client(clean_db):
    return TestClient(server.app, client=LOCAL_CLIENT)


def _assert_no_forbidden_keys(obj) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert k not in FORBIDDEN_KEYS, f"forbidden key leaked: {k}"
            _assert_no_forbidden_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_forbidden_keys(item)


def test_export_schema_v1_and_subtree(client):
    session = server._session()
    try:
        root_a = models.Folder(name="Artists", tag_list="illustrator, core")
        session.add(root_a)
        session.flush()
        sub_a = models.Folder(name="Core", parent_id=root_a.id, tag_list="fav")
        root_b = models.Folder(name="Other", tag_list="misc")
        session.add_all([sub_a, root_b])
        session.flush()

        s1 = models.Source(
            name="GAMOU",
            site="twitter",
            key="gamou131(1695494457855270912)",
            directory_key="1695494457855270912",
            url="https://x.com/gamou131",
            folder_id=sub_a.id,
            tag_list="furry, core",
        )
        s2 = models.Source(
            name="OtherArtist",
            site="pixiv",
            key="77777",
            directory_key="77777",
            url="https://www.pixiv.net/users/77777",
            folder_id=root_b.id,
            tag_list="anime",
        )
        session.add_all([s1, s2])
        session.commit()
        root_a_id = root_a.id
    finally:
        session.close()

    resp = client.get("/api/lists/export")
    assert resp.status_code == 200
    assert (
        resp.headers.get("content-disposition")
        == 'attachment; filename="lafhvst-list-v1.json"'
    )
    bundle = resp.json()
    assert set(bundle.keys()) == {
        "schema_version",
        "app_version",
        "exported_at",
        "folders",
        "sources",
    }
    assert bundle["schema_version"] == 1
    assert bundle["app_version"] == version.__version__
    assert isinstance(bundle["exported_at"], str) and bundle["exported_at"]

    for folder in bundle["folders"]:
        assert set(folder.keys()) == {"path", "tags"}
    for src in bundle["sources"]:
        assert set(src.keys()) == {
            "site",
            "key",
            "canonical_key",
            "url",
            "name",
            "folder_path",
            "tags",
        }
    assert [f["path"] for f in bundle["folders"]] == [
        "Artists",
        "Artists/Core",
        "Other",
    ]
    assert len(bundle["sources"]) == 2

    # Subtree export: starts at selected folder name
    sub_resp = client.get(f"/api/lists/export?folder_id={root_a_id}")
    assert sub_resp.status_code == 200
    sub_bundle = sub_resp.json()
    assert [f["path"] for f in sub_bundle["folders"]] == ["Artists", "Artists/Core"]
    assert len(sub_bundle["sources"]) == 1
    assert sub_bundle["sources"][0]["name"] == "GAMOU"
    assert sub_bundle["sources"][0]["folder_path"] == "Artists/Core"
    assert sub_bundle["sources"][0]["canonical_key"] == "1695494457855270912"

    # Missing folder returns 404
    missing_resp = client.get("/api/lists/export?folder_id=999999")
    assert missing_resp.status_code == 404


def test_export_privacy_zero_leak(client):
    secret_values = [
        "SECRET_COOKIE_DIR_XYZ987",
        "http://user:SUPER_SECRET_PASS@10.20.30.40:8080",
        "SECRET_ACCOUNT_KEY_555",
        "D:\\PRIVATE_ARCHIVE\\SAVE_ROOT_SECRET",
        "E:\\ALT_PATH_SECRET_DIR",
        "F:\\CMB_PATH_SECRET_DIR",
        "PRIVATE_FOLDER_MEMO_DO_NOT_LEAK",
        "PRIVATE_SOURCE_MEMO_DO_NOT_LEAK",
        "SECRET_CONFIG_TOKEN_ABC123",
        "SECRET_STATUS_REASON_XYZ",
        "SECRET_ERROR_LOG_TRACEBACK_999",
        "SECRET_REMOTE_PAIRING_TOKEN_777",
    ]

    session = server._session()
    try:
        profile = models.Profile(
            name="SecretProfile",
            site="twitter",
            context_dir="SECRET_COOKIE_DIR_XYZ987",
            proxy_url="http://user:SUPER_SECRET_PASS@10.20.30.40:8080",
            account_key="SECRET_ACCOUNT_KEY_555",
        )
        session.add(profile)
        session.flush()

        folder = models.Folder(
            name="PublicFolder",
            tag_list="safe",
            config=json.dumps(
                {
                    "save_path": "D:\\PRIVATE_ARCHIVE\\SAVE_ROOT_SECRET",
                    "alt_paths": ["E:\\ALT_PATH_SECRET_DIR"],
                    "cmb_paths": ["F:\\CMB_PATH_SECRET_DIR"],
                    "cookies": "SECRET_CONFIG_TOKEN_ABC123",
                    "remote_token": "SECRET_REMOTE_PAIRING_TOKEN_777",
                }
            ),
            memo="PRIVATE_FOLDER_MEMO_DO_NOT_LEAK",
            profile_id=profile.id,
        )
        session.add(folder)
        session.flush()

        source = models.Source(
            name="SafeArtist",
            site="twitter",
            key="safeartist(111222333)",
            directory_key="111222333",
            url="https://x.com/safeartist",
            folder_id=folder.id,
            tag_list="art",
            config=json.dumps(
                {
                    "save_path": "D:\\PRIVATE_ARCHIVE\\SAVE_ROOT_SECRET",
                    "alt_paths": ["E:\\ALT_PATH_SECRET_DIR"],
                    "cmb_paths": ["F:\\CMB_PATH_SECRET_DIR"],
                    "download_directory": "D:\\PRIVATE_ARCHIVE\\SAVE_ROOT_SECRET\\Safe",
                    "auth_token": "SECRET_CONFIG_TOKEN_ABC123",
                }
            ),
            memo="PRIVATE_SOURCE_MEMO_DO_NOT_LEAK",
            status_reason="SECRET_STATUS_REASON_XYZ",
            profile_id=profile.id,
        )
        session.add(source)
        session.flush()

        err = models.GdlErrorLog(
            source_id=source.id,
            profile_id=profile.id,
            folder_id=folder.id,
            level="ERROR",
            message="SECRET_ERROR_LOG_TRACEBACK_999",
            context="SECRET_REMOTE_PAIRING_TOKEN_777",
        )
        session.add(err)
        session.commit()
    finally:
        session.close()

    resp = client.get("/api/lists/export")
    assert resp.status_code == 200
    bundle = resp.json()
    _assert_no_forbidden_keys(bundle)

    raw_json = json.dumps(bundle, ensure_ascii=False)
    for secret in secret_values:
        assert secret not in raw_json, f"sensitive value leaked into export: {secret}"


def test_import_folder_tree_reuse_tag_merge_and_dedup(client):
    session = server._session()
    try:
        existing_root = models.Folder(name="Artists", tag_list="base")
        session.add(existing_root)
        session.flush()
        existing_source = models.Source(
            name="GAMOU",
            site="twitter",
            key="gamou131(1695494457855270912)",
            directory_key="1695494457855270912",
            url="https://x.com/gamou131",
            folder_id=existing_root.id,
            tag_list="existing",
        )
        session.add(existing_source)
        session.commit()
    finally:
        session.close()

    bundle = {
        "schema_version": 1,
        "folders": [
            {"path": "Artists", "tags": ["base", "merged"]},
            {"path": "Artists/Nested/Deep", "tags": ["deep-tag"]},
        ],
        "sources": [
            {
                "site": "twitter",
                "key": "gamou131(1695494457855270912)",
                "url": "https://x.com/gamou131",
                "name": "GAMOU",
                "folder_path": "Artists",
                "tags": ["furry"],
            },
            {
                "site": "pixiv",
                "key": "12345",
                "url": "https://www.pixiv.net/users/12345",
                "name": "taracod",
                "folder_path": "Artists/Nested/Deep",
                "tags": ["pixiv", "fav"],
            },
            {
                "site": "pixiv",
                "key": "12345",
                "url": "https://www.pixiv.net/users/12345",
                "name": "taracod dup",
                "folder_path": "Artists/Nested/Deep",
                "tags": ["dup"],
            },
            {
                "site": "unknown",
                "key": "bad",
                "url": "https://example.com/nope",
                "name": "BadSite",
                "folder_path": "Artists",
                "tags": [],
            },
        ],
    }

    with patch.object(server, "_start_collection") as mock_start:
        resp = client.post(
            "/api/lists/import",
            json={"bundle": bundle, "queue_now": True},
        )
    assert resp.status_code == 201
    data = resp.json()
    assert data["folders_reused"] == 1
    assert data["folders_created"] == 2
    assert len(data["created"]) == 1
    assert data["created"][0]["name"] == "taracod"
    assert len(data["skipped"]) == 3
    reasons = [item["reason"] for item in data["skipped"]]
    assert reasons == ["duplicate", "duplicate", "invalid"]
    assert data["queued"] == 1
    assert data["counts"] == {
        "created": 1,
        "skipped": 3,
        "folders_created": 2,
        "folders_reused": 1,
    }
    mock_start.assert_called_once_with([data["created"][0]["id"]])

    session = server._session()
    try:
        root = session.execute(
            select(models.Folder).where(models.Folder.name == "Artists")
        ).scalar_one()
        assert "base" in root.tag_list and "merged" in root.tag_list

        deep = session.execute(
            select(models.Folder).where(models.Folder.name == "Deep")
        ).scalar_one()
        assert "deep-tag" in deep.tag_list
        assert data["created"][0]["folder_id"] == deep.id
    finally:
        session.close()


def test_import_validation_errors(client):
    bad_ver = client.post(
        "/api/lists/import",
        json={"bundle": {"schema_version": 99, "sources": []}},
    )
    assert bad_ver.status_code == 400

    bool_ver = client.post(
        "/api/lists/import",
        json={"bundle": {"schema_version": True, "sources": []}},
    )
    assert bool_ver.status_code == 400

    missing_parent = client.post(
        "/api/lists/import",
        json={
            "bundle": {"schema_version": 1, "folders": [], "sources": []},
            "parent_folder_id": 999999,
        },
    )
    assert missing_parent.status_code == 400


def test_export_import_end_to_end_peer_sync_match(clean_db):
    session = server._session()
    try:
        folder = models.Folder(name="Shared", tag_list="core")
        session.add(folder)
        session.flush()

        s_twitter = models.Source(
            name="GAMOU",
            site="twitter",
            key="gamou131(1695494457855270912)",
            directory_key="1695494457855270912",
            url="https://x.com/gamou131",
            folder_id=folder.id,
            tag_list="furry",
        )
        s_pixiv = models.Source(
            name="taracod",
            site="pixiv",
            key="987654",
            directory_key="987654",
            url="https://www.pixiv.net/users/987654",
            folder_id=folder.id,
            tag_list="illust",
        )
        s_kemono = models.Source(
            name="KemonoCreator",
            site="kemono",
            key="patreon/user/42",
            directory_key="patreon/user/42",
            url="https://kemono.cr/patreon/user/42",
            folder_id=folder.id,
            tag_list="archive",
        )
        session.add_all([s_twitter, s_pixiv, s_kemono])
        session.commit()

        remote_items = peer_sync.local_sources(session)
        exported_bundle = list_bundle.export_listing_bundle(session)
    finally:
        session.close()

    # Simulate Kemono alias domain difference on import side
    for src in exported_bundle["sources"]:
        if src["site"] == "kemono":
            src["url"] = "https://pawchive.pw/patreon/user/42"

    # Wipe DB to simulate a completely clean peer instance
    _wipe_db()

    session = server._session()
    try:
        result = list_bundle.import_listing_bundle(session, exported_bundle)
        assert result["counts"]["created"] == 3
        assert result["counts"]["skipped"] == 0
        local_items = peer_sync.local_sources(session)
    finally:
        session.close()

    pairs, unmatched_local, unmatched_remote = peer_sync.match_sources(
        local_items, remote_items
    )
    assert len(pairs) == 3
    assert unmatched_local == []
    assert unmatched_remote == []
