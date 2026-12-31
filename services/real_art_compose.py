"""Compose real-library overlay JPEGs (no on-disk sidecars)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from services.media_info_tokens import attach_real_media_tokens, media_info_from_stream_dict
from services.poster_overlay import COMPOSE_MODE, composite_poster_to_jpeg_bytes
from services.poster_layouts import (
    _attach_rating_tokens,
    _format_runtime_minutes,
    _genres_short,
    attach_format_badge_pack_token,
    ensure_layouts_persisted,
    get_layout_doc,
    get_profile,
    grid_size_for_profile,
    parse_profile_key,
    pick_profile_key,
    populate_season_episode_token_fields,
    profile_layout_fingerprint,
    resolve_label_tokens,
    series_status_label,
)
from services.poster_language import effective_poster_url, ensure_localized_poster_current


def compute_desired_fingerprint(
    *,
    profile_key: str,
    source_art_url: str,
    tokens: dict[str, str],
    profile_body: dict[str, Any] | None = None,
) -> str:
    pk = str(profile_key or "").strip()
    if profile_body is not None and isinstance(profile_body, dict):
        from services.poster_layouts import profile_layout_fingerprint_for_body

        layout_hash = profile_layout_fingerprint_for_body(pk, profile_body)
    else:
        layout_hash = profile_layout_fingerprint(pk)
    payload = {
        "profile_key": pk,
        "layout_hash": layout_hash,
        "source_art_url": str(source_art_url or "").strip(),
        "tokens": {k: str(tokens.get(k) or "") for k in sorted(tokens.keys()) if k not in {"FillRectangle", "Badge"}},
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:48]


def jpeg_sha256(data: bytes | None) -> str:
    if not data:
        return ""
    return hashlib.sha256(data).hexdigest()


def _arr_filepath_for_tokens(
    *,
    entity_type: str,
    movie: Any = None,
    episode: Any = None,
) -> str:
    kind = str(entity_type or "").strip().lower()
    if kind == "movie" and movie is not None:
        return str(getattr(movie, "radarr_filepath", "") or "").strip()
    if kind == "episode" and episode is not None:
        return str(getattr(episode, "sonarr_filepath", "") or "").strip()
    return ""


def _ratings_payload_for_server_item(
    *,
    server_item: Any | None,
    parent_show_item: Any | None,
    metadata_json: dict[str, Any] | None,
) -> dict[str, dict[str, float]]:
    """Build Arr-like ratings JSON for ``_attach_rating_tokens`` (JF/Emby/Plex server path)."""
    merged: dict[str, float] = {}
    for part in (parent_show_item, server_item):
        if part is None:
            continue
        for src, val in (getattr(part, "ratings", None) or {}).items():
            try:
                merged[str(src).lower()] = float(val)
            except (TypeError, ValueError):
                continue
    meta = dict(metadata_json or {})
    ext = meta.get("external_ratings")
    if isinstance(ext, dict):
        for src, val in ext.items():
            try:
                score = float(val)
            except (TypeError, ValueError):
                continue
            if score > 0:
                merged.setdefault(str(src).lower(), score)
    try:
        vote_avg = float(meta.get("vote_average") or 0)
    except (TypeError, ValueError):
        vote_avg = 0.0
    if vote_avg > 0:
        merged.setdefault("tmdb", vote_avg)
    return {src: {"value": score} for src, score in merged.items() if score}


def resolve_real_profile(*, entity_type: str) -> str:
    """Real Plex overlays always use the Released layout profile."""
    kind = str(entity_type or "movie").strip().lower()
    if kind in {"series", "show", "season"}:
        kind = "tv"
    if kind not in {"movie", "tv", "episode"}:
        kind = "tv"
    return pick_profile_key(kind, coming_soon=False, availability="real")


def _format_simple_rating(value: float) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    if v <= 10:
        return f"{v:.1f}"
    return f"{int(round(v))}"


def compose_real_poster_jpeg_for_server_item(
    *,
    entity_type: str,
    source_url: str,
    title: str,
    profile_key: str | None = None,
    server_item: Any = None,
    parent_show_item: Any = None,
    season_number: int | None = None,
    metadata_json: dict[str, Any] | None = None,
    render_jpeg: bool = True,
    arr_movie: Any = None,
    arr_series: Any = None,
    arr_season: Any = None,
    arr_episode: Any = None,
    episode_number: int | None = None,
    episodes_with_files: list[Any] | None = None,
    profile_override: dict[str, Any] | None = None,
) -> tuple[bytes | None, str, str, dict[str, str], str]:
    """Overlay current media-server poster (or archived snapshot) with library metadata."""
    ensure_layouts_persisted()
    kind = str(entity_type or "movie").strip().lower()
    if kind in {"series", "show"}:
        kind = "series"
    elif kind == "season":
        kind = "season"
    elif kind == "episode":
        kind = "episode"
    if profile_key:
        pk = str(profile_key).strip()
        _media, _avail, _variant = parse_profile_key(pk)
        if _avail == "real":
            pk = pick_profile_key(_media, coming_soon=False, availability="real")
    else:
        profile_et = "series" if kind == "season" else kind
        pk = resolve_real_profile(entity_type=profile_et)
    if kind == "movie":
        media_kind = "movie"
    elif kind == "episode":
        media_kind = "episode"
    else:
        media_kind = "tv"
    if profile_override and isinstance(profile_override, dict):
        profile = profile_override
    else:
        profile = get_profile(pk)
    labels = list(profile.get("labels") or [])
    cols, rows = grid_size_for_profile(pk)
    meta = dict(metadata_json or {})
    tokens = resolve_label_tokens(
        media_kind=media_kind,
        series=arr_series if kind == "episode" else None,
        season=arr_season if kind == "episode" else None,
        episode=arr_episode if kind == "episode" else None,
    )
    parent = parent_show_item if kind in {"season", "episode"} else None
    display_title = str(title or "").strip()
    if parent is not None and getattr(parent, "title", ""):
        display_title = str(parent.title)
    elif server_item is not None and kind not in {"season", "episode"}:
        display_title = str(getattr(server_item, "title", "") or display_title)
    elif not display_title and server_item is not None:
        display_title = str(getattr(server_item, "title", "") or "")
    tokens["Title"] = display_title
    if kind == "season":
        sn_raw = season_number if season_number is not None else getattr(server_item, "season_number", None)
        season_title = ""
        if server_item is not None:
            season_title = str(getattr(server_item, "title", "") or "").strip()
        populate_season_episode_token_fields(
            tokens,
            season=None,
            episode=None,
            series_title=display_title,
            season_number=int(sn_raw) if sn_raw is not None else None,
            season_name=season_title or None,
        )
    if kind == "episode":
        sn_raw = season_number if season_number is not None else getattr(server_item, "season_number", None)
        en_raw = episode_number if episode_number is not None else getattr(server_item, "episode_number", None)
        ep_title = ""
        if arr_episode is not None:
            ep_title = str(getattr(arr_episode, "title", "") or "").strip()
        elif server_item is not None:
            ep_title = str(getattr(server_item, "title", "") or "").strip()
        populate_season_episode_token_fields(
            tokens,
            season=arr_season,
            episode=arr_episode,
            series_title=display_title,
            season_number=int(sn_raw) if sn_raw is not None else None,
            season_name=None,
        )
        if ep_title and not str(tokens.get("Episode") or "").strip():
            tokens["Episode"] = ep_title
        if en_raw is not None and not str(tokens.get("EpisodeNumber") or "").strip():
            tokens["EpisodeNumber"] = str(int(en_raw))
    year_val = meta.get("year")
    if parent is not None and getattr(parent, "year", None):
        year_val = parent.year
    if server_item is not None and getattr(server_item, "year", None):
        year_val = server_item.year
    tokens["Year"] = str(year_val or "")
    cert = meta.get("certification") or ""
    if parent is not None and getattr(parent, "certification", ""):
        cert = parent.certification
    if server_item is not None and getattr(server_item, "certification", ""):
        cert = server_item.certification
    tokens["Certification"] = str(cert or "").strip()
    genres = meta.get("genres") or []
    if parent is not None and getattr(parent, "genres", None):
        genres = parent.genres
    if server_item is not None and getattr(server_item, "genres", None):
        genres = server_item.genres
    tokens["Genres"] = _genres_short(genres)
    runtime = meta.get("runtime_minutes")
    if parent is not None and getattr(parent, "runtime_minutes", None):
        runtime = parent.runtime_minutes
    if server_item is not None and getattr(server_item, "runtime_minutes", None):
        runtime = server_item.runtime_minutes
    tokens["Runtime"] = _format_runtime_minutes(runtime)
    if kind in {"series", "season"}:
        status_src = (
            (getattr(server_item, "series_status", None) if server_item is not None else None)
            or (getattr(parent, "series_status", None) if parent is not None else None)
            or meta.get("status")
        )
        tokens["SeriesStatus"] = series_status_label(status_src)
        premiere = (
            (getattr(server_item, "premiere_date", None) if server_item is not None else None)
            or (getattr(parent, "premiere_date", None) if parent is not None else None)
            or meta.get("premiere_date")
            or ""
        )
        tokens["SeriesPremiereDate"] = str(premiere)[:10] if premiere else ""
    stream_info = getattr(server_item, "stream_info", None) if server_item is not None else None
    if stream_info is None and parent is not None:
        stream_info = getattr(parent, "stream_info", None)
    if stream_info is not None:
        tokens.update(
            media_info_from_stream_dict(
                stream_info.as_media_info_dict(),
                edition=str(getattr(stream_info, "edition", "") or ""),
            )
        )
    ratings_payload = _ratings_payload_for_server_item(
        server_item=server_item,
        parent_show_item=parent,
        metadata_json=meta,
    )
    if ratings_payload:
        _attach_rating_tokens(tokens, ratings_payload)
    et_attach = kind if kind in {"movie", "series", "season", "episode"} else "series"
    tokens = attach_real_media_tokens(
        tokens,
        entity_type=et_attach,
        movie=arr_movie if kind == "movie" else None,
        series=arr_series if kind in {"series", "season", "episode"} else None,
        episode=arr_episode if kind == "episode" else None,
        episodes_with_files=episodes_with_files if kind in {"series", "season"} else None,
        filepath=_arr_filepath_for_tokens(
            entity_type=et_attach,
            movie=arr_movie if kind == "movie" else None,
            episode=arr_episode if kind == "episode" else None,
        ),
    )
    attach_format_badge_pack_token(tokens, get_layout_doc())
    tokens["PLACEHOLDER"] = ""
    src = str(source_url or "").strip()
    fp_body = profile if profile_override and isinstance(profile_override, dict) else None
    fingerprint = compute_desired_fingerprint(
        profile_key=pk,
        source_art_url=src,
        tokens=tokens,
        profile_body=fp_body,
    )
    jpeg: bytes | None = None
    if render_jpeg:
        jpeg = composite_poster_to_jpeg_bytes(
            src or None,
            COMPOSE_MODE,
            landscape=(kind == "episode"),
            layout_labels=labels,
            layout_tokens=tokens,
            layout_cols=cols,
            layout_rows=rows,
            grayscale=bool(profile.get("grayscale")),
        )
    return jpeg, pk, src, tokens, fingerprint


def compose_real_poster_jpeg(
    *,
    entity_type: str,
    movie: Any = None,
    series: Any = None,
    season: Any = None,
    episode: Any = None,
    episodes_with_files: list[Any] | None = None,
    coming_soon_label: str | None = None,
    profile_key: str | None = None,
    render_jpeg: bool = True,
) -> tuple[bytes | None, str, str, dict[str, str], str]:
    """Returns (jpeg_bytes, profile_key, source_url, tokens, desired_fingerprint)."""
    ensure_layouts_persisted()
    kind = str(entity_type or "movie").strip().lower()
    if profile_key:
        pk = str(profile_key).strip()
        _media, _avail, _variant = parse_profile_key(pk)
        if _avail == "real":
            pk = pick_profile_key(_media, coming_soon=False, availability="real")
    else:
        pk = resolve_real_profile(entity_type=kind)
    if movie is not None:
        ensure_localized_poster_current(movie)
        source_url = str(effective_poster_url(movie) or "").strip()
        media_kind = "movie"
    elif series is not None:
        ensure_localized_poster_current(series)
        source_url = str(effective_poster_url(series) or "").strip()
        media_kind = "tv"
    elif season is not None and series is not None:
        ensure_localized_poster_current(season)
        source_url = str(effective_poster_url(season) or effective_poster_url(series) or "").strip()
        media_kind = "tv"
    else:
        source_url = ""
        media_kind = "tv"

    profile = get_profile(pk)
    labels = list(profile.get("labels") or [])
    cols, rows = grid_size_for_profile(pk)
    tokens = resolve_label_tokens(
        media_kind=media_kind if kind != "season" else "tv",
        movie=movie,
        series=series,
        season=season,
        episode=episode,
        coming_soon_label=None,
    )
    et = kind if kind in {"movie", "series", "season", "episode"} else "series"
    tokens = attach_real_media_tokens(
        tokens,
        entity_type=et,
        movie=movie,
        series=series,
        episode=episode,
        episodes_with_files=episodes_with_files,
        filepath=_arr_filepath_for_tokens(entity_type=et, movie=movie, episode=episode),
    )
    attach_format_badge_pack_token(tokens, get_layout_doc())
    tokens["PLACEHOLDER"] = ""

    fingerprint = compute_desired_fingerprint(
        profile_key=pk,
        source_art_url=source_url,
        tokens=tokens,
    )
    jpeg: bytes | None = None
    if render_jpeg:
        jpeg = composite_poster_to_jpeg_bytes(
            source_url or None,
            COMPOSE_MODE,
            landscape=False,
            layout_labels=labels,
            layout_tokens=tokens,
            layout_cols=cols,
            layout_rows=rows,
            grayscale=bool(profile.get("grayscale")),
        )
    return jpeg, pk, source_url, tokens, fingerprint


def compose_clean_jpeg_from_url(source_url: str) -> tuple[bytes | None, str]:
    from pathlib import Path

    from services.poster_overlay import download_poster_bytes, load_image_from_bytes
    import io

    src = str(source_url or "").strip()
    data = None
    if src.startswith("file://"):
        try:
            data = Path(src[7:]).read_bytes()
        except OSError:
            data = None
    else:
        data = download_poster_bytes(src) if src else None
    if not data:
        return None, src
    img = load_image_from_bytes(data)
    if img is None:
        return None, src
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue(), src


def compose_clean_catalog_jpeg(
    *,
    movie: Any = None,
    series: Any = None,
    season: Any = None,
    source_url: str | None = None,
) -> tuple[bytes | None, str]:
    """Un-overlaid catalog poster for revert uploads."""
    if movie is not None:
        ensure_localized_poster_current(movie)
        source_url = str(effective_poster_url(movie) or "").strip()
    elif season is not None:
        ensure_localized_poster_current(season)
        parent = series
        source_url = str(effective_poster_url(season) or (effective_poster_url(parent) if parent else "") or "").strip()
    elif series is not None:
        ensure_localized_poster_current(series)
        source_url = str(effective_poster_url(series) or "").strip()
    elif source_url:
        source_url = str(source_url).strip()
    else:
        return None, ""
    return compose_clean_jpeg_from_url(source_url)