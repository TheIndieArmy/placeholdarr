"""Scheduled/manual runner for the collections_sync maintenance task."""
from __future__ import annotations

from core.logger import logger
from services.collections.engine import run_all_enabled_recipes
from services.collections.schedule_planning import collections_tick_did_work
from services.task_run_history import begin_task_run, finish_task_run, get_working_run, record_skipped_task_run


def _rearm_after_idle_tick(trigger: str) -> None:
    """Hold the next scheduled wake back after a skipped or failed tick (#221)."""
    if trigger != "scheduled":
        return
    try:
        from services.source_of_truth.scheduler import reschedule_task_after_completion

        reschedule_task_after_completion("collections_sync", idle=True)
    except Exception as exc:
        logger.warning(f"Collections re-arm after idle tick failed: {exc}", extra={"emoji_type": "warning"})


def run_collections_sync(*, trigger: str = "scheduled") -> dict:
    """Run all enabled collection recipes under a tracked task run."""
    if get_working_run("collections_sync"):
        # Scheduled overlaps (for example right after a watchdog restart) stay quiet;
        # manual attempts still get a visible skipped row.
        if trigger != "scheduled":
            record_skipped_task_run(
                task_key="collections_sync",
                trigger=trigger,
                skip_reason="collections sync already running",
            )
        _rearm_after_idle_tick(trigger)
        return {"status": "skipped"}

    run_id = begin_task_run(task_key="collections_sync", trigger=trigger)
    try:
        from services.task_schedule import get_schedule_for_task, schedule_interval_hours

        global_sched = get_schedule_for_task("collections_sync")
        default_hours = schedule_interval_hours(global_sched) or 24
        # Manual trigger forces all active recipes; scheduled wakes only run due ones
        # (job next_run is soonest-due across recipes, #207).
        results = run_all_enabled_recipes(force=(trigger == "manual"), default_interval_hours=default_hours)

        if trigger == "scheduled" and not collections_tick_did_work(results):
            finish_task_run(
                run_id,
                status="skipped",
                summary={"collections": results},
                error_message="no recipes due",
            )
        else:
            status = "done" if results.get("failed", 0) == 0 else "failed"
            error_message = None
            if status == "failed":
                error_message = f"{results['failed']} of {results['total']} recipe(s) failed"
            finish_task_run(run_id, status=status, summary={"collections": results}, error_message=error_message)

        from services.source_of_truth.scheduler import reschedule_task_after_completion

        idle = trigger == "scheduled" and not collections_tick_did_work(results)
        reschedule_task_after_completion("collections_sync", idle=idle)
        return results
    except Exception as exc:
        logger.error(f"Collections sync run failed: {exc}", extra={"emoji_type": "error"})
        finish_task_run(run_id, status="failed", error_message=str(exc))
        _rearm_after_idle_tick(trigger)
        raise
