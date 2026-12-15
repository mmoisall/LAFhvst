"""태그 입력 자동완성 어휘(`GET /api/tags`).

태그 칸은 쉼표로 여러 토큰을 받는 자유 입력이라 표기 규칙(``region:한국`` →
``region:kr``)을 외우고 있어야 한다. 서버가 실제 사용 빈도와 분류 태그 고정 어휘를
한 목록으로 내려주고, 프론트는 캐럿이 속한 토큰으로 그 목록을 걸러 보여준다.
"""

import os
import shutil
import subprocess

import pytest
from sqlalchemy import delete

from core import artists, database, models
from core.models import Folder

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")

TEMP_FOLDER = "_tmp_tag_catalog"


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


@pytest.fixture()
def session():
    db = database.SessionLocal()
    try:
        yield db
    finally:
        db.execute(delete(Folder).where(Folder.name == TEMP_FOLDER))
        db.commit()
        db.close()


def test_tag_catalog_counts_used_tags_and_offers_vocabulary(session):
    session.add(Folder(name=TEMP_FOLDER, tag_list="region:kr, news.ih"))
    session.commit()

    catalog = models.tag_catalog(session)
    by_name = {item["name"]: item for item in catalog}

    assert by_name["region:kr"]["count"] >= 1
    assert by_name["news.ih"]["count"] >= 1
    # 아직 안 쓴 분류 태그도 제안한다 — 표기 규칙을 몰라도 고를 수 있어야 한다.
    assert by_name["region:jp"]["count"] == 0
    for value in artists.RATING_VALUES:
        assert "rating:" + value in by_name
    # 정렬은 빈도 내림차순(자주 쓴 태그가 먼저 보인다).
    counts = [item["count"] for item in catalog]
    assert counts == sorted(counts, reverse=True)


def test_tag_catalog_labels_regions_in_korean(session):
    by_name = {item["name"]: item for item in models.tag_catalog(session)}

    assert by_name["region:kr"]["hint"] == "한국"
    # 등급 토큰은 그 자체로 읽히므로 보조 표기를 붙이지 않는다.
    assert by_name["rating:safe"]["hint"] == ""


def test_tags_endpoint_returns_catalog(local_client):
    response = local_client.get("/api/tags")

    assert response.status_code == 200, response.text
    names = {item["name"] for item in response.json()}
    assert {"region:kr", "rating:explicit"} <= names


def test_entity_tag_input_is_wired_to_suggestions():
    html = _read("index.html")
    script = _read("js", "modals.js")
    api = _read("js", "api.js")
    style = _read("css", "style.css")

    assert 'id="entityTags"' in html
    assert "bindTagAutocomplete(byId(\"entityTags\"))" in script
    assert "tagCandidates" in script
    assert 'getTags: function () {\n      return request("/api/tags");' in api
    assert ".tag-suggest {" in style


def test_tag_input_offers_inheritance_scope_toggle():
    """`.ih`/`.iih` 는 접미사를 외워야 쓸 수 있었다 — 자체/1단계/전체 토글로 고른다."""
    script = _read("js", "modals.js")
    style = _read("css", "style.css")

    assert 'var TAG_SCOPE_SUFFIX = { self: "", ih: ".ih", iih: ".iih" };' in script
    assert '["self", "자체"], ["ih", "1단계"], ["iih", "전체"]' in script
    # 토글은 태그 칸 바로 뒤에 붙고, 제안 목록이 열려 있어도 포커스를 뺏지 않는다.
    assert "tagScopeBarFor(input)" in script
    assert 'input.insertAdjacentElement("afterend", tagScopeBar)' in script
    assert "event.preventDefault();\n        chooseTagScope(input, pair[0]);" in script
    # 모달을 닫으면 다음 항목을 위해 자체로 돌아간다.
    assert "tagScopeValue = \"self\";" in script
    assert ".tag-scope {" in style


def test_tag_scope_helpers_match_server_suffixes():
    """접미사 판정·적용은 화면 로직이라 node 로 실제 실행해 확인한다."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node 가 없어 JS 단위 테스트를 건너뜁니다")

    result = subprocess.run(
        [node, os.path.join(ROOT, "tests", "ui_tag_scope.test.js")],
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
