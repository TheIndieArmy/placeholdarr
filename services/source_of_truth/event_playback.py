from __future__ import annotations

import os
from services.app_timezone import local_today
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, or_, text
from sqlalchemy.orm.attributes import flag_modified

from core.config import settings
from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import Episode, Job, Movie, Placeholder, Season, Series
from services.source_of_truth.arr_api import (
    fetch_radarr_movie,
    fetch_sonarr_episodes,
    fetch_sonarr_series_item,
    set_radarr_movie_monitored,
    set_sonarr_episode_monitored,
    set_sonarr_series_monitored,
    trigger_radarr_movie_search,
    trigger_sonarr_search,
)
from services.library_future_semantics import (
    build_series_max_known_order_within_horizon,
    episode_is_future_for_playback_search,
    movie_is_future_for_playback_search,
)
from services.source_of_truth.status_intent import DisplayStatus, StatusIntent, StatusSource
from services.source_of_truth.status_orchestrator import StatusOrchestrator
from services.media_servers.jellyfin import get_jellyfin_file_path


PLAYBACK_FALLBACK_JOB_TYPE = 'playback_fallback'


def _instance_label_for_row(row: Any) -> str | None:
    """Telemetry label from the row's resolved instance_key."""
    key = _row_instance_key(row)
    return key or None


def _row_instance_key(row: Any) -> str:
    from services.catalog_identity import CATALOG_SOURCED_INSTANCE_KEY, is_reserved_instance_key

    raw = str(getattr(row, 'instance_key', '') or '').strip().lower()
    arr_type = 'radarr' if hasattr(row, 'tmdbid') else 'sonarr'
    if raw:
        # Keep catalog-sourced keys as-is; never canonicalize to primary Arr.
        if is_reserved_instance_key(raw):
            return CATALOG_SOURCED_INSTANCE_KEY
        inst = settings.resolve_arr_instance(arr_type, instance_key=raw)
        if inst and inst.get('instance_key'):
            canonical = str(inst.get('instance_key')).strip().lower()
            if canonical:
                return canonical
        if raw in {'4k', 'standard', 'radarr_4k', 'radarr_std', 'sonarr_4k', 'sonarr_std'}:
            mapped = _legacy_label_to_key(arr_type, raw.replace('radarr_', '').replace('sonarr_', ''))
            if mapped:
                return mapped
        return raw
    instance_id = str(getattr(row, 'instance_id', '') or '').strip().lower()
    if instance_id:
        if is_reserved_instance_key(instance_id):
            return CATALOG_SOURCED_INSTANCE_KEY
        inst = settings.resolve_arr_instance(arr_type, instance_id=instance_id)
        if inst and inst.get('instance_key'):
            return str(inst.get('instance_key')).strip().lower()
    return ''


def _instance_key_at_rank(arr_type: str, index: int) -> str | None:
    item = settings.ranked_arr_instance(arr_type, index)
    if not item:
        return None
    key = str(item.get('instance_key') or '').strip().lower()
    return key or None


def _legacy_label_to_key(arr_type: str, label: str) -> str | None:
    """Map legacy standard/4k labels to ranked instance keys (index 0 / 1)."""
    normalized = str(label or '').strip().lower()
    instances = settings.arr_instances_for_type(arr_type)
    if not instances:
        return normalized or None
    if normalized == 'standard':
        key = _instance_key_at_rank(arr_type, 0)
        if key:
            return key
        return str(instances[0].get('instance_key') or '').strip().lower() or normalized
    if normalized == '4k':
        key = _instance_key_at_rank(arr_type, 1)
        if key:
            return key
        if len(instances) > 1:
            k = str(instances[1].get('instance_key') or '').strip().lower()
            if k:
                return k
        return str(instances[0].get('instance_key') or '').strip().lower() or normalized
    return normalized or None


def _coerce_instance_key(arr_type: str, value: str | None) -> str | None:
    """Accept an instance_key or legacy standard/4k label."""
    raw = str(value or '').strip().lower()
    if not raw:
        return None
    if raw in {'standard', '4k'}:
        return _legacy_label_to_key(arr_type, raw)
    return raw


def _parse_instance_key_setting(raw: Any) -> list[str]:
    """Parse a Play Actions instance-key JSON/list setting into normalized keys."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        text = str(raw).strip()
        if not text:
            return []
        try:
            import json

            parsed = json.loads(text)
            if isinstance(parsed, list):
                items = parsed
            elif isinstance(parsed, bool):
                return []
            else:
                items = [parsed]
        except Exception:
            items = [part.strip() for part in text.split(',') if part.strip()]
    out: list[str] = []
    for item in items:
        key = str(item or '').strip().lower()
        if key and key not in out:
            out.append(key)
    return out


def _play_actions_setting_name(media_type: str, kind: str) -> str:
    prefix = 'MOVIE' if media_type == 'movie' else 'TV'
    mapping = {
        'always': f'{prefix}_PLAY_PLACEHOLDER_ALWAYS_INSTANCES',
        'fallback': f'{prefix}_PLAY_PLACEHOLDER_FALLBACK_INSTANCES',
        'real_also': f'{prefix}_PLAY_REAL_ALSO_INSTANCES',
    }
    return mapping[kind]


def _play_actions_keys(media_type: str, kind: str) -> list[str]:
    return _parse_instance_key_setting(getattr(settings, _play_actions_setting_name(media_type, kind), '[]'))


def _effective_fallback_keys(media_type: str) -> list[str]:
    """Play Actions Fallback keys for this media type only.

    Empty means Fallback Off for that type. Do not consult the shared
    ENABLE_PLAYBACK_FALLBACK_SEARCH flag (it can be true because the other
    media type has Fallback rows).
    """
    return _play_actions_keys(media_type, 'fallback')


def _rank_filter_keys(media_type: str, wanted: set[str]) -> list[str]:
    """Return wanted keys in ARR Integrations list order."""
    from services.playback_routing import get_candidate_instances_for_movie, get_candidate_instances_for_tv

    ranking = (
        get_candidate_instances_for_movie()
        if media_type == 'movie'
        else get_candidate_instances_for_tv()
    )
    ordered: list[str] = []
    for key in ranking or []:
        normalized = str(key or '').strip().lower()
        if normalized and normalized in wanted and normalized not in ordered:
            ordered.append(normalized)
    for key in wanted:
        if key not in ordered:
            ordered.append(key)
    return ordered


def _fallback_timeout_minutes() -> int:
    try:
        return max(0, int(getattr(settings, 'PLAYBACK_FALLBACK_TIMEOUT_MINUTES', 30) or 30))
    except Exception:
        return 30


def _fallback_enabled(*, media_type: str | None = None) -> bool:
    """Delayed Fallback tries require a positive timeout and a non-empty per-type Fallback queue."""
    if _fallback_timeout_minutes() <= 0:
        return False
    if media_type in {'movie', 'tv', 'episode'}:
        mt = 'movie' if media_type == 'movie' else 'tv'
        return bool(_effective_fallback_keys(mt))
    return bool(_effective_fallback_keys('movie') or _effective_fallback_keys('tv'))


def _resolve_endpoint(content_type: str, *, instance_key: str | None = None) -> tuple[str, str]:
    arr_type = 'radarr' if content_type == 'movie' else 'sonarr'
    key = str(instance_key or '').strip().lower()
    if not key:
        return '', ''
    return settings.resolve_arr_endpoint(arr_type, instance_key=key)


def _normalize_path(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return os.path.normpath(text)


def _path_is_within_root(path: str | None, root: str | None) -> bool:
    norm_path = _normalize_path(path)
    norm_root = _normalize_path(root)
    if not norm_path or not norm_root:
        return False
    try:
        return os.path.commonpath([norm_path, norm_root]) == norm_root
    except Exception:
        return False


def _match_instance_key_from_path(path: str | None, *, arr_type: str) -> str | None:
    """Match a played file path to an instance_key.

    Returns a single key, ``all`` when ambiguous / shared, or ``None`` when unmatched.
    Longest matching dest folder wins when multiple map rows apply.
    Unmapped paths under the default library folder map to ranking index 0.
    Media-server path mappings are applied first so Tautulli/Plex remote paths
    can match Placeholdarr-local destination folders.
    """
    if not path:
        return None
    arr = str(arr_type or '').strip().lower()
    if arr not in {'radarr', 'sonarr'}:
        return None

    try:
        from services.media_path_mappings import apply_media_server_path_mappings

        mapped = apply_media_server_path_mappings(path)
        path = _normalize_path(mapped) or path
    except Exception:
        path = _normalize_path(path) or path

    try:
        from services.library_destinations import parse_library_destination_map

        scored: list[tuple[int, str]] = []
        for row in parse_library_destination_map():
            if str(row.get('arr_type') or '').lower() != arr:
                continue
            dest = str(row.get('dest_folder') or '')
            norm_dest = _normalize_path(dest)
            if not norm_dest or not _path_is_within_root(path, dest):
                continue
            key = str(row.get('instance_key') or '').strip().lower()
            if not key:
                continue
            scored.append((len(norm_dest), key))

        if scored:
            best_len = max(length for length, _ in scored)
            unique = list(dict.fromkeys(key for length, key in scored if length == best_len))
            if len(unique) == 1:
                return unique[0]
            if len(unique) > 1:
                return 'all'
            return None

        matched: list[str] = []
        if arr == 'sonarr':
            primary_folder = str(getattr(settings, 'TV_LIBRARY_FOLDER', '') or '')
        else:
            primary_folder = str(getattr(settings, 'MOVIE_LIBRARY_FOLDER', '') or '')

        default_key = _instance_key_at_rank(arr, 0)
        # Unmapped paths under the default dest use the first ranked instance.
        # Other instances require the dest map for path→instance matching.
        if default_key and primary_folder and _path_is_within_root(path, primary_folder):
            matched.append(default_key)

        unique = list(dict.fromkeys(matched))
        if len(unique) == 1:
            return unique[0]
        if len(unique) > 1:
            return 'all'
        return None
    except Exception:
        matched = []
        default_key = _instance_key_at_rank(arr, 0)
        if arr == 'sonarr':
            default_folder = getattr(settings, 'TV_LIBRARY_FOLDER', '')
        else:
            default_folder = getattr(settings, 'MOVIE_LIBRARY_FOLDER', '')
        if default_key and default_folder and _path_is_within_root(path, default_folder):
            matched.append(default_key)
        unique = list(dict.fromkeys(matched))
        if len(unique) == 1:
            return unique[0]
        if len(unique) > 1:
            return 'all'
        return None


def _match_tv_instance_from_path(path: str | None) -> str | None:
    """Match a played TV path to an instance_key (or ``all`` / ``None``)."""
    return _match_instance_key_from_path(path, arr_type='sonarr')


def _match_movie_instance_from_path(path: str | None) -> str | None:
    """Match a played movie path to an instance_key (or ``all`` / ``None``)."""
    return _match_instance_key_from_path(path, arr_type='radarr')


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except Exception:
        return None


def _extract_movie_tmdb_id(payload: dict[str, Any]) -> int | None:
    movie = payload.get('movie') if isinstance(payload.get('movie'), dict) else {}
    metadata = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}
    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    media_ids = media.get('ids') if isinstance(media.get('ids'), dict) else {}
    item = payload.get('Item') if isinstance(payload.get('Item'), dict) else {}
    provider_ids = item.get('ProviderIds') if isinstance(item.get('ProviderIds'), dict) else {}
    return (
        _as_int(movie.get('tmdbId'))
        or _as_int(payload.get('tmdbId'))
        or _as_int(payload.get('tmdb_id'))
        or _as_int(metadata.get('tmdbId'))
        or _as_int(media_ids.get('tmdb'))
        or _as_int(media_ids.get('tmdbId'))
        or _as_int(payload.get('Provider_tmdb'))
        or _as_int(provider_ids.get('Tmdb'))
        or _as_int(provider_ids.get('tmdb'))
    )


def _extract_movie_radarr_id(payload: dict[str, Any]) -> int | None:
    movie = payload.get('movie') if isinstance(payload.get('movie'), dict) else {}
    return (
        _as_int(movie.get('id'))
        or _as_int(payload.get('movieId'))
        or _as_int(payload.get('movie_id'))
    )


def _extract_series_ids(payload: dict[str, Any]) -> tuple[int | None, int | None]:
    series = payload.get('series') if isinstance(payload.get('series'), dict) else {}
    metadata = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}
    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    media_ids = media.get('ids') if isinstance(media.get('ids'), dict) else {}
    item = payload.get('Item') if isinstance(payload.get('Item'), dict) else {}
    provider_ids = item.get('ProviderIds') if isinstance(item.get('ProviderIds'), dict) else {}

    sonarr_id = (
        _as_int(series.get('id'))
        or _as_int(payload.get('seriesId'))
        or _as_int(payload.get('series_id'))
        or _as_int(item.get('ProviderIds', {}).get('sonarr'))
        or _as_int(item.get('ProviderIds', {}).get('Sonarr'))
    )
    tvdb_id = (
        _as_int(series.get('tvdbId'))
        or _as_int(series.get('tvdbid'))
        or _as_int(payload.get('tvdbId'))
        or _as_int(payload.get('tvdb_id'))
        or _as_int(metadata.get('tvdbId'))
        or _as_int(media_ids.get('tvdb'))
        or _as_int(media_ids.get('tvdbId'))
        or _as_int(payload.get('Provider_tvdb'))
        or _as_int(provider_ids.get('Tvdb'))
        or _as_int(provider_ids.get('tvdb'))
    )
    return sonarr_id, tvdb_id


def _extract_imdb_id(payload: dict[str, Any]) -> str | None:
    movie = payload.get('movie') if isinstance(payload.get('movie'), dict) else {}
    series = payload.get('series') if isinstance(payload.get('series'), dict) else {}
    metadata = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}
    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    media_ids = media.get('ids') if isinstance(media.get('ids'), dict) else {}
    item = payload.get('Item') if isinstance(payload.get('Item'), dict) else {}
    provider_ids = item.get('ProviderIds') if isinstance(item.get('ProviderIds'), dict) else {}
    candidates = [
        movie.get('imdbId'),
        movie.get('imdbid'),
        series.get('imdbId'),
        series.get('imdbid'),
        payload.get('imdbId'),
        payload.get('imdb_id'),
        metadata.get('imdbId'),
        metadata.get('imdbid'),
        media_ids.get('imdb'),
        media_ids.get('imdbId'),
        payload.get('Provider_imdb'),
        provider_ids.get('Imdb'),
        provider_ids.get('imdb'),
    ]
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _extract_season_episode(payload: dict[str, Any]) -> tuple[int | None, int | None]:
    ep = payload.get('episode') if isinstance(payload.get('episode'), dict) else {}
    metadata = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}
    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    item = payload.get('Item') if isinstance(payload.get('Item'), dict) else {}

    season = (
        _as_int(ep.get('seasonNumber'))
        or _as_int(payload.get('seasonNumber'))
        or _as_int(payload.get('SeasonNumber'))
        or _as_int(payload.get('season_number'))
        or _as_int(metadata.get('seasonNumber'))
        or _as_int(media.get('seasonNumber'))
        or _as_int(media.get('season_number'))
        or _as_int(media.get('season_num'))
        or _as_int(item.get('ParentIndexNumber'))
    )
    episode = (
        _as_int(ep.get('episodeNumber'))
        or _as_int(payload.get('episodeNumber'))
        or _as_int(payload.get('EpisodeNumber'))
        or _as_int(payload.get('episode_number'))
        or _as_int(metadata.get('episodeNumber'))
        or _as_int(media.get('episodeNumber'))
        or _as_int(media.get('episode_number'))
        or _as_int(media.get('episode_num'))
        or _as_int(item.get('IndexNumber'))
    )
    return season, episode


def _extract_file_path(payload: dict[str, Any]) -> str | None:
    candidates = [
        payload.get('file_path'),
        payload.get('filePath'),
        payload.get('path'),
        payload.get('fullPath'),
        payload.get('full_path'),
        payload.get('media_path'),
    ]

    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    if media:
        candidates.extend([
            media.get('path'),
            media.get('filePath'),
            media.get('file_path'),
            media.get('fullPath'),
            media.get('full_path'),
        ])
        media_file_info = media.get('file_info') if isinstance(media.get('file_info'), dict) else {}
        if media_file_info:
            candidates.extend([
                media_file_info.get('path'),
                media_file_info.get('filePath'),
                media_file_info.get('file_path'),
                media_file_info.get('fullPath'),
                media_file_info.get('full_path'),
            ])

    metadata = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}
    if metadata:
        candidates.extend([
            metadata.get('path'),
            metadata.get('filePath'),
            metadata.get('file_path'),
            metadata.get('fullPath'),
            metadata.get('full_path'),
        ])

    item = payload.get('Item') if isinstance(payload.get('Item'), dict) else {}
    if item:
        candidates.extend([
            item.get('Path'),
            item.get('path'),
        ])

    playback_info = payload.get('PlaybackInfo') if isinstance(payload.get('PlaybackInfo'), dict) else {}
    media_source = playback_info.get('MediaSource') if isinstance(playback_info.get('MediaSource'), dict) else {}
    if media_source:
        candidates.extend([
            media_source.get('Path'),
            media_source.get('path'),
        ])

    for value in candidates:
        normalized = _normalize_path(value)
        if normalized:
            return normalized
    return None


def _extract_plex_rating_key(payload: dict[str, Any]) -> str | None:
    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    media_ids = media.get('ids') if isinstance(media.get('ids'), dict) else {}
    metadata = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}
    plex_meta = payload.get('Metadata') if isinstance(payload.get('Metadata'), dict) else {}
    payload_ids = payload.get('ids') if isinstance(payload.get('ids'), dict) else {}
    data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
    data_media = data.get('media') if isinstance(data.get('media'), dict) else {}

    candidates = [
        media_ids.get('plex'),
        media_ids.get('ratingKey'),
        media_ids.get('rating_key'),
        media.get('ratingKey'),
        media.get('rating_key'),
        payload_ids.get('plex'),
        payload_ids.get('ratingKey'),
        payload_ids.get('rating_key'),
        payload.get('ratingKey'),
        payload.get('rating_key'),
        payload.get('plex_id'),
        metadata.get('ratingKey'),
        metadata.get('rating_key'),
        plex_meta.get('ratingKey'),
        data_media.get('ratingKey'),
        data_media.get('rating_key'),
    ]
    for val in candidates:
        if val is not None:
            s = str(val).strip()
            if s and s != "0":
                return s
    return None


def _extract_jellyfin_item_id(payload: dict[str, Any]) -> str | None:
    item = payload.get('Item') if isinstance(payload.get('Item'), dict) else {}
    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    media_ids = media.get('ids') if isinstance(media.get('ids'), dict) else {}
    payload_ids = payload.get('ids') if isinstance(payload.get('ids'), dict) else {}
    candidates = [
        payload.get('ItemId'),
        payload.get('itemId'),
        payload.get('jellyfin_id'),
        payload_ids.get('jellyfin'),
        media_ids.get('jellyfin'),
        item.get('Id'),
        item.get('id'),
    ]
    for val in candidates:
        if val is not None:
            s = str(val).strip()
            if s:
                return s
    return None


def _extract_declared_media_type(payload: dict[str, Any]) -> str | None:
    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    item = payload.get('Item') if isinstance(payload.get('Item'), dict) else {}
    candidates = [
        payload.get('media_type'),
        payload.get('mediaType'),
        payload.get('type'),
        payload.get('ItemType'),
        media.get('type'),
        media.get('media_type'),
        item.get('Type'),
        item.get('MediaType'),
    ]
    for value in candidates:
        if not isinstance(value, str):
            continue
        normalized = value.strip().lower()
        if normalized in {'movie', 'episode'}:
            return normalized
        if normalized in {'show', 'episodefile', 'tv', 'tvshow', 'season'}:
            return 'episode'
        if normalized in {'film'}:
            return 'movie'
    return None


def _dedupe_rows(rows: list[Any]) -> list[Any]:
    deduped: dict[int, Any] = {}
    for row in rows:
        row_id = getattr(row, 'id', None)
        if row_id is None:
            continue
        deduped[int(row_id)] = row
    return list(deduped.values())


def _movie_matches_file_path(session, movie: Movie, file_path: str | None) -> bool:
    fp = _normalize_path(file_path)
    if not fp:
        return False
    if _normalize_path(getattr(movie, 'radarr_filepath', None)) == fp:
        return True
    if _normalize_path(getattr(movie, 'placeholder_filepath', None)) == fp:
        return True
    mid = int(getattr(movie, 'id', 0) or 0)
    if not mid:
        return False
    return bool(
        session.query(Placeholder.id)
        .filter(Placeholder.movie_id == mid, Placeholder.path == fp)
        .first()
    )


def _episode_matches_file_path(session, episode: Episode, file_path: str | None) -> bool:
    fp = _normalize_path(file_path)
    if not fp:
        return False
    if _normalize_path(getattr(episode, 'sonarr_filepath', None)) == fp:
        return True
    if _normalize_path(getattr(episode, 'placeholder_filepath', None)) == fp:
        return True
    eid = int(getattr(episode, 'id', 0) or 0)
    if not eid:
        return False
    return bool(
        session.query(Placeholder.id)
        .filter(Placeholder.episode_id == eid, Placeholder.path == fp)
        .first()
    )


def _movies_for_media_id_stamp(session, movie_rows: list[Movie], context: dict[str, Any]) -> list[Movie]:
    """Restrict plex/jellyfin ID seeding to the path-matched Arr row when possible."""
    path_info = context.get('path_info') if isinstance(context.get('path_info'), dict) else {}
    movie_id = path_info.get('movie_id')
    if movie_id is not None:
        try:
            want = int(movie_id)
        except (TypeError, ValueError):
            want = None
        if want is not None:
            matched = [row for row in movie_rows if int(getattr(row, 'id', 0) or 0) == want]
            if matched:
                return matched
    file_path = context.get('file_path')
    if not _normalize_path(file_path):
        return []
    return [row for row in movie_rows if _movie_matches_file_path(session, row, file_path)]


def _episodes_for_media_id_stamp(
    session,
    episodes: list[Episode],
    *,
    file_path: str | None,
    season_number: int | None = None,
    episode_number: int | None = None,
) -> list[Episode]:
    """Prefer path-matched episodes; otherwise keep S/E (or single-target) fallback."""
    if _normalize_path(file_path):
        path_matched = [ep for ep in episodes if _episode_matches_file_path(session, ep, file_path)]
        if path_matched:
            return path_matched
        return []
    out: list[Episode] = []
    for ep in episodes:
        if season_number is not None and episode_number is not None:
            if ep.season_number == season_number and ep.episode_number == episode_number:
                out.append(ep)
        elif len(episodes) == 1:
            out.append(ep)
    return out


def _stamp_movie_media_ids(
    session,
    rows: list[Movie],
    *,
    plex_key: str,
    jelly_key: str,
    playback_kind: str | None = None,
) -> None:
    """Seed media-server ids from a playback payload.

    Placeholder plays may cache the dummy-library rating key on ``plex_dummy_id``
    (and mirror ``plex_id`` for legacy readers). Real-file plays only update
    ``plex_id`` so later status projection cannot lock text onto the real library
    item via a stamped ``plex_dummy_id``.
    """
    if not plex_key and not jelly_key:
        return
    kind = str(playback_kind or "").strip().lower()
    for row in rows:
        changed = False
        if plex_key:
            if kind == "real":
                if row.plex_id != plex_key:
                    row.plex_id = plex_key
                    changed = True
            elif kind == "placeholder":
                if row.plex_dummy_id != plex_key or row.plex_id != plex_key:
                    row.plex_dummy_id = plex_key
                    row.plex_id = plex_key
                    changed = True
            # Unknown kind: do not stamp Plex keys (avoids poisoning dummy cache).
        if jelly_key and getattr(row, 'jellyfin_id', None) != jelly_key:
            row.jellyfin_id = jelly_key
            changed = True
        if changed:
            row.updated_at = func.now()
            session.add(row)


def _stamp_episode_media_ids(
    session,
    episodes: list[Episode],
    *,
    plex_key: str,
    jelly_key: str,
    playback_kind: str | None = None,
) -> None:
    """Seed episode media-server ids; see ``_stamp_movie_media_ids`` for kind rules."""
    if not plex_key and not jelly_key:
        return
    kind = str(playback_kind or "").strip().lower()
    for ep in episodes:
        changed = False
        if plex_key:
            if kind == "real":
                if ep.plex_id != plex_key:
                    ep.plex_id = plex_key
                    changed = True
            elif kind == "placeholder":
                if ep.plex_dummy_id != plex_key or ep.plex_id != plex_key:
                    ep.plex_dummy_id = plex_key
                    ep.plex_id = plex_key
                    changed = True
        if jelly_key and getattr(ep, 'jellyfin_id', None) != jelly_key:
            ep.jellyfin_id = jelly_key
            changed = True
        if changed:
            ep.updated_at = func.now()
            session.add(ep)


def _resolve_media_from_path(session, path: str | None) -> dict[str, Any]:
    file_path = _normalize_path(path)
    if not file_path:
        return {'media_type': 'unknown', 'playback_kind': 'unknown'}

    movie_row = (
        session.query(Movie)
        .filter(
            or_(
                Movie.radarr_filepath == file_path,
                Movie.placeholder_filepath == file_path,
            )
        )
        .first()
    )
    if movie_row:
        playback_kind = 'real' if _normalize_path(getattr(movie_row, 'radarr_filepath', None)) == file_path else 'placeholder'
        return {
            'media_type': 'movie',
            'playback_kind': playback_kind,
            'tmdb_id': int(movie_row.tmdbid) if getattr(movie_row, 'tmdbid', None) else None,
            'movie_id': int(movie_row.id),
            'matched_instance': _instance_label_for_row(movie_row),
        }

    episode_row = (
        session.query(Episode)
        .join(Season, Episode.season_id == Season.id)
        .join(Series, Season.series_id == Series.id)
        .filter(
            or_(
                Episode.sonarr_filepath == file_path,
                Episode.placeholder_filepath == file_path,
            )
        )
        .first()
    )
    if episode_row:
        series_row = episode_row.season.series if episode_row.season else None
        playback_kind = 'real' if _normalize_path(getattr(episode_row, 'sonarr_filepath', None)) == file_path else 'placeholder'
        return {
            'media_type': 'episode',
            'playback_kind': playback_kind,
            'tvdb_id': int(series_row.tvdbid) if series_row and getattr(series_row, 'tvdbid', None) else None,
            'season_number': int(episode_row.season.season_number) if episode_row.season else None,
            'episode_number': int(episode_row.episode_number) if getattr(episode_row, 'episode_number', None) else None,
            'series_id': int(series_row.id) if series_row else None,
            'matched_instance': _instance_label_for_row(series_row) if series_row else None,
        }

    ph_row = session.query(Placeholder).filter(Placeholder.path == file_path).first()
    if ph_row:
        if getattr(ph_row, 'movie_id', None):
            movie = session.query(Movie).filter(Movie.id == int(ph_row.movie_id)).first()
            if movie:
                return {
                    'media_type': 'movie',
                    'playback_kind': 'placeholder',
                    'tmdb_id': int(movie.tmdbid) if getattr(movie, 'tmdbid', None) else None,
                    'movie_id': int(movie.id),
                    'matched_instance': _instance_label_for_row(movie),
                }
        if getattr(ph_row, 'episode_id', None):
            ep = (
                session.query(Episode)
                .join(Season, Episode.season_id == Season.id)
                .join(Series, Season.series_id == Series.id)
                .filter(Episode.id == int(ph_row.episode_id))
                .first()
            )
            if ep:
                series = ep.season.series if ep.season else None
                return {
                    'media_type': 'episode',
                    'playback_kind': 'placeholder',
                    'tvdb_id': int(series.tvdbid) if series and getattr(series, 'tvdbid', None) else None,
                    'season_number': int(ep.season.season_number) if ep.season else None,
                    'episode_number': int(ep.episode_number) if getattr(ep, 'episode_number', None) else None,
                    'series_id': int(series.id) if series else None,
                    'matched_instance': _instance_label_for_row(series) if series else None,
                }
        # Series / season density stubs: Placeholder has series_id, no episode_id.
        if getattr(ph_row, 'series_id', None):
            from services.source_of_truth.tv_density import (
                PLACEHOLDER_KIND_SEASON_STUB,
                PLACEHOLDER_KIND_SERIES_STUB,
            )

            series = session.query(Series).filter(Series.id == int(ph_row.series_id)).first()
            if series:
                kind = str(getattr(ph_row, 'placeholder_kind', '') or '')
                season_number = 1
                episode_number = 1
                if kind == PLACEHOLDER_KIND_SEASON_STUB and getattr(ph_row, 'season_id', None):
                    season = session.query(Season).filter(Season.id == int(ph_row.season_id)).first()
                    if season is not None and getattr(season, 'season_number', None) is not None:
                        season_number = int(season.season_number)
                return {
                    'media_type': 'episode',
                    'playback_kind': 'placeholder',
                    'tvdb_id': int(series.tvdbid) if getattr(series, 'tvdbid', None) else None,
                    'season_number': season_number,
                    'episode_number': episode_number,
                    'series_id': int(series.id),
                    'matched_instance': _instance_label_for_row(series),
                    'file_path': file_path,
                    'density_stub_kind': (
                        'season' if kind == PLACEHOLDER_KIND_SEASON_STUB else 'series'
                        if kind in {PLACEHOLDER_KIND_SERIES_STUB, PLACEHOLDER_KIND_SEASON_STUB}
                        else None
                    ),
                }

    return {'media_type': 'unknown', 'playback_kind': 'unknown'}


def _playback_kind_from_episode_row(episode_row: Episode) -> str:
    """Infer real vs placeholder from Sonarr/FS flags when webhook path did not match stored paths."""
    hf = bool(getattr(episode_row, 'has_file', False))
    hp = bool(getattr(episode_row, 'has_placeholder', False))
    if hf and not hp:
        return 'real'
    if hp and not hf:
        return 'placeholder'
    if hf and hp:
        return 'real'
    sn = _normalize_path(getattr(episode_row, 'sonarr_filepath', None))
    ph = _normalize_path(getattr(episode_row, 'placeholder_filepath', None))
    if sn and not ph:
        return 'real'
    if ph and not sn:
        return 'placeholder'
    return 'unknown'


def _playback_kind_from_movie_row(movie_row: Movie) -> str:
    hf = bool(getattr(movie_row, 'has_file', False))
    hp = bool(getattr(movie_row, 'has_placeholder', False))
    if hf and not hp:
        return 'real'
    if hp and not hf:
        return 'placeholder'
    if hf and hp:
        return 'real'
    rp = _normalize_path(getattr(movie_row, 'radarr_filepath', None))
    pp = _normalize_path(getattr(movie_row, 'placeholder_filepath', None))
    if rp and not pp:
        return 'real'
    if pp and not rp:
        return 'placeholder'
    return 'unknown'


def _try_resolve_episode_from_catalog_ids(
    session,
    *,
    tvdb_id: int | None,
    sonarr_series_id: int | None,
    season_number: int | None,
    episode_number: int | None,
) -> dict[str, Any] | None:
    if season_number is None or episode_number is None:
        return None
    if tvdb_id is None and sonarr_series_id is None:
        return None

    def _pack(episode_row: Episode) -> dict[str, Any]:
        series_row = episode_row.season.series if episode_row.season else None
        return {
            'media_type': 'episode',
            'playback_kind': _playback_kind_from_episode_row(episode_row),
            'tvdb_id': int(series_row.tvdbid) if series_row and getattr(series_row, 'tvdbid', None) else None,
            'season_number': int(episode_row.season.season_number) if episode_row.season else None,
            'episode_number': int(episode_row.episode_number) if getattr(episode_row, 'episode_number', None) is not None else None,
            'series_id': int(series_row.id) if series_row else None,
            'matched_instance': _instance_label_for_row(series_row) if series_row else None,
        }

    q = (
        session.query(Episode)
        .join(Season, Episode.season_id == Season.id)
        .join(Series, Season.series_id == Series.id)
        .filter(
            Episode.is_deleted == False,  # noqa: E712
            Series.is_deleted == False,  # noqa: E712
            Season.season_number == season_number,
            Episode.episode_number == episode_number,
        )
    )
    if tvdb_id is not None:
        q = q.filter(Series.tvdbid == int(tvdb_id))
    else:
        q = q.filter(Series.sonarrid == int(sonarr_series_id))
    rows = q.all()
    if not rows and tvdb_id is not None:
        # Tracearr/Plex often put the *episode* TVDB Guid on the item, not the series id.
        rows = (
            session.query(Episode)
            .join(Season, Episode.season_id == Season.id)
            .join(Series, Season.series_id == Series.id)
            .filter(
                Episode.is_deleted == False,  # noqa: E712
                Series.is_deleted == False,  # noqa: E712
                Episode.sonarr_episode_tvdbid == int(tvdb_id),
                Season.season_number == season_number,
                Episode.episode_number == episode_number,
            )
            .all()
        )
    if not rows:
        return None
    if len(rows) > 1:
        ph_candidates = [e for e in rows if bool(e.has_placeholder) and not bool(e.has_file)]
        episode_row = ph_candidates[0] if ph_candidates else rows[0]
        logger.debug(
            'playback catalog id match: multiple episodes for tvdb/sonarr+S+E; '
            f'picked episode_id={getattr(episode_row, "id", None)}',
            extra={'emoji_type': 'debug'},
        )
    else:
        episode_row = rows[0]
    return _pack(episode_row)


def _try_resolve_movie_from_catalog_ids(session, *, tmdb_id: int | None, imdb_id: str | None) -> dict[str, Any] | None:
    if tmdb_id is None and not imdb_id:
        return None
    q = session.query(Movie).filter(Movie.is_deleted == False)  # noqa: E712
    if tmdb_id is not None:
        q = q.filter(Movie.tmdbid == int(tmdb_id))
    else:
        q = q.filter(Movie.imdbid == imdb_id)
    rows = q.all()
    if not rows:
        return None
    if len(rows) > 1:
        ph_candidates = [m for m in rows if bool(m.has_placeholder) and not bool(m.has_file)]
        movie_row = ph_candidates[0] if ph_candidates else rows[0]
        logger.debug(
            'playback catalog id match: multiple movies for tmdb/imdb; '
            f'picked movie_id={getattr(movie_row, "id", None)}',
            extra={'emoji_type': 'debug'},
        )
    else:
        movie_row = rows[0]
    return {
        'media_type': 'movie',
        'playback_kind': _playback_kind_from_movie_row(movie_row),
        'tmdb_id': int(movie_row.tmdbid) if getattr(movie_row, 'tmdbid', None) else None,
        'movie_id': int(movie_row.id),
        'matched_instance': _instance_label_for_row(movie_row),
    }


def _merge_path_info_with_catalog_ids(
    session,
    path_info: dict[str, Any],
    *,
    tmdb_id: int | None,
    tvdb_id: int | None,
    imdb_id: str | None,
    sonarr_series_id: int | None,
    season_number: int | None,
    episode_number: int | None,
    declared_media_type: str | None,
) -> dict[str, Any]:
    """When path equality fails (Docker / different roots), resolve row + playback_kind from catalog IDs."""
    pk = str(path_info.get('playback_kind') or 'unknown')
    if pk not in ('unknown', '', 'none', 'None'):
        return path_info
    merged = dict(path_info)

    episode_first = declared_media_type == 'episode' or (
        season_number is not None and episode_number is not None and (tvdb_id is not None or sonarr_series_id is not None)
    )
    if episode_first:
        cat = _try_resolve_episode_from_catalog_ids(
            session,
            tvdb_id=tvdb_id,
            sonarr_series_id=sonarr_series_id,
            season_number=season_number,
            episode_number=episode_number,
        )
        if cat:
            logger.info(
                f"playback catalog match episode tvdb={tvdb_id} sonarr_series={sonarr_series_id} "
                f"S{season_number}E{episode_number} kind={cat.get('playback_kind')}",
                extra={'emoji_type': 'playback'},
            )
            merged.update(cat)
            return merged

    # Movie: avoid treating a *series* TMDB on episode payloads as a movie id.
    if declared_media_type == 'movie' or (
        declared_media_type != 'episode' and tvdb_id is None and season_number is None and episode_number is None and (tmdb_id is not None or imdb_id)
    ):
        cat = _try_resolve_movie_from_catalog_ids(session, tmdb_id=tmdb_id, imdb_id=imdb_id)
        if cat:
            logger.info(
                f"playback catalog match movie tmdb={tmdb_id} imdb={imdb_id} kind={cat.get('playback_kind')}",
                extra={'emoji_type': 'playback'},
            )
            merged.update(cat)
            return merged

    return merged


def _payload_indicates_placeholdarr_stub(payload: dict[str, Any]) -> bool:
    """True when Tracearr/Tautulli text marks a Placeholdarr density placeholder play."""
    from services.source_of_truth.tv_density import text_marks_density_placeholder

    media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
    data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
    data_media = data.get('media') if isinstance(data.get('media'), dict) else {}
    chunks = [
        media.get('subtitle'),
        media.get('title'),
        data_media.get('subtitle'),
        data_media.get('title'),
        payload.get('title'),
    ]
    blob = ' '.join(str(c or '') for c in chunks)
    return text_marks_density_placeholder(blob)


def _enrich_ids_and_path_from_plex_rating_key(
    *,
    plex_id: str | None,
    file_path: str | None,
    tmdb_id: int | None,
    tvdb_id: int | None,
    imdb_id: str | None,
    season_number: int | None,
    episode_number: int | None,
    declared_media_type: str | None,
) -> dict[str, Any]:
    """Fill missing path / Guids / S/E from Plex when the webhook is thin."""
    out: dict[str, Any] = {
        'file_path': file_path,
        'tmdb_id': tmdb_id,
        'tvdb_id': tvdb_id,
        'imdb_id': imdb_id,
        'season_number': season_number,
        'episode_number': episode_number,
        'declared_media_type': declared_media_type,
    }
    needs_ids = (tmdb_id is None and tvdb_id is None and not imdb_id) or not file_path
    if not plex_id or not needs_ids:
        return out
    try:
        from services.media_servers.plex import fetch_plex_item_playback_hints

        hints = fetch_plex_item_playback_hints(plex_id)
    except Exception as exc:
        logger.debug(
            f"Plex ratingKey enrichment skipped: {type(exc).__name__}: {exc}",
            extra={'emoji_type': 'debug'},
        )
        return out
    if not hints:
        return out
    logger.info(
        f"playback Plex ratingKey enrich rating_key={plex_id} "
        f"tvdb={hints.get('tvdb_id')} tmdb={hints.get('tmdb_id')} "
        f"path={'yes' if hints.get('file_path') else 'no'}",
        extra={'emoji_type': 'playback'},
    )
    if not out['file_path'] and hints.get('file_path'):
        out['file_path'] = _normalize_path(hints['file_path'])
    if out['tmdb_id'] is None and hints.get('tmdb_id') is not None:
        out['tmdb_id'] = int(hints['tmdb_id'])
    if out['tvdb_id'] is None and hints.get('tvdb_id') is not None:
        out['tvdb_id'] = int(hints['tvdb_id'])
    if not out['imdb_id'] and hints.get('imdb_id'):
        out['imdb_id'] = str(hints['imdb_id'])
    if out['season_number'] is None and hints.get('season_number') is not None:
        out['season_number'] = int(hints['season_number'])
    if out['episode_number'] is None and hints.get('episode_number') is not None:
        out['episode_number'] = int(hints['episode_number'])
    if not out['declared_media_type'] and hints.get('media_type') in {'movie', 'episode'}:
        out['declared_media_type'] = str(hints['media_type'])
    return out


def _upgrade_unknown_kind_via_density_stub(
    session,
    path_info: dict[str, Any],
    payload: dict[str, Any],
    *,
    season_number: int | None,
    episode_number: int | None,
) -> dict[str, Any]:
    """When catalog match leaves kind unknown, treat active density stubs as placeholder."""
    pk = str(path_info.get('playback_kind') or 'unknown')
    if pk not in ('unknown', '', 'none', 'None'):
        return path_info

    series_id = path_info.get('series_id')
    tvdb_id = path_info.get('tvdb_id')
    imdb_id = _extract_imdb_id(payload)
    series_row: Series | None = None
    if series_id is not None:
        series_row = session.query(Series).filter(Series.id == int(series_id), Series.is_deleted == False).first()  # noqa: E712
    if series_row is None and tvdb_id is not None:
        series_row = (
            session.query(Series)
            .filter(Series.tvdbid == int(tvdb_id), Series.is_deleted == False)  # noqa: E712
            .order_by(Series.id.desc())
            .first()
        )
    if series_row is None and imdb_id:
        series_row = (
            session.query(Series)
            .filter(Series.imdbid == imdb_id, Series.is_deleted == False)  # noqa: E712
            .order_by(Series.id.desc())
            .first()
        )
    if series_row is None:
        return path_info

    from services.source_of_truth.tv_density import density_uses_season_stub, density_uses_series_stub

    stub_marker = _payload_indicates_placeholdarr_stub(payload)
    season_stub = None
    stub_path = path_info.get('file_path')
    if density_uses_season_stub(series_row):
        if stub_path:
            season_stub = _find_active_season_density_stub(
                session,
                series_id=int(series_row.id),
                file_path=stub_path,
            )
        if season_stub is None and season_number is not None and (stub_marker or episode_number == 1):
            season = (
                session.query(Season)
                .filter(Season.series_id == int(series_row.id), Season.season_number == int(season_number))
                .first()
            )
            if season is not None:
                season_stub = _find_active_season_density_stub(session, season_id=int(season.id))

    series_stub = None
    if season_stub is None and density_uses_series_stub(series_row):
        series_stub = _find_active_series_density_stub(session, int(series_row.id))
    if season_stub is None and series_stub is None:
        return path_info

    # Prefer explicit stub markers; otherwise only when SxxE01 matches stub convention.
    if not stub_marker:
        if episode_number != 1:
            return path_info
        if season_stub is None and (season_number not in (None, 1)):
            return path_info
        if season_stub is not None and season_number is not None:
            season = session.query(Season).filter(Season.id == int(season_stub.season_id)).first() if getattr(season_stub, 'season_id', None) else None
            if season is not None and int(getattr(season, 'season_number', -1)) != int(season_number):
                return path_info

    stub = season_stub or series_stub
    merged = dict(path_info)
    merged['playback_kind'] = 'placeholder'
    merged['media_type'] = 'episode'
    merged['series_id'] = int(series_row.id)
    if getattr(series_row, 'tvdbid', None):
        merged['tvdb_id'] = int(series_row.tvdbid)
    merged['matched_instance'] = _instance_label_for_row(series_row)
    if stub and getattr(stub, 'path', None):
        merged['file_path'] = _normalize_path(stub.path) or stub.path
    merged['density_stub_kind'] = 'season' if season_stub else 'series'
    logger.info(
        f"playback density stub kind upgrade series_id={series_row.id} "
        f"kind={merged['density_stub_kind']} marker={stub_marker}",
        extra={'emoji_type': 'playback'},
    )
    return merged


def _prefetch_playback_media_http(payload: dict[str, Any]) -> dict[str, Any]:
    """Jellyfin/Plex path + id enrichment with no DB session held.

    Mutates a shallow copy so callers can open a short session afterward.
    """
    out = dict(payload or {})
    file_path = _extract_file_path(out)
    if not file_path:
        try:
            item_id = None
            if isinstance(out.get("ItemId"), (str, int)):
                item_id = str(out.get("ItemId"))
            elif isinstance(out.get("Item"), dict) and out.get("Item").get("Id"):
                item_id = str(out.get("Item").get("Id"))
            if item_id and getattr(settings, "ENABLE_JELLYFIN", False):
                user_id = None
                user_obj = out.get("User") or out.get("user") or {}
                if isinstance(user_obj, dict):
                    user_id = user_obj.get("Id") or user_obj.get("id")
                if not user_id:
                    user_id = out.get("UserId") or out.get("userId")
                fetched_path = get_jellyfin_file_path(item_id, user_id)
                if fetched_path:
                    file_path = _normalize_path(fetched_path)
                    out["file_path"] = file_path
                    logger.debug(
                        f"Fetched Jellyfin file path for item {item_id}: {file_path}",
                        extra={"emoji_type": "debug"},
                    )
        except Exception as e:
            logger.debug(f"Error fetching Jellyfin file path: {e}", extra={"emoji_type": "debug"})

    plex_id = _extract_plex_rating_key(out)
    enriched = _enrich_ids_and_path_from_plex_rating_key(
        plex_id=plex_id,
        file_path=_extract_file_path(out),
        tmdb_id=_extract_movie_tmdb_id(out),
        tvdb_id=_extract_series_ids(out)[1],
        imdb_id=_extract_imdb_id(out),
        season_number=_extract_season_episode(out)[0],
        episode_number=_extract_season_episode(out)[1],
        declared_media_type=_extract_declared_media_type(out),
    )
    if enriched.get("file_path"):
        out["file_path"] = enriched["file_path"]
    # Stash enriched ids for `_resolve_playback_context` without a second Plex round-trip.
    out["_playback_http_enriched"] = enriched
    return out


def _resolve_playback_context(session, payload: dict[str, Any]) -> dict[str, Any]:
    # Prefer caller prefetch (`_prefetch_playback_media_http`) so Plex/JF HTTP
    # does not run under an open pooled session.
    pre = payload.get("_playback_http_enriched") if isinstance(payload, dict) else None
    if isinstance(pre, dict):
        file_path = pre.get("file_path") or _extract_file_path(payload)
        tmdb_id = pre.get("tmdb_id") if pre.get("tmdb_id") is not None else _extract_movie_tmdb_id(payload)
        tvdb_id = pre.get("tvdb_id") if pre.get("tvdb_id") is not None else _extract_series_ids(payload)[1]
        imdb_id = pre.get("imdb_id") if pre.get("imdb_id") is not None else _extract_imdb_id(payload)
        season_number = (
            pre.get("season_number")
            if pre.get("season_number") is not None
            else _extract_season_episode(payload)[0]
        )
        episode_number = (
            pre.get("episode_number")
            if pre.get("episode_number") is not None
            else _extract_season_episode(payload)[1]
        )
        declared_media_type = pre.get("declared_media_type") or _extract_declared_media_type(payload)
        plex_id = _extract_plex_rating_key(payload)
        jellyfin_id = _extract_jellyfin_item_id(payload)
        sonarr_series_id, _ = _extract_series_ids(payload)
    else:
        tmdb_id = _extract_movie_tmdb_id(payload)
        sonarr_series_id, tvdb_id = _extract_series_ids(payload)
        imdb_id = _extract_imdb_id(payload)
        season_number, episode_number = _extract_season_episode(payload)
        file_path = _extract_file_path(payload)
        plex_id = _extract_plex_rating_key(payload)
        jellyfin_id = _extract_jellyfin_item_id(payload)
        # Legacy callers: still enrich, but prefer prefetch at the entrypoints.
        if not file_path:
            try:
                item_id = None
                if isinstance(payload.get("ItemId"), (str, int)):
                    item_id = str(payload.get("ItemId"))
                elif isinstance(payload.get("Item"), dict) and payload.get("Item").get("Id"):
                    item_id = str(payload.get("Item").get("Id"))
                if item_id and getattr(settings, "ENABLE_JELLYFIN", False):
                    user_id = None
                    user_obj = payload.get("User") or payload.get("user") or {}
                    if isinstance(user_obj, dict):
                        user_id = user_obj.get("Id") or user_obj.get("id")
                    if not user_id:
                        user_id = payload.get("UserId") or payload.get("userId")
                    fetched_path = get_jellyfin_file_path(item_id, user_id)
                    if fetched_path:
                        file_path = _normalize_path(fetched_path)
            except Exception as e:
                logger.debug(f"Error fetching Jellyfin file path: {e}", extra={"emoji_type": "debug"})
        declared_media_type = _extract_declared_media_type(payload)
        enriched = _enrich_ids_and_path_from_plex_rating_key(
            plex_id=plex_id,
            file_path=file_path,
            tmdb_id=tmdb_id,
            tvdb_id=tvdb_id,
            imdb_id=imdb_id,
            season_number=season_number,
            episode_number=episode_number,
            declared_media_type=declared_media_type,
        )
        file_path = enriched["file_path"]
        tmdb_id = enriched["tmdb_id"]
        tvdb_id = enriched["tvdb_id"]
        imdb_id = enriched["imdb_id"]
        season_number = enriched["season_number"]
        episode_number = enriched["episode_number"]
        declared_media_type = enriched["declared_media_type"]

    path_info = _resolve_media_from_path(session, file_path)
    path_info = _merge_path_info_with_catalog_ids(
        session,
        path_info,
        tmdb_id=tmdb_id,
        tvdb_id=tvdb_id,
        imdb_id=imdb_id,
        sonarr_series_id=sonarr_series_id,
        season_number=season_number,
        episode_number=episode_number,
        declared_media_type=declared_media_type,
    )
    path_info = _upgrade_unknown_kind_via_density_stub(
        session,
        path_info,
        payload,
        season_number=season_number if season_number is not None else path_info.get('season_number'),
        episode_number=episode_number if episode_number is not None else path_info.get('episode_number'),
    )

    # Path roots beat catalog flags during import grace: has_file stays false until
    # finalize, so catalog match would still say "placeholder" for a real Arr path.
    resolved_path = _normalize_path(file_path) or _normalize_path(path_info.get('file_path'))
    if resolved_path:
        try:
            from services.source_of_truth.filesystem import is_path_under_configured_roots

            under_placeholder_roots = is_path_under_configured_roots(resolved_path)
        except Exception:
            under_placeholder_roots = False
        kind_now = str(path_info.get('playback_kind') or 'unknown')
        if under_placeholder_roots and kind_now != 'placeholder':
            path_info['playback_kind'] = 'placeholder'
            logger.info(
                f"playback kind override under-placeholder-roots -> placeholder path={resolved_path}",
                extra={'emoji_type': 'playback'},
            )
        elif not under_placeholder_roots and kind_now == 'placeholder':
            path_info['playback_kind'] = 'real'
            logger.info(
                f"playback kind override outside-placeholder-roots -> real path={resolved_path}",
                extra={'emoji_type': 'playback'},
            )

    if tmdb_id is None and path_info.get('tmdb_id') is not None:
        tmdb_id = int(path_info['tmdb_id'])
    if tvdb_id is None and path_info.get('tvdb_id') is not None:
        tvdb_id = int(path_info['tvdb_id'])
    if season_number is None and path_info.get('season_number') is not None:
        season_number = int(path_info['season_number'])
    if episode_number is None and path_info.get('episode_number') is not None:
        episode_number = int(path_info['episode_number'])
    if not file_path and path_info.get('file_path'):
        file_path = _normalize_path(path_info.get('file_path'))

    media_type = 'unknown'
    if path_info.get('media_type') in {'movie', 'episode'}:
        media_type = str(path_info['media_type'])
    elif declared_media_type in {'movie', 'episode'}:
        media_type = declared_media_type
    elif tvdb_id is not None or season_number is not None:
        media_type = 'episode'
    elif tmdb_id is not None:
        media_type = 'movie'

    return {
        'media_type': media_type,
        'playback_kind': str(path_info.get('playback_kind') or 'unknown'),
        'file_path': file_path,
        'tmdb_id': tmdb_id,
        'tvdb_id': tvdb_id,
        'imdb_id': imdb_id,
        'season_number': season_number,
        'episode_number': episode_number,
        'plex_id': plex_id,
        'jellyfin_id': jellyfin_id,
        'path_info': path_info,
    }


def _find_movie_rows(session, *, tmdb_id: int | None, imdb_id: str | None, file_path: str | None) -> list[Movie]:
    rows: list[Movie] = []
    if tmdb_id is not None:
        rows.extend(session.query(Movie).filter(Movie.tmdbid == tmdb_id).all())
    if imdb_id:
        rows.extend(session.query(Movie).filter(Movie.imdbid == imdb_id).all())
    if file_path:
        rows.extend(
            session.query(Movie)
            .filter(
                or_(
                    Movie.radarr_filepath == file_path,
                    Movie.placeholder_filepath == file_path,
                )
            )
            .all()
        )
        ph_movie_ids = [
            int(row.movie_id)
            for row in session.query(Placeholder).filter(
                Placeholder.path == file_path,
                Placeholder.movie_id.isnot(None),
            ).all()
            if getattr(row, 'movie_id', None)
        ]
        if ph_movie_ids:
            rows.extend(session.query(Movie).filter(Movie.id.in_(ph_movie_ids)).all())
    return _dedupe_rows(rows)


def _find_series_rows(session, *, sonarr_id: int | None, tvdb_id: int | None, imdb_id: str | None, file_path: str | None) -> list[Series]:
    rows: list[Series] = []
    if tvdb_id is not None:
        rows.extend(session.query(Series).filter(Series.tvdbid == tvdb_id).all())
    if sonarr_id is not None:
        rows.extend(session.query(Series).filter(Series.sonarrid == sonarr_id).all())
    if imdb_id:
        rows.extend(session.query(Series).filter(Series.imdbid == imdb_id).all())
    if file_path:
        episode_rows = (
            session.query(Episode)
            .join(Season, Episode.season_id == Season.id)
            .join(Series, Season.series_id == Series.id)
            .filter(
                or_(
                    Episode.sonarr_filepath == file_path,
                    Episode.placeholder_filepath == file_path,
                )
            )
            .all()
        )
        rows.extend([ep.season.series for ep in episode_rows if ep.season and ep.season.series])
        ph_rows = session.query(Placeholder).filter(Placeholder.path == file_path).all()
        ph_episode_ids = [
            int(row.episode_id)
            for row in ph_rows
            if getattr(row, 'episode_id', None)
        ]
        if ph_episode_ids:
            episode_rows = (
                session.query(Episode)
                .join(Season, Episode.season_id == Season.id)
                .join(Series, Season.series_id == Series.id)
                .filter(Episode.id.in_(ph_episode_ids))
                .all()
            )
            rows.extend([ep.season.series for ep in episode_rows if ep.season and ep.season.series])
        ph_series_ids = [
            int(row.series_id)
            for row in ph_rows
            if getattr(row, 'series_id', None) and not getattr(row, 'episode_id', None)
        ]
        if ph_series_ids:
            rows.extend(session.query(Series).filter(Series.id.in_(ph_series_ids)).all())
    return _dedupe_rows(rows)


def _active_rows_by_instance(rows: list[Any]) -> dict[str, Any]:
    active: dict[str, Any] = {}
    for row in rows:
        if bool(getattr(row, 'is_deleted', False)):
            continue
        key = _row_instance_key(row)
        if not key:
            continue
        if getattr(row, 'instance_key', None) != key:
            row.instance_key = key
        active[key] = row
    return active


def _ranked_keys_with_rows(media_type: str, rows_by_instance: dict[str, Any]) -> list[str]:
    from services.playback_routing import get_candidate_instances_for_movie, get_candidate_instances_for_tv

    ranking = (
        get_candidate_instances_for_movie()
        if media_type == 'movie'
        else get_candidate_instances_for_tv()
    )
    ordered: list[str] = []
    for key in ranking or []:
        normalized = str(key or '').strip().lower()
        if normalized and normalized in rows_by_instance and normalized not in ordered:
            ordered.append(normalized)
    for key in rows_by_instance.keys():
        if key not in ordered:
            ordered.append(key)
    return ordered


def _fallback_queue(
    preferred: str | None,
    media_type: str,
    rows_by_instance: dict[str, Any],
    *,
    fallback_keys: list[str] | None = None,
) -> list[str]:
    """Return Fallback try order after preferred (ARR Integrations list order)."""
    preferred_key = str(preferred or '').strip().lower() or None
    wanted = {str(k or '').strip().lower() for k in (fallback_keys or []) if str(k or '').strip()}
    wanted.discard(preferred_key or '')
    return [key for key in _rank_filter_keys(media_type, wanted) if key in rows_by_instance]


def _selection_result(
    rows_by_instance: dict[str, Any],
    *,
    chosen_keys: list[str],
    preferred_instance: str | None,
    fallback_instances: list[str],
    selection_reason: str,
    immediate_fallback: bool = False,
    root_match: str | None = None,
    qualifying_instances: list[str] | None = None,
) -> dict[str, Any]:
    qualifying = list(qualifying_instances) if qualifying_instances is not None else list(rows_by_instance.keys())
    fallbacks = [str(k).strip().lower() for k in fallback_instances if str(k or '').strip()]
    chosen = [str(k).strip().lower() for k in chosen_keys if str(k or '').strip() and k in rows_by_instance]
    return {
        'rows': [rows_by_instance[key] for key in chosen],
        'chosen_instances': chosen,
        'qualifying_instances': qualifying,
        'preferred_instance': preferred_instance,
        'fallback_instance': fallbacks[0] if fallbacks else None,
        'fallback_instances': fallbacks,
        'selection_reason': selection_reason,
        'immediate_fallback': immediate_fallback,
        'root_match': root_match,
    }


def _select_play_actions_placeholder_rows(
    rows_by_instance: dict[str, Any],
    *,
    media_type: str,
    file_path: str | None,
) -> dict[str, Any]:
    """Path-matched first, plus Always now; Fallback becomes the delayed/immediate queue."""
    match_fn = _match_movie_instance_from_path if media_type == 'movie' else _match_tv_instance_from_path
    root_match = match_fn(file_path)
    ranked = _ranked_keys_with_rows(media_type, rows_by_instance)
    always = set(_play_actions_keys(media_type, 'always'))
    fallback = _effective_fallback_keys(media_type)
    always_ordered = [key for key in _rank_filter_keys(media_type, always) if key in rows_by_instance]

    unique_path = (
        str(root_match).strip().lower()
        if root_match and root_match not in {'all', 'both'}
        else None
    )

    if unique_path and unique_path in rows_by_instance:
        chosen = [unique_path]
        for key in always_ordered:
            if key not in chosen:
                chosen.append(key)
        fallbacks = _fallback_queue(
            unique_path,
            media_type,
            rows_by_instance,
            fallback_keys=fallback,
        )
        fallbacks = [key for key in fallbacks if key not in chosen]
        return _selection_result(
            rows_by_instance,
            chosen_keys=chosen,
            preferred_instance=unique_path,
            fallback_instances=fallbacks,
            selection_reason='placeholder_path_match_play_actions',
            root_match=root_match,
            qualifying_instances=ranked,
        )

    # Path unclear or path-matched Arr has no active row: Always now; first Fallback immediate.
    chosen = list(always_ordered)
    fallback_with_rows = [
        key
        for key in _rank_filter_keys(media_type, set(fallback))
        if key in rows_by_instance and key not in chosen
    ]
    immediate = False
    preferred: str | None = unique_path
    fallbacks: list[str] = []
    if fallback_with_rows:
        head, *tail = fallback_with_rows
        chosen.append(head)
        preferred = head
        fallbacks = list(tail)
        immediate = bool(unique_path)  # path existed but no row, or ambiguous with fallback
        reason = (
            'placeholder_path_missing_immediate_fallback'
            if unique_path
            else 'placeholder_ambiguous_play_actions'
        )
    elif chosen:
        preferred = chosen[0]
        reason = (
            'placeholder_path_missing_always_only'
            if unique_path
            else 'placeholder_ambiguous_always_only'
        )
    else:
        # Always/Fallback all Off (or no active rows): do not invent a first-ranked
        # target when multiple Arrs qualify. With exactly one qualifying instance,
        # use it: Play Actions UI is N/A for single-instance and Off must not skip.
        if len(ranked) == 1 and ranked[0] in rows_by_instance:
            only = ranked[0]
            return _selection_result(
                rows_by_instance,
                chosen_keys=[only],
                preferred_instance=only,
                fallback_instances=[],
                selection_reason='placeholder_single_instance',
                root_match=root_match,
                qualifying_instances=ranked,
            )
        return _selection_result(
            rows_by_instance,
            chosen_keys=[],
            preferred_instance=unique_path,
            fallback_instances=[],
            selection_reason=(
                'placeholder_play_actions_all_off' if ranked else 'placeholder_no_active_rows'
            ),
            root_match=root_match,
            qualifying_instances=ranked,
        )

    return _selection_result(
        rows_by_instance,
        chosen_keys=chosen,
        preferred_instance=preferred,
        fallback_instances=fallbacks,
        selection_reason=reason,
        immediate_fallback=immediate,
        root_match=root_match,
        qualifying_instances=ranked,
    )


def _select_placeholder_rows(
    rows_by_instance: dict[str, Any],
    *,
    media_type: str,
    file_path: str | None,
) -> dict[str, Any]:
    """Select which Arr instance(s) to search when a placeholder plays."""
    return _select_play_actions_placeholder_rows(
        rows_by_instance,
        media_type=media_type,
        file_path=file_path,
    )


def _select_tv_real_rows(rows_by_instance: dict[str, Any], file_path: str | None) -> dict[str, Any]:
    """Real TV play: path-matched Sonarr plus Real file · Always; ambiguous follows Placeholder play."""
    root_match = _match_tv_instance_from_path(file_path)
    ranked = _ranked_keys_with_rows('tv', rows_by_instance)
    real_also = set(_play_actions_keys('tv', 'real_also'))
    also_ordered = [key for key in _rank_filter_keys('tv', real_also) if key in rows_by_instance]
    unique_path = (
        str(root_match).strip().lower()
        if root_match and root_match not in {'all', 'both'}
        else None
    )

    if unique_path and unique_path in rows_by_instance:
        chosen: list[str] = [unique_path]
        for key in also_ordered:
            if key not in chosen:
                chosen.append(key)
        return _selection_result(
            rows_by_instance,
            chosen_keys=chosen,
            preferred_instance=unique_path,
            fallback_instances=[],
            selection_reason='tv_real_play_actions',
            root_match=root_match,
            qualifying_instances=ranked,
        )

    # Path unclear or path-matched Arr inactive: same Always / Fallback rules as Placeholder play.
    return _select_play_actions_placeholder_rows(
        rows_by_instance,
        media_type='tv',
        file_path=file_path,
    )


def _select_movie_real_rows(rows_by_instance: dict[str, Any], file_path: str | None) -> dict[str, Any]:
    """Real movie play: Real file · Always when path is clear; ambiguous follows Placeholder play."""
    root_match = _match_movie_instance_from_path(file_path)
    ranked = _ranked_keys_with_rows('movie', rows_by_instance)
    real_also = set(_play_actions_keys('movie', 'real_also'))
    unique_path = (
        str(root_match).strip().lower()
        if root_match and root_match not in {'all', 'both'}
        else None
    )

    if unique_path and unique_path in rows_by_instance:
        # Path-matched already has the file; only action Real file · Always instances.
        chosen = [key for key in _rank_filter_keys('movie', real_also) if key in rows_by_instance]
        preferred = chosen[0] if chosen else None
        return _selection_result(
            rows_by_instance,
            chosen_keys=chosen,
            preferred_instance=preferred,
            fallback_instances=[],
            selection_reason='movie_real_play_actions' if chosen else 'movie_real_noop',
            root_match=root_match,
            qualifying_instances=ranked,
        )

    # Path unclear or path-matched Arr inactive: same Always / Fallback rules as Placeholder play.
    return _select_play_actions_placeholder_rows(
        rows_by_instance,
        media_type='movie',
        file_path=file_path,
    )


def _play_mode() -> str:
    mode = str(getattr(settings, 'TV_PLAY_MODE', 'episode') or 'episode').strip().lower()
    return mode if mode in {'episode', 'season', 'series'} else 'episode'


def _episode_lookahead() -> int:
    try:
        return max(1, int(getattr(settings, 'EPISODES_LOOKAHEAD', 3) or 3))
    except Exception:
        return 5


def _find_active_series_density_stub(session, series_id: int) -> Placeholder | None:
    from services.source_of_truth.tv_density import PLACEHOLDER_KIND_SERIES_STUB

    return (
        session.query(Placeholder)
        .filter(
            Placeholder.series_id == int(series_id),
            Placeholder.placeholder_kind == PLACEHOLDER_KIND_SERIES_STUB,
            Placeholder.episode_id.is_(None),
            Placeholder.movie_id.is_(None),
            Placeholder.has_placeholder == True,  # noqa: E712
        )
        .order_by(Placeholder.id.desc())
        .first()
    )


def _season_number_hint_from_path(file_path: str) -> int | None:
    """Best-effort season number from a density stub path (sNNeXX or Season NN folder)."""
    import re

    path = str(file_path or "").strip()
    if not path:
        return None
    base = os.path.basename(path).lower().replace(" ", "")
    m = re.search(r"s(\d{1,2})e\d{1,2}", base)
    if m:
        return int(m.group(1))
    normalized = path.replace("\\", "/").lower()
    m2 = re.search(r"(?:^|/)season[ ._-]?(\d{1,2})(?:/|$)", normalized)
    if m2:
        return int(m2.group(1))
    return None


def _find_active_season_density_stub(
    session,
    *,
    series_id: int | None = None,
    season_id: int | None = None,
    file_path: str | None = None,
) -> Placeholder | None:
    from services.source_of_truth.tv_density import PLACEHOLDER_KIND_SEASON_STUB

    q = session.query(Placeholder).filter(
        Placeholder.placeholder_kind == PLACEHOLDER_KIND_SEASON_STUB,
        Placeholder.episode_id.is_(None),
        Placeholder.movie_id.is_(None),
        Placeholder.has_placeholder == True,  # noqa: E712
    )
    if season_id is not None:
        q = q.filter(Placeholder.season_id == int(season_id))
    if series_id is not None:
        q = q.filter(Placeholder.series_id == int(series_id))
    rows = q.order_by(Placeholder.id.desc()).all()
    if not rows:
        return None
    path = str(file_path or "").strip()
    if path:
        for row in rows:
            if not row.path:
                continue
            try:
                if os.path.normpath(os.path.abspath(row.path)) == os.path.normpath(os.path.abspath(path)):
                    return row
            except Exception:
                if os.path.normpath(row.path) == os.path.normpath(path):
                    return row
        # Path given but no exact match: resolve by season hint from filename/folder.
        # Never fall back to an arbitrary first stub (wrong season on multi-season shows).
        sn = _season_number_hint_from_path(path)
        if sn is not None and series_id is not None:
            season = (
                session.query(Season)
                .filter(Season.series_id == int(series_id), Season.season_number == int(sn))
                .first()
            )
            if season is not None:
                sid = int(season.id)
                for row in rows:
                    if getattr(row, "season_id", None) is not None and int(row.season_id) == sid:
                        return row
                return None
        if season_id is not None:
            # Caller already scoped to one season; path was optional disambiguation.
            return rows[0]
        return None
    # No path: only safe when scoped to one season, or only one stub exists.
    if season_id is not None or len(rows) == 1:
        return rows[0]
    return None


def _path_is_series_density_stub(
    session,
    series_row: Series,
    file_path: str | None,
    payload: dict[str, Any] | None = None,
) -> bool:
    """True when the play is this series' density stub (path and/or stub markers)."""
    from services.source_of_truth.tv_density import density_uses_series_stub, text_marks_density_placeholder

    # Ignore leftover series stub rows/filenames after density changes away from series.
    if not density_uses_series_stub(series_row):
        return False

    path = str(file_path or "").strip()
    if path:
        stub = _find_active_series_density_stub(session, int(series_row.id))
        if stub and stub.path:
            try:
                if os.path.normpath(os.path.abspath(stub.path)) == os.path.normpath(os.path.abspath(path)):
                    return True
            except Exception:
                if os.path.normpath(stub.path) == os.path.normpath(path):
                    return True
        base = os.path.basename(path).lower()
        if text_marks_density_placeholder(base) and "s01e01" in base.replace(" ", ""):
            return True
    if payload and _payload_indicates_placeholdarr_stub(payload):
        return _find_active_series_density_stub(session, int(series_row.id)) is not None
    return False


def _path_is_season_density_stub(
    session,
    series_row: Series,
    file_path: str | None,
    payload: dict[str, Any] | None = None,
) -> Placeholder | None:
    """Return the season stub Placeholder when this play is a season density stub."""
    from services.source_of_truth.tv_density import density_uses_season_stub

    # Ignore leftover season stub rows/filenames after density changes away from season.
    if not density_uses_season_stub(series_row):
        return None

    path = str(file_path or "").strip()
    if path:
        stub = _find_active_season_density_stub(session, series_id=int(series_row.id), file_path=path)
        if stub:
            return stub
        base = os.path.basename(path).lower().replace(" ", "")
        if "placeholdarrstub" in base or "placeholdarrplaceholder" in base:
            import re

            m = re.search(r"s(\d{1,2})e01", base)
            if m:
                sn = int(m.group(1))
                season = (
                    session.query(Season)
                    .filter(Season.series_id == int(series_row.id), Season.season_number == sn)
                    .first()
                )
                if season:
                    return _find_active_season_density_stub(session, season_id=int(season.id))
    if payload and _payload_indicates_placeholdarr_stub(payload):
        season_number, _episode_number = _extract_season_episode(payload)
        if season_number is None:
            return None
        season = (
            session.query(Season)
            .filter(Season.series_id == int(series_row.id), Season.season_number == int(season_number))
            .first()
        )
        if season is None:
            return None
        return _find_active_season_density_stub(session, season_id=int(season.id))
    return None


def _catalog_anchor_season_episode(
    session,
    series_row: Series,
    *,
    restrict_season_number: int | None = None,
) -> tuple[int | None, int | None]:
    """First episode that still needs content (for density-stub play targeting)."""
    from datetime import date as date_cls

    from services.source_of_truth.determiner import episode_contributes_to_density_stub as ep_contrib

    include_specials = bool(getattr(settings, "INCLUDE_SPECIALS", False))
    placeholders_enabled = bool(getattr(settings, "coming_soon_placeholders_enabled", True))
    lookahead_days = int(settings.calendar_lookahead_days)
    today = date_cls.today()

    if bool(getattr(series_row, "block_placeholder", False)):
        policy = "never"
    elif bool(getattr(series_row, "force_placeholder", False)):
        policy = "pinned"
    else:
        policy = "auto"

    q = (
        session.query(Episode, Season.season_number)
        .join(Season, Episode.season_id == Season.id)
        .filter(
            Season.series_id == int(series_row.id),
            Episode.is_deleted == False,  # noqa: E712
        )
    )
    if restrict_season_number is not None:
        q = q.filter(Season.season_number == int(restrict_season_number))
    rows = q.order_by(Season.season_number.asc(), Episode.episode_number.asc()).all()
    for ep, sn in rows:
        sn_i = int(sn or 0)
        if not include_specials and sn_i == 0:
            continue
        meta = (int(series_row.id), sn_i, int(getattr(ep, "episode_number", 0) or 0))
        if ep_contrib(
            session,
            ep,
            placeholders_enabled=placeholders_enabled,
            lookahead_days=lookahead_days,
            now_date=today,
            episode_order_meta=meta,
            series_policy=policy,
        ):
            return sn_i, int(getattr(ep, "episode_number", 0) or 0)
    for ep, sn in rows:
        sn_i = int(sn or 0)
        if not include_specials and sn_i == 0:
            continue
        if not bool(getattr(ep, "has_file", False)):
            return sn_i, int(getattr(ep, "episode_number", 0) or 0)
    return None, None


def _forward_episode_window(
    scoped_query,
    *,
    season_number: int,
    episode_number: int,
    lookahead: int,
) -> list[Episode]:
    """Next ``lookahead`` episodes in airing order from the played episode (may cross seasons)."""
    return (
        scoped_query
        .filter(
            or_(
                Season.season_number > int(season_number),
                and_(Season.season_number == int(season_number), Episode.episode_number >= int(episode_number)),
            )
        )
        .order_by(Season.season_number.asc(), Episode.episode_number.asc())
        .limit(int(lookahead))
        .all()
    )


def _series_last_episode(scoped_query):
    """Last episode Placeholdarr stores for the series (respects scoped_query specials filter)."""
    return (
        scoped_query
        .order_by(Season.season_number.desc(), Episode.episode_number.desc())
        .first()
    )


def _window_includes_later_season(window: list[Episode], season_number: int) -> bool:
    return any(
        int(getattr(getattr(ep, 'season', None), 'season_number', 0) or 0) > int(season_number)
        for ep in window
    )


def _window_reaches_series_end(window: list[Episode], last_episode: Episode | None) -> bool:
    if not window or not last_episode:
        return False
    final_window_episode = window[-1]
    final_target_season = final_window_episode.season.season_number if final_window_episode.season else 0
    final_target_episode = int(final_window_episode.episode_number or 0)
    max_season = last_episode.season.season_number if last_episode.season else 0
    max_episode = int(last_episode.episode_number or 0)
    return bool(
        final_target_season > max_season
        or (final_target_season == max_season and final_target_episode >= max_episode)
    )


def _collect_episode_targets(session, series_row: Series, season_number: int | None, episode_number: int | None) -> tuple[list[Episode], dict[str, Any]]:
    """Build playback candidates from catalog structure only.

    Does not filter on DB ``has_file`` or monitored. Callers live-refresh Arr flags,
    then drop rows that already have a file before monitor/search partition.
    """
    mode = _play_mode()
    include_specials = bool(getattr(settings, 'INCLUDE_SPECIALS', False))
    lookahead = _episode_lookahead()

    scoped_query = (
        session.query(Episode)
        .join(Season, Episode.season_id == Season.id)
        .filter(
            Season.series_id == series_row.id,
            Episode.is_deleted == False,  # noqa: E712
        )
    )
    if not include_specials:
        scoped_query = scoped_query.filter(Season.season_number > 0)

    targets: list[Episode] = []
    metadata = {'mode': mode, 'reached_end': False, 'lookahead': lookahead}

    if mode == 'series':
        targets = (
            scoped_query
            .order_by(Season.season_number.asc(), Episode.episode_number.asc())
            .all()
        )
        metadata['scope'] = 'series'
        metadata['target_count'] = len(targets)
        return targets, metadata

    if season_number is None:
        return [], {'mode': mode, 'reason': 'missing_season_number'}

    if mode == 'season':
        season_targets = (
            scoped_query
            .filter(Season.season_number == season_number)
            .order_by(Episode.episode_number.asc())
            .all()
        )
        targets.extend(season_targets)

        if episode_number is not None:
            window = _forward_episode_window(
                scoped_query,
                season_number=int(season_number),
                episode_number=int(episode_number),
                lookahead=lookahead,
            )
            metadata['window_size'] = len(window)

            if _window_includes_later_season(window, int(season_number)):
                next_targets = (
                    scoped_query
                    .filter(Season.season_number == (int(season_number) + 1))
                    .order_by(Episode.episode_number.asc())
                    .all()
                )
                targets.extend(next_targets)
                metadata['season_boundary_next_included'] = True

            # Match Episode-mode behavior: when the lookahead window reaches the end of known
            # episodes, mark the whole series monitored in Sonarr for newly-added seasons.
            last_episode = _series_last_episode(scoped_query)
            metadata['reached_end'] = _window_reaches_series_end(window, last_episode)

        metadata['scope'] = 'season'
        metadata['target_count'] = len(targets)
        return targets, metadata

    if episode_number is None:
        return [], {'mode': mode, 'reason': 'missing_episode_number'}

    window = _forward_episode_window(
        scoped_query,
        season_number=int(season_number),
        episode_number=int(episode_number),
        lookahead=lookahead,
    )
    targets.extend(window)

    last_episode = _series_last_episode(scoped_query)
    metadata['reached_end'] = _window_reaches_series_end(window, last_episode)
    metadata['window_size'] = len(window)
    metadata['target_count'] = len(targets)

    metadata['scope'] = 'episode'
    return targets, metadata


def _notify_queue_monitor_signal() -> None:
    """Wake the queue-monitor producer on a committed connection.

    Must run *after* the transaction that sets ``queue_monitor_active`` commits.
    NOTIFY before commit races the monitor into an empty probe, then up to
    ``QUEUE_MONITOR_NOTIFY_SAFETY_POLL_SECONDS`` of silence (often longer than
    a short Usenet download).
    """
    try:
        notify_session = get_session()
        try:
            notify_session.execute(text("NOTIFY placeholdarr_queue_monitor_signal, ''"))
            notify_session.commit()
        finally:
            notify_session.close()
    except Exception as exc:
        logger.debug(
            f"NOTIFY placeholdarr_queue_monitor_signal failed (non-fatal): {exc}",
            extra={"emoji_type": "debug"},
        )


def _activate_queue_monitor_after_playback_search(
    session,
    intents: list[StatusIntent],
    *,
    search_triggered: bool,
    arr_command_ids: list[int] | None = None,
) -> None:
    """Mark placeholders for NOTIFY-driven queue monitoring after a playback ARR search.

    Only flags rows here. Caller must ``commit`` then call
    ``_notify_queue_monitor_signal`` so the producer sees committed flags.

    Also clears stale ``extra.queue_monitor`` clocks. A prior left-queue /
    empty-search timer must not survive a new playback-triggered search, or the
    next poll can immediately apply NOT_FOUND (seen when playing an earlier
    episode re-searches a later title that was still mid-download).

    ``arr_command_ids`` are Arr ``/api/v3/command`` ids for the search(es) just
    triggered; the queue monitor waits until those finish before the short
    empty-queue / history grace.
    """
    if not search_triggered or not intents:
        return
    now = datetime.now(timezone.utc)
    cmd_ids: list[int] = []
    for raw in arr_command_ids or []:
        try:
            cid = int(raw)
        except (TypeError, ValueError):
            continue
        if cid > 0 and cid not in cmd_ids:
            cmd_ids.append(cid)
    for intent in intents:
        ph = session.query(Placeholder).filter(Placeholder.id == int(intent.placeholder_id)).first()
        if ph:
            ph.queue_monitor_active = True
            ph.queue_monitor_active_set_at = now
            extra = dict(ph.extra) if isinstance(getattr(ph, "extra", None), dict) else {}
            qm_state: dict[str, Any] = {
                "seen_queue_once": False,
                "search_restarted_at": now.isoformat(),
            }
            if cmd_ids:
                qm_state["arr_command_ids"] = list(cmd_ids)
            extra["queue_monitor"] = qm_state
            ph.extra = extra
            try:
                flag_modified(ph, "extra")
            except Exception:
                pass
            session.add(ph)


def _placeholder_intents_for_targets(
    session,
    targets: list[Episode],
    movie_row: Movie | None = None,
    *,
    series_stub: Placeholder | None = None,
) -> list[StatusIntent]:
    intents: list[StatusIntent] = []
    rows: list[Placeholder] = []
    if movie_row is not None:
        rows = (
            session.query(Placeholder)
            .filter(
                Placeholder.movie_id == movie_row.id,
                Placeholder.has_placeholder == True,  # noqa: E712
            )
            .all()
        )
    elif series_stub is not None and getattr(series_stub, "id", None):
        rows = [series_stub]
    elif targets:
        episode_ids = [int(ep.id) for ep in targets if getattr(ep, 'id', None)]
        rows = (
            session.query(Placeholder)
            .filter(
                Placeholder.episode_id.in_(episode_ids),
                Placeholder.has_placeholder == True,  # noqa: E712
            )
            .all()
        )

    for row in rows:
        intents.append(
            StatusIntent(
                placeholder_id=int(row.id),
                new_status=DisplayStatus.SEARCHING.value,
                reason='Playback started; triggering ARR search',
                source=StatusSource.EVENT_PLAYBACK_STARTED,
                trigger_nfo_refresh=True,
                metadata={'playback': True},
            )
        )
    return intents


def _arr_entry_has_file(entry: dict) -> bool:
    """True when Radarr/Sonarr report a file (hasFile, embedded file path, or episodeFileId)."""
    if bool(entry.get("hasFile")):
        return True
    movie_file = entry.get("movieFile")
    if isinstance(movie_file, dict) and movie_file.get("path"):
        return True
    episode_file = entry.get("episodeFile")
    if isinstance(episode_file, dict) and episode_file.get("path"):
        return True
    if entry.get("episodeFileId"):
        return True
    return False


def _refresh_playback_movie_flags_from_radarr(
    session,
    movie_row: Movie,
    *,
    base_url: str,
    api_key: str,
) -> bool:
    """Pull live Radarr monitored + hasFile onto the movie row before playback decisions."""
    if not getattr(movie_row, "radarrid", None):
        return False
    try:
        entry = fetch_radarr_movie(
            int(movie_row.radarrid),
            base_url,
            api_key,
            bypass_cache=True,
        )
    except Exception as exc:
        logger.warning(
            "playback: live Radarr flag refresh failed movie_id=%s radarrid=%s: %s",
            getattr(movie_row, "id", None),
            getattr(movie_row, "radarrid", None),
            exc,
        )
        return False
    if not isinstance(entry, dict):
        return False
    changed = False
    if "monitored" in entry:
        live_mon = bool(entry.get("monitored"))
        if bool(getattr(movie_row, "radarr_monitored", False)) != live_mon:
            movie_row.radarr_monitored = live_mon
            changed = True
    live_hf = _arr_entry_has_file(entry)
    if bool(getattr(movie_row, "has_file", False)) != live_hf:
        movie_row.has_file = live_hf
        changed = True
    if changed:
        session.add(movie_row)
    return changed


def _fetch_playback_episode_flags_from_sonarr(
    *,
    sonarr_series_id: int | None,
    target_sonarr_ids: set[int],
    base_url: str,
    api_key: str,
    series_id_for_log: int | None = None,
) -> tuple[Any, Any]:
    """Arr HTTP only: live series entry + episode rows (no DB session)."""
    series_entry = None
    episode_rows = None
    if not sonarr_series_id:
        return series_entry, episode_rows
    try:
        series_entry = fetch_sonarr_series_item(
            int(sonarr_series_id),
            base_url,
            api_key,
            bypass_cache=True,
        )
    except Exception as exc:
        logger.warning(
            "playback: live Sonarr series flag refresh failed series_id=%s sonarrid=%s: %s",
            series_id_for_log,
            sonarr_series_id,
            exc,
        )
        series_entry = None
    if target_sonarr_ids:
        try:
            episode_rows = fetch_sonarr_episodes(
                int(sonarr_series_id),
                base_url,
                api_key,
                bypass_cache=True,
            )
        except Exception as exc:
            logger.warning(
                "playback: live Sonarr episode flag refresh failed series_id=%s sonarrid=%s: %s",
                series_id_for_log,
                sonarr_series_id,
                exc,
            )
            episode_rows = None
    return series_entry, episode_rows


def _apply_playback_episode_flags_from_sonarr(
    session,
    series_row: Series,
    targets: list[Episode],
    *,
    series_entry: Any,
    episode_rows: Any,
    target_ids: set[int],
) -> int:
    """Apply previously fetched Sonarr flag payloads onto local rows."""
    updated = 0
    if isinstance(series_entry, dict) and "monitored" in series_entry:
        live_series = bool(series_entry.get("monitored"))
        if bool(getattr(series_row, "sonarr_monitored", False)) != live_series:
            series_row.sonarr_monitored = live_series
            session.add(series_row)
            updated += 1
    if isinstance(series_entry, dict):
        seasons_payload = series_entry.get("seasons")
        if isinstance(seasons_payload, list):
            live_season_mon: dict[int, bool] = {}
            for season_obj in seasons_payload:
                if not isinstance(season_obj, dict) or "seasonNumber" not in season_obj:
                    continue
                if "monitored" not in season_obj:
                    continue
                try:
                    sn = int(season_obj.get("seasonNumber"))
                except (TypeError, ValueError):
                    continue
                live_season_mon[sn] = bool(season_obj.get("monitored"))
            if live_season_mon:
                season_rows = (
                    session.query(Season)
                    .filter(Season.series_id == int(series_row.id))
                    .all()
                )
                for season_row in season_rows:
                    sn = int(getattr(season_row, "season_number", 0) or 0)
                    if sn not in live_season_mon:
                        continue
                    live = live_season_mon[sn]
                    if bool(getattr(season_row, "sonarr_monitored", False)) != live:
                        season_row.sonarr_monitored = live
                        session.add(season_row)
                        updated += 1

    if not target_ids or episode_rows is None:
        return updated

    live_by_id: dict[int, tuple[bool | None, bool]] = {}
    for row in episode_rows or []:
        if not isinstance(row, dict) or row.get("id") is None:
            continue
        eid = int(row["id"])
        if eid not in target_ids:
            continue
        mon = bool(row.get("monitored")) if "monitored" in row else None
        live_by_id[eid] = (mon, _arr_entry_has_file(row))

    for ep in targets:
        if not getattr(ep, "sonarrid", None):
            continue
        eid = int(ep.sonarrid)
        if eid not in live_by_id:
            continue
        live_mon, live_hf = live_by_id[eid]
        ep_changed = False
        if live_mon is not None and bool(getattr(ep, "sonarr_monitored", False)) != live_mon:
            ep.sonarr_monitored = live_mon
            ep_changed = True
        if bool(getattr(ep, "has_file", False)) != live_hf:
            ep.has_file = live_hf
            ep_changed = True
        if ep_changed:
            session.add(ep)
            updated += 1
    return updated


def _refresh_playback_episode_flags_from_sonarr(
    session,
    series_row: Series,
    targets: list[Episode],
    *,
    base_url: str,
    api_key: str,
) -> int:
    """Pull live Sonarr monitored + hasFile onto series/targets before partition.

    Arr HTTP runs with no session I/O after a prior commit so the checkout stays free.
    """
    sonarr_series_id = getattr(series_row, "sonarrid", None)
    target_ids = {
        int(ep.sonarrid)
        for ep in targets
        if getattr(ep, "sonarrid", None)
    }
    series_entry, episode_rows = _fetch_playback_episode_flags_from_sonarr(
        sonarr_series_id=int(sonarr_series_id) if sonarr_series_id else None,
        target_sonarr_ids=target_ids,
        base_url=base_url,
        api_key=api_key,
        series_id_for_log=int(series_row.id) if getattr(series_row, "id", None) else None,
    )
    return _apply_playback_episode_flags_from_sonarr(
        session,
        series_row,
        targets,
        series_entry=series_entry,
        episode_rows=episode_rows,
        target_ids=target_ids,
    )


def _run_movie_search_for_row(session, movie_row: Movie) -> dict[str, Any]:
    """Compatibility wrapper: prefer ``_run_movie_search_for_movie_id`` for new call sites."""
    return _run_movie_search_for_movie_id(int(movie_row.id))


def _run_movie_search_for_movie_id(movie_pk: int) -> dict[str, Any]:
    # Playback may enable Radarr monitoring and trigger search. Placeholder removal for
    # monitored titles is deferred to sync/determination (SKIP_PLACEHOLDERS_WHEN_MONITORED);
    # import still removes placeholders when a real file lands.
    session = get_session()
    try:
        movie_row = session.get(Movie, int(movie_pk))
        if movie_row is None:
            return {"ok": False, "skipped": "movie_not_found", "movie_id": int(movie_pk)}
        instance_key = _row_instance_key(movie_row)
        if bool(getattr(movie_row, "is_deleted", False)):
            return {
                "ok": True,
                "skipped": "deleted_in_arr",
                "movie_id": int(movie_pk),
                "instance": instance_key,
            }

        # Catalog-sourced stubs: play-to-add via shared path (monitored + search).
        from services.catalog_identity import is_reserved_instance_key

        if is_reserved_instance_key(instance_key):
            tmdb_id = int(getattr(movie_row, "tmdbid", 0) or 0)
            title = str(getattr(movie_row, "title", "") or "") or None
            year = getattr(movie_row, "year", None)
            try:
                session.commit()
            except Exception:
                pass
            finally:
                try:
                    session.close()
                except Exception:
                    pass
                session = None
            if not tmdb_id:
                return {
                    "ok": False,
                    "reason": "catalog_sourced_missing_tmdb",
                    "movie_id": int(movie_pk),
                    "instance": instance_key,
                }
            from services.catalog_add import add_sourced_movie_to_arr

            add_result = add_sourced_movie_to_arr(
                tmdb_id=tmdb_id,
                monitored=True,
                search=True,
                trigger="playback",
                clear_sticky_first=True,
                title=title,
                year=int(year) if year else None,
            )
            return {
                "ok": bool(add_result.get("ok")),
                "event": "playback_start",
                "media_type": "movie",
                "movie_id": int(movie_pk),
                "instance": add_result.get("instance_key") or instance_key,
                "catalog_add": add_result,
                "search_triggered": bool(add_result.get("ok") and add_result.get("search")),
                "monitored_updated": bool(add_result.get("ok") and add_result.get("monitored")),
                "reason": None if add_result.get("ok") else (add_result.get("error") or add_result.get("status")),
            }

        base_url, api_key = _resolve_endpoint("movie", instance_key=instance_key or None)
        if not base_url or not api_key:
            return {
                "ok": False,
                "reason": "missing_movie_arr_config",
                "movie_id": int(movie_pk),
                "instance": instance_key,
            }

        from services.playback_dest_filters import dest_folder_for_movie_row

        dest_folder = dest_folder_for_movie_row(movie_row)
        radarr_id = int(movie_row.radarrid) if getattr(movie_row, "radarrid", None) else None
        was_monitored = bool(getattr(movie_row, "radarr_monitored", False))
        is_future = movie_is_future_for_playback_search(movie_row)
        try:
            session.commit()
        except Exception:
            pass
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    live_mon = None
    live_hf = None
    if radarr_id is not None:
        try:
            entry = fetch_radarr_movie(int(radarr_id), base_url, api_key, bypass_cache=True)
        except Exception as exc:
            logger.warning(
                "playback: live Radarr flag refresh failed movie_id=%s radarrid=%s: %s",
                movie_pk,
                radarr_id,
                exc,
            )
            entry = None
        if isinstance(entry, dict):
            if "monitored" in entry:
                live_mon = bool(entry.get("monitored"))
            live_hf = _arr_entry_has_file(entry)

    if live_hf is True:
        write = get_session()
        try:
            movie_row = write.get(Movie, movie_pk)
            if movie_row is not None:
                if live_mon is not None:
                    movie_row.radarr_monitored = live_mon
                movie_row.has_file = True
                write.add(movie_row)
                write.commit()
        finally:
            write.close()
        return {"ok": True, "skipped": "has_file", "movie_id": movie_pk, "instance": instance_key}

    monitored_updated = False
    if not was_monitored and radarr_id is not None:
        monitored_updated = set_radarr_movie_monitored(radarr_id, True, url=base_url, api_key=api_key)

    search_command_id: int | None = None
    skipped_search_reason: str | None = None
    if _playback_monitor_only_no_search(dest_folder):
        skipped_search_reason = "monitor_only_no_search"
    elif was_monitored and _suppress_search_for_already_monitored(dest_folder):
        skipped_search_reason = "already_monitored"
    elif is_future and _suppress_search_for_future_titles(dest_folder):
        skipped_search_reason = "future_only"
    elif radarr_id is not None:
        search_command_id = trigger_radarr_movie_search(radarr_id, url=base_url, api_key=api_key)

    search_triggered = search_command_id is not None
    intents: list = []
    write = get_session()
    try:
        movie_row = write.get(Movie, movie_pk)
        if movie_row is None:
            return {"ok": False, "reason": "movie_not_found", "movie_id": movie_pk, "instance": instance_key}
        if live_mon is not None:
            movie_row.radarr_monitored = live_mon
        if live_hf is not None:
            movie_row.has_file = bool(live_hf)
        if monitored_updated:
            movie_row.radarr_monitored = True
        write.add(movie_row)
        intents = _placeholder_intents_for_targets(write, [], movie_row=movie_row)
        if intents:
            StatusOrchestrator(session=write).apply_and_project_statuses(intents)
        _activate_queue_monitor_after_playback_search(
            write,
            intents,
            search_triggered=bool(search_triggered),
            arr_command_ids=[int(search_command_id)] if search_command_id is not None else None,
        )
        write.commit()
    finally:
        write.close()

    return {
        "ok": True,
        "event": "playback_start",
        "media_type": "movie",
        "movie_id": movie_pk,
        "instance": instance_key,
        "dest_folder": dest_folder or "",
        "monitored_updated": monitored_updated,
        "search_triggered": bool(search_triggered),
        "arr_command_ids": [int(search_command_id)] if search_command_id is not None else [],
        "skipped_search_reason": skipped_search_reason,
        "was_monitored": was_monitored,
        "is_future": is_future,
        "status_intents_applied": len(intents),
    }


def _episode_season_number(session, episode: Episode) -> int:
    season = getattr(episode, "season", None)
    if season is not None:
        return int(getattr(season, "season_number", 0) or 0)
    season_row = session.query(Season).filter(Season.id == episode.season_id).first()
    return int(getattr(season_row, "season_number", 0) or 0) if season_row else 0


def _suppress_search_for_already_monitored(dest_folder: str | None = None) -> bool:
    from services.playback_dest_filters import suppress_search_already_monitored_for_dest

    return suppress_search_already_monitored_for_dest(dest_folder)


def _suppress_search_for_future_titles(dest_folder: str | None = None) -> bool:
    from services.playback_dest_filters import suppress_search_future_for_dest

    return suppress_search_future_for_dest(dest_folder)


def _playback_monitor_only_no_search(dest_folder: str | None = None) -> bool:
    from services.playback_dest_filters import monitor_only_for_dest

    return monitor_only_for_dest(dest_folder)


def _partition_playback_targets(
    session,
    series_row: Series,
    targets: list[Episode],
    *,
    now_date: date | None = None,
    dest_folder: str | None = None,
) -> dict[str, Any]:
    """Split lookahead targets into monitor vs search buckets.

    "Already monitored" suppress is always per-episode. Season mode then chooses
    SeasonSearch vs EpisodeSearch from whatever remains eligible per season.
    """
    eff = now_date or local_today()
    series_id = int(series_row.id)
    max_known_order = build_series_max_known_order_within_horizon(session, series_id, now_date=eff)

    to_monitor: list[Episode] = []
    search_eligible: list[Episode] = []
    future_episodes: list[Episode] = []
    is_future_by_episode: list[bool] = []
    monitor_only = _playback_monitor_only_no_search(dest_folder)
    suppress_future = (not monitor_only) and _suppress_search_for_future_titles(dest_folder)
    suppress_monitored = (not monitor_only) and _suppress_search_for_already_monitored(dest_folder)

    for ep in targets:
        season_number = _episode_season_number(session, ep)
        is_future = episode_is_future_for_playback_search(
            ep,
            season_number=season_number,
            series_max_known_order_within_horizon=max_known_order,
            now_date=eff,
        )
        is_future_by_episode.append(is_future)
        if is_future:
            future_episodes.append(ep)

        if not bool(getattr(ep, "sonarr_monitored", False)):
            to_monitor.append(ep)

        if monitor_only:
            continue
        if is_future and suppress_future:
            continue
        if bool(getattr(ep, "sonarr_monitored", False)) and suppress_monitored:
            continue
        search_eligible.append(ep)

    skipped_search_reason: str | None = None
    if monitor_only and targets:
        skipped_search_reason = "monitor_only_no_search"
    elif not search_eligible and targets:
        if future_episodes and suppress_future:
            skipped_search_reason = "future_only"
        elif not to_monitor:
            skipped_search_reason = "no_unmonitored_search_targets"
        elif suppress_monitored:
            skipped_search_reason = "suppressed_monitored"

    monitor_ids = [int(ep.sonarrid) for ep in to_monitor if getattr(ep, "sonarrid", None)]
    return {
        "to_monitor": to_monitor,
        "monitor_ids": monitor_ids,
        "search_eligible": search_eligible,
        "future_episodes": future_episodes,
        "future_count": len(future_episodes),
        "already_monitored_count": sum(1 for ep in targets if bool(getattr(ep, "sonarr_monitored", False))),
        "search_count": len(search_eligible),
        "skipped_search_reason": skipped_search_reason,
        "dest_folder": dest_folder or "",
    }


def _search_eligible_ids(search_eligible: list[Episode]) -> list[int]:
    return [int(ep.sonarrid) for ep in search_eligible if getattr(ep, "sonarrid", None)]


def _apply_local_series_monitored_after_playback(
    session,
    series_pk: int,
    *,
    season_numbers: list[int] | None = None,
) -> None:
    """Mirror Sonarr series/season On onto local rows after a successful Arr monitor call."""
    series_row = session.get(Series, int(series_pk))
    if series_row is None:
        return
    series_row.sonarr_monitored = True
    session.add(series_row)
    for sn in [int(s) for s in (season_numbers or [])]:
        season_row = (
            session.query(Season)
            .filter(
                Season.series_id == int(series_pk),
                Season.season_number == int(sn),
            )
            .first()
        )
        if season_row is None:
            continue
        if not bool(getattr(season_row, "sonarr_monitored", False)):
            season_row.sonarr_monitored = True
            session.add(season_row)


def _sonarr_series_monitor_http(
    sonarr_series_id: int,
    *,
    base_url: str,
    api_key: str,
    monitor_new_items: str | None = None,
    season_numbers: list[int] | None = None,
) -> bool:
    """Arr HTTP only: turn series monitored On (optionally seasons + monitorNewItems)."""
    if not sonarr_series_id:
        return False
    return bool(
        set_sonarr_series_monitored(
            int(sonarr_series_id),
            True,
            include_specials=bool(getattr(settings, "INCLUDE_SPECIALS", False)),
            season_numbers=[int(s) for s in (season_numbers or [])] or None,
            monitor_new_items=monitor_new_items,
            url=base_url,
            api_key=api_key,
        )
    )


def _ensure_playback_series_monitored(
    session,
    series_row: Series,
    *,
    base_url: str,
    api_key: str,
    monitor_new_items: str | None = None,
    season_numbers: list[int] | None = None,
) -> bool:
    """Turn Sonarr series monitored On; sync local flags.

    Prefer ``_sonarr_series_monitor_http`` + ``_apply_local_series_monitored_after_playback``
    when the caller already released its checkout across Arr HTTP.
    """
    if not getattr(series_row, "sonarrid", None):
        return False
    season_list = [int(s) for s in (season_numbers or [])]
    try:
        session.commit()
    except Exception:
        pass
    ok = _sonarr_series_monitor_http(
        int(series_row.sonarrid),
        base_url=base_url,
        api_key=api_key,
        monitor_new_items=monitor_new_items,
        season_numbers=season_list,
    )
    if ok:
        _apply_local_series_monitored_after_playback(
            session,
            int(series_row.id),
            season_numbers=season_list,
        )
    return bool(ok)


def _playback_target_season_numbers(session, targets: list[Episode]) -> list[int]:
    """Unique season numbers for playback targets (stable order)."""
    seen: set[int] = set()
    out: list[int] = []
    for ep in targets:
        sn = _episode_season_number(session, ep)
        if sn in seen:
            continue
        seen.add(sn)
        out.append(sn)
    return out


def _plan_playback_sonarr_search(
    session,
    *,
    targets: list[Episode],
    search_eligible: list[Episode],
    mode: str,
) -> dict[str, Any]:
    """DB-only: decide SeasonSearch vs EpisodeSearch scopes. No Arr HTTP."""
    empty: dict[str, Any] = {
        "kind": "none",
        "season_full_searches": [],
        "episode_ids": [],
        "episode_search_seasons": [],
        "eligible_ids": [],
    }
    if not search_eligible:
        return empty

    eligible_ids = _search_eligible_ids(search_eligible)
    if not eligible_ids:
        return empty

    if mode == "season":
        by_season_targets: dict[int, list[Episode]] = {}
        by_season_eligible: dict[int, list[Episode]] = {}
        for ep in targets:
            sn = _episode_season_number(session, ep)
            by_season_targets.setdefault(int(sn), []).append(ep)
        for ep in search_eligible:
            sn = _episode_season_number(session, ep)
            by_season_eligible.setdefault(int(sn), []).append(ep)

        season_full_searches: list[int] = []
        episode_ids: list[int] = []
        episode_search_seasons: list[int] = []
        for sn, elig in sorted(by_season_eligible.items()):
            season_targets = by_season_targets.get(int(sn)) or []
            elig_ids = {
                int(ep.id) for ep in elig if getattr(ep, "id", None) is not None
            }
            target_ids = {
                int(ep.id) for ep in season_targets if getattr(ep, "id", None) is not None
            }
            if target_ids and elig_ids == target_ids:
                season_full_searches.append(int(sn))
            else:
                episode_search_seasons.append(int(sn))
                for ep in elig:
                    if getattr(ep, "sonarrid", None):
                        episode_ids.append(int(ep.sonarrid))
        return {
            "kind": "season",
            "season_full_searches": season_full_searches,
            "episode_ids": episode_ids,
            "episode_search_seasons": episode_search_seasons,
            "eligible_ids": eligible_ids,
        }

    eligible_set = {int(ep.id) for ep in search_eligible if getattr(ep, "id", None) is not None}
    target_set = {int(ep.id) for ep in targets if getattr(ep, "id", None) is not None}
    full_target_scope = eligible_set == target_set and len(target_set) > 0
    if mode == "series" and full_target_scope:
        return {
            "kind": "series",
            "season_full_searches": [],
            "episode_ids": [],
            "episode_search_seasons": [],
            "eligible_ids": eligible_ids,
        }
    return {
        "kind": "episodes",
        "season_full_searches": [],
        "episode_ids": list(eligible_ids),
        "episode_search_seasons": [],
        "eligible_ids": eligible_ids,
    }


def _execute_playback_sonarr_search(
    plan: dict[str, Any],
    *,
    sonarr_series_id: int,
    series_id_for_log: int | None,
    base_url: str,
    api_key: str,
) -> dict[str, Any]:
    """Arr HTTP only: run the search plan from ``_plan_playback_sonarr_search``."""
    empty: dict[str, Any] = {
        "search_triggered": False,
        "arr_command_ids": [],
        "season_searches": {},
        "season_searches_failed": [],
        "episode_search": None,
        "episode_search_seasons": [],
    }
    if not sonarr_series_id or not isinstance(plan, dict):
        return empty
    kind = str(plan.get("kind") or "none")
    if kind == "none":
        return empty

    series_id = int(sonarr_series_id)
    command_ids: list[int] = []

    def _note_command(cid: int | None) -> bool:
        if cid is None:
            return False
        try:
            value = int(cid)
        except (TypeError, ValueError):
            return False
        if value > 0 and value not in command_ids:
            command_ids.append(value)
        return True

    if kind == "season":
        season_searches: dict[str, bool] = {}
        for sn in plan.get("season_full_searches") or []:
            ok = _note_command(
                trigger_sonarr_search(
                    series_id=series_id,
                    season_number=int(sn),
                    url=base_url,
                    api_key=api_key,
                )
            )
            season_searches[str(int(sn))] = ok

        episode_search_ok: bool | None = None
        episode_ids = [int(x) for x in (plan.get("episode_ids") or [])]
        episode_search_seasons = [int(x) for x in (plan.get("episode_search_seasons") or [])]
        if episode_ids:
            seen_ids: set[int] = set()
            unique_ids: list[int] = []
            for eid in episode_ids:
                if eid in seen_ids:
                    continue
                seen_ids.add(eid)
                unique_ids.append(eid)
            episode_search_ok = _note_command(
                trigger_sonarr_search(
                    series_id=series_id,
                    episode_ids=unique_ids,
                    url=base_url,
                    api_key=api_key,
                )
            )

        failed = [int(k) for k, v in season_searches.items() if not v]
        if failed:
            logger.warning(
                "playback: season search failed for series_id=%s seasons=%s",
                series_id_for_log,
                failed,
            )
        if episode_search_ok is False:
            logger.warning(
                "playback: episode search failed for series_id=%s seasons=%s",
                series_id_for_log,
                episode_search_seasons,
            )
        any_ok = any(season_searches.values()) or bool(episode_search_ok)
        return {
            "search_triggered": bool(any_ok),
            "arr_command_ids": list(command_ids),
            "season_searches": season_searches,
            "season_searches_failed": failed,
            "episode_search": episode_search_ok,
            "episode_search_seasons": episode_search_seasons,
        }

    if kind == "series":
        ok = _note_command(trigger_sonarr_search(series_id=series_id, url=base_url, api_key=api_key))
        return {
            "search_triggered": ok,
            "arr_command_ids": list(command_ids),
            "season_searches": {},
            "season_searches_failed": [],
            "episode_search": None,
            "episode_search_seasons": [],
        }

    eligible_ids = [int(x) for x in (plan.get("eligible_ids") or plan.get("episode_ids") or [])]
    ok = _note_command(
        trigger_sonarr_search(
            series_id=series_id,
            episode_ids=eligible_ids,
            url=base_url,
            api_key=api_key,
        )
    )
    return {
        "search_triggered": ok,
        "arr_command_ids": list(command_ids),
        "season_searches": {},
        "season_searches_failed": [],
        "episode_search": ok,
        "episode_search_seasons": [],
    }


def _trigger_playback_sonarr_search_for_row(
    session,
    *,
    series_row: Series,
    targets: list[Episode],
    search_eligible: list[Episode],
    mode: str,
    target_meta: dict[str, Any],
    base_url: str,
    api_key: str,
) -> dict[str, Any]:
    """Compatibility: plan under session, commit, then Arr HTTP with no further DB I/O."""
    if not search_eligible or not getattr(series_row, "sonarrid", None):
        return {
            "search_triggered": False,
            "season_searches": {},
            "season_searches_failed": [],
            "episode_search": None,
            "episode_search_seasons": [],
        }
    plan = _plan_playback_sonarr_search(
        session,
        targets=targets,
        search_eligible=search_eligible,
        mode=mode,
    )
    try:
        session.commit()
    except Exception:
        pass
    return _execute_playback_sonarr_search(
        plan,
        sonarr_series_id=int(series_row.sonarrid),
        series_id_for_log=int(series_row.id) if getattr(series_row, "id", None) else None,
        base_url=base_url,
        api_key=api_key,
    )


def _run_episode_search_for_row(session, series_row: Series, payload: dict[str, Any]) -> dict[str, Any]:
    """Compatibility wrapper: prefer ``_run_episode_search_for_series_id`` for new call sites."""
    return _run_episode_search_for_series_id(int(series_row.id), payload)


def _run_episode_search_for_series_id(series_pk: int, payload: dict[str, Any]) -> dict[str, Any]:
    # Same as movie playback: short DB scopes around Sonarr HTTP. Monitored cleanup
    # is handled on the next ARR sync when SKIP_PLACEHOLDERS_WHEN_MONITORED is on.
    event_payload = dict(payload) if isinstance(payload, dict) else {}

    session = get_session()
    try:
        series_row = session.get(Series, int(series_pk))
        if series_row is None:
            return {"ok": False, "skipped": "series_not_found", "series_id": int(series_pk)}
        instance_key = _row_instance_key(series_row)
        if bool(getattr(series_row, "is_deleted", False)):
            return {
                "ok": True,
                "skipped": "deleted_in_arr",
                "series_id": int(series_pk),
                "instance": instance_key,
            }

        file_path = _extract_file_path(event_payload)
        season_stub_row = _path_is_season_density_stub(session, series_row, file_path, event_payload)
        series_density_stub = False if season_stub_row else _path_is_series_density_stub(
            session, series_row, file_path, event_payload
        )
        density_stub = bool(series_density_stub or season_stub_row)
        season_stub_ph_id = int(season_stub_row.id) if season_stub_row is not None and getattr(season_stub_row, "id", None) else None
        if density_stub and not file_path:
            stub_ph = season_stub_row or _find_active_series_density_stub(session, int(series_pk))
            if stub_ph and getattr(stub_ph, "path", None):
                file_path = _normalize_path(stub_ph.path) or str(stub_ph.path)
                event_payload["file_path"] = file_path
        season_number, episode_number = _extract_season_episode(event_payload)
        if density_stub:
            restrict_sn = None
            if season_stub_row is not None and getattr(season_stub_row, "season_id", None):
                season_row = session.query(Season).filter(Season.id == int(season_stub_row.season_id)).first()
                if season_row is not None:
                    restrict_sn = int(getattr(season_row, "season_number", 0) or 0)
                    season_number = restrict_sn
            anchor_s, anchor_e = _catalog_anchor_season_episode(
                session,
                series_row,
                restrict_season_number=restrict_sn,
            )
            if anchor_s is not None:
                season_number = anchor_s
            if anchor_e is not None:
                episode_number = anchor_e

        targets, target_meta = _collect_episode_targets(session, series_row, season_number, episode_number)
        if density_stub:
            target_meta = dict(target_meta or {})
            target_meta["density_stub"] = True
            target_meta["density_stub_kind"] = "season" if season_stub_row else "series"
            target_meta["catalog_anchor"] = {"season": season_number, "episode": episode_number}
        if not targets:
            return {
                "ok": True,
                "event": "playback_start",
                "media_type": "episode",
                "series_id": int(series_pk),
                "instance": instance_key,
                "skipped": "no_targets",
                "target_meta": target_meta,
            }

        plex_key = _extract_plex_rating_key(event_payload)
        jelly_key = _extract_jellyfin_item_id(event_payload)
        if plex_key or jelly_key:
            stamp_targets = _episodes_for_media_id_stamp(
                session,
                targets,
                file_path=file_path,
                season_number=season_number,
                episode_number=episode_number,
            )
            stamp_kind = "unknown"
            if file_path:
                try:
                    from services.source_of_truth.filesystem import is_path_under_configured_roots

                    stamp_kind = (
                        "placeholder" if is_path_under_configured_roots(file_path) else "real"
                    )
                except Exception:
                    stamp_kind = "unknown"
            _stamp_episode_media_ids(
                session,
                stamp_targets,
                plex_key=plex_key or "",
                jelly_key=jelly_key or "",
                playback_kind=stamp_kind,
            )

        base_url, api_key = _resolve_endpoint("series", instance_key=instance_key or None)
        if not base_url or not api_key:
            return {
                "ok": False,
                "reason": "missing_series_arr_config",
                "series_id": int(series_pk),
                "instance": instance_key,
            }

        from services.playback_dest_filters import dest_folder_for_series_row

        dest_folder = dest_folder_for_series_row(series_row)
        sonarr_series_id = int(series_row.sonarrid) if getattr(series_row, "sonarrid", None) else None
        target_episode_pks = [int(ep.id) for ep in targets if getattr(ep, "id", None) is not None]
        target_sonarr_ids = {
            int(ep.sonarrid)
            for ep in targets
            if getattr(ep, "sonarrid", None)
        }
        try:
            session.commit()
        except Exception:
            pass
    finally:
        try:
            session.close()
        except Exception:
            pass

    series_entry, episode_rows = _fetch_playback_episode_flags_from_sonarr(
        sonarr_series_id=sonarr_series_id,
        target_sonarr_ids=target_sonarr_ids,
        base_url=base_url,
        api_key=api_key,
        series_id_for_log=int(series_pk),
    )

    session = get_session()
    try:
        series_row = session.get(Series, int(series_pk))
        if series_row is None:
            return {"ok": False, "reason": "series_not_found", "series_id": int(series_pk), "instance": instance_key}
        by_id = {
            int(ep.id): ep
            for ep in session.query(Episode).filter(Episode.id.in_(tuple(target_episode_pks))).all()
            if getattr(ep, "id", None) is not None
        }
        targets = [by_id[pk] for pk in target_episode_pks if pk in by_id]
        _apply_playback_episode_flags_from_sonarr(
            session,
            series_row,
            targets,
            series_entry=series_entry,
            episode_rows=episode_rows,
            target_ids=target_sonarr_ids,
        )
        targets = [ep for ep in targets if not bool(getattr(ep, "has_file", False))]
        if isinstance(target_meta, dict):
            target_meta = dict(target_meta)
            target_meta["search_target_count"] = len(targets)
        if not targets:
            try:
                session.commit()
            except Exception:
                pass
            return {
                "ok": True,
                "event": "playback_start",
                "media_type": "episode",
                "series_id": int(series_pk),
                "instance": instance_key,
                "skipped": "has_file",
                "target_meta": target_meta,
            }

        mode = _play_mode()
        partition = _partition_playback_targets(session, series_row, targets, dest_folder=dest_folder)
        to_monitor: list[Episode] = partition["to_monitor"]
        search_eligible: list[Episode] = partition["search_eligible"]
        monitor_ids: list[int] = partition["monitor_ids"]
        skipped_search_reason = partition.get("skipped_search_reason")
        future_count = int(partition.get("future_count") or 0)
        target_season_numbers = _playback_target_season_numbers(session, targets)
        to_monitor_pks = [int(ep.id) for ep in to_monitor if getattr(ep, "id", None) is not None]
        search_eligible_pks = [int(ep.id) for ep in search_eligible if getattr(ep, "id", None) is not None]
        target_pks_after = [int(ep.id) for ep in targets if getattr(ep, "id", None) is not None]
        search_plan = _plan_playback_sonarr_search(
            session,
            targets=targets,
            search_eligible=search_eligible,
            mode=mode,
        )
        try:
            session.commit()
        except Exception:
            pass
    finally:
        try:
            session.close()
        except Exception:
            pass

    monitor_result: dict[str, Any] = {
        "updated": 0,
        "failed": 0,
        "updated_ids": [],
        "failed_ids": [],
    }
    if monitor_ids:
        monitor_result = set_sonarr_episode_monitored(monitor_ids, True, url=base_url, api_key=api_key)
        ok_ids = {int(x) for x in (monitor_result.get("updated_ids") or [])}
        if ok_ids:
            write = get_session()
            try:
                eps = (
                    write.query(Episode)
                    .filter(Episode.id.in_(tuple(to_monitor_pks)))
                    .all()
                )
                for ep in eps:
                    if not getattr(ep, "sonarrid", None):
                        continue
                    if int(ep.sonarrid) not in ok_ids:
                        continue
                    ep.sonarr_monitored = True
                    write.add(ep)
                write.commit()
            finally:
                try:
                    write.close()
                except Exception:
                    pass
        if int(monitor_result.get("failed") or 0) > 0:
            logger.warning(
                "playback: episode monitor failed series_id=%s failed_ids=%s",
                series_pk,
                monitor_result.get("failed_ids") or [],
            )

    # Season/series play modes: series On (SeasonSearch) and mark involved seasons so
    # Sonarr UI/RSS match that scope. Also set monitorNewItems=all so new seasons follow.
    series_ensure_ok: bool | None = None
    if mode in {"season", "series"} and target_pks_after and sonarr_series_id:
        series_ensure_ok = _sonarr_series_monitor_http(
            int(sonarr_series_id),
            base_url=base_url,
            api_key=api_key,
            season_numbers=target_season_numbers,
            monitor_new_items="all",
        )
        if not series_ensure_ok:
            logger.warning(
                "playback: series/season monitor ensure failed series_id=%s mode=%s; skipping search",
                series_pk,
                mode,
            )

    search_result: dict[str, Any] = {
        "search_triggered": False,
        "arr_command_ids": [],
        "season_searches": {},
        "season_searches_failed": [],
        "episode_search": None,
        "episode_search_seasons": [],
    }
    if search_eligible_pks and series_ensure_ok is not False and sonarr_series_id:
        search_result = _execute_playback_sonarr_search(
            search_plan,
            sonarr_series_id=int(sonarr_series_id),
            series_id_for_log=int(series_pk),
            base_url=base_url,
            api_key=api_key,
        )
    elif search_eligible_pks and series_ensure_ok is False:
        skipped_search_reason = skipped_search_reason or "series_monitor_failed"
    search_triggered = bool(search_result.get("search_triggered"))
    arr_command_ids: list[int] = []
    for raw_cid in search_result.get("arr_command_ids") or []:
        try:
            cid = int(raw_cid)
        except (TypeError, ValueError):
            continue
        if cid > 0 and cid not in arr_command_ids:
            arr_command_ids.append(cid)

    reached_end_marked = False
    if bool((target_meta or {}).get("reached_end")) and sonarr_series_id:
        reached_end_marked = _sonarr_series_monitor_http(
            int(sonarr_series_id),
            base_url=base_url,
            api_key=api_key,
            monitor_new_items="all",
        )

    write = get_session()
    try:
        series_row = write.get(Series, int(series_pk))
        if series_row is None:
            return {"ok": False, "reason": "series_not_found", "series_id": int(series_pk), "instance": instance_key}
        if series_ensure_ok:
            _apply_local_series_monitored_after_playback(
                write,
                int(series_pk),
                season_numbers=target_season_numbers,
            )
        elif reached_end_marked:
            _apply_local_series_monitored_after_playback(write, int(series_pk))

        by_id = {
            int(ep.id): ep
            for ep in write.query(Episode).filter(Episode.id.in_(tuple(target_pks_after or [0]))).all()
            if getattr(ep, "id", None) is not None
        }
        search_eligible = [by_id[pk] for pk in search_eligible_pks if pk in by_id]
        season_stub_row = write.get(Placeholder, int(season_stub_ph_id)) if season_stub_ph_id else None
        series_stub_row = (
            _find_active_series_density_stub(write, int(series_pk)) if series_density_stub else None
        )
        density_stub_ph = season_stub_row or series_stub_row
        intents = _placeholder_intents_for_targets(
            write,
            search_eligible if not density_stub_ph else [],
            series_stub=density_stub_ph if (density_stub_ph is not None and search_triggered) else None,
        )
        if intents:
            StatusOrchestrator(session=write).apply_and_project_statuses(intents)
        _activate_queue_monitor_after_playback_search(
            write,
            intents,
            search_triggered=bool(search_triggered),
            arr_command_ids=arr_command_ids,
        )
        write.commit()
    except Exception:
        try:
            write.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            write.close()
        except Exception:
            pass

    return {
        "ok": True,
        "event": "playback_start",
        "media_type": "episode",
        "series_id": int(series_pk),
        "instance": instance_key,
        "mode": mode,
        "targets": len(target_pks_after),
        "target_meta": target_meta,
        "future_targets": future_count,
        "search_targets": len(search_eligible_pks),
        "monitor_only_targets": max(0, len(target_pks_after) - len(search_eligible_pks)),
        "skipped_search_reason": skipped_search_reason,
        "monitor_updated": int(monitor_result.get("updated", 0)),
        "monitor_failed": int(monitor_result.get("failed", 0)),
        "monitor_failed_ids": list(monitor_result.get("failed_ids") or []),
        "series_ensure_ok": series_ensure_ok,
        "search_triggered": bool(search_triggered),
        "arr_command_ids": list(arr_command_ids),
        "season_searches": search_result.get("season_searches") or {},
        "season_searches_failed": list(search_result.get("season_searches_failed") or []),
        "episode_search": search_result.get("episode_search"),
        "episode_search_seasons": list(search_result.get("episode_search_seasons") or []),
        "reached_end_marked": bool(reached_end_marked),
        "status_intents_applied": len(intents),
    }


def _should_schedule_delayed_fallback(
    selection: dict[str, Any],
    chosen_instance: str | None,
    *,
    media_type: str,
) -> bool:
    mt = 'movie' if media_type == 'movie' else 'tv'
    if not _fallback_enabled(media_type=mt):
        return False
    if not chosen_instance:
        return False
    fallbacks = selection.get('fallback_instances') or []
    if not fallbacks and selection.get('fallback_instance'):
        fallbacks = [selection.get('fallback_instance')]
    if not fallbacks:
        return False
    # Schedule when the preferred (usually path-matched) Arr search fired, even if Always
    # instances were also searched in the same play.
    return chosen_instance == selection.get('preferred_instance')


def _enqueue_delayed_fallback(
    session,
    *,
    media_type: str,
    payload: dict[str, Any],
    preferred_instance: str,
    fallback_instances: list[str],
    source_instance: str | None,
) -> int | None:
    mt = 'movie' if media_type == 'movie' else 'tv'
    if not _fallback_enabled(media_type=mt):
        return None

    timeout_minutes = _fallback_timeout_minutes()
    if timeout_minutes <= 0:
        return None

    queue = [str(k).strip().lower() for k in (fallback_instances or []) if str(k or '').strip()]
    if not queue:
        return None

    from services.source_of_truth.job_priority import default_priority_for

    job = Job(
        job_type=PLAYBACK_FALLBACK_JOB_TYPE,
        payload={
            'media_type': media_type,
            'preferred_instance': preferred_instance,
            'fallback_instances': queue,
            'fallback_instance': queue[0],
            'source_instance': source_instance,
            'payload': dict(payload),
        },
        status='PENDING',
        max_attempts=3,
        run_after=datetime.now(timezone.utc) + timedelta(minutes=timeout_minutes),
        priority=default_priority_for(PLAYBACK_FALLBACK_JOB_TYPE),
    )
    session.add(job)
    session.flush()
    logger.info(
        f"Enqueued playback fallback job job_id={job.id} media_type={media_type} preferred={preferred_instance} fallback_queue={queue}",
        extra={'emoji_type': 'processing'},
    )
    return int(job.id)


def _process_movie_playback(payload: dict[str, Any], context: dict[str, Any], source_instance: str | None) -> dict[str, Any]:
    session = get_session()
    try:
        movie_rows = _find_movie_rows(
            session,
            tmdb_id=context.get("tmdb_id"),
            imdb_id=context.get("imdb_id"),
            file_path=context.get("file_path"),
        )
        playback_kind = str(context.get("playback_kind") or "unknown")
        plex_key = str(context.get("plex_id") or "").strip()
        jelly_key = str(context.get("jellyfin_id") or "").strip()
        if plex_key or jelly_key:
            stamp_rows = _movies_for_media_id_stamp(session, movie_rows, context)
            _stamp_movie_media_ids(
                session,
                stamp_rows,
                plex_key=plex_key,
                jelly_key=jelly_key,
                playback_kind=playback_kind,
            )

        active_rows = _active_rows_by_instance(movie_rows)

        if playback_kind == "real":
            selection = _select_movie_real_rows(active_rows, context.get("file_path"))
        elif playback_kind == "placeholder":
            selection = _select_placeholder_rows(
                active_rows,
                media_type="movie",
                file_path=context.get("file_path"),
            )
        else:
            return {"ok": False, "reason": "unresolved_movie_playback_kind"}

        selected_rows = selection.get("rows") or []
        if not selected_rows:
            return {
                "ok": True,
                "event": "playback_start",
                "media_type": "movie",
                "playback_kind": playback_kind,
                "skipped": "real_movie_noop" if playback_kind == "real" else "no_active_row",
                "selection_reason": selection.get("selection_reason"),
                "root_match": selection.get("root_match"),
                "qualifying_instances": selection.get("qualifying_instances") or sorted(active_rows.keys()),
            }

        selected_ids = [int(r.id) for r in selected_rows if getattr(r, "id", None)]
        selection_meta = {
            "preferred_instance": selection.get("preferred_instance"),
            "fallback_instances": list(
                selection.get("fallback_instances")
                or ([selection.get("fallback_instance")] if selection.get("fallback_instance") else [])
            ),
            "chosen_instances": selection.get("chosen_instances") or [],
            "selection_reason": selection.get("selection_reason"),
            "qualifying_instances": selection.get("qualifying_instances") or [],
            "root_match": selection.get("root_match"),
        }
        try:
            session.commit()
        except Exception:
            pass
        try:
            session.close()
        except Exception:
            pass
        session = None

        per_instance_results: list[dict[str, Any]] = []
        fallback_job_id: int | None = None
        for mid in selected_ids:
            result = _run_movie_search_for_movie_id(mid)
            if result.get("skipped") == "movie_not_found":
                continue
            per_instance_results.append(result)
            chosen_instance = str(result.get("instance") or "")
            if result.get("search_triggered") and _should_schedule_delayed_fallback(
                {
                    "preferred_instance": selection_meta["preferred_instance"],
                    "fallback_instances": selection_meta["fallback_instances"],
                    "fallback_instance": (selection_meta["fallback_instances"] or [None])[0],
                },
                chosen_instance,
                media_type="movie",
            ):
                fb = get_session()
                try:
                    fallback_job_id = _enqueue_delayed_fallback(
                        fb,
                        media_type="movie",
                        payload=payload,
                        preferred_instance=str(selection_meta["preferred_instance"] or ""),
                        fallback_instances=list(selection_meta["fallback_instances"]),
                        source_instance=source_instance,
                    )
                    fb.commit()
                finally:
                    try:
                        fb.close()
                    except Exception:
                        pass

        return {
            "ok": True,
            "event": "playback_start",
            "media_type": "movie",
            "playback_kind": playback_kind,
            "selection_reason": selection_meta["selection_reason"],
            "qualifying_instances": selection_meta["qualifying_instances"],
            "chosen_instances": selection_meta["chosen_instances"],
            "root_match": selection_meta["root_match"],
            "fallback_job_id": fallback_job_id,
            "results": per_instance_results,
        }
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def _process_episode_playback(payload: dict[str, Any], context: dict[str, Any], source_instance: str | None) -> dict[str, Any]:
    # Ensure density-stub path from context is visible to search helpers that read payload.
    event_payload = payload
    ctx_path = context.get("file_path")
    if ctx_path and not _extract_file_path(payload):
        event_payload = dict(payload)
        event_payload["file_path"] = ctx_path

    session = get_session()
    try:
        sonarr_id, _ = _extract_series_ids(event_payload)
        series_rows = _find_series_rows(
            session,
            sonarr_id=sonarr_id,
            tvdb_id=context.get("tvdb_id"),
            imdb_id=context.get("imdb_id"),
            file_path=context.get("file_path") or _extract_file_path(event_payload),
        )
        # Density stub / Tracearr may only give us series_id on path_info.
        if not series_rows:
            path_info = context.get("path_info") if isinstance(context.get("path_info"), dict) else {}
            sid = path_info.get("series_id") or context.get("series_id")
            if sid is not None:
                row = session.query(Series).filter(Series.id == int(sid), Series.is_deleted == False).first()  # noqa: E712
                if row is not None:
                    series_rows = [row]
        active_rows = _active_rows_by_instance(series_rows)
        playback_kind = str(context.get("playback_kind") or "unknown")

        if playback_kind == "placeholder":
            selection = _select_placeholder_rows(
                active_rows,
                media_type="tv",
                file_path=context.get("file_path") or _extract_file_path(event_payload),
            )
        elif playback_kind == "real":
            selection = _select_tv_real_rows(
                active_rows,
                context.get("file_path") or _extract_file_path(event_payload),
            )
        else:
            return {"ok": False, "reason": "unresolved_episode_playback_kind"}

        selected_rows = selection.get("rows") or []
        if not selected_rows:
            return {
                "ok": True,
                "event": "playback_start",
                "media_type": "episode",
                "playback_kind": playback_kind,
                "skipped": "no_active_row",
                "qualifying_instances": selection.get("qualifying_instances") or [],
                "selection_reason": selection.get("selection_reason"),
                "root_match": selection.get("root_match"),
            }

        selected_ids = [int(r.id) for r in selected_rows if getattr(r, "id", None)]
        selection_meta = {
            "preferred_instance": selection.get("preferred_instance"),
            "fallback_instances": list(
                selection.get("fallback_instances")
                or ([selection.get("fallback_instance")] if selection.get("fallback_instance") else [])
            ),
            "chosen_instances": selection.get("chosen_instances") or [],
            "selection_reason": selection.get("selection_reason"),
            "qualifying_instances": selection.get("qualifying_instances") or [],
            "root_match": selection.get("root_match"),
        }
        try:
            session.commit()
        except Exception:
            pass
        try:
            session.close()
        except Exception:
            pass
        session = None

        per_instance_results: list[dict[str, Any]] = []
        fallback_job_id: int | None = None
        for sid in selected_ids:
            result = _run_episode_search_for_series_id(sid, event_payload)
            if result.get("skipped") == "series_not_found":
                continue
            per_instance_results.append(result)
            chosen_instance = str(result.get("instance") or "")
            if result.get("search_triggered") and _should_schedule_delayed_fallback(
                {
                    "preferred_instance": selection_meta["preferred_instance"],
                    "fallback_instances": selection_meta["fallback_instances"],
                    "fallback_instance": (selection_meta["fallback_instances"] or [None])[0],
                },
                chosen_instance,
                media_type="episode",
            ):
                fb = get_session()
                try:
                    fallback_job_id = _enqueue_delayed_fallback(
                        fb,
                        media_type="episode",
                        payload=event_payload,
                        preferred_instance=str(selection_meta["preferred_instance"] or ""),
                        fallback_instances=list(selection_meta["fallback_instances"]),
                        source_instance=source_instance,
                    )
                    fb.commit()
                finally:
                    try:
                        fb.close()
                    except Exception:
                        pass

        return {
            "ok": True,
            "event": "playback_start",
            "media_type": "episode",
            "playback_kind": playback_kind,
            "selection_reason": selection_meta["selection_reason"],
            "qualifying_instances": selection_meta["qualifying_instances"],
            "chosen_instances": selection_meta["chosen_instances"],
            "root_match": selection_meta["root_match"],
            "fallback_job_id": fallback_job_id,
            "results": per_instance_results,
        }
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def _preferred_movie_import_succeeded(preferred_row: Movie | None) -> bool:
    return bool(preferred_row and getattr(preferred_row, 'has_file', False))


def _preferred_episode_import_succeeded(session, preferred_row: Series | None, payload: dict[str, Any]) -> bool:
    """Compatibility wrapper; prefer ``_preferred_episode_import_succeeded_for_series_id``."""
    if preferred_row is None or getattr(preferred_row, "id", None) is None:
        return False
    return _preferred_episode_import_succeeded_for_series_id(int(preferred_row.id), payload)


def _preferred_episode_import_succeeded_for_series_id(
    series_pk: int | None,
    payload: dict[str, Any],
) -> bool:
    """True when preferred-instance targets already have files (live Sonarr hasFile).

    Owns short sessions around Arr HTTP so the caller can release its checkout first.
    """
    if series_pk is None:
        return False

    session = get_session()
    try:
        preferred_row = session.get(Series, int(series_pk))
        if preferred_row is None or bool(getattr(preferred_row, "is_deleted", False)):
            return False
        season_number, episode_number = _extract_season_episode(payload)
        targets, target_meta = _collect_episode_targets(
            session, preferred_row, season_number, episode_number
        )
        if target_meta.get("reason"):
            return False
        if not targets:
            return True
        instance_key = _row_instance_key(preferred_row)
        base_url, api_key = _resolve_endpoint("series", instance_key=instance_key or None)
        sonarr_series_id = (
            int(preferred_row.sonarrid) if getattr(preferred_row, "sonarrid", None) else None
        )
        target_episode_pks = [int(ep.id) for ep in targets if getattr(ep, "id", None) is not None]
        target_ids = {
            int(ep.sonarrid)
            for ep in targets
            if getattr(ep, "sonarrid", None)
        }
        local_all_have_file = all(bool(getattr(ep, "has_file", False)) for ep in targets)
        try:
            session.commit()
        except Exception:
            pass
    finally:
        try:
            session.close()
        except Exception:
            pass

    if not base_url or not api_key or not sonarr_series_id:
        return bool(local_all_have_file)

    series_entry, episode_rows = _fetch_playback_episode_flags_from_sonarr(
        sonarr_series_id=sonarr_series_id,
        target_sonarr_ids=target_ids,
        base_url=base_url,
        api_key=api_key,
        series_id_for_log=int(series_pk),
    )

    write = get_session()
    try:
        preferred_row = write.get(Series, int(series_pk))
        if preferred_row is None:
            return False
        by_id = {
            int(ep.id): ep
            for ep in write.query(Episode).filter(Episode.id.in_(tuple(target_episode_pks or [0]))).all()
            if getattr(ep, "id", None) is not None
        }
        targets = [by_id[pk] for pk in target_episode_pks if pk in by_id]
        _apply_playback_episode_flags_from_sonarr(
            write,
            preferred_row,
            targets,
            series_entry=series_entry,
            episode_rows=episode_rows,
            target_ids=target_ids,
        )
        write.commit()
        return all(bool(getattr(ep, "has_file", False)) for ep in targets)
    finally:
        try:
            write.close()
        except Exception:
            pass


def process_playback_fallback_job(session, job: Job) -> dict[str, Any]:
    from services.postgres.db import release_handler_session

    payload = job.payload or {}
    media_type = str(payload.get('media_type') or '').strip().lower()
    preferred_raw = str(payload.get('preferred_instance') or '').strip().lower()
    event_payload = payload.get('payload') if isinstance(payload.get('payload'), dict) else {}
    event_payload = _prefetch_playback_media_http(event_payload if isinstance(event_payload, dict) else {})
    source_instance = payload.get('source_instance')

    if media_type not in {'movie', 'episode'}:
        return {'ok': False, 'reason': 'invalid_media_type'}

    if not _fallback_enabled(media_type='movie' if media_type == 'movie' else 'tv'):
        return {'ok': True, 'skipped': 'playback_fallback_disabled'}

    arr_type = 'radarr' if media_type == 'movie' else 'sonarr'
    preferred_instance = _coerce_instance_key(arr_type, preferred_raw)

    raw_queue = payload.get('fallback_instances')
    if not isinstance(raw_queue, list) or not raw_queue:
        legacy = payload.get('fallback_instance')
        raw_queue = [legacy] if legacy else []
    fallback_instances = [
        key
        for key in (_coerce_instance_key(arr_type, item) for item in raw_queue)
        if key
    ]
    if not preferred_instance or not fallback_instances:
        return {'ok': False, 'reason': 'invalid_fallback_instances'}

    context = _resolve_playback_context(session, event_payload)
    head, *tail = fallback_instances

    preferred_pk: int | None = None
    fallback_pk: int | None = None
    preferred_movie_has_file = False

    if media_type == 'movie':
        movie_rows = _find_movie_rows(
            session,
            tmdb_id=context.get('tmdb_id'),
            imdb_id=context.get('imdb_id'),
            file_path=context.get('file_path'),
        )
        active_rows = _active_rows_by_instance(movie_rows)
        preferred_row = active_rows.get(preferred_instance)
        preferred_movie_has_file = _preferred_movie_import_succeeded(preferred_row)
        if preferred_row is not None and getattr(preferred_row, "id", None) is not None:
            preferred_pk = int(preferred_row.id)
        fallback_row = active_rows.get(head)
        if fallback_row is not None and getattr(fallback_row, "id", None) is not None:
            fallback_pk = int(fallback_row.id)
    else:
        sonarr_id, _ = _extract_series_ids(event_payload)
        series_rows = _find_series_rows(
            session,
            sonarr_id=sonarr_id,
            tvdb_id=context.get('tvdb_id'),
            imdb_id=context.get('imdb_id'),
            file_path=context.get('file_path'),
        )
        active_rows = _active_rows_by_instance(series_rows)
        preferred_row = active_rows.get(preferred_instance)
        if preferred_row is not None and getattr(preferred_row, "id", None) is not None:
            preferred_pk = int(preferred_row.id)
        fallback_row = active_rows.get(head)
        if fallback_row is not None and getattr(fallback_row, "id", None) is not None:
            fallback_pk = int(fallback_row.id)

    # Nested Arr search owns short sessions; do not pin the claim checkout across HTTP.
    release_handler_session(session)

    if media_type == 'movie':
        if preferred_movie_has_file:
            return {'ok': True, 'skipped': 'preferred_imported', 'preferred_instance': preferred_instance}

        if fallback_pk is None:
            requeue_id = None
            if tail:
                fb = get_session()
                try:
                    requeue_id = _enqueue_delayed_fallback(
                        fb,
                        media_type='movie',
                        payload=event_payload,
                        preferred_instance=preferred_instance,
                        fallback_instances=tail,
                        source_instance=source_instance,
                    )
                    fb.commit()
                finally:
                    try:
                        fb.close()
                    except Exception:
                        pass
            return {
                'ok': True,
                'skipped': 'fallback_no_active_row',
                'fallback_instance': head,
                'fallback_instances': fallback_instances,
                'requeue_job_id': requeue_id,
            }

        result = _run_movie_search_for_movie_id(int(fallback_pk))
        requeue_id = None
        if result.get('search_triggered') and tail:
            still_waiting = True
            if preferred_pk is not None:
                check = get_session()
                try:
                    preferred_row = check.get(Movie, int(preferred_pk))
                    still_waiting = not _preferred_movie_import_succeeded(preferred_row)
                finally:
                    try:
                        check.close()
                    except Exception:
                        pass
            if still_waiting:
                fb = get_session()
                try:
                    requeue_id = _enqueue_delayed_fallback(
                        fb,
                        media_type='movie',
                        payload=event_payload,
                        preferred_instance=preferred_instance,
                        fallback_instances=tail,
                        source_instance=source_instance,
                    )
                    fb.commit()
                finally:
                    try:
                        fb.close()
                    except Exception:
                        pass
        return {
            'ok': True,
            'event': 'playback_fallback',
            'media_type': 'movie',
            'preferred_instance': preferred_instance,
            'fallback_instance': head,
            'fallback_instances': fallback_instances,
            'requeue_job_id': requeue_id,
            'result': result,
        }

    if _preferred_episode_import_succeeded_for_series_id(preferred_pk, event_payload):
        return {'ok': True, 'skipped': 'preferred_imported', 'preferred_instance': preferred_instance}

    if fallback_pk is None:
        requeue_id = None
        if tail:
            fb = get_session()
            try:
                requeue_id = _enqueue_delayed_fallback(
                    fb,
                    media_type='episode',
                    payload=event_payload,
                    preferred_instance=preferred_instance,
                    fallback_instances=tail,
                    source_instance=source_instance,
                )
                fb.commit()
            finally:
                try:
                    fb.close()
                except Exception:
                    pass
        return {
            'ok': True,
            'skipped': 'fallback_no_active_row',
            'fallback_instance': head,
            'fallback_instances': fallback_instances,
            'requeue_job_id': requeue_id,
        }

    result = _run_episode_search_for_series_id(int(fallback_pk), event_payload)
    requeue_id = None
    if (
        result.get('search_triggered')
        and tail
        and not _preferred_episode_import_succeeded_for_series_id(preferred_pk, event_payload)
    ):
        fb = get_session()
        try:
            requeue_id = _enqueue_delayed_fallback(
                fb,
                media_type='episode',
                payload=event_payload,
                preferred_instance=preferred_instance,
                fallback_instances=tail,
                source_instance=source_instance,
            )
            fb.commit()
        finally:
            try:
                fb.close()
            except Exception:
                pass
    return {
        'ok': True,
        'event': 'playback_fallback',
        'media_type': 'episode',
        'preferred_instance': preferred_instance,
        'fallback_instance': head,
        'fallback_instances': fallback_instances,
        'requeue_job_id': requeue_id,
        'result': result,
    }


def process_playback_start_event(payload: dict[str, Any], instance: str | None = None) -> dict[str, Any]:
    # Plex/Jellyfin path enrichment with no DB checkout held.
    payload = _prefetch_playback_media_http(payload if isinstance(payload, dict) else {})
    session = get_session()
    try:
        context = _resolve_playback_context(session, payload)
        media_type = str(context.get("media_type") or "unknown")

        logger.info(
            f"Playback routing source={instance or 'unknown'} media_type={media_type} "
            f"kind={context.get('playback_kind')} path={context.get('file_path')}",
            extra={"emoji_type": "playback"},
        )

        # Snapshot routing context, release checkout before Arr-heavy search paths.
        try:
            session.commit()
        except Exception:
            pass
        try:
            session.close()
        except Exception:
            pass
        session = None

        # Selection + Arr search own short sessions; do not hold a parent checkout.
        if media_type == "movie":
            result = _process_movie_playback(payload, context, instance)
        elif media_type == "episode":
            result = _process_episode_playback(payload, context, instance)
        else:
            result = {"ok": False, "reason": "unresolved_playback_media_type"}

        # Wake queue monitor only after flags are visible to other connections.
        _notify_queue_monitor_signal()
        logger.info(
            f"Processed playback_start media_type={media_type} result={result}",
            extra={"emoji_type": "processing"},
        )
        return result
    except Exception:
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
        raise
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass


def apply_search_queued_for_playback(session, payload: dict[str, Any]) -> int:
    """Apply DisplayStatus.SEARCH_QUEUED to placeholder(s) matching a playback payload.

    Used by the webhook receiver when a playback_start event arrives while the
    startup-sync gate is closed. Provides immediate UI feedback ("Search queued")
    so the user knows their playback request was received and will be processed
    once prerequisites finish.

    Returns: number of intents successfully applied (0 if no matching placeholders).

    Caller is responsible for owning the transaction. We DO NOT commit here.
    Does not call Plex/Jellyfin; path enrichment belongs in
    ``_prefetch_playback_media_http`` before the session is opened.
    """
    try:
        context = _resolve_playback_context(session, payload)
    except Exception as exc:
        logger.debug(
            f"apply_search_queued_for_playback: context resolution failed: {exc}",
            extra={"emoji_type": "debug"},
        )
        return 0

    media_type = str(context.get('media_type') or 'unknown')

    intents: list[StatusIntent] = []

    if media_type == 'movie':
        movie_rows = _find_movie_rows(
            session,
            tmdb_id=context.get('tmdb_id'),
            imdb_id=context.get('imdb_id'),
            file_path=context.get('file_path'),
        )
        active_rows = _active_rows_by_instance(movie_rows)
        plex_key = str(context.get('plex_id') or '').strip()
        jelly_key = str(context.get('jellyfin_id') or '').strip()
        gated_kind = str(context.get('playback_kind') or 'unknown')
        if plex_key or jelly_key:
            stamp_rows = _movies_for_media_id_stamp(session, list(active_rows.values()), context)
            _stamp_movie_media_ids(
                session,
                stamp_rows,
                plex_key=plex_key,
                jelly_key=jelly_key,
                playback_kind=gated_kind,
            )
        for row in active_rows.values():
            ph_rows = (
                session.query(Placeholder)
                .filter(
                    Placeholder.movie_id == row.id,
                    Placeholder.has_placeholder == True,  # noqa: E712
                )
                .all()
            )
            for ph in ph_rows:
                intents.append(
                    StatusIntent(
                        placeholder_id=int(ph.id),
                        new_status=DisplayStatus.SEARCH_QUEUED.value,
                        reason='search_queued',
                        source=StatusSource.EVENT_PLAYBACK_STARTED,
                        trigger_nfo_refresh=True,
                        metadata={'gated_playback': True},
                    )
                )
    elif media_type == 'episode':
        sonarr_id, _tvdb = _extract_series_ids(payload)
        path_info = context.get('path_info') if isinstance(context.get('path_info'), dict) else {}
        series_rows = _find_series_rows(
            session,
            sonarr_id=sonarr_id,
            tvdb_id=context.get('tvdb_id'),
            imdb_id=context.get('imdb_id'),
            file_path=context.get('file_path'),
        )
        # Density stub / Tracearr / episode-level TVDB may only give series_id on path_info.
        if not series_rows:
            sid = path_info.get('series_id') or context.get('series_id')
            if sid is not None:
                row = session.query(Series).filter(Series.id == int(sid), Series.is_deleted == False).first()  # noqa: E712
                if row is not None:
                    series_rows = [row]
        active_rows = _active_rows_by_instance(series_rows)
        path_series_id = path_info.get('series_id')
        try:
            path_series_id_int = int(path_series_id) if path_series_id is not None else None
        except (TypeError, ValueError):
            path_series_id_int = None
        for series_row in active_rows.values():
            season_number = None
            episode_number = None
            try:
                season_number, episode_number = _extract_season_episode(payload)
                targets, _meta = _collect_episode_targets(session, series_row, season_number, episode_number)
            except Exception:
                targets = []
            plex_key = str(context.get('plex_id') or '').strip()
            jelly_key = str(context.get('jellyfin_id') or '').strip()
            if plex_key or jelly_key:
                # Only stamp the path-matched series (or path-matched episodes) so sibling
                # Arr rows do not inherit the played Plex/Jellyfin item id.
                if path_series_id_int is not None:
                    if int(getattr(series_row, 'id', 0) or 0) != path_series_id_int:
                        stamp_targets = []
                    else:
                        stamp_targets = _episodes_for_media_id_stamp(
                            session,
                            targets,
                            file_path=context.get('file_path'),
                            season_number=season_number,
                            episode_number=episode_number,
                        )
                elif _normalize_path(context.get('file_path')):
                    stamp_targets = _episodes_for_media_id_stamp(
                        session,
                        targets,
                        file_path=context.get('file_path'),
                        season_number=None,
                        episode_number=None,
                    )
                else:
                    stamp_targets = []
                _stamp_episode_media_ids(
                    session,
                    stamp_targets,
                    plex_key=plex_key,
                    jelly_key=jelly_key,
                    playback_kind=str(context.get('playback_kind') or 'unknown'),
                )

            # Season/series density stubs have episode_id null; status the stub row itself.
            file_path = _normalize_path(context.get('file_path')) or _extract_file_path(payload)
            season_stub_row = _path_is_season_density_stub(session, series_row, file_path, payload)
            series_density_stub = (
                False
                if season_stub_row
                else _path_is_series_density_stub(session, series_row, file_path, payload)
            )
            density_stub_ph = season_stub_row
            if density_stub_ph is None and series_density_stub:
                density_stub_ph = _find_active_series_density_stub(session, int(series_row.id))
            if density_stub_ph is None:
                stub_kind = str(path_info.get('density_stub_kind') or '').strip().lower()
                if stub_kind == 'season' and path_series_id_int == int(getattr(series_row, 'id', 0) or 0):
                    season_id = path_info.get('season_id')
                    try:
                        season_id_int = int(season_id) if season_id is not None else None
                    except (TypeError, ValueError):
                        season_id_int = None
                    if season_id_int is not None:
                        density_stub_ph = _find_active_season_density_stub(
                            session, season_id=season_id_int
                        )
                elif stub_kind == 'series' and path_series_id_int == int(getattr(series_row, 'id', 0) or 0):
                    density_stub_ph = _find_active_series_density_stub(session, int(series_row.id))

            if density_stub_ph is not None and getattr(density_stub_ph, 'id', None):
                intents.append(
                    StatusIntent(
                        placeholder_id=int(density_stub_ph.id),
                        new_status=DisplayStatus.SEARCH_QUEUED.value,
                        reason='search_queued',
                        source=StatusSource.EVENT_PLAYBACK_STARTED,
                        trigger_nfo_refresh=True,
                        metadata={'gated_playback': True, 'density_stub': True},
                    )
                )
                continue

            # SEARCH_QUEUED only for episodes that still need a file (DB flag; gated path
            # does not always pay for a live Arr refresh).
            episode_ids = [
                int(ep.id)
                for ep in targets
                if getattr(ep, 'id', None) and not bool(getattr(ep, 'has_file', False))
            ]
            if not episode_ids:
                continue
            ph_rows = (
                session.query(Placeholder)
                .filter(
                    Placeholder.episode_id.in_(episode_ids),
                    Placeholder.has_placeholder == True,  # noqa: E712
                )
                .all()
            )
            for ph in ph_rows:
                intents.append(
                    StatusIntent(
                        placeholder_id=int(ph.id),
                        new_status=DisplayStatus.SEARCH_QUEUED.value,
                        reason='search_queued',
                        source=StatusSource.EVENT_PLAYBACK_STARTED,
                        trigger_nfo_refresh=True,
                        metadata={'gated_playback': True},
                    )
                )

    if not intents:
        return 0

    try:
        return int(StatusOrchestrator(session=session).apply_status_intents(intents))
    except Exception as exc:
        logger.warning(
            f"apply_search_queued_for_playback: failed to apply intents: {exc}",
            extra={'emoji_type': 'warning'},
        )
        return 0
