"""글 기록을 색인이 읽는지, 바뀐 게 없으면 스캔을 건너뛰는지 고정한다.

- 미디어별 JSON 이 사라진 글(병합 뒤)도 `.metadata/posts/<site>-<번호>.json` 에서
  지표·주소·작성자를 얻어야 한다. 87%의 글이 원래 파일명만으로 색인되므로 이 폴백이 없으면
  제목·좋아요·태그가 통째로 사라진다.
- 같은 글의 여러 장은 기록을 한 번만 연다(다페이지 글에서 파일 열기 84회 → 1회).
- 디렉터리 지문이 같으면 스캔을 건너뛴다(전체 재색인이 수십 초 걸리던 경로).
"""

import json
import os

from core import database, post_index, post_store, utils


def _media(directory, name, payload=b"\xff\xd8" + b"0" * 32):
    path = os.path.join(str(directory), name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(payload)
    return path


def _record(directory, payload, name=None):
    folder = post_store.records_directory(str(directory))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name or post_store.record_filename(payload.get("site"), payload.get("id")))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def _source(directory, site="pixiv"):
    return {
        "site": site,
        "key": "96522655",
        "name": "黒狐",
        "download_directory": str(directory),
    }


def _pixiv_record():
    return {
        "schema": post_store.SCHEMA,
        "site": "pixiv",
        "category": "pixiv",
        "id": "142772526",
        "title": "ドラゴンを飼いならす方法",
        "date": "2026-03-26 11:56:42",
        "post_url": "https://www.pixiv.net/artworks/142772526",
        "author": {"name": "黒狐", "id": "96522655"},
        "tags": ["ドラゴン", "original"],
        "likes": 42,
        "views": 1000,
        "rating": "safe",
        "media_count": 2,
        "files": [{"num": 0, "url": "https://i.pximg.net/0.png"}],
    }


def test_post_record_feeds_the_index_when_media_json_is_gone(tmp_path):
    directory = tmp_path
    _media(directory, "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-0(142772526_p0).png")
    _media(directory, "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-1(142772526_p1).png")
    _record(directory, _pixiv_record())

    posts = post_index.iter_source_posts(str(directory), _source(directory))

    assert len(posts) == 1
    row = posts[0]
    assert row["origin"] == "metadata"
    assert row["post_id"] == "142772526"
    assert row["title"] == "ドラゴンを飼いならす方法"
    assert row["post_url"] == "https://www.pixiv.net/artworks/142772526"
    assert row["counts"]["likes"] == 42
    assert row["counts"]["views"] == 1000
    assert row["media_count"] == 2
    assert "ドラゴン" in row["tags"]
    assert row["rating"] == "safe"


def test_record_is_opened_once_per_post(tmp_path, monkeypatch):
    directory = tmp_path
    for page in range(4):
        _media(
            directory,
            "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-%d(142772526_p%d).png" % (page, page),
        )
    _record(directory, _pixiv_record())

    calls = []
    original = post_store.read

    def counting_read(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(post_store, "read", counting_read)
    posts = post_index.iter_source_posts(str(directory), _source(directory))

    assert len(posts) == 1
    assert posts[0]["media_count"] == 4
    assert len(calls) == 1


def test_media_json_still_wins_over_the_record(tmp_path):
    directory = tmp_path
    name = "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-0(142772526_p0).png"
    _media(directory, name)
    _record(directory, _pixiv_record())
    meta = os.path.join(str(directory), utils.METADATA_DIRNAME, name + ".json")
    with open(meta, "w", encoding="utf-8") as handle:
        json.dump({"category": "pixiv", "id": "142772526", "title": "미디어 JSON 제목"}, handle, ensure_ascii=False)

    posts = post_index.iter_source_posts(str(directory), _source(directory))

    assert posts[0]["title"] == "미디어 JSON 제목"


def test_record_keys_cover_the_site_filename_shapes():
    """사이트마다 다른 파일명 꼴에서 글 번호를 뽑는다(병합 뒤 지표를 잇는 유일한 열쇠)."""
    cases = {
        # 꼬리 `-{n}(` 형식. `.bsky.social` 의 점에 속지 않아야 한다.
        "2024-02-02 104926 - taracod.bsky.social - bluesky - 3kkgjjejzgz2f-1(bafkrei).jpg": "3kkgjjejzgz2f",
        # 페이지 접미사
        "2026-03-25 113422 - taco1704 - instagram - 3860591769310699781-1.jpg": "3860591769310699781",
        "2012-11-22 094238 - dentyou - tumblr - 36275697530-1.jpg": "36275697530",
        # 번호 + 제목
        "2020-11-18 104127 - freeedon - furaffinity - 39253740 Lombax girl.jpg": "39253740",
        # 번호만
        "2026-10-10 150655 - woobin94 - e621 - 6769446.jpg": "6769446",
        # 제목의 괄호 때문에 꼬리 형식이 깨진 픽시브
        "2025-03-26 095848 - 黒狐 - pixiv - 森の気運 (ウェンティ)-0(128629782_p0).png": "128629782",
        # 제목이 괄호로 붙는 deviantart
        "2026-07-29 050401 - theposearchives - deviantart - 1359927837(Female Pinup Pose).jpg": "1359927837",
    }
    for name, expected in cases.items():
        assert expected in post_index.record_keys(name), name


def test_record_without_a_tail_format_still_feeds_the_index(tmp_path):
    directory = tmp_path
    _media(directory, "2026-10-10 150655 - woobin94 - e621 - 6769446.jpg")
    _record(
        directory,
        {
            "schema": post_store.SCHEMA,
            "site": "e621",
            "category": "e621",
            "id": "6769446",
            "title": "e621 제목",
            "likes": 110,
            "files": [{"num": 0, "url": "https://static1.e621.net/data/67/69/6769446.jpg"}],
        },
    )

    posts = post_index.iter_source_posts(str(directory), _source(directory, site="e621"))

    assert len(posts) == 1
    assert posts[0]["post_id"] == "6769446"
    assert posts[0]["origin"] == "metadata"
    assert posts[0]["counts"]["likes"] == 110


def test_carousel_filename_falls_back_to_the_moved_media_json(tmp_path):
    """파일마다 번호가 다른 글(인스타그램 캐러셀)은 옮겨 둔 원본으로 지표를 채운다."""
    directory = tmp_path
    name = "2026-04-30 135027 - jaredpike.art - instagram - 3886752502335573399-1.jpg"
    _media(directory, name)
    _record(
        directory,
        {
            "schema": post_store.SCHEMA,
            "site": "instagram",
            "category": "instagram",
            "id": "3886752516931740641",
            "likes": 4200,
            "files": [{"num": 1, "url": ""}],
        },
    )
    moved = post_store.moved_info_path(str(directory), name)
    os.makedirs(os.path.dirname(moved), exist_ok=True)
    with open(moved, "w", encoding="utf-8") as handle:
        json.dump({"category": "instagram", "id": "3886752502335573399", "likes": 4200}, handle)

    posts = post_index.iter_source_posts(str(directory), _source(directory, site="instagram"))

    assert len(posts) == 1
    assert posts[0]["post_id"] == "3886752502335573399"
    assert posts[0]["counts"]["likes"] == 4200


def test_dcinside_legacy_board_record_still_feeds_the_index(tmp_path):
    directory = tmp_path
    _media(directory, "2026-12-14 144057 - 어스름빛 - dcinside - 1001647-1(창작).png")
    _record(
        directory,
        {
            "category": "dcinside",
            "board": "furry",
            "id": "1001647",
            "title": "창작 글",
            "recommend": 7,
            "views": 133,
            "comment_total": 12,
        },
        name="furry-1001647.json",
    )

    posts = post_index.iter_source_posts(str(directory), _source(directory, "dcinside"))

    row = posts[0]
    assert row["origin"] == "metadata"
    assert row["title"] == "창작 글"
    # 디시 기록은 recommend/comment_total 이라는 이름을 쓴다.
    assert row["counts"]["likes"] == 7
    assert row["counts"]["views"] == 133
    assert row["counts"]["replies"] == 12


def test_should_scan_skips_an_unchanged_directory(tmp_path):
    directory = tmp_path
    _media(directory, "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-0(142772526_p0).png")
    source = _source(directory)
    source["id"] = 900001
    post_index._FINGERPRINTS.clear()

    assert post_index.should_scan(source) is True
    post_index.scan_source(source)
    assert post_index.should_scan(source) is False
    # 강제하면 지문과 무관하게 다시 훑는다.
    assert post_index.should_scan(source, force=True) is True

    _media(directory, "2026-03-27 090000 - 黒狐 - pixiv - 새 글-0(142772527_p0).png")
    assert post_index.should_scan(source) is True


def test_should_scan_notices_deletion(tmp_path):
    directory = tmp_path
    path = _media(directory, "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-0(142772526_p0).png")
    source = _source(directory)
    source["id"] = 900002
    post_index._FINGERPRINTS.clear()
    post_index.scan_source(source)

    os.remove(path)

    # 파일 수가 달라지면 전체 스캔이다(남은 행을 prune 해야 한다).
    assert post_index.should_scan(source) is True


def test_should_scan_never_skips_a_missing_directory(tmp_path):
    source = _source(tmp_path / "없는 폴더")
    source["id"] = 900003
    post_index._FINGERPRINTS.clear()
    # 디렉터리를 못 봤다 = "아직 못 봤다". 스캔해서 0건 상태를 남긴다(prune 은 호출측이 막는다).
    assert post_index.should_scan(source) is True


def test_refresh_source_skips_when_nothing_changed(tmp_path):
    directory = tmp_path
    _media(directory, "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-0(142772526_p0).png")
    source = _source(directory)
    source["id"] = 900004
    post_index._FINGERPRINTS.clear()
    post_index.scan_source(source)

    session = database.SessionLocal()
    try:
        result = post_index.refresh_source(session, source)
    finally:
        session.close()

    assert result["unchanged"] is True
    assert result["created"] == 0
    assert result["found"] is None


def test_refresh_sources_counts_unchanged(tmp_path):
    directory = tmp_path
    _media(directory, "2026-03-26 115642 - 黒狐 - pixiv - ドラゴン-0(142772526_p0).png")
    source = _source(directory)
    source["id"] = 900005
    post_index._FINGERPRINTS.clear()
    post_index.scan_source(source)

    result = post_index.refresh_sources([source], session_factory=database.SessionLocal)

    assert result["unchanged"] == 1
    assert result["sources"] == 1
    assert result["details"][0]["unchanged"] is True
