"""휴지통 복원 시 게시물 색인 재연결 테스트.

`post_index.source_id` 는 `ON DELETE SET NULL` 이다. 소스를 지우면 색인 행은 남고 연결만
끊기는데, 복원은 새 id 를 발급하므로 다시 붙여 주지 않으면 그 소스의 색인이 영원히 고아가
된다(추천 목록에 폴더·소스 이름 없이 남고, 어떤 prune 대상에도 속하지 않는다).
"""

from datetime import datetime

import pytest
from sqlalchemy import select

from core import database, models, trash

POST_ID = "relink-post-1"


@pytest.fixture
def trash_root(tmp_path, monkeypatch):
    root = tmp_path / "trash"
    monkeypatch.setattr(trash, "TRASH_ROOT", str(root))
    yield root


def _create_source(client, name):
    response = client.post(
        "/api/sources", json={"name": name, "url": "https://example.com/" + name}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _indexed_source_id():
    session = database.SessionLocal()
    try:
        row = session.execute(
            select(models.PostIndex).where(models.PostIndex.post_id == POST_ID)
        ).scalars().one()
        return row.source_id
    finally:
        session.close()


def test_restore_relinks_post_index(local_client, trash_root):
    source_id = _create_source(local_client, "relink-source")
    # SQLite 는 "마지막" rowid 를 재사용한다. 살아 있는 소스를 하나 더 두어 삭제한 id 가
    # 마지막이 아니게 만들고, 그래도 색인이 복원된 소스로 붙는지 본다.
    keeper = _create_source(local_client, "relink-keeper")
    assert keeper > source_id

    session = database.SessionLocal()
    try:
        row = session.get(models.Source, source_id)
        site = row.site or ""
        session.add(
            models.PostIndex(
                site=site,
                post_id=POST_ID,
                uploader_key="relink",
                posted_at=datetime.now(),
                source_id=source_id,
            )
        )
        session.commit()
    finally:
        session.close()

    deleted = local_client.delete("/api/sources/%d" % source_id)
    assert deleted.status_code == 200, deleted.text
    trash_id = deleted.json()["trash_id"]

    # 삭제 직후: 행은 남고 연결만 끊긴다.
    assert _indexed_source_id() is None

    restored = local_client.post("/api/trash/%s/restore" % trash_id)
    assert restored.status_code == 200, restored.text
    new_id = restored.json()["sources"][0]
    assert new_id != source_id, "복원이 예전 id 를 재사용해 이 테스트가 의미를 잃었다"

    assert _indexed_source_id() == new_id
