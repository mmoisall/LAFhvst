"""다운로드 형식 마이그레이션 도구(`tools/migrate_downloads.py`) 계약.

축이 셋이다.

① 미디어별 메타데이터(`.metadata/<파일명>.json`) → 글 기록 하나
② 글 기록 이름(`<갤러리>-<번호>.json` → `<site>-<번호>.json`)
③ 소스가 가리키지 않는 폴더(고아) — 분류만 하고, 병합은 `--merge-orphans` 를 줬을 때만

도구가 잘못 판단하면 파일이 사라지거나 엉뚱한 폴더로 모인다. 그래서 "무엇을 옮기고
무엇을 건드리지 않는지"를 여기서 고정한다.
"""

import json
import os

from core import database, dcinside, models, post_store, utils
from tools import migrate_downloads as migrate

PAGE = "2026-12-14 144057 - taracod - pixiv - 142772526-%d(제목).jpg"


def _session():
    return database.get_session()


def _tree(session, root, *, site, key, name):
    """루트 폴더(이름이 곧 절대 경로) 아래에 소스 하나. 실제 폴더도 만든다."""
    root_row = models.create_folder(session, {"name": str(root)})
    created = models.create_source(
        session,
        {
            "name": name,
            "site": site,
            "key": key,
            "url": "https://example.com/%s" % key,
            "folder_id": root_row["id"],
        },
    )
    row = next(item for item in migrate.source_rows(session) if item["id"] == created["id"])
    os.makedirs(row["dir"], exist_ok=True)
    return row


def _run(session, row, root, *, apply, merge_orphans):
    """이 테스트의 폴더 트리만 훑는 실행(다른 테스트가 만든 폴더와 섞이지 않게)."""
    return migrate.build_report(
        session,
        [row],
        [row],
        apply=apply,
        merge_orphans=merge_orphans,
        roots=[str(root)],
    )


def _page_json(directory, name, payload):
    """gallery-dl 이 남기는 미디어별 사이드카."""
    meta = os.path.join(directory, utils.METADATA_DIRNAME)
    os.makedirs(meta, exist_ok=True)
    path = os.path.join(meta, name + ".json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _dcinside_record(directory, board, number, payload=None):
    folder = post_store.records_directory(directory)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "%s-%s.json" % (board, number))
    record = {"site": "dcinside", "category": "dcinside", "board": board, "id": str(number)}
    record.update(payload or {})
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False)
    return path


def _pixiv_row(session, tmp_path):
    row = _tree(session, tmp_path, site="pixiv", key="60", name="taracod")
    for num in (0, 1):
        _page_json(
            row["dir"],
            PAGE % (num + 1),
            {
                "category": "pixiv",
                "id": 142772526,
                "num": num,
                "count": 2,
                "title": "제목",
                "total_bookmarks": 7,
            },
        )
    return row


# ------------------------------------------------------------------ ① 미디어 JSON
def test_report_plans_but_touches_nothing(tmp_path):
    session = _session()
    try:
        row = _pixiv_row(session, tmp_path)

        report = _run(session, row, tmp_path, apply=False, merge_orphans=False)

        assert report["media"]["groups"] == 1
        assert report["media"]["originals"] == 2
        assert report["media"]["records_written"] == 1
        assert report["media"]["moved"] == 0
        # 파일은 그대로다.
        assert os.path.isfile(
            os.path.join(row["dir"], utils.METADATA_DIRNAME, (PAGE % 1) + ".json")
        )
        assert post_store.read(post_store.record_path(row["dir"], "pixiv", "142772526")) is None
    finally:
        session.rollback()
        session.close()


def test_apply_writes_one_record_and_moves_page_json(tmp_path):
    session = _session()
    try:
        row = _pixiv_row(session, tmp_path)

        report = _run(session, row, tmp_path, apply=True, merge_orphans=False)

        assert report["media"]["moved"] == 2
        record = post_store.read(post_store.record_path(row["dir"], "pixiv", "142772526"))
        assert record is not None
        assert record["title"] == "제목"
        assert record["media_count"] == 2
        assert [item["num"] for item in record["files"]] == [0, 1]
        # 원본은 지우지 않고 `_media_json/` 으로 옮긴다(되돌리기 경로).
        moved = os.path.join(row["dir"], utils.METADATA_DIRNAME, "_media_json")
        assert len(os.listdir(moved)) == 2
        assert not [
            name
            for name in os.listdir(os.path.join(row["dir"], utils.METADATA_DIRNAME))
            if name.endswith(".json")
        ]
    finally:
        session.rollback()
        session.close()


def test_apply_is_idempotent(tmp_path):
    session = _session()
    try:
        row = _pixiv_row(session, tmp_path)
        _run(session, row, tmp_path, apply=True, merge_orphans=False)

        again = _run(session, row, tmp_path, apply=True, merge_orphans=False)

        assert again["media"]["groups"] == 0
        assert again["media"]["moved"] == 0
        assert again["records"]["renamed"] == 0
    finally:
        session.rollback()
        session.close()


# ------------------------------------------------------------------ ② 기록 이름
def test_apply_renames_dcinside_records_to_the_site_name(tmp_path):
    session = _session()
    try:
        row = _tree(session, tmp_path, site="dcinside", key="furry", name="수인 마이너 갤러리")
        legacy = _dcinside_record(row["dir"], "furry", "100", {"title": "낙서"})

        report = _run(session, row, tmp_path, apply=True, merge_orphans=False)

        assert report["records"]["renamed"] == 1
        target = post_store.record_path(row["dir"], "dcinside", "100")
        assert os.path.isfile(target)
        assert not os.path.exists(legacy)
        assert post_store.read(target)["title"] == "낙서"
        # 수집기가 쓰는 이름과 같아야 다음 수집이 옛 이름을 다시 만들지 않는다.
        assert dcinside.post_file_path(row["dir"], "furry", "100") == target
        assert dcinside.post_file_find(row["dir"], "furry", "100") == target
    finally:
        session.rollback()
        session.close()


# ------------------------------------------------------------------ ③ 고아 폴더
def test_scan_orphans_stops_at_source_folders(tmp_path):
    keep = tmp_path / "artist" / "_ x" / "twitter - 1 - keep"
    keep.mkdir(parents=True)
    (keep / "media").mkdir()
    old = tmp_path / "artist" / "_ x" / "twitter - 1 - old"
    old.mkdir()
    (old / "a.jpg").write_bytes(b"x")

    found = migrate.scan_orphans(
        [str(tmp_path)],
        {migrate._norm(keep)},
        {migrate._norm(tmp_path / "artist"), migrate._norm(tmp_path / "artist" / "_ x")},
    )

    # 소스 폴더(keep)와 그 안쪽(media), 폴더 체인(artist/_ x)은 고아가 아니다.
    assert [entry["name"] for entry in found] == ["twitter - 1 - old"]
    assert found[0]["files"] == 1


def test_classify_separates_kinds():
    rows = [
        {
            "id": 7,
            "site": "twitter",
            "key": "1695494457855270912",
            "name": "GAMOU",
            "dir": "/root/[Artist]/_ g/twitter - 1695494457855270912 - GAMOU",
        }
    ]
    names = [
        "twitter - 1695494457855270912 - old",
        "twitter - 999 - 다른 사람",
        "헬퍼 2 ： 킬베로스",
        ".laf_gallery_thumbs",
        "[RESCUED]",
        "[TACO] TACO Jikiden",
        "twitter - 1695494457855270912 - GAMOU_alt",
        "twitter - 1695494457855270912 - GAMOU_cmb",
    ]
    orphans = [
        {
            "path": "/root/[Artist]/_ g/" + name,
            "name": name,
            "kind": "user",
            "target": "",
            "files": 1,
        }
        for name in names
    ]

    migrate.classify(orphans, rows)

    kinds = {entry["name"]: entry["kind"] for entry in orphans}
    assert kinds["twitter - 1695494457855270912 - old"] == "legacy"
    assert kinds["twitter - 999 - 다른 사람"] == "unclaimed"
    assert kinds["헬퍼 2 ： 킬베로스"] == "user"
    assert kinds[".laf_gallery_thumbs"] == "cache"
    assert kinds["[RESCUED]"] == "quarantine"
    # `[...]` 로 시작한다고 다 격리는 아니다(사람이 만든 폴더).
    assert kinds["[TACO] TACO Jikiden"] == "user"
    # 대체경로 사본(`_alt`/`_cmb`)은 소스 접두사로 시작해도 병합 대상이 아니다.
    assert kinds["twitter - 1695494457855270912 - GAMOU_alt"] == "mirror"
    assert kinds["twitter - 1695494457855270912 - GAMOU_cmb"] == "mirror"
    legacy = next(entry for entry in orphans if entry["kind"] == "legacy")
    assert legacy["target"].endswith("twitter - 1695494457855270912 - GAMOU")
    assert legacy["source"] == 7


def test_merge_orphans_is_opt_in(tmp_path):
    session = _session()
    try:
        row = _tree(session, tmp_path, site="pixiv", key="60", name="taracod")
        old = tmp_path / "pixiv - 60 - old name"
        old.mkdir()
        (old / "only.jpg").write_bytes(b"only")

        _run(session, row, tmp_path, apply=True, merge_orphans=False)

        assert (old / "only.jpg").is_file()
        assert not os.path.exists(os.path.join(row["dir"], "only.jpg"))
    finally:
        session.rollback()
        session.close()


def test_merge_orphans_moves_files_and_keeps_conflicts(tmp_path):
    session = _session()
    try:
        row = _tree(session, tmp_path, site="pixiv", key="60", name="taracod")
        target = row["dir"]
        old = tmp_path / "pixiv - 60 - old name"
        old.mkdir()
        (old / "only.jpg").write_bytes(b"only")
        (old / "same.jpg").write_bytes(b"same")
        (old / "diff.jpg").write_bytes(b"old")
        with open(os.path.join(target, "same.jpg"), "wb") as handle:
            handle.write(b"same")
        with open(os.path.join(target, "diff.jpg"), "wb") as handle:
            handle.write(b"new")

        report = _run(session, row, tmp_path, apply=True, merge_orphans=True)

        assert len(report["merged"]) == 1
        assert not old.exists()  # 비게 된 옛 폴더는 정리된다
        assert os.path.isfile(os.path.join(target, "only.jpg"))
        # 같은 내용은 중복이라 지우고, 다른 내용은 `.dup` 으로 보존한다(유실 0).
        assert not os.path.exists(os.path.join(target, "same.jpg.dup"))
        with open(os.path.join(target, "diff.jpg"), "rb") as handle:
            assert handle.read() == b"new"
        with open(os.path.join(target, "diff.jpg.dup"), "rb") as handle:
            assert handle.read() == b"old"
    finally:
        session.rollback()
        session.close()


def test_orphan_scan_still_uses_all_sources_when_filtered(tmp_path):
    """`--source-id` 로 좁혀도 고아 판정은 **전체 소스** 를 기준으로 한다.

    좁힌 목록만 보면 나머지 소스의 폴더가 전부 고아로 보이고, `--merge-orphans` 를 주면
    남의 폴더를 끌어올 수 있다.
    """
    session = _session()
    try:
        first = _tree(session, tmp_path, site="pixiv", key="60", name="taracod")
        second = _tree(session, tmp_path, site="pixiv", key="61", name="other")

        report = migrate.build_report(
            session,
            [first],
            [first, second],
            apply=False,
            merge_orphans=False,
            roots=[str(tmp_path)],
        )

        assert report["orphans"] == []
    finally:
        session.rollback()
        session.close()


def test_merge_orphans_leaves_alt_path_mirrors_alone(tmp_path):
    """`_alt`/`_cmb` 는 대체경로 사본이다. 병합하면 중복으로 지워져 사본이 사라진다."""
    session = _session()
    try:
        row = _tree(session, tmp_path, site="pixiv", key="60", name="taracod")
        mirror = tmp_path / "pixiv - 60 - taracod_alt"
        mirror.mkdir()
        (mirror / "same.jpg").write_bytes(b"same")
        with open(os.path.join(row["dir"], "same.jpg"), "wb") as handle:
            handle.write(b"same")

        report = _run(session, row, tmp_path, apply=True, merge_orphans=True)

        assert report["merged"] == []
        assert (mirror / "same.jpg").is_file()
        assert [entry["kind"] for entry in report["orphans"]] == ["mirror"]
    finally:
        session.rollback()
        session.close()


def test_manifest_records_renames_and_merges(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MANIFEST_DIRNAME", str(tmp_path / "backups"))
    session = _session()
    try:
        row = _tree(session, tmp_path / "root", site="dcinside", key="furry", name="수인")
        _dcinside_record(row["dir"], "furry", "100")

        report = _run(session, row, tmp_path, apply=True, merge_orphans=False)
        path = migrate.write_manifest(report, True)

        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        assert payload["records"]["renamed"] == 1
        assert [entry["to"] for entry in payload["renames"]] == ["dcinside-100.json"]
        assert payload["orphans"] == []
    finally:
        session.rollback()
        session.close()


def test_manifest_is_not_written_without_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(migrate, "MANIFEST_DIRNAME", str(tmp_path / "backups"))
    empty = {
        "roots": [],
        "media": {},
        "records": {},
        "renames": [],
        "merged": [],
        "orphans": [],
    }

    assert migrate.write_manifest(empty, False) is None
    assert not (tmp_path / "backups").exists()
