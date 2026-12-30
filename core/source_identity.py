"""Single canonical source identity and immutable folder naming helpers.

This module depends only on the standard library plus ``core.site_url``,
``core.twitter_keys``, and ``core.utils.sanitize_component``.
"""

from __future__ import annotations

import re
from urllib.parse import unquote_plus, urlparse

from . import site_url, twitter_keys, utils

_EXTRA_SITE_ALIASES: dict[str, str] = {
    "e926": "e621",
    "e926.net": "e621",
    "e621.net": "e621",
}

_WS_RE = re.compile(r"\s+")
_PIXIV_USER_RE = re.compile(r"(?:users/|member\.php\?[^#]*\bid=)(\d+)", re.IGNORECASE)
_KEMONO_USER_PATH_RE = re.compile(r"^([a-z0-9_-]+/user/[^/?#]+)", re.IGNORECASE)
_BLUESKY_HANDLE_SUFFIX = ".bsky.social"
_BLUESKY_PROFILE_RE = re.compile(r"bsky\.app/profile/([^/?#]+)", re.IGNORECASE)


def canonical_site(site: str | None, url: str | None = None) -> str:
    """Normalize site using ``site_url.normalize_site``; if empty, infer from ``url``."""
    raw = site_url.normalize_site(site)
    raw = _EXTRA_SITE_ALIASES.get(raw, raw)
    if not raw and url:
        inferred, _ = site_url.url_to_site_key(url)
        raw = site_url.normalize_site(inferred)
        raw = _EXTRA_SITE_ALIASES.get(raw, raw)
    return raw


def _clean_generic(value: str | None) -> str:
    return str(value or "").strip().lstrip("@").rstrip("/").lower()


def _extract_url_key(norm_site: str, url: str | None) -> str | None:
    text = (url or "").strip()
    if not text:
        return None
    if norm_site == "kemono":
        parsed = urlparse(text if "://" in text else "https://" + text)
        path = (parsed.path or "").strip().strip("/")
        if not path:
            return None
        match = _KEMONO_USER_PATH_RE.match(path)
        return (match.group(1) if match else path).lower()
    if norm_site == "bluesky":
        match = _BLUESKY_PROFILE_RE.search(text)
        if match:
            return match.group(1).strip().lstrip("@").rstrip("/").lower()
    if norm_site == "e621":
        parsed = urlparse(text if "://" in text else "https://" + text)
        query = parsed.query or ""
        if query:
            for part in query.split("&"):
                if part.lower().startswith("tags="):
                    return part[5:]
    inferred_site, inferred_key = site_url.url_to_site_key(text)
    if inferred_key:
        if not norm_site or canonical_site(inferred_site) == norm_site:
            return inferred_key
    return None


def _normalize_pixiv(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    match = _PIXIV_USER_RE.search(text)
    if match:
        return match.group(1)
    cleaned = _clean_generic(text)
    return cleaned


def _normalize_bluesky(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    match = _BLUESKY_PROFILE_RE.search(text)
    if match:
        text = match.group(1)
    return _clean_generic(text)


def _normalize_e621(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    decoded = unquote_plus(text).strip().rstrip("/").lower()
    return _WS_RE.sub(" ", decoded)


def _normalize_kemono(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" in text:
        parsed = urlparse(text)
        path = (parsed.path or "").strip().strip("/")
    else:
        path = text.split("?", 1)[0].split("#", 1)[0].strip().strip("/")
    if not path:
        return ""
    match = _KEMONO_USER_PATH_RE.match(path)
    return (match.group(1) if match else path).lower()


def _normalize_dcinside(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" in text or "dcinside.com" in text.lower():
        _, extracted = site_url.url_to_site_key(text)
        if extracted:
            return _clean_generic(extracted)
    return _clean_generic(text)


def _normalize_for_site(norm_site: str, value: str | None) -> str:
    if not value:
        return ""
    if norm_site == "pixiv":
        return _normalize_pixiv(value)
    if norm_site == "bluesky":
        return _normalize_bluesky(value)
    if norm_site == "e621":
        return _normalize_e621(value)
    if norm_site == "kemono":
        return _normalize_kemono(value)
    if norm_site == "dcinside":
        return _normalize_dcinside(value)
    return _clean_generic(value)


def canonical_key(
    site: str | None,
    key: str | None = None,
    directory_key: str | None = None,
    url: str | None = None,
) -> str | None:
    """Return canonical lowercase/normalized key for matching and dedup."""
    norm_site = canonical_site(site, url)
    url_key = _extract_url_key(norm_site, url) if url else None

    if norm_site == "twitter":
        first_handle: str | None = None
        for candidate in (directory_key, key, url_key):
            if not candidate:
                continue
            handle, user_id = twitter_keys.parse_key(str(candidate))
            if user_id:
                return user_id
            if handle and first_handle is None:
                cleaned = _clean_generic(handle)
                if cleaned:
                    first_handle = cleaned
        return first_handle

    for candidate in (key, directory_key, url_key):
        normalized = _normalize_for_site(norm_site, candidate)
        if normalized:
            return normalized
    return None


def canonical_identity(
    site: str | None,
    key: str | None = None,
    directory_key: str | None = None,
    url: str | None = None,
) -> tuple[str, str] | None:
    """Return ``(canonical_site, canonical_key)`` or ``None`` if unidentifiable."""
    norm_site = canonical_site(site, url)
    norm_key = canonical_key(norm_site, key=key, directory_key=directory_key, url=url)
    if not norm_site or not norm_key:
        return None
    return (norm_site, norm_key)


def canonical_identities_for_match(
    site: str | None,
    key: str | None = None,
    directory_key: str | None = None,
    url: str | None = None,
) -> set[tuple[str, str]]:
    """Return all valid ``(site, key)`` match keys for cross-format matching.

    For Twitter with ``handle(id)``, includes both ``('twitter', '<id>')`` and
    ``('twitter', '<handle_lower>')`` so a handle-only remote/local source still
    matches an id-enriched source.
    """
    norm_site = canonical_site(site, url)
    if not norm_site:
        return set()

    url_key = _extract_url_key(norm_site, url) if url else None
    results: set[tuple[str, str]] = set()

    if norm_site == "twitter":
        for candidate in (directory_key, key, url_key):
            if not candidate:
                continue
            handle, user_id = twitter_keys.parse_key(str(candidate))
            if user_id:
                results.add(("twitter", user_id))
            if handle:
                cleaned = _clean_generic(handle)
                if cleaned:
                    results.add(("twitter", cleaned))
        return results

    primary = canonical_identity(norm_site, key=key, directory_key=directory_key, url=url)
    if primary is not None:
        results.add(primary)

    for candidate in (key, directory_key, url_key):
        normalized = _normalize_for_site(norm_site, candidate)
        if not normalized:
            continue
        results.add((norm_site, normalized))
        if norm_site == "bluesky" and normalized.endswith(_BLUESKY_HANDLE_SUFFIX):
            short = normalized[: -len(_BLUESKY_HANDLE_SUFFIX)]
            if short:
                results.add((norm_site, short))
    return results


def canonical_directory_key(
    site: str | None,
    key: str | None = None,
    directory_key: str | None = None,
    url: str | None = None,
) -> str | None:
    """Non-empty stable ``directory_key`` for ``Source.directory_key``.

    Preserves existing non-empty ``directory_key`` (except twitter prefers the
    numeric user id when known); otherwise derives from ``canonical_key(...)``.
    """
    norm_site = canonical_site(site, url)
    existing = str(directory_key or "").strip()

    if norm_site == "twitter":
        for candidate in (existing, key, _extract_url_key(norm_site, url) if url else None):
            if not candidate:
                continue
            _handle, user_id = twitter_keys.parse_key(str(candidate))
            if user_id:
                return user_id
        if existing:
            return existing
        return canonical_key(norm_site, key=key, directory_key=directory_key, url=url)

    if existing:
        return existing
    return canonical_key(norm_site, key=key, directory_key=directory_key, url=url)


def immutable_folder_name(site: str | None, directory_key: str | None) -> str | None:
    """Return immutable default folder name ``<site> - <directory_key>`` for non-twitter sites.

    Returns ``None`` for twitter/x (which always uses ``twitter_directory_name``)
    or when either component is missing.
    """
    norm_site = canonical_site(site)
    raw_dir_key = str(directory_key or "").strip()
    if not norm_site or norm_site == "twitter" or not raw_dir_key:
        return None
    site_part = utils.sanitize_component(norm_site, 40)
    key_part = utils.sanitize_component(raw_dir_key, 40)
    return "%s - %s" % (site_part, key_part)
