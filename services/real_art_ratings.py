"""Profile-driven ratings for non-Arr real-library overlays (server + Arr lookup)."""

from __future__ import annotations

import threading
import time
from typing import Any

from core.config import settings
from core.logger import logger
from services.media_servers.real_art_adapter import ServerLibraryItem
from services.poster_layouts import rating_sources_required_for_profile, rating_values_by_source
from services.postgres.models import RealMediaMetadataCache
from services.source_of_truth import arr_api

_CACHE_TTL_SECONDS = 30 * 24 * 3600
_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, dict[str, float]]] = {}

def _cache_get(key: str) -> dict[str, float] | None:
    with _cache_lock:
        hit = _cache.get(key)
    if not hit:
        return None
    expires_at, payload = hit
    if time.monotonic() > expires_at:
        with _cache_lock:
            _cache.pop(key, None)
        return None
    return dict(payload)


def _cache_set(key: str, payload: dict[str, float]) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic() + _CACHE_TTL_SECONDS, dict(payload))


def _item_has_rating(item: ServerLibraryItem, source: str) -> bool:
    ratings = getattr(item, "ratings", None) or {}
    try:
        val = float(ratings.get(source) or 0)
    except (TypeError, ValueError):
        return False
    return val > 0


def _parse_arr_ratings_blob(raw: Any, *, is_movie: bool) -> dict[str, float]:
    """Normalize Radarr/Sonarr lookup or library ``ratings`` JSON to chip source floats.

    Sonarr is usually flat ``{value, votes}`` (one score, mapped to imdb). Radarr uses nested
    per-source keys. Both shapes are handled via ``rating_values_by_source`` (same as NFO/UI).
    """
    _ = is_movie
    if not raw:
        return {}
    by_src = rating_values_by_source(raw)
    out: dict[str, float] = {}
    for src, text in by_src.items():
        try:
            val = float(str(text).replace("%", "").strip())
        except (TypeError, ValueError):
            continue
        if val > 0:
            out[str(src).lower()] = val
    return out


def _lookup_cache_key(item: ServerLibraryItem, row: RealMediaMetadataCache | None) -> str:
    kind = "movie" if item.entity_type == "movie" else "show"
    tmdb = item.tmdb_id() or (int(row.tmdb_id) if row and row.tmdb_id else None)
    tvdb = item.tvdb_id() or (int(row.tvdb_id) if row and row.tvdb_id else None)
    imdb = str(item.provider_ids.get("imdb") or (row.imdb_id if row else "") or "").strip()
    return f"arr_lookup_ratings:{kind}:tmdb={tmdb}:tvdb={tvdb}:imdb={imdb}"


def _arr_endpoint_for_item(item: ServerLibraryItem) -> tuple[str, str]:
    if item.entity_type == "movie":
        return settings.resolve_arr_endpoint("radarr")
    return settings.resolve_arr_endpoint("sonarr")


def _fetch_arr_lookup_ratings(
    item: ServerLibraryItem,
    row: RealMediaMetadataCache | None,
    *,
    force_refresh: bool = False,
) -> dict[str, float]:
    """Radarr/Sonarr metadata lookup (title need not be in the library)."""
    cache_key = _lookup_cache_key(item, row)
    if not force_refresh:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    url, api_key = _arr_endpoint_for_item(item)
    if not url or not api_key:
        logger.debug(
            "Real overlay ratings skip Arr lookup (Arr URL/API key not configured)",
            extra={"emoji_type": "debug"},
        )
        return {}

    tmdb_id = item.tmdb_id() or (int(row.tmdb_id) if row and row.tmdb_id else None)
    tvdb_id = item.tvdb_id() or (int(row.tvdb_id) if row and row.tvdb_id else None)
    imdb_id = str(item.provider_ids.get("imdb") or (row.imdb_id if row else "") or "").strip() or None
    title = str(item.title or "").strip() or None
    year = item.year if item.year is not None else (row.metadata_json or {}).get("year") if row else None
    try:
        year_int = int(year) if year is not None else None
    except (TypeError, ValueError):
        year_int = None

    lookup: dict[str, Any] | None = None
    if item.entity_type == "movie":
        lookup = arr_api.lookup_movie(
            url=url,
            api_key=api_key,
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            title=title,
            year=year_int,
        )
        parsed = _parse_arr_ratings_blob(lookup.get("ratings") if lookup else None, is_movie=True)
    else:
        lookup = arr_api.lookup_series(
            url=url,
            api_key=api_key,
            tvdb_id=tvdb_id,
            tmdb_id=tmdb_id,
            imdb_id=imdb_id,
            title=title,
            year=year_int,
        )
        parsed = _parse_arr_ratings_blob(lookup.get("ratings") if lookup else None, is_movie=False)

    if lookup is None:
        logger.debug(
            f"Real overlay ratings Arr lookup found no match item_id={item.item_id} "
            f"entity={item.entity_type}",
            extra={"emoji_type": "debug"},
        )
    elif parsed:
        _cache_set(cache_key, parsed)
    return dict(parsed)


def _sources_still_needed(
    needed: frozenset[str],
    *,
    item: ServerLibraryItem,
    meta_json: dict[str, Any],
) -> set[str]:
    ext = meta_json.get("external_ratings")
    cached: dict[str, float] = {}
    if isinstance(ext, dict):
        for k, v in ext.items():
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv > 0:
                cached[str(k).lower()] = fv
    missing: set[str] = set()
    for src in needed:
        canon = str(src).lower()
        if _item_has_rating(item, canon):
            continue
        if canon in cached:
            continue
        missing.add(canon)
    return missing


def _fetch_missing_ratings(
    missing: set[str],
    *,
    item: ServerLibraryItem,
    row: RealMediaMetadataCache | None,
    force_refresh: bool = False,
) -> dict[str, float]:
    if not missing:
        return {}
    arr_all = _fetch_arr_lookup_ratings(item, row, force_refresh=force_refresh)
    if not arr_all:
        return {}
    return {src: val for src, val in arr_all.items() if src in missing and val > 0}


def ensure_metadata_ratings_for_profile(
    session,
    item: ServerLibraryItem,
    row: RealMediaMetadataCache | None,
    *,
    profile_key: str,
    metadata_json: dict[str, Any] | None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Merge profile-required ratings from Arr lookup into metadata (server fields applied at compose)."""
    meta = dict(metadata_json or {})
    if row is not None and isinstance(row.metadata_json, dict):
        for key, val in row.metadata_json.items():
            meta.setdefault(key, val)
    needed = rating_sources_required_for_profile(profile_key)
    if not needed:
        return meta
    missing = _sources_still_needed(needed, item=item, meta_json=meta)
    if not missing:
        return meta
    fetched = _fetch_missing_ratings(missing, item=item, row=row, force_refresh=force_refresh)
    if not fetched:
        return meta
    ext = dict(meta.get("external_ratings") or {})
    if not isinstance(ext, dict):
        ext = {}
    for src, val in fetched.items():
        try:
            fv = float(val)
        except (TypeError, ValueError):
            continue
        if fv > 0:
            ext[str(src).lower()] = fv
    meta["external_ratings"] = ext
    if row is not None:
        merged_json = dict(row.metadata_json or {})
        merged_json.update(meta)
        row.metadata_json = merged_json
        session.flush()
    return meta