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
