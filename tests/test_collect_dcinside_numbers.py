"""번호 목록 수집 도구 계약.

목록 역스캔은 말머리 필터를 통과한 글만 받으므로, 말머리를 다르게 단 글은 몇만 쪽을 다시
훑어도 잡히지 않는다. 이 도구는 번호를 직접 받아 그 구멍을 메운다. 잘못 동작하면 이미 있는
파일을 덮어쓰거나 없는 글을 기록하므로, 건너뛰기·기록·차단 처리를 고정한다.
"""

import json
import os
import sys

import pytest

from core import dcinside
from core import models
from tools import collect_dcinside_numbers as tool

VIEW_HTML = """
<article>
  <span class="title_subject">\ub099\ub099\uc11c</span><span class="gall_date" title="2026-12-16 18:20:11"></span>
  <div class="gall_writer" data-nick="\uc5b4\uc2a4\ub984\ube5b" data-uid="fer1597" data-ip=""></div>
  <div class="write_div"><p>\uc624\ub298 \ub0b4\uac00 \uadf8\ub9b0\uac70</p>
    <img src="https://dcimg6.dcinside.co.kr/viewimage.php?id=abc">
  </div>
  <ul class="appending_file"><li>
    <a href="https://image.dcinside.com/download.php?no=abc&f_no=01a2-87b6.jpg">01a2-87b6.jpg</a>
  </li></ul>
</article>
"""

BLOCKED_HTML = "<html><body>\uc785\ub839\uc790\ub9cc \uc774\uc6a9\ud560 \uc218 \uc788\uc2b5\ub2c8\ub2e4</body></html>"

IMAGE = b"\xff\xd8" + b"0" * 500


class FakeResponse:
    def __init__(self, url, status=200, text="", content=b"", headers=None):
        self.url = url
        self.status_code = status
        self.text = text
        self.content = content
        self.headers = headers or {}


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.calls.append(url)
        for pattern, response in self.routes:
            if pattern in url:
                return response(url) if callable(response) else response
        return FakeResponse(url, status=404)

    def post(self, url, data=None, headers=None, timeout=None, **kwargs):
        self.calls.append(url)
        return FakeResponse(url, status=404)

    @property
    def cookies(self):
        return {}


class _StubSession:
    def get(self, *args, **kwargs):
        return None

    def close(self):
        return None


@pytest.fixture
def download_dir(tmp_path):
    path = tmp_path / "dcinside"
    path.mkdir()
    return str(path)


def _source(directory):
    return {
        "id": 275,
        "site": "dcinside",
        "key": "furry",
        "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
        "download_directory": directory,
        "config": {"collect_comments": False},
        "profile_id": None,
        "effective_profile_id": None,
    }


def _run(monkeypatch, directory, argv, html=VIEW_HTML, status=200):
    session = FakeSession([("download.php", FakeResponse("download", content=IMAGE))])
    monkeypatch.setattr(tool, "init_db", lambda: None)
    monkeypatch.setattr(tool, "get_session", lambda: _StubSession())
    monkeypatch.setattr(models, "get_source", lambda session, source_id: _source(directory))
    monkeypatch.setattr(dcinside, "build_session", lambda *a, **k: session)
    monkeypatch.setattr(
        dcinside, "_fetch", lambda *a, **k: (FakeResponse("view", status=status, text=html), "")
    )
    monkeypatch.setattr(dcinside, "_sleep_between", lambda *a, **k: True)
    monkeypatch.setattr(sys, "argv", ["tool", "--source-id", "275"] + argv)
    return session, tool.main()


def test_numbers_accepts_inline_file_and_dedupes(tmp_path):
    listing = tmp_path / "numbers.txt"
    listing.write_text("2854375\n\n2852110, 2854375\nnot-a-number\n", encoding="utf-8")
    numbers = tool._numbers(["--numbers", "2852646, 2854375", "--numbers-file", str(listing)])
    assert numbers == ["2852646", "2854375", "2852110"]


def test_numbers_requires_input():
    with pytest.raises(SystemExit):
        tool._numbers([])


def test_already_have_detects_record_and_saved_image(download_dir):
    assert tool._already_have(download_dir, "furry", "100") is False

    record = dcinside.post_file_path(download_dir, "furry", "100")
    os.makedirs(os.path.dirname(record), exist_ok=True)
    with open(record, "w", encoding="utf-8") as handle:
        json.dump({"id": "100"}, handle)
    assert tool._already_have(download_dir, "furry", "100") is True

    # 글 기록이 없어도 1번 이미지가 있으면 받은 글로 본다(이미지 전용 글).
    open(os.path.join(download_dir, "2026-12-16 - \uc5b4\uc2a4\ub984\ube5b - dcinside - 200-1(\ub099\ub099\uc11c).jpg"), "w").close()
    assert tool._already_have(download_dir, "furry", "200") is True


def test_dry_run_touches_nothing(monkeypatch, download_dir):
    session, code = _run(monkeypatch, download_dir, ["--numbers", "2854375"])
    assert code == 0
    assert os.listdir(download_dir) == []
    assert session.calls == []


def test_apply_saves_image_and_post_record(monkeypatch, download_dir):
    _, code = _run(monkeypatch, download_dir, ["--numbers", "2854375", "--apply"])
    assert code == 0

    media = [name for name in os.listdir(download_dir) if name.endswith(".jpg")]
    assert len(media) == 1
    assert "2854375-1" in media[0]
    # 미디어별 JSON 은 만들지 않는다. 글 기록 1파일이 그 값을 대신한다.
    assert not os.path.isfile(
        os.path.join(download_dir, ".metadata", media[0] + ".json")
    )

    record = json.loads(
        open(dcinside.post_file_path(download_dir, "furry", "2854375"), encoding="utf-8").read()
    )
    assert record["id"] == "2854375"
    assert record["title"] == "\ub099\ub099\uc11c"
    assert record["author"]["id"] == "fer1597"
    assert record["body"] == "\uc624\ub298 \ub0b4\uac00 \uadf8\ub9b0\uac70"
    assert record["date"] == "2026-12-16T18:20:11"
    # 이 소스는 `collect_comments: False` 다. 댓글 키 자체가 없다(빈 목록과 구분).
    assert "comments" not in record
    assert "comment_total" not in record


def test_apply_skips_number_already_downloaded(monkeypatch, download_dir):
    _run(monkeypatch, download_dir, ["--numbers", "2854375", "--apply"])
    before = sorted(os.listdir(download_dir))

    session, code = _run(monkeypatch, download_dir, ["--numbers", "2854375", "--apply"])
    assert code == 0
    assert sorted(os.listdir(download_dir)) == before
    assert session.calls == []  # 이미 받은 번호는 요청조차 보내지 않는다


def test_blocked_response_is_reported_and_not_recorded(monkeypatch, download_dir):
    _, code = _run(
        monkeypatch, download_dir, ["--numbers", "2854375", "--apply"], html=BLOCKED_HTML
    )
    assert code == 0
    assert os.listdir(download_dir) == []
    assert not os.path.isfile(dcinside.post_file_path(download_dir, "furry", "2854375"))


def test_deleted_post_is_reported(monkeypatch, download_dir):
    # 차단도 아니고 본문도 없는 응답(삭제·이동)은 기록하지 않는다.
    _, code = _run(monkeypatch, download_dir, ["--numbers", "2854375", "--apply"], html="<html></html>")
    assert code == 0
    assert os.listdir(download_dir) == []
