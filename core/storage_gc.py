"""저장공간 가비지 컬렉션(GC) 모듈.

썸네일 캐시, Chromium 브라우저 프로필 캐시, DB 백업 파일의 수명 관리를 담당한다.
모든 정리 함수는 재생성 가능한 데이터만 삭제하고, 사용자 데이터(쿠키·세션·로컬 스토리지
등)는 절대 건드리지 않는다.
"""

from __future__ import annotations

import os
import shutil
import time

DEFAULT_THUMBNAIL_MAX_BYTES = 300 * 1024 * 1024  # 300 MB
DEFAULT_THUMBNAIL_MAX_AGE_DAYS = 60

# Chromium 이 재생성하는 캐시 디렉터리 이름 목록.
# cookies, Local Storage, Session Storage, IndexedDB, Login Data 등은 절대 포함하지 않는다.
BROWSER_CACHE_DIRNAMES = frozenset({
    "Cache",
    "Code Cache",
    "GPUCache",
    "GrShaderCache",
    "GraphiteDawnCache",
    "ShaderCache",
    "DawnWebGPUCache",
    "DawnGraphiteCache",
    "CacheStorage",
})

# 절대 삭제하면 안 되는 파일/디렉터리 이름(대소문자 무시).
_PROTECTED_NAMES = frozenset({
    "cookies",
    "cookies.txt",
    "login data",
    "local storage",
    "session storage",
    "indexeddb",
    "session_cookies.json",
    "pixiv_refresh_token.txt",
    "preferences",
    "secure preferences",
    "web data",
    "history",
    "network",
})

_PROTECTED_EXTENSIONS = frozenset({".txt", ".json"})


def _dir_size(path: str) -> int:
    """디렉터리 전체 크기(바이트). 실패하면 0."""
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                fp = os.path.join(root, name)
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
    except OSError:
        pass
    return total


def prune_thumbnails(
    thumb_dir: str,
    *,
    max_bytes: int = DEFAULT_THUMBNAIL_MAX_BYTES,
    max_age_days: int = DEFAULT_THUMBNAIL_MAX_AGE_DAYS,
    now: float | None = None,
) -> dict:
    """썸네일 캐시 정리: TTL 만료분 먼저 삭제, 그 후 LRU(atime/mtime) 으로 상한까지.

    반환: {"removed": int, "reclaimed_bytes": int, "remaining_files": int, "remaining_bytes": int}
    """
    moment = float(now if now is not None else time.time())
    result = {
        "removed": 0,
        "reclaimed_bytes": 0,
        "remaining_files": 0,
        "remaining_bytes": 0,
    }
    if not thumb_dir or not os.path.isdir(thumb_dir):
        return result

    max_age_seconds = max_age_days * 24 * 3600
    entries: list[tuple[str, float, int]] = []  # (path, atime, size)

    try:
        names = os.listdir(thumb_dir)
    except OSError:
        return result

    for name in names:
        path = os.path.join(thumb_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            stat = os.stat(path)
        except OSError:
            continue
        size = stat.st_size
        # TTL 만료: 삭제 대상
        if moment - stat.st_mtime > max_age_seconds:
            try:
                os.remove(path)
                result["removed"] += 1
                result["reclaimed_bytes"] += size
            except OSError:
                pass
            continue
        entries.append((path, stat.st_atime, size))

    # 남은 파일 중 LRU 로 상한 초과분 삭제
    total_bytes = sum(size for _path, _atime, size in entries)
    if total_bytes > max_bytes:
        # atime 오름차순(오래된 것부터)
        entries.sort(key=lambda item: item[1])
        for path, _atime, size in entries:
            if total_bytes <= max_bytes:
                break
            try:
                os.remove(path)
                result["removed"] += 1
                result["reclaimed_bytes"] += size
                total_bytes -= size
            except OSError:
                pass

    # 남은 파일 집계
    remaining_files = 0
    remaining_bytes = 0
    try:
        for name in os.listdir(thumb_dir):
            path = os.path.join(thumb_dir, name)
            if os.path.isfile(path):
                remaining_files += 1
                try:
                    remaining_bytes += os.path.getsize(path)
                except OSError:
                    pass
    except OSError:
        pass
    result["remaining_files"] = remaining_files
    result["remaining_bytes"] = remaining_bytes
    return result


def prune_browser_caches(data_dir: str) -> dict:
    """Chromium 브라우저 프로필의 재생성 가능한 캐시 디렉터리만 삭제.

    `data/profiles` 와 `data/watcher` 아래의 프로필 디렉터리에서
    `BROWSER_CACHE_DIRNAMES` 에 포함된 캐시 폴더만 삭제한다.
    쿠키·로컬 스토리지·세션 스토리지·IndexedDB·Login Data·*.txt/*.json 은 절대 삭제하지 않는다.

    반환: {"removed_dirs": int, "reclaimed_bytes": int, "errors": int}
    """
    result = {"removed_dirs": 0, "reclaimed_bytes": 0, "errors": 0}
    if not data_dir or not os.path.isdir(data_dir):
        return result

    roots = [
        os.path.join(data_dir, "profiles"),
        os.path.join(data_dir, "watcher"),
    ]

    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            profile_names = os.listdir(root)
        except OSError:
            result["errors"] += 1
            continue
        for pname in profile_names:
            profile_path = os.path.join(root, pname)
            if not os.path.isdir(profile_path):
                continue
            # 프로필 내부를 순회하며 캐시 디렉터리 찾기
            for dirpath, dirnames, _filenames in os.walk(profile_path):
                # 보호 대상 디렉터리는 순회에서 제외
                dirnames[:] = [
                    d for d in dirnames
                    if d.lower() not in _PROTECTED_NAMES
                ]
                for dname in list(dirnames):
                    if dname not in BROWSER_CACHE_DIRNAMES:
                        continue
                    cache_path = os.path.join(dirpath, dname)
                    size = _dir_size(cache_path)
                    try:
                        shutil.rmtree(cache_path)
                        result["removed_dirs"] += 1
                        result["reclaimed_bytes"] += size
                    except OSError:
                        result["errors"] += 1
                # 캐시 디렉터리를 삭제했으므로 더 이상 순회하지 않도록 제거
                dirnames[:] = [
                    d for d in dirnames if d not in BROWSER_CACHE_DIRNAMES
                ]

    # 최상위(root) 레벨에서도 캐시 디렉터리 확인 (프로필이 아닌 직접 캐시 폴더)
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            if name not in BROWSER_CACHE_DIRNAMES:
                continue
            cache_path = os.path.join(root, name)
            if not os.path.isdir(cache_path):
                continue
            if name.lower() in _PROTECTED_NAMES:
                continue
            size = _dir_size(cache_path)
            try:
                shutil.rmtree(cache_path)
                result["removed_dirs"] += 1
                result["reclaimed_bytes"] += size
            except OSError:
                result["errors"] += 1

    return result


def prune_db_backups(backup_dir: str, *, keep: int = 5) -> dict:
    """DB 백업 파일 정리: 최신 `keep` 개를 남기고 나머지는 삭제.

    `.db` / `.sqlite` 확장자의 백업 파일(`lafhvst.db.before-*` 등)을 대상으로 한다.

    반환: {"removed": int, "reclaimed_bytes": int, "kept": int}
    """
    result = {"removed": 0, "reclaimed_bytes": 0, "kept": 0}
    if not backup_dir or not os.path.isdir(backup_dir):
        return result

    try:
        names = os.listdir(backup_dir)
    except OSError:
        return result

    backups: list[tuple[str, float, int]] = []  # (path, mtime, size)
    for name in names:
        if not (name.endswith(".db") or name.endswith(".sqlite") or ".db.before-" in name or ".sqlite.before-" in name):
            continue
        path = os.path.join(backup_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            stat = os.stat(path)
        except OSError:
            continue
        backups.append((path, stat.st_mtime, stat.st_size))

    # 최신순으로 정렬 (mtime 내림차순)
    backups.sort(key=lambda item: item[1], reverse=True)

    for index, (path, _mtime, size) in enumerate(backups):
        if index < keep:
            result["kept"] += 1
            continue
        try:
            os.remove(path)
            result["removed"] += 1
            result["reclaimed_bytes"] += size
        except OSError:
            pass

    return result
