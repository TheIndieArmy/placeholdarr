"""Tasks API: scheduled maintenance metadata, history, and manual triggers."""

from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from core.config import settings
from core.logger import logger
from services.postgres.models import ScheduledTaskRun
from services.source_of_truth.scheduler import get_scheduled_task_metadata
from services.source_of_truth.scheduled_sync import (
    run_calendar_only_maintenance,
    run_lite_sync,
    run_scheduled_full_sync,
)
from services.source_of_truth.sync_coordinator import is_full_sync_active
from services.source_of_truth.placeholder_refresh import (
    placeholder_refresh_task_label,
    reconcile_stuck_placeholder_refresh_tasks,
    run_placeholder_refresh_task,
)
from services.task_run_history import (
    DEFAULT_HISTORY_PER_TASK,
    MAX_HISTORY_PER_TASK,
    abandon_orphaned_working_task_runs,
    abandon_task_run,
    get_working_run,
    get_working_run_for_status,
    latest_finished_run,
    list_recent_runs,
    maybe_prune_old_task_runs,
)
from services.task_run_phases import (
    reconcile_stuck_art_backfill_tasks,
    reconcile_stuck_overlay_sync_tasks,
)

router = APIRouter()

TASK_LABELS = {
    "full_sync": "Full ARR sync",
    "lite_sync": "Lite sync",
    "calendar_sync": "Calendar sync",
    "calendar_only": "Calendar sync",  # legacy task_key alias
    "placeholder_refresh": "Metadata & art refresh",
    "art_refresh": "Art refresh",
    "real_art_refresh": "Real library overlays",
    "collections_sync": "Collections sync",
    "overlays_sync": "Overlay sync",
    "watchlist_sync": "Watchlist sync",
}


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _duration_seconds(started: datetime | None, ended: datetime | None) -> float | None:
    if not started or not ended:
        return None
    s = started if started.tzinfo else started.replace(tzinfo=timezone.utc)
    e = ended if ended.tzinfo else ended.replace(tzinfo=timezone.utc)
    return max(0.0, (e - s).total_seconds())


def _serialize_run(row: ScheduledTaskRun) -> dict[str, Any]:
    dur = _duration_seconds(row.started_at, row.ended_at)
    summary = row.summary if isinstance(row.summary, dict) else {}
    progress = summary.get("progress") if isinstance(summary.get("progress"), dict) else None
    phases = summary.get("phases") if isinstance(summary.get("phases"), list) else None
    if not progress and phases:
        from services.task_run_phases import build_progress_from_phases

        started = row.started_at or datetime.now(timezone.utc)
        if getattr(started, "tzinfo", None) is None:
            started = started.replace(tzinfo=timezone.utc)
        progress = build_progress_from_phases(
            task_run_id=int(row.id),
            mode=str(summary.get("mode") or row.task_key or "full"),
            started_at=started,
            phases=phases,
            overall_status=str(row.status or "DONE").upper(),
            error_message=row.error_message,
        )
    details = None
    if isinstance(progress, dict):
        details = progress.get("details") or progress.get("display_name")
    wall_clock_ended = summary.get("wall_clock_ended_at")
    wall_dur = None
    if wall_clock_ended and row.started_at:
        try:
            end_dt = datetime.fromisoformat(str(wall_clock_ended).replace("Z", "+00:00"))
            wall_dur = _duration_seconds(row.started_at, end_dt)
        except Exception:
            wall_dur = None
    art_backfill = summary.get("art_backfill") if isinstance(summary.get("art_backfill"), dict) else None
    art_pending = False
    if art_backfill and isinstance(progress, dict):
        inner = progress.get("progress") if isinstance(progress.get("progress"), dict) else {}
        sections = inner.get("sections") if isinstance(inner.get("sections"), list) else progress.get("sections")
        if isinstance(sections, list):
            for sec in sections:
                if str(sec.get("key") or sec.get("name") or "").lower() in {"art_refresh", "art refresh"}:
                    if str(sec.get("status") or "").lower() == "working":
                        art_pending = True
                    break
    task_label = TASK_LABELS.get(row.task_key, row.task_key)
    if row.task_key == "placeholder_refresh":
        task_label = placeholder_refresh_task_label(summary)
    live = summary.get("live") if isinstance(summary.get("live"), dict) else None
    real_art = summary.get("real_art") if isinstance(summary.get("real_art"), dict) else None
    return {
        "id": row.id,
        "task_key": row.task_key,
        "task_label": task_label,
        "trigger": row.trigger,
        "status": str(row.status or "").upper(),
        "started_at": _iso(row.started_at),
        "ended_at": _iso(row.ended_at),
        "duration_seconds": dur,
        "sync_duration_seconds": dur,
        "wall_clock_duration_seconds": wall_dur,
        "art_backfill_pending": art_pending,
        "error_message": row.error_message,
        "skip_reason": row.skip_reason,
        "details": details,
        "progress": progress,
        "live": live,
        "real_art": real_art,
    }


class TaskRunRequest(BaseModel):
    task_key: str = Field(
        ...,
        description=(
            "full_sync | lite_sync | calendar_sync | calendar_only | "
            "placeholder_refresh | collections_sync | watchlist_sync"
        ),
    )
    metadata: bool | None = Field(None, description="When task_key=placeholder_refresh, run metadata refresh phase")
    art: bool | None = Field(None, description="When task_key=placeholder_refresh, run art refresh phase")


class TaskAbandonRequest(BaseModel):
    run_id: int | None = Field(
        None,
        description="Specific scheduled_task_run id to abandon; omit to abandon all working runs",
    )
    reason: str | None = Field(None, description="Stored on the run row (default: abandoned_manually)")


@router.get("/api/tasks/scheduled")
async def tasks_scheduled():
    meta = get_scheduled_task_metadata()
    tz_name = str(meta.get("timezone") or "UTC")
    try:
        from core.config import settings

        clock_format = str(getattr(settings, "UI_CLOCK_FORMAT", "12h") or "12h").strip().lower()
    except Exception:
        clock_format = "12h"
    if clock_format in {"24", "24h", "24-hour", "24hour"}:
        clock_format = "24h"
    else:
        clock_format = "12h"
    rows = []
    for task_key in ("full_sync", "lite_sync", "calendar_sync", "collections_sync", "overlays_sync", "watchlist_sync"):
        sched = meta.get(task_key) or {}
        interval = int(sched.get("interval_hours") or 0)
        schedule_label = str(sched.get("schedule_label") or _interval_label(interval))
        working = get_working_run(task_key)
        last = latest_finished_run(task_key)
        if working:
            last_dur = _duration_seconds(working.started_at, datetime.now(timezone.utc))
        else:
            last_dur = _duration_seconds(last.started_at, last.ended_at) if last else None
        rows.append(
            {
                "task_key": task_key,
                "label": TASK_LABELS[task_key],
                "enabled": bool(sched.get("enabled")),
                "interval_hours": interval,
                "interval_label": schedule_label,
                "schedule_label": schedule_label,
                "timezone": tz_name,
                "clock_format": clock_format,
                "next_run": sched.get("next_run"),
                "running": working is not None,
                "last_run": _iso(last.ended_at or last.started_at) if last else None,
                "last_duration_seconds": last_dur,
                "last_status": str(last.status or "").upper() if last else None,
            }
        )
    return {"tasks": rows, "timezone": tz_name, "clock_format": clock_format}


def _interval_label(hours: int) -> str:
    if hours <= 0:
        return "Disabled"
    if hours % 168 == 0 and hours >= 168:
        weeks = hours // 168
        return f"Every {weeks} week" if weeks == 1 else f"Every {weeks} weeks"
    if hours == 1:
        return "Every 1 hour"
    return f"Every {hours} hours"


@router.get("/api/tasks/history")
async def tasks_history(
    per_task: int = Query(
        DEFAULT_HISTORY_PER_TASK,
        ge=1,
        le=MAX_HISTORY_PER_TASK,
        description="Last N runs per task_key (fair history; default).",
    ),
    task_keys: str | None = Query(
        None,
        description="Optional comma-separated task_key filter (e.g. full_sync,watchlist_sync).",
    ),
):
    """Task run history for Activity → Tasks.

    Default is last ``per_task`` rows per task type so a 5-minute Watchlist poll
    cannot push Full/Lite/Calendar out of the loaded window. Finished runs older
    than 30 days are pruned opportunistically.
    """
    reconcile_stuck_art_backfill_tasks()
    reconcile_stuck_placeholder_refresh_tasks()
    reconcile_stuck_overlay_sync_tasks()
    maybe_prune_old_task_runs()
    keys = None
    if task_keys is not None and str(task_keys).strip():
        keys = [p.strip() for p in str(task_keys).split(",") if p.strip()]
    runs = list_recent_runs(per_task=per_task, task_keys=keys)
    return [_serialize_run(r) for r in runs]


@router.get("/api/tasks/status")
async def tasks_status():
    """Hot path for Tasks live bars. Keep this cheap: no stuck-task reconcile.

    Reconcile stays on ``/api/tasks/history`` so 1s polls do not fight lite/full
    sync for DB pool slots or block the event loop.
    """

    def _load() -> dict[str, Any]:
        from services.postgres.db import get_session

        session = get_session()
        try:
            rows = (
                session.query(ScheduledTaskRun)
                .filter(ScheduledTaskRun.status == "working")
                .order_by(ScheduledTaskRun.started_at.desc())
                .all()
            )
        finally:
            session.close()
        if not rows:
            return {"working": False, "run": None, "working_runs": []}
        working_runs = [_serialize_run(r) for r in rows]
        primary = get_working_run_for_status()
        if primary is None:
            primary = rows[0]
        return {"working": True, "run": _serialize_run(primary), "working_runs": working_runs}

    return await asyncio.to_thread(_load)


@router.post("/api/tasks/abandon")
async def tasks_abandon(body: TaskAbandonRequest | None = None):
    """Mark stuck WORKING task runs failed (e.g. after restart mid-sync) so a new run can start."""
    body = body or TaskAbandonRequest()
    reason = str(body.reason or "abandoned_manually").strip() or "abandoned_manually"
    if body.run_id is not None:
        ok = abandon_task_run(int(body.run_id), reason=reason)
        if not ok:
            raise HTTPException(
                status_code=404,
                detail=f"Task run {body.run_id} is not in working state (or does not exist)",
            )
        return {"ok": True, "abandoned": [int(body.run_id)], "reason": reason}
    abandoned = abandon_orphaned_working_task_runs(reason=reason)
    return {"ok": True, "abandoned": abandoned, "reason": reason}


@router.post("/api/tasks/run")
async def tasks_run(body: TaskRunRequest):
    key = str(body.task_key or "").strip().lower()
    if key == "calendar_only":
        key = "calendar_sync"
    if key not in {
        "full_sync",
        "lite_sync",
        "calendar_sync",
        "placeholder_refresh",
        "collections_sync",
        "overlays_sync",
        "watchlist_sync",
    }:
        raise HTTPException(status_code=400, detail=f"Unknown task_key: {key}")

    metadata = bool(True if body.metadata is None else body.metadata)
    art = bool(True if body.art is None else body.art)

    def _start_manual_task():
        if key == "full_sync":
            if get_working_run("full_sync") or get_working_run("lite_sync") or is_full_sync_active():
                raise HTTPException(
                    status_code=409,
                    detail="Task already running: lite or full sync in progress",
                )
        elif key == "lite_sync":
            if (
                get_working_run("lite_sync")
                or get_working_run("full_sync")
                or is_full_sync_active()
            ):
                raise HTTPException(status_code=409, detail="Task already running: lite or full sync in progress")
        elif key == "calendar_sync":
            if (
                get_working_run("calendar_sync")
                or get_working_run("calendar_only")
                or get_working_run("full_sync")
                or is_full_sync_active()
            ):
                raise HTTPException(status_code=409, detail="Task already running: calendar or full sync in progress")
        elif key == "placeholder_refresh":
            if get_working_run("placeholder_refresh") or get_working_run("full_sync") or is_full_sync_active():
                raise HTTPException(
                    status_code=409,
                    detail="Task already running: placeholder refresh or full sync in progress",
                )
        elif key == "collections_sync":
            if get_working_run("collections_sync"):
                raise HTTPException(status_code=409, detail="Task already running: collections sync in progress")
        elif key == "overlays_sync":
            if get_working_run("overlays_sync"):
                raise HTTPException(status_code=409, detail="Task already running: overlays sync in progress")
        elif key == "watchlist_sync":
            if get_working_run("watchlist_sync"):
                raise HTTPException(status_code=409, detail="Task already running: watchlist sync in progress")
        else:
            if get_working_run() or get_working_run("full_sync"):
                raise HTTPException(status_code=409, detail="Another maintenance task is already running")

        def _runner():
            from services.postgres.db import bind_worker_pool_role

            bind_worker_pool_role()
            try:
                if key == "full_sync":
                    run_scheduled_full_sync(trigger="manual")
                elif key == "lite_sync":
                    run_lite_sync(trigger="manual")
                elif key == "calendar_sync":
                    run_calendar_only_maintenance(trigger="manual")
                elif key == "placeholder_refresh":
                    if art:
                        from services.overlays.scheduled import run_overlays_sync

                        run_overlays_sync(trigger="manual")
                    run_placeholder_refresh_task(
                        trigger="manual",
                        source="manual_task",
                        metadata=metadata,
                        art=False,
                    )
                elif key == "collections_sync":
                    from services.collections.scheduled import run_collections_sync

                    run_collections_sync(trigger="manual")
                elif key == "overlays_sync":
                    from services.overlays.scheduled import run_overlays_sync

                    run_overlays_sync(trigger="manual")
                elif key == "watchlist_sync":
                    from services.watchlist.sync import run_watchlist_sync
                    from services.source_of_truth.scheduler import reschedule_task_after_completion

                    run_watchlist_sync(trigger="manual")
                    try:
                        reschedule_task_after_completion("watchlist_sync")
                    except Exception:
                        pass
            except Exception as exc:
                logger.error("Manual task run failed task_key=%s: %s", key, exc, extra={"emoji_type": "error"})

        threading.Thread(target=_runner, name=f"manual-task-{key}", daemon=True).start()
        return {"ok": True, "task_key": key, "message": "Task started"}

    return await asyncio.to_thread(_start_manual_task)
