"""Retire superseded placeholder paths and reconcile duplicate on-disk episode files (#219)."""

from __future__ import annotations

import os
import re
from typing import Any

from core.logger import logger
from services.postgres.models import Episode, Movie, Season, Series
from services.placeholders import (
    episode_placeholder_path,
    movie_placeholder_path,
    remove_nfo_sidecar,
    remove_placeholder_file,
)
from services.placeholder_poster_art import remove_placeholder_art_in_dir
from services.source_of_truth.placeholder_cleanup import (
    _looks_like_materialized_movie_placeholder_path,
    _looks_like_materialized_tv_placeholder_filename,
)

_EPISODE_MARKER_RE = re.compile(r"\bs(\d{1,3})e(\d{1,3})\b", re.IGNORECASE)


def normalize_placeholder_path(value: str | None) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    return os.path.abspath(os.path.normpath(text))


def placeholder_paths_differ(prior: str | None, expected: str | None) -> bool:
    left = normalize_placeholder_path(prior)
    right = normalize_placeholder_path(expected)
    return left != right


def retire_placeholder_media_at_path(path: str | None) -> dict[str, Any]:
    """Remove placeholder media + sidecars at a single path (does not remove directories)."""
    target = normalize_placeholder_path(path)
    if not target:
        return {"retired": False, "path": None}
    if not os.path.isfile(target):
        return {"retired": False, "path": target}
    deleted = remove_placeholder_file(target)
    nfo_deleted = remove_nfo_sidecar(target)
    parent = os.path.dirname(target)
    if parent:
        remove_placeholder_art_in_dir(parent, media_path=target)
    return {
        "retired": bool(deleted),
        "nfo_deleted": bool(nfo_deleted),
        "path": target,
    }


def retire_superseded_placeholder_path(
    *,
    prior_path: str | None,
    expected_path: str | None,
) -> dict[str, Any]:
    """Delete media at prior_path when canonical expected_path moved and prior file still exists."""
    if not placeholder_paths_differ(prior_path, expected_path):
        return {"retired": False, "reason": "same_path"}
    prior = normalize_placeholder_path(prior_path)
    if not prior or not os.path.isfile(prior):
        return {"retired": False, "reason": "prior_missing"}
    result = retire_placeholder_media_at_path(prior)
    if result.get("retired"):
        logger.info(
            f"Retired superseded placeholder at {prior!r} (expected {normalize_placeholder_path(expected_path)!r})",
            extra={"emoji_type": "info"},
        )
    return result


def _episode_marker(season_number: int, episode_number: int) -> str:
    return f"s{int(season_number):02d}e{int(episode_number):02d}"


def _list_episode_placeholder_media_in_season(
    season_dir: str,
    *,
    season_number: int,
    episode_number: int,
) -> list[str]:
    marker = _episode_marker(season_number, episode_number)
    if not season_dir or not os.path.isdir(season_dir):
        return []
    found: list[str] = []
    for name in os.listdir(season_dir):
        if not name.lower().endswith(".mp4"):
            continue
        if marker not in name.lower():
            continue
        if not _looks_like_materialized_tv_placeholder_filename(name):
            continue
        full = os.path.join(season_dir, name)
        if os.path.isfile(full):
            found.append(os.path.abspath(full))
    return found


def reconcile_duplicate_episode_placeholders(
    episode: Any,
    season: Any,
    series: Any,
) -> dict[str, Any]:
    """Remove extra placeholder media for one episode in its season folder (keeps canonical path)."""
    if bool(getattr(episode, "has_file", False)) or bool(getattr(series, "is_deleted", False)):
        return {"retired_count": 0}
    canonical = episode_placeholder_path(episode, season, series)
    canonical_abs = normalize_placeholder_path(canonical)
    if not canonical_abs:
        return {"retired_count": 0}
    season_dir = os.path.dirname(canonical_abs)
    season_number = int(getattr(season, "season_number", 0) or 0)
    episode_number = int(getattr(episode, "episode_number", 0) or 0)
    candidates = _list_episode_placeholder_media_in_season(
        season_dir,
        season_number=season_number,
        episode_number=episode_number,
    )
    retired = 0
    for path in candidates:
        if normalize_placeholder_path(path) == canonical_abs:
            continue
        result = retire_placeholder_media_at_path(path)
        if result.get("retired"):
            retired += 1
            logger.info(
                f"Reconciled duplicate episode placeholder episode_id={getattr(episode, 'id', None)} "
                f"removed={path!r} kept={canonical_abs!r}",
                extra={"emoji_type": "info"},
            )
    return {"retired_count": retired, "candidates": len(candidates)}


def _list_movie_placeholder_media_in_folder(folder: str) -> list[str]:
    if not folder or not os.path.isdir(folder):
        return []
    found: list[str] = []
    for name in os.listdir(folder):
        if not name.lower().endswith(".mp4"):
            continue
        full = os.path.join(folder, name)
        if os.path.isfile(full) and _looks_like_materialized_movie_placeholder_path(full):
            found.append(os.path.abspath(full))
    return found


def reconcile_duplicate_movie_placeholders(movie: Any) -> dict[str, Any]:
    if bool(getattr(movie, "has_file", False)) or bool(getattr(movie, "is_deleted", False)):
        return {"retired_count": 0}
    canonical = movie_placeholder_path(movie)
    canonical_abs = normalize_placeholder_path(canonical)
    if not canonical_abs:
        return {"retired_count": 0}
    folder = os.path.dirname(canonical_abs)
    candidates = _list_movie_placeholder_media_in_folder(folder)
    retired = 0
    for path in candidates:
        if normalize_placeholder_path(path) == canonical_abs:
            continue
        result = retire_placeholder_media_at_path(path)
        if result.get("retired"):
            retired += 1
            logger.info(
                f"Reconciled duplicate movie placeholder movie_id={getattr(movie, 'id', None)} "
                f"removed={path!r} kept={canonical_abs!r}",
                extra={"emoji_type": "info"},
            )
    return {"retired_count": retired, "candidates": len(candidates)}


def reconcile_episode_placeholder_paths_before_presence(
    episode: Any,
    season: Any,
    series: Any,
) -> dict[str, Any]:
    """Retire tracked superseded path and drop duplicate season-folder placeholders."""
    prior = str(getattr(episode, "placeholder_filepath", "") or "").strip() or None
    expected = episode_placeholder_path(episode, season, series)
    superseded = retire_superseded_placeholder_path(prior_path=prior, expected_path=expected)
    duplicates = reconcile_duplicate_episode_placeholders(episode, season, series)
    return {"superseded": superseded, "duplicates": duplicates}


def reconcile_movie_placeholder_paths_before_presence(movie: Any) -> dict[str, Any]:
    prior = str(getattr(movie, "placeholder_filepath", "") or "").strip() or None
    expected = movie_placeholder_path(movie)
    superseded = retire_superseded_placeholder_path(prior_path=prior, expected_path=expected)
    duplicates = reconcile_duplicate_movie_placeholders(movie)
    return {"superseded": superseded, "duplicates": duplicates}


def reconcile_placeholder_paths_for_entity_ids(
    session,
    *,
    movie_ids: list[int] | None = None,
    episode_ids: list[int] | None = None,
) -> dict[str, int]:
    """Filesystem reconcile for scoped entities (e.g. before determination)."""
    stats = {
        "movies_reconciled": 0,
        "episodes_reconciled": 0,
        "files_retired": 0,
    }
    mids = [int(x) for x in (movie_ids or []) if x is not None]
    eids = [int(x) for x in (episode_ids or []) if x is not None]

    if mids:
        for movie in session.query(Movie).filter(Movie.id.in_(mids)).all():
            stats["movies_reconciled"] += 1
            result = reconcile_movie_placeholder_paths_before_presence(movie)
            if result["superseded"].get("retired"):
                stats["files_retired"] += 1
            stats["files_retired"] += int(result["duplicates"].get("retired_count") or 0)

    if eids:
        rows = (
            session.query(Episode, Season, Series)
            .join(Season, Episode.season_id == Season.id)
            .join(Series, Season.series_id == Series.id)
            .filter(Episode.id.in_(eids))
            .all()
        )
        for episode, season, series in rows:
            stats["episodes_reconciled"] += 1
            result = reconcile_episode_placeholder_paths_before_presence(episode, season, series)
            if result["superseded"].get("retired"):
                stats["files_retired"] += 1
            stats["files_retired"] += int(result["duplicates"].get("retired_count") or 0)

    return stats