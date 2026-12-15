"""DB 탭의 '삭제됨 저장소 열기'.

`[DELETED]` 는 저장소 루트(`[HVST]`)의 형제라 DB 폴더 행에 없다. 그래서 폴더 공개
API 로는 열 수 없고, `POST /api/library/reveal-deleted` 가 루트에서 경로를 계산해
탐색기로 연다. 아직 격리본이 없으면 없는 폴더를 만들지 않고 상위 폴더를 연다.
"""

import os

from tests.conftest import pair_device


def auth(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


def _library_root(monkeypatch, path: str) -> None:
    monkeypatch.setattr("core.models.library_root", lambda session: path)


def test_reveal_deleted_store_opens_sibling_of_library_root(
    local_client, monkeypatch, tmp_path
):
    lib = tmp_path / "LAF"
    (lib / "[HVST]").mkdir(parents=True)
    deleted = lib / "[DELETED]"
    deleted.mkdir()
    _library_root(monkeypatch, str(lib / "[HVST]"))
    opened: list[str] = []
    monkeypatch.setattr("server._open_in_explorer", lambda path: opened.append(path))

    response = local_client.post("/api/library/reveal-deleted")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["exists"] is True
    assert payload["path"] == os.path.normpath(str(deleted))
    assert opened == [payload["path"]]


def test_reveal_deleted_store_falls_back_to_nearest_parent(
    local_client, monkeypatch, tmp_path
):
    lib = tmp_path / "LAF"
    (lib / "[HVST]").mkdir(parents=True)
    _library_root(monkeypatch, str(lib / "[HVST]"))
    opened: list[str] = []
    monkeypatch.setattr("server._open_in_explorer", lambda path: opened.append(path))

    response = local_client.post("/api/library/reveal-deleted")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["exists"] is False
    assert payload["path"] == os.path.normpath(str(lib))
    assert opened == [payload["path"]]
    # 없는 격리 폴더를 만들지는 않는다(열기만 한다).
    assert not (lib / "[DELETED]").exists()


def test_reveal_deleted_store_requires_library_root(local_client, monkeypatch):
    _library_root(monkeypatch, "")
    opened: list[str] = []
    monkeypatch.setattr("server._open_in_explorer", lambda path: opened.append(path))

    response = local_client.post("/api/library/reveal-deleted")

    assert response.status_code == 404
    assert "저장소 루트" in response.json()["detail"]
    assert opened == []


def test_reveal_deleted_store_is_forbidden_for_remote_device(
    local_client, remote_client
):
    token = pair_device(local_client, remote_client)["device_token"]

    response = remote_client.post("/api/library/reveal-deleted", headers=auth(token))

    assert response.status_code == 403
