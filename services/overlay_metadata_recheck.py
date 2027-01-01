"""Rolling overlay metadata recheck helpers (Phase 8)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func

from core.config import settings

OVERLAY_METADATA_RECHECK_MIN_DAYS = 1
OVERLAY_METADATA_RECHECK_MAX_DAYS = 90
OVERLAY_METADATA_RECHECK_DEFAULT_DAYS = 7

_OVERLAY_METADATA_FIELDS_MOVIE = frozenset(
    {
        "title",
        "year",
        "radarr_ratings",
        "radarr_genres",
        "radarr_certification",
        "radarr_runtime",
        "remote_poster",
        "radarr_quality",
    }
)
_OVERLAY_METADATA_FIELDS_SERIES = frozenset(
    {
        "title",
        "year",
        "sonarr_ratings",
        "sonarr_genres",
        "sonarr_certification",
        "sonarr_runtime",
        "sonarr_status",
        "remote_poster",
    }
)


def overlay_metadata_recheck_days() -> int:
    raw = getattr(settings, "OVERLAY_METADATA_RECHECK_DAYS", OVERLAY_METADATA_RECHECK_DEFAULT_DAYS)
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = OVERLAY_METADATA_RECHECK_DEFAULT_DAYS
    return max(OVERLAY_METADATA_RECHECK_MIN_DAYS, min(OVERLAY_METADATA_RECHECK_MAX_DAYS, days))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def real_art_state_needs_metadata_recheck(
    state: Any | None,
    *,
    entity: Any | None = None,
    now: datetime | None = None,
) -> bool:
    if entity is not None and bool(getattr(entity, "overlay_recheck_due", False)):
        return True
    if state is None:
        return False
    if bool(getattr(state, "recheck_due", False)):
        return True
    checked = _as_utc(getattr(state, "content_checked_at", None))
    if checked is None:
        return True
    now_utc = _as_utc(now) or _utc_now()
    return (now_utc - checked) >= timedelta(days=overlay_metadata_recheck_days())


def slide_real_art_content_checked(
    session,
    state: Any,
    *,
    entity: Any | None = None,
    clear_entity_flag: bool = True,
) -> None:
    """Advance rolling recheck clock without queuing a new upload."""
    now = _utc_now()
    state.content_checked_at = now
    state.recheck_due = False
    state.updated_at = func.now()
    session.add(state)
    if clear_entity_flag and entity is not None and hasattr(entity, "overlay_recheck_due"):
        entity.overlay_recheck_due = False
        session.add(entity)


def stamp_real_art_content_checked_on_apply(session, state: Any) -> None:
    now = _utc_now()
    state.content_checked_at = now
    state.recheck_due = False
    state.updated_at = func.now()
    session.add(state)


def _normalize_token_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return str(value).strip()


def compute_placeholder_tokens_hash(tokens: dict[str, Any] | None) -> str:
    """Stable hash of resolved layout token strings used at bake time."""
    if not isinstance(tokens, dict) or not tokens:
        return hashlib.sha256(b"{}").hexdigest()
    keys = (
        "Title",
        "Year",
        "Rating",
        "Certification",
        "Genres",
        "Runtime",
        "Status",
        "Season",
        "SXXEYY",
        "Resolution",
        "HDR",
        "Audio",
        "AudioChannels",
        "Quality",
        "Edition",
        "ResolutionKey",
        "HDRKey",
        "AudioKey",
        "EditionKey",
        "FormatBadgePack",
        "PLACEHOLDER",
    )
    parts: list[str] = []
    for key in keys:
        if key not in tokens:
            continue
        parts.append(f"{key}={_normalize_token_value(tokens.get(key))}")
    payload = "|".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def placeholder_sidecar_entry_needs_recheck(
    entry: dict[str, Any] | None,
    *,
    entity: Any | None = None,
    now: datetime | None = None,
) -> bool:
    if entity is not None and bool(getattr(entity, "overlay_recheck_due", False)):
        return True
    if not isinstance(entry, dict):
        return True
    if not str(entry.get("tokens_hash") or "").strip():
        return True
    checked_raw = str(entry.get("checked_at") or "").strip()
    if not checked_raw:
        return True
    try:
        checked = datetime.fromisoformat(checked_raw.replace("Z", "+00:00"))
    except ValueError:
        return True
    checked = _as_utc(checked)
    if checked is None:
        return True
    now_utc = _as_utc(now) or _utc_now()
    return (now_utc - checked) >= timedelta(days=overlay_metadata_recheck_days())


def slide_placeholder_sidecar_entry_checked(
    meta_path: str,
    meta_key: str,
    *,
    entity: Any | None = None,
    session=None,
    art_ctx=None,
) -> None:
    import os

    from services.placeholder_poster_art import _output_entry, _read_meta, _write_meta_preserve_entry

    meta = _read_meta(meta_path, art_ctx=art_ctx) or {}
    entry = _output_entry(meta, meta_key, legacy_source_url=str(meta.get("source_url") or ""))
    if not isinstance(entry, dict):
        return
    entry["checked_at"] = _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_meta_preserve_entry(meta_path, meta_key=meta_key, entry=entry, meta=meta)
    if art_ctx is not None:
        fresh = _read_meta(meta_path)
        if isinstance(fresh, dict):
            abs_mp = os.path.abspath(meta_path)
            art_ctx.cached_meta_by_path[abs_mp] = fresh
            art_ctx.disk_meta_backfills[abs_mp] = fresh
    if entity is not None and bool(getattr(entity, "overlay_recheck_due", False)):
        if session is not None:
            clear_entity_overlay_recheck_due(session, entity)
        else:
            clear_entity_overlay_recheck_durable(entity)


def rolling_placeholder_sidecar_needs_regenerate(
    *,
    entry: dict[str, Any] | None,
    meta_path: str,
    meta_key: str,
    tokens: dict[str, Any] | None,
    entity: Any | None = None,
    session=None,
    art_ctx=None,
) -> bool | None:
    """When due, compare token hash; slide clock when unchanged. None when not in recheck window."""
    if not placeholder_sidecar_entry_needs_recheck(entry, entity=entity):
        return None
    new_hash = compute_placeholder_tokens_hash(tokens)
    old_hash = str((entry or {}).get("tokens_hash") or "").strip()
    if old_hash and new_hash == old_hash:
        slide_placeholder_sidecar_entry_checked(
            meta_path,
            meta_key,
            entity=entity,
            session=session,
            art_ctx=art_ctx,
        )
        return False
    return True


def overlay_movie_field_changed(key: str, old: Any, new: Any) -> bool:
    return key in _OVERLAY_METADATA_FIELDS_MOVIE and _normalize_token_value(old) != _normalize_token_value(new)


def overlay_series_field_changed(key: str, old: Any, new: Any) -> bool:
    return key in _OVERLAY_METADATA_FIELDS_SERIES and _normalize_token_value(old) != _normalize_token_value(new)


def mark_overlay_recheck_for_movie(session, movie: Any) -> None:
    from services.postgres.models import Movie, RealMediaArtState

    movie.overlay_recheck_due = True
    session.add(movie)
    mid = int(getattr(movie, "id", 0) or 0)
    if mid > 0:
        session.query(RealMediaArtState).filter(
            RealMediaArtState.entity_type.in_(("movie", "placeholder_movie")),
            RealMediaArtState.entity_id == mid,
        ).update({RealMediaArtState.recheck_due: True}, synchronize_session=False)


def clear_entity_overlay_recheck_due(session, entity: Any | None) -> None:
    if entity is None or not hasattr(entity, "overlay_recheck_due"):
        return
    if not bool(getattr(entity, "overlay_recheck_due", False)):
        return
    entity.overlay_recheck_due = False
    session.add(entity)


def clear_entity_overlay_recheck_durable(entity: Any | None) -> None:
    """Clear ``overlay_recheck_due`` using a fresh DB session (safe after handler session close)."""
    if entity is None or not hasattr(entity, "overlay_recheck_due"):
        return
    eid = int(getattr(entity, "id", 0) or 0)
    if eid <= 0:
        return
    from services.postgres.db import session_scope
    from services.postgres.models import Movie, Series

    model_name = type(entity).__name__
    with session_scope() as session:
        row: Any | None
        if model_name == "Movie":
            row = session.query(Movie).filter(Movie.id == eid).first()
        elif model_name == "Series":
            row = session.query(Series).filter(Series.id == eid).first()
        else:
            return
        if row is None:
            return
        clear_entity_overlay_recheck_due(session, row)
        session.commit()


def mark_overlay_recheck_for_placeholder_ids(session, placeholder_ids: list[int] | set[int]) -> int:
    """Mark movie/series overlay recheck for placeholders (e.g. calendar-driven art)."""
    from services.postgres.models import Episode, Movie, Placeholder, Series

    ids = sorted({int(x) for x in (placeholder_ids or []) if x is not None})
    if not ids:
        return 0
    rows = session.query(Placeholder).filter(Placeholder.id.in_(ids)).all()
    movies_marked: set[int] = set()
    series_marked: set[int] = set()
    marked = 0
    for ph in rows:
        mid = getattr(ph, "movie_id", None)
        if mid is not None:
            movie_id = int(mid)
            if movie_id not in movies_marked:
                movie = session.query(Movie).filter(Movie.id == movie_id).first()
                if movie is not None:
                    mark_overlay_recheck_for_movie(session, movie)
                    movies_marked.add(movie_id)
                    marked += 1
            continue
        sid = getattr(ph, "series_id", None)
        if sid is None and getattr(ph, "episode_id", None):
            ep = session.query(Episode).filter(Episode.id == int(ph.episode_id)).first()
            if ep is not None and ep.season_id:
                from services.postgres.models import Season

                season = session.query(Season).filter(Season.id == int(ep.season_id)).first()
                if season is not None:
                    sid = season.series_id
        if sid is not None:
            series_id = int(sid)
            if series_id not in series_marked:
                series = session.query(Series).filter(Series.id == series_id).first()
                if series is not None:
                    mark_overlay_recheck_for_series(session, series)
                    series_marked.add(series_id)
                    marked += 1
    return marked


def mark_overlay_recheck_for_series(session, series: Any) -> None:
    from sqlalchemy import and_, or_

    from services.postgres.models import RealMediaArtState, Season

    series.overlay_recheck_due = True
    session.add(series)
    sid = int(getattr(series, "id", 0) or 0)
    if sid <= 0:
        return
    season_ids = [
        int(row[0])
        for row in session.query(Season.id).filter(Season.series_id == sid).all()
        if row and row[0] is not None
    ]
    clauses = [
        and_(RealMediaArtState.entity_type == "series", RealMediaArtState.entity_id == sid),
        and_(RealMediaArtState.entity_type == "placeholder_series", RealMediaArtState.entity_id == sid),
    ]
    if season_ids:
        clauses.append(
            and_(RealMediaArtState.entity_type == "season", RealMediaArtState.entity_id.in_(season_ids))
        )
    session.query(RealMediaArtState).filter(or_(*clauses)).update(
        {RealMediaArtState.recheck_due: True},
        synchronize_session=False,
    )