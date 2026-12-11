"""Soonest-due planning for the single collections_sync APScheduler job.

Replaces the old "hourly parent tick + recipe_is_due gating" model so the job
wakes when a recipe is actually due and Tasks can show honest next-run times.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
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


# A scheduled tick that did no work may not re-arm sooner than this (#221).
IDLE_REARM_MINUTES = 15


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


def collections_job_should_run(*, strict: bool = False) -> bool:
    """True when global Collections sync is on, or any recipe has its own enabled schedule.

    ``strict``: let database errors propagate instead of reading as "off", so a
    transient outage cannot remove the job (#221).
    """
    try:
        global_sched = get_schedule_for_task("collections_sync")
    except Exception:
        if strict:
            raise
        global_sched = {"enabled": False}
    if schedule_enabled(global_sched):
        return True
    for row in _enabled_recipe_due_rows(strict=strict):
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
    # Database errors propagate (callers retry); only a malformed global schedule is
    # treated as "global off" so recipes with their own valid schedules still run.
    global_sched = get_schedule_for_task("collections_sync")
    try:
        global_sched = normalize_schedule(global_sched)
    except ValueError:
        global_sched = {"enabled": False}

    rows = _enabled_recipe_due_rows(global_sched=global_sched, strict=True)
    candidates: list[datetime] = []

    for row in rows:
        sched = row.get("effective_schedule")
        if not isinstance(sched, dict) or not schedule_enabled(sched):
            continue
        window = row.get("active_window")
        if isinstance(window, dict) and window:
            window_candidates = _window_candidates(row, window, sched, when)
            if window_candidates is not None:
                candidates.extend(window_candidates)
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


def _month_day_date(year: int, month: int, day: int) -> date:
    """Calendar date for MM-DD, clamping day 29-31 to the month length."""
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last))


def _local_midnight_utc(day: date) -> datetime:
    from services.app_timezone import get_app_zone

    local = datetime(day.year, day.month, day.day, 0, 1, tzinfo=get_app_zone())
    return local.astimezone(timezone.utc)


def _next_boundary(month: int, day: int, today: date, *, offset_days: int) -> datetime:
    """Earliest local midnight (plus offset) for MM-DD that falls after today."""
    for year in (today.year, today.year + 1, today.year + 2):
        boundary = _month_day_date(year, month, day) + timedelta(days=offset_days)
        if boundary > today:
            return _local_midnight_utc(boundary)
    return _local_midnight_utc(_month_day_date(today.year + 2, month, day))


def _window_candidates(
    row: dict[str, Any],
    window: dict[str, Any],
    sched: dict[str, Any],
    when: datetime,
) -> list[datetime] | None:
    """Wake times for a seasonal recipe, mirroring ``run_all_enabled_recipes``.

    Returns ``None`` when the window is invalid (caller treats it as always active).
    An inactive recipe whose inactive action is already applied (or ``keep``) never
    counts as due; it only wakes when the window opens (#221).
    """
    from services.app_timezone import to_app_zone
    from services.collections.engine import (
        _applied_inactive_action,
        _inactive_action,
        _parse_month_day,
        window_is_active,
    )

    start = _parse_month_day(window.get("start"))
    end = _parse_month_day(window.get("end"))
    if start is None or end is None:
        return None

    today = to_app_zone(when).date()
    if window_is_active(window, when):
        return [
            _next_eligible_at(sched, row.get("last_run_at"), when),
            _next_boundary(end[0], end[1], today, offset_days=1),
        ]

    action = _inactive_action(window)
    summary = row.get("last_run_summary")
    applied = _applied_inactive_action(summary if isinstance(summary, dict) else None)
    if action != "keep" and applied != action:
        return [when]  # one run applies keep/clear/delete, then it settles
    return [_next_boundary(start[0], start[1], today, offset_days=0)]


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
    strict: bool = False,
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
                    CollectionRecipe.active_window,
                    CollectionRecipe.last_run_summary,
                )
                .filter(CollectionRecipe.enabled.is_(True))
                .order_by(CollectionRecipe.id)
                .all()
            )
    except Exception:
        if strict:
            raise
        return out

    for recipe_id, run_schedule, hours, last_run_at, active_window, last_run_summary in rows:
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
                "active_window": active_window,
                "last_run_summary": last_run_summary,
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
