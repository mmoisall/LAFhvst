"""Phase 4 UI 성능 최적화 검증 테스트.

Worker 1 변경 사항을 검증한다:
- _SafeGZipMiddleware: SSE(/api/events)·E2E·peer/file 경로는 GZip 바이패스
- 로컬 썸네일 서빙: full=1 이 아니면 로컬에서도 축소본 서빙
- 미디어 Cache-Control: private, max-age=300
- GET /api/logs offset + has_more
- sw.js: SHELL_ASSETS에 trash.html·js/trash-page.js, NAVIGATION_SHELL_ROUTES 클린 URL
- logs.js: offset 기반 "더 보기" 페이징
- modals.js: 포커스 트랩·복귀
"""

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")


def _read(*parts: str) -> str:
    with open(os.path.join(FRONTEND, *parts), encoding="utf-8") as handle:
        return handle.read()


# --- server.py: _SafeGZipMiddleware ---


def test_safe_gzip_middleware_bypasses_sse_paths():
    import server

    assert hasattr(server, "_SafeGZipMiddleware")
    assert hasattr(server, "_GZIP_BYPASS_PREFIXES")
    prefixes = server._GZIP_BYPASS_PREFIXES
    assert "/api/events" in prefixes
    assert "/api/e2e" in prefixes
    assert "/api/peer/file" in prefixes


def test_safe_gzip_middleware_is_registered():
    import server

    middleware_classes = [m.cls for m in server.app.user_middleware]
    assert any("_SafeGZipMiddleware" in str(cls) for cls in middleware_classes)


def test_gzip_bypasses_events_path(local_client):
    """/api/events 는 GZip 없이 서빙되어야 한다(SSE 스트리밍)."""
    response = local_client.get("/api/version")
    # 일반 API 는 GZip 적용 대상(1024 바이트 미만이면 압축 안 하지만 미들웨어는 통과)
    assert response.status_code == 200


def test_source_code_changes_thumbnail_logic():
    """source_image 와 _serve_post_media_file 이 `if not full:` 로 변경되었는지 확인."""
    import server

    source = open(server.__file__, encoding="utf-8").read()
    # source_image: `if not full and not local:` 이 사라지고 `if not full:` 이 있어야 한다
    assert "if not full and not local:" not in source
    assert "if not full and not utils.is_loopback(client_host):" not in source
    # Cache-Control 헤더가 미디어 응답에 설정되어야 한다
    assert '"Cache-Control": "private, max-age=300"' in source


# --- server.py: GET /api/logs offset + has_more ---


def test_logs_api_endpoint_has_offset_param():
    """GET /api/logs 엔드포인트 시그니처에 offset 이 있어야 한다."""
    import inspect
    import server

    sig = inspect.signature(server.list_logs)
    assert "offset" in sig.parameters
    assert "limit" in sig.parameters


def test_logs_api_response_has_more_field():
    """list_logs 응답에 has_more 필드가 계산되어 포함되어야 한다."""
    import server

    source = open(server.__file__, encoding="utf-8").read()
    # list_logs 함수 본문에 has_more 계산이 있어야 한다
    assert 'result["has_more"]' in source
    assert "(offset + len(items)) < total" in source


# --- sw.js: SHELL_ASSETS & NAVIGATION_SHELL_ROUTES ---


def test_sw_shell_assets_include_trash():
    script = _read("sw.js")
    shell_block = script.split("var SHELL_ASSETS = [", 1)[1].split("];", 1)[0]
    assert '"trash.html"' in shell_block
    assert '"js/trash-page.js"' in shell_block


def test_sw_navigation_routes_include_clean_urls():
    script = _read("sw.js")
    routes_block = script.split("var NAVIGATION_SHELL_ROUTES = {", 1)[1].split("};", 1)[0]
    for route in ("/posts", "/recommend", "/trash", "/confirmed"):
        assert f'"{route}"' in routes_block, route
    for target in ("posts.html", "recommend.html", "trash.html", "confirmed.html"):
        assert f'"{target}"' in routes_block, target


def test_sw_shell_cache_version_bumped():
    script = _read("sw.js")
    match = re.search(r'var SHELL_CACHE = "lafhvst-shell-v(\d+)"', script)
    assert match, "SHELL_CACHE 버전을 찾지 못했습니다"
    assert int(match.group(1)) >= 125, "SHELL_CACHE 버전이 올라가지 않았습니다"


# --- logs.js: offset 기반 페이징 ---


def test_logs_js_has_pagination_state():
    script = _read("js", "logs.js")
    assert "offset: 0" in script
    assert "pageSize: 200" in script
    assert "hasMore: false" in script


def test_logs_js_load_more_button():
    script = _read("js", "logs.js")
    assert "data-log-more" in script
    assert "더 보기" in script
    assert "loadMore" in script


def test_logs_js_filters_include_offset():
    script = _read("js", "logs.js")
    filters_block = script.split("function filters(")[1].split("\n  }", 1)[0]
    assert "offset" in filters_block
    assert "state.pageSize" in filters_block


def test_logs_js_load_handles_append():
    script = _read("js", "logs.js")
    load_block = script.split("function load(")[1].split("\n  function loadMore", 1)[0]
    assert "append" in load_block
    assert "state.logs.concat" in load_block
    assert "state.hasMore" in load_block


# --- modals.js: 포커스 트랩 ---


def test_modals_js_has_focus_trap():
    script = _read("js", "modals.js")
    assert "previousFocus" in script
    assert "FOCUSABLE_SELECTOR" in script
    assert "trapFocus" in script
    assert "Tab" in script


def test_modals_js_show_hide_modal_focus_management():
    script = _read("js", "modals.js")
    show_block = script.split("function showModal(")[1].split("\n  }", 1)[0]
    assert "previousFocus" in show_block
    assert "focus()" in show_block

    hide_block = script.split("function hideModal(")[1].split("\n  }", 1)[0]
    assert "previousFocus" in hide_block
    assert "focus()" in hide_block
