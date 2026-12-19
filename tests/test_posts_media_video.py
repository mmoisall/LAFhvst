"""글 뷰어의 동영상 첨부 렌더 계약.

디시 첨부에는 이미지와 동영상이 섞인다(이 작가 글에도 3건). 서버는 `media[].name` 에 저장
파일명을 그대로 주므로 화면이 확장자로 갈라 그려야 한다. `<img>` 로 그리면 엑박이 되고,
라이트박스에 섞이면 넘겨보다 빈 화면이 나온다. 둘 다 고정한다.

또한 원격(기기 토큰) 접속에서는 `<img src>` 직접 참조가 401 이므로 동영상도 같은
`data-media-path` 경로로 바이트를 받아야 한다(`js/api.js`).
"""

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_viewer_renders_video_attachments_as_video():
    script = _read("js", "posts.js")
    assert "VIDEO_EXT" in script
    assert "<video" in script
    assert 'class="post-detail-video"' in script
    # 동영상은 라이트박스 모음(.post-detail-thumb)에 넣지 않는다 — 클래스가 갈려 있어야 한다.
    assert 'class="post-detail-thumb"' in script


def test_api_attaches_bytes_to_video_too():
    script = _read("js", "api.js")
    assert 'img[data-media-path], video[data-media-path]' in script


def test_detail_grid_has_a_video_style():
    style = _read("css", "style.css")
    assert ".post-detail-video {" in style
    assert "grid-column: 1 / -1" in style
