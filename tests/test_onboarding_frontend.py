"""Frontend contract tests for Track C-2 (list bundle) and Track D-1 (onboarding card)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "frontend"


def _read(*parts: str) -> str:
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def test_index_html_has_onboarding_card_and_export_button():
    html = _read("index.html")

    # Onboarding card placed inside #homeWidgets right below #homeStoppedBanner
    widgets_pos = html.index('id="homeWidgets"')
    stopped_pos = html.index('id="homeStoppedBanner"')
    card_pos = html.index('id="homeOnboardingCard"')
    assert widgets_pos < stopped_pos < card_pos

    assert 'class="widget span-full home-onboarding hidden"' in html
    assert "처음이신가요? 10분 시작 가이드" in html
    assert "공식 지원: Twitter · Pixiv · Bluesky · e621 · DCInside" in html
    assert 'id="homeOnboardingDismissBtn"' in html

    for btn_id in (
        "onboardOpenSettingsBtn",
        "onboardOpenProfilesBtn",
        "onboardOpenBulkBtn",
        "onboardOpenDbBtn",
    ):
        assert f'id="{btn_id}"' in html, btn_id

    # Export button lives inside #dbMoreMenu
    menu_start = html.index('id="dbMoreMenu"')
    menu_end = html.index("</div>", menu_start)
    more_menu = html[menu_start:menu_end]
    assert 'id="exportListBtn"' in more_menu
    assert "리스트 내보내기" in more_menu


def test_api_js_exposes_list_bundle_methods():
    script = _read("js", "api.js")
    assert "exportListBundle: function (folderId)" in script
    assert '"/api/lists/export"' in script
    assert 'folder_id=' in script
    assert "importListBundle: function (payload)" in script
    assert 'request("/api/lists/import", { method: "POST", body: payload || {} })' in script


def test_db_js_wires_export_list_button_download():
    script = _read("js", "db.js")
    assert 'byId("exportListBtn")' in script
    assert "window.API.exportListBundle(state.folderId)" in script
    assert 'link.download = "lafhvst-list-v1.json"' in script
    assert "new window.Blob(" in script


def test_modals_js_uses_import_list_bundle_for_json_bundles():
    script = _read("js", "modals.js")
    assert "bulkState.lastPayload && bulkState.lastPayload.bundle" in script
    assert "window.API.importListBundle(" in script
    assert "parent_folder_id: folderId" in script
    assert "queue_now: queueNow" in script
    assert "filteredBundle.sources = filteredSources" in script
    assert "window.API.commitBulkSources(" in script


def test_home_js_onboarding_visibility_dismiss_and_shortcuts():
    script = _read("js", "home.js")
    assert '"lafhvst-onboarding-dismissed"' in script
    assert 'byId("homeOnboardingCard")' in script
    assert "total === 0 && !isOnboardingDismissed()" in script
    assert 'byId("homeOnboardingDismissBtn")' in script
    assert 'localStorage.setItem(ONBOARDING_DISMISSED_KEY, "1")' in script
    assert 'byId("onboardOpenSettingsBtn")' in script
    assert 'openTab("settings")' in script
    assert 'byId("onboardOpenProfilesBtn")' in script
    assert 'openTab("profiles")' in script
    assert 'byId("onboardOpenBulkBtn")' in script
    assert "window.Modals.openBulkAdd(null)" in script
    assert 'byId("onboardOpenDbBtn")' in script
    assert 'openTab("db")' in script


def test_style_css_defines_onboarding_styles():
    css = _read("css", "style.css")
    assert ".home-onboarding" in css
    assert ".home-onboarding-steps" in css
    assert ".home-onboarding-step" in css
