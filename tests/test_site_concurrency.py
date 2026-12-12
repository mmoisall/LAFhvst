"""사이트별 동시 실행 한도(Site slots).

전체 한도(`maxConcurrency`)와 별개로 사이트마다 동시 실행 개수를 제한한다. 등록하지 않은
사이트는 전체 한도만 받는다. 값은 설정(`siteConcurrency`)에 사이트명 소문자 → 정수로 저장된다.
"""

import asyncio

import pytest

import server


@pytest.fixture
def clean_site_concurrency():
    """전역 SETTINGS/세마포어 캐시를 비우고 테스트 후 되돌린다."""
    original = server.SETTINGS.get("siteConcurrency")
    server.SETTINGS["siteConcurrency"] = {}
    server._site_sems.clear()
    server._site_active.clear()
    yield
    server.SETTINGS["siteConcurrency"] = original if isinstance(original, dict) else {}
    server._site_sems.clear()
    server._site_active.clear()


def test_normalize_keeps_positive_limits_only():
    normalized = server._normalize_site_concurrency(
        {
            "Twitter": 2,
            " pixiv ": "3",
            "gelbooru": 0,
            "furaffinity": -1,
            "kemono": "abc",
            "": 5,
            "naverwebtoon": None,
        }
    )

    assert normalized == {"twitter": 2, "pixiv": 3}


def test_normalize_clamps_and_ignores_non_mapping():
    assert server._normalize_site_concurrency({"twitter": 999}) == {
        "twitter": server.MAX_SITE_CONCURRENCY
    }
    assert server._normalize_site_concurrency(None) == {}
    assert server._normalize_site_concurrency(["twitter"]) == {}


def test_site_limit_is_case_insensitive(clean_site_concurrency):
    server.SETTINGS["siteConcurrency"] = {"twitter": 2}

    assert server._site_limit("Twitter") == 2
    assert server._site_limit(" twitter ") == 2
    assert server._site_limit("pixiv") == 0


def test_unknown_site_has_no_semaphore(clean_site_concurrency):
    assert server._site_semaphore("twitter") is None


def test_site_semaphore_blocks_beyond_limit(clean_site_concurrency):
    server.SETTINGS["siteConcurrency"] = {"twitter": 1}
    sem = server._site_semaphore("twitter")
    assert sem is not None

    async def scenario():
        await sem.acquire()
        try:
            await asyncio.wait_for(sem.acquire(), timeout=0.05)
        except asyncio.TimeoutError:
            blocked = True
        else:
            blocked = False
            sem.release()
        sem.release()
        return blocked

    assert asyncio.run(scenario()) is True


def test_site_semaphore_rebuilds_when_limit_changes(clean_site_concurrency):
    server.SETTINGS["siteConcurrency"] = {"twitter": 2}
    first = server._site_semaphore("twitter")
    server.SETTINGS["siteConcurrency"] = {"twitter": 4}
    second = server._site_semaphore("twitter")

    assert first is not None and second is not None
    assert first is not second
    assert second._value == 4


def test_settings_round_trip_normalizes(local_client, clean_site_concurrency):
    response = local_client.post(
        "/api/settings", json={"siteConcurrency": {"Twitter": 2, "pixiv": "3", "bad": 0}}
    )

    assert response.status_code == 200, response.text
    assert response.json()["siteConcurrency"] == {"twitter": 2, "pixiv": 3}
    assert local_client.get("/api/settings").json()["siteConcurrency"] == {
        "twitter": 2,
        "pixiv": 3,
    }


def test_scheduler_status_exposes_site_limits_and_running(
    local_client, clean_site_concurrency
):
    server.SETTINGS["siteConcurrency"] = {"twitter": 2}
    server._site_active["twitter"] = 1

    payload = local_client.get("/api/scheduler/status").json()

    assert payload["siteConcurrency"] == {"twitter": 2}
    assert payload["siteRunning"] == {"twitter": 1}
