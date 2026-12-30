"""대체경로 정리(prune)가 남의 파일·자기 파일을 지우지 않는지 확인한다.

두 가지 사고를 막는다.

1. cmb 는 이름이 겹치면 ``<상위폴더>__이름`` 으로 평탄화한다. 원본 파일 이름만
   보고 판정하면 그렇게 이름이 바뀐 파일을 "원본에 없다"고 오판해 매번 지우고
   다시 만든다(하드링크가 끊기고 재복사된다).
2. 상대 경로(``dup``)나 이름이 같은 ``default`` 는 여러 아이템이 같은 폴더로 모인다.
   그 폴더에서 정리를 돌리면 다른 아이템이 넣은 파일까지 사라진다.
"""

import os

from core import alt_paths


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


def test_cmb_prune_keeps_flattened_prefix_file(tmp_path):
    """sync 가 만든 ``상위폴더__이름`` 파일을 정리가 지우지 않는다."""
    source = tmp_path / "source"
    _write(str(source / "sub1" / "a.jpg"), b"AAA")
    _write(str(source / "sub2" / "a.jpg"), b"BBB")
    target = str(tmp_path / "cmb")
    config = {"cmb_paths": [target], "alt_mode": "copy"}

    synced = alt_paths.sync(str(source), config, "cmb")
    assert synced["conflicts"] == 1
    assert sorted(os.listdir(target)) == ["a.jpg", "sub2__a.jpg"]

    report = alt_paths.prune(str(source), config, "cmb")

    assert report["removed"] == 0
    assert sorted(os.listdir(target)) == ["a.jpg", "sub2__a.jpg"]


def test_cmb_prune_still_removes_stale_file(tmp_path):
    """원본에서 사라진 파일은 그대로 지운다(정리 기능 자체는 살아 있어야 한다)."""
    source = tmp_path / "source"
    _write(str(source / "keep.jpg"), b"K")
    target = tmp_path / "cmb"
    _write(str(target / "keep.jpg"), b"K")
    _write(str(target / "stale.jpg"), b"S")
    config = {"cmb_paths": [str(target)], "alt_mode": "copy"}

    report = alt_paths.prune(str(source), config, "cmb")

    assert report["removed"] == 1
    assert sorted(os.listdir(str(target))) == ["keep.jpg"]


def test_prune_skips_shared_target(tmp_path):
    """다른 아이템도 쓰는 폴더는 건너뛰고 그 사실을 보고한다."""
    source = tmp_path / "A"
    _write(str(source / "fromA.jpg"), b"A")
    shared = tmp_path / "shared"
    _write(str(shared / "fromB.jpg"), b"B")
    config = {"alt_paths": [str(shared)], "alt_mode": "copy"}

    report = alt_paths.prune(
        str(source), config, "alt", skip_targets=[str(shared)]
    )

    assert report["removed"] == 0
    assert report["skipped_targets"] == [str(shared)]
    assert sorted(os.listdir(str(shared))) == ["fromB.jpg"]


def test_prune_ignores_skip_list_when_target_not_shared(tmp_path):
    """공유 목록에 없는 대상은 예전처럼 정리한다."""
    source = tmp_path / "A"
    _write(str(source / "fromA.jpg"), b"A")
    own = tmp_path / "own"
    _write(str(own / "stale.jpg"), b"S")
    config = {"alt_paths": [str(own)], "alt_mode": "copy"}

    report = alt_paths.prune(
        str(source), config, "alt", skip_targets=[str(tmp_path / "other")]
    )

    assert report["removed"] == 1
    assert report["skipped_targets"] == []
    assert os.listdir(str(own)) == []


def test_shared_targets_detects_two_items_claiming_dup(tmp_path):
    """상대 경로를 쓰는 아이템이 둘이면 그 폴더가 공유 대상으로 잡힌다."""
    import server
    from core import models

    root = str(tmp_path / "alt_root")
    snapshot = server.SETTINGS.get("altRootDir")
    session = server.get_session()
    created = []
    try:
        for name in ("shared-probe-a", "shared-probe-b"):
            created.append(
                models.create_folder(
                    session, {"name": name, "config": {"alt_paths": ["dup"]}}
                )
            )
        server.SETTINGS["altRootDir"] = root
        shared = server._alt_shared_targets("alt")
    finally:
        for folder in created:
            models.delete_folder(session, folder["id"])
        session.close()
        server.SETTINGS["altRootDir"] = snapshot

    assert os.path.normpath(os.path.join(root, "dup")) in shared


def test_shared_targets_leaves_exclusive_target_alone(tmp_path):
    """이름이 다른 default 대상은 공유로 잡히지 않는다."""
    import server
    from core import models

    root = str(tmp_path / "alt_root")
    snapshot = server.SETTINGS.get("altRootDir")
    session = server.get_session()
    created = []
    try:
        for name in ("exclusive-probe-a", "exclusive-probe-b"):
            created.append(
                models.create_folder(
                    session, {"name": name, "config": {"alt_paths": ["default"]}}
                )
            )
        server.SETTINGS["altRootDir"] = root
        shared = server._alt_shared_targets("alt")
        resolved = [
            os.path.normpath(path)
            for path in alt_paths.resolve_targets(
                {"alt_paths": ["default"]},
                created[0]["save_path"],
                "alt",
                server._alt_root_dir("alt"),
            )
        ]
    finally:
        for folder in created:
            models.delete_folder(session, folder["id"])
        session.close()
        server.SETTINGS["altRootDir"] = snapshot

    assert resolved
    for path in resolved:
        assert path not in shared


def test_prune_endpoint_passes_shared_targets(local_client, monkeypatch):
    """정리 엔드포인트가 공유 폴더 목록을 prune 에 실제로 넘기는지 확인한다."""
    import server

    created = local_client.post(
        "/api/sources",
        json={"name": "prune-wiring", "url": "https://example.com/prune-wiring"},
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    calls = []

    def fake_prune(base_dir, config, kind, root_dir="", skip_targets=None, skip_rels=None):
        calls.append({"kind": kind, "skip_targets": skip_targets, "skip_rels": skip_rels})
        return {"kind": kind, "removed": 0, "skipped_targets": [], "errors": []}

    monkeypatch.setattr(server.alt_paths, "prune", fake_prune)
    try:
        response = local_client.post(
            f"/api/sources/{source_id}/alt-prune", json={"kind": "both"}
        )
        assert response.status_code == 200, response.text
        assert [call["kind"] for call in calls] == ["alt", "cmb"]
        assert all(isinstance(call["skip_targets"], set) for call in calls)
        # 감춤 목록은 평탄화 뷰(cmB)에만 넘긴다 — alt 는 원본 구조의 반영본이다.
        assert calls[0]["skip_rels"] == set()
        assert isinstance(calls[1]["skip_rels"], set)
    finally:
        local_client.delete(f"/api/sources/{source_id}")
