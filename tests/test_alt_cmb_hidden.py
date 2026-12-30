"""cmb 평탄화에서 원격 소실 게시물을 감추는지 확인한다.

``[RESCUED]`` 격리는 하드링크라 원본 폴더의 파일을 지우지 않는다. 하위폴더를
평탄화하는 cmb 는 원본 폴더를 그대로 훑으므로, 감사가 ``gone`` 으로 올린 게시물이
평탄화 뷰에 계속 보였다. 감추는 정책은 ``server._cmb_hidden_rels`` 가 정하고
(alt 는 원본 구조의 반영본이라 그대로 둔다), ``alt_paths`` 는 넘겨받은 목록만 적용한다.
"""

import os

from core import alt_paths, database, models, post_audit


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


def _names(directory):
    return sorted(os.listdir(str(directory)))


def test_cmb_sync_skips_hidden_rels(tmp_path):
    source = tmp_path / "source"
    _write(str(source / "live.jpg"), b"L")
    _write(str(source / "gone.jpg"), b"G")
    target = str(tmp_path / "cmb")
    config = {"cmb_paths": [target], "alt_mode": "copy"}

    report = alt_paths.sync(str(source), config, "cmb", skip_rels=["gone.jpg"])

    assert report["total_source_files"] == 1
    assert _names(target) == ["live.jpg"]


def test_cmb_prune_drops_copy_of_hidden_file(tmp_path):
    """이미 cmb 에 있던 격리본도 정리에서 사라진다(감춘이 반쪽이면 매번 다시 보인다)."""
    source = tmp_path / "source"
    _write(str(source / "live.jpg"), b"L")
    _write(str(source / "gone.jpg"), b"G")
    target = tmp_path / "cmb"
    _write(str(target / "live.jpg"), b"L")
    _write(str(target / "gone.jpg"), b"G")
    config = {"cmb_paths": [str(target)], "alt_mode": "copy"}

    report = alt_paths.prune(str(source), config, "cmb", skip_rels=["gone.jpg"])

    assert report["removed"] == 1
    assert _names(target) == ["live.jpg"]


def test_hidden_rels_only_applies_to_cmb():
    """alt 는 원본 구조의 반영본이므로 감추지 않는다."""
    import server

    assert server._cmb_hidden_rels("alt", "D:/x", 1, None) == set()
    # 소스가 아닌 아이템(폴더)은 감사 대상이 아니다.
    assert server._cmb_hidden_rels("cmb", "D:/x", None, None) == set()


def test_hidden_rels_covers_every_media_of_gone_post(tmp_path):
    """격리본에 딸린 파일 전체를 감춘다 — media_rel 한 줄로는 멀티 이미지를 못 덮는다."""
    site = "hidden-rels-site"
    lib = tmp_path / "lib"
    source_dir = lib / "folder" / "who"
    gone_names = [
        "2026-01-01 000000 - who - twitter - 902-1(a).jpg",
        "2026-01-01 000000 - who - twitter - 902-2(b).jpg",
    ]
    live_name = "2026-01-10 000000 - who - twitter - 900-1(c).jpg"
    stored_only = "2026-01-02 000000 - who - twitter - 903-1(d).jpg"
    for name in gone_names + [live_name, stored_only]:
        _write(str(source_dir / name), b"x")
    # 격리 저장소는 저장소 루트의 형제([RESCUED])에 같은 폴더 구조로 생긴다.
    store = tmp_path / post_audit.RESCUED_DIRNAME / "folder" / "who"
    for name in gone_names + [stored_only]:
        _write(str(store / name), b"x")

    session = database.SessionLocal()
    try:
        source = models.create_source(
            session,
            {
                "name": "hidden-rels",
                "url": "https://example.invalid/who",
                "site": site,
                "key": "who",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
        # 902 는 media_rel 이 없고(색인 전), 903 은 저장소에만 있는 파일을 가리킨다.
        session.add(
            models.PostMissing(site=site, source_id=source_id, post_id="902", state=post_audit.STATE_GONE)
        )
        session.add(
            models.PostMissing(
                site=site,
                source_id=source_id,
                post_id="903",
                state=post_audit.STATE_GONE,
                media_rel=stored_only,
            )
        )
        session.commit()
    finally:
        session.close()

    rels = post_audit.hidden_rels(str(source_dir), source_id, str(lib / "folder"), str(lib))

    assert {os.path.normpath(rel) for rel in rels} == {
        os.path.normpath(name) for name in gone_names + [stored_only]
    }
    assert os.path.normpath(live_name) not in {os.path.normpath(rel) for rel in rels}


def test_hidden_rels_ignores_restored_rows(tmp_path):
    """다시 목록에 나타난 게시물은 평탄화 뷰에 되돌아온다."""
    site = "hidden-restored-site"
    lib = tmp_path / "lib"
    source_dir = lib / "folder" / "who"
    name = "2026-01-01 000000 - who - twitter - 910-1(a).jpg"
    _write(str(source_dir / name), b"x")

    session = database.SessionLocal()
    try:
        source = models.create_source(
            session,
            {
                "name": "hidden-restored",
                "url": "https://example.invalid/who2",
                "site": site,
                "key": "who",
                "cyc_option": 1,
            },
        )
        source_id = int(source["id"])
        session.add(
            models.PostMissing(
                site=site,
                source_id=source_id,
                post_id="910",
                state=post_audit.STATE_RESTORED,
                media_rel=name,
            )
        )
        session.commit()
    finally:
        session.close()

    assert post_audit.hidden_rels(str(source_dir), source_id, str(lib / "folder"), str(lib)) == set()
