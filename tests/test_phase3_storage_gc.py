"""Phase 3 Worker 1: 저장공간 GC & DB 유지보수 회귀 테스트.

- `core/storage_gc.py`: prune_thumbnails / prune_browser_caches / prune_db_backups
- `core/database.py`: 인덱스 추가, site 소문자 보정, prune_history / checkpoint_wal / maintain 연동
- `core/alt_paths.py`: _same_content 의 os.path.samefile() 단축 경로
- `core/peer_sync.py`: iter_entries() 에서 .metadata/_media_json/ 제외
- `server.py`: lifespan 기동/종료 연동 + POST /api/maintenance/prune-caches

주의: `server` 를 모듈 최상단에서 import 하면 conftest.py 가 LAF_DB_PATH 를
설정하기 전에 실제 lafhvst.db 를 건드린다. server import 는 테스트 함수 내부에서 한다.
"""

import os
import time
from datetime import datetime, timedelta

import pytest

from core import alt_paths, database, peer_sync, storage_gc, utils


# ---------------------------------------------------------------- storage_gc


def test_prune_thumbnails_removes_expired(tmp_path):
    """TTL 을 지난 썸네일은 삭제된다."""
    thumb_dir = tmp_path / "thumbs"
    thumb_dir.mkdir()
    old = thumb_dir / "old.jpg"
    old.write_bytes(b"x" * 100)
    # mtime 을 61일 전으로 설정
    old_time = time.time() - 61 * 24 * 3600
    os.utime(str(old), (old_time, old_time))
    new = thumb_dir / "new.jpg"
    new.write_bytes(b"y" * 100)

    result = storage_gc.prune_thumbnails(
        str(thumb_dir), max_bytes=10 * 1024 * 1024, max_age_days=60
    )

    assert result["removed"] == 1
    assert not old.exists()
    assert new.exists()


def test_prune_thumbnails_evicts_lru_when_over_limit(tmp_path):
    """용량 상한을 넘으면 가장 오래된 파일부터 삭제된다."""
    thumb_dir = tmp_path / "thumbs"
    thumb_dir.mkdir()
    # 3개 파일, 각각 100바이트 (총 300바이트)
    for i in range(3):
        f = thumb_dir / ("f%d.jpg" % i)
        f.write_bytes(b"x" * 100)
        # atime 을 달리 설정 (i=0 이 가장 오래됨)
        t = time.time() - (3 - i) * 1000
        os.utime(str(f), (t, t))

    # max_bytes=150 → 300바이트에서 150 이하로 만들려면 2개 삭제 필요 (300→200→100)
    result = storage_gc.prune_thumbnails(
        str(thumb_dir), max_bytes=150, max_age_days=3650
    )

    assert result["removed"] == 2
    assert result["remaining_files"] == 1
    assert result["remaining_bytes"] == 100


def test_prune_thumbnails_empty_dir(tmp_path):
    result = storage_gc.prune_thumbnails(str(tmp_path / "nonexistent"))
    assert result == {
        "removed": 0,
        "reclaimed_bytes": 0,
        "remaining_files": 0,
        "remaining_bytes": 0,
    }


def test_prune_browser_caches_removes_only_cache_dirs(tmp_path):
    """캐시 디렉터리만 삭제되고 쿠키·스토리지 등은 남는다."""
    data_dir = tmp_path / "data"
    profile = data_dir / "profiles" / "prof_1"
    profile.mkdir(parents=True)

    # 캐시 디렉터리 (삭제 대상)
    cache = profile / "Cache"
    cache.mkdir()
    (cache / "data.bin").write_bytes(b"cache")

    code_cache = profile / "Code Cache"
    code_cache.mkdir()
    (code_cache / "data.bin").write_bytes(b"code")

    # 보호 대상 (절대 삭제하면 안 됨)
    cookies = profile / "Cookies"
    cookies.mkdir()
    (cookies / "Cookies").write_bytes(b"cookie")

    local_storage = profile / "Local Storage"
    local_storage.mkdir()
    (local_storage / "leveldb").mkdir()

    indexeddb = profile / "IndexedDB"
    indexeddb.mkdir()

    login_data = profile / "Login Data"
    login_data.write_bytes(b"login")

    cookies_txt = profile / "cookies.txt"
    cookies_txt.write_text("cookie")

    session_json = profile / "session_cookies.json"
    session_json.write_text("{}")

    result = storage_gc.prune_browser_caches(str(data_dir))

    assert result["removed_dirs"] == 2  # Cache, Code Cache
    assert not cache.exists()
    assert not code_cache.exists()
    # 보호 대상은 모두 남아 있어야 함
    assert cookies.exists()
    assert local_storage.exists()
    assert indexeddb.exists()
    assert login_data.exists()
    assert cookies_txt.exists()
    assert session_json.exists()


def test_prune_browser_caches_watcher_dir(tmp_path):
    """data/watcher 아래에서도 캐시가 정리된다."""
    data_dir = tmp_path / "data"
    watcher = data_dir / "watcher" / "prof_w"
    watcher.mkdir(parents=True)
    cache = watcher / "GPUCache"
    cache.mkdir()
    (cache / "data.bin").write_bytes(b"gpu")

    result = storage_gc.prune_browser_caches(str(data_dir))

    assert result["removed_dirs"] == 1
    assert not cache.exists()


def test_prune_browser_caches_protected_names_not_touched(tmp_path):
    """보호 목록에 있는 디렉터리 이름은 캐시처럼 보여도 삭제하지 않는다."""
    data_dir = tmp_path / "data"
    profile = data_dir / "profiles" / "prof_1"
    profile.mkdir(parents=True)

    # "Cache"처럼 보이지만 보호 이름과 충돌하는 경우
    # (실제 Chromium 에서는 "Cache"가 캐시이므로 삭제 대상)
    # 하지만 "Local Storage" 같은 이름은 절대 삭제하면 안 됨
    protected = profile / "Local Storage"
    protected.mkdir()
    (protected / "data").write_bytes(b"x")

    result = storage_gc.prune_browser_caches(str(data_dir))

    assert protected.exists()
    assert result["removed_dirs"] == 0


def test_prune_db_backups_keeps_newest(tmp_path):
    """최신 keep 개만 남기고 나머지는 삭제."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    for i in range(7):
        f = backup_dir / ("lafhvst.db.before-%d.db" % i)
        f.write_bytes(b"x" * 10)
        # mtime 을 다르게 설정 (i=6 이 최신)
        t = time.time() - (6 - i) * 1000
        os.utime(str(f), (t, t))

    result = storage_gc.prune_db_backups(str(backup_dir), keep=3)

    assert result["removed"] == 4
    assert result["kept"] == 3
    remaining = sorted(os.listdir(str(backup_dir)))
    assert len(remaining) == 3
    # 최신 3개가 남아야 함
    assert "lafhvst.db.before-6.db" in remaining
    assert "lafhvst.db.before-5.db" in remaining
    assert "lafhvst.db.before-4.db" in remaining


def test_prune_db_backups_empty_dir(tmp_path):
    result = storage_gc.prune_db_backups(str(tmp_path / "nonexistent"))
    assert result == {"removed": 0, "reclaimed_bytes": 0, "kept": 0}


# ---------------------------------------------------------------- database


def test_new_indexes_exist():
    """새로 추가한 인덱스가 _INDEXES 에 등록되어 있다."""
    names = {name for name, _table, _spec in database._INDEXES}
    assert "ix_post_index_site_posted" in names
    assert "ix_agent_journal_profile_id" in names


def test_prune_history_keeps_open_errors():
    """open 상태의 오류 로그는 절대 삭제되지 않는다."""
    session = database.get_session()
    try:
        from core import models

        # open 상태 오류 로그 생성
        old_date = datetime.now() - timedelta(days=60)
        log = models.GdlErrorLog(
            level="ERROR",
            category="network",
            scope="source",
            status="open",
            message="test open error",
            last_at=old_date,
            created_at=old_date,
        )
        session.add(log)
        session.commit()
        log_id = log.id

        result = database.prune_history(error_days=30)

        # open 상태는 삭제되지 않음
        remaining = session.get(models.GdlErrorLog, log_id)
        assert remaining is not None
        assert remaining.status == "open"
    finally:
        session.close()


def test_prune_history_deletes_resolved_old_errors():
    """resolved 상태이고 오래된 오류 로그는 삭제된다."""
    session = database.get_session()
    try:
        from core import models

        old_date = datetime.now() - timedelta(days=60)
        log = models.GdlErrorLog(
            level="ERROR",
            category="network",
            scope="source",
            status="resolved",
            message="test resolved error",
            resolved_at=old_date,
            last_at=old_date,
            created_at=old_date,
        )
        session.add(log)
        session.commit()
        log_id = log.id

        result = database.prune_history(error_days=30)

        assert result["gdl_error_logs"] >= 1
        # 세션을 expire 해서 identity map 캐시를 지운다
        session.expire_all()
        remaining = session.get(models.GdlErrorLog, log_id)
        assert remaining is None
    finally:
        session.close()


def test_prune_history_keeps_recent_run_history():
    """최신 min_runs_keep 건의 run_history 는 삭제되지 않는다."""
    session = database.get_session()
    try:
        from core import models

        # 최근 5건 생성
        now = datetime.now()
        ids = []
        for i in range(5):
            row = models.RunHistory(
                site="test",
                name="test",
                status="ok",
                started_at=now - timedelta(hours=i),
                finished_at=now - timedelta(hours=i),
            )
            session.add(row)
            ids.append(row)
        session.commit()

        result = database.prune_history(run_days=90, min_runs_keep=500)

        # min_runs_keep=500 이므로 모두 남아야 함
        for row in ids:
            remaining = session.get(models.RunHistory, row.id)
            assert remaining is not None
    finally:
        session.close()


def test_prune_history_deletes_old_run_history_beyond_keep():
    """오래된 run_history 는 최신 min_runs_keep 건을 넘어가면 삭제된다."""
    session = database.get_session()
    try:
        from core import models

        now = datetime.now()
        # 오래된 행 (91일 전)
        old = models.RunHistory(
            site="test",
            name="old",
            status="ok",
            started_at=now - timedelta(days=91),
            finished_at=now - timedelta(days=91),
        )
        session.add(old)
        session.commit()
        old_id = old.id

        # 최근 행 3건 (min_runs_keep=2 로 설정하면 oldest 1건은 삭제 대상)
        for i in range(3):
            row = models.RunHistory(
                site="test",
                name="recent%d" % i,
                status="ok",
                started_at=now - timedelta(hours=i),
                finished_at=now - timedelta(hours=i),
            )
            session.add(row)
        session.commit()

        result = database.prune_history(run_days=90, min_runs_keep=2)

        # 오래된 행은 삭제되어야 함 (run_days=90 기준)
        session.expire_all()
        remaining = session.get(models.RunHistory, old_id)
        assert remaining is None
    finally:
        session.close()


def test_prune_history_keeps_gone_suspect_unverifiable():
    """gone/suspect/unverifiable 상태의 post_missing 은 절대 삭제되지 않는다."""
    session = database.get_session()
    try:
        from core import models

        old_date = datetime.now() - timedelta(days=120)
        for state in ("gone", "suspect", "unverifiable"):
            row = models.PostMissing(
                site="test",
                post_id="p_" + state,
                state=state,
                last_checked_at=old_date,
                first_seen_at=old_date,
            )
            session.add(row)
        session.commit()

        result = database.prune_history(missing_days=90)

        # 모든 상태가 남아 있어야 함
        remaining = session.query(models.PostMissing).filter(
            models.PostMissing.site == "test"
        ).all()
        states = {r.state for r in remaining}
        assert "gone" in states
        assert "suspect" in states
        assert "unverifiable" in states
    finally:
        session.close()


def test_prune_history_deletes_restored_ignored_old():
    """restored/ignored 상태이고 오래된 post_missing 은 삭제된다."""
    session = database.get_session()
    try:
        from core import models

        old_date = datetime.now() - timedelta(days=120)
        for state in ("restored", "ignored"):
            row = models.PostMissing(
                site="test2",
                post_id="p_" + state,
                state=state,
                last_checked_at=old_date,
                first_seen_at=old_date,
            )
            session.add(row)
        session.commit()

        result = database.prune_history(missing_days=90)

        assert result["post_missing"] >= 2
        remaining = session.query(models.PostMissing).filter(
            models.PostMissing.site == "test2"
        ).all()
        assert len(remaining) == 0
    finally:
        session.close()


def test_checkpoint_wal_returns_bool():
    result = database.checkpoint_wal()
    assert isinstance(result, bool)


def test_maintain_includes_pruned_key():
    result = database.maintain(min_free_pages=10 ** 9)
    assert "pruned" in result
    assert isinstance(result["pruned"], dict)


def test_maintain_without_prune():
    result = database.maintain(min_free_pages=10 ** 9, prune=False)
    assert result["pruned"] == {}


# ---------------------------------------------------------------- alt_paths


def test_same_content_hardlink_shortcut(tmp_path):
    """하드링크로 연결된 파일은 samefile 단축 경로로 True 를 반환한다."""
    src = tmp_path / "src.jpg"
    src.write_bytes(b"same content")
    dst = tmp_path / "dst.jpg"
    try:
        os.link(str(src), str(dst))
    except OSError:
        pytest.skip("하드링크를 지원하지 않는 환경")

    assert alt_paths._same_content(str(src), str(dst)) is True


def test_same_content_different_files():
    """서로 다른 파일은 False."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.jpg")
        b = os.path.join(d, "b.jpg")
        with open(a, "wb") as f:
            f.write(b"AAA")
        with open(b, "wb") as f:
            f.write(b"BBB")
        assert alt_paths._same_content(a, b) is False


# ---------------------------------------------------------------- peer_sync


def test_iter_entries_skips_media_json_backup(tmp_path):
    """.metadata/_media_json/ 아래 파일은 전송 대상에서 제외된다."""
    root = tmp_path / "src"
    (root / ".metadata" / "_media_json").mkdir(parents=True)
    (root / ".metadata" / "a.jpg.json").write_text("{}", encoding="utf-8")
    (root / ".metadata" / "_media_json" / "backup.json").write_text("{}", encoding="utf-8")
    (root / "a.jpg").write_bytes(b"AAA")

    rels = {rel for rel, _kind, _size, _mtime in peer_sync.iter_entries(str(root))}

    assert ".metadata/a.jpg.json" in rels
    assert "a.jpg" in rels
    assert ".metadata/_media_json/backup.json" not in rels


def test_iter_entries_keeps_normal_metadata(tmp_path):
    """일반 .metadata JSON 은 여전히 전송 대상이다."""
    root = tmp_path / "src"
    (root / ".metadata").mkdir(parents=True)
    (root / ".metadata" / "sub" / "b.png.json").mkdir(parents=True)
    (root / ".metadata" / "sub" / "b.png.json" / "data.json").write_text("{}", encoding="utf-8")
    (root / "b.png").write_bytes(b"BBB")

    rels = {rel for rel, _kind, _size, _mtime in peer_sync.iter_entries(str(root))}

    assert "b.png" in rels
    # .metadata 아래의 일반 JSON 은 포함
    assert any(rel.startswith(".metadata/") for rel in rels)


# ---------------------------------------------------------------- server API


def test_prune_caches_endpoint_local_only(local_client, remote_client, tmp_path, monkeypatch):
    """POST /api/maintenance/prune-caches 는 로컬 전용이다."""
    import server

    # 임시 데이터 디렉터리로 monkey-patch
    fake_data = tmp_path / "data"
    (fake_data / "profiles" / "prof_1" / "Cache").mkdir(parents=True)
    (fake_data / "profiles" / "prof_1" / "Cache" / "data.bin").write_bytes(b"cache")
    (fake_data / "thumbnails").mkdir()

    monkeypatch.setattr(server.utils, "project_root", lambda: str(tmp_path))
    monkeypatch.setattr(server, "THUMBNAIL_DIR", str(fake_data / "thumbnails"))

    # 로컬 클라이언트 → 200
    response = local_client.post("/api/maintenance/prune-caches")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert "thumbnails" in body
    assert "browser_caches" in body

    # 원격 클라이언트 → 403
    remote_response = remote_client.post("/api/maintenance/prune-caches")
    assert remote_response.status_code == 403
