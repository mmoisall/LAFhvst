"""소스 게시물 태그(post_index) → 편집 창 자동완성 어휘.

`/api/tags` 는 손으로 넣은 태그만 센다(실DB 기준 7개). 반면 `post_index` 에는 글이
1,500여 개, 태그가 3,800가지 있다. 그 소스의 게시물에 실제로 붙은 태그를 후보로
주면 어휘를 손으로 채우지 않아도 된다 — 단, 다른 소스의 태그가 섞이면 안 된다.
"""

import json
import os

import pytest
from sqlalchemy import delete

from core import database, models
from core.models import GdlErrorLog, PostIndex, Source

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


@pytest.fixture()
def session():
    db = database.SessionLocal()
    # `gdl_error_logs.source_id` 만 ondelete 가 없어서, 다른 테스트가 남긴 로그가 있으면
    # `DELETE FROM sources` 가 FK 위반으로 죽고 그 세션이 잠긴 채 남는다(이후 테스트가
    # `database is locked` 로 무너진다). 참조하는 쪽부터 지운다.
    for model in (GdlErrorLog, PostIndex, Source):
        db.execute(delete(model))
    db.commit()
    try:
        yield db
    finally:
        for model in (GdlErrorLog, PostIndex, Source):
            db.execute(delete(model))
        db.commit()
        db.close()


def _source(session, name="태그소스", key="post_tag_acct"):
    row = Source(name=name, site="twitter", key=key, url="https://example.invalid/" + key)
    session.add(row)
    session.flush()
    return row


def _post(session, source, post_id, tags):
    row = PostIndex(
        source_id=source.id,
        site="twitter",
        post_id=str(post_id),
        tags=json.dumps(tags, ensure_ascii=False),
    )
    session.add(row)
    session.flush()
    return row


def test_counts_tags_of_that_source_only(session):
    mine = _source(session)
    other = _source(session, name="다른소스", key="other_acct")
    _post(session, mine, 1, ["anthro", "R-18"])
    _post(session, mine, 2, ["anthro", "ケモノ"])
    _post(session, other, 3, ["anthro", "anthro", "anthro"])
    session.commit()

    result = models.source_post_tags(session, mine.id)

    assert result["posts"] == 2
    by_name = {row["name"]: row["count"] for row in result["tags"]}
    assert by_name == {"anthro": 2, "R-18": 1, "ケモノ": 1}
    # 빈도 내림차순 — 처음 보이는 후보가 그 소스의 대표 태그다.
    assert result["tags"][0]["name"] == "anthro"


def test_case_variants_are_counted_together(session):
    source = _source(session)
    _post(session, source, 1, ["Anthro", "anthro", "ANTHRO"])
    session.commit()

    tags = models.source_post_tags(session, source.id)["tags"]

    assert len(tags) == 1
    assert tags[0]["count"] == 3


def test_limit_caps_the_vocabulary(session):
    source = _source(session)
    _post(session, source, 1, ["a", "b", "c", "d", "e"])
    session.commit()

    assert len(models.source_post_tags(session, source.id, limit=2)["tags"]) == 2


def test_source_without_posts_yields_empty_vocabulary(session):
    source = _source(session)
    session.commit()

    assert models.source_post_tags(session, source.id) == {"posts": 0, "tags": []}


def test_broken_tag_json_is_skipped(session):
    source = _source(session)
    _post(session, source, 1, ["ok"])
    row = PostIndex(source_id=source.id, site="twitter", post_id="2", tags="{not json")
    session.add(row)
    session.commit()

    tags = models.source_post_tags(session, source.id)["tags"]

    assert [tag["name"] for tag in tags] == ["ok"]


def test_endpoint_serves_the_vocabulary(session, local_client):
    source = _source(session)
    _post(session, source, 1, ["anthro", "R-18"])
    session.commit()

    response = local_client.get("/api/sources/%d/post-tags" % source.id)

    assert response.status_code == 200, response.text
    assert response.json()["tags"][0]["name"] in {"anthro", "R-18"}
    assert local_client.get("/api/sources/999999/post-tags").status_code == 404


def test_tag_input_merges_post_tags_when_editing_a_source():
    script = _read("js", "modals.js")
    api = _read("js", "api.js")

    assert "window.API.getSourcePostTags" in script
    assert "loadPostTags(source.id)" in script
    assert 'origin: "post"' in script
    assert 'tag-suggest-origin">게시물' in script
    assert "getSourcePostTags: function (id, limit) {" in api
    assert "/post-tags?limit=" in api
