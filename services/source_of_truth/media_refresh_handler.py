"""media_refresh job handler.

Phase 3 of the LISTEN/NOTIFY refactor: every threading.Timer-based media-server
refresh in services/source_of_truth/materializer.py becomes a durable Job of
type 'media_refresh' so that:

- Refreshes survive app restarts (no orphan Timers cancelled mid-flight).
- Each refresh shows up in system_activity_history for observability.
- Refresh fan-out lives behind the same FOR UPDATE SKIP LOCKED claim path the
  rest of the worker pipeline uses.

This is a MECHANICAL conversion. The same primitive functions
(`refresh_selected_sections`, `refresh_all_path_batches_with_section_fallback`)
are called with the same arguments, at the same delays. No timing redesign in
this round.

Lease semantics: existing call sites that acquire a `try_acquire_refresh_lease`
do so BEFORE enqueueing the Job (matches today's behaviour where the lease was
acquired before scheduling the threading.Timer). The handler does NOT re-check
the lease; firing is unconditional once the Job's `run_after` has passed —
identical to how the Timer would have fired.

If we later move the lease check into the handler (per the plan's FM-12 anti-
loop), the re-enqueue path here is the place to add it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified

from core.config import settings
from core.logger import logger, start_verbose_stall_heartbeat
from services.media_servers.refresh import (
    refresh_all_path_batches_with_section_fallback,
    refresh_real_library_paths,
    refresh_selected_sections,
)
from services.source_of_truth.refresh_broker import reset_bulk_intent_after_dispatch
from services.postgres.models import Job


MEDIA_REFRESH_JOB_TYPE = "media_refresh"


# Recognised payload kinds. Each maps to a specific call surface; all share the
# same Job machinery + run_after-based delay.
KIND_BULK_INITIAL = "bulk_initial"
KIND_PHASE_INITIAL_MOVIE = "phase_initial_movie"
KIND_PHASE_FINAL_MOVIE = "phase_final_movie"
KIND_PHASE_INITIAL_EPISODE = "phase_initial_episode"
KIND_PHASE_FINAL_EPISODE = "phase_final_episode"
KIND_OVERLAP_PATH_BATCH = "overlap_path_batch"
KIND_DELAYED_FINAL = "delayed_final"
KIND_ARR_REAL_LIBRARY = "arr_real_library"


# Maximum number of times a single media_refresh Job may be re-enqueued because
# of a transient blocker (e.g. lease denied). After this it is marked FAILED so
# we don't loop forever on a configuration issue.
_MAX_REENQUEUE_ATTEMPTS = 5

# Path-batch refresh kinds that should merge into one pending job instead of fanning out.
_COALESCE_KINDS = frozenset(
    {KIND_BULK_INITIAL, KIND_DELAYED_FINAL, KIND_OVERLAP_PATH_BATCH, KIND_ARR_REAL_LIBRARY}
)


def _media_refresh_coalesce_max_debounce_seconds() -> float:
    try:
        return max(
            30.0,
            float(getattr(settings, "MEDIA_REFRESH_COALESCE_MAX_DEBOUNCE_SECONDS", 300) or 300),
        )
    except Exception:
        return 300.0


def _coalesce_group_id(kind: str) -> str:
    return f"media_refresh:{kind}"


def _merge_path_payload(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    for key in ("created_paths", "delete_paths", "deferred_folder_deletes"):
        old_paths = merged.get(key) or []
        new_paths = incoming.get(key) or []
        if not isinstance(old_paths, list):
            old_paths = list(old_paths) if old_paths else []
        if not isinstance(new_paths, list):
            new_paths = list(new_paths) if new_paths else []
        merged[key] = sorted(set(str(p) for p in old_paths if p) | set(str(p) for p in new_paths if p))
    for flag in (
        "has_movies",
        "has_episodes",
        "include_plex",
        "include_jellyfin",
        "include_emby",
        "empty_trash",
    ):
        merged[flag] = bool(merged.get(flag)) or bool(incoming.get(flag))
    merged["kind"] = str(incoming.get("kind") or existing.get("kind") or "")
    return merged


def schedule_arr_real_library_refresh(
    session,
    *,
    paths: list[str] | set[str] | tuple[str, ...] | None,
    update_type: str = "Created",
    empty_trash: bool = False,
    delay_seconds: float = 2.0,
) -> Job | None:
    """Enqueue a real-library path refresh when the setting is on and paths exist.

    Returns the Job (or coalesced existing job), or None when skipped.
    """
    if not bool(getattr(settings, "REFRESH_REAL_LIBRARIES_ON_ARR_EVENTS", True)):
        return None
    cleaned = sorted({str(p).strip() for p in (paths or []) if str(p).strip()})
    if not cleaned:
        return None

    update = str(update_type or "Created").strip() or "Created"
    payload: dict[str, Any] = {
        "kind": KIND_ARR_REAL_LIBRARY,
        "created_paths": cleaned if update.lower() != "deleted" else [],
        "delete_paths": cleaned if update.lower() == "deleted" else [],
        "empty_trash": bool(empty_trash) and update.lower() == "deleted",
        "include_plex": bool(getattr(settings, "plex_enabled", False)),
        "include_jellyfin": bool(getattr(settings, "jellyfin_enabled", False)),
        "include_emby": bool(getattr(settings, "emby_enabled", False)),
    }
    if not payload["include_plex"] and not payload["include_jellyfin"] and not payload["include_emby"]:
        logger.debug(
            "arr_real_library refresh skipped — no media players enabled",
            extra={"emoji_type": "debug"},
        )
        return None

    job = enqueue_media_refresh_job(
        session,
        kind=KIND_ARR_REAL_LIBRARY,
        payload=payload,
        delay_seconds=delay_seconds,
        coalesce=True,
    )
    logger.debug(
        f"arr_real_library refresh scheduled update_type={update} "
        f"paths={len(cleaned)} empty_trash={payload['empty_trash']} "
        f"job_id={getattr(job, 'id', None)}",
        extra={"emoji_type": "debug"},
    )
    return job


def use_job_driven_refresh() -> bool:
    return bool(getattr(settings, "USE_JOB_DRIVEN_REFRESH", True))


def enqueue_media_refresh_job(
    session,
    *,
    kind: str,
    payload: dict[str, Any] | None = None,
    delay_seconds: float = 0.0,
    group_id: str | None = None,
    max_attempts: int = 5,
    coalesce: bool | None = None,
) -> Job:
    """Add a media_refresh Job to the session. Caller is responsible for committing.

    Mirrors the contract of `threading.Timer(delay_seconds, fn).start()` — the
    callers pass the same delay (5, 20) currently in use.

    When ``coalesce`` is true (default for delayed_final and overlap_path_batch),
    an existing PENDING job with the same group_id has paths merged and run_after
    pushed later so one refresh covers the combined path set.
    """
    job_payload: dict[str, Any] = {"kind": str(kind)}
    if payload:
        for k, v in payload.items():
            if k == "kind":
                continue
            job_payload[k] = v

    from services.source_of_truth.job_priority import default_priority_for

    run_after = datetime.now(timezone.utc) + timedelta(seconds=max(0.0, float(delay_seconds)))
    should_coalesce = coalesce if coalesce is not None else kind in _COALESCE_KINDS
    resolved_group_id = group_id
    if should_coalesce:
        resolved_group_id = group_id or _coalesce_group_id(kind)
        existing = (
            session.query(Job)
            .filter(
                Job.job_type == MEDIA_REFRESH_JOB_TYPE,
                Job.status == "PENDING",
                Job.group_id == resolved_group_id,
            )
            .order_by(Job.id.desc())
            .with_for_update()
            .first()
        )
        if existing is not None:
            old_payload = dict(existing.payload or {})
            if str(old_payload.get("kind") or "") != str(kind):
                old_payload = {}
            merged_payload = _merge_path_payload(old_payload, job_payload)
            existing.payload = merged_payload
            flag_modified(existing, "payload")
            prev_run_after = existing.run_after
            if prev_run_after is None or prev_run_after < run_after:
                existing.run_after = run_after
            debounce_cap = datetime.now(timezone.utc) + timedelta(
                seconds=_media_refresh_coalesce_max_debounce_seconds()
            )
            if existing.run_after is not None and existing.run_after > debounce_cap:
                existing.run_after = debounce_cap
            existing.updated_at = datetime.now(timezone.utc)
            session.add(existing)
            logger.info(
                f"media_refresh coalesced kind={kind} group_id={resolved_group_id} "
                f"created_paths={len(merged_payload.get('created_paths') or [])} "
                f"delete_paths={len(merged_payload.get('delete_paths') or [])}",
                extra={"emoji_type": "info"},
            )
            return existing

    job = Job(
        job_type=MEDIA_REFRESH_JOB_TYPE,
        payload=job_payload,
        status="PENDING",
        run_after=run_after,
        max_attempts=int(max_attempts),
        group_id=resolved_group_id,
        priority=default_priority_for(MEDIA_REFRESH_JOB_TYPE),
    )
    session.add(job)
    if should_coalesce and resolved_group_id:
        # Savepoint only: a full session.rollback() would wipe unrelated work on
        # shared caller sessions (Arr webhook / event handlers) (#181).
        try:
            with session.begin_nested():
                session.flush()
        except IntegrityError:
            try:
                session.expunge(job)
            except Exception:
                pass
            existing = (
                session.query(Job)
                .filter(
                    Job.job_type == MEDIA_REFRESH_JOB_TYPE,
                    Job.status == "PENDING",
                    Job.group_id == resolved_group_id,
                )
                .order_by(Job.id.desc())
                .with_for_update()
                .first()
            )
            if existing is not None:
                return enqueue_media_refresh_job(
                    session,
                    kind=kind,
                    payload=payload,
                    delay_seconds=delay_seconds,
                    group_id=group_id,
                    max_attempts=max_attempts,
                    coalesce=coalesce,
                )
            raise
    return job


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _reenqueue_with_delay(session, job: Job, *, delay_seconds: float, reason: str) -> dict[str, Any]:
    """Helper for FM-12 style transient denials. Re-PENDING the job with a future
    run_after so it fires again later. Anti-loop cap via max_attempts.

    Currently unused (handler fires unconditionally) but kept available so we can
    flip on lease checking inside the handler in a follow-up without rewriting
    callers.
    """
    attempts = int(getattr(job, "attempts", 0) or 0)
    if attempts >= _MAX_REENQUEUE_ATTEMPTS:
        return {"ok": False, "reason": f"reenqueue_limit_exceeded:{reason}"}
    job.status = "PENDING"
    job.run_after = datetime.now(timezone.utc) + timedelta(seconds=max(1.0, float(delay_seconds)))
    job.error_message = f"reenqueue:{reason}"
    job.updated_at = datetime.now(timezone.utc)
    session.add(job)
    return {"ok": True, "reenqueued": True, "reason": reason}


def process_media_refresh_job(session, job: Job) -> dict[str, Any]:
    """Worker entrypoint for media_refresh Jobs. Returns {ok, ...} contract.

    Phase 1 connection-lifecycle: this handler does ZERO database work, only
    media-server HTTP via ``refresh_selected_sections`` /
    ``refresh_all_path_batches_with_section_fallback``. We snapshot the
    payload + identity into plain values and CLOSE the session before the
    HTTP work so the pool slot is released for the duration of the refresh
    (which can take many seconds). The worker re-opens a fresh session for
    the finish step.

    Phase 4 idempotency: claim a per-job-id key before triggering the
    refresh so a stale-CLAIMED reaper retry does not double-fire the same
    library scan.
    """
    raw_payload = job.payload or {}
    if not isinstance(raw_payload, dict):
        return {"ok": False, "reason": "invalid_payload"}
    payload = dict(raw_payload)
    job_id = getattr(job, "id", "?")
    idem_key: str | None = None
    idem_claim_committed = False

    # Phase 4: claim idempotency key BEFORE releasing the session (the claim
    # uses the worker's session, then commits). On duplicate-claim we skip
    # the side effect entirely.
    try:
        from services.source_of_truth.idempotency import (
            media_refresh_idempotency_key,
            try_claim_processed_key,
        )

        if isinstance(job_id, int):
            idem_key = media_refresh_idempotency_key(job_id=int(job_id))
            if not try_claim_processed_key(session, idem_key, job_type=MEDIA_REFRESH_JOB_TYPE):
                try:
                    session.commit()
                except Exception:
                    session.rollback()
                try:
                    session.close()
                except Exception:
                    pass
                logger.info(
                    f"media_refresh job_id={job_id} skipped — idempotency key already claimed "
                    "(stale-CLAIMED reaper requeued or duplicate enqueue)",
                    extra={"emoji_type": "info"},
                )
                return {"ok": True, "skipped": "already_processed"}
            try:
                session.commit()
                idem_claim_committed = True
            except Exception:
                session.rollback()
                idem_key = None
    except Exception as exc:
        logger.debug(
            f"media_refresh: idempotency claim skipped due to error: {exc}",
            extra={"emoji_type": "debug"},
        )

    # Release the worker's connection BEFORE any HTTP. This handler does not
    # need DB after this line.
    try:
        session.close()
    except Exception:
        pass

    kind = str(payload.get("kind") or "").strip()
    if not kind:
        if idem_claim_committed and idem_key:
            from services.source_of_truth.idempotency import release_idempotency_after_failed_claim

            release_idempotency_after_failed_claim(None, idem_key)
        return {"ok": False, "reason": "missing_kind"}

    has_movies = _coerce_bool(payload.get("has_movies"), default=False)
    has_episodes = _coerce_bool(payload.get("has_episodes"), default=False)
    include_plex = _coerce_bool(payload.get("include_plex"), default=True)
    include_jellyfin = _coerce_bool(payload.get("include_jellyfin"), default=False)
    include_emby = _coerce_bool(payload.get("include_emby"), default=False)
    bypass_suppression = _coerce_bool(payload.get("bypass_suppression"), default=False)

    log_prefix = f"media_refresh job_id={job_id} kind={kind}"

    stop_v = start_verbose_stall_heartbeat(log_prefix)
    try:
        if kind == KIND_BULK_INITIAL:
            try:
                stats = refresh_selected_sections(
                    has_movies=has_movies,
                    has_episodes=has_episodes,
                    include_plex=include_plex,
                    include_jellyfin=include_jellyfin,
                    include_emby=include_emby,
                    bypass_suppression=bypass_suppression,
                )
                logger.info(
                    f"{log_prefix} completed bulk initial media server library refresh: "
                    f"refreshed={stats.get('refreshed', 0)} failed={stats.get('failed', 0)}",
                    extra={"emoji_type": "success"},
                )
                return {"ok": True, "kind": kind, "stats": stats}
            finally:
                reset_bulk_intent_after_dispatch()

        if kind == KIND_PHASE_INITIAL_MOVIE or kind == KIND_PHASE_FINAL_MOVIE:
            stats = refresh_selected_sections(
                has_movies=True,
                has_episodes=False,
                bypass_suppression=bypass_suppression if bypass_suppression else True,
            )
            phase_label = "initial" if kind == KIND_PHASE_INITIAL_MOVIE else "final"
            logger.info(
                f"{log_prefix} completed full-sync movie phase {phase_label} library refresh: "
                f"refreshed={stats.get('refreshed', 0)} failed={stats.get('failed', 0)}",
                extra={"emoji_type": "success"},
            )
            return {"ok": True, "kind": kind, "stats": stats}

        if kind == KIND_PHASE_INITIAL_EPISODE or kind == KIND_PHASE_FINAL_EPISODE:
            stats = refresh_selected_sections(
                has_movies=False,
                has_episodes=True,
                bypass_suppression=bypass_suppression if bypass_suppression else True,
            )
            phase_label = "initial" if kind == KIND_PHASE_INITIAL_EPISODE else "final"
            logger.info(
                f"{log_prefix} completed full-sync episode phase {phase_label} library refresh: "
                f"refreshed={stats.get('refreshed', 0)} failed={stats.get('failed', 0)}",
                extra={"emoji_type": "success"},
            )
            return {"ok": True, "kind": kind, "stats": stats}

        if kind == KIND_OVERLAP_PATH_BATCH:
            created_paths = list(payload.get("created_paths") or [])
            delete_paths = list(payload.get("delete_paths") or [])
            if not created_paths and not delete_paths:
                logger.debug(
                    f"{log_prefix} skipping overlap path batch — no paths in payload",
                    extra={"emoji_type": "debug"},
                )
                return {"ok": True, "kind": kind, "skipped": "no_paths"}
            stats = refresh_all_path_batches_with_section_fallback(
                [
                    (set(created_paths), "Created"),
                    (set(delete_paths), "Deleted"),
                ],
                has_movies=has_movies,
                has_episodes=has_episodes,
                enable_section_fallback=False,
                fallback_wait_seconds=0,
                include_plex=include_plex,
            )
            logger.info(
                f"{log_prefix} completed delayed Plex path refresh: "
                f"refreshed={stats.get('refreshed', 0)} failed={stats.get('failed', 0)} "
                f"created_paths={len(created_paths)} delete_paths={len(delete_paths)}",
                extra={"emoji_type": "success"},
            )
            return {"ok": True, "kind": kind, "stats": stats}

        if kind == KIND_DELAYED_FINAL:
            created_paths = list(payload.get("created_paths") or [])
            delete_paths = list(payload.get("delete_paths") or [])
            deferred_folders = list(payload.get("deferred_folder_deletes") or [])
            empty_trash_on_delete = _coerce_bool(
                payload.get("empty_trash"),
                default=bool(delete_paths or deferred_folders),
            ) and bool(delete_paths or deferred_folders)
            stats = refresh_all_path_batches_with_section_fallback(
                [
                    (set(created_paths), "Created"),
                    (set(delete_paths), "Deleted"),
                ],
                has_movies=has_movies,
                has_episodes=has_episodes,
                enable_section_fallback=False,
                fallback_wait_seconds=0,
                include_plex=include_plex,
                empty_trash_on_delete=empty_trash_on_delete,
            )
            folders_removed = 0
            if deferred_folders:
                from services.source_of_truth.placeholder_cleanup import (
                    finalize_deferred_movie_folder_deletes,
                )

                folders_removed = finalize_deferred_movie_folder_deletes(deferred_folders)
            stats["deferred_folders_removed"] = folders_removed
            logger.info(
                f"{log_prefix} completed delayed final media server refresh: "
                f"refreshed={stats.get('refreshed', 0)} failed={stats.get('failed', 0)} "
                f"trash_emptied={stats.get('trash_emptied', 0)} empty_trash={empty_trash_on_delete} "
                f"deferred_folders_removed={folders_removed}",
                extra={"emoji_type": "success"},
            )
            return {"ok": True, "kind": kind, "stats": stats}

        if kind == KIND_ARR_REAL_LIBRARY:
            created_paths = list(payload.get("created_paths") or [])
            delete_paths = list(payload.get("delete_paths") or [])
            empty_trash = _coerce_bool(payload.get("empty_trash"), default=False)
            combined_stats: dict[str, Any] = {
                "refreshed": 0,
                "failed": 0,
                "skipped": 0,
                "trash": {},
            }
            if created_paths:
                created_stats = refresh_real_library_paths(
                    created_paths,
                    update_type="Created",
                    empty_trash=False,
                    include_plex=include_plex,
                    include_jellyfin=include_jellyfin,
                    include_emby=include_emby,
                )
                combined_stats["refreshed"] += int(created_stats.get("refreshed", 0) or 0)
                combined_stats["failed"] += int(created_stats.get("failed", 0) or 0)
                combined_stats["skipped"] += int(created_stats.get("skipped", 0) or 0)
            if delete_paths:
                delete_stats = refresh_real_library_paths(
                    delete_paths,
                    update_type="Deleted",
                    empty_trash=empty_trash,
                    include_plex=include_plex,
                    include_jellyfin=include_jellyfin,
                    include_emby=include_emby,
                )
                combined_stats["refreshed"] += int(delete_stats.get("refreshed", 0) or 0)
                combined_stats["failed"] += int(delete_stats.get("failed", 0) or 0)
                combined_stats["skipped"] += int(delete_stats.get("skipped", 0) or 0)
                combined_stats["trash"] = delete_stats.get("trash") or {}
            logger.info(
                f"{log_prefix} completed real-library refresh: "
                f"refreshed={combined_stats.get('refreshed', 0)} "
                f"failed={combined_stats.get('failed', 0)} "
                f"skipped={combined_stats.get('skipped', 0)} "
                f"created_paths={len(created_paths)} delete_paths={len(delete_paths)} "
                f"empty_trash={empty_trash}",
                extra={"emoji_type": "success"},
            )
            return {"ok": True, "kind": kind, "stats": combined_stats}

        logger.warning(
            f"{log_prefix} unknown media_refresh kind; skipping",
            extra={"emoji_type": "warning"},
        )
        return {"ok": True, "kind": kind, "skipped": "unknown_kind"}
    except Exception as exc:
        if idem_claim_committed and idem_key:
            from services.source_of_truth.idempotency import release_idempotency_after_failed_claim

            release_idempotency_after_failed_claim(None, idem_key)
            idem_claim_committed = False
        logger.error(
            f"{log_prefix} failed: {exc}",
            extra={"emoji_type": "error"},
        )
        return {"ok": False, "kind": kind, "reason": str(exc)}
    finally:
        stop_v.set()
        if include_plex:
            try:
                from services.media_servers.plex_collections import (
                    invalidate_plex_collection_caches,
                )

                invalidate_plex_collection_caches()
            except Exception:
                pass


__all__ = [
    "MEDIA_REFRESH_JOB_TYPE",
    "KIND_BULK_INITIAL",
    "KIND_PHASE_INITIAL_MOVIE",
    "KIND_PHASE_FINAL_MOVIE",
    "KIND_PHASE_INITIAL_EPISODE",
    "KIND_PHASE_FINAL_EPISODE",
    "KIND_OVERLAP_PATH_BATCH",
    "KIND_DELAYED_FINAL",
    "KIND_ARR_REAL_LIBRARY",
    "use_job_driven_refresh",
    "enqueue_media_refresh_job",
    "schedule_arr_real_library_refresh",
    "process_media_refresh_job",
]
