"""Shared Jellyfin/Emby helpers for real-library poster API overlays."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from services.media_servers.real_art_adapter import NormalizedStreamInfo, ServerLibraryItem

REAL_ART_ITEM_FIELDS = (
    "ProviderIds,ImageTags,LockedFields,MediaSources,OfficialRating,CommunityRating,"
    "CriticRating,Genres,RunTimeTicks,ProductionYear,Status,PremiereDate,Path,"
    "IndexNumber,ParentIndexNumber"
)


def thumb_token_from_item(item: dict[str, Any]) -> str:
    tags = item.get("ImageTags") or {}
    if isinstance(tags, dict):
        return str(tags.get("Primary") or "").strip()
    return ""


def poster_locked_from_item(item: dict[str, Any]) -> bool:
    locked = item.get("LockedFields") or []
    if not isinstance(locked, list):
        return False
    return any(str(x).lower() == "image" for x in locked)


def provider_keys_from_item(item: dict[str, Any]) -> list[str]:
    pids = item.get("ProviderIds") or {}
    if not isinstance(pids, dict):
        return []
    keys: list[str] = []
    tmdb = pids.get("Tmdb") or pids.get("TmdbId") or pids.get("MovieDb")
    if tmdb:
        try:
            keys.append(f"tmdb:{int(tmdb)}")
        except (TypeError, ValueError):
            pass
    tvdb = pids.get("Tvdb") or pids.get("TvdbId")
    if tvdb:
        try:
            keys.append(f"tvdb:{int(tvdb)}")
        except (TypeError, ValueError):
            pass
    imdb = str(pids.get("Imdb") or pids.get("ImdbId") or "").strip()
    if imdb:
        keys.append(f"imdb:{imdb}")
    return keys


def provider_ids_dict(item: dict[str, Any]) -> dict[str, int | str]:
    out: dict[str, int | str] = {}
    pids = item.get("ProviderIds") or {}
    if not isinstance(pids, dict):
        return out
    for src, key in (("Tmdb", "tmdb"), ("MovieDb", "tmdb"), ("Tvdb", "tvdb")):
        raw = pids.get(src)
        if raw and key not in out:
            try:
                out[key] = int(raw)
            except (TypeError, ValueError):
                pass
    imdb = str(pids.get("Imdb") or "").strip()
    if imdb:
        out["imdb"] = imdb
    return out


def build_provider_index(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map ``tmdb:123`` / ``tvdb:456`` to item stubs (same shape as Plex index values)."""
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("Id") or "").strip()
        if not item_id:
            continue
        thumb = thumb_token_from_item(item)
        stub = {
            "rating_key": item_id,
            "thumb": thumb,
            "title": str(item.get("Name") or ""),
            "path": str(item.get("Path") or ""),
        }
        for gk in provider_keys_from_item(item):
            out[gk] = stub
    return out


def unique_items_by_id(index: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for guid_key, meta in index.items():
        iid = str(meta.get("rating_key") or "").strip()
        if not iid:
            continue
        if iid not in by_id:
            by_id[iid] = {
                "rating_key": iid,
                "thumb": meta.get("thumb"),
                "title": meta.get("title"),
                "path": str(meta.get("path") or ""),
                "guid_keys": [str(guid_key)],
            }
        else:
            keys = list(by_id[iid].get("guid_keys") or [])
            keys.append(str(guid_key))
            by_id[iid]["guid_keys"] = keys
    return by_id


def _stream_dict_from_jf_emby_stream(stream: dict[str, Any]) -> dict[str, Any] | None:
    stype = str(stream.get("Type") or "").lower()
    if stype == "video":
        width = int(stream.get("Width") or 0)
        height = int(stream.get("Height") or 0)
        vrange = str(stream.get("VideoRange") or "").lower()
        vtype = str(stream.get("VideoRangeType") or stream.get("ExtendedVideoType") or "").lower()
        label = f"{vrange} {vtype} {stream.get('DisplayTitle') or ''}".lower()
        vdr = ""
        if "dolby vision" in label or "dovi" in label or "dolbyvision" in vtype:
            vdr = "DV HDR10" if "hdr" in label else "DV"
        elif "hdr10+" in label or "hdr10plus" in vtype:
            vdr = "HDR10+"
        elif "hdr10" in label or vtype == "hdr10":
            vdr = "HDR10"
        elif "hlg" in label:
            vdr = "HLG"
        elif "hdr" in label or vrange == "hdr":
            vdr = "HDR"
        return {
            "width": width,
            "height": height,
            "videoDynamicRange": vdr,
            "audioCodec": "",
            "audioProfile": "",
            "audioChannels": None,
        }
    if stype == "audio":
        return {
            "width": None,
            "height": None,
            "videoDynamicRange": "",
            "audioCodec": str(stream.get("Codec") or ""),
            "audioProfile": str(stream.get("Profile") or stream.get("Title") or ""),
            "audioChannels": stream.get("Channels"),
        }
    return None


def merge_media_streams(item: dict[str, Any]) -> tuple[NormalizedStreamInfo | None, str]:
    sources = item.get("MediaSources") or []
    video: dict[str, Any] | None = None
    audio: dict[str, Any] | None = None
    edition = ""
    for source in sources:
        if not isinstance(source, dict):
            continue
        for stream in source.get("MediaStreams") or []:
            if not isinstance(stream, dict):
                continue
            parsed = _stream_dict_from_jf_emby_stream(stream)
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
        stream_dict = merged
    elif video:
        stream_dict = video
    elif audio:
        stream_dict = audio
    else:
        return None, edition
    return (
        NormalizedStreamInfo(
            width=int(stream_dict.get("width") or 0),
            height=int(stream_dict.get("height") or 0),
            video_dynamic_range=str(stream_dict.get("videoDynamicRange") or ""),
            audio_codec=str(stream_dict.get("audioCodec") or ""),
            audio_profile=str(stream_dict.get("audioProfile") or ""),
            audio_channels=float(stream_dict.get("audioChannels") or 0),
            edition=edition,
        ),
        edition,
    )


def ratings_from_item(item: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    try:
        if item.get("CommunityRating") is not None:
            out["tmdb"] = float(item["CommunityRating"])
    except (TypeError, ValueError):
        pass
    try:
        if item.get("CriticRating") is not None:
            out["rottentomatoes"] = float(item["CriticRating"])
    except (TypeError, ValueError):
        pass
    return out


def entity_type_from_item(item: dict[str, Any]) -> str:
    itype = str(item.get("Type") or "").lower()
    if itype == "movie":
        return "movie"
    if itype == "season":
        return "season"
    if itype == "episode":
        return "episode"
    if itype in {"series", "tvshow"}:
        return "series"
    return "movie"


def server_library_item_from_json(
    *,
    server_type: str,
    section_id: str,
    item: dict[str, Any],
    entity_type: str | None = None,
    poster_url_builder: Callable[[str, str], str],
) -> ServerLibraryItem | None:
    item_id = str(item.get("Id") or "").strip()
    if not item_id:
        return None
    et = str(entity_type or entity_type_from_item(item)).lower()
    if et in {"show", "tvshow"}:
        et = "series"
    thumb = thumb_token_from_item(item)
    stream_info, _edition = merge_media_streams(item)
    year = None
    try:
        year = int(item.get("ProductionYear")) if item.get("ProductionYear") else None
    except (TypeError, ValueError):
        year = None
    runtime = None
    try:
        ticks = int(item.get("RunTimeTicks") or 0)
        if ticks > 0:
            runtime = max(1, int(ticks / 600000000))
    except (TypeError, ValueError):
        runtime = None
    genres_raw = item.get("Genres") or []
    genres = [str(g) for g in genres_raw if g] if isinstance(genres_raw, list) else []
    season_number = None
    episode_number = None
    try:
        if et == "season" and item.get("IndexNumber") is not None:
            season_number = int(item["IndexNumber"])
    except (TypeError, ValueError):
        season_number = None
    if et == "episode":
        try:
            if item.get("ParentIndexNumber") is not None:
                season_number = int(item["ParentIndexNumber"])
        except (TypeError, ValueError):
            season_number = None
        try:
            if item.get("IndexNumber") is not None:
                episode_number = int(item["IndexNumber"])
        except (TypeError, ValueError):
            episode_number = None
    return ServerLibraryItem(
        server_type=server_type,  # type: ignore[arg-type]
        section_id=str(section_id).strip(),
        item_id=item_id,
        entity_type=et,  # type: ignore[arg-type]
        title=str(item.get("Name") or ""),
        year=year,
        provider_ids=provider_ids_dict(item),
        thumb_token=thumb,
        poster_locked=poster_locked_from_item(item),
        poster_fetch_url=poster_url_builder(item_id, thumb) if thumb else "",
        certification=str(item.get("OfficialRating") or ""),
        genres=genres,
        runtime_minutes=runtime,
        series_status=str(item.get("Status") or ""),
        premiere_date=str(item.get("PremiereDate") or "")[:10],
        ratings=ratings_from_item(item),
        stream_info=stream_info,
        season_number=season_number,
        episode_number=episode_number,
    )


def server_library_items_from_api_rows(
    *,
    server_type: str,
    items: list[dict[str, Any]],
    entity_type: str,
    poster_url_builder: Callable[[str, str], str],
    section_id: str = "",
) -> list[ServerLibraryItem]:
    """Map Jellyfin/Emby search/list JSON rows to ServerLibraryItem without per-item GETs."""
    rows: list[ServerLibraryItem] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        parsed = server_library_item_from_json(
            server_type=server_type,
            section_id=section_id,
            item=item,
            entity_type=entity_type,
            poster_url_builder=poster_url_builder,
        )
        if parsed is not None:
            rows.append(parsed)
    return rows


def _pick_remote_primary_image(
    images: list[dict[str, Any]],
    *,
    catalog_poster_url: str | None = None,
) -> dict[str, Any] | None:
    catalog = str(catalog_poster_url or "").strip()
    if catalog:
        for img in images:
            if not isinstance(img, dict):
                continue
            url = str(img.get("Url") or "")
            if url and (url == catalog or catalog in url):
                return img
    portrait: list[dict[str, Any]] = []
    for img in images:
        if not isinstance(img, dict):
            continue
        try:
            w = int(img.get("Width") or 0)
            h = int(img.get("Height") or 0)
        except (TypeError, ValueError):
            w, h = 0, 0
        if w > 0 and h > 0 and w > h:
            continue
        portrait.append(img)
    pool = portrait or [i for i in images if isinstance(i, dict)]
    if not pool:
        return None

    def _rank(img: dict[str, Any]) -> tuple[int, int]:
        provider = str(img.get("ProviderName") or "").lower()
        score = 0
        if "movie" in provider or "tmdb" in provider or "themoviedb" in provider:
            score += 3
        if "tvdb" in provider:
            score += 1
        try:
            votes = int(img.get("VoteCount") or 0)
        except (TypeError, ValueError):
            votes = 0
        return score, votes

    return max(pool, key=_rank)


def restore_primary_from_remote_catalog(
    session: Any,
    *,
    build_url: Callable[[str], str],
    item_id: str,
    catalog_poster_url: str | None = None,
    upload_primary_jpeg: Callable[[bytes], bool] | None = None,
) -> bool:
    """Emergency revert: provider Primary via direct upload or RemoteImages/Download (no delete-first)."""
    from core.logger import logger
    from services.poster_overlay import download_poster_bytes

    iid = str(item_id or "").strip()
    if not iid:
        return False
    try:
        resp = session.get(
            build_url(f"Items/{iid}/RemoteImages"),
            params={"Type": "Primary", "Limit": 40},
            timeout=45,
        )
        if resp.status_code != 200:
            return False
        payload = resp.json() if resp.content else {}
        images = payload.get("Images") if isinstance(payload, dict) else None
        if not isinstance(images, list):
            return False
        picked = _pick_remote_primary_image(images, catalog_poster_url=catalog_poster_url)
        if not picked:
            return False
        img_url = str(picked.get("Url") or "").strip()
        if not img_url:
            return False
        provider = str(picked.get("ProviderName") or "").strip()
        if upload_primary_jpeg:
            data = download_poster_bytes(img_url)
            if data and upload_primary_jpeg(data):
                logger.info(
                    f"Restored provider Primary via upload item_id={iid} provider={provider[:40]}",
                    extra={"emoji_type": "refresh"},
                )
                return True
        dl = session.post(
            build_url(f"Items/{iid}/RemoteImages/Download"),
            params={
                "Type": "Primary",
                "ImageUrl": img_url,
                "ProviderName": provider,
            },
            timeout=90,
        )
        if dl.status_code not in (200, 204):
            logger.warning(
                f"Remote Primary download failed item_id={iid} status={dl.status_code}",
                extra={"emoji_type": "warning"},
            )
            return False
        logger.info(
            f"Restored provider Primary via RemoteImages item_id={iid} provider={provider[:40]}",
            extra={"emoji_type": "refresh"},
        )
        return True
    except Exception as exc:
        logger.debug(f"restore_primary_from_remote_catalog failed item_id={iid}: {exc}", extra={"emoji_type": "debug"})
        return False