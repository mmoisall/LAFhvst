import asyncio
import importlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime

from . import browser_manager, dcinside, dpi_relay, error_logger, metadata, models, site_url, utils
from .database import get_session

_ERROR_CODE_RE = re.compile(r"(?:code|error[_\s-]?code)[\s:=#-]*(\d{2,6})", re.IGNORECASE)
# HTTP 상태 코드는 숫자 경계로만 매칭한다. 파일명/타임스탬프의 숫자열(예: 042915)이
# 우연히 "429" 를 포함해 오탐이 되던 문제 방지.
_STATUS_HINT_RE = re.compile(r"(?<!\d)(?:403|404|429|500|502|503)(?!\d)")
# gallery-dl stdout 의 info 레벨 안내문(`[twitter][info] ...`)은 오류가 아니다.
_INFO_LOG_RE = re.compile(r"^\[[^\]]+\]\[info\]", re.IGNORECASE)
# `-v` 로그의 urllib3 요청 줄. 응답 코드(3자리)까지 붙은 줄만 센다.
_REQUEST_LINE_RE = re.compile(r'"(?:GET|POST|HEAD|PUT|DELETE|PATCH|OPTIONS) [^"]+" \d{3}')
# `[logger][level]` 형태에서 오류/경고 레벨만 고른다(debug 줄 배제).
_LOG_LEVEL_RE = re.compile(r"^\[[^\]]+\]\[(?:error|warning)\]", re.IGNORECASE)
_ERROR_HINTS = (
    "error",
    "exception",
    "traceback",
    "failed",
    "forbidden",
    "unauthorized",
    "rate limit",
    "too many requests",
    "unavailable",
    "timed out",
    "timeout",
)


def gallery_dl_path() -> str | None:
    exe_name = "gallery-dl.exe" if os.name == "nt" else "gallery-dl"
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(sys.executable)), exe_name),
        os.path.join(utils.resource_root(), exe_name),
        os.path.join(utils.project_root(), exe_name),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("gallery-dl")


def _gallery_dl_module_available() -> bool:
    """이 인터프리터에서 `python -m gallery_dl` 로 띄울 수 있는지(1회만 확인)."""
    cached = getattr(_gallery_dl_module_available, "_cached", None)
    if cached is None:
        try:
            importlib.import_module("gallery_dl")
            cached = True
        except Exception:  # 패키지가 없으면 기존 exe 경로로 폴백
            cached = False
        setattr(_gallery_dl_module_available, "_cached", cached)
    return bool(cached)


def gallery_dl_command() -> list[str]:
    """gallery-dl 실행 접두부.

    `.venv\\Scripts\\gallery-dl.exe` 셰임은 파이썬을 다시 띄우므로 수집 1회에 프로세스가
    2~3단계로 늘어난다. 그러면 취소/타임아웃에서 첫 단계만 죽고 손자 프로세스가 파이프
    write-end 를 쥔 채 남아 `wait_process_streaming` 이 EOF 를 받지 못한다(2026-12-12
    93분 정지 사고). 같은 인터프리터에서 모듈로 띄우면 중간 셰임이 사라진다.
    """
    if _gallery_dl_module_available():
        return [sys.executable, "-m", "gallery_dl"]
    path = gallery_dl_path()
    return [path] if path else ["gallery-dl"]


def terminate_process_tree(process) -> None:
    """프로세스와 그 자식들을 함께 종료한다.

    `asyncio` 가 쥔 핸들은 첫 단계뿐이라 `process.kill()` 로는 손자(gallery-dl 이 띄운
    파이썬)가 살아남는다. Windows 는 `taskkill /T`, 그 외는 프로세스 그룹 종료를 쓴다.
    """
    if process is None:
        return
    if getattr(process, "returncode", None) is not None:
        return
    pid = getattr(process, "pid", None)
    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
            )
        except Exception:  # taskkill 부재/이미 종료 — 아래 kill 로 마무리
            pass
    try:
        process.kill()
    except ProcessLookupError:
        pass
    except Exception:  # 이미 종료된 프로세스 등
        pass


def app_config_path() -> str:
    return os.path.join(utils.project_root(), "data", "gallery-dl.conf")


def pixiv_token_state() -> dict:
    """gallery-dl 이 실제로 로드하는 순서(전역 config → 앱 config)로 pixiv refresh-token 상태를 본다.

    pixiv 추출기는 `extractor.pixiv.refresh-token` 을 쓰고, 값이 없거나 ``"cache"`` 면 캐시를 본다.
    전역 config 가 항상 함께 로드되므로 오래된/플레이스홀더 값이 있으면 그것이 우선한다.
    """
    candidates = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append((os.path.join(appdata, "gallery-dl", "config.json"), "global"))
    candidates.append((app_config_path(), "app"))
    value = None
    source = None
    for path, label in candidates:
        try:
            if not path or not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            continue
        pixiv = ((data or {}).get("extractor") or {}).get("pixiv") or {}
        if "refresh-token" in pixiv:
            value = pixiv["refresh-token"]
            source = label
    if value is None:
        return {"state": "missing", "source": None, "length": 0}
    text = str(value).strip()
    if text.lower() == "cache":
        return {"state": "cache", "source": source, "length": 0}
    # 실제 pixiv refresh token 은 100자 이상이며 공백/비ASCII 가 없다.
    if len(text) < 24 or " " in text or not text.isascii():
        return {"state": "placeholder", "source": source, "length": len(text)}
    return {"state": "set", "source": source, "length": len(text)}


_SECRET_CONFIG_KEYS = {
    "cookies", "auth_token", "refresh-token", "refresh_token",
    "api-key", "api_key", "api-secret", "api_secret",
    "client-id", "client_id", "client-secret", "client_secret",
    "password", "passwd", "username", "user", "token", "access_token",
}


def _strip_config_secrets(obj):
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            if str(key).lower() in _SECRET_CONFIG_KEYS:
                continue
            out[key] = _strip_config_secrets(value)
        return out
    if isinstance(obj, list):
        return [_strip_config_secrets(item) for item in obj]
    return obj


def ensure_app_config() -> str:
    """앱 전용 gallery-dl config 를 준비한다.

    최초 1회 전역 config 를 seed 로 복사하되 **자격증명(쿠키/토큰/비밀번호)은 제거**한다.
    이후 앱이 관리하며, 인증은 프로파일 `--cookies` 로 공급한다.
    """
    target = app_config_path()
    if not os.path.isfile(target):
        seed = None
        try:
            appdata = os.environ.get("APPDATA")
            if appdata:
                global_cfg = os.path.join(appdata, "gallery-dl", "config.json")
                if os.path.isfile(global_cfg):
                    with open(global_cfg, "r", encoding="utf-8") as handle:
                        seed = json.load(handle)
        except Exception:
            seed = None
        if not isinstance(seed, dict):
            seed = {}
        seed = _strip_config_secrets(seed)
        seed.setdefault("downloader", {})
        utils.ensure_dir(os.path.dirname(target))
        try:
            with open(target, "w", encoding="utf-8") as handle:
                json.dump(seed, handle, ensure_ascii=False, indent=2)
        except Exception:
            return target
    migrate_legacy_credentials(target)
    repair_placeholder_credentials(target)
    return target


# gallery-dl 이 내장 기본값으로 제공하는 OAuth 자격증명(config 키 → 클래스 속성)
_CREDENTIAL_ATTRS = {
    "api-key": "API_KEY",
    "api-secret": "API_SECRET",
    "client-id": "CLIENT_ID",
    "client-secret": "CLIENT_SECRET",
}
# `'...'`, `'xxxx'`, `'YOUR_API_KEY'` 처럼 실제 값이 아닌 더미로 보이는 값 판정
_PLACEHOLDER_TOKENS = {
    "placeholder", "none", "null", "dummy", "example", "changeme", "todo",
    "your-api-key", "your_api_key", "yourapikey", "api-key", "api_key",
    "your-client-id", "your_client_id", "your-client-secret",
}
_PLACEHOLDER_CHARS = set(".xX*?-_# ")

# 내장 기본값이 없는 OAuth 토큰: 더미 값이면 ``"cache"`` 로 되돌려 gallery-dl 이
# 캐시된 토큰(없으면 무인증/공개 API)을 쓰게 한다. 예: deviantart 의 `"refresh-token": "..."`.
_NEUTRALIZE_KEYS = ("refresh-token",)
_NEUTRAL_VALUE = "cache"


def looks_like_placeholder(value) -> bool:
    """더미 자격증명(`'...'` 등) 여부. 값이 없으면 False(내장 기본값이 그대로 쓰임)."""
    text = str(value if value is not None else "").strip()
    if not text:
        return False
    if text.lower() in _PLACEHOLDER_TOKENS:
        return True
    return len(text) < 12 and set(text) <= _PLACEHOLDER_CHARS


def _global_config_path() -> str | None:
    appdata = os.environ.get("APPDATA")
    return os.path.join(appdata, "gallery-dl", "config.json") if appdata else None


def _load_config_json(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def builtin_credentials(site: str) -> dict:
    """gallery-dl 추출기 모듈이 내장한 OAuth 자격증명(없으면 빈 dict)."""
    try:
        module = importlib.import_module("gallery_dl.extractor." + site)
    except Exception:
        return {}
    found: dict = {}
    for obj in vars(module).values():
        if not isinstance(obj, type):
            continue
        for key, attr in _CREDENTIAL_ATTRS.items():
            if key in found:
                continue
            value = getattr(obj, attr, None)
            if isinstance(value, str) and value:
                found[key] = value
    return found


# 사용자가 직접 입력할 수 있는 자격증명(사이트 → 설정 키). 빈 값으로 저장하면 해당 키를 지운다.
SITE_CREDENTIAL_KEYS = {
    "tumblr": ("api-key", "api-secret"),
    "deviantart": ("client-id", "client-secret"),
    "pixiv": ("refresh-token",),
    # e621 은 쿠키가 아니라 HTTP Basic Auth(username + api-key)로 인증한다.
    # gallery-dl 은 두 번째 값을 `password` 키에서 읽는다(`api-key` 키는 없는 버전이 많다).
    "e621": ("username", "password"),
    # gelbooru 는 목록·파일 요청 모두 `api-key` + `user-id` 를 요구한다(HTML 폴백이 없다).
    "gelbooru": ("api-key", "user-id"),
}
CREDENTIAL_LABELS = {
    "api-key": "API Key",
    "api-secret": "API Secret",
    "client-id": "Client ID",
    "client-secret": "Client Secret",
    "refresh-token": "Refresh Token",
    "username": "Username",
    "user-id": "User ID",
    # e621 의 API 키는 gallery-dl 이 `password` 자리에 넣어 Basic Auth 로 보낸다.
    "password": "API Key",
}
# 값 길이 하한(더미/오타 방지). tumblr·deviantart 실제 값은 20자 이상이다.
CREDENTIAL_MIN_LENGTH = 12
# 계정명처럼 짧은 값이 정상인 키의 예외 하한.
CREDENTIAL_MIN_LENGTHS = {
    "username": 2,
    # gelbooru user-id 는 짧은 숫자다(예: 943793).
    "user-id": 2,
}
# 한쪽만 있으면 gallery-dl 이 나머지 하나를 stdin 에서 받으려 하므로(수집 프로세스에는
# stdin 이 없다) 반드시 함께 넣어야 하는 키 조합.
CREDENTIAL_PAIRS = {
    "e621": ("username", "password"),
    # 한쪽만 있으면 gallery-dl 이 `missing authentication` 으로 죽는다.
    "gelbooru": ("api-key", "user-id"),
}
# 예전 버전은 e621 자격증명을 `api-key` 로 저장했다. gallery-dl 은 `password` 만 읽으므로
# 그대로 두면 인증 없이 수집하거나 비밀번호 프롬프트에서 멈춘다.
LEGACY_CREDENTIAL_KEYS = {
    "e621": {"api-key": "password"},
}


def credential_min_length(key: str) -> int:
    return CREDENTIAL_MIN_LENGTHS.get(key, CREDENTIAL_MIN_LENGTH)


def migrate_legacy_credentials(path: str | None = None) -> list[dict]:
    """예전 키 이름으로 저장된 자격증명을 gallery-dl 이 읽는 키로 옮긴다."""
    target = path or app_config_path()
    config = _load_config_json(target)
    if not config:
        return []
    extractors = config.get("extractor")
    if not isinstance(extractors, dict):
        return []
    changed: list[dict] = []
    for site, aliases in LEGACY_CREDENTIAL_KEYS.items():
        section = extractors.get(site)
        if not isinstance(section, dict):
            continue
        moved = False
        for old_key, new_key in aliases.items():
            if old_key not in section:
                continue
            value = str(section.pop(old_key) or "").strip()
            if value and not str(section.get(new_key) or "").strip():
                section[new_key] = value
            moved = True
        if moved:
            changed.append({"site": site, "keys": list(aliases)})
    if changed:
        write_app_config(config, target)
    return changed


def write_app_config(config: dict, path: str | None = None) -> bool:
    """앱 config 를 저장한다(원자적 교체)."""
    target = path or app_config_path()
    try:
        utils.ensure_dir(os.path.dirname(target))
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(config, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
        return True
    except Exception:
        return False


def app_config_section(site: str) -> dict:
    """앱 config 의 extractor.<site> 사본(없으면 빈 dict)."""
    config = _load_config_json(app_config_path()) or {}
    section = ((config.get("extractor") or {}).get(site)) or {}
    return dict(section) if isinstance(section, dict) else {}


def save_app_config_credentials(site: str, values: dict) -> bool:
    """앱 config 의 extractor.<site> 에 자격증명을 저장한다(빈 문자열 → 키 삭제)."""
    config = _load_config_json(app_config_path())
    if config is None:
        config = {}
    extractors = config.get("extractor")
    if not isinstance(extractors, dict):
        extractors = {}
        config["extractor"] = extractors
    section = extractors.get(site)
    if not isinstance(section, dict):
        section = {}
    for key, value in values.items():
        text = str(value or "").strip()
        if text:
            section[key] = text
        else:
            section.pop(key, None)
    if section:
        extractors[site] = section
    else:
        extractors.pop(site, None)
    return write_app_config(config)


def credential_state(site: str) -> dict:
    """사이트 자격증명의 실제 적용 상태(값 노출 없이)."""
    keys = SITE_CREDENTIAL_KEYS.get(site) or ()
    app_section = app_config_section(site)
    global_section = ((_load_config_json(_global_config_path()) or {}).get("extractor") or {}).get(site) or {}
    if not isinstance(global_section, dict):
        global_section = {}
    builtin = builtin_credentials(site)
    out = {}
    for key in keys:
        value = None
        source = "missing"
        if app_section.get(key) is not None:
            value, source = app_section.get(key), "app"
        elif global_section.get(key) is not None:
            value, source = global_section.get(key), "global"
        elif builtin.get(key):
            value, source = builtin.get(key), "builtin"
        text = str(value or "").strip()
        builtin_value = str(builtin.get(key) or "")
        out[key] = {
            "label": CREDENTIAL_LABELS.get(key, key),
            "source": source if text else "missing",
            "length": len(text),
            "placeholder": looks_like_placeholder(text),
            # 사용자가 직접 넣은 값인지(= 내장 기본값이 아닌지). 내장 키는 일일 한도를 공유한다.
            "custom": bool(text) and not looks_like_placeholder(text) and text != builtin_value,
            "builtin": source == "builtin" or (bool(text) and text == builtin_value),
        }
    return {"site": site, "keys": list(keys), "state": out}


def repair_placeholder_credentials(path: str | None = None) -> list[dict]:
    """전역 config 의 더미 자격증명을 gallery-dl 내장 기본값으로 덮어쓴다(앱 config 에 기록).

    gallery-dl 은 `--config <앱 config>` 를 줘도 전역 config(`%APPDATA%\\gallery-dl\\config.json`)를
    먼저 읽고 앱 config 로 덮어쓰므로, 전역의 `"api-key": "..."` 같은 더미 값이 **내장 기본값을 가린다**
    (예: tumblr·deviantart OAuth → 401 Unauthorized). 앱 config 에 실제 내장값을 명시해 우회한다.
    사용자가 앱 config 에 직접 넣은 실제 값은 건드리지 않는다.
    """
    target = path or app_config_path()
    app_config = _load_config_json(target)
    if app_config is None:
        return []
    global_config = _load_config_json(_global_config_path())
    if not global_config:
        return []
    global_extractors = global_config.get("extractor") or {}
    app_extractors = app_config.get("extractor")
    if not isinstance(app_extractors, dict):
        app_extractors = {}
        app_config["extractor"] = app_extractors
    changed: list[dict] = []
    for site, global_section in global_extractors.items():
        if not isinstance(global_section, dict):
            continue
        app_section = app_extractors.get(site)
        if not isinstance(app_section, dict):
            app_section = {}
        pending = {}
        for key in _CREDENTIAL_ATTRS:
            if key not in global_section:
                continue
            own = app_section.get(key)
            if own is not None and not looks_like_placeholder(own):
                continue  # 사용자가 앱 config 에 실제 값을 지정 → 존중
            effective = own if own is not None else global_section.get(key)
            if not looks_like_placeholder(effective):
                continue
            pending[key] = True
        builtin = builtin_credentials(site) if pending else {}
        for key in pending:
            value = builtin.get(key)
            if not value:
                continue  # 내장값이 없으면(로그인 기반 사이트 등) 손대지 않는다
            app_section[key] = value
            changed.append({"site": site, "key": key, "value": value})
        for key in _NEUTRALIZE_KEYS:
            if key not in global_section:
                continue
            own = app_section.get(key)
            if own is not None and not looks_like_placeholder(own):
                continue
            effective = own if own is not None else global_section.get(key)
            if not looks_like_placeholder(effective):
                continue
            app_section[key] = _NEUTRAL_VALUE
            changed.append({"site": site, "key": key, "value": _NEUTRAL_VALUE})
        if app_section:
            app_extractors[site] = app_section
    if not changed:
        return []
    try:
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(app_config, handle, ensure_ascii=False, indent=2)
    except Exception:
        return []
    error_logger.log(
        "INFO",
        "auth",
        "전역 config(%s)의 더미 자격증명이 gallery-dl 내장 기본값을 가려 인증이 실패합니다 → 앱 config 에 실제 기본값을 기록했습니다: %s"
        % (
            _global_config_path(),
            ", ".join("%s.%s" % (item["site"], item["key"]) for item in changed),
        ),
        scope="system",
    )
    return changed


def _validate_gdl_url(url: str) -> str:
    """gallery-dl 인자로 넘길 URL 검증(옵션 주입 차단).

    `-` 로 시작하는 문자열은 gallery-dl 이 옵션으로 parsed 하므로 거부하고,
    http(s) 이외의 스킴이 명시된 URL(`file://`, `javascript:` 등)도 거부한다.
    """
    text = str(url or "").strip()
    if not text or text.startswith("-"):
        raise ValueError("Invalid URL for gallery-dl")
    scheme = urllib.parse.urlsplit(text).scheme.lower()
    if scheme and scheme not in ("http", "https"):
        raise ValueError("Invalid URL for gallery-dl")
    return text


def build_command(
    url: str,
    directory: str | None = None,
    options: list[str] | None = None,
    date_after: str | None = None,
    date_filter: str | None = None,
    write_info_json: bool = True,
    quiet: bool = False,
    sleep: tuple | list | None = None,
    sleep_request: tuple | list | None = None,
    retries: int | None = None,
    timeout: float | None = None,
    limit_rate: str | None = None,
    use_app_config: bool = True,
) -> list[str]:
    command = gallery_dl_command()
    if use_app_config:
        cfg = ensure_app_config()
        if os.path.isfile(cfg):
            command.extend(["--config", cfg])
    if write_info_json:
        command.append("--write-info-json")
        # 미디어별 메타데이터 JSON 을 .metadata 로 직접 생성.
        # 주의: 포스트프로세서 옵션은 -O(대문자)로 주되 키에 PP 이름을 붙이지 않는다.
        #   -o          = extractor 옵션이라 metadata.* 가 무시되고,
        #   -O metadata.directory=... = 키가 그대로 들어가 options["directory"] 조회 실패.
        #   (job.py 에서 postprocessor-options 가 각 PP 옵션에 평탄하게 병합됨)
        # --write-info-json 의 정보 JSON 도 동일 옵션으로 .metadata 로 들어간다.
        command.extend([
            "--postprocessor", "metadata",
            "-O", "mode=json",
            "-O", "directory=.metadata",
        ])
    if quiet:
        command.append("--quiet")
    if directory:
        command.extend(["-D", directory])
    if date_filter:
        command.extend(["--filter", "datetime(%s) <= date" % date_filter])
    elif date_after:
        command.extend(["--date-after", date_after])
    if sleep:
        command.extend(["--sleep", _range_value(sleep)])
    if sleep_request:
        command.extend(["--sleep-request", _range_value(sleep_request)])
    if retries is not None:
        command.extend(["--retries", str(int(retries))])
    if timeout is not None:
        command.extend(["--http-timeout", str(timeout)])
    if limit_rate:
        command.extend(["--limit-rate", str(limit_rate)])
    command.extend(list(options or []))
    # `--` 옵션 종료자 뒤에 URL 을 놓아, URL 이 `-` 로 시작해도 옵션으로 parsed 되지 않게 한다.
    safe_url = _validate_gdl_url(url)
    command.extend(["--", safe_url])
    return command


def _range_value(value) -> str:
    """(min,max) → gallery-dl 형식(단일값 또는 min-max)."""
    if isinstance(value, (list, tuple)):
        if len(value) >= 2:
            return "%s-%s" % (value[0], value[1])
        if len(value) == 1:
            return str(value[0])
        return ""
    return str(value)


async def run_gdl(
    url: str,
    directory: str,
    options: list[str] | None = None,
    date_after: str | None = None,
    timeout: int | None = 900,
    metadata_yaml: bool = False,
) -> dict:
    """단발성 gallery-dl 수집 (반응형 알림 트리거용).

    프로파일 로테이션/한도 학습 없이 주어진 URL 하나를 지정 디렉토리로
    즉시 내려받는다. 실패해도 예외를 던지지 않고 결과 dict를 반환한다.
    """
    target = (url or "").strip()
    if not target:
        return {"ok": False, "errors": [{"code": None, "message": "empty url"}], "directory": directory}
    if directory:
        await asyncio.to_thread(utils.ensure_dir, directory)
    try:
        command = build_command(
            target,
            directory=directory or None,
            options=list(options or []),
            date_after=date_after,
        )
    except ValueError as exc:
        return {"ok": False, "errors": [{"code": None, "message": str(exc)}], "directory": directory}
    try:
        process = await start_process(command)
        result = await wait_process_streaming(process, timeout=timeout)
    except FileNotFoundError:
        return {
            "ok": False,
            "errors": [{"code": None, "message": "gallery-dl 실행 파일을 찾을 수 없습니다."}],
            "directory": directory,
        }
    except Exception as exc:  # pragma: no cover - 환경 의존
        return {
            "ok": False,
            "errors": [{"code": None, "message": str(exc)}],
            "directory": directory,
        }
    parsed = parse_output(result.get("stdout", ""), result.get("stderr", ""))
    errors = parsed["errors"]
    ok = (
        result.get("returncode") == 0
        and not result.get("timeout")
        and not result.get("rate_limited")
    )
    if not ok and not errors:
        errors = [{"code": None, "message": "gallery-dl exited with a non-zero status"}]
    yaml_count = 0
    if directory:
        await asyncio.to_thread(metadata.relocate_metadata, directory)
        if metadata_yaml and metadata.is_available():
            yaml_count = await asyncio.to_thread(metadata.convert_directory, directory)
    return {
        "ok": ok,
        "returncode": result.get("returncode"),
        "timeout": bool(result.get("timeout")),
        "rate_limited": bool(result.get("rate_limited")),
        "errors": errors,
        "directory": directory,
        "yaml_count": yaml_count,
    }


def count_requests(stderr: str) -> int:
    """`-v` 로그에서 실제로 나간 HTTP 요청 수를 센다.

    gallery-dl 은 `-v` 일 때 urllib3 요청 줄
    (``[urllib3.connectionpool][debug] https://host:443 "GET /path HTTP/1.1" 200 None``)
    을 남긴다. 응답 코드까지 붙은 줄만 세므로 재시도·리다이렉트도 각각 1건으로
    잡힌다(그게 실제 소모량이다). 페이지 수를 추정하지 않고 관측값을 쓰는 이유는
    사이트마다 페이지 크기가 달라 추정이 곧 어긋나기 때문이다.
    """
    return len(_REQUEST_LINE_RE.findall(str(stderr or "")))


async def list_source_posts(
    url: str,
    *,
    post_range: str | None = None,
    options: list[str] | None = None,
    sleep_request: tuple | list | None = None,
    retries: int | None = 2,
    http_timeout: float | None = 30,
    total_timeout: int | None = 900,
    use_app_config: bool = True,
) -> dict:
    """게시물 **목록만** 조회한다(`gallery-dl -J`). 파일은 저장하지 않는다.

    `-J`(dump-json)는 추출기 이벤트를 JSON 배열로 덤프하고 자식 추출기(트위터
    `/media`, 픽시브 이미지 목록)까지 따라간다. 파일을 쓰지 않으므로 감사에서
    "지금 원격에 있는 게시물 ID"를 얻는 용도에 맞는다.

    ``-v`` 를 함께 주는 이유는 요청 수 계측이다(`count_requests`). JSON 본문은
    stdout, 로그는 stderr 로 분리되므로 서로 섞이지 않는다.
    """
    target = (url or "").strip()
    empty = {
        "ok": False,
        "returncode": None,
        "timeout": False,
        "rate_limited": False,
        "requests": 0,
        "payload": None,
        "errors": [],
    }
    if not target:
        empty["errors"] = [{"code": None, "message": "empty url"}]
        return empty
    command_options = ["-J", "-v"]
    if post_range:
        command_options.extend(["--post-range", str(post_range)])
    command_options.extend(list(options or []))
    try:
        command = build_command(
            target,
            write_info_json=False,
            options=command_options,
            sleep_request=sleep_request,
            retries=retries,
            timeout=http_timeout,
            use_app_config=use_app_config,
        )
    except ValueError as exc:
        empty["errors"] = [{"code": None, "message": str(exc)}]
        return empty
    try:
        process = await start_process(command)
        result = await wait_process_streaming(
            process, timeout=total_timeout, rate_limit_probe=is_rate_limit_text
        )
    except FileNotFoundError:
        empty["errors"] = [{"code": None, "message": "gallery-dl 실행 파일을 찾을 수 없습니다."}]
        return empty
    except Exception as exc:  # pragma: no cover - 환경 의존
        empty["errors"] = [{"code": None, "message": str(exc)}]
        return empty

    stderr = result.get("stderr", "") or ""
    stdout = result.get("stdout", "") or ""
    # debug 줄에는 "error" 같은 단어가 섞여 오탐이 난다. 오류/경고 레벨만 넘긴다.
    filtered = "\n".join(
        line for line in stderr.splitlines() if not line.startswith("[") or _LOG_LEVEL_RE.match(line)
    )
    errors = parse_output("", filtered)["errors"]
    payload = None
    if stdout.strip():
        try:
            payload = json.loads(stdout)
        except ValueError:
            payload = None
    ok = (
        result.get("returncode") == 0
        and not result.get("timeout")
        and not result.get("rate_limited")
        and payload is not None
    )
    return {
        "ok": ok,
        "returncode": result.get("returncode"),
        "timeout": bool(result.get("timeout")),
        "rate_limited": bool(result.get("rate_limited")),
        "requests": count_requests(stderr),
        "payload": payload,
        "errors": errors,
    }


def extract_error_code(message: str) -> str | None:
    if not message:
        return None
    match = _ERROR_CODE_RE.search(str(message))
    return match.group(1) if match else None


def parse_output(stdout: str, stderr: str) -> dict:
    records: list[dict] = []
    errors: list[dict] = []
    seen: set[str] = set()

    def add_error(code, message):
        text = str(message or "").strip()
        if not text:
            return
        key = str(code) + "::" + text[:160]
        if key in seen:
            return
        seen.add(key)
        errors.append({"code": None if code is None else str(code), "message": text})

    combined = (stdout or "") + "\n" + (stderr or "")
    for raw_line in combined.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("{") and line.endswith("}"):
            try:
                obj = json.loads(line)
            except ValueError:
                obj = None
            if isinstance(obj, dict):
                records.append(obj)
                error_value = obj.get("error") or obj.get("exception")
                code_value = obj.get("code") or obj.get("error_code")
                if error_value or code_value:
                    add_error(
                        code_value if code_value is not None else extract_error_code(str(error_value)),
                        error_value or json.dumps(obj, ensure_ascii=False),
                    )
                continue
        lowered = line.lower()
        # gallery-dl 의 `# <path>` 는 "건너뜀(이미 존재/필터)" 표시이지 오류가 아니다.
        if line.startswith("#"):
            continue
        # `[twitter][info] Waiting for 12 minutes until ... (rate limit)` 처럼
        # info 레벨 안내문은 실패가 아니다(gallery-dl 이 스스로 대기/재개한다).
        # 문구에 "rate limit" 이 들어 있어 오류로 오탐되던 문제를 막는다.
        if _INFO_LOG_RE.match(line):
            continue
        if any(hint in lowered for hint in _ERROR_HINTS) or _STATUS_HINT_RE.search(line):
            add_error(extract_error_code(line), line)

    return {"records": records, "errors": errors}


class CancelToken:
    """실행 중인 gallery-dl 프로세스를 외부(원격 정지 등)에서 취소하는 신호.

    서버가 소스별로 하나씩 만들어 `collect_with_failover` 에 넘기고, 정지 요청이
    `cancel()` 을 호출하면 대기 중인 프로세스를 즉시 종료한다.
    """

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._process = None

    def bind(self, process) -> None:
        """실행 프로세스 등록. 이미 취소된 상태면 즉시 종료한다."""
        self._process = process
        if process is not None and self.cancelled:
            self._kill(process)

    def unbind(self, process) -> None:
        if self._process is process:
            self._process = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> bool:
        """취소 신호를 세우고 실행 중 프로세스를 종료한다(이미 취소됐으면 False)."""
        already = self._event.is_set()
        self._event.set()
        self._kill(self._process)
        return not already

    @staticmethod
    def _kill(process) -> None:
        terminate_process_tree(process)


async def start_process(command: list[str], cwd: str | None = None, env: dict | None = None):
    return await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
    )


def child_env(extra: dict | None = None) -> dict:
    """자식 프로세스 환경.

    stdout 이 파이프면 파이썬은 블록 버퍼링(8KB)이라 진행 줄이 한참 뒤에 몰려
    도착하거나 프로세스가 끝날 때까지 나오지 않는다. 그러면 진행률도, 마지막
    출력 이후 경과로 판정하는 정체 감지도 쓸 수 없다.
    """
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    if extra:
        env.update(extra)
    return env


async def wait_process(process, timeout: int | None = None) -> dict:
    try:
        if timeout:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        else:
            stdout, stderr = await process.communicate()
    except asyncio.TimeoutError:
        terminate_process_tree(process)
        await process.wait()
        return {
            "returncode": None,
            "timeout": True,
            "stdout": "",
            "stderr": "gallery-dl timed out",
        }
    return {
        "returncode": process.returncode,
        "timeout": False,
        "stdout": (stdout or b"").decode("utf-8", "replace"),
        "stderr": (stderr or b"").decode("utf-8", "replace"),
    }


async def execute(command: list[str], cwd: str | None = None, timeout: int | None = None) -> dict:
    process = await start_process(command, cwd=cwd)
    return await wait_process(process, timeout=timeout)


# ---------------------------------------------------------------------------
# Rate limit (Code 88) detection
# ---------------------------------------------------------------------------

RATE_LIMIT_CODES = {"88", "420", "429"}

_RATE_LIMIT_RE = re.compile(
    r"code[\s:=#-]*8{2,}\b|rate[\s_-]?limit|too many requests|"
    r"http\s*(?:error\s*)?429|status\s*(?:code\s*)?[:=]?\s*429|429\s+too\s+many",
    re.IGNORECASE,
)


def is_recovered_rate_text(text) -> bool:
    """gallery-dl 이 스스로 지연 재시도로 넘긴 한도 경고(`... Using 1s delay.`)인지.

    실패가 아니다. 한도 초과로 보면 성공한 런이 error 로 뒤집히고 프로필에 최대 8배
    쿨다운과 24시간 백오프가 붙는다(2026-12-14 deviantart 429 경고 30줄 → 31시간 쿨다운).
    """
    return models.is_recovered_rate_message(text)


def is_rate_limit_text(text: str) -> bool:
    if not text:
        return False
    value = str(text)
    if is_recovered_rate_text(value):
        return False
    return bool(_RATE_LIMIT_RE.search(value))


def is_rate_limit_error(errors) -> bool:
    for entry in errors or []:
        if not isinstance(entry, dict):
            if is_rate_limit_text(entry):
                return True
            continue
        code = str(entry.get("code") or "").strip()
        if code in RATE_LIMIT_CODES:
            return True
        if is_rate_limit_text(entry.get("message") or ""):
            return True
    return False


_AUTH_RE = re.compile(
    r"\block(?:ed|out)\b|\bsuspend(?:ed)?\b|\bunauthorized\b|\bforbidden\b|"
    r"\blogin\b|\bsign[\s-]?in\b|\bauthenticat",
    re.IGNORECASE,
)
_SHORT_RATE_RE = re.compile(
    r"http\s*(?:error\s*)?429|status\s*(?:code\s*)?[:=]?\s*429|429\s+too\s+many",
    re.IGNORECASE,
)


def classify_error(errors) -> str:
    """오류 성격 분류: rate_limit(88) | short_rate(429) | auth | other."""
    kinds: set[str] = set()
    for entry in errors or []:
        if isinstance(entry, dict):
            code = str(entry.get("code") or "").strip()
            text = str(entry.get("message") or "")
        else:
            code = ""
            text = str(entry)
        if is_recovered_rate_text(text):
            # gallery-dl 이 스스로 지연 재시도로 회복한 경고는 실패도 한도 초과도 아니다.
            # 여기서 429 로 판정하면 성공한 런이 페널티(쿨다운/백오프)를 받는다.
            continue
        if code == "429" or _SHORT_RATE_RE.search(text):
            kinds.add("short_rate")
        if code == "88" or is_rate_limit_text(text):
            kinds.add("rate_limit")
        if code in ("401", "403") or _AUTH_RE.search(text):
            kinds.add("auth")
    if "rate_limit" in kinds:
        return "rate_limit"
    if "short_rate" in kinds:
        return "short_rate"
    if "auth" in kinds:
        return "auth"
    return "other"


# Cloudflare 챌린지로 막히는 사이트. cf_clearance 가 없거나 만료되면
# gallery-dl 은 매 주기 403 ChallengeError 만 남기고 수집하지 못한다.
CLEARANCE_SITES = {"furaffinity", "the-collection"}

_CHALLENGE_RE = re.compile(r"cloudflare|challenge", re.IGNORECASE)


def is_challenge_error(errors) -> bool:
    """오류 목록에 Cloudflare 챌린지 차단이 섞여 있는지."""
    for entry in errors or []:
        if isinstance(entry, dict):
            text = str(entry.get("message") or "")
        else:
            text = str(entry)
        if _CHALLENGE_RE.search(text):
            return True
    return False


def clearance_required(site) -> bool:
    return str(site or "").strip().lower() in CLEARANCE_SITES


def clearance_user_agent(site, profile) -> str | None:
    """cf_clearance 를 발급한 브라우저의 UA.

    cf_clearance 는 IP·UA·지문에 묶인다. 쿠키만 넘기고 gallery-dl 기본 UA 로
    요청하면 같은 IP 에서도 403 이 떨어진다(the-collection 에서 확인).
    """
    if not profile or not clearance_required(site):
        return None
    return browser_manager.stored_user_agent(
        profile.get("context_dir"), profile.get("id")
    )


async def _ensure_clearance(site, profile, url, force: bool = False) -> dict | None:
    """차단 사이트는 실행 전에 cf_clearance 신선도를 보장한다(필요할 때만 창을 띄운다)."""
    if not profile or not clearance_required(site):
        return None
    if not browser_manager.is_available():
        return {"ok": False, "reason": "playwright_missing"}
    try:
        return await browser_manager.refresh_clearance(
            profile.get("id"), url, force=force
        )
    except Exception as exc:  # 갱신 실패가 수집 자체를 막지는 않는다
        return {"ok": False, "reason": "error", "error": str(exc)[:200]}


_CLEARANCE_REASONS = {
    "challenge": "챌린지 통과 실패",
    "navigate": "페이지 접속 실패",
    "busy": "다른 브라우저 사용 중",
    "playwright_missing": "playwright 미설치",
    "profile_missing": "프로파일 없음",
    "error": "갱신 오류",
}


def _clearance_message(prefix: str, result: dict | None) -> str:
    """cf_clearance 갱신 결과를 로그 한 줄로 만든다."""
    result = result or {}
    if result.get("reason") == "fresh":
        detail = "기존 쿠키 유지"
    elif result.get("ok"):
        detail = "%ss 만에 통과" % result.get("seconds")
    else:
        detail = _CLEARANCE_REASONS.get(
            str(result.get("reason") or ""), str(result.get("reason") or "알 수 없음")
        )
    state = "재발급" if result.get("cleared") else "미갱신"
    return "%s · cf_clearance %s (%s)" % (prefix, state, detail)



# 정체 판정에서 "출력 없음"만 보면 정상 실행을 끊는다. gallery-dl 은 신규 글이
# 없으면 목록·게시물을 훑기만 하고 아무 줄도 찍지 않는다. 실측(2026-12-17):
# furaffinity - knifedragon 정상 실행 38분, lightspirit 69분이 조용했고,
# 20분 침묵을 정체로 본 감시가 furaffinity 4건·naverwebtoon 3건을 잘랐다.
# 요청이 나가는 동안에는 커널 I/O 카운터가 늘어나므로 그 증가를 활동으로 친다.
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_io_reader = None


def _make_io_reader():
    """프로세스 I/O 누적 바이트 판독기를 만든다."""
    import ctypes

    if os.name == "nt":
        from ctypes import wintypes

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetProcessIoCounters.restype = wintypes.BOOL
        kernel32.GetProcessIoCounters.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_IO_COUNTERS),
        )
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

        def read_total(pid: int):
            handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return None
            try:
                counters = _IO_COUNTERS()
                if not kernel32.GetProcessIoCounters(handle, ctypes.byref(counters)):
                    return None
                return (
                    counters.ReadTransferCount
                    + counters.WriteTransferCount
                    + counters.OtherTransferCount
                )
            finally:
                kernel32.CloseHandle(handle)

        return read_total

    def read_total(pid: int):
        with open("/proc/%d/io" % pid, "r", encoding="ascii") as fh:
            return sum(
                int(line.split(":", 1)[1])
                for line in fh
                if line.startswith(("rchar:", "wchar:"))
            )

    return read_total


def process_io_total(pid) -> int | None:
    """프로세스가 지금까지 주고받은 바이트 누적. 읽을 수 없으면 None."""
    global _io_reader
    if not pid:
        return None
    if _io_reader is None:
        try:
            _io_reader = _make_io_reader() or False
        except Exception:
            _io_reader = False
    if not _io_reader:
        return None
    try:
        return _io_reader(int(pid))
    except Exception:
        return None


def _child_pids(pid: int) -> list[int]:
    """직계 자식 프로세스 목록. 읽을 수 없으면 빈 목록."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class _PROCESSENTRY32(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_char * 260),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
            if snapshot == -1:
                return []
            try:
                entry = _PROCESSENTRY32()
                entry.dwSize = ctypes.sizeof(_PROCESSENTRY32)
                found = []
                ok = kernel32.Process32First(snapshot, ctypes.byref(entry))
                while ok:
                    if entry.th32ParentProcessID == pid:
                        found.append(int(entry.th32ProcessID))
                    ok = kernel32.Process32Next(snapshot, ctypes.byref(entry))
                return found
            finally:
                kernel32.CloseHandle(snapshot)

        found = []
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open("/proc/%s/stat" % name, "r", encoding="ascii") as fh:
                    fields = fh.read().rsplit(")", 1)[1].split()
            except OSError:
                continue
            if len(fields) > 1 and fields[1] == str(pid):
                found.append(int(name))
        return found
    except Exception:
        return []


def process_tree_io_total(pid, depth: int = 4) -> int | None:
    """pid 와 그 자손이 주고받은 바이트 합계. 읽을 수 없으면 None.

    Windows 의 가상환경 `python.exe` 는 실제 인터프리터를 자식으로 띄우는
    런처라, 런처 pid 만 보면 I/O 가 0 으로 남는다(2026-12-17 실측: 런처 증가 0,
    자식 333KB). 그래서 트리 합계로 활동을 본다.
    """
    total = process_io_total(pid)
    if total is None or depth <= 0:
        return total
    for child in _child_pids(int(pid)):
        sub = process_tree_io_total(child, depth - 1)
        if sub:
            total += sub
    return total


async def wait_process_streaming(
    process,
    timeout: int | None = None,
    rate_limit_probe=None,
    on_line=None,
    stall_timeout: float | None = None,
) -> dict:
    """stdout/stderr를 한 줄씩 읽으며 진행 중 한도 초과(Code 88)를 조기 감지한다.

    감지 즉시 프로세스를 종료(kill)하여 남은 요청을 차단하고,
    수집된 출력으로 gallery-dl 결과를 파싱한다.
    `on_line` 은 stdout 줄 단위 진행 콜백(다운로드/건너뜀 집계용)이다.
    stderr 는 오류 로그라 집계 대상이 아니다.

    한도 초과 감지는 **로그(stderr) 줄에만** 건다. stdout 은 파일 경로이거나
    `-J` 더프 JSON 이라, `"height": 429` 같은 메타데이터 값이 응답 코드 429 로
    오인되어 실행이 중간에 죽고 프로파일에 쿨다운이 붙는다(2026-12-17 deviantart
    감사: 2.3초 만에 종료, 요청 4건).

    `stall_timeout`(초)을 주면 마지막 활동 이후 그만큼 조용할 때 정체로 보고 끊는다.
    벽시계 상한(`timeout`)만으로는 "느리지만 진행 중"과 "연결이 붙은 채 멈춤"이
    구분되지 않아, 신규 0건인 실행이 상한을 다 채울 때까지 매달린다.
    활동 신호는 출력 줄과 **프로세스 I/O 누적 증가** 둘이다. 출력만 보면 신규 글이
    없어 조용한 정상 실행을 끊는다(위 `process_io_total` 주석 참조).
    """
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    state = {"rate_limited": False, "stalled": False, "last_activity": time.monotonic()}

    async def _read(stream, sink, progress: bool = False, probe: bool = False):
        if stream is None:
            return
        while True:
            try:
                raw = await stream.readline()
            except (ValueError, RuntimeError):
                break
            if not raw:
                break
            state["last_activity"] = time.monotonic()
            text = raw.decode("utf-8", "replace")
            sink.append(text)
            if progress and on_line is not None:
                try:
                    on_line(text)
                except Exception:  # 진행 콜백 실패가 수집을 막지 않도록
                    pass
            if probe and rate_limit_probe and not state["rate_limited"] \
                    and rate_limit_probe(text):
                state["rate_limited"] = True
                terminate_process_tree(process)

    async def _watch_stall():
        limit = float(stall_timeout or 0)
        if limit <= 0:
            return
        interval = max(1.0, min(30.0, limit / 4.0))
        io_before = process_tree_io_total(process.pid)
        while True:
            await asyncio.sleep(interval)
            io_now = process_tree_io_total(process.pid)
            if io_now is not None and io_before is not None and io_now > io_before:
                state["last_activity"] = time.monotonic()
            io_before = io_now
            if time.monotonic() - state["last_activity"] >= limit:
                state["stalled"] = True
                terminate_process_tree(process)
                return

    # stderr 가 없으면(병합 모드) 로그가 stdout 으로 오므로 그때만 stdout 을 본다.
    probe_stdout = process.stderr is None
    readers = [
        asyncio.create_task(
            _read(process.stdout, stdout_lines, progress=True, probe=probe_stdout)
        )
    ]
    if process.stderr is not None:
        readers.append(
            asyncio.create_task(_read(process.stderr, stderr_lines, probe=True))
        )
    watchdog = asyncio.create_task(_watch_stall())
    timed_out = False
    try:
        if timeout:
            await asyncio.wait_for(asyncio.gather(*readers), timeout)
        else:
            await asyncio.gather(*readers)
    except asyncio.TimeoutError:
        timed_out = True
        terminate_process_tree(process)
    finally:
        watchdog.cancel()
    await process.wait()
    return {
        "returncode": process.returncode,
        "timeout": timed_out,
        "stalled": bool(state["stalled"]),
        "rate_limited": state["rate_limited"],
        "stdout": "".join(stdout_lines),
        "stderr": "".join(stderr_lines),
    }


# ---------------------------------------------------------------------------
# Failover + organic cooldown/capacity learning engine
# ---------------------------------------------------------------------------

PACING_MIN_SECONDS = 0.5
PACING_MAX_SECONDS = 30.0

# 그룹 공유 한도 직렬화용 세마포어 (프로세스 내 태스크 기준)
_group_semaphores: dict[int, asyncio.Semaphore] = {}


def _group_semaphore(group_id: int, limit: int) -> asyncio.Semaphore:
    limit = max(1, int(limit or 1))
    sem = _group_semaphores.get(group_id)
    if sem is None:
        sem = asyncio.Semaphore(limit)
        _group_semaphores[group_id] = sem
    return sem


def _now() -> datetime:
    return datetime.now()


def _db_acquire_profile(group_id):
    session = get_session()
    try:
        return models.acquire_profile_for_group(session, group_id)
    finally:
        session.close()


def _db_seconds_until(group_id):
    session = get_session()
    try:
        return models.seconds_until_next_available(session, group_id)
    finally:
        session.close()


def _db_acquire_single_profile(profile_id):
    session = get_session()
    try:
        return models.acquire_single_profile(session, profile_id)
    finally:
        session.close()


def _db_single_wait(profile_id):
    session = get_session()
    try:
        return models.single_profile_wait_seconds(session, profile_id)
    finally:
        session.close()


def _db_group(group_id):
    session = get_session()
    try:
        return models.get_group_runtime(session, group_id)
    finally:
        session.close()


def _db_add_usage(profile_id, amount):
    session = get_session()
    try:
        return models.profile_add_usage(session, profile_id, amount)
    finally:
        session.close()


def _db_apply_rate_limit(profile_id, kind, source_id):
    session = get_session()
    try:
        return models.profile_apply_rate_limit(session, profile_id, kind=kind, source_id=source_id)
    finally:
        session.close()


def _db_record_recovery(profile_id, usage_delta, run_seconds, source_id, started_at, ended_at):
    session = get_session()
    try:
        return models.profile_record_recovery(
            session,
            profile_id,
            usage_delta=usage_delta,
            run_seconds=run_seconds,
            source_id=source_id,
            started_at=started_at,
            ended_at=ended_at,
        )
    finally:
        session.close()


def _db_group_rate_limit(group_id, profile_id):
    session = get_session()
    try:
        return models.group_register_rate_limit(session, group_id, profile_id)
    finally:
        session.close()


def _db_egress_success(profile_id, usage_delta, run_seconds=None):
    session = get_session()
    try:
        profile = session.get(models.Profile, profile_id)
        if profile is None:
            return None
        return models.egress_record_success(
            session, profile, usage_delta=usage_delta, run_seconds=run_seconds
        )
    finally:
        session.close()


def _db_egress_pressure(profile_id, kind, usage_delta=0):
    session = get_session()
    try:
        profile = session.get(models.Profile, profile_id)
        if profile is None:
            return None
        return models.egress_record_pressure(
            session, profile, kind=kind, usage_delta=usage_delta
        )
    finally:
        session.close()


def _db_lock_profile(profile_id, source_id):
    session = get_session()
    try:
        return models.lock_profile_for_auth(session, profile_id, source_id=source_id)
    finally:
        session.close()


def _db_profile_lock_state(profile_id, group_id):
    session = get_session()
    try:
        return models.profile_lock_state(
            session, profile_id=profile_id, group_id=group_id
        )
    finally:
        session.close()


def _clamp_pacing(value) -> float:
    return max(0.0, min(PACING_MAX_SECONDS, max(PACING_MIN_SECONDS, float(value or 0.0))))


def _pacing_band(profile, group) -> tuple[float, float] | None:
    """학습된 요청 간격 + 랜덤 지연 폭을 gallery-dl sleep-request 범위로 만든다.

    - 프로파일이 학습한 pace/jitter 밴드(``pace_band``)가 1순위다.
    - 아직 간격을 학습하지 않았으면 실측 처리량(rate)으로 단일 간격을 추정한다.
    - 그룹 pace 와 이그레스(사이트 + 프록시) 공유 pace 는 하한(floor)으로만 작용한다
      (그룹/이그레스가 더 느리면 그 값을 따른다).
    """
    low = high = 0.0
    if profile:
        band = profile.get("pace_band") or []
        pace = float(profile.get("pace_seconds") or 0.0)
        jitter = float(profile.get("pace_jitter") or 0.0)
        if len(band) >= 2 and float(band[1]) > 0:
            low, high = float(band[0]), float(band[1])
        elif pace > 0:
            low = _clamp_pacing(pace * (1.0 - jitter))
            high = _clamp_pacing(pace * (1.0 + jitter))
        if high <= 0:
            rate = float(profile.get("learned_rate_per_hour") or 0.0)
            if rate > 0:
                low = high = _clamp_pacing(3600.0 / rate)
    floors = []
    if group and group.get("pace_seconds"):
        floors.append(group.get("pace_seconds"))
    egress = (profile or {}).get("egress") or {}
    if egress.get("pace_seconds"):
        floors.append(egress.get("pace_seconds"))
    for floor in floors:
        floor_pace = _clamp_pacing(floor)
        low = max(low, floor_pace)
        high = max(high, floor_pace)
    if high <= 0:
        return None
    low = _clamp_pacing(low)
    high = max(low, _clamp_pacing(high))
    return (round(low, 3), round(high, 3))


def _sleep_request_value(band, sleep_request) -> tuple | None:
    """학습 밴드와 전역/아이템 sleep-request min-max 를 합쳐 최종 범위를 만든다.

    우선순위: 학습/개입 밴드 > 아이템 > 전역 (여기서는 전달된 sleep_request 기준).
    - 밴드 없고 sleep_request 없으면 None(옵션 미주입)
    - 밴드만 있으면 (min,max) 그대로 — gallery-dl 이 범위 안에서 무작위로 고른다.
    - 둘 다 있으면 각각 더 느린 쪽으로 합친다.
    """
    sr = None
    if isinstance(sleep_request, (list, tuple)) and sleep_request:
        try:
            if len(sleep_request) >= 2:
                sr = (float(sleep_request[0]), float(sleep_request[1]))
            else:
                value = float(sleep_request[0])
                sr = (value, value)
        except (TypeError, ValueError):
            sr = None
    if band and float(band[1] or 0.0) > 0:
        if sr is None:
            return (float(band[0]), float(band[1]))
        low = max(sr[0], float(band[0]))
        high = max(sr[1], float(band[1]))
        return (low, max(low, high))
    return sr


def profile_proxy_option(profile) -> list[str]:
    """프로파일 `proxy_url` → gallery-dl extractor 옵션.

    `extractor.<카테고리>.proxy` 는 config 파일의 같은 키를 덮어쓰므로, 프로파일 프록시가
    사이트 기본 프록시(`data/gallery-dl.conf`)보다 우선한다. 수집 요청과 파일 다운로드가
    같은 세션을 쓰므로 양쪽에 함께 걸린다. 앱의 site 값과 추출기 카테고리가 다른
    사이트(kemono → pawchive)는 `site_url.gdl_categories` 로 편다. 그 이름이
    gallery-dl 카테고리와 다르면 이 옵션은 무시되고 config 값이 그대로 쓰인다(부작용 없음).
    """
    if not profile:
        return []
    proxy_url = str(profile.get("proxy_url") or "").strip()
    categories = site_url.gdl_categories(profile.get("site"))
    if not proxy_url or not categories:
        return []
    options: list[str] = []
    for category in categories:
        options.extend(["-o", "extractor.%s.proxy=%s" % (category, proxy_url)])
    return options


async def _wait_for_profile(group_id, wait_cap_seconds: int, cancel_token=None) -> dict | None:
    """그룹 내 가용 계정이 나올 때까지 (쿨다운/그룹 쿨다운 해제 시각까지) 대기 후 반환.

    `cancel_token`이 있으면 1초 단위로 분할 대기하며 취소 시 즉시 None을 반환한다.
    """
    if not group_id:
        return None
    while True:
        if cancel_token is not None and cancel_token.cancelled:
            return None
        profile = await asyncio.to_thread(_db_acquire_profile, group_id)
        if profile:
            return profile
        wait_seconds = await asyncio.to_thread(_db_seconds_until, group_id)
        if wait_seconds is None:
            return None
        sleep_for = min(max(wait_seconds, 1.0), max(1, wait_cap_seconds)) + 0.5
        # 1초 단위로 나눠 취소token을 확인한다(긴 sleep 중 취소가 지연되지 않게).
        remaining = sleep_for
        while remaining > 0:
            if cancel_token is not None and cancel_token.cancelled:
                return None
            step = min(1.0, remaining)
            await asyncio.sleep(step)
            remaining -= step


async def _wait_for_single_profile(profile_id, wait_cap_seconds: int, cancel_token=None) -> dict | None:
    """단일 프로파일이 가용해질 때까지 (쿨다운 해제 시각까지) 대기 후 반환.

    `cancel_token`이 있으면 1초 단위로 분할 대기하며 취소 시 즉시 None을 반환한다.
    """
    if not profile_id:
        return None
    while True:
        if cancel_token is not None and cancel_token.cancelled:
            return None
        profile = await asyncio.to_thread(_db_acquire_single_profile, profile_id)
        if profile:
            return profile
        wait_seconds = await asyncio.to_thread(_db_single_wait, profile_id)
        if wait_seconds is None:
            return None
        sleep_for = min(max(wait_seconds, 1.0), max(1, wait_cap_seconds)) + 0.5
        remaining = sleep_for
        while remaining > 0:
            if cancel_token is not None and cancel_token.cancelled:
                return None
            step = min(1.0, remaining)
            await asyncio.sleep(step)
            remaining -= step


def profile_cooldown_wait(profile_id) -> float | None:
    """프로파일 쿨다운 해제까지 남은 초. 대기 없이 조회만 한다(슬롯 회피 판단용)."""
    if not profile_id:
        return None
    return _db_single_wait(profile_id)


def group_cooldown_wait(group_id) -> float | None:
    """그룹에 지금 쓸 수 있는 계정이 없을 때 해제까지 남은 초. 대기 없이 조회만 한다.

    `_wait_for_profile` 과 같은 판정(가용 계정 우선)을 쓴다. 그룹에 쓸 수 있는 계정이
    하나라도 있으면 대기할 이유가 없으므로 None 이다.
    """
    if not group_id:
        return None
    if _db_acquire_profile(group_id):
        return None
    return _db_seconds_until(group_id)


def _db_set_source_config(source_id, values):
    session = get_session()
    try:
        return models.set_source_config_values(session, source_id, values)
    finally:
        session.close()


# 갤러리 끝까지 가는 역스캔은 목록만 수만 장이다(수인 갤러리는 2만 페이지가 2022년).
# 한 실행에 다 훑으면 몇십 시간짜리 실행이 되고, 끝난 직후 다음 주기가 다시 시작한다.
# 실행마다 정해진 페이지 수만 내려가고 커서를 남겨 다음 실행이 이어받는다.
DC_SCAN_PAGES_PER_RUN = 900
# 한 실행이 끝난 뒤 목록이 밀린 만큼(새 글이 올라오면 페이지가 뒤로 밀린다) 겹쳐 본다.
DC_SCAN_OVERLAP_PAGES = 5
DC_SCAN_CURSOR_KEY = "__scan_cursor"
DC_SCAN_DONE_KEY = "__scan_done"
# 아카이브를 끝낸 뒤에도 최신 글은 계속 봐야 한다.
DC_SCAN_HEAD_PAGES = 3


def _dcinside_cursor(config: dict) -> int:
    """소스 config 에 저장된 역스캔 커서(없거나 깨졌으면 0)."""
    try:
        return max(0, int(config.get(DC_SCAN_CURSOR_KEY) or 0))
    except (TypeError, ValueError):
        return 0


def _dcinside_deep_state(config: dict) -> tuple[int, int]:
    """(이어받을 페이지, 이번 실행 페이지 상한)."""
    if config.get(DC_SCAN_DONE_KEY):
        # 아카이브를 끝낸 뒤 다시 전체 모드로 돌린 경우: 최신 페이지만 본다.
        return 1, DC_SCAN_HEAD_PAGES
    cursor = _dcinside_cursor(config)
    try:
        budget = int(config.get("scan_pages_per_run") or DC_SCAN_PAGES_PER_RUN)
    except (TypeError, ValueError):
        budget = DC_SCAN_PAGES_PER_RUN
    if budget <= 0:
        budget = DC_SCAN_PAGES_PER_RUN
    resume = max(1, cursor - DC_SCAN_OVERLAP_PAGES) if cursor > 0 else 1
    return resume, budget


def _dcinside_error_kind(errors) -> str:
    """디시 수집 오류 → 학습 카테고리(gallery-dl 경로와 같은 이름).

    디시는 한도를 API 로 알려주지 않는다. 429 대신 200 + 차단 문구·빈 본문·반복 실패로
    답하므로, 그 신호를 한도 초과로 해석해야 프로파일이 간격을 학습한다.
    """
    codes = {
        str(entry.get("code") or "")
        for entry in (errors or [])
        if isinstance(entry, dict)
    }
    if codes & {"blocked", "repeated_failure", "empty_list", "empty_page"}:
        return "rate_limit"
    if any(code.startswith("http_429") for code in codes):
        return "short_rate"
    if "login_required" in codes:
        return "auth"
    if "network" in codes or any(code.startswith("http_5") for code in codes):
        return "network"
    return ""


async def _collect_dcinside(
    source,
    directory: str,
    *,
    date_after,
    date_filter,
    sleep_request,
    retries,
    profile,
    attempts: int,
    cancel_token,
    on_started,
    on_line,
    before_count: int,
    max_pages: int | None = None,
    group=None,
    group_id: int | None = None,
) -> dict:
    """디시인사이드 갤러리 수집(앱이 직접 목록을 훑는다).

    돌려주는 dict 는 gallery-dl 경로와 같은 계약이다(ok/errors/usage_delta/profile…).
    그래서 `_collect_source` 의 성공·실패 처리·실행 기록·색인이 그대로 동작한다.

    페이싱도 같은 계약을 쓴다. 프로파일이 학습한 간격(`_pacing_band`)으로 목록·게시물
    요청을 띄우고, 결과(성공/차단)를 다시 프로파일에 학습시켜 디시의 실제 한도에
    수렴시킨다.
    """
    cookie_path = None
    if profile:
        candidate = browser_manager.cookie_file_path(
            profile.get("context_dir"), profile.get("id")
        )
        if os.path.isfile(candidate):
            cookie_path = candidate
    if on_started is not None:
        await on_started(source.get("id"), dcinside.describe_command(source, directory))

    # 갤러리-dl 경로는 `--sleep-request` 로 학습 밴드를 넣는다. 디시는 같은 값을 직접
    # sleep_request 로 받는다(설정값이 있으면 더 느린 쪽을 따른다).
    pacing = _sleep_request_value(_pacing_band(profile, group), sleep_request)
    config = dcinside.source_config(source)
    # 전체 수집(`max_pages=0`)만 깊은 역스캔이다. 실행마다 페이지 예산만큼 내려가고
    # 커서를 남겨 다음 실행이 이어받는다. 아카이브 끝까지 갔으면(`__scan_done`) 새 글만
    # 보도록 증분으로 되돌린다.
    deep = bool(max_pages is not None and int(max_pages) <= 0)
    resume_page, page_budget = _dcinside_deep_state(config) if deep else (1, 0)

    def _cancelled() -> bool:
        return cancel_token is not None and cancel_token.cancelled

    def _run() -> dict:
        proxy = (profile or {}).get("proxy_url") or None
        target = dcinside.parse_target(source) or {}
        if target.get("kind") == dcinside.KIND_POST:
            # 게시물 단건을 소스로 등록한 경우. 목록을 훑으면 갤러리 전체를 받는다.
            return dcinside.collect_post(
                source,
                str(source.get("url") or ""),
                directory,
                cookie_path=cookie_path,
                proxy=proxy,
                retries=int(retries) if retries is not None else 2,
                on_line=on_line,
            )
        return dcinside.collect(
            source,
            directory,
            date_after=date_after,
            date_filter=date_filter,
            sleep_request=pacing,
            cookie_path=cookie_path,
            proxy=proxy,
            cancelled=_cancelled,
            on_line=on_line,
            retries=int(retries) if retries is not None else 2,
            max_pages=max_pages,
            resume_page=resume_page,
            page_budget=page_budget,
        )

    started_at = _now()
    started_monotonic = time.monotonic()
    outcome = await asyncio.to_thread(_run)
    run_seconds = max(0.0, time.monotonic() - started_monotonic)
    ended_at = _now()
    after_count = await asyncio.to_thread(utils.count_directory_files, directory, False)
    usage_delta = max(0, after_count - before_count)
    kind = _dcinside_error_kind(outcome.get("errors"))
    rate_limited = kind in ("rate_limit", "short_rate")
    if on_line is not None and outcome.get("posts_written"):
        # 본문·댓글은 파일이 아니라 `.metadata/posts/*.json` 으로 남으므로 내려받은 파일
        # 줄만 보면 안 보인다. 실행 로그에 한 줄로 남겨 무엇이 얼마나 쌓였는지 보이게 한다.
        # `[site]` 로 시작해야 서버의 다운로드/건너뜀 집계에 섞이지 않는다.
        excluded = outcome.get("comments_excluded") or 0
        on_line(
            "[dcinside] 본문·댓글 %d건 기록(댓글 %d개%s)"
            % (
                outcome["posts_written"],
                outcome.get("comments_collected") or 0,
                ", %d개 배제" % excluded if excluded else "",
            )
        )
    detail = {
        key: outcome.get(key)
        for key in (
            "kind",
            "board",
            "search",
            "gallog",
            "gallog_path",
            "scanned",
            "filtered",
            "pages",
            "new_posts",
            "posts_written",
            "comments_collected",
            "comments_excluded",
            "comment_errors",
            "downloaded",
            "failed",
            "note",
            "walk",
        )
        if outcome.get(key) is not None
    }
    if deep and not outcome.get("cancelled"):
        # 다음 실행이 이어받을 위치를 남긴다. 취소된 실행은 진행을 저장하지 않는다
        # (중간에 끊긴 페이지를 건너뛰면 그 구간의 글을 영영 못 본다).
        if outcome.get("reached_end") and outcome.get("kind") != dcinside.KIND_SEARCH:
            await asyncio.to_thread(
                _db_set_source_config,
                source.get("id"),
                {
                    DC_SCAN_DONE_KEY: True,
                    DC_SCAN_CURSOR_KEY: 0,
                    # 아카이브를 끝냈으므로 이후 실행은 새 글만 본다.
                    "date_mode": "incremental",
                },
            )
            detail["note"] = "갤러리 끝까지 훑었습니다. 다음 실행부터는 새 글만 받습니다."
            detail["scan_done"] = True
        elif outcome.get("next_page"):
            next_page = int(outcome["next_page"])
            saved = _dcinside_cursor(config)
            if next_page > saved:
                await asyncio.to_thread(
                    _db_set_source_config,
                    source.get("id"),
                    {DC_SCAN_CURSOR_KEY: next_page},
                )
                detail["scan_cursor"] = next_page
            else:
                # 이번 실행이 이미 저장된 위치를 넘지 못했다(1페이지에서 차단·세션 만료 등).
                # 그대로 저장하면 수천 쪽 진행이 1쪽으로 되돌아간다. 역스캔은 아래로만
                # 가므로 커서는 뒤로 옮기지 않는다.
                detail["scan_cursor_kept"] = saved

    if outcome.get("cancelled"):
        return {
            "ok": False,
            "cancelled": True,
            "returncode": None,
            "errors": [],
            "rate_limited": False,
            "profile": None,
            "attempts": attempts,
            "failovers": [],
            "usage_delta": usage_delta,
            "files_written": int(detail.get("downloaded") or 0),
            "dcinside": detail,
        }

    ok = bool(outcome.get("ok"))
    if profile:
        if ok and not rate_limited:
            # 성공 실행의 실측 처리량(usage_delta/run_seconds)이 다음 간격의 근거가 된다.
            await asyncio.to_thread(
                _db_record_recovery,
                profile["id"],
                usage_delta,
                run_seconds,
                source.get("id"),
                started_at,
                ended_at,
            )
            await asyncio.to_thread(
                _db_egress_success, profile["id"], usage_delta, run_seconds
            )
        elif rate_limited:
            if usage_delta:
                await asyncio.to_thread(_db_add_usage, profile["id"], usage_delta)
            await asyncio.to_thread(
                _db_apply_rate_limit, profile["id"], kind, source.get("id")
            )
            await asyncio.to_thread(_db_group_rate_limit, group_id, profile["id"])
            await asyncio.to_thread(
                _db_egress_pressure, profile["id"], kind, usage_delta
            )
        elif kind == "auth":
            # 200 + 로그인 페이지. 쿠키 없이 계속 돌면 매 주기 같은 오류만 쌓인다.
            await asyncio.to_thread(_db_lock_profile, profile["id"], source.get("id"))
    return {
        "ok": ok,
        "returncode": 0 if ok else 1,
        "errors": list(outcome.get("errors") or []),
        "rate_limited": rate_limited,
        "profile": profile,
        "is_probe": bool(profile and profile.get("is_probe")),
        "attempts": attempts,
        "failovers": [],
        "usage_delta": usage_delta,
        # 이 어댑터는 파일을 직접 저장하므로 몇 개를 남겼는지 안다. 실행 기록의
        # `new_files` 는 이 값을 쓴다 — 전후 폴더 개수 차이는 실행 중에 지워진 파일을
        # 못 보고, 실행 도중 파일이 옮겨지면 음수까지 나온다.
        "files_written": int(detail.get("downloaded") or 0),
        "dcinside": detail,
    }


async def collect_with_failover(
    source: dict,
    directory: str,
    options: list[str],
    date_after: str | None,
    group_id: int | None,
    on_started=None,
    log_errors=None,
    max_failovers: int = 5,
    wait_cap_seconds: int = 3600,
    profile_id: int | None = None,
    date_filter: str | None = None,
    sleep: tuple | list | None = None,
    sleep_request: tuple | list | None = None,
    retries: int | None = None,
    timeout: float | None = None,
    limit_rate: str | None = None,
    metadata_yaml: bool = False,
    cancel_token: "CancelToken | None" = None,
    on_line=None,
    log_info=None,
    run_timeout: float | None = None,
    stall_timeout: float | None = None,
    max_pages: int | None = None,
) -> dict:
    """단일 소스 수집을 프로파일 로테이션과 유기적 한도 학습 루프로 감싼다.

    - 선제적 선택 + 그룹 공유 한도 직렬화.
    - 학습된 처리량 기반 선제적 페이싱(--sleep-request).
    - Code 88/429: 신뢰도 기반 EMA 한도 하향 + 관측 기반 쿨다운 + 즉시 우회.
    - 성공: 처리량/회복 시간/한도를 유기적으로 갱신.
    - `run_timeout`/`stall_timeout` 으로 끊긴 실행은 실패가 아니라 미완료로 알린다.
    """
    try:
        _validate_gdl_url(source.get("url"))
    except ValueError as exc:
        # 소스 URL 이 gallery-dl 옵션으로 오인될 수 있는 형태면 프로세스 를 띄우지 않는다.
        return {
            "ok": False,
            "cancelled": False,
            "returncode": None,
            "errors": [{"code": None, "message": str(exc)}],
            "rate_limited": False,
            "profile": None,
            "attempts": 0,
            "failovers": [],
            "usage_delta": 0,
            "files_written": 0,
        }
    await asyncio.to_thread(utils.ensure_dir, directory)
    before_count = await asyncio.to_thread(utils.count_directory_files, directory, False)
    failovers: list[dict] = []
    attempts = 0
    last_errors: list[dict] = []
    last_result: dict = {}
    # 시도가 스트리밍 단계까지 못 가고 끝날 수 있다(프로필 잠금 등). 그때도
    # 반환 dict 의 usage_delta/files_written 을 읽을 수 있도록 여기서 초기화한다.
    usage_delta = 0
    files_written = 0
    group = await asyncio.to_thread(_db_group, group_id) if group_id else None
    clearance_checked_ids: set[int] = set()
    challenge_refreshed = False
    clearance_renewed = False

    while attempts <= max_failovers:
        if cancel_token is not None and cancel_token.cancelled:
            break
        attempts += 1
        held = None
        try:
            if profile_id:
                profile = await _wait_for_single_profile(
                    profile_id, wait_cap_seconds, cancel_token=cancel_token
                )
            else:
                profile = await _wait_for_profile(
                    group_id, wait_cap_seconds, cancel_token=cancel_token
                )

            # 그룹 공유 한도 세마포어는 프로파일 획득 *이후*에 획득한다.
            # 쿨다운 대기를 세마포어 점유 상태에서 보내면 같은 그룹의 다른 수집이
            # 줄 서는 동안_slot을 점유해 처리량이 떨어진다.
            if group and group.get("shared_limit") and profile is not None:
                held = _group_semaphore(group_id, group.get("concurrent_limit") or 1)
                await held.acquire()
                if cancel_token is not None and cancel_token.cancelled:
                    held.release()
                    held = None
                    return {
                        "ok": False,
                        "cancelled": True,
                        "returncode": None,
                        "errors": [],
                        "rate_limited": False,
                        "profile": None,
                        "attempts": attempts,
                        "failovers": failovers,
                        "usage_delta": usage_delta,
                    }

            if profile is None:
                # 잠금(auth 실패) 상태면 쿠키 없이 실행하지 않는다. 그대로 돌리면
                # 인증 오류만 반복하며 로그가 폭증한다(소스 수만큼 매 주기).
                lock_state = await asyncio.to_thread(
                    _db_profile_lock_state, profile_id, group_id
                )
                if lock_state.get("all_locked"):
                    return {
                        "ok": False,
                        "skipped": True,
                        "skip_reason": "profile_locked",
                        "locked": lock_state,
                        "returncode": None,
                        "errors": [],
                        "rate_limited": False,
                        "profile": None,
                        "attempts": attempts,
                        "failovers": failovers,
                        "usage_delta": 0,
                    }

            command_options = list(options)
            # SNI 기반 차단 대상 사이트는 로컬 릴레이를 경유한다. 프로파일 프록시가
            # 있으면 뒤에서 덮어쓰므로(사용자 지정 우선) 여기서 먼저 붙인다.
            command_options.extend(dpi_relay.extractor_option(source.get("site")))
            if profile:
                cookie_path = browser_manager.cookie_file_path(
                    profile.get("context_dir"), profile.get("id")
                )
                if os.path.isfile(cookie_path):
                    command_options.extend(["--cookies", cookie_path])
                command_options.extend(profile_proxy_option(profile))
                # pixiv는 프로파일별 refresh token을 context_dir에 저장해 두면
                # 해당 프로파일 수집에만 주입한다(전역 config 공유 방지).
                if str(source.get("site") or "").strip().lower() == "pixiv" and profile.get("context_dir"):
                    from . import pixiv_auth
                    profile_token = pixiv_auth.load_profile_refresh_token(
                        utils.resolve_context_dir(profile.get("context_dir"))
                    )
                    if profile_token:
                        command_options.extend(
                            ["-o", "extractor.pixiv.refresh-token=%s" % profile_token]
                        )
                profile_id_key = profile.get("id")
                if profile_id_key not in clearance_checked_ids:
                    clearance_checked_ids.add(profile_id_key)
                    refreshed = await _ensure_clearance(
                        source.get("site"), profile, source.get("url")
                    )
                    clearance_renewed = bool((refreshed or {}).get("cleared"))
                    if (
                        refreshed is not None
                        and not refreshed.get("skipped")
                        and log_info is not None
                    ):
                        await log_info(
                            source.get("id"),
                            _clearance_message("차단 대비", refreshed),
                        )
                clearance_ua = clearance_user_agent(source.get("site"), profile)
                if clearance_ua:
                    command_options.extend(["-o", "user-agent=%s" % clearance_ua])
            if dcinside.is_dcinside(source.get("site")) and dcinside.parse_target(source):
                # gallery-dl 의 dcinside 추출기는 게시물 목록·갤로그·검색을 못 훑고
                # 원본 첨부도 놓친다. 수집은 앱이 직접 하지만 프로파일 쿠키·페이싱·결과
                # 계약은 gallery-dl 경로와 같게 맞춘다(아래 _collect_dcinside).
                # run_timeout이 있으면 asyncio.wait_for로 감싸고,
                # rate_limited/auth 실패 시 즉시 return하지 않고 failover 루프를 계속한다.
                dc_task = _collect_dcinside(
                    source,
                    directory,
                    date_after=date_after,
                    date_filter=date_filter,
                    sleep_request=sleep_request,
                    retries=retries,
                    profile=profile,
                    attempts=attempts,
                    cancel_token=cancel_token,
                    on_started=on_started,
                    on_line=on_line,
                    before_count=before_count,
                    max_pages=max_pages,
                    group=group,
                    group_id=group_id,
                )
                if run_timeout:
                    try:
                        dc_result = await asyncio.wait_for(dc_task, timeout=run_timeout)
                    except asyncio.TimeoutError:
                        dc_result = {
                            "ok": False,
                            "timeout": True,
                            "errors": [{"code": None, "message": "wall-clock timeout"}],
                            "rate_limited": False,
                            "usage_delta": 0,
                        }
                else:
                    dc_result = await dc_task
                dc_kind = classify_error(dc_result.get("errors") or [])
                dc_rate_limited = bool(dc_result.get("rate_limited")) or dc_kind in (
                    "rate_limit",
                    "short_rate",
                )
                if (
                    (dc_rate_limited or dc_kind == "auth")
                    and profile
                    and attempts <= max_failovers
                ):
                    # 디시도 gallery-dl 경로와 동일하게 페일오버한다.
                    if dc_result.get("usage_delta"):
                        await asyncio.to_thread(
                            _db_add_usage, profile["id"], dc_result["usage_delta"]
                        )
                    await asyncio.to_thread(
                        _db_apply_rate_limit, profile["id"], dc_kind or "rate_limit", source.get("id")
                    )
                    await asyncio.to_thread(_db_group_rate_limit, group_id, profile["id"])
                    await asyncio.to_thread(
                        _db_egress_pressure, profile["id"], dc_kind or "rate_limit", dc_result.get("usage_delta", 0)
                    )
                    if log_errors is not None:
                        await log_errors(
                            source.get("id"),
                            dc_result.get("errors")
                            or [{"code": None, "message": "dcinside collection failed"}],
                        )
                    failovers.append(profile)
                    continue
                return dc_result
            pacing_band = _pacing_band(profile, group)
            has_sleep_request = any(
                str(opt).startswith("--sleep-request") for opt in command_options
            )
            sr_value = (
                None
                if has_sleep_request
                else _sleep_request_value(pacing_band, sleep_request)
            )

            command = build_command(
                source.get("url"),
                directory=directory,
                options=command_options,
                date_after=date_after,
                date_filter=date_filter,
                sleep=sleep,
                sleep_request=sr_value,
                retries=retries,
                timeout=timeout,
                limit_rate=limit_rate,
            )
            started_at = _now()
            started_monotonic = time.monotonic()
            process = await start_process(command, env=child_env())
            if cancel_token is not None:
                cancel_token.bind(process)
            if on_started is not None:
                await on_started(source.get("id"), command)
            try:
                result = await wait_process_streaming(
                    process,
                    timeout=run_timeout,
                    rate_limit_probe=is_rate_limit_text,
                    on_line=on_line,
                    stall_timeout=stall_timeout,
                )
            finally:
                if cancel_token is not None:
                    cancel_token.unbind(process)
            run_seconds = max(0.0, time.monotonic() - started_monotonic)
            ended_at = _now()

            parsed = parse_output(result.get("stdout", ""), result.get("stderr", ""))
            errors = parsed["errors"]
            kind = classify_error(errors)
            if result.get("rate_limited") and kind == "other":
                # The streaming probe saw a rate-limit phrase and killed the process,
                # so the remaining error log carries no classification. Trust the flag:
                # downstream learning (profile and egress) keys on rate-limit kinds.
                kind = "rate_limit"
            rate_limited = bool(result.get("rate_limited")) or kind in ("rate_limit", "short_rate")

            after_count = await asyncio.to_thread(utils.count_directory_files, directory, False)
            attempt_files = max(0, after_count - before_count)
            files_written += attempt_files
            usage_delta = attempt_files
            before_count = after_count
            last_result = result
            last_errors = errors

            if cancel_token is not None and cancel_token.cancelled:
                # 사용자(원격 포함) 취소: 실패로 기록하지 않고 즉시 종료한다.
                # 이미 내려받은 파일의 .metadata를 정리해 다음 실행에서 재수집되지 않게 한다.
                await asyncio.to_thread(metadata.relocate_metadata, directory)
                return {
                    "ok": False,
                    "cancelled": True,
                    "returncode": result.get("returncode"),
                    "errors": errors,
                    "rate_limited": False,
                    "profile": None,
                    "attempts": attempts,
                    "failovers": failovers,
                    "usage_delta": usage_delta,
                    "files_written": files_written,
                }

            if result.get("returncode") == 0 and not result.get("timeout") and not rate_limited:
                if profile:
                    # 성공 경로에서도 요청 수 기반으로 사용량을 적립한다.
                    # 신규 파일이 0건이어도 최소 1 요청으로 계상해
                    # "신규 0건 순회"의 이그레스/용량 사각지대를 제거한다.
                    req_count = count_requests(result.get("stderr", ""))
                    if req_count > 0:
                        usage_delta = max(1, req_count)
                    else:
                        usage_delta = max(1, attempt_files)
                    await asyncio.to_thread(
                        _db_add_usage, profile["id"], usage_delta
                    )
                    await asyncio.to_thread(
                        _db_record_recovery,
                        profile["id"],
                        usage_delta,
                        run_seconds,
                        source.get("id"),
                        started_at,
                        ended_at,
                    )
                    await asyncio.to_thread(
                        _db_egress_success, profile["id"], usage_delta, run_seconds
                    )
                yaml_count = 0
                await asyncio.to_thread(metadata.relocate_metadata, directory)
                if metadata_yaml and metadata.is_available():
                    yaml_count = await asyncio.to_thread(metadata.convert_directory, directory)
                return {
                    "ok": True,
                    "returncode": result.get("returncode"),
                    "errors": errors,
                    "rate_limited": False,
                    "profile": profile,
                    "is_probe": bool(profile and profile.get("is_probe")),
                    "attempts": attempts,
                    "failovers": failovers,
                    "usage_delta": usage_delta,
                    "files_written": files_written,
                    "yaml_count": yaml_count,
                }

            if rate_limited and profile and attempts <= max_failovers:
                rate_errors = errors or [
                    {"code": "88", "message": "rate limit detected (code 88)"}
                ]
                if usage_delta:
                    await asyncio.to_thread(_db_add_usage, profile["id"], usage_delta)
                await asyncio.to_thread(
                    _db_apply_rate_limit, profile["id"], kind, source.get("id")
                )
                await asyncio.to_thread(_db_group_rate_limit, group_id, profile["id"])
                await asyncio.to_thread(
                    _db_egress_pressure, profile["id"], kind, usage_delta
                )
                if log_errors is not None:
                    await log_errors(source.get("id"), rate_errors)
                failovers.append(profile)
                continue

            if (
                kind == "auth"
                and profile
                and attempts <= max_failovers
                and not challenge_refreshed
                and not clearance_renewed
                and is_challenge_error(errors)
                and clearance_required(source.get("site"))
            ):
                # Cloudflare 챌린지는 인증 실패가 아니다. 프로파일을 잠그면 재로그인
                # 전까지 그 사이트가 통째로 멈추므로, 먼저 브라우저 세션으로
                # cf_clearance 를 다시 받아 1회 재시도한다.
                challenge_refreshed = True
                renewed = await _ensure_clearance(
                    source.get("site"), profile, source.get("url"), force=True
                )
                if log_info is not None:
                    await log_info(
                        source.get("id"), _clearance_message("차단 재시도", renewed)
                    )
                failovers.append(profile)
                continue

            if kind == "auth" and profile and attempts <= max_failovers:
                await asyncio.to_thread(_db_lock_profile, profile["id"], source.get("id"))
                if log_errors is not None:
                    await log_errors(
                        source.get("id"),
                        errors or [{"code": None, "message": "authentication failed"}],
                    )
                failovers.append(profile)
                continue

            break
        finally:
            if held is not None:
                held.release()

    timed_out = bool(last_result.get("timeout"))
    stalled = bool(last_result.get("stalled"))
    # 상한·정체로 끊긴 실행은 실패가 아니라 '미완료'다. 다만 차단·인증 오류가 함께
    # 남았다면 그게 실제 원인이므로 실패로 기록되게 둔다(incomplete 를 세우지 않는다).
    incomplete = False
    if not last_errors:
        if timed_out:
            incomplete = True
            last_errors = [
                {
                    "code": None,
                    "message": "벽시계 제한 시간 초과로 수집을 중단했습니다(%.0f분)."
                    % max(1.0, float(run_timeout or 0) / 60.0),
                }
            ]
        elif stalled:
            incomplete = True
            last_errors = [
                {
                    "code": None,
                    "message": "출력이 %.0f분간 없어 수집을 중단했습니다(정체)."
                    % max(1.0, float(stall_timeout or 0) / 60.0),
                }
            ]
        else:
            last_errors = [
                {"code": None, "message": "gallery-dl exited with a non-zero status"}
            ]
    cancelled = bool(cancel_token is not None and cancel_token.cancelled)
    # 타임아웃·정체·실패로 중단된 경우에도 이미 내려받은 파일의 .metadata를 정리한다.
    # 다음 실행에서 같은 파일을 다시 수집하지 않도록 한다.
    if timed_out or stalled or incomplete or cancelled:
        await asyncio.to_thread(metadata.relocate_metadata, directory)
    return {
        "ok": False,
        "cancelled": cancelled,
        "returncode": last_result.get("returncode"),
        "errors": last_errors,
        "rate_limited": is_rate_limit_error(last_errors),
        "profile": failovers[-1] if failovers else None,
        "attempts": attempts,
        "failovers": failovers,
        "timed_out": timed_out,
        "stalled": stalled,
        "incomplete": incomplete,
        "usage_delta": int(usage_delta or 0),
        "files_written": files_written,
    }


# ---------------------------------------------------------------------------
# Twitter profile identity (/info 1회 조회)
# ---------------------------------------------------------------------------

TWITTER_INFO_TIMEOUT = 60

_SCREEN_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")

_identity_locks: dict[int, asyncio.Lock] = {}


def twitter_info_url(handle, user_id) -> str | None:
    """프로필만 조회하는 `/info` URL.

    `x.com/<handle>`(일반 URL)로 돌리면 tweets/with_replies 자식 추출기가 붙어
    요청이 늘어난다. `/info` 는 GraphQL 1회로 끝난다(`TwitterInfoExtractor` →
    `api.user_by_screen_name` 또는 `api.user_by_rest_id`).

    숫자 id 가 있으면 id 를 먼저 쓴다. 숫자 id 는 바뀌지 않지만 핸들은 바뀌고,
    바뀐 뒤의 옛 핸들은 **다른 사람이 선점할 수 있다**. 그 핸들로 조회하면 남의
    계정 identity 를 받아 key 를 덮어쓰게 된다(핸들 변경을 찾으려고 만든 조회가
    정확히 그 경우에 실패한다).
    """
    user_id = str(user_id or "").strip()
    if user_id.isdigit():
        # gallery-dl 은 숫자 id 를 `id:<rest_id>` 형태로 내부 처리한다.
        return "https://x.com/id:%s/info" % user_id
    handle = str(handle or "").strip().lstrip("@")
    if _SCREEN_NAME_RE.match(handle):
        return "https://x.com/%s/info" % handle
    return None


def _iter_json_docs(text):
    """stdout 을 JSON 문서 단위로 훑는다(`output.jsonl` 여부를 모두 지원)."""
    raw = (text or "").strip()
    if not raw:
        return
    try:
        yield json.loads(raw)
        return
    except ValueError:
        pass
    for line in raw.splitlines():
        line = line.strip()
        if not line or line[0] not in "[{":
            continue
        try:
            yield json.loads(line)
        except ValueError:
            continue


def _iter_dump_records(obj):
    """`--dump-json` 은 `[종류, 데이터]` 쌍의 목록을 낸다. 데이터 dict 만 넘긴다."""
    if isinstance(obj, dict):
        yield obj
        return
    if not isinstance(obj, (list, tuple)):
        return
    for item in obj:
        if isinstance(item, dict):
            yield item
        elif (
            isinstance(item, (list, tuple))
            and len(item) == 2
            and isinstance(item[-1], dict)
        ):
            yield item[-1]


def parse_identity_dump(text) -> tuple[str | None, str | None]:
    """`--dump-json` 출력에서 (screen_name, numeric_id) 을 뽑는다.

    `/info` 는 프로필 dict 하나만 내므로 트윗 레코드(`tweet_id` 보유)는 걸러낸다.
    """
    for doc in _iter_json_docs(text):
        for data in _iter_dump_records(doc):
            if "tweet_id" in data:
                continue
            handle = str(data.get("name") or "").strip().lstrip("@")
            uid = str(data.get("id") or "").strip()
            if _SCREEN_NAME_RE.match(handle) and uid.isdigit():
                return handle, uid
    return None, None


def _identity_lock(profile_id) -> asyncio.Lock:
    lock = _identity_locks.get(profile_id)
    if lock is None:
        lock = asyncio.Lock()
        _identity_locks[profile_id] = lock
    return lock


async def fetch_twitter_identity(
    handle,
    user_id=None,
    profile_id: int | None = None,
    group_id: int | None = None,
    source_id: int | None = None,
    timeout: float = TWITTER_INFO_TIMEOUT,
) -> dict:
    """X 에 1회 조회해 현재 핸들을 확정한다.

    - 쿠키가 없거나 프로필이 쿨다운/잠금이면 **요청을 보내지 않고** 건너뛴다.
    - 요청은 프로필 단위 잠금 안에서만 나간다(같은 계정에 2건이 겹치지 않게).
    - 88/429 는 프로파일 학습기(`profile_apply_rate_limit`)에 기록해 이후 간격에
      반영한다. 사용량 카운터는 건드리지 않는다 — 그 값은 "수집 폴더에 새로 생긴
      파일 수" 기준이라 요청 1건을 더하면 페이싱 모델이 왜곡된다.
    - 실패해도 예외를 던지지 않는다. 호출자는 디스크 메타데이터 결과를 그대로 쓴다.

    Returns:
        ``ok`` / ``attempted`` / ``skipped`` / ``handle`` / ``user_id`` /
        ``rate_limited`` / ``errors``.
    """
    result = {
        "ok": False,
        "attempted": False,
        "skipped": None,
        "handle": None,
        "user_id": None,
        "rate_limited": False,
        "errors": [],
    }
    url = twitter_info_url(handle, user_id)
    if not url:
        result["skipped"] = "no_identity"
        return result
    profile = None
    if profile_id:
        profile = await asyncio.to_thread(_db_acquire_single_profile, profile_id)
    elif group_id:
        profile = await asyncio.to_thread(_db_acquire_profile, group_id)
    if not profile:
        result["skipped"] = "profile_unavailable"
        return result
    cookie_path = browser_manager.cookie_file_path(
        profile.get("context_dir"), profile.get("id")
    )
    if not os.path.isfile(cookie_path):
        result["skipped"] = "no_cookie"
        return result
    command = build_command(
        url,
        options=["--dump-json", "--cookies", cookie_path] + profile_proxy_option(profile),
        write_info_json=False,
    )

    async with _identity_lock(profile.get("id")):
        # 같은 계정에 요청이 몰리지 않게 최소 간격을 둔다(수집 페이싱과는 별개).
        await asyncio.sleep(random.uniform(0.3, 1.5))
        result["attempted"] = True
        try:
            process = await start_process(command)
            raw = await wait_process_streaming(
                process, timeout=timeout, rate_limit_probe=is_rate_limit_text
            )
        except FileNotFoundError:
            result["attempted"] = False
            result["skipped"] = "no_gallery_dl"
            return result
        except Exception as exc:  # pragma: no cover - 환경 의존
            result["errors"] = [{"code": None, "message": str(exc)}]
            return result

    errors = parse_output(raw.get("stdout", ""), raw.get("stderr", ""))["errors"]
    if raw.get("rate_limited"):
        errors = errors or [{"code": "88", "message": "rate limit detected (code 88)"}]
    kind = classify_error(errors)
    result["errors"] = errors
    if kind in ("rate_limit", "short_rate"):
        result["rate_limited"] = True
        await asyncio.to_thread(_db_apply_rate_limit, profile["id"], kind, source_id)
        if group_id:
            await asyncio.to_thread(_db_group_rate_limit, group_id, profile["id"])
        return result
    if raw.get("returncode") != 0 or raw.get("timeout"):
        return result
    found_handle, found_id = parse_identity_dump(raw.get("stdout", ""))
    if found_handle and found_id:
        result.update({"ok": True, "handle": found_handle, "user_id": found_id})
    return result
