"""kemono 소스 URL 도메인 이전(pawchive.pw) 마이그레이션 테스트.

kemono.cr 의 파일 서버가 닫혀 수집 도메인을 pawchive.pw 로 옮겼다. 기존 소스 행의
URL 호스트는 1회성 마이그레이션이 바꾸고, `key`·`directory_key`(사이트 안 경로)는
그대로 둔다. pawchive 에 없는 discord 서버 소스는 kemono.cr 에 남긴다.
"""

from sqlalchemy import create_engine

from core import database


def _engine():
    return create_engine("sqlite://")


def _prepare(engine, urls) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE sources (id INTEGER PRIMARY KEY, site TEXT, url TEXT, key TEXT)"
        )
        for index, url in enumerate(urls, start=1):
            connection.exec_driver_sql(
                "INSERT INTO sources (id, site, url, key) VALUES (?, 'kemono', ?, 'k')",
                (index, url),
            )


def _urls(engine) -> list[str]:
    with engine.begin() as connection:
        return [row[0] for row in connection.exec_driver_sql("SELECT url FROM sources ORDER BY id")]


def test_kemono_urls_move_to_pawchive():
    engine = _engine()
    _prepare(
        engine,
        [
            "https://kemono.cr/patreon/user/69196524",
            "https://kemono.su/fanbox/user/80321961",
            "https://pawchive.pw/patreon/user/24361754",
        ],
    )
    with engine.begin() as connection:
        moved = database._rewrite_kemono_domain(connection, {"sources"})
    assert moved == 2
    assert _urls(engine) == [
        "https://pawchive.pw/patreon/user/69196524",
        "https://pawchive.pw/fanbox/user/80321961",
        "https://pawchive.pw/patreon/user/24361754",
    ]


def test_discord_server_sources_stay_on_kemono():
    """pawchive 에는 discord 서버가 없다(추출기·API 모두 미지원) → 그대로 둔다."""
    engine = _engine()
    url = "https://kemono.cr/discord/server/968855178394628116"
    _prepare(engine, [url])
    with engine.begin() as connection:
        assert database._rewrite_kemono_domain(connection, {"sources"}) == 0
    assert _urls(engine) == [url]


def test_migration_runs_once():
    engine = _engine()
    _prepare(engine, ["https://kemono.cr/patreon/user/69196524"])
    with engine.begin() as connection:
        database._rewrite_kemono_domain(connection, {"sources"})
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO sources (id, site, url, key) VALUES (9, 'kemono', ?, 'k')",
            ("https://kemono.cr/patreon/user/3588632",),
        )
        assert database._rewrite_kemono_domain(connection, {"sources"}) == 0
    urls = _urls(engine)
    assert urls[0] == "https://pawchive.pw/patreon/user/69196524"
    # 이미 적용된 뒤에 추가된 행은 건드리지 않는다(사용자가 의도적으로 넣은 URL 보존).
    assert urls[-1] == "https://kemono.cr/patreon/user/3588632"


def test_missing_sources_table_is_skipped():
    engine = _engine()
    with engine.begin() as connection:
        assert database._rewrite_kemono_domain(connection, set()) == 0
