"""Normalize legacy X/Twitter numeric-user URLs in the local database.

X no longer redirects `x.com/intent/user?user_id=<id>` (and `x.com/<id>` is not a
profile). The canonical profile URL is `https://x.com/i/user/<id>`; a status link
with a numeric author should be `https://x.com/i/web/status/<post>`.

Usage:
    python tools/normalize_twitter_links.py --dry-run
    python tools/normalize_twitter_links.py --apply
"""

from __future__ import annotations

import argparse
import re
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "lafhvst.db"

STATUS_RE = re.compile(
    r"^https?://(?:www\.)?(?:x|twitter)\.com/(\d+)/status/(\d+)",
    re.IGNORECASE,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if not DB.exists():
        print(f"missing database: {DB}", file=sys.stderr)
        return 2

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    source_updates: list[tuple[str, int]] = []
    post_updates: list[tuple[str, int]] = []
    for row in con.execute("SELECT id, site, key, url FROM sources"):
        site = (row["site"] or "").lower()
        key = (row["key"] or "").strip()
        url = (row["url"] or "").strip()
        if site not in ("twitter", "x") or not key.isdigit():
            continue
        expected = f"https://x.com/i/user/{key}"
        if url != expected and re.match(
            r"^https?://(?:www\.)?(?:x|twitter)\.com/(?:intent/user\?[^#]*\buser_id=|i/user/)?"
            + re.escape(key)
            + r"(?:[/?#]|$)",
            url,
            re.IGNORECASE,
        ):
            source_updates.append((expected, row["id"]))

    for row in con.execute("SELECT id, site, post_url FROM post_index"):
        if (row["site"] or "").lower() != "twitter":
            continue
        match = STATUS_RE.match((row["post_url"] or "").strip())
        if match:
            post_updates.append((f"https://x.com/i/web/status/{match.group(2)}", row["id"]))

    print(f"source URLs: {len(source_updates)}")
    print(f"post URLs:   {len(post_updates)}")
    for url, row_id in source_updates[:5]:
        print(f"  source {row_id}: {url}")
    for url, row_id in post_updates[:5]:
        print(f"  post   {row_id}: {url}")

    if args.dry_run:
        con.close()
        return 0

    backup = DB.with_suffix(DB.suffix + ".before-twitter-links")
    shutil.copy2(DB, backup)
    try:
        con.execute("BEGIN")
        con.executemany("UPDATE sources SET url=? WHERE id=?", source_updates)
        con.executemany("UPDATE post_index SET post_url=? WHERE id=?", post_updates)
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    print(f"applied; backup={backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
