"""설정 화면의 'config 파일 열기' 동작.

`POST /api/settings/reveal-gallery-config` 는 데스크톱(loopback)에서만 허용되고,
앱 config(`data/gallery-dl.conf`)를 기본 편집기로 연다.
"""

import os

import server
from tests.conftest import pair_device


def auth(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


def test_open_gallery_config_opens_app_config(local_client, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr("server._open_config_in_editor", lambda path: opened.append(path))

    response = local_client.post("/api/settings/reveal-gallery-config")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True
    assert payload["path"].replace("\\", "/").endswith("data/gallery-dl.conf")
    assert opened == [payload["path"]]
    assert os.path.isfile(payload["path"])


def test_open_gallery_config_404_when_file_missing(local_client, monkeypatch, tmp_path):
    missing = str(tmp_path / "gallery-dl.conf")
    monkeypatch.setattr("core.gdl_executor.app_config_path", lambda: missing)
    opened: list[str] = []
    monkeypatch.setattr("server._open_config_in_editor", lambda path: opened.append(path))

    response = local_client.post("/api/settings/reveal-gallery-config")

    assert response.status_code == 404
    assert "config 파일이 없습니다" in response.json()["detail"]
    assert opened == []


def test_open_gallery_config_is_forbidden_for_remote_device(local_client, remote_client):
    token = pair_device(local_client, remote_client)["device_token"]

    response = remote_client.post("/api/settings/reveal-gallery-config", headers=auth(token))

    assert response.status_code == 403
    assert "지원하지 않는" in response.json()["detail"]


def _editor_choice(monkeypatch, available: dict[str, str]) -> list[str]:
    """Windows 편집기 선택 경로를 결정적으로 재현한다."""
    calls: list[list[str]] = []
    monkeypatch.setattr("server.platform.system", lambda: "Windows")
    monkeypatch.setattr("server.shutil.which", lambda name: available.get(name))
    monkeypatch.setattr(
        "server.subprocess.Popen", lambda args: calls.append(list(args))
    )
    server._open_config_in_editor("C:/tmp/gallery-dl.conf")
    return calls[0] if calls else []


def test_editor_prefers_code(monkeypatch):
    calls = _editor_choice(
        monkeypatch, {"code": "C:/VS Code/bin/code.cmd", "notepad": "C:/Windows/notepad.exe"}
    )
    assert calls == ["C:/VS Code/bin/code.cmd", os.path.normpath("C:/tmp/gallery-dl.conf")]


def test_editor_falls_back_to_notepad(monkeypatch):
    calls = _editor_choice(monkeypatch, {"notepad": "C:/Windows/notepad.exe"})
    assert calls == ["C:/Windows/notepad.exe", os.path.normpath("C:/tmp/gallery-dl.conf")]

