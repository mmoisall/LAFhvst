"""config 기반 사이트 자격증명 테스트.

e621 처럼 브라우저 쿠키가 아니라 gallery-dl config 의 `username` / `password` 로 인증하는
사이트를 프로파일 UI 에서 다룰 수 있어야 한다.

- 자격증명은 프로파일이 아니라 사이트 단위(앱 config)에 저장된다.
- `username` 만 있으면 gallery-dl 이 `password` 를 stdin 에서 받으려 하므로 저장 시점에 막는다.
- 프로파일 `proxy_url` 은 수집 명령에 `-o extractor.<site>.proxy=...` 로 전달된다.
"""

import asyncio
import json

import pytest

from core import database, dpi_relay, gdl_executor, models


def _isolate_app_config(monkeypatch, tmp_path):
    path = tmp_path / "gallery-dl.conf"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gdl_executor, "app_config_path", lambda: str(path))
    return path


def test_e621_uses_config_credentials():
    assert gdl_executor.SITE_CREDENTIAL_KEYS["e621"] == ("username", "password")
    assert gdl_executor.CREDENTIAL_LABELS["username"] == "Username"
    assert gdl_executor.CREDENTIAL_LABELS["password"] == "API Key"
    assert gdl_executor.CREDENTIAL_PAIRS["e621"] == ("username", "password")


def test_legacy_api_key_is_migrated_to_password(monkeypatch, tmp_path):
    """예전에 `api-key` 로 저장한 값은 gallery-dl 이 읽지 못하므로 `password` 로 옮긴다."""
    path = tmp_path / "gallery-dl.conf"
    path.write_text(
        json.dumps(
            {"extractor": {"e621": {"username": "hex", "api-key": "1nHrmzmsvJf26EhU1F7CjnjC"}}}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(gdl_executor, "app_config_path", lambda: str(path))

    changed = gdl_executor.migrate_legacy_credentials()

    assert changed == [{"site": "e621", "keys": ["api-key"]}]
    section = json.loads(path.read_text(encoding="utf-8"))["extractor"]["e621"]
    assert section["password"] == "1nHrmzmsvJf26EhU1F7CjnjC"
    assert "api-key" not in section
    assert section["username"] == "hex"


def test_legacy_migration_keeps_existing_password(monkeypatch, tmp_path):
    path = tmp_path / "gallery-dl.conf"
    path.write_text(
        json.dumps({"extractor": {"e621": {"api-key": "old", "password": "new"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(gdl_executor, "app_config_path", lambda: str(path))

    gdl_executor.migrate_legacy_credentials()

    section = json.loads(path.read_text(encoding="utf-8"))["extractor"]["e621"]
    assert section["password"] == "new"
    assert "api-key" not in section


def test_username_allows_short_values():
    assert gdl_executor.credential_min_length("username") == 2
    assert gdl_executor.credential_min_length("password") == gdl_executor.CREDENTIAL_MIN_LENGTH


def test_gelbooru_uses_api_key_and_user_id():
    """gelbooru 는 브라우저 쿠키 대신 `api-key` + `user-id` 로 인증한다."""
    assert gdl_executor.SITE_CREDENTIAL_KEYS["gelbooru"] == ("api-key", "user-id")
    assert gdl_executor.CREDENTIAL_LABELS["user-id"] == "User ID"
    assert gdl_executor.CREDENTIAL_PAIRS["gelbooru"] == ("api-key", "user-id")
    assert gdl_executor.credential_min_length("user-id") == 2


def test_gelbooru_credentials_need_both_keys(local_client, monkeypatch, tmp_path):
    _isolate_app_config(monkeypatch, tmp_path)

    response = local_client.post(
        "/api/site-credentials/gelbooru", json={"values": {"api-key": "a" * 64}}
    )

    assert response.status_code == 400
    assert "함께" in response.json()["detail"]


def test_gelbooru_credentials_saved_together(local_client, monkeypatch, tmp_path):
    path = _isolate_app_config(monkeypatch, tmp_path)

    response = local_client.post(
        "/api/site-credentials/gelbooru",
        json={"values": {"api-key": "a" * 64, "user-id": "943793"}},
    )
    assert response.status_code == 200, response.text

    section = json.loads(path.read_text(encoding="utf-8"))["extractor"]["gelbooru"]
    assert section["api-key"] == "a" * 64
    assert section["user-id"] == "943793"


def test_e621_credentials_need_both_keys(local_client, monkeypatch, tmp_path):
    _isolate_app_config(monkeypatch, tmp_path)

    response = local_client.post(
        "/api/site-credentials/e621", json={"values": {"username": "hex"}}
    )

    assert response.status_code == 400
    assert "함께" in response.json()["detail"]


def test_e621_credentials_saved_together(local_client, monkeypatch, tmp_path):
    path = _isolate_app_config(monkeypatch, tmp_path)

    response = local_client.post(
        "/api/site-credentials/e621",
        json={"values": {"username": "hex", "password": "1nHrmzmsvJf26EhU1F7CjnjC"}},
    )
    assert response.status_code == 200, response.text

    section = json.loads(path.read_text(encoding="utf-8"))["extractor"]["e621"]
    assert section["username"] == "hex"
    assert section["password"] == "1nHrmzmsvJf26EhU1F7CjnjC"


def test_e621_clearing_one_key_is_blocked(local_client, monkeypatch, tmp_path):
    _isolate_app_config(monkeypatch, tmp_path)
    saved = local_client.post(
        "/api/site-credentials/e621",
        json={"values": {"username": "hex", "password": "1nHrmzmsvJf26EhU1F7CjnjC"}},
    )
    assert saved.status_code == 200, saved.text

    response = local_client.post("/api/site-credentials/e621", json={"values": {"password": ""}})

    assert response.status_code == 400
    assert "함께" in response.json()["detail"]


def test_profile_proxy_becomes_extractor_option():
    option = gdl_executor.profile_proxy_option(
        {"site": "e621", "proxy_url": " http://100.122.164.18:8888 "}
    )
    assert option == ["-o", "extractor.e621.proxy=http://100.122.164.18:8888"]


def test_profile_proxy_covers_both_kemono_categories():
    """kemono 프로파일의 프록시는 pawchive 추출기와 레거시 kemono 추출기 모두에 걸린다."""
    option = gdl_executor.profile_proxy_option(
        {"site": "kemono", "proxy_url": "http://127.0.0.1:17845"}
    )
    assert option == [
        "-o",
        "extractor.pawchive.proxy=http://127.0.0.1:17845",
        "-o",
        "extractor.kemono.proxy=http://127.0.0.1:17845",
    ]


@pytest.mark.parametrize(
    "profile",
    [None, {}, {"site": "e621"}, {"site": "e621", "proxy_url": "  "}, {"proxy_url": "http://h:1"}],
)
def test_profile_proxy_option_skipped_when_incomplete(profile):
    assert gdl_executor.profile_proxy_option(profile) == []


def test_collect_passes_profile_proxy(monkeypatch, tmp_path):
    session = database.get_session()
    try:
        created = models.create_profile(
            session,
            {
                "name": "프록시 수집 테스트",
                "site": "e621",
                "context_dir": "",
                "proxy_url": "http://100.122.164.18:8888",
            },
        )
        profile_id = created["id"]
    finally:
        session.close()

    executed = []

    async def fake_start_process(command, cwd=None, env=None):
        executed.append(command)

        class _Process:
            returncode = 0

        return _Process()

    async def fake_wait(process, timeout=None, rate_limit_probe=None, on_line=None, stall_timeout=None):
        return {"returncode": 0, "stdout": "", "stderr": "", "timeout": False}

    monkeypatch.setattr(gdl_executor, "start_process", fake_start_process)
    monkeypatch.setattr(gdl_executor, "wait_process_streaming", fake_wait)

    try:
        asyncio.run(
            gdl_executor.collect_with_failover(
                {"url": "https://e621.net/posts?tags=woobin94", "site": "e621"},
                str(tmp_path / "download"),
                [],
                None,
                None,
                profile_id=profile_id,
            )
        )
    finally:
        session = database.get_session()
        try:
            models.delete_profile(session, profile_id)
        finally:
            session.close()

    assert executed, "프로파일이 가용하면 gallery-dl 이 실행되어야 합니다."
    command = executed[0]
    at = command.index("-o")
    assert command[at + 1] == "extractor.e621.proxy=http://100.122.164.18:8888"


def test_collect_passes_relay_proxy_for_gelbooru(monkeypatch, tmp_path):
    """SNI 차단 대상(gelbooru)은 수집 명령에 로컬 릴레이 프록시가 자동으로 붙는다."""
    relay_url = dpi_relay.start(port=0)
    assert relay_url, "릴레이 기동 실패(포트 바인드)"
    executed = []

    async def fake_start_process(command, cwd=None, env=None):
        executed.append(command)

        class _Process:
            returncode = 0

        return _Process()

    async def fake_wait(process, timeout=None, rate_limit_probe=None, on_line=None, stall_timeout=None):
        return {"returncode": 0, "stdout": "", "stderr": "", "timeout": False}

    monkeypatch.setattr(gdl_executor, "start_process", fake_start_process)
    monkeypatch.setattr(gdl_executor, "wait_process_streaming", fake_wait)

    try:
        asyncio.run(
            gdl_executor.collect_with_failover(
                {
                    "url": "https://gelbooru.com/index.php?page=post&s=list&tags=numbskull",
                    "site": "gelbooru",
                },
                str(tmp_path / "download"),
                [],
                None,
                None,
            )
        )
    finally:
        dpi_relay.stop()

    assert executed, "릴레이가 떠 있으면 gallery-dl 이 실행되어야 합니다."
    assert "extractor.gelbooru.proxy=" + relay_url in executed[0]
