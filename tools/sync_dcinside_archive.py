"""외부 디시 아카이브와 대조해 빠진 글을 받아 온다.

수집기는 말머리 필터를 통과한 행만 받으므로, 그림인데 말머리를 `일반` 으로 단 글은 목록을
몇만 쪽 다시 훑어도 잡히지 않는다. 외부 아카이브(다른 수집기가 만든 DB)에는 그 글이 남아
있으므로, 번호만 뽑아 직접 받으면 목록을 다시 훑지 않고도 구멍을 메울 수 있다.

사용:
    .venv\\Scripts\\python.exe tools\\sync_dcinside_archive.py --source-id 275 ^
        --archive-db C:\\Users\\HUN\\sugall-can\\data\\archive-text.db
    ... --apply --index                                  # 실제로 받고 색인까지 갱신
    ... --apply --index --log log\\dcinside_archive_sync.log   # 예약 실행용(출력 파일 기록)

동작:
- 아카이브 DB 를 **읽기 전용**으로 연다(`mode=ro`). 다른 수집기가 계속 쓰고 있어도 안전하고,
  잠금이 길어지지 않도록 busy timeout 을 준다.
- 작성자·갤러리는 소스(키·config)에서 읽는다. `--nick`/`--user-id` 로 덮어쓸 수 있다.
  소스의 `filter_author` 가 비어 있으면 `--nick` 또는 `--user-id` 가 필요하다.
- 대상은 **아카이브에 있는 이 작성자의 글 중 추천 ≥ 기준**(기본 10)이다. 말머리는 보지 않는다.
- 수집 폴더에 이미 있는 번호(글 기록 또는 1번 이미지)는 요청조차 보내지 않는다.
- `--apply` 가 없으면 몇 건이 빠졌는지만 보고 끝난다.
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import datetime
import os
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import dcinside, models  # noqa: E402
from core.database import get_session, init_db  # noqa: E402
from tools import collect_dcinside_numbers as collector  # noqa: E402


class _Tee:
    """stdout 을 그대로 두고 파일에도 같이 남긴다(예약 실행 로그)."""

    def __init__(self, stream, handle):
        self.stream = stream
        self.handle = handle

    def write(self, text):
        self.stream.write(text)
        self.handle.write(text)
        self.handle.flush()

    def flush(self):
        self.stream.flush()
        self.handle.flush()


def _arg(argv, name, default=None):
    if name not in argv:
        return default
    index = argv.index(name)
    return argv[index + 1] if index + 1 < len(argv) else default


def author_values(source, nicks=(), uids=()) -> tuple[list[str], list[str]]:
    """아카이브에서 작성자를 찾을 값. 인자로 준 값이 소스 설정을 덮어쓴다."""
    filters = dcinside.collection_filters(source) or {}
    configured = [str(value).strip() for value in (filters.get("author") or []) if str(value).strip()]
    nick_list = [value for value in nicks if value]
    uid_list = [value for value in uids if value]
    if not nick_list and not uid_list:
        # 소스의 작성자 필터는 닉네임과 고정닉 아이디를 섞어 담는다. 아이디는 영문·숫자다.
        nick_list = [value for value in configured if not value.isascii()]
        uid_list = [value for value in configured if value.isascii()]
    return nick_list, uid_list


def candidates(db_path, board, nicks, uids, min_recommend=10) -> list[dict]:
    """아카이브 DB 에서 이 작성자의 글 목록(추천 기준 이상)을 읽는다."""
    if not nicks and not uids:
        raise RuntimeError("작성자를 특정할 값이 없습니다(--nick 또는 --user-id).")
    if not os.path.isfile(db_path):
        raise RuntimeError("아카이브 DB 를 찾지 못했습니다: %s" % db_path)
    uri = "file:%s?mode=ro" % db_path.replace("\\", "/")
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=30)
    except sqlite3.Error as exc:
        raise RuntimeError("아카이브 DB 를 열지 못했습니다: %s" % exc) from exc
    try:
        connection.row_factory = sqlite3.Row
        author_clauses: list[str] = []
        author_params: list = []
        if nicks:
            author_clauses.append("nickname IN (%s)" % ",".join("?" * len(nicks)))
            author_params.extend(nicks)
        if uids:
            author_clauses.append("user_id IN (%s)" % ",".join("?" * len(uids)))
            author_params.extend(uids)
        where = [
            "board = ?",
            "(%s)" % " OR ".join(author_clauses),
            "gone_at IS NULL",
            "COALESCE(recommend, 0) >= ?",
        ]
        params = [board, *author_params, int(min_recommend)]
        sql = "SELECT no, timestamp, category, recommend FROM posts WHERE %s ORDER BY no" % " AND ".join(
            where
        )
        return [dict(row) for row in connection.execute(sql, params)]
    except sqlite3.Error as exc:
        raise RuntimeError("아카이브 조회 실패: %s" % exc) from exc
    finally:
        connection.close()


def missing_numbers(directory, board, rows) -> list[str]:
    """수집 폴더에 아직 없는 번호만 순서대로."""
    pending: list[str] = []
    for row in rows:
        number = str(row.get("no") or "").strip()
        if not number or not number.isdigit():
            continue
        if collector._already_have(directory, board, number):
            continue
        pending.append(number)
    return pending


def _source(source_id):
    init_db()
    session = get_session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            raise RuntimeError("소스 %s 를 찾지 못했습니다." % source_id)
        if not dcinside.is_dcinside(source.get("site")):
            raise RuntimeError("디시인사이드 소스가 아닙니다: %s" % source.get("site"))
        directory = source.get("download_directory") or ""
        board, _prefix = collector._src(source)
        return source, directory, board
    finally:
        session.close()


def main() -> int:
    argv = sys.argv[1:]
    apply_changes = "--apply" in argv
    log_path = _arg(argv, "--log")
    handle = None
    if log_path:
        directory = os.path.dirname(log_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        handle = open(log_path, "a", encoding="utf-8")
        handle.write("\n=== %s\n" % datetime.datetime.now().isoformat(timespec="seconds"))
        sys.stdout = _Tee(sys.stdout, handle)
    try:
        return _run(argv, apply_changes)
    finally:
        if handle is not None:
            sys.stdout = sys.stdout.stream
            handle.close()


def _run(argv, apply_changes: bool) -> int:
    source_id = _arg(argv, "--source-id")
    db_path = _arg(argv, "--archive-db")
    if not source_id or not db_path:
        print("--source-id 와 --archive-db 가 필요합니다.")
        return 2
    try:
        min_recommend = int(_arg(argv, "--min-recommend", 10) or 0)
        low, high = [float(part) for part in str(_arg(argv, "--interval", "2.0,3.0")).split(",")]
    except ValueError:
        print("--min-recommend / --interval 형식이 잘못됐습니다.")
        return 2

    nicks = [value for value in str(_arg(argv, "--nick", "") or "").replace(",", " ").split() if value]
    uids = [value for value in str(_arg(argv, "--user-id", "") or "").replace(",", " ").split() if value]

    try:
        source, directory, board = _source(int(source_id))
        if not directory or not os.path.isdir(directory):
            raise RuntimeError("수집 폴더를 찾지 못했습니다: %s" % directory)
        resolved_nicks, resolved_uids = author_values(source, nicks, uids)
        rows = candidates(db_path, board, resolved_nicks, resolved_uids, min_recommend)
        pending = missing_numbers(directory, board, rows)
    except RuntimeError as exc:
        print(exc)
        return 2

    print(
        "%s | %s | 작성자 %s%s | 추천>=%d %d건 | 빠짐 %d건"
        % (
            directory,
            board,
            ",".join(resolved_nicks) or "-",
            ("/" + ",".join(resolved_uids)) if resolved_uids else "",
            min_recommend,
            len(rows),
            len(pending),
        )
    )
    if not pending:
        print("빠진 글이 없습니다.")
        return 0
    if not apply_changes:
        print("dry-run: --apply 로 실행하세요. 대상 %d건: %s" % (len(pending), pending[:10]))
        return 0

    try:
        collector.collect_numbers(
            int(source_id),
            pending,
            pace=(min(low, high), max(low, high)),
            limit=int(_arg(argv, "--limit", 0) or 0),
            apply_changes=True,
            do_index="--index" in argv,
        )
    except RuntimeError as exc:
        print(exc)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
