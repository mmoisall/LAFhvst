"""`.metadata/posts` 글 기록 저장소.

한 게시물의 정보를 파일 하나로 남긴다. 디시는 처음부터 이 방식을 썼고
(`<board>-<번호>.json`), gallery-dl 사이트는 미디어 파일마다 JSON 을 쓰던 것을
수집 뒤에 글 단위로 합쳐 여기로 옮긴다(`tools/consolidate_media_json.py`).

이름 규칙이 둘인 이유: 디시 기록 588개가 이미 `<board>-<번호>.json` 으로 쌓여 있고,
그 이름을 참조하는 곳(감사 격리 rel, 뷰어)이 있다. 그래서 **쓰기는 새 이름**
(`<site>-<번호>.json`), **읽기는 두 이름 모두**다. 이름을 바꾸는 일은 별도 단계로
미루고, 여기서는 읽기 폴백만 둔다.
"""

import json
import os
import re

from . import utils

POST_DIRNAME = "posts"
MOVED_DIRNAME = "_media_json"
SCHEMA = 2
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def records_directory(directory: str) -> str:
    """글 기록 폴더(`.metadata/posts`)."""
    return os.path.join(str(directory or ""), utils.METADATA_DIRNAME, POST_DIRNAME)


def moved_info_path(directory: str, name) -> str:
    """합치면서 옮겨 둔 미디어별 JSON 의 경로(`.metadata/_media_json/<파일명>.json`).

    글 번호와 파일명이 어긋나는 글(인스타그램 캐러셀처럼 파일마다 번호가 다르다)은
    기록으로 이어 붙일 수 없다. 그때만 이 원본을 읽는다 — 지우지 않고 옮겨 두는 이유다.
    """
    return os.path.join(
        str(directory or ""), utils.METADATA_DIRNAME, MOVED_DIRNAME, "%s.json" % str(name or "")
    )


def safe_part(value, limit: int = 60) -> str:
    text = _UNSAFE.sub("_", str(value or "").strip()).strip(" .")
    return text[:limit]


def record_filename(site, post_id) -> str:
    """새 기록 이름 `<site>-<번호>.json`."""
    return "%s-%s.json" % (safe_part(site, 40) or "site", safe_part(post_id, 40) or "0")


def record_path(directory: str, site, post_id) -> str:
    return os.path.join(records_directory(directory), record_filename(site, post_id))


def legacy_path(directory: str, board, post_id) -> str:
    """디시가 쓰던 `<board>-<번호>.json`."""
    return os.path.join(
        records_directory(directory),
        "%s-%s.json" % (safe_part(board, 40) or "board", safe_part(post_id, 40) or "0"),
    )


def find_path(directory: str, site, post_id, board=None) -> str | None:
    """읽을 기록 경로. 새 이름 → 레거시 이름 순으로 본다."""
    for candidate in (
        record_path(directory, site, post_id),
        legacy_path(directory, board, post_id) if board else None,
    ):
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def read(path) -> dict | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def dump(path: str, record: dict) -> bool:
    """원자적으로 쓴다(임시 파일 → `os.replace`).

    바로 열어 쓰면 중간에 끊겼을 때 반쪽 JSON 이 남고, 그 파일을 읽는 색인·뷰어는
    글 하나를 통째로 잃는다. 같은 폴더에 임시 파일을 만들어 같은 볼륨에서 바꾼다.
    """
    folder = os.path.dirname(path)
    temp = path + ".tmp"
    try:
        utils.ensure_dir(folder)
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=1)
        os.replace(temp, path)
    except OSError:
        try:
            if os.path.isfile(temp):
                os.remove(temp)
        except OSError:
            pass
        return False
    return True


def write(directory: str, record: dict, board=None) -> str | None:
    """기록 하나를 새 이름으로 쓴다.

    `board` 가 있으면 그 이름(`<board>-<번호>.json`)으로 쓴다 — 디시는 이 이름을
    계속 쓴다. 감사 격리·뷰어가 이 경로를 참조하기 때문이다.
    """
    if not isinstance(record, dict):
        return None
    post_id = site = ""
    for key in ("id", "post_id"):
        post_id = safe_part(record.get(key), 40)
        if post_id:
            break
    for key in ("site", "category"):
        site = safe_part(record.get(key), 40)
        if site:
            break
    if not post_id:
        return None
    path = legacy_path(directory, board, post_id) if board else record_path(directory, site, post_id)
    return path if dump(path, record) else None


def site_of(record: dict) -> str:
    return str((record or {}).get("site") or (record or {}).get("category") or "").strip().lower()


def post_id_of(record: dict) -> str:
    return str((record or {}).get("id") or (record or {}).get("post_id") or "").strip()


def paths(directory: str) -> dict[str, str]:
    """게시물 번호 → 기록 경로. 파일을 열지 않고 이름만 쓴다.

    새 이름(`<site>-<번호>.json`)과 레거시 이름(`<board>-<번호>.json`)이 같은 폴더에
    섞여 있어도 마지막 `-` 뒤가 번호다. 갤로그처럼 여러 갤러리를 한 폴더에 모으면
    같은 번호가 겹칠 수 있고, 그때는 나중에 읽은 파일이 이긴다(색인의 원래 한계).
    """
    folder = records_directory(directory)
    found: dict[str, str] = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return found
    for name in names:
        stem, extension = os.path.splitext(name)
        if extension.lower() != ".json":
            continue
        _prefix, sep, number = stem.rpartition("-")
        if sep and number:
            found[number] = os.path.join(folder, name)
    return found


def load(directory: str) -> dict[str, dict]:
    """번호 → 기록. 깨진 파일은 건너뛴다."""
    records: dict[str, dict] = {}
    for number, path in paths(directory).items():
        record = read(path)
        if record is not None:
            records[number] = record
    return records


def load_keyed(directory: str) -> dict[tuple, dict]:
    """(사이트, 번호) → 기록. 사이트가 섞인 폴더에서 번호 충돌을 가른다."""
    keyed: dict[tuple, dict] = {}
    for number, path in paths(directory).items():
        record = read(path)
        if record is None:
            continue
        keyed[(site_of(record) or "unknown", number)] = record
    return keyed


def legacy_record_plan(directory: str) -> dict:
    """옛 이름으로 남은 기록의 이름 통일 계획(파일은 그대로).

    이름을 잘라 비교하지 않고 **기록 안의** `site`·`id` 를 믿는다. 디시는 갤러리 이름이
    파일명 접두사였으므로 `<갤러리>-<번호>.json` 이 `site` 와 다르고, 그것을
    `<site>-<번호>.json` 으로 옮기는 것이 이 단계의 목적이다.

    돌려주는 dict: `rename` [{path, target, site, post_id}], `skipped` [(경로, 이유)],
    `canonical`(이미 공통 이름인 기록 수).
    """
    folder = records_directory(directory)
    plan = {"rename": [], "skipped": [], "canonical": 0}
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return plan
    for name in names:
        _stem, extension = os.path.splitext(name)
        if extension.lower() != ".json":
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        record = read(path)
        if record is None:
            plan["skipped"].append((path, "읽기 실패"))
            continue
        site = site_of(record)
        post_id = post_id_of(record)
        if not site or not post_id:
            plan["skipped"].append((path, "사이트·번호를 알 수 없음"))
            continue
        target = record_path(directory, site, post_id)
        if os.path.normcase(target) == os.path.normcase(path):
            plan["canonical"] += 1
            continue
        if os.path.isfile(target):
            # 같은 번호의 새 이름 기록이 이미 있다. 내용이 같아도 지우지 않는다 —
            # 이름 통일은 옮기기만 하고, 중복 정리는 따로 판단할 일이다.
            plan["skipped"].append((path, "같은 번호의 새 이름 기록이 이미 있음"))
            continue
        plan["rename"].append(
            {"path": path, "target": target, "site": site, "post_id": post_id}
        )
    return plan


def rename_legacy_records(directory: str, apply: bool = False) -> dict:
    """옛 이름 기록을 공통 이름으로 옮긴다(`apply=False` 면 계획만).

    돌려주는 dict: `renamed`·`failed`·`skipped`·`canonical`·`items` [(옛 경로, 새 경로)].
    """
    plan = legacy_record_plan(directory)
    summary = {
        "renamed": 0,
        "failed": 0,
        "skipped": len(plan["skipped"]),
        "canonical": plan["canonical"],
        "items": [],
    }
    for entry in plan["rename"]:
        if apply:
            # 계획을 세운 뒤 같은 이름이 생겼을 수 있다(같은 폴더에 갤러리 둘이 같은 번호를
            # 쓰는 경우). 덮어쓰면 기록 하나가 사라지므로 옮기지 않고 건너뛴다.
            if os.path.isfile(entry["target"]):
                summary["skipped"] += 1
                continue
            try:
                os.replace(entry["path"], entry["target"])
            except OSError:
                summary["failed"] += 1
                continue
        summary["renamed"] += 1
        summary["items"].append((entry["path"], entry["target"]))
    return summary


def lookup(directory: str):
    """번호로 기록을 꺼내는 메모이즈 함수를 돌려준다(스캔 1회 안에서 재사용).

    미디어 파일마다 기록을 여는 대신, 같은 글의 두 번째 페이지부터는 이미 읽은 값을
    쓴다. 다페이지 글(픽시브 84장)에서 파일 열기가 84회 → 1회가 된다.
    """
    known = paths(directory)
    cache: dict[str, dict | None] = {}

    def get(post_id):
        number = safe_part(post_id, 40)
        if not number:
            return None
        if number not in cache:
            path = known.get(number)
            cache[number] = read(path) if path else None
        return cache[number]

    return get
