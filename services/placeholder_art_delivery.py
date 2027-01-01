"""Phase 6: route composed placeholder posters to disk sidecars vs server API upload."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any, Literal

from core.config import settings
from core.logger import logger
from services.postgres.models import Movie, RealMediaArtState, Series

DeliveryMode = Literal["sidecar", "api"]

POSTER_META_KEY_MOVIE = "poster"
POSTER_META_KEY_SERIES = "series_poster"


@dataclass(frozen=True)
class PlaceholderDeliveryTarget:
    server_type: str
    section_id: str
    delivery: DeliveryMode
    enabled: bool


def delivery_mode_for_server(*, server_type: str, coming_soon: bool) -> DeliveryMode:
    """Plex Coming Soon uses folder sidecars only; everything else uses API upload."""
    st = str(server_type or "").strip().lower()
    if st == "plex" and bool(coming_soon):
        return "sidecar"
    return "api"


def _server_enabled(server_type: str) -> bool:
    st = str(server_type or "").strip().lower()
    if st == "plex":
        return bool(getattr(settings, "plex_enabled", False))
    if st == "jellyfin":
        return bool(getattr(settings, "jellyfin_enabled", False))
    if st == "emby":
        return bool(getattr(settings, "emby_enabled", False))
    return False


def placeholder_delivery_targets(
    abs_folder: str,
    *,
    coming_soon: bool,
) -> list[PlaceholderDeliveryTarget]:
    """Enabled players that cover this placeholder folder and how each receives art."""
    from services.library_destinations import placeholder_library_for_folder

    folder = os.path.abspath(str(abs_folder or "").strip())
    if not folder:
        return []
    out: list[PlaceholderDeliveryTarget] = []
    for st in ("plex", "jellyfin", "emby"):
        if not _server_enabled(st):
            continue
        lib_id = placeholder_library_for_folder(folder, st)
        if lib_id is None:
            continue
        sid = str(int(lib_id)) if st == "plex" and str(lib_id).isdigit() else str(lib_id)
        out.append(
            PlaceholderDeliveryTarget(
                server_type=st,
                section_id=sid,
                delivery=delivery_mode_for_server(server_type=st, coming_soon=coming_soon),
                enabled=True,
            )
        )
    return ordered_placeholder_delivery_targets(out)


def ordered_placeholder_delivery_targets(
    targets: list[PlaceholderDeliveryTarget],
) -> list[PlaceholderDeliveryTarget]:
    """Plex sidecar writes should complete before Emby/Jellyfin API uploads on shared folders."""
    sidecar = [t for t in targets if t.delivery == "sidecar"]
    api = [t for t in targets if t.delivery == "api"]
    api_sorted = sorted(
        api,
        key=lambda t: (0 if t.server_type == "jellyfin" else 1 if t.server_type == "emby" else 2, t.server_type),
    )
    return sidecar + api_sorted


def sidecar_refresh_needed(coming_soon: bool) -> bool:
    """True when Plex (or any sidecar-only target) needs item metadata refresh after disk write."""
    return bool(coming_soon)


def _fingerprint_from_sidecar(poster_path: str, *, meta_key: str, profile_key: str) -> tuple[str, str]:
    from services.placeholder_poster_art import _meta_path_for_output, _output_entry, _read_meta

    meta = _read_meta(_meta_path_for_output(poster_path))
    entry = _output_entry(meta, meta_key, legacy_source_url=str((meta or {}).get("source_url") or ""))
    source_url = str((entry or {}).get("source_url") or "").strip()
    layers = (entry or {}).get("layers") if isinstance(entry, dict) else None
    layout_hash = ""
    if isinstance(layers, dict):
        layout_hash = str(layers.get("layout_hash") or "").strip()
    payload = {
        "profile_key": str(profile_key or "").strip(),
        "layout_hash": layout_hash,
        "source_art_url": source_url,
        "meta_key": meta_key,
    }
    fp = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[
        :48
    ]
    return source_url, fp


def _lookup_state(session, *, server_type: str, section_id: str, item_id: str) -> RealMediaArtState | None:
    from services.real_art_server_ops import normalize_server_type

    st = normalize_server_type(server_type)
    sid = str(section_id)
    return (
        session.query(RealMediaArtState)
        .filter(
            RealMediaArtState.server_type == st,
            RealMediaArtState.section_id == sid,
            RealMediaArtState.server_item_id == str(item_id),
        )
        .first()
    )


def _upsert_placeholder_api_state(
    session,
    *,
    server_type: str,
    section_id: str,
    item_id: str,
    entity_type: str,
    entity_id: int,
    profile_key: str,
    recipe_id: int | None,
    source_art_url: str,
    desired_fingerprint: str,
    jpeg_sha: str,
    thumb_token: str | None,
) -> None:
    from services.poster_layouts import profile_layout_fingerprint
    from services.real_art_server_ops import normalize_server_type

    st = normalize_server_type(server_type)
    sid = str(section_id)
    row = _lookup_state(session, server_type=st, section_id=sid, item_id=item_id)
    if row is None:
        row = RealMediaArtState(
            server_type=st,
            section_id=sid,
            server_item_id=str(item_id),
            entity_type=str(entity_type),
            entity_id=int(entity_id),
            profile_key=str(profile_key),
            recipe_id=int(recipe_id) if recipe_id is not None else None,
        )
        session.add(row)
    row.entity_type = str(entity_type)
    row.entity_id = int(entity_id)
    row.profile_key = str(profile_key)
    if recipe_id is not None:
        row.recipe_id = int(recipe_id)
    row.layout_hash = profile_layout_fingerprint(str(profile_key))
    row.source_art_url = str(source_art_url or "")
    row.desired_fingerprint = str(desired_fingerprint or "")
    row.uploaded_jpeg_sha256 = str(jpeg_sha or "")
    row.uploaded_thumb_token = str(thumb_token or "") or None
    row.status = "applied"
    row.last_error = None
    from services.overlay_metadata_recheck import stamp_real_art_content_checked_on_apply

    stamp_real_art_content_checked_on_apply(session, row)


def resolve_placeholder_movie_item_id(
    movie: Movie,
    *,
    server_type: str,
    folder: str,
    placeholder: Any | None = None,
) -> str | None:
    from services.media_servers.player_metadata_refresh import (
        _find_emby_movie_item_id,
        _find_jellyfin_movie_item_id,
        _plex_coalesce_cached_rating_key,
    )
    from services.media_servers.plex_lookup import find_movie_by_id

    st = str(server_type or "").strip().lower()
    lib = _placeholder_library_parent_id(folder, st)
    preferred_plex: int | None = None
    if st == "plex" and lib is not None and str(lib).strip().isdigit():
        preferred_plex = int(str(lib).strip())
    if st == "plex":
        key = _plex_coalesce_cached_rating_key(movie)
        if key:
            return key
        try:
            plex_movie = find_movie_by_id(
                getattr(movie, "tmdbid", None),
                title=getattr(movie, "title", None),
                year=getattr(movie, "year", None),
                preferred_section_id=preferred_plex,
            )
            if plex_movie is not None:
                return str(getattr(plex_movie, "ratingKey", "") or "").strip() or None
        except Exception:
            pass
        return None
    if st == "jellyfin":
        return _find_jellyfin_movie_item_id(movie, parent_id=lib)
    if st == "emby":
        return _find_emby_movie_item_id(movie, placeholder=placeholder, parent_id=lib)
    return None


def resolve_placeholder_series_item_id(
    series: Series,
    *,
    server_type: str,
    folder: str,
    placeholder: Any | None = None,
) -> str | None:
    from services.media_servers.player_metadata_refresh import (
        _find_emby_series_item_id,
        _find_jellyfin_series_item_id,
        _plex_coalesce_cached_rating_key,
    )
    st = str(server_type or "").strip().lower()
    lib = _placeholder_library_parent_id(folder, st)
    if st == "plex":
        key = _plex_coalesce_cached_rating_key(series)
        if key:
            return key
        preferred_plex: int | None = None
        if lib is not None and str(lib).strip().isdigit():
            preferred_plex = int(str(lib).strip())
        try:
            from services.media_servers.plex_lookup import find_show_by_id

            plex_show = find_show_by_id(
                getattr(series, "tvdbid", None),
                title=getattr(series, "title", None),
                preferred_section_id=preferred_plex,
            )
            if plex_show is not None:
                return str(getattr(plex_show, "ratingKey", "") or "").strip() or None
        except Exception:
            pass
        return None
    if st == "jellyfin":
        return _find_jellyfin_series_item_id(series, parent_id=lib)
    if st == "emby":
        return _find_emby_series_item_id(series, parent_id=lib)
    return None


def _placeholder_library_parent_id(folder: str, server_type: str) -> str | None:
    from services.library_destinations import placeholder_library_for_folder

    lib = placeholder_library_for_folder(folder, server_type)
    return str(lib).strip() if lib is not None else None


def _upload_placeholder_poster_file(
    session,
    *,
    poster_path: str,
    meta_key: str,
    profile_key: str,
    recipe_id: int | None,
    entity_type: str,
    entity_id: int,
    target: PlaceholderDeliveryTarget,
    movie: Movie | None = None,
    series: Series | None = None,
    folder: str,
    placeholder: Any | None = None,
) -> str:
    if target.delivery != "api":
        return "skip_mode"
    if not os.path.isfile(poster_path):
        return "no_file"
    with open(poster_path, "rb") as fh:
        jpeg = fh.read()
    if not jpeg:
        return "empty_file"
    from services.real_art_compose import jpeg_sha256
    from services.real_art_server_ops import fetch_thumb_token, fetch_thumb_token_after_poster_change, upload_poster_jpeg

    digest = jpeg_sha256(jpeg)
    source_url, fp = _fingerprint_from_sidecar(poster_path, meta_key=meta_key, profile_key=profile_key)
    item_id = None
    if movie is not None:
        item_id = resolve_placeholder_movie_item_id(
            movie,
            server_type=target.server_type,
            folder=folder,
            placeholder=placeholder,
        )
    elif series is not None:
        item_id = resolve_placeholder_series_item_id(
            series,
            server_type=target.server_type,
            folder=folder,
            placeholder=placeholder,
        )
    if not item_id:
        return "no_item"
    state = _lookup_state(
        session,
        server_type=target.server_type,
        section_id=target.section_id,
        item_id=item_id,
    )
    if (
        state
        and str(state.desired_fingerprint or "") == fp
        and str(state.uploaded_jpeg_sha256 or "") == digest
    ):
        return "unchanged"
    prev_thumb = str(state.uploaded_thumb_token or "").strip() if state else ""
    if not prev_thumb:
        prev_thumb = fetch_thumb_token(target.server_type, item_id) or ""
    if not upload_poster_jpeg(target.server_type, item_id, jpeg):
        with session.no_autoflush:
            _upsert_placeholder_api_state(
                session,
                server_type=target.server_type,
                section_id=target.section_id,
                item_id=item_id,
                entity_type=entity_type,
                entity_id=entity_id,
                profile_key=profile_key,
                recipe_id=recipe_id,
                source_art_url=source_url,
                desired_fingerprint=fp,
                jpeg_sha="",
                thumb_token=None,
            )
        row = _lookup_state(
            session,
            server_type=target.server_type,
            section_id=target.section_id,
            item_id=item_id,
        )
        if row is not None:
            row.status = "failed"
            row.last_error = "upload_failed"
        return "upload_failed"
    thumb = fetch_thumb_token_after_poster_change(target.server_type, item_id, previous_token=prev_thumb) or prev_thumb
    _upsert_placeholder_api_state(
        session,
        server_type=target.server_type,
        section_id=target.section_id,
        item_id=item_id,
        entity_type=entity_type,
        entity_id=entity_id,
        profile_key=profile_key,
        recipe_id=recipe_id,
        source_art_url=source_url,
        desired_fingerprint=fp,
        jpeg_sha=digest,
        thumb_token=thumb,
    )
    return "applied"


def deliver_placeholder_movie_poster(
    session,
    *,
    movie: Movie,
    folder: str,
    coming_soon: bool,
    profile_key: str,
    recipe_id: int | None = None,
    placeholder: Any | None = None,
) -> dict[str, Any]:
    from services.placeholder_poster_art import POSTER_JPEG

    poster_path = os.path.join(os.path.abspath(folder), POSTER_JPEG)
    targets = placeholder_delivery_targets(folder, coming_soon=coming_soon)
    results: dict[str, str] = {}
    for target in targets:
        status = _upload_placeholder_poster_file(
            session,
            poster_path=poster_path,
            meta_key=POSTER_META_KEY_MOVIE,
            profile_key=profile_key,
            recipe_id=recipe_id,
            entity_type="placeholder_movie",
            entity_id=int(movie.id),
            target=target,
            movie=movie,
            series=None,
            folder=folder,
            placeholder=placeholder,
        )
        results[target.server_type] = status
    return {"ok": True, "servers": results}


def deliver_placeholder_series_poster(
    session,
    *,
    series: Series,
    series_folder: str,
    coming_soon: bool,
    profile_key: str,
    recipe_id: int | None = None,
    placeholder: Any | None = None,
) -> dict[str, Any]:
    from services.placeholder_poster_art import SERIES_FOLDER_JPEG

    folder = os.path.abspath(str(series_folder or "").strip())
    poster_path = os.path.join(folder, SERIES_FOLDER_JPEG)
    targets = placeholder_delivery_targets(folder, coming_soon=coming_soon)
    results: dict[str, str] = {}
    for target in targets:
        status = _upload_placeholder_poster_file(
            session,
            poster_path=poster_path,
            meta_key=POSTER_META_KEY_SERIES,
            profile_key=profile_key,
            recipe_id=recipe_id,
            entity_type="placeholder_series",
            entity_id=int(series.id),
            target=target,
            movie=None,
            series=series,
            folder=folder,
            placeholder=placeholder,
        )
        results[target.server_type] = status
    return {"ok": True, "servers": results}


def post_compose_delivery_for_movie(
    session,
    *,
    movie: Movie,
    folder: str,
    recipe_id: int | None = None,
    profile_key: str | None = None,
    placeholder: Any | None = None,
) -> dict[str, Any]:
    from services.placeholder_poster_art import _movie_or_episode_banner_state
    from services.poster_layouts import pick_profile_key

    _text, coming_soon, _cs = _movie_or_episode_banner_state(None, movie=movie)
    pk = profile_key or pick_profile_key("movie", coming_soon=bool(coming_soon))
    return deliver_placeholder_movie_poster(
        session,
        movie=movie,
        folder=folder,
        coming_soon=bool(coming_soon),
        profile_key=pk,
        recipe_id=recipe_id,
        placeholder=placeholder,
    )


def post_compose_delivery_for_series(
    session,
    *,
    series: Series,
    series_folder: str,
    recipe_id: int | None = None,
    profile_key: str | None = None,
    season: Any | None = None,
    placeholder: Any | None = None,
) -> dict[str, Any]:
    from services.placeholder_poster_art import _series_or_season_banner_state
    from services.poster_layouts import pick_profile_key

    _text, coming_soon, _label = _series_or_season_banner_state(None, series=series, season=season)
    folder = os.path.abspath(str(series_folder or "").strip())
    pk = profile_key or pick_profile_key("tv", coming_soon=bool(coming_soon))
    return deliver_placeholder_series_poster(
        session,
        series=series,
        series_folder=folder,
        coming_soon=bool(coming_soon),
        profile_key=pk,
        recipe_id=recipe_id,
        placeholder=placeholder,
    )


def strip_composited_sidecar_for_released(
    folder: str,
    *,
    media_kind: str,
) -> bool:
    """Remove composited Coming Soon sidecar files when a title becomes Released (Phase 6b).

    Only strips when the on-disk ``.poster-overlay.json`` actually indicates a Coming Soon
    sidecar (``coming_soon_banner`` true, a ``.coming_soon`` layout profile, or non-empty
    ``overlay_text``). Already-Released composited sidecars are left untouched so routine
    Overlay Sync bakes do not delete and rewrite unchanged files.
    """
    from services.placeholder_poster_art import (
        POSTER_JPEG,
        SERIES_FOLDER_JPEG,
        _meta_path_for_output,
        _poster_on_disk_is_composited,
        _read_meta,
    )

    abs_folder = os.path.abspath(str(folder or "").strip())
    if not abs_folder:
        return False
    fname = SERIES_FOLDER_JPEG if str(media_kind or "").strip().lower() in {"tv", "series"} else POSTER_JPEG
    poster_path = os.path.join(abs_folder, fname)
    if not os.path.isfile(poster_path) or not _poster_on_disk_is_composited(poster_path):
        return False
    meta_path = _meta_path_for_output(poster_path)
    meta = _read_meta(meta_path)
    if isinstance(meta, dict):
        is_coming_soon_sidecar = bool(meta.get("coming_soon_banner"))
        if not is_coming_soon_sidecar:
            outputs = meta.get("outputs")
            if isinstance(outputs, dict):
                for entry in outputs.values():
                    if not isinstance(entry, dict):
                        continue
                    if str(entry.get("overlay_text") or "").strip():
                        is_coming_soon_sidecar = True
                        break
                    layers = entry.get("layers")
                    if isinstance(layers, dict):
                        lp = str(layers.get("layout_profile") or "").strip().lower()
                        if lp.endswith(".coming_soon"):
                            is_coming_soon_sidecar = True
                            break
        if not is_coming_soon_sidecar:
            return False
    try:
        os.remove(poster_path)
    except OSError as exc:
        logger.debug(f"CS sidecar strip failed {poster_path!r}: {exc}", extra={"emoji_type": "debug"})
        return False
    try:
        if os.path.isfile(meta_path):
            os.remove(meta_path)
    except OSError:
        pass
    logger.debug(
        f"Stripped composited Coming Soon sidecar {poster_path!r} after release transition",
        extra={"emoji_type": "debug"},
    )
    return True