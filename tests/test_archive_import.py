"""통조림 가져오기 도구 계약.

디시가 오래된 첨부를 지운 글은 본문·댓글만 남고 이미지·동영상이 비어 있다. 외부 아카이브에
같은 글이 남아 있어 그것으로 메우는데, 판정이 틀리면 **이미 있는 그림을 다시 받아 중복**을
만들거나(같은 글에 사본 두 장) 빠진 동영상을 계속 놓친다. 그래서 건너뛰기 판정을 고정한다.
"""

import json
import os

from core import dcinside, models
from tools import import_archive_media as tool

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200
MP4 = b"\x00\x00\x00\x20ftypisom" + b"0" * 200


class _StubSession:
    def get(self, *args, **kwargs):
        return None

    def close(self):
        return None


class FakeClient:
    """아카이브 대역. `list_files`/`download` 만 있으면 도구가 돈다."""

    def __init__(self, listing=None, payloads=None):
        self.listing = listing or {}
        self.payloads = payloads or {}
        self.downloaded = []
        self.listed = []

    def list_files(self, number):
        self.listed.append(str(number))
        return self.listing.get(str(number))

    def download(self, number, name):
        self.downloaded.append((str(number), name))
        return self.payloads.get(name, PNG)

    def close(self):
        return None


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


def _record(directory, number, *, title="낙서", comments=0):
    path = dcinside.post_file_path(directory, "furry", number)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {
        "category": "dcinside",
        "board": "furry",
        "id": str(number),
        "title": title,
        "post_url": "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=%s" % number,
        "author": {"name": "어스름빛", "id": "fer1597", "ip": ""},
        "date": "2021-02-17T18:54:56",
        "views": 344,
        "recommend": 28,
        "dislike": None,
        "body": "두 기린",
        "comment_total": comments,
        "comments": [],
        "collected_at": "2026-12-15T19:00:00",
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False)
    return path


def _touch(directory, name, payload=b"x"):
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(payload)
    return name


def _run(monkeypatch, directory, client, numbers=None, *, apply_changes=True, missing_only=False):
    monkeypatch.setattr(tool, "init_db", lambda: None)
    monkeypatch.setattr(tool, "get_session", lambda: _StubSession())
    monkeypatch.setattr(models, "get_source", lambda session, source_id: _source(directory))
    return tool.import_numbers(
        275,
        numbers,
        client=client,
        apply_changes=apply_changes,
        do_index=False,
        missing_only=missing_only,
    )


def test_credentials_prefers_args_then_env_then_file(monkeypatch, tmp_path):
    """접속 정보 우선순위 — 인자 > 환경 변수 > data/archive_ftp.json > 기본 호스트."""
    path = tmp_path / "archive_ftp.json"
    path.write_text(
        json.dumps({"host": "file-host", "user": "file-user", "password": "file-pass"}),
        encoding="utf-8",
    )
    for name in ("LAF_ARCHIVE_FTP_HOST", "LAF_ARCHIVE_FTP_USER", "LAF_ARCHIVE_FTP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)

    from_file = tool.credentials([], str(path))
    assert from_file == {
        "host": "file-host",
        "user": "file-user",
        "password": "file-pass",
        "root": tool.DEFAULT_ROOT,
    }

    monkeypatch.setenv("LAF_ARCHIVE_FTP_USER", "env-user")
    from_env = tool.credentials([], str(path))
    assert from_env["user"] == "env-user"
    assert from_env["password"] == "file-pass"

    from_args = tool.credentials(["--user", "arg-user", "--password", "arg-pass"], str(path))
    assert from_args["user"] == "arg-user"
    assert from_args["password"] == "arg-pass"


def test_credentials_defaults_host_and_root(monkeypatch, tmp_path):
    for name in ("LAF_ARCHIVE_FTP_HOST", "LAF_ARCHIVE_FTP_USER", "LAF_ARCHIVE_FTP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    empty = tool.credentials([], str(tmp_path / "missing.json"))
    assert empty["host"] == "dcinarchive.duckdns.org"
    assert empty["root"] == "/furry"
    assert empty["user"] == "" and empty["password"] == ""


def test_media_files_drops_the_text_record():
    entries = [
        {"name": "text-content(891272).txt", "size": 200},
        {"name": "b.png", "size": 10},
        {"name": ".mark_file.txt", "size": 7},
    ]
    assert [entry["name"] for entry in tool.media_files(entries)] == ["b.png"]


def test_original_stems_reads_both_shapes():
    # 괄호 안이 `제목 - 원본명` 이거나, 제목과 원본이 같아 하나만 남는다.
    assert "abc-1" in tool.original_stems("2021-02-17 185456 - 어스름빛 - dcinside - 891272-1(낙서 - ABC-1).png")
    assert "낙서" in tool.original_stems("2021-02-17 185456 - 어스름빛 - dcinside - 891272-1(낙서).png")


def test_missing_files_skips_what_is_already_saved(tmp_path):
    name = _touch(str(tmp_path), "2021-02-17 185456 - 어스름빛 - dcinside - 891272-1(낙서 - ABCD).png")
    local = tool.local_media(str(tmp_path), "891272")
    assert local == [{"name": name, "num": 1}]
    attachments = tool.media_files([{"name": "abcd.png", "size": 10}])
    assert tool.missing_files(attachments, local) == []


def test_missing_files_does_not_duplicate_when_names_disagree(tmp_path):
    """디시가 같은 파일에 다른 UUID 를 준 글(1368467) — 개수가 같으면 새 파일이 아니다."""
    _touch(str(tmp_path), "2022-01-12 221816 - 어스름빛 - dcinside - 1368467-1(제목 - AAA).jpg")
    local = tool.local_media(str(tmp_path), "1368467")
    attachments = tool.media_files([{"name": "bbb.jpg", "size": 10}])
    assert tool.missing_files(attachments, local) == []


def test_missing_files_adds_the_video_we_never_downloaded(tmp_path):
    """942252 — 이미지만 받고 동영상을 놓친 글. 개수 차이 1 만큼 동영상이 대상이다."""
    _touch(str(tmp_path), "2021-03-24 223036 - 어스름빛 - dcinside - 942252-1(푸하하 - D72F).png")
    local = tool.local_media(str(tmp_path), "942252")
    attachments = tool.media_files(
        [{"name": "9978d0.mp4", "size": 20}, {"name": "d72f.png", "size": 10}]
    )
    assert [entry["name"] for entry in tool.missing_files(attachments, local)] == ["9978d0.mp4"]


def test_missing_files_force_imports_everything(tmp_path):
    _touch(str(tmp_path), "2021-03-24 223036 - 어스름빛 - dcinside - 942252-1(푸하하 - D72F).png")
    local = tool.local_media(str(tmp_path), "942252")
    attachments = tool.media_files([{"name": "d72f.png", "size": 10}])
    assert tool.missing_files(attachments, local, force=True) == attachments


def test_missing_only_skips_posts_that_already_have_files(monkeypatch, tmp_path):
    """정기 점검 모드 — 파일이 하나라도 있으면 아카이브를 조회하지 않는다.

    아카이브는 남의 NAS 다. 글 588건의 디렉터리를 매번 여는 대신, 첨부가 비어 있는 글만
    확인해 비용을 '빈 글 수'로 줄인다.
    """
    directory = str(tmp_path)
    _record(directory, "891272")
    _touch(directory, "2021-02-17 185456 - 어스름빛 - dcinside - 891272-1(낙서 - ABCD).png")
    client = FakeClient({"891272": [{"name": "abcd.png", "size": 10}]})
    summary = _run(monkeypatch, directory, client, ["891272"], missing_only=True)
    assert client.listed == [], "이미 받은 글은 조회하면 안 된다"
    assert summary["already"] == 1
    assert summary["saved"] == 0


def test_missing_only_still_imports_empty_posts(monkeypatch, tmp_path):
    directory = str(tmp_path)
    _record(directory, "891272")
    client = FakeClient({"891272": [{"name": "abcd.png", "size": len(PNG)}]})
    summary = _run(monkeypatch, directory, client, ["891272"], missing_only=True)
    assert summary["saved"] == 1
    assert len([n for n in os.listdir(directory) if n.endswith(".png")]) == 1


def test_dry_run_lists_targets_without_touching_files(monkeypatch, tmp_path):
    directory = str(tmp_path)
    _record(directory, "891272")
    client = FakeClient({"891272": [{"name": "abcd.png", "size": 300}]})
    summary = _run(monkeypatch, directory, client, ["891272"], apply_changes=False)
    assert summary["saved"] == 1
    assert summary["posts"] == 1
    assert client.downloaded == []
    assert [name for name in os.listdir(directory) if name.endswith(".png")] == []


def test_apply_writes_media_without_media_metadata(monkeypatch, tmp_path):
    directory = str(tmp_path)
    record_path = _record(directory, "891272")
    with open(record_path, encoding="utf-8") as handle:
        record_before = handle.read()
    client = FakeClient({"891272": [{"name": "abcd.png", "size": len(PNG)}]})
    summary = _run(monkeypatch, directory, client, ["891272"])
    assert summary["saved"] == 1

    media = [name for name in os.listdir(directory) if name.endswith(".png")]
    assert len(media) == 1
    assert "- dcinside - 891272-1(" in media[0]
    assert media[0].startswith("2021-02-17 185456 - 어스름빛")
    # 수집기와 같은 규칙으로 미디어만 추가한다. 미디어별 JSON 은 쓰지 않고, 이미 있는
    # 글 기록도 건드리지 않는다(지표는 수집 시점 값으로 남는다).
    assert not os.path.isfile(
        os.path.join(directory, ".metadata", media[0] + ".json")
    )
    with open(record_path, encoding="utf-8") as handle:
        assert handle.read() == record_before


def test_apply_appends_after_existing_files(monkeypatch, tmp_path):
    directory = str(tmp_path)
    _record(directory, "942252")
    _touch(directory, "2021-03-24 223036 - 어스름빛 - dcinside - 942252-1(푸하하 - D72F).png")
    client = FakeClient(
        {"942252": [{"name": "9978d0.mp4", "size": len(MP4)}, {"name": "d72f.png", "size": 10}]},
        {"9978d0.mp4": MP4},
    )
    summary = _run(monkeypatch, directory, client, ["942252"])
    assert summary["saved"] == 1
    videos = [name for name in os.listdir(directory) if name.endswith(".mp4")]
    assert len(videos) == 1
    assert "- dcinside - 942252-2(" in videos[0]


def test_second_run_imports_nothing(monkeypatch, tmp_path):
    directory = str(tmp_path)
    _record(directory, "891272")
    client = FakeClient({"891272": [{"name": "abcd.png", "size": len(PNG)}]})
    _run(monkeypatch, directory, client, ["891272"])
    before = sorted(os.listdir(directory))
    client.downloaded.clear()

    summary = _run(monkeypatch, directory, client, ["891272"])
    assert summary["saved"] == 0
    assert summary["already"] == 1
    assert client.downloaded == []
    assert sorted(os.listdir(directory)) == before


def test_missing_archive_directory_is_not_a_failure(monkeypatch, tmp_path):
    directory = str(tmp_path)
    _record(directory, "2854375")
    client = FakeClient({})
    summary = _run(monkeypatch, directory, client, ["2854375"])
    assert summary["no_directory"] == ["2854375"]
    assert summary["failed"] == []


def test_post_without_record_is_skipped(monkeypatch, tmp_path):
    os.makedirs(os.path.join(str(tmp_path), ".metadata", "posts"), exist_ok=True)
    client = FakeClient({"777": [{"name": "a.png", "size": 1}]})
    summary = _run(monkeypatch, str(tmp_path), client, ["777"])
    assert summary["no_record"] == ["777"]
    assert summary["saved"] == 0
