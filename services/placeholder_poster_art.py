"""Write placeholder poster/thumb JPEGs beside media files (decoupled from NFO)."""

from __future__ import annotations

import glob
import json
import os
import shutil
from dataclasses import dataclass, field
from typing import Any

from core.logger import logger
from services.poster_overlay import (
    COMPOSE_MODE,
    OVERLAY_META_FILENAME,
    branded_fallback_source_url,
    coming_soon_banner_enabled,
    composite_poster_from_url,
    local_file_source_url,
    logo_asset_stamp,
    normalize_poster_url,
    overlay_layer_fingerprint,
    poster_banner_position,
    poster_overlay_enabled,
    poster_overlay_mode,
    poster_placeholder_banner_enabled,
    save_jpeg,
    save_raw_poster_from_url,
    series_new_ep_banner_enabled,
)

POSTER_JPEG = "poster.jpg"
"""Raw catalog art for dashboard library grids — no overlay; Plex/Jellyfin keep using ``poster.jpg``."""
POSTER_GRID_JPEG = "poster-grid.jpg"
SERIES_FOLDER_JPEG = "folder.jpg"
SEASON_POSTER_GLOB = "season*-poster.jpg"

_GRID_META_KEYS = frozenset({"poster", "series_poster"})


@dataclass
class LocalArtPaths:
    poster: str | None = None
    thumb: str | None = None

    def as_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self.poster:
            out["poster"] = self.poster
        if self.thumb:
            out["thumb"] = self.thumb
        return out


def _empty_art_counts() -> dict[str, int]:
    return {"movie": 0, "series": 0, "season": 0, "episode": 0}


@dataclass
class ArtResult:
    local_art: LocalArtPaths = field(default_factory=LocalArtPaths)
    wrote_any: bool = False
    art_counts: dict[str, int] = field(default_factory=_empty_art_counts)

    def merge_counts(self, other: "ArtResult") -> None:
        for key in ("movie", "series", "season", "episode"):
            self.art_counts[key] = int(self.art_counts.get(key, 0)) + int(other.art_counts.get(key, 0))
        if other.wrote_any:
            self.wrote_any = True


def _meta_path_for_output(output_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(output_path)), OVERLAY_META_FILENAME)


def _read_meta(meta_path: str, *, art_ctx=None) -> dict | None:
    abs_mp = os.path.abspath(meta_path)
    if art_ctx is not None:
        cached = art_ctx.cached_meta_by_path.get(abs_mp)
        if isinstance(cached, dict):
            art_ctx.meta_cache_hits += 1
            return cached
        art_ctx.disk_meta_reads += 1
    if not os.path.isfile(abs_mp):
        return None
    try:
        with open(abs_mp, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            if art_ctx is not None:
                art_ctx.cached_meta_by_path[abs_mp] = data
                art_ctx.disk_meta_backfills[abs_mp] = data
            return data
        return None
    except Exception:
        return None


def _publish_series_folder_poster(poster_path: str) -> None:
    """Plex/Jellyfin often prefer folder.jpg for TV show posters in the series root."""
    folder = os.path.dirname(os.path.abspath(poster_path))
    dest = os.path.join(folder, SERIES_FOLDER_JPEG)
    if os.path.abspath(dest) == os.path.abspath(poster_path):
        return
    try:
        shutil.copy2(poster_path, dest)
        _apply_art_file_permissions(poster_path, dest)
    except OSError:
        pass


def _apply_art_file_permissions(anchor_path: str, *artifact_paths: str) -> None:
    """Match placeholder media/NFO open permissions on art files."""
    from services.placeholders import _apply_dir_chain_permissions, _ensure_open_permissions

    if anchor_path:
        _apply_dir_chain_permissions(anchor_path)
    for path in artifact_paths:
        if path and os.path.exists(path):
            _ensure_open_permissions(path)


def _normalize_art_url(url: str | None) -> str:
    return str(url or "").strip()


def _layers_stamp_from_settings(
    *,
    grayscale: bool | None = None,
    profile_key: str | None = None,
    art_ctx=None,
) -> dict[str, Any]:
    """Layer + logo fingerprint stored on each output entry when that JPEG is written.

    ``grayscale`` is the per-profile flag when baking layout art; omit to fall back
    to the legacy global PLACEHOLDER_POSTER_GRAYSCALE setting.
    ``profile_key`` scopes ``layout_hash`` to that profile only.
    """
    if art_ctx is None:
        from services.art_determine_context import get_bake_art_ctx

        art_ctx = get_bake_art_ctx()
    if art_ctx is not None:
        return art_ctx.layers_stamp(grayscale=grayscale, profile_key=profile_key)
    effective_key = str(profile_key or "").strip()
    recipe_body: dict[str, Any] | None = None
    try:
        from services.placeholder_overlay_recipe import active_overlay_recipe_id

        rid = active_overlay_recipe_id()
        if rid is not None:
            from services.overlay_recipes import get_recipe, profile_body_for_recipe, recipe_profile_key

            recipe = get_recipe(int(rid))
            if recipe is not None:
                effective_key = recipe_profile_key(recipe)
                body = profile_body_for_recipe(recipe)
                recipe_body = dict(body) if isinstance(body, dict) else {"labels": [], "grayscale": False}
    except Exception:
        recipe_body = None
    if recipe_body is not None and effective_key:
        from services.poster_layouts import profile_layout_fingerprint_for_body

        layout_hash = profile_layout_fingerprint_for_body(effective_key, recipe_body)
        layers = overlay_layer_fingerprint(profile_key=effective_key)
        stamp_grayscale = bool(recipe_body.get("grayscale")) if grayscale is None else bool(grayscale)
    else:
        layers = overlay_layer_fingerprint(profile_key=effective_key or profile_key)
        layout_hash = str(layers.get("layout_hash") or "")
        stamp_grayscale = bool(layers.get("grayscale")) if grayscale is None else bool(grayscale)
    return {
        "grayscale": stamp_grayscale,
        "badge": bool(layers.get("badge")),
        "badge_position": str(layers.get("badge_position") or "bottom_right"),
        "placeholder_banner": bool(layers.get("placeholder_banner")),
        "banner_position": str(layers.get("banner_position") or poster_banner_position()),
        "logo_stamp": logo_asset_stamp(),
        "layout_hash": layout_hash,
        "layout_locale": str(layers.get("layout_locale") or "en"),
        "layout_profile": effective_key,
    }


def _normalize_layers_stamp(raw: Any) -> dict[str, Any] | None:
    """Return a normalized per-output layers stamp, or None when missing/legacy."""
    if not isinstance(raw, dict):
        return None
    # Require at least one layer key so empty dicts do not count as stamped.
    if not any(
        k in raw
        for k in (
            "grayscale",
            "badge",
            "badge_position",
            "placeholder_banner",
            "banner_position",
            "logo_stamp",
            "layout_hash",
            "layout_locale",
            "layout_profile",
        )
    ):
        return None
    badge_pos = str(raw.get("badge_position") or "bottom_right").strip().lower().replace("-", "_")
    banner_pos = str(raw.get("banner_position") or "top").strip().lower() or "top"
    return {
        "grayscale": bool(raw.get("grayscale")),
        "badge": bool(raw.get("badge")),
        "badge_position": badge_pos or "bottom_right",
        "placeholder_banner": bool(raw.get("placeholder_banner")),
        "banner_position": banner_pos,
        "logo_stamp": str(raw.get("logo_stamp") or ""),
        "layout_hash": str(raw.get("layout_hash") or ""),
        "layout_locale": str(raw.get("layout_locale") or "en").strip().lower() or "en",
        "layout_profile": str(raw.get("layout_profile") or "").strip(),
    }


def _layout_studio_owns_overlay() -> bool:
    """True when Layout Studio profiles are the art source of truth.

    After migrate / when profiles have labels, legacy global PLACEHOLDER banner
    toggles must not alone invalidate sidecars.
    """
    try:
        from services.poster_layouts import layout_art_library_synced, layouts_have_any_labels

        return bool(layout_art_library_synced() or layouts_have_any_labels())
    except Exception:
        return False


def _layers_stamps_equivalent(stored: dict[str, Any], want: dict[str, Any]) -> bool:
    """Compare layer stamps; ignore legacy placeholder_banner when studio owns overlay."""
    left = dict(stored)
    right = dict(want)
    if _layout_studio_owns_overlay():
        left.pop("placeholder_banner", None)
        right.pop("placeholder_banner", None)
    return left == right


def _overlay_text_mismatch(stored_text: str, desired_text: str | None, *, mode: str) -> bool:
    """True when overlay_text drift should force regenerate."""
    desired = str(desired_text or "").strip()
    stored = str(stored_text or "").strip()
    if str(mode or "").strip().lower() == "top_banner" and not stored:
        from services.poster_overlay_text import OVERLAY_BANNER_PLACEHOLDER

        stored = OVERLAY_BANNER_PLACEHOLDER
    if stored == desired:
        return False
    if _layout_studio_owns_overlay():
        # Layout chips own static PLACEHOLDER glyphs; ignore legacy toggle text drift.
        if {stored, desired} <= {"", "PLACEHOLDER"}:
            return False
    return True


def _normalize_outputs_map(raw: Any) -> dict[str, dict[str, Any]]:
    """Per-artifact entries: meta_key -> {file, source_url, source_kind?, overlay_text?, layers?}.

    Supports legacy string values. ``layers`` is the stamp for that JPEG only so writing
    one sibling cannot mark others current via shared folder-level flags.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(value, dict):
            file_name = str(value.get("file") or "").strip()
            src = _normalize_art_url(value.get("source_url"))
            if file_name and src:
                entry: dict[str, Any] = {"file": file_name, "source_url": src}
                kind = str(value.get("source_kind") or "").strip()
                if kind:
                    entry["source_kind"] = kind
                overlay_text = str(value.get("overlay_text") or "").strip()
                if overlay_text:
                    entry["overlay_text"] = overlay_text
                preferred = _normalize_art_url(value.get("preferred_source_url"))
                if preferred:
                    entry["preferred_source_url"] = preferred
                layers = _normalize_layers_stamp(value.get("layers"))
                if layers is not None:
                    entry["layers"] = layers
                tokens_hash = str(value.get("tokens_hash") or "").strip()
                if tokens_hash:
                    entry["tokens_hash"] = tokens_hash
                checked_at = str(value.get("checked_at") or "").strip()
                if checked_at:
                    entry["checked_at"] = checked_at
                out[str(key)] = entry
        elif isinstance(value, str) and value.strip():
            out[str(key)] = {"file": value.strip(), "source_url": ""}
    return out


def _effective_overlay_text(mode: str, overlay_text: str | None) -> str:
    """Canonical overlay_text for meta comparison.

    Legacy ``top_banner`` always stores text (Coming Soon label or PLACEHOLDER).
    Compose / other modes store text only when a bar is drawn; empty means style only.
    """
    want = str(mode or "").strip().lower()
    text = str(overlay_text or "").strip()
    if want == "top_banner":
        from services.poster_overlay_text import OVERLAY_BANNER_PLACEHOLDER

        return text or OVERLAY_BANNER_PLACEHOLDER
    return text


def _movie_or_episode_overlay_text(mode: str | None = None, *, movie: Any = None, episode: Any = None) -> str | None:
    """Resolve draw text for movie posters / episode thumbs from banner settings."""
    text, _coming, _cs = _movie_or_episode_banner_state(mode, movie=movie, episode=episode)
    return text


def _movie_or_episode_banner_state(
    mode: str | None = None,
    *,
    movie: Any = None,
    episode: Any = None,
    art_ctx=None,
) -> tuple[str | None, bool, str | None]:
    """Return (legacy overlay_text, coming_soon_variant, coming_soon_label).

    Profile selection uses the resolved Coming Soon / Airing label whenever the
    title is unreleased, so ``*.coming_soon`` layouts apply even after the old
    banner toggle is retired from the UI.
    """
    from services.poster_overlay_text import (
        lookup_active_placeholder_display_status,
        resolve_draw_overlay_text,
        resolve_episode_coming_soon_label,
        resolve_movie_coming_soon_label,
    )

    if not poster_overlay_enabled() and str(mode or "").strip().lower() in {"", "off", COMPOSE_MODE}:
        return (None, False, None)
    cs_label: str | None = None
    if movie is not None:
        movie_id = getattr(movie, "id", None)
        status = (
            lookup_active_placeholder_display_status(
                movie_id=int(movie_id),
                art_ctx=art_ctx,
            )
            if movie_id is not None
            else None
        )
        cs_label = resolve_movie_coming_soon_label(movie, display_status=status)
    elif episode is not None:
        episode_id = getattr(episode, "id", None)
        status = (
            lookup_active_placeholder_display_status(
                episode_id=int(episode_id),
                art_ctx=art_ctx,
            )
            if episode_id is not None
            else None
        )
        cs_label = resolve_episode_coming_soon_label(episode, display_status=status)
    coming_soon = bool(cs_label)
    # Legacy overlay_text still respects the old banner toggles for meta parity
    # until those settings are fully removed from compose.
    text = resolve_draw_overlay_text(
        mode=mode,
        coming_soon_banner_enabled=coming_soon_banner_enabled() or coming_soon,
        coming_soon_label=cs_label,
        placeholder_banner_enabled=poster_placeholder_banner_enabled(),
    )
    # Prefer storing the date label when on the coming-soon profile so date
    # changes still invalidate sidecar meta after layouts replace banner toggles.
    if coming_soon and cs_label:
        text = cs_label
    return (text, coming_soon, cs_label)


def _series_or_season_overlay_text(
    mode: str | None = None,
    *,
    series: Any,
    season: Any | None = None,
) -> str | None:
    """Resolve draw text for series/season posters (New Ep. via Coming Soon setting)."""
    text, _coming, _cs = _series_or_season_banner_state(mode, series=series, season=season)
    return text


def _series_or_season_banner_state(
    mode: str | None = None,
    *,
    series: Any,
    season: Any | None = None,
    art_ctx=None,
) -> tuple[str | None, bool, str | None]:
    """Return (legacy overlay_text, coming_soon_variant, new_ep_label).

    New Ep. resolution always runs for profile pick (``tv.placeholder.coming_soon``).
    """
    from services.poster_overlay_text import resolve_draw_overlay_text, resolve_series_new_ep_label

    if not poster_overlay_enabled() and str(mode or "").strip().lower() in {"", "off", COMPOSE_MODE}:
        return (None, False, None)
    label = resolve_series_new_ep_label(series, season=season, art_ctx=art_ctx)
    coming_soon = bool(label)
    text = resolve_draw_overlay_text(
        mode=mode,
        coming_soon_banner_enabled=series_new_ep_banner_enabled() or coming_soon,
        coming_soon_label=label,
        placeholder_banner_enabled=poster_placeholder_banner_enabled(),
    )
    if coming_soon and label:
        text = label
    return (text, coming_soon, label)


def _layout_compose_kwargs(
    media_kind: str,
    *,
    coming_soon: bool,
    coming_soon_label: str | None,
    movie: Any = None,
    series: Any = None,
    season: Any = None,
    episode: Any = None,
    art_ctx=None,
) -> dict[str, Any]:
    """Build apply_overlay layout kwargs for the active profile."""
    from services.poster_layouts import (
        attach_format_badge_pack_token,
        ensure_layouts_persisted,
        get_layout_doc,
        get_profile,
        grid_size_for_profile,
        pick_profile_key,
        resolve_label_tokens,
    )

    profile_key = pick_profile_key(media_kind, coming_soon=coming_soon)
    profile: dict[str, Any]
    recipe_id = getattr(art_ctx, "overlay_recipe_id", None) if art_ctx is not None else None
    if recipe_id is None:
        from services.placeholder_overlay_recipe import active_overlay_recipe_id

        recipe_id = active_overlay_recipe_id()
    if (
        art_ctx is not None
        and getattr(art_ctx, "overlay_profile_body", None) is not None
        and (recipe_id is None or getattr(art_ctx, "overlay_recipe_id", None) == recipe_id)
    ):
        profile_key = str(getattr(art_ctx, "overlay_profile_key", None) or profile_key)
        profile = dict(art_ctx.overlay_profile_body or {"labels": [], "grayscale": False})
    elif recipe_id is not None:
        from services.overlay_recipes import get_recipe, profile_body_for_recipe, recipe_profile_key

        recipe = get_recipe(int(recipe_id))
        if recipe is not None:
            profile_key = recipe_profile_key(recipe)
            profile = profile_body_for_recipe(recipe)
        else:
            ensure_layouts_persisted(art_ctx=art_ctx)
            profile = get_profile(profile_key)
    else:
        ensure_layouts_persisted(art_ctx=art_ctx)
        profile = get_profile(profile_key)
    labels = list(profile.get("labels") or [])
    cols, rows = grid_size_for_profile(profile_key)
    tokens = resolve_label_tokens(
        media_kind=media_kind,
        movie=movie,
        series=series,
        season=season,
        episode=episode,
        coming_soon_label=coming_soon_label,
        art_ctx=art_ctx,
    )
    attach_format_badge_pack_token(tokens, get_layout_doc())
    return {
        "layout_labels": labels,
        "layout_tokens": tokens,
        "layout_cols": cols,
        "layout_rows": rows,
        "profile_key": profile_key,
        "grayscale": bool(profile.get("grayscale")),
    }


def _append_unique_candidate(
    candidates: list[tuple[str, str]],
    url: str | None,
    kind: str,
) -> None:
    text = _normalize_art_url(url)
    if not text:
        return
    if any(existing == text for existing, _kind in candidates):
        return
    candidates.append((text, kind))


def _season_poster_candidates(
    season: Any,
    series: Any,
    *,
    output_path: str,
    series_folder: str,
    art_ctx=None,
) -> list[tuple[str, str]]:
    """Season poster sources: primary → fanart → local → branded (#226)."""
    from services.poster_primary_source import append_primary_poster_candidates

    candidates: list[tuple[str, str]] = []
    append_primary_poster_candidates(
        candidates, season=season, series=series, allow_network=(art_ctx is None)
    )
    _append_unique_candidate(candidates, getattr(series, "remote_fanart", None), "fanart")
    folder = os.path.abspath(series_folder)
    _append_unique_candidate(
        candidates,
        local_file_source_url(os.path.join(folder, POSTER_GRID_JPEG))
        if _is_valid_art_file(os.path.join(folder, POSTER_GRID_JPEG))
        else None,
        "local_grid",
    )
    _append_unique_candidate(
        candidates,
        local_file_source_url(os.path.join(folder, POSTER_JPEG))
        if _is_valid_art_file(os.path.join(folder, POSTER_JPEG))
        else None,
        "local_series",
    )
    if _is_valid_art_file(output_path):
        _append_unique_candidate(candidates, local_file_source_url(output_path), "local_existing")
    candidates.append((branded_fallback_source_url(landscape=False), "branded_fallback"))
    return candidates


def _season_poster_source(season: Any, series: Any) -> tuple[str, str]:
    from services.poster_primary_source import iter_catalog_primary_poster_urls

    for url, kind in iter_catalog_primary_poster_urls(season=season, series=series):
        norm = _normalize_art_url(url)
        if norm:
            return norm, str(kind or "primary")
    return "", "none"


def _series_poster_candidates(
    series: Any,
    *,
    output_path: str,
    series_folder: str,
    art_ctx=None,
) -> list[tuple[str, str]]:
    """Series poster sources: primary → fanart → local → branded (#226)."""
    from services.poster_primary_source import append_primary_poster_candidates

    candidates: list[tuple[str, str]] = []
    append_primary_poster_candidates(
        candidates, series=series, allow_network=(art_ctx is None)
    )
    _append_unique_candidate(candidates, getattr(series, "remote_fanart", None), "fanart")
    folder = os.path.abspath(series_folder)
    _append_unique_candidate(
        candidates,
        local_file_source_url(os.path.join(folder, POSTER_GRID_JPEG))
        if _is_valid_art_file(os.path.join(folder, POSTER_GRID_JPEG))
        else None,
        "local_grid",
    )
    if _is_valid_art_file(output_path):
        _append_unique_candidate(candidates, local_file_source_url(output_path), "local_existing")
    candidates.append((branded_fallback_source_url(landscape=False), "branded_fallback"))
    return candidates


_EQUIV_PRIMARY_KINDS = frozenset({"arr", "tmdb", "player"})


def _movie_poster_candidates(
    movie: Any,
    *,
    output_path: str,
    art_ctx=None,
) -> list[tuple[str, str]]:
    """Movie poster sources: primary → fanart → local → branded (#226)."""
    from services.poster_primary_source import append_primary_poster_candidates

    candidates: list[tuple[str, str]] = []
    append_primary_poster_candidates(
        candidates, movie=movie, allow_network=(art_ctx is None)
    )
    _append_unique_candidate(candidates, getattr(movie, "remote_fanart", None), "fanart")
    if _is_valid_art_file(output_path, art_ctx=art_ctx):
        _append_unique_candidate(candidates, local_file_source_url(output_path), "local_existing")
    candidates.append((branded_fallback_source_url(landscape=False), "branded_fallback"))
    return candidates


def _episode_thumb_candidates(
    episode: Any,
    series: Any,
    *,
    season: Any | None = None,
    art_ctx=None,
) -> list[tuple[str, str]]:
    """Episode thumb sources: primary (arr/player/tmdb) → fanart → branded (#226)."""
    from services.poster_primary_source import append_primary_poster_candidates

    candidates: list[tuple[str, str]] = []
    append_primary_poster_candidates(
        candidates,
        episode=episode,
        season=season,
        series=series,
        allow_network=(art_ctx is None),
    )
    fanart_url = _normalize_art_url(getattr(series, "remote_fanart", None))
    if fanart_url:
        candidates.append((fanart_url, "fanart"))
    candidates.append((branded_fallback_source_url(landscape=True), "branded_fallback"))
    return candidates


def _episode_thumb_source(episode: Any, series: Any, *, season: Any | None = None) -> tuple[str, str]:
    """Best preferred episode thumb source (first candidate; always includes branded)."""
    return _episode_thumb_candidates(episode, series, season=season)[0]


def _source_candidates_stored_priority(
    entry: dict[str, Any] | None,
    candidates: list[tuple[str, str]],
) -> int | None:
    """Index of ``entry`` within ``candidates``, or None when it does not match."""
    if not entry or not candidates:
        return None
    stored_url = _normalize_art_url(entry.get("source_url"))
    stored_kind = str(entry.get("source_kind") or "").strip()
    for idx, (url, kind) in enumerate(candidates):
        if stored_kind and stored_kind == kind:
            if not stored_url or stored_url == url:
                return idx
        elif (
            stored_kind in _EQUIV_PRIMARY_KINDS
            and kind in _EQUIV_PRIMARY_KINDS
            and stored_url
            and stored_url == url
        ):
            return idx
        elif not stored_kind and stored_url and stored_url == url:
            return idx
    return None


def _episode_thumb_stored_priority(
    entry: dict[str, Any] | None,
    candidates: list[tuple[str, str]],
) -> int | None:
    return _source_candidates_stored_priority(entry, candidates)


def _output_entry(meta: dict | None, meta_key: str, *, legacy_source_url: str = "") -> dict[str, Any] | None:
    if not meta:
        return None
    outputs = _normalize_outputs_map(meta.get("outputs"))
    entry = outputs.get(meta_key)
    if (not entry or not entry.get("source_url")) and meta_key.startswith("episode_thumb:"):
        legacy = outputs.get("episode_thumb")
        thumb_file = meta_key.split(":", 1)[-1]
        if (
            isinstance(legacy, dict)
            and legacy.get("source_url")
            and str(legacy.get("file") or "").strip() == thumb_file
        ):
            entry = legacy
    if entry and entry.get("source_url"):
        return entry
    # Legacy meta: outputs[meta_key] was a bare filename + top-level source_url
    if entry and legacy_source_url:
        return {"file": entry["file"], "source_url": legacy_source_url}
    legacy_top = str(meta.get("source_url") or "").strip()
    raw = meta.get("outputs") if isinstance(meta.get("outputs"), dict) else {}
    bare = raw.get(meta_key) if isinstance(raw, dict) else None
    if isinstance(bare, str) and bare.strip() and legacy_top:
        return {"file": bare.strip(), "source_url": legacy_top}
    return entry


def _write_meta_preserve_entry(
    meta_path: str,
    *,
    meta_key: str,
    entry: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> None:
    """Rewrite sidecar JSON keeping folder-level keys; used for rolling recheck slides."""
    from services.placeholders import _apply_dir_chain_permissions, _ensure_open_permissions

    existing = dict(meta) if isinstance(meta, dict) else (_read_meta(meta_path) or {})
    outputs = _normalize_outputs_map(existing.get("outputs"))
    outputs[meta_key] = dict(entry)
    payload = dict(existing)
    payload["outputs"] = outputs
    parent = os.path.dirname(meta_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    _apply_dir_chain_permissions(meta_path)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))
    _ensure_open_permissions(meta_path)


def _write_meta(
    meta_path: str,
    *,
    mode: str,
    meta_key: str,
    source_url: str,
    output_basename: str,
    source_kind: str = "",
    overlay_text: str | None = None,
    grayscale: bool | None = None,
    profile_key: str | None = None,
    preferred_source_url: str | None = None,
    layout_tokens: dict | None = None,
    stamp_recheck_clock: bool = True,
) -> None:
    existing = _read_meta(meta_path) or {}
    outputs = _normalize_outputs_map(existing.get("outputs"))
    prior_entry = outputs.get(meta_key) if isinstance(outputs.get(meta_key), dict) else None
    entry_layers = _layers_stamp_from_settings(grayscale=grayscale, profile_key=profile_key)
    entry: dict[str, Any] = {
        "file": output_basename,
        "source_url": _normalize_art_url(source_url),
        "layers": entry_layers,
    }
    if source_kind:
        entry["source_kind"] = source_kind
    preferred = _normalize_art_url(preferred_source_url)
    if preferred:
        entry["preferred_source_url"] = preferred
    desired_text = _effective_overlay_text(mode, overlay_text)
    if desired_text:
        entry["overlay_text"] = desired_text
    if mode not in {"off"} and layout_tokens:
        from services.overlay_metadata_recheck import compute_placeholder_tokens_hash

        entry["tokens_hash"] = compute_placeholder_tokens_hash(layout_tokens)
        if stamp_recheck_clock:
            from datetime import datetime, timezone

            entry["checked_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            prior_checked = str((prior_entry or {}).get("checked_at") or "").strip()
            if prior_checked:
                entry["checked_at"] = prior_checked
    outputs[meta_key] = entry
    # Folder-level layer keys remain for humans / older readers; skip/regen uses
    # per-output ``layers`` so a sibling write cannot mark unwritten files current.
    layers = overlay_layer_fingerprint()
    payload = {
        "mode": mode if mode in {"off", "grayscale", "top_banner", "corner_logo"} else COMPOSE_MODE,
        "outputs": outputs,
        "logo_stamp": str(entry_layers.get("logo_stamp") or logo_asset_stamp()),
        "coming_soon_banner": bool(layers.get("coming_soon_banner")),
        "banner_position": str(entry_layers.get("banner_position") or poster_banner_position()),
        "grayscale": bool(entry_layers.get("grayscale")),
        "badge": bool(entry_layers.get("badge")),
        "badge_position": str(entry_layers.get("badge_position") or "bottom_right"),
        "placeholder_banner": bool(entry_layers.get("placeholder_banner")),
    }
    from services.placeholders import _apply_dir_chain_permissions, _ensure_open_permissions

    parent = os.path.dirname(meta_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    _apply_dir_chain_permissions(meta_path)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))
    _ensure_open_permissions(meta_path)


def _needs_regenerate(
    output_path: str,
    *,
    mode: str,
    source_url: str,
    meta_key: str,
    source_kind: str = "",
    overlay_text: str | None = None,
    grayscale: bool | None = None,
    profile_key: str | None = None,
    art_ctx=None,
    rolling_entity: Any = None,
    rolling_tokens: dict | None = None,
    rolling_session=None,
) -> bool:
    source_url = _normalize_art_url(source_url)
    if not source_url:
        return False
    # Missing, empty, or unreadable files always regenerate (#226).
    if not _is_valid_art_file(output_path, art_ctx=art_ctx):
        return True
    meta_path = _meta_path_for_output(output_path)
    meta = _read_meta(meta_path, art_ctx=art_ctx)
    if not meta:
        return True
    want_mode = COMPOSE_MODE if str(mode or "").strip().lower() in {COMPOSE_MODE, ""} else str(mode or "")
    overlay_on = art_ctx.is_poster_overlay_enabled() if art_ctx is not None else poster_overlay_enabled()
    if want_mode == COMPOSE_MODE or overlay_on:
        want_mode = COMPOSE_MODE
    stored_mode = str(meta.get("mode") or "")
    # Legacy exclusive-mode sidecars always rewrite once under compose layers.
    if want_mode == COMPOSE_MODE and stored_mode not in {COMPOSE_MODE, ""}:
        return True
    if want_mode != COMPOSE_MODE and stored_mode != want_mode:
        return True
    # Do not invalidate on coming_soon_banner setting alone: overlay_text already
    # captures whether a date strip is drawn. Non-Coming-Soon titles stay unchanged.
    entry = _output_entry(meta, meta_key, legacy_source_url=str(meta.get("source_url") or ""))
    if not entry:
        return True
    stored_kind = str(entry.get("source_kind") or "").strip()
    if source_kind and stored_kind != source_kind:
        if not (
            stored_kind in _EQUIV_PRIMARY_KINDS
            and source_kind in _EQUIV_PRIMARY_KINDS
            and _normalize_art_url(entry.get("source_url")) == source_url
        ):
            return True
    if _normalize_art_url(entry.get("source_url")) != source_url:
        return True
    expected_file = str(entry.get("file") or "").strip()
    if expected_file and os.path.basename(output_path) != expected_file:
        return True
    # Per-output layer stamp. Missing stamp (legacy / sibling poisoned by a shared
    # folder-level update) always regenerates so each JPEG is rewritten once.
    stored_layers = _normalize_layers_stamp(entry.get("layers"))
    if stored_layers is None:
        return True
    want_layers = _layers_stamp_from_settings(
        grayscale=grayscale,
        profile_key=profile_key,
        art_ctx=art_ctx,
    )
    if not _layers_stamps_equivalent(stored_layers, want_layers):
        return True
    desired_text = _effective_overlay_text(mode, overlay_text)
    stored_text = str(entry.get("overlay_text") or "").strip()
    if _overlay_text_mismatch(stored_text, desired_text, mode=str(mode or "")):
        return True
    if rolling_entity is not None or rolling_tokens is not None:
        from services.overlay_metadata_recheck import rolling_placeholder_sidecar_needs_regenerate

        rolling = rolling_placeholder_sidecar_needs_regenerate(
            entry=entry if isinstance(entry, dict) else None,
            meta_path=meta_path,
            meta_key=meta_key,
            tokens=rolling_tokens,
            entity=rolling_entity,
            session=rolling_session,
            art_ctx=art_ctx,
        )
        if rolling is True:
            return True
        if rolling is False:
            return False
    if rolling_entity is not None and bool(getattr(rolling_entity, "overlay_recheck_due", False)):
        return True
    return False


def write_library_grid_poster(folder: str, source_url: str | None) -> bool:
    """Write ``poster-grid.jpg`` (raw catalog art) beside composited ``poster.jpg``."""
    url = normalize_poster_url(_normalize_art_url(source_url))
    if not url:
        return False
    out = os.path.join(os.path.abspath(folder), POSTER_GRID_JPEG)
    if not save_raw_poster_from_url(url, out):
        logger.debug(
            f"library grid poster download failed for {out!r} (source set={bool(source_url)})",
            extra={"emoji_type": "debug"},
        )
        return False
    _apply_art_file_permissions(out)
    return os.path.isfile(out)


def _poster_on_disk_is_composited(poster_jpeg_path: str) -> bool:
    meta = _read_meta(_meta_path_for_output(poster_jpeg_path))
    if not meta:
        return False
    mode = str(meta.get("mode") or "off").strip().lower()
    return mode not in ("", "off")


def resolve_library_grid_poster_path(
    poster_jpeg_path: str,
    *,
    meta_key: str = "poster",
    catalog_poster_url: str | None = None,
) -> str | None:
    """Local JPEG path for dashboard library grids — never composited ``poster.jpg`` when overlays apply."""
    poster_abs = os.path.abspath(poster_jpeg_path)
    if not os.path.isfile(poster_abs):
        return None
    folder = os.path.dirname(poster_abs)
    grid = os.path.join(folder, POSTER_GRID_JPEG)

    meta = _read_meta(_meta_path_for_output(poster_abs))
    entry = _output_entry(meta, meta_key, legacy_source_url=str((meta or {}).get("source_url") or ""))
    meta_src = _normalize_art_url((entry or {}).get("source_url"))
    catalog_src = _normalize_art_url(catalog_poster_url)
    src = catalog_src or meta_src

    composited = _poster_on_disk_is_composited(poster_abs) or poster_overlay_mode() != "off"
    if composited:
        if os.path.isfile(grid):
            return grid
        if src and write_library_grid_poster(folder, src) and os.path.isfile(grid):
            return grid
        # Do not fall back to composited poster.jpg for library grids.
        return None

    return poster_abs


def _save_image_to_path(
    output_path: str,
    url: str,
    *,
    mode: str,
    landscape: bool,
    overlay_text: str | None = None,
    layout_labels: list | None = None,
    layout_tokens: dict | None = None,
    layout_cols: int | None = None,
    layout_rows: int | None = None,
    grayscale: bool | None = None,
) -> bool:
    """Write JPEG using overlay mode (raw when off or compositing unavailable)."""
    if mode == "off" and layout_labels is None:
        return save_raw_poster_from_url(url, output_path, landscape=landscape)
    img = composite_poster_from_url(
        url,
        mode if mode != "off" else COMPOSE_MODE,
        landscape=landscape,
        overlay_text=overlay_text,
        layout_labels=layout_labels,
        layout_tokens=layout_tokens,
        layout_cols=layout_cols,
        layout_rows=layout_rows,
        grayscale=grayscale,
    )
    if img is not None:
        return save_jpeg(img, output_path)
    return save_raw_poster_from_url(url, output_path, landscape=landscape)


def _active_layout_kwargs(
    *,
    mode: str,
    layout_labels: list | None,
    layout_tokens: dict | None,
    layout_cols: int | None,
    layout_rows: int | None,
) -> tuple[str, list | None, dict | None, int | None, int | None]:
    """Return (effective_mode, labels, tokens, cols, rows) for compose vs raw.

    Empty layout lists do not force compositing when overlays are otherwise off.
    """
    labels = layout_labels
    tokens = layout_tokens
    cols = layout_cols
    rows = layout_rows
    if labels is not None and not labels and str(mode or "").strip().lower() == "off":
        labels = None
        tokens = None
        cols = None
        rows = None
    effective_mode = mode
    if labels is not None and str(mode or "").strip().lower() == "off":
        effective_mode = COMPOSE_MODE
    return effective_mode, labels, tokens, cols, rows


def _attempt_write_art_file(
    output_path: str,
    source_url: str | None,
    *,
    mode: str,
    landscape: bool,
    meta_key: str,
    source_kind: str = "",
    overlay_text: str | None = None,
    layout_labels: list | None = None,
    layout_tokens: dict | None = None,
    layout_cols: int | None = None,
    layout_rows: int | None = None,
    grayscale: bool | None = None,
    profile_key: str | None = None,
    preferred_source_url: str | None = None,
    stamp_recheck_clock: bool = True,
) -> bool:
    """Download/composite ``source_url`` and write meta. Returns True on successful write."""
    url = _normalize_art_url(source_url)
    if not url:
        return False
    meta_path = _meta_path_for_output(output_path)
    effective_mode, layout_labels, layout_tokens, layout_cols, layout_rows = _active_layout_kwargs(
        mode=mode,
        layout_labels=layout_labels,
        layout_tokens=layout_tokens,
        layout_cols=layout_cols,
        layout_rows=layout_rows,
    )
    if not _save_image_to_path(
        output_path,
        url,
        mode=effective_mode,
        landscape=landscape,
        overlay_text=overlay_text,
        layout_labels=layout_labels,
        layout_tokens=layout_tokens,
        layout_cols=layout_cols,
        layout_rows=layout_rows,
        grayscale=grayscale,
    ):
        return False
    _write_meta(
        meta_path,
        mode=effective_mode,
        meta_key=meta_key,
        source_url=url,
        output_basename=os.path.basename(output_path),
        source_kind=source_kind,
        overlay_text=overlay_text,
        grayscale=grayscale,
        profile_key=profile_key,
        preferred_source_url=preferred_source_url,
        layout_tokens=layout_tokens,
        stamp_recheck_clock=stamp_recheck_clock,
    )
    artifacts = [output_path, meta_path]
    if meta_key == "series_poster":
        _publish_series_folder_poster(output_path)
        folder_copy = os.path.join(os.path.dirname(os.path.abspath(output_path)), SERIES_FOLDER_JPEG)
        if os.path.isfile(folder_copy):
            artifacts.append(folder_copy)
    if effective_mode != "off" and meta_key in _GRID_META_KEYS:
        grid_path = os.path.join(os.path.dirname(os.path.abspath(output_path)), POSTER_GRID_JPEG)
        if write_library_grid_poster(os.path.dirname(output_path), url):
            artifacts.append(grid_path)
    _apply_art_file_permissions(output_path, *artifacts)
    return True


def _write_art_file(
    output_path: str,
    source_url: str | None,
    *,
    mode: str,
    landscape: bool,
    meta_key: str,
    source_kind: str = "",
    overlay_text: str | None = None,
    layout_labels: list | None = None,
    layout_tokens: dict | None = None,
    layout_cols: int | None = None,
    layout_rows: int | None = None,
    grayscale: bool | None = None,
    profile_key: str | None = None,
) -> bool:
    url = _normalize_art_url(source_url)
    if not url:
        return False
    meta_path = _meta_path_for_output(output_path)
    effective_mode, layout_labels, layout_tokens, layout_cols, layout_rows = _active_layout_kwargs(
        mode=mode,
        layout_labels=layout_labels,
        layout_tokens=layout_tokens,
        layout_cols=layout_cols,
        layout_rows=layout_rows,
    )
    if not _needs_regenerate(
        output_path,
        mode=effective_mode,
        source_url=url,
        meta_key=meta_key,
        source_kind=source_kind,
        overlay_text=overlay_text,
        grayscale=grayscale,
        profile_key=profile_key,
    ):
        artifacts = [output_path, meta_path]
        folder = os.path.dirname(os.path.abspath(output_path))
        folder_jpg = os.path.join(folder, SERIES_FOLDER_JPEG)
        if meta_key == "series_poster" and os.path.isfile(folder_jpg):
            artifacts.append(folder_jpg)
        if effective_mode != "off" and meta_key in _GRID_META_KEYS:
            grid_path = os.path.join(folder, POSTER_GRID_JPEG)
            if not os.path.isfile(grid_path):
                if write_library_grid_poster(folder, url):
                    artifacts.append(grid_path)
        _apply_art_file_permissions(output_path, *artifacts)
        return False
    return _attempt_write_art_file(
        output_path,
        url,
        mode=effective_mode,
        landscape=landscape,
        meta_key=meta_key,
        source_kind=source_kind,
        overlay_text=overlay_text,
        layout_labels=layout_labels,
        layout_tokens=layout_tokens,
        layout_cols=layout_cols,
        layout_rows=layout_rows,
        grayscale=grayscale,
        profile_key=profile_key,
    )


def _candidates_art_needs_refresh(
    output_path: str,
    candidates: list[tuple[str, str]],
    *,
    mode: str,
    meta_key: str,
    overlay_text: str | None,
    grayscale: bool | None,
    profile_key: str | None,
    art_ctx=None,
    rolling_entity: Any = None,
    rolling_tokens: dict | None = None,
    rolling_session=None,
) -> bool:
    """True when a candidate write would change on-disk art (#226)."""
    if not candidates:
        return False
    preferred_url, preferred_kind = candidates[0]
    regen_kw = dict(
        mode=mode,
        meta_key=meta_key,
        overlay_text=overlay_text,
        grayscale=grayscale,
        profile_key=profile_key,
        art_ctx=art_ctx,
        rolling_entity=rolling_entity,
        rolling_tokens=rolling_tokens,
        rolling_session=rolling_session,
    )
    if not _is_valid_art_file(output_path, art_ctx=art_ctx):
        return True
    meta = _read_meta(_meta_path_for_output(output_path), art_ctx=art_ctx)
    entry = _output_entry(meta, meta_key, legacy_source_url=str((meta or {}).get("source_url") or ""))
    stored_idx = _source_candidates_stored_priority(entry, candidates)
    if stored_idx is None:
        return _needs_regenerate(
            output_path,
            source_url=preferred_url,
            source_kind=preferred_kind,
            **regen_kw,
        )
    if stored_idx > 0:
        recorded_preferred = _normalize_art_url((entry or {}).get("preferred_source_url"))
        if recorded_preferred and recorded_preferred == preferred_url:
            stored_url = _normalize_art_url((entry or {}).get("source_url"))
            stored_kind = str((entry or {}).get("source_kind") or "").strip()
            return _needs_regenerate(
                output_path,
                source_url=stored_url,
                source_kind=stored_kind,
                **regen_kw,
            )
        return True
    return _needs_regenerate(
        output_path,
        source_url=preferred_url,
        source_kind=preferred_kind,
        **regen_kw,
    )


def _write_art_from_candidates(
    output_path: str,
    candidates: list[tuple[str, str]],
    *,
    mode: str,
    landscape: bool,
    meta_key: str,
    overlay_text: str | None,
    layout_labels: list | None = None,
    layout_tokens: dict | None = None,
    layout_cols: int | None = None,
    layout_rows: int | None = None,
    grayscale: bool | None = None,
    profile_key: str | None = None,
    log_label: str = "Poster",
    stamp_recheck_clock: bool = True,
) -> tuple[bool, str]:
    """Try candidates in order; return (wrote, source_kind). Remembers preferred URL (#226)."""
    if not candidates:
        return False, ""
    effective_mode, layout_labels, layout_tokens, layout_cols, layout_rows = _active_layout_kwargs(
        mode=mode,
        layout_labels=layout_labels,
        layout_tokens=layout_tokens,
        layout_cols=layout_cols,
        layout_rows=layout_rows,
    )
    preferred_url = candidates[0][0]
    for url, kind in candidates:
        if not _needs_regenerate(
            output_path,
            mode=effective_mode,
            source_url=url,
            meta_key=meta_key,
            source_kind=kind,
            overlay_text=overlay_text,
            grayscale=grayscale,
            profile_key=profile_key,
        ):
            remember_preferred = preferred_url if kind != candidates[0][1] else ""
            meta = _read_meta(_meta_path_for_output(output_path))
            entry = _output_entry(
                meta, meta_key, legacy_source_url=str((meta or {}).get("source_url") or "")
            )
            recorded = _normalize_art_url((entry or {}).get("preferred_source_url"))
            if remember_preferred and recorded != remember_preferred:
                _write_meta(
                    _meta_path_for_output(output_path),
                    mode=effective_mode,
                    meta_key=meta_key,
                    source_url=url,
                    output_basename=os.path.basename(output_path),
                    source_kind=kind,
                    overlay_text=overlay_text,
                    grayscale=grayscale,
                    profile_key=profile_key,
                    preferred_source_url=remember_preferred,
                    stamp_recheck_clock=stamp_recheck_clock,
                )
            return False, kind
        remember_preferred = preferred_url if kind != candidates[0][1] else None
        if _attempt_write_art_file(
            output_path,
            url,
            mode=effective_mode,
            landscape=landscape,
            meta_key=meta_key,
            source_kind=kind,
            overlay_text=overlay_text,
            layout_labels=layout_labels,
            layout_tokens=layout_tokens,
            layout_cols=layout_cols,
            layout_rows=layout_rows,
            grayscale=grayscale,
            profile_key=profile_key,
            preferred_source_url=remember_preferred,
            stamp_recheck_clock=stamp_recheck_clock,
        ):
            if kind != candidates[0][1]:
                logger.info(
                    f"{log_label} used {kind} fallback for {os.path.basename(output_path)!r}",
                    extra={"emoji_type": "info"},
                )
            return True, kind
    return False, ""


def season_poster_filename(season_number: int) -> str:
    """Sonarr/Plex local season poster naming at the series root."""
    sn = int(season_number)
    if sn <= 0:
        return "season-specials-poster.jpg"
    return f"season{sn:02d}-poster.jpg"


def _season_poster_meta_key(season_number: int) -> str:
    sn = int(season_number)
    if sn <= 0:
        return "season_specials_poster"
    return f"season_poster_{sn:02d}"


def episode_thumb_filename(media_path: str) -> str:
    base, _ = os.path.splitext(os.path.basename(media_path))
    return f"{base}-thumb.jpg"


def episode_thumb_meta_key(thumb_basename: str) -> str:
    """Per-episode meta slot — season folders share one ``.poster-overlay.json`` file."""
    return f"episode_thumb:{thumb_basename}"


def remove_season_poster_art_in_series_folder(series_folder: str | None) -> bool:
    """Remove Sonarr-style season poster JPEGs from a TV series root."""
    if not series_folder:
        return False
    folder = os.path.abspath(series_folder)
    removed = False
    for path in glob.glob(os.path.join(folder, SEASON_POSTER_GLOB)):
        if os.path.isfile(path):
            try:
                os.remove(path)
                removed = True
            except OSError:
                pass
    return removed


def remove_placeholder_art_in_dir(
    directory: str | None,
    *,
    media_path: str | None = None,
    series_folder: str | None = None,
) -> bool:
    """Remove local art and overlay metadata from a folder."""
    if not directory:
        return False
    folder = os.path.abspath(directory)
    removed = False
    candidates = [
        os.path.join(folder, POSTER_JPEG),
        os.path.join(folder, POSTER_GRID_JPEG),
        os.path.join(folder, SERIES_FOLDER_JPEG),
        os.path.join(folder, OVERLAY_META_FILENAME),
    ]
    if media_path:
        candidates.append(os.path.join(folder, episode_thumb_filename(media_path)))
    for path in candidates:
        if os.path.isfile(path):
            try:
                os.remove(path)
                removed = True
            except OSError:
                pass
    if series_folder:
        removed = remove_season_poster_art_in_series_folder(series_folder) or removed
    return removed




def _resolve_series_folder(series: Any, media_path: str | None = None) -> str | None:
    folder = getattr(series, "placeholder_folder", None)
    if folder:
        return os.path.abspath(str(folder))
    if media_path:
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(media_path))))
    return None


def _note_local_poster_changed(kind: str, entity: Any) -> None:
    """Bump list ``?v=`` (entity.updated_at) and drop the in-memory path memo after on-disk art changes."""
    try:
        from datetime import datetime, timezone

        entity.updated_at = datetime.now(timezone.utc)
    except Exception:
        pass
    try:
        from services.library_poster_paths import invalidate_library_poster_cache

        item_id = getattr(entity, "id", None)
        if item_id is not None:
            invalidate_library_poster_cache(kind, int(item_id))
    except Exception:
        pass


def ensure_library_grid_poster_for_movie(movie: Any, media_path: str) -> bool:
    """Ensure ``poster-grid.jpg`` exists for dashboard library (server-side catalog download)."""
    from services.poster_language import effective_poster_url, ensure_localized_poster_current

    ensure_localized_poster_current(movie)
    folder = os.path.dirname(os.path.abspath(media_path))
    poster_path = os.path.join(folder, POSTER_JPEG)
    resolved = resolve_library_grid_poster_path(
        poster_path,
        meta_key="poster",
        catalog_poster_url=effective_poster_url(movie),
    )
    return bool(resolved and os.path.isfile(resolved))


def ensure_library_grid_poster_for_series(series: Any, series_folder: str) -> bool:
    from services.poster_language import effective_poster_url, ensure_localized_poster_current

    ensure_localized_poster_current(series)
    poster_path = os.path.join(os.path.abspath(series_folder), POSTER_JPEG)
    if not os.path.isfile(poster_path):
        return False
    resolved = resolve_library_grid_poster_path(
        poster_path,
        meta_key="series_poster",
        catalog_poster_url=effective_poster_url(series),
    )
    return bool(resolved and os.path.isfile(resolved))


def movie_art_needs_refresh(movie: Any, media_path: str, *, art_ctx=None) -> bool:
    """True when ``ensure_movie_art`` would rewrite the composited poster.

    Fingerprint/sidecar only. Do not call Arr/TMDB here; localized resolve belongs
    in the art job after the caller session is closed.
    """
    mode = poster_overlay_mode()
    folder = os.path.dirname(os.path.abspath(media_path))
    out_path = os.path.join(folder, POSTER_JPEG)
    candidates = _movie_poster_candidates(movie, output_path=out_path, art_ctx=art_ctx)
    overlay_text, coming_soon, cs_label = _movie_or_episode_banner_state(
        mode, movie=movie, art_ctx=art_ctx
    )
    layout_kw = _layout_compose_kwargs(
        "movie",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        movie=movie,
        art_ctx=art_ctx,
    )
    return _candidates_art_needs_refresh(
        out_path,
        candidates,
        mode=mode,
        meta_key="poster",
        overlay_text=overlay_text,
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        art_ctx=art_ctx,
        rolling_entity=movie,
        rolling_tokens=layout_kw.get("layout_tokens"),
    )


def season_art_needs_refresh(season: Any, series: Any, series_folder: str, *, art_ctx=None) -> bool:
    """True when ``ensure_season_art`` would rewrite the season poster.

    Fingerprint/sidecar only (no Arr/TMDB while a caller session may be open).
    """
    if not series_folder:
        return False
    mode = poster_overlay_mode()
    folder = os.path.abspath(series_folder)
    season_number = int(getattr(season, "season_number", 0) or 0)
    out_path = os.path.join(folder, season_poster_filename(season_number))
    candidates = _season_poster_candidates(
        season, series, output_path=out_path, series_folder=folder, art_ctx=art_ctx
    )
    overlay_text, coming_soon, cs_label = _series_or_season_banner_state(
        mode, series=series, season=season, art_ctx=art_ctx
    )
    layout_kw = _layout_compose_kwargs(
        "tv",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        series=series,
        season=season,
        art_ctx=art_ctx,
    )
    return _candidates_art_needs_refresh(
        out_path,
        candidates,
        mode=mode,
        meta_key=_season_poster_meta_key(season_number),
        overlay_text=overlay_text,
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        art_ctx=art_ctx,
        rolling_entity=series,
        rolling_tokens=layout_kw.get("layout_tokens"),
    )


def series_poster_only_art_needs_refresh(
    series: Any,
    series_folder: str | None = None,
    *,
    art_ctx=None,
) -> bool:
    """True when the show-level ``poster.jpg`` / ``folder.jpg`` sidecar needs a rewrite."""
    folder = series_folder or _resolve_series_folder(series)
    if not folder:
        return False
    mode = poster_overlay_mode()
    folder = os.path.abspath(folder)
    out_path = os.path.join(folder, POSTER_JPEG)
    candidates = _series_poster_candidates(
        series, output_path=out_path, series_folder=folder, art_ctx=art_ctx
    )
    overlay_text, coming_soon, cs_label = _series_or_season_banner_state(
        mode, series=series, art_ctx=art_ctx
    )
    layout_kw = _layout_compose_kwargs(
        "tv",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        series=series,
        art_ctx=art_ctx,
    )
    return _candidates_art_needs_refresh(
        out_path,
        candidates,
        mode=mode,
        meta_key="series_poster",
        overlay_text=overlay_text,
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        art_ctx=art_ctx,
        rolling_entity=series,
        rolling_tokens=layout_kw.get("layout_tokens"),
    )


def series_art_needs_refresh(
    series: Any,
    series_folder: str | None = None,
    seasons: list[Any] | None = None,
    *,
    art_ctx=None,
) -> bool:
    """True when ``ensure_series_art`` would rewrite series or season posters.

    Fingerprint/sidecar only (no Arr/TMDB while a caller session may be open).
    """
    folder = series_folder or _resolve_series_folder(series)
    if not folder:
        return False
    folder = os.path.abspath(folder)
    if series_poster_only_art_needs_refresh(series, series_folder=folder, art_ctx=art_ctx):
        return True

    rows = seasons
    if rows is None:
        from services.postgres.db import session_scope
        from services.postgres.models import Season

        series_id = getattr(series, "id", None)
        if series_id:
            with session_scope() as session:
                rows = (
                    session.query(Season)
                    .filter(Season.series_id == int(series_id), Season.is_deleted == False)  # noqa: E712
                    .all()
                )
    for season in rows or []:
        if season_art_needs_refresh(season, series, folder, art_ctx=art_ctx):
            return True
    return False


def episode_still_art_needs_refresh(
    episode: Any,
    season: Any,
    series: Any,
    media_path: str,
    *,
    art_ctx=None,
    rolling_session=None,
) -> bool:
    """True when ``ensure_episode_still_art`` would rewrite the episode thumb.

    Retries higher-priority sources (still / fanart) when the on-disk thumb is a
    lower fallback, including branded art (#226).
    """
    mode = poster_overlay_mode()
    folder = os.path.dirname(os.path.abspath(media_path))
    thumb_name = episode_thumb_filename(media_path)
    thumb_path = os.path.join(folder, thumb_name)
    candidates = _episode_thumb_candidates(episode, series, season=season, art_ctx=art_ctx)
    overlay_text, coming_soon, cs_label = _movie_or_episode_banner_state(
        mode, episode=episode, art_ctx=art_ctx
    )
    layout_kw = _layout_compose_kwargs(
        "episode",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        series=series,
        season=season,
        episode=episode,
        art_ctx=art_ctx,
    )
    return _candidates_art_needs_refresh(
        thumb_path,
        candidates,
        mode=mode,
        meta_key=episode_thumb_meta_key(thumb_name),
        overlay_text=overlay_text,
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        art_ctx=art_ctx,
        rolling_entity=series,
        rolling_tokens=layout_kw.get("layout_tokens"),
        rolling_session=rolling_session,
    )


def ensure_movie_art(
    movie: Any,
    media_path: str,
    *,
    rolling_session=None,
    stamp_recheck_clock: bool = True,
) -> ArtResult:
    """Write movie poster.jpg (overlay or raw).

    Tries remote poster, then fanart, local file, then branded art when downloads
    fail (#226).
    """
    from services.poster_language import ensure_localized_poster_current

    ensure_localized_poster_current(movie)
    result = ArtResult()
    mode = poster_overlay_mode()
    folder = os.path.dirname(os.path.abspath(media_path))
    out_path = os.path.join(folder, POSTER_JPEG)
    candidates = _movie_poster_candidates(movie, output_path=out_path)
    overlay_text, coming_soon, cs_label = _movie_or_episode_banner_state(mode, movie=movie)
    layout_kw = _layout_compose_kwargs(
        "movie",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        movie=movie,
    )
    if not _candidates_art_needs_refresh(
        out_path,
        candidates,
        mode=mode,
        meta_key="poster",
        overlay_text=overlay_text,
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        rolling_entity=movie,
        rolling_tokens=layout_kw.get("layout_tokens"),
        rolling_session=rolling_session,
    ):
        ensure_library_grid_poster_for_movie(movie, media_path)
        return result
    wrote, _kind = _write_art_from_candidates(
        out_path,
        candidates,
        mode=mode,
        landscape=False,
        meta_key="poster",
        overlay_text=overlay_text,
        layout_labels=layout_kw.get("layout_labels"),
        layout_tokens=layout_kw.get("layout_tokens"),
        layout_cols=layout_kw.get("layout_cols"),
        layout_rows=layout_kw.get("layout_rows"),
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        log_label="Movie poster",
        stamp_recheck_clock=stamp_recheck_clock,
    )
    if wrote:
        result.local_art.poster = POSTER_JPEG
        result.wrote_any = True
        result.art_counts["movie"] = 1
    # Grid poster is dashboard-only; do not treat it as composited art rewrite.
    ensure_library_grid_poster_for_movie(movie, media_path)
    if result.wrote_any:
        _note_local_poster_changed("movie", movie)
        if stamp_recheck_clock:
            from services.overlay_metadata_recheck import clear_entity_overlay_recheck_durable

            clear_entity_overlay_recheck_durable(movie)
    return result


def _tv_layout_uses_season_sensitive_date_token(*, coming_soon: bool) -> bool:
    """True when the active TV profile draws a season-scoped Coming Soon date token."""
    try:
        from services.poster_layouts import get_profile, pick_profile_key

        profile = get_profile(pick_profile_key("tv", coming_soon=coming_soon))
        blob = json.dumps(profile.get("labels") or [], sort_keys=True)
        return "ComingSoonOrNewEpDate" in blob
    except Exception:
        return True


def _season_can_copy_series_poster(
    season: Any,
    series: Any,
    *,
    series_url: str,
    series_overlay: tuple[str | None, bool, str | None],
    mode: str,
) -> bool:
    """Season poster matches the series poster when source is series fallback and banners match."""
    url, kind = _season_poster_source(season, series)
    if kind != "series_fallback" or not url or url != series_url:
        return False
    season_overlay = _series_or_season_banner_state(mode, series=series, season=season)
    if season_overlay != series_overlay:
        return False
    _overlay_text, coming_soon, _cs_label = series_overlay
    if not _tv_layout_uses_season_sensitive_date_token(coming_soon=coming_soon):
        return True
    from services.poster_layouts import resolve_label_tokens

    series_tokens = resolve_label_tokens(
        media_kind="tv",
        series=series,
        coming_soon_label=_cs_label,
    )
    season_tokens = resolve_label_tokens(
        media_kind="tv",
        series=series,
        season=season,
        coming_soon_label=season_overlay[2],
    )
    return str(series_tokens.get("ComingSoonOrNewEpDate") or "") == str(
        season_tokens.get("ComingSoonOrNewEpDate") or ""
    )


def _copy_series_poster_to_season(
    series_poster_path: str,
    season_out_path: str,
    *,
    mode: str,
    meta_key: str,
    source_url: str,
    source_kind: str,
    overlay_text: str | None,
    layout_labels: list | None = None,
    layout_tokens: dict | None = None,
    layout_cols: int | None = None,
    layout_rows: int | None = None,
    grayscale: bool | None = None,
    profile_key: str | None = None,
    rolling_entity: Any = None,
    rolling_tokens: dict | None = None,
    stamp_recheck_clock: bool = True,
) -> bool:
    """Copy series poster.jpg onto a season poster file and stamp matching meta."""
    if not os.path.isfile(series_poster_path):
        return False
    effective_mode, layout_labels, layout_tokens, layout_cols, layout_rows = _active_layout_kwargs(
        mode=mode,
        layout_labels=layout_labels,
        layout_tokens=layout_tokens,
        layout_cols=layout_cols,
        layout_rows=layout_rows,
    )
    if not _needs_regenerate(
        season_out_path,
        mode=effective_mode,
        source_url=source_url,
        meta_key=meta_key,
        source_kind=source_kind,
        overlay_text=overlay_text,
        grayscale=grayscale,
        profile_key=profile_key,
        rolling_entity=rolling_entity,
        rolling_tokens=layout_tokens,
    ):
        return False
    parent = os.path.dirname(os.path.abspath(season_out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        shutil.copy2(series_poster_path, season_out_path)
    except OSError:
        return False
    meta_path = _meta_path_for_output(season_out_path)
    _write_meta(
        meta_path,
        mode=effective_mode,
        meta_key=meta_key,
        source_url=source_url,
        output_basename=os.path.basename(season_out_path),
        source_kind=source_kind,
        overlay_text=overlay_text,
        grayscale=grayscale,
        profile_key=profile_key,
        layout_tokens=layout_tokens,
        stamp_recheck_clock=stamp_recheck_clock,
    )
    _apply_art_file_permissions(season_out_path, season_out_path, meta_path)
    return True


def ensure_season_art(
    season: Any,
    series: Any,
    series_folder: str,
    *,
    rolling_session=None,
    stamp_recheck_clock: bool = True,
) -> ArtResult:
    """Write seasonNN-poster.jpg at the series root.

    On download failure (for example HTTP 403), tries series poster, fanart, local
    files, then branded art and rebakes with the current studio profile (#226).
    """
    from services.poster_language import ensure_localized_poster_current

    ensure_localized_poster_current(series)
    ensure_localized_poster_current(season, series=series)
    result = ArtResult()
    if not series_folder:
        return result
    mode = poster_overlay_mode()
    folder = os.path.abspath(series_folder)
    season_number = int(getattr(season, "season_number", 0) or 0)
    filename = season_poster_filename(season_number)
    out_path = os.path.join(folder, filename)
    candidates = _season_poster_candidates(
        season, series, output_path=out_path, series_folder=folder
    )
    overlay_text, coming_soon, cs_label = _series_or_season_banner_state(
        mode, series=series, season=season
    )
    layout_kw = _layout_compose_kwargs(
        "tv",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        series=series,
        season=season,
    )
    if not _candidates_art_needs_refresh(
        out_path,
        candidates,
        mode=mode,
        meta_key=_season_poster_meta_key(season_number),
        overlay_text=overlay_text,
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        rolling_entity=series,
        rolling_tokens=layout_kw.get("layout_tokens"),
        rolling_session=rolling_session,
    ):
        return result
    wrote, _kind = _write_art_from_candidates(
        out_path,
        candidates,
        mode=mode,
        landscape=False,
        meta_key=_season_poster_meta_key(season_number),
        overlay_text=overlay_text,
        layout_labels=layout_kw.get("layout_labels"),
        layout_tokens=layout_kw.get("layout_tokens"),
        layout_cols=layout_kw.get("layout_cols"),
        layout_rows=layout_kw.get("layout_rows"),
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        log_label="Season poster",
        stamp_recheck_clock=stamp_recheck_clock,
    )
    if wrote:
        result.local_art.poster = filename
        result.wrote_any = True
        result.art_counts["season"] = 1
        if stamp_recheck_clock:
            from services.overlay_metadata_recheck import clear_entity_overlay_recheck_durable

            clear_entity_overlay_recheck_durable(series)
    return result


def ensure_series_art(
    series: Any,
    series_folder: str | None = None,
    seasons: list[Any] | None = None,
    *,
    rolling_session=None,
    stamp_recheck_clock: bool = True,
) -> ArtResult:
    """Write series poster/folder.jpg and all season posters for a show.

    Series poster download failures fall back through fanart, local files, and
    branded art before giving up (#226).
    """
    from services.poster_language import effective_poster_url, ensure_localized_poster_current

    ensure_localized_poster_current(series)
    result = ArtResult()
    folder = series_folder or _resolve_series_folder(series)
    if not folder:
        return result
    mode = poster_overlay_mode()
    folder = os.path.abspath(folder)
    out_path = os.path.join(folder, POSTER_JPEG)
    url = _normalize_art_url(effective_poster_url(series))
    overlay_text, coming_soon, cs_label = _series_or_season_banner_state(mode, series=series)
    series_overlay = (overlay_text, coming_soon, cs_label)
    layout_kw = _layout_compose_kwargs(
        "tv",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        series=series,
    )
    candidates = _series_poster_candidates(series, output_path=out_path, series_folder=folder)
    if _candidates_art_needs_refresh(
        out_path,
        candidates,
        mode=mode,
        meta_key="series_poster",
        overlay_text=overlay_text,
        grayscale=layout_kw.get("grayscale"),
        profile_key=layout_kw.get("profile_key"),
        rolling_entity=series,
        rolling_tokens=layout_kw.get("layout_tokens"),
        rolling_session=rolling_session,
    ):
        wrote, _kind = _write_art_from_candidates(
            out_path,
            candidates,
            mode=mode,
            landscape=False,
            meta_key="series_poster",
            overlay_text=overlay_text,
            layout_labels=layout_kw.get("layout_labels"),
            layout_tokens=layout_kw.get("layout_tokens"),
            layout_cols=layout_kw.get("layout_cols"),
            layout_rows=layout_kw.get("layout_rows"),
            grayscale=layout_kw.get("grayscale"),
            profile_key=layout_kw.get("profile_key"),
            log_label="Series poster",
            stamp_recheck_clock=stamp_recheck_clock,
        )
        if wrote:
            result.local_art.poster = POSTER_JPEG
            result.wrote_any = True
            result.art_counts["series"] = 1

    rows = seasons
    if rows is None:
        from services.postgres.db import session_scope
        from services.postgres.models import Season

        series_id = getattr(series, "id", None)
        if series_id:
            with session_scope() as session:
                rows = (
                    session.query(Season)
                    .filter(Season.series_id == int(series_id), Season.is_deleted == False)  # noqa: E712
                    .all()
                )
    for season in rows or []:
        season_number = int(getattr(season, "season_number", 0) or 0)
        season_filename = season_poster_filename(season_number)
        season_path = os.path.join(folder, season_filename)
        if url and _season_can_copy_series_poster(
            season,
            series,
            series_url=url,
            series_overlay=series_overlay,
            mode=mode,
        ):
            from services.poster_language import ensure_localized_poster_current

            ensure_localized_poster_current(season, series=series)
            if _copy_series_poster_to_season(
                out_path,
                season_path,
                mode=mode,
                meta_key=_season_poster_meta_key(season_number),
                source_url=url,
                source_kind="series_fallback",
                overlay_text=overlay_text,
                layout_labels=layout_kw.get("layout_labels"),
                layout_tokens=layout_kw.get("layout_tokens"),
                layout_cols=layout_kw.get("layout_cols"),
                layout_rows=layout_kw.get("layout_rows"),
                grayscale=layout_kw.get("grayscale"),
                profile_key=layout_kw.get("profile_key"),
                rolling_entity=series,
                rolling_tokens=layout_kw.get("layout_tokens"),
                stamp_recheck_clock=stamp_recheck_clock,
            ):
                result.local_art.poster = result.local_art.poster or POSTER_JPEG
                result.wrote_any = True
                result.art_counts["season"] = int(result.art_counts.get("season", 0)) + 1
                continue
            # Copy skipped because season art is already current.
            eff_mode, _, _, _, _ = _active_layout_kwargs(
                mode=mode,
                layout_labels=layout_kw.get("layout_labels"),
                layout_tokens=layout_kw.get("layout_tokens"),
                layout_cols=layout_kw.get("layout_cols"),
                layout_rows=layout_kw.get("layout_rows"),
            )
            if not _needs_regenerate(
                season_path,
                mode=eff_mode,
                source_url=url,
                meta_key=_season_poster_meta_key(season_number),
                source_kind="series_fallback",
                overlay_text=overlay_text,
                grayscale=layout_kw.get("grayscale"),
                profile_key=layout_kw.get("profile_key"),
            ):
                continue
        one = ensure_season_art(
            season,
            series,
            folder,
            rolling_session=rolling_session,
            stamp_recheck_clock=stamp_recheck_clock,
        )
        if one.wrote_any:
            result.wrote_any = True
            result.merge_counts(one)
    # Grid poster is dashboard-only; do not treat it as composited art rewrite
    # (that would trigger player item refreshes when overlay art was unchanged).
    ensure_library_grid_poster_for_series(series, folder)
    if result.wrote_any:
        _note_local_poster_changed("series", series)
        if stamp_recheck_clock:
            from services.overlay_metadata_recheck import clear_entity_overlay_recheck_durable

            clear_entity_overlay_recheck_durable(series)
    return result


def ensure_episode_still_art(
    episode: Any,
    season: Any,
    series: Any,
    media_path: str,
    *,
    rolling_session=None,
    stamp_recheck_clock: bool = True,
) -> ArtResult:
    """Write episode *-thumb.jpg beside the placeholder file.

    Tries still, then series fanart, then branded Placeholdarr art. A failed
    download moves to the next source instead of leaving the thumb missing (#226).
    """
    result = ArtResult()
    mode = poster_overlay_mode()
    folder = os.path.dirname(os.path.abspath(media_path))
    thumb_name = episode_thumb_filename(media_path)
    thumb_path = os.path.join(folder, thumb_name)
    candidates = _episode_thumb_candidates(episode, series, season=season)
    meta_key = episode_thumb_meta_key(thumb_name)
    overlay_text, coming_soon, cs_label = _movie_or_episode_banner_state(mode, episode=episode)
    layout_kw = _layout_compose_kwargs(
        "episode",
        coming_soon=coming_soon,
        coming_soon_label=cs_label,
        series=series,
        season=season,
        episode=episode,
    )
    layout_pass = {
        k: layout_kw[k]
        for k in ("layout_labels", "layout_tokens", "layout_cols", "layout_rows", "grayscale", "profile_key")
    }
    effective_mode, layout_labels, layout_tokens, layout_cols, layout_rows = _active_layout_kwargs(
        mode=mode,
        layout_labels=layout_pass.get("layout_labels"),
        layout_tokens=layout_pass.get("layout_tokens"),
        layout_cols=layout_pass.get("layout_cols"),
        layout_rows=layout_pass.get("layout_rows"),
    )
    if not episode_still_art_needs_refresh(
        episode,
        season,
        series,
        media_path,
        rolling_session=rolling_session,
    ):
        return result

    rolling_kw = dict(
        rolling_entity=series,
        rolling_tokens=layout_tokens,
        rolling_session=rolling_session,
    )
    preferred_url = candidates[0][0]
    for url, kind in candidates:
        if not _needs_regenerate(
            thumb_path,
            mode=effective_mode,
            source_url=url,
            meta_key=meta_key,
            source_kind=kind,
            overlay_text=overlay_text,
            grayscale=layout_pass.get("grayscale"),
            profile_key=layout_pass.get("profile_key"),
            **rolling_kw,
        ):
            # Already current for this (lower) source after higher ones failed.
            # Refresh preferred stamp when a newer preferred URL also failed, so the
            # next sync does not keep re-hitting the same broken upgrade target.
            remember_preferred = preferred_url if kind != candidates[0][1] else ""
            meta = _read_meta(_meta_path_for_output(thumb_path))
            entry = _output_entry(meta, meta_key, legacy_source_url=str((meta or {}).get("source_url") or ""))
            recorded = _normalize_art_url((entry or {}).get("preferred_source_url"))
            if remember_preferred and recorded != remember_preferred:
                _write_meta(
                    _meta_path_for_output(thumb_path),
                    mode=effective_mode,
                    meta_key=meta_key,
                    source_url=url,
                    output_basename=os.path.basename(thumb_path),
                    source_kind=kind,
                    overlay_text=overlay_text,
                    grayscale=layout_pass.get("grayscale"),
                    profile_key=layout_pass.get("profile_key"),
                    preferred_source_url=remember_preferred,
                    stamp_recheck_clock=stamp_recheck_clock,
                )
            return result
        # Remember the top preferred URL when settling on a lower fallback so later
        # reconciles skip re-fetching the same broken still/fanart (#226).
        remember_preferred = preferred_url if kind != candidates[0][1] else None
        if _attempt_write_art_file(
            thumb_path,
            url,
            mode=effective_mode,
            landscape=True,
            meta_key=meta_key,
            source_kind=kind,
            overlay_text=overlay_text,
            layout_labels=layout_labels,
            layout_tokens=layout_tokens,
            layout_cols=layout_cols,
            layout_rows=layout_rows,
            grayscale=layout_pass.get("grayscale"),
            profile_key=layout_pass.get("profile_key"),
            preferred_source_url=remember_preferred,
            stamp_recheck_clock=stamp_recheck_clock,
        ):
            result.local_art.thumb = thumb_name
            result.wrote_any = True
            result.art_counts["episode"] = 1
            if kind != "still":
                logger.info(
                    f"Episode thumb used {kind} fallback for {thumb_name!r}",
                    extra={"emoji_type": "info"},
                )
            return result
    if result.wrote_any and stamp_recheck_clock:
        from services.overlay_metadata_recheck import clear_entity_overlay_recheck_durable

        clear_entity_overlay_recheck_durable(series)
    return result


# Backward-compatible aliases (call sites being migrated)
ensure_movie_placeholder_art = ensure_movie_art
ensure_season_placeholder_art = ensure_season_art
ensure_series_season_placeholder_art = ensure_series_art
ensure_series_placeholder_art = ensure_series_art
ensure_episode_placeholder_art = ensure_episode_still_art


def _is_valid_art_file(path: str, *, art_ctx=None) -> bool:
    if art_ctx is not None:
        abs_path = os.path.abspath(path)
        cached_ok = art_ctx.valid_art_file_cache.get(abs_path)
        if cached_ok is not None:
            art_ctx.stat_cache_hits += 1
            return cached_ok
        abs_mp = os.path.abspath(_meta_path_for_output(abs_path))
        cached_meta = art_ctx.cached_meta_by_path.get(abs_mp)
        if isinstance(cached_meta, dict):
            outputs = cached_meta.get("outputs")
            base = os.path.basename(abs_path)
            if isinstance(outputs, dict):
                for val in outputs.values():
                    fname = val.get("file") if isinstance(val, dict) else (val if isinstance(val, str) else "")
                    if str(fname or "").strip() == base:
                        art_ctx.valid_art_file_cache[abs_path] = True
                        art_ctx.stat_cache_hits += 1
                        return True
        art_ctx.disk_stat_calls += 1
        try:
            ok = os.path.isfile(abs_path) and os.path.getsize(abs_path) > 0
        except OSError:
            ok = False
        art_ctx.valid_art_file_cache[abs_path] = ok
        return ok
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def discover_local_art(media_path: str | None, *, series_folder: str | None = None) -> LocalArtPaths:
    """Return relative local art paths when files exist on disk."""
    art = LocalArtPaths()
    if media_path:
        folder = os.path.dirname(os.path.abspath(media_path))
        poster_abs = os.path.join(folder, POSTER_JPEG)
        if _is_valid_art_file(poster_abs):
            art.poster = POSTER_JPEG
        thumb_name = episode_thumb_filename(media_path)
        thumb_abs = os.path.join(folder, thumb_name)
        if _is_valid_art_file(thumb_abs):
            art.thumb = thumb_name
    if series_folder:
        series_poster = os.path.join(os.path.abspath(series_folder), POSTER_JPEG)
        if _is_valid_art_file(series_poster) and not art.poster:
            art.poster = POSTER_JPEG
    return art
