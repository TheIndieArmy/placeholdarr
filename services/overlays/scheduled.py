"""Scheduled/manual runner for overlays_sync (enabled overlay recipes)."""

from __future__ import annotations

from core.logger import logger
from services.overlay_recipes import run_all_enabled_overlay_recipes
from services.task_run_history import begin_task_run, finish_task_run, get_working_run, record_skipped_task_run


def run_overlays_sync(*, trigger: str = "scheduled") -> dict:
    """Run all enabled overlay recipes that have library attachments."""
    if get_working_run("overlays_sync"):
        if trigger != "scheduled":
            record_skipped_task_run(
                task_key="overlays_sync",
                trigger=trigger,
                skip_reason="overlays sync already running",
            )
        return {"status": "skipped"}

    run_id = begin_task_run(task_key="overlays_sync", trigger=trigger)
    phases = None
    try:
        from services.task_live_progress import OVERLAYS_SYNC_PHASES, seed_sync_live_phases
        from services.task_run_phases import TaskRunPhaseTracker

        seed_sync_live_phases(
            int(run_id),
            kind="overlays_sync",
            label="Overlay sync",
            phase_defs=OVERLAYS_SYNC_PHASES,
        )
        phases = TaskRunPhaseTracker(int(run_id))
    except Exception as exc:
        logger.debug(f"overlays_sync live seed skipped: {exc}", extra={"emoji_type": "debug"})

    try:
        results = run_all_enabled_overlay_recipes(force=(trigger == "manual"), phases=phases)
        status = "done" if int(results.get("failed") or 0) == 0 else "failed"
        error_message = None
        if status == "failed":
            error_message = f"{results['failed']} of {results.get('total', 0)} overlay(s) failed"
        finish_task_run(run_id, status=status, summary={"overlays": results}, error_message=error_message)
        try:
            from services.source_of_truth.scheduler import reschedule_task_after_completion

            reschedule_task_after_completion("overlays_sync")
        except Exception as exc:
            logger.warning(f"Overlays re-arm after run failed: {exc}", extra={"emoji_type": "warning"})
        return results
    except Exception as exc:
        logger.error(f"Overlays sync run failed: {exc}", extra={"emoji_type": "error"})
        finish_task_run(run_id, status="failed", error_message=str(exc))
        raise