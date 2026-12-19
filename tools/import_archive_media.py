"""외부 아카이브(통조림)에 남은 첨부로 빈 자리를 메운다.

디시는 오래된 첨부를 서버에서 정리한다. 본문·댓글은 이미 기록해 두었어도 이미지·동영상은
받을 수 없어서, 뷰어에는 본문만 남고 갤러리(`post_index`)에는 아예 뜨지 않는다.
수인갤 아카이브(`dcinarchive.duckdns.org`, 속칭 통조림)는 같은 글을 글번호 디렉터리로
보관하며 원본 첨부를 그대로 갖고 있다 — `/furry/<번호>/<원본 파일명>`.

사용:
    set LAF_ARCHIVE_FTP_PASSWORD=...
    .venv\\\\Scripts\\\\python.exe tools\\\\import_archive_media.py --source-id 275
    ... --apply                                  # 실제로 내려받아 저장
    ... --apply --index                          # post_index 까지 갱신
    ... --apply --numbers 1248005,942252         # 번호 지정
    ... --apply --missing-only --index           # 첨부가 아예 없는 글만(정기 점검)

접속 정보는 인자(`--host`·`--user`·`--password`), 환경 변수
(`LAF_ARCHIVE_FTP_HOST`·`LAF_ARCHIVE_FTP_USER`·`LAF_ARCHIVE_FTP_PASSWORD`),
`data/archive_ftp.json` 순으로 찾는다. 계정이 공개돼 있어도 저장소에는 적지 않는다
(`data/` 는 gitignore 대상이라 예약 실행은 이 파일을 쓴다).

동작:
- 대상은 글 기록(`.metadata/posts/<갤러리>-<번호>.json`)이 있는 글이다. 기록이 없으면
  저장 이름을 만들 근거(작성자·게시일)가 없으므로 건너뛴다.
- 아카이브에 그 번호의 디렉터리가 없으면 실패가 아니라 '없음'으로 센다(그쪽도 못 받은 글).
- 이미 있는 파일은 **크기**로 알아본다. 같은 글의 다른 첨부는 크기가 겹칠 일이 없고,
  내려받지 않고 판정할 수 있는 유일한 값이다(저장 이름·메타데이터는 수집 경로마다 다르다).
- 저장 이름·메타데이터는 수집기와 같은 규칙(`dcinside.build_filename`·`metadata_for`)을 쓴다.
- 동영상(.mp4/.webm)도 같은 경로로 받는다. 2021~2024년 이 작가의 동영상 3건이 이렇게 빠져 있었다.
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import ftplib
import io
import json
import os
import re
import ssl
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import dcinside, models, post_index, utils  # noqa: E402
from core.database import get_session, init_db  # noqa: E402

MEDIA_EXTENSIONS = set(utils.IMAGE_EXTENSIONS) | {".mp4", ".webm", ".mov", ".m4v"}
DEFAULT_HOST = "dcinarchive.duckdns.org"
DEFAULT_ROOT = "/furry"


class ArchiveError(RuntimeError):
    """아카이브 접속·전송 실패."""


class ArchiveClient:
    """읽기 전용 FTPS 클라이언트. 연결이 끊기면 한 번 다시 붙는다."""

    def __init__(self, host, user, password, *, root=DEFAULT_ROOT, pace=0.25, timeout=60):
        self.host = host
        self.user = user
        self.password = password
        self.root = root.rstrip("/") or ""
        self.pace = max(0.0, float(pace or 0))
        self.timeout = timeout
        self._ftp = None

    def _open(self):
        context = ssl._create_unverified_context()
        ftp = ftplib.FTP_TLS(context=context)
        ftp.encoding = "utf-8"
        try:
            ftp.connect(self.host, 21, timeout=self.timeout)
            ftp.login(self.user, self.password)
            ftp.prot_p()
            ftp.sendcmd("OPTS UTF8 ON")
        except Exception as exc:
            # ftplib 은 오류를 여러 클래스로 던지고 `all_errors` 는 튜플이라 except 에 못 쓴다.
            raise ArchiveError("아카이브 접속 실패: %s" % exc) from exc
        return ftp

    def _handle(self):
        if self._ftp is None:
            self._ftp = self._open()
        return self._ftp

    def _drop(self):
        try:
            if self._ftp is not None:
                self._ftp.close()
        except Exception:
            pass
        self._ftp = None

    def _run(self, action):
        last = None
        for attempt in range(3):
            try:
                result = action(self._handle())
                if self.pace:
                    time.sleep(self.pace)
                return result
            except ftplib.error_perm as exc:
                if str(exc).startswith("550"):
                    raise
                last = exc
            except Exception as exc:
                last = exc
            self._drop()
            time.sleep(1.5 * (attempt + 1))
        raise ArchiveError("아카이브 요청 실패: %s" % (last or "알 수 없는 오류"))

    def list_files(self, number) -> list[dict] | None:
        """글번호 디렉터리의 파일 목록. 디렉터리가 없으면 None."""
        path = "%s/%s" % (self.root, number)

        def action(ftp):
            entries = []
            for name, facts in ftp.mlsd(path):
                if (facts.get("type") or "").lower() == "dir":
                    continue
                entries.append({"name": name, "size": int(facts.get("size") or 0)})
            return entries

        try:
            return self._run(action)
        except ftplib.error_perm:
            return None

    def download(self, number, name) -> bytes:
        path = "%s/%s/%s" % (self.root, number, name)

        def action(ftp):
            buffer = io.BytesIO()
            ftp.retrbinary("RETR %s" % path, buffer.write, blocksize=262144)
            return buffer.getvalue()

        return self._run(action)

    def close(self):
        try:
            if self._ftp is not None:
                self._ftp.quit()
        except Exception:
            pass
        self._drop()


def media_files(entries) -> list[dict]:
    """디렉터리 항목에서 첨부만 골라 이름순으로.<br>`text-content(...).txt` 는 첨부가 아니다."""
    found = [
        entry
        for entry in (entries or [])
        if os.path.splitext(str(entry.get("name") or ""))[1].lower() in MEDIA_EXTENSIONS
    ]
    return sorted(found, key=lambda entry: entry["name"])


def local_media(directory, number) -> list[dict]:
    """이미 저장된 파일의 순번·원본 이름. 파일명 규약 `- dcinside - <번호>-<순번>(...)` 을 쓴다."""
    marker = "- dcinside - %s-" % number
    found = []
    try:
        names = os.listdir(directory)
    except OSError:
        return found
    for name in names:
        if marker not in name:
            continue
        seq = name.split(marker, 1)[1].split("(", 1)[0]
        if not seq.isdigit():
            continue
        found.append({"name": name, "num": int(seq)})
    return found


def original_stems(name) -> set[str]:
    """저장 파일명의 괄호에서 원본 이름 후보(확장자 없는 소문자).

    괄호 안은 `제목 - 원본명` 꼴이고, 제목과 원본이 같으면 하나만 남는다. DC 가 준 원본
    이름은 `f_no`·`Content-Disposition` 어느 쪽에서 왔든 여기 들어 있다.
    """
    stem = os.path.splitext(str(name or ""))[0]
    match = re.search(r"- dcinside - \d+-\d+\((.*)\)$", stem, re.S)
    inner = (match.group(1) if match else stem).strip()
    return {value for value in (inner.lower(), inner.rsplit(" - ", 1)[-1].strip().lower()) if value}


def missing_files(attachments, local, *, force=False) -> list[dict]:
    """아카이브 첨부 중 아직 저장하지 않은 것.

    원본 이름으로 맞춰 보고, **개수 차이만큼만** 새 파일로 본다. 이름이 하나도 안 맞는 글이
    있다(디시가 같은 파일에 다른 UUID 를 준 경우 — 1368467·1533866). 그때 맞지 않는 항목을
    전부 새 파일로 취급하면 같은 그림을 두 번 저장한다.
    """
    if force:
        return list(attachments)
    known = set()
    for item in local:
        known |= original_stems(item["name"])
    extra = [
        entry
        for entry in attachments
        if os.path.splitext(str(entry.get("name") or ""))[0].lower() not in known
    ]
    gap = len(attachments) - len(local)
    if gap <= 0:
        return []
    return extra[:gap]


def _load_record(directory, board, number):
    path = dcinside.post_file_path(directory, board, number)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _posted(record):
    raw = str(record.get("date") or "")
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _post_and_detail(record):
    """기록 1건 → 수집기가 쓰는 (post, detail) 모양."""
    author = record.get("author") if isinstance(record.get("author"), dict) else {}
    number = str(record.get("id") or "")
    post = {
        "no": number,
        "title": str(record.get("title") or ""),
        "nick": str(author.get("name") or ""),
        "uid": str(author.get("id") or ""),
        "ip": str(author.get("ip") or ""),
        "views": int(record.get("views") or 0),
        "recommend": int(record.get("recommend") or 0),
        "comments": int(record.get("comment_total") or 0),
    }
    detail = {
        "posted": _posted(record),
        "title": post["title"],
        "nick": post["nick"],
        "uid": post["uid"],
        "ip": post["ip"],
        "body": str(record.get("body") or ""),
        "views": post["views"],
        "recommend": post["recommend"],
    }
    return post, detail


def import_numbers(
    source_id,
    numbers=None,
    *,
    client,
    apply_changes=True,
    do_index=False,
    force=False,
    missing_only=False,
) -> dict:
    """번호별로 아카이브 첨부를 받아 저장한다. 돌려주는 dict 는 실행 요약이다.

    `client` 는 `list_files(번호)`·`download(번호, 이름)` 만 있으면 된다(테스트가 가짜를 넣는다).
    `missing_only` 는 첨부가 **하나도 없는** 글만 보는 모드다 — 정기 점검이 글 588건의
    디렉터리를 매번 조회하지 않게 한다(아카이브도 남의 NAS다).
    """
    init_db()
    session = get_session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            raise RuntimeError("소스 %s 를 찾지 못했습니다." % source_id)
        if not dcinside.is_dcinside(source.get("site")):
            raise RuntimeError("디시인사이드 소스가 아닙니다: %s" % source.get("site"))
        directory = source.get("download_directory") or ""
        target = dcinside.parse_target(source) or {}
        board = target.get("board") or source.get("key") or ""
        prefix = target.get("prefix") or ""
    finally:
        session.close()
    if not directory or not os.path.isdir(directory):
        raise RuntimeError("수집 폴더를 찾지 못했습니다: %s" % directory)
    if not board:
        raise RuntimeError("갤러리를 알아내지 못했습니다(소스 key·url 확인 필요).")

    records = os.path.join(directory, utils.METADATA_DIRNAME, dcinside.POST_DIRNAME)
    if not os.path.isdir(records):
        raise RuntimeError("글 기록 폴더가 없습니다: %s" % records)

    wanted = [str(number).strip() for number in (numbers or []) if str(number).strip()]
    if not wanted:
        # 번호를 주지 않으면 기록이 있는 글 전체를 훑는다 — 없는 첨부만 골라 내려받는 경로다.
        wanted = sorted(
            (
                name[len(board) + 1 : -len(".json")]
                for name in os.listdir(records)
                if name.startswith(board + "-") and name.endswith(".json")
            ),
            key=lambda value: int(value) if value.isdigit() else 0,
        )

    summary = {
        "total": len(wanted),
        "saved": 0,
        "bytes": 0,
        "posts": 0,
        "already": 0,
        "no_record": [],
        "no_directory": [],
        "failed": [],
        "applied": bool(apply_changes),
    }

    for number in wanted:
        record = _load_record(directory, board, number)
        if record is None:
            summary["no_record"].append(number)
            continue
        local = local_media(directory, number)
        if missing_only and local:
            # 이미 받은 파일이 있는 글은 조회조차 하지 않는다(정기 점검 비용).
            summary["already"] += 1
            continue
        next_num = max([entry["num"] for entry in local], default=0) + 1
        entries = client.list_files(number)
        if entries is None:
            summary["no_directory"].append(number)
            continue
        attachments = media_files(entries)
        post, detail = _post_and_detail(record)
        total = max(len(attachments), max([entry["num"] for entry in local], default=0))
        missing = missing_files(attachments, local, force=force)
        if not apply_changes:
            if missing:
                summary["posts"] += 1
                summary["saved"] += len(missing)
                summary["bytes"] += sum(int(entry.get("size") or 0) for entry in missing)
            else:
                summary["already"] += 1
            continue
        saved_here = 0
        for entry in missing:
            try:
                payload = client.download(number, entry["name"])
            except Exception as exc:
                summary["failed"].append((number, str(exc)))
                continue
            if not payload:
                summary["failed"].append((number, "빈 응답: %s" % entry["name"]))
                continue
            extension = dcinside._sniff_extension(payload) or os.path.splitext(entry["name"])[1]
            filename = dcinside.build_filename(
                detail.get("posted"), post["nick"], number, next_num, post["title"],
                extension, entry["name"],
            )
            destination = os.path.join(directory, filename)
            try:
                with open(destination, "wb") as handle:
                    handle.write(payload)
            except OSError as exc:
                summary["failed"].append((number, "저장 실패: %s" % exc))
                continue
            dcinside._write_metadata(
                directory,
                filename,
                dcinside.metadata_for(post, detail, board, prefix, next_num, total, entry["name"]),
            )
            next_num += 1
            saved_here += 1
            summary["saved"] += 1
            summary["bytes"] += len(payload)
        if saved_here:
            summary["posts"] += 1
        else:
            summary["already"] += 1
        if (summary["posts"] + summary["already"]) % 20 == 0:
            print(
                "  ... %d/%d (저장 %d, 파일 %d)"
                % (summary["posts"] + summary["already"], len(wanted), summary["posts"], summary["saved"])
            )

    if do_index and apply_changes and summary["saved"]:
        session = get_session()
        try:
            source = models.get_source(session, source_id)
            print("색인 갱신: %s" % (post_index.refresh_source(session, source),))
        finally:
            session.close()
    return summary


def _arg(argv, name, default=None):
    if name not in argv:
        return default
    index = argv.index(name)
    return argv[index + 1] if index + 1 < len(argv) else default


def _numbers(argv):
    raw = str(_arg(argv, "--numbers", "") or "")
    return [token for token in raw.replace(",", " ").split() if token.isdigit()]


def credentials(argv, path=None) -> dict:
    """접속 정보를 인자 > 환경 변수 > `data/archive_ftp.json` > 기본값 순으로 정한다.

    계정은 갤러리 공지에 평문으로 공개돼 있지만 저장소에는 남기지 않는다(`data/` 는
    gitignore 대상이다). 예약 실행처럼 인자를 길게 적기 어려운 곳은 이 파일을 쓴다.
    """
    stored: dict = {}
    target = path or os.path.join(ROOT, "data", "archive_ftp.json")
    if os.path.isfile(target):
        try:
            with open(target, encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                stored = data
        except (OSError, ValueError):
            stored = {}

    def pick(name, env, default=""):
        value = _arg(argv, "--" + name)
        if value:
            return value
        value = os.environ.get(env)
        if value:
            return value
        return str(stored.get(name) or default)

    return {
        "host": pick("host", "LAF_ARCHIVE_FTP_HOST", DEFAULT_HOST),
        "user": pick("user", "LAF_ARCHIVE_FTP_USER"),
        "password": pick("password", "LAF_ARCHIVE_FTP_PASSWORD"),
        "root": pick("root", "LAF_ARCHIVE_FTP_ROOT", DEFAULT_ROOT),
    }


def main() -> int:
    argv = sys.argv[1:]
    source_id = _arg(argv, "--source-id")
    if not source_id:
        print("--source-id 가 필요합니다(예: --source-id 275).")
        return 2
    settings = credentials(argv)
    if not settings["user"] or not settings["password"]:
        print(
            "아카이브 계정이 필요합니다. --user/--password, LAF_ARCHIVE_FTP_USER"
            "·LAF_ARCHIVE_FTP_PASSWORD 환경 변수, 또는 data/archive_ftp.json 을 주세요."
        )
        return 2
    client = ArchiveClient(
        settings["host"],
        settings["user"],
        settings["password"],
        root=settings["root"],
        pace=float(_arg(argv, "--pace", 0.25) or 0),
    )
    try:
        summary = import_numbers(
            int(source_id),
            _numbers(argv),
            client=client,
            apply_changes="--apply" in argv,
            do_index="--index" in argv,
            force="--force" in argv,
            missing_only="--missing-only" in argv,
        )
    except RuntimeError as exc:
        print(exc)
        return 2
    finally:
        client.close()

    print(
        "%s | 대상 %d건 | 저장 %d건/%d파일(%.1f MB) | 이미 있음 %d | 아카이브 없음 %d | 기록 없음 %d | 실패 %d"
        % (
            "적용" if summary["applied"] else "dry-run",
            summary["total"],
            summary["posts"],
            summary["saved"],
            summary["bytes"] / 1048576.0,
            summary["already"],
            len(summary["no_directory"]),
            len(summary["no_record"]),
            len(summary["failed"]),
        )
    )
    if summary["no_directory"]:
        print("  아카이브에 없음: %s" % ", ".join(summary["no_directory"]))
    if summary["no_record"]:
        print("  글 기록 없음: %s" % ", ".join(summary["no_record"]))
    for number, reason in summary["failed"][:10]:
        print("  실패 %s: %s" % (number, reason))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
