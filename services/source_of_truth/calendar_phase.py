from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, or_

from core.config import settings
from core.logger import logger
from services.messages import render as render_message
from services.placeholders import ensure_placeholder_file, resolve_calendar_variant_dummy_path
from services.postgres.db import get_session
from services.postgres.models import Episode, Movie, Placeholder, Season, Series
from services.app_timezone import local_today
from services.source_of_truth.status_intent import DisplayStatus, StatusIntent, StatusSource


@dataclass
class CalendarDecision:
    status: str
    reason: str
    days_until: int | None
    release_type: str | None = None  # e.g. "inCinemas", "digitalRelease", "physicalRelease"
    release_type_preferred: bool = False  # True if this is the preferred release type


def _release_type_label(release_type: str | None) -> str:
    key = str(release_type or "").strip()
    mapping = {
        "inCinemas": "Theatrical",
        "digitalRelease": "Digital",
        "physicalRelease": "Physical",
    }
    return mapping.get(key, "Release")


def _preferred_movie_release_date(movie: Movie) -> tuple[date | None, str | None, bool]:
    """Return (date, release_type, is_preferred) for the configured preferred movie release date.
    
    Returns:
      (date, release_type, is_preferred) where:
      - date: the selected release date or None
      - release_type: which type was selected (inCinemas, digitalRelease, etc.)
      - is_preferred: whether this matches the preferred type from config
    """
    preferred = str(getattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "inCinemas") or "inCinemas").strip()
    mapping = {
        "inCinemas": "theater_release_date",
        "digitalRelease": "digital_release_date",
        "physicalRelease": "physical_release_date",
    }

    preferred_field = mapping.get(preferred, "theater_release_date")
    candidate = getattr(movie, preferred_field, None)
    if candidate:
        return (candidate, preferred, True)

    # Strict mode: do not fallback to other release types.
    return (None, preferred, True)


def _calendar_token_context(
    *,
    media_type: str,
    target_date: date | None,
    days_until: int | None,
    release_type: str | None,
    movie: Movie | None = None,
    episode: Episode | None = None,
    session=None,
) -> dict[str, Any]:
    """Build Status Updates tokens for calendar Coming Soon messages."""
    from services.messages.template_engine import media_tokens_for_episode, media_tokens_for_movie
    from services.postgres.models import Season, Series

    ctx: dict[str, Any] = {}
    if media_type == "movie" and release_type:
        ctx["ReleaseLabel"] = _release_type_label(release_type)
    if target_date is not None:
        ctx["ReleaseDate"] = target_date.isoformat()
    if days_until is not None:
        ctx["DaysUntil"] = str(int(days_until))
        ctx["DaysUntilPlusOne"] = str(int(days_until) + 1)
    if movie is not None:
        ctx.update(media_tokens_for_movie(movie))
    elif episode is not None:
        season = None
        series = None
        if session is not None and getattr(episode, "season_id", None) is not None:
            season = session.get(Season, int(episode.season_id))
            if season is not None and getattr(season, "series_id", None) is not None:
                series = session.get(Series, int(season.series_id))
        ctx.update(media_tokens_for_episode(episode, season, series))
    return ctx


def _pinned_tba_reason(
    *,
    media_type: str,
    release_type: str | None,
    movie: Movie | None = None,
    episode: Episode | None = None,
    session=None,
) -> str:
    """User-facing TBD/TBA label for pinned placeholders with no release/air date."""
    cal_ctx = _calendar_token_context(
        media_type=media_type,
        target_date=None,
        days_until=None,
        release_type=release_type,
        movie=movie,
        episode=episode,
        session=session,
    )
    if media_type == "movie":
        return render_message("calendar.movie.tba", cal_ctx)
    return render_message("calendar.tv.tba", cal_ctx)


def _compute_calendar_decision(
    *,
    target_date: date | None,
    has_file: bool,
    media_type: str,
    lookahead_days: int,
    countdown_enabled: bool,
    placeholders_enabled: bool,
    now_date: date,
    release_type: str | None = None,
    release_type_preferred: bool = False,
    force_pinned: bool = False,
    movie: Movie | None = None,
    episode: Episode | None = None,
    session=None,
) -> CalendarDecision:
    release_label = _release_type_label(release_type) if media_type == "movie" else ""

    # 0 means calendar-lookahead feature is disabled for future placeholders.
    lookahead_disabled = lookahead_days == 0
    infinite_lookahead = lookahead_days < 0

    if has_file:
        return CalendarDecision(
            status=DisplayStatus.AVAILABLE.value,
            reason="Media file is available",
            days_until=None,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    if not target_date:
        if force_pinned:
            return CalendarDecision(
                status=DisplayStatus.COMING_SOON.value,
                reason=_pinned_tba_reason(
                    media_type=media_type,
                    release_type=release_type,
                    movie=movie,
                    episode=episode,
                    session=session,
                ),
                days_until=None,
                release_type=release_type,
                release_type_preferred=release_type_preferred,
            )
        # TBA is only used in infinite lookahead mode; strict lookahead treats unknown as out-of-window.
        reason = "No release date available"
        if media_type == "movie" and release_type:
            if infinite_lookahead:
                reason = f"{release_label} release date not yet available (TBA)"
            else:
                reason = f"{release_label} release date not available"
        return CalendarDecision(
            status=DisplayStatus.REQUEST.value,
            reason=reason,
            days_until=None,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    days_until = (target_date - now_date).days

    if not placeholders_enabled and not force_pinned:
        return CalendarDecision(
            status=DisplayStatus.REQUEST.value,
            reason="Calendar placeholders disabled",
            days_until=days_until,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    if lookahead_disabled and not force_pinned:
        return CalendarDecision(
            status=DisplayStatus.REQUEST.value,
            reason="Calendar lookahead disabled",
            days_until=days_until,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    if days_until < 0:
        if media_type == "movie" and release_type:
            reason = f"{release_label} release was {abs(days_until)} days ago"
        else:
            reason = "Release date passed; waiting for import"
        return CalendarDecision(
            status=DisplayStatus.REQUEST.value,
            reason=reason,
            days_until=days_until,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    if (
        not force_pinned
        and not infinite_lookahead
        and lookahead_days > 0
        and days_until > lookahead_days
    ):
        return CalendarDecision(
            status=DisplayStatus.REQUEST.value,
            reason=f"Outside lookahead window ({lookahead_days} days)",
            days_until=days_until,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    cal_ctx = _calendar_token_context(
        media_type=media_type,
        target_date=target_date,
        days_until=days_until,
        release_type=release_type,
        movie=movie,
        episode=episode,
        session=session,
    )

    if not countdown_enabled:
        if media_type == "movie":
            label = render_message("calendar.movie.generic", cal_ctx)
        else:
            label = render_message("calendar.tv.generic", cal_ctx)
        return CalendarDecision(
            status=DisplayStatus.COMING_SOON.value,
            reason=label,
            days_until=days_until,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    if days_until == 0:
        if media_type == "movie":
            label = render_message("calendar.movie.today", cal_ctx)
        else:
            label = render_message("calendar.tv.today", cal_ctx)
        return CalendarDecision(
            status=DisplayStatus.COMING_SOON_TODAY.value,
            reason=label,
            days_until=days_until,
            release_type=release_type,
            release_type_preferred=release_type_preferred,
        )

    if media_type == "movie":
        countdown_key = (
            "calendar.movie.countdown.singular"
            if days_until == 1
            else "calendar.movie.countdown.plural"
        )
        label = render_message(countdown_key, cal_ctx)
    else:
        countdown_key = (
            "calendar.tv.countdown.singular"
            if days_until == 1
            else "calendar.tv.countdown.plural"
        )
        label = render_message(countdown_key, cal_ctx)

    if days_until <= 6:
        status = DisplayStatus.COMING_SOON_1.value
    elif days_until <= 13:
        status = DisplayStatus.COMING_SOON_7.value
    elif days_until <= 29:
        status = DisplayStatus.COMING_SOON_14.value
    else:
        status = DisplayStatus.COMING_SOON_30.value

    return CalendarDecision(
        status=status,
        reason=label,
        days_until=days_until,
        release_type=release_type,
        release_type_preferred=release_type_preferred,
    )


_COMING_SOON_STATUS_VALUES: tuple[str, ...] = (
    DisplayStatus.COMING_SOON.value,
    DisplayStatus.COMING_SOON_30.value,
    DisplayStatus.COMING_SOON_14.value,
    DisplayStatus.COMING_SOON_7.value,
    DisplayStatus.COMING_SOON_1.value,
    DisplayStatus.COMING_SOON_TODAY.value,
)


def _is_coming_soon_status(status: str | None) -> bool:
    return str(status or "") in _COMING_SOON_STATUS_VALUES


# Align with ``calendar_date_refresh`` future cap when lookahead is "infinite".
_CALENDAR_PHASE_INFINITE_LOOKAHEAD_FUTURE_DAYS = 365
# When CALENDAR_LOOKAHEAD_DAYS is 0, keep a small forward slice (see calendar_date_refresh).
_CALENDAR_PHASE_ZERO_LOOKAHEAD_FUTURE_DAYS = 7
_CALENDAR_PHASE_PAST_TAIL_DAYS = 2
_CALENDAR_PHASE_FUTURE_SLACK_DAYS = 2


def _calendar_phase_window_bounds(now_date: date, lookahead_days: int) -> tuple[date, date]:
    """Past tail + lookahead + slack; wide cap when lookahead is negative (infinite mode)."""
    win_start = now_date - timedelta(days=_CALENDAR_PHASE_PAST_TAIL_DAYS)
    if lookahead_days < 0:
        win_end = now_date + timedelta(
            days=_CALENDAR_PHASE_INFINITE_LOOKAHEAD_FUTURE_DAYS + _CALENDAR_PHASE_FUTURE_SLACK_DAYS
        )
    elif lookahead_days == 0:
        win_end = now_date + timedelta(
            days=_CALENDAR_PHASE_ZERO_LOOKAHEAD_FUTURE_DAYS + _CALENDAR_PHASE_FUTURE_SLACK_DAYS
        )
    else:
        win_end = now_date + timedelta(days=int(lookahead_days) + _CALENDAR_PHASE_FUTURE_SLACK_DAYS)
    return win_start, win_end


def _preferred_movie_date_column():
    """SQL column matching ``_preferred_movie_release_date`` (single preferred type, no fallback)."""
    preferred = str(getattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "inCinemas") or "inCinemas").strip()
    mapping = {
        "inCinemas": Movie.theater_release_date,
        "digitalRelease": Movie.digital_release_date,
        "physicalRelease": Movie.physical_release_date,
    }
    return mapping.get(preferred, Movie.theater_release_date)


def _dummy_variant_for_status(status: str | None) -> str:
    return "coming_soon" if _is_coming_soon_status(status) else "request"


def _calendar_settings_snapshot(*, now_date: date | None = None) -> dict[str, Any]:
    """Shared calendar settings used by status, calendar phase, and materializer."""
    resolved_now = now_date or local_today()
    return {
        "lookahead_days": int(settings.calendar_lookahead_days),
        "placeholders_enabled": bool(settings.coming_soon_placeholders_enabled),
        "countdown_enabled": bool(getattr(settings, "ENABLE_COMING_SOON_COUNTDOWN", True)),
        "now_date": resolved_now,
    }


def _fallback_movie_display_release_date(
    movie: Movie, *, now_date: date | None = None
) -> tuple[date | None, str | None, bool]:
    """For lookahead-exempt movies whose preferred date is unknown, fall back for display only.

    Only upcoming dates are used. A past theatrical date must not stand in for a missing
    digital date, or a pinned title still waiting on its digital date flips to Request the
    day after it opens in theaters. With no upcoming date the caller shows the TBA label.
    """
    target_date, release_type, is_preferred = _preferred_movie_release_date(movie)
    if target_date is not None:
        return target_date, release_type, is_preferred
    today = now_date or local_today()
    for rtype, field in (
        ("physicalRelease", "physical_release_date"),
        ("inCinemas", "theater_release_date"),
        ("digitalRelease", "digital_release_date"),
    ):
        candidate = getattr(movie, field, None)
        if candidate is not None and candidate >= today:
            return candidate, rtype, False
    return None, release_type, True


def _placeholder_force_pinned(session, placeholder: Placeholder) -> bool:
    """True when the linked movie/episode is effectively pinned or collection lookahead-exempt."""
    from services.collections.membership import load_lookahead_exempt_sets

    movie_id = getattr(placeholder, "movie_id", None)
    if movie_id is not None:
        movie = session.get(Movie, int(movie_id))
        if not movie:
            return False
        if bool(getattr(movie, "force_placeholder", False)):
            return True
        return load_lookahead_exempt_sets(session).is_movie_exempt(movie)
    episode_id = getattr(placeholder, "episode_id", None)
    if episode_id is not None:
        episode = session.get(Episode, int(episode_id))
        if not episode:
            return False
        from services.source_of_truth.placeholder_policy import episode_effectively_pinned

        if episode_effectively_pinned(session, episode):
            return True
        season = session.get(Season, int(episode.season_id)) if getattr(episode, "season_id", None) else None
        series = session.get(Series, int(season.series_id)) if season and getattr(season, "series_id", None) else None
        if series is not None:
            exempt = load_lookahead_exempt_sets(session)
            if exempt.is_series_exempt(series):
                return int(episode.id) in exempt.next_unaired_episode_ids_for_series(session, [int(series.id)])
    return False


def compute_calendar_decision_for_movie(
    movie: Movie,
    *,
    now_date: date | None = None,
    session=None,
) -> CalendarDecision:
    """Calendar status decision for a movie row (used by materializer dummy variant selection)."""
    snap = _calendar_settings_snapshot(now_date=now_date)
    is_exempt = False
    if session is not None:
        from services.collections.membership import load_lookahead_exempt_sets

        is_exempt = load_lookahead_exempt_sets(session).is_movie_exempt(movie)
    if is_exempt:
        target_date, release_type, is_preferred = _fallback_movie_display_release_date(
            movie, now_date=snap["now_date"]
        )
    else:
        target_date, release_type, is_preferred = _preferred_movie_release_date(movie)
    return _compute_calendar_decision(
        target_date=target_date,
        has_file=bool(getattr(movie, "has_file", False)),
        media_type="movie",
        lookahead_days=snap["lookahead_days"],
        countdown_enabled=snap["countdown_enabled"],
        placeholders_enabled=snap["placeholders_enabled"],
        now_date=snap["now_date"],
        release_type=release_type,
        release_type_preferred=is_preferred,
        force_pinned=bool(getattr(movie, "force_placeholder", False)) or is_exempt,
        movie=movie,
    )


def compute_calendar_decision_for_episode(
    episode: Episode,
    *,
    now_date: date | None = None,
    session=None,
) -> CalendarDecision:
    """Calendar status decision for an episode row (used by materializer dummy variant selection)."""
    snap = _calendar_settings_snapshot(now_date=now_date)
    force_pinned = bool(getattr(episode, "force_placeholder", False))
    if session is not None:
        from services.source_of_truth.placeholder_policy import episode_effectively_pinned

        force_pinned = episode_effectively_pinned(session, episode)
        if not force_pinned:
            season = session.get(Season, int(episode.season_id)) if getattr(episode, "season_id", None) else None
            series = session.get(Series, int(season.series_id)) if season and getattr(season, "series_id", None) else None
            if series is not None:
                from services.collections.membership import load_lookahead_exempt_sets

                exempt = load_lookahead_exempt_sets(session)
                if exempt.is_series_exempt(series):
                    force_pinned = int(episode.id) in exempt.next_unaired_episode_ids_for_series(
                        session, [int(series.id)], now_date=snap["now_date"]
                    )
    return _compute_calendar_decision(
        target_date=getattr(episode, "air_date", None),
        has_file=bool(getattr(episode, "has_file", False)),
        media_type="episode",
        lookahead_days=snap["lookahead_days"],
        countdown_enabled=snap["countdown_enabled"],
        placeholders_enabled=snap["placeholders_enabled"],
        now_date=snap["now_date"],
        release_type=None,
        release_type_preferred=False,
        force_pinned=force_pinned,
        episode=episode,
        session=session,
    )


def compute_dummy_variant_for_movie(movie: Movie, *, now_date: date | None = None, session=None) -> str:
    decision = compute_calendar_decision_for_movie(movie, now_date=now_date, session=session)
    return _dummy_variant_for_status(decision.status)


def compute_dummy_variant_for_episode(
    episode: Episode,
    *,
    now_date: date | None = None,
    session=None,
) -> str:
    decision = compute_calendar_decision_for_episode(episode, now_date=now_date, session=session)
    return _dummy_variant_for_status(decision.status)


def refresh_placeholder_calendar_status(session, placeholder: Placeholder) -> bool:
    """Recompute calendar status for one on-disk placeholder (e.g. after pin apply)."""
    if not bool(getattr(placeholder, "has_placeholder", False)):
        return False

    media_type, target_date, has_file, release_type, release_type_preferred = _placeholder_target(
        session, placeholder
    )
    if not media_type:
        return False

    snap = _calendar_settings_snapshot()
    force_pinned = _placeholder_force_pinned(session, placeholder)
    movie = session.get(Movie, int(placeholder.movie_id)) if placeholder.movie_id else None
    episode = session.get(Episode, int(placeholder.episode_id)) if placeholder.episode_id else None
    decision = _compute_calendar_decision(
        target_date=target_date,
        has_file=has_file,
        media_type=media_type,
        lookahead_days=snap["lookahead_days"],
        countdown_enabled=snap["countdown_enabled"],
        placeholders_enabled=snap["placeholders_enabled"],
        now_date=snap["now_date"],
        release_type=release_type,
        release_type_preferred=release_type_preferred,
        force_pinned=force_pinned,
        movie=movie,
        episode=episode,
        session=session,
    )

    current_status = str(getattr(placeholder, "display_status", "") or "")
    current_reason = _normalize_reason(getattr(placeholder, "display_reason", None))
    desired_reason = _normalize_reason(decision.reason)
    if current_status == decision.status and current_reason == desired_reason:
        return False

    from services.source_of_truth.status_orchestrator import StatusOrchestrator

    orchestrator = StatusOrchestrator(session=session)
    intent = StatusIntent(
        placeholder_id=int(placeholder.id),
        new_status=decision.status,
        reason=decision.reason,
        source=StatusSource.CALENDAR_RELEASE_WINDOW,
        trigger_nfo_refresh=True,
        metadata={
            "days_until_release": decision.days_until,
            "media_type": media_type,
            "target_date": str(target_date) if target_date else None,
            "force_pinned": force_pinned,
        },
    )
    # Art follows calendar Coming Soon enqueue; do not determine on this session.
    orchestrator.apply_and_project_statuses([intent], enqueue_art=False)

    desired_variant = _dummy_variant_for_status(decision.status)
    fingerprint = _calendar_variant_settings_fingerprint()
    plan = _plan_placeholder_dummy_variant_swap(placeholder, desired_variant, fingerprint)
    if plan and plan.get("stamp_extra"):
        _stamp_placeholder_dummy_variant_extra(
            placeholder,
            variant=desired_variant,
            settings_fingerprint=fingerprint,
        )
    # Release row locks before FS swap; stamp already staged above.
    placeholder_id = int(placeholder.id)
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    # Prefer not touching the shared session during FS (connection released after commit
    # until the next use). Enqueue art after FS without requiring an open checkout.
    if plan:
        try:
            _apply_dummy_variant_fs(plan)
        except Exception as exc:
            logger.warning(
                f"Calendar variant switch failed placeholder_id={placeholder_id}: {exc}",
                extra={"emoji_type": "warning"},
            )
    try:
        from services.placeholder_overlay_recipe import enqueue_placeholder_overlays_for_ids

        enqueue_placeholder_overlays_for_ids(
            [placeholder_id],
            session=session,
            skip_determination=True,
            source="calendar_variant_switch",
        )
    except Exception as art_exc:
        logger.debug(
            f"Calendar status art enqueue skipped placeholder_id={placeholder.id}: {art_exc}",
            extra={"emoji_type": "debug"},
        )
    return True


def refresh_pinned_entity_calendar_status(session, entity: Movie | Episode) -> bool:
    """Refresh calendar status when a pinned title already has an on-disk placeholder."""
    if not bool(getattr(entity, "force_placeholder", False)):
        return False
    if not bool(getattr(entity, "has_placeholder", False)):
        return False
    q = session.query(Placeholder).filter(Placeholder.has_placeholder == True)  # noqa: E712
    if isinstance(entity, Movie):
        q = q.filter(Placeholder.movie_id == int(entity.id))
    else:
        q = q.filter(Placeholder.episode_id == int(entity.id))
    placeholder = q.order_by(Placeholder.id.desc()).first()
    if not placeholder:
        return False
    return refresh_placeholder_calendar_status(session, placeholder)


def _normalize_reason(value: str | None) -> str:
    return str(value or "").strip()


def _calendar_variant_settings_fingerprint() -> str:
    """Hash settings that influence placeholder variant selection/replacement."""
    parts = [
        str(bool(settings.coming_soon_placeholders_enabled)),
        str(int(settings.calendar_lookahead_days)),
        str(bool(getattr(settings, "ENABLE_COMING_SOON_COUNTDOWN", True))),
        str(getattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "inCinemas") or "inCinemas"),
        str(getattr(settings, "DUMMY_FILE_PATH", "") or ""),
        str(getattr(settings, "COMING_SOON_DUMMY_FILE_PATH", "") or ""),
    ]
    payload = "|".join(parts)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _variant_dummy_path(variant: str) -> str:
    return resolve_calendar_variant_dummy_path(variant)


def _plan_placeholder_dummy_variant_swap(
    placeholder: Placeholder,
    variant: str,
    settings_fingerprint: str,
) -> dict[str, Any] | None:
    """Pure plan for a dummy swap (no FS, no ORM mutation)."""
    path = str(getattr(placeholder, "path", "") or "").strip()
    if not path:
        return None

    extra = dict(getattr(placeholder, "extra", {}) or {})
    current_variant = str(extra.get("calendar_dummy_variant") or "").strip()
    prior_fingerprint = str(extra.get("calendar_variant_settings_fingerprint") or "").strip()
    target_dummy = _variant_dummy_path(variant)
    settings_changed = bool(prior_fingerprint and prior_fingerprint != settings_fingerprint)
    variant_changed = current_variant != variant
    if not variant_changed and not settings_changed and prior_fingerprint == settings_fingerprint:
        # Nothing to do unless fingerprint was never stamped (first pass).
        if prior_fingerprint:
            return None

    return {
        "placeholder_id": int(placeholder.id),
        "path": path,
        "variant": variant,
        "settings_fingerprint": settings_fingerprint,
        "target_dummy": target_dummy,
        "replace_existing": bool(variant_changed or settings_changed),
        "variant_changed": bool(variant_changed),
        "stamp_extra": bool(variant_changed or prior_fingerprint != settings_fingerprint),
    }


def _apply_dummy_variant_fs(plan: dict[str, Any]) -> bool:
    """Run ensure_placeholder_file with no DB session held."""
    path = str(plan.get("path") or "").strip()
    if not path:
        return False
    replaced = ensure_placeholder_file(
        path,
        dummy_file_path=str(plan.get("target_dummy") or ""),
        replace_existing=bool(plan.get("replace_existing")),
    )
    return bool(replaced or plan.get("variant_changed") or plan.get("stamp_extra"))


def _stamp_placeholder_dummy_variant_extra(
    placeholder: Placeholder,
    *,
    variant: str,
    settings_fingerprint: str,
) -> None:
    extra = dict(getattr(placeholder, "extra", {}) or {})
    current_variant = str(extra.get("calendar_dummy_variant") or "").strip()
    prior_fingerprint = str(extra.get("calendar_variant_settings_fingerprint") or "").strip()
    if current_variant != variant:
        extra["calendar_dummy_variant"] = variant
    extra["calendar_variant_settings_fingerprint"] = settings_fingerprint
    if current_variant != variant or prior_fingerprint != settings_fingerprint:
        placeholder.extra = extra


def _switch_placeholder_dummy_variant(
    placeholder: Placeholder,
    variant: str,
    settings_fingerprint: str,
) -> bool:
    """Plan + FS + stamp. Prefer calendar phase split for batch work (FS off session)."""
    plan = _plan_placeholder_dummy_variant_swap(placeholder, variant, settings_fingerprint)
    if not plan:
        return False
    applied = _apply_dummy_variant_fs(plan)
    if plan.get("stamp_extra"):
        _stamp_placeholder_dummy_variant_extra(
            placeholder,
            variant=variant,
            settings_fingerprint=settings_fingerprint,
        )
    return bool(applied)


def _query_placeholders_for_calendar_phase(session, win_start: date, win_end: date):
    """Placeholders to evaluate: coming-soon rows, TBA (no date), date in window, or pinned.

    Skips rows with no movie/episode link (same as the per-row target resolver).
    """
    movie_date_col = _preferred_movie_date_column()
    in_window_movie = and_(
        Placeholder.movie_id.isnot(None),
        or_(
            movie_date_col.is_(None),
            movie_date_col.between(win_start, win_end),
        ),
    )
    in_window_episode = and_(
        Placeholder.episode_id.isnot(None),
        or_(
            Episode.air_date.is_(None),
            Episode.air_date.between(win_start, win_end),
        ),
    )
    pinned_movie = and_(
        Placeholder.movie_id.isnot(None),
        Movie.force_placeholder == True,  # noqa: E712
    )
    pinned_episode = and_(
        Placeholder.episode_id.isnot(None),
        Episode.force_placeholder == True,  # noqa: E712
    )
    return (
        session.query(Placeholder)
        .outerjoin(Movie, Placeholder.movie_id == Movie.id)
        .outerjoin(Episode, Placeholder.episode_id == Episode.id)
        .filter(Placeholder.has_placeholder == True)  # noqa: E712
        .filter(or_(Placeholder.movie_id.isnot(None), Placeholder.episode_id.isnot(None)))
        .filter(
            or_(
                Placeholder.display_status.in_(_COMING_SOON_STATUS_VALUES),
                in_window_movie,
                in_window_episode,
                pinned_movie,
                pinned_episode,
            )
        )
    )


def _placeholder_target(session, placeholder: Placeholder) -> tuple[str | None, date | None, bool, str | None, bool]:
    """Return (media_type, target_date, has_file, release_type, release_type_preferred)"""
    if getattr(placeholder, "movie_id", None):
        movie = session.query(Movie).get(int(placeholder.movie_id))
        if not movie:
            return None, None, False, None, False
        from services.collections.membership import load_lookahead_exempt_sets

        if load_lookahead_exempt_sets(session).is_movie_exempt(movie):
            target_date, release_type, is_preferred = _fallback_movie_display_release_date(movie)
        else:
            target_date, release_type, is_preferred = _preferred_movie_release_date(movie)
        return "movie", target_date, bool(getattr(movie, "has_file", False)), release_type, is_preferred

    if getattr(placeholder, "episode_id", None):
        episode = session.query(Episode).get(int(placeholder.episode_id))
        if not episode:
            return None, None, False, None, False
        # Episodes don't have release type preferences; air_date is singular
        return "episode", getattr(episode, "air_date", None), bool(getattr(episode, "has_file", False)), None, False

    return None, None, False, None, False


def run_calendar_phase(*, on_progress=None) -> dict[str, Any]:
    """Evaluate placeholder release-window statuses and apply updates in batches.

    Each batch of CALENDAR_PHASE_BATCH_SIZE placeholders is loaded, evaluated,
    written, and committed in its own short-lived session. This prevents one
    long-running transaction from blocking unrelated worker job claims (e.g.
    webhook commits sitting behind a 49k-row scan).

    Phase 5 class-singleton gate: if another worker is already running this
    phase (e.g. scheduled and webhook-triggered overlap), we skip cleanly so
    two instances cannot fight over the same placeholder rows.

    ``on_progress(done, total, stats=None)`` is optional for live Activity updates.
    """
    import os
    import threading

    from services.source_of_truth.class_singleton import (
        release_class_singleton,
        start_heartbeat_thread,
        try_acquire_class_singleton,
    )

    stats: dict[str, Any] = {
        "scanned": 0,
        "on_disk_total": 0,
        "window_start": None,
        "window_end": None,
        "status_intents": 0,
        "status_applied": 0,
        "status_skipped": 0,
        "variant_switched": 0,
        "chunks_committed": 0,
        "errors": 0,
        # Placeholder ids whose status/reason changed (for Coming Soon art follow-up).
        "status_changed_placeholder_ids": [],
        # Targeted placeholder ids from this calendar pass that may need Coming Soon /
        # day-rollover art updates (status changes + active Coming Soon + in-window episodes).
        "art_candidate_placeholder_ids": [],
    }

    if not bool(getattr(settings, "ENABLE_STATUS_ORCHESTRATOR_CALENDAR", True)):
        stats["skipped"] = 1
        stats["reason"] = "calendar_phase_disabled"
        return stats

    owner = f"pid:{os.getpid()}:tid:{threading.get_ident()}"
    if not try_acquire_class_singleton("calendar_phase", owner=owner):
        logger.info(
            "calendar_phase: another runner holds the class-singleton gate; skipping",
            extra={"emoji_type": "info"},
        )
        stats["skipped"] = 1
        stats["reason"] = "class_singleton_busy"
        return stats
    _hb_thread, _hb_stop = start_heartbeat_thread("calendar_phase", owner=owner)
    try:
        return _run_calendar_phase_inner(stats, on_progress=on_progress)
    finally:
        try:
            _hb_stop.set()
        except Exception:
            pass
        release_class_singleton("calendar_phase", owner=owner)


def _run_calendar_phase_inner(stats: dict[str, Any], *, on_progress=None) -> dict[str, Any]:
    """Inner body of ``run_calendar_phase``; the outer wrapper owns the
    class-singleton gate + heartbeat lifecycle."""
    lookahead_days = int(settings.calendar_lookahead_days)
    placeholders_enabled = bool(settings.coming_soon_placeholders_enabled)
    countdown_enabled = bool(getattr(settings, "ENABLE_COMING_SOON_COUNTDOWN", True))
    now_date = local_today()
    settings_fingerprint = _calendar_variant_settings_fingerprint()
    win_start, win_end = _calendar_phase_window_bounds(now_date, lookahead_days)
    stats["window_start"] = win_start.isoformat()
    stats["window_end"] = win_end.isoformat()

    batch_size = max(1, int(getattr(settings, "CALENDAR_PHASE_BATCH_SIZE", 500) or 500))

    # Phase A: short read-only session to determine total + the candidate IDs.
    # We only fetch IDs (not full rows) so this transaction stays tiny — even
    # for ~50k rows it is just one indexed scan.
    scan_session = get_session()
    try:
        stats["on_disk_total"] = int(
            scan_session.query(func.count(Placeholder.id))
            .filter(Placeholder.has_placeholder == True)  # noqa: E712
            .scalar()
            or 0
        )
        candidate_ids = [
            int(row[0])
            for row in (
                _query_placeholders_for_calendar_phase(scan_session, win_start, win_end)
                .with_entities(Placeholder.id)
                .order_by(Placeholder.id.asc())
                .all()
            )
        ]
    finally:
        scan_session.close()

    total_ph = len(candidate_ids)
    stats["scanned"] = total_ph
    logger.info(
        f"Calendar phase: evaluating {total_ph} on-disk placeholder(s) in date window "
        f"{win_start.isoformat()}..{win_end.isoformat()} (or TBA / coming-soon status) "
        f"of {stats['on_disk_total']} total with files — computing release-window "
        f"statuses in batches of {batch_size}…",
        extra={"emoji_type": "info"},
    )

    if total_ph == 0:
        logger.info(
            "Calendar phase: nothing to change for the current release window.",
            extra={"emoji_type": "info"},
        )
        return stats

    scan_started = time.monotonic()
    last_heartbeat = scan_started
    heartbeat_s = 10.0
    art_candidate_ids: set[int] = set()

    # Phase B: short read plan → FS swaps with no session → short write (status + extra).
    for chunk_offset in range(0, total_ph, batch_size):
        chunk_ids = candidate_ids[chunk_offset:chunk_offset + batch_size]
        chunk_idx = chunk_offset // batch_size + 1
        chunk_total = (total_ph + batch_size - 1) // batch_size
        chunk_started = time.monotonic()
        chunk_intents: list[StatusIntent] = []
        planned_swaps: list[dict[str, Any]] = []
        chunk_status_skipped = 0

        session = get_session()
        try:
            placeholders = (
                session.query(Placeholder)
                .filter(Placeholder.id.in_(chunk_ids))
                .all()
            )

            for placeholder in placeholders:
                now_m = time.monotonic()
                if now_m - last_heartbeat >= heartbeat_s:
                    logger.info(
                        f"Calendar phase: still running release-window scan "
                        f"chunk={chunk_idx}/{chunk_total} elapsed_s={now_m - scan_started:.1f}",
                        extra={"emoji_type": "info"},
                    )
                    last_heartbeat = now_m

                media_type, target_date, has_file, release_type, release_type_preferred = _placeholder_target(session, placeholder)
                if not media_type:
                    continue

                force_pinned = _placeholder_force_pinned(session, placeholder)
                movie = session.get(Movie, int(placeholder.movie_id)) if placeholder.movie_id else None
                episode = (
                    session.get(Episode, int(placeholder.episode_id)) if placeholder.episode_id else None
                )
                decision = _compute_calendar_decision(
                    target_date=target_date,
                    has_file=has_file,
                    media_type=media_type,
                    lookahead_days=lookahead_days,
                    countdown_enabled=countdown_enabled,
                    placeholders_enabled=placeholders_enabled,
                    now_date=now_date,
                    release_type=release_type,
                    release_type_preferred=release_type_preferred,
                    force_pinned=force_pinned,
                    movie=movie,
                    episode=episode,
                    session=session,
                )

                if (
                    decision.status in _COMING_SOON_STATUS_VALUES
                    or (
                        media_type == "episode"
                        and target_date is not None
                        and win_start <= target_date <= win_end
                    )
                ):
                    art_candidate_ids.add(int(placeholder.id))

                desired_variant = _dummy_variant_for_status(decision.status)
                plan = _plan_placeholder_dummy_variant_swap(
                    placeholder, desired_variant, settings_fingerprint
                )
                if plan:
                    planned_swaps.append(plan)

                current_status = str(getattr(placeholder, "display_status", "") or "")
                current_reason = _normalize_reason(getattr(placeholder, "display_reason", None))
                desired_reason = _normalize_reason(decision.reason)

                # Important: bucketed status values (COMING_SOON_7, etc.) still need
                # daily updates to display_reason so users see daily countdown changes.
                if current_status == decision.status and current_reason == desired_reason:
                    chunk_status_skipped += 1
                    continue

                chunk_intents.append(
                    StatusIntent(
                        placeholder_id=int(placeholder.id),
                        new_status=decision.status,
                        reason=decision.reason,
                        source=StatusSource.CALENDAR_RELEASE_WINDOW,
                        trigger_nfo_refresh=True,
                        metadata={
                            "days_until_release": decision.days_until,
                            "media_type": media_type,
                            "target_date": str(target_date) if target_date else None,
                            "release_type": decision.release_type,
                            "release_type_preferred": decision.release_type_preferred,
                        },
                    )
                )
                try:
                    stats["status_changed_placeholder_ids"].append(int(placeholder.id))
                except Exception:
                    pass
        except Exception as exc:
            session.rollback()
            stats["errors"] += 1
            logger.error(
                f"Calendar phase chunk {chunk_idx}/{chunk_total} plan failed "
                f"(offset={chunk_offset}, size={len(chunk_ids)}): {exc}",
                extra={"emoji_type": "error"},
            )
            session.close()
            continue
        else:
            # Read plan only; discard session before write/FS.
            try:
                session.rollback()
            except Exception:
                pass
            session.close()

        chunk_applied = 0
        chunk_variant_switched = 0
        write_ok = False
        write_session = get_session()
        try:
            if chunk_intents:
                from services.source_of_truth.status_orchestrator import StatusOrchestrator

                orchestrator = StatusOrchestrator(session=write_session)
                chunk_applied = int(
                    orchestrator.apply_and_project_statuses(chunk_intents, enqueue_art=False) or 0
                )

            stamp_ids = [
                int(p["placeholder_id"])
                for p in planned_swaps
                if p.get("stamp_extra") and p.get("placeholder_id") is not None
            ]
            if stamp_ids:
                stamp_rows = (
                    write_session.query(Placeholder)
                    .filter(Placeholder.id.in_(stamp_ids))
                    .all()
                )
                by_id = {int(row.id): row for row in stamp_rows}
                for plan in planned_swaps:
                    if not plan.get("stamp_extra"):
                        continue
                    row = by_id.get(int(plan["placeholder_id"]))
                    if row is None:
                        continue
                    _stamp_placeholder_dummy_variant_extra(
                        row,
                        variant=str(plan.get("variant") or ""),
                        settings_fingerprint=str(plan.get("settings_fingerprint") or ""),
                    )
                    write_session.add(row)

            write_session.commit()
            write_ok = True
            stats["chunks_committed"] += 1
        except Exception as exc:
            write_session.rollback()
            stats["errors"] += 1
            logger.error(
                f"Calendar phase chunk {chunk_idx}/{chunk_total} write failed "
                f"(offset={chunk_offset}, size={len(chunk_ids)}): {exc}",
                extra={"emoji_type": "error"},
            )
        finally:
            write_session.close()

        # FS only after DB commit so a failed write cannot leave disk ahead of status/extra.
        if write_ok:
            failed_stamp_ids: list[int] = []
            for plan in planned_swaps:
                try:
                    if _apply_dummy_variant_fs(plan):
                        chunk_variant_switched += 1
                    elif plan.get("stamp_extra") and plan.get("placeholder_id") is not None:
                        failed_stamp_ids.append(int(plan["placeholder_id"]))
                except Exception as exc:
                    stats["errors"] += 1
                    if plan.get("stamp_extra") and plan.get("placeholder_id") is not None:
                        failed_stamp_ids.append(int(plan["placeholder_id"]))
                    logger.warning(
                        f"Calendar variant switch failed placeholder_id={plan.get('placeholder_id')}: {exc}",
                        extra={"emoji_type": "warning"},
                    )
            # Clear fingerprint so the next calendar pass retries FS for these rows.
            if failed_stamp_ids:
                fix_session = get_session()
                try:
                    rows = (
                        fix_session.query(Placeholder)
                        .filter(Placeholder.id.in_(failed_stamp_ids))
                        .all()
                    )
                    for row in rows:
                        extra = dict(getattr(row, "extra", {}) or {})
                        if "calendar_variant_settings_fingerprint" in extra:
                            extra.pop("calendar_variant_settings_fingerprint", None)
                            row.extra = extra
                            fix_session.add(row)
                    fix_session.commit()
                except Exception as fix_exc:
                    try:
                        fix_session.rollback()
                    except Exception:
                        pass
                    stats["errors"] += 1
                    logger.warning(
                        f"Calendar FS compensate failed for {len(failed_stamp_ids)} placeholder(s): {fix_exc}",
                        extra={"emoji_type": "warning"},
                    )
                finally:
                    try:
                        fix_session.close()
                    except Exception:
                        pass

        stats["status_intents"] += len(chunk_intents)
        stats["status_applied"] += chunk_applied
        stats["status_skipped"] += chunk_status_skipped
        stats["variant_switched"] += chunk_variant_switched

        done_ph = min(total_ph, chunk_offset + len(chunk_ids))
        if callable(on_progress):
            try:
                on_progress(done_ph, max(total_ph, 1), stats)
            except TypeError:
                try:
                    on_progress(done_ph, max(total_ph, 1))
                except Exception:
                    pass
            except Exception:
                pass

        logger.info(
            f"Calendar phase: chunk {chunk_idx}/{chunk_total} committed "
            f"({chunk_offset + len(chunk_ids)}/{total_ph} placeholders, "
            f"{len(chunk_intents)} intent(s) applied, "
            f"{chunk_variant_switched} variant switch(es), "
            f"{chunk_status_skipped} already matched) "
            f"chunk_s={time.monotonic() - chunk_started:.1f} "
            f"elapsed_s={time.monotonic() - scan_started:.1f}",
            extra={"emoji_type": "info"},
        )

    changed_ids = stats.get("status_changed_placeholder_ids") or []
    if isinstance(changed_ids, list) and changed_ids:
        # Stable unique ids for art follow-up.
        seen: set[int] = set()
        unique: list[int] = []
        for raw in changed_ids:
            try:
                pid = int(raw)
            except (TypeError, ValueError):
                continue
            if pid in seen:
                continue
            seen.add(pid)
            unique.append(pid)
        stats["status_changed_placeholder_ids"] = unique
        art_candidate_ids.update(unique)
    stats["art_candidate_placeholder_ids"] = sorted(art_candidate_ids)

    logger.info(
        "Calendar phase: release-window scan finished in "
        f"{time.monotonic() - scan_started:.1f}s — "
        f"{stats['status_intents']} title(s) needed a status or NFO update "
        f"({stats['status_skipped']} already matched, "
        f"{stats['variant_switched']} dummy variant switch(es), "
        f"{stats['chunks_committed']} chunk(s) committed, "
        f"{stats['status_applied']} intent(s) applied).",
        extra={"emoji_type": "info"},
    )

    return stats
