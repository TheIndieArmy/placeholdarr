"""CRUD helpers for ``scheduled_task_run`` (Tasks UI history + in-progress status)."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from sqlalchemy.orm.attributes import flag_modified

from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import Job, ScheduledTaskRun

# UI history: last N runs per task_key (high-cadence jobs must not starve others).
DEFAULT_HISTORY_PER_TASK = 30
MAX_HISTORY_PER_TASK = 100
# Storage: drop finished runs older than this (working rows are never pruned).
TASK_RUN_RETENTION_DAYS = 30
# Opportunistic prune at most this often (finish_task_run / history fetch).
_PRUNE_MIN_INTERVAL_SEC = 3600.0
_last_prune_monotonic = 0.0

_KNOWN_TASK_KEYS = (
    "full_sync",
    "lite_sync",
    "calendar_sync",
    "calendar_only",
    "collections_sync",
    "overlays_sync",
    "watchlist_sync",
    "placeholder_refresh",
    "art_refresh",
    "real_art_refresh",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def begin_task_run(*, task_key: str, trigger: str) -> int:
    session = get_session()
    try:
        row = ScheduledTaskRun(
            task_key=str(task_key).strip().lower(),
            trigger=str(trigger).strip().lower(),
            status="working",
            started_at=_utc_now(),
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        run_id = int(row.id)
        try:
            from services.task_run_cancel import clear_task_run_cancel

            clear_task_run_cancel(run_id)
        except Exception:
            pass
        return run_id
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def mutate_task_run_summary(
    run_id: int,
    mutator: Callable[[dict[str, Any]], dict[str, Any] | None],
) -> dict[str, Any] | None:
    """Apply ``mutator`` to ``summary`` under a row lock so concurrent batch writes cannot drop counters.

    ``mutator`` receives a shallow copy of the current summary and must return the next summary
    (or ``None`` to leave the row unchanged).
    """
    session = get_session()
    try:
        row = (
            session.query(ScheduledTaskRun)
            .filter(ScheduledTaskRun.id == int(run_id))
            .with_for_update()
            .first()
        )
        if not row:
            return None
        current = dict(row.summary) if isinstance(row.summary, dict) else {}
        updated = mutator(current)
        if updated is None:
            return current
        row.summary = updated
        flag_modified(row, "summary")
        session.add(row)
        session.commit()
        return updated
    except Exception as exc:
        session.rollback()
        logger.warning("task run summary mutate failed run_id=%s: %s", run_id, exc)
        return None
    finally:
        session.close()


def update_task_run_summary(run_id: int, summary: dict[str, Any]) -> None:
    """Shallow-merge ``summary`` into the locked row (preferred: ``mutate_task_run_summary`` for counters)."""

    def _merge(current: dict[str, Any]) -> dict[str, Any]:
        return {**current, **summary}

    mutate_task_run_summary(int(run_id), _merge)


def reopen_task_run(run_id: int) -> None:
    """Mark a task run in-progress again (e.g. background art backfill after sync phases)."""
    session = get_session()
    try:
        row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == int(run_id)).first()
        if not row:
            return
        row.status = "working"
        row.ended_at = None
        session.add(row)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def finish_task_run(
    run_id: int,
    *,
    status: str,
    summary: dict[str, Any] | None = None,
    error_message: str | None = None,
    skip_reason: str | None = None,
) -> None:
    session = get_session()
    try:
        row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == int(run_id)).first()
        if not row:
            return
        want = str(status).strip().lower()
        existing = row.summary if isinstance(row.summary, dict) else {}
        current = str(row.status or "").lower()
        # Stop / abandon already closed the run; do not let a finishing pipeline
        # promote it back to done/working.
        interrupted = bool(existing.get("interrupted")) or current == "stopped"
        if current == "stopped" and want in {"done", "working", "failed"}:
            if summary is not None:
                row.summary = {**existing, **summary, "interrupted": True}
                session.add(row)
                session.commit()
            return
        if current in {"stopped", "failed"} and interrupted and want in {"done", "working"}:
            if summary is not None:
                row.summary = {**existing, **summary, "interrupted": True}
                session.add(row)
                session.commit()
            return
        row.status = want
        row.ended_at = _utc_now()
        if error_message:
            row.error_message = str(error_message)[:4000]
        if skip_reason:
            row.skip_reason = str(skip_reason)[:256]
        if summary is not None:
            row.summary = {**existing, **summary}
        session.add(row)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        try:
            from services.task_run_cancel import clear_task_run_cancel

            clear_task_run_cancel(int(run_id))
        except Exception:
            pass
        session.close()
    maybe_prune_old_task_runs()


def record_skipped_task_run(*, task_key: str, trigger: str, skip_reason: str) -> int:
    session = get_session()
    try:
        now = _utc_now()
        row = ScheduledTaskRun(
            task_key=str(task_key).strip().lower(),
            trigger=str(trigger).strip().lower(),
            status="skipped",
            started_at=now,
            ended_at=now,
            skip_reason=str(skip_reason)[:256],
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return int(row.id)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _cancel_follow_up_jobs_for_task_run(session, task_run_id: int) -> int:
    """Fail queued art/NFO jobs tied to a task run that will not complete."""
    from sqlalchemy import String, cast, or_

    from services.worker import mark_claim_revoked

    tid = str(int(task_run_id))
    col = Job.payload["full_sync_task_run_id"]
    legacy = Job.payload["art_backfill_task_run_id"]
    refresh = Job.payload["placeholder_refresh_task_run_id"]
    match = or_(
        col.as_string() == tid,
        cast(col, String) == tid,
        legacy.as_string() == tid,
        cast(legacy, String) == tid,
        refresh.as_string() == tid,
        cast(refresh, String) == tid,
    )
    rows = (
        session.query(Job)
        .filter(
            Job.job_type.in_(("placeholder_art_refresh", "nfo_refresh")),
            Job.status.in_(("PENDING", "CLAIMED", "WORKING")),
            match,
        )
        .all()
    )
    n = 0
    for job in rows:
        was_claimed = str(job.status or "").upper() == "CLAIMED"
        job.status = "FAILED"
        job.error_message = "Parent task run abandoned"
        job.claim_token = None
        session.add(job)
        if was_claimed and job.id is not None:
            try:
                mark_claim_revoked(int(job.id))
            except Exception:
                pass
        n += 1
    return n


def _cancel_real_art_jobs_for_task_run(session, task_run_id: int) -> int:
    """Fail queued real-art jobs tied to ``payload.task_run_id``."""
    from services.worker import mark_claim_revoked

    tid = int(task_run_id)
    rows = (
        session.query(Job)
        .filter(
            Job.job_type.in_(("real_art_collect", "real_art_refresh", "real_art_revert")),
            Job.status.in_(("PENDING", "CLAIMED", "WORKING")),
        )
        .all()
    )
    n = 0
    for job in rows:
        payload = job.payload if isinstance(job.payload, dict) else {}
        try:
            if int(payload.get("task_run_id") or 0) != tid:
                continue
        except (TypeError, ValueError):
            continue
        was_claimed = str(job.status or "").upper() in {"CLAIMED", "WORKING"}
        job.status = "FAILED"
        job.error_message = "Parent task run abandoned"
        job.claim_token = None
        session.add(job)
        if was_claimed and job.id is not None:
            try:
                mark_claim_revoked(int(job.id))
            except Exception:
                pass
        n += 1
    return n


def mark_summary_interrupted(summary: dict[str, Any], *, ended_at: datetime, reason: str) -> dict[str, Any]:
    """Freeze live progress and mark phases interrupted for a user/restart Stop."""
    return _mark_phases_interrupted(summary, ended_at=ended_at, reason=reason)


def _mark_phases_interrupted(summary: dict[str, Any], *, ended_at: datetime, reason: str) -> dict[str, Any]:
    out = dict(summary)
    phases = out.get("phases")
    if isinstance(phases, list):
        iso = ended_at.isoformat()
        updated: list[dict[str, Any]] = []
        for phase in phases:
            p = dict(phase) if isinstance(phase, dict) else {}
            if str(p.get("status") or "").lower() == "working":
                p["status"] = "failed"
                if not p.get("ended_at"):
                    p["ended_at"] = iso
            updated.append(p)
        out["phases"] = updated
    progress = out.get("progress")
    if isinstance(progress, dict):
        prog = dict(progress)
        prog["overall_status"] = "STOPPED"
        inner = prog.get("progress")
        if isinstance(inner, dict):
            inner = dict(inner)
            inner["overall_status"] = "STOPPED"
            sections = inner.get("sections")
            if isinstance(sections, list):
                inner["sections"] = [
                    {
                        **(s if isinstance(s, dict) else {}),
                        "status": "failed"
                        if str((s or {}).get("status") or "").lower() == "working"
                        else (s or {}).get("status"),
                    }
                    for s in sections
                ]
            prog["progress"] = inner
        out["progress"] = prog
    # Freeze live bars: drop batch rows, keep phase done/total at the stop moment.
    live = out.get("live")
    if isinstance(live, dict) and live:
        try:
            from services.task_live_progress import freeze_task_live_on_interrupt

            frozen = freeze_task_live_on_interrupt(live)
            if isinstance(frozen, dict):
                out["live"] = frozen
        except Exception:
            # Still mark interrupted even if live freeze fails.
            pass
    for backfill_key in ("art_backfill", "nfo_backfill"):
        meta = out.get(backfill_key)
        if isinstance(meta, dict) and str(meta.get("status") or "").lower() == "working":
            closed = dict(meta)
            closed["status"] = "failed"
            out[backfill_key] = closed
    out["interrupted"] = True
    out["interruption_reason"] = reason
    out["wall_clock_ended_at"] = ended_at.isoformat()
    return out


def abandon_task_run(run_id: int, *, reason: str = "interrupted") -> bool:
    """Close a working task run after Stop or process restart (status ``stopped``).

    Reasons such as ``interrupted_by_restart`` are stored on ``error_message`` so
    the Tasks UI can show them under STOPPED. Plain user Stop uses
    ``stopped_by_user`` and the UI omits that redundant line.

    Also requests cooperative cancel so long sync pipelines can stop between
    phases, and fails queued art/NFO follow-up jobs for this run.
    """
    from services.task_run_cancel import request_task_run_cancel

    request_task_run_cancel(int(run_id))
    session = get_session()
    try:
        row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == int(run_id)).first()
        if not row or str(row.status or "").lower() != "working":
            return False
        now = _utc_now()
        reason_text = str(reason or "interrupted").strip() or "interrupted"
        summary = row.summary if isinstance(row.summary, dict) else {}
        summary = _mark_phases_interrupted(summary, ended_at=now, reason=reason_text)
        jobs_cancelled = _cancel_follow_up_jobs_for_task_run(session, int(run_id))
        jobs_cancelled += _cancel_real_art_jobs_for_task_run(session, int(run_id))
        row.status = "stopped"
        row.ended_at = now
        row.error_message = reason_text[:4000]
        row.summary = summary
        session.add(row)
        session.commit()
        logger.warning(
            "Abandoned task run id=%s task_key=%s reason=%s follow_up_jobs_failed=%s",
            run_id,
            row.task_key,
            reason_text,
            jobs_cancelled,
            extra={"emoji_type": "warning"},
        )
        return True
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _release_claimed_follow_up_jobs_for_task_run(session, task_run_id: int) -> int:
    """Return CLAIMED art/NFO jobs for ``task_run_id`` to PENDING after a process restart."""
    from sqlalchemy import String, cast, or_

    from services.worker import mark_claim_revoked

    tid = str(int(task_run_id))
    col = Job.payload["full_sync_task_run_id"]
    legacy = Job.payload["art_backfill_task_run_id"]
    refresh = Job.payload["placeholder_refresh_task_run_id"]
    match = or_(
        col.as_string() == tid,
        cast(col, String) == tid,
        legacy.as_string() == tid,
        cast(legacy, String) == tid,
        refresh.as_string() == tid,
        cast(refresh, String) == tid,
    )
    now = _utc_now()
    rows = (
        session.query(Job)
        .filter(
            Job.job_type.in_(("placeholder_art_refresh", "nfo_refresh")),
            Job.status == "CLAIMED",
            match,
        )
        .all()
    )
    n = 0
    for job in rows:
        token = str(job.claim_token or "") or None
        job.status = "PENDING"
        job.claim_token = None
        job.run_after = now
        job.updated_at = now
        session.add(job)
        if job.id is not None:
            try:
                mark_claim_revoked(int(job.id), claim_token=token)
            except Exception:
                pass
        n += 1
    return n


def resume_art_refresh_task_run_after_restart(task_run_id: int) -> bool:
    """Keep a calendar Art refresh sibling WORKING across process restart.

    Only CLAIMED follow-up jobs are returned to PENDING; queued work continues so
    Updating progress is not wiped by ``abandon_orphaned_working_task_runs``.
    Also clears a frozen live payload so heartbeats can advance Updating again.
    """
    from sqlalchemy.orm.attributes import flag_modified

    session = get_session()
    try:
        row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == int(task_run_id)).first()
        if not row or str(row.status or "").lower() != "working":
            return False
        if str(row.task_key or "").strip().lower() != "art_refresh":
            return False
        released = _release_claimed_follow_up_jobs_for_task_run(session, int(task_run_id))
        summary = dict(row.summary) if isinstance(row.summary, dict) else {}
        summary.pop("interrupted", None)
        summary.pop("interruption_reason", None)
        live = summary.get("live")
        if isinstance(live, dict) and live.get("frozen"):
            thawed = dict(live)
            thawed.pop("frozen", None)
            summary["live"] = thawed
        art = summary.get("art_backfill")
        if isinstance(art, dict) and str(art.get("status") or "").lower() == "failed":
            reopened = dict(art)
            reopened["status"] = "working"
            summary["art_backfill"] = reopened
        row.summary = summary
        flag_modified(row, "summary")
        session.add(row)
        session.commit()
        logger.info(
            "Resumed art_refresh task_run_id=%s after restart · released_claimed_jobs=%s",
            task_run_id,
            released,
            extra={"emoji_type": "info"},
        )
        return True
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def abandon_orphaned_working_task_runs(*, reason: str = "interrupted_by_restart") -> list[int]:
    """On process start: close any task rows left ``working`` after a crash/restart."""
    session = get_session()
    try:
        rows = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.status == "working").all()
        art_ids = [
            int(r.id)
            for r in rows
            if r and r.id is not None and str(r.task_key or "").strip().lower() == "art_refresh"
        ]
        ids = [
            int(r.id)
            for r in rows
            if r and r.id is not None and str(r.task_key or "").strip().lower() != "art_refresh"
        ]
    finally:
        session.close()
    for run_id in art_ids:
        try:
            resume_art_refresh_task_run_after_restart(run_id)
        except Exception as exc:
            logger.warning(
                "art_refresh resume after restart failed task_run_id=%s: %s",
                run_id,
                exc,
                extra={"emoji_type": "warning"},
            )
    abandoned: list[int] = []
    for run_id in ids:
        if abandon_task_run(run_id, reason=reason):
            abandoned.append(run_id)
    if abandoned:
        logger.warning(
            "Abandoned %s orphaned working task run(s) after restart: %s",
            len(abandoned),
            abandoned,
            extra={"emoji_type": "warning"},
        )
    return abandoned


def _task_keys_for_lookup(task_key: str) -> list[str]:
    """Expand legacy aliases so history lookups stay coherent across renames."""
    key = str(task_key or "").strip().lower()
    if not key:
        return []
    # calendar_only predates calendar_sync; treat them as one schedule for overdue / last-run.
    if key in {"calendar_sync", "calendar_only"}:
        return ["calendar_sync", "calendar_only"]
    return [key]


def get_working_run(task_key: str | None = None) -> ScheduledTaskRun | None:
    session = get_session()
    try:
        q = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.status == "working")
        if task_key:
            keys = _task_keys_for_lookup(task_key)
            if len(keys) == 1:
                q = q.filter(ScheduledTaskRun.task_key == keys[0])
            else:
                q = q.filter(ScheduledTaskRun.task_key.in_(keys))
        return q.order_by(ScheduledTaskRun.started_at.desc()).first()
    finally:
        session.close()


def get_working_run_for_status() -> ScheduledTaskRun | None:
    """Pick the working run that should drive the sidebar / ``/api/tasks/status`` pill.

    When several tasks are WORKING (for example Collections plus a calendar Art
    refresh follow-up), prefer the newest run that already has a ``summary.live``
    payload so the pill tracks Updating progress instead of a silent sibling.
    """
    session = get_session()
    try:
        rows = (
            session.query(ScheduledTaskRun)
            .filter(ScheduledTaskRun.status == "working")
            .order_by(ScheduledTaskRun.started_at.desc())
            .all()
        )
        if not rows:
            return None
        for row in rows:
            summary = row.summary if isinstance(row.summary, dict) else {}
            live = summary.get("live") if isinstance(summary.get("live"), dict) else None
            if live:
                return row
        return rows[0]
    finally:
        session.close()


def any_task_working() -> bool:
    return get_working_run() is not None


def _normalize_task_keys(task_keys: Iterable[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in task_keys or ():
        key = str(raw or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def prune_old_task_runs(*, older_than_days: int = TASK_RUN_RETENTION_DAYS) -> int:
    """Delete finished task runs older than ``older_than_days``. Never deletes working."""
    days = max(1, int(older_than_days or TASK_RUN_RETENTION_DAYS))
    cutoff = _utc_now() - timedelta(days=days)
    session = get_session()
    try:
        deleted = (
            session.query(ScheduledTaskRun)
            .filter(
                ScheduledTaskRun.status != "working",
                ScheduledTaskRun.started_at < cutoff,
            )
            .delete(synchronize_session=False)
        )
        session.commit()
        removed = int(deleted or 0)
        if removed:
            logger.info(
                f"Pruned {removed} scheduled_task_run row(s) older than {days} day(s)",
                extra={"emoji_type": "info"},
            )
        return removed
    except Exception as exc:
        session.rollback()
        logger.warning(f"scheduled_task_run prune failed: {exc}", extra={"emoji_type": "warning"})
        return 0
    finally:
        session.close()


def maybe_prune_old_task_runs(*, force: bool = False) -> int:
    """Throttled wrapper so frequent watchlist finishes do not hammer DELETE."""
    global _last_prune_monotonic
    now = time.monotonic()
    if not force and (now - _last_prune_monotonic) < _PRUNE_MIN_INTERVAL_SEC:
        return 0
    _last_prune_monotonic = now
    return prune_old_task_runs()


def list_recent_runs(
    *,
    limit: int | None = None,
    per_task: int | None = DEFAULT_HISTORY_PER_TASK,
    task_keys: Iterable[str] | None = None,
) -> list[ScheduledTaskRun]:
    """Return recent runs for the Tasks UI.

    Prefer ``per_task`` (last N per ``task_key``) so high-cadence jobs cannot
    exhaust a global top-N window. Pass ``limit`` alone for legacy global mode.
    """
    keys = _normalize_task_keys(task_keys)
    session = get_session()
    try:
        if per_task is None and limit is not None:
            q = session.query(ScheduledTaskRun)
            if keys:
                q = q.filter(ScheduledTaskRun.task_key.in_(keys))
            return (
                q.order_by(ScheduledTaskRun.started_at.desc())
                .limit(max(1, min(int(limit), 200)))
                .all()
            )

        n = max(1, min(int(per_task or DEFAULT_HISTORY_PER_TASK), MAX_HISTORY_PER_TASK))
        if not keys:
            keys = list(_KNOWN_TASK_KEYS)
            # Include any other keys that still have recent rows.
            extra = [
                str(k)
                for (k,) in session.query(ScheduledTaskRun.task_key).distinct().all()
                if str(k or "").strip()
            ]
            for k in extra:
                kl = k.strip().lower()
                if kl and kl not in keys:
                    keys.append(kl)

        by_id: dict[int, ScheduledTaskRun] = {}
        for key in keys:
            rows = (
                session.query(ScheduledTaskRun)
                .filter(ScheduledTaskRun.task_key == key)
                .order_by(ScheduledTaskRun.started_at.desc())
                .limit(n)
                .all()
            )
            for row in rows:
                by_id[int(row.id)] = row
        return sorted(
            by_id.values(),
            key=lambda r: r.started_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
    finally:
        session.close()


def latest_finished_run(task_key: str) -> ScheduledTaskRun | None:
    keys = _task_keys_for_lookup(task_key)
    if not keys:
        return None
    session = get_session()
    try:
        q = session.query(ScheduledTaskRun).filter(
            ScheduledTaskRun.status.in_(("done", "failed", "stopped", "skipped")),
        )
        if len(keys) == 1:
            q = q.filter(ScheduledTaskRun.task_key == keys[0])
        else:
            q = q.filter(ScheduledTaskRun.task_key.in_(keys))
        return q.order_by(ScheduledTaskRun.ended_at.desc().nullslast(), ScheduledTaskRun.started_at.desc()).first()
    finally:
        session.close()
