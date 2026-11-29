import pytest

from core import trash


@pytest.fixture
def trash_root(tmp_path, monkeypatch):
    root = tmp_path / "trash"
    monkeypatch.setattr(trash, "TRASH_ROOT", str(root))
    yield root


def _create_source(client, name, folder_id=None):
    payload = {"name": name, "url": "https://example.com/" + name}
    if folder_id is not None:
        payload["folder_id"] = folder_id
    response = client.post("/api/sources", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_source_delete_backup_and_restore(local_client, trash_root):
    old_id = _create_source(local_client, "trash-source-a")
    deleted = local_client.delete(f"/api/sources/{old_id}")
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["deleted"] is True
    trash_id = body["trash_id"]

    listed = local_client.get("/api/trash")
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == trash_id for item in listed.json()["items"])

    restored = local_client.post(f"/api/trash/{trash_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["sources"]
    new_id = restored.json()["sources"][0]
    source = local_client.get(f"/api/sources/{new_id}")
    assert source.status_code == 200
    assert source.json()["name"] == "trash-source-a"


def test_folder_delete_backup_restores_tree(local_client, trash_root):
    folder = local_client.post("/api/folders", json={"name": "trash-folder-a"})
    assert folder.status_code == 201, folder.text
    folder_id = folder.json()["id"]
    source_id = _create_source(local_client, "trash-tree-source", folder_id)

    deleted = local_client.delete(f"/api/folders/{folder_id}")
    assert deleted.status_code == 200, deleted.text
    trash_id = deleted.json()["trash_id"]

    restored = local_client.post(f"/api/trash/{trash_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["folders"]
    new_folder = restored.json()["folders"][0]
    child = local_client.get("/api/sources")
    assert any(item["name"] == "trash-tree-source" and item["folder_id"] == new_folder for item in child.json())
    assert local_client.get(f"/api/folders/{new_folder}").status_code == 200


def test_trash_delete_is_permanent(local_client, trash_root):
    source_id = _create_source(local_client, "trash-delete-permanent")
    trash_id = local_client.delete(f"/api/sources/{source_id}").json()["trash_id"]
    deleted = local_client.delete(f"/api/trash/{trash_id}")
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True
    assert local_client.get(f"/api/trash/{trash_id}/restore").status_code == 404


def test_profile_delete_backup_and_restore(local_client, trash_root):
    created = local_client.post("/api/profiles", json={
        "name": "trash-profile-a",
        "site": "twitter",
        "context_dir": "C:/tmp/trash-profile-a",
    })
    assert created.status_code == 201, created.text
    profile_id = created.json()["id"]
    deleted = local_client.delete(f"/api/profiles/{profile_id}")
    assert deleted.status_code == 200, deleted.text
    trash_id = deleted.json()["trash_id"]
    restored = local_client.post(f"/api/trash/{trash_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["profiles"]
    profile = local_client.get(f"/api/profiles/{restored.json()['profiles'][0]}")
    assert profile.status_code == 200
    assert profile.json()["name"] == "trash-profile-a"


def test_clear_logs_backup_and_restore(local_client, trash_root):
    from core import models
    from core.database import get_session

    session = get_session()
    try:
        session.add(models.GdlErrorLog(level="ERROR", category="test", message="trash-log-a"))
        session.add(models.GdlErrorLog(level="ERROR", category="test", message="trash-log-b"))
        session.commit()
    finally:
        session.close()

    cleared = local_client.post("/api/logs/clear", json={"level": "ERROR"})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["deleted"] >= 2
    trash_id = cleared.json()["trash_id"]
    restored = local_client.post(f"/api/trash/{trash_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["logs"] >= 2
