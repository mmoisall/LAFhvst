"""설정 > 소스 상태 행의 '위치 열기'·'링크 열기' 계약.

배경: 이 목록은 상태를 바꾸는 select 하나뿐이라, 수집이 멈춘 소스의 저장 폴더나
원본 주소를 확인하려면 DB 탭으로 옮겨 가야 했다. 행에 두 버튼을 붙이면서
- 위치 열기는 로컬 전용 API(`POST /api/sources/{id}/reveal`)를 그대로 쓰고,
- 링크는 앵커(`target=_blank`)로 두어 앱의 새 창 열기 경로를 타게 했다.

두 경로 모두 코드 조각이 사라지면 조용히 버튼만 남으므로(주소 생성은 db.js 의
`sourceUrl` 에 의존) 여기서 고정한다.
"""

import os

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_source_status_rows_offer_location_and_link():
    script = _read("js", "app.js")
    assert "sourceStatusOpenButtons" in script
    assert 'data-source-reveal="' in script
    assert 'aria-label="소스 위치 열기"' in script
    assert 'aria-label="소스 링크 열기"' in script
    assert "API.revealSource" in script


def test_link_control_is_an_anchor_not_a_popup_call():
    """링크는 `<a target=_blank rel=noopener>` 여야 가운데 클릭·새 창 열기가 앱 경로를 탄다."""
    script = _read("js", "app.js")
    assert 'target="_blank" rel="noopener"' in script
    assert 'window.open(' not in script


def test_source_status_url_reuses_db_helper():
    """트위터 키(`핸들 (id)`·숫자 ID)는 url 컬럼이 비어 있어 db.js 규칙이 필요하다."""
    assert "sourceUrl: sourceUrl" in _read("js", "db.js")
    assert "DBExplorer.sourceUrl" in _read("js", "app.js")


def test_source_status_rows_wrap_on_narrow_screens():
    style = _read("css", "style.css")
    assert "#sourceStatusList .trash-row { flex-wrap: wrap; }" in style
    assert "#sourceStatusList a.btn-sm" in style
