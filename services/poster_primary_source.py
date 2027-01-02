"""Primary poster source for placeholders and real-library overlays."""

from __future__ import annotations

from typing import Any, Literal

from core.config import settings
from core.logger import logger

POSTER_PRIMARY_ARR = "arr"
POSTER_PRIMARY_TMDB = "tmdb"
POSTER_PRIMARY_PLAYER = "player"

_VALID_PRIMARY = frozenset({POSTER_PRIMARY_ARR, POSTER_PRIMARY_TMDB, POSTER_PRIMARY_PLAYER})

PlayerLookupScope = Literal["real", "placeholder"]


def normalize_poster_primary_source(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if text in _VALID_PRIMARY:
        return text
    # Legacy: ENABLE_PREFERRED_POSTER_LANGUAGE implied TMDB primary.
    return POSTER_PRIMARY_TMDB if _legacy_tmdb_fetch_enabled() else POSTER_PRIMARY_ARR


def _legacy_tmdb_fetch_enabled() -> bool:
    return bool(getattr(settings, "ENABLE_PREFERRED_POSTER_LANGUAGE", False))


def poster_primary_source() -> str:
    raw = getattr(settings, "POSTER_PRIMARY_SOURCE", None)
    if raw is not None and str(raw).strip():
        return normalize_poster_primary_source(raw)
    return POSTER_PRIMARY_TMDB if _legacy_tmdb_fetch_enabled() else POSTER_PRIMARY_ARR


def poster_primary_uses_tmdb_language() -> bool:
    return poster_primary_source() == POSTER_PRIMARY_TMDB


def arr_catalog_poster_url(entity: Any | None) -> str | None:
    if entity is None:
        return None
    remote = str(getattr(entity, "remote_poster", None) or "").strip()
    return remote or None


def primary_poster_fallback_kinds(primary: str | None = None) -> tuple[str, ...]:
    """Source-kind order shared by placeholder disk art and real-library overlays."""
    p = normalize_poster_primary_source(primary if primary is not None else poster_primary_source())
    if p == POSTER_PRIMARY_TMDB:
        return ("tmdb", "arr", "player")
    if p == POSTER_PRIMARY_PLAYER:
        return ("player", "arr", "tmdb")
    return ("arr", "player", "tmdb")


def arr_episode_still_url(episode: Any | None) -> str | None:
    if episode is None:
        return None
    still = str(getattr(episode, "sonarr_episode_still", None) or "").strip()
    return still or None


def tmdb_episode_still_url(
    episode: Any | None,
    season: Any | None,
    series: Any | None,
) -> str | None:
    if episode is None or season is None or series is None:
        return None
    from services.tmdb_client import fetch_tv_episode_still_for_episode, tmdb_configured

    if not tmdb_configured():
        return None
    try:
        tmdb_id = int(getattr(series, "tmdbid", 0) or 0)
        sn = int(getattr(season, "season_number", 0) or 0)
        en = int(getattr(episode, "episode_number", 0) or 0)
    except (TypeError, ValueError):
        return None
    return fetch_tv_episode_still_for_episode(tmdb_id, sn, en)


def arr_catalog_url_entries(
    *,
    movie: Any | None = None,
    series: Any | None = None,
    season: Any | None = None,
    episode: Any | None = None,
) -> list[tuple[str, str]]:
    """Arr sync poster URL(s) for catalog entities (season may add series fallback)."""
    out: list[tuple[str, str]] = []
    if episode is not None:
        url = arr_episode_still_url(episode)
        if url:
            out.append((url, "still"))
        return out
    if movie is not None:
        url = arr_catalog_poster_url(movie)
        if url:
            out.append((url, "arr"))
    elif season is not None and series is not None:
        season_url = arr_catalog_poster_url(season)
        if season_url:
            out.append((season_url, "season"))
        series_url = arr_catalog_poster_url(series)
        if series_url:
            out.append((series_url, "series_fallback"))
    elif series is not None:
        url = arr_catalog_poster_url(series)
        if url:
            out.append((url, "arr"))
    return out


def tmdb_catalog_url_entries(
    *,
    movie: Any | None = None,
    series: Any | None = None,
    season: Any | None = None,
    episode: Any | None = None,
    allow_network: bool = True,
) -> list[tuple[str, str]]:
    """TMDB language poster URL(s) on catalog rows (placeholder / Arr DB path)."""
    from services.poster_language import ensure_localized_poster_current, effective_poster_url

    out: list[tuple[str, str]] = []
    if episode is not None:
        if allow_network:
            url = tmdb_episode_still_url(episode, season, series)
            if url:
                out.append((url, "tmdb"))
        return out
    if movie is not None:
        if allow_network:
            ensure_localized_poster_current(movie)
        url = str(effective_poster_url(movie) or "").strip()
        if url:
            out.append((url, "tmdb"))
    elif season is not None and series is not None:
        if allow_network:
            ensure_localized_poster_current(series)
            ensure_localized_poster_current(season, series=series)
        season_url = str(effective_poster_url(season) or "").strip()
        if season_url:
            out.append((season_url, "tmdb"))
        series_url = str(effective_poster_url(series) or "").strip()
        if series_url:
            out.append((series_url, "series_fallback"))
    elif series is not None:
        if allow_network:
            ensure_localized_poster_current(series)
        url = str(effective_poster_url(series) or "").strip()
        if url:
            out.append((url, "tmdb"))
    return out


def iter_catalog_primary_poster_urls(
    *,
    movie: Any | None = None,
    series: Any | None = None,
    season: Any | None = None,
    episode: Any | None = None,
    placeholder: Any | None = None,
    primary: str | None = None,
    allow_network: bool = True,
) -> list[tuple[str, str]]:
    """Ordered poster URLs before fanart/local/branded (#226) on placeholders."""
    seen: set[str] = set()
    ordered: list[tuple[str, str]] = []
    for kind in primary_poster_fallback_kinds(primary):
        entries: list[tuple[str, str]] = []
        if kind == "arr":
            entries = arr_catalog_url_entries(
                movie=movie, series=series, season=season, episode=episode
            )
        elif kind == "tmdb":
            entries = tmdb_catalog_url_entries(
                movie=movie,
                series=series,
                season=season,
                episode=episode,
                allow_network=allow_network,
            )
        elif kind == "player":
            if allow_network:
                url = resolve_catalog_entity_player_poster_url(
                    movie=movie,
                    series=series,
                    season=season,
                    episode=episode,
                    placeholder=placeholder,
                )
                if url:
                    entries = [(url, "player")]
        for url, label in entries:
            if url in seen:
                continue
            seen.add(url)
            ordered.append((url, label))
    return ordered


def _catalog_entity_has_real_files(
    *,
    movie: Any | None = None,
    series: Any | None = None,
    episode: Any | None = None,
) -> bool:
    if movie is not None:
        return bool(getattr(movie, "has_file", False))
    if episode is not None:
        return bool(getattr(episode, "has_file", False))
    if series is not None:
        return bool(getattr(series, "has_files", False))
    return False


def resolve_catalog_entity_player_poster_url(
    *,
    movie: Any | None = None,
    series: Any | None = None,
    season: Any | None = None,
    episode: Any | None = None,
    placeholder: Any | None = None,
) -> str | None:
    """Best-effort Primary image URL from enabled media servers for a catalog row."""
    from services.real_art_server_ops import fetch_server_library_item

    folder = None
    if movie is not None:
        folder = getattr(movie, "placeholder_folder", None) or getattr(movie, "placeholder_filepath", None)
    elif series is not None:
        folder = getattr(series, "placeholder_folder", None)
    elif season is not None and series is not None:
        folder = getattr(series, "placeholder_folder", None)
    elif episode is not None:
        folder = (
            getattr(episode, "placeholder_folder", None)
            or getattr(episode, "placeholder_filepath", None)
            or (getattr(series, "placeholder_folder", None) if series is not None else None)
        )

    server_order: list[str] = []
    if getattr(settings, "plex_enabled", False):
        server_order.append("plex")
    if getattr(settings, "jellyfin_enabled", False):
        server_order.append("jellyfin")
    if getattr(settings, "emby_enabled", False):
        server_order.append("emby")

    prefer_real = _catalog_entity_has_real_files(movie=movie, series=series, episode=episode)
    scopes: list[PlayerLookupScope] = (["real", "placeholder"] if prefer_real else ["placeholder"])

    for server_type in server_order:
        for scope in scopes:
            try:
                resolved = _resolve_player_item_for_catalog(
                    server_type,
                    movie=movie,
                    series=series,
                    season=season,
                    episode=episode,
                    placeholder=placeholder,
                    folder_hint=folder,
                    scope=scope,
                )
                if not resolved:
                    continue
                section_id, item_id, entity_type = resolved
                item = fetch_server_library_item(
                    server_type,
                    section_id=section_id,
                    item_id=item_id,
                    entity_type=entity_type,
                    guid_keys=[],
                )
                if item is None:
                    continue
                url = str(item.poster_fetch_url or "").strip()
                if url:
                    return url
            except Exception as exc:
                logger.debug(
                    f"Player poster resolve skipped server={server_type} scope={scope}: {exc}",
                    extra={"emoji_type": "debug"},
                )
    return None


def _resolve_player_item_for_catalog(
    server_type: str,
    *,
    movie: Any | None,
    series: Any | None,
    season: Any | None,
    episode: Any | None,
    placeholder: Any | None,
    folder_hint: Any,
    scope: PlayerLookupScope = "placeholder",
) -> tuple[int | str, str, str] | None:
    from services.media_servers.player_metadata_refresh import (
        _find_emby_episode_item_id,
        _find_emby_movie_item_id,
        _find_emby_series_item_id,
        _find_jellyfin_episode_item_id,
        _find_jellyfin_movie_item_id,
        _find_jellyfin_series_item_id,
        _placeholder_library_parent_id,
    )

    st = str(server_type or "plex").strip().lower()
    parent_id = _placeholder_library_parent_id(folder_hint, st) if scope == "placeholder" else None

    if movie is not None:
        if st == "plex":
            if scope == "real":
                key = str(getattr(movie, "plex_id", "") or "").strip()
                dummy = str(getattr(movie, "plex_dummy_id", "") or "").strip()
                if not key or (dummy and key == dummy):
                    return None
            else:
                key = str(getattr(movie, "plex_dummy_id", "") or "").strip()
                if not key:
                    return None
            section = int(getattr(settings, "PLEX_MOVIE_SECTION_ID", 0) or 0) or 0
            if scope == "real":
                section = 0
            return (section, key, "movie")
        if st == "jellyfin":
            jid = _find_jellyfin_movie_item_id(movie, parent_id=parent_id)
            if not jid:
                return None
            lib = parent_id or getattr(settings, "JELLYFIN_MOVIE_LIBRARY_ID", "")
            return (lib, jid, "movie")
        if st == "emby":
            eid = _find_emby_movie_item_id(movie, placeholder if scope == "placeholder" else None, parent_id=parent_id)
            if not eid:
                return None
            lib = parent_id or getattr(settings, "EMBY_MOVIE_LIBRARY_ID", "")
            return (lib, eid, "movie")
        return None

    if series is not None:
        if st == "plex":
            if scope == "real":
                key = str(getattr(series, "plex_id", "") or "").strip()
                dummy = str(getattr(series, "plex_dummy_id", "") or "").strip()
                if not key or (dummy and key == dummy):
                    return None
            else:
                key = str(getattr(series, "plex_dummy_id", "") or "").strip()
                if not key:
                    return None
            section = int(getattr(settings, "PLEX_TV_SECTION_ID", 0) or 0) or 0
            if scope == "real":
                section = 0
            return (section, key, "series")
        if st == "jellyfin":
            jid = _find_jellyfin_series_item_id(series, parent_id=parent_id)
            if not jid:
                return None
            lib = parent_id or getattr(settings, "JELLYFIN_TV_LIBRARY_ID", "")
            return (lib, jid, "series")
        if st == "emby":
            eid = _find_emby_series_item_id(series, parent_id=parent_id)
            if not eid:
                return None
            lib = parent_id or getattr(settings, "EMBY_TV_LIBRARY_ID", "")
            return (lib, eid, "series")

    if episode is not None and season is not None and series is not None:
        lookup_scope: PlayerLookupScope = scope
        if st == "plex":
            if scope == "real":
                key = str(getattr(episode, "plex_id", "") or "").strip()
                dummy = str(getattr(episode, "plex_dummy_id", "") or "").strip()
                if not key or (dummy and key == dummy):
                    return None
            else:
                key = str(getattr(episode, "plex_dummy_id", "") or "").strip()
                if not key:
                    return None
            section = int(getattr(settings, "PLEX_TV_SECTION_ID", 0) or 0) or 0
            if scope == "real":
                section = 0
            return (section, key, "episode")
        if st == "jellyfin":
            jid = _find_jellyfin_episode_item_id(series, season, episode, scope=lookup_scope)
            if not jid:
                return None
            lib = parent_id or getattr(settings, "JELLYFIN_TV_LIBRARY_ID", "")
            return (lib, jid, "episode")
        if st == "emby":
            eid = _find_emby_episode_item_id(
                series,
                season,
                episode,
                placeholder if scope == "placeholder" else None,
                scope=lookup_scope,
            )
            if not eid:
                return None
            lib = parent_id or getattr(settings, "EMBY_TV_LIBRARY_ID", "")
            return (lib, eid, "episode")
    return None


def append_primary_poster_candidates(
    candidates: list[tuple[str, str]],
    *,
    movie: Any | None = None,
    series: Any | None = None,
    season: Any | None = None,
    episode: Any | None = None,
    placeholder: Any | None = None,
    allow_network: bool = True,
) -> None:
    """Prepend candidates for the configured primary poster source (same order as real overlays)."""
    from services.placeholder_poster_art import _append_unique_candidate

    for url, kind in iter_catalog_primary_poster_urls(
        movie=movie,
        series=series,
        season=season,
        episode=episode,
        placeholder=placeholder,
        allow_network=allow_network,
    ):
        _append_unique_candidate(candidates, url, kind)