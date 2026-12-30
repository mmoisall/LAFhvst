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


def _between(text: str, start: str, end: str) -> str:
    """`start` 부터 `end` 직전까지 — 함수 본문만 떼어 낼 때 쓴다(줄바꿈 혼용 대응)."""
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def test_row_buttons_follow_link_db_folder_order():
    """행의 동작 버튼 순서는 링크 → DB 위치 → 폴더 열기로 고정한다(자리 찾기 비용 제거)."""
    body = _between(_read("js", "app.js"), "function sourceStatusOpenButtons(", "function sourceStatusConfirmButton(")
    assert body.index("링크 열기") < body.index("DB 위치") < body.index("폴더 열기")


def test_row_confirm_moves_to_done_and_archive_keeps_the_delete():
    """'확인' 은 휴지통이 아니라 확인완료로 옮긴다. 삭제는 확인완료 행의 '휴지통으로' 하나뿐이다."""
    script = _read("js", "app.js")
    confirm_body = _between(script, "function confirmSource(", "function undoConfirmSource(")
    assert "confirmed: true" in confirm_body
    assert "API.deleteSource" not in confirm_body
    assert "window.confirm(" not in confirm_body

    archive_body = _between(script, "function archiveSource(", "// DB 탭으로 옮겨")
    assert "API.deleteSource" in archive_body
    # 실수로 누르면 목록에서 사라지므로 묻는다.
    assert "window.confirm(question)" in archive_body
    assert "TrashPanel.refreshIfOpen" in archive_body
    assert "refreshIfOpen" in _read("js", "trash.js")


def test_list_is_a_collapsed_dropdown_until_asked():
    """설정 목록은 기본 접힘이고, 접힌 채로는 조회 요청을 만들지 않는다(휴지통 카드와 같은 규칙)."""
    html = _read("index.html")
    assert 'id="sourceStatusToggleBtn"' in html
    assert 'aria-controls="sourceStatusBody"' in html
    assert 'id="sourceStatusBody" class="hidden"' in html
    script = _read("js", "app.js")
    assert "if (!sourceStatusExpanded || !list || !window.API" in script
    assert "toggleSourceStatuses" in script


def _source_status_style_block(style: str) -> str:
    """`#sourceStatusList` 규칙 묶음만 잘라 낸다(다른 목록 규칙과 섞이지 않게)."""
    lines = style.splitlines()
    indexes = [index for index, line in enumerate(lines) if "#sourceStatusList" in line]
    return "\n".join(lines[indexes[0]:indexes[-1] + 1])


def test_rows_keep_one_shape_whatever_the_name_length():
    """이름이 짧으면 버튼이 같은 줄 오른쪽, 길면 아래 줄로 내려가 행마다 위치가 흔들렸다.

    이름/설명은 항상 전체 폭, 버튼은 항상 그 아래 줄. 폭에 따라 다시 한 줄로 붙이는
    브레이크포인트가 생기면 길이에 따른 흔들림이 되살아난다.
    """
    style = _read("css", "style.css")
    block = _source_status_style_block(style)
    assert "#sourceStatusList .trash-row { flex-wrap: wrap; align-items: flex-start; }" in block
    assert "#sourceStatusList .trash-main { flex: 1 1 100%; }" in block
    # 기본 .trash-actions 는 flex: 0 0 auto 라 버튼이 줄지 못하고 목록 밖으로 넘친다.
    assert "#sourceStatusList .trash-actions { flex: 1 1 100%; min-width: 0;" in block
    assert "flex: 1 1 auto" not in block
    assert "@media" not in block
    assert "#sourceStatusList a.btn-sm" in style


def test_rows_show_the_parent_folder():
    """행에는 다운로드 폴더를 담고 있는 '부모 폴더'가 보여야 한다.

    이름만으로는 어느 폴더에 있던 소스인지 알 수 없어, 확인 대상과 확인완료를 오갈 때
    같은 소스인지 판단할 근거가 없었다. 부모 폴더는 `save_path` 그 자체다
    (다운로드 폴더 = save_path + `<사이트> - <키> - <이름>`).
    """
    script = _read("js", "app.js")
    row = script[script.index("function sourceStatusRow("):script.index("function renderSourceStatuses(")]
    # 확인필요·확인완료가 같은 행 함수를 쓰므로 한 곳에만 붙이면 양쪽에 다 붙는다.
    assert "sourceStatusFolderLine(item)" in row
    label = script[script.index("function sourceStatusFolderLabel("):script.index("function sourceStatusFolderLine(")]
    assert "item.save_path" in label
    # 루트(`root_name`)는 모든 소스가 공유하므로 잘라 내고 그 아래 폴더 이름만 남긴다.
    assert "item.root_name" in label
    line = script[script.index("function sourceStatusFolderLine("):script.index("// 트위터 키")]
    # 잘린 이름만으로는 위치를 못 찾으므로 툴팁에 잘리지 않은 전체 경로를 남긴다.
    assert '"부모 폴더: " + parent' in line


def test_parent_folder_style_wraps_instead_of_overflowing():
    """경로는 이름보다 길다 — 줄바꿈을 허용하지 않으면 좁은 화면에서 행을 밀어낸다."""
    style = _read("css", "style.css")
    assert ".trash-folder {" in style
    block = style[style.index(".trash-folder {"):]
    block = block[:block.index("}")]
    assert "overflow-wrap: anywhere" in block


def test_row_folder_fields_come_from_the_source_payload(local_client):
    """행이 읽는 두 필드는 API 가 실제로 내려 주는 값이어야 한다(없으면 빈 줄만 남는다)."""
    created = local_client.post("/api/sources", json={"name": "folder-a", "url": "https://example.com/folder-a"})
    assert created.status_code == 201, created.text
    body = local_client.get(f"/api/sources/{created.json()['id']}").json()
    assert body["save_path"]
    assert "root_name" in body


def test_home_stopped_banner_and_quick_modal_contract():
    html = _read("index.html")
    assert 'id="homeStoppedBanner"' in html
    assert 'id="homeStoppedText"' in html
    assert 'id="homeStoppedOpenBtn"' in html
    assert 'id="sourceStatusQuickModal"' in html
    assert 'id="quickStatusList"' in html
    assert 'id="quickStatusEmpty"' in html

    home_js = _read("js", "home.js")
    assert "function renderStoppedBanner(live)" in home_js
    assert "stopped_sources" in home_js
    assert "window.SourceStatusModal.open" in home_js
    assert "refreshLive: loadLive" in home_js

    app_js = _read("js", "app.js")
    assert "window.SourceStatusModal = {" in app_js
    assert "function openQuickStatusModal(" in app_js
    assert "function closeQuickStatusModal(" in app_js
    assert "function refreshQuickStatusModal(" in app_js
    assert "sourceStatusRow(item, showingDone)" in app_js
    assert "bindStatusRowEvents(list)" in app_js


def test_db_stopped_filter_chip_and_inline_actions_contract():
    html = _read("index.html")
    assert 'id="dbStoppedFilterBtn"' in html
    assert 'id="dbStoppedFilterCount"' in html

    db_js = _read("js", "db.js")
    assert "stoppedOnly: false" in db_js
    assert "function isUnconfirmedStopped(item)" in db_js
    assert "function loadStoppedCount(" in db_js
    assert 'data-quick-confirm="' in db_js
    assert 'data-quick-restore="' in db_js
    assert 'window.API.updateSource(confirmId, { confirmed: true })' in db_js
    assert 'window.API.updateSource(restoreId, { status: "ACTIVE" })' in db_js
