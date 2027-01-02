"""API poster overlays for opted-in real media libraries (Plex, Jellyfin, Emby)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func

from core.logger import logger
from services.real_art_server_ops import (
    fetch_server_library_item,
    fetch_thumb_token,
    fetch_thumb_token_after_poster_change,
    list_episode_stubs,
    list_season_stubs,
    normalize_server_type,
    revert_episode_thumb,
    revert_poster,
    section_provider_index,
    unique_items_for_section,
    upload_episode_thumb_jpeg,
    upload_poster_jpeg,
)
from services.real_art_metadata_cache import (
    get_or_fetch_metadata_row,
    resolve_non_arr_source_art,
    season_poster_url_from_tmdb,
)
from services.real_art_original_backup import backup_file_url, backup_matches_overlay_sha
from services.poster_layouts import parse_profile_key, pick_profile_key, profile_layout_fingerprint
from services.real_art_ratings import ensure_metadata_ratings_for_profile
from services.postgres.db import get_session
from services.postgres.models import Episode, Job, Movie, Placeholder, RealMediaArtState, Season, Series
from services.real_art_compose import (
    compose_clean_catalog_jpeg,
    compose_real_poster_jpeg_for_server_item,
    jpeg_sha256,
    resolve_real_profile,
)
from services.real_art_config import (
    REAL_POSTER_SCOPE_ARR_CATALOG,
    REAL_POSTER_SCOPE_FULL_LIBRARY,
    enabled_real_libraries,
    real_overlay_scope,
    real_overwrite_manual_posters,
    real_overlays_enabled,
)
from services.library_destinations import (
    all_placeholder_library_ids,
    all_plex_section_ids,
    normalize_dest_folder,
)

REAL_ART_REFRESH_JOB_TYPE = "real_art_refresh"
REAL_ART_REVERT_JOB_TYPE = "real_art_revert"
_REAL_ART_BATCH_SIZE = 40
REAL_ART_COLLECT_JOB_TYPE = "real_art_collect"
_REAL_ART_INDEX_PAGE_SIZE = 250
_REAL_ART_CANCEL_CHECK_EVERY = 25


def _real_art_commit_and_reset_session(session) -> None:
    """End the current transaction and clear the identity map (keep the session open)."""
    try:
        session.commit()
    except Exception:
        try:
            session.rollback()
        except Exception:
            pass
    try:
        session.expunge_all()
    except Exception:
        pass


def _real_art_release_handler_session(session) -> None:
    """Return the worker pool connection before long HTTP or image I/O (placeholder bake pattern)."""
    _real_art_commit_and_reset_session(session)
    try:
        session.close()
    except Exception:
        pass


def _maybe_pulse_real_art_collect_session(session, counter: int) -> None:
    if int(counter) % _REAL_ART_CANCEL_CHECK_EVERY != 0:
        return
    _real_art_commit_and_reset_session(session)


def _maybe_check_real_art_cancel(
    task_run_id: int | None,
    counter: int,
    session=None,
) -> None:
    if session is not None:
        _maybe_pulse_real_art_collect_session(session, counter)
    if task_run_id is None:
        return
    if int(counter) % _REAL_ART_CANCEL_CHECK_EVERY != 0:
        return
    from services.task_run_cancel import ensure_task_run_not_cancelled

    ensure_task_run_not_cancelled(int(task_run_id))


def _section_id_key(section_id: int | str) -> str:
    text = str(section_id).strip()
    if text.isdigit():
        return str(int(text))
    return text


class _StreamBatchTracker:
    __slots__ = ("next_index", "jobs")

    def __init__(self) -> None:
        self.next_index = 0
        self.jobs: list[Job] = []


def _finalize_stream_batch_tracker(tracker: _StreamBatchTracker | None) -> None:
    if tracker is None or not tracker.jobs:
        return
    from sqlalchemy.orm.attributes import flag_modified

    total = int(tracker.next_index)
    for job in tracker.jobs:
        pl = dict(job.payload or {})
        pl["batch_total"] = total
        job.payload = pl
        flag_modified(job, "payload")


def _metadata_json_for_server_compose(
    session,
    *,
    item: Any,
    meta_row: Any,
    entity_type: str,
    profile_key: str | None = None,
    metadata_json: dict[str, Any] | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    meta_json = dict(metadata_json or {})
    if meta_row and isinstance(meta_row.metadata_json, dict):
        for key, val in meta_row.metadata_json.items():
            meta_json.setdefault(key, val)
    pk = str(profile_key or "").strip() or resolve_real_profile(entity_type=entity_type)
    _media, avail, _variant = parse_profile_key(pk)
    if avail == "real":
        pk = pick_profile_key(_media, coming_soon=False, availability="real")
    return ensure_metadata_ratings_for_profile(
        session,
        item,
        meta_row,
        profile_key=pk,
        metadata_json=meta_json,
        force_refresh=force_refresh,
    )


@dataclass
class _PlayerFirstComposeResult:
    jpeg: bytes | None
    profile_key: str
    source_url: str
    fingerprint: str
    backup_path: str | None
    item: Any
    parent_show_item: Any
    skip_reason: str | None
    metadata_refresh_ok: bool = True


def _compose_player_first_overlay(
    session,
    *,
    server_type: str,
    section_id: int | str,
    rating_key: str,
    entity_type: str,
    guid_keys: list[str],
    title: str = "",
    profile_key: str | None = None,
    fingerprint_only: bool = False,
    parent_rating_key: str = "",
    show_title: str = "",
    season_number: int | None = None,
    show_item: Any = None,
    show_meta_json: dict[str, Any] | None = None,
    arr_movie: Any = None,
    arr_series: Any = None,
    arr_season: Any = None,
    arr_episode: Any = None,
    episode_number: int | None = None,
    episodes_with_files: list[Any] | None = None,
    recipe_id: int | None = None,
    overwrite_manual: bool | None = None,
    metadata_force_refresh: bool = False,
) -> _PlayerFirstComposeResult:
    """Resolve media-server primary art (TMDB fallback), then preview overlay JPEG."""
    rk = str(rating_key or "").strip()
    et = str(entity_type or "movie").strip().lower()
    st = server_type
    sid = section_id

    item = fetch_server_library_item(
        st,
        section_id=sid,
        item_id=rk,
        entity_type=et,
        guid_keys=list(guid_keys or []),
    )
    if item is None:
        return _PlayerFirstComposeResult(
            None, "", "", "", None, None, None, "server_item_metadata_unavailable", False
        )
    if et == "season" and season_number is not None:
        item.season_number = int(season_number)
    if et == "episode" and episode_number is not None:
        item.episode_number = int(episode_number)
    if et == "episode" and season_number is not None:
        item.season_number = int(season_number)
    parent_show_item = show_item
    parent_rk = str(parent_rating_key or "").strip()
    if et == "season" and parent_show_item is None and parent_rk:
        parent_show_item = fetch_server_library_item(
            st,
            section_id=sid,
            item_id=parent_rk,
            entity_type="series",
            guid_keys=list(guid_keys or []),
        )
    if et == "episode" and parent_show_item is None and parent_rk:
        parent_show_item = fetch_server_library_item(
            st,
            section_id=sid,
            item_id=parent_rk,
            entity_type="series",
            guid_keys=list(guid_keys or []),
        )
    state = _lookup_state(session, server_type=st, section_id=sid, rating_key=rk)
    block = _poster_change_block_reason(
        state,
        item.thumb_token,
        poster_locked=item.poster_locked,
        overwrite_manual=overwrite_manual,
    )
    if block:
        return _PlayerFirstComposeResult(None, "", "", "", None, item, parent_show_item, block, False)
    prior_backup = str(state.original_backup_path or "") if state else ""
    overlay_sha = str(state.uploaded_jpeg_sha256 or "").strip() if state else ""
    source_url, backup_path = resolve_non_arr_source_art(
        session,
        item,
        existing_backup_path=prior_backup or None,
        archive_poster=not fingerprint_only,
        overlay_sha256=overlay_sha or None,
        arr_movie=arr_movie,
        arr_series=arr_series,
        arr_season=arr_season,
    )
    if not source_url:
        return _PlayerFirstComposeResult(
            None, "", "", "", backup_path, item, parent_show_item, "no_poster_art_source", False
        )
    meta_source_item = (
        parent_show_item
        if et in {"season", "episode"} and parent_show_item is not None
        else item
    )
    enrich_item = parent_show_item if et == "season" and parent_show_item is not None else item
    fetch_meta = (not fingerprint_only) or bool(metadata_force_refresh)
    refresh_outcome: list[str] = []
    meta_row = get_or_fetch_metadata_row(
        session,
        meta_source_item,
        fetch_if_missing=fetch_meta,
        force_refresh=bool(metadata_force_refresh),
        refresh_outcome=refresh_outcome,
    )
    metadata_refresh_ok = (not metadata_force_refresh) or ("ok" in refresh_outcome)
    meta_json = _metadata_json_for_server_compose(
        session,
        item=enrich_item,
        meta_row=meta_row,
        entity_type=et,
        profile_key=profile_key,
        metadata_json=dict(show_meta_json or {}),
        force_refresh=bool(metadata_force_refresh),
    )
    display_title = show_title or title or str(item.title or "")
    profile_override = None
    if recipe_id is not None:
        try:
            from services.overlay_recipes import get_recipe, profile_body_for_recipe, recipe_profile_key

            recipe = get_recipe(int(recipe_id))
            if recipe is not None:
                profile_override = profile_body_for_recipe(recipe)
                if not profile_key:
                    profile_key = recipe_profile_key(recipe)
        except Exception:
            profile_override = None
    jpeg, pk, src, _tok, fp = compose_real_poster_jpeg_for_server_item(
        entity_type=et,
        source_url=source_url,
        title=display_title,
        profile_key=profile_key,
        server_item=item,
        parent_show_item=parent_show_item,
        season_number=season_number,
        metadata_json=meta_json,
        render_jpeg=not fingerprint_only,
        arr_movie=arr_movie,
        arr_series=arr_series,
        arr_season=arr_season,
        arr_episode=arr_episode,
        episode_number=episode_number,
        episodes_with_files=episodes_with_files,
        profile_override=profile_override,
    )
    if not str(src or "").strip():
        return _PlayerFirstComposeResult(
            None,
            pk,
            src,
            fp,
            backup_path,
            item,
            parent_show_item,
            "compose_failed_no_poster_art",
            metadata_refresh_ok,
        )
    if not fingerprint_only and jpeg is None:
        return _PlayerFirstComposeResult(
            None,
            pk,
            src,
            fp,
            backup_path,
            item,
            parent_show_item,
            "compose_failed_no_poster_art",
            metadata_refresh_ok,
        )
    return _PlayerFirstComposeResult(
        jpeg, pk, src, fp, backup_path, item, parent_show_item, None, metadata_refresh_ok
    )


def _target_dict(
    *,
    server_type: str,
    section_id: int | str,
    rating_key: str,
    entity_type: str,
    entity_id: int,
    profile_key: str,
    coming_soon_label: str | None = None,
    recipe_id: int | None = None,
    overwrite_manual: bool | None = None,
) -> dict[str, Any]:
    sid = int(section_id) if str(section_id).isdigit() else section_id
    out: dict[str, Any] = {
        "server_type": normalize_server_type(server_type),
        "section_id": sid,
        "rating_key": str(rating_key),
        "entity_type": str(entity_type),
        "entity_id": int(entity_id),
        "profile_key": str(profile_key),
        "coming_soon_label": str(coming_soon_label or "").strip() or None,
    }
    if recipe_id is not None:
        out["recipe_id"] = int(recipe_id)
    if overwrite_manual is not None:
        out["overwrite_manual"] = bool(overwrite_manual)
    return out


def _real_recipe_attachment_from_row(row: dict[str, Any]) -> dict[str, Any]:
    pk = str(row.get("profile_key") or "")
    if pk:
        media, _availability, variant = parse_profile_key(pk)
    else:
        media = str(row.get("media_type") or "movie")
        variant = str(row.get("variant") or "default")
    rid = row.get("recipe_id")
    try:
        recipe_id = int(rid) if rid is not None else None
    except (TypeError, ValueError):
        recipe_id = None
    return {
        "recipe_id": recipe_id,
        "profile_key": pk,
        "media_type": str(media or "movie").strip().lower(),
        "variant": str(variant or "default").strip().lower(),
        "overwrite_manual": bool(row.get("overwrite_manual")),
        "include_seasons": bool(row.get("include_seasons")),
    }


def _pick_real_recipe_attachment(
    attachments: list[dict[str, Any]],
    *,
    media_type: str,
    coming_soon: bool = False,
) -> dict[str, Any] | None:
    """Choose the overlay recipe slot for a title (default vs coming soon, movie vs tv)."""
    want_variant = "coming_soon" if coming_soon else "default"
    media = str(media_type or "").strip().lower()
    pool = [a for a in attachments if str(a.get("media_type") or "").strip().lower() == media]
    if not pool:
        pool = list(attachments)
    for att in pool:
        if str(att.get("variant") or "default").strip().lower() == want_variant:
            return att
    for att in pool:
        if str(att.get("variant") or "default").strip().lower() == "default":
            return att
    return pool[0] if pool else None


@dataclass(frozen=True)
class _RealLibRecipeCtx:
    recipe_id: int | None
    overwrite_manual: bool | None
    profile_key: str
    variants: frozenset[str]


def _real_lib_recipe_context(
    lib: dict[str, Any],
    *,
    media_type: str,
    coming_soon: bool = False,
) -> _RealLibRecipeCtx:
    attachments = lib.get("recipe_attachments")
    if isinstance(attachments, list) and attachments:
        picked = _pick_real_recipe_attachment(
            attachments, media_type=media_type, coming_soon=coming_soon
        )
        att = picked or _real_recipe_attachment_from_row(lib)
    else:
        att = _real_recipe_attachment_from_row(lib)
    pk = str(att.get("profile_key") or lib.get("profile_key") or "")
    variant = parse_profile_variant(pk)
    rid = att.get("recipe_id")
    if rid is None:
        rid = lib.get("recipe_id")
    try:
        recipe_id = int(rid) if rid is not None else None
    except (TypeError, ValueError):
        recipe_id = None
    ow = att.get("overwrite_manual")
    if ow is not None:
        overwrite_manual = bool(ow)
    else:
        lib_ow = lib.get("overwrite_manual")
        overwrite_manual = bool(lib_ow) if lib_ow is not None else None
    return _RealLibRecipeCtx(
        recipe_id=recipe_id,
        overwrite_manual=overwrite_manual,
        profile_key=pk,
        variants=frozenset({variant}),
    )


def _merge_real_library_attachments(libraries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One library scan per section; keep every attached overlay recipe."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    for row in libraries:
        st = normalize_server_type(str(row.get("server_type") or "plex"))
        sid_key = _section_id_key(row.get("section_id"))
        key = (st, sid_key)
        att = _real_recipe_attachment_from_row(row)
        if key not in merged:
            base = dict(row)
            base["recipe_attachments"] = [att]
            if att.get("recipe_id") is not None:
                base["recipe_id"] = att["recipe_id"]
            merged[key] = base
            order.append(key)
            continue
        base = merged[key]
        base.setdefault("recipe_attachments", [])
        base["recipe_attachments"].append(att)
        base["include_seasons"] = bool(base.get("include_seasons")) or bool(row.get("include_seasons"))
        if row.get("overwrite_manual"):
            base["overwrite_manual"] = True
    return [merged[k] for k in order]


def _lookup_state(
    session,
    *,
    server_type: str,
    section_id: int | str,
    rating_key: str,
) -> RealMediaArtState | None:
    st = normalize_server_type(server_type)
    return (
        session.query(RealMediaArtState)
        .filter(
            RealMediaArtState.server_type == st,
            RealMediaArtState.section_id == _section_id_key(section_id),
            RealMediaArtState.server_item_id == str(rating_key),
        )
        .first()
    )


def _upsert_state(
    session,
    *,
    server_type: str,
    section_id: int | str,
    rating_key: str,
    entity_type: str,
    entity_id: int,
    profile_key: str,
    layout_hash: str,
    source_art_url: str,
    desired_fingerprint: str,
    uploaded_jpeg_sha256: str | None,
    uploaded_thumb_token: str | None,
    status: str,
    last_error: str | None = None,
    original_backup_path: str | None = None,
    recipe_id: int | None = None,
) -> None:
    st = normalize_server_type(server_type)
    row = _lookup_state(session, server_type=st, section_id=section_id, rating_key=rating_key)
    if row is None:
        row = RealMediaArtState(
            server_type=st,
            section_id=_section_id_key(section_id),
            server_item_id=str(rating_key),
            entity_type=str(entity_type),
            entity_id=int(entity_id),
        )
        session.add(row)
    row.profile_key = str(profile_key)
    row.layout_hash = str(layout_hash)
    row.source_art_url = str(source_art_url or "")[:2048] or None
    row.desired_fingerprint = str(desired_fingerprint)
    row.uploaded_jpeg_sha256 = str(uploaded_jpeg_sha256 or "") or None
    row.uploaded_thumb_token = str(uploaded_thumb_token or "")[:512] or None
    row.status = str(status)
    if last_error is not None or str(status) in {"applied", "reverted"}:
        row.last_error = str(last_error or "")[:1024] or None
    if original_backup_path is not None:
        row.original_backup_path = str(original_backup_path or "")[:1024] or None
    if recipe_id is not None:
        row.recipe_id = int(recipe_id)
    row.updated_at = func.now()
    session.add(row)


def _mark_overlay_state_retry_after_partial_revert(
    session,
    *,
    server_type: str,
    section_id: int | str,
    rating_key: str,
    last_error: str,
) -> None:
    """Clear applied fingerprint after a weak revert so apply/revert can run again."""
    row = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rating_key)
    if row is None:
        return
    row.desired_fingerprint = ""
    row.uploaded_thumb_token = None
    row.last_error = str(last_error or "")[:1024] or None
    row.status = "needs_retry"
    row.updated_at = func.now()
    session.add(row)


def _record_apply_failure(
    session,
    *,
    server_type: str,
    section_id: int | str,
    rating_key: str,
    entity_type: str,
    entity_id: int,
    last_error: str,
    profile_key: str = "",
    desired_fingerprint: str = "",
) -> None:
    row = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rating_key)
    pk = str(profile_key or (row.profile_key if row else "") or resolve_real_profile(entity_type=entity_type))
    fp = str(desired_fingerprint or (row.desired_fingerprint if row else "") or "")
    prior_sha = str(row.uploaded_jpeg_sha256 or "").strip() or None if row else None
    prior_backup = str(row.original_backup_path or "").strip() or None if row else None
    _upsert_state(
        session,
        server_type=server_type,
        section_id=section_id,
        rating_key=rating_key,
        entity_type=entity_type,
        entity_id=int(entity_id),
        profile_key=pk,
        layout_hash=profile_layout_fingerprint(pk),
        source_art_url=str(row.source_art_url or "") if row else "",
        desired_fingerprint=fp,
        uploaded_jpeg_sha256=prior_sha,
        uploaded_thumb_token=None,
        status="failed",
        last_error=last_error,
        original_backup_path=prior_backup,
    )


def _guid_keys_by_rating_key(
    server_type: str,
    section_id: int | str,
    *,
    library_kind: str,
) -> dict[str, list[str]]:
    st = normalize_server_type(server_type)
    stype = "movie" if str(library_kind or "").strip().lower() == "movie" else "show"
    try:
        index = section_provider_index(st, section_id, "movie" if stype == "movie" else "show")
        unique = unique_items_for_section(st, index)
    except Exception:
        return {}
    out: dict[str, list[str]] = {}
    for rk, hit in unique.items():
        keys = list(hit.get("guid_keys") or [])
        if keys:
            out[str(rk)] = keys
    return out


def _publish_real_art_batch_live(
    task_run_id: int,
    *,
    batch_index: int,
    done: int,
    total: int,
    status: str,
    label: str | None = None,
    phase: str | None = None,
    recipe_id: int | None = None,
) -> None:
    try:
        from services.task_live_progress import publish_real_art_live
        from services.task_run_history import mutate_task_run_summary

        snap: dict[str, Any] = {}

        def _read(summary: dict[str, Any]) -> dict[str, Any]:
            nonlocal snap
            snap = dict(summary)
            return summary

        mutate_task_run_summary(int(task_run_id), _read)
        ra = snap.get("real_art") if isinstance(snap.get("real_art"), dict) else {}
        reverting = str(ra.get("mode") or "").strip().lower() == "revert"
        phase_out = str(phase or "").strip().lower() or ("reverting" if reverting else "uploading")
        batch: dict[str, Any] = {
            "index": int(batch_index),
            "done": max(0, int(done)),
            "total": max(0, int(total)),
            "status": str(status or "working").strip().lower(),
        }
        if recipe_id is not None:
            batch["recipe_id"] = int(recipe_id)
        if label:
            batch["label"] = str(label).strip()
        publish_real_art_live(
            int(task_run_id),
            recipe_id=recipe_id,
            **_real_art_live_publish_kwargs(ra, phase=phase_out),
            active_batch=batch,
        )
    except Exception as exc:
        logger.debug(f"Real art batch live publish skipped: {exc}", extra={"emoji_type": "debug"})


def _publish_real_art_live_from_task_summary(
    session,
    task_run_id: int,
    *,
    recipe_id: int | None = None,
    phase: str | None = None,
    active_batch: dict[str, Any] | None = None,
    replace_active_units: bool = False,
) -> None:
    from services.task_live_progress import publish_real_art_live
    from services.task_run_history import mutate_task_run_summary

    snap: dict[str, Any] = {}

    def _read(summary: dict[str, Any]) -> dict[str, Any]:
        nonlocal snap
        snap = dict(summary)
        return summary

    try:
        mutate_task_run_summary(int(task_run_id), _read)
    except Exception as exc:
        logger.warning(f"Real art live summary read failed task_run_id={task_run_id}: {exc}")
        return
    try:
        from services.overlay_sync_live import is_overlay_sync_task, publish_overlay_sync_live

        if is_overlay_sync_task(int(task_run_id)):
            publish_overlay_sync_live(int(task_run_id))
            return
    except Exception as exc:
        logger.debug(f"overlay sync real art live publish skipped: {exc}", extra={"emoji_type": "debug"})
    ra = snap.get("real_art") if isinstance(snap.get("real_art"), dict) else {}
    reverting = str(ra.get("mode") or "").strip().lower() == "revert"
    phase_out = str(phase or "").strip().lower() or ("reverting" if reverting else "uploading")
    try:
        publish_real_art_live(
            int(task_run_id),
            recipe_id=recipe_id,
            **_real_art_live_publish_kwargs(ra, phase=phase_out),
            active_batch=active_batch,
            replace_active_units=replace_active_units,
        )
    except Exception as exc:
        logger.warning(f"Real art live publish failed task_run_id={task_run_id}: {exc}")


def _series_episodes_with_files(session, series_id: int) -> list[Episode]:
    return (
        session.query(Episode)
        .join(Season, Season.id == Episode.season_id)
        .filter(
            Season.series_id == int(series_id),
            Episode.has_file == True,  # noqa: E712
            Episode.is_deleted == False,  # noqa: E712
        )
        .all()
    )


def _episode_file_map(session, series_id: int) -> dict[tuple[int, int], Episode]:
    eps = _series_episodes_with_files(session, int(series_id))
    if not eps:
        return {}
    season_ids = {int(e.season_id) for e in eps}
    seasons = session.query(Season).filter(Season.id.in_(list(season_ids))).all()
    sn_by_id = {int(s.id): int(s.season_number) for s in seasons}
    out: dict[tuple[int, int], Episode] = {}
    for ep in eps:
        sn = sn_by_id.get(int(ep.season_id))
        if sn is None:
            continue
        out[(int(sn), int(ep.episode_number))] = ep
    return out


def _has_episode_recipe_attachment(lib: dict[str, Any]) -> bool:
    attachments = lib.get("recipe_attachments")
    if isinstance(attachments, list):
        for row in attachments:
            if str(row.get("media_type") or "").strip().lower() == "episode":
                return True
    return str(lib.get("media_type") or "").strip().lower() == "episode"


def _episode_recipe_context(lib: dict[str, Any]) -> _RealLibRecipeCtx | None:
    if not _has_episode_recipe_attachment(lib):
        return None
    attachments = lib.get("recipe_attachments")
    if isinstance(attachments, list) and attachments:
        picked = _pick_real_recipe_attachment(attachments, media_type="episode")
        if picked is not None:
            att = picked
        else:
            return None
    else:
        att = _real_recipe_attachment_from_row(lib)
        if str(att.get("media_type") or "").strip().lower() != "episode":
            return None
    pk = str(att.get("profile_key") or lib.get("profile_key") or "")
    variant = parse_profile_variant(pk)
    rid = att.get("recipe_id")
    if rid is None:
        rid = lib.get("recipe_id")
    try:
        recipe_id = int(rid) if rid is not None else None
    except (TypeError, ValueError):
        recipe_id = None
    ow = att.get("overwrite_manual")
    if ow is not None:
        overwrite_manual = bool(ow)
    else:
        lib_ow = lib.get("overwrite_manual")
        overwrite_manual = bool(lib_ow) if lib_ow is not None else None
    return _RealLibRecipeCtx(
        recipe_id=recipe_id,
        overwrite_manual=overwrite_manual,
        profile_key=pk,
        variants=frozenset({variant}),
    )


def _poster_change_block_reason(
    state: RealMediaArtState | None,
    current_thumb: str | None,
    *,
    poster_locked: bool = False,
    overwrite_manual: bool | None = None,
) -> str | None:
    if overwrite_manual if overwrite_manual is not None else real_overwrite_manual_posters():
        return None
    if state is None:
        if poster_locked:
            return "preexisting_locked_poster"
        return None
    if not state.uploaded_thumb_token:
        return None
    prev = str(state.uploaded_thumb_token or "").strip()
    cur = str(current_thumb or "").strip()
    if not prev or not cur:
        return None
    if prev != cur and str(state.status or "") in {"applied", "needs_retry"}:
        return "manual_plex_poster_changed"
    return None


def _should_skip_manual_change(
    state: RealMediaArtState | None,
    current_thumb: str | None,
    *,
    poster_locked: bool = False,
) -> bool:
    return _poster_change_block_reason(state, current_thumb, poster_locked=poster_locked) is not None


def _record_real_art_collect_stat(collect_stats: dict[str, int] | None, *, decision: str, reason: str) -> None:
    if collect_stats is None:
        return
    collect_stats["scanned"] = int(collect_stats.get("scanned") or 0) + 1
    if str(decision or "").lower() == "queue":
        collect_stats["queued"] = int(collect_stats.get("queued") or 0) + 1
    elif str(reason or "").startswith("unchanged_fingerprint"):
        collect_stats["unchanged"] = int(collect_stats.get("unchanged") or 0) + 1
    else:
        collect_stats["skipped_other"] = int(collect_stats.get("skipped_other") or 0) + 1


def _real_art_scan_live_fields(ra: dict[str, Any]) -> dict[str, int]:
    scanned = int(ra.get("scanned") or 0)
    return {
        "scanned": scanned,
        "scan_total": int(ra.get("scan_total") or 0) or scanned,
        "scan_unchanged": int(ra.get("unchanged") or 0),
        "scan_skipped": int(ra.get("skipped_other") or 0),
    }


def _real_art_live_publish_kwargs(ra: dict[str, Any], *, phase: str) -> dict[str, Any]:
    """Keyword args for ``publish_real_art_live`` from a ``summary.real_art`` block."""
    reverting = str(ra.get("mode") or "").strip().lower() == "revert"
    kwargs: dict[str, Any] = {
        "phase": phase,
        "queued": int(ra.get("queued") or 0),
        "batches_done": int(ra.get("batches_done") or 0),
        "batches_total": int(ra.get("batches_total") or ra.get("jobs_created") or 0),
        "applied": int(ra.get("applied") or 0),
        "skipped": int(ra.get("skipped") or 0),
        "failed": int(ra.get("failed") or 0),
        "reverted": int(ra.get("reverted") or 0),
    }
    if not reverting:
        kwargs.update(_real_art_scan_live_fields(ra))
    return kwargs


def _sync_real_art_jobs_created_summary(task_run_id: int, jobs_created: int) -> None:
    if jobs_created <= 0:
        return
    try:
        from services.task_run_history import mutate_task_run_summary

        def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
            block = summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}
            block["jobs_created"] = int(jobs_created)
            block["batches_total"] = int(jobs_created)
            block.setdefault("mode", "apply")
            summary["real_art"] = block
            return summary

        mutate_task_run_summary(int(task_run_id), _mutator)
    except Exception as exc:
        logger.debug(f"Real art jobs_created summary sync skipped: {exc}", extra={"emoji_type": "debug"})


def _publish_real_art_scan_live(
    task_run_id: int | None,
    collect_stats: dict[str, int] | None,
    *,
    jobs_created: int = 0,
    recipe_id: int | None = None,
) -> None:
    if task_run_id is None:
        return
    try:
        from services.task_live_progress import publish_real_art_live

        scanned = 0
        queued = 0
        scan_total = 0
        scan_unchanged = 0
        scan_skipped = 0
        if collect_stats is not None:
            scanned = int(collect_stats.get("scanned") or 0)
            scan_total = int(collect_stats.get("scan_total") or 0) or scanned
            queued = int(collect_stats.get("queued") or 0)
            scan_unchanged = int(collect_stats.get("unchanged") or 0)
            scan_skipped = int(collect_stats.get("skipped_other") or 0)
            if recipe_id is None and collect_stats.get("_overlay_recipe_id") is not None:
                try:
                    recipe_id = int(collect_stats["_overlay_recipe_id"])
                except (TypeError, ValueError):
                    recipe_id = None
        jc = max(0, int(jobs_created))
        publish_real_art_live(
            int(task_run_id),
            recipe_id=recipe_id,
            phase="scanning",
            scanned=scanned,
            queued=queued,
            scan_total=scan_total,
            scan_unchanged=scan_unchanged,
            scan_skipped=scan_skipped,
            batches_total=jc,
            batches_done=0,
        )
    except Exception as exc:
        logger.debug(f"Real art scan live publish skipped: {exc}", extra={"emoji_type": "debug"})


def _publish_real_art_upload_tick(
    session,
    task_run_id: int,
    *,
    batch_stats: dict[str, Any],
    batch_index: int,
    item_done: int,
    item_total: int,
    batch_label: str,
    recipe_id: int | None = None,
) -> None:
    from services.postgres.models import ScheduledTaskRun
    from services.task_live_progress import publish_real_art_live

    row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == int(task_run_id)).first()
    summary = row.summary if row and isinstance(row.summary, dict) else {}
    ra = summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}
    applied = int(ra.get("applied") or 0) + int(batch_stats.get("applied") or 0)
    skipped = int(ra.get("skipped") or 0) + int(batch_stats.get("skipped") or 0)
    failed = int(ra.get("failed") or 0) + int(batch_stats.get("failed") or 0)
    reverted = int(ra.get("reverted") or 0) + int(batch_stats.get("reverted") or 0)
    reverting = str(ra.get("mode") or "").strip().lower() == "revert"
    batches_done = int(ra.get("batches_done") or 0)
    batches_total = int(ra.get("batches_total") or ra.get("jobs_created") or 0)
    active_batch: dict[str, Any] = {
        "index": int(batch_index),
        "done": int(item_done),
        "total": max(1, int(item_total)),
        "status": "working",
        "label": batch_label or f"Batch {batch_index + 1}",
    }
    if recipe_id is not None:
        active_batch["recipe_id"] = int(recipe_id)
    publish_real_art_live(
        int(task_run_id),
        recipe_id=recipe_id,
        phase="reverting" if reverting else "uploading",
        scanned=int(ra.get("scanned") or 0),
        queued=int(ra.get("queued") or 0),
        scan_total=int(ra.get("scan_total") or 0) or int(ra.get("scanned") or 0),
        scan_unchanged=int(ra.get("unchanged") or 0),
        scan_skipped=int(ra.get("skipped_other") or 0),
        batches_done=batches_done,
        batches_total=batches_total,
        applied=applied,
        skipped=skipped,
        failed=failed,
        reverted=reverted,
        active_batch=active_batch,
    )


def _real_art_log_item(
    *,
    phase: str,
    section_id: int,
    section_title: str,
    entity_type: str,
    title: str,
    rating_key: str | None,
    decision: str,
    reason: str,
    collect_stats: dict[str, int] | None = None,
) -> None:
    if phase == "collect":
        _record_real_art_collect_stat(collect_stats, decision=decision, reason=reason)
    logger.debug(
        f"Real art {phase}: section={section_id} ({section_title}) "
        f'{entity_type} "{title}" rating_key={rating_key or "-"} -> {decision} ({reason})',
        extra={"emoji_type": "refresh"},
    )


def _arr_movie_for_guid(session, guid_key: str) -> Movie | None:
    if guid_key.startswith("tmdb:"):
        try:
            tmdb = int(guid_key.split(":", 1)[1])
        except (TypeError, ValueError):
            return None
        if tmdb < 1:
            return None
        return session.query(Movie).filter(Movie.tmdbid == tmdb).first()
    if guid_key.startswith("imdb:"):
        imdb = str(guid_key.split(":", 1)[1] or "").strip()
        if not imdb:
            return None
        return session.query(Movie).filter(Movie.imdbid == imdb).first()
    return None


def _arr_series_for_guid(session, guid_key: str) -> Series | None:
    try:
        prefix, raw = guid_key.split(":", 1)
        pid = int(raw)
    except (TypeError, ValueError):
        return None
    if pid < 1:
        return None
    if prefix == "tvdb":
        return session.query(Series).filter(Series.tvdbid == pid).first()
    if prefix == "tmdb":
        return session.query(Series).filter(Series.sonarr_tmdbid == pid).first()
    return None


def _unchanged_real_art_state(
    state: RealMediaArtState | None,
    *,
    fingerprint: str,
    jpeg: bytes | None,
    fingerprint_only: bool,
) -> bool:
    if state is None:
        return False
    if str(state.desired_fingerprint or "") != str(fingerprint or ""):
        return False
    if fingerprint_only:
        return True
    digest = jpeg_sha256(jpeg)
    return bool(digest) and str(state.uploaded_jpeg_sha256 or "") == digest


def _slide_unchanged_metadata_recheck(
    session,
    *,
    state: RealMediaArtState | None,
    entity: Any | None,
    fingerprint_only: bool,
    metadata_force_refresh: bool,
    metadata_refresh_ok: bool,
    skip_reason: str | None,
) -> bool:
    from services.overlay_metadata_recheck import real_art_state_needs_metadata_recheck, slide_real_art_content_checked

    if not metadata_force_refresh:
        return False
    if not metadata_refresh_ok:
        return False
    if skip_reason:
        return False
    if state is None:
        return False
    if not real_art_state_needs_metadata_recheck(state, entity=entity):
        return False
    slide_real_art_content_checked(session, state, entity=entity)
    return True


def _is_configured_placeholder_library(server_type: str, section_id: int | str) -> bool:
    st = normalize_server_type(server_type)
    configured = all_placeholder_library_ids(st)
    if not configured:
        return False
    if st == "plex":
        try:
            return int(section_id) in configured  # type: ignore[operator]
        except (TypeError, ValueError):
            return False
    sid = str(section_id).strip().lower()
    return sid in {str(x).strip().lower() for x in configured}  # type: ignore[union-attr]


def _load_placeholder_path_keys(session) -> frozenset[str]:
    from services.source_of_truth.filesystem import _placeholder_row_eligible_for_fs_refresh

    keys: set[str] = set()
    for row in session.query(Placeholder).all():
        if not _placeholder_row_eligible_for_fs_refresh(session, row):
            continue
        norm = normalize_dest_folder(row.path).lower()
        if norm:
            keys.add(norm)
    return frozenset(keys)


def _server_item_blocked_as_placeholder(
    hit: dict[str, Any],
    *,
    placeholder_path_keys: frozenset[str],
) -> bool:
    from services.source_of_truth.filesystem import is_path_under_configured_roots

    path = str(hit.get("path") or "").strip()
    if not path:
        return False
    if is_path_under_configured_roots(path):
        return True
    norm = normalize_dest_folder(path).lower()
    return bool(norm and norm in placeholder_path_keys)


def _decide_movie_target(
    session,
    *,
    server_type: str,
    section_id: int | str,
    movie: Movie,
    hit: dict[str, Any],
    variants: set[str],
    scope: str = REAL_POSTER_SCOPE_ARR_CATALOG,
    fingerprint_only: bool = False,
    placeholder_path_keys: frozenset[str] | None = None,
    recipe_id: int | None = None,
    overwrite_manual: bool | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Return target to upload, or (None, skip_reason)."""
    if _is_configured_placeholder_library(server_type, section_id):
        return None, "placeholder_section_blocked"
    if _server_item_blocked_as_placeholder(hit, placeholder_path_keys=placeholder_path_keys or frozenset()):
        return None, "placeholder_item_blocked"
    title = str(getattr(movie, "title", "") or f"movie_id={movie.id}")
    rk = str(hit.get("rating_key") or "")
    if getattr(movie, "is_deleted", False):
        return None, "arr_title_deleted"
    if not getattr(movie, "has_file", False) and scope != REAL_POSTER_SCOPE_FULL_LIBRARY:
        return None, "arr_no_file_on_disk"
    guid_keys = list(hit.get("guid_keys") or [])
    state_pre = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rk)
    from services.overlay_metadata_recheck import real_art_state_needs_metadata_recheck

    metadata_force_refresh = real_art_state_needs_metadata_recheck(state_pre, entity=movie)
    composed = _compose_player_first_overlay(
        session,
        server_type=server_type,
        section_id=section_id,
        rating_key=rk,
        entity_type="movie",
        guid_keys=guid_keys,
        title=title,
        fingerprint_only=fingerprint_only,
        arr_movie=movie,
        recipe_id=recipe_id,
        overwrite_manual=overwrite_manual,
        metadata_force_refresh=metadata_force_refresh,
    )
    if composed.skip_reason:
        return None, composed.skip_reason
    state = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rk)
    if _unchanged_real_art_state(
        state,
        fingerprint=composed.fingerprint,
        jpeg=composed.jpeg,
        fingerprint_only=fingerprint_only,
    ):
        if _slide_unchanged_metadata_recheck(
            session,
            state=state,
            entity=movie,
            fingerprint_only=fingerprint_only,
            metadata_force_refresh=metadata_force_refresh,
            metadata_refresh_ok=composed.metadata_refresh_ok,
            skip_reason=None,
        ):
            return None, "unchanged_fingerprint_recheck_slid"
        return None, "unchanged_fingerprint" if fingerprint_only else "unchanged_fingerprint_and_jpeg"
    pk = composed.profile_key
    if parse_profile_variant(pk) not in variants:
        return None, "profile_variant_not_in_scope"
    return (
        {
            **_target_dict(
                server_type=server_type,
                section_id=section_id,
                rating_key=rk,
                entity_type="movie",
                entity_id=int(movie.id),
                profile_key=pk,
                recipe_id=recipe_id,
                overwrite_manual=overwrite_manual,
            ),
            "title": title,
            "source_mode": "arr",
            "source_art_url": composed.source_url,
            "guid_keys": guid_keys,
            "original_backup_path": composed.backup_path,
        },
        "queued_for_upload",
    )


def _decide_series_target(
    session,
    *,
    server_type: str,
    section_id: int | str,
    series: Series,
    hit: dict[str, Any],
    variants: set[str],
    scope: str = REAL_POSTER_SCOPE_ARR_CATALOG,
    fingerprint_only: bool = False,
    placeholder_path_keys: frozenset[str] | None = None,
    recipe_id: int | None = None,
    overwrite_manual: bool | None = None,
) -> tuple[dict[str, Any] | None, str]:
    if _is_configured_placeholder_library(server_type, section_id):
        return None, "placeholder_section_blocked"
    if _server_item_blocked_as_placeholder(hit, placeholder_path_keys=placeholder_path_keys or frozenset()):
        return None, "placeholder_item_blocked"
    title = str(getattr(series, "title", "") or f"series_id={series.id}")
    rk = str(hit.get("rating_key") or "")
    if getattr(series, "is_deleted", False):
        return None, "arr_title_deleted"
    if not getattr(series, "has_files", False) and scope != REAL_POSTER_SCOPE_FULL_LIBRARY:
        return None, "arr_no_episode_files"
    eps = _series_episodes_with_files(session, int(series.id))
    guid_keys = list(hit.get("guid_keys") or [])
    state_pre = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rk)
    from services.overlay_metadata_recheck import real_art_state_needs_metadata_recheck

    metadata_force_refresh = real_art_state_needs_metadata_recheck(state_pre, entity=series)
    composed = _compose_player_first_overlay(
        session,
        server_type=server_type,
        section_id=section_id,
        rating_key=rk,
        entity_type="series",
        guid_keys=guid_keys,
        title=title,
        fingerprint_only=fingerprint_only,
        arr_series=series,
        episodes_with_files=eps,
        recipe_id=recipe_id,
        overwrite_manual=overwrite_manual,
        metadata_force_refresh=metadata_force_refresh,
    )
    if composed.skip_reason:
        return None, composed.skip_reason
    state = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rk)
    if _unchanged_real_art_state(
        state,
        fingerprint=composed.fingerprint,
        jpeg=composed.jpeg,
        fingerprint_only=fingerprint_only,
    ):
        if _slide_unchanged_metadata_recheck(
            session,
            state=state,
            entity=series,
            fingerprint_only=fingerprint_only,
            metadata_force_refresh=metadata_force_refresh,
            metadata_refresh_ok=composed.metadata_refresh_ok,
            skip_reason=None,
        ):
            return None, "unchanged_fingerprint_recheck_slid"
        return None, "unchanged_fingerprint" if fingerprint_only else "unchanged_fingerprint_and_jpeg"
    pk = composed.profile_key
    if parse_profile_variant(pk) not in variants:
        return None, "profile_variant_not_in_scope"
    return (
        {
            **_target_dict(
                server_type=server_type,
                section_id=section_id,
                rating_key=rk,
                entity_type="series",
                entity_id=int(series.id),
                profile_key=pk,
                recipe_id=recipe_id,
                overwrite_manual=overwrite_manual,
            ),
            "title": title,
            "source_mode": "arr",
            "source_art_url": composed.source_url,
            "guid_keys": guid_keys,
            "original_backup_path": composed.backup_path,
        },
        "queued_for_upload",
    )


def _decide_server_library_target(
    session,
    *,
    server_type: str,
    section_id: int | str,
    hit: dict[str, Any],
    guid_keys: list[str],
    variants: set[str],
    entity_type: str,
    fingerprint_only: bool = False,
    placeholder_path_keys: frozenset[str] | None = None,
    recipe_id: int | None = None,
    overwrite_manual: bool | None = None,
) -> tuple[dict[str, Any] | None, str]:
    if _is_configured_placeholder_library(server_type, section_id):
        return None, "placeholder_section_blocked"
    if _server_item_blocked_as_placeholder(hit, placeholder_path_keys=placeholder_path_keys or frozenset()):
        return None, "placeholder_item_blocked"
    rk = str(hit.get("rating_key") or "")
    state_pre = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rk)
    from services.overlay_metadata_recheck import real_art_state_needs_metadata_recheck

    metadata_force_refresh = real_art_state_needs_metadata_recheck(state_pre, entity=None)
    composed = _compose_player_first_overlay(
        session,
        server_type=server_type,
        section_id=section_id,
        rating_key=rk,
        entity_type=entity_type,
        guid_keys=list(guid_keys or []),
        title=str(hit.get("title") or ""),
        fingerprint_only=fingerprint_only,
        recipe_id=recipe_id,
        overwrite_manual=overwrite_manual,
        metadata_force_refresh=metadata_force_refresh,
    )
    if composed.skip_reason:
        return None, composed.skip_reason
    state = _lookup_state(session, server_type=server_type, section_id=section_id, rating_key=rk)
    if _unchanged_real_art_state(
        state,
        fingerprint=composed.fingerprint,
        jpeg=composed.jpeg,
        fingerprint_only=fingerprint_only,
    ):
        if _slide_unchanged_metadata_recheck(
            session,
            state=state,
            entity=None,
            fingerprint_only=fingerprint_only,
            metadata_force_refresh=metadata_force_refresh,
            metadata_refresh_ok=composed.metadata_refresh_ok,
            skip_reason=None,
        ):
            return None, "unchanged_fingerprint_recheck_slid"
        return None, "unchanged_fingerprint" if fingerprint_only else "unchanged_fingerprint_and_jpeg"
    pk = composed.profile_key
    if parse_profile_variant(pk) not in variants:
        return None, "profile_variant_not_in_scope"
    item = composed.item
    return (
        {
            **_target_dict(
                server_type=server_type,
                section_id=section_id,
                rating_key=rk,
                entity_type=entity_type,
                entity_id=0,
                profile_key=pk,
                recipe_id=recipe_id,
                overwrite_manual=overwrite_manual,
            ),
            "title": item.title if item is not None else str(hit.get("title") or rk),
            "source_mode": "server",
            "source_art_url": composed.source_url,
            "guid_keys": list(guid_keys),
            "original_backup_path": composed.backup_path,
        },
        "queued_for_upload",
    )


def _arr_row_for_guid_keys(
    session,
    *,
    section_type: str,
    guid_keys: list[str],
) -> Movie | Series | None:
    for guid_key in guid_keys:
        if section_type == "movie":
            row = _arr_movie_for_guid(session, guid_key)
            if row is not None:
                return row
        else:
            row = _arr_series_for_guid(session, guid_key)
            if row is not None:
                return row
    return None


def _collect_season_targets_for_series(
    session,
    *,
    lib: dict[str, Any],
    sid: int | str,
    section_title: str,
    series: Series,
    rk: str,
    title: str,
    guid_keys: list[str],
    variants: set[str],
    targets: list[dict[str, Any]],
    queued_rks: set[str],
    fingerprint_only: bool = False,
    pending_batch: list[dict[str, Any]] | None = None,
    on_batch=None,
    task_run_id: int | None = None,
    source: str = "manual",
    jobs_created: list[int] | None = None,
    stream_batches: bool = False,
    queued_total: list[int] | None = None,
    collect_stats: dict[str, int] | None = None,
    stream_batch_tracker: _StreamBatchTracker | None = None,
    scanned_rks: set[str] | None = None,
) -> None:
    pending_batch = pending_batch if pending_batch is not None else []
    jobs_created = jobs_created if jobs_created is not None else [0]
    scan_seen = scanned_rks if scanned_rks is not None else set()
    if not lib.get("include_seasons"):
        return
    server_type = str(lib.get("server_type") or "plex")
    recipe_ctx = _real_lib_recipe_context(lib, media_type="tv")
    lib_recipe_id = recipe_ctx.recipe_id
    lib_overwrite = recipe_ctx.overwrite_manual
    season_variants = set(recipe_ctx.variants)
    eps = _series_episodes_with_files(session, int(series.id))
    show_item = fetch_server_library_item(
        server_type,
        section_id=sid,
        item_id=rk,
        entity_type="series",
        guid_keys=list(guid_keys or []),
    )
    show_meta_row = get_or_fetch_metadata_row(session, show_item) if show_item is not None else None
    show_meta_json = (
        show_meta_row.metadata_json
        if show_meta_row and isinstance(show_meta_row.metadata_json, dict)
        else {}
    )
    tmdb_id = show_item.tmdb_id() if show_item else None
    for season_row in (
        session.query(Season)
        .filter(Season.series_id == int(series.id), Season.has_files == True)  # noqa: E712
        .all()
    ):
        season_title = f'{title} S{int(season_row.season_number)}'
        for splex in list_season_stubs(server_type, rk):
            if int(splex.get("season_number") or -1) != int(season_row.season_number):
                continue
            srk = str(splex.get("rating_key") or "")
            if not srk:
                _real_art_log_item(
                    phase="collect",
                    section_id=sid,
                    section_title=section_title,
                    entity_type="season",
                    title=season_title,
                    rating_key=None,
                    decision="skip",
                    reason="season_rating_key_missing",
                    collect_stats=collect_stats,
                )
                break
            scan_seen.add(srk)
            item_target, reason = _decide_server_season_target(
                session,
                server_type=server_type,
                section_id=sid,
                season_rating_key=srk,
                season_number=int(season_row.season_number),
                season_title=season_title,
                show_rating_key=rk,
                show_title=title,
                show_item=show_item,
                show_meta_json=show_meta_json,
                show_guid_keys=guid_keys,
                tmdb_id=tmdb_id,
                variants=season_variants,
                fingerprint_only=fingerprint_only,
                season_entity_id=int(season_row.id),
                arr_series=series,
                arr_season=season_row,
                episodes_with_files=eps,
                recipe_id=lib_recipe_id,
                overwrite_manual=lib_overwrite,
            )
            decision = "queue" if item_target else "skip"
            _real_art_log_item(
                phase="collect",
                section_id=sid,
                section_title=section_title,
                entity_type="season",
                title=season_title,
                rating_key=srk,
                decision=decision,
                reason=reason,
                collect_stats=collect_stats,
            )
            if item_target:
                _append_real_art_target(
                    session,
                    targets,
                    pending_batch,
                    item_target,
                    stream_batches=stream_batches,
                    on_batch=on_batch,
                    task_run_id=task_run_id,
                    source=source,
                    jobs_created=jobs_created,
                    queued_total=queued_total,
                    stream_batch_tracker=stream_batch_tracker,
                    collect_stats=collect_stats,
                )
                queued_rks.add(srk)
            break


def _collect_server_season_targets_for_show(
    session,
    *,
    lib: dict[str, Any],
    sid: int | str,
    section_title: str,
    show_rk: str,
    show_title: str,
    guid_keys: list[str],
    targets: list[dict[str, Any]],
    queued_rks: set[str],
    variants: set[str],
    fingerprint_only: bool = False,
    pending_batch: list[dict[str, Any]] | None = None,
    on_batch=None,
    task_run_id: int | None = None,
    source: str = "manual",
    jobs_created: list[int] | None = None,
    stream_batches: bool = False,
    queued_total: list[int] | None = None,
    collect_stats: dict[str, int] | None = None,
    stream_batch_tracker: _StreamBatchTracker | None = None,
) -> None:
    pending_batch = pending_batch if pending_batch is not None else []
    jobs_created = jobs_created if jobs_created is not None else [0]
    if not lib.get("include_seasons"):
        return
    server_type = str(lib.get("server_type") or "plex")
    recipe_ctx = _real_lib_recipe_context(lib, media_type="tv")
    lib_recipe_id = recipe_ctx.recipe_id
    lib_overwrite = recipe_ctx.overwrite_manual
    season_variants = set(recipe_ctx.variants)
    show_item = fetch_server_library_item(
        server_type,
        section_id=sid,
        item_id=show_rk,
        entity_type="series",
        guid_keys=guid_keys,
    )
    tmdb_id = show_item.tmdb_id() if show_item else None
    show_meta_row = get_or_fetch_metadata_row(session, show_item) if show_item is not None else None
    show_meta_json = (
        show_meta_row.metadata_json
        if show_meta_row and isinstance(show_meta_row.metadata_json, dict)
        else {}
    )
    for splex in list_season_stubs(server_type, show_rk):
        srk = str(splex.get("rating_key") or "")
        if not srk:
            continue
        sn = int(splex.get("season_number") or 0)
        season_title = f'{show_title} S{sn}'
        item_target, reason = _decide_server_season_target(
            session,
            server_type=server_type,
            section_id=sid,
            season_rating_key=srk,
            season_number=sn,
            season_title=season_title,
            show_rating_key=show_rk,
            show_title=show_title,
            show_item=show_item,
            show_meta_json=show_meta_json,
            show_guid_keys=guid_keys,
            tmdb_id=tmdb_id,
            variants=season_variants,
            fingerprint_only=fingerprint_only,
            recipe_id=lib_recipe_id,
            overwrite_manual=lib_overwrite,
        )
        decision = "queue" if item_target else "skip"
        _real_art_log_item(
            phase="collect",
            section_id=sid,
            section_title=section_title,
            entity_type="season",
            title=season_title,
            rating_key=srk,
            decision=decision,
            reason=reason,
            collect_stats=collect_stats,
        )
        if item_target:
            _append_real_art_target(
                session,
                targets,
                pending_batch,
                item_target,
                stream_batches=stream_batches,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batch_tracker=stream_batch_tracker,
                collect_stats=collect_stats,
            )
            queued_rks.add(srk)


def _decide_server_season_target(
    session,
    *,
    server_type: str,
    section_id: int | str,
    season_rating_key: str,
    season_number: int,
    season_title: str,
    show_rating_key: str = "",
    show_title: str = "",
    show_item: Any = None,
    show_meta_json: dict[str, Any] | None = None,
    show_guid_keys: list[str],
    tmdb_id: int | None,
    variants: set[str],
    fingerprint_only: bool = False,
    season_entity_id: int = 0,
    arr_series: Any = None,
    arr_season: Any = None,
    episodes_with_files: list[Any] | None = None,
    recipe_id: int | None = None,
    overwrite_manual: bool | None = None,
) -> tuple[dict[str, Any] | None, str]:
    del tmdb_id  # season art resolved from player item; catalog used only as fallback inside resolve
    if _is_configured_placeholder_library(server_type, section_id):
        return None, "placeholder_section_blocked"
    state_pre = _lookup_state(
        session, server_type=server_type, section_id=section_id, rating_key=season_rating_key
    )
    from services.overlay_metadata_recheck import real_art_state_needs_metadata_recheck

    metadata_force_refresh = real_art_state_needs_metadata_recheck(state_pre, entity=arr_series)
    composed = _compose_player_first_overlay(
        session,
        server_type=server_type,
        section_id=section_id,
        rating_key=season_rating_key,
        entity_type="season",
        guid_keys=list(show_guid_keys or []),
        title=season_title,
        fingerprint_only=fingerprint_only,
        parent_rating_key=str(show_rating_key or ""),
        show_title=show_title,
        season_number=int(season_number),
        show_item=show_item,
        show_meta_json=show_meta_json,
        arr_series=arr_series,
        arr_season=arr_season,
        episodes_with_files=episodes_with_files,
        recipe_id=recipe_id,
        overwrite_manual=overwrite_manual,
        metadata_force_refresh=metadata_force_refresh,
    )
    if composed.skip_reason:
        if composed.skip_reason == "server_item_metadata_unavailable":
            return None, "server_season_metadata_unavailable"
        return None, composed.skip_reason
    state = _lookup_state(
        session, server_type=server_type, section_id=section_id, rating_key=season_rating_key
    )
    if _unchanged_real_art_state(
        state,
        fingerprint=composed.fingerprint,
        jpeg=composed.jpeg,
        fingerprint_only=fingerprint_only,
    ):
        if _slide_unchanged_metadata_recheck(
            session,
            state=state,
            entity=arr_series,
            fingerprint_only=fingerprint_only,
            metadata_force_refresh=metadata_force_refresh,
            metadata_refresh_ok=composed.metadata_refresh_ok,
            skip_reason=None,
        ):
            return None, "unchanged_fingerprint_recheck_slid"
        return None, "unchanged_fingerprint" if fingerprint_only else "unchanged_fingerprint_and_jpeg"
    pk = composed.profile_key
    if parse_profile_variant(pk) not in variants:
        return None, "profile_variant_not_in_scope"
    eid = int(season_entity_id or 0)
    return (
        {
            **_target_dict(
                server_type=server_type,
                section_id=section_id,
                rating_key=season_rating_key,
                entity_type="season",
                entity_id=eid,
                profile_key=pk,
                recipe_id=recipe_id,
                overwrite_manual=overwrite_manual,
            ),
            "title": season_title,
            "show_title": show_title,
            "parent_rating_key": str(show_rating_key or ""),
            "season_number": int(season_number),
            "source_mode": "arr" if eid > 0 else "server",
            "source_art_url": composed.source_url,
            "guid_keys": list(show_guid_keys),
            "original_backup_path": composed.backup_path,
        },
        "queued_for_upload",
    )


def _decide_server_episode_target(
    session,
    *,
    server_type: str,
    section_id: int | str,
    episode_rating_key: str,
    season_number: int,
    episode_number: int,
    episode_title: str,
    show_rating_key: str = "",
    show_title: str = "",
    show_item: Any = None,
    show_meta_json: dict[str, Any] | None = None,
    show_guid_keys: list[str],
    variants: set[str],
    fingerprint_only: bool = False,
    episode_entity_id: int = 0,
    arr_series: Any = None,
    arr_season: Any = None,
    arr_episode: Any = None,
    recipe_id: int | None = None,
    overwrite_manual: bool | None = None,
) -> tuple[dict[str, Any] | None, str]:
    if _is_configured_placeholder_library(server_type, section_id):
        return None, "placeholder_section_blocked"
    state_pre = _lookup_state(
        session, server_type=server_type, section_id=section_id, rating_key=episode_rating_key
    )
    from services.overlay_metadata_recheck import real_art_state_needs_metadata_recheck

    metadata_force_refresh = real_art_state_needs_metadata_recheck(state_pre, entity=arr_series)
    ep_label = f'{show_title} S{int(season_number):02d}E{int(episode_number):02d}'
    if episode_title:
        ep_label = f"{ep_label} {episode_title}"
    composed = _compose_player_first_overlay(
        session,
        server_type=server_type,
        section_id=section_id,
        rating_key=episode_rating_key,
        entity_type="episode",
        guid_keys=list(show_guid_keys or []),
        title=ep_label,
        fingerprint_only=fingerprint_only,
        parent_rating_key=str(show_rating_key or ""),
        show_title=show_title,
        season_number=int(season_number),
        episode_number=int(episode_number),
        show_item=show_item,
        show_meta_json=show_meta_json,
        arr_series=arr_series,
        arr_season=arr_season,
        arr_episode=arr_episode,
        recipe_id=recipe_id,
        overwrite_manual=overwrite_manual,
        metadata_force_refresh=metadata_force_refresh,
    )
    if composed.skip_reason:
        if composed.skip_reason == "server_item_metadata_unavailable":
            return None, "server_episode_metadata_unavailable"
        return None, composed.skip_reason
    state = _lookup_state(
        session, server_type=server_type, section_id=section_id, rating_key=episode_rating_key
    )
    if _unchanged_real_art_state(
        state,
        fingerprint=composed.fingerprint,
        jpeg=composed.jpeg,
        fingerprint_only=fingerprint_only,
    ):
        if _slide_unchanged_metadata_recheck(
            session,
            state=state,
            entity=arr_series,
            fingerprint_only=fingerprint_only,
            metadata_force_refresh=metadata_force_refresh,
            metadata_refresh_ok=composed.metadata_refresh_ok,
            skip_reason=None,
        ):
            return None, "unchanged_fingerprint_recheck_slid"
        return None, "unchanged_fingerprint" if fingerprint_only else "unchanged_fingerprint_and_jpeg"
    pk = composed.profile_key
    if parse_profile_variant(pk) not in variants:
        return None, "profile_variant_not_in_scope"
    eid = int(episode_entity_id or 0)
    return (
        {
            **_target_dict(
                server_type=server_type,
                section_id=section_id,
                rating_key=episode_rating_key,
                entity_type="episode",
                entity_id=eid,
                profile_key=pk,
                recipe_id=recipe_id,
                overwrite_manual=overwrite_manual,
            ),
            "title": ep_label,
            "show_title": show_title,
            "parent_rating_key": str(show_rating_key or ""),
            "season_number": int(season_number),
            "episode_number": int(episode_number),
            "source_mode": "arr" if eid > 0 else "server",
            "source_art_url": composed.source_url,
            "guid_keys": list(show_guid_keys),
            "original_backup_path": composed.backup_path,
        },
        "queued_for_upload",
    )


def _collect_episode_targets_for_series(
    session,
    *,
    lib: dict[str, Any],
    sid: int | str,
    section_title: str,
    series: Series | None,
    rk: str,
    title: str,
    guid_keys: list[str],
    targets: list[dict[str, Any]],
    queued_rks: set[str],
    variants: set[str],
    fingerprint_only: bool = False,
    pending_batch: list[dict[str, Any]] | None = None,
    on_batch=None,
    task_run_id: int | None = None,
    source: str = "manual",
    jobs_created: list[int] | None = None,
    stream_batches: bool = False,
    queued_total: list[int] | None = None,
    collect_stats: dict[str, int] | None = None,
    stream_batch_tracker: _StreamBatchTracker | None = None,
    scanned_rks: set[str] | None = None,
) -> None:
    pending_batch = pending_batch if pending_batch is not None else []
    jobs_created = jobs_created if jobs_created is not None else [0]
    scan_seen = scanned_rks if scanned_rks is not None else set()
    ep_ctx = _episode_recipe_context(lib)
    if ep_ctx is None:
        return
    lib_recipe_id = ep_ctx.recipe_id
    lib_overwrite = ep_ctx.overwrite_manual
    episode_variants = set(ep_ctx.variants)
    server_type = str(lib.get("server_type") or "plex")
    ep_map: dict[tuple[int, int], Episode] = {}
    if series is not None:
        ep_map = _episode_file_map(session, int(series.id))
    show_item = fetch_server_library_item(
        server_type,
        section_id=sid,
        item_id=rk,
        entity_type="series",
        guid_keys=list(guid_keys or []),
    )
    show_meta_row = get_or_fetch_metadata_row(session, show_item) if show_item is not None else None
    show_meta_json = (
        show_meta_row.metadata_json
        if show_meta_row and isinstance(show_meta_row.metadata_json, dict)
        else {}
    )
    season_by_num: dict[int, Season] = {}
    if series is not None:
        for season_row in (
            session.query(Season).filter(Season.series_id == int(series.id)).all()
        ):
            season_by_num[int(season_row.season_number)] = season_row
    for eplex in list_episode_stubs(server_type, rk):
        sn = int(eplex.get("season_number") or -1)
        en = int(eplex.get("episode_number") or -1)
        if sn < 0 or en < 0:
            continue
        arr_episode: Episode | None = None
        arr_season: Season | None = None
        if series is not None:
            arr_episode = ep_map.get((sn, en))
            if arr_episode is None:
                continue
            arr_season = season_by_num.get(sn)
        erk = str(eplex.get("rating_key") or "")
        if not erk:
            continue
        scan_seen.add(erk)
        ep_title = str(eplex.get("title") or "")
        item_target, reason = _decide_server_episode_target(
            session,
            server_type=server_type,
            section_id=sid,
            episode_rating_key=erk,
            season_number=sn,
            episode_number=en,
            episode_title=ep_title,
            show_rating_key=rk,
            show_title=title,
            show_item=show_item,
            show_meta_json=show_meta_json,
            show_guid_keys=guid_keys,
            variants=episode_variants,
            fingerprint_only=fingerprint_only,
            episode_entity_id=int(arr_episode.id) if arr_episode is not None else 0,
            arr_series=series,
            arr_season=arr_season,
            arr_episode=arr_episode,
            recipe_id=lib_recipe_id,
            overwrite_manual=lib_overwrite,
        )
        ep_log_title = f"{title} S{sn:02d}E{en:02d}"
        decision = "queue" if item_target else "skip"
        _real_art_log_item(
            phase="collect",
            section_id=sid,
            section_title=section_title,
            entity_type="episode",
            title=ep_log_title,
            rating_key=erk,
            decision=decision,
            reason=reason,
            collect_stats=collect_stats,
        )
        if item_target:
            _append_real_art_target(
                session,
                targets,
                pending_batch,
                item_target,
                stream_batches=stream_batches,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batch_tracker=stream_batch_tracker,
                collect_stats=collect_stats,
            )
            queued_rks.add(erk)


def _collect_server_episode_targets_for_show(
    session,
    *,
    lib: dict[str, Any],
    sid: int | str,
    section_title: str,
    show_rk: str,
    show_title: str,
    guid_keys: list[str],
    targets: list[dict[str, Any]],
    queued_rks: set[str],
    variants: set[str],
    fingerprint_only: bool = False,
    pending_batch: list[dict[str, Any]] | None = None,
    on_batch=None,
    task_run_id: int | None = None,
    source: str = "manual",
    jobs_created: list[int] | None = None,
    stream_batches: bool = False,
    queued_total: list[int] | None = None,
    collect_stats: dict[str, int] | None = None,
    stream_batch_tracker: _StreamBatchTracker | None = None,
    scanned_rks: set[str] | None = None,
) -> None:
    pending_batch = pending_batch if pending_batch is not None else []
    jobs_created = jobs_created if jobs_created is not None else [0]
    scan_seen = scanned_rks if scanned_rks is not None else set()
    ep_ctx = _episode_recipe_context(lib)
    if ep_ctx is None:
        return
    server_type = str(lib.get("server_type") or "plex")
    lib_recipe_id = ep_ctx.recipe_id
    lib_overwrite = ep_ctx.overwrite_manual
    episode_variants = set(ep_ctx.variants)
    show_item = fetch_server_library_item(
        server_type,
        section_id=sid,
        item_id=show_rk,
        entity_type="series",
        guid_keys=guid_keys,
    )
    show_meta_row = get_or_fetch_metadata_row(session, show_item) if show_item is not None else None
    show_meta_json = (
        show_meta_row.metadata_json
        if show_meta_row and isinstance(show_meta_row.metadata_json, dict)
        else {}
    )
    for eplex in list_episode_stubs(server_type, show_rk):
        erk = str(eplex.get("rating_key") or "")
        if not erk:
            continue
        try:
            sn = int(eplex.get("season_number") if eplex.get("season_number") is not None else -1)
        except (TypeError, ValueError):
            sn = -1
        try:
            en = int(eplex.get("episode_number") if eplex.get("episode_number") is not None else -1)
        except (TypeError, ValueError):
            en = -1
        if sn < 0 or en < 0:
            continue
        scan_seen.add(erk)
        ep_title = str(eplex.get("title") or "")
        item_target, reason = _decide_server_episode_target(
            session,
            server_type=server_type,
            section_id=sid,
            episode_rating_key=erk,
            season_number=sn,
            episode_number=en,
            episode_title=ep_title,
            show_rating_key=show_rk,
            show_title=show_title,
            show_item=show_item,
            show_meta_json=show_meta_json,
            show_guid_keys=guid_keys,
            variants=episode_variants,
            fingerprint_only=fingerprint_only,
            recipe_id=lib_recipe_id,
            overwrite_manual=lib_overwrite,
        )
        ep_log_title = f"{show_title} S{sn:02d}E{en:02d}"
        decision = "queue" if item_target else "skip"
        _real_art_log_item(
            phase="collect",
            section_id=sid,
            section_title=section_title,
            entity_type="episode",
            title=ep_log_title,
            rating_key=erk,
            decision=decision,
            reason=reason,
            collect_stats=collect_stats,
        )
        if item_target:
            _append_real_art_target(
                session,
                targets,
                pending_batch,
                item_target,
                stream_batches=stream_batches,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batch_tracker=stream_batch_tracker,
                collect_stats=collect_stats,
            )
            queued_rks.add(erk)


def _flush_real_art_target_batch(
    session,
    batch: list[dict[str, Any]],
    *,
    on_batch,
    task_run_id: int | None,
    source: str,
    jobs_created: list[int],
    queued_total: list[int] | None = None,
    stream_batch_tracker: _StreamBatchTracker | None = None,
    collect_stats: dict[str, int] | None = None,
) -> None:
    if not batch:
        return
    chunk_len = len(batch)
    if on_batch is not None:
        on_batch(list(batch))
        batch.clear()
        if queued_total is not None:
            queued_total[0] += chunk_len
        return
    payload: dict[str, Any] = {
        "targets": list(batch),
        "mode": "apply",
        "source": str(source),
    }
    if task_run_id is not None:
        payload["task_run_id"] = int(task_run_id)
    if stream_batch_tracker is not None:
        payload["batch_index"] = int(stream_batch_tracker.next_index)
        stream_batch_tracker.next_index += 1
    job = Job(
        job_type=REAL_ART_REFRESH_JOB_TYPE,
        payload=payload,
        status="PENDING",
        run_after=datetime.now(timezone.utc),
        group_id=f"real_art:{uuid.uuid4().hex[:12]}",
    )
    session.add(job)
    if stream_batch_tracker is not None:
        stream_batch_tracker.jobs.append(job)
    jobs_created[0] += 1
    if queued_total is not None:
        queued_total[0] += chunk_len
    if task_run_id is not None and stream_batch_tracker is not None:
        tid = int(task_run_id)
        jc = int(jobs_created[0])
        _sync_real_art_jobs_created_summary(tid, jc)
        _publish_real_art_scan_live(tid, collect_stats, jobs_created=jc)
    batch.clear()


def _append_real_art_target(
    session,
    targets: list[dict[str, Any]],
    pending_batch: list[dict[str, Any]],
    target: dict[str, Any] | None,
    *,
    stream_batches: bool,
    on_batch,
    task_run_id: int | None,
    source: str,
    jobs_created: list[int],
    queued_total: list[int] | None = None,
    stream_batch_tracker: _StreamBatchTracker | None = None,
    collect_stats: dict[str, int] | None = None,
) -> None:
    if not target:
        return
    if stream_batches:
        pending_batch.append(target)
        if len(pending_batch) >= _REAL_ART_BATCH_SIZE:
            _flush_real_art_target_batch(
                session,
                pending_batch,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batch_tracker=stream_batch_tracker,
                collect_stats=collect_stats,
            )
    else:
        targets.append(target)


def _collect_full_library_section(
    session,
    *,
    lib: dict[str, Any],
    sid: int | str,
    stype: str,
    section_title: str,
    index: dict[str, dict[str, Any]],
    kinds: set[str],
    variants: set[str],
    scope: str,
    targets: list[dict[str, Any]],
    fingerprint_only: bool = False,
    pending_batch: list[dict[str, Any]] | None = None,
    on_batch=None,
    task_run_id: int | None = None,
    source: str = "manual",
    jobs_created: list[int] | None = None,
    stream_batches: bool = False,
    queued_total: list[int] | None = None,
    collect_stats: dict[str, int] | None = None,
    movie_ids: list[int] | None = None,
    series_ids: list[int] | None = None,
    stream_batch_tracker: _StreamBatchTracker | None = None,
    placeholder_path_keys: frozenset[str] | None = None,
    scanned_rks: set[str] | None = None,
) -> None:
    pending_batch = pending_batch if pending_batch is not None else []
    jobs_created = jobs_created if jobs_created is not None else [0]
    ph_paths = placeholder_path_keys or frozenset()
    movie_filter = {int(x) for x in (movie_ids or [])}
    series_filter = {int(x) for x in (series_ids or [])}
    server_type = str(lib.get("server_type") or "plex")
    unique = unique_items_for_section(server_type, index)
    queued_rks: set[str] = set()
    scan_seen = scanned_rks if scanned_rks is not None else set()
    etype = "movie" if stype == "movie" else "series"
    if stype == "movie" and "movie" not in kinds:
        return
    if stype == "show" and "tv" not in kinds and "episode" not in kinds:
        return
    if collect_stats is not None:
        collect_stats["scan_total"] = int(collect_stats.get("scan_total") or 0) + len(unique)
    for scan_i, (rk, hit) in enumerate(unique.items(), start=1):
        _maybe_check_real_art_cancel(task_run_id, scan_i, session)
        scan_seen.add(str(rk))
        guid_keys = list(hit.get("guid_keys") or [])
        arr_row = _arr_row_for_guid_keys(session, section_type=stype, guid_keys=guid_keys)
        title = str(hit.get("title") or rk)
        if stype == "movie" and movie_filter:
            if not isinstance(arr_row, Movie) or int(arr_row.id) not in movie_filter:
                continue
        if stype == "show" and series_filter:
            if not isinstance(arr_row, Series) or int(arr_row.id) not in series_filter:
                continue
        media_kind = "movie" if stype == "movie" else "tv"
        recipe_ctx = _real_lib_recipe_context(lib, media_type=media_kind)
        item_variants = set(recipe_ctx.variants)
        lib_recipe_id = recipe_ctx.recipe_id
        lib_overwrite = recipe_ctx.overwrite_manual
        if stype == "movie" and isinstance(arr_row, Movie):
            item_target, reason = _decide_movie_target(
                session,
                server_type=server_type,
                section_id=sid,
                movie=arr_row,
                hit=hit,
                variants=item_variants,
                scope=scope,
                fingerprint_only=fingerprint_only,
                placeholder_path_keys=ph_paths,
                recipe_id=lib_recipe_id,
                overwrite_manual=lib_overwrite,
            )
        elif stype == "show" and isinstance(arr_row, Series) and "tv" in kinds:
            item_target, reason = _decide_series_target(
                session,
                server_type=server_type,
                section_id=sid,
                series=arr_row,
                hit=hit,
                variants=item_variants,
                scope=scope,
                fingerprint_only=fingerprint_only,
                placeholder_path_keys=ph_paths,
                recipe_id=lib_recipe_id,
                overwrite_manual=lib_overwrite,
            )
        elif stype == "show" and "tv" not in kinds and "episode" in kinds:
            item_target, reason = None, "episode_only_scan"
        else:
            item_target, reason = _decide_server_library_target(
                session,
                server_type=server_type,
                section_id=sid,
                hit=hit,
                guid_keys=guid_keys,
                variants=item_variants,
                entity_type=etype,
                fingerprint_only=fingerprint_only,
                placeholder_path_keys=ph_paths,
                recipe_id=lib_recipe_id,
                overwrite_manual=lib_overwrite,
            )
        if str(reason or "") != "episode_only_scan":
            decision = "queue" if item_target else "skip"
            _real_art_log_item(
                phase="collect",
                section_id=sid,
                section_title=section_title,
                entity_type=etype,
                title=title,
                rating_key=rk,
                decision=decision,
                reason=reason,
                collect_stats=collect_stats,
            )
        if item_target:
            _append_real_art_target(
                session,
                targets,
                pending_batch,
                item_target,
                stream_batches=stream_batches,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batch_tracker=stream_batch_tracker,
                collect_stats=collect_stats,
            )
            queued_rks.add(rk)
        if collect_stats is not None and scan_i % 25 == 0:
            jc = int(jobs_created[0]) if jobs_created else 0
            _publish_real_art_scan_live(task_run_id, collect_stats, jobs_created=jc)
        if stype == "show" and isinstance(arr_row, Series):
            _collect_season_targets_for_series(
                session,
                lib=lib,
                sid=sid,
                section_title=section_title,
                series=arr_row,
                rk=rk,
                title=title,
                guid_keys=guid_keys,
                variants=item_variants,
                targets=targets,
                queued_rks=queued_rks,
                fingerprint_only=fingerprint_only,
                pending_batch=pending_batch,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batches=stream_batches,
                collect_stats=collect_stats,
                stream_batch_tracker=stream_batch_tracker,
                scanned_rks=scan_seen,
            )
            if "episode" in kinds:
                _collect_episode_targets_for_series(
                    session,
                    lib=lib,
                    sid=sid,
                    section_title=section_title,
                    series=arr_row,
                    rk=rk,
                    title=title,
                    guid_keys=guid_keys,
                    targets=targets,
                    queued_rks=queued_rks,
                    variants=item_variants,
                    fingerprint_only=fingerprint_only,
                    pending_batch=pending_batch,
                    on_batch=on_batch,
                    task_run_id=task_run_id,
                    source=source,
                    jobs_created=jobs_created,
                    queued_total=queued_total,
                    stream_batches=stream_batches,
                    collect_stats=collect_stats,
                    stream_batch_tracker=stream_batch_tracker,
                    scanned_rks=scan_seen,
                )
        elif stype == "show" and arr_row is None:
            _collect_server_season_targets_for_show(
                session,
                lib=lib,
                sid=sid,
                section_title=section_title,
                show_rk=rk,
                show_title=title,
                guid_keys=guid_keys,
                targets=targets,
                queued_rks=queued_rks,
                variants=item_variants,
                fingerprint_only=fingerprint_only,
                pending_batch=pending_batch,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batches=stream_batches,
                collect_stats=collect_stats,
                stream_batch_tracker=stream_batch_tracker,
            )
            if "episode" in kinds:
                _collect_server_episode_targets_for_show(
                    session,
                    lib=lib,
                    sid=sid,
                    section_title=section_title,
                    show_rk=rk,
                    show_title=title,
                    guid_keys=guid_keys,
                    targets=targets,
                    queued_rks=queued_rks,
                    variants=item_variants,
                    fingerprint_only=fingerprint_only,
                    pending_batch=pending_batch,
                    on_batch=on_batch,
                    task_run_id=task_run_id,
                    source=source,
                    jobs_created=jobs_created,
                    queued_total=queued_total,
                    stream_batches=stream_batches,
                    collect_stats=collect_stats,
                    stream_batch_tracker=stream_batch_tracker,
                    scanned_rks=scan_seen,
                )
    jc = int(jobs_created[0]) if jobs_created else 0
    _publish_real_art_scan_live(task_run_id, collect_stats, jobs_created=jc)
    logger.info(
        f"Real art scan done: section={sid} ({section_title}) queued={len(queued_rks)} "
        f"of library_titles={len(unique)} scope=full_library",
        extra={"emoji_type": "refresh"},
    )


def _section_title_for_id(server_type: str, section_id: int | str) -> str:
    sid_key = _section_id_key(section_id)
    for lib in enabled_real_libraries():
        if normalize_server_type(lib.get("server_type")) != normalize_server_type(server_type):
            continue
        if _section_id_key(lib.get("section_id")) == sid_key:
            return str(lib.get("title") or f"section_{sid_key}")
    return f"section_{sid_key}"


def _seen_rating_keys_from_index(index: dict[str, dict[str, Any]]) -> set[str]:
    seen: set[str] = set()
    for meta in (index or {}).values():
        if not isinstance(meta, dict):
            continue
        rk = str(meta.get("rating_key") or "").strip()
        if rk:
            seen.add(rk)
    return seen


def _maybe_prune_orphan_real_art_after_section(
    session,
    *,
    server_type: str,
    section_id: int | str,
    index: dict[str, dict[str, Any]],
    seen_extra: set[str] | None,
    section_complete: bool,
    collect_stats: dict[str, int] | None,
) -> None:
    if not section_complete:
        return
    seen = _seen_rating_keys_from_index(index)
    if seen_extra:
        seen |= {str(k).strip() for k in seen_extra if str(k).strip()}
    from services.source_of_truth.real_art_orphan_cleanup import (
        prune_orphaned_real_art_for_section,
        prune_stale_real_metadata_cache,
    )

    prune_orphaned_real_art_for_section(
        session,
        server_type=server_type,
        section_id=section_id,
        seen_rating_keys=seen,
        collect_stats=collect_stats,
    )
    prune_stale_real_metadata_cache(session, collect_stats=collect_stats)


def estimate_real_recipe_scan_total(
    *,
    layout_art: dict[str, Any] | None,
    attachments: list[Any],
    preloaded_indexes: dict[tuple[str, str], dict[str, dict[str, Any]]],
) -> int:
    """Fast upfront title count for a real overlay recipe, caching section indexes for Phase 1."""
    if not real_overlays_enabled() or not attachments:
        return 0
    all_libs = _merge_real_library_attachments(
        [
            row
            for row in enabled_real_libraries()
            if not _is_configured_placeholder_library(str(row.get("server_type") or "plex"), row.get("section_id"))
        ]
    )
    kinds = set((layout_art or {}).get("kinds") or ["movie", "tv"])
    total = 0
    seen_keys: set[tuple[str, str]] = set()
    for att in attachments:
        st_filter = normalize_server_type(getattr(att, "server_type", None) or "plex")
        want_sid = _section_id_key(getattr(att, "section_id", None))
        cache_key = (st_filter, want_sid)
        if cache_key in seen_keys:
            continue
        seen_keys.add(cache_key)
        lib = next(
            (
                row
                for row in all_libs
                if normalize_server_type(row.get("server_type")) == st_filter
                and _section_id_key(row.get("section_id")) == want_sid
            ),
            None,
        )
        if lib is None:
            continue
        stype = str(lib.get("section_type") or "movie")
        if stype == "movie" and "movie" not in kinds:
            continue
        if stype == "show" and "tv" not in kinds and "episode" not in kinds:
            continue
        sid = lib["section_id"]
        if cache_key not in preloaded_indexes:
            try:
                preloaded_indexes[cache_key] = section_provider_index(st_filter, sid, stype)
            except Exception:
                continue
        index = preloaded_indexes[cache_key]
        scope = str(lib.get("overlay_scope") or real_overlay_scope()).strip().lower()
        if scope == REAL_POSTER_SCOPE_FULL_LIBRARY:
            total += len(unique_items_for_section(st_filter, index))
        else:
            total += len(index)
    return total


def collect_real_art_targets(
    session,
    *,
    layout_art: dict[str, Any] | None = None,
    section_id: int | str | None = None,
    server_type: str | None = None,
    series_ids: list[int] | None = None,
    movie_ids: list[int] | None = None,
    fingerprint_only: bool = False,
    stream_batches: bool = False,
    on_batch=None,
    task_run_id: int | None = None,
    source: str = "manual",
    jobs_created: list[int] | None = None,
    queued_total: list[int] | None = None,
    collect_stats: dict[str, int] | None = None,
    preloaded_indexes: dict[tuple[str, str], dict[str, dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    if not real_overlays_enabled():
        return []
    libraries = enabled_real_libraries()
    if section_id is not None:
        want_section = _section_id_key(section_id)
        libraries = [
            row for row in libraries if _section_id_key(row.get("section_id")) == want_section
        ]
    if server_type is not None:
        st_filter = normalize_server_type(server_type)
        libraries = [row for row in libraries if normalize_server_type(row.get("server_type")) == st_filter]
    libraries = [
        row
        for row in libraries
        if not _is_configured_placeholder_library(str(row.get("server_type") or "plex"), row.get("section_id"))
    ]
    libraries = _merge_real_library_attachments(libraries)
    placeholder_path_keys = _load_placeholder_path_keys(session)
    kinds = set((layout_art or {}).get("kinds") or ["movie", "tv"])
    _layout_variants = (layout_art or {}).get("variants") if isinstance(layout_art, dict) else None
    variants = {str(v).strip().lower() for v in (_layout_variants or ["default"]) if str(v).strip()}
    if not variants:
        variants = {"default"}
    targets: list[dict[str, Any]] = []
    pending_batch: list[dict[str, Any]] = []
    if jobs_created is None:
        jobs_created = [0]
    stream_batches = bool(stream_batches or on_batch is not None)
    stream_batch_tracker = _StreamBatchTracker() if stream_batches else None
    section_complete = not movie_ids and not series_ids
    overlay_recipe_id: int | None = None
    if isinstance(layout_art, dict) and layout_art.get("recipe_id") is not None:
        try:
            overlay_recipe_id = int(layout_art["recipe_id"])
        except (TypeError, ValueError):
            overlay_recipe_id = None
    if overlay_recipe_id is not None and collect_stats is not None:
        collect_stats["_overlay_recipe_id"] = int(overlay_recipe_id)

    for lib_index, lib in enumerate(libraries, start=1):
        _maybe_pulse_real_art_collect_session(session, lib_index)
        server_type = str(lib.get("server_type") or "plex")
        sid = lib["section_id"]
        stype = str(lib.get("section_type") or "movie")
        section_title = str(lib.get("title") or f"section_{sid}")
        scope = str(lib.get("overlay_scope") or real_overlay_scope()).strip().lower()
        section_scanned: set[str] = set()
        cache_key = (normalize_server_type(server_type), _section_id_key(sid))
        if preloaded_indexes is not None and cache_key in preloaded_indexes:
            index = preloaded_indexes[cache_key]
        else:
            index = section_provider_index(server_type, sid, stype)
        if scope == REAL_POSTER_SCOPE_FULL_LIBRARY:
            logger.debug(
                f"Real art scan: server={server_type} section={sid} ({section_title}) type={stype} "
                f"provider_index={len(index)} scope=full_library (all library titles in section)",
                extra={"emoji_type": "refresh"},
            )
            _collect_full_library_section(
                session,
                lib=lib,
                sid=sid,
                stype=stype,
                section_title=section_title,
                index=index,
                kinds=kinds,
                variants=variants,
                scope=scope,
                targets=targets,
                fingerprint_only=fingerprint_only,
                pending_batch=pending_batch,
                on_batch=on_batch,
                task_run_id=task_run_id,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_total,
                stream_batches=stream_batches,
                collect_stats=collect_stats,
                movie_ids=movie_ids,
                series_ids=series_ids,
                stream_batch_tracker=stream_batch_tracker,
                placeholder_path_keys=placeholder_path_keys,
                scanned_rks=section_scanned,
            )
            _maybe_prune_orphan_real_art_after_section(
                session,
                server_type=server_type,
                section_id=sid,
                index=index,
                seen_extra=section_scanned,
                section_complete=section_complete,
                collect_stats=collect_stats,
            )
            continue
        queued_rks: set[str] = set()
        logged_rks: set[str] = set()
        if collect_stats is not None:
            collect_stats["scan_total"] = int(collect_stats.get("scan_total") or 0) + len(index)
        logger.debug(
            f"Real art scan: server={server_type} section={sid} ({section_title}) type={stype} "
            f"provider_index={len(index)} scope=arr_catalog (Arr titles with files in this section)",
            extra={"emoji_type": "refresh"},
        )
        if stype == "movie" and "movie" in kinds:
            q = session.query(Movie).filter(
                Movie.has_file == True,  # noqa: E712
                Movie.is_deleted == False,  # noqa: E712
            )
            if movie_ids:
                q = q.filter(Movie.id.in_(list(movie_ids)))
            for movie in q.all():
                title = str(getattr(movie, "title", "") or f"movie_id={movie.id}")
                tmdb = int(getattr(movie, "tmdbid", 0) or 0)
                if not tmdb:
                    _real_art_log_item(
                        phase="collect",
                        section_id=sid,
                        section_title=section_title,
                        entity_type="movie",
                        title=title,
                        rating_key=None,
                        decision="skip",
                        reason="arr_missing_tmdb_id",
                        collect_stats=collect_stats,
                    )
                    continue
                hit = index.get(f"tmdb:{tmdb}")
                if not hit or not hit.get("rating_key"):
                    _real_art_log_item(
                        phase="collect",
                        section_id=sid,
                        section_title=section_title,
                        entity_type="movie",
                        title=title,
                        rating_key=None,
                        decision="skip",
                        reason="not_in_this_library_section",
                        collect_stats=collect_stats,
                    )
                    continue
                movie_ctx = _real_lib_recipe_context(lib, media_type="movie")
                item_target, reason = _decide_movie_target(
                    session,
                    server_type=server_type,
                    section_id=sid,
                    movie=movie,
                    hit=hit,
                    variants=set(movie_ctx.variants),
                    scope=scope,
                    fingerprint_only=fingerprint_only,
                    placeholder_path_keys=placeholder_path_keys,
                    recipe_id=movie_ctx.recipe_id,
                    overwrite_manual=movie_ctx.overwrite_manual,
                )
                rk = str(hit["rating_key"])
                decision = "queue" if item_target else "skip"
                _real_art_log_item(
                    phase="collect",
                    section_id=sid,
                    section_title=section_title,
                    entity_type="movie",
                    title=title,
                    rating_key=rk,
                    decision=decision,
                    reason=reason,
                    collect_stats=collect_stats,
                )
                if item_target:
                    _append_real_art_target(
                        session,
                        targets,
                        pending_batch,
                        item_target,
                        stream_batches=stream_batches,
                        on_batch=on_batch,
                        task_run_id=task_run_id,
                        source=source,
                        jobs_created=jobs_created,
                        queued_total=queued_total,
                        stream_batch_tracker=stream_batch_tracker,
                    )
                    queued_rks.add(rk)
        if stype == "show" and ("tv" in kinds or "episode" in kinds):
            q = session.query(Series).filter(
                Series.has_files == True,  # noqa: E712
                Series.is_deleted == False,  # noqa: E712
            )
            if series_ids:
                q = q.filter(Series.id.in_(list(series_ids)))
            for series_index, series in enumerate(q.all(), start=1):
                _maybe_check_real_art_cancel(task_run_id, series_index, session)
                title = str(getattr(series, "title", "") or f"series_id={series.id}")
                tvdb = int(getattr(series, "tvdbid", 0) or 0)
                tmdb = int(getattr(series, "sonarr_tmdbid", 0) or 0)
                hit = index.get(f"tvdb:{tvdb}") if tvdb else None
                if hit is None and tmdb:
                    hit = index.get(f"tmdb:{tmdb}")
                if not hit or not hit.get("rating_key"):
                    _real_art_log_item(
                        phase="collect",
                        section_id=sid,
                        section_title=section_title,
                        entity_type="series",
                        title=title,
                        rating_key=None,
                        decision="skip",
                        reason="not_in_this_library_section",
                        collect_stats=collect_stats,
                    )
                    continue
                tv_ctx = _real_lib_recipe_context(lib, media_type="tv")
                rk = str(hit["rating_key"])
                section_scanned.add(rk)
                hit_guid_keys = list(hit.get("guid_keys") or [])
                if "tv" in kinds:
                    item_target, reason = _decide_series_target(
                        session,
                        server_type=server_type,
                        section_id=sid,
                        series=series,
                        hit=hit,
                        variants=set(tv_ctx.variants),
                        scope=scope,
                        fingerprint_only=fingerprint_only,
                        placeholder_path_keys=placeholder_path_keys,
                        recipe_id=tv_ctx.recipe_id,
                        overwrite_manual=tv_ctx.overwrite_manual,
                    )
                    decision = "queue" if item_target else "skip"
                    _real_art_log_item(
                        phase="collect",
                        section_id=sid,
                        section_title=section_title,
                        entity_type="series",
                        title=title,
                        rating_key=rk,
                        decision=decision,
                        reason=reason,
                        collect_stats=collect_stats,
                    )
                    if item_target:
                        _append_real_art_target(
                            session,
                            targets,
                            pending_batch,
                            item_target,
                            stream_batches=stream_batches,
                            on_batch=on_batch,
                            task_run_id=task_run_id,
                            source=source,
                            jobs_created=jobs_created,
                            queued_total=queued_total,
                            stream_batch_tracker=stream_batch_tracker,
                        )
                        queued_rks.add(rk)
                    _collect_season_targets_for_series(
                        session,
                        lib=lib,
                        sid=sid,
                        section_title=section_title,
                        series=series,
                        rk=rk,
                        title=title,
                        guid_keys=hit_guid_keys,
                        variants=set(tv_ctx.variants),
                        targets=targets,
                        queued_rks=queued_rks,
                        fingerprint_only=fingerprint_only,
                        pending_batch=pending_batch,
                        on_batch=on_batch,
                        task_run_id=task_run_id,
                        source=source,
                        jobs_created=jobs_created,
                        queued_total=queued_total,
                        stream_batches=stream_batches,
                        collect_stats=collect_stats,
                        stream_batch_tracker=stream_batch_tracker,
                        scanned_rks=section_scanned,
                    )
                if "episode" in kinds:
                    _collect_episode_targets_for_series(
                        session,
                        lib=lib,
                        sid=sid,
                        section_title=section_title,
                        series=series,
                        rk=rk,
                        title=title,
                        guid_keys=hit_guid_keys,
                        targets=targets,
                        queued_rks=queued_rks,
                        variants=set(),
                        fingerprint_only=fingerprint_only,
                        pending_batch=pending_batch,
                        on_batch=on_batch,
                        task_run_id=task_run_id,
                        source=source,
                        jobs_created=jobs_created,
                        queued_total=queued_total,
                        stream_batches=stream_batches,
                        collect_stats=collect_stats,
                        stream_batch_tracker=stream_batch_tracker,
                        scanned_rks=section_scanned,
                    )
        for guid_key, meta in index.items():
            rk = str(meta.get("rating_key") or "")
            if not rk or rk in queued_rks or rk in logged_rks:
                continue
            plex_title = str(meta.get("title") or guid_key)
            if stype == "movie":
                arr_row = _arr_movie_for_guid(session, guid_key)
            else:
                arr_row = _arr_series_for_guid(session, guid_key)
            if arr_row is not None:
                continue
            logged_rks.add(rk)
            etype = "movie" if stype == "movie" else "series"
            _real_art_log_item(
                phase="collect",
                section_id=sid,
                section_title=section_title,
                entity_type=etype,
                title=plex_title,
                rating_key=rk,
                decision="skip",
                reason="not_in_arr_catalog",
                collect_stats=collect_stats,
            )
        jc = int(jobs_created[0]) if jobs_created else 0
        _publish_real_art_scan_live(
            task_run_id, collect_stats, jobs_created=jc, recipe_id=overlay_recipe_id
        )
        logger.info(
            f"Real art scan done: section={sid} ({section_title}) queued={len(queued_rks)} "
            f"of provider_index={len(index)} scope=arr_catalog",
            extra={"emoji_type": "refresh"},
        )
        _maybe_prune_orphan_real_art_after_section(
            session,
            server_type=server_type,
            section_id=sid,
            index=index,
            seen_extra=queued_rks | section_scanned,
            section_complete=section_complete,
            collect_stats=collect_stats,
        )
    if stream_batches and pending_batch:
        _flush_real_art_target_batch(
            session,
            pending_batch,
            on_batch=on_batch,
            task_run_id=task_run_id,
            source=source,
            jobs_created=jobs_created,
            queued_total=queued_total,
            stream_batch_tracker=stream_batch_tracker,
            collect_stats=collect_stats,
        )
    _finalize_stream_batch_tracker(stream_batch_tracker)
    return targets


def parse_profile_variant(profile_key: str) -> str:
    parts = str(profile_key or "").split(".")
    if len(parts) >= 3:
        return parts[2]
    return "default"


def enqueue_real_art_refresh_targets(
    session,
    targets: list[dict[str, Any]],
    *,
    task_run_id: int | None = None,
    recipe_id: int | None = None,
    source: str = "manual",
    update_summary: bool = True,
) -> dict[str, Any]:
    if not targets:
        return {"ok": True, "enqueued": False, "reason": "nothing_to_do", "target_count": 0, "jobs_created": 0}
    jobs_created = 0
    batch_total = (len(targets) + _REAL_ART_BATCH_SIZE - 1) // _REAL_ART_BATCH_SIZE
    for batch_index, i in enumerate(range(0, len(targets), _REAL_ART_BATCH_SIZE)):
        chunk = targets[i : i + _REAL_ART_BATCH_SIZE]
        batch_payload: dict[str, Any] = {
            "targets": chunk,
            "mode": "apply",
            "source": str(source),
            "batch_index": int(batch_index),
            "batch_total": int(batch_total),
        }
        if task_run_id is not None:
            batch_payload["task_run_id"] = int(task_run_id)
        if recipe_id is not None:
            batch_payload["recipe_id"] = int(recipe_id)
        job = Job(
            job_type=REAL_ART_REFRESH_JOB_TYPE,
            payload=batch_payload,
            status="PENDING",
            run_after=datetime.now(timezone.utc),
            group_id=f"real_art:{uuid.uuid4().hex[:12]}",
        )
        session.add(job)
        jobs_created += 1
    if update_summary and task_run_id is not None and jobs_created > 0:
        try:
            from services.task_run_history import mutate_task_run_summary

            def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
                summary["real_art"] = {
                    **(summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}),
                    "mode": "apply",
                    "queued": len(targets),
                    "batches_total": jobs_created,
                    "jobs_created": jobs_created,
                }
                return summary

            mutate_task_run_summary(int(task_run_id), _mutator)
        except Exception as exc:
            logger.warning(f"Real art apply summary init failed: {exc}")
    return {
        "ok": True,
        "enqueued": True,
        "target_count": len(targets),
        "jobs_created": jobs_created,
    }


def enqueue_real_art_refresh(
    *,
    layout_art: dict[str, Any] | None = None,
    section_id: int | str | None = None,
    server_type: str | None = None,
    series_ids: list[int] | None = None,
    movie_ids: list[int] | None = None,
    task_run_id: int | None = None,
    recipe_id: int | None = None,
    source: str = "manual",
    async_collect: bool = False,
) -> dict[str, Any]:
    if not real_overlays_enabled():
        return {"ok": True, "enqueued": False, "reason": "disabled"}
    session = get_session()
    try:
        scoped_import = bool(movie_ids or series_ids)
        if async_collect and task_run_id is not None and not scoped_import:
            payload: dict[str, Any] = {
                "layout_art": layout_art,
                "section_id": section_id,
                "server_type": server_type,
                "source": str(source),
                "task_run_id": int(task_run_id),
            }
            if recipe_id is not None:
                payload["recipe_id"] = int(recipe_id)
            job = Job(
                job_type=REAL_ART_COLLECT_JOB_TYPE,
                payload=payload,
                status="PENDING",
                run_after=datetime.now(timezone.utc),
                group_id=f"real_art_collect:{uuid.uuid4().hex[:12]}",
            )
            session.add(job)
            session.commit()
            return {
                "ok": True,
                "enqueued": True,
                "async_collect": True,
                "target_count": 0,
                "jobs_created": 0,
            }
        targets = collect_real_art_targets(
            session,
            layout_art=layout_art,
            section_id=section_id,
            server_type=server_type,
            series_ids=series_ids,
            movie_ids=movie_ids,
        )
        if not targets:
            return {"ok": True, "enqueued": False, "reason": "nothing_to_do", "target_count": 0}
        out = enqueue_real_art_refresh_targets(
            session,
            targets,
            task_run_id=task_run_id,
            recipe_id=recipe_id,
            source=source,
        )
        session.commit()
        return out
    except Exception as exc:
        session.rollback()
        logger.error(f"enqueue_real_art_refresh failed: {exc}", exc_info=True)
        return {"ok": False, "reason": str(exc)}
    finally:
        session.close()


def enqueue_real_art_revert(
    *,
    section_id: int | str,
    server_type: str = "plex",
    task_run_id: int | None = None,
    source: str = "manual_revert",
    recipe_id: int | None = None,
    profile_key: str | None = None,
    entity_types: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    from sqlalchemy import and_, or_

    session = get_session()
    try:
        st = normalize_server_type(server_type)
        sid_key = _section_id_key(section_id)
        q = session.query(RealMediaArtState).filter(
            RealMediaArtState.server_type == st,
            RealMediaArtState.section_id == sid_key,
            RealMediaArtState.status.in_(("applied", "needs_retry")),
        )
        if entity_types:
            q = q.filter(RealMediaArtState.entity_type.in_(tuple(entity_types)))
        if recipe_id is not None:
            pk = str(profile_key or "").strip()
            if pk:
                q = q.filter(
                    or_(
                        RealMediaArtState.recipe_id == int(recipe_id),
                        and_(
                            RealMediaArtState.recipe_id.is_(None),
                            RealMediaArtState.profile_key == pk,
                        ),
                    )
                )
            else:
                q = q.filter(RealMediaArtState.recipe_id == int(recipe_id))
        rows = q.all()
        if not rows:
            logger.info(
                f"Real art revert: no applied rows server={st} section={section_id}",
                extra={"emoji_type": "refresh"},
            )
            return {"ok": True, "enqueued": False, "reason": "no_applied_rows"}
        sid_out: int | str = int(section_id) if str(section_id).isdigit() else str(section_id)
        logger.info(
            f"Real art revert enqueue: server={st} section={sid_out} targets={len(rows)} "
            f"task_run_id={task_run_id}",
            extra={"emoji_type": "refresh"},
        )
        movie_types = {"movie", "placeholder_movie"}
        lib_kind = "movie" if rows and all(str(r.entity_type or "") in movie_types for r in rows) else "show"
        guid_by_rk = _guid_keys_by_rating_key(st, sid_out, library_kind=lib_kind)
        targets = []
        for row in rows:
            eid = int(row.entity_id or 0)
            target: dict[str, Any] = {
                "server_type": st,
                "section_id": sid_out,
                "rating_key": str(row.server_item_id),
                "entity_type": str(row.entity_type),
                "entity_id": eid,
                "source_mode": "arr" if eid > 0 else "server",
                "source_art_url": str(row.source_art_url or "") or None,
                "original_backup_path": str(row.original_backup_path or "") or None,
                "title": str(row.server_item_id),
                "guid_keys": list(guid_by_rk.get(str(row.server_item_id)) or []),
            }
            if row.recipe_id is not None:
                target["recipe_id"] = int(row.recipe_id)
            targets.append(target)
        jobs_created = 0
        batch_total = (len(targets) + _REAL_ART_BATCH_SIZE - 1) // _REAL_ART_BATCH_SIZE
        for batch_index, i in enumerate(range(0, len(targets), _REAL_ART_BATCH_SIZE)):
            chunk = targets[i : i + _REAL_ART_BATCH_SIZE]
            payload: dict[str, Any] = {
                "targets": chunk,
                "mode": "revert",
                "section_id": sid_out,
                "server_type": st,
                "source": str(source),
                "batch_index": int(batch_index),
                "batch_total": int(batch_total),
            }
            if task_run_id is not None:
                payload["task_run_id"] = int(task_run_id)
            job = Job(
                job_type=REAL_ART_REVERT_JOB_TYPE,
                payload=payload,
                status="PENDING",
                run_after=datetime.now(timezone.utc),
                group_id=f"real_art_revert:{section_id}:{uuid.uuid4().hex[:8]}",
            )
            session.add(job)
            jobs_created += 1
        if task_run_id is not None:
            try:
                from services.task_live_progress import publish_real_art_live

                publish_real_art_live(
                    int(task_run_id),
                    phase="reverting",
                    queued=len(targets),
                    batches_done=0,
                    batches_total=jobs_created,
                    reverted=0,
                )
            except Exception as exc:
                logger.warning(f"Real art revert live pre-commit publish failed: {exc}")
        session.commit()
        if task_run_id is not None:
            try:
                from services.task_run_history import mutate_task_run_summary

                def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
                    summary["real_art"] = {
                        **(summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}),
                        "queued": len(targets),
                        "batches_total": jobs_created,
                        "jobs_created": jobs_created,
                        "mode": "revert",
                    }
                    return summary

                mutate_task_run_summary(int(task_run_id), _mutator)
            except Exception as exc:
                logger.warning(f"Real art revert summary init failed: {exc}")
        return {
            "ok": True,
            "enqueued": True,
            "target_count": len(targets),
            "jobs_created": jobs_created,
        }
    except Exception as exc:
        session.rollback()
        return {"ok": False, "reason": str(exc)}
    finally:
        session.close()


def _load_entity(session, target: dict[str, Any]):
    et = str(target.get("entity_type") or "")
    eid = int(target.get("entity_id") or 0)
    if et in ("movie", "placeholder_movie"):
        return session.query(Movie).filter(Movie.id == eid).first(), None, None
    if et == "placeholder_series":
        series = session.query(Series).filter(Series.id == eid).first()
        return None, series, None
    if et == "season":
        season = session.query(Season).filter(Season.id == eid).first()
        series = session.query(Series).filter(Series.id == season.series_id).first() if season else None
        return None, series, season
    if et == "episode":
        ep = session.query(Episode).filter(Episode.id == eid).first()
        if ep is None:
            return None, None, None
        season = session.query(Season).filter(Season.id == ep.season_id).first()
        series = (
            session.query(Series).filter(Series.id == season.series_id).first() if season else None
        )
        return None, series, season
    series = session.query(Series).filter(Series.id == eid).first()
    return None, series, None


def _apply_target(session, target: dict[str, Any]) -> str:
    rk = str(target.get("rating_key") or "")
    server_type = str(target.get("server_type") or "plex")
    sid = target.get("section_id")
    if sid is None:
        sid = 0
    et = str(target.get("entity_type") or "")
    guid_keys = list(target.get("guid_keys") or [])
    eid = int(target.get("entity_id") or 0)
    arr_movie, arr_series, arr_season = None, None, None
    arr_episode: Episode | None = None
    eps: list[Any] | None = None
    if et == "episode" and eid > 0:
        arr_episode = session.query(Episode).filter(Episode.id == eid).first()
        if arr_episode is not None:
            arr_season = session.query(Season).filter(Season.id == arr_episode.season_id).first()
            if arr_season is not None:
                arr_series = (
                    session.query(Series).filter(Series.id == arr_season.series_id).first()
                )
    elif eid > 0:
        arr_movie, arr_series, arr_season = _load_entity(session, target)
    if arr_series is not None:
        eps = _series_episodes_with_files(session, int(arr_series.id))
    sn_val = target.get("season_number")
    season_num = int(sn_val) if sn_val is not None else None
    en_val = target.get("episode_number")
    episode_num = int(en_val) if en_val is not None else None
    recipe_id_raw = target.get("recipe_id")
    try:
        recipe_id_apply = int(recipe_id_raw) if recipe_id_raw is not None else None
    except (TypeError, ValueError):
        recipe_id_apply = None
    overwrite_apply = target.get("overwrite_manual")
    if overwrite_apply is not None:
        overwrite_apply = bool(overwrite_apply)
    composed = _compose_player_first_overlay(
        session,
        server_type=server_type,
        section_id=sid,
        rating_key=rk,
        entity_type=et,
        guid_keys=guid_keys,
        title=str(target.get("title") or ""),
        profile_key=str(target.get("profile_key") or "") or None,
        fingerprint_only=False,
        parent_rating_key=str(target.get("parent_rating_key") or ""),
        show_title=str(target.get("show_title") or ""),
        season_number=season_num,
        episode_number=episode_num,
        arr_movie=arr_movie,
        arr_series=arr_series,
        arr_season=arr_season,
        arr_episode=arr_episode,
        episodes_with_files=eps,
        recipe_id=recipe_id_apply,
        overwrite_manual=overwrite_apply,
    )
    jpeg = composed.jpeg
    pk = composed.profile_key
    source_url = composed.source_url
    fp = composed.fingerprint
    server_backup_path = composed.backup_path
    if not jpeg:
        _record_apply_failure(
            session,
            server_type=server_type,
            section_id=sid,
            rating_key=rk,
            entity_type=et,
            entity_id=eid,
            last_error="compose_failed",
            profile_key=pk,
            desired_fingerprint=fp,
        )
        return "compose_failed"
    digest = jpeg_sha256(jpeg)
    state = _lookup_state(session, server_type=server_type, section_id=sid, rating_key=rk)
    if state and state.desired_fingerprint == fp and state.uploaded_jpeg_sha256 == digest:
        return "unchanged"
    backup_path: str | None = server_backup_path
    if backup_path is None:
        if state and str(state.original_backup_path or "").strip():
            backup_path = str(state.original_backup_path).strip()
        elif str(target.get("original_backup_path") or "").strip():
            backup_path = str(target.get("original_backup_path")).strip()
    prev_thumb: str | None = None
    if state and str(state.uploaded_thumb_token or "").strip():
        prev_thumb = str(state.uploaded_thumb_token).strip()
    else:
        prev_thumb = fetch_thumb_token(server_type, rk)
    _real_art_release_handler_session(session)
    if et == "episode":
        upload_ok = upload_episode_thumb_jpeg(server_type, rk, jpeg)
    else:
        upload_ok = upload_poster_jpeg(server_type, rk, jpeg)
    if not upload_ok:
        fail_sess = get_session()
        try:
            _record_apply_failure(
                fail_sess,
                server_type=server_type,
                section_id=sid,
                rating_key=rk,
                entity_type=et,
                entity_id=eid,
                last_error="upload_failed",
                profile_key=pk,
                desired_fingerprint=fp,
            )
            fail_sess.commit()
        finally:
            fail_sess.close()
        return "upload_failed"
    thumb = fetch_thumb_token_after_poster_change(server_type, rk, previous_token=prev_thumb)
    if not thumb:
        thumb = prev_thumb
    write_sess = get_session()
    try:
        _upsert_state(
            write_sess,
            server_type=server_type,
            section_id=sid,
            rating_key=rk,
            entity_type=et,
            entity_id=eid,
            profile_key=pk,
            layout_hash=profile_layout_fingerprint(pk),
            source_art_url=source_url,
            desired_fingerprint=fp,
            uploaded_jpeg_sha256=digest,
            uploaded_thumb_token=thumb,
            status="applied",
            last_error=None,
            original_backup_path=backup_path,
            recipe_id=recipe_id_apply,
        )
        applied_state = _lookup_state(
            write_sess, server_type=server_type, section_id=sid, rating_key=rk
        )
        if applied_state is not None:
            from services.overlay_metadata_recheck import stamp_real_art_content_checked_on_apply

            stamp_real_art_content_checked_on_apply(write_sess, applied_state)
        write_sess.commit()
    finally:
        write_sess.close()
    return "applied"


def _revert_target(session, target: dict[str, Any]) -> str:
    from services.real_art_compose import compose_clean_jpeg_from_url
    from services.real_art_metadata_cache import iter_clean_revert_source_candidates

    rk = str(target.get("rating_key") or "")
    server_type = str(target.get("server_type") or "plex")
    sid = target.get("section_id")
    if sid is None:
        sid = 0
    title = str(target.get("title") or rk or "")
    source_mode = str(target.get("source_mode") or "arr").strip().lower()
    clean_source = ""
    jpeg: bytes | None = None
    catalog_poster_url: str | None = None
    state = _lookup_state(session, server_type=server_type, section_id=sid, rating_key=rk)
    backup_path = (
        str(target.get("original_backup_path") or "").strip()
        or (str(state.original_backup_path or "").strip() if state else "")
    )
    overlay_sha = str(state.uploaded_jpeg_sha256 or "").strip() if state else ""
    guid_keys = list(target.get("guid_keys") or [])
    entity_type = str(target.get("entity_type") or "movie")
    eid = int(target.get("entity_id") or 0)
    arr_movie, arr_series, arr_season = None, None, None
    if eid > 0:
        arr_movie, arr_series, arr_season = _load_entity(session, target)
    if jpeg is None and entity_type == "placeholder_movie" and arr_movie is not None:
        import os

        from services.placeholder_poster_art import POSTER_GRID_JPEG
        from services.real_art_compose import jpeg_sha256

        folder = str(getattr(arr_movie, "placeholder_folder", "") or "").strip()
        if folder:
            grid = os.path.join(os.path.abspath(folder), POSTER_GRID_JPEG)
            if os.path.isfile(grid):
                try:
                    with open(grid, "rb") as fh:
                        candidate = fh.read()
                    if candidate and not (overlay_sha and jpeg_sha256(candidate) == overlay_sha):
                        jpeg = candidate
                        clean_source = "placeholder poster-grid"
                except OSError:
                    pass
    item = fetch_server_library_item(
        server_type,
        section_id=sid,
        item_id=rk,
        entity_type=entity_type,
        guid_keys=guid_keys,
    )
    revert_candidates: list[tuple[str, str]] = []
    if item is not None:
        revert_candidates = iter_clean_revert_source_candidates(
            session,
            item,
            existing_backup_path=backup_path or None,
            overlay_sha256=overlay_sha or None,
            arr_movie=arr_movie,
            arr_series=arr_series,
            arr_season=arr_season,
        )
        row = get_or_fetch_metadata_row(session, item, fetch_if_missing=False)
        if row:
            cat = str(row.localized_poster_url or row.poster_url or "").strip()
            if cat.startswith("http"):
                catalog_poster_url = cat
    for label, url in revert_candidates:
        candidate, _url = compose_clean_jpeg_from_url(url)
        if candidate and overlay_sha and jpeg_sha256(candidate) == overlay_sha:
            logger.debug(
                f"Real art revert: skip overlay hash match rating_key={rk} source={label}",
                extra={"emoji_type": "debug"},
            )
            continue
        if candidate:
            jpeg = candidate
            clean_source = label
            break
    if not jpeg and item is None:
        if arr_movie is not None or arr_series is not None or arr_season is not None:
            candidate, _url = compose_clean_catalog_jpeg(
                movie=arr_movie, series=arr_series, season=arr_season
            )
            if candidate and not (overlay_sha and jpeg_sha256(candidate) == overlay_sha):
                jpeg = candidate
                clean_source = "revert arr catalog (server item unavailable)"
    if not jpeg and not revert_candidates:
        clean_source = f"revert no clean source backup={bool(backup_path)}"
        logger.warning(
            f"Real art revert: no revert candidates rating_key={rk} section={sid}",
            extra={"emoji_type": "warning"},
        )
    logger.debug(
        f'Real art revert target server={server_type} section={sid} rating_key={rk} '
        f'"{title}" mode={source_mode} {clean_source} clean_jpeg_bytes={len(jpeg) if jpeg else 0}',
        extra={"emoji_type": "refresh"},
    )
    _real_art_release_handler_session(session)
    reverted_ok = False
    if entity_type == "episode":
        if jpeg:
            reverted_ok = revert_episode_thumb(server_type, rk, clean_jpeg=jpeg, catalog_poster_url=None)
        elif catalog_poster_url:
            reverted_ok = revert_episode_thumb(
                server_type,
                rk,
                clean_jpeg=None,
                catalog_poster_url=catalog_poster_url,
            )
    elif jpeg:
        reverted_ok = revert_poster(server_type, rk, clean_jpeg=jpeg, catalog_poster_url=None)
    elif catalog_poster_url:
        reverted_ok = revert_poster(
            server_type,
            rk,
            clean_jpeg=None,
            catalog_poster_url=catalog_poster_url,
        )
        if reverted_ok:
            clean_source = f"{clean_source} via provider emergency"
    write_sess = get_session()
    try:
        if reverted_ok:
            row = _lookup_state(write_sess, server_type=server_type, section_id=sid, rating_key=rk)
            if row:
                row.status = "reverted"
                row.uploaded_thumb_token = None
                row.desired_fingerprint = ""
                row.last_error = None
                row.updated_at = func.now()
                write_sess.add(row)
            write_sess.commit()
            logger.debug(
                f"Real art revert ok server={server_type} rating_key={rk} "
                f"bytes={len(jpeg) if jpeg else 0}",
                extra={"emoji_type": "refresh"},
            )
            return "reverted"
        logger.warning(
            f"Real art revert upload failed server={server_type} rating_key={rk}",
            extra={"emoji_type": "warning"},
        )
        _mark_overlay_state_retry_after_partial_revert(
            write_sess,
            server_type=server_type,
            section_id=sid,
            rating_key=rk,
            last_error="revert_upload_failed",
        )
        write_sess.commit()
        return "upload_failed"
    finally:
        write_sess.close()


def process_real_art_job(session, job: Job) -> dict[str, Any]:
    from services.task_run_cancel import TaskRunCancelled, ensure_task_run_not_cancelled, task_run_cancel_scope

    payload = job.payload if isinstance(job.payload, dict) else {}
    mode = str(payload.get("mode") or "apply").strip().lower()
    targets = list(payload.get("targets") or [])
    if mode == "revert":
        logger.debug(
            f"Real art revert batch job_id={job.id} targets={len(targets)} task_run_id={payload.get('task_run_id')}",
            extra={"emoji_type": "refresh"},
        )
    stats = {"applied": 0, "skipped": 0, "failed": 0, "reverted": 0, "unlock_only": 0}
    task_run_id = payload.get("task_run_id")
    recipe_id_raw = payload.get("recipe_id")
    recipe_id = int(recipe_id_raw) if recipe_id_raw is not None else None
    tid = int(task_run_id) if task_run_id is not None else None
    total = len(targets)
    try:
        batch_index = int(payload.get("batch_index") or 0)
    except (TypeError, ValueError):
        batch_index = 0
    try:
        batch_total = int(payload.get("batch_total") or 0)
    except (TypeError, ValueError):
        batch_total = 0
    batch_label = (
        f"Batch {batch_index + 1} of {batch_total}"
        if batch_total > 0
        else f"Batch {batch_index + 1}"
    )
    if tid is not None and total > 0:
        _publish_real_art_batch_live(
            tid,
            batch_index=batch_index,
            done=0,
            total=total,
            status="working",
            label=batch_label,
            phase="reverting" if mode == "revert" else "uploading",
            recipe_id=recipe_id,
        )
    try:
        with task_run_cancel_scope(tid):
            _process_real_art_targets_loop(
                session,
                mode=mode,
                targets=targets,
                stats=stats,
                task_run_id=task_run_id,
                tid=tid,
                total=total,
                batch_index=batch_index,
                batch_label=batch_label,
                recipe_id=recipe_id,
            )
    except TaskRunCancelled:
        session.commit()
        if tid is not None:
            try:
                _accumulate_real_art_batch_stats(session, tid, stats)
            except Exception:
                pass
        return _finish_real_art_task_cancelled(session, tid)
    if tid is not None and total > 0:
        batch_status = "done"
        _publish_real_art_batch_live(
            tid,
            batch_index=batch_index,
            done=total,
            total=total,
            status=batch_status,
            label=batch_label,
            recipe_id=recipe_id,
        )
    finish_sess = get_session()
    try:
        if task_run_id is not None:
            try:
                _accumulate_real_art_batch_stats(
                    finish_sess,
                    int(task_run_id),
                    stats,
                    recipe_id=recipe_id,
                    items_processed=total,
                    completed_batch_index=batch_index,
                )
                _publish_real_art_live_from_task_summary(
                    finish_sess, int(task_run_id), recipe_id=recipe_id
                )
            except Exception as exc:
                logger.warning(f"Real art job finish hook failed job_id={job.id}: {exc}")
        finish_sess.commit()
        if task_run_id is not None:
            try:
                try_complete_real_art_task_run(
                    finish_sess, int(task_run_id), exclude_job_id=int(job.id)
                )
            except Exception as exc:
                logger.warning(f"Real art task completion after commit failed job_id={job.id}: {exc}")
    finally:
        finish_sess.close()
    try:
        if getattr(session, "is_active", False):
            session.commit()
    except Exception:
        pass
    if mode == "revert":
        logger.info(
            f"Real art revert batch done job_id={job.id} targets={total} reverted={stats.get('reverted', 0)} "
            f"unlock_only={stats.get('unlock_only', 0)} failed={stats.get('failed', 0)} skipped={stats.get('skipped', 0)}",
            extra={"emoji_type": "refresh"},
        )
    else:
        logger.info(
            f"Real art upload batch done job_id={job.id} targets={total} applied={stats.get('applied', 0)} "
            f"skipped={stats.get('skipped', 0)} failed={stats.get('failed', 0)}",
            extra={"emoji_type": "refresh"},
        )
    return {"ok": True, **stats, "scanned": total}


def _process_real_art_targets_loop(
    session,
    *,
    mode: str,
    targets: list[dict[str, Any]],
    stats: dict[str, Any],
    task_run_id: Any,
    tid: int | None,
    total: int,
    batch_index: int = 0,
    batch_label: str = "",
    recipe_id: int | None = None,
) -> None:
    from services.task_run_cancel import ensure_task_run_not_cancelled

    for idx, target in enumerate(targets):
        if tid is not None:
            ensure_task_run_not_cancelled(tid)
        if not isinstance(target, dict):
            stats["skipped"] += 1
            continue
        rk = str(target.get("rating_key") or "")
        server_type = str(target.get("server_type") or "plex")
        sid = target.get("section_id")
        if sid is None:
            sid = 0
        section_title = _section_title_for_id(server_type, sid)
        title = str(target.get("title") or rk or "unknown")
        et = str(target.get("entity_type") or "")
        target_sess = get_session()
        try:
            if mode == "revert":
                outcome = _revert_target(target_sess, target)
                if outcome == "reverted":
                    stats["reverted"] += 1
                    decision, reason = "revert", outcome
                elif outcome == "unlock_only":
                    stats["unlock_only"] += 1
                    decision, reason = "partial", outcome
                else:
                    stats["failed"] += 1
                    decision, reason = "fail", outcome
                _real_art_log_item(
                    phase="revert",
                    section_id=sid,
                    section_title=section_title,
                    entity_type=et,
                    title=title,
                    rating_key=rk or None,
                    decision=decision,
                    reason=reason,
                )
            else:
                outcome = _apply_target(target_sess, target)
                if outcome == "applied":
                    stats["applied"] += 1
                    decision, reason = "apply", "server_poster_uploaded"
                elif outcome == "unchanged":
                    stats["skipped"] += 1
                    decision, reason = "skip", "unchanged_fingerprint_and_jpeg"
                elif outcome == "compose_failed":
                    stats["failed"] += 1
                    decision, reason = "skip", "compose_failed_no_poster_art"
                elif outcome == "upload_failed":
                    stats["failed"] += 1
                    decision, reason = "fail", "upload_failed"
                else:
                    stats["failed"] += 1
                    decision, reason = "fail", "upload_failed"
                _real_art_log_item(
                    phase="apply",
                    section_id=sid,
                    section_title=section_title,
                    entity_type=et,
                    title=title,
                    rating_key=rk or None,
                    decision=decision,
                    reason=reason,
                )
        except Exception as exc:
            try:
                target_sess.rollback()
            except Exception:
                pass
            stats["failed"] += 1
            err = str(exc)[:200]
            logger.warning(f"real_art target failed: {exc}", extra={"emoji_type": "warning"})
            log_phase = "revert" if str(mode or "").strip().lower() == "revert" else "apply"
            _real_art_log_item(
                phase=log_phase,
                section_id=sid,
                section_title=section_title,
                entity_type=et,
                title=title,
                rating_key=rk or None,
                decision="fail",
                reason=f"exception:{err}",
            )
        finally:
            try:
                if getattr(target_sess, "is_active", False):
                    target_sess.commit()
            except Exception:
                try:
                    target_sess.rollback()
                except Exception:
                    pass
            try:
                target_sess.close()
            except Exception:
                pass
        if tid is not None:
            try:
                _publish_real_art_upload_tick(
                    session,
                    tid,
                    batch_stats=stats,
                    batch_index=batch_index,
                    item_done=idx + 1,
                    item_total=total,
                    batch_label=batch_label or f"Batch {batch_index + 1}",
                    recipe_id=recipe_id,
                )
            except Exception as exc:
                logger.debug(f"Real art upload live tick skipped: {exc}", extra={"emoji_type": "debug"})
        time.sleep(0.05)


def _pending_real_art_jobs_for_task(
    session,
    task_run_id: int,
    *,
    exclude_job_id: int | None = None,
) -> int:
    tid = int(task_run_id)
    pending = 0
    pending_types = [REAL_ART_REFRESH_JOB_TYPE, REAL_ART_REVERT_JOB_TYPE, REAL_ART_COLLECT_JOB_TYPE]
    try:
        from services.source_of_truth.placeholder_art_revert import PLACEHOLDER_ART_REVERT_JOB_TYPE

        pending_types.append(PLACEHOLDER_ART_REVERT_JOB_TYPE)
    except Exception:
        pass
    q = session.query(Job).filter(
        Job.job_type.in_(pending_types),
        Job.status.in_(["PENDING", "CLAIMED"]),
    )
    if exclude_job_id is not None:
        q = q.filter(Job.id != int(exclude_job_id))
    rows = q.all()
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        try:
            if int(payload.get("task_run_id") or 0) == tid:
                pending += 1
        except (TypeError, ValueError):
            continue
    return pending


def _accumulate_real_art_batch_stats(
    session,
    task_run_id: int,
    stats: dict[str, Any],
    *,
    recipe_id: int | None = None,
    items_processed: int | None = None,
    completed_batch_index: int | None = None,
) -> None:
    from services.task_run_history import mutate_task_run_summary

    def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
        block = summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}
        for key in ("applied", "skipped", "failed", "reverted", "unlock_only"):
            block[key] = int(block.get(key) or 0) + int(stats.get(key) or 0)
        block["batches_done"] = int(block.get("batches_done") or 0) + 1
        summary["real_art"] = block
        try:
            from services.overlay_sync_live import bump_overlay_recipe_art_progress, is_overlay_sync_task

            if is_overlay_sync_task(int(task_run_id)) and recipe_id is not None:
                delta = items_processed
                if delta is None:
                    delta = int(stats.get("applied") or 0) + int(stats.get("skipped") or 0) + int(
                        stats.get("failed") or 0
                    )
                summary = bump_overlay_recipe_art_progress(
                    summary,
                    recipe_id=int(recipe_id),
                    items_processed=int(delta or 0),
                    batches_done_inc=1,
                    failed_inc=int(stats.get("failed") or 0),
                    completed_batch_index=completed_batch_index,
                )
        except Exception:
            pass
        return summary

    mutate_task_run_summary(int(task_run_id), _mutator)


def try_complete_real_art_task_run(
    session,
    task_run_id: int,
    *,
    exclude_job_id: int | None = None,
) -> bool:
    from services.task_run_history import finish_task_run, mutate_task_run_summary

    tid = int(task_run_id)
    try:
        from services.overlay_sync_live import is_overlay_sync_task
        from services.task_run_phases import try_complete_overlay_sync_task_run

        if is_overlay_sync_task(tid):
            return try_complete_overlay_sync_task_run(tid, exclude_job_id=exclude_job_id)
    except Exception:
        pass
    from services.postgres.models import ScheduledTaskRun

    run_row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == tid).first()
    if not run_row or str(run_row.status or "").lower() != "working":
        return False
    if _pending_real_art_jobs_for_task(session, tid, exclude_job_id=exclude_job_id) > 0:
        return False

    summary: dict[str, Any] = {"real_art": {}}

    def _read(summary_in: dict[str, Any]) -> dict[str, Any]:
        nonlocal summary
        summary = dict(summary_in)
        return summary_in

    try:
        mutate_task_run_summary(tid, _read)
    except Exception as exc:
        logger.warning(f"Real art task summary read failed task_run_id={tid}: {exc}")
    block = summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}
    failed = int(block.get("failed") or 0)
    reverted = int(block.get("reverted") or 0)
    status = "failed" if failed > 0 else "done"
    try:
        from services.task_live_progress import publish_real_art_live

        batches_total = int(block.get("batches_total") or block.get("jobs_created") or 0)
        batches_done = int(block.get("batches_done") or 0) or batches_total
        block_done = dict(block)
        block_done["batches_done"] = batches_done
        block_done["failed"] = failed
        reverting = str(block.get("mode") or "").strip().lower() == "revert"
        publish_real_art_live(
            tid,
            **_real_art_live_publish_kwargs(
                block_done,
                phase="reverting" if reverting else "done",
            ),
            replace_active_units=True,
        )
    except Exception as exc:
        logger.warning(f"Real art task complete live publish failed task_run_id={tid}: {exc}")
    # Do not pass a full summary snapshot: it can carry stale ``live`` and undo the
    # phase=done publish immediately above.
    finish_task_run(tid, status=status, summary={"real_art": block})
    return True


def _finish_real_art_task_cancelled(
    session,
    task_run_id: int | None,
    *,
    collect_stats: dict[str, int] | None = None,
) -> dict[str, Any]:
    from services.task_run_history import finish_task_run, mark_summary_interrupted, mutate_task_run_summary
    from services.postgres.models import ScheduledTaskRun

    tid = int(task_run_id) if task_run_id is not None else 0
    if tid <= 0:
        return {"ok": True, "cancelled": True}

    if collect_stats is not None:

        def _persist_collect(summary: dict[str, Any]) -> dict[str, Any]:
            summary["real_art"] = {
                **(summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}),
                "scanned": int(collect_stats.get("scanned") or 0),
                "queued": int(collect_stats.get("queued") or 0),
                "unchanged": int(collect_stats.get("unchanged") or 0),
                "skipped_other": int(collect_stats.get("skipped_other") or 0),
                "scan_total": int(collect_stats.get("scan_total") or 0),
                "mode": "apply",
            }
            return summary

        try:
            mutate_task_run_summary(tid, _persist_collect)
        except Exception as exc:
            logger.warning(f"Real art collect cancel summary merge failed task_run_id={tid}: {exc}")

    row = session.query(ScheduledTaskRun).filter(ScheduledTaskRun.id == tid).first()
    if row and str(row.status or "").lower() == "stopped":
        return {"ok": True, "cancelled": True}

    existing = row.summary if row and isinstance(row.summary, dict) else {}
    summary = mark_summary_interrupted(
        dict(existing),
        ended_at=datetime.now(timezone.utc),
        reason="stopped_by_user",
    )
    finish_task_run(tid, status="stopped", summary=summary, error_message="stopped_by_user")
    return {"ok": True, "cancelled": True}


def process_real_art_collect_job(session, job: Job) -> dict[str, Any]:
    from services.task_run_cancel import TaskRunCancelled, task_run_cancel_scope

    payload = job.payload if isinstance(job.payload, dict) else {}
    task_run_id = payload.get("task_run_id")
    recipe_id_raw = payload.get("recipe_id")
    recipe_id = int(recipe_id_raw) if recipe_id_raw is not None else None
    layout_art = payload.get("layout_art")
    section_id = payload.get("section_id")
    server_type = payload.get("server_type")
    source = str(payload.get("source") or "manual")
    jobs_created = [0]
    queued_count = [0]
    collect_stats: dict[str, int] = {
        "scanned": 0,
        "queued": 0,
        "unchanged": 0,
        "skipped_other": 0,
        "scan_total": 0,
    }
    tid = int(task_run_id) if task_run_id is not None else None
    try:
        with task_run_cancel_scope(tid):
            collect_real_art_targets(
                session,
                layout_art=layout_art if isinstance(layout_art, dict) else None,
                section_id=section_id,
                server_type=str(server_type).strip() if server_type else None,
                fingerprint_only=True,
                stream_batches=True,
                task_run_id=tid,
                source=source,
                jobs_created=jobs_created,
                queued_total=queued_count,
                collect_stats=collect_stats,
            )
    except TaskRunCancelled:
        session.commit()
        return _finish_real_art_task_cancelled(session, tid, collect_stats=collect_stats)

    session.commit()
    tid = int(task_run_id) if task_run_id is not None else None
    if tid is not None:
        from services.task_run_history import mutate_task_run_summary
        from services.task_live_progress import publish_real_art_live

        def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
            summary["real_art"] = {
                **(summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}),
                "scanned": int(collect_stats.get("scanned") or 0),
                "queued": int(collect_stats.get("queued") or 0),
                "unchanged": int(collect_stats.get("unchanged") or 0),
                "skipped_other": int(collect_stats.get("skipped_other") or 0),
                "scan_total": int(collect_stats.get("scan_total") or 0),
                "jobs_created": jobs_created[0],
                "batches_total": jobs_created[0],
                "mode": "apply",
            }
            return summary

        mutate_task_run_summary(tid, _mutator)
        scanned = int(collect_stats.get("scanned") or 0)
        queued = int(collect_stats.get("queued") or 0)
        phase_out = "uploading" if jobs_created[0] > 0 else "done"
        publish_real_art_live(
            tid,
            recipe_id=recipe_id,
            phase=phase_out,
            scanned=scanned,
            queued=queued,
            scan_total=int(collect_stats.get("scan_total") or 0) or scanned,
            scan_unchanged=int(collect_stats.get("unchanged") or 0),
            scan_skipped=int(collect_stats.get("skipped_other") or 0),
            batches_done=jobs_created[0] if jobs_created[0] <= 0 else 0,
            batches_total=jobs_created[0],
        )
    if tid is not None and jobs_created[0] <= 0:
        try:
            from services.overlay_sync_live import is_overlay_sync_task

            if not is_overlay_sync_task(tid):
                try_complete_real_art_task_run(session, tid, exclude_job_id=int(job.id))
        except Exception as exc:
            logger.warning(f"Real art collect task completion failed job_id={job.id}: {exc}")
    return {
        "ok": True,
        "jobs_created": jobs_created[0],
        "queued": queued_count[0],
    }


def execute_real_art_apply_scope(
    *,
    apply_scope: str,
    layout_art: dict[str, Any] | None = None,
    source: str = "settings_save",
) -> dict[str, Any]:
    scope = str(apply_scope or "future").strip().lower()
    if scope == "future":
        return {"ok": True, "enqueued": False, "scope": scope}
    if scope != "now":
        return {"ok": True, "enqueued": False, "scope": scope, "reason": "deferred"}
    task_run_id = None
    try:
        from services.task_run_history import begin_task_run, finish_task_run

        task_run_id = begin_task_run(task_key="real_art_refresh", trigger=str(source))
    except Exception:
        task_run_id = None
    out = enqueue_real_art_refresh(
        layout_art=layout_art,
        task_run_id=task_run_id,
        source=source,
        async_collect=task_run_id is not None,
    )
    if task_run_id is not None:
        try:
            from services.task_run_history import finish_task_run
            from services.task_live_progress import publish_real_art_live

            if out.get("async_collect"):
                publish_real_art_live(int(task_run_id), phase="scanning", scanned=0, queued=0, batches_total=0)
            elif not out.get("enqueued"):
                finish_task_run(
                    int(task_run_id),
                    status="done" if out.get("ok") else "failed",
                    summary={"real_art": out},
                )
            elif out.get("jobs_created") and not out.get("async_collect"):
                publish_real_art_live(
                    int(task_run_id),
                    phase="uploading",
                    scanned=0,
                    queued=int(out.get("target_count") or 0),
                    batches_total=int(out.get("jobs_created") or 0),
                )
        except Exception:
            pass
    return {**out, "scope": scope, "task_run_id": task_run_id}


def schedule_real_art_after_movie_import(movie_row_id: int) -> None:
    if not real_overlays_enabled():
        return
    session = get_session()
    try:
        payload = {
            "targets": [],
            "movie_ids": [int(movie_row_id)],
            "layout_art": {"kinds": ["movie"], "variants": ["default"]},
            "source": "movie_imported",
        }
        job = Job(
            job_type=REAL_ART_REFRESH_JOB_TYPE,
            payload=payload,
            status="PENDING",
            run_after=datetime.now(timezone.utc) + timedelta(seconds=75),
            group_id=f"real_art:movie:{movie_row_id}:{uuid.uuid4().hex[:6]}",
        )
        session.add(job)
        session.commit()
    except Exception:
        session.rollback()
    finally:
        session.close()


def process_real_art_refresh_job(session, job: Job) -> dict[str, Any]:
    payload = job.payload if isinstance(job.payload, dict) else {}
    if payload.get("movie_ids") and not payload.get("targets"):
        mids = [int(x) for x in payload.get("movie_ids") or []]
        layout_art = payload.get("layout_art")
        targets = collect_real_art_targets(session, layout_art=layout_art, movie_ids=mids)
        payload = {**payload, "targets": targets, "mode": "apply"}
        job.payload = payload
        session.add(job)
        session.flush()
    return process_real_art_job(session, job)


def process_real_art_revert_job(session, job: Job) -> dict[str, Any]:
    return process_real_art_job(session, job)


def enqueue_real_art_calendar_series(series_ids: list[int] | None) -> dict[str, Any]:
    """Real overlays no longer follow calendar Coming Soon (Released profile only)."""
    _ = series_ids
    return {"ok": True, "enqueued": False}


def placeholder_section_id_set() -> set[int]:
    return {int(x) for x in all_plex_section_ids() if int(x) > 0}