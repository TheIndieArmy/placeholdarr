"""Targeted direct status projection on Plex/Jellyfin/Emby after NFO updates.

Uses cached server item ids when present, otherwise resolves items by TMDB (movies)
or TVDB + season/episode (TV), matching how libraries are keyed in practice.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from core.config import settings
from core.logger import logger
from services.media_servers.emby import emby_search_items, update_emby_item_text
from services.media_servers.jellyfin import (
    jellyfin_get_item_fields,
    jellyfin_search_items,
    update_jellyfin_item_text,
)
from services.media_servers.plex import PlexMetadataRefreshResult, update_plex_item_text
from services.media_servers.refresh import refresh_all_paths, refresh_selected_sections
from services.media_servers.plex_identity import (
    persist_episode_hierarchy_plex_identity,
    persist_movie_plex_identity,
)
from services.media_servers.plex_lookup import find_episode_by_series_tvdb, find_movie_by_id
from services.messages.context import build_projection_context
from services.postgres.models import Episode, Movie, Placeholder, Season, Series
from services.status_projection import project_summary, project_title


def _jellyfin_coalesce_cached_dummy_id(entity: object) -> str:
    """Placeholder-library Jellyfin item id only (#241 parity with Plex ``plex_dummy_id``)."""
    return str(getattr(entity, "jellyfin_dummy_id", "") or "").strip()


def _placeholder_library_parent_id(folder: str | None, server_type: str) -> str | None:
    from services.library_destinations import placeholder_library_for_folder

    text = str(folder or "").strip()
    if not text:
        return None
    lib = placeholder_library_for_folder(text, server_type)
    if lib is None:
        return None
    return str(lib).strip()


def _plex_coalesce_cached_rating_key(entity: object) -> str:
    """Return the cached placeholder-library Plex ratingKey for status projection.

    Uses ``plex_dummy_id`` only. Never falls back to ``plex_id``, which may hold
    a real-library ratingKey stamped from real-file playback (#241). When
    ``plex_dummy_id`` is empty, callers re-resolve in configured placeholder
    Plex sections instead of locking placeholder text onto a real item.
    """
    return str(getattr(entity, "plex_dummy_id", "") or "").strip()


def _first_item_id(items: list[dict[str, Any]]) -> str | None:
    for it in items:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("Id") or "").strip()
        if iid:
            return iid
    return None


def _provider_values(item: dict[str, Any], *keys: str) -> set[str]:
    provider_ids = item.get("ProviderIds") if isinstance(item, dict) else None
    if not isinstance(provider_ids, dict):
        return set()
    out: set[str] = set()
    for key in keys:
        val = str(provider_ids.get(key) or "").strip().lower()
        if val:
            out.add(val)
    return out


def _movie_provider_match(item: dict[str, Any], movie: Movie) -> bool:
    want_tmdb = str(int(getattr(movie, "tmdbid", 0) or 0)).strip().lower()
    want_imdb = str(getattr(movie, "imdbid", "") or "").strip().lower()
    tmdb_vals = _provider_values(item, "Tmdb", "TmdbId", "MovieDb")
    imdb_vals = _provider_values(item, "Imdb", "ImdbId")
    return bool((want_tmdb and want_tmdb in tmdb_vals) or (want_imdb and want_imdb in imdb_vals))


def _series_provider_match(item: dict[str, Any], series: Series) -> bool:
    want_tvdb = str(int(getattr(series, "tvdbid", 0) or 0)).strip().lower()
    if not want_tvdb:
        return False
    tvdb_vals = _provider_values(item, "Tvdb", "TvdbId")
    return want_tvdb in tvdb_vals


def _episode_provider_match(item: dict[str, Any], episode: Episode) -> bool:
    want_tvdb_raw = getattr(episode, "sonarr_episode_tvdbid", None)
    if want_tvdb_raw is None:
        return False
    try:
        want_tvdb = str(int(want_tvdb_raw)).strip().lower()
    except (TypeError, ValueError):
        return False
    if not want_tvdb:
        return False
    tvdb_vals = _provider_values(item, "Tvdb", "TvdbId")
    return want_tvdb in tvdb_vals


def _pick_jellyfin_movie_item_id(movie: Movie, items: list[dict[str, Any]]) -> str | None:
    """Prefer exact provider-id match only (fail-safe)."""
    if not isinstance(items, list) or not items:
        return None
    for it in items:
        if not isinstance(it, dict):
            continue
        if _movie_provider_match(it, movie):
            iid = str(it.get("Id") or "").strip()
            if iid:
                return iid
    return None


def _pick_jellyfin_series_item_id(series: Series, items: list[dict[str, Any]]) -> str | None:
    if not isinstance(items, list) or not items:
        return None
    for it in items:
        if not isinstance(it, dict):
            continue
        if _series_provider_match(it, series):
            iid = str(it.get("Id") or "").strip()
            if iid:
                return iid
    return None


def _find_jellyfin_movie_item_id(movie: Movie, *, parent_id: str | None = None) -> str | None:
    cached = _jellyfin_coalesce_cached_dummy_id(movie)
    if cached:
        cached_item = jellyfin_get_item_fields(cached, fields="ProviderIds,Name,ProductionYear")
        if isinstance(cached_item, dict) and _movie_provider_match(cached_item, movie):
            return cached
        logger.debug(
            f"Jellyfin cached movie id mismatch movie_id={getattr(movie, 'id', None)} cached_item_id={cached}; re-resolving",
            extra={"emoji_type": "debug"},
        )
    tmdb = int(getattr(movie, "tmdbid", 0) or 0)
    imdb = str(getattr(movie, "imdbid", "") or "").strip().lower()
    title = str(getattr(movie, "title", "") or "").strip()
    year = int(getattr(movie, "year", 0) or 0)
    if not tmdb and not imdb:
        return None
    # Jellyfin does not reliably support provider-id equality filters at query time.
    # Use documented GetItems filters, then perform exact ProviderIds match client-side.
    search_terms: list[str] = []
    if title:
        search_terms.append(title)
        if ":" in title:
            search_terms.append(title.split(":", 1)[0].strip())
    search_terms.append("")

    seen_ids: set[str] = set()
    for term in search_terms:
        query: dict[str, Any] = {
            "recursive": "true",
            "includeItemTypes": "Movie",
            "fields": "ProviderIds,Name,ProductionYear,Path",
            "limit": 100,
            "hasTmdbId": "true",
        }
        pid = str(parent_id or "").strip()
        if pid:
            query["parentId"] = pid
        if year:
            query["years"] = str(year)
        if term:
            query["searchTerm"] = term
        items = jellyfin_search_items(query)
        deduped: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            iid = str(it.get("Id") or "").strip()
            if iid and iid in seen_ids:
                continue
            if iid:
                seen_ids.add(iid)
            deduped.append(it)
        hit = _pick_jellyfin_movie_item_id(movie, deduped)
        if hit:
            return hit
    return None


def _find_emby_movie_item_id(
    movie: Movie,
    placeholder: Placeholder | None = None,
    *,
    parent_id: str | None = None,
) -> str | None:
    if placeholder is not None:
        cached_ph = str(getattr(placeholder, "emby_placeholder_id", "") or "").strip()
        if cached_ph:
            return cached_ph
    tmdb = int(getattr(movie, "tmdbid", 0) or 0)
    if not tmdb:
        return None
    pid = str(parent_id or "").strip()
    for key in (
        f"Tmdb-{tmdb}",
        f"MovieDb-{tmdb}",
        f"Tmdb.{tmdb}",
        f"tmdb.{tmdb}",
        f"MovieDb.{tmdb}",
    ):
        params: dict[str, Any] = {
            "Recursive": "true",
            "IncludeItemTypes": "Movie",
            "AnyProviderIdEquals": key,
            "Limit": 5,
        }
        if pid:
            params["ParentId"] = pid
        items = emby_search_items(params)
        hit = _first_item_id(items)
        if hit:
            return hit
    return None


def _find_jellyfin_series_item_id(series: Series, *, parent_id: str | None = None) -> str | None:
    cached = _jellyfin_coalesce_cached_dummy_id(series)
    if cached:
        cached_item = jellyfin_get_item_fields(cached, fields="ProviderIds,Name")
        if isinstance(cached_item, dict) and _series_provider_match(cached_item, series):
            return cached
        logger.debug(
            f"Jellyfin cached series id mismatch series_id={getattr(series, 'id', None)} cached_item_id={cached}; re-resolving",
            extra={"emoji_type": "debug"},
        )
    tvdb = int(getattr(series, "tvdbid", 0) or 0)
    title = str(getattr(series, "title", "") or "").strip()
    year = int(getattr(series, "year", 0) or 0)
    if not tvdb:
        return None
    search_terms: list[str] = []
    if title:
        search_terms.append(title)
    search_terms.append("")
    seen_ids: set[str] = set()
    for term in search_terms:
        query: dict[str, Any] = {
            "recursive": "true",
            "includeItemTypes": "Series",
            "fields": "ProviderIds,Name,ProductionYear,Path",
            "limit": 100,
            "hasTvdbId": "true",
        }
        pid = str(parent_id or "").strip()
        if pid:
            query["parentId"] = pid
        if year:
            query["years"] = str(year)
        if term:
            query["searchTerm"] = term
        items = jellyfin_search_items(query)
        deduped: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            iid = str(it.get("Id") or "").strip()
            if iid and iid in seen_ids:
                continue
            if iid:
                seen_ids.add(iid)
            deduped.append(it)
        hit = _pick_jellyfin_series_item_id(series, deduped)
        if hit:
            return hit
    return None


def _find_emby_series_item_id(series: Series, *, parent_id: str | None = None) -> str | None:
    # No persisted Emby series id on Series rows; resolve via TVDB like path-based flows.
    tvdb = int(getattr(series, "tvdbid", 0) or 0)
    if not tvdb:
        return None
    pid = str(parent_id or "").strip()
    for key in (f"Tvdb-{tvdb}", f"tvdb-{tvdb}", f"Tvdb.{tvdb}", f"tvdb.{tvdb}"):
        params: dict[str, Any] = {
            "Recursive": "true",
            "IncludeItemTypes": "Series",
            "AnyProviderIdEquals": key,
            "Limit": 5,
        }
        if pid:
            params["ParentId"] = pid
        items = emby_search_items(params)
        hit = _first_item_id(items)
        if hit:
            return hit
    return None


def _find_jellyfin_episode_item_id(
    series: Series,
    season: Season,
    episode: Episode,
    *,
    scope: Literal["real", "placeholder"] = "placeholder",
) -> str | None:
    cached = str(getattr(episode, "jellyfin_id", "") or "").strip()
    if cached:
        cached_item = jellyfin_get_item_fields(
            cached,
            fields="ProviderIds,SeriesId,ParentIndexNumber,IndexNumber,Name,Path",
        )
        if isinstance(cached_item, dict):
            if _episode_provider_match(cached_item, episode):
                return cached
            cached_series = str(cached_item.get("SeriesId") or "").strip()
            season_ok = int(cached_item.get("ParentIndexNumber") or 0) == int(getattr(season, "season_number", 0) or 0)
            episode_ok = int(cached_item.get("IndexNumber") or 0) == int(getattr(episode, "episode_number", 0) or 0)
            if cached_series and season_ok and episode_ok:
                return cached
        logger.debug(
            f"Jellyfin cached episode id mismatch episode_id={getattr(episode, 'id', None)} cached_item_id={cached}; re-resolving",
            extra={"emoji_type": "debug"},
        )
    jf_lib: str | None
    if scope == "placeholder":
        jf_lib = _placeholder_library_parent_id(getattr(series, "placeholder_folder", None), "jellyfin")
    else:
        jf_lib = None
    parent_series_id = _find_jellyfin_series_item_id(series, parent_id=jf_lib)
    if not parent_series_id:
        return None
    items = jellyfin_search_items(
        {
            "parentId": parent_series_id,
            "includeItemTypes": "Episode",
            "recursive": "true",
            "fields": "SeriesId,ParentIndexNumber,IndexNumber,ProviderIds,Path",
            "limit": 200,
        }
    )
    exact_matches: list[str] = []
    tvdb_matches: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        iid = str(item.get("Id") or "").strip()
        if not iid:
            continue
        series_id = str(item.get("SeriesId") or "").strip()
        s_ok = int(item.get("ParentIndexNumber") or 0) == int(season.season_number or 0)
        e_ok = int(item.get("IndexNumber") or 0) == int(episode.episode_number or 0)
        if series_id == str(parent_series_id) and s_ok and e_ok:
            exact_matches.append(iid)
            if _episode_provider_match(item, episode):
                tvdb_matches.append(iid)
    if len(tvdb_matches) == 1:
        return tvdb_matches[0]
    if len(exact_matches) == 1:
        return exact_matches[0]
    return None


def _find_emby_episode_item_id(
    series: Series,
    season: Season,
    episode: Episode,
    placeholder: Placeholder | None = None,
    *,
    scope: Literal["real", "placeholder"] = "placeholder",
) -> str | None:
    if placeholder is not None:
        cached_ph = str(getattr(placeholder, "emby_placeholder_id", "") or "").strip()
        if cached_ph:
            return cached_ph
    etvdb = getattr(episode, "sonarr_episode_tvdbid", None)
    if etvdb is not None:
        try:
            eid = int(etvdb)
            for key in (f"Tvdb-{eid}", f"tvdb-{eid}", f"Tvdb.{eid}", f"tvdb.{eid}"):
                items = emby_search_items(
                    {
                        "Recursive": "true",
                        "IncludeItemTypes": "Episode",
                        "AnyProviderIdEquals": key,
                        "Limit": 5,
                    }
                )
                hit = _first_item_id(items)
                if hit:
                    return hit
        except (TypeError, ValueError):
            pass

    em_lib: str | None
    if scope == "placeholder":
        em_lib = _placeholder_library_parent_id(getattr(series, "placeholder_folder", None), "emby")
    else:
        em_lib = None
    parent_series_id = _find_emby_series_item_id(series, parent_id=em_lib)
    if not parent_series_id:
        return None
    items = emby_search_items(
        {
            "ParentId": parent_series_id,
            "IncludeItemTypes": "Episode",
            "ParentIndexNumber": int(season.season_number),
            "IndexNumber": int(episode.episode_number),
            "Limit": 10,
        }
    )
    return _first_item_id(items)


def _projected_display_status(placeholder: Placeholder) -> str:
    from services.status_projection import resolve_display_status

    status = str(getattr(placeholder, "display_status", "") or "").strip()
    reason = str(getattr(placeholder, "display_reason", "") or "").strip() or None
    # Pass enum-or-reason into project_title/project_summary (same as NFO refresh).
    return resolve_display_status(status, reason) or "REQUEST"


def _runtime_minutes_movie(movie: Movie) -> int | None:
    v = getattr(movie, "radarr_runtime", None)
    try:
        n = int(v) if v is not None else 0
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _runtime_minutes_episode(episode: Episode, series: Series) -> int | None:
    for src in (episode, series):
        v = getattr(src, "sonarr_runtime", None)
        try:
            n = int(v) if v is not None else 0
        except (TypeError, ValueError):
            continue
        if n > 0:
            return n
    return None


def _project_text(
    base_title: str | None,
    base_summary: str | None,
    status: str,
    *,
    suffix_template_key: str = "title.suffix.movie",
    runtime_minutes: int | None = None,
    media_context: dict | None = None,
) -> tuple[str, str]:
    return project_title(
        base_title or "",
        status,
        suffix_template_key=suffix_template_key,
        runtime_minutes=runtime_minutes,
        media_context=media_context,
    ), project_summary(
        base_summary or "",
        status,
        runtime_minutes=runtime_minutes,
        media_context=media_context,
    )


@dataclass
class ProjectionFallbackAccumulator:
    plex_movie: bool = False
    plex_episode: bool = False
    jellyfin_movie: bool = False
    jellyfin_episode: bool = False
    emby_movie: bool = False
    emby_episode: bool = False
    failed_paths: set[str] = field(default_factory=set)
    _current_path: str = ""

    def has_failures(self) -> bool:
        return any(
            (
                self.plex_movie,
                self.plex_episode,
                self.jellyfin_movie,
                self.jellyfin_episode,
                self.emby_movie,
                self.emby_episode,
            )
        )


@dataclass
class ProjectionBatchSummary:
    plex_ok: int = 0
    plex_failed: int = 0
    plex_disabled: int = 0
    jellyfin_ok: int = 0
    jellyfin_failed: int = 0
    jellyfin_disabled: int = 0
    emby_ok: int = 0
    emby_failed: int = 0
    emby_disabled: int = 0


def _summary_mark(summary: ProjectionBatchSummary, server: str, ok: bool) -> None:
    if server == "plex":
        summary.plex_ok += 1 if ok else 0
        summary.plex_failed += 0 if ok else 1
        return
    if server == "jellyfin":
        summary.jellyfin_ok += 1 if ok else 0
        summary.jellyfin_failed += 0 if ok else 1
        return
    if server == "emby":
        summary.emby_ok += 1 if ok else 0
        summary.emby_failed += 0 if ok else 1
        return


def _mark_fallback(acc: ProjectionFallbackAccumulator, server: str, media_type: str) -> None:
    path = str(getattr(acc, "_current_path", "") or "").strip()
    if path:
        acc.failed_paths.add(path)
    if server == "plex":
        if media_type == "movie":
            acc.plex_movie = True
        else:
            acc.plex_episode = True
        return
    if server == "jellyfin":
        if media_type == "movie":
            acc.jellyfin_movie = True
        else:
            acc.jellyfin_episode = True
        return
    if server == "emby":
        if media_type == "movie":
            acc.emby_movie = True
        else:
            acc.emby_episode = True


def _push_movie(
    session,
    movie: Movie,
    placeholder: Placeholder,
    fallback: ProjectionFallbackAccumulator,
    summary: ProjectionBatchSummary,
) -> None:
    status = _projected_display_status(placeholder)
    runtime_minutes = _runtime_minutes_movie(movie) if status.strip().upper() == "REQUEST" else None
    media_ctx = build_projection_context(movie=movie, runtime_minutes=runtime_minutes)
    projected_title, projected_summary = _project_text(
        getattr(movie, "title", None),
        getattr(movie, "radarr_overview", None),
        status,
        suffix_template_key="title.suffix.movie",
        runtime_minutes=runtime_minutes,
        media_context=media_ctx,
    )

    if getattr(settings, "jellyfin_enabled", False):
        jf_lib = _placeholder_library_parent_id(getattr(movie, "placeholder_folder", None), "jellyfin")
        jf = _jellyfin_coalesce_cached_dummy_id(movie)
        if not jf:
            jf = _find_jellyfin_movie_item_id(movie, parent_id=jf_lib)
        if jf:
            if _jellyfin_coalesce_cached_dummy_id(movie) != str(jf):
                movie.jellyfin_dummy_id = str(jf)
                session.add(movie)
                session.flush()
            jf_ok = update_jellyfin_item_text(jf, title=projected_title, overview=projected_summary)
            _summary_mark(summary, "jellyfin", jf_ok)
            if jf_ok:
                logger.debug(
                    "Jellyfin: updated movie title/summary in library "
                    f"(item_id={jf}, movie_id={int(getattr(movie, 'id', 0) or 0)})",
                    extra={"emoji_type": "debug"},
                )
            else:
                logger.warning(
                    "Jellyfin: could not update movie title/summary "
                    f"(item_id={jf}, movie_id={int(getattr(movie, 'id', 0) or 0)})",
                    extra={"emoji_type": "warning"},
                )
                _mark_fallback(fallback, "jellyfin", "movie")
        else:
            logger.debug(
                f"Jellyfin movie item not resolved for tmdbid={getattr(movie, 'tmdbid', None)}",
                extra={"emoji_type": "debug"},
            )
            _summary_mark(summary, "jellyfin", False)
            _mark_fallback(fallback, "jellyfin", "movie")
    else:
        summary.jellyfin_disabled += 1

    if getattr(settings, "emby_enabled", False):
        em_lib = _placeholder_library_parent_id(getattr(movie, "placeholder_folder", None), "emby")
        em = _find_emby_movie_item_id(movie, placeholder, parent_id=em_lib)
        if em:
            em_ok = update_emby_item_text(em, title=projected_title, overview=projected_summary)
            _summary_mark(summary, "emby", em_ok)
            if em_ok:
                logger.debug(
                    "Emby: updated movie title/summary in library "
                    f"(item_id={em}, movie_id={int(getattr(movie, 'id', 0) or 0)})",
                    extra={"emoji_type": "debug"},
                )
            else:
                logger.warning(
                    "Emby: could not update movie title/summary "
                    f"(item_id={em}, movie_id={int(getattr(movie, 'id', 0) or 0)})",
                    extra={"emoji_type": "warning"},
                )
                _mark_fallback(fallback, "emby", "movie")
        else:
            logger.debug(
                f"Emby movie item not resolved for tmdbid={getattr(movie, 'tmdbid', None)}",
                extra={"emoji_type": "debug"},
            )
            _summary_mark(summary, "emby", False)
            _mark_fallback(fallback, "emby", "movie")
    else:
        summary.emby_disabled += 1

    movie_label = str(getattr(movie, "title", "") or "").strip() or f"movie id {int(getattr(movie, 'id', 0) or 0)}"
    if getattr(settings, "plex_enabled", False):
        plex_key = _plex_coalesce_cached_rating_key(movie)
        if plex_key:
            outcome: PlexMetadataRefreshResult = update_plex_item_text(
                plex_key,
                title=projected_title,
                summary=projected_summary,
                item_label=movie_label,
            )
            if outcome == "ok":
                logger.debug(
                    "Plex: updated movie title/summary "
                    f"(rating_key={plex_key}, movie_id={int(getattr(movie, 'id', 0) or 0)}, "
                    f"status={status!r}, title={projected_title!r})",
                    extra={"emoji_type": "debug"},
                )
            else:
                logger.warning(
                    "Plex: movie title/summary update issue "
                    f"(outcome={outcome}, rating_key={plex_key}, "
                    f"movie_id={int(getattr(movie, 'id', 0) or 0)})",
                    extra={"emoji_type": "warning"},
                )
            _summary_mark(summary, "plex", outcome == "ok")
            # Drop stale dummy key on 404/failures so the next block re-resolves by TMDB.
            # Preserve movie.plex_id when it holds a different (real-library) rating key.
            if outcome in ("not_found", "failed"):
                movie.plex_dummy_id = None
                if str(getattr(movie, "plex_id", "") or "").strip() == plex_key:
                    movie.plex_id = None
                session.add(movie)
                session.flush()
            elif outcome != "ok":
                _mark_fallback(fallback, "plex", "movie")
                return
        if not _plex_coalesce_cached_rating_key(movie):
            try:
                from services.placeholders import movie_placeholder_path as _mpp

                _mpath = str(getattr(movie, "placeholder_filepath", "") or "").strip() or _mpp(movie)
            except Exception:
                _mpath = ""
            if _mpath and not os.path.isfile(_mpath):
                logger.warning(
                    "Plex lookup skipped: expected placeholder media file missing on disk "
                    f"path={_mpath!r} movie_id={int(getattr(movie, 'id', 0) or 0)}",
                    extra={"emoji_type": "warning"},
                )
                plex_movie = None
            else:
                preferred_section_id = None
                try:
                    from services.library_destinations import plex_section_for_folder

                    m_folder = str(getattr(movie, "placeholder_folder", "") or "").strip()
                    if m_folder:
                        preferred_section_id = plex_section_for_folder(m_folder)
                except Exception:
                    pass
                plex_movie = find_movie_by_id(
                    getattr(movie, "tmdbid", None),
                    title=getattr(movie, "title", None),
                    year=getattr(movie, "year", None),
                    preferred_section_id=preferred_section_id,
                )
            if plex_movie is not None and getattr(plex_movie, "ratingKey", None) is not None:
                persist_movie_plex_identity(session, movie, plex_movie)
                session.flush()
                outcome = update_plex_item_text(
                    plex_movie.ratingKey,
                    title=projected_title,
                    summary=projected_summary,
                    item_label=movie_label,
                )
                if outcome == "ok":
                    logger.debug(
                        "Plex: updated movie title/summary after lookup "
                        f"(rating_key={plex_movie.ratingKey}, "
                        f"movie_id={int(getattr(movie, 'id', 0) or 0)}, "
                        f"status={status!r}, title={projected_title!r})",
                        extra={"emoji_type": "debug"},
                    )
                else:
                    logger.warning(
                        "Plex: movie title/summary update issue after lookup "
                        f"(outcome={outcome}, rating_key={plex_movie.ratingKey}, "
                        f"movie_id={int(getattr(movie, 'id', 0) or 0)})",
                        extra={"emoji_type": "warning"},
                    )
                _summary_mark(summary, "plex", outcome == "ok")
                if outcome != "ok":
                    _mark_fallback(fallback, "plex", "movie")
            else:
                logger.debug(
                    f"Plex movie not resolved for tmdbid={getattr(movie, 'tmdbid', None)}",
                    extra={"emoji_type": "debug"},
                )
                _summary_mark(summary, "plex", False)
                _mark_fallback(fallback, "plex", "movie")
    else:
        summary.plex_disabled += 1


def _push_episode(
    session,
    placeholder: Placeholder,
    episode: Episode,
    fallback: ProjectionFallbackAccumulator,
    summary: ProjectionBatchSummary,
) -> None:
    season = session.query(Season).get(episode.season_id) if episode.season_id else None
    series = session.query(Series).get(season.series_id) if season and season.series_id else None
    if not season or not series:
        return

    status = _projected_display_status(placeholder)
    runtime_minutes = (
        _runtime_minutes_episode(episode, series) if status.strip().upper() == "REQUEST" else None
    )
    media_ctx = build_projection_context(
        episode=episode,
        season=season,
        series=series,
        runtime_minutes=runtime_minutes,
    )
    projected_ep_title, projected_ep_summary = _project_text(
        getattr(episode, "title", None),
        getattr(episode, "sonarr_episode_overview", None),
        status,
        suffix_template_key="title.suffix.episode",
        runtime_minutes=runtime_minutes,
        media_context=media_ctx,
    )
    series_title = str(getattr(series, "title", "") or "").strip() or "Series"
    try:
        sn = int(getattr(season, "season_number", 0) or 0)
        en = int(getattr(episode, "episode_number", 0) or 0)
    except (TypeError, ValueError):
        sn, en = 0, 0
    episode_label = f"{series_title} S{sn:02d}E{en:02d}"
    if getattr(settings, "jellyfin_enabled", False):
        jf_ep = _find_jellyfin_episode_item_id(series, season, episode)
        if jf_ep:
            if str(getattr(episode, "jellyfin_id", "") or "").strip() != str(jf_ep):
                episode.jellyfin_id = str(jf_ep)
                session.add(episode)
                session.flush()
            jf_ep_ok = update_jellyfin_item_text(jf_ep, title=projected_ep_title, overview=projected_ep_summary)
            _summary_mark(summary, "jellyfin", jf_ep_ok)
            if jf_ep_ok:
                logger.debug(
                    "Jellyfin: updated episode title/summary "
                    f"(item_id={jf_ep}, episode_id={int(getattr(episode, 'id', 0) or 0)})",
                    extra={"emoji_type": "debug"},
                )
            else:
                logger.warning(
                    "Jellyfin: could not update episode title/summary "
                    f"(item_id={jf_ep}, episode_id={int(getattr(episode, 'id', 0) or 0)})",
                    extra={"emoji_type": "warning"},
                )
                _mark_fallback(fallback, "jellyfin", "episode")
        if not jf_ep:
            logger.debug(
                "Jellyfin episode item not resolved "
                f"tvdbid={getattr(series, 'tvdbid', None)} "
                f"S{season.season_number}E{episode.episode_number}",
                extra={"emoji_type": "debug"},
            )
            _summary_mark(summary, "jellyfin", False)
            _mark_fallback(fallback, "jellyfin", "episode")
    else:
        summary.jellyfin_disabled += 1

    if getattr(settings, "emby_enabled", False):
        em_ep = _find_emby_episode_item_id(series, season, episode, placeholder)
        if em_ep:
            em_ep_ok = update_emby_item_text(em_ep, title=projected_ep_title, overview=projected_ep_summary)
            _summary_mark(summary, "emby", em_ep_ok)
            if em_ep_ok:
                logger.debug(
                    "Emby: updated episode title/summary "
                    f"(item_id={em_ep}, episode_id={int(getattr(episode, 'id', 0) or 0)})",
                    extra={"emoji_type": "debug"},
                )
            else:
                logger.warning(
                    "Emby: could not update episode title/summary "
                    f"(item_id={em_ep}, episode_id={int(getattr(episode, 'id', 0) or 0)})",
                    extra={"emoji_type": "warning"},
                )
                _mark_fallback(fallback, "emby", "episode")
        if not em_ep:
            logger.debug(
                "Emby episode item not resolved "
                f"tvdbid={getattr(series, 'tvdbid', None)} "
                f"S{season.season_number}E{episode.episode_number}",
                extra={"emoji_type": "debug"},
            )
            _summary_mark(summary, "emby", False)
            _mark_fallback(fallback, "emby", "episode")
    else:
        summary.emby_disabled += 1

    if getattr(settings, "plex_enabled", False):
        ep_key = _plex_coalesce_cached_rating_key(episode)
        if ep_key:
            ep_out = update_plex_item_text(
                ep_key,
                title=projected_ep_title,
                summary=projected_ep_summary,
                item_label=episode_label,
            )
            if ep_out == "ok":
                logger.debug(
                    "Plex: updated episode title/summary "
                    f"(rating_key={ep_key}, episode_id={int(getattr(episode, 'id', 0) or 0)})",
                    extra={"emoji_type": "debug"},
                )
            else:
                logger.warning(
                    "Plex: episode title/summary update issue "
                    f"(outcome={ep_out}, rating_key={ep_key}, "
                    f"episode_id={int(getattr(episode, 'id', 0) or 0)})",
                    extra={"emoji_type": "warning"},
                )
            _summary_mark(summary, "plex", ep_out == "ok")
            if ep_out in ("not_found", "failed"):
                episode.plex_dummy_id = None
                if str(getattr(episode, "plex_id", "") or "").strip() == ep_key:
                    episode.plex_id = None
                session.add(episode)
                session.flush()
                plex_ep = find_episode_by_series_tvdb(
                    getattr(series, "tvdbid", None),
                    int(season.season_number),
                    int(episode.episode_number),
                    series_title=getattr(series, "title", None),
                )
                if plex_ep is not None and getattr(plex_ep, "ratingKey", None) is not None:
                    persist_episode_hierarchy_plex_identity(session, series, season, episode, plex_ep)
                    session.flush()
                    retry_out = update_plex_item_text(
                        plex_ep.ratingKey,
                        title=projected_ep_title,
                        summary=projected_ep_summary,
                        item_label=episode_label,
                    )
                    if retry_out == "ok":
                        logger.debug(
                            "Plex: updated episode title/summary after re-resolve "
                            f"(rating_key={plex_ep.ratingKey}, "
                            f"episode_id={int(getattr(episode, 'id', 0) or 0)})",
                            extra={"emoji_type": "debug"},
                        )
                    else:
                        logger.warning(
                            "Plex: episode title/summary update issue after re-resolve "
                            f"(outcome={retry_out}, rating_key={plex_ep.ratingKey}, "
                            f"episode_id={int(getattr(episode, 'id', 0) or 0)})",
                            extra={"emoji_type": "warning"},
                        )
                    _summary_mark(summary, "plex", retry_out == "ok")
                    if retry_out != "ok":
                        _mark_fallback(fallback, "plex", "episode")
                else:
                    _summary_mark(summary, "plex", False)
                    _mark_fallback(fallback, "plex", "episode")
        if not _plex_coalesce_cached_rating_key(episode):
            preferred_section_id = None
            try:
                from services.library_destinations import plex_section_for_folder

                ep_folder = str(
                    getattr(season, "placeholder_folder", "")
                    or getattr(series, "placeholder_folder", "")
                    or ""
                ).strip()
                if ep_folder:
                    preferred_section_id = plex_section_for_folder(ep_folder)
            except Exception:
                pass
            plex_ep = find_episode_by_series_tvdb(
                getattr(series, "tvdbid", None),
                int(season.season_number),
                int(episode.episode_number),
                series_title=getattr(series, "title", None),
                preferred_section_id=preferred_section_id,
            )
            if plex_ep is not None and getattr(plex_ep, "ratingKey", None) is not None:
                persist_episode_hierarchy_plex_identity(session, series, season, episode, plex_ep)
                session.flush()
                outcome = update_plex_item_text(
                    plex_ep.ratingKey,
                    title=projected_ep_title,
                    summary=projected_ep_summary,
                    item_label=episode_label,
                )
                if outcome == "ok":
                    logger.debug(
                        "Plex: updated episode title/summary after lookup "
                        f"(rating_key={plex_ep.ratingKey}, "
                        f"episode_id={int(getattr(episode, 'id', 0) or 0)})",
                        extra={"emoji_type": "debug"},
                    )
                else:
                    logger.warning(
                        "Plex: episode title/summary update issue after lookup "
                        f"(outcome={outcome}, rating_key={plex_ep.ratingKey}, "
                        f"episode_id={int(getattr(episode, 'id', 0) or 0)})",
                        extra={"emoji_type": "warning"},
                    )
                _summary_mark(summary, "plex", outcome == "ok")
                if outcome != "ok":
                    _mark_fallback(fallback, "plex", "episode")
            else:
                logger.debug(
                    "Plex episode not resolved "
                    f"tvdbid={getattr(series, 'tvdbid', None)} "
                    f"S{season.season_number}E{episode.episode_number}",
                    extra={"emoji_type": "debug"},
                )
                _summary_mark(summary, "plex", False)
                _mark_fallback(fallback, "plex", "episode")

        # Intentionally do not project series metadata for TV status updates.
    else:
        summary.plex_disabled += 1


def _resolve_projection_folder_path(
    placeholder: Placeholder,
    *,
    movie: Movie | None = None,
    episode: Episode | None = None,
) -> str:
    """Best-effort title folder for path-scoped projection fallback (#181)."""
    candidates: list[str] = [
        str(getattr(placeholder, "placeholder_filepath", "") or "").strip(),
        str(getattr(placeholder, "path", "") or "").strip(),
    ]
    if movie is not None:
        candidates.append(str(getattr(movie, "placeholder_filepath", "") or "").strip())
        if not any(c for c in candidates if c):
            try:
                from services.placeholders import movie_placeholder_path

                candidates.append(str(movie_placeholder_path(movie) or "").strip())
            except Exception:
                pass
    if episode is not None:
        candidates.append(str(getattr(episode, "placeholder_filepath", "") or "").strip())
    for raw in candidates:
        if not raw:
            continue
        abs_path = os.path.abspath(raw)
        return os.path.dirname(abs_path) if os.path.isfile(abs_path) else abs_path
    return ""


def _run_projection_fallback_refreshes(fallback: ProjectionFallbackAccumulator) -> None:
    """Path-refresh known title folders; optional section scan only when enabled (#181).

    No library-root escalation: brand-new placeholders rely on create-time path
    refresh + NFO; later status pushes target items already in the player. A miss
    with no title folder is a no-op unless section fallback is explicitly on.
    """
    if not fallback.has_failures():
        return

    paths = {str(p).strip() for p in (fallback.failed_paths or set()) if str(p).strip()}
    if paths:
        path_stats = refresh_all_paths(
            paths,
            update_type="Created",
            include_plex=bool(fallback.plex_movie or fallback.plex_episode),
            include_jellyfin=bool(fallback.jellyfin_movie or fallback.jellyfin_episode),
            include_emby=bool(fallback.emby_movie or fallback.emby_episode),
        )
        logger.info(
            "Status projection fallback path refreshes triggered "
            f"paths={len(paths)} refreshed={path_stats.get('refreshed', 0)} "
            f"failed={path_stats.get('failed', 0)} "
            f"plex(movie={fallback.plex_movie},episode={fallback.plex_episode}) "
            f"jellyfin(movie={fallback.jellyfin_movie},episode={fallback.jellyfin_episode}) "
            f"emby(movie={fallback.emby_movie},episode={fallback.emby_episode})",
            extra={"emoji_type": "info"},
        )

    if not bool(getattr(settings, "MEDIA_REFRESH_SECTION_FALLBACK_ENABLED", False)):
        if not paths:
            logger.info(
                "Status projection fallback no-op "
                "(no title folder; waiting for create path refresh or a later status pass) "
                f"plex(movie={fallback.plex_movie},episode={fallback.plex_episode}) "
                f"jellyfin(movie={fallback.jellyfin_movie},episode={fallback.jellyfin_episode}) "
                f"emby(movie={fallback.emby_movie},episode={fallback.emby_episode})",
                extra={"emoji_type": "info"},
            )
        return

    if fallback.plex_movie:
        refresh_selected_sections(
            has_movies=True,
            has_episodes=False,
            include_plex=True,
            include_jellyfin=False,
            include_emby=False,
        )
    if fallback.plex_episode:
        refresh_selected_sections(
            has_movies=False,
            has_episodes=True,
            include_plex=True,
            include_jellyfin=False,
            include_emby=False,
        )
    if fallback.jellyfin_movie or fallback.jellyfin_episode:
        refresh_selected_sections(
            has_movies=bool(fallback.jellyfin_movie),
            has_episodes=bool(fallback.jellyfin_episode),
            include_plex=False,
            include_jellyfin=True,
            include_emby=False,
        )
    if fallback.emby_movie or fallback.emby_episode:
        refresh_selected_sections(
            has_movies=bool(fallback.emby_movie),
            has_episodes=bool(fallback.emby_episode),
            include_plex=False,
            include_jellyfin=False,
            include_emby=True,
        )

    logger.info(
        "Status projection fallback section refreshes triggered "
        f"plex(movie={fallback.plex_movie},episode={fallback.plex_episode}) "
        f"jellyfin(movie={fallback.jellyfin_movie},episode={fallback.jellyfin_episode}) "
        f"emby(movie={fallback.emby_movie},episode={fallback.emby_episode})",
        extra={"emoji_type": "info"},
    )


def _is_density_stub(placeholder: Placeholder) -> bool:
    from services.source_of_truth.tv_density import (
        PLACEHOLDER_KIND_SEASON_STUB,
        PLACEHOLDER_KIND_SERIES_STUB,
    )

    kind = str(getattr(placeholder, "placeholder_kind", "") or "").strip()
    return kind in {PLACEHOLDER_KIND_SEASON_STUB, PLACEHOLDER_KIND_SERIES_STUB}


def _resolve_density_stub_anchor_episode(session, placeholder: Placeholder) -> Episode | None:
    """Resolve the on-disk SxxE01 episode a season/series density stub stands in for.

    Density stubs intentionally leave ``episode_id`` null (keyed by series/season only).
    Player projection still needs an Episode row so title/summary can be pushed to the
    Plex/Jellyfin/Emby item that indexes that stub file (always ``…sXXe01…``).
    """
    if not _is_density_stub(placeholder):
        return None

    from services.source_of_truth.tv_density import PLACEHOLDER_KIND_SERIES_STUB

    kind = str(getattr(placeholder, "placeholder_kind", "") or "").strip()
    season = None
    season_id = getattr(placeholder, "season_id", None)
    series_id = getattr(placeholder, "series_id", None)

    if season_id is not None:
        season = session.query(Season).get(int(season_id))
    elif kind == PLACEHOLDER_KIND_SERIES_STUB and series_id is not None:
        # series_density_stub_path always writes s01e01
        season = (
            session.query(Season)
            .filter(Season.series_id == int(series_id), Season.season_number == 1)
            .order_by(Season.id.asc())
            .first()
        )

    if season is None:
        return None

    return (
        session.query(Episode)
        .filter(Episode.season_id == int(season.id), Episode.episode_number == 1)
        .order_by(Episode.id.asc())
        .first()
    )


def push_placeholder_player_metadata(
    session,
    placeholder: Placeholder,
    *,
    fallback: ProjectionFallbackAccumulator | None = None,
    summary: ProjectionBatchSummary | None = None,
) -> ProjectionFallbackAccumulator:
    """Best-effort direct status projection to player title/summary fields."""
    acc = fallback or ProjectionFallbackAccumulator()
    run_summary = summary or ProjectionBatchSummary()
    if getattr(settings, "REFRESH_TRIGGER_SUPPRESSED", False):
        logger.debug(
            "Skipping player metadata refresh (REFRESH_TRIGGER_SUPPRESSED)",
            extra={"emoji_type": "debug"},
        )
        return acc

    # Projection only makes sense while a dummy/placeholder is supposed to exist. Deletes and
    # materializer cleanups clear has_placeholder — there is no meaningful "deleted" line to push
    # to Plex/Jellyfin/Emby title/summary (and lifecycle DELETED is DB-only).
    lifecycle = str(getattr(placeholder, "lifecycle_status", "") or "").strip().upper()
    if lifecycle == "DELETED":
        logger.debug(
            "Skipping player metadata push (placeholder lifecycle DELETED) "
            f"placeholder_id={getattr(placeholder, 'id', None)}",
            extra={"emoji_type": "debug"},
        )
        return acc

    movie = session.query(Movie).get(placeholder.movie_id) if placeholder.movie_id else None
    episode = session.query(Episode).get(placeholder.episode_id) if placeholder.episode_id else None
    stub_anchor = False
    if movie is None and episode is None:
        episode = _resolve_density_stub_anchor_episode(session, placeholder)
        stub_anchor = episode is not None

    # Release DB connection back to the pool before starting media-server HTTP calls
    try:
        session.commit()
    except Exception:
        pass

    row_has_dummy = bool(getattr(placeholder, "has_placeholder", False))
    movie_has_dummy = bool(movie and getattr(movie, "has_placeholder", False))
    episode_has_dummy = bool(episode and getattr(episode, "has_placeholder", False))
    if not row_has_dummy and not movie_has_dummy and not episode_has_dummy:
        logger.debug(
            "Skipping player metadata push (no dummy on disk for this title) "
            f"placeholder_id={getattr(placeholder, 'id', None)}",
            extra={"emoji_type": "debug"},
        )
        return acc

    acc._current_path = _resolve_projection_folder_path(
        placeholder, movie=movie, episode=episode
    )
    try:
        if movie:
            _push_movie(session, movie, placeholder, acc, run_summary)
        elif episode:
            if stub_anchor:
                logger.debug(
                    "Player metadata push via density-stub anchor episode "
                    f"placeholder_id={getattr(placeholder, 'id', None)} "
                    f"kind={getattr(placeholder, 'placeholder_kind', None)!r} "
                    f"episode_id={int(getattr(episode, 'id', 0) or 0)} "
                    f"episode_number={int(getattr(episode, 'episode_number', 0) or 0)}",
                    extra={"emoji_type": "debug"},
                )
            _push_episode(session, placeholder, episode, acc, run_summary)
        elif _is_density_stub(placeholder):
            logger.debug(
                "Skipping player metadata push (density stub has no resolvable SxxE01 episode) "
                f"placeholder_id={getattr(placeholder, 'id', None)} "
                f"kind={getattr(placeholder, 'placeholder_kind', None)!r} "
                f"series_id={getattr(placeholder, 'series_id', None)} "
                f"season_id={getattr(placeholder, 'season_id', None)}",
                extra={"emoji_type": "debug"},
            )
    finally:
        acc._current_path = ""

    try:
        session.commit()
    except Exception:
        pass
    return acc


def push_placeholder_batch_player_metadata(session, placeholders: list[Placeholder]) -> None:
    """Project status directly for a placeholder batch and fallback-refresh once.

    Releases the caller session immediately (``session`` may be ``None`` when the
    caller already closed), then uses a short ``session_scope`` per placeholder so
    one slow Plex/JF/Emby call does not pin the parent worker connection for the
    whole batch.
    """
    from services.postgres.db import release_handler_session, session_scope

    ids = [
        int(p.id)
        for p in (placeholders or [])
        if getattr(p, "id", None) is not None and bool(getattr(p, "has_placeholder", False))
    ]
    if session is not None:
        release_handler_session(session)

    fallback = ProjectionFallbackAccumulator()
    summary = ProjectionBatchSummary()
    total = len(ids)
    if total:
        logger.info(
            f"Player metadata batch: starting {total} placeholder(s) "
            f"(progress every 25 items; finer stall detail at VERBOSE)…",
            extra={"emoji_type": "info"},
        )
    batch_started = time.monotonic()
    stop_batch_hb = threading.Event()

    def _player_batch_stall_heartbeat():
        while not stop_batch_hb.wait(10.0):
            logger.verbose(
                f"Player metadata batch: still running (may be inside one slow Plex/Jellyfin call) "
                f"total={total} elapsed_s={time.monotonic() - batch_started:.1f}",
                extra={"emoji_type": "processing"},
            )

    _phb = None
    if total:
        _phb = threading.Thread(
            target=_player_batch_stall_heartbeat,
            name="player-metadata-batch-hb",
            daemon=True,
        )
        _phb.start()
    try:
        for i, pid in enumerate(ids, start=1):
            with session_scope() as item_session:
                placeholder = item_session.get(Placeholder, int(pid))
                if placeholder is None:
                    continue
                push_placeholder_player_metadata(
                    item_session, placeholder, fallback=fallback, summary=summary
                )
                try:
                    item_session.commit()
                except Exception:
                    pass
            if total and (i % 25 == 0 or i == total):
                logger.info(
                    f"Player metadata batch: processed {i}/{total} "
                    f"(elapsed_s={time.monotonic() - batch_started:.1f})",
                    extra={"emoji_type": "info"},
                )
    finally:
        stop_batch_hb.set()
    logger.info(
        "Player libraries synced for this batch — "
        f"Plex: {summary.plex_ok} ok / {summary.plex_failed} failed / {summary.plex_disabled} off; "
        f"Jellyfin: {summary.jellyfin_ok} ok / {summary.jellyfin_failed} failed / {summary.jellyfin_disabled} off; "
        f"Emby: {summary.emby_ok} ok / {summary.emby_failed} failed / {summary.emby_disabled} off",
        extra={"emoji_type": "info"},
    )
    _run_projection_fallback_refreshes(fallback)
