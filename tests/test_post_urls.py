"""추천 게시물 URL의 Twitter 숫자 author 보정 테스트."""

from core import post_index


def test_twitter_numeric_author_uses_status_only_route():
    assert post_index._post_url("twitter", "123456789", "987654321") == (
        "https://x.com/i/web/status/987654321"
    )


def test_twitter_handle_author_keeps_handle_route():
    assert post_index._post_url("twitter", "aoi_kaze", "987654321") == (
        "https://x.com/aoi_kaze/status/987654321"
    )


def test_clean_legacy_numeric_author_url():
    assert post_index._clean_post_url(
        "https://x.com/123456789/status/987654321", site="twitter"
    ) == "https://x.com/i/web/status/987654321"


def test_clean_legacy_twitter_domain_numeric_author_url():
    assert post_index._clean_post_url(
        "https://twitter.com/123456789/status/987654321", site="twitter"
    ) == "https://x.com/i/web/status/987654321"

def test_twitter_display_name_never_becomes_a_handle():
    # 한글 표시명·이모지가 핸들 자리에 들어가면 감사 단건 확인이 열 수 없는 URL 이 된다.
    assert post_index._post_url("twitter", "하루", "987654321") == (
        "https://x.com/i/web/status/987654321"
    )
    assert post_index._post_url("twitter", "afiwks 🔞", "987654321") == (
        "https://x.com/i/web/status/987654321"
    )


def test_url_author_prefers_source_handle_over_display_name():
    assert post_index.url_author(
        "twitter", "bnm6517(1451356918904098849)", "하루", "1451356918904098849"
    ) == "bnm6517"
    # 핸들이 없으면 내부 id 로 내려간다(프로필 없이 열리는 /i/web 경로).
    assert post_index.url_author("twitter", "1451356918904098849", "하루", "") == (
        "1451356918904098849"
    )


def test_url_author_keeps_display_name_for_other_sites():
    assert post_index.url_author("e621", "zinfyu", "ZinFyu", "") == "ZinFyu"
