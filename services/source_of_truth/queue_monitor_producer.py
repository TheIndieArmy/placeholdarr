from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from core.config import settings
from core.logger import logger
from sqlalchemy.orm.attributes import flag_modified

from services.messages import render as render_message
from services.postgres.db import bind_worker_pool_role, get_session
from services.postgres.models import Episode, Movie, Placeholder, Season, Series
from services.activity_snapshot import clear_queue_download_snapshot, set_queue_download_snapshot
from services.source_of_truth.arr_api import (
    ARR_HTTP_TIMEOUT_SECONDS,
    arr_has_grab_since,
    trigger_radarr_refresh_monitored_downloads,
    trigger_sonarr_refresh_monitored_downloads,
)
from services.source_of_truth.arr_commands import get_arr_command
from services.source_of_truth.status_intent import DisplayStatus, StatusIntent, StatusSource
from services.source_of_truth.status_orchestrator import StatusOrchestrator


ACTIVE_QUEUE_STATUSES = {
    DisplayStatus.SEARCHING.value,
    DisplayStatus.DOWNLOADING.value,
    DisplayStatus.IMPORT_IN_PROGRESS.value,
    "RETRYING",
    # NOT_FOUND, DOWNLOAD_UNAVAILABLE, and IMPORT_BLOCKED are terminal for
    # queue-monitor purposes; do not keep polling/nudging ARR.
}

# Arr /queue statuses that mean the download path is blocked; monitor stops immediately.
_STALLED_QUEUE_STATUSES = frozenset(
    {
        "downloadclientunavailable",
        "warning",
        "error",
        "failed",
    }
)

# Search command lifecycle done (Sonarr/Radarr CommandStatus).
_SEARCH_COMMAND_TERMINAL = frozenset(
    {"completed", "failed", "aborted", "cancelled", "orphaned"}
)

# Consecutive poll failures (unknown status or missing Arr endpoint) before we
# treat stored search command ids as finished so SEARCHING cannot hang forever.
_SEARCH_COMMAND_POLL_FAILURE_LIMIT = 3


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _from_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def _normalize_instance_key(value: Any) -> str:
    return str(value or "").strip().lower()


def _queue_monitor_arr_target(
    *,
    movie: Movie | None = None,
    episode: Episode | None = None,
    series: Any | None = None,
) -> tuple[str, str] | None:
    """Return ``(arr_type, instance_key)`` for the row the queue monitor should poll.

    Require a concrete ``instance_key`` on the catalog row. Do not fall back to
    ``is_4k`` resolution: with three or more Arr slots that flag is ambiguous.
    """
    from services.catalog_identity import is_reserved_instance_key

    if movie is not None:
        key = _normalize_instance_key(getattr(movie, "instance_key", None))
        if key and is_reserved_instance_key(key):
            # Catalog-sourced rows have no Arr queue to poll until add-on-play creates an Arr row.
            return None
        if key:
            return ("radarr", key)
        logger.warning(
            f"Queue monitor skipped movie_id={getattr(movie, 'id', None)}: missing instance_key",
            extra={"emoji_type": "warning"},
        )
        return None

    series_obj = series
    if series_obj is None and episode is not None:
        season = getattr(episode, "season", None)
        series_obj = getattr(season, "series", None) if season else None
    if series_obj is not None:
        key = _normalize_instance_key(getattr(series_obj, "instance_key", None))
        if key and is_reserved_instance_key(key):
            return None
        if key:
            return ("sonarr", key)
        logger.warning(
            f"Queue monitor skipped series_id={getattr(series_obj, 'id', None)}: missing instance_key",
            extra={"emoji_type": "warning"},
        )
        return None
    return None


def _expire_stale_queue_monitor_flags(session) -> None:
    """FM-15 mitigation: clear playback queue-monitor flags older than 24 hours."""
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        session.query(Placeholder).filter(
            Placeholder.queue_monitor_active == True,  # noqa: E712
            Placeholder.queue_monitor_active_set_at.isnot(None),
            Placeholder.queue_monitor_active_set_at < cutoff,
        ).update(
            {
                Placeholder.queue_monitor_active: False,
                Placeholder.queue_monitor_active_set_at: None,
            },
            synchronize_session=False,
        )
    except Exception:
        pass


def _should_emit_wait_log(qm: dict[str, Any], key: str, now: datetime, *, period_seconds: int = 60) -> bool:
    """Rate-limit wait-state logs by storing last-emitted timestamp in placeholder.extra."""
    last = _from_iso(qm.get(key))
    if last is None or (now - last).total_seconds() >= float(max(1, period_seconds)):
        qm[key] = _to_iso(now)
        return True
    return False


def _collect_queue_monitor_poll_context(session):
    """Shared scan: active queue-like placeholders that map to Radarr/Sonarr queue polling.

    Returns None when there is nothing to poll or nudge. Otherwise a dict with
    movie_targets, episode_targets, and the Arr instance keys to poll.

    Only placeholders with ``queue_monitor_active`` set (playback-initiated ARR
    search) are considered; the producer sleeps idle until NOTIFY otherwise.
    """
    q = session.query(Placeholder).filter(
        Placeholder.has_placeholder == True,  # noqa: E712
        Placeholder.display_status.in_(ACTIVE_QUEUE_STATUSES),
        Placeholder.queue_monitor_active == True,  # noqa: E712
    )

    placeholders = q.all()
    if not placeholders:
        return None

    radarr_instance_keys: set[str] = set()
    sonarr_instance_keys: set[str] = set()

    movie_ids = [int(ph.movie_id) for ph in placeholders if getattr(ph, "movie_id", None)]
    episode_ids = [int(ph.episode_id) for ph in placeholders if getattr(ph, "episode_id", None)]
    from services.source_of_truth.tv_density import PLACEHOLDER_KIND_SERIES_STUB, PLACEHOLDER_KIND_SEASON_STUB

    series_stub_ids = [
        int(ph.series_id)
        for ph in placeholders
        if getattr(ph, "series_id", None)
        and getattr(ph, "episode_id", None) is None
        and getattr(ph, "movie_id", None) is None
        and str(getattr(ph, "placeholder_kind", "") or "") in {PLACEHOLDER_KIND_SERIES_STUB, PLACEHOLDER_KIND_SEASON_STUB}
    ]

    movie_map = {
        int(row.id): row
        for row in session.query(Movie).filter(Movie.id.in_(movie_ids)).all()
    } if movie_ids else {}
    episode_map = {
        int(row.id): row
        for row in session.query(Episode).filter(Episode.id.in_(episode_ids)).all()
    } if episode_ids else {}
    series_map = {
        int(row.id): row
        for row in session.query(Series).filter(Series.id.in_(series_stub_ids)).all()
    } if series_stub_ids else {}

    movie_targets: list[tuple[Placeholder, Movie, str]] = []
    episode_targets: list[tuple[Placeholder, Episode, str]] = []
    series_stub_targets: list[tuple[Placeholder, Series, str, int | None]] = []

    for ph in placeholders:
        movie = movie_map.get(int(ph.movie_id)) if getattr(ph, "movie_id", None) else None
        episode = episode_map.get(int(ph.episode_id)) if getattr(ph, "episode_id", None) else None

        if movie is not None:
            if bool(getattr(movie, "has_file", False)):
                continue
            radarrid = getattr(movie, "radarrid", None)
            if not radarrid:
                continue
            target = _queue_monitor_arr_target(movie=movie)
            if not target:
                continue
            _arr_type, instance_key = target
            movie_targets.append((ph, movie, instance_key))
            radarr_instance_keys.add(instance_key)
            continue

        if episode is not None:
            if bool(getattr(episode, "has_file", False)):
                continue
            sonarrid = getattr(episode, "sonarrid", None)
            if not sonarrid:
                continue
            target = _queue_monitor_arr_target(episode=episode)
            if not target:
                continue
            _arr_type, instance_key = target
            episode_targets.append((ph, episode, instance_key))
            sonarr_instance_keys.add(instance_key)
            continue

        kind = str(getattr(ph, "placeholder_kind", "") or "")
        if (
            kind in {PLACEHOLDER_KIND_SERIES_STUB, PLACEHOLDER_KIND_SEASON_STUB}
            and getattr(ph, "series_id", None)
            and getattr(ph, "episode_id", None) is None
        ):
            series = series_map.get(int(ph.series_id))
            if series is None or bool(getattr(series, "is_deleted", False)):
                continue
            if not getattr(series, "sonarrid", None):
                continue
            target = _queue_monitor_arr_target(series=series)
            if not target:
                continue
            _arr_type, instance_key = target
            stub_season_id = int(ph.season_id) if kind == PLACEHOLDER_KIND_SEASON_STUB and getattr(ph, "season_id", None) else None
            series_stub_targets.append((ph, series, instance_key, stub_season_id))
            sonarr_instance_keys.add(instance_key)

    if not movie_targets and not episode_targets and not series_stub_targets:
        return None

    return {
        "placeholders": placeholders,
        "movie_targets": movie_targets,
        "episode_targets": episode_targets,
        "series_stub_targets": series_stub_targets,
        "radarr_instance_keys": radarr_instance_keys,
        "sonarr_instance_keys": sonarr_instance_keys,
    }


def _queue_item_percent(queue_item: dict[str, Any] | None) -> int:
    if not isinstance(queue_item, dict):
        return 0
    try:
        size_left = float(queue_item.get("sizeleft", queue_item.get("sizeLeft", 0)) or 0)
        size_total = float(queue_item.get("size", queue_item.get("totalSize", 0)) or 0)
        if size_total <= 0:
            return 0
        return int(max(0.0, min(100.0, 100.0 - ((size_left / size_total) * 100.0))))
    except Exception:
        return 0


def _best_queue_item_for_series(
    session,
    series: Series,
    queue_map: dict[str, dict[str, Any]],
    *,
    season_id: int | None = None,
) -> dict[str, Any] | None:
    """Pick the highest-priority Sonarr queue row among episodes of this series (optional season)."""
    q = (
        session.query(Episode.sonarrid)
        .join(Season, Episode.season_id == Season.id)
        .filter(
            Season.series_id == int(series.id),
            Episode.sonarrid.isnot(None),
            Episode.is_deleted == False,  # noqa: E712
        )
    )
    if season_id is not None:
        q = q.filter(Episode.season_id == int(season_id))
    episode_sonarr_ids = [str(r[0]) for r in q.all() if r and r[0] is not None]
    best: dict[str, Any] | None = None
    best_rank = -1
    for eid in episode_sonarr_ids:
        item = queue_map.get(str(eid))
        if not isinstance(item, dict):
            continue
        rank = _queue_status_priority(
            item.get("status"),
            item.get("trackedDownloadState") or item.get("trackedDownloadState"),
        )
        if rank > best_rank:
            best_rank = rank
            best = item
    return best


def _publish_queue_activity_snapshot(
    session,
    movie_targets: list[tuple[Placeholder, Movie, str]],
    episode_targets: list[tuple[Placeholder, Episode, str]],
    radarr_maps: dict[str, dict[str, dict[str, Any]]],
    sonarr_maps: dict[str, dict[str, dict[str, Any]]],
    series_stub_targets: list[tuple[Placeholder, Series, str, int | None]] | None = None,
) -> None:
    """Publish a batched view of titles the queue monitor is tracking (for the activity page)."""
    stub_targets = series_stub_targets or []
    ph_ids = (
        [int(ph.id) for ph, _, _ in movie_targets]
        + [int(ph.id) for ph, _, _ in episode_targets]
        + [int(ph.id) for ph, _, _, _ in stub_targets]
    )
    fresh: dict[int, Placeholder] = {}
    if ph_ids:
        fresh = {int(r.id): r for r in session.query(Placeholder).filter(Placeholder.id.in_(ph_ids)).all()}

    items: list[dict[str, Any]] = []
    for ph, movie, instance_key in movie_targets:
        ph2 = fresh.get(int(ph.id), ph)
        qm = radarr_maps.get(instance_key) or {}
        qi = qm.get(str(getattr(movie, "radarrid", "") or "")) or {}
        pct = _queue_item_percent(qi if isinstance(qi, dict) else None)
        status = str(getattr(ph2, "display_status", "") or "")
        reason = str(getattr(ph2, "display_reason", "") or "").strip()
        line = status
        if reason:
            line = f"{status} — {reason}" if status else reason
        if pct and status.upper() == "DOWNLOADING":
            line = f"{line} ({pct}%)" if line else f"{pct}%"
        items.append(
            {
                "kind": "movie",
                "title": str(getattr(movie, "title", "") or "Movie").strip() or "Movie",
                "subtitle": str(getattr(movie, "year", "") or ""),
                "instance": instance_key or "—",
                "line": line or "—",
                "arr_percent": pct or None,
            }
        )

    for ph, episode, instance_key in episode_targets:
        ph2 = fresh.get(int(ph.id), ph)
        season = getattr(episode, "season", None)
        series = getattr(season, "series", None) if season else None
        st = str(getattr(series, "title", "") or "").strip()
        sn = int(getattr(season, "season_number", 0) or 0) if season else 0
        en = int(getattr(episode, "episode_number", 0) or 0)
        et = str(getattr(episode, "title", "") or "").strip() or "Episode"
        subtitle = f"S{sn:02d}E{en:02d} — {et}"
        title = st or "TV"
        qm = sonarr_maps.get(instance_key) or {}
        qi = qm.get(str(getattr(episode, "sonarrid", "") or "")) or {}
        pct = _queue_item_percent(qi if isinstance(qi, dict) else None)
        status = str(getattr(ph2, "display_status", "") or "")
        reason = str(getattr(ph2, "display_reason", "") or "").strip()
        line = status
        if reason:
            line = f"{status} — {reason}" if status else reason
        if pct and status.upper() == "DOWNLOADING":
            line = f"{line} ({pct}%)" if line else f"{pct}%"
        items.append(
            {
                "kind": "episode",
                "title": title,
                "subtitle": subtitle,
                "instance": instance_key or "—",
                "line": line or "—",
                "arr_percent": pct or None,
            }
        )

    for ph, series, instance_key, stub_season_id in stub_targets:
        ph2 = fresh.get(int(ph.id), ph)
        title = str(getattr(series, "title", "") or "").strip() or "TV"
        qm = sonarr_maps.get(instance_key) or {}
        qi = _best_queue_item_for_series(session, series, qm, season_id=stub_season_id) or {}
        pct = _queue_item_percent(qi if isinstance(qi, dict) else None)
        status = str(getattr(ph2, "display_status", "") or "")
        reason = str(getattr(ph2, "display_reason", "") or "").strip()
        line = status
        if reason:
            line = f"{status}: {reason}" if status else reason
        if pct and status.upper() == "DOWNLOADING":
            line = f"{line} ({pct}%)" if line else f"{pct}%"
        subtitle = "Season placeholder" if stub_season_id is not None else "Series placeholder"
        if stub_season_id is not None:
            season = session.query(Season).filter(Season.id == int(stub_season_id)).first()
            if season is not None:
                subtitle = f"Season {int(getattr(season, 'season_number', 0) or 0):02d} placeholder"
        items.append(
            {
                "kind": "season_stub" if stub_season_id is not None else "series_stub",
                "title": title,
                "subtitle": subtitle,
                "instance": instance_key or "-",
                "line": line or "-",
                "arr_percent": pct or None,
            }
        )

    set_queue_download_snapshot(items)


def _queue_endpoint(base_url: str) -> str:
    root = str(base_url or "").rstrip("/")
    if not root:
        return ""
    if "/api/" in root or root.endswith("/api"):
        return f"{root}/queue"
    return f"{root}/api/v3/queue"


def _safe_extra_dict(placeholder: Placeholder) -> dict[str, Any]:
    raw = getattr(placeholder, "extra", None)
    if isinstance(raw, dict):
        return dict(raw)
    return {}


def _queue_status_priority(status_value: Any, tracked_state_value: Any = None) -> int:
    """Rank queue records so active download states win over stale completed rows."""
    status = str(status_value or "").strip().lower()
    tracked_state = str(tracked_state_value or "").strip().lower()

    if status == "downloading":
        return 100
    if status in {"queued", "paused", "delay", "downloadclientunavailable", "fallback"}:
        return 90
    if status == "completed":
        if tracked_state in {"importpending", "importing", "importblocked", "failedpending"}:
            return 80
        return 70
    if status in {"warning", "error", "failed"}:
        return 60
    return 50


class QueueMonitorProducer:
    """DB-native queue monitor that infers retry/error after queue exit.

    Available transitions remain import-event-driven and are intentionally not
    implemented in this producer.

    Poll interval: ``QUEUE_MONITOR_POLL_INTERVAL_SECONDS`` when >0, else ``CHECK_INTERVAL``
    (see ``core.config.Settings`` comments — two names kept for backward compatibility).
    """

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._qm_listen_registered = False
        self._thread: threading.Thread | None = None
        poll_override = int(getattr(settings, "QUEUE_MONITOR_POLL_INTERVAL_SECONDS", 0) or 0)
        self._poll_interval = max(
            1,
            poll_override if poll_override > 0 else int(getattr(settings, "CHECK_INTERVAL", 10) or 10),
        )
        self._retry_grace_seconds = max(30, int(getattr(settings, "QUEUE_MONITOR_RETRY_GRACE_SECONDS", 300) or 300))
        self._search_timeout_seconds = max(
            1,
            int(getattr(settings, "QUEUE_MONITOR_SEARCH_TIMEOUT_SECONDS", 5) or 5),
        )
        self._arr_refresh_interval = max(
            0,
            int(getattr(settings, "QUEUE_MONITOR_REFRESH_MONITORED_DOWNLOADS_INTERVAL_SECONDS", 0) or 0),
        )
        self._arr_refresh_stagger = max(
            0,
            int(getattr(settings, "QUEUE_MONITOR_REFRESH_STAGGER_SECONDS", 0) or 0),
        )
        self._notify_safety_seconds = float(
            max(30, int(getattr(settings, "QUEUE_MONITOR_NOTIFY_SAFETY_POLL_SECONDS", 300) or 300))
        )

    def _on_queue_monitor_notify(self, _payload: Any) -> None:
        self._wake_event.set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        try:
            from services.postgres.notifier import QUEUE_MONITOR_CHANNEL, start_shared_notifier

            notifier = start_shared_notifier()
            notifier.listen(QUEUE_MONITOR_CHANNEL, self._on_queue_monitor_notify)
            self._qm_listen_registered = True
            logger.info(
                f"Queue monitor listening on NOTIFY channel '{QUEUE_MONITOR_CHANNEL}'",
                extra={"emoji_type": "gear"},
            )
        except Exception as exc:
            logger.warning(
                f"Queue monitor could not register NOTIFY listener: {exc}",
                extra={"emoji_type": "warning"},
            )
        self._thread = threading.Thread(target=self._run_loop, name="queue-monitor-producer", daemon=True)
        self._thread.start()
        refresh_note = (
            f" arr_refresh_monitored_downloads={self._arr_refresh_interval}s stagger={self._arr_refresh_stagger}s"
            if self._arr_refresh_interval > 0
            else " arr_refresh_monitored_downloads=off"
        )
        logger.info(
            f"Queue monitor producer started poll_interval={self._poll_interval}s "
            f"(CHECK_INTERVAL={getattr(settings, 'CHECK_INTERVAL', 10)}) "
            f"retry_grace={self._retry_grace_seconds}s "
            f"search_timeout={self._search_timeout_seconds}s{refresh_note}",
            extra={"emoji_type": "gear"},
        )

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._qm_listen_registered:
            try:
                from services.postgres.notifier import QUEUE_MONITOR_CHANNEL, get_shared_notifier

                get_shared_notifier().unlisten(QUEUE_MONITOR_CHANNEL)
            except Exception:
                pass
            self._qm_listen_registered = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        logger.info("Queue monitor producer stopped", extra={"emoji_type": "info"})

    def _run_loop(self) -> None:
        """Idle until NOTIFY / safety timeout while no flagged placeholders; tight poll while active."""
        # Long-lived daemon: keep polling/Arr nudges on the worker pool.
        bind_worker_pool_role()
        poll_iv = float(self._poll_interval)
        refresh_iv = float(max(0, int(self._arr_refresh_interval)))
        safety = float(self._notify_safety_seconds)

        while not self._stop_event.is_set():
            probe = get_session()
            try:
                ctx = _collect_queue_monitor_poll_context(probe)
            finally:
                probe.close()

            if ctx is None:
                clear_queue_download_snapshot()
                # Do not clear() before wait: NOTIFY between the idle probe and
                # clear() would be lost until the safety poll (see worker drain-race fix).
                if not self._wake_event.is_set():
                    self._wake_event.wait(timeout=safety)
                self._wake_event.clear()
                continue

            logger.debug(
                "Queue monitor NOTIFY mode: active flagged placeholders — polling",
                extra={"emoji_type": "debug"},
            )

            next_poll = time.monotonic()
            next_refresh = time.monotonic() + self._arr_refresh_stagger if refresh_iv > 0 else float("inf")

            while not self._stop_event.is_set():
                now = time.monotonic()
                if now >= next_poll:
                    t0 = time.monotonic()
                    try:
                        self._poll_once()
                    except Exception as e:
                        logger.error(f"Queue monitor poll cycle failed: {e}", extra={"emoji_type": "error"})
                    next_poll = t0 + poll_iv

                now = time.monotonic()
                if refresh_iv > 0 and now >= next_refresh:
                    t1 = time.monotonic()
                    try:
                        self._nudge_arr_monitored_downloads()
                    except Exception as e:
                        logger.error(f"Queue monitor ARR refresh command failed: {e}", extra={"emoji_type": "error"})
                    next_refresh = t1 + refresh_iv

                probe = get_session()
                try:
                    still_active = _collect_queue_monitor_poll_context(probe) is not None
                finally:
                    probe.close()

                if not still_active:
                    break

                now = time.monotonic()
                delay = min(next_poll, next_refresh) - now
                self._stop_event.wait(max(0.25, delay))

    def _nudge_arr_monitored_downloads(self) -> None:
        """POST RefreshMonitoredDownloads so Radarr/Sonarr pick up queue changes before our next /queue read."""
        ctx = None
        session = get_session()
        try:
            ctx = _collect_queue_monitor_poll_context(session)
        finally:
            try:
                session.close()
            except Exception:
                pass
        if ctx is None:
            return
        ok: list[str] = []
        for key in sorted(ctx.get("radarr_instance_keys") or ()):
            if trigger_radarr_refresh_monitored_downloads(instance_key=key):
                ok.append(key)
        for key in sorted(ctx.get("sonarr_instance_keys") or ()):
            if trigger_sonarr_refresh_monitored_downloads(instance_key=key):
                ok.append(key)
        if ok:
            logger.debug(
                f"Queue monitor triggered RefreshMonitoredDownloads: {','.join(ok)}",
                extra={"emoji_type": "refresh"},
            )

    def _poll_once(self) -> None:
        """One full poll cycle: scan -> ARR HTTP (no DB held) -> apply intents.

        Phase 1 connection-lifecycle: this method previously held one DB
        session across all four ARR HTTP calls (each up to ARR_HTTP_TIMEOUT_SECONDS).
        Now we run in three short phases:

        1. Read-only scan session: figure out which ARR endpoints we need
           to poll. Closed before HTTP.
        2. HTTP phase: poll Radarr/Sonarr without any DB connection held.
        3. Apply session: re-collect targets, build intents, publish
           snapshot, commit. Closed at the end.

        Re-collecting targets in phase 3 keeps the apply step on fresh data
        (a placeholder may have completed during the HTTP window).
        """
        # Phase 1: scan to determine which ARR endpoints need polling.
        scan_session = get_session()
        try:
            _expire_stale_queue_monitor_flags(scan_session)
            scan_ctx = _collect_queue_monitor_poll_context(scan_session)
            if scan_ctx is None:
                clear_queue_download_snapshot()
                try:
                    scan_session.commit()
                except Exception:
                    scan_session.rollback()
                return
            radarr_keys = set(scan_ctx.get("radarr_instance_keys") or ())
            sonarr_keys = set(scan_ctx.get("sonarr_instance_keys") or ())
            try:
                scan_session.commit()
            except Exception:
                scan_session.rollback()
        finally:
            try:
                scan_session.close()
            except Exception:
                pass

        # Phase 2: ARR HTTP without holding any DB connection.
        radarr_maps = {key: self._poll_radarr_queue(instance_key=key) for key in radarr_keys}
        sonarr_maps = {key: self._poll_sonarr_queue(instance_key=key) for key in sonarr_keys}

        # Phase 3: re-collect on a fresh session and apply intents.
        apply_session = get_session()
        try:
            ctx = _collect_queue_monitor_poll_context(apply_session)
            if ctx is None:
                # Nothing left to apply (placeholders cleared during HTTP window).
                try:
                    apply_session.commit()
                except Exception:
                    apply_session.rollback()
                return

            movie_targets = ctx["movie_targets"]
            episode_targets = ctx["episode_targets"]
            series_stub_targets = ctx.get("series_stub_targets") or []
            placeholders = ctx["placeholders"]

            orchestrator = StatusOrchestrator(session=apply_session)
            intents: list[StatusIntent] = []

            command_status_cache: dict[tuple[str, str, int], str] = {}

            for ph, movie, instance_key in movie_targets:
                queue_map = radarr_maps.get(instance_key) or {}
                queue_item = queue_map.get(str(getattr(movie, "radarrid", "")))
                intent = self._build_intent_for_placeholder(
                    ph,
                    queue_item,
                    arr_type="radarr",
                    instance_key=instance_key,
                    movie=movie,
                    command_status_cache=command_status_cache,
                )
                if intent:
                    intents.append(intent)

            for ph, episode, instance_key in episode_targets:
                queue_map = sonarr_maps.get(instance_key) or {}
                queue_item = queue_map.get(str(getattr(episode, "sonarrid", "")))
                season = getattr(episode, "season", None)
                series = getattr(season, "series", None) if season else None
                intent = self._build_intent_for_placeholder(
                    ph,
                    queue_item,
                    arr_type="sonarr",
                    instance_key=instance_key,
                    episode=episode,
                    series=series,
                    command_status_cache=command_status_cache,
                )
                if intent:
                    intents.append(intent)

            for ph, series, instance_key, stub_season_id in series_stub_targets:
                queue_map = sonarr_maps.get(instance_key) or {}
                queue_item = _best_queue_item_for_series(
                    apply_session,
                    series,
                    queue_map,
                    season_id=stub_season_id,
                )
                intent = self._build_intent_for_placeholder(
                    ph,
                    queue_item,
                    arr_type="sonarr",
                    instance_key=instance_key,
                    series=series,
                    command_status_cache=command_status_cache,
                )
                if intent:
                    intents.append(intent)

            if intents:
                applied = orchestrator.apply_and_project_statuses(intents)
                logger.info(
                    f"Queue monitor applied={applied} intents={len(intents)} active_placeholders={len(placeholders)}",
                    extra={"emoji_type": "process"},
                )

            _publish_queue_activity_snapshot(
                apply_session,
                movie_targets,
                episode_targets,
                radarr_maps,
                sonarr_maps,
                series_stub_targets=series_stub_targets,
            )
            apply_session.commit()
        finally:
            try:
                apply_session.close()
            except Exception:
                pass

    def _poll_radarr_queue(self, *, instance_key: str) -> dict[str, dict[str, Any]]:
        key = str(instance_key or "").strip().lower()
        if not key:
            return {}
        base_url, api_key = settings.resolve_arr_endpoint("radarr", instance_key=key)
        return self._poll_queue_map(base_url, api_key, id_field="movieId")

    def _poll_sonarr_queue(self, *, instance_key: str) -> dict[str, dict[str, Any]]:
        key = str(instance_key or "").strip().lower()
        if not key:
            return {}
        base_url, api_key = settings.resolve_arr_endpoint("sonarr", instance_key=key)
        return self._poll_queue_map(base_url, api_key, id_field="episodeId")

    def _poll_queue_map(self, base_url: str, api_key: str, *, id_field: str) -> dict[str, dict[str, Any]]:
        if not base_url or not api_key:
            return {}

        endpoint = _queue_endpoint(base_url)
        if not endpoint:
            return {}

        try:
            response = requests.get(endpoint, headers={"X-Api-Key": api_key}, timeout=ARR_HTTP_TIMEOUT_SECONDS)
            response.raise_for_status()
            payload = response.json() if response.text else {}
            records = payload.get("records", []) if isinstance(payload, dict) else []
            result: dict[str, dict[str, Any]] = {}
            for rec in records:
                rec_id = rec.get(id_field)
                if rec_id is None:
                    continue
                key = str(rec_id)
                existing = result.get(key)
                if existing is None:
                    result[key] = rec
                    continue

                existing_priority = _queue_status_priority(
                    existing.get("status"),
                    existing.get("trackedDownloadState"),
                )
                candidate_priority = _queue_status_priority(
                    rec.get("status"),
                    rec.get("trackedDownloadState"),
                )
                if candidate_priority >= existing_priority:
                    result[key] = rec
            return result
        except Exception as e:
            logger.error(f"Queue monitor failed polling endpoint={endpoint}: {e}", extra={"emoji_type": "error"})
            return {}

    def _command_ids_from_qm(self, qm: dict[str, Any]) -> list[int]:
        raw = qm.get("arr_command_ids")
        if not isinstance(raw, list):
            single = qm.get("arr_command_id")
            raw = [single] if single is not None else []
        out: list[int] = []
        for item in raw:
            try:
                cid = int(item)
            except (TypeError, ValueError):
                continue
            if cid > 0 and cid not in out:
                out.append(cid)
        return out

    def _search_commands_finished(
        self,
        *,
        qm: dict[str, Any],
        arr_type: str,
        instance_key: str,
        command_status_cache: dict[tuple[str, str, int], str],
    ) -> bool:
        """True when stored Arr search command ids are all terminal (or none stored).

        Missing Arr endpoint or repeated command-status poll failures do not count as
        "still searching" forever: after ``_SEARCH_COMMAND_POLL_FAILURE_LIMIT`` consecutive
        bad polls we treat the command set as finished so post-search grace can run.
        """
        ids = self._command_ids_from_qm(qm)
        if not ids:
            return True
        key = str(instance_key or "").strip().lower()
        kind = str(arr_type or "").strip().lower()
        if not key or kind not in {"radarr", "sonarr"}:
            return True

        failures_raw = qm.get("arr_command_poll_failures")
        failures: dict[str, int] = {}
        if isinstance(failures_raw, dict):
            for fail_key, fail_val in failures_raw.items():
                try:
                    failures[str(fail_key)] = int(fail_val)
                except (TypeError, ValueError):
                    continue

        def _bump_failure(token: str) -> int:
            nxt = int(failures.get(token, 0) or 0) + 1
            failures[token] = nxt
            qm["arr_command_poll_failures"] = failures
            return nxt

        def _clear_failure(token: str) -> None:
            if token in failures:
                failures.pop(token, None)
                qm["arr_command_poll_failures"] = failures

        base_url, api_key = settings.resolve_arr_endpoint(kind, instance_key=key)
        if not base_url or not api_key:
            # Do not pretend commands finished; retry until the failure cap.
            fail_n = _bump_failure("_endpoint")
            if fail_n >= _SEARCH_COMMAND_POLL_FAILURE_LIMIT:
                logger.info(
                    "Queue monitor treating Arr search command(s) finished after repeated "
                    f"endpoint resolve failures instance_key={key} failures={fail_n} "
                    f"command_ids={ids}",
                    extra={"emoji_type": "warning"},
                )
                return True
            return False
        _clear_failure("_endpoint")

        for cid in ids:
            cache_key = (kind, key, int(cid))
            status = command_status_cache.get(cache_key)
            if status is None:
                try:
                    cmd = get_arr_command(base_url=base_url, api_key=api_key, command_id=int(cid))
                    status = str((cmd or {}).get("status") or "").strip().lower() or "unknown"
                except Exception:
                    status = "unknown"
                command_status_cache[cache_key] = status

            fail_token = str(int(cid))
            if status in _SEARCH_COMMAND_TERMINAL:
                _clear_failure(fail_token)
                continue

            if status == "unknown":
                fail_n = _bump_failure(fail_token)
                if fail_n >= _SEARCH_COMMAND_POLL_FAILURE_LIMIT:
                    logger.info(
                        "Queue monitor treating Arr search command finished after repeated "
                        f"status poll failures command_id={cid} failures={fail_n} "
                        f"instance_key={key}",
                        extra={"emoji_type": "warning"},
                    )
                    continue
                return False

            # queued / started / other non-terminal: still running.
            _clear_failure(fail_token)
            return False
        return True

    def _history_has_grab(
        self,
        *,
        qm: dict[str, Any],
        arr_type: str,
        instance_key: str,
        movie: Movie | None,
        episode: Episode | None,
        series: Series | None,
    ) -> bool:
        key = str(instance_key or "").strip().lower()
        kind = str(arr_type or "").strip().lower()
        if not key or kind not in {"radarr", "sonarr"}:
            return False
        base_url, api_key = settings.resolve_arr_endpoint(kind, instance_key=key)
        if not base_url or not api_key:
            return False
        since = (
            _from_iso(qm.get("search_commands_finished_at"))
            or _from_iso(qm.get("search_restarted_at"))
            or _from_iso(qm.get("empty_queue_search_started_at"))
        )
        # Require a lower bound so legacy monitors without timestamps cannot treat any
        # historical grab as "grabbed for this search" and block NOT_FOUND forever.
        if since is None:
            return False
        try:
            if kind == "radarr" and movie is not None and getattr(movie, "radarrid", None):
                return bool(
                    arr_has_grab_since(
                        arr_type="radarr",
                        base_url=base_url,
                        api_key=api_key,
                        since=since,
                        movie_id=int(movie.radarrid),
                    )
                )
            if kind == "sonarr":
                if episode is not None and getattr(episode, "sonarrid", None):
                    return bool(
                        arr_has_grab_since(
                            arr_type="sonarr",
                            base_url=base_url,
                            api_key=api_key,
                            since=since,
                            episode_id=int(episode.sonarrid),
                        )
                    )
                if series is not None and getattr(series, "sonarrid", None):
                    return bool(
                        arr_has_grab_since(
                            arr_type="sonarr",
                            base_url=base_url,
                            api_key=api_key,
                            since=since,
                            series_id=int(series.sonarrid),
                        )
                    )
        except Exception as exc:
            logger.debug(
                f"Queue monitor history grab check failed: {exc}",
                extra={"emoji_type": "debug"},
            )
        return False

    def _build_intent_for_placeholder(
        self,
        placeholder: Placeholder,
        queue_item: dict[str, Any] | None,
        *,
        arr_type: str,
        instance_key: str,
        movie: Movie | None = None,
        episode: Episode | None = None,
        series: Series | None = None,
        command_status_cache: dict[tuple[str, str, int], str] | None = None,
    ) -> StatusIntent | None:
        now = _utc_now()
        extra = _safe_extra_dict(placeholder)
        qm = dict(extra.get("queue_monitor") or {})
        cache = command_status_cache if command_status_cache is not None else {}

        seen_queue_once = bool(qm.get("seen_queue_once", False))
        left_queue_at = _from_iso(qm.get("left_queue_at"))

        current_status = str(getattr(placeholder, "display_status", "") or "")
        current_progress = getattr(placeholder, "display_progress", None)

        target_status = current_status
        target_reason = str(getattr(placeholder, "display_reason", "") or "")
        target_progress: int | None = current_progress if isinstance(current_progress, int) else None

        if queue_item:
            queue_status = str(queue_item.get("status", "") or "").strip().lower()
            tracked_state = str(queue_item.get("trackedDownloadState", "") or "").strip().lower()
            qm["seen_queue_once"] = True
            qm["left_queue_at"] = None
            qm["empty_queue_search_started_at"] = None
            qm["grab_history_wait_started_at"] = None
            qm["search_wait_last_log_at"] = None
            qm["left_queue_wait_last_log_at"] = None
            qm["last_seen_in_queue_at"] = _to_iso(now)
            qm["last_queue_status"] = queue_status
            qm["last_tracked_state"] = tracked_state

            if tracked_state == "importblocked":
                # Terminal: download finished but Arr will not auto-import.
                target_status = DisplayStatus.IMPORT_BLOCKED.value
                target_reason = render_message("queue.import.blocked", {})
                target_progress = None
                logger.info(
                    "Queue monitor terminal IMPORT_BLOCKED: "
                    f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                    f"arr_status={queue_status} tracked={tracked_state}",
                    extra={"emoji_type": "warning"},
                )
            elif queue_status == "downloading":
                progress = self._extract_progress(queue_item)
                if progress > 0:
                    target_status = DisplayStatus.DOWNLOADING.value
                    target_reason = render_message("queue.downloading", {"Progress": str(progress)})
                    target_progress = progress
                else:
                    target_status = DisplayStatus.SEARCHING.value
                    target_reason = render_message("queue.queued", {})
                    target_progress = None
            elif queue_status in {"queued", "delay", "paused"}:
                target_status = DisplayStatus.SEARCHING.value
                target_reason = render_message("queue.queued", {})
                target_progress = None
            elif queue_status == "completed":
                # Completed means download is done; tracked import states add clarity.
                target_status = DisplayStatus.IMPORT_IN_PROGRESS.value
                if tracked_state == "importpending":
                    target_reason = render_message("queue.import.pending", {})
                elif tracked_state == "importing":
                    target_reason = render_message("queue.import.importing", {})
                elif tracked_state == "failedpending":
                    target_reason = render_message("queue.import.failed_pending", {})
                else:
                    target_reason = render_message("queue.import.processing", {})
                target_progress = None
            elif queue_status in _STALLED_QUEUE_STATUSES:
                # Terminal: Arr still has a queue row but download cannot proceed without
                # operator action. Clear monitoring via orchestrator terminal_clear.
                target_status = DisplayStatus.DOWNLOAD_UNAVAILABLE.value
                if queue_status == "downloadclientunavailable":
                    target_reason = render_message("queue.stall.download_client", {})
                else:
                    target_reason = render_message("queue.stall.queue_failure", {})
                target_progress = None
                logger.info(
                    "Queue monitor terminal DOWNLOAD_UNAVAILABLE: "
                    f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                    f"arr_status={queue_status} reason={target_reason}",
                    extra={"emoji_type": "warning"},
                )
            else:
                target_status = DisplayStatus.SEARCHING.value
                # Operator-fallback line stays in English for diagnostics.
                target_reason = f"Queue status: {queue_status or 'unknown'}"
                target_progress = None
        else:
            if seen_queue_once:
                if not left_queue_at:
                    left_queue_at = now
                    qm["left_queue_at"] = _to_iso(now)

                elapsed = (now - left_queue_at).total_seconds() if left_queue_at else 0
                if elapsed < self._retry_grace_seconds:
                    target_status = "RETRYING"
                    target_reason = render_message("queue.retry.left_queue", {})
                    target_progress = None
                    if _should_emit_wait_log(qm, "left_queue_wait_last_log_at", now, period_seconds=60):
                        remaining = max(0, int(self._retry_grace_seconds - elapsed))
                        logger.info(
                            "Queue monitor waiting after queue exit: "
                            f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                            f"elapsed={int(elapsed)}s remaining={remaining}s status={target_status}",
                            extra={"emoji_type": "info"},
                        )
                else:
                    target_status = DisplayStatus.NOT_FOUND.value
                    target_reason = render_message("queue.not_found", {})
                    target_progress = None
                    qm["left_queue_wait_last_log_at"] = None
                    logger.info(
                        "Queue monitor terminal status reached after queue exit grace: "
                        f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                        f"elapsed={int(elapsed)}s grace={self._retry_grace_seconds}s "
                        f"status={target_status} reason={target_reason}",
                        extra={"emoji_type": "warning"},
                    )
            else:
                commands_done = self._search_commands_finished(
                    qm=qm,
                    arr_type=arr_type,
                    instance_key=instance_key,
                    command_status_cache=cache,
                )
                if not commands_done:
                    qm["empty_queue_search_started_at"] = None
                    qm["grab_history_wait_started_at"] = None
                    qm["search_commands_finished_at"] = None
                    target_status = DisplayStatus.SEARCHING.value
                    target_reason = render_message("queue.searching", {})
                    target_progress = None
                    if _should_emit_wait_log(qm, "search_wait_last_log_at", now, period_seconds=60):
                        logger.info(
                            "Queue monitor waiting for Arr search command(s): "
                            f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                            f"command_ids={self._command_ids_from_qm(qm)} status={target_status}",
                            extra={"emoji_type": "info"},
                        )
                else:
                    if self._command_ids_from_qm(qm) and not qm.get("search_commands_finished_at"):
                        qm["search_commands_finished_at"] = _to_iso(now)
                    if qm.get("arr_command_poll_failures"):
                        qm["arr_command_poll_failures"] = {}
                    if self._history_has_grab(
                        qm=qm,
                        arr_type=arr_type,
                        instance_key=instance_key,
                        movie=movie,
                        episode=episode,
                        series=series,
                    ):
                        # Grab recorded but queue row not visible yet. Cap with the same
                        # post-search grace so SEARCHING cannot hang if the queue never appears.
                        qm["seen_grab_history"] = True
                        qm["empty_queue_search_started_at"] = None
                        grab_wait_start = _from_iso(qm.get("grab_history_wait_started_at"))
                        if not grab_wait_start:
                            grab_wait_start = now
                            qm["grab_history_wait_started_at"] = _to_iso(grab_wait_start)
                        elapsed_grab_wait = (
                            (now - grab_wait_start).total_seconds() if grab_wait_start else 0.0
                        )
                        if elapsed_grab_wait >= float(self._search_timeout_seconds):
                            target_status = DisplayStatus.NOT_FOUND.value
                            target_reason = render_message("queue.not_found", {})
                            target_progress = None
                            qm["grab_history_wait_started_at"] = None
                            qm["search_wait_last_log_at"] = None
                            logger.info(
                                "Queue monitor post-search grace reached with grab history but no queue: "
                                f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                                f"elapsed={int(elapsed_grab_wait)}s timeout={self._search_timeout_seconds}s "
                                f"status={target_status} reason={target_reason}",
                                extra={"emoji_type": "warning"},
                            )
                        else:
                            target_status = DisplayStatus.SEARCHING.value
                            target_reason = render_message("queue.searching", {})
                            target_progress = None
                            if _should_emit_wait_log(qm, "search_wait_last_log_at", now, period_seconds=60):
                                remaining = max(
                                    0, int(float(self._search_timeout_seconds) - elapsed_grab_wait)
                                )
                                logger.info(
                                    "Queue monitor waiting for queue after grab history: "
                                    f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                                    f"elapsed={int(elapsed_grab_wait)}s remaining={remaining}s "
                                    f"status={target_status}",
                                    extra={"emoji_type": "info"},
                                )
                    else:
                        qm["grab_history_wait_started_at"] = None
                        search_start = _from_iso(qm.get("empty_queue_search_started_at"))
                        if not search_start:
                            search_start = now
                            qm["empty_queue_search_started_at"] = _to_iso(search_start)
                        elapsed_search = (now - search_start).total_seconds() if search_start else 0.0
                        if elapsed_search >= float(self._search_timeout_seconds):
                            target_status = DisplayStatus.NOT_FOUND.value
                            target_reason = render_message("queue.not_found", {})
                            qm["empty_queue_search_started_at"] = None
                            qm["search_wait_last_log_at"] = None
                            logger.info(
                                "Queue monitor post-search grace reached with empty queue/history: "
                                f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                                f"elapsed={int(elapsed_search)}s timeout={self._search_timeout_seconds}s "
                                f"status={target_status} reason={target_reason}",
                                extra={"emoji_type": "warning"},
                            )
                        else:
                            target_status = DisplayStatus.SEARCHING.value
                            target_reason = render_message("queue.searching", {})
                            target_progress = None
                            if _should_emit_wait_log(qm, "search_wait_last_log_at", now, period_seconds=60):
                                remaining = max(
                                    0, int(float(self._search_timeout_seconds) - elapsed_search)
                                )
                                logger.info(
                                    "Queue monitor post-search grace with no queue/history yet: "
                                    f"placeholder_id={int(getattr(placeholder, 'id', 0) or 0)} "
                                    f"elapsed={int(elapsed_search)}s remaining={remaining}s "
                                    f"status={target_status}",
                                    extra={"emoji_type": "info"},
                                )

        extra["queue_monitor"] = qm
        placeholder.extra = extra
        flag_modified(placeholder, "extra")

        status_changed = target_status != current_status
        reason_changed = target_reason != str(getattr(placeholder, "display_reason", "") or "")
        progress_changed = target_progress != current_progress

        if not (status_changed or reason_changed or progress_changed):
            return None

        return StatusIntent(
            placeholder_id=int(placeholder.id),
            new_status=target_status,
            reason=target_reason,
            source=StatusSource.QUEUE_MONITOR,
            progress=target_progress,
            trigger_nfo_refresh=True,
            metadata={"queue_monitor": True},
        )

    @staticmethod
    def _extract_progress(queue_item: dict[str, Any]) -> int:
        try:
            size_left = float(queue_item.get("sizeleft", queue_item.get("sizeLeft", 0)) or 0)
            size_total = float(queue_item.get("size", queue_item.get("totalSize", 0)) or 0)
            if size_total <= 0:
                return 0
            percent = int(max(0.0, min(100.0, 100.0 - ((size_left / size_total) * 100.0))))
            return percent
        except Exception:
            return 0


_producer_lock = threading.Lock()
_producer: QueueMonitorProducer | None = None


def start_queue_monitor_producer() -> None:
    if not bool(getattr(settings, "ENABLE_QUEUE_MONITOR", True)):
        logger.info("Queue monitor producer disabled by ENABLE_QUEUE_MONITOR=false", extra={"emoji_type": "info"})
        return

    global _producer
    with _producer_lock:
        if _producer is None:
            _producer = QueueMonitorProducer()
        _producer.start()


def stop_queue_monitor_producer() -> None:
    global _producer
    with _producer_lock:
        if _producer is not None:
            _producer.stop()