from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, text

from services.source_of_truth.calendar_phase import (
    compute_dummy_variant_for_episode,
    compute_dummy_variant_for_movie,
)
from core.config import settings
from core.logger import logger, start_verbose_stall_heartbeat
from services.media_servers.refresh import refresh_all_path_batches_with_section_fallback, refresh_selected_sections
from services.placeholder_poster_art import (
    ensure_episode_still_art,
    ensure_movie_art,
    ensure_series_art,
)
from services.placeholders import (
    ensure_episode_nfo,
    ensure_movie_nfo,
    ensure_placeholder_file,
    episode_placeholder_path,
    movie_placeholder_path,
    ensure_series_nfo,
    resolve_calendar_variant_dummy_path,
)
from services.postgres.db import get_session
from services.postgres.models import Episode, Job, Movie, Placeholder, PlaceholderActivityHistory, Season, Series
from services.source_of_truth.determiner import (
    DETERMINATION_EXISTS,
    DETERMINATION_NEEDS,
    DETERMINATION_NOT_NEEDED,
    DETERMINATION_OBSOLETE,
    run_determination_for_entities_in_session,
)
from services.source_of_truth.arr_share_guard import (
    filter_episode_disk_cleanup_paths,
    filter_movie_disk_cleanup_paths,
)
from services.source_of_truth.placeholder_cleanup import (
    cleanup_deleted_series_placeholder_files,
    cleanup_episode_placeholder_files,
    cleanup_movie_placeholder_files,
    finalize_deferred_movie_folder_deletes,
    prepare_episode_placeholder_cleanup,
)
from services.source_of_truth.media_refresh_handler import (
    KIND_BULK_INITIAL,
    KIND_DELAYED_FINAL,
    KIND_OVERLAP_PATH_BATCH,
    enqueue_media_refresh_job,
    use_job_driven_refresh,
)
from services.source_of_truth.refresh_broker import (
    observation_source_skips_bulk_section_refresh,
    prepare_bulk_section_refresh,
    reset_bulk_intent_after_dispatch,
)
from services.source_of_truth.refresh_throttle import try_acquire_refresh_lease
from services.source_of_truth.status_orchestrator import StatusOrchestrator
from services.messages.context import build_projection_context_from_session
from services.status_projection import projected_status_display


def materialization_commit_chunk_size() -> int:
    return max(
        1,
        int(getattr(settings, "MATERIALIZATION_COMMIT_CHUNK_SIZE", 50) or 50),
    )


def _merge_materialization_stats(into: dict[str, Any], part: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(part, dict):
        return into
    for key, value in part.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            # Chunk stats seed nullable counters (e.g. overlap_first_checkpoint_at_seconds=None).
            # into.get(key, 0) still returns None when the key exists, so coerce before +.
            prev = into.get(key)
            if not isinstance(prev, (int, float)) or isinstance(prev, bool):
                prev = 0
            into[key] = prev + value
        elif value is None:
            if key not in into:
                into[key] = None
        elif key not in into or into.get(key) is None:
            into[key] = value
    return into


def _enqueue_media_refresh_via_new_session(
    *,
    kind: str,
    payload: dict[str, Any] | None,
    delay_seconds: float,
    coalesce: bool | None = None,
) -> bool:
    """Enqueue a media_refresh Job using a fresh short-lived session.

    Returns True on successful commit, False otherwise. We use a dedicated
    session so we never piggy-back on the materializer's current transaction
    state — the Job needs to be committed promptly so the worker NOTIFY
    listener can see it (Postgres only delivers NOTIFY after commit).
    """
    from sqlalchemy.exc import IntegrityError

    last_exc: BaseException | None = None
    # UniqueViolation on coalesce group_id: retry a few times so paths merge into
    # the winning PENDING job instead of falling back to an off-queue Timer (#181).
    for attempt in range(3):
        s = get_session()
        try:
            enqueue_media_refresh_job(
                s,
                kind=kind,
                payload=payload or {},
                delay_seconds=delay_seconds,
                coalesce=coalesce,
            )
            s.commit()
            return True
        except IntegrityError as exc:
            last_exc = exc
            try:
                s.rollback()
            except Exception:
                pass
            if attempt < 2:
                logger.info(
                    f"media_refresh enqueue race kind={kind}; retrying coalesce "
                    f"(attempt={attempt + 1})",
                    extra={"emoji_type": "info"},
                )
                time.sleep(0.05 * (attempt + 1))
                continue
            logger.error(
                f"Failed to enqueue media_refresh kind={kind} delay={delay_seconds}s: {exc}",
                extra={"emoji_type": "error"},
            )
            return False
        except Exception as exc:
            last_exc = exc
            try:
                s.rollback()
            except Exception:
                pass
            logger.error(
                f"Failed to enqueue media_refresh kind={kind} delay={delay_seconds}s: {exc}",
                extra={"emoji_type": "error"},
            )
            return False
        finally:
            try:
                s.close()
            except Exception:
                pass
    if last_exc is not None:
        logger.error(
            f"Failed to enqueue media_refresh kind={kind} delay={delay_seconds}s: {last_exc}",
            extra={"emoji_type": "error"},
        )
    return False


def _schedule_media_refresh(
    timer_fn,
    *,
    delay_seconds: float,
    kind: str,
    payload: dict[str, Any] | None,
    log_message: str | None = None,
    coalesce: bool | None = None,
) -> None:
    """Either enqueue a media_refresh Job (Phase 3) or fall back to threading.Timer.

    Behind feature flag `USE_JOB_DRIVEN_REFRESH`. Prefer queue coalesce over Timer
    so concurrent delayed_final jobs merge (#181). Timer is last resort only when
    job-driven refresh is off or enqueue keeps failing.
    """
    if use_job_driven_refresh():
        if _enqueue_media_refresh_via_new_session(
            kind=kind,
            payload=payload,
            delay_seconds=delay_seconds,
            coalesce=coalesce,
        ):
            if log_message:
                logger.info(log_message, extra={"emoji_type": "info"})
            return
        # Last resort: keep the refresh, but log that coalesce may be skipped.
        logger.warning(
            f"media_refresh job enqueue failed for kind={kind} after retry; "
            "falling back to threading.Timer (paths may not coalesce)",
            extra={"emoji_type": "warning"},
        )
    threading.Timer(delay_seconds, timer_fn).start()
    if log_message:
        logger.info(log_message, extra={"emoji_type": "info"})


def schedule_scoped_placeholder_media_refresh(
    *,
    created_paths: list[str] | None = None,
    delete_paths: list[str] | None = None,
    deferred_folder_deletes: list[str] | None = None,
    has_movies: bool = False,
    has_episodes: bool = False,
    delay_seconds: float = 2.0,
) -> None:
    """Schedule the same delayed Created/Deleted path refresh as scoped materialization.

    Used by Never/Pinned policy fast paths (including Arr tag policies) which call
    apply_*_materialization directly and would otherwise skip media-server refresh.
    """
    created = sorted({str(p).strip() for p in (created_paths or []) if str(p or "").strip()})
    deleted = sorted({str(p).strip() for p in (delete_paths or []) if str(p or "").strip()})
    deferred = sorted({str(p).strip() for p in (deferred_folder_deletes or []) if str(p or "").strip()})
    if not created and not deleted and not deferred:
        return
    empty_trash_on_delete = bool(deleted or deferred)

    def _trigger_delayed_final_refresh() -> None:
        refresh_stats = refresh_all_path_batches_with_section_fallback(
            [
                (set(created), "Created"),
                (set(deleted), "Deleted"),
            ],
            has_movies=bool(has_movies),
            has_episodes=bool(has_episodes),
            enable_section_fallback=False,
            fallback_wait_seconds=0,
            include_plex=True,
            empty_trash_on_delete=empty_trash_on_delete,
        )
        folders_removed = finalize_deferred_movie_folder_deletes(deferred)
        logger.info(
            "Completed delayed final media server refresh: refreshed=%s failed=%s "
            "trash_emptied=%s deferred_folders_removed=%s",
            refresh_stats.get("refreshed", 0),
            refresh_stats.get("failed", 0),
            refresh_stats.get("trash_emptied", 0),
            folders_removed,
            extra={"emoji_type": "success"},
        )

    _schedule_media_refresh(
        _trigger_delayed_final_refresh,
        delay_seconds=float(delay_seconds),
        kind=KIND_DELAYED_FINAL,
        payload={
            "has_movies": bool(has_movies),
            "has_episodes": bool(has_episodes),
            "include_plex": True,
            "created_paths": created,
            "delete_paths": deleted,
            "deferred_folder_deletes": deferred,
            "empty_trash": empty_trash_on_delete,
        },
        log_message="Media server refreshes were scheduled to run asynchronously in 2 seconds.",
    )


REQUEST_STATUS = "REQUEST"
REQUEST_REASON = "placeholder_request"


def _placeholder_runtime_minutes(
    session,
    *,
    movie_id: int | None = None,
    episode_id: int | None = None,
) -> int | None:
    if movie_id is not None:
        movie = session.query(Movie).filter(Movie.id == int(movie_id)).first()
        if movie:
            try:
                runtime = int(getattr(movie, "radarr_runtime", 0) or 0)
                return runtime if runtime > 0 else None
            except Exception:
                return None
    if episode_id is not None:
        episode = session.query(Episode).filter(Episode.id == int(episode_id)).first()
        if not episode:
            return None
        try:
            runtime = int(getattr(episode, "sonarr_runtime", 0) or 0)
            if runtime > 0:
                return runtime
        except Exception:
            pass
        season = session.query(Season).filter(Season.id == episode.season_id).first()
        series = session.query(Series).filter(Series.id == season.series_id).first() if season else None
        if series:
            try:
                runtime = int(getattr(series, "sonarr_runtime", 0) or 0)
                return runtime if runtime > 0 else None
            except Exception:
                return None
    return None


def _materialization_overlap_enabled() -> bool:
    return bool(getattr(settings, "MATERIALIZATION_OVERLAP_ENABLED", False))


def _overlap_checkpoint_threshold(media_type: str) -> int:
    if str(media_type).lower() == "movie":
        value = int(getattr(settings, "MATERIALIZATION_OVERLAP_MOVIE_CHECKPOINT_COUNT", 200) or 200)
    else:
        value = int(getattr(settings, "MATERIALIZATION_OVERLAP_EPISODE_CHECKPOINT_COUNT", 400) or 400)
    return max(1, value)


def _overlap_staleness_seconds() -> int:
    return max(10, int(getattr(settings, "MATERIALIZATION_OVERLAP_MAX_STALENESS_SECONDS", 120) or 120))


def _overlap_min_candidates() -> int:
    return max(1, int(getattr(settings, "MATERIALIZATION_OVERLAP_MIN_CANDIDATES", 100) or 100))


def _overlap_max_pending_slices() -> int:
    return max(1, int(getattr(settings, "MATERIALIZATION_OVERLAP_MAX_PENDING_SLICES_PER_SOURCE", 1) or 1))


def _overlap_refresh_min_interval_seconds() -> int:
    return max(0, int(getattr(settings, "MATERIALIZATION_OVERLAP_REFRESH_MIN_INTERVAL_SECONDS", 90) or 90))


def _overlap_refresh_lease_seconds() -> int:
    return max(0, int(getattr(settings, "MATERIALIZATION_OVERLAP_REFRESH_LEASE_SECONDS", 180) or 180))


def _should_trigger_overlap_checkpoint(
    *,
    processed_since_checkpoint: int,
    count_threshold: int,
    last_checkpoint_mono: float,
    now_mono: float,
    staleness_seconds: int,
) -> tuple[bool, str | None]:
    if processed_since_checkpoint >= max(1, int(count_threshold or 1)):
        return True, "count_threshold"
    if (now_mono - float(last_checkpoint_mono)) >= max(1, int(staleness_seconds or 1)):
        return True, "time_staleness"
    return False, None


def _target_refresh_section_ids(*, has_movies: bool, has_episodes: bool) -> list[int]:
    try:
        from services.library_destinations import all_plex_section_ids, parse_library_destination_map

        rows = parse_library_destination_map()
        section_ids: list[int] = []
        for sid in all_plex_section_ids(map_rows=rows):
            # Filter by media type when map rows encode arr_type via defaults.
            section_ids.append(int(sid))
        if section_ids:
            # When both flags false, still return empty; when either true, include matching.
            if has_movies or has_episodes:
                # Include mapped sections for the requested media kinds.
                filtered: list[int] = []
                defaults: list[int] = []
                movie_default = getattr(settings, "PLEX_MOVIE_SECTION_ID", None)
                tv_default = getattr(settings, "PLEX_TV_SECTION_ID", None)
                if has_movies and movie_default is not None:
                    defaults.append(int(movie_default))
                if has_episodes and tv_default is not None:
                    defaults.append(int(tv_default))
                for row in rows:
                    arr_type = str(row.get("arr_type") or "").lower()
                    sid = row.get("plex_section_id")
                    if sid is None:
                        continue
                    if has_movies and arr_type == "radarr":
                        filtered.append(int(sid))
                    if has_episodes and arr_type == "sonarr":
                        filtered.append(int(sid))
                return sorted(set(defaults + filtered))
            return []
    except Exception:
        pass
    section_ids = []
    if has_movies:
        movie_section = getattr(settings, "PLEX_MOVIE_SECTION_ID", None)
        if movie_section is not None:
            section_ids.append(int(movie_section))
    if has_episodes:
        tv_section = getattr(settings, "PLEX_TV_SECTION_ID", None)
        if tv_section is not None:
            section_ids.append(int(tv_section))
    return sorted(set(section_ids))


def _compute_initial_dummy_variant_for_episode(episode: Episode, session=None) -> str:
    """Return 'coming_soon' or 'request' for dummy file selection at episode creation time."""
    return compute_dummy_variant_for_episode(episode, session=session)


def _compute_initial_dummy_variant_for_movie(movie: Movie, session=None) -> str:
    """Return 'coming_soon' or 'request' for dummy file selection at movie creation time."""
    return compute_dummy_variant_for_movie(movie, session=session)


def _dummy_file_path_for_variant(variant: str) -> str:
    """Return the configured dummy file path for the given variant."""
    return resolve_calendar_variant_dummy_path(variant)


def _activity_reason_from_observation_source(source: str) -> str:
    token = str(source or "").strip().lower()
    mapping = {
        "full_sync_materialization": "Library sync",
        "startup_lite_materialization": "Library sync",
        "event_series_add": "Series added",
        "event_movie_add": "Movie added",
        "event_movie_file_deleted": "Real file deleted",
        "event_episode_file_deleted": "Real file deleted",
        "event_movie_deleted": "Media deleted",
        "event_series_deleted": "Media deleted",
        "event_movie_imported_grace_finalize": "Import completed",
        "event_episode_imported_grace_finalize": "Import completed",
        "event_materialization": "Event materialization",
    }
    return mapping.get(token, "Materialization run")


def _apply_initial_status_for_placeholder(
    session,
    *,
    placeholder_id: int,
    event_type: str = "creation",
    activity_reason: str | None = None,
    enqueue_art: bool = True,
) -> None:
    """
    After materializer creates or deletes a placeholder, compute and apply initial status.
    
    This decouples status changes from file operations: the orchestrator handles all
    status computation, not just file state changes.

    ``enqueue_art``: event-scoped mats pass False and batch art refresh after the
    needs-placeholder loop so FS determination does not run inside the chunk txn.
    """
    try:
        from services.source_of_truth.status_intent import StatusSource

        orchestrator = StatusOrchestrator(session=session)
        intent = orchestrator.compute_status_for_lifecycle_event(placeholder_id, event_type=event_type)

        # Rematerialize after Arr file delete must push player metadata. Plain
        # INITIAL_CREATION REQUEST skips that push (library path refresh is enough
        # for brand-new placeholders), which left mid-grace deletes stuck on
        # retiring countdown text in Plex/Jellyfin/Emby.
        if intent and str(activity_reason or "").strip() == "Real file deleted":
            intent.source = StatusSource.EVENT_DELETE_FILE
            intent.metadata = {
                **(intent.metadata or {}),
                "activity_reason": activity_reason,
                "file_deleted_restore": True,
            }

        if intent:
            orchestrator.apply_and_project_statuses([intent], enqueue_art=enqueue_art)
            logger.debug(f"Applied initial status for Placeholder[{placeholder_id}]: {intent.new_status}")
    except Exception as e:
        logger.error(f"Failed to apply initial status for Placeholder[{placeholder_id}]: {e}", exc_info=True)


def _mid_commit_needs_pass(session, *, enabled: bool, idx: int, total: int, every: int = 10) -> None:
    """Release row locks during long event-scoped needs-placeholder FS loops."""
    if not enabled or every < 1 or total <= 0:
        return
    if idx % every != 0 or idx >= total:
        return
    session.commit()
    _apply_materialization_lock_timeout(session)


def _enqueue_art_for_created_placeholders(
    session,
    *,
    movie_ids: list[int] | None,
    episode_ids: list[int] | None,
) -> int:
    """Batch-enqueue overlay art after event needs passes (recipe-scoped, skip determination)."""
    from services.placeholder_overlay_recipe import enqueue_placeholder_overlays_for_ids
    from services.source_of_truth.placeholder_art_reconciler import (
        note_active_full_sync_art_enqueue,
        payload_extras_for_active_full_sync_art,
    )

    pids: list[int] = []
    if movie_ids:
        pids.extend(
            int(r[0])
            for r in session.query(Placeholder.id)
            .filter(Placeholder.movie_id.in_(list(movie_ids)), Placeholder.has_placeholder == True)  # noqa: E712
            .all()
        )
    if episode_ids:
        pids.extend(
            int(r[0])
            for r in session.query(Placeholder.id)
            .filter(Placeholder.episode_id.in_(list(episode_ids)), Placeholder.has_placeholder == True)  # noqa: E712
            .all()
        )
    pids = list(dict.fromkeys(pids))
    if not pids:
        return 0
    extras = payload_extras_for_active_full_sync_art(source="full_sync_materialization")
    out = enqueue_placeholder_overlays_for_ids(
        pids,
        session=session,
        skip_determination=True,
        payload_extras=extras,
        source="full_sync_materialization",
    )
    note_active_full_sync_art_enqueue(out if isinstance(out, dict) else None, extras=extras)
    return len(pids)


def _sync_content_placeholder_status(session, *, movie_id: int | None, episode_id: int | None) -> None:
    """Deprecated no-op.

    Placeholder.display_status is now the single source of truth.
    
    STATUS REFACTOR NOTE:
    Materializer is responsible for:
    1. Creating/deleting placeholder files
    2. Creating/updating/deleting Placeholder rows
    3. Setting INITIAL status to REQUEST on new placeholders via StatusOrchestrator
    
    Materializer is NOT responsible for:
    - Long-term status changes (countdown, queue progress, cleanup)
    - Status projection to media servers
    - Status-triggered NFO rewrites
    
    All subsequent status changes are driven by independent status_orchestrator flows:
    - CalendarPhase: countdown logic
    - QueueMonitor: search/download progress
    - Event handlers: import/delete/playback cleanup
    
    See services/source_of_truth/status_orchestrator.py for the unified status architecture.
    """
    return None


def _mark_placeholder_row_active(
    session,
    *,
    movie_id: int | None,
    episode_id: int | None,
    path: str,
    series_id: int | None = None,
    season_id: int | None = None,
    calendar_dummy_variant: str | None = None,
    activity_reason: str | None = None,
) -> None:
    q = session.query(Placeholder)
    if movie_id is not None:
        q = q.filter(Placeholder.movie_id == movie_id)
    elif episode_id is not None:
        q = q.filter(Placeholder.episode_id == episode_id)
    else:
        return

    row = q.order_by(Placeholder.id.desc()).first()
    # If no linked row exists yet, reuse a path-only row from fs-scan (movie_id/episode_id NULL)
    # to avoid duplicate Placeholder rows for the same file.
    #
    # Do **not** reuse a row already owned by a different Movie/Episode: Radarr primary vs secondary
    # (same TMDB, same on-disk path) would otherwise steal the single FK row on each materialization,
    # leaving the sibling Movie with has_placeholder=True in DB but no Placeholder.movie_id row —
    # reconcile then drops linkage and the title flips needs_placeholder ↔ materialized forever.
    if not row and path:
        candidate = (
            session.query(Placeholder)
            .filter(Placeholder.path == path)
            .order_by(Placeholder.id.desc())
            .first()
        )
        if candidate:
            c_mid = getattr(candidate, "movie_id", None)
            c_eid = getattr(candidate, "episode_id", None)
            if movie_id is not None:
                if c_eid is None and (c_mid is None or int(c_mid) == int(movie_id)):
                    row = candidate
            elif episode_id is not None:
                if c_mid is None and (c_eid is None or int(c_eid) == int(episode_id)):
                    row = candidate
    if not row:
        row = Placeholder(movie_id=movie_id, episode_id=episode_id, path=path, created_by="source_of_truth.materializer")
        session.add(row)

    if movie_id is not None:
        row.movie_id = movie_id
        row.episode_id = None
        row.series_id = None
        row.season_id = None
    if episode_id is not None:
        row.movie_id = None
        row.episode_id = episode_id
        row.series_id = series_id
        row.season_id = season_id
        row.placeholder_kind = "episode"

    # Treat (re)materialization as a reconnect event: force fresh media-id observation.
    row.plex_placeholder_id = None
    row.jellyfin_placeholder_id = None
    row.emby_placeholder_id = None
    row.plex_id_observed_at = None
    row.jellyfin_id_observed_at = None
    row.emby_id_observed_at = None
    row.media_lookup_error = None
    row.media_lookup_last_attempt_at = None

    row.path = path
    row.has_placeholder = True
    row.lifecycle_status = "ACTIVE"
    row.display_status = REQUEST_STATUS
    row.display_reason = REQUEST_REASON
    _rm = _placeholder_runtime_minutes(session, movie_id=movie_id, episode_id=episode_id)
    _media_ctx = build_projection_context_from_session(
        session,
        movie_id=movie_id,
        episode_id=episode_id,
        runtime_minutes=_rm,
    )
    row.display_status_projected = projected_status_display(
        REQUEST_STATUS,
        reason=REQUEST_REASON,
        runtime_minutes=_rm,
        media_context=_media_ctx,
    )
    row.display_progress = 0
    # Reset observation-tracking keys in extra so stale state from a previous
    # observation round cannot affect the new pass (e.g. plex_metadata_ready_seen).
    extra = dict(getattr(row, 'extra', {}) or {})
    extra.pop('plex_metadata_ready_seen', None)
    extra.pop('delete_reason', None)
    if activity_reason:
        extra['create_reason'] = str(activity_reason)
        extra['last_action_reason'] = str(activity_reason)
        extra['last_action'] = 'created'
        # Collection-named Activity batches need a provenance stamp here (e.g. batch_id /
        # recipe_id) when materialization is driven by Collections Add-to-*arr — deferred.
    if calendar_dummy_variant:
        extra['calendar_dummy_variant'] = calendar_dummy_variant
    row.extra = extra
    row.last_observed_at = func.now()
    row.updated_at = func.now()
    session.add(row)


def _mark_placeholder_rows_deleted(
    session,
    *,
    movie_id: int | None,
    episode_id: int | None,
    activity_reason: str | None = None,
) -> list[str]:
    q = session.query(Placeholder)
    if movie_id is not None:
        q = q.filter(Placeholder.movie_id == movie_id)
    elif episode_id is not None:
        q = q.filter(Placeholder.episode_id == episode_id)
    else:
        return []

    rows = q.all()
    paths = [r.path for r in rows if getattr(r, "path", None)]
    for row in rows:
        row.has_placeholder = False
        row.lifecycle_status = "DELETED"
        # Clear path so FS scan cannot match this tombstoned row to a sibling's on-disk file.
        # Column is NOT NULL — use empty string rather than SQL NULL.
        row.path = ""
        row.display_status = None
        row.display_status_projected = None
        row.display_reason = None
        row.display_progress = None
        row.queue_monitor_active = False
        row.queue_monitor_active_set_at = None
        row.last_observed_at = func.now()
        row.plex_placeholder_id = None
        row.jellyfin_placeholder_id = None
        row.emby_placeholder_id = None
        row.plex_id_observed_at = None
        row.jellyfin_id_observed_at = None
        row.emby_id_observed_at = None
        row.media_lookup_error = None
        row.media_lookup_last_attempt_at = None
        extra = dict(getattr(row, 'extra', {}) or {})
        if activity_reason:
            extra['delete_reason'] = str(activity_reason)
            extra['last_action_reason'] = str(activity_reason)
            extra['last_action'] = 'deleted'
        row.extra = extra
        row.updated_at = func.now()
        session.add(row)
    return paths


def _mark_placeholder_rows_deleted_for_episodes(
    session,
    *,
    episode_ids: list[int],
    activity_reason: str | None = None,
    bulk_series_id: int | None = None,
    bulk_series_title: str | None = None,
) -> list[str]:
    ids = [int(eid) for eid in (episode_ids or []) if eid is not None]
    if not ids:
        return []
    rows = session.query(Placeholder).filter(Placeholder.episode_id.in_(ids)).all()
    paths = [r.path for r in rows if getattr(r, "path", None)]
    for row in rows:
        row.has_placeholder = False
        row.lifecycle_status = "DELETED"
        # Clear path so FS scan cannot match this tombstoned row to a sibling's on-disk file.
        # Column is NOT NULL — use empty string rather than SQL NULL.
        row.path = ""
        row.display_status = None
        row.display_status_projected = None
        row.display_reason = None
        row.display_progress = None
        row.queue_monitor_active = False
        row.queue_monitor_active_set_at = None
        row.last_observed_at = func.now()
        row.plex_placeholder_id = None
        row.jellyfin_placeholder_id = None
        row.emby_placeholder_id = None
        row.plex_id_observed_at = None
        row.jellyfin_id_observed_at = None
        row.emby_id_observed_at = None
        row.media_lookup_error = None
        row.media_lookup_last_attempt_at = None
        extra = dict(getattr(row, "extra", {}) or {})
        if activity_reason:
            extra["delete_reason"] = str(activity_reason)
            extra["last_action_reason"] = str(activity_reason)
            extra["last_action"] = "deleted"
        if bulk_series_id is not None:
            extra["bulk_series_delete"] = True
            extra["bulk_delete_series_id"] = int(bulk_series_id)
        if bulk_series_title:
            extra["bulk_delete_series_title"] = str(bulk_series_title)
        row.extra = extra
        row.updated_at = func.now()
        session.add(row)
    return paths


def _record_series_bulk_delete_history(
    session,
    *,
    series: Series,
    removed_placeholders: int,
    files_deleted: int,
    activity_reason: str | None,
) -> None:
    """Persist one aggregate placeholder-activity row for series tombstone cleanup."""
    if int(removed_placeholders or 0) <= 0:
        return
    title = str(getattr(series, "title", "") or "Unknown Series").strip() or "Unknown Series"
    reason = (
        f"Series removed: tombstone cleanup, {int(removed_placeholders)} placeholders deleted"
        f" ({int(files_deleted or 0)} files deleted)"
    )
    if activity_reason:
        reason = f"{reason}. {str(activity_reason).strip()}"
    session.add(
        PlaceholderActivityHistory(
            occurred_at=datetime.now(timezone.utc),
            action="Deleted",
            item_type="series",
            placeholder_id=None,
            movie_id=None,
            episode_id=None,
            series_id=int(getattr(series, "id", 0) or 0) or None,
            season_id=None,
            season_number=None,
            instance_key=getattr(series, "instance_key", None),
            instance_id=getattr(series, "instance_id", None),
            event_type="placeholder_deleted_series_bulk",
            path=str(getattr(series, "placeholder_folder", "") or ""),
            item_title=title,
            series_title=title,
            reason=reason,
            status_label="Deleted",
            source="series_tombstone_bulk",
            event_log_id=None,
            extra_snapshot={
                "bulk_series_delete": True,
                "bulk_delete_series_id": int(getattr(series, "id", 0) or 0) or None,
                "bulk_delete_series_title": str(getattr(series, "title", "") or ""),
                "removed_placeholders": int(removed_placeholders or 0),
                "files_deleted": int(files_deleted or 0),
            },
        )
    )


def _obsolete_teardown_still_warranted(
    session,
    *,
    movie: Movie | None = None,
    episode: Episode | None = None,
    series: Series | None = None,
) -> bool:
    """Whether obsolete materialization should remove placeholders.

    Tear down when a real file exists, the catalog row is soft-deleted, or
    current determination rules still say obsolete (Never, calendar window, …).
    Skip only when delete/file justification evaporated and live rules no longer
    want removal (Arr delete-then-quick-readd).
    """
    from services.app_timezone import local_today
    from services.source_of_truth.determiner import (
        _resolve_episode_determination,
        _resolve_movie_determination,
    )
    from services.source_of_truth.placeholder_policy import policy_from_entity

    placeholders_enabled = bool(settings.coming_soon_placeholders_enabled)
    lookahead_days = int(settings.calendar_lookahead_days)
    now_date = local_today()

    if movie is not None:
        if bool(getattr(movie, "has_file", False)) or bool(getattr(movie, "is_deleted", False)):
            return True
        if not bool(getattr(movie, "has_placeholder", False)):
            return False
        det, _ = _resolve_movie_determination(
            session,
            movie,
            placeholders_enabled=placeholders_enabled,
            lookahead_days=lookahead_days,
            now_date=now_date,
        )
        return det == DETERMINATION_OBSOLETE

    if episode is not None:
        series_deleted = bool(getattr(series, "is_deleted", False)) if series is not None else False
        if (
            bool(getattr(episode, "has_file", False))
            or bool(getattr(episode, "is_deleted", False))
            or series_deleted
        ):
            return True
        if not bool(getattr(episode, "has_placeholder", False)):
            return False
        series_pol = policy_from_entity(series) if series is not None else None
        det, _ = _resolve_episode_determination(
            session,
            episode,
            placeholders_enabled=placeholders_enabled,
            lookahead_days=lookahead_days,
            now_date=now_date,
            series_policy=series_pol if series_pol in ("auto", "pinned", "never") else None,
            series_row=series,
        )
        return det == DETERMINATION_OBSOLETE

    return False


def _release_owned_session_before_fs(session, owns_session: bool):
    """Close owned sessions after the pre-FS commit so disk I/O does not pin a pool slot (#208).

    Shared-session callers keep their checkout (bulk chunk loops). Returns
    ``(session, owns_session)`` for the rest of the function / ``finally``.
    """
    if not owns_session or session is None:
        return session, owns_session
    try:
        session.close()
    except Exception:
        pass
    return None, False


def apply_movie_materialization(
    movie_id: int,
    session=None,
    activity_reason: str | None = None,
    *,
    defer_empty_folder_delete: bool = False,
    ensure_art: bool = True,
) -> dict[str, Any]:
    owns_session = session is None
    session = session or get_session()
    try:
        movie = session.query(Movie).filter(Movie.id == int(movie_id)).first()
        if not movie:
            return {"ok": False, "reason": "movie_not_found", "movie_id": movie_id}

        determination = getattr(movie, "determination", None)
        if determination == DETERMINATION_NEEDS:
            target_path = getattr(movie, "placeholder_filepath", None) or movie_placeholder_path(movie)
            _initial_variant = _compute_initial_dummy_variant_for_movie(movie, session=session)
            movie.has_placeholder = True
            movie.placeholder_filepath = target_path
            movie.updated_at = func.now()
            _mark_placeholder_row_active(
                session,
                movie_id=movie.id,
                episode_id=None,
                path=target_path,
                calendar_dummy_variant=_initial_variant,
                activity_reason=activity_reason,
            )
            _sync_content_placeholder_status(session, movie_id=movie.id, episode_id=None)

            # Apply initial status before art so Coming Soon banners use final display_status.
            placeholder_row = session.query(Placeholder).filter(
                Placeholder.movie_id == movie.id
            ).order_by(Placeholder.id.desc()).first()
            if placeholder_row:
                _apply_initial_status_for_placeholder(
                    session,
                    placeholder_id=placeholder_row.id,
                    event_type="creation",
                    activity_reason=activity_reason,
                    # Art is batch-enqueued after the needs loop (no poster I/O in this txn).
                    enqueue_art=ensure_art,
                )
            placeholder_id = int(placeholder_row.id) if placeholder_row and getattr(placeholder_row, "id", None) else None
            movie_pk = int(movie.id)

            # Persist canonical determination so the next materialization pass does not
            # re-select this row while determination==needs_placeholder (already fixed in DB).
            if bool(getattr(movie, "has_file", False)) or bool(getattr(movie, "is_deleted", False)):
                movie.determination = DETERMINATION_NOT_NEEDED
            else:
                movie.determination = DETERMINATION_EXISTS
            movie.determination_updated_at = func.now()

            session.add(movie)
            # Commit before FS so a later shared-session rollback cannot leave orphan files.
            session.commit()
            session, owns_session = _release_owned_session_before_fs(session, owns_session)
            created = ensure_placeholder_file(
                target_path, dummy_file_path=_dummy_file_path_for_variant(_initial_variant)
            )
            nfo_written = ensure_movie_nfo(target_path, movie)
            # Inline ensure_*_art only when callers opt in; core mats pass ensure_art=False.
            if ensure_art:
                try:
                    ensure_movie_art(movie, target_path)
                except Exception:
                    pass
            return {
                "ok": True,
                "action": "created_or_exists",
                "created": created,
                "deleted": False,
                "nfo_written": nfo_written,
                "path": target_path,
                "movie_id": movie_pk,
                "placeholder_id": placeholder_id,
            }

        if determination == DETERMINATION_OBSOLETE:
            # Lock the row for the obsolete decision + teardown so a concurrent re-add
            # cannot clear is_deleted mid-cleanup and still lose its placeholder.
            locked = (
                session.query(Movie)
                .filter(Movie.id == int(movie.id))
                .with_for_update()
                .first()
            )
            if not locked:
                return {"ok": False, "reason": "movie_not_found", "movie_id": movie_id}
            movie = locked
            # Stale guard is for Arr delete-then-quick-readd only. Never / calendar
            # and other live-title obsolete reasons still warrant teardown.
            if not _obsolete_teardown_still_warranted(session, movie=movie):
                return {
                    "ok": True,
                    "action": "noop_stale_obsolete",
                    "movie_id": movie.id,
                }
            # Do not re-check warrant after tombstoning: determination reads
            # Placeholder.has_placeholder and would false-trigger stale-noop,
            # leaving dirty deletes for a later shared-session commit.
            candidate_paths = _mark_placeholder_rows_deleted(
                session,
                movie_id=movie.id,
                episode_id=None,
                activity_reason=activity_reason,
            )
            if getattr(movie, "placeholder_filepath", None):
                candidate_paths.append(movie.placeholder_filepath)
            from services.source_of_truth.placeholder_path_reconcile import (
                collect_movie_placeholder_cleanup_paths,
            )

            candidate_paths = collect_movie_placeholder_cleanup_paths(movie, candidate_paths)
            first_path = next((p for p in candidate_paths if p), None)
            disk_paths = filter_movie_disk_cleanup_paths(session, movie, candidate_paths)
            movie_pk = int(movie.id)
            # Catalog clears in the same pre-FS commit as Placeholder tombstones so a
            # later shared-session rollback cannot leave tombstones without Movie flags.
            movie.has_placeholder = False
            movie.placeholder_filepath = None
            movie.determination = DETERMINATION_NOT_NEEDED
            movie.determination_updated_at = func.now()
            movie.updated_at = func.now()
            _sync_content_placeholder_status(session, movie_id=movie.id, episode_id=None)
            session.add(movie)
            session.commit()
            session, owns_session = _release_owned_session_before_fs(session, owns_session)
            cleanup_result = cleanup_movie_placeholder_files(
                candidate_paths=disk_paths,
                defer_empty_folder_delete=bool(defer_empty_folder_delete),
            )
            return {
                "ok": True,
                "action": "deleted_or_absent",
                "created": False,
                "deleted": cleanup_result.get("deleted", False),
                "nfo_deleted": cleanup_result.get("nfo_deleted", False),
                "directories_deleted": cleanup_result.get("directories_deleted", 0),
                "series_nfo_deleted": cleanup_result.get("series_nfo_deleted", False),
                "refresh_paths": cleanup_result.get("refresh_paths", []),
                "deferred_folder_deletes": cleanup_result.get("deferred_folder_deletes", []),
                "path": first_path,
                "movie_id": movie_pk,
            }

        return {"ok": True, "action": "noop", "movie_id": movie.id}
    except Exception as e:
        try:
            if session is not None:
                session.rollback()
        except Exception:
            pass
        return {"ok": False, "reason": str(e), "movie_id": movie_id}
    finally:
        if owns_session and session is not None:
            session.close()


def apply_episode_materialization(
    episode_id: int,
    session=None,
    activity_reason: str | None = None,
    *,
    ensure_art: bool = True,
) -> dict[str, Any]:
    owns_session = session is None
    session = session or get_session()
    try:
        episode = session.query(Episode).filter(Episode.id == int(episode_id)).first()
        if not episode:
            return {"ok": False, "reason": "episode_not_found", "episode_id": episode_id}

        season = session.query(Season).filter(Season.id == int(episode.season_id)).first()
        if not season:
            return {"ok": False, "reason": "season_not_found", "episode_id": episode_id}

        series = session.query(Series).filter(Series.id == int(season.series_id)).first()
        if not series:
            return {"ok": False, "reason": "series_not_found", "episode_id": episode_id}

        determination = getattr(episode, "determination", None)
        if determination == DETERMINATION_NEEDS:
            target_path = getattr(episode, "placeholder_filepath", None) or episode_placeholder_path(episode, season, series)
            _initial_variant = _compute_initial_dummy_variant_for_episode(episode, session=session)
            series_folder = getattr(series, "placeholder_folder", None)
            episode.has_placeholder = True
            episode.placeholder_filepath = target_path
            episode.updated_at = func.now()
            _mark_placeholder_row_active(
                session,
                movie_id=None,
                episode_id=episode.id,
                path=target_path,
                series_id=series.id,
                season_id=season.id,
                calendar_dummy_variant=_initial_variant,
                activity_reason=activity_reason,
            )
            _sync_content_placeholder_status(session, movie_id=None, episode_id=episode.id)

            # Apply initial status before art so Coming Soon / New Ep. banners use final status.
            placeholder_row = session.query(Placeholder).filter(
                Placeholder.episode_id == episode.id
            ).order_by(Placeholder.id.desc()).first()
            if placeholder_row:
                _apply_initial_status_for_placeholder(
                    session,
                    placeholder_id=placeholder_row.id,
                    event_type="creation",
                    activity_reason=activity_reason,
                    # Event mats batch art after the needs loop; full/lite keep inline enqueue.
                    enqueue_art=ensure_art,
                )
            placeholder_id = int(placeholder_row.id) if placeholder_row and getattr(placeholder_row, "id", None) else None
            episode_pk = int(episode.id)

            if bool(getattr(episode, "has_file", False)) or bool(getattr(episode, "is_deleted", False)):
                episode.determination = DETERMINATION_NOT_NEEDED
            else:
                episode.determination = DETERMINATION_EXISTS
            episode.determination_updated_at = func.now()

            session.add(episode)
            # Commit before FS so a later shared-session rollback cannot leave orphan files.
            session.commit()
            session, owns_session = _release_owned_session_before_fs(session, owns_session)
            created = ensure_placeholder_file(
                target_path, dummy_file_path=_dummy_file_path_for_variant(_initial_variant)
            )
            nfo_written = ensure_episode_nfo(target_path, episode, season, series)
            try:
                series_nfo_written = ensure_series_nfo(series, folder=series_folder)
            except Exception:
                series_nfo_written = False
            if ensure_art:
                try:
                    from services.placeholder_overlay_recipe import (
                        bind_recipe_context_for_placeholder,
                        reset_active_overlay_recipe_id,
                    )

                    recipe_token = (
                        bind_recipe_context_for_placeholder(int(placeholder_id))
                        if placeholder_id
                        else None
                    )
                    try:
                        ensure_series_art(series, series_folder=series_folder)
                        ensure_episode_still_art(episode, season, series, target_path)
                    finally:
                        if recipe_token is not None:
                            reset_active_overlay_recipe_id(recipe_token)
                except Exception:
                    pass
            return {
                "ok": True,
                "action": "created_or_exists",
                "created": created,
                "deleted": False,
                "nfo_written": nfo_written,
                "series_nfo_written": series_nfo_written,
                "path": target_path,
                "episode_id": episode_pk,
                "placeholder_id": placeholder_id,
            }

        if determination == DETERMINATION_OBSOLETE:
            locked = (
                session.query(Episode)
                .filter(Episode.id == int(episode.id))
                .with_for_update()
                .first()
            )
            if not locked:
                return {"ok": False, "reason": "episode_not_found", "episode_id": episode_id}
            episode = locked
            # Episode row lock covers Arr delete-then-readd races. Do not FOR UPDATE the
            # series row: series Never/Pinned tears down many episodes and a series lock
            # convoys other API checkouts onto long pool holds (#208).
            if series is not None and getattr(series, "id", None) is not None:
                series = session.get(Series, int(series.id)) or series
            # Stale guard is for Arr delete-then-quick-readd only. Never / calendar
            # and other live-title obsolete reasons still warrant teardown.
            if not _obsolete_teardown_still_warranted(session, episode=episode, series=series):
                return {
                    "ok": True,
                    "action": "noop_stale_obsolete",
                    "episode_id": episode.id,
                }
            # Same as movie obsolete: warrant must not run after Placeholder tombstones.
            candidate_paths = _mark_placeholder_rows_deleted(
                session,
                movie_id=None,
                episode_id=episode.id,
                activity_reason=activity_reason,
            )
            if getattr(episode, "placeholder_filepath", None):
                candidate_paths.append(episode.placeholder_filepath)
            from services.source_of_truth.placeholder_path_reconcile import (
                collect_episode_placeholder_cleanup_paths,
            )

            candidate_paths = collect_episode_placeholder_cleanup_paths(
                episode, season, series, candidate_paths
            )
            first_path = next((p for p in candidate_paths if p), None)
            episode_pk = int(episode.id)
            # Resolve path guards + sibling state before commit; FS runs with no session.
            disk_paths, series_has_placeholders = prepare_episode_placeholder_cleanup(
                session,
                series=series,
                candidate_paths=candidate_paths,
            )

            episode.has_placeholder = False
            episode.placeholder_filepath = None
            episode.determination = DETERMINATION_NOT_NEEDED
            episode.determination_updated_at = func.now()
            episode.updated_at = func.now()
            _sync_content_placeholder_status(session, movie_id=None, episode_id=episode.id)
            session.add(episode)
            session.commit()
            session, owns_session = _release_owned_session_before_fs(session, owns_session)
            cleanup_result = cleanup_episode_placeholder_files(
                None,
                season=season,
                series=series,
                candidate_paths=[],
                paths_prefiltered=disk_paths,
                series_has_placeholders=bool(series_has_placeholders),
            )
            return {
                "ok": True,
                "action": "deleted_or_absent",
                "created": False,
                "deleted": cleanup_result.get("deleted", False),
                "nfo_deleted": cleanup_result.get("nfo_deleted", False),
                "directories_deleted": cleanup_result.get("directories_deleted", 0),
                "series_nfo_deleted": cleanup_result.get("series_nfo_deleted", False),
                "refresh_paths": cleanup_result.get("refresh_paths", []),
                "path": first_path,
                "episode_id": episode_pk,
            }

        return {"ok": True, "action": "noop", "episode_id": episode.id}
    except Exception as e:
        try:
            if session is not None:
                session.rollback()
        except Exception:
            pass
        return {"ok": False, "reason": str(e), "episode_id": episode_id}
    finally:
        if owns_session and session is not None:
            session.close()


def _run_materialization_for_ids(
    session,
    *,
    movie_ids: list[int],
    episode_ids: list[int],
    observation_source: str,
    density_scope_episode_ids: list[int] | None = None,
    skip_density: bool = False,
    on_item_progress=None,
    stall_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Shared materialization core for full-sync and event-scoped runs.

    ``density_scope_episode_ids``: episodes that define which series to evaluate for
    series-density stubs. Defaults to ``episode_ids``. Event callers should pass the
    original entity ids (before NEEDS/OBSOLETE filtering) so series stubs still update
    when density short-circuits episode rows to not_needed.

    ``skip_density``: when True, omit TV density (used by chunked full sync so density
    runs in its own short commit batches after movie/episode chunks).

    ``on_item_progress(done_in_call, stats)``: optional mid-chunk Activity callback.
    Called after each entity (throttled ~3s) so the UI is not stuck until commit.

    ``stall_state``: optional mutable dict updated with ``phase`` / ``series_id`` for
    scoped-mat stall heartbeats.
    """
    stats: dict[str, Any] = {
        "movies_considered": 0,
        "episodes_considered": 0,
        "created": 0,
        "deleted": 0,
        "noop": 0,
        "errors": 0,
        "files_created": 0,
        "files_deleted": 0,
        "directories_deleted": 0,
        "nfo_written": 0,
        "nfo_deleted": 0,
        "series_nfo_deleted": 0,
        "media_refresh_requested": 0,
        "media_refresh_failed": 0,
        "media_id_observed_plex": 0,
        "media_id_observed_jellyfin": 0,
        "media_id_observed_emby": 0,
        "media_id_observe_failed": 0,
        "hybrid_slice_enqueued": 0,
        "hybrid_slice_job_id": None,
        "hybrid_slice_coalesced": 0,
        "overlap_enabled": 0,
        "overlap_checkpoint_count": 0,
        "overlap_slices_enqueued": 0,
        "overlap_slices_coalesced": 0,
        "overlap_refresh_suppressed": 0,
        "overlap_skipped_min_candidates": 0,
        "overlap_skipped_pending_guard": 0,
        "overlap_first_checkpoint_at_seconds": None,
        "overlap_last_trigger": None,
        "observation_trail_enqueued": 0,
        "observation_trail_job_id": None,
        "observation_trail_group_id": None,
        "movie_refresh_triggered": False,
        "tv_refresh_triggered": False,
    }
    changed_paths: set[str] = set()
    delete_refresh_paths: set[str] = set()
    deferred_movie_folder_deletes: set[str] = set()
    stats["movies_considered"] = len(movie_ids)
    stats["episodes_considered"] = len(episode_ids)
    activity_reason = _activity_reason_from_observation_source(observation_source)
    overlap_enabled = _materialization_overlap_enabled()
    overlap_started = time.monotonic()
    overlap_state: dict[str, Any] = {
        "movie_processed": 0,
        "episode_processed": 0,
        "pending_candidate_ids": set(),
        "pending_created_paths": set(),
        "pending_delete_paths": set(),
        "last_checkpoint_mono": overlap_started,
        "checkpoint_sequence": 0,
    }
    is_full_sync = (observation_source == "full_sync_materialization")
    event_scoped = (not is_full_sync) and str(observation_source or "").startswith("event_")
# Never run poster/TMDB ensure inside the materialization chunk transaction.
    # Status apply enqueues art jobs; event/full/lite batch-enqueue after needs loops.
    ensure_art = False
    # Mid-commit during needs FS loops for event mats and long full/lite chunks.
    mid_commit_needs = True
    movie_phase_start_mono: float | None = None
    last_movie_periodic_refresh_mono: float | None = None
    episode_phase_start_mono: float | None = None
    last_episode_periodic_refresh_mono: float | None = None
    bulk_initial_non_plex_refresh_done = False
    scoped_core_started = time.monotonic()
    items_completed = 0
    last_item_progress_mono = 0.0

    def _note_item_progress(n: int = 1, *, force: bool = False) -> None:
        nonlocal items_completed, last_item_progress_mono
        if n > 0:
            items_completed += int(n)
        if not callable(on_item_progress):
            return
        if items_completed <= 0 and not force:
            return
        now = time.monotonic()
        if not force and (now - last_item_progress_mono) < 3.0:
            return
        last_item_progress_mono = now
        try:
            on_item_progress(items_completed, stats)
        except Exception:
            pass

    def _scoped_phase(label: str) -> None:
        if isinstance(stall_state, dict):
            stall_state["phase"] = str(label)
        if is_full_sync:
            return
        logger.info(
            f"Scoped materialization phase [{observation_source}]: {label} "
            f"elapsed_s={time.monotonic() - scoped_core_started:.1f}",
            extra={"emoji_type": "info"},
        )

    def _trigger_bulk_initial_media_server_refresh() -> None:
        """Trigger a combined library refresh for all media servers after bulk operations."""
        if is_full_sync:
            # Full sync uses path overlap + delayed_final (#181), not bulk_initial.
            return
        nonlocal bulk_initial_non_plex_refresh_done
        if bulk_initial_non_plex_refresh_done:
            return
        if observation_source_skips_bulk_section_refresh(observation_source):
            bulk_initial_non_plex_refresh_done = True
            return

        broker_out = prepare_bulk_section_refresh(
            observation_source=observation_source,
            has_movies=bool(movie_ids),
            has_episodes=bool(episode_ids),
            resolve_section_ids=_target_refresh_section_ids,
        )
        if not bool(broker_out.get("allow_schedule", False)):
            return

        refresh_has_movies = bool(broker_out.get("has_movies"))
        refresh_has_episodes = bool(broker_out.get("has_episodes"))

        def _delayed_media_server_refresh():
            try:
                refresh_stats = refresh_selected_sections(
                    has_movies=refresh_has_movies,
                    has_episodes=refresh_has_episodes,
                    include_plex=True,
                    include_jellyfin=True,
                    include_emby=True,
                )
                logger.info(
                    f"Completed delayed media server library refresh: refreshed={refresh_stats.get('refreshed', 0)} "
                    f"failed={refresh_stats.get('failed', 0)}",
                    extra={"emoji_type": "success"},
                )
            finally:
                reset_bulk_intent_after_dispatch()

        _schedule_media_refresh(
            _delayed_media_server_refresh,
            delay_seconds=20.0,
            kind=KIND_BULK_INITIAL,
            payload={
                "has_movies": refresh_has_movies,
                "has_episodes": refresh_has_episodes,
                "include_plex": True,
                "include_jellyfin": True,
                "include_emby": True,
            },
            log_message="Bulk sync scheduled initial media server library refresh in 20 seconds.",
            coalesce=True,
        )
        bulk_initial_non_plex_refresh_done = True

    def _emit_overlap_checkpoint(trigger_reason: str, *, force: bool = False) -> None:
        if not overlap_enabled or event_scoped:
            # Event-scoped runs are usually one title; delayed_final covers them.
            # Full sync uses path overlap for progressive visibility (#181).
            return

        now_mono = time.monotonic()
        overlap_state["checkpoint_sequence"] += 1
        stats["overlap_checkpoint_count"] += 1
        stats["overlap_last_trigger"] = str(trigger_reason)
        if stats.get("overlap_first_checkpoint_at_seconds") is None:
            stats["overlap_first_checkpoint_at_seconds"] = int(max(0.0, now_mono - overlap_started))

        candidate_ids = [int(x) for x in overlap_state["pending_candidate_ids"] if x is not None]
        if not force and len(candidate_ids) < _overlap_min_candidates():
            stats["overlap_skipped_min_candidates"] += 1
            overlap_state["last_checkpoint_mono"] = now_mono
            overlap_state["movie_processed"] = 0
            overlap_state["episode_processed"] = 0
            return

        active_slices = 0 # No more slices
        if False: # Skip slice guard
            stats["overlap_skipped_pending_guard"] += 1
            overlap_state["last_checkpoint_mono"] = now_mono
            overlap_state["movie_processed"] = 0
            overlap_state["episode_processed"] = 0
            return

        created_paths = set(overlap_state["pending_created_paths"])
        delete_paths = set(overlap_state["pending_delete_paths"])
        if created_paths or delete_paths:
            target_sections = _target_refresh_section_ids(
                    has_movies=bool(movie_ids),
                    has_episodes=bool(episode_ids),
                )
            lease = try_acquire_refresh_lease(
                section_ids=target_sections,
                source="materialization_overlap_checkpoint",
                min_interval_seconds=_overlap_refresh_min_interval_seconds(),
                lease_seconds=_overlap_refresh_lease_seconds(),
            )
            if bool(lease.get("allowed", False)):
                def _delayed_plex_path_refresh(_created_paths, _delete_paths):
                    refresh_stats = refresh_all_path_batches_with_section_fallback(
                        [
                            (_created_paths, "Created"),
                            (_delete_paths, "Deleted"),
                        ],
                        has_movies=bool(movie_ids),
                        has_episodes=bool(episode_ids),
                        enable_section_fallback=False,
                        fallback_wait_seconds=0,
                        include_plex=True,
                    )
                    logger.info(
                        f"Completed delayed Plex path refresh: refreshed={refresh_stats.get('refreshed', 0)} "
                        f"failed={refresh_stats.get('failed', 0)}",
                        extra={"emoji_type": "success"},
                    )

                if use_job_driven_refresh() and _enqueue_media_refresh_via_new_session(
                    kind=KIND_OVERLAP_PATH_BATCH,
                    payload={
                        "has_movies": bool(movie_ids),
                        "has_episodes": bool(episode_ids),
                        "include_plex": True,
                        "created_paths": sorted(set(created_paths)),
                        "delete_paths": sorted(set(delete_paths)),
                    },
                    delay_seconds=20.0,
                ):
                    pass
                else:
                    threading.Timer(20.0, _delayed_plex_path_refresh, args=(set(created_paths), set(delete_paths))).start()
                overlap_state["pending_created_paths"].clear()
                overlap_state["pending_delete_paths"].clear()
                logger.info("Scheduled delayed Plex path refresh in 20 seconds.", extra={"emoji_type": "info"})
            else:
                stats["overlap_refresh_suppressed"] += 1
                logger.info(
                    "Materialization overlap refresh suppressed by durable throttle "
                    f"reason={lease.get('reason')} blocked_sections={lease.get('blocked_section_ids')}",
                    extra={"emoji_type": "info"},
                )

        if candidate_ids:
            # Instead of observation slices, we now just trigger a standard refresh for the new items.
            _trigger_bulk_initial_media_server_refresh()
            overlap_state["pending_candidate_ids"].clear()

        overlap_state["last_checkpoint_mono"] = now_mono
        overlap_state["movie_processed"] = 0
        overlap_state["episode_processed"] = 0

    def _split_movie_ids_by_determination(session, ids: list[int]) -> tuple[list[int], list[int]]:
        if not ids:
            return [], []
        rows = session.query(Movie.id, Movie.determination).filter(Movie.id.in_(ids)).all()
        obsolete_ids: list[int] = []
        needs_ids: list[int] = []
        for mid, det in rows:
            if det == DETERMINATION_OBSOLETE:
                obsolete_ids.append(int(mid))
            elif det == DETERMINATION_NEEDS:
                needs_ids.append(int(mid))
        return obsolete_ids, needs_ids

    def _process_single_movie_materialization(movie_id: int) -> None:
        nonlocal stats, changed_paths, delete_refresh_paths, deferred_movie_folder_deletes
        result = apply_movie_materialization(
            movie_id,
            session=session,
            activity_reason=activity_reason,
            defer_empty_folder_delete=not is_full_sync,
            ensure_art=ensure_art,
        )
        if not result.get("ok"):
            stats["errors"] += 1
            logger.error(
                f"Movie materialization failed movie_id={movie_id}: {result.get('reason')}",
                extra={"emoji_type": "error"},
            )
            return

        action = result.get("action")
        if action == "created_or_exists":
            if result.get("created"):
                stats["created"] += 1
            else:
                stats["noop"] += 1
            if result.get("created"):
                logger.info(
                    f"Placeholder created for movie_id={movie_id}",
                    extra={"emoji_type": "create"},
                )
            logger.debug(
                f"Placeholder materialized for movie_id={movie_id}: "
                f"state={'created' if result.get('created') else 'already_present'} "
                f"path={result.get('path')}",
                extra={"emoji_type": "create"},
            )
            if result.get("created"):
                stats["files_created"] += 1
                path = result.get("path")
                if path:
                    changed_paths.add(path)
                    overlap_state["pending_created_paths"].add(path)
            placeholder_id = result.get("placeholder_id")
            if placeholder_id:
                overlap_state["pending_candidate_ids"].add(int(placeholder_id))
            if result.get("nfo_written"):
                stats["nfo_written"] += 1
        elif action == "deleted_or_absent":
            stats["deleted"] += 1
            logger.debug(
                f"Placeholder cleanup for movie_id={movie_id}: "
                f"state={'deleted' if result.get('deleted') else 'already_absent'} "
                f"path={result.get('path')} "
                f"dirs_deleted={int(result.get('directories_deleted', 0) or 0)}",
                extra={"emoji_type": "delete"},
            )
            if result.get("deleted"):
                stats["files_deleted"] += 1
            if result.get("nfo_deleted"):
                stats["nfo_deleted"] += 1
            stats["directories_deleted"] += int(result.get("directories_deleted", 0) or 0)
            if result.get("series_nfo_deleted"):
                stats["series_nfo_deleted"] += 1
            for refresh_path in result.get("refresh_paths", []) or []:
                delete_refresh_paths.add(refresh_path)
                overlap_state["pending_delete_paths"].add(refresh_path)
            for folder in result.get("deferred_folder_deletes", []) or []:
                if folder:
                    deferred_movie_folder_deletes.add(str(folder))
        else:
            stats["noop"] += 1

        if overlap_enabled:
            overlap_state["movie_processed"] += 1
            now_mono = time.monotonic()
            should_trigger, trigger_kind = _should_trigger_overlap_checkpoint(
                processed_since_checkpoint=int(overlap_state["movie_processed"]),
                count_threshold=_overlap_checkpoint_threshold("movie"),
                last_checkpoint_mono=float(overlap_state["last_checkpoint_mono"]),
                now_mono=now_mono,
                staleness_seconds=_overlap_staleness_seconds(),
            )
            if should_trigger:
                _emit_overlap_checkpoint(f"movie_{trigger_kind}")

    from services.task_run_cancel import maybe_check_active_cancel

    movie_obsolete_ids, _movie_needs_seed = _split_movie_ids_by_determination(session, movie_ids)
    for idx, movie_id in enumerate(movie_obsolete_ids, start=1):
        maybe_check_active_cancel(idx)
        _process_single_movie_materialization(movie_id)
        _note_item_progress()
    if movie_obsolete_ids:
        run_determination_for_entities_in_session(session, movie_ids=list(movie_obsolete_ids), episode_ids=[])
    _scoped_phase(
        "obsolete movie pass done (includes secondary scoped determination when obsolete set non-empty)"
    )
    if movie_ids:
        pending_movie_needs = [
            int(r[0])
            for r in session.query(Movie.id)
            .filter(Movie.id.in_(movie_ids), Movie.determination == DETERMINATION_NEEDS)
            .all()
        ]
    else:
        pending_movie_needs = []
    movie_needs_total = len(pending_movie_needs)
    for idx, movie_id in enumerate(pending_movie_needs, start=1):
        maybe_check_active_cancel(idx)
        if isinstance(stall_state, dict) and movie_needs_total:
            stall_state["phase"] = f"needs-placeholder movie {idx}/{movie_needs_total}"
        _process_single_movie_materialization(movie_id)
        _note_item_progress()
        _mid_commit_needs_pass(
            session,
            enabled=mid_commit_needs,
            idx=idx,
            total=movie_needs_total,
        )
    _scoped_phase("needs-placeholder movie pass done")
    _note_item_progress(0, force=True)

    def _split_episode_ids_by_determination(session, ids: list[int]) -> tuple[list[int], list[int]]:
        if not ids:
            return [], []
        rows = session.query(Episode.id, Episode.determination).filter(Episode.id.in_(ids)).all()
        obsolete_ids: list[int] = []
        needs_ids: list[int] = []
        for eid, det in rows:
            if det == DETERMINATION_OBSOLETE:
                obsolete_ids.append(int(eid))
            elif det == DETERMINATION_NEEDS:
                needs_ids.append(int(eid))
        return obsolete_ids, needs_ids

    def _process_single_episode_materialization(episode_id: int) -> None:
        nonlocal stats, changed_paths, delete_refresh_paths
        result = apply_episode_materialization(
            episode_id,
            session=session,
            activity_reason=activity_reason,
            ensure_art=ensure_art,
        )
        if not result.get("ok"):
            stats["errors"] += 1
            logger.error(
                f"Episode materialization failed episode_id={episode_id}: {result.get('reason')}",
                extra={"emoji_type": "error"},
            )
            return

        action = result.get("action")
        if action == "created_or_exists":
            if result.get("created"):
                stats["created"] += 1
            else:
                stats["noop"] += 1
            if result.get("created"):
                logger.info(
                    f"Placeholder created for episode_id={episode_id}",
                    extra={"emoji_type": "create"},
                )
            logger.debug(
                f"Placeholder materialized for episode_id={episode_id}: "
                f"state={'created' if result.get('created') else 'already_present'} "
                f"path={result.get('path')}",
                extra={"emoji_type": "create"},
            )
            if result.get("created"):
                stats["files_created"] += 1
                path = result.get("path")
                if path:
                    changed_paths.add(path)
                    overlap_state["pending_created_paths"].add(path)
            placeholder_id = result.get("placeholder_id")
            if placeholder_id:
                overlap_state["pending_candidate_ids"].add(int(placeholder_id))
            # count episode and series-level NFO writes
            if result.get("nfo_written") or result.get("series_nfo_written"):
                stats["nfo_written"] += 1
        elif action == "deleted_or_absent":
            stats["deleted"] += 1
            logger.debug(
                f"Placeholder cleanup for episode_id={episode_id}: "
                f"state={'deleted' if result.get('deleted') else 'already_absent'} "
                f"path={result.get('path')} "
                f"dirs_deleted={int(result.get('directories_deleted', 0) or 0)} "
                f"series_nfo_deleted={bool(result.get('series_nfo_deleted', False))}",
                extra={"emoji_type": "delete"},
            )
            if result.get("deleted"):
                stats["files_deleted"] += 1
            if result.get("nfo_deleted"):
                stats["nfo_deleted"] += 1
            stats["directories_deleted"] += int(result.get("directories_deleted", 0) or 0)
            if result.get("series_nfo_deleted"):
                stats["series_nfo_deleted"] += 1
            for refresh_path in result.get("refresh_paths", []) or []:
                delete_refresh_paths.add(refresh_path)
                overlap_state["pending_delete_paths"].add(refresh_path)
        else:
            stats["noop"] += 1

        if overlap_enabled:
            overlap_state["episode_processed"] += 1
            now_mono = time.monotonic()
            should_trigger, trigger_kind = _should_trigger_overlap_checkpoint(
                processed_since_checkpoint=int(overlap_state["episode_processed"]),
                count_threshold=_overlap_checkpoint_threshold("episode"),
                last_checkpoint_mono=float(overlap_state["last_checkpoint_mono"]),
                now_mono=now_mono,
                staleness_seconds=_overlap_staleness_seconds(),
            )
            if should_trigger:
                _emit_overlap_checkpoint(f"episode_{trigger_kind}")

    def _process_deleted_series_bulk(series_id: int, series_episode_ids: list[int]) -> None:
        nonlocal stats, delete_refresh_paths
        ids = [int(x) for x in (series_episode_ids or []) if x is not None]
        if not ids:
            return
        series = (
            session.query(Series)
            .filter(Series.id == int(series_id))
            .with_for_update()
            .first()
        )
        if not series:
            for episode_id in ids:
                _process_single_episode_materialization(episode_id)
                _note_item_progress()
            return
        # Quick delete-then-readd: another worker may have cleared is_deleted already.
        if not bool(getattr(series, "is_deleted", False)):
            logger.info(
                f"Series bulk tombstone cleanup skipped for series_id={int(series_id)} "
                f"(no longer soft-deleted; likely re-added); falling back to per-episode materialization",
                extra={"emoji_type": "info"},
            )
            for episode_id in ids:
                _process_single_episode_materialization(episode_id)
                _note_item_progress()
            return

        candidate_paths = _mark_placeholder_rows_deleted_for_episodes(
            session,
            episode_ids=ids,
            activity_reason=activity_reason,
            bulk_series_id=int(series_id),
            bulk_series_title=str(getattr(series, "title", "") or ""),
        )
        db_paths = [
            r[0]
            for r in session.query(Episode.placeholder_filepath)
            .filter(Episode.id.in_(ids), Episode.placeholder_filepath.isnot(None))
            .all()
        ]
        candidate_paths.extend([p for p in db_paths if p])
        disk_paths = filter_episode_disk_cleanup_paths(
            session, series=series, paths=candidate_paths
        )
        session.query(Episode).filter(Episode.id.in_(ids)).update(
            {
                Episode.has_placeholder: False,
                Episode.placeholder_filepath: None,
                Episode.updated_at: func.now(),
            },
            synchronize_session=False,
        )
        from services.series_episode_stats_hooks import refresh_series_stats_after_bulk

        refresh_series_stats_after_bulk(session, series_ids={int(series_id)})
        # Commit DB before FS so a later chunk rollback cannot leave disk ahead of catalog.
        session.commit()
        cleanup_result = cleanup_deleted_series_placeholder_files(
            None,
            series=series,
            candidate_paths=[],
            paths_prefiltered=disk_paths,
        )
        stats["deleted"] += len(ids)
        files_deleted_count = int(cleanup_result.get("files_deleted", 0) or 0)
        stats["files_deleted"] += files_deleted_count
        stats["nfo_deleted"] += int(cleanup_result.get("nfo_deleted_count", 0) or 0)
        stats["directories_deleted"] += int(cleanup_result.get("directories_deleted", 0) or 0)
        if cleanup_result.get("series_nfo_deleted"):
            stats["series_nfo_deleted"] += 1
        _record_series_bulk_delete_history(
            session,
            series=series,
            removed_placeholders=len(ids),
            files_deleted=files_deleted_count,
            activity_reason=activity_reason,
        )
        session.commit()
        for refresh_path in cleanup_result.get("refresh_paths", []) or []:
            delete_refresh_paths.add(refresh_path)
            overlap_state["pending_delete_paths"].add(refresh_path)
        logger.debug(
            f"Series-level placeholder cleanup for deleted series_id={int(series_id)} "
            f"title={getattr(series, 'title', None)!r}: episodes={len(ids)} "
            f"files_deleted={int(cleanup_result.get('files_deleted', 0) or 0)} "
            f"dirs_deleted={int(cleanup_result.get('directories_deleted', 0) or 0)}",
            extra={"emoji_type": "delete"},
        )
        _note_item_progress(len(ids), force=True)

    episode_obsolete_ids, _episode_needs_seed = _split_episode_ids_by_determination(session, episode_ids)
    bulk_deleted_series_map: dict[int, list[int]] = {}
    if episode_obsolete_ids:
        deleted_series_rows = (
            session.query(Episode.id, Season.series_id)
            .join(Season, Episode.season_id == Season.id)
            .join(Series, Season.series_id == Series.id)
            .filter(Episode.id.in_(episode_obsolete_ids), Series.is_deleted == True)  # noqa: E712
            .all()
        )
        for eid, sid in deleted_series_rows:
            if sid is None:
                continue
            bulk_deleted_series_map.setdefault(int(sid), []).append(int(eid))
    bulk_episode_ids = {eid for eids in bulk_deleted_series_map.values() for eid in eids}
    for sid, eids in bulk_deleted_series_map.items():
        _process_deleted_series_bulk(sid, eids)
    for idx, episode_id in enumerate(episode_obsolete_ids, start=1):
        maybe_check_active_cancel(idx)
        if episode_id in bulk_episode_ids:
            continue
        _process_single_episode_materialization(episode_id)
        _note_item_progress()
    if episode_obsolete_ids:
        run_determination_for_entities_in_session(session, movie_ids=[], episode_ids=list(episode_obsolete_ids))
    if episode_ids:
        pending_episode_needs = [
            int(r[0])
            for r in session.query(Episode.id)
            .filter(Episode.id.in_(episode_ids), Episode.determination == DETERMINATION_NEEDS)
            .all()
        ]
    else:
        pending_episode_needs = []
    episode_needs_total = len(pending_episode_needs)
    for idx, episode_id in enumerate(pending_episode_needs, start=1):
        maybe_check_active_cancel(idx)
        if isinstance(stall_state, dict) and episode_needs_total:
            stall_state["phase"] = f"needs-placeholder episode {idx}/{episode_needs_total}"
        _process_single_episode_materialization(episode_id)
        _note_item_progress()
        _mid_commit_needs_pass(
            session,
            enabled=mid_commit_needs,
            idx=idx,
            total=episode_needs_total,
        )
    _scoped_phase("episode obsolete + needs passes done")
    if pending_movie_needs or pending_episode_needs:
        try:
            art_n = _enqueue_art_for_created_placeholders(
                session,
                movie_ids=pending_movie_needs or None,
                episode_ids=pending_episode_needs or None,
            )
            if art_n:
                _scoped_phase(f"batched art refresh enqueue for {art_n} placeholders")
        except Exception as art_exc:
            logger.warning(
                f"Materialization art enqueue skipped [{observation_source}]: {art_exc}",
                extra={"emoji_type": "warning"},
            )
    _note_item_progress(0, force=True)
    # TV density stubs: series and/or season (also clears leftovers after switching away).
    if skip_density:
        _scoped_phase("tv density skipped (caller batches density separately)")
    else:
        try:
            from services.source_of_truth.series_density_materializer import (
                all_active_series_ids,
                run_series_density_for_series_ids,
                series_ids_for_episode_ids,
                series_ids_with_density_stubs,
            )
            from services.source_of_truth.season_density_materializer import (
                run_season_density_for_series_ids,
                series_ids_with_season_density_stubs,
            )
            from services.source_of_truth.tv_density import tv_placeholder_density

            density = tv_placeholder_density()
            density_series_ids: list[int] = []
            scope_episode_ids = (
                density_scope_episode_ids if density_scope_episode_ids is not None else episode_ids
            )
            if is_full_sync and density in ("series", "season"):
                density_series_ids = all_active_series_ids(session)
            else:
                density_series_ids = series_ids_for_episode_ids(session, scope_episode_ids or [])
                leftover: set[int] = set()
                if density != "series":
                    leftover |= set(series_ids_with_density_stubs(session))
                if density != "season":
                    leftover |= set(series_ids_with_season_density_stubs(session))
                if leftover:
                    density_series_ids = sorted(set(density_series_ids) | leftover)

            if density_series_ids:
                # Commit episode/movie placeholder work first, then density in
                # per-series short sessions so FS/art cannot hold catalog locks
                # (lite/reconcile/tag/event all use this path; full sync batches separately).
                try:
                    session.commit()
                    _scoped_phase("committed core before tv density short sessions")
                    _apply_materialization_lock_timeout(session)
                except Exception:
                    try:
                        session.rollback()
                    except Exception:
                        pass
                    raise
                series_stats, season_stats = _run_event_scoped_tv_density_short_sessions(
                    density_series_ids,
                    activity_reason=activity_reason or "series_density",
                    stall_state=stall_state,
                    ensure_art=ensure_art,
                )
                stats["series_density"] = series_stats
                stats["season_density"] = season_stats
                logger.info(
                    f"Series density pass: considered={series_stats.get('series_considered', 0)} "
                    f"created={series_stats.get('created', 0)} "
                    f"retired={series_stats.get('retired', 0)} "
                    f"errors={series_stats.get('errors', 0)}",
                    extra={"emoji_type": "info"},
                )
                logger.info(
                    f"Season density pass: series={season_stats.get('series_considered', 0)} "
                    f"seasons={season_stats.get('seasons_considered', 0)} "
                    f"created={season_stats.get('created', 0)} "
                    f"retired={season_stats.get('retired', 0)} "
                    f"errors={season_stats.get('errors', 0)}",
                    extra={"emoji_type": "info"},
                )
                for path in list(series_stats.get("created_paths") or []) + list(
                    season_stats.get("created_paths") or []
                ):
                    if path:
                        changed_paths.add(str(path))
                for path in list(series_stats.get("deleted_paths") or []) + list(
                    season_stats.get("deleted_paths") or []
                ):
                    if path:
                        delete_refresh_paths.add(str(path))
                _scoped_phase("tv density passes done")
        except Exception as exc:
            logger.error(f"TV density pass failed: {exc}", extra={"emoji_type": "error"})
            stats["tv_density_error"] = str(exc)

    # Final overlap flush coalesces path refreshes for large materialization passes. For
    # event_scoped runs (``event_*`` sources, e.g. ARR webhooks) it is usually 1 title and
    # the checkpoint still called ``try_acquire_refresh_lease`` / job enqueue and could
    # block 10s+ on DB locks while this session held rows. The delayed final block below
    # already schedules the same path refresh with created_paths/delete_refresh_paths.
    if overlap_enabled and (movie_ids or episode_ids) and not event_scoped:
        _scoped_phase("before final overlap checkpoint")
        _emit_overlap_checkpoint("final_loop_flush", force=True)
        _scoped_phase("after final overlap checkpoint")
    elif overlap_enabled and (movie_ids or episode_ids) and event_scoped:
        logger.info(
            f"Skipped final overlap checkpoint (event_scoped source={observation_source}) — "
            f"delayed final path refresh still scheduled with collected paths",
            extra={"emoji_type": "info"},
        )

    logger.info(
        "Placeholder creation summary: "
        f"placeholders_created={stats['created']} "
        f"already_present={stats['noop']} "
        f"deleted={stats['deleted']} "
        f"errors={stats['errors']} "
        f"nfo_written={stats['nfo_written']}",
        extra={"emoji_type": "success"},
    )

    # Commit core placeholder/movie/episode writes here so row locks release before
    # job enqueue / path refresh (#181). The chunk wrapper may commit again afterward;
    # that second commit is a no-op when this session is already clean.
    session.commit()
    if not is_full_sync:
        logger.info(
            "Scoped materialization: committed core DB state before delayed path refresh scheduling "
            "(releases locks earlier for event-scoped runs)",
            extra={"emoji_type": "info"},
        )

    _scoped_phase("before scheduling delayed final path refresh (async Timer or job)")

    # Path refresh for scoped mats and full sync (#181). Full sync no longer uses
    # phase/periodic section scans; delayed_final + overlap path batches cover creates.
    density_touched_tv = bool(changed_paths or delete_refresh_paths)
    has_episodes_refresh = bool(episode_ids) or density_touched_tv

    empty_trash_on_delete = bool(delete_refresh_paths or deferred_movie_folder_deletes)
    deferred_folders = sorted(set(deferred_movie_folder_deletes))

    def _trigger_delayed_final_refresh():
        refresh_stats = refresh_all_path_batches_with_section_fallback(
            [
                (changed_paths, "Created"),
                (delete_refresh_paths, "Deleted"),
            ],
            has_movies=bool(movie_ids),
            has_episodes=has_episodes_refresh,
            enable_section_fallback=False,
            fallback_wait_seconds=0,
            include_plex=True,
            empty_trash_on_delete=empty_trash_on_delete,
        )
        folders_removed = finalize_deferred_movie_folder_deletes(deferred_folders)
        logger.info(
            f"Completed delayed final media server refresh: refreshed={refresh_stats.get('refreshed', 0)} "
            f"failed={refresh_stats.get('failed', 0)} "
            f"trash_emptied={refresh_stats.get('trash_emptied', 0)} "
            f"deferred_folders_removed={folders_removed}",
            extra={"emoji_type": "success"},
        )

    if changed_paths or delete_refresh_paths or deferred_folders:
        _schedule_media_refresh(
            _trigger_delayed_final_refresh,
            delay_seconds=2.0,
            kind=KIND_DELAYED_FINAL,
            payload={
                "has_movies": bool(movie_ids),
                "has_episodes": has_episodes_refresh,
                "include_plex": True,
                "created_paths": sorted(set(changed_paths)),
                "delete_paths": sorted(set(delete_refresh_paths)),
                "deferred_folder_deletes": deferred_folders,
                "empty_trash": empty_trash_on_delete,
            },
            log_message="Media server refreshes were scheduled to run asynchronously in 2 seconds.",
        )

    _scoped_phase("materialization core returning (next step is session.commit in caller)")
    return stats


def _apply_materialization_lock_timeout(session) -> None:
    """Bound row-lock waits for the whole mat transaction (not only commit)."""
    try:
        timeout_s = int(getattr(settings, "MATERIALIZATION_COMMIT_LOCK_TIMEOUT_SECONDS", 15) or 15)
        if timeout_s > 0:
            session.execute(text(f"SET LOCAL lock_timeout = '{int(timeout_s)}s'"))
    except Exception:
        pass


def _resolve_scoped_density_series_ids(episode_ids: list[int] | None) -> list[int]:
    """Series ids for one post-chunk density pass (touched episodes + leftover stubs)."""
    from services.source_of_truth.season_density_materializer import (
        series_ids_with_season_density_stubs,
    )
    from services.source_of_truth.series_density_materializer import (
        series_ids_for_episode_ids,
        series_ids_with_density_stubs,
    )
    from services.source_of_truth.tv_density import tv_placeholder_density

    density = tv_placeholder_density()
    if density not in ("series", "season", "episode"):
        return []
    scope = [int(eid) for eid in (episode_ids or []) if eid is not None]
    sess = get_session()
    try:
        density_series_ids = series_ids_for_episode_ids(sess, scope) if scope else []
        leftover: set[int] = set()
        if density != "series":
            leftover |= set(series_ids_with_density_stubs(sess))
        if density != "season":
            leftover |= set(series_ids_with_season_density_stubs(sess))
        if leftover:
            density_series_ids = sorted(set(density_series_ids) | leftover)
        return [int(sid) for sid in density_series_ids if sid is not None]
    finally:
        try:
            sess.close()
        except Exception:
            pass


def _enqueue_art_for_density_stub_series(series_ids: list[int]) -> int:
    """Enqueue art for active series/season density stubs (no determination HTTP)."""
    from services.placeholder_overlay_recipe import enqueue_placeholder_overlays_for_ids
    from services.source_of_truth.placeholder_art_reconciler import (
        note_active_full_sync_art_enqueue,
        payload_extras_for_active_full_sync_art,
    )
    from services.source_of_truth.tv_density import (
        PLACEHOLDER_KIND_SEASON_STUB,
        PLACEHOLDER_KIND_SERIES_STUB,
    )

    ids = sorted({int(sid) for sid in (series_ids or []) if sid is not None})
    if not ids:
        return 0
    sess = get_session()
    try:
        pids = [
            int(r[0])
            for r in sess.query(Placeholder.id)
            .filter(
                Placeholder.series_id.in_(ids),
                Placeholder.has_placeholder == True,  # noqa: E712
                Placeholder.placeholder_kind.in_(
                    [PLACEHOLDER_KIND_SERIES_STUB, PLACEHOLDER_KIND_SEASON_STUB]
                ),
            )
            .all()
        ]
        pids = list(dict.fromkeys(pids))
        if not pids:
            return 0
        extras = payload_extras_for_active_full_sync_art(source="full_sync_density_art")
        out = enqueue_placeholder_overlays_for_ids(
            pids,
            session=sess,
            skip_determination=True,
            payload_extras=extras,
            source="full_sync_density_art",
        )
        note_active_full_sync_art_enqueue(out if isinstance(out, dict) else None, extras=extras)
        try:
            sess.commit()
        except Exception:
            try:
                sess.rollback()
            except Exception:
                pass
        return len(pids)
    finally:
        try:
            sess.close()
        except Exception:
            pass


def _run_event_scoped_tv_density_short_sessions(
    series_ids: list[int],
    *,
    activity_reason: str,
    stall_state: dict[str, Any] | None = None,
    ensure_art: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run series+season density per series in its own short commit.

    Keeps ``library_catalog_version`` / ``series`` bumps from spanning FS/art.
    Default ``ensure_art=False`` so poster work is enqueued after density commits.
    """
    from services.series_episode_stats_hooks import refresh_series_stats_after_bulk
    from services.source_of_truth.season_density_materializer import run_season_density_for_series_ids
    from services.source_of_truth.series_density_materializer import run_series_density_for_series_ids

    ids = sorted({int(sid) for sid in (series_ids or []) if sid is not None})
    series_stats: dict[str, Any] = {
        "series_considered": len(ids),
        "created": 0,
        "retired": 0,
        "skipped": 0,
        "errors": 0,
        "created_paths": [],
        "deleted_paths": [],
    }
    season_stats: dict[str, Any] = {
        "series_considered": len(ids),
        "seasons_considered": 0,
        "created": 0,
        "retired": 0,
        "skipped": 0,
        "errors": 0,
        "created_paths": [],
        "deleted_paths": [],
    }
    if not ids:
        return series_stats, season_stats

    def _merge_paths(into: dict[str, Any], part: dict[str, Any], key: str) -> None:
        for path in list(part.get(key) or []):
            if path:
                into.setdefault(key, []).append(str(path))

    for sid in ids:
        if isinstance(stall_state, dict):
            stall_state["phase"] = f"tv_density_series_{sid}"
            stall_state["series_id"] = int(sid)
        sess = get_session()
        try:
            _apply_materialization_lock_timeout(sess)
            one_series = run_series_density_for_series_ids(
                sess,
                [sid],
                activity_reason=activity_reason,
                ensure_art=ensure_art,
            )
            series_stats["created"] += int(one_series.get("created") or 0)
            series_stats["retired"] += int(one_series.get("retired") or 0)
            series_stats["skipped"] += int(one_series.get("skipped") or 0)
            series_stats["errors"] += int(one_series.get("errors") or 0)
            _merge_paths(series_stats, one_series, "created_paths")
            _merge_paths(series_stats, one_series, "deleted_paths")
            try:
                refresh_series_stats_after_bulk(sess, series_ids={int(sid)})
            except Exception as stats_exc:
                logger.debug(
                    f"Event-scoped series density stats refresh skipped series_id={sid}: {stats_exc}",
                    extra={"emoji_type": "debug"},
                )
            # Release checkout before season density FS/art work.
            sess.commit()
            try:
                sess.close()
            except Exception:
                pass
            sess = get_session()

            if isinstance(stall_state, dict):
                stall_state["phase"] = f"tv_density_season_{sid}"
            _apply_materialization_lock_timeout(sess)
            one_season = run_season_density_for_series_ids(
                sess,
                [sid],
                activity_reason=activity_reason,
                ensure_art=ensure_art,
            )
            season_stats["seasons_considered"] += int(one_season.get("seasons_considered") or 0)
            season_stats["created"] += int(one_season.get("created") or 0)
            season_stats["retired"] += int(one_season.get("retired") or 0)
            season_stats["skipped"] += int(one_season.get("skipped") or 0)
            season_stats["errors"] += int(one_season.get("errors") or 0)
            _merge_paths(season_stats, one_season, "created_paths")
            _merge_paths(season_stats, one_season, "deleted_paths")
            try:
                refresh_series_stats_after_bulk(sess, series_ids={int(sid)})
            except Exception as stats_exc:
                logger.debug(
                    f"Event-scoped season density stats refresh skipped series_id={sid}: {stats_exc}",
                    extra={"emoji_type": "debug"},
                )
            sess.commit()
        except Exception as exc:
            try:
                sess.rollback()
            except Exception:
                pass
            series_stats["errors"] += 1
            season_stats["errors"] += 1
            logger.error(
                f"Event-scoped TV density short session failed series_id={sid}: {exc}",
                extra={"emoji_type": "error"},
            )
        finally:
            try:
                sess.close()
            except Exception:
                pass

    if isinstance(stall_state, dict):
        stall_state["phase"] = "tv_density_short_sessions_done"
        stall_state["series_id"] = None
    return series_stats, season_stats


def _run_full_sync_density_batches(
    *,
    activity_reason: str = "full_sync_density",
    on_progress=None,
    progress_base: int = 0,
) -> dict[str, Any]:
    """Run TV density in short commit batches; defer TMDB poster language to jobs."""
    from services.poster_language import defer_tmdb_poster_resolve
    from services.source_of_truth.season_density_materializer import run_season_density_for_series_ids
    from services.source_of_truth.series_density_materializer import (
        all_active_series_ids,
        run_series_density_for_series_ids,
    )
    from services.source_of_truth.tv_density import tv_placeholder_density

    density = tv_placeholder_density()
    if density not in ("series", "season", "episode"):
        return {"skipped": True, "reason": "density_off"}

    probe = get_session()
    try:
        series_ids = all_active_series_ids(probe)
    finally:
        try:
            probe.close()
        except Exception:
            pass

    chunk_size = materialization_commit_chunk_size()
    total = len(series_ids)
    merged: dict[str, Any] = {
        "series_considered": total,
        "created": 0,
        "retired": 0,
        "skipped": 0,
        "errors": 0,
        "seasons_considered": 0,
        "chunks": 0,
    }
    if not series_ids:
        return merged

    def _emit(done_series: int) -> None:
        if not callable(on_progress):
            return
        overall_done = int(progress_base) + int(done_series)
        overall_total = max(int(progress_base) + int(total), 1)
        try:
            on_progress(overall_done, overall_total, merged)
        except TypeError:
            try:
                on_progress(overall_done, overall_total)
            except Exception:
                pass
        except Exception:
            pass

    started = time.monotonic()
    done = 0
    logger.info(
        f"Full sync TV density starting: series={total} commit_chunk_size={chunk_size} "
        f"density={density} (TMDB poster language deferred to background jobs)",
        extra={"emoji_type": "info"},
    )
    _emit(0)
    from services.task_run_cancel import ensure_active_task_run_not_cancelled

    with defer_tmdb_poster_resolve():
        for offset in range(0, total, chunk_size):
            ensure_active_task_run_not_cancelled()
            chunk = series_ids[offset : offset + chunk_size]
            merged["chunks"] += 1
            logger.debug(
                f"Full sync TV density chunk {merged['chunks']}: "
                f"series={len(chunk)} offset={offset}",
                extra={"emoji_type": "debug"},
            )
            session = get_session()
            try:
                _apply_materialization_lock_timeout(session)
                series_stats = run_series_density_for_series_ids(
                    session,
                    chunk,
                    activity_reason=activity_reason,
                    ensure_art=False,
                )
                season_stats = run_season_density_for_series_ids(
                    session,
                    chunk,
                    activity_reason=activity_reason,
                    ensure_art=False,
                )
                session.commit()
            except Exception:
                try:
                    session.rollback()
                except Exception:
                    pass
                raise
            finally:
                try:
                    session.close()
                except Exception:
                    pass

            done += len(chunk)
            merged["created"] += int(series_stats.get("created") or 0) + int(
                season_stats.get("created") or 0
            )
            merged["retired"] += int(series_stats.get("retired") or 0) + int(
                season_stats.get("retired") or 0
            )
            merged["skipped"] += int(series_stats.get("skipped") or 0) + int(
                season_stats.get("skipped") or 0
            )
            merged["errors"] += int(series_stats.get("errors") or 0) + int(
                season_stats.get("errors") or 0
            )
            merged["seasons_considered"] += int(season_stats.get("seasons_considered") or 0)
            chunk_created = [
                str(p).strip()
                for p in list(series_stats.get("created_paths") or [])
                + list(season_stats.get("created_paths") or [])
                if str(p).strip()
            ]
            chunk_deleted = [
                str(p).strip()
                for p in list(series_stats.get("deleted_paths") or [])
                + list(season_stats.get("deleted_paths") or [])
                if str(p).strip()
            ]
            if chunk_created or chunk_deleted:
                schedule_scoped_placeholder_media_refresh(
                    created_paths=chunk_created,
                    delete_paths=chunk_deleted,
                    has_movies=False,
                    has_episodes=True,
                    delay_seconds=2.0,
                )
            elapsed = max(0.001, time.monotonic() - started)
            logger.info(
                f"Full sync TV density: {done}/{total} series done · "
                f"created={merged['created']} retired={merged['retired']} "
                f"errors={merged['errors']} · elapsed_s={elapsed:.1f} · "
                f"rows_per_s={done / elapsed:.2f}",
                extra={"emoji_type": "processing"},
            )
            _emit(done)

    try:
        art_n = _enqueue_art_for_density_stub_series(series_ids)
        merged["density_art_enqueued"] = art_n
        if art_n:
            logger.info(
                f"Full sync density art enqueued placeholders={art_n}",
                extra={"emoji_type": "info"},
            )
    except Exception as art_exc:
        logger.warning(
            f"Full sync density art enqueue failed: {art_exc}",
            extra={"emoji_type": "warning"},
        )
        merged["density_art_enqueued"] = 0

    try:
        from services.source_of_truth.poster_language_job import enqueue_poster_language_resolve_stale

        poster_out = enqueue_poster_language_resolve_stale(source="full_sync_materialization")
        merged["poster_language_resolve"] = poster_out
        logger.info(
            f"Full sync poster language resolve enqueued after density: {poster_out}",
            extra={"emoji_type": "info"},
        )
    except Exception as poster_exc:
        logger.warning(
            f"Full sync poster language enqueue failed: {poster_exc}",
            extra={"emoji_type": "warning"},
        )
        merged["poster_language_resolve"] = {"ok": False, "reason": str(poster_exc)}

    return merged


def _maybe_schedule_full_sync_section_fallback(
    *,
    has_movies: bool,
    has_episodes: bool,
    created: int,
    deleted: int,
) -> dict[str, Any]:
    """Optional one end-of-full-sync section scan when path refresh may miss items (#181)."""
    if not bool(getattr(settings, "MEDIA_REFRESH_SECTION_FALLBACK_ENABLED", False)):
        return {"scheduled": False, "reason": "fallback_disabled"}
    if not has_movies and not has_episodes:
        return {"scheduled": False, "reason": "no_media"}
    if int(created or 0) <= 0 and int(deleted or 0) <= 0:
        return {"scheduled": False, "reason": "no_changes"}

    def _end_section_refresh() -> None:
        refresh_stats = refresh_selected_sections(
            has_movies=bool(has_movies),
            has_episodes=bool(has_episodes),
            include_plex=True,
            include_jellyfin=True,
            include_emby=True,
            bypass_suppression=True,
        )
        logger.info(
            "Full sync optional section fallback refresh completed: "
            f"refreshed={refresh_stats.get('refreshed', 0)} failed={refresh_stats.get('failed', 0)}",
            extra={"emoji_type": "success"},
        )

    # Reuse bulk_initial handler shape (section refresh for selected media types).
    _schedule_media_refresh(
        _end_section_refresh,
        delay_seconds=5.0,
        kind=KIND_BULK_INITIAL,
        payload={
            "has_movies": bool(has_movies),
            "has_episodes": bool(has_episodes),
            "include_plex": True,
            "include_jellyfin": True,
            "include_emby": True,
            "bypass_suppression": True,
        },
        log_message=(
            "Full sync scheduled optional end section fallback refresh in 5 seconds "
            f"(movies={bool(has_movies)} episodes={bool(has_episodes)})."
        ),
        coalesce=True,
    )
    return {
        "scheduled": True,
        "has_movies": bool(has_movies),
        "has_episodes": bool(has_episodes),
    }


def run_materialization_pass(*, on_progress=None) -> dict[str, Any]:
    """Apply file/DB side effects for needs/obsolete determinations.

    Creates placeholder files in commit chunks (same size as scoped mats) so
    interactive jobs can acquire row locks between bites. TV density runs in
    separate series-id commit batches with TMDB poster language deferred to jobs.
    Bulk sync still skips continuous scan churn from placeholder fanout.

    ``on_progress(done, total, stats=None)`` is optional; called at start and after
    each entity / density chunk so Activity can show live counts.
    """
    session = get_session()
    try:
        movie_ids = [
            r[0]
            for r in session.query(Movie.id)
            .filter(Movie.determination.in_([DETERMINATION_NEEDS, DETERMINATION_OBSOLETE]))
            .all()
        ]
        episode_ids = [
            r[0]
            for r in session.query(Episode.id)
            .filter(Episode.determination.in_([DETERMINATION_NEEDS, DETERMINATION_OBSOLETE]))
            .all()
        ]
    finally:
        try:
            session.close()
        except Exception:
            pass

    entity_total = len(movie_ids) + len(episode_ids)
    chunk_size = materialization_commit_chunk_size()
    logger.info(
        f"Materialization pass: {len(movie_ids)} movies + {len(episode_ids)} episodes = {entity_total} total "
        f"(commit_chunk_size={chunk_size})",
        extra={"emoji_type": "info"},
    )

    def _emit(done: int, total: int, stats: dict[str, Any] | None = None) -> None:
        if not callable(on_progress):
            return
        try:
            on_progress(int(done), int(total), stats)
        except TypeError:
            # Older callers that only accept (done, total).
            try:
                on_progress(int(done), int(total))
            except Exception:
                pass
        except Exception:
            pass

    try:
        from services.poster_language import defer_tmdb_poster_resolve

        started = time.monotonic()
        remaining_movies = list(movie_ids)
        remaining_episodes = list(episode_ids)
        merged: dict[str, Any] = {}
        chunk_index = 0
        done_ids = 0
        _emit(0, max(entity_total, 1), merged)
        try:
            from services.task_run_cancel import (
                TaskRunCancelled,
                ensure_active_task_run_not_cancelled,
            )

            with defer_tmdb_poster_resolve():
                while remaining_movies or remaining_episodes:
                    ensure_active_task_run_not_cancelled()
                    chunk_movies: list[int] = []
                    chunk_episodes: list[int] = []
                    while remaining_movies and (len(chunk_movies) + len(chunk_episodes)) < chunk_size:
                        chunk_movies.append(remaining_movies.pop(0))
                    while remaining_episodes and (len(chunk_movies) + len(chunk_episodes)) < chunk_size:
                        chunk_episodes.append(remaining_episodes.pop(0))
                    chunk_index += 1
                    logger.debug(
                        f"Full sync materialization chunk {chunk_index}: "
                        f"movies={len(chunk_movies)} episodes={len(chunk_episodes)}",
                        extra={"emoji_type": "debug"},
                    )
                    progress_base = done_ids

                    def _on_chunk_items(done_in_chunk: int, chunk_stats: dict[str, Any]) -> None:
                        preview = dict(merged)
                        _merge_materialization_stats(preview, chunk_stats)
                        _emit(progress_base + int(done_in_chunk or 0), max(entity_total, 1), preview)

                    part = _run_materialization_entity_chunk(
                        movie_ids=chunk_movies,
                        episode_ids=chunk_episodes,
                        observation_source="full_sync_materialization",
                        subject_part="",
                        density_scope_episode_ids=[],
                        skip_density=True,
                        on_item_progress=_on_chunk_items,
                    )
                    _merge_materialization_stats(merged, part)
                    done_ids += len(chunk_movies) + len(chunk_episodes)
                    elapsed = max(0.001, time.monotonic() - started)
                    logger.info(
                        f"Full sync materialization: {done_ids}/{entity_total} entities done · "
                        f"chunk={chunk_index} · elapsed_s={elapsed:.1f} · "
                        f"rows_per_s={done_ids / elapsed:.2f}",
                        extra={"emoji_type": "processing"},
                    )
                    _emit(done_ids, max(entity_total, 1), merged)

            density_stats = _run_full_sync_density_batches(
                on_progress=on_progress,
                progress_base=done_ids,
            )
            merged["tv_density"] = density_stats
            density_series = int(density_stats.get("series_considered") or 0)
            created_total = (
                int(merged.get("created") or 0)
                + int(density_stats.get("created") or 0)
            )
            deleted_total = (
                int(merged.get("deleted") or 0)
                + int(density_stats.get("retired") or 0)
            )
            merged["section_fallback"] = _maybe_schedule_full_sync_section_fallback(
                has_movies=bool(movie_ids) or int(merged.get("created") or 0) > 0 or int(merged.get("deleted") or 0) > 0,
                has_episodes=bool(episode_ids) or int(density_stats.get("created") or 0) > 0 or int(density_stats.get("retired") or 0) > 0,
                created=created_total,
                deleted=deleted_total,
            )
            final_total = max(entity_total + density_series, done_ids, 1)
            _emit(final_total, final_total, merged)
            logger.info(f"Materialization phase complete: {merged}", extra={"emoji_type": "success"})
            return merged
        except TaskRunCancelled as cancel_exc:
            _emit(done_ids, max(entity_total, 1), merged)
            raise TaskRunCancelled(
                str(cancel_exc) or "materialization cancelled",
                partial={"materialization": dict(merged), "done": done_ids, "total": entity_total},
            ) from cancel_exc
    except Exception as e:
        from services.task_run_cancel import TaskRunCancelled

        if isinstance(e, TaskRunCancelled):
            raise
        logger.error(f"Materialization phase failed: {e}", extra={"emoji_type": "error"})
        raise


def _run_materialization_entity_chunk(
    *,
    movie_ids: list[int],
    episode_ids: list[int],
    observation_source: str,
    subject_part: str,
    density_scope_episode_ids: list[int] | None,
    skip_density: bool = False,
    on_item_progress=None,
    stall_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Materialize one id chunk in its own session/transaction (short lock window)."""
    session = get_session()
    try:
        _apply_materialization_lock_timeout(session)
        stats = run_materialization_for_entities_in_session(
            session,
            movie_ids=movie_ids,
            episode_ids=episode_ids,
            observation_source=observation_source,
            density_scope_episode_ids=density_scope_episode_ids,
            skip_density=skip_density,
            on_item_progress=on_item_progress,
            stall_state=stall_state,
        )
        if movie_ids or episode_ids:
            logger.debug(
                f"Scoped materialization persisting{subject_part}: observation_source={observation_source} "
                f"chunk_movies={len(movie_ids)} chunk_episodes={len(episode_ids)}",
                extra={"emoji_type": "debug"},
            )
        # Early commit inside materialization already released locks; only commit again
        # when this session still has pending state.
        if session.new or session.dirty or session.deleted:
            v_hb = start_verbose_stall_heartbeat(
                f"scoped_materialization.session.commit source={observation_source}",
            )
            try:
                session.commit()
            finally:
                v_hb.set()
        return stats if isinstance(stats, dict) else {}
    except Exception:
        try:
            session.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            session.close()
        except Exception:
            pass


def run_materialization_for_entities(
    movie_ids: list[int] | None = None,
    episode_ids: list[int] | None = None,
    observation_source: str = "event_materialization",
    log_subject: str | None = None,
    *,
    purge_catalog_tombstones: bool = True,
    skip_density: bool = False,
    on_progress=None,
) -> dict[str, Any]:
    """Run materialization only for targeted entities.

    This is used by webhook/event workflows so only affected content is
    materialized, refreshed, and observed.

    Large id sets are processed in commit chunks (``MATERIALIZATION_COMMIT_CHUNK_SIZE``)
    so one lite sync cannot hold row locks across the whole library.

    Preferred poster language (TMDB ``localized_poster``) is deferred for the whole
    scoped run so art ensure cannot open a second session to UPDATE series while this
    task still holds those rows idle-in-transaction (#170). Callers such as lite sync
    enqueue ``poster_language_resolve`` after materialization.

    When ``purge_catalog_tombstones`` is False, soft-deleted catalog rows are
    left in place after placeholder teardown so callers can still write
    activity history (or other FK-bound rows) before hard-purge.

    ``skip_density``: omit the trailing season/series density pass (callers that
    coalesce density separately, e.g. import-grace pack finalize (#199)).

    ``on_progress(done, total, stats=None)`` is optional for live Activity updates.
    """
    from services.poster_language import defer_tmdb_poster_resolve

    movie_ids = [int(mid) for mid in (movie_ids or []) if mid is not None]
    episode_ids = [int(eid) for eid in (episode_ids or []) if eid is not None]
    subject = str(log_subject or "").strip()
    subject_part = f" · {subject}" if subject else ""
    chunk_size = materialization_commit_chunk_size()
    total_ids = len(movie_ids) + len(episode_ids)

    def _emit(done: int, stats: dict[str, Any] | None = None) -> None:
        if not callable(on_progress):
            return
        try:
            on_progress(int(done), max(int(total_ids), 1), stats)
        except TypeError:
            try:
                on_progress(int(done), max(int(total_ids), 1))
            except Exception:
                pass
        except Exception:
            pass

    stop_scoped_hb = threading.Event()
    scoped_started = time.monotonic()
    stall_state: dict[str, Any] = {
        "phase": "starting",
        "series_id": None,
        "movie_ids": list(movie_ids[:8]),
        "episode_ids": list(episode_ids[:8]),
    }
    _scoped_hb_interval = max(
        3.0, float(getattr(settings, "STALL_HEARTBEAT_INTERVAL_SEC", 10.0) or 10.0)
    )

    def _scoped_materialization_stall_heartbeat():
        while not stop_scoped_hb.wait(_scoped_hb_interval):
            phase = str(stall_state.get("phase") or "?")
            sid = stall_state.get("series_id")
            sid_part = f" series_id={sid}" if sid is not None else ""
            ep_ids = stall_state.get("episode_ids") or []
            mv_ids = stall_state.get("movie_ids") or []
            id_part = ""
            if ep_ids:
                id_part += f" episode_ids={list(ep_ids)[:5]}"
            if mv_ids:
                id_part += f" movie_ids={list(mv_ids)[:5]}"
            logger.verbose(
                f"Scoped materialization still running: observation_source={observation_source} "
                f"movies={len(movie_ids)} episodes={len(episode_ids)} "
                f"last_phase={phase}{sid_part}{id_part} "
                f"elapsed_s={time.monotonic() - scoped_started:.1f} "
                f"(long stall often means PostgreSQL lock wait, density FS/art, or a large chunk still running)",
                extra={"emoji_type": "processing"},
            )

    _scoped_t = None
    if movie_ids or episode_ids:
        logger.info(
            f"Scoped materialization starting{subject_part}: observation_source={observation_source} "
            f"movies={len(movie_ids)} episodes={len(episode_ids)} commit_chunk_size={chunk_size}"
            f"{f' episode_ids={episode_ids[:5]}' if episode_ids else ''}"
            f"{f' movie_ids={movie_ids[:5]}' if movie_ids else ''}",
            extra={"emoji_type": "info"},
        )
        _scoped_t = threading.Thread(
            target=_scoped_materialization_stall_heartbeat,
            name=f"scoped-mat-hb-{observation_source}",
            daemon=True,
        )
        _scoped_t.start()

    try:
        # Build chunks: movies first, then episodes. Density runs once after all
        # chunks (not per chunk) in per-series short sessions (#181: avoids
        # path-refreshing unchanged season stubs on every commit chunk).
        remaining_movies = list(movie_ids)
        remaining_episodes = list(episode_ids)
        merged: dict[str, Any] = {}
        chunk_index = 0
        done_ids = 0
        scoped_chunk_started = time.monotonic()
        _emit(0, merged)
        # Defer TMDB localized_poster so ensure_*_art cannot UPDATE series on a
        # second connection while this task's mat session still holds those rows (#170).
        with defer_tmdb_poster_resolve():
            while remaining_movies or remaining_episodes:
                chunk_movies: list[int] = []
                chunk_episodes: list[int] = []
                while remaining_movies and (len(chunk_movies) + len(chunk_episodes)) < chunk_size:
                    chunk_movies.append(remaining_movies.pop(0))
                while remaining_episodes and (len(chunk_movies) + len(chunk_episodes)) < chunk_size:
                    chunk_episodes.append(remaining_episodes.pop(0))
                chunk_index += 1
                stall_state["phase"] = f"chunk_{chunk_index}"
                logger.debug(
                    f"Scoped materialization chunk {chunk_index}{subject_part}: "
                    f"movies={len(chunk_movies)} episodes={len(chunk_episodes)} "
                    f"remaining={len(remaining_movies) + len(remaining_episodes)}",
                    extra={"emoji_type": "debug"},
                )
                progress_base = done_ids

                def _on_scoped_chunk_items(done_in_chunk: int, chunk_stats: dict[str, Any]) -> None:
                    preview = dict(merged)
                    _merge_materialization_stats(preview, chunk_stats)
                    _emit(progress_base + int(done_in_chunk or 0), preview)

                part = _run_materialization_entity_chunk(
                    movie_ids=chunk_movies,
                    episode_ids=chunk_episodes,
                    observation_source=observation_source,
                    subject_part=subject_part,
                    density_scope_episode_ids=[],
                    skip_density=True,
                    on_item_progress=_on_scoped_chunk_items,
                    stall_state=stall_state,
                )
                _merge_materialization_stats(merged, part)
                done_ids += len(chunk_movies) + len(chunk_episodes)
                _emit(done_ids, merged)
                if total_ids > chunk_size:
                    elapsed = max(0.001, time.monotonic() - scoped_chunk_started)
                    logger.info(
                        f"Scoped materialization{subject_part}: {done_ids}/{total_ids} done · "
                        f"chunk={chunk_index} · elapsed_s={elapsed:.1f} · "
                        f"rows_per_s={done_ids / elapsed:.2f}",
                        extra={"emoji_type": "processing"},
                    )

            # One density pass for the whole request (touched series + leftover stubs).
            if skip_density:
                stall_state["phase"] = "tv_density_skipped"
                merged["density_skipped"] = True
            else:
                density_series_ids = _resolve_scoped_density_series_ids(episode_ids)
                if density_series_ids:
                    stall_state["phase"] = "tv_density_short_sessions"
                    activity_reason = _activity_reason_from_observation_source(observation_source)
                    series_stats, season_stats = _run_event_scoped_tv_density_short_sessions(
                        density_series_ids,
                        activity_reason=activity_reason or "series_density",
                        stall_state=stall_state,
                        ensure_art=False,
                    )
                    merged["series_density"] = series_stats
                    merged["season_density"] = season_stats
                    logger.info(
                        f"Scoped TV density{subject_part}: series={len(density_series_ids)} "
                        f"series_created={series_stats.get('created', 0)} "
                        f"season_created={season_stats.get('created', 0)} "
                        f"errors={int(series_stats.get('errors') or 0) + int(season_stats.get('errors') or 0)}",
                        extra={"emoji_type": "info"},
                    )
                    # Mirror full-sync density: path-refresh only newly created/deleted stubs (#181).
                    density_created = [
                        str(p).strip()
                        for p in list(series_stats.get("created_paths") or [])
                        + list(season_stats.get("created_paths") or [])
                        if str(p or "").strip()
                    ]
                    density_deleted = [
                        str(p).strip()
                        for p in list(series_stats.get("deleted_paths") or [])
                        + list(season_stats.get("deleted_paths") or [])
                        if str(p or "").strip()
                    ]
                    if density_created or density_deleted:
                        try:
                            schedule_scoped_placeholder_media_refresh(
                                created_paths=density_created,
                                delete_paths=density_deleted,
                                has_movies=False,
                                has_episodes=True,
                            )
                        except Exception as refresh_exc:
                            logger.warning(
                                f"Scoped density media refresh skipped{subject_part}: {refresh_exc}",
                                extra={"emoji_type": "warning"},
                            )
                    try:
                        art_n = _enqueue_art_for_density_stub_series(density_series_ids)
                        if art_n:
                            merged["density_art_enqueued"] = art_n
                    except Exception as art_exc:
                        logger.warning(
                            f"Scoped density art enqueue skipped{subject_part}: {art_exc}",
                            extra={"emoji_type": "warning"},
                        )
            stall_state["phase"] = "complete"

        logger.info(
            f"Scoped materialization complete{subject_part}: {merged}",
            extra={"emoji_type": "success"},
        )
        if purge_catalog_tombstones:
            try:
                from services.source_of_truth.catalog_tombstone_purge import purge_cleaned_deleted_catalog

                purge_stats = purge_cleaned_deleted_catalog(
                    movie_ids=movie_ids,
                    episode_ids=episode_ids,
                )
                if isinstance(purge_stats, dict):
                    merged["catalog_tombstone_purge"] = purge_stats
            except Exception as purge_exc:
                logger.debug(
                    f"Scoped catalog tombstone purge skipped{subject_part}: {purge_exc}",
                    extra={"emoji_type": "debug"},
                )
        return merged
    except Exception as e:
        logger.error(
            f"Scoped materialization failed{subject_part}: {e}",
            extra={"emoji_type": "error"},
        )
        raise
    finally:
        stop_scoped_hb.set()


def run_materialization_for_entities_in_session(
    session,
    movie_ids: list[int] | None = None,
    episode_ids: list[int] | None = None,
    observation_source: str = "event_materialization",
    density_scope_episode_ids: list[int] | None = None,
    *,
    skip_density: bool = False,
    on_item_progress=None,
    stall_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    movie_ids = [int(mid) for mid in (movie_ids or []) if mid is not None]
    episode_ids = [int(eid) for eid in (episode_ids or []) if eid is not None]
    density_ids = (
        [int(eid) for eid in density_scope_episode_ids if eid is not None]
        if density_scope_episode_ids is not None
        else list(episode_ids)
    )

    actionable_movie_ids = [
        r[0]
        for r in session.query(Movie.id)
        .filter(Movie.id.in_(movie_ids), Movie.determination.in_([DETERMINATION_NEEDS, DETERMINATION_OBSOLETE]))
        .all()
    ] if movie_ids else []

    actionable_episode_ids = [
        r[0]
        for r in session.query(Episode.id)
        .filter(Episode.id.in_(episode_ids), Episode.determination.in_([DETERMINATION_NEEDS, DETERMINATION_OBSOLETE]))
        .all()
    ] if episode_ids else []

    return _run_materialization_for_ids(
        session,
        movie_ids=actionable_movie_ids,
        episode_ids=actionable_episode_ids,
        observation_source=observation_source,
        density_scope_episode_ids=density_ids,
        skip_density=skip_density,
        on_item_progress=on_item_progress,
        stall_state=stall_state,
    )
