"""DB 목록 행의 '저장 위치 열기' 버튼 계약.

배경: 저장 위치를 탐색기로 여는 길은 행 우클릭 메뉴에만 있어, 버튼을 찾지 못하면
기능이 없는 것과 같다. 행 동작 버튼(⚙️ 편집 / ⚡ 수집 / ■ 정지)에 하나를 더 붙이면서
- 폴더는 `POST /api/folders/{id}/reveal`, 소스는 `POST /api/sources/{id}/reveal` 로
  나눠 부르고,
- 두 엔드포인트는 로컬(loopback) 전용이라 원격 기기에서는 403 이다.

버튼 마크업·분기·엔드포인트 중 하나만 사라져도 조용히 아이콘만 남으므로 여기서 고정한다.
"""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def _function_body(script: str, name: str) -> str:
    match = re.search(r"function " + name + r"\([^)]*\) \{(.*?)\n  \}", script, re.S)
    assert match, name + " 를 찾지 못했습니다."
    return match.group(1)


def test_row_actions_offer_reveal_button():
    script = _read("frontend", "js", "db.js")
    assert 'data-action="reveal"' in script
    assert 'aria-label="저장 위치 열기"' in script
    # 아이콘은 우클릭 메뉴와 같은 규칙을 쓴다(폴더 🗂️, 소스 📂).
    assert '(item.type === "folder" ? "🗂️" : "📂")' in script


def test_reveal_action_is_wired_into_row_buttons():
    """행 버튼 클릭 경로(activateRowAction)가 reveal 을 처리해야 한다."""
    body = _function_body(_read("frontend", "js", "db.js"), "activateRowAction")
    assert 'action === "reveal"' in body
    assert "revealItemLocation(item, button)" in body


def test_reveal_uses_type_specific_endpoint_and_locks_button():
    body = _function_body(_read("frontend", "js", "db.js"), "revealItemLocation")
    assert 'item.type === "folder" ? window.API.revealFolder : window.API.revealSource' in body
    assert "button.disabled = true" in body
    assert "button.disabled = false" in body


def test_api_exposes_both_reveal_endpoints():
    api = _read("frontend", "js", "api.js")
    assert '"/api/sources/" + encodeId(id) + "/reveal"' in api
    assert '"/api/folders/" + encodeId(id) + "/reveal"' in api


def test_reveal_routes_stay_local_only():
    server = _read("server.py")
    for route in ("reveal_source", "reveal_folder"):
        start = server.index("def " + route + "(")
        end = server.index("\n@app.", start)
        body = server[start:end]
        assert "_require_local_only(request)" in body
        assert "_open_in_explorer(target)" in body
