"""Scheduled/manual runner for overlays_sync (enabled overlay recipes)."""

from __future__ import annotations

from core.logger import logger
from services.overlay_recipes import _json_safe_overlay_run_results, run_all_enabled_overlay_recipes
from services.task_run_history import begin_task_run, finish_task_run, get_working_run, record_skipped_task_run


def run_overlays_sync(*, trigger: str = "scheduled", recipe_ids: list[int] | None = None) -> dict:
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
    logger.info(
        f"Overlay sync started task_run_id={run_id} trigger={trigger}",
        extra={"emoji_type": "info"},
    )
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
        from services.task_run_cancel import TaskRunCancelled, task_run_cancel_scope

        with task_run_cancel_scope(int(run_id)):
            results = run_all_enabled_overlay_recipes(
                force=(trigger == "manual"),
                phases=phases,
                task_run_id=int(run_id),
                recipe_ids=recipe_ids,
            )
            status = "done" if int(results.get("failed") or 0) == 0 else "failed"
            error_message = None
            if status == "failed":
                error_message = f"{results['failed']} of {results.get('total', 0)} overlay(s) failed"
            from services.task_run_history import mutate_task_run_summary
            from services.task_run_phases import try_complete_overlay_sync_task_run

            safe_results = _json_safe_overlay_run_results(results)

            def _merge_results(summary: dict) -> dict:
                summary["overlays"] = safe_results
                if recipe_ids:
                    summary["overlay_scope"] = {"recipe_ids": [int(x) for x in recipe_ids]}
                return summary

            mutate_task_run_summary(int(run_id), _merge_results)
            try:
                from services.task_live_progress import publish_art_refresh_live

                publish_art_refresh_live(int(run_id), replace_active_units=True)
            except Exception as exc:
                logger.debug(f"overlays_sync art live seed skipped: {exc}", extra={"emoji_type": "debug"})
            run_finished = False
            if status == "failed":
                finish_task_run(run_id, status="failed", summary={"overlays": safe_results}, error_message=error_message)
                run_finished = True
            elif try_complete_overlay_sync_task_run(int(run_id)):
                run_finished = True
            else:
                logger.info(
                    f"Overlay sync orchestration finished; task_run_id={run_id} awaiting placeholder art",
                    extra={"emoji_type": "info"},
                )
            if run_finished:
                try:
                    from services.source_of_truth.scheduler import reschedule_task_after_completion

                    reschedule_task_after_completion("overlays_sync")
                except Exception as exc:
                    logger.warning(f"Overlays re-arm after run failed: {exc}", extra={"emoji_type": "warning"})
            return results
    except TaskRunCancelled:
        logger.info(
            f"Overlay sync stopped task_run_id={run_id}",
            extra={"emoji_type": "info"},
        )
        return {"status": "stopped", "task_run_id": int(run_id)}
    except Exception as exc:
        logger.error(f"Overlays sync run failed: {exc}", extra={"emoji_type": "error"})
        finish_task_run(run_id, status="failed", error_message=str(exc))
        raise