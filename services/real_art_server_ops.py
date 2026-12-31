"""Dispatch real-overlay media-server calls by server_type."""

from __future__ import annotations

from typing import Any

from services.media_servers.emby_real_art import (
    emby_section_provider_index,
    fetch_emby_poster_locked,
    fetch_emby_server_library_item,
    fetch_emby_thumb_token,
    list_emby_episode_items,
    list_emby_season_items,
    revert_emby_poster,
    upload_emby_poster_jpeg,
)
from services.media_servers.jellyfin_real_art import (
    fetch_jellyfin_poster_locked,
    fetch_jellyfin_server_library_item,
    fetch_jellyfin_thumb_token,
    jellyfin_section_provider_index,
    list_jellyfin_episode_items,
    list_jellyfin_season_items,
    revert_jellyfin_poster,
    upload_jellyfin_poster_jpeg,
)
from services.media_servers.jf_emby_real_art_common import unique_items_by_id
from services.media_servers.plex_real_art import (
    fetch_plex_poster_locked,
    fetch_plex_server_library_item,
    fetch_plex_thumb_token,
    list_plex_episode_items,
    list_plex_season_items,
    plex_section_provider_index,
    unique_plex_items_by_rating_key,
    unlock_plex_poster,
    upload_plex_episode_thumb_jpeg,
    upload_plex_poster_jpeg,
)
from core.logger import logger
from services.media_servers.real_art_adapter import ServerLibraryItem, ServerType


def refresh_poster_art_on_server(server_type: str, item_id: str) -> str:
    """Tell the media server to reload poster art so clients update without a manual refresh."""
    st = normalize_server_type(server_type)
    iid = str(item_id or "").strip()
    if not iid:
        return "skipped_no_item_id"
    try:
        if st == "plex":
            from services.media_servers.plex import refresh_plex_item_metadata

            result = refresh_plex_item_metadata(iid, force_refresh_metadata=True)
            logger.info(
                f"Real art poster player refresh server=plex item={iid} result={result}",
                extra={"emoji_type": "refresh"},
            )
            return str(result)
        if st == "jellyfin":
            from services.media_servers.jellyfin import refresh_jellyfin_item_metadata

            # Do not refresh images from remote metadata; that replaces API-uploaded overlays.
            ok = refresh_jellyfin_item_metadata(iid, refresh_images=False)
            logger.info(
                f"Real art poster player refresh server=jellyfin item={iid} ok={int(ok)}",
                extra={"emoji_type": "refresh"},
            )
            return "ok" if ok else "failed"
        if st == "emby":
            from services.media_servers.emby import refresh_emby_item_metadata

            ok = refresh_emby_item_metadata(iid, refresh_images=False)
            logger.info(
                f"Real art poster player refresh server=emby item={iid} ok={int(ok)}",
                extra={"emoji_type": "refresh"},
            )
            return "ok" if ok else "failed"
    except Exception as exc:
        logger.warning(
            f"Real art poster player refresh failed server={st} item={iid}: {exc}",
            extra={"emoji_type": "warning"},
        )
        return "failed"
    return "skipped"


def normalize_server_type(raw: str | None) -> ServerType:
    text = str(raw or "plex").strip().lower()
    if text in {"jellyfin", "emby", "plex"}:
        return text  # type: ignore[return-value]
    return "plex"


def section_provider_index(
    server_type: str,
    section_id: int | str,
    section_type: str,
) -> dict[str, dict[str, Any]]:
    st = normalize_server_type(server_type)
    sid = str(section_id).strip()
    if st == "jellyfin":
        return jellyfin_section_provider_index(sid, section_type=section_type)
    if st == "emby":
        return emby_section_provider_index(sid, section_type=section_type)
    try:
        plex_sid = int(sid)
    except ValueError:
        return {}
    plex_kind = "movie" if section_type == "movie" else "show"
    return plex_section_provider_index(plex_sid, plex_kind)


def unique_items_for_section(server_type: str, index: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    st = normalize_server_type(server_type)
    if st == "plex":
        return unique_plex_items_by_rating_key(index)
    return unique_items_by_id(index)


def fetch_server_library_item(
    server_type: str,
    *,
    section_id: int | str,
    item_id: str,
    entity_type: str,
    guid_keys: list[str] | None = None,
) -> ServerLibraryItem | None:
    st = normalize_server_type(server_type)
    sid = str(section_id).strip()
    if st == "jellyfin":
        return fetch_jellyfin_server_library_item(
            section_id=sid, item_id=item_id, entity_type=entity_type, guid_keys=guid_keys
        )
    if st == "emby":
        return fetch_emby_server_library_item(
            section_id=sid, item_id=item_id, entity_type=entity_type, guid_keys=guid_keys
        )
    try:
        plex_sid = int(sid)
    except ValueError:
        return None
    return fetch_plex_server_library_item(
        section_id=plex_sid,
        rating_key=item_id,
        entity_type=entity_type,
        guid_keys=guid_keys,
    )


def fetch_poster_locked(server_type: str, item_id: str) -> bool:
    st = normalize_server_type(server_type)
    if st == "jellyfin":
        return fetch_jellyfin_poster_locked(item_id)
    if st == "emby":
        return fetch_emby_poster_locked(item_id)
    return fetch_plex_poster_locked(item_id)


def fetch_thumb_token(server_type: str, item_id: str) -> str | None:
    st = normalize_server_type(server_type)
    if st == "jellyfin":
        return fetch_jellyfin_thumb_token(item_id)
    if st == "emby":
        return fetch_emby_thumb_token(item_id)
    return fetch_plex_thumb_token(item_id)


def fetch_thumb_token_after_poster_change(
    server_type: str,
    item_id: str,
    *,
    previous_token: str | None = None,
    attempts: int = 4,
    delay_s: float = 0.45,
) -> str | None:
    """Read thumb token after upload/refresh; retry until it changes or attempts exhaust."""
    import time

    prev = str(previous_token or "").strip() or None
    last: str | None = None
    for attempt in range(max(1, int(attempts))):
        if attempt:
            time.sleep(float(delay_s))
        tok = fetch_thumb_token(server_type, item_id)
        if not tok:
            continue
        last = tok
        if prev is None or tok != prev:
            return tok
    return last


def upload_poster_jpeg(server_type: str, item_id: str, jpeg_bytes: bytes) -> bool:
    st = normalize_server_type(server_type)
    ok = False
    if st == "jellyfin":
        ok = upload_jellyfin_poster_jpeg(item_id, jpeg_bytes)
    elif st == "emby":
        ok = upload_emby_poster_jpeg(item_id, jpeg_bytes)
    else:
        ok = upload_plex_poster_jpeg(item_id, jpeg_bytes)
    if ok and st == "plex":
        refresh_result = refresh_poster_art_on_server(st, item_id)
        if refresh_result not in {"ok", "skipped", "skipped_no_item_id"}:
            logger.warning(
                f"Real art poster uploaded but player refresh weak server={st} item={item_id} "
                f"result={refresh_result}",
                extra={"emoji_type": "warning"},
            )
    return ok


def upload_episode_thumb_jpeg(server_type: str, item_id: str, jpeg_bytes: bytes) -> bool:
    st = normalize_server_type(server_type)
    ok = False
    if st == "jellyfin":
        ok = upload_jellyfin_poster_jpeg(item_id, jpeg_bytes)
    elif st == "emby":
        ok = upload_emby_poster_jpeg(item_id, jpeg_bytes)
    else:
        ok = upload_plex_episode_thumb_jpeg(item_id, jpeg_bytes)
    if ok and st == "plex":
        refresh_result = refresh_poster_art_on_server(st, item_id)
        if refresh_result not in {"ok", "skipped", "skipped_no_item_id"}:
            logger.warning(
                f"Real art episode thumb uploaded but player refresh weak server={st} item={item_id} "
                f"result={refresh_result}",
                extra={"emoji_type": "warning"},
            )
    return ok


def revert_poster(
    server_type: str,
    item_id: str,
    *,
    clean_jpeg: bytes | None = None,
    catalog_poster_url: str | None = None,
) -> bool:
    st = normalize_server_type(server_type)
    catalog = str(catalog_poster_url or "").strip()
    if catalog and not catalog.startswith("http"):
        catalog = None
    ok = False
    if st == "jellyfin":
        ok = bool(
            revert_jellyfin_poster(
                item_id,
                clean_jpeg=clean_jpeg,
                catalog_poster_url=catalog,
            )
        )
    elif st == "emby":
        ok = bool(
            revert_emby_poster(
                item_id,
                clean_jpeg=clean_jpeg,
                catalog_poster_url=catalog,
            )
        )
    elif clean_jpeg:
        ok = upload_plex_poster_jpeg(item_id, clean_jpeg, lock_poster=False)
        if ok:
            unlock_plex_poster(item_id)
    else:
        ok = False
    if ok and st == "plex":
        refresh_poster_art_on_server(st, item_id)
    return ok


def revert_episode_thumb(
    server_type: str,
    item_id: str,
    *,
    clean_jpeg: bytes | None = None,
    catalog_poster_url: str | None = None,
) -> bool:
    st = normalize_server_type(server_type)
    catalog = str(catalog_poster_url or "").strip()
    if catalog and not catalog.startswith("http"):
        catalog = None
    ok = False
    if st == "jellyfin":
        ok = bool(
            revert_jellyfin_poster(
                item_id,
                clean_jpeg=clean_jpeg,
                catalog_poster_url=catalog,
            )
        )
    elif st == "emby":
        ok = bool(
            revert_emby_poster(
                item_id,
                clean_jpeg=clean_jpeg,
                catalog_poster_url=catalog,
            )
        )
    elif clean_jpeg:
        ok = upload_plex_episode_thumb_jpeg(item_id, clean_jpeg, lock_poster=False)
        if ok:
            unlock_plex_poster(item_id)
    if ok and st == "plex":
        refresh_poster_art_on_server(st, item_id)
    return ok


def unlock_poster(server_type: str, item_id: str) -> bool:
    st = normalize_server_type(server_type)
    if st == "plex":
        return unlock_plex_poster(item_id)
    return revert_poster(st, item_id)


def list_season_stubs(server_type: str, series_item_id: str) -> list[dict[str, Any]]:
    st = normalize_server_type(server_type)
    if st == "jellyfin":
        return list_jellyfin_season_items(series_item_id)
    if st == "emby":
        return list_emby_season_items(series_item_id)
    return list_plex_season_items(series_item_id)


def list_episode_stubs(server_type: str, series_item_id: str) -> list[dict[str, Any]]:
    st = normalize_server_type(server_type)
    if st == "jellyfin":
        return list_jellyfin_episode_items(series_item_id)
    if st == "emby":
        return list_emby_episode_items(series_item_id)
    return list_plex_episode_items(series_item_id)