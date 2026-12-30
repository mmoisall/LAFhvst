"""대체경로(alt/cmb) 동기화 엔진.

- alt: 원본 폴더 구조를 유지하며 하드링크(기본) 또는 일반 복사로 대체경로에 반영.
- cmb: 하위폴더 내용물을 대체경로 최상위로 평탄화 병합.

원본 = 아이템(소스/폴더)의 실제 디렉터리 전체(사용자가 수동으로 추가한 파일 포함).
동기화는 증분 방식으로 신규/변경 파일만 처리한다.
"""

import hashlib
import os
import shutil

from . import utils

ALT_MODES = ("hardlink", "copy")
ALT_SCHEDULES = ("n_hours", "on_run", "manual")
_READ_CHUNK = 1024 * 1024


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item or "").strip()]
    text = str(value).strip()
    return [text] if text else []


def resolve_targets(config, base_dir, kind, root_dir=""):
    """대체경로 대상 디렉터리 목록을 계산한다.

    아이템 config 값의 해석(``root_dir`` = 설정의 종류별 루트, 비면 미설정):

    - 값 없음: ``<원본>_alt``/``<원본>_cmb`` (루트 미설정 시 예전과 같은 규칙)
    - ``default``: ``<루트>/<아이템 폴더명>`` (루트가 없으면 ``<원본>_alt``)
    - 상대 경로(``dup``): ``<루트>/dup`` (루트가 없으면 ``<원본>/dup``)
    - 절대 경로: 그대로
    """
    config = config or {}
    key = "alt_paths" if kind == "alt" else "cmb_paths"
    raw = _as_list(config.get(key))
    suffix = "_alt" if kind == "alt" else "_cmb"
    fallback = base_dir.rstrip("\\/") + suffix
    root = os.path.normpath(str(root_dir).strip()) if str(root_dir or "").strip() else ""
    if not raw:
        return [os.path.normpath(fallback)]
    result = []
    for item in raw:
        text = item.strip()
        if not text or text.lower() == "default":
            name = os.path.basename(os.path.normpath(base_dir)) if base_dir else ""
            text = os.path.join(root, name) if root and name else fallback
        elif not os.path.isabs(text):
            # 상대 경로는 루트(또는 원본) 아래에 머물러야 한다. `..` 로 기준 디렉터리를
            # 벗어나면 해당 항목을 제외한다(원격 설정이 임의 경로를 가리키게 하는 탈출 차단).
            anchor = root or base_dir
            candidate = os.path.normpath(os.path.join(anchor, text))
            anchor_abs = os.path.abspath(anchor)
            candidate_abs = os.path.abspath(candidate)
            if candidate_abs != anchor_abs and not candidate_abs.startswith(anchor_abs + os.sep):
                continue
            text = candidate
        result.append(os.path.normpath(text))
    # dedupe, 원본과 동일한 대상 제외
    out = []
    base_norm = os.path.normpath(base_dir)
    for path in result:
        if path == base_norm or path in out:
            continue
        out.append(path)
    return out


def _file_signature(path):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return {"size": stat.st_size, "mtime": stat.st_mtime}


def _same_content(path_a, path_b):
    # 하드링크면 같은 inode 를 공유하므로 O(1) 단축 경로
    try:
        if os.path.samefile(path_a, path_b):
            return True
    except OSError:
        pass
    try:
        if os.path.getsize(path_a) != os.path.getsize(path_b):
            return False
    except OSError:
        return False
    try:
        with open(path_a, "rb") as fa, open(path_b, "rb") as fb:
            while True:
                chunk_a = fa.read(_READ_CHUNK)
                chunk_b = fb.read(_READ_CHUNK)
                if chunk_a != chunk_b:
                    return False
                if not chunk_a:
                    return True
    except OSError:
        return False


def _link_or_copy(src, dst, mode):
    """하드링크 시도, 불가하면 일반 복사로 폴백. 반환: 'link'|'copy'."""
    utils.ensure_dir(os.path.dirname(dst) or ".")
    if mode == "hardlink":
        try:
            if os.path.exists(dst):
                os.remove(dst)
            os.link(src, dst)
            return "link"
        except OSError:
            pass
    shutil.copy2(src, dst)
    return "copy"


def _rel_key(rel):
    """상대경로 비교용 키(대소문자·구분자 통일)."""
    return os.path.normcase(os.path.normpath(str(rel)))


def _iter_files(root, skip=None):
    """대체경로로 넘길 원본 파일 목록.

    점으로 시작하는 폴더·파일은 건너뛴다. 원본 폴더에는 ``.git``·``.trash`` 같은 숨김
    폴더나 ``.DS_Store`` 가 흔히 섞여 있는데, 이걸 그대로 복사하면 하위 구조를 평탄화
    하는 cmb 에서 ``.git/config`` 가 ``config`` 로 올라와 목록을 어지럽힌다. 설정이
    쓰는 ``.metadata``·썸네일 폴더는 EXCLUDED_DIRNAMES 가 따로 막는다.

    ``skip`` 은 넘기지 않을 상대경로 집합(``_rel_key`` 로 비교)이다. 원본 폴더에는
    남아 있지만 대체경로에 내보내면 안 되는 파일을 빼는 통로다 — 원격에서 사라진
    게시물의 격리본이 그렇다.
    """
    skip = skip or frozenset()
    for base, dirs, files in os.walk(root):
        dirs[:] = [
            d for d in dirs if d not in utils.EXCLUDED_DIRNAMES and not d.startswith(".")
        ]
        for name in files:
            lowered = name.lower()
            if name.startswith(".") or lowered in utils.EXCLUDED_FILENAMES:
                continue
            if lowered.endswith(".part") or lowered.endswith(".json.tmp"):
                continue
            if lowered.endswith(".json") or lowered.endswith(".yaml") or lowered.endswith(".yml"):
                continue
            path = os.path.join(base, name)
            rel = os.path.relpath(path, root)
            if _rel_key(rel) in skip:
                continue
            yield path, rel


def _unique_flat_name(target_dir, rel_path, src_path):
    """cmb 평탄화 충돌 처리: 내용 동일→오래된 것 유지, 상이→접두어."""
    name = os.path.basename(rel_path)
    dst = os.path.join(target_dir, name)
    if not os.path.exists(dst):
        return dst, None
    if _same_content(src_path, dst):
        # 동일 내용: 더 오래된 파일만 유지
        try:
            if os.path.getmtime(src_path) < os.path.getmtime(dst):
                os.remove(dst)
                return dst, "replace_older"
            return dst, "keep_existing"
        except OSError:
            return dst, "keep_existing"
    # 내용 상이 → 상위 폴더명 접두어
    parent = os.path.basename(os.path.dirname(rel_path)) or "root"
    candidate = os.path.join(target_dir, utils.sanitize_component(parent, 40) + "__" + name)
    counter = 1
    while os.path.exists(candidate):
        if _same_content(src_path, candidate):
            return candidate, "keep_existing"
        candidate = os.path.join(
            target_dir,
            utils.sanitize_component(parent, 40) + "__" + str(counter) + "__" + name,
        )
        counter += 1
    return candidate, "prefix"


def sync(base_dir, config, kind, force=False, root_dir="", skip_rels=None):
    """대체경로 동기화. 반환: 리포트 dict.

    ``skip_rels`` 는 소스 기준 상대경로 중 대상 폴더로 내보내지 않을 파일이다.
    무엇을 뺄지는 호출자가 정한다(원격 소실 게시물의 격리본 등).
    """
    config = config or {}
    mode = str(config.get("alt_mode") or "hardlink").lower()
    if mode not in ALT_MODES:
        mode = "hardlink"
    targets = resolve_targets(config, base_dir, kind, root_dir)
    report = {
        "kind": kind,
        "mode": mode,
        "base_dir": base_dir,
        "targets": targets,
        "linked": 0,
        "copied": 0,
        "skipped": 0,
        "conflicts": 0,
        "errors": [],
        "total_source_files": 0,
    }
    if not base_dir or not os.path.isdir(base_dir):
        report["errors"].append("원본 폴더가 없습니다: " + str(base_dir))
        return report
    if not targets:
        report["errors"].append("대체경로 대상이 없습니다.")
        return report

    source_files = list(_iter_files(base_dir, {_rel_key(rel) for rel in skip_rels or ()}))
    report["total_source_files"] = len(source_files)
    base_norm = os.path.normpath(base_dir)

    for target in targets:
        # 대상이 원본의 하위/동일이면 순환 위험 → 제외
        target_norm = os.path.normpath(target)
        if target_norm == base_norm or target_norm.startswith(base_norm + os.sep):
            report["errors"].append("원본 하위 경로는 대상이 될 수 없습니다: " + target)
            continue
        utils.ensure_dir(target)
        for src_path, rel_path in source_files:
            try:
                if kind == "cmb":
                    dst, action = _unique_flat_name(target, rel_path, src_path)
                    if action == "keep_existing":
                        report["skipped"] += 1
                        continue
                    if action == "replace_older":
                        report["conflicts"] += 1
                    if action == "prefix":
                        report["conflicts"] += 1
                else:
                    dst = os.path.join(target, rel_path)
                    if os.path.exists(dst):
                        sig_src = _file_signature(src_path)
                        sig_dst = _file_signature(dst)
                        if sig_src and sig_dst and sig_src["mtime"] <= sig_dst["mtime"]:
                            report["skipped"] += 1
                            continue
                result = _link_or_copy(src_path, dst, mode)
                if result == "link":
                    report["linked"] += 1
                else:
                    report["copied"] += 1
            except OSError as exc:
                report["errors"].append("%s: %s" % (src_path, exc))
    return report


def _cmb_target_names(source_files):
    """sync 가 cmb 대상 최상위에 만들 수 있는 파일 이름 전체.

    평탄화 충돌은 ``<상위폴더>__이름``, 그래도 겹치면 ``<상위폴더>__1__이름`` 처럼
    번호가 붙는다. 원본 파일 이름만 모아 두면 이렇게 이름이 바뀐 파일을 "원본에
    없다"고 오판해 매번 지웠다가 다시 만든다(하드링크가 끊기고 다시 복사된다).
    """
    by_name = {}
    for _path, rel in source_files:
        name = os.path.basename(rel)
        parent = os.path.basename(os.path.dirname(rel)) or "root"
        by_name.setdefault(name, []).append(utils.sanitize_component(parent, 40))
    owned = set(by_name)
    for name, prefixes in by_name.items():
        # 번호 상한: 같은 이름을 가진 원본 파일 수를 넘을 수 없다.
        limit = len(prefixes)
        for prefix in prefixes:
            owned.add(prefix + "__" + name)
            for number in range(1, limit):
                owned.add("%s__%d__%s" % (prefix, number, name))
    return owned


def prune(base_dir, config, kind, root_dir="", skip_targets=None, skip_rels=None):
    """원본에 없는 대체경로 파일을 제거한다(수동 트리거 전용).

    ``skip_rels`` 는 내보내지 않기로 한 소스 상대경로다. 그 파일은 "원본에 없다"로
    판정되므로, 이미 대상에 있던 사본이 정리된다(내보내지 않기로 한 것이 남아 있으면
    매번 다시 보이는 문제가 생긴다).

    ``skip_targets`` 는 다른 아이템과 함께 쓰는 폴더다. 상대 경로(``dup``)나 이름이
    같은 ``default`` 는 아이템마다 같은 폴더로 모이므로, 그런 폴더에서 "원본에 없는
    파일"을 지우면 다른 아이템이 넣은 파일까지 사라진다. 건드리지 않고 보고만 한다.
    """
    config = config or {}
    targets = resolve_targets(config, base_dir, kind, root_dir)
    skip = {os.path.normpath(str(path)) for path in (skip_targets or [])}
    skip_rel_set = {_rel_key(rel) for rel in skip_rels or ()}
    report = {"kind": kind, "removed": 0, "skipped_targets": [], "errors": []}
    if not os.path.isdir(base_dir):
        report["errors"].append("원본 폴더가 없습니다.")
        return report
    source_files = list(_iter_files(base_dir, skip_rel_set))
    if kind == "cmb":
        source_names = _cmb_target_names(source_files)
    else:
        source_names = {rel.lower() for _path, rel in source_files}
    for target in targets:
        if os.path.normpath(target) in skip:
            report["skipped_targets"].append(target)
            continue
        if not os.path.isdir(target):
            continue
        for path, rel in _iter_files(target):
            exists = (os.path.basename(rel) in source_names) if kind == "cmb" else (rel.lower() in source_names)
            if not exists:
                try:
                    os.remove(path)
                    report["removed"] += 1
                except OSError as exc:
                    report["errors"].append("%s: %s" % (path, exc))
    return report
