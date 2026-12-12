from __future__ import annotations

import os
import re
import shutil
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from core.logger import logger
from services.placeholder_poster_art import remove_placeholder_art_in_dir, remove_season_poster_art_in_series_folder
from services.placeholders import remove_nfo_sidecar, remove_placeholder_file
from services.postgres.db import get_session
from services.postgres.models import Episode, Placeholder, Season
from services.source_of_truth.arr_share_guard import (
	active_sibling_series_exists,
	configured_instance_keys,
	filter_episode_disk_cleanup_paths,
	protect_shared_placeholder_disk_paths,
)
from services.source_of_truth.filesystem import (
	is_path_under_configured_roots,
	is_path_under_movie_library_roots,
	is_path_under_tv_library_roots,
)
from services.media_servers.refresh import refresh_selected_sections


def _unique_paths(candidate_paths: list[str]) -> list[str]:
	seen: set[str] = set()
	ordered: list[str] = []
	for path in candidate_paths:
		if not path:
			continue
		normalized = os.path.abspath(path)
		if normalized in seen:
			continue
		seen.add(normalized)
		ordered.append(normalized)
	return ordered


def _nearest_existing_dir(path: str | None) -> str | None:
	if not path:
		return None
	current = os.path.abspath(path)
	while True:
		if os.path.isdir(current):
			return current
		parent = os.path.dirname(current)
		if parent == current:
			return None
		current = parent


def _remove_dir_if_empty(path: str | None) -> bool:
	if not path or not os.path.isdir(path):
		return False
	if os.listdir(path):
		return False
	os.rmdir(path)
	return True


def _remove_series_nfo(series_folder: str | None) -> bool:
	if not series_folder:
		return False
	nfo_path = os.path.join(series_folder, "tvshow.nfo")
	if not os.path.isfile(nfo_path):
		return False
	os.remove(nfo_path)
	return True


def _prune_empty_tree(root_dir: str | None) -> int:
	if not root_dir or not os.path.isdir(root_dir):
		return 0
	deleted = 0
	for dirpath, _, _ in os.walk(root_dir, topdown=False):
		if _remove_dir_if_empty(dirpath):
			deleted += 1
	return deleted


def _series_has_active_episode_placeholders(session, *, series_id: int) -> bool:
	from services.source_of_truth.tv_density import PLACEHOLDER_KIND_SERIES_STUB, PLACEHOLDER_KIND_SEASON_STUB

	ep_count = (
		session.query(Placeholder.id)
		.join(Episode, Placeholder.episode_id == Episode.id)
		.join(Season, Episode.season_id == Season.id)
		.filter(Season.series_id == int(series_id))
		.filter(Placeholder.has_placeholder == True)  # noqa: E712
		.count()
	)
	if ep_count:
		return True
	stub_count = (
		session.query(Placeholder.id)
		.filter(
			Placeholder.series_id == int(series_id),
			Placeholder.placeholder_kind.in_([PLACEHOLDER_KIND_SERIES_STUB, PLACEHOLDER_KIND_SEASON_STUB]),
			Placeholder.has_placeholder == True,  # noqa: E712
			Placeholder.episode_id.is_(None),
		)
		.count()
	)
	return bool(stub_count)


def prepare_episode_placeholder_cleanup(
	session,
	*,
	series: Any,
	candidate_paths: list[str],
) -> tuple[list[str], bool]:
	"""Resolve path filters + sibling guards while a session is open.

	Callers should commit/close, then pass the result into
	``cleanup_episode_placeholder_files`` via ``paths_prefiltered`` /
	``series_has_placeholders`` with ``session=None``.
	"""
	paths = filter_episode_disk_cleanup_paths(
		session, series=series, paths=_unique_paths(candidate_paths)
	)
	series_has_placeholders = _series_has_active_episode_placeholders(
		session, series_id=int(series.id)
	)
	allowed_son = configured_instance_keys("sonarr")
	tvdbid = int(getattr(series, "tvdbid", 0) or 0)
	if protect_shared_placeholder_disk_paths("sonarr") and allowed_son and tvdbid:
		if active_sibling_series_exists(
			session,
			exclude_series_id=int(series.id),
			tvdbid=tvdbid,
			allowed_instance_keys=allowed_son,
		):
			series_has_placeholders = True
	return paths, bool(series_has_placeholders)


def _derive_series_folder(series: Any, season: Any, candidate_paths: list[str]) -> str | None:
	series_folder = getattr(series, "placeholder_folder", None)
	if series_folder:
		return os.path.abspath(series_folder)
	season_folder = getattr(season, "placeholder_folder", None)
	if season_folder:
		return os.path.dirname(os.path.abspath(season_folder))
	for path in _unique_paths(candidate_paths):
		season_folder = os.path.dirname(path)
		if season_folder:
			return os.path.dirname(season_folder)
	return None


def finalize_deferred_movie_folder_deletes(folders: list[str] | set[str] | tuple[str, ...] | None) -> int:
	"""Remove empty movie title folders after Plex has refreshed + emptied trash."""
	deleted = 0
	seen: set[str] = set()
	for folder in folders or []:
		text = str(folder or "").strip()
		if not text:
			continue
		abs_folder = os.path.abspath(text)
		if abs_folder in seen:
			continue
		seen.add(abs_folder)
		if _remove_dir_if_empty(abs_folder):
			deleted += 1
	return deleted


def cleanup_movie_placeholder_files(
	*,
	candidate_paths: list[str],
	defer_empty_folder_delete: bool = False,
) -> dict[str, Any]:
	"""Remove movie placeholder media files.

	When ``defer_empty_folder_delete`` is True (event-scoped retire), keep the
	title folder so Plex can path-refresh it (same pattern as series), empty
	trash, then callers remove the folder via
	:func:`finalize_deferred_movie_folder_deletes`.

	When False (e.g. full sync), remove empty title folders immediately and
	refresh the nearest still-existing ancestor.
	"""
	deleted_any = False
	nfo_deleted_any = False
	directories_deleted = 0
	refresh_paths: set[str] = set()
	deferred_folder_deletes: set[str] = set()
	paths = _unique_paths(candidate_paths)

	for path in paths:
		deleted_any = remove_placeholder_file(path) or deleted_any
		nfo_deleted_any = remove_nfo_sidecar(path) or nfo_deleted_any
		remove_placeholder_art_in_dir(os.path.dirname(path))

	for path in paths:
		movie_folder = os.path.dirname(path)
		if not movie_folder:
			continue
		abs_folder = os.path.abspath(movie_folder)
		if defer_empty_folder_delete:
			# Keep the title folder for path-scoped Plex refresh (series-style).
			if os.path.isdir(abs_folder):
				refresh_paths.add(abs_folder)
				deferred_folder_deletes.add(abs_folder)
			else:
				refresh_path = _nearest_existing_dir(abs_folder)
				if refresh_path:
					refresh_paths.add(refresh_path)
			continue

		if _remove_dir_if_empty(abs_folder):
			directories_deleted += 1
		refresh_path = _nearest_existing_dir(abs_folder)
		if refresh_path:
			refresh_paths.add(refresh_path)

	return {
		"deleted": deleted_any,
		"nfo_deleted": nfo_deleted_any,
		"directories_deleted": directories_deleted,
		"series_nfo_deleted": False,
		"refresh_paths": sorted(refresh_paths),
		"deferred_folder_deletes": sorted(deferred_folder_deletes),
	}


def cleanup_episode_placeholder_files(
	session,
	*,
	season: Any,
	series: Any,
	candidate_paths: list[str],
	paths_prefiltered: list[str] | None = None,
	series_has_placeholders: bool | None = None,
) -> dict[str, Any]:
	"""Remove episode placeholder files.

	Prefer resolving path filters + sibling guards with a short session, then
	calling again with ``paths_prefiltered`` / ``series_has_placeholders`` and
	``session=None`` so FS does not hold a pooled connection.
	"""
	deleted_any = False
	nfo_deleted_any = False
	series_nfo_deleted = False
	directories_deleted = 0
	refresh_paths: set[str] = set()
	if paths_prefiltered is not None:
		paths = _unique_paths(paths_prefiltered)
	else:
		paths = _unique_paths(candidate_paths)
		if session is None:
			raise ValueError("cleanup_episode_placeholder_files requires session or paths_prefiltered")
		paths = filter_episode_disk_cleanup_paths(session, series=series, paths=paths)

	for path in paths:
		deleted_any = remove_placeholder_file(path) or deleted_any
		nfo_deleted_any = remove_nfo_sidecar(path) or nfo_deleted_any
		remove_placeholder_art_in_dir(os.path.dirname(path), media_path=path)

	season_folders = {os.path.dirname(path) for path in paths if path}
	candidate_series_folders = {
		os.path.dirname(folder)
		for folder in season_folders
		if folder and os.path.dirname(folder)
	}
	series_folder = _derive_series_folder(series, season, paths)
	if series_folder:
		candidate_series_folders.add(series_folder)
	if series_has_placeholders is None:
		if session is None:
			raise ValueError("cleanup_episode_placeholder_files requires session or series_has_placeholders")
		series_has_placeholders = _series_has_active_episode_placeholders(session, series_id=int(series.id))
		allowed_son = configured_instance_keys("sonarr")
		tvdbid = int(getattr(series, "tvdbid", 0) or 0)
		if protect_shared_placeholder_disk_paths("sonarr") and allowed_son and tvdbid:
			if active_sibling_series_exists(
				session,
				exclude_series_id=int(series.id),
				tvdbid=tvdbid,
				allowed_instance_keys=allowed_son,
			):
				series_has_placeholders = True

	if not series_has_placeholders:
		for folder in sorted(candidate_series_folders):
			series_nfo_deleted = _remove_series_nfo(folder) or series_nfo_deleted
			remove_placeholder_art_in_dir(folder, series_folder=folder)
			remove_season_poster_art_in_series_folder(folder)
			directories_deleted += _prune_empty_tree(folder)
			refresh_path = _nearest_existing_dir(folder)
			if refresh_path:
				refresh_paths.add(refresh_path)
	else:
		for season_folder in season_folders:
			if _remove_dir_if_empty(season_folder):
				directories_deleted += 1
			refresh_path = _nearest_existing_dir(season_folder)
			if refresh_path:
				refresh_paths.add(refresh_path)

	return {
		"deleted": deleted_any,
		"nfo_deleted": nfo_deleted_any,
		"directories_deleted": directories_deleted,
		"series_nfo_deleted": series_nfo_deleted,
		"refresh_paths": sorted(refresh_paths),
	}


def _tree_dir_count(root_dir: str | None) -> int:
	if not root_dir or not os.path.isdir(root_dir):
		return 0
	count = 0
	for _, dirs, _ in os.walk(root_dir):
		count += len(dirs)
	return count


def _is_safe_placeholder_series_tree(folder: str | None) -> bool:
	"""True when every non-sidecar file in ``folder`` looks like a materialized TV placeholder."""
	if not folder or not os.path.isdir(folder):
		return False
	for _, _, files in os.walk(folder):
		for name in files:
			base = str(name or "").strip()
			if not base:
				continue
			if base.lower() == "tvshow.nfo":
				continue
			_, ext = os.path.splitext(base.lower())
			if ext in {".nfo", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".tbn", ".srt", ".sub", ".idx", ".txt"}:
				continue
			if not _looks_like_materialized_tv_placeholder_filename(base):
				return False
	return True


def cleanup_deleted_series_placeholder_files(
	session,
	*,
	series: Any,
	candidate_paths: list[str],
	paths_prefiltered: list[str] | None = None,
) -> dict[str, Any]:
	"""Bulk cleanup for a deleted series.

	When the derived series folder is entirely placeholder-shaped, remove the whole tree first
	(fast path), then only handle candidate paths that live outside that tree. Otherwise keep
	the conservative per-file pass, then attempt the same whole-tree delete as a second step.

	Prefer filtering paths with a short session, then call with ``paths_prefiltered`` and
	``session=None`` so FS does not hold a pooled connection.
	"""
	files_deleted = 0
	nfos_deleted = 0
	series_nfo_deleted = False
	directories_deleted = 0
	refresh_paths: set[str] = set()
	if paths_prefiltered is not None:
		paths = _unique_paths(paths_prefiltered)
	else:
		if session is None:
			raise ValueError("cleanup_deleted_series_placeholder_files requires session or paths_prefiltered")
		paths = _unique_paths(candidate_paths)
		paths = filter_episode_disk_cleanup_paths(session, series=series, paths=paths)
	started_mono = time.monotonic()
	series_title = str(getattr(series, "title", "") or "Unknown Series")
	logger.info(
		f"Series tombstone cleanup started: series={series_title!r} candidate_paths={len(paths)}",
		extra={"emoji_type": "info"},
	)

	series_folder = _derive_series_folder(series, None, paths)
	tree_removed = False
	if series_folder:
		series_folder_abs = os.path.abspath(series_folder)
		if (
			is_path_under_tv_library_roots(series_folder_abs)
			and os.path.isdir(series_folder_abs)
			and _is_safe_placeholder_series_tree(series_folder_abs)
		):
			try:
				file_tally = 0
				for _, _, fnames in os.walk(series_folder_abs):
					file_tally += len(fnames)
				logger.info(
					f"Series tombstone cleanup removing folder tree (fast path): series={series_title!r} "
					f"folder={series_folder_abs!r}",
					extra={"emoji_type": "info"},
				)
				shutil.rmtree(series_folder_abs)
				files_deleted += int(file_tally)
				directories_deleted += int(_tree_dir_count(series_folder_abs) + 1)
				tree_removed = True
				refresh_path = _nearest_existing_dir(os.path.dirname(series_folder_abs))
				if refresh_path:
					refresh_paths.add(refresh_path)
			except Exception:
				tree_removed = False

	prefix = (os.path.abspath(series_folder) + os.sep) if tree_removed and series_folder else None

	for idx, path in enumerate(paths, start=1):
		if prefix:
			try:
				if os.path.abspath(path).startswith(prefix):
					continue
			except Exception:
				pass
		if remove_placeholder_file(path):
			files_deleted += 1
		if remove_nfo_sidecar(path):
			nfos_deleted += 1
		if idx % 500 == 0:
			elapsed = time.monotonic() - started_mono
			logger.info(
				"Series tombstone cleanup progress: "
				f"series={series_title!r} processed={idx}/{len(paths)} "
				f"files_deleted={files_deleted} elapsed_s={elapsed:.1f}",
				extra={"emoji_type": "info"},
			)

	if not tree_removed and series_folder:
		series_folder_resolved = os.path.abspath(series_folder)
		if is_path_under_tv_library_roots(series_folder_resolved) and os.path.isdir(series_folder_resolved):
			if _is_safe_placeholder_series_tree(series_folder_resolved):
				dir_count = _tree_dir_count(series_folder_resolved)
				try:
					logger.info(
						f"Series tombstone cleanup removing folder tree: series={series_title!r} folder={series_folder_resolved!r}",
						extra={"emoji_type": "info"},
					)
					shutil.rmtree(series_folder_resolved)
					directories_deleted += int(dir_count + 1)
				except Exception:
					# Fallback to conservative prune when a full-tree delete fails.
					series_nfo_deleted = _remove_series_nfo(series_folder_resolved) or series_nfo_deleted
					directories_deleted += _prune_empty_tree(series_folder_resolved)
			else:
				series_nfo_deleted = _remove_series_nfo(series_folder_resolved) or series_nfo_deleted
				directories_deleted += _prune_empty_tree(series_folder_resolved)
			refresh_path = _nearest_existing_dir(os.path.dirname(series_folder_resolved))
			if refresh_path:
				refresh_paths.add(refresh_path)

	elapsed = time.monotonic() - started_mono
	logger.info(
		f"Series tombstone cleanup complete: series={series_title!r} "
		f"files_deleted={files_deleted} nfos_deleted={nfos_deleted} "
		f"dirs_deleted={directories_deleted} elapsed_s={elapsed:.1f}",
		extra={"emoji_type": "success"},
	)

	return {
		"deleted": bool(files_deleted),
		"files_deleted": files_deleted,
		"nfo_deleted": bool(nfos_deleted),
		"nfo_deleted_count": nfos_deleted,
		"directories_deleted": directories_deleted,
		"series_nfo_deleted": series_nfo_deleted,
		"refresh_paths": sorted(refresh_paths),
	}


# Title segment is optional (#227): empty titles omit `` - Title`` so names can end at
# ``… - s01e01.mp4`` as well as ``… - s01e01 - Title.mp4``.
_ORPHAN_EPISODE_PLACEHOLDER_NAME_RE = re.compile(
	r" -\s*s\d+e\d+(?:\s*-\s*|\.)",
	re.IGNORECASE,
)


def _looks_like_materialized_tv_placeholder_filename(filename: str) -> bool:
	"""Match episode placeholder filenames we create (``… - s01e01[.mp4| - Title.mp4]``)."""
	return bool(filename and _ORPHAN_EPISODE_PLACEHOLDER_NAME_RE.search(filename))


def _looks_like_materialized_movie_placeholder_path(path: str) -> bool:
	"""Movie placeholders live under a ``{tmdb-…}`` folder."""
	return "{tmdb-" in (path or "")


def _season_parent_is_named_season(folder: str) -> bool:
	base = os.path.basename(folder or "")
	return bool(re.match(r"^Season\s+\d+", base, re.IGNORECASE))


def run_orphan_placeholder_cleanup(
	*,
	grace_seconds: int = 900,
	dry_run: bool = False,
) -> dict[str, Any]:
	"""Remove placeholder files + DB rows with no movie/series/season/episode link.

	Rows must be under configured library roots, older than ``grace_seconds``,
	and match materialized naming (TV: ``… - s01e01`` with optional `` - Title``;
	movies: path contains ``{tmdb-``) so arbitrary user media is not deleted.

	After filesystem cleanup, issues a section refresh when anything was removed.
	"""
	stats: dict[str, Any] = {
		"candidates": 0,
		"removed_rows": 0,
		"removed_files": 0,
		"removed_nfos": 0,
		"skipped_outside_roots": 0,
		"skipped_too_new": 0,
		"skipped_name_guard": 0,
		"directories_deleted": 0,
		"series_nfo_deleted": 0,
		"prune_errors": 0,
		"row_errors": 0,
		"dry_run": dry_run,
	}
	cutoff = datetime.now(timezone.utc) - timedelta(seconds=max(0, int(grace_seconds)))
	session = get_session()
	touched_tv = False
	touched_movie = False
	deleted_tv_paths: list[str] = []
	deleted_movie_paths: list[str] = []
	series_folders_to_prune: set[str] = set()
	movie_folders_to_prune: set[str] = set()

	try:
		q = (
			session.query(Placeholder)
			.filter(Placeholder.has_placeholder == True)  # noqa: E712
			.filter(Placeholder.movie_id.is_(None))
			.filter(Placeholder.series_id.is_(None))
			.filter(Placeholder.season_id.is_(None))
			.filter(Placeholder.episode_id.is_(None))
			.filter(Placeholder.path.isnot(None))
		)
		candidates = [row for row in q.all() if str(getattr(row, "path", "") or "").strip()]
		stats["candidates"] = len(candidates)

		# Plan under a short read; do not hold the txn across FS deletes.
		planned: list[dict[str, Any]] = []
		for row in candidates:
			path = str(row.path or "").strip()
			try:
				if not is_path_under_configured_roots(path):
					stats["skipped_outside_roots"] += 1
					continue

				created = getattr(row, "created_at", None)
				if created is not None:
					ts = created
					if getattr(ts, "tzinfo", None) is None:
						ts = ts.replace(tzinfo=timezone.utc)
					if ts > cutoff:
						stats["skipped_too_new"] += 1
						continue

				base = os.path.basename(path)
				tv_ok = is_path_under_tv_library_roots(path) and _looks_like_materialized_tv_placeholder_filename(base)
				movie_ok = is_path_under_movie_library_roots(path) and _looks_like_materialized_movie_placeholder_path(path)
				if not tv_ok and not movie_ok:
					stats["skipped_name_guard"] += 1
					continue

				if dry_run:
					stats["removed_rows"] += 1
					continue

				planned.append(
					{
						"id": int(row.id),
						"path": path,
						"tv_ok": bool(tv_ok),
						"movie_ok": bool(movie_ok),
					}
				)
			except Exception as exc:
				stats["row_errors"] += 1
				logger.warning(
					f"Orphan placeholder cleanup plan failed for id={getattr(row, 'id', None)} path={path!r}: {exc}",
					extra={"emoji_type": "warning"},
				)

		session.commit()
		session.close()
		session = None

		# Delete catalog rows before FS so a failed/cancelled FS pass cannot leave
		# has_placeholder=True rows pointing at already-removed files.
		to_delete_ids = [int(item["id"]) for item in planned if item.get("id") is not None]
		session = get_session()
		if to_delete_ids:
			rows = session.query(Placeholder).filter(Placeholder.id.in_(to_delete_ids)).all()
			for row in rows:
				session.delete(row)
				stats["removed_rows"] += 1
		session.commit()
		session.close()
		session = None

		for item in planned:
			path = str(item.get("path") or "")
			row_id = int(item["id"])
			try:
				had_media = os.path.isfile(path)
				if had_media:
					remove_placeholder_file(path)
				if remove_nfo_sidecar(path):
					stats["removed_nfos"] += 1
				if os.path.isfile(path):
					stats["row_errors"] += 1
					logger.warning(
						f"Orphan placeholder cleanup could not remove file after row delete "
						f"id={row_id} path={path!r}",
						extra={"emoji_type": "warning"},
					)
					continue

				if had_media:
					stats["removed_files"] += 1

				if item.get("tv_ok"):
					touched_tv = True
					deleted_tv_paths.append(path)
					season_folder = os.path.dirname(path)
					if _season_parent_is_named_season(season_folder):
						sf = os.path.dirname(season_folder)
						if sf:
							series_folders_to_prune.add(os.path.abspath(sf))
				else:
					touched_movie = True
					deleted_movie_paths.append(path)
					mf = os.path.dirname(path)
					if mf:
						movie_folders_to_prune.add(os.path.abspath(mf))
			except Exception as exc:
				stats["row_errors"] += 1
				logger.warning(
					f"Orphan placeholder cleanup FS failed for id={row_id} path={path!r}: {exc}",
					extra={"emoji_type": "warning"},
				)

		# Folder emptiness checks need a short session; release before prune FS.
		session = get_session()
		series_folders_empty: list[str] = []
		for folder in sorted(series_folders_to_prune):
			try:
				norm = folder.replace("\\", "/").rstrip("/")
				like_lit = f"{norm}/%"
				remaining = (
					session.query(Placeholder.id)
					.filter(Placeholder.has_placeholder == True)  # noqa: E712
					.filter(Placeholder.path.isnot(None))
					.filter(Placeholder.path.like(like_lit))
					.first()
				)
				if remaining:
					continue
				series_folders_empty.append(folder)
			except Exception as exc:
				stats["prune_errors"] += 1
				logger.warning(
					f"Orphan placeholder series-folder prune check failed for {folder!r}: {exc}",
					extra={"emoji_type": "warning"},
				)

		movie_folders_empty = sorted(movie_folders_to_prune)
		session.commit()
		session.close()
		session = None

		for folder in series_folders_empty:
			try:
				if _remove_series_nfo(folder):
					stats["series_nfo_deleted"] += 1
				stats["directories_deleted"] += int(_prune_empty_tree(folder))
			except Exception as exc:
				stats["prune_errors"] += 1
				logger.warning(
					f"Orphan placeholder series-folder prune failed for {folder!r}: {exc}",
					extra={"emoji_type": "warning"},
				)

		for folder in movie_folders_empty:
			try:
				if _remove_dir_if_empty(folder):
					stats["directories_deleted"] += 1
			except Exception as exc:
				stats["prune_errors"] += 1
				logger.warning(
					f"Orphan placeholder movie-folder prune failed for {folder!r}: {exc}",
					extra={"emoji_type": "warning"},
				)

		if not dry_run and (touched_tv or touched_movie):
			try:
				refresh_selected_sections(
					touched_movie,
					touched_tv,
					include_plex=True,
					include_jellyfin=True,
					include_emby=True,
					bypass_suppression=True,
				)
			except Exception as exc:
				logger.warning(
					f"Orphan placeholder cleanup: library refresh failed: {exc}",
					extra={"emoji_type": "warning"},
				)

		logger.info(f"Orphan placeholder cleanup complete: {stats}", extra={"emoji_type": "success"})
		return stats
	except Exception:
		if session is not None:
			session.rollback()
		raise
	finally:
		if session is not None:
			session.close()