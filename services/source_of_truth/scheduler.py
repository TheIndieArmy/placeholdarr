import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Collection

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from services.app_timezone import get_app_zone, parse_hhmm
from services.source_of_truth.scheduled_sync import (
    run_calendar_only_maintenance,
    run_lite_sync,
    run_scheduled_full_sync,
)
from services.task_schedule import (
    describe_schedule,
    get_schedule_for_task,
    next_occurrence_after,
    normalize_schedule,
    schedule_enabled,
    schedule_interval_hours,
)
from services.task_schedule_state import (
    CATCH_UP_MINUTES,
    bump_next_run_after_run,
    clear_persisted_next_run,
    get_persisted_next_run,
    persist_next_run,
    resolve_next_run_time,
)


class _ClampedMonthlyTrigger(BaseTrigger):
    """Monthly fires via ``next_occurrence_after`` so day 29–31 clamp on short months.

    Plain ``CronTrigger(day=N)`` skips months that lack day N; our schedule math does not.
    """

    def __init__(self, sched: dict[str, Any]):
        super().__init__()
        self._sched = dict(sched)

    def get_next_fire_time(self, previous_fire_time, now):
        if now is None:
            return None
        after = previous_fire_time if previous_fire_time is not None else now
        try:
            nxt = next_occurrence_after(self._sched, after)
        except ValueError:
            return None
        except Exception as exc:
            # An uncaught error here would kill the scheduler loop thread (#221).
            logger.warning(
                "Monthly schedule planning failed (%s); retrying in %d min",
                exc,
                _MONTHLY_ERROR_RETRY_MINUTES,
            )
            return now + timedelta(minutes=_MONTHLY_ERROR_RETRY_MINUTES)
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=timezone.utc)
        return nxt


logger = logging.getLogger("services.source_of_truth.scheduler")
_scheduler: BackgroundScheduler | None = None

JOB_ID_FULL = "source_of_truth:all_arrs"
JOB_ID_LITE = "source_of_truth:lite_sync"
JOB_ID_CALENDAR = "source_of_truth:calendar_sync"
JOB_ID_COLLECTIONS = "collections:sync"
JOB_ID_OVERLAYS = "overlays:sync"
JOB_ID_WATCHLIST = "watchlist:sync"

_TRIGGER_ERROR_RETRY_MINUTES = 5
_MONTHLY_ERROR_RETRY_MINUTES = 60
_WATCHDOG_INTERVAL_SECONDS = 60
_WATCHDOG_RETRY_SECONDS = 10
_watchdog_thread: threading.Thread | None = None
_watchdog_lock = threading.Lock()
_restart_lock = threading.RLock()  # guards scheduler (re)build and job registration


def _ensure_scheduler() -> BackgroundScheduler:
    global _scheduler
    with _restart_lock:
        if _scheduler is None:
            _scheduler = BackgroundScheduler(timezone=get_app_zone())
        return _scheduler


def _job_id_for(task_key: str) -> str | None:
    if task_key == "full_sync":
        return JOB_ID_FULL
    if task_key == "lite_sync":
        return JOB_ID_LITE
    if task_key in {"calendar_sync", "calendar_only"}:
        return JOB_ID_CALENDAR
    if task_key == "collections_sync":
        return JOB_ID_COLLECTIONS
    if task_key == "overlays_sync":
        return JOB_ID_OVERLAYS
    if task_key == "watchlist_sync":
        return JOB_ID_WATCHLIST
    return None


class _CollectionsSoonestTrigger(BaseTrigger):
    """Wake at the earliest recipe due time (no fixed hourly parent poll)."""

    def get_next_fire_time(self, previous_fire_time, now):
        if now is None:
            return None
        # APScheduler does not catch errors raised here; an uncaught DB failure would
        # kill the scheduler main loop and stop every scheduled sync (#221).
        try:
            from services.collections.schedule_planning import collections_soonest_next_run

            nxt = collections_soonest_next_run(now=now)
        except Exception as exc:
            logger.warning(
                "Collections next-run planning failed (%s); retrying in %d min",
                exc,
                _TRIGGER_ERROR_RETRY_MINUTES,
            )
            return now + timedelta(minutes=_TRIGGER_ERROR_RETRY_MINUTES)
        if nxt is None:
            # APScheduler drops the job when a trigger returns None; the watchdog
            # re-adds it if Collections becomes schedulable again.
            logger.info("Collections sync has nothing to schedule; job will be removed")
            return None
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=timezone.utc)
        # APScheduler needs a strictly future fire time.
        if nxt <= now:
            nxt = now + timedelta(seconds=30)
        if previous_fire_time is not None and nxt <= previous_fire_time:
            nxt = previous_fire_time + timedelta(seconds=30)
        return nxt


def _remove_collections_job() -> None:
    sched_obj = _ensure_scheduler()
    try:
        if sched_obj.get_job(JOB_ID_COLLECTIONS):
            sched_obj.remove_job(JOB_ID_COLLECTIONS)
    except Exception:
        pass


def _start_collections_sync_job(*, ignore_persisted: bool = False) -> None:
    """Schedule collections_sync from soonest-due recipe/global times (#207)."""
    from services.collections.schedule_planning import (
        collections_job_should_run,
        collections_soonest_next_run,
        collections_tasks_schedule_label,
    )

    try:
        should_run = collections_job_should_run(strict=True)
    except Exception as exc:
        logger.warning("Collections schedule check failed (%s); retrying in %d min", exc, _TRIGGER_ERROR_RETRY_MINUTES)
        should_run = True
    if not should_run:
        logger.info("Collections sync scheduler disabled")
        _remove_collections_job()
        return

    if ignore_persisted:
        clear_persisted_next_run("collections_sync")

    now = datetime.now(timezone.utc)
    try:
        nxt = collections_soonest_next_run(now=now)
    except Exception as exc:
        logger.warning("Collections next-run planning failed (%s); retrying in %d min", exc, _TRIGGER_ERROR_RETRY_MINUTES)
        nxt = now + timedelta(minutes=_TRIGGER_ERROR_RETRY_MINUTES)
    if nxt is None:
        logger.info("Collections sync scheduler has no due candidates")
        _remove_collections_job()
        return
    if nxt.tzinfo is None:
        nxt = nxt.replace(tzinfo=timezone.utc)
    if nxt <= now:
        nxt = now + timedelta(minutes=CATCH_UP_MINUTES)

    persist_next_run("collections_sync", nxt)
    scheduler = _ensure_scheduler()
    try:
        scheduler.add_job(
            _run_collections_sync_scheduled,
            trigger=_CollectionsSoonestTrigger(),
            id=JOB_ID_COLLECTIONS,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=nxt,
        )
        logger.info(
            "Collections sync scheduler started: %s, next_run=%s",
            collections_tasks_schedule_label(),
            nxt.isoformat(),
        )
    except Exception:
        logger.exception("Failed to start scheduler for Collections sync")


def _trigger_for_schedule(sched: dict[str, Any]):
    mode = str(sched.get("mode") or "interval")
    zone = get_app_zone()
    if mode == "interval":
        hours = max(1, schedule_interval_hours(sched))
        return IntervalTrigger(hours=hours, timezone=zone)
    if mode == "cron":
        expr = str(sched.get("cron") or "").strip()
        return CronTrigger.from_crontab(expr, timezone=zone)

    hour, minute = parse_hhmm(sched.get("time") or "03:00")
    if mode == "daily":
        return CronTrigger(hour=hour, minute=minute, timezone=zone)
    if mode == "weekly":
        # APScheduler cron: mon=0 … sun=6 matches our weekday ints.
        days = list(sched.get("weekdays") or [])
        if not days and sched.get("weekday") is not None:
            days = [int(sched["weekday"])]
        if not days:
            days = [0]
        dow = ",".join(str(int(d)) for d in sorted({int(d) for d in days if 0 <= int(d) <= 6}))
        return CronTrigger(day_of_week=dow, hour=hour, minute=minute, timezone=zone)
    if mode == "monthly":
        return _ClampedMonthlyTrigger(sched)
    return IntervalTrigger(hours=24, timezone=zone)


def _start_scheduled_job(
    task_key: str,
    sched: dict[str, Any],
    target,
    label: str,
    *,
    job_id: str,
    ignore_persisted: bool = False,
) -> None:
    if not schedule_enabled(sched):
        logger.info("%s scheduler disabled", label)
        sched_obj = _ensure_scheduler()
        try:
            if sched_obj.get_job(job_id):
                sched_obj.remove_job(job_id)
        except Exception:
            pass
        return

    scheduler = _ensure_scheduler()
    next_run_time = resolve_next_run_time(task_key, sched, ignore_persisted=ignore_persisted)
    trigger = _trigger_for_schedule(sched)

    try:
        scheduler.add_job(
            target,
            trigger=trigger,
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=next_run_time,
        )
        logger.info(
            "%s scheduler started: %s, next_run=%s",
            label,
            describe_schedule(sched),
            next_run_time.isoformat(),
        )
    except Exception:
        logger.exception("Failed to start scheduler for %s", label)


def _apply_next_run_to_job(
    task_key: str,
    nxt: datetime,
    sched: dict[str, Any],
    *,
    log_label: str = "after completion",
) -> None:
    if _scheduler is None:
        return
    job_id = _job_id_for(task_key)
    if not job_id:
        return
    try:
        job = _scheduler.get_job(job_id)
        if job:
            if nxt.tzinfo is None:
                nxt = nxt.replace(tzinfo=timezone.utc)
            _scheduler.modify_job(
                job_id,
                trigger=_trigger_for_schedule(sched),
                next_run_time=nxt,
            )
            logger.info(
                "Rescheduled %s %s: next_run=%s",
                task_key,
                log_label,
                nxt.isoformat(),
                extra={"emoji_type": "info"},
            )
    except Exception:
        logger.exception("Failed to reschedule job %s", job_id)


def reschedule_task_after_completion(
    task_key: str,
    *,
    completed_at: datetime | None = None,
    idle: bool = False,
) -> None:
    """Persist and apply the next run time after manual or scheduled completion.

    ``idle``: the tick did no work (Collections only). The next wake is held back at
    least ``IDLE_REARM_MINUTES`` so a planner/runner mismatch cannot busy-loop (#221).
    """
    key = "calendar_sync" if task_key == "calendar_only" else str(task_key)
    # Watchlist uses the dedicated RSS loop (no APScheduler job).
    if key == "watchlist_sync":
        return
    if key == "collections_sync":
        from services.collections.schedule_planning import (
            collections_job_should_run,
            collections_soonest_next_run,
        )

        when = completed_at or datetime.now(timezone.utc)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        try:
            if not collections_job_should_run(strict=True):
                _remove_collections_job()
                return
            nxt = collections_soonest_next_run(now=when)
        except Exception as exc:
            # Transient DB/DNS failure: keep the job and retry shortly (#221).
            logger.warning(
                "Collections reschedule planning failed (%s); retrying in %d min",
                exc,
                _TRIGGER_ERROR_RETRY_MINUTES,
            )
            nxt = when + timedelta(minutes=_TRIGGER_ERROR_RETRY_MINUTES)
        if nxt is None:
            _remove_collections_job()
            return
        if nxt.tzinfo is None:
            nxt = nxt.replace(tzinfo=timezone.utc)
        if nxt <= when:
            nxt = when + timedelta(minutes=CATCH_UP_MINUTES)
        if idle:
            from services.collections.schedule_planning import IDLE_REARM_MINUTES

            nxt = max(nxt, when + timedelta(minutes=IDLE_REARM_MINUTES))
        persist_next_run(key, nxt)
        if _scheduler is None:
            return
        try:
            job = _scheduler.get_job(JOB_ID_COLLECTIONS)
            if job:
                _scheduler.modify_job(
                    JOB_ID_COLLECTIONS,
                    trigger=_CollectionsSoonestTrigger(),
                    next_run_time=nxt,
                )
                logger.info(
                    "Rescheduled collections_sync after completion: next_run=%s",
                    nxt.isoformat(),
                    extra={"emoji_type": "info"},
                )
        except Exception:
            logger.exception("Failed to reschedule job %s", JOB_ID_COLLECTIONS)
        return

    sched = get_schedule_for_task(key)
    if not schedule_enabled(sched):
        return
    nxt = bump_next_run_after_run(key, sched, completed_at=completed_at)
    _apply_next_run_to_job(key, nxt, sched)


def reschedule_after_full_sync_success(*, completed_at: datetime | None = None) -> None:
    """Full sync subsumes lite: advance both schedules from completion."""
    reschedule_task_after_completion("full_sync", completed_at=completed_at)
    if schedule_enabled(get_schedule_for_task("lite_sync")):
        reschedule_task_after_completion("lite_sync", completed_at=completed_at)


def _run_all_syncs_scheduled():
    run_scheduled_full_sync(trigger="scheduled")


def _run_lite_sync_scheduled():
    run_lite_sync(trigger="scheduled")


def _run_collections_sync_scheduled():
    from services.collections.scheduled import run_collections_sync

    run_collections_sync(trigger="scheduled")


def _run_calendar_sync_scheduled():
    run_calendar_only_maintenance(trigger="scheduled")


def _run_overlays_sync_scheduled():
    from services.overlays.scheduled import run_overlays_sync

    run_overlays_sync(trigger="scheduled")


def refresh_collections_schedule() -> None:
    """Re-apply the collections job after recipe schedule overrides change.

    Always drops the persisted next-run so a stale far-future clock cannot stick
    after recipe or global schedule edits (#207).
    """
    with _restart_lock:
        _start_collections_sync_job(ignore_persisted=True)


def refresh_all_schedules(*, reset_next_run_for: Collection[str] | None = None) -> None:
    """Rebuild full/lite/collections jobs from current settings (no process restart).

    ``reset_next_run_for``: task keys whose persisted next-run should be cleared so the
    new cadence takes effect immediately (settings save). Startup rebuilds omit this
    and keep persisted clocks.
    """
    schedule_all_syncs(reset_next_run_for=reset_next_run_for)


def schedule_all_syncs(*, reset_next_run_for: Collection[str] | None = None):
    """Schedule full, lite, and collections jobs from JSON schedules."""
    with _restart_lock:
        _schedule_all_syncs_locked(reset_next_run_for=reset_next_run_for)


def _schedule_all_syncs_locked(*, reset_next_run_for: Collection[str] | None = None):
    global _scheduler
    reset = {str(k).strip().lower() for k in (reset_next_run_for or ())}

    _start_scheduled_job(
        "full_sync",
        get_schedule_for_task("full_sync"),
        _run_all_syncs_scheduled,
        "All ARRs (full sync)",
        job_id=JOB_ID_FULL,
        ignore_persisted="full_sync" in reset,
    )

    lite_sched = get_schedule_for_task("lite_sync")
    _start_scheduled_job(
        "lite_sync",
        lite_sched,
        _run_lite_sync_scheduled,
        "Lite sync",
        job_id=JOB_ID_LITE,
        ignore_persisted="lite_sync" in reset,
    )

    _start_collections_sync_job(ignore_persisted="collections_sync" in reset)

    _start_scheduled_job(
        "calendar_sync",
        get_schedule_for_task("calendar_sync"),
        _run_calendar_sync_scheduled,
        "Calendar sync",
        job_id=JOB_ID_CALENDAR,
        ignore_persisted="calendar_sync" in reset,
    )

    _start_scheduled_job(
        "overlays_sync",
        get_schedule_for_task("overlays_sync"),
        _run_overlays_sync_scheduled,
        "Overlay sync",
        job_id=JOB_ID_OVERLAYS,
        ignore_persisted="overlays_sync" in reset,
    )

    # Watchlist: drop any legacy APScheduler job; heartbeat is the RSS loop.
    try:
        sched_obj = _ensure_scheduler()
        if sched_obj.get_job(JOB_ID_WATCHLIST):
            sched_obj.remove_job(JOB_ID_WATCHLIST)
            logger.info("Removed legacy watchlist APScheduler job (RSS loop owns polling)")
    except Exception:
        pass
    try:
        from services.watchlist.rss_loop import start_watchlist_rss_loop

        start_watchlist_rss_loop()
    except Exception:
        logger.exception("Failed to start watchlist RSS loop")

    if _scheduler and not _scheduler.running:
        _scheduler.start()
    start_scheduler_watchdog()


def scheduler_thread_alive() -> bool:
    """True when the APScheduler main loop thread is running.

    ``BackgroundScheduler.running`` stays True after the loop thread dies, so check
    the thread itself.
    """
    sched = _scheduler
    if sched is None:
        return False
    thread = getattr(sched, "_thread", None)
    return bool(thread is not None and thread.is_alive())


def restart_scheduler_if_dead() -> bool:
    """Rebuild the scheduler and re-add every job when its loop thread died (#221).

    Returns True when a restart was performed. A failed rebuild tears down the
    half-built scheduler so the next attempt starts clean.
    """
    global _scheduler
    if scheduler_thread_alive():
        return False
    with _restart_lock:
        if scheduler_thread_alive():
            return False
        logger.error(
            "Scheduler thread is not running; rebuilding scheduler and re-adding all jobs",
            extra={"emoji_type": "error"},
        )
        old = _scheduler
        _scheduler = None
        if old is not None:
            try:
                old.shutdown(wait=False)
            except Exception:
                pass
        try:
            schedule_all_syncs()
        except Exception:
            logger.exception("Scheduler restart failed; watchdog will retry")
            partial = _scheduler
            _scheduler = None
            if partial is not None:
                try:
                    partial.shutdown(wait=False)
                except Exception:
                    pass
            return False
        logger.info("Scheduler restarted by watchdog", extra={"emoji_type": "success"})
        return True


def ensure_collections_job() -> bool:
    """Re-add the Collections job if it was dropped but should be running (#221).

    APScheduler removes a job whose trigger returns ``None``. Returns True when the
    job was re-added.
    """
    with _restart_lock:
        sched = _scheduler
        if sched is None or not scheduler_thread_alive():
            return False
        try:
            if sched.get_job(JOB_ID_COLLECTIONS) is not None:
                return False
        except Exception:
            return False
        try:
            from services.collections.schedule_planning import collections_job_should_run

            if not collections_job_should_run(strict=True):
                return False
        except Exception:
            return False
        _start_collections_sync_job()
        try:
            return sched.get_job(JOB_ID_COLLECTIONS) is not None
        except Exception:
            return False


def _watchdog_tick() -> bool:
    """One watchdog pass. Returns True when the scheduler is healthy afterwards."""
    restart_scheduler_if_dead()
    ensure_collections_job()
    return scheduler_thread_alive()


def _watchdog_loop() -> None:
    import time

    delay = _WATCHDOG_INTERVAL_SECONDS
    while True:
        time.sleep(delay)
        try:
            healthy = _watchdog_tick()
        except Exception:
            logger.exception("Scheduler watchdog tick failed")
            healthy = False
        delay = _WATCHDOG_INTERVAL_SECONDS if healthy else _WATCHDOG_RETRY_SECONDS


def start_scheduler_watchdog() -> None:
    """Start the daemon watchdog thread once (independent of APScheduler)."""
    global _watchdog_thread
    with _watchdog_lock:
        if _watchdog_thread is not None and _watchdog_thread.is_alive():
            return
        _watchdog_thread = threading.Thread(
            target=_watchdog_loop,
            name="scheduler-watchdog",
            daemon=True,
        )
        _watchdog_thread.start()


def get_scheduled_task_metadata() -> dict[str, Any]:
    """Expose schedule + next-run for Tasks UI (persisted + live job)."""
    from services.app_timezone import app_timezone_name

    tz_name = app_timezone_name()
    out: dict[str, Any] = {
        "timezone": tz_name,
        "full_sync": {
            "enabled": False,
            "interval_hours": 0,
            "next_run": None,
            "schedule": None,
            "schedule_label": "Disabled",
            "timezone": tz_name,
        },
        "lite_sync": {
            "enabled": False,
            "interval_hours": 0,
            "next_run": None,
            "schedule": None,
            "schedule_label": "Disabled",
            "timezone": tz_name,
        },
        "collections_sync": {
            "enabled": False,
            "interval_hours": 0,
            "next_run": None,
            "schedule": None,
            "schedule_label": "Disabled",
            "timezone": tz_name,
        },
        "calendar_sync": {
            "enabled": False,
            "interval_hours": 0,
            "next_run": None,
            "schedule": None,
            "schedule_label": "Disabled",
            "timezone": tz_name,
        },
        "watchlist_sync": {
            "enabled": False,
            "interval_hours": 0,
            "next_run": None,
            "schedule": None,
            "schedule_label": "Disabled",
            "timezone": tz_name,
        },
        "overlays_sync": {
            "enabled": False,
            "interval_hours": 0,
            "next_run": None,
            "schedule": None,
            "schedule_label": "Disabled",
            "timezone": tz_name,
        },
    }
    for task_key in (
        "full_sync",
        "lite_sync",
        "collections_sync",
        "calendar_sync",
        "overlays_sync",
        "watchlist_sync",
    ):
        if task_key == "watchlist_sync":
            # Dedicated RSS loop; not an APScheduler cron/interval job.
            try:
                from services.watchlist.rss_loop import watchlist_loop_status

                st = watchlist_loop_status()
            except Exception:
                st = {
                    "enabled": False,
                    "schedule_label": "Disabled",
                    "next_reconcile": None,
                }
            out[task_key]["enabled"] = bool(st.get("enabled"))
            out[task_key]["interval_hours"] = 0
            out[task_key]["schedule"] = None
            out[task_key]["schedule_label"] = str(st.get("schedule_label") or "Disabled")
            out[task_key]["timezone"] = tz_name
            nxt = st.get("next_reconcile")
            out[task_key]["next_run"] = nxt if nxt else None
            continue

        if task_key == "collections_sync":
            from services.collections.schedule_planning import (
                collections_job_should_run,
                collections_soonest_next_run,
                collections_tasks_schedule_label,
            )

            raw_sched = get_schedule_for_task(task_key)
            try:
                sched = normalize_schedule(raw_sched)
            except ValueError:
                sched = {
                    "enabled": False,
                    "mode": "interval",
                    "interval_hours": None,
                    "time": None,
                    "weekdays": None,
                    "weekday": None,
                    "monthday": None,
                    "cron": None,
                }
            hours = schedule_interval_hours(sched) if str(sched.get("mode")) == "interval" else 0
            out[task_key]["interval_hours"] = hours
            try:
                out[task_key]["enabled"] = collections_job_should_run(strict=True)
            except Exception:
                out[task_key]["enabled"] = collections_job_should_run()
            out[task_key]["schedule"] = sched
            out[task_key]["schedule_label"] = collections_tasks_schedule_label()
            out[task_key]["timezone"] = tz_name

            try:
                soonest = collections_soonest_next_run()
            except Exception:
                soonest = None
            if soonest is not None:
                if soonest.tzinfo is None:
                    soonest = soonest.replace(tzinfo=timezone.utc)
                out[task_key]["next_run"] = soonest.astimezone(timezone.utc).isoformat()

            if _scheduler is not None:
                try:
                    job = _scheduler.get_job(JOB_ID_COLLECTIONS)
                    if job and job.next_run_time:
                        nrt = job.next_run_time
                        if getattr(nrt, "tzinfo", None) is None:
                            nrt = nrt.replace(tzinfo=timezone.utc)
                        iso = nrt.astimezone(timezone.utc).isoformat()
                        # Display only. Persisting here could overwrite a newer saved
                        # next-run with a stale job time after a failed reschedule (#221).
                        out[task_key]["next_run"] = iso
                except Exception:
                    pass
            continue

        raw_sched = get_schedule_for_task(task_key)
        try:
            sched = normalize_schedule(raw_sched)
        except ValueError:
            sched = {
                "enabled": False,
                "mode": "interval",
                "interval_hours": None,
                "time": None,
                "weekdays": None,
                "weekday": None,
                "monthday": None,
                "cron": None,
            }
        hours = schedule_interval_hours(sched) if str(sched.get("mode")) == "interval" else 0
        out[task_key]["interval_hours"] = hours
        out[task_key]["enabled"] = schedule_enabled(sched)
        out[task_key]["schedule"] = sched
        out[task_key]["schedule_label"] = describe_schedule(sched)
        out[task_key]["timezone"] = tz_name

        persisted = get_persisted_next_run(task_key)
        if persisted:
            nrt = persisted
            if nrt.tzinfo is None:
                nrt = nrt.replace(tzinfo=timezone.utc)
            out[task_key]["next_run"] = nrt.astimezone(timezone.utc).isoformat()

        if _scheduler is not None:
            job_id = _job_id_for(task_key)
            try:
                job = _scheduler.get_job(job_id) if job_id else None
                if job and job.next_run_time:
                    nrt = job.next_run_time
                    if getattr(nrt, "tzinfo", None) is None:
                        nrt = nrt.replace(tzinfo=timezone.utc)
                    iso = nrt.astimezone(timezone.utc).isoformat()
                    out[task_key]["next_run"] = iso
                    persist_next_run(task_key, nrt)
            except Exception:
                pass
    return out
