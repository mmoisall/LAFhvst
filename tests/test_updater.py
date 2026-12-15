import os
import zipfile

from core import updater


# --- 버전 ----------------------------------------------------------------

def test_parse_version_basic():
    assert updater.parse_version("v1.2.3") == (1, 2, 3)
    assert updater.parse_version("1.2.3") == (1, 2, 3)
    assert updater.parse_version("LAFhvst 2.10.15 beta") == (2, 10, 15)


def test_parse_version_invalid():
    assert updater.parse_version("") == ()
    assert updater.parse_version(None) == ()
    assert updater.parse_version("no-version-here") == ()
    assert updater.parse_version("1.2") == ()


def test_is_newer():
    assert updater.is_newer("v1.2.4", "1.2.3") is True
    assert updater.is_newer("1.2.3", "v1.2.3") is False
    assert updater.is_newer("v10.0.0", "9.9.9") is True
    assert updater.is_newer("v1.9.9", "1.10.0") is False
    assert updater.is_newer("garbage", "1.2.3") is False
    assert updater.is_newer("v1.2.3", "garbage") is False


def test_current_version_is_string():
    assert isinstance(updater.current_version(), str)
    assert updater.current_version()


# --- 진행 상황 -----------------------------------------------------------

def test_progress_roundtrip():
    updater.set_progress("idle")
    assert updater.get_progress() == {"phase": "idle", "done": 0, "total": 0}
    updater.set_progress("download", 3, 10)
    assert updater.get_progress() == {"phase": "download", "done": 3, "total": 10}
    updater.set_progress("idle")


# --- 확인 ----------------------------------------------------------------

def test_check_for_update_offline(monkeypatch):
    def boom(url, timeout=8):
        raise OSError("offline")

    monkeypatch.setattr(updater, "_http_json", boom)
    result = updater.check_for_update()
    assert result["available"] is False
    assert result["error"]
    assert result["current"] == result["latest"]
    assert result["asset_url"] is None


def test_check_for_update_latest_release(monkeypatch):
    payload = {
        "tag_name": "v9.9.9",
        "html_url": "https://github.com/x/y/releases/v9.9.9",
        "body": "release notes",
        "assets": [
            {"name": "source.zip", "browser_download_url": "https://x/s.zip"},
            {
                "name": "LAFhvst-9.9.9-win64.zip",
                "browser_download_url": "https://x/LAFhvst-9.9.9-win64.zip",
            },
        ],
    }
    monkeypatch.setattr(updater, "_http_json", lambda url, timeout=8: payload)
    result = updater.check_for_update()
    assert result["latest"] == "9.9.9"
    assert result["html_url"].endswith("v9.9.9")
    assert result["notes"] == "release notes"
    assert result["asset_name"] == "LAFhvst-9.9.9-win64.zip"
    assert result["asset_url"].endswith("LAFhvst-9.9.9-win64.zip")
    assert result["available"] is True
    assert result["error"] is None


def test_check_for_update_same_version_not_available(monkeypatch):
    current = updater.current_version()
    payload = {
        "tag_name": "v" + current,
        "assets": [{"name": "LAFhvst-0.0.1-win64.zip", "browser_download_url": "u"}],
    }
    monkeypatch.setattr(updater, "_http_json", lambda url, timeout=8: payload)
    result = updater.check_for_update()
    assert result["available"] is False


def test_check_for_update_without_asset(monkeypatch):
    payload = {"tag_name": "v99.0.0", "assets": []}
    monkeypatch.setattr(updater, "_http_json", lambda url, timeout=8: payload)
    result = updater.check_for_update()
    assert result["asset_url"] is None
    assert result["available"] is False


# --- 스테이징 ------------------------------------------------------------

def _write(path, content=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(content)


def _make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as archive:
        for name in entries:
            archive.writestr(name, b"data")


def test_looks_like_app_dir(tmp_path):
    flat = tmp_path / "flat"
    flat.mkdir()
    assert updater._looks_like_app_dir(str(flat)) is False
    _write(str(flat / "LAFhvst-server.exe"))
    assert updater._looks_like_app_dir(str(flat)) is True


def test_stage_zip_flat_layout(tmp_path):
    zip_path = str(tmp_path / "pkg.zip")
    dest = str(tmp_path / "staged")
    _make_zip(zip_path, ["LAFhvst.exe", "server.py"])
    result = updater.stage_zip(zip_path, dest)
    assert result == dest
    assert os.path.isfile(os.path.join(dest, "LAFhvst.exe"))


def test_stage_zip_nested_layout(tmp_path):
    zip_path = str(tmp_path / "pkg.zip")
    dest = str(tmp_path / "staged")
    _make_zip(zip_path, ["inner/LAFhvst.exe", "inner/README.md", "top.txt"])
    result = updater.stage_zip(zip_path, dest)
    assert result == os.path.join(dest, "inner")
    assert os.path.isfile(os.path.join(result, "LAFhvst.exe"))
    assert os.path.isfile(os.path.join(dest, "top.txt"))


def test_stage_zip_replaces_existing_dir(tmp_path):
    zip_path = str(tmp_path / "pkg.zip")
    dest = str(tmp_path / "staged")
    _write(os.path.join(dest, "stale.txt"), b"old")
    _make_zip(zip_path, ["LAFhvst.exe"])
    result = updater.stage_zip(zip_path, dest)
    assert result == dest
    assert not os.path.exists(os.path.join(dest, "stale.txt"))


# --- 적용 ----------------------------------------------------------------

def test_ps_quote():
    assert updater._ps_quote("plain") == "'plain'"
    assert updater._ps_quote("it's") == "'it''s'"
    assert updater._ps_quote(123) == "'123'"


def test_build_updater_script_contents():
    script = updater._build_updater_script(
        "C:\\stage dir", "C:\\target", "LAFhvst.exe", 4242, ["--minimized", "a'b"]
    )
    assert "$targetPid = 4242" in script
    assert "'C:\\stage dir'" in script
    # 재시작 인자는 파워셸 배열로 인코딩되고 작은따옴표는 이스케이프된다
    assert "$restartArgs = @('--minimized','a''b')" in script
    # 데이터 파일은 교체 대상에서 제외된다
    assert "/XF lafhvst.db lafhvst.db-wal lafhvst.db-shm" in script
    assert "/XD data log" in script
    # 대기 후 교체 후 재시작 후 자기 자신을 삭제한다
    assert "Wait-Process -Id $targetPid -Timeout 180" in script
    assert "robocopy $src $dst" in script
    assert "Join-Path $dst $exe" in script
    assert "Remove-Item -LiteralPath $PSCommandPath -Force" in script


def test_build_updater_script_no_args():
    script = updater._build_updater_script("s", "d", "LAFhvst.exe", 1, None)
    assert "$restartArgs = @()" in script
    assert "if ($argLine)" in script


def test_apply_update_unsupported(monkeypatch):
    monkeypatch.setattr(updater, "is_supported", lambda: False)
    result = updater.apply_update({"asset_url": "https://x/y.zip"})
    assert result["ok"] is False
    assert "패키징" in result["error"]


def test_apply_update_missing_asset(monkeypatch):
    monkeypatch.setattr(updater, "is_supported", lambda: True)
    result = updater.apply_update({})
    assert result["ok"] is False
    assert result["error"]
    assert updater.get_progress()["phase"] == "idle"


def test_apply_update_bad_zip(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "is_supported", lambda: True)
    zip_path = str(tmp_path / "fake.zip")
    _make_zip(zip_path, ["not-an-app.txt"])
    monkeypatch.setattr(updater, "download_release", lambda url, dest, progress=None: zip_path)
    monkeypatch.setattr(updater, "current_exe_name", lambda: "LAFhvst.exe")
    result = updater.apply_update({"asset_url": "https://x/y.zip"})
    assert result["ok"] is False
    assert updater.get_progress()["phase"] == "error"
    updater.set_progress("idle")


def test_download_release_streams_to_file(monkeypatch, tmp_path):
    class FakeResponse:
        headers = {"Content-Length": "6"}

        def __init__(self):
            self.chunks = [b"abc", b"def"]
            self.read = lambda size=-1: self.chunks.pop(0) if self.chunks else b""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    seen = {}

    def fake_urlopen(request, timeout=0):
        seen["url"] = request.full_url
        seen["ua"] = request.headers.get("User-agent")
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    progress_calls = []
    target = updater.download_release(
        "https://example.com/LAFhvst-1.0.0-win64.zip",
        str(tmp_path),
        progress=lambda done, total: progress_calls.append((done, total)),
    )
    assert seen["url"].endswith("LAFhvst-1.0.0-win64.zip")
    assert seen["ua"] == updater.USER_AGENT
    assert target.endswith("LAFhvst-1.0.0-win64.zip")
    with open(target, "rb") as handle:
        assert handle.read() == b"abcdef"
    assert progress_calls == [(3, 6), (6, 6)]
