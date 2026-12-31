"""Placeholder policy (auto / pinned / never) apply for library detail UI.

Series = gate (locks children without rewriting their flags).
Season = bulk stamp (writes episode flags when series is Auto).
Episode = exceptions after a season stamp, unless the series gate is active.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any, Literal

from sqlalchemy import func

from services.postgres.db import get_session
from services.postgres.models import Episode, Movie, Season, Series
from services.source_of_truth.arr_share_guard import (
    sibling_episode_has_file,
    sibling_movie_has_file,
)
from services.source_of_truth.determiner import (
    DETERMINATION_EXISTS,
    DETERMINATION_NEEDS,
    DETERMINATION_NOT_NEEDED,
    DETERMINATION_OBSOLETE,
    _sibling_would_suppress_creation,
)
from services.source_of_truth.materializer import (
    apply_episode_materialization,
    apply_movie_materialization,
)

PlaceholderPolicy = Literal["auto", "pinned", "never"]
PolicySource = Literal["series", "season", "episode"]

_ACTIVITY_REASON = "Placeholder policy"


def _policy_fast_action_counts(action: Any) -> tuple[int, int]:
    a = str(action or "").strip().lower()
    if a in {"created_or_exists", "created", "create", "materialized"}:
        return 1, 0
    if a in {"deleted_or_absent", "deleted", "removed", "delete", "obsolete"}:
        return 0, 1
    return 0, 0


def _enqueue_policy_art(placeholder_ids: list[Any] | None) -> None:
    """Post-commit art enqueue so policy-fast never holds Arr/TMDB on the mat session."""
    pids = [
        int(pid)
        for pid in (placeholder_ids or [])
        if pid is not None and int(pid) > 0
    ]
    if not pids:
        return
    try:
        from services.placeholder_overlay_recipe import enqueue_placeholder_overlays_for_ids

        enqueue_placeholder_overlays_for_ids(
            pids,
            session=None,
            skip_determination=True,
            source="placeholder_policy",
        )
    except Exception:
        pass


def policy_from_entity(entity) -> PlaceholderPolicy:
    if bool(getattr(entity, "force_placeholder", False)):
        return "pinned"
    if bool(getattr(entity, "block_placeholder", False)):
        return "never"
    return "auto"


def apply_placeholder_policy(
    entity,
    *,
    policy: PlaceholderPolicy,
    despite_sibling: bool = False,
    source: str | None = None,
) -> None:
    """Mutate entity policy flags. Caller owns session commit.

    despite_sibling is ignored; multi-instance behavior follows Shared Placeholder Cleanup settings.
    source: ``manual`` (UI), ``tag`` (Arr tag policies), ``auto_add`` (Collections Auto Add prune),
    or None (leave source unchanged).
    """
    del despite_sibling
    pol = str(policy or "auto").strip().lower()
    if pol == "pinned":
        entity.force_placeholder = True
        entity.force_placeholder_despite_sibling = False
        entity.block_placeholder = False
    elif pol == "never":
        entity.force_placeholder = False
        entity.force_placeholder_despite_sibling = False
        entity.block_placeholder = True
    else:
        entity.force_placeholder = False
        entity.force_placeholder_despite_sibling = False
        entity.block_placeholder = False

    if source is not None and hasattr(entity, "placeholder_policy_source"):
        src = str(source or "").strip().lower()
        if pol == "auto" and src in ("tag", "auto_add"):
            entity.placeholder_policy_source = None
        elif src in ("manual", "tag", "auto_add"):
            entity.placeholder_policy_source = src
        elif src == "":
            entity.placeholder_policy_source = None


def resolve_episode_effective_policy(
    *,
    series_policy: PlaceholderPolicy,
    episode_policy: PlaceholderPolicy,
) -> PlaceholderPolicy:
    """Sonarr-style gate: series Never vetoes all; series Pinned honors episode Never."""
    if series_policy == "never":
        return "never"
    if series_policy == "pinned":
        return "never" if episode_policy == "never" else "pinned"
    return episode_policy


def series_gate_active(series) -> bool:
    return policy_from_entity(series) != "auto"


def episode_effective_policy(
    *,
    series,
    episode,
) -> tuple[PlaceholderPolicy, PolicySource]:
    series_pol = policy_from_entity(series) if series is not None else "auto"
    episode_pol = policy_from_entity(episode)
    effective = resolve_episode_effective_policy(
        series_policy=series_pol,
        episode_policy=episode_pol,
    )
    if series_pol != "auto":
        return effective, "series"
    return effective, "episode"


def policy_flag_view(
    policy: PlaceholderPolicy,
    *,
    despite_sibling: bool = False,
) -> SimpleNamespace:
    """Synthetic entity flags for determiner/explain using an effective policy."""
    return SimpleNamespace(
        force_placeholder=(policy == "pinned"),
        block_placeholder=(policy == "never"),
        force_placeholder_despite_sibling=bool(despite_sibling) if policy == "pinned" else False,
    )


def load_series_for_episode(session, episode: Episode) -> tuple[Season | None, Series | None]:
    season = session.get(Season, int(episode.season_id)) if getattr(episode, "season_id", None) else None
    series = session.get(Series, int(season.series_id)) if season and getattr(season, "series_id", None) else None
    return season, series


def episode_effectively_pinned(session, episode: Episode) -> bool:
    _, series = load_series_for_episode(session, episode)
    effective, _ = episode_effective_policy(series=series, episode=episode)
    return effective == "pinned"


def stamp_season_policy_onto_new_episode(season: Season | None, series: Series | None, episode: Episode) -> None:
    """When a season is Never/Pinned and the series gate is open, new episodes inherit the stamp."""
    if season is None or series is None:
        return
    if series_gate_active(series):
        return
    season_pol = policy_from_entity(season)
    if season_pol == "auto":
        return
    apply_placeholder_policy(episode, policy=season_pol)


def _policy_target_determination(
    entity: Movie | Episode,
    *,
    arr_type: str,
    sibling_has_file: bool,
    policy: PlaceholderPolicy | None = None,
) -> str:
    """Map pinned/never intent to a determination without full calendar rules."""
    has_placeholder = bool(getattr(entity, "has_placeholder", False))
    has_file = bool(getattr(entity, "has_file", False))
    is_deleted = bool(getattr(entity, "is_deleted", False))
    resolved = policy if policy is not None else policy_from_entity(entity)

    if resolved == "never":
        if has_file or is_deleted:
            return DETERMINATION_NOT_NEEDED
        if has_placeholder:
            return DETERMINATION_OBSOLETE
        return DETERMINATION_NOT_NEEDED

    if resolved != "pinned":
        return DETERMINATION_NOT_NEEDED if (has_file or is_deleted or not has_placeholder) else DETERMINATION_EXISTS

    # pinned
    if has_file or is_deleted:
        return DETERMINATION_NOT_NEEDED
    sibling_block = _sibling_would_suppress_creation(
        arr_type=arr_type,
        has_file=has_file,
        is_deleted=is_deleted,
        sibling_has_file=sibling_has_file,
    )
    if sibling_block and not bool(getattr(entity, "force_placeholder_despite_sibling", False)):
        return DETERMINATION_OBSOLETE if has_placeholder else DETERMINATION_NOT_NEEDED
    if has_placeholder:
        return DETERMINATION_EXISTS
    return DETERMINATION_NEEDS


def _entity_state_snapshot(entity) -> dict[str, Any]:
    return {
        "placeholder_policy": policy_from_entity(entity),
        "force_placeholder": bool(getattr(entity, "force_placeholder", False)),
        "block_placeholder": bool(getattr(entity, "block_placeholder", False)),
        "has_file": bool(getattr(entity, "has_file", False)),
        "has_placeholder": bool(getattr(entity, "has_placeholder", False)),
    }


def _schedule_media_refresh_for_policy_action(
    *,
    action: str,
    path: str | None,
    refresh_paths: list[str] | None = None,
    deferred_folder_deletes: list[str] | None = None,
    has_movies: bool = False,
    has_episodes: bool = False,
) -> None:
    """Match scoped materialization: Created path refresh on create, Deleted on remove."""
    from services.source_of_truth.materializer import schedule_scoped_placeholder_media_refresh

    action_key = str(action or "").strip().lower()
    created_paths: list[str] = []
    delete_paths: list[str] = []
    deferred: list[str] = []
    if action_key in {"created_or_exists", "created", "create", "materialized"}:
        p = str(path or "").strip()
        if p:
            created_paths.append(p)
    elif action_key in {"deleted_or_absent", "deleted", "removed", "delete", "obsolete"}:
        for item in refresh_paths or []:
            p = str(item or "").strip()
            if p:
                delete_paths.append(p)
        for item in deferred_folder_deletes or []:
            p = str(item or "").strip()
            if p:
                deferred.append(p)
        if not delete_paths:
            p = str(path or "").strip()
            if p:
                delete_paths.append(os.path.dirname(p) or p)
    if not created_paths and not delete_paths and not deferred:
        return
    schedule_scoped_placeholder_media_refresh(
        created_paths=created_paths,
        delete_paths=delete_paths,
        deferred_folder_deletes=deferred,
        has_movies=has_movies,
        has_episodes=has_episodes,
    )


def apply_movie_placeholder_policy_fast(movie_id: int) -> dict[str, Any]:
    """Create/remove movie placeholder from current pinned/never flags (no Arr reconcile).

    Uses a short determination session, then materialization with its own session so
    FS create/teardown does not hold a pooled connection (#208).
    """
    session = get_session()
    try:
        movie = session.query(Movie).filter(Movie.id == int(movie_id)).first()
        if not movie:
            return {"ok": False, "message": "Movie not found", "job_id": None}
        sibling_has_file = sibling_movie_has_file(session, movie)
        target = _policy_target_determination(
            movie,
            arr_type="radarr",
            sibling_has_file=sibling_has_file,
        )
        movie.determination = target
        movie.determination_updated_at = func.now()
        session.add(movie)
        session.commit()
        if target not in (DETERMINATION_NEEDS, DETERMINATION_OBSOLETE):
            return {
                "ok": True,
                "action": "noop",
                "job_id": None,
                **_entity_state_snapshot(movie),
            }
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        return {"ok": False, "message": str(exc), "job_id": None}
    finally:
        session.close()

    out = apply_movie_materialization(
        int(movie_id),
        session=None,
        activity_reason=_ACTIVITY_REASON,
        defer_empty_folder_delete=True,
        ensure_art=False,
    )
    if not out.get("ok", True):
        return {
            "ok": False,
            "message": str(out.get("reason") or "Placeholder update failed"),
            "job_id": None,
        }

    session = get_session()
    try:
        movie = session.query(Movie).filter(Movie.id == int(movie_id)).first()
        if not movie:
            return {
                "ok": False,
                "message": "Movie not found after materialization",
                "job_id": None,
            }
        from services.source_of_truth.calendar_phase import refresh_pinned_entity_calendar_status

        refresh_pinned_entity_calendar_status(session, movie)
        session.commit()
        snapshot = _entity_state_snapshot(movie)
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        return {"ok": False, "message": str(exc), "job_id": None}
    finally:
        session.close()

    _enqueue_policy_art([out.get("placeholder_id")])
    action = str(out.get("action") or "noop")
    _schedule_media_refresh_for_policy_action(
        action=action,
        path=out.get("path"),
        refresh_paths=list(out.get("refresh_paths") or []),
        deferred_folder_deletes=list(out.get("deferred_folder_deletes") or []),
        has_movies=True,
        has_episodes=False,
    )
    return {
        "ok": True,
        "action": action,
        "path": out.get("path"),
        "refresh_paths": list(out.get("refresh_paths") or []),
        "job_id": None,
        **snapshot,
    }


def apply_episode_placeholder_policy_fast(episode_id: int) -> dict[str, Any]:
    """Create/remove episode placeholder from effective policy (series gate + episode flags).

    Uses a short determination session, then materialization with its own session so
    FS create/teardown does not hold a pooled connection (#208).
    """
    session = get_session()
    try:
        episode = session.query(Episode).filter(Episode.id == int(episode_id)).first()
        if not episode:
            return {"ok": False, "message": "Episode not found", "job_id": None}
        _, series = load_series_for_episode(session, episode)
        effective, _ = episode_effective_policy(series=series, episode=episode)
        if effective == "auto":
            session.commit()
            return {
                "ok": True,
                "action": "noop",
                "job_id": None,
                **_entity_state_snapshot(episode),
            }
        # Season/series density owns create/retire of stubs. Only tear down leftover
        # per-episode files here; Never/Pinned stub work runs in apply_series_gate_fast
        # / apply_season_stamp_fast density rematerialize.
        from services.source_of_truth.tv_density import density_suppresses_episode_files

        if density_suppresses_episode_files(series):
            if not bool(getattr(episode, "has_placeholder", False)):
                session.commit()
                return {
                    "ok": True,
                    "action": "noop",
                    "job_id": None,
                    **_entity_state_snapshot(episode),
                }
            # Leftover episode file under stub density → obsolete teardown only.
            target = DETERMINATION_OBSOLETE
        else:
            sibling_has_file = sibling_episode_has_file(session, episode)
            target = _policy_target_determination(
                episode,
                arr_type="sonarr",
                sibling_has_file=sibling_has_file,
                policy=effective,
            )
        episode.determination = target
        episode.determination_updated_at = func.now()
        session.add(episode)
        session.commit()
        if target not in (DETERMINATION_NEEDS, DETERMINATION_OBSOLETE):
            return {
                "ok": True,
                "action": "noop",
                "job_id": None,
                **_entity_state_snapshot(episode),
            }
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        return {"ok": False, "message": str(exc), "job_id": None}
    finally:
        session.close()

    out = apply_episode_materialization(
        int(episode_id),
        session=None,
        activity_reason=_ACTIVITY_REASON,
        ensure_art=False,
    )
    if not out.get("ok", True):
        return {
            "ok": False,
            "message": str(out.get("reason") or "Placeholder update failed"),
            "job_id": None,
        }

    session = get_session()
    try:
        episode = session.query(Episode).filter(Episode.id == int(episode_id)).first()
        if not episode:
            return {
                "ok": False,
                "message": "Episode not found after materialization",
                "job_id": None,
            }
        from services.source_of_truth.calendar_phase import refresh_pinned_entity_calendar_status

        refresh_pinned_entity_calendar_status(session, episode)
        session.commit()
        snapshot = _entity_state_snapshot(episode)
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        return {"ok": False, "message": str(exc), "job_id": None}
    finally:
        session.close()

    _enqueue_policy_art([out.get("placeholder_id")])
    action = str(out.get("action") or "noop")
    _schedule_media_refresh_for_policy_action(
        action=action,
        path=out.get("path"),
        refresh_paths=list(out.get("refresh_paths") or []),
        has_movies=False,
        has_episodes=True,
    )
    return {
        "ok": True,
        "action": action,
        "path": out.get("path"),
        "refresh_paths": list(out.get("refresh_paths") or []),
        "job_id": None,
        **snapshot,
    }


def _episode_ids_for_series(session, series_id: int) -> list[int]:
    season_ids = [
        int(r[0])
        for r in session.query(Season.id)
        .filter(Season.series_id == int(series_id), Season.is_deleted == False)  # noqa: E712
        .all()
    ]
    if not season_ids:
        return []
    return [
        int(r[0])
        for r in session.query(Episode.id)
        .filter(Episode.season_id.in_(season_ids), Episode.is_deleted == False)  # noqa: E712
        .order_by(Episode.id.asc())
        .all()
    ]


def _episode_ids_for_season(session, season_id: int) -> list[int]:
    return [
        int(r[0])
        for r in session.query(Episode.id)
        .filter(Episode.season_id == int(season_id), Episode.is_deleted == False)  # noqa: E712
        .order_by(Episode.id.asc())
        .all()
    ]


def _refresh_series_episode_stats_after_policy(series_id: int) -> None:
    """Settle cached series episode counters after bulk Never/Pinned create/remove."""
    try:
        from services.series_episode_stats import refresh_series_episode_stats
        from services.series_episode_stats_hooks import wake_stats_refresh_worker

        stats_session = get_session()
        try:
            refresh_series_episode_stats(stats_session, [int(series_id)])
            stats_session.commit()
        except Exception:
            try:
                stats_session.rollback()
            except Exception:
                pass
        finally:
            stats_session.close()
        wake_stats_refresh_worker()
    except Exception:
        pass


def _density_action_counts(out: dict[str, Any]) -> tuple[int, int, list[str], list[str]]:
    """Map series/season density materialization output to create/remove + refresh paths."""
    # apply_season_density_for_series aggregates list path keys (+ numeric created/retired).
    if "created_paths" in out or "deleted_paths" in out or "seasons_considered" in out:
        created_paths = [str(p).strip() for p in (out.get("created_paths") or []) if str(p).strip()]
        delete_refresh = [str(p).strip() for p in (out.get("deleted_paths") or []) if str(p).strip()]
        return (
            int(out.get("created") or 0),
            int(out.get("retired") or 0),
            created_paths,
            delete_refresh,
        )

    action = str(out.get("action") or "").strip().lower()
    path = str(out.get("path") or "").strip()
    relocated_from = str(out.get("relocated_from") or "").strip()
    deleted_paths = [str(p).strip() for p in (out.get("paths") or []) if str(p).strip()]

    created = 0
    removed = 0
    create_refresh: list[str] = []
    delete_refresh: list[str] = []

    if action == "created_or_exists":
        if out.get("created"):
            created = 1
            if path:
                create_refresh.append(path)
        elif path and relocated_from:
            create_refresh.append(path)
        if relocated_from:
            delete_refresh.append(relocated_from)
    elif action == "retired" or (action == "skipped_density" and out.get("deleted")):
        removed = 1 if deleted_paths or out.get("deleted") else 0
        delete_refresh.extend(deleted_paths)
    elif deleted_paths:
        delete_refresh.extend(deleted_paths)

    return created, removed, create_refresh, delete_refresh


def _rematerialize_density_after_series_policy(series_id: int) -> dict[str, Any]:
    """Create/retire season or series density stubs after series Never/Pinned."""
    from services.source_of_truth.tv_density import tv_placeholder_density

    density = tv_placeholder_density()
    if density == "series":
        from services.source_of_truth.series_density_materializer import (
            apply_series_density_materialization,
        )

        out = apply_series_density_materialization(
            int(series_id),
            activity_reason=_ACTIVITY_REASON,
            ensure_art=False,
        )
    elif density == "season":
        from services.source_of_truth.season_density_materializer import (
            apply_season_density_for_series,
        )

        out = apply_season_density_for_series(
            int(series_id),
            activity_reason=_ACTIVITY_REASON,
            ensure_art=False,
        )
    else:
        return {"ok": True, "created": 0, "removed": 0, "skipped": True}

    if not out.get("ok", True):
        return {
            "ok": False,
            "message": str(out.get("reason") or out.get("message") or "Density update failed"),
            "created": 0,
            "removed": 0,
        }

    created, removed, create_paths, delete_paths = _density_action_counts(out)
    if create_paths or delete_paths:
        from services.source_of_truth.materializer import schedule_scoped_placeholder_media_refresh

        schedule_scoped_placeholder_media_refresh(
            created_paths=create_paths,
            delete_paths=delete_paths,
            has_movies=False,
            has_episodes=True,
        )
    return {"ok": True, "created": created, "removed": removed, "density": density}


def _rematerialize_density_after_season_policy(season_id: int, series_id: int) -> dict[str, Any]:
    """Create/retire density stubs after a season Never/Pinned stamp."""
    from services.source_of_truth.tv_density import tv_placeholder_density

    density = tv_placeholder_density()
    if density == "season":
        from services.source_of_truth.season_density_materializer import (
            apply_season_density_materialization,
        )

        out = apply_season_density_materialization(
            int(season_id),
            activity_reason=_ACTIVITY_REASON,
            ensure_art=False,
        )
    elif density == "series":
        from services.source_of_truth.series_density_materializer import (
            apply_series_density_materialization,
        )

        # Season stamps change episode contribution to the series stub.
        out = apply_series_density_materialization(
            int(series_id),
            activity_reason=_ACTIVITY_REASON,
            ensure_art=False,
        )
    else:
        return {"ok": True, "created": 0, "removed": 0, "skipped": True}

    if not out.get("ok", True):
        return {
            "ok": False,
            "message": str(out.get("reason") or out.get("message") or "Density update failed"),
            "created": 0,
            "removed": 0,
        }

    created, removed, create_paths, delete_paths = _density_action_counts(out)
    if create_paths or delete_paths:
        from services.source_of_truth.materializer import schedule_scoped_placeholder_media_refresh

        schedule_scoped_placeholder_media_refresh(
            created_paths=create_paths,
            delete_paths=delete_paths,
            has_movies=False,
            has_episodes=True,
        )
    return {"ok": True, "created": created, "removed": removed, "density": density}


def apply_series_gate_fast(series_id: int, *, policy: PlaceholderPolicy) -> dict[str, Any]:
    """Apply series Never/Pinned across episodes via effective policy (no flag rewrite on children)."""
    episode_ids: list[int] = []
    session = get_session()
    try:
        series = session.query(Series).filter(Series.id == int(series_id)).first()
        if not series:
            return {"ok": False, "message": "Series not found", "job_id": None}
        episode_ids = _episode_ids_for_series(session, int(series_id))
    finally:
        session.close()

    created = 0
    removed = 0
    errors: list[str] = []
    for eid in episode_ids:
        out = apply_episode_placeholder_policy_fast(int(eid))
        if not out.get("ok", False):
            errors.append(str(out.get("message") or f"Episode {eid} failed"))
            continue
        action = str(out.get("action") or "")
        created_n, deleted_n = _policy_fast_action_counts(action)
        created += created_n
        removed += deleted_n

    density_out = _rematerialize_density_after_series_policy(int(series_id))
    if not density_out.get("ok", False):
        errors.append(str(density_out.get("message") or "Density update failed"))
    else:
        created += int(density_out.get("created") or 0)
        removed += int(density_out.get("removed") or 0)

    # Per-episode commits enqueue async series stats; settle the series counter
    # here so Seasons & Episodes does not lag the Placeholdarr / season PH chips.
    _refresh_series_episode_stats_after_policy(int(series_id))
    if errors and created == 0 and removed == 0:
        return {
            "ok": False,
            "message": errors[0],
            "job_id": None,
            "placeholder_policy": policy,
            "episodes_touched": len(episode_ids),
        }
    return {
        "ok": True,
        "action": "series_gate",
        "job_id": None,
        "placeholder_policy": policy,
        "episodes_touched": len(episode_ids),
        "created": created,
        "removed": removed,
        "error_count": len(errors),
    }


def apply_season_stamp_fast(season_id: int, *, policy: PlaceholderPolicy) -> dict[str, Any]:
    """Stamp season Auto/Never/Pinned onto all episodes, then apply (Auto → per-episode reconcile)."""
    episode_ids: list[int] = []
    series_id: int | None = None
    session = get_session()
    try:
        season = session.query(Season).filter(Season.id == int(season_id)).first()
        if not season:
            return {"ok": False, "message": "Season not found", "job_id": None}
        if getattr(season, "series_id", None) is not None:
            series_id = int(season.series_id)
        episode_ids = _episode_ids_for_season(session, int(season_id))
        for eid in episode_ids:
            ep = session.get(Episode, int(eid))
            if not ep:
                continue
            apply_placeholder_policy(ep, policy=policy)
            session.add(ep)
        session.commit()
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        return {"ok": False, "message": str(exc), "job_id": None}
    finally:
        session.close()

    if policy == "auto":
        # Same bulk wipe as Never/Pinned: episodes are now Auto and need full determination.
        return {
            "ok": True,
            "action": "season_stamp",
            "job_id": None,
            "placeholder_policy": policy,
            "episodes_touched": len(episode_ids),
            "needs_reconcile": True,
            "episode_ids": episode_ids,
        }

    created = 0
    removed = 0
    errors: list[str] = []
    for eid in episode_ids:
        out = apply_episode_placeholder_policy_fast(int(eid))
        if not out.get("ok", False):
            errors.append(str(out.get("message") or f"Episode {eid} failed"))
            continue
        action = str(out.get("action") or "")
        created_n, deleted_n = _policy_fast_action_counts(action)
        created += created_n
        removed += deleted_n

    if series_id is not None:
        density_out = _rematerialize_density_after_season_policy(int(season_id), int(series_id))
        if not density_out.get("ok", False):
            errors.append(str(density_out.get("message") or "Density update failed"))
        else:
            created += int(density_out.get("created") or 0)
            removed += int(density_out.get("removed") or 0)
        _refresh_series_episode_stats_after_policy(int(series_id))
    if errors and created == 0 and removed == 0:
        return {
            "ok": False,
            "message": errors[0],
            "job_id": None,
            "placeholder_policy": policy,
            "episodes_touched": len(episode_ids),
        }
    return {
        "ok": True,
        "action": "season_stamp",
        "job_id": None,
        "placeholder_policy": policy,
        "episodes_touched": len(episode_ids),
        "created": created,
        "removed": removed,
        "error_count": len(errors),
    }
