"""Soonest-due planning for the single collections_sync APScheduler job.

Replaces the old "hourly parent tick + recipe_is_due gating" model so the job
wakes when a recipe is actually due and Tasks can show honest next-run times.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from services.postgres.db import session_scope
from services.postgres.models import CollectionRecipe
from services.task_schedule import (
    describe_schedule,
    get_schedule_for_task,
    next_occurrence_after,
    normalize_schedule,
    recipe_schedule_from_legacy_hours,
    schedule_enabled,
)

# Matches recipe_is_due early window so the job wakes when eligibility opens.
_DUE_GRACE = timedelta(minutes=5)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def recipe_override_count() -> int:
    """How many enabled recipes use their own schedule (not follow-global)."""
    n = 0
    for row in _enabled_recipe_due_rows():
        if row.get("has_override"):
            n += 1
    return n


def collections_job_should_run() -> bool:
    """True when global Collections sync is on, or any recipe has its own enabled schedule."""
    try:
        global_sched = get_schedule_for_task("collections_sync")
    except Exception:
        global_sched = {"enabled": False}
    if schedule_enabled(global_sched):
        return True
    for row in _enabled_recipe_due_rows():
        sched = row.get("effective_schedule")
        if isinstance(sched, dict) and schedule_enabled(sched):
            return True
    return False


def collections_tasks_schedule_label() -> str:
    """User-facing schedule line for Activity → Tasks (configured global, not parent tick)."""
    try:
        global_sched = get_schedule_for_task("collections_sync")
    except Exception:
        global_sched = {"enabled": False, "mode": "interval", "interval_hours": None}
    try:
        global_sched = normalize_schedule(global_sched)
    except ValueError:
        pass

    overrides = recipe_override_count()
    if schedule_enabled(global_sched):
        label = describe_schedule(global_sched)
        if overrides:
            noun = "override" if overrides == 1 else "overrides"
            return f"{label} ({overrides} recipe {noun})"
        return label

    if overrides:
        noun = "schedule" if overrides == 1 else "schedules"
        return f"Recipe {noun} only ({overrides} custom)"
    return describe_schedule(global_sched)


def collections_soonest_next_run(*, now: datetime | None = None) -> datetime | None:
    """Earliest time any enabled recipe (or empty global cadence) should wake.

    Returns None when nothing should be scheduled. Times are timezone-aware UTC.
    """
    when = _aware(now or _utc_now())
    try:
        global_sched = get_schedule_for_task("collections_sync")
    except Exception:
        return None
    try:
        global_sched = normalize_schedule(global_sched)
    except ValueError:
        return None

    rows = _enabled_recipe_due_rows(global_sched=global_sched)
    candidates: list[datetime] = []

    for row in rows:
        sched = row.get("effective_schedule")
        if not isinstance(sched, dict) or not schedule_enabled(sched):
            continue
        candidates.append(_next_eligible_at(sched, row.get("last_run_at"), when))

    if not candidates and schedule_enabled(global_sched):
        # No enabled recipes (or none with a runnable schedule): keep global cadence.
        from services.task_run_history import latest_finished_run

        last = latest_finished_run("collections_sync")
        last_at = None
        if last and getattr(last, "ended_at", None):
            last_at = _aware(last.ended_at)
        candidates.append(_next_eligible_at(global_sched, last_at, when))

    if not candidates:
        return None
    return min(candidates)


def _next_eligible_at(
    sched: dict[str, Any],
    last_run_at: datetime | None,
    now: datetime,
) -> datetime:
    """When recipe_is_due would first become true for this schedule."""
    if last_run_at is None:
        return now
    last = _aware(last_run_at)
    nxt = next_occurrence_after(sched, last)
    eligible = _aware(nxt) - _DUE_GRACE
    if eligible <= now:
        return now
    return eligible


def _enabled_recipe_due_rows(
    *,
    global_sched: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if global_sched is None:
        try:
            global_sched = normalize_schedule(get_schedule_for_task("collections_sync"))
        except Exception:
            global_sched = {"enabled": False}

    out: list[dict[str, Any]] = []
    try:
        with session_scope() as session:
            rows = (
                session.query(
                    CollectionRecipe.id,
                    CollectionRecipe.run_schedule,
                    CollectionRecipe.run_interval_hours,
                    CollectionRecipe.last_run_at,
                )
                .filter(CollectionRecipe.enabled.is_(True))
                .order_by(CollectionRecipe.id)
                .all()
            )
    except Exception:
        return out

    for recipe_id, run_schedule, hours, last_run_at in rows:
        override: dict[str, Any] | None = None
        has_override = False
        if isinstance(run_schedule, dict) and run_schedule:
            try:
                override = normalize_schedule(run_schedule)
                has_override = True
            except ValueError:
                override = recipe_schedule_from_legacy_hours(hours)
                has_override = override is not None
        else:
            override = recipe_schedule_from_legacy_hours(hours)
            has_override = override is not None

        effective = override if isinstance(override, dict) else global_sched
        out.append(
            {
                "id": int(recipe_id),
                "last_run_at": last_run_at,
                "has_override": has_override,
                "effective_schedule": effective,
            }
        )
    return out


def collections_tick_did_work(results: dict[str, Any] | None) -> bool:
    """True when a collections tick created/updated/cleared something (not only not-due skips)."""
    if not isinstance(results, dict):
        return False
    if int(results.get("ok") or 0) > 0 or int(results.get("failed") or 0) > 0:
        return True
    recipes = results.get("recipes")
    if not isinstance(recipes, dict):
        return False
    for summary in recipes.values():
        if not isinstance(summary, dict):
            continue
        status = str(summary.get("status") or "").strip().lower()
        if status in {"ok", "error", "cleared", "removed"}:
            return True
        if summary.get("window_cleared") or summary.get("when_inactive_applied"):
            return True
        if status not in {"skipped", "dormant", ""}:
            return True
    return False
