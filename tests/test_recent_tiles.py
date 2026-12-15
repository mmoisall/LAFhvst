"""최근 수집 타일: 축소본 캐시 제외와 정렬 두 가지.

배경: 갤러리 뷰어가 소스 폴더에 만드는 ``.laf_gallery_thumbs`` 축소본이 원본과 함께
색인됐다. 이름이 원본에서 파생돼(`a.jpg` → `a.jpg.jpg`) 게시물 ID 추출이 실패하고,
게시일 자리에 축소본의 mtime 이 들어가 "최근 수집" 상단을 축소본이 차지했다.
제외 상수가 점 없는 ``laf_gallery_thumbs`` 였던 동안에는 실제 폴더와 이름이 달라
한 번도 걸러지지 않았다.

계약:

- 색인은 ``.laf_gallery_thumbs`` 를 훑지 않는다(``utils.EXCLUDED_DIRNAMES``).
- ``collected_at`` 은 파일 mtime 이다 — 게시일과 다른 값이라 따로 저장한다.
- ``/api/home/recent?sort=collected`` 는 수집한 순으로, ``sort=posted`` 는 게시일
  최신순으로 정렬한다.
"""

from datetime import datetime, timedelta

import pytest

from core import database, models, post_index, utils


def _session():
    return database.SessionLocal()


def _clear_posts(session):
    for row in session.execute(models.select(models.PostIndex)).scalars().all():
        session.delete(row)
    session.commit()


def test_excluded_dirnames_cover_gallery_viewer_cache():
    """실제 폴더 이름이 제외 목록에 있어야 한다 — 여기가 어긋나면 81k 유령 행이 쌓인다."""
    assert utils.THUMBS_DIRNAME == ".laf_gallery_thumbs"
    assert ".laf_gallery_thumbs" in utils.EXCLUDED_DIRNAMES
    assert "laf_gallery_thumbs" in utils.EXCLUDED_DIRNAMES


@pytest.mark.parametrize("thumb_dirname", sorted(utils.THUMBS_DIRNAMES))
def test_scan_skips_gallery_thumbnail_cache(tmp_path, thumb_dirname):
    """축소본 캐시 폴더는 게시물을 만들지 않는다(점 유무 두 이름 모두)."""
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    original = "2026-01-01 000000 - who - twitter - 555-1(f).jpg"
    (source_dir / original).write_bytes(b"img")
    thumbs = source_dir / thumb_dirname
    thumbs.mkdir()
    (thumbs / (original + ".jpg")).write_bytes(b"thumb")

    posts = post_index.scan_source(
        {
            "id": 1,
            "site": "twitter",
            "key": "who",
            "name": "who",
            "download_directory": str(source_dir),
        }
    )

    assert len(posts) == 1, "축소본이 별도 게시물로 색인되면 안 된다"
    assert posts[0]["post_id"] == "555"
    assert thumb_dirname not in posts[0]["media_rel"]
    assert posts[0]["collected_at"] is not None, "수집 시각은 파일 mtime 이다"


def test_home_recent_sorts_by_posted_and_collected(local_client):
    session = _session()
    try:
        _clear_posts(session)
        now = datetime.now()
        # 소스가 끊긴 행(source_id NULL)은 썸네일을 만들 수 없어 최근 수집에서 빠진다.
        source = models.Source(
            name="정렬 소스",
            site="pixiv",
            key="sorting",
            url="https://example.invalid/sorting",
        )
        session.add(source)
        session.commit()
        # 게시일은 posted-new 가 최신이지만, 실제로 내려받은 것은 collected-new 가 나중이다.
        session.add(
            models.PostIndex(
                source_id=source.id,
                site="pixiv",
                uploader_key="a",
                uploader_name="posted-new",
                post_id="p-a",
                posted_at=now,
                collected_at=now - timedelta(days=30),
                media_rel="a.jpg",
            )
        )
        session.add(
            models.PostIndex(
                source_id=source.id,
                site="pixiv",
                uploader_key="b",
                uploader_name="collected-new",
                post_id="p-b",
                posted_at=now - timedelta(days=30),
                collected_at=now,
                media_rel="b.jpg",
            )
        )
        # 수집 시각을 아직 모르는 행(구 색인)은 게시일 순서로 뒤에 붙는다.
        session.add(
            models.PostIndex(
                source_id=source.id,
                site="pixiv",
                uploader_key="c",
                uploader_name="collected-unknown",
                post_id="p-c",
                posted_at=now - timedelta(days=1),
                collected_at=None,
                media_rel="c.jpg",
            )
        )
        session.commit()
    finally:
        session.close()

    posted = local_client.get(
        "/api/home/recent", params={"limit": 10, "sort": "posted"}
    ).json()
    assert posted["sort"] == "posted"
    assert [item["uploader"] for item in posted["items"]][:2] == [
        "posted-new",
        "collected-unknown",
    ]

    collected = local_client.get(
        "/api/home/recent", params={"limit": 10, "sort": "collected"}
    ).json()
    assert collected["sort"] == "collected"
    order = [item["uploader"] for item in collected["items"]]
    assert order.index("collected-new") < order.index("posted-new")
    assert order[-1] == "collected-unknown", "수집 시각 미상 행은 게시일로 뒤에 붙는다"
