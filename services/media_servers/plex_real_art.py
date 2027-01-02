"""Plex API poster upload and library indexing for real-media overlays."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

import requests

from core.config import settings
from core.logger import logger
from services.media_servers.plex import _plex_base_and_token
from services.media_servers.plex_collections import list_plex_sections

_PLEX_GUID_URI_RE = re.compile(r"^(tmdb|tvdb)://(\d+)$", re.IGNORECASE)
_PLEX_PATH_TAG_RE = re.compile(r"\{(tmdb|tvdb)-(\d+)\}", re.IGNORECASE)
_PLEX_INDEX_PAGE_SIZE = 250


def list_selectable_plex_libraries(*, placeholder_section_ids: set[int] | None = None) -> list[dict[str, Any]]:
    """Plex movie/show sections for the real-overlay picker."""
    skip = {int(x) for x in (placeholder_section_ids or set()) if int(x) > 0}
    out: list[dict[str, Any]] = []
    for row in list_plex_sections(refresh=False):
        try:
            sid = int(row.get("id"))
        except (TypeError, ValueError):
            continue
        stype = str(row.get("type") or "").strip().lower()
        if stype not in {"movie", "show"}:
            continue
        out.append(
            {
                "server_type": "plex",
                "section_id": sid,
                "section_type": "movie" if stype == "movie" else "show",
                "title": str(row.get("title") or ""),
                "item_count": int(row.get("item_count") or 0),
                "is_placeholder_section": sid in skip,
            }
        )
    return out


def plex_fetch_url(path_or_url: str) -> str:
    """Absolute URL for a Plex art path or thumb attribute."""
    text = str(path_or_url or "").strip()
    if not text:
        return ""
    if text.startswith("http://") or text.startswith("https://"):
        return text
    plex_url, token = _plex_base_and_token()
    if not plex_url:
        return ""
    base = plex_url.rstrip("/")
    path = text if text.startswith("/") else f"/{text}"
    sep = "&" if "?" in path else "?"
    tok = str(token or "").strip()
    if tok:
        return f"{base}{path}{sep}X-Plex-Token={tok}"
    return f"{base}{path}"


def unique_plex_items_by_rating_key(index: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Collapse provider GUID index entries to one row per Plex ratingKey."""
    by_rk: dict[str, dict[str, Any]] = {}
    for guid_key, meta in index.items():
        rk = str(meta.get("rating_key") or "").strip()
        if not rk:
            continue
        if rk not in by_rk:
            by_rk[rk] = {
                "rating_key": rk,
                "thumb": meta.get("thumb"),
                "title": meta.get("title"),
                "guid_keys": [str(guid_key)],
            }
        else:
            keys = list(by_rk[rk].get("guid_keys") or [])
            keys.append(str(guid_key))
            by_rk[rk]["guid_keys"] = keys
    return by_rk


def _stub_from_plex_elem(elem: ET.Element) -> dict[str, str]:
    return {
        "rating_key": str(elem.attrib.get("ratingKey") or ""),
        "thumb": str(elem.attrib.get("thumb") or ""),
        "title": str(elem.attrib.get("title") or ""),
    }


def _index_plex_elem(
    out: dict[str, dict[str, Any]],
    elem: ET.Element,
    *,
    allowed_providers: frozenset[str],
) -> None:
    stub = _stub_from_plex_elem(elem)
    if not stub.get("rating_key"):
        return
    for guid_elem in elem.findall("Guid"):
        raw_gid = str(guid_elem.attrib.get("id") or "").strip()
        match = _PLEX_GUID_URI_RE.match(raw_gid)
        if match and match.group(1).lower() in allowed_providers:
            out[f"{match.group(1).lower()}:{match.group(2)}"] = dict(stub)
    for part in elem.findall(".//Part"):
        fpath = str(part.attrib.get("file") or "")
        if not fpath:
            continue
        for match in _PLEX_PATH_TAG_RE.finditer(fpath):
            provider = match.group(1).lower()
            if provider in allowed_providers:
                out[f"{provider}:{match.group(2)}"] = dict(stub)


def plex_section_provider_index(section_id: int, section_type: str) -> dict[str, dict[str, Any]]:
    """Map ``tmdb:123`` / ``tvdb:456`` to Plex item metadata stubs (paged library reads)."""
    from services.media_servers.plex_lookup import get_plex_server

    plex = get_plex_server()
    if not plex:
        return {}
    stype = str(section_type or "movie").strip().lower()
    type_code = 1 if stype == "movie" else 2
    tag = "Video" if stype == "movie" else "Directory"
    allowed = frozenset({"tmdb"} if stype == "movie" else {"tvdb", "tmdb"})
    out: dict[str, dict[str, Any]] = {}
    start = 0
    page = _PLEX_INDEX_PAGE_SIZE
    while True:
        path = (
            f"/library/sections/{int(section_id)}/all"
            f"?type={type_code}&includeGuids=1"
            f"&X-Plex-Container-Start={start}&X-Plex-Container-Size={page}"
        )
        root = plex.query(path)
        if root is None:
            break
        elems = list(root.findall(tag))
        if not elems:
            break
        for elem in elems:
            _index_plex_elem(out, elem, allowed_providers=allowed)
        start += len(elems)
        if len(elems) < page:
            break
    return out


def _plex_local_tag(tag: str) -> str:
    return str(tag or "").split("}")[-1]


def _plex_iter_local(root: ET.Element, local_name: str):
    name = str(local_name or "").strip()
    if not name:
        return
    for elem in root.iter():
        if _plex_local_tag(elem.tag) == name:
            yield elem


def _photo_resource_from_attribs(attrib: dict[str, str]) -> str | None:
    for attr in ("key", "url"):
        raw = str(attrib.get(attr) or "").strip()
        if raw:
            return raw
    return None


def _list_plex_poster_resources(rating_key: str) -> list[dict[str, str]]:
    """List custom poster resources from Plex ``/posters`` (namespace-safe)."""
    plex_url, token = _plex_base_and_token()
    key = str(rating_key or "").strip()
    if not plex_url or not token or not key:
        return []
    try:
        url = f"{plex_url}/library/metadata/{key}/posters"
        resp = requests.get(url, headers={"X-Plex-Token": token}, timeout=30)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
    except Exception as exc:
        logger.debug(
            f"Plex poster list failed rating_key={key}: {exc}",
            extra={"emoji_type": "debug"},
        )
        return []
    out: list[dict[str, str]] = []
    for photo in _plex_iter_local(root, "Photo"):
        resource = _photo_resource_from_attribs(photo.attrib)
        if not resource:
            continue
        out.append(
            {
                "resource": resource,
                "id": str(photo.attrib.get("id") or photo.attrib.get("ratingKey") or ""),
                "selected": str(photo.attrib.get("selected") or "0"),
                "provider": str(photo.attrib.get("provider") or ""),
            }
        )
    return out


def _pick_plex_poster_resource_after_upload(
    rating_key: str,
    *,
    previous_thumb: str | None = None,
) -> str | None:
    """Choose a poster resource after POST when the upload response XML is empty."""
    photos = _list_plex_poster_resources(rating_key)
    if not photos:
        return None
    prev = str(previous_thumb or "").strip() or None

    def _score(row: dict[str, str]) -> tuple[int, int, int]:
        resource = str(row.get("resource") or "")
        provider = str(row.get("provider") or "").lower()
        selected = str(row.get("selected") or "0") == "1"
        pid = str(row.get("id") or "")
        try:
            id_num = int(pid)
        except ValueError:
            id_num = 0
        thumb_match = 1 if prev and prev in resource else 0
        localish = 1 if "local" in provider or provider in {"", "none"} else 0
        return (thumb_match, localish, id_num if not selected else -1)

    best = max(photos, key=_score)
    return str(best.get("resource") or "").strip() or None


def fetch_plex_thumb_token(rating_key: str) -> str | None:
    plex_url, token = _plex_base_and_token()
    if not plex_url or not token or not rating_key:
        return None
    try:
        url = f"{plex_url}/library/metadata/{rating_key}"
        resp = requests.get(url, headers={"X-Plex-Token": token}, params={"includeElements": 0}, timeout=20)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        for video in list(_plex_iter_local(root, "Video")) + list(_plex_iter_local(root, "Directory")):
            thumb = video.attrib.get("thumb")
            if thumb:
                return str(thumb)
        meta = next(_plex_iter_local(root, "Metadata"), None)
        if meta is not None and meta.attrib.get("thumb"):
            return str(meta.attrib.get("thumb"))
    except Exception as exc:
        logger.debug(f"Plex thumb fetch failed rating_key={rating_key}: {exc}", extra={"emoji_type": "debug"})
    return None


def _poster_resource_from_upload_xml(xml_text: str) -> str | None:
    try:
        root = ET.fromstring(str(xml_text or ""))
    except ET.ParseError:
        return None
    photos = list(_plex_iter_local(root, "Photo"))
    if not photos:
        photos = list(_plex_iter_local(root, "Poster"))
    for photo in photos:
        resource = _photo_resource_from_attribs(photo.attrib)
        if resource:
            return resource
    return None


def select_plex_poster(
    rating_key: str,
    poster_resource: str,
    *,
    lock_poster: bool = True,
) -> bool:
    """Apply an uploaded or library poster URL as the active thumb."""
    plex_url, token = _plex_base_and_token()
    key = str(rating_key or "").strip()
    resource = str(poster_resource or "").strip()
    if not plex_url or not token or not key or not resource:
        return False
    full_url = plex_fetch_url(resource)
    if not full_url:
        return False
    try:
        url = f"{plex_url}/library/metadata/{key}/poster"
        resp = requests.put(
            url,
            headers={"X-Plex-Token": token},
            params={"url": full_url, "thumb.locked": 1 if lock_poster else 0},
            timeout=30,
        )
        resp.raise_for_status()
        logger.info(
            f"Plex poster selected rating_key={key} locked={int(lock_poster)} "
            f"resource={resource[:120]}",
            extra={"emoji_type": "refresh"},
        )
        return True
    except Exception as exc:
        logger.warning(
            f"Plex poster select failed rating_key={key}: {exc}",
            extra={"emoji_type": "warning"},
        )
        return False


def upload_plex_poster_jpeg(
    rating_key: str,
    jpeg_bytes: bytes,
    *,
    lock_poster: bool = True,
) -> bool:
    if not getattr(settings, "plex_enabled", False):
        return False
    plex_url, token = _plex_base_and_token()
    key = str(rating_key or "").strip()
    if not plex_url or not token or not key or not jpeg_bytes:
        return False
    try:
        prev_thumb = fetch_plex_thumb_token(key)
        url = f"{plex_url}/library/metadata/{key}/posters"
        headers = {"X-Plex-Token": token, "Content-Type": "image/jpeg"}
        resp = requests.post(url, data=jpeg_bytes, headers=headers, timeout=90)
        resp.raise_for_status()
        resource = _poster_resource_from_upload_xml(resp.text)
        if not resource:
            resource = _pick_plex_poster_resource_after_upload(key, previous_thumb=prev_thumb)
        if not resource:
            new_thumb = fetch_plex_thumb_token(key)
            if new_thumb and new_thumb != (prev_thumb or ""):
                logger.info(
                    f"Plex poster upload applied without Photo XML rating_key={key}",
                    extra={"emoji_type": "refresh"},
                )
                return True
            logger.warning(
                f"Plex poster upload missing Photo resource in response rating_key={key}",
                extra={"emoji_type": "warning"},
            )
            return False
        selected = select_plex_poster(key, resource, lock_poster=lock_poster)
        logger.info(
            f"Plex real overlay poster uploaded rating_key={key} bytes={len(jpeg_bytes)} "
            f"selected={int(selected)} locked={int(lock_poster and selected)}",
            extra={"emoji_type": "refresh"},
        )
        return selected
    except Exception as exc:
        logger.warning(
            f"Plex poster upload failed rating_key={key}: {exc}",
            extra={"emoji_type": "warning"},
        )
        return False


def upload_plex_episode_thumb_jpeg(
    rating_key: str,
    jpeg_bytes: bytes,
    *,
    lock_poster: bool = True,
) -> bool:
    """Upload episode landscape thumb via Plex ``/thumbs`` + active ``/thumb`` select."""
    if not getattr(settings, "plex_enabled", False):
        return False
    plex_url, token = _plex_base_and_token()
    key = str(rating_key or "").strip()
    if not plex_url or not token or not key or not jpeg_bytes:
        return False
    try:
        prev_thumb = fetch_plex_thumb_token(key)
        url = f"{plex_url}/library/metadata/{key}/thumbs"
        headers = {"X-Plex-Token": token, "Content-Type": "image/jpeg"}
        resp = requests.post(url, data=jpeg_bytes, headers=headers, timeout=90)
        resp.raise_for_status()
        resource = _poster_resource_from_upload_xml(resp.text)
        if not resource:
            resource = _pick_plex_poster_resource_after_upload(key, previous_thumb=prev_thumb)
        if not resource:
            new_thumb = fetch_plex_thumb_token(key)
            if new_thumb and new_thumb != (prev_thumb or ""):
                logger.info(
                    f"Plex episode thumb upload applied without Photo XML rating_key={key}",
                    extra={"emoji_type": "refresh"},
                )
                return True
            return False
        full_url = plex_fetch_url(resource)
        if not full_url:
            return False
        thumb_url = f"{plex_url}/library/metadata/{key}/thumb"
        resp2 = requests.put(
            thumb_url,
            headers={"X-Plex-Token": token},
            params={"url": full_url, "thumb.locked": 1 if lock_poster else 0},
            timeout=30,
        )
        resp2.raise_for_status()
        logger.info(
            f"Plex real overlay episode thumb uploaded rating_key={key} bytes={len(jpeg_bytes)}",
            extra={"emoji_type": "refresh"},
        )
        return True
    except Exception as exc:
        logger.warning(
            f"Plex episode thumb upload failed rating_key={key}: {exc}",
            extra={"emoji_type": "warning"},
        )
        return False


def list_plex_episode_items(series_rating_key: str) -> list[dict[str, Any]]:
    """Episode rating keys under a show (``allLeaves``)."""
    plex_url, token = _plex_base_and_token()
    key = str(series_rating_key or "").strip()
    if not plex_url or not token or not key:
        return []
    page_size = 5000
    leaves: list[dict[str, Any]] = []
    try:
        url = f"{plex_url}/library/metadata/{key}/allLeaves"
        offset = 0
        while True:
            resp = requests.get(
                url,
                headers={"Accept": "application/json", "X-Plex-Token": token},
                params={"X-Plex-Container-Start": offset, "X-Plex-Container-Size": page_size},
                timeout=120,
            )
            resp.raise_for_status()
            container = resp.json().get("MediaContainer") or {}
            batch = container.get("Metadata") or []
            if not isinstance(batch, list):
                break
            leaves.extend([x for x in batch if isinstance(x, dict)])
            total = container.get("totalSize")
            try:
                total_n = int(total) if total is not None else len(leaves)
            except (TypeError, ValueError):
                total_n = len(leaves)
            offset += len(batch)
            if not batch or offset >= total_n or len(batch) < page_size:
                break
    except Exception as exc:
        logger.debug(f"Plex episode list failed key={key}: {exc}", extra={"emoji_type": "debug"})
        return []
    out: list[dict[str, Any]] = []
    for leaf in leaves:
        if not isinstance(leaf, dict):
            continue
        if str(leaf.get("type") or "").lower() != "episode":
            continue
        rk = str(leaf.get("ratingKey") or "").strip()
        if not rk:
            continue
        try:
            sn = int(leaf.get("parentIndex") if leaf.get("parentIndex") is not None else -1)
        except (TypeError, ValueError):
            sn = -1
        try:
            en = int(leaf.get("index") if leaf.get("index") is not None else -1)
        except (TypeError, ValueError):
            en = -1
        out.append(
            {
                "rating_key": rk,
                "season_number": sn,
                "episode_number": en,
                "title": str(leaf.get("title") or ""),
                "thumb": str(leaf.get("thumb") or ""),
            }
        )
    return out


def unlock_plex_poster(rating_key: str) -> bool:
    plex_url, token = _plex_base_and_token()
    key = str(rating_key or "").strip()
    if not plex_url or not token or not key:
        return False
    try:
        url = f"{plex_url}/library/metadata/{key}"
        resp = requests.put(
            url,
            headers={"X-Plex-Token": token},
            params={"thumb.locked": 0},
            timeout=20,
        )
        resp.raise_for_status()
        logger.info(f"Plex poster unlocked rating_key={key}", extra={"emoji_type": "refresh"})
        return True
    except Exception as exc:
        logger.warning(f"Plex thumb unlock failed rating_key={key}: {exc}", extra={"emoji_type": "warning"})
        return False


def list_plex_season_items(series_rating_key: str) -> list[dict[str, Any]]:
    """Season rating keys under a show."""
    plex_url, token = _plex_base_and_token()
    key = str(series_rating_key or "").strip()
    if not plex_url or not token or not key:
        return []
    try:
        url = f"{plex_url}/library/metadata/{key}/children"
        resp = requests.get(url, headers={"X-Plex-Token": token}, timeout=30)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        seasons: list[dict[str, Any]] = []
        for node in root.findall(".//Directory"):
            if str(node.attrib.get("type") or "").lower() != "season":
                continue
            idx = node.attrib.get("index") or node.attrib.get("parentIndex")
            try:
                sn = int(idx)
            except (TypeError, ValueError):
                sn = 0
            rk = str(node.attrib.get("ratingKey") or "").strip()
            if not rk:
                continue
            seasons.append(
                {
                    "rating_key": rk,
                    "season_number": sn,
                    "thumb": str(node.attrib.get("thumb") or ""),
                    "title": str(node.attrib.get("title") or ""),
                }
            )
        return seasons
    except Exception as exc:
        logger.debug(f"Plex season list failed series_key={key}: {exc}", extra={"emoji_type": "debug"})
        return []


def _plex_metadata_json(rating_key: str) -> dict[str, Any] | None:
    plex_url, token = _plex_base_and_token()
    key = str(rating_key or "").strip()
    if not plex_url or not token or not key:
        return None
    try:
        resp = requests.get(
            f"{plex_url}/library/metadata/{key}",
            headers={"Accept": "application/json", "X-Plex-Token": token},
            timeout=25,
        )
        resp.raise_for_status()
        meta_list = (resp.json().get("MediaContainer") or {}).get("Metadata") or []
        if meta_list and isinstance(meta_list[0], dict):
            return meta_list[0]
    except Exception as exc:
        logger.debug(f"Plex metadata JSON failed rating_key={key}: {exc}", extra={"emoji_type": "debug"})
    return None


def fetch_plex_poster_locked(rating_key: str) -> bool:
    meta = _plex_metadata_json(rating_key)
    if not meta:
        return False
    for field in meta.get("Field") or []:
        if not isinstance(field, dict):
            continue
        if str(field.get("name") or "").lower() == "thumb" and bool(field.get("locked")):
            return True
    return False


def _stream_from_plex_dict(stream: dict[str, Any]) -> dict[str, Any] | None:
    try:
        stype = int(stream.get("streamType") or 0)
    except (TypeError, ValueError):
        return None
    if stype == 1:
        height = int(stream.get("height") or 0)
        width = int(stream.get("width") or 0)
        parts = [
            str(stream.get("displayTitle") or ""),
            str(stream.get("colorTrc") or ""),
            str(stream.get("profile") or ""),
        ]
        if stream.get("DOVIPresent"):
            parts.append("dolby vision")
        hdr = " ".join(parts).lower()
        vdr = ""
        if "dolby vision" in hdr or stream.get("DOVIPresent"):
            vdr = "DV HDR10" if "hdr" in hdr else "DV"
        elif "hdr10+" in hdr:
            vdr = "HDR10+"
        elif "hdr10" in hdr:
            vdr = "HDR10"
        elif "hlg" in hdr:
            vdr = "HLG"
        elif "hdr" in hdr:
            vdr = "HDR"
        return {
            "width": width,
            "height": height,
            "videoDynamicRange": vdr,
            "audioCodec": "",
            "audioProfile": "",
            "audioChannels": None,
        }
    if stype == 2:
        return {
            "width": None,
            "height": None,
            "videoDynamicRange": "",
            "audioCodec": str(stream.get("codec") or stream.get("audioCodec") or ""),
            "audioProfile": str(stream.get("profile") or stream.get("audioProfile") or ""),
            "audioChannels": stream.get("channels") or stream.get("audioChannels"),
        }
    return None


def _merge_stream_parts(meta: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    video: dict[str, Any] | None = None
    audio: dict[str, Any] | None = None
    edition = ""
    for media in meta.get("Media") or []:
        if not isinstance(media, dict):
            continue
        edition = edition or str(media.get("editionTitle") or media.get("edition") or "")
        for part in media.get("Part") or []:
            if not isinstance(part, dict):
                continue
            for stream in part.get("Stream") or []:
                if not isinstance(stream, dict):
                    continue
                parsed = _stream_from_plex_dict(stream)
                if not parsed:
                    continue
                if parsed.get("height"):
                    if video is None or int(parsed.get("height") or 0) > int(video.get("height") or 0):
                        video = parsed
                if parsed.get("audioCodec"):
                    audio = parsed
    if video and audio:
        merged = dict(video)
        merged["audioCodec"] = audio.get("audioCodec") or ""
        merged["audioProfile"] = audio.get("audioProfile") or ""
        merged["audioChannels"] = audio.get("audioChannels")
        return merged, edition
    if video:
        return video, edition
    if audio:
        return audio, edition
    return None, edition


def _plex_ratings_from_meta(meta: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for rating in meta.get("Rating") or []:
        if not isinstance(rating, dict):
            continue
        img = str(rating.get("image") or "").lower()
        try:
            val = float(rating.get("value") or 0)
        except (TypeError, ValueError):
            continue
        if "imdb" in img:
            out["imdb"] = val
        elif "themoviedb" in img or "tmdb" in img:
            out["tmdb"] = val
        elif "rottentomatoes" in img:
            out["rottentomatoes"] = val
    try:
        if meta.get("rating") and "imdb" not in out:
            out["imdb"] = float(meta.get("rating"))
    except (TypeError, ValueError):
        pass
    return out


def fetch_plex_server_library_item(
    *,
    section_id: int,
    rating_key: str,
    entity_type: str,
    guid_keys: list[str] | None = None,
) -> "ServerLibraryItem | None":
    from services.media_servers.plex import _parse_plex_guid_ids
    from services.media_servers.real_art_adapter import NormalizedStreamInfo, ServerLibraryItem

    meta = _plex_metadata_json(rating_key)
    if not meta:
        return None
    hints = _parse_plex_guid_ids(meta.get("Guid"), top_guid=meta.get("guid"))
    provider: dict[str, int | str] = {}
    if hints.get("tmdb_id"):
        provider["tmdb"] = int(hints["tmdb_id"])
    if hints.get("tvdb_id"):
        provider["tvdb"] = int(hints["tvdb_id"])
    if hints.get("imdb_id"):
        provider["imdb"] = str(hints["imdb_id"])
    for gk in guid_keys or []:
        if ":" not in gk:
            continue
        prefix, raw = gk.split(":", 1)
        try:
            pid = int(raw)
        except ValueError:
            if prefix == "imdb":
                provider["imdb"] = raw
            continue
        if prefix == "tmdb":
            provider.setdefault("tmdb", pid)
        elif prefix == "tvdb":
            provider.setdefault("tvdb", pid)
    poster_locked = False
    for field in meta.get("Field") or []:
        if isinstance(field, dict) and str(field.get("name") or "").lower() == "thumb":
            poster_locked = bool(field.get("locked"))
    stream_dict, edition = _merge_stream_parts(meta)
    stream_info = None
    if stream_dict:
        stream_info = NormalizedStreamInfo(
            width=int(stream_dict.get("width") or 0),
            height=int(stream_dict.get("height") or 0),
            video_dynamic_range=str(stream_dict.get("videoDynamicRange") or ""),
            audio_codec=str(stream_dict.get("audioCodec") or ""),
            audio_profile=str(stream_dict.get("audioProfile") or ""),
            audio_channels=float(stream_dict.get("audioChannels") or 0),
            edition=edition,
        )
    et = str(entity_type or meta.get("type") or "movie").lower()
    if et in {"show", "series"}:
        et = "series"
    elif et == "season":
        et = "season"
    elif et == "episode":
        et = "episode"
    else:
        et = "movie"
    season_number = None
    episode_number = None
    if et == "episode":
        try:
            season_number = int(meta.get("parentIndex")) if meta.get("parentIndex") is not None else None
        except (TypeError, ValueError):
            season_number = None
        try:
            episode_number = int(meta.get("index")) if meta.get("index") is not None else None
        except (TypeError, ValueError):
            episode_number = None
    year = None
    try:
        year = int(meta.get("year")) if meta.get("year") else None
    except (TypeError, ValueError):
        year = None
    runtime = None
    try:
        dur_ms = int(meta.get("duration") or 0)
        if dur_ms > 0:
            runtime = max(1, int(dur_ms / 60000))
    except (TypeError, ValueError):
        runtime = None
    if et == "series":
        from services.media_info_tokens import media_info_aggregate_streams

        sample_streams = fetch_plex_show_stream_sample(str(rating_key))
        if sample_streams:
            agg = media_info_aggregate_streams(sample_streams)
            if stream_info is None:
                stream_info = NormalizedStreamInfo()
            stream_info.height = stream_info.height or (2160 if agg.get("Resolution") == "4K" else 1080)
            stream_info.video_dynamic_range = stream_info.video_dynamic_range or agg.get("HDR", "")
            stream_info.audio_codec = stream_info.audio_codec or agg.get("Audio", "")
    thumb = str(meta.get("thumb") or "")
    return ServerLibraryItem(
        server_type="plex",
        section_id=int(section_id),
        item_id=str(rating_key),
        entity_type=et,  # type: ignore[arg-type]
        title=str(meta.get("title") or ""),
        year=year,
        provider_ids=provider,
        thumb_token=thumb,
        poster_locked=poster_locked,
        poster_fetch_url=plex_fetch_url(thumb),
        certification=str(meta.get("contentRating") or ""),
        genres=[str(g.get("tag") or "") for g in (meta.get("Genre") or []) if isinstance(g, dict) and g.get("tag")],
        runtime_minutes=runtime,
        series_status=str(meta.get("status") or ""),
        premiere_date=str(meta.get("originallyAvailableAt") or meta.get("addedAt") or "")[:10],
        ratings=_plex_ratings_from_meta(meta),
        stream_info=stream_info,
        season_number=season_number,
        episode_number=episode_number,
    )


def fetch_plex_show_stream_sample(series_rating_key: str, *, limit: int = 40) -> list[dict[str, Any]]:
    """Sample episode leaves to estimate show-level tech badges."""
    plex_url, token = _plex_base_and_token()
    key = str(series_rating_key or "").strip()
    if not plex_url or not token or not key:
        return []
    try:
        url = f"{plex_url}/library/metadata/{key}/allLeaves"
        resp = requests.get(
            url,
            headers={"Accept": "application/json", "X-Plex-Token": token},
            params={"X-Plex-Container-Start": 0, "X-Plex-Container-Size": max(1, int(limit))},
            timeout=45,
        )
        resp.raise_for_status()
        leaves = (resp.json().get("MediaContainer") or {}).get("Metadata") or []
    except Exception as exc:
        logger.debug(f"Plex show stream sample failed key={key}: {exc}", extra={"emoji_type": "debug"})
        return []
    out: list[dict[str, Any]] = []
    for leaf in leaves:
        if not isinstance(leaf, dict):
            continue
        stream_dict, edition = _merge_stream_parts(leaf)
        if stream_dict:
            stream_dict["edition"] = edition
            out.append(stream_dict)
    return out


class PlexRealArtAdapter:
    """Plex implementation of RealArtServerAdapter."""

    def fetch_library_item(
        self,
        section_id: int,
        item_id: str,
        *,
        entity_type: str = "movie",
        guid_keys: list[str] | None = None,
    ) -> "ServerLibraryItem | None":
        return fetch_plex_server_library_item(
            section_id=section_id,
            rating_key=item_id,
            entity_type=entity_type,
            guid_keys=guid_keys,
        )

    def list_season_items(self, series_item_id: str) -> list["ServerLibraryItem"]:
        from services.media_servers.real_art_adapter import ServerLibraryItem

        rows: list[ServerLibraryItem] = []
        for splex in list_plex_season_items(series_item_id):
            rk = str(splex.get("rating_key") or "")
            if not rk:
                continue
            item = fetch_plex_server_library_item(
                section_id=0,
                rating_key=rk,
                entity_type="season",
            )
            if item:
                item.season_number = int(splex.get("season_number") or 0)
                rows.append(item)
        return rows

    def upload_poster_jpeg(self, item_id: str, jpeg_bytes: bytes) -> bool:
        return upload_plex_poster_jpeg(item_id, jpeg_bytes)

    def upload_episode_thumb_jpeg(self, item_id: str, jpeg_bytes: bytes) -> bool:
        return upload_plex_episode_thumb_jpeg(item_id, jpeg_bytes)

    def list_episode_items(self, series_item_id: str) -> list["ServerLibraryItem"]:
        from services.media_servers.real_art_adapter import ServerLibraryItem

        rows: list[ServerLibraryItem] = []
        for stub in list_plex_episode_items(series_item_id):
            rk = str(stub.get("rating_key") or "")
            if not rk:
                continue
            item = fetch_plex_server_library_item(
                section_id=0,
                rating_key=rk,
                entity_type="episode",
            )
            if item:
                item.season_number = int(stub.get("season_number") or 0)
                item.episode_number = int(stub.get("episode_number") or 0)
                rows.append(item)
        return rows

    def unlock_poster(self, item_id: str) -> bool:
        return unlock_plex_poster(item_id)

    def fetch_thumb_token(self, item_id: str) -> str | None:
        return fetch_plex_thumb_token(item_id)