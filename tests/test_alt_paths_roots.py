"""대체경로(alt/cmb) 루트 해석 규칙 테스트.

아이템 config 의 대체경로 값은 종류별 전역 루트 기준으로 해석된다:

- `default`      → `<루트>/<아이템 폴더명>`
- 상대 경로(`dup`) → `<루트>/dup`
- 절대 경로      → 그대로
- 비움           → `<원본>_alt`/`<원본>_cmb` (루트 미설정과 같은 예전 규칙)
"""

import os

from core import alt_paths


BASE = os.path.join("D:" + os.sep, "LAF", "[HVST]", "[Artist]", "BChalk")
ALT_ROOT = os.path.join("D:" + os.sep, "LAF", "[alt]")
CMB_ROOT = os.path.join("D:" + os.sep, "LAF", "[cmb]")


def test_default_entry_lands_under_root_with_item_name():
    config = {"alt_paths": ["default"]}

    assert alt_paths.resolve_targets(config, BASE, "alt", ALT_ROOT) == [
        os.path.join(ALT_ROOT, "BChalk")
    ]


def test_relative_entry_lands_under_root_as_named_folder():
    config = {"alt_paths": ["dup"]}

    assert alt_paths.resolve_targets(config, BASE, "alt", ALT_ROOT) == [
        os.path.join(ALT_ROOT, "dup")
    ]


def test_absolute_entry_ignores_root():
    external = os.path.join("D:" + os.sep, "special")
    config = {"alt_paths": [external]}

    assert alt_paths.resolve_targets(config, BASE, "alt", ALT_ROOT) == [external]


def test_cmb_kind_uses_cmb_root_and_suffix():
    config = {"cmb_paths": ["default", "dup"]}

    assert alt_paths.resolve_targets(config, BASE, "cmb", CMB_ROOT) == [
        os.path.join(CMB_ROOT, "BChalk"),
        os.path.join(CMB_ROOT, "dup"),
    ]


def test_empty_entry_list_keeps_derived_suffix():
    """경로를 지정하지 않은 아이템은 루트 설정과 무관하게 예전 규칙을 유지한다."""
    for kind, suffix in (("alt", "_alt"), ("cmb", "_cmb")):
        resolved = alt_paths.resolve_targets({}, BASE, kind, ALT_ROOT)
        assert resolved == [BASE + suffix]


def test_default_without_root_falls_back_to_derived_suffix():
    config = {"alt_paths": ["default"]}

    assert alt_paths.resolve_targets(config, BASE, "alt", "") == [BASE + "_alt"]


def test_relative_without_root_is_joined_to_original_dir():
    config = {"alt_paths": ["dup"]}

    assert alt_paths.resolve_targets(config, BASE, "alt", "") == [
        os.path.join(BASE, "dup")
    ]


def test_item_name_rename_changes_default_target_only():
    """이름이 바뀌면 default 대상만 새 이름 폴더로 옮겨간다(상대 경로는 그대로)."""
    config = {"alt_paths": ["default", "dup"]}
    renamed = os.path.join("D:" + os.sep, "LAF", "[HVST]", "[Artist]", "BChalk2")

    before = alt_paths.resolve_targets(config, BASE, "alt", ALT_ROOT)
    after = alt_paths.resolve_targets(config, renamed, "alt", ALT_ROOT)

    assert before[0] != after[0]
    assert os.path.basename(after[0]) == "BChalk2"
    assert before[1] == after[1] == os.path.join(ALT_ROOT, "dup")


def test_alt_status_reports_targets_under_configured_root():
    """설정의 루트가 alt-status(동기화 미리보기)까지 전달되는지 확인한다."""
    import server
    from core import models

    root = os.path.join("D:" + os.sep, "LAF", "[alt]")
    snapshot = server.SETTINGS.get("altRootDir")
    session = server.get_session()
    folder = None
    try:
        folder = models.create_folder(
            session, {"name": "alt-root-probe", "config": {"alt_paths": ["default", "dup"]}}
        )
        server.SETTINGS["altRootDir"] = root
        status = server._alt_status_for("folder", folder["id"])
    finally:
        if folder:
            models.delete_folder(session, folder["id"])
        session.close()
        server.SETTINGS["altRootDir"] = snapshot

    item_name = os.path.basename(status["base_dir"])
    assert status["alt_root_dir"] == root
    assert status["alt_targets"] == [
        os.path.join(root, item_name),
        os.path.join(root, "dup"),
    ]
