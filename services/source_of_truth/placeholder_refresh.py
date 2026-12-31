"""Unified placeholder refresh intent + apply-scope orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import AppConfig

PENDING_REFRESH_KEY = "PLACEHOLDER_REFRESH_PENDING"
PENDING_REFRESH_VERSION = 1

PLACEHOLDER_REFRESH_TASK_RUN_ID_KEY = "placeholder_refresh_task_run_id"
PLACEHOLDER_REFRESH_RUN_ID_KEY = "placeholder_refresh_run_id"
PLACEHOLDER_REFRESH_SUBSTEP_KEY = "placeholder_refresh_substep"

from services.task_run_history import begin_task_run, finish_task_run, update_task_run_summary


_VALID_ART_SCOPES = frozenset({"all", "coming_soon", "tv_new_ep", "coming_soon_and_tv"})


def _empty_intent(*, source: str | None = None) -> dict[str, Any]:
    return {
        "version": PENDING_REFRESH_VERSION,
        "metadata": False,
        "art": False,
        "templates": False,
        # Narrow art refresh: all | coming_soon | tv_new_ep | coming_soon_and_tv
        "art_scope": "all",
        # Optional layout-designer filter (kinds/variants); full=true clears narrowing.
        "layout_art": None,
        "source": str(source or "").strip(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def _normalize_layout_art(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    kinds = sorted(
        {
            str(k).strip().lower()
            for k in (raw.get("kinds") or [])
            if str(k).strip().lower() in {"movie", "tv", "episode"}
        }
    )
    variants = sorted(
        {
            str(v).strip().lower()
            for v in (raw.get("variants") or [])
            if str(v).strip().lower() in {"default", "coming_soon"}
        }
    )
    full = bool(raw.get("full"))
    if full:
        return {
            "full": True,
            "kinds": ["movie", "tv", "episode"],
            "variants": ["default", "coming_soon"],
            "reason": str(raw.get("reason") or "full"),
        }
    if not kinds:
        return None
    return {
        "full": False,
        "kinds": kinds,
        "variants": variants or ["default", "coming_soon"],
        "reason": str(raw.get("reason") or "changed_profiles"),
    }


def _merge_layout_art(prior: Any, incoming: Any) -> dict[str, Any] | None:
    left = _normalize_layout_art(prior)
    right = _normalize_layout_art(incoming)
    if left is None:
        return right
    if right is None:
        return left
    if left.get("full") or right.get("full"):
        return {
            "full": True,
            "kinds": ["movie", "tv", "episode"],
            "variants": ["default", "coming_soon"],
            "reason": "merged_full",
        }
    kinds = sorted(set(left.get("kinds") or []) | set(right.get("kinds") or []))
    variants = sorted(set(left.get("variants") or []) | set(right.get("variants") or []))
    return {
        "full": False,
        "kinds": kinds,
        "variants": variants or ["default", "coming_soon"],
        "reason": "merged_profiles",
    }


def _normalize_art_scope(raw: Any, *, art: bool) -> str:
    if not art:
        return "all"
    scope = str(raw.get("art_scope") if isinstance(raw, dict) else raw or "").strip().lower()
    if not scope and isinstance(raw, dict) and raw.get("art_coming_soon_only"):
        scope = "coming_soon"
    return scope if scope in _VALID_ART_SCOPES else "all"


def _merge_art_scopes(prior: str, new: str) -> str:
    """Combine pending narrow art scopes; ``all`` always wins."""
    left = str(prior or "all").strip().lower() or "all"
    right = str(new or "all").strip().lower() or "all"
    if left == "all" or right == "all":
        return "all"
    parts: set[str] = set()
    for scope in (left, right):
        if scope == "coming_soon":
            parts.add("cs")
        elif scope == "tv_new_ep":
            parts.add("tv")
        elif scope == "coming_soon_and_tv":
            parts.update({"cs", "tv"})
        else:
            return "all"
    if parts == {"cs"}:
        return "coming_soon"
    if parts == {"tv"}:
        return "tv_new_ep"
    if parts == {"cs", "tv"}:
        return "coming_soon_and_tv"
    return "all"


def _normalize_intent(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return _empty_intent()
    out = _empty_intent(source=str(raw.get("source") or "").strip())
    out["version"] = int(raw.get("version") or PENDING_REFRESH_VERSION)
    out["metadata"] = bool(raw.get("metadata"))
    out["art"] = bool(raw.get("art"))
    out["templates"] = bool(raw.get("templates"))
    out["art_scope"] = _normalize_art_scope(raw, art=bool(out["art"]))
    out["layout_art"] = _normalize_layout_art(raw.get("layout_art"))
    if isinstance(raw.get("updated_at"), str) and str(raw.get("updated_at")).strip():
        out["updated_at"] = str(raw["updated_at"]).strip()
    return out


def _legacy_intent_flags(session) -> dict[str, bool]:
    out = {"metadata": False, "art": False, "templates": False}
    try:
        from services.source_of_truth.template_backfill import PENDING_FLAG_KEY as LEGACY_TEMPLATE_PENDING_KEY

        row = session.query(AppConfig).filter(AppConfig.key == LEGACY_TEMPLATE_PENDING_KEY).first()
        if row and bool(row.value):
            out["metadata"] = True
            out["templates"] = True
    except Exception:
        pass
    try:
        from services.source_of_truth.art_backfill import PENDING_FLAG_KEY as LEGACY_ART_PENDING_KEY

        row = session.query(AppConfig).filter(AppConfig.key == LEGACY_ART_PENDING_KEY).first()
        if row and bool(row.value):
            out["art"] = True
    except Exception:
        pass
    return out


def _get_pending_row(session):
    return session.query(AppConfig).filter(AppConfig.key == PENDING_REFRESH_KEY).first()


def _set_pending_intent(session, intent: dict[str, Any]) -> None:
    payload = _normalize_intent(intent)
    row = _get_pending_row(session)
    if row is None:
        row = AppConfig(
            key=PENDING_REFRESH_KEY,
            value=payload,
            value_type="json",
            restart_required=False,
            description="Internal: pending placeholder refresh intent (metadata/art/templates).",
        )
        session.add(row)
        return
    row.value = payload
    row.value_type = "json"
    session.add(row)


def get_pending_intent() -> dict[str, Any]:
    session = get_session()
    try:
        row = _get_pending_row(session)
        intent = _normalize_intent(row.value if row else None)
        legacy = _legacy_intent_flags(session)
        intent["metadata"] = bool(intent["metadata"] or legacy["metadata"])
        intent["art"] = bool(intent["art"] or legacy["art"])
        intent["templates"] = bool(intent["templates"] or legacy["templates"])
        return intent
    finally:
        session.close()


def has_pending_intent() -> bool:
    intent = get_pending_intent()
    return bool(intent.get("metadata") or intent.get("art") or intent.get("templates"))


def merge_pending_intent(
    *,
    metadata: bool = False,
    art: bool = False,
    templates: bool = False,
    art_coming_soon_only: bool = False,
    art_scope: str | None = None,
    layout_art: dict[str, Any] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    session = get_session()
    try:
        row = _get_pending_row(session)
        merged = _normalize_intent(row.value if row else None)
        legacy = _legacy_intent_flags(session)
        had_art = bool(merged["art"] or legacy["art"])
        prior_scope = str(merged.get("art_scope") or "all")
        incoming_scope = str(art_scope or "").strip().lower()
        if not incoming_scope and art_coming_soon_only:
            incoming_scope = "coming_soon"
        if not incoming_scope:
            incoming_scope = "all"
        if incoming_scope not in _VALID_ART_SCOPES:
            incoming_scope = "all"
        merged["metadata"] = bool(merged["metadata"] or legacy["metadata"] or metadata)
        merged["art"] = bool(had_art or art)
        merged["templates"] = bool(merged["templates"] or legacy["templates"] or templates)
        if art:
            if not had_art:
                merged["art_scope"] = incoming_scope
            else:
                merged["art_scope"] = _merge_art_scopes(prior_scope, incoming_scope)
            merged["layout_art"] = _merge_layout_art(merged.get("layout_art"), layout_art)
        elif not merged["art"]:
            merged["art_scope"] = "all"
            merged["layout_art"] = None
        merged["source"] = str(source or merged.get("source") or "").strip()
        merged["updated_at"] = datetime.now(timezone.utc).isoformat()
        _set_pending_intent(session, merged)
        session.commit()
        return merged
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def clear_pending_intent() -> dict[str, Any]:
    intent = _empty_intent()
    session = get_session()
    try:
        _set_pending_intent(session, intent)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    # Legacy AppConfig flags are OR'd into get_pending_intent(); clear them after the
    # unified row commit (must run after finally, not before a return in try).
    try:
        from services.source_of_truth.template_backfill import clear_pending_template_backfill

        clear_pending_template_backfill()
    except Exception as exc:
        logger.warning(
            f"Failed clearing legacy template backfill pending flag: {exc}",
            extra={"emoji_type": "warning"},
        )
    try:
        from services.source_of_truth.art_backfill import clear_pending_art_backfill

        clear_pending_art_backfill()
    except Exception as exc:
        logger.warning(
            f"Failed clearing legacy art backfill pending flag: {exc}",
            extra={"emoji_type": "warning"},
        )
    return intent


def _refresh_was_cancelled(result: Any) -> bool:
    return isinstance(result, dict) and bool(result.get("cancelled"))


def _refresh_enqueue_committed(result: Any) -> bool:
    """True when an enqueue helper completed successfully (work queued or nothing to do)."""
    if not isinstance(result, dict):
        return False
    if not bool(result.get("ok")):
        return False
    # User Stop during determination: not a successful empty enqueue.
    if _refresh_was_cancelled(result):
        return False
    if bool(result.get("enqueued")):
        return True
    try:
        if int(result.get("jobs_created") or 0) > 0:
            return True
        if int(result.get("jobs_updated") or 0) > 0:
            return True
        job_ids = result.get("job_ids")
        if isinstance(job_ids, list) and len(job_ids) > 0:
            return True
        if result.get("job_id") is not None:
            return True
        return int(result.get("placeholder_count") or 0) == 0
    except (TypeError, ValueError):
        return False


def _finalize_placeholder_refresh_stopped(
    *,
    task_run_id: int,
    summary: dict[str, Any],
    out: dict[str, Any],
    reason: str = "stopped_by_user",
) -> dict[str, Any]:
    """Close a refresh run after cooperative cancel (or no-op if abandon already stopped it)."""
    from services.task_run_history import mark_summary_interrupted

    stop_reason = str(reason or "stopped_by_user").strip() or "stopped_by_user"
    merged = mark_summary_interrupted(
        dict(summary),
        ended_at=datetime.now(timezone.utc),
        reason=stop_reason,
    )
    out = {**out, "ok": True, "cancelled": True, "reason": stop_reason, "enqueued": False}
    merged = _persist_placeholder_refresh_progress(
        task_run_id,
        {**merged, **out},
        overall_status="STOPPED",
    )
    finish_task_run(
        task_run_id,
        status="stopped",
        summary=merged,
        error_message=stop_reason,
    )
    return out


def _finalize_placeholder_refresh_enqueue(
    *,
    task_run_id: int,
    summary: dict[str, Any],
    out: dict[str, Any],
    metadata: bool,
    art: bool,
    metadata_committed: bool,
    art_committed: bool,
) -> dict[str, Any]:
    """Close the task run only when every requested domain failed to enqueue; otherwise stay working."""
    # Cancelled determination must not be reported as enqueue_failed.
    if _refresh_was_cancelled(out.get("art_backfill")) or _refresh_was_cancelled(out.get("nfo_backfill")):
        return _finalize_placeholder_refresh_stopped(
            task_run_id=task_run_id,
            summary=summary,
            out=out,
        )

    metadata_failed = bool(metadata and not metadata_committed)
    art_failed = bool(art and not art_committed)
    if not metadata_failed and not art_failed:
        return out

    merged = dict(summary)
    if metadata_failed:
        merged = _mark_phase_failed(merged, "metadata_refresh", reason="enqueue_failed")
    if art_failed:
        merged = _mark_phase_failed(merged, "art_refresh", reason="enqueue_failed")

    any_committed = (bool(metadata) and metadata_committed) or (bool(art) and art_committed)
    if not any_committed:
        out = {**out, "ok": False, "reason": "enqueue_failed"}
        merged = _persist_placeholder_refresh_progress(task_run_id, {**merged, **out}, overall_status="FAILED")
        finish_task_run(task_run_id, status="failed", summary=merged, error_message="enqueue_failed")
        return out

    # Partial enqueue: keep task working for domains that did queue work.
    out = {**out, "ok": True, "partial_enqueue_failure": True}
    if metadata_failed:
        out["metadata_enqueue_failed"] = True
    if art_failed:
        out["art_enqueue_failed"] = True
    merged = _persist_placeholder_refresh_progress(task_run_id, {**merged, **out}, overall_status="WORKING")
    update_task_run_summary(task_run_id, merged)
    return out


def clear_pending_intent_domains(
    *,
    metadata: bool = False,
    art: bool = False,
    templates: bool = False,
) -> dict[str, Any]:
    """Clear only the requested pending refresh domains; leave other flags intact."""
    if not metadata and not art and not templates:
        return get_pending_intent()

    session = get_session()
    try:
        row = _get_pending_row(session)
        merged = _normalize_intent(row.value if row else None)
        if metadata:
            merged["metadata"] = False
        if templates:
            merged["templates"] = False
        if art:
            merged["art"] = False
            merged["art_scope"] = "all"
        merged["updated_at"] = datetime.now(timezone.utc).isoformat()
        _set_pending_intent(session, merged)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    if metadata or templates:
        try:
            from services.source_of_truth.template_backfill import clear_pending_template_backfill

            clear_pending_template_backfill()
        except Exception as exc:
            logger.warning(
                f"Failed clearing legacy template backfill pending flag: {exc}",
                extra={"emoji_type": "warning"},
            )
    if art:
        try:
            from services.source_of_truth.art_backfill import clear_pending_art_backfill

            clear_pending_art_backfill()
        except Exception as exc:
            logger.warning(
                f"Failed clearing legacy art backfill pending flag: {exc}",
                extra={"emoji_type": "warning"},
            )
    return merged


def execute_placeholder_refresh_apply_scope(
    *,
    apply_scope: str,
    metadata: bool = False,
    art: bool = False,
    templates: bool = False,
    art_coming_soon_only: bool = False,
    art_scope: str | None = None,
    layout_art: dict[str, Any] | None = None,
    source: str = "settings_save",
    task_run_trigger: str | None = None,
) -> dict[str, Any]:
    scope = str(apply_scope or "future").strip().lower()
    if scope not in {"now", "next_full_sync", "future"}:
        scope = "future"

    requested_templates = bool(templates)
    requested_metadata = bool(metadata or templates)
    requested_art = bool(art)
    requested_art_scope = str(art_scope or "").strip().lower()
    if not requested_art_scope and art_coming_soon_only:
        requested_art_scope = "coming_soon"
    if not requested_art_scope:
        requested_art_scope = "all"
    if requested_art_scope not in _VALID_ART_SCOPES:
        requested_art_scope = "all"
    if not requested_art:
        requested_art_scope = "all"
    requested_layout_art = _normalize_layout_art(layout_art) if requested_art else None
    if not requested_metadata and not requested_art:
        return {
            "ok": True,
            "scope": scope,
            "enqueued": False,
            "pending": has_pending_intent(),
        }

    if scope == "future":
        cleared = clear_pending_intent_domains(
            metadata=bool(metadata),
            art=requested_art,
            templates=requested_templates,
        )
        return {
            "ok": True,
            "scope": "future",
            "enqueued": False,
            "pending": bool(cleared.get("metadata") or cleared.get("art") or cleared.get("templates")),
        }

    if scope == "next_full_sync":
        out = merge_pending_intent(
            metadata=requested_metadata,
            art=requested_art,
            templates=bool(templates),
            art_scope=requested_art_scope,
            layout_art=requested_layout_art,
            source=source,
        )
        out.update({"ok": True, "scope": "next_full_sync", "enqueued": False, "pending": True})
        return out

    # scope == "now"
    metadata_committed = False
    art_committed = False
    task_run_id: int | None = None
    task_summary: dict[str, Any] | None = None
    track_task_run = bool(str(task_run_trigger or "").strip())
    if track_task_run:
        from services.task_run_history import get_working_run

        # Match routes/tasks.py: do not stack a second tracked refresh while one
        # (or a full sync) is already working.
        if get_working_run("placeholder_refresh") or get_working_run("full_sync"):
            return {
                "ok": False,
                "scope": "now",
                "enqueued": False,
                "reason": "task_already_running",
                "pending": has_pending_intent(),
                "metadata_requested": requested_metadata,
                "art_requested": requested_art,
            }
        trigger = str(task_run_trigger).strip().lower()
        task_run_id = begin_task_run(task_key="placeholder_refresh", trigger=trigger)
        task_summary = _initial_refresh_summary(
            metadata=requested_metadata,
            art=requested_art,
            source=source,
            trigger=trigger,
        )
        task_summary = _persist_placeholder_refresh_progress(task_run_id, task_summary, overall_status="WORKING")

    out: dict[str, Any] = {
        "ok": True,
        "scope": "now",
        "enqueued": False,
        "metadata_requested": requested_metadata,
        "art_requested": requested_art,
    }
    if task_run_id is not None:
        out["task_run_id"] = task_run_id

    enqueue_kwargs: dict[str, Any] = {}
    if task_run_id is not None:
        enqueue_kwargs["placeholder_refresh_task_run_id"] = int(task_run_id)

    if requested_metadata:
        from services.source_of_truth.template_backfill import enqueue_template_backfill

        nfo_out = enqueue_template_backfill(source=f"{source}:apply_now", **enqueue_kwargs)
        out["nfo_backfill"] = nfo_out
        metadata_committed = _refresh_enqueue_committed(nfo_out)
        out["enqueued"] = bool(out["enqueued"] or metadata_committed and bool(nfo_out.get("enqueued")))
    if requested_art:
        from services.postgres.db import get_session as _ph_sess
        from services.source_of_truth.placeholder_art_reconciler import (
            collect_active_placeholder_ids,
            enqueue_placeholder_art_backfill_all,
        )

        skip_art_determination = str(source or "").strip().lower().startswith("settings_save")
        if requested_layout_art and not bool(requested_layout_art.get("full")):
            art_out = enqueue_placeholder_art_backfill_all(
                source=f"{source}:apply_now",
                art_scope=requested_art_scope,
                skip_determination=skip_art_determination,
                layout_art=requested_layout_art,
                **enqueue_kwargs,
            )
        else:
            _sess = _ph_sess()
            try:
                active_ids = collect_active_placeholder_ids(_sess)
            finally:
                _sess.close()
            from services.placeholder_overlay_recipe import enqueue_placeholder_overlays_for_ids

            art_out = enqueue_placeholder_overlays_for_ids(
                active_ids,
                source=f"{source}:apply_now",
                skip_determination=skip_art_determination,
                payload_extras=enqueue_kwargs if enqueue_kwargs else None,
            )
        out["art_backfill"] = art_out
        if task_run_id is not None and task_summary is not None and _refresh_was_cancelled(art_out):
            return _finalize_placeholder_refresh_stopped(
                task_run_id=task_run_id,
                summary=task_summary,
                out=out,
            )
        art_committed = _refresh_enqueue_committed(art_out)
        out["enqueued"] = bool(out["enqueued"] or art_committed and bool(art_out.get("enqueued")))
        if (
            art_committed
            and requested_layout_art
            and bool(requested_layout_art.get("full"))
            and str(source or "").startswith("settings_save:poster_layouts")
        ):
            try:
                from services.poster_layouts import mark_layout_art_library_synced

                mark_layout_art_library_synced(True)
            except Exception as exc:
                logger.warning(
                    f"Failed marking layout art library synced: {exc}",
                    extra={"emoji_type": "warning"},
                )

    clear_metadata = bool(requested_metadata and metadata_committed)
    clear_art = bool(requested_art and art_committed)
    if clear_metadata or clear_art:
        try:
            if clear_metadata and clear_art:
                cleared = clear_pending_intent()
            else:
                cleared = clear_pending_intent_domains(
                    metadata=clear_metadata,
                    art=clear_art,
                    templates=requested_templates and clear_metadata,
                )
            out["pending"] = bool(cleared.get("metadata") or cleared.get("art") or cleared.get("templates"))
        except Exception as exc:
            logger.warning(f"Failed clearing pending placeholder refresh intent: {exc}", extra={"emoji_type": "warning"})
    else:
        out["pending"] = has_pending_intent()

    if task_run_id is not None and task_summary is not None:
        if (requested_metadata and not metadata_committed) or (requested_art and not art_committed):
            return _finalize_placeholder_refresh_enqueue(
                task_run_id=task_run_id,
                summary=task_summary,
                out=out,
                metadata=requested_metadata,
                art=requested_art,
                metadata_committed=metadata_committed,
                art_committed=art_committed,
            )
        if not out["enqueued"]:
            phases = list(task_summary.get("phases") or [])
            for phase in phases:
                if str(phase.get("status") or "").lower() == "working":
                    phase["status"] = "skipped"
                    phase["metrics"] = [{"label": "Reason", "value": "no_active_placeholders"}]
            done_summary = _persist_placeholder_refresh_progress(
                task_run_id,
                {**task_summary, "phases": phases, **out},
                overall_status="DONE",
            )
            finish_task_run(task_run_id, status="done", summary=done_summary)
            return out
        # begin_*_backfill_phase already wrote phases, progress, and art_backfill.run_id.
        # Do not re-persist the pre-enqueue summary or the enqueue result dict under
        # art_backfill / nfo_backfill — that wiped metrics and broke accumulate updates.
        _merge_placeholder_refresh_enqueue_flags(task_run_id, out)

    if (requested_metadata and not metadata_committed) or (requested_art and not art_committed):
        out["ok"] = False
        out["reason"] = "enqueue_failed"
    return out


def _collect_active_placeholder_ids(session) -> list[int]:
    from services.postgres.models import Placeholder

    rows = (
        session.query(Placeholder.id)
        .filter(Placeholder.has_placeholder == True)  # noqa: E712
        .order_by(Placeholder.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def placeholder_refresh_task_label(summary: dict[str, Any] | None) -> str:
    """Human label for Tasks queue rows."""
    if not isinstance(summary, dict):
        return "Metadata & art refresh"
    metadata = bool(summary.get("metadata_requested"))
    art = bool(summary.get("art_requested"))
    if metadata and art:
        return "Metadata & art refresh"
    if metadata:
        return "Metadata refresh"
    if art:
        return "Art refresh"
    return "Placeholder refresh"


def _merge_placeholder_refresh_enqueue_flags(task_run_id: int, out: dict[str, Any]) -> None:
    """Attach enqueue result flags without clobbering begin_* phase metrics / run ids / live."""
    from services.task_run_history import update_task_run_summary
    from services.task_run_phases import _load_summary

    summary = _load_summary(int(task_run_id)) or {}
    skip = {"art_backfill", "nfo_backfill", "phases", "progress", "live"}
    safe = {k: v for k, v in out.items() if k not in skip}
    base = {k: v for k, v in summary.items() if k != "live"}
    update_task_run_summary(int(task_run_id), {**base, **safe, "enqueued": bool(out.get("enqueued"))})


def _persist_placeholder_refresh_progress(
    task_run_id: int,
    summary: dict[str, Any],
    *,
    overall_status: str | None = None,
) -> dict[str, Any]:
    from services.task_run_phases import _save_phases, phases_from_summary

    phases = phases_from_summary(summary) or list(summary.get("phases") or [])
    any_working = any(str(p.get("status") or "").lower() == "working" for p in phases)
    status = overall_status or ("WORKING" if any_working else "DONE")
    _save_phases(int(task_run_id), phases, extra=summary)
    merged = dict(summary)
    merged["phases"] = phases
    return merged


def _initial_refresh_summary(*, metadata: bool, art: bool, source: str, trigger: str) -> dict[str, Any]:
    phases: list[dict[str, Any]] = []
    phases.append(
        {
            "key": "metadata_refresh",
            "name": "Metadata refresh",
            "status": "working" if metadata else "skipped",
            "started_at": datetime.now(timezone.utc).isoformat() if metadata else None,
            "metrics": ([] if metadata else [{"label": "Reason", "value": "not_requested"}]),
        }
    )
    phases.append(
        {
            "key": "art_refresh",
            "name": "Art refresh",
            "status": "working" if art else "skipped",
            "started_at": datetime.now(timezone.utc).isoformat() if art else None,
            "metrics": ([] if art else [{"label": "Reason", "value": "not_requested"}]),
        }
    )
    return {
        "mode": "placeholder_refresh",
        "trigger": trigger,
        "source": source,
        "metadata_requested": metadata,
        "art_requested": art,
        "phases": phases,
    }


def run_placeholder_refresh_task(
    *,
    source: str = "manual",
    trigger: str = "manual",
    metadata: bool = True,
    art: bool = True,
) -> dict[str, Any]:
    """Start a coordinated placeholder refresh task run and enqueue needed batches."""
    metadata = bool(metadata)
    art = bool(art)
    task_run_id = begin_task_run(task_key="placeholder_refresh", trigger=trigger)
    summary = _initial_refresh_summary(metadata=metadata, art=art, source=source, trigger=trigger)
    summary = _persist_placeholder_refresh_progress(task_run_id, summary, overall_status="WORKING")

    if not metadata and not art:
        finish_task_run(task_run_id, status="done", summary=summary)
        return {"ok": True, "task_run_id": task_run_id, "enqueued": False, "reason": "nothing_requested"}

    ids: list[int] = []
    session = get_session()
    try:
        ids = _collect_active_placeholder_ids(session)
        session.commit()
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        finish_task_run(task_run_id, status="failed", summary=summary, error_message=str(exc))
        return {"ok": False, "task_run_id": task_run_id, "reason": str(exc)}
    finally:
        try:
            session.close()
        except Exception:
            pass

    if not ids:
        phases = summary.get("phases") if isinstance(summary.get("phases"), list) else []
        for p in phases:
            if str(p.get("status") or "").lower() == "working":
                p["status"] = "skipped"
                p["metrics"] = [{"label": "Reason", "value": "no_active_placeholders"}]
        summary = {**summary, "phases": phases}
        summary = _persist_placeholder_refresh_progress(task_run_id, summary, overall_status="DONE")
        finish_task_run(task_run_id, status="done", summary=summary)
        return {"ok": True, "task_run_id": task_run_id, "enqueued": False, "reason": "no_active_placeholders"}

    try:
        if art:
            try:
                from services.task_live_progress import seed_art_refresh_live_phases

                seed_art_refresh_live_phases(int(task_run_id), skip_determination=False)
            except Exception:
                pass

        run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        out: dict[str, Any] = {"ok": True, "task_run_id": task_run_id, "enqueued": False, "run_id": run_id}
        metadata_committed = False
        art_committed = False
        if metadata:
            from services.source_of_truth.status_reconciler import enqueue_nfo_refresh

            nfo_extras = {
                PLACEHOLDER_REFRESH_TASK_RUN_ID_KEY: int(task_run_id),
                PLACEHOLDER_REFRESH_RUN_ID_KEY: run_id,
                PLACEHOLDER_REFRESH_SUBSTEP_KEY: "metadata",
                "request_backfill_run_id": f"placeholder_refresh:{run_id}",
                "request_backfill_refresh_on_completion": not art,
            }
            # Enqueue opens its own short sessions (ids already snapshotted).
            nfo_out = enqueue_nfo_refresh(
                ids,
                session=None,
                merge_into_pending=False,
                player_metadata_refresh={int(pid): False for pid in ids},
                payload_extras=nfo_extras,
            )
            out["nfo_backfill"] = nfo_out
            metadata_committed = _refresh_enqueue_committed(nfo_out)
            out["enqueued"] = bool(out["enqueued"] or (metadata_committed and bool(nfo_out.get("enqueued"))))
            if metadata_committed:
                from services.task_run_phases import begin_nfo_backfill_phase

                batch_count = int(nfo_out.get("jobs_created") or len(nfo_out.get("job_ids") or []) or 0)
                begin_nfo_backfill_phase(
                    int(task_run_id),
                    nfo_run_id=f"placeholder_refresh:{run_id}",
                    placeholder_count=len(ids),
                    batch_count=batch_count,
                    source=source,
                )
        if art:
            from services.source_of_truth.placeholder_art_reconciler import (
                ART_BACKFILL_REFRESH_ON_COMPLETION_KEY,
                ART_BACKFILL_RUN_ID_KEY,
                enqueue_placeholder_art_refresh,
            )

            art_extras = {
                PLACEHOLDER_REFRESH_TASK_RUN_ID_KEY: int(task_run_id),
                PLACEHOLDER_REFRESH_RUN_ID_KEY: run_id,
                PLACEHOLDER_REFRESH_SUBSTEP_KEY: "art",
                ART_BACKFILL_RUN_ID_KEY: f"placeholder_refresh:{run_id}",
                ART_BACKFILL_REFRESH_ON_COMPLETION_KEY: True,
            }
            art_out = enqueue_placeholder_art_refresh(
                ids,
                session=None,
                merge_into_pending=False,
                payload_extras=art_extras,
            )
            out["art_backfill"] = art_out
            if _refresh_was_cancelled(art_out):
                return _finalize_placeholder_refresh_stopped(
                    task_run_id=task_run_id,
                    summary=summary,
                    out=out,
                )
            art_committed = _refresh_enqueue_committed(art_out)
            out["enqueued"] = bool(out["enqueued"] or (art_committed and bool(art_out.get("enqueued"))))
            if art_committed:
                from services.task_run_phases import begin_art_backfill_phase, finalize_art_backfill_phase

                batch_count = int(art_out.get("jobs_created") or art_out.get("batch_count") or 0)
                # Updating totals are post-determination (enqueued) ids, not the full library scan size.
                queued_count = int(art_out.get("placeholder_count") or 0)
                art_run_id = f"placeholder_refresh:{run_id}"
                begin_art_backfill_phase(
                    int(task_run_id),
                    art_run_id=art_run_id,
                    placeholder_count=queued_count,
                    batch_count=batch_count,
                    source=source,
                    determination_skipped=False,
                )
                if batch_count <= 0:
                    # Determination found nothing: Updating is skipped (not 0/0 done).
                    finalize_art_backfill_phase(int(task_run_id), art_run_id)
                    try_complete_placeholder_refresh_task_run(int(task_run_id))

        if (metadata and not metadata_committed) or (art and not art_committed):
            return _finalize_placeholder_refresh_enqueue(
                task_run_id=task_run_id,
                summary=summary,
                out=out,
                metadata=metadata,
                art=art,
                metadata_committed=metadata_committed,
                art_committed=art_committed,
            )
        # begin_* already persisted metrics; keep them (see execute_placeholder_refresh_apply_scope).
        _merge_placeholder_refresh_enqueue_flags(task_run_id, out)
        return out
    except Exception as exc:
        finish_task_run(task_run_id, status="failed", summary=summary, error_message=str(exc))
        return {"ok": False, "task_run_id": task_run_id, "reason": str(exc)}


def enqueue_scoped_placeholder_refresh(
    *,
    placeholder_ids: list[int],
    source: str,
    metadata: bool = True,
    art: bool = True,
    player_metadata_refresh: bool = True,
) -> dict[str, Any]:
    """Queue metadata/art refresh for a scoped placeholder set."""
    ids = sorted({int(pid) for pid in (placeholder_ids or []) if pid is not None})
    if not ids:
        return {"ok": False, "reason": "no_placeholder_ids"}
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    out: dict[str, Any] = {"ok": True, "enqueued": False, "run_id": run_id}
    metadata_committed = False
    art_committed = False
    try:
        if metadata:
            from services.source_of_truth.status_reconciler import enqueue_nfo_refresh

            nfo_out = enqueue_nfo_refresh(
                ids,
                session=None,
                merge_into_pending=False,
                player_metadata_refresh={int(pid): bool(player_metadata_refresh) for pid in ids},
                payload_extras={
                    PLACEHOLDER_REFRESH_RUN_ID_KEY: f"scoped:{run_id}",
                    PLACEHOLDER_REFRESH_SUBSTEP_KEY: "metadata",
                    "request_backfill_run_id": f"scoped:{run_id}",
                    "request_backfill_refresh_on_completion": not art,
                },
            )
            out["nfo_backfill"] = nfo_out
            metadata_committed = _refresh_enqueue_committed(nfo_out)
            out["enqueued"] = bool(out["enqueued"] or (metadata_committed and bool(nfo_out.get("enqueued"))))
        if art:
            from services.source_of_truth.placeholder_art_reconciler import (
                ART_BACKFILL_REFRESH_ON_COMPLETION_KEY,
                ART_BACKFILL_RUN_ID_KEY,
                enqueue_placeholder_art_refresh,
            )

            art_out = enqueue_placeholder_art_refresh(
                ids,
                session=None,
                merge_into_pending=False,
                payload_extras={
                    PLACEHOLDER_REFRESH_RUN_ID_KEY: f"scoped:{run_id}",
                    PLACEHOLDER_REFRESH_SUBSTEP_KEY: "art",
                    ART_BACKFILL_RUN_ID_KEY: f"scoped:{run_id}",
                    ART_BACKFILL_REFRESH_ON_COMPLETION_KEY: True,
                },
            )
            out["art_backfill"] = art_out
            art_committed = _refresh_enqueue_committed(art_out)
            out["enqueued"] = bool(out["enqueued"] or (art_committed and bool(art_out.get("enqueued"))))
        if (metadata and not metadata_committed) or (art and not art_committed):
            out["ok"] = False
            out["reason"] = "enqueue_failed"
        return out
    except Exception as exc:
        out["ok"] = False
        out["reason"] = str(exc)
        return out


def _mark_phase_done(summary: dict[str, Any], phase_key: str) -> dict[str, Any]:
    phases = list(summary.get("phases") or [])
    now = datetime.now(timezone.utc).isoformat()
    for p in phases:
        if str(p.get("key") or "") != phase_key:
            continue
        if str(p.get("status") or "").lower() != "working":
            continue
        p["status"] = "done"
        p["ended_at"] = now
    summary["phases"] = phases
    return summary


def _mark_phase_failed(summary: dict[str, Any], phase_key: str, *, reason: str | None = None) -> dict[str, Any]:
    phases = list(summary.get("phases") or [])
    now = datetime.now(timezone.utc).isoformat()
    for p in phases:
        if str(p.get("key") or "") != phase_key:
            continue
        if str(p.get("status") or "").lower() == "skipped":
            continue
        p["status"] = "failed"
        p["ended_at"] = now
        if reason:
            metrics = list(p.get("metrics") or [])
            metrics.append({"label": "Reason", "value": str(reason)})
            p["metrics"] = metrics
    summary["phases"] = phases
    return summary


def _linked_refresh_fail_details(
    session,
    *,
    task_run_id: int,
    exclude_job_id: int | None = None,
) -> tuple[str, set[str]]:
    """Collect FAILED linked job reasons and which job types failed.

    Placeholder Sync finishes only after all nfo_refresh / placeholder_art_refresh
    batches drain. If an earlier batch failed and a later one succeeded, the finish
    path used to drop the child error and show opaque ``linked_refresh_job_failed``.
    """
    from sqlalchemy import String, cast
    from services.postgres.models import Job

    tid = str(int(task_run_id))
    q = session.query(Job.id, Job.job_type, Job.error_message).filter(
        Job.job_type.in_(("placeholder_art_refresh", "nfo_refresh")),
        Job.status == "FAILED",
        cast(Job.payload[PLACEHOLDER_REFRESH_TASK_RUN_ID_KEY], String) == tid,
    )
    if exclude_job_id is not None:
        q = q.filter(Job.id != int(exclude_job_id))
    failed_types: set[str] = set()
    parts: list[str] = []
    seen: set[str] = set()
    for job_id, job_type, err in q.all():
        jt = str(job_type or "").strip() or "unknown"
        failed_types.add(jt)
        msg = str(err or "").strip() or f"job_{job_id}_failed"
        label = f"{jt}:{msg}"
        if label in seen:
            continue
        seen.add(label)
        parts.append(label)
    if parts:
        return "; ".join(parts[:3]), failed_types
    return "linked_refresh_job_failed", failed_types


def _backfill_batches_still_open(meta: Any) -> bool:
    """True while a begun art/NFO backfill still has unfinished batches.

    Used by try_complete so Tasks reconcile cannot flip the parent row to DONE
    after ``run_id`` is set but before linked jobs are visible or finished
    (art-only refresh race: empty statuses + enqueue started ⇒ premature DONE).

    ``batches_failed`` counts terminal watchdog/handler failures so a drained
    queue with short ``batches_done`` can still close the parent task_run.
    """
    if not isinstance(meta, dict):
        return False
    status = str(meta.get("status") or "").strip().lower()
    if status in ("done", "failed", "skipped"):
        return False
    try:
        batch_count = int(meta.get("batch_count") or 0)
        batches_done = int(meta.get("batches_done") or 0)
        batches_failed = int(meta.get("batches_failed") or 0)
    except (TypeError, ValueError):
        return False
    if batch_count <= 0:
        return False
    return (batches_done + batches_failed) < batch_count


def note_placeholder_refresh_batch_terminal_failure(
    *,
    task_run_id: int,
    job_type: str,
    batch_index: int | None = None,
    reason: str | None = None,
) -> None:
    """Bump ``batches_failed`` on art/nfo backfill meta after a terminal job failure."""
    from services.task_run_history import mutate_task_run_summary

    tid = int(task_run_id)
    jt = str(job_type or "").strip()
    meta_key = "art_backfill" if jt == "placeholder_art_refresh" else "nfo_backfill"
    if meta_key == "nfo_backfill" and jt != "nfo_refresh":
        return

    def _mutator(summary: dict[str, Any]) -> dict[str, Any] | None:
        meta = summary.get(meta_key) if isinstance(summary.get(meta_key), dict) else {}
        if not meta:
            return None
        meta = dict(meta)
        meta["batches_failed"] = int(meta.get("batches_failed") or 0) + 1
        if reason:
            meta["last_batch_error"] = str(reason)[:240]
        if batch_index is not None and int(batch_index) > 0:
            failed_idx = list(meta.get("failed_batch_indexes") or [])
            bi = int(batch_index)
            if bi not in failed_idx:
                failed_idx.append(bi)
            meta["failed_batch_indexes"] = failed_idx
        summary[meta_key] = meta
        return summary

    try:
        mutate_task_run_summary(tid, _mutator)
    except Exception as exc:
        logger.debug(
            f"note_placeholder_refresh_batch_terminal_failure task_run_id={tid} skipped: {exc}",
            extra={"emoji_type": "debug"},
        )
    if batch_index is not None and int(batch_index) > 0 and jt == "placeholder_art_refresh":
        try:
            from services.source_of_truth.placeholder_art_reconciler import _publish_art_batch_live

            _publish_art_batch_live(
                tid,
                batch_index=int(batch_index),
                done=0,
                total=1,
                status="failed",
            )
        except Exception:
            pass


def try_complete_placeholder_refresh_task_run(
    task_run_id: int,
    *,
    failed: bool = False,
    error_message: str | None = None,
    exclude_job_id: int | None = None,
) -> bool:
    from sqlalchemy import String, cast
    from services.postgres.models import Job, ScheduledTaskRun

    session = get_session()
    try:
        tid = str(int(task_run_id))
        q = session.query(Job.status).filter(
            Job.job_type.in_(("placeholder_art_refresh", "nfo_refresh")),
            cast(Job.payload[PLACEHOLDER_REFRESH_TASK_RUN_ID_KEY], String) == tid,
        )
        if exclude_job_id is not None:
            q = q.filter(Job.id != int(exclude_job_id))
        statuses = [str(r[0] or "").upper() for r in q.all() if r and r[0] is not None]
        if any(s in ("PENDING", "CLAIMED") for s in statuses):
            return False

        row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == int(task_run_id)).first()
        if not row or str(row.status or "").lower() != "working":
            return False
        summary = row.summary if isinstance(row.summary, dict) else {}
        art_requested = bool(summary.get("art_requested"))
        metadata_requested = bool(summary.get("metadata_requested"))
        art_meta = summary.get("art_backfill") if isinstance(summary.get("art_backfill"), dict) else {}
        nfo_meta = summary.get("nfo_backfill") if isinstance(summary.get("nfo_backfill"), dict) else {}
        # Apply-now enqueue can take a while (or runs deferred after the HTTP response).
        # Tasks reconcile must not treat "no linked jobs yet" as finished, or the row
        # flips to done before batches exist and the refresh looks like a no-op.
        # Also: once run_id is set with batch_count > 0, empty statuses must wait until
        # batches_done (+ batches_failed) catches up (jobs may not be visible yet).
        # Exception: queue already drained to DONE/FAILED only (e.g. watchdog never
        # bumped counters) — fall through so has_failed_job can close the parent.
        all_jobs_terminal = bool(statuses) and not any(s in ("PENDING", "CLAIMED") for s in statuses)
        if not failed:
            if art_requested and _backfill_batches_still_open(art_meta) and not all_jobs_terminal:
                return False
            if metadata_requested and _backfill_batches_still_open(nfo_meta) and not all_jobs_terminal:
                return False
            if not statuses:
                art_enqueue_started = bool(str(art_meta.get("run_id") or "").strip())
                nfo_enqueue_started = bool(str(nfo_meta.get("run_id") or "").strip())
                if (art_requested and not art_enqueue_started) or (
                    metadata_requested and not nfo_enqueue_started
                ):
                    return False
        has_failed_job = any(s == "FAILED" for s in statuses)

        if failed or has_failed_job:
            linked_reason, failed_types = _linked_refresh_fail_details(
                session,
                task_run_id=int(task_run_id),
                exclude_job_id=exclude_job_id,
            )
            # When the finishing job succeeded but a sibling failed, error_message is empty;
            # pull the real reason from FAILED linked jobs instead of a generic label.
            fail_reason = str(error_message or "").strip() or linked_reason
            logger.warning(
                f"placeholder_refresh task_run_id={task_run_id} failed: {fail_reason}",
                extra={"emoji_type": "warning"},
            )
            if "nfo_refresh" in failed_types or (failed and not failed_types):
                summary = _mark_phase_failed(summary, "metadata_refresh", reason=fail_reason)
            else:
                summary = _mark_phase_done(summary, "metadata_refresh")
            if "placeholder_art_refresh" in failed_types or (failed and not failed_types):
                summary = _mark_phase_failed(summary, "art_refresh", reason=fail_reason)
            else:
                summary = _mark_phase_done(summary, "art_refresh")
            summary = _persist_placeholder_refresh_progress(task_run_id, summary, overall_status="FAILED")
            finish_task_run(task_run_id, status="failed", summary=summary, error_message=fail_reason)
            return True
        summary = _mark_phase_done(summary, "metadata_refresh")
        summary = _mark_phase_done(summary, "art_refresh")
        summary = _persist_placeholder_refresh_progress(task_run_id, summary, overall_status="DONE")
        finish_task_run(task_run_id, status="done", summary=summary)
        return True
    finally:
        session.close()


def reconcile_stuck_placeholder_refresh_tasks() -> int:
    from services.postgres.models import ScheduledTaskRun

    session = get_session()
    fixed = 0
    try:
        rows = (
            session.query(ScheduledTaskRun)
            .filter(ScheduledTaskRun.task_key == "placeholder_refresh", ScheduledTaskRun.status == "working")
            .all()
        )
        for row in rows:
            tid = int(row.id)
            # Happy path (counters caught up / all DONE). If that no-ops but the
            # queue is drained with FAILED children (watchdog), close as failed.
            if try_complete_placeholder_refresh_task_run(tid):
                fixed += 1
                continue
            summary = row.summary if isinstance(row.summary, dict) else {}
            art_meta = summary.get("art_backfill") if isinstance(summary.get("art_backfill"), dict) else {}
            nfo_meta = summary.get("nfo_backfill") if isinstance(summary.get("nfo_backfill"), dict) else {}
            looks_drained_short = (
                _backfill_batches_still_open(art_meta) or _backfill_batches_still_open(nfo_meta)
            )
            if looks_drained_short and try_complete_placeholder_refresh_task_run(
                tid,
                failed=True,
                error_message="linked_refresh_batch_failed",
            ):
                fixed += 1
    finally:
        session.close()
    return fixed


def run_placeholder_refresh_if_pending(*, source: str, task_run_id: int) -> dict[str, Any]:
    """Consume unified pending intent from a full sync and enqueue needed follow-up batches."""
    intent = get_pending_intent()
    metadata = bool(intent.get("metadata") or intent.get("templates"))
    art = bool(intent.get("art"))
    if not metadata and not art:
        return {"ok": True, "enqueued": False, "reason": "not_requested"}

    metadata_committed = False
    art_committed = False
    out: dict[str, Any] = {"ok": True, "enqueued": False, "metadata": metadata, "art": art}
    if metadata:
        from services.source_of_truth.template_backfill import enqueue_template_backfill

        nfo_out = enqueue_template_backfill(source=source, task_run_id=task_run_id)
        out["nfo_backfill"] = nfo_out
        metadata_committed = _refresh_enqueue_committed(nfo_out)
        out["enqueued"] = bool(out["enqueued"] or metadata_committed and bool(nfo_out.get("enqueued")))
    if art:
        from services.source_of_truth.placeholder_art_reconciler import enqueue_placeholder_art_backfill_all

        pending_layout_art = _normalize_layout_art(intent.get("layout_art"))
        art_out = enqueue_placeholder_art_backfill_all(
            source=source,
            task_run_id=task_run_id,
            art_scope=str(intent.get("art_scope") or "all"),
            layout_art=pending_layout_art,
        )
        out["art_backfill"] = art_out
        art_committed = _refresh_enqueue_committed(art_out)
        out["enqueued"] = bool(out["enqueued"] or art_committed and bool(art_out.get("enqueued")))
        if art_committed and pending_layout_art and bool(pending_layout_art.get("full")):
            try:
                from services.poster_layouts import mark_layout_art_library_synced

                mark_layout_art_library_synced(True)
            except Exception as exc:
                logger.warning(
                    f"Failed marking layout art library synced after full sync: {exc}",
                    extra={"emoji_type": "warning"},
                )

    clear_metadata = bool(metadata and metadata_committed)
    clear_art = bool(art and art_committed)
    if clear_metadata or clear_art:
        try:
            if clear_metadata and clear_art:
                cleared = clear_pending_intent()
            else:
                cleared = clear_pending_intent_domains(
                    metadata=clear_metadata,
                    art=clear_art,
                    templates=clear_metadata,
                )
            out["pending"] = bool(cleared.get("metadata") or cleared.get("art") or cleared.get("templates"))
        except Exception as exc:
            logger.warning(f"Failed clearing pending intent after full sync consume: {exc}", extra={"emoji_type": "warning"})
    else:
        out["pending"] = has_pending_intent()

    if (metadata and not metadata_committed) or (art and not art_committed):
        out["ok"] = False
        out["reason"] = "enqueue_failed"
    return out
