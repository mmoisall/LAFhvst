"""설정 > 휴지통 카드가 접이식(드롭다운)인지에 대한 계약.

배경: 설정을 열 때마다 `/api/trash` 를 읽어 목록을 펼쳐 두어서, 백업이 쌓이면
설정 화면 절반이 휴지통이었다. 이제 기본은 접힘이고 토글 버튼을 눌러 펼칠 때만
한 번 조회한다(접힌 채 설정 탭을 오가도 요청이 나가지 않는다).
"""

import os

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_trash_card_starts_collapsed_with_a_toggle():
    html = _read("index.html")
    assert 'id="trashToggleBtn"' in html
    assert 'aria-expanded="false"' in html
    assert 'aria-controls="trashBody"' in html
    assert 'id="trashBody" class="hidden"' in html
    assert 'id="trashRefreshBtn" class="btn hidden"' in html


def test_trash_list_lives_inside_the_collapsible_body():
    html = _read("index.html")
    start = html.index('id="trashBody"')
    end = html.index("</section>", start)
    body = html[start:end]
    assert 'id="trashList"' in body
    assert 'id="trashEmpty"' in body


def test_trash_script_does_not_load_on_settings_visit():
    script = _read("js", "trash.js")
    assert "trashToggleBtn" in script
    assert "setExpanded" in script
    # 설정 탭 이동 훅은 펼친 상태에서만 조회한다.
    nav_hook = script[script.index('data-tab="settings"'):]
    assert "if (!expanded)" in nav_hook
