import json
import os
from pathlib import Path
from typing import Any, Literal, Optional
try:
    from dotenv import load_dotenv
except Exception:
    # Fallback shim when python-dotenv isn't installed in the runtime.
    # The real project normally depends on python-dotenv; this no-op
    # implementation allows lightweight maintenance scripts to import
    # the config module without requiring the external package.
    def load_dotenv(path=None, **kwargs):
        return False
from pydantic_settings import BaseSettings
from pydantic import validator, root_validator
import logging

logger = logging.getLogger(__name__)


def parse_configured_arr_instances_json(raw: str) -> list[dict[str, Any]]:
    """Parse ``ARR_INSTANCES_JSON`` into the same normalized list as ``Settings.configured_arr_instances``.

    Identity is ``instance_key`` (+ ``instance_id`` for webhooks). List order / ``priority``
    is rank. Legacy ``role`` / ``is_4k`` fields in saved JSON are ignored.
    """
    parsed_instances: list[dict[str, Any]] = []
    raw_str = str(raw or "").strip()

    if raw_str:
        try:
            payload = json.loads(raw_str)
            if isinstance(payload, list):
                for item in payload:
                    if not isinstance(item, dict):
                        continue
                    arr_type = str(item.get("arr_type") or item.get("type") or "").strip().lower()
                    if arr_type not in {"radarr", "sonarr"}:
                        continue
                    key_raw = str(item.get("instance_key") or item.get("key") or item.get("name") or "").strip().lower()
                    instance_key = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in key_raw).strip("_-")
                    url = str(item.get("url") or "").strip()
                    api_key = str(item.get("api_key") or item.get("apikey") or "").strip()
                    if not instance_key or not url or not api_key:
                        continue
                    instance_id = str(item.get("instance_id") or item.get("id") or "").strip().lower()
                    if not instance_id:
                        instance_id = f"{arr_type}_{instance_key}"
                    aliases_raw = item.get("instance_key_aliases") if isinstance(item.get("instance_key_aliases"), list) else []
                    instance_key_aliases: list[str] = []
                    for a in aliases_raw:
                        akey = "".join(
                            ch if ch.isalnum() or ch in {"_", "-"} else "_"
                            for ch in str(a or "").strip().lower()
                        ).strip("_-")
                        if akey and akey != instance_key and akey not in instance_key_aliases:
                            instance_key_aliases.append(akey)
                    try:
                        priority = int(item.get("priority"))
                    except Exception:
                        priority = -1
                    parsed_instances.append(
                        {
                            "instance_id": instance_id,
                            "instance_key": instance_key,
                            "instance_key_aliases": instance_key_aliases,
                            "arr_type": arr_type,
                            "url": url,
                            "api_key": api_key,
                            "label": str(item.get("label") or instance_key).strip() or instance_key,
                            "priority": priority,
                        }
                    )
        except Exception as exc:
            logger.warning(f"Failed to parse ARR_INSTANCES_JSON: {exc}", extra={"emoji_type": "error"})

    if parsed_instances:
        deduped: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in parsed_instances:
            instance_id = str(item.get("instance_id") or "").strip().lower()
            if not instance_id or instance_id in seen_ids:
                continue
            deduped.append(item)
            seen_ids.add(instance_id)
        if deduped:
            # Rank by explicit priority when set; otherwise keep first-seen order within type.
            by_type: dict[str, list[dict[str, Any]]] = {"radarr": [], "sonarr": []}
            for item in deduped:
                arr_type = str(item.get("arr_type") or "").strip().lower()
                if arr_type in by_type:
                    by_type[arr_type].append(item)
            normalized: list[dict[str, Any]] = []
            for arr_type in ("radarr", "sonarr"):
                rows = list(by_type[arr_type])
                if any(int(r.get("priority", -1)) >= 0 for r in rows):
                    rows.sort(
                        key=lambda row: (
                            int(row.get("priority", 10**9)) if int(row.get("priority", -1)) >= 0 else 10**9,
                        )
                    )
                for rank, item in enumerate(rows):
                    row = dict(item)
                    row["priority"] = rank
                    row["slot"] = rank + 1
                    normalized.append(row)
            return sorted(
                normalized,
                key=lambda item: (
                    str(item.get("arr_type") or "").strip().lower(),
                    int(item.get("priority", 0)),
                ),
            )

    return []


def _parse_octal_mode(value: str, default: int) -> int:
    text = str(value or '').strip().lower()
    if not text:
        return default
    if text.startswith('0o'):
        text = text[2:]
    if text.startswith('0') and len(text) > 1:
        text = text[1:]
    try:
        return int(text, 8)
    except Exception:
        return default


def env_or_file(name: str, default: str = "") -> str:
    """Resolve ``NAME`` from the environment, or from the file at ``NAME_FILE``.

    Non-empty ``NAME`` wins. Otherwise, if ``NAME_FILE`` is set, read that path
    (trailing newlines stripped). Used for Docker/GitOps secrets (e.g. ``DB_PASS_FILE``).
    """
    raw = os.getenv(name)
    if raw is not None:
        literal = str(raw).split("#")[0].strip()
        if literal:
            return literal
    file_raw = os.getenv(f"{name}_FILE", "")
    file_path = str(file_raw or "").split("#")[0].strip()
    if not file_path:
        return default
    path = Path(file_path)
    try:
        return path.read_text(encoding="utf-8").rstrip("\r\n")
    except OSError as exc:
        raise ValueError(f"{name}_FILE could not be read ({path}): {exc}") from exc


# Get the project root directory (where main.py is)
ROOT_DIR = Path(__file__).parent.parent

# Use project root for .env path
dotenv_path = ROOT_DIR / ".env"

if dotenv_path.exists():
    load_dotenv(dotenv_path)
    logger.info(f"Loaded .env from {dotenv_path}")
else:
    logger.info(f"No .env file at {dotenv_path}, using process environment")

class Settings(BaseSettings):
    APPDATA_PATH: str = os.getenv("APPDATA_PATH", "/config").split('#')[0].strip()
    LOG_DIR: str = os.getenv("LOG_DIR", "").split('#')[0].strip()
    LOG_FILE: str = os.getenv("LOG_FILE", "").split('#')[0].strip()
    LOG_MAX_RUN_FILES: int = int(os.getenv("LOG_MAX_RUN_FILES", "10").split('#')[0].strip())
    # Stall / liveness ticks (VERBOSE). Interval only; does not promote them to INFO.
    STALL_HEARTBEAT_INTERVAL_SEC: float = float(os.getenv("STALL_HEARTBEAT_INTERVAL_SEC", "10").split('#')[0].strip())
    WORKER_COUNT: int = 4

    # Plex
    PLEX_URL: Optional[str] = None
    PLEX_TOKEN: Optional[str] = None
    PLEX_MOVIE_SECTION_ID: Optional[int] = None
    PLEX_TV_SECTION_ID: Optional[int] = None
    # Optional plex.tv account token for watchlist APIs (falls back to PLEX_TOKEN).
    PLEX_WATCHLIST_TOKEN: Optional[str] = None
    PLEX_OAUTH_CLIENT_ID: Optional[str] = None
    # oauth | manual | empty (legacy unknown)
    PLEX_AUTH_METHOD: str = ""
    PLEX_ACCOUNT_USERNAME: str = ""
    PLEX_SERVER_NAME: str = ""
    PLEX_SERVER_MACHINE_ID: str = ""
    ENABLE_PLEX_WATCHLIST_SYNC: bool = False
    # Legacy cron schedule (retired; RSS loop + reconcile hours). Kept for migration ignore.
    WATCHLIST_SYNC_SCHEDULE: Optional[dict] = None
    WATCHLIST_ON_NEW: str = "manual"
    WATCHLIST_TV_REQUEST_SCOPE: str = ""
    # Owner + friends via GraphQL (default). Home user-switch is opt-in.
    WATCHLIST_SYNC_FRIENDS: bool = True
    # Friends who are not on this server (friend_only) still sync via GraphQL by default.
    WATCHLIST_SYNC_FRIEND_ONLY: bool = True
    WATCHLIST_SYNC_HOME_USERS: bool = False
    # Reuse Home /switch auth tokens until Plex rejects them (opt-in).
    WATCHLIST_CACHE_HOME_SWITCH_TOKENS: bool = False
    WATCHLIST_USE_RSS_HINT: bool = True
    WATCHLIST_FULL_RECONCILE_HOURS: float = 2.0
    # Auto-created RSS URLs / etags (Plex Pass); not user-facing.
    WATCHLIST_RSS_SELF_URL: str = ""
    WATCHLIST_RSS_FRIENDS_URL: str = ""
    WATCHLIST_RSS_SELF_ETAG: str = ""
    WATCHLIST_RSS_FRIENDS_ETAG: str = ""
    WATCHLIST_RSS_SELF_HASH: str = ""
    WATCHLIST_RSS_FRIENDS_HASH: str = ""
    # JSON lists of recent RSS item guids for author-targeted sync.
    WATCHLIST_RSS_SELF_GUIDS: str = ""
    WATCHLIST_RSS_FRIENDS_GUIDS: str = ""
    WATCHLIST_LAST_FULL_FETCH_AT: Optional[str] = None
    # JSON list of {instance_key, quality_profile_id, root_folder_path} for fan-out adds.
    WATCHLIST_RADARR_TARGETS_JSON: str = "[]"
    WATCHLIST_SONARR_TARGETS_JSON: str = "[]"
    # Legacy single-target keys (migrated into *_TARGETS_JSON; kept for read/migrate).
    WATCHLIST_RADARR_INSTANCE_KEY: str = ""
    WATCHLIST_RADARR_QUALITY_PROFILE_ID: int = 0
    WATCHLIST_RADARR_ROOT_FOLDER: str = ""
    WATCHLIST_SONARR_INSTANCE_KEY: str = ""
    WATCHLIST_SONARR_QUALITY_PROFILE_ID: int = 0
    WATCHLIST_SONARR_ROOT_FOLDER: str = ""
    WATCHLIST_ARR_TAGS: str = "placeholdarr-watchlist"
    WATCHLIST_LAST_POLL_AT: Optional[str] = None
    WATCHLIST_LAST_ERROR: Optional[str] = None

    # Catalog sourcing (TMDB feeds → memberships / catalog_sourced stubs)
    ENABLE_CATALOG_SOURCING: bool = False
    CATALOG_SOURCED_DEST_FOLDER: str = ""
    CATALOG_SOURCED_PLEX_SECTION_ID: int = 0
    CATALOG_GLOBAL_STUB_CAP: int = 500
    CATALOG_PRUNE_HYSTERESIS_DAYS: int = 7
    CATALOG_SOURCING_TAG: str = "placeholdarr-sourced"
    # JSON list of {instance_key, quality_profile_id, root_folder_path}; first entry is default play/add target.
    CATALOG_RADARR_ADD_TARGET_JSON: str = "[]"
    CATALOG_SONARR_ADD_TARGET_JSON: str = "[]"
    
    # Jellyfin
    JELLYFIN_URL: Optional[str] = None
    JELLYFIN_TOKEN: Optional[str] = None

    # Emby
    EMBY_URL: Optional[str] = None
    EMBY_TOKEN: Optional[str] = None
    EMBY_FORCE_LIBRARY_REFRESH_ON_ITEM_MISS: bool = os.getenv("EMBY_FORCE_LIBRARY_REFRESH_ON_ITEM_MISS", "true").split('#')[0].strip().lower() == "true"
    EMBY_TARGETED_REFRESH_WAIT_SECONDS: float = float(os.getenv("EMBY_TARGETED_REFRESH_WAIT_SECONDS", "5").split('#')[0].strip())

    JELLYFIN_FORCE_LIBRARY_REFRESH_ON_ITEM_MISS: bool = os.getenv("JELLYFIN_FORCE_LIBRARY_REFRESH_ON_ITEM_MISS", "true").split('#')[0].strip().lower() == "true"
    JELLYFIN_TARGETED_REFRESH_WAIT_SECONDS: float = float(os.getenv("JELLYFIN_TARGETED_REFRESH_WAIT_SECONDS", "5").split('#')[0].strip())

    # ARR instance configuration: fully dynamic from user-configured ARR server names in onboarding.
    ARR_INSTANCES_JSON: str = ""
    ARR_MAX_INSTANCES_PER_TYPE: int = int(os.getenv("ARR_MAX_INSTANCES_PER_TYPE", "4").split('#')[0].strip())
    # Playback webhook source instance keys (retain defaults for backward compat)
    TAUTULLI_INSTANCE_KEY: str = os.getenv("TAUTULLI_INSTANCE_KEY", "tautulli").split('#')[0].strip().lower()
    JELLYFIN_INSTANCE_KEY: str = os.getenv("JELLYFIN_INSTANCE_KEY", "jellyfin").split('#')[0].strip().lower()
    EMBY_INSTANCE_KEY: str = os.getenv("EMBY_INSTANCE_KEY", "emby").split('#')[0].strip().lower()
    TRACEARR_INSTANCE_KEY: str = os.getenv("TRACEARR_INSTANCE_KEY", "tracearr").split('#')[0].strip().lower()
    # Per-player playback notifier: native/Tautulli vs shared Tracearr webhook
    PLEX_PLAYBACK_NOTIFIER: str = "tautulli"
    JELLYFIN_PLAYBACK_NOTIFIER: str = "native"
    EMBY_PLAYBACK_NOTIFIER: str = "native"
    # Optional override for the URL displayed in webhook setup instructions.
    # Set when Placeholdarr is reachable from ARR/Tautulli/etc. at a different
    # address than the dashboard origin — e.g. an internal Docker/Kubernetes
    # service name when the dashboard is reached via a public reverse proxy.
    WEBHOOK_BASE_URL: str = os.getenv("WEBHOOK_BASE_URL", "").split('#')[0].strip().rstrip("/")

    # ARR startup check mode:
    # - off: skip ARR preflight checks
    # - config: verify configured URL/API-key pairs only
    # - live: make live ARR API calls to verify reachability/auth
    STARTUP_ARR_CHECK_MODE: Literal["off", "config", "live"] = "live"
    # Legacy hour intervals (migrated into *_SCHEDULE on boot; kept for read fallback).
    FULL_SYNC_INTERVAL_HOURS: int = 168
    # Lite sync: ARR catalog diff + scoped determine/materialize (calendar is a separate schedule).
    LITE_SYNC_INTERVAL_HOURS: int = 12
    # JSON schedules: Interval | Daily | Weekly | Monthly | Cron (see services.task_schedule).
    FULL_SYNC_SCHEDULE: Optional[dict] = None
    LITE_SYNC_SCHEDULE: Optional[dict] = None
    COLLECTIONS_SYNC_SCHEDULE: Optional[dict] = None
    CALENDAR_SYNC_SCHEDULE: Optional[dict] = None
    # Dashboard clock display for schedules / next-run (values still stored as HH:MM).
    UI_CLOCK_FORMAT: str = "12h"
    # Arr tag labels (JSON string arrays) that drive Never / Pinned placeholder policy on sync.
    PLACEHOLDER_POLICY_NEVER_TAGS: str = '["placeholdarr-never"]'
    PLACEHOLDER_POLICY_PINNED_TAGS: str = '["placeholdarr-pinned"]'

    # Collections (rule-based Plex collection builder)
    TMDB_API_KEY: Optional[str] = None
    # Trakt API Client ID (public list access only; no OAuth/account linking).
    TRAKT_CLIENT_ID: Optional[str] = None
    # Optional outbound Tautulli API for Collections "most played" sources.
    TAUTULLI_URL: Optional[str] = None
    TAUTULLI_API_KEY: Optional[str] = None
    # Legacy: how often to run enabled collection recipes. Prefer COLLECTIONS_SYNC_SCHEDULE.
    COLLECTIONS_SYNC_INTERVAL_HOURS: int = 24

    # Dashboard authentication (see services/auth.py). Env AUTH_MODE overrides DB when set.
    AUTH_MODE: str = os.getenv("AUTH_MODE", "builtin").split("#")[0].strip().lower() or "builtin"
    AUTH_TRUSTED_PROXIES: str = os.getenv("AUTH_TRUSTED_PROXIES", "").split("#")[0].strip()
    AUTH_COOKIE_SECURE: bool = os.getenv("AUTH_COOKIE_SECURE", "false").split("#")[0].strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }

    # Library Paths
    LIBRARY_ROOT: str = ""
    MOVIE_LIBRARY_FOLDER: str = ""
    TV_LIBRARY_FOLDER: str = ""
    # Default Placeholdarr destinations (derived from LIBRARY_ROOT when unset).
    # Legacy MOVIE/TV_LIBRARY_4K_FOLDER aliases were removed; use Library destinations for extra trees.
    # Optional JSON array: Arr instance + root folder → Placeholdarr dest + Plex section.
    # Empty = all titles use LIBRARY_ROOT-derived movies/tv and primary Plex section IDs.
    LIBRARY_DESTINATION_MAP_JSON: str = ""
    # Media-server path → Placeholdarr path (Windows Plex / remote mounts). JSON array of
    # { "remote": "K:/Seeding/.../media", "local": "/media" }.
    MEDIA_SERVER_PATH_MAPPINGS_JSON: str = ""

    # Queue monitor /queue poll cadence (seconds between Radarr/Sonarr queue API polls).
    #
    # Two settings exist for backward compatibility only:
    # - CHECK_INTERVAL: original single knob (still the default when the override is 0).
    # - QUEUE_MONITOR_POLL_INTERVAL_SECONDS: when >0, used *instead of* CHECK_INTERVAL for the queue monitor
    #   only, so installs could tune queue polling without repurposing CHECK_INTERVAL's name for other code.
    #
    # In the current codebase only `services/source_of_truth/queue_monitor_producer.py` reads these; there is
    # no separate "general app" consumer of CHECK_INTERVAL. Prefer setting QUEUE_MONITOR_POLL_INTERVAL_SECONDS
    # in the environment when you want an explicit queue poll interval; leave it 0 to use CHECK_INTERVAL.
    # Both are configured via environment / defaults (not the DB settings UI).
    CHECK_INTERVAL: int = int(os.getenv("CHECK_INTERVAL", "10").split("#")[0].strip() or "10")
    QUEUE_MONITOR_POLL_INTERVAL_SECONDS: int = int(
        os.getenv("QUEUE_MONITOR_POLL_INTERVAL_SECONDS", "0").split('#')[0].strip() or "0"
    )
    # When >0, POST RefreshMonitoredDownloads to Radarr/Sonarr on this interval while queue-like placeholders exist.
    # Decoupled from poll interval so you can stagger (e.g. poll every 5s, nudge ARR every 6s). 0 = disabled.
    QUEUE_MONITOR_REFRESH_MONITORED_DOWNLOADS_INTERVAL_SECONDS: int = int(
        os.getenv("QUEUE_MONITOR_REFRESH_MONITORED_DOWNLOADS_INTERVAL_SECONDS", "6").split("#")[0].strip()
    )
    # Delay before the first ARR refresh after producer start (seconds). Spreads work away from the first poll tick.
    QUEUE_MONITOR_REFRESH_STAGGER_SECONDS: int = int(
        os.getenv("QUEUE_MONITOR_REFRESH_STAGGER_SECONDS", "3").split('#')[0].strip()
    )

    # Dummy file management
    DUMMY_FILE_PATH: str = ""
    COMING_SOON_DUMMY_FILE_PATH: str = ""  # Optional
    PLACEHOLDER_STRATEGY: Literal["hardlink", "copy"] = "hardlink"
    PLACEHOLDER_CREATE_NFO: bool = True  # Always on; retained for env/back-compat only (see validator).
    PLACEHOLDER_STATUS_UPDATES: str = "ALL"
    PLACEHOLDER_STATUS_PROJECTION_MODE: Literal["summary", "title", "both"] = "both"
    PLACEHOLDER_FILE_MODE: str = os.getenv("PLACEHOLDER_FILE_MODE", "666").split('#')[0].strip()
    PLACEHOLDER_DIR_MODE: str = os.getenv("PLACEHOLDER_DIR_MODE", "777").split('#')[0].strip()
    ENABLE_PRIMER: bool = False

    # Play mode settings (search width on playback; orthogonal to density)
    TV_PLAY_MODE: Literal["episode", "season", "series"] = "episode"
    EPISODES_LOOKAHEAD: int = 3
    # How many TV placeholder files to write on disk (episode = one per missing episode).
    TV_PLACEHOLDER_DENSITY: Literal["episode", "season", "series"] = "episode"
    # When a series/season stub is removed (only applies when density is season or series).
    TV_DENSITY_RETIRE_WHEN: Literal[
        "when_no_episode_needs_placeholder",
        "when_any_episode_has_file",
    ] = "when_no_episode_needs_placeholder"
    
    # Playback filters: JSON string lists of normalized library dest_folder paths where each
    # behavior applies. Empty = off for all dests. Migrated from legacy booleans by
    # migrate_playback_filters_to_dest_lists (after migrate_playback_future_search_suppress_default).
    PLAYBACK_MONITOR_ONLY_DESTS: str = "[]"
    PLAYBACK_SEARCH_ALREADY_MONITORED_DESTS: str = "[]"
    PLAYBACK_SEARCH_FUTURE_DESTS: str = "[]"
    ENABLE_PLAYBACK_FALLBACK_SEARCH: bool = True
    PLAYBACK_FALLBACK_TIMEOUT_MINUTES: int = 30
    # Play Actions lists (path-matched tried first; Always now; Fallback via timeout).
    MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES: str = "[]"
    MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES: str = "[]"
    MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES: str = "[]"  # legacy mirror of ALWAYS
    MOVIE_PLAY_REAL_ALSO_INSTANCES: str = "[]"
    TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES: str = "[]"
    TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES: str = "[]"
    TV_PLAY_PLACEHOLDER_ALSO_INSTANCES: str = "[]"  # legacy mirror of ALWAYS
    TV_PLAY_REAL_ALSO_INSTANCES: str = "[]"
    # Legacy mirror of TV_PLAY_REAL_ALSO_INSTANCES.
    TV_CROSS_INSTANCE_LOOKAHEAD: str = "[]"
    # When multiple Radarr or Sonarr instances share on-disk paths for the same TMDB/TVDB title:
    # - protect_siblings: keep placeholder files until no sibling instance still needs them (default)
    # - any_instance_has_file: delete on obsolete cleanup when this instance has a real file
    RADARR_SHARED_PLACEHOLDER_CLEANUP: Literal["protect_siblings", "any_instance_has_file"] = (
        os.getenv("RADARR_SHARED_PLACEHOLDER_CLEANUP", "protect_siblings").split("#")[0].strip()
        or "protect_siblings"
    )
    SONARR_SHARED_PLACEHOLDER_CLEANUP: Literal["protect_siblings", "any_instance_has_file"] = (
        os.getenv("SONARR_SHARED_PLACEHOLDER_CLEANUP", "protect_siblings").split("#")[0].strip()
        or "protect_siblings"
    )
    # Legacy exclusive overlay mode (migrated to layered toggles below; kept for env/DB migrate).
    PLACEHOLDER_POSTER_OVERLAY_MODE: Literal["off", "grayscale", "top_banner", "corner_logo"] = (
        os.getenv("PLACEHOLDER_POSTER_OVERLAY_MODE", "off").split("#")[0].strip().lower() or "off"
    )
    # Layered poster overlay (compose independently).
    PLACEHOLDER_POSTER_GRAYSCALE: bool = (
        os.getenv("PLACEHOLDER_POSTER_GRAYSCALE", "false").split("#")[0].strip().lower()
        in {"1", "true", "yes", "on"}
    )
    PLACEHOLDER_POSTER_BADGE: bool = (
        os.getenv("PLACEHOLDER_POSTER_BADGE", "false").split("#")[0].strip().lower()
        in {"1", "true", "yes", "on"}
    )
    PLACEHOLDER_POSTER_BADGE_POSITION: Literal[
        "bottom_right", "bottom_left", "top_right", "top_left"
    ] = (
        os.getenv("PLACEHOLDER_POSTER_BADGE_POSITION", "bottom_right").split("#")[0].strip().lower().replace("-", "_")
        or "bottom_right"
    )
    PLACEHOLDER_POSTER_PLACEHOLDER_BANNER: bool = (
        os.getenv("PLACEHOLDER_POSTER_PLACEHOLDER_BANNER", "false").split("#")[0].strip().lower()
        in {"1", "true", "yes", "on"}
    )
    # Text-banner bar placement (PLACEHOLDER / Coming Soon / New Ep.).
    PLACEHOLDER_POSTER_BANNER_POSITION: Literal["top", "bottom"] = (
        os.getenv("PLACEHOLDER_POSTER_BANNER_POSITION", "top").split("#")[0].strip().lower() or "top"
    )
    # Coming Soon dates on movies/episodes and New Ep. on series/season posters.
    PLACEHOLDER_POSTER_COMING_SOON_BANNER: bool = (
        os.getenv("PLACEHOLDER_POSTER_COMING_SOON_BANNER", "false").split("#")[0].strip().lower()
        in {"1", "true", "yes", "on"}
    )
    # Layout/overlay date + Coming Soon stamp language (not TMDB art language).
    # Setting-owned; English only at launch. UI + more locales come later.
    PLACEHOLDER_LAYOUT_LOCALE: str = (
        os.getenv("PLACEHOLDER_LAYOUT_LOCALE", "en").split("#")[0].strip().lower() or "en"
    )
    # Legacy New Ep. toggle (migrated into Coming Soon; kept for DB migrate only).
    PLACEHOLDER_POSTER_SERIES_NEW_EP_BANNER: bool = (
        os.getenv("PLACEHOLDER_POSTER_SERIES_NEW_EP_BANNER", "false").split("#")[0].strip().lower()
        in {"1", "true", "yes", "on"}
    )
    # Preferred TMDB poster language (ISO 639-1). Requires ENABLE_PREFERRED_POSTER_LANGUAGE.
    ENABLE_PREFERRED_POSTER_LANGUAGE: bool = (
        os.getenv("ENABLE_PREFERRED_POSTER_LANGUAGE", "false").split("#")[0].strip().lower()
        in {"1", "true", "yes", "on"}
    )
    PREFERRED_POSTER_LANGUAGE: str = (
        os.getenv("PREFERRED_POSTER_LANGUAGE", "en").split("#")[0].strip().lower() or "en"
    )
    PREFER_ORIGINAL_POSTER_LANGUAGE: bool = (
        os.getenv("PREFER_ORIGINAL_POSTER_LANGUAGE", "false").split("#")[0].strip().lower()
        in {"1", "true", "yes", "on"}
    )

    # Calendar-based status update settings
    # CALENDAR_LOOKAHEAD_DAYS: how many days into the future to create/show "Coming Soon" placeholders
    #   - Positive integer (e.g., 30): strict horizon for selected release type; items beyond are REQUEST
    #   - 0 (zero): disabled/off for future placeholder lookahead; future placeholders are reconciled out
    #   - -1 (negative): infinite lookahead; future items can remain Coming Soon
    # Default: 30 days
    CALENDAR_LOOKAHEAD_DAYS: int = 30
    # Legacy calendar interval hours (migrated into CALENDAR_SYNC_SCHEDULE; 0 meant "piggyback on lite").
    CALENDAR_SYNC_INTERVAL_HOURS: int = 0
    PREFERRED_MOVIE_DATE_TYPE: str = "inCinemas"
    # NFO <premiered> for movies (independent of PREFERRED_MOVIE_DATE_TYPE). Default theatrical.
    MOVIE_PREMIERE_DATE_OVERRIDE: str = "inCinemas"
    ENABLE_COMING_SOON_COUNTDOWN: bool = True
    # Deprecated: always treated as "coming_soon" (Coming Soon dummy when set, else standard dummy). Retained for env/back-compat only.
    CALENDAR_LOOKAHEAD_DUMMY_MODE: str = "coming_soon"

    # Include specials (season 0) when creating episode subflows
    INCLUDE_SPECIALS: bool = False
    # When True, skip creating placeholders for Radarr/Sonarr-monitored titles and remove
    # stale placeholders when monitoring is learned during sync (import flow unchanged).
    SKIP_PLACEHOLDERS_WHEN_MONITORED: bool = False
    # TV only: when skip-for-monitored is on, treat the whole show as skip if Sonarr series is monitored.
    SKIP_PLACEHOLDERS_WHEN_SERIES_MONITORED: bool = False

    # Postgres
    DB_HOST: str = os.getenv("DB_HOST", "localhost").split('#')[0].strip()
    DB_PORT: int = int(os.getenv("DB_PORT", "5432").split('#')[0].strip())
    DB_USER: str = os.getenv("DB_USER", "").split('#')[0].strip()
    # Prefer DB_PASS; else read password from the path in DB_PASS_FILE (Docker secrets).
    DB_PASS: str = env_or_file("DB_PASS", "")
    DB_NAME: str = os.getenv("DB_NAME", "").split('#')[0].strip()

    PLACEHOLDARR_HOST: str = os.getenv("PLACEHOLDARR_HOST", "0.0.0.0")

    ENABLE_PLEX: bool = False
    ENABLE_JELLYFIN: bool = False
    ENABLE_EMBY: bool = False
    # When true, Arr import/file-delete webhooks also path-refresh real Plex/JF/Emby
    # libraries (and empty Plex trash after deletes). Default on.
    REFRESH_REAL_LIBRARIES_ON_ARR_EVENTS: bool = (
        os.getenv("REFRESH_REAL_LIBRARIES_ON_ARR_EVENTS", "true").split("#")[0].strip().lower() == "true"
    )

    # Job queue / batching
    ENABLE_QUEUE_MONITOR: bool = os.getenv("ENABLE_QUEUE_MONITOR", "true").split('#')[0].strip().lower() == "true"
    QUEUE_MONITOR_RETRY_GRACE_SECONDS: int = int(os.getenv("QUEUE_MONITOR_RETRY_GRACE_SECONDS", "300").split('#')[0].strip())
    # Grace after Arr search command(s) finish before empty queue/history => NOT_FOUND.
    QUEUE_MONITOR_SEARCH_TIMEOUT_SECONDS: int = int(
        os.getenv("QUEUE_MONITOR_SEARCH_TIMEOUT_SECONDS", "5").split("#")[0].strip()
    )
    ENABLE_IMPORT_GRACE_ACCELERATED: bool = os.getenv("ENABLE_IMPORT_GRACE_ACCELERATED", "false").split('#')[0].strip().lower() == "true"
    IMPORT_GRACE_STEP_SECONDS: int = int(os.getenv("IMPORT_GRACE_STEP_SECONDS", "60").split('#')[0].strip())
    IMPORT_GRACE_ACCELERATED_STEP_SECONDS: int = int(os.getenv("IMPORT_GRACE_ACCELERATED_STEP_SECONDS", "5").split('#')[0].strip())
    STATUS_JOB_BATCH_SIZE: int = int(os.getenv("STATUS_JOB_BATCH_SIZE", "100").split('#')[0].strip())
    # Art refresh jobs bake overlays; keep batches smaller than status/NFO jobs so the
    # handler watchdog does not fail mid-batch on complex studio layouts.
    # LAYOUT_ART_BATCH_SIZE remains as a legacy env alias.
    ART_REFRESH_BATCH_SIZE: int = int(
        (
            os.getenv("ART_REFRESH_BATCH_SIZE")
            or os.getenv("LAYOUT_ART_BATCH_SIZE")
            or "25"
        ).split("#")[0].strip()
        or "25"
    )
    STATUS_JOB_DEBOUNCE_SECONDS: float = float(os.getenv("STATUS_JOB_DEBOUNCE_SECONDS", "0.5").split('#')[0].strip())
    # Entity materialization jobs (off webhook path): coalesce pending ids up to this size.
    MATERIALIZATION_JOB_BATCH_SIZE: int = int(
        os.getenv("MATERIALIZATION_JOB_BATCH_SIZE", "100").split("#")[0].strip() or "100"
    )
    # Commit every N movie+episode ids during large scoped/lite/full materialization.
    # Smaller chunks shorten DB/FS lock windows so import-grace and webhooks can finish sooner.
    MATERIALIZATION_COMMIT_CHUNK_SIZE: int = int(
        os.getenv("MATERIALIZATION_COMMIT_CHUNK_SIZE", "50").split("#")[0].strip() or "50"
    )
    # Fail-fast on materializer persist instead of waiting hours on row locks.
    MATERIALIZATION_COMMIT_LOCK_TIMEOUT_SECONDS: int = int(
        os.getenv("MATERIALIZATION_COMMIT_LOCK_TIMEOUT_SECONDS", "15").split("#")[0].strip() or "15"
    )
    # When true: allow whole-section scans as a safety net (projection miss, optional
    # end-of-full-sync). Default off (#181); path refreshes are the primary mechanism.
    MEDIA_REFRESH_SECTION_FALLBACK_ENABLED: bool = os.getenv("MEDIA_REFRESH_SECTION_FALLBACK_ENABLED", "false").split('#')[0].strip().lower() == "true"
    MATERIALIZATION_OVERLAP_ENABLED: bool = True
    MATERIALIZATION_OVERLAP_MOVIE_CHECKPOINT_COUNT: int = 200
    MATERIALIZATION_OVERLAP_EPISODE_CHECKPOINT_COUNT: int = 400
    MATERIALIZATION_OVERLAP_MAX_STALENESS_SECONDS: int = 120
    MATERIALIZATION_OVERLAP_MIN_CANDIDATES: int = 100
    MATERIALIZATION_OVERLAP_MAX_PENDING_SLICES_PER_SOURCE: int = 1
    MATERIALIZATION_OVERLAP_REFRESH_MIN_INTERVAL_SECONDS: int = 90
    MATERIALIZATION_OVERLAP_REFRESH_LEASE_SECONDS: int = 180
    ENABLE_STATUS_ORCHESTRATOR_CALENDAR: bool = os.getenv("ENABLE_STATUS_ORCHESTRATOR_CALENDAR", "true").split('#')[0].strip().lower() == "true"
    # Calendar phase batch size: how many placeholders to evaluate + commit per
    # chunk. The calendar phase iterates the entire on-disk placeholder set
    # (tens of thousands on large libraries). Without batching, a single
    # transaction stays open for the whole scan and can block unrelated worker
    # job-claim commits (e.g. webhook commits sitting behind a long-running
    # release-window scan). Smaller values keep transactions short and worker
    # claims responsive at the cost of more round-trips; larger values are
    # faster overall but hold locks longer per chunk.
    CALENDAR_PHASE_BATCH_SIZE: int = int(
        os.getenv("CALENDAR_PHASE_BATCH_SIZE", "500").split('#')[0].strip() or "500"
    )
    REFRESH_TRIGGER_SUPPRESSED: bool = False
    # Number of worker threads to start when the app starts (default 4)
    # Use WORKER_COUNT to tune parallelism; workers are always started by the app.

    # Job queue uses Postgres LISTEN/NOTIFY with periodic safety polling (see WORKER_SAFETY_POLL_SECONDS).
    USE_JOB_DRIVEN_REFRESH: bool = os.getenv("USE_JOB_DRIVEN_REFRESH", "true").split('#')[0].strip().lower() == "true"
    USE_JOB_DRIVEN_STARTUP_SYNC: bool = os.getenv("USE_JOB_DRIVEN_STARTUP_SYNC", "true").split('#')[0].strip().lower() == "true"
    # Safety wake when using NOTIFY-driven queue monitor (missed NOTIFY recovery).
    QUEUE_MONITOR_NOTIFY_SAFETY_POLL_SECONDS: int = int(
        os.getenv("QUEUE_MONITOR_NOTIFY_SAFETY_POLL_SECONDS", "300").split('#')[0].strip() or "300"
    )

    # Worker NOTIFY-driven loop tuning. Safety poll is the maximum interval an
    # executor sleeps between drain attempts when no NOTIFY arrives; it acts
    # as a backstop against missed wakes. Phase 3 of the holistic NOTIFY
    # audit tightens these defaults: with Phase 1 short handlers, a stuck
    # claim now self-heals in minutes rather than the previous half-hour.
    # WORKER_SAFETY_POLL_SECONDS: was 60s; tightened to 15s so a missed
    # NOTIFY costs at most ~15s of latency.
    WORKER_SAFETY_POLL_SECONDS: int = int(
        os.getenv("WORKER_SAFETY_POLL_SECONDS", "15").split('#')[0].strip() or "15"
    )
    # WORKER_STALE_CLAIMED_RESET_SECONDS: was 1800s; tightened to 900s
    # because Phase 1 handlers are bounded by JOB_HANDLER_TIMEOUT_SECONDS
    # (default 600s) plus a small headroom. Operators with intentionally
    # long-running batch jobs should override via env.
    WORKER_STALE_CLAIMED_RESET_SECONDS: int = int(
        os.getenv("WORKER_STALE_CLAIMED_RESET_SECONDS", "900").split('#')[0].strip() or "900"
    )
    WORKER_STALE_CLAIMED_REAP_INTERVAL_SECONDS: int = int(
        os.getenv("WORKER_STALE_CLAIMED_REAP_INTERVAL_SECONDS", "300").split('#')[0].strip() or "300"
    )
    # Per-job watchdog (FM-6): logs an ERROR if a handler runs longer than this.
    # The thread is not killed; this is an observability hook so operators see
    # hung handlers before the reaper requeues them.
    JOB_HANDLER_TIMEOUT_SECONDS: int = int(
        os.getenv("JOB_HANDLER_TIMEOUT_SECONDS", "600").split('#')[0].strip() or "600"
    )
    # Postgres ``lock_timeout`` applied to the worker's per-transaction job
    # claim (SELECT FOR UPDATE + UPDATE + COMMIT). If the claim cannot acquire
    # the locks it needs within this many seconds, the transaction errors with
    # SQLSTATE 55P03 and the worker rolls back and retries on the next wake
    # instead of stalling for hours behind a long-running transaction (e.g.
    # calendar phase or sync). Set to 0 to disable the safety net (not
    # recommended). Default: 30s — generous enough to absorb normal contention
    # bursts but short enough that workers self-heal quickly.
    WORKER_CLAIM_LOCK_TIMEOUT_SECONDS: int = int(
        os.getenv("WORKER_CLAIM_LOCK_TIMEOUT_SECONDS", "30").split('#')[0].strip() or "30"
    )
    # Maximum number of jobs a single executor's drain pass processes
    # before yielding back to the wait/clear loop. Caps how long one
    # worker monopolizes the pool when a large burst arrives; other
    # workers and a re-set ``_drain_event`` pick up the rest.
    WORKER_MAX_JOBS_PER_DRAIN: int = int(
        os.getenv("WORKER_MAX_JOBS_PER_DRAIN", "50").split('#')[0].strip() or "50"
    )
    # Master switch for NOTIFY-driven worker wakes. When false, the
    # executor falls back to a tight polling loop using
    # ``WORKER_FALLBACK_POLL_SECONDS`` and skips the LISTEN bridge. Useful
    # as a one-line rollback when NOTIFY misbehaves in production.
    WORKER_NOTIFY_ENABLED: bool = (
        os.getenv("WORKER_NOTIFY_ENABLED", "true").split('#')[0].strip().lower() == "true"
    )
    # Polling interval used when ``WORKER_NOTIFY_ENABLED=false``. Tighter
    # than ``WORKER_SAFETY_POLL_SECONDS`` because polling is the only
    # wake mechanism in fallback mode.
    WORKER_FALLBACK_POLL_SECONDS: int = int(
        os.getenv("WORKER_FALLBACK_POLL_SECONDS", "5").split('#')[0].strip() or "5"
    )
    # Persist ARR/Tautulli webhooks serially (or with a small bound) so a
    # MovieAdded flood from import lists cannot open one DB session per POST.
    WEBHOOK_INGEST_CONCURRENCY: int = int(
        os.getenv("WEBHOOK_INGEST_CONCURRENCY", "1").split('#')[0].strip() or "1"
    )

    # ----------------------------------------------------------------
    # Database connection pool tuning. Phase 2 of the holistic NOTIFY
    # audit makes pool sizing externally configurable rather than the
    # legacy hardcoded 10/20. Operators sizing for many workers should
    # confirm pool_size + max_overflow + (notifier LISTEN) + (other
    # processes) stays under Postgres ``max_connections`` (default 100).
    # ----------------------------------------------------------------
    DB_POOL_SIZE: int = int(
        os.getenv("DB_POOL_SIZE", "20").split('#')[0].strip() or "20"
    )
    DB_POOL_MAX_OVERFLOW: int = int(
        os.getenv("DB_POOL_MAX_OVERFLOW", "20").split('#')[0].strip() or "20"
    )
    # Dual pools: API (UI) vs worker. Defaults split DB_POOL_SIZE / overflow.
    # Leave unset to use half of DB_POOL_SIZE each (see services.postgres.db).
    DB_API_POOL_SIZE: int = int(
        os.getenv("DB_API_POOL_SIZE", "0").split('#')[0].strip() or "0"
    )
    DB_WORKER_POOL_SIZE: int = int(
        os.getenv("DB_WORKER_POOL_SIZE", "0").split('#')[0].strip() or "0"
    )
    DB_API_POOL_MAX_OVERFLOW: int = int(
        os.getenv("DB_API_POOL_MAX_OVERFLOW", "0").split('#')[0].strip() or "0"
    )
    DB_WORKER_POOL_MAX_OVERFLOW: int = int(
        os.getenv("DB_WORKER_POOL_MAX_OVERFLOW", "0").split('#')[0].strip() or "0"
    )
    DB_POOL_TIMEOUT_SECONDS: int = int(
        os.getenv("DB_POOL_TIMEOUT_SECONDS", "10").split('#')[0].strip() or "10"
    )
    DB_POOL_RECYCLE_SECONDS: int = int(
        os.getenv("DB_POOL_RECYCLE_SECONDS", "1800").split('#')[0].strip() or "1800"
    )
    # Checkout/checkin telemetry: logs long-held pool connections and near-exhaustion snapshots.
    DB_POOL_TELEMETRY_ENABLED: bool = (
        os.getenv("DB_POOL_TELEMETRY_ENABLED", "true").split('#')[0].strip().lower() in ("1", "true", "yes")
    )
    DB_POOL_SLOW_CHECKIN_LOG_SECONDS: float = float(
        os.getenv("DB_POOL_SLOW_CHECKIN_LOG_SECONDS", "15").split('#')[0].strip() or "15"
    )
    DB_POOL_NEAR_FULL_LOG_COOLDOWN_SECONDS: float = float(
        os.getenv("DB_POOL_NEAR_FULL_LOG_COOLDOWN_SECONDS", "30").split('#')[0].strip() or "30"
    )
    DB_POOL_NEAR_FULL_FREE_SLOTS: int = int(
        os.getenv("DB_POOL_NEAR_FULL_FREE_SLOTS", "3").split('#')[0].strip() or "3"
    )
    # Max seconds to wait for init_db's Postgres advisory lock when another process
    # is running migrations (blocking pg_advisory_lock + lock_timeout).
    RUNTIME_SCHEMA_LOCK_WAIT_SECONDS: int = int(
        os.getenv("RUNTIME_SCHEMA_LOCK_WAIT_SECONDS", "120").split('#')[0].strip() or "120"
    )

    # Add a method to clean string values
    @validator('*', pre=True)
    def clean_string_values(cls, v):
        """Clean string values by removing comments and extra whitespace"""
        if isinstance(v, str):
            # Split on # but only if it's not part of a URL
            if '#' in v and not ('http://' in v or 'https://' in v):
                v = v.split('#')[0].strip()
            else:
                v = v.strip()
        return v
    
    @validator('DUMMY_FILE_PATH')
    def validate_dummy_file_path(cls, v):
        if not v:
            return v
        path = Path(v)
        if not path.exists():
            raise ValueError(f"Path does not exist: {v}")
        if not path.is_file():
            raise ValueError(f"DUMMY_FILE_PATH must be a file: {v}")
        if path.stat().st_size == 0:
            raise ValueError(f"Dummy file exists but is empty: {v}")
        return str(path.absolute())

    @validator("CALENDAR_LOOKAHEAD_DUMMY_MODE")
    def validate_calendar_lookahead_dummy_mode(cls, v):
        # UI no longer exposes this; Coming Soon placeholders always prefer the Coming Soon dummy path when configured.
        return "coming_soon"

    @validator("PLACEHOLDER_CREATE_NFO")
    def placeholder_create_nfo_always_on(cls, v):
        # Required for status projection and library building; not user-configurable.
        return True

    @validator("PLACEHOLDER_STATUS_PROJECTION_MODE", pre=True)
    def normalize_placeholder_status_projection_mode(cls, v):
        # "off" was removed from the UI; use Placeholder status updates = Off instead. Legacy values map to both.
        raw = str(v or "both").strip().lower()
        if raw == "off" or raw not in {"summary", "title", "both"}:
            return "both"
        return raw

    @validator("PLACEHOLDER_POSTER_BANNER_POSITION", pre=True)
    def normalize_placeholder_poster_banner_position(cls, v):
        raw = str(v or "top").strip().lower()
        return "bottom" if raw == "bottom" else "top"

    @validator("PLACEHOLDER_POSTER_BADGE_POSITION", pre=True)
    def normalize_placeholder_poster_badge_position(cls, v):
        raw = str(v or "bottom_right").strip().lower().replace("-", "_")
        if raw in {"bottom_right", "bottom_left", "top_right", "top_left"}:
            return raw
        return "bottom_right"

    @validator('COMING_SOON_DUMMY_FILE_PATH')
    def validate_coming_soon_dummy_file_path(cls, v):
        if not v:
            return v
        path = Path(v)
        if not path.exists():
            raise ValueError(f"Path does not exist: {v}")
        if not path.is_file():
            raise ValueError(f"COMING_SOON_DUMMY_FILE_PATH must be a file: {v}")
        return str(path.absolute())
    
    @validator('PLEX_URL', 'JELLYFIN_URL', 'EMBY_URL', pre=True)
    def validate_url(cls, v):
        if v is None or v == "":
            return v  # Allow missing/blank for optional URLs
        if not v.startswith(('http://', 'https://')):
            raise ValueError(f"Invalid URL: {v}")
        return v.rstrip('/')

    @root_validator(skip_on_failure=True)
    def check_media_providers(cls, values):
        enable_plex = values.get('ENABLE_PLEX', True)
        enable_jellyfin = values.get('ENABLE_JELLYFIN', True)
        enable_emby = values.get('ENABLE_EMBY', False)
        plex_keys = [values.get('PLEX_URL'), values.get('PLEX_TOKEN')]
        jellyfin_keys = [values.get('JELLYFIN_URL'), values.get('JELLYFIN_TOKEN')]
        emby_keys = [values.get('EMBY_URL'), values.get('EMBY_TOKEN')]
        plex_configured = all(plex_keys)
        jellyfin_configured = all(jellyfin_keys)
        emby_configured = all(emby_keys)
        if enable_plex and not plex_configured:
            values['ENABLE_PLEX'] = False
        if enable_jellyfin and not jellyfin_configured:
            values['ENABLE_JELLYFIN'] = False
        if enable_emby and not emby_configured:
            values['ENABLE_EMBY'] = False
        return values

    @root_validator(skip_on_failure=True)
    def configure_library_paths(cls, values):
        library_root = str(values.get('LIBRARY_ROOT') or '').strip()
        # Default destinations: `<root>/movies` and `<root>/tv`.
        # Extra trees use LIBRARY_DESTINATION_MAP_JSON, not separate 4K folder settings.
        movie_folder = str(values.get('MOVIE_LIBRARY_FOLDER') or '').strip()
        tv_folder = str(values.get('TV_LIBRARY_FOLDER') or '').strip()
        if library_root:
            if not movie_folder:
                movie_folder = os.path.join(library_root, 'movies')
            if not tv_folder:
                tv_folder = os.path.join(library_root, 'tv')

        dir_mode = _parse_octal_mode(values.get('PLACEHOLDER_DIR_MODE', '777'), 0o777)
        folder_values = {
            'MOVIE_LIBRARY_FOLDER': movie_folder,
            'TV_LIBRARY_FOLDER': tv_folder,
        }

        for key, raw in folder_values.items():
            raw = str(raw or '').strip()
            if not raw:
                values[key] = ''
                continue

            path = Path(raw)
            if path.exists() and not path.is_dir():
                raise ValueError(f'{key} must be a directory path: {raw}')

            if not path.exists():
                path.mkdir(parents=True, exist_ok=True)
                logger.info(f'Created missing library folder for {key}: {path}')

            # Keep directory permissions aligned with placeholder folder policy.
            try:
                os.chmod(path, dir_mode)
            except Exception:
                pass

            values[key] = str(path.absolute())

        return values

    @property
    def plex_enabled(self) -> bool:
        return self.ENABLE_PLEX and bool(self.PLEX_URL and self.PLEX_TOKEN)

    @property
    def jellyfin_enabled(self) -> bool:
        return self.ENABLE_JELLYFIN and bool(self.JELLYFIN_URL and self.JELLYFIN_TOKEN)

    @property
    def emby_enabled(self) -> bool:
        return self.ENABLE_EMBY and bool(self.EMBY_URL and self.EMBY_TOKEN)

    @property
    def has_multi_arr_instance(self) -> bool:
        """True when more than one Arr instance is configured (any type)."""
        return len(self.configured_arr_instances) > 1

    @property
    def has_4k_support(self) -> bool:
        """Deprecated alias for multi-instance installs (legacy name)."""
        return self.has_multi_arr_instance

    @property
    def host(self) -> str:
        return self.PLACEHOLDARR_HOST

    @property
    def calendar_lookahead_days(self) -> int:
        """Coming Soon window in days. Preserves 0 (off) and -1 (unlimited); never coerce via ``or``."""
        try:
            raw = self.CALENDAR_LOOKAHEAD_DAYS
            if raw is None or (isinstance(raw, str) and not str(raw).strip()):
                return 30
            return int(raw)
        except (TypeError, ValueError):
            return 30

    @property
    def coming_soon_placeholders_enabled(self) -> bool:
        """True when the calendar lookahead window is active (Coming Soon placeholders). Set CALENDAR_LOOKAHEAD_DAYS to 0 to disable."""
        try:
            return int(self.calendar_lookahead_days) != 0
        except (TypeError, ValueError):
            return False

    @property
    def configured_arr_instances(self) -> list[dict[str, Any]]:
        return parse_configured_arr_instances_json(str(getattr(self, "ARR_INSTANCES_JSON", "") or "").strip())

    @property
    def radarr_instance_keys(self) -> tuple[str, ...]:
        """Extract all configured Radarr instance keys from ARR_INSTANCES_JSON."""
        return tuple(str(item.get('instance_key', '')).lower() for item in self.configured_arr_instances if str(item.get('arr_type', '')).lower() == 'radarr')

    @property
    def sonarr_instance_keys(self) -> tuple[str, ...]:
        """Extract all configured Sonarr instance keys from ARR_INSTANCES_JSON."""
        return tuple(str(item.get('instance_key', '')).lower() for item in self.configured_arr_instances if str(item.get('arr_type', '')).lower() == 'sonarr')

    @property
    def playback_source_instance_keys(self) -> tuple[str, ...]:
        return (
            self.TAUTULLI_INSTANCE_KEY,
            self.JELLYFIN_INSTANCE_KEY,
            self.EMBY_INSTANCE_KEY,
            self.TRACEARR_INSTANCE_KEY,
        )

    def _playback_notifier(self, key: str) -> str:
        return str(getattr(self, key, "") or "").strip().lower()

    def tautulli_playback_configured(self) -> bool:
        """True when Plex is enabled and Tautulli is the chosen playback notifier."""
        return bool(self.ENABLE_PLEX) and self._playback_notifier("PLEX_PLAYBACK_NOTIFIER") == "tautulli"

    def jellyfin_native_playback_configured(self) -> bool:
        """True when Jellyfin is enabled and native webhook (not Tracearr) is the notifier."""
        return bool(self.ENABLE_JELLYFIN) and self._playback_notifier("JELLYFIN_PLAYBACK_NOTIFIER") != "tracearr"

    def emby_native_playback_configured(self) -> bool:
        """True when Emby is enabled and native webhook (not Tracearr) is the notifier."""
        return bool(self.ENABLE_EMBY) and self._playback_notifier("EMBY_PLAYBACK_NOTIFIER") != "tracearr"

    def tracearr_playback_configured(self) -> bool:
        """True when any enabled media player uses Tracearr as its playback notifier."""
        if self.ENABLE_PLEX and self._playback_notifier("PLEX_PLAYBACK_NOTIFIER") == "tracearr":
            return True
        if self.ENABLE_JELLYFIN and self._playback_notifier("JELLYFIN_PLAYBACK_NOTIFIER") == "tracearr":
            return True
        if self.ENABLE_EMBY and self._playback_notifier("EMBY_PLAYBACK_NOTIFIER") == "tracearr":
            return True
        return False

    @property
    def allowed_webhook_instance_keys(self) -> tuple[str, ...]:
        ordered: list[str] = []
        for item in self.configured_arr_instances:
            key = str(item.get("instance_key") or "").strip().lower()
            if key:
                ordered.append(key)
            for a in item.get("instance_key_aliases") or []:
                av = str(a or "").strip().lower()
                if av:
                    ordered.append(av)
        ordered.extend(
            [
                self.TAUTULLI_INSTANCE_KEY,
                self.JELLYFIN_INSTANCE_KEY,
                self.EMBY_INSTANCE_KEY,
                self.TRACEARR_INSTANCE_KEY,
            ]
        )
        deduped: list[str] = []
        for value in ordered:
            key = str(value or '').strip().lower()
            if key and key not in deduped:
                deduped.append(key)
        return tuple(deduped)

    @property
    def instance_is_4k(self) -> dict[str, bool]:
        """Deprecated: True when the instance is not first in ranked order for its type."""
        mapping: dict[str, bool] = {}
        for arr_type in ("radarr", "sonarr"):
            instances = self.arr_instances_for_type(arr_type)
            for index, item in enumerate(instances):
                key = str(item.get("instance_key") or "").strip().lower()
                if key:
                    mapping[key] = index > 0
        return mapping

    @property
    def instance_roles(self) -> dict[str, str]:
        """Deprecated slot labels derived from list order (primary/secondary/additional)."""
        mapping: dict[str, str] = {}
        for arr_type in ("radarr", "sonarr"):
            instances = self.arr_instances_for_type(arr_type)
            for index, item in enumerate(instances):
                key = str(item.get("instance_key") or "").strip().lower()
                if not key:
                    continue
                if index == 0:
                    mapping[key] = "primary"
                elif index == 1:
                    mapping[key] = "secondary"
                else:
                    mapping[key] = "additional"
        return mapping

    @property
    def movie_instance_ranking(self) -> list[str]:
        """Get movie instance keys derived from configured ARR instances.

        This no longer reads legacy MOVIE_INSTANCE_RANKING environment values.
        """
        return [str(item.get("instance_key", "")).lower() for item in self.configured_arr_instances if str(item.get("arr_type", "")).lower() == "radarr"]

    @property
    def tv_instance_ranking(self) -> list[str]:
        """Get TV instance keys derived from configured ARR instances.

        This no longer reads legacy TV_INSTANCE_RANKING environment values.
        """
        return [str(item.get("instance_key", "")).lower() for item in self.configured_arr_instances if str(item.get("arr_type", "")).lower() == "sonarr"]

    def arr_instances_for_type(self, arr_type: str) -> list[dict[str, Any]]:
        normalized = str(arr_type or "").strip().lower()
        if normalized not in {"radarr", "sonarr"}:
            return []
        return [
            item
            for item in self.configured_arr_instances
            if str(item.get("arr_type", "")).strip().lower() == normalized
        ]

    def ranked_arr_instance(self, arr_type: str, index: int = 0) -> dict[str, Any] | None:
        """Return the Arr instance at ranked list index (0 = first / default)."""
        instances = self.arr_instances_for_type(arr_type)
        if index < 0 or index >= len(instances):
            return None
        return instances[index]

    def resolve_arr_instance(
        self,
        arr_type: str,
        *,
        instance_id: str | None = None,
        instance_key: str | None = None,
        role: str | None = None,
        is_4k: bool | None = None,
    ) -> dict[str, Any] | None:
        """Resolve a configured Arr instance by id or key.

        Prefer ``instance_id`` / ``instance_key``. Legacy ``role`` maps to ranked
        index (primary=0, secondary=1). Legacy ``is_4k`` is rejected when ambiguous
        (always prefer ``instance_key``).
        """
        instances = self.arr_instances_for_type(arr_type)
        if not instances:
            return None
        normalized_type = str(arr_type or "").strip().lower()

        # Catalog-sourced rows are not Arr servers. Never fall through to primary.
        from services.catalog_identity import is_reserved_instance_key

        if instance_id and is_reserved_instance_key(instance_id):
            return None
        if instance_key and is_reserved_instance_key(instance_key):
            return None

        if instance_id:
            target_id = str(instance_id).strip().lower()
            for item in instances:
                if str(item.get("instance_id") or "").strip().lower() == target_id:
                    return item
            # Legacy webhook ids from the dual-slot era.
            if target_id == f"{normalized_type}_primary":
                return instances[0]
            if target_id == f"{normalized_type}_secondary" and len(instances) > 1:
                return instances[1]

        if instance_key:
            target = str(instance_key).strip().lower()
            for item in instances:
                if str(item.get("instance_key") or "").strip().lower() == target:
                    return item
                aliases = item.get("instance_key_aliases") if isinstance(item.get("instance_key_aliases"), list) else []
                for a in aliases:
                    if str(a or "").strip().lower() == target:
                        return item
            # Legacy role-shaped keys still seen in older webhook docs.
            if target in {f"{normalized_type}_primary", "primary", "standard"}:
                return instances[0]
            if target in {f"{normalized_type}_secondary", "secondary", "4k"} and len(instances) > 1:
                return instances[1]

        if role:
            target_role = str(role).strip().lower()
            if target_role == "primary":
                return instances[0]
            if target_role == "secondary":
                return instances[1] if len(instances) > 1 else None
            if target_role == "additional":
                logger.warning(
                    f"Ambiguous Arr role=additional resolve for {arr_type}; require instance_key",
                    extra={"emoji_type": "warning"},
                )
                return None

        if is_4k is not None:
            logger.warning(
                f"Legacy Arr is_4k={bool(is_4k)} resolve for {arr_type} is disabled; require instance_key",
                extra={"emoji_type": "warning"},
            )
            return None

        return instances[0]

    def resolve_arr_endpoint(
        self,
        arr_type: str,
        *,
        instance_id: str | None = None,
        instance_key: str | None = None,
        role: str | None = None,
        is_4k: bool | None = None,
    ) -> tuple[str, str]:
        item = self.resolve_arr_instance(
            arr_type,
            instance_id=instance_id,
            instance_key=instance_key,
            role=role,
            is_4k=is_4k,
        )
        if not item:
            return "", ""
        return str(item.get("url") or "").strip(), str(item.get("api_key") or "").strip()

    class Config:
        env_file = str(dotenv_path)
        env_file_encoding = 'utf-8'
        extra = "ignore"  # Ignore extra values not defined in the model
        case_sensitive = True

settings = Settings()
