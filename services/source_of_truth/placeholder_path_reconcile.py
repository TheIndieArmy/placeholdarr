"""Placeholder path drift detection, presence resolution, and obsolete cleanup paths (#219)."""

from __future__ import annotations

import os
import re
from typing import Any

from services.placeholders import episode_placeholder_path, movie_placeholder_path
from services.source_of_truth.placeholder_cleanup import (
    _looks_like_materialized_movie_placeholder_path,
    _looks_like_materialized_tv_placeholder_filename,
)
from services.source_of_truth.tv_density import text_marks_density_placeholder

# Exact ``sXXeYY`` token (not ``s01e01e02`` multi-episode spans).
_EPISODE_TOKEN_RE = re.compile(r"(?<![a-z0-9])s(\d{1,3})e(\d{1,3})(?![a-z0-9])", re.IGNORECASE)

_DIR_LISTING_CACHE: dict[str, tuple[int, tuple[str, ...]]] = {}
_DIR_LISTING_CACHE_MAX = 512


def _cached_listdir(folder: str) -> tuple[str, ...]:
    """List a directory, reusing the result while its mtime is unchanged (full-pass cost guard)."""
    try:
        mtime_ns = os.stat(folder).st_mtime_ns
    except OSError:
        _DIR_LISTING_CACHE.pop(folder, None)
        return ()
    cached = _DIR_LISTING_CACHE.get(folder)
    if cached and cached[0] == mtime_ns:
        return cached[1]
    try:
        names = tuple(os.listdir(folder))
    except OSError:
        return ()
    if len(_DIR_LISTING_CACHE) >= _DIR_LISTING_CACHE_MAX:
        _DIR_LISTING_CACHE.clear()
    _DIR_LISTING_CACHE[folder] = (mtime_ns, names)
    return names


def clear_directory_listing_cache() -> None:
    _DIR_LISTING_CACHE.clear()


def normalize_placeholder_path(value: str | None) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    return os.path.abspath(os.path.normpath(text))


def placeholder_paths_differ(prior: str | None, expected: str | None) -> bool:
    left = normalize_placeholder_path(prior)
    right = normalize_placeholder_path(expected)
    return left != right


def _name_is_episode(name: str, season_number: int, episode_number: int) -> bool:
    """True when the filename carries exactly this season/episode token."""
    for match in _EPISODE_TOKEN_RE.finditer(name):
        if int(match.group(1)) == int(season_number) and int(match.group(2)) == int(episode_number):
            return True
    return False


def list_episode_placeholder_media_in_season(
    season_dir: str,
    *,
    season_number: int,
    episode_number: int,
) -> list[str]:
    """Per-episode placeholder media for one episode (excludes season/series density stubs)."""
    if not season_dir:
        return []
    found: list[str] = []
    for name in _cached_listdir(season_dir):
        if not name.lower().endswith(".mp4"):
            continue
        if not _looks_like_materialized_tv_placeholder_filename(name):
            continue
        if text_marks_density_placeholder(name):
            continue
        if not _name_is_episode(name, season_number, episode_number):
            continue
        full = os.path.join(season_dir, name)
        if os.path.isfile(full):
            found.append(os.path.abspath(full))
    return found


def list_movie_placeholder_media_in_folder(folder: str) -> list[str]:
    if not folder:
        return []
    found: list[str] = []
    for name in _cached_listdir(folder):
        if not name.lower().endswith(".mp4"):
            continue
        full = os.path.join(folder, name)
        if os.path.isfile(full) and _looks_like_materialized_movie_placeholder_path(full):
            found.append(os.path.abspath(full))
    return found


def _episode_season_context(episode: Any, season: Any, series: Any) -> tuple[str, int, int] | None:
    canonical = episode_placeholder_path(episode, season, series)
    canonical_abs = normalize_placeholder_path(canonical)
    if not canonical_abs:
        return None
    season_dir = os.path.dirname(canonical_abs)
    season_number = int(getattr(season, "season_number", 0) or 0)
    episode_number = int(getattr(episode, "episode_number", 0) or 0)
    return season_dir, season_number, episode_number


def episode_placeholder_media_on_disk(episode: Any, season: Any, series: Any) -> list[str]:
    ctx = _episode_season_context(episode, season, series)
    if not ctx:
        return []
    season_dir, season_number, episode_number = ctx
    return list_episode_placeholder_media_in_season(
        season_dir,
        season_number=season_number,
        episode_number=episode_number,
    )


def movie_placeholder_media_on_disk(movie: Any) -> list[str]:
    canonical = movie_placeholder_path(movie)
    canonical_abs = normalize_placeholder_path(canonical)
    if not canonical_abs:
        return []
    folder = os.path.dirname(canonical_abs)
    return list_movie_placeholder_media_in_folder(folder)


def episode_placeholder_path_obsolete_due(episode: Any, season: Any, series: Any) -> bool:
    """True when tracked or on-disk placeholder paths no longer match canonical naming."""
    if bool(getattr(episode, "has_file", False)) or bool(getattr(episode, "is_deleted", False)):
        return False
    if bool(getattr(series, "is_deleted", False)):
        return False
    expected = normalize_placeholder_path(episode_placeholder_path(episode, season, series))
    stored = normalize_placeholder_path(getattr(episode, "placeholder_filepath", None))
    if stored and expected and stored != expected:
        return True
    if not (stored or bool(getattr(episode, "has_placeholder", False))):
        # DB does not believe a placeholder exists: skip the directory scan on full passes.
        return False
    on_disk = episode_placeholder_media_on_disk(episode, season, series)
    if not on_disk:
        return False
    if len(on_disk) > 1:
        return True
    only = normalize_placeholder_path(on_disk[0])
    return bool(expected and only and only != expected)


def movie_placeholder_path_obsolete_due(movie: Any) -> bool:
    if bool(getattr(movie, "has_file", False)) or bool(getattr(movie, "is_deleted", False)):
        return False
    expected = normalize_placeholder_path(movie_placeholder_path(movie))
    stored = normalize_placeholder_path(getattr(movie, "placeholder_filepath", None))
    if stored and expected and stored != expected:
        return True
    if not (stored or bool(getattr(movie, "has_placeholder", False))):
        return False
    on_disk = movie_placeholder_media_on_disk(movie)
    if not on_disk:
        return False
    if len(on_disk) > 1:
        return True
    only = normalize_placeholder_path(on_disk[0])
    return bool(expected and only and only != expected)


def resolve_episode_placeholder_presence(episode: Any, season: Any, series: Any) -> tuple[bool, str | None]:
    """Filesystem truth for DB flags without clearing a superseded tracked path prematurely."""
    expected = normalize_placeholder_path(episode_placeholder_path(episode, season, series))
    prior = normalize_placeholder_path(getattr(episode, "placeholder_filepath", None))
    exists_expected = bool(expected and os.path.isfile(expected))
    exists_prior = bool(prior and os.path.isfile(prior))

    if placeholder_paths_differ(prior, expected):
        if exists_prior:
            return True, prior
        if exists_expected:
            return True, expected
        on_disk = episode_placeholder_media_on_disk(episode, season, series)
        if on_disk:
            return True, normalize_placeholder_path(on_disk[0])
        return False, None

    if exists_expected:
        return True, expected
    if exists_prior:
        return True, prior
    on_disk = episode_placeholder_media_on_disk(episode, season, series)
    if on_disk:
        return True, normalize_placeholder_path(on_disk[0])
    return False, None


def resolve_movie_placeholder_presence(movie: Any) -> tuple[bool, str | None]:
    expected = normalize_placeholder_path(movie_placeholder_path(movie))
    prior = normalize_placeholder_path(getattr(movie, "placeholder_filepath", None))
    exists_expected = bool(expected and os.path.isfile(expected))
    exists_prior = bool(prior and os.path.isfile(prior))

    if placeholder_paths_differ(prior, expected):
        if exists_prior:
            return True, prior
        if exists_expected:
            return True, expected
        on_disk = movie_placeholder_media_on_disk(movie)
        if on_disk:
            return True, normalize_placeholder_path(on_disk[0])
        return False, None

    if exists_expected:
        return True, expected
    if exists_prior:
        return True, prior
    on_disk = movie_placeholder_media_on_disk(movie)
    if on_disk:
        return True, normalize_placeholder_path(on_disk[0])
    return False, None


def collect_episode_placeholder_cleanup_paths(
    episode: Any,
    season: Any,
    series: Any,
    candidate_paths: list[str | None],
) -> list[str]:
    """Merge tracked paths with every materialized placeholder media file for this episode."""
    merged: list[str] = []
    seen: set[str] = set()

    def add(path: str | None) -> None:
        normalized = normalize_placeholder_path(path)
        if normalized and normalized not in seen:
            seen.add(normalized)
            merged.append(normalized)

    for path in candidate_paths:
        add(path)
    for path in episode_placeholder_media_on_disk(episode, season, series):
        add(path)
    return merged


def collect_movie_placeholder_cleanup_paths(
    movie: Any,
    candidate_paths: list[str | None],
) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()

    def add(path: str | None) -> None:
        normalized = normalize_placeholder_path(path)
        if normalized and normalized not in seen:
            seen.add(normalized)
            merged.append(normalized)

    for path in candidate_paths:
        add(path)
    for path in movie_placeholder_media_on_disk(movie):
        add(path)
    return merged