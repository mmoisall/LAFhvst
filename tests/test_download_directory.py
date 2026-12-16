"""수집 폴더 이름 규칙 회귀 테스트.

- 트위터: ``twitter - <숫자 ID> - <이름>(<핸들>)``. ID 가 기준이라 핸들·표시명이 바뀌어도
  같은 폴더를 계속 가리킨다. 그래서 트위터에서는 이름 고정(pin)을 쓰지 않는다.
- 그 외 사이트: ``site - directory_key - name``. ``sources.folder_name``(pin)이 있으면
  계산을 건너뛰고 그 이름을 그대로 쓴다(파일 이동 없이 참조만 고정).
- 디시인사이드: 이름을 ``닉네임(고정 아이디)`` 로 학습한다. 닉네임은 바뀌지만
  ``user.id`` 는 고정이라 폴더가 갈라지지 않는다.
"""

import json
import os

import pytest
from sqlalchemy import delete

from core import database, models, utils
from core.models import Source

PINNED = "pixiv - 12345 - 옛 이름"


def test_twitter_directory_name_puts_id_first_and_handle_in_parens():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "gamou131(1695494457855270912)",
            "name": "GAMOU",
        }
    )
    assert name == "twitter - 1695494457855270912 - GAMOU(gamou131)"


def test_twitter_directory_name_without_handle_keeps_id_and_name():
    name = utils.download_directory_name(
        {"site": "twitter", "key": "3120329819", "name": "taracod"}
    )
    assert name == "twitter - 3120329819 - taracod"


def test_twitter_directory_name_falls_back_to_handle_when_name_is_url():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "robcomiS(1369905032158580740)",
            "name": "http://x.com/intent/user?user_id=1369905032158580740",
        }
    )
    assert name == "twitter - 1369905032158580740 - robcomiS"


def test_twitter_directory_name_does_not_repeat_handle_already_in_name():
    name = utils.download_directory_name(
        {"site": "twitter", "key": "taracod(3120329819)", "name": "taracod"}
    )
    assert name == "twitter - 3120329819 - taracod"


def test_twitter_pin_is_ignored_so_id_rule_always_wins():
    name = utils.download_directory_name(
        {
            "site": "twitter",
            "key": "dknrbssntri(3120329819)",
            "directory_key": "3120329819",
            "folder_name": "twitter - 3120329819 - dknrbssntri - taracod",
            "name": "taracod",
        }
    )
    assert name == "twitter - 3120329819 - taracod(dknrbssntri)"


def test_pinned_name_wins_over_changed_display_name():
    name = utils.download_directory_name(
        {
            "site": "pixiv",
            "key": "12345",
            "directory_key": "12345",
            "folder_name": PINNED,
            "name": "새 이름",
        }
    )
    assert name == PINNED


def test_name_without_pin_uses_site_key_name():
    name = utils.download_directory_name(
        {"site": "pixiv", "key": "12345", "directory_key": "12345", "name": "작가"}
    )
    assert name == "pixiv - 12345 - 작가"


def test_pin_applies_to_built_directory(tmp_path):
    directory = utils.build_download_directory(
        str(tmp_path), {"site": "pixiv", "key": "12345", "folder_name": PINNED, "name": "x"}
    )
    assert os.path.dirname(directory) == str(tmp_path)
    assert os.path.basename(directory) == PINNED


@pytest.fixture()
def session():
    db = database.SessionLocal()
    # 앞선 테스트가 남긴 로그 행이 소스를 참조하면(FK NO ACTION) DELETE 가 실패한다.
    # 이 파일은 소스 테이블을 비우는 것만 필요하므로 자식 행을 먼저 지운다.
    db.execute(delete(models.GdlErrorLog))
    db.execute(delete(Source))
    db.commit()
    try:
        yield db
    finally:
        db.execute(delete(models.GdlErrorLog))
        db.execute(delete(Source))
        db.commit()
        db.close()


def test_source_to_dict_uses_twitter_id_rule_for_collector(session):
    source = Source(
        name="taracod",
        url="https://x.com/dknrbssntri",
        site="twitter",
        key="dknrbssntri(3120329819)",
        directory_key="3120329819",
        folder_name="twitter - 3120329819 - dknrbssntri - taracod",
    )
    session.add(source)
    session.commit()

    payload = models.source_to_dict(session, source)

    assert os.path.basename(payload["download_directory"]) == "twitter - 3120329819 - taracod(dknrbssntri)"


def test_source_to_dict_exposes_pin_to_collector(session):
    source = Source(
        name="작가",
        url="https://www.pixiv.net/users/12345",
        site="pixiv",
        key="12345",
        directory_key="12345",
        folder_name=PINNED,
    )
    session.add(source)
    session.commit()

    payload = models.source_to_dict(session, source)

    assert payload["folder_name"] == PINNED
    assert os.path.basename(payload["download_directory"]) == PINNED


def _write_metadata(directory, payload, name="item.json"):
    meta = os.path.join(directory, utils.METADATA_DIRNAME)
    os.makedirs(meta, exist_ok=True)
    path = os.path.join(meta, name)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def test_dcinside_title_puts_fixed_user_id_after_nick(tmp_path):
    _write_metadata(
        str(tmp_path),
        {
            "category": "dcinside",
            "user": {"name": "어스름빛", "id": "fer1597"},
            "display_name": "어스름빛",
            "title": "그림",
        },
    )

    title = utils.item_title_from_directory(str(tmp_path))

    assert title == "어스름빛(fer1597)"
    name = utils.download_directory_name({"site": "dcinside", "key": "furry", "name": title})
    assert name == "dcinside - furry - 어스름빛(fer1597)"


def test_dcinside_title_keeps_nick_when_id_is_the_nick(tmp_path):
    _write_metadata(
        str(tmp_path),
        {"category": "dcinside", "user": {"name": "ㅇㅇ", "id": "ㅇㅇ"}, "display_name": "ㅇㅇ"},
    )

    assert utils.item_title_from_directory(str(tmp_path)) == "ㅇㅇ"


def test_dcinside_title_keeps_ip_for_anonymous_writer(tmp_path):
    """고정 아이디가 없으면 IP 가 유일한 구분자다. 없으면 서로 다른 작성자가 한 폴더로 뭉친다."""
    _write_metadata(
        str(tmp_path),
        {
            "category": "dcinside",
            "user": {"name": "ㅇㅇ", "id": "ㅇㅇ", "ip": "118.235"},
            "display_name": "ㅇㅇ",
        },
    )

    assert utils.item_title_from_directory(str(tmp_path)) == "ㅇㅇ(118.235)"


def test_other_sites_keep_display_name_only(tmp_path):
    _write_metadata(
        str(tmp_path),
        {"category": "twitter", "user": {"name": "GAMOU", "id": "1695494457855270912"}},
    )

    assert utils.item_title_from_directory(str(tmp_path)) == "GAMOU"


def test_tag_board_folder_drops_the_name_segment():
    """태그 보드는 키가 곧 이름이다 — 폴더는 ``e621 - yuio`` 두 조각이면 충분하다."""
    name = utils.download_directory_name({"site": "e621", "key": "yuio", "name": "yuio"})

    assert name == "e621 - yuio"
    assert utils.download_directory_name({"site": "e926", "key": "yuio", "name": "yuio"}) == "e926 - yuio"


def test_tag_board_folder_keeps_long_name_for_search_keys():
    """`dragon order:score` 같은 검색식은 키가 이름이 아니다. 세 조각을 유지한다."""
    name = utils.download_directory_name(
        {"site": "e621", "key": "dragon order:score", "name": "dragonfang"}
    )

    assert name == "e621 - dragon order_score - dragonfang"


def test_tag_board_folder_keeps_existing_long_folder(tmp_path):
    """짧은 폴더가 없고 긴 폴더만 있으면 그 폴더를 계속 가리킨다(파일이 사라진 것처럼 보이지 않게)."""
    long_dir = tmp_path / "e621 - yuio - YUIO"
    long_dir.mkdir()

    payload = {"site": "e621", "key": "yuio", "name": "YUIO"}
    assert utils.build_download_directory(str(tmp_path), payload) == str(long_dir)

    (tmp_path / "e621 - yuio").mkdir()
    assert os.path.basename(utils.build_download_directory(str(tmp_path), payload)) == "e621 - yuio"


def test_pinned_folder_wins_over_tag_board_short_name():
    name = utils.download_directory_name(
        {"site": "e621", "key": "yuio", "name": "yuio", "folder_name": "e621 - 옛 폴더"}
    )

    assert name == "e621 - 옛 폴더"


def test_tag_board_title_uses_artist_tag_over_description(tmp_path):
    """e621 설명은 BBCode 투고문이다. 이름은 작가 태그여야 한다(폴더가 `[quote]` 가 되던 원인)."""
    _write_metadata(
        str(tmp_path),
        {
            "category": "e621",
            "tags_artist": ["zinfyu"],
            "search_tags": "zinfyu",
            "uploader_name": "Swedistan_Doge",
            "description": "[b]Title: 무제[/b]\nフルバージョンはFanbox購読後…",
        },
    )

    detail = utils.item_title_detail_from_directory(str(tmp_path))

    assert detail["title"] == "zinfyu"
    assert detail["kind"] == "tag"
    assert detail["field"] == "tags_artist"


def test_tag_board_title_joins_collab_artists_within_limit(tmp_path):
    _write_metadata(
        str(tmp_path),
        {"category": "e621", "tags_artist": ["alpha", "beta", "gamma"], "description": "[quote]"},
    )

    assert utils.item_title_from_directory(str(tmp_path)) == "alpha, beta, gamma"


def test_tag_board_title_falls_back_to_simple_search_tag(tmp_path):
    _write_metadata(
        str(tmp_path),
        {"category": "e621", "tags_artist": [], "search_tags": "kambo", "description": "[quote]"},
    )

    assert utils.item_title_from_directory(str(tmp_path)) == "kambo"


def test_tag_board_title_never_uses_description(tmp_path):
    """작가 태그도 단일 태그 검색어도 없으면 이름을 만들지 않는다(투고문으로 내려가지 않는다)."""
    _write_metadata(
        str(tmp_path),
        {
            "category": "e621",
            "tags_artist": [],
            "search_tags": "dragon order:score",
            "description": "[quote]h2. Meowscarada",
        },
    )

    assert utils.item_title_from_directory(str(tmp_path)) is None


def test_body_title_rejects_markup_and_urls(tmp_path):
    """다른 사이트의 본문 후보도 마크업·URL 이면 이름으로 쓰지 않는다."""
    for body in ('art by kambo "@ArtistJanjin192":https://x.com/ArtistJanjin192', "<https://bsky.app/profile/x>", "https://e621.net/posts?tags=yuio"):
        case = tmp_path / str(hash(body))
        case.mkdir()
        _write_metadata(str(case), {"category": "tumblr", "description": body})

        assert utils.item_title_from_directory(str(case)) is None


def test_text_title_hits_need_three_consecutive_observations():
    """본문 후보가 매번 바뀌면 이름을 흔든다. 같은 값이 3회 연속일 때만 후보로 인정한다."""
    config = {}

    assert utils.bump_text_title_hits(config, "[quote]") == 1
    assert utils.bump_text_title_hits(config, "[b]Darya[/b]") == 1
    assert utils.bump_text_title_hits(config, "[b]Darya[/b]") == 2
    assert utils.bump_text_title_hits(config, "[b]Darya[/b]") == 3

    utils.clear_text_title_hits(config)
    assert "__title_candidate" not in config
    assert "__title_candidate_hits" not in config


def test_bluesky_folder_uses_handle_from_key():
    """블루스카이는 ``bluesky - <핸들>`` 두 조각. 이름 칸의 프로필 URL 은 쓰지 않는다."""
    name = utils.download_directory_name(
        {"site": "bluesky", "key": "cooliehigh", "name": "https://bsky.app/profile/cooliehigh.bsky.social"}
    )

    assert name == "bluesky - cooliehigh"


def test_bluesky_folder_reads_handle_from_profile_url():
    """키가 DID 여도 이름 칸 URL 에 핸들이 있으면 그 핸들을 쓴다(도메인은 떼어 낸다)."""
    name = utils.download_directory_name(
        {
            "site": "bluesky",
            "key": "did:plc:h32l3fw3fhm6mugddyjmxvzx",
            "name": "https://bsky.app/profile/mochiri.bsky.social",
        }
    )

    assert name == "bluesky - mochiri"


def test_bluesky_folder_prefers_recorded_handle_over_changed_name():
    """수집하며 기록한 핸들이 있으면 이름이 게시물 문구로 바뀌어도 폴더가 흔들리지 않는다."""
    name = utils.download_directory_name(
        {
            "site": "bluesky",
            "key": "h32l3fw3fhm6mugddyjmxvzx",
            "name": "カマキリくん 見て",
            "config": {"__bsky_handle": "mochiri"},
        }
    )

    assert name == "bluesky - mochiri"


def test_bluesky_folder_puts_display_name_before_handle():
    """표시명이 있으면 `bluesky - <표시명>(<핸들)>` 로 쓴다."""
    name = utils.download_directory_name(
        {
            "site": "bluesky",
            "key": "n77tzovlh2uezsaffxagagde",
            "name": "Page",
            "config": {"__bsky_handle": "impage", "__bsky_display": "Page"},
        }
    )

    assert name == "bluesky - Page(impage)"


def test_bluesky_folder_does_not_repeat_handle_when_display_matches():
    name = utils.download_directory_name(
        {
            "site": "bluesky",
            "key": "cooliehigh",
            "name": "CoolieHigh",
            "config": {"__bsky_handle": "cooliehigh", "__bsky_display": "CoolieHigh"},
        }
    )

    assert name == "bluesky - CoolieHigh"


def test_bluesky_identity_is_recorded_once(tmp_path):
    """핸들·표시명은 최초 관측값으로 고정된다 — 표시명이 바뀌어도 폴더가 이동하지 않는다."""
    config = {}
    case = tmp_path / "post"
    meta = case / utils.METADATA_DIRNAME
    meta.mkdir(parents=True)
    payload = {
        "category": "bluesky",
        "author": {"did": "did:plc:h32l3fw3fhm6mugddyjmxvzx", "handle": "mochiri.bsky.social", "displayName": "Mochiri"},
    }
    (meta / "post.jpg.json").write_text(json.dumps(payload), encoding="utf-8")

    assert utils.capture_bluesky_identity(config, str(case)) is True
    assert config == {"__bsky_handle": "mochiri", "__bsky_display": "Mochiri"}

    payload["author"]["displayName"] = "모치리"
    (meta / "post.jpg.json").write_text(json.dumps(payload), encoding="utf-8")

    assert utils.capture_bluesky_identity(config, str(case)) is False
    assert config["__bsky_display"] == "Mochiri"


def test_bluesky_folder_keeps_long_name_when_only_did_is_known(tmp_path):
    """핸들을 모르면 DID 를 폴더 이름으로 쓰지 않는다 — 긴 이름을 유지하고 옛 폴더를 가리킨다."""
    payload = {
        "site": "bluesky",
        "key": "ngv6t7v7bx2cdk4kxcacdkyq",
        "name": "https://bsky.app/profile/did:plc:ngv6t7v7bx2cdk4kxcacdkyq",
    }
    long_name = utils.download_directory_name(payload)
    assert long_name.startswith("bluesky - ngv6t7v7bx2cdk4kxcacdkyq - ")

    old_dir = tmp_path / long_name
    old_dir.mkdir()
    assert utils.build_download_directory(str(tmp_path), payload) == str(old_dir)
