"""설정 > 종료 소스 행의 '폴더 열기'·'링크 열기'·'DB 위치' 계약.

배경: 이 목록은 상태를 바꾸는 select 하나뿐이라, 수집이 멈춘 소스의 저장 폴더나
원본 주소·DB 항목을 확인하려면 매번 다른 탭으로 옮겨 가야 했다. 행에 세 버튼을 붙이면서
- 폴더 열기는 로컬 전용 API(`POST /api/sources/{id}/reveal`)를 그대로 쓰고,
- 링크는 앵커(`target=_blank`)로 두어 앱의 새 창 열기 경로를 타게 했고,
- DB 위치는 로그 탭의 '소스 위치로 이동'과 같은 경로(DB 탭 전환 + `goToSource`)를 쓴다.

세 경로 모두 코드 조각이 사라지면 조용히 버튼만 남으므로(주소 생성은 db.js 의
`sourceUrl`, 이동은 db.js 의 `goToSource` 에 의존) 여기서 고정한다.
"""

import os

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def test_section_heading_names_the_statuses_it_lists():
    """이 목록은 ENDED/DELETED 만 담는다. '소스 상태' 는 모든 상태를 다루는 이름이라 오해를 준다."""
    html = _read("index.html")
    assert "<h2>종료 소스</h2>" in html
    assert "<h2>소스 상태</h2>" not in html
    # 행의 상태 선택은 제목과 같은 이름으로 읽혀야 한다.
    assert 'aria-label="종료 소스 상태"' in _read("js", "app.js")


def test_source_status_rows_offer_folder_link_and_db_location():
    script = _read("js", "app.js")
    assert "sourceStatusOpenButtons" in script
    assert 'data-source-reveal="' in script
    assert 'aria-label="소스 폴더 열기"' in script
    assert 'aria-label="소스 링크 열기"' in script
    assert 'aria-label="소스 DB 위치"' in script
    assert "API.revealSource" in script


def test_folder_button_keeps_the_old_label_out_of_the_row():
    """'위치 열기' 는 무엇을 여는지 드러나지 않는다. 행에서는 '폴더 열기' 로만 노출한다."""
    script = _read("js", "app.js")
    assert ">폴더 열기</button>" in script
    assert ">위치 열기</button>" not in script


def test_db_location_button_reuses_the_log_tab_navigation():
    """DB 위치는 로그 탭의 locate-source 와 같은 경로를 써야 한다(직접 폴더 로딩 금지)."""
    script = _read("js", "app.js")
    assert 'data-source-locate="' in script
    assert "DBExplorer.goToSource" in script
    assert 'Nav.switchPage("db")' in script
    assert "locateSourceInDb" in script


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
    # 기본 .trash-actions 는 flex: 0 0 auto 라 버튼이 줄지 못하고 목록 밖으로 넘친다.
    assert "#sourceStatusList .trash-actions { flex: 1 1 auto; min-width: 0;" in style
    assert "#sourceStatusList a.btn-sm" in style
