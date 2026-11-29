"""Twitter/X key normalization helpers.

Accepted source keys:
    1234567890
    gamou131 / @gamou131
    gamou131(1234567890) / gamou131 (1234567890)

`handle(id)` is the preferred stored form (the hyperlink uses the handle). Older
databases only have a numeric id or a handle; resolve the missing half from the
gallery-dl info JSON or the existing source folder name when possible.
"""

from __future__ import annotations

import json
import os
import re

from . import site_url

HANDLE_ID_RE = re.compile(
    r"^@?(?P<handle>[A-Za-z0-9_]{1,15})\s*\(\s*(?P<id>\d{1,25})\s*\)$"
)
DIR_ID_HANDLE_RE = re.compile(
    r"^twitter - (?P<id>\d+) - (?P<handle>[A-Za-z0-9_]+)(?: -|$)", re.IGNORECASE
)
DIR_HANDLE_RE = re.compile(
    r"^twitter - (?P<handle>[A-Za-z0-9_]+)(?: -|$)", re.IGNORECASE
)


def parse_key(key):
    return site_url.split_twitter_key(key)


def canonical_key(handle, user_id) -> str:
    return site_url.make_twitter_key(handle, user_id)


def _metadata_identity(directory: str):
    for rel in (os.path.join(".metadata", "info.json"), "info.json"):
        path = os.path.join(directory, rel)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            continue
        user = data.get("user") if isinstance(data, dict) else None
        if not isinstance(user, dict):
            user = data.get("author") if isinstance(data, dict) else None
        if not isinstance(user, dict):
            continue
        uid = str(user.get("id") or user.get("id_str") or "").strip()
        name = str(user.get("name") or user.get("screen_name") or "").strip().lstrip("@")
        if uid.isdigit() or name:
            return name or None, uid if uid.isdigit() else None
    return None, None


def _folder_identity(directory: str):
    """Read `twitter - <id> - <handle> ...` from the source or its siblings."""
    parent = os.path.dirname(os.path.abspath(directory))
    try:
        names = [os.path.basename(os.path.abspath(directory))]
        names.extend(os.listdir(parent)[:500])
    except OSError:
        names = [os.path.basename(os.path.abspath(directory))]
    for name in names:
        match = DIR_ID_HANDLE_RE.match(name)
        if match:
            return match.group("handle"), match.group("id")
    for name in names:
        match = DIR_HANDLE_RE.match(name)
        if match:
            return match.group("handle"), None
    return None, None


def resolve_identity(directory: str, key) -> tuple[str | None, str | None]:
    handle, user_id = parse_key(key)
    meta_handle, meta_id = _metadata_identity(directory or "")
    if meta_id and (not user_id or user_id == meta_id):
        user_id = meta_id
        handle = meta_handle or handle
    folder_handle, folder_id = _folder_identity(directory or "")
    if folder_id and (not user_id or user_id == folder_id):
        user_id = folder_id
        # The folder name is historical and may contain the old handle.
        # Metadata is newer, so only fill a missing handle from the folder.
        if not handle:
            handle = folder_handle
    return handle, user_id


def normalize_for_directory(directory: str, key) -> str:
    handle, user_id = resolve_identity(directory or "", key)
    if handle and user_id:
        return canonical_key(handle, user_id)
    return (key or "").strip().lstrip("@")


def directory_candidates(directory_key, key) -> list[str]:
    values = []
    for value in (directory_key, key):
        text = (value or "").strip()
        if text and text not in values:
            values.append(text)
    handle, user_id = parse_key(key)
    for value in (user_id, handle):
        if value and value not in values:
            values.append(value)
    return values
