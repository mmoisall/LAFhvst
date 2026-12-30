"""Bulk source listing parsers, previewer, and transactional creator.

Supports three input formats:
- Plain text containing newline/whitespace-separated URLs.
- Netscape Bookmarks HTML (nested ``<DL><DT><H3>`` folders + ``<A HREF>`` links).
- Track C compatible bundle JSON (``{"sources": [...]}``).
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select

from . import artists, kde, models, site_url, source_identity

_WS_SPLIT_RE = re.compile(r"\s+")
_IGNORED_SCHEMES = (
    "javascript:",
    "chrome:",
    "chrome-extension:",
    "about:",
    "file:",
    "data:",
)
_SUPPORTED_SITES = set(site_url.SITE_PATTERNS.keys()) | set(site_url.URL_TEMPLATES.keys())
_LEADING_TRIM = "([<'\""
_TRAILING_TRIM = ",;.'\""
_BRACKET_PAIRS = {")": "(", "]": "[", ">": "<"}


def _trim_url_token(token: str) -> str:
    text = (token or "").strip()
    if not text:
        return ""
    while text and text[0] in _LEADING_TRIM:
        text = text[1:]
    while text:
        ch = text[-1]
        if ch in _TRAILING_TRIM:
            text = text[:-1]
            continue
        if ch in _BRACKET_PAIRS:
            opener = _BRACKET_PAIRS[ch]
            if text.count(ch) > text.count(opener):
                text = text[:-1]
                continue
        break
    return text.strip()


def _is_http_url(url: str) -> bool:
    if not url:
        return False
    low = url.lower()
    if low.startswith(_IGNORED_SCHEMES):
        return False
    parsed = urlparse(url)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _normalize_tags(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(p).strip() for p in raw]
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


def parse_urls_text(text: str | None) -> list[dict]:
    """Split whitespace/newline-separated text into candidate URL dicts."""
    if not text:
        return []
    items: list[dict] = []
    for raw_token in _WS_SPLIT_RE.split(str(text)):
        token = _trim_url_token(raw_token)
        if not token:
            continue
        items.append({"url": token, "name": "", "folder_path": "", "tags": []})
    return items


class _NetscapeBookmarksParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self._folder_stack: list[str] = []
        self._dl_pushed: list[bool] = []
        self._pending_folder: str | None = None
        self._in_h3 = False
        self._h3_buf: list[str] = []
        self._in_a = False
        self._a_href = ""
        self._a_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low_tag = tag.lower()
        if low_tag == "dl":
            if self._pending_folder is not None:
                self._folder_stack.append(self._pending_folder)
                self._pending_folder = None
                self._dl_pushed.append(True)
            else:
                self._dl_pushed.append(False)
        elif low_tag == "h3":
            self._in_h3 = True
            self._h3_buf = []
        elif low_tag == "a":
            self._pending_folder = None
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            self._a_href = attr_map.get("href", "").strip()
            self._a_buf = []
            self._in_a = True

    def handle_endtag(self, tag: str) -> None:
        low_tag = tag.lower()
        if low_tag == "h3" and self._in_h3:
            self._in_h3 = False
            name = "".join(self._h3_buf).strip()
            self._pending_folder = name if name else None
            self._h3_buf = []
        elif low_tag == "a" and self._in_a:
            self._in_a = False
            url = self._a_href.strip()
            title = "".join(self._a_buf).strip()
            self._a_href = ""
            self._a_buf = []
            if not url:
                return
            if url.lower().startswith(_IGNORED_SCHEMES):
                return
            folder_path = "/".join(part for part in self._folder_stack if part)
            self.items.append(
                {
                    "url": url,
                    "name": title,
                    "folder_path": folder_path,
                    "tags": [],
                }
            )
        elif low_tag == "dl":
            self._pending_folder = None
            if self._dl_pushed:
                pushed = self._dl_pushed.pop()
                if pushed and self._folder_stack:
                    self._folder_stack.pop()

    def handle_data(self, data: str) -> None:
        if self._in_h3:
            self._h3_buf.append(data)
        elif self._in_a:
            self._a_buf.append(data)


def parse_bookmarks_html(html: str | None) -> list[dict]:
    """Parse Netscape Bookmarks HTML into ``{url, name, folder_path, tags}`` dicts."""
    if not html:
        return []
    parser = _NetscapeBookmarksParser()
    parser.feed(str(html))
    parser.close()
    return parser.items


def parse_bundle_sources(bundle: dict | None) -> list[dict]:
    """Extract source entries from a Track C compatible bundle dict."""
    if not isinstance(bundle, dict):
        return []
    raw_sources = bundle.get("sources")
    if not isinstance(raw_sources, list):
        return []
    items: list[dict] = []
    for entry in raw_sources:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        site = str(entry.get("site") or "").strip()
        key = str(entry.get("key") or "").strip()
        name = str(entry.get("name") or "").strip()
        folder_path = str(entry.get("folder_path") or "").strip()
        tags = _normalize_tags(entry.get("tags") or entry.get("tag_list"))
        if not url and site and key:
            url = site_url.make_url(site, key) or ""
        items.append(
            {
                "url": url,
                "site": site,
                "key": key,
                "name": name,
                "folder_path": folder_path,
                "tags": tags,
            }
        )
    return items


def _build_existing_index(
    session,
) -> tuple[dict[tuple[str, str], dict], dict[tuple[str, str], dict]]:
    """Load all existing sources once and index by canonical identity keys."""
    primary_map: dict[tuple[str, str], dict] = {}
    match_map: dict[tuple[str, str], dict] = {}
    rows = session.execute(select(models.Source).order_by(models.Source.id)).scalars().all()
    for row in rows:
        info = {
            "id": row.id,
            "site": row.site or "",
            "name": row.name or row.url or "",
        }
        primary = source_identity.canonical_identity(
            row.site, key=row.key, directory_key=row.directory_key, url=row.url
        )
        if primary is not None and primary not in primary_map:
            primary_map[primary] = info
        for mk in source_identity.canonical_identities_for_match(
            row.site, key=row.key, directory_key=row.directory_key, url=row.url
        ):
            if mk not in match_map:
                match_map[mk] = info
    return primary_map, match_map


def _register_source_in_index(
    primary_map: dict[tuple[str, str], dict],
    match_map: dict[tuple[str, str], dict],
    primary: tuple[str, str] | None,
    match_keys: set[tuple[str, str]],
    info: dict,
) -> None:
    if primary is not None and primary not in primary_map:
        primary_map[primary] = info
    for mk in match_keys:
        if mk not in match_map:
            match_map[mk] = info


def _find_in_index(
    primary_map: dict[tuple[str, str], dict],
    match_map: dict[tuple[str, str], dict],
    primary: tuple[str, str] | None,
    match_keys: set[tuple[str, str]],
) -> dict | None:
    if primary is not None and primary in primary_map:
        return primary_map[primary]
    for mk in match_keys:
        if mk in match_map:
            return match_map[mk]
    return None


def _resolve_candidate(raw: dict) -> tuple[dict | None, str]:
    """Validate and resolve a candidate item.

    Returns ``(resolved_dict, "")`` when valid, or ``(None, korean_reason)``
    when invalid.
    """
    url = str(raw.get("url") or "").strip()
    raw_site = str(raw.get("site") or "").strip()
    raw_key = str(raw.get("key") or "").strip()
    raw_name = str(raw.get("name") or "").strip()
    folder_path = str(raw.get("folder_path") or "").strip()
    tags = _normalize_tags(raw.get("tags") or raw.get("tag_list"))

    if not _is_http_url(url):
        return None, "유효한 http(s) URL이 아닙니다."

    inferred_site, inferred_key = site_url.url_to_site_key(url)
    norm_site = source_identity.canonical_site(raw_site or inferred_site, url=url)
    if not norm_site or norm_site not in _SUPPORTED_SITES:
        return None, "지원하지 않는 사이트 URL"

    eff_key = raw_key or inferred_key or ""
    if not eff_key:
        return None, "소스 식별자(키)를 추출할 수 없는 URL"

    canon_id = source_identity.canonical_identity(norm_site, key=eff_key, url=url)
    match_keys = source_identity.canonical_identities_for_match(
        norm_site, key=eff_key, url=url
    )
    if canon_id is None or not match_keys:
        return None, "소스 식별자(키)를 추출할 수 없는 URL"

    canon_key = canon_id[1]
    return (
        {
            "url": url,
            "site": norm_site,
            "key": eff_key,
            "canonical_key": canon_key,
            "name": raw_name or eff_key or canon_key,
            "folder_path": folder_path,
            "tags": tags,
            "canon_id": canon_id,
            "match_keys": match_keys,
        },
        "",
    )


def preview_bulk_sources(
    session,
    *,
    text: str | None = None,
    bookmarks_html: str | None = None,
    bundle: dict | None = None,
) -> dict:
    """Parse, deduplicate, and classify bulk source candidates against DB."""
    candidates: list[dict] = []
    if text:
        candidates.extend(parse_urls_text(text))
    if bookmarks_html:
        candidates.extend(parse_bookmarks_html(bookmarks_html))
    if bundle:
        candidates.extend(parse_bundle_sources(bundle))

    primary_map, match_map = _build_existing_index(session)
    seen_input: set[tuple[str, str]] = set()
    seen_existing_ids: set[int] = set()
    deduped_in_input = 0
    items: list[dict] = []
    counts = {"new": 0, "duplicate": 0, "invalid": 0}

    for raw in candidates:
        resolved, error_reason = _resolve_candidate(raw)
        if resolved is None:
            items.append(
                {
                    "index": len(items),
                    "status": "invalid",
                    "url": str(raw.get("url") or "").strip(),
                    "site": str(raw.get("site") or "").strip(),
                    "key": str(raw.get("key") or "").strip(),
                    "canonical_key": "",
                    "name": str(raw.get("name") or "").strip(),
                    "folder_path": str(raw.get("folder_path") or "").strip(),
                    "tags": _normalize_tags(raw.get("tags") or raw.get("tag_list")),
                    "reason": error_reason,
                    "duplicate_of": None,
                }
            )
            counts["invalid"] += 1
            continue

        match_keys: set[tuple[str, str]] = resolved["match_keys"]
        if match_keys & seen_input:
            deduped_in_input += 1
            continue
        seen_input.update(match_keys)

        duplicate_of = _find_in_index(
            primary_map, match_map, resolved["canon_id"], match_keys
        )
        if duplicate_of is not None:
            if duplicate_of["id"] in seen_existing_ids:
                deduped_in_input += 1
                continue
            seen_existing_ids.add(duplicate_of["id"])
            status = "duplicate"
            reason = "이미 등록된 소스"
            counts["duplicate"] += 1
        else:
            status = "new"
            reason = ""
            counts["new"] += 1

        items.append(
            {
                "index": len(items),
                "status": status,
                "url": resolved["url"],
                "site": resolved["site"],
                "key": resolved["key"],
                "canonical_key": resolved["canonical_key"],
                "name": resolved["name"],
                "folder_path": resolved["folder_path"],
                "tags": resolved["tags"],
                "reason": reason,
                "duplicate_of": duplicate_of,
            }
        )

    return {
        "items": items,
        "counts": {
            "total": len(items),
            "new": counts["new"],
            "duplicate": counts["duplicate"],
            "invalid": counts["invalid"],
            "deduped_in_input": deduped_in_input,
        },
    }


def _create_source_in_txn(
    session,
    *,
    resolved: dict,
    folder_id: int | None,
    tag_list: list[str],
    defaults: dict,
) -> models.Source:
    raw_url = resolved["url"]
    raw_site = resolved["site"]
    raw_key = resolved["key"]
    dir_key = (
        source_identity.canonical_directory_key(
            raw_site,
            key=raw_key,
            url=raw_url,
        )
        or raw_key
    )
    folder_name = source_identity.immutable_folder_name(raw_site, dir_key)
    cyc = int(defaults.get("cyc") or 1)
    source = models.Source(
        name=(resolved["name"] or "").strip() or raw_url,
        url=raw_url,
        folder_id=folder_id,
        site=raw_site,
        key=raw_key,
        directory_key=dir_key,
        folder_name=folder_name,
        config=models._dump_json(defaults.get("config") or {}),
        cyc_option=int(defaults.get("cyc_option") or 0),
        cyc=cyc,
        log_level=defaults.get("log_level") or "INFO",
        tag_list=artists.normalize_tag_list(tag_list),
        memo=None,
        status=models.SOURCE_STATUS_ACTIVE,
        run_status="idle",
        learned_upload_cycle=max(kde.DEFAULT_BASE_CYCLE_MINUTES, cyc * 60),
        upload_time_history="[]",
    )
    session.add(source)
    session.flush()
    artists.sync_source_tags(session, source)
    return source


def commit_bulk_sources(
    session,
    items: list[Any],
    *,
    folder_id: int | None = None,
    tag_list: list[str] | None = None,
) -> dict:
    """Create valid non-duplicate sources in a single atomic transaction."""
    primary_map, match_map = _build_existing_index(session)
    common_tags = _normalize_tags(tag_list)
    defaults = models.item_defaults()

    created_rows: list[models.Source] = []
    skipped: list[dict] = []

    try:
        for raw_item in items or []:
            if hasattr(raw_item, "model_dump"):
                raw = raw_item.model_dump()
            elif isinstance(raw_item, dict):
                raw = raw_item
            else:
                skipped.append({"url": "", "reason": "invalid", "duplicate_of": None})
                continue

            resolved, _error_reason = _resolve_candidate(raw)
            if resolved is None:
                skipped.append(
                    {
                        "url": str(raw.get("url") or "").strip(),
                        "reason": "invalid",
                        "duplicate_of": None,
                    }
                )
                continue

            duplicate_of = _find_in_index(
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

            merged_tags = _normalize_tags(common_tags + resolved["tags"])
            source = _create_source_in_txn(
                session,
                resolved=resolved,
                folder_id=folder_id,
                tag_list=merged_tags,
                defaults=defaults,
            )
            created_rows.append(source)
            _register_source_in_index(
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

    return {
        "created": created,
        "skipped": skipped,
        "counts": {
            "created": len(created),
            "skipped": len(skipped),
        },
    }
