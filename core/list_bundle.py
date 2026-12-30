"""Privacy-safe listing bundle export and import (schema v1).

This module implements strict whitelist serialization so exported JSON files
never leak credentials, profiles, cookies, tokens, remote pairing keys, local
absolute paths, config blobs, private memos, error logs, or status reasons.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select

from . import artists, bulk_listing, models, site_url, source_identity, version

SCHEMA_VERSION = 1


def _split_tags(raw: Any) -> list[str]:
    """Normalize stored or input tags into a deduplicated list of strings."""
    if not raw:
        return []
    if isinstance(raw, str):
        parts = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(part).strip() for part in raw]
    else:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for part in parts:
        if not part:
            continue
        key = part.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(part)
    return result


def _parse_folder_path(raw: Any) -> list[str]:
    """Split a '/'-delimited relative folder path into clean segment names."""
    text = str(raw or "").strip().replace("\\", "/")
    if not text:
        return []
    parts: list[str] = []
    for raw_part in text.split("/"):
        part = raw_part.strip()
        if not part or part in (".", ".."):
            continue
        parts.append(part)
    return parts


def _build_folder_path_map(
    folders: list[models.Folder],
    root_folder_id: int | None = None,
) -> dict[int, str]:
    """Return ``{folder_id: relative_path}`` for all exported folders.

    When ``root_folder_id`` is provided, only that folder and its descendants
    are included, and paths start with the selected folder's name.
    """
    by_id: dict[int, models.Folder] = {folder.id: folder for folder in folders}
    children_by_parent: dict[int | None, list[models.Folder]] = {}
    for folder in folders:
        children_by_parent.setdefault(folder.parent_id, []).append(folder)

    if root_folder_id is not None:
        if root_folder_id not in by_id:
            raise ValueError("folder not found")
        paths: dict[int, str] = {}
        root_folder = by_id[root_folder_id]
        root_name = (root_folder.name or "").strip()
        stack: list[tuple[models.Folder, str]] = [(root_folder, root_name)]
        visited: set[int] = set()
        while stack:
            current, current_path = stack.pop()
            if current.id in visited:
                continue
            visited.add(current.id)
            paths[current.id] = current_path
            for child in children_by_parent.get(current.id, []):
                child_name = (child.name or "").strip()
                if current_path and child_name:
                    child_path = f"{current_path}/{child_name}"
                else:
                    child_path = child_name or current_path
                stack.append((child, child_path))
        return paths

    # Full-tree export: resolve every folder relative to its top-level root.
    resolved: dict[int, str] = {}
    for folder in folders:
        segments: list[str] = []
        seen: set[int] = set()
        cursor: models.Folder | None = folder
        while cursor is not None and cursor.id not in seen:
            seen.add(cursor.id)
            name = (cursor.name or "").strip()
            if name:
                segments.append(name)
            cursor = by_id.get(cursor.parent_id) if cursor.parent_id is not None else None
        segments.reverse()
        resolved[folder.id] = "/".join(segments)
    return resolved


def export_listing_bundle(session, folder_id: int | None = None) -> dict:
    """Export folders and sources as a privacy-safe schema v1 bundle.

    Strict whitelist keys only:
    - Top level: ``schema_version``, ``app_version``, ``exported_at``, ``folders``, ``sources``
    - Each folder: ``path``, ``tags``
    - Each source: ``site``, ``key``, ``canonical_key``, ``url``, ``name``, ``folder_path``, ``tags``
    """
    all_folders = session.execute(
        select(models.Folder).order_by(models.Folder.id)
    ).scalars().all()
    folder_paths = _build_folder_path_map(all_folders, root_folder_id=folder_id)

    exported_folders: list[dict] = []
    for folder in all_folders:
        if folder.id not in folder_paths:
            continue
        path = folder_paths[folder.id]
        if not path:
            continue
        exported_folders.append(
            {
                "path": path,
                "tags": _split_tags(folder.tag_list),
            }
        )
    exported_folders.sort(key=lambda item: (item["path"].lower(), item["path"]))

    stmt = select(models.Source).order_by(models.Source.id)
    if folder_id is not None:
        stmt = stmt.where(models.Source.folder_id.in_(list(folder_paths.keys())))
    sources = session.execute(stmt).scalars().all()

    exported_sources: list[dict] = []
    for source in sources:
        site = str(source.site or "").strip()
        key = str(source.key or "").strip()
        canon_key = (
            source_identity.canonical_key(
                source.site,
                key=source.key,
                directory_key=source.directory_key,
                url=source.url,
            )
            or ""
        )
        folder_path = folder_paths.get(source.folder_id, "") if source.folder_id is not None else ""
        exported_sources.append(
            {
                "site": site,
                "key": key,
                "canonical_key": canon_key,
                "url": str(source.url or "").strip(),
                "name": str(source.name or "").strip(),
                "folder_path": folder_path,
                "tags": _split_tags(source.tag_list),
            }
        )
    exported_sources.sort(
        key=lambda item: (
            item["folder_path"].lower(),
            item["site"].lower(),
            item["name"].lower(),
            item["key"].lower(),
        )
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "app_version": str(version.__version__),
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "folders": exported_folders,
        "sources": exported_sources,
    }


def _merge_folder_tags(folder: models.Folder, incoming_tags: list[str]) -> None:
    if not incoming_tags:
        return
    existing = _split_tags(folder.tag_list)
    merged = _split_tags(existing + incoming_tags)
    normalized = artists.normalize_tag_list(merged)
    if normalized != (folder.tag_list or ""):
        folder.tag_list = normalized


def import_listing_bundle(
    session,
    bundle: dict,
    *,
    parent_folder_id: int | None = None,
) -> dict:
    """Restore folder tree and create non-duplicate sources atomically.

    Reuses Track B's ``bulk_listing`` / ``source_identity`` pipeline for
    validation, deduplication, immutable ``folder_name``, and tag syncing.
    """
    if not isinstance(bundle, dict):
        raise ValueError("bundle must be a JSON object")

    if "schema_version" in bundle and bundle["schema_version"] is not None:
        raw_version = bundle["schema_version"]
        if isinstance(raw_version, bool) or raw_version != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version: {raw_version!r}")

    raw_folders = bundle.get("folders")
    if raw_folders is None:
        raw_folders = []
    if not isinstance(raw_folders, list):
        raise ValueError("bundle.folders must be a list")

    raw_sources = bundle.get("sources")
    if raw_sources is None:
        raw_sources = []
    if not isinstance(raw_sources, list):
        raise ValueError("bundle.sources must be a list")

    if parent_folder_id is not None:
        parent_folder = session.get(models.Folder, parent_folder_id)
        if parent_folder is None:
            raise ValueError("parent folder not found")

    defaults = models.item_defaults()
    existing_folders = session.execute(
        select(models.Folder).order_by(models.Folder.id)
    ).scalars().all()
    folder_by_key: dict[tuple[int | None, str], models.Folder] = {}
    for folder in existing_folders:
        key = (folder.parent_id, (folder.name or "").strip())
        if key not in folder_by_key:
            folder_by_key[key] = folder

    created_folder_ids: set[int] = set()
    reused_folder_ids: set[int] = set()

    def _ensure_folder_path(
        raw_path: Any,
        leaf_tags: list[str] | None = None,
    ) -> int | None:
        segments = _parse_folder_path(raw_path)
        if not segments:
            return parent_folder_id
        current_parent_id = parent_folder_id
        current_folder: models.Folder | None = None
        for idx, segment in enumerate(segments):
            is_leaf = idx == len(segments) - 1
            key = (current_parent_id, segment)
            existing = folder_by_key.get(key)
            if existing is not None:
                current_folder = existing
                if existing.id not in created_folder_ids:
                    reused_folder_ids.add(existing.id)
                if is_leaf and leaf_tags:
                    _merge_folder_tags(existing, leaf_tags)
            else:
                tag_str = (
                    artists.normalize_tag_list(_split_tags(leaf_tags))
                    if is_leaf and leaf_tags
                    else ""
                )
                current_folder = models.Folder(
                    name=segment,
                    parent_id=current_parent_id,
                    config="{}",
                    cyc_option=int(defaults.get("cyc_option") or 0),
                    cyc=int(defaults.get("cyc") or 1),
                    log_level=defaults.get("log_level") or "INFO",
                    tag_list=tag_str,
                    memo=None,
                )
                session.add(current_folder)
                session.flush()
                folder_by_key[key] = current_folder
                created_folder_ids.add(current_folder.id)
            current_parent_id = current_folder.id
        return current_folder.id if current_folder is not None else parent_folder_id

    primary_map, match_map = bulk_listing._build_existing_index(session)
    created_rows: list[models.Source] = []
    skipped: list[dict] = []

    try:
        for entry in raw_folders:
            if not isinstance(entry, dict):
                continue
            path = entry.get("path")
            tags = _split_tags(entry.get("tags") or entry.get("tag_list"))
            _ensure_folder_path(path, tags)

        for entry in raw_sources:
            if not isinstance(entry, dict):
                skipped.append({"url": "", "reason": "invalid", "duplicate_of": None})
                continue

            site = str(entry.get("site") or "").strip()
            key = str(entry.get("key") or "").strip()
            url = str(entry.get("url") or "").strip()
            if not url and site and key:
                url = site_url.make_url(site, key) or ""

            candidate = {
                "url": url,
                "site": site,
                "key": key,
                "name": str(entry.get("name") or "").strip(),
                "folder_path": str(entry.get("folder_path") or "").strip(),
                "tags": bulk_listing._normalize_tags(
                    entry.get("tags") or entry.get("tag_list")
                ),
            }

            resolved, _error_reason = bulk_listing._resolve_candidate(candidate)
            if resolved is None:
                skipped.append(
                    {
                        "url": url,
                        "reason": "invalid",
                        "duplicate_of": None,
                    }
                )
                continue

            duplicate_of = bulk_listing._find_in_index(
                primary_map, match_map, resolved["canon_id"], resolved["match_keys"]
            )
            if duplicate_of is not None:
                skipped.append(
                    {
                        "url": resolved["url"],
                        "reason": "duplicate",
                        "duplicate_of": duplicate_of,
                    }
                )
                continue

            target_folder_id = _ensure_folder_path(resolved["folder_path"])
            source = bulk_listing._create_source_in_txn(
                session,
                resolved=resolved,
                folder_id=target_folder_id,
                tag_list=resolved["tags"],
                defaults=defaults,
            )
            created_rows.append(source)
            bulk_listing._register_source_in_index(
                primary_map,
                match_map,
                resolved["canon_id"],
                resolved["match_keys"],
                {
                    "id": source.id,
                    "site": source.site or "",
                    "name": source.name or source.url or "",
                },
            )

        session.commit()
    except Exception:
        session.rollback()
        raise

    created: list[dict] = []
    for row in created_rows:
        session.refresh(row)
        created.append(models.source_to_dict(session, row))

    folders_created = len(created_folder_ids)
    folders_reused = len(reused_folder_ids)
    return {
        "folders_created": folders_created,
        "folders_reused": folders_reused,
        "created": created,
        "skipped": skipped,
        "counts": {
            "created": len(created),
            "skipped": len(skipped),
            "folders_created": folders_created,
            "folders_reused": folders_reused,
        },
    }
