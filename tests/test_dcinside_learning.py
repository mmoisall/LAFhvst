"""디시 수집이 프로파일 한도 학습 루프에 붙는지 고정한다.

디시는 한도를 API 로 알려주지 않는다(429 대신 200 + 차단 문구·빈 본문). 그 신호를
한도 초과로 해석해 프로파일의 간격/쿨다운 학습으로 넘기는지, 그리고 학습된 간격이
다시 수집 간격으로 들어오는지 확인한다.
"""

import asyncio
import json

import pytest

from core import dcinside, gdl_executor

GALLERY = {
    "id": 275,
    "site": "dcinside",
    "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
    "config": {},
}
PROFILE = {
    "id": 10,
    "site": "dcinside",
    "context_dir": "",
    "pace_seconds": 2.5,
    "pace_jitter": 0.3,
    "pace_band": [1.75, 3.25],
}


def _run(
    monkeypatch,
    outcome,
    *,
    profile=PROFILE,
    group=None,
    sleep_request=None,
    directory=".",
    source=None,
    max_pages=0,
    on_line=None,
):
    calls = {}

    def fake_collect(source, directory=None, **kwargs):
        calls["sleep_request"] = kwargs.get("sleep_request")
        calls["max_pages"] = kwargs.get("max_pages")
        calls["resume_page"] = kwargs.get("resume_page")
        calls["page_budget"] = kwargs.get("page_budget")
        return outcome

    monkeypatch.setattr(dcinside, "collect", fake_collect)
    monkeypatch.setattr(gdl_executor, "utils", _FakeUtils())
    for name in (
        "_db_record_recovery",
        "_db_egress_success",
        "_db_add_usage",
        "_db_apply_rate_limit",
        "_db_group_rate_limit",
        "_db_egress_pressure",
        "_db_lock_profile",
        "_db_set_source_config",
    ):
        monkeypatch.setattr(
            gdl_executor,
            name,
            _recorder(name, calls),
        )
    result = asyncio.run(
        gdl_executor._collect_dcinside(
            source or GALLERY,
            directory,
            date_after=None,
            date_filter=None,
            sleep_request=sleep_request,
            retries=2,
            profile=profile,
            attempts=1,
            cancel_token=None,
            on_started=None,
            on_line=on_line,
            before_count=0,
            max_pages=max_pages,
            group=group,
            group_id=1 if group else None,
        )
    )
    return result, calls


class _FakeUtils:
    """`count_directory_files` 만 쓰므로 나머지는 위임한다."""

    def __getattr__(self, name):
        import core.utils as real

        return getattr(real, name)

    def count_directory_files(self, directory, recursive=True):
        return 5


def _recorder(name, calls):
    def record(*args, **kwargs):
        calls.setdefault("learning", []).append((name, args))

    return record


@pytest.mark.parametrize(
    "code,expected",
    [
        ("blocked", "rate_limit"),
        ("repeated_failure", "rate_limit"),
        ("empty_list", "rate_limit"),
        ("http_429", "short_rate"),
        ("login_required", "auth"),
        ("network", "network"),
        ("search_ignored", ""),
    ],
)
def test_error_kind_mapping(code, expected):
    assert gdl_executor._dcinside_error_kind([{"code": code, "message": "x"}]) == expected


def test_learned_pace_becomes_the_collect_interval(monkeypatch):
    result, calls = _run(
        monkeypatch,
        {"ok": True, "errors": [], "downloaded": 1, "new_posts": 1, "pages": 1},
    )
    # 프로파일이 학습한 밴드가 그대로 목록/게시물 요청 간격이 된다.
    assert calls["sleep_request"] == (1.75, 3.25)
    assert calls["max_pages"] == 0
    assert result["ok"] is True


def test_item_sleep_request_slower_than_band_wins(monkeypatch):
    _, calls = _run(
        monkeypatch,
        {"ok": True, "errors": [], "downloaded": 0, "pages": 1},
        sleep_request=[4.0, 6.0],
    )
    assert calls["sleep_request"] == (4.0, 6.0)


def test_block_reports_rate_limit_and_teaches_the_profile(monkeypatch):
    result, calls = _run(
        monkeypatch,
        {
            "ok": False,
            "errors": [{"code": "blocked", "message": "디시가 요청을 차단했습니다"}],
            "downloaded": 0,
            "pages": 3,
        },
    )
    assert result["rate_limited"] is True
    learned = dict(calls.get("learning") or [])
    # 한도 초과는 프로파일 학습으로 넘어가야 다음 실행의 간격이 늘어난다.
    assert learned["_db_apply_rate_limit"] == (10, "rate_limit", 275)
    assert "_db_egress_pressure" in learned


def test_success_records_recovery_for_the_profile(monkeypatch):
    result, calls = _run(
        monkeypatch,
        {"ok": True, "errors": [], "downloaded": 4, "new_posts": 2, "pages": 2},
    )
    learned = dict(calls.get("learning") or [])
    assert result["rate_limited"] is False
    assert "_db_record_recovery" in learned
    assert "_db_egress_success" in learned


def test_result_reports_the_files_the_adapter_saved(monkeypatch):
    """결과의 `files_written` 은 어댑터가 저장한 파일 수다(실행 기록의 신규 개수).

    폴더 개수 차이(`usage_delta`)는 실행 중에 지워지거나 옮겨진 파일 때문에 실제 수와
    어긋난다. 이 어댑터는 저장할 때마다 세므로 그 값을 그대로 넘긴다.
    """
    result, _calls = _run(
        monkeypatch,
        {"ok": True, "errors": [], "downloaded": 7, "new_posts": 3, "pages": 1},
    )
    # `_FakeUtils` 는 폴더 개수를 늘 5로 답한다(차이 5). 저장 수와 다르다.
    assert result["usage_delta"] == 5
    assert result["files_written"] == 7


def test_cancelled_result_reports_files_already_saved(monkeypatch):
    result, _calls = _run(
        monkeypatch,
        {"ok": False, "cancelled": True, "errors": [], "downloaded": 2, "pages": 1},
    )
    assert result["cancelled"] is True
    assert result["files_written"] == 2


def test_login_page_locks_the_profile(monkeypatch):
    _, calls = _run(
        monkeypatch,
        {"ok": False, "errors": [{"code": "login_required", "message": "로그인 필요"}], "downloaded": 0},
    )
    learned = dict(calls.get("learning") or [])
    assert "_db_lock_profile" in learned


def test_without_profile_no_learning_runs(monkeypatch):
    result, calls = _run(
        monkeypatch,
        {"ok": False, "errors": [{"code": "blocked", "message": "차단"}], "downloaded": 0},
        profile=None,
    )
    assert "learning" not in calls
    assert result["rate_limited"] is True


def _fake_source(site="dcinside", config=None, option=2, cyc=5):
    from types import SimpleNamespace

    return SimpleNamespace(
        site=site,
        config=json.dumps(config or {}),
        cyc_option=option,
        cyc=cyc,
        status="ACTIVE",
        upload_time_history="[]",
        learned_upload_cycle=96,
    )


def test_archive_walk_runs_back_to_back_until_the_gallery_ends():
    """실행당 페이지 예산이 있어 한 번에 끝나지 않는다. 주기를 그대로 따르면 아카이브가
    사실상 진행되지 않으므로, 끝날 때까지는 이어서 돌린다."""
    import scheduler

    pending = _fake_source(config={"date_mode": "full", "__scan_cursor": 901})
    assert scheduler.archive_scan_pending(pending) is True
    assert scheduler.source_interval_minutes(pending) == scheduler.SCAN_RESUME_MINUTES

    done = _fake_source(config={"date_mode": "incremental", "__scan_done": True})
    assert scheduler.archive_scan_pending(done) is False
    assert scheduler.source_interval_minutes(done) != scheduler.SCAN_RESUME_MINUTES

    # 수동 전용 소스는 그대로 둔다(끝까지 훑는다는 이유로 자동 수집을 켜지 않는다).
    manual = _fake_source(config={"date_mode": "full"}, option=0)
    assert scheduler.source_interval_minutes(manual) is None

    # 디시가 아닌 소스의 전체 수집은 한 번에 끝나므로 이어 돌리지 않는다.
    other = _fake_source(site="twitter", config={"date_mode": "full"})
    assert scheduler.archive_scan_pending(other) is False
    assert scheduler.source_interval_minutes(other) != scheduler.SCAN_RESUME_MINUTES


def _deep_source(cursor):
    return dict(GALLERY, config={"date_mode": "full", "__scan_cursor": cursor})


def test_failed_run_does_not_rewind_the_scan_cursor(monkeypatch):
    """1페이지에서 죽은 실행은 커서를 1로 되돌리지 않는다.

    세션이 만료되면 1페이지 조회가 빈 응답으로 끝나고 `collect` 는 next_page=1 을
    돌려준다. 그대로 저장하면 수천 쪽을 훑은 진행이 사라진다(실측: 5,366 → 1).
    """
    result, calls = _run(
        monkeypatch,
        {
            "ok": False,
            "errors": [{"code": "network", "message": "목록 조회 실패(1): 빈 응답"}],
            "downloaded": 0,
            "pages": 0,
            "next_page": 1,
        },
        source=_deep_source(5366),
    )
    learned = dict(calls.get("learning") or [])
    assert "_db_set_source_config" not in learned
    assert result["dcinside"]["scan_cursor_kept"] == 5366


def test_run_that_scanned_pages_still_saves_the_cursor(monkeypatch):
    """오류가 섞였어도 예산만큼 내려갔으면 커서는 전진해야 한다."""
    result, calls = _run(
        monkeypatch,
        {
            "ok": False,
            "errors": [{"code": "http_502", "message": "게시물 1234 HTTP 502"}],
            "downloaded": 0,
            "pages": 900,
            "budget_exhausted": True,
            "next_page": 6261,
        },
        source=_deep_source(5366),
    )
    learned = dict(calls.get("learning") or [])
    assert learned["_db_set_source_config"] == (275, {"__scan_cursor": 6261})
    assert result["dcinside"]["scan_cursor"] == 6261


def test_run_log_reports_body_and_comments(monkeypatch):
    """본문·댓글은 파일이 아니라 `.metadata/posts` 에 남으므로 다운로드 줄에 안 보인다.

    실행 로그에 한 줄로 남겨 무엇이 얼마나 쌓였는지 보이게 한다. 서버의 다운로드/건너뜀
    집계에 섞이지 않도록 `[site]` 로 시작해야 한다.
    """
    lines = []
    result, _calls = _run(
        monkeypatch,
        {
            "ok": True,
            "errors": [],
            "downloaded": 2,
            "pages": 1,
            "posts_written": 3,
            "comments_collected": 12,
        },
        max_pages=1,
        on_line=lines.append,
    )
    assert result["dcinside"]["posts_written"] == 3
    assert result["dcinside"]["comments_collected"] == 12
    assert lines == ["[dcinside] 본문·댓글 3건 기록(댓글 12개)"]


def test_run_log_stays_quiet_without_body_or_comments(monkeypatch):
    lines = []
    _result, _calls = _run(
        monkeypatch,
        {"ok": True, "errors": [], "downloaded": 0, "pages": 1, "posts_written": 0},
        max_pages=1,
        on_line=lines.append,
    )
    assert lines == []
