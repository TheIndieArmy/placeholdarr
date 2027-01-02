"""Revert placeholder overlay sidecars for one overlay recipe (Phase 7)."""

from __future__ import annotations

import glob
import os
import shutil
import uuid
from datetime import datetime, timezone
from typing import Any

from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import Job, Movie, OverlayRecipe, Placeholder, Series
from services.source_of_truth.real_art_reconciler import _REAL_ART_BATCH_SIZE

PLACEHOLDER_ART_REVERT_JOB_TYPE = "placeholder_art_revert"


def _recipe_wants_coming_soon(recipe: OverlayRecipe) -> bool:
    return str(recipe.variant or "default").strip().lower() == "coming_soon"


def collect_placeholder_ids_for_recipe_revert(
    session,
    recipe: OverlayRecipe,
    attachments: list[Any],
) -> list[int]:
    from services.placeholder_overlay_recipe import (
        _bulk_placeholder_entity_maps,
        _placeholder_slot_media_type,
        attachment_matches_folder,
        filter_placeholder_ids_for_recipe_attachments,
        placeholder_folder_for_art,
    )
    from services.source_of_truth.placeholder_art_reconciler import collect_coming_soon_placeholder_ids

    media = str(recipe.media_type or "movie").strip().lower()
    want_cs = _recipe_wants_coming_soon(recipe)
    rows = session.query(Placeholder).filter(Placeholder.has_placeholder == True).all()  # noqa: E712
    if not rows:
        return []

    coming_soon_ids = set(collect_coming_soon_placeholder_ids(session))
    entity_maps = _bulk_placeholder_entity_maps(session, rows)
    movies = entity_maps.get("movies") or {}
    series_by_id = entity_maps.get("series_by_id") or {}
    episodes = entity_maps.get("episodes") or {}

    candidates: list[int] = []
    for ph in rows:
        slot = _placeholder_slot_media_type(ph)
        if media == "movie" and slot != "movie":
            continue
        if media == "tv" and slot != "tv":
            continue
        if media == "episode" and slot != "episode":
            continue
        is_cs = int(ph.id) in coming_soon_ids
        if bool(is_cs) != want_cs:
            continue

        movie = movies.get(int(ph.movie_id)) if getattr(ph, "movie_id", None) else None
        series = None
        if getattr(ph, "series_id", None):
            series = series_by_id.get(int(ph.series_id))
        elif getattr(ph, "episode_id", None):
            from services.placeholder_overlay_recipe import _series_for_placeholder

            series = _series_for_placeholder(
                ph,
                episodes=episodes,
                series_by_id=series_by_id,
                session=session,
                season_by_id=entity_maps.get("season_by_id") or {},
            )
        folder = placeholder_folder_for_art(ph, movie=movie, series=series)
        if not folder:
            continue
        if not any(attachment_matches_folder(att, folder) for att in attachments):
            continue
        candidates.append(int(ph.id))

    return filter_placeholder_ids_for_recipe_attachments(session, candidates, attachments)


def _restore_sidecar_from_grid(composited_path: str, grid_path: str, *, meta_key: str) -> str:
    from services.placeholder_poster_art import (
        _apply_art_file_permissions,
        _meta_path_for_output,
        _normalize_art_url,
        _output_entry,
        _poster_on_disk_is_composited,
        _read_meta,
        _write_meta,
    )

    if not os.path.isfile(composited_path) or not _poster_on_disk_is_composited(composited_path):
        return "skipped"
    if not os.path.isfile(grid_path):
        return "no_clean_source"
    shutil.copy2(grid_path, composited_path)
    meta_path = _meta_path_for_output(composited_path)
    meta = _read_meta(meta_path) or {}
    entry = _output_entry(meta, meta_key, legacy_source_url=str(meta.get("source_url") or ""))
    src = _normalize_art_url(
        (entry or {}).get("preferred_source_url") or (entry or {}).get("source_url") or ""
    )
    _write_meta(
        meta_path,
        mode="off",
        meta_key=meta_key,
        source_url=src,
        output_basename=os.path.basename(composited_path),
    )
    _apply_art_file_permissions(composited_path)
    return "reverted"


def _revert_placeholder_movie(session, ph: Placeholder, movie: Movie) -> str:
    from services.placeholder_poster_art import POSTER_GRID_JPEG, POSTER_JPEG, POSTER_META_KEY_MOVIE
    from services.placeholder_overlay_recipe import placeholder_folder_for_art

    folder = placeholder_folder_for_art(ph, movie=movie)
    if not folder:
        return "skipped"
    poster = os.path.join(folder, POSTER_JPEG)
    grid = os.path.join(folder, POSTER_GRID_JPEG)
    return _restore_sidecar_from_grid(poster, grid, meta_key=POSTER_META_KEY_MOVIE)


def _revert_placeholder_tv(
    session,
    ph: Placeholder,
    series: Series,
    *,
    seasons: list[Any] | None = None,
) -> str:
    from services.placeholder_poster_art import (
        POSTER_GRID_JPEG,
        POSTER_JPEG,
        POSTER_META_KEY_MOVIE,
        SEASON_POSTER_GLOB,
        SERIES_FOLDER_JPEG,
        _poster_on_disk_is_composited,
        _season_poster_meta_key,
        season_poster_filename,
    )
    from services.placeholder_overlay_recipe import placeholder_folder_for_art
    from services.postgres.models import Season

    folder = placeholder_folder_for_art(ph, series=series)
    if not folder:
        return "skipped"
    grid = os.path.join(folder, POSTER_GRID_JPEG)
    outcomes: list[str] = []
    for fname, meta_key in (
        (SERIES_FOLDER_JPEG, "series_poster"),
        (POSTER_JPEG, POSTER_META_KEY_MOVIE),
    ):
        path = os.path.join(folder, fname)
        outcomes.append(_restore_sidecar_from_grid(path, grid, meta_key=meta_key))

    clean_series = grid if os.path.isfile(grid) else os.path.join(folder, POSTER_JPEG)
    season_rows = seasons
    if season_rows is None:
        season_rows = session.query(Season).filter(Season.series_id == int(series.id)).all()
    for season in season_rows:
        sn = int(season.season_number or 0)
        spath = os.path.join(folder, season_poster_filename(sn))
        if not os.path.isfile(spath) or not _poster_on_disk_is_composited(spath):
            continue
        if os.path.isfile(clean_series):
            shutil.copy2(clean_series, spath)
            from services.placeholder_poster_art import (
                _apply_art_file_permissions,
                _meta_path_for_output,
                _write_meta,
            )

            _write_meta(
                _meta_path_for_output(spath),
                mode="off",
                meta_key=_season_poster_meta_key(sn),
                source_url="",
                output_basename=os.path.basename(spath),
            )
            _apply_art_file_permissions(spath)
            outcomes.append("reverted")
    for path in glob.glob(os.path.join(folder, SEASON_POSTER_GLOB)):
        if not _poster_on_disk_is_composited(path) or not os.path.isfile(clean_series):
            continue
        sn_match = os.path.basename(path)
        try:
            sn = int(sn_match.split("-")[0].replace("season", ""))
        except (ValueError, TypeError):
            sn = 0
        outcomes.append(
            _restore_sidecar_from_grid(
                path,
                clean_series,
                meta_key=_season_poster_meta_key(sn),
            )
        )
    if "reverted" in outcomes:
        return "reverted"
    if all(x == "skipped" for x in outcomes):
        return "skipped"
    return "no_clean_source"


def _revert_placeholder_episode(
    session,
    ph: Placeholder,
    episode: Any,
    series: Series | None,
    *,
    season: Any | None = None,
) -> str:
    from services.placeholder_poster_art import (
        POSTER_GRID_JPEG,
        episode_thumb_filename,
        episode_thumb_meta_key,
        save_raw_poster_from_url,
        _apply_art_file_permissions,
        _episode_thumb_candidates,
        _episode_thumb_stored_priority,
        _meta_path_for_output,
        _output_entry,
        _poster_on_disk_is_composited,
        _read_meta,
        _write_meta,
    )
    from services.poster_overlay import normalize_poster_url

    media_path = str(getattr(ph, "path", "") or "").strip()
    if not media_path:
        return "skipped"
    folder = os.path.dirname(os.path.abspath(media_path))
    thumb_name = episode_thumb_filename(media_path)
    thumb_path = os.path.join(folder, thumb_name)
    if not os.path.isfile(thumb_path) or not _poster_on_disk_is_composited(thumb_path):
        return "skipped"
    meta_key = episode_thumb_meta_key(thumb_name)
    grid_path = os.path.join(folder, POSTER_GRID_JPEG)
    if os.path.isfile(grid_path):
        shutil.copy2(grid_path, thumb_path)
        _write_meta(
            _meta_path_for_output(thumb_path),
            mode="off",
            meta_key=meta_key,
            source_url="",
            output_basename=os.path.basename(thumb_path),
        )
        _apply_art_file_permissions(thumb_path)
        return "reverted"

    if season is None and session is not None and getattr(episode, "season_id", None):
        from services.postgres.models import Season

        season = session.query(Season).filter(Season.id == int(episode.season_id)).first()
    candidates = _episode_thumb_candidates(episode, series, season=season)
    meta = _read_meta(_meta_path_for_output(thumb_path)) or {}
    slot = _output_entry(meta, meta_key, legacy_source_url=str(meta.get("source_url") or ""))
    start_idx = _episode_thumb_stored_priority(slot, candidates)
    if start_idx is None:
        start_idx = 0
    for url, kind in candidates[start_idx:]:
        normalized = normalize_poster_url(url) or str(url or "").strip()
        if not normalized:
            continue
        if save_raw_poster_from_url(normalized, thumb_path, landscape=True):
            _write_meta(
                _meta_path_for_output(thumb_path),
                mode="off",
                meta_key=meta_key,
                source_url=normalized,
                output_basename=thumb_name,
                source_kind=kind,
            )
            _apply_art_file_permissions(thumb_path)
            return "reverted"
    return "failed"


def _load_revert_work_items(session, pids: list[int]) -> list[dict[str, Any]]:
    from services.placeholder_overlay_recipe import _bulk_placeholder_entity_maps, _series_for_placeholder
    from services.postgres.models import Season

    if not pids:
        return []
    rows = session.query(Placeholder).filter(Placeholder.id.in_(pids)).all()
    by_id = {int(r.id): r for r in rows}
    ordered = [by_id[pid] for pid in pids if pid in by_id]
    entity_maps = _bulk_placeholder_entity_maps(session, ordered)
    movies = entity_maps.get("movies") or {}
    series_by_id = entity_maps.get("series_by_id") or {}
    episodes = entity_maps.get("episodes") or {}

    series_ids: set[int] = set()
    for ph in ordered:
        if getattr(ph, "series_id", None):
            series_ids.add(int(ph.series_id))
        elif getattr(ph, "episode_id", None):
            ep = episodes.get(int(ph.episode_id))
            if ep is not None and getattr(ep, "series_id", None):
                series_ids.add(int(ep.series_id))
    seasons_by_series: dict[int, list[Any]] = {}
    if series_ids:
        for row in session.query(Season).filter(Season.series_id.in_(series_ids)).all():
            seasons_by_series.setdefault(int(row.series_id), []).append(row)

    season_by_episode_id: dict[int, Any] = {}
    season_ids: set[int] = set()
    for ph in ordered:
        if not getattr(ph, "episode_id", None):
            continue
        ep = episodes.get(int(ph.episode_id))
        if ep is not None and getattr(ep, "season_id", None):
            season_ids.add(int(ep.season_id))
    if season_ids:
        season_rows = {int(s.id): s for s in session.query(Season).filter(Season.id.in_(season_ids)).all()}
        for ph in ordered:
            if not getattr(ph, "episode_id", None):
                continue
            ep = episodes.get(int(ph.episode_id))
            if ep is not None and getattr(ep, "season_id", None):
                s = season_rows.get(int(ep.season_id))
                if s is not None:
                    season_by_episode_id[int(ep.id)] = s

    items: list[dict[str, Any]] = []
    for ph in ordered:
        pid = int(ph.id)
        movie = movies.get(int(ph.movie_id)) if getattr(ph, "movie_id", None) else None
        series = series_by_id.get(int(ph.series_id)) if getattr(ph, "series_id", None) else None
        episode = episodes.get(int(ph.episode_id)) if getattr(ph, "episode_id", None) else None
        if episode is not None and series is None:
            series = _series_for_placeholder(
                ph, episodes=episodes, series_by_id=series_by_id, session=session
            )
        tv_seasons = seasons_by_series.get(int(series.id), []) if series is not None else []
        items.append(
            {
                "placeholder_id": pid,
                "ph": ph,
                "movie": movie,
                "series": series,
                "episode": episode,
                "season": season_by_episode_id.get(int(episode.id)) if episode is not None else None,
                "tv_seasons": tv_seasons,
            }
        )
    return items


def _revert_loaded_placeholder(work: dict[str, Any]) -> dict[str, Any]:
    ph = work["ph"]
    placeholder_id = int(work["placeholder_id"])
    movie = work.get("movie")
    series = work.get("series")
    episode = work.get("episode")

    status = "skipped"
    refresh_movie = None
    refresh_series = None
    if movie is not None:
        status = _revert_placeholder_movie(None, ph, movie)
        if status == "reverted":
            refresh_movie = movie
    elif episode is not None:
        status = _revert_placeholder_episode(
            None, ph, episode, series, season=work.get("season")
        )
        if status == "reverted" and series is not None:
            refresh_series = series
    elif series is not None:
        status = _revert_placeholder_tv(None, ph, series, seasons=work.get("tv_seasons") or [])
        if status == "reverted":
            refresh_series = series

    return {
        "ok": True,
        "status": status,
        "placeholder_id": placeholder_id,
        "refresh_movie": refresh_movie,
        "refresh_series": refresh_series,
    }


def revert_one_placeholder_sidecar(session, placeholder_id: int) -> dict[str, Any]:
    from services.placeholder_overlay_recipe import _bulk_placeholder_entity_maps, _series_for_placeholder

    ph = session.query(Placeholder).filter(Placeholder.id == int(placeholder_id)).first()
    if ph is None:
        return {"ok": False, "reason": "not_found"}
    entity_maps = _bulk_placeholder_entity_maps(session, [ph])
    movies = entity_maps.get("movies") or {}
    series_by_id = entity_maps.get("series_by_id") or {}
    episodes = entity_maps.get("episodes") or {}

    status = "skipped"
    refresh_movie = None
    refresh_series = None
    movie = movies.get(int(ph.movie_id)) if getattr(ph, "movie_id", None) else None
    if movie is not None:
        status = _revert_placeholder_movie(session, ph, movie)
        if status == "reverted":
            refresh_movie = movie
        return {
            "ok": True,
            "status": status,
            "placeholder_id": int(placeholder_id),
            "refresh_movie": refresh_movie,
            "refresh_series": None,
        }

    series = series_by_id.get(int(ph.series_id)) if getattr(ph, "series_id", None) else None
    episode = episodes.get(int(ph.episode_id)) if getattr(ph, "episode_id", None) else None
    if episode is not None:
        if series is None:
            series = _series_for_placeholder(
                ph, episodes=episodes, series_by_id=series_by_id, session=session
            )
        status = _revert_placeholder_episode(session, ph, episode, series)
        if status == "reverted" and series is not None:
            refresh_series = series
        return {
            "ok": True,
            "status": status,
            "placeholder_id": int(placeholder_id),
            "refresh_movie": None,
            "refresh_series": refresh_series,
        }

    if series is not None:
        status = _revert_placeholder_tv(session, ph, series)
        if status == "reverted":
            refresh_series = series
        return {
            "ok": True,
            "status": status,
            "placeholder_id": int(placeholder_id),
            "refresh_movie": None,
            "refresh_series": refresh_series,
        }

    return {
        "ok": True,
        "status": status,
        "placeholder_id": int(placeholder_id),
        "refresh_movie": None,
        "refresh_series": None,
    }


def refresh_players_after_local_art_rewrite(
    *,
    movies: list[Any] | None = None,
    series_rows: list[Any] | None = None,
) -> None:
    from services.media_servers.refresh import refresh_players_after_local_art_rewrite as _refresh

    try:
        _refresh(movies=movies, series_rows=series_rows)
    except Exception as exc:
        logger.debug(f"placeholder revert player refresh skipped: {exc}", extra={"emoji_type": "debug"})


def enqueue_placeholder_art_revert(
    *,
    recipe: OverlayRecipe,
    attachments: list[Any],
    task_run_id: int | None = None,
    source: str = "overlay_recipe_revert",
) -> dict[str, Any]:
    session = get_session()
    try:
        pids = collect_placeholder_ids_for_recipe_revert(session, recipe, attachments)
        if not pids:
            return {"ok": True, "enqueued": False, "reason": "no_sidecar_targets", "target_count": 0}
        jobs_created = 0
        batch_total = (len(pids) + _REAL_ART_BATCH_SIZE - 1) // _REAL_ART_BATCH_SIZE
        for batch_index, i in enumerate(range(0, len(pids), _REAL_ART_BATCH_SIZE)):
            chunk = pids[i : i + _REAL_ART_BATCH_SIZE]
            payload: dict[str, Any] = {
                "recipe_id": int(recipe.id),
                "placeholder_ids": chunk,
                "source": str(source),
                "batch_index": int(batch_index),
                "batch_total": int(batch_total),
            }
            if task_run_id is not None:
                payload["task_run_id"] = int(task_run_id)
            session.add(
                Job(
                    job_type=PLACEHOLDER_ART_REVERT_JOB_TYPE,
                    payload=payload,
                    status="PENDING",
                    run_after=datetime.now(timezone.utc),
                    group_id=f"placeholder_art_revert:{recipe.id}:{uuid.uuid4().hex[:8]}",
                )
            )
            jobs_created += 1
        session.commit()
        return {
            "ok": True,
            "enqueued": True,
            "target_count": len(pids),
            "jobs_created": jobs_created,
        }
    except Exception as exc:
        session.rollback()
        return {"ok": False, "reason": str(exc)}
    finally:
        session.close()


def process_placeholder_art_revert_job(session, job: Job) -> dict[str, Any]:
    from services.postgres.db import release_handler_session, session_scope
    from services.task_run_cancel import ensure_task_run_not_cancelled
    from services.source_of_truth.real_art_reconciler import (
        _accumulate_real_art_batch_stats,
        try_complete_real_art_task_run,
    )

    payload = job.payload if isinstance(job.payload, dict) else {}
    pids = [int(x) for x in (payload.get("placeholder_ids") or []) if x is not None]
    task_run_id_raw = payload.get("task_run_id")
    task_run_id = int(task_run_id_raw) if task_run_id_raw is not None else None
    exclude_job_id = int(job.id)

    work_items = _load_revert_work_items(session, pids)
    try:
        session.expunge_all()
    except Exception:
        pass
    release_handler_session(session)

    stats = {"reverted": 0, "skipped": 0, "failed": 0}
    refresh_movies: list[Any] = []
    refresh_series: list[Any] = []
    seen_movie_ids: set[int] = set()
    seen_series_ids: set[int] = set()
    for work in work_items:
        pid = int(work["placeholder_id"])
        if task_run_id is not None:
            ensure_task_run_not_cancelled(int(task_run_id))
        try:
            out = _revert_loaded_placeholder(work)
            st = str(out.get("status") or "skipped")
            if st == "reverted":
                stats["reverted"] += 1
                mv = out.get("refresh_movie")
                if mv is not None and int(mv.id) not in seen_movie_ids:
                    seen_movie_ids.add(int(mv.id))
                    refresh_movies.append(mv)
                sr = out.get("refresh_series")
                if sr is not None and int(sr.id) not in seen_series_ids:
                    seen_series_ids.add(int(sr.id))
                    refresh_series.append(sr)
            elif st in ("failed", "no_clean_source"):
                stats["failed"] += 1
            else:
                stats["skipped"] += 1
        except Exception as exc:
            logger.warning(f"placeholder revert failed pid={pid}: {exc}", extra={"emoji_type": "warning"})
            stats["failed"] += 1

    if task_run_id is not None:
        with session_scope() as fin:
            _accumulate_real_art_batch_stats(fin, int(task_run_id), stats)
            try_complete_real_art_task_run(fin, int(task_run_id), exclude_job_id=exclude_job_id)

    if refresh_movies or refresh_series:
        refresh_players_after_local_art_rewrite(
            movies=refresh_movies or None,
            series_rows=refresh_series or None,
        )
    return {"ok": True, "stats": stats, "processed": len(pids)}