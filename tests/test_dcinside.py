"""디시인사이드 갤러리 수집 계약 테스트.

실제 HTTP는 쓰지 않는다. 목록/게시물 HTML 파싱, 파일명 규약, 중복 스킵,
Referer 를 붙인 다운로드, `.metadata` 작성까지만 계약으로 고정한다.
"""

import datetime
import json
import os

import pytest

from core import dcinside, post_index, utils

LIST_PAGE = """
<table>
<tr class="ub-content ">
  <td class="gall_num" style="height:25px;">-</td>
  <td class="gall_subject"><b>AD</b></td>
  <td class="gall_tit ub-word"><a href="https://link.coupang.com/a/x"><b>광고</b></a></td>
  <td class="gall_writer ub-writer" user_name="운영자"><b>운영자</b></td>
  <td class="gall_date">26/12/14</td>
  <td class="gall_count">-</td>
  <td class="gall_recommend">-</td>
</tr>
<tr class="ub-content us-post" data-no="100" data-type="icon_pic" >
  <td class="gall_num">100</td>
  <td class="gall_subject">일반</td>
  <td class="gall_tit ub-word">
    <a href="/mgallery/board/view/?id=furry&no=100&page=1"><em class="icon_img icon_pic"></em><b>그림 &amp; 낙서</b></a>
    <a class="reply_numbox" href="https://gall.dcinside.com/x"><span class="reply_num">[12]</span></a>
  </td>
  <td class="gall_writer ub-writer" data-nick="Shiron" data-uid="eevee2679" data-ip="">
    <b>Shiron</b>
  </td>
  <td class="gall_date" title="2026-12-14 14:40:57">26.12.14</td>
  <td class="gall_count">133</td>
  <td class="gall_recommend">7</td>
</tr>
</table>
"""

VIEW_PAGE = """
<article>
  <div class="gall_writer ub-writer" data-nick="Shiron" data-uid="eevee2679" data-ip="">
  <h3><span class="title_subject">팜술 (2)</span></h3>
  <span class="gall_date" title="2026-12-14 14:40:57">2026.12.14 14:40:57</span>
  <div class="write_div" id="write_div">
    <p>본문</p>
    <img src="https://dcimg6.dcinside.co.kr/viewimage.php?id=abc&no=def">
  </div>
  <div class="gall_reply">
  <ul class="appending_file" style="display:;">
    <li><a href="https://image.dcinside.com/download.php?no=abc&amp;f_no=01a2-87b6.jpg" class="filename">01a2-87b6.jpg</a></li>
    <li><a href="https://image.dcinside.com/download.php?no=abc&amp;f_no=01a2-8900.png" class="filename">01a2-8900.png</a></li>
  </ul>
</article>
"""


VIEW_PAGE_MINOR = """
<article>
  <div class="gallview_head">
    <div class="gall_writer ub-writer" data-nick="어스름빛" data-uid="fer1597" data-ip="">
    <span class="gall_date" title="2026-12-13 07:31:11">2026.12.13 07:31:11</span>
    <div class="fr">
      <span class="gall_scrap"><button class="sp_scrap viewscrap">스크랩</button></span>
      <span class="gall_count">조회 803</span>
      <span class="gall_reply_num">추천 31</span>
      <span class="gall_comment"><a href="#focus_cmt">댓글 13</a></span>
    </div>
  </div>
  <div class="write_div" style="overflow:hidden;"><p>본문</p></div>
</article>
"""

# 일반 갤러리 응답에는 투표 상자에 비추천 칸이 있다. 마이너 갤러리 응답에는 그 칸 자체가 없다.
VIEW_PAGE_REGULAR = """
<article>
  <div class="gall_writer ub-writer" data-nick="운영자" data-uid="" data-ip="">
  <span class="gall_date" title="2020-09-28 17:55:48">2020.09.28 17:55:48</span>
  <span class="gall_count">조회 62048</span>
  <span class="gall_reply_num">추천 77</span>
  <div class="write_div"><p>본문</p></div>
  <div class="btn_recommend_box">
    <p class="up_num font_red" id="recommend_view_up_1476608">77</p>
    <p class="sup_num"><span class="font_blue smallnum" id="recommend_view_up_fix_1476608">25</span></p>
    <p class="down_num" id="recommend_view_down_1476608">197</p>
  </div>
</article>
"""


class FakeResponse:
    def __init__(self, url, status=200, text="", content=b"", headers=None):
        self.url = url
        self.status_code = status
        self.text = text
        self.content = content
        self.headers = headers or {}


class FakeSession:
    """requests.Session 대역. 호출 기록을 남겨 Referer 를 검증한다."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.calls.append({"url": url, "headers": headers or {}})
        for pattern, response in self.routes:
            if pattern in url:
                return response(url) if callable(response) else response
        return FakeResponse(url, status=404)

    def post(self, url, data=None, headers=None, timeout=None, **kwargs):
        self.calls.append({"url": url, "headers": headers or {}, "data": dict(data or {})})
        for pattern, response in self.routes:
            if pattern in url:
                return response(url) if callable(response) else response
        return FakeResponse(url, status=404)

    @property
    def cookies(self):
        return {}


def test_parse_list_page_reads_posts_and_skips_ads():
    posts = dcinside.parse_list_page(LIST_PAGE)
    assert len(posts) == 1
    post = posts[0]
    assert post["no"] == "100"
    assert post["title"] == "그림 & 낙서"
    assert post["comments"] == 12
    assert post["posted"] == datetime.datetime(2026, 12, 14, 14, 40, 57)
    assert post["nick"] == "Shiron"
    assert post["uid"] == "eevee2679"
    assert post["views"] == 133
    assert post["recommend"] == 7
    assert post["type"] == "icon_pic"


def test_parse_view_page_prefers_attachments():
    page = dcinside.parse_view_page(VIEW_PAGE)
    assert page["title"] == "팜술 (2)"
    assert page["posted"] == datetime.datetime(2026, 12, 14, 14, 40, 57)
    assert page["nick"] == "Shiron"
    assert [item["name"] for item in page["attachments"]] == ["01a2-87b6.jpg", "01a2-8900.png"]
    assert page["attachments"][0]["url"].endswith("no=abc&f_no=01a2-87b6.jpg")
    assert page["inline"] == ["https://dcimg6.dcinside.co.kr/viewimage.php?id=abc&no=def"]


def test_parse_view_page_inline_when_no_attachment():
    html = VIEW_PAGE.split('<ul class="appending_file"')[0] + "</article>"
    page = dcinside.parse_view_page(html)
    assert page["attachments"] == []
    assert page["inline"] and page["inline"][0].startswith("https://dcimg6.dcinside.co.kr/")


def test_parse_view_page_skips_scripts_and_nested_divs():
    """현행 마크업은 `write_div` 뒤에 `gall_reply` 가 오지 않는다. 종료 지점을 짐작하면
    뒤따르는 스크립트 템플릿(`dc official App` 문구)까지 본문으로 삼킨다."""
    html = """
<article>
  <h3 class="title ub-word">
    <span class="title_headtext">[일반]</span> <span class="title_subject">본문제목</span><span class="title_device"><em class="blind">앱에서 작성</em></span></h3>
  <div class="gall_writer ub-writer" data-nick="어스름빛" data-uid="fer1597" data-ip="">
  <span class="gall_date" title="2026-12-13 10:02:05">26.12.13</span>
  <div class="write_div" style="overflow:hidden;">
    <p style="text-align:left;"></p><div><img src="https://dcimg6.dcinside.co.kr/viewimage.php?id=abc&no=1"></div>
    <div><p>본문 첫 줄</p></div>
  </div>
  <script>var tpl = "dc official App if(window.OutLink){";</script>
  <div class="ad">광고</div>
</article>
"""
    page = dcinside.parse_view_page(html)
    assert page["title"] == "본문제목"
    assert page["body"] == "본문 첫 줄"
    assert "OutLink" not in page["body"]
    assert page["inline"] == ["https://dcimg6.dcinside.co.kr/viewimage.php?id=abc&no=1"]


def test_parse_view_page_finds_video_attachments():
    """동영상 첨부는 `<video class="dc_mv">` 로 오고 `src` 가 없다.

    포스터 URL 의 `type` 만 `mp4` 로 바꾸면 원본 영상이 온다(실측: 200 + video/mp4,
    1,084,072 B — 외부 아카이브 사본과 같은 바이트). 이 경로를 놓치면 동영상 글은
    첨부가 통째로 사라진다(이 작가 글 3건이 그렇게 비어 있었다).
    """
    html = """
<article>
  <span class="title_subject">김코우그리는법</span><span class="gall_date" title="2021-10-07 22:31:46"></span>
  <div class="gall_writer" data-nick="어스름빛" data-uid="fer1597" data-ip=""></div>
  <div class="write_div">
    <video class="dc_mv" controls playsinline poster="https://dcm1.dcinside.co.kr/viewmovie.php?code=0978&amp;key=d9978d08aa&amp;type=jpg&amp;ss=4"></video>
  </div>
</article>
"""
    page = dcinside.parse_view_page(html)
    assert [item["name"] for item in page["attachments"]] == ["9978d08aa.mp4"]
    url = page["attachments"][0]["url"]
    assert "type=mp4" in url and "type=jpg" not in url
    assert url.startswith("https://dcm1.dcinside.co.kr/viewmovie.php?code=0978&key=d9978d08aa") or "key=d9978d08aa" in url


def test_parse_view_page_ignores_videos_without_movie_poster():
    html = '<div class="write_div"><video class="dc_mv" poster="https://example.com/thumb.png"></video></div>'
    assert dcinside.parse_view_page(html)["attachments"] == []


def test_parse_view_page_keeps_file_attachment_before_video():
    """이미지 첨부 + 동영상 글은 순서가 고정돼야 다시 받을 때 같은 번호로 건너뛴다."""
    html = """
<article>
  <span class="title_subject">푸하하</span>
  <div class="write_div">
    <video class="dc_mv" poster="https://dcm1.dcinside.co.kr/viewmovie.php?key=dabc&type=jpg"></video>
  </div>
  <ul class="appending_file"><li>
    <a href="https://image.dcinside.com/download.php?no=abc&f_no=d72f.png">d72f.png</a>
  </li></ul>
</article>
"""
    page = dcinside.parse_view_page(html)
    assert [item["name"] for item in page["attachments"]] == ["d72f.png", "abc.mp4"]


def test_parse_view_page_reads_views_and_recommend():
    """게시물 페이지는 조회·추천을 `<span>` 으로 준다. `<td>` 만 보던 파서가 놓쳐서
    글 단위 기록의 조회·추천이 전부 0 으로 남았다."""
    page = dcinside.parse_view_page(VIEW_PAGE_MINOR)
    assert page["views"] == 803
    assert page["recommend"] == 31


def test_parse_view_page_dislike_none_when_gallery_hides_it():
    """마이너 갤러리 응답에는 비추천 칸이 없다. 0 은 '비추 0' 이라는 거짓 정보라 None 이다."""
    page = dcinside.parse_view_page(VIEW_PAGE_MINOR)
    assert page["dislike"] is None


def test_parse_view_page_reads_dislike_from_vote_box():
    page = dcinside.parse_view_page(VIEW_PAGE_REGULAR)
    # 고정닉 추천 수(`recommend_view_up_fix_`)가 아니라 투표 상자의 전체 값이다.
    assert page["recommend"] == 77
    assert page["dislike"] == 197


def test_parse_view_page_ignores_count_cells_of_other_lists():
    """게시물 페이지 아래 관련 글 목록에도 `gall_count` 칸이 있다. 상단 요약(`조회 803`)을
    먼저 찾지 않으면 다른 글의 조회수를 집는다."""
    html = '<table><tr><td class="gall_count">99999</td><td class="gall_recommend">-</td></tr></table>'
    page = dcinside.parse_view_page(html + VIEW_PAGE_MINOR)
    assert page["views"] == 803


def test_build_filename_parses_back_with_app_convention():
    name = dcinside.build_filename(
        datetime.datetime(2026, 12, 14, 14, 40, 57), "Shi/ron (2)", "2853323", 1, "팜술 (2)/x", "JPG"
    )
    parsed = post_index.parse_filename(name)
    assert parsed["post_id"] == "2853323"
    assert parsed["posted_at"] == datetime.datetime(2026, 12, 14, 14, 40, 57)
    assert parsed["author"] == "Shiron 2"
    assert parsed["site"] == "dcinside"
    assert name.endswith(".jpg")
    assert "(" not in name.split("- 2853323")[1].rsplit("(", 1)[1]


def test_build_filename_keeps_original_attachment_name_inside_parens():
    name = dcinside.build_filename(
        datetime.datetime(2026, 12, 14, 14, 40, 57),
        "Shiron",
        "2853323",
        2,
        "팜술 (2)/x",
        "jpg",
        "IMG_0500 (1).JPG",
    )
    assert "IMG_0500 1" in name
    assert name.count("(") == 1 and name.endswith(").jpg")
    # 원본 이름을 붙여도 앱 규약 파서는 그대로 읽어야 한다(색인·중복 판정이 여기 걸린다).
    parsed = post_index.parse_filename(name)
    assert parsed["post_id"] == "2853323"
    assert parsed["author"] == "Shiron"
    assert parsed["site"] == "dcinside"


def test_build_filename_ignores_original_equal_to_title():
    name = dcinside.build_filename(None, "ㅇㅇ", "1", 1, "팜술", "jpg", "팜술.png")
    assert name.endswith("(팜술).jpg")
    assert " - 팜술 - 팜술" not in name


def test_build_filename_keeps_full_uuid_attachment_name():
    # DC 이미지 첨부의 "원본 첨부파일" 이름은 UUID 다. 중간에서 자르면 원문과 대조할 수
    # 없으므로 첨부 이름은 통째로 남고 제목 쪽이 줄어야 한다.
    uuid = "01a26c61-b5f7-73d4-b186-c4a3a050ffe1"
    name = dcinside.build_filename(
        datetime.datetime(2026, 12, 13, 7, 31, 11),
        "어스름빛",
        "2852646",
        1,
        "꺼져라앗-★(중성마녀 톤으로)",
        "jpg",
        uuid + ".jpg",
    )
    assert uuid in name
    inner = name.split("- 2852646-1(", 1)[1][: -len(").jpg")]
    assert len(inner) <= 90
    assert inner.endswith(uuid)
    assert post_index.parse_filename(name)["post_id"] == "2852646"


def test_attachment_name_prefers_real_filename():
    url = "https://image.dcinside.com/download.php?no=abc&f_no=deadbeef"
    assert dcinside._attachment_name(url, "IMG_0500.jpg") == "IMG_0500.jpg"
    # 확장자가 붙은 쪽이 원본 이름이다. 해시 f_no 는 확장자가 없어 밀린다.
    real = "https://image.dcinside.com/download.php?no=abc&f_no=IMG_0500.jpg"
    assert dcinside._attachment_name(real, "IMG_0500.jpg") == "IMG_0500.jpg"
    # 스크립트 이름은 파일명이 아니다.
    assert dcinside._attachment_name("https://image.dcinside.com/download.php?no=abc", "") == ""


def test_site_url_maps_dcinside():
    from core import site_url

    assert site_url.make_url("dcinside", "furry") == "https://gall.dcinside.com/board/lists/?id=furry"
    assert site_url.url_to_site_key("https://gall.dcinside.com/board/lists/?id=furry&page=2") == (
        "dcinside",
        "furry",
    )
    assert site_url.url_to_site_key(
        "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=1"
    ) == ("dcinside", "furry")
    assert site_url.normalize_site("gall.dcinside.com") == "dcinside"
    assert site_url.gdl_categories("dcinside") == ["dcinside"]


def test_resolve_cutoff_accepts_both_forms():
    assert dcinside.resolve_cutoff("2026-12-13") == datetime.datetime(2026, 12, 13)
    assert dcinside.resolve_cutoff(None, "2026,12,13,5,6,7") == datetime.datetime(
        2026, 12, 13, 5, 6, 7
    )
    assert dcinside.resolve_cutoff(None, None) is None


def test_collect_downloads_with_referer_and_writes_post_record(tmp_path, monkeypatch):
    image = b"\xff\xd8" + b"0" * 500
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1", text=LIST_PAGE)),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/x", text=VIEW_PAGE)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    lines = []
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry", "url": "https://gall.dcinside.com/board/lists/?id=furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        on_line=lines.append,
        max_pages=1,
    )
    assert result["ok"] is True
    assert result["downloaded"] == 2
    assert result["new_posts"] == 1
    files = sorted(name for name in os.listdir(tmp_path) if name.endswith((".jpg", ".png", ".gif")))
    assert len(files) == 2
    assert all(" - Shiron - dcinside - 100-" in name for name in files)
    # 확장자는 URL(viewimage.php·dccon.php)이 아니라 첨부 이름/바이트로 정한다.
    assert not any(name.endswith(".php") for name in files)
    # Referer 는 게시물 URL 이어야 한다. DC 는 없으면 200 + 0바이트로 응답한다.
    downloads = [call for call in session.calls if "download.php" in call["url"]]
    assert downloads and all("no=100" in call["headers"].get("Referer", "") for call in downloads)
    meta_dir = tmp_path / ".metadata"
    # 미디어별 JSON 은 만들지 않는다. 글 기록 1건(`posts/`)이 그 값을 대신한다.
    assert [path.name for path in meta_dir.iterdir() if path.is_file()] == []
    record = json.loads(
        (meta_dir / "posts" / "dcinside-100.json").read_text(encoding="utf-8")
    )
    assert record["id"] == "100"
    assert record["post_url"] == "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100"
    assert record["author"]["name"] == "Shiron"
    assert record["date"].startswith("2026-12-14T14:40:57")
    assert lines and not any(line.startswith("#") for line in lines)


def test_save_post_downloads_video_attachment(tmp_path):
    """동영상 첨부는 `viewmovie.php?...type=mp4` 로 내려받아 .mp4 로 저장한다.

    포스터 URL(`type=jpg`)을 그대로 받으면 썸네일 jpg 가 저장돼 재생이 안 된다 — 그래서
    확장자는 URL 이 아니라 **바이트**로 판정한다(`_sniff_extension`).
    """
    video = b"\x00\x00\x00\x20ftypisom" + b"0" * 800
    detail = {
        "title": "김코우그리는법",
        "posted": datetime.datetime(2021, 10, 7, 22, 31, 46),
        "nick": "어스름빛",
        "uid": "fer1597",
        "ip": "",
        "attachments": [
            {
                "url": "https://dcm1.dcinside.co.kr/viewmovie.php?code=0978&key=d9978d08&type=mp4",
                "name": "9978d08.mp4",
            }
        ],
        "inline": [],
    }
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
        FakeSession([("viewmovie.php", FakeResponse("https://dcm1.dcinside.co.kr/viewmovie.php", content=video))]),
        str(tmp_path),
        "furry",
        "",
        {"no": "1248005"},
        detail,
        result,
        sleep_request=(0, 0),
    )
    assert result["downloaded"] == 1, result["errors"]
    videos = [name for name in os.listdir(tmp_path) if name.endswith(".mp4")]
    assert len(videos) == 1
    assert "- dcinside - 1248005-1(" in videos[0]
    assert os.path.getsize(os.path.join(str(tmp_path), videos[0])) == len(video)
    assert post_index.parse_filename(videos[0])["post_id"] == "1248005"
    # 미디어별 JSON 은 쓰지 않는다(글 기록은 수집 경로가 따로 남긴다).
    assert not (tmp_path / ".metadata" / (videos[0] + ".json")).exists()


def test_save_post_stores_video_poster_as_thumbnail(tmp_path):
    """동영상 첨부의 포스터(첫 프레임)를 `.metadata/posters` 에 썸네일로 남긴다.

    `<video>` 는 `src` 없이 `poster` 만 주므로 갤러리 타일이 쓸 그림은 그 정지 화면뿐이다.
    포스터를 원본 폴더에 두면 첨부 하나로 세어져 뷰어에 같은 영상이 두 번 뜨므로,
    `.metadata` 안(색인·집계 제외 경로)에 둔다.
    """
    video = b"\x00\x00\x00\x20ftypisom" + b"0" * 800
    poster_bytes = b"\xff\xd8\xff\xe0" + b"1" * 900
    detail = {
        "title": "김코우그리는법",
        "posted": datetime.datetime(2021, 10, 7, 22, 31, 46),
        "nick": "어스름빛",
        "uid": "fer1597",
        "ip": "",
        "attachments": [
            {
                "url": "https://dcm1.dcinside.co.kr/viewmovie.php?code=0978&key=d9978d08&type=mp4",
                "name": "9978d08.mp4",
                "poster": "https://dcm1.dcinside.co.kr/viewmovie.php?code=0978&key=d9978d08&type=jpg",
            }
        ],
        "inline": [],
    }
    result = {
        "downloaded": 0,
        "failed": 0,
        "new_posts": 0,
        "errors": [],
        "board": "furry",
        "cancelled": False,
        "scanned": 0,
    }
    session = FakeSession(
        [
            ("type=mp4", FakeResponse("https://dcm1.dcinside.co.kr/viewmovie.php", content=video)),
            ("type=jpg", FakeResponse("https://dcm1.dcinside.co.kr/viewmovie.php", content=poster_bytes)),
        ]
    )
    dcinside._save_post(
        session,
        str(tmp_path),
        "furry",
        "",
        {"no": "1248005"},
        detail,
        result,
        sleep_request=(0, 0),
    )
    assert result["downloaded"] == 1, result["errors"]
    videos = [name for name in os.listdir(tmp_path) if name.endswith(".mp4")]
    assert len(videos) == 1
    saved = dcinside.find_poster(str(tmp_path), videos[0])
    assert saved and saved.endswith(".jpg")
    assert saved.replace("\\", "/").split("/")[-2] == "posters"
    with open(saved, "rb") as handle:
        assert handle.read() == poster_bytes
    # 포스터는 첨부가 아니다 — 폴더의 미디어 수를 늘리면 안 된다.
    assert [name for name in os.listdir(tmp_path) if utils.is_media_file(name)] == videos


def test_save_post_skips_poster_for_image_attachments(tmp_path):
    """이미지 첨부에는 포스터 요청을 보내지 않는다(요청 수가 그대로여야 한다)."""
    image = b"\xff\xd8\xff\xe0" + b"2" * 800
    detail = {
        "title": "낙서",
        "posted": datetime.datetime(2021, 2, 17),
        "nick": "어스름빛",
        "uid": "fer1597",
        "ip": "",
        "attachments": [{"url": "https://image.dcinside.com/download.php?a=1", "name": "a.jpg"}],
        "inline": [],
    }
    result = {
        "downloaded": 0,
        "failed": 0,
        "new_posts": 0,
        "errors": [],
        "board": "furry",
        "cancelled": False,
        "scanned": 0,
    }
    session = FakeSession(
        [("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image))]
    )
    dcinside._save_post(
        session,
        str(tmp_path),
        "furry",
        "",
        {"no": "891272"},
        detail,
        result,
        sleep_request=(0, 0),
    )
    assert result["downloaded"] == 1, result["errors"]
    assert len(session.calls) == 1
    assert not os.path.isdir(os.path.join(str(tmp_path), ".metadata", "posters"))


def test_sniff_extension_prefers_bytes_over_url():
    assert dcinside._sniff_extension(b"\xff\xd8\xff\xe0" + b"0" * 64) == "jpg"
    assert dcinside._sniff_extension(b"\x89PNG\r\n\x1a\n" + b"0" * 64) == "png"
    assert dcinside._sniff_extension(b"GIF89a" + b"0" * 64) == "gif"
    assert dcinside._sniff_extension(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert dcinside._sniff_extension(b"\x00\x00\x00\x18ftypmp42") == "mp4"
    assert dcinside._sniff_extension(b"<?php echo 1; ?>") == ""


def test_save_post_keeps_original_attachment_name_in_filename(tmp_path):
    image = b"\xff\xd8" + b"0" * 500
    detail = {
        "title": "팜술",
        "posted": datetime.datetime(2026, 12, 14, 14, 40, 57),
        "nick": "Shiron",
        "uid": "eevee2679",
        "ip": "",
        "attachments": [
            {
                "url": "https://image.dcinside.com/download.php?no=abc&f_no=IMG_0500.jpg",
                "name": "IMG_0500.jpg",
            }
        ],
        "inline": [],
    }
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
        FakeSession([("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image))]),
        str(tmp_path),
        "furry",
        "mgallery/",
        {"no": "100"},
        detail,
        result,
        sleep_request=(0, 0),
    )
    assert result["downloaded"] == 1
    media = [name for name in os.listdir(tmp_path) if name.endswith(".jpg")]
    assert len(media) == 1
    assert "IMG_0500" in media[0]
    # 원본 이름을 붙여도 규약 파서가 게시물 번호를 계속 읽어야 중복 판정이 산다.
    assert post_index.parse_filename(media[0])["post_id"] == "100"
    # 원본 이름은 파일명에만 남는다(미디어별 JSON 은 쓰지 않는다).
    assert not (tmp_path / ".metadata" / (media[0] + ".json")).exists()


@pytest.mark.parametrize(
    "value, expected",
    [
        ("", ""),
        ("attachment; filename=1796745782.jpg", "1796745782.jpg"),
        ('attachment; filename="IMG_0500.png"', "IMG_0500.png"),
        ("attachment; filename*=UTF-8''%ED%8C%9C%EC%88%A0.jpg", "팜술.jpg"),
        ("attachment; filename=", ""),
    ],
)
def test_content_disposition_name_parses_variants(value, expected):
    assert dcinside._content_disposition_name({"Content-Disposition": value}) == expected


def test_save_post_inline_image_uses_response_filename(tmp_path):
    # 첨부 목록(`appending_file`)이 없는 글은 페이지에 이름이 없다. DC 는 파일 응답
    # 헤더에 저장 이름을 주므로 그것으로 원본 첨부파일명을 채운다.
    image = b"\xff\xd8" + b"0" * 500
    detail = {
        "title": "겨울싫다 정말",
        "posted": datetime.datetime(2026, 12, 14, 21, 16, 43),
        "nick": "통속의뇌속의생각",
        "uid": "trash512",
        "ip": "",
        "attachments": [],
        "inline": ["https://dcimg6.dcinside.co.kr/viewimage.php?id=abc&no=def"],
    }
    result = {
        "downloaded": 0,
        "failed": 0,
        "new_posts": 0,
        "errors": [],
        "board": "furry",
        "cancelled": False,
        "scanned": 0,
    }
    session = FakeSession(
        [
            (
                "viewimage.php",
                FakeResponse(
                    "https://dcimg6.dcinside.co.kr/viewimage.php",
                    content=image,
                    headers={"Content-Disposition": "attachment; filename=1796745782.jpg"},
                ),
            )
        ]
    )
    dcinside._save_post(
        session,
        str(tmp_path),
        "furry",
        "mgallery/",
        {"no": "200"},
        detail,
        result,
        sleep_request=(0, 0),
    )
    assert result["downloaded"] == 1
    media = [name for name in os.listdir(tmp_path) if name.endswith(".jpg")]
    assert len(media) == 1
    assert "1796745782" in media[0]
    assert post_index.parse_filename(media[0])["post_id"] == "200"
    assert not (tmp_path / ".metadata" / (media[0] + ".json")).exists()


def test_save_post_prefers_page_attachment_name_over_header(tmp_path):
    image = b"\xff\xd8" + b"0" * 500
    detail = {
        "title": "낙써",
        "posted": datetime.datetime(2026, 12, 9, 4, 52, 22),
        "nick": "어스름빛",
        "uid": "fer1597",
        "ip": "",
        "attachments": [
            {
                "url": "https://image.dcinside.com/download.php?no=abc&f_no=IMG_0524.png",
                "name": "IMG_0524.png",
            }
        ],
        "inline": [],
    }
    result = {
        "downloaded": 0,
        "failed": 0,
        "new_posts": 0,
        "errors": [],
        "board": "furry",
        "cancelled": False,
        "scanned": 0,
    }
    session = FakeSession(
        [
            (
                "download.php",
                FakeResponse(
                    "https://image.dcinside.com/download.php",
                    content=image,
                    headers={"Content-Disposition": 'attachment; filename="OTHER.png"'},
                ),
            )
        ]
    )
    dcinside._save_post(
        session,
        str(tmp_path),
        "furry",
        "mgallery/",
        {"no": "201"},
        detail,
        result,
        sleep_request=(0, 0),
    )
    media = [name for name in os.listdir(tmp_path) if name.endswith(".png")]
    assert len(media) == 1
    # 페이지가 보여 준 이름이 기준이다. 헤더는 이름이 없을 때만 쓰는 보조 수단.
    assert "IMG_0524" in media[0]
    assert "OTHER" not in media[0]


def test_save_post_skips_already_saved_file(tmp_path):
    detail = {
        "title": "팜술",
        "posted": datetime.datetime(2026, 12, 14, 14, 40, 57),
        "nick": "Shiron",
        "attachments": [
            {"url": "https://image.dcinside.com/download.php?no=abc&f_no=01a2-87b6.jpg", "name": "01a2-87b6.jpg"}
        ],
        "inline": [],
    }
    name = dcinside.build_filename(
        detail["posted"], "Shiron", "100", 1, "팜술", "jpg"
    )
    (tmp_path / name).write_bytes(b"\xff\xd8" + b"0" * 500)
    result = {"downloaded": 0, "failed": 0, "new_posts": 0, "errors": [], "board": "furry", "cancelled": False, "scanned": 0}
    lines = []
    session = FakeSession([])
    cancelled = dcinside._save_post(
        session,
        str(tmp_path),
        "furry",
        "mgallery/",
        {"no": "100"},
        detail,
        result,
        sleep_request=(0, 0),
        on_line=lines.append,
    )
    assert cancelled is False
    assert result["downloaded"] == 0
    assert session.calls == []
    assert lines and lines[0].startswith("# ")


def test_collect_skips_existing_post(tmp_path, monkeypatch):
    existing = dcinside.build_filename(
        datetime.datetime(2026, 12, 14, 14, 40, 57), "Shiron", "100", 1, "팜술", "jpg"
    )
    (tmp_path / existing).write_bytes(b"\xff\xd8" + b"0" * 500)
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=LIST_PAGE)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is True
    assert result["downloaded"] == 0
    assert result["new_posts"] == 0
    assert not any("/board/view/" in call["url"] for call in session.calls)


def test_collect_rejects_empty_image_payload(tmp_path, monkeypatch):
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=LIST_PAGE)),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/x", text=VIEW_PAGE)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=b"")),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["downloaded"] == 0
    assert result["failed"] == 2
    assert result["ok"] is False
    assert not [name for name in os.listdir(tmp_path) if name.endswith((".jpg", ".png"))]
    assert any("빈 응답" in err["message"] for err in result["errors"])


def test_cutoff_stops_paging(tmp_path, monkeypatch):
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=LIST_PAGE)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        date_after="2026-12-15",
        sleep_request=(0, 0),
        max_pages=3,
    )
    assert result["scanned"] == 1
    assert result["downloaded"] == 0
    assert result["ok"] is True


def test_incremental_extra_pages_reads_config():
    # 설정이 없으면 기본값으로 본다 — 새 소스가 아무 설정 없이 만들어져도 구멍이 남지 않게.
    assert dcinside.incremental_extra_pages({}) == dcinside.DEFAULT_EXTRA_PAGES
    assert dcinside.incremental_extra_pages({"config": {}}) == dcinside.DEFAULT_EXTRA_PAGES
    assert dcinside.incremental_extra_pages({"config": {"incremental_extra_pages": "3"}}) == 3
    assert dcinside.incremental_extra_pages({"config": '{"incremental_extra_pages": 2}'}) == 2
    assert dcinside.incremental_extra_pages({"config": {"incremental_extra_pages": 0}}) == 0
    assert dcinside.incremental_extra_pages({"config": {"incremental_extra_pages": -2}}) == 0
    assert (
        dcinside.incremental_extra_pages({"config": {"incremental_extra_pages": "abc"}})
        == dcinside.DEFAULT_EXTRA_PAGES
    )
    assert (
        dcinside.incremental_extra_pages({"config": {"incremental_extra_pages": 999}})
        == dcinside.EXTRA_PAGES_MAX
    )


def test_incremental_default_extra_pages_keeps_scanning(tmp_path, monkeypatch):
    """설정이 없어도 기본값만큼은 더 본다.

    이 값이 0 이면 아무 설정 없이 만들어진 소스에 "목록에서 밀려 내려온 글" 구멍이 그대로
    남는다. 그래서 기본값을 권장값으로 둔다.
    """
    page_one = _list_page(range(2001, 2051), day="2026-12-10 10:00:00")
    page_two = _list_page(range(3001, 3051), day="2026-12-01 10:00:00")
    page_three = _list_page(range(4001, 4051), day="2026-11-20 10:00:00")
    page_four = _list_page(range(5001, 5051), day="2026-11-01 10:00:00")
    page_five = _list_page(range(6001, 6051), day="2026-10-01 10:00:00")
    session = FakeSession(
        [
            ("page=5", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=5", text=page_five)),
            ("page=4", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=4", text=page_four)),
            ("page=3", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=3", text=page_three)),
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(
        tmp_path,
        list(range(2001, 2051))
        + list(range(3001, 3051))
        + list(range(4001, 4051))
        + list(range(5001, 5051))
        + list(range(6001, 6051)),
    )

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        date_after="2026-12-15",
        sleep_request=(0, 0),
        max_pages=10,
    )
    urls = [call["url"] for call in session.calls]
    assert any("page=4" in url for url in urls)
    assert not any("page=5" in url for url in urls)
    assert result["pages"] == dcinside.DEFAULT_EXTRA_PAGES + 1
    assert result["downloaded"] == 0


def test_incremental_zero_extra_pages_stops_at_cutoff(tmp_path, monkeypatch):
    """0 을 적으면 날짜 기준을 지난 페이지에서 바로 멈춘다(끄는 값)."""
    page_one = _list_page(range(2001, 2051), day="2026-12-10 10:00:00")
    page_two = _list_page(range(3001, 3051), day="2026-12-01 10:00:00")
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(2001, 2051)) + list(range(3001, 3051)))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry", "config": {"incremental_extra_pages": 0}},
        str(tmp_path),
        date_after="2026-12-15",
        sleep_request=(0, 0),
        max_pages=5,
    )
    urls = [call["url"] for call in session.calls]
    assert not any("page=2" in url for url in urls)
    assert result["pages"] == 1


def test_incremental_extra_pages_keeps_scanning_after_cutoff(tmp_path, monkeypatch):
    """날짜 기준을 지난 페이지를 만나도 소스 설정만큼 더 본다.

    목록에서 글이 삭제되면 아래 글이 위로 밀린다. 1페이지에서 바로 멈추면 밀려 내려온
    새 글이 다음 회차의 기준 시점(마지막 성공)보다 과거가 되어 영영 빠진다.
    """
    page_one = _list_page(range(2001, 2051), day="2026-12-10 10:00:00")
    page_two = _list_page(range(3001, 3051), day="2026-12-01 10:00:00")
    page_three = _list_page(range(4001, 4051), day="2026-11-20 10:00:00")
    session = FakeSession(
        [
            ("page=3", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=3", text=page_three)),
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(
        tmp_path,
        list(range(2001, 2051)) + list(range(3001, 3051)) + list(range(4001, 4051)),
    )

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry", "config": {"incremental_extra_pages": 1}},
        str(tmp_path),
        date_after="2026-12-15",
        sleep_request=(0, 0),
        max_pages=5,
    )
    urls = [call["url"] for call in session.calls]
    assert any("page=2" in url for url in urls)
    assert not any("page=3" in url for url in urls)
    assert result["pages"] == 2
    # 지난 페이지의 글은 기준보다 과거라 받지 않는다(목록 요청만 늘어난다).
    assert result["downloaded"] == 0


def test_collect_notes_gallery_without_headwords(tmp_path, monkeypatch):
    """말머리가 없는 갤러리에 말머리 필터를 걸면 신규 0건이 "정상"처럼 보인다. 알린다."""
    page_one = _list_page(range(2001, 2051), subject="")
    session = FakeSession(
        [("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one))]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, range(2001, 2051))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry", "config": {"filter_subject": "창작"}},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["filtered"] == 50
    assert "말머리가 없습니다" in (result.get("note") or "")


def test_metadata_indexes_as_post(tmp_path):
    info = {
        "category": "dcinside",
        "id": 100,
        "title": "팜술",
        # 본문은 따로 남는다. 색인 제목은 본문이 아니라 제목이어야 한다.
        "content": "그림그려야디 - dc official App",
        "date": "2026-12-14T14:40:57",
        "user": {"name": "Shiron", "id": "eevee2679"},
        "post_url": "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
    }
    media = tmp_path / "2026-12-14 144057 - Shiron - dcinside - 100-1(팜술).jpg"
    media.write_bytes(b"\xff\xd8" + b"0" * 500)
    meta = tmp_path / ".metadata" / (media.name + ".json")
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")

    posts = post_index.iter_source_posts(
        str(tmp_path),
        {"id": 1, "site": "dcinside", "key": "furry", "name": "수인 마이너 갤러리"},
    )
    assert len(posts) == 1
    post = posts[0]
    assert post["site"] == "dcinside"
    assert post["post_id"] == "100"
    assert post["post_url"] == info["post_url"]
    assert post["posted_at"] == datetime.datetime(2026, 12, 14, 14, 40, 57)
    assert post["uploader_name"] == "Shiron"
    assert post["uploader_key"] == "eevee2679"
    assert post["origin"] == "metadata"
    assert post["title"] == "팜술"


def test_post_record_stands_in_for_media_metadata(tmp_path):
    """미디어별 JSON 이 없어도 글 기록에서 지표·주소를 얻는다.

    디시는 미디어 1건당 JSON 을 쓰지 않는다. 글 기록으로 대체하지 않으면 추천·조회·댓글
    수가 색인에서 빠져 인기 정렬이 디시만 뒤로 밀린다.
    """
    media = tmp_path / "2026-12-14 144057 - Shiron - dcinside - 100-1(팜술).jpg"
    media.write_bytes(b"\xff\xd8" + b"0" * 500)
    record = {
        "category": "dcinside",
        "board": "furry",
        "id": "100",
        "title": "팜술",
        "post_url": "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
        "author": {"name": "Shiron", "id": "eevee2679", "ip": ""},
        "date": "2026-12-14T14:40:57",
        "views": 133,
        "recommend": 7,
        "comment_total": 12,
        "body": "본문",
        "comments": [],
    }
    records = tmp_path / ".metadata" / "posts"
    records.mkdir(parents=True)
    (records / "furry-100.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )

    posts = post_index.iter_source_posts(
        str(tmp_path),
        {"id": 1, "site": "dcinside", "key": "furry", "name": "수인 마이너 갤러리"},
    )
    assert len(posts) == 1
    post = posts[0]
    assert post["origin"] == "metadata"
    assert post["post_id"] == "100"
    assert post["title"] == "팜술"
    assert post["post_url"] == record["post_url"]
    assert post["posted_at"] == datetime.datetime(2026, 12, 14, 14, 40, 57)
    assert post["uploader_name"] == "Shiron"
    assert post["uploader_key"] == "eevee2679"
    assert post["counts"]["likes"] == 7
    assert post["counts"]["views"] == 133
    assert post["counts"]["replies"] == 12
    assert post["has_engagement"] is True


def test_post_record_written_for_image_only_post(tmp_path):
    """본문·댓글이 없어도 첨부가 있으면 글 기록을 남긴다.

    미디어별 JSON 을 쓰지 않으므로, 이 파일이 없으면 그 글의 지표·주소·작성자가 남지 않는다.
    """
    detail = {
        "title": "낙낙서",
        "body": "",
        "posted": datetime.datetime(2026, 12, 16, 18, 20, 11),
        "attachments": [{"url": "https://image.dcinside.com/download.php?no=abc"}],
    }
    post = {"no": "200", "nick": "어스름빛", "uid": "fer1597", "views": 5, "recommend": 2}

    path = dcinside.write_post_file(
        str(tmp_path), "furry", "", post, detail, None, has_media=True
    )
    assert path and os.path.isfile(path)
    with open(path, encoding="utf-8") as handle:
        record = json.load(handle)
    assert record["id"] == "200"
    assert record["recommend"] == 2

    # 본문도 첨부도 없는 글은 기록하지 않는다(삭제·이동된 글).
    empty = dict(detail, attachments=[], title="")
    assert (
        dcinside.write_post_file(
            str(tmp_path), "furry", "", {"no": "201"}, empty, None, has_media=False
        )
        is None
    )


def test_list_media_events_reads_date_from_filename(tmp_path):
    """메타데이터가 없으면 파일명의 게시 시각을 쓴다(mtime 은 내려받은 시각)."""
    media = tmp_path / "2021-06-19 205931 - 어스름빛 - dcinside - 300-1(낙서).jpg"
    media.write_bytes(b"\xff\xd8")
    os.utime(media, (1700000000, 1700000000))  # 2023-11-14, 파일명과 다른 값

    assert utils.list_media_events(str(tmp_path), cluster_minutes=1) == [
        datetime.datetime(2021, 6, 19, 20, 59, 31)
    ]


def test_audit_rescue_takes_post_record_with_media(tmp_path):
    """[RESCUED] 격리는 미디어와 함께 글 기록도 옮긴다."""
    from core import post_audit

    media = tmp_path / "2026-12-14 144057 - Shiron - dcinside - 100-1(팜술).jpg"
    media.write_bytes(b"\xff\xd8" + b"0" * 500)
    record_path = dcinside.post_file_path(str(tmp_path), "furry", "100")
    os.makedirs(os.path.dirname(record_path), exist_ok=True)
    with open(record_path, "w", encoding="utf-8") as handle:
        json.dump({"id": "100", "board": "furry"}, handle)

    posts = post_index.iter_source_posts(
        str(tmp_path),
        {"id": 1, "site": "dcinside", "key": "furry", "name": "수인 마이너 갤러리"},
    )
    files = post_audit._post_files(str(tmp_path), posts, "dcinside")
    rels = [os.path.normpath(rel) for rel in files["100"]]
    assert os.path.normpath(media.name) in rels
    assert os.path.normpath(os.path.join(".metadata", "posts", "dcinside-100.json")) in rels


@pytest.mark.parametrize(
    "url", ["https://gall.dcinside.com/board/lists/?id=furry", "https://gall.dcinside.com/mgallery/board/lists/?id=furry"]
)
def test_parse_target_reads_board_from_url_or_key(url):
    assert dcinside.parse_target({"url": url})["board"] == "furry"
    assert dcinside.parse_target({"key": "furry"})["board"] == "furry"


def test_quick_download_routes_dcinside_urls_to_app_collector(tmp_path, monkeypatch):
    """`/api/quick-download` 은 디시 URL 을 gallery-dl 이 아니라 앱 수집기로 넘긴다.

    gallery-dl 의 dcinside 추출기는 게시물 하나만 처리하고 목록을 못 훑는다. 라우팅이
    gallery-dl 로 되돌아가면 갤러리 URL 단발 수집이 조용히 한 페이지에서 끝난다.
    """
    from fastapi.testclient import TestClient

    import server

    calls = {}

    def fake_collect_post(source, url, directory, **kwargs):
        calls["url"] = url
        calls["directory"] = directory
        return {
            "ok": True,
            "downloaded": 2,
            "failed": 0,
            "scanned": 1,
            "new_posts": 1,
            "errors": [],
            "board": "furry",
        }

    monkeypatch.setattr(dcinside, "collect_post", fake_collect_post)
    monkeypatch.setattr(server, "_quick_download_directory", lambda payload: str(tmp_path))
    client = TestClient(server.app, client=("127.0.0.1", 51234))
    response = client.post(
        "/api/quick-download",
        json={"url": "https://gall.dcinside.com/board/view/?id=furry&no=100"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["downloaded"] == 2
    assert body["dcinside"]["board"] == "furry"
    assert calls["url"].endswith("no=100")
    assert calls["directory"] == str(tmp_path)


def test_quick_download_gallery_url_stops_after_one_page(tmp_path, monkeypatch):
    """목록 URL 단발 수집은 1페이지에서 끊는다.

    날짜 기준이 없는 `collect` 는 기본 상한(20페이지=약 1000건)까지 훑는다. 단발
    수집에서 그게 돌면 사용자가 URL 하나 붙여넣은 대가로 갤러리 전체를 받는다.
    """
    from fastapi.testclient import TestClient

    import server

    calls = {}

    def fake_collect(source, directory, **kwargs):
        calls.update(kwargs)
        calls["directory"] = directory
        return {
            "ok": True,
            "downloaded": 3,
            "failed": 0,
            "scanned": 50,
            "new_posts": 2,
            "errors": [],
            "board": "furry",
            "max_pages": kwargs.get("max_pages"),
        }

    monkeypatch.setattr(dcinside, "collect", fake_collect)
    monkeypatch.setattr(server, "_quick_download_directory", lambda payload: str(tmp_path))
    client = TestClient(server.app, client=("127.0.0.1", 51234))
    response = client.post(
        "/api/quick-download",
        json={"url": "https://gall.dcinside.com/board/lists/?id=furry"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["downloaded"] == 3
    assert calls["max_pages"] == 1


def test_collect_reports_login_required(tmp_path, monkeypatch):
    """로그인 페이지로 리다이렉트되면 성공이 아니라 명시적 오류로 남는다."""
    session = FakeSession(
        [
            (
                "/board/lists/",
                FakeResponse("https://gall.dcinside.com/login/?r_url=%2Fboard", text="<html></html>"),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is False
    assert result["errors"][0]["code"] == "login_required"


def test_collect_reports_empty_list_instead_of_silent_success(tmp_path, monkeypatch):
    """목록이 비면 신규 0건 '성공'이 아니라 empty_list 오류여야 한다."""
    session = FakeSession(
        [
            (
                "/board/lists/",
                FakeResponse("https://gall.dcinside.com/board/lists/?id=noexist&page=1", text="<html></html>"),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "noexist"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is False
    assert result["errors"][0]["code"] == "empty_list"


def test_collect_paces_post_page_requests(tmp_path, monkeypatch):
    """새 게시물 페이지 조회도 파일 다운로드와 같은 간격을 둔다."""
    sleeps = []

    def fake_sleep(sleep_request, cancelled):
        sleeps.append(sleep_request)
        return True

    image = b"\xff\xd8" + b"0" * 500
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=LIST_PAGE)),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/x", text=VIEW_PAGE)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    monkeypatch.setattr(dcinside, "_sleep_between", fake_sleep)
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["downloaded"] == 2
    # 파일 2건 + 게시물 페이지 1건
    assert len(sleeps) == 3


# --------------------------------------------- 목록 변형(검색·갤로그) 계약
GALLOG_PAGE = """
<ul class="cont_listbox">
<li class="" data-no="2758">
  <div class="cont"><div class="gall_linkbox">
    <a class="link " href="https://gall.dcinside.com/board/view?id=programming&no=2945178" target="_blank">
      <div class="galltit"><strong>일본 살면서 히라가나</strong></div>
      <div class="nameday "><span class="gall_name"> 프로그래밍</span> <span class="date">2026.12.14</span></div>
    </a>
  </div></div>
</li>
<li class="" data-no="2751">
  <div class="cont"><div class="gall_linkbox">
    <a class="link " href="https://gall.dcinside.com/mgallery/board/view?id=mandb&amp;no=251817" target="_blank">
      <div class="galltit"><strong>라간바드</strong><span class="comment_num">[3]</span></div>
      <div class="nameday "><span class="gall_name"> 마운트<em class="icon_minor">M</em></span> <span class="date">2026.12.13</span></div>
    </a>
  </div></div>
</li>
</ul>
"""


def _list_rows(numbers, day="2026-12-14 14:40:57", subject="일반", nick="Shiron", uid="eevee2679"):
    rows = []
    for no in numbers:
        rows.append(
            """
<tr class="ub-content us-post" data-no="{no}" data-type="icon_pic">
  <td class="gall_num">{no}</td>
  <td class="gall_subject">{subject}</td>
  <td class="gall_tit ub-word"><a href="/board/view/?id=furry&no={no}"><b>글 {no}</b></a></td>
  <td class="gall_writer ub-writer" data-nick="{nick}" data-uid="{uid}" data-ip="">
  <td class="gall_date" title="{day}">26.12.14</td>
  <td class="gall_count">10</td>
  <td class="gall_recommend">1</td>
</tr>
""".format(
                no=no, day=day, subject=subject, nick=nick, uid=uid
            )
        )
    return "<table>" + "".join(rows) + "</table>"


def test_parse_target_recognises_list_variants():
    gallery = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=programming&page=3"
    )
    assert gallery["kind"] == "gallery"
    assert gallery["board"] == "programming"
    assert gallery["page_size"] == 50
    # 페이지 번호는 우리가 정한다(붙여넣은 페이지부터 시작하지 않는다).
    assert "page" not in gallery["params"]

    minor = dcinside.parse_target("https://gall.dcinside.com/mgallery/board/lists/?id=mandb")
    assert minor["prefix"] == "mgallery/"

    search = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=programming&s_type=search_subject"
        "&s_keyword=%ED%8C%8C%EC%9D%B4%EC%8D%AC"
    )
    assert search["kind"] == "search"
    assert search["params"]["s_keyword"] == "파이썬"
    assert search["page_size"] == 20

    # 옛 링크의 s_type 은 현행 이름으로 옮긴다. 그대로 두면 디시가 무시하고 갤러리
    # 전체 목록을 내려준다.
    legacy = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=programming&s_type=search_title&s_keyword=파이썬"
    )
    assert legacy["params"]["s_type"] == "search_subject"

    # 말머리·정렬처럼 목록에 붙는 조건은 종류를 바꾸지 않는다.
    head = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=programming&search_head=%EC%9D%BC%EB%B0%98"
    )
    assert head["kind"] == "gallery"
    assert head["params"]["search_head"] == "일반"

    mobile = dcinside.parse_target("https://m.dcinside.com/board/programming")
    assert mobile["board"] == "programming"

    post = dcinside.parse_target(
        "https://gall.dcinside.com/board/view/?id=programming&no=2945172"
    )
    assert post["kind"] == "post"
    assert post["no"] == "2945172"


def test_parse_target_reads_gallog_tabs():
    posting = dcinside.parse_target("https://gallog.dcinside.com/control9701")
    assert posting["kind"] == "gallog"
    assert posting["uid"] == "control9701"
    assert posting["path"] == "/posting"

    assert dcinside.parse_target("https://gallog.dcinside.com/control9701/comment")["path"] == (
        "/comment"
    )

    searched = dcinside.parse_target(
        "https://gallog.dcinside.com/control9701/posting?keyword=%EC%9D%BC%EB%B3%B8&p=4"
    )
    assert searched["params"] == {"keyword": "일본"}
    assert searched["path"] == "/posting"

    from_key = dcinside.parse_target({"key": "gallog/control9701"})
    assert from_key["kind"] == "gallog"
    assert from_key["uid"] == "control9701"


def test_target_url_rebuilds_page_and_keeps_conditions():
    search = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=programming&s_type=search_subject&s_keyword=파이썬"
    )
    url = dcinside.target_url(search, 2)
    assert url.startswith("https://gall.dcinside.com/board/lists/")
    assert "id=programming" in url
    assert "s_type=search_subject" in url
    assert "page=2" in url
    assert "%ED%8C%8C%EC%9D%B4%EC%8D%AC" in url
    assert url.count("id=programming") == 1

    gallog = dcinside.parse_target("https://gallog.dcinside.com/control9701/posting?keyword=일본")
    assert dcinside.target_url(gallog, 3) == (
        "https://gallog.dcinside.com/control9701/posting?keyword=%EC%9D%BC%EB%B3%B8&p=3"
    )

    assert dcinside.target_url(
        {"kind": "gallery", "board": "furry", "prefix": "", "params": {}}, 2
    ) == "https://gall.dcinside.com/board/lists/?id=furry&page=2"


def test_describe_command_keeps_kind_readable():
    assert dcinside.describe_command(
        {"url": "https://gall.dcinside.com/board/lists/?id=furry"}, "D:/x"
    ) == ["dcinside", "--board", "furry", "-D", "D:/x"]
    searched = dcinside.describe_command(
        {"url": "https://gall.dcinside.com/board/lists/?id=furry&s_type=search_subject&s_keyword=팜술"},
        "D:/x",
    )
    assert searched[3:5] == ["--search", "search_subject=팜술"]
    # 말머리로 좁힌 검색은 같은 검색어의 전체 검색과 다르므로 로그에 함께 적는다.
    headed = dcinside.describe_command(
        {
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry&search_head=30"
            "&s_type=search_name&s_keyword=.EC.96.B4.EC.8A.A4.EB.A6.84.EB.B9.9B"
        },
        "D:/x",
    )
    assert headed[3:5] == ["--search", "search_name=어스름빛 (말머리 30)"]
    assert dcinside.describe_command(
        {
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry&search_head=0"
            "&s_type=search_name&s_keyword=어스름빛"
        },
        "D:/x",
    )[4] == "search_name=어스름빛"
    assert dcinside.describe_command(
        {"url": "https://gallog.dcinside.com/eevee2679/posting"}, "D:/x"
    )[:3] == ["dcinside", "--gallog", "eevee2679/posting"]


def test_parse_gallog_page_reads_mixed_galleries():
    posts = dcinside.parse_gallog_page(GALLOG_PAGE)
    assert posts is not None and len(posts) == 2
    first, second = posts
    assert first["no"] == "2945178"
    assert first["board"] == "programming"
    assert first["prefix"] == ""
    assert first["title"] == "일본 살면서 히라가나"
    assert first["posted"] == datetime.datetime(2026, 12, 14)
    assert first["date_only"] is True
    assert second["board"] == "mandb"
    assert second["prefix"] == "mgallery/"
    assert second["comments"] == 3
    assert second["title"] == "라간바드"
    # 목록 컨테이너가 없으면 불러온 페이지가 갤로그 목록이 아니다.
    assert dcinside.parse_gallog_page("<html></html>") is None


def test_older_than_compares_dates_only_when_time_is_unknown():
    cutoff = datetime.datetime(2026, 12, 14, 10, 0, 0)
    assert dcinside._older_than(datetime.datetime(2026, 12, 14), cutoff, True) is False
    assert dcinside._older_than(datetime.datetime(2026, 12, 13), cutoff, True) is True
    # 시각을 알면 그대로 비교한다.
    assert dcinside._older_than(datetime.datetime(2026, 12, 14), cutoff, False) is True
    assert dcinside._older_than(None, cutoff) is False


def test_collect_search_pages_by_search_page_size(tmp_path, monkeypatch):
    """검색 목록은 20건/쪽이다. 옛 `40건 미만=마지막` 규칙이면 1페이지에서 멈춘다."""
    page_one = _list_rows(range(2001, 2021))
    page_two = _list_rows(range(3001, 3006))
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    for no in list(range(2001, 2021)) + list(range(3001, 3006)):
        name = dcinside.build_filename(None, "Shiron", str(no), 1, "글", "jpg")
        (tmp_path / name).write_bytes(b"\xff\xd8" + b"0" * 500)

    result = dcinside.collect(
        {
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/board/lists/?id=furry&s_type=search_subject&s_keyword=x",
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=3,
    )
    assert result["scanned"] == 25
    assert result["downloaded"] == 0
    assert result["kind"] == "search"
    assert result["search"] == {"type": "search_subject", "keyword": "x"}
    assert not [call for call in session.calls if "/board/view/" in call["url"]]
    urls = [call["url"] for call in session.calls]
    assert any("page=2" in url for url in urls)
    assert not any("page=3" in url for url in urls)
    assert all("s_type=search_subject" in url for url in urls)


def test_collect_search_rejects_ignored_condition(tmp_path, monkeypatch):
    """검색 조건이 무시되면 갤러리 전체가 내려온다. 그대로 받으면 검색 소스가 전체 수집이 된다."""
    session = FakeSession(
        [
            (
                "lists",
                FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=_list_rows(range(4001, 4026))),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/board/lists/?id=furry&s_type=search_subject&s_keyword=x",
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is False
    assert [err["code"] for err in result["errors"]] == ["search_ignored"]
    assert not [call for call in session.calls if "/board/view/" in call["url"]]


def test_parse_target_translates_mobile_writer_search():
    """모바일 작성자 검색은 `serval`·짧은 `s_type` 이다. 데스크톱 이름으로 옮긴다."""
    mobile = dcinside.parse_target(
        "https://m.dcinside.com/board/furry?s_type=name&serval=%EC%96%B4%EC%8A%A4%EB%A6%84%EB%B9%9B"
        "&recommend=&headid="
    )
    assert mobile["kind"] == "search"
    assert mobile["board"] == "furry"
    assert mobile["params"] == {"s_type": "search_name", "s_keyword": "어스름빛"}
    assert mobile["page_size"] == 20

    memo = dcinside.parse_target(
        "https://m.dcinside.com/board/furry?s_type=memo&serval=%EA%B7%B8%EB%A6%BC"
    )
    assert memo["params"]["s_type"] == "search_memo"

    # 검색어가 비면 검색이 아니라 목록이다.
    plain = dcinside.parse_target("https://m.dcinside.com/board/furry?s_type=name&serval=")
    assert plain["kind"] == "gallery"


def test_parse_target_decodes_dot_hex_keyword_and_keeps_head():
    """디시가 만드는 점-헥스 검색어와 말머리(`search_head`)를 그대로 살린다."""
    target = dcinside.parse_target(
        "https://gall.dcinside.com/mgallery/board/lists/?id=furry&search_head=30"
        "&s_type=search_name&s_keyword=.EC.96.B4.EC.8A.A4.EB.A6.84.EB.B9.9B"
    )
    assert target["kind"] == "search"
    assert target["board"] == "furry"
    assert target["prefix"] == "mgallery/"
    assert target["params"] == {
        "s_type": "search_name",
        "s_keyword": "어스름빛",
        "search_head": "30",
    }
    # 요청 URL 에는 글자 검색어가 퍼센트 인코딩으로 들어간다(점-헥스가 남지 않는다).
    url = dcinside.target_url(target, 2)
    assert "s_keyword=%EC%96%B4%EC%8A%A4%EB%A6%84%EB%B9%9B" in url
    assert "search_head=30" in url and "page=2" in url
    assert ".EC.96" not in url

    # 모바일 링크의 `serval` 도 점-헥스로 온다.
    mobile = dcinside.parse_target(
        "https://m.dcinside.com/board/furry?s_type=name&serval=.EC.96.B4.EC.8A.A4.EB.A6.84.EB.B9.9B"
    )
    assert mobile["params"] == {"s_type": "search_name", "s_keyword": "어스름빛"}

    # 해석할 수 없는 표기(UTF-8 이 아닌 바이트·평범한 검색어)는 손대지 않는다.
    assert dcinside._decode_dot_hex(".FF.FF") == ".FF.FF"
    assert dcinside._decode_dot_hex("어스름빛") == "어스름빛"
    assert dcinside._decode_dot_hex("") == ""
    assert dcinside.parse_target(
        "https://gall.dcinside.com/mgallery/board/lists/?id=furry&s_type=search_subject"
        "&s_keyword=팜술"
    )["params"]["s_keyword"] == "팜술"


def test_collect_search_retries_minor_gallery_path(tmp_path, monkeypatch):
    """마이너 갤러리를 `/board/...` 로 요청하면 검색이 버려진다. `/mgallery/` 로 다시 훑는다."""
    minor_rows = _list_rows(range(5001, 5021))
    session = FakeSession(
        [
            (
                "/mgallery/board/lists/",
                FakeResponse("https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1", text=minor_rows),
            ),
            (
                "board/lists/",
                FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=_list_rows(range(6001, 6051))),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    for no in range(5001, 5021):
        name = dcinside.build_filename(None, "Shiron", str(no), 1, "글", "jpg")
        (tmp_path / name).write_bytes(b"\xff\xd8" + b"0" * 500)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "url": "https://m.dcinside.com/board/furry?s_type=name&serval=%EC%96%B4%EC%8A%A4%EB%A6%84%EB%B9%9B",
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is True
    assert result["kind"] == "search"
    assert result["scanned"] == 20
    assert result["errors"] == []
    urls = [call["url"] for call in session.calls]
    assert "/mgallery/board/lists/" in urls[-1]
    # 검색 조건은 재시도에도 그대로 남는다.
    assert "s_type=search_name" in urls[-1] and "s_keyword=" in urls[-1]


def test_collect_search_reports_ignored_after_minor_retry(tmp_path, monkeypatch):
    """마이너 경로로도 검색이 무시되면(검색 미지원 갤러리) 한 번만 재시도하고 알린다."""
    full = _list_rows(range(7001, 7051))
    session = FakeSession([("board/lists/", lambda url: FakeResponse(url, text=full))])
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "url": "https://m.dcinside.com/board/furry?s_type=name&serval=x",
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is False
    assert [err["code"] for err in result["errors"]] == ["search_ignored"]
    assert len(session.calls) == 2


def test_collect_gallog_downloads_across_galleries(tmp_path, monkeypatch):
    image = b"\xff\xd8" + b"0" * 500
    session = FakeSession(
        [
            (
                "no=2945178",
                FakeResponse("https://gall.dcinside.com/board/view/?id=programming&no=2945178", text=VIEW_PAGE),
            ),
            (
                "no=251817",
                FakeResponse("https://gall.dcinside.com/mgallery/board/view/?id=mandb&no=251817", text=VIEW_PAGE),
            ),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image)),
            (
                "gallog.dcinside.com",
                FakeResponse("https://gallog.dcinside.com/control9701/posting?p=1", text=GALLOG_PAGE),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "gallog/control9701", "url": "https://gallog.dcinside.com/control9701/posting"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is True
    assert result["kind"] == "gallog"
    assert result["gallog"] == "control9701"
    assert result["downloaded"] == 4
    files = sorted(name for name in os.listdir(tmp_path) if name.endswith((".jpg", ".png", ".gif")))
    assert any(" - dcinside - 2945178-1(" in name for name in files)
    assert any(" - dcinside - 251817-1(" in name for name in files)
    # 마이너 갤러리 게시물은 `/mgallery/` 경로로 조회하고 Referer 도 그 주소다.
    mandb = [call for call in session.calls if "download.php" in call["url"] and "no=251817" in call["headers"].get("Referer", "")]
    assert mandb and "/mgallery/board/view/" in mandb[0]["headers"]["Referer"]
    metas = {}
    for meta in (tmp_path / ".metadata" / "posts").iterdir():
        info = json.loads(meta.read_text(encoding="utf-8"))
        metas[info["board"]] = info
    assert metas["programming"]["post_url"].endswith("?id=programming&no=2945178")
    assert metas["mandb"]["post_url"].endswith("?id=mandb&no=251817")
    assert "/mgallery/" in metas["mandb"]["post_url"]


def test_collect_gallog_reports_unknown_page(tmp_path, monkeypatch):
    session = FakeSession(
        [
            (
                "gallog.dcinside.com",
                FakeResponse("https://gallog.dcinside.com/eevee2679/guestbook?p=1", text="<html></html>"),
            )
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "url": "https://gallog.dcinside.com/eevee2679/guestbook"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is False
    assert [err["code"] for err in result["errors"]] == ["unsupported_page"]


def test_parse_gallog_page_distinguishes_empty_gallog_from_other_pages():
    """공개 글이 0건인 갤로그도 정상 사용자다. 빈 목록과 남의 페이지를 구분한다."""
    shell = (
        '<div class="gallog_wrap width1160 posting">'
        '<ul class="gallog_menu"><li><a href="/x">게시물</a></li></ul></div>'
    )
    assert dcinside.parse_gallog_page(shell) == []
    assert dcinside.parse_gallog_page("<html></html>") is None


def test_collect_gallog_reports_no_public_posts(tmp_path, monkeypatch):
    """빈 갤로그는 오류가 아니라 신규 0건이다. 예전에는 `unsupported_page` 오류였다."""
    session = FakeSession(
        [
            (
                "gallog.dcinside.com",
                FakeResponse(
                    "https://gallog.dcinside.com/eevee2679/posting?p=1",
                    text='<div class="gallog_wrap width1160 posting"></div>',
                ),
            )
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "url": "https://gallog.dcinside.com/eevee2679/posting"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=2,
    )
    assert result["ok"] is True
    assert result["errors"] == []
    assert result["downloaded"] == 0
    assert "공개된 게시물이 없습니다" in result["note"]
    # 빈 목록은 마지막 페이지다. 다음 쪽을 요청하지 않는다.
    assert len(session.calls) == 1


def test_parse_target_fills_missing_search_type():
    """검색어만 있거나 모르는 `s_type` 이면 디시가 검색을 무시한다. 유효한 값으로 보낸다."""
    keyword_only = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=furry&s_keyword=%ED%8C%9C%EC%88%A0"
    )
    assert keyword_only["kind"] == "search"
    assert keyword_only["params"]["s_type"] == "search_subject"

    unknown = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=furry&s_type=search_all&s_keyword=x"
    )
    assert unknown["params"]["s_type"] == "search_subject"

    # 현행 값은 그대로 둔다.
    kept = dcinside.parse_target(
        "https://gall.dcinside.com/board/lists/?id=furry&s_type=search_memo&s_keyword=x"
    )
    assert kept["params"]["s_type"] == "search_memo"


def test_collect_gallog_search_reads_service_code(tmp_path, monkeypatch):
    """갤로그 검색은 숨은 `service_code` 없이는 빈 목록이 온다. 목록에서 읽어 붙인다."""
    token_page = '<input type="hidden" name="service_code" value="21ac6e96ad15">' + GALLOG_PAGE
    session = FakeSession(
        [
            (
                "keyword=",
                lambda url: FakeResponse(url, text=GALLOG_PAGE)
                if "service_code=21ac6e96ad15" in url
                else FakeResponse(url, text='<div class="gallog_wrap"></div>'),
            ),
            ("gallog.dcinside.com", FakeResponse("https://gallog.dcinside.com/control9701/posting?p=1", text=token_page)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    for no in ("2945178", "251817"):
        name = dcinside.build_filename(None, "Shiron", no, 1, "글", "jpg")
        (tmp_path / name).write_bytes(b"\xff\xd8" + b"0" * 500)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "url": "https://gallog.dcinside.com/control9701/posting?keyword=%EC%9D%BC%EB%B3%B8",
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is True
    assert result["scanned"] == 2
    assert result["downloaded"] == 0
    searched = [call["url"] for call in session.calls if "keyword=" in call["url"]]
    assert searched
    assert all("service_code=21ac6e96ad15" in url for url in searched)


def test_collect_gallog_search_without_token_reports_error(tmp_path, monkeypatch):
    """토큰을 못 얻으면 조용히 0건으로 끝내지 않고 오류로 알린다."""
    session = FakeSession(
        [("gallog.dcinside.com", FakeResponse("https://gallog.dcinside.com/control9701/posting?p=1", text="<html></html>"))]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "url": "https://gallog.dcinside.com/control9701/posting?keyword=%EC%9D%BC%EB%B3%B8",
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["ok"] is False
    assert [err["code"] for err in result["errors"]] == ["search_token"]


def test_site_url_maps_gallog_and_search():
    from core import site_url

    assert site_url.url_to_site_key("https://gallog.dcinside.com/control9701/posting") == (
        "dcinside",
        "gallog/control9701",
    )
    assert site_url.make_url("dcinside", "gallog/control9701") == (
        "https://gallog.dcinside.com/control9701/posting"
    )
    assert site_url.url_to_site_key("https://m.dcinside.com/board/programming") == (
        "dcinside",
        "programming",
    )
    assert site_url.url_to_site_key(
        "https://gall.dcinside.com/board/lists/?id=furry&s_type=search_subject&s_keyword=x"
    ) == ("dcinside", "furry")


def test_quick_download_gallog_url_uses_list_collector(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import server

    calls = {}

    def fake_collect(source, directory, **kwargs):
        calls.update(kwargs)
        calls["directory"] = directory
        return {
            "ok": True,
            "downloaded": 1,
            "failed": 0,
            "scanned": 20,
            "new_posts": 1,
            "errors": [],
            "kind": "gallog",
            "gallog": "control9701",
        }

    monkeypatch.setattr(dcinside, "collect", fake_collect)
    monkeypatch.setattr(server, "_quick_download_directory", lambda payload: str(tmp_path))
    client = TestClient(server.app, client=("127.0.0.1", 51234))
    response = client.post(
        "/api/quick-download",
        json={"url": "https://gallog.dcinside.com/control9701/posting"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["dcinside"]["gallog"] == "control9701"
    assert calls["max_pages"] == 1



def _notice_row(no, day):
    """목록 맨 위에 붙는 공지 행. `data-type="icon_notice"` 이고 날짜가 몇 년 전이다."""
    return """
<tr class="ub-content us-post" data-no="{no}" data-type="icon_notice">
  <td class="gall_num">{no}</td>
  <td class="gall_subject">공지</td>
  <td class="gall_tit ub-word"><a href="/board/view/?id=furry&no={no}"><b>공지 {no}</b></a></td>
  <td class="gall_writer ub-writer" data-nick="운영자" data-uid="admin" data-ip="">
  <td class="gall_date" title="{day}">19.09.22</td>
  <td class="gall_count">10</td>
  <td class="gall_recommend">1</td>
</tr>
""".format(no=no, day=day)


def _list_page(numbers, day="2026-12-14 14:40:57", notices=(), **row_options):
    """게시물 행 + 공지 행이 섞인 목록 페이지."""
    page = _list_rows(numbers, day, **row_options)
    for no, notice_day in notices:
        page = page.replace("<table>", "<table>" + _notice_row(no, notice_day), 1)
    return page


def _seed_files(directory, numbers, day=None):
    """이미 받은 글처럼 보이게 파일을 만든다(다운로드 없이 페이지 순회만 검증)."""
    for no in numbers:
        name = dcinside.build_filename(day, "Shiron", str(no), 1, "글", "jpg")
        (directory / name).write_bytes(b"\xff\xd8" + b"0" * 500)


def test_collect_walks_past_six_pages_until_cutoff(tmp_path, monkeypatch):
    """날짜 기준을 지날 때까지 계속 훑는다. 옛 6페이지 상한이면 7페이지부터를 놓친다."""
    newest = datetime.datetime(2026, 12, 14, 12, 0, 0)
    pages = {}
    for page in range(1, 9):
        start = 10000 - (page - 1) * 50
        numbers = list(range(start, start - 50, -1))
        pages[page] = (numbers, newest - datetime.timedelta(days=page - 1))
    routes = []
    for page, (numbers, day) in pages.items():
        routes.append(
            (
                "page=%d" % page,
                FakeResponse(
                    "https://gall.dcinside.com/board/lists/?id=furry&page=%d" % page,
                    text=_list_rows(numbers, day=day.strftime("%Y-%m-%d %H:%M:%S")),
                ),
            )
        )
    session = FakeSession(routes)
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, [no for numbers, _day in pages.values() for no in numbers])

    result = dcinside.collect(
        # 추가 확인 페이지는 끈다. 이 테스트는 날짜 기준에서 멈추는지만 본다.
        {"site": "dcinside", "key": "furry", "config": {"incremental_extra_pages": 0}},
        str(tmp_path),
        # 7페이지 날짜를 기준으로 둔다. 8페이지는 그보다 오래되어 거기서 멈춘다.
        date_after=(newest - datetime.timedelta(days=6)).strftime("%Y-%m-%d"),
        sleep_request=(0, 0),
    )
    urls = [call["url"] for call in session.calls]
    assert [page for page in range(1, 9) if any("page=%d" % page in url for url in urls)] == list(
        range(1, 9)
    )
    assert not any("page=9" in url for url in urls)
    assert result["scanned"] == 400
    assert result["downloaded"] == 0
    assert result["max_pages"] == dcinside.RUNAWAY_MAX_PAGES


def test_collect_notice_rows_do_not_stop_paging(tmp_path, monkeypatch):
    """공지는 몇 년 전 날짜다. 그것 때문에 1페이지에서 멈추면 과거 글을 영영 못 받는다."""
    page_one = _list_page(
        range(2001, 2050),
        notices=(("320296", "2019-09-22 13:08:24"),),
    )
    page_two = _list_page(range(3001, 3006), day="2026-12-01 10:00:00")
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(2001, 2050)) + list(range(3001, 3006)))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        date_after="2026-12-13",
        sleep_request=(0, 0),
    )
    urls = [call["url"] for call in session.calls]
    assert any("page=2" in url for url in urls)
    # 공지는 수집 대상이 아니다(게시물 조회 자체를 하지 않는다).
    assert not any("no=320296" in url for url in urls)
    assert result["scanned"] == 54


def test_collect_full_run_skips_notices_and_ends_on_last_page(tmp_path, monkeypatch):
    """전체 수집(상한 없음)은 공지를 내려받지 않고 목록 끝에서 멈춘다."""
    page_one = _list_page(
        range(4001, 4050),
        notices=(("320296", "2019-09-22 13:08:24"), ("2064307", "2023-12-17 01:19:29")),
    )
    page_two = _list_page(range(5001, 5006), day="2026-11-30 09:00:00")
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(4001, 4050)) + list(range(5001, 5006)))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
    )
    urls = [call["url"] for call in session.calls]
    assert any("page=2" in url for url in urls)
    assert not any("no=320296" in url or "no=2064307" in url for url in urls)
    assert result["scanned"] == 54
    assert result["max_pages"] == dcinside.RUNAWAY_MAX_PAGES
    assert "폭주 방지선" not in (result.get("note") or "")


def test_collect_stops_when_the_same_page_repeats(tmp_path, monkeypatch):
    """검색은 페이지 파라미터를 무시하고 같은 결과를 다시 준다. 상한이 없어도 순회는 멈춘다."""
    same = _list_rows(range(2001, 2021))
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=same)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=same)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, range(2001, 2021))

    result = dcinside.collect(
        {
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/board/lists/?id=furry&s_type=search_subject&s_keyword=x",
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
    )
    list_calls = [call["url"] for call in session.calls if "lists" in call["url"]]
    assert len(list_calls) == 2
    assert result["scanned"] == 20
    assert "반복" in (result["note"] or "")


def test_page_cap_is_only_a_runaway_guard(tmp_path, monkeypatch):
    """날짜 기준 유무와 관계없이 범위 상한은 없다. 남는 것은 폭주 방지선뿐이다."""
    page = _list_page(range(6001, 6002))
    session = FakeSession([("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page))])
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, [6001])

    with_cutoff = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), date_after="2026-12-01", sleep_request=(0, 0)
    )
    without_cutoff = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0)
    )
    assert with_cutoff["max_pages"] == dcinside.RUNAWAY_MAX_PAGES
    assert without_cutoff["max_pages"] == dcinside.RUNAWAY_MAX_PAGES
    assert dcinside.RUNAWAY_MAX_PAGES >= 200_000


def test_post_selected_matches_subject_and_author():
    """목록 역스캔의 로컬 필터: 말머리와 작성자를 함께 본다."""
    filters = dcinside.collection_filters(
        {
            "config": {"filter_subject": "창작", "filter_author": "fer1597"},
        }
    )
    assert filters["subject"] == ["창작"]
    assert filters["author"] == ["fer1597"]
    # 고정 아이디가 없어도 닉네임·IP 로 같은 작성자를 찾는다.
    assert dcinside.post_selected({"subject": "창작", "uid": "fer1597"}, filters)
    by_nick = dcinside.collection_filters({"config": {"filter_author": "어스름빛"}})
    assert dcinside.post_selected({"subject": "일반", "nick": "어스름빛"}, by_nick)
    by_ip = dcinside.collection_filters({"config": {"filter_author": "118.235"}})
    assert dcinside.post_selected({"subject": "일반", "nick": "ㅇㅇ", "ip": "118.235"}, by_ip)
    # 말머리가 다르거나 다른 작성자면 걸러진다.
    assert not dcinside.post_selected({"subject": "일반", "uid": "fer1597"}, filters)
    assert not dcinside.post_selected({"subject": "창작", "uid": "someone"}, filters)
    # 필터가 없으면 전부 통과.
    assert dcinside.post_selected({"subject": "일반"}, dcinside.collection_filters({}))


def test_post_selected_applies_per_subject_recommend_floor():
    """말머리를 넓히면 그 말머리에만 추천 하한을 건다.

    그림글은 `창작` 에만 있지 않아(일반·대회에도 있다) 말머리를 넓혀야 하는데, 그대로
    넓히면 잡담 3만 건이 딸려 온다. `일반(추천>9)` 는 "일반은 추천 10 이상만" 이다.
    """
    filters = dcinside.collection_filters(
        {
            "config": {
                "filter_subject": "창작, 일반",
                "filter_author": "어스름빛",
                "filter_subject_recommend": {"일반": 10},
            }
        }
    )
    assert filters["subject"] == ["창작", "일반"]
    assert filters["subject_recommend"] == {"일반": 10}
    # 창작은 문턱 없이 전부.
    assert dcinside.post_selected({"subject": "창작", "nick": "어스름빛", "recommend": 0}, filters)
    # 일반은 추천 10 부터.
    assert not dcinside.post_selected({"subject": "일반", "nick": "어스름빛", "recommend": 9}, filters)
    assert dcinside.post_selected({"subject": "일반", "nick": "어스름빛", "recommend": 10}, filters)
    # 목록이 추천 수를 안 줬으면 문턱을 넘었다고 보지 않는다.
    assert not dcinside.post_selected({"subject": "일반", "nick": "어스름빛"}, filters)
    # 하한이 걸리지 않은 말머리(다른 값)는 그대로 통과한다.
    loose = dcinside.collection_filters(
        {"config": {"filter_subject": "창작", "filter_subject_recommend": {"일반": 10}}}
    )
    assert dcinside.post_selected({"subject": "창작", "recommend": 0}, loose)


def test_post_selected_treats_empty_subject_as_none():
    """말머리가 없는 갤러리는 목록 행의 말머리가 빈다. `없음` 으로 그 글만 고른다."""
    filters = dcinside.collection_filters({"config": {"filter_subject": "없음"}})
    assert filters["subject"] == [dcinside.SUBJECT_NONE]
    assert dcinside.post_selected({"subject": "", "recommend": 0}, filters)
    assert not dcinside.post_selected({"subject": "일반", "recommend": 99}, filters)
    # 목록 행이 말머리 칸을 아예 주지 않아도 같다.
    assert dcinside.post_selected({"recommend": 0}, filters)
    # 같은 뜻의 다른 표기도 받는다.
    assert dcinside.collection_filters({"config": {"filter_subject": "none"}})["subject"] == ["없음"]
    assert dcinside.collection_filters({"config": {"filter_subject": "-"}})["subject"] == ["없음"]


def test_post_selected_mixes_none_with_headwords_and_floor():
    """말머리 없음은 다른 말머리와 함께 쓸 수 있고, 하한도 따로 걸린다."""
    filters = dcinside.collection_filters(
        {
            "config": {
                "filter_subject": "창작, 없음",
                "filter_subject_recommend": {"없음": 5},
            }
        }
    )
    assert filters["subject"] == ["창작", "없음"]
    assert filters["subject_recommend"] == {"없음": 5}
    # 창작은 문턱 없이 전부.
    assert dcinside.post_selected({"subject": "창작", "recommend": 0}, filters)
    # 말머리 없는 글은 추천 5 부터.
    assert not dcinside.post_selected({"subject": "", "recommend": 4}, filters)
    assert dcinside.post_selected({"subject": "", "recommend": 5}, filters)
    # 목록에 없는 말머리는 그대로 걸러진다.
    assert not dcinside.post_selected({"subject": "일반", "recommend": 50}, filters)


def test_key_spec_round_trips_subject_recommend_floor():
    """`말머리:일반(추천>9)` 가 config 로 풀리고 같은 문장으로 다시 그려진다."""
    spec = dcinside.parse_key_spec("gallery(minor):furry, 말머리:창작+일반(추천>9)")
    assert spec["filters"]["subject"] == ["창작", "일반"]
    assert spec["filters"]["subject_recommend"] == {"일반": 10}
    assert spec["text"] == "gallery(minor):furry, 말머리:창작+일반(추천>9)"

    expanded = dcinside.expand_key_spec({"key": spec["text"]})["config"]
    assert expanded["filter_subject"] == "창작, 일반"
    assert expanded["filter_subject_recommend"] == {"일반": 10}

    # 하한을 적지 않은 스펙은 예전 하한을 지운다(문턱이 조용히 남으면 안 된다).
    cleared = dcinside.expand_key_spec(
        {"key": "gallery(minor):furry, 말머리:창작", "config": {"filter_subject_recommend": {"일반": 30}}}
    )["config"]
    assert cleared["filter_subject_recommend"] == {}
    # `>=` 표기도 같은 뜻이다.
    assert dcinside.parse_key_spec("gallery(minor):furry, 말머리:일반(추천>=10)")["filters"][
        "subject_recommend"
    ] == {"일반": 10}



def test_key_spec_round_trips_comment_exclude():
    """`댓글제외:댓글돌이` 가 config 로 풀리고 같은 문장으로 다시 그려진다."""
    text = "gallery(minor):furry, 말머리:창작, 작성자:어스름빛+fer1597, 댓글제외:댓글돌이"
    spec = dcinside.parse_key_spec(text)
    assert spec["filters"]["comment_exclude"] == ["댓글돌이"]
    assert spec["text"] == text

    payload = dcinside.expand_key_spec({"key": text})
    assert payload["config"]["filter_comment_exclude"] == "댓글돌이"
    # 저장된 config 에서도 같은 줄이 나온다(사본이 아니라 매번 계산).
    assert dcinside.key_spec(
        {
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "key": "furry",
            "config": {
                "filter_subject": "창작",
                "filter_author": "어스름빛, fer1597",
                "filter_comment_exclude": "댓글돌이",
            },
        }
    ) == text

    # 스펙에 적지 않았다고 이미 걸어 둔 배제를 풀지 않는다. 푸는 자리는 설정 화면이다.
    kept = dcinside.expand_key_spec(
        {"key": "gallery(minor):furry", "config": {"filter_comment_exclude": "댓글돌이"}}
    )["config"]
    assert kept["filter_comment_exclude"] == "댓글돌이"


def test_collect_filters_rows_but_walks_to_the_last_page(tmp_path, monkeypatch):
    """갤러리 목록을 끝까지 훑되 필터에 맞는 글만 받는다.

    검색으로는 닿지 않는 과거 글을 목록 역스캔으로 찾는 경로다. 필터에 걸린 행이
    있어도 페이지 진행은 멈추지 않아야 한다.
    """
    page_one = _list_page(range(7002, 7051))  # 일반 / 다른 작성자
    page_one = page_one.replace(
        "<table>",
        "<table>"
        + _list_rows([7001], subject="창작", nick="어스름빛", uid="fer1597").replace(
            "<table>", ""
        ).replace("</table>", ""),
        1,
    )
    page_two = _list_page(range(8001, 8050), day="2026-12-01 10:00:00")
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
            ("no=7001", FakeResponse("https://gall.dcinside.com/mgallery/board/view/?id=furry&no=7001", text=VIEW_PAGE)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=b"\xff\xd8" + b"0" * 500)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "config": {"filter_subject": "창작", "filter_author": "어스름빛"},
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
    )
    urls = [call["url"] for call in session.calls]
    assert any("page=2" in url for url in urls)
    view_calls = [url for url in urls if "/board/view/" in url]
    assert view_calls and all("no=7001" in url for url in view_calls)
    assert result["filtered"] == 98
    assert result["pages"] == 2
    assert result["new_posts"] == 1


def test_collect_paces_list_pages(tmp_path, monkeypatch):
    """목록 페이지 요청 사이에도 학습된 간격을 둔다(수천 장을 연속으로 두드리지 않게)."""
    waited = []

    def fake_sleep(sleep_request, cancelled):
        waited.append(tuple(sleep_request or ()))
        return True

    page_one = _list_page(range(9001, 9051))
    page_two = _list_page(range(9101, 9150), day="2026-12-01 10:00:00")
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    monkeypatch.setattr(dcinside, "_sleep_between", fake_sleep)
    _seed_files(tmp_path, list(range(9001, 9051)) + list(range(9101, 9150)))

    dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(1.5, 2.5),
        max_pages=0,
    )
    # 페이지 사이(그리고 페이지 안) 간격은 넘겨받은 학습 밴드를 그대로 쓴다.
    assert waited and set(waited) == {(1.5, 2.5)}


def test_describe_command_shows_local_filters():
    command = dcinside.describe_command(
        {
            "site": "dcinside",
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "config": {"filter_subject": "창작", "filter_author": "어스름빛"},
        },
        "D:/x",
    )
    assert "--filter" in command
    assert "말머리=창작" in " ".join(command)
    assert "작성자=어스름빛" in " ".join(command)


def test_describe_command_shows_the_subject_recommend_floor():
    """말머리에 추천 하한이 걸려 있으면 시작 로그에도 적는다.

    로그가 "창작,일반 전부"로 읽히면, 같은 페이지에서 글이 덜 잡히는 이유를 알 수 없다.
    """
    command = dcinside.describe_command(
        {
            "site": "dcinside",
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "config": {
                "filter_subject": "창작, 일반",
                "filter_subject_recommend": {"일반": 10},
                "filter_author": "어스름빛",
            },
        },
        "D:/x",
    )
    joined = " ".join(command)
    assert "말머리=창작,일반(추천>9)" in joined or "말머리=창작, 일반(추천>9)" in joined

def test_parse_day_reads_gallery_list_formats():
    """목록 날짜 칸은 `26/12/14`·`13:22` 꼴이다. 못 읽으면 증분 컷오프가 안 걸린다."""
    assert dcinside._parse_day("26/12/14") == datetime.datetime(2026, 12, 14)
    assert dcinside._parse_day("26/12/14 13:22:31") == datetime.datetime(2026, 12, 14, 13, 22, 31)
    clock = dcinside._parse_day("13:22")
    today = datetime.datetime.now()
    assert (clock.year, clock.month, clock.day) == (today.year, today.month, today.day)
    assert (clock.hour, clock.minute) == (13, 22)
    yearless = dcinside._parse_day("12.14")
    assert (yearless.year, yearless.month, yearless.day) == (today.year, 12, 14)


def test_collect_stops_at_cutoff_with_list_date_format(tmp_path, monkeypatch):
    """목록 날짜가 `26/12/14` 형식이어도 컷오프가 걸려야 한다(`title` 없는 스킨 대비)."""
    page_one = _list_rows(range(7001, 7051), day="26/12/14 08:00:00")
    page_two = _list_rows(range(8001, 8051), day="26/11/20 08:00:00")
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(7001, 7051)) + list(range(8001, 8051)))

    result = dcinside.collect(
        # 추가 확인 페이지는 끈다. 이 테스트는 목록 날짜 형식이 컷오프에 걸리는지만 본다.
        {"site": "dcinside", "key": "furry", "config": {"incremental_extra_pages": 0}},
        str(tmp_path),
        date_after="2026-12-01",
        sleep_request=(0, 0),
    )
    list_calls = [call["url"] for call in session.calls if "lists" in call["url"]]
    assert len(list_calls) == 2
    assert result["scanned"] == 100


def test_collect_retries_list_page_when_server_is_busy(tmp_path, monkeypatch):
    """과거 페이지를 훑는 중 429·5xx 는 다시 시도한다. 한 번 받고 포기하면 빈 목록과 같아진다."""
    monkeypatch.setattr(dcinside.time, "sleep", lambda *_args, **_kwargs: None)
    page = _list_rows(range(9001, 9006))
    busy = FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", status=429)
    ok = FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page)
    answers = [busy, ok]

    class BusySession(FakeSession):
        def get(self, url, headers=None, timeout=None, **kwargs):
            self.calls.append({"url": url, "headers": headers or {}})
            return answers.pop(0) if answers else ok

    session = BusySession([])
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, range(9001, 9006))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert len(session.calls) == 2
    assert result["scanned"] == 5
    assert not result["errors"]


def test_collect_reports_blocking_page(tmp_path, monkeypatch):
    """200 + 차단 안내는 목록이 빈 것이 아니다. 신규 0건으로 조용히 넘기면 안 된다."""
    session = FakeSession(
        [
            (
                "lists",
                FakeResponse(
                    "https://gall.dcinside.com/board/lists/?id=furry&page=1",
                    text="<html><body>비정상적인 접근이 감지되었습니다.</body></html>",
                ),
            )
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0)
    )
    assert [error["code"] for error in result["errors"]] == ["blocked"]
    assert "비정상적인 접근" in result["errors"][0]["message"]


def test_collect_stops_when_pages_alternate(tmp_path, monkeypatch):
    """A·B·A 로 번갈아 오는 목록도 상한까지 헛돌지 않고 멈춘다."""
    first = _list_rows(range(1001, 1051))
    second = _list_rows(range(2001, 2051))
    session = FakeSession(
        [
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=second)),
            ("page=3", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=3", text=first)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=first)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(1001, 1051)) + list(range(2001, 2051)))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0), max_pages=0
    )
    list_calls = [call["url"] for call in session.calls if "lists" in call["url"]]
    assert len(list_calls) == 3
    assert "반복" in (result["note"] or "")


def test_collect_stops_after_repeated_post_failures(tmp_path, monkeypatch):
    """차단이 시작되면 남은 글을 모두 실패로 채우지 않고 5건에서 멈춘다."""
    page = _list_rows(range(1101, 1151))
    session = FakeSession(
        [
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0), max_pages=0
    )
    view_calls = [call["url"] for call in session.calls if "view" in call["url"]]
    assert len(view_calls) == dcinside.MAX_CONSECUTIVE_FAILURES
    assert result["errors"][-1]["code"] == "repeated_failure"
    assert result["failed"] == dcinside.MAX_CONSECUTIVE_FAILURES
    assert result["scanned"] == dcinside.MAX_CONSECUTIVE_FAILURES


def test_collect_treats_empty_200_as_throttling(tmp_path, monkeypatch):
    """디시는 요청이 몰리면 200 + 0바이트로 답한다. 목록 끝으로 오인해 조용히 끝내면 안 된다."""
    monkeypatch.setattr(dcinside.time, "sleep", lambda *_args, **_kwargs: None)
    session = FakeSession(
        [
            (
                "lists",
                FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=""),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"}, str(tmp_path), sleep_request=(0, 0), max_pages=1
    )
    # 재시도(기본 2회)까지 모두 빈 응답이면 사유를 남긴다.
    assert len(session.calls) == 3
    assert result["errors"][0]["code"] == "network"
    assert "빈 응답" in result["errors"][0]["message"]


def test_collect_resumes_from_cursor_after_head_pages(tmp_path, monkeypatch):
    """이어받은 역스캔은 1페이지(새 글)를 먼저 보고 깊은 페이지로 건너뛴다."""
    page_one = _list_page(range(11001, 11051))
    page_two = _list_page(range(11101, 11151), day="2026-12-13 10:00:00")
    deep = _list_page(range(21001, 21051), day="2024-05-01 10:00:00")
    session = FakeSession(
        [
            ("page=101", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=101", text=deep)),
            ("page=2", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=2", text=page_two)),
            ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=page_one)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(11001, 11051)) + list(range(11101, 11151)) + list(range(21001, 21051)))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
        resume_page=101,
    )
    urls = [call["url"] for call in session.calls]
    pages = [int(url.split("page=")[1].split("&")[0]) for url in urls if "page=" in url]
    assert pages[:3] == [1, 2, 101]
    assert 3 not in pages
    # 예산 없이 끝까지 가지 않고, 깊은 페이지가 마지막(49건)이라 거기서 멈춘다.
    assert result["reached_end"] is True
    assert result["next_page"] == 0


def test_collect_page_budget_reports_next_page(tmp_path, monkeypatch):
    """한 실행이 훑을 페이지 수를 정하면 그만큼만 내려가고 다음 페이지를 알려준다."""
    routes = []
    for page in range(1, 6):
        numbers = range(12000 - (page - 1) * 50, 12000 - (page - 1) * 50 - 50, -1)
        routes.append(
            (
                "page=%d" % page,
                FakeResponse(
                    "https://gall.dcinside.com/board/lists/?id=furry&page=%d" % page,
                    text=_list_rows(numbers),
                ),
            )
        )
    routes.append(
        ("lists", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=_list_rows(range(12000, 11950, -1))))
    )
    session = FakeSession(routes)
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(11801, 12001)))

    result = dcinside.collect(
        {"site": "dcinside", "key": "furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
        page_budget=2,
    )
    assert result["pages"] == 2
    assert result["budget_exhausted"] is True
    assert result["next_page"] == 3
    assert result["reached_end"] is False
    assert "이어집니다" in (result["note"] or "")


def _search_source(config=None):
    """말머리로 좁힌 검색 소스(275의 실제 형태)."""
    return {
        "site": "dcinside",
        "url": (
            "https://gall.dcinside.com/mgallery/board/lists/?id=furry"
            "&search_head=30&s_type=search_name&s_keyword=x"
        ),
        "config": config if config is not None else {
            "filter_author": "어스름빛",
            "filter_subject": "창작",
        },
    }


def test_walk_target_drops_search_conditions():
    target = dcinside.parse_target(_search_source())
    walk = dcinside.walk_target(target)
    assert walk["kind"] == "gallery"
    assert walk["board"] == "furry"
    assert walk["params"] == {}
    assert walk["page_size"] == 50
    # 갤로그는 목록 역스캔 대상이 아니다.
    gallog = dcinside.parse_target("https://gallog.dcinside.com/fer1597/posting")
    assert dcinside.walk_target(gallog) is None


def test_deep_scan_walks_gallery_list_instead_of_search(tmp_path, monkeypatch):
    """말머리 검색은 페이지 파라미터가 무시되어 1페이지에서 끝난다. 전체 수집은 검색이
    아니라 갤러리 목록을 훑어야 과거 글에 닿는다."""
    routes = []
    for page in range(1, 3):
        start = 12000 - (page - 1) * 50
        routes.append(
            (
                "page=%d" % page,
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=%d" % page,
                    text=_list_rows(range(start, start - 50, -1)),
                ),
            )
        )
    routes.append(
        (
            "lists",
            FakeResponse(
                "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                text=_list_rows(range(12000, 11950, -1)),
            ),
        )
    )
    session = FakeSession(routes)
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(11901, 12001)))

    result = dcinside.collect(
        _search_source(),
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
        resume_page=1,
        page_budget=2,
    )
    urls = [call["url"] for call in session.calls]
    assert all("s_keyword" not in url for url in urls)
    assert all("search_head" not in url for url in urls)
    assert all("/mgallery/board/lists/" in url for url in urls)
    assert result["walk"] is True
    assert result["kind"] == "gallery"
    assert result["pages"] == 2
    assert result["filtered"] == 100
    assert result["next_page"] == 3
    assert result["reached_end"] is False


def test_deep_scan_ignores_short_page_as_the_end(tmp_path, monkeypatch):
    """공지·광고가 빠진 갤러리 페이지는 44~50행이다. 행 수로 끝을 판정하면 1페이지에서
    멈추므로, 역스캔은 빈 목록·반복 페이지로만 끝난다."""
    page_one = _list_rows(range(12000, 11954, -1))  # 46행
    page_two = _list_rows(range(11950, 11900, -1))
    session = FakeSession(
        [
            (
                "page=2",
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=2",
                    text=page_two,
                ),
            ),
            (
                "lists",
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                    text=page_one,
                ),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(11901, 12001)))

    result = dcinside.collect(
        _search_source(),
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
        resume_page=1,
        page_budget=2,
    )
    assert result["pages"] == 2
    assert result["reached_end"] is False
    assert result["next_page"] == 3


def test_list_end_is_read_from_the_page_clamp(tmp_path, monkeypatch):
    """디시는 범위를 넘는 페이지를 빈 목록이 아니라 마지막 페이지로 되돌려 준다. 되돌려
    받은 번호가 요청보다 작으면 그 쪽이 목록의 끝이다(마지막 쪽을 다시 훑지 않는다)."""
    session = FakeSession(
        [
            (
                # 2쪽을 요청했는데 1쪽이 돌아왔다 = 요청이 범위를 넘었다.
                "page=2",
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                    text=_list_rows(range(12000, 11950, -1)),
                ),
            ),
            (
                "lists",
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                    text=_list_rows(range(12000, 11950, -1)),
                ),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(11951, 12001)))

    result = dcinside.collect(
        _search_source(),
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
        resume_page=1,
        page_budget=900,
    )
    assert result["pages"] == 1
    assert result["reached_end"] is True
    assert result["next_page"] == 0
    assert "마지막 페이지" in (result["note"] or "")


def test_empty_deep_page_is_not_the_end_of_the_walk(tmp_path, monkeypatch):
    """깊은 페이지가 목록 표식 없이 비어 오는 것은 끝이 아니라 일시 차단이다. 끝으로
    처리하면 실행기가 `__scan_done` 을 세워 아카이브가 중간에서 굳는다."""
    session = FakeSession(
        [
            # 목록 틀은 있으나 행이 없는 응답(차단 문구도 없음). 200 + 0바이트는 `_fetch`
            # 가 재시도 끝에 network 로 올리므로, 여기서는 "빈 목록"만 재현한다.
            (
                "page=2",
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=2",
                    text=_list_rows([]),
                ),
            ),
            (
                "lists",
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                    text=_list_rows(range(12000, 11950, -1)),
                ),
            ),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    _seed_files(tmp_path, list(range(11951, 12001)))

    result = dcinside.collect(
        _search_source(),
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
        resume_page=1,
        page_budget=900,
    )
    codes = [entry.get("code") for entry in result["errors"]]
    assert "empty_page" in codes
    assert result["reached_end"] is False
    assert result["next_page"] == 2


def test_deep_scan_keeps_search_when_no_filters(tmp_path, monkeypatch):
    """필터가 없는 검색 소스는 갤러리 전체가 되어 버리므로 검색 그대로 둔다."""
    session = FakeSession(
        [
            (
                "lists",
                FakeResponse(
                    "https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1",
                    text=_list_rows(range(12000, 11995, -1)),
                ),
            )
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        _search_source(config={}),
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=0,
        resume_page=1,
        page_budget=2,
    )
    urls = [call["url"] for call in session.calls]
    assert any("s_keyword" in url for url in urls)
    assert result["kind"] == "search"
    assert result.get("walk") is None


# ------------------------------------------------------------------ 본문·댓글
COMMENT_PAYLOAD = json.dumps(
    {
        "total_cnt": 2,
        "comment_cnt": 0,
        "comments": [
            {
                "no": "9001",
                "c_no": 0,
                "depth": 0,
                "name": "ㅇㅇ",
                "user_id": "abc",
                "ip": "",
                "reg_date": "12.15 13:45:20",
                "memo": "첫 댓글<br>둘째 줄",
                "del_yn": "N",
                "is_delete": "0",
            },
            {
                "no": "9002",
                "c_no": "9001",
                "depth": 1,
                "name": "3Gs",
                "user_id": "djydb1",
                "ip": "1.2.3.4",
                "reg_date": "12.15 13:45:29",
                "memo": '<video class="written_dccon" src="https://dcimg5.dcinside.com/dccon.php?no=1"></video>',
                "del_yn": "N",
                "is_delete": "0",
            },
            {
                "no": "9003",
                "c_no": 0,
                "depth": 0,
                "name": "삭제",
                "user_id": "",
                "ip": "",
                "reg_date": "12.15 13:46:00",
                "memo": "삭제된 댓글입니다",
                "del_yn": "Y",
                "is_delete": "1",
            },
        ],
    },
    ensure_ascii=False,
)

# 댓글 AJAX 는 게시물 페이지가 발급한 토큰을 요구한다. 없으면 200 + 거부 문구만 온다.
COMMENT_TOKENS = """
<input type="hidden" id="e_s_n_o" name="e_s_n_o" value="tok-123">
<input type="hidden" id="cvt" value="1797328560.0da387358bc0d8ca.4de6bc2d51ee1aa1">
"""


def _view_with_tokens(page=VIEW_PAGE):
    return page.replace('<div class="gall_reply">', COMMENT_TOKENS + '<div class="gall_reply">')


def test_parse_comments_payload_reads_thread_dccon_and_deleted():
    parsed = dcinside.parse_comments_payload(COMMENT_PAYLOAD)
    assert parsed["error"] == ""
    items = parsed["items"]
    assert len(items) == 3
    # total_cnt 는 답글을 빼고 세므로 실제 항목 수와 다르다. 큰 쪽을 따라간다.
    assert parsed["total"] == 3
    assert items[0]["text"] == "첫 댓글\n둘째 줄"
    assert items[0]["nick"] == "ㅇㅇ" and items[0]["uid"] == "abc"
    assert items[1]["parent"] == "9001" and items[1]["depth"] == 1
    # 디시콘은 태그로만 오고 글자가 없다. 텍스트는 비고 표시만 남는다.
    assert items[1]["text"] == "" and items[1]["dccon"] is True
    assert items[1]["ip"] == "1.2.3.4"
    assert items[2]["deleted"] is True


def test_parse_comments_payload_reports_refusal_message():
    parsed = dcinside.parse_comments_payload("정상적인 접근이 아닙니다.")
    assert parsed["items"] == []
    assert parsed["error"]


def test_fetch_comments_sends_view_tokens_and_pages_until_total():
    pages = []

    def respond(url):
        page = len(pages) + 1
        pages.append(page)
        count = 50 if page == 1 else 10
        items = [
            {
                "no": "%d%03d" % (page, index),
                "c_no": 0,
                "depth": 0,
                "name": "ㅇㅇ",
                "memo": "댓글 %d-%d" % (page, index),
                "del_yn": "N",
            }
            for index in range(count)
        ]
        return FakeResponse(url, text=json.dumps({"total_cnt": 60, "comments": items}, ensure_ascii=False))

    session = FakeSession([("/board/comment/", respond)])
    result = dcinside.fetch_comments(
        session,
        "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
        _view_with_tokens(),
        "furry",
        "100",
        prefix="mgallery/",
        sleep_request=(0, 0),
        retries=0,
    )
    assert len(result["items"]) == 60
    assert result["total"] == 60
    calls = [call for call in session.calls if call["url"].endswith("/board/comment/")]
    assert [call["data"]["comment_page"] for call in calls] == ["1", "2"]
    # 토큰·갤러리 ID·게시물 번호를 모두 실어야 디시가 JSON 을 준다.
    assert calls[0]["data"]["e_s_n_o"] == "tok-123"
    assert calls[0]["data"]["cvt"].startswith("1797328560.")
    assert calls[0]["data"]["cmt_id"] == "furry"
    assert calls[0]["data"]["cmt_no"] == "100"
    assert calls[0]["data"]["_GALLTYPE_"] == "M"
    assert calls[0]["headers"]["Referer"].endswith("id=furry&no=100")


def test_fetch_comments_reads_past_short_pages():
    """쪽당 건수가 적어도 전체에 닿을 때까지 넘긴다.

    쪽당 건수는 글마다 다르다(실측 70건 안팎). 예전에는 "쪽 × 50" 으로 남은 양을 어림해
    20건씩 오는 글에서 2쪽(40건) 만에 멈췄다.
    """
    pages = []

    def respond(url):
        page = len(pages) + 1
        pages.append(page)
        items = [
            {
                "no": "%d%02d" % (page, index),
                "c_no": 0,
                "depth": 0,
                "name": "ㅇㅇ",
                "memo": "댓글 %d-%d" % (page, index),
                "del_yn": "N",
            }
            for index in range(20)
        ]
        return FakeResponse(url, text=json.dumps({"total_cnt": 100, "comments": items}, ensure_ascii=False))

    session = FakeSession([("/board/comment/", respond)])
    result = dcinside.fetch_comments(
        session,
        "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
        _view_with_tokens(),
        "furry",
        "100",
        prefix="mgallery/",
        sleep_request=(0, 0),
        retries=0,
    )
    assert len(result["items"]) == 100
    assert result["total"] == 100
    assert pages == [1, 2, 3, 4, 5]


def test_fetch_comments_stops_when_server_repeats_last_page():
    """마지막 쪽을 넘겨 요청하면 같은 쪽을 다시 준다. 중복으로 담지 않고 멈춘다."""
    pages = []

    def respond(url):
        pages.append(len(pages) + 1)
        items = [
            {
                "no": "7%02d" % index,
                "c_no": 0,
                "depth": 0,
                "name": "ㅇㅇ",
                "memo": "같은 쪽",
                "del_yn": "N",
            }
            for index in range(3)
        ]
        return FakeResponse(url, text=json.dumps({"total_cnt": 99, "comments": items}, ensure_ascii=False))

    session = FakeSession([("/board/comment/", respond)])
    result = dcinside.fetch_comments(
        session,
        "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
        _view_with_tokens(),
        "furry",
        "100",
        prefix="mgallery/",
        sleep_request=(0, 0),
        retries=0,
        max_pages=5,
    )
    assert len(result["items"]) == 3
    assert pages == [1, 2]


def test_fetch_comments_without_token_makes_no_request():
    session = FakeSession([("/board/comment/", FakeResponse("https://gall.dcinside.com/board/comment/", text=COMMENT_PAYLOAD))])
    result = dcinside.fetch_comments(
        session,
        "https://gall.dcinside.com/board/view/?id=furry&no=100",
        "<html>차단 페이지</html>",
        "furry",
        "100",
    )
    assert session.calls == []
    assert result["items"] == []
    assert "e_s_n_o" in result["error"]


def test_comments_enabled_reads_config():
    assert dcinside.comments_enabled({}) is True
    assert dcinside.comments_enabled({"config": {"collect_comments": True}}) is True
    assert dcinside.comments_enabled({"config": json.dumps({"collect_comments": False})}) is False
    assert dcinside.comments_enabled({"config": {"collect_comments": "off"}}) is False


def test_comment_exclusions_reads_config():
    assert dcinside.comment_exclusions({}) == []
    assert dcinside.comment_exclusions({"config": {"filter_comment_exclude": "댓글돌이"}}) == [
        "댓글돌이"
    ]
    # 설정 화면은 `, ` 로 잇고, JSON 문자열로 저장된 config 도 그대로 받는다.
    assert dcinside.comment_exclusions(
        {"config": json.dumps({"filter_comment_exclude": "댓글돌이, bot2"})}
    ) == ["댓글돌이", "bot2"]
    assert dcinside.comment_exclusions({"config": {"filter_comment_exclude": ""}}) == []


def test_filter_comments_drops_author_and_its_replies():
    items = [
        {"no": "1", "parent": "", "depth": 0, "nick": "댓글돌이", "uid": "", "ip": ""},
        {"no": "2", "parent": "1", "depth": 1, "nick": "ㅇㅇ", "uid": "abc", "ip": ""},
        {"no": "3", "parent": "", "depth": 0, "nick": "3Gs", "uid": "djydb1", "ip": ""},
        {"no": "4", "parent": "3", "depth": 1, "nick": "ㅇㅇ", "uid": "", "ip": "1.2.3.4"},
    ]
    kept, removed = dcinside.filter_comments(items, ["댓글돌이"])
    # 배제한 댓글에 매달린 답글은 화면에서 붙을 자리가 없으므로 함께 뺀다.
    assert [item["no"] for item in kept] == ["3", "4"]
    assert removed == 2
    # 닉네임은 바뀌므로 고정 아이디·IP 로도 같은 작성자를 잡는다.
    assert dcinside.filter_comments(items, ["djydb1"])[1] == 2
    assert dcinside.filter_comments(items, ["1.2.3.4"])[1] == 1
    # 목록이 비면 아무것도 빼지 않는다(기본 동작 그대로).
    assert dcinside.filter_comments(items, []) == (items, 0)


def _comment_page(page, *, bots=5, size=20):
    """한 쪽 분량의 댓글 JSON. 앞 `bots` 건이 도배 봇이다."""
    items = []
    for index in range(size):
        bot = index < bots
        items.append(
            {
                "no": "%d%03d" % (page, index),
                "c_no": 0,
                "depth": 0,
                "name": "댓글돌이" if bot else "ㅇㅇ",
                "user_id": "" if bot else "user%d" % index,
                "ip": "",
                "reg_date": "12.15 13:45:20",
                "memo": "뉴스 링크" if bot else "댓글 %d-%d" % (page, index),
                "del_yn": "N",
            }
        )
    return json.dumps({"total_cnt": 60, "comments": items}, ensure_ascii=False)


def test_fetch_comments_excludes_author_after_paging():
    """배제는 쪽을 넘기는 판단에 끼어들지 않는다.

    받은 댓글에서 미리 빼면 `len(items) >= total` 이 성립하지 않아 마지막 쪽 뒤로 한 번
    더 요청한다(429쪽 게시물마다 요청 1회 추가). 거르고도 3쪽에서 끝나야 한다.
    """
    pages = []

    def respond(url):
        page = len(pages) + 1
        pages.append(page)
        return FakeResponse(url, text=_comment_page(page))

    session = FakeSession([("/board/comment/", respond)])
    result = dcinside.fetch_comments(
        session,
        "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100",
        _view_with_tokens(),
        "furry",
        "100",
        prefix="mgallery/",
        sleep_request=(0, 0),
        retries=0,
        exclude=["댓글돌이"],
    )
    assert pages == [1, 2, 3]
    assert result["excluded"] == 15
    assert len(result["items"]) == 45
    # 전체(total_cnt 60)에서 뺀 만큼 줄어든다 — 뷰어가 "덜 받았다"를 표시하지 않는다.
    assert result["total"] == 45
    assert all(item["nick"] != "댓글돌이" for item in result["items"])


def test_collect_saves_body_and_comments_per_post(tmp_path, monkeypatch):
    image = b"\xff\xd8" + b"0" * 500
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1", text=LIST_PAGE)),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100", text=_view_with_tokens())),
            ("/board/comment/", FakeResponse("https://gall.dcinside.com/board/comment/", text=COMMENT_PAYLOAD)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry", "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["comment_errors"] == []
    assert result["posts_written"] == 1
    assert result["comments_collected"] == 3
    # 목록 행의 댓글 수([12])가 있으므로 댓글 요청을 보낸다.
    comments_calls = [call for call in session.calls if call["url"].endswith("/board/comment/")]
    assert len(comments_calls) == 1

    record = json.loads((tmp_path / ".metadata" / "posts" / "dcinside-100.json").read_text(encoding="utf-8"))
    assert record["id"] == "100"
    assert record["board"] == "furry"
    assert "본문" in record["body"]
    assert record["author"]["name"] == "Shiron"
    assert record["post_url"].endswith("?id=furry&no=100")
    assert len(record["comments"]) == 3
    assert record["comment_total"] == 3


def test_collect_drops_excluded_comment_author_from_record(tmp_path, monkeypatch):
    """설정에 적은 작성자의 댓글은 글 기록에 남지 않는다.

    `ㅇㅇ` 을 배제하면 9001 댓글과 거기 달린 답글 9002 가 함께 빠지고, 남는 것은 9003 하나다.
    댓글 요청은 그대로 1회 — 거르는 일은 받은 뒤에 한다.
    """
    image = b"\xff\xd8" + b"0" * 500
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1", text=LIST_PAGE)),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100", text=_view_with_tokens())),
            ("/board/comment/", FakeResponse("https://gall.dcinside.com/board/comment/", text=COMMENT_PAYLOAD)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "config": {"filter_comment_exclude": "ㅇㅇ"},
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert len([call for call in session.calls if call["url"].endswith("/board/comment/")]) == 1
    assert result["comments_collected"] == 1
    assert result["comments_excluded"] == 2

    record = json.loads((tmp_path / ".metadata" / "posts" / "dcinside-100.json").read_text(encoding="utf-8"))
    assert [comment["no"] for comment in record["comments"]] == ["9003"]
    # 전체 댓글 수도 남은 것에 맞춘다. 3 으로 두면 뷰어가 영원히 1/3 으로 보인다.
    assert record["comment_total"] == 1
    assert record["comment_excluded"] == 2


def test_collect_skips_comment_request_when_list_row_has_no_comments(tmp_path, monkeypatch):
    text_only = """
<article>
  <div class="gall_writer ub-writer" data-nick="Shiron" data-uid="eevee2679" data-ip="">
  <h3><span class="title_subject">글만 있는 글</span></h3>
  <span class="gall_date" title="2026-12-14 14:40:57">2026.12.14 14:40:57</span>
  <div class="write_div" id="write_div"><p>이미지 없는 본문</p></div>
</article>
"""
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/board/lists/?id=furry&page=1", text=_list_rows([100, 99]))),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/board/view/?id=furry&no=100", text=_view_with_tokens(text_only))),
            ("/board/comment/", FakeResponse("https://gall.dcinside.com/board/comment/", text=COMMENT_PAYLOAD)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {"site": "dcinside", "key": "furry", "url": "https://gall.dcinside.com/board/lists/?id=furry"},
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    # 목록 행이 댓글 0건이라고 알려주면 요청을 아예 보내지 않는다(역스캔 비용 보호).
    assert [call for call in session.calls if call["url"].endswith("/board/comment/")] == []
    assert result["comments_collected"] == 0
    # 이미지가 없어도 본문은 글 단위 기록으로 남는다.
    record = json.loads((tmp_path / ".metadata" / "posts" / "dcinside-100.json").read_text(encoding="utf-8"))
    assert record["body"] == "이미지 없는 본문"
    assert record["comments"] == []


def test_collect_respects_collect_comments_false(tmp_path, monkeypatch):
    image = b"\xff\xd8" + b"0" * 500
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1", text=LIST_PAGE)),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100", text=_view_with_tokens())),
            ("/board/comment/", FakeResponse("https://gall.dcinside.com/board/comment/", text=COMMENT_PAYLOAD)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "config": {"collect_comments": False},
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert [call for call in session.calls if call["url"].endswith("/board/comment/")] == []
    assert result["comments_collected"] == 0
    record = json.loads((tmp_path / ".metadata" / "posts" / "dcinside-100.json").read_text(encoding="utf-8"))
    # 끈 항목은 빈 값이 아니라 키 자체가 없다 — "수집했는데 비어 있었다"와 구분한다.
    assert "comments" not in record
    assert "comment_total" not in record
    assert "본문" in record["body"]


def test_collection_flags_read_config():
    assert dcinside.body_enabled({}) is True
    assert dcinside.metrics_enabled({}) is True
    assert dcinside.body_enabled({"config": {"collect_body": False}}) is False
    assert dcinside.metrics_enabled({"config": json.dumps({"collect_metrics": "off"})}) is False
    # 빈 값은 예전 `collect_comments` 판정 그대로 "끄기"다(양쪽 화면이 쓰는 값도 같다).
    assert dcinside.body_enabled({"config": {"collect_body": ""}}) is False
    assert dcinside.metrics_enabled({"config": {"collect_metrics": "yes"}}) is True


def test_write_post_file_omits_disabled_sections(tmp_path):
    detail = {
        "title": "글",
        "posted": None,
        "nick": "Shiron",
        "uid": "",
        "ip": "",
        "body": "본문",
        "views": 133,
        "recommend": 7,
        "dislike": None,
        "attachments": [],
        "inline": [],
    }
    post = {"no": "100"}
    comments = {"total": 3, "items": [{"no": "9001"}], "excluded": 0}
    # 남길 항목이 하나도 없으면 첨부도 없는 글은 기록을 만들지 않는다.
    assert dcinside.write_post_file(
        str(tmp_path),
        "furry",
        "/mgallery/",
        post,
        detail,
        comments,
        want_body=False,
        want_comments=False,
        want_metrics=False,
    ) is None
    path = dcinside.write_post_file(
        str(tmp_path),
        "furry",
        "/mgallery/",
        post,
        detail,
        comments,
        has_media=True,
        want_body=False,
        want_comments=False,
        want_metrics=False,
    )
    record = json.loads(open(path, encoding="utf-8").read())
    assert "body" not in record
    assert "comments" not in record and "comment_total" not in record
    assert "views" not in record and "recommend" not in record and "dislike" not in record
    # 주소·작성자·제목은 항목과 무관하게 남는다(색인과 뷰어가 쓰는 값).
    assert record["id"] == "100"
    assert record["title"] == "글"
    assert record["post_url"].endswith("?id=furry&no=100")
    assert record["author"]["name"] == "Shiron"


def test_collect_respects_collect_body_and_metrics_false(tmp_path, monkeypatch):
    image = b"\xff\xd8" + b"0" * 500
    session = FakeSession(
        [
            ("/board/lists/", FakeResponse("https://gall.dcinside.com/mgallery/board/lists/?id=furry&page=1", text=LIST_PAGE)),
            ("/board/view/", FakeResponse("https://gall.dcinside.com/mgallery/board/view/?id=furry&no=100", text=_view_with_tokens())),
            ("/board/comment/", FakeResponse("https://gall.dcinside.com/board/comment/", text=COMMENT_PAYLOAD)),
            ("download.php", FakeResponse("https://image.dcinside.com/download.php", content=image)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect(
        {
            "site": "dcinside",
            "key": "furry",
            "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
            "config": {"collect_body": False, "collect_metrics": False},
        },
        str(tmp_path),
        sleep_request=(0, 0),
        max_pages=1,
    )
    assert result["posts_written"] == 1
    # 댓글은 켜 둔 그대로다. 본문·지표를 꺼도 댓글 요청은 보낸다.
    assert result["comments_collected"] == 3
    record = json.loads((tmp_path / ".metadata" / "posts" / "dcinside-100.json").read_text(encoding="utf-8"))
    assert "body" not in record
    assert "views" not in record and "recommend" not in record and "dislike" not in record
    assert len(record["comments"]) == 3


def test_ui_saved_collect_flags_survive_key_spec_expand():
    """설정 화면이 저장하는 config 모양이 그대로 수집기까지 간다."""
    expanded = dcinside.expand_key_spec(
        {
            "site": "dcinside",
            "key": "gallery(minor):furry",
            "config": {"collect_body": False, "collect_comments": False, "collect_metrics": False},
        }
    )
    assert expanded is not None
    assert expanded["config"]["collect_body"] is False
    assert expanded["config"]["collect_comments"] is False
    assert expanded["config"]["collect_metrics"] is False
    source = {"config": expanded["config"]}
    assert dcinside.body_enabled(source) is False
    assert dcinside.comments_enabled(source) is False
    assert dcinside.metrics_enabled(source) is False


def test_collect_post_writes_text_only_post(tmp_path, monkeypatch):
    no = "2945178"
    view = """
<article>
  <div class="gall_writer ub-writer" data-nick="Shiron" data-uid="eevee2679" data-ip="">
  <h3><span class="title_subject">글만 있는 단건</span></h3>
  <span class="gall_date" title="2026-12-14 14:40:57">2026.12.14 14:40:57</span>
  <div class="write_div" id="write_div"><p>본문만 있는 글</p></div>
</article>
""" + COMMENT_TOKENS
    url = "https://gall.dcinside.com/mgallery/board/view/?id=furry&no=%s" % no
    session = FakeSession(
        [
            ("/board/view/", FakeResponse(url, text=view)),
            ("/board/comment/", FakeResponse("https://gall.dcinside.com/board/comment/", text=COMMENT_PAYLOAD)),
        ]
    )
    monkeypatch.setattr(dcinside, "build_session", lambda *args, **kwargs: session)
    result = dcinside.collect_post(
        {"site": "dcinside", "key": "furry", "url": url}, url, str(tmp_path), retries=0
    )
    # 게시물 단건은 목록 행이 없어 댓글 수를 모른다. 한 건뿐이므로 항상 확인한다.
    assert result["comments_collected"] == 3
    record = json.loads(
        (tmp_path / ".metadata" / "posts" / ("dcinside-%s.json" % no)).read_text(encoding="utf-8")
    )
    assert record["body"] == "본문만 있는 글"
    assert len(record["comments"]) == 3


# --------------------------------------------------------------- 키 스펙 -----
def test_key_spec_parses_gallery_search_and_filters():
    """메모 대신 쓰는 한 줄 — 갤러리·검색·개념글·말머리를 그 자리에서 읽는다."""
    spec = dcinside.parse_key_spec(
        "gallery(minor):furry, search(writer):어스름빛, 개념글, 말머리:창작"
    )
    assert spec["kind"] == dcinside.KIND_SEARCH
    assert spec["board"] == "furry"
    assert spec["prefix"] == "mgallery/"
    assert spec["params"]["s_type"] == "search_name"
    assert spec["params"]["s_keyword"] == "어스름빛"
    assert spec["params"]["exception_mode"] == "recommend"
    assert spec["filters"]["subject"] == ["창작"]
    assert spec["text"] == "gallery(minor):furry, search(writer):어스름빛, 개념글, 말머리:창작"


def test_key_spec_keeps_multiple_authors_and_major_gallery():
    spec = dcinside.parse_key_spec("gallery(major):programming, 작성자:어스름빛+fer1597")
    assert spec["kind"] == dcinside.KIND_GALLERY
    assert spec["prefix"] == ""
    assert spec["filters"]["author"] == ["어스름빛", "fer1597"]
    assert spec["text"] == "gallery(major):programming, 작성자:어스름빛+fer1597"


def test_key_spec_ignores_urls_and_prose():
    """붙여넣은 주소나 사람이 쓴 문장은 스펙이 아니다(메모가 설정을 흔들지 않게)."""
    assert dcinside.parse_key_spec("https://gall.dcinside.com/board/lists/?id=furry") is None
    assert dcinside.parse_key_spec("어스름빛 창작 말머리만 모은다") is None
    assert dcinside.parse_key_spec("search(writer):어스름빛") is None
    assert dcinside.parse_key_spec("") is None


def test_key_spec_renders_back_to_the_same_line():
    for text in (
        "gallery(minor):furry, search(writer):어스름빛, 개념글, 말머리:창작",
        "gallery(major):programming",
        "gallery(minor):furry, 작성자:어스름빛+fer1597",
    ):
        spec = dcinside.parse_key_spec(text)
        assert spec["text"] == text
        assert dcinside.parse_key_spec(spec["text"])["text"] == text


def test_key_spec_rebuilds_filters_from_config():
    """저장된 주소·config 를 한 줄로 되살린다(소스 275 의 실제 모양)."""
    source = {
        "url": "https://gall.dcinside.com/mgallery/board/lists/?id=furry",
        "key": "furry",
        "config": json.dumps({"filter_subject": "창작", "filter_author": "어스름빛, fer1597"}),
    }
    assert dcinside.key_spec(source) == (
        "gallery(minor):furry, 말머리:창작, 작성자:어스름빛+fer1597"
    )


def test_expand_key_spec_fills_url_key_and_config():
    payload = dcinside.expand_key_spec(
        {"key": "gallery(minor):furry, 말머리:창작, 작성자:어스름빛+fer1597"}
    )
    assert payload["site"] == "dcinside"
    assert payload["key"] == "furry"
    assert payload["url"] == "https://gall.dcinside.com/mgallery/board/lists/?id=furry"
    assert payload["config"]["filter_subject"] == "창작"
    assert payload["config"]["filter_author"] == "어스름빛, fer1597"


def test_expand_key_spec_keeps_search_and_concept_params():
    payload = dcinside.expand_key_spec(
        {"key": "gallery(minor):furry, search(writer):어스름빛, 개념글"}
    )
    assert "s_type=search_name" in payload["url"]
    assert "exception_mode=recommend" in payload["url"]
    assert dcinside.key_spec(payload) == "gallery(minor):furry, search(writer):어스름빛, 개념글"


def test_expand_key_spec_leaves_other_sites_alone():
    assert dcinside.expand_key_spec({"site": "twitter", "key": "gallery(minor):furry"}) is None
    assert dcinside.expand_key_spec({"key": "someuser", "url": "https://x.com/someuser"}) is None

def test_walk_target_keeps_concept_only_and_drops_search():
    """역스캔은 검색 조건을 버리지만 개념글은 목록의 성질이라 유지한다."""
    target = dcinside.parse_target(
        "https://gall.dcinside.com/mgallery/board/lists/?id=furry"
        "&s_type=search_name&s_keyword=x&exception_mode=recommend"
    )
    walk = dcinside.walk_target(target)
    assert walk["kind"] == dcinside.KIND_GALLERY
    assert walk["params"] == {"exception_mode": "recommend"}
