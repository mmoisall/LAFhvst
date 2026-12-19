"""동영상 포스터 채우기 — 이미 있는 글은 요청하지 않고, 있는 글만 한 번에 받는다.

디시는 동영상 첨부의 `src` 를 비우고 `poster`(첫 프레임)만 준다. 그래서 갤러리 타일이
쓸 그림이 없어 동영상 글은 빈 칸으로 남았다. 수집기가 새로 받을 때는 포스터도 함께
저장하고, 그 전에 받아 둔 글은 이 도구가 채운다(게시물당 페이지 1회).
"""

import os

from core import dcinside

from tools import fetch_dcinside_posters as tool


class _Response:
    def __init__(self, content=b"", text="", status=200):
        self.content = content
        self.text = text
        self.status_code = status
        self.headers = {}


class _Session:
    def __init__(self, page, poster):
        self.page = page
        self.poster = poster
        self.calls = []

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.calls.append(url)
        if "img.dcinside" in url or "download.php" in url or "viewmovie.php" in url:
            return _Response(content=self.poster)
        return _Response(text=self.page)


VIEW = """
<div class="write_div" id="write_div">
  <p>본문</p>
  <video class="dc_mv" controls poster="https://dcm1.dcinside.co.kr/viewmovie.php?code=0978&amp;key=d9978d08&amp;type=jpg&amp;ss=4"></video>
</div>
"""

VIDEO = b"\x00\x00\x00\x20ftypisom" + b"0" * 800
POSTER = b"\xff\xd8\xff\xe0" + b"1" * 900


def _write(directory, name, payload=VIDEO):
    path = directory / name
    path.write_bytes(payload)
    return path


def _poster(directory, name):
    return dcinside.find_poster(str(directory), name)


def test_poster_targets_lists_videos_without_posters(tmp_path):
    missing = "2021-10-07 223146 - 어스름빛 - dcinside - 1248005-1(김코우그리는법).mp4"
    _write(tmp_path, missing)
    had = "2018-06-30 000000 - 어스름빛 - dcinside - 942252-2(푸하하).mp4"
    _write(tmp_path, had)
    saved = dcinside.poster_path(str(tmp_path), had, "jpg")
    os.makedirs(os.path.dirname(saved), exist_ok=True)
    with open(saved, "wb") as handle:
        handle.write(POSTER)
    # 이미지는 대상이 아니다.
    _write(tmp_path, "2021-02-17 000000 - 어스름빛 - dcinside - 891272-1(낙서).jpg", POSTER)

    targets = tool.poster_targets(str(tmp_path))

    assert list(targets) == ["1248005"]
    assert [item["index"] for item in targets["1248005"]] == [1]
    assert targets["1248005"][0]["name"] == missing


def test_apply_posters_saves_only_present_posters(tmp_path):
    name = "2021-10-07 223146 - 어스름빛 - dcinside - 1248005-1(김코우그리는법).mp4"
    _write(tmp_path, name)
    targets = tool.poster_targets(str(tmp_path))
    session = _Session(VIEW, POSTER)

    summary = tool.apply_posters(
        session, str(tmp_path), "furry", "", targets, apply_changes=True, pace=(0, 0)
    )

    assert summary["saved"] == 1, summary
    assert not summary["failed"]
    saved = _poster(tmp_path, name)
    assert saved and saved.replace("\\", "/").split("/")[-2] == "posters"
    with open(saved, "rb") as handle:
        assert handle.read() == POSTER
    # 포스터는 첨부가 아니다 — 폴더의 미디어 수가 그대로여야 한다.
    media = [entry for entry in os.listdir(tmp_path) if entry.endswith(".mp4")]
    assert media == [name]


def test_apply_posters_skips_posts_without_a_poster_url(tmp_path):
    """포스터를 안 주는 글(트위터 동영상 등)은 실패가 아니라 건너뜀이다."""
    name = "2026-01-01 000000 - who - twitter - 777-1(clip).mp4"
    _write(tmp_path, name)
    targets = tool.poster_targets(str(tmp_path))
    session = _Session('<div class="write_div"><p>본문</p></div>', POSTER)

    summary = tool.apply_posters(
        session, str(tmp_path), "furry", "", targets, apply_changes=True, pace=(0, 0)
    )

    assert summary["saved"] == 0
    assert summary["skipped"] == 1
    assert not summary["failed"]
    assert _poster(tmp_path, name) is None


def test_dry_run_does_not_request(tmp_path):
    name = "2021-10-07 223146 - 어스름빛 - dcinside - 1248005-1(김코우그리는법).mp4"
    _write(tmp_path, name)
    targets = tool.poster_targets(str(tmp_path))
    session = _Session(VIEW, POSTER)

    summary = tool.apply_posters(
        session, str(tmp_path), "furry", "", targets, apply_changes=False, pace=(0, 0)
    )

    assert summary["saved"] == 0
    assert session.calls == []
    assert _poster(tmp_path, name) is None
