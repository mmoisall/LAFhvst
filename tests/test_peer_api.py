"""피어 동기화/친구 API 인증·권한·전송 테스트.

인수 기준:
- 피어 API는 토큰이 없으면 403(비활성), 틀리면 401, 소유자/친구 역할을 구분한다.
- 친구별 권한(share_status/share_sources/share_files/allow_upload)이 서버에서 강제된다.
- 파일 전송은 sha1·크기 검증과 경로 탈출 차단을 지킨다.
- 초대 → 요청 → 수락 핸드셰이크가 양쪽 토큰을 교환한다.
"""

import asyncio
import hashlib
import json
import os
import socket
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

import server
from core import friends, models, peer_sync, utils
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
    "peerConflict": "",
    "peerAdoptRemote": False,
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


def _friend_payload(client, friend_id):
    body = client.get("/api/friends").json()
    return next(item for item in body["friends"] if item["id"] == friend_id)


def test_friend_payload_exposes_next_auto_sync(local_client, friend_row):
    assert _friend_payload(local_client, friend_row)["next_auto_sync"] == ""

    session = server._session()
    try:
        row = session.get(models.Friend, friend_row)
        row.options = json.dumps({"auto_sync": True, "auto_hours": 2}, ensure_ascii=False)
        row.last_sync_at = datetime.now() - timedelta(hours=1)
        session.commit()
    finally:
        session.close()

    # 전역 자동 동기화가 꺼져 있으면 예정 시각도 없다.
    assert _friend_payload(local_client, friend_row)["next_auto_sync"] == ""
    server.SETTINGS["friendAutoSync"] = True
    planned = _friend_payload(local_client, friend_row)["next_auto_sync"]
    assert planned
    assert datetime.fromisoformat(planned) > datetime.now()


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


# ---------------------------------------------------------------- 이어 올리기
def test_upload_resumes_from_offset(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    data = b"0123456789abcdef"
    digest = hashlib.sha1(data).hexdigest()
    target = source_dir / "big.jpg"
    part = peer_sync.upload_part_path(str(target), digest)
    with open(part, "wb") as handle:
        handle.write(data[:10])
    response = local_client.post(
        "/api/peer/file",
        params={
            "site": "twitter",
            "key": "k1",
            "rel": "big.jpg",
            "size": len(data),
            "sha1": digest,
            "offset": 10,
        },
        content=data[10:],
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 201, response.text
    assert response.json()["resumed"] is True
    assert target.read_bytes() == data
    assert not os.path.isfile(part)


def test_upload_offset_mismatch_returns_409(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    data = b"0123456789abcdef"
    digest = hashlib.sha1(data).hexdigest()
    target = source_dir / "big.jpg"
    part = peer_sync.upload_part_path(str(target), digest)
    with open(part, "wb") as handle:
        handle.write(data[:4])
    response = local_client.post(
        "/api/peer/file",
        params={
            "site": "twitter",
            "key": "k1",
            "rel": "big.jpg",
            "size": len(data),
            "sha1": digest,
            "offset": 10,
        },
        content=data[10:],
        headers=headers(OWNER_TOKEN),
    )
    assert response.status_code == 409
    assert not target.exists()


def test_resume_endpoint_reports_partial_and_done(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    data = b"xyz"
    digest = hashlib.sha1(data).hexdigest()
    params = {
        "site": "twitter",
        "key": "k1",
        "rel": "big.jpg",
        "size": len(data),
        "sha1": digest,
    }
    fresh = local_client.get("/api/peer/resume", params=params, headers=headers(OWNER_TOKEN))
    assert fresh.status_code == 200
    assert fresh.json() == {"ok": True, "offset": 0, "done": False}

    target = source_dir / "big.jpg"
    part = peer_sync.upload_part_path(str(target), digest)
    with open(part, "wb") as handle:
        handle.write(data[:2])
    partial = local_client.get("/api/peer/resume", params=params, headers=headers(OWNER_TOKEN))
    assert partial.json()["offset"] == 2

    target.write_bytes(data)
    done = local_client.get("/api/peer/resume", params=params, headers=headers(OWNER_TOKEN))
    assert done.json() == {"ok": True, "offset": len(data), "done": True}


def test_resume_requires_allow_upload(local_client, friend_row, source_dir):
    set_permissions(friend_row, **{**friends.DEFAULT_PERMISSIONS, "allow_upload": False})
    response = local_client.get(
        "/api/peer/resume",
        params={"site": "twitter", "key": "k1", "rel": "a.jpg"},
        headers=headers(FRIEND_TOKEN),
    )
    assert response.status_code == 403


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


def test_iter_entries_skips_gallery_thumbnail_cache(source_dir):
    """축소본 캐시는 원본에서 파생된 파일이라 전송 목록에 들지 않는다."""
    thumbs = source_dir / utils.THUMBS_DIRNAME
    (thumbs / "sub").mkdir(parents=True)
    (thumbs / "a.jpg.jpg").write_bytes(b"thumb")
    (thumbs / "sub" / "b.png.jpg").write_bytes(b"thumb")

    entries = list(peer_sync.iter_entries(str(source_dir)))

    assert {rel for rel, _kind, _size, _mtime in entries} == {
        "a.jpg",
        "sub/b.png",
        ".metadata/a.jpg.json",
    }
    assert [kind for _rel, kind, _size, _mtime in entries if kind == "meta"] == ["meta"]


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


# ---------------------------------------------------------------- 클라이언트 강인성
class _StubHandler(BaseHTTPRequestHandler):
    """다운로드/핸드셰이크 시나리오용 최소 피어 서버.

    - ``reset_once``: 첫 번째 /api/peer/file 요청에서 연결을 즉시 끊는다.
    - ``corrupt``    : 본문과 맞지 않는 sha1 헤더를 보낸다.
    - ``ignore_range``: ``Range`` 를 무시하고 전체 본문을 200 으로 보낸다.
    - ``ok``         : 정상 응답(기본). ``Range`` 를 주면 206 으로 해당 구간만 보낸다.
    - ``sources`` / ``manifest_files`` / ``manifest_status``: 소스·매니페스트 응답.
    """

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send_json(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/peer/ping":
            self._send_json({"ok": True, "name": "stub", "version": "test"})
            return
        if path == "/api/peer/sources":
            self._send_json({"sources": self.server.sources})
            return
        if path == "/api/peer/manifest":
            if self.server.manifest_status != 200:
                body = b'{"detail":"manifest failed"}'
                self.send_response(self.server.manifest_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._send_json(
                {
                    "site": "twitter",
                    "key": "k1",
                    "count": len(self.server.manifest_files),
                    "files": self.server.manifest_files,
                }
            )
            return
        if path == "/api/peer/resume":
            self.server.resume_hits += 1
            if self.server.resume_status != 200:
                self.send_response(self.server.resume_status)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.server.resume_done:
                self._send_json(
                    {"ok": True, "offset": self.server.resume_size, "done": True}
                )
                return
            self._send_json({"ok": True, "offset": len(self.server.part), "done": False})
            return
        if path == "/api/peer/file":
            self.server.hits += 1
            mode = self.server.mode
            if mode == "reset_once" and self.server.hits == 1:
                self.connection.close()
                return
            body = self.server.payload
            start = 0
            rng = self.headers.get("Range")
            if rng:
                self.server.ranges.append(rng)
                if mode != "ignore_range" and rng.startswith("bytes="):
                    try:
                        start = int(rng[len("bytes="):].split("-", 1)[0] or 0)
                    except ValueError:
                        start = 0
            if start >= len(body):
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % len(body))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            chunk = body[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header(peer_sync.SHA1_HEADER, self.server.sha1)
            self.send_header(peer_sync.SIZE_HEADER, str(len(body)))
            if start:
                self.send_header(
                    "Content-Range", "bytes %d-%d/%d" % (start, len(body) - 1, len(body))
                )
            self.end_headers()
            self.wfile.write(chunk)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/api/peer/file":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.server.hits += 1
        length = int(self.headers.get("Content-Length") or 0)
        if self.server.mode == "reset_once" and self.server.hits == 1:
            # 일부 바이트만 받고 끊는다 = 중단된 업로드
            self.server.part.extend(self.rfile.read(min(4, length)))
            self.connection.close()
            return
        body = self.rfile.read(length) if length else b""
        offset = 0
        if "?" in self.path:
            for pair in self.path.split("?", 1)[1].split("&"):
                name, _, value = pair.partition("=")
                if name == "offset":
                    offset = int(value or 0)
        if offset:
            self.server.offsets.append(offset)
            if offset != len(self.server.part):
                payload = json.dumps({"detail": "offset mismatch"}).encode("utf-8")
                self.send_response(409)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.server.part.extend(body)
        else:
            self.server.part = bytearray(body)
        payload = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture
def stub_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    httpd.mode = "ok"
    httpd.sha1 = hashlib.sha1(b"payload-data").hexdigest()
    httpd.hits = 0
    httpd.payload = b"payload-data"
    httpd.ranges = []
    httpd.sources = []
    httpd.manifest_files = []
    httpd.manifest_status = 200
    httpd.part = bytearray()
    httpd.offsets = []
    httpd.resume_hits = 0
    httpd.resume_status = 200
    httpd.resume_done = False
    httpd.resume_size = 0
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % httpd.server_address[1], httpd
    httpd.shutdown()
    httpd.server_close()
    thread.join(5)


def test_download_recovers_from_connection_reset(stub_server, tmp_path):
    url, httpd = stub_server
    httpd.mode = "reset_once"
    dest = tmp_path / "pulled.bin"
    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        result = client.download("twitter", "k1", "a.jpg", str(dest))
    assert dest.read_bytes() == b"payload-data"
    assert httpd.hits == 2  # 첫 시도는 연결 끊김 → 재시도로 성공
    assert result["sha1"] == hashlib.sha1(b"payload-data").hexdigest()


def test_download_rejects_corrupt_transfer_without_retry(stub_server, tmp_path):
    url, httpd = stub_server
    httpd.mode = "corrupt"
    httpd.sha1 = "0" * 40
    dest = tmp_path / "corrupt.bin"
    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        with pytest.raises(peer_sync.PeerError) as excinfo:
            client.download("twitter", "k1", "a.jpg", str(dest))
    assert "무결성" in str(excinfo.value)
    assert httpd.hits == 1  # 일시적 오류가 아니므로 재시도하지 않는다
    assert not dest.exists()
    assert not list(tmp_path.glob("*.part"))


def test_download_verify_false_accepts_unverified_payload(stub_server, tmp_path):
    url, httpd = stub_server
    httpd.sha1 = "0" * 40  # 서버가 틀린 sha1을 보내도
    dest = tmp_path / "pulled.bin"
    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        client.download("twitter", "k1", "a.jpg", str(dest), verify=False)
    assert dest.read_bytes() == b"payload-data"


def test_client_upload_resumes_after_failed_attempt(stub_server, tmp_path, monkeypatch):
    """전송이 끊겨 한 번 실패하면 남은 바이트만 이어 올린다."""
    url, httpd = stub_server
    src = tmp_path / "push.bin"
    src.write_bytes(b"payload-data")
    original = peer_sync.PeerClient._request
    calls = {"n": 0}

    def flaky(self, method, path, query=None, body=None, headers=None):
        if method == "POST" and path == "/api/peer/file" and calls["n"] == 0:
            calls["n"] += 1
            if hasattr(body, "read"):
                # 피어가 4바이트만 받고 끊긴 상황을 만든다.
                httpd.part = bytearray(body.read(4))
            raise peer_sync.PeerError("연결 끊김", transient=True)
        return original(self, method, path, query=query, body=body, headers=headers)

    monkeypatch.setattr(peer_sync.PeerClient, "_request", flaky)
    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        result = client.upload("twitter", "k1", "push.bin", str(src))
    assert httpd.offsets == [4]  # 남은 바이트만 이어 올렸다
    assert bytes(httpd.part) == b"payload-data"
    assert result["resumed"] is True


def test_client_upload_pre_probes_residue_for_large_files(stub_server, tmp_path):
    """재기동/중단 뒤에도 큰 파일은 첫 시도부터 이어 올린다(실패를 겪지 않는다)."""
    url, httpd = stub_server
    payload = b"z" * (peer_sync.RESUME_PROBE_MIN + 4096)
    src = tmp_path / "big.bin"
    src.write_bytes(payload)
    httpd.part = bytearray(payload[:8192])

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=10.0) as client:
        result = client.upload("twitter", "k1", "big.bin", str(src))

    assert httpd.resume_hits == 1
    assert httpd.offsets == [8192]
    assert result["resumed"] is True and not result.get("skipped")
    assert bytes(httpd.part) == payload


def test_client_upload_skips_files_the_peer_already_has(stub_server, tmp_path):
    url, httpd = stub_server
    payload = b"y" * (peer_sync.RESUME_PROBE_MIN + 128)
    src = tmp_path / "done.bin"
    src.write_bytes(payload)
    httpd.resume_done = True
    httpd.resume_size = len(payload)

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=10.0) as client:
        result = client.upload("twitter", "k1", "done.bin", str(src))

    assert result["skipped"] is True
    assert httpd.hits == 0  # 본문을 보내지 않았다
    assert bytes(httpd.part) == b""


def test_client_upload_skips_pre_probe_for_small_files(stub_server, tmp_path):
    url, httpd = stub_server
    src = tmp_path / "small.bin"
    src.write_bytes(b"payload-data")

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        client.upload("twitter", "k1", "small.bin", str(src))

    assert httpd.resume_hits == 0
    assert httpd.hits == 1


def test_client_stops_pre_probing_peers_without_resume_api(stub_server, tmp_path):
    url, httpd = stub_server
    httpd.resume_status = 404
    payload = b"q" * (peer_sync.RESUME_PROBE_MIN + 32)
    src = tmp_path / "old.bin"
    src.write_bytes(payload)

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=10.0) as client:
        client.upload("twitter", "k1", "old.bin", str(src))
        client.upload("twitter", "k1", "old.bin", str(src))
        assert client._resume_api is False

    assert httpd.resume_hits == 1  # 한 번만 물어본다
    assert bytes(httpd.part) == payload


@pytest.mark.parametrize("rel", ["../escape.jpg", "a/../../b.jpg", ""])
def test_client_rejects_unsafe_rel_before_http(stub_server, tmp_path, rel):
    url, _httpd = stub_server
    src = tmp_path / "src.bin"
    src.write_bytes(b"x")
    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        with pytest.raises(peer_sync.PeerError):
            client.download("twitter", "k1", rel, str(tmp_path / "out.bin"))
        with pytest.raises(peer_sync.PeerError):
            client.upload("twitter", "k1", rel, str(src))


def test_sync_peer_completes_handshake_with_stub(stub_server):
    url, httpd = stub_server
    report = peer_sync.sync_peer(
        {"id": 7, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"dry_run": True, "timeout": 5.0},
    )
    assert report["ok"] is True
    assert report["peer"]["name"] == "stub"
    assert report["peer"]["version"] == "test"
    assert report["sources"] == []
    assert report["totals"]["pull"] == 0 and report["totals"]["push"] == 0


def _cancellable_pairs(tmp_path):
    return [
        (
            {"site": "twitter", "key": "k1", "name": "k1", "directory": str(tmp_path)},
            {"site": "twitter", "key": "k1", "name": "k1"},
        )
    ]


def test_sync_peer_stops_at_boundary_when_asked(stub_server, tmp_path, monkeypatch):
    """중지 요청이 있으면 파일 전송을 시작하지 않고 소스 경계에서 멈춘다."""
    url, httpd = stub_server
    httpd.manifest_files = [{"rel": "a.jpg", "kind": "media", "size": 3}]

    class _Session:
        def close(self):
            pass

    pairs = _cancellable_pairs(tmp_path)
    monkeypatch.setattr(peer_sync, "get_session", lambda: _Session())
    monkeypatch.setattr(peer_sync, "local_sources", lambda session: [])
    monkeypatch.setattr(peer_sync, "match_sources", lambda local, remote: (pairs, [], []))

    report = peer_sync.sync_peer(
        {"id": 7, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"pull": True, "push": False, "timeout": 5.0},
        should_stop=lambda: True,
    )

    assert report["cancelled"] is True
    assert report["cancel_note"]
    assert report["totals"]["pull"] == 0
    assert httpd.hits == 0  # 파일을 하나도 내려받지 않았다


def test_sync_peer_runs_normally_without_stop_request(stub_server, tmp_path, monkeypatch):
    url, httpd = stub_server
    httpd.manifest_files = [{"rel": "a.jpg", "kind": "media", "size": 3}]

    class _Session:
        def close(self):
            pass

    pairs = _cancellable_pairs(tmp_path)
    monkeypatch.setattr(peer_sync, "get_session", lambda: _Session())
    monkeypatch.setattr(peer_sync, "local_sources", lambda session: [])
    monkeypatch.setattr(peer_sync, "match_sources", lambda local, remote: (pairs, [], []))

    report = peer_sync.sync_peer(
        {"id": 7, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"pull": True, "push": False, "timeout": 5.0},
        should_stop=lambda: False,
    )

    assert not report.get("cancelled")
    assert report["totals"]["pull"] == 1
    assert (tmp_path / "a.jpg").read_bytes() == b"payload-data"


def test_sync_peer_unreachable_returns_error_report():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    events = []
    report = peer_sync.sync_peer(
        {"id": 1, "name": "gone", "url": "http://127.0.0.1:%d" % port, "token": "t"},
        {"timeout": 2.0, "dry_run": True},
        progress=events.append,
    )
    assert report["ok"] is False
    assert report["errors"]
    assert report["finished_at"]
    assert any(event.get("phase") == "error" for event in events)


def test_normalize_rel_variants():
    assert peer_sync.normalize_rel("a\\b\\c.jpg") == "a/b/c.jpg"
    assert peer_sync.normalize_rel("./a/./b.jpg") == "a/b.jpg"
    assert peer_sync.normalize_rel("  spaced.jpg  ") == "spaced.jpg"
    for bad in ("", "..", "../x", "a/../..", "C:/x", "http://x", "/abs"):
        assert peer_sync.normalize_rel(bad) is None


def test_safe_join_keeps_files_inside_base(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    joined = peer_sync.safe_join(str(base), "sub/a.jpg")
    assert joined is not None
    assert joined.startswith(str(base))
    assert peer_sync.safe_join(str(base), "../out.jpg") is None
    assert peer_sync.safe_join("", "a.jpg") is None


def test_match_sources_pairs_and_unmatched():
    local = [
        {"site": "twitter", "key": "1"},
        {"site": "pixiv", "key": "2"},
        {"site": "", "key": "3"},
    ]
    remote = [
        {"site": "twitter", "key": "1"},
        {"site": "pixiv", "key": "9"},
        {"site": "danbooru", "key": "2"},
    ]
    pairs, unmatched_local, unmatched_remote = peer_sync.match_sources(local, remote)
    assert [(a["site"], a["key"]) for a, _b in pairs] == [("twitter", "1")]
    assert {(i["site"], i["key"]) for i in unmatched_local} == {("pixiv", "2"), ("", "3")}
    assert {(i["site"], i["key"]) for i in unmatched_remote} == {("pixiv", "9"), ("danbooru", "2")}


def test_plan_sync_empty_indexes():
    plan = peer_sync.plan_sync({}, {})
    assert plan == {
        "pull": [],
        "push": [],
        "conflicts": [],
        "same": 0,
        "conflict_actions": {"skip": 0, "pull": 0, "push": 0},
    }


# ---------------------------------------------------------------- 접속 상태 진단
def _raise_status(code):
    def boom(friend, timeout=12.0):
        raise friends.PeerError("HTTP %s" % code, status=code)

    return boom


def test_presence_marks_stale_token(local_client, friend_row, monkeypatch):
    monkeypatch.setattr(friends, "fetch_status", _raise_status(401))
    body = local_client.post("/api/friends/%d/refresh" % friend_row).json()
    assert body["presence"]["token_invalid"] is True
    assert body["presence"]["hidden"] is True
    assert body["flags"]["token_invalid"] is True


def test_presence_disabled_sharing_is_not_stale_token(local_client, friend_row, monkeypatch):
    monkeypatch.setattr(friends, "fetch_status", _raise_status(403))
    body = local_client.post("/api/friends/%d/refresh" % friend_row).json()
    assert body["presence"]["hidden"] is True
    assert body["presence"]["token_invalid"] is False


def test_presence_timeout_is_offline_not_hidden(local_client, friend_row, monkeypatch):
    def boom(friend, timeout=12.0):
        raise friends.PeerError("연결 실패")

    monkeypatch.setattr(friends, "fetch_status", boom)
    body = local_client.post("/api/friends/%d/refresh" % friend_row).json()
    assert body["presence"]["online"] is False
    assert body["presence"]["hidden"] is False
    assert body["presence"]["token_invalid"] is False


def test_friend_gaps_explains_stale_token(local_client, friend_row, monkeypatch):
    monkeypatch.setattr(friends, "fetch_status", _raise_status(401))
    body = local_client.get("/api/friends/%d/gaps" % friend_row).json()
    assert body["ok"] is False
    assert body["token_invalid"] is True
    assert "다시 초대" in body["error"]
    assert body["report"] is None


# ---------------------------------------------------------------- 핸드셰이크 재시도
def test_friend_request_retry_returns_same_pending(local_client):
    invite = local_client.post("/api/friends/invite", json={}).json()
    secret = friends.decode_invite(invite["code"])["secret"]
    body = {
        "secret": secret,
        "request_token": "rt-retry",
        "node": {
            "node_id": "node-retry",
            "name": "R",
            "url": "http://127.0.0.1:19997",
            "token": "tok-r",
        },
    }
    first = local_client.post("/api/friend/request", json=body)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending"

    again = local_client.post("/api/friend/request", json=body)  # 응답 유실 후 재시도
    assert again.status_code == 200, again.text
    assert again.json()["request_id"] == first.json()["request_id"]
    assert again.json().get("retry") is True

    session = server._session()
    try:
        rows = (
            session.execute(
                select(models.FriendRequest).where(models.FriendRequest.node_id == "node-retry")
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
    finally:
        session.close()


def test_friend_accept_retry_returns_existing_friend(local_client):
    session = server._session()
    try:
        session.add(
            models.FriendRequest(
                direction="out",
                status="pending",
                secret="s",
                request_token="accept-retry",
                node_id="node-r",
                name="R",
                url="http://127.0.0.1:19996",
                token="my-token-r",
            )
        )
        session.commit()
    finally:
        session.close()
    body = {
        "request_token": "accept-retry",
        "node": {
            "node_id": "node-r",
            "name": "R",
            "url": "http://127.0.0.1:19996",
            "token": "tok-r",
        },
    }
    first = local_client.post("/api/friend/accept", json=body)
    assert first.status_code == 200, first.text
    friend_id = first.json()["friend_id"]

    again = local_client.post("/api/friend/accept", json=body)
    assert again.status_code == 200, again.text
    assert again.json()["friend_id"] == friend_id
    assert again.json().get("retry") is True


# ---------------------------------------------------------------- 메타데이터 공백
def test_manifest_hashes_metadata_but_not_media(local_client, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    body = local_client.get(
        "/api/peer/manifest", params={"site": "twitter", "key": "k1"}, headers=headers(OWNER_TOKEN)
    ).json()
    entries = {item["rel"]: item for item in body["files"]}
    assert entries[".metadata/a.jpg.json"]["sha1"] == hashlib.sha1(b"{}").hexdigest()
    assert "sha1" not in entries["a.jpg"]


def test_plan_sync_detects_metadata_change_at_same_size():
    rel = ".metadata/a.jpg.json"
    local = {rel: {"rel": rel, "kind": "meta", "size": 10, "sha1": "a" * 40}}
    remote = {rel: {"rel": rel, "kind": "meta", "size": 10, "sha1": "b" * 40}}

    plan = peer_sync.plan_sync(local, remote)
    assert plan["same"] == 0
    assert [item["rel"] for item in plan["conflicts"]] == [rel]
    assert plan["conflicts"][0]["reason"] == "meta"
    assert plan["pull"] == []

    plan = peer_sync.plan_sync(local, remote, overwrite=True)
    assert [item["rel"] for item in plan["pull"]] == [rel]
    assert plan["conflicts"][0]["reason"] == "meta"


def test_plan_sync_reports_size_conflict_reason():
    local = {"x.jpg": {"rel": "x.jpg", "kind": "media", "size": 1}}
    remote = {"x.jpg": {"rel": "x.jpg", "kind": "media", "size": 2}}
    plan = peer_sync.plan_sync(local, remote)
    assert plan["conflicts"][0]["reason"] == "size"


def test_plan_sync_without_sha1_keeps_same_size_as_same():
    local = {"a.jpg": {"rel": "a.jpg", "kind": "media", "size": 5, "sha1": ""}}
    remote = {"a.jpg": {"rel": "a.jpg", "kind": "media", "size": 5}}
    assert peer_sync.plan_sync(local, remote)["same"] == 1


def test_entry_sample_and_count_kind():
    entries = [
        {"rel": "b.jpg", "kind": "media", "size": 3},
        {"rel": ".metadata/b.jpg.json", "kind": "meta", "size": 2},
    ]
    assert [item["rel"] for item in peer_sync.entry_sample(entries, 1)] == ["b.jpg"]
    assert peer_sync.count_kind(entries) == 1
    assert peer_sync.count_kind(entries, "media") == 1
    assert peer_sync.entry_sample([]) == []


def test_download_preserves_mtime(stub_server, tmp_path):
    url, _httpd = stub_server
    dest = tmp_path / "stamped.bin"
    stamp = 1_600_000_000.0
    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        client.download("twitter", "k1", "a.jpg", str(dest), mtime=stamp)
    assert dest.read_bytes() == b"payload-data"
    assert abs(dest.stat().st_mtime - stamp) < 2


@pytest.mark.parametrize("stamp", [None, 0, -5, "bad"])
def test_apply_mtime_ignores_invalid_values(tmp_path, stamp):
    path = tmp_path / "keep.bin"
    path.write_bytes(b"x")
    peer_sync.apply_mtime(str(path), stamp)
    assert path.read_bytes() == b"x"


def test_sync_peer_preview_lists_gap_samples(stub_server, monkeypatch, tmp_path):
    url, httpd = stub_server
    root = tmp_path / "local"
    (root / ".metadata").mkdir(parents=True)
    (root / "local-only.jpg").write_bytes(b"LOCAL")
    (root / ".metadata" / "local-only.jpg.json").write_text("{}", encoding="utf-8")
    stub = {
        "id": 1,
        "site": "twitter",
        "key": "k1",
        "name": "stub source",
        "directory": str(root),
        "exists": True,
    }
    monkeypatch.setattr(peer_sync, "local_sources", lambda _session: [stub])
    httpd.sources = [{"site": "twitter", "key": "k1", "name": "stub source", "exists": True}]
    httpd.manifest_files = [
        {"rel": "remote-only.png", "kind": "media", "size": 9, "mtime": 1},
        {
            "rel": ".metadata/remote-only.png.json",
            "kind": "meta",
            "size": 2,
            "mtime": 1,
            "sha1": hashlib.sha1(b"{}").hexdigest(),
        },
    ]

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"dry_run": True, "timeout": 5.0},
    )

    entry = report["sources"][0]
    assert report["ok"] is True
    assert entry["pull"] == 2 and entry["pull_meta"] == 1
    assert [item["rel"] for item in entry["pull_samples"]] == [
        ".metadata/remote-only.png.json",
        "remote-only.png",
    ]
    assert entry["push"] == 2 and entry["push_meta"] == 1
    assert {item["rel"] for item in entry["push_samples"]} == {
        "local-only.jpg",
        ".metadata/local-only.jpg.json",
    }
    assert entry["same"] == 0


def test_sync_peer_counts_manifest_failure_as_error(stub_server, monkeypatch, tmp_path):
    url, httpd = stub_server
    httpd.sources = [{"site": "twitter", "key": "k1", "name": "stub source"}]
    httpd.manifest_status = 500
    stub = {"site": "twitter", "key": "k1", "name": "stub source", "directory": str(tmp_path)}
    monkeypatch.setattr(peer_sync, "local_sources", lambda _session: [stub])

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"dry_run": True, "timeout": 5.0},
    )

    assert report["ok"] is False
    assert report["totals"]["errors"] == 1
    assert report["sources"][0]["errors"]


def _mark_online(friend_id: int) -> None:
    server._FRIEND_STATE["presence"][friend_id] = {
        "online": True,
        "hidden": False,
        "allows": dict(friends.DEFAULT_PERMISSIONS),
        "checked_at": time.time(),
        "error": None,
        "status": {},
        "node": {},
    }


def _capture_sync(monkeypatch):
    captured: dict = {}

    def fake_sync(peer, options=None, progress=None, on_source_done=None, should_stop=None):
        captured.clear()
        captured.update(options or {})
        captured["peer"] = peer
        return {
            "ok": True,
            "sources": [],
            "errors": [],
            "totals": {"pull": 0, "push": 0, "conflicts": 0, "bytes": 0, "errors": 0},
            "peer": {"id": peer.get("id")},
        }

    monkeypatch.setattr(peer_sync, "sync_peer", fake_sync)
    return captured


def test_friend_gaps_preview_uses_sync_settings(local_client, friend_row, monkeypatch):
    captured = _capture_sync(monkeypatch)
    _mark_online(friend_row)
    server.SETTINGS["peerOverwrite"] = True
    server.SETTINGS["peerVerify"] = False

    body = local_client.get("/api/friends/%d/gaps" % friend_row).json()

    assert body["ok"] is True
    assert captured["dry_run"] is True
    assert captured["conflict"] == "pull"  # 예전 overwrite 설정도 같은 정책으로 해석
    assert captured["verify"] is False


def test_friend_gaps_preview_defaults_match_settings(local_client, friend_row, monkeypatch):
    captured = _capture_sync(monkeypatch)
    _mark_online(friend_row)
    server.SETTINGS["peerOverwrite"] = False
    server.SETTINGS["peerVerify"] = True

    local_client.get("/api/friends/%d/gaps" % friend_row)

    assert captured["conflict"] == "skip"
    assert captured["verify"] is True


def test_friend_sync_dry_run_uses_sync_settings(local_client, friend_row, monkeypatch):
    captured = _capture_sync(monkeypatch)
    _mark_online(friend_row)
    server.SETTINGS["peerOverwrite"] = True
    server.SETTINGS["peerVerify"] = False

    response = local_client.post("/api/friends/%d/sync" % friend_row, json={"dry_run": True})

    assert response.status_code == 200, response.text
    assert captured["dry_run"] is True
    assert captured["conflict"] == "pull"
    assert captured["verify"] is False


# ---------------------------------------------------------------- 충돌 정책
def test_normalize_conflict_variants():
    assert peer_sync.normalize_conflict("PULL") == "pull"
    assert peer_sync.normalize_conflict(" Push ") == "push"
    assert peer_sync.normalize_conflict("bogus", True) == "pull"
    assert peer_sync.normalize_conflict(None, False) == "skip"
    assert peer_sync.normalize_conflict("") == "skip"


def _entry(rel, size, kind="media", sha1=""):
    return {"rel": rel, "kind": kind, "size": size, "mtime": 1.0, "sha1": sha1}


def test_plan_sync_push_policy_sends_my_version():
    local = {"a.jpg": _entry("a.jpg", 3)}
    remote = {"a.jpg": _entry("a.jpg", 5)}
    plan = peer_sync.plan_sync(local, remote, conflict="push")

    assert plan["pull"] == []
    assert [item["rel"] for item in plan["push"]] == ["a.jpg"]
    assert plan["conflicts"][0]["action"] == "push"
    assert plan["conflict_actions"] == {"skip": 0, "pull": 0, "push": 1}


def test_plan_sync_skip_policy_keeps_conflict_unresolved():
    local = {"a.jpg": _entry("a.jpg", 3)}
    remote = {"a.jpg": _entry("a.jpg", 5)}
    plan = peer_sync.plan_sync(local, remote)

    assert plan["pull"] == [] and plan["push"] == []
    assert plan["conflicts"][0]["action"] == "skip"
    assert plan["conflict_actions"]["skip"] == 1
    assert plan["same"] == 0


def test_plan_sync_pull_policy_moves_conflict_into_pull():
    local = {"a.jpg": _entry("a.jpg", 3)}
    remote = {"a.jpg": _entry("a.jpg", 5)}
    plan = peer_sync.plan_sync(local, remote, conflict="pull")

    assert [item["rel"] for item in plan["pull"]] == ["a.jpg"]
    assert plan["push"] == []
    assert plan["conflict_actions"]["pull"] == 1


def test_plan_sync_overwrite_flag_still_means_pull():
    local = {"a.jpg": _entry("a.jpg", 3)}
    remote = {"a.jpg": _entry("a.jpg", 5)}
    plan = peer_sync.plan_sync(local, remote, overwrite=True)

    assert [item["rel"] for item in plan["pull"]] == ["a.jpg"]
    assert plan["conflict_actions"]["pull"] == 1


# ---------------------------------------------------------------- 소스 편입
def test_adopt_remote_sources_creates_only_missing_ones(monkeypatch):
    created = []

    monkeypatch.setattr(
        peer_sync,
        "local_sources",
        lambda _session: [
            {"site": "twitter", "key": "k1", "name": "이미 있음", "directory": ""}
        ],
    )

    def fake_create(_session, payload):
        created.append(payload)
        return {"id": len(created), **payload}

    monkeypatch.setattr(peer_sync.models, "create_source", fake_create)
    monkeypatch.setattr(
        peer_sync,
        "find_local_source",
        lambda _session, site, key: {
            "site": site,
            "key": key,
            "name": "새 소스",
            "directory": "/tmp/new",
        },
    )

    pairs, errors = peer_sync.adopt_remote_sources(
        None,
        [
            {"site": "twitter", "key": "k1", "name": "이미 있음", "url": "http://x/1"},
            {"site": "twitter", "key": "k2", "name": "새 소스", "url": "http://x/2"},
            {"site": "twitter", "key": "k3", "name": "URL 없음", "url": ""},
        ],
    )

    assert errors == []
    assert [item["key"] for item in created] == ["k2"]
    assert created[0]["url"] == "http://x/2"
    assert [remote["key"] for _local, remote in pairs] == ["k2"]


def test_adopt_remote_sources_reports_creation_failure(monkeypatch):
    monkeypatch.setattr(peer_sync, "local_sources", lambda _session: [])

    def boom(_session, _payload):
        raise RuntimeError("db locked")

    monkeypatch.setattr(peer_sync.models, "create_source", boom)

    pairs, errors = peer_sync.adopt_remote_sources(
        None, [{"site": "twitter", "key": "k9", "name": "x", "url": "http://x/9"}]
    )

    assert pairs == []
    assert errors and "k9" in errors[0] and "db locked" in errors[0]


def test_adopt_remote_sources_writes_real_source_row():
    session = server._session()
    item = {
        "site": "testsite",
        "key": "adopt-1",
        "name": "편입 소스",
        "url": "https://example.com/u/1",
    }
    try:
        pairs, errors = peer_sync.adopt_remote_sources(session, [item])
        assert errors == []
        assert len(pairs) == 1
        local, remote = pairs[0]
        assert (local["site"], local["key"]) == ("testsite", "adopt-1")
        assert local["url"] == "https://example.com/u/1"
        assert local["name"] == "편입 소스"
        assert local["directory"]

        again, again_errors = peer_sync.adopt_remote_sources(session, [item])
        assert again == [] and again_errors == []
    finally:
        session.execute(
            delete(models.Source).where(models.Source.key == "adopt-1")
        )
        session.commit()
        session.close()


def test_sync_peer_previews_adoption_for_remote_only_source(stub_server, monkeypatch):
    url, httpd = stub_server
    httpd.sources = [
        {"site": "twitter", "key": "k9", "name": "새 소스", "url": "http://example/9"}
    ]
    httpd.manifest_files = [{"rel": "only.png", "kind": "media", "size": 12, "mtime": 1}]
    monkeypatch.setattr(peer_sync, "local_sources", lambda _session: [])

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"dry_run": True, "timeout": 5.0, "adopt": True},
    )

    assert report["ok"] is True
    assert report["adopted"] == [
        {
            "site": "twitter",
            "key": "k9",
            "name": "새 소스",
            "url": "http://example/9",
            "planned": True,
        }
    ]
    assert report["unmatched_remote"] == []
    entry = report["sources"][0]
    assert entry["adopted"] is True
    assert entry["pull"] == 1
    assert entry["pull_samples"][0]["rel"] == "only.png"


def test_sync_peer_adopts_and_pulls_source(stub_server, monkeypatch, tmp_path):
    url, httpd = stub_server
    httpd.sources = [
        {"site": "twitter", "key": "k9", "name": "새 소스", "url": "http://example/9"}
    ]
    httpd.manifest_files = [{"rel": "only.png", "kind": "media", "size": 12, "mtime": 1}]
    root = tmp_path / "adopted"
    monkeypatch.setattr(peer_sync, "local_sources", lambda _session: [])

    def fake_adopt(_session, items):
        local = {"site": "twitter", "key": "k9", "name": "새 소스", "directory": str(root)}
        return [(local, item) for item in items], []

    monkeypatch.setattr(peer_sync, "adopt_remote_sources", fake_adopt)

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"timeout": 5.0, "adopt": True},
    )

    assert report["ok"] is True
    assert report["adopted"][0]["planned"] is False
    assert report["adopted"][0]["directory"] == str(root)
    assert report["unmatched_remote"] == []
    entry = report["sources"][0]
    assert entry["adopted"] is True and entry["pull"] == 1
    assert (root / "only.png").read_bytes() == b"payload-data"


def test_sync_peer_skips_adoption_without_share_permission(stub_server, monkeypatch):
    url, httpd = stub_server
    httpd.sources = [
        {"site": "twitter", "key": "k9", "name": "새 소스", "url": "http://example/9"}
    ]
    monkeypatch.setattr(peer_sync, "local_sources", lambda _session: [])
    monkeypatch.setattr(
        peer_sync.PeerClient,
        "ping",
        lambda _self: {
            "ok": True,
            "name": "stub",
            "allows": {"share_sources": True, "share_files": False},
        },
    )

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"dry_run": True, "timeout": 5.0, "adopt": True},
    )

    assert report["adopted"] == []
    assert any("소스를 만들지 않았" in text for text in report["errors"])
    assert report["ok"] is False


def test_sync_peer_only_filter_limits_unmatched_lists(stub_server, monkeypatch):
    url, httpd = stub_server
    httpd.sources = [
        {"site": "twitter", "key": "k1", "name": "매칭", "url": "http://x/1"},
        {"site": "twitter", "key": "k2", "name": "다른 소스", "url": "http://x/2"},
    ]
    monkeypatch.setattr(
        peer_sync,
        "local_sources",
        lambda _session: [
            {"site": "twitter", "key": "k1", "name": "매칭", "directory": ""}
        ],
    )

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"dry_run": True, "timeout": 5.0, "sites": ["twitter:k1"]},
    )

    assert report["unmatched_remote"] == []
    assert len(report["sources"]) == 1


def test_friend_gaps_passes_site_filter(local_client, friend_row, monkeypatch):
    captured = _capture_sync(monkeypatch)
    _mark_online(friend_row)

    local_client.get("/api/friends/%d/gaps" % friend_row, params={"sites": ["twitter:k1"]})

    assert captured["sites"] == ["twitter:k1"]


def test_friend_settings_save_conflict_and_adopt(local_client):
    body = local_client.post(
        "/api/friends/settings", json={"conflict": "push", "adopt": True}
    ).json()

    assert body["settings"]["conflict"] == "push"
    assert body["settings"]["adopt"] is True
    assert body["settings"]["overwrite"] is False
    assert server.SETTINGS["peerConflict"] == "push"
    assert server.SETTINGS["peerAdoptRemote"] is True

    legacy = local_client.post("/api/friends/settings", json={"overwrite": True}).json()
    assert legacy["settings"]["conflict"] == "pull"
    assert server.SETTINGS["peerAdoptRemote"] is True


# ---------------------------------------------------------------- 이어받기(Range)
def test_download_resumes_from_partial_file(stub_server, tmp_path):
    url, httpd = stub_server
    payload = b"A" * 5000
    httpd.payload = payload
    httpd.sha1 = hashlib.sha1(payload).hexdigest()
    dest = tmp_path / "big.bin"
    (tmp_path / "big.bin.part").write_bytes(payload[:2000])

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        result = client.download("twitter", "k1", "big.bin", str(dest), size=len(payload))

    assert result["resumed"] is True
    assert httpd.ranges == ["bytes=2000-"]
    assert dest.read_bytes() == payload
    assert not (tmp_path / "big.bin.part").exists()


def test_download_restarts_when_partial_file_is_wrong(stub_server, tmp_path):
    url, httpd = stub_server
    payload = b"B" * 3000
    httpd.payload = payload
    httpd.sha1 = hashlib.sha1(payload).hexdigest()
    dest = tmp_path / "fixed.bin"
    (tmp_path / "fixed.bin.part").write_bytes(b"Z" * 1200)

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        result = client.download("twitter", "k1", "fixed.bin", str(dest))

    assert httpd.ranges == ["bytes=1200-"]  # 첫 시도만 이어받기
    assert httpd.hits == 2  # 검증 실패 → 부분 파일 버리고 처음부터
    assert result["resumed"] is False
    assert dest.read_bytes() == payload


def test_download_restarts_when_server_ignores_range(stub_server, tmp_path):
    url, httpd = stub_server
    payload = b"C" * 4000
    httpd.payload = payload
    httpd.sha1 = hashlib.sha1(payload).hexdigest()
    httpd.mode = "ignore_range"
    dest = tmp_path / "plain.bin"
    (tmp_path / "plain.bin.part").write_bytes(payload[:1000])

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        result = client.download("twitter", "k1", "plain.bin", str(dest))

    assert result["resumed"] is False
    assert dest.read_bytes() == payload


def test_download_drops_partial_file_larger_than_remote(stub_server, tmp_path):
    url, httpd = stub_server
    payload = b"D" * 500
    httpd.payload = payload
    httpd.sha1 = hashlib.sha1(payload).hexdigest()
    dest = tmp_path / "shrunk.bin"
    (tmp_path / "shrunk.bin.part").write_bytes(b"x" * 4000)  # 원본보다 큰 잔여물

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        client.download("twitter", "k1", "shrunk.bin", str(dest), size=len(payload))

    assert httpd.ranges == []  # 처음부터 받으므로 Range 를 보내지 않는다
    assert dest.read_bytes() == payload


def test_download_keeps_partial_file_after_transient_failure(stub_server, tmp_path):
    url, httpd = stub_server
    payload = b"E" * 2048
    httpd.payload = payload
    httpd.sha1 = hashlib.sha1(payload).hexdigest()
    httpd.mode = "reset_once"
    dest = tmp_path / "retry.bin"

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        client.download("twitter", "k1", "retry.bin", str(dest))

    assert dest.read_bytes() == payload
    assert httpd.hits == 2


def test_peer_file_supports_range_and_keeps_hash_header(live_server, source_dir):
    server.SETTINGS["peerToken"] = OWNER_TOKEN
    url = live_server + "/api/peer/file?site=twitter&key=k1&rel=a.jpg"
    request = urllib.request.Request(
        url, headers={peer_sync.TOKEN_HEADER: OWNER_TOKEN, "Range": "bytes=1-"}
    )

    with urllib.request.urlopen(request, timeout=10.0) as response:
        assert response.status == 206
        assert response.headers.get(peer_sync.SHA1_HEADER) == hashlib.sha1(b"AAA").hexdigest()
        assert response.headers.get(peer_sync.SIZE_HEADER) == "3"
        assert response.read() == b"AA"


# ---------------------------------------------------------------- 잔여물 정리
def test_cleanup_part_files_only_removes_stale_temp_files(tmp_path):
    old = time.time() - 8 * 24 * 3600
    (tmp_path / "a.jpg.part").write_bytes(b"x")
    os.utime(str(tmp_path / "a.jpg.part"), (old, old))
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.jpg.part.abc123").write_bytes(b"x")
    os.utime(str(tmp_path / "sub" / "b.jpg.part.abc123"), (old, old))
    fresh = tmp_path / "c.jpg.part"
    fresh.write_bytes(b"x")
    keep = tmp_path / "c.jpg"
    keep.write_bytes(b"media")

    removed = peer_sync.cleanup_part_files(str(tmp_path))

    assert removed == ["a.jpg.part", "sub/b.jpg.part.abc123"]
    assert keep.exists() and fresh.exists()
    assert peer_sync.cleanup_part_files("") == []
    assert peer_sync.cleanup_part_files(str(tmp_path / "missing")) == []


def test_sync_peer_reports_cleaned_temp_files(stub_server, monkeypatch, tmp_path):
    url, httpd = stub_server
    httpd.sources = [
        {"site": "twitter", "key": "k1", "name": "내 소스", "url": "http://x/1"}
    ]
    root = tmp_path / "src"
    root.mkdir()
    stale = root / "old.jpg.part"
    stale.write_bytes(b"x")
    old = time.time() - 8 * 24 * 3600
    os.utime(str(stale), (old, old))
    monkeypatch.setattr(
        peer_sync,
        "local_sources",
        lambda _session: [
            {"site": "twitter", "key": "k1", "name": "내 소스", "directory": str(root)}
        ],
    )

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"timeout": 5.0},
    )

    assert report["ok"] is True
    assert report["totals"]["cleaned"] == 1
    assert report["sources"][0]["cleaned"] == 1
    assert not stale.exists()


# ---------------------------------------------------------------- 해시 캐시
def test_sha1_file_cached_recomputes_after_change(tmp_path):
    path = tmp_path / "cached.bin"
    path.write_bytes(b"one")
    first = peer_sync.sha1_file_cached(str(path))
    assert first == hashlib.sha1(b"one").hexdigest()
    assert peer_sync.sha1_file_cached(str(path)) == first
    assert peer_sync._SHA1_CACHE  # 두 번째 호출은 캐시에서 나온다

    path.write_bytes(b"two")  # 크기는 같고 내용만 다름
    future = time.time() + 5
    os.utime(str(path), (future, future))

    assert peer_sync.sha1_file_cached(str(path)) == hashlib.sha1(b"two").hexdigest()
    assert peer_sync.sha1_file_cached(str(tmp_path / "missing.bin")) == ""


# ---------------------------------------------------------------- 자동 동기화/편입
def test_sync_peer_auto_mode_does_not_adopt_sources(stub_server, monkeypatch):
    url, httpd = stub_server
    httpd.sources = [
        {"site": "twitter", "key": "k9", "name": "새 소스", "url": "http://example/9"}
    ]
    httpd.manifest_files = [{"rel": "only.png", "kind": "media", "size": 12, "mtime": 1}]
    monkeypatch.setattr(peer_sync, "local_sources", lambda _session: [])
    called: list = []
    monkeypatch.setattr(
        peer_sync,
        "adopt_remote_sources",
        lambda _session, items: (called.append(list(items)), ([], []))[1],
    )

    report = peer_sync.sync_peer(
        {"id": 1, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"timeout": 5.0, "adopt": True, "auto": True},
    )

    assert called == []
    assert report["adopted"] == []
    assert report["auto"] is True
    assert "자동 동기화" in report["adopt_disabled"]
    assert [item["key"] for item in report["unmatched_remote"]] == ["k9"]


def test_friend_auto_sync_turns_adoption_off(local_client, friend_row, monkeypatch):
    captured: dict = {}

    def fake_start(nodes, options):
        captured.update(options or {})
        captured["nodes"] = nodes
        return {"ok": True, "started": True, "nodes": []}

    monkeypatch.setattr(server, "_peer_start_sync", fake_start)
    monkeypatch.setattr(server, "_presence_now", lambda *_args, **_kwargs: asyncio.sleep(0))
    _mark_online(friend_row)

    result = asyncio.run(server._friend_start_sync(friend_row, {}, auto=True))

    assert result["ok"] is True
    assert captured["adopt"] is False
    assert captured["auto"] is True


# ---------------------------------------------------------------- 친구 최근 결과
def test_store_friend_report_summarizes_and_exposes_it(local_client, friend_row):
    server._store_friend_report(
        friend_row,
        {
            "ok": False,
            "totals": {
                "pull": 3,
                "push": 1,
                "conflicts": 2,
                "resumed": 1,
                "cleaned": 0,
                "bytes": 4096,
                "errors": 1,
            },
            "errors": ["HTTP 500 - boom"],
            "adopted": [],
            "adopt_disabled": "자동 동기화에서는 소스를 만들지 않습니다.",
        },
    )

    body = local_client.get("/api/friends").json()
    item = [row for row in body["friends"] if row["id"] == friend_row][0]
    report = item["last_report"]

    assert report["ok"] is False
    assert report["pull"] == 3 and report["push"] == 1
    assert report["errors"] == 1
    assert report["error"].startswith("HTTP 500")
    assert report["adopt_disabled"].startswith("자동 동기화")
    assert report["at"]


def test_peer_run_sync_stores_friend_report(monkeypatch, friend_row):
    def fake_sync(peer, options=None, progress=None, on_source_done=None, should_stop=None):
        return {
            "ok": True,
            "peer": {"id": peer.get("id")},
            "sources": [],
            "adopted": [],
            "errors": [],
            "totals": {"pull": 2, "push": 0, "conflicts": 0, "resumed": 2, "cleaned": 0},
        }

    monkeypatch.setattr(peer_sync, "sync_peer", fake_sync)
    monkeypatch.setattr(server, "_touch_friend_synced", lambda _fid: None)
    node = server._friend_node(server._friend_row(friend_row))

    server._peer_run_sync([node], {}, None)

    report = server._friend_report(friend_row)
    assert report["pull"] == 2
    assert report["resumed"] == 2
    assert report["ok"] is True
# ---------------------------------------------------------------- 동기화 중지
def test_stop_endpoint_sets_flag_only_while_running(local_client):
    server._PEER_STATE["running"] = False
    server._PEER_STATE["stop_requested"] = False
    try:
        idle = local_client.post("/api/friends/sync/stop").json()
        assert idle["ok"] is False and idle["stopping"] is False

        server._PEER_STATE["running"] = True
        started = local_client.post("/api/friends/sync/stop").json()
        assert started["ok"] is True and started["stopping"] is True
        assert server._PEER_STATE["stop_requested"] is True

        status = local_client.get("/api/friends/status").json()
        assert status["sync"]["stopping"] is True
        assert status["sync"]["running"] is True
    finally:
        server._PEER_STATE["running"] = False
        server._PEER_STATE["stop_requested"] = False


def test_peer_run_sync_honours_stop_between_nodes(monkeypatch):
    seen = []

    def fake_sync(peer, options=None, progress=None, on_source_done=None, should_stop=None):
        seen.append(peer.get("id"))
        return {"ok": True, "peer": {"id": peer.get("id")}, "sources": [], "totals": {}, "errors": []}

    monkeypatch.setattr(peer_sync, "sync_peer", fake_sync)
    monkeypatch.setattr(server, "_peer_after_source", None)
    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return calls["n"] > 1  # 첫 소스는 처리, 두 번째에서 중지

    server._peer_run_sync([{"id": 1}, {"id": 2}], {}, None, should_stop=stop)
    assert seen == [1]


# ---------------------------------------------------------------- 공백 필터 기억
def test_friend_gaps_filter_is_remembered(local_client, friend_row):
    server._store_friend_gaps(friend_row, ["twitter:k1"])
    assert server._friend_gaps_sites(friend_row) == ["twitter:k1"]

    body = local_client.get("/api/friends").json()
    item = [row for row in body["friends"] if row["id"] == friend_row][0]
    assert item["gaps_sites"] == ["twitter:k1"]

    server._store_friend_gaps(friend_row, [])
    assert server._friend_gaps_sites(friend_row) == []


# ---------------------------------------------------------------- 전송 진행률(바이트)
def test_client_upload_reports_byte_progress(stub_server, tmp_path):
    """업로드 진행률 콜백: 보낸 바이트가 파일 크기까지 단조 증가한다."""
    url, httpd = stub_server
    payload = b"p" * 64
    src = tmp_path / "up.bin"
    src.write_bytes(payload)
    seen = []

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        client.upload("twitter", "k1", "up.bin", str(src), on_bytes=lambda d, t: seen.append((d, t)))

    assert seen, "진행률 콜백이 호출되지 않았다"
    assert seen[-1] == (len(payload), len(payload))
    assert all(done <= total for done, total in seen)


def test_client_upload_progress_survives_resume_offset(stub_server, tmp_path):
    """이어 올리기(offset)에서도 진행률은 전체 파일 기준으로 보고한다."""
    url, httpd = stub_server
    payload = b"r" * (peer_sync.RESUME_PROBE_MIN + 4096)
    src = tmp_path / "big.bin"
    src.write_bytes(payload)
    httpd.part = bytearray(payload[:8192])
    seen = []

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=10.0) as client:
        result = client.upload(
            "twitter", "k1", "big.bin", str(src), on_bytes=lambda d, t: seen.append((d, t))
        )

    assert result["resumed"] is True
    assert seen[-1] == (len(payload), len(payload))


def test_client_download_reports_byte_progress(stub_server, tmp_path):
    url, httpd = stub_server
    dest = tmp_path / "a.jpg"
    seen = []

    with peer_sync.PeerClient(url, OWNER_TOKEN, timeout=5.0) as client:
        result = client.download(
            "twitter", "k1", "a.jpg", str(dest), on_bytes=lambda d, t: seen.append((d, t))
        )

    assert seen, "진행률 콜백이 호출되지 않았다"
    assert seen[-1][0] == result["size"]
    assert seen[-1][0] == seen[-1][1]


def test_sync_peer_emits_byte_progress_events(stub_server, tmp_path, monkeypatch):
    """동기화 진행 이벤트에 파일 단위 바이트 진행률이 실린다."""
    url, httpd = stub_server
    httpd.manifest_files = [{"rel": "a.jpg", "kind": "media", "size": 3}]

    class _Session:
        def close(self):
            pass

    pairs = _cancellable_pairs(tmp_path)
    monkeypatch.setattr(peer_sync, "get_session", lambda: _Session())
    monkeypatch.setattr(peer_sync, "local_sources", lambda session: [])
    monkeypatch.setattr(peer_sync, "match_sources", lambda local, remote: (pairs, [], []))

    events = []
    peer_sync.sync_peer(
        {"id": 7, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"pull": True, "push": False, "timeout": 5.0},
        progress=events.append,
    )

    byte_events = [item for item in events if item.get("bytes_total")]
    assert byte_events
    assert byte_events[-1]["bytes_done"] == byte_events[-1]["bytes_total"] > 0


# ---------------------------------------------------------------- 중지 뒤 안내
def test_cancel_copy_reports_pending_and_resume_hint():
    note = peer_sync._cancel_note({"pending_files": 3, "pending_sources": 2})
    assert "남은 소스 2개" in note and "남은 파일 3개" in note

    hint = peer_sync._resume_hint({"pending_files": 3})
    assert "3개 파일" in hint and "이어서" in hint
    assert peer_sync._resume_hint({"pending_files": 0, "pending_sources": 0}) == ""


def test_sync_peer_cancel_counts_pending_sources(stub_server, tmp_path, monkeypatch):
    """중지되면 남은 소스 수와 재개 안내가 보고서에 남는다."""
    url, httpd = stub_server

    class _Session:
        def close(self):
            pass

    pairs = _cancellable_pairs(tmp_path)
    monkeypatch.setattr(peer_sync, "get_session", lambda: _Session())
    monkeypatch.setattr(peer_sync, "local_sources", lambda session: [])
    monkeypatch.setattr(peer_sync, "match_sources", lambda local, remote: (pairs, [], []))

    report = peer_sync.sync_peer(
        {"id": 7, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"pull": True, "push": False, "timeout": 5.0},
        should_stop=lambda: True,
    )

    assert report["cancelled"] is True
    assert report["pending_sources"] == len(pairs)
    assert "남은 소스 %d개" % len(pairs) in report["cancel_note"]
    assert "이어서" in report["resume_hint"]


def test_peer_sync_stop_endpoint_controls_manual_run(local_client):
    """피어 목록의 수동 동기화도 같은 중지 엔드포인트로 멈춘다."""
    server._PEER_STATE["running"] = False
    server._PEER_STATE["stop_requested"] = False
    try:
        idle = local_client.post("/api/peer/sync/stop").json()
        assert idle["ok"] is False and idle["stopping"] is False

        server._PEER_STATE["running"] = True
        started = local_client.post("/api/peer/sync/stop").json()
        assert started == {"ok": True, "stopping": True}
        assert local_client.get("/api/peer/status").json()["stopping"] is True
    finally:
        server._PEER_STATE["running"] = False
        server._PEER_STATE["stop_requested"] = False



# ---------------------------------------------------------------- 속도/남은 시간
def test_byte_rate_reports_speed_and_eta():
    """표본 두 개면 초당 속도와 남은 시간이 나온다."""
    samples = []
    assert peer_sync.byte_rate(0, 1000, 0.0, samples) == (0.0, 0.0)
    rate, eta = peer_sync.byte_rate(250, 1000, 1.0, samples)
    assert rate == 250.0
    assert eta == 3.0


def test_byte_rate_ignores_stalled_and_restarts_on_new_file():
    """속도가 0이면 표시하지 않고, 파일이 바뀌어 바이트가 줄면 다시 잰다."""
    samples = []
    peer_sync.byte_rate(100, 100, 0.0, samples)
    assert peer_sync.byte_rate(100, 100, 1.0, samples) == (0.0, 0.0)

    rate, eta = peer_sync.byte_rate(10, 60, 2.0, samples)
    assert rate == 0.0 and eta == 0.0  # 새 파일의 첫 표본
    rate, eta = peer_sync.byte_rate(40, 60, 3.0, samples)
    assert rate == 30.0
    assert eta == 0.0 or eta <= 1.0


def test_byte_rate_clips_samples_to_window():
    """창(4초)보다 오래된 표본은 버려 최근 속도만 반영한다."""
    samples = []
    assert peer_sync.byte_rate(0, 10_000, 0.0, samples)[0] == 0.0
    assert peer_sync.byte_rate(1_000, 10_000, 5.0, samples)[0] == 200.0
    assert peer_sync.byte_rate(9_000, 10_000, 6.0, samples)[0] == 8000.0


def test_sync_peer_emits_speed_and_eta_fields(stub_server, tmp_path, monkeypatch):
    """진행 이벤트에 속도/남은 시간 필드가 실린다(표본이 적으면 0)."""
    url, httpd = stub_server
    httpd.manifest_files = [{"rel": "a.jpg", "kind": "media", "size": 3}]

    class _Session:
        def close(self):
            pass

    pairs = _cancellable_pairs(tmp_path)
    monkeypatch.setattr(peer_sync, "get_session", lambda: _Session())
    monkeypatch.setattr(peer_sync, "local_sources", lambda session: [])
    monkeypatch.setattr(peer_sync, "match_sources", lambda local, remote: (pairs, [], []))

    events = []
    peer_sync.sync_peer(
        {"id": 7, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"pull": True, "push": False, "timeout": 5.0},
        progress=events.append,
    )

    byte_events = [item for item in events if item.get("bytes_total")]
    assert byte_events
    for event in byte_events:
        assert isinstance(event.get("bytes_per_sec"), int)
        assert isinstance(event.get("eta_seconds"), int)


def test_cancel_report_lists_pending_keys(stub_server, tmp_path, monkeypatch):
    """중지 보고서가 남은 소스 키를 알려 준다(이어서 동기화의 필터)."""
    url, httpd = stub_server

    class _Session:
        def close(self):
            pass

    pairs = _cancellable_pairs(tmp_path)
    monkeypatch.setattr(peer_sync, "get_session", lambda: _Session())
    monkeypatch.setattr(peer_sync, "local_sources", lambda session: [])
    monkeypatch.setattr(peer_sync, "match_sources", lambda local, remote: (pairs, [], []))

    report = peer_sync.sync_peer(
        {"id": 7, "name": "stub", "url": url, "token": OWNER_TOKEN},
        {"pull": True, "push": False, "timeout": 5.0},
        should_stop=lambda: True,
    )

    assert report["cancelled"] is True
    assert report["pending_keys"] == [peer_sync.key_text(pairs[0][0])]
