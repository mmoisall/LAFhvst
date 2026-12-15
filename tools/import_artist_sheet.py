"""legacy_artist_sheet.csv → artists / artist_accounts / artist_tags 임포터.

사용: .venv\\Scripts\\python.exe tools\\import_artist_sheet.py <csv> [--dry-run]

- 매핑 규칙은 core.artists.LEGACY_CATEGORY_RULES (a.a / a.b / a.c / aa / f.* / '!').
- `--dry-run` 은 아무 것도 남기지 않고 요약만 출력한다(롤백).
- 재실행은 멱등: 작가는 dedupe_key, 계정은 (site, account_key) 기준.
"""

import json
import sys
from pathlib import Path

# cp1252 등 비 UTF-8 콘솔에서 한국어 print 가 깨지지 않도록 강제
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import artists  # noqa: E402
from core.database import get_session, init_db  # noqa: E402


def main() -> int:
    args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    dry_run = "--dry-run" in sys.argv
    if len(args) != 1:
        print(__doc__)
        return 2
    path = Path(args[0])
    if not path.is_file():
        print("CSV 파일이 없습니다: %s" % path)
        return 2

    init_db()
    session = get_session()
    try:
        report = artists.import_legacy_sheet(session, path, dry_run=dry_run)
    finally:
        session.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if dry_run:
        print("dry-run: 롤백했습니다(변경 없음).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
