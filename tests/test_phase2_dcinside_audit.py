"""Phase 2 (Worker 2) 회귀 테스트 — 디시인사이드 수집기 & 과거 재조회 감사.

실제 HTTP·gallery-dl 실행 없이 계약만 고정한다.

디시(`core/dcinside.py`)
1. `MM.DD` 연도 경계 — 1월에 보는 `12.28` 은 작년 글이고, 윤년 2월 29일에도 예외가 나지 않는다.
2. 다중 첨부 부분 실패 — 하나라도 실패하면 미완료 표식을 남겨 다음 실행이 그 글을 다시 받는다.
3. `aborted`(차단·연속 실패) 실행은 이미 받은 파일이 있어도 `ok=False` 다.

감사(`core/post_audit.py`)
4. 404·삭제는 "없음"(False), 429·타임아웃·인증·5xx 는 "판정 불가"(None).
5. 신규 누락이 없어도 남아 있던 미검증 `suspect` 를 `VERIFY_LIMIT` 만큼 계속 확인한다.
6. 프로파일/그룹이 지정된 소스가 계정을 못 잡으면 익명 요청으로 대신 나가지 않고 `deferred`.
"""

import asyncio
import datetime
import os

import pytest

from core import database, dcinside, gdl_executor, models, post_audit

IMAGE = b"\xff\xd8" + b"0" * 500
BLOCKED_TEXT = "<html><body>비정상적인 접근이 감지되었습니다.</body></html>"


# --------------------------------------------------------------------- 대역(session)
class FakeResponse:
    def __init__(self, url, status=200, text="", content=b"", headers=None):
        self.url = url
        self.status_code = status
        self.text = text
        self.content = content
        self.headers = headers or {}


class FakeSession:
    """URL 을 보고 응답을 고르는 requests.Session 대역. 호출 기록을 남긴다."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.calls.append({"url": url, "headers": headers or {}})
        return self.handler(url)

    def post(self, url, data=None, headers=None, timeout=None, **kwargs):
        self.calls.append({"url": url, "headers": headers or {}, "data": dict(data or {})})
        return FakeResponse(url, status=404)


def _row(no, day="26.12.14 08:00:00"):
    return (
        '<tr class="ub-content us-post" data-no="%s" data-type="icon_pic">'
        '<td class="gall_num">%s</td>'
        '<td class="gall_subject">일반</td>'
        '<td class="gall_tit ub-word">'
        '<a href="/mgallery/board/view/?id=furry&amp;no=%s&amp;page=1"><b>글</b></a></td>'
        '<td class="gall_writer ub-writer" data-nick="Shiron" data-uid="u1" data-ip="">'
        "<b>Shiron</b></td>"
        '<td class="gall_date" title="2026-12-14 08:00:00">%s</td>'
        '<td class="gall_count">1</td>'
        '<td class="gall_recommend">0</td>'
        "</tr>"
    ) % (no, no, no, day)


def _list_page(*nos):
    return "<table>" + "".join(_row(no) for no in nos) + "</table>"


def _view_page(*files):
    """첨부 `files` 개를 가진 게시물 페이지(댓글 0건 → 댓글 요청 없음)."""
    items = "".join(
        '<li><a href="https://image.dcinside.com/download.php?no=abc&amp;f_no=%s" '
        'class="filename">%s</a></li>' % (name, name)
        for name in files
    )
    return (
        "<article>"
        '<div class="gall_writer ub-writer" data-nick="Shiron" data-uid="u1" data-ip="">'
        '<h3><span class="title_subject">팜술</span></h3>'
        '<span class="gall_date" title="2026-12-14 14:40:57">2026.12.14 14:40:57</span>'
        '<div class="write_div" id="write_div"><p>본문</p></div>'
        '<ul class="appending_file" style="display:;">' + items + "</ul>"
        "</article>"
    )


def _media_names(directory):
    return sorted(
        name for name in os.listdir(directory) if name.endswith((".jpg", ".png", ".gif"))
    )


def _detail(*files):
    """`_save_post` 에 넘기는 게시물 상세 dict(첨부 `files` 개)."""
    return {
        "title": "팜술",
        "posted": datetime.datetime(2026, 12, 14, 14, 40, 57),
        "nick": "Shiron",
        "attachments": [
            {
                "url": "https://image.dcinside.com/download.php?no=abc&f_no=%s" % name,
                "name": name,
            }
            for name in files
        ],
        "inline": [],
    }


# ================================================================== 디시: 날짜 경계
def _freeze(monkeypatch, moment):
    """`dcinside.datetime.now()` 만 고정한다(strptime 등은 그대로)."""

    class Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    monkeypatch.setattr(dcinside, "datetime", Frozen)


def test_parse_day_moves_future_month_day_to_last_year(monkeypatch):
    """1월에 보는 `12.28` 은 올해가 아니라 작년 글이다.

    보정이 없으면 11개월 뒤 날짜로 들어가 증분 컷오프(`date_after`)가 그 글을 전부
    "최신"으로 판정한다.
    """
    _freeze(monkeypatch, datetime.datetime(2026, 1, 15, 12, 0, 0))

    assert dcinside._parse_day("12.28") == datetime.datetime(2025, 12, 28)
    # 이미 지난 날짜는 그대로 올해다.
    assert dcinside._parse_day("01.02") == datetime.datetime(2026, 1, 2)
    # 내일은 아직 미래지만 연도를 넘기는 신호가 아니다.
    assert dcinside._parse_day("01.16") == datetime.datetime(2026, 1, 16)
    # 이틀 뒤는 존재할 수 없는 "올해" 날짜이므로 작년으로 당긴다.
    assert dcinside._parse_day("01.17") == datetime.datetime(2025, 1, 17)


def test_parse_day_feb_29_survives_year_shift(monkeypatch):
    """윤년 2월 29일 → 작년(평년)에는 그 날이 없다. 예외 없이 28일로 당긴다."""
    _freeze(monkeypatch, datetime.datetime(2028, 1, 10, 9, 0, 0))
    assert dcinside._parse_day("02.29") == datetime.datetime(2027, 2, 28)

    # 올해가 평년이면 애초에 만들 수 없는 날짜다. None 으로 두고 예외를 내지 않는다.
    _freeze(monkeypatch, datetime.datetime(2026, 12, 25, 9, 0, 0))
    assert dcinside._parse_day("02.29") is None


# ============================================================ 디시: 부분 실패 재시도
def test_existing_post_ids_excludes_partially_downloaded_post(tmp_path):
    """부분 실패 표식이 있는 번호는 "이미 받은 글"에서 뺀다."""
    saved = dcinside.build_filename(
        datetime.datetime(2026, 12, 14, 14, 40, 57), "Shiron", "100", 1, "팜술", "jpg"
    )
    (tmp_path / saved).write_bytes(IMAGE)
    done = dcinside.build_filename(
        datetime.datetime(2026, 12, 13, 10, 0, 0), "Shiron", "101", 1, "완료", "jpg"
    )
    (tmp_path / done).write_bytes(IMAGE)

    assert dcinside.existing_post_ids(str(tmp_path)) == {"100", "101"}

    dcinside.mark_incomplete(str(tmp_path), "100")
    assert dcinside.incomplete_post_ids(str(tmp_path)) == {"100"}
    assert dcinside.existing_post_ids(str(tmp_path)) == {"101"}

    dcinside.clear_incomplete(str(tmp_path), "100")
    assert dcinside.existing_post_ids(str(tmp_path)) == {"100", "101"}
    # 표식은 미디어로 세어지지 않는 `.metadata` 안에 있다.
    assert not [
        name for name in os.listdir(tmp_path) if dcinside.INCOMPLETE_PREFIX in name
    ]


def test_save_post_marks_incomplete_when_one_attachment_fails(tmp_path):
    """첨부 2개 중 1개만 받으면 표식을 남기고 완료로 치지 않는다."""
    detail = _detail("first.jpg", "second.png")

    def handler(url):
        if "first.jpg" in url:
            return FakeResponse(url, content=IMAGE)
        return FakeResponse(url, status=404)

    result = {
        "downloaded": 0,
        "failed": 0,
        "new_posts": 0,
        "errors": [],
        "board": "furry",
        "cancelled": False,
        "scanned": 0,
    }
    cancelled = dcinside._save_post(
        FakeSession(handler),
        str(tmp_path),
        "furry",
        "mgallery/",
        {"no": "100"},
        detail,
        result,
        sleep_request=(0, 0),
    )

    assert cancelled is False
    assert result["downloaded"] == 1
    assert result["failed"] == 1
    assert len(_media_names(tmp_path)) == 1
    assert "100" in dcinside.incomplete_post_ids(str(tmp_path))
    assert "100" not in dcinside.existing_post_ids(str(tmp_path))


def test_save_post_clears_incomplete_marker_when_all_attachments_land(tmp_path):
    """모든 첨부가 자리를 잡으면(이미 있던 것 포함) 표식을 지운다."""
    detail = _detail("first.jpg", "second.png")
    dcinside.mark_incomplete(str(tmp_path), "100")

    result = {
        "downloaded": 0,
        "failed": 0,
        "new_posts": 0,
        "errors": [],
        "board": "furry",
        "cancelled": False,
        "scanned": 0,
    }
    dcinside._save_post(
        FakeSession(lambda url: FakeResponse(url, content=IMAGE)),
        str(tmp_path),
        "furry",
        "mgallery/",
        {"no": "100"},
        detail,
        result,
        sleep_request=(0, 0),
    )

    assert result["downloaded"] == 2
    assert len(_media_names(tmp_path)) == 2
    assert dcinside.incomplete_post_ids(str(tmp_path)) == set()


def test_collect_retries_post_after_partial_failure(tmp_path, monkeypatch):
    """한 번 실패한 다중 첨부 글은 다음 실행이 다시 받아 완성한다(영구 스킵 금지)."""
    source = {"site": "dcinside", "key": "furry"}
    view_html = _view_page("first.jpg", "second.png")

    def page(url, *, second_attachment_ok):
        if "lists" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                text=_list_page("100"),
            )
        if "view" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
                text=view_html,
            )
        if second_attachment_ok or "first.jpg" in url:
            return FakeResponse(url, content=IMAGE)
        return FakeResponse(url, status=404)

    # 1차: 두 번째 첨부만 실패한다. 실행 자체는 1건을 받았으므로 성공으로 남지만,
    #      이 글은 완료가 아니므로 표식이 남아 다음 실행에서 다시 시도된다.
    monkeypatch.setattr(
        dcinside,
        "build_session",
        lambda *a, **k: FakeSession(lambda url: page(url, second_attachment_ok=False)),
    )
    first = dcinside.collect(source, str(tmp_path), sleep_request=(0, 0), max_pages=1)
    assert first["new_posts"] == 1, first
    assert first["downloaded"] == 1, first
    assert first["failed"] == 1, first
    assert "100" in dcinside.incomplete_post_ids(str(tmp_path))
    assert "100" not in dcinside.existing_post_ids(str(tmp_path))

    # 2차: 이미 받은 첨부는 건너뛰고 남은 첨부만 받아 글을 완성한다.
    monkeypatch.setattr(
        dcinside,
        "build_session",
        lambda *a, **k: FakeSession(lambda url: page(url, second_attachment_ok=True)),
    )
    second = dcinside.collect(source, str(tmp_path), sleep_request=(0, 0), max_pages=1)
    assert second["new_posts"] == 1, second
    assert second["downloaded"] == 1, second
    assert second["ok"] is True, second
    assert len(_media_names(tmp_path)) == 2
    assert dcinside.incomplete_post_ids(str(tmp_path)) == set()
    assert "100" in dcinside.existing_post_ids(str(tmp_path))


def test_collect_partial_failure_marks_post_for_retry(tmp_path, monkeypatch):
    """첨부 일부만 받은 실행은 그 글을 완료로 세지 않고 재시도 대상으로 남긴다."""
    def handler(url):
        if "lists" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                text=_list_page("100"),
            )
        if "view" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
                text=_view_page("first.jpg", "second.png"),
            )
        if "first.jpg" in url:
            return FakeResponse(url, content=IMAGE)
        return FakeResponse(url, status=404)

    monkeypatch.setattr(dcinside, "build_session", lambda *a, **k: FakeSession(handler))
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0), max_pages=1
    )
    assert result["downloaded"] == 1
    assert result["failed"] == 1
    assert dcinside.incomplete_post_ids(str(tmp_path)) == {"100"}
    assert dcinside.existing_post_ids(str(tmp_path)) == set()


# ============================================================ 디시: 중단 실행의 ok 판정
def test_collect_aborted_run_is_not_ok_even_with_downloads(tmp_path, monkeypatch):
    """차단으로 멈춘 실행은 그 앞에서 1건을 받았더라도 실패다.

    `downloaded > 0` 만 보고 성공으로 처리하면 백오프가 걸리지 않아 차단이 이어진 채로
    다음 주기에 바로 다시 요청한다.
    """

    def handler(url):
        if "lists" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                text=_list_page("100", "101"),
            )
        if "no=100" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
                text=_view_page("first.jpg"),
            )
        if "first.jpg" in url:
            return FakeResponse(url, content=IMAGE)
        # 101번 글 페이지는 200 + 차단 안내.
        return FakeResponse(
            "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=101",
            text=BLOCKED_TEXT,
        )

    monkeypatch.setattr(dcinside, "build_session", lambda *a, **k: FakeSession(handler))
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0), max_pages=1
    )

    assert result["downloaded"] == 1
    assert [error["code"] for error in result["errors"]] == ["blocked"]
    assert result["ok"] is False


def test_collect_repeated_failure_is_not_ok_even_with_downloads(tmp_path, monkeypatch):
    """게시물 조회가 연달아 실패해 접은 실행도 성공이 아니다."""
    failures = [str(200 + index) for index in range(dcinside.MAX_CONSECUTIVE_FAILURES)]

    def handler(url):
        if "lists" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                text=_list_page("100", *failures),
            )
        if "no=100" in url:
            return FakeResponse(
                "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
                text=_view_page("first.jpg"),
            )
        if "first.jpg" in url:
            return FakeResponse(url, content=IMAGE)
        return FakeResponse(url, status=404)

    monkeypatch.setattr(dcinside, "build_session", lambda *a, **k: FakeSession(handler))
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0), max_pages=1
    )

    assert result["downloaded"] == 1
    assert result["errors"][-1]["code"] == "repeated_failure"
    assert result["ok"] is False


# ================================================================== 감사: 없음 판정
@pytest.mark.parametrize(
    "message, expected",
    [
        ("HTTP error 404 (Not Found)", True),
        ("404 Not Found", True),
        ("Tweet not found: https://x/status/1", True),
        ("This work has been deleted.", True),
        ("Account suspended", True),
        ("No status found with that ID", True),
        ("Removed by moderator", True),
        # 인증·네트워크·서버 문제는 없음의 증거가 아니다.
        ("401 Unauthorized", False),
        ("403 Forbidden", False),
        ("Login required", False),
        ("Cookie expired", False),
        ("Connection reset by peer", False),
        ("Read timed out", False),
        ("503 Service Unavailable", False),
        ("429 Too Many Requests", False),
        # 게시물 번호 안의 숫자는 HTTP 상태가 아니다.
        ("failed to fetch post 1403118", False),
        ("", False),
    ],
)
def test_absent_evidence_separates_missing_from_inconclusive(message, expected):
    outcome = {
        "ok": False,
        "errors": [{"code": None, "message": message}] if message else [],
        "rate_limited": False,
        "timeout": False,
    }
    assert post_audit._absent_evidence(outcome) is expected


def test_absent_evidence_ignores_rate_limited_and_timeout():
    """오류 문구에 404 가 섞여 있어도 429·타임아웃이면 판정하지 않는다."""
    base = {"ok": False, "errors": [{"code": None, "message": "HTTP error 404"}]}
    assert post_audit._absent_evidence(dict(base, rate_limited=True)) is False
    assert post_audit._absent_evidence(dict(base, timeout=True)) is False


def test_verify_post_returns_false_for_deleted_post(monkeypatch):
    """없는 글은 `False`(없음 확정)다. 예전에는 `None` 이라 gone 승격이 막혔다."""
    seen = []

    async def fake_list(url, **kwargs):
        seen.append(url)
        return {
            "ok": False,
            "requests": 1,
            "payload": None,
            "timeout": False,
            "rate_limited": False,
            "errors": [{"code": None, "message": "HTTP error 404 (Not Found)"}],
        }

    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site: [])

    outcome = asyncio.run(
        post_audit._verify_post("https://example.invalid/post/1", None, "example", None)
    )
    assert outcome is False
    assert seen == ["https://example.invalid/post/1"]


@pytest.mark.parametrize(
    "failure",
    [
        {"rate_limited": True, "errors": [{"message": "HTTP 429"}]},
        {"timeout": True, "errors": [{"message": "timed out"}]},
        {"errors": [{"message": "401 Unauthorized"}]},
        {"errors": [{"message": "Connection reset"}]},
        {"errors": []},
    ],
)
def test_verify_post_returns_none_for_inconclusive_failure(monkeypatch, failure):
    """판정 불가(429·타임아웃·인증·네트워크)는 `None` 으로 남겨 다음 패스에서 다시 본다."""

    async def fake_list(url, **kwargs):
        payload = {"ok": False, "requests": 1, "payload": None}
        payload.update(failure)
        return payload

    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site: [])

    assert (
        asyncio.run(post_audit._verify_post("https://example.invalid/post/1", None, "x", None))
        is None
    )


def test_verify_post_reads_present_post_from_payload(monkeypatch):
    """응답이 정상이면 목록 내용으로 있음/없음을 가른다."""

    async def present(url, **kwargs):
        return {"ok": True, "requests": 1, "payload": [[2, {"tweet_id": "1"}]]}

    async def empty(url, **kwargs):
        return {"ok": True, "requests": 1, "payload": []}

    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site: [])

    monkeypatch.setattr(gdl_executor, "list_source_posts", present)
    assert (
        asyncio.run(post_audit._verify_post("https://example.invalid/1", None, "x", None)) is True
    )

    monkeypatch.setattr(gdl_executor, "list_source_posts", empty)
    assert (
        asyncio.run(post_audit._verify_post("https://example.invalid/1", None, "x", None)) is False
    )


# ============================================================= 감사: 런(run_source) 계약
def _session():
    return database.SessionLocal()


def _clear_site(site):
    session = _session()
    try:
        for row in (
            session.execute(
                models.select(models.PostMissing).where(models.PostMissing.site == site)
            )
            .scalars()
            .all()
        ):
            session.delete(row)
        session.commit()
    finally:
        session.close()


def _drop_source(source_id, site):
    _clear_site(site)
    session = _session()
    try:
        session.query(models.PostIndex).filter(
            models.PostIndex.source_id == source_id
        ).delete()
        row = session.get(models.Source, source_id)
        if row is not None:
            session.delete(row)
        session.commit()
    finally:
        session.close()


def _create_audit_source(site, name, *, profile_id=None, group_id=None):
    session = _session()
    try:
        source = models.create_source(
            session,
            {
                "name": name,
                "url": "https://example.invalid/%s" % name,
                "site": site,
                "key": "who",
                "cyc_option": 1,
                "profile_id": profile_id,
                "profile_group_id": group_id,
            },
        )
        return int(source["id"])
    finally:
        session.close()


def _index_posts(source_id, site, posts):
    session = _session()
    try:
        for post_id, posted_at in posts:
            session.add(
                models.PostIndex(
                    source_id=source_id,
                    site=site,
                    uploader_key="who",
                    post_id=str(post_id),
                    post_url="https://example.invalid/post/%s" % post_id,
                    posted_at=posted_at,
                    media_rel="m.jpg",
                )
            )
        session.commit()
    finally:
        session.close()


def _add_suspect(source_id, site, post_id):
    session = _session()
    try:
        session.add(
            models.PostMissing(
                site=site,
                source_id=source_id,
                post_id=str(post_id),
                post_url="https://example.invalid/post/%s" % post_id,
                state=post_audit.STATE_SUSPECT,
                checks=0,
            )
        )
        session.commit()
    finally:
        session.close()


def _missing_states(site):
    session = _session()
    try:
        return {
            row.post_id: row.state
            for row in session.execute(
                models.select(models.PostMissing).where(models.PostMissing.site == site)
            )
            .scalars()
            .all()
        }
    finally:
        session.close()


def _patch_audit_deps(monkeypatch, listing_for):
    monkeypatch.setattr(
        post_audit, "_acquire_profile", lambda source: {"id": 1, "context_dir": None}
    )
    monkeypatch.setattr(
        post_audit, "_profile_budget", lambda profile_id, settings=None: {"allowed": 200}
    )
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site: [])
    monkeypatch.setattr(post_audit, "_pacing", lambda profile: None)
    monkeypatch.setattr(post_audit, "_record_usage", lambda *args: None)
    monkeypatch.setattr(gdl_executor, "list_source_posts", listing_for)
    monkeypatch.setattr(post_audit.notifier, "notify", lambda kind, **kwargs: None)


def test_run_source_verifies_pending_suspect_without_new_missing(monkeypatch):
    """신규 누락이 0건이어도 쌓여 있던 suspect 를 계속 확인한다.

    예전 조건(`new_suspect`·`promoted` 가 있을 때만 verify)에서는 이미 쌓인 4,658건이
    패스마다 그대로 남아 아무것도 확정되지 않았다.
    """
    site = "phase2-verify-site"
    _clear_site(site)
    source_id = _create_audit_source(site, "phase2-verify")
    _index_posts(source_id, site, [("900", datetime.datetime(2026, 1, 10))])
    _add_suspect(source_id, site, "902")
    source_url = "https://example.invalid/phase2-verify"
    listing = [[2, {"tweet_id": "900", "date": "2026-01-10 00:00:00"}]]
    calls = []

    async def fake_list(url, **kwargs):
        calls.append(url)
        if url == source_url:
            return {"ok": True, "requests": 2, "payload": listing, "errors": []}
        # 단건 확인은 404 — 글이 사라졌다는 확정 근거다.
        return {
            "ok": False,
            "requests": 1,
            "payload": None,
            "timeout": False,
            "rate_limited": False,
            "errors": [{"code": None, "message": "HTTP error 404 (Not Found)"}],
        }

    _patch_audit_deps(monkeypatch, fake_list)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "ok", result
        assert result["new_suspect"] == 0, result
        assert result["promoted"] == 1, result
        assert calls.count("https://example.invalid/post/902") == 1
        assert _missing_states(site)["902"] == post_audit.STATE_GONE
    finally:
        _drop_source(source_id, site)


def test_run_source_skips_verify_on_untrusted_listing(monkeypatch):
    """목록 신뢰가 깨진 패스에서는 단건 확인을 돌리지 않는다(오판 방지)."""
    site = "phase2-untrusted-site"
    _clear_site(site)
    source_id = _create_audit_source(site, "phase2-untrusted")
    _index_posts(
        source_id,
        site,
        [("%d" % (700 + index), datetime.datetime(2026, 1, 1, 0, index)) for index in range(60)],
    )
    _add_suspect(source_id, site, "999")
    calls = []

    async def fake_list(url, **kwargs):
        calls.append(url)
        return {
            "ok": True,
            "requests": 1,
            "payload": [[2, {"tweet_id": "700", "date": "2026-01-01 00:00:00"}]],
            "errors": [],
        }

    _patch_audit_deps(monkeypatch, fake_list)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["untrusted"] is True, result
        assert calls == ["https://example.invalid/phase2-untrusted"]
        assert _missing_states(site)["999"] == post_audit.STATE_SUSPECT
    finally:
        _drop_source(source_id, site)


@pytest.mark.parametrize("kind", ["profile", "group"])
def test_run_source_defers_instead_of_anonymous_fallback(monkeypatch, kind):
    """프로파일/그룹이 지정된 소스는 익명 요청으로 대신 나가지 않는다."""
    site = "phase2-deferred-%s" % kind
    _clear_site(site)
    session = _session()
    try:
        profile = models.Profile(name="phase2-profile-%s" % kind, site=site)
        session.add(profile)
        session.commit()
        profile_id = int(profile.id)
    finally:
        session.close()

    source_id = _create_audit_source(
        site,
        "phase2-deferred-%s" % kind,
        profile_id=profile_id if kind == "profile" else None,
    )
    _index_posts(source_id, site, [("900", datetime.datetime(2026, 1, 10))])

    if kind == "group":
        # 그룹 행을 만들지 않고 `_load_source` 결과만 바꾼다. 판정 입력은 이 두 키다.
        original_load = post_audit._load_source

        def fake_load(sid):
            data = original_load(sid)
            if data:
                data["effective_profile_id"] = None
                data["effective_profile_group_id"] = 4242
            return data

        monkeypatch.setattr(post_audit, "_load_source", fake_load)

    calls = []
    site_budget_calls = []

    async def fake_list(url, **kwargs):
        calls.append(url)
        return {"ok": True, "requests": 1, "payload": [], "errors": []}

    def fake_site_budget(site_name, settings=None):
        site_budget_calls.append(site_name)
        return {"allowed": 200}

    monkeypatch.setattr(post_audit, "_acquire_profile", lambda source: None)
    monkeypatch.setattr(post_audit, "_site_budget", fake_site_budget)
    monkeypatch.setattr(post_audit, "_site_pacing", lambda site_name: None)
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site_name: [])
    monkeypatch.setattr(post_audit, "_record_usage", lambda *args: None)
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "deferred", result
        assert result["reason"] == "profile_unavailable", result
        assert "pass" in result
        assert calls == []
        assert site_budget_calls == []
    finally:
        _drop_source(source_id, site)


def test_run_source_keeps_anonymous_budget_for_source_without_profile(monkeypatch):
    """계정이 설정되지 않은 소스는 지금처럼 이그레스 예산으로 감사한다."""
    site = "phase2-anon-site"
    _clear_site(site)
    source_id = _create_audit_source(site, "phase2-anon")
    _index_posts(source_id, site, [("900", datetime.datetime(2026, 1, 10))])
    source_url = "https://example.invalid/phase2-anon"
    calls = []
    site_budget_calls = []

    async def fake_list(url, **kwargs):
        calls.append(url)
        return {
            "ok": True,
            "requests": 2,
            "payload": [[2, {"tweet_id": "900", "date": "2026-01-10 00:00:00"}]],
            "errors": [],
        }

    def fake_site_budget(site_name, settings=None):
        site_budget_calls.append(site_name)
        return {"allowed": 200}

    monkeypatch.setattr(post_audit, "_acquire_profile", lambda source: None)
    monkeypatch.setattr(post_audit, "_site_budget", fake_site_budget)
    monkeypatch.setattr(post_audit, "_site_pacing", lambda site_name: None)
    monkeypatch.setattr(post_audit, "_command_options", lambda profile, site_name: [])
    monkeypatch.setattr(post_audit, "_record_usage", lambda *args: None)
    monkeypatch.setattr(gdl_executor, "list_source_posts", fake_list)
    monkeypatch.setattr(post_audit.notifier, "notify", lambda kind, **kwargs: None)

    try:
        result = asyncio.run(post_audit.run_source(source_id, trigger="test"))

        assert result["status"] == "ok", result
        assert site_budget_calls == [site]
        assert calls == [source_url]
    finally:
        _drop_source(source_id, site)
