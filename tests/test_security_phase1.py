"""Phase 1 보안 패치 회귀 테스트.

백엔드 전용 항목(SPEC §4 체크리스트 1~7, 9)을 검증한다:
- 원격 터널 HTTP/1.1 CRLF 인젝션 차단
- alt_paths 상대경로 `..` 탈출 차단
- gallery-dl Argument Injection 차단
- 피어 업로드 확장자 화이트리스트·크기 상한
- favicons/notifier SSRF IP 차단
- 업데이터 sha256 fail-closed·랜덤 임시 디렉터리
- server.py 설정 마스킹·_LOCAL_ONLY_SETTINGS·RBAC·api_e2e 400·peer_receive 검증

`server` 는 conftest 가 LAF_DB_PATH 를 지정한 뒤에만 import 한다(함수/픽스처 내부 import).
"""

import asyncio
import hashlib
import os
import zipfile

import pytest


# ---------------------------------------------------------------------------
# 1. core/remote_tunnel.py — HTTP/1.1 CRLF 인젝션 차단
# ---------------------------------------------------------------------------
def test_validate_http_request_parts_rejects_crlf_in_path_and_query():
    from core import remote_tunnel

    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/api/x\r\nInjected: 1", "", {})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/api/x", "a=1\nInjected: 2", {})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/api/x\x00y", "", {})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/api/x y", "", {})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/api/x", "a=1 2", {})


def test_validate_http_request_parts_rejects_bad_method():
    from core import remote_tunnel

    for method in ("", "get", "GET /x", "GE T", "GET\r\nX: 1"):
        with pytest.raises(ValueError):
            remote_tunnel._validate_http_request_parts(method, "/", "", {})


def test_validate_http_request_parts_rejects_bad_headers():
    from core import remote_tunnel

    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/", "", {"X-Evil": "a\r\nb"})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/", "", {"X-Evil": "a\x00b"})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/", "", {"X:Evil": "1"})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/", "", {"Bad Key": "1"})
    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "/", "", {"X-Evil\r": "1"})


def test_validate_http_request_parts_allows_normal_request():
    from core import remote_tunnel

    remote_tunnel._validate_http_request_parts(
        "GET", "/api/settings", "a=1&b=2", {"authorization": "Bearer xyz token"}
    )
    remote_tunnel._validate_http_request_parts("POST", "", "", {})  # path 없으면 "/" 폴백
    remote_tunnel._validate_http_request_parts("PUT", "/api/sources/1", "", {})


def test_validate_http_request_parts_rejects_non_slash_path():
    from core import remote_tunnel

    with pytest.raises(ValueError):
        remote_tunnel._validate_http_request_parts("GET", "api/x", "", {})


def test_local_request_rejects_crlf_before_opening_connection():
    """연결을 열기 전에 검증해야 한다(포트 1 에 아무도 없어도 ValueError)."""
    from core import remote_tunnel

    with pytest.raises(ValueError):
        asyncio.run(remote_tunnel.local_request(1, "GET", "/api/x\r\nInjected: 1"))
    with pytest.raises(ValueError):
        asyncio.run(
            remote_tunnel.local_request(1, "GET", "/api/x", headers={"X-Evil": "a\r\nb"})
        )


# ---------------------------------------------------------------------------
# 2. core/alt_paths.py — 상대경로 `..` 탈출 차단
# ---------------------------------------------------------------------------
_ALT_BASE = os.path.join("D:" + os.sep, "LAF", "source")
_ALT_ROOT = os.path.join("D:" + os.sep, "LAF", "alt")


def test_alt_paths_relative_dotdot_escape_is_excluded():
    from core import alt_paths

    config = {"alt_paths": ["../escape", "dup"]}
    targets = alt_paths.resolve_targets(config, _ALT_BASE, "alt", _ALT_ROOT)
    assert targets == [os.path.join(_ALT_ROOT, "dup")]


def test_alt_paths_dotdot_escape_without_root_is_excluded():
    from core import alt_paths

    config = {"alt_paths": ["../../escape"]}
    assert alt_paths.resolve_targets(config, _ALT_BASE, "alt", "") == []


def test_alt_paths_cmb_kind_also_blocks_escape():
    from core import alt_paths

    cmb_root = os.path.join("D:" + os.sep, "LAF", "cmb")
    config = {"cmb_paths": ["../escape"]}
    assert alt_paths.resolve_targets(config, _ALT_BASE, "cmb", cmb_root) == []


def test_alt_paths_absolute_and_default_still_work():
    from core import alt_paths

    external = os.path.join("D:" + os.sep, "special")
    config = {"alt_paths": [external, "default", "dup"]}
    targets = alt_paths.resolve_targets(config, _ALT_BASE, "alt", _ALT_ROOT)
    assert targets == [
        external,
        os.path.join(_ALT_ROOT, "source"),
        os.path.join(_ALT_ROOT, "dup"),
    ]


# ---------------------------------------------------------------------------
# 3. core/gdl_executor.py — Argument Injection 차단
# ---------------------------------------------------------------------------
def test_validate_gdl_url_rejects_option_injection():
    from core import gdl_executor

    for bad in ("-o extractor.x=y", "--cookies", "-", ""):
        with pytest.raises(ValueError):
            gdl_executor._validate_gdl_url(bad)
    with pytest.raises(ValueError):
        gdl_executor._validate_gdl_url(None)


def test_validate_gdl_url_rejects_non_http_scheme():
    from core import gdl_executor

    for bad in ("file:///etc/passwd", "ftp://example.com/x", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            gdl_executor._validate_gdl_url(bad)


def test_validate_gdl_url_accepts_http_urls():
    from core import gdl_executor

    assert gdl_executor._validate_gdl_url("https://x.com/user") == "https://x.com/user"
    assert gdl_executor._validate_gdl_url("  http://a.b/c  ") == "http://a.b/c"


def test_build_command_terminates_options_with_double_dash():
    from core import gdl_executor

    command = gdl_executor.build_command(
        "https://x.com/user", use_app_config=False, write_info_json=False
    )
    assert command[-2] == "--"
    assert command[-1] == "https://x.com/user"


def test_build_command_rejects_dash_prefixed_url():
    from core import gdl_executor

    with pytest.raises(ValueError):
        gdl_executor.build_command(
            "-o evil=1", use_app_config=False, write_info_json=False
        )


def test_run_gdl_returns_error_for_invalid_url(tmp_path):
    """잘못된 URL 은 예외가 아니라 ok=False 결과로 돌아온다."""
    from core import gdl_executor

    result = asyncio.run(gdl_executor.run_gdl("-o evil=1", str(tmp_path)))
    assert result["ok"] is False
    assert result["errors"]


# ---------------------------------------------------------------------------
# 4. core/peer_sync.py — 업로드 화이트리스트·크기 상한
# ---------------------------------------------------------------------------
def test_is_allowed_upload_rel_media_and_metadata():
    from core import peer_sync

    for rel in ("a.jpg", "sub/b.png", "clip.mp4", "photo.JPEG", ".metadata/a.jpg.json"):
        assert peer_sync.is_allowed_upload_rel(rel), rel


def test_is_allowed_upload_rel_rejects_executables_temp_and_traversal():
    from core import peer_sync

    for rel in (
        "evil.exe",
        "evil.ps1",
        "evil.bat",
        "evil.sh",
        "a.jpg.part",
        "x.json.tmp",
        "../escape.jpg",
        "/etc/passwd",
        "C:/Windows/win.ini",
        "sub/../../x.jpg",
        "",
        "no-extension",
    ):
        assert not peer_sync.is_allowed_upload_rel(rel), rel


def test_max_upload_bytes_is_2gib():
    from core import peer_sync

    assert peer_sync.MAX_UPLOAD_BYTES == 2 * 1024 * 1024 * 1024


# ---------------------------------------------------------------------------
# 5. core/favicons.py & core/notifier.py — SSRF IP 차단
# ---------------------------------------------------------------------------
def test_favicons_is_public_ip():
    from core import favicons

    assert favicons._is_public_ip("8.8.8.8") is True
    assert favicons._is_public_ip("1.1.1.1") is True
    for bad in (
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.1",
        "172.16.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "::1",
        "fe80::1",
        "224.0.0.1",
        "not-an-ip",
    ):
        assert favicons._is_public_ip(bad) is False, bad


def test_favicons_host_of_blocks_private_ip_literals():
    from core import favicons

    assert favicons.host_of("http://127.0.0.1/x") is None
    assert favicons.host_of("http://192.168.0.5/x") is None
    assert favicons.host_of("http://169.254.169.254/latest/meta-data") is None
    assert favicons.host_of("http://10.1.2.3/x") is None
    assert favicons.host_of("https://example.com/x") == "example.com"


def test_favicons_get_blocks_private_ip_without_network(monkeypatch):
    from core import favicons

    called = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: called.append(1))
    assert favicons._get("http://127.0.0.1/favicon.ico") is None
    assert favicons._get("http://169.254.169.254/latest/meta-data") is None
    assert favicons._get("http://[::1]/favicon.ico") is None
    assert called == []


def test_notifier_valid_url_blocks_metadata_band():
    from core import notifier

    assert not notifier._valid_url("http://169.254.169.254/latest/meta-data/")
    assert not notifier._valid_url("http://0.0.0.0/hook")
    assert not notifier._valid_url("http://[::]/hook")
    assert not notifier._valid_url("http://[fe80::1]/hook")


def test_notifier_valid_url_allows_loopback_and_domains():
    from core import notifier

    assert notifier._valid_url("http://127.0.0.1:8080/hook") is True
    assert notifier._valid_url("https://hooks.example.com/x") is True
    assert not notifier._valid_url("ftp://example.com/x")
    assert not notifier._valid_url("not-a-url")


def test_notifier_post_blocks_metadata_ip_without_network(monkeypatch):
    from core import notifier

    called = []
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: called.append(1))
    status, error = notifier._post(
        "http://169.254.169.254/latest/meta-data/", b"{}", "application/json"
    )
    assert status is None and error
    assert called == []


# ---------------------------------------------------------------------------
# 6. core/updater.py — fail-closed·랜덤 임시 디렉터리
# ---------------------------------------------------------------------------
def test_verify_download_fails_closed_without_sha256(tmp_path):
    from core import updater

    zip_path = tmp_path / "a.zip"
    zip_path.write_bytes(b"PK\x03\x04")
    with pytest.raises(ValueError):
        updater.verify_download(str(zip_path))
    with pytest.raises(ValueError):
        updater.verify_download(str(zip_path), expected_size=6)


def test_verify_download_checks_sha256_when_present(tmp_path):
    from core import updater

    data = b"zip-bytes"
    zip_path = tmp_path / "a.zip"
    zip_path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    updater.verify_download(
        str(zip_path), expected_size=len(data), expected_sha256="sha256:" + digest
    )
    with pytest.raises(ValueError):
        updater.verify_download(str(zip_path), expected_sha256="sha256:" + "0" * 64)


def test_apply_update_fails_closed_when_sha256_missing(monkeypatch, tmp_path):
    from core import updater

    monkeypatch.setattr(updater, "is_supported", lambda: True)
    zip_path = str(tmp_path / "fake.zip")
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("LAFhvst.exe", b"data")
    monkeypatch.setattr(updater, "download_release", lambda url, dest, progress=None: zip_path)
    result = updater.apply_update({"asset_url": "https://x/y.zip"})  # asset_sha256 없음
    assert result["ok"] is False
    assert updater.get_progress()["phase"] == "error"
    updater.set_progress("idle")


def test_launch_updater_uses_random_temp_dir(monkeypatch):
    import shutil

    from core import updater

    launched = {}

    class FakePopen:
        def __init__(self, command, **kwargs):
            launched["command"] = command

    monkeypatch.setattr(updater.subprocess, "Popen", FakePopen)
    script_path = updater.launch_updater("C:/stage", "C:/target", "LAFhvst.exe", pid=1234)
    try:
        assert os.path.basename(script_path) == "update.ps1"
        parent = os.path.basename(os.path.dirname(script_path))
        assert parent.startswith("lafhvst_update_")
        assert launched["command"][-1] == script_path
        with open(script_path, encoding="utf-8-sig") as handle:
            assert "$targetPid = 1234" in handle.read()
    finally:
        shutil.rmtree(os.path.dirname(script_path), ignore_errors=True)


# ---------------------------------------------------------------------------
# 7. server.py — 설정 마스킹·_LOCAL_ONLY_SETTINGS·RBAC·api_e2e·peer_receive
# ---------------------------------------------------------------------------
def test_masked_settings_redacts_nested_secrets():
    import server

    data = {
        "peerToken": "tok",
        "remoteE2EPrivateKey": "key",
        "remoteAgentToken": "agent",
        "peerNodes": [{"id": "n", "token": "t", "name": "x"}, "not-a-dict"],
        "friendInvites": [{"secret": "s", "token": "t", "code": "c", "memo": "m"}],
        "other": 1,
    }
    masked = server._masked_settings(data)
    assert masked["peerToken"] == ""
    assert masked["remoteE2EPrivateKey"] == ""
    assert masked["remoteAgentToken"] == ""
    assert masked["peerNodes"][0]["token"] == ""
    assert masked["peerNodes"][0]["name"] == "x"
    assert masked["peerNodes"][1] == "not-a-dict"
    invite = masked["friendInvites"][0]
    assert invite["secret"] == "" and invite["token"] == "" and invite["code"] == ""
    assert invite["memo"] == "m"
    assert masked["other"] == 1
    assert data["peerToken"] == "tok"  # 원본 dict 는 바뀌지 않는다


def test_preserve_peer_node_tokens_keeps_existing_on_empty():
    import server

    existing = [{"id": "n1", "url": "http://a:1", "token": "keep"}]
    incoming = [
        {"id": "n1", "url": "http://a:1", "token": ""},
        {"id": "n2", "url": "http://b:2", "token": ""},
    ]
    merged = server._preserve_peer_node_tokens(incoming, existing)
    assert merged[0]["token"] == "keep"
    assert merged[1]["token"] == ""


def test_local_only_settings_includes_new_keys():
    import server

    for key in ("notifyWebhookUrl", "friendInvites", "altRootDir", "cmbRootDir"):
        assert key in server._LOCAL_ONLY_SETTINGS, key


def test_settings_get_masks_secrets(local_client):
    import server

    saved = {
        key: server.SETTINGS.get(key)
        for key in ("peerToken", "remoteE2EPrivateKey", "peerNodes", "friendInvites")
    }
    server.SETTINGS["peerToken"] = "secret-peer-token"
    server.SETTINGS["remoteE2EPrivateKey"] = "private-key-material"
    server.SETTINGS["peerNodes"] = [
        {"id": "n1", "name": "peer", "url": "http://127.0.0.1:9999", "token": "node-token"}
    ]
    server.SETTINGS["friendInvites"] = [
        {"code": "invite-code", "secret": "invite-secret", "token": "t", "exp": 9999999999}
    ]
    try:
        payload = local_client.get("/api/settings").json()
        assert payload["peerToken"] == ""
        assert payload["remoteE2EPrivateKey"] == ""
        assert payload["remoteAgentToken"] == ""
        assert payload["peerNodes"][0]["token"] == ""
        invite = payload["friendInvites"][0]
        assert invite["secret"] == "" and invite["token"] == "" and invite["code"] == ""
        # 비밀 외 설정은 그대로 노출된다
        assert "remoteEnabled" in payload
    finally:
        for key, value in saved.items():
            server.SETTINGS[key] = value


def test_settings_post_response_is_masked_and_does_not_clear_secrets(local_client):
    import server

    saved_token = server.SETTINGS.get("peerToken")
    server.SETTINGS["peerToken"] = "secret-peer-token"
    try:
        response = local_client.post("/api/settings", json={})
        assert response.status_code == 200, response.text
        assert response.json()["peerToken"] == ""
        assert server.SETTINGS["peerToken"] == "secret-peer-token"
    finally:
        server.SETTINGS["peerToken"] = saved_token


def test_settings_post_preserves_peer_node_tokens_on_masked_roundtrip(local_client):
    import server

    saved = server.SETTINGS.get("peerNodes")
    server.SETTINGS["peerNodes"] = [
        {"id": "n1", "name": "peer", "url": "http://127.0.0.1:9999", "token": "keep-me"}
    ]
    try:
        masked = local_client.get("/api/settings").json()
        assert masked["peerNodes"][0]["token"] == ""
        response = local_client.post("/api/settings", json={"peerNodes": masked["peerNodes"]})
        assert response.status_code == 200, response.text
        assert server.SETTINGS["peerNodes"][0]["token"] == "keep-me"
    finally:
        server.SETTINGS["peerNodes"] = saved


def test_settings_remote_cannot_change_local_only_settings(local_client, remote_client):
    import server
    from tests.conftest import pair_device
    from tests.test_remote_access import auth

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    server.SETTINGS["remoteAllowDestructive"] = True  # manage 스코프는 통과시켜 마스킹 규칙만 검증
    try:
        for key, value in (
            ("notifyWebhookUrl", "http://169.254.169.254/x"),
            ("friendInvites", []),
            ("altRootDir", "D:/evil"),
            ("cmbRootDir", "D:/evil"),
        ):
            response = remote_client.post(
                "/api/settings", json={key: value}, headers=auth(token)
            )
            assert response.status_code == 403, (key, response.text)
    finally:
        server.SETTINGS["remoteAllowDestructive"] = False


def test_update_apply_is_local_only(local_client, remote_client):
    from tests.conftest import pair_device
    from tests.test_remote_access import auth

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    assert remote_client.post("/api/update/apply").status_code == 401
    response = remote_client.post("/api/update/apply", headers=auth(token))
    assert response.status_code == 403


def test_site_credentials_requires_manage_for_remote(local_client, remote_client):
    from tests.conftest import pair_device
    from tests.test_remote_access import auth

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    response = remote_client.post(
        "/api/site-credentials/pixiv",
        json={"values": {"refresh-token": "x" * 30}},
        headers=auth(token),
    )
    assert response.status_code == 403


def test_profiles_require_manage_for_remote(local_client, remote_client):
    from tests.conftest import pair_device
    from tests.test_remote_access import auth

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    assert remote_client.post("/api/profiles", json={}, headers=auth(token)).status_code == 403
    assert (
        remote_client.put("/api/profiles/1", json={}, headers=auth(token)).status_code == 403
    )


def test_sources_put_blocks_remote_alt_paths(local_client, remote_client):
    from tests.conftest import pair_device
    from tests.test_remote_access import auth

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    # control 스코프는 sources PUT 을 통과하고(없는 소스면 404), alt_paths 를 포함하면 403 이다.
    response = remote_client.put(
        "/api/sources/999999", json={"name": "x"}, headers=auth(token)
    )
    assert response.status_code == 404
    response = remote_client.put(
        "/api/sources/999999",
        json={"config": {"alt_paths": ["D:/evil"]}},
        headers=auth(token),
    )
    assert response.status_code == 403
    response = remote_client.put(
        "/api/sources/999999",
        json={"config": {"cmb_paths": ["D:/evil"]}},
        headers=auth(token),
    )
    assert response.status_code == 403


def test_folders_put_blocks_remote_alt_paths(local_client, remote_client):
    from tests.conftest import pair_device
    from tests.test_remote_access import auth

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    response = remote_client.put(
        "/api/folders/999999", json={"name": "x"}, headers=auth(token)
    )
    assert response.status_code == 404
    response = remote_client.put(
        "/api/folders/999999",
        json={"config": {"alt_paths": ["D:/evil"]}},
        headers=auth(token),
    )
    assert response.status_code == 403


def test_alt_sync_requires_manage_for_remote(local_client, remote_client):
    from tests.conftest import pair_device
    from tests.test_remote_access import auth

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]
    assert (
        remote_client.post("/api/sources/1/alt-sync", json={}, headers=auth(token)).status_code
        == 403
    )
    assert (
        remote_client.post("/api/folders/1/alt-sync", json={}, headers=auth(token)).status_code
        == 403
    )


# --- E2E 봉투 안 요청의 형식 검증(ValueError → 400) -------------------------
@pytest.fixture
def e2e_phone(local_client, remote_client):
    from tests.conftest import enable_remote
    from tests.test_e2e import Phone

    enable_remote(local_client)
    payload = local_client.get("/api/remote/status").json()
    pair = payload["pair"]
    token = pair["link"].split("#t=")[1].split("&")[0]
    phone = Phone(remote_client, pair["app_public_key"], token)
    phone.pair()
    return phone


@pytest.fixture
def e2e_listener():
    import server
    from core.remote_listener import RemoteListener

    listener = RemoteListener(server.app)
    port = server.SERVER_PORT + 1
    assert listener.start(port), "원격 리스너 기동 실패"
    previous = server._remote_listener
    server._remote_listener = listener
    try:
        yield listener
    finally:
        server._remote_listener = previous
        listener.stop()


def test_e2e_rejects_crlf_path_with_400(e2e_phone, e2e_listener):
    blob = e2e_phone.envelope("GET", "/api/x\r\nInjected: 1")
    response = e2e_phone.client.post(
        "/api/e2e", content=blob, headers={"Content-Type": "application/octet-stream"}
    )
    assert response.status_code == 400, response.text
    assert "잘못된" in response.json()["detail"]


def test_e2e_rejects_header_injection_with_400(e2e_phone, e2e_listener):
    from core import remote_crypto

    blob = remote_crypto.encode_request(
        e2e_phone.device_id,
        e2e_phone.counter,
        e2e_phone.session_key(),
        method="GET",
        path="/api/version",
        query="",
        headers={
            "authorization": "Bearer " + e2e_phone.device_token,
            "x-evil": "a\r\nb",
        },
        body=b"",
    )
    e2e_phone.counter += 1
    response = e2e_phone.client.post(
        "/api/e2e", content=blob, headers={"Content-Type": "application/octet-stream"}
    )
    assert response.status_code == 400, response.text


# --- peer_receive 업로드 검증 ------------------------------------------------
@pytest.fixture
def peer_source(tmp_path, monkeypatch):
    import server

    root = tmp_path / "src"
    root.mkdir()
    (root / "a.jpg").write_bytes(b"AAA")
    stub = {
        "id": 1,
        "site": "twitter",
        "key": "k1",
        "name": "fixture",
        "directory": str(root),
        "exists": True,
    }
    monkeypatch.setattr(
        server,
        "_peer_find_source",
        lambda session, site, key: stub if (site, key) == ("twitter", "k1") else None,
    )
    saved = server.SETTINGS.get("peerToken")
    server.SETTINGS["peerToken"] = "owner-token-0123456789"
    try:
        yield root
    finally:
        server.SETTINGS["peerToken"] = saved


def _peer_headers():
    from core import peer_sync

    return {peer_sync.TOKEN_HEADER: "owner-token-0123456789"}


def test_peer_upload_rejects_disallowed_extensions(peer_source, local_client):
    for rel in ("evil.exe", "evil.ps1", "evil.bat", "a.jpg.part", "x.json.tmp"):
        response = local_client.post(
            "/api/peer/file",
            params={"site": "twitter", "key": "k1", "rel": rel},
            content=b"data",
            headers=_peer_headers(),
        )
        assert response.status_code == 400, (rel, response.text)


def test_peer_upload_rejects_path_traversal(peer_source, local_client, tmp_path):
    response = local_client.post(
        "/api/peer/file",
        params={"site": "twitter", "key": "k1", "rel": "../escape.jpg"},
        content=b"data",
        headers=_peer_headers(),
    )
    assert response.status_code == 400
    assert not (tmp_path / "escape.jpg").exists()


def test_peer_upload_accepts_media_and_metadata(peer_source, local_client):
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
        headers=_peer_headers(),
    )
    assert response.status_code == 201, response.text
    assert (peer_source / "new" / "sub" / "c.jpg").read_bytes() == data

    meta = b"{}"
    response = local_client.post(
        "/api/peer/file",
        params={
            "site": "twitter",
            "key": "k1",
            "rel": ".metadata/new/sub/c.jpg.json",
            "size": len(meta),
            "sha1": hashlib.sha1(meta).hexdigest(),
        },
        content=meta,
        headers=_peer_headers(),
    )
    assert response.status_code == 201, response.text


def test_peer_upload_rejects_oversize_declared_size(peer_source, local_client):
    from core import peer_sync

    response = local_client.post(
        "/api/peer/file",
        params={
            "site": "twitter",
            "key": "k1",
            "rel": "big.jpg",
            "size": peer_sync.MAX_UPLOAD_BYTES + 1,
        },
        content=b"",
        headers=_peer_headers(),
    )
    assert response.status_code == 413


def test_peer_upload_streaming_limit_removes_temp(peer_source, local_client, monkeypatch):
    from core import peer_sync

    monkeypatch.setattr(peer_sync, "MAX_UPLOAD_BYTES", 8)
    data = b"x" * 100
    response = local_client.post(
        "/api/peer/file",
        params={"site": "twitter", "key": "k1", "rel": "big.jpg"},
        content=data,
        headers=_peer_headers(),
    )
    assert response.status_code == 413, response.text
    assert not (peer_source / "big.jpg").exists()
    assert not list(peer_source.glob("big.jpg.part*"))
