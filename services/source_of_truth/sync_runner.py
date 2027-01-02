from services.app_timezone import local_today
import os
import re
import time
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Tuple

from sqlalchemy import and_, or_

from core.config import settings
from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import Episode, Movie, Season, Series
from services.source_of_truth.arr_api import (
    fetch_radarr_movie,
    fetch_radarr_movies,
    fetch_sonarr_episodefile,
    fetch_sonarr_episodes,
    fetch_sonarr_series,
    fetch_sonarr_series_item,
    fetch_sonarr_episode_item,
)
from services.source_of_truth.phase_metrics import log_phase_boundary


def _extract_year(value, fallback: int = 0) -> int:
    if value is None:
        return fallback
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if len(text) >= 4 and text[:4].isdigit():
        return int(text[:4])
    return fallback


def _extract_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).date()
    except Exception:
        pass
    try:
        return datetime.strptime(text[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def _extract_quality_name(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, dict):
        nested = value.get('quality')
        if isinstance(nested, dict):
            if nested.get('name'):
                return str(nested.get('name'))
            if nested.get('title'):
                return str(nested.get('title'))
        if value.get('name'):
            return str(value.get('name'))
        if value.get('title'):
            return str(value.get('title'))
    return None


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _extract_image_url(entry: Dict, cover_types: tuple[str, ...]) -> str | None:
    normalized_cover_types = {str(ct or '').strip().lower() for ct in cover_types}

    # Some ARR payloads expose artwork as top-level convenience fields.
    if {'fanart', 'background', 'backdrop'} & normalized_cover_types:
        top_fanart = entry.get('remoteFanart') or entry.get('fanart') or entry.get('backdrop')
        if top_fanart:
            return str(top_fanart)
    if 'banner' in normalized_cover_types:
        top_banner = entry.get('remoteBanner') or entry.get('banner')
        if top_banner:
            return str(top_banner)

    images = entry.get('images') or []
    for img in images:
        if not isinstance(img, dict):
            continue
        cover_type = str(img.get('coverType') or '').strip().lower()
        if cover_type in normalized_cover_types:
            url = img.get('remoteUrl') or img.get('url')
            if url:
                return str(url)
    return None


def _fill_missing_movie_art(fields: Dict, movie_entry: Dict, base_url: str, api_key: str) -> Dict:
    if fields.get('remote_poster') and fields.get('remote_fanart'):
        return fields
    movie_id = movie_entry.get('id')
    if not movie_id:
        return fields
    detail_entry = fetch_radarr_movie(int(movie_id), base_url, api_key, bypass_cache=True)
    if not isinstance(detail_entry, dict):
        return fields

    if not fields.get('remote_poster'):
        fields['remote_poster'] = _extract_poster_url(detail_entry)
    if not fields.get('remote_fanart'):
        fields['remote_fanart'] = _extract_image_url(detail_entry, ('fanart', 'background', 'backdrop'))
    if isinstance(fields.get('radarr_payload_raw'), dict):
        fields['radarr_payload_raw'] = detail_entry
    return fields


def _fill_missing_series_art(fields: Dict, series_entry: Dict, base_url: str, api_key: str) -> Dict:
    has_backdrop_like = bool(fields.get('remote_fanart') or fields.get('remote_banner'))
    if fields.get('remote_poster') and has_backdrop_like:
        return fields
    series_id = series_entry.get('id')
    if not series_id:
        return fields
    detail_entry = fetch_sonarr_series_item(int(series_id), base_url, api_key, bypass_cache=True)
    if not isinstance(detail_entry, dict):
        return fields

    if not fields.get('remote_poster'):
        fields['remote_poster'] = _extract_poster_url(detail_entry)
    if not fields.get('remote_fanart'):
        fields['remote_fanart'] = _extract_image_url(detail_entry, ('fanart', 'background', 'backdrop'))
    if not fields.get('remote_banner'):
        fields['remote_banner'] = _extract_image_url(detail_entry, ('banner',))
    if isinstance(fields.get('sonarr_payload_raw'), dict):
        fields['sonarr_payload_raw'] = detail_entry
    return fields


def _episode_detail_fetches_enabled() -> bool:
    """Per-id still/file GETs only help episode-density thumbs and rare path backfill."""
    from services.source_of_truth.tv_density import density_uses_episode_files

    return density_uses_episode_files()


def _bump_sync_counter(stats: Dict | None, key: str) -> None:
    if stats is None:
        return
    stats[key] = int(stats.get(key) or 0) + 1


def _resolve_episode_file_payload(
    entry: Dict,
    base_url: str,
    api_key: str,
    *,
    allow_file_detail: bool | None = None,
    stats: Dict | None = None,
) -> Dict:
    ep_file = entry.get('episodeFile') or {}
    if isinstance(ep_file, dict) and ep_file.get('path'):
        return ep_file

    # Sonarr may return episodeFileId without embedding episodeFile on /episode.
    episode_file_id = entry.get('episodeFileId')
    if not episode_file_id:
        return ep_file if isinstance(ep_file, dict) else {}

    enabled = _episode_detail_fetches_enabled() if allow_file_detail is None else bool(allow_file_detail)
    if not enabled:
        _bump_sync_counter(stats, 'episode_file_detail_skipped')
        return ep_file if isinstance(ep_file, dict) else {}

    fetched = fetch_sonarr_episodefile(int(episode_file_id), base_url, api_key)
    if isinstance(fetched, dict):
        _bump_sync_counter(stats, 'episode_file_detail_fetched')
        return fetched
    return ep_file if isinstance(ep_file, dict) else {}


def _resolve_episode_sync_payload(
    ep: Dict,
    base_url: str,
    api_key: str,
    *,
    allow_still_detail: bool | None = None,
    stats: Dict | None = None,
) -> Dict:
    """Use bulk /episode rows from fetch_sonarr_episodes (includeImages + includeEpisodeFile).

    Per-id GET is a last resort when still art is missing (older Sonarr or cache miss).
    Under season/series density, skip that GET: thumbs are unused and ``has_file`` /
    air dates already come from the bulk row.
    Episode file paths are resolved in _resolve_episode_file_payload (embedded object or /episodefile).
    """
    if not isinstance(ep, dict):
        return ep
    if _extract_image_url(ep, ('screenshot', 'still', 'cover')):
        return ep
    enabled = _episode_detail_fetches_enabled() if allow_still_detail is None else bool(allow_still_detail)
    if not enabled:
        _bump_sync_counter(stats, 'episode_still_detail_skipped')
        return ep
    sonarr_ep_id = ep.get('id')
    if sonarr_ep_id:
        detailed = fetch_sonarr_episode_item(int(sonarr_ep_id), url=base_url, api_key=api_key)
        if isinstance(detailed, dict):
            _bump_sync_counter(stats, 'episode_still_detail_fetched')
            return detailed
    return ep


def _derive_movie_arr_status(entry: Dict) -> str | None:
    """Derive a coarse ARR availability/download status from Radarr payload fields.

    Radarr's movie.status field = release lifecycle: tba / announced / inCinemas / released / deleted.
    The UI states 'Missing' / 'Downloaded' are derived from monitored + hasFile + status.
    This captures that derivation during sync so we have it without a separate queue call.

    Values: 'downloaded' | 'missing' | 'unmonitored' | 'unreleased' | 'announced' | None
    Deliberately kept separate from radarr_release_status (lifecycle) and placeholder_status
    (our own placeholder tracking system).
    """
    has_file = bool(entry.get('hasFile') or (entry.get('movieFile') or {}).get('path'))
    if has_file:
        return 'downloaded'
    monitored = bool(entry.get('monitored'))
    if not monitored:
        return 'unmonitored'
    release_status = str(entry.get('status') or '').lower()
    if release_status == 'released':
        return 'missing'
    if release_status in ('announced', 'tba'):
        return 'announced'
    if release_status == 'incinemas':
        return 'unreleased'
    return None


def _derive_episode_arr_status(entry: Dict, episode_file: Dict) -> str | None:
    """Derive a coarse ARR availability/download status for a Sonarr episode.

    Sonarr series.status = continuing / ended / upcoming / deleted (series lifecycle).
    Episode-level 'missing' / 'downloaded' are computed from hasFile + monitored + airDate.

    Values: 'downloaded' | 'missing' | 'unaired' | 'unmonitored' | None
    Distinct from the series-level sonarr_status and placeholder_status.
    """
    has_file = bool(entry.get('hasFile') or (episode_file or {}).get('path'))
    if has_file:
        return 'downloaded'
    monitored = bool(entry.get('monitored'))
    if not monitored:
        return 'unmonitored'
    air_dt = _extract_date(entry.get('airDate') or entry.get('airDateUtc'))
    if air_dt is None:
        return None
    if air_dt > local_today():
        return 'unaired'
    return 'missing'


def _sanitize_name(value: str | None) -> str:
    from services.media_filenames import sanitize_media_name

    return sanitize_media_name(value)


def _movie_library_root(*, instance_key: str | None = None) -> str:
    from services.library_destinations import dest_folder_for_instance

    key = str(instance_key or "").strip().lower() or None
    if not key:
        ranked = settings.ranked_arr_instance("radarr", 0)
        key = str(ranked.get("instance_key") or "").strip().lower() if ranked else None
    return dest_folder_for_instance(arr_type="radarr", instance_key=key, arr_path=None)


def _tv_library_root(*, instance_key: str | None = None) -> str:
    from services.library_destinations import dest_folder_for_instance

    key = str(instance_key or "").strip().lower() or None
    if not key:
        ranked = settings.ranked_arr_instance("sonarr", 0)
        key = str(ranked.get("instance_key") or "").strip().lower() if ranked else None
    return dest_folder_for_instance(arr_type="sonarr", instance_key=key, arr_path=None)


def _default_instance_key(content_type: str) -> str:
    """First ranked instance key for the given content type."""
    arr_type = 'radarr' if content_type == 'movie' else 'sonarr'
    item = settings.ranked_arr_instance(arr_type, 0)
    if item:
        key = str(item.get('instance_key', '')).strip().lower()
        if key:
            return key
    raise ValueError(f"No {arr_type} instances configured for default key generation")


def _resolve_instance_identity(arr_type: str, instance_key: str | None) -> tuple[str, str]:
    """Resolve canonical instance_id + webhook instance_key for persisted rows."""
    normalized_type = str(arr_type or '').strip().lower()
    normalized_key = str(instance_key or '').strip().lower()
    item = None
    if normalized_key:
        item = settings.resolve_arr_instance(normalized_type, instance_key=normalized_key)
    if not item:
        item = settings.ranked_arr_instance(normalized_type, 0)
    if not item:
        fallback_key = normalized_key or _default_instance_key('movie' if normalized_type == 'radarr' else 'series')
        return f"{normalized_type}:{fallback_key}", fallback_key
    resolved_key = str(item.get('instance_key') or normalized_key).strip().lower()
    resolved_id = str(item.get('instance_id') or '').strip().lower() or f"{normalized_type}:{resolved_key}"
    return resolved_id, resolved_key


def _movie_folder_name(title: str, year: int, tmdbid: int) -> str:
    from services.media_filenames import movie_folder_segment

    return movie_folder_segment(title, year, tmdbid)


def _season_poster_url_from_series_entry(series_entry: Dict, season_number: int) -> str | None:
    """Read per-season poster URL from Sonarr series payload (requires includeSeasonImages)."""
    if not isinstance(series_entry, dict):
        return None
    target = int(season_number)
    for item in series_entry.get('seasons') or []:
        if not isinstance(item, dict):
            continue
        try:
            if int(item.get('seasonNumber')) != target:
                continue
        except (TypeError, ValueError):
            continue
        url = _extract_poster_url(item)
        if url:
            return url
    return None


def _apply_season_remote_posters(
    season_rows_by_number: Dict[int, Season],
    series_entry: Dict,
    *,
    session=None,
    series_row: Any = None,
) -> None:
    poster_changed = False
    for season_number, season_row in season_rows_by_number.items():
        url = _season_poster_url_from_series_entry(series_entry, season_number)
        if not url:
            continue
        old = str(getattr(season_row, "remote_poster", "") or "").strip()
        new = str(url).strip()
        if old != new:
            season_row.remote_poster = new
            poster_changed = True
    if poster_changed and session is not None and series_row is not None:
        from services.overlay_metadata_recheck import mark_overlay_recheck_for_series

        mark_overlay_recheck_for_series(session, series_row)


def _extract_poster_url(entry: Dict) -> str | None:
    """Extract poster URL from an ARR entry via fallback chain.

    Priority:
    1. ``remotePoster`` top-level field (Radarr/Sonarr convenience field)
    2. ``images`` array entry with ``coverType == 'poster'``, using ``remoteUrl`` then ``url``
    3. First entry in ``images`` array as last resort
    """
    url = entry.get('remotePoster')
    if url:
        return url
    images = entry.get('images') or []
    for img in images:
        if isinstance(img, dict) and str(img.get('coverType') or '').lower() in ('poster', 'cover'):
            url = img.get('remoteUrl') or img.get('url')
            if url:
                return str(url)
    if images and isinstance(images[0], dict):
        url = images[0].get('remoteUrl') or images[0].get('url')
        if url:
            return url
    return None


def _series_folder_name(title: str, year: int, tvdbid: int) -> str:
    from services.media_filenames import series_folder_segment

    return series_folder_segment(title, year, tvdbid)


def _placeholder_movie_folder(
    entry: Dict,
    *,
    title: str,
    year: int,
    tmdbid: int,
    instance_key: str | None = None,
) -> str:
    from services.library_destinations import dest_folder_for_instance

    arr_path = entry.get("path") or entry.get("folderPath") or entry.get("rootFolderPath") or None
    root = dest_folder_for_instance(
        arr_type="radarr",
        instance_key=instance_key,
        arr_path=arr_path if isinstance(arr_path, str) else None,
    ) or _movie_library_root(instance_key=instance_key)
    folder_name = os.path.basename(arr_path) if arr_path else _movie_folder_name(title, year, tmdbid)
    return os.path.join(root, folder_name)


def _placeholder_series_folder(
    entry: Dict,
    *,
    title: str,
    year: int,
    tvdbid: int,
    instance_key: str | None = None,
) -> str:
    from services.library_destinations import dest_folder_for_instance

    arr_path = entry.get("path") or entry.get("folderPath") or entry.get("rootFolderPath") or None
    root = dest_folder_for_instance(
        arr_type="sonarr",
        instance_key=instance_key,
        arr_path=arr_path if isinstance(arr_path, str) else None,
    ) or _tv_library_root(instance_key=instance_key)
    folder_name = os.path.basename(arr_path) if arr_path else _series_folder_name(title, year, tvdbid)
    return os.path.join(root, folder_name)


def _movie_fields(entry: Dict, instance_key: str) -> Dict:
    movie_file = entry.get('movieFile') or {}
    movie_file_path = movie_file.get('path')
    title = entry.get('title') or 'Unknown'
    year = _extract_year(entry.get('year') or entry.get('inCinemas') or entry.get('physicalRelease'), 0)
    tmdbid = int(entry.get('tmdbId') or entry.get('tmdb') or 0)
    instance_id, resolved_instance_key = _resolve_instance_identity('radarr', instance_key)
    placeholder_folder = _placeholder_movie_folder(
        entry,
        title=title,
        year=year,
        tmdbid=tmdbid,
        instance_key=resolved_instance_key,
    )
    return {
        'title': title,
        'year': year,
        'tmdbid': tmdbid,
        'instance_id': instance_id,
        'instance_key': resolved_instance_key,
        'radarrid': entry.get('id'),
        'placeholder_folder': placeholder_folder,
        'radarrpath': entry.get('path') or entry.get('rootFolderPath'),
        'radarr_filepath': movie_file_path,
        'moviefile_size': movie_file.get('size') or movie_file.get('sizeOnDisk') or entry.get('sizeOnDisk'),
        'has_file': bool(entry.get('hasFile') or movie_file_path),
        'radarr_quality': _extract_quality_name(movie_file.get('quality')),
        'radarr_release_status': entry.get('status'),
        'radarr_status': _derive_movie_arr_status(entry),
        'theater_release_date': _extract_date(entry.get('inCinemas')),
        'digital_release_date': _extract_date(entry.get('digitalRelease')),
        'physical_release_date': _extract_date(entry.get('physicalRelease')),
        'radarr_monitored': bool(entry.get('monitored')),
        'imdbid': entry.get('imdbId'),
        'remote_poster': _extract_poster_url(entry),
        'remote_fanart': _extract_image_url(entry, ('fanart', 'background')),
        'radarr_runtime': _as_int(entry.get('runtime') or 0, 0) or None,
        'radarr_certification': entry.get('certification'),
        'radarr_genres': entry.get('genres') if isinstance(entry.get('genres'), list) else None,
        'radarr_studio': entry.get('studio'),
        'radarr_ratings': entry.get('ratings') if isinstance(entry.get('ratings'), dict) else None,
        'radarr_collection': entry.get('collection') if isinstance(entry.get('collection'), dict) else None,
        'radarr_actors': entry.get('actors') if isinstance(entry.get('actors'), list) else None,
        'radarr_directors': entry.get('directors') if isinstance(entry.get('directors'), list) else None,
        'radarr_credits': entry.get('writers') if isinstance(entry.get('writers'), list) else None,
        'radarr_trailer': entry.get('youTubeTrailerId') or entry.get('trailer'),
        'radarr_premiered': _extract_date(entry.get('inCinemas') or entry.get('physicalRelease')),
        'radarr_payload_raw': entry,
        'radarr_overview': entry.get('overview'),
        'last_found_in_radarr': datetime.now(timezone.utc),
        'is_deleted': False,
    }


def _series_fields(entry: Dict, instance_key: str) -> Dict:
    stats = entry.get('statistics') or {}
    title = entry.get('title') or 'Unknown'
    year = _extract_year(entry.get('year') or entry.get('firstAired'), 0)
    tvdbid = int(entry.get('tvdbId') or entry.get('tvdbid') or 0)
    instance_id, resolved_instance_key = _resolve_instance_identity('sonarr', instance_key)
    placeholder_folder = _placeholder_series_folder(
        entry,
        title=title,
        year=year,
        tvdbid=tvdbid,
        instance_key=resolved_instance_key,
    )
    return {
        'title': title,
        'year': year,
        'tvdbid': tvdbid,
        'instance_id': instance_id,
        'instance_key': resolved_instance_key,
        'sonarrid': entry.get('id'),
        'placeholder_folder': placeholder_folder,
        'sonarrpath': entry.get('path') or entry.get('rootFolderPath'),
        'sonarr_series_overview': entry.get('overview'),
        'has_files': bool(stats.get('episodeFileCount', 0)),
        'seriesfile_count': stats.get('episodeFileCount'),
        'sonarr_status': entry.get('status'),
        'sonarr_monitored': bool(entry.get('monitored')),
        'imdbid': entry.get('imdbId'),
        'remote_poster': _extract_poster_url(entry),
        'remote_fanart': _extract_image_url(entry, ('fanart', 'background')),
        'remote_banner': _extract_image_url(entry, ('banner',)),
        'sonarr_runtime': _as_int(entry.get('runtime') or 0, 0) or None,
        'sonarr_certification': entry.get('certification'),
        'sonarr_genres': entry.get('genres') if isinstance(entry.get('genres'), list) else None,
        'sonarr_network': entry.get('network') or entry.get('studio'),
        'sonarr_ratings': entry.get('ratings') if isinstance(entry.get('ratings'), dict) else None,
        'sonarr_tmdbid': _as_int(entry.get('tmdbId') or 0, 0) or None,
        'sonarr_tvmazeid': _as_int(entry.get('tvMazeId') or 0, 0) or None,
        'sonarr_first_aired': _extract_date(entry.get('firstAired')),
        'sonarr_actors': entry.get('actors') if isinstance(entry.get('actors'), list) else None,
        'sonarr_payload_raw': entry,
        'last_found_in_sonarr': datetime.now(timezone.utc),
        'is_deleted': False,
    }


def _episode_fields(series: Series, season: Season, entry: Dict, episode_file: Dict | None = None) -> Dict:
    episode_file = episode_file if isinstance(episode_file, dict) else (entry.get('episodeFile') or {})
    sonarr_filepath = episode_file.get('path')
    season_folder = getattr(season, 'placeholder_folder', None) or ''
    episode_sonarrpath = os.path.dirname(sonarr_filepath) if sonarr_filepath else season_folder
    return {
        'season_id': season.id,
        'episode_number': int(entry.get('episodeNumber') or 0),
        'title': entry.get('title') or f"Episode {int(entry.get('episodeNumber') or 0)}",
        'year': _extract_year(entry.get('airDateUtc') or entry.get('airDate') or series.year, series.year),
        'sonarrid': entry.get('id'),
        'placeholder_folder': season_folder,
        'sonarrpath': episode_sonarrpath,
        'sonarr_filepath': sonarr_filepath,
        'episodefile_size': episode_file.get('size') or episode_file.get('sizeOnDisk'),
        'sonarr_episode_overview': entry.get('overview'),
        'sonarr_episode_tvdbid': _as_int(entry.get('tvdbId') or 0, 0) or None,
        'sonarr_runtime': _as_int(entry.get('runtime') or 0, 0) or None,
        'sonarr_episode_still': _extract_image_url(entry, ('screenshot', 'still', 'cover')),
        'sonarr_episode_directors': entry.get('directors') if isinstance(entry.get('directors'), list) else None,
        'sonarr_episode_credits': entry.get('writers') if isinstance(entry.get('writers'), list) else None,
        'sonarr_payload_raw': entry,
        'sonarr_episodefile_payload_raw': episode_file if isinstance(episode_file, dict) else None,
        'has_file': bool(entry.get('hasFile') or sonarr_filepath or entry.get('episodeFileId')),
        'sonarr_quality': _extract_quality_name(episode_file.get('quality'))
        or _extract_quality_name(entry.get('quality')),
        'sonarr_monitored': bool(entry.get('monitored')),
        'sonarr_status': _derive_episode_arr_status(entry, episode_file),
        'air_date': _extract_date(entry.get('airDate') or entry.get('airDateUtc')),
        'last_found_in_sonarr': datetime.now(timezone.utc),
        'is_deleted': False,
    }


def _field_values_differ(current: Any, incoming: Any) -> bool:
    """Loose equality for ORM compare (datetime vs str etc. treated as normal !=)."""
    try:
        return current != incoming
    except Exception:
        return True


def _upsert_movie(session, fields: Dict) -> Tuple[Any, bool, bool]:
    instance_key = str(fields.get('instance_key') or '').strip().lower()
    instance_id = str(fields.get('instance_id') or '').strip().lower()
    legacy_keys = [instance_key]
    inst = settings.resolve_arr_instance('radarr', instance_key=instance_key)
    if inst:
        for a in inst.get('instance_key_aliases') or []:
            if a:
                legacy_keys.append(str(a).strip().lower())
    with session.no_autoflush:
        existing = (
            session.query(Movie)
            .filter(
                and_(
                    Movie.tmdbid == fields['tmdbid'],
                    or_(
                        Movie.instance_key.in_(legacy_keys),
                        # Legacy fallback while older rows may still carry instance_id-only identity.
                        Movie.instance_id == instance_id,
                    ),
                )
            )
            .first()
        )
    if existing:
        changed = False
        overlay_metadata_changed = False
        skip_live = False
        try:
            from services.source_of_truth.live_catalog_touch import was_touched_during_sync

            skip_live = was_touched_during_sync("movie", int(existing.id))
        except Exception:
            skip_live = False
        from services.overlay_metadata_recheck import mark_overlay_recheck_for_movie, overlay_movie_field_changed

        for key, value in fields.items():
            if not hasattr(existing, key):
                continue
            # Live import/webhook already updated file presence; do not clobber from stale Arr snapshot.
            if skip_live and key in ("has_file", "radarr_filepath"):
                continue
            old_val = getattr(existing, key)
            if _field_values_differ(old_val, value):
                if overlay_movie_field_changed(key, old_val, value):
                    overlay_metadata_changed = True
                setattr(existing, key, value)
                changed = True
        if overlay_metadata_changed:
            mark_overlay_recheck_for_movie(session, existing)
        return existing, False, changed
    created = Movie(**fields)
    session.add(created)
    session.flush()
    return created, True, True


def _upsert_series(session, fields: Dict) -> Tuple[Any, bool, bool]:
    instance_key = str(fields.get('instance_key') or '').strip().lower()
    instance_id = str(fields.get('instance_id') or '').strip().lower()
    legacy_keys = [instance_key]
    inst = settings.resolve_arr_instance('sonarr', instance_key=instance_key)
    if inst:
        for a in inst.get('instance_key_aliases') or []:
            if a:
                legacy_keys.append(str(a).strip().lower())
    with session.no_autoflush:
        existing = (
            session.query(Series)
            .filter(
                and_(
                    Series.tvdbid == fields['tvdbid'],
                    or_(
                        Series.instance_key.in_(legacy_keys),
                        # Legacy fallback while older rows may still carry instance_id-only identity.
                        Series.instance_id == instance_id,
                    ),
                )
            )
            .first()
        )
    if existing:
        changed = False
        overlay_metadata_changed = False
        from services.overlay_metadata_recheck import mark_overlay_recheck_for_series, overlay_series_field_changed

        for key, value in fields.items():
            if not hasattr(existing, key):
                continue
            old_val = getattr(existing, key)
            if _field_values_differ(old_val, value):
                if overlay_series_field_changed(key, old_val, value):
                    overlay_metadata_changed = True
                setattr(existing, key, value)
                changed = True
        if overlay_metadata_changed:
            mark_overlay_recheck_for_series(session, existing)
        return existing, False, changed
    created = Series(**fields)
    session.add(created)
    session.flush()
    return created, True, True


def _upsert_season(session, series: Series, season_number: int):
    season_folder = os.path.join(
        getattr(series, 'placeholder_folder', None) or _tv_library_root(instance_key=getattr(series, 'instance_key', None)),
        f"Season {season_number:02d}" if season_number > 0 else "Season 00",
    )
    with session.no_autoflush:
        season = (
            session.query(Season)
            .filter(and_(Season.series_id == series.id, Season.season_number == season_number))
            .first()
        )
    if season:
        season.title = f"{series.title} S{season_number:02d}" if season_number > 0 else f"{series.title} Specials"
        season.year = series.year
        season.sonarrid = series.sonarrid
        season.placeholder_folder = season_folder
        season.sonarrpath = season_folder
        season.is_deleted = False
        return season, False

    created = Season(
        series_id=series.id,
        season_number=season_number,
        title=f"{series.title} S{season_number:02d}" if season_number > 0 else f"{series.title} Specials",
        year=series.year,
        placeholder_folder=season_folder,
        sonarrpath=season_folder,
        sonarrid=series.sonarrid,
        is_deleted=False,
    )
    session.add(created)
    session.flush()
    return created, True


def _upsert_episode(session, fields: Dict) -> Tuple[Any, bool, bool]:
    with session.no_autoflush:
        existing = (
            session.query(Episode)
            .filter(
                and_(
                    Episode.season_id == fields['season_id'],
                    Episode.episode_number == fields['episode_number'],
                )
            )
            .first()
        )
    if existing:
        changed = False
        skip_live = False
        try:
            from services.source_of_truth.live_catalog_touch import was_touched_during_sync

            skip_live = was_touched_during_sync("episode", int(existing.id))
        except Exception:
            skip_live = False
        for key, value in fields.items():
            if not hasattr(existing, key):
                continue
            if skip_live and key in ("has_file", "sonarr_filepath"):
                continue
            if _field_values_differ(getattr(existing, key), value):
                setattr(existing, key, value)
                changed = True
        return existing, False, changed
    created = Episode(**fields)
    session.add(created)
    session.flush()
    return created, True, True


def _inherit_season_policy_if_created(
    session,
    *,
    series: Series,
    season: Season,
    episode: Episode,
    created: bool,
) -> None:
    if not created:
        return
    from services.source_of_truth.placeholder_policy import stamp_season_policy_onto_new_episode

    stamp_season_policy_onto_new_episode(season, series, episode)
    session.add(episode)


def _iter_arr_endpoints(
    types: Tuple[str, ...],
    instance_key: str | None = None,
    *,
    all_instances: bool = False,
) -> Iterable[Tuple[str, str, str, str]]:
    """Yield (content_type, url, api_key, instance_key) for configured Arr instances.

    When ``instance_key`` is set, yield that instance only.
    When omitted (or ``all_instances``), yield every configured instance for the
    requested types.
    """
    requested_key = str(instance_key or '').strip().lower()
    normalized_types = {str(t or '').strip().lower() for t in (types or ())}
    for item in (getattr(settings, 'configured_arr_instances', []) or []):
        arr_type = str(item.get('arr_type', '')).lower()
        content_type = 'movie' if arr_type == 'radarr' else 'series' if arr_type == 'sonarr' else ''
        if not content_type:
            continue
        # Accept both legacy arr_type filters (radarr/sonarr) and content filters (movie/series).
        if normalized_types and arr_type not in normalized_types and content_type not in normalized_types:
            continue
        if requested_key and str(item.get('instance_key', '')).strip().lower() != requested_key:
            continue
        url = str(item.get('url', '')).strip()
        api_key = str(item.get('api_key', '')).strip()
        resolved_key = str(item.get('instance_key', '')).strip().lower()
        if url and api_key and resolved_key:
            yield (content_type, url, api_key, resolved_key)


def run_full_sync(
    dry_run: bool = False,
    batch_size: int = 50,
    types: Tuple[str, ...] = ('movie', 'series'),
    instance_key: str | None = None,
    *,
    run_template_backfill: bool = False,
    on_progress=None,
):
    """Source-of-truth full sync for ARR -> DB materialization.

    When ``instance_key`` is omitted, sync every configured instance for ``types``.

    ``on_progress(done, total)`` is optional. Totals are catalog rows for this call
    (movies + series titles). Episode upserts are folded under each series step.
    """
    started_at = datetime.now(timezone.utc)
    stats = {
        'movies_seen': 0,
        'movies_created': 0,
        'movies_updated': 0,
        'movies_marked_deleted': 0,
        'series_seen': 0,
        'series_created': 0,
        'series_updated': 0,
        'series_marked_deleted': 0,
        'seasons_marked_deleted': 0,
        'episodes_marked_deleted': 0,
        'seasons_created': 0,
        'episodes_seen': 0,
        'episodes_created': 0,
        'episodes_updated': 0,
        'episode_still_detail_skipped': 0,
        'episode_still_detail_fetched': 0,
        'episode_file_detail_skipped': 0,
        'episode_file_detail_fetched': 0,
    }

    session = None
    touched_movie_row_ids: list[int] = []
    touched_series_row_ids: list[int] = []
    allow_episode_detail = _episode_detail_fetches_enabled()
    progress_done = 0
    progress_total = 0
    last_live_mono = [0.0]

    def _ensure_session():
        nonlocal session
        if session is None:
            session = get_session()
        return session

    def _release_session() -> None:
        """Commit + close so Arr HTTP does not hold a pooled checkout."""
        nonlocal session
        if session is None:
            return
        try:
            session.commit()
        except Exception:
            try:
                session.rollback()
            except Exception:
                pass
            try:
                session.close()
            except Exception:
                pass
            session = None
            raise
        try:
            session.close()
        except Exception:
            pass
        session = None

    def _emit_arr_progress(*, force: bool = False) -> None:
        if not callable(on_progress):
            return
        now = time.monotonic()
        # Pre-#152 cadence: every batch commit, or at least ~1.5s. The later hard 3s
        # throttle (plus a second throttle in scheduled_sync) made quiet syncs look
        # stuck at 0% until the instance finished.
        if (
            not force
            and (now - last_live_mono[0]) < 1.5
            and progress_done % max(1, int(batch_size or 50)) != 0
        ):
            return
        last_live_mono[0] = now
        try:
            on_progress(int(progress_done), int(progress_total))
        except Exception:
            pass

    def _check_cancel() -> None:
        """Honor Stop between Arr titles / committed batches when a task cancel scope is active."""
        from services.task_run_cancel import ensure_active_task_run_not_cancelled

        ensure_active_task_run_not_cancelled()

    try:
        requested_key = str(instance_key or '').strip().lower() or None
        for content_type, base_url, api_key, sync_instance_key in _iter_arr_endpoints(
            types,
            instance_key=requested_key,
            all_instances=requested_key is None,
        ):
            _check_cancel()
            if content_type == 'movie':
                # Catalog GET with no DB session held.
                movies = fetch_radarr_movies(base_url, api_key, bypass_cache=True)
                if movies is None:
                    logger.warning(
                        f"Full sync · {sync_instance_key} · movies: Radarr catalog fetch failed; "
                        f"skipping instance (will not mark titles deleted)",
                        extra={'emoji_type': 'warning'},
                    )
                    continue
                progress_total += len(movies)
                _emit_arr_progress(force=True)
                seen_tmdbids = set()
                sess = _ensure_session()
                for movie in movies:
                    _check_cancel()
                    # End txn + return checkout before optional art-detail Arr HTTP.
                    _release_session()
                    fields = _movie_fields(movie, sync_instance_key)
                    fields = _fill_missing_movie_art(fields, movie, base_url, api_key)
                    if not fields['tmdbid']:
                        progress_done += 1
                        _emit_arr_progress()
                        continue
                    seen_tmdbids.add(fields['tmdbid'])
                    stats['movies_seen'] += 1
                    sess = _ensure_session()
                    movie_row, created, _ = _upsert_movie(sess, fields)
                    if movie_row is not None and getattr(movie_row, "id", None) is not None:
                        touched_movie_row_ids.append(int(movie_row.id))
                    if created:
                        stats['movies_created'] += 1
                    else:
                        stats['movies_updated'] += 1
                    if not dry_run and batch_size > 0 and stats['movies_seen'] % batch_size == 0:
                        sess.commit()
                        _check_cancel()
                    progress_done += 1
                    _emit_arr_progress()

                if not dry_run and seen_tmdbids:
                    marked_movies = (
                        sess.query(Movie)
                        .filter(and_(Movie.instance_key == sync_instance_key, ~Movie.tmdbid.in_(seen_tmdbids)))
                        .update({'is_deleted': True}, synchronize_session=False)
                    )
                    stats['movies_marked_deleted'] += int(marked_movies or 0)
                sess.commit()

            if content_type == 'series':
                # Catalog GET with no DB session held.
                series_items = fetch_sonarr_series(base_url, api_key, bypass_cache=True)
                if series_items is None:
                    logger.warning(
                        f"Full sync · {sync_instance_key} · TV: Sonarr catalog fetch failed; "
                        f"skipping instance (will not mark series deleted)",
                        extra={'emoji_type': 'warning'},
                    )
                    continue
                seen_tvdbids = set()
                total_series = len(series_items)
                progress_total += total_series
                _emit_arr_progress(force=True)
                logger.info(
                    f"Series fullsync: fetched {total_series} series from Sonarr ({sync_instance_key}), syncing episodes...",
                    extra={'emoji_type': 'info'},
                )

                for series_idx, series_entry in enumerate(series_items, start=1):
                    _check_cancel()
                    # Commit/close txn before per-series Arr episode + art HTTP.
                    _release_session()
                    s_fields = _series_fields(series_entry, sync_instance_key)
                    s_fields = _fill_missing_series_art(s_fields, series_entry, base_url, api_key)
                    if not s_fields['tvdbid']:
                        progress_done += 1
                        _emit_arr_progress()
                        continue

                    sonarr_series_id = series_entry.get('id')
                    episodes = fetch_sonarr_episodes(sonarr_series_id, base_url, api_key) if sonarr_series_id else []
                    prepared_episodes: List[Tuple[Dict[str, Any], Dict[str, Any], Any]] = []
                    total_episodes_in_series = len(episodes)
                    series_title = str(s_fields.get('title') or series_entry.get('title') or 'series')
                    if total_episodes_in_series > 0:
                        logger.info(
                            f"Syncing {total_episodes_in_series} episodes for '{series_title}'...",
                            extra={'emoji_type': 'info'},
                        )
                    for ep in episodes:
                        ep_effective = _resolve_episode_sync_payload(
                            ep,
                            base_url,
                            api_key,
                            allow_still_detail=allow_episode_detail,
                            stats=stats,
                        )
                        episode_file = _resolve_episode_file_payload(
                            ep_effective,
                            base_url,
                            api_key,
                            allow_file_detail=allow_episode_detail,
                            stats=stats,
                        )
                        prepared_episodes.append((ep, ep_effective, episode_file))

                    # Short DB write session work for this series after Arr HTTP.
                    sess = _ensure_session()
                    seen_tvdbids.add(s_fields['tvdbid'])
                    stats['series_seen'] += 1
                    series_row, created, _ = _upsert_series(sess, s_fields)
                    if series_row is not None and getattr(series_row, "id", None) is not None:
                        touched_series_row_ids.append(int(series_row.id))
                    if created:
                        stats['series_created'] += 1
                    else:
                        stats['series_updated'] += 1

                    if series_idx % 50 == 0 or series_idx == total_series:
                        logger.info(
                            f"Series fullsync progress: {series_idx}/{total_series} series processed "
                            f"({stats['episodes_seen']} episodes so far)",
                            extra={'emoji_type': 'info'},
                        )

                    season_rows_by_number: Dict[int, Season] = {}
                    season_rollups: Dict[int, Dict[str, int | bool | str | None]] = {}
                    season_overview_by_number: Dict[int, str] = {}
                    for ep, ep_effective, episode_file in prepared_episodes:
                        season_number = int(ep.get('seasonNumber') or 0)
                        season_row, season_created = _upsert_season(sess, series_row, season_number)
                        season_rows_by_number[season_number] = season_row
                        if season_created:
                            stats['seasons_created'] += 1

                        ep_fields = _episode_fields(series_row, season_row, ep_effective, episode_file)

                        overview = str(ep.get('overview') or '').strip()
                        if overview and season_number not in season_overview_by_number:
                            season_overview_by_number[season_number] = overview

                        rollup = season_rollups.setdefault(
                            season_number,
                            {'files': 0, 'episodes': 0, 'monitored': False, 'status': None},
                        )
                        rollup['episodes'] = int(rollup['episodes'] or 0) + 1
                        if ep_fields.get('has_file'):
                            rollup['files'] = int(rollup['files'] or 0) + 1
                        rollup['monitored'] = bool(rollup['monitored']) or bool(ep_fields.get('sonarr_monitored'))
                        if not rollup.get('status') and ep_fields.get('sonarr_status'):
                            rollup['status'] = ep_fields.get('sonarr_status')

                        stats['episodes_seen'] += 1
                        ep_row, ep_created, _ = _upsert_episode(sess, ep_fields)
                        _inherit_season_policy_if_created(
                            sess,
                            series=series_row,
                            season=season_row,
                            episode=ep_row,
                            created=ep_created,
                        )
                        if ep_created:
                            stats['episodes_created'] += 1
                        else:
                            stats['episodes_updated'] += 1

                    _apply_season_remote_posters(
                        season_rows_by_number,
                        series_entry,
                        session=sess,
                        series_row=series_row,
                    )
                    for season_number, season_row in season_rows_by_number.items():
                        rollup = season_rollups.get(season_number) or {}
                        files_count = int(rollup.get('files') or 0)
                        season_row.has_files = bool(files_count)
                        season_row.seasonfile_count = files_count
                        season_row.sonarr_monitored = bool(rollup.get('monitored'))
                        if rollup.get('status'):
                            season_row.sonarr_status = str(rollup['status'])
                        if season_overview_by_number.get(season_number):
                            season_row.sonarr_season_overview = season_overview_by_number[season_number]
                        season_row.is_deleted = False
                        sess.add(season_row)

                    if not dry_run:
                        sess.commit()
                        _check_cancel()
                    progress_done += 1
                    _emit_arr_progress()

                if not dry_run and seen_tvdbids:
                    _check_cancel()
                    sess = _ensure_session()
                    deleted_series_rows = (
                        sess.query(Series.id)
                        .filter(and_(Series.instance_key == sync_instance_key, ~Series.tvdbid.in_(seen_tvdbids)))
                        .all()
                    )
                    deleted_series_ids = [row[0] for row in deleted_series_rows]

                    if deleted_series_ids:
                        marked_series = (
                            sess.query(Series)
                            .filter(Series.id.in_(deleted_series_ids))
                            .update({'is_deleted': True}, synchronize_session=False)
                        )
                        stats['series_marked_deleted'] += int(marked_series or 0)

                        marked_seasons = (
                            sess.query(Season)
                            .filter(Season.series_id.in_(deleted_series_ids))
                            .update({'is_deleted': True}, synchronize_session=False)
                        )
                        stats['seasons_marked_deleted'] += int(marked_seasons or 0)

                        deleted_season_rows = (
                            sess.query(Season.id)
                            .filter(Season.series_id.in_(deleted_series_ids))
                            .all()
                        )
                        deleted_season_ids = [row[0] for row in deleted_season_rows]
                        if deleted_season_ids:
                            marked_episodes = (
                                sess.query(Episode)
                                .filter(Episode.season_id.in_(deleted_season_ids))
                                .update({'is_deleted': True}, synchronize_session=False)
                            )
                            stats['episodes_marked_deleted'] += int(marked_episodes or 0)

                if session is not None:
                    session.commit()

        elapsed = (datetime.now(timezone.utc) - started_at).total_seconds()
        stats['duration_seconds'] = round(elapsed, 2)
        still_skipped = int(stats.get('episode_still_detail_skipped') or 0)
        file_skipped = int(stats.get('episode_file_detail_skipped') or 0)
        if still_skipped or file_skipped:
            logger.info(
                "Series sync skipped episode detail GETs under season/series density: "
                f"still_skipped={still_skipped} still_fetched={int(stats.get('episode_still_detail_fetched') or 0)} "
                f"file_skipped={file_skipped} file_fetched={int(stats.get('episode_file_detail_fetched') or 0)}",
                extra={'emoji_type': 'info'},
            )
        log_phase_boundary(
            "arr_full_sync",
            event="end",
            elapsed_s=elapsed,
            rows=int(stats.get("episodes_seen") or 0) + int(stats.get("movies_seen") or 0),
            extra={
                "instance_key": str(instance_key or ""),
                "episodes_seen": int(stats.get("episodes_seen") or 0),
                "movies_seen": int(stats.get("movies_seen") or 0),
                "episode_still_detail_skipped": still_skipped,
                "episode_still_detail_fetched": int(stats.get("episode_still_detail_fetched") or 0),
                "episode_file_detail_skipped": file_skipped,
                "episode_file_detail_fetched": int(stats.get("episode_file_detail_fetched") or 0),
            },
        )
        logger.info(f"Source-of-truth fullsync complete: {stats}", extra={'emoji_type': 'success'})
        if not dry_run and (touched_movie_row_ids or touched_series_row_ids):
            try:
                from services.source_of_truth.tag_placeholder_policy import (
                    apply_arr_tag_placeholder_policies,
                    collect_tag_policy_drift_row_ids,
                )

                drift_movies, drift_series = collect_tag_policy_drift_row_ids(
                    instance_keys=[str(instance_key or "").strip().lower()] if instance_key else None,
                )
                movie_ids = sorted(set(touched_movie_row_ids) | set(drift_movies))
                series_ids = sorted(set(touched_series_row_ids) | set(drift_series))
                stats["tag_policy_drift_movie_ids"] = drift_movies
                stats["tag_policy_drift_series_ids"] = drift_series
                stats["tag_policies"] = apply_arr_tag_placeholder_policies(
                    movie_row_ids=movie_ids,
                    series_row_ids=series_ids,
                    follow_up_materialize=False,
                )
            except Exception as tag_exc:
                logger.warning(
                    f"Arr tag placeholder policies failed after fullsync: {tag_exc}",
                    extra={"emoji_type": "warning"},
                    exc_info=True,
                )
                stats["tag_policies"] = {"ok": False, "error": str(tag_exc)}
        elif not dry_run:
            # No touched rows, but tags may still disagree with policy (concurrent reconcile).
            try:
                from services.source_of_truth.tag_placeholder_policy import (
                    apply_arr_tag_placeholder_policies,
                    collect_tag_policy_drift_row_ids,
                )

                drift_movies, drift_series = collect_tag_policy_drift_row_ids(
                    instance_keys=[str(instance_key or "").strip().lower()] if instance_key else None,
                )
                if drift_movies or drift_series:
                    stats["tag_policy_drift_movie_ids"] = drift_movies
                    stats["tag_policy_drift_series_ids"] = drift_series
                    stats["tag_policies"] = apply_arr_tag_placeholder_policies(
                        movie_row_ids=drift_movies,
                        series_row_ids=drift_series,
                        follow_up_materialize=False,
                    )
            except Exception as tag_exc:
                logger.warning(
                    f"Arr tag placeholder policies failed after fullsync: {tag_exc}",
                    extra={"emoji_type": "warning"},
                    exc_info=True,
                )
                stats["tag_policies"] = {"ok": False, "error": str(tag_exc)}
        # If the user saved Status Message changes with "Next full sync", materialize them
        # now so existing placeholders pick up the new templates.
        if run_template_backfill:
            try:
                from services.source_of_truth.template_backfill import run_pending_backfill_if_set
                backfill = run_pending_backfill_if_set(source='full_sync')
                stats['template_backfill'] = backfill
            except Exception as bf_exc:
                logger.warning(
                    f"Pending template backfill skipped after fullsync: {bf_exc}",
                    extra={'emoji_type': 'warning'},
                )
        else:
            stats['template_backfill'] = {"ok": True, "ran": False, "reason": "deferred_to_scheduled_sync"}
        _emit_arr_progress(force=True)
        return stats
    except Exception as e:
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
        from services.task_run_cancel import TaskRunCancelled

        if isinstance(e, TaskRunCancelled):
            logger.info(
                f"Source-of-truth fullsync stopped by user: {e}",
                extra={"emoji_type": "info"},
            )
            raise
        logger.error(f"Source-of-truth fullsync failed: {e}", extra={'emoji_type': 'error'})
        raise
    finally:
        if session is not None:
            session.close()


def sync_radarr_movies_by_ids(
    movie_ids: Iterable[int],
    *,
    base_url: str,
    api_key: str,
    instance_key: str | None = None,
    on_progress=None,
) -> dict:
    """Targeted movie sync for a specific Radarr instance and movie IDs."""
    ids = sorted({int(mid) for mid in (movie_ids or []) if mid})
    stats = {
        'movies_requested': len(ids),
        'movies_seen': 0,
        'movies_created': 0,
        'movies_updated': 0,
        'movies_marked_deleted': 0,
        'touched_movie_row_ids': [],
    }
    if not ids:
        return stats

    effective_instance_key = str(instance_key or _default_instance_key('movie')).strip().lower()
    total = len(ids)
    last_progress_mono = 0.0

    def _emit_progress(done: int, *, force: bool = False) -> None:
        nonlocal last_progress_mono
        if not callable(on_progress):
            return
        now = time.monotonic()
        if not force and done not in (0, total) and (now - last_progress_mono) < 1.0:
            return
        last_progress_mono = now
        try:
            on_progress(int(done), int(total))
        except Exception:
            pass

    session = None
    touched_movie_row_ids: list[int] = []

    def _release_movie_session() -> None:
        nonlocal session
        if session is None:
            return
        try:
            session.commit()
        except Exception:
            try:
                session.rollback()
            except Exception:
                pass
            try:
                session.close()
            except Exception:
                pass
            session = None
            raise
        try:
            session.close()
        except Exception:
            pass
        session = None

    try:
        _emit_progress(0, force=True)
        for idx, movie_id in enumerate(ids, start=1):
            # Arr GET with no DB session held (commit+close previous title before this fetch).
            _release_movie_session()
            movie = fetch_radarr_movie(movie_id, base_url, api_key, bypass_cache=True)
            session = get_session()
            if not isinstance(movie, dict):
                tomb_mids = [
                    int(r[0])
                    for r in session.query(Movie.id)
                    .filter(and_(Movie.radarrid == movie_id, Movie.instance_key == effective_instance_key))
                    .all()
                    if r[0] is not None
                ]
                touched_movie_row_ids.extend(tomb_mids)
                marked = (
                    session.query(Movie)
                    .filter(and_(Movie.radarrid == movie_id, Movie.instance_key == effective_instance_key))
                    .update({'is_deleted': True}, synchronize_session=False)
                )
                stats['movies_marked_deleted'] += int(marked or 0)
                session.commit()
                _emit_progress(idx)
                continue

            fields = _movie_fields(movie, effective_instance_key)
            if not fields['tmdbid']:
                session.commit()
                _emit_progress(idx)
                continue
            stats['movies_seen'] += 1
            row, created, changed = _upsert_movie(session, fields)
            if created:
                stats['movies_created'] += 1
            else:
                stats['movies_updated'] += 1
            if created or changed:
                session.flush()
                touched_movie_row_ids.append(int(row.id))
            session.commit()
            _emit_progress(idx)

        stats['touched_movie_row_ids'] = touched_movie_row_ids
        _emit_progress(total, force=True)
        return stats
    except Exception:
        if session is not None:
            session.rollback()
        raise
    finally:
        if session is not None:
            session.close()


def _sonarr_series_display_name(series_entry: dict | None, series_id: int) -> str:
    if isinstance(series_entry, dict):
        t = str(series_entry.get("title") or series_entry.get("sortTitle") or "").strip()
        if t:
            return t
    return f"Series id {series_id}"


def _sonarr_catalog_total_and_season0_episodes(catalog: Any) -> Tuple[int, List[Dict]]:
    """From a full Sonarr ``/episode?seriesId=`` response, count all rows and isolate season 0."""
    rows = catalog if isinstance(catalog, list) else []
    dict_rows = [e for e in rows if isinstance(e, dict)]
    n_all = len(dict_rows)
    s0 = [
        e
        for e in dict_rows
        if int(e.get("seasonNumber") if e.get("seasonNumber") is not None else -1) == 0
    ]
    return n_all, s0


def _log_specials_backfill_overall(series_idx: int, total_series: int, stats: Dict[str, Any]) -> None:
    """INFO: aggregate counters only (no series titles)."""
    logger.info(
        f"Specials backfill S0 progress: {series_idx}/{total_series} series · "
        f"{int(stats.get('episodes_seen', 0) or 0)} specials ingested · "
        f"{int(stats.get('series_with_season0', 0) or 0)} series had specials",
        extra={"emoji_type": "info"},
    )


_SPECIALS_BACKFILL_OVERALL_EVERY_SERIES = 20
_SPECIALS_BACKFILL_OVERALL_MIN_INTERVAL_S = 20.0


def sync_sonarr_series_specials_season0_backfill(
    series_items: Iterable[dict],
    *,
    base_url: str,
    api_key: str,
    instance_key: str | None = None,
) -> dict:
    """Season 0 (specials) catalog capture using bulk ``/series`` rows.

    Avoids per-series ``GET /series/{id}`` (reuses list payloads like full sync),
    only pulls and upserts Sonarr season 0 episodes, and commits once per instance
    without per-episode flushes. Other seasons stay unchanged here; lite snapshot /
    targeted sync reconcile remaining drift.
    """
    items: List[dict] = [s for s in series_items if isinstance(s, dict) and s.get("id") is not None]
    stats = {
        "series_requested": len(items),
        "series_seen": 0,
        "series_created": 0,
        "series_updated": 0,
        "series_marked_deleted": 0,
        "seasons_created": 0,
        "seasons_marked_deleted": 0,
        "episodes_seen": 0,
        "episodes_created": 0,
        "episodes_updated": 0,
        "episodes_marked_deleted": 0,
        "touched_episode_row_ids": [],
        # Series where Sonarr returned at least one season-0 episode (for progress clarity).
        "series_with_season0": 0,
        "episode_still_detail_skipped": 0,
        "episode_still_detail_fetched": 0,
        "episode_file_detail_skipped": 0,
        "episode_file_detail_fetched": 0,
    }
    if not items:
        return stats

    effective_instance_key = str(instance_key or _default_instance_key("series")).strip().lower()

    session = get_session()
    touched_episode_ids: set[int] = set()
    pending_episode_rows: List[Any] = []
    allow_episode_detail = _episode_detail_fetches_enabled()
    try:
        total_series = len(items)
        last_overall_log_mono = time.monotonic()

        def _maybe_specials_backfill_overall(si: int) -> None:
            nonlocal last_overall_log_mono
            now_o = time.monotonic()
            if (
                si % _SPECIALS_BACKFILL_OVERALL_EVERY_SERIES == 0
                or si == total_series
                or (now_o - last_overall_log_mono) >= _SPECIALS_BACKFILL_OVERALL_MIN_INTERVAL_S
            ):
                _log_specials_backfill_overall(si, total_series, stats)
                last_overall_log_mono = now_o

        for series_idx, series_entry in enumerate(items, start=1):
            t_series = time.monotonic()
            # End txn + return checkout before Arr art / episode catalog HTTP.
            if session is not None:
                try:
                    session.commit()
                except Exception:
                    try:
                        session.rollback()
                    except Exception:
                        pass
                    try:
                        session.close()
                    except Exception:
                        pass
                    session = None
                    raise
                try:
                    session.close()
                except Exception:
                    pass
                session = None
            sonarr_series_id = series_entry.get("id")
            label = _sonarr_series_display_name(series_entry, int(sonarr_series_id))
            s_fields = _series_fields(series_entry, effective_instance_key)
            s_fields = _fill_missing_series_art(s_fields, series_entry, base_url, api_key)
            if not s_fields["tvdbid"]:
                logger.debug(
                    f"Specials backfill S0 {series_idx}/{total_series} — {label} — skipped (no TVDB id) · "
                    f"{time.monotonic() - t_series:.1f}s",
                    extra={"emoji_type": "debug"},
                )
                session = get_session()
                _maybe_specials_backfill_overall(series_idx)
                continue

            logger.debug(
                f"Specials backfill S0 {series_idx}/{total_series} — {label} — fetching episode catalog…",
                extra={"emoji_type": "debug"},
            )
            catalog = fetch_sonarr_episodes(int(sonarr_series_id), base_url, api_key)
            n_catalog, episodes_list = _sonarr_catalog_total_and_season0_episodes(catalog)
            if episodes_list:
                stats["series_with_season0"] += 1
            logger.debug(
                f"Specials backfill S0 {series_idx}/{total_series} — {label} — "
                f"catalog {n_catalog} episodes · {len(episodes_list)} special(s); enriching…",
                extra={"emoji_type": "debug"},
            )

            prepared_episodes: List[Tuple[Dict[str, Any], Dict[str, Any], Any]] = []
            for ep in episodes_list:
                ep_effective = _resolve_episode_sync_payload(
                    ep,
                    base_url,
                    api_key,
                    allow_still_detail=allow_episode_detail,
                    stats=stats,
                )
                episode_file = _resolve_episode_file_payload(
                    ep_effective,
                    base_url,
                    api_key,
                    allow_file_detail=allow_episode_detail,
                    stats=stats,
                )
                prepared_episodes.append((ep, ep_effective, episode_file))

            session = get_session()
            stats["series_seen"] += 1
            series_row, series_created, series_changed = _upsert_series(session, s_fields)
            if series_created:
                stats["series_created"] += 1
            else:
                stats["series_updated"] += 1

            season_rows_by_number: Dict[int, Season] = {}
            season_rollups: Dict[int, Dict[str, int | bool | str | None]] = {}
            season_overview_by_number: Dict[int, str] = {}

            n_s0 = len(prepared_episodes)
            _s0_log_every = 50
            _s0_log_min_interval_s = 20.0
            last_s0_log_mono = time.monotonic()
            for i, (ep, ep_effective, episode_file) in enumerate(prepared_episodes, start=1):
                season_number = int(ep.get("seasonNumber") or 0)
                season_row, season_created = _upsert_season(session, series_row, season_number)
                season_rows_by_number[season_number] = season_row
                if season_created:
                    stats["seasons_created"] += 1

                ep_fields = _episode_fields(series_row, season_row, ep_effective, episode_file)

                overview = str(ep.get("overview") or "").strip()
                if overview and season_number not in season_overview_by_number:
                    season_overview_by_number[season_number] = overview

                rollup = season_rollups.setdefault(
                    season_number,
                    {"files": 0, "episodes": 0, "monitored": False, "status": None},
                )
                rollup["episodes"] = int(rollup["episodes"] or 0) + 1
                if ep_fields.get("has_file"):
                    rollup["files"] = int(rollup["files"] or 0) + 1
                rollup["monitored"] = bool(rollup["monitored"]) or bool(ep_fields.get("sonarr_monitored"))
                if not rollup.get("status") and ep_fields.get("sonarr_status"):
                    rollup["status"] = ep_fields.get("sonarr_status")

                stats["episodes_seen"] += 1
                ep_row, ep_created, ep_changed = _upsert_episode(session, ep_fields)
                _inherit_season_policy_if_created(
                    session,
                    series=series_row,
                    season=season_row,
                    episode=ep_row,
                    created=ep_created,
                )
                if ep_created:
                    stats["episodes_created"] += 1
                else:
                    stats["episodes_updated"] += 1
                if ep_created or ep_changed:
                    rid = getattr(ep_row, "id", None)
                    if rid is not None:
                        touched_episode_ids.add(int(rid))
                    else:
                        pending_episode_rows.append(ep_row)

                now_mono = time.monotonic()
                if n_s0 > 0 and (
                    i == n_s0
                    or i % _s0_log_every == 0
                    or (now_mono - last_s0_log_mono) >= _s0_log_min_interval_s
                ):
                    last_s0_log_mono = now_mono
                    logger.debug(
                        f"Specials backfill S0 {series_idx}/{total_series} — {label} — enriching {i}/{n_s0}…",
                        extra={"emoji_type": "debug"},
                    )

            _apply_season_remote_posters(
                season_rows_by_number,
                series_entry,
                session=session,
                series_row=series_row,
            )
            for season_number, srow in season_rows_by_number.items():
                rollup = season_rollups.get(season_number) or {}
                files_count = int(rollup.get("files") or 0)
                srow.has_files = bool(files_count)
                srow.seasonfile_count = files_count
                srow.sonarr_monitored = bool(rollup.get("monitored"))
                if rollup.get("status"):
                    srow.sonarr_status = str(rollup["status"])
                if season_overview_by_number.get(season_number):
                    srow.sonarr_season_overview = season_overview_by_number[season_number]
                srow.is_deleted = False
                session.add(srow)

            logger.debug(
                f"Specials backfill S0 — {label} — series done · catalog {n_catalog} episodes · "
                f"{len(episodes_list)} special(s) · {time.monotonic() - t_series:.1f}s",
                extra={"emoji_type": "debug"},
            )
            _maybe_specials_backfill_overall(series_idx)

        if pending_episode_rows:
            session.flush()
            for row in pending_episode_rows:
                if getattr(row, "id", None) is not None:
                    touched_episode_ids.add(int(row.id))

        session.commit()
        stats["touched_episode_row_ids"] = sorted(touched_episode_ids)
        return stats
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def sync_sonarr_series_by_ids(
    series_ids: Iterable[int],
    *,
    base_url: str,
    api_key: str,
    instance_key: str | None = None,
    on_progress=None,
) -> dict:
    """Targeted series+episode sync for a specific Sonarr instance and series IDs."""
    ids = sorted({int(sid) for sid in (series_ids or []) if sid})
    stats = {
        'series_requested': len(ids),
        'series_seen': 0,
        'series_created': 0,
        'series_updated': 0,
        'series_marked_deleted': 0,
        'seasons_created': 0,
        'seasons_marked_deleted': 0,
        'episodes_seen': 0,
        'episodes_created': 0,
        'episodes_updated': 0,
        'episodes_marked_deleted': 0,
        'touched_episode_row_ids': [],
        'episode_still_detail_skipped': 0,
        'episode_still_detail_fetched': 0,
        'episode_file_detail_skipped': 0,
        'episode_file_detail_fetched': 0,
    }
    if not ids:
        return stats

    effective_instance_key = str(instance_key or _default_instance_key('series')).strip().lower()
    total_series = len(ids)
    last_progress_mono = 0.0

    def _emit_progress(done: int, *, force: bool = False) -> None:
        nonlocal last_progress_mono
        if not callable(on_progress):
            return
        now = time.monotonic()
        if not force and done not in (0, total_series) and (now - last_progress_mono) < 1.0:
            return
        last_progress_mono = now
        try:
            on_progress(int(done), int(total_series))
        except Exception:
            pass

    session = None
    touched_episode_ids: set[int] = set()
    allow_episode_detail = _episode_detail_fetches_enabled()

    def _ensure_session():
        nonlocal session
        if session is None:
            session = get_session()
        return session

    def _release_session() -> None:
        nonlocal session
        if session is None:
            return
        try:
            session.commit()
        except Exception:
            try:
                session.rollback()
            except Exception:
                pass
            try:
                session.close()
            except Exception:
                pass
            session = None
            raise
        try:
            session.close()
        except Exception:
            pass
        session = None

    try:
        _ep_log_every = 100
        _ep_log_min_interval_s = 25.0
        _emit_progress(0, force=True)
        for series_idx, series_id in enumerate(ids, start=1):
            t_series = time.monotonic()
            # Arr GETs first with no prior title locks held (commit+close at end of each series).
            _release_session()
            series_entry = fetch_sonarr_series_item(series_id, base_url, api_key, bypass_cache=True)
            label = _sonarr_series_display_name(series_entry if isinstance(series_entry, dict) else None, series_id)
            if not isinstance(series_entry, dict):
                logger.info(
                    f'Series {series_idx}/{total_series} — {label} — gone from Sonarr · {time.monotonic() - t_series:.1f}s',
                    extra={'emoji_type': 'info'},
                )
                sess = _ensure_session()
                deleted_series_rows = (
                    sess.query(Series.id)
                    .filter(and_(Series.sonarrid == series_id, Series.instance_key == effective_instance_key))
                    .all()
                )
                deleted_series_ids = [int(r[0]) for r in deleted_series_rows if r[0] is not None]
                if deleted_series_ids:
                    for (eid,) in (
                        sess.query(Episode.id)
                        .join(Season, Episode.season_id == Season.id)
                        .filter(Season.series_id.in_(deleted_series_ids))
                        .all()
                    ):
                        if eid is not None:
                            touched_episode_ids.add(int(eid))
                    marked_series = (
                        sess.query(Series)
                        .filter(Series.id.in_(deleted_series_ids))
                        .update({'is_deleted': True}, synchronize_session=False)
                    )
                    stats['series_marked_deleted'] += int(marked_series or 0)
                    marked_seasons = (
                        sess.query(Season)
                        .filter(Season.series_id.in_(deleted_series_ids))
                        .update({'is_deleted': True}, synchronize_session=False)
                    )
                    stats['seasons_marked_deleted'] += int(marked_seasons or 0)
                    deleted_season_rows = (
                        sess.query(Season.id).filter(Season.series_id.in_(deleted_series_ids)).all()
                    )
                    deleted_season_ids = [int(r[0]) for r in deleted_season_rows if r[0] is not None]
                    if deleted_season_ids:
                        marked_episodes = (
                            sess.query(Episode)
                            .filter(Episode.season_id.in_(deleted_season_ids))
                            .update({'is_deleted': True}, synchronize_session=False)
                        )
                        stats['episodes_marked_deleted'] += int(marked_episodes or 0)
                sess.commit()
                _emit_progress(series_idx)
                continue

            s_fields = _series_fields(series_entry, effective_instance_key)
            s_fields = _fill_missing_series_art(s_fields, series_entry, base_url, api_key)
            if not s_fields['tvdbid']:
                logger.info(
                    f'Series {series_idx}/{total_series} — {label} — skipped (no TVDB id) · {time.monotonic() - t_series:.1f}s',
                    extra={'emoji_type': 'info'},
                )
                _emit_progress(series_idx)
                continue

            episodes = fetch_sonarr_episodes(series_id, base_url, api_key)
            episodes_list = list(episodes or [])
            episodes_to_process = sum(1 for row in episodes_list if isinstance(row, dict))
            prepared_episodes: List[Tuple[Dict[str, Any], Dict[str, Any], Any]] = []
            seen_episode_sonarr_ids: set[int] = set()
            for ep in episodes_list:
                if not isinstance(ep, dict):
                    continue
                ep_sonarr_id_raw = ep.get('id')
                try:
                    ep_sonarr_id = int(ep_sonarr_id_raw) if ep_sonarr_id_raw is not None else None
                except Exception:
                    ep_sonarr_id = None
                if ep_sonarr_id is not None:
                    seen_episode_sonarr_ids.add(ep_sonarr_id)
                ep_effective = _resolve_episode_sync_payload(
                    ep,
                    base_url,
                    api_key,
                    allow_still_detail=allow_episode_detail,
                    stats=stats,
                )
                episode_file = _resolve_episode_file_payload(
                    ep_effective,
                    base_url,
                    api_key,
                    allow_file_detail=allow_episode_detail,
                    stats=stats,
                )
                prepared_episodes.append((ep, ep_effective, episode_file))

            logger.info(
                f'Series {series_idx}/{total_series} — {label} — episodes 0/{episodes_to_process} checked · '
                f'{time.monotonic() - t_series:.1f}s',
                extra={'emoji_type': 'info'},
            )

            # Short DB write session after Arr HTTP for this series.
            sess = _ensure_session()
            stats['series_seen'] += 1
            series_row, series_created, series_changed = _upsert_series(sess, s_fields)
            if series_created:
                stats['series_created'] += 1
            else:
                stats['series_updated'] += 1

            season_rows_by_number: Dict[int, Season] = {}
            season_rollups: Dict[int, Dict[str, int | bool | str | None]] = {}
            season_overview_by_number: Dict[int, str] = {}

            last_ep_log_mono = time.monotonic()
            series_episodes_done = 0
            for ep, ep_effective, episode_file in prepared_episodes:
                season_number = int(ep.get('seasonNumber') or 0)
                season_row, season_created = _upsert_season(sess, series_row, season_number)
                season_rows_by_number[season_number] = season_row
                if season_created:
                    stats['seasons_created'] += 1

                ep_fields = _episode_fields(series_row, season_row, ep_effective, episode_file)

                overview = str(ep.get('overview') or '').strip()
                if overview and season_number not in season_overview_by_number:
                    season_overview_by_number[season_number] = overview

                rollup = season_rollups.setdefault(
                    season_number,
                    {'files': 0, 'episodes': 0, 'monitored': False, 'status': None},
                )
                rollup['episodes'] = int(rollup['episodes'] or 0) + 1
                if ep_fields.get('has_file'):
                    rollup['files'] = int(rollup['files'] or 0) + 1
                rollup['monitored'] = bool(rollup['monitored']) or bool(ep_fields.get('sonarr_monitored'))
                if not rollup.get('status') and ep_fields.get('sonarr_status'):
                    rollup['status'] = ep_fields.get('sonarr_status')

                stats['episodes_seen'] += 1
                ep_row, ep_created, ep_changed = _upsert_episode(sess, ep_fields)
                _inherit_season_policy_if_created(
                    sess,
                    series=series_row,
                    season=season_row,
                    episode=ep_row,
                    created=ep_created,
                )
                if ep_created:
                    stats['episodes_created'] += 1
                else:
                    stats['episodes_updated'] += 1
                if ep_created or ep_changed:
                    sess.flush()
                    touched_episode_ids.add(int(ep_row.id))

                series_episodes_done += 1
                n_done = int(series_episodes_done or 0)
                now_mono = time.monotonic()
                if episodes_to_process and n_done < episodes_to_process and (
                    n_done % _ep_log_every == 0
                    or (now_mono - last_ep_log_mono) >= _ep_log_min_interval_s
                ):
                    last_ep_log_mono = now_mono
                    logger.info(
                        f'Series {series_idx}/{total_series} — {label} — episodes {n_done}/{episodes_to_process} checked · '
                        f'{now_mono - t_series:.1f}s',
                        extra={'emoji_type': 'info'},
                    )

            _apply_season_remote_posters(
                season_rows_by_number,
                series_entry,
                session=sess,
                series_row=series_row,
            )
            for season_number, season_row in season_rows_by_number.items():
                rollup = season_rollups.get(season_number) or {}
                files_count = int(rollup.get('files') or 0)
                season_row.has_files = bool(files_count)
                season_row.seasonfile_count = files_count
                season_row.sonarr_monitored = bool(rollup.get('monitored'))
                if rollup.get('status'):
                    season_row.sonarr_status = str(rollup['status'])
                if season_overview_by_number.get(season_number):
                    season_row.sonarr_season_overview = season_overview_by_number[season_number]
                season_row.is_deleted = False
                sess.add(season_row)

            # Reconcile episodes that no longer exist in Sonarr for this series.
            # Keep behavior aligned with Sonarr as source-of-truth, even for catalog churn.
            stale_episode_rows = (
                sess.query(Episode.id)
                .join(Season, Episode.season_id == Season.id)
                .filter(
                    Season.series_id == int(series_row.id),
                    Episode.is_deleted == False,  # noqa: E712
                    Episode.sonarrid.isnot(None),
                    Episode.sonarrid.notin_(list(seen_episode_sonarr_ids)) if seen_episode_sonarr_ids else True,
                )
                .all()
            )
            stale_episode_ids = [int(r[0]) for r in stale_episode_rows if r and r[0] is not None]
            if stale_episode_ids:
                marked_missing = (
                    sess.query(Episode)
                    .filter(Episode.id.in_(stale_episode_ids))
                    .update({'is_deleted': True}, synchronize_session=False)
                )
                stats['episodes_marked_deleted'] += int(marked_missing or 0)
                for eid in stale_episode_ids:
                    touched_episode_ids.add(int(eid))

            if series_created or series_changed:
                for (eid,) in (
                    sess.query(Episode.id)
                    .join(Season, Episode.season_id == Season.id)
                    .filter(
                        Season.series_id == int(series_row.id),
                        Episode.is_deleted == False,  # noqa: E712
                    )
                    .all()
                ):
                    if eid is not None:
                        touched_episode_ids.add(int(eid))

            logger.info(
                f'Series {series_idx}/{total_series} — {label} — episodes '
                f'{int(series_episodes_done or 0)}/{episodes_to_process} checked · {time.monotonic() - t_series:.1f}s',
                extra={'emoji_type': 'info'},
            )
            sess.commit()
            _emit_progress(series_idx)

        stats['touched_episode_row_ids'] = sorted(touched_episode_ids)
        _emit_progress(total_series, force=True)
        return stats
    except Exception:
        if session is not None:
            session.rollback()
        raise
    finally:
        if session is not None:
            session.close()
