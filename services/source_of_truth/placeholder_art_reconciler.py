"""Batched placeholder local art refresh (decoupled from NFO writes)."""

from __future__ import annotations

import os
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from core.logger import logger
from services.media_servers.refresh import (
    refresh_all_paths,
    refresh_players_after_local_art_rewrite,
)
from services.placeholder_poster_art import (
    ensure_episode_still_art,
    ensure_movie_art,
    ensure_series_art,
    episode_still_art_needs_refresh,
    movie_art_needs_refresh,
    series_art_needs_refresh,
)
from services.postgres.db import get_session
from services.postgres.models import Episode, Job, Movie, Placeholder, Season, Series
from services.source_of_truth.batch_completion_gate import (
    should_finalize_backfill_run,
    try_claim_backfill_library_completion,
)
from services.source_of_truth.idempotency import (
    placeholder_art_refresh_idempotency_key,
    release_idempotency_after_failed_claim,
    try_claim_processed_key,
)
from services.source_of_truth.placeholder_job_enqueue import enqueue_batched_placeholder_job
from services.task_run_phases import FULL_SYNC_TASK_RUN_ID_KEY


PLACEHOLDER_ART_REFRESH_JOB_TYPE = "placeholder_art_refresh"
ART_BACKFILL_RUN_ID_KEY = "art_backfill_run_id"
ART_BACKFILL_REFRESH_ON_COMPLETION_KEY = "art_backfill_refresh_on_completion"
ART_BACKFILL_TASK_RUN_ID_KEY = "art_backfill_task_run_id"
ART_LIVE_HEARTBEAT_S = 5.0

# Narrow settings toggles: path-scoped media refresh only (no full-library metadata scan).
NARROW_ART_SCOPES = frozenset({"coming_soon", "tv_new_ep", "coming_soon_and_tv"})


def _art_task_run_id_from_payload(payload: dict[str, Any]) -> int | None:
    raw = (
        payload.get(FULL_SYNC_TASK_RUN_ID_KEY)
        or payload.get(ART_BACKFILL_TASK_RUN_ID_KEY)
        or payload.get("placeholder_refresh_task_run_id")
    )
    if raw is None:
        return None
    try:
        return int(raw)
    except Exception:
        return None


def payload_extras_for_active_full_sync_art(*, source: str) -> dict[str, Any] | None:
    """Link art jobs to the active full_sync task run (Updating bar + completion gate).

    Returns None when no full_sync task_run is in scope (webhooks, lite, UI chips).
    """
    from services.task_run_cancel import active_task_run_id
    from services.task_run_phases import _task_run_key, ensure_working_art_backfill_run

    tid = active_task_run_id()
    if tid is None:
        return None
    if _task_run_key(int(tid)) != "full_sync":
        return None
    run_id, batch_index_base = ensure_working_art_backfill_run(
        int(tid),
        source=str(source or "full_sync_materialization"),
        determination_skipped=True,
    )
    if not run_id:
        return None
    return {
        FULL_SYNC_TASK_RUN_ID_KEY: int(tid),
        ART_BACKFILL_TASK_RUN_ID_KEY: int(tid),
        ART_BACKFILL_RUN_ID_KEY: run_id,
        ART_BACKFILL_REFRESH_ON_COMPLETION_KEY: True,
        "art_backfill_source": str(source or "full_sync_materialization"),
        "art_scope": "all",
        "batch_index_base": int(batch_index_base),
    }


def note_active_full_sync_art_enqueue(out: dict[str, Any] | None, *, extras: dict[str, Any] | None) -> None:
    """After enqueue, fold job counts into the shared full_sync art_backfill summary."""
    if not isinstance(extras, dict) or not isinstance(out, dict) or not out.get("ok"):
        return
    tid = _art_task_run_id_from_payload(extras)
    run_id = str(extras.get(ART_BACKFILL_RUN_ID_KEY) or "").strip()
    if tid is None or not run_id:
        return
    try:
        from services.task_run_phases import note_art_backfill_jobs_enqueued

        note_art_backfill_jobs_enqueued(
            int(tid),
            art_run_id=run_id,
            placeholder_count=int(out.get("placeholder_count") or 0),
            batch_count=int(out.get("jobs_created") or 0),
            source=str(extras.get("art_backfill_source") or "") or None,
        )
    except Exception as exc:
        logger.debug(f"note full_sync art enqueue skipped: {exc}", extra={"emoji_type": "debug"})


def _publish_art_batch_live(
    task_run_id: int,
    *,
    batch_index: int,
    done: int,
    total: int,
    status: str,
    reason: str | None = None,
    recipe_id: int | None = None,
) -> None:
    try:
        from services.task_live_progress import publish_art_refresh_live

        batch: dict[str, Any] = {
            "index": int(batch_index),
            "done": int(done),
            "total": int(total),
            "status": status,
        }
        if recipe_id is not None:
            batch["recipe_id"] = int(recipe_id)
        if reason:
            batch["reason"] = str(reason).strip().lower()
        publish_art_refresh_live(
            int(task_run_id),
            active_batch=batch,
        )
    except Exception as exc:
        logger.debug(f"art live batch publish skipped: {exc}", extra={"emoji_type": "debug"})


def art_scope_uses_section_completion_refresh(art_scope: str | None) -> bool:
    """Full overlay/language backfills use section refresh; banner toggles use path refresh."""
    scope = str(art_scope or "all").strip().lower() or "all"
    return scope not in NARROW_ART_SCOPES


def collect_active_placeholder_ids(session) -> list[int]:
    rows = (
        session.query(Placeholder.id)
        .filter(Placeholder.has_placeholder == True)  # noqa: E712
        .order_by(Placeholder.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def collect_movie_placeholder_ids(session) -> list[int]:
    """Active movie placeholders (poster art)."""
    rows = (
        session.query(Placeholder.id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.movie_id.isnot(None),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def collect_episode_placeholder_ids(session) -> list[int]:
    """Active episode placeholders (still/thumb art)."""
    rows = (
        session.query(Placeholder.id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.episode_id.isnot(None),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def collect_coming_soon_placeholder_ids(session) -> list[int]:
    """Active placeholders currently in a Coming Soon display status (movies + episodes)."""
    from services.source_of_truth.calendar_phase import _COMING_SOON_STATUS_VALUES

    rows = (
        session.query(Placeholder.id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.display_status.in_(_COMING_SOON_STATUS_VALUES),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def collect_placeholder_ids_for_layout_art(
    session,
    *,
    kinds: list[str] | tuple[str, ...] | set[str] | None,
    variants: list[str] | tuple[str, ...] | set[str] | None,
) -> list[int]:
    """Active placeholder ids for layout-designer art refresh filters.

    ``kinds``: movie | tv | episode. ``variants``: default | coming_soon.
    TV always includes one placeholder per series when ``tv`` is selected (New Ep.
    vs Default cannot be cheaply split without per-series scans).
    """
    kind_set = {str(k).strip().lower() for k in (kinds or []) if str(k).strip()}
    variant_set = {str(v).strip().lower() for v in (variants or []) if str(v).strip()}
    if not kind_set:
        return []
    if not variant_set:
        variant_set = {"default", "coming_soon"}
    want_default = "default" in variant_set
    want_cs = "coming_soon" in variant_set
    both_variants = want_default and want_cs

    coming_soon_ids: set[int] | None = None
    if not both_variants and ("movie" in kind_set or "episode" in kind_set):
        coming_soon_ids = set(collect_coming_soon_placeholder_ids(session))

    out: set[int] = set()
    if "movie" in kind_set:
        movie_ids = set(collect_movie_placeholder_ids(session))
        if both_variants:
            out |= movie_ids
        elif want_cs:
            out |= movie_ids & (coming_soon_ids or set())
        else:
            out |= movie_ids - (coming_soon_ids or set())
    if "episode" in kind_set:
        episode_ids = set(collect_episode_placeholder_ids(session))
        if both_variants:
            out |= episode_ids
        elif want_cs:
            out |= episode_ids & (coming_soon_ids or set())
        else:
            out |= episode_ids - (coming_soon_ids or set())
    if "tv" in kind_set:
        # Series/season posters: include all series stubs; bake picks default vs New Ep.
        out |= set(collect_tv_placeholder_ids(session))
    return sorted(out)


def collect_tv_placeholder_ids(session) -> list[int]:
    """One active placeholder per series for series/season poster refreshes (New Ep. banner)."""
    seen_series: set[int] = set()
    out: list[int] = []

    stub_rows = (
        session.query(Placeholder.id, Placeholder.series_id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.series_id.isnot(None),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    for pid, sid in stub_rows:
        if sid is None:
            continue
        sid_i = int(sid)
        if sid_i in seen_series:
            continue
        seen_series.add(sid_i)
        out.append(int(pid))

    ep_rows = (
        session.query(Placeholder.id, Season.series_id)
        .join(Episode, Episode.id == Placeholder.episode_id)
        .join(Season, Season.id == Episode.season_id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.episode_id.isnot(None),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    for pid, sid in ep_rows:
        if sid is None:
            continue
        sid_i = int(sid)
        if sid_i in seen_series:
            continue
        seen_series.add(sid_i)
        out.append(int(pid))

    return sorted(out)


def art_scope_writes_episode_stills(art_scope: str | None, display_status: str | None) -> bool:
    """Whether a narrow art refresh should rewrite episode thumbs.

    ``tv_new_ep`` only updates series/season posters (no stills). All other scopes
    rewrite stills for episode ids already in the job, including
    ``coming_soon_and_tv`` so thumbs that just left Coming Soon can rebake.
    ``display_status`` is kept for call-site compatibility and is unused.
    """
    _ = display_status  # call sites still pass status; scope alone decides.
    scope = str(art_scope or "all").strip().lower() or "all"
    if scope == "tv_new_ep":
        return False
    return True


def _layout_art_kinds(layout_art: dict[str, Any] | None) -> set[str] | None:
    """Normalized media kinds from a layout-designer filter, or None when not narrowed."""
    if not isinstance(layout_art, dict) or bool(layout_art.get("full")):
        return None
    kinds = {str(k).strip().lower() for k in (layout_art.get("kinds") or []) if str(k).strip()}
    return kinds or None


def layout_art_writes_series_posters(layout_art: dict[str, Any] | None) -> bool | None:
    """Whether layout filter should bake series/season posters. None = use default."""
    kinds = _layout_art_kinds(layout_art)
    if kinds is None:
        return None
    return "tv" in kinds


def layout_art_writes_episode_stills(layout_art: dict[str, Any] | None) -> bool | None:
    """Whether layout filter should bake episode stills. None = use art_scope."""
    kinds = _layout_art_kinds(layout_art)
    if kinds is None:
        return None
    return "episode" in kinds


def art_scope_for_layout_filter(layout_filter: dict[str, Any]) -> str:
    """Map layout kinds to an art_scope that does not over-write stills for TV-only saves."""
    kinds = {str(k).strip().lower() for k in (layout_filter.get("kinds") or []) if str(k).strip()}
    if "episode" in kinds:
        return "all"
    if "tv" in kinds and "movie" not in kinds:
        return "tv_new_ep"
    return "all"


def art_refresh_job_batch_size() -> int:
    """Smaller batches for art refresh so studio bakes finish under the handler watchdog."""
    from core.config import settings
    from services.source_of_truth.placeholder_job_enqueue import job_batch_size

    try:
        raw = int(
            getattr(settings, "ART_REFRESH_BATCH_SIZE", None)
            or getattr(settings, "LAYOUT_ART_BATCH_SIZE", None)
            or 25
        )
    except Exception:
        raw = 25
    return max(1, min(raw, job_batch_size()))


def layout_art_job_batch_size() -> int:
    """Deprecated alias for ``art_refresh_job_batch_size``."""
    return art_refresh_job_batch_size()


def collect_placeholder_ids_for_art_scope(session, art_scope: str | None) -> list[int]:
    """Resolve placeholder ids for a narrow or full art refresh scope."""
    scope = str(art_scope or "all").strip().lower() or "all"
    if scope == "coming_soon":
        return collect_coming_soon_placeholder_ids(session)
    if scope == "tv_new_ep":
        return collect_tv_placeholder_ids(session)
    if scope == "coming_soon_and_tv":
        return sorted(
            set(collect_coming_soon_placeholder_ids(session)) | set(collect_tv_placeholder_ids(session))
        )
    return collect_active_placeholder_ids(session)


def collect_active_placeholder_ids_for_movies(session, movie_ids: list[int] | set[int]) -> list[int]:
    """Active placeholder ids linked to the given movie ids."""
    ids = sorted({int(mid) for mid in (movie_ids or []) if mid is not None})
    if not ids:
        return []
    rows = (
        session.query(Placeholder.id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.movie_id.in_(ids),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def collect_active_placeholder_ids_for_episodes(session, episode_ids: list[int] | set[int]) -> list[int]:
    """Active placeholder ids linked to the given episode ids."""
    ids = sorted({int(eid) for eid in (episode_ids or []) if eid is not None})
    if not ids:
        return []
    rows = (
        session.query(Placeholder.id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.episode_id.in_(ids),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def collect_tv_placeholder_ids_for_series(session, series_ids: list[int] | set[int]) -> list[int]:
    """One active placeholder per series id (for series/season New Ep. posters)."""
    wanted = {int(sid) for sid in (series_ids or []) if sid is not None}
    if not wanted:
        return []
    seen_series: set[int] = set()
    out: list[int] = []

    stub_rows = (
        session.query(Placeholder.id, Placeholder.series_id)
        .filter(
            Placeholder.has_placeholder == True,  # noqa: E712
            Placeholder.series_id.in_(sorted(wanted)),
        )
        .order_by(Placeholder.id.asc())
        .all()
    )
    for pid, sid in stub_rows:
        if sid is None:
            continue
        sid_i = int(sid)
        if sid_i not in wanted or sid_i in seen_series:
            continue
        seen_series.add(sid_i)
        out.append(int(pid))

    remaining = wanted - seen_series
    if remaining:
        ep_rows = (
            session.query(Placeholder.id, Season.series_id)
            .join(Episode, Episode.id == Placeholder.episode_id)
            .join(Season, Season.id == Episode.season_id)
            .filter(
                Placeholder.has_placeholder == True,  # noqa: E712
                Placeholder.episode_id.isnot(None),
                Season.series_id.in_(sorted(remaining)),
            )
            .order_by(Placeholder.id.asc())
            .all()
        )
        for pid, sid in ep_rows:
            if sid is None:
                continue
            sid_i = int(sid)
            if sid_i not in remaining or sid_i in seen_series:
                continue
            seen_series.add(sid_i)
            out.append(int(pid))

    return sorted(out)


def _series_folder_for_art(series: Series, path: str) -> str | None:
    folder = getattr(series, "placeholder_folder", None)
    if folder:
        return str(folder)
    if path:
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path))))
    return None


def _art_needs_for_resolved(
    placeholder: Placeholder,
    *,
    art_scope: str,
    movie: Movie | None,
    episode: Episode | None,
    season: Season | None,
    series: Series | None,
    seasons_for_series: list[Season] | None,
    movie_need_cache: dict[int, bool] | None = None,
    series_need_cache: dict[int, bool] | None = None,
    art_ctx=None,
) -> bool:
    """Same gate as write-time ``_needs_regenerate``; optional per-movie/series memo maps."""
    if not bool(getattr(placeholder, "has_placeholder", False)):
        return False

    scope = str(art_scope or "all").strip().lower() or "all"

    if movie and bool(getattr(movie, "has_placeholder", False)):
        path = str(
            getattr(placeholder, "path", "") or getattr(movie, "placeholder_filepath", "") or ""
        ).strip()
        if not path:
            return False
        mid = int(movie.id)
        if movie_need_cache is not None and mid in movie_need_cache:
            return movie_need_cache[mid]
        needed = movie_art_needs_refresh(movie, path, art_ctx=art_ctx)
        if movie_need_cache is not None:
            movie_need_cache[mid] = needed
        return needed

    path = str(getattr(placeholder, "path", "") or "").strip()
    if episode and bool(getattr(episode, "has_placeholder", False)) and not path:
        path = str(getattr(episode, "placeholder_filepath", "") or "").strip()

    if not series:
        return False

    sid = int(series.id)
    if series_need_cache is not None and sid in series_need_cache:
        series_needed = series_need_cache[sid]
    else:
        series_folder = _series_folder_for_art(series, path)
        series_needed = series_art_needs_refresh(
            series,
            series_folder=series_folder,
            seasons=seasons_for_series,
            art_ctx=art_ctx,
        )
        if series_need_cache is not None:
            series_need_cache[sid] = series_needed
    if series_needed:
        return True

    if not episode or not season or not path:
        return False
    if not art_scope_writes_episode_stills(scope, getattr(placeholder, "display_status", None)):
        return False
    return episode_still_art_needs_refresh(episode, season, series, path, art_ctx=art_ctx)


def _bulk_art_determination_lookups(
    session,
    placeholders: list[Placeholder],
) -> tuple[
    dict[int, Movie],
    dict[int, Episode],
    dict[int, Season],
    dict[int, Series],
    dict[int, list[Season]],
]:
    """Load movie/episode/season/series rows once for a determination pass."""
    movie_ids = sorted({int(ph.movie_id) for ph in placeholders if getattr(ph, "movie_id", None)})
    episode_ids = sorted({int(ph.episode_id) for ph in placeholders if getattr(ph, "episode_id", None)})
    series_ids: set[int] = {
        int(ph.series_id) for ph in placeholders if getattr(ph, "series_id", None)
    }
    season_ids: set[int] = {
        int(ph.season_id) for ph in placeholders if getattr(ph, "season_id", None)
    }

    movies: dict[int, Movie] = {}
    if movie_ids:
        movies = {
            int(m.id): m
            for m in session.query(Movie).filter(Movie.id.in_(movie_ids)).all()
            if getattr(m, "id", None) is not None
        }

    episodes: dict[int, Episode] = {}
    if episode_ids:
        episodes = {
            int(e.id): e
            for e in session.query(Episode).filter(Episode.id.in_(episode_ids)).all()
            if getattr(e, "id", None) is not None
        }
        for ep in episodes.values():
            if getattr(ep, "season_id", None):
                season_ids.add(int(ep.season_id))

    seasons: dict[int, Season] = {}
    if season_ids:
        seasons = {
            int(s.id): s
            for s in session.query(Season).filter(Season.id.in_(sorted(season_ids))).all()
            if getattr(s, "id", None) is not None
        }
        for season in seasons.values():
            if getattr(season, "series_id", None):
                series_ids.add(int(season.series_id))

    series_by_id: dict[int, Series] = {}
    seasons_by_series: dict[int, list[Season]] = {}
    if series_ids:
        series_by_id = {
            int(s.id): s
            for s in session.query(Series).filter(Series.id.in_(sorted(series_ids))).all()
            if getattr(s, "id", None) is not None
        }
        # Full season set per show (same as series_art_needs_refresh when seasons=None).
        for season in (
            session.query(Season)
            .filter(
                Season.series_id.in_(sorted(series_ids)),
                Season.is_deleted == False,  # noqa: E712
            )
            .all()
        ):
            if getattr(season, "id", None) is None or getattr(season, "series_id", None) is None:
                continue
            seasons[int(season.id)] = season
            seasons_by_series.setdefault(int(season.series_id), []).append(season)

    return movies, episodes, seasons, series_by_id, seasons_by_series


def placeholder_art_needs_refresh(session, placeholder: Placeholder, *, art_scope: str | None = "all") -> bool:
    """Desired overlay/source vs on-disk sidecar; True when a rewrite is needed."""
    movie = session.query(Movie).get(placeholder.movie_id) if placeholder.movie_id else None
    episode = session.query(Episode).get(placeholder.episode_id) if placeholder.episode_id else None
    season = None
    series = None
    seasons_for_series: list[Season] | None = None
    if episode and bool(getattr(episode, "has_placeholder", False)):
        season = session.query(Season).get(episode.season_id) if episode.season_id else None
        series = session.query(Series).get(season.series_id) if season and season.series_id else None
    elif getattr(placeholder, "series_id", None):
        series = session.query(Series).get(placeholder.series_id)
        if getattr(placeholder, "season_id", None):
            season = session.query(Season).get(placeholder.season_id)
    if series and getattr(series, "id", None) is not None:
        seasons_for_series = (
            session.query(Season)
            .filter(
                Season.series_id == int(series.id),
                Season.is_deleted == False,  # noqa: E712
            )
            .all()
        )
    return _art_needs_for_resolved(
        placeholder,
        art_scope=str(art_scope or "all"),
        movie=movie,
        episode=episode,
        season=season,
        series=series,
        seasons_for_series=seasons_for_series,
    )


def _placeholder_meta_paths(ph: Any, *, series_by_id: dict[int, Any] | None = None) -> list[str]:
    """Return absolute ``.poster-overlay.json`` paths relevant to a Placeholder row."""
    from services.poster_overlay import OVERLAY_META_FILENAME

    paths: list[str] = []
    raw_path = str(getattr(ph, "path", "") or "").strip()
    if raw_path:
        folder = os.path.dirname(os.path.abspath(raw_path))
        if folder:
            paths.append(os.path.join(folder, OVERLAY_META_FILENAME))
    sid = getattr(ph, "series_id", None)
    if sid is not None and series_by_id:
        series = series_by_id.get(int(sid))
        sf = str(getattr(series, "placeholder_folder", "") or "").strip() if series is not None else ""
        if sf:
            s_mp = os.path.join(os.path.abspath(sf), OVERLAY_META_FILENAME)
            if s_mp not in paths:
                paths.append(s_mp)
    return paths


def _persist_placeholder_art_meta_cache(
    session,
    placeholders: list[Any],
    meta_by_path: dict[str, dict[str, Any]],
    *,
    series_by_id: dict[int, Any] | None = None,
) -> int:
    """Persist ``.poster-overlay.json`` snapshots onto ``Placeholder.extra['art_meta']``."""
    if not placeholders or not meta_by_path:
        return 0
    from sqlalchemy.orm.attributes import flag_modified

    updated = 0
    for ph in placeholders:
        rel_paths = _placeholder_meta_paths(ph, series_by_id=series_by_id)
        if not rel_paths:
            continue
        matched: dict[str, dict[str, Any]] = {}
        for mp in rel_paths:
            md = meta_by_path.get(mp)
            if isinstance(md, dict):
                matched[mp] = md
        if not matched:
            continue
        extra = dict(ph.extra) if isinstance(getattr(ph, "extra", None), dict) else {}
        existing = extra.get("art_meta") if isinstance(extra.get("art_meta"), dict) else {}
        merged = dict(existing)
        changed = False
        for mp, md in matched.items():
            if merged.get(mp) != md:
                merged[mp] = md
                changed = True
        if not changed:
            continue
        extra["art_meta"] = merged
        ph.extra = extra
        try:
            flag_modified(ph, "extra")
        except Exception:
            pass
        session.add(ph)
        updated += 1
    if updated > 0:
        try:
            session.flush()
        except Exception as exc:
            logger.debug(f"art_meta cache flush skipped: {exc}", extra={"emoji_type": "debug"})
    return updated


def _sync_baked_art_meta_cache(work_items: list[dict[str, Any]], refresh_paths: set[str]) -> int:
    """Refresh ``Placeholder.extra['art_meta']`` in Postgres for folders written during a bake."""
    if not work_items or not refresh_paths:
        return 0
    from services.placeholder_poster_art import _read_meta
    from services.postgres.db import session_scope
    from services.poster_overlay import OVERLAY_META_FILENAME

    meta_by_path: dict[str, dict[str, Any]] = {}
    for folder in refresh_paths:
        abs_folder = os.path.abspath(str(folder or "").strip())
        if not abs_folder:
            continue
        mp = os.path.join(abs_folder, OVERLAY_META_FILENAME)
        data = _read_meta(mp)
        if isinstance(data, dict):
            meta_by_path[mp] = data
    if not meta_by_path:
        return 0

    ph_ids = sorted(
        {
            int(item["placeholder"].id)
            for item in work_items
            if item.get("placeholder") is not None and getattr(item["placeholder"], "id", None) is not None
        }
    )
    if not ph_ids:
        return 0
    series_by_id = {
        int(item["series"].id): item["series"]
        for item in work_items
        if item.get("series") is not None and getattr(item["series"], "id", None) is not None
    }
    try:
        with session_scope() as s:
            rows = s.query(Placeholder).filter(Placeholder.id.in_(ph_ids)).all()
            n = _persist_placeholder_art_meta_cache(s, rows, meta_by_path, series_by_id=series_by_id)
            if n > 0:
                s.commit()
            return n
    except Exception as exc:
        logger.debug(f"post-bake art_meta cache sync skipped: {exc}", extra={"emoji_type": "debug"})
        return 0


def determine_art_refresh_ids(
    session,
    placeholder_ids: list[int],
    *,
    art_scope: str | None = "all",
    recipe_id: int | None = None,
    require_attached_recipe: bool = False,
    on_progress=None,
) -> list[int]:
    """Return placeholder ids whose local art sidecar does not match desired overlay.

    Bulk-loads catalog rows once and memoizes movie/series overlay checks so each show
    is evaluated once per pass (episode stills stay per-placeholder).

    ``on_progress(scanned, total, needed_so_far)`` is optional; called at start, on a
    throttle (~5s / 50 ids), and at completion.
    """
    from services.art_determine_context import build_art_determine_context
    from services.source_of_truth.placeholder_job_enqueue import normalize_placeholder_ids

    ids = normalize_placeholder_ids(placeholder_ids)
    if not ids:
        if callable(on_progress):
            try:
                on_progress(0, 0, 0)
            except Exception:
                pass
        return []
    total = len(ids)
    if callable(on_progress):
        try:
            on_progress(0, total, 0)
        except Exception:
            pass
    rows = (
        session.query(Placeholder)
        .filter(Placeholder.id.in_(ids), Placeholder.has_placeholder == True)  # noqa: E712
        .order_by(Placeholder.id.asc())
        .all()
    )
    by_id = {int(ph.id): ph for ph in rows if getattr(ph, "id", None) is not None}
    movies, episodes, seasons, series_by_id, seasons_by_series = _bulk_art_determination_lookups(
        session, list(by_id.values())
    )
    art_ctx = build_art_determine_context(session, list(by_id.values()))
    per_placeholder_recipe = recipe_id is None
    entity_maps = None
    coming_soon_ids: set[int] | None = None
    if per_placeholder_recipe:
        from services.placeholder_overlay_recipe import (
            _bulk_placeholder_entity_maps,
            resolve_overlay_recipe_id_for_placeholder,
        )

        entity_maps = _bulk_placeholder_entity_maps(session, list(by_id.values()))
        entity_maps["_rows"] = list(by_id.values())
        coming_soon_ids = set(collect_coming_soon_placeholder_ids(session))
    elif recipe_id is not None:
        art_ctx.bind_overlay_recipe(int(recipe_id))
    movie_need_cache: dict[int, bool] = {}
    series_need_cache: dict[int, bool] = {}
    scope = str(art_scope or "all").strip().lower() or "all"
    from services.task_run_cancel import ensure_active_task_run_not_cancelled

    out: list[int] = []
    last_publish = time.monotonic()
    scanned = 0
    for pid in ids:
        scanned += 1
        # Prefer ContextVar (manual refresh / sync); no-op when unset.
        ensure_active_task_run_not_cancelled()
        ph = by_id.get(int(pid))
        if ph is None:
            continue
        try:
            movie = movies.get(int(ph.movie_id)) if ph.movie_id else None
            episode = episodes.get(int(ph.episode_id)) if ph.episode_id else None
            season = None
            series = None
            if episode and bool(getattr(episode, "has_placeholder", False)):
                season = seasons.get(int(episode.season_id)) if episode.season_id else None
                series = (
                    series_by_id.get(int(season.series_id))
                    if season and season.series_id
                    else None
                )
            elif getattr(ph, "series_id", None):
                series = series_by_id.get(int(ph.series_id))
                if getattr(ph, "season_id", None):
                    season = seasons.get(int(ph.season_id))
            seasons_for_series = (
                seasons_by_series.get(int(series.id), [])
                if series and series.id is not None
                else None
            )
            if per_placeholder_recipe:
                rid = resolve_overlay_recipe_id_for_placeholder(
                    session,
                    int(pid),
                    entity_maps=entity_maps,
                    coming_soon_ids=coming_soon_ids,
                )
                if require_attached_recipe and rid is None:
                    continue
                art_ctx.bind_overlay_recipe(rid)
            if _art_needs_for_resolved(
                ph,
                art_scope=scope,
                movie=movie,
                episode=episode,
                season=season,
                series=series,
                seasons_for_series=seasons_for_series,
                movie_need_cache=movie_need_cache,
                series_need_cache=series_need_cache,
                art_ctx=art_ctx,
            ):
                out.append(int(pid))
        except Exception as exc:
            logger.debug(
                f"art determination failed placeholder_id={pid}: {exc}",
                extra={"emoji_type": "debug"},
            )
            # Fail open: enqueue so write-time skip can still decide.
            out.append(int(pid))
        if callable(on_progress):
            now = time.monotonic()
            if scanned == total or scanned % 50 == 0 or (now - last_publish) >= ART_LIVE_HEARTBEAT_S:
                last_publish = now
                try:
                    on_progress(scanned, total, len(out))
                except Exception:
                    pass
    if callable(on_progress):
        try:
            on_progress(total, total, len(out))
        except Exception:
            pass
    if art_ctx.disk_meta_backfills:
        try:
            from services.postgres.db import session_scope

            ph_ids = [int(ph.id) for ph in rows if getattr(ph, "id", None) is not None]
            if ph_ids:
                with session_scope() as cache_session:
                    cache_rows = cache_session.query(Placeholder).filter(Placeholder.id.in_(ph_ids)).all()
                    n_cached = _persist_placeholder_art_meta_cache(
                        cache_session,
                        cache_rows,
                        art_ctx.disk_meta_backfills,
                        series_by_id=series_by_id,
                    )
                    if n_cached > 0:
                        cache_session.commit()
        except Exception as exc:
            logger.debug(f"determine art_meta backfill skipped: {exc}", extra={"emoji_type": "debug"})
    try:
        art_ctx.log_summary(scanned=total, needed=len(out), candidates=total)
    except Exception:
        pass
    return out


def enqueue_placeholder_art_refresh(
    placeholder_ids: list[int],
    session=None,
    *,
    merge_into_pending: bool = True,
    payload_extras: dict[str, Any] | None = None,
    skip_determination: bool = False,
    batch_size: int | None = None,
) -> dict:
    owns_session = session is None
    session = session or get_session()
    try:
        art_scope = "all"
        task_run_id_for_live = None
        recipe_id: int | None = None
        if isinstance(payload_extras, dict):
            art_scope = str(payload_extras.get("art_scope") or "all").strip().lower() or "all"
            task_run_id_for_live = _art_task_run_id_from_payload(payload_extras)
            layout_art = payload_extras.get("layout_art")
            if isinstance(layout_art, dict) and layout_art.get("recipe_id") is not None:
                try:
                    recipe_id = int(layout_art["recipe_id"])
                except (TypeError, ValueError):
                    recipe_id = None

        ids = list(placeholder_ids or [])
        skipped = 0
        if not skip_determination and ids:
            from services.task_run_cancel import TaskRunCancelled, task_run_cancel_scope

            def _on_determine_progress(scanned: int, total: int, needed: int) -> None:
                if task_run_id_for_live is None:
                    return
                try:
                    from services.task_live_progress import publish_art_determination_live

                    publish_art_determination_live(
                        int(task_run_id_for_live),
                        scanned=int(scanned),
                        total=int(total),
                        needed=int(needed),
                        overlay_recipe_id=recipe_id,
                    )
                except Exception as exc:
                    logger.debug(f"art determination live publish skipped: {exc}", extra={"emoji_type": "debug"})

            try:
                with task_run_cancel_scope(task_run_id_for_live):
                    needed = determine_art_refresh_ids(
                        session,
                        ids,
                        art_scope=art_scope,
                        recipe_id=recipe_id,
                        on_progress=_on_determine_progress if task_run_id_for_live is not None else None,
                    )
            except TaskRunCancelled:
                logger.info(
                    f"art determination stopped by user task_run_id={task_run_id_for_live}",
                    extra={"emoji_type": "info"},
                )
                return {
                    "ok": True,
                    "cancelled": True,
                    "placeholder_count": 0,
                    "jobs_created": 0,
                    "jobs_updated": 0,
                    "skipped_determination": 0,
                }
            scanned_count = len({int(x) for x in ids if x is not None})
            skipped = max(0, scanned_count - len(needed))
            ids = needed

        if not ids:
            return {
                "ok": True,
                "placeholder_count": 0,
                "jobs_created": 0,
                "jobs_updated": 0,
                "skipped_determination": skipped,
                "enqueued": False,
                "reason": "no_art_mismatch",
            }

        try:
            effective_batch_size = (
                max(1, int(batch_size)) if batch_size is not None else art_refresh_job_batch_size()
            )
        except Exception:
            effective_batch_size = art_refresh_job_batch_size()
        out = enqueue_batched_placeholder_job(
            PLACEHOLDER_ART_REFRESH_JOB_TYPE,
            ids,
            session,
            merge_into_pending=merge_into_pending,
            payload_extras=payload_extras,
            include_player_metadata_refresh=False,
            batch_size=effective_batch_size,
        )
        if isinstance(out, dict):
            out["skipped_determination"] = skipped
            if int(out.get("jobs_created") or 0) + int(out.get("jobs_updated") or 0) > 0:
                logger.info(
                    f"Placeholder art enqueue: queued placeholders={out.get('placeholder_count', len(ids))} "
                    f"jobs_created={int(out.get('jobs_created') or 0)} jobs_updated={int(out.get('jobs_updated') or 0)} "
                    f"recipe_id={recipe_id if recipe_id is not None else '-'}",
                    extra={"emoji_type": "info"},
                )
        return out
    except Exception as exc:
        logger.error(f"Failed to enqueue placeholder art refresh: {exc}", exc_info=True)
        session.rollback()
        return {"ok": False, "reason": str(exc)}
    finally:
        if owns_session:
            try:
                session.close()
            except Exception:
                pass


def enqueue_art_refresh_for_calendar_date_changes(
    session,
    *,
    movie_ids: list[int] | set[int] | None = None,
    episode_ids: list[int] | set[int] | None = None,
    series_ids: list[int] | set[int] | None = None,
) -> dict:
    """Enqueue art for placeholders affected by calendar date / New Ep. next-air changes."""
    ph_ids: list[int] = []
    ph_ids.extend(collect_active_placeholder_ids_for_movies(session, list(movie_ids or [])))
    ph_ids.extend(collect_active_placeholder_ids_for_episodes(session, list(episode_ids or [])))
    ph_ids.extend(collect_tv_placeholder_ids_for_series(session, list(series_ids or [])))
    # Dedupe while preserving order
    seen: set[int] = set()
    unique: list[int] = []
    for pid in ph_ids:
        if pid in seen:
            continue
        seen.add(pid)
        unique.append(pid)
    if not unique:
        return {"ok": True, "placeholder_count": 0, "enqueued": False, "reason": "no_placeholders"}
    return enqueue_placeholder_art_refresh(
        unique,
        session=session,
        payload_extras={"art_backfill_source": "calendar_date_refresh"},
    )


def adopt_orphaned_calendar_art_jobs(
    *,
    art_task_run_id: int,
    art_run_id: str,
    session=None,
    job_priority: int | None = None,
) -> dict[str, Any]:
    """Retarget PENDING calendar-linked art jobs onto a working Art refresh sibling.

    Older calendar runs left ``placeholder_art_refresh`` jobs pointed at finished
    ``calendar_sync`` task rows. Workers drain those first (same priority, lower
    ids), so the sibling stays QUEUED with no live progress. Move the backlog onto
    the sibling wave and bump priority so Updating can advance.
    """
    from sqlalchemy.orm.attributes import flag_modified

    from services.source_of_truth.job_priority import PRIORITY_INTERACTIVE
    from services.postgres.models import ScheduledTaskRun

    owns_session = session is None
    sess = session or get_session()
    adopted_jobs = 0
    adopted_placeholders = 0
    try:
        pending = (
            sess.query(Job)
            .filter(Job.job_type == PLACEHOLDER_ART_REFRESH_JOB_TYPE, Job.status == "PENDING")
            .order_by(Job.id.asc())
            .with_for_update(skip_locked=True)
            .all()
        )
        if not pending:
            return {"ok": True, "adopted_jobs": 0, "adopted_placeholders": 0}

        parent_ids: set[int] = set()
        for job in pending:
            payload = job.payload if isinstance(job.payload, dict) else {}
            raw = payload.get(FULL_SYNC_TASK_RUN_ID_KEY) or payload.get(ART_BACKFILL_TASK_RUN_ID_KEY)
            try:
                tid = int(raw) if raw is not None else None
            except Exception:
                tid = None
            if tid is not None and tid != int(art_task_run_id):
                parent_ids.add(tid)

        finished_calendar_ids: set[int] = set()
        if parent_ids:
            rows = (
                sess.query(ScheduledTaskRun.id, ScheduledTaskRun.task_key, ScheduledTaskRun.status)
                .filter(ScheduledTaskRun.id.in_(sorted(parent_ids)))
                .all()
            )
            for row in rows:
                key = str(row.task_key or "").strip().lower()
                status = str(row.status or "").strip().lower()
                if key in {"calendar_sync", "calendar_only"} and status != "working":
                    finished_calendar_ids.add(int(row.id))

        if not finished_calendar_ids:
            return {"ok": True, "adopted_jobs": 0, "adopted_placeholders": 0}

        now = datetime.now(timezone.utc)
        priority = int(job_priority) if job_priority is not None else PRIORITY_INTERACTIVE
        for job in pending:
            payload = dict(job.payload) if isinstance(job.payload, dict) else {}
            raw = payload.get(FULL_SYNC_TASK_RUN_ID_KEY) or payload.get(ART_BACKFILL_TASK_RUN_ID_KEY)
            try:
                tid = int(raw) if raw is not None else None
            except Exception:
                tid = None
            if tid not in finished_calendar_ids:
                continue
            ids = payload.get("placeholder_ids") or []
            payload[FULL_SYNC_TASK_RUN_ID_KEY] = int(art_task_run_id)
            payload[ART_BACKFILL_TASK_RUN_ID_KEY] = int(art_task_run_id)
            payload[ART_BACKFILL_RUN_ID_KEY] = str(art_run_id)
            payload[ART_BACKFILL_REFRESH_ON_COMPLETION_KEY] = False
            payload["art_backfill_source"] = str(
                payload.get("art_backfill_source") or "calendar_sync:adopted"
            )
            job.payload = payload
            flag_modified(job, "payload")
            job.priority = priority
            job.run_after = now
            job.updated_at = now
            sess.add(job)
            adopted_jobs += 1
            adopted_placeholders += len(ids) if isinstance(ids, list) else 0

        if adopted_jobs:
            sess.commit()
        return {
            "ok": True,
            "adopted_jobs": adopted_jobs,
            "adopted_placeholders": adopted_placeholders,
        }
    except Exception as exc:
        try:
            sess.rollback()
        except Exception:
            pass
        logger.warning(
            f"adopt orphaned calendar art jobs failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "reason": str(exc), "adopted_jobs": 0, "adopted_placeholders": 0}
    finally:
        if owns_session:
            try:
                sess.close()
            except Exception:
                pass


def enqueue_art_refresh_for_calendar_coming_soon(
    *,
    candidate_placeholder_ids: list[int] | set[int] | None = None,
    status_changed_placeholder_ids: list[int] | set[int] | None = None,
    source: str = "calendar_sync",
    task_run_id: int | None = None,
    on_progress=None,
) -> dict:
    """Rebake Coming Soon / New Ep. posters whose overlay label or profile stamp is stale.

    Used after calendar date refresh + calendar status so day-rollover labels update
    even when ARR did not change ``air_date``, and so titles that leave Coming Soon
    are not left with a stamped CS label.

    When ``candidate_placeholder_ids`` is supplied (calendar_sync / full_sync), this
    step does no re-scoping of its own and only evaluates the targeted ids fed by
    ``run_calendar_phase`` (plus ``status_changed_placeholder_ids``). When omitted
    (legacy callers), falls back to active Coming Soon placeholders plus status changes.

    ``on_progress(scanned, total, needed_so_far)`` is optional (calendar sync uses it for
    the Coming Soon art phase). When omitted and ``task_run_id`` is set, progress is
    published via the art determination live path (full sync).
    """
    session = get_session()
    try:
        candidates: set[int] = set()
        if candidate_placeholder_ids is not None:
            for raw in candidate_placeholder_ids:
                try:
                    candidates.add(int(raw))
                except (TypeError, ValueError):
                    continue
        else:
            candidates.update(collect_coming_soon_placeholder_ids(session))
        for raw in status_changed_placeholder_ids or []:
            try:
                candidates.add(int(raw))
            except (TypeError, ValueError):
                continue
        if not candidates:
            return {
                "ok": True,
                "placeholder_count": 0,
                "enqueued": False,
                "reason": "no_candidates",
                "source": source,
                "art_scope": "calendar_targeted" if candidate_placeholder_ids is not None else "coming_soon",
            }

        def _progress(scanned: int, total: int, needed: int) -> None:
            logger.debug(
                f"Coming Soon art determine: scanned={scanned}/{total} needed={needed}",
                extra={"emoji_type": "debug"},
            )
            if callable(on_progress):
                try:
                    on_progress(scanned, total, needed)
                except Exception:
                    pass
                return
            if task_run_id is None:
                return
            try:
                from services.task_live_progress import publish_art_determination_live

                publish_art_determination_live(
                    int(task_run_id),
                    scanned=int(scanned),
                    total=int(total),
                    needed=int(needed),
                )
            except Exception as exc:
                logger.debug(
                    f"Coming Soon art determination live publish skipped: {exc}",
                    extra={"emoji_type": "debug"},
                )

        # Determine with ``all`` so episode thumbs that just left Coming Soon
        # (status_changed) are not vetoed by the coming_soon_and_tv still gate.
        # Require an attached enabled overlay recipe so unattached slots (e.g.
        # released TV/episodes with no recipe) are not reported as needing rebake.
        needed = determine_art_refresh_ids(
            session,
            sorted(candidates),
            art_scope="all",
            require_attached_recipe=True,
            on_progress=_progress,
        )
        if not needed:
            return {
                "ok": True,
                "placeholder_count": 0,
                "enqueued": False,
                "reason": "up_to_date",
                "source": source,
                "art_scope": "coming_soon_and_tv",
                "candidates": len(candidates),
            }

        art_task_run_id: int | None = int(task_run_id) if task_run_id is not None else None

        art_run_id = uuid.uuid4().hex
        batch_index_base = 0
        reuse_art_wave = False
        if art_task_run_id is not None:
            try:
                from services.task_run_phases import _load_summary

                summary = _load_summary(int(art_task_run_id))
                art = summary.get("art_backfill") if isinstance(summary.get("art_backfill"), dict) else {}
                existing_id = str(art.get("run_id") or "").strip()
                if existing_id and str(art.get("status") or "").strip().lower() == "working":
                    art_run_id = existing_id
                    batch_index_base = max(0, int(art.get("batch_count") or 0))
                    reuse_art_wave = True
            except Exception as exc:
                logger.debug(
                    f"calendar Coming Soon art wave reuse skipped: {exc}",
                    extra={"emoji_type": "debug"},
                )

        # Job payload uses ``all`` for write-time stills (CS-exit thumbs). Candidate
        # set was already narrowed; skip a second determination that would re-apply
        # the coming_soon_and_tv still filter and drop those ids.
        from services.source_of_truth.job_priority import PRIORITY_INTERACTIVE

        extras: dict[str, Any] = {
            "art_backfill_source": source,
            "art_scope": "all",
            "coming_soon_only": False,
            ART_BACKFILL_RUN_ID_KEY: art_run_id,
            ART_BACKFILL_REFRESH_ON_COMPLETION_KEY: False,
            "batch_index_base": int(batch_index_base),
            "job_priority": int(PRIORITY_INTERACTIVE),
        }
        if art_task_run_id is not None:
            tid = int(art_task_run_id)
            extras[FULL_SYNC_TASK_RUN_ID_KEY] = tid
            extras[ART_BACKFILL_TASK_RUN_ID_KEY] = tid
        from services.placeholder_overlay_recipe import enqueue_placeholder_overlays_for_ids

        out = enqueue_placeholder_overlays_for_ids(
            needed,
            session=session,
            source=source,
            skip_determination=True,
            payload_extras=extras,
            merge_into_pending=False,
        )
        recipe_rows = out.get("recipes") if isinstance(out.get("recipes"), list) else []
        new_batch_count = sum(int(r.get("jobs_created") or 0) for r in recipe_rows)
        out["jobs_created"] = new_batch_count
        bake_queue_count = sum(
            int(r.get("placeholder_count") or 0)
            for r in recipe_rows
            if int(r.get("jobs_created") or 0) > 0
        )
        adopted_jobs = 0
        adopted_placeholders = 0
        if new_batch_count <= 0 and int(out.get("unmatched_count") or 0) > 0:
            out.setdefault("reason", "no_attached_recipes")
        if art_task_run_id is not None and out.get("ok") and new_batch_count > 0:
            try:
                from services.task_live_progress import (
                    publish_art_refresh_live,
                    seed_art_refresh_live_phases,
                )
                from services.task_run_phases import (
                    begin_art_backfill_phase,
                    note_art_backfill_jobs_enqueued,
                )

                seed_art_refresh_live_phases(
                    int(art_task_run_id),
                    skip_determination=True,
                    determination_skip_reason="Skipped (Coming Soon art already determined)",
                )
                if reuse_art_wave:
                    note_art_backfill_jobs_enqueued(
                        int(art_task_run_id),
                        art_run_id=art_run_id,
                        placeholder_count=bake_queue_count + adopted_placeholders,
                        batch_count=new_batch_count + adopted_jobs,
                        source=source,
                    )
                else:
                    begin_art_backfill_phase(
                        int(art_task_run_id),
                        art_run_id=art_run_id,
                        placeholder_count=bake_queue_count,
                        batch_count=new_batch_count,
                        source=source,
                        determination_skipped=True,
                        candidates_in_scope=len(candidates),
                    )
                    if adopted_jobs > 0 or adopted_placeholders > 0:
                        note_art_backfill_jobs_enqueued(
                            int(art_task_run_id),
                            art_run_id=art_run_id,
                            placeholder_count=adopted_placeholders,
                            batch_count=adopted_jobs,
                            source=source,
                        )
                publish_art_refresh_live(int(art_task_run_id), replace_active_units=True)
            except Exception as exc:
                logger.debug(
                    f"calendar Coming Soon art follow-up live seed skipped: {exc}",
                    extra={"emoji_type": "debug"},
                )
        out["art_scope"] = "coming_soon_and_tv"
        out["candidates"] = len(candidates)
        out["needed"] = len(needed)
        out["enqueued"] = bool(out.get("ok")) and new_batch_count > 0
        out["source"] = source
        out["art_backfill_run_id"] = art_run_id
        out["batch_count"] = new_batch_count
        out["adopted_jobs"] = adopted_jobs
        out["adopted_placeholders"] = adopted_placeholders
        try:
            from services.source_of_truth.real_art_reconciler import enqueue_real_art_calendar_series

            series_with_files = [
                int(r[0])
                for r in session.query(Series.id)
                .filter(Series.has_files == True, Series.is_deleted == False)  # noqa: E712
                .all()
            ]
            out["real_art"] = enqueue_real_art_calendar_series(series_with_files)
        except Exception as real_exc:
            logger.debug(f"real art calendar follow-up skipped: {real_exc}", extra={"emoji_type": "debug"})
        return out
    finally:
        session.close()


def enqueue_placeholder_art_backfill_all(
    *,
    source: str = "full_sync",
    task_run_id: int | None = None,
    placeholder_refresh_task_run_id: int | None = None,
    coming_soon_only: bool = False,
    art_scope: str | None = None,
    skip_determination: bool = False,
    layout_art: dict[str, Any] | None = None,
    recipe_attachments: list[Any] | None = None,
) -> dict:
    """Queue art refresh for active placeholders.

    ``art_scope``: ``all`` | ``coming_soon`` | ``tv_new_ep`` | ``coming_soon_and_tv``.
    Legacy ``coming_soon_only=True`` maps to ``coming_soon``.

    ``layout_art`` (from the poster layout designer) narrows by media kind / variant
    after the first full layout art migration. When ``layout_art.full`` is true, or
    ``layout_art`` is omitted, ``art_scope`` collection is used as usual.

    Full-library scopes finish with a section metadata refresh. Narrow banner
    toggles use per-batch path refresh only (no whole-library Plex metadata scan).

    ``skip_determination``: enqueue every scoped id without scanning overlay sidecars
    first (used for settings Apply now so batches exist immediately).
    """
    scope = str(art_scope or "").strip().lower()
    if not scope:
        scope = "coming_soon" if coming_soon_only else "all"
    layout_filter = layout_art if isinstance(layout_art, dict) else None
    session = get_session()
    try:
        effective_art_scope = scope
        if layout_filter and not bool(layout_filter.get("full")):
            ids = collect_placeholder_ids_for_layout_art(
                session,
                kinds=layout_filter.get("kinds") or [],
                variants=layout_filter.get("variants") or [],
            )
            scope = "layout_filtered"
            effective_art_scope = art_scope_for_layout_filter(layout_filter)
        else:
            ids = collect_placeholder_ids_for_art_scope(session, scope)
        if recipe_attachments and ids:
            from services.placeholder_overlay_recipe import filter_placeholder_ids_for_recipe_attachments

            ids = filter_placeholder_ids_for_recipe_attachments(session, ids, list(recipe_attachments))
        if not ids:
            return {
                "ok": True,
                "placeholder_count": 0,
                "enqueued": False,
                "source": source,
                "art_scope": scope,
                "coming_soon_only": scope == "coming_soon",
                "layout_art": layout_filter,
            }
        # Kind-filtered layout refreshes still need section completion like full overlay passes.
        section_completion = art_scope_uses_section_completion_refresh(
            "all" if scope == "layout_filtered" else scope
        )
        phase_task_run_id = task_run_id if task_run_id is not None else placeholder_refresh_task_run_id
        run_id = uuid.uuid4().hex
        batch_index_base = 0
        reuse_existing = False
        if phase_task_run_id is not None:
            # Reuse an in-progress wave (e.g. mat already linked art) without creating an
            # empty working art_backfill when this enqueue finds nothing new.
            try:
                from services.task_run_phases import _load_summary

                summary = _load_summary(int(phase_task_run_id))
                art = summary.get("art_backfill") if isinstance(summary.get("art_backfill"), dict) else {}
                existing_id = str(art.get("run_id") or "").strip()
                if existing_id and str(art.get("status") or "").strip().lower() == "working":
                    run_id = existing_id
                    batch_index_base = max(0, int(art.get("batch_count") or 0))
                    reuse_existing = True
            except Exception as exc:
                logger.debug(f"art backfill run reuse skipped: {exc}", extra={"emoji_type": "debug"})
        extras: dict[str, Any] = {
            ART_BACKFILL_RUN_ID_KEY: run_id,
            ART_BACKFILL_REFRESH_ON_COMPLETION_KEY: section_completion,
            "art_backfill_source": source,
            "art_scope": effective_art_scope if scope == "layout_filtered" else scope,
            "coming_soon_only": scope == "coming_soon",
            "batch_index_base": int(batch_index_base),
        }
        if layout_filter:
            extras["layout_art"] = {
                "full": bool(layout_filter.get("full")),
                "kinds": list(layout_filter.get("kinds") or []),
                "variants": list(layout_filter.get("variants") or []),
                "reason": str(layout_filter.get("reason") or ""),
            }
            if layout_filter.get("recipe_id") is not None:
                extras["layout_art"]["recipe_id"] = int(layout_filter["recipe_id"])
        if task_run_id is not None:
            tid = int(task_run_id)
            extras[FULL_SYNC_TASK_RUN_ID_KEY] = tid
            extras[ART_BACKFILL_TASK_RUN_ID_KEY] = tid
        if placeholder_refresh_task_run_id is not None:
            from services.source_of_truth.placeholder_refresh import PLACEHOLDER_REFRESH_TASK_RUN_ID_KEY

            extras[PLACEHOLDER_REFRESH_TASK_RUN_ID_KEY] = int(placeholder_refresh_task_run_id)
        out = enqueue_placeholder_art_refresh(
            ids,
            session=session,
            merge_into_pending=False,
            payload_extras=extras,
            skip_determination=bool(skip_determination),
        )
        batch_count = int(out.get("jobs_created") or 0)
        queued_count = out.get("placeholder_count")
        if queued_count is None:
            queued_count = len(ids)
        if phase_task_run_id is not None and out.get("ok"):
            try:
                from services.task_live_progress import seed_art_refresh_live_phases

                seed_art_refresh_live_phases(
                    int(phase_task_run_id),
                    skip_determination=bool(skip_determination),
                )
            except Exception as exc:
                logger.debug(f"art live phase seed skipped: {exc}", extra={"emoji_type": "debug"})
            if batch_count > 0:
                if reuse_existing:
                    from services.task_run_phases import note_art_backfill_jobs_enqueued

                    note_art_backfill_jobs_enqueued(
                        int(phase_task_run_id),
                        art_run_id=run_id,
                        placeholder_count=int(queued_count),
                        batch_count=batch_count,
                        source=source,
                    )
                else:
                    from services.task_run_phases import begin_art_backfill_phase

                    begin_art_backfill_phase(
                        int(phase_task_run_id),
                        art_run_id=run_id,
                        placeholder_count=int(queued_count),
                        batch_count=batch_count,
                        source=source,
                        determination_skipped=bool(skip_determination),
                    )
                try:
                    from services.task_live_progress import publish_art_refresh_live

                    publish_art_refresh_live(int(phase_task_run_id), replace_active_units=True)
                except Exception as exc:
                    logger.debug(f"art live progress seed skipped: {exc}", extra={"emoji_type": "debug"})
        out["art_backfill_run_id"] = run_id
        out["batch_count"] = batch_count
        out["enqueued"] = bool(out.get("ok")) and batch_count > 0
        out["art_scope"] = effective_art_scope if scope == "layout_filtered" else scope
        out["coming_soon_only"] = scope == "coming_soon"
        if layout_filter:
            out["layout_art"] = extras.get("layout_art")
        return out
    finally:
        session.close()


def _art_refresh_pending_same_run(session, job: Job, *, run_id: str) -> bool:
    task_run_id = _art_task_run_id_from_payload(job.payload if isinstance(job.payload, dict) else {})
    return not should_finalize_backfill_run(
        session,
        job,
        run_id=run_id,
        job_type=PLACEHOLDER_ART_REFRESH_JOB_TYPE,
        payload_run_id_key=ART_BACKFILL_RUN_ID_KEY,
        task_run_id=task_run_id,
        summary_meta_key="art_backfill",
    )


def _art_refresh_bust_ui_library_cache(*, run_id: str, log_prefix: str) -> None:
    try:
        from services.library_poster_paths import invalidate_library_poster_cache
        from services.postgres.db import get_session
        from services.series_episode_stats_hooks import bump_library_versions_after_bulk

        invalidate_library_poster_cache()
        bump_session = get_session()
        try:
            bump_library_versions_after_bulk(bump_session, movies=True, series=True)
            bump_session.commit()
        finally:
            bump_session.close()
    except Exception as exc:
        logger.warning(
            f"{log_prefix} UI library cache bust failed run_id={run_id}: {exc}",
            extra={"emoji_type": "warning"},
        )


def _art_refresh_ui_bust_if_last_batch(
    session,
    job: Job,
    *,
    run_id: str,
    log_prefix: str = "Placeholder art backfill",
) -> None:
    """For path-scoped narrow runs: bust Placeholdarr UI cache when the last batch finishes."""
    if _art_refresh_pending_same_run(session, job, run_id=run_id):
        return
    _art_refresh_bust_ui_library_cache(run_id=run_id, log_prefix=log_prefix)


def _art_refresh_completion_scan_if_last_batch(
    session,
    job: Job,
    *,
    run_id: str,
    log_prefix: str = "Placeholder art backfill",
) -> None:
    """Finalize bulk art backfill without a force full-section metadata refresh (#181).

    Path + item refreshes run per batch when posters are rewritten. This last-batch
    hook only claims completion, busts UI cache, and finishes the task phase.
    """
    # Capture before commit/close: expire_on_commit would detach Job and make
    # later ``job.id`` access raise DetachedInstanceError (fails the whole batch).
    job_id = int(job.id)
    payload = job.payload if isinstance(job.payload, dict) else {}
    task_run_id = _art_task_run_id_from_payload(payload)
    if not try_claim_backfill_library_completion(
        session,
        job,
        run_id=run_id,
        job_type=PLACEHOLDER_ART_REFRESH_JOB_TYPE,
        payload_run_id_key=ART_BACKFILL_RUN_ID_KEY,
        task_run_id=task_run_id,
        summary_meta_key="art_backfill",
    ):
        return

    try:
        session.commit()
    except Exception:
        session.rollback()

    _art_refresh_bust_ui_library_cache(run_id=run_id, log_prefix=log_prefix)

    if task_run_id:
        from services.task_run_phases import finalize_art_backfill_phase

        finalize_art_backfill_phase(task_run_id, run_id, exclude_job_id=job_id)

    logger.info(
        f"{log_prefix} run complete; skipped force library section refresh "
        f"run_id={run_id} (path/item refreshes cover rewritten art; #181)",
        extra={"emoji_type": "success"},
    )


def _art_refresh_load_work_items(session, ids: list[int], *, art_scope: str) -> list[dict[str, Any]]:
    """Eager-load placeholder + related rows so the handler can close the DB session before HTTP/FS."""
    placeholders = session.query(Placeholder).filter(Placeholder.id.in_(ids)).all()
    items: list[dict[str, Any]] = []
    for placeholder in placeholders:
        if not bool(getattr(placeholder, "has_placeholder", False)):
            continue

        movie = session.query(Movie).get(placeholder.movie_id) if placeholder.movie_id else None
        episode = session.query(Episode).get(placeholder.episode_id) if placeholder.episode_id else None

        if movie and bool(getattr(movie, "has_placeholder", False)):
            path = str(
                getattr(placeholder, "path", "") or getattr(movie, "placeholder_filepath", "") or ""
            ).strip()
            if not path:
                continue
            # Touch attrs used by ensure_movie_art / player refresh while session is open.
            _ = (
                movie.id,
                getattr(movie, "title", None),
                getattr(movie, "year", None),
                getattr(movie, "tmdbid", None),
                getattr(movie, "remote_poster", None),
                getattr(movie, "localized_poster", None),
                getattr(movie, "localized_poster_lang", None),
                getattr(movie, "display_status", None),
                getattr(movie, "plex_id", None),
                getattr(movie, "plex_dummy_id", None),
            )
            items.append({"kind": "movie", "movie": movie, "path": path, "placeholder": placeholder})
            continue

        series = None
        season = None
        path = str(getattr(placeholder, "path", "") or "").strip()
        if episode and bool(getattr(episode, "has_placeholder", False)):
            season = session.query(Season).get(episode.season_id) if episode.season_id else None
            series = session.query(Series).get(season.series_id) if season and season.series_id else None
            if not path:
                path = str(getattr(episode, "placeholder_filepath", "") or "").strip()
            _ = (
                episode.id,
                getattr(episode, "title", None),
                getattr(episode, "still_url", None),
                getattr(episode, "remote_still", None),
                getattr(episode, "display_status", None),
            )
        elif getattr(placeholder, "series_id", None):
            series = session.query(Series).get(placeholder.series_id)
            if getattr(placeholder, "season_id", None):
                season = session.query(Season).get(placeholder.season_id)

        if not series:
            continue

        if season is not None:
            _ = (
                season.id,
                getattr(season, "season_number", None),
                getattr(season, "remote_poster", None),
                getattr(season, "localized_poster", None),
                getattr(season, "localized_poster_lang", None),
            )
        _ = (
            series.id,
            getattr(series, "title", None),
            getattr(series, "tvdbid", None),
            getattr(series, "remote_poster", None),
            getattr(series, "localized_poster", None),
            getattr(series, "localized_poster_lang", None),
            getattr(series, "placeholder_folder", None),
            getattr(series, "plex_id", None),
            getattr(series, "plex_dummy_id", None),
            getattr(series, "display_status", None),
        )
        series_folder = getattr(series, "placeholder_folder", None) or (
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path)))) if path else None
        )
        items.append(
            {
                "kind": "tv",
                "series": series,
                "season": season,
                "episode": episode if episode and bool(getattr(episode, "has_placeholder", False)) else None,
                "path": path,
                "series_folder": series_folder,
                "placeholder": placeholder,
                "write_episode_still": bool(
                    episode
                    and season
                    and path
                    and art_scope_writes_episode_stills(
                        art_scope, getattr(placeholder, "display_status", None)
                    )
                ),
            }
        )
    return items


def _placeholder_art_stamps_metadata_clock(payload: dict[str, Any]) -> bool:
    """Calendar art updates Coming Soon labels only; do not reset N-day metadata clocks."""
    src = str(payload.get("art_backfill_source") or "").strip().lower()
    return not (src.startswith("calendar") or ":calendar" in src)


def _art_refresh_release_handler_session(session) -> None:
    """Return the worker pool connection before long HTTP/FS work."""
    try:
        session.commit()
    except Exception:
        try:
            session.rollback()
        except Exception:
            pass
    try:
        session.close()
    except Exception:
        pass


def process_placeholder_art_refresh_job(session, job: Job) -> dict:
    payload = job.payload if isinstance(job.payload, dict) else {}
    placeholder_ids = payload.get("placeholder_ids") or []
    ids = [int(pid) for pid in placeholder_ids if pid is not None]
    if not ids:
        return {"ok": False, "reason": "no_placeholder_ids"}

    job_id_val = getattr(job, "id", None)
    job_id_int = int(job_id_val) if isinstance(job_id_val, int) else None

    idem_key: str | None = None
    idem_claim_committed = False
    try:
        if job_id_int is not None:
            idem_key = placeholder_art_refresh_idempotency_key(job_id=job_id_int)
            if not try_claim_processed_key(session, idem_key, job_type=PLACEHOLDER_ART_REFRESH_JOB_TYPE):
                logger.info(
                    f"placeholder_art_refresh job_id={job_id_int} skipped — already processed",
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
        logger.debug(f"placeholder_art_refresh idempotency skipped: {exc}", extra={"emoji_type": "debug"})

    from types import SimpleNamespace

    from services.task_run_phases import accumulate_art_backfill_counts, empty_art_counts

    art_scope = str(payload.get("art_scope") or "all").strip().lower() or "all"
    stamp_recheck_clock = _placeholder_art_stamps_metadata_clock(payload)
    layout_art = payload.get("layout_art") if isinstance(payload.get("layout_art"), dict) else None
    recipe_token = None
    bake_ctx_token = None
    recipe_id: int | None = None
    if isinstance(layout_art, dict) and layout_art.get("recipe_id") is not None:
        try:
            recipe_id = int(layout_art["recipe_id"])
        except (TypeError, ValueError):
            recipe_id = None
    if recipe_id is not None:
        from services.placeholder_overlay_recipe import reset_active_overlay_recipe_id, set_active_overlay_recipe_id

        recipe_token = set_active_overlay_recipe_id(recipe_id)
    from datetime import date as date_cls

    from services.app_timezone import local_today
    from services.art_determine_context import ArtDetermineContext, reset_bake_art_ctx, set_bake_art_ctx

    bake_today = local_today()
    if not isinstance(bake_today, date_cls):
        bake_today = date_cls.today()
    bake_ctx = ArtDetermineContext(today=bake_today)
    if recipe_id is not None:
        bake_ctx.bind_overlay_recipe(int(recipe_id))
    bake_ctx_token = set_bake_art_ctx(bake_ctx)
    write_series_posters = layout_art_writes_series_posters(layout_art)
    write_episode_stills = layout_art_writes_episode_stills(layout_art)
    work_items = _art_refresh_load_work_items(session, ids, art_scope=art_scope)
    n_total = len(work_items)
    logger.info(
        f"Placeholder art bake started job_id={job_id_int} items={n_total} "
        f"recipe_id={recipe_id if recipe_id is not None else '-'} art_scope={art_scope}",
        extra={"emoji_type": "info"},
    )
    # Capture job fields before close: expire_on_commit would break later job.payload access.
    job_ref = SimpleNamespace(id=job_id_int, payload=payload)
    # Detach loaded rows, then return the pool connection before HTTP/image I/O.
    try:
        session.expunge_all()
    except Exception:
        pass
    _art_refresh_release_handler_session(session)

    wrote = 0
    batch_counts = empty_art_counts()
    refresh_paths: set[str] = set()
    rewritten_movies: list = []
    rewritten_series: list = []
    sidecar_refresh_movies: list = []
    sidecar_refresh_series: list = []
    api_deliver_movies: list[tuple] = []
    api_deliver_series: list[tuple] = []
    processed_movies: set[int] = set()
    processed_series: set[int] = set()
    series_season_only_bake: set[int] = set()
    loop_pos = [0]
    started = time.monotonic()
    stop_hb = threading.Event()
    task_run_id_for_live = _art_task_run_id_from_payload(payload)
    try:
        batch_index = int(payload.get("batch_index") or 0)
    except Exception:
        batch_index = 0
    if batch_index <= 0 and task_run_id_for_live is not None:
        # Fallback when older jobs lack stamps: use job id ordinal as a stable label.
        batch_index = int(job_id_int or 0)

    if task_run_id_for_live is not None and batch_index > 0:
        _publish_art_batch_live(
            task_run_id_for_live,
            batch_index=batch_index,
            done=0,
            total=max(1, n_total),
            status="working",
            recipe_id=recipe_id,
        )

    def _heartbeat():
        while not stop_hb.wait(ART_LIVE_HEARTBEAT_S):
            logger.verbose(
                f"placeholder_art_refresh job_id={job_id_int}: still running "
                f"progress={loop_pos[0]}/{n_total} wrote={wrote} "
                f"elapsed_s={time.monotonic() - started:.1f}",
                extra={"emoji_type": "processing"},
            )
            if task_run_id_for_live is not None and batch_index > 0:
                _publish_art_batch_live(
                    task_run_id_for_live,
                    batch_index=batch_index,
                    done=int(loop_pos[0]),
                    total=max(1, n_total),
                    status="working",
                    recipe_id=recipe_id,
                )

    hb_thread = None
    if n_total:
        hb_thread = threading.Thread(
            target=_heartbeat,
            name=f"art-refresh-hb-{job_id_int}",
            daemon=True,
        )
        hb_thread.start()

    from services.task_run_cancel import TaskRunCancelled, ensure_task_run_not_cancelled
    from services.worker import is_claim_revoked

    def _profile_key_for_entity(*, media_kind: str, coming_soon: bool) -> str:
        if recipe_id is not None:
            try:
                from services.overlay_recipes import get_recipe, recipe_profile_key

                row = get_recipe(int(recipe_id))
                if row is not None:
                    return recipe_profile_key(row)
            except Exception:
                pass
        from services.poster_layouts import pick_profile_key

        return pick_profile_key(media_kind, coming_soon=coming_soon)

    cancelled = False
    try:
        for item in work_items:
            loop_pos[0] += 1
            if task_run_id_for_live is not None:
                ensure_task_run_not_cancelled(task_run_id_for_live)
            if job_id_int is not None and is_claim_revoked(job_id_int):
                raise TaskRunCancelled(f"job_id={job_id_int} claim revoked")

            if item.get("kind") == "movie":
                movie = item.get("movie")
                path = str(item.get("path") or "").strip()
                if not movie or not path:
                    continue
                mid = int(movie.id)
                if mid in processed_movies:
                    continue
                processed_movies.add(mid)
                folder = os.path.dirname(os.path.abspath(path))
                from services.placeholder_poster_art import _movie_or_episode_banner_state

                _text, coming_soon, _cs = _movie_or_episode_banner_state(None, movie=movie)
                if not coming_soon:
                    from services.placeholder_art_delivery import strip_composited_sidecar_for_released

                    strip_composited_sidecar_for_released(folder, media_kind="movie")
                result = ensure_movie_art(
                    movie,
                    path,
                    stamp_recheck_clock=stamp_recheck_clock,
                )
                pk = _profile_key_for_entity(media_kind="movie", coming_soon=bool(coming_soon))
                api_deliver_movies.append(
                    (movie, folder, bool(coming_soon), pk, item.get("placeholder"))
                )
                if result.wrote_any:
                    wrote += 1
                    title = str(getattr(movie, "title", "") or "").strip() or os.path.basename(path)
                    logger.debug(
                        f'Placeholder art bake: movie "{title}" poster wrote path={path!r} '
                        f"recipe_id={recipe_id if recipe_id is not None else '-'}",
                        extra={"emoji_type": "debug"},
                    )
                    rewritten_movies.append(movie)
                    for k, v in result.art_counts.items():
                        batch_counts[k] = int(batch_counts.get(k, 0)) + int(v)
                    refresh_paths.add(folder)
                from services.placeholder_art_delivery import sidecar_refresh_needed

                if result.wrote_any and sidecar_refresh_needed(bool(coming_soon)):
                    sidecar_refresh_movies.append(movie)
                continue

            series = item.get("series")
            season = item.get("season")
            episode = item.get("episode")
            path = str(item.get("path") or "").strip()
            series_folder = item.get("series_folder")
            if not series:
                continue

            sid = int(series.id)
            series_folder_abs = os.path.abspath(str(series_folder or "")) if series_folder else ""
            from services.placeholder_poster_art import (
                _series_or_season_banner_state,
                ensure_season_art,
                season_art_needs_refresh,
                series_art_needs_refresh,
                series_poster_only_art_needs_refresh,
            )

            _stext, coming_soon_tv, _slabel = _series_or_season_banner_state(
                None, series=series, season=season
            )
            if sid not in processed_series:
                processed_series.add(sid)
                series_result = None
                if write_series_posters is not False and series_folder_abs:
                    if not coming_soon_tv:
                        from services.placeholder_art_delivery import strip_composited_sidecar_for_released

                        strip_composited_sidecar_for_released(series_folder_abs, media_kind="tv")
                    series_needs = series_art_needs_refresh(series, series_folder=series_folder_abs)
                    show_poster_needs = series_poster_only_art_needs_refresh(
                        series, series_folder=series_folder_abs
                    )
                    overlay_due = bool(getattr(series, "overlay_recheck_due", False))
                    if series_needs and (show_poster_needs or overlay_due):
                        series_result = ensure_series_art(
                            series,
                            series_folder=series_folder,
                            stamp_recheck_clock=stamp_recheck_clock,
                        )
                    elif series_needs:
                        series_season_only_bake.add(sid)
                    pk_tv = _profile_key_for_entity(media_kind="tv", coming_soon=bool(coming_soon_tv))
                    api_deliver_series.append(
                        (series, series_folder_abs, bool(coming_soon_tv), pk_tv, item.get("placeholder"))
                    )
                if series_result is not None and series_result.wrote_any:
                    wrote += 1
                    stitle = str(getattr(series, "title", "") or "").strip() or str(series_folder or "")
                    logger.debug(
                        f'Placeholder art bake: series "{stitle}" posters wrote folder={series_folder!r} '
                        f"recipe_id={recipe_id if recipe_id is not None else '-'}",
                        extra={"emoji_type": "debug"},
                    )
                    rewritten_series.append(series)
                    for k, v in series_result.art_counts.items():
                        batch_counts[k] = int(batch_counts.get(k, 0)) + int(v)
                    if series_folder_abs:
                        refresh_paths.add(series_folder_abs)
                    from services.placeholder_art_delivery import sidecar_refresh_needed

                    if sidecar_refresh_needed(bool(coming_soon_tv)):
                        sidecar_refresh_series.append(series)

            if (
                season
                and series_folder_abs
                and sid in series_season_only_bake
                and season_art_needs_refresh(season, series, series_folder_abs)
            ):
                season_only_result = ensure_season_art(
                    season,
                    series,
                    series_folder_abs,
                    stamp_recheck_clock=stamp_recheck_clock,
                )
                if season_only_result.wrote_any:
                    wrote += 1
                    for k, v in season_only_result.art_counts.items():
                        batch_counts[k] = int(batch_counts.get(k, 0)) + int(v)
                    refresh_paths.add(series_folder_abs)

            if not episode or not season or not path:
                continue
            if write_episode_stills is False:
                continue
            if write_episode_stills is None and not item.get("write_episode_still"):
                continue

            still_result = ensure_episode_still_art(
                episode,
                season,
                series,
                path,
                stamp_recheck_clock=stamp_recheck_clock,
            )
            if still_result.wrote_any:
                wrote += 1
                for k, v in still_result.art_counts.items():
                    batch_counts[k] = int(batch_counts.get(k, 0)) + int(v)
                refresh_paths.add(os.path.dirname(os.path.abspath(path)))
                # Episode thumbs live under the show; refresh series art agents too.
                if series not in rewritten_series:
                    rewritten_series.append(series)
    except TaskRunCancelled:
        cancelled = True
        logger.info(
            f"placeholder_art_refresh job_id={job_id_int} stopped early "
            f"progress={loop_pos[0]}/{n_total} wrote={wrote}",
            extra={"emoji_type": "info"},
        )
        # Watchdog / claim revoke: freeze the batch bar as failed (not stuck working).
        if (
            task_run_id_for_live is not None
            and batch_index > 0
            and job_id_int is not None
            and is_claim_revoked(int(job_id_int))
        ):
            _publish_art_batch_live(
                task_run_id_for_live,
                batch_index=batch_index,
                done=int(loop_pos[0]),
                total=max(1, n_total),
                status="failed",
                reason="timed_out",
                recipe_id=recipe_id,
            )
    except Exception:
        if idem_claim_committed and idem_key:
            release_sess = get_session()
            try:
                release_idempotency_after_failed_claim(release_sess, idem_key)
                try:
                    release_sess.commit()
                except Exception:
                    release_sess.rollback()
            finally:
                try:
                    release_sess.close()
                except Exception:
                    pass
            idem_claim_committed = False
        raise
    finally:
        stop_hb.set()
        if recipe_token is not None:
            from services.placeholder_overlay_recipe import reset_active_overlay_recipe_id

            reset_active_overlay_recipe_id(recipe_token)
        if bake_ctx_token is not None:
            reset_bake_art_ctx(bake_ctx_token)

    if work_items:
        sync_folders = set(refresh_paths)
        for item in work_items:
            ph = item.get("placeholder")
            p_raw = str(getattr(ph, "path", "") or "").strip() if ph is not None else ""
            if p_raw:
                f_dir = os.path.dirname(os.path.abspath(p_raw))
                if f_dir:
                    sync_folders.add(f_dir)
            ser = item.get("series")
            sf_raw = str(getattr(ser, "placeholder_folder", "") or "").strip() if ser is not None else ""
            if sf_raw:
                sync_folders.add(os.path.abspath(sf_raw))
        if sync_folders:
            _sync_baked_art_meta_cache(work_items, sync_folders)

    bulk_completion = bool(payload.get(ART_BACKFILL_REFRESH_ON_COMPLETION_KEY))
    run_id = str(payload.get(ART_BACKFILL_RUN_ID_KEY) or "").strip()
    task_run_id_raw = task_run_id_for_live
    items_in_batch = max(int(loop_pos[0]), int(n_total or 0))
    # Do not mark the batch done after cancel: abandon freezes live instead.
    if task_run_id_raw is not None and run_id and not cancelled:
        try:
            batch_total = max(1, int(n_total or 0))
            batch_done = items_in_batch if items_in_batch > 0 else batch_total
            # Counters + live done bar in one locked summary write (avoids lost batches_done).
            accumulate_art_backfill_counts(
                int(task_run_id_raw),
                run_id,
                batch_counts,
                exclude_job_id=int(job_id_int or 0),
                items_processed=items_in_batch,
                completed_batch=(
                    {
                        "index": int(batch_index),
                        "done": int(batch_done),
                        "total": int(batch_total),
                        "status": "done",
                        "recipe_id": int(recipe_id) if recipe_id is not None else None,
                    }
                    if batch_index > 0
                    else None
                ),
            )
        except Exception as exc:
            logger.debug(f"art backfill phase stats update skipped: {exc}", extra={"emoji_type": "debug"})

    if cancelled:
        return {
            "ok": True,
            "cancelled": True,
            "wrote": wrote,
            "scanned": int(loop_pos[0]),
            "series_count": len(processed_series),
        }

    if api_deliver_movies or api_deliver_series:
        from services.placeholder_art_delivery import (
            deliver_placeholder_movie_poster,
            deliver_placeholder_series_poster,
        )
        from services.postgres.db import session_scope

        for movie, folder, cs, pk, ph in api_deliver_movies:
            try:
                with session_scope() as deliver_session:
                    deliver_placeholder_movie_poster(
                        deliver_session,
                        movie=movie,
                        folder=folder,
                        coming_soon=cs,
                        profile_key=pk,
                        recipe_id=recipe_id,
                        placeholder=ph,
                    )
            except Exception as exc:
                logger.debug(
                    f"placeholder API movie delivery failed movie_id={getattr(movie, 'id', None)}: {exc}",
                    extra={"emoji_type": "debug"},
                )
        for series, folder, cs, pk, ph in api_deliver_series:
            try:
                with session_scope() as deliver_session:
                    deliver_placeholder_series_poster(
                        deliver_session,
                        series=series,
                        series_folder=folder,
                        coming_soon=cs,
                        profile_key=pk,
                        recipe_id=recipe_id,
                        placeholder=ph,
                    )
            except Exception as exc:
                logger.debug(
                    f"placeholder API series delivery failed series_id={getattr(series, 'id', None)}: {exc}",
                    extra={"emoji_type": "debug"},
                )

    # Always path/item refresh rewritten art (#181). Bulk runs used to defer to a
    # force full-section metadata refresh on the last batch.
    if refresh_paths:
        try:
            refresh_all_paths(
                refresh_paths,
                update_type="Modified",
                include_plex=True,
                include_jellyfin=True,
                include_emby=True,
            )
        except Exception as exc:
            logger.warning(f"placeholder_art_refresh path refresh failed: {exc}", extra={"emoji_type": "warning"})

    # Plex Coming Soon: sidecar-only; item refresh so Plex picks up folder poster.jpg.
    if sidecar_refresh_movies or sidecar_refresh_series:
        try:
            refresh_players_after_local_art_rewrite(
                movies=sidecar_refresh_movies,
                series_rows=sidecar_refresh_series,
            )
        except Exception as exc:
            logger.warning(
                f"placeholder_art_refresh sidecar player refresh failed: {exc}",
                extra={"emoji_type": "warning"},
            )

    if run_id:
        finish_session = get_session()
        try:
            if bulk_completion:
                _art_refresh_completion_scan_if_last_batch(finish_session, job_ref, run_id=run_id)
            else:
                # Narrow banner toggles: path refresh above; bust UI cache on the last batch.
                _art_refresh_ui_bust_if_last_batch(finish_session, job_ref, run_id=run_id)
        finally:
            try:
                finish_session.close()
            except Exception:
                pass

    logger.info(
        f"Placeholder art bake done job_id={job_id_int} scanned={n_total} wrote={wrote} "
        f"movies={len(processed_movies)} series={len(processed_series)} "
        f"recipe_id={recipe_id if recipe_id is not None else '-'}",
        extra={"emoji_type": "info"},
    )
    return {"ok": True, "wrote": wrote, "scanned": n_total, "series_count": len(processed_series)}
