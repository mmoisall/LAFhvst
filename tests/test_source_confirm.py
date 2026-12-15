"""종료 소스 '확인' 계약 — 휴지통이 아니라 확인완료.

배경: 예전 '확인' 은 `DELETE /api/sources/{id}` 를 불러 휴지통 스냅샷을 만들고 DB 행을
지웠다. 확인은 "더 볼 필요 없다" 는 뜻이지 삭제가 아니므로, 이제는 `sources.confirmed_at`
도장만 남겨 설정의 '확인완료' 묶음으로 옮긴다. 상태(수집 여부)와 다운로드 파일은 그대로고
되돌릴 수 있다. 대신 상태가 바뀌면 도장은 자동으로 풀린다(다시 확인 대상).
"""

import os

import pytest

FRONTEND = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")


@pytest.fixture
def trash_root(tmp_path, monkeypatch):
    """휴지통을 테스트별 임시 폴더로 돌린다(실제 `data/trash` 를 건드리지 않는다)."""
    from core import trash

    root = tmp_path / "trash"
    root.mkdir()
    monkeypatch.setattr(trash, "TRASH_ROOT", str(root))
    return root


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


def _between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def _stopped_source(client, name, status="ENDED"):
    """수집이 멈춘 소스 하나를 만든다(생성 기본값은 ACTIVE)."""
    created = client.post("/api/sources", json={"name": name, "url": "https://example.com/" + name})
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    response = client.put(f"/api/sources/{source_id}", json={"status": status})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == status
    return source_id


def test_confirm_stamps_without_deleting(local_client, trash_root):
    source_id = _stopped_source(local_client, "confirm-a")
    assert local_client.get(f"/api/sources/{source_id}").json()["confirmed_at"] is None

    confirmed = local_client.put(f"/api/sources/{source_id}", json={"confirmed": True})
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["confirmed_at"]
    # 확인은 상태를 바꾸지 않는다 — 수집 중단은 그대로다.
    assert body["status"] == "ENDED"

    # 행도 파일도 사라지지 않고, 휴지통에 아무것도 쌓이지 않는다.
    assert local_client.get(f"/api/sources/{source_id}").status_code == 200
    assert local_client.get("/api/trash").json()["total"] == 0


def test_unconfirm_clears_the_stamp(local_client):
    source_id = _stopped_source(local_client, "confirm-b")
    local_client.put(f"/api/sources/{source_id}", json={"confirmed": True})
    undone = local_client.put(f"/api/sources/{source_id}", json={"confirmed": False})
    assert undone.status_code == 200, undone.text
    assert undone.json()["confirmed_at"] is None


def test_status_change_releases_the_confirmation(local_client):
    """상태가 바뀌면 이전 상태에 대한 확인은 무효다(다시 확인 대상으로 돌아온다)."""
    source_id = _stopped_source(local_client, "confirm-c")
    local_client.put(f"/api/sources/{source_id}", json={"confirmed": True})
    local_client.put(f"/api/sources/{source_id}", json={"status": "DELETED"})
    assert local_client.get(f"/api/sources/{source_id}").json()["confirmed_at"] is None


def test_confirmation_wins_over_status_in_the_same_request(local_client):
    """상태와 확인을 한 번에 보내면 상태 처리가 먼저 확인을 지우므로, 확인을 나중에 적용한다."""
    source_id = _stopped_source(local_client, "confirm-d")
    response = local_client.put(f"/api/sources/{source_id}", json={"status": "DELETED", "confirmed": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "DELETED"
    assert body["confirmed_at"]


def test_restored_source_has_no_confirmation(local_client, trash_root):
    """휴지통 복원은 정상(ACTIVE)으로 되살아나므로 확인 도장도 남기지 않는다."""
    source_id = _stopped_source(local_client, "confirm-e")
    local_client.put(f"/api/sources/{source_id}", json={"confirmed": True})
    trash_id = local_client.delete(f"/api/sources/{source_id}").json()["trash_id"]
    restored = local_client.post(f"/api/trash/{trash_id}/restore")
    assert restored.status_code == 200, restored.text
    new_id = restored.json()["sources"][0]
    body = local_client.get(f"/api/sources/{new_id}").json()
    assert body["status"] == "ACTIVE"
    assert body["confirmed_at"] is None


def test_settings_card_splits_need_and_done():
    """카드 안에 '확인 필요' 목록과 접이식 '확인완료' 묶음이 있어야 나눠 볼 수 있다."""
    html = _read("index.html")
    assert '<details id="sourceConfirmedGroup"' in html
    assert 'id="sourceConfirmedCount"' in html
    assert 'id="sourceConfirmedList"' in html
    assert '<summary class="source-status-summary">확인완료' in html
    # 안내 문구가 여전히 '확인 = 휴지통' 이라고 말하면 동작과 어긋난다.
    assert "행의 '확인'을 누르면 그 소스를 휴지통에 보관합니다" not in html
    assert "확인완료'로 옮깁니다" in html


def test_confirm_button_moves_to_done_without_deleting():
    script = _read("js", "app.js")
    body = _between(script, "function confirmSource(", "function undoConfirmSource(")
    assert "confirmed: true" in body
    assert "deleteSource" not in body
    assert "window.confirm(" not in body  # 되돌릴 수 있으니 묻지 않는다


def test_undo_button_clears_the_stamp():
    script = _read("js", "app.js")
    body = _between(script, "function undoConfirmSource(", "function archiveSource(")
    assert "confirmed: false" in body
    assert "refreshSourceStatuses" in body


def test_archive_button_keeps_delete_behind_a_question():
    """휴지통 보관은 확인완료 행에서만, 그리고 한 번 묻고 나서."""
    script = _read("js", "app.js")
    body = _between(script, "function archiveSource(", "// DB 탭으로 옮겨")
    assert 'getAttribute("data-source-archive")' in body
    assert "API.deleteSource" in body
    assert "window.confirm(" in body
    assert "TrashPanel.refreshIfOpen" in body


def test_rows_are_rendered_from_the_confirmation_stamp():
    script = _read("js", "app.js")
    assert "sourceStatusConfirmedButtons" in script
    assert "item.confirmed_at ? done : need" in script
    # 확인완료가 없으면 묶음 자체를 감춘다(빈 제목만 남으면 고장으로 보인다).
    assert 'group.classList.toggle("hidden", !done.length)' in script


def test_db_explorer_greys_out_confirmed_sources():
    """DB 탭은 확인완료 소스를 회색으로 죽여 목록에서 눈에 덜 띄게 한다."""
    script = _read("js", "db.js")
    assert "function confirmedCls" in script
    assert "confirmed-row" in script
    assert "function confirmedBadge" in script
    assert 'status-badge status-confirmed' in script
    # 표·카드·압축 행 세 가지 렌더 경로 모두에 붙어야 한다.
    assert script.count("confirmedCls(item)") >= 3
    # 배지는 이름 칸 끝이라 긴 URL 뒤에서 잘린다 — 회색만 보고 이유를 알 수 없으므로
    # 행 자체에도 같은 설명을 단다(세 경로 모두).
    assert script.count("confirmedTitle(item)") >= 3
    style = _read("css", "style.css")
    assert ".db-item.confirmed-row {" in style
    assert ".status-confirmed {" in style


def test_both_lists_get_the_row_event_delegation():
    """확인필요·확인완료는 서로 다른 목록 엘리먼트다.

    위임을 `sourceStatusList` 에만 붙이면 확인완료 묶음의 '되돌리기'·'휴지통으로'·
    상태 select 가 눌러도 무반응이 된다(실제로 그렇게 새고 있었다).
    """
    script = _read("js", "app.js")
    binding = _between(script, "function bindSourceStatusTools(", "function bindStatusRowEvents(")
    assert '"sourceStatusList"' in binding
    assert '"sourceConfirmedList"' in binding
    delegated = _between(script, "function bindStatusRowEvents(", "function bindNotifyTools(")
    assert 'addEventListener("click"' in delegated
    assert 'addEventListener("change"' in delegated
    assert 'button[data-source-unconfirm]' in delegated
    assert 'button[data-source-archive]' in delegated
