"""Postgres rolling cache for non-Arr overlay metadata (primarily TMDB)."""

from __future__ import annotations

import os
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
from services.real_art_original_backup import (
    backup_file_url,
    backup_matches_overlay_sha,
    bytes_match_overlay_sha,
    ensure_original_poster_backup,
)
from core.logger import logger
from services.poster_overlay import download_poster_bytes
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
    try:
        from services.overlay_metadata_recheck import overlay_metadata_recheck_days

        return int(overlay_metadata_recheck_days())
    except Exception:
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
    force_refresh: bool = False,
    refresh_outcome: list[str] | None = None,
) -> RealMediaMetadataCache | None:
    key = _provider_key_for_item(item)
    if not key:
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
    if row and not force_refresh:
        if row.expires_at and row.expires_at > now:
            return row
        if not fetch_if_missing:
            return row
    if row and force_refresh and not fetch_if_missing:
        fetch_if_missing = True
    if not tmdb_configured():
        return row
    tmdb_id = _resolve_tmdb_id(item)
    if not tmdb_id:
        return row
    mt = "movie" if item.entity_type == "movie" else "show"
    try:
        details = fetch_real_overlay_item_details(mt, int(tmdb_id))
    except TmdbError:
        if refresh_outcome is not None and force_refresh:
            refresh_outcome.append("failed")
        return row
    if refresh_outcome is not None and force_refresh:
        refresh_outcome.append("ok")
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


def _catalog_poster_fallback_url(row: RealMediaMetadataCache | None) -> str | None:
    if not row:
        return None
    url = str(row.localized_poster_url or row.poster_url or "").strip()
    return url if url.startswith("http") else None


def _player_snapshot_differs_from_backup(
    item: ServerLibraryItem,
    backup_path: str | None,
    overlay_sha256: str | None,
) -> bool:
    """True when the player shows new clean art and we should re-archive (not while overlay is live)."""
    live_url = str(item.poster_fetch_url or "").strip()
    path = str(backup_path or "").strip()
    if not live_url:
        return False
    if not path or not os.path.isfile(path):
        return True
    live = download_poster_bytes(live_url)
    if not live:
        return False
    if bytes_match_overlay_sha(live, overlay_sha256):
        return False
    try:
        from pathlib import Path

        archived = Path(path).read_bytes()
    except OSError:
        return True
    from services.real_art_compose import jpeg_sha256

    return jpeg_sha256(live) != jpeg_sha256(archived)


def resolve_non_arr_source_art(
    session,
    item: ServerLibraryItem,
    *,
    existing_backup_path: str | None = None,
    archive_poster: bool = True,
    overlay_sha256: str | None = None,
    arr_movie: Any = None,
    arr_series: Any = None,
    arr_season: Any = None,
) -> tuple[str | None, str | None]:
    """Return (compose_source_url, original_backup_path)."""
    from services.poster_primary_source import (
        POSTER_PRIMARY_PLAYER,
        arr_catalog_poster_url,
        poster_primary_source,
        primary_poster_fallback_kinds,
    )

    row = get_or_fetch_metadata_row(session, item, fetch_if_missing=archive_poster)
    backup: str | None = str(existing_backup_path or "").strip() or None

    arr_url = arr_catalog_poster_url(arr_movie or arr_season or arr_series)
    catalog = _catalog_poster_fallback_url(row)

    for kind in primary_poster_fallback_kinds():
        if kind == "arr" and arr_url:
            return arr_url, backup
        if kind == "tmdb" and catalog:
            if poster_primary_source() == POSTER_PRIMARY_PLAYER:
                logger.info(
                    f"Real art compose fallback to TMDB catalog item_id={item.item_id} "
                    f"(no clean player snapshot)",
                    extra={"emoji_type": "info"},
                )
            return catalog, backup
        if kind == "player":
            player_url, backup = _resolve_player_live_source_art(
                item,
                backup=backup,
                archive_poster=archive_poster,
                overlay_sha256=overlay_sha256,
            )
            if player_url:
                return player_url, backup

    file_url = backup_file_url(backup)
    if file_url and backup and not backup_matches_overlay_sha(backup, overlay_sha256):
        return file_url, backup
    return None, backup


def iter_clean_revert_source_candidates(
    session,
    item: ServerLibraryItem,
    *,
    existing_backup_path: str | None = None,
    overlay_sha256: str | None = None,
    arr_movie: Any = None,
    arr_series: Any = None,
    arr_season: Any = None,
) -> list[tuple[str, str]]:
    """Ordered clean art URLs for revert (current poster-source policy, snapshot first)."""
    from services.poster_primary_source import arr_catalog_poster_url, primary_poster_fallback_kinds

    seen: set[str] = set()
    ordered: list[tuple[str, str]] = []

    def _add(label: str, url: str | None) -> None:
        text = str(url or "").strip()
        if not text or text in seen:
            return
        seen.add(text)
        ordered.append((label, text))

    backup: str | None = str(existing_backup_path or "").strip() or None
    if backup and not backup_matches_overlay_sha(backup, overlay_sha256):
        _add("archived snapshot", backup_file_url(backup))

    row = get_or_fetch_metadata_row(session, item, fetch_if_missing=False)
    arr_url = arr_catalog_poster_url(arr_movie or arr_season or arr_series)
    catalog = _catalog_poster_fallback_url(row)

    for kind in primary_poster_fallback_kinds():
        if kind == "arr":
            if arr_url:
                _add("revert arr sync poster", arr_url)
        elif kind == "tmdb":
            if catalog:
                _add("revert tmdb catalog", catalog)
        elif kind == "player":
            player_url, _backup_after = _resolve_player_live_source_art(
                item,
                backup=backup,
                archive_poster=False,
                overlay_sha256=overlay_sha256,
            )
            if player_url:
                _add("revert media server poster", player_url)

    return ordered


def _resolve_player_live_source_art(
    item: ServerLibraryItem,
    *,
    backup: str | None,
    archive_poster: bool,
    overlay_sha256: str | None,
) -> tuple[str | None, str | None]:
    live_url = str(item.poster_fetch_url or "").strip()
    if archive_poster and live_url:
        archive_existing = backup
        if backup and _player_snapshot_differs_from_backup(item, backup, overlay_sha256):
            try:
                from pathlib import Path

                Path(backup).unlink(missing_ok=True)
            except OSError:
                pass
            archive_existing = None
            backup = None
        backup = ensure_original_poster_backup(
            server_type=item.server_type,
            section_id=item.section_id,
            item_id=item.item_id,
            poster_fetch_url=live_url,
            existing_path=archive_existing,
            overlay_sha256=overlay_sha256,
        )

    backup_ok = bool(backup) and not backup_matches_overlay_sha(backup, overlay_sha256)
    if backup_ok:
        file_url = backup_file_url(backup)
        if file_url:
            return file_url, backup

    if live_url:
        live_bytes = download_poster_bytes(live_url)
        if live_bytes:
            if overlay_sha256:
                if not bytes_match_overlay_sha(live_bytes, overlay_sha256):
                    return live_url, backup
            elif not backup_ok:
                return live_url, backup

    file_url = backup_file_url(backup)
    if file_url and backup and not backup_matches_overlay_sha(backup, overlay_sha256):
        return file_url, backup
    return None, backup