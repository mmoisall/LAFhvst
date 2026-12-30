"""KDE 기반 적응형 백그라운드 스케줄러.

FastAPI lifespan에서 asyncio Task로 구동되며 메인 스레드를 블로킹하지 않는다.

- cyc_option = 0 : 수동 전용(무시)
- cyc_option = 1 : 고정 간격 (cyc 시간)
- cyc_option = 2 : KDE 업로드 확률 기반 동적 간격
"""

import asyncio
import hashlib
import json
import logging
from datetime import datetime

from sqlalchemy import select

from core import kde, models
from core.database import get_session

TICK_SECONDS = 30
# 갤러리 끝까지 가는 역스캔(디시 전체 수집)이 남아 있으면 예측·고정 주기를 기다리지 않고
# 이어서 훑는다. 실행당 페이지 예산이 있어 한 번에 끝나지 않으므로, 주기를 그대로 따르면
# 아카이브가 사실상 진행되지 않는다. 실제 속도 제한은 프로파일 학습(요청 간격·쿨다운)이
# 걸고, 서버는 쿨다운 중인 소스를 실행하지 않고 미룬다.
SCAN_RESUME_MINUTES = 1.0

core_log = logging.getLogger(__name__)

_task: asyncio.Task | None = None


def archive_scan_pending(source) -> bool:
    """디시 전체 수집(갤러리 목록 역스캔)이 아직 끝나지 않았는가.

    `date_mode=full` 인 디시 소스는 검색·목록으로 닿지 않는 과거 글까지 갤러리 목록을
    끝까지 훑는다. 실행마다 페이지 예산만큼만 내려가고 `__scan_cursor` 를 남기며, 끝까지
    갔을 때 `__scan_done` 이 서고 실행기가 `date_mode` 를 증분으로 되돌린다. 그때까지는
    주기와 무관하게 이어서 돌린다.
    """
    if str(getattr(source, "site", "") or "").strip().lower() != "dcinside":
        return False
    raw = getattr(source, "config", None)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            raw = None
    if not isinstance(raw, dict):
        return False
    if raw.get("__scan_done"):
        return False
    return str(raw.get("date_mode") or "").strip().lower() == "full"


def source_interval_minutes(source, now=None) -> float | None:
    """소스의 다음 대기 시간(분). 스케줄 대상이 아니면 None."""
    # 생애주기 상태가 ACTIVE 가 아니면(ENDED/DELETED) 자동 수집에서 뺀다.
    if not models.source_status_allows_collection(source.status):
        return None
    option = source.cyc_option or 0
    if option not in (1, 2):
        return None
    if archive_scan_pending(source):
        return SCAN_RESUME_MINUTES
    if option == 1:
        return max(1.0, float(source.cyc or 1) * 60.0)
    prediction = source_prediction(source, now)
    return float(prediction["next_wait"])


def source_prediction(source, now=None) -> dict:
    moment = now or datetime.now()
    entries = kde.parse_history(source.upload_time_history)
    return kde.predict(entries, source.learned_upload_cycle, moment)


def jittered_interval_minutes(
    source_id: int,
    base_minutes: float,
    jitter_pct: int,
    last_at: datetime | None,
) -> float:
    """Apply deterministic per-cycle ±jitter_pct% to base_minutes.

    Uses sha256(f"{source_id}:{last_at.isoformat(timespec='seconds')}") so repeated
    30-second scheduler ticks evaluate the exact same deadline for the current cycle,
    while the next cycle (new last_at) gets a fresh random offset.
    """
    pct = max(0, min(50, int(jitter_pct or 0)))
    if pct <= 0 or last_at is None:
        return float(base_minutes)
    seed = f"{source_id}:{last_at.isoformat(timespec='seconds')}".encode("utf-8")
    digest = hashlib.sha256(seed).digest()
    u = int.from_bytes(digest[:8], "big") / float((1 << 64) - 1)
    offset = (2.0 * u - 1.0) * (pct / 100.0)
    return max(1.0, float(base_minutes) * (1.0 + offset))


def gather_due_ids(settings: dict | None = None) -> list[int]:
    """현재 실행해야 할 소스 ID 목록을 계산한다(동기, to_thread로 호출)."""
    global_settings = settings if isinstance(settings, dict) else models.get_app_settings()
    session = get_session()
    try:
        rows = (
            session.execute(
                select(models.Source).where(models.Source.cyc_option.in_((1, 2)))
            )
            .scalars()
            .all()
        )
        now = datetime.now()
        due: list[int] = []
        default_cache: dict = {}
        profile_raw_cache: dict[int, str | None] = {}
        group_raw_cache: dict[int, str | None] = {}
        folder_cache: dict[int, list] = {}
        for source in rows:
            interval = source_interval_minutes(source, now)
            if interval is None:
                continue
            # 연속 실패로 백오프 중이면 만료 전까지 건너뛴다(수동 수집은 영향 없음).
            backoff_until = models._naive(models.source_backoff_until(source))
            if backoff_until is not None and now < backoff_until:
                continue
            last = (
                models._naive(source.last_attempt_at)
                or models._naive(source.recent_run_at)
                or models._naive(source.created_at)
            )
            effective_interval = interval
            if last is not None and not archive_scan_pending(source):
                ancestors = (
                    models.folder_chain(session, source.folder_id, cache=folder_cache)
                    if source.folder_id is not None
                    else []
                )
                ref = models._resolve_effective_profile(
                    session, source, ancestors, source.site, cache=default_cache
                )
                profile_raw = None
                group_raw = None
                pid = ref.get("profile_id")
                gid = ref.get("profile_group_id")
                if pid is not None:
                    if pid not in profile_raw_cache:
                        prof = session.get(models.Profile, pid)
                        profile_raw_cache[pid] = prof.run_randomization if prof is not None else None
                    profile_raw = profile_raw_cache[pid]
                elif gid is not None:
                    if gid not in group_raw_cache:
                        grp = session.get(models.ProfileGroup, gid)
                        group_raw_cache[gid] = grp.run_randomization if grp is not None else None
                    group_raw = group_raw_cache[gid]
                rand_cfg = models.resolve_run_randomization(
                    profile_raw, group_raw, global_settings
                )
                if rand_cfg["enabled"] and rand_cfg["cycle_jitter_pct"] > 0:
                    effective_interval = jittered_interval_minutes(
                        source.id, interval, rand_cfg["cycle_jitter_pct"], last
                    )
            if last is None or (now - last).total_seconds() >= effective_interval * 60.0:
                due.append(source.id)
        return due
    finally:
        session.close()


async def _loop(
    trigger,
    get_settings,
    alt_trigger=None,
    peer_trigger=None,
    friend_trigger=None,
    audit_trigger=None,
    report_trigger=None,
) -> None:
    while True:
        try:
            settings = get_settings() or {}
            if settings.get("schedulerEnabled", True):
                due_ids = await asyncio.to_thread(gather_due_ids, settings)
                if due_ids:
                    trigger(due_ids)
                if alt_trigger is not None:
                    await alt_trigger()
                if peer_trigger is not None:
                    await peer_trigger()
                if friend_trigger is not None:
                    await friend_trigger()
                # 감사(과거 재조회)는 수집 큐가 빈 뒤에만 돈다. 틱 안에서 스스로
                # 슬롯 가용성/예산을 보고 판단하므로 여기서는 조건 없이 부른다.
                if audit_trigger is not None:
                    await audit_trigger()
            # 정기 현황 보고는 스케줄러 일시정지 상태에서도 상태를 알릴 수 있도록
            # schedulerEnabled 밖에서 자체 활성화 플래그로 판단한다.
            if report_trigger is not None:
                await report_trigger()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 틱 실패가 자동 수집을 영구히 멈추지 않게
            core_log.warning("스케줄러 틱 실패: %s", exc, exc_info=True)
        await asyncio.sleep(TICK_SECONDS)


def start_scheduler(
    trigger,
    get_settings,
    alt_trigger=None,
    peer_trigger=None,
    friend_trigger=None,
    audit_trigger=None,
    report_trigger=None,
) -> asyncio.Task:
    global _task
    if _task is not None and not _task.done():
        return _task
    _task = asyncio.create_task(
        _loop(
            trigger,
            get_settings,
            alt_trigger,
            peer_trigger,
            friend_trigger,
            audit_trigger,
            report_trigger,
        ),
        name="lafhvst-scheduler",
    )
    return _task


async def stop_scheduler() -> None:
    global _task
    task = _task
    _task = None
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def is_running() -> bool:
    return _task is not None and not _task.done()
