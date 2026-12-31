"""Recipe-scoped placeholder overlay compose and library filtering."""

from __future__ import annotations

import os
from contextvars import ContextVar
from typing import Any

from core.logger import logger

_active_recipe_id: ContextVar[int | None] = ContextVar("placeholder_overlay_recipe_id", default=None)


def set_active_overlay_recipe_id(recipe_id: int | None) -> object:
    return _active_recipe_id.set(int(recipe_id) if recipe_id is not None else None)


def reset_active_overlay_recipe_id(token: object) -> None:
    try:
        _active_recipe_id.reset(token)
    except Exception:
        pass


def active_overlay_recipe_id() -> int | None:
    raw = _active_recipe_id.get()
    return int(raw) if raw is not None else None


def placeholder_folder_for_art(placeholder: Any, *, movie: Any = None, series: Any = None) -> str | None:
    path = str(getattr(placeholder, "path", "") or "").strip()
    if path:
        if movie is not None:
            return os.path.dirname(os.path.abspath(path))
        if series is not None:
            folder = getattr(series, "placeholder_folder", None)
            if folder:
                return str(folder)
            return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path))))
        return os.path.dirname(os.path.abspath(path))
    if series is not None:
        folder = getattr(series, "placeholder_folder", None)
        if folder:
            return str(folder)
    return None


def _placeholder_slot_media_type(placeholder: Any) -> str | None:
    if getattr(placeholder, "movie_id", None):
        return "movie"
    if getattr(placeholder, "episode_id", None):
        return "episode"
    if getattr(placeholder, "series_id", None):
        return "tv"
    return None


def _bulk_placeholder_entity_maps(session, rows: list[Any]) -> dict[str, Any]:
    from services.postgres.models import Episode, Movie, Placeholder, Season, Series

    movie_ids = {int(ph.movie_id) for ph in rows if getattr(ph, "movie_id", None)}
    episode_ids = {int(ph.episode_id) for ph in rows if getattr(ph, "episode_id", None)}
    series_ids = {int(ph.series_id) for ph in rows if getattr(ph, "series_id", None)}

    movies = (
        {int(m.id): m for m in session.query(Movie).filter(Movie.id.in_(movie_ids)).all()}
        if movie_ids
        else {}
    )
    episodes = (
        {int(e.id): e for e in session.query(Episode).filter(Episode.id.in_(episode_ids)).all()}
        if episode_ids
        else {}
    )
    series_by_id = (
        {int(s.id): s for s in session.query(Series).filter(Series.id.in_(series_ids)).all()}
        if series_ids
        else {}
    )
    for ep in episodes.values():
        if ep.season_id:
            season = session.query(Season).filter(Season.id == int(ep.season_id)).first()
            if season and season.series_id:
                sid = int(season.series_id)
                if sid not in series_by_id:
                    srow = session.query(Series).filter(Series.id == sid).first()
                    if srow:
                        series_by_id[sid] = srow
    return {
        "movies": movies,
        "episodes": episodes,
        "series_by_id": series_by_id,
        "season_by_id": {},  # lazy below when needed
    }


def _series_for_placeholder(
    ph: Any,
    *,
    episodes: dict[int, Any],
    series_by_id: dict[int, Any],
    session,
) -> Any | None:
    from services.postgres.models import Season

    if getattr(ph, "series_id", None):
        return series_by_id.get(int(ph.series_id))
    ep = episodes.get(int(ph.episode_id)) if getattr(ph, "episode_id", None) else None
    if ep and ep.season_id:
        season = session.query(Season).filter(Season.id == int(ep.season_id)).first()
        if season and season.series_id:
            return series_by_id.get(int(season.series_id))
    return None


def resolve_overlay_recipe_id_for_placeholder(
    session,
    placeholder_id: int,
    *,
    entity_maps: dict[str, Any] | None = None,
    coming_soon_ids: set[int] | None = None,
) -> int | None:
    """Map one placeholder to its overlay recipe via library slot + released vs coming soon."""
    from services.postgres.models import OverlayLibraryAttachment, OverlayRecipe, Placeholder

    pid = int(placeholder_id)
    if entity_maps is None:
        row = (
            session.query(Placeholder)
            .filter(Placeholder.id == pid, Placeholder.has_placeholder == True)  # noqa: E712
            .first()
        )
        if row is None:
            return None
        entity_maps = _bulk_placeholder_entity_maps(session, [row])
        rows = [row]
    else:
        rows = entity_maps.get("_rows") or []
        row = next((ph for ph in rows if int(ph.id) == pid), None)
        if row is None:
            row = (
                session.query(Placeholder)
                .filter(Placeholder.id == pid, Placeholder.has_placeholder == True)  # noqa: E712
                .first()
            )
            if row is None:
                return None

    movies = entity_maps.get("movies") or {}
    episodes = entity_maps.get("episodes") or {}
    series_by_id = entity_maps.get("series_by_id") or {}

    media_type = _placeholder_slot_media_type(row)
    if not media_type:
        return None

    if coming_soon_ids is None:
        from services.source_of_truth.placeholder_art_reconciler import collect_coming_soon_placeholder_ids

        coming_soon_ids = set(collect_coming_soon_placeholder_ids(session))
    variant = "coming_soon" if pid in coming_soon_ids else "default"

    movie = movies.get(int(row.movie_id)) if row.movie_id else None
    series = _series_for_placeholder(
        row, episodes=episodes, series_by_id=series_by_id, session=session
    )
    folder = placeholder_folder_for_art(row, movie=movie, series=series)
    if not folder:
        return None

    candidates = (
        session.query(OverlayLibraryAttachment)
        .join(OverlayRecipe, OverlayRecipe.id == OverlayLibraryAttachment.recipe_id)
        .filter(
            OverlayLibraryAttachment.lane == "placeholder",
            OverlayLibraryAttachment.media_type == media_type,
            OverlayLibraryAttachment.variant == variant,
            OverlayRecipe.enabled == True,  # noqa: E712
        )
        .all()
    )
    for att in candidates:
        if attachment_matches_folder(att, folder):
            return int(att.recipe_id)
    return None


def attachment_matches_folder(
    attachment: Any,
    folder: str,
) -> bool:
    if not folder:
        return False
    from services.library_destinations import placeholder_library_for_folder

    def _sid(raw: object) -> str:
        text = str(raw or "").strip()
        return str(int(text)) if text.isdigit() else text

    st = str(getattr(attachment, "server_type", "") or "").strip().lower()
    sid = _sid(getattr(attachment, "section_id", ""))
    lib_id = placeholder_library_for_folder(folder, st)
    if lib_id is None:
        return False
    return sid == _sid(lib_id)


def filter_placeholder_ids_for_recipe_attachments(
    session,
    placeholder_ids: list[int],
    attachments: list[Any],
) -> list[int]:
    """Keep ids whose resolved recipe matches the recipe owning these attachments."""
    if not placeholder_ids or not attachments:
        return []
    from services.postgres.models import Placeholder

    try:
        target_recipe_id = int(getattr(attachments[0], "recipe_id", 0) or 0)
    except (TypeError, ValueError):
        return []
    if target_recipe_id <= 0:
        return []

    pids = sorted({int(x) for x in placeholder_ids if x is not None and int(x) > 0})
    rows = (
        session.query(Placeholder)
        .filter(Placeholder.id.in_(pids), Placeholder.has_placeholder == True)  # noqa: E712
        .all()
    )
    if not rows:
        return []

    from services.source_of_truth.placeholder_art_reconciler import collect_coming_soon_placeholder_ids

    coming_soon_ids = set(collect_coming_soon_placeholder_ids(session))
    entity_maps = _bulk_placeholder_entity_maps(session, rows)
    entity_maps["_rows"] = rows

    out: list[int] = []
    for ph in rows:
        pid = int(ph.id)
        rid = resolve_overlay_recipe_id_for_placeholder(
            session,
            pid,
            entity_maps=entity_maps,
            coming_soon_ids=coming_soon_ids,
        )
        if rid is not None and int(rid) == target_recipe_id:
            out.append(pid)
    return sorted(out)


def bind_recipe_context_for_placeholder(placeholder_id: int) -> object | None:
    from services.postgres.db import get_session

    session = get_session()
    try:
        rid = resolve_overlay_recipe_id_for_placeholder(session, int(placeholder_id))
    finally:
        session.close()
    if rid is None:
        return None
    return set_active_overlay_recipe_id(rid)


def enqueue_placeholder_overlays_for_ids(
    placeholder_ids: list[int],
    *,
    source: str,
    skip_determination: bool = False,
    payload_extras: dict[str, Any] | None = None,
    merge_into_pending: bool = True,
    session=None,
) -> dict[str, Any]:
    """Group placeholder ids by attached enabled recipe and enqueue overlay art jobs."""
    from services.overlay_recipes import (
        ensure_overlay_recipes_migrated,
        placeholder_layout_art_for_recipe,
    )
    from services.postgres.db import get_session
    from services.postgres.models import OverlayRecipe
    from services.source_of_truth.placeholder_art_reconciler import enqueue_placeholder_art_refresh

    pids = [int(x) for x in (placeholder_ids or []) if x is not None and int(x) > 0]
    if not pids:
        return {"ok": True, "enqueued": False, "placeholder_count": 0, "recipes": []}

    ensure_overlay_recipes_migrated()
    owns = session is None
    session = session or get_session()
    try:
        from services.postgres.models import Placeholder

        recipes = (
            session.query(OverlayRecipe)
            .filter(OverlayRecipe.lane == "placeholder", OverlayRecipe.enabled == True)  # noqa: E712
            .all()
        )
        recipes_by_id = {int(r.id): r for r in recipes}

        rows = (
            session.query(Placeholder)
            .filter(Placeholder.id.in_(pids), Placeholder.has_placeholder == True)  # noqa: E712
            .all()
        )
        from services.source_of_truth.placeholder_art_reconciler import collect_coming_soon_placeholder_ids

        coming_soon_ids = set(collect_coming_soon_placeholder_ids(session))
        entity_maps = _bulk_placeholder_entity_maps(session, rows)
        entity_maps["_rows"] = rows

        grouped: dict[int, list[int]] = {}
        unmatched: list[int] = []
        for pid in pids:
            rid = resolve_overlay_recipe_id_for_placeholder(
                session,
                int(pid),
                entity_maps=entity_maps,
                coming_soon_ids=coming_soon_ids,
            )
            if rid is None or int(rid) not in recipes_by_id:
                unmatched.append(int(pid))
                continue
            grouped.setdefault(int(rid), []).append(int(pid))

        results: list[dict[str, Any]] = []
        for rid, ids in grouped.items():
            recipe = recipes_by_id.get(int(rid))
            if recipe is None:
                continue
            layout_art = placeholder_layout_art_for_recipe(recipe)
            extras = dict(payload_extras or {})
            extras["layout_art"] = layout_art
            out = enqueue_placeholder_art_refresh(
                ids,
                session=session,
                skip_determination=bool(skip_determination),
                payload_extras=extras,
                merge_into_pending=bool(merge_into_pending),
            )
            results.append({"recipe_id": int(rid), **out})
        if owns:
            session.commit()
        enqueued = any(bool(r.get("jobs_created") or r.get("jobs_updated")) for r in results)
        return {
            "ok": True,
            "enqueued": enqueued,
            "placeholder_count": len(pids),
            "unmatched_count": len(unmatched),
            "recipes": results,
            "source": source,
        }
    except Exception:
        if owns:
            session.rollback()
        raise
    finally:
        if owns:
            session.close()