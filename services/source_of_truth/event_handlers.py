from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_
from sqlalchemy import func

from core.config import settings
from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import Episode, Season, Series, Movie, Placeholder
from services.placeholders import episode_placeholder_path, movie_placeholder_path
from services.placeholder_activity_log import append_placeholder_activity_status
from services.source_of_truth.arr_api import (
    fetch_radarr_movie,
    fetch_sonarr_episodes,
    fetch_sonarr_series_item,
)
from services.source_of_truth.arr_share_guard import expand_determination_entity_ids
from services.source_of_truth.determiner import run_determination_for_entities
from services.source_of_truth.entity_materialization_job import (
    enqueue_entity_materialization_job,
)
from services.source_of_truth.materializer import (
    _mark_placeholder_rows_deleted,
)
from services.source_of_truth.import_grace import (
    interrupt_import_grace_keep_placeholder,
    schedule_episode_import_grace,
    schedule_movie_import_grace,
)
from services.source_of_truth.media_refresh_handler import schedule_arr_real_library_refresh
from services.source_of_truth.sync_runner import (
    _apply_season_remote_posters,
    _episode_detail_fetches_enabled,
    _episode_fields,
    _fill_missing_series_art,
    _movie_fields,
    _resolve_episode_file_payload,
    _resolve_episode_sync_payload,
    _series_fields,
    _upsert_episode,
    _upsert_movie,
    _upsert_season,
    _upsert_series,
)


def _sync_linked_placeholder_presence(
    session,
    *,
    movie_id: int | None = None,
    episode_id: int | None = None,
    exists_on_disk: bool,
    expected_path: str | None,
) -> int:
    """Mirror entity-level placeholder presence onto linked Placeholder rows."""
    if movie_id is None and episode_id is None:
        return 0
    query = session.query(Placeholder)
    if movie_id is not None:
        query = query.filter(Placeholder.movie_id == int(movie_id))
    if episode_id is not None:
        query = query.filter(Placeholder.episode_id == int(episode_id))
    rows = query.all()
    normalized_path = str(expected_path or "").strip()
    changed = 0
    for row in rows:
        row_changed = False
        if bool(getattr(row, "has_placeholder", False)) != bool(exists_on_disk):
            row.has_placeholder = bool(exists_on_disk)
            row_changed = True
        if exists_on_disk and normalized_path and str(getattr(row, "path", "") or "").strip() != normalized_path:
            row.path = normalized_path
            row_changed = True
        if exists_on_disk and hasattr(row, "lifecycle_status") and str(getattr(row, "lifecycle_status", "") or "").upper() == "MISSING":
            row.lifecycle_status = None
            row_changed = True
        if row_changed:
            row.last_observed_at = func.now()
            row.updated_at = func.now()
            session.add(row)
            changed += 1
    return changed


def _resolve_arr_context(content_type: str, instance: str | None = None) -> dict[str, Any]:
    """Resolve ARR instance routing context for webhook event handlers.

    Selection rules:
    - explicit `instance` key wins when provided
    - otherwise route to the first ranked instance for the content type
    """
    arr_type = "radarr" if content_type == "movie" else "sonarr"
    normalized_instance_key = str(instance or "").strip().lower()

    if normalized_instance_key:
        selected = settings.resolve_arr_instance(arr_type, instance_key=normalized_instance_key)
        if not selected:
            raise ValueError(f"unknown_arr_instance:{arr_type}:{normalized_instance_key}")
    else:
        selected = settings.ranked_arr_instance(arr_type, 0)
        if not selected:
            raise ValueError(f"missing_arr_instance:{arr_type}")

    base_url = str(selected.get("url") or "").strip()
    api_key = str(selected.get("api_key") or "").strip()
    if not base_url or not api_key:
        raise ValueError(f"missing_arr_endpoint_credentials:{arr_type}")

    return {
        "arr_type": arr_type,
        "instance_key": str(selected.get("instance_key") or "").strip().lower(),
        "instance_id": str(selected.get("instance_id") or "").strip().lower(),
        "base_url": base_url,
        "api_key": api_key,
    }


def _enqueue_event_materialization(
    session,
    *,
    movie_ids: list[int] | None = None,
    episode_ids: list[int] | None = None,
    observation_source: str,
    run_determination_first: bool = True,
) -> dict[str, Any]:
    """Queue coalesced entity materialization off the webhook worker thread."""
    job = enqueue_entity_materialization_job(
        session,
        movie_ids=list(movie_ids or []),
        episode_ids=list(episode_ids or []),
        observation_source=observation_source,
        payload_extras={"run_determination_first": bool(run_determination_first)},
    )
    return {
        "queued": True,
        "job_id": int(getattr(job, "id", 0) or 0) or None,
        "observation_source": observation_source,
        "movie_ids": [int(x) for x in (movie_ids or []) if x is not None],
        "episode_ids": [int(x) for x in (episode_ids or []) if x is not None],
        "run_determination_first": bool(run_determination_first),
    }


def _resolve_instance_key(content_type: str, instance: str | None = None) -> str:
    ctx = _resolve_arr_context(content_type, instance=instance)
    return str(ctx.get("instance_key") or "").strip().lower()


def _extract_series_id(payload: dict[str, Any]) -> int | None:
    series = payload.get("series") if isinstance(payload.get("series"), dict) else {}
    val = (
        series.get("id")
        or payload.get("seriesId")
        or payload.get("series_id")
        or payload.get("id")
    )
    try:
        return int(val) if val is not None else None
    except Exception:
        return None


def _extract_movie_id(payload: dict[str, Any]) -> int | None:
    movie = payload.get("movie") if isinstance(payload.get("movie"), dict) else {}
    val = (
        movie.get("id")
        or payload.get("movieId")
        or payload.get("movie_id")
        or payload.get("id")
    )
    try:
        return int(val) if val is not None else None
    except Exception:
        return None


def _extract_episode_pairs(payload: dict[str, Any]) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    episodes = payload.get("episodes") if isinstance(payload.get("episodes"), list) else []
    for ep in episodes:
        if not isinstance(ep, dict):
            continue
        try:
            season_num = int(ep.get("seasonNumber") or 0)
            episode_num = int(ep.get("episodeNumber") or 0)
        except Exception:
            continue
        if season_num >= 0 and episode_num > 0:
            pairs.append((season_num, episode_num))
    return pairs


def process_series_add_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process one seriesadd event using full-sync compatible ingest/materialize logic."""
    stats: dict[str, Any] = {
        "series_upserted": 0,
        "seasons_upserted": 0,
        "episodes_upserted": 0,
        "episodes_touched": 0,
        "episode_still_detail_skipped": 0,
        "episode_still_detail_fetched": 0,
        "episode_file_detail_skipped": 0,
        "episode_file_detail_fetched": 0,
    }

    series_id = _extract_series_id(payload)
    if not series_id:
        raise ValueError("seriesadd_missing_series_id")

    ctx = _resolve_arr_context("series", instance=instance)
    resolved_instance_key = str(ctx["instance_key"])
    base_url, api_key = str(ctx["base_url"]), str(ctx["api_key"])
    if not base_url or not api_key:
        raise ValueError("seriesadd_missing_sonarr_config")

    series_entry = fetch_sonarr_series_item(series_id, base_url, api_key)
    if not isinstance(series_entry, dict):
        logger.warning(
            f"Series add ARR lookup failed for series_id={series_id}; falling back to webhook payload.",
            extra={'emoji_type': 'warning'},
        )
        series_entry = payload.get("series") if isinstance(payload.get("series"), dict) else None
    if not isinstance(series_entry, dict):
        raise ValueError("seriesadd_missing_series_payload")

    # Episode catalog + optional per-ep detail/art HTTP before opening a DB session.
    episodes = fetch_sonarr_episodes(series_id, base_url, api_key)
    if not episodes and isinstance(payload.get("episodes"), list):
        logger.warning(
            f"Series add episodes lookup returned no results for series_id={series_id}; using payload episodes when available.",
            extra={'emoji_type': 'warning'},
        )
        episodes = payload.get("episodes") or []

    allow_episode_detail = _episode_detail_fetches_enabled()
    prepared_episodes: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for ep in episodes or []:
        if not isinstance(ep, dict):
            continue
        ep_effective = _resolve_episode_sync_payload(
            ep,
            base_url,
            api_key,
            allow_still_detail=allow_episode_detail,
            stats=stats,
        )
        episode_file = _resolve_episode_file_payload(
            ep_effective,
            base_url,
            api_key,
            allow_file_detail=allow_episode_detail,
            stats=stats,
        )
        prepared_episodes.append((ep, ep_effective, episode_file if isinstance(episode_file, dict) else {}))

    s_fields_preview = _series_fields(series_entry, resolved_instance_key)
    filled_art: dict[str, Any] = {}
    try:
        art_fields = {
            "remote_poster": s_fields_preview.get("remote_poster"),
            "remote_fanart": s_fields_preview.get("remote_fanart"),
            "remote_banner": s_fields_preview.get("remote_banner"),
            "sonarr_payload_raw": s_fields_preview.get("sonarr_payload_raw"),
        }
        filled_art = _fill_missing_series_art(art_fields, series_entry, base_url, api_key) or {}
    except Exception as art_exc:
        logger.debug(
            f"Series add fill-missing art skipped: {art_exc}",
            extra={"emoji_type": "debug"},
        )

    session = get_session()
    try:
        s_fields = s_fields_preview
        if not s_fields.get("tvdbid"):
            raise ValueError("seriesadd_missing_tvdbid")

        series_row, _, _ = _upsert_series(session, s_fields)
        stats["series_upserted"] = 1

        season_rows_by_number: dict[int, Season] = {}
        season_rollups: dict[int, dict[str, int | bool | str | None]] = {}
        season_overview_by_number: dict[int, str] = {}
        touched_episode_rows: list[Episode] = []
        missing_placeholder_episode_rows: list[Episode] = []

        for ep, ep_effective, episode_file in prepared_episodes:
            season_number = int(ep.get("seasonNumber") or 0)
            season_row, season_created = _upsert_season(session, series_row, season_number)
            season_rows_by_number[season_number] = season_row
            if season_created:
                stats["seasons_upserted"] += 1

            ep_fields = _episode_fields(series_row, season_row, ep_effective, episode_file)

            overview = str(ep.get("overview") or "").strip()
            if overview and season_number not in season_overview_by_number:
                season_overview_by_number[season_number] = overview

            rollup = season_rollups.setdefault(
                season_number,
                {"files": 0, "episodes": 0, "monitored": False, "status": None},
            )
            rollup["episodes"] = int(rollup["episodes"] or 0) + 1
            if ep_fields.get("has_file"):
                rollup["files"] = int(rollup["files"] or 0) + 1
            rollup["monitored"] = bool(rollup["monitored"]) or bool(ep_fields.get("sonarr_monitored"))
            if not rollup.get("status") and ep_fields.get("sonarr_status"):
                rollup["status"] = ep_fields.get("sonarr_status")

            ep_row, ep_created, _ = _upsert_episode(session, ep_fields)

            # Event-scoped FS truth check: if users manually removed placeholder files
            # out-of-band, clear stale DB placeholder flags for this episode before determination.
            expected_path = episode_placeholder_path(ep_row, season_row, series_row)
            exists_on_disk = os.path.isfile(expected_path)
            ep_row.has_placeholder = bool(exists_on_disk)
            ep_row.placeholder_filepath = expected_path if exists_on_disk else None
            _sync_linked_placeholder_presence(
                session,
                episode_id=int(ep_row.id),
                exists_on_disk=bool(exists_on_disk),
                expected_path=expected_path,
            )
            if not exists_on_disk:
                missing_placeholder_episode_rows.append(ep_row)

            touched_episode_rows.append(ep_row)
            if ep_created:
                stats["episodes_upserted"] += 1

        for season_number, season_row in season_rows_by_number.items():
            rollup = season_rollups.get(season_number) or {}
            files_count = int(rollup.get("files") or 0)
            season_row.has_files = bool(files_count)
            season_row.seasonfile_count = files_count
            season_row.sonarr_monitored = bool(rollup.get("monitored"))
            if rollup.get("status"):
                season_row.sonarr_status = str(rollup["status"])
            if season_overview_by_number.get(season_number):
                season_row.sonarr_season_overview = season_overview_by_number[season_number]
            season_row.is_deleted = False
            session.add(season_row)

        _apply_season_remote_posters(season_rows_by_number, series_entry)
        if filled_art.get("remote_poster"):
            series_row.remote_poster = filled_art["remote_poster"]
        if filled_art.get("remote_fanart"):
            series_row.remote_fanart = filled_art["remote_fanart"]
        if filled_art.get("remote_banner"):
            series_row.remote_banner = filled_art["remote_banner"]
        if filled_art:
            session.add(series_row)

        from services.poster_language import (
            resolve_localized_poster_for_season,
            resolve_localized_poster_for_series,
        )

        session.commit()
        series_pk = int(series_row.id)
        season_pks = {
            int(sn): int(srow.id)
            for sn, srow in season_rows_by_number.items()
            if getattr(srow, "id", None)
        }
        # Capture before close: episode rows are not expunged; reading ep.id after
        # session.close() raises DetachedInstanceError (#204).
        missing_episode_ids = [
            int(ep.id) for ep in missing_placeholder_episode_rows if getattr(ep, "id", None)
        ]
        episode_ids = [int(ep.id) for ep in touched_episode_rows if getattr(ep, "id", None)]
        session.expunge(series_row)
        for srow in list(season_rows_by_number.values()):
            try:
                session.expunge(srow)
            except Exception:
                pass
        try:
            session.close()
        except Exception:
            pass
        session = None

        resolve_localized_poster_for_series(series_row, persist=False)
        for srow in season_rows_by_number.values():
            resolve_localized_poster_for_season(srow, series_row, persist=False)

        session = get_session()
        series_row = session.merge(series_row)
        season_rows_by_number = {
            sn: session.merge(srow) for sn, srow in season_rows_by_number.items()
        }

        if missing_episode_ids:
            stale_rows = (
                session.query(Placeholder)
                .filter(Placeholder.episode_id.in_(missing_episode_ids), Placeholder.has_placeholder == True)  # noqa: E712
                .all()
            )
            for row in stale_rows:
                row.has_placeholder = False
                if hasattr(row, "lifecycle_status"):
                    row.lifecycle_status = "MISSING"
                row.plex_placeholder_id = None
                row.jellyfin_placeholder_id = None
                row.emby_placeholder_id = None
                row.plex_id_observed_at = None
                row.jellyfin_id_observed_at = None
                row.emby_id_observed_at = None
                row.media_lookup_error = None
                row.media_lookup_last_attempt_at = None
                row.last_observed_at = func.now()
                row.updated_at = func.now()
                session.add(row)

        session.flush()
        stats["episodes_touched"] = len(episode_ids)
        session.commit()

        series_db_id = int(series_row.id)
        materialization_stats = _enqueue_event_materialization(
            session,
            episode_ids=episode_ids,
            observation_source="event_series_add",
            run_determination_first=True,
        )
        series_after = session.query(Series).filter(Series.id == series_db_id).first()
        append_placeholder_activity_status(
            session,
            item_type="series",
            movie_id=None,
            episode_id=None,
            series_id=series_db_id,
            season_id=None,
            season_number=None,
            instance_key=getattr(series_after, "instance_key", None) if series_after else getattr(series_row, "instance_key", None),
            instance_id=getattr(series_after, "instance_id", None) if series_after else getattr(series_row, "instance_id", None),
            event_type="placeholder_event_series_add_result",
            path=str(getattr(series_after, "placeholder_folder", "") or getattr(series_row, "placeholder_folder", "") or ""),
            item_title=str(getattr(series_after, "title", None) or getattr(series_row, "title", None) or "Unknown Series"),
            series_title=str(getattr(series_after, "title", None) or getattr(series_row, "title", None) or "") or None,
            reason="Series added. Determination and placeholder materialization queued.",
            status_label="Queued",
            source="event_series_add",
            extra_snapshot={
                "materialization": materialization_stats,
                "series_id": series_db_id,
                "episode_ids": episode_ids,
                "episodes_touched": len(episode_ids),
            },
        )
        session.commit()

        return {
            "ok": True,
            "event": "seriesadd",
            "series_id": series_db_id,
            "episode_ids": episode_ids,
            "upsert_stats": stats,
            "materialization": materialization_stats,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def process_movie_add_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process one movieadd event using full-sync compatible ingest/materialize logic."""
    movie_id = _extract_movie_id(payload)
    if not movie_id:
        raise ValueError("movieadd_missing_movie_id")

    ctx = _resolve_arr_context("movie", instance=instance)
    resolved_instance_key = str(ctx["instance_key"])
    base_url, api_key = str(ctx["base_url"]), str(ctx["api_key"])
    if not base_url or not api_key:
        raise ValueError("movieadd_missing_radarr_config")

    movie_entry = fetch_radarr_movie(movie_id, base_url, api_key)
    if not isinstance(movie_entry, dict):
        logger.warning(
            f"Movie add ARR lookup failed for movie_id={movie_id}; falling back to webhook payload.",
            extra={'emoji_type': 'warning'},
        )
        movie_entry = payload.get("movie") if isinstance(payload.get("movie"), dict) else None
    if not isinstance(movie_entry, dict):
        raise ValueError("movieadd_missing_movie_payload")

    session = get_session()
    try:
        fields = _movie_fields(movie_entry, resolved_instance_key)
        if not fields.get("tmdbid"):
            raise ValueError("movieadd_missing_tmdbid")

        movie_row, _, _ = _upsert_movie(session, fields)
        movie_row.last_found_in_radarr = datetime.now(timezone.utc)
        session.add(movie_row)
        session.commit()
        movie_pk = int(movie_row.id)
        tmdb_for_catalog = int(fields.get("tmdbid") or 0) or None
        session.expunge(movie_row)
        try:
            session.close()
        except Exception:
            pass
        session = None

        # Catalog sourcing: Arr now owns this title; retire any sourced stub.
        if tmdb_for_catalog:
            try:
                from services.catalog_sync import on_arr_movie_created

                on_arr_movie_created(tmdbid=tmdb_for_catalog)
            except Exception:
                pass

        # TMDB poster resolve with no pooled checkout held.
        from services.poster_language import resolve_localized_poster_for_movie

        resolve_localized_poster_for_movie(movie_row, persist=False)

        session = get_session()
        movie_row = session.merge(movie_row)

        # Event-scoped FS truth check: if users manually removed placeholder files
        # out-of-band, clear stale DB placeholder flags for this movie before determination.
        expected_path = movie_placeholder_path(movie_row)
        exists_on_disk = os.path.isfile(expected_path)
        movie_row.has_placeholder = bool(exists_on_disk)
        movie_row.placeholder_filepath = expected_path if exists_on_disk else None
        _sync_linked_placeholder_presence(
            session,
            movie_id=int(movie_row.id),
            exists_on_disk=bool(exists_on_disk),
            expected_path=expected_path,
        )
        if not exists_on_disk:
            stale_rows = (
                session.query(Placeholder)
                .filter(Placeholder.movie_id == movie_row.id, Placeholder.has_placeholder == True)  # noqa: E712
                .all()
            )
            for row in stale_rows:
                row.has_placeholder = False
                if hasattr(row, "lifecycle_status"):
                    row.lifecycle_status = "MISSING"
                row.last_observed_at = func.now()
                row.updated_at = func.now()
                session.add(row)

        session.add(movie_row)
        session.flush()
        movie_row_id = int(movie_row.id)
        # Drop any deferred movie_deleted materialization still waiting for this row.
        from services.source_of_truth.entity_materialization_job import (
            supersede_pending_movie_deleted_materialization,
        )

        supersede_pending_movie_deleted_materialization(session, movie_row_id)
        materialization_stats = _enqueue_event_materialization(
            session,
            movie_ids=[movie_row_id],
            observation_source="event_movie_add",
            run_determination_first=True,
        )
        session.commit()

        movie_after = session.query(Movie).filter(Movie.id == movie_row_id).first()
        result_path = (
            str(getattr(movie_after, "placeholder_filepath", "") or "").strip()
            if movie_after
            else ""
        ) or movie_placeholder_path(movie_after or movie_row)
        append_placeholder_activity_status(
            session,
            item_type="movie",
            movie_id=movie_row_id,
            episode_id=None,
            series_id=None,
            season_id=None,
            season_number=None,
            instance_key=getattr(movie_after, "instance_key", None) if movie_after else getattr(movie_row, "instance_key", None),
            instance_id=getattr(movie_after, "instance_id", None) if movie_after else getattr(movie_row, "instance_id", None),
            event_type="placeholder_event_movie_add_result",
            path=str(result_path or ""),
            item_title=str(getattr(movie_after, "title", None) or getattr(movie_row, "title", None) or "Unknown Movie"),
            series_title=None,
            reason="Movie added. Determination and placeholder materialization queued.",
            status_label="Queued",
            source="event_movie_add",
            extra_snapshot={
                "materialization": materialization_stats,
                "movie_id": int(movie_row_id),
            },
        )
        session.commit()

        return {
            "ok": True,
            "event": "movieadd",
            "movie_id": movie_row_id,
            "materialization": materialization_stats,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def process_movie_imported_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process movie import by scheduling a delayed grace cleanup workflow."""
    movie_id = _extract_movie_id(payload)
    if not movie_id:
        raise ValueError("movieimport_missing_movie_id")

    # Match process_movie_add_event: same ARR context + instance_key as upsert path.
    ctx = _resolve_arr_context("movie", instance=instance)
    resolved_instance_key = str(ctx["instance_key"])
    base_url, api_key = str(ctx["base_url"]), str(ctx["api_key"])
    movie_file = payload.get("movieFile", {}) if isinstance(payload.get("movieFile"), dict) else {}
    file_path = movie_file.get("path") if movie_file else None

    session = get_session()
    try:
        # Strict match: radarrid + instance_key
        movie_row = session.query(Movie).filter(
            Movie.radarrid == movie_id,
            Movie.instance_key == resolved_instance_key,
        ).first()

        # Lenient fallback: radarrid only
        if not movie_row:
            movie_row = session.query(Movie).filter(
                Movie.radarrid == movie_id
            ).first()

        # Self-heal: if MovieAdded failed or was skipped, ingest from Radarr like movie add.
        if not movie_row and base_url and api_key:
            try:
                session.commit()
            except Exception:
                pass
            try:
                session.close()
            except Exception:
                pass
            session = None
            movie_entry = fetch_radarr_movie(movie_id, base_url, api_key)
            session = get_session()
            if not isinstance(movie_entry, dict):
                movie_entry = payload.get("movie") if isinstance(payload.get("movie"), dict) else None
            if isinstance(movie_entry, dict):
                fields = _movie_fields(movie_entry, resolved_instance_key)
                if fields.get("tmdbid"):
                    movie_row, _, _ = _upsert_movie(session, fields)
                    movie_row.last_found_in_radarr = datetime.now(timezone.utc)
                    session.add(movie_row)
                    session.flush()

        if not movie_row:
            raise ValueError(f"movieimport_not_found:radarrid={movie_id}")

        # Do not mark has_file immediately. A delayed grace job finalizes state and cleanup.
        session.add(movie_row)
        session.flush()
        movie_row_id = int(movie_row.id)

        grace_stats = schedule_movie_import_grace(
            session,
            movie_row_id=movie_row_id,
            file_path=file_path,
        )
        real_scan_job = None
        if file_path:
            real_scan_job = schedule_arr_real_library_refresh(
                session,
                paths=[str(file_path)],
                update_type="Created",
                empty_trash=False,
            )
            if real_scan_job is not None:
                logger.info(
                    "Real file imported; triggering library scan.",
                    extra={"emoji_type": "refresh"},
                )
        session.commit()

        movie_ref = session.query(Movie).filter(Movie.id == movie_row_id).first()
        g = grace_stats if isinstance(grace_stats, dict) else {}
        ph_count = int(g.get("placeholder_count", 0) or 0)
        active_n = int(g.get("active_placeholder_count", 0) or 0)
        if ph_count <= 0:
            result_reason = "Movie import detected - no linked placeholders to retire; grace timer not scheduled."
            status_label = "No Action"
        else:
            result_reason = (
                f"Movie import detected - import grace scheduled for {ph_count} linked placeholder(s) "
                f"({active_n} received countdown status)."
            )
            status_label = "Grace Scheduled"
        if real_scan_job is not None:
            result_reason = f"{result_reason} Real library scan scheduled."
        result_path = (
            str(getattr(movie_ref, "placeholder_filepath", "") or "").strip()
            if movie_ref
            else ""
        ) or movie_placeholder_path(movie_ref or movie_row)
        append_placeholder_activity_status(
            session,
            item_type="movie",
            movie_id=movie_row_id,
            episode_id=None,
            series_id=None,
            season_id=None,
            season_number=None,
            instance_key=getattr(movie_ref, "instance_key", None) if movie_ref else getattr(movie_row, "instance_key", None),
            instance_id=getattr(movie_ref, "instance_id", None) if movie_ref else getattr(movie_row, "instance_id", None),
            event_type="placeholder_event_movie_import_result",
            path=str(result_path or ""),
            item_title=str(getattr(movie_ref, "title", None) or getattr(movie_row, "title", None) or "Unknown Movie"),
            series_title=None,
            reason=result_reason,
            status_label=status_label,
            source="event_movie_import",
            extra_snapshot={
                "grace": g,
                "movie_id": int(movie_row_id),
                "import_file_path": file_path,
                "real_library_scan_scheduled": real_scan_job is not None,
            },
        )
        session.commit()

        return {
            "ok": True,
            "event": "movie_imported",
            "movie_id": movie_row_id,
            "grace": grace_stats,
            "real_library_scan_scheduled": real_scan_job is not None,
        }
    except Exception:
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
        raise
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def process_episode_imported_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process episode import by scheduling a delayed grace cleanup workflow."""
    episode_ids = _extract_episode_ids(payload)
    if not episode_ids:
        raise ValueError("episodeimport_missing_episode_id")

    series_id = _extract_series_id(payload)
    resolved_instance_key = _resolve_instance_key('series', instance)
    episode_file = payload.get("episodeFile") if isinstance(payload.get("episodeFile"), dict) else {}
    file_path = episode_file.get("path") if episode_file else None

    session = get_session()
    try:
        # Strict match: episode sonarrid(s) + source instance key
        episode_rows = (
            session.query(Episode)
            .join(Season, Episode.season_id == Season.id)
            .join(Series, Season.series_id == Series.id)
            .filter(Episode.sonarrid.in_(episode_ids), Series.instance_key == resolved_instance_key)
            .all()
        )

        # Lenient fallback: series_id + season/episode pair(s) from payload.
        if not episode_rows and series_id:
            for season_num, episode_num in _extract_episode_pairs(payload):
                matched = (
                    session.query(Episode)
                    .join(Season, Episode.season_id == Season.id)
                    .join(Series, Season.series_id == Series.id)
                    .filter(
                        Series.sonarrid == series_id,
                        Series.instance_key == resolved_instance_key,
                        Season.season_number == season_num,
                        Episode.episode_number == episode_num,
                    )
                    .all()
                )
                if matched:
                    episode_rows.extend(matched)

        deduped_episode_rows: list[Episode] = []
        seen_row_ids: set[int] = set()
        for episode_row in episode_rows:
            row_id = int(getattr(episode_row, 'id', 0) or 0)
            if not row_id or row_id in seen_row_ids:
                continue
            seen_row_ids.add(row_id)
            deduped_episode_rows.append(episode_row)

        if not deduped_episode_rows:
            raise ValueError(f"episodeimport_not_found:ids={episode_ids}")

        episode_row_ids: list[int] = []
        grace_stats: list[dict[str, Any]] = []
        for episode_row in deduped_episode_rows:
            # Do not mark has_file immediately. A delayed grace job finalizes state and cleanup.
            session.add(episode_row)
            session.flush()
            episode_row_id = int(episode_row.id)
            episode_row_ids.append(episode_row_id)
            grace_stats.append(
                schedule_episode_import_grace(
                    session,
                    episode_row_id=episode_row_id,
                    file_path=file_path,
                )
            )
        real_scan_job = None
        if file_path:
            real_scan_job = schedule_arr_real_library_refresh(
                session,
                paths=[str(file_path)],
                update_type="Created",
                empty_trash=False,
            )
            if real_scan_job is not None:
                logger.info(
                    "Real file imported; triggering library scan.",
                    extra={"emoji_type": "refresh"},
                )
        session.commit()

        for episode_row, g in zip(deduped_episode_rows, grace_stats):
            eid = int(getattr(episode_row, "id", 0) or 0)
            if not eid:
                continue
            ctx = (
                session.query(Episode, Season, Series)
                .join(Season, Episode.season_id == Season.id)
                .join(Series, Season.series_id == Series.id)
                .filter(Episode.id == eid)
                .first()
            )
            if not ctx:
                continue
            ep, season, series = ctx
            gd = g if isinstance(g, dict) else {}
            ph_count = int(gd.get("placeholder_count", 0) or 0)
            active_n = int(gd.get("active_placeholder_count", 0) or 0)
            if gd.get("density_coalesced"):
                result_reason = (
                    "Episode import detected - no episode placeholder; "
                    "season/series density finalize coalesced (import grace skipped)."
                )
                status_label = "Density Coalesced"
            elif ph_count <= 0:
                result_reason = "Episode import detected - no linked placeholders to retire; grace timer not scheduled."
                status_label = "No Action"
            else:
                result_reason = (
                    f"Episode import detected - import grace scheduled for {ph_count} linked placeholder(s) "
                    f"({active_n} received countdown status)."
                )
                status_label = "Grace Scheduled"
            if real_scan_job is not None:
                result_reason = f"{result_reason} Real library scan scheduled."
            sn = int(season.season_number or 0)
            en = int(ep.episode_number or 0)
            ep_label = f"S{sn:02d}E{en:02d} - {ep.title}"
            result_path = (
                str(getattr(ep, "placeholder_filepath", "") or "").strip()
                or episode_placeholder_path(ep, season, series)
            )
            append_placeholder_activity_status(
                session,
                item_type="episode",
                movie_id=None,
                episode_id=eid,
                series_id=int(series.id),
                season_id=int(season.id),
                season_number=sn,
                instance_key=getattr(series, "instance_key", None),
                instance_id=getattr(series, "instance_id", None),
                event_type="placeholder_event_episode_import_result",
                path=str(result_path or ""),
                item_title=str(ep_label),
                series_title=str(getattr(series, "title", "") or "") or None,
                reason=result_reason,
                status_label=status_label,
                source="event_episode_import",
                extra_snapshot={
                    "grace": gd,
                    "episode_id": eid,
                    "import_file_path": file_path,
                    "real_library_scan_scheduled": real_scan_job is not None,
                },
            )
        session.commit()

        return {
            "ok": True,
            "event": "episode_imported",
            "episode_id": episode_row_ids[0],
            "episode_ids": episode_row_ids,
            "grace": grace_stats,
            "real_library_scan_scheduled": real_scan_job is not None,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _extract_episode_id(payload: dict[str, Any]) -> int | None:
    """Extract episode sonarr ID from payload."""
    episode_ids = _extract_episode_ids(payload)
    return episode_ids[0] if episode_ids else None


def _extract_episode_ids(payload: dict[str, Any]) -> list[int]:
    """Extract one or more episode sonarr IDs from payload."""
    episode = payload.get("episode") if isinstance(payload.get("episode"), dict) else {}
    episode_ids: list[int] = []

    candidates = [
        episode.get("id"),
        payload.get("episodeId"),
        payload.get("episode_id"),
    ]

    episodes = payload.get("episodes") if isinstance(payload.get("episodes"), list) else []
    for item in episodes:
        if isinstance(item, dict):
            candidates.append(item.get("id"))
            candidates.append(item.get("episodeId"))
            candidates.append(item.get("episode_id"))

    seen: set[int] = set()
    for value in candidates:
        try:
            normalized = int(value) if value is not None else None
        except Exception:
            normalized = None
        if normalized is None or normalized in seen:
            continue
        seen.add(normalized)
        episode_ids.append(normalized)
    return episode_ids


def _extract_first_episode_pair(payload: dict[str, Any]) -> tuple[int, int] | None:
    """Extract first episode's (season_number, episode_number) pair from payload."""
    episodes = payload.get("episodes") if isinstance(payload.get("episodes"), list) else []
    if not episodes:
        return None
    
    first_ep = episodes[0] if isinstance(episodes[0], dict) else {}
    try:
        season_num = int(first_ep.get("seasonNumber") or 0)
        episode_num = int(first_ep.get("episodeNumber") or 0)
        if season_num >= 0 and episode_num > 0:
            return (season_num, episode_num)
    except Exception:
        pass
    return None


def process_movie_file_deleted_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process movie file-deleted event.

    Mid-import-grace: cancel countdown, keep the existing placeholder, restore REQUEST.
    Otherwise: clear placeholder linkage and rematerialize (real file gone, may need a new dummy).
    """
    movie_id = _extract_movie_id(payload)
    if not movie_id:
        raise ValueError("moviefiledelete_missing_movie_id")

    resolved_instance_key = _resolve_instance_key('movie', instance)

    session = get_session()
    try:
        movie_row = session.query(Movie).filter(
            Movie.radarrid == movie_id,
            Movie.instance_key == resolved_instance_key,
        ).first()

        if not movie_row:
            raise ValueError(f"moviefiledelete_movie_not_found:radarrid={movie_id}:instance_key={resolved_instance_key}")

        movie_file = payload.get("movieFile") if isinstance(payload.get("movieFile"), dict) else {}
        deleted_file_path = (
            str(movie_file.get("path") or "").strip()
            or str(getattr(movie_row, "radarr_filepath", "") or "").strip()
            or None
        )

        movie_row_id = int(movie_row.id)
        # Real Arr file is gone either way; do not clear has_placeholder until we know
        # this is not a mid-grace interrupt (placeholder is still on disk).
        movie_row.has_file = False
        movie_row.radarr_filepath = None
        session.add(movie_row)
        session.flush()

        grace_interrupt = interrupt_import_grace_keep_placeholder(
            session,
            content_type="movie",
            entity_id=movie_row_id,
        )
        real_scan_job = None
        if deleted_file_path:
            real_scan_job = schedule_arr_real_library_refresh(
                session,
                paths=[deleted_file_path],
                update_type="Deleted",
                empty_trash=True,
            )
            if real_scan_job is not None:
                logger.info(
                    "Real file removed; refreshing library.",
                    extra={"emoji_type": "refresh"},
                )

        if grace_interrupt.get("interrupted"):
            session.commit()
            movie_after = session.query(Movie).filter(Movie.id == movie_row_id).first()
            result_reason = (
                "Movie file deleted during import grace; placeholder kept and status restored to REQUEST."
            )
            if real_scan_job is not None:
                result_reason = f"{result_reason} Real library scan scheduled."
            result_path = (
                str(getattr(movie_after, "placeholder_filepath", "") or "").strip()
                if movie_after
                else ""
            ) or movie_placeholder_path(movie_after or movie_row)
            append_placeholder_activity_status(
                session,
                item_type="movie",
                movie_id=movie_row_id,
                episode_id=None,
                series_id=None,
                season_id=None,
                season_number=None,
                instance_key=getattr(movie_after, "instance_key", None) if movie_after else getattr(movie_row, "instance_key", None),
                instance_id=getattr(movie_after, "instance_id", None) if movie_after else getattr(movie_row, "instance_id", None),
                event_type="placeholder_event_movie_file_deleted_result",
                path=str(result_path or ""),
                item_title=str(getattr(movie_after, "title", None) or getattr(movie_row, "title", None) or "Unknown Movie"),
                series_title=None,
                reason=result_reason,
                status_label="Grace Interrupted",
                source="event_movie_file_deleted",
                extra_snapshot={
                    "grace_interrupt": grace_interrupt,
                    "movie_id": int(movie_row_id),
                    "deleted_file_path": deleted_file_path,
                    "real_library_scan_scheduled": real_scan_job is not None,
                },
            )
            session.commit()
            return {
                "ok": True,
                "event": "movie_file_deleted",
                "movie_id": movie_row_id,
                "grace_interrupted": True,
                "grace_interrupt": grace_interrupt,
                "determination": None,
                "materialization": None,
                "real_library_scan_scheduled": real_scan_job is not None,
            }

        movie_row.has_placeholder = False
        movie_row.placeholder_filepath = None
        session.add(movie_row)
        _mark_placeholder_rows_deleted(
            session,
            movie_id=movie_row_id,
            episode_id=None,
            activity_reason="event_movie_file_deleted",
        )
        session.commit()

        expand_session = get_session()
        try:
            mat_movie_ids, mat_episode_ids = expand_determination_entity_ids(
                expand_session,
                movie_ids=[movie_row_id],
            )
        finally:
            expand_session.close()

        materialization_stats = _enqueue_event_materialization(
            session,
            movie_ids=mat_movie_ids,
            episode_ids=mat_episode_ids,
            observation_source="event_movie_file_deleted",
            run_determination_first=True,
        )
        result_reason = "Movie file deleted. Determination and placeholder materialization queued."
        if real_scan_job is not None:
            result_reason = f"{result_reason} Real library scan scheduled."
        result_path = (
            str(getattr(movie_row, "placeholder_filepath", "") or "").strip()
            or movie_placeholder_path(movie_row)
            or ""
        )
        append_placeholder_activity_status(
            session,
            item_type="movie",
            movie_id=movie_row_id,
            episode_id=None,
            series_id=None,
            season_id=None,
            season_number=None,
            instance_key=getattr(movie_row, "instance_key", None),
            instance_id=getattr(movie_row, "instance_id", None),
            event_type="placeholder_event_movie_file_deleted_result",
            path=str(result_path or ""),
            item_title=str(getattr(movie_row, "title", None) or "Unknown Movie"),
            series_title=None,
            reason=result_reason,
            status_label="Queued",
            source="event_movie_file_deleted",
            extra_snapshot={
                "materialization": materialization_stats,
                "movie_id": int(movie_row_id),
                "deleted_file_path": deleted_file_path,
                "real_library_scan_scheduled": real_scan_job is not None,
            },
        )
        session.commit()

        return {
            "ok": True,
            "event": "movie_file_deleted",
            "movie_id": movie_row_id,
            "grace_interrupted": False,
            "materialization": materialization_stats,
            "real_library_scan_scheduled": real_scan_job is not None,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def process_movie_deleted_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process movie delete event by marking deleted and running targeted determination/materialization."""
    movie_id = _extract_movie_id(payload)
    resolved_instance_key = _resolve_instance_key('movie', instance)

    session = get_session()
    try:
        movie_row = None
        if movie_id:
            movie_row = session.query(Movie).filter(
                Movie.radarrid == movie_id,
                Movie.instance_key == resolved_instance_key,
            ).first()
            if not movie_row:
                movie_row = session.query(Movie).filter(Movie.radarrid == movie_id).first()

        if not movie_row:
            movie_payload = payload.get("movie") if isinstance(payload.get("movie"), dict) else {}
            tmdb_id = movie_payload.get("tmdbId")
            try:
                tmdb_id_int = int(tmdb_id) if tmdb_id is not None else None
            except Exception:
                tmdb_id_int = None
            if tmdb_id_int:
                movie_row = session.query(Movie).filter(
                    Movie.tmdbid == tmdb_id_int,
                    Movie.instance_key == resolved_instance_key,
                ).first()

        if not movie_row:
            # Already purged (or never cataloged). Desired end state is gone; do not retry.
            logger.info(
                f"movie_deleted webhook: movie already absent radarr_id={movie_id} "
                f"instance={resolved_instance_key}; treating as done",
                extra={"emoji_type": "info"},
            )
            return {
                "ok": True,
                "event": "movie_deleted",
                "already_gone": True,
                "movie_id": None,
                "radarr_id": movie_id,
            }

        movie_row.is_deleted = True
        movie_row.has_file = False
        movie_row.radarr_filepath = None
        tmdb_for_catalog = int(getattr(movie_row, "tmdbid", 0) or 0) or None
        session.add(movie_row)
        session.flush()
        movie_row_id = int(movie_row.id)
        session.commit()
        ev_mono = time.monotonic()
        logger.info(
            f"movie_deleted webhook: tombstone committed movie_row_id={movie_row_id} "
            f"radarr_id={movie_id} instance={instance or '?'}; running scoped determination, "
            f"then enqueueing materialization (avoids long commit on webhook thread)",
            extra={"emoji_type": "info"},
        )

        # Catalog sourcing: recreate sourced stub if still an active list member.
        if tmdb_for_catalog:
            try:
                from services.catalog_sync import on_arr_movie_deleted

                on_arr_movie_deleted(tmdbid=tmdb_for_catalog)
            except Exception:
                pass

        determination_stats = run_determination_for_entities(movie_ids=[movie_row_id])
        logger.info(
            f"movie_deleted webhook: determination finished movie_row_id={movie_row_id} "
            f"elapsed_s={time.monotonic() - ev_mono:.1f}",
            extra={"emoji_type": "info"},
        )

        enqueue_entity_materialization_job(
            session,
            movie_ids=[movie_row_id],
            episode_ids=[],
            observation_source="event_movie_deleted",
            payload_extras={
                "finalize_movie_deleted_activity": True,
                "movie_row_id": int(movie_row_id),
                "determination_stats": determination_stats
                if isinstance(determination_stats, dict)
                else {},
            },
        )
        session.commit()
        logger.info(
            f"movie_deleted webhook: scoped materialization enqueued + handler finished movie_row_id={movie_row_id} "
            f"total_elapsed_s={time.monotonic() - ev_mono:.1f}",
            extra={"emoji_type": "success"},
        )

        return {
            "ok": True,
            "event": "movie_deleted",
            "movie_id": movie_row_id,
            "determination": determination_stats,
            "materialization_enqueued": True,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def process_episode_file_deleted_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process episode file-deleted event.

    Mid-import-grace: cancel countdown, keep the existing placeholder, restore REQUEST.
    Otherwise: clear placeholder linkage and rematerialize.
    """
    series_id = _extract_series_id(payload)
    if not series_id:
        raise ValueError("episodefiledelete_missing_series_id")

    resolved_instance_key = _resolve_instance_key('series', instance)

    session = get_session()
    try:
        series_row = session.query(Series).filter(
            Series.sonarrid == series_id,
            Series.instance_key == resolved_instance_key,
        ).first()

        if not series_row:
            raise ValueError(f"episodefiledelete_series_not_found:sonarrid={series_id}:instance_key={resolved_instance_key}")

        episode_rows: list[Episode] = []

        episode_id = _extract_episode_id(payload)
        if episode_id:
            ep_row = (
                session.query(Episode)
                .join(Season, Episode.season_id == Season.id)
                .join(Series, Season.series_id == Series.id)
                .filter(Episode.sonarrid == episode_id, Series.instance_key == resolved_instance_key)
                .first()
            )
            if ep_row:
                episode_rows = [ep_row]

        if not episode_rows:
            pair = _extract_first_episode_pair(payload)
            if pair:
                season_num, episode_num = pair
                episode_rows = session.query(Episode).join(
                    Season, Episode.season_id == Season.id
                ).filter(
                    Season.series_id == series_row.id,
                    Season.season_number == season_num,
                    Episode.episode_number == episode_num,
                ).all()

        if not episode_rows:
            raise ValueError(f"episodefiledelete_episode_not_found:series={series_id}")

        episode_file = payload.get("episodeFile") if isinstance(payload.get("episodeFile"), dict) else {}
        deleted_file_path = str(episode_file.get("path") or "").strip() or None
        if not deleted_file_path:
            for ep_row in episode_rows:
                stored = str(getattr(ep_row, "sonarr_filepath", "") or "").strip()
                if stored:
                    deleted_file_path = stored
                    break

        episode_ids = [int(ep.id) for ep in episode_rows if getattr(ep, "id", None)]
        interrupted_ids: list[int] = []
        rematerialize_ids: list[int] = []

        for ep_row in episode_rows:
            eid = int(ep_row.id)
            ep_row.has_file = False
            ep_row.sonarr_filepath = None
            session.add(ep_row)
            session.flush()
            grace_interrupt = interrupt_import_grace_keep_placeholder(
                session,
                content_type="episode",
                entity_id=eid,
            )
            if grace_interrupt.get("interrupted"):
                interrupted_ids.append(eid)
                continue
            ep_row.has_placeholder = False
            ep_row.placeholder_filepath = None
            session.add(ep_row)
            _mark_placeholder_rows_deleted(
                session,
                movie_id=None,
                episode_id=eid,
                activity_reason="event_episode_file_deleted",
            )
            rematerialize_ids.append(eid)

        real_scan_job = None
        if deleted_file_path:
            real_scan_job = schedule_arr_real_library_refresh(
                session,
                paths=[deleted_file_path],
                update_type="Deleted",
                empty_trash=True,
            )
            if real_scan_job is not None:
                logger.info(
                    "Real file removed; refreshing library.",
                    extra={"emoji_type": "refresh"},
                )
        session.commit()

        determination_stats: dict[str, Any] | None = None
        materialization_stats: dict[str, Any] | None = None
        determination_stats = None
        materialization_stats = None
        if rematerialize_ids:
            expand_session = get_session()
            try:
                mat_movie_ids, mat_episode_ids = expand_determination_entity_ids(
                    expand_session,
                    episode_ids=rematerialize_ids,
                )
            finally:
                expand_session.close()

            materialization_stats = _enqueue_event_materialization(
                session,
                movie_ids=mat_movie_ids,
                episode_ids=mat_episode_ids,
                observation_source="event_episode_file_deleted",
                run_determination_first=True,
            )

        n_eps = len(episode_ids)
        n_interrupted = len(interrupted_ids)
        if n_interrupted and not rematerialize_ids:
            result_reason = (
                "Episode file deleted during import grace; placeholder kept and status restored to REQUEST."
                if n_eps == 1
                else (
                    f"Episode file deleted during import grace ({n_interrupted} episodes); "
                    "placeholders kept and status restored to REQUEST."
                )
            )
            status_label = "Grace Interrupted"
            mat: dict[str, Any] = {}
        else:
            mat = materialization_stats if isinstance(materialization_stats, dict) else {}
            prefix = "Episode file deleted" if n_eps == 1 else f"Episode file deleted ({n_eps} episodes)"
            result_reason = f"{prefix}. Determination and placeholder materialization queued."
            status_label = "Queued"
            if n_interrupted:
                result_reason = (
                    f"{result_reason} ({n_interrupted} episode(s) interrupted mid-grace without rematerialize)."
                )
        if real_scan_job is not None:
            result_reason = f"{result_reason} Real library scan scheduled."
        primary_ep_id = int(episode_ids[0]) if episode_ids else None
        ctx = None
        if primary_ep_id:
            ctx = (
                session.query(Episode, Season, Series)
                .join(Season, Episode.season_id == Season.id)
                .join(Series, Season.series_id == Series.id)
                .filter(Episode.id == primary_ep_id)
                .first()
            )
        item_title = "Episode batch"
        series_title_val: str | None = str(getattr(series_row, "title", "") or "") or None
        path_val = ""
        season_id_val: int | None = None
        season_num_val: int | None = None
        if ctx:
            ep, season, series = ctx
            season_id_val = int(season.id)
            season_num_val = int(season.season_number or 0)
            en = int(ep.episode_number or 0)
            item_title = f"S{season_num_val:02d}E{en:02d} - {ep.title}"
            if n_eps > 1:
                item_title = f"{n_eps} episodes (first: {item_title})"
            path_val = str(getattr(ep, "placeholder_filepath", "") or "").strip() or episode_placeholder_path(ep, season, series)
        append_placeholder_activity_status(
            session,
            item_type="episode",
            movie_id=None,
            episode_id=primary_ep_id,
            series_id=int(series_row.id),
            season_id=season_id_val,
            season_number=season_num_val,
            instance_key=getattr(series_row, "instance_key", None),
            instance_id=getattr(series_row, "instance_id", None),
            event_type="placeholder_event_episode_file_deleted_result",
            path=str(path_val or ""),
            item_title=item_title,
            series_title=series_title_val,
            reason=result_reason,
            status_label=status_label,
            source="event_episode_file_deleted",
            extra_snapshot={
                "determination": determination_stats if isinstance(determination_stats, dict) else {},
                "materialization": mat,
                "episode_ids": episode_ids,
                "grace_interrupted_episode_ids": interrupted_ids,
                "rematerialized_episode_ids": rematerialize_ids,
                "series_id": int(series_row.id),
                "deleted_file_path": deleted_file_path,
                "real_library_scan_scheduled": real_scan_job is not None,
            },
        )
        session.commit()

        return {
            "ok": True,
            "event": "episode_file_deleted",
            "series_id": int(series_row.id),
            "episode_ids": episode_ids,
            "grace_interrupted_episode_ids": interrupted_ids,
            "rematerialized_episode_ids": rematerialize_ids,
            "determination": determination_stats,
            "materialization": materialization_stats,
            "real_library_scan_scheduled": real_scan_job is not None,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def process_series_deleted_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    """Process series delete event by marking deleted and running targeted determination/materialization.

    Placeholder activity: aggregate ``PlaceholderActivityHistory`` is written inside materialization
    (bulk series tombstone path) to avoid duplicate rows here.
    """
    sonarr_series_id = _extract_series_id(payload)
    if not sonarr_series_id:
        raise ValueError("seriesdelete_missing_series_id")

    resolved_instance_key = _resolve_instance_key('series', instance)

    session = get_session()
    try:
        series_row = session.query(Series).filter(
            Series.sonarrid == sonarr_series_id,
            Series.instance_key == resolved_instance_key,
        ).first()

        if not series_row:
            series_payload = payload.get("series") if isinstance(payload.get("series"), dict) else {}
            tvdb_id = series_payload.get("tvdbId") or series_payload.get("tvdbid")
            try:
                tvdb_id_int = int(tvdb_id) if tvdb_id is not None else None
            except Exception:
                tvdb_id_int = None
            if tvdb_id_int:
                series_row = session.query(Series).filter(
                    Series.tvdbid == tvdb_id_int,
                    Series.instance_key == resolved_instance_key,
                ).first()

        if not series_row:
            # Already purged (or never cataloged). Desired end state is gone; do not retry.
            logger.info(
                f"series_deleted webhook: series already absent sonarr_id={sonarr_series_id} "
                f"instance={resolved_instance_key}; treating as done",
                extra={"emoji_type": "info"},
            )
            return {
                "ok": True,
                "event": "series_deleted",
                "already_gone": True,
                "series_id": None,
                "episode_ids": [],
                "sonarr_id": sonarr_series_id,
            }

        series_row.is_deleted = True
        series_row.has_files = False
        series_row.seriesfile_count = 0
        session.add(series_row)
        session.flush()
        # Capture before materialization/purge; hard-purge invalidates this ORM instance.
        series_row_id = int(series_row.id)

        season_ids = [
            int(row[0])
            for row in session.query(Season.id).filter(Season.series_id == series_row_id).all()
        ]
        episode_ids: list[int] = []
        if season_ids:
            episode_ids = [
                int(row[0])
                for row in session.query(Episode.id).filter(Episode.season_id.in_(season_ids)).all()
            ]

            session.query(Season).filter(Season.id.in_(season_ids)).update(
                {
                    Season.is_deleted: True,
                    Season.has_files: False,
                    Season.seasonfile_count: 0,
                },
                synchronize_session=False,
            )

            session.query(Episode).filter(Episode.id.in_(episode_ids)).update(
                {
                    Episode.is_deleted: True,
                    Episode.has_file: False,
                    Episode.sonarr_filepath: None,
                },
                synchronize_session=False,
            )

        session.commit()
        # Detach so post-purge attribute access cannot raise ObjectDeletedError.
        try:
            session.expunge(series_row)
        except Exception:
            pass

        materialization_stats = _enqueue_event_materialization(
            session,
            episode_ids=episode_ids,
            observation_source="event_series_deleted",
            run_determination_first=True,
        )
        session.commit()

        return {
            "ok": True,
            "event": "series_deleted",
            "series_id": series_row_id,
            "episode_ids": episode_ids,
            "materialization": materialization_stats,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
