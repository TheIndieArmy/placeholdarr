"""Postgres rolling cache for non-Arr overlay metadata (primarily TMDB)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func

from services.media_servers.real_art_adapter import ServerLibraryItem
from services.poster_language import (
    _pick_exact_url,
    _sought_languages_for_tmdb_id,
    preferred_poster_language,
)
from services.postgres.models import RealMediaMetadataCache
from services.real_art_original_backup import backup_file_url, ensure_original_poster_backup
from core.logger import logger
from services.tmdb_client import (
    TmdbError,
    fetch_movie_images,
    fetch_real_overlay_item_details,
    fetch_tv_images,
    fetch_tv_season_images,
    find_tmdb_id_for_external,
    poster_image_url,
    tmdb_configured,
)

DEFAULT_METADATA_TTL_DAYS = 30


def _ttl_days() -> int:
    return DEFAULT_METADATA_TTL_DAYS


def _provider_key_for_item(item: ServerLibraryItem) -> tuple[str, str, str] | None:
    """Return (media_type, provider, provider_id) for cache row."""
    mt = "movie" if item.entity_type == "movie" else "show"
    if item.tmdb_id():
        return mt, "tmdb", str(item.tmdb_id())
    if item.tvdb_id():
        return mt, "tvdb", str(item.tvdb_id())
    imdb = str(item.provider_ids.get("imdb") or "").strip()
    if imdb:
        return mt, "imdb", imdb
    return None


def _resolve_tmdb_id(item: ServerLibraryItem) -> int | None:
    tid = item.tmdb_id()
    if tid:
        return tid
    mt = "movie" if item.entity_type == "movie" else "show"
    if item.tvdb_id():
        tid = find_tmdb_id_for_external(item.tvdb_id(), "tvdb_id", mt)
        if tid:
            return tid
    imdb = str(item.provider_ids.get("imdb") or "").strip()
    if imdb:
        return find_tmdb_id_for_external(imdb, "imdb_id", mt)
    return None


def _localized_poster_url(media_type: str, tmdb_id: int) -> tuple[str | None, str | None]:
    kind = "movie" if media_type == "movie" else "tv"
    lang = preferred_poster_language()
    sought = _sought_languages_for_tmdb_id(int(tmdb_id), media=kind)
    images = fetch_movie_images(tmdb_id) if kind == "movie" else fetch_tv_images(tmdb_id)
    picked, picked_lang = _pick_exact_url(images, sought)
    if not picked:
        posters = images.get("posters") or []
        if posters:
            picked = poster_image_url(posters[0].get("file_path"))
    return picked, picked_lang or lang


def season_poster_url_from_tmdb(tmdb_id: int, season_number: int) -> str | None:
    if not tmdb_configured():
        return None
    sought = _sought_languages_for_tmdb_id(int(tmdb_id), media="tv")
    images: dict[str, Any] | None = None
    try:
        images = fetch_tv_season_images(int(tmdb_id), int(season_number))
    except TmdbError as exc:
        logger.debug(
            f"Real overlay season TMDB images unavailable tmdb={tmdb_id} S{season_number}: {exc}",
            extra={"emoji_type": "debug"},
        )
    if images:
        picked, _lang = _pick_exact_url(images, sought)
        if picked:
            return picked
        posters = images.get("posters") or []
        if posters:
            return poster_image_url(posters[0].get("file_path"))
    try:
        show_url, _lang = _localized_poster_url("show", int(tmdb_id))
    except TmdbError as exc:
        logger.debug(
            f"Real overlay show TMDB fallback unavailable tmdb={tmdb_id} S{season_number}: {exc}",
            extra={"emoji_type": "debug"},
        )
        return None
    if show_url:
        logger.debug(
            f"Real overlay season poster using show art tmdb={tmdb_id} S{season_number}",
            extra={"emoji_type": "debug"},
        )
    return show_url


def get_or_fetch_metadata_row(
    session,
    item: ServerLibraryItem,
    *,
    fetch_if_missing: bool = True,
) -> RealMediaMetadataCache | None:
    key = _provider_key_for_item(item)
    if key is None:
        return None
    media_type, provider, provider_id = key
    now = datetime.now(timezone.utc)
    row = (
        session.query(RealMediaMetadataCache)
        .filter(
            RealMediaMetadataCache.media_type == media_type,
            RealMediaMetadataCache.provider == provider,
            RealMediaMetadataCache.provider_id == provider_id,
        )
        .first()
    )
    if row:
        if row.expires_at and row.expires_at > now:
            return row
        if not fetch_if_missing:
            return row
    if not tmdb_configured():
        return row
    tmdb_id = _resolve_tmdb_id(item)
    if not tmdb_id:
        return row
    mt = "movie" if item.entity_type == "movie" else "show"
    try:
        details = fetch_real_overlay_item_details(mt, int(tmdb_id))
    except TmdbError:
        return row
    poster_default = poster_image_url(details.get("poster_path"))
    loc_url, loc_lang = _localized_poster_url(mt, int(tmdb_id))
    meta_json: dict[str, Any] = {
        "title": details.get("title"),
        "year": details.get("year"),
        "genres": details.get("genres") or [],
        "certification": details.get("certification") or "",
        "runtime_minutes": details.get("runtime_minutes"),
        "status": details.get("status") or "",
        "premiere_date": details.get("premiere_date") or "",
        "vote_average": details.get("vote_average"),
    }
    expires = now + timedelta(days=_ttl_days())
    if row is None:
        row = RealMediaMetadataCache(
            media_type=media_type,
            provider=provider,
            provider_id=provider_id,
            expires_at=expires,
        )
        session.add(row)
    row.tmdb_id = int(tmdb_id)
    row.tvdb_id = item.tvdb_id()
    row.imdb_id = str(item.provider_ids.get("imdb") or "") or None
    row.poster_url = poster_default
    row.localized_poster_url = loc_url or poster_default
    row.localized_poster_lang = loc_lang
    row.metadata_json = meta_json
    row.fetched_at = func.now()
    row.expires_at = expires
    session.flush()
    return row


def resolve_non_arr_source_art(
    session,
    item: ServerLibraryItem,
    *,
    existing_backup_path: str | None = None,
    archive_poster: bool = True,
) -> tuple[str | None, str | None]:
    """Return (compose_source_url, original_backup_path).

    Always archive the server poster once when missing, even when compose uses TMDB art,
    so revert can restore the pre-overlay Plex thumb.
    """
    row = get_or_fetch_metadata_row(session, item, fetch_if_missing=archive_poster)
    backup: str | None = str(existing_backup_path or "").strip() or None
    if archive_poster:
        backup = ensure_original_poster_backup(
            server_type=item.server_type,
            section_id=item.section_id,
            item_id=item.item_id,
            poster_fetch_url=item.poster_fetch_url,
            existing_path=backup,
        )
    if row and (row.localized_poster_url or row.poster_url):
        return str(row.localized_poster_url or row.poster_url), backup
    file_url = backup_file_url(backup)
    return file_url, backup