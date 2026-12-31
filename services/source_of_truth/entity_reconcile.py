"""Single-title entity reconcile: *arr metadata Refresh (UI-equivalent), forced sync, scoped downstream."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_

from core.config import settings
from core.logger import logger, start_verbose_stall_heartbeat
from services.media_servers.player_metadata_refresh import push_placeholder_batch_player_metadata
from services.media_servers.refresh import refresh_all_paths, refresh_players_after_local_art_rewrite
from services.placeholder_poster_art import (
    ensure_episode_still_art,
    ensure_movie_art,
    ensure_series_art,
)
from services.postgres.db import get_session, release_handler_session, session_scope
from services.postgres.models import Episode, Job, Movie, Placeholder, Season, Series
from services.source_of_truth.arr_commands import (
    ArrCommandError,
    trigger_refresh_movie,
    trigger_refresh_series,
    wait_arr_commands,
)
from services.source_of_truth.determiner import run_determination_for_entities_with_siblings
from services.source_of_truth.job_priority import PRIORITY_INTERACTIVE
from services.source_of_truth.materializer import run_materialization_for_entities
from services.source_of_truth.startup import _refresh_placeholder_presence_for_entities
from services.source_of_truth.status_reconciler import _refresh_episode_nfo, _refresh_movie_nfo
from services.source_of_truth.sync_runner import sync_radarr_movies_by_ids, sync_sonarr_series_by_ids

ENTITY_RECONCILE_JOB_TYPE = "entity_reconcile"


def _ensure_placeholder_art_with_recipes(placeholder_id: int, art_fn, *args, **kwargs):
    from services.placeholder_overlay_recipe import (
        bind_recipe_context_for_placeholder,
        reset_active_overlay_recipe_id,
    )

    token = bind_recipe_context_for_placeholder(int(placeholder_id))
    try:
        return art_fn(*args, **kwargs)
    finally:
        if token is not None:
            reset_active_overlay_recipe_id(token)
ACTIVE_JOB_STATUSES = frozenset({"PENDING", "CLAIMED", "WORKING"})

STEP_QUEUED = "queued"
STEP_DONE = "done"


@dataclass(frozen=True)
class _ReconcileTargets:
    entity_type: str
    entity_id: int
    display_title: str
    arr_kind: str  # "radarr" | "sonarr"
    arr_id: int
    base_url: str
    api_key: str
    instance_key: str
    movie_row_ids: list[int]
    episode_row_ids: list[int]
    arr_label: str


def _entity_kind_label(entity_type: str) -> str:
    return {"movie": "Movie", "series": "Series", "episode": "Episode"}.get(
        str(entity_type or "").strip().lower(),
        "Title",
    )


def _resolve_display_title(session, entity_type: str, entity_id: int) -> str:
    """Human-readable title for logs and job payload."""
    kind = str(entity_type).strip().lower()
    eid = int(entity_id)

    if kind == "movie":
        movie = session.query(Movie).filter(Movie.id == eid).first()
        if movie:
            title = str(getattr(movie, "title", "") or "").strip()
            if title:
                return title
        return f"Movie #{eid}"

    if kind == "series":
        series = session.query(Series).filter(Series.id == eid).first()
        if series:
            title = str(getattr(series, "title", "") or "").strip()
            if title:
                return title
        return f"Series #{eid}"

    if kind == "episode":
        row = (
            session.query(Episode, Season, Series)
            .join(Season, Episode.season_id == Season.id)
            .join(Series, Season.series_id == Series.id)
            .filter(Episode.id == eid)
            .first()
        )
        if row:
            episode, season, series = row
            sn = int(getattr(season, "season_number", 0) or 0)
            en = int(getattr(episode, "episode_number", 0) or 0)
            st = str(getattr(series, "title", "") or "").strip() or "Series"
            et = str(getattr(episode, "title", "") or "").strip()
            base = f"{st} S{sn:02d}E{en:02d}"
            if et:
                return f'{base}: "{et}"'
            return base
        return f"Episode #{eid}"

    return f"{kind} #{eid}"


def _reconcile_log_prefix(*, entity_type: str, display_title: str) -> str:
    kind = _entity_kind_label(entity_type)
    title = str(display_title or "").strip() or kind
    return f"Library reconcile · {kind} · {title}"


def _log_reconcile_info(entity_type: str, display_title: str, detail: str, *, job_id: int | None = None) -> None:
    prefix = _reconcile_log_prefix(entity_type=entity_type, display_title=display_title)
    suffix = f" · job {int(job_id)}" if job_id is not None else ""
    logger.info(f"{prefix} · {detail}{suffix}", extra={"emoji_type": "info"})


def _log_reconcile_success(entity_type: str, display_title: str, detail: str, *, job_id: int | None = None) -> None:
    prefix = _reconcile_log_prefix(entity_type=entity_type, display_title=display_title)
    suffix = f" · job {int(job_id)}" if job_id is not None else ""
    logger.info(f"{prefix} · {detail}{suffix}", extra={"emoji_type": "success"})


def _log_reconcile_warning(entity_type: str, display_title: str, detail: str, *, job_id: int | None = None) -> None:
    prefix = _reconcile_log_prefix(entity_type=entity_type, display_title=display_title)
    suffix = f" · job {int(job_id)}" if job_id is not None else ""
    logger.warning(f"{prefix} · {detail}{suffix}", extra={"emoji_type": "warning"})


_STEP_LOG_DETAIL: dict[str, str] = {
    "arr_refresh": "Asking {arr} to refresh metadata",
    "arr_wait_refresh": "Waiting for {arr} metadata refresh to finish",
    "sync_catalog": "Syncing catalog from {arr}",
    "filesystem": "Checking placeholder files on disk",
    "determination": "Updating placeholder status",
    "materialization": "Creating or updating placeholder files",
    "calendar": "Updating Coming Soon countdown from release dates",
    "sidecars": "Writing NFO sidecars and poster art",
    "player": "Refreshing Plex, Jellyfin, and Emby for this title",
    STEP_DONE: "Finished",
}


def _step_log_detail(step: str, *, arr_label: str) -> str:
    template = _STEP_LOG_DETAIL.get(step, step.replace("_", " ").capitalize())
    return template.format(arr=arr_label)


def _payload_dict(job: Job) -> dict[str, Any]:
    raw = getattr(job, "payload", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _step_label_for(step: str, *, arr_label: str = "Radarr") -> str:
    labels = {
        STEP_QUEUED: "Queued…",
        "arr_refresh": f"Asking {arr_label} for updates…",
        "arr_wait_refresh": "Waiting for metadata refresh…",
        "sync_catalog": "Syncing catalog…",
        "waiting_pipeline": "Waiting for library sync to finish…",
        "filesystem": "Checking placeholder files…",
        "determination": "Updating status…",
        "materialization": "Applying placeholders…",
        "calendar": "Updating Coming Soon countdown…",
        "sidecars": "Writing artwork & metadata…",
        "player": "Updating Plex/Jellyfin/Emby…",
        STEP_DONE: "Done",
    }
    return labels.get(step, step.replace("_", " ").capitalize())


# Durable sidebar phase bars (queued/done are stage only, not bars).
RECONCILE_LIVE_PHASES: tuple[tuple[str, str], ...] = (
    ("arr_refresh", "Arr refresh"),
    ("arr_wait_refresh", "Wait for Arr"),
    ("sync_catalog", "Catalog sync"),
    ("filesystem", "Filesystem"),
    ("determination", "Status"),
    ("materialization", "Placeholders"),
    ("calendar", "Coming Soon"),
    ("sidecars", "Artwork & metadata"),
    ("player", "Players"),
)


def _seed_reconcile_live(*, display_title: str, arr_label: str = "Radarr") -> dict[str, Any]:
    phases = [
        {"key": key, "label": label, "done": 0, "total": 1, "status": "pending"}
        for key, label in RECONCILE_LIVE_PHASES
    ]
    return {
        "kind": "entity_reconcile",
        "label": str(display_title or "Title refresh").strip() or "Title refresh",
        "stage": STEP_QUEUED,
        "stage_label": _step_label_for(STEP_QUEUED, arr_label=arr_label),
        "overall_pct": 0,
        "units_done": 0,
        "units_total": len(phases),
        "unit_label": "phases",
        "phases": phases,
        "active_units": [],
    }


def _live_overall_from_phases(phases: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Return (overall_pct, units_done, units_total) from phase bars."""
    total_phases = len(phases) or 1
    done_phases = 0
    weighted_done = 0.0
    for phase in phases:
        status = str(phase.get("status") or "").lower()
        p_done = float(phase.get("done") or 0)
        p_total = float(phase.get("total") or 0)
        if status == "done" or status == "skipped":
            done_phases += 1
            weighted_done += 1.0
        elif status == "working" and p_total > 0:
            weighted_done += max(0.0, min(1.0, p_done / p_total))
        elif status == "working":
            weighted_done += 0.0
    pct = int(round((weighted_done / float(total_phases)) * 100.0))
    return max(0, min(100, pct)), done_phases, total_phases


def _apply_live_step(
    live: dict[str, Any],
    step: str,
    *,
    arr_label: str = "Radarr",
    phase_done: int | None = None,
    phase_total: int | None = None,
) -> dict[str, Any]:
    """Advance phase bars for ``step`` (or mark all done)."""
    out = dict(live) if isinstance(live, dict) else {}
    phases_in = out.get("phases") if isinstance(out.get("phases"), list) else []
    by_key = {
        str(p.get("key") or "").strip(): dict(p)
        for p in phases_in
        if isinstance(p, dict) and str(p.get("key") or "").strip()
    }
    order = [key for key, _label in RECONCILE_LIVE_PHASES]
    for key, label in RECONCILE_LIVE_PHASES:
        if key not in by_key:
            by_key[key] = {"key": key, "label": label, "done": 0, "total": 1, "status": "pending"}

    if step == STEP_DONE:
        for key in order:
            row = by_key[key]
            total = max(1, int(row.get("total") or 1))
            row["status"] = "done"
            row["done"] = total
            row["total"] = total
        stage = STEP_DONE
        stage_label = _step_label_for(STEP_DONE, arr_label=arr_label)
    elif step == STEP_QUEUED:
        stage = STEP_QUEUED
        stage_label = _step_label_for(STEP_QUEUED, arr_label=arr_label)
    else:
        try:
            active_idx = order.index(step)
        except ValueError:
            active_idx = -1
        for i, key in enumerate(order):
            row = by_key[key]
            if key == step:
                total = int(phase_total) if phase_total is not None else max(1, int(row.get("total") or 1))
                done = int(phase_done) if phase_done is not None else int(row.get("done") or 0)
                row["total"] = max(1, total)
                row["done"] = max(0, min(row["total"], done))
                if row["done"] >= row["total"]:
                    row["status"] = "done"
                else:
                    row["status"] = "working"
                continue
            if active_idx >= 0 and i > active_idx:
                if str(row.get("status") or "").lower() == "working":
                    row["status"] = "pending"
                    row["done"] = 0
        stage = step
        stage_label = _step_label_for(step, arr_label=arr_label)

    phases = [by_key[key] for key in order if key in by_key]
    pct, units_done, units_total = _live_overall_from_phases(phases)
    out["stage"] = stage
    out["stage_label"] = stage_label
    out["overall_pct"] = pct
    out["units_done"] = units_done
    out["units_total"] = units_total
    out["unit_label"] = "phases"
    out["phases"] = phases
    out["kind"] = "entity_reconcile"
    if not out.get("label"):
        out["label"] = "Title refresh"
    return out


def _set_job_step(
    session,
    job: Job,
    step: str,
    *,
    arr_label: str = "Radarr",
    phase_done: int | None = None,
    phase_total: int | None = None,
) -> None:
    payload = _payload_dict(job)
    payload["step"] = step
    payload["step_label"] = _step_label_for(step, arr_label=arr_label)
    live = payload.get("live") if isinstance(payload.get("live"), dict) else None
    if live is None:
        live = _seed_reconcile_live(
            display_title=str(payload.get("display_title") or "Title refresh"),
            arr_label=arr_label,
        )
    payload["live"] = _apply_live_step(
        live,
        step,
        arr_label=arr_label,
        phase_done=phase_done,
        phase_total=phase_total,
    )
    job.payload = payload
    session.add(job)
    session.commit()


def _reconcile_group_id(entity_type: str, entity_id: int) -> str:
    return f"entity_reconcile:{str(entity_type).strip().lower()}:{int(entity_id)}"


def _find_active_reconcile_job(session, entity_type: str, entity_id: int) -> Job | None:
    rows = _iter_active_reconcile_jobs(session, entity_type, entity_id, limit=5)
    return rows[0] if rows else None


def _iter_active_reconcile_jobs(
    session,
    entity_type: str,
    entity_id: int,
    *,
    limit: int = 100,
) -> list[Job]:
    gid = _reconcile_group_id(entity_type, entity_id)
    rows = (
        session.query(Job)
        .filter(
            Job.job_type == ENTITY_RECONCILE_JOB_TYPE,
            Job.status.in_(tuple(ACTIVE_JOB_STATUSES)),
            Job.group_id == gid,
        )
        .order_by(Job.id.desc())
        .limit(max(1, int(limit)))
        .all()
    )
    if rows:
        return list(rows)
    # Legacy rows without group_id: narrow payload scan (bounded).
    want_type = str(entity_type).strip().lower()
    want_id = int(entity_id)
    legacy = (
        session.query(Job)
        .filter(
            Job.job_type == ENTITY_RECONCILE_JOB_TYPE,
            Job.status.in_(tuple(ACTIVE_JOB_STATUSES)),
            or_(Job.group_id.is_(None), Job.group_id == ""),
        )
        .order_by(Job.id.desc())
        .limit(max(1, min(int(limit), 25)))
        .all()
    )
    matched: list[Job] = []
    for row in legacy:
        payload = _payload_dict(row)
        if str(payload.get("entity_type") or "").strip().lower() != want_type:
            continue
        try:
            if int(payload.get("entity_id")) != want_id:
                continue
        except (TypeError, ValueError):
            continue
        matched.append(row)
    return matched


def cancel_active_reconcile_for_entity(
    *,
    entity_type: str,
    entity_id: int,
    reason: str = "superseded_by_never_policy",
) -> dict[str, Any]:
    """Fail active Title Refresh jobs for this title and revoke in-flight claims.

    Used when the user sets Never so a long series reconcile cannot keep
    rematerializing after placeholders should stay gone.
    """
    from datetime import datetime, timezone

    kind = str(entity_type).strip().lower()
    eid = int(entity_id)
    reason_text = str(reason or "superseded_by_never_policy").strip() or "superseded_by_never_policy"
    now = datetime.now(timezone.utc)
    cancelled_ids: list[int] = []
    session = get_session()
    try:
        rows = _iter_active_reconcile_jobs(session, kind, eid, limit=100)
        # Series Never should also stop episode-scoped refreshes under that series.
        if kind == "series":
            ep_ids = set(_episode_row_ids_for_series(session, eid))
            if ep_ids:
                extra = (
                    session.query(Job)
                    .filter(
                        Job.job_type == ENTITY_RECONCILE_JOB_TYPE,
                        Job.status.in_(tuple(ACTIVE_JOB_STATUSES)),
                    )
                    .order_by(Job.id.desc())
                    .limit(200)
                    .all()
                )
                for row in extra:
                    payload = _payload_dict(row)
                    if str(payload.get("entity_type") or "").strip().lower() != "episode":
                        continue
                    try:
                        if int(payload.get("entity_id")) not in ep_ids:
                            continue
                    except (TypeError, ValueError):
                        continue
                    if row not in rows:
                        rows.append(row)

        seen_ids = {int(r.id) for r in rows}
        # Include PENDING follow-ups for the same title (and episode children of a series).
        pending = (
            session.query(Job)
            .filter(
                Job.job_type == ENTITY_RECONCILE_JOB_TYPE,
                Job.status == "PENDING",
            )
            .order_by(Job.id.desc())
            .limit(200)
            .all()
        )
        ep_ids_for_pending: set[int] = set()
        if kind == "series":
            ep_ids_for_pending = set(_episode_row_ids_for_series(session, eid))
        for row in pending:
            if int(row.id) in seen_ids:
                continue
            payload = _payload_dict(row)
            ptype = str(payload.get("entity_type") or "").strip().lower()
            try:
                pid = int(payload.get("entity_id"))
            except (TypeError, ValueError):
                continue
            if ptype == kind and pid == eid:
                rows.append(row)
                seen_ids.add(int(row.id))
            elif kind == "series" and ptype == "episode" and pid in ep_ids_for_pending:
                rows.append(row)
                seen_ids.add(int(row.id))

        for row in rows:
            status = str(row.status or "").upper()
            if status in ("CLAIMED", "WORKING"):
                try:
                    from services.worker import mark_claim_revoked

                    mark_claim_revoked(int(row.id))
                except Exception:
                    pass
            row.status = "FAILED"
            row.error_message = reason_text
            row.claim_token = None
            row.updated_at = now
            session.add(row)
            cancelled_ids.append(int(row.id))

        if cancelled_ids:
            session.commit()
            logger.info(
                f"Cancelled {len(cancelled_ids)} entity_reconcile job(s) for "
                f"{kind}#{eid}: {cancelled_ids} ({reason_text})",
                extra={"emoji_type": "info"},
            )
        else:
            session.rollback()
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        logger.warning(
            f"Failed cancelling entity_reconcile for {kind}#{eid}: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "cancelled_job_ids": [], "error": str(exc)}
    finally:
        session.close()
    return {"ok": True, "cancelled_job_ids": cancelled_ids}


def _ensure_reconcile_claim_active(job: Job) -> None:
    """Raise when Never (or the stale-CLAIMED reaper) revoked this in-flight job."""
    try:
        from services.worker import is_claim_revoked

        if is_claim_revoked(int(job.id)):
            raise ValueError(f"entity_reconcile_cancelled job_id={int(job.id)}")
    except ValueError:
        raise
    except Exception:
        pass


def _find_pending_reconcile_job(session, entity_type: str, entity_id: int) -> Job | None:
    rows = (
        session.query(Job)
        .filter(
            Job.job_type == ENTITY_RECONCILE_JOB_TYPE,
            Job.status == "PENDING",
        )
        .order_by(Job.id.desc())
        .limit(50)
        .all()
    )
    want_type = str(entity_type).strip().lower()
    want_id = int(entity_id)
    for row in rows:
        payload = _payload_dict(row)
        if str(payload.get("entity_type") or "").strip().lower() != want_type:
            continue
        try:
            if int(payload.get("entity_id")) != want_id:
                continue
        except (TypeError, ValueError):
            continue
        return row
    return None


def _enqueue_followup_reconcile_if_needed(
    session,
    *,
    entity_type: str,
    entity_id: int,
    display_title: str,
    source: str,
) -> int | None:
    """Queue a follow-up reconcile when policy changes during an in-flight job."""
    if _find_pending_reconcile_job(session, entity_type, entity_id) is not None:
        return None
    kind = str(entity_type).strip().lower()
    eid = int(entity_id)
    body: dict[str, Any] = {
        "entity_type": kind,
        "entity_id": eid,
        "source": f"followup:{source}",
        "display_title": display_title,
        "step": STEP_QUEUED,
        "step_label": _step_label_for(STEP_QUEUED),
        "live": _seed_reconcile_live(display_title=display_title),
    }
    job = Job(
        job_type=ENTITY_RECONCILE_JOB_TYPE,
        payload=body,
        status="PENDING",
        max_attempts=3,
        priority=PRIORITY_INTERACTIVE,
        group_id=f"entity_reconcile:{body['entity_type']}:{body['entity_id']}",
    )
    session.add(job)
    session.commit()
    _log_reconcile_info(
        kind,
        display_title,
        "Queued follow-up reconcile after in-flight job",
        job_id=int(job.id),
    )
    return int(job.id)


def _episode_row_ids_for_series(session, series_id: int) -> list[int]:
    rows = (
        session.query(Episode.id)
        .join(Season, Episode.season_id == Season.id)
        .filter(Season.series_id == int(series_id), Episode.is_deleted == False)  # noqa: E712
        .all()
    )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def _resolve_targets(session, entity_type: str, entity_id: int) -> _ReconcileTargets:
    kind = str(entity_type).strip().lower()
    eid = int(entity_id)

    if kind == "movie":
        movie = session.query(Movie).filter(Movie.id == eid, Movie.is_deleted == False).first()  # noqa: E712
        if not movie:
            raise ValueError("movie_not_found")
        radarr_id = getattr(movie, "radarrid", None)
        if radarr_id is None:
            raise ValueError("movie_missing_radarr_id")
        instance_key = str(getattr(movie, "instance_key", "") or "").strip()
        resolved = settings.resolve_arr_instance("radarr", instance_key=instance_key) or {}
        base_url = str(resolved.get("base_url") or resolved.get("url") or "").strip()
        api_key = str(resolved.get("api_key") or "").strip()
        if not base_url or not api_key:
            raise ValueError("radarr_not_configured")
        display_title = str(getattr(movie, "title", "") or "").strip() or f"Movie #{eid}"
        return _ReconcileTargets(
            entity_type=kind,
            entity_id=eid,
            display_title=display_title,
            arr_kind="radarr",
            arr_id=int(radarr_id),
            base_url=base_url,
            api_key=api_key,
            instance_key=instance_key,
            movie_row_ids=[int(movie.id)],
            episode_row_ids=[],
            arr_label="Radarr",
        )

    if kind == "series":
        series = session.query(Series).filter(Series.id == eid, Series.is_deleted == False).first()  # noqa: E712
        if not series:
            raise ValueError("series_not_found")
        sonarr_id = getattr(series, "sonarrid", None)
        if sonarr_id is None:
            raise ValueError("series_missing_sonarr_id")
        instance_key = str(getattr(series, "instance_key", "") or "").strip()
        resolved = settings.resolve_arr_instance("sonarr", instance_key=instance_key) or {}
        base_url = str(resolved.get("base_url") or resolved.get("url") or "").strip()
        api_key = str(resolved.get("api_key") or "").strip()
        if not base_url or not api_key:
            raise ValueError("sonarr_not_configured")
        display_title = str(getattr(series, "title", "") or "").strip() or f"Series #{eid}"
        return _ReconcileTargets(
            entity_type=kind,
            entity_id=eid,
            display_title=display_title,
            arr_kind="sonarr",
            arr_id=int(sonarr_id),
            base_url=base_url,
            api_key=api_key,
            instance_key=instance_key,
            movie_row_ids=[],
            episode_row_ids=_episode_row_ids_for_series(session, eid),
            arr_label="Sonarr",
        )

    if kind == "episode":
        episode = session.query(Episode).filter(Episode.id == eid, Episode.is_deleted == False).first()  # noqa: E712
        if not episode:
            raise ValueError("episode_not_found")
        season = session.query(Season).get(episode.season_id) if episode.season_id else None
        series = session.query(Series).get(season.series_id) if season and season.series_id else None
        if not season or not series:
            raise ValueError("episode_series_not_found")
        sonarr_id = getattr(series, "sonarrid", None)
        if sonarr_id is None:
            raise ValueError("series_missing_sonarr_id")
        instance_key = str(getattr(series, "instance_key", "") or "").strip()
        resolved = settings.resolve_arr_instance("sonarr", instance_key=instance_key) or {}
        base_url = str(resolved.get("base_url") or resolved.get("url") or "").strip()
        api_key = str(resolved.get("api_key") or "").strip()
        if not base_url or not api_key:
            raise ValueError("sonarr_not_configured")
        display_title = _resolve_display_title(session, kind, eid)
        return _ReconcileTargets(
            entity_type=kind,
            entity_id=eid,
            display_title=display_title,
            arr_kind="sonarr",
            arr_id=int(sonarr_id),
            base_url=base_url,
            api_key=api_key,
            instance_key=instance_key,
            movie_row_ids=[],
            episode_row_ids=[int(episode.id)],
            arr_label="Sonarr",
        )

    raise ValueError(f"unsupported_entity_type:{kind}")


def _placeholders_for_scope(session, *, movie_row_ids: list[int], episode_row_ids: list[int]) -> list[Placeholder]:
    mids = [int(x) for x in movie_row_ids if x is not None]
    eids = [int(x) for x in episode_row_ids if x is not None]
    if not mids and not eids:
        return []
    q = session.query(Placeholder)
    if mids and eids:
        q = q.filter(or_(Placeholder.movie_id.in_(mids), Placeholder.episode_id.in_(eids)))
    elif mids:
        q = q.filter(Placeholder.movie_id.in_(mids))
    else:
        q = q.filter(Placeholder.episode_id.in_(eids))
    return q.all()


def _refresh_calendar_status_for_placeholders(session, placeholders: list[Placeholder]) -> int:
    """Recompute Coming Soon / countdown for on-disk placeholders after Arr dates sync.

    Single-item library refresh updates release/air dates from Arr, then callers need
    this pass so media-player countdown text matches without waiting for Calendar sync.
    """
    from services.source_of_truth.calendar_phase import refresh_placeholder_calendar_status

    # Arr catalog sync commits in its own session; drop cached Movie/Episode rows so
    # calendar decisions see the newly written release/air dates.
    try:
        session.expire_all()
    except Exception:
        pass

    updated = 0
    for placeholder in placeholders:
        if not bool(getattr(placeholder, "has_placeholder", False)):
            continue
        try:
            if refresh_placeholder_calendar_status(session, placeholder):
                updated += 1
        except Exception as exc:
            logger.warning(
                f"Calendar status refresh failed placeholder_id={getattr(placeholder, 'id', None)}: {exc}",
                extra={"emoji_type": "warning"},
            )
    if updated:
        session.commit()
    return updated


@dataclass
class _SidecarPassResult:
    refresh_paths: set[str]
    rewritten_movies: list[Any]
    rewritten_series: list[Any]


def _run_sidecars_and_collect_paths(
    session,
    placeholders: list[Placeholder],
    *,
    entity_type: str,
    display_title: str,
    job_id: int | None = None,
    on_progress: Any | None = None,
) -> _SidecarPassResult:
    """Write NFO/art then push player metadata.

    Loads related rows on ``session``, then releases it before FS/image I/O and
    player HTTP (same contract as art/nfo refresh handlers).
    """
    from types import SimpleNamespace

    from services.source_of_truth.status_reconciler import _refresh_episode_nfo_with_entities

    work: list[dict[str, Any]] = []
    for placeholder in placeholders:
        movie = session.query(Movie).get(placeholder.movie_id) if placeholder.movie_id else None
        episode = session.query(Episode).get(placeholder.episode_id) if placeholder.episode_id else None
        season = None
        series = None
        if episode is not None:
            season = session.query(Season).get(episode.season_id) if episode.season_id else None
            series = session.query(Series).get(season.series_id) if season and season.series_id else None
        effective = bool(getattr(placeholder, "has_placeholder", False))
        if movie and bool(getattr(movie, "has_placeholder", False)):
            effective = True
        if episode and bool(getattr(episode, "has_placeholder", False)):
            effective = True
        work.append(
            {
                "placeholder": placeholder,
                "movie": movie,
                "episode": episode,
                "season": season,
                "series": series,
                "effective": effective,
            }
        )

    try:
        session.expunge_all()
    except Exception:
        pass
    release_handler_session(session)

    refresh_paths: set[str] = set()
    rewritten_movies: list[Any] = []
    rewritten_series: list[Any] = []
    pending_api_delivery: list[dict[str, Any]] = []
    processed_movies: set[int] = set()
    processed_series: set[int] = set()
    player_push_ids: list[int] = []
    total = len(work)
    processed = 0

    progress_every = max(5, total // 20) if total > 0 else 5

    def _tick_sidecar_progress() -> None:
        nonlocal processed
        processed += 1
        if callable(on_progress) and (
            processed == 1 or processed == total or processed % progress_every == 0
        ):
            try:
                on_progress(processed, total)
            except Exception:
                pass

    for item in work:
        placeholder = item["placeholder"]
        movie = item["movie"]
        episode = item["episode"]
        if not item["effective"]:
            _tick_sidecar_progress()
            continue

        if movie:
            _refresh_movie_nfo(placeholder, movie)
            mid = int(movie.id)
            path = str(getattr(placeholder, "path", "") or getattr(movie, "placeholder_filepath", "") or "").strip()
            if path and mid not in processed_movies:
                processed_movies.add(mid)
                folder = os.path.dirname(os.path.abspath(path))
                from services.placeholder_poster_art import _movie_or_episode_banner_state
                from services.placeholder_art_delivery import sidecar_refresh_needed

                _t, cs, _l = _movie_or_episode_banner_state(None, movie=movie)
                if not cs:
                    from services.placeholder_art_delivery import strip_composited_sidecar_for_released

                    strip_composited_sidecar_for_released(folder, media_kind="movie")
                result = _ensure_placeholder_art_with_recipes(int(placeholder.id), ensure_movie_art, movie, path)
                pending_api_delivery.append(
                    {
                        "kind": "movie",
                        "movie": movie,
                        "folder": folder,
                        "placeholder": placeholder,
                        "placeholder_id": int(placeholder.id),
                    }
                )
                if result.wrote_any:
                    refresh_paths.add(folder)
                    if sidecar_refresh_needed(bool(cs)):
                        rewritten_movies.append(movie)
            if getattr(placeholder, "has_placeholder", False) or getattr(movie, "has_placeholder", False):
                if getattr(placeholder, "id", None) is not None:
                    player_push_ids.append(int(placeholder.id))
            _tick_sidecar_progress()
            continue

        if not episode:
            _tick_sidecar_progress()
            continue
        season = item["season"]
        series = item["series"]
        if not season or not series:
            _tick_sidecar_progress()
            continue

        _refresh_episode_nfo_with_entities(placeholder, episode, season, series)
        path = str(
            getattr(placeholder, "path", "") or getattr(episode, "placeholder_filepath", "") or ""
        ).strip()
        if not path:
            _tick_sidecar_progress()
            continue

        sid = int(series.id)
        series_folder = getattr(series, "placeholder_folder", None) or os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(path)))
        )
        if sid not in processed_series:
            processed_series.add(sid)
            from services.placeholder_poster_art import _series_or_season_banner_state
            from services.placeholder_art_delivery import sidecar_refresh_needed

            _st, cs_tv, _sl = _series_or_season_banner_state(None, series=series, season=season)
            if series_folder and not cs_tv:
                from services.placeholder_art_delivery import strip_composited_sidecar_for_released

                strip_composited_sidecar_for_released(
                    os.path.abspath(str(series_folder)), media_kind="tv"
                )
            series_result = _ensure_placeholder_art_with_recipes(
                int(placeholder.id),
                ensure_series_art,
                series,
                series_folder=series_folder,
            )
            if series_folder:
                pending_api_delivery.append(
                    {
                        "kind": "series",
                        "series": series,
                        "series_folder": str(series_folder),
                        "placeholder": placeholder,
                        "placeholder_id": int(placeholder.id),
                        "season": season,
                    }
                )
            if series_result.wrote_any and series_folder:
                refresh_paths.add(os.path.abspath(series_folder))
                if sidecar_refresh_needed(bool(cs_tv)):
                    rewritten_series.append(series)
        _ensure_placeholder_art_with_recipes(
            int(placeholder.id),
            ensure_episode_still_art,
            episode,
            season,
            series,
            path,
        )
        refresh_paths.add(os.path.dirname(os.path.abspath(path)))

        if getattr(placeholder, "has_placeholder", False) or getattr(episode, "has_placeholder", False):
            if getattr(placeholder, "id", None) is not None:
                player_push_ids.append(int(placeholder.id))

        _tick_sidecar_progress()

    if player_push_ids:
        unique_ids = list(dict.fromkeys(player_push_ids))
        try:
            _log_reconcile_info(
                entity_type,
                display_title,
                f"Pushing status to media servers for {len(unique_ids)} placeholder(s)",
                job_id=job_id,
            )
            push_placeholder_batch_player_metadata(
                None,
                [SimpleNamespace(id=pid, has_placeholder=True) for pid in unique_ids],
            )
        except Exception as exc:
            _log_reconcile_warning(
                entity_type,
                display_title,
                f"Media server status update failed: {exc}",
                job_id=job_id,
            )

    if callable(on_progress) and total > 0:
        try:
            on_progress(total, total)
        except Exception:
            pass

    if pending_api_delivery:
        from services.postgres.db import get_session
        from services.placeholder_art_delivery import (
            post_compose_delivery_for_movie,
            post_compose_delivery_for_series,
        )
        from services.placeholder_overlay_recipe import resolve_overlay_recipe_id_for_placeholder

        deliver_session = get_session()
        try:
            seen_deliver: set[tuple[str, int]] = set()
            for item in pending_api_delivery:
                pid = int(item["placeholder_id"])
                kind = str(item["kind"])
                dedupe_key = (kind, pid)
                if dedupe_key in seen_deliver:
                    continue
                seen_deliver.add(dedupe_key)
                rid = resolve_overlay_recipe_id_for_placeholder(deliver_session, pid)
                ph = item.get("placeholder")
                if kind == "movie":
                    post_compose_delivery_for_movie(
                        deliver_session,
                        movie=item["movie"],
                        folder=str(item["folder"]),
                        recipe_id=rid,
                        placeholder=ph,
                    )
                elif kind == "series":
                    post_compose_delivery_for_series(
                        deliver_session,
                        series=item["series"],
                        series_folder=str(item["series_folder"]),
                        recipe_id=rid,
                        season=item.get("season"),
                        placeholder=ph,
                    )
            deliver_session.commit()
        except Exception as exc:
            try:
                deliver_session.rollback()
            except Exception:
                pass
            logger.debug(
                f"entity_reconcile placeholder API delivery batch failed: {exc}",
                extra={"emoji_type": "debug"},
            )
        finally:
            try:
                deliver_session.close()
            except Exception:
                pass

    return _SidecarPassResult(
        refresh_paths=refresh_paths,
        rewritten_movies=rewritten_movies,
        rewritten_series=rewritten_series,
    )


def enqueue_entity_reconcile(
    *,
    entity_type: str,
    entity_id: int,
    source: str,
) -> dict[str, Any]:
    """Enqueue (or reuse) a single-title entity reconcile job."""
    session = get_session()
    try:
        kind = str(entity_type).strip().lower()
        eid = int(entity_id)
        display_title = _resolve_display_title(session, kind, eid)
        existing = _find_active_reconcile_job(session, kind, eid)
        if existing is not None:
            payload = _payload_dict(existing)
            _log_reconcile_info(
                kind,
                str(payload.get("display_title") or display_title),
                "Already running — reusing in-flight job",
                job_id=int(existing.id),
            )
            followup_job_id = _enqueue_followup_reconcile_if_needed(
                session,
                entity_type=kind,
                entity_id=eid,
                display_title=display_title,
                source=str(source or "").strip(),
            )
            return {
                "ok": True,
                "job_id": int(existing.id),
                "reused": True,
                "followup_job_id": followup_job_id,
                "step": payload.get("step") or STEP_QUEUED,
                "step_label": payload.get("step_label") or _step_label_for(STEP_QUEUED),
                "display_title": str(payload.get("display_title") or display_title),
                "live": payload.get("live") if isinstance(payload.get("live"), dict) else None,
            }

        body: dict[str, Any] = {
            "entity_type": kind,
            "entity_id": eid,
            "source": str(source or "").strip(),
            "display_title": display_title,
            "step": STEP_QUEUED,
            "step_label": _step_label_for(STEP_QUEUED),
            "live": _seed_reconcile_live(display_title=display_title),
        }
        job = Job(
            job_type=ENTITY_RECONCILE_JOB_TYPE,
            payload=body,
            status="PENDING",
            max_attempts=3,
            priority=PRIORITY_INTERACTIVE,
            group_id=_reconcile_group_id(body["entity_type"], body["entity_id"]),
        )
        session.add(job)
        try:
            session.commit()
        except Exception as commit_exc:
            session.rollback()
            # Race: another worker inserted the same active group_id.
            existing = _find_active_reconcile_job(session, kind, eid)
            if existing is not None:
                payload = _payload_dict(existing)
                return {
                    "ok": True,
                    "job_id": int(existing.id),
                    "reused": True,
                    "followup_job_id": None,
                    "step": payload.get("step") or STEP_QUEUED,
                    "step_label": payload.get("step_label") or _step_label_for(STEP_QUEUED),
                    "display_title": str(payload.get("display_title") or display_title),
                    "live": payload.get("live") if isinstance(payload.get("live"), dict) else None,
                }
            raise commit_exc
        _log_reconcile_info(kind, display_title, "Queued from library", job_id=int(job.id))
        return {
            "ok": True,
            "job_id": int(job.id),
            "reused": False,
            "step": STEP_QUEUED,
            "step_label": body["step_label"],
            "display_title": display_title,
            "live": body["live"],
        }
    finally:
        session.close()


def reconcile_job_status_view(job: Job) -> dict[str, Any]:
    """API-facing status for a reconcile job."""
    payload = _payload_dict(job)
    raw_status = str(getattr(job, "status", "") or "").strip().upper()
    if raw_status == "DONE":
        status = "done"
    elif raw_status == "FAILED":
        status = "failed"
    else:
        status = "working"

    live = payload.get("live") if isinstance(payload.get("live"), dict) else None
    if live is None and status == "working":
        live = _seed_reconcile_live(
            display_title=str(payload.get("display_title") or "Title refresh"),
        )
        step = str(payload.get("step") or STEP_QUEUED)
        if step and step != STEP_QUEUED:
            live = _apply_live_step(live, step)

    return {
        "ok": status != "failed",
        "status": status,
        "step": payload.get("step"),
        "step_label": payload.get("step_label"),
        "display_title": payload.get("display_title"),
        "error_message": getattr(job, "error_message", None),
        "entity_type": payload.get("entity_type"),
        "entity_id": payload.get("entity_id"),
        "live": live,
    }


def process_entity_reconcile_job(session, job: Job) -> dict[str, Any]:
    payload = _payload_dict(job)
    entity_type = str(payload.get("entity_type") or "").strip().lower()
    try:
        entity_id = int(payload.get("entity_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("entity_reconcile_missing_entity_id") from exc

    targets = _resolve_targets(session, entity_type, entity_id)
    title = targets.display_title
    payload = _payload_dict(job)
    payload["display_title"] = title
    job.payload = payload
    session.add(job)
    session.commit()

    def _step(step: str) -> None:
        _ensure_reconcile_claim_active(job)
        _set_job_step(session, job, step, arr_label=targets.arr_label)
        _log_reconcile_info(entity_type, title, _step_log_detail(step, arr_label=targets.arr_label), job_id=int(job.id))

    stop_v = start_verbose_stall_heartbeat(
        f"Library reconcile · {_entity_kind_label(entity_type)} · {title} · job {job.id}",
    )
    refresh_paths: set[str] = set()
    placeholders: list[Placeholder] = []
    pipeline_held = False
    entity_lock_held = False
    try:
        # Never means placeholders stay gone; do not Arr-refresh / rematerialize the title.
        try:
            from services.source_of_truth.placeholder_policy import policy_from_entity

            if entity_type == "movie":
                ent = session.query(Movie).filter(Movie.id == int(entity_id)).first()
                if ent is not None and policy_from_entity(ent) == "never":
                    _log_reconcile_info(
                        entity_type,
                        title,
                        "Skipped: title is Never",
                        job_id=int(job.id),
                    )
                    return {"ok": True, "skipped": "never_policy"}
            elif entity_type == "series":
                ent = session.query(Series).filter(Series.id == int(entity_id)).first()
                if ent is not None and policy_from_entity(ent) == "never":
                    _log_reconcile_info(
                        entity_type,
                        title,
                        "Skipped: series is Never",
                        job_id=int(job.id),
                    )
                    return {"ok": True, "skipped": "never_policy"}
            elif entity_type == "episode":
                from services.source_of_truth.placeholder_policy import (
                    episode_effective_policy,
                    load_series_for_episode,
                )

                ep = session.query(Episode).filter(Episode.id == int(entity_id)).first()
                series = None
                if ep is not None:
                    _season, series = load_series_for_episode(session, ep)
                if ep is not None and episode_effective_policy(series=series, episode=ep)[0] == "never":
                    _log_reconcile_info(
                        entity_type,
                        title,
                        "Skipped: episode is Never",
                        job_id=int(job.id),
                    )
                    return {"ok": True, "skipped": "never_policy"}
        except Exception as never_exc:
            logger.debug(
                f"entity_reconcile never-policy precheck skipped: {never_exc}",
                extra={"emoji_type": "debug"},
            )

        from services.source_of_truth.sync_coordinator import (
            is_full_sync_active,
            release_pipeline,
            try_acquire_pipeline,
        )

        # Check library gates BEFORE Arr wait so we do not burn a worker for 300s
        # only to defer rematerialize. Resume skips Arr when arr_done is set.
        arr_done = bool(payload.get("arr_done"))
        if not arr_done:
            if is_full_sync_active():
                _set_job_step(session, job, "waiting_pipeline", arr_label=targets.arr_label)
                _log_reconcile_info(
                    entity_type,
                    title,
                    "Deferred: full sync active (before Arr refresh)",
                    job_id=int(job.id),
                )
                return {
                    "ok": True,
                    "defer": True,
                    "skipped": "full_sync_active",
                    "defer_seconds": 90,
                }
            if not try_acquire_pipeline():
                _set_job_step(session, job, "waiting_pipeline", arr_label=targets.arr_label)
                _log_reconcile_info(
                    entity_type,
                    title,
                    "Deferred: library sync pipeline busy (before Arr refresh)",
                    job_id=int(job.id),
                )
                return {
                    "ok": True,
                    "defer": True,
                    "skipped": "pipeline_busy",
                    "defer_seconds": 90,
                }
            # Probe only: release until rematerialize phase.
            release_pipeline()

        _log_reconcile_info(entity_type, title, "Started scan & refresh", job_id=int(job.id))
        if not arr_done:
            payload = _payload_dict(job)
            arr_cmd_id = payload.get("arr_command_id")
            try:
                arr_cmd_id = int(arr_cmd_id) if arr_cmd_id is not None else None
            except (TypeError, ValueError):
                arr_cmd_id = None

            job_id_int = int(job.id)
            arr_label = targets.arr_label
            arr_kind = targets.arr_kind
            arr_id = targets.arr_id
            base_url = targets.base_url
            api_key = targets.api_key
            instance_key = targets.instance_key

            if arr_cmd_id is None:
                _step("arr_refresh")
                # Persist step, then release before Arr HTTP.
                session.commit()
                release_handler_session(session)
                session = None
                try:
                    if arr_kind == "radarr":
                        arr_cmd_id = trigger_refresh_movie(
                            base_url=base_url, api_key=api_key, movie_id=arr_id
                        )
                    else:
                        arr_cmd_id = trigger_refresh_series(
                            base_url=base_url, api_key=api_key, series_id=arr_id
                        )
                except Exception:
                    session = get_session()
                    job = session.get(Job, job_id_int)
                    if job is None:
                        raise
                    raise
                session = get_session()
                job = session.get(Job, job_id_int)
                if job is None:
                    raise ValueError("entity_reconcile_job_missing_after_arr_trigger")
                payload = _payload_dict(job)
                payload["arr_command_id"] = int(arr_cmd_id)
                payload["display_title"] = title
                job.payload = payload
                session.add(job)
                session.commit()

            _step("arr_wait_refresh")
            session.commit()
            release_handler_session(session)
            session = None

            def _on_refresh_tick(_statuses: dict[int, str]) -> None:
                with session_scope(role="worker") as tick_session:
                    tick_job = tick_session.get(Job, job_id_int)
                    if tick_job is not None:
                        _set_job_step(
                            tick_session, tick_job, "arr_wait_refresh", arr_label=arr_label
                        )
                        tick_session.commit()

            # Short poll only: release the worker between Arr ticks via defer.
            try:
                wait_arr_commands(
                    base_url=base_url,
                    api_key=api_key,
                    command_ids=[int(arr_cmd_id)],
                    timeout_s=8.0,
                    poll_s=2.0,
                    on_tick=_on_refresh_tick,
                )
            except ArrCommandError as wait_exc:
                msg = str(wait_exc or "")
                if "Timed out" in msg:
                    _log_reconcile_info(
                        entity_type,
                        title,
                        "Deferred: waiting for Arr refresh command",
                        job_id=job_id_int,
                    )
                    return {
                        "ok": True,
                        "defer": True,
                        "skipped": "arr_command_pending",
                        "defer_seconds": 5,
                    }
                raise

            # Catalog sync opens its own sessions; keep handler closed during Arr GETs.
            if arr_kind == "radarr":
                sync_radarr_movies_by_ids(
                    [arr_id],
                    base_url=base_url,
                    api_key=api_key,
                    instance_key=instance_key,
                )
            else:
                sync_sonarr_series_by_ids(
                    [arr_id],
                    base_url=base_url,
                    api_key=api_key,
                    instance_key=instance_key,
                )

            session = get_session()
            job = session.get(Job, job_id_int)
            if job is None:
                raise ValueError("entity_reconcile_job_missing_after_arr_sync")
            _step("sync_catalog")
            if entity_type == "series" and arr_kind == "sonarr":
                targets = _ReconcileTargets(
                    entity_type=targets.entity_type,
                    entity_id=targets.entity_id,
                    display_title=targets.display_title,
                    arr_kind=targets.arr_kind,
                    arr_id=targets.arr_id,
                    base_url=targets.base_url,
                    api_key=targets.api_key,
                    instance_key=targets.instance_key,
                    movie_row_ids=[],
                    episode_row_ids=_episode_row_ids_for_series(session, entity_id),
                    arr_label=targets.arr_label,
                )

            # Persist Arr completion so a later pipeline defer resumes at rematerialize.
            payload = _payload_dict(job)
            payload["arr_done"] = True
            payload.pop("arr_command_id", None)
            job.payload = payload
            session.add(job)
            session.commit()

            # Tags may have changed during Arr refresh/sync; apply Never/Pinned before
            # determination so a concurrent lite sync cannot leave policy on Auto.
            try:
                from services.source_of_truth.tag_placeholder_policy import apply_arr_tag_placeholder_policies

                tag_movie_ids = list(targets.movie_row_ids or [])
                tag_series_ids: list[int] = []
                if targets.arr_kind == "sonarr":
                    if entity_type == "series":
                        tag_series_ids = [int(entity_id)]
                    elif entity_type == "episode":
                        ep = session.query(Episode).filter(Episode.id == int(entity_id)).first()
                        season = session.query(Season).get(ep.season_id) if ep and ep.season_id else None
                        if season and season.series_id is not None:
                            tag_series_ids = [int(season.series_id)]
                if tag_movie_ids or tag_series_ids:
                    # Stamp only; this reconcile path runs determination/materialization next.
                    apply_arr_tag_placeholder_policies(
                        movie_row_ids=tag_movie_ids,
                        series_row_ids=tag_series_ids,
                        follow_up_materialize=False,
                    )
            except Exception as tag_exc:
                _log_reconcile_warning(
                    entity_type,
                    title,
                    f"Arr tag policy apply after catalog sync failed: {tag_exc}",
                    job_id=int(job.id),
                )
        else:
            _log_reconcile_info(
                entity_type,
                title,
                "Resuming after Arr (pipeline was busy)",
                job_id=int(job.id),
            )
            if entity_type == "series" and targets.arr_kind == "sonarr":
                targets = _ReconcileTargets(
                    entity_type=targets.entity_type,
                    entity_id=targets.entity_id,
                    display_title=targets.display_title,
                    arr_kind=targets.arr_kind,
                    arr_id=targets.arr_id,
                    base_url=targets.base_url,
                    api_key=targets.api_key,
                    instance_key=targets.instance_key,
                    movie_row_ids=[],
                    episode_row_ids=_episode_row_ids_for_series(session, entity_id),
                    arr_label=targets.arr_label,
                )

        if is_full_sync_active() or not try_acquire_pipeline():
            _set_job_step(session, job, "waiting_pipeline", arr_label=targets.arr_label)
            _log_reconcile_info(
                entity_type,
                title,
                "Deferred: library sync pipeline busy",
                job_id=int(job.id),
            )
            return {
                "ok": True,
                "defer": True,
                "skipped": "pipeline_busy" if not is_full_sync_active() else "full_sync_active",
                "defer_seconds": 90,
            }
        pipeline_held = True
        from services.source_of_truth.entity_locks import (
            release_entity_lock,
            try_acquire_entity_lock,
        )

        entity_lock_held = bool(
            try_acquire_entity_lock(session, entity_type=entity_type, entity_id=int(entity_id))
        )
        if not entity_lock_held:
            release_pipeline()
            pipeline_held = False
            _log_reconcile_info(
                entity_type,
                title,
                "Deferred: entity rematerialize lock busy",
                job_id=int(job.id),
            )
            return {
                "ok": True,
                "defer": True,
                "skipped": "entity_lock_busy",
                "defer_seconds": 15,
            }
        _log_reconcile_info(
            entity_type,
            title,
            "Acquired library sync pipeline",
            job_id=int(job.id),
        )

        try:
            _step("filesystem")
            _refresh_placeholder_presence_for_entities(
                movie_row_ids=targets.movie_row_ids,
                episode_row_ids=targets.episode_row_ids,
            )

            scope_total = max(1, len(targets.movie_row_ids or []) + len(targets.episode_row_ids or []))
            _set_job_step(
                session,
                job,
                "determination",
                arr_label=targets.arr_label,
                phase_done=0,
                phase_total=scope_total,
            )
            _log_reconcile_info(
                entity_type,
                title,
                _step_log_detail("determination", arr_label=targets.arr_label),
                job_id=int(job.id),
            )
            run_determination_for_entities_with_siblings(
                movie_ids=targets.movie_row_ids or None,
                episode_ids=targets.episode_row_ids or None,
                log_subject=title,
            )
            _set_job_step(
                session,
                job,
                "determination",
                arr_label=targets.arr_label,
                phase_done=scope_total,
                phase_total=scope_total,
            )

            _set_job_step(
                session,
                job,
                "materialization",
                arr_label=targets.arr_label,
                phase_done=0,
                phase_total=scope_total,
            )
            _log_reconcile_info(
                entity_type,
                title,
                _step_log_detail("materialization", arr_label=targets.arr_label),
                job_id=int(job.id),
            )
            run_materialization_for_entities(
                movie_ids=targets.movie_row_ids or None,
                episode_ids=targets.episode_row_ids or None,
                observation_source="entity_reconcile",
                log_subject=title,
            )
            _set_job_step(
                session,
                job,
                "materialization",
                arr_label=targets.arr_label,
                phase_done=scope_total,
                phase_total=scope_total,
            )

            placeholders = _placeholders_for_scope(
                session,
                movie_row_ids=targets.movie_row_ids,
                episode_row_ids=targets.episode_row_ids,
            )
            calendar_total = max(1, len(placeholders))
            _set_job_step(
                session,
                job,
                "calendar",
                arr_label=targets.arr_label,
                phase_done=0,
                phase_total=calendar_total,
            )
            _log_reconcile_info(
                entity_type,
                title,
                _step_log_detail("calendar", arr_label=targets.arr_label),
                job_id=int(job.id),
            )
            calendar_updated = _refresh_calendar_status_for_placeholders(session, placeholders)
            _set_job_step(
                session,
                job,
                "calendar",
                arr_label=targets.arr_label,
                phase_done=calendar_total,
                phase_total=calendar_total,
            )
            if calendar_updated:
                _log_reconcile_info(
                    entity_type,
                    title,
                    f"Coming Soon status updated on {calendar_updated} placeholder(s)",
                    job_id=int(job.id),
                )
                # Materialization / calendar may have mutated rows; reload for sidecars.
                placeholders = _placeholders_for_scope(
                    session,
                    movie_row_ids=targets.movie_row_ids,
                    episode_row_ids=targets.episode_row_ids,
                )
        finally:
            if entity_lock_held:
                try:
                    release_entity_lock(session, entity_type=entity_type, entity_id=int(entity_id))
                except Exception:
                    pass
                entity_lock_held = False
            if pipeline_held:
                release_pipeline()
                pipeline_held = False
                _log_reconcile_info(
                    entity_type,
                    title,
                    "Released library sync pipeline",
                    job_id=int(job.id),
                )

        if not placeholders:
            placeholders = _placeholders_for_scope(
                session,
                movie_row_ids=targets.movie_row_ids,
                episode_row_ids=targets.episode_row_ids,
            )

        sidecar_total = max(1, len(placeholders))
        _set_job_step(
            session,
            job,
            "sidecars",
            arr_label=targets.arr_label,
            phase_done=0,
            phase_total=sidecar_total,
        )
        _log_reconcile_info(
            entity_type,
            title,
            _step_log_detail("sidecars", arr_label=targets.arr_label),
            job_id=int(job.id),
        )

        job_id_for_sidecars = int(job.id)
        arr_label_for_sidecars = targets.arr_label

        def _on_sidecar_progress(done: int, total: int) -> None:
            with session_scope(role="worker") as prog_session:
                prog_job = prog_session.get(Job, job_id_for_sidecars)
                if prog_job is None:
                    return
                _set_job_step(
                    prog_session,
                    prog_job,
                    "sidecars",
                    arr_label=arr_label_for_sidecars,
                    phase_done=int(done),
                    phase_total=max(1, int(total)),
                )
                prog_session.commit()

        sidecar = _run_sidecars_and_collect_paths(
            session,
            placeholders,
            entity_type=entity_type,
            display_title=title,
            job_id=job_id_for_sidecars,
            on_progress=_on_sidecar_progress,
        )
        refresh_paths = sidecar.refresh_paths
        # Sidecars release the handler session before FS/HTTP; reopen for finish steps.
        session = get_session()
        job = session.get(Job, job_id_for_sidecars)
        if job is None:
            raise ValueError("entity_reconcile_job_missing_after_sidecars")

        player_job_id = int(job.id)
        _step("player")
        release_handler_session(session)
        if refresh_paths:
            _log_reconcile_info(
                entity_type,
                title,
                f"Scanning {len(refresh_paths)} library folder(s) on media servers",
                job_id=player_job_id,
            )
            refresh_all_paths(
                refresh_paths,
                update_type="Modified",
                include_plex=True,
                include_jellyfin=True,
                include_emby=True,
            )
        # Path scans do not update Plex posters; match bulk art refresh.
        if sidecar.rewritten_movies or sidecar.rewritten_series:
            try:
                _log_reconcile_info(
                    entity_type,
                    title,
                    "Refreshing player posters for rewritten art",
                    job_id=player_job_id,
                )
                refresh_players_after_local_art_rewrite(
                    movies=sidecar.rewritten_movies,
                    series_rows=sidecar.rewritten_series,
                )
            except Exception as exc:
                _log_reconcile_warning(
                    entity_type,
                    title,
                    f"Player poster refresh after art rewrite failed: {exc}",
                    job_id=player_job_id,
                )

        session = get_session()
        job = session.get(Job, job_id_for_sidecars)
        if job is None:
            raise ValueError("entity_reconcile_job_missing_after_player_refresh")
        _set_job_step(session, job, STEP_DONE, arr_label=targets.arr_label)
        folder_word = "folder" if len(refresh_paths) == 1 else "folders"
        ph_word = "placeholder" if len(placeholders) == 1 else "placeholders"
        _log_reconcile_success(
            entity_type,
            title,
            f"Finished · {len(placeholders)} {ph_word} · {len(refresh_paths)} library {folder_word} refreshed",
            job_id=int(job.id),
        )
        return {"ok": True}
    except ArrCommandError as exc:
        _log_reconcile_warning(
            entity_type,
            title,
            f"{targets.arr_label} step failed: {exc}",
            job_id=int(job.id),
        )
        raise ValueError(str(exc)) from exc
    finally:
        if entity_lock_held:
            try:
                from services.source_of_truth.entity_locks import release_entity_lock as _rel_ent

                _rel_ent(session, entity_type=entity_type, entity_id=int(entity_id))
            except Exception:
                pass
        if pipeline_held:
            try:
                from services.source_of_truth.sync_coordinator import release_pipeline

                release_pipeline()
            except Exception:
                pass
        stop_v.set()


__all__ = [
    "ENTITY_RECONCILE_JOB_TYPE",
    "cancel_active_reconcile_for_entity",
    "enqueue_entity_reconcile",
    "process_entity_reconcile_job",
    "reconcile_job_status_view",
]
