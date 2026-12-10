from dataclasses import dataclass
import os
import threading
import time
import uuid
from datetime import datetime, timezone

from sqlalchemy import func

from core.config import settings
from core.logger import logger
from services.postgres.db import get_session
from services.placeholders import episode_placeholder_path, movie_placeholder_path
from services.postgres.models import ArrState, Episode, Movie, Placeholder, Season, Series
from services.source_of_truth.arr_api import (
    fetch_radarr_movies,
    fetch_sonarr_episodes,
    fetch_sonarr_series,
)
from services.source_of_truth.calendar_phase import run_calendar_phase
from services.source_of_truth.calendar_date_refresh import run_calendar_date_refresh
from services.source_of_truth.determiner import (
    run_determination_for_entities,
    run_determination_pass,
    run_placeholder_link_reconcile,
)
from services.source_of_truth.filesystem import scan_once_if_needed
from services.source_of_truth.materializer import run_materialization_for_entities, run_materialization_pass
from services.source_of_truth.placeholder_cleanup import run_orphan_placeholder_cleanup
from services.source_of_truth.sync_runner import run_full_sync, sync_radarr_movies_by_ids, sync_sonarr_series_by_ids


@dataclass
class FullSyncRunRef:
    run_id: str
    sync_stats: dict


def _normalize_path(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return os.path.normpath(text)


def _tag_id_set(raw) -> frozenset[int]:
    """Normalize Arr tag id lists from catalog payloads or API rows."""
    if isinstance(raw, dict):
        tags = raw.get("tags")
    else:
        tags = raw
    out: set[int] = set()
    if not isinstance(tags, list):
        return frozenset()
    for item in tags:
        try:
            out.add(int(item))
        except Exception:
            continue
    return frozenset(out)


def _radarr_path_drift_movie_ids(session, *, instance_key: str, api_movies: list) -> set[int]:
    """Detect Radarr items whose current API path differs from stored DB path.

    ``api_movies`` must be the current Radarr ``/api/v3/movie`` payload for this instance (caller should
    fetch once per lite pass to avoid duplicate HTTP calls).
    """
    rows = (
        session.query(Movie.radarrid, Movie.radarrpath)
        .filter(Movie.instance_key == instance_key, Movie.radarrid.isnot(None), Movie.is_deleted == False)  # noqa: E712
        .all()
    )
    if not rows:
        return set()

    api_path_by_id: dict[int, str | None] = {}
    for item in api_movies:
        if not isinstance(item, dict):
            continue
        mid = item.get("id")
        try:
            mid_int = int(mid)
        except Exception:
            continue
        api_path_by_id[mid_int] = _normalize_path(
            item.get("path") or item.get("folderPath") or item.get("rootFolderPath")
        )

    changed: set[int] = set()
    for row_id, row_path in rows:
        try:
            movie_id = int(row_id)
        except Exception:
            continue
        if movie_id not in api_path_by_id:
            continue
        if _normalize_path(row_path) != api_path_by_id[movie_id]:
            changed.add(movie_id)
    return changed


def _radarr_movie_ids_removed_from_catalog(session, *, instance_key: str, api_movies: list) -> set[int]:
    """Radarr IDs present in our DB for this instance but absent from the current Radarr catalog.

    Lite sync previously relied on ``/history`` + path drift; **removals** often do not yield a stable
    ``movieId`` in history payloads, so rows stayed ``is_deleted=False`` until the next full sync.
    """
    api_ids: set[int] = set()
    for item in api_movies or []:
        if not isinstance(item, dict):
            continue
        mid = item.get("id")
        try:
            api_ids.add(int(mid))
        except Exception:
            continue
    rows = (
        session.query(Movie.radarrid)
        .filter(Movie.instance_key == instance_key, Movie.radarrid.isnot(None), Movie.is_deleted == False)  # noqa: E712
        .all()
    )
    out: set[int] = set()
    for (rid,) in rows:
        if rid is None:
            continue
        try:
            rint = int(rid)
        except Exception:
            continue
        if rint not in api_ids:
            out.add(rint)
    return out


def _sonarr_path_drift_series_ids(session, *, instance_key: str, api_series: list) -> set[int]:
    """Detect Sonarr series whose current API path differs from stored DB path.

    ``api_series`` must be the current Sonarr ``/api/v3/series`` payload for this instance.
    """
    rows = (
        session.query(Series.sonarrid, Series.sonarrpath)
        .filter(Series.instance_key == instance_key, Series.sonarrid.isnot(None), Series.is_deleted == False)  # noqa: E712
        .all()
    )
    if not rows:
        return set()

    api_path_by_id: dict[int, str | None] = {}
    for item in api_series:
        if not isinstance(item, dict):
            continue
        sid = item.get("id")
        try:
            sid_int = int(sid)
        except Exception:
            continue
        api_path_by_id[sid_int] = _normalize_path(item.get("path") or item.get("folderPath") or item.get("rootFolderPath"))

    changed: set[int] = set()
    for row_id, row_path in rows:
        try:
            series_id = int(row_id)
        except Exception:
            continue
        if series_id not in api_path_by_id:
            continue
        if _normalize_path(row_path) != api_path_by_id[series_id]:
            changed.add(series_id)
    return changed


def _sonarr_series_ids_removed_from_catalog(session, *, instance_key: str, api_series: list) -> set[int]:
    """Sonarr series IDs in our DB for this instance that no longer exist in the Sonarr catalog."""
    api_ids: set[int] = set()
    for item in api_series or []:
        if not isinstance(item, dict):
            continue
        sid = item.get("id")
        try:
            api_ids.add(int(sid))
        except Exception:
            continue
    rows = (
        session.query(Series.sonarrid)
        .filter(Series.instance_key == instance_key, Series.sonarrid.isnot(None), Series.is_deleted == False)  # noqa: E712
        .all()
    )
    out: set[int] = set()
    for (rid,) in rows:
        if rid is None:
            continue
        try:
            rint = int(rid)
        except Exception:
            continue
        if rint not in api_ids:
            out.add(rint)
    return out


def _create_run(content_type: str, is_secondary: bool = False, run_note: str | None = None, instance_key: str | None = None) -> FullSyncRunRef:
    suffix = 'secondary' if is_secondary else 'primary'
    run_id = f'fullsync:{content_type}:{suffix}:{uuid.uuid4()}'
    sync_types = ('movie',) if content_type == 'movie' else ('series',)
    logger.info(
        f"Starting startup {content_type} fullsync ({suffix}) run {run_id} ({run_note or 'no note'})",
        extra={'emoji_type': 'gear'},
    )
    sync_stats = run_full_sync(dry_run=False, types=sync_types, instance_key=instance_key)
    logger.info(f"Finished startup {content_type} fullsync ({suffix}) run {run_id}", extra={'emoji_type': 'success'})
    return FullSyncRunRef(run_id=run_id, sync_stats=sync_stats or {})


def capture_movies_fullsync_and_create_run(run_note: str | None = None) -> FullSyncRunRef:
    return _create_run('movie', is_secondary=False, run_note=run_note)


def capture_series_fullsync_and_create_run(run_note: str | None = None) -> FullSyncRunRef:
    return _create_run('series', is_secondary=False, run_note=run_note)


def _configured_arr_instances() -> list[dict]:
    instances: list[dict] = []
    for item in (getattr(settings, 'configured_arr_instances', []) or []):
        arr_type = str(item.get('arr_type') or '').strip().lower()
        instance_key = str(item.get('instance_key') or '').strip().lower()
        base_url = str(item.get('url') or '').strip()
        api_key = str(item.get('api_key') or '').strip()
        if arr_type not in {'radarr', 'sonarr'} or not instance_key or not base_url or not api_key:
            continue
        instances.append(
            {
                'instance_key': instance_key,
                'arr_type': arr_type,
                'content_type': 'movie' if arr_type == 'radarr' else 'series',
                'base_url': base_url,
                'api_key': api_key,
                'role': str(item.get('role') or 'primary').strip().lower() or 'primary',
            }
        )
    return instances


def _get_or_create_arr_state(session, instance_key: str, arr_type: str) -> ArrState:
    row = session.query(ArrState).filter(ArrState.instance_key == instance_key).first()
    if row:
        return row
    row = ArrState(instance_key=instance_key, arr_type=arr_type)
    session.add(row)
    session.flush()
    return row


def _api_movie_has_file(item: dict) -> bool:
    return bool(item.get("hasFile") or (item.get("movieFile") or {}).get("path"))


def _api_movie_file_path(item: dict) -> str | None:
    return _normalize_path((item.get("movieFile") or {}).get("path"))


def _api_movie_library_path(item: dict) -> str | None:
    return _normalize_path(item.get("path") or item.get("folderPath") or item.get("rootFolderPath"))


def _api_series_library_path(item: dict) -> str | None:
    return _normalize_path(item.get("path") or item.get("folderPath") or item.get("rootFolderPath"))


def _api_series_monitored(item: dict) -> bool:
    return bool(item.get("monitored"))


def _episode_monitored_signature(episode_rows: list[tuple[int, bool]]) -> int:
    """Sum of Sonarr episode ids that are monitored — stable lite-sync drift signal."""
    return sum(int(ep_id) for ep_id, monitored in episode_rows if monitored)


def _db_episode_monitored_rows_by_series(session, instance_key: str) -> dict[int, list[tuple[int, bool]]]:
    rows = (
        session.query(Series.sonarrid, Episode.sonarrid, Episode.sonarr_monitored)
        .join(Season, Season.series_id == Series.id)
        .join(Episode, Episode.season_id == Season.id)
        .filter(
            Series.instance_key == instance_key,
            Series.sonarrid.isnot(None),
            Series.is_deleted == False,  # noqa: E712
            Episode.is_deleted == False,  # noqa: E712
            Episode.sonarrid.isnot(None),
        )
        .all()
    )
    out: dict[int, list[tuple[int, bool]]] = {}
    for sid, eid, monitored in rows:
        try:
            sid_i = int(sid)
            eid_i = int(eid)
        except Exception:
            continue
        out.setdefault(sid_i, []).append((eid_i, bool(monitored)))
    return out


def _sonarr_episode_monitored_drift_series_ids(
    session,
    *,
    instance_key: str,
    base_url: str,
    api_key: str,
    candidate_series_ids: set[int],
    release_session_after_snapshot: bool = False,
) -> set[int]:
    """Series whose per-episode monitored flags differ between DB and Sonarr.

    Snapshot DB rows first, then Arr GETs. When ``release_session_after_snapshot``
    is true, commit+close before HTTP (caller must reopen).
    """
    if not candidate_series_ids:
        return set()
    db_by_series = _db_episode_monitored_rows_by_series(session, instance_key)
    # Copy signatures so callers can commit/close before Arr HTTP.
    pending: list[tuple[int, object]] = []
    for sid in candidate_series_ids:
        db_rows = db_by_series.get(int(sid))
        if not db_rows:
            continue
        pending.append((int(sid), _episode_monitored_signature(db_rows)))
    if release_session_after_snapshot and session is not None:
        try:
            session.commit()
        except Exception:
            pass
        try:
            session.close()
        except Exception:
            pass
    drift: set[int] = set()
    for sid, db_sig in pending:
        api_eps = fetch_sonarr_episodes(int(sid), base_url, api_key) or []
        api_rows: list[tuple[int, bool]] = []
        for ep in api_eps:
            if not isinstance(ep, dict):
                continue
            try:
                eid = int(ep.get("id"))
            except Exception:
                continue
            api_rows.append((eid, bool(ep.get("monitored"))))
        if _episode_monitored_signature(api_rows) != db_sig:
            drift.add(int(sid))
    return drift


def _api_series_total_episode_count(item: dict) -> int | None:
    """Sonarr ``statistics.totalEpisodeCount`` — full episode catalog size (includes specials).

    Lite series catalog diff compares this to DB non-deleted episode row totals.
    """
    stats = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}
    value = stats.get("totalEpisodeCount")
    try:
        return int(value) if value is not None else None
    except Exception:
        return None


def _api_series_episode_file_count(item: dict) -> int | None:
    stats = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}
    value = stats.get("episodeFileCount")
    try:
        return int(value) if value is not None else None
    except Exception:
        return None


_LITE_SNAPSHOT_NAME_CAP = 100


def _radarr_item_title(item: dict | None, *, radarr_id: int | None = None) -> str:
    if isinstance(item, dict):
        t = str(item.get("title") or item.get("sortTitle") or "").strip()
        if t:
            return t
    return f"Movie id {radarr_id}" if radarr_id is not None else "Unknown movie"


def _sonarr_item_title(item: dict | None, *, sonarr_id: int | None = None) -> str:
    if isinstance(item, dict):
        t = str(item.get("title") or item.get("sortTitle") or "").strip()
        if t:
            return t
    return f"Series id {sonarr_id}" if sonarr_id is not None else "Unknown series"


def _lite_format_title_block(label: str, titles: list[str]) -> str:
    if not titles:
        return ""
    titles_sorted = sorted(titles, key=lambda s: s.casefold())
    if len(titles_sorted) <= _LITE_SNAPSHOT_NAME_CAP:
        joined = ", ".join(titles_sorted)
    else:
        joined = ", ".join(titles_sorted[:_LITE_SNAPSHOT_NAME_CAP]) + f" … and {len(titles_sorted) - _LITE_SNAPSHOT_NAME_CAP} more"
    return f"{label} ({len(titles)}): {joined}"


def _log_startup_lite_radarr_catalog_breakdown(
    session,
    *,
    instance_key: str,
    catalog_count: int,
    api_by_id: dict[int, dict],
    added_ids: set[int],
    changed_ids: set[int],
    drift_ids: set[int],
    removed_ids: set[int],
    prep_elapsed_s: float,
) -> None:
    title_by_id: dict[int, str] = {}
    for mid in added_ids | changed_ids | drift_ids:
        title_by_id[mid] = _radarr_item_title(api_by_id.get(mid), radarr_id=mid)
    if removed_ids:
        rows = (
            session.query(Movie.radarrid, Movie.title)
            .filter(Movie.instance_key == instance_key, Movie.radarrid.in_(list(removed_ids)))
            .all()
        )
        for rid, ttl in rows:
            if rid is not None:
                title_by_id[int(rid)] = str(ttl).strip() or _radarr_item_title(None, radarr_id=int(rid))
        for mid in removed_ids:
            title_by_id.setdefault(mid, _radarr_item_title(None, radarr_id=mid))

    logger.info(
        f"Startup lite · {instance_key} · movies: {catalog_count} titles in Radarr",
        extra={'emoji_type': 'info'},
    )
    for label, idset in (
        ("Added", added_ids),
        ("Updated", changed_ids),
        ("Library path changed", drift_ids),
        ("Removed from Radarr", removed_ids),
    ):
        if not idset:
            continue
        names = [title_by_id.get(i) or _radarr_item_title(None, radarr_id=i) for i in idset]
        logger.info(f"  {_lite_format_title_block(label, names)}", extra={'emoji_type': 'info'})
    n_target = len(added_ids | changed_ids | drift_ids | removed_ids)
    logger.info(
        f"  → Refreshing {n_target} movies · catalog check took {prep_elapsed_s:.1f}s",
        extra={'emoji_type': 'info'},
    )


def _log_startup_lite_sonarr_catalog_breakdown(
    session,
    *,
    instance_key: str,
    catalog_count: int,
    api_by_id: dict[int, dict],
    added_ids: set[int],
    changed_ids: set[int],
    drift_ids: set[int],
    removed_ids: set[int],
    prep_elapsed_s: float,
) -> None:
    title_by_id: dict[int, str] = {}
    for sid in added_ids | changed_ids | drift_ids:
        title_by_id[sid] = _sonarr_item_title(api_by_id.get(sid), sonarr_id=sid)
    if removed_ids:
        rows = (
            session.query(Series.sonarrid, Series.title)
            .filter(Series.instance_key == instance_key, Series.sonarrid.in_(list(removed_ids)))
            .all()
        )
        for rid, ttl in rows:
            if rid is not None:
                title_by_id[int(rid)] = str(ttl).strip() or _sonarr_item_title(None, sonarr_id=int(rid))
        for sid in removed_ids:
            title_by_id.setdefault(sid, _sonarr_item_title(None, sonarr_id=sid))

    logger.info(
        f"Startup lite · {instance_key} · TV shows: {catalog_count} series in Sonarr",
        extra={'emoji_type': 'info'},
    )
    for label, idset in (
        ("Added", added_ids),
        ("Updated", changed_ids),
        ("Library path changed", drift_ids),
        ("Removed from Sonarr", removed_ids),
    ):
        if not idset:
            continue
        names = [title_by_id.get(i) or _sonarr_item_title(None, sonarr_id=i) for i in idset]
        logger.info(f"  {_lite_format_title_block(label, names)}", extra={'emoji_type': 'info'})
    n_target = len(added_ids | changed_ids | drift_ids | removed_ids)
    logger.info(
        f"  → Refreshing {n_target} series · catalog check took {prep_elapsed_s:.1f}s",
        extra={'emoji_type': 'info'},
    )


def _refresh_placeholder_presence_for_entities(*, movie_row_ids: list[int], episode_row_ids: list[int]) -> dict:
    """Recompute has_placeholder/path for changed entities only (cheap startup-lite consistency check)."""
    stats = {
        "movies_checked": 0,
        "movies_updated": 0,
        "episodes_checked": 0,
        "episodes_updated": 0,
        "movie_placeholders_synced": 0,
        "episode_placeholders_synced": 0,
    }
    if not movie_row_ids and not episode_row_ids:
        return stats

    session = get_session()
    try:
        if movie_row_ids:
            movies = session.query(Movie).filter(Movie.id.in_(movie_row_ids)).all()
            from services.source_of_truth.placeholder_path_reconcile import (
                reconcile_movie_placeholder_paths_before_presence,
            )

            for movie in movies:
                stats["movies_checked"] += 1
                reconcile_movie_placeholder_paths_before_presence(movie)
                expected_path = movie_placeholder_path(movie)
                exists = bool(expected_path and os.path.isfile(expected_path))
                new_path = expected_path if exists else None
                if bool(getattr(movie, "has_placeholder", False)) != exists or (
                    _normalize_path(getattr(movie, "placeholder_filepath", None)) != _normalize_path(new_path)
                ):
                    movie.has_placeholder = exists
                    movie.placeholder_filepath = new_path
                    movie.updated_at = func.now()
                    session.add(movie)
                    stats["movies_updated"] += 1
                linked_rows = session.query(Placeholder).filter(Placeholder.movie_id == int(movie.id)).all()
                for row in linked_rows:
                    row_changed = False
                    if bool(getattr(row, "has_placeholder", False)) != exists:
                        row.has_placeholder = exists
                        row_changed = True
                    if exists and new_path and _normalize_path(getattr(row, "path", None)) != _normalize_path(new_path):
                        row.path = new_path
                        row_changed = True
                    if exists and hasattr(row, "lifecycle_status") and str(getattr(row, "lifecycle_status", "") or "").upper() == "MISSING":
                        row.lifecycle_status = None
                        row_changed = True
                    if row_changed:
                        row.last_observed_at = func.now()
                        row.updated_at = func.now()
                        session.add(row)
                        stats["movie_placeholders_synced"] += 1

        if episode_row_ids:
            rows = (
                session.query(Episode, Season, Series)
                .join(Season, Episode.season_id == Season.id)
                .join(Series, Season.series_id == Series.id)
                .filter(Episode.id.in_(episode_row_ids))
                .all()
            )
            from services.source_of_truth.placeholder_path_reconcile import (
                reconcile_episode_placeholder_paths_before_presence,
            )

            for episode, season, series in rows:
                stats["episodes_checked"] += 1
                reconcile_episode_placeholder_paths_before_presence(episode, season, series)
                expected_path = episode_placeholder_path(episode, season, series)
                exists = bool(expected_path and os.path.isfile(expected_path))
                new_path = expected_path if exists else None
                if bool(getattr(episode, "has_placeholder", False)) != exists or (
                    _normalize_path(getattr(episode, "placeholder_filepath", None)) != _normalize_path(new_path)
                ):
                    episode.has_placeholder = exists
                    episode.placeholder_filepath = new_path
                    episode.updated_at = func.now()
                    session.add(episode)
                    stats["episodes_updated"] += 1
                linked_rows = session.query(Placeholder).filter(Placeholder.episode_id == int(episode.id)).all()
                for row in linked_rows:
                    row_changed = False
                    if bool(getattr(row, "has_placeholder", False)) != exists:
                        row.has_placeholder = exists
                        row_changed = True
                    if exists and new_path and _normalize_path(getattr(row, "path", None)) != _normalize_path(new_path):
                        row.path = new_path
                        row_changed = True
                    if exists and hasattr(row, "lifecycle_status") and str(getattr(row, "lifecycle_status", "") or "").upper() == "MISSING":
                        row.lifecycle_status = None
                        row_changed = True
                    if row_changed:
                        row.last_observed_at = func.now()
                        row.updated_at = func.now()
                        session.add(row)
                        stats["episode_placeholders_synced"] += 1

        session.commit()
        return stats
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _run_startup_full_for_instances(instances: list[dict], run_ids: list[str]) -> dict:
    stats = {
        'instances': 0,
        'succeeded': 0,
        'failed': 0,
        'movies_seen': 0,
        'series_seen': 0,
        'episodes_seen': 0,
        'tag_policies': {
            'created': 0,
            'deleted': 0,
            'files_created': 0,
            'files_deleted': 0,
            'errors': 0,
            'noop': 0,
        },
    }
    if not instances:
        return stats

    session = get_session()
    try:
        for instance in instances:
            stats['instances'] += 1
            is_secondary = str(instance.get('role') or 'primary').strip().lower() != 'primary'
            suffix = 'secondary' if is_secondary else 'primary'
            try:
                run = _create_run(
                    instance['content_type'],
                    is_secondary=is_secondary,
                    run_note=f"startup {instance['arr_type']} {suffix} fullsync",
                    instance_key=instance['instance_key'],
                )
                run_ids.append(run.run_id)
                run_stats = run.sync_stats if isinstance(run.sync_stats, dict) else {}
                stats['movies_seen'] += int(run_stats.get('movies_seen', 0) or 0)
                stats['series_seen'] += int(run_stats.get('series_seen', 0) or 0)
                stats['episodes_seen'] += int(run_stats.get('episodes_seen', 0) or 0)
                from services.source_of_truth.tag_placeholder_policy import merge_tag_policy_materialization_into

                stats['tag_policies'] = merge_tag_policy_materialization_into(
                    stats['tag_policies'],
                    run_stats.get('tag_policies'),
                )
                row = _get_or_create_arr_state(session, instance['instance_key'], instance['arr_type'])
                row.first_full_sync_completed_at = datetime.now(timezone.utc)
                row.updated_at = datetime.now(timezone.utc)
                row.last_history_checked_at = datetime.now(timezone.utc)
                session.add(row)
                session.commit()
                stats['succeeded'] += 1
            except Exception as e:
                session.rollback()
                stats['failed'] += 1
                logger.error(
                    f"Startup full sync failed for {instance['instance_key']}: {e}",
                    extra={'emoji_type': 'error'},
                )
        return stats
    finally:
        session.close()


def _run_startup_lite_snapshot_for_instances(
    instances: list[dict],
    *,
    seed_movie_row_ids: set[int] | None = None,
    seed_episode_row_ids: set[int] | None = None,
    lite_reconciliation_pre: dict | None = None,
    on_instance_progress=None,
) -> dict:
    stats = {
        'instances': 0,
        'instances_failed': 0,
        'snapshot_rows_seen': 0,
        'targeted_sync_runs': 0,
        'path_drift_ids': 0,
        'movies_seen': 0,
        'series_seen': 0,
        'episodes_seen': 0,
        # DB rows reconciled as removed-from-ARR via catalog diff (not from history payloads).
        'movies_catalog_removed': 0,
        'series_catalog_removed': 0,
        'movies_marked_deleted': 0,
        'series_marked_deleted': 0,
        'movies_targeted': 0,
        'series_targeted': 0,
        'movie_row_ids': [],
        'series_row_ids': [],
        'episode_row_ids': [],
        'lite_reconciliation_pre': lite_reconciliation_pre or {},
    }
    if not instances:
        return stats

    session = get_session()
    touched_movie_row_ids: set[int] = set(seed_movie_row_ids or ())
    touched_series_row_ids: set[int] = set()
    touched_episode_row_ids: set[int] = set(seed_episode_row_ids or ())

    def _emit_instance(index: int, status: str, *, done: int = 0, total: int = 0) -> None:
        if not callable(on_instance_progress):
            return
        try:
            on_instance_progress(index, status, int(done or 0), int(total or 0))
        except Exception:
            pass

    def _start_instance_heartbeat(index: int, done_ref: list[int], total_ref: list[int]):
        """Keep live.seq moving during long Arr catalog fetches (no mid-fetch counts)."""
        if not callable(on_instance_progress):
            return None, None
        stop = threading.Event()

        def _beat() -> None:
            while not stop.wait(2.0):
                _emit_instance(index, "working", done=int(done_ref[0] or 0), total=int(total_ref[0] or 0))

        thread = threading.Thread(
            target=_beat,
            name=f"lite-discovery-hb-{index}",
            daemon=True,
        )
        thread.start()
        return stop, thread

    try:
        for inst_idx, instance in enumerate(instances):
            stats['instances'] += 1
            instance_key = instance['instance_key']
            _emit_instance(inst_idx, "working", done=0, total=0)
            instance_done = 0
            instance_total = 0
            done_ref = [0]
            total_ref = [0]
            hb_stop = None
            try:
                row = _get_or_create_arr_state(session, instance_key, instance['arr_type'])
                # Release txn + checkout before long Arr catalog GET.
                try:
                    session.commit()
                except Exception:
                    pass
                try:
                    session.close()
                except Exception:
                    pass
                session = None
                t0 = time.monotonic()
                logger.info(
                    f"Startup lite · {instance_key} · {'movies' if instance['arr_type'] == 'radarr' else 'TV shows'} · catalog check",
                    extra={'emoji_type': 'info'},
                )

                hb_stop, _hb_thread = _start_instance_heartbeat(inst_idx, done_ref, total_ref)
                if instance['arr_type'] == 'radarr':
                    api_movies = fetch_radarr_movies(instance['base_url'], instance['api_key'], bypass_cache=True)
                    session = get_session()
                    if api_movies is None:
                        logger.warning(
                            f"Startup lite · {instance_key} · movies: Radarr catalog fetch failed; "
                            f"skipping catalog diff (will not treat titles as removed)",
                            extra={'emoji_type': 'warning'},
                        )
                        if hb_stop is not None:
                            hb_stop.set()
                            hb_stop = None
                        _emit_instance(inst_idx, "failed", done=0, total=0)
                        continue
                    stats['snapshot_rows_seen'] += len(api_movies)
                    instance_total = len(api_movies)
                    total_ref[0] = instance_total
                    done_ref[0] = 0
                    _emit_instance(inst_idx, "working", done=0, total=instance_total)
                    drift_ids = _radarr_path_drift_movie_ids(session, instance_key=instance_key, api_movies=api_movies)
                    removed_ids = _radarr_movie_ids_removed_from_catalog(session, instance_key=instance_key, api_movies=api_movies)
                    api_by_id: dict[int, dict] = {}
                    for item in api_movies:
                        if not isinstance(item, dict):
                            continue
                        mid = item.get("id")
                        try:
                            api_by_id[int(mid)] = item
                        except Exception:
                            continue

                    db_rows = (
                        session.query(
                            Movie.radarrid,
                            Movie.has_file,
                            Movie.radarrpath,
                            Movie.radarr_filepath,
                            Movie.radarr_monitored,
                            Movie.is_deleted,
                            Movie.radarr_payload_raw,
                        )
                        .filter(Movie.instance_key == instance_key, Movie.radarrid.isnot(None))
                        .all()
                    )
                    db_by_id: dict[int, tuple[bool, str | None, str | None, bool, bool, frozenset[int]]] = {}
                    for rid, has_file, radarrpath, radarr_filepath, monitored, is_deleted, payload_raw in db_rows:
                        try:
                            db_by_id[int(rid)] = (
                                bool(has_file),
                                _normalize_path(radarrpath),
                                _normalize_path(radarr_filepath),
                                bool(monitored),
                                bool(is_deleted),
                                _tag_id_set(payload_raw),
                            )
                        except Exception:
                            continue

                    added_ids = set(api_by_id.keys()) - set(db_by_id.keys())
                    changed_ids: set[int] = set()
                    for mid, (db_has_file, db_path, db_file_path, db_monitored, db_is_deleted, db_tags) in db_by_id.items():
                        item = api_by_id.get(mid)
                        if not item:
                            continue
                        api_has_file = _api_movie_has_file(item)
                        api_path = _api_movie_library_path(item)
                        api_file_path = _api_movie_file_path(item)
                        api_monitored = bool(item.get("monitored"))
                        api_tags = _tag_id_set(item)
                        if (
                            db_has_file != api_has_file
                            or db_path != api_path
                            or db_file_path != api_file_path
                            or db_monitored != api_monitored
                            or db_is_deleted
                            or db_tags != api_tags
                        ):
                            changed_ids.add(mid)

                    target_ids = set(added_ids) | set(changed_ids) | set(drift_ids) | set(removed_ids)
                    stats['path_drift_ids'] += len(drift_ids)
                    stats['movies_catalog_removed'] += len(removed_ids)
                    stats['movies_targeted'] += len(target_ids)
                    _log_startup_lite_radarr_catalog_breakdown(
                        session,
                        instance_key=instance_key,
                        catalog_count=len(api_movies),
                        api_by_id=api_by_id,
                        added_ids=added_ids,
                        changed_ids=changed_ids,
                        drift_ids=drift_ids,
                        removed_ids=removed_ids,
                        prep_elapsed_s=time.monotonic() - t0,
                    )
                    if target_ids:
                        sync_base = max(0, int(instance_total) - len(target_ids))

                        def _on_movie_sync_progress(done: int, total: int) -> None:
                            synced = max(0, int(done or 0))
                            done_ref[0] = min(int(instance_total), sync_base + synced)
                            total_ref[0] = int(instance_total)
                            _emit_instance(
                                inst_idx,
                                "working",
                                done=done_ref[0],
                                total=total_ref[0],
                            )

                        # Targeted sync opens its own sessions; release this checkout first.
                        try:
                            session.commit()
                        except Exception:
                            pass
                        try:
                            session.close()
                        except Exception:
                            pass
                        session = None
                        sync_stats = sync_radarr_movies_by_ids(
                            target_ids,
                            base_url=instance['base_url'],
                            api_key=instance['api_key'],
                            instance_key=instance_key,
                            on_progress=_on_movie_sync_progress,
                        )
                        session = get_session()
                        stats['targeted_sync_runs'] += 1
                        stats['movies_seen'] += int(sync_stats.get('movies_seen', 0) or 0)
                        stats['movies_marked_deleted'] += int(sync_stats.get('movies_marked_deleted', 0) or 0)
                        logger.info(
                            f"Startup lite · {instance_key} · movies: "
                            f"{int(sync_stats.get('movies_seen', 0) or 0)} synced from Radarr "
                            f"({int(sync_stats.get('movies_created', 0) or 0)} new, "
                            f"{int(sync_stats.get('movies_updated', 0) or 0)} updated, "
                            f"{int(sync_stats.get('movies_marked_deleted', 0) or 0)} removed from library here)",
                            extra={'emoji_type': 'info'},
                        )
                        raw_touched = sync_stats.get("touched_movie_row_ids")
                        if isinstance(raw_touched, list) and raw_touched:
                            touched_movie_row_ids.update(int(x) for x in raw_touched if x is not None)
                        else:
                            row_ids = [
                                int(r[0])
                                for r in session.query(Movie.id)
                                .filter(Movie.instance_key == instance_key, Movie.radarrid.in_(list(target_ids)))
                                .all()
                            ]
                            touched_movie_row_ids.update(row_ids)
                        seen = int(sync_stats.get("movies_seen", 0) or 0)
                        instance_done = seen if seen else len(target_ids)
                        instance_total = max(instance_total, instance_done)
                        done_ref[0] = instance_done
                        total_ref[0] = instance_total
                        _emit_instance(inst_idx, "working", done=instance_done, total=instance_total)
                    else:
                        instance_done = instance_total
                        done_ref[0] = instance_done
                        total_ref[0] = instance_total
                        _emit_instance(inst_idx, "working", done=instance_done, total=instance_total)
                else:
                    api_series = fetch_sonarr_series(instance['base_url'], instance['api_key'], bypass_cache=True)
                    session = get_session()
                    if api_series is None:
                        logger.warning(
                            f"Startup lite · {instance_key} · TV shows: Sonarr catalog fetch failed; "
                            f"skipping catalog diff (will not treat series as removed)",
                            extra={'emoji_type': 'warning'},
                        )
                        if hb_stop is not None:
                            hb_stop.set()
                            hb_stop = None
                        _emit_instance(inst_idx, "failed", done=0, total=0)
                        continue
                    stats['snapshot_rows_seen'] += len(api_series)
                    instance_total = len(api_series)
                    total_ref[0] = instance_total
                    done_ref[0] = 0
                    _emit_instance(inst_idx, "working", done=0, total=instance_total)
                    drift_ids = _sonarr_path_drift_series_ids(session, instance_key=instance_key, api_series=api_series)
                    removed_ids = _sonarr_series_ids_removed_from_catalog(session, instance_key=instance_key, api_series=api_series)
                    api_by_id: dict[int, dict] = {}
                    for item in api_series:
                        if not isinstance(item, dict):
                            continue
                        sid = item.get("id")
                        try:
                            api_by_id[int(sid)] = item
                        except Exception:
                            continue

                    db_series_rows = (
                        session.query(
                            Series.sonarrid,
                            Series.sonarrpath,
                            Series.sonarr_monitored,
                            Series.is_deleted,
                            Series.seriesfile_count,
                            Series.id,
                            Series.sonarr_payload_raw,
                        )
                        .filter(Series.instance_key == instance_key, Series.sonarrid.isnot(None))
                        .all()
                    )
                    db_by_id: dict[int, tuple[str | None, bool, bool, int, int, frozenset[int]]] = {}
                    for sid, path, monitored, is_deleted, seriesfile_count, row_id, payload_raw in db_series_rows:
                        try:
                            db_by_id[int(sid)] = (
                                _normalize_path(path),
                                bool(monitored),
                                bool(is_deleted),
                                int(seriesfile_count or 0),
                                int(row_id),
                                _tag_id_set(payload_raw),
                            )
                        except Exception:
                            continue

                    db_episode_counts: dict[int, int] = {}
                    db_episode_file_counts: dict[int, int] = {}
                    grouped = (
                        session.query(
                            Series.sonarrid,
                            func.count(Episode.id),
                        )
                        .join(Season, Season.series_id == Series.id)
                        .join(Episode, Episode.season_id == Season.id)
                        .filter(
                            Series.instance_key == instance_key,
                            Series.sonarrid.isnot(None),
                            Series.is_deleted == False,  # noqa: E712
                            Episode.is_deleted == False,  # noqa: E712
                        )
                        .group_by(Series.sonarrid)
                        .all()
                    )
                    file_grouped = (
                        session.query(
                            Series.sonarrid,
                            func.count(Episode.id),
                        )
                        .join(Season, Season.series_id == Series.id)
                        .join(Episode, Episode.season_id == Season.id)
                        .filter(
                            Series.instance_key == instance_key,
                            Series.sonarrid.isnot(None),
                            Series.is_deleted == False,  # noqa: E712
                            Episode.is_deleted == False,  # noqa: E712
                            Episode.has_file == True,  # noqa: E712
                        )
                        .group_by(Series.sonarrid)
                        .all()
                    )
                    file_count_by_sid: dict[int, int] = {}
                    for sid, ep_file_count in file_grouped:
                        try:
                            file_count_by_sid[int(sid)] = int(ep_file_count or 0)
                        except Exception:
                            continue

                    for sid, ep_count in grouped:
                        try:
                            db_episode_counts[int(sid)] = int(ep_count or 0)
                            db_episode_file_counts[int(sid)] = int(file_count_by_sid.get(int(sid), 0))
                        except Exception:
                            continue

                    added_ids = set(api_by_id.keys()) - set(db_by_id.keys())
                    changed_ids: set[int] = set()
                    for sid, (db_path, db_monitored, db_is_deleted, db_seriesfile_count, _row_id, db_tags) in db_by_id.items():
                        item = api_by_id.get(sid)
                        if not item:
                            continue
                        api_path = _api_series_library_path(item)
                        api_monitored = _api_series_monitored(item)
                        api_total_episodes = _api_series_total_episode_count(item)
                        api_episode_file_count = _api_series_episode_file_count(item)
                        api_tags = _tag_id_set(item)
                        db_episode_count = int(db_episode_counts.get(sid, 0))
                        db_episode_file_count = int(db_episode_file_counts.get(sid, db_seriesfile_count))
                        if (
                            db_path != api_path
                            or db_monitored != api_monitored
                            or db_is_deleted
                            or (
                                api_total_episodes is not None
                                and db_episode_count != api_total_episodes
                            )
                            or (api_episode_file_count is not None and db_episode_file_count != api_episode_file_count)
                            or db_tags != api_tags
                        ):
                            changed_ids.add(sid)

                    if bool(getattr(settings, "SKIP_PLACEHOLDERS_WHEN_MONITORED", False)):
                        episode_mon_candidates = set(db_by_id.keys()) - changed_ids
                        # Snapshot under session, then release checkout before Sonarr GETs.
                        ep_mon_drift = _sonarr_episode_monitored_drift_series_ids(
                            session,
                            instance_key=instance_key,
                            base_url=instance["base_url"],
                            api_key=instance["api_key"],
                            candidate_series_ids=episode_mon_candidates,
                            release_session_after_snapshot=True,
                        )
                        session = get_session()
                        if ep_mon_drift:
                            changed_ids |= ep_mon_drift

                    if changed_ids:
                        n_path = n_mon = n_del = n_tot = n_file = n_tags = 0
                        for sid in changed_ids:
                            item = api_by_id.get(sid)
                            if not item:
                                continue
                            db_row = db_by_id.get(sid)
                            if not db_row:
                                continue
                            db_path, db_monitored, db_is_deleted, db_seriesfile_count, _, db_tags = db_row
                            api_path = _api_series_library_path(item)
                            api_monitored = _api_series_monitored(item)
                            api_total = _api_series_total_episode_count(item)
                            api_files = _api_series_episode_file_count(item)
                            api_tags = _tag_id_set(item)
                            db_ep = int(db_episode_counts.get(sid, 0))
                            db_files = int(db_episode_file_counts.get(sid, db_seriesfile_count))
                            hit_path = db_path != api_path
                            hit_mon = db_monitored != api_monitored
                            hit_del = bool(db_is_deleted)
                            hit_tot = api_total is not None and db_ep != api_total
                            hit_file = api_files is not None and db_files != api_files
                            hit_tags = db_tags != api_tags
                            if hit_path:
                                n_path += 1
                            if hit_mon:
                                n_mon += 1
                            if hit_del:
                                n_del += 1
                            if hit_tot:
                                n_tot += 1
                            if hit_file:
                                n_file += 1
                            if hit_tags:
                                n_tags += 1
                        logger.info(
                            f"Startup lite · {instance_key} · TV catalog diff · among changed={len(changed_ids)}: "
                            f"path={n_path} monitored={n_mon} series_row_deleted={n_del} "
                            f"total_episodes_vs_DB={n_tot} episode_files_vs_DB={n_file} tags={n_tags}",
                            extra={"emoji_type": "info"},
                        )

                    target_ids = set(added_ids) | set(changed_ids) | set(drift_ids) | set(removed_ids)
                    stats['path_drift_ids'] += len(drift_ids)
                    stats['series_catalog_removed'] += len(removed_ids)
                    stats['series_targeted'] += len(target_ids)
                    _log_startup_lite_sonarr_catalog_breakdown(
                        session,
                        instance_key=instance_key,
                        catalog_count=len(api_series),
                        api_by_id=api_by_id,
                        added_ids=added_ids,
                        changed_ids=changed_ids,
                        drift_ids=drift_ids,
                        removed_ids=removed_ids,
                        prep_elapsed_s=time.monotonic() - t0,
                    )
                    if target_ids:
                        sync_base = max(0, int(instance_total) - len(target_ids))

                        def _on_series_sync_progress(done: int, total: int) -> None:
                            synced = max(0, int(done or 0))
                            done_ref[0] = min(int(instance_total), sync_base + synced)
                            total_ref[0] = int(instance_total)
                            _emit_instance(
                                inst_idx,
                                "working",
                                done=done_ref[0],
                                total=total_ref[0],
                            )

                        # Targeted sync opens its own sessions; release this checkout first.
                        try:
                            session.commit()
                        except Exception:
                            pass
                        try:
                            session.close()
                        except Exception:
                            pass
                        session = None
                        sync_stats = sync_sonarr_series_by_ids(
                            target_ids,
                            base_url=instance['base_url'],
                            api_key=instance['api_key'],
                            instance_key=instance_key,
                            on_progress=_on_series_sync_progress,
                        )
                        session = get_session()
                        stats['targeted_sync_runs'] += 1
                        stats['series_seen'] += int(sync_stats.get('series_seen', 0) or 0)
                        stats['episodes_seen'] += int(sync_stats.get('episodes_seen', 0) or 0)
                        stats['series_marked_deleted'] += int(sync_stats.get('series_marked_deleted', 0) or 0)
                        logger.info(
                            f"Startup lite · {instance_key} · TV shows: "
                            f"{sync_stats.get('series_seen', 0)} series and "
                            f"{sync_stats.get('episodes_seen', 0)} episodes updated from Sonarr "
                            f"({sync_stats.get('series_created', 0)} new series, "
                            f"{sync_stats.get('series_marked_deleted', 0)} series removed here)",
                            extra={'emoji_type': 'info'},
                        )
                        raw_ep = sync_stats.get("touched_episode_row_ids")
                        series_row_ids = [
                            int(r[0])
                            for r in session.query(Series.id)
                            .filter(Series.instance_key == instance_key, Series.sonarrid.in_(list(target_ids)))
                            .all()
                        ]
                        touched_series_row_ids.update(series_row_ids)
                        if isinstance(raw_ep, list) and raw_ep:
                            touched_episode_row_ids.update(int(x) for x in raw_ep if x is not None)
                        elif series_row_ids:
                            episode_row_ids = [
                                int(r[0])
                                for r in session.query(Episode.id)
                                .join(Season, Episode.season_id == Season.id)
                                .filter(Season.series_id.in_(series_row_ids))
                                .all()
                            ]
                            touched_episode_row_ids.update(episode_row_ids)
                        seen = int(sync_stats.get("series_seen", 0) or 0) + int(
                            sync_stats.get("episodes_seen", 0) or 0
                        )
                        instance_done = seen if seen else len(target_ids)
                        instance_total = max(instance_total, instance_done)
                        done_ref[0] = instance_done
                        total_ref[0] = instance_total
                        _emit_instance(inst_idx, "working", done=instance_done, total=instance_total)
                    else:
                        instance_done = instance_total
                        done_ref[0] = instance_done
                        total_ref[0] = instance_total
                        _emit_instance(inst_idx, "working", done=instance_done, total=instance_total)

                row.last_history_checked_at = datetime.now(timezone.utc)
                row.updated_at = datetime.now(timezone.utc)
                session.add(row)
                session.commit()
                if hb_stop is not None:
                    hb_stop.set()
                    hb_stop = None
                final_done = max(instance_done, instance_total)
                final_total = max(final_done, instance_total)
                _emit_instance(inst_idx, "done", done=final_total, total=final_total)
            except Exception as e:
                if hb_stop is not None:
                    hb_stop.set()
                    hb_stop = None
                if session is not None:
                    try:
                        session.rollback()
                    except Exception:
                        pass
                    try:
                        session.close()
                    except Exception:
                        pass
                    session = None
                session = get_session()
                stats['instances_failed'] += 1
                logger.warning(
                    f"Startup lite snapshot sync failed for {instance_key}: {e}",
                    extra={'emoji_type': 'warning'},
                )
                _emit_instance(inst_idx, "failed", done=instance_done, total=instance_total)

        stats["movie_row_ids"] = sorted(touched_movie_row_ids)
        stats["series_row_ids"] = sorted(touched_series_row_ids)
        stats["episode_row_ids"] = sorted(touched_episode_row_ids)
        try:
            from services.source_of_truth.tag_placeholder_policy import (
                apply_arr_tag_placeholder_policies,
                collect_tag_policy_drift_row_ids,
                episode_row_ids_for_series_ids,
            )

            # Union drift so tags that landed via concurrent entity_reconcile (or other
            # syncs) still get Never/Pinned even when lite's touched set skipped them.
            instance_keys = [
                str(inst.get("instance_key") or "").strip().lower()
                for inst in instances
                if str(inst.get("instance_key") or "").strip()
            ]
            drift_movies, drift_series = collect_tag_policy_drift_row_ids(
                instance_keys=instance_keys or None,
            )
            movie_ids = sorted(set(stats["movie_row_ids"]) | set(drift_movies))
            series_ids = sorted(set(stats["series_row_ids"]) | set(drift_series))
            stats["tag_policy_drift_movie_ids"] = drift_movies
            stats["tag_policy_drift_series_ids"] = drift_series
            if drift_movies or drift_series:
                logger.info(
                    "Arr tag policy drift after lite: movies=%s series=%s",
                    len(drift_movies),
                    len(drift_series),
                    extra={"emoji_type": "info"},
                )
            stats["tag_policies"] = apply_arr_tag_placeholder_policies(
                movie_row_ids=movie_ids,
                series_row_ids=series_ids,
                follow_up_materialize=False,
            )
            # Stamp-only: fold policy-changed rows into lite determine/mat scopes
            # (especially drift titles that were not in the catalog touched set).
            tp = stats.get("tag_policies") if isinstance(stats.get("tag_policies"), dict) else {}
            changed_movies = [int(x) for x in (tp.get("movie_ids_changed") or []) if x is not None]
            changed_series = [int(x) for x in (tp.get("series_ids_changed") or []) if x is not None]
            if changed_movies:
                stats["movie_row_ids"] = sorted(set(stats["movie_row_ids"]) | set(changed_movies))
            if changed_series:
                stats["series_row_ids"] = sorted(set(stats["series_row_ids"]) | set(changed_series))
                extra_eps = episode_row_ids_for_series_ids(changed_series)
                if extra_eps:
                    stats["episode_row_ids"] = sorted(set(stats["episode_row_ids"]) | set(extra_eps))
        except Exception as tag_exc:
            logger.warning(
                f"Arr tag placeholder policies failed after lite snapshot: {tag_exc}",
                extra={"emoji_type": "warning"},
                exc_info=True,
            )
            stats["tag_policies"] = {"ok": False, "error": str(tag_exc)}
        return stats
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def _resolve_startup_sync_mode(
    instances: list[dict],
    *,
    require_first_full: bool = False,
) -> str:
    from services.source_of_truth.boot_sync import resolve_boot_sync_mode

    mode, _detail = resolve_boot_sync_mode(instances, require_first_full=require_first_full)
    return mode


def _log_boot_placeholder_disk_guidance(*, lead: str) -> None:
    """Info tip when boot did not run a full sync (stubs on disk are not healed)."""
    logger.info(
        f"{lead} "
        "Missing placeholder files on disk are not recreated unless a full sync runs "
        "(full sync was not overdue, so it did not run on this boot). "
        "For a few titles, use Library → refresh that movie/series; "
        "for a large wipe, use Activity → Tasks → Run full sync.",
        extra={"emoji_type": "info"},
    )


def _enqueue_startup_request_nfo_backfill() -> dict[str, object]:
    """One-time REQUEST status NFO backfill after boot sync (non-fatal)."""
    try:
        from services.source_of_truth.status_reconciler import enqueue_request_status_nfo_backfill

        request_nfo_backfill_stats = enqueue_request_status_nfo_backfill()
        if request_nfo_backfill_stats.get("skipped"):
            logger.debug(
                f"REQUEST NFO backfill skipped: {request_nfo_backfill_stats.get('reason', '')}",
                extra={"emoji_type": "debug"},
            )
        elif request_nfo_backfill_stats.get("ok") and int(request_nfo_backfill_stats.get("placeholder_count") or 0) > 0:
            logger.info(
                "Startup · REQUEST status NFO backfill queued · "
                f"placeholders={request_nfo_backfill_stats.get('placeholder_count')} · "
                f"jobs_created={request_nfo_backfill_stats.get('jobs_created', 0)} · "
                f"jobs_updated={request_nfo_backfill_stats.get('jobs_updated', 0)}",
                extra={"emoji_type": "info"},
            )
        elif request_nfo_backfill_stats.get("ok"):
            logger.debug(
                "Startup · REQUEST status NFO backfill: no matching placeholders",
                extra={"emoji_type": "debug"},
            )
        else:
            logger.warning(
                f"Startup · REQUEST status NFO backfill enqueue issue: {request_nfo_backfill_stats}",
                extra={"emoji_type": "warning"},
            )
        return request_nfo_backfill_stats
    except Exception as exc:
        logger.warning(
            f"Startup · REQUEST status NFO backfill failed (non-fatal): {exc}",
            extra={"emoji_type": "warning"},
            exc_info=True,
        )
        return {"ok": False, "error": str(exc)}


def run_startup_source_of_truth(*, require_first_full: bool = False) -> dict:
    """Execute configured startup fullsyncs, filesystem scan, determine, and materialize."""
    settings.REFRESH_TRIGGER_SUPPRESSED = True
    try:
        try:
            from services.source_of_truth.arr_instance_reconcile import tombstone_unconfigured_arr_rows

            detach_stats = tombstone_unconfigured_arr_rows(str(getattr(settings, 'ARR_INSTANCES_JSON', '') or ''))
            if any(
                int(detach_stats.get(key) or 0)
                for key in ('movies_tombstoned', 'series_tombstoned', 'seasons_tombstoned', 'episodes_tombstoned')
            ):
                logger.info(
                    f'Startup: tombstoned DB rows for instance keys not in ARR_INSTANCES_JSON: '
                    f"movies={detach_stats.get('movies_tombstoned')} series={detach_stats.get('series_tombstoned')} "
                    f"seasons={detach_stats.get('seasons_tombstoned')} episodes={detach_stats.get('episodes_tombstoned')}",
                    extra={'emoji_type': 'info'},
                )
        except Exception as exc:
            logger.warning(
                f'Startup ARR instance-key tombstone pass failed (non-fatal): {exc}',
                extra={'emoji_type': 'warning'},
            )

        from services.startup_sync_activity import record_startup_sync_progress
        from services.source_of_truth.boot_sync import resolve_boot_sync_mode

        run_ids: list[str] = []
        instances = _configured_arr_instances()
        selected_mode, boot_decision = resolve_boot_sync_mode(
            instances,
            require_first_full=require_first_full,
        )
        startup_sync_stats: dict = {}
        determination_stats: dict = {}
        materialization_stats: dict = {}
        startup_task_run_id: int | None = None
        phases = None

        if selected_mode == "off":
            _log_boot_placeholder_disk_guidance(
                lead="Boot sync skipped: no overdue full/lite/calendar.",
            )
            return {
                "ran": False,
                "startup_sync_mode": "off",
                "boot_decision": boot_decision,
                "skipped": True,
                "reason": "boot_chose_off",
            }

        logger.info(
            f"Startup sync mode selected: {selected_mode} (configured_instances={len(instances)})",
            extra={'emoji_type': 'info'},
        )
        started_at = datetime.now(timezone.utc)

        # Lite / calendar boot reuse scheduled pipelines so Tasks get the same live phase bars.
        if selected_mode in {"lite", "calendar"}:
            from services.source_of_truth.scheduled_sync import (
                run_calendar_only_maintenance,
                run_lite_sync,
            )
            from services.source_of_truth.scheduler import reschedule_task_after_completion

            lite_out: dict = {}
            calendar_out: dict = {}
            if selected_mode == "lite":
                lite_out = run_lite_sync(trigger="startup")
                lite_skipped = bool(lite_out.get("skipped") or lite_out.get("cancelled"))
                if not lite_skipped:
                    reschedule_task_after_completion("lite_sync")
                if boot_decision.get("also_run_calendar"):
                    calendar_out = run_calendar_only_maintenance(trigger="startup")
                    if not bool(calendar_out.get("skipped")):
                        reschedule_task_after_completion("calendar_sync")
            else:
                calendar_out = run_calendar_only_maintenance(trigger="startup")
                if not bool(calendar_out.get("skipped")):
                    reschedule_task_after_completion("calendar_sync")

            request_nfo_backfill_stats = _enqueue_startup_request_nfo_backfill()
            determination_stats = (
                lite_out.get("determination") if isinstance(lite_out.get("determination"), dict) else {}
            )
            materialization_stats = (
                lite_out.get("materialization") if isinstance(lite_out.get("materialization"), dict) else {}
            )
            try:
                from services.activity_markers import record_startup_source_of_truth_activity

                record_startup_source_of_truth_activity(
                    mode=selected_mode,
                    started_at=started_at,
                    completed_at=datetime.now(timezone.utc),
                    determination=determination_stats or None,
                    materialization=materialization_stats or None,
                )
            except Exception:
                logger.debug(
                    "Startup activity marker persistence skipped",
                    extra={"emoji_type": "debug"},
                    exc_info=True,
                )
            ran = False
            if selected_mode == "lite":
                ran = not bool(lite_out.get("skipped") or lite_out.get("cancelled"))
            else:
                ran = not bool(calendar_out.get("skipped"))
            if selected_mode == "lite" and boot_decision.get("also_run_calendar"):
                guidance_lead = "Boot completed lite + calendar sync (full sync did not run)."
            elif selected_mode == "lite":
                guidance_lead = "Boot completed lite sync (full sync did not run)."
            else:
                guidance_lead = "Boot completed calendar sync (full sync did not run)."
            _log_boot_placeholder_disk_guidance(lead=guidance_lead)
            return {
                "ran": ran,
                "startup_sync_mode": selected_mode,
                "boot_decision": boot_decision,
                "fullsync_ran": False,
                "request_nfo_backfill": request_nfo_backfill_stats,
                "primer": {"skipped": True, "reason": "deprecated"},
                "status_reconcile": {"skipped": True, "reason": "deprecated"},
                "lite_sync": lite_out or None,
                "calendar_sync": calendar_out or None,
                **(lite_out if selected_mode == "lite" else calendar_out),
            }

        from services.task_run_history import begin_task_run
        from services.task_run_phases import (
            TaskRunPhaseTracker,
            metrics_from_pipeline,
        )
        from services.task_live_progress import STARTUP_FULL_SYNC_CORE_PHASES, seed_sync_live_phases

        from services.source_of_truth.sync_coordinator import (
            acquire_pipeline_blocking,
            end_full_sync,
            release_pipeline,
            try_begin_full_sync,
        )
        _startup_full_coord = True

        if not try_begin_full_sync():
            logger.warning(
                "Startup full sync skipped: another full sync is already active",
                extra={"emoji_type": "warning"},
            )
            return {
                "ok": False,
                "skipped": True,
                "reason": "full_sync_in_progress",
                "mode": selected_mode,
            }

        startup_task_run_id = begin_task_run(task_key="full_sync", trigger="startup")
        try:
            seed_sync_live_phases(
                int(startup_task_run_id),
                kind="full_sync",
                label="Full sync",
                phase_defs=STARTUP_FULL_SYNC_CORE_PHASES,
            )
        except Exception as live_exc:
            logger.debug("startup full live seed skipped: %s", live_exc, extra={"emoji_type": "debug"})
        phases = TaskRunPhaseTracker(int(startup_task_run_id), started_at=started_at)

        def _emit_startup_progress(**kwargs) -> None:
            if startup_task_run_id is not None:
                from services.source_of_truth.scheduled_sync import record_task_sync_progress

                record_task_sync_progress(
                    task_run_id=startup_task_run_id,
                    mode=selected_mode,
                    started_at=started_at,
                    **kwargs,
                )
            else:
                record_startup_sync_progress(mode=selected_mode, started_at=started_at, **kwargs)

        phases.begin("arr_sync", "ARR catalog sync")
        startup_sync_stats = _run_startup_full_for_instances(instances, run_ids)
        arr_done = (
            int(startup_sync_stats.get("movies_seen") or 0)
            + int(startup_sync_stats.get("series_seen") or 0)
            + int(startup_sync_stats.get("episodes_seen") or 0)
        )
        phases.end(
            "arr_sync",
            metrics=[
                {"label": "Movies seen", "value": int(startup_sync_stats.get("movies_seen") or 0)},
                {"label": "Series seen", "value": int(startup_sync_stats.get("series_seen") or 0)},
                {"label": "Episodes seen", "value": int(startup_sync_stats.get("episodes_seen") or 0)},
                {
                    "label": "Instances",
                    "value": (
                        f"{int(startup_sync_stats.get('succeeded') or 0)}/"
                        f"{int(startup_sync_stats.get('instances') or 0)} ok"
                    ),
                },
            ],
            done=arr_done,
            total=arr_done,
            unit_label="titles",
        )

        _emit_startup_progress(
            # Not determination yet: next steps are full-tree FS scan + placeholder reconcile (+ calendar refresh).
            current_phase="fs_scan",
            startup_sync_stats=startup_sync_stats,
            determination_stats=None,
            materialization_stats=None,
        )

        phases.begin("fs_scan", "Filesystem scan")
        scan_run_id = run_ids[0] if run_ids else f'fullsync:startup:{int(time.time())}'
        scan_result = scan_once_if_needed(scan_run_id, prefer_incremental=True)
        if isinstance(scan_result, tuple):
            scan_count, scan_info = scan_result
        else:
            scan_count, scan_info = scan_result, {'reason': 'ok'}

        phase_started = time.monotonic()
        reconcile_stats = run_placeholder_link_reconcile()
        logger.info(
            f"Startup phase complete: placeholder_reconcile elapsed_s={time.monotonic() - phase_started:.1f}",
            extra={'emoji_type': 'info'},
        )
        phases.end(
            "fs_scan",
            metrics=metrics_from_pipeline(
                {"scan": {"count": scan_count, "info": scan_info}, "reconcile": reconcile_stats}
            ).get("fs_scan"),
            done=int(scan_count or 0),
            total=int(scan_count or 0),
            unit_label="files",
        )

        phase_started = time.monotonic()
        calendar_date_refresh_stats = run_calendar_date_refresh()
        logger.info(
            f"Startup phase complete: calendar_date_refresh elapsed_s={time.monotonic() - phase_started:.1f}",
            extra={'emoji_type': 'info'},
        )
        phase_started = time.monotonic()
        _emit_startup_progress(
            current_phase='determination',
            startup_sync_stats=startup_sync_stats,
            determination_stats=None,
            materialization_stats=None,
        )
        phases.begin("determination", "Status determination")
        determination_stats = run_determination_pass()
        logger.info(
            f"Startup phase complete: determination elapsed_s={time.monotonic() - phase_started:.1f}",
            extra={'emoji_type': 'info'},
        )
        det_done = int(determination_stats.get("movies_total") or 0) + int(
            determination_stats.get("episodes_total") or 0
        )
        phases.end(
            "determination",
            metrics=metrics_from_pipeline({"determination": determination_stats}).get("determination"),
            done=det_done,
            total=det_done,
            unit_label="rows",
        )
        _emit_startup_progress(
            current_phase='materialization',
            startup_sync_stats=startup_sync_stats,
            determination_stats=determination_stats,
            materialization_stats=None,
        )
        # Primer phase removed to accelerate startup and simplify sync pipeline.
        primer_stats = {"skipped": True, "reason": "deprecated"}
        phase_started = time.monotonic()
        phases.begin("materialization", "Placeholder materialization")

        def _on_startup_mat_progress(done: int, total: int, stats=None) -> None:
            mat_stats = stats if isinstance(stats, dict) else {}
            phases.progress(
                "materialization",
                done=int(done or 0),
                total=max(int(total or 0), 1),
                unit_label="entities",
                metrics=metrics_from_pipeline({"materialization": mat_stats}).get("materialization"),
            )

        acquire_pipeline_blocking()
        try:
            materialization_stats = run_materialization_pass(on_progress=_on_startup_mat_progress)
        finally:
            release_pipeline()
        try:
            from services.source_of_truth.tv_density_rematerialize import (
                clear_tv_density_rematerialize_pending,
                is_tv_density_rematerialize_pending,
            )

            if is_tv_density_rematerialize_pending():
                clear_tv_density_rematerialize_pending()
                materialization_stats = dict(materialization_stats or {})
                materialization_stats["tv_density_rematerialize_pending_cleared"] = True
                logger.info(
                    "Cleared TV density rematerialize pending after startup full materialization",
                    extra={"emoji_type": "info"},
                )
        except Exception as dens_exc:
            logger.warning(
                f"Could not clear TV density rematerialize pending after startup: {dens_exc}",
                extra={"emoji_type": "warning"},
            )
        try:
            from services.source_of_truth.calendar_lifecycle_rematerialize import (
                clear_calendar_lifecycle_rematerialize_pending,
                is_calendar_lifecycle_rematerialize_pending,
            )

            if is_calendar_lifecycle_rematerialize_pending():
                clear_calendar_lifecycle_rematerialize_pending()
                materialization_stats = dict(materialization_stats or {})
                materialization_stats["calendar_lifecycle_rematerialize_pending_cleared"] = True
                logger.info(
                    "Cleared calendar lifecycle rematerialize pending after startup full materialization",
                    extra={"emoji_type": "info"},
                )
        except Exception as cal_exc:
            logger.warning(
                f"Could not clear calendar lifecycle rematerialize pending after startup: {cal_exc}",
                extra={"emoji_type": "warning"},
            )
        from services.source_of_truth.tag_placeholder_policy import merge_tag_policy_materialization_into

        materialization_stats = merge_tag_policy_materialization_into(
            materialization_stats,
            startup_sync_stats.get("tag_policies") if isinstance(startup_sync_stats, dict) else None,
        )
        logger.info(
            f"Startup phase complete: materialization elapsed_s={time.monotonic() - phase_started:.1f}",
            extra={'emoji_type': 'info'},
        )
        mat_done = (
            int(materialization_stats.get("created") or 0)
            + int(materialization_stats.get("deleted") or 0)
            + int(materialization_stats.get("noop") or 0)
            + int(materialization_stats.get("errors") or 0)
        )
        phases.end(
            "materialization",
            metrics=metrics_from_pipeline({"materialization": materialization_stats}).get("materialization"),
            done=mat_done,
            total=mat_done,
            unit_label="placeholders",
        )

        request_nfo_backfill_stats = _enqueue_startup_request_nfo_backfill()

        _emit_startup_progress(
            current_phase='complete',
            startup_sync_stats=startup_sync_stats,
            determination_stats=determination_stats,
            materialization_stats=materialization_stats,
            completed_at=datetime.now(timezone.utc),
        )
        phases.begin("calendar", "Calendar status")
        phase_started = time.monotonic()
        calendar_stats = run_calendar_phase()
        logger.info(
            f"Startup phase complete: calendar elapsed_s={time.monotonic() - phase_started:.1f}",
            extra={'emoji_type': 'info'},
        )
        phase_started = time.monotonic()
        orphan_placeholder_stats = run_orphan_placeholder_cleanup()
        logger.info(
            f"Startup phase complete: orphan_placeholder_cleanup elapsed_s={time.monotonic() - phase_started:.1f}",
            extra={'emoji_type': 'info'},
        )
        cal_done = 0
        if isinstance(calendar_stats, dict):
            cal_done = int(
                calendar_stats.get("updated")
                or calendar_stats.get("changed")
                or calendar_stats.get("status_applied")
                or 0
            )
        phases.end(
            "calendar",
            metrics=metrics_from_pipeline({"calendar": calendar_stats or {}}).get("calendar"),
            done=cal_done,
            total=cal_done,
            unit_label="updates",
        )
        status_reconcile_stats = {"skipped": True, "reason": "deprecated"}

        result = {
            'ran': True,
            'startup_sync_mode': selected_mode,
            'boot_decision': boot_decision,
            'fullsync_ran': selected_mode == 'full' and bool(run_ids),
            'startup_sync': startup_sync_stats,
            'run_ids': run_ids,
            'scan': {
                'count': scan_count,
                'info': scan_info,
            },
            'reconcile': reconcile_stats,
            'calendar_date_refresh': calendar_date_refresh_stats,
            'determination': determination_stats,
            'primer': primer_stats,
            'materialization': materialization_stats,
            'calendar': calendar_stats,
            'orphan_placeholders': orphan_placeholder_stats,
            'status_reconcile': status_reconcile_stats,
            'request_nfo_backfill': request_nfo_backfill_stats,
        }
        try:
            from services.activity_markers import record_startup_source_of_truth_activity

            record_startup_source_of_truth_activity(
                mode=selected_mode,
                started_at=started_at,
                completed_at=datetime.now(timezone.utc),
                determination=determination_stats if isinstance(determination_stats, dict) else None,
                materialization=materialization_stats if isinstance(materialization_stats, dict) else None,
            )
        except Exception:
            logger.debug(
                "Startup activity marker persistence skipped",
                extra={'emoji_type': 'debug'},
                exc_info=True,
            )
        if startup_task_run_id is not None:
            from services.task_run_history import finish_task_run

            finish_task_run(startup_task_run_id, status="done", summary=result)
        # Advance schedules so boot catch-up does not re-fire after a successful startup.
        # Startup full subsumes lite.
        from services.source_of_truth.scheduler import reschedule_after_full_sync_success

        reschedule_after_full_sync_success()
        try:
            from services.source_of_truth.sync_coordinator import end_full_sync as _end_fs

            _end_fs()
        except Exception:
            pass
        return result
    except Exception as exc:
        try:
            from services.source_of_truth.sync_coordinator import end_full_sync as _end_fs

            _end_fs()
        except Exception:
            pass
        try:
            if phases is not None:
                for key in list(phases._open.keys()):
                    phases.end(key, failed=True, status="failed")
        except Exception:
            pass
        try:
            from services.startup_sync_activity import record_startup_sync_progress

            if startup_task_run_id is not None:
                from services.source_of_truth.scheduled_sync import record_task_sync_progress

                record_task_sync_progress(
                    task_run_id=startup_task_run_id,
                    mode=str(selected_mode if "selected_mode" in locals() else "full"),
                    started_at=started_at if 'started_at' in locals() else datetime.now(timezone.utc),
                    current_phase='failed',
                    startup_sync_stats=startup_sync_stats if 'startup_sync_stats' in locals() else None,
                    determination_stats=determination_stats if 'determination_stats' in locals() else None,
                    materialization_stats=materialization_stats if 'materialization_stats' in locals() else None,
                    completed_at=datetime.now(timezone.utc),
                    failed=True,
                    error_message=str(exc),
                )
            else:
                record_startup_sync_progress(
                    mode=str(selected_mode if "selected_mode" in locals() else "full"),
                    started_at=started_at if 'started_at' in locals() else datetime.now(timezone.utc),
                    current_phase='failed',
                    startup_sync_stats=startup_sync_stats if 'startup_sync_stats' in locals() else None,
                    determination_stats=determination_stats if 'determination_stats' in locals() else None,
                    materialization_stats=materialization_stats if 'materialization_stats' in locals() else None,
                    completed_at=datetime.now(timezone.utc),
                    failed=True,
                    error_message=str(exc),
                )
        except Exception:
            pass
        if "startup_task_run_id" in locals() and startup_task_run_id is not None:
            try:
                from services.task_run_history import finish_task_run

                finish_task_run(
                    startup_task_run_id,
                    status="failed",
                    summary=result if "result" in locals() else None,
                    error_message=str(exc),
                )
            except Exception:
                pass
        raise
    finally:
        settings.REFRESH_TRIGGER_SUPPRESSED = False
