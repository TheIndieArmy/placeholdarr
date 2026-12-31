"""Emby API poster upload and library indexing for real-media overlays."""

from __future__ import annotations

import base64
from typing import Any

import requests

from core.config import settings
from core.logger import logger
from services.media_servers.emby import _build_url, _session, emby_search_items
from services.media_servers.jf_emby_real_art_common import (
    REAL_ART_ITEM_FIELDS,
    build_provider_index,
    restore_primary_from_remote_catalog,
    server_library_item_from_json,
    server_library_items_from_api_rows,
    thumb_token_from_item,
)
from services.media_servers.real_art_adapter import ServerLibraryItem


def _enabled() -> bool:
    return bool(getattr(settings, "emby_enabled", False))


def _emby_api_base(base_url: str) -> str:
    base = str(base_url or "").rstrip("/")
    if base.endswith("/emby"):
        return base
    return f"{base}/emby"


def _credentials_configured(*, base_url: str | None = None, token: str | None = None) -> bool:
    url = str(base_url if base_url is not None else getattr(settings, "EMBY_URL", "") or "").strip()
    tok = str(token if token is not None else getattr(settings, "EMBY_TOKEN", "") or "").strip()
    return bool(url and tok)


def _libraries_from_virtual_folders(
    folders: Any,
    *,
    placeholder_library_ids: set[str] | None,
) -> list[dict[str, Any]]:
    skip_ids = {str(x).strip().lower() for x in (placeholder_library_ids or set()) if str(x).strip()}
    out: list[dict[str, Any]] = []
    if not isinstance(folders, list):
        return out
    for folder in folders:
        if not isinstance(folder, dict):
            continue
        ctype = str(folder.get("CollectionType") or "").lower()
        if ctype not in {"movies", "tvshows"}:
            continue
        item_id = str(folder.get("ItemId") or "").strip()
        if not item_id:
            continue
        is_placeholder = bool(skip_ids) and item_id.lower() in skip_ids
        out.append(
            {
                "server_type": "emby",
                "section_id": item_id,
                "section_type": "movie" if ctype == "movies" else "show",
                "title": str(folder.get("Name") or ""),
                "item_count": 0,
                "is_placeholder_section": is_placeholder,
            }
        )
    return out


def list_emby_libraries_for_paths(
    *,
    base_url: str | None = None,
    token: str | None = None,
    placeholder_library_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """List movie/TV virtual folders for Settings Paths (URL+token only; not ENABLE_EMBY)."""
    if not _credentials_configured(base_url=base_url, token=token):
        return [], "Emby URL and API key are required"
    url = _emby_api_base(str(base_url or getattr(settings, "EMBY_URL", "") or "").strip())
    tok = str(token if token is not None else getattr(settings, "EMBY_TOKEN", "") or "").strip()
    sess = requests.Session()
    sess.headers.update(
        {
            "X-Emby-Token": tok,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
    )
    try:
        resp = sess.get(f"{url}/Library/VirtualFolders", timeout=20)
        if resp.status_code == 401:
            return [], (
                "Emby rejected the API key (HTTP 401). Confirm the URL points at Emby "
                "and paste a fresh API key under Media Integrations."
            )
        if resp.status_code != 200:
            logger.debug(
                f"Emby VirtualFolders for paths returned {resp.status_code}",
                extra={"emoji_type": "debug"},
            )
            return [], f"Emby library list failed (HTTP {resp.status_code})"
        return (
            _libraries_from_virtual_folders(resp.json() or [], placeholder_library_ids=placeholder_library_ids),
            None,
        )
    except Exception as exc:
        logger.debug(f"Emby VirtualFolders for paths failed: {exc}", extra={"emoji_type": "debug"})
        return [], "Could not reach Emby to list libraries"


def emby_primary_image_url(item_id: str, tag: str) -> str:
    base = str(getattr(settings, "EMBY_URL", "") or "").rstrip("/")
    iid = str(item_id or "").strip()
    tok = str(tag or "").strip()
    if not base or not iid:
        return ""
    if not base.endswith("/emby"):
        base = f"{base}/emby"
    path = f"{base}/Items/{iid}/Images/Primary"
    qs = []
    if tok:
        qs.append(f"tag={tok}")
    qs.append("maxHeight=2000")
    url = f"{path}?{'&'.join(qs)}"
    token = str(getattr(settings, "EMBY_TOKEN", "") or "").strip()
    if token:
        url = f"{url}&api_key={token}"
    return url


def list_selectable_emby_libraries(*, placeholder_library_ids: set[str] | None = None) -> list[dict[str, Any]]:
    if not _enabled():
        return []
    sess = _session()
    try:
        resp = sess.get(_build_url("Library/VirtualFolders"), timeout=20)
        if resp.status_code != 200:
            return []
        folders = resp.json() or []
    except Exception as exc:
        logger.debug(f"Emby VirtualFolders failed: {exc}", extra={"emoji_type": "debug"})
        return []
    return _libraries_from_virtual_folders(folders, placeholder_library_ids=placeholder_library_ids)


def emby_section_provider_index(parent_id: str, *, section_type: str) -> dict[str, dict[str, Any]]:
    if not _enabled():
        return {}
    include = "Movie" if section_type == "movie" else "Series"
    params: dict[str, Any] = {
        "ParentId": str(parent_id).strip(),
        "Recursive": "true",
        "IncludeItemTypes": include,
        "Fields": REAL_ART_ITEM_FIELDS,
        "EnableImageTypes": "Primary",
        "Limit": 250,
    }
    out: dict[str, dict[str, Any]] = {}
    start = 0
    while True:
        params["StartIndex"] = start
        items = emby_search_items(params)
        if not items:
            break
        out.update(build_provider_index(items))
        if len(items) < int(params["Limit"]):
            break
        start += len(items)
    return out


def fetch_emby_item_json(item_id: str) -> dict[str, Any] | None:
    if not _enabled():
        return None
    iid = str(item_id or "").strip()
    if not iid:
        return None
    items = emby_search_items({"Ids": iid, "Fields": REAL_ART_ITEM_FIELDS, "Limit": 1})
    if items and isinstance(items[0], dict):
        return items[0]
    sess = _session()
    try:
        resp = sess.get(_build_url(f"Items/{iid}"), params={"Fields": REAL_ART_ITEM_FIELDS}, timeout=20)
        if resp.status_code == 200:
            body = resp.json()
            return body if isinstance(body, dict) else None
    except Exception as exc:
        logger.debug(f"Emby item fetch failed id={iid}: {exc}", extra={"emoji_type": "debug"})
    return None


def fetch_emby_server_library_item(
    *,
    section_id: str,
    item_id: str,
    entity_type: str,
    guid_keys: list[str] | None = None,
) -> ServerLibraryItem | None:
    _ = guid_keys
    item = fetch_emby_item_json(item_id)
    if not item:
        return None
    return server_library_item_from_json(
        server_type="emby",
        section_id=section_id,
        item=item,
        entity_type=entity_type,
        poster_url_builder=lambda iid, tag: emby_primary_image_url(iid, tag),
    )


def fetch_emby_poster_locked(item_id: str) -> bool:
    item = fetch_emby_item_json(item_id)
    if not item:
        return False
    from services.media_servers.jf_emby_real_art_common import poster_locked_from_item

    return poster_locked_from_item(item)


def fetch_emby_thumb_token(item_id: str) -> str | None:
    item = fetch_emby_item_json(item_id)
    if not item:
        return None
    tok = thumb_token_from_item(item)
    return tok or None


def upload_emby_poster_jpeg(item_id: str, jpeg_bytes: bytes) -> bool:
    if not _enabled():
        return False
    iid = str(item_id or "").strip()
    if not iid or not jpeg_bytes:
        return False
    url = _build_url(f"Items/{iid}/Images/Primary")
    token = str(getattr(settings, "EMBY_TOKEN", "") or "").strip()
    # Emby decodes the request body as Base-64 (Jellyfin uses the same encoding).
    body = base64.b64encode(jpeg_bytes)
    headers = {
        "X-Emby-Token": token,
        "Content-Type": "image/jpeg",
        "Accept": "application/json",
    }
    try:
        resp = requests.post(url, data=body, headers=headers, timeout=90)
        if resp.status_code in (200, 201, 204):
            logger.info(
                f"Emby real overlay poster uploaded item_id={iid} bytes={len(jpeg_bytes)}",
                extra={"emoji_type": "refresh"},
            )
            return True
        logger.warning(
            f"Emby poster upload failed item_id={iid} status={resp.status_code}: {resp.text[:200]}",
            extra={"emoji_type": "warning"},
        )
    except Exception as exc:
        logger.warning(f"Emby poster upload failed item_id={iid}: {exc}", extra={"emoji_type": "warning"})
    return False


def revert_emby_poster(
    item_id: str,
    *,
    clean_jpeg: bytes | None = None,
    catalog_poster_url: str | None = None,
) -> bool:
    if not _enabled():
        return False
    iid = str(item_id or "").strip()
    if not iid:
        return False
    sess = _session()
    if clean_jpeg and upload_emby_poster_jpeg(iid, clean_jpeg):
        return True
    if catalog_poster_url and restore_primary_from_remote_catalog(
        sess,
        build_url=_build_url,
        item_id=iid,
        catalog_poster_url=catalog_poster_url,
        upload_primary_jpeg=lambda data: upload_emby_poster_jpeg(iid, data),
    ):
        return True
    return False


def list_emby_season_items(series_item_id: str) -> list[dict[str, Any]]:
    if not _enabled():
        return []
    sid = str(series_item_id or "").strip()
    items = emby_search_items(
        {
            "ParentId": sid,
            "IncludeItemTypes": "Season",
            "Fields": REAL_ART_ITEM_FIELDS,
            "EnableImageTypes": "Primary",
            "Limit": 200,
        }
    )
    seasons: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        iid = str(item.get("Id") or "").strip()
        if not iid:
            continue
        try:
            sn = int(item.get("IndexNumber") if item.get("IndexNumber") is not None else -1)
        except (TypeError, ValueError):
            sn = -1
        seasons.append(
            {
                "rating_key": iid,
                "season_number": sn,
                "thumb": thumb_token_from_item(item),
                "title": str(item.get("Name") or ""),
            }
        )
    return seasons


def list_emby_episode_search_items(series_item_id: str) -> list[dict[str, Any]]:
    if not _enabled():
        return []
    sid = str(series_item_id or "").strip()
    if not sid:
        return []
    return emby_search_items(
        {
            "ParentId": sid,
            "Recursive": True,
            "IncludeItemTypes": "Episode",
            "Fields": REAL_ART_ITEM_FIELDS,
            "EnableImageTypes": "Primary",
            "Limit": 5000,
        }
    )


def list_emby_episode_items(series_item_id: str) -> list[dict[str, Any]]:
    eps: list[dict[str, Any]] = []
    for item in list_emby_episode_search_items(series_item_id):
        if not isinstance(item, dict):
            continue
        iid = str(item.get("Id") or "").strip()
        if not iid:
            continue
        try:
            sn = int(item.get("ParentIndexNumber") if item.get("ParentIndexNumber") is not None else -1)
        except (TypeError, ValueError):
            sn = -1
        try:
            en = int(item.get("IndexNumber") if item.get("IndexNumber") is not None else -1)
        except (TypeError, ValueError):
            en = -1
        eps.append(
            {
                "rating_key": iid,
                "season_number": sn,
                "episode_number": en,
                "thumb": thumb_token_from_item(item),
                "title": str(item.get("Name") or ""),
            }
        )
    return eps


class EmbyRealArtAdapter:
    def fetch_library_item(
        self,
        section_id: int | str,
        item_id: str,
        *,
        entity_type: str = "movie",
        guid_keys: list[str] | None = None,
    ) -> ServerLibraryItem | None:
        return fetch_emby_server_library_item(
            section_id=str(section_id),
            item_id=item_id,
            entity_type=entity_type,
            guid_keys=guid_keys,
        )

    def list_season_items(self, series_item_id: str) -> list[ServerLibraryItem]:
        rows: list[ServerLibraryItem] = []
        for row in list_emby_season_items(series_item_id):
            iid = str(row.get("rating_key") or "")
            parsed = fetch_emby_server_library_item(
                section_id="",
                item_id=iid,
                entity_type="season",
            )
            if parsed:
                parsed.season_number = int(row.get("season_number") or 0)
                rows.append(parsed)
        return rows

    def upload_poster_jpeg(self, item_id: str, jpeg_bytes: bytes) -> bool:
        return upload_emby_poster_jpeg(item_id, jpeg_bytes)

    def upload_episode_thumb_jpeg(self, item_id: str, jpeg_bytes: bytes) -> bool:
        return upload_emby_poster_jpeg(item_id, jpeg_bytes)

    def list_episode_items(self, series_item_id: str) -> list[ServerLibraryItem]:
        return server_library_items_from_api_rows(
            server_type="emby",
            items=list_emby_episode_search_items(series_item_id),
            entity_type="episode",
            poster_url_builder=lambda iid, tag: emby_primary_image_url(iid, tag),
            section_id="",
        )

    def unlock_poster(self, item_id: str) -> bool:
        return revert_emby_poster(item_id)

    def fetch_thumb_token(self, item_id: str) -> str | None:
        return fetch_emby_thumb_token(item_id)