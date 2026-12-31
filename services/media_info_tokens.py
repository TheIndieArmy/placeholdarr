"""Normalize Arr / file mediaInfo into layout tokens for real poster profiles."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from services.media_servers.real_art_adapter import NormalizedStreamInfo


def _dict_path(raw: Any, *keys: str) -> Any:
    cur = raw
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _first_media_info(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    mi = payload.get("mediaInfo")
    if isinstance(mi, dict):
        return mi
    mf = payload.get("movieFile") if isinstance(payload.get("movieFile"), dict) else None
    if mf and isinstance(mf.get("mediaInfo"), dict):
        return mf["mediaInfo"]
    ef = payload.get("episodeFile") if isinstance(payload.get("episodeFile"), dict) else None
    if ef and isinstance(ef.get("mediaInfo"), dict):
        return ef["mediaInfo"]
    return None


def _resolution_label(mi: dict[str, Any] | None) -> str:
    if not mi:
        return ""
    height = mi.get("height")
    try:
        h = int(height)
    except (TypeError, ValueError):
        h = 0
    if h >= 2160:
        return "4K"
    if h >= 1080:
        return "1080p"
    if h >= 720:
        return "720p"
    if h >= 480:
        return "480p"
    width = mi.get("width")
    try:
        w = int(width)
    except (TypeError, ValueError):
        w = 0
    if w >= 3840:
        return "4K"
    if w >= 1920:
        return "1080p"
    if w >= 1280:
        return "720p"
    return ""


def _hdr_label(mi: dict[str, Any] | None) -> str:
    if not mi:
        return ""
    raw = str(mi.get("videoDynamicRange") or mi.get("videoDynamicRangeType") or "").strip()
    low = raw.lower()
    if "dolby vision" in low or low == "dv":
        if "hdr" in low:
            return "DV HDR10"
        return "DV"
    if "hdr10+" in low or "hdr10plus" in low:
        return "HDR10+"
    if "hdr10" in low:
        return "HDR10"
    if "hlg" in low:
        return "HLG"
    if "hdr" in low:
        return "HDR"
    return ""


def _audio_label(mi: dict[str, Any] | None) -> str:
    if not mi:
        return ""
    codec = str(mi.get("audioCodec") or "").strip().lower()
    if not codec:
        return ""
    if "truehd" in codec and "atmos" in str(mi.get("audioProfile") or "").lower():
        return "Atmos"
    if "truehd" in codec:
        return "TrueHD"
    if "dts" in codec and "ma" in codec:
        return "DTS-HD MA"
    if "dts" in codec and "x" in codec:
        return "DTS:X"
    if "eac3" in codec or "e-ac3" in codec:
        if "atmos" in str(mi.get("audioProfile") or "").lower():
            return "Atmos"
        return "DD+"
    if "ac3" in codec:
        return "DD"
    if "aac" in codec:
        return "AAC"
    return codec.upper()[:12]


def _audio_channels_label(mi: dict[str, Any] | None) -> str:
    if not mi:
        return ""
    ch = mi.get("audioChannels")
    try:
        n = float(ch)
    except (TypeError, ValueError):
        return ""
    if n >= 7.9:
        return "7.1"
    if n >= 5.9:
        return "5.1"
    if n >= 1.9:
        return "2.0"
    return ""


def _quality_label(*, quality_name: str | None, mi: dict[str, Any] | None) -> str:
    text = str(quality_name or "").strip()
    if text:
        return text
    if not mi:
        return ""
    return str(mi.get("quality") or "").strip()


def _edition_label(payload: dict[str, Any] | None) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("edition", "movieEdition"):
        val = payload.get(key)
        if val:
            return str(val).strip()
    return ""


def media_info_from_movie(movie: Any) -> dict[str, str]:
    """Token map fragment for real movie overlays."""
    payload = getattr(movie, "radarr_payload_raw", None)
    mi = _first_media_info(payload if isinstance(payload, dict) else None)
    if mi is None and isinstance(payload, dict):
        mf = payload.get("movieFile")
        if isinstance(mf, dict):
            mi = mf.get("mediaInfo") if isinstance(mf.get("mediaInfo"), dict) else None
    quality = _quality_label(quality_name=getattr(movie, "radarr_quality", None), mi=mi)
    return {
        "Resolution": _resolution_label(mi),
        "HDR": _hdr_label(mi),
        "Audio": _audio_label(mi),
        "AudioChannels": _audio_channels_label(mi),
        "Quality": quality,
        "Edition": _edition_label(payload if isinstance(payload, dict) else None),
    }


def media_info_from_episode(episode: Any) -> dict[str, str]:
    payload = getattr(episode, "sonarr_episodefile_payload_raw", None)
    mi = _first_media_info(payload if isinstance(payload, dict) else None)
    quality = _quality_label(quality_name=getattr(episode, "sonarr_quality", None), mi=mi)
    return {
        "Resolution": _resolution_label(mi),
        "HDR": _hdr_label(mi),
        "Audio": _audio_label(mi),
        "AudioChannels": _audio_channels_label(mi),
        "Quality": quality,
        "Edition": "",
    }


def media_info_aggregate_for_series(series: Any, episodes_with_files: list[Any] | None = None) -> dict[str, str]:
    """Conservative rollup when only a series poster is overlaid."""
    eps = list(episodes_with_files or [])
    if not eps:
        return {
            "Resolution": "",
            "HDR": "",
            "Audio": "",
            "AudioChannels": "",
            "Quality": str(getattr(series, "sonarr_quality", "") or "").strip(),
            "Edition": "",
        }
    resolutions: list[str] = []
    hdrs: list[str] = []
    for ep in eps:
        frag = media_info_from_episode(ep)
        if frag.get("Resolution"):
            resolutions.append(frag["Resolution"])
        if frag.get("HDR"):
            hdrs.append(frag["HDR"])
    res = ""
    if resolutions:
        if all(r == "4K" for r in resolutions):
            res = "4K"
        elif any(r == "4K" for r in resolutions):
            res = "4K"
        else:
            res = resolutions[0]
    hdr = hdrs[0] if hdrs else ""
    return {
        "Resolution": res,
        "HDR": hdr,
        "Audio": "",
        "AudioChannels": "",
        "Quality": str(getattr(series, "sonarr_quality", "") or "").strip(),
        "Edition": "",
    }


def media_info_from_stream_dict(mi: dict[str, Any] | None, *, edition: str = "") -> dict[str, str]:
    return {
        "Resolution": _resolution_label(mi),
        "HDR": _hdr_label(mi),
        "Audio": _audio_label(mi),
        "AudioChannels": _audio_channels_label(mi),
        "Quality": "",
        "Edition": str(edition or "").strip(),
    }


def media_info_aggregate_streams(streams: list[Any]) -> dict[str, str]:
    """Roll up episode/file stream rows for show-level badges."""
    fragments: list[dict[str, str]] = []
    edition = ""
    for st in streams:
        if st is None:
            continue
        if hasattr(st, "as_media_info_dict"):
            mi = st.as_media_info_dict()
            edition = edition or str(getattr(st, "edition", "") or "")
        elif isinstance(st, dict):
            mi = st
        else:
            continue
        fragments.append(media_info_from_stream_dict(mi, edition=edition))
    resolutions: list[str] = []
    hdrs: list[str] = []
    for frag in fragments:
        if frag.get("Resolution"):
            resolutions.append(frag["Resolution"])
        if frag.get("HDR"):
            hdrs.append(frag["HDR"])
    res = ""
    if resolutions:
        if any(r == "4K" for r in resolutions):
            res = "4K"
        else:
            res = resolutions[0]
    hdr = hdrs[0] if hdrs else ""
    audio = fragments[0].get("Audio", "") if fragments else ""
    ch = fragments[0].get("AudioChannels", "") if fragments else ""
    return {
        "Resolution": res,
        "HDR": hdr,
        "Audio": audio,
        "AudioChannels": ch,
        "Quality": "",
        "Edition": edition,
    }


def attach_real_media_tokens(
    tokens: dict[str, str],
    *,
    entity_type: str,
    movie: Any = None,
    series: Any = None,
    episode: Any = None,
    episodes_with_files: list[Any] | None = None,
    filepath: str = "",
) -> dict[str, str]:
    from services.format_badge_keys import attach_format_badge_token_fields, resolve_format_keys

    out = dict(tokens)
    kind = str(entity_type or "").strip().lower()
    mi: dict[str, Any] | None = None
    edition = ""
    if kind == "movie" and movie is not None:
        out.update(media_info_from_movie(movie))
        payload = getattr(movie, "radarr_payload_raw", None)
        mi = _first_media_info(payload if isinstance(payload, dict) else None)
        edition = _edition_label(payload if isinstance(payload, dict) else None)
    elif kind == "series" and series is not None:
        out.update(media_info_aggregate_for_series(series, episodes_with_files))
        if episodes_with_files:
            ep0 = episodes_with_files[0]
            payload = getattr(ep0, "sonarr_episodefile_payload_raw", None)
            mi = _first_media_info(payload if isinstance(payload, dict) else None)
    elif kind == "episode" and episode is not None:
        out.update(media_info_from_episode(episode))
        payload = getattr(episode, "sonarr_episodefile_payload_raw", None)
        mi = _first_media_info(payload if isinstance(payload, dict) else None)
    for key in ("Resolution", "HDR", "Audio", "AudioChannels", "Quality", "Edition"):
        out.setdefault(key, "")
    path = str(filepath or out.get("FilePath") or "").strip()
    if not path:
        if kind == "movie" and movie is not None:
            path = str(getattr(movie, "radarr_filepath", "") or "").strip()
        elif kind == "episode" and episode is not None:
            path = str(getattr(episode, "sonarr_filepath", "") or "").strip()
    keys = resolve_format_keys(mi, edition=edition, filepath=path)
    out = attach_format_badge_token_fields(out, keys)
    return out