"""피어 동기화/친구 API 인증·권한·전송 테스트.

인수 기준:
- 피어 API는 토큰이 없으면 403(비활성), 틀리면 401, 소유자/친구 역할을 구분한다.
- 친구별 권한(share_status/share_sources/share_files/allow_upload)이 서버에서 강제된다.
- 파일 전송은 sha1·크기 검증과 경로 탈출 차단을 지킨다.
- 초대 → 요청 → 수락 핸드셰이크가 양쪽 토큰을 교환한다.
"""

import hashlib
import json
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import delete

import server
from core import friends, models, peer_sync
from tests.conftest import LOCAL_CLIENT, REMOTE_CLIENT

OWNER_TOKEN = "owner-token-0123456789"
FRIEND_TOKEN = "friend-token-0123456789"

PEER_DEFAULTS = {
    "peerToken": "",
    "peerNodeId": "",
    "peerNodeName": "",
    "peerNodeUrl": "",
    "peerNodes": [],
    "peerVerify": True,
    "peerOverwrite": False,
    "peerAutoSync": False,
    "peerAutoSyncHours": 6,
    "peerSyncAlt": True,
    "peerLastSyncAt": "",
    "friendInvites": [],
    "friendPresenceEnabled": True,
    "friendAutoSync": False,
}


def headers(token: str) -> dict:
    return {peer_sync.TOKEN_HEADER: token}


def _clear_rows() -> None:
    session = server._session()
    try:
        session.execute(delete(models.FriendRequest))
        session.execute(delete(models.Friend))
        session.commit()
    finally:
        session.close()


def _reset_state() -> None:
    server.SETTINGS.update(PEER_DEFAULTS)
    server._PEER_STATE.update({"running": False, "progress": {}, "report": None})
    server._FRIEND_STATE["presence"].clear()
    _clear_rows()


@pytest.fixture(autouse=True)
def _clean_peer_state():
    _reset_state()
    yield
    _reset_state()


@pytest.fixture
def local_client():
    return TestClient(server.app, client=LOCAL_CLIENT)


@pytest.fixture
def remote_client():
    return TestClient(server.app, client=REMOTE_CLIENT)


@pytest.fixture
def source_dir(tmp_path, monkeypatch):
    """(twitter, k1) 소스를 임시 디렉터리로 고정한다(실제 파일 I/O 경로 사용)."""
    root = tmp_path / "src"
    (root / ".metadata").mkdir(parents=True)
    (root / "sub").mkdir()
    (root / "a.jpg").write_bytes(b"AAA")
    (root / "sub" / "b.png").write_bytes(b"BBB")
    (root / ".metadata" / "a.jpg.json").write_text("{}", encoding="utf-8")
    (root / "ignored.exe").write_bytes(b"nope")
    stub = {
        "id": 1,
        "site": "twitter",
        "key": "k1",
        "name": "fixture",
        "directory": str(root),
        "exists": True,
    }

    def fake_find(_session, site, key):
        return stub if (site, key) == ("twitter", "k1") else None

    monkeypatch.setattr(server, "_peer_find_source", fake_find)
    return root


@pytest.fixture
def friend_row(source_dir):
    session = server._session()
    try:
        row = models.Friend(
            node_id="node-friend",
            name="친구",
            url="http://127.0.0.1:19999",
            my_token=FRIEND_TOKEN,
            their_token="their-token",
            permissions=json.dumps(friends.DEFAULT_PERMISSIONS, ensure_ascii=False),
            options="{}",
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        friend_id = row.id
    finally:
        session.close()
    return friend_id


def set_permissions(friend_id: int, **values) -> None:
    session = server._session()
    try:
        row = session.get(models.Friend, friend_id)
        assert row is not None
        row.permissions = json.dumps(values, ensure_ascii=False)
        session.commit()
    finally:
        session.close()


# ---------------------------------------------------------------- 인증
def test_peer_api_disabled_without_token_or_friends(local_client):
    response = local_client.get("/api/peer/ping")
    assert response.status_code == 403
    assert "비활성화" in response.json()["detail"]


def test_peer_api_rejects_unknown_token(local_client):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    response = local_client.get("/api/peer/ping", headers=headers("wrong"))
    assert response.status_code == 401


def test_owner_token_has_all_permissions(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    body = local_client.get("/api/peer/ping", headers=headers(OWNER_TOKEN)).json()
    assert body["role"] == "owner"
    assert body["allows"] == friends.DEFAULT_PERMISSIONS


def test_friend_token_is_recognized(local_client, friend_row):
    body = local_client.get("/api/peer/ping", headers=headers(FRIEND_TOKEN)).json()
    assert body["role"] == "friend"


def test_peer_api_token_works_from_non_loopback(local_client, remote_client):
    """Friend/Peer 프로토콜은 기기 페어링 없이 피어 토큰으로 원격 호출돼야 한다."""
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    body = remote_client.get("/api/peer/ping", headers=headers(OWNER_TOKEN))
    assert body.status_code == 200, body.text
    assert body.json()["role"] == "owner"
    assert remote_client.get("/api/peer/ping").status_code in (401, 403)
    # 관리 API는 여전히 loopback 전용
    assert remote_client.get("/api/peer/config").status_code == 403


def test_peer_config_is_local_only(local_client, remote_client):
    assert remote_client.get("/api/peer/config").status_code == 403
    body = local_client.get("/api/peer/config").json()
    assert "token" in body and "node_id" in body


def test_peer_config_saves_token_and_nodes(local_client):
    response = local_client.post(
        "/api/peer/config",
        json={"token": OWNER_TOKEN, "name": "본체", "nodes": [{"id": "n1", "name": "피어", "url": "http://1.2.3.4:17363", "token": "t"}]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True
    assert body["name"] == "본체"
    assert body["nodes"][0]["url"] == "http://1.2.3.4:17363"


# ---------------------------------------------------------------- 권한
def test_status_shared_only_with_permission(local_client, friend_row):
    body = local_client.get("/api/friend/status", headers=headers(FRIEND_TOKEN)).json()
    assert body["hidden"] is False
    assert body["allows"]["share_status"] is True

    set_permissions(friend_row, **{**friends.DEFAULT_PERMISSIONS, "share_status": False})
    body = local_client.get("/api/friend/status", headers=headers(FRIEND_TOKEN)).json()
    assert body["hidden"] is True
    assert "status" not in body


def test_sources_require_share_sources(local_client, friend_row, source_dir):
    assert local_client.get("/api/peer/sources", headers=headers(FRIEND_TOKEN)).status_code == 200
    set_permissions(friend_row, **{**friends.DEFAULT_PERMISSIONS, "share_sources": False})
    response = local_client.get("/api/peer/sources", headers=headers(FRIEND_TOKEN))
    assert response.status_code == 403
    assert "소스 현황 공유" in response.json()["detail"]


def test_file_download_requires_share_files(local_client, friend_row, source_dir):
    assert local_client.get(
        "/api/peer/file", params={"site": "twitter", "key": "k1", "rel": "a.jpg"},
        headers=headers(FRIEND_TOKEN),
    ).status_code == 200
    set_permissions(friend_row, **{**friends.DEFAULT_PERMISSIONS, "share_files": False})
    response = local_client.get(
        "/api/peer/file", params={"site": "twitter", "key": "k1", "rel": "a.jpg"},
        headers=headers(FRIEND_TOKEN),
    )
    assert response.status_code == 403
    assert "자료 내려주기" in response.json()["detail"]


def test_upload_requires_allow_upload(local_client, friend_row, source_dir):
    set_permissions(friend_row, **{**friends.DEFAULT_PERMISSIONS, "allow_upload": False})
    response = local_client.post(
        "/api/peer/file",
        params={"site": "twitter", "key": "k1", "rel": "x.jpg"},
        content=b"data",
        headers=headers(FRIEND_TOKEN),
    )
    assert response.status_code == 403
    assert not (source_dir / "x.jpg").exists()


def test_collect_requires_allow_requests(local_client, friend_row, source_dir):
    set_permissions(friend_row, **{**friends.DEFAULT_PERMISSIONS, "allow_requests": False})
    response = local_client.post(
        "/api/friend/collect",
        json={"site": "twitter", "key": "k1"},
        headers=headers(FRIEND_TOKEN),
    )
    assert response.status_code == 403


def test_friends_overview_is_local_only(local_client, remote_client):
    assert remote_client.get("/api/friends").status_code == 403
    assert local_client.get("/api/friends").status_code == 200


# ---------------------------------------------------------------- 전송
def test_manifest_lists_media_and_metadata_only(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    body = local_client.get(
        "/api/peer/manifest", params={"site": "twitter", "key": "k1"}, headers=headers(OWNER_TOKEN)
    ).json()
    rels = {item["rel"]: item["kind"] for item in body["files"]}
    assert rels == {
        "a.jpg": "media",
        "sub/b.png": "media",
        ".metadata/a.jpg.json": "meta",
    }
    assert body["count"] == 3
    assert body["bytes"] == 3 + 3 + 2


def test_manifest_unknown_source_is_404(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    response = local_client.get(
        "/api/peer/manifest", params={"site": "twitter", "key": "nope"}, headers=headers(OWNER_TOKEN)
    )
    assert response.status_code == 404


def test_download_returns_content_and_sha1(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    response = local_client.get(
        "/api/peer/file", params={"site": "twitter", "key": "k1", "rel": "a.jpg"},
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 200
    assert response.content == b"AAA"
    assert response.headers[peer_sync.SHA1_HEADER] == peer_sync.sha1_file(str(source_dir / "a.jpg"))
    assert response.headers[peer_sync.SIZE_HEADER] == "3"


@pytest.mark.parametrize("rel", ["../escape.jpg", "/etc/passwd", "C:/Windows/win.ini", "sub/../../x.jpg", ""])
def test_download_blocks_path_traversal(local_client, source_dir, rel):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    response = local_client.get(
        "/api/peer/file", params={"site": "twitter", "key": "k1", "rel": rel},
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 404


def test_upload_writes_verified_file(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    data = b"hello-peer"
    response = local_client.post(
        "/api/peer/file",
        params={
            "site": "twitter",
            "key": "k1",
            "rel": "new/sub/c.jpg",
            "size": len(data),
            "sha1": hashlib.sha1(data).hexdigest(),
        },
        content=data,
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 201, response.text
    assert (source_dir / "new" / "sub" / "c.jpg").read_bytes() == data


def test_upload_rejects_sha1_mismatch(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    response = local_client.post(
        "/api/peer/file",
        params={"site": "twitter", "key": "k1", "rel": "bad.jpg", "sha1": "0" * 40},
        content=b"data",
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 400
    assert "무결성" in response.json()["detail"]
    assert not (source_dir / "bad.jpg").exists()
    assert not list(source_dir.glob("bad.jpg.part.*"))


def test_upload_rejects_size_mismatch(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    response = local_client.post(
        "/api/peer/file",
        params={"site": "twitter", "key": "k1", "rel": "bad.jpg", "size": 99},
        content=b"data",
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 400
    assert not (source_dir / "bad.jpg").exists()


def test_upload_rejects_path_traversal(local_client, source_dir, tmp_path):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    response = local_client.post(
        "/api/peer/file",
        params={"site": "twitter", "key": "k1", "rel": "../escape.jpg"},
        content=b"data",
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 400
    assert not (tmp_path / "escape.jpg").exists()


# ---------------------------------------------------------------- 핸드셰이크
def test_friend_request_requires_valid_invite_secret(local_client):
    invite = local_client.post("/api/friends/invite", json={}).json()
    payload = friends.decode_invite(invite["code"])
    assert payload is not None and payload["secret"]

    bad = local_client.post(
        "/api/friend/request",
        json={
            "secret": "not-the-secret",
            "request_token": "rt-1",
            "node": {"node_id": "node-b", "name": "B", "url": "http://127.0.0.1:19999", "token": "tok-b"},
        },
    )
    assert bad.status_code == 403

    ok = local_client.post(
        "/api/friend/request",
        json={
            "secret": payload["secret"],
            "request_token": "rt-1",
            "node": {"node_id": "node-b", "name": "B", "url": "http://127.0.0.1:19999", "token": "tok-b"},
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "pending"

    again = local_client.post(
        "/api/friend/request",
        json={
            "secret": payload["secret"],
            "request_token": "rt-2",
            "node": {"node_id": "node-c", "name": "C", "url": "http://127.0.0.1:19998", "token": "tok-c"},
        },
    )
    assert again.status_code == 403


def test_friend_accept_creates_friend_and_issues_token(local_client):
    session = server._session()
    try:
        row = models.FriendRequest(
            direction="out",
            status="pending",
            secret="s",
            request_token="accept-token",
            node_id="node-b",
            name="B",
            url="http://127.0.0.1:19999",
            token="my-new-token",
        )
        session.add(row)
        session.commit()
    finally:
        session.close()

    bad = local_client.post(
        "/api/friend/accept",
        json={"request_token": "wrong", "node": {"node_id": "node-b", "url": "http://127.0.0.1:19999", "token": "tok-b"}},
    )
    assert bad.status_code == 403

    ok = local_client.post(
        "/api/friend/accept",
        json={
            "request_token": "accept-token",
            "node": {"node_id": "node-b", "name": "B", "url": "http://127.0.0.1:19999", "token": "tok-b"},
        },
    )
    assert ok.status_code == 200, ok.text
    friend_id = ok.json()["friend_id"]

    session = server._session()
    try:
        row = session.get(models.Friend, friend_id)
        assert row is not None
        assert row.node_id == "node-b"
        assert row.their_token == "tok-b"
        assert row.my_token and row.my_token != "tok-b"
        my_token = row.my_token
    finally:
        session.close()

    # 교환된 내 토큰으로 상대가 나를 호출할 수 있다.
    body = local_client.get("/api/peer/ping", headers=headers(my_token)).json()
    assert body["role"] == "friend"


def test_friend_permissions_can_be_updated(local_client, friend_row, source_dir):
    response = local_client.put(
        "/api/friends/%d" % friend_row,
        json={"permissions": {"share_sources": False}},
    )
    assert response.status_code == 200, response.text
    assert local_client.get("/api/peer/sources", headers=headers(FRIEND_TOKEN)).status_code == 403
    response = local_client.put(
        "/api/friends/%d" % friend_row,
        json={"permissions": {"share_sources": True}},
    )
    assert response.status_code == 200
    assert local_client.get("/api/peer/sources", headers=headers(FRIEND_TOKEN)).status_code == 200


# ---------------------------------------------------------------- 실제 HTTP 왕복
@pytest.fixture(scope="module")
def live_server():
    config = uvicorn.Config(server.app, host="127.0.0.1", port=0, log_level="error", lifespan="off")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not srv.started:
        if time.time() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    yield "http://127.0.0.1:%d" % port
    srv.should_exit = True
    thread.join(5)


# ---------------------------------------------------------------- 동기화 계획
def test_plan_sync_pull_push_conflict_and_same():
    local = {
        "same.jpg": {"rel": "same.jpg", "size": 10},
        "conflict.jpg": {"rel": "conflict.jpg", "size": 10},
        "only-local.jpg": {"rel": "only-local.jpg", "size": 5},
    }
    remote = {
        "same.jpg": {"rel": "same.jpg", "size": 10},
        "conflict.jpg": {"rel": "conflict.jpg", "size": 20},
        "only-remote.png": {"rel": "only-remote.png", "size": 7},
    }
    plan = peer_sync.plan_sync(local, remote)
    assert [item["rel"] for item in plan["pull"]] == ["only-remote.png"]
    assert [item["rel"] for item in plan["push"]] == ["only-local.jpg"]
    assert [item["rel"] for item in plan["conflicts"]] == ["conflict.jpg"]
    assert plan["same"] == 1


def test_plan_sync_overwrite_pulls_conflicts():
    local = {"x.jpg": {"rel": "x.jpg", "size": 1}}
    remote = {"x.jpg": {"rel": "x.jpg", "size": 2}}
    plan = peer_sync.plan_sync(local, remote, overwrite=True)
    assert [item["rel"] for item in plan["pull"]] == ["x.jpg"]
    assert plan["conflicts"] and plan["push"] == []


def test_iter_entries_skips_temp_and_unknown_types(source_dir):
    (source_dir / "a.jpg.part").write_bytes(b"x")
    (source_dir / "a.jpg.json.tmp").write_bytes(b"x")
    (source_dir / "note.txt").write_bytes(b"x")
    rels = {rel for rel, _kind, _size, _mtime in peer_sync.iter_entries(str(source_dir))}
    assert rels == {"a.jpg", "sub/b.png", ".metadata/a.jpg.json"}


@pytest.mark.parametrize("rel", ["../x", "/abs", "C:\\x", "a/../../b", "", "."])
def test_manifest_index_drops_unsafe_rels(rel):
    index = peer_sync.manifest_index({"files": [{"rel": rel, "kind": "media", "size": 1}]})
    assert index == {}


def test_peer_client_round_trip(live_server, source_dir, tmp_path):
    server.SETTINGS["peerToken"] = OWNER_TOKEN

    with peer_sync.PeerClient(live_server, OWNER_TOKEN, timeout=10.0) as client:
        assert client.ping()["role"] == "owner"
        manifest = client.manifest("twitter", "k1")
        assert {item["rel"] for item in manifest["files"]} >= {"a.jpg", "sub/b.png"}

        dest = tmp_path / "pulled.jpg"
        result = client.download("twitter", "k1", "a.jpg", str(dest))
        assert dest.read_bytes() == b"AAA"
        assert result["sha1"] == peer_sync.sha1_file(str(dest))

        payload = tmp_path / "push.bin"
        payload.write_bytes(b"pushed-data")
        client.upload("twitter", "k1", "pushed/new.jpg", str(payload))
        assert (source_dir / "pushed" / "new.jpg").read_bytes() == b"pushed-data"


def test_peer_client_surfaces_auth_error(live_server, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    with peer_sync.PeerClient(live_server, "bad-token", timeout=5.0) as client:
        with pytest.raises(peer_sync.PeerError) as excinfo:
            client.ping()
    assert excinfo.value.status == 401
