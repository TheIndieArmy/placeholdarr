"""Two-phase (Scanning -> Updating) live progress for overlays_sync."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from core.logger import logger

LIVE_KEY = "live"
OVERLAY_SYNC_RECIPES_KEY = "overlay_sync_recipes"
# Legacy keys removed at write time; readers may still see old rows in DB history.
_LEGACY_OVERLAY_ART_KEY = "overlay_art_by_recipe"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _recipe_unit_key(recipe_id: int) -> str:
    return f"recipe_{int(recipe_id)}"


def overlay_recipe_display_name(recipe_id: int) -> str:
    try:
        from services.overlay_recipes import get_recipe

        row = get_recipe(int(recipe_id))
        if row is not None:
            name = str(getattr(row, "name", "") or "").strip()
            if name:
                return name
    except Exception:
        pass
    return f"Overlay {int(recipe_id)}"


def is_overlay_sync_task(task_run_id: int) -> bool:
    from services.task_run_phases import _task_run_key

    return _task_run_key(int(task_run_id)) == "overlays_sync"


def _default_recipe_row(*, label: str, lane: str, scan_total: int = 0) -> dict[str, Any]:
    return {
        "label": str(label or "").strip() or "Overlay",
        "lane": str(lane or "").strip().lower() or "placeholder",
        "scan_done": 0,
        "scan_total": max(0, int(scan_total or 0)),
        "scan_needed": 0,
        "scan_skipped": 0,
        "scan_status": "pending",
        "update_done": 0,
        "update_total": 0,
        "batches_done": 0,
        "batches_total": 0,
        "update_failed": 0,
        "update_status": "pending",
        "in_flight": {},
    }


def _recipes_map(summary: dict[str, Any]) -> dict[str, Any]:
    raw = summary.get(OVERLAY_SYNC_RECIPES_KEY)
    if not isinstance(raw, dict):
        raw = summary.get(_LEGACY_OVERLAY_ART_KEY)
    if not isinstance(raw, dict):
        return {}
    return dict(raw)


def _recipe_row(summary: dict[str, Any], recipe_id: int) -> dict[str, Any]:
    recipes = _recipes_map(summary)
    key = str(int(recipe_id))
    row = recipes.get(key)
    if isinstance(row, dict):
        return dict(row)
    return _default_recipe_row(label=overlay_recipe_display_name(recipe_id), lane="placeholder")


def _set_recipe_row(summary: dict[str, Any], recipe_id: int, row: dict[str, Any]) -> None:
    recipes = _recipes_map(summary)
    recipes[str(int(recipe_id))] = row
    summary[OVERLAY_SYNC_RECIPES_KEY] = recipes
    summary.pop(_LEGACY_OVERLAY_ART_KEY, None)
    summary.pop("overlay_scope_totals", None)
    summary.pop("overlay_sync_active_recipe_id", None)


def seed_overlay_sync_recipes(
    task_run_id: int,
    eligible_rows: list[dict[str, Any]],
    *,
    scan_totals: dict[int, int] | None = None,
) -> None:
    from services.task_run_history import mutate_task_run_summary

    totals_map = scan_totals or {}

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        recipes: dict[str, Any] = {}
        for row in eligible_rows:
            rid = int(row.get("id") or 0)
            if rid < 1:
                continue
            label = str(row.get("name") or overlay_recipe_display_name(rid)).strip()
            lane = str(row.get("lane") or "placeholder").strip().lower()
            recipes[str(rid)] = _default_recipe_row(
                label=label,
                lane=lane,
                scan_total=int(totals_map.get(rid) or 0),
            )
        summary[OVERLAY_SYNC_RECIPES_KEY] = recipes
        summary.pop(_LEGACY_OVERLAY_ART_KEY, None)
        summary["overlay_sync_phase"] = "scanning"
        return summary

    mutate_task_run_summary(int(task_run_id), _mutator)
    publish_overlay_sync_live(int(task_run_id))


def apply_overlay_recipe_scan_totals(
    task_run_id: int,
    scan_totals: dict[int, int] | None = None,
) -> None:
    """Fill pre-count scan totals after recipe rows are already visible in live UI."""
    from services.task_run_history import mutate_task_run_summary

    totals_map = scan_totals or {}

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        for rid, total in totals_map.items():
            update_overlay_recipe_scan(
                summary,
                recipe_id=int(rid),
                scan_total=max(0, int(total or 0)),
            )
        return summary

    mutate_task_run_summary(int(task_run_id), _mutator)
    publish_overlay_sync_live(int(task_run_id))


def update_overlay_recipe_scan(
    summary: dict[str, Any],
    *,
    recipe_id: int,
    scan_done: int | None = None,
    scan_total: int | None = None,
    scan_needed: int | None = None,
    scan_skipped: int | None = None,
    scan_status: str | None = None,
) -> dict[str, Any]:
    row = _recipe_row(summary, recipe_id)
    if scan_done is not None:
        row["scan_done"] = max(0, int(scan_done))
    if scan_total is not None:
        incoming = max(0, int(scan_total))
        existing = max(0, int(row.get("scan_total") or 0))
        st = str(scan_status or row.get("scan_status") or "").strip().lower()
        # Never shrink a pre-seeded multi-library total mid-scan when attachment 1 finishes.
        row["scan_total"] = max(existing, incoming) if st == "working" else incoming
    if scan_needed is not None:
        row["scan_needed"] = max(0, int(scan_needed))
    if scan_skipped is not None:
        row["scan_skipped"] = max(0, int(scan_skipped))
    if scan_status is not None:
        row["scan_status"] = str(scan_status).strip().lower()
    _set_recipe_row(summary, recipe_id, row)
    return summary


def finish_overlay_recipe_scan(
    summary: dict[str, Any],
    *,
    recipe_id: int,
    scan_done: int,
    scan_total: int,
    scan_needed: int,
    scan_skipped: int = 0,
    failed: bool = False,
) -> dict[str, Any]:
    summary = update_overlay_recipe_scan(
        summary,
        recipe_id=recipe_id,
        scan_done=scan_done,
        scan_total=max(scan_total, scan_done),
        scan_needed=scan_needed,
        scan_skipped=scan_skipped,
        scan_status="failed" if failed else "done",
    )
    if failed:
        row = _recipe_row(summary, recipe_id)
        row["update_status"] = "skipped"
        row["update_total"] = 0
        row["update_done"] = 0
        row["batches_total"] = 0
        row["batches_done"] = 0
        _set_recipe_row(summary, recipe_id, row)
    return summary


def begin_overlay_updating_phase(
    task_run_id: int,
    *,
    per_recipe: dict[int, dict[str, int]],
) -> None:
    from services.task_run_history import mutate_task_run_summary

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        for rid, counts in per_recipe.items():
            row = _recipe_row(summary, rid)
            total = max(0, int(counts.get("update_total") or 0))
            batches = max(0, int(counts.get("batches_total") or 0))
            if total <= 0:
                row["update_status"] = "skipped"
                row["update_total"] = 0
                row["update_done"] = 0
                row["batches_total"] = 0
                row["batches_done"] = 0
            else:
                row["update_status"] = "pending"
                row["update_total"] = total
                row["update_done"] = 0
                row["batches_total"] = batches
                row["batches_done"] = 0
            _set_recipe_row(summary, rid, row)
        summary["overlay_sync_phase"] = "updating"
        return summary

    mutate_task_run_summary(int(task_run_id), _mutator)
    publish_overlay_sync_live(int(task_run_id))


def update_overlay_recipe_in_flight(
    summary: dict[str, Any],
    *,
    recipe_id: int,
    batch_index: int,
    done: int,
    status: str = "working",
) -> dict[str, Any]:
    row = _recipe_row(summary, recipe_id)
    cur_status = str(row.get("update_status") or "pending").strip().lower()
    if cur_status in ("skipped", "done"):
        return summary
    in_flight = dict(row.get("in_flight") or {}) if isinstance(row.get("in_flight"), dict) else {}
    bkey = str(int(batch_index))
    st = str(status or "working").strip().lower()
    if st in ("done", "failed"):
        in_flight.pop(bkey, None)
    else:
        in_flight[bkey] = max(0, int(done))
        if cur_status == "pending":
            row["update_status"] = "working"
    row["in_flight"] = in_flight
    _set_recipe_row(summary, recipe_id, row)
    return summary


def mark_overlay_recipe_batch_failed(
    task_run_id: int,
    *,
    recipe_id: int | None,
    batch_index: int | None = None,
    item_count: int = 0,
) -> None:
    if recipe_id is None:
        return
    from services.task_run_history import mutate_task_run_summary

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        row = _recipe_row(summary, int(recipe_id))
        in_flight = dict(row.get("in_flight") or {}) if isinstance(row.get("in_flight"), dict) else {}
        if batch_index is not None:
            in_flight.pop(str(int(batch_index)), None)
        row["in_flight"] = in_flight
        row["batches_done"] = int(row.get("batches_done") or 0) + 1
        row["update_failed"] = int(row.get("update_failed") or 0) + max(1, int(item_count or 0))
        row["update_done"] = int(row.get("update_done") or 0) + max(0, int(item_count or 0))
        if int(row.get("batches_done") or 0) >= int(row.get("batches_total") or 0):
            row["update_status"] = "failed"
            row["in_flight"] = {}
        _set_recipe_row(summary, int(recipe_id), row)
        summary[LIVE_KEY] = _overlay_live_with_seq(summary, rebuild_overlay_sync_live(summary))
        return summary

    try:
        mutate_task_run_summary(int(task_run_id), _mutator)
    except Exception as exc:
        logger.debug(f"overlay recipe batch failed mark skipped: {exc}", extra={"emoji_type": "debug"})


def reconcile_overlay_recipe_update_row(
    row: dict[str, Any],
    *,
    idle_no_worker_jobs: bool = False,
) -> bool:
    """Repair recipe Updating counters when batches finished but the row never closed.

    When ``idle_no_worker_jobs`` is true (no PENDING/CLAIMED overlay jobs for the sync),
  also close idle recipes that still show working with empty ``in_flight`` so the parent
    task can finish instead of sitting at 99%.
    """
    if not isinstance(row, dict):
        return False
    status = str(row.get("update_status") or "pending").strip().lower()
    if status in ("done", "skipped", "failed"):
        return False
    in_flight = row.get("in_flight") if isinstance(row.get("in_flight"), dict) else {}
    if in_flight:
        return False

    batches_total = int(row.get("batches_total") or 0)
    batches_done = int(row.get("batches_done") or 0)
    update_total = int(row.get("update_total") or 0)
    update_done = int(row.get("update_done") or 0)
    changed = False

    if update_total <= 0:
        row["update_status"] = "skipped"
        row["in_flight"] = {}
        return True

    if batches_total > 0 and batches_done >= batches_total:
        if update_done < update_total:
            row["update_done"] = update_total
            changed = True
        row["update_status"] = "done"
        row["in_flight"] = {}
        return True

    if update_done >= update_total and (batches_total <= 0 or batches_done >= batches_total):
        row["update_status"] = "done"
        row["in_flight"] = {}
        return changed or status != "done"

    if not idle_no_worker_jobs or status not in ("working", "pending"):
        return changed

    recipe_id = row.get("recipe_id") or row.get("id")
    if batches_total > 0 and batches_done < batches_total:
        row["batches_done"] = batches_total
        changed = True
    if update_done < update_total:
        row["update_done"] = update_total
        changed = True
    row["update_status"] = "done"
    row["in_flight"] = {}
    logger.info(
        f"Overlay sync reconciled idle recipe row to done recipe_id={recipe_id!r} "
        f"(no overlay worker jobs left; re-run sync if items were missed)",
        extra={"emoji_type": "info"},
    )
    return True


def _refresh_overlay_recipe_update_status(row: dict[str, Any]) -> None:
    """Set update_status from batch/item counters after a bump."""
    reconcile_overlay_recipe_update_row(row, idle_no_worker_jobs=False)
    status = str(row.get("update_status") or "pending").strip().lower()
    update_total = int(row.get("update_total") or 0)
    if status not in ("done", "skipped", "failed") and update_total > 0:
        row["update_status"] = "working"


def bump_overlay_recipe_update(
    summary: dict[str, Any],
    *,
    recipe_id: int,
    items_processed: int = 0,
    batches_done_inc: int = 0,
    failed_inc: int = 0,
    completed_batch_index: int | None = None,
) -> dict[str, Any]:
    row = _recipe_row(summary, recipe_id)
    if completed_batch_index is not None:
        in_flight = dict(row.get("in_flight") or {}) if isinstance(row.get("in_flight"), dict) else {}
        in_flight.pop(str(int(completed_batch_index)), None)
        row["in_flight"] = in_flight
    if batches_done_inc:
        row["batches_done"] = int(row.get("batches_done") or 0) + int(batches_done_inc)
    if items_processed:
        row["update_done"] = int(row.get("update_done") or 0) + max(0, int(items_processed))
    if failed_inc:
        row["update_failed"] = int(row.get("update_failed") or 0) + int(failed_inc)
    _refresh_overlay_recipe_update_status(row)
    _set_recipe_row(summary, recipe_id, row)
    return summary


# Backward-compatible alias for worker hooks.
bump_overlay_recipe_art_progress = bump_overlay_recipe_update


def _unit_status_from_counts(*, done: int, total: int, explicit: str | None = None) -> str:
    if explicit in ("failed", "skipped", "done", "working", "pending"):
        if explicit == "pending" and total > 0 and done > 0:
            return "working"
        return explicit
    if total <= 0:
        return "skipped"
    if done >= total:
        return "done"
    if done > 0:
        return "working"
    return "pending"


def _rollup_phase(
    recipes: dict[str, Any],
    *,
    phase: str,
) -> tuple[int, int, str, list[dict[str, Any]], list[dict[str, Any]]]:
    units: list[dict[str, Any]] = []
    done_sum = 0
    total_sum = 0
    recipes_finished = 0
    scan_titles_done = 0
    scan_titles_needed = 0
    scan_titles_skipped = 0
    any_working = False
    any_pending = False
    all_skipped = True
    any_failed = False

    ordered_keys = sorted(recipes.keys(), key=lambda k: int(k) if str(k).isdigit() else k)
    for key in ordered_keys:
        row = recipes.get(key)
        if not isinstance(row, dict):
            continue
        rid = int(key) if str(key).isdigit() else 0
        label = str(row.get("label") or overlay_recipe_display_name(rid))
        unit_key = _recipe_unit_key(rid) if rid else str(key)

        if phase == "scanning":
            done = int(row.get("scan_done") or 0)
            total = int(row.get("scan_total") or 0)
            needed = int(row.get("scan_needed") or 0)
            skipped_n = int(row.get("scan_skipped") or 0)
            explicit = str(row.get("scan_status") or "pending").lower()
            metrics = [
                {"label": "Scanned", "value": f"{done} / {max(total, done) if total or done else 0}"},
                {"label": "Needs update", "value": needed},
                {"label": "No change", "value": skipped_n},
            ]
            scan_titles_done += done
            scan_titles_needed += needed
            scan_titles_skipped += skipped_n
        else:
            committed_done = int(row.get("update_done") or 0)
            total = int(row.get("update_total") or 0)
            in_flight_map = row.get("in_flight") if isinstance(row.get("in_flight"), dict) else {}
            in_flight_done = sum(max(0, int(v or 0)) for v in in_flight_map.values())
            done = committed_done + in_flight_done
            if total > 0:
                done = min(done, total)
            explicit = str(row.get("update_status") or "pending").lower()
            if in_flight_map and explicit == "pending":
                explicit = "working"
            metrics = [
                {"label": "Items updated", "value": f"{done} / {total}" if total else done},
                {
                    "label": "Batches",
                    "value": f"{int(row.get('batches_done') or 0)} / {int(row.get('batches_total') or 0)}",
                },
                {"label": "Failed", "value": int(row.get("update_failed") or 0)},
            ]

        status = _unit_status_from_counts(done=done, total=total, explicit=explicit)
        if status != "skipped":
            all_skipped = False
        if status == "working":
            any_working = True
        if status == "pending":
            any_pending = True
        if status == "failed":
            any_failed = True
        if status in ("done", "skipped", "failed"):
            recipes_finished += 1
        if status != "skipped":
            done_sum += done
            total_sum += total

        units.append(
            {
                "key": unit_key,
                "label": label,
                "done": done,
                "total": total,
                "status": status,
                "metrics": metrics,
            }
        )

    if not units:
        return 0, 0, "pending", [], []
    if phase == "scanning":
        parent_done = done_sum
        parent_total = total_sum
        phase_metrics = [
            {"label": "Overlays scanned", "value": f"{recipes_finished} / {len(units)}"},
            {"label": "Titles scanned", "value": scan_titles_done},
            {"label": "Needs update", "value": scan_titles_needed},
            {"label": "No change", "value": scan_titles_skipped},
        ]
    else:
        parent_done = done_sum
        parent_total = total_sum
        phase_metrics = []

    if any_working or (any_pending and (recipes_finished > 0 or done_sum > 0)):
        phase_status = "working"
    elif any_pending:
        phase_status = "pending"
    elif any_failed:
        phase_status = "failed"
    elif all_skipped:
        phase_status = "skipped"
        parent_done = 0
        parent_total = 0
    else:
        phase_status = "done"
    return parent_done, parent_total, phase_status, units, phase_metrics


def rebuild_overlay_sync_live(summary: dict[str, Any]) -> dict[str, Any]:
    recipes = _recipes_map(summary)
    scan_done, scan_total, scan_status, scan_units, scan_metrics = _rollup_phase(recipes, phase="scanning")
    upd_done, upd_total, upd_status, upd_units, upd_metrics = _rollup_phase(recipes, phase="updating")

    overlay_phase = str(summary.get("overlay_sync_phase") or "scanning").strip().lower()
    if overlay_phase == "scanning" and recipes and scan_status == "pending":
        # Pre-count and first recipe scan have started; do not leave Scanning pending.
        scan_status = "working"
    if scan_status not in ("done", "skipped", "failed") or overlay_phase == "scanning":
        active_key = "scanning"
        active_label = "Scanning"
        units_done, units_total = scan_done, scan_total
        unit_label = "titles"
    else:
        active_key = "updating"
        active_label = "Updating"
        units_done, units_total = upd_done, upd_total
        unit_label = "items"

    phases: list[dict[str, Any]] = [
        {
            "key": "scanning",
            "label": "Scanning",
            "done": scan_done,
            "total": scan_total,
            "status": scan_status,
            "metrics": scan_metrics,
            "units": scan_units,
        },
        {
            "key": "updating",
            "label": "Updating",
            "done": upd_done,
            "total": upd_total,
            "status": (
                upd_status
                if overlay_phase == "updating" or scan_status in ("done", "skipped", "failed")
                else "pending"
            ),
            "metrics": upd_metrics,
            "units": upd_units,
        },
    ]

    return {
        "kind": "overlays_sync",
        "label": "Overlay sync",
        "stage": active_key,
        "stage_label": active_label,
        "units_done": units_done,
        "units_total": units_total,
        "unit_label": unit_label,
        "phases": phases,
        "detail_sections": [],
        "active_units": [],
    }


def _iso_z(stamp: datetime) -> str:
    return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _overlay_live_with_seq(summary: dict[str, Any], live: dict[str, Any]) -> dict[str, Any]:
    prev = summary.get(LIVE_KEY) if isinstance(summary.get(LIVE_KEY), dict) else {}
    seq = int(prev.get("seq") or 0) + 1
    stamp = _utc_now()
    total = max(0, int(live.get("units_total") or 0))
    done = max(0, int(live.get("units_done") or 0))
    phases = live.get("phases") if isinstance(live.get("phases"), list) else []
    phases_open = any(str(p.get("status") or "").lower() in ("working", "pending") for p in phases if isinstance(p, dict))
    stage_key = str(live.get("stage") or "working").strip().lower()
    if total > 0:
        done = min(done, total)
        overall_pct = int(round((100.0 * done) / total))
        if done < total or phases_open:
            overall_pct = min(overall_pct, 99)
    elif phases_open or stage_key in ("scanning", "updating", "queued"):
        # Totals are not known yet (recipe rows seeded, pre-count still running).
        # Stay in progress without looking almost done.
        overall_pct = 0
        done = 0
    else:
        overall_pct = 100
        done = 0
    return {
        **live,
        "seq": seq,
        "updated_at": _iso_z(stamp),
        "overall_pct": max(0, min(100, overall_pct)),
        "units_done": done,
    }


def publish_overlay_sync_live(task_run_id: int) -> dict[str, Any] | None:
    from services.task_run_history import mutate_task_run_summary

    saved: dict[str, Any] | None = None

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        nonlocal saved
        live = _overlay_live_with_seq(summary, rebuild_overlay_sync_live(summary))
        summary[LIVE_KEY] = live
        saved = live
        return summary

    try:
        mutate_task_run_summary(int(task_run_id), _mutator)
    except Exception as exc:
        logger.debug(f"overlay sync live publish skipped: {exc}", extra={"emoji_type": "debug"})
        return None
    return saved


def apply_overlay_sync_art_live_into_summary(
    summary: dict[str, Any],
    *,
    task_run_id: int,
    active_batch: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    del task_run_id
    if isinstance(active_batch, dict):
        rid_raw = active_batch.get("recipe_id")
        if rid_raw is None:
            layout = active_batch.get("layout_art")
            if isinstance(layout, dict) and layout.get("recipe_id") is not None:
                rid_raw = layout.get("recipe_id")
        idx_raw = active_batch.get("index")
        if rid_raw is not None and idx_raw is not None:
            try:
                summary = update_overlay_recipe_in_flight(
                    summary,
                    recipe_id=int(rid_raw),
                    batch_index=int(idx_raw),
                    done=int(active_batch.get("done") or 0),
                    status=str(active_batch.get("status") or "working"),
                )
            except Exception:
                pass
    summary[LIVE_KEY] = _overlay_live_with_seq(summary, rebuild_overlay_sync_live(summary))
    return summary[LIVE_KEY]


def apply_overlay_real_art_live_into_summary(
    task_run_id: int,
    *,
    recipe_id: int | None,
    phase: str,
    scanned: int,
    queued: int,
    scan_total: int = 0,
    scan_unchanged: int = 0,
    scan_skipped: int = 0,
    batches_done: int = 0,
    batches_total: int = 0,
    applied: int = 0,
    skipped: int = 0,
    failed: int = 0,
    reverted: int = 0,
    active_batch: dict[str, Any] | None = None,
    replace_active_units: bool = False,
) -> dict[str, Any] | None:
    del reverted, replace_active_units
    from services.task_run_history import mutate_task_run_summary

    phase_key = str(phase or "scanning").strip().lower()
    rid = int(recipe_id) if recipe_id is not None else None
    if rid is None and isinstance(active_batch, dict) and active_batch.get("recipe_id") is not None:
        rid = int(active_batch["recipe_id"])

    saved: dict[str, Any] | None = None

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        nonlocal saved
        if rid is not None and phase_key == "scanning":
            summary = update_overlay_recipe_scan(
                summary,
                recipe_id=rid,
                scan_done=int(scanned),
                scan_total=max(int(scan_total), int(scanned)),
                scan_needed=int(queued),
                scan_skipped=max(int(scan_unchanged), int(scan_skipped)),
                scan_status="working",
            )
        elif rid is not None and phase_key in ("uploading", "done") and isinstance(active_batch, dict):
            idx_raw = active_batch.get("index")
            if idx_raw is not None:
                summary = update_overlay_recipe_in_flight(
                    summary,
                    recipe_id=rid,
                    batch_index=int(idx_raw),
                    done=int(active_batch.get("done") or 0),
                    status=str(active_batch.get("status") or "working"),
                )
        live = _overlay_live_with_seq(summary, rebuild_overlay_sync_live(summary))
        summary[LIVE_KEY] = live
        saved = live
        return summary

    mutate_task_run_summary(int(task_run_id), _mutator)
    return saved


def publish_overlay_recipe_determine_live(
    task_run_id: int,
    *,
    recipe_id: int,
    scanned: int,
    total: int,
    needed: int = 0,
) -> dict[str, Any] | None:
    from services.task_run_history import mutate_task_run_summary

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        skipped = max(0, int(scanned) - int(needed)) if int(scanned) else 0
        status = "done" if int(total) > 0 and int(scanned) >= int(total) else "working"
        return update_overlay_recipe_scan(
            summary,
            recipe_id=int(recipe_id),
            scan_done=int(scanned),
            scan_total=int(total),
            scan_needed=int(needed),
            scan_skipped=skipped,
            scan_status=status,
        )

    mutate_task_run_summary(int(task_run_id), _mutator)
    return publish_overlay_sync_live(int(task_run_id))


def overlay_sync_work_still_open(summary: dict[str, Any]) -> bool:
    recipes = _recipes_map(summary)
    if not recipes:
        return False
    overlay_phase = str(summary.get("overlay_sync_phase") or "").strip().lower()
    if overlay_phase == "scanning":
        for row in recipes.values():
            if not isinstance(row, dict):
                continue
            st = str(row.get("scan_status") or "pending").lower()
            if st in ("pending", "working"):
                return True
            done = int(row.get("scan_done") or 0)
            total = int(row.get("scan_total") or 0)
            if total > 0 and done < total and st != "done":
                return True
    if overlay_phase == "updating" or overlay_phase == "":
        for row in recipes.values():
            if not isinstance(row, dict):
                continue
            st = str(row.get("update_status") or "pending").lower()
            if st in ("pending", "working"):
                total = int(row.get("update_total") or 0)
                if total > 0:
                    return True
            done = int(row.get("update_done") or 0)
            total = int(row.get("update_total") or 0)
            if total > 0 and done < total and st not in ("skipped", "done"):
                return True
    art = summary.get("art_backfill") if isinstance(summary.get("art_backfill"), dict) else {}
    if str(art.get("status") or "").strip().lower() == "working":
        return True
    return False