"""사이트 키 → 링크 변환 회귀 테스트.

핵심: X/Twitter의 저장 키는 핸들일 수도 있고 내부 숫자 user_id일 수도 있다.
숫자 키를 `https://x.com/<id>`로 만들면 프로필이 열리지 않으므로
`https://x.com/i/user/<id>`로 만들어야 한다. 다시 파싱해도 같은 키가 나와야 한다.
"""

from core import site_url


def test_twitter_numeric_key_uses_user_id_route():
    assert site_url.make_url("twitter", "3858529873") == "https://x.com/i/user/3858529873"
    assert site_url.make_url("x", "@3858529873") == "https://x.com/i/user/3858529873"


def test_twitter_handle_still_uses_profile_route():
    assert site_url.make_url("twitter", "gamou131") == "https://x.com/gamou131"
    assert site_url.make_url("twitter", "@gamou131") == "https://x.com/gamou131"


def test_twitter_numeric_url_roundtrip():
    url = site_url.make_url("twitter", "3858529873")
    assert site_url.url_to_site_key(url) == ("twitter", "3858529873")
    assert site_url.build("twitter", "3858529873") == {"url": url}


def test_twitter_numeric_url_variants_parse():
    assert site_url.url_to_site_key("https://twitter.com/i/user/3858529873") == (
        "twitter",
        "3858529873",
    )
    assert site_url.url_to_site_key(
        "http://x.com/intent/user?user_id=3858529873"
    ) == ("twitter", "3858529873")


def test_twitter_handle_url_stays_handle():
    assert site_url.url_to_site_key("https://x.com/gamou131") == ("twitter", "gamou131")


def test_twitter_three_key_forms():
    assert site_url.split_twitter_key("3858529873") == (None, "3858529873")
    assert site_url.split_twitter_key("@gamou131") == ("gamou131", None)
    assert site_url.split_twitter_key("gamou131(3858529873)") == ("gamou131", "3858529873")
    assert site_url.split_twitter_key("gamou131 (3858529873)") == ("gamou131", "3858529873")


def test_twitter_handle_id_hyperlink_uses_handle():
    assert site_url.make_url("twitter", "gamou131(3858529873)") == "https://x.com/gamou131"
    assert site_url.normalize_twitter_key("gamou131 (3858529873)") == "gamou131(3858529873)"


def test_inkbunny_user_url_roundtrip():
    assert site_url.make_url("inkbunny", "BChalk") == "https://inkbunny.net/BChalk"
    assert site_url.url_to_site_key("https://inkbunny.net/BChalk") == ("inkbunny", "BChalk")
    assert site_url.build("inkbunny", "BChalk") == {"url": "https://inkbunny.net/BChalk"}


def test_inkbunny_subpaths_resolve_to_user_not_subpath():
    assert site_url.url_to_site_key("https://inkbunny.net/gallery/BChalk") == (
        "inkbunny",
        "BChalk",
    )
    assert site_url.url_to_site_key("https://inkbunny.net/scraps/BChalk") == (
        "inkbunny",
        "BChalk",
    )


def test_kemono_canonical_domain_is_pawchive():
    """kemono 소스의 정식 수집 도메인은 pawchive.pw 다.

    kemono.cr 의 파일 서버가 닫혀 pawchive 로 이주했다. 새 URL 생성은 pawchive 로 하고,
    아직 kemono.cr URL 을 든 소스(discord 서버)도 같은 사이트·키로 읽혀야 한다.
    """
    key = "patreon/user/69196524"
    assert site_url.make_url("kemono", key) == "https://pawchive.pw/" + key
    assert site_url.site_home_url("kemono") == "https://pawchive.pw"
    assert site_url.url_to_site_key("https://pawchive.pw/" + key) == ("kemono", key)
    assert site_url.url_to_site_key("https://kemono.cr/" + key) == ("kemono", key)


def test_pawchive_hosts_resolve_to_kemono():
    assert site_url.normalize_site("pawchive.pw") == "kemono"
    assert site_url.normalize_site("pawchive") == "kemono"
    assert site_url.url_to_site_key("https://pawchive.pw/fanbox/user/80321961") == (
        "kemono",
        "fanbox/user/80321961",
    )


def test_kemono_exposes_both_gallery_dl_categories():
    """추출기는 pawchive, 레거시 URL 은 kemono 다. 프록시 옵션은 두 이름에 모두 건다."""
    assert site_url.gdl_categories("kemono") == ["pawchive", "kemono"]
    assert site_url.gdl_categories("pawchive.pw") == ["pawchive", "kemono"]
    assert site_url.gdl_categories("twitter") == ["twitter"]
    assert site_url.gdl_categories("") == []
