"""Status-aware Coming Soon overlay copy for placeholder posters."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from services.app_timezone import local_today
from services.layout_locale import (
    coerce_layout_date,
    format_layout_month_day,
    layout_string,
    release_type_label,
)

# Hardcoded English aliases for older imports / tests; prefer layout_string().
OVERLAY_BANNER_PLACEHOLDER = "PLACEHOLDER"
OVERLAY_BANNER_COMING_SOON = "Coming Soon"
OVERLAY_BANNER_NEW_EP_PREFIX = "New Ep."

_COMING_SOON_STATUSES = frozenset(
    {
        "COMING_SOON",
        "COMING_SOON_30",
        "COMING_SOON_14",
        "COMING_SOON_7",
        "COMING_SOON_1",
        "COMING_SOON_TODAY",
    }
)


def is_coming_soon_overlay_status(status: str | None) -> bool:
    return str(status or "").strip() in _COMING_SOON_STATUSES


def format_overlay_date(value: date | datetime | None) -> str | None:
    """Locale-table absolute date for banners, e.g. ``Oct 22`` (no year)."""
    parsed = coerce_layout_date(value)
    if parsed is None:
        return None
    # Setting-owned locale tables; never process/container LANG.
    return format_layout_month_day(parsed)


def coming_soon_overlay_label(
    *,
    media_type: str,
    display_status: str | None,
    target_date: date | datetime | None = None,
    release_type: str | None = None,
) -> str | None:
    """Return Coming Soon banner text when status is coming soon; otherwise None.

    With a date: ``Digital - Oct 22`` / ``Airing - Oct 22``.
    With no date: ``Coming Soon``.
    """
    if not is_coming_soon_overlay_status(display_status):
        return None

    date_str = format_overlay_date(target_date)
    if not date_str:
        return layout_string("coming_soon")

    kind = str(media_type or "").strip().lower()
    if kind in ("episode", "tv", "show"):
        return f"{layout_string('airing')} - {date_str}"
    label = release_type_label(release_type)
    return f"{label} - {date_str}"


def overlay_banner_text(
    *,
    media_type: str,
    display_status: str | None,
    target_date: date | datetime | None = None,
    release_type: str | None = None,
) -> str:
    """Legacy helper: Coming Soon label or ``PLACEHOLDER`` when not coming soon."""
    label = coming_soon_overlay_label(
        media_type=media_type,
        display_status=display_status,
        target_date=target_date,
        release_type=release_type,
    )
    return label or layout_string("placeholder")


def resolve_draw_overlay_text(
    *,
    mode: str | None = None,
    coming_soon_banner_enabled: bool = False,
    coming_soon_label: str | None = None,
    placeholder_banner_enabled: bool | None = None,
) -> str | None:
    """Text passed into compositing.

    Prefer layered flags: Coming Soon / New Ep. date label when applicable,
    else PLACEHOLDER when the placeholder-banner toggle is on.

    Legacy ``mode == top_banner`` still implies PLACEHOLDER when the placeholder
    flag is omitted (older call sites).
    """
    want = str(mode or "").strip().lower()
    if coming_soon_banner_enabled and coming_soon_label:
        return coming_soon_label
    ph_on = placeholder_banner_enabled
    if ph_on is None:
        ph_on = want == "top_banner"
    if ph_on:
        return layout_string("placeholder")
    return None


def new_ep_overlay_label(target_date: date | datetime | None) -> str | None:
    """``New Ep. - Oct 22`` when a next air date is known."""
    date_str = format_overlay_date(target_date)
    if not date_str:
        return None
    return f"{layout_string('new_ep_prefix')} - {date_str}"


def next_unaired_episode_air_date(
    *,
    series_id: int,
    season_id: int | None = None,
    now_date: date | None = None,
    art_ctx=None,
) -> date | None:
    """Earliest future (or today) air date among episodes that do not yet have a file."""
    import time

    from services.postgres.db import session_scope
    from services.postgres.models import Episode, Season

    today = now_date or local_today()
    if art_ctx is not None:
        cached, hit = art_ctx.next_air(
            series_id=int(series_id),
            season_id=int(season_id) if season_id is not None else None,
        )
        if hit:
            return cached
    try:
        t0 = time.monotonic()
        with session_scope() as session:
            q = (
                session.query(Episode.air_date)
                .join(Season, Season.id == Episode.season_id)
                .filter(
                    Season.series_id == int(series_id),
                    Season.is_deleted == False,  # noqa: E712
                    Episode.is_deleted == False,  # noqa: E712
                    Episode.has_file == False,  # noqa: E712
                    Episode.air_date.isnot(None),
                    Episode.air_date >= today,
                )
            )
            if season_id is not None:
                q = q.filter(Episode.season_id == int(season_id))
            row = q.order_by(Episode.air_date.asc()).first()
            if art_ctx is not None:
                art_ctx.note_next_air_fallback(time.monotonic() - t0)
            if not row:
                return None
            return _coerce_date(row[0])
    except Exception:
        return None


def resolve_series_new_ep_label(
    series: Any,
    *,
    season: Any | None = None,
    now_date: date | None = None,
    art_ctx=None,
) -> str | None:
    """New Ep. banner for a series or season poster from the next unaired episode."""
    series_id = getattr(series, "id", None)
    if series_id is None:
        return None
    season_id = getattr(season, "id", None) if season is not None else None
    air = next_unaired_episode_air_date(
        series_id=int(series_id),
        season_id=int(season_id) if season_id is not None else None,
        now_date=now_date if now_date is not None else (getattr(art_ctx, "today", None) if art_ctx else None),
        art_ctx=art_ctx,
    )
    return new_ep_overlay_label(air)


def _coerce_date(value: Any) -> date | None:
    return coerce_layout_date(value)


def resolve_movie_coming_soon_label(movie: Any, *, display_status: str | None = None) -> str | None:
    """Coming Soon label for a movie, or None when not in a coming-soon status."""
    from services.source_of_truth.calendar_phase import (
        _preferred_movie_release_date,
        compute_calendar_decision_for_movie,
    )

    target_date, release_type, _preferred = _preferred_movie_release_date(movie)
    status = display_status
    if status is None:
        status = compute_calendar_decision_for_movie(movie).status
    return coming_soon_overlay_label(
        media_type="movie",
        display_status=status,
        target_date=_coerce_date(target_date),
        release_type=release_type,
    )


def resolve_episode_coming_soon_label(
    episode: Any,
    *,
    display_status: str | None = None,
    session=None,
) -> str | None:
    """Coming Soon label for an episode, or None when not in a coming-soon status."""
    from services.source_of_truth.calendar_phase import compute_calendar_decision_for_episode

    status = display_status
    if status is None:
        status = compute_calendar_decision_for_episode(episode, session=session).status
    return coming_soon_overlay_label(
        media_type="episode",
        display_status=status,
        target_date=_coerce_date(getattr(episode, "air_date", None)),
        release_type=None,
    )


# Backward-compatible aliases used by earlier Coming Soon overlay work.
def resolve_movie_overlay_banner_text(movie: Any, *, display_status: str | None = None) -> str:
    return resolve_movie_coming_soon_label(movie, display_status=display_status) or layout_string(
        "placeholder"
    )


def resolve_episode_overlay_banner_text(
    episode: Any,
    *,
    display_status: str | None = None,
    session=None,
) -> str:
    return (
        resolve_episode_coming_soon_label(episode, display_status=display_status, session=session)
        or layout_string("placeholder")
    )


def lookup_active_placeholder_display_status(
    *,
    movie_id: int | None = None,
    episode_id: int | None = None,
    art_ctx=None,
) -> str | None:
    """Return ``display_status`` for the active placeholder row, if any."""
    import time

    if movie_id is None and episode_id is None:
        return None
    if art_ctx is not None:
        if movie_id is not None:
            status, hit = art_ctx.movie_display_status(int(movie_id))
        else:
            status, hit = art_ctx.episode_display_status(int(episode_id))
        if hit:
            return status
    try:
        from services.postgres.db import session_scope
        from services.postgres.models import Placeholder

        t0 = time.monotonic()
        with session_scope() as session:
            q = session.query(Placeholder).filter(Placeholder.has_placeholder == True)  # noqa: E712
            if movie_id is not None:
                q = q.filter(Placeholder.movie_id == int(movie_id))
            else:
                q = q.filter(Placeholder.episode_id == int(episode_id))
            row = q.order_by(Placeholder.id.desc()).first()
            if art_ctx is not None:
                art_ctx.note_status_fallback(time.monotonic() - t0)
            if row is None:
                return None
            status = getattr(row, "display_status", None)
            return str(status) if status else None
    except Exception:
        return None
