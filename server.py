import asyncio
import hashlib
import hmac
import io
import json
import mimetypes
import os
import platform
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select
from starlette.middleware.gzip import GZipMiddleware

import scheduler
from core import (
    alt_paths,
    artists,
    browse,
    browser_manager,
    browser_watcher,
    bulk_listing,
    database,
    dcinside,
    discord_report,
    dpi_relay,
    error_logger,
    favicons,
    friends,
    gdl_executor,
    list_bundle,
    pixiv_auth,
    kde,
    metadata,
    models,
    network_link,
    notifier,
    peer_sync,
    post_audit,
    post_index,
    post_view,
    remote_access,
    remote_crypto,
    remote_listener,
    site_url,
    sites,
    storage_gc,
    trash,
    updater,
    utils,
)
from core.database import get_session, init_db, maintain as db_maintain


def proactor_loop_factory():
    import asyncio as _asyncio

    if hasattr(_asyncio, "ProactorEventLoop"):
        loop = _asyncio.ProactorEventLoop()
    else:
        loop = _asyncio.new_event_loop()

    def _handler(active_loop, context):
        exc = context.get("exception")
        if isinstance(exc, OSError) and getattr(exc, "winerror", None) == 10022:
            return
        active_loop.default_exception_handler(context)

    loop.set_exception_handler(_handler)
    return loop


FRONTEND_DIR = os.path.join(utils.resource_root(), "frontend")
THUMBNAIL_DIR = os.path.join(utils.project_root(), "data", "thumbnails")
THUMBNAIL_MAX_PX = 400


def _thumbnail_cache_path(abs_path: str, mtime: float) -> str:
    key = ("%s|%.6f" % (abs_path, mtime)).encode("utf-8", "replace")
    return os.path.join(THUMBNAIL_DIR, hashlib.sha1(key).hexdigest() + ".jpg")


def ensure_thumbnail(abs_path: str, mtime: float) -> str | None:
    """원격 접속용 축소본을 디스크 캐시에 생성한다(Pillow 없으면 None)."""
    try:
        from PIL import Image  # 지연 import (선택적 의존성)
    except Exception:
        return None
    target = _thumbnail_cache_path(abs_path, mtime)
    if os.path.isfile(target):
        return target
    try:
        os.makedirs(THUMBNAIL_DIR, exist_ok=True)
        with Image.open(abs_path) as image:
            image = image.convert("RGB")
            image.thumbnail((THUMBNAIL_MAX_PX, THUMBNAIL_MAX_PX))
            image.save(target, "JPEG", quality=80)
        return target
    except Exception:
        return None

DEFAULT_SETTINGS = {
    "autoRefresh": False,
    "maxLogCount": 100,
    "systemLogLevel": "INFO",
    "offset_buffer": 0,
    "schedulerEnabled": True,
    "maxConcurrency": 3,
    # 사이트별 동시 실행 한도({"twitter": 2, ...}). 없는 사이트는 전체 한도만 적용된다.
    "siteConcurrency": {},
    # 이그레스 사전 게이트: 학습 상한의 비율을 넘으면 윈도우가 돌 때까지 새 수집을 멈춘다.
    "egressBudgetGate": True,
    "egressHeadroomRatio": 0.9,
    "profileRunRandomEnabled": False,
    "profileCycleJitterPct": 20,
    "profileRunDelayMin": 5.0,
    "profileRunDelayMax": 30.0,
    "watcherAutoStart": False,
    "watcherHeadless": True,
    "watcherSites": [],
    "dbThumbnails": True,
    "browserChannel": "auto",
    "stealthEnabled": True,
    "browserCleanup": True,
    "closeToTray": True,
    "checkUpdateOnStart": True,
    "autoUpdate": False,
    "itemCycOption": 0,
    "itemCyc": 1,
    "itemLogLevel": "INFO",
    "itemConfig": {},
    "itemRetryDelay": 10,
    "kdeBackfillOnFirstRun": True,
    "kdeClusterMinutes": 5,
    "itemSleepMin": 1.3,
    "itemSleepMax": 8,
    "itemSleepRequestMin": 5,
    "itemSleepRequestMax": 8,
    "itemRetries": 4,
    "itemTimeout": 30,
    # 수집 1회의 벽시계 상한(분). http-timeout 은 소켓 단위라 응답이 끊기지 않는
    # 연결 하나에 런 전체가 매달릴 수 있다. 0 이면 무제한.
    "itemRunTimeoutMinutes": 120,
    # 마지막 출력 이후 이만큼(분) 조용하면 정체로 보고 중단한다. 미설정이면 20,
    # 0 이하면 끈다(core/models.item_gdl_defaults 와 같은 해석).
    "itemStallTimeoutMinutes": 20,
    "itemLimitRate": "",
    "itemDateBasis": "filter",
    "itemMetadataYaml": False,
    "itemTitleAsName": True,
    "itemNameUpdateOnCollect": True,
    # 대체경로(alt/cmb) 루트. 비우면 `<원본 폴더>_alt`/`_cmb` 파생값을 쓴다.
    # 아이템 값이 default/상대 경로면 이 루트 아래로 해석된다(core/alt_paths.resolve_targets).
    "altRootDir": "",
    "cmbRootDir": "",
    "twitterCanonicalKeys": True,
    "twitterAuthLockMinutes": 45,
    "recommendRangeDays": 30,
    "recommendIncludeSensitive": False,
    "recommendMinEngagement": 0,
    "recommendRareMaxPosts": 3,
    "recommendRareMinGapHours": 168,
    "recommendAutoIndex": True,
    "recommendWeightLike": 1.0,
    "recommendWeightRetweet": 2.0,
    "recommendWeightBookmark": 2.0,
    "recommendWeightReply": 1.0,
    "recommendWeightQuote": 1.0,
    "recommendWeightView": 0.001,
    # 텀블러 note_count(좋아요+리블로그 합계). 다른 지표와 눈금이 달라 따로 둔다.
    "recommendWeightNote": 1.0,
    "remoteEnabled": False,
    "remoteAllowDestructive": False,
    "remoteRelayUrl": "",
    "remoteHostId": "",
    "remoteAgentToken": "",
    "remoteAutoStart": False,
    "remoteE2EPrivateKey": "",
    "remoteE2EPublicKey": "",
    "notifyWebhookUrl": "",
    "notifyPreset": "json",
    "notifyOnSuccess": False,
    "notifyOnError": True,
    # 소스 자동 중지·해제 알림. 수집 실패 알림과 별개로 켜고 끌 수 있다.
    "notifyOnSourceStop": True,
    # 과거 재조회 감사에서 "원격 소실"을 확정했을 때의 알림.
    "notifyOnPostMissing": True,
    "notifyMinIntervalSec": 60,
    "notifyLocal": True,
    # 정기 수집 현황 보고 (Discord 웹훅 + [RESCUED] 이미지 업로드)
    "discordReportEnabled": False,
    "discordReportWebhookUrl": "",
    "discordReportIntervalMinutes": 60,
    "discordReportIncludeRescued": True,
    "discordReportMaxRescuedImages": 4,
    "discordReportSpoiler": True,
    "discordReportSkipEmpty": False,
    "discordReportLastAt": "",
    # 과거 재조회 감사(원격 소실 감지). 수집 여유분의 일부만 쓴다.
    "auditEnabled": True,
    "auditBudgetShare": 0.15,
    "auditHeadCount": 60,
    "auditSweepCount": 200,
    "auditHeadMinutes": 1440,
    "auditSweepMinutes": 360,
    "peerToken": "",
    "peerNodeId": "",
    "peerNodeName": "",
    "peerNodeUrl": "",
    "peerNodes": [],
    "peerVerify": True,
    "peerOverwrite": False,
    "peerConflict": "",
    "peerAdoptRemote": False,
    "peerAutoSync": False,
    "peerAutoSyncHours": 6,
    "peerSyncAlt": True,
    "peerLastSyncAt": "",
    "friendInvites": [],
    "friendPresenceEnabled": True,
    "friendAutoSync": False,
    # 홈 '빠른 링크' 의 디스코드 참여 초대 링크.
    "discordUrl": "https://discord.gg/atA5n2TN2P",
}
SETTINGS = dict(DEFAULT_SETTINGS)

# API 로 절대 내보내지 않는 비밀값. `GET /api/settings` 는 화면 전체가 쓰는 dict 라
# 여기에 E2E 개인키가 섞여 나가면 기기 하나만 페어링돼도 종단간 암호가 무너진다.
SECRET_SETTINGS = ("remoteE2EPrivateKey", "remoteAgentToken", "peerToken")
# 원격 기기가 바꿀 수 없는 설정(권한 상승 경로). 예: remoteAllowDestructive 를 스스로
# 켜면 view 기기가 manage 로 승격된다.
_LOCAL_ONLY_SETTINGS = frozenset(
    {
        "remoteEnabled",
        "remoteAutoStart",
        "remoteAllowDestructive",
        "remoteRelayUrl",
        "remoteHostId",
        "remoteE2EPrivateKey",
        "remoteE2EPublicKey",
        "remoteAgentToken",
        "peerToken",
        "peerNodeId",
        "peerNodeName",
        "peerNodeUrl",
        "peerNodes",
        "peerAutoSync",
        # 웹훅 URL 은 원격이 내부 네트워크로 SSRF 를 유도할 수 있는 경로다.
        "notifyWebhookUrl",
        "discordReportWebhookUrl",
        # 친구 초대는 로컬에서만 발급/회수한다(시크릿·토큰·코드가 평문으로 저장된다).
        "friendInvites",
        # 대체경로 루트는 원격이 임의 디렉터리를 가리키게 할 수 있는 경로 설정이다.
        "altRootDir",
        "cmbRootDir",
    }
)


def _masked_settings(data: dict) -> dict:
    """Return a copy of settings with secrets and embedded tokens redacted."""
    payload = dict(data)
    for key in SECRET_SETTINGS:
        payload[key] = ""
    if isinstance(payload.get("peerNodes"), list):
        masked_nodes = []
        for node in payload["peerNodes"]:
            if isinstance(node, dict):
                copy = dict(node)
                if "token" in copy:
                    copy["token"] = ""
                masked_nodes.append(copy)
            else:
                masked_nodes.append(node)
        payload["peerNodes"] = masked_nodes
    if isinstance(payload.get("friendInvites"), list):
        masked_invites = []
        for inv in payload["friendInvites"]:
            if isinstance(inv, dict):
                copy = dict(inv)
                for secret_field in ("secret", "token", "code"):
                    if secret_field in copy:
                        copy[secret_field] = ""
                masked_invites.append(copy)
            else:
                masked_invites.append(inv)
        payload["friendInvites"] = masked_invites
    return payload


def _preserve_peer_node_tokens(incoming: list, existing: list) -> list:
    """마스킹된 설정 왕복 시 peerNodes 의 기존 토큰을 살린다.

    `GET /api/settings` 는 node token 을 "" 로 가려 보내므로, 로컬 화면이 그 응답을
    그대로 `POST /api/settings` 로 돌려보내도 저장된 토큰이 빈 문자열로 덮어써지지 않는다.
    같은 id(또는 url) 의 노드가 기존에 있고 토큰이 비어 왔을 때만 기존 값을 유지한다.
    """
    by_id = {}
    by_url = {}
    for node in existing or []:
        if not isinstance(node, dict):
            continue
        by_id[str(node.get("id") or "")] = node
        by_url[str(node.get("url") or "")] = node
    merged = []
    for item in incoming:
        if not isinstance(item, dict):
            merged.append(item)
            continue
        node = dict(item)
        if not str(node.get("token") or ""):
            prior = by_id.get(str(node.get("id") or "")) or by_url.get(str(node.get("url") or ""))
            if prior is not None and prior.get("token"):
                node["token"] = prior["token"]
        merged.append(node)
    return merged

_running: set[int] = set()
_cancel_tokens: dict[int, "gdl_executor.CancelToken"] = {}
_launching: set[int] = set()
_pixiv_token_tasks: set[int] = set()

# SSE(`/api/events`)
SSE_INTERVAL_SECONDS = 3.0
SSE_HEARTBEAT_SECONDS = 15.0
SSE_MAX_CLIENTS = 4
_sse_clients = 0

# E2E v2(종단간 암호화) — 봉투는 릴레이에게 불투명하다. 계약: relay/protocol.md §9
E2E_MAX_ENVELOPE_BYTES = 8 * 1024 * 1024
E2E_MAX_INNER_BYTES = 6 * 1024 * 1024
_e2e_counters: dict[int, int] = {}
_e2e_counter_lock = threading.Lock()


def _sse_message(event: str, data, event_id: int | None = None) -> bytes:
    prefix = "" if event_id is None else "id: %d\n" % int(event_id)
    return (
        prefix
        + "event: "
        + event
        + "\ndata: "
        + json.dumps(data, ensure_ascii=False, default=str)
        + "\n\n"
    ).encode("utf-8")


# 대시보드 스냅숏(SSE 공유). 클라이언트마다 `SSE_INTERVAL_SECONDS` 마다 `_build_dashboard` 를
# 다시 돌리면 동시 4개 연결에서 같은 집계를 4번 하게 된다(집계 한 번에 수천 쿼리).
# `SSE_INTERVAL_SECONDS` 안에 만든 스냅숏을 재사용해 연결 수와 무관하게 한 번만 만든다.
_dashboard_cache_lock = threading.Lock()
_dashboard_cache: dict = {"at": 0.0, "payload": None, "digest": None}


def _dashboard_snapshot() -> tuple[dict, str]:
    """`(payload, digest)` 를 돌려준다. 최근 스냅숏이 있으면 그대로 쓴다."""
    with _dashboard_cache_lock:
        payload = _dashboard_cache["payload"]
        if payload is not None and (
            time.monotonic() - _dashboard_cache["at"]
        ) < SSE_INTERVAL_SECONDS:
            return payload, _dashboard_cache["digest"]
    payload = _build_dashboard()
    digest = hashlib.sha1(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    with _dashboard_cache_lock:
        _dashboard_cache.update(
            {"at": time.monotonic(), "payload": payload, "digest": digest}
        )
    return payload, digest


def _sse_resume_seq(request: Request) -> int:
    """재연결 시 이어받을 시퀀스. 브라우저/클라이언트가 보낸 `Last-Event-ID` 를 쓴다.

    이 값이 없으면 0 부터(버퍼에 남은 기록 전부) 보낸다 — 새로 접속한 화면이 과거 이벤트를
    한 번 받아 상태를 맞추게 하기 위해서다. 재연결에서는 중복 전송을 막는다.
    """
    raw = ""
    try:
        raw = request.headers.get("last-event-id") or ""
    except Exception:  # 헤더가 없는 대역(테스트 스텁 등)
        return 0
    try:
        return max(0, int(str(raw).strip() or 0))
    except (TypeError, ValueError):
        return 0


_tasks: set = set()

# semaphore 를 보유해 실제로 실행 중인 소스. `_running` 은 세마포어 대기까지 포함한다.
_active: set[int] = set()

# 실행 중 소스의 진행 상황(다운로드/건너뜀 집계). 대시보드 폴링이 읽는다.
_progress: dict[int, dict] = {}

# 프로파일/그룹 쿨다운 때문에 이번 주기를 건너뛴 소스. 세마포어를 잡지 않고 빠지므로
# `_running` 에도 남지 않는다. 큐 화면에서 "대기"와 "지연"을 구분하려고 따로 보관한다.
_deferred: dict[int, dict] = {}
_DEFERRED_STALE = timedelta(minutes=5)

_collect_sem: asyncio.Semaphore | None = None
_collect_sem_limit: int | None = None


def _collect_semaphore() -> asyncio.Semaphore:
    global _collect_sem, _collect_sem_limit
    limit = max(1, int(SETTINGS.get("maxConcurrency") or 3))
    if _collect_sem is None or _collect_sem_limit != limit:
        _collect_sem = asyncio.Semaphore(limit)
        _collect_sem_limit = limit
    return _collect_sem


# 사이트별 세마포어. 전체 세마포어와 별개로 사이트마다 실행 개수를 제한한다.
MAX_SITE_CONCURRENCY = 64

_site_sems: dict[str, tuple[asyncio.Semaphore, int]] = {}
_site_active: dict[str, int] = {}


def _normalize_site_concurrency(raw) -> dict[str, int]:
    """사이트별 동시 실행 한도. 1 이상 정수만 남기고 0/빈 값은 '제한 없음'으로 버린다."""
    result: dict[str, int] = {}
    if not isinstance(raw, dict):
        return result
    for key, value in raw.items():
        site = str(key or "").strip().lower()
        if not site:
            continue
        try:
            limit = int(value)
        except (TypeError, ValueError):
            continue
        if limit > 0:
            result[site] = min(limit, MAX_SITE_CONCURRENCY)
    return result


def _normalize_egress_headroom(raw) -> float:
    """이그레스 게이트 비율. 0.5~1.0 밖의 값은 경계로 붙인다."""
    try:
        ratio = float(raw)
    except (TypeError, ValueError):
        return models.EGRESS_HEADROOM_RATIO
    return round(min(1.0, max(models.EGRESS_HEADROOM_RATIO_MIN, ratio)), 2)


def _normalize_run_randomization_settings(settings: dict) -> None:
    """Clamp global profile execution randomization settings in-place."""
    settings["profileRunRandomEnabled"] = bool(settings.get("profileRunRandomEnabled", False))
    settings["profileCycleJitterPct"] = models._clamp_int(
        settings.get("profileCycleJitterPct", models.DEFAULT_CYCLE_JITTER_PCT),
        models.RUN_RANDOM_JITTER_MIN,
        models.RUN_RANDOM_JITTER_MAX,
        models.DEFAULT_CYCLE_JITTER_PCT,
    )
    delay_min = models._safe_float(
        settings.get("profileRunDelayMin", models.DEFAULT_RUN_DELAY_MIN),
        models.RUN_RANDOM_DELAY_MIN,
        models.RUN_RANDOM_DELAY_MAX,
        models.DEFAULT_RUN_DELAY_MIN,
    )
    delay_max = models._safe_float(
        settings.get("profileRunDelayMax", models.DEFAULT_RUN_DELAY_MAX),
        models.RUN_RANDOM_DELAY_MIN,
        models.RUN_RANDOM_DELAY_MAX,
        models.DEFAULT_RUN_DELAY_MAX,
    )
    if delay_max < delay_min:
        delay_max = delay_min
    settings["profileRunDelayMin"] = delay_min
    settings["profileRunDelayMax"] = delay_max


_profile_run_slot_lock = threading.Lock()
_profile_next_run_monotonic: dict[str, float] = {}
MAX_RUN_DELAY_QUEUE_SECONDS = 1800.0


def _reserve_profile_run_delay(
    bucket_key: str,
    delay_min: float,
    delay_max: float,
    now_mono: float | None = None,
    rng=None,
) -> float:
    """Reserve a randomized start time for bucket_key and return seconds to wait."""
    lo = max(models.RUN_RANDOM_DELAY_MIN, min(models.RUN_RANDOM_DELAY_MAX, float(delay_min or 0.0)))
    hi = max(models.RUN_RANDOM_DELAY_MIN, min(models.RUN_RANDOM_DELAY_MAX, float(delay_max or 0.0)))
    if hi < lo:
        hi = lo
    if hi <= 0.0:
        return 0.0
    now = time.monotonic() if now_mono is None else float(now_mono)
    gap = (rng or random).uniform(lo, hi)
    with _profile_run_slot_lock:
        base = max(now, _profile_next_run_monotonic.get(bucket_key, 0.0))
        scheduled_at = min(now + MAX_RUN_DELAY_QUEUE_SECONDS, base + gap)
        _profile_next_run_monotonic[bucket_key] = scheduled_at
    return max(0.0, scheduled_at - now)


async def _wait_with_cancel(seconds: float, cancel_token: gdl_executor.CancelToken) -> bool:
    """Sleep for `seconds` in <=0.5s slices; return False if cancelled."""
    remaining = max(0.0, float(seconds or 0.0))
    while remaining > 0.0:
        if cancel_token.cancelled:
            return False
        step = min(0.5, remaining)
        await asyncio.sleep(step)
        remaining -= step
    return not cancel_token.cancelled


def _run_randomization_for_source(source: dict) -> tuple[str, dict]:
    """Return (bucket_key, resolved_randomization) for a source dict."""
    pid = source.get("effective_profile_id")
    gid = source.get("effective_profile_group_id")
    site_key = str(source.get("site") or "").strip().lower()
    profile_raw = None
    group_raw = None
    if pid:
        bucket_key = f"profile:{pid}"
        session = get_session()
        try:
            prof = session.get(models.Profile, pid)
            profile_raw = prof.run_randomization if prof is not None else None
        finally:
            session.close()
    elif gid:
        bucket_key = f"group:{gid}"
        session = get_session()
        try:
            grp = session.get(models.ProfileGroup, gid)
            group_raw = grp.run_randomization if grp is not None else None
        finally:
            session.close()
    else:
        bucket_key = f"site:{site_key}"
    return bucket_key, models.resolve_run_randomization(profile_raw, group_raw, SETTINGS)


def _site_limit(site: str) -> int:
    limits = _normalize_site_concurrency(SETTINGS.get("siteConcurrency"))
    return limits.get(str(site or "").strip().lower(), 0)


def _site_semaphore(site: str) -> asyncio.Semaphore | None:
    """사이트 한도가 설정된 경우에만 세마포어를 돌려준다(없으면 전체 한도만 적용)."""
    limit = _site_limit(site)
    if limit <= 0:
        return None
    key = str(site or "").strip().lower()
    cached = _site_sems.get(key)
    if cached is None or cached[1] != limit:
        cached = (asyncio.Semaphore(limit), limit)
        _site_sems[key] = cached
    return cached[0]


class FolderPayload(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    config: dict | None = None
    cyc_option: int | None = None
    cyc: int | None = None
    log_level: str | None = None
    tag_list: list[str] | None = None
    memo: str | None = None
    profile_group_id: int | None = None
    profile_id: int | None = None
    move_files: bool = False


class SourcePayload(BaseModel):
    name: str | None = None
    url: str | None = None
    folder_id: int | None = None
    site: str | None = None
    key: str | None = None
    config: dict | None = None
    cyc_option: int | None = None
    cyc: int | None = None
    log_level: str | None = None
    tag_list: list[str] | None = None
    # 편집 창에서 태그를 고친 경우에만 True. 지정하면 등급·지역 태그를 작가 값으로
    # 되돌린다(미러 역방향). 생략하면 작가 값이 소스 태그를 이기는 기존 규칙 그대로다.
    adopt_tags: bool = False
    memo: str | None = None
    # 생애주기 상태 enum. 실행 상태(run_status)는 API 로 바꾸지 않는다.
    status: Literal["ACTIVE", "ENDED", "DELETED"] | None = None
    # 종료 소스 '확인완료' 표시. true 면 확인 시각을 남기고, false 면 되돌린다.
    # 상태(수집 여부)는 건드리지 않는다.
    confirmed: bool | None = None
    recent_file_date: str | None = None
    recent_file_mtime: str | None = None
    recent_run_at: str | None = None
    oldest_err_at: str | None = None
    profile_group_id: int | None = None
    profile_id: int | None = None
    move_files: bool = False
    on_duplicate: Literal["allow", "return_existing", "error"] = "allow"


class BulkPreviewPayload(BaseModel):
    text: str | None = None
    bookmarks_html: str | None = None
    bundle: dict | None = None


class BulkCreateItem(BaseModel):
    url: str
    site: str | None = None
    key: str | None = None
    name: str | None = None
    tag_list: list[str] | None = None


class BulkCreatePayload(BaseModel):
    items: list[BulkCreateItem]
    folder_id: int | None = None
    tag_list: list[str] = []
    queue_now: bool = False


class ListImportPayload(BaseModel):
    bundle: dict
    parent_folder_id: int | None = None
    queue_now: bool = False


class ArtistRegionPayload(BaseModel):
    """작가 지역 교체 입력. 빈 목록은 해제(미분류)다."""

    values: list[str] = []


class ArtistRatingPayload(BaseModel):
    """작가 등급 교체 입력. None/미분류 표기는 해제다."""

    value: str | None = None


class ProfilePayload(BaseModel):
    name: str | None = None
    site: str | None = None
    context_dir: str | None = None
    proxy_url: str | None = None
    account_key: str | None = None
    account_url: str | None = None
    status: str | None = None
    learned_capacity: int | None = None
    learned_cooldown_minutes: int | None = None
    recent_usage_count: int | None = None
    consecutive_errors: int | None = None
    learned_rate_per_hour: float | None = None
    learned_pace_seconds: float | None = None
    learned_pace_jitter: float | None = None
    cooldown_until: str | None = None
    group_ids: list[int] | None = None
    is_site_default: bool | None = None
    run_randomization: dict | None = None


class ProfileGroupPayload(BaseModel):
    name: str | None = None
    site: str | None = None
    account_key: str | None = None
    account_url: str | None = None
    profile_ids: list[int] | None = None
    concurrent_limit: int | None = None
    pace_seconds: float | None = None
    shared_limit: bool | None = None
    cooldown_until: str | None = None
    is_site_default: bool | None = None
    run_randomization: dict | None = None


class ProfileLaunchPayload(BaseModel):
    url: str | None = None


class ProfilePacingPayload(BaseModel):
    """페이싱 개입(간격/지터/쿨다운 기준). 학습값은 보존하고 우선 적용만 한다."""

    pace_seconds: float | None = None
    jitter: float | None = None
    cooldown_minutes: int | None = None
    expires_minutes: float | None = None
    expires_at: str | None = None
    reason: str = ""
    actor: str = "agent"


class AgentJournalPayload(BaseModel):
    profile_id: int | None = None
    kind: str = "note"
    actor: str = "agent"
    message: str = ""
    payload: dict = {}


class ProfileDefaultPayload(BaseModel):
    value: bool = True


class BatchItem(BaseModel):
    type: str
    id: int


class BatchMovePayload(BaseModel):
    items: list[BatchItem]
    target_folder_id: int | None = None


class BatchEditPayload(BaseModel):
    items: list[BatchItem]
    fields: dict = {}
    depth: int | None = None


class BatchDeletePayload(BaseModel):
    items: list[BatchItem]


class DownloadRequest(BaseModel):
    source_id: int | None = None
    source_ids: list[int] | None = None
    url: str | None = None
    full: bool = False
    date_after: str | None = None


class ReorderPayload(BaseModel):
    ordered_ids: list[int] = []


class ExplorerReorderPayload(BaseModel):
    type: str
    parent_id: int | None = None
    ordered_ids: list[int] = []


class QuickDownloadPayload(BaseModel):
    url: str
    directory: str | None = None
    folder_id: int | None = None
    cookies: bool = True


class SchedulerTogglePayload(BaseModel):
    enabled: bool | None = None


class ReactiveRulePayload(BaseModel):
    name: str | None = None
    site: str | None = None
    keyword_pattern: list[str] | None = None
    target_folder_id: int | None = None
    is_active: bool | None = None


class SourceReactiveRulePayload(BaseModel):
    keyword_pattern: list[str] | str | None = None
    is_active: bool | None = None
    name: str | None = None


class WatcherTogglePayload(BaseModel):
    enabled: bool | None = None
    headless: bool | None = None
    sites: list[str] | None = None


class PeerNodePayload(BaseModel):
    id: str | None = None
    name: str | None = None
    url: str | None = None
    token: str | None = None
    enabled: bool = True


class PeerConfigPayload(BaseModel):
    token: str | None = None
    name: str | None = None
    node_url: str | None = None
    nodes: list[PeerNodePayload] | None = None
    verify: bool | None = None
    overwrite: bool | None = None
    conflict: str | None = None
    adopt: bool | None = None
    auto_sync: bool | None = None
    auto_sync_hours: float | None = None
    sync_alt: bool | None = None


class PeerSyncPayload(BaseModel):
    node_id: str | None = None
    dry_run: bool = False
    overwrite: bool | None = None
    conflict: str | None = None
    adopt: bool | None = None
    sites: list[str] | None = None


class PeerNodeIdPayload(BaseModel):
    node_id: str | None = None


class FriendNodeInfo(BaseModel):
    node_id: str = ""
    name: str = ""
    url: str = ""
    token: str = ""


class FriendInvitePayload(BaseModel):
    hours: float | None = None
    memo: str | None = None


class FriendRequestPayload(BaseModel):
    secret: str = ""
    request_token: str = ""
    memo: str | None = None
    node: FriendNodeInfo = FriendNodeInfo()


class FriendAcceptPayload(BaseModel):
    request_token: str = ""
    node: FriendNodeInfo = FriendNodeInfo()


class FriendRemovePayload(BaseModel):
    node_id: str = ""


class FriendUpdatePayload(BaseModel):
    name: str | None = None
    url: str | None = None
    memo: str | None = None
    their_token: str | None = None
    my_token: str | None = None
    permissions: dict | None = None
    options: dict | None = None


class FriendSyncPayload(BaseModel):
    dry_run: bool = False
    overwrite: bool | None = None
    conflict: str | None = None
    adopt: bool | None = None
    pull: bool | None = None
    push: bool | None = None
    sites: list[str] | None = None


class FriendCollectPayload(BaseModel):
    site: str | None = None
    key: str | None = None
    url: str | None = None
    folder_id: int | None = None
    message: str | None = None


class FriendInviteCodePayload(BaseModel):
    code: str = ""


class FriendSettingsPayload(BaseModel):
    presence_enabled: bool | None = None
    auto_sync: bool | None = None
    verify: bool | None = None
    overwrite: bool | None = None
    conflict: str | None = None
    adopt: bool | None = None
    sync_alt: bool | None = None
    name: str | None = None
    node_url: str | None = None


def _normalize_item_config(value) -> dict:
    """전역 아이템 기본 config: args(추가 실행 옵션)는 기본값에서 제외."""
    if not isinstance(value, dict):
        value = {}
    result = {k: v for k, v in value.items() if k != "args"}
    result.pop("args", None)
    return result


_update_state = {"last": None, "applying": False, "result": None}


def _restart_args() -> list:
    return list(sys.argv[1:])


def _delayed_shutdown(delay: float = 1.2) -> None:
    """응답 전송 후 앱을 종료(업데이터가 파일 교체 후 재시작)."""
    def run():
        import time

        time.sleep(delay)
        try:
            from core import app_control

            app_control.app_control.quit()
        except Exception:
            pass

    threading.Thread(target=run, name="lafhvst-restart", daemon=True).start()


def _perform_update_apply(info=None) -> dict:
    info = info or _update_state.get("last") or updater.check_for_update()
    _update_state["last"] = info
    if not info.get("available"):
        return {"ok": False, "error": "already-latest"}
    _update_state["applying"] = True
    result = updater.apply_update(info, restart_args=_restart_args())
    _update_state["result"] = result
    if result.get("ok"):
        _delayed_shutdown()
    else:
        _update_state["applying"] = False
    return result


async def _startup_update_check() -> None:
    if not SETTINGS.get("checkUpdateOnStart", True):
        return
    try:
        info = await asyncio.to_thread(updater.check_for_update)
        _update_state["last"] = info
        if info.get("available") and SETTINGS.get("autoUpdate"):
            await asyncio.to_thread(_perform_update_apply, info)
    except Exception:
        pass


async def _startup_browser_services() -> None:
    """Clean up stale browser locks and auto-start the watcher without blocking HTTP bind."""
    if browser_manager.is_available():
        try:
            await asyncio.to_thread(browser_manager.cleanup_previous_browsers)
        except Exception:
            pass
    if SETTINGS.get("watcherAutoStart") and browser_watcher.is_available():
        # 활성 반응형 규칙이 0건이면 감시 브라우저를 띄우지 않는다 (SPEC §3.3)
        try:
            has_rules = await asyncio.to_thread(browser_watcher.has_active_rules)
        except Exception:
            has_rules = False
        if has_rules:
            try:
                await browser_watcher.start(
                    headless=bool(SETTINGS.get("watcherHeadless", True)),
                    sites=list(SETTINGS.get("watcherSites") or []) or None,
                )
            except Exception as exc:  # pragma: no cover - 환경 의존
                error_logger.log(
                    "ERROR", "watcher", "watcher start failed: " + str(exc), scope="watcher"
                )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    # 보관 정책 정리는 지금까지 백업을 새로 만들 때만 돌았다. 잘 쓰지 않는 앱은
    # 오래된 백업이 그대로 쌓이므로 기동 시 한 번 적용한다(실패해도 기동은 계속).
    try:
        await asyncio.to_thread(trash.prune)
    except Exception:
        pass
    # 기동 시에만 아무도 쓰지 않으므로, 이때 freelist 를 회수한다(VACUUM). 실패해도 기동은 계속.
    try:
        await asyncio.to_thread(db_maintain)
    except Exception:
        pass
    # 썸네일 캐시 TTL/LRU 정리. 실패해도 기동은 계속.
    try:
        await asyncio.to_thread(storage_gc.prune_thumbnails, THUMBNAIL_DIR)
    except Exception:
        pass
    persisted = models.get_app_settings()
    for key in DEFAULT_SETTINGS:
        if key in persisted:
            SETTINGS[key] = persisted[key]
    # 전역 config.args 는 항상 비운다(예시값 제거). 아이템 개별 args 는 유지.
    SETTINGS["itemConfig"] = _normalize_item_config(SETTINGS.get("itemConfig"))
    models.update_app_settings({"itemConfig": SETTINGS["itemConfig"]})
    SETTINGS["siteConcurrency"] = _normalize_site_concurrency(SETTINGS.get("siteConcurrency"))
    SETTINGS["egressHeadroomRatio"] = _normalize_egress_headroom(
        SETTINGS.get("egressHeadroomRatio")
    )
    _normalize_run_randomization_settings(SETTINGS)
    if SETTINGS.get("twitterCanonicalKeys", True):
        try:
            await asyncio.to_thread(_normalize_twitter_sources_worker)
        except Exception:
            pass
    # 재시작으로 중단된 수집 상태 정리(안 하면 그대로 'running' 으로 남아 UI 가 수집 중으로 보인다)
    try:
        models.reset_running_status()
    except Exception:
        pass
    scheduler.start_scheduler(
        lambda ids: _start_collection(ids, scheduled=True),
        lambda: SETTINGS, _alt_scheduler_tick, _peer_scheduler_tick,
        _friend_scheduler_tick, _audit_tick, _discord_report_tick,
    )
    # SNI 기반 차단(예: gelbooru) 우회용 로컬 릴레이. 허용 목적지가 제한돼 있고
    # 실패해도 나머지 사이트 수집에는 영향이 없다.
    try:
        relay_url = await asyncio.to_thread(dpi_relay.start)
    except Exception as exc:  # pragma: no cover - 환경 의존
        relay_url = None
        error_logger.log(
            "WARN", "network", "SNI 우회 릴레이 기동 실패: " + str(exc), scope="system"
        )
    if relay_url:
        error_logger.log(
            "INFO",
            "network",
            "SNI 우회 릴레이 기동: %s (허용: %s)"
            % (relay_url, ", ".join(dpi_relay.HOST_SUFFIXES)),
            scope="system",
        )
    asyncio.create_task(_startup_browser_services())
    asyncio.create_task(_startup_update_check())
    if SETTINGS.get("remoteEnabled") and SETTINGS.get("remoteAutoStart"):
        asyncio.create_task(_remote_autostart())
    try:
        yield
    finally:
        # 앱 종료 시 실행 중 수집 태스크·자식 프로세스를 정상 취소한다.
        # _cancel_tokens: source_id → CancelToken 매핑
        # _tasks: 백그라운드 태스크 집합
        for token in list(_cancel_tokens.values()):
            try:
                token.cancel()
            except Exception:
                pass
        _cancel_tokens.clear()
        for task in list(_tasks):
            try:
                task.cancel()
            except Exception:
                pass
        _tasks.clear()
        try:
            await _remote_stop_transport()
        except Exception:  # 종료 경로는 실패해도 계속 진행한다
            pass
        try:
            await browser_watcher.stop()
        except Exception:
            pass
        dpi_relay.stop()
        await scheduler.stop_scheduler()
        # 앱 종료 시 WAL 체크포인트(TRUNCATE)로 -wal 파일 회수. 실패해도 계속.
        try:
            await asyncio.to_thread(database.checkpoint_wal)
        except Exception:
            pass


app = FastAPI(title="LAFhvst", lifespan=lifespan)


# SSE 경로(/api/events)는 GZip이 스트리밍을 버퍼링하면 하트비트가 지연된다.
# /api/e2e, /api/peer/file 도 바이너리 스트리밍이라 압축하면 깨진다.
# 이 경로들은 GZip을 완전히 바이패스한다.
_GZIP_BYPASS_PREFIXES = ("/api/events", "/api/e2e", "/api/peer/file")


class _SafeGZipMiddleware:
    """GZipMiddleware 를 감싸 SSE·E2E·peer/file 경로를 바이패스한다."""

    def __init__(self, app):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if any(path.startswith(prefix) for prefix in _GZIP_BYPASS_PREFIXES):
                await self.app(scope, receive, send)
                return
        await self.gzip(scope, receive, send)


app.add_middleware(_SafeGZipMiddleware)


def _session():
    return get_session()


@app.get("/api/settings")
def read_settings(request: Request) -> dict:
    """앱 설정. 비밀값은 빈 문자열로 가린다(원격 기기에는 특히).

    가린 값과 같은 키를 `POST /api/settings` 가 그대로 받으면 저장 시 덮어써지므로,
    쓰기 쪽에서도 같은 키를 버린다(왕복해도 비밀이 지워지지 않는다).
    """
    _require_scope(request, "view")
    return _masked_settings(SETTINGS)


@app.post("/api/settings")
def write_settings(payload: dict, request: Request) -> dict:
    _require_scope(request, "manage")
    values = {key: value for key, value in payload.items() if key not in SECRET_SETTINGS}
    if isinstance(values.get("peerNodes"), list):
        values["peerNodes"] = _preserve_peer_node_tokens(
            values["peerNodes"], SETTINGS.get("peerNodes") or []
        )
    if getattr(request.state, "remote_device", None) is not None:
        blocked = sorted(set(values) & _LOCAL_ONLY_SETTINGS)
        if blocked:
            raise HTTPException(
                status_code=403,
                detail="원격에서는 바꿀 수 없는 설정입니다: " + ", ".join(blocked),
            )
    # friendInvites is redacted on GET and managed exclusively via /api/friends/* endpoints.
    values.pop("friendInvites", None)
    SETTINGS.update(values)
    SETTINGS["itemConfig"] = _normalize_item_config(SETTINGS.get("itemConfig"))
    SETTINGS["siteConcurrency"] = _normalize_site_concurrency(SETTINGS.get("siteConcurrency"))
    SETTINGS["egressHeadroomRatio"] = _normalize_egress_headroom(
        SETTINGS.get("egressHeadroomRatio")
    )
    _normalize_run_randomization_settings(SETTINGS)
    models.update_app_settings({key: SETTINGS[key] for key in DEFAULT_SETTINGS})
    if SETTINGS.get("twitterCanonicalKeys", True):
        try:
            session = _session()
            try:
                models.normalize_twitter_sources(session)
            finally:
                session.close()
        except Exception:
            pass
    return _masked_settings(SETTINGS)


def _normalize_twitter_sources_worker() -> int:
    if not SETTINGS.get("twitterCanonicalKeys", True):
        return 0
    session = _session()
    try:
        return models.normalize_twitter_sources(session)
    finally:
        session.close()


def _normalize_twitter_source_id(session, source_id: int) -> None:
    if not SETTINGS.get("twitterCanonicalKeys", True):
        return
    source = session.get(models.Source, source_id)
    if source is None:
        return
    if models.normalize_twitter_source(session, source):
        session.commit()


# --- 원격 접속 (페어링 / 기기 토큰 / 릴레이) -------------------------------
# 설계: docs/remote-access-plan.md §3.1, §4, §5.
# 접근 판정의 유일한 근거는 "요청이 원격 리스너로 들어왔는가" + "기기 토큰이 유효한가" 이다.
# 클라이언트가 보낸 IP/프록시 헤더로 로컬 여부를 판단하지 않는다.

SERVER_PORT = 17363  # main.py 가 실제 포트로 덮어쓴다
_remote_state: dict = {
    "transport": "none",
    "running": False,
    "url": "",
    "error": "",
    "since": None,
}
_remote_listener: "remote_listener.RemoteListener | None" = None

_REMOTE_PUBLIC_PATHS = {
    "/",
    "/index.html",
    "/pair.html",
    "/posts",
    "/posts.html",
    "/recommend",
    "/trash",
    "/confirmed",
    "/browse",
    "/browse/",
    "/browse.html",
    "/manifest.webmanifest",
    "/sw.js",
    "/favicon.ico",
    "/api/version",
    "/api/pair/claim",
    "/api/e2e",
}
_REMOTE_PUBLIC_PREFIXES = ("/css/", "/js/", "/assets/", "/vendor/", "/icons/")

# Peer/Friend 프로토콜 엔드포인트는 자체 토큰(피어 토큰/친구 토큰/요청 시크릿)으로
# 인증한다. 기기 Bearer 토큰(remote_guard)을 요구하면 두 LAFhvst 인스턴스가
# 서로 직접 통신할 수 없으므로, 이 경로만 guard를 통과시킨다.
# 주의: /api/peer/config·sync·test·status와 /api/friends/* 관리 API는 제외한다.
_REMOTE_TOKEN_AUTH_PATHS = {
    ("GET", "/api/peer/ping"),
    ("GET", "/api/peer/sources"),
    ("GET", "/api/peer/manifest"),
    ("GET", "/api/peer/file"),
    ("POST", "/api/peer/file"),
    ("GET", "/api/peer/resume"),
    ("POST", "/api/friend/request"),
    ("POST", "/api/friend/accept"),
    ("POST", "/api/friend/remove"),
    ("GET", "/api/friend/status"),
    ("POST", "/api/friend/collect"),
}
# 앱 셸(정적 자산) — 캐시 재검증 대상
_SHELL_CACHE_PREFIXES = ("/js/", "/css/", "/vendor/", "/icons/", "/assets/")

_SCOPE_RANK = {"view": 0, "control": 1, "manage": 2}

# 본문 검증(422)보다 권한 검사가 먼저 오도록 미들웨어에서도 파괴적 경로를 막는다.
_REMOTE_MANAGE_EXACT = {
    ("POST", "/api/explorer/batch-move"),
    ("POST", "/api/explorer/batch-delete"),
    ("POST", "/api/logs/clear"),
}
_REMOTE_MANAGE_DELETE_PREFIXES = (
    "/api/logs/",
    "/api/folders/",
    "/api/sources/",
    "/api/profiles/",
    "/api/profile-groups/",
)
_REMOTE_MANAGE_POST_PREFIXES = (
    "/api/profiles/",
    "/api/profile-groups/",
    "/api/sources/",
    "/api/folders/",
)


def _remote_manage_required(method: str, path: str) -> bool:
    if (method, path) in _REMOTE_MANAGE_EXACT:
        return True
    if method == "DELETE" and path.startswith(_REMOTE_MANAGE_DELETE_PREFIXES):
        return True
    if method == "POST" and path.endswith(("/reset", "/alt-prune")):
        return path.startswith(_REMOTE_MANAGE_POST_PREFIXES)
    return False


def _remote_manage_allowed(device: dict) -> bool:
    if _SCOPE_RANK.get(device.get("role") or "view", 0) >= _SCOPE_RANK["manage"]:
        return True
    return bool(SETTINGS.get("remoteAllowDestructive"))


_REMOTE_AUDIT_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# 페어링/원격 관리는 각자 더 자세한 기록을 남긴다(중복 방지).
_REMOTE_AUDIT_SKIP_PREFIXES = ("/api/pair/", "/api/remote/")
# 거부된 원격 작업은 감사 기록이다. 소스 성공 같은 '해결' 신호가 없는 시스템 스코프라
# 열린 채로 두면 미해결 오류 패널에 영원히 남는다(2026-12-13 거부 9건이 그랬다).
_REMOTE_AUDIT_DENIED_RESOLUTION = "원격 감사 기록 · 거부된 작업"


def _audit_remote_write(method: str, path: str, status_code: int, device: dict) -> None:
    """원격 기기가 일으킨 *변경* 작업을 감사 로그에 남긴다(설계 §8).

    원격에서 시작한 수집 정지·삭제·설정 변경은 로컬 조작과 구분되지 않으면 나중에
    "누가 했는가" 를 알 수 없다. 본문은 남기지 않는다(경로에 파일명·비밀값이 들어간다).
    """
    if method not in _REMOTE_AUDIT_METHODS or path.startswith(_REMOTE_AUDIT_SKIP_PREFIXES):
        return
    denied = status_code >= 400
    error_logger.log(
        "WARN" if denied else "INFO",
        "remote",
        "원격 기기 작업 · %s %s · %d · %s(id=%s)"
        % (method, path[:120], status_code, device.get("name") or "-", device.get("id")),
        scope="remote",
        context={
            "device_id": device.get("id"),
            "device": device.get("name") or "",
            "method": method,
            "path": path[:200],
            "status": status_code,
        },
        dedupe=False,  # 감사 기록은 병합하면 시각이 사라진다.
        resolution=_REMOTE_AUDIT_DENIED_RESOLUTION if denied else None,
    )


async def _remote_finish(request: Request, device: dict, response):
    """원격 요청의 감사 기록을 남기고 응답을 그대로 돌려준다.

    조회(GET)·페어링/원격 관리 경로는 기록하지 않으므로, 스레드 홉을 만들기 전에
    걸러낸다 — 원격 트래픽의 대부분이 썸네일·폴링 GET 이다.
    """
    if request.method in _REMOTE_AUDIT_METHODS and not request.url.path.startswith(
        _REMOTE_AUDIT_SKIP_PREFIXES
    ):
        try:
            await asyncio.to_thread(
                _audit_remote_write, request.method, request.url.path, response.status_code, device
            )
        except Exception:  # 감사 로그 실패가 응답을 막지 않도록
            pass
    return response


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    if header[:7].lower() != "bearer ":
        return None
    token = header[7:].strip()
    return token or None


def _remote_request_is_remote(request: Request) -> bool:
    """원격 리스너 경유이거나 loopback 이 아니면 원격으로 취급한다."""
    state = request.scope.get("state") or {}
    if state.get("remote_listener"):
        return True
    client_host = request.client.host if request.client else None
    return not utils.is_loopback(client_host)


def _remote_path_is_public(path: str) -> bool:
    if path in _REMOTE_PUBLIC_PATHS:
        return True
    return any(path.startswith(prefix) for prefix in _REMOTE_PUBLIC_PREFIXES)


def _bundled_icon_path(url: str) -> str | None:
    """URL 의 사이트에 번들된 아이콘 경로(`frontend/icons/sites/<site>.png`). 없으면 None."""
    site, _key = site_url.url_to_site_key(url)
    directory = os.path.join(FRONTEND_DIR, "icons", "sites")
    keys = [site]
    host = favicons.host_of(url) or ""
    labels = [part for part in host.split(".") if part]
    if len(labels) >= 2:
        # `site_url` 이 모르는 호스트(the-collection.com 등)도 번들 파일을 찾도록 호스트에서 키를 만든다.
        keys.extend([".".join(labels[:-1]), labels[-2]])
    for key in keys:
        if not key:
            continue
        path = os.path.join(directory, key + ".png")
        if os.path.isfile(path):
            return path
    return None


def _favicon_pick(url: str) -> tuple[str, bool] | None:
    """URL 의 파비콘 파일과 번들 여부 — **이미 디스크에 있는 것** 중 해상도가 높은 쪽.

    차단된 사이트는 호스트 캐시가 16px 아이콘일 수 있고, 반대로 번들이 16px 일 수도 있다.
    칩 타일은 20px x DPR3 = 60px 이므로 둘 중 큰 쪽을 써야 원격에서 흐려지지 않는다.
    여기서는 네트워크를 타지 않는다 — 받아오기는 `_warm_favicon` 이 백그라운드에서 한다.
    """
    host = favicons.host_of(url)
    cached = favicons.find_cached(host) if host else None
    bundled = _bundled_icon_path(url)
    if cached and bundled:
        if favicons.pixel_size(bundled) > favicons.pixel_size(cached):
            return bundled, True
        return cached, False
    if cached:
        return cached, False
    if bundled:
        return bundled, True
    return None


# 파비콘 "받아오기"는 요청 경로에서 기다리지 않는다.
# 차단·DPI 환경에서는 후보 URL 마다 TIMEOUT(6초)을 기다리므로, 아이콘 한 개가 1~2초(최악 수십 초)
# 걸리고 그동안 칩은 빈 타일이었다(사이트 정보가 늦게 뜨는 체감의 원인). 이제 이미 있는 파일을
# 즉시 내려주고, 갱신은 호스트당 5분에 한 번 백그라운드 스레드가 맡는다.
_FAVICON_WARM_INTERVAL = float(os.environ.get("LAF_FAVICON_WARM_INTERVAL") or 300)
_favicon_warm_lock = threading.Lock()
_favicon_warm_at: dict[str, float] = {}


def _warm_favicon(url: str, *, refresh: bool = False) -> None:
    """캐시 갱신을 백그라운드에 맡긴다(호스트당 `_FAVICON_WARM_INTERVAL` 초에 한 번)."""
    host = favicons.host_of(url)
    if not host:
        return
    now = time.monotonic()
    with _favicon_warm_lock:
        last = _favicon_warm_at.get(host, 0.0)
        if not refresh and now - last < _FAVICON_WARM_INTERVAL:
            return
        _favicon_warm_at[host] = now

    def run() -> None:
        try:
            favicons.ensure(url, refresh=refresh)
        except Exception:  # noqa: BLE001 - 갱신 실패는 기존 아이콘 유지로 흡수한다
            pass

    threading.Thread(target=run, name="favicon-warm", daemon=True).start()


def _favicon_file_response(path: str, bundled: bool) -> FileResponse:
    media_type = mimetypes.guess_type(path)[0] or "image/x-icon"
    return FileResponse(
        path, media_type=media_type, headers={"Cache-Control": _favicon_cache_control(bundled)}
    )


def _favicon_cache_control(bundled: bool) -> str:
    """호스트 캐시는 길게, 번들 폴백은 짧게(라이브 캐시가 생기면 곧 갱신되도록)."""
    return "public, max-age=3600" if bundled else "public, max-age=86400"


def _favicon_fallback_response(request: Request) -> FileResponse | None:
    """`<img src>` 로 온 파비콘 요청은 401 대신 **호스트 캐시 아이콘**으로 응답한다.

    `<img>` 는 Authorization 헤더를 붙일 수 없어 원격(기기 인증) 환경에서는 늘 401 이 됐고,
    프론트가 글자 배지로 떨어졌다. 여기서는 PC 가 보는 것과 같은 파일
    (`data/favicons/<host>.<ext>`, `/api/favicon` 의 정본)을 그대로 돌려준다 — 기기마다 다른
    아이콘을 쓰지 않는다. 캐시가 없을 때만 번들 아이콘(`/icons/` 로 이미 공개)으로 폴백한다.
    응답은 `max-age` 로 기기에 저장되고, 서비스 워커 이미지 캐시도 재사용한다.
    """
    if request.method != "GET" or request.url.path != "/api/favicon":
        return None
    picked = _favicon_pick(request.query_params.get("url") or "")
    if not picked:
        return None
    return _favicon_file_response(*picked)


@app.middleware("http")
async def static_cache_control(request: Request, call_next):
    """앱 셸(HTML/JS/CSS)은 항상 재검증하게 한다.

    정적 파일에 `Cache-Control` 이 없으면 브라우저가 휴리스틱 캐시로 **예전 JS** 를 재사용해
    "UI 는 새것인데 스크립트는 예전 것" 상태가 된다(설정 카드가 초기화되지 않는 증상).
    로컬 UI 이므로 캐시 이득이 없어 재검증(304)으로 충분하다.
    """
    response = await call_next(request)
    path = request.url.path
    if request.method == "GET" and (
        path.endswith(".html")
        or path in ("/", "/recommend", "/trash", "/posts", "/confirmed", "/browse", "/browse/")
        or path.startswith(_SHELL_CACHE_PREFIXES)
    ):
        response.headers["Cache-Control"] = "no-cache"
    return response


# 원격 배포에서는 이 앱이 외부 사이트(릴레이 `/h/<host_id>/`)로 열린다.
# - 페어링 링크 토큰이 해시에 있어도 referrer 로 릴레이/외부 서버 로그에 남지 않게 한다
#   (해시는 referrer 에 실리지 않지만, 경로·쿼리가 새는 경로를 미리 없앤다).
# - 릴레이·외부 페이지가 앱을 iframe 으로 감싸 클릭재킹하는 것을 막는다.
_SECURITY_HEADERS = {
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """모든 응답에 보안 헤더를 붙인다(설계: docs/remote-access-plan.md §8)."""
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    # API 응답은 기기 토큰 권한 판정 결과(기기 목록·설정)를 담는다.
    # 썸네일처럼 자체 캐시 헤더를 이미 정한 응답은 그대로 둔다.
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# loopback 요청은 기기 토큰 없이 통과한다. 그래서 브라우저로 열린 아무 웹페이지가
# `http://127.0.0.1:17363/api/...` 로 POST 를 보내면 상태가 바뀐다(CSRF). 응답은 SOP 가
# 막지만 요청은 이미 실행된 뒤다. 공격자 도메인이 127.0.0.1 을 가리키는 DNS 리바인딩도
# 같은 경로로 통한다. 로컬 요청만 Host 와 Origin 을 함께 본다:
#   - Host: IP 리터럴 또는 localhost 여야 한다(도메인 이름이면 거부 → 리바인딩 차단)
#   - Origin: 있으면 요청 Host 와 같은 호스트여야 한다(없으면 curl·네이티브 클라이언트)
# 릴레이 경유 원격 요청은 Bearer 토큰을 이미 요구하므로 여기서 손대지 않는다
# (휴대폰 브라우저의 Origin 은 릴레이 주소라 로컬 Host 와 다르다).
_LOCAL_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_TRUSTED_HOST_NAMES = {"localhost", "testserver"}


def _host_only(value) -> str:
    """`[::1]:17363` / `127.0.0.1:17363` / `localhost` → 호스트 부분만 소문자로."""
    text = str(value or "").strip().lower()
    if text.startswith("["):
        return text[1:].split("]", 1)[0]
    if text.count(":") == 1:  # host:port (IPv6 리터럴은 대괄호로 온다)
        return text.split(":", 1)[0]
    return text


def _host_header_allowed(value) -> bool:
    host = _host_only(value)
    if not host:
        return False
    if host in _TRUSTED_HOST_NAMES:
        return True
    return remote_access.valid_ip_literal(host) is not None


def _origin_matches_host(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    if origin.strip().lower() == "null":
        return False
    parsed = urlsplit(origin.strip())
    if parsed.scheme not in ("http", "https"):
        return False
    return _host_only(parsed.netloc) == _host_only(request.headers.get("host"))


@app.middleware("http")
async def local_cross_origin_guard(request: Request, call_next):
    """로컬(loopback) 상태 변경 요청을 같은 출처로 제한한다(CSRF·DNS 리바인딩)."""
    if _remote_request_is_remote(request):
        return await call_next(request)
    if not _host_header_allowed(request.headers.get("host")):
        return JSONResponse(
            {"detail": "허용되지 않은 Host 헤더입니다."}, status_code=421
        )
    if request.method not in _LOCAL_SAFE_METHODS and not _origin_matches_host(request):
        return JSONResponse(
            {"detail": "다른 출처에서 온 요청은 허용되지 않습니다."}, status_code=403
        )
    return await call_next(request)


@app.middleware("http")
async def remote_guard(request: Request, call_next):
    request.state.remote_device = None
    if (
        not _remote_request_is_remote(request)
        or _remote_path_is_public(request.url.path)
        or (request.method, request.url.path) in _REMOTE_TOKEN_AUTH_PATHS
    ):
        return await call_next(request)
    if not SETTINGS.get("remoteEnabled"):
        return JSONResponse({"detail": "원격 접속이 꺼져 있습니다."}, status_code=403)
    device = remote_access.verify(_bearer_token(request))
    if device is None:
        fallback = _favicon_fallback_response(request)
        if fallback is not None:
            return fallback
        return JSONResponse(
            {"detail": "기기 인증이 필요합니다. 페어링 링크로 기기를 등록하세요."},
            status_code=401,
            headers={"WWW-Authenticate": 'Bearer realm="lafhvst"'},
        )
    request.state.remote_device = device
    if _remote_manage_required(request.method, request.url.path) and not _remote_manage_allowed(
        device
    ):
        return await _remote_finish(
            request,
            device,
            JSONResponse({"detail": "원격 권한이 부족합니다: manage"}, status_code=403),
        )
    client_host = remote_access.valid_ip_literal(
        request.client.host if request.client else None
    )
    try:
        await asyncio.to_thread(
            remote_access.touch,
            device["id"],
            ip=client_host or "",
            user_agent=request.headers.get("user-agent") or "",
        )
    except Exception:  # last_seen 갱신 실패가 요청을 막지 않도록
        pass
    return await _remote_finish(request, device, await call_next(request))


def _require_local_only(request: Request) -> None:
    """데스크톱(loopback)에서만 허용. 원격 기기는 IP와 무관하게 거부한다."""
    if getattr(request.state, "remote_device", None) is not None:
        raise HTTPException(status_code=403, detail="원격 접속에서는 지원하지 않는 기능입니다.")
    _require_local_client(request)


def _require_scope(request: Request, scope: str) -> None:
    """원격 기기의 작업 범위 확인. 로컬(loopback)은 항상 통과."""
    device = getattr(request.state, "remote_device", None)
    if device is None:
        return
    if _SCOPE_RANK.get(device.get("role") or "view", 0) >= _SCOPE_RANK.get(scope, 99):
        return
    if scope == "manage" and _remote_manage_allowed(device):
        return
    raise HTTPException(status_code=403, detail="원격 권한이 부족합니다: " + scope)


def _remote_host_id() -> str:
    host_id = str(SETTINGS.get("remoteHostId") or "").strip()
    if len(host_id) >= 16:
        return host_id
    host_id = secrets.token_urlsafe(16)
    SETTINGS["remoteHostId"] = host_id
    models.update_app_settings({"remoteHostId": host_id})
    return host_id


def _remote_agent_token() -> str:
    token = str(SETTINGS.get("remoteAgentToken") or "").strip()
    if len(token) >= 16:
        return token
    token = secrets.token_urlsafe(32)
    SETTINGS["remoteAgentToken"] = token
    models.update_app_settings({"remoteAgentToken": token})
    return token


def _remote_public_base() -> str:
    """공개 주소. 릴레이 설정이 없으면 같은 네트워크(LAN) 주소로 폴백한다."""
    relay = str(SETTINGS.get("remoteRelayUrl") or "").strip().rstrip("/")
    if relay:
        return relay + "/h/" + _remote_host_id()
    addresses = utils.local_ipv4_addresses()
    host = addresses[0] if addresses else "127.0.0.1"
    return "http://%s:%d" % (host, SERVER_PORT)


def _remote_pair_payload() -> dict | None:
    """QR/링크에 담을 페어링 정보(활성 토큰이 없으면 None)."""
    state = remote_access.pair_state()
    token = state.get("token")
    if not state.get("active") or not token:
        return None
    base = _remote_public_base()
    name = "LAFhvst"
    expires_at = int(state["expires_at"])
    e2e = remote_crypto.AVAILABLE
    app_public = ""
    if e2e:
        try:
            _private, app_public = _e2e_keys()
        except Exception:  # 키 생성 실패 시 평문(v1) 페어링으로 폴백
            e2e = False
            app_public = ""
    suffix = "&v=2&pk=%s" % quote(app_public, safe="") if e2e else ""
    link = "%s/pair.html#t=%s&n=%s&e=%d%s" % (
        base,
        quote(token, safe=""),
        quote(name),
        expires_at,
        suffix,
    )
    app_link = "lafhvst://pair?v=%d&n=%s&u=%s&t=%s&e=%d%s" % (
        2 if e2e else 1,
        quote(name),
        quote(base, safe=""),
        quote(token, safe=""),
        expires_at,
        suffix,
    )
    return {
        "host_id": _remote_host_id(),
        "public_url": base,
        "link": link,
        "app_link": app_link,
        "app_public_key": app_public,
        "e2e": e2e,
        "expires_at": state["expires_at"],
        "expires_in": state["expires_in"],
    }


def _remote_ensure_pair_link() -> None:
    """원격 접속이 켜져 있는 동안 페어링 링크가 항상 살아 있게 한다.

    활성 토큰은 5분이면 만료된다. 재발급을 사용자 클릭에만 맡기면 데스크톱 화면이
    만료됨 상태로 남아, 나중에 기기를 추가하려는 사용자가 이유를 알 수 없는 막다른 길에
    빠진다. 데스크톱(loopback)에서 상태를 조회할 때 만료된 경우에만 새로 발급한다
    (활성 토큰은 건드리지 않으므로 진행 중인 스캔을 방해하지 않는다).
    """
    if not SETTINGS.get("remoteEnabled"):
        return
    if remote_access.pair_state().get("active"):
        return
    remote_access.issue_pair_token()


async def _remote_start_transport() -> dict:
    """릴레이 연결 기동. 릴레이 미설정이면 LAN 전용으로 표시한다."""
    from core import remote_tunnel

    relay = str(SETTINGS.get("remoteRelayUrl") or "").strip()
    desired = (relay + "/h/" + _remote_host_id()) if relay else _remote_public_base()
    current = str(remote_tunnel.tunnel.state().get("url") or "")
    if remote_tunnel.tunnel.running and current == desired:
        # 이미 같은 목적지로 연결돼 있다(중복 세션은 서로를 대체해 요청이 끊긴다).
        return _remote_transport_state()
    if remote_tunnel.tunnel.running:
        # 릴레이 주소가 바뀌었거나 LAN 전용으로 전환 → 기존 연결을 정리하고 새로 시작한다.
        await _remote_stop_transport()
    if not remote_access.pair_state().get("active"):
        # 원격 접속이 켜져 있는 동안에는 항상 페어링 링크(QR)가 준비되어 있어야 한다.
        remote_access.issue_pair_token()
    if not relay:
        _remote_state.update(
            {
                "transport": "lan",
                "running": True,
                "url": _remote_public_base(),
                "error": "",
                "since": time.time(),
            }
        )
        return _remote_transport_state()

    port = SERVER_PORT + 1
    global _remote_listener
    if _remote_listener is None:
        _remote_listener = remote_listener.RemoteListener(app)
    started = await asyncio.to_thread(_remote_listener.start, port)
    if not started:
        _remote_state.update(
            {
                "transport": "relay",
                "running": False,
                "url": _remote_public_base(),
                "error": "원격 리스너(127.0.0.1:%d)를 열지 못했습니다." % port,
                "since": time.time(),
            }
        )
        return _remote_transport_state()
    await remote_tunnel.tunnel.start(
        relay_url=relay,
        host_id=_remote_host_id(),
        agent_token=_remote_agent_token(),
        target_port=port,
        label=_remote_label(),
    )
    _remote_state.update(remote_tunnel.tunnel.state())
    _remote_state["listener_port"] = port
    return _remote_transport_state()


async def _remote_stop_transport() -> dict:
    relay = str(SETTINGS.get("remoteRelayUrl") or "").strip()
    if relay:
        from core import remote_tunnel

        await remote_tunnel.tunnel.stop()
    if _remote_listener is not None:
        await asyncio.to_thread(_remote_listener.stop)
    _remote_state.update(
        {
            "transport": "none",
            "running": False,
            "url": "",
            "error": "",
            "since": None,
            "listener_port": 0,
        }
    )
    return _remote_transport_state()


def _remote_transport_state() -> dict:
    """전송 상태. 릴레이 사용 중이면 에이전트의 실시간 상태를 합쳐 반환한다."""
    state = dict(_remote_state)
    if str(SETTINGS.get("remoteRelayUrl") or "").strip():
        from core import remote_tunnel

        live = remote_tunnel.tunnel.state()
        listener_port = state.get("listener_port", 0)
        state.update(live)
        state["listener_port"] = listener_port
    return state


def _remote_label() -> str:
    try:
        return "LAFhvst " + updater.current_version()
    except Exception:
        return "LAFhvst"


async def _remote_autostart() -> None:
    """앱 시작 시 원격 접속이 켜져 있고 자동 시작이면 릴레이 연결을 복구한다."""
    try:
        await _remote_start_transport()
        error_logger.log("INFO", "remote", "원격 접속을 자동으로 시작했습니다.", scope="remote")
    except Exception as exc:  # 시작 실패가 앱을 막지 않도록
        _remote_state.update({"running": False, "error": str(exc)[:200]})
        error_logger.log(
            "ERROR", "remote", "원격 접속 자동 시작 실패 · " + str(exc), scope="remote"
        )


_NOTIFY_TITLE_PREFIX = {
    "success": "[LAFhvst] 수집 완료 · ",
    "error": "[LAFhvst] 수집 실패 · ",
    "source_stop": "[LAFhvst] 소스 중지 · ",
    "source_resume": "[LAFhvst] 소스 재개 · ",
}


async def _notify(
    event: str, *, source_name: str, source_id: int | None, message: str, title: str | None = None
) -> None:
    """알림 웹훅 전송. 실패해도 수집 흐름을 막지 않는다."""
    title = title or (
        _NOTIFY_TITLE_PREFIX.get(event, "[LAFhvst] 수집 실패 · ") + source_name
    )
    try:
        await asyncio.to_thread(
            notifier.notify,
            event,
            title=title,
            message=message,
            source_id=source_id,
            settings=SETTINGS,
        )
    except Exception:  # 알림 실패는 조용히 무시한다
        pass


def _e2e_keys():
    """앱 E2E 키쌍(최초 1회 생성해 설정에 보관). 반환: (개인키, 공개키 b64url)."""
    private_text = str(SETTINGS.get("remoteE2EPrivateKey") or "").strip()
    public_text = str(SETTINGS.get("remoteE2EPublicKey") or "").strip()
    if private_text and public_text:
        try:
            return remote_crypto.load_private_key(private_text), public_text
        except Exception:  # 손상된 키는 재발급한다(기존 기기는 재페어링 필요)
            pass
    private, public_text = remote_crypto.generate_keypair()
    SETTINGS["remoteE2EPrivateKey"] = remote_crypto.private_key_b64(private)
    SETTINGS["remoteE2EPublicKey"] = public_text
    models.update_app_settings(
        {
            "remoteE2EPrivateKey": SETTINGS["remoteE2EPrivateKey"],
            "remoteE2EPublicKey": public_text,
        }
    )
    return private, public_text


_pair_limit_log: dict[str, float] = {}


def _pair_rate_limited(request: Request) -> None:
    """페어링 시도가 레이트리밋에 걸렸으면 `429` + `Retry-After` 로 알린다.

    `/api/pair/claim` 은 토큰 만료(401)와 시도 과다(429)를 구분해야 폰 화면이
    "QR 재발급"을 권할지 "잠시 대기"를 권할지 정할 수 있다.
    """
    client_host = request.client.host if request.client else ""
    wait = remote_access.retry_after(client_host)
    if wait <= 0:
        return
    now = time.time()
    if len(_pair_limit_log) > 512:  # 위조 IP 로 무한히 커지지 않게
        _pair_limit_log.clear()
    if now - _pair_limit_log.get(client_host, 0.0) > 60.0:
        _pair_limit_log[client_host] = now
        error_logger.log(
            "WARN",
            "remote",
            "페어링 시도가 너무 많아 차단했습니다. · %s (%d초 대기)" % (client_host or "-", wait),
            scope="remote",
        )
    raise HTTPException(
        status_code=429,
        detail="페어링 시도가 너무 많습니다. %d초 후 다시 시도하세요." % wait,
        headers={"Retry-After": str(wait)},
    )


def _pair_claim(request: Request, pair_token: str, *, name: str = "",
                user_agent: str = "", public_key: str | None = None):
    """`remote_access.claim` 을 호출하되, 거부된 시도는 `429` 로 구분해 알린다."""
    client_host = request.client.host if request.client else ""
    before = remote_access.attempt_count(client_host)
    result = remote_access.claim(
        pair_token,
        name=name,
        ip=client_host,
        user_agent=user_agent,
        public_key=public_key,
    )
    if result is None and remote_access.attempt_count(client_host) <= before:
        _pair_rate_limited(request)  # 시도 자체가 거부됨 — 토큰 문제가 아니다
    return result


def _pair_claim_e2e(payload: "PairClaimPayload", request: Request) -> dict:
    """E2E v2 페어링: 요청/응답 모두 페어링 토큰에서 파생한 키로 암호화한다."""
    if not remote_crypto.AVAILABLE:
        raise HTTPException(status_code=503, detail=remote_crypto.MISSING_REASON)
    phone_public = (payload.pk or "").strip()
    if not phone_public:
        raise HTTPException(status_code=400, detail="폰 공개키가 없습니다.")
    token = remote_access.pair_state().get("token")
    if not token:
        raise HTTPException(status_code=401, detail="활성 페어링 링크가 없습니다. QR을 다시 발급하세요.")
    private, _public = _e2e_keys()
    client_host = request.client.host if request.client else ""
    try:
        key = remote_crypto.pair_key(private, phone_public, token)
        inner = remote_crypto.decode_pair_request(key, payload.model_dump())
    except Exception:
        remote_access.record_failure(client_host)
        raise HTTPException(status_code=401, detail="페어링 봉투를 복호화할 수 없습니다.")
    result = _pair_claim(
        request,
        inner["token"],
        name=inner["name"],
        user_agent=request.headers.get("user-agent") or "",
        public_key=phone_public,
    )
    if result is None:
        raise HTTPException(status_code=401, detail="페어링 토큰이 유효하지 않거나 만료되었습니다.")
    error_logger.log(
        "INFO",
        "remote",
        "원격 기기를 등록했습니다(E2E). · %s (%s)" % (result["device"]["name"], client_host or "-"),
        scope="remote",
    )
    return remote_crypto.encode_pair_response(
        key,
        {
            "device_id": result["device"]["id"],
            "device_token": result["token"],
            "host_id": _remote_host_id(),
            "public_url": _remote_public_base(),
            "name": result["device"]["name"],
        },
    )


@app.post("/api/e2e")
async def api_e2e(request: Request) -> Response:
    """E2E v2 봉투 처리(릴레이는 본문을 해석할 수 없다).

    봉투 안의 요청은 **원격 리스너를 경유**해 실행한다 → 미들웨어·스코프 검증이 그대로 적용된다.
    """
    body = await request.body()
    if not remote_crypto.AVAILABLE:
        raise HTTPException(status_code=503, detail=remote_crypto.MISSING_REASON)
    if not body or body[0] != remote_crypto.ENVELOPE_MAGIC:
        raise HTTPException(status_code=400, detail="지원하지 않는 봉투입니다.")
    if len(body) > E2E_MAX_ENVELOPE_BYTES:
        raise HTTPException(status_code=413, detail="봉투가 너무 큽니다.")
    device_id = int.from_bytes(body[1:5], "big")
    device = remote_access.e2e_device(device_id)
    if device is None or not device.get("public_key"):
        raise HTTPException(status_code=401, detail="등록된 E2E 기기가 아닙니다.")
    private, _public = _e2e_keys()
    try:
        key = remote_crypto.session_key(private, device["public_key"], device_id)
        inner = remote_crypto.decode_request(device_id, key, body)
    except Exception:
        raise HTTPException(status_code=401, detail="봉투를 복호화할 수 없습니다.")
    if inner["path"].startswith("/api/e2e"):
        raise HTTPException(status_code=400, detail="중첩 봉투는 허용하지 않습니다.")
    if not remote_access.accept_counter(device_id, inner["counter"]):
        raise HTTPException(status_code=401, detail="재전송된 요청입니다.")
    try:
        status, headers, payload = await _e2e_inner_request(inner)
    except ValueError:
        # 봉투 안의 method/path/header 가 HTTP/1.1 요청 형식에 어긋나면 400 으로 거부한다.
        raise HTTPException(status_code=400, detail="잘못된 요청 형식입니다.")
    counter = _e2e_next_counter(device_id)
    envelope = remote_crypto.encode_response(
        device_id,
        counter,
        key,
        status=status,
        headers=_e2e_response_headers(headers),
        body=payload,
    )
    return Response(
        envelope,
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store"},
    )


def _e2e_response_headers(headers: dict) -> dict:
    """폰에 돌려줄 응답 헤더(홉바이홉·길이 관련 제거)."""
    drop = {
        "connection",
        "keep-alive",
        "transfer-encoding",
        "content-length",
        "date",
        "server",
    }
    return {
        str(key): str(value)
        for key, value in (headers or {}).items()
        if str(key).lower() not in drop
    }


def _e2e_next_counter(device_id: int) -> int:
    """기기별 응답 카운터(폰이 단조 증가를 검증한다).

    카운터를 메모리에만 두면 앱 재시작 직후 같은 (키, nonce) 로 다시 암호화된다 —
    nonce 는 카운터에서만 나오므로 릴레이가 두 봉투를 XOR 해 평문을 복구할 수 있다.
    DB 에 영속화해 재시작 후에도 이어 올린다.
    """
    try:
        value = remote_access.next_out_counter(device_id)
    except Exception:  # 저장 실패 — 재사용만 피하면 되므로 크게 건너뛴다
        value = -1
    if value >= 0:
        with _e2e_counter_lock:
            _e2e_counters[device_id] = value
        return value
    with _e2e_counter_lock:
        value = _e2e_counters.get(device_id, -1) + 1_000_000
        _e2e_counters[device_id] = value
        return value


async def _e2e_inner_request(inner: dict) -> tuple[int, dict, bytes]:
    """봉투 안의 요청을 원격 리스너로 실행한다."""
    if _remote_listener is None or not _remote_listener.running:
        raise HTTPException(status_code=503, detail="원격 리스너가 실행 중이 아닙니다.")
    from core import remote_tunnel

    return await remote_tunnel.local_request(
        SERVER_PORT + 1,
        inner["method"],
        inner["path"],
        inner["query"],
        inner["headers"],
        inner["body"],
        max_bytes=E2E_MAX_INNER_BYTES,
    )


@app.get("/api/notify/status")
def notify_status() -> dict:
    return notifier.status()


@app.post("/api/notify/test")
async def notify_test(request: Request) -> dict:
    """설정된 웹훅으로 테스트 알림을 1회 보낸다(스로틀 무시)."""
    _require_scope(request, "control")
    return await asyncio.to_thread(notifier.send_test, settings=SETTINGS)


@app.get("/api/notify/recent")
def notify_recent(limit: int = Query(default=20, ge=0, le=50)) -> dict:
    """최근 알림 기록(최신순). 웹훅이 꺼져 있어도 남는다."""
    return {"events": notifier.recent(limit)}


@app.delete("/api/notify/recent")
async def notify_recent_clear(request: Request) -> dict:
    """최근 알림 기록을 비운다."""
    _require_scope(request, "control")
    return {"cleared": await asyncio.to_thread(notifier.clear_recent)}


class DiscordReportSendPayload(BaseModel):
    since_minutes: int | None = None


_DISCORD_REPORT_LOCK = asyncio.Lock()


async def _discord_report_tick() -> None:
    """정기 Discord 수집 현황 보고 틱."""
    if _DISCORD_REPORT_LOCK.locked():
        return
    if not discord_report.is_report_due(SETTINGS):
        return
    async with _DISCORD_REPORT_LOCK:
        if not discord_report.is_report_due(SETTINGS):
            return
        result = await asyncio.to_thread(
            discord_report.send_report, settings=SETTINGS, force=False
        )
        sent_at = result.get("sent_at")
        if sent_at and (result.get("ok") or result.get("skipped") == "empty"):
            SETTINGS["discordReportLastAt"] = sent_at
            try:
                await asyncio.to_thread(
                    models.update_app_settings, {"discordReportLastAt": sent_at}
                )
            except Exception:
                pass


@app.get("/api/notify/report/status")
def notify_report_status() -> dict:
    """정기 Discord 현황 보고 설정·상태 요약."""
    return discord_report.report_status(SETTINGS)


@app.get("/api/notify/report/preview")
async def notify_report_preview(
    since_minutes: int | None = Query(default=None, ge=1, le=10080),
) -> dict:
    """전송 없이 현재 시점의 Discord 현황 보고 스냅샷과 첨부 예정 목록을 미리본다."""
    return await asyncio.to_thread(
        discord_report.preview_report,
        settings=SETTINGS,
        since_minutes=since_minutes,
    )


@app.post("/api/notify/report/send")
async def notify_report_send(
    request: Request,
    payload: DiscordReportSendPayload | None = None,
) -> dict:
    """Discord 수집 현황 보고를 즉시 1회 전송한다."""
    _require_scope(request, "control")
    since_minutes = payload.since_minutes if payload is not None else None
    async with _DISCORD_REPORT_LOCK:
        result = await asyncio.to_thread(
            discord_report.send_report,
            settings=SETTINGS,
            force=True,
            since_minutes=since_minutes,
        )
        sent_at = result.get("sent_at")
        if sent_at and result.get("ok"):
            SETTINGS["discordReportLastAt"] = sent_at
            try:
                await asyncio.to_thread(
                    models.update_app_settings, {"discordReportLastAt": sent_at}
                )
            except Exception:
                pass
    return result


class PairClaimPayload(BaseModel):
    t: str = ""
    name: str = ""
    v: int = 1
    pk: str = ""
    enc: str = ""


@app.get("/api/remote/status")
def remote_status(request: Request) -> dict:
    device = getattr(request.state, "remote_device", None)
    if device is None:
        _require_local_client(request)
    state = _remote_transport_state()
    payload = {
        "enabled": bool(SETTINGS.get("remoteEnabled")),
        "transport": state.get("transport") or "none",
        "running": bool(state.get("running")),
        "url": state.get("url") or "",
        "error": state.get("error") or "",
        "relay_url": str(SETTINGS.get("remoteRelayUrl") or ""),
        "host_id": _remote_host_id(),
        "allow_destructive": bool(SETTINGS.get("remoteAllowDestructive")),
        "device": device,
        "devices": [],
        "pair": None,
    }
    if device is None:  # 기기 목록/페어링 정보는 데스크톱에서만 본다
        _remote_ensure_pair_link()
        payload["devices"] = remote_access.list_devices()
        payload["pair"] = _remote_pair_payload()
    else:
        payload["devices"] = [device]  # 원격 기기는 자기 자신만 본다
    return payload


@app.post("/api/remote/enable")
async def remote_enable(request: Request) -> dict:
    _require_local_client(request)
    SETTINGS["remoteEnabled"] = True
    models.update_app_settings({"remoteEnabled": True})
    remote_access.issue_pair_token()
    await _remote_start_transport()
    error_logger.log("INFO", "remote", "원격 접속을 켰습니다.", scope="remote")
    return {
        "ok": True,
        "enabled": True,
        "pair": _remote_pair_payload(),
        "state": _remote_transport_state(),
    }


@app.post("/api/remote/disable")
async def remote_disable(request: Request) -> dict:
    _require_local_client(request)
    SETTINGS["remoteEnabled"] = False
    models.update_app_settings({"remoteEnabled": False})
    remote_access.clear_pair_tokens()
    await _remote_stop_transport()
    error_logger.log("INFO", "remote", "원격 접속을 껐습니다.", scope="remote")
    return {"ok": True, "enabled": False, "state": _remote_transport_state()}


@app.post("/api/remote/rotate")
def remote_rotate(request: Request) -> dict:
    _require_local_client(request)
    if not SETTINGS.get("remoteEnabled"):
        raise HTTPException(status_code=409, detail="원격 접속이 꺼져 있습니다.")
    remote_access.issue_pair_token()
    return {"ok": True, "pair": _remote_pair_payload()}


@app.delete("/api/remote/devices/{device_id}")
def remote_revoke_device(device_id: int, request: Request) -> dict:
    _require_local_client(request)
    revoked = remote_access.revoke(device_id)
    if revoked:
        error_logger.log(
            "INFO", "remote", "원격 기기를 회수했습니다. · id=%d" % device_id, scope="remote"
        )
    return {"ok": revoked}


@app.delete("/api/remote/devices")
def remote_revoke_all_devices(request: Request) -> dict:
    """등록된 원격 기기를 한 번에 회수한다(분실·기기 교체 시)."""
    _require_local_client(request)
    revoked = remote_access.revoke_all()
    if revoked:
        error_logger.log(
            "INFO", "remote", "원격 기기를 모두 회수했습니다. · %d대" % revoked, scope="remote"
        )
    return {"ok": True, "revoked": revoked}


@app.patch("/api/remote/devices/{device_id}")
def remote_rename_device(device_id: int, payload: dict, request: Request) -> dict:
    """기기 이름 변경(데스크톱 전용).

    이름은 UA 에서 추정하므로(`iPhone · Safari`) 같은 기종이 둘이면 **구분되지 않는다**.
    회수 대상은 사람이 고르는 값이라, 고를 수 있게 이름을 고칠 수 있어야 한다.
    """
    _require_local_client(request)
    name = str((payload or {}).get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="기기 이름이 필요합니다.")
    device = remote_access.rename(device_id, name)
    if device is None:
        raise HTTPException(status_code=404, detail="등록된 기기를 찾을 수 없습니다.")
    error_logger.log(
        "INFO",
        "remote",
        "원격 기기 이름을 바꿨습니다. · id=%d · %s" % (device_id, device["name"]),
        scope="remote",
    )
    return {"ok": True, "device": device}


QR_QUIET_ZONE_MODULES = 4    # QR 규격 최소 여백. 2 로 두면 폰 스캔이 흔들린다.
QR_TARGET_PIXELS = 360       # 패널 표시 폭(180px)의 2배 — 고해상도 폰에서도 모듈이 뭉개지지 않게.
QR_MIN_SCALE = 4
QR_MAX_SCALE = 16


def _remote_qr_png(link: str) -> tuple[bytes, dict]:
    """페어링 링크를 QR PNG 로 만든다. 모듈(픽셀) 크기는 링크 길이에 맞춰 정한다.

    링크는 E2E 공개키가 붙으면 길어져 심볼 버전이 올라간다. 픽셀 크기를 고정하면
    긴 링크에서 모듈이 1~2px 로 눌려 스캔이 안 되고, 짧은 링크는 흐릿하게 확대되므로
    표시 폭의 2배에 가깝게 스케일을 계산한다.
    """
    import segno

    qr = segno.make(link, error="m")
    modules = qr.symbol_size(scale=1, border=QR_QUIET_ZONE_MODULES)[0]
    scale = max(QR_MIN_SCALE, min(QR_MAX_SCALE, int(round(QR_TARGET_PIXELS / modules))))
    buffer = io.BytesIO()
    qr.save(buffer, kind="png", scale=scale, border=QR_QUIET_ZONE_MODULES)
    return buffer.getvalue(), {
        "scale": scale,
        "border": QR_QUIET_ZONE_MODULES,
        "modules": modules,
        "size": modules * scale,
    }


@app.get("/api/remote/qr.png")
def remote_qr(request: Request) -> Response:
    _require_local_client(request)
    payload = _remote_pair_payload()
    if payload is None:
        raise HTTPException(status_code=404, detail="활성 페어링 링크가 없습니다.")
    try:
        data, _meta = _remote_qr_png(payload["link"])
    except ImportError:
        raise HTTPException(status_code=503, detail="segno 패키지가 필요합니다.")
    return Response(
        data,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/pair/claim")
def pair_claim(payload: PairClaimPayload, request: Request) -> dict:
    if not SETTINGS.get("remoteEnabled"):
        raise HTTPException(status_code=403, detail="원격 접속이 꺼져 있습니다.")
    _pair_rate_limited(request)  # 복호화 전에 차단 — CPU 를 쓰지 않는다
    if int(payload.v or 1) >= 2 and payload.enc:
        return _pair_claim_e2e(payload, request)
    client_host = request.client.host if request.client else ""
    result = _pair_claim(
        request,
        payload.t,
        name=payload.name,
        user_agent=request.headers.get("user-agent") or "",
    )
    if result is None:
        raise HTTPException(
            status_code=401, detail="페어링 토큰이 유효하지 않거나 만료되었습니다."
        )
    error_logger.log(
        "INFO",
        "remote",
        "원격 기기를 등록했습니다. · %s (%s)" % (result["device"]["name"], client_host or "-"),
        scope="remote",
    )
    return {
        "ok": True,
        "device": result["device"],
        "device_token": result["token"],
        "host_id": _remote_host_id(),
        "public_url": _remote_public_base(),
    }



@app.get("/api/version")
def api_version() -> dict:
    return {
        "version": updater.current_version(),
        "frozen": utils.is_frozen(),
        "exe": updater.current_exe_name(),
    }


@app.get("/api/diagnostics/db")
def api_diagnostics_db(request: Request) -> dict:
    """DB 커넥션 사용 현황(로컬 전용).

    `open_connections` 에 오래 열린 커넥션이 남아 있으면 세션이 파일 I/O 를 감싸고
    있거나 close 가 누락된 것이다. `checkout - checkin == in_use` 가 정상이다.
    """
    _require_local_only(request)
    return database.pool_snapshot()


@app.post("/api/update/check")
def api_update_check() -> dict:
    info = updater.check_for_update()
    _update_state["last"] = info
    return info


@app.get("/api/update/status")
def api_update_status() -> dict:
    return {
        "last": _update_state.get("last"),
        "applying": _update_state.get("applying"),
        "result": _update_state.get("result"),
        "progress": updater.get_progress(),
        "version": updater.current_version(),
        "supported": updater.is_supported(),
    }


@app.post("/api/update/apply")
def api_update_apply(request: Request) -> dict:
    # 앱 파일을 교체하는 작업이라 데스크톱(loopback)에서만 실행한다.
    _require_local_client(request)
    info = _update_state.get("last") or updater.check_for_update()
    if not info.get("available"):
        raise HTTPException(status_code=400, detail="이미 최신 버전입니다.")
    if _update_state.get("applying"):
        return {"ok": False, "error": "already-applying"}
    return _perform_update_apply(info)


@app.get("/api/sites")
def list_sites() -> dict:
    session = _session()
    try:
        used = models.distinct_sites(session)
    finally:
        session.close()
    return {"used": used, "supported": sites.supported_sites()}


@app.get("/api/url/resolve")
def resolve_url(url: str = Query(default="")) -> dict:
    return site_url.resolve(url)


@app.get("/api/url/build")
def build_url(site: str = Query(default=""), key: str = Query(default="")) -> dict:
    return site_url.build(site, key)


@app.get("/api/explorer/items")
def explorer_items(folder_id: str | None = Query(default=None), q: str | None = None) -> dict:
    fid = None
    if folder_id not in (None, "", "null", "root"):
        try:
            fid = int(folder_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid folder_id")
    session = _session()
    try:
        folders, sources = models.list_explorer(session, fid)
        return {
            "folder_id": fid,
            "folder": models.get_folder(session, fid) if fid is not None else None,
            "breadcrumb": models.breadcrumb(session, fid),
            "folders": folders,
            "sources": sources,
            "query": q or "",
        }
    finally:
        session.close()


@app.get("/api/explorer/path")
def explorer_path(folder_id: str | None = Query(default=None)) -> list[dict]:
    fid = None
    if folder_id not in (None, "", "null", "root"):
        try:
            fid = int(folder_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid folder_id")
    session = _session()
    try:
        return models.breadcrumb(session, fid)
    finally:
        session.close()


@app.get("/api/explorer/tree")
def explorer_tree() -> dict:
    session = _session()
    try:
        folders, sources = models.list_explorer(session, None)
        return {"type": "root", "name": "root", "children": folders, "sources": sources}
    finally:
        session.close()


@app.get("/api/folders")
def list_all_folders() -> list[dict]:
    session = _session()
    try:
        return models.all_folders_flat(session)
    finally:
        session.close()


@app.get("/api/tags")
def list_tags() -> list[dict]:
    """태그 입력 자동완성 어휘 — 실제 사용 빈도 + 분류 태그(등급·지역) 고정 어휘."""
    session = _session()
    try:
        return models.tag_catalog(session)
    finally:
        session.close()


@app.get("/api/sources/{source_id}/post-tags")
def source_post_tags(source_id: int, limit: int = 80) -> dict:
    """편집 창 자동완성용 — 그 소스 게시물에 실제로 붙은 태그(``post_index``)."""
    session = _session()
    try:
        if session.get(models.Source, source_id) is None:
            raise HTTPException(status_code=404, detail="source not found")
        return models.source_post_tags(session, source_id, limit=limit)
    finally:
        session.close()


@app.get("/api/artists")
def list_artists(request: Request) -> dict:
    """작가 태그 화면 — 지역·등급·검토 대기열(``artists.tag_board``)."""
    _require_scope(request, "view")
    session = _session()
    try:
        return artists.tag_board(session)
    finally:
        session.close()


@app.put("/api/artists/{artist_id}/region")
def put_artist_region(
    artist_id: int, payload: ArtistRegionPayload, request: Request
) -> dict:
    """작가 지역 교체(빈 목록은 해제). 소스 태그 미러는 ``set_region`` 이 맞춘다."""
    _require_scope(request, "manage")
    session = _session()
    try:
        artist = artists.set_region_for(session, artist_id, payload.values)
        if artist is None:
            raise HTTPException(status_code=404, detail="artist not found")
        return artists.artist_tag_row(session, artist)
    finally:
        session.close()


@app.put("/api/artists/{artist_id}/rating")
def put_artist_rating(
    artist_id: int, payload: ArtistRatingPayload, request: Request
) -> dict:
    """작가 등급 교체(미분류 표기는 해제). 어휘 밖 값은 400."""
    _require_scope(request, "manage")
    session = _session()
    try:
        try:
            artist = artists.set_rating_for(session, artist_id, payload.value)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        if artist is None:
            raise HTTPException(status_code=404, detail="artist not found")
        return artists.artist_tag_row(session, artist)
    finally:
        session.close()


@app.post("/api/artists/pending/{tag_id}/approve")
def approve_artist_pending(tag_id: int, request: Request) -> dict:
    """검토 대기열의 지역 제안 승인 — 판정 문자열(approved/implied/confirmed)을 돌려준다."""
    _require_scope(request, "manage")
    session = _session()
    try:
        verdict = artists.resolve_pending(session, tag_id, approve=True)
        if verdict is None:
            raise HTTPException(status_code=404, detail="pending tag not found")
        return {"ok": True, "verdict": verdict}
    finally:
        session.close()


@app.post("/api/artists/pending/{tag_id}/reject")
def reject_artist_pending(tag_id: int, request: Request) -> dict:
    """검토 대기열의 지역 제안 반려(행 삭제)."""
    _require_scope(request, "manage")
    session = _session()
    try:
        verdict = artists.resolve_pending(session, tag_id, approve=False)
        if verdict is None:
            raise HTTPException(status_code=404, detail="pending tag not found")
        return {"ok": True, "verdict": verdict}
    finally:
        session.close()


@app.get("/api/folders/{folder_id}")
def get_folder(folder_id: int) -> dict:
    session = _session()
    try:
        folder = models.get_folder(session, folder_id)
        if folder is None:
            raise HTTPException(status_code=404, detail="folder not found")
        return folder
    finally:
        session.close()


@app.post("/api/folders", status_code=201)
def create_folder(payload: FolderPayload) -> dict:
    session = _session()
    try:
        return models.create_folder(session, payload.model_dump(exclude_unset=True))
    finally:
        session.close()


def _require_no_remote_alt_path_change(request: Request, config) -> None:
    """원격 기기가 대체경로(alt_paths/cmb_paths)를 바꿀 수 없게 막는다.

    대체경로는 동기화가 파일을 써 넣는 경로라, 원격 설정 변경이 임의
    디렉터리 쓰기/삭제로 이어질 수 있다. 로컬 절대경로 기능은 유지한다.
    """
    if getattr(request.state, "remote_device", None) is None:
        return
    if not isinstance(config, dict):
        return
    changed = [key for key in ("alt_paths", "cmb_paths") if key in config]
    if changed:
        raise HTTPException(
            status_code=403,
            detail="원격에서는 대체경로를 바꿀 수 없습니다: " + ", ".join(changed),
        )


@app.put("/api/folders/{folder_id}")
def update_folder(folder_id: int, payload: FolderPayload, request: Request) -> dict:
    _require_scope(request, "control")
    _require_no_remote_alt_path_change(request, payload.config)
    session = _session()
    try:
        try:
            folder = models.update_folder(
                session, folder_id, payload.model_dump(exclude_unset=True)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if folder is None:
            raise HTTPException(status_code=404, detail="folder not found")
        return folder
    finally:
        session.close()


def _backup_delete(kind: str, items: list[dict]) -> dict | None:
    items = [item for item in items if item]
    if not items:
        return None
    try:
        return trash.create(kind, items)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="삭제 백업 실패: %s" % exc)


@app.delete("/api/folders/{folder_id}")
def delete_folder(folder_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        backup = _backup_delete("folder", [trash.snapshot_folder(session, folder_id)])
        result = {"deleted": models.delete_folder(session, folder_id)}
        if backup:
            result["trash_id"] = backup["id"]
        return result
    finally:
        session.close()


@app.get("/api/sources")
def list_sources() -> list[dict]:
    session = _session()
    try:
        return models.list_all_sources(session)
    finally:
        session.close()


@app.get("/api/console/sources")
def console_sources(
    q: str | None = None,
    site: str | None = None,
    status: str | None = None,
    cyc: int | None = None,
    sort: str = "name",
) -> dict:
    """소스 콘솔(DB 탭 부가기능)용 경량 목록.

    ``/api/sources`` 는 220건 509KB 다(폴더 상속·경로·KDE 예측까지 계산). 표 한 장을
    그리는 데 그 전부가 필요하지 않다. 행을 누르면 ``/api/sources/{id}`` 로 하나만 받는다.
    """
    session = _session()
    try:
        rows = session.execute(select(models.Source)).scalars().all()
        items = []
        for row in rows:
            cyc_value = int(row.cyc_option or 0)
            items.append(
                {
                    "id": row.id,
                    "name": row.name or "",
                    "site": row.site or "",
                    "key": row.key or "",
                    "url": row.url or "",
                    "folder_id": row.folder_id,
                    "cyc": cyc_value,
                    "status": models.source_status_value(row.status),
                    "run_status": row.run_status or "",
                    "last_success_at": models._iso(row.last_success_at),
                    "recent_run_at": models._iso(row.recent_run_at),
                    "last_attempt_at": models._iso(row.last_attempt_at),
                    "status_reason": row.status_reason or "",
                }
            )
        if q:
            needle = q.strip().lower()
            items = [
                item
                for item in items
                if needle in item["name"].lower()
                or needle in item["key"].lower()
                or needle in item["url"].lower()
                or needle in item["site"].lower()
            ]
        if site:
            items = [item for item in items if item["site"] == site]
        if status:
            items = [item for item in items if item["status"] == status]
        if cyc is not None:
            items = [item for item in items if item["cyc"] == int(cyc)]
        sites = sorted({item["site"] for item in items if item["site"]})
        statuses = sorted({item["status"] for item in items if item["status"]})
        if sort == "site":
            items.sort(key=lambda item: (item["site"], item["name"]))
        elif sort == "run":
            items.sort(key=lambda item: (item["recent_run_at"] or "", item["name"]), reverse=True)
        elif sort == "status":
            items.sort(key=lambda item: (item["status"], item["name"]))
        else:
            items.sort(key=lambda item: item["name"].lower())
        return {
            "items": items,
            "total": len(items),
            "sites": sites,
            "statuses": statuses,
        }
    finally:
        session.close()


@app.get("/api/events")
async def api_events(request: Request) -> Response:
    """SSE 스트림: 대시보드 변화와 감시 이벤트를 한 연결로 밀어준다(폴링 대체).

    - 하트비트를 `SSE_HEARTBEAT_SECONDS` 마다 보낸다(릴레이/프록시의 무진행 타임아웃 60초보다 짧게).
    - 동시 연결 수를 `SSE_MAX_CLIENTS` 로 제한한다(로컬 앱 보호).
    - 감시 이벤트에는 `id:`(시퀀스)를 붙이고, 재연결 시 `Last-Event-ID` 로 이어받는다
      (끊겼다 붙어도 같은 이벤트가 두 번 오지 않고, 그 사이 이벤트도 유실되지 않는다).
    """
    _require_scope(request, "view")
    global _sse_clients
    if _sse_clients >= SSE_MAX_CLIENTS:
        raise HTTPException(status_code=503, detail="이벤트 스트림 연결이 너무 많습니다.")

    resume_seq = _sse_resume_seq(request)

    async def stream():
        global _sse_clients
        _sse_clients += 1
        last_dashboard = ""
        last_seq = resume_seq
        last_sent = time.time()
        try:
            yield b": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                sent = False
                try:
                    dashboard, digest = await asyncio.to_thread(_dashboard_snapshot)
                except Exception:
                    dashboard, digest = None, None
                if dashboard is not None:
                    if digest != last_dashboard:
                        last_dashboard = digest
                        yield _sse_message("dashboard", dashboard)
                        sent = True
                for event in browser_watcher.events_since(last_seq):
                    last_seq = max(last_seq, int(event.get("seq") or 0))
                    yield _sse_message("watcher", event, event_id=last_seq)
                    sent = True
                if sent:
                    last_sent = time.time()
                elif time.time() - last_sent >= SSE_HEARTBEAT_SECONDS:
                    yield b": ping\n\n"
                    last_sent = time.time()
                await asyncio.sleep(SSE_INTERVAL_SECONDS)
        finally:
            _sse_clients -= 1

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.get("/api/sources/{source_id}/kde")
def source_kde(source_id: int) -> dict:
    session = _session()
    try:
        source = session.get(models.Source, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        entries = kde.parse_history(source.upload_time_history)
        prediction = scheduler.source_prediction(source, datetime.now())
        return {
            "source_id": source.id,
            "name": source.name,
            "cyc_option": source.cyc_option or 0,
            "learned_upload_cycle": int(source.learned_upload_cycle or 0),
            "history_count": len(entries),
            "days": list(kde.GRID_DAY_NAMES),
            "grid": kde.density_grid(entries),
            "prediction": prediction,
        }
    finally:
        session.close()


@app.get("/api/scheduler/status")
def scheduler_status(limit: int = 20) -> dict:
    session = _session()
    try:
        rows = (
            session.execute(select(models.Source).where(models.Source.cyc_option.in_((1, 2))))
            .scalars()
            .all()
        )
        now = datetime.now()
        upcoming = []
        for source in rows:
            interval = scheduler.source_interval_minutes(source, now)
            if interval is None:
                continue
            last = (
                models._naive(source.last_attempt_at)
                or models._naive(source.recent_run_at)
                or models._naive(source.created_at)
            )
            elapsed = (now - last).total_seconds() if last else interval * 60.0
            remaining = max(0.0, interval * 60.0 - elapsed)
            prediction = (
                scheduler.source_prediction(source, now)
                if (source.cyc_option or 0) == 2
                else None
            )
            upcoming.append({
                "id": source.id,
                "name": source.name,
                "site": source.site or "",
                "cyc_option": source.cyc_option or 0,
                "due_in": int(round(remaining)),
                "interval": int(round(interval)),
                "label": prediction["label"] if prediction else None,
                "running": source.id in _active,
                "queued": source.id in _running and source.id not in _active,
            })
        upcoming.sort(key=lambda item: item["due_in"])
        return {
            "enabled": bool(SETTINGS.get("schedulerEnabled", True)),
            "maxConcurrency": int(SETTINGS.get("maxConcurrency") or 3),
            "siteConcurrency": _normalize_site_concurrency(SETTINGS.get("siteConcurrency")),
            "running": len(_active),
            "running_ids": sorted(_active),
            "queued_ids": sorted(_running - _active),
            "deferred": _deferred_rows(),
            "siteRunning": dict(sorted(_site_active.items())),
            "audit": _audit_status(),
            "upcoming": upcoming[: max(1, int(limit))],
        }
    finally:
        session.close()


@app.get("/api/agent/audit")
def agent_audit(
    source_id: int | None = None,
    state: str | None = None,
    limit: int = 200,
) -> dict:
    """감사 현황(에이전트·UI 공용).

    - ``counts``: 상태별 건수(ignored 제외)
    - ``sources``: 소스별 suspect/gone 요약
    - ``items``: 최근 판정 항목(``source_id``/``state`` 필터)
    - ``budgets``: 프로파일에 지금 남은 감사 예산(요청 수)
    """
    payload = post_audit.snapshot(source_id=source_id, state=state, limit=limit)
    payload["runner"] = _audit_status()
    payload["running"] = sorted(_AUDIT_RUNNING)
    return payload


@app.post("/api/sources/{source_id}/audit")
async def run_source_audit(source_id: int) -> dict:
    """소스 1개를 지금 감사한다(수동). 예산·프로파일 가용성은 그대로 적용된다."""
    if source_id in _AUDIT_RUNNING:
        return {"ok": True, "started": False, "reason": "already_running"}
    result = await post_audit.run_source(source_id, trigger="manual")
    return {"ok": True, "result": result}


@app.post("/api/audit/missing/{missing_id}/ignore")
def ignore_missing(missing_id: int) -> dict:
    """원격 소실 항목을 무시 상태로 둔다(알림·집계에서 제외)."""
    session = _session()
    try:
        row = session.get(models.PostMissing, int(missing_id))
        if row is None:
            raise HTTPException(status_code=404, detail="항목을 찾을 수 없습니다")
        row.state = post_audit.STATE_IGNORED
        row.last_checked_at = datetime.now()
        session.commit()
        return {"ok": True, "id": row.id, "state": row.state}
    finally:
        session.close()


@app.post("/api/scheduler/toggle")
def scheduler_toggle(payload: SchedulerTogglePayload | None = None) -> dict:
    payload = payload or SchedulerTogglePayload()
    current = bool(SETTINGS.get("schedulerEnabled", True))
    enabled = current if payload.enabled is None else bool(payload.enabled)
    SETTINGS["schedulerEnabled"] = enabled
    models.update_app_settings({"schedulerEnabled": enabled})
    error_logger.log(
        "INFO",
        "scheduler",
        "스케줄러 " + ("활성화" if enabled else "비활성화"),
        scope="system",
    )
    return {"ok": True, "enabled": enabled}


@app.get("/api/dashboard/live")
async def dashboard_live() -> dict:
    """홈 대시보드 종합 라이브 데이터(폴링용)."""
    return await asyncio.to_thread(_build_dashboard)


def _fmt_duration_ms(duration_ms) -> str:
    """실행 소요 시간(ms)을 홈 피드용 읽기 쉬운 한국어 문자열로 변환한다."""
    ms = int(duration_ms or 0)
    if ms <= 0:
        return ""
    seconds = ms / 1000.0
    if seconds < 10.0:
        rounded = round(seconds, 1)
        return ("%g초" % rounded) if rounded > 0 else ""
    total_sec = int(round(seconds))
    if total_sec < 60:
        return "%d초" % total_sec
    if total_sec < 3600:
        mins, rem = divmod(total_sec, 60)
        return ("%d분 %d초" % (mins, rem)) if rem else ("%d분" % mins)
    hours, rem_mins = divmod(total_sec // 60, 60)
    return ("%d시간 %d분" % (hours, rem_mins)) if rem_mins else ("%d시간" % hours)


def _run_feed_text(row: dict) -> str:
    status = row.get("status")
    if status == models.RUN_STATUS_OK:
        duration = _fmt_duration_ms(row.get("duration_ms"))
        parts = ["신규 %d개" % int(row.get("new_files") or 0)]
        if row.get("attempts") and int(row["attempts"]) > 1:
            parts.append("시도 %d" % int(row["attempts"]))
        if duration:
            parts.append(duration)
        return " · ".join(parts)
    return str(row.get("reason") or "")


# 감사 행은 게시물 상태를 보여 주지 않고, 해당 소스의 생애주기 상태만 표시한다.
_SOURCE_FEED = {
    models.SOURCE_STATUS_ACTIVE: ("정상", "ok"),
    models.SOURCE_STATUS_ENDED: ("휴면", "warn"),
    models.SOURCE_STATUS_DELETED: ("소실", "danger"),
}


def _source_feed_item(source, at, *, text="", new_files=0, site=None):
    status = models.source_status_value(source.status)
    kind, tone = _SOURCE_FEED.get(status, (status, ""))
    return {
        "at": at,
        "kind": kind,
        "tone": tone,
        "source_id": source.id,
        "source": source.name or source.key or "",
        "site": source.site or site or "",
        "status": status,
        "new_files": int(new_files or 0),
        "text": text,
    }


# 홈 피드는 최근 확인분만 싣는다. 소스 하나가 피드를 독점하지 않도록 소스당 한 줄만 둔다.
MISSING_FEED_DAYS = 7
MISSING_FEED_LIMIT = 6


@app.get("/api/home/activity")
def home_activity(limit: int = 30) -> dict:
    """홈 타임라인 피드 — 소스 상태와 수집 실행을 한 줄기로 합친다.

    ``gdl_error_logs`` 를 쓰지 않는 이유: SUCCESS 는 fingerprint 병합이라 소스당 1행만
    남고 ``last_at`` 만 갱신된다. 실행 단위 시계열은 ``run_history`` 에만 있다.

    모든 행의 배지는 소스의 생애주기 상태(정상·휴면·소실)다. 수집 실행 행은
    ``run_status`` 와 보조 텍스트로 실행 결과를 남기고, 과거 재조회 감사의 게시물
    상태는 표시하지 않는다. 소스가 삭제돼 상태가 없는 옛 실행 행은 홈 피드에서 제외한다.
    """
    limit = max(1, min(int(limit), 200))
    session = _session()
    try:
        items = []
        runs = models.list_runs(session, limit=limit)
        source_ids = [
            row.get("source_id") for row in runs if row.get("source_id") is not None
        ]
        sources = {}
        if source_ids:
            sources = {
                source.id: source
                for source in session.execute(
                    select(models.Source).where(models.Source.id.in_(source_ids))
                ).scalars().all()
            }
        for row in runs:
            source = sources.get(row.get("source_id"))
            if source is None:
                continue
            item = _source_feed_item(
                source,
                row.get("finished_at"),
                text=_run_feed_text(row),
                new_files=row.get("new_files"),
                site=row.get("site"),
            )
            item["run_status"] = row.get("status")
            items.append(item)
        missing = (
            session.execute(
                select(models.PostMissing)
                .where(models.PostMissing.state.in_(("suspect", "gone")))
                .where(models.PostMissing.source_id.is_not(None))
                .where(
                    models.PostMissing.last_checked_at
                    >= datetime.now() - timedelta(days=MISSING_FEED_DAYS)
                )
                .order_by(models.PostMissing.last_checked_at.desc())
                .limit(60)
            )
            .scalars()
            .all()
        )
        seen_sources = set()
        for row in missing:
            if row.source_id in seen_sources:
                continue
            source = session.get(models.Source, row.source_id)
            if source is None:
                continue
            seen_sources.add(row.source_id)
            items.append(
                _source_feed_item(
                    source,
                    models._iso(row.last_checked_at),
                    site=row.site,
                )
            )
            if len(seen_sources) >= MISSING_FEED_LIMIT:
                break
        stopped = (
            session.execute(
                select(models.Source)
                .where(models.Source.status.in_(models.SOURCE_STOPPED_STATUSES))
                .where(
                    (models.Source.status_source == models.STATUS_SOURCE_AUTO)
                    | (
                        models.Source.status_reason.startswith(
                            models.SOURCE_AUTO_STATUS_PREFIX
                        )
                    )
                )
                .order_by(models.Source.status_changed_at.desc().nullslast())
                .limit(5)
            )
            .scalars()
            .all()
        )
        for row in stopped:
            reason = str(row.status_reason or "")[len(models.SOURCE_AUTO_STATUS_PREFIX):]
            items.append(
                _source_feed_item(
                    row,
                    models._iso(row.status_changed_at),
                    text=reason,
                )
            )
    finally:
        session.close()
    items.sort(key=lambda item: item.get("at") or "", reverse=True)
    return {
        "items": items[:limit],
        "total": len(items),
        "generated_at": datetime.now().isoformat(),
    }


@app.get("/api/home/recent")
def home_recent(limit: int = 12, sort: str = "posted", offset: int = 0) -> dict:
    """최근 수집 타일.

    - ``sort=posted`` (기본): 게시일 최신순
    - ``sort=collected``: 방금 내려받은 순(``collected_at``)
    - ``offset``: 건너뛸 행 수. 위젯이 화살표로 이전 페이지를 볼 때 쓴다.

    ``post_index.indexed_at`` 이 아니라 게시일/수집시각을 쓴다. 전체 재색인은 수천 행을
    같은 분에 찍기 때문에 색인 시각으로는 "최근 수집"을 판별할 수 없다. 수집 시각을 아직
    모르는 행(구 색인)은 게시일로 뒤에 붙여, 정렬을 바꿔도 목록이 비지 않게 한다.

    ``total`` 은 같은 조건의 전체 건수다. 프론트가 페이지 수를 계산해 마지막 페이지에서
    "다음"을 잠근다. 세는 조건이 목록 조건과 같아야 페이지 수와 실제 페이지가 어긋나지 않는다.

    ``source_id`` 가 NULL 인 고아 색인 행은 뺀다. 썸네일은 소스 폴더를 알아야 파일을 찾는데
    (``post_thumbnail``), 그런 행은 항상 404 라 타일 자리만 차지하고 페이지를 넘길 때마다
    빈 칸을 메우려 재요청하게 만든다.
    """
    limit = max(1, min(int(limit), 60))
    offset = max(0, int(offset))
    mode = "collected" if str(sort or "").strip().lower() == "collected" else "posted"
    session = _session()

    def _visible(query):
        return (
            query.where(models.PostIndex.posted_at.is_not(None))
            .where(models.PostIndex.media_rel.is_not(None))
            .where(models.PostIndex.source_id.is_not(None))
        )

    try:
        query = _visible(select(models.PostIndex))
        if mode == "collected":
            query = query.order_by(
                models.PostIndex.collected_at.desc().nullslast(),
                models.PostIndex.posted_at.desc(),
                models.PostIndex.id.desc(),
            )
        else:
            query = query.order_by(
                models.PostIndex.posted_at.desc(), models.PostIndex.id.desc()
            )
        rows = session.execute(query.offset(offset).limit(limit)).scalars().all()
        items = [
            {
                "id": row.id,
                "source_id": row.source_id,
                "site": row.site or "",
                "uploader": row.uploader_name or row.uploader_key or "",
                "posted_at": models._iso(row.posted_at),
                "collected_at": models._iso(row.collected_at),
                "media_count": int(row.media_count or 0),
                "post_url": row.post_url,
                "thumbnail": "/api/posts/%d/thumbnail" % row.id,
            }
            for row in rows[:limit]
        ]
        total = session.execute(
            _visible(select(func.count()).select_from(models.PostIndex))
        ).scalar_one()
    finally:
        session.close()
    return {
        "items": items,
        "sort": mode,
        "offset": offset,
        "total": int(total or 0),
        "generated_at": datetime.now().isoformat(),
    }


def _build_dashboard() -> dict:
    session = _session()
    try:
        agg = models.dashboard_stats(session, days=30)
        # 큐·순번 표시에 필요한 건 이름과 사이트뿐이다. 전체 source_to_dict 는 폴더 컨텍스트와
        # KDE 예측까지 계산해 220소스에서 400ms 가 넘고, 이 함수는 SSE 틱마다 돈다.
        brief = models.source_brief_map(session)
        # 시계 게이지의 기준선: 실행 중인 소스의 평소 소요(초)만 있으면 된다.
        typical = {
            sid: models.recent_run_seconds(session, sid) for sid in sorted(_running)
        }
        stopped_rows = session.execute(
            select(models.Source.status, models.Source.confirmed_at).where(
                models.Source.status.in_(models.SOURCE_STOPPED_STATUSES)
            )
        ).all()
    finally:
        session.close()

    stopped_summary = {"unconfirmed": 0, "confirmed": 0, "ended": 0, "deleted": 0}
    for st, conf in stopped_rows:
        if conf is not None:
            stopped_summary["confirmed"] += 1
        else:
            stopped_summary["unconfirmed"] += 1
            if st == models.SOURCE_STATUS_ENDED:
                stopped_summary["ended"] += 1
            elif st == models.SOURCE_STATUS_DELETED:
                stopped_summary["deleted"] += 1

    running_ids = sorted(_running)
    active_set = set(_active)

    # 작업 큐: 실행 중(세마포어 보유) + 대기(_running 이지만 아직 시작 전)
    queue = []
    for sid in running_ids:
        is_running = sid in active_set
        token = _cancel_tokens.get(sid)
        meta = brief.get(sid) or {}
        item = {
            "id": sid,
            "name": meta.get("name") or ("소스 #%d" % sid),
            "site": meta.get("site") or "",
            "state": "running" if is_running else "queued",
            "stopping": bool(token is not None and token.cancelled),
        }
        item.update(_queue_progress(sid, is_running, typical.get(sid)))
        queue.append(item)

    # 다음 순번: 서버 스케줄러 upcoming 재사용
    sched = scheduler_status()
    upcoming = sched.get("upcoming") or []
    for item in upcoming:
        item["state"] = "running" if item["id"] in active_set else "queued"

    return {
        "scheduler": {
            "enabled": bool(sched.get("enabled")),
            "running": sched.get("running", 0),
            "maxConcurrency": sched.get("maxConcurrency", 0),
            # 사이트별 슬롯은 홈 "지금" 패널의 게이지가 쓴다.
            "siteConcurrency": sched.get("siteConcurrency") or {},
            "siteRunning": sched.get("siteRunning") or {},
        },
        "watcher": browser_watcher.status(),
        "queue": queue,
        "deferred": [
            {
                "id": row["id"],
                "name": (brief.get(row["id"]) or {}).get("name")
                or ("소스 #%d" % row["id"]),
                "site": (brief.get(row["id"]) or {}).get("site") or "",
                "state": "deferred",
                "wait_seconds": row["wait_seconds"],
                "resume_at": row["resume_at"],
                "stopping": False,
            }
            for row in _deferred_rows()
        ],
        "next": upcoming[:10],
        "active_sources": agg.get("active_sources", 0),
        "manual_sources": agg.get("manual_sources", 0),
        "total_sources": agg.get("total_sources", 0),
        "cycle_counts": agg.get("cycle_counts", {}),
        "site_counts": agg.get("site_counts", []),
        "running_sources": len(active_set),
        "unresolved_errors": agg.get("unresolved_errors", 0),
        "stopped_sources": stopped_summary,
        "trend": agg.get("trend", {"daily": [], "monthly": []}),
        "profiles": agg.get("profiles", []),
        "recent_alerts": agg.get("recent_alerts", []),
        "trend_source": (agg.get("trend") or {}).get("source"),
        "generated_at": datetime.now().isoformat(),
    }


@app.get("/api/sources/{source_id}")
def get_source(source_id: int) -> dict:
    session = _session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        return source
    finally:
        session.close()


@app.post("/api/sources/bulk/preview")
def preview_bulk_sources(payload: BulkPreviewPayload) -> dict:
    session = _session()
    try:
        return bulk_listing.preview_bulk_sources(
            session,
            text=payload.text,
            bookmarks_html=payload.bookmarks_html,
            bundle=payload.bundle,
        )
    finally:
        session.close()


@app.post("/api/sources/bulk", status_code=201)
async def create_bulk_sources(payload: BulkCreatePayload, request: Request) -> dict:
    _require_scope(request, "control")
    session = _session()
    try:
        result = bulk_listing.commit_bulk_sources(
            session,
            payload.items,
            folder_id=payload.folder_id,
            tag_list=payload.tag_list,
        )
    finally:
        session.close()
    created = result["created"]
    queued = 0
    if payload.queue_now and created:
        _start_collection([s["id"] for s in created])
        queued = len(created)
    result["queued"] = queued
    return result


@app.get("/api/lists/export")
def export_list_bundle(folder_id: int | None = Query(default=None)):
    session = _session()
    try:
        try:
            bundle = list_bundle.export_listing_bundle(session, folder_id=folder_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return JSONResponse(
            content=bundle,
            headers={
                "Content-Disposition": 'attachment; filename="lafhvst-list-v1.json"'
            },
        )
    finally:
        session.close()


@app.post("/api/lists/import", status_code=201)
async def import_list_bundle(payload: ListImportPayload, request: Request) -> dict:
    _require_scope(request, "control")
    session = _session()
    try:
        try:
            result = list_bundle.import_listing_bundle(
                session,
                payload.bundle,
                parent_folder_id=payload.parent_folder_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    finally:
        session.close()
    created = result["created"]
    queued = 0
    if payload.queue_now and created:
        _start_collection([s["id"] for s in created])
        queued = len(created)
    result["queued"] = queued
    return result


@app.post("/api/sources", status_code=201)
def create_source(payload: SourcePayload) -> dict:
    session = _session()
    try:
        data = payload.model_dump(exclude_unset=True)
        on_duplicate = data.pop("on_duplicate", "allow")
        existing = models.find_duplicate_source(
            session,
            site=data.get("site"),
            key=data.get("key"),
            url=data.get("url"),
        )
        if existing is not None:
            dup_info = {
                "id": existing["id"],
                "site": existing.get("site") or "",
                "name": existing.get("name") or existing.get("url") or "",
            }
            if on_duplicate == "error":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": "이미 등록된 소스입니다: %s - %s"
                        % (dup_info["site"], dup_info["name"]),
                        "duplicate_of": dup_info,
                    },
                )
            if on_duplicate == "return_existing":
                existing["duplicate"] = True
                return existing
        else:
            dup_info = None
        source = models.create_source(session, data)
        _normalize_twitter_source_id(session, source["id"])
        created = models.source_to_dict(session, session.get(models.Source, source["id"]))
        if dup_info is not None:
            created["duplicate_warning"] = dup_info
        return created
    finally:
        session.close()


@app.put("/api/sources/{source_id}")
def update_source(source_id: int, payload: SourcePayload, request: Request) -> dict:
    _require_scope(request, "control")
    _require_no_remote_alt_path_change(request, payload.config)
    session = _session()
    try:
        source = models.update_source(
            session, source_id, payload.model_dump(exclude_unset=True)
        )
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        _normalize_twitter_source_id(session, source_id)
        return models.source_to_dict(session, session.get(models.Source, source_id))
    finally:
        session.close()


@app.post("/api/sources/{source_id}/refresh-twitter")
def refresh_twitter_source(source_id: int) -> dict:
    """하이퍼링크에서 핸들을 갱신할 때 호출된다(디스크 메타데이터만, 요청 0건).

    브라우저가 이 응답을 기다렸다가 탭을 열기 때문에 여기서 X 를 조회하지 않는다.
    24h 주기 확인은 수집 직후(`_refresh_twitter_identity`)에만 일어난다.
    연속 실패로 자동 중지된 소스는 이 클릭으로 중지가 풀린다(사용자가 직접
    확인하겠다는 뜻이므로). 조회는 여전히 하지 않는다 — 다음 수집 주기부터 다시 센다.
    """
    session = _session()
    try:
        source = session.get(models.Source, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        if (source.site or "").lower() not in ("twitter", "x"):
            raise HTTPException(status_code=400, detail="twitter source only")
        plan = models.refresh_twitter_source_identity(source_id, None, force=True)
        if plan.get("resumed"):
            error_logger.log(
                "INFO",
                "run",
                "핸들 자동 확인을 다시 켰습니다(연속 실패 이력 초기화).",
                source_id=source_id,
                scope="source",
            )
        session.expire_all()
        source = session.get(models.Source, source_id)
        data = models.source_to_dict(session, source)
        return {"ok": True, "url": data["url"], "key": data["key"]}
    finally:
        session.close()


@app.delete("/api/sources/{source_id}")
def delete_source(source_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        backup = _backup_delete("source", [trash.snapshot_source(session, source_id)])
        result = {"deleted": models.delete_source(session, source_id)}
        if backup:
            result["trash_id"] = backup["id"]
        return result
    finally:
        session.close()


class AltSyncPayload(BaseModel):
    kind: str = "both"


class MetadataMigratePayload(BaseModel):
    item_type: str | None = None
    item_id: int | None = None
    all: bool = False
    yaml: bool | None = None
    dry_run: bool = False
    include_alt: bool = True


def _alt_base_dir(kind, item):
    """아이템(소스/폴더 dict)의 대체경로 기준(원본) 디렉터리."""
    if item.get("type") == "source":
        return item.get("download_directory") or item.get("save_path")
    return item.get("save_path")


def _alt_root_dir(kind) -> str:
    """대체경로 종류별 전역 루트(설정값). 비어 있으면 파생 기본값을 쓴다."""
    key = "altRootDir" if kind == "alt" else "cmbRootDir"
    return str(SETTINGS.get(key) or "").strip()


def _cmb_hidden_rels(kind, base, source_id, context) -> set:
    """cmb 에 내보내지 않을 파일 — 원격에서 사라진 게시물의 격리본.

    ``[RESCUED]`` 격리는 하드링크라 원본 폴더에 파일이 그대로 남는다. 그래서 평탄화
    뷰인 cmb 에는 격리한 게시물이 계속 보인다. 감사가 ``gone`` 으로 올린 파일만 빼고,
    alt 는 원본 구조의 반영본이므로 그대로 둔다.
    """
    if kind != "cmb" or not base or source_id is None:
        return set()
    save_path, root_path = context or ("", "")
    return post_audit.hidden_rels(base, source_id, save_path, root_path)


def _alt_shared_targets(kind) -> set[str]:
    """여러 아이템이 함께 쓰는 대체경로 대상 폴더.

    상대 경로(``dup``)나 이름이 같은 ``default``, 같은 폴더로 받는 두 소스는 대상이
    겹친다. prune 은 "원본에 없는 파일"을 지우므로 그런 폴더에서 돌리면 다른 아이템이
    넣은 파일까지 사라진다. 미리 모아 두고 prune 이 건너뛰게 한다.
    """
    root = _alt_root_dir(kind)
    counts: dict[str, int] = {}
    session = _session()
    try:
        items = [("source", item) for item in models.list_all_sources(session)]
        for row in models.all_folders_flat(session):
            folder = models.get_folder(session, row["id"])
            if folder is not None:
                items.append(("folder", folder))
        for item_type, item in items:
            base = _alt_base_dir(item_type, item)
            if not base:
                continue
            for path in alt_paths.resolve_targets(
                item.get("config") or {}, base, kind, root
            ):
                norm = os.path.normpath(path)
                counts[norm] = counts.get(norm, 0) + 1
    finally:
        session.close()
    return {path for path, count in counts.items() if count > 1}


def _alt_status_for(item_type, item_id) -> dict:
    session = _session()
    try:
        item = models.get_source(session, item_id) if item_type == "source" else models.get_folder(session, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        config = item.get("config") or {}
        base = _alt_base_dir(item_type, item)
        return {
            "item_id": item_id,
            "item_type": item_type,
            "base_dir": base,
            "alt_root_dir": _alt_root_dir("alt"),
            "cmb_root_dir": _alt_root_dir("cmb"),
            "alt_targets": alt_paths.resolve_targets(
                config, base or "", "alt", _alt_root_dir("alt")
            ),
            "cmb_targets": alt_paths.resolve_targets(
                config, base or "", "cmb", _alt_root_dir("cmb")
            ),
            "mode": config.get("alt_mode", "hardlink"),
            "schedule": config.get("alt_schedule", "manual"),
            "interval_hours": config.get("alt_interval_hours"),
            "last_sync_at": config.get("alt_last_sync_at"),
        }
    finally:
        session.close()


@app.get("/api/sources/{source_id}/alt-status")
def alt_status_source(source_id: int) -> dict:
    return _alt_status_for("source", source_id)


@app.get("/api/folders/{folder_id}/alt-status")
def alt_status_folder(folder_id: int) -> dict:
    return _alt_status_for("folder", folder_id)


def _run_alt_sync(item_type, item_id, kind, force) -> dict:
    # 대체경로 동기화는 파일 전체를 훑는 I/O 작업이다. 세션(=커넥션)을 쥔 채 돌리면
    # 수 분간 풀을 점유하므로, 필요한 값만 읽고 닫은 뒤 동기화한다.
    session = get_session()
    try:
        item = models.get_source(session, item_id) if item_type == "source" else models.get_folder(session, item_id)
        if item is None:
            return {"ok": False, "error": "item not found"}
        config = item.get("config") or {}
        base = _alt_base_dir(item_type, item)
        context = (item.get("save_path") or "", item.get("root_name") or "")
    finally:
        session.close()

    kinds = ["alt", "cmb"] if kind == "both" else [kind]
    results = []
    for k in kinds:
        hidden = _cmb_hidden_rels(
            k, base, item_id if item_type == "source" else None, context
        )
        report = alt_paths.sync(
            base, config, k, force=force, root_dir=_alt_root_dir(k), skip_rels=hidden
        )
        results.append(report)
        for err in report.get("errors", [])[:5]:
            error_logger.log(
                "ERROR", "alt",
                "대체경로 동기화 오류(%s): %s" % (k, err),
                source_id=item_id if item_type == "source" else None,
                scope=item_type,
            )
    # last sync timestamp 갱신
    new_config = dict(config)
    new_config["alt_last_sync_at"] = models._now().isoformat()
    updater = models.update_source if item_type == "source" else models.update_folder
    session = get_session()
    try:
        updater(session, item_id, {"config": new_config})
    finally:
        session.close()
    return {"ok": True, "item_type": item_type, "reports": results}


@app.post("/api/sources/{source_id}/alt-sync")
async def alt_sync_source(
    source_id: int, request: Request, payload: AltSyncPayload | None = None
) -> dict:
    _require_scope(request, "manage")
    kind = (payload.kind if payload else "both") or "both"
    result = await asyncio.to_thread(_run_alt_sync, "source", source_id, kind, True)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error", "failed"))
    return result


@app.post("/api/folders/{folder_id}/alt-sync")
async def alt_sync_folder(
    folder_id: int, request: Request, payload: AltSyncPayload | None = None
) -> dict:
    _require_scope(request, "manage")
    kind = (payload.kind if payload else "both") or "both"
    result = await asyncio.to_thread(_run_alt_sync, "folder", folder_id, kind, True)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error", "failed"))
    return result


@app.post("/api/sources/{source_id}/alt-prune")
async def alt_prune_source(
    source_id: int, request: Request, payload: AltSyncPayload | None = None
) -> dict:
    _require_scope(request, "manage")
    kind = (payload.kind if payload else "both") or "both"
    session = _session()
    try:
        item = models.get_source(session, source_id)
        if item is None:
            raise HTTPException(status_code=404, detail="source not found")
        config = item.get("config") or {}
        base = item.get("download_directory") or item.get("save_path")
        context = (item.get("save_path") or "", item.get("root_name") or "")
    finally:
        session.close()
    kinds = ["alt", "cmb"] if kind == "both" else [kind]
    reports = []
    for k in kinds:
        hidden = _cmb_hidden_rels(k, base, source_id, context)
        # 다른 아이템과 겹치는 폴더는 그 아이템 파일을 지우지 않도록 건너뛴다.
        shared = await asyncio.to_thread(_alt_shared_targets, k)
        reports.append(
            await asyncio.to_thread(
                alt_paths.prune,
                base,
                config,
                k,
                root_dir=_alt_root_dir(k),
                skip_targets=shared,
                skip_rels=hidden,
            )
        )
    return {"ok": True, "reports": reports}


def _metadata_targets(item_type, item, include_alt=True) -> list[str]:
    """아이템의 메타데이터 정리 대상 디렉터리(원본 base + 옵션 alt/cmb)."""
    config = item.get("config") or {}
    base = _alt_base_dir(item_type, item)
    targets: list[str] = []
    if base:
        targets.append(base)
        if include_alt:
            targets.extend(
                alt_paths.resolve_targets(config, base, "alt", _alt_root_dir("alt"))
            )
            targets.extend(
                alt_paths.resolve_targets(config, base, "cmb", _alt_root_dir("cmb"))
            )
    seen = set()
    out = []
    for path in targets:
        norm = os.path.normpath(path)
        if norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
    return out


def _metadata_status_for(item_type, item_id) -> dict:
    session = _session()
    try:
        item = (
            models.get_source(session, item_id)
            if item_type == "source"
            else models.get_folder(session, item_id)
        )
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
    finally:
        session.close()
    defaults = models.item_gdl_defaults()
    yaml_default = bool(
        (item.get("effective_config") or {}).get(
            "metadata_yaml", defaults.get("metadata_yaml")
        )
    )
    targets = _metadata_targets(item_type, item, True)
    reports = [metadata.scan_directory(path) for path in targets]
    return {
        "ok": True,
        "item_type": item_type,
        "item_id": item_id,
        "yaml_default": yaml_default,
        "targets": targets,
        "total": {"json": sum(rep["json"] for rep in reports)},
        "reports": reports,
    }


def _run_metadata_migrate(item_type, item_id, yaml, dry_run, include_alt) -> dict:
    session = get_session()
    try:
        item = (
            models.get_source(session, item_id)
            if item_type == "source"
            else models.get_folder(session, item_id)
        )
        if item is None:
            return {"ok": False, "error": "item not found"}
        targets = _metadata_targets(item_type, item, include_alt)
    finally:
        session.close()
    reports = []
    total = {"moved": 0, "converted": 0, "stray_before": 0}
    for directory in targets:
        if dry_run:
            scan = metadata.scan_directory(directory)
            reports.append({
                "directory": directory,
                "stray_before": scan["json"],
                "moved": 0,
                "converted": 0,
                "dry_run": True,
            })
            total["stray_before"] += scan["json"]
            continue
        report = metadata.migrate_directory(directory, yaml=bool(yaml))
        reports.append(report)
        total["moved"] += report.get("moved", 0)
        total["converted"] += report.get("converted", 0)
        total["stray_before"] += report.get("stray_before", 0)
    if not dry_run and (total["moved"] or total["converted"]):
        error_logger.log(
            "INFO",
            "metadata",
            "메타데이터 정리 · 이동 %s · YAML %s" % (total["moved"], total["converted"]),
            source_id=item_id if item_type == "source" else None,
            scope=item_type,
        )
    return {
        "ok": True,
        "item_type": item_type,
        "item_id": item_id,
        "dry_run": dry_run,
        "yaml": bool(yaml),
        "targets": targets,
        "total": total,
        "reports": reports,
    }


def _run_metadata_migrate_all(yaml, dry_run, include_alt) -> dict:
    session = get_session()
    try:
        sources = models.list_all_sources(session)
        folder_rows = models.all_folders_flat(session)
        folders = [
            folder
            for folder in (models.get_folder(session, row["id"]) for row in folder_rows)
            if folder
        ]
    finally:
        session.close()
    items = [("source", row) for row in sources] + [("folder", row) for row in folders]
    seen = set()
    reports = []
    total = {"moved": 0, "converted": 0, "stray_before": 0}
    for item_type, item in items:
        for directory in _metadata_targets(item_type, item, include_alt):
            if directory in seen:
                continue
            seen.add(directory)
            if dry_run:
                scan = metadata.scan_directory(directory)
                reports.append({
                    "directory": directory,
                    "item_type": item_type,
                    "item_id": item.get("id"),
                    "stray_before": scan["json"],
                    "moved": 0,
                    "converted": 0,
                    "dry_run": True,
                })
                total["stray_before"] += scan["json"]
                continue
            report = metadata.migrate_directory(directory, yaml=bool(yaml))
            report["item_type"] = item_type
            report["item_id"] = item.get("id")
            reports.append(report)
            total["moved"] += report.get("moved", 0)
            total["converted"] += report.get("converted", 0)
            total["stray_before"] += report.get("stray_before", 0)
    if not dry_run and (total["moved"] or total["converted"]):
        error_logger.log(
            "INFO",
            "metadata",
            "메타데이터 일괄 정리 · 이동 %s · YAML %s" % (total["moved"], total["converted"]),
            scope="system",
        )
    return {
        "ok": True,
        "all": True,
        "dry_run": dry_run,
        "yaml": bool(yaml),
        "target_count": len(seen),
        "total": total,
        "reports": reports,
    }


def _resolve_migrate_yaml(payload: MetadataMigratePayload) -> bool:
    if payload.yaml is not None:
        return bool(payload.yaml)
    return bool(models.item_gdl_defaults().get("metadata_yaml"))


@app.get("/api/sources/{source_id}/metadata-status")
def metadata_status_source(source_id: int) -> dict:
    return _metadata_status_for("source", source_id)


@app.get("/api/folders/{folder_id}/metadata-status")
def metadata_status_folder(folder_id: int) -> dict:
    return _metadata_status_for("folder", folder_id)


@app.post("/api/sources/{source_id}/metadata-migrate")
async def metadata_migrate_source(
    source_id: int, payload: MetadataMigratePayload | None = None
) -> dict:
    payload = payload or MetadataMigratePayload()
    yaml = _resolve_migrate_yaml(payload)
    result = await asyncio.to_thread(
        _run_metadata_migrate, "source", source_id, yaml, payload.dry_run, payload.include_alt
    )
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error", "failed"))
    return result


@app.post("/api/folders/{folder_id}/metadata-migrate")
async def metadata_migrate_folder(
    folder_id: int, payload: MetadataMigratePayload | None = None
) -> dict:
    payload = payload or MetadataMigratePayload()
    yaml = _resolve_migrate_yaml(payload)
    result = await asyncio.to_thread(
        _run_metadata_migrate, "folder", folder_id, yaml, payload.dry_run, payload.include_alt
    )
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("error", "failed"))
    return result


@app.post("/api/metadata/migrate")
async def metadata_migrate_all(payload: MetadataMigratePayload | None = None) -> dict:
    payload = payload or MetadataMigratePayload()
    yaml = _resolve_migrate_yaml(payload)
    return await asyncio.to_thread(
        _run_metadata_migrate_all, yaml, payload.dry_run, payload.include_alt
    )


@app.get("/api/sources/{source_id}/logs")
def source_logs(source_id: int, status: str | None = None, limit: int = 20) -> dict:
    session = _session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        return models.list_logs(session, limit=limit, source_id=source_id, status=status)
    finally:
        session.close()


@app.post("/api/sources/{source_id}/relearn")
def relearn_source(source_id: int, replace: bool = Query(default=False)) -> dict:
    session = _session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
    finally:
        session.close()
    result = models.backfill_source_learning(
        source_id, float(SETTINGS.get("kdeClusterMinutes") or 5), replace=replace
    )
    if result is None:
        raise HTTPException(status_code=404, detail="source not found")
    return {"ok": True, **result}


@app.post("/api/folders/{folder_id}/relearn")
def relearn_folder(folder_id: int, replace: bool = Query(default=False)) -> dict:
    session = _session()
    try:
        folder = models.get_folder(session, folder_id)
        if folder is None:
            raise HTTPException(status_code=404, detail="folder not found")
        # gather descendant source ids
        flat = models.all_folders_flat(session)
        subtree = {folder_id}
        changed = True
        while changed:
            changed = False
            for item in flat:
                if item["parent_id"] in subtree and item["id"] not in subtree:
                    subtree.add(item["id"])
                    changed = True
        source_ids = [
            src["id"]
            for src in models.list_all_sources(session)
            if src.get("folder_id") in subtree
        ]
    finally:
        session.close()
    summaries = []
    for sid in source_ids:
        result = models.backfill_source_learning(
            sid, float(SETTINGS.get("kdeClusterMinutes") or 5), replace=replace
        )
        if result:
            summaries.append(result)
    return {
        "ok": True,
        "sources": len(source_ids),
        "scanned": sum(item["scanned"] for item in summaries),
        "added": sum(item["added"] for item in summaries),
    }


@app.post("/api/sources/download")
async def download_source(payload: DownloadRequest) -> dict:
    ids = payload.source_ids or ([payload.source_id] if payload.source_id else [])
    overrides = None
    if payload.full:
        overrides = {"date_mode": "full"}
    elif payload.date_after:
        overrides = {"date_mode": "fixed", "date_fixed": payload.date_after}
    return _start_collection(ids, overrides)


def _is_within(path: str, root: str) -> bool:
    """`path` 가 `root` 안(또는 같음)인지. 드라이브가 다르면 False."""
    try:
        left = os.path.normcase(os.path.abspath(path))
        right = os.path.normcase(os.path.abspath(root))
        return os.path.commonpath([left, right]) == right
    except ValueError:  # 다른 드라이브/잘못된 경로
        return False


def _download_roots() -> list[str]:
    """quick-download 가 써도 되는 루트(라이브러리 루트 + 등록된 폴더 저장 경로)."""
    roots = [utils.compute_base_path("")]
    session = _session()
    try:
        for folder in session.execute(select(models.Folder)).scalars().all():
            try:
                save_path = models.folder_context(session, folder.id).get("save_path")
            except Exception:  # 순환/누락 폴더는 건너뛴다
                continue
            if save_path:
                roots.append(str(save_path))
    finally:
        session.close()
    return roots


def _quick_download_directory(payload: QuickDownloadPayload) -> str:
    if payload.directory:
        candidate = (
            utils.compute_base_path(payload.directory)
            if not os.path.isabs(payload.directory)
            else os.path.normpath(payload.directory)
        )
        # 임의 절대경로 쓰기를 막는다(라이브러리 밖 = 사용자가 만든 폴더가 아닌 위치).
        if not any(_is_within(candidate, root) for root in _download_roots()):
            raise HTTPException(
                status_code=400,
                detail="라이브러리 밖 경로에는 저장할 수 없습니다: " + candidate,
            )
        return candidate
    if payload.folder_id is not None:
        session = _session()
        try:
            folder = models.get_folder(session, payload.folder_id)
        finally:
            session.close()
        if folder and folder.get("save_path"):
            return folder["save_path"]
    return utils.compute_base_path("")


def _quick_download_options(payload: QuickDownloadPayload) -> list[str]:
    options: list[str] = []
    if payload.cookies is False:
        return options
    try:
        site_name, _key = site_url.url_to_site_key(payload.url or "")
        norm = site_url.normalize_site(site_name) or site_name
    except Exception:
        norm = ""
    if not norm:
        return options
    session = get_session()
    try:
        candidates = [
            (profile.context_dir, profile.id)
            for profile in models.site_default_profiles(session, norm)
            if profile.context_dir and profile.id is not None
        ]
    finally:
        session.close()
    for context_dir, profile_id in candidates:
        cookie_path = browser_manager.cookie_file_path(context_dir, profile_id)
        if os.path.isfile(cookie_path):
            options.extend(["--cookies", cookie_path])
            break
    return options


async def _quick_download_dcinside(url: str, directory: str) -> dict:
    """단발 수집(디시). 게시물 URL이면 그 게시물만, 목록·검색·갤로그면 첫 페이지만.

    목록 URL 은 갤러리 전체가 대상이 될 수 있어(날짜 기준 없음) 단발 수집에서는
    1페이지로 끊는다. 갤러리를 계속 모으려면 소스로 등록해야 한다.
    """
    source = {"site": "dcinside", "url": url, "key": None, "name": ""}
    target = dcinside.parse_target(url) or {}
    if target.get("kind") == dcinside.KIND_POST:
        result = await asyncio.to_thread(dcinside.collect_post, source, url, directory)
    else:
        result = await asyncio.to_thread(
            dcinside.collect, source, directory, max_pages=1
        )
    ok = bool(result.get("ok"))
    error_logger.log(
        "SUCCESS" if ok else "ERROR",
        "quick",
        ("단발성 수집 완료 · %s" if ok else "단발성 수집 실패 · %s") % url,
        scope="system",
        context={
            "url": url,
            "directory": directory,
            "errors": result.get("errors"),
            "downloaded": result.get("downloaded"),
        },
    )
    return {
        "ok": ok,
        "url": url,
        "directory": directory,
        "errors": result.get("errors") or [],
        "yaml_count": 0,
        "downloaded": result.get("downloaded", 0),
        "dcinside": {
            key: result.get(key)
            for key in ("kind", "board", "search", "gallog", "gallog_path", "scanned", "new_posts", "downloaded", "note")
            if result.get(key) is not None
        },
    }


@app.post("/api/quick-download")
async def quick_download(payload: QuickDownloadPayload) -> dict:
    """DB에 소스를 등록하지 않고 URL 하나를 즉시 단발 수집한다."""
    url = (payload.url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL을 입력하세요.")
    directory = _quick_download_directory(payload)
    site_name, _key = site_url.url_to_site_key(url)
    if dcinside.is_dcinside(site_name):
        # 디시는 갤러리 목록 순회·원본 첨부 Referer 처리를 앱이 직접 한다.
        return await _quick_download_dcinside(url, directory)
    options = await asyncio.to_thread(_quick_download_options, payload)
    await asyncio.to_thread(utils.ensure_dir, directory)
    try:
        result = await gdl_executor.run_gdl(
            url,
            directory,
            options=options,
            metadata_yaml=bool(models.item_gdl_defaults().get("metadata_yaml")),
        )
    except Exception as exc:  # pragma: no cover - 환경 의존
        error_logger.log("ERROR", "quick", "단발성 수집 실패: " + str(exc), scope="system")
        raise HTTPException(status_code=500, detail=str(exc))
    ok = bool(result.get("ok"))
    error_logger.log(
        "SUCCESS" if ok else "ERROR",
        "quick",
        ("단발성 수집 완료 · %s" if ok else "단발성 수집 실패 · %s") % url,
        scope="system",
        context={
            "url": url,
            "directory": directory,
            "errors": result.get("errors"),
            "yaml_count": result.get("yaml_count"),
        },
    )
    return {
        "ok": ok,
        "url": url,
        "directory": directory,
        "errors": result.get("errors") or [],
        "yaml_count": result.get("yaml_count", 0),
    }


def _open_in_explorer(path: str) -> None:
    """OS 파일 탐색기로 경로를 연다 (파일이면 선택 상태로)."""
    if platform.system() == "Windows":
        if os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        else:
            os.startfile(os.path.normpath(path))  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", "-R", path] if os.path.isfile(path) else ["open", path])
    else:
        target = path if os.path.isdir(path) else os.path.dirname(path)
        subprocess.Popen(["xdg-open", target])


def _resolve_reveal_target(raw_path: str | None) -> str | None:
    """탐색기로 열 대상 경로를 결정 (없으면 상위 폴더로 폴백)."""
    if not raw_path:
        return None
    path = os.path.normpath(raw_path)
    if os.path.exists(path):
        return path
    parent = os.path.dirname(path)
    while parent and parent != os.path.dirname(parent):
        if os.path.isdir(parent):
            return parent
        parent = os.path.dirname(parent)
    return None


def _require_local_client(request: Request) -> None:
    client_host = request.client.host if request.client else None
    if not utils.is_loopback(client_host):
        raise HTTPException(
            status_code=403,
            detail="원격 접속에서는 파일 탐색기를 열 수 있는 권한이 없습니다.",
        )


@app.post("/api/sources/{source_id}/reveal")
def reveal_source(source_id: int, request: Request) -> dict:
    _require_local_only(request)
    directory = _source_directory(source_id)
    if directory is None:
        raise HTTPException(status_code=404, detail="source not found")
    target = _resolve_reveal_target(directory)
    if target is None:
        raise HTTPException(status_code=404, detail="저장 폴더를 찾을 수 없습니다: " + directory)
    try:
        _open_in_explorer(target)
    except Exception as exc:  # pragma: no cover - 환경 의존
        raise HTTPException(status_code=500, detail="탐색기를 열지 못했습니다: " + str(exc))
    return {"ok": True, "path": target}


@app.post("/api/folders/{folder_id}/reveal")
def reveal_folder(folder_id: int, request: Request) -> dict:
    _require_local_only(request)
    session = _session()
    try:
        folder = models.get_folder(session, folder_id)
    finally:
        session.close()
    if folder is None:
        raise HTTPException(status_code=404, detail="folder not found")
    target = _resolve_reveal_target(folder.get("save_path"))
    if target is None:
        raise HTTPException(
            status_code=404,
            detail="저장 폴더를 찾을 수 없습니다: " + str(folder.get("save_path")),
        )
    try:
        _open_in_explorer(target)
    except Exception as exc:  # pragma: no cover - 환경 의존
        raise HTTPException(status_code=500, detail="탐색기를 열지 못했습니다: " + str(exc))
    return {"ok": True, "path": target}


@app.post("/api/library/reveal-rescued")
@app.post("/api/library/reveal-deleted")  # 구 경로 — 배포된 예전 프론트가 아직 부른다
def reveal_rescued_store(request: Request) -> dict:
    """원격 소실 보존 저장소(`[RESCUED]`)를 탐색기로 연다.

    격리본은 저장소 루트(`[HVST]`)의 형제라 DB 폴더 행에 없다. 그래서 폴더 공개
    API 로는 열 수 없고, 루트에서 경로를 계산한다. 아직 격리본이 없으면 가장 가까운
    상위 폴더를 열고 `exists=false` 로 알린다(없는 폴더를 만들지 않는다).
    """
    _require_local_only(request)
    session = _session()
    try:
        root_path = models.library_root(session)
    finally:
        session.close()
    rescued_dir = post_audit.rescued_root(root_path)
    if rescued_dir is None:
        raise HTTPException(status_code=404, detail="저장소 루트를 찾을 수 없습니다.")
    target = _resolve_reveal_target(rescued_dir)
    if target is None:
        raise HTTPException(
            status_code=404, detail="구조된 저장소를 찾을 수 없습니다: " + rescued_dir
        )
    try:
        _open_in_explorer(target)
    except Exception as exc:  # pragma: no cover - 환경 의존
        raise HTTPException(status_code=500, detail="탐색기를 열지 못했습니다: " + str(exc))
    return {"ok": True, "path": target, "exists": os.path.isdir(rescued_dir)}


@app.get("/api/remote/network-link")
def remote_network_link(
    request: Request,
    kind: Literal["source", "folder", "rescued"] = Query(...),
    id: int | None = Query(default=None),
) -> dict:
    """원격(또는 로컬) 클라이언트에 대상 폴더의 LAF 갤러리 네트워크 딥링크를 반환한다.

    읽기 전용이며 PC 탐색기를 열지 않는다.
    """
    raw_path: str | None = None
    if kind == "source":
        if id is None:
            raise HTTPException(status_code=422, detail="source id is required")
        directory = _source_directory(id)
        if directory is None:
            raise HTTPException(status_code=404, detail="source not found")
        raw_path = directory
    elif kind == "folder":
        if id is None:
            raise HTTPException(status_code=422, detail="folder id is required")
        session = _session()
        try:
            folder = models.get_folder(session, id)
        finally:
            session.close()
        if folder is None:
            raise HTTPException(status_code=404, detail="folder not found")
        raw_path = folder.get("save_path")
    else:
        session = _session()
        try:
            root_path = models.library_root(session)
        finally:
            session.close()
        raw_path = post_audit.rescued_root(root_path)
        if raw_path is None:
            raise HTTPException(status_code=404, detail="저장소 루트를 찾을 수 없습니다.")

    target = _resolve_reveal_target(raw_path)
    if target is None:
        raise HTTPException(
            status_code=404,
            detail="저장 폴더를 찾을 수 없습니다: " + str(raw_path or ""),
        )
    payload = network_link.build_laf_gallery_link(
        target,
        request_host=request.headers.get("host"),
    )
    return {"ok": True, **payload}


def _open_config_in_editor(path: str) -> None:
    """config 파일을 편집기로 연다 (VS Code → 메모장 → 기본 연결 프로그램).

    Windows 는 `.conf` 확장자에 연결 프로그램이 없는 경우가 대부분이라, 열기 대화상자를
    띄우는 대신 설치된 편집기를 직접 실행한다.
    """
    target = os.path.normpath(path)
    if platform.system() == "Windows":
        for candidate in ("code", "notepad"):
            exe = shutil.which(candidate)
            if not exe:
                continue
            try:
                subprocess.Popen([exe, target])
                return
            except OSError:
                continue
        try:
            os.startfile(target)  # type: ignore[attr-defined]
        except OSError:
            subprocess.Popen(["explorer", "/select,", target])
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


@app.post("/api/settings/reveal-gallery-config")
def reveal_gallery_config(request: Request) -> dict:
    """앱 config(`data/gallery-dl.conf`)를 편집기로 연다(직접 편집용)."""
    _require_local_only(request)
    path = gdl_executor.app_config_path()
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="config 파일이 없습니다: " + path)
    try:
        _open_config_in_editor(path)
    except Exception as exc:  # pragma: no cover - 환경 의존
        raise HTTPException(status_code=500, detail="config 파일을 열지 못했습니다: " + str(exc))
    return {"ok": True, "path": path}


def _source_directory(source_id: int) -> str | None:
    session = _session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            return None
        return source.get("download_directory")
    finally:
        session.close()


def _index_source_posts(source_id: int, force: bool = False) -> dict | None:
    """소스 하나의 게시물 인덱스를 (재)구축한다.

    디렉터리 스캔은 세션 밖에서 하고, 쓰기만 짧은 세션에서 한다.
    디렉터리가 지난 스캔 이후 바뀌지 않았으면 아무것도 하지 않는다(`force` 로 무시).
    """
    session = _session()
    try:
        source = models.get_source(session, source_id)
    finally:
        session.close()
    if source is None:
        return None
    if not force and not post_index.should_scan(source):
        return {
            "source_id": source_id,
            "name": source.get("name"),
            "directory": source.get("download_directory"),
            "found": None,
            "created": 0,
            "updated": 0,
            "skipped": 0,
            "removed": 0,
            "prune_skipped": None,
            "unchanged": True,
        }
    posts = post_index.scan_source(source)
    session = _session()
    try:
        return post_index.refresh_source(session, source, posts=posts)
    finally:
        session.close()


def _relocate_alt_paths(config: dict, old_dir: str, new_dir: str) -> list[dict]:
    """이름 변경으로 원본 경로가 바뀌면 alt/cmb 대상 경로와 폴더도 함께 갱신한다.

    - 파생 기본값(`<원본>_alt`/`_cmb`)·원본 하위·원본 접두 경로는 새 이름 기준으로 치환
    - 사용자가 지정한 외부 경로는 건드리지 않는다
    - 실제 폴더가 있으면 함께 이동(rename 우선). 실패하면 로그만 남기고 경로는 새 기준으로 둔다.
    """
    if not old_dir or not new_dir:
        return []
    old_norm = os.path.normpath(old_dir)
    new_norm = os.path.normpath(new_dir)
    if old_norm == new_norm:
        return []
    moves = []
    for kind, key, suffix in (("alt", "alt_paths", "_alt"), ("cmb", "cmb_paths", "_cmb")):
        root = _alt_root_dir(kind)
        before = alt_paths.resolve_targets(config, old_norm, kind, root)
        entries = config.get(key)
        if isinstance(entries, (list, tuple)):
            updated = []
            for entry in entries:
                text = str(entry).strip()
                if not text or text.lower() == "default" or not os.path.isabs(text):
                    # default·상대 경로는 문자열을 그대로 두면 새 이름 기준으로 다시 해석된다.
                    updated.append(entry)
                    continue
                resolved = os.path.normpath(text)
                if (
                    resolved == old_norm + suffix
                    or resolved.startswith(old_norm + os.sep)
                    or resolved.startswith(old_norm + suffix)
                ):
                    updated.append(resolved.replace(old_norm, new_norm, 1))
                else:
                    updated.append(entry)
            config[key] = updated
        after = alt_paths.resolve_targets(config, new_norm, kind, root)
        for old_target, new_target in zip(before, after):
            if old_target == new_target:
                continue
            if not os.path.isdir(old_target) or os.path.exists(new_target):
                continue
            result = models.move_real_directory(old_target, new_target)
            moves.append(
                {
                    "kind": kind,
                    "from": old_target,
                    "to": new_target,
                    "ok": bool(result.get("ok")),
                    "error": result.get("error"),
                }
            )
    return moves


def _apply_collected_title(source_id: int) -> dict | None:
    """수집된 메타데이터의 title 을 아이템 이름으로 반영한다.

    - `title_as_name`: 이름이 아직 title 로 설정된 적 없으면(최초 수집) 적용
    - `name_update_on_collect`: 이후 수집에서도 title 이 바뀌면 이름 갱신
    - 본문(description 등)에서 나온 후보는 게시물마다 바뀌므로 연속 3회 같을 때만 쓴다
    - 이름이 바뀌면 실제 폴더도 함께 이동하고, 변경 이력을 `config.__name_history` 에 남긴다.

    폴더 이동/병합은 파일 전체를 다루는 I/O 이므로 세션(커넥션)을 쥐지 않은 채 수행하고,
    DB 갱신만 짧은 세션에서 한다.
    """
    session = _session()
    try:
        source = session.get(models.Source, source_id)
        if source is None:
            return None
        info = models.source_to_dict(session, source)
        save_path = models.source_context(session, source)["save_path"]
    finally:
        session.close()

    effective = info.get("effective_config") or {}
    if effective.get("title_as_name") is False:
        return None
    directory = info.get("download_directory")
    config = dict(info.get("config") or {})
    # 블루스카이 폴더 이름은 핸들·표시명으로 정해진다. 최초 관측값을 한 번 기록해 두면
    # 이후 표시명이 바뀌어도 폴더가 새로 생기지 않는다.
    if str(info.get("site") or "").lower() in ("bluesky", "bsky"):
        if utils.capture_bluesky_identity(config, directory):
            session = _session()
            try:
                models.update_source(session, source_id, {"config": config})
            finally:
                session.close()
    detail = utils.item_title_detail_from_directory(directory)
    if not detail:
        return None
    title = detail["title"]
    kind = detail.get("kind") or "author"

    current = (info.get("name") or "").strip()
    first_time = not config.get("__title")
    had_counters = "__title_candidate" in config

    # 본문에서 뽑은 후보는 게시물마다 문구가 달라진다. 그때그때 이름을 바꾸면 폴더가
    # 계속 이동한다(e621 소스가 일주일에 5번 갈라졌다). 같은 후보가 연속 3회 관측될
    # 때만 이름으로 쓴다 — 최초 이름 지정은 막지 않는다.
    text_hits = 0
    if kind == "text":
        text_hits = utils.bump_text_title_hits(config, title)
    else:
        utils.clear_text_title_hits(config)

    def _remember(value):
        # 본문 후보 카운터는 이름이 그대로여도 누적해야 하므로 함께 저장한다.
        if config.get("__title") == value and not (kind == "text" or had_counters):
            return
        config["__title"] = value
        session = _session()
        try:
            models.update_source(session, source_id, {"config": config})
        finally:
            session.close()

    if not (first_time or effective.get("name_update_on_collect") is not False):
        _remember(title)
        return None
    if not first_time and kind == "text" and text_hits < utils.TEXT_TITLE_STABLE_HITS:
        _remember(title)
        return None
    if title == current:
        _remember(title)
        return None

    new_name = title[:80]
    new_dir = utils.build_download_directory(
        save_path,
        {"site": info.get("site"), "key": info.get("key"), "directory_key": info.get("directory_key") or info.get("key"), "folder_name": info.get("folder_name"), "name": new_name, "url": info.get("url"), "config": config},
    )
    move = {"ok": True, "moved": False}
    target_existed = bool(new_dir) and os.path.exists(new_dir)
    if target_existed:
        # 같은 이름의 폴더가 이미 있음(예: 레거시 데이터가 작가명으로 저장된 경우)
        # → 파일은 옮기지 않고 이름만 갱신해, 이후 수집이 기존 폴더로 들어가게 한다.
        move = {"ok": True, "moved": False, "target_existed": True}
    elif directory and new_dir and os.path.normpath(directory) != os.path.normpath(new_dir):
        move = models.move_real_directory(directory, new_dir)
    if not move.get("ok"):
        error_logger.log(
            "WARN",
            "title",
            "이름 갱신 취소(폴더 이동 실패): %s → %s · %s"
            % (current or "(없음)", new_name, move.get("error")),
            source_id=source_id,
            scope="source",
        )
        return None
    if target_existed and directory and os.path.normpath(directory) != os.path.normpath(new_dir):
        merge = models.merge_directory(directory, new_dir)
        detail = "이동 %s · 중복정리 %s · 충돌보존 %s" % (
            merge.get("moved"),
            merge.get("skipped"),
            merge.get("renamed"),
        )
        if merge.get("removed"):
            detail += " · 남은 폴더 정리됨"
        else:
            detail += " · 남은 폴더: %s" % directory
        error_logger.log(
            "INFO",
            "title",
            "같은 이름의 폴더가 이미 있어 이름만 갱신했습니다(%s).\n기존 폴더: %s"
            % (detail, new_dir),
            source_id=source_id,
            scope="source",
        )
        move["merge"] = merge

    history = list(config.get("__name_history") or [])
    alt_moves = _relocate_alt_paths(config, directory, new_dir)
    history.append(
        {
            "at": datetime.now().isoformat(timespec="seconds"),
            "from": current,
            "to": new_name,
            "moved": bool(move.get("moved")),
            "alt": alt_moves or None,
        }
    )
    config["__name_history"] = history
    config["__title"] = title
    # 어느 필드에서 이름이 나왔는지 남긴다(작가 태그인지 본문인지 사후에 구분).
    config["__title_source"] = detail.get("field")
    session = _session()
    try:
        models.update_source(session, source_id, {"name": new_name, "config": config})
    finally:
        session.close()
    failed_alt = [entry for entry in alt_moves if not entry.get("ok")]
    error_logger.log(
        "INFO",
        "title",
        "이름 갱신: %s → %s%s%s"
        % (
            current or "(없음)",
            new_name,
            " (폴더 이동)" if move.get("moved") else (" (이름만 · 폴더 유지)" if target_existed else ""),
            (" (대체경로 %d개 이동)" % len(alt_moves)) if alt_moves else "",
        ),
        source_id=source_id,
        scope="source",
    )
    for entry in failed_alt:
        error_logger.log(
            "WARN",
            "title",
            "대체경로 이동 실패(%s): %s → %s · %s"
            % (entry.get("kind"), entry.get("from"), entry.get("to"), entry.get("error")),
            source_id=source_id,
            scope="source",
        )
    return {
        "source_id": source_id,
        "from": current,
        "to": new_name,
        "moved": bool(move.get("moved")),
        "alt_moves": alt_moves,
    }


@app.get("/api/sources/{source_id}/images")
def source_images(source_id: int, limit: int = 4) -> dict:
    """소스 다운로드 디렉터리의 최근 이미지 목록 (썸네일 모자이크용)."""
    directory = _source_directory(source_id)
    if directory is None:
        raise HTTPException(status_code=404, detail="source not found")
    limit = max(1, min(int(limit or 4), 24))
    items = utils.list_image_files(directory, limit)
    return {
        "count": len(items),
        "images": [
            {
                "index": index,
                "name": item["name"],
                "mtime": item["mtime"],
                "url": "/api/sources/%d/images/%d" % (source_id, index),
            }
            for index, item in enumerate(items)
        ],
    }


@app.get("/api/sources/{source_id}/images/{index}")
def source_image(
    source_id: int, index: int, request: Request, full: int = 0
) -> FileResponse:
    """이미지 서빙. full=1 이면 원본, 아니면 축소본(가능 시)을 서빙한다.

    로컬/외부와 무관하게 썸네일을 서빙해 대역폭을 줄인다.
    """
    directory = _source_directory(source_id)
    if not directory:
        raise HTTPException(status_code=404, detail="source not found")
    items = utils.list_image_files(directory)
    if index < 0 or index >= len(items):
        raise HTTPException(status_code=404, detail="image not found")
    item = items[index]
    abs_path = os.path.realpath(item["path"])
    base = os.path.realpath(directory)
    if abs_path != base and not abs_path.startswith(base + os.sep):
        raise HTTPException(status_code=403, detail="forbidden")
    media_type = mimetypes.guess_type(abs_path)[0] or "application/octet-stream"
    serve_path = abs_path
    if not full:
        thumb = ensure_thumbnail(abs_path, item["mtime"])
        if thumb:
            serve_path = thumb
            media_type = "image/jpeg"
    return FileResponse(
        serve_path,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=300"},
    )


@app.get("/api/sources/{source_id}/thumbnail")
def source_thumbnail(source_id: int, request: Request, full: int = 0) -> FileResponse:
    return source_image(source_id, 0, request, full)


# ---------------------------------------------------------------------------
# Profiles (단일 계정) & ProfileGroups (합동 프로파일)
# ---------------------------------------------------------------------------


def _profile_cookie_info(profile: dict) -> dict:
    """프로파일 인증 상태(쿠키 파일 + 사이트 토큰 설정)."""
    site = str(profile.get("site") or "").strip().lower()
    path = browser_manager.cookie_file_path(profile.get("context_dir"), profile.get("id"))
    exists = bool(path) and os.path.isfile(path)
    required = list(browser_manager.REQUIRED_COOKIES.get(site, ()))
    missing = (
        browser_manager.missing_required_cookies(site, path) if exists else list(required)
    )
    updated = None
    if exists:
        try:
            updated = datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds")
        except OSError:
            updated = None

    problem = None
    problem_kind = None
    token_state = None
    if missing:
        problem = "쿠키 누락: " + ", ".join(missing)
        problem_kind = "cookie"
    elif site == "pixiv":
        # pixiv 는 쿠키가 아니라 gallery-dl config 의 refresh-token 으로 로그인한다.
        token_state = gdl_executor.pixiv_token_state()
        state = token_state.get("state")
        if state == "missing":
            problem = "gallery-dl config 에 pixiv refresh-token 이 없습니다."
            problem_kind = "token"
        elif state == "placeholder":
            problem = (
                "gallery-dl config(%s)의 pixiv refresh-token 이 무효해 보입니다"
                "(%d자 플레이스홀더)." % (token_state.get("source"), token_state.get("length"))
            )
            problem_kind = "token"
    return {
        "path": path,
        "exists": exists,
        "required": required,
        "missing": missing,
        "ok": problem is None,
        "updated_at": updated,
        "problem": problem,
        "problem_kind": problem_kind,
        "pixiv_token": token_state,
    }


def _with_cookie_info(payload):
    """프로파일 dict(또는 목록)에 cookie_status 를 붙인다."""
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                item["cookie_status"] = _profile_cookie_info(item)
        return payload
    if isinstance(payload, dict):
        payload["cookie_status"] = _profile_cookie_info(payload)
    return payload


@app.get("/api/profiles")
def list_profiles() -> list[dict]:
    session = _session()
    try:
        return _with_cookie_info(models.list_profiles(session))
    finally:
        session.close()


@app.get("/api/profiles/launching")
def launching_profiles() -> dict:
    return {"launching": sorted(_launching)}


@app.post("/api/profiles/{profile_id}/pixiv-token")
async def issue_pixiv_token(profile_id: int, request: Request) -> dict:
    """프로파일 브라우저로 pixiv refresh token 을 발급해 앱 config 에 저장한다."""
    _require_local_only(request)
    if profile_id in _pixiv_token_tasks:
        return {"ok": True, "started": False, "already_running": True, "profile_id": profile_id}
    session = _session()
    try:
        profile = models.get_profile(session, profile_id)
    finally:
        session.close()
    if profile is not None and browser_manager.context_lock(
        profile.get("context_dir"), profile_id
    ).locked():
        # 같은 세션의 로그인 창이 열려 있으면 대기하지 않고 바로 알린다(요청이 수 분간 멈추는 것 방지).
        return {
            "ok": False,
            "error": "같은 세션(context_dir)을 쓰는 브라우저 창이 이미 열려 있습니다. 그 창을 닫은 뒤 다시 시도하세요.",
        }
    _pixiv_token_tasks.add(profile_id)
    try:
        result = await pixiv_auth.issue_refresh_token(profile_id)
    except Exception as exc:  # pragma: no cover - 사용자 환경 의존
        error_logger.log(
            "ERROR", "auth", "pixiv 토큰 발급 실패 · " + str(exc),
            profile_id=profile_id, scope="profile",
        )
        return {"ok": False, "error": str(exc)}
    finally:
        _pixiv_token_tasks.discard(profile_id)
    if result.get("ok"):
        error_logger.log(
            "INFO",
            "auth",
            "pixiv refresh token 발급 완료%s" % (
                " (%s)" % result.get("user") if result.get("user") else ""
            ),
            profile_id=profile_id,
            scope="profile",
        )
    else:
        error_logger.log(
            "WARN", "auth", "pixiv 토큰 발급 실패 · " + str(result.get("error")),
            profile_id=profile_id, scope="profile",
        )
    return result


class SiteCredentialPayload(BaseModel):
    values: dict = {}


@app.get("/api/site-credentials/{site}")
def get_site_credentials(site: str) -> dict:
    """사이트 자격증명의 적용 상태(내 앱/전역 config/내장 기본값). 값 자체는 노출하지 않는다."""
    name = (site or "").strip().lower()
    if name not in gdl_executor.SITE_CREDENTIAL_KEYS:
        raise HTTPException(status_code=404, detail="지원하지 않는 사이트입니다.")
    return gdl_executor.credential_state(name)


@app.post("/api/site-credentials/{site}")
def set_site_credentials(site: str, payload: SiteCredentialPayload, request: Request) -> dict:
    """사이트 자격증명을 앱 config(`data/gallery-dl.conf`)에 저장한다(빈 값 → 삭제)."""
    _require_scope(request, "manage")
    name = (site or "").strip().lower()
    keys = gdl_executor.SITE_CREDENTIAL_KEYS.get(name)
    if not keys:
        raise HTTPException(status_code=404, detail="지원하지 않는 사이트입니다.")
    values: dict = {}
    for key in keys:
        incoming = (payload.values or {}).get(key)
        if incoming is None:
            continue
        raw = str(incoming).strip()
        label = gdl_executor.CREDENTIAL_LABELS.get(key, key)
        min_length = gdl_executor.credential_min_length(key)
        if raw and len(raw) < min_length:
            raise HTTPException(
                status_code=400,
                detail="%s 값이 너무 짧습니다(최소 %d자)." % (label, min_length),
            )
        if raw and gdl_executor.looks_like_placeholder(raw):
            raise HTTPException(status_code=400, detail="%s 값이 더미(예: '...')처럼 보입니다." % label)
        values[key] = raw
    if not values:
        raise HTTPException(status_code=400, detail="저장할 값이 없습니다.")
    pair = gdl_executor.CREDENTIAL_PAIRS.get(name) or ()
    if pair:
        merged = {
            key: str(value or "").strip()
            for key, value in gdl_executor.app_config_section(name).items()
        }
        merged.update(values)
        if any(merged.get(key) for key in pair) and not all(merged.get(key) for key in pair):
            raise HTTPException(
                status_code=400,
                detail="%s 는 %s 를 함께 넣어야 합니다."
                % (name, " + ".join(gdl_executor.CREDENTIAL_LABELS.get(k, k) for k in pair)),
            )
    if not gdl_executor.save_app_config_credentials(name, values):
        raise HTTPException(status_code=500, detail="config 저장에 실패했습니다.")
    saved = [gdl_executor.CREDENTIAL_LABELS.get(k, k) for k, v in values.items() if v]
    cleared = [gdl_executor.CREDENTIAL_LABELS.get(k, k) for k, v in values.items() if not v]
    detail = []
    if saved:
        detail.append("저장 " + ", ".join(saved))
    if cleared:
        detail.append("삭제 " + ", ".join(cleared))
    error_logger.log(
        "INFO",
        "auth",
        "%s 자격증명을 앱 config 에 반영했습니다(%s). 다음 수집부터 적용됩니다." % (name, " · ".join(detail)),
        scope="system",
    )
    state = gdl_executor.credential_state(name)
    state.update({"ok": True, "saved": saved, "cleared": cleared})
    return state


@app.get("/api/profiles/{profile_id}")
def get_profile(profile_id: int) -> dict:
    session = _session()
    try:
        profile = models.get_profile(session, profile_id)
        if profile is None:
            raise HTTPException(status_code=404, detail="profile not found")
        return _with_cookie_info(profile)
    finally:
        session.close()


@app.post("/api/profiles", status_code=201)
def create_profile(payload: ProfilePayload, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        return models.create_profile(session, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        session.close()


@app.put("/api/profiles/{profile_id}")
def update_profile(profile_id: int, payload: ProfilePayload, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        profile = models.update_profile(
            session, profile_id, payload.model_dump(exclude_unset=True)
        )
        if profile is None:
            raise HTTPException(status_code=404, detail="profile not found")
        return profile
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        session.close()


@app.delete("/api/profiles/{profile_id}")
def delete_profile(profile_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        backup = _backup_delete("profile", [trash.snapshot_profile(session, profile_id)])
        result = {"deleted": models.delete_profile(session, profile_id)}
        if backup:
            result["trash_id"] = backup["id"]
        return result
    finally:
        session.close()


@app.post("/api/profiles/{profile_id}/reset")
def reset_profile(profile_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        profile = models.reset_profile_learning(session, profile_id)
        if profile is None:
            raise HTTPException(status_code=404, detail="profile not found")
        return profile
    finally:
        session.close()


@app.post("/api/profiles/{profile_id}/default")
def set_profile_default(profile_id: int, payload: ProfileDefaultPayload) -> dict:
    session = _session()
    try:
        profile = models.set_site_default(session, profile_id, payload.value)
        if profile is None:
            raise HTTPException(status_code=404, detail="profile not found")
        return profile
    finally:
        session.close()


@app.get("/api/profile-learning")
def all_profile_learning(limit: int = 30) -> dict[str, list[dict]]:
    """모든 프로파일의 최근 학습 이벤트(`{profile_id: [...]}`).

    프로파일 목록 화면이 프로파일마다 따로 요청하던 것을 한 번에 준다. 경로를
    `/api/profiles/...` 아래에 두지 않은 이유는 `/api/profiles/{profile_id}` 와
    순서에 따라 충돌할 수 있어서다.
    """
    session = _session()
    try:
        grouped = models.all_profile_learning(session, limit)
    finally:
        session.close()
    return {str(key): value for key, value in grouped.items()}


@app.get("/api/profiles/{profile_id}/learning")
def profile_learning(profile_id: int, limit: int = 50) -> list[dict]:
    session = _session()
    try:
        return models.list_profile_learning_events(session, profile_id, limit)
    finally:
        session.close()


@app.get("/api/profiles/{profile_id}/pacing")
def profile_pacing(profile_id: int, history: int = 20) -> dict:
    """학습된 요청 간격·랜덤 지연·쿨다운 패턴 + 최근 관측/일지."""
    session = _session()
    try:
        state = models.profile_pacing(session, profile_id, history)
        if state is None:
            raise HTTPException(status_code=404, detail="profile not found")
        return state
    finally:
        session.close()


@app.post("/api/profiles/{profile_id}/pacing")
def set_profile_pacing(
    profile_id: int, payload: ProfilePacingPayload, request: Request
) -> dict:
    """페이싱 개입(에이전트/사용자). 언제 누가 왜 바꿨는지 기록을 남긴다."""
    _require_scope(request, "manage")
    session = _session()
    try:
        state = models.set_pace_override(
            session,
            profile_id,
            payload.model_dump(exclude_unset=True),
            actor=payload.actor or "agent",
            reason=payload.reason,
        )
        if state is None:
            raise HTTPException(status_code=404, detail="profile not found")
        return state
    finally:
        session.close()


@app.delete("/api/profiles/{profile_id}/pacing")
def clear_profile_pacing(
    profile_id: int, request: Request, actor: str = "user", reason: str = ""
) -> dict:
    """페이싱 개입을 해제하고 학습값으로 되돌린다."""
    _require_scope(request, "manage")
    session = _session()
    try:
        state = models.clear_pace_override(session, profile_id, actor=actor, reason=reason)
        if state is None:
            raise HTTPException(status_code=404, detail="profile not found")
        return state
    finally:
        session.close()


@app.get("/api/agent/pacing")
def agent_pacing(
    profile_id: int | None = None,
    since_event_id: int = 0,
    since_journal_id: int = 0,
    limit: int = 100,
) -> dict:
    """에이전트 조율용 단일 스냅샷(실효 페이싱 + 증분 학습 이벤트/일지)."""
    session = _session()
    try:
        return models.agent_pacing_snapshot(
            session,
            profile_ids=[profile_id] if profile_id else None,
            since_event_id=since_event_id,
            since_journal_id=since_journal_id,
            limit=limit,
        )
    finally:
        session.close()


@app.get("/api/agent/journal")
def get_agent_journal(
    profile_id: int | None = None, since_id: int = 0, limit: int = 100
) -> list[dict]:
    session = _session()
    try:
        return models.journal_list(
            session, profile_id=profile_id, since_id=since_id, limit=limit
        )
    finally:
        session.close()


@app.post("/api/agent/journal", status_code=201)
def add_agent_journal(payload: AgentJournalPayload, request: Request) -> dict:
    """에이전트가 판단·조치 근거를 남긴다(append-only)."""
    _require_scope(request, "manage")
    session = _session()
    try:
        entry = models.journal_add(
            session,
            profile_id=payload.profile_id,
            kind=payload.kind,
            actor=payload.actor,
            message=payload.message,
            payload=payload.payload,
        )
        session.commit()
        return entry
    finally:
        session.close()


@app.post("/api/profiles/{profile_id}/launch")
async def launch_profile(
    profile_id: int, request: Request, payload: ProfileLaunchPayload | None = None
) -> dict:
    _require_local_only(request)
    if not browser_manager.is_available():
        raise HTTPException(
            status_code=400,
            detail="playwright가 설치되어 있지 않습니다. `pip install playwright` 후 `playwright install chromium`을 실행하세요.",
        )
    session = _session()
    try:
        profile = models.get_profile(session, profile_id)
        siblings = models.list_session_siblings(session, profile_id)
    finally:
        session.close()
    if profile is None:
        raise HTTPException(status_code=404, detail="profile not found")
    if profile_id in _launching:
        return {"ok": True, "started": False, "already_running": True, "profile_id": profile_id}
    busy_sibling = next((item for item in siblings if item["id"] in _launching), None)
    if busy_sibling is not None:
        # 같은 세션(context_dir)은 브라우저 창을 하나만 띄울 수 있다(프로필 잠금 충돌).
        return {
            "ok": True,
            "started": False,
            "already_running": True,
            "profile_id": profile_id,
            "blocked_by": busy_sibling["id"],
            "blocked_by_name": busy_sibling.get("name"),
        }

    url = payload.url if payload else None

    async def _run_launch():
        try:
            result = await browser_manager.launch_profile_browser(profile_id, url=url)
            if result.get("auth_unlocked"):
                error_logger.log(
                    "INFO",
                    "auth",
                    "재로그인으로 프로필 잠금을 해제했습니다(연속 오류 초기화). 다음 수집에서 쿠키로 재시도합니다.",
                    profile_id=profile_id,
                    scope="profile",
                )
            shared = result.get("session_shared_unlocked") or []
            if shared:
                error_logger.log(
                    "INFO",
                    "auth",
                    "같은 세션을 공유하는 프로필 %d개의 잠금도 함께 해제했습니다." % len(shared),
                    profile_id=profile_id,
                    scope="profile",
                )
        except Exception as exc:  # pragma: no cover - 사용자 환경 의존
            error_logger.log(
                "ERROR", "browser", "프로파일 브라우저 실행 실패 · " + str(exc),
                profile_id=profile_id, scope="profile",
            )
        finally:
            _launching.discard(profile_id)

    _launching.add(profile_id)
    task = asyncio.create_task(_run_launch())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"ok": True, "started": True, "already_running": False, "profile_id": profile_id}


@app.get("/api/profile-groups")
def list_profile_groups() -> list[dict]:
    session = _session()
    try:
        return models.list_profile_groups(session)
    finally:
        session.close()


@app.get("/api/profile-groups/{group_id}")
def get_profile_group(group_id: int) -> dict:
    session = _session()
    try:
        group = models.get_profile_group(session, group_id)
        if group is None:
            raise HTTPException(status_code=404, detail="profile group not found")
        return group
    finally:
        session.close()


@app.post("/api/profile-groups", status_code=201)
def create_profile_group(payload: ProfileGroupPayload) -> dict:
    session = _session()
    try:
        return models.create_profile_group(session, payload.model_dump(exclude_unset=True))
    finally:
        session.close()


@app.put("/api/profile-groups/{group_id}")
def update_profile_group(group_id: int, payload: ProfileGroupPayload) -> dict:
    session = _session()
    try:
        group = models.update_profile_group(
            session, group_id, payload.model_dump(exclude_unset=True)
        )
        if group is None:
            raise HTTPException(status_code=404, detail="profile group not found")
        return group
    finally:
        session.close()


@app.delete("/api/profile-groups/{group_id}")
def delete_profile_group(group_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        return {"deleted": models.delete_profile_group(session, group_id)}
    finally:
        session.close()


@app.post("/api/profile-groups/{group_id}/reset")
def reset_profile_group(group_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        group = models.reset_profile_group(session, group_id)
        if group is None:
            raise HTTPException(status_code=404, detail="profile group not found")
        return group
    finally:
        session.close()


@app.post("/api/profile-groups/{group_id}/default")
def set_profile_group_default(group_id: int, payload: ProfileDefaultPayload) -> dict:
    """합동 프로파일을 사이트 디폴트로 지정/해제(같은 사이트의 단일 디폴트는 풀린다)."""
    session = _session()
    try:
        group = models.set_group_site_default(session, group_id, payload.value)
        if group is None:
            raise HTTPException(status_code=404, detail="profile group not found")
        return group
    finally:
        session.close()


@app.get("/api/egress-quotas")
def list_egress_quotas() -> list[dict]:
    """이그레스(사이트 + 프록시) 단위 사이트 공유 한도 학습 상태."""
    session = _session()
    try:
        return models.list_egress_quotas(session)
    finally:
        session.close()


@app.post("/api/egress-quotas/{quota_id}/reset")
def reset_egress_quota(quota_id: int, request: Request) -> dict:
    """이그레스 공유 한도 학습값(상한·쿨다운·간격)을 초기화한다."""
    _require_scope(request, "manage")
    session = _session()
    try:
        quota = models.reset_egress_quota(session, quota_id)
        if quota is None:
            raise HTTPException(status_code=404, detail="egress quota not found")
        return quota
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Reactive rules & Playwright 감시 브라우저
# ---------------------------------------------------------------------------


@app.get("/api/reactive-rules")
def list_reactive_rules(request: Request) -> list[dict]:
    _require_scope(request, "view")
    session = _session()
    try:
        return models.list_reactive_rules(session)
    finally:
        session.close()


@app.get("/api/reactive-rules/{rule_id}")
def get_reactive_rule(rule_id: int, request: Request) -> dict:
    _require_scope(request, "view")
    session = _session()
    try:
        rule = models.get_reactive_rule(session, rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="reactive rule not found")
        return rule
    finally:
        session.close()


@app.post("/api/reactive-rules", status_code=201)
def create_reactive_rule(payload: ReactiveRulePayload, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        return models.create_reactive_rule(session, payload.model_dump(exclude_unset=True))
    finally:
        session.close()


@app.put("/api/reactive-rules/{rule_id}")
def update_reactive_rule(rule_id: int, payload: ReactiveRulePayload, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        rule = models.update_reactive_rule(
            session, rule_id, payload.model_dump(exclude_unset=True)
        )
        if rule is None:
            raise HTTPException(status_code=404, detail="reactive rule not found")
        return rule
    finally:
        session.close()


@app.delete("/api/reactive-rules/{rule_id}")
def delete_reactive_rule(rule_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        return {"deleted": models.delete_reactive_rule(session, rule_id)}
    finally:
        session.close()


@app.get("/api/sources/{source_id}/reactive-rule")
def get_source_reactive_rule(source_id: int, request: Request) -> dict:
    _require_scope(request, "view")
    session = _session()
    try:
        source = models.get_source(session, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="source not found")
        rule = models.get_reactive_rule_for_source(session, source_id)
        return {
            "source_id": source_id,
            "site": source.get("site"),
            "rule": rule,
            "suggested_keywords": models.suggest_reactive_keywords(source),
            "watcher_running": browser_watcher.is_running(),
        }
    finally:
        session.close()


@app.post("/api/sources/{source_id}/reactive-rule")
def upsert_source_reactive_rule(
    source_id: int, payload: SourceReactiveRulePayload, request: Request
) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        rule = models.upsert_reactive_rule_for_source(
            session, source_id, payload.model_dump(exclude_unset=True)
        )
        if rule is None:
            raise HTTPException(status_code=404, detail="source not found")
        return {
            "ok": True,
            "rule": rule,
            "watcher_running": browser_watcher.is_running(),
        }
    finally:
        session.close()


@app.delete("/api/sources/{source_id}/reactive-rule")
def delete_source_reactive_rule(source_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        deleted = models.delete_reactive_rule_for_source(session, source_id)
        return {"ok": True, "deleted": deleted}
    finally:
        session.close()


@app.get("/api/watcher/status")
def watcher_status(request: Request) -> dict:
    _require_scope(request, "view")
    return browser_watcher.status()


@app.get("/api/watcher/events")
def watcher_events(request: Request, since: int = 0) -> dict:
    _require_scope(request, "view")
    events = browser_watcher.events_since(since)
    return {"events": events, "last": events[-1]["seq"] if events else int(since or 0)}


@app.post("/api/watcher/toggle")
async def watcher_toggle(payload: WatcherTogglePayload, request: Request) -> dict:
    _require_scope(request, "manage")
    # headless=False (UI 창 띄우기)는 로컬 클라이언트만 허용 (SPEC §3.3)
    if payload.headless is False:
        _require_local_client(request)
    if not browser_watcher.is_available() and payload.enabled is not False:
        raise HTTPException(
            status_code=400,
            detail="playwright가 설치되어 있지 않습니다. `pip install playwright` 후 `playwright install chromium`을 실행하세요.",
        )
    if payload.headless is not None:
        SETTINGS["watcherHeadless"] = bool(payload.headless)
    if payload.sites is not None:
        SETTINGS["watcherSites"] = [str(item) for item in payload.sites]
    models.update_app_settings(
        {
            "watcherHeadless": bool(SETTINGS.get("watcherHeadless", True)),
            "watcherSites": list(SETTINGS.get("watcherSites") or []),
        }
    )

    headless = bool(SETTINGS.get("watcherHeadless", True))
    sites = list(SETTINGS.get("watcherSites") or []) or None

    running = browser_watcher.is_running()
    enabled = payload.enabled
    if enabled is None:
        enabled = True
    if not enabled:
        status = await browser_watcher.stop()
        SETTINGS["watcherAutoStart"] = False
        models.update_app_settings({"watcherAutoStart": False})
        return {"ok": True, "action": "stopped", "status": status}
    try:
        status = await browser_watcher.start(headless=headless, sites=sites)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        error_logger.log("ERROR", "watcher", "watcher start failed: " + str(exc), scope="watcher")
        raise HTTPException(status_code=500, detail=str(exc))
    SETTINGS["watcherAutoStart"] = True
    models.update_app_settings({"watcherAutoStart": True})
    return {
        "ok": True,
        "action": "restarted" if running else "started",
        "status": status,
    }


@app.post("/api/explorer/batch-move")
def batch_move(payload: BatchMovePayload, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    moved = 0
    errors: list[str] = []
    try:
        for item in payload.items:
            try:
                result = models.move_item(
                    session, item.type, item.id, payload.target_folder_id
                )
                if result is not None:
                    moved += 1
            except ValueError as exc:
                errors.append(str(exc))
        return {"ok": True, "moved": moved, "errors": errors}
    finally:
        session.close()


@app.post("/api/explorer/batch-edit")
def batch_edit(payload: BatchEditPayload) -> dict:
    session = _session()
    updated = 0
    try:
        targets = models.expand_batch_items(
            session, [item.model_dump() for item in payload.items], payload.depth
        )
        for item in targets:
            models.apply_batch_fields(session, item["type"], item["id"], payload.fields)
            updated += 1
        return {"ok": True, "updated": updated, "selected": len(payload.items), "targets": len(targets)}
    finally:
        session.close()


@app.post("/api/explorer/batch-delete")
def batch_delete(payload: BatchDeletePayload, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    deleted = 0
    try:
        snapshots = []
        for item in payload.items:
            if item.type == "source":
                snapshots.append(trash.snapshot_source(session, item.id))
            elif item.type == "folder":
                snapshots.append(trash.snapshot_folder(session, item.id))
        backup = _backup_delete("batch", snapshots)
        for item in payload.items:
            if item.type == "source":
                deleted += 1 if models.delete_source(session, item.id) else 0
            elif item.type == "folder":
                deleted += 1 if models.delete_folder(session, item.id) else 0
        result = {"ok": True, "deleted": deleted}
        if backup:
            result["trash_id"] = backup["id"]
        return result
    finally:
        session.close()


@app.post("/api/explorer/batch-run")
async def batch_run(payload: BatchDeletePayload) -> dict:
    ids = [item.id for item in payload.items if item.type == "source"]
    return _start_collection(ids)


@app.post("/api/explorer/reorder")
def explorer_reorder(payload: ExplorerReorderPayload) -> dict:
    session = _session()
    try:
        try:
            count = models.reorder_children(
                session, payload.type, payload.parent_id, payload.ordered_ids
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, "count": count}
    finally:
        session.close()


@app.post("/api/profiles/reorder")
def profiles_reorder(payload: ReorderPayload) -> dict:
    session = _session()
    try:
        return {"ok": True, "count": models.reorder_profiles(session, payload.ordered_ids)}
    finally:
        session.close()


@app.post("/api/profile-groups/reorder")
def profile_groups_reorder(payload: ReorderPayload) -> dict:
    session = _session()
    try:
        return {
            "ok": True,
            "count": models.reorder_profile_groups(session, payload.ordered_ids),
        }
    finally:
        session.close()


def _gather_due_alt_items() -> list[dict]:
    """N시간마다 갱신 대상(소스)을 계산한다(동기)."""
    from datetime import datetime as _dt

    session = get_session()
    try:
        now = _dt.now()
        due = []
        for src in models.list_all_sources(session):
            config = src.get("config") or {}
            if str(config.get("alt_schedule") or "manual") != "n_hours":
                continue
            try:
                interval_h = float(config.get("alt_interval_hours") or 0)
            except (TypeError, ValueError):
                interval_h = 0
            if interval_h <= 0:
                continue
            last = models.parse_dt(config.get("alt_last_sync_at"))
            if last is not None and (now - models._naive(last)).total_seconds() < interval_h * 3600:
                continue
            due.append({"type": "source", "id": src["id"]})
        return due
    finally:
        session.close()


async def _alt_scheduler_tick() -> None:
    due = await asyncio.to_thread(_gather_due_alt_items)
    for item in due:
        await asyncio.to_thread(_run_alt_sync, item["type"], item["id"], "both", False)


def _db_mark_started(source_id):
    session = get_session()
    try:
        return models.mark_run_started(session, source_id)
    finally:
        session.close()


def _db_mark_success(source_id, mtime):
    session = get_session()
    try:
        return models.mark_source_success(session, source_id, mtime)
    finally:
        session.close()


def _db_mark_failure(source_id, errors):
    session = get_session()
    try:
        return models.mark_source_failure(
            session, source_id, errors, error_logger.classify_category(errors)
        )
    finally:
        session.close()


def _db_note_backoff(source_id, reason=None):
    """실패를 누적해 스케줄러의 다음 재시도를 미룬다."""
    session = get_session()
    try:
        return models.note_source_failure_backoff(session, source_id, reason)
    finally:
        session.close()


def _db_mark_skipped(source_id, resume_at=None):
    """건너뛴 시도를 기록하고 다음 시도를 미룬다(잠긴 프로필의 30초 재시도 방지)."""
    session = get_session()
    try:
        return models.mark_run_skipped(session, source_id, resume_at)
    finally:
        session.close()


def _db_mark_cancelled(source_id):
    """취소된 런의 run_status 를 종료 상태로 되돌린다."""
    session = get_session()
    try:
        return models.mark_run_cancelled(session, source_id)
    finally:
        session.close()


def _db_mark_incomplete(source_id):
    """상한·정체로 끊긴 런의 run_status 를 종료 상태로 되돌린다(실패 아님)."""
    session = get_session()
    try:
        return models.mark_run_incomplete(session, source_id)
    finally:
        session.close()


def _db_record_run(source_id, source, status, started_at, *, new_files=0, attempts=0,
                   profile_id=None, reason=""):
    """실행 1회를 ``run_history`` 에 남긴다(타임라인·추이의 원천).

    로그는 fingerprint 병합이라 실행 단위 시계열이 남지 않는다. 여기서 남기는 행이
    홈 타임라인과 추이 차트의 유일한 근거이므로, 종료 경로마다 빠짐없이 호출한다.
    """
    session = get_session()
    try:
        # 시작할 때 만든 행이 있으면 그것을 채운다. 종료 시점에 새 행을 넣는 구조에서는
        # 커서 저장과 행 삽입 사이에 재시작이 오면 그 실행 기록이 통째로 사라졌다.
        open_id = models.open_run_id(session, source_id)
        if open_id is not None:
            return models.finish_run(
                session,
                open_id,
                status=status,
                new_files=new_files,
                attempts=attempts,
                reason=reason,
            )
        return models.record_run(
            session,
            source_id,
            status=status,
            name=(source or {}).get("name") or "",
            site=(source or {}).get("site") or "",
            started_at=started_at,
            new_files=new_files,
            attempts=attempts,
            profile_id=profile_id,
            reason=reason,
        )
    finally:
        session.close()


def _engine_new_files(engine) -> int:
    """실행이 남긴 파일 수 — 어댑터가 센 값이 있으면 그것을, 없으면 폴더 순증가.

    실행 전후 폴더 개수 차이는 그 실행이 만든 파일만 세지 못한다. 실행 중에 지워진
    파일은 보이지 않고(차단 뒤 정리), 실행 도중 다른 폴더로 옮겨지면 순증가가 0 이
    되기도 한다. gallery-dl 경로는 정확한 개수를 알려주지 않으므로 지금처럼 개수
    차이를 쓴다(디시 어댑터는 직접 세어 `files_written` 으로 준다).
    """
    counted = (engine or {}).get("files_written")
    if counted is not None:
        return max(0, int(counted or 0))
    return max(0, int((engine or {}).get("usage_delta") or 0))


async def _register_identity_failure(source_id, plan) -> None:
    """핸들 확인 실패를 누적하고, 한도에 닿으면 상태를 DELETED 로 바꾸고 1회 알린다.

    실패의 뜻은 대부분 "계정이 없다"이므로 계속 시도해도 결과가 바뀌지 않는다.
    소스 행은 지우지 않는다 — 자동 판정은 상태 enum(DELETED)으로만 남기고, 수집
    폴더·파일·게시물 색인은 그대로 둔다.
    """
    struck = await asyncio.to_thread(models.note_twitter_identity_failure, source_id)
    plan["failures"] = struck
    if not struck.get("stopped"):
        return
    name = struck.get("name") or ("소스 #%d" % source_id)
    message = (
        "핸들 확인이 %d회 연속 실패해 소스를 '계정 소실(DELETED)'로 표시하고 자동 확인을 "
        "중지했습니다. 계정이 삭제·정지됐거나 핸들이 바뀌었을 수 있습니다. 소스를 확인한 뒤 "
        "하이퍼링크를 눌러 다시 갱신하세요(그때 ACTIVE 로 돌아갑니다)."
        % int(struck.get("failures") or 0)
    )
    await asyncio.to_thread(
        error_logger.log, "WARN", "run", message, source_id=source_id, scope="source"
    )
    await _notify(
        "source_stop",
        source_name=name,
        source_id=source_id,
        message=message,
        title="[LAFhvst] 핸들 확인 중지 · " + name,
    )


async def _refresh_twitter_identity(
    source_id, directory, profile_id=None, group_id=None, ignore_fresh=False
) -> dict:
    """핸들 갱신: 디스크 메타데이터 → (필요할 때만) X `/info` 1회.

    24h 주기가 아니거나 최근 수집분이 현재 핸들을 담고 있으면 X 요청은 나가지
    않는다. 조회를 못 해도(쿠키 없음 · 프로필 쿨다운/잠금 · 오류) 디스크에서 얻은
    값이 그대로 남고 수집은 막지 않는다.
    """
    plan = await asyncio.to_thread(
        models.refresh_twitter_source_identity,
        source_id,
        directory,
        ignore_fresh=ignore_fresh,
    )
    if not plan.get("needs_network"):
        return plan
    try:
        fetched = await gdl_executor.fetch_twitter_identity(
            plan.get("handle"),
            plan.get("user_id"),
            profile_id=profile_id,
            group_id=group_id,
            source_id=source_id,
        )
    except Exception as exc:  # 조회 실패가 수집을 막지 않도록
        plan["error"] = str(exc)
        return plan
    if fetched.get("attempted"):
        # 성공/실패와 무관하게 시도 시각을 남긴다(실패 시 매 수집마다 재요청 방지).
        await asyncio.to_thread(models.mark_twitter_identity_checked, source_id)
    if fetched.get("ok"):
        await asyncio.to_thread(
            models.record_twitter_identity,
            source_id,
            fetched.get("handle"),
            fetched.get("user_id"),
        )
    elif fetched.get("attempted") and not fetched.get("rate_limited"):
        # 88 은 "계정이 없다"는 근거가 아니므로 연속 실패로 세지 않는다.
        await _register_identity_failure(source_id, plan)
    plan["network"] = {
        key: fetched.get(key)
        for key in ("ok", "attempted", "skipped", "rate_limited", "handle", "user_id")
    }
    return plan


async def _refresh_identity_after_failure(
    source, engine, source_id, directory, profile_id, group_id
) -> dict | None:
    """`not_found` 로 실패한 트위터 소스만 핸들을 1회 재확인한다.

    핸들이 바뀌면 수집이 실패하고, 실패하면 "수집 성공" 훅이 영원히 돌지 않아
    핸들이 영영 낡은 채로 남는다(라이브러리 12개가 이 상태였다). 이 오류 자체가
    근거이므로 디스크 신선도는 무시하되 24h 쿨다운은 그대로 둔다. 어떤 경우에도
    예외를 던지지 않는다 — 수집 실패 처리를 막지 않기 위해서다.
    """
    try:
        if (source.get("site") or "").lower() not in ("twitter", "x"):
            return None
        if error_logger.classify_category(engine.get("errors")) != "not_found":
            return None
        if not SETTINGS.get("twitterCanonicalKeys", True):
            return None
        plan = await _refresh_twitter_identity(
            source_id, directory, profile_id, group_id, ignore_fresh=True
        )
        network = plan.get("network") or {}
        resolved = bool(network.get("ok") or plan.get("changed"))
        await asyncio.to_thread(
            error_logger.log,
            "INFO" if resolved else "WARN",
            "run",
            (
                "핸들 재확인 · %s(으)로 갱신했습니다."
                % (plan.get("handle") or plan.get("user_id"))
                if resolved
                else "핸들 재확인 실패 · 계정이 없거나 조회할 수 없습니다(확인 필요)."
            ),
            source_id=source_id,
            profile_id=profile_id,
            folder_id=source.get("folder_id"),
            scope="source",
            context={"needs_network": plan.get("needs_network"), "network": network},
        )
        return plan
    except Exception as exc:  # 재확인 실패가 수집 실패 처리를 막지 않도록
        await asyncio.to_thread(
            error_logger.log,
            "WARN",
            "run",
            "핸들 재확인 실패: " + str(exc),
            source_id=source_id,
            profile_id=profile_id,
            folder_id=source.get("folder_id"),
            scope="source",
        )
        return None


def _maybe_initial_backfill(source_id):
    """이력이 비어 있으면 최초 1회 과거 파일 스캔으로 KDE 학습."""
    if not SETTINGS.get("kdeBackfillOnFirstRun", True):
        return None
    session = get_session()
    try:
        source = session.get(models.Source, source_id)
        if source is None:
            return None
        already = len(models.kde.parse_history(source.upload_time_history))
    finally:
        session.close()
    if already > 0:
        return None
    return models.backfill_source_learning(
        source_id, float(SETTINGS.get("kdeClusterMinutes") or 5), replace=False
    )


def _record_learning(source_id, found, mtime):
    session = get_session()
    try:
        source = session.get(models.Source, source_id)
        if source is None:
            return None
        if found:
            moment = models._naive(mtime) or datetime.now()
            models.record_upload_event(session, source_id, moment)
        new_cycle = kde.update_cycle_ema(source.learned_upload_cycle, found)
        models.set_source_cycle(session, source_id, new_cycle)
        return models.get_source(session, source_id)
    finally:
        session.close()


def _start_collection(source_ids, overrides=None, scheduled: bool = False) -> dict:
    unique: list[int] = []
    for source_id in source_ids:
        if source_id is None or source_id in unique:
            continue
        unique.append(source_id)
    session = get_session()
    try:
        sources = [models.get_source(session, sid) for sid in unique]
        sources = [source for source in sources if source]
    finally:
        session.close()
    started = []
    for source in sources:
        if source["id"] in _running:
            started.append({"id": source["id"], "name": source["name"], "already_running": True})
            continue
        task = asyncio.create_task(_collect_source(source["id"], overrides, scheduled=scheduled))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        started.append({"id": source["id"], "name": source["name"], "already_running": False})
    return {
        "ok": True,
        "queued": len([item for item in started if not item["already_running"]]),
        "started": started,
    }


_auth_warned_at: dict[str, float] = {}
_AUTH_WARN_INTERVAL = 1800.0


def _warn_auth_setup(source, profile_id, source_id) -> None:
    """수집 시작 전에 인증 준비 상태(프로파일 쿠키 / pixiv 토큰)를 점검해 안내한다.

    같은 대상에는 30분에 한 번만 기록한다(소스가 많을 때 로그 폭주 방지).
    """
    site = str(source.get("site") or "").strip().lower()
    now = time.monotonic()

    if site == "pixiv":
        state = gdl_executor.pixiv_token_state()
        if state.get("state") not in ("missing", "placeholder"):
            return
        if now - _auth_warned_at.get("pixiv", 0.0) < _AUTH_WARN_INTERVAL:
            return
        _auth_warned_at["pixiv"] = now
        error_logger.log(
            "WARN",
            "auth",
            "pixiv gallery-dl refresh-token 이 %s 상태입니다(전역 config %s). "
            "`gallery-dl oauth:pixiv` 로 재발급하거나 값를 유효한 토큰으로 바꾸세요."
            % (
                "없음" if state.get("state") == "missing" else "무효(플레이스홀더)",
                state.get("source") or "-",
            ),
            source_id=source_id,
            profile_id=profile_id,
            scope="source",
        )
        return

    if not profile_id or site not in browser_manager.REQUIRED_COOKIES:
        return
    key = "cookie:%s" % profile_id
    if now - _auth_warned_at.get(key, 0.0) < _AUTH_WARN_INTERVAL:
        return
    session = _session()
    try:
        profile = models.get_profile(session, int(profile_id))
    finally:
        session.close()
    if not profile:
        return
    path = browser_manager.cookie_file_path(profile.get("context_dir"), profile_id)
    missing = browser_manager.missing_required_cookies(site, path)
    if not missing:
        return
    _auth_warned_at[key] = now
    error_logger.log(
        "WARN",
        "auth",
        "%s 프로파일(%s) 쿠키에 %s 이(가) 없습니다. 프로파일을 '실행'해 해당 사이트 계정으로 다시 로그인하세요."
        % (site, profile.get("name") or profile_id, ", ".join(missing)),
        source_id=source_id,
        profile_id=int(profile_id),
        scope="source",
    )


def _expected_item_count(source_id: int) -> int:
    """이전 실행에서 처리한 아이템 수(진행률 추정 분모). 없으면 0."""
    session = get_session()
    try:
        row = (
            session.execute(
                select(models.GdlErrorLog)
                .where(models.GdlErrorLog.source_id == source_id)
                .where(models.GdlErrorLog.level == "SUCCESS")
                .where(models.GdlErrorLog.category == "run")
                .order_by(models.GdlErrorLog.id.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
        raw_context = getattr(row, "context", None) if row is not None else None
    finally:
        session.close()
    if not raw_context:
        return 0
    try:
        context = json.loads(raw_context)
    except (TypeError, ValueError):
        return 0
    try:
        return max(0, int((context or {}).get("items_processed") or 0))
    except (TypeError, ValueError):
        return 0


def _queue_progress(source_id: int, is_running: bool, typical_seconds: int | None = None) -> dict:
    """작업 큐 항목의 진행 정보.

    진행률은 두 갈래로 만든다. 항목 수를 알면(``expected``·``processed``) 그 비율을,
    모르면 **평소 소요 시간 대비 경과**를 쓴다. 후자가 없으면 화면은 무한 회전 고리로
    떨어지므로, 이력이 있는 소스는 항상 시계가 돈다.
    """
    progress = _progress.get(source_id) or {}
    downloaded = max(0, int(progress.get("downloaded") or 0))
    processed = max(0, int(progress.get("processed") or 0))
    expected = max(0, int(progress.get("expected") or 0))
    started_at = progress.get("started_at")
    elapsed = None
    if started_at is not None and is_running:
        elapsed = max(0, int(round((datetime.now() - started_at).total_seconds())))
    percent = None
    eta = None
    if is_running and expected > 0 and processed > 0:
        percent = min(99, int(round(processed * 100.0 / expected)))
        if elapsed:
            remaining = expected - processed
            eta = max(0, int(round(elapsed * remaining / float(processed))))
    elif is_running and typical_seconds and typical_seconds > 0 and elapsed is not None:
        # 이력 기반 기준선. 상한을 99 로 두어 다 끝난 실행도 "완료"로 보이지 않게 한다.
        percent = min(99, int(round(elapsed * 100.0 / typical_seconds)))
        eta = max(0, int(typical_seconds) - int(elapsed))
    return {
        "downloaded": downloaded,
        "processed": processed,
        "expected": expected,
        "percent": percent,
        "elapsed": elapsed,
        "eta": eta,
        "typical_seconds": typical_seconds,
    }


def _defer_source(source_id: int, reason: str, wait_seconds: float) -> dict:
    """이번 주기를 건너뛴 소스를 기록한다(슬롯 미보유 상태)."""
    wait = max(0, int(round(wait_seconds)))
    item = {
        "reason": reason,
        "wait_seconds": wait,
        "resume_at": datetime.now() + timedelta(seconds=wait),
    }
    _deferred[source_id] = item
    return {
        "reason": item["reason"],
        "wait_seconds": item["wait_seconds"],
        "resume_at": item["resume_at"].isoformat(timespec="seconds"),
    }


def _deferred_rows() -> list[dict]:
    """지금도 유효한 지연 항목. 해제 시각을 한참 넘긴 기록은 버린다."""
    now = datetime.now()
    for sid, item in list(_deferred.items()):
        if now - item["resume_at"] > _DEFERRED_STALE:
            _deferred.pop(sid, None)
    return [
        {
            "id": sid,
            "reason": item["reason"],
            "wait_seconds": item["wait_seconds"],
            "resume_at": item["resume_at"].isoformat(timespec="seconds"),
        }
        for sid, item in sorted(_deferred.items())
    ]


def _deferred_result(source_id: int, reason: str, wait_seconds: float) -> dict:
    """지연 기록을 남기고 수집 결과 대신 돌려줄 요약을 만든다."""
    deferred = _defer_source(source_id, reason, wait_seconds)
    return {
        "id": source_id,
        "status": "deferred",
        "reason": deferred["reason"],
        "wait_seconds": deferred["wait_seconds"],
        "resume_at": deferred["resume_at"],
    }


def _cooldown_wait_for_source(source: dict) -> float | None:
    """이번 주기를 미뤄야 하는 쿨다운 대기 초. 없으면 None.

    collect_with_failover 가 계정을 고르는 순서와 같아야 한다(명시 프로파일이 있으면 그
    프로파일, 없으면 그룹). 판정이 어긋나면 검사를 통과한 소스가 엔진 안에서 잠든다.
    """
    profile_id = source.get("effective_profile_id")
    if profile_id:
        return gdl_executor.profile_cooldown_wait(int(profile_id))
    group_id = source.get("effective_profile_group_id")
    if group_id:
        return gdl_executor.group_cooldown_wait(group_id)
    return None


async def _collect_source(
    source_id: int, overrides: dict | None = None, scheduled: bool = False
) -> dict:
    if source_id in _running:
        return {"id": source_id, "status": "running"}
    _running.add(source_id)
    started_at = datetime.now()
    cancel_token = gdl_executor.CancelToken()
    _cancel_tokens[source_id] = cancel_token
    sem = _collect_semaphore()
    site_key = ""
    site_sem: asyncio.Semaphore | None = None
    site_acquired = False
    acquired = False
    # 성공을 이미 기록했는지. 후처리(제목 갱신·인덱싱·알림)가 예외를 던져도
    # 다운로드는 끝났으므로 실패로 뒤집지 않는다.
    success_marked = {"done": False}
    try:
        session = get_session()
        try:
            source = models.get_source(session, source_id)
        finally:
            session.close()
        if not source:
            return {"id": source_id, "status": "missing"}

        # 프로파일(또는 그룹)이 쿨다운이면 슬롯을 잡지 않고 다음 주기로 미룬다. 쿨다운
        # 대기는 collect_with_failover 안에서 최대 1시간까지 잠들기 때문에, 슬롯을 먼저
        # 잡으면 그 소스가 다른 사이트의 동시 실행 자리를 계속 붙잡는다.
        wait_seconds = await asyncio.to_thread(_cooldown_wait_for_source, source)
        if wait_seconds and wait_seconds > 0:
            return _deferred_result(source_id, "profile_cooldown", wait_seconds)
        _deferred.pop(source_id, None)

        # Scheduled runs wait a randomized per-profile/group gap before taking any
        # site/global concurrency slot so other sites are never blocked.
        if scheduled:
            bucket_key, rand_cfg = await asyncio.to_thread(
                _run_randomization_for_source, source
            )
            if rand_cfg["enabled"] and rand_cfg["delay_max"] > 0:
                delay_s = _reserve_profile_run_delay(
                    bucket_key, rand_cfg["delay_min"], rand_cfg["delay_max"]
                )
                if delay_s > 0:
                    ok = await _wait_with_cancel(delay_s, cancel_token)
                    if not ok:
                        return {"id": source_id, "status": "cancelled"}

        # 사이트 한도를 먼저 잡고 전체 슬롯을 잡는다. 사이트 포화로 기다리는 소스가
        # 전체 슬롯을 붙잡고 다른 사이트의 실행을 막는 일을 줄인다.
        site_key = str(source.get("site") or "").strip().lower()
        site_sem = _site_semaphore(site_key)
        if site_sem is not None:
            await site_sem.acquire()
            site_acquired = True
            _site_active[site_key] = _site_active.get(site_key, 0) + 1
        await sem.acquire()
        acquired = True

        # 슬롯을 잡기 전 판정과 슬롯을 잡은 뒤 사이에 다른 소스가 계정을 가져갈 수 있다.
        # 그대로 두면 엔진이 슬롯을 쥔 채 최대 1시간을 자고, 사이트 한도가 1인 사이트는
        # 통째로 멈춘다. 슬롯을 잡은 직후 한 번 더 확인해서 걸리면 놓아주고 미룬다.
        late_wait = await asyncio.to_thread(_cooldown_wait_for_source, source)
        if late_wait and late_wait > 0:
            return _deferred_result(source_id, "profile_cooldown", late_wait)
        _active.add(source_id)

        offset = float(SETTINGS.get("offset_buffer") or 0)
        config = dict(source.get("effective_config") or {})
        if overrides:
            config.update(overrides)
        raw_options = config.get("args")
        options = [str(item) for item in raw_options] if isinstance(raw_options, list) else []
        gdl_defaults = models.item_gdl_defaults()
        date_basis = str(config.get("date_basis") or gdl_defaults.get("date_basis") or "filter")
        date_after = None
        date_filter = None
        if date_basis == "date-after":
            date_after = utils.resolve_date_after(
                source, source.get("date_basis_order"), offset, config
            )
        else:
            date_filter = utils.resolve_date_filter(
                source, source.get("date_basis_order"), offset, config
            )
        sleep_val = config.get("sleep", gdl_defaults.get("sleep"))
        sleep_request_val = config.get("sleep_request", gdl_defaults.get("sleep_request"))
        retries_val = config.get("retries", gdl_defaults.get("retries"))
        timeout_val = config.get("timeout", gdl_defaults.get("timeout"))
        run_timeout_val = config.get("run_timeout", gdl_defaults.get("run_timeout"))
        stall_timeout_val = config.get("stall_timeout", gdl_defaults.get("stall_timeout"))
        limit_rate_val = config.get("limit_rate", gdl_defaults.get("limit_rate"))
        # 디시 수집 범위(페이지 상한). None = 증분(날짜 기준을 지날 때까지),
        # 0 = 상한 없이 목록 끝까지(전체 수집). config.max_pages 로 직접 지정할 수도 있다.
        dc_max_pages = None
        if dcinside.is_dcinside(source.get("site")):
            raw_cap = config.get("max_pages")
            try:
                dc_max_pages = int(raw_cap) if str(raw_cap or "").strip() else None
            except (TypeError, ValueError):
                dc_max_pages = None
            mode = str(config.get("date_mode") or "").strip().lower()
            if dc_max_pages is None and mode == "full":
                dc_max_pages = 0
        directory = utils.build_download_directory(source.get("save_path"), source)

        await asyncio.to_thread(utils.ensure_dir, directory)
        group_id = source.get("effective_profile_group_id")
        profile_id = source.get("effective_profile_id")
        try:
            await asyncio.to_thread(_warn_auth_setup, source, profile_id, source_id)
        except Exception:  # 진단 실패가 수집을 막지 않도록
            pass

        start_logged = {"done": False}

        async def _on_started(sid, command=None):
            await asyncio.to_thread(_db_mark_started, sid)
            if start_logged["done"]:
                return
            start_logged["done"] = True
            command = command or []
            command_str = " ".join(str(part) for part in command)
            await asyncio.to_thread(
                error_logger.log,
                "INFO",
                "run",
                "수집 시작 · %s\n$ %s" % (
                    source.get("url") or source.get("name"),
                    command_str,
                ),
                source_id=source_id,
                profile_id=profile_id,
                folder_id=source.get("folder_id"),
                scope="source",
                context={
                    "directory": directory,
                    "date_after": date_after,
                    "date_filter": date_filter,
                    "options": options,
                    "command": command,
                    "command_str": command_str,
                },
            )

        async def _log_errors(sid, errors):
            await asyncio.to_thread(error_logger.log_errors, sid, errors)

        async def _log_info(sid, message):
            await asyncio.to_thread(
                error_logger.log,
                "INFO",
                "run",
                message,
                source_id=sid,
                profile_id=profile_id,
                folder_id=source.get("folder_id"),
                scope="source",
            )

        progress = {
            "downloaded": 0,
            "skipped": 0,
            "processed": 0,
            "expected": await asyncio.to_thread(_expected_item_count, source_id),
            # 큐 행의 시계 게이지가 경과 시간을 그린다(항목 수를 모르는 실행도 있다).
            "started_at": started_at,
        }
        _progress[source_id] = progress

        def _on_line(line: str) -> None:
            """gallery-dl 출력 한 줄 → 다운로드/건너뜀 집계.

            `# <path>` 는 건너뜀(이미 존재·필터), 그 외 경로 한 줄은 다운로드 완료다.
            `[site][level] ...` 로그 줄은 집계에서 제외한다.
            """
            text = (line or "").strip()
            if not text:
                return
            if text.startswith("#"):
                progress["skipped"] += 1
            elif text.startswith("[") or text.startswith("{"):
                return
            else:
                progress["downloaded"] += 1
            progress["processed"] = progress["downloaded"] + progress["skipped"]

        retry_delay = float(config.get("retry_delay") if config.get("retry_delay") is not None
                            else models.item_retry_delay())
        max_retries = int(config.get("max_retries") if config.get("max_retries") is not None else 2)
        retries = 0
        engine = {}
        # 앞선 시도의 실패 결과. 마지막 시도가 잠금 때문에 '건너뜀'으로 끝나도
        # 원인(403 챌린지 등)을 덮지 않도록 여기에 남겨 둔다.
        previous_failure = None
        while True:
            engine = await gdl_executor.collect_with_failover(
                source,
                directory,
                options,
                date_after,
                group_id,
                on_started=_on_started,
                log_errors=_log_errors,
                profile_id=profile_id,
                date_filter=date_filter,
                sleep=sleep_val,
                sleep_request=sleep_request_val,
                retries=int(retries_val) if retries_val is not None else None,
                timeout=float(timeout_val) if timeout_val is not None else None,
                limit_rate=limit_rate_val,
                metadata_yaml=bool(config.get("metadata_yaml", gdl_defaults.get("metadata_yaml"))),
                cancel_token=cancel_token,
                on_line=_on_line,
                log_info=_log_info,
                run_timeout=(
                    float(run_timeout_val) * 60.0
                    if run_timeout_val and float(run_timeout_val) > 0
                    else None
                ),
                stall_timeout=(
                    float(stall_timeout_val) * 60.0
                    if stall_timeout_val and float(stall_timeout_val) > 0
                    else None
                ),
                max_pages=dc_max_pages,
            )
            if engine.get("ok") or engine.get("cancelled"):
                break
            # 벽시계 상한·정체로 끊긴 실행은 그대로 다시 걸어도 같은 자리에서 멈춘다.
            # 회차마다 상한을 새로 주므로 3회면 6시간을 태우고도 신규 0건이었다
            # (2026-12-17 tumblr - discount-supervillain·naver - shurueder).
            if engine.get("timed_out") or engine.get("stalled"):
                break
            if not engine.get("skipped") and engine.get("errors"):
                previous_failure = engine
            # 프로파일 할당량(rate_limit) 이슈는 재시도 규칙 예외 → 즉시 종료(쿨다운 학습)
            kind = error_logger.classify_category(engine.get("errors"))
            if kind in ("rate_limit", "short_rate") or retries >= max_retries:
                break
            retries += 1
            await asyncio.to_thread(
                error_logger.log,
                "WARN",
                "run",
                "동일 오류 재시도 (%ss 후)" % retry_delay,
                source_id=source_id,
                profile_id=profile_id,
                folder_id=source.get("folder_id"),
                scope="source",
                context={"attempt": retries, "max_retries": max_retries},
                merge_open=True,
                transient=True,
            )
            await asyncio.sleep(max(0.0, retry_delay))
        engine["retries"] = retries

        locked_resume_at = None
        if engine.get("skipped"):
            locked = engine.get("locked") or {}
            if previous_failure is not None:
                # 앞선 시도가 실제로 실패했는데(403 챌린지 등) 이어지는 시도가 잠금 때문에
                # 건너뛰었다. '건너뜀'으로 덮으면 원인이 사라지고 소스가 정상처럼 보이므로,
                # 마지막 실패를 실패로 남기고 다음 시도만 잠금 해제 시각으로 미룬다.
                engine = previous_failure
                locked_resume_at = locked.get("resume_at")
            else:
                # 쿠키 없이 돌리지 않고 건너뛴 경우: 실패로 기록하지 않는다(로그 폭증 방지).
                # 시도 시각/다음 재시도를 남기지 않으면 스케줄러가 30초 틱마다 같은 소스를
                # 다시 집어 든다(잠금 프로필 = 하루 2,880회 헛시도).
                await asyncio.to_thread(_db_mark_skipped, source_id, locked.get("resume_at"))
                await asyncio.to_thread(
                    _db_record_run,
                    source_id,
                    source,
                    models.RUN_STATUS_SKIPPED,
                    started_at,
                    attempts=engine.get("attempts") or 0,
                    profile_id=profile_id,
                    reason=engine.get("skip_reason") or "프로필 잠금",
                )
                await asyncio.to_thread(
                    error_logger.log,
                    "WARN",
                    "auth",
                    "수집 건너뜀 · 프로필 잠금 상태입니다(재로그인하면 즉시 해제, 또는 잠금 해제 시각 이후 자동 재시도).",
                    source_id=source_id,
                    profile_id=profile_id,
                    folder_id=source.get("folder_id"),
                    scope="source",
                    context={
                        "skip_reason": engine.get("skip_reason"),
                        "resume_at": locked.get("resume_at"),
                        "members": locked.get("members"),
                    },
                    merge_open=True,
                )
                return {
                    "id": source_id,
                    "name": source.get("name"),
                    "status": "skipped",
                    "skip_reason": engine.get("skip_reason"),
                    "resume_at": locked.get("resume_at"),
                    "directory": directory,
                }

        if engine.get("cancelled"):
            await asyncio.to_thread(
                error_logger.log,
                "INFO",
                "run",
                "수집을 취소했습니다.",
                source_id=source_id,
                profile_id=profile_id,
                scope="source",
            )
            # 취소도 종료 상태다. 남겨 두면 UI 가 재시작 전까지 "수집 중"으로 표시한다.
            await asyncio.to_thread(_db_mark_cancelled, source_id)
            await asyncio.to_thread(
                _db_record_run,
                source_id,
                source,
                models.RUN_STATUS_CANCELLED,
                started_at,
                # 취소해도 그때까지 받은 파일은 디스크에 있다. 0 으로 적으면 실행별
                # 신규 합계가 실제 파일 수와 어긋난다(전에는 29개가 0 으로 남았다).
                new_files=_engine_new_files(engine),
                attempts=engine.get("attempts") or 0,
                profile_id=profile_id,
                reason="사용자 정지",
            )
            return {
                "id": source_id,
                "name": source.get("name"),
                "status": "cancelled",
                "directory": directory,
            }

        if engine.get("ok"):
            mtime = await asyncio.to_thread(utils.newest_file_mtime, directory)
            found = bool(engine.get("usage_delta"))
            was_stopped = not models.source_status_allows_collection(source.get("status"))
            marked = await asyncio.to_thread(_db_mark_success, source_id, mtime)
            success_marked["done"] = True
            # 실행 기록은 후처리(제목·색인·알림)보다 먼저 남긴다. 뒤에서 예외가 나도
            # 다운로드는 끝났으므로 타임라인에서 사라지면 안 된다.
            await asyncio.to_thread(
                _db_record_run,
                source_id,
                source,
                models.RUN_STATUS_OK,
                started_at,
                new_files=_engine_new_files(engine),
                attempts=engine.get("attempts") or 0,
                profile_id=(engine.get("profile") or {}).get("id") or profile_id,
            )
            # 자동 판정으로 멈춘 소스를 직접 수집해 성공했다 → 중지가 풀렸다는 것도 알린다.
            # 사람이 지정한 ENDED/DELETED 는 mark_source_success 가 건드리지 않으므로
            # 새 상태가 ACTIVE 일 때만 해제 알림을 보낸다.
            if was_stopped and (marked or {}).get("status") == models.SOURCE_STATUS_ACTIVE:
                await _notify(
                    "source_resume",
                    source_name=source.get("name") or ("소스 #%d" % source_id),
                    source_id=source_id,
                    message="수집이 성공해 자동 중지를 풀고 정상(수집)으로 되돌렸습니다.",
                )
            if SETTINGS.get("twitterCanonicalKeys", True):
                try:
                    await _refresh_twitter_identity(
                        source_id, directory, profile_id, group_id
                    )
                except Exception as exc:  # 핸들 갱신 실패가 수집을 막지 않도록
                    await asyncio.to_thread(
                        error_logger.log,
                        "WARN",
                        "run",
                        "핸들 갱신 실패: " + str(exc),
                        source_id=source_id,
                        profile_id=profile_id,
                        scope="source",
                    )
            learned =             await asyncio.to_thread(_record_learning, source_id, found, mtime)
            await asyncio.to_thread(_maybe_initial_backfill, source_id)
            try:
                await asyncio.to_thread(_apply_collected_title, source_id)
            except Exception as exc:  # 이름 갱신 실패가 수집을 막지 않도록
                error_logger.log(
                    "WARN",
                    "title",
                    "이름 갱신 실패: " + str(exc),
                    source_id=source_id,
                    scope="source",
                )
            if SETTINGS.get("recommendAutoIndex"):
                try:
                    await asyncio.to_thread(_index_source_posts, source_id)
                except Exception as exc:  # 인덱싱 실패가 수집을 막지 않도록
                    error_logger.log(
                        "WARN",
                        "recommend",
                        "게시물 인덱스 갱신 실패: " + str(exc),
                        source_id=source_id,
                        scope="source",
                    )
            if str((config or {}).get("alt_schedule") or "manual") == "on_run":
                await asyncio.to_thread(_run_alt_sync, "source", source_id, "both", False)
            await asyncio.to_thread(error_logger.auto_resolve_related, source_id)
            await asyncio.to_thread(
                error_logger.log,
                "SUCCESS",
                "run",
                "수집 완료 · 신규 %s개 · 시도 %s · 우회 %s" % (
                    engine.get("usage_delta", 0),
                    engine.get("attempts", 1),
                    len(engine.get("failovers") or []),
                ),
                source_id=source_id,
                profile_id=profile_id,
                folder_id=source.get("folder_id"),
                scope="source",
                context={
                    "usage_delta": engine.get("usage_delta", 0),
                    "attempts": engine.get("attempts"),
                    "profile": (engine.get("profile") or {}).get("name"),
                    "directory": directory,
                    "items_processed": progress["processed"],
                    "items_downloaded": progress["downloaded"],
                },
            )
            await _notify(
                "success",
                source_name=source.get("name") or ("소스 #%d" % source_id),
                source_id=source_id,
                message="%s · 신규 %d개%s"
                % (
                    source.get("url") or "",
                    int(engine.get("usage_delta") or 0),
                    " · " + directory if directory else "",
                ),
            )
            return {
                "id": source_id,
                "name": source.get("name"),
                "status": "done",
                "directory": directory,
                "date_after": date_after,
                "mtime": mtime.isoformat() if mtime else None,
                "profile": engine.get("profile"),
                "is_probe": engine.get("is_probe"),
                "attempts": engine.get("attempts"),
                "found_new": found,
                "ai_state": (learned or {}).get("ai_state"),
            }

        if engine.get("incomplete"):
            # 사이트·인증 문제가 아니라 상한(벽시계·정체)으로 실행이 끝난 경우.
            # 실패로 적으면 오류 패널·백오프·알림이 진짜 고장과 똑같이 붙는다.
            # 받은 파일은 이미 디스크에 있고 다음 주기가 정상 간격으로 이어받는다.
            incomplete_reason = error_logger.summarize_errors(engine.get("errors"))
            await asyncio.to_thread(_db_mark_incomplete, source_id)
            await asyncio.to_thread(
                _db_record_run,
                source_id,
                source,
                models.RUN_STATUS_INCOMPLETE,
                started_at,
                new_files=_engine_new_files(engine),
                attempts=engine.get("attempts") or 0,
                profile_id=(engine.get("profile") or {}).get("id") or profile_id,
                reason=incomplete_reason,
            )
            await asyncio.to_thread(
                error_logger.log,
                "WARN",
                "run",
                "수집 중단(미완료) · " + incomplete_reason,
                source_id=source_id,
                profile_id=profile_id,
                folder_id=source.get("folder_id"),
                scope="source",
                context={
                    "timed_out": bool(engine.get("timed_out")),
                    "stalled": bool(engine.get("stalled")),
                    "usage_delta": int(engine.get("usage_delta") or 0),
                    "items_processed": progress["processed"],
                    "directory": directory,
                },
                merge_open=True,
            )
            return {
                "id": source_id,
                "name": source.get("name"),
                "status": "incomplete",
                "directory": directory,
                "reason": incomplete_reason,
                "errors": engine.get("errors"),
            }

        await asyncio.to_thread(_db_mark_failure, source_id, engine.get("errors"))
        failure_category = error_logger.classify_category(engine.get("errors"))
        await asyncio.to_thread(
            _db_record_run,
            source_id,
            source,
            models.RUN_STATUS_ERROR,
            started_at,
            # 실패해도 도중에 받은 파일은 남는다. 0 으로 적으면 그 실행이 아무것도
            # 받지 않은 것처럼 보인다(차단으로 끊긴 디시 실행이 그랬다).
            new_files=_engine_new_files(engine),
            attempts=engine.get("attempts") or 0,
            profile_id=(engine.get("profile") or {}).get("id") or profile_id,
            reason=error_logger.summarize_errors(engine.get("errors")),
        )
        await asyncio.to_thread(_db_note_backoff, source_id, failure_category)
        if locked_resume_at:
            # 마지막 시도는 잠금 때문에 건너뛰었으므로, 다음 시도는 백오프가 아니라 잠금
            # 해제 시각에 맞춘다(잠금 중 재시도는 헛시도만 쌓는다).
            await asyncio.to_thread(_db_mark_skipped, source_id, locked_resume_at)
        # 원인별 ERROR 행은 mark_source_failure 가 이미 남겼다. 같은 실패를 ERROR 로
        # 한 번 더 쌓으면 오류 패널 숫자가 2배가 되므로, 실행 요약은 INFO(경과)로 남긴다.
        await asyncio.to_thread(
            error_logger.log,
            "INFO",
            "run",
            "수집 실패 · " + error_logger.summarize_errors(engine.get("errors")),
            source_id=source_id,
            profile_id=profile_id,
            folder_id=source.get("folder_id"),
            scope="source",
            context={
                "returncode": engine.get("returncode"),
                "attempts": engine.get("attempts"),
                "directory": directory,
            },
        )
        await _notify(
            "error",
            source_name=source.get("name") or ("소스 #%d" % source_id),
            source_id=source_id,
            message=error_logger.summarize_errors(engine.get("errors")),
        )
        await _refresh_identity_after_failure(
            source, engine, source_id, directory, profile_id, group_id
        )
        return {
            "id": source_id,
            "name": source.get("name"),
            "status": "error",
            "directory": directory,
            "date_after": date_after,
            "returncode": engine.get("returncode"),
            "errors": engine.get("errors"),
            "failovers": engine.get("failovers"),
        }
    except Exception as exc:
        if success_marked["done"]:
            # 수집 자체는 성공했고 후처리만 실패했다. 실패로 덮으면 성공한 런에
            # error 상태·백오프·오류 알림이 붙는다.
            await asyncio.to_thread(
                error_logger.log,
                "WARN",
                "run",
                "수집 후처리 실패(다운로드는 완료): " + str(exc),
                source_id=source_id,
                scope="source",
            )
            return {"id": source_id, "status": "done", "message": str(exc)}
        await asyncio.to_thread(_db_mark_failure, source_id, [{"code": None, "message": str(exc)}])
        await asyncio.to_thread(_db_note_backoff, source_id, "exception")
        await asyncio.to_thread(
            _db_record_run,
            source_id,
            source if isinstance(locals().get("source"), dict) else None,
            models.RUN_STATUS_ERROR,
            started_at,
            reason=str(exc),
        )
        # 원인은 mark_source_failure 가 ERROR 행으로 남겼다(위 실패 경로와 같은 규칙).
        await asyncio.to_thread(
            error_logger.log,
            "INFO",
            "run",
            "수집 예외 · " + str(exc),
            source_id=source_id,
            scope="source",
        )
        await _notify(
            "error",
            source_name=source.get("name") or ("소스 #%d" % source_id),
            source_id=source_id,
            message=str(exc),
        )
        return {"id": source_id, "status": "error", "message": str(exc)}
    finally:
        if acquired:
            sem.release()
        if site_acquired and site_sem is not None:
            site_sem.release()
            remaining = _site_active.get(site_key, 0) - 1
            if remaining > 0:
                _site_active[site_key] = remaining
            else:
                _site_active.pop(site_key, None)
        _active.discard(source_id)
        _cancel_tokens.pop(source_id, None)
        _running.discard(source_id)
        _progress.pop(source_id, None)


@app.get("/api/explorer/running")
def running_sources() -> dict:
    return {
        "running": sorted(_running),
        "stopping": sorted(
            source_id for source_id, token in _cancel_tokens.items() if token.cancelled
        ),
    }


@app.post("/api/sources/{source_id}/stop")
def stop_source(source_id: int, request: Request) -> dict:
    """실행 중인 수집을 취소한다(원격 제어의 핵심 동작)."""
    _require_scope(request, "control")
    if source_id not in _running:
        return {"ok": False, "reason": "not_running", "source_id": source_id}
    token = _cancel_tokens.get(source_id)
    if token is None:
        return {"ok": False, "reason": "not_cancellable", "source_id": source_id}
    token.cancel()
    error_logger.log(
        "INFO", "run", "수집 정지를 요청했습니다.", source_id=source_id, scope="source"
    )
    return {"ok": True, "source_id": source_id, "stopping": True}


# ---------------------------------------------------------------------------
# Logs (아이템/시스템 통합 로그 + 해결 시스템)
# ---------------------------------------------------------------------------


class LogResolvePayload(BaseModel):
    resolution: str | None = None


class LogClearPayload(BaseModel):
    level: str | None = None
    status: str | None = None
    source_id: int | None = None


class LogBulkResolvePayload(BaseModel):
    level: str | None = None
    category: str | None = None
    scope: str | None = None
    source_id: int | None = None
    folder_id: int | None = None
    profile_id: int | None = None
    q: str | None = None
    resolution: str | None = None
    dry_run: bool = False

    def filters(self) -> dict:
        return {
            "level": self.level,
            "category": self.category,
            "scope": self.scope,
            "source_id": self.source_id,
            "folder_id": self.folder_id,
            "profile_id": self.profile_id,
            "query": self.q,
        }


@app.get("/api/logs")
def list_logs(
    level: str | None = None,
    category: str | None = None,
    status: str | None = None,
    scope: str | None = None,
    source_id: int | None = None,
    folder_id: int | None = None,
    profile_id: int | None = None,
    q: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> dict:
    session = _session()
    try:
        result = models.list_logs(
            session,
            limit=limit,
            offset=offset,
            level=level,
            category=category,
            status=status,
            scope=scope,
            source_id=source_id,
            folder_id=folder_id,
            profile_id=profile_id,
            query=q,
        )
        items = result.get("items", [])
        total = result.get("total", 0)
        result["has_more"] = (offset + len(items)) < total
        return result
    finally:
        session.close()


@app.get("/api/logs/stats")
def log_stats() -> dict:
    session = _session()
    try:
        return models.log_stats(session)
    finally:
        session.close()


@app.post("/api/logs/resolve-bulk")
def resolve_logs_bulk(payload: LogBulkResolvePayload) -> dict:
    """조건에 맞는 미해결 로그를 일괄 해결 처리한다(휴지통 백업 포함)."""
    session = _session()
    try:
        filters = payload.filters()
        ids = models.open_log_ids(session, **filters)
        if payload.dry_run:
            return {"ok": True, "matched": len(ids), "resolved": 0, "dry_run": True}
        backup = None
        if ids:
            backup = _backup_delete("logs", [trash.snapshot_log_ids(session, ids)])
        count = models.resolve_logs(session, payload.resolution, **filters)
        result = {"ok": True, "matched": len(ids), "resolved": count}
        if backup:
            result["trash_id"] = backup["id"]
        return result
    finally:
        session.close()


@app.get("/api/logs/{log_id}")
def get_log(log_id: int) -> dict:
    session = _session()
    try:
        row = models.get_log(session, log_id)
        if row is None:
            raise HTTPException(status_code=404, detail="log not found")
        row["guide"] = error_logger.guide_for(row.get("category"), row.get("error_code"), row.get("message"))
        return row
    finally:
        session.close()


@app.post("/api/logs/{log_id}/resolve")
def resolve_log(log_id: int, payload: LogResolvePayload | None = None) -> dict:
    session = _session()
    try:
        row = models.resolve_log(
            session, log_id, payload.resolution if payload else None
        )
        if row is None:
            raise HTTPException(status_code=404, detail="log not found")
        return row
    finally:
        session.close()


@app.post("/api/logs/{log_id}/ignore")
def ignore_log(log_id: int, payload: LogResolvePayload | None = None) -> dict:
    session = _session()
    try:
        row = models.ignore_log(session, log_id, payload.resolution if payload else None)
        if row is None:
            raise HTTPException(status_code=404, detail="log not found")
        return row
    finally:
        session.close()


@app.post("/api/logs/{log_id}/retry")
async def retry_log(log_id: int) -> dict:
    session = _session()
    try:
        row = models.get_log(session, log_id)
    finally:
        session.close()
    if row is None:
        raise HTTPException(status_code=404, detail="log not found")
    if not row.get("source_id"):
        raise HTTPException(status_code=400, detail="연결된 소스가 없어 재시도할 수 없습니다.")
    return _start_collection([row["source_id"]])


@app.delete("/api/logs/{log_id}")
def delete_log(log_id: int, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        backup = _backup_delete("log", [trash.snapshot_log(session, log_id)])
        result = {"deleted": models.delete_log(session, log_id)}
        if backup:
            result["trash_id"] = backup["id"]
        return result
    finally:
        session.close()


@app.post("/api/logs/clear")
def clear_logs(payload: LogClearPayload, request: Request) -> dict:
    _require_scope(request, "manage")
    session = _session()
    try:
        snapshot = trash.snapshot_logs(
            session, level=payload.level, status=payload.status, source_id=payload.source_id
        )
        backup = _backup_delete("logs", [snapshot])
        count = models.clear_logs(
            session, level=payload.level, status=payload.status, source_id=payload.source_id
        )
        result = {"ok": True, "deleted": count}
        if backup:
            result["trash_id"] = backup["id"]
        return result
    finally:
        session.close()


@app.get("/api/trash")
def list_trash(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    _require_scope(request, "manage")
    # 목록과 함께 보관 정책·정리 후보 수를 준다. 화면이 "다음 정리에 지워질 항목"을
    # 표시하려면 백엔드와 같은 판정(trash.retention_plan)을 써야 한다.
    return trash.list_items(limit=limit)


@app.post("/api/trash/prune")
def prune_trash(request: Request, dry_run: bool = Query(default=False)) -> dict:
    """보관 정책을 지금 적용한다. `dry_run` 이면 지울 건수만 센다."""
    _require_scope(request, "manage")
    result = trash.prune(dry_run=dry_run)
    return {"ok": True, "dry_run": bool(dry_run), **result}


@app.post("/api/maintenance/prune-caches")
def prune_caches(request: Request) -> dict:
    """로컬 전용: 썸네일 캐시 + Chromium 브라우저 캐시 정리.

    쿠키·세션·로컬 스토리지·IndexedDB·Login Data 는 절대 삭제하지 않는다.
    """
    _require_local_client(request)
    thumb_result = storage_gc.prune_thumbnails(THUMBNAIL_DIR)
    data_dir = os.path.join(utils.project_root(), "data")
    browser_result = storage_gc.prune_browser_caches(data_dir)
    return {
        "ok": True,
        "thumbnails": thumb_result,
        "browser_caches": browser_result,
    }


@app.post("/api/trash/{trash_id}/restore")
def restore_trash(trash_id: str, request: Request) -> dict:
    _require_scope(request, "manage")
    try:
        return {"ok": True, **trash.restore(trash_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc) else 400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail="복원 실패: %s" % exc)


@app.delete("/api/trash/{trash_id}")
def delete_trash(trash_id: str, request: Request) -> dict:
    _require_scope(request, "manage")
    try:
        return {"ok": trash.delete(trash_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class RecommendRefreshPayload(BaseModel):
    source_id: int | None = None
    # 디렉터리가 바뀌지 않았어도 다시 훑는다(색인 행을 손으로 지웠거나, 진단할 때).
    force: bool = False


@app.get("/api/recommendations")
def recommendations(
    days: int | None = None,
    site: str = "",
    q: str = "",
    limit: int = 24,
    include_sensitive: int | None = None,
) -> dict:
    """최근글 / 인기글 / 드문 업로더 종합."""
    days_value = int(days if days is not None else (SETTINGS.get("recommendRangeDays") or 0) or 0)
    include = (
        bool(SETTINGS.get("recommendIncludeSensitive"))
        if include_sensitive is None
        else bool(include_sensitive)
    )
    limit = max(1, min(int(limit or 24), 100))
    weights = post_index.weights_from_settings(SETTINGS)
    site_value = (site or "").strip() or None
    query_value = (q or "").strip() or None
    session = _session()
    try:
        # 섹션마다 같은 기간 창을 다시 스캔하지 않는다(예전: 5~6회 전체 스캔, 2.8초).
        window = post_index.window_rows(session, days_value, site_value, include, query_value)
        # 폴더 이름 조회(쿼리 2회)와 행별 반응 점수도 섹션들이 한 번씩만 쓴다.
        meta_map = post_index.source_meta_map(session)
        engagement = post_index.engagement_getter(weights)
        return {
            "days": days_value,
            "site": site_value,
            "query": query_value,
            "limit": limit,
            "recent": post_index.section_recent(
                session, days_value, limit, site_value, include, query_value, weights,
                rows=window, meta_map=meta_map, engagement=engagement,
            ),
            "fresh_drops": post_index.section_fresh_drops(
                session, days_value, min(limit, 8), site_value, include, query_value, weights,
                rows=window, meta_map=meta_map, engagement=engagement,
            ),
            "popular": post_index.section_popular(
                session,
                days_value,
                limit,
                SETTINGS.get("recommendMinEngagement") or 0,
                site_value,
                include,
                query_value,
                weights,
                window=window,
                meta_map=meta_map,
                engagement=engagement,
            ),
            "rare_uploaders": post_index.section_rare_uploaders(
                session,
                days_value,
                12,
                SETTINGS.get("recommendRareMaxPosts") or 0,
                SETTINGS.get("recommendRareMinGapHours") or 0,
                site_value,
                include,
                query_value,
                weights,
                rows=window,
                meta_map=meta_map,
                engagement=engagement,
            ),
            "collections": post_index.section_collections(
                session,
                days_value,
                8,
                10,
                site_value,
                include,
                query_value,
                weights,
                rows=window,
                meta_map=meta_map,
                engagement=engagement,
            ),
            "sites": post_index.site_options(session),
            "stats": post_index.stats(session, days_value),
            "generated_at": datetime.now().isoformat(),
        }
    finally:
        session.close()


@app.get("/api/recommendations/status")
def recommendations_status() -> dict:
    session = _session()
    try:
        return post_index.stats(session, int(SETTINGS.get("recommendRangeDays") or 0))
    finally:
        session.close()


@app.post("/api/recommendations/refresh")
def recommendations_refresh(payload: RecommendRefreshPayload | None = None) -> dict:
    """게시물 인덱스를 (재)구축한다. source_id 지정 시 해당 소스만.

    디렉터리 스캔은 세션 밖에서, 쓰기만 소스별 짧은 세션에서 한다(전체 재색인이
    커넥션 하나를 수 분간 쥐어 풀을 고갈시키던 경로).
    """
    payload = payload or RecommendRefreshPayload()
    session = _session()
    try:
        if payload.source_id:
            source = models.get_source(session, int(payload.source_id))
            sources = [source] if source is not None else []
        else:
            sources = models.list_all_sources(session)
    finally:
        session.close()
    if payload.source_id and not sources:
        raise HTTPException(status_code=404, detail="source not found")
    result = post_index.refresh_sources(sources, force=bool(payload.force))
    error_logger.log(
        "INFO",
        "recommend",
        "게시물 인덱스 갱신",
        scope="system",
        context={"created": result.get("created"), "updated": result.get("updated")},
    )
    return {"ok": True, "result": result, "stats": recommendations_status()}


@app.get("/api/favicon")
def site_favicon(url: str, refresh: int = 0) -> FileResponse:
    """소스 URL 의 사이트 파비콘(브라우저 탭 아이콘)을 캐시해 서빙한다.

    디스크에 이미 있는 파일(호스트 캐시 또는 번들 아이콘)을 **즉시** 내려주고, 더 선명한
    아이콘은 `_warm_favicon` 이 백그라운드에서 받아 다음 요청부터 쓴다 — 아이콘 때문에
    요청이 네트워크를 기다리지 않는다. 아무것도 없을 때만 그 자리에서 한 번 받아보고,
    그래도 없으면 404(프론트는 글자 배지로 폴백). 번들이 더 고해상도면 번들을 쓴다.
    """
    picked = _favicon_pick(url)
    if picked:
        _warm_favicon(url, refresh=bool(refresh))
        return _favicon_file_response(*picked)
    path = favicons.ensure(url, refresh=bool(refresh))
    if not path:
        raise HTTPException(status_code=404, detail="favicon not found")
    return _favicon_file_response(path, path == _bundled_icon_path(url))


def _post_media_row(post_row_id: int) -> dict:
    """게시물 인덱스 행에서 미디어 목록 표시에 필요한 값만 읽는다."""
    session = _session()
    try:
        row = session.get(models.PostIndex, post_row_id)
        if row is None:
            raise HTTPException(status_code=404, detail="post not found")
        return {
            "source_id": row.source_id,
            "media_rel": row.media_rel,
            "post_id": row.post_id or "",
            "media_count": int(row.media_count or 0),
            "site": row.site or "",
            "uploader": row.uploader_name or row.uploader_key or "",
            "title": row.title or "",
            "post_url": row.post_url or "",
        }
    finally:
        session.close()


def _post_media_entries(meta: dict) -> list[dict]:
    """게시물 하나의 미디어 rel 목록.

    색인은 대표 파일만 저장하므로 형제는 ``post_index.media_rels_of_post`` 가 조회 시점에
    파일명으로 다시 묶는다. 묶인 결과가 없으면(동영상·``[RESCUED]`` 이동) 대표 파일만 남는다.
    """
    representative = meta.get("media_rel")
    if not representative:
        return []
    directory = _source_directory(meta["source_id"]) if meta.get("source_id") else None
    entries = post_index.media_rels_of_post(
        directory, meta.get("post_id"), representative
    )
    # 형제를 못 찾으면 대표 파일 rel 문자열 하나만 돌아온다.
    return [
        entry
        if isinstance(entry, dict)
        else {"rel": entry, "name": os.path.basename(str(entry)), "num": 0}
        for entry in entries
        if entry
    ]


def _serve_post_media_file(directory: str, rel: str, request: Request, full: int) -> FileResponse:
    """게시물 미디어 파일 응답. 로컬이면 원본, 외부 접속은 축소본(full=1 이면 원본)."""
    abs_path = os.path.realpath(os.path.join(directory, rel))
    base = os.path.realpath(directory)
    if abs_path != base and not abs_path.startswith(base + os.sep):
        raise HTTPException(status_code=403, detail="forbidden")
    if not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="media not found")
    media_type = mimetypes.guess_type(abs_path)[0] or "application/octet-stream"
    serve_path = abs_path
    if not full:
        thumb = ensure_thumbnail(abs_path, os.path.getmtime(abs_path))
        if thumb:
            serve_path = thumb
            media_type = "image/jpeg"
    return FileResponse(
        serve_path,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=300"},
    )


@app.get("/api/posts/{post_row_id}/thumbnail")
def post_thumbnail(post_row_id: int, request: Request, full: int = 0) -> FileResponse:
    """인덱스된 게시물의 대표 미디어를 서빙(외부 접속은 축소본)."""
    meta = _post_media_row(post_row_id)
    source_id = meta["source_id"]
    media_rel = meta["media_rel"]
    directory = _source_directory(source_id) if source_id else None
    if not directory or not media_rel:
        raise HTTPException(status_code=404, detail="media not found")
    if not utils.is_image_file(media_rel):
        # 동영상이 대표 미디어인 글(디시 동영상 첨부)은 원본 mp4 를 <img> 로 보내면 엑박이
        # 남는다. 수집할 때 받아 둔 포스터(`.metadata/posters`)가 있으면 그것을 쓰고,
        # 없으면(트위터 동영상처럼 포스터를 안 주는 사이트) 404 로 비워 빈 타일로 둔다.
        poster = dcinside.find_poster(directory, media_rel)
        if not poster:
            raise HTTPException(status_code=404, detail="no thumbnail for video")
        return _serve_post_media_file(
            directory, os.path.relpath(poster, directory), request, full
        )
    return _serve_post_media_file(directory, media_rel, request, full)


@app.get("/api/posts/{post_row_id}/media")
def post_media_list(post_row_id: int) -> dict:
    """게시물의 미디어 목록 — 여러 장인 게시물을 넘겨보기 위한 목록.

    길이가 1이면 단일 미디어 게시물이다. ``media_count`` 는 색인 값(동영상 포함)이고
    ``items`` 는 이미지로 서빙 가능한 것만 담는다.
    """
    meta = _post_media_row(post_row_id)
    entries = _post_media_entries(meta)
    return {
        "id": post_row_id,
        "post_id": meta["post_id"],
        "site": meta["site"],
        "uploader": meta["uploader"],
        "title": meta["title"],
        "post_url": meta["post_url"],
        "media_count": meta["media_count"],
        "count": len(entries),
        "items": [
            {
                "index": index,
                "name": entry.get("name") or os.path.basename(str(entry.get("rel") or "")),
                "url": "/api/posts/%d/media/%d" % (post_row_id, index),
            }
            for index, entry in enumerate(entries)
        ],
    }


@app.get("/api/posts/{post_row_id}/media/{index}")
def post_media_file(
    post_row_id: int, index: int, request: Request, full: int = 0
) -> FileResponse:
    """게시물의 n번째 미디어 파일."""
    meta = _post_media_row(post_row_id)
    entries = _post_media_entries(meta)
    if index < 0 or index >= len(entries):
        raise HTTPException(status_code=404, detail="media not found")
    source_id = meta["source_id"]
    directory = _source_directory(source_id) if source_id else None
    rel = entries[index].get("rel")
    if not directory or not rel:
        raise HTTPException(status_code=404, detail="media not found")
    return _serve_post_media_file(directory, rel, request, full)


@app.get("/api/browse/media/{post_row_id}")
def browse_media_file(post_row_id: int, request: Request, full: int = 0) -> FileResponse:
    """browse 용 대표 미디어를 `PostIndex.media_rel` 그대로 서빙한다.

    기존 `/api/posts/{id}/media/{index}` 는 이미지 전용 grouping 을 사용하므로,
    혼합 미디어 게시물의 대표 파일이 동영상일 때 다른 형제를 반환할 수 있다.
    이 경로는 기존 grouping 없이 대표 파일만 서빙한다.
    """
    meta = _post_media_row(post_row_id)
    source_id = meta["source_id"]
    media_rel = meta["media_rel"]
    directory = _source_directory(source_id) if source_id else None
    if not directory or not media_rel:
        raise HTTPException(status_code=404, detail="media not found")
    return _serve_post_media_file(directory, media_rel, request, full)


# ------------------------------------------------------------ 글 본문·댓글 뷰어
# 수집기가 남기는 `.metadata/posts/<갤러리>-<번호>.json` 을 그대로 보여 준다. 색인
# (post_index)은 미디어에서 파생되므로 이미지 없는 글이 빠진다 — 뷰어는 기록 파일을 쓴다.


def _post_record_target(source_id: int, post_id: str | None = None) -> dict:
    """뷰어 조회용 소스 1건. 기록 폴더가 없거나 그 글이 없으면 404."""
    session = _session()
    try:
        targets = post_view.source_targets(session, source_id)
    finally:
        session.close()
    if not targets:
        raise HTTPException(status_code=404, detail="그 소스에는 본문·댓글 기록 폴더가 없습니다")
    target = targets[0]
    if post_id is not None and not post_view.find_record(target, post_id):
        raise HTTPException(status_code=404, detail="게시물 기록이 없습니다")
    return target


@app.get("/api/post-records")
def list_post_records(
    source_id: int | None = None, q: str | None = None, limit: int = 50, offset: int = 0
) -> dict:
    """본문·댓글 기록 목록(게시일 최신순). ``q`` 는 제목·본문·작성자·댓글을 훑는다."""
    session = _session()
    try:
        targets = post_view.source_targets(session, source_id)
    finally:
        session.close()
    return post_view.list_records(targets, query=q or "", limit=limit, offset=offset)


@app.get("/api/post-records/{source_id}/{post_id}")
def get_post_record(source_id: int, post_id: str) -> dict:
    """게시물 1건의 본문·댓글·미디어 목록."""
    target = _post_record_target(source_id, post_id)
    record = post_view.record_detail(target, post_id)
    if record is None:
        raise HTTPException(status_code=404, detail="게시물 기록이 없습니다")
    base = "/api/post-records/%d/%s/media" % (int(source_id), record["post_id"])
    record["media"] = [
        {"index": entry["index"], "name": entry["name"], "url": "%s/%d" % (base, entry["index"])}
        for entry in record["media"]
    ]
    return record


@app.get("/api/post-records/{source_id}/{post_id}/media/{index}")
def post_record_media(
    source_id: int, post_id: str, index: int, request: Request, full: int = 0
) -> FileResponse:
    """기록에 딸린 로컬 미디어 파일(외부 접속은 축소본)."""
    target = _post_record_target(source_id, post_id)
    entries = post_view.post_media(target, post_id)
    if index < 0 or index >= len(entries):
        raise HTTPException(status_code=404, detail="media not found")
    return _serve_post_media_file(target["directory"], entries[index]["rel"], request, full)


# ------------------------------------------------------------ 독립 열람(/browse) Phase 1
# `/posts` 뷰어와 병행 유지. Phase 1 은 dcinside 의 목록·상세만 정규화하고, 미디어 서빙은
# 기존 `/api/post-records*/{index}` 엔드포인트를 그대로 재사용한다.

@app.get("/api/browse/sites")
def browse_sites() -> dict:
    """열람 페이지용 사이트 목록(레이아웃·지원 여부·건수). supported 가 맨 위다."""
    session = _session()
    try:
        return browse.list_sites(session)
    finally:
        session.close()


@app.get("/api/browse/posts")
def browse_posts(
    site: str | None = None,
    sites: str | None = None,
    source_id: int | None = None,
    q: str | None = None,
    tag: str | None = None,
    sort: str = "latest",
    seed: str | None = None,
    limit: int = 50,
    offset: int = 0,
    only: str | None = None,
) -> dict:
    """열람 페이지용 글 목록. `tag` 는 평면 태그의 대소문자 무시 정확히 일치 필터(q 와 AND).

    `site` 는 단일 사이트, `sites` 는 쉼표 구분 다중 사이트를 받는다.
    둘 다 들어오면 합집합으로 정규화한다.
    `seed` 는 `foryou`·`random` 정렬의 결정적 시드다. 비어 있으면 서버가 생성한다.
    `only` 는 피드백 필터(`liked`/`bookmarked`/`hidden`)다.
    """
    session = _session()
    try:
        return browse.list_posts(
            session,
            site=site,
            sites=sites,
            source_id=source_id,
            q=q or "",
            tag=tag or "",
            sort=sort,
            seed=seed,
            offset=max(0, int(offset)),
            limit=max(1, min(100, int(limit))),
            only=only,
        )
    finally:
        session.close()


@app.post("/api/browse/feedback")
def browse_feedback(payload: dict) -> dict:
    """게시물 피드백(좋아요·북마크·숨김)을 생성/갱신/삭제한다.

    Body: `{site, post_id, source_id?, liked?, bookmarked?, hidden?, tags?}`.
    세 플래그가 모두 false 가 되면 DB 행을 삭제한다.
    """
    site = str(payload.get("site") or "").strip()
    post_id = str(payload.get("post_id") or "").strip()
    if not site or not post_id:
        raise HTTPException(status_code=400, detail="site와 post_id는 필수입니다")
    source_id = payload.get("source_id")
    if source_id is not None:
        try:
            source_id = int(source_id)
        except (TypeError, ValueError):
            source_id = None
    tags = payload.get("tags")
    if tags is not None and not isinstance(tags, list):
        tags = None
    session = _session()
    try:
        return browse.set_feedback(
            session,
            site=site,
            post_id=post_id,
            source_id=source_id,
            liked=payload.get("liked"),
            bookmarked=payload.get("bookmarked"),
            hidden=payload.get("hidden"),
            tags=tags,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        session.close()


@app.get("/api/browse/taste")
def browse_taste() -> dict:
    """취향 학습 요약(좋아요·북마크·숨김 카운트, 상위 소스·태그·사이트)."""
    session = _session()
    try:
        return browse.get_taste_summary(session)
    finally:
        session.close()


@app.get("/api/browse/post/{source_id}/{post_id}")
def browse_post(source_id: int, post_id: str) -> dict:
    """열람 페이지용 글 1건. 미디어 URL 은 기존 `/api/post-records` 서빙을 재사용한다."""
    session = _session()
    try:
        record = browse.get_post(session, source_id, post_id)
    finally:
        session.close()
    if record is None:
        raise HTTPException(status_code=404, detail="게시물 기록이 없습니다")
    return record



# ============================================================ 피어 동기화 (peer)
# 두 LAFhvst 인스턴스가 같은 소스(site/key)의 아카이브를 비교해 서로의 공백을
# HTTP 로 주고받는다. 피어 API(/api/peer/*) 는 토큰 헤더로 인증하고,
# 설정/실행 API 는 로컬(loopback) 클라이언트만 호출할 수 있다.
_PEER_STATE: dict = {"running": False, "progress": {}, "report": None}


def _peer_node_id() -> str:
    node_id = str(SETTINGS.get("peerNodeId") or "").strip()
    if not node_id:
        node_id = uuid.uuid4().hex[:12]
        SETTINGS["peerNodeId"] = node_id
        models.update_app_settings({"peerNodeId": node_id})
    return node_id


def _peer_node_name() -> str:
    return str(SETTINGS.get("peerNodeName") or "").strip() or socket.gethostname()


def _peer_node_url(request: Request | None = None) -> str:
    """상대가 나에게 접속할 때 쓸 주소(설정 우선, 없으면 LAN 주소 추정)."""
    configured = str(SETTINGS.get("peerNodeUrl") or "").strip()
    if configured:
        try:
            return peer_sync.normalize_base_url(configured)
        except peer_sync.PeerError:
            pass
    port = 17363
    if request is not None and request.url.port:
        port = request.url.port
    addresses = utils.local_ipv4_addresses()
    host = addresses[0] if addresses else "127.0.0.1"
    return "http://%s:%s" % (host, port)


def _peer_node_info(request: Request | None = None) -> dict:
    return {
        "node_id": _peer_node_id(),
        "name": _peer_node_name(),
        "url": _peer_node_url(request),
        "version": updater.current_version(),
    }


def _has_friends() -> bool:
    session = _session()
    try:
        return bool(session.execute(select(models.Friend)).scalars().first())
    finally:
        session.close()


def _owner_token() -> str:
    return str(SETTINGS.get("peerToken") or "")


def _peer_auth(request: Request) -> dict:
    """토큰 헤더로 호출자를 판별한다(소유자 또는 친구). 실패 시 401/403.

    반환: ``{"role","friend","permissions"}`` — permissions 는 **내가 그 호출자에게**
    허용한 범위다.
    """
    if not _owner_token() and not _has_friends():
        raise HTTPException(
            status_code=403,
            detail="피어 API 가 비활성화되어 있습니다. 설정에서 토큰을 만들거나 친구를 추가하세요.",
        )
    provided = request.headers.get(peer_sync.TOKEN_HEADER) or ""
    session = _session()
    try:
        caller = friends.resolve_caller(session, provided, _owner_token())
        if caller["role"] is None:
            raise HTTPException(status_code=401, detail="피어 토큰이 올바르지 않습니다.")
        if caller["role"] == "friend" and caller["friend"] is not None:
            friends.touch_seen(session, caller["friend"])
        return caller
    finally:
        session.close()


def _require_permission(caller: dict, key: str) -> None:
    if caller.get("role") == "owner":
        return
    if not (caller.get("permissions") or {}).get(key):
        label = friends.PERMISSION_LABELS.get(key, key)
        raise HTTPException(status_code=403, detail="친구가 허용하지 않은 기능입니다: " + label)


def _peer_find_source(session, site: str, key: str) -> dict | None:
    return peer_sync.find_local_source(session, site, key)


def _peer_normalize_nodes(raw) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        try:
            url = peer_sync.normalize_base_url(item.get("url"))
        except peer_sync.PeerError:
            continue
        node_id = str(item.get("id") or "").strip()
        if not node_id or node_id in seen:
            node_id = uuid.uuid4().hex[:8]
        seen.add(node_id)
        result.append(
            {
                "id": node_id,
                "name": str(item.get("name") or url).strip() or url,
                "url": url,
                "token": str(item.get("token") or ""),
                "enabled": bool(item.get("enabled", True)),
            }
        )
    return result


def _peer_find_node(node_id) -> dict | None:
    if not node_id:
        return None
    for node in SETTINGS.get("peerNodes") or []:
        if str(node.get("id")) == str(node_id):
            return node
    return None


def _peer_config_payload(request: Request) -> dict:
    port = request.url.port or 17363
    peers = [
        {
            "id": node.get("id"),
            "name": node.get("name"),
            "url": node.get("url"),
            "token": node.get("token") or "",
            "enabled": bool(node.get("enabled", True)),
        }
        for node in SETTINGS.get("peerNodes") or []
    ]
    return {
        "enabled": bool(_owner_token()),
        "token": _owner_token(),
        "node_id": _peer_node_id(),
        "name": _peer_node_name(),
        "node_url": str(SETTINGS.get("peerNodeUrl") or ""),
        "urls": ["http://%s:%s" % (ip, port) for ip in utils.local_ipv4_addresses()],
        "local_url": str(request.base_url).rstrip("/"),
        "nodes": peers,
        "verify": bool(SETTINGS.get("peerVerify", True)),
        "overwrite": bool(SETTINGS.get("peerOverwrite", False)),
        "conflict": _sync_conflict(),
        "adopt": _sync_adopt(),
        "auto_sync": bool(SETTINGS.get("peerAutoSync", False)),
        "auto_sync_hours": float(SETTINGS.get("peerAutoSyncHours") or 6),
        "sync_alt": bool(SETTINGS.get("peerSyncAlt", True)),
        "last_sync_at": SETTINGS.get("peerLastSyncAt") or "",
        "running": bool(_PEER_STATE.get("running")),
        "progress": _PEER_STATE.get("progress") or {},
        "report": _PEER_STATE.get("report"),
    }


def _peer_alt_configured(config) -> bool:
    if not isinstance(config, dict):
        return False
    for key in ("alt_paths", "cmb_paths", "alt_mode", "cmb_mode", "alt_schedule", "cmb_schedule"):
        if config.get(key):
            return True
    return False


def _peer_after_source(site: str, key: str, directory: str, entry: dict) -> None:
    """수신/송신 후처리: 게시물 인덱스 갱신 + (설정 시) 대체경로 재동기화."""
    source_id = None
    config = {}
    session = _session()
    try:
        item = _peer_find_source(session, site, key)
        if item is not None:
            source = session.get(models.Source, item["id"])
            if source is not None:
                source_id = source.id
                config = models._load_json(source.config)
    finally:
        session.close()
    if source_id is None:
        return
    _index_source_posts(source_id)
    if not SETTINGS.get("peerSyncAlt", True) or not _peer_alt_configured(config):
        return
    try:
        _run_alt_sync("source", source_id, "both", False)
    except Exception:
        pass


def _peer_run_sync(nodes: list[dict], options: dict, progress, should_stop=None) -> dict:
    reports = []
    for node in nodes:
        if should_stop is not None and should_stop():
            break
        reports.append(
            peer_sync.sync_peer(
                node,
                options,
                progress=progress,
                on_source_done=_peer_after_source,
                should_stop=should_stop,
            )
        )
    moment = datetime.now().isoformat(timespec="seconds")
    SETTINGS["peerLastSyncAt"] = moment
    models.update_app_settings({"peerLastSyncAt": moment})
    for report in reports:
        peer_id = str((report.get("peer") or {}).get("id") or "")
        if peer_id.startswith("friend:"):
            try:
                friend_id = peer_id.split(":", 1)[1]
                _touch_friend_synced(friend_id)
                _store_friend_report(friend_id, report)
            except Exception:
                pass
    summary = {"at": moment, "reports": reports}
    _PEER_STATE["report"] = summary
    return summary


def _peer_start_sync(nodes: list[dict], options: dict) -> dict:
    if _PEER_STATE.get("running"):
        return {"ok": False, "error": "이미 동기화가 실행 중입니다."}
    selected = [node for node in nodes if node.get("enabled", True)]
    if not selected:
        return {"ok": False, "error": "활성화된 피어가 없습니다."}
    options = dict(options or {})
    options.setdefault("verify", bool(SETTINGS.get("peerVerify", True)))
    if not str(options.get("conflict") or "").strip():
        legacy = options.get("overwrite")
        options["conflict"] = (
            _sync_conflict()
            if legacy is None
            else peer_sync.normalize_conflict(None, bool(legacy))
        )
    options.pop("overwrite", None)
    if options.get("adopt") is None:
        options["adopt"] = _sync_adopt()
    _PEER_STATE["running"] = True
    _PEER_STATE["stop_requested"] = False
    _PEER_STATE["progress"] = {"phase": "starting", "message": "동기화 준비", "done": 0, "total": len(selected)}

    def progress(event: dict) -> None:
        _PEER_STATE["progress"] = dict(event or {})

    async def runner() -> None:
        try:
            await asyncio.to_thread(
                _peer_run_sync,
                selected,
                options,
                progress,
                lambda: bool(_PEER_STATE.get("stop_requested")),
            )
        except Exception as exc:  # pragma: no cover - 방어적
            _PEER_STATE["report"] = {"at": datetime.now().isoformat(timespec="seconds"), "error": str(exc)}
        finally:
            _PEER_STATE["running"] = False
            _PEER_STATE["stop_requested"] = False
            _PEER_STATE["progress"] = {"phase": "idle", "message": ""}

    asyncio.create_task(runner())
    return {"ok": True, "started": True, "nodes": [node.get("id") for node in selected]}


async def _peer_scheduler_tick() -> None:
    """자동 동기화: 설정된 주기가 지났으면 활성 피어와 동기화한다."""
    if not SETTINGS.get("peerAutoSync"):
        return
    if _PEER_STATE.get("running"):
        return
    nodes = [node for node in SETTINGS.get("peerNodes") or [] if node.get("enabled", True)]
    if not nodes:
        return
    hours = float(SETTINGS.get("peerAutoSyncHours") or 6)
    last_raw = str(SETTINGS.get("peerLastSyncAt") or "")
    if last_raw:
        try:
            last = datetime.fromisoformat(last_raw)
            if (datetime.now() - last).total_seconds() < max(0.25, hours) * 3600:
                return
        except ValueError:
            pass
    _peer_start_sync(nodes, {"verify": bool(SETTINGS.get("peerVerify", True))})


# ---- 피어 API (상대 인스턴스가 호출) --------------------------------------
@app.get("/api/peer/ping")
def peer_ping(request: Request) -> dict:
    caller = _peer_auth(request)
    return {
        "ok": True,
        "app": "LAFhvst",
        "version": updater.current_version(),
        "name": _peer_node_name(),
        "node_id": _peer_node_id(),
        "role": caller.get("role"),
        "allows": caller.get("permissions") or {},
    }


@app.get("/api/peer/sources")
def peer_sources(request: Request) -> dict:
    caller = _peer_auth(request)
    _require_permission(caller, "share_sources")
    session = _session()
    try:
        items = peer_sync.local_sources(session)
    finally:
        session.close()
    return {
        "sources": [
            {
                "site": item["site"],
                "key": item["key"],
                "name": item["name"],
                "url": item.get("url") or "",
                "exists": bool(item.get("exists")),
            }
            for item in items
            if item["site"] and item["key"]
        ]
    }


@app.get("/api/peer/manifest")
def peer_manifest(request: Request, site: str = Query(...), key: str = Query("")) -> dict:
    caller = _peer_auth(request)
    _require_permission(caller, "share_sources")
    session = _session()
    try:
        item = _peer_find_source(session, site, key)
    finally:
        session.close()
    if item is None:
        raise HTTPException(status_code=404, detail="소스를 찾을 수 없습니다: %s:%s" % (site, key))
    return peer_sync.build_manifest(item["directory"], item["site"], item["key"], item["name"])


@app.get("/api/peer/file")
def peer_file(
    request: Request,
    site: str = Query(...),
    key: str = Query(""),
    rel: str = Query(...),
) -> FileResponse:
    caller = _peer_auth(request)
    _require_permission(caller, "share_files")
    session = _session()
    try:
        item = _peer_find_source(session, site, key)
    finally:
        session.close()
    if item is None:
        raise HTTPException(status_code=404, detail="소스를 찾을 수 없습니다: %s:%s" % (site, key))
    path = peer_sync.safe_join(item["directory"], rel)
    if path is None or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다.")
    size = os.path.getsize(path)
    sha1 = peer_sync.sha1_file_cached(path)
    return FileResponse(
        path,
        media_type="application/octet-stream",
        headers={peer_sync.SHA1_HEADER: sha1, peer_sync.SIZE_HEADER: str(size)},
    )


def _peer_receive_target(site: str, key: str, rel: str) -> str:
    session = _session()
    try:
        item = _peer_find_source(session, site, key)
    finally:
        session.close()
    if item is None:
        raise HTTPException(status_code=404, detail="소스를 찾을 수 없습니다: %s:%s" % (site, key))
    target = peer_sync.safe_join(item["directory"], rel)
    if target is None:
        raise HTTPException(status_code=400, detail="잘못된 상대경로입니다: " + str(rel))
    return target


def _peer_remove_quiet(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


@app.get("/api/peer/resume")
def peer_resume(
    request: Request,
    site: str = Query(...),
    key: str = Query(""),
    rel: str = Query(...),
    size: int = Query(0),
    sha1: str = Query(""),
) -> dict:
    """이어 올리기 상태: 상대가 이미 받아 둔 바이트 수를 알려준다."""
    caller = _peer_auth(request)
    _require_permission(caller, "allow_upload")
    target = _peer_receive_target(site, key, rel)
    want = int(size or 0)
    if want and os.path.isfile(target) and os.path.getsize(target) == want:
        if not sha1 or peer_sync.sha1_file_cached(target) == str(sha1).strip().lower():
            return {"ok": True, "offset": want, "done": True}
    part = peer_sync.upload_part_path(target, sha1)
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if want and have > want:
        # 부분 파일이 원본보다 크다 = 다른 내용이거나 깨졌다.
        have = 0
    return {"ok": True, "offset": have, "done": False}


@app.post("/api/peer/file", status_code=201)
async def peer_receive(
    request: Request,
    site: str = Query(...),
    key: str = Query(""),
    rel: str = Query(...),
    sha1: str = Query(""),
    size: int = Query(0),
    offset: int = Query(0),
) -> dict:
    caller = _peer_auth(request)
    _require_permission(caller, "allow_upload")
    if not peer_sync.is_allowed_upload_rel(rel):
        raise HTTPException(status_code=400, detail="허용되지 않는 파일 형식입니다.")
    if size and int(size) > peer_sync.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="파일 크기가 제한을 초과했습니다.")
    target = await asyncio.to_thread(_peer_receive_target, site, key, rel)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    temp = peer_sync.upload_part_path(target, sha1)
    start = 0
    digest = hashlib.sha1()
    if offset:
        have = os.path.getsize(temp) if os.path.isfile(temp) else 0
        if have != int(offset):
            raise HTTPException(
                status_code=409, detail="이어 올리기 위치 불일치(%s != %s)" % (have, offset)
            )
        start = peer_sync._seed_digest(digest, temp)
    written = start
    too_large = False
    try:
        with open(temp, "ab" if start else "wb") as handle:
            async for chunk in request.stream():
                if not chunk:
                    continue
                handle.write(chunk)
                digest.update(chunk)
                written += len(chunk)
                if written > peer_sync.MAX_UPLOAD_BYTES:
                    too_large = True
                    break
    except Exception as exc:
        # 남은 부분은 지우지 않는다 — 다음 시도에서 이어 올린다(PART_MAX_AGE 후 정리).
        raise HTTPException(status_code=500, detail="수신 실패: %s" % exc)
    if too_large:
        _peer_remove_quiet(temp)
        raise HTTPException(status_code=413, detail="파일 크기가 제한을 초과했습니다.")
    if size and int(size) != written:
        _peer_remove_quiet(temp)
        raise HTTPException(status_code=400, detail="크기 불일치(%s != %s)" % (written, size))
    actual = digest.hexdigest()
    if sha1 and actual.lower() != sha1.strip().lower():
        _peer_remove_quiet(temp)
        raise HTTPException(status_code=400, detail="무결성 검증 실패(sha1)")
    try:
        os.replace(temp, target)
    except OSError as exc:
        _peer_remove_quiet(temp)
        raise HTTPException(status_code=500, detail="저장 실패: %s" % exc)
    return {"ok": True, "rel": rel, "size": written, "sha1": actual, "resumed": bool(start)}


# ---- 로컬 설정/실행 API (loopback 전용) -----------------------------------
@app.get("/api/peer/config")
def peer_config(request: Request) -> dict:
    _require_local_client(request)
    return _peer_config_payload(request)


@app.post("/api/peer/config")
def peer_config_save(request: Request, payload: PeerConfigPayload) -> dict:
    _require_local_client(request)
    updates: dict = {}
    if payload.token is not None:
        updates["peerToken"] = payload.token.strip()
    if payload.name is not None:
        updates["peerNodeName"] = payload.name.strip()
    if payload.node_url is not None:
        url = payload.node_url.strip()
        updates["peerNodeUrl"] = peer_sync.normalize_base_url(url) if url else ""
    if payload.nodes is not None:
        updates["peerNodes"] = _peer_normalize_nodes(
            [item.model_dump() for item in payload.nodes]
        )
    if payload.verify is not None:
        updates["peerVerify"] = bool(payload.verify)
    if payload.overwrite is not None:
        updates.update(_conflict_updates("pull" if payload.overwrite else "skip"))
    if payload.conflict is not None and str(payload.conflict).strip():
        updates.update(_conflict_updates(payload.conflict))
    if payload.adopt is not None:
        updates["peerAdoptRemote"] = bool(payload.adopt)
    if payload.auto_sync is not None:
        updates["peerAutoSync"] = bool(payload.auto_sync)
    if payload.auto_sync_hours is not None:
        updates["peerAutoSyncHours"] = max(0.25, float(payload.auto_sync_hours))
    if payload.sync_alt is not None:
        updates["peerSyncAlt"] = bool(payload.sync_alt)
    if updates:
        SETTINGS.update(updates)
        models.update_app_settings(updates)
    return _peer_config_payload(request)


@app.post("/api/peer/token/regenerate")
def peer_token_regenerate(request: Request) -> dict:
    _require_local_client(request)
    token = uuid.uuid4().hex + uuid.uuid4().hex[:8]
    SETTINGS["peerToken"] = token
    models.update_app_settings({"peerToken": token})
    return _peer_config_payload(request)


@app.post("/api/peer/test")
async def peer_test(request: Request, payload: PeerNodeIdPayload) -> dict:
    _require_local_client(request)
    node = _peer_find_node(payload.node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="피어를 찾을 수 없습니다.")
    try:
        info = await asyncio.to_thread(
            peer_sync.PeerClient(node.get("url"), node.get("token"), timeout=10.0).ping
        )
    except peer_sync.PeerError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "name": info.get("name"),
        "version": info.get("version"),
        "node_id": info.get("node_id"),
    }


@app.post("/api/peer/sync")
async def peer_sync_run(request: Request, payload: PeerSyncPayload) -> dict:
    _require_local_client(request)
    if payload.node_id:
        node = _peer_find_node(payload.node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="피어를 찾을 수 없습니다.")
        nodes = [node]
    else:
        nodes = list(SETTINGS.get("peerNodes") or [])
    options = {
        "conflict": payload.conflict,
        "adopt": payload.adopt,
        "sites": payload.sites,
    }
    if not str(options.get("conflict") or "").strip() and payload.overwrite is not None:
        options["conflict"] = peer_sync.normalize_conflict(None, bool(payload.overwrite))
    if payload.dry_run:
        options["dry_run"] = True
        if not str(options.get("conflict") or "").strip():
            options["conflict"] = _sync_conflict()
        if options.get("adopt") is None:
            options["adopt"] = _sync_adopt()
        reports = await asyncio.to_thread(_peer_preview, nodes, options)
        return {"ok": True, "dry_run": True, "reports": reports}
    result = _peer_start_sync(nodes, options)
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("error"))
    return result


def _peer_preview(nodes: list[dict], options: dict) -> list[dict]:
    reports = []
    for node in nodes:
        if not node.get("enabled", True):
            continue
        reports.append(peer_sync.sync_peer(node, options))
    return reports


@app.get("/api/peer/status")
def peer_status(request: Request) -> dict:
    _require_local_client(request)
    return {
        "running": bool(_PEER_STATE.get("running")),
        "stopping": bool(_PEER_STATE.get("stop_requested")),
        "progress": _PEER_STATE.get("progress") or {},
        "report": _PEER_STATE.get("report"),
        "last_sync_at": SETTINGS.get("peerLastSyncAt") or "",
    }


@app.post("/api/peer/sync/stop")
def peer_sync_stop(request: Request) -> dict:
    """수동(피어 목록) 동기화도 같은 방식으로 멈춘다 — 파일 경계에서 중단."""
    _require_local_client(request)
    if not _PEER_STATE.get("running"):
        return {"ok": False, "stopping": False, "error": "실행 중인 동기화가 없습니다."}
    _PEER_STATE["stop_requested"] = True
    return {"ok": True, "stopping": True}


# ============================================================ 친구 (friends)
# 초대 링크 → 요청 → 수락 핸드셰이크로 성립한 친구끼리 접속 상태·소스 현황을 공유하고
# 자료를 주고받거나(공백 채우기) 수집을 요청할 수 있다.
_FRIEND_STATE: dict = {"presence": {}, "inflight": {}, "tasks": set()}


def _friend_defaults() -> tuple[str, str]:
    return (
        json.dumps(friends.DEFAULT_PERMISSIONS, ensure_ascii=False),
        json.dumps(friends.DEFAULT_OPTIONS, ensure_ascii=False),
    )


def _friend_row(friend_id) -> "models.Friend | None":
    session = _session()
    try:
        return friends.find_friend(session, friend_id)
    finally:
        session.close()


def _friend_next_sync(friend) -> str:
    """다음 자동 동기화 예정 시각(자동 동기화가 꺼져 있으면 빈 문자열)."""
    if not SETTINGS.get("friendAutoSync", False):
        return ""
    options = friends.normalize_options(models._load_json(friend.options))
    if not options.get("auto_sync"):
        return ""
    last = models._naive(friend.last_sync_at)
    hours = max(0.25, float(options.get("auto_hours") or 6))
    if last is None:
        return datetime.now().isoformat(timespec="seconds")
    return (last + timedelta(hours=hours)).isoformat(timespec="seconds")


def _friend_local_dict(friend) -> dict:
    """로컬 UI 전용(토큰 포함)."""
    data = friends.friend_to_dict(friend, _FRIEND_STATE["presence"].get(friend.id))
    data["last_report"] = _friend_report(friend.id)
    data["next_auto_sync"] = _friend_next_sync(friend)
    data["gaps_sites"] = _friend_gaps_sites(friend.id)
    return data


def _friend_node(friend) -> dict:
    return {
        "id": "friend:%d" % friend.id,
        "name": friend.name or friend.url or ("friend-%d" % friend.id),
        "url": friend.url,
        "token": friend.their_token or "",
        "enabled": True,
    }


def _friend_call_dict(friend) -> dict:
    return {"id": friend.id, "name": friend.name, "url": friend.url, "their_token": friend.their_token or ""}


def _peer_state_payload() -> dict:
    return {
        "running": bool(_PEER_STATE.get("running")),
        "stopping": bool(_PEER_STATE.get("stop_requested")),
        "progress": _PEER_STATE.get("progress") or {},
        "report": _PEER_STATE.get("report"),
        "last_sync_at": SETTINGS.get("peerLastSyncAt") or "",
    }


def _touch_friend_synced(friend_id) -> None:
    session = _session()
    try:
        row = session.get(models.Friend, int(friend_id))
        if row is not None:
            row.last_sync_at = models._now()
            session.commit()
    except Exception:
        pass
    finally:
        session.close()


_FRIEND_REPORT_KEY = "friendReport:%d"


def _store_friend_report(friend_id, report: dict) -> None:
    """친구 동기화 결과 요약을 남긴다(친구 카드에서 최근 결과를 보여주기 위함).

    전체 보고서는 크기가 커서 설정에 넣지 않고, 사람이 판단할 숫자만 요약한다.
    """
    totals = (report or {}).get("totals") or {}
    errors = (report or {}).get("errors") or []
    key = _FRIEND_REPORT_KEY % int(friend_id)
    summary = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "ok": bool((report or {}).get("ok")),
        "pull": int(totals.get("pull") or 0),
        "push": int(totals.get("push") or 0),
        "conflicts": int(totals.get("conflicts") or 0),
        "resumed": int(totals.get("resumed") or 0),
        "skipped": int(totals.get("skipped") or 0),
        "cancelled": bool((report or {}).get("cancelled")),
        "cleaned": int(totals.get("cleaned") or 0),
        "bytes": int(totals.get("bytes") or 0),
        "errors": len(errors),
        "error": str(errors[0])[:200] if errors else "",
        "adopted": len((report or {}).get("adopted") or []),
        "adopt_disabled": str((report or {}).get("adopt_disabled") or ""),
    }
    SETTINGS[key] = summary
    try:
        models.update_app_settings({key: summary})
    except Exception:
        pass


def _friend_report(friend_id) -> dict | None:
    value = SETTINGS.get(_FRIEND_REPORT_KEY % int(friend_id))
    return value if isinstance(value, dict) and value else None


_FRIEND_GAPS_KEY = "friendGaps:%d"


def _friend_gaps_sites(friend_id) -> list[str]:
    """마지막으로 비교한 소스 필터(빈 목록 = 전체 소스)."""
    value = SETTINGS.get(_FRIEND_GAPS_KEY % int(friend_id))
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item).strip()]


def _store_friend_gaps(friend_id, sites) -> None:
    key = _FRIEND_GAPS_KEY % int(friend_id)
    value = [str(item) for item in (sites or []) if str(item).strip()]
    if SETTINGS.get(key) == value:
        return
    SETTINGS[key] = value
    try:
        models.update_app_settings({key: value})
    except Exception:
        pass


def _caller_label(caller: dict) -> str:
    if caller.get("role") == "owner":
        return "소유자"
    friend = caller.get("friend")
    if friend is None:
        return "알 수 없음"
    return friend.name or friend.node_id or friend.url or "친구"


# ---- 접속 상태(프레즌스) ------------------------------------------------
def _refresh_friend_presence(friend_id) -> dict:
    """친구 한 명의 접속 상태를 확인한다(블로킹, to_thread 로 호출)."""
    friend = _friend_row(friend_id)
    if friend is None:
        return {}
    payload = _friend_call_dict(friend)
    entry: dict = {
        "online": False,
        "hidden": False,
        "error": None,
        "status": {},
        "allows": {},
        "node": {},
        "token_invalid": False,
    }
    try:
        data = friends.fetch_status(payload)
        entry["online"] = True
        entry["hidden"] = bool(data.get("hidden"))
        entry["status"] = data.get("status") or {}
        entry["allows"] = data.get("allows") or {}
        entry["node"] = data.get("node") or {}
        entry["error"] = None
    except friends.PeerError as exc:
        status = getattr(exc, "status", None)
        entry["online"] = status in (401, 403)
        entry["hidden"] = status in (401, 403)
        # 401 은 상대가 내 토큰을 더 이상 모른다는 뜻(토큰 재발급·친구 삭제)이다.
        # "공유를 껐다"와 구분해야 사용자가 재초대라는 조치를 할 수 있다.
        entry["token_invalid"] = status == 401
        entry["error"] = str(exc)
    except Exception as exc:  # pragma: no cover - 방어적
        entry["error"] = str(exc)
    entry["checked_at"] = time.time()
    _FRIEND_STATE["presence"][friend_id] = entry
    session = _session()
    try:
        row = session.get(models.Friend, friend_id)
        if row is not None:
            if entry["online"]:
                row.last_seen = models._now()
            row.last_error = entry["error"]
            row.last_status = json.dumps(entry, ensure_ascii=False)
            session.commit()
    except Exception:
        pass
    finally:
        session.close()
    return entry


async def _presence_now(friend_id) -> dict:
    """필요할 때 즉시 확인하는 접속 상태(캐시가 신선하면 그대로 사용)."""
    cached = _FRIEND_STATE["presence"].get(friend_id) or {}
    if friends.presence_is_fresh(cached.get("checked_at") or 0):
        return cached
    return await asyncio.to_thread(_refresh_friend_presence, friend_id)


async def _kick_presence(friend_ids, force: bool = False, wait_seconds: float = 0.0) -> None:
    inflight = _FRIEND_STATE["inflight"]
    pending = []
    for friend_id in friend_ids:
        cached = _FRIEND_STATE["presence"].get(friend_id) or {}
        if not force and friends.presence_is_fresh(cached.get("checked_at") or 0):
            continue
        existing = inflight.get(friend_id)
        if existing is not None and not existing.done():
            pending.append(existing)
            continue

        async def worker(target=friend_id):
            try:
                await asyncio.to_thread(_refresh_friend_presence, target)
            except Exception:
                pass
            finally:
                _FRIEND_STATE["inflight"].pop(target, None)

        task = asyncio.create_task(worker())
        inflight[friend_id] = task
        _FRIEND_STATE["tasks"].add(task)
        task.add_done_callback(_FRIEND_STATE["tasks"].discard)
        pending.append(task)
    if pending and wait_seconds:
        await asyncio.wait(pending, timeout=wait_seconds)


def _all_friend_ids() -> list[int]:
    session = _session()
    try:
        return [row.id for row in session.execute(select(models.Friend)).scalars().all()]
    finally:
        session.close()


async def _friend_scheduler_tick() -> None:
    """주기 작업: 접속 상태 갱신 + 친구별 자동 동기화."""
    ids = await asyncio.to_thread(_all_friend_ids)
    if not ids:
        return
    if SETTINGS.get("friendPresenceEnabled", True):
        await _kick_presence(ids)
    if not SETTINGS.get("friendAutoSync", False):
        return
    for friend_id in ids:
        friend = await asyncio.to_thread(_friend_row, friend_id)
        if friend is None:
            continue
        options = friends.normalize_options(models._load_json(friend.options))
        if not options.get("auto_sync"):
            continue
        last = models._naive(friend.last_sync_at)
        hours = float(options.get("auto_hours") or 6)
        if last is not None and (datetime.now() - last).total_seconds() < max(0.25, hours) * 3600:
            continue
        await _friend_start_sync(friend_id, {}, auto=True)


# --- 과거 재조회 감사(원격 소실 감지) --------------------------------------
# 감사는 수집의 여유분만 쓴다. 그래서 수집 큐가 비어 있을 때만, 슬롯을 짧게만
# 기다려 잡고, 잡히지 않으면 이번 틱을 건너뛴다(수집을 절대 밀어내지 않는다).
_AUDIT_RUNNING: set[int] = set()
_AUDIT_LAST: dict = {}
# 후보 목록 회전 위치. 예산이 없어 defer 되는 소스가 앞자리를 계속 차지하면 그 뒤
# 소스가 영영 실행되지 않는다(틱당 1건만 실행하므로). 틱마다 시작 자리를 민다.
_AUDIT_POS = 0


def _source_site_key(source_id: int) -> str:
    session = _session()
    try:
        source = session.get(models.Source, int(source_id))
        if source is None:
            return ""
        return str(source.site or "").strip().lower()
    finally:
        session.close()


async def _audit_tick() -> None:
    """감사 1건을 실행한다(조건이 안 되면 아무것도 하지 않는다)."""
    global _AUDIT_POS
    if not SETTINGS.get("auditEnabled", True):
        return
    if _active or _running or _AUDIT_RUNNING:
        return
    candidates = await asyncio.to_thread(post_audit.due_source_ids, 20, SETTINGS, _AUDIT_POS)
    if not candidates:
        return
    sem = _collect_semaphore()
    tried = 0
    for source_id in candidates:
        tried += 1
        site = await asyncio.to_thread(_source_site_key, source_id)
        limit = _site_limit(site)
        if limit and _site_active.get(site, 0) >= limit:
            continue
        site_sem = _site_semaphore(site)
        site_acquired = False
        global_acquired = False
        try:
            if site_sem is not None:
                try:
                    await asyncio.wait_for(site_sem.acquire(), timeout=0.5)
                    site_acquired = True
                except asyncio.TimeoutError:
                    continue
            try:
                await asyncio.wait_for(sem.acquire(), timeout=0.5)
                global_acquired = True
            except asyncio.TimeoutError:
                continue
            if site_acquired:
                _site_active[site] = _site_active.get(site, 0) + 1
            _AUDIT_RUNNING.add(source_id)
            result = await post_audit.run_source(source_id, trigger="scheduler")
            _AUDIT_LAST.clear()
            _AUDIT_LAST.update(result or {})
            _AUDIT_LAST["at"] = datetime.now().isoformat(timespec="seconds")
        except Exception as exc:  # 감사 실패가 수집/스케줄러를 막지 않는다
            _AUDIT_LAST.clear()
            _AUDIT_LAST.update(
                {
                    "source_id": source_id,
                    "status": "error",
                    "error": str(exc)[:200],
                    "at": datetime.now().isoformat(timespec="seconds"),
                }
            )
        finally:
            _AUDIT_RUNNING.discard(source_id)
            if site_acquired:
                _site_active[site] = max(0, _site_active.get(site, 0) - 1)
                site_sem.release()
            if global_acquired:
                sem.release()
        break
    _AUDIT_POS += max(1, tried)


def _audit_status() -> dict:
    return {
        "enabled": bool(SETTINGS.get("auditEnabled", True)),
        "budgetShare": post_audit.audit_settings(SETTINGS)["auditBudgetShare"],
        "headCount": post_audit.audit_settings(SETTINGS)["auditHeadCount"],
        "sweepCount": post_audit.audit_settings(SETTINGS)["auditSweepCount"],
        "running": sorted(_AUDIT_RUNNING),
        "last": dict(_AUDIT_LAST),
    }



def _sync_verify() -> bool:
    return bool(SETTINGS.get("peerVerify", True))

def _sync_conflict(value=None) -> str:
    """충돌 처리 정책(``skip``/``pull``/``push``).

    명시 값이 없으면 전역 설정을 따르고, ``peerConflict`` 가 없는 예전 설정은
    ``peerOverwrite`` 플래그로 해석한다.
    """
    if value is not None and str(value).strip():
        return peer_sync.normalize_conflict(value)
    stored = str(SETTINGS.get("peerConflict") or "").strip()
    if stored:
        return peer_sync.normalize_conflict(stored)
    return peer_sync.normalize_conflict(None, bool(SETTINGS.get("peerOverwrite", False)))


def _conflict_updates(value) -> dict:
    """정책 저장 시 예전 ``peerOverwrite`` 플래그도 함께 맞춘다."""
    policy = peer_sync.normalize_conflict(value, bool(SETTINGS.get("peerOverwrite", False)))
    return {"peerConflict": policy, "peerOverwrite": policy == "pull"}


def _sync_adopt() -> bool:
    return bool(SETTINGS.get("peerAdoptRemote", False))


def _friend_sync_flags(friend_id) -> dict:
    """친구의 접속 상태/권한으로부터 동기화 방향을 결정한다."""
    presence = _FRIEND_STATE["presence"].get(friend_id) or {}
    online = bool(presence.get("online"))
    hidden = bool(presence.get("hidden"))
    allows = presence.get("allows") or {} if online and not hidden else {}
    return {
        "online": online,
        "hidden": hidden,
        "allows": allows,
        "token_invalid": bool(presence.get("token_invalid")),
        "pull": bool(allows.get("share_files")),
        "push": bool(allows.get("allow_upload")),
        "error": presence.get("error"),
    }


def _friend_unreachable_text(flags: dict) -> str:
    """친구에게 닿지 못한 이유를 사용자가 조치할 수 있는 문장으로 만든다."""
    if flags.get("token_invalid"):
        return "친구가 내 토큰을 인식하지 못합니다. 다시 초대/수락해 주세요."
    return "상대 접속 상태를 확인할 수 없습니다. " + (flags.get("error") or "")


async def _friend_start_sync(friend_id: int, payload: dict, auto: bool = False) -> dict:
    friend = await asyncio.to_thread(_friend_row, friend_id)
    if friend is None:
        return {"ok": False, "error": "친구를 찾을 수 없습니다."}
    if not friend.their_token:
        return {"ok": False, "error": "친구 토큰이 없습니다. 다시 초대/수락해 주세요."}
    await _presence_now(friend_id)
    flags = _friend_sync_flags(friend_id)
    if not flags["online"] or flags["hidden"]:
        return {"ok": False, "error": _friend_unreachable_text(flags)}
    pull = payload.get("pull")
    push = payload.get("push")
    if pull is None:
        pull = flags["pull"]
    if push is None:
        push = flags["push"]
    if not pull and not push:
        return {"ok": False, "error": "상대가 자료 공유를 허용하지 않았습니다."}
    options = {
        "conflict": payload.get("conflict"),
        "adopt": payload.get("adopt"),
        "overwrite": payload.get("overwrite"),
        "sites": payload.get("sites"),
        "pull": bool(pull),
        "push": bool(push),
    }
    if auto:
        # 자동 동기화는 내 소스 목록을 바꾸지 않는다(소스 편입은 수동 실행 전용).
        options["adopt"] = False
        options["auto"] = True
    result = _peer_start_sync([_friend_node(friend)], options)
    if not result.get("ok"):
        return result
    result["flags"] = {"pull": bool(pull), "push": bool(push)}
    return result


# ---- 친구 API (상대 인스턴스가 호출) -------------------------------------
@app.post("/api/friend/request")
async def friend_request_incoming(payload: FriendRequestPayload) -> dict:
    """초대받은 쪽 → 초대한 쪽: 친구 요청 등록(초대 시크릿으로 검증)."""
    node = payload.node or FriendNodeInfo()
    if not payload.secret or not node.node_id:
        raise HTTPException(status_code=400, detail="잘못된 친구 요청입니다.")
    try:
        url = peer_sync.normalize_base_url(node.url)
    except peer_sync.PeerError as exc:
        raise HTTPException(status_code=400, detail="상대 주소가 올바르지 않습니다: %s" % exc)
    if not node.token:
        raise HTTPException(status_code=400, detail="상대 토큰이 없습니다.")
    session = _session()
    try:
        if friends.find_friend_by_node(session, node.node_id) is not None:
            return {"ok": True, "status": "already_friends", "node": _peer_node_info()}
        retried = (
            session.execute(
                select(models.FriendRequest).where(
                    models.FriendRequest.direction == "in",
                    models.FriendRequest.status == "pending",
                    models.FriendRequest.node_id == node.node_id,
                    models.FriendRequest.secret == str(payload.secret),
                )
            )
            .scalars()
            .first()
        )
        if retried is not None:
            # 응답이 유실돼 같은 요청이 다시 온 경우: 초대는 이미 소모됐지만 결과는
            # 그대로 pending 이다. 새 요청을 만들지 않고 같은 요청을 돌려준다.
            return {
                "ok": True,
                "status": "pending",
                "request_id": retried.id,
                "node": _peer_node_info(),
                "retry": True,
            }
        invites = friends.load_invites(SETTINGS)
        match = None
        for item in invites:
            if item.get("used_by"):
                continue
            if float(item.get("exp") or 0) <= time.time():
                continue
            if hmac.compare_digest(str(item.get("secret") or ""), str(payload.secret)):
                match = item
                break
        if match is None:
            raise HTTPException(status_code=403, detail="초대가 만료되었거나 유효하지 않습니다.")
        pending = (
            session.execute(
                select(models.FriendRequest).where(
                    models.FriendRequest.direction == "in",
                    models.FriendRequest.status == "pending",
                    models.FriendRequest.node_id == node.node_id,
                )
            )
            .scalars()
            .all()
        )
        for row in pending:
            row.status = "replaced"
            row.resolved_at = models._now()
        row = models.FriendRequest(
            direction="in",
            status="pending",
            secret=payload.secret,
            request_token=payload.request_token or friends.new_secret(),
            node_id=node.node_id,
            name=node.name or url,
            url=url,
            token=node.token,
            memo=(payload.memo or "")[:500] or None,
        )
        session.add(row)
        match["used_by"] = node.node_id
        match["used_at"] = time.time()
        SETTINGS["friendInvites"] = friends.fresh_invites(invites)
        models.update_app_settings({"friendInvites": SETTINGS["friendInvites"]})
        session.commit()
        error_logger.log(
            "INFO", "friend",
            "친구 요청 도착: %s (%s)" % (row.name, url),
            scope="system",
            context={"node_id": node.node_id, "url": url},
        )
        return {"ok": True, "status": "pending", "request_id": row.id, "node": _peer_node_info()}
    finally:
        session.close()


@app.post("/api/friend/accept")
async def friend_accept_incoming(payload: FriendAcceptPayload) -> dict:
    """초대한 쪽 → 초대받은 쪽: 수락 통보(요청 토큰으로 검증)."""
    node = payload.node or FriendNodeInfo()
    token = str(payload.request_token or "")
    if not token or not node.token or not node.node_id:
        raise HTTPException(status_code=400, detail="잘못된 수락 응답입니다.")
    try:
        url = peer_sync.normalize_base_url(node.url)
    except peer_sync.PeerError as exc:
        raise HTTPException(status_code=400, detail="상대 주소가 올바르지 않습니다: %s" % exc)
    session = _session()
    try:
        row = (
            session.execute(
                select(models.FriendRequest).where(
                    models.FriendRequest.direction == "out",
                    models.FriendRequest.status == "pending",
                    models.FriendRequest.request_token == token,
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            done = (
                session.execute(
                    select(models.FriendRequest).where(
                        models.FriendRequest.direction == "out",
                        models.FriendRequest.status == "accepted",
                        models.FriendRequest.request_token == token,
                    )
                )
                .scalars()
                .first()
            )
            if done is None:
                raise HTTPException(status_code=403, detail="요청 토큰이 유효하지 않습니다.")
            # 응답이 유실돼 같은 수락 통보가 다시 온 경우: 이미 성립한 친구를 알려준다.
            return {
                "ok": True,
                "friend_id": done.friend_id,
                "node": _peer_node_info(),
                "existing": True,
                "retry": True,
            }
        existing = friends.find_friend_by_node(session, node.node_id)
        if existing is not None:
            existing.url = url
            existing.their_token = node.token
            existing.name = existing.name or node.name or url
            row.status = "accepted"
            row.resolved_at = models._now()
            row.friend_id = existing.id
            session.commit()
            return {"ok": True, "friend_id": existing.id, "node": _peer_node_info(), "existing": True}
        permissions, options = _friend_defaults()
        friend = models.Friend(
            node_id=node.node_id,
            name=node.name or url,
            url=url,
            my_token=row.token or friends.new_secret(),
            their_token=node.token,
            permissions=permissions,
            options=options,
        )
        session.add(friend)
        session.flush()
        row.status = "accepted"
        row.resolved_at = models._now()
        row.friend_id = friend.id
        session.commit()
        error_logger.log(
            "SUCCESS", "friend",
            "친구 수락 완료: %s (%s)" % (friend.name, url),
            scope="system",
            context={"node_id": node.node_id},
        )
        return {"ok": True, "friend_id": friend.id, "node": _peer_node_info()}
    finally:
        session.close()


@app.post("/api/friend/remove")
def friend_remove_incoming(request: Request, payload: FriendRemovePayload) -> dict:
    """상대가 나를 친구에서 제거했다고 알려온 경우."""
    caller = _peer_auth(request)
    who = caller.get("friend")
    node_id = (who.node_id if who is not None else "") or str(payload.node_id or "")
    if not node_id:
        raise HTTPException(status_code=400, detail="상대 노드를 알 수 없습니다.")
    session = _session()
    try:
        friend = friends.find_friend_by_node(session, node_id)
        if friend is None:
            return {"ok": True, "removed": False}
        session.delete(friend)
        session.commit()
        _FRIEND_STATE["presence"].pop(friend.id, None)
        return {"ok": True, "removed": True}
    finally:
        session.close()


@app.get("/api/friend/status")
def friend_status_incoming(request: Request) -> dict:
    """친구에게 내 접속 상태와 내가 허용한 범위를 알려준다."""
    caller = _peer_auth(request)
    node = _peer_node_info(request)
    allows = caller.get("permissions") or {}
    if caller.get("role") == "friend" and not allows.get("share_status"):
        return {"ok": True, "hidden": True, "node": {"node_id": node["node_id"], "name": node["name"]}}
    session = _session()
    try:
        source_count = len(peer_sync.local_sources(session))
    finally:
        session.close()
    return {
        "ok": True,
        "hidden": False,
        "node": node,
        "allows": allows,
        "status": {
            "running": sorted(_running),
            "running_count": len(_running),
            "scheduler": scheduler.is_running(),
            "sources": source_count,
            "last_sync_at": SETTINGS.get("peerLastSyncAt") or "",
            "peer_running": bool(_PEER_STATE.get("running")),
        },
    }


@app.post("/api/friend/collect")
async def friend_collect_incoming(request: Request, payload: FriendCollectPayload) -> dict:
    """친구가 "지금 이 소스/URL을 수집해 달라"고 요청한 경우."""
    caller = _peer_auth(request)
    _require_permission(caller, "allow_requests")
    who = _caller_label(caller)
    site = (payload.site or "").strip()
    key = str(payload.key or "").strip()
    url = (payload.url or "").strip()
    note = (payload.message or "").strip()[:300]

    if site and key:
        session = _session()
        try:
            item = _peer_find_source(session, site, key)
        finally:
            session.close()
        if item is None:
            raise HTTPException(status_code=404, detail="해당 소스를 찾을 수 없습니다: %s:%s" % (site, key))
        result = _start_collection([item["id"]])
        error_logger.log(
            "INFO", "friend",
            "%s 님의 수집 요청: %s (%s:%s)%s" % (who, item["name"], site, key, (" · " + note) if note else ""),
            source_id=item["id"], scope="system",
        )
        return {
            "ok": True,
            "queued": int(result.get("queued") or 0),
            "source": {"site": item["site"], "key": item["key"], "name": item["name"]},
        }

    if url:
        directory = _quick_download_directory(QuickDownloadPayload(url=url, folder_id=payload.folder_id))

        async def runner() -> None:
            try:
                options = await asyncio.to_thread(_quick_download_options, QuickDownloadPayload(url=url))
                await asyncio.to_thread(utils.ensure_dir, directory)
                outcome = await gdl_executor.run_gdl(
                    url, directory, options=options,
                    metadata_yaml=bool(models.item_gdl_defaults().get("metadata_yaml")),
                )
                error_logger.log(
                    "SUCCESS" if outcome.get("ok") else "ERROR",
                    "friend",
                    "%s 님의 수집 요청(URL) %s · %s" % (who, url, directory),
                    scope="system",
                    context={"url": url, "errors": outcome.get("errors")},
                )
                try:
                    resolved = site_url.resolve(url) or {}
                except Exception:
                    resolved = {}
                site_name = str(resolved.get("site") or "").strip()
                key_value = str(resolved.get("key") or "").strip()
                if site_name and key_value:
                    session = _session()
                    try:
                        item = _peer_find_source(session, site_name, key_value)
                    finally:
                        session.close()
                    if item is not None:
                        await asyncio.to_thread(_index_source_posts, item["id"])
            except Exception as exc:  # pragma: no cover - 환경 의존
                error_logger.log("ERROR", "friend", "%s 님의 수집 요청 실패: %s" % (who, exc), scope="system")

        task = asyncio.create_task(runner())
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        error_logger.log(
            "INFO", "friend",
            "%s 님의 수집 요청(URL): %s → %s%s" % (who, url, directory, (" · " + note) if note else ""),
            scope="system",
        )
        return {"ok": True, "queued": 1, "directory": directory, "mode": "url"}

    raise HTTPException(status_code=400, detail="site+key 또는 url 이 필요합니다.")


# ---- 친구 관리 API (loopback 전용) --------------------------------------
@app.post("/api/friends/settings")
def friends_settings(request: Request, payload: FriendSettingsPayload) -> dict:
    """친구 페이지 전역 설정(접속 상태 공유, 자동 동기화, 내 주소 등)."""
    _require_local_client(request)
    updates: dict = {}
    if payload.presence_enabled is not None:
        updates["friendPresenceEnabled"] = bool(payload.presence_enabled)
    if payload.auto_sync is not None:
        updates["friendAutoSync"] = bool(payload.auto_sync)
    if payload.verify is not None:
        updates["peerVerify"] = bool(payload.verify)
    if payload.overwrite is not None:
        updates.update(_conflict_updates("pull" if payload.overwrite else "skip"))
    if payload.conflict is not None and str(payload.conflict).strip():
        updates.update(_conflict_updates(payload.conflict))
    if payload.adopt is not None:
        updates["peerAdoptRemote"] = bool(payload.adopt)
    if payload.sync_alt is not None:
        updates["peerSyncAlt"] = bool(payload.sync_alt)
    if payload.name is not None and payload.name.strip():
        updates["peerNodeName"] = payload.name.strip()
    if payload.node_url is not None:
        text = payload.node_url.strip()
        updates["peerNodeUrl"] = peer_sync.normalize_base_url(text) if text else ""
    if updates:
        SETTINGS.update(updates)
        models.update_app_settings(updates)
    return {
        "ok": True,
        "settings": {
            "presence_enabled": bool(SETTINGS.get("friendPresenceEnabled", True)),
            "auto_sync": bool(SETTINGS.get("friendAutoSync", False)),
            "verify": bool(SETTINGS.get("peerVerify", True)),
            "overwrite": bool(SETTINGS.get("peerOverwrite", False)),
            "conflict": _sync_conflict(),
            "adopt": _sync_adopt(),
            "sync_alt": bool(SETTINGS.get("peerSyncAlt", True)),
            "node_url": str(SETTINGS.get("peerNodeUrl") or ""),
            "name": _peer_node_name(),
        },
    }


@app.get("/api/friends")
def friends_overview(request: Request) -> dict:
    _require_local_client(request)
    port = request.url.port or 17363
    session = _session()
    try:
        rows = session.execute(select(models.Friend)).scalars().all()
        friend_list = [_friend_local_dict(row) for row in rows]
        requests = (
            session.execute(
                select(models.FriendRequest)
                .where(models.FriendRequest.status.in_(("pending", "accepted", "rejected")))
                .order_by(models.FriendRequest.id.desc())
                .limit(30)
            )
            .scalars()
            .all()
        )
        request_list = [friends.request_to_dict(row) for row in requests]
    finally:
        session.close()
    return {
        "node": {
            **_peer_node_info(request),
            "urls": ["http://%s:%s" % (ip, port) for ip in utils.local_ipv4_addresses()],
            "local_url": str(request.base_url).rstrip("/"),
            "port": port,
        },
        "permissions_meta": [
            {"key": key, "label": friends.PERMISSION_LABELS[key]} for key in friends.PERMISSION_KEYS
        ],
        "friends": friend_list,
        "requests": request_list,
        "invites": [friends.invite_to_dict(item, port) for item in friends.fresh_invites(friends.load_invites(SETTINGS))],
        "sync": _peer_state_payload(),
        "settings": {
            "presence_enabled": bool(SETTINGS.get("friendPresenceEnabled", True)),
            "auto_sync": bool(SETTINGS.get("friendAutoSync", False)),
            "verify": bool(SETTINGS.get("peerVerify", True)),
            "overwrite": bool(SETTINGS.get("peerOverwrite", False)),
            "conflict": _sync_conflict(),
            "adopt": _sync_adopt(),
            "sync_alt": bool(SETTINGS.get("peerSyncAlt", True)),
            "node_url": str(SETTINGS.get("peerNodeUrl") or ""),
        },
    }


@app.post("/api/friends/invite")
def friends_invite(request: Request, payload: FriendInvitePayload) -> dict:
    _require_local_client(request)
    hours = float(payload.hours or friends.DEFAULT_INVITE_HOURS)
    node = _peer_node_info(request)
    entry, code = friends.build_invite(node, request.url.port or 17363, hours, (payload.memo or "").strip())
    entry["code"] = code
    entry["created_at"] = time.time()
    invites = friends.fresh_invites(friends.load_invites(SETTINGS)) + [entry]
    SETTINGS["friendInvites"] = invites
    models.update_app_settings({"friendInvites": invites})
    info = friends.invite_to_dict(entry, request.url.port or 17363)
    return {"ok": True, **info, "node": node}


@app.post("/api/friends/invite/revoke")
def friends_invite_revoke(request: Request, payload: FriendInviteCodePayload) -> dict:
    _require_local_client(request)
    code = str(payload.code or "").strip()
    invites = [item for item in friends.load_invites(SETTINGS) if str(item.get("code") or "") != code]
    SETTINGS["friendInvites"] = invites
    models.update_app_settings({"friendInvites": invites})
    return {"ok": True, "invites": [friends.invite_to_dict(item, request.url.port or 17363) for item in invites]}


@app.post("/api/friends/open")
async def friends_open(request: Request, payload: FriendInviteCodePayload) -> dict:
    """초대 링크/코드를 연 쪽: 상대에게 친구 요청을 보낸다."""
    _require_local_client(request)
    invite = friends.decode_invite(payload.code)
    if not invite:
        raise HTTPException(status_code=400, detail="초대 코드를 해석할 수 없습니다.")
    if float(invite.get("exp") or 0) <= time.time():
        raise HTTPException(status_code=400, detail="만료된 초대입니다. 새 링크를 받아 주세요.")
    try:
        url = peer_sync.normalize_base_url(invite.get("url"))
    except peer_sync.PeerError as exc:
        raise HTTPException(status_code=400, detail="초대에 담긴 주소가 올바르지 않습니다: %s" % exc)
    node_id = str(invite.get("node_id") or "")
    if not node_id:
        raise HTTPException(status_code=400, detail="초대에 노드 정보가 없습니다.")
    session = _session()
    try:
        if friends.find_friend_by_node(session, node_id) is not None:
            return {"ok": True, "status": "already_friends"}
        my_token = friends.new_secret()
        request_token = friends.new_secret()
        row = models.FriendRequest(
            direction="out",
            status="pending",
            secret=str(invite.get("secret") or ""),
            request_token=request_token,
            node_id=node_id,
            name=str(invite.get("name") or url),
            url=url,
            token=my_token,
            memo=str(invite.get("memo") or "")[:500] or None,
        )
        session.add(row)
        session.commit()
        request_id = row.id
    finally:
        session.close()

    info = _peer_node_info(request)
    body = {
        "secret": str(invite.get("secret") or ""),
        "request_token": request_token,
        "memo": str(invite.get("memo") or "")[:300],
        "node": {
            "node_id": info["node_id"],
            "name": info["name"],
            "url": info["url"],
            "token": my_token,
        },
    }
    try:
        remote = await asyncio.to_thread(friends.send_request, url, body)
    except friends.PeerError as exc:
        session = _session()
        try:
            row = session.get(models.FriendRequest, request_id)
            if row is not None:
                row.status = "failed"
                row.resolved_at = models._now()
                row.memo = str(exc)[:500]
                session.commit()
        finally:
            session.close()
        raise HTTPException(status_code=502, detail="친구 요청 전송 실패: %s" % exc)
    error_logger.log("INFO", "friend", "친구 요청 전송: %s" % url, scope="system")
    return {"ok": True, "status": remote.get("status") or "pending", "request_id": request_id, "remote": remote}


@app.post("/api/friends/requests/{request_id}/accept")
async def friends_request_accept(request: Request, request_id: int) -> dict:
    _require_local_client(request)
    session = _session()
    try:
        row = session.get(models.FriendRequest, request_id)
        if row is None or row.status != "pending" or row.direction != "in":
            raise HTTPException(status_code=404, detail="대기 중인 받은 요청이 아닙니다.")
        if friends.find_friend_by_node(session, row.node_id) is not None:
            row.status = "accepted"
            row.resolved_at = models._now()
            session.commit()
            return {"ok": True, "status": "already_friends"}
        permissions, options = _friend_defaults()
        my_token = friends.new_secret()
        friend = models.Friend(
            node_id=row.node_id,
            name=row.name or row.url,
            url=row.url,
            my_token=my_token,
            their_token=row.token,
            permissions=permissions,
            options=options,
        )
        session.add(friend)
        session.flush()
        row.status = "accepted"
        row.resolved_at = models._now()
        row.friend_id = friend.id
        session.commit()
        friend_id = friend.id
        friend_name = friend.name
        target_url = friend.url
        accept_token = row.request_token
    finally:
        session.close()

    info = _peer_node_info(request)
    body = {
        "request_token": accept_token,
        "node": {"node_id": info["node_id"], "name": info["name"], "url": info["url"], "token": my_token},
    }
    try:
        remote = await asyncio.to_thread(friends.send_accept, {"url": target_url, "their_token": ""}, body)
    except friends.PeerError as exc:
        session = _session()
        try:
            saved = session.get(models.Friend, friend_id)
            if saved is not None:
                saved.last_error = "수락 통보 실패: %s" % exc
                session.commit()
        finally:
            session.close()
        error_logger.log("ERROR", "friend", "친구 수락 통보 실패: %s (%s)" % (friend_name, exc), scope="system")
        return {"ok": False, "error": str(exc), "friend_id": friend_id}
    _FRIEND_STATE["presence"].pop(friend_id, None)
    error_logger.log("SUCCESS", "friend", "친구 수락: %s (%s)" % (friend_name, target_url), scope="system")
    await _kick_presence([friend_id], force=True)
    return {"ok": True, "friend_id": friend_id, "remote": remote}


@app.post("/api/friends/requests/{request_id}/reject")
def friends_request_reject(request: Request, request_id: int) -> dict:
    _require_local_client(request)
    session = _session()
    try:
        row = session.get(models.FriendRequest, request_id)
        if row is None:
            raise HTTPException(status_code=404, detail="요청을 찾을 수 없습니다.")
        row.status = "rejected"
        row.resolved_at = models._now()
        session.commit()
        return {"ok": True}
    finally:
        session.close()


@app.post("/api/friends/requests/{request_id}/cancel")
def friends_request_cancel(request: Request, request_id: int) -> dict:
    _require_local_client(request)
    session = _session()
    try:
        row = session.get(models.FriendRequest, request_id)
        if row is None or row.direction != "out" or row.status != "pending":
            raise HTTPException(status_code=404, detail="취소할 수 있는 요청이 아닙니다.")
        session.delete(row)
        session.commit()
        return {"ok": True}
    finally:
        session.close()


@app.put("/api/friends/{friend_id}")
def friends_update(request: Request, friend_id: int, payload: FriendUpdatePayload) -> dict:
    _require_local_client(request)
    session = _session()
    try:
        row = session.get(models.Friend, friend_id)
        if row is None:
            raise HTTPException(status_code=404, detail="친구를 찾을 수 없습니다.")
        if payload.name is not None:
            row.name = payload.name.strip()
        if payload.url is not None and payload.url.strip():
            row.url = peer_sync.normalize_base_url(payload.url)
        if payload.memo is not None:
            row.memo = payload.memo
        if payload.their_token is not None:
            row.their_token = payload.their_token.strip()
        if payload.my_token is not None and payload.my_token.strip():
            row.my_token = payload.my_token.strip()
        if payload.permissions is not None:
            row.permissions = json.dumps(friends.normalize_permissions(payload.permissions), ensure_ascii=False)
        if payload.options is not None:
            row.options = json.dumps(friends.normalize_options(payload.options), ensure_ascii=False)
        session.commit()
        return {"ok": True, "friend": _friend_local_dict(row)}
    finally:
        session.close()


@app.delete("/api/friends/{friend_id}")
async def friends_delete(request: Request, friend_id: int, notify: bool = Query(default=True)) -> dict:
    _require_local_client(request)
    session = _session()
    try:
        row = session.get(models.Friend, friend_id)
        if row is None:
            raise HTTPException(status_code=404, detail="친구를 찾을 수 없습니다.")
        payload = _friend_call_dict(row)
        node_id = _peer_node_id()
        session.delete(row)
        session.commit()
    finally:
        session.close()
    _FRIEND_STATE["presence"].pop(friend_id, None)
    notified = False
    if notify and payload.get("url") and payload.get("their_token"):
        try:
            await asyncio.to_thread(friends.send_remove, payload, node_id)
            notified = True
        except Exception:
            notified = False
    return {"ok": True, "notified": notified}


@app.get("/api/friends/status")
async def friends_status(request: Request) -> dict:
    _require_local_client(request)
    ids = await asyncio.to_thread(_all_friend_ids)
    if SETTINGS.get("friendPresenceEnabled", True):
        # 아직 한 번도 확인하지 않은 친구가 있으면 짧게 기다려 첫 응답에 상태를 채운다.
        unknown = [fid for fid in ids if not (_FRIEND_STATE["presence"].get(fid) or {}).get("checked_at")]
        await _kick_presence(ids, wait_seconds=2.5 if unknown else 0.0)
    return {
        "friends": [
            {"id": friend_id, "presence": _FRIEND_STATE["presence"].get(friend_id) or {}}
            for friend_id in ids
        ],
        "sync": _peer_state_payload(),
        "presence_enabled": bool(SETTINGS.get("friendPresenceEnabled", True)),
    }


@app.post("/api/friends/{friend_id}/refresh")
async def friends_refresh(request: Request, friend_id: int) -> dict:
    _require_local_client(request)
    friend = await asyncio.to_thread(_friend_row, friend_id)
    if friend is None:
        raise HTTPException(status_code=404, detail="친구를 찾을 수 없습니다.")
    entry = await asyncio.to_thread(_refresh_friend_presence, friend_id)
    return {"ok": True, "presence": entry, "flags": _friend_sync_flags(friend_id)}


@app.get("/api/friends/{friend_id}/sources")
async def friends_sources(request: Request, friend_id: int) -> dict:
    _require_local_client(request)
    friend = await asyncio.to_thread(_friend_row, friend_id)
    if friend is None:
        raise HTTPException(status_code=404, detail="친구를 찾을 수 없습니다.")
    payload = _friend_call_dict(friend)
    try:
        sources = await asyncio.to_thread(friends.fetch_sources, payload)
    except friends.PeerError as exc:
        status = getattr(exc, "status", None)
        return {
            "ok": False,
            "hidden": status in (401, 403),
            "token_invalid": status == 401,
            "error": str(exc),
            "sources": [],
        }
    return {"ok": True, "hidden": False, "token_invalid": False, "error": None, "sources": sources}


@app.get("/api/friends/{friend_id}/gaps")
async def friends_gaps(
    request: Request, friend_id: int, sites: list[str] = Query(default=[])
) -> dict:
    _require_local_client(request)
    friend = await asyncio.to_thread(_friend_row, friend_id)
    if friend is None:
        raise HTTPException(status_code=404, detail="친구를 찾을 수 없습니다.")
    # 마지막으로 고른 소스 필터를 기억해 다음에 패널을 열 때 그대로 쓴다.
    await asyncio.to_thread(_store_friend_gaps, friend_id, sites)
    if not friend.their_token:
        return {"ok": False, "hidden": False, "error": "친구 토큰이 없습니다.", "report": None}
    await _presence_now(friend_id)
    flags = _friend_sync_flags(friend_id)
    if not flags["online"] or flags["hidden"]:
        return {
            "ok": False,
            "hidden": flags["hidden"],
            "token_invalid": flags["token_invalid"],
            "error": _friend_unreachable_text(flags),
            "report": None,
        }
    options = {
        "dry_run": True,
        "pull": flags["pull"],
        "push": flags["push"],
        "verify": _sync_verify(),
        "conflict": _sync_conflict(),
        "adopt": _sync_adopt(),
        "sites": sites or None,
    }
    try:
        report = await asyncio.to_thread(peer_sync.sync_peer, _friend_node(friend), options)
    except peer_sync.PeerError as exc:
        return {"ok": False, "hidden": False, "error": str(exc), "report": None}
    return {"ok": report.get("ok", False), "hidden": False, "error": None, "report": report, "flags": flags}


@app.post("/api/friends/sync/stop")
def friends_sync_stop(request: Request) -> dict:
    """실행 중인 동기화에 중지 요청을 남긴다 — 진행 중인 파일을 마저 보낸 뒤 멈춘다."""
    _require_local_client(request)
    if not _PEER_STATE.get("running"):
        return {"ok": False, "stopping": False, "error": "실행 중인 동기화가 없습니다."}
    _PEER_STATE["stop_requested"] = True
    return {"ok": True, "stopping": True}


@app.post("/api/friends/{friend_id}/sync")
async def friends_sync(request: Request, friend_id: int, payload: FriendSyncPayload) -> dict:
    _require_local_client(request)
    friend = await asyncio.to_thread(_friend_row, friend_id)
    if friend is None:
        raise HTTPException(status_code=404, detail="친구를 찾을 수 없습니다.")
    options = {
        "conflict": payload.conflict,
        "adopt": payload.adopt,
        "overwrite": payload.overwrite,
        "sites": payload.sites,
        "pull": payload.pull,
        "push": payload.push,
    }
    if not str(options.get("conflict") or "").strip() and payload.overwrite is not None:
        options["conflict"] = peer_sync.normalize_conflict(None, bool(payload.overwrite))
    if options.get("adopt") is None:
        options["adopt"] = _sync_adopt()
    if payload.dry_run:
        options["dry_run"] = True
        options["verify"] = _sync_verify()
        if not str(options.get("conflict") or "").strip():
            options["conflict"] = _sync_conflict()
        await _presence_now(friend_id)
        flags = _friend_sync_flags(friend_id)
        if not flags["online"] or flags["hidden"]:
            return {
                "ok": False,
                "token_invalid": flags["token_invalid"],
                "error": _friend_unreachable_text(flags),
                "reports": [],
            }
        if options["pull"] is None:
            options["pull"] = flags["pull"]
        if options["push"] is None:
            options["push"] = flags["push"]
        options.pop("overwrite", None)
        try:
            report = await asyncio.to_thread(peer_sync.sync_peer, _friend_node(friend), options)
        except peer_sync.PeerError as exc:
            return {"ok": False, "error": str(exc), "reports": []}
        return {"ok": True, "dry_run": True, "reports": [report], "flags": flags}
    result = await _friend_start_sync(friend_id, {
        "conflict": options["conflict"],
        "adopt": options["adopt"],
        "sites": options["sites"],
        "pull": options["pull"],
        "push": options["push"],
    })
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("error"))
    return result


@app.post("/api/friends/{friend_id}/request")
async def friends_request_collect(request: Request, friend_id: int, payload: FriendCollectPayload) -> dict:
    _require_local_client(request)
    friend = await asyncio.to_thread(_friend_row, friend_id)
    if friend is None:
        raise HTTPException(status_code=404, detail="친구를 찾을 수 없습니다.")
    body = {
        "site": (payload.site or "").strip(),
        "key": str(payload.key or "").strip(),
        "url": (payload.url or "").strip(),
        "folder_id": payload.folder_id,
        "message": (payload.message or "").strip()[:300],
    }
    if not (body["url"] or (body["site"] and body["key"])):
        raise HTTPException(status_code=400, detail="site+key 또는 url 이 필요합니다.")
    try:
        remote = await asyncio.to_thread(friends.request_collect, _friend_call_dict(friend), body)
    except friends.PeerError as exc:
        raise HTTPException(status_code=502, detail="수집 요청 실패: %s" % exc)
    error_logger.log(
        "INFO", "friend",
        "수집 요청 전송: %s → %s" % (friend.name or friend.url, body["url"] or ("%s:%s" % (body["site"], body["key"]))),
        scope="system",
    )
    return {"ok": True, "remote": remote}


@app.get("/recommend")
def recommend_page() -> FileResponse:
    """추천 페이지(새 탭용 독립 문서)."""
    return FileResponse(os.path.join(FRONTEND_DIR, "recommend.html"), media_type="text/html")


@app.get("/trash")
def trash_page() -> FileResponse:
    """휴지통 관리 페이지(새 탭용 독립 문서).

    설정 카드의 목록은 접힌 드롭다운이라, 백업을 훑고 복원하려면 화면 폭을 다 쓰는
    문서가 낫다. `/api/trash*` 는 그대로 manage 스코프를 요구한다(문서만 공개).
    """
    return FileResponse(os.path.join(FRONTEND_DIR, "trash.html"), media_type="text/html")


@app.get("/confirmed")
def confirmed_page() -> FileResponse:
    """확인완료 소스 관리 페이지(새 탭용 독립 문서).

    설정 카드의 확인완료 묶음은 접힌 목록이라, 확인을 되돌리거나 휴지통으로 보관하려면
    화면 폭을 다 쓰는 문서가 낫다. `/api/sources*` 는 그대로 manage 스코프를 요구한다
    (문서만 공개 — 목록을 내려주는 API 는 인증을 그대로 받는다).
    """
    return FileResponse(os.path.join(FRONTEND_DIR, "confirmed.html"), media_type="text/html")


@app.get("/posts")
def posts_page() -> FileResponse:
    """글 본문·댓글 뷰어(새 탭용 독립 문서).

    메인 탭에 두면 목록을 훑는 동안 다른 화면을 함께 볼 수 없다. 독립 문서로 열어
    DB·홈 탭과 나란히 쓰게 한다. `/api/post-records*` 는 기존 스코프 검사를 그대로 받는다.
    """
    return FileResponse(os.path.join(FRONTEND_DIR, "posts.html"), media_type="text/html")


@app.get("/browse")
def browse_page() -> FileResponse:
    """독립 열람 페이지(새 탭용 독립 문서). Phase 1 은 백엔드 API 만 제공한다."""
    return FileResponse(os.path.join(FRONTEND_DIR, "browse.html"), media_type="text/html")


@app.get("/browse/")
def browse_page_slash() -> Response:
    """끝 슬래시 경로는 상대 Location 으로 canonical 문서로 보낸다."""
    return Response(status_code=302, headers={"Location": "../browse"})


app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


def wait_for_server(port: int, host: str = "127.0.0.1", timeout: float = 30.0) -> bool:
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            if sock.connect_ex((host, port)) == 0:
                return True
        time.sleep(0.2)
    return False
