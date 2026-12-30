"""Resolve local Harvester folders into LAF Gallery network deep links.

Used by remote Android phone browsers (over Tailscale or relay) when the user
clicks "Open folder" so the folder opens directly in the LAF Gallery app's
registered network storage instead of trying to launch Windows Explorer on the PC.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import socket
import subprocess
import time
from ctypes import wintypes
from urllib.parse import quote, urlencode

from . import utils

_CACHE_TTL_SECONDS = 60.0
_shares_cache: tuple[float, list[tuple[str, str]]] | None = None
_tailscale_cache: tuple[float, list[str]] | None = None


def _enum_smb_shares_win32() -> list[tuple[str, str]]:
    """Query local Windows SMB shares via netapi32.NetShareEnum (level 2)."""

    class SHARE_INFO_2(ctypes.Structure):
        _fields_ = [
            ("shi2_netname", wintypes.LPWSTR),
            ("shi2_type", wintypes.DWORD),
            ("shi2_remark", wintypes.LPWSTR),
            ("shi2_permissions", wintypes.DWORD),
            ("shi2_max_uses", wintypes.DWORD),
            ("shi2_current_uses", wintypes.DWORD),
            ("shi2_path", wintypes.LPWSTR),
            ("shi2_passwd", wintypes.LPWSTR),
        ]

    netapi32 = ctypes.windll.netapi32
    buf_ptr = ctypes.c_void_p()
    entries_read = wintypes.DWORD(0)
    total_entries = wintypes.DWORD(0)
    resume_handle = wintypes.DWORD(0)

    # MAX_PREFERRED_LENGTH = 0xFFFFFFFF (-1)
    status = netapi32.NetShareEnum(
        None,
        2,
        ctypes.byref(buf_ptr),
        wintypes.DWORD(0xFFFFFFFF),
        ctypes.byref(entries_read),
        ctypes.byref(total_entries),
        ctypes.byref(resume_handle),
    )
    if status != 0:
        raise OSError(f"NetShareEnum failed with code {status}")

    result: list[tuple[str, str]] = []
    try:
        count = int(entries_read.value)
        if count > 0 and buf_ptr.value:
            array_type = SHARE_INFO_2 * count
            entries = ctypes.cast(buf_ptr, ctypes.POINTER(array_type)).contents
            for item in entries:
                name = (item.shi2_netname or "").strip()
                path = (item.shi2_path or "").strip()
                if not name or not path or name.endswith("$"):
                    continue
                result.append((name, os.path.normpath(path)))
    finally:
        if buf_ptr.value:
            netapi32.NetApiBufferFree(buf_ptr)
    return result


def _enum_smb_shares_cli() -> list[tuple[str, str]]:
    """Fallback SMB share enumeration via `net share`."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["net", "share"],
        capture_output=True,
        text=True,
        timeout=3.0,
        creationflags=flags,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        return []
    shares: list[tuple[str, str]] = []
    in_table = False
    for raw_line in proc.stdout.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue
        if set(line.strip()) == {"-"} and len(line.strip()) >= 10:
            in_table = True
            continue
        if not in_table:
            continue
        # Lines look like: "LAF          D:\LAF                          Remark"
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0].strip()
        if not name or name.endswith("$"):
            continue
        # Find the first token that looks like a Windows drive path (e.g. D:\...)
        path = ""
        for idx in range(1, len(parts)):
            tok = parts[idx]
            if len(tok) >= 3 and tok[1] == ":" and tok[2] in ("\\", "/"):
                path = tok
                break
        if path:
            shares.append((name, os.path.normpath(path)))
    return shares


def list_smb_shares(*, force_refresh: bool = False) -> list[tuple[str, str]]:
    """Return non-admin (share_name, local_path) pairs on Windows (60s cached)."""
    global _shares_cache
    if platform.system() != "Windows":
        return []
    now = time.monotonic()
    if not force_refresh and _shares_cache is not None:
        cached_at, cached_shares = _shares_cache
        if now - cached_at < _CACHE_TTL_SECONDS:
            return list(cached_shares)
    shares: list[tuple[str, str]] = []
    try:
        shares = _enum_smb_shares_win32()
    except Exception:
        try:
            shares = _enum_smb_shares_cli()
        except Exception:
            shares = []
    _shares_cache = (now, shares)
    return list(shares)


def _strip_host(raw: str | None) -> str:
    """Normalize a host or Host-header value to lowercase hostname/IP without port."""
    text = (raw or "").strip()
    if not text:
        return ""
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0].strip()
    if text.startswith("["):
        end = text.find("]")
        if end > 1:
            text = text[1:end]
    elif ":" in text:
        text = text.rsplit(":", 1)[0]
    return text.rstrip(".").lower()


def _query_tailscale_hosts() -> list[str]:
    """Return [tailscale_ipv4, magic_dns, hostname] from `tailscale status --json`."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
            creationflags=flags,
            check=False,
        )
    except Exception:
        return []
    if proc.returncode != 0 or not proc.stdout:
        return []
    try:
        data = json.loads(proc.stdout)
    except Exception:
        return []
    self_info = data.get("Self") if isinstance(data, dict) else None
    if not isinstance(self_info, dict):
        return []
    out: list[str] = []
    ips = self_info.get("TailscaleIPs")
    if isinstance(ips, list):
        for ip in ips:
            s = str(ip or "").strip()
            if s and ":" not in s:  # prefer IPv4
                out.append(s.lower())
    dns_name = _strip_host(str(self_info.get("DNSName") or ""))
    if dns_name:
        out.append(dns_name)
    host_name = _strip_host(str(self_info.get("HostName") or ""))
    if host_name:
        out.append(host_name)
    return out


def _cached_tailscale_hosts(*, force_refresh: bool = False) -> list[str]:
    global _tailscale_cache
    now = time.monotonic()
    if not force_refresh and _tailscale_cache is not None:
        cached_at, cached_hosts = _tailscale_cache
        if now - cached_at < _CACHE_TTL_SECONDS:
            return list(cached_hosts)
    hosts = _query_tailscale_hosts()
    _tailscale_cache = (now, hosts)
    return list(hosts)


def collect_host_candidates(
    request_host: str | None = None,
    *,
    force_refresh: bool = False,
) -> list[str]:
    """Return deduplicated lowercase host candidates in priority order."""
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(raw: str | None) -> None:
        host = _strip_host(raw)
        if not host or host in seen:
            return
        if host == "localhost" or utils.is_loopback(host):
            return
        seen.add(host)
        candidates.append(host)

    for item in _cached_tailscale_hosts(force_refresh=force_refresh):
        _add(item)
    try:
        _add(socket.gethostname())
    except Exception:
        pass
    _add(request_host)
    return candidates


def match_smb_share(
    local_path: str,
    shares: list[tuple[str, str]],
) -> tuple[str, str]:
    """Find the longest-prefix SMB share containing `local_path`.

    Returns `(share_name, rel_posix_path)` where `rel_posix_path` uses `/`
    with no leading/trailing slashes. Returns `("", "")` if no share matches.
    """
    if not local_path or not shares:
        return ("", "")
    norm_target = os.path.normpath(local_path)
    case_target = os.path.normcase(norm_target)

    best_share = ""
    best_rel = ""
    best_len = -1

    for share_name, share_root in shares:
        clean_name = (share_name or "").strip()
        if not clean_name or clean_name.endswith("$") or not share_root:
            continue
        norm_root = os.path.normpath(share_root)
        case_root = os.path.normcase(norm_root)
        # Ensure path boundary match so D:\LAF does not match D:\LAF2\foo.
        if case_target == case_root:
            rel = ""
        else:
            prefix = case_root if case_root.endswith(os.sep) else case_root + os.sep
            if not case_target.startswith(prefix):
                continue
            raw_rel = norm_target[len(prefix):] if len(norm_target) >= len(prefix) else ""
            # Recompute cleanly from norm_target preserving original casing.
            root_prefix_len = len(norm_root) if norm_root.endswith(os.sep) else len(norm_root) + 1
            raw_rel = norm_target[root_prefix_len:]
            rel = raw_rel.replace("\\", "/").strip("/")
        if len(case_root) > best_len:
            best_len = len(case_root)
            best_share = clean_name
            best_rel = rel

    return (best_share, best_rel)


def build_laf_gallery_link(
    local_path: str,
    *,
    request_host: str | None = None,
    shares: list[tuple[str, str]] | None = None,
    hosts: list[str] | None = None,
) -> dict:
    """Resolve `local_path` into a LAF Gallery deep-link payload."""
    norm_path = os.path.normpath(local_path) if local_path else ""
    share_list = list_smb_shares() if shares is None else shares
    host_list = collect_host_candidates(request_host) if hosts is None else list(hosts)
    share_name, subpath = match_smb_share(norm_path, share_list)

    deep_link: str | None = None
    if host_list:
        params: list[tuple[str, str]] = [("hosts", ",".join(host_list))]
        if share_name:
            params.append(("share", share_name))
        if subpath:
            params.append(("path", subpath))
        deep_link = "lafgallery://open-network?" + urlencode(params, quote_via=quote)

    return {
        "path": norm_path,
        "share": share_name,
        "subpath": subpath,
        "hosts": host_list,
        "deep_link": deep_link,
    }
