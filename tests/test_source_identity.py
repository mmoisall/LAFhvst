"""Tests for Track A: canonical source identity, immutable folders, and peer sync."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import delete

from core import database, models, peer_sync, source_identity
from core.models import Source


@pytest.fixture()
def session():
    db = database.SessionLocal()
    db.execute(delete(models.GdlErrorLog))
    db.execute(delete(Source))
    db.execute(delete(models.Folder))
    db.commit()
    try:
        yield db
    finally:
        db.execute(delete(models.GdlErrorLog))
        db.execute(delete(Source))
        db.execute(delete(models.Folder))
        db.commit()
        db.close()


# ------------------------------------------------------------------ normalization
def test_canonical_site_aliases_and_url_inference():
    assert source_identity.canonical_site("x") == "twitter"
    assert source_identity.canonical_site("x.com") == "twitter"
    assert source_identity.canonical_site("twitter.com") == "twitter"
    assert source_identity.canonical_site("bsky") == "bluesky"
    assert source_identity.canonical_site("e926") == "e621"
    assert source_identity.canonical_site("e926.net") == "e621"
    assert source_identity.canonical_site("kemono.cr") == "kemono"
    assert source_identity.canonical_site("kemono.su") == "kemono"
    assert source_identity.canonical_site("kemono.party") == "kemono"
    assert source_identity.canonical_site("pawchive.pw") == "kemono"
    assert source_identity.canonical_site(None, url="https://x.com/gamou131") == "twitter"
    assert source_identity.canonical_site("", url="https://www.pixiv.net/users/12345") == "pixiv"
    assert source_identity.canonical_site("", url="https://kemono.cr/fanbox/user/999") == "kemono"
    assert source_identity.canonical_site("", url="https://e926.net/posts?tags=yuio") == "e621"


def test_twitter_identity_handle_change_and_cross_format():
    old_id = source_identity.canonical_identity("twitter", key="old_handle(1695494457855270912)")
    new_id = source_identity.canonical_identity("x.com", key="new_handle(1695494457855270912)")
    url_id = source_identity.canonical_identity(
        "twitter", url="https://x.com/i/user/1695494457855270912"
    )
    dir_id = source_identity.canonical_identity(
        "twitter", key="someone", directory_key="1695494457855270912"
    )
    assert old_id == new_id == url_id == dir_id == ("twitter", "1695494457855270912")

    handle_only = source_identity.canonical_identity("twitter", key="@Gamou131/")
    assert handle_only == ("twitter", "gamou131")

    match_keys = source_identity.canonical_identities_for_match(
        "twitter", key="gamou131(1695494457855270912)"
    )
    assert match_keys == {
        ("twitter", "1695494457855270912"),
        ("twitter", "gamou131"),
    }


def test_pixiv_bluesky_e621_kemono_dcinside_normalization():
    # Pixiv
    assert source_identity.canonical_identity("pixiv", key="12345/") == ("pixiv", "12345")
    assert source_identity.canonical_identity(
        None, url="https://www.pixiv.net/users/12345"
    ) == ("pixiv", "12345")

    # Bluesky
    assert source_identity.canonical_identity("bluesky", key="@Mochiri.bsky.social/") == (
        "bluesky",
        "mochiri.bsky.social",
    )
    assert source_identity.canonical_identity(
        "bsky", url="https://bsky.app/profile/did:plc:AbC123/"
    ) == ("bluesky", "did:plc:abc123")
    bsky_matches = source_identity.canonical_identities_for_match(
        "bluesky", key="mochiri.bsky.social"
    )
    assert ("bluesky", "mochiri.bsky.social") in bsky_matches
    assert ("bluesky", "mochiri") in bsky_matches

    # e621 / e926
    assert source_identity.canonical_identity(
        "e621", url="https://e621.net/posts?tags=Dragon+Order%3AScore"
    ) == ("e621", "dragon order:score")
    assert source_identity.canonical_identity(
        "e926", url="https://e926.net/posts?tags=dragon%20order:score"
    ) == ("e621", "dragon order:score")
    assert source_identity.canonical_identity("e621", key="  Dragon   Order:Score ") == (
        "e621",
        "dragon order:score",
    )

    # Kemono aliases
    k1 = source_identity.canonical_identity(
        "kemono", url="https://kemono.cr/fanbox/user/12345"
    )
    k2 = source_identity.canonical_identity(
        "kemono", url="https://pawchive.pw/Fanbox/user/12345/posts"
    )
    k3 = source_identity.canonical_identity(
        "kemono.su", url="https://kemono.su/fanbox/user/12345/"
    )
    k4 = source_identity.canonical_identity(
        "kemono.party", key="/fanbox/user/12345/"
    )
    assert k1 == k2 == k3 == k4 == ("kemono", "fanbox/user/12345")

    # DCInside
    assert source_identity.canonical_identity(
        "dcinside", url="https://gall.dcinside.com/mgallery/board/lists/?id=Furry"
    ) == ("dcinside", "furry")
    assert source_identity.canonical_identity(
        "dcinside", url="https://gallog.dcinside.com/UserABC/posting"
    ) == ("dcinside", "gallog/userabc")


def test_immutable_folder_name_rules():
    assert source_identity.immutable_folder_name("twitter", "12345") is None
    assert source_identity.immutable_folder_name("x.com", "12345") is None
    assert source_identity.immutable_folder_name("pixiv", None) is None
    assert source_identity.immutable_folder_name("pixiv", "12345") == "pixiv - 12345"
    assert (
        source_identity.immutable_folder_name("kemono.cr", "fanbox/user/12345")
        == "kemono - fanbox_user_12345"
    )


def test_canonical_directory_key_prefers_twitter_numeric_id():
    assert (
        source_identity.canonical_directory_key(
            "twitter", key="gamou131(1695494457855270912)"
        )
        == "1695494457855270912"
    )
    assert (
        source_identity.canonical_directory_key(
            "twitter", key="gamou131", directory_key="1695494457855270912"
        )
        == "1695494457855270912"
    )
    assert (
        source_identity.canonical_directory_key(
            "pixiv", key="999", directory_key="legacy_dir"
        )
        == "legacy_dir"
    )


# ------------------------------------------------------------------ models.py
def test_create_source_infers_site_key_and_sets_immutable_folder(session, tmp_path):
    folder = models.Folder(name=str(tmp_path), parent_id=None)
    session.add(folder)
    session.commit()

    pixiv = models.create_source(
        session,
        {
            "url": "https://www.pixiv.net/users/12345",
            "name": "작가A",
            "folder_id": folder.id,
        },
    )
    assert pixiv["site"] == "pixiv"
    assert pixiv["key"] == "12345"
    assert pixiv["directory_key"] == "12345"
    assert pixiv["canonical_key"] == "12345"
    assert pixiv["folder_name"] == "pixiv - 12345"
    assert os.path.basename(pixiv["download_directory"]) == "pixiv - 12345"

    # Renaming does not change download_directory
    renamed = models.update_source(session, pixiv["id"], {"name": "작가B"})
    assert renamed["folder_name"] == "pixiv - 12345"
    assert os.path.basename(renamed["download_directory"]) == "pixiv - 12345"

    # Explicit folder_name is preserved
    pinned = models.create_source(
        session,
        {
            "site": "pixiv",
            "key": "67890",
            "url": "https://www.pixiv.net/users/67890",
            "name": "Custom",
            "folder_name": "pixiv - custom-pin",
            "folder_id": folder.id,
        },
    )
    assert pinned["folder_name"] == "pixiv - custom-pin"

    # Twitter never sets immutable folder_name
    tw = models.create_source(
        session,
        {
            "site": "twitter",
            "key": "gamou131(1695494457855270912)",
            "url": "https://x.com/gamou131",
            "name": "GAMOU",
            "folder_id": folder.id,
        },
    )
    assert tw["directory_key"] == "1695494457855270912"
    assert tw["canonical_key"] == "1695494457855270912"
    assert tw["folder_name"] is None


def test_update_source_auto_pins_legacy_non_twitter_on_rename(session, tmp_path):
    folder = models.Folder(name=str(tmp_path), parent_id=None)
    session.add(folder)
    session.commit()

    legacy = Source(
        name="옛이름",
        url="https://www.pixiv.net/users/555",
        site="pixiv",
        key="555",
        directory_key=None,
        folder_name=None,
        folder_id=folder.id,
    )
    session.add(legacy)
    session.commit()

    # Legacy empty directory_key falls back in source_to_dict & source_download_directory
    before = models.source_to_dict(session, legacy)
    assert before["directory_key"] == "555"
    assert before["canonical_key"] == "555"
    assert os.path.basename(before["download_directory"]) == "pixiv - 555 - 옛이름"
    assert os.path.basename(models.source_download_directory(session, legacy)) == "pixiv - 555 - 옛이름"

    after = models.update_source(session, legacy.id, {"name": "새이름", "move_files": False})
    assert after["folder_name"] == "pixiv - 555 - 옛이름"
    assert os.path.basename(after["download_directory"]) == "pixiv - 555 - 옛이름"


def test_update_source_does_not_auto_pin_short_directory_or_twitter(session, tmp_path):
    folder = models.Folder(name=str(tmp_path), parent_id=None)
    session.add(folder)
    session.commit()

    e6 = Source(
        name="old",
        url="https://e621.net/posts?tags=yuio",
        site="e621",
        key="yuio",
        directory_key="yuio",
        folder_name=None,
        folder_id=folder.id,
    )
    tw = Source(
        name="OLD",
        url="https://x.com/gamou131",
        site="twitter",
        key="gamou131(1695494457855270912)",
        directory_key="1695494457855270912",
        folder_name=None,
        folder_id=folder.id,
    )
    session.add_all([e6, tw])
    session.commit()

    assert models.update_source(session, e6.id, {"name": "new"})["folder_name"] is None
    assert models.update_source(session, tw.id, {"name": "NEW"})["folder_name"] is None


def test_find_duplicate_source_matches_primary_and_handle(session):
    created = models.create_source(
        session,
        {
            "site": "twitter",
            "key": "gamou131(1695494457855270912)",
            "url": "https://x.com/gamou131",
            "name": "GAMOU",
        },
    )
    # Match by new handle + same numeric id
    dup_id = models.find_duplicate_source(
        session, "x.com", key="renamed(1695494457855270912)"
    )
    assert dup_id is not None and dup_id["id"] == created["id"]

    # Match by handle-only legacy input
    dup_handle = models.find_duplicate_source(
        session, "twitter", url="https://x.com/GAMOU131"
    )
    assert dup_handle is not None and dup_handle["id"] == created["id"]

    # Non-match
    assert models.find_duplicate_source(session, "twitter", key="other(99999)") is None


# ------------------------------------------------------------------ peer_sync.py
def test_build_manifest_includes_schema_version(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"123")
    manifest = peer_sync.build_manifest(str(tmp_path), "pixiv", "12345", name="artist")
    assert manifest["schema_version"] == 1
    assert manifest["site"] == "pixiv"
    assert manifest["key"] == "12345"
    assert manifest["count"] == 1


def test_peer_sync_match_sources_primary_first_and_handle_fallback():
    local = [
        {
            "id": 1,
            "site": "twitter",
            "key": "oldname(12345)",
            "directory_key": "12345",
            "url": "https://x.com/oldname",
        },
        {
            "id": 2,
            "site": "kemono",
            "key": "fanbox/user/999",
            "url": "https://kemono.cr/fanbox/user/999",
        },
        {
            "id": 3,
            "site": "twitter",
            "key": "onlyhandle",
            "url": "https://x.com/onlyhandle",
        },
    ]
    remote = [
        {
            "site": "x.com",
            "key": "newname(12345)",
            "url": "https://x.com/newname",
        },
        {
            "site": "kemono",
            "key": "fanbox/user/999",
            "url": "https://pawchive.pw/fanbox/user/999",
        },
        {
            "site": "twitter",
            "key": "onlyhandle(77777)",
            "url": "https://x.com/onlyhandle",
        },
        {
            "site": "pixiv",
            "key": "88888",
            "url": "https://www.pixiv.net/users/88888",
        },
    ]
    pairs, unmatched_local, unmatched_remote = peer_sync.match_sources(local, remote)
    paired_ids = [(l["id"], r["key"]) for l, r in pairs]
    assert paired_ids == [
        (1, "newname(12345)"),
        (2, "fanbox/user/999"),
        (3, "onlyhandle(77777)"),
    ]
    assert unmatched_local == []
    assert [r["key"] for r in unmatched_remote] == ["88888"]


def test_peer_sync_find_and_adopt_remote_sources(session):
    existing = models.create_source(
        session,
        {
            "site": "twitter",
            "key": "oldname(12345)",
            "url": "https://x.com/oldname",
            "name": "Old",
        },
    )
    found = peer_sync.find_local_source(session, "x.com", "newname(12345)")
    assert found is not None and found["id"] == existing["id"]
    assert found["directory_key"] == "12345"
    assert found["canonical_key"] == "12345"

    found_by_handle = peer_sync.find_local_source(session, "twitter", "oldname")
    assert found_by_handle is not None and found_by_handle["id"] == existing["id"]

    created, errors = peer_sync.adopt_remote_sources(
        session,
        [
            # Duplicate of existing (should skip)
            {
                "site": "twitter",
                "key": "newname(12345)",
                "url": "https://x.com/newname",
                "name": "New",
            },
            # New source with explicit directory_key (should create and preserve directory_key)
            {
                "site": "pixiv",
                "key": "4242",
                "directory_key": "4242",
                "url": "https://www.pixiv.net/users/4242",
                "name": "Artist 4242",
            },
        ],
    )
    assert errors == []
    assert len(created) == 1
    local_item, _remote_item = created[0]
    assert local_item["site"] == "pixiv"
    assert local_item["key"] == "4242"
    assert local_item["directory_key"] == "4242"
    assert local_item["canonical_key"] == "4242"
