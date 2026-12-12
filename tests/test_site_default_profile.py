"""사이트 디폴트(단일 프로파일 / 합동 프로파일) 해석 테스트.

- 사이트 디폴트는 사이트당 하나이고, 단일 프로파일과 합동 프로파일 중 하나만 될 수 있다.
- 아이템에 명시된 프로파일이 없으면 사이트 디폴트가 적용된다(`profile_source = "site_default"`).
"""

import pytest

from core import database, models


def _session():
    return database.get_session()


def _create_profile(name, site):
    session = _session()
    try:
        return models.create_profile(session, {"name": name, "site": site})["id"]
    finally:
        session.close()


def _create_group(name, site, profile_ids, is_site_default=None):
    payload = {"name": name, "site": site, "profile_ids": profile_ids}
    if is_site_default is not None:
        payload["is_site_default"] = is_site_default
    session = _session()
    try:
        return models.create_profile_group(session, payload)["id"]
    finally:
        session.close()


def _create_source(name, site, **extra):
    payload = {
        "name": name,
        "url": "https://example.com/%s" % name,
        "site": site,
        "key": name,
    }
    payload.update(extra)
    session = _session()
    try:
        return models.create_source(session, payload)["id"]
    finally:
        session.close()


def _cleanup(profile_ids=(), group_ids=(), source_ids=()):
    session = _session()
    try:
        for source_id in source_ids:
            models.delete_source(session, source_id)
        for group_id in group_ids:
            models.delete_profile_group(session, group_id)
        for profile_id in profile_ids:
            models.delete_profile(session, profile_id)
    finally:
        session.close()


def _get_source(source_id):
    session = _session()
    try:
        return models.get_source(session, source_id)
    finally:
        session.close()


def _get_profile(profile_id):
    session = _session()
    try:
        return models.get_profile(session, profile_id)
    finally:
        session.close()


def _get_group(group_id):
    session = _session()
    try:
        return models.get_profile_group(session, group_id)
    finally:
        session.close()


def _set_profile_default(profile_id, value=True):
    session = _session()
    try:
        return models.set_site_default(session, profile_id, value)
    finally:
        session.close()


def _set_group_default(group_id, value=True):
    session = _session()
    try:
        return models.set_group_site_default(session, group_id, value)
    finally:
        session.close()


@pytest.fixture
def twitter_group():
    """twitter 단일 프로파일 2개 + 그 둘을 묶은 합동 프로파일."""
    first = _create_profile("디폴트 A", "twitter")
    second = _create_profile("디폴트 B", "twitter")
    group = _create_group("합동 트위터", "twitter", [first, second])
    try:
        yield first, second, group
    finally:
        _cleanup(profile_ids=[first, second], group_ids=[group])


# --- 해석 순서 ---------------------------------------------------------------

def test_group_site_default_is_used_when_item_has_no_profile(twitter_group):
    _, _, group = twitter_group
    _set_group_default(group, True)

    source_id = _create_source("디폴트 소스", "twitter")
    try:
        source = _get_source(source_id)
    finally:
        _cleanup(source_ids=[source_id])

    assert source["effective_profile_group_id"] == group
    assert source["effective_profile_id"] is None
    assert source["profile_source"] == "site_default"


def test_group_site_default_does_not_leak_to_other_sites(twitter_group):
    _, _, group = twitter_group
    _set_group_default(group, True)

    source_id = _create_source("다른 사이트 소스", "pixiv")
    try:
        source = _get_source(source_id)
    finally:
        _cleanup(source_ids=[source_id])

    assert source["effective_profile_group_id"] is None
    assert source["effective_profile_id"] is None
    assert source["profile_source"] is None


def test_explicit_profile_wins_over_group_site_default(twitter_group):
    first, second, group = twitter_group
    _set_group_default(group, True)

    source_id = _create_source("명시 소스", "twitter", profile_id=second)
    try:
        source = _get_source(source_id)
    finally:
        _cleanup(source_ids=[source_id])

    assert source["effective_profile_id"] == second
    assert source["effective_profile_group_id"] is None
    assert source["profile_source"] == "explicit"


def test_unspecified_group_default_falls_back_to_nothing(twitter_group):
    _, _, group = twitter_group
    _set_group_default(group, True)
    _set_group_default(group, False)

    source_id = _create_source("해제된 소스", "twitter")
    try:
        source = _get_source(source_id)
    finally:
        _cleanup(source_ids=[source_id])

    assert source["effective_profile_group_id"] is None
    assert source["profile_source"] is None


# --- 사이트당 1개 ------------------------------------------------------------

def test_group_default_replaces_single_default_of_same_site(twitter_group):
    first, _, group = twitter_group
    _set_profile_default(first, True)
    _set_group_default(group, True)

    assert _get_profile(first)["is_site_default"] is False
    assert _get_group(group)["is_site_default"] is True


def test_single_default_replaces_group_default_of_same_site(twitter_group):
    first, _, group = twitter_group
    _set_group_default(group, True)
    _set_profile_default(first, True)

    assert _get_group(group)["is_site_default"] is False
    assert _get_profile(first)["is_site_default"] is True


def test_group_default_keeps_other_site_default(twitter_group):
    first, _, group = twitter_group
    pixiv = _create_profile("디폴트 픽시브", "pixiv")
    try:
        _set_profile_default(pixiv, True)
        _set_group_default(group, True)
        assert _get_profile(pixiv)["is_site_default"] is True
    finally:
        _cleanup(profile_ids=[pixiv])

    assert _get_group(group)["is_site_default"] is True
    assert _get_profile(first)["is_site_default"] is False


def test_create_group_with_site_default_flag():
    first = _create_profile("생성 A", "twitter")
    group = None
    try:
        group = _create_group("생성 그룹", "twitter", [first], is_site_default=True)
        assert _get_group(group)["is_site_default"] is True
    finally:
        _cleanup(profile_ids=[first], group_ids=[group] if group else [])


# --- 쿠키 후보 ---------------------------------------------------------------

def test_site_default_profiles_lists_group_members(twitter_group):
    first, second, group = twitter_group
    _set_group_default(group, True)

    session = _session()
    try:
        candidates = [profile.id for profile in models.site_default_profiles(session, "twitter")]
    finally:
        session.close()

    assert candidates == [first, second]


def test_site_default_profiles_prefers_single_default(twitter_group):
    first, _, group = twitter_group
    _set_profile_default(first, True)

    session = _session()
    try:
        candidates = [profile.id for profile in models.site_default_profiles(session, "twitter")]
    finally:
        session.close()

    assert candidates == [first]


# --- API ---------------------------------------------------------------------

def test_api_sets_group_site_default(local_client, twitter_group):
    first, _, group = twitter_group
    _set_profile_default(first, True)

    response = local_client.post(
        "/api/profile-groups/%d/default" % group, json={"value": True}
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_site_default"] is True
    assert response.json()["id"] == group

    listed = {item["id"]: item for item in local_client.get("/api/profile-groups").json()}
    assert listed[group]["is_site_default"] is True

    cleared = local_client.post(
        "/api/profile-groups/%d/default" % group, json={"value": False}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["is_site_default"] is False


def test_api_group_site_default_missing_group(local_client):
    response = local_client.post("/api/profile-groups/999999/default", json={"value": True})
    assert response.status_code == 404
