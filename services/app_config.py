from __future__ import annotations

import json
from collections import OrderedDict
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import threading
import uuid
from urllib.parse import urlparse
from typing import Any, Callable

from sqlalchemy import func

from core.config import settings
from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import AppConfig


SETUP_COMPLETED_KEY = "APP_SETUP_COMPLETED_AT"


def _defer_settings_post_save_work(name: str, fn: Callable[[], None]) -> None:
    """Run heavy Apply-now work off the settings save request so the UI can unblock."""

    def _run() -> None:
        from services.postgres.db import bind_worker_pool_role

        bind_worker_pool_role()
        try:
            fn()
        except Exception as exc:
            logger.error(
                f"Deferred settings work '{name}' failed: {exc}",
                exc_info=True,
                extra={"emoji_type": "error"},
            )

    threading.Thread(target=_run, name=f"settings-{name}"[:48], daemon=True).start()

# Choice fields that also accept a concrete Arr instance_key (from the instance name).
_INSTANCE_SEARCH_MODE_KEYS = frozenset(
    {
        "MOVIE_PLACEHOLDER_SEARCH_MODE",
        "TV_PLACEHOLDER_SEARCH_MODE",
        "MOVIE_PLAYBACK_INSTANCE_MODE",
        "TV_PLAYBACK_INSTANCE_MODE",
    }
)
_INSTANCE_SEARCH_MODE_RESERVED = frozenset({"match", "both", "primary", "secondary"})
_INSTANCE_KEY_MODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Settings that rewrite existing placeholder NFO text when changed.
NFO_BACKFILL_SETTING_KEYS = frozenset(
    {
        "PLACEHOLDER_STATUS_UPDATES",
        "PLACEHOLDER_STATUS_PROJECTION_MODE",
        "MOVIE_PREMIERE_DATE_OVERRIDE",
    }
)

# Settings that re-download / re-composite on-disk poster art (decoupled from NFO).
ART_BACKFILL_SETTING_KEYS = frozenset(
    {
        "PLACEHOLDER_POSTER_GRAYSCALE",
        "PLACEHOLDER_POSTER_BADGE",
        "PLACEHOLDER_POSTER_BADGE_POSITION",
        "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER",
        "PLACEHOLDER_POSTER_BANNER_POSITION",
        "PLACEHOLDER_POSTER_COMING_SOON_BANNER",
        "PLACEHOLDER_POSTER_LAYOUTS",
        "PLACEHOLDER_LAYOUT_LOCALE",
        "POSTER_PRIMARY_SOURCE",
        "ENABLE_PREFERRED_POSTER_LANGUAGE",
        "PREFERRED_POSTER_LANGUAGE",
        "PREFER_ORIGINAL_POSTER_LANGUAGE",
    }
)

# Art settings that can use a narrow placeholder refresh instead of the whole library.
# Coming Soon also drives New Ep. series/season banners → coming_soon_and_tv.
NARROW_ART_BACKFILL_SETTING_KEYS = frozenset(
    {
        "PLACEHOLDER_POSTER_COMING_SOON_BANNER",
    }
)

# Settings that relocate placeholder folders on disk (destination map / library root).
DESTINATION_REMATERIALIZE_SETTING_KEYS = frozenset(
    {
        "LIBRARY_ROOT",
        "LIBRARY_DESTINATION_MAP_JSON",
    }
)

# Settings that rematerialize TV stub density on disk (Apply now or next full sync).
TV_DENSITY_REMATERIALIZE_SETTING_KEYS = frozenset(
    {
        "TV_PLACEHOLDER_DENSITY",
        "TV_DENSITY_RETIRE_WHEN",
    }
)

# Settings that re-run determination/materialization for Coming Soon window membership
# (create/retire + Library Future). Countdown text alone is not in this set.
CALENDAR_LIFECYCLE_REMATERIALIZE_SETTING_KEYS = frozenset(
    {
        "CALENDAR_LOOKAHEAD_DAYS",
        "PREFERRED_MOVIE_DATE_TYPE",
    }
)

_POSTER_LANGUAGE_OPTIONS = [
    {"value": "en", "label": "English (en)"},
    {"value": "de", "label": "German (de)"},
    {"value": "fr", "label": "French (fr)"},
    {"value": "es", "label": "Spanish (es)"},
    {"value": "it", "label": "Italian (it)"},
    {"value": "pt", "label": "Portuguese (pt)"},
    {"value": "ja", "label": "Japanese (ja)"},
    {"value": "ko", "label": "Korean (ko)"},
    {"value": "zh", "label": "Chinese (zh)"},
    {"value": "ru", "label": "Russian (ru)"},
    {"value": "nl", "label": "Dutch (nl)"},
    {"value": "pl", "label": "Polish (pl)"},
    {"value": "sv", "label": "Swedish (sv)"},
    {"value": "da", "label": "Danish (da)"},
    {"value": "no", "label": "Norwegian (no)"},
    {"value": "fi", "label": "Finnish (fi)"},
    {"value": "tr", "label": "Turkish (tr)"},
    {"value": "ar", "label": "Arabic (ar)"},
    {"value": "hi", "label": "Hindi (hi)"},
]

# Keys removed from SETTINGS_SCHEMA but still accepted on save (no-op) for older clients / partial payloads.
REMOVED_SETTINGS_KEYS_IGNORED_ON_SAVE = frozenset(
    {
        "PLACEHOLDER_CREATE_NFO",
        "PLACEHOLDER_STATUS_PROJECT_TITLE",
        "PLACEHOLDER_STATUS_PROJECT_SUMMARY",
        "CHECK_INTERVAL",
        "QUEUE_MONITOR_POLL_INTERVAL_SECONDS",
        "QUEUE_MONITOR_REFRESH_MONITORED_DOWNLOADS_INTERVAL_SECONDS",
        "QUEUE_MONITOR_REFRESH_STAGGER_SECONDS",
        "LOG_LEVEL",
        "MULTI_INSTANCE_SHARED_PLACEHOLDER_CLEANUP",
        "MOVIE_LIBRARY_4K_FOLDER",
        "TV_LIBRARY_4K_FOLDER",
        "PLEX_MOVIE_4K_SECTION_ID",
        "PLEX_TV_4K_SECTION_ID",
        "FULL_SYNC_INTERVAL_HOURS",
        "LITE_SYNC_INTERVAL_HOURS",
        "COLLECTIONS_SYNC_INTERVAL_HOURS",
        "CALENDAR_SYNC_INTERVAL_HOURS",
        "STARTUP_SYNC_MODE",
        # Replaced by dedicated 10s RSS loop + reconcile hours.
        "WATCHLIST_SYNC_SCHEDULE",
    }
)


SETTINGS_SCHEMA: "OrderedDict[str, dict[str, Any]]" = OrderedDict(
    [
        (
            "AUTH_MODE",
            {
                "section": "Security",
                "label": "Authentication mode",
                "description": (
                    "builtin: Placeholdarr username/password (default). "
                    "forward_auth: trust Remote-User / X-Forwarded-User only from AUTH_TRUSTED_PROXIES. "
                    "disabled: no login checks (unsafe if the port is reachable)."
                ),
                "type": "choice",
                "options": [
                    {"value": "builtin", "label": "Builtin: Placeholdarr username/password (default)"},
                    {
                        "value": "forward_auth",
                        "label": "Forward auth: trust Remote-User / X-Forwarded-User from trusted proxies",
                    },
                    {"value": "disabled", "label": "Disabled: no login checks (unsafe if the port is reachable)"},
                ],
                "required": True,
                "restart_required": False,
            },
        ),
        (
            "AUTH_TRUSTED_PROXIES",
            {
                "section": "Security",
                "label": "Trusted proxy CIDRs",
                "description": (
                    "Comma-separated IPs or CIDRs allowed to assert forward-auth identity headers "
                    "(e.g. 10.0.0.0/8,172.16.0.0/12,192.168.0.0/16). Required for forward_auth."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "ENABLE_PLEX",
            {
                "section": "Media Integrations",
                "label": "Enable Plex",
                "description": "Enable Plex integration for metadata updates and playback/import workflows. If disabled, Plex URL/token/section IDs can stay blank.",
                "type": "bool",
                "restart_required": False,
            },
        ),
        (
            "PLEX_URL",
            {
                "section": "Media Integrations",
                "label": "Plex URL",
                "description": "Base Plex URL, for example http://plex.local:32400. Needed only when Plex is enabled.",
                "type": "url",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "PLEX_TOKEN",
            {
                "section": "Media Integrations",
                "label": "Plex Token",
                "description": "Plex authentication token used for API requests. Required only when Plex is enabled.",
                "type": "string",
                "required": False,
                "secret": True,
                "restart_required": False,
            },
        ),
        (
            "PLEX_AUTH_METHOD",
            {
                "section": "Media Integrations",
                "label": "Plex auth method",
                "description": "How Plex was connected: oauth (Sign in with Plex) or manual URL and token.",
                "type": "string",
                "required": False,
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "PLEX_ACCOUNT_USERNAME",
            {
                "section": "Media Integrations",
                "label": "Plex account username",
                "description": "Display name for the signed-in plex.tv account (OAuth).",
                "type": "string",
                "required": False,
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "PLEX_SERVER_NAME",
            {
                "section": "Media Integrations",
                "label": "Plex server name",
                "description": "Friendly name of the selected Plex Media Server (OAuth).",
                "type": "string",
                "required": False,
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "PLEX_SERVER_MACHINE_ID",
            {
                "section": "Media Integrations",
                "label": "Plex server machine id",
                "description": "clientIdentifier of the selected Plex Media Server (OAuth).",
                "type": "string",
                "required": False,
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "PLEX_PLAYBACK_NOTIFIER",
            {
                "section": "Media Integrations",
                "label": "Plex playback notifier",
                "description": "How Placeholdarr hears about Plex playback: Tautulli webhook or Tracearr JSON webhook.",
                "type": "choice",
                "options": [
                    {"value": "tautulli", "label": "Tautulli"},
                    {"value": "tracearr", "label": "Tracearr"},
                ],
                "required": True,
                "restart_required": False,
            },
        ),
        (
            "ENABLE_JELLYFIN",
            {
                "section": "Media Integrations",
                "label": "Enable Jellyfin",
                "description": "Enable Jellyfin integration for metadata refresh and playback-driven actions. If disabled, Jellyfin fields can stay blank.",
                "type": "bool",
                "restart_required": False,
            },
        ),
        (
            "JELLYFIN_URL",
            {
                "section": "Media Integrations",
                "label": "Jellyfin URL",
                "description": "Base Jellyfin URL, for example http://jellyfin.local:8096. Needed only when Jellyfin is enabled.",
                "type": "url",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "JELLYFIN_TOKEN",
            {
                "section": "Media Integrations",
                "label": "Jellyfin Token",
                "description": "Jellyfin API token used for authenticated requests. Required only when Jellyfin is enabled.",
                "type": "string",
                "required": False,
                "secret": True,
                "restart_required": False,
            },
        ),
        (
            "JELLYFIN_PLAYBACK_NOTIFIER",
            {
                "section": "Media Integrations",
                "label": "Jellyfin playback notifier",
                "description": "How Placeholdarr hears about Jellyfin playback: Jellyfin webhook plugin or Tracearr JSON webhook.",
                "type": "choice",
                "options": [
                    {"value": "native", "label": "Jellyfin webhook"},
                    {"value": "tracearr", "label": "Tracearr"},
                ],
                "required": True,
                "restart_required": False,
            },
        ),
        (
            "ENABLE_EMBY",
            {
                "section": "Media Integrations",
                "label": "Enable Emby",
                "description": "Enable Emby integration for metadata refresh and playback-driven actions. If disabled, Emby fields can stay blank.",
                "type": "bool",
                "restart_required": False,
            },
        ),
        (
            "EMBY_URL",
            {
                "section": "Media Integrations",
                "label": "Emby URL",
                "description": "Base Emby URL, for example http://emby.local:8096. Needed only when Emby is enabled.",
                "type": "url",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "EMBY_TOKEN",
            {
                "section": "Media Integrations",
                "label": "Emby Token",
                "description": "Emby API token used for authenticated requests. Required only when Emby is enabled.",
                "type": "string",
                "required": False,
                "secret": True,
                "restart_required": False,
            },
        ),
        (
            "EMBY_PLAYBACK_NOTIFIER",
            {
                "section": "Media Integrations",
                "label": "Emby playback notifier",
                "description": "How Placeholdarr hears about Emby playback: Emby webhook notifications or Tracearr JSON webhook.",
                "type": "choice",
                "options": [
                    {"value": "native", "label": "Emby webhook"},
                    {"value": "tracearr", "label": "Tracearr"},
                ],
                "required": True,
                "restart_required": False,
            },
        ),
        (
            "TMDB_API_KEY",
            {
                "section": "Optional APIs",
                "label": "TMDB API Key",
                "description": (
                    "TMDB API key (v3 auth) for TMDB poster language and Collections list sources "
                    "(trending, popular, upcoming, discover). Get a free key at themoviedb.org. "
                    "Optional; needed for language posters and TMDB-based collection sources."
                ),
                "type": "string",
                "required": False,
                "secret": True,
                "restart_required": False,
            },
        ),
        (
            "TRAKT_CLIENT_ID",
            {
                "section": "Optional APIs",
                "label": "Trakt Client ID",
                "description": (
                    "Trakt API Client ID for Collections (public lists and charts) and Trakt "
                    "scores on real-library overlay Rating chips when your layout asks for Trakt. "
                    "Creating a Trakt API application currently requires Trakt VIP "
                    "(trakt.tv/oauth/applications). Paste the Client ID here once you have one. "
                    "Optional."
                ),
                "type": "string",
                "required": False,
                "secret": True,
                "restart_required": False,
            },
        ),
        (
            "OMDB_API_KEY",
            {
                "section": "Optional APIs",
                "label": "OMDb API Key",
                "description": (
                    "OMDb API key for IMDb, Rotten Tomatoes, and Metacritic scores on real-library "
                    "overlay Rating chips when your layout asks for those sources. Get a free key at "
                    "omdbapi.com/apikey.aspx. Optional unless your real overlay profile uses those "
                    "rating sources for server-only titles."
                ),
                "type": "string",
                "required": False,
                "secret": True,
                "restart_required": False,
            },
        ),
        (
            "TAUTULLI_URL",
            {
                "section": "Optional APIs",
                "label": "Tautulli URL",
                "description": (
                    "Base URL for outbound Tautulli API calls used by Collections most-popular / most-watched "
                    "sources (e.g. http://tautulli:8181). Separate from playback webhooks. Optional."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "TAUTULLI_API_KEY",
            {
                "section": "Optional APIs",
                "label": "Tautulli API Key",
                "description": (
                    "Tautulli Settings → Web Interface → API key. Required together with Tautulli URL for "
                    "Collections Tautulli sources."
                ),
                "type": "string",
                "required": False,
                "secret": True,
                "restart_required": False,
            },
        ),
        (
            "ARR_INSTANCES_JSON",
            {
                "section": "ARR Integrations",
                "label": "ARR Instances JSON (Advanced)",
                "description": "Optional JSON array for named ARR instances. By default, Placeholdarr supports up to 4 Radarr and 4 Sonarr instances per deployment (override with ARR_MAX_INSTANCES_PER_TYPE). Changing an instance URL or API key triggers a full resync; label-only changes do not.",
                "type": "string",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "LIBRARY_ROOT",
            {
                "section": "Paths",
                "label": "Library Root",
                "description": (
                    "Creates the default Placeholdarr destinations, `movies` and `tv` under this root. "
                    "Unmapped Arr roots use those folders and the default Plex libraries below. "
                    "Use Library destinations only when an Arr root needs a different folder or Plex library. "
                    "Keep this path separate from Radarr/Sonarr library roots to avoid library-management conflicts."
                ),
                "type": "path",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "PLEX_MOVIE_SECTION_ID",
            {
                "section": "Paths",
                "label": "Default Plex Movies library",
                "description": (
                    "Plex section ID for the default Movies destination (Library Root / movies). Required when Plex is "
                    "enabled. Mapped destinations can pick a different library."
                ),
                "type": "int",
                "required": False,
                "min": 1,
                "restart_required": False,
            },
        ),
        (
            "PLEX_TV_SECTION_ID",
            {
                "section": "Paths",
                "label": "Default Plex TV library",
                "description": (
                    "Plex section ID for the default TV destination (Library Root / tv). Required when Plex is enabled. "
                    "Mapped destinations can pick a different library."
                ),
                "type": "int",
                "required": False,
                "min": 1,
                "restart_required": False,
            },
        ),
        (
            "JELLYFIN_MOVIE_LIBRARY_ID",
            {
                "section": "Paths",
                "label": "Default Jellyfin Movies library",
                "description": (
                    "Jellyfin virtual library ItemId for the default Movies destination (Library Root / movies). "
                    "Required when Jellyfin is enabled. Mapped destinations can pick a different library."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "JELLYFIN_TV_LIBRARY_ID",
            {
                "section": "Paths",
                "label": "Default Jellyfin TV library",
                "description": (
                    "Jellyfin virtual library ItemId for the default TV destination (Library Root / tv). "
                    "Required when Jellyfin is enabled. Mapped destinations can pick a different library."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "EMBY_MOVIE_LIBRARY_ID",
            {
                "section": "Paths",
                "label": "Default Emby Movies library",
                "description": (
                    "Emby virtual library ItemId for the default Movies destination (Library Root / movies). "
                    "Required when Emby is enabled. Mapped destinations can pick a different library."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "EMBY_TV_LIBRARY_ID",
            {
                "section": "Paths",
                "label": "Default Emby TV library",
                "description": (
                    "Emby virtual library ItemId for the default TV destination (Library Root / tv). "
                    "Required when Emby is enabled. Mapped destinations can pick a different library."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "LIBRARY_DESTINATION_MAP_JSON",
            {
                "section": "Paths",
                "label": "Library destinations",
                "description": (
                    "Optional map of Arr root folders to Placeholdarr destination folders and media-server libraries "
                    "(Plex section IDs; Jellyfin/Emby library ItemIds per row). Unmapped roots keep the default "
                    "destinations from Library Root (movies/tv) and the default libraries above. "
                    "Changing destinations rematerializes placeholders (Apply now or next full sync)."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "MEDIA_SERVER_PATH_MAPPINGS_JSON",
            {
                "section": "Paths",
                "label": "Media server path mappings",
                "description": (
                    "Optional remote→local path prefixes when your media player reports different paths than "
                    "Placeholdarr sees (for example Windows Plex K:\\...\\media vs Docker /media). "
                    "Like Radarr remote path mappings: longest matching remote prefix wins. "
                    "Needed so playback can recognize placeholders and start a search."
                ),
                "type": "string",
                "required": False,
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "REFRESH_REAL_LIBRARIES_ON_ARR_EVENTS",
            {
                "section": "Paths",
                "label": "Refresh real libraries on Arr import/delete",
                "description": (
                    "When Radarr or Sonarr reports a file import or file delete, path-refresh your "
                    "real Plex, Jellyfin, and Emby libraries. On file delete, Plex also empties trash "
                    "after the scan finishes. Enabled by default. "
                    "Placeholder libraries are always refreshed for these events, whether this is on or off."
                ),
                "type": "bool",
                "restart_required": False,
            },
        ),
        (
            "UI_CLOCK_FORMAT",
            {
                "section": "Library sync",
                "label": "Clock format",
                "description": "",
                "type": "choice",
                "restart_required": False,
                "default": "12h",
                "options": [
                    {"value": "12h", "label": "12-hour (3:00 AM)"},
                    {"value": "24h", "label": "24-hour (03:00)"},
                ],
            },
        ),
        (
            "FULL_SYNC_SCHEDULE",
            {
                "section": "Library sync",
                "label": "Full sync schedule",
                "description": "When to run a full ARR/database reconciliation.",
                "type": "task_schedule",
                "default_task": "full_sync",
                "restart_required": False,
            },
        ),
        (
            "LITE_SYNC_SCHEDULE",
            {
                "section": "Library sync",
                "label": "Lite sync schedule",
                "description": (
                    "When to run lite sync: ARR catalog diff and scoped placeholder updates for changed titles."
                ),
                "type": "task_schedule",
                "default_task": "lite_sync",
                "restart_required": False,
            },
        ),
        (
            "CALENDAR_SYNC_SCHEDULE",
            {
                "section": "Library sync",
                "label": "Calendar sync schedule",
                "description": (
                    "When to refresh release dates and Coming Soon / countdown placeholder status. "
                    "Full sync still includes calendar work."
                ),
                "type": "task_schedule",
                "default_task": "calendar_sync",
                "restart_required": False,
            },
        ),
        (
            "COLLECTIONS_SYNC_SCHEDULE",
            {
                "section": "Library sync",
                "label": "Collections sync schedule",
                "description": (
                    "Default schedule for collection recipes that follow the app setting. "
                    "Recipes with their own schedule still run on that cadence when this is disabled. "
                    "Follow-global recipes only run manually while this is off."
                ),
                "type": "task_schedule",
                "default_task": "collections_sync",
                "restart_required": False,
            },
        ),
        (
            "OVERLAYS_SYNC_SCHEDULE",
            {
                "section": "Library sync",
                "label": "Overlay sync schedule",
                "description": (
                    "When to run enabled overlays that have libraries attached. "
                    "Run now is always available from Posters → Overlays."
                ),
                "type": "task_schedule",
                "default_task": "overlays_sync",
                "restart_required": False,
            },
        ),
        (
            "OVERLAY_METADATA_RECHECK_DAYS",
            {
                "section": "Library sync",
                "label": "Overlay metadata recheck (days)",
                "description": (
                    "Controls how long a title's overlay stays valid before it expires and gets a full "
                    "metadata check on the next overlay sync (scheduled or manual) or Run now on a recipe. "
                    "This is not its own scheduled task. When something changed, a new overlay is baked; "
                    "when nothing changed, the clock advances without unnecessary work.\n\n"
                    "Full and lite Arr sync can flag a title sooner when Radarr or Sonarr updates ratings, "
                    "genres, posters, and similar overlay fields. Calendar sync updates placeholder Coming "
                    "Soon dates and countdowns on its own schedule; those art updates do not reset this "
                    "metadata timer. Overlay sync still runs full checks on the cadence you set here.\n\n"
                    "Especially helps libraries with titles not routed through Radarr or Sonarr; "
                    "Placeholdarr does not otherwise track metadata changes for those titles. "
                    "A lower value checks overlays more often and keeps them more current, but each "
                    "overlay sync does more work and hits TMDB or player APIs more."
                ),
                "type": "int",
                "min": 1,
                "max": 90,
                "restart_required": False,
            },
        ),
        (
            "INCLUDE_SPECIALS",
            {
                "section": "Library sync",
                "label": "Include specials (season 0)",
                "description": "Include specials when creating and reconciling episode placeholder flows.",
                "type": "bool",
                "restart_required": True,
            },
        ),
        (
            "SKIP_PLACEHOLDERS_WHEN_MONITORED",
            {
                "section": "Library sync",
                "label": "Skip placeholders for monitored titles",
                "description": (
                    "When enabled, do not create placeholder files for movies or episodes that are monitored in "
                    "Radarr or Sonarr (even ones that have no real file yet). Import still removes placeholders when "
                    "a real file arrives. Manual monitor toggles in Radarr/Sonarr may take until the next full sync "
                    "to apply."
                ),
                "type": "bool",
                "restart_required": False,
            },
        ),
        (
            "SKIP_PLACEHOLDERS_WHEN_SERIES_MONITORED",
            {
                "section": "Library sync",
                "label": "TV: skip when series is monitored (Sonarr)",
                "description": (
                    "When the series is monitored in Sonarr, do not create placeholders for any episode in that show, "
                    "even when individual seasons or episodes are unmonitored. Movies are unchanged."
                ),
                "type": "bool",
                "restart_required": False,
                "depends_on": "SKIP_PLACEHOLDERS_WHEN_MONITORED",
                "nested": True,
            },
        ),
        (
            "PLACEHOLDER_POLICY_NEVER_TAGS",
            {
                "section": "Library sync",
                "label": "Never create placeholders",
                "description": (
                    "Titles with any of these Arr tags will not get placeholders on sync. "
                    "Default: placeholdarr-never. Add your own existing Arr tags if you prefer."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": ["placeholdarr-never"],
            },
        ),
        (
            "PLACEHOLDER_POLICY_PINNED_TAGS",
            {
                "section": "Library sync",
                "label": "Always keep placeholders",
                "description": (
                    "Titles with any of these Arr tags always keep placeholders on sync. "
                    "Default: placeholdarr-pinned. If a Never-create tag also matches, Never wins."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": ["placeholdarr-pinned"],
            },
        ),
        (
            "CALENDAR_LOOKAHEAD_DAYS",
            {
                "section": "Calendar",
                "label": "Calendar lookahead days (Coming Soon window)",
                "description": (
                    "How far ahead Placeholdarr creates and keeps Coming Soon placeholders for releases that are not yet available in your library. "
                    "Set to 0 to disable Coming Soon for future releases (no future placeholders; past-due missing titles can still get normal placeholders). "
                    "Use a positive number for a day cap (e.g. 30). Use -1 for unlimited lookahead within your release-date rules. "
                    "Changing this re-evaluates existing titles (Apply now or next full sync)."
                ),
                "type": "int",
                "min": -1,
                "restart_required": False,
            },
        ),
        (
            "PREFERRED_MOVIE_DATE_TYPE",
            {
                "section": "Calendar",
                "label": "Movie release date type",
                "description": (
                    "Choose which Radarr release date type will be used to determine when placeholders are created. "
                    "Changing this re-evaluates existing movie titles against the Coming Soon window "
                    "(Apply now or next full sync)."
                ),
                "type": "choice",
                "restart_required": False,
                "options": [
                    {"value": "inCinemas", "label": "Theatrical / in cinemas"},
                    {"value": "digitalRelease", "label": "Digital release"},
                    {"value": "physicalRelease", "label": "Physical / home release"},
                ],
            },
        ),
        (
            "MOVIE_PREMIERE_DATE_OVERRIDE",
            {
                "section": "Calendar",
                "label": "Premiere date override",
                "description": (
                    "Controls the movie date written to NFO as premiered (what some media clients use for "
                    "originally available / premiere). Independent of Movie release date type above. "
                    "Theatrical is the default so the film's release year stays correct. Falls back to "
                    "theatrical when the chosen date is missing. Changing this rewrites existing movie "
                    "placeholder NFOs (Apply now or next full sync)."
                ),
                "type": "choice",
                "depends_on": "PREFERRED_MOVIE_DATE_TYPE",
                "nested": True,
                "restart_required": False,
                "default": "inCinemas",
                "options": [
                    {"value": "inCinemas", "label": "Theatrical / in cinemas"},
                    {"value": "digitalRelease", "label": "Digital release"},
                    {"value": "physicalRelease", "label": "Physical / home release"},
                ],
            },
        ),
        (
            "ENABLE_COMING_SOON_COUNTDOWN",
            {
                "section": "Calendar",
                "label": "Enable Coming Soon countdown text",
                "description": "",
                "type": "bool",
                "restart_required": False,
            },
        ),
        (
            "TV_PLACEHOLDER_DENSITY",
            {
                "section": "Density & Lookahead",
                "label": "TV placeholder density",
                "description": (
                    "How many TV placeholder files Placeholdarr writes on disk (library detail). "
                    "Separate from Search mode below, which controls how wide Sonarr searches on play. "
                    "Episode density is mostly informational when Search mode is Season or Series; "
                    "most flexible requesting pairs Episode density with Episode search. "
                    "Changing this rematerializes existing TV placeholders (Apply now or next full sync). "
                    "Moving to Season or Series deletes per-episode placeholder files."
                ),
                "type": "choice",
                "restart_required": False,
                "options": [
                    {"value": "episode", "label": "Episode (one placeholder per missing episode)"},
                    {"value": "season", "label": "Season (one season placeholder per season that still needs content)"},
                    {"value": "series", "label": "Series (one series placeholder per show that still needs content)"},
                ],
            },
        ),
        (
            "TV_DENSITY_RETIRE_WHEN",
            {
                "section": "Density & Lookahead",
                "label": "Remove season/series placeholder when",
                "description": (
                    "Only applies when TV placeholder density is Season or Series. "
                    "Episode density still removes each episode placeholder when that episode no longer needs one."
                ),
                "type": "choice",
                "restart_required": False,
                "options": [
                    {
                        "value": "when_no_episode_needs_placeholder",
                        "label": "No episode still needs a placeholder (recommended)",
                    },
                    {
                        "value": "when_any_episode_has_file",
                        "label": "Any episode in the show (or season) has a real file",
                    },
                ],
            },
        ),
        (
            "TV_PLAY_MODE",
            {
                "section": "Density & Lookahead",
                "label": "Search mode",
                "description": (
                    "How wide the Sonarr search is when you play a placeholder "
                    "(search targets come from catalog state, not the placeholder filename)."
                ),                "type": "choice",
                "restart_required": False,
                "options": [
                    {"value": "episode", "label": "Episode"},
                    {"value": "season", "label": "Season"},
                    {"value": "series", "label": "Series"},
                ],
            },
        ),
        (
            "EPISODES_LOOKAHEAD",
            {
                "section": "Density & Lookahead",
                "label": "Lookahead range",
                "description": "",
                "type": "int",
                "min": 1,
                "restart_required": False,
            },
        ),
        (
            "PLAYBACK_MONITOR_ONLY_DESTS",
            {
                "section": "Playback",
                "label": "Monitor only on playback (no search)",
                "description": (
                    "Pick library destinations where play only marks titles monitored in Radarr/Sonarr, without "
                    "searching. Leave empty to search on play everywhere (the default). On destinations listed "
                    "here, the two filters below do not apply."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
                "playback_dest_filter": True,
            },
        ),
        (
            "PLAYBACK_SEARCH_ALREADY_MONITORED_DESTS",
            {
                "section": "Playback",
                "label": "Search already-monitored titles on playback",
                "description": (
                    "Pick destinations where titles already monitored in Radarr/Sonarr can be searched again on "
                    "play. Destinations not listed skip search for already-monitored titles (unmonitored targets "
                    "are still monitored, then searched). Useful when indexers have stricter limits."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
                "playback_dest_filter": True,
            },
        ),
        (
            "PLAYBACK_SEARCH_FUTURE_DESTS",
            {
                "section": "Playback",
                "label": "Search future titles on playback",
                "description": (
                    "Pick destinations where not-yet-released titles are searched on play like any other. "
                    "Destinations not listed still monitor those titles when needed but do not search them on "
                    "this play. For TV this uses episode air dates; for movies it uses your preferred Calendar "
                    "release date."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
                "playback_dest_filter": True,
            },
        ),
        (
            "ENABLE_PLEX_WATCHLIST_SYNC",
            {
                "section": "Watchlist",
                "label": "Enable Plex Watchlist sync",
                "description": (
                    "Sync the Plex Universal Watchlist roster (owner, friends, optional Home) into "
                    "Activity → Watchlist. Requires Plex connected under Media Integrations "
                    "(Sign in with Plex preferred). When RSS feeds are available, they are polled "
                    "about every 10 seconds and only people who changed are fetched. If friends "
                    "RSS is missing, a slower ~5-minute API poll still updates everyone else. "
                    "Full reconcile (removals and Home-only) follows the interval below. "
                    "Per-person sync lives on the Watchlist People list."
                ),
                "type": "bool",
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "WATCHLIST_SYNC_FRIENDS",
            {
                "section": "Watchlist",
                "label": "Sync friends' watchlists",
                "description": (
                    "Master switch for friend GraphQL discovery. Per-person sync still uses the "
                    "roster on Activity → Watchlist. Friends must allow you to see their watchlist."
                ),
                "type": "bool",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": True,
            },
        ),
        (
            "WATCHLIST_SYNC_FRIEND_ONLY",
            {
                "section": "Watchlist",
                "label": "Include friends without server access",
                "description": (
                    "Also discover friends who are not shared on this Plex server (friend_only). "
                    "Default on. Turn off to keep the roster focused on server shares. Manage "
                    "individuals on Activity → Watchlist."
                ),
                "type": "bool",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": True,
            },
        ),
        (
            "WATCHLIST_SYNC_HOME_USERS",
            {
                "section": "Watchlist",
                "label": "Also sync Plex Home profiles (account switch)",
                "description": (
                    "Off by default. Syncs unlocked Plex Home profiles via your owner token and "
                    "Plex's account switcher (faster than GraphQL; Home members need not be "
                    "friends). Managed users work without Plex Pass; inviting regular accounts "
                    "into Home needs Pass on the admin. PIN profiles are listed, not switched "
                    "into. Friends still use GraphQL. Plex rate-limits rapid switches. "
                    "Per-person: Activity → Watchlist."
                ),
                "type": "bool",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "WATCHLIST_CACHE_HOME_SWITCH_TOKENS",
            {
                "section": "Watchlist",
                "label": "Remember Home switch tokens",
                "description": (
                    "After switching into a Home user, keep their token and reuse it on later "
                    "syncs until Plex rejects it. Avoids switching every poll (speeds up syncing "
                    "and helps with rate limits). Tokens are stored in the database and never "
                    "shown in the UI. Off by default."
                ),
                "type": "bool",
                "depends_on": "WATCHLIST_SYNC_HOME_USERS",
                "nested": True,
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "WATCHLIST_USE_RSS_HINT",
            {
                "section": "Watchlist",
                "label": "Use RSS change hints (Plex Pass)",
                "description": (
                    "Automatically create owner and friends RSS feeds when Plex allows it "
                    "(friends feed usually needs Pass). Feeds are polled about every 10 seconds; "
                    "new item authors trigger a targeted fetch for those people only. If the "
                    "friends feed is unavailable, a ~5-minute API poll still covers friends and "
                    "Home. Turn off to use only the slower API poll."
                ),
                "type": "bool",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": True,
            },
        ),
        (
            "WATCHLIST_FULL_RECONCILE_HOURS",
            {
                "section": "Watchlist",
                "label": "Full watchlist reconcile hours",
                "description": (
                    "Force a full owner/friends/Home pull at least this often so removals and "
                    "Home-only profiles (not on friends RSS) are noticed. Default 2 hours."
                ),
                "type": "float",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": 2.0,
            },
        ),
        (
            "WATCHLIST_ON_NEW",
            {
                "section": "Watchlist",
                "label": "Default Arr behavior",
                "description": (
                    "Account default for new watchlist titles after sync. "
                    "Per-person overrides on Activity → Watchlist → People replace this for that user. "
                    "TV monitor scope still follows TV request scope / density."
                ),
                "type": "choice",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "manual",
                "options": [
                    {"value": "add_and_search", "label": "Add, monitor, and search"},
                    {"value": "monitor_only", "label": "Add and monitor"},
                    {"value": "add_only", "label": "Add only"},
                    {"value": "manual", "label": "Manual"},
                ],
            },
        ),
        (
            "WATCHLIST_TV_REQUEST_SCOPE",
            {
                "section": "Watchlist",
                "label": "TV request scope",
                "description": "",
                "type": "choice",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "",
                "options": [
                    {"value": "", "label": "Follow TV density setting"},
                    {"value": "episode", "label": "First episode + lookahead"},
                    {"value": "season", "label": "First season"},
                    {"value": "series", "label": "Entire series"},
                ],
            },
        ),
        (
            "WATCHLIST_RADARR_TARGETS_JSON",
            {
                "section": "Watchlist",
                "label": "Radarr watchlist targets",
                "description": (
                    "JSON list of Radarr instances that receive movie watchlist adds "
                    "(instance_key, quality_profile_id, root_folder_path)."
                ),
                "type": "string",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "[]",
            },
        ),
        (
            "WATCHLIST_SONARR_TARGETS_JSON",
            {
                "section": "Watchlist",
                "label": "Sonarr watchlist targets",
                "description": (
                    "JSON list of Sonarr instances that receive TV watchlist adds "
                    "(instance_key, quality_profile_id, root_folder_path)."
                ),
                "type": "string",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "[]",
            },
        ),
        # Legacy single-target keys (migrated into *_TARGETS_JSON; hidden in Settings UI).
        (
            "WATCHLIST_RADARR_INSTANCE_KEY",
            {
                "section": "Watchlist",
                "label": "Default Radarr instance (legacy)",
                "description": "Migrated into Radarr watchlist targets.",
                "type": "string",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RADARR_QUALITY_PROFILE_ID",
            {
                "section": "Watchlist",
                "label": "Default movie quality profile (legacy)",
                "description": "Migrated into Radarr watchlist targets.",
                "type": "int",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": 0,
            },
        ),
        (
            "WATCHLIST_RADARR_ROOT_FOLDER",
            {
                "section": "Watchlist",
                "label": "Default movie root folder (legacy)",
                "description": "Migrated into Radarr watchlist targets.",
                "type": "string",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_SONARR_INSTANCE_KEY",
            {
                "section": "Watchlist",
                "label": "Default Sonarr instance (legacy)",
                "description": "Migrated into Sonarr watchlist targets.",
                "type": "string",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_SONARR_QUALITY_PROFILE_ID",
            {
                "section": "Watchlist",
                "label": "Default TV quality profile (legacy)",
                "description": "Migrated into Sonarr watchlist targets.",
                "type": "int",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": 0,
            },
        ),
        (
            "WATCHLIST_SONARR_ROOT_FOLDER",
            {
                "section": "Watchlist",
                "label": "Default TV root folder (legacy)",
                "description": "Migrated into Sonarr watchlist targets.",
                "type": "string",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_ARR_TAGS",
            {
                "section": "Watchlist",
                "label": "Arr tags on add",
                "description": "Comma or space separated tags applied when adding from the watchlist (default placeholdarr-watchlist).",
                "type": "string",
                "depends_on": "ENABLE_PLEX_WATCHLIST_SYNC",
                "restart_required": False,
                "default": "placeholdarr-watchlist",
            },
        ),
        (
            "PLEX_WATCHLIST_TOKEN",
            {
                "section": "Watchlist",
                "label": "Plex watchlist / account token",
                "description": (
                    "Optional plex.tv account token used only for watchlist APIs. "
                    "Leave blank to use the Media Integrations Plex token. "
                    "Sign in with Plex under Media Integrations fills this automatically."
                ),
                "type": "string",
                "secret": True,
                "restart_required": False,
                "default": "",
            },
        ),
        # Internal watchlist poll / RSS hint state (hidden in Settings UI).
        (
            "WATCHLIST_RSS_SELF_URL",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS self URL",
                "description": "Auto-created owner watchlist RSS feed URL (Plex Pass).",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RSS_FRIENDS_URL",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS friends URL",
                "description": "Auto-created friendsWatchlist RSS feed URL (Plex Pass).",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RSS_SELF_ETAG",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS self etag",
                "description": "ETag for owner watchlist RSS change detection.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RSS_FRIENDS_ETAG",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS friends etag",
                "description": "ETag for friendsWatchlist RSS change detection.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RSS_SELF_HASH",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS self hash",
                "description": "Content hash for owner watchlist RSS change detection.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RSS_FRIENDS_HASH",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS friends hash",
                "description": "Content hash for friendsWatchlist RSS change detection.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RSS_SELF_GUIDS",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS self seen guids",
                "description": "JSON list of recent owner RSS item guids (author targeting).",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_RSS_FRIENDS_GUIDS",
            {
                "section": "Watchlist",
                "label": "Watchlist RSS friends seen guids",
                "description": "JSON list of recent friendsWatchlist RSS item guids (author targeting).",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_LAST_FULL_FETCH_AT",
            {
                "section": "Watchlist",
                "label": "Watchlist last full fetch",
                "description": "ISO timestamp of the last full owner/friends watchlist pull.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_LAST_POLL_AT",
            {
                "section": "Watchlist",
                "label": "Watchlist last poll",
                "description": "ISO timestamp of the last watchlist_sync run.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "WATCHLIST_LAST_ERROR",
            {
                "section": "Watchlist",
                "label": "Watchlist last error",
                "description": "Last watchlist_sync error message, if any.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),
        (
            "PLEX_OAUTH_CLIENT_ID",
            {
                "section": "Watchlist",
                "label": "Plex OAuth client id",
                "description": "Stable client identifier for Sign in with Plex. Generated automatically on first PIN if empty.",
                "type": "string",
                "restart_required": False,
                "default": "",
            },
        ),

        (
            "PLACEHOLDER_STATUS_UPDATES",
            {
                "section": "Status Updates",
                "label": "Placeholder status updates",
                "description": (
                    "Choose which placeholder lifecycle states are projected into title/summary metadata. "
                    "Changes can be applied immediately via Placeholder refresh, scheduled for next full sync, "
                    "or left for future transitions only."
                ),
                "type": "choice",
                "restart_required": True,
                "options": [
                    {"value": "OFF", "label": "Off"},
                    {"value": "REQUEST", "label": "Request only"},
                    {"value": "ALL", "label": "All"},
                ],
            },
        ),
        (
            "PLACEHOLDER_STATUS_PROJECTION_MODE",
            {
                "section": "Status Updates",
                "label": "Project status into",
                "description": "",
                "type": "choice",
                "restart_required": True,
                "options": [
                    {"value": "summary", "label": "Summary"},
                    {"value": "title", "label": "Title"},
                    {"value": "both", "label": "Both"},
                ],
            },
        ),
        (
            "PLACEHOLDER_POSTER_GRAYSCALE",
            {
                "section": "Posters",
                "label": "Grayscale",
                "description": "",
                "type": "bool",
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "PLACEHOLDER_POSTER_BADGE",
            {
                "section": "Posters",
                "label": "Placeholdarr badge",
                "description": "",
                "type": "bool",
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "PLACEHOLDER_POSTER_BADGE_POSITION",
            {
                "section": "Posters",
                "label": "Badge position",
                "description": "",
                "type": "choice",
                "restart_required": False,
                "default": "bottom_right",
                "depends_on": "PLACEHOLDER_POSTER_BADGE",
                "nested": True,
                "options": [
                    {"value": "bottom_right", "label": "Bottom right"},
                    {"value": "bottom_left", "label": "Bottom left"},
                    {"value": "top_right", "label": "Top right"},
                    {"value": "top_left", "label": "Top left"},
                ],
            },
        ),
        (
            "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER",
            {
                "section": "Posters",
                "label": "PLACEHOLDER banner",
                "description": "",
                "type": "bool",
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "PLACEHOLDER_POSTER_COMING_SOON_BANNER",
            {
                "section": "Posters",
                "label": "Coming Soon banner",
                "description": "",
                "type": "bool",
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "PLACEHOLDER_POSTER_BANNER_POSITION",
            {
                "section": "Posters",
                "label": "Banner position",
                "description": "",
                "type": "choice",
                "restart_required": False,
                "default": "top",
                "options": [
                    {"value": "top", "label": "Top"},
                    {"value": "bottom", "label": "Bottom"},
                ],
            },
        ),
        (
            "POSTER_PRIMARY_SOURCE",
            {
                "section": "Posters",
                "label": "Primary poster source",
                "description": "",
                "type": "choice",
                "restart_required": False,
                "default": "arr",
                "options": [
                    {"value": "arr", "label": "Radarr / Sonarr"},
                    {"value": "tmdb", "label": "TMDB (language)"},
                    {"value": "player", "label": "Media server"},
                ],
            },
        ),
        (
            "ENABLE_PREFERRED_POSTER_LANGUAGE",
            {
                "section": "Posters",
                "label": "Fetch from TMDB",
                "description": "Legacy mirror of primary source; synced automatically.",
                "type": "bool",
                "restart_required": False,
                "default": False,
            },
        ),
        (
            "PREFER_ORIGINAL_POSTER_LANGUAGE",
            {
                "section": "Posters",
                "label": "Original language first",
                "description": "",
                "type": "bool",
                "restart_required": False,
                "default": False,
                "nested": True,
            },
        ),
        (
            "PREFERRED_POSTER_LANGUAGE",
            {
                "section": "Posters",
                "label": "Language",
                "description": "",
                "type": "choice",
                "restart_required": False,
                "default": "en",
                "options": list(_POSTER_LANGUAGE_OPTIONS),
                "nested": True,
            },
        ),
        (
            "MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Always also search these Radarrs on placeholder play",
                "description": (
                    "Path-matched Radarr is tried first when the library path is clear. "
                    "Additional Radarr instance keys to always search with it on movie placeholder play."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Fallback: also try these Radarrs on placeholder play",
                "description": (
                    "Additional Radarr instance keys to try only when the preferred Arr does not have the title "
                    "or the search does not resolve within the Fallback timeout."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Also search these Radarrs on placeholder play (legacy)",
                "description": "Legacy list synced from MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES.",
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "MOVIE_PLAY_REAL_ALSO_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Also search these Radarrs on real play",
                "description": (
                    "Additional Radarr instance keys to always search when a real movie file is played. "
                    "Empty = no cross-instance search on real movie play (path-matched already has the file)."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Always also search these Sonarrs on placeholder play",
                "description": (
                    "Path-matched Sonarr is tried first when the library path is clear. "
                    "Additional Sonarr instance keys to always search with it on TV placeholder play."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Fallback: also try these Sonarrs on placeholder play",
                "description": (
                    "Additional Sonarr instance keys to try only when the preferred Arr does not have the title "
                    "or the search does not resolve within the Fallback timeout."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "TV_PLAY_PLACEHOLDER_ALSO_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Also search these Sonarrs on placeholder play (legacy)",
                "description": "Legacy list synced from TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES.",
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "TV_PLAY_REAL_ALSO_INSTANCES",
            {
                "section": "ARR Integrations",
                "label": "Also search these Sonarrs on real play",
                "description": (
                    "Additional Sonarr instance keys to always search (including Lookahead targets) when a real "
                    "episode is played. Empty = path-matched only."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "MOVIE_PLACEHOLDER_SEARCH_MODE",
            {
                "section": "ARR Integrations",
                "label": "Movie placeholder search preference (legacy)",
                "description": "Legacy preference synced from Play Actions. Prefer MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES.",
                "type": "choice",
                "restart_required": False,
                "default": "both",
                "options": [
                    {"value": "both", "label": "All instances"},
                    {"value": "match", "label": "Matched by library path (legacy)"},
                    {"value": "primary", "label": "First instance only (legacy)"},
                    {"value": "secondary", "label": "Second instance only (legacy)"},
                ],
            },
        ),
        (
            "MOVIE_PLACEHOLDER_PREFER_PATH_MATCH",
            {
                "section": "ARR Integrations",
                "label": "Movie placeholder prefer path match (legacy)",
                "description": "Legacy toggle; Play Actions always path-matches when the path is clear.",
                "type": "bool",
                "restart_required": False,
                "default": True,
            },
        ),
        (
            "TV_PLACEHOLDER_SEARCH_MODE",
            {
                "section": "ARR Integrations",
                "label": "TV placeholder search preference (legacy)",
                "description": "Legacy preference synced from Play Actions. Prefer TV_PLAY_PLACEHOLDER_ALSO_INSTANCES.",
                "type": "choice",
                "restart_required": False,
                "default": "both",
                "options": [
                    {"value": "both", "label": "All instances"},
                    {"value": "match", "label": "Matched by library path (legacy)"},
                    {"value": "primary", "label": "First instance only (legacy)"},
                    {"value": "secondary", "label": "Second instance only (legacy)"},
                ],
            },
        ),
        (
            "TV_PLACEHOLDER_PREFER_PATH_MATCH",
            {
                "section": "ARR Integrations",
                "label": "TV placeholder prefer path match (legacy)",
                "description": "Legacy toggle; Play Actions always path-matches when the path is clear.",
                "type": "bool",
                "restart_required": False,
                "default": True,
            },
        ),
        (
            "MOVIE_PLAYBACK_INSTANCE_MODE",
            {
                "section": "ARR Integrations",
                "label": "Movie ambiguous play instance (legacy)",
                "description": "Legacy preference; ambiguous plays follow MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES.",
                "type": "choice",
                "restart_required": False,
                "default": "both",
                "options": [
                    {"value": "both", "label": "All instances"},
                    {"value": "match", "label": "Matched by library path (legacy)"},
                    {"value": "primary", "label": "First instance only (legacy)"},
                    {"value": "secondary", "label": "Second instance only (legacy)"},
                ],
            },
        ),
        (
            "MOVIE_PLAYBACK_PREFER_PATH_MATCH",
            {
                "section": "ARR Integrations",
                "label": "Movie ambiguous prefer path match (legacy)",
                "description": "Legacy toggle; Play Actions always path-matches when the path is clear.",
                "type": "bool",
                "restart_required": False,
                "default": True,
            },
        ),
        (
            "TV_PLAYBACK_INSTANCE_MODE",
            {
                "section": "ARR Integrations",
                "label": "TV ambiguous play instance (legacy)",
                "description": "Legacy preference; ambiguous plays follow TV_PLAY_PLACEHOLDER_ALSO_INSTANCES.",
                "type": "choice",
                "restart_required": False,
                "default": "both",
                "options": [
                    {"value": "both", "label": "All instances"},
                    {"value": "match", "label": "Matched by library path (legacy)"},
                    {"value": "primary", "label": "First instance only (legacy)"},
                    {"value": "secondary", "label": "Second instance only (legacy)"},
                ],
            },
        ),
        (
            "TV_PLAYBACK_PREFER_PATH_MATCH",
            {
                "section": "ARR Integrations",
                "label": "TV ambiguous prefer path match (legacy)",
                "description": "Legacy toggle; Play Actions always path-matches when the path is clear.",
                "type": "bool",
                "restart_required": False,
                "default": True,
            },
        ),
        (
            "TV_CROSS_INSTANCE_LOOKAHEAD",
            {
                "section": "Density & Lookahead",
                "label": "Also search these Sonarr instances on real TV play (legacy)",
                "description": (
                    "Legacy list synced from TV_PLAY_REAL_ALSO_INSTANCES (Play Actions). Empty = path-matched only."
                ),
                "type": "string_list",
                "restart_required": False,
                "default": [],
            },
        ),
        (
            "ENABLE_PLAYBACK_FALLBACK_SEARCH",
            {
                "section": "ARR Integrations",
                "label": "Enable playback Fallback search (derived)",
                "description": (
                    "Derived from Play Actions Placeholder Fallback selections. When true (or when Fallback "
                    "instance lists are non-empty), remaining Fallback instances are tried if the preferred Arr "
                    "does not have the title or the search does not resolve."
                ),
                "type": "bool",
                "restart_required": False,
            },
        ),
        (
            "PLAYBACK_FALLBACK_TIMEOUT_MINUTES",
            {
                "section": "ARR Integrations",
                "label": "Fallback timeout (minutes)",
                "description": (
                    "Minutes to wait before trying Placeholder Fallback instances in ARR Integrations list order "
                    "(same order as the Play Actions matrix) after an initial search attempt did not resolve. "
                    "Content missing on the preferred Arr still tries the next instance immediately. Adjust this "
                    "based on how long typical indexer searches take in your environment for quicker fallback."
                ),
                "type": "int",
                "min": 1,
                "restart_required": False,
            },
        ),
        (
            "RADARR_SHARED_PLACEHOLDER_CLEANUP",
            {
                "section": "ARR Integrations",
                "label": "Radarr shared placeholder cleanup",
                "description": "When two Radarr instances share the same Placeholdarr folder (Library Root, or the same custom Library destination), pick when those placeholders are removed after a real file lands. If each instance has its own Library destination, this setting is unused; each folder is cleaned up on its own.",
                "type": "choice",
                "restart_required": False,
                "default": "protect_siblings",
                "options": [
                    {"value": "protect_siblings", "label": "Remove when all instances have a real file"},
                    {"value": "any_instance_has_file", "label": "Remove when any instance has a real file"},
                ],
            },
        ),
        (
            "SONARR_SHARED_PLACEHOLDER_CLEANUP",
            {
                "section": "ARR Integrations",
                "label": "Sonarr shared placeholder cleanup",
                "description": "When two Sonarr instances share the same Placeholdarr folder (Library Root, or the same custom Library destination), pick when those placeholders are removed after a real file lands. If each instance has its own Library destination, this setting is unused; each folder is cleaned up on its own.",
                "type": "choice",
                "restart_required": False,
                "default": "protect_siblings",
                "options": [
                    {"value": "protect_siblings", "label": "Remove when all instances have a real file"},
                    {"value": "any_instance_has_file", "label": "Remove when any instance has a real file"},
                ],
            },
        ),
        (
            "WEBHOOK_BASE_URL",
            {
                "section": "Advanced",
                "label": "Webhook base URL",
                "description": (
                    "Optional. The URL that ARR, Tautulli, Jellyfin, and Emby should use to call "
                    "Placeholdarr. When set, this replaces the dashboard origin in the webhook "
                    "setup instructions. Use this when the address those services should reach "
                    "Placeholdarr at is different from the URL you use to view the dashboard "
                    "(for example, an internal Docker/Kubernetes service name when the dashboard "
                    "is reached through a public reverse proxy). Leave blank to use the dashboard's "
                    "own URL. Format: http(s)://host[:port] (no trailing slash)."
                ),
                "type": "url",
                "required": False,
                "restart_required": False,
            },
        ),
        (
            "PLACEHOLDER_STRATEGY",
            {
                "section": "Advanced",
                "label": "Placeholder file strategy",
                "description": (
                    "Use hardlink or copy when creating placeholder media files. Copy can be a better fit for some "
                    "filesystem or path layouts where hardlinks are unreliable or unsupported; if hardlink causes "
                    "issues, switch to copy."
                ),
                "type": "choice",
                "restart_required": True,
                "options": [
                    {"value": "hardlink", "label": "Hardlink"},
                    {"value": "copy", "label": "Copy"},
                ],
            },
        ),
        (
            "QUEUE_MONITOR_SEARCH_TIMEOUT_SECONDS",
            {
                "section": "Advanced",
                "label": "Queue monitor post-search grace (seconds)",
                "description": (
                    "Grace period after Arr reports the playback search command done. Placeholdarr looks for a "
                    "queue item or grab in history; if neither appears, status becomes no qualifying release. "
                    "Default 5 seconds. This does not limit how long the search itself may run. Raise it when "
                    "your stack often needs more than a few seconds between \"search completed\" and "
                    "\"item in queue\"."
                ),
                "type": "int",
                "min": 1,
                "restart_required": True,
            },
        ),
        (
            "WORKER_COUNT",
            {
                "section": "Advanced",
                "label": "Worker threads",
                "description": "Worker threads for asynchronous jobs. Increase cautiously for your host.",
                "type": "int",
                "min": 1,
                "restart_required": True,
            },
        ),
    ]
)


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError("must be a boolean")


def _coerce_int(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("must be an integer")
    return int(value)


def _is_blank(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _normalized_stored_setting_value(key: str, value: Any) -> str:
    """Stable string compare for whether a setting value actually changed on save."""
    if value is None:
        return ""
    meta = SETTINGS_SCHEMA.get(key) or {}
    value_type = str(meta.get("type") or "").strip().lower()
    if value_type == "bool":
        try:
            return "1" if _coerce_bool(value) else "0"
        except ValueError:
            return str(value).strip().lower()
    if value_type == "int":
        try:
            return str(int(value))
        except (TypeError, ValueError):
            return str(value).strip()
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value).strip()


def _coerce_url(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("must be a valid http(s) URL")
    return text.rstrip("/")


def _coerce_path(value: Any) -> str:
    return str(value or "").strip()


def _normalize_instance_key(value: Any) -> str:
    key_raw = str(value or "").strip().lower()
    normalized = re.sub(r"[^a-z0-9_-]+", "_", key_raw).strip("_-")
    return normalized


def _arr_instance_id_has_uuid(instance_id: str) -> bool:
    """True when instance_id is a UUID (stable webhook identity)."""
    text = str(instance_id or "").strip()
    if not text:
        return False
    try:
        uuid.UUID(text)
        return True
    except Exception:
        return False


def _new_arr_instance_id() -> str:
    return str(uuid.uuid4())


def _stable_default_instance_id(arr_type: str, item: dict[str, Any]) -> str:
    """Assign a new stable webhook id for a brand-new Arr slot (UUID)."""
    return _new_arr_instance_id()


def _normalize_arr_instance_url(value: Any) -> str:
    return str(value or "").strip().rstrip("/")


_RESERVED_ARR_INSTANCE_KEYS = frozenset(
    {
        "primary",
        "secondary",
        "additional",
        "standard",
        "4k",
        "match",
        "both",
    }
)


def _merge_arr_instances_for_stable_webhooks(previous_json: str, incoming_json: str) -> str:
    """Preserve stable instance_id values and carry renamed keys as aliases.

    Matched slots always keep their prior ``instance_id`` (UUID or legacy slug).
    Brand-new slots receive a UUID. Blank ``api_key`` values are retained from the
    previous row when the client sent a redacted value.

    URL transplant: when a surviving drawer still sends identity A but its URL
    matches removed peer B, adopt B's ``instance_id`` (and B's key aliases). Do
    not keep A's id on B's server, and do not alias A's key onto B (A must
    tombstone).
    """
    try:
        incoming = json.loads(incoming_json)
        if not isinstance(incoming, list):
            return incoming_json
    except Exception:
        return incoming_json
    try:
        previous = json.loads(previous_json) if str(previous_json or "").strip() else []
        if not isinstance(previous, list):
            previous = []
    except Exception:
        previous = []

    from services.source_of_truth.arr_instance_key_rewrite import detect_url_transplants

    transplants = detect_url_transplants(previous_json, incoming_json)
    transplant_by_displaced_id = {
        str(row.get("displaced_instance_id") or "").strip().lower(): row for row in transplants
    }
    displaced_keys = {
        str(row.get("displaced_key") or "").strip().lower()
        for row in transplants
        if str(row.get("displaced_key") or "").strip()
    }

    def fp(item: dict[str, Any]) -> tuple[str, str, str]:
        return (
            str(item.get("arr_type") or item.get("type") or "").strip().lower(),
            _normalize_arr_instance_url(item.get("url")),
            str(item.get("api_key") or item.get("apikey") or "").strip(),
        )

    def fp_url(item: dict[str, Any]) -> tuple[str, str]:
        return (
            str(item.get("arr_type") or item.get("type") or "").strip().lower(),
            _normalize_arr_instance_url(item.get("url")),
        )

    old_by_id: dict[str, dict[str, Any]] = {}
    old_by_fp: dict[tuple[str, str, str], dict[str, Any]] = {}
    old_by_url: dict[tuple[str, str], dict[str, Any]] = {}
    old_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for o in previous:
        if not isinstance(o, dict):
            continue
        oid = str(o.get("instance_id") or "").strip().lower()
        if oid:
            old_by_id[oid] = o
        try:
            old_by_fp[fp(o)] = o
            old_by_url[fp_url(o)] = o
        except Exception:
            continue
        ok = _normalize_instance_key(o.get("instance_key") or o.get("key") or o.get("name") or "")
        otype = str(o.get("arr_type") or o.get("type") or "").strip().lower()
        if ok and otype:
            old_by_key[(otype, ok)] = o

    alias_cap = 32

    for item in incoming:
        if not isinstance(item, dict):
            continue
        arr_type = str(item.get("arr_type") or item.get("type") or "").strip().lower()
        if arr_type not in {"radarr", "sonarr"}:
            continue
        new_key = _normalize_instance_key(item.get("instance_key") or item.get("key") or item.get("name") or "")
        nid = str(item.get("instance_id") or "").strip().lower()
        matched: dict[str, Any] | None = None
        transplant = transplant_by_displaced_id.get(nid) if nid else None
        if transplant:
            adopted_id = str(transplant.get("adopted_instance_id") or "").strip().lower()
            matched = old_by_id.get(adopted_id) if adopted_id else None
        elif nid and nid in old_by_id:
            matched = old_by_id[nid]
        else:
            try:
                matched = old_by_fp.get(fp(item))
            except Exception:
                matched = None
            if matched is None and new_key:
                matched = old_by_key.get((arr_type, new_key))
            if matched is None:
                try:
                    matched = old_by_url.get(fp_url(item))
                except Exception:
                    matched = None

        # Retain previous API key when the client sends a blank (redacted) value.
        incoming_key = str(item.get("api_key") or item.get("apikey") or "").strip()
        if not incoming_key and matched:
            prev_key = str(matched.get("api_key") or matched.get("apikey") or "").strip()
            if prev_key:
                item["api_key"] = prev_key

        aliases: list[str] = []
        raw_aliases = item.get("instance_key_aliases") if isinstance(item.get("instance_key_aliases"), list) else []
        for a in raw_aliases:
            k = _normalize_instance_key(a)
            if k and k not in aliases:
                aliases.append(k)

        if matched:
            old_key = _normalize_instance_key(matched.get("instance_key") or matched.get("key") or matched.get("name") or "")
            mid = str(matched.get("instance_id") or "").strip().lower()
            # Identity is immutable once assigned: never rewrite id on rename.
            # URL transplant rebinds to the adopted (URL owner) id above.
            if mid:
                item["instance_id"] = mid
            elif _arr_instance_id_has_uuid(nid):
                item["instance_id"] = nid
            else:
                item["instance_id"] = _new_arr_instance_id()
            old_aliases = matched.get("instance_key_aliases") if isinstance(matched.get("instance_key_aliases"), list) else []
            for a in old_aliases:
                k = _normalize_instance_key(a)
                if k and k not in aliases:
                    aliases.append(k)
            if old_key and old_key != new_key and old_key not in aliases:
                aliases.insert(0, old_key)
        else:
            if _arr_instance_id_has_uuid(nid):
                item["instance_id"] = nid
            elif nid:
                # Keep legacy non-UUID ids the UI already shows (webhook continuity).
                item["instance_id"] = nid
            else:
                item["instance_id"] = _new_arr_instance_id()

        aliases = [a for a in aliases if a and a != new_key and a not in displaced_keys]
        seen: set[str] = set()
        deduped: list[str] = []
        for a in aliases:
            if a not in seen:
                deduped.append(a)
                seen.add(a)
        item["instance_key_aliases"] = deduped[:alias_cap]
        # Never persist client-only redaction flags or retired routing fields.
        item.pop("api_key_saved", None)
        item.pop("role", None)
        item.pop("is_4k", None)

    # Safety net: never emit two slots with the same instance_id (e.g. UI restored a
    # cached draft whose id was later adopted by the surviving slot after transplant).
    seen_out_ids: set[str] = set()
    for item in incoming:
        if not isinstance(item, dict):
            continue
        arr_type = str(item.get("arr_type") or item.get("type") or "").strip().lower()
        if arr_type not in {"radarr", "sonarr"}:
            continue
        oid = str(item.get("instance_id") or "").strip().lower()
        if not oid:
            item["instance_id"] = _new_arr_instance_id()
            oid = str(item.get("instance_id") or "").strip().lower()
        if oid in seen_out_ids:
            item["instance_id"] = _new_arr_instance_id()
            item["instance_key_aliases"] = []
            oid = str(item.get("instance_id") or "").strip().lower()
        seen_out_ids.add(oid)

    # Safety net: primary keys and aliases must be unique across rows. Prefer keeping
    # earlier rows' tokens; remint later keys and drop colliding aliases.
    taken_tokens: set[str] = set()
    for item in incoming:
        if not isinstance(item, dict):
            continue
        arr_type = str(item.get("arr_type") or item.get("type") or "").strip().lower()
        if arr_type not in {"radarr", "sonarr"}:
            continue
        key = _normalize_instance_key(item.get("instance_key") or item.get("key") or item.get("name") or "")
        if not key or key in taken_tokens or key in _RESERVED_ARR_INSTANCE_KEYS:
            base = arr_type or "arr"
            n = 1
            candidate = f"{base}{n}"
            while candidate in taken_tokens or candidate in _RESERVED_ARR_INSTANCE_KEYS:
                n += 1
                candidate = f"{base}{n}"
            item["instance_key"] = candidate
            item["instance_key_aliases"] = []
            key = candidate
        taken_tokens.add(key)
        cleaned_aliases: list[str] = []
        for a in item.get("instance_key_aliases") or []:
            ak = _normalize_instance_key(a)
            if not ak or ak == key or ak in taken_tokens or ak in _RESERVED_ARR_INSTANCE_KEYS:
                continue
            cleaned_aliases.append(ak)
            taken_tokens.add(ak)
        item["instance_key_aliases"] = cleaned_aliases

    return json.dumps(incoming)


def _redact_arr_instances_json_for_payload(raw: Any) -> tuple[str, bool]:
    """Return redacted ARR_INSTANCES_JSON string and whether any api_key was saved server-side."""
    text = "" if raw is None else (raw if isinstance(raw, str) else json.dumps(raw))
    text = str(text or "").strip()
    if not text:
        return ("[]", False)
    try:
        payload = json.loads(text)
    except Exception:
        return (text, False)
    if not isinstance(payload, list):
        return (text, False)
    any_saved = False
    redacted: list[Any] = []
    for item in payload:
        if not isinstance(item, dict):
            redacted.append(item)
            continue
        row = dict(item)
        key_present = bool(str(row.get("api_key") or row.get("apikey") or "").strip())
        if key_present:
            any_saved = True
        row["api_key"] = ""
        row.pop("apikey", None)
        row["api_key_saved"] = key_present
        redacted.append(row)
    return (json.dumps(redacted), any_saved)


def _coerce_string_list(raw_value: Any) -> str:
    """Normalize a string-list setting to a canonical JSON array string for storage."""
    if isinstance(raw_value, bool):
        # Legacy TV_CROSS_INSTANCE_LOOKAHEAD was a bool; empty list = path-matched only.
        items = []
    elif isinstance(raw_value, list):
        items = raw_value
    elif isinstance(raw_value, str):
        text = raw_value.strip()
        if not text:
            items = []
        else:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    items = parsed
                elif isinstance(parsed, bool):
                    items = []
                else:
                    items = [p.strip() for p in text.split(",") if p.strip()]
            except Exception:
                items = [p.strip() for p in text.split(",") if p.strip()]
    elif raw_value is None:
        items = []
    else:
        raise ValueError("must be a JSON array of strings")

    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        label = str(item or "").strip()
        if not label:
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(label)
    return json.dumps(out)


def _parse_string_list_value(raw_value: Any, *, default: list[str] | None = None) -> list[str]:
    """Decode a stored string-list setting for API/UI payloads."""
    fallback = list(default or [])
    if raw_value is None:
        return fallback
    if isinstance(raw_value, bool):
        return fallback
    if isinstance(raw_value, list):
        items = raw_value
    elif isinstance(raw_value, str):
        text = raw_value.strip()
        if not text:
            return fallback
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                items = parsed
            elif isinstance(parsed, bool):
                return fallback
            else:
                items = [p.strip() for p in text.split(",") if p.strip()]
        except Exception:
            items = [p.strip() for p in text.split(",") if p.strip()]
    else:
        return fallback
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        label = str(item or "").strip()
        if not label:
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(label)
    return out


def _validate_value(key: str, raw_value: Any) -> Any:
    meta = SETTINGS_SCHEMA[key]
    value_type = meta["type"]
    if value_type == "bool":
        value = _coerce_bool(raw_value)
    elif value_type == "int":
        value = _coerce_int(raw_value)
        if "min" in meta and value < int(meta["min"]):
            raise ValueError(f"must be >= {meta['min']}")
        if "max" in meta and value > int(meta["max"]):
            raise ValueError(f"must be <= {meta['max']}")
    elif value_type == "url":
        value = _coerce_url(raw_value)
    elif value_type == "path":
        value = _coerce_path(raw_value)
    elif value_type == "choice":
        value = str(raw_value or "").strip()
        if key == "PLACEHOLDER_STATUS_PROJECTION_MODE" and value.lower() == "off":
            value = "both"
        if key in _INSTANCE_SEARCH_MODE_KEYS:
            value = value.lower() or "match"
            if value in _INSTANCE_SEARCH_MODE_RESERVED:
                pass
            elif _INSTANCE_KEY_MODE_RE.fullmatch(value):
                pass
            else:
                raise ValueError(
                    "must be match, both, primary, secondary, or a configured instance key"
                )
        else:
            allowed = [str(o["value"]) for o in meta.get("options", [])]
            if not allowed:
                raise ValueError("choice field missing options")
            if value not in allowed:
                raise ValueError(f"must be one of: {', '.join(allowed)}")
    elif value_type == "string_list":
        value = _coerce_string_list(raw_value)
    elif value_type == "task_schedule":
        from services.task_schedule import normalize_schedule

        default_task = str(meta.get("default_task") or "").strip() or None
        value = normalize_schedule(raw_value, default_task=default_task)
    else:
        value = str(raw_value or "").strip()
    if bool(meta.get("required", False)) and _is_blank(value):
        raise ValueError("is required")
    return value


def _get_row(session, key: str) -> AppConfig | None:
    return session.query(AppConfig).filter(AppConfig.key == key).first()


_MEDIA_TEST_CREDENTIAL_KEYS = frozenset({"PLEX_TOKEN", "JELLYFIN_TOKEN", "EMBY_TOKEN"})


def _normalize_integration_url(url: str) -> str:
    text = str(url or "").strip().rstrip("/")
    return text.lower()


def resolve_integration_test_credential(
    *,
    service: str,
    url: str,
    credential: str,
    credential_key: str | None = None,
    instance_id: str | None = None,
    session=None,
) -> tuple[str | None, str | None]:
    """Resolve a connection-test credential, falling back to saved secrets when blank.

    Returns ``(credential, error_message)``. When ``error_message`` is set, the
    caller should reject the request.
    """
    provided = str(credential or "").strip()
    if provided:
        return provided, None

    owns_session = session is None
    session = session or get_session()
    try:
        service_key = str(service or "").strip().lower()
        cred_key = str(credential_key or "").strip()
        if cred_key:
            if cred_key not in _MEDIA_TEST_CREDENTIAL_KEYS:
                return None, "unsupported credential_key"
            expected = {
                "PLEX_TOKEN": "plex",
                "JELLYFIN_TOKEN": "jellyfin",
                "EMBY_TOKEN": "emby",
            }.get(cred_key)
            if expected and service_key != expected:
                return None, "credential_key does not match service"
            row = _get_row(session, cred_key)
            saved = str(row.value or "").strip() if row else ""
            if saved:
                return saved, None
            return None, "credential is required (no saved token)"

        if service_key in {"radarr", "sonarr"}:
            row = _get_row(session, "ARR_INSTANCES_JSON")
            raw = str(row.value or "").strip() if row else ""
            if not raw:
                return None, "credential is required (no saved ARR instances)"
            try:
                payload = json.loads(raw)
            except Exception:
                return None, "credential is required (invalid saved ARR instances)"
            if not isinstance(payload, list):
                return None, "credential is required (invalid saved ARR instances)"
            want_id = str(instance_id or "").strip().lower()
            want_url = _normalize_integration_url(url)
            for item in payload:
                if not isinstance(item, dict):
                    continue
                arr_type = str(item.get("arr_type") or item.get("type") or "").strip().lower()
                if arr_type != service_key:
                    continue
                item_id = str(item.get("instance_id") or item.get("id") or "").strip().lower()
                item_url = _normalize_integration_url(str(item.get("url") or ""))
                matched = False
                if want_id and item_id and want_id == item_id:
                    matched = True
                elif want_url and item_url and want_url == item_url:
                    matched = True
                if not matched:
                    continue
                saved = str(item.get("api_key") or item.get("apikey") or "").strip()
                if saved:
                    return saved, None
                return None, "credential is required (no saved API key for this instance)"
            return None, "credential is required (no matching saved ARR instance)"

        return None, "credential is required"
    finally:
        if owns_session:
            session.close()


def _set_runtime_value(key: str, value: Any) -> None:
    try:
        if key == "PLACEHOLDER_STATUS_PROJECTION_MODE":
            raw = str(value or "both").strip().lower()
            if raw == "off" or raw not in {"summary", "title", "both"}:
                value = "both"
        setattr(settings, key, value)
    except Exception:
        pass


def _apply_runtime_library_defaults() -> None:
    """Derive default movie/TV destination folders from LIBRARY_ROOT."""
    root = str(getattr(settings, "LIBRARY_ROOT", "") or "").strip()
    if not root:
        return
    movie = os.path.join(root, "movies")
    tv = os.path.join(root, "tv")
    _set_runtime_value("MOVIE_LIBRARY_FOLDER", movie)
    _set_runtime_value("TV_LIBRARY_FOLDER", tv)


_LEGACY_4K_FOLDER_KEYS = ("MOVIE_LIBRARY_4K_FOLDER", "TV_LIBRARY_4K_FOLDER")
_LEGACY_4K_PLEX_SECTION_KEYS = ("PLEX_MOVIE_4K_SECTION_ID", "PLEX_TV_4K_SECTION_ID")
_RETIRED_ARR_INSTANCE_FIELDS = ("role", "is_4k")
_PLAYBACK_FUTURE_SEARCH_SUPPRESS_KEY = "PLAYBACK_SUPPRESS_SEARCH_FOR_FUTURE_EPISODES"
_PLAYBACK_LEGACY_MONITOR_ONLY_KEY = "PLAYBACK_MONITOR_ONLY_NO_SEARCH"
_PLAYBACK_LEGACY_SUPPRESS_MONITORED_KEY = "PLAYBACK_SUPPRESS_SEARCH_WHEN_ALL_ELIGIBLE_MONITORED"
_PLAYBACK_DEST_FILTER_KEYS = (
    "PLAYBACK_MONITOR_ONLY_DESTS",
    "PLAYBACK_SEARCH_ALREADY_MONITORED_DESTS",
    "PLAYBACK_SEARCH_FUTURE_DESTS",
)


def migrate_playback_future_search_suppress_default(session=None) -> dict[str, Any]:
    """Freeze the old default for finished installs that never saved this key.

    The runtime default flipped to suppress=True (do not search future episodes).
    Anyone who already completed setup without a persisted row previously behaved
    as False (search futures). Persist False once so upgrades do not change them.
    Idempotent when a row already exists or setup is incomplete.

    Writes the legacy bool key; :func:`migrate_playback_filters_to_dest_lists` converts
    it into ``PLAYBACK_SEARCH_FUTURE_DESTS``.
    """
    owns_session = session is None
    session = session or get_session()
    try:
        setup_row = _get_row(session, SETUP_COMPLETED_KEY)
        if not (setup_row and setup_row.value):
            return {"ok": True, "grandfathered": False, "reason": "setup_incomplete"}
        if _get_row(session, "PLAYBACK_SEARCH_FUTURE_DESTS") is not None:
            return {"ok": True, "grandfathered": False, "reason": "dest_lists_present"}
        existing = _get_row(session, _PLAYBACK_FUTURE_SEARCH_SUPPRESS_KEY)
        if existing is not None:
            return {"ok": True, "grandfathered": False, "reason": "already_persisted"}
        session.add(
            AppConfig(
                key=_PLAYBACK_FUTURE_SEARCH_SUPPRESS_KEY,
                value=False,
                value_type="bool",
                restart_required=False,
                description="Legacy playback future-search suppress (migrated to dest lists).",
            )
        )
        session.commit()
        logger.info(
            "Grandfathered PLAYBACK_SUPPRESS_SEARCH_FOR_FUTURE_EPISODES=false for finished setup",
            extra={"emoji_type": "update"},
        )
        return {"ok": True, "grandfathered": True}
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"Playback future-search suppress default migration failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "grandfathered": False, "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def _delete_legacy_playback_filter_bools(session) -> list[str]:
    legacy_keys = (
        _PLAYBACK_LEGACY_MONITOR_ONLY_KEY,
        _PLAYBACK_LEGACY_SUPPRESS_MONITORED_KEY,
        _PLAYBACK_FUTURE_SEARCH_SUPPRESS_KEY,
    )
    deleted: list[str] = []
    rows = session.query(AppConfig).filter(AppConfig.key.in_(legacy_keys)).all()
    for row in rows:
        deleted.append(str(row.key))
        session.delete(row)
    return deleted


def _playback_dest_list_from_row(row) -> list[str]:
    if row is None or row.value is None:
        return []
    from services.playback_dest_filters import parse_playback_dest_list

    return parse_playback_dest_list(row.value)


def _upsert_playback_dest_list(session, key: str, value: str) -> None:
    meta = SETTINGS_SCHEMA.get(key) or {}
    row = _get_row(session, key)
    if not row:
        session.add(
            AppConfig(
                key=key,
                value=value,
                value_type=str(meta.get("type") or "string_list"),
                restart_required=bool(meta.get("restart_required", False)),
                description=str(meta.get("description") or ""),
            )
        )
    else:
        row.value = value
        row.value_type = str(meta.get("type") or "string_list")
        row.restart_required = bool(meta.get("restart_required", False))
        row.description = str(meta.get("description") or "")
        session.add(row)
    _set_runtime_value(key, value)


def migrate_playback_filters_to_dest_lists(session=None) -> dict[str, Any]:
    """Convert legacy playback filter booleans into per-destination string lists.

    Affirmative list membership = behavior on for that dest_folder.
    - monitor-only true → all selectable dests; false → []
    - suppress already-monitored false → all dests (search monitored on); true → []
    - suppress future false → all dests; true → []
    Fresh installs with no legacy rows: monitor=[], search-monitored=all, search-future=[].

    Defers writing when selectable dests are still empty so a first-boot migrate does not
    persist search-monitored=[] forever. Re-runs after library paths exist (startup preload
    or path settings save). While setup is incomplete, repairs the empty-seed signature
    (all three lists empty) by seeding search-monitored to all current dests.
    Deletes legacy bool rows after a successful convert.
    """
    owns_session = session is None
    session = session or get_session()
    try:
        from services.playback_dest_filters import all_selectable_dest_folders

        existing_dest = {key: _get_row(session, key) for key in _PLAYBACK_DEST_FILTER_KEYS}
        all_dests = all_selectable_dest_folders()
        all_dests_json = json.dumps(all_dests)
        empty_json = "[]"
        setup_row = _get_row(session, SETUP_COMPLETED_KEY)
        setup_complete = bool(setup_row and setup_row.value)

        if all(row is not None for row in existing_dest.values()):
            deleted = _delete_legacy_playback_filter_bools(session)
            repaired = False
            # Empty-seed from first boot before folders existed: all three lists [].
            # Only auto-fix while setup is still in progress so intentional all-off
            # after finish is preserved.
            if (
                not setup_complete
                and all_dests
                and not _playback_dest_list_from_row(existing_dest["PLAYBACK_MONITOR_ONLY_DESTS"])
                and not _playback_dest_list_from_row(
                    existing_dest["PLAYBACK_SEARCH_ALREADY_MONITORED_DESTS"]
                )
                and not _playback_dest_list_from_row(existing_dest["PLAYBACK_SEARCH_FUTURE_DESTS"])
            ):
                _upsert_playback_dest_list(
                    session, "PLAYBACK_SEARCH_ALREADY_MONITORED_DESTS", all_dests_json
                )
                repaired = True
                logger.info(
                    "Seeded PLAYBACK_SEARCH_ALREADY_MONITORED_DESTS to all destinations "
                    f"after empty first-boot migrate ({len(all_dests)} dests)",
                    extra={"emoji_type": "update"},
                )
            if deleted or repaired:
                session.commit()
            return {
                "ok": True,
                "migrated": False,
                "reason": "seeded_search_monitored" if repaired else "already_dest_lists",
                "deleted_legacy": deleted,
                "dest_count": len(all_dests),
            }

        def _legacy_bool(key: str, default: bool) -> bool:
            row = _get_row(session, key)
            if row is None or row.value is None:
                return default
            return _coerce_bool(row.value)

        has_legacy = any(
            _get_row(session, key) is not None
            for key in (
                _PLAYBACK_LEGACY_MONITOR_ONLY_KEY,
                _PLAYBACK_LEGACY_SUPPRESS_MONITORED_KEY,
                _PLAYBACK_FUTURE_SEARCH_SUPPRESS_KEY,
            )
        )
        monitor_only = _legacy_bool(_PLAYBACK_LEGACY_MONITOR_ONLY_KEY, False)
        suppress_monitored = _legacy_bool(_PLAYBACK_LEGACY_SUPPRESS_MONITORED_KEY, False)
        suppress_future = _legacy_bool(_PLAYBACK_FUTURE_SEARCH_SUPPRESS_KEY, True)

        needs_all_dests = monitor_only or (not suppress_monitored) or (not suppress_future)
        if not all_dests and (not has_legacy or needs_all_dests):
            # Fresh install or upgrade that still needs "all dests" membership: wait until
            # library paths exist so we do not freeze search-monitored as [].
            return {
                "ok": True,
                "migrated": False,
                "reason": "deferred_no_dests",
                "dest_count": 0,
            }

        values = {
            "PLAYBACK_MONITOR_ONLY_DESTS": all_dests_json if monitor_only else empty_json,
            "PLAYBACK_SEARCH_ALREADY_MONITORED_DESTS": (
                empty_json if suppress_monitored else all_dests_json
            ),
            "PLAYBACK_SEARCH_FUTURE_DESTS": empty_json if suppress_future else all_dests_json,
        }

        for key, value in values.items():
            if existing_dest.get(key) is not None:
                continue
            _upsert_playback_dest_list(session, key, value)

        deleted = _delete_legacy_playback_filter_bools(session)
        session.commit()
        logger.info(
            "Migrated playback filters to destination lists "
            f"(monitor_only={monitor_only}, suppress_monitored={suppress_monitored}, "
            f"suppress_future={suppress_future}, dests={len(all_dests)}, deleted_legacy={deleted})",
            extra={"emoji_type": "update"},
        )
        return {
            "ok": True,
            "migrated": True,
            "dest_count": len(all_dests),
            "deleted_legacy": deleted,
        }
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"Playback dest-filter migration failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "migrated": False, "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def migrate_legacy_library_4k_folders(session=None) -> dict[str, Any]:
    """Drop removed 4K folder and 4K Plex section settings.

    Idempotent. Default destinations come from LIBRARY_ROOT; extra trees use the
    dest map. Mapped destinations carry their own Plex section IDs.
    """
    owns_session = session is None
    session = session or get_session()
    deleted_keys: list[str] = []
    try:
        target_keys = _LEGACY_4K_FOLDER_KEYS + _LEGACY_4K_PLEX_SECTION_KEYS
        rows = (
            session.query(AppConfig)
            .filter(AppConfig.key.in_(target_keys))
            .all()
        )
        for row in rows:
            deleted_keys.append(str(row.key))
            session.delete(row)
        if deleted_keys:
            session.commit()
            logger.info(
                f"Removed legacy 4K path/section settings: {', '.join(deleted_keys)}",
                extra={"emoji_type": "update"},
            )
        _apply_runtime_library_defaults()
        return {"ok": True, "deleted_keys": deleted_keys}
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"Legacy library 4K settings migration failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "deleted_keys": [], "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def migrate_arr_instances_drop_role_is_4k(session=None) -> dict[str, Any]:
    """Rewrite saved ARR_INSTANCES_JSON without retired role/is_4k routing fields.

    Idempotent. Identity stays instance_key + instance_id; list order / priority
    remains rank. Does not change URLs or API keys.
    """
    owns_session = session is None
    session = session or get_session()
    try:
        row = _get_row(session, "ARR_INSTANCES_JSON")
        if row is None or _is_blank(row.value):
            return {"ok": True, "rewritten": False, "stripped_fields": 0}
        raw = str(row.value or "").strip()
        try:
            payload = json.loads(raw)
        except Exception as exc:
            logger.warning(
                f"ARR instance role/is_4k cleanup skipped (invalid JSON): {exc}",
                extra={"emoji_type": "warning"},
            )
            return {"ok": False, "rewritten": False, "stripped_fields": 0, "error": str(exc)}
        if not isinstance(payload, list):
            return {"ok": True, "rewritten": False, "stripped_fields": 0}

        stripped = 0
        cleaned: list[Any] = []
        changed = False
        for item in payload:
            if not isinstance(item, dict):
                cleaned.append(item)
                continue
            row_out = dict(item)
            for field in _RETIRED_ARR_INSTANCE_FIELDS:
                if field in row_out:
                    row_out.pop(field, None)
                    stripped += 1
                    changed = True
            cleaned.append(row_out)

        if not changed:
            return {"ok": True, "rewritten": False, "stripped_fields": 0}

        new_raw = json.dumps(cleaned)
        row.value = new_raw
        if hasattr(row, "value_type") and not row.value_type:
            row.value_type = "string"
        session.commit()
        _set_runtime_value("ARR_INSTANCES_JSON", new_raw)
        logger.info(
            f"Cleaned ARR_INSTANCES_JSON: removed {stripped} retired role/is_4k field(s)",
            extra={"emoji_type": "update"},
        )
        return {"ok": True, "rewritten": True, "stripped_fields": stripped}
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"ARR instance role/is_4k cleanup failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "rewritten": False, "stripped_fields": 0, "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def _parse_octal_mode(raw: Any, default: int = 0o777) -> int:
    text = str(raw or "").strip()
    if not text:
        return default
    try:
        return int(text, 8)
    except Exception:
        return default


def _ensure_library_root_folders(root: str, dir_mode: int) -> list[str]:
    root_value = str(root or "").strip()
    if not root_value:
        return []

    created: list[str] = []
    root_path = Path(root_value)
    if not root_path.exists():
        root_path.mkdir(parents=True, exist_ok=True)
        created.append(str(root_path))
    try:
        os.chmod(root_path, dir_mode)
    except Exception:
        pass

    for folder_name in ("movies", "tv"):
        target = root_path / folder_name
        if not target.exists():
            target.mkdir(parents=True, exist_ok=True)
            created.append(str(target))
        try:
            os.chmod(target, dir_mode)
        except Exception:
            pass
    return created


def _arr_instance_keys_for_type(session, arr_type: str) -> list[str]:
    row = _get_row(session, "ARR_INSTANCES_JSON")
    raw = str(row.value or "").strip() if row else ""
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except Exception:
        return []
    if not isinstance(payload, list):
        return []
    want = str(arr_type or "").strip().lower()
    keys: list[str] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        if str(item.get("arr_type") or "").strip().lower() != want:
            continue
        key = _normalize_instance_key(item.get("instance_key") or item.get("key") or item.get("name") or "")
        if key and key not in keys:
            keys.append(key)
    return keys


def _also_keys_from_legacy_mode(mode: str, instance_keys: list[str]) -> list[str]:
    normalized = str(mode or "both").strip().lower() or "both"
    if not instance_keys:
        return []
    # Legacy "match" was path-first only; empty also-list = path-matched only.
    if normalized == "match":
        return []
    if normalized in {"", "both"}:
        return list(instance_keys)
    if normalized == "primary":
        return [instance_keys[0]] if instance_keys else []
    if normalized == "secondary":
        return [instance_keys[1]] if len(instance_keys) > 1 else list(instance_keys)
    if normalized in instance_keys:
        return [normalized]
    return list(instance_keys)


_PLAY_ACTIONS_FALLBACK_MARKER = "PLAY_ACTIONS_FALLBACK_LEGACY_V1"
_PLAY_ACTIONS_FALLBACK_MARKER_LEGACY = "PLAY_ACTIONS_IF_NEEDED_LEGACY_FALLBACK_V1"
_PLAY_ACTIONS_FALLBACK_KEY_RENAMES = (
    ("MOVIE_PLAY_PLACEHOLDER_IF_NEEDED_INSTANCES", "MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES"),
    ("TV_PLAY_PLACEHOLDER_IF_NEEDED_INSTANCES", "TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES"),
)


def _keys_from_legacy_cross_instance(raw_value: Any, instance_keys: list[str]) -> list[str]:
    """Map legacy TV_CROSS_INSTANCE_LOOKAHEAD (bool or list) to instance keys.

    Bool true / truthy string meant "also search other Sonarrs" → all configured keys.
    Bool false → none. JSON/list values pass through as instance keys.
    """
    if raw_value is None:
        return []
    if isinstance(raw_value, bool):
        return list(instance_keys) if raw_value else []
    if isinstance(raw_value, list):
        return _parse_string_list_value(raw_value, default=[])
    text = str(raw_value).strip()
    if not text:
        return []
    lowered = text.lower()
    if lowered in {"1", "true", "yes", "on"}:
        return list(instance_keys)
    if lowered in {"0", "false", "no", "off"}:
        return []
    return _parse_string_list_value(raw_value, default=[])


def migrate_play_also_instances_from_legacy(session=None) -> dict[str, Any]:
    """One-shot: seed Play Actions lists from legacy modes / fallback / cross-instance.

    Always / Real / legacy ALSO rows seed only when missing so intentional empties after
    save are preserved. Fallback also repairs a prior empty seed while
    ENABLE_PLAYBACK_FALLBACK_SEARCH is still on (marker-gated once).
    """
    owns_session = session is None
    session = session or get_session()
    wrote: list[str] = []
    try:
        radarr_keys = _arr_instance_keys_for_type(session, "radarr")
        sonarr_keys = _arr_instance_keys_for_type(session, "sonarr")

        def _legacy_mode(key: str, default: str = "both") -> str:
            row = _get_row(session, key)
            if row is None or row.value is None or str(row.value).strip() == "":
                return default
            return str(row.value).strip()

        def _legacy_bool(key: str, *, default: bool) -> bool:
            row = _get_row(session, key)
            if row is None or row.value is None or str(row.value).strip() == "":
                return default
            try:
                return _coerce_bool(row.value)
            except ValueError:
                return default

        def _clean_keys(items: list[str], allowed: set[str]) -> list[str]:
            out: list[str] = []
            seen: set[str] = set()
            for item in items:
                key = str(item or "").strip().lower()
                if not key or key not in allowed or key in seen:
                    continue
                seen.add(key)
                out.append(key)
            return out

        def _rename_key(old_key: str, new_key: str) -> None:
            old_row = _get_row(session, old_key)
            if old_row is None:
                return
            new_row = _get_row(session, new_key)
            if new_row is None:
                old_row.key = new_key
                session.add(old_row)
                wrote.append(f"{old_key}->{new_key}")
                return
            session.delete(old_row)
            wrote.append(f"drop:{old_key}")

        def _seed_list(key: str, items: list[str], allowed: set[str]) -> None:
            if _get_row(session, key) is not None:
                return
            cleaned = _clean_keys(items, allowed)
            _upsert_playback_dest_list(session, key, json.dumps(cleaned))
            wrote.append(key)

        def _seed_or_repair_fallback(key: str, items: list[str], allowed: set[str], *, repair: bool) -> None:
            cleaned = _clean_keys(items, allowed)
            row = _get_row(session, key)
            if row is None:
                _upsert_playback_dest_list(session, key, json.dumps(cleaned))
                wrote.append(key)
                return
            if not repair:
                return
            current = _parse_string_list_value(row.value, default=[])
            if current:
                return
            # Prior migration wrote [] while fallback was still enabled; restore once.
            if cleaned:
                _upsert_playback_dest_list(session, key, json.dumps(cleaned))
                wrote.append(key)

        # Pre-release rename: IF_NEEDED list keys → FALLBACK (no public release yet).
        for old_key, new_key in _PLAY_ACTIONS_FALLBACK_KEY_RENAMES:
            _rename_key(old_key, new_key)
        legacy_marker = _get_row(session, _PLAY_ACTIONS_FALLBACK_MARKER_LEGACY)
        if legacy_marker is not None and _get_row(session, _PLAY_ACTIONS_FALLBACK_MARKER) is None:
            legacy_marker.key = _PLAY_ACTIONS_FALLBACK_MARKER
            session.add(legacy_marker)
            wrote.append(f"{_PLAY_ACTIONS_FALLBACK_MARKER_LEGACY}->{_PLAY_ACTIONS_FALLBACK_MARKER}")
        elif legacy_marker is not None:
            session.delete(legacy_marker)
            wrote.append(f"drop:{_PLAY_ACTIONS_FALLBACK_MARKER_LEGACY}")

        movie_also_row = _get_row(session, "MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES")
        tv_also_row = _get_row(session, "TV_PLAY_PLACEHOLDER_ALSO_INSTANCES")
        movie_from_also = _parse_string_list_value(movie_also_row.value if movie_also_row else None, default=[])
        tv_from_also = _parse_string_list_value(tv_also_row.value if tv_also_row else None, default=[])
        movie_from_mode = _also_keys_from_legacy_mode(_legacy_mode("MOVIE_PLACEHOLDER_SEARCH_MODE"), radarr_keys)
        tv_from_mode = _also_keys_from_legacy_mode(_legacy_mode("TV_PLACEHOLDER_SEARCH_MODE"), sonarr_keys)
        # Match runtime default (True) when the row was never saved.
        fallback_enabled = _legacy_bool("ENABLE_PLAYBACK_FALLBACK_SEARCH", default=True)
        fallback_movie = list(radarr_keys) if fallback_enabled else []
        fallback_tv = list(sonarr_keys) if fallback_enabled else []
        repair_fallback = _get_row(session, _PLAY_ACTIONS_FALLBACK_MARKER) is None

        # Prefer prior ALSO list when present; otherwise legacy search mode.
        _seed_list(
            "MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES",
            movie_from_also or movie_from_mode,
            set(radarr_keys),
        )
        _seed_list(
            "TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES",
            tv_from_also or tv_from_mode,
            set(sonarr_keys),
        )
        _seed_or_repair_fallback(
            "MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES",
            fallback_movie,
            set(radarr_keys),
            repair=repair_fallback,
        )
        _seed_or_repair_fallback(
            "TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES",
            fallback_tv,
            set(sonarr_keys),
            repair=repair_fallback,
        )
        _seed_list("MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES", movie_from_mode, set(radarr_keys))
        _seed_list("TV_PLAY_PLACEHOLDER_ALSO_INSTANCES", tv_from_mode, set(sonarr_keys))
        # Real movie play was historically a noop; keep Real · Always empty (do not use
        # MOVIE_PLAYBACK_INSTANCE_MODE, which was for ambiguous/placeholder-style routing).
        _seed_list("MOVIE_PLAY_REAL_ALSO_INSTANCES", [], set(radarr_keys))
        # One-shot undo for pre-release seeds that copied MOVIE_PLAYBACK_INSTANCE_MODE.
        movie_real_noop_marker = "PLAY_ACTIONS_MOVIE_REAL_NOOP_V1"
        if _get_row(session, movie_real_noop_marker) is None:
            real_row = _get_row(session, "MOVIE_PLAY_REAL_ALSO_INSTANCES")
            if real_row is not None:
                current = _clean_keys(
                    _parse_string_list_value(real_row.value, default=[]),
                    set(radarr_keys),
                )
                mode_keys = _clean_keys(
                    _also_keys_from_legacy_mode(_legacy_mode("MOVIE_PLAYBACK_INSTANCE_MODE"), radarr_keys),
                    set(radarr_keys),
                )
                if current and set(current) == set(mode_keys):
                    _upsert_playback_dest_list(session, "MOVIE_PLAY_REAL_ALSO_INSTANCES", "[]")
                    wrote.append("MOVIE_PLAY_REAL_ALSO_INSTANCES")
            _upsert_playback_dest_list(session, movie_real_noop_marker, "1")
            wrote.append(movie_real_noop_marker)
        cross_row = _get_row(session, "TV_CROSS_INSTANCE_LOOKAHEAD")
        if cross_row is not None:
            tv_real_keys = _keys_from_legacy_cross_instance(cross_row.value, sonarr_keys)
        else:
            tv_real_keys = _also_keys_from_legacy_mode(
                _legacy_mode("TV_PLAYBACK_INSTANCE_MODE"),
                sonarr_keys,
            )
        _seed_list("TV_PLAY_REAL_ALSO_INSTANCES", tv_real_keys, set(sonarr_keys))

        if repair_fallback and _get_row(session, _PLAY_ACTIONS_FALLBACK_MARKER) is None:
            _upsert_playback_dest_list(session, _PLAY_ACTIONS_FALLBACK_MARKER, "1")
            wrote.append(_PLAY_ACTIONS_FALLBACK_MARKER)

        if wrote:
            session.commit()
            logger.info(
                "Migrated Play Actions also-instance lists from legacy modes",
                extra={"emoji_type": "update", "keys": wrote},
            )
        return {"ok": True, "wrote": wrote}
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"Play Actions also-instance migration failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "wrote": wrote, "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def _upsert_bool_config(session, key: str, value: bool) -> None:
    meta = SETTINGS_SCHEMA.get(key) or {}
    stored = bool(value)
    row = _get_row(session, key)
    if not row:
        session.add(
            AppConfig(
                key=key,
                value=stored,
                value_type=str(meta.get("type") or "bool"),
                restart_required=bool(meta.get("restart_required", False)),
                description=str(meta.get("description") or ""),
            )
        )
    else:
        row.value = stored
        row.value_type = str(meta.get("type") or row.value_type or "bool")
        session.add(row)


def _upsert_string_config(session, key: str, value: str) -> None:
    meta = SETTINGS_SCHEMA.get(key) or {}
    stored = str(value or "")
    row = _get_row(session, key)
    if not row:
        session.add(
            AppConfig(
                key=key,
                value=stored,
                value_type=str(meta.get("type") or "choice"),
                description=str(meta.get("description") or ""),
            )
        )
    else:
        row.value = stored
        row.value_type = str(meta.get("type") or row.value_type or "choice")
        session.add(row)


def migrate_watchlist_arr_targets_from_legacy(session=None) -> dict[str, Any]:
    """Seed WATCHLIST_*_TARGETS_JSON from the legacy single-instance keys when empty."""
    owns_session = session is None
    session = session or get_session()
    wrote: list[str] = []

    def _legacy_int(key: str) -> int:
        row = _get_row(session, key)
        if row is None or row.value is None or str(row.value).strip() == "":
            return 0
        try:
            return max(0, int(row.value))
        except (TypeError, ValueError):
            return 0

    def _legacy_str(key: str) -> str:
        row = _get_row(session, key)
        if row is None or row.value is None:
            return ""
        return str(row.value).strip()

    def _targets_nonempty(key: str) -> bool:
        row = _get_row(session, key)
        if row is None or row.value is None:
            return False
        raw = str(row.value).strip()
        if not raw or raw == "[]":
            return False
        try:
            data = json.loads(raw)
        except Exception:
            return False
        return isinstance(data, list) and len(data) > 0

    def _seed(json_key: str, instance_key: str, profile_key: str, root_key: str) -> None:
        if _targets_nonempty(json_key):
            return
        ik = _legacy_str(instance_key)
        if not ik:
            return
        payload = [
            {
                "instance_key": ik,
                "quality_profile_id": _legacy_int(profile_key),
                "root_folder_path": _legacy_str(root_key),
            }
        ]
        _upsert_string_config(session, json_key, json.dumps(payload))
        _set_runtime_value(json_key, json.dumps(payload))
        wrote.append(json_key)

    try:
        _seed(
            "WATCHLIST_RADARR_TARGETS_JSON",
            "WATCHLIST_RADARR_INSTANCE_KEY",
            "WATCHLIST_RADARR_QUALITY_PROFILE_ID",
            "WATCHLIST_RADARR_ROOT_FOLDER",
        )
        _seed(
            "WATCHLIST_SONARR_TARGETS_JSON",
            "WATCHLIST_SONARR_INSTANCE_KEY",
            "WATCHLIST_SONARR_QUALITY_PROFILE_ID",
            "WATCHLIST_SONARR_ROOT_FOLDER",
        )
        if wrote:
            session.commit()
            logger.info(
                f"Migrated watchlist Arr targets from legacy keys: {wrote}",
                extra={"emoji_type": "info"},
            )
        return {"ok": True, "wrote": wrote}
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"Watchlist Arr targets migration failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "wrote": wrote, "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def migrate_poster_primary_source(session=None) -> dict[str, Any]:
    """Ensure POSTER_PRIMARY_SOURCE exists; migrate from legacy Fetch-from-TMDB bool."""
    owns_session = session is None
    session = session or get_session()
    wrote: list[str] = []
    try:
        row = _get_row(session, "POSTER_PRIMARY_SOURCE")
        if row is None or _is_blank(row.value):
            legacy = _get_row(session, "ENABLE_PREFERRED_POSTER_LANGUAGE")
            legacy_on = False
            if legacy is not None and legacy.value is not None:
                legacy_on = str(legacy.value).strip().lower() in {"1", "true", "yes", "on"}
            primary = "tmdb" if legacy_on else "arr"
            _upsert_string_config(session, "POSTER_PRIMARY_SOURCE", primary)
            wrote.append("POSTER_PRIMARY_SOURCE")

        primary_row = _get_row(session, "POSTER_PRIMARY_SOURCE")
        primary_val = str(getattr(primary_row, "value", None) or "arr").strip().lower()
        if primary_val not in {"arr", "tmdb", "player"}:
            primary_val = "arr"
            _upsert_string_config(session, "POSTER_PRIMARY_SOURCE", primary_val)
            wrote.append("POSTER_PRIMARY_SOURCE")

        sync_bool = primary_val == "tmdb"
        enable_row = _get_row(session, "ENABLE_PREFERRED_POSTER_LANGUAGE")
        enable_on = (
            str(enable_row.value).strip().lower() in {"1", "true", "yes", "on"}
            if enable_row is not None and enable_row.value is not None
            else False
        )
        if enable_on != sync_bool:
            _upsert_bool_config(session, "ENABLE_PREFERRED_POSTER_LANGUAGE", sync_bool)
            wrote.append("ENABLE_PREFERRED_POSTER_LANGUAGE")

        if wrote:
            session.commit()
        return {"ok": True, "wrote": wrote}
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"Poster primary source migration failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "wrote": wrote, "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def migrate_poster_overlay_layers(session=None) -> dict[str, Any]:
    """Map legacy exclusive overlay mode (+ New Ep. toggle) onto layered settings."""
    owns_session = session is None
    session = session or get_session()
    wrote: list[str] = []
    try:
        layer_keys = (
            "PLACEHOLDER_POSTER_GRAYSCALE",
            "PLACEHOLDER_POSTER_BADGE",
            "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER",
        )
        existing_layers = (
            session.query(AppConfig.key)
            .filter(AppConfig.key.in_(layer_keys))
            .all()
        )
        has_layers = bool(existing_layers)

        def _bool_row(key: str) -> bool:
            row = _get_row(session, key)
            if row is None or row.value is None:
                return False
            return str(row.value).strip().lower() in {"1", "true", "yes", "on"}

        if not has_layers:
            mode_row = session.query(AppConfig).filter(AppConfig.key == "PLACEHOLDER_POSTER_OVERLAY_MODE").first()
            mode = str(getattr(mode_row, "value", None) or "off").strip().lower()
            gs = mode == "grayscale"
            badge = mode == "corner_logo"
            ph = mode == "top_banner"
            _upsert_bool_config(session, "PLACEHOLDER_POSTER_GRAYSCALE", gs)
            _upsert_bool_config(session, "PLACEHOLDER_POSTER_BADGE", badge)
            _upsert_bool_config(session, "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER", ph)
            if badge and _get_row(session, "PLACEHOLDER_POSTER_BADGE_POSITION") is None:
                _upsert_string_config(session, "PLACEHOLDER_POSTER_BADGE_POSITION", "bottom_right")
            wrote.extend(layer_keys)

        # Fold legacy New Ep. into Coming Soon.
        if _bool_row("PLACEHOLDER_POSTER_SERIES_NEW_EP_BANNER") and not _bool_row(
            "PLACEHOLDER_POSTER_COMING_SOON_BANNER"
        ):
            _upsert_bool_config(session, "PLACEHOLDER_POSTER_COMING_SOON_BANNER", True)
            wrote.append("PLACEHOLDER_POSTER_COMING_SOON_BANNER")

        if wrote:
            session.commit()
            logger.info(
                f"Poster overlay layers migration wrote: {', '.join(wrote)}",
                extra={"emoji_type": "info"},
            )
        return {"ok": True, "wrote": wrote, "migrated_from_mode": not has_layers}
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"Poster overlay layers migration failed: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "wrote": wrote, "error": str(exc)}
    finally:
        if owns_session:
            session.close()


def apply_persisted_settings(session=None) -> dict[str, Any]:
    owns_session = session is None
    session = session or get_session()
    applied: list[str] = []
    try:
        # Own sessions so delete/rewrite commits do not share the read session below.
        migrate_legacy_library_4k_folders()
        migrate_arr_instances_drop_role_is_4k()
        # Apply path/dest settings before playback dest-list migration so "all dests"
        # is not empty when LIBRARY_ROOT / folders / map already exist in the DB.
        _preload_library_path_settings_for_migration(session)
        _apply_runtime_library_defaults()
        migrate_playback_future_search_suppress_default()
        migrate_playback_filters_to_dest_lists()
        migrate_play_also_instances_from_legacy()
        migrate_poster_overlay_layers()
        migrate_poster_primary_source(session)
        migrate_watchlist_arr_targets_from_legacy()
        try:
            from services.task_schedule import migrate_interval_hours_to_schedules

            migrate_interval_hours_to_schedules(session)
        except Exception as exc:
            logger.warning(
                f"Task schedule migration failed: {exc}",
                extra={"emoji_type": "warning"},
            )
        rows = session.query(AppConfig).filter(AppConfig.key.in_(tuple(SETTINGS_SCHEMA.keys()))).all()
        for row in rows:
            if row.key not in SETTINGS_SCHEMA:
                continue
            _set_runtime_value(row.key, row.value)
            applied.append(row.key)
        _apply_runtime_library_defaults()
        _set_runtime_value("PLACEHOLDER_CREATE_NFO", True)
        return {"applied": applied, "count": len(applied)}
    finally:
        if owns_session:
            session.close()


def _preload_library_path_settings_for_migration(session) -> None:
    """Load dest-related keys into runtime settings before dest-list migration."""
    path_keys = (
        "LIBRARY_ROOT",
        "MOVIE_LIBRARY_FOLDER",
        "TV_LIBRARY_FOLDER",
        "LIBRARY_DESTINATION_MAP_JSON",
    )
    for key in path_keys:
        row = _get_row(session, key)
        if row is not None and not _is_blank(row.value):
            _set_runtime_value(key, row.value)


def get_onboarding_status(session=None) -> dict[str, Any]:
    from services.startup_gate import startup_sync_complete

    owns_session = session is None
    session = session or get_session()
    try:
        setup_row = _get_row(session, SETUP_COMPLETED_KEY)
        configured_count = session.query(func.count(AppConfig.id)).filter(
            AppConfig.key.in_(tuple(SETTINGS_SCHEMA.keys()))
        ).scalar() or 0
        return {
            "setup_complete": bool(setup_row and setup_row.value),
            "setup_completed_at": setup_row.value if setup_row else None,
            "configured_settings": configured_count,
            "available_settings": len(SETTINGS_SCHEMA),
            "startup_sync_complete": startup_sync_complete.is_set(),
        }
    finally:
        if owns_session:
            session.close()


def get_settings_payload(session=None) -> dict[str, Any]:
    owns_session = session is None
    session = session or get_session()
    try:
        grouped: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
        for key, meta in SETTINGS_SCHEMA.items():
            grouped.setdefault(meta["section"], [])
            row = _get_row(session, key)
            effective_value = getattr(settings, key, row.value if row else None)
            # Settings.ARR_INSTANCES_JSON defaults to "" so getattr never falls back to the DB
            # row. Prefer a persisted value so a restart cannot look like a disconnect.
            if key == "ARR_INSTANCES_JSON" and row is not None and not _is_blank(row.value):
                effective_value = row.value
            if key in {"RADARR_SHARED_PLACEHOLDER_CLEANUP", "SONARR_SHARED_PLACEHOLDER_CLEANUP"}:
                if _is_blank(effective_value):
                    legacy_row = _get_row(session, "MULTI_INSTANCE_SHARED_PLACEHOLDER_CLEANUP")
                    if legacy_row and not _is_blank(legacy_row.value):
                        effective_value = legacy_row.value
            if key == "PLACEHOLDER_STATUS_PROJECTION_MODE":
                ev = str(effective_value or "both").strip().lower()
                if ev == "off" or ev not in {"summary", "title", "both"}:
                    effective_value = "both"
            if meta["type"] == "string_list":
                default_list = meta.get("default")
                defaults = list(default_list) if isinstance(default_list, list) else []
                if _is_blank(effective_value) and not row:
                    effective_value = defaults
                else:
                    effective_value = _parse_string_list_value(effective_value, default=defaults)
            if meta["type"] == "task_schedule":
                from services.task_schedule import default_schedule_for_task, normalize_schedule

                task = str(meta.get("default_task") or "").strip() or None
                try:
                    if isinstance(effective_value, dict) and effective_value:
                        effective_value = normalize_schedule(effective_value, default_task=task)
                    elif task:
                        effective_value = default_schedule_for_task(task)
                    else:
                        effective_value = normalize_schedule({"enabled": False})
                except ValueError:
                    effective_value = (
                        default_schedule_for_task(task) if task else normalize_schedule({"enabled": False})
                    )
            if _is_blank(effective_value):
                pass
            saved_value_out = None if bool(meta.get("secret", False)) else (row.value if row else None)
            if key == "PLACEHOLDER_STATUS_PROJECTION_MODE" and saved_value_out is not None:
                sv = str(saved_value_out).strip().lower()
                if sv == "off" or sv not in {"summary", "title", "both"}:
                    saved_value_out = "both"
            if meta["type"] == "string_list" and saved_value_out is not None:
                saved_value_out = _parse_string_list_value(saved_value_out, default=[])
            entry: dict[str, Any] = {
                "key": key,
                "section": meta["section"],
                "label": meta["label"],
                "description": meta["description"],
                "type": meta["type"],
                "required": bool(meta.get("required", False)),
                "secret": bool(meta.get("secret", False)),
                "restart_required": bool(meta.get("restart_required", False)),
                "value": "" if bool(meta.get("secret", False)) else effective_value,
                "saved_value": saved_value_out,
                "has_saved_value": bool((row and row.value not in (None, ""))),
            }
            if meta["type"] == "choice":
                entry["options"] = list(meta.get("options") or [])
            if meta["type"] == "string_list" and isinstance(meta.get("default"), list):
                entry["default"] = list(meta["default"])
            if meta.get("depends_on"):
                entry["depends_on"] = str(meta["depends_on"])
            if meta.get("disabled_when"):
                entry["disabled_when"] = str(meta["disabled_when"])
            if meta.get("invert_bool"):
                entry["invert_bool"] = True
            if meta.get("nested"):
                entry["nested"] = True
            if meta.get("playback_dest_filter"):
                entry["playback_dest_filter"] = True
            if "min" in meta:
                entry["min"] = int(meta["min"])
            if "max" in meta:
                entry["max"] = int(meta["max"])
            if key == "ARR_INSTANCES_JSON":
                redacted_value, any_saved = _redact_arr_instances_json_for_payload(effective_value)
                entry["value"] = redacted_value
                entry["saved_value"] = None
                entry["has_saved_value"] = any_saved or bool((row and row.value not in (None, "")))
            grouped[meta["section"]].append(entry)

        from services.app_timezone import app_timezone_name
        from services.auth import ensure_webhook_api_key
        from services.library_destinations import selectable_playback_dests

        return {
            "status": get_onboarding_status(session=session),
            "timezone": app_timezone_name(),
            "sections": [{"name": name, "fields": fields} for name, fields in grouped.items()],
            # Own session: do not commit the settings-read transaction.
            "webhook_api_key": ensure_webhook_api_key(),
            "playback_dest_options": selectable_playback_dests(),
        }
    finally:
        if owns_session:
            session.close()


def save_settings(
    values: dict[str, Any],
    session=None,
    partial: bool = False,
    context: dict[str, Any] | None = None,
    *,
    apply_scope: str | None = None,
) -> dict[str, Any]:
    owns_session = session is None
    session = session or get_session()
    errors: dict[str, str] = {}
    validated: dict[str, Any] = {}
    created_paths: list[str] = []
    derived_library_paths: list[str] = []
    specials_before: bool | None = None
    specials_after: bool | None = None
    arr_transplant_movie_ids: list[int] = []
    arr_transplant_episode_ids: list[int] = []
    arr_instances_previous_json: str | None = None
    arr_rewrite_prev: str | None = None
    arr_rewrite_incoming: str | None = None
    arr_rewrite_merged: str | None = None
    try:
        for key, raw_value in values.items():
            if key not in SETTINGS_SCHEMA:
                if key in REMOVED_SETTINGS_KEYS_IGNORED_ON_SAVE:
                    continue
                errors[key] = "unknown setting"
                continue
            try:
                meta = SETTINGS_SCHEMA[key]
                existing_row = _get_row(session, key)
                if bool(meta.get("secret", False)) and _is_blank(raw_value) and existing_row:
                    validated[key] = existing_row.value
                elif bool(meta.get("secret", False)) and _is_blank(raw_value):
                    runtime_value = getattr(settings, key, None)
                    if runtime_value not in (None, ""):
                        validated[key] = runtime_value
                    else:
                        validated[key] = _validate_value(key, raw_value)
                elif key in {"PLEX_MOVIE_SECTION_ID", "PLEX_TV_SECTION_ID"} and _is_blank(raw_value):
                    validated[key] = None
                elif key in {
                    "JELLYFIN_MOVIE_LIBRARY_ID",
                    "JELLYFIN_TV_LIBRARY_ID",
                    "EMBY_MOVIE_LIBRARY_ID",
                    "EMBY_TV_LIBRARY_ID",
                } and _is_blank(raw_value):
                    validated[key] = None
                else:
                    validated[key] = _validate_value(key, raw_value)
            except Exception as exc:
                errors[key] = str(exc)

        if "POSTER_PRIMARY_SOURCE" in validated:
            primary = str(validated.get("POSTER_PRIMARY_SOURCE") or "arr").strip().lower()
            if primary not in {"arr", "tmdb", "player"}:
                errors["POSTER_PRIMARY_SOURCE"] = "must be one of: arr, tmdb, player"
            else:
                validated["POSTER_PRIMARY_SOURCE"] = primary
                validated["ENABLE_PREFERRED_POSTER_LANGUAGE"] = primary == "tmdb"

        # Default destinations: derive movie/tv folders from LIBRARY_ROOT.
        if "LIBRARY_ROOT" in validated:
            root = str(validated.get("LIBRARY_ROOT") or "").strip()
            if root:
                dir_mode = _parse_octal_mode(validated.get("PLACEHOLDER_DIR_MODE", getattr(settings, "PLACEHOLDER_DIR_MODE", "777")), 0o777)
                movie_path = os.path.join(root, "movies")
                tv_path = os.path.join(root, "tv")
                created_paths = _ensure_library_root_folders(root, dir_mode)
                derived_library_paths = [movie_path, tv_path]
                _set_runtime_value("MOVIE_LIBRARY_FOLDER", movie_path)
                _set_runtime_value("TV_LIBRARY_FOLDER", tv_path)

        def _validate_watchlist_targets_payload(json_key: str, raw: Any) -> str | None:
            text = str(raw or "").strip()
            if not text or text == "[]":
                return None
            try:
                data = json.loads(text)
            except Exception:
                return "must be a JSON array"
            if not isinstance(data, list):
                return "must be a JSON array"
            for item in data:
                if not isinstance(item, dict):
                    return "each target must be an object"
                key = str(item.get("instance_key") or "").strip()
                if not key:
                    return "each target needs instance_key"
                try:
                    qp = int(item.get("quality_profile_id") or 0)
                except (TypeError, ValueError):
                    qp = 0
                root = str(item.get("root_folder_path") or item.get("root_folder") or "").strip()
                if qp <= 0:
                    return f"quality profile is required for {key}"
                if not root:
                    return f"root folder is required for {key}"
            return None

        for targets_key in ("WATCHLIST_RADARR_TARGETS_JSON", "WATCHLIST_SONARR_TARGETS_JSON"):
            if targets_key not in validated:
                continue
            targets_err = _validate_watchlist_targets_payload(targets_key, validated.get(targets_key))
            if targets_err:
                errors[targets_key] = targets_err

        enable_plex = bool(validated.get("ENABLE_PLEX", getattr(settings, "ENABLE_PLEX", False)))
        if enable_plex:
            plex_required = {
                "PLEX_URL": "is required when Plex is enabled",
                "PLEX_TOKEN": "is required when Plex is enabled",
            }
            # Library pickers live on Folders (paths). Players + Sign in with Plex only
            # persist connection details first; require section IDs once that step (or a
            # full save) collects them.
            ctx = context if isinstance(context, dict) else {}
            step_key = str(ctx.get("stepKey") or "").strip().lower()
            touching_sections = any(
                key in values for key in ("PLEX_MOVIE_SECTION_ID", "PLEX_TV_SECTION_ID")
            )
            require_plex_sections = (not partial) or touching_sections or step_key == "paths"
            if require_plex_sections:
                plex_required["PLEX_MOVIE_SECTION_ID"] = "is required when Plex is enabled"
                plex_required["PLEX_TV_SECTION_ID"] = "is required when Plex is enabled"
            for required_key, message in plex_required.items():
                value = validated.get(required_key, getattr(settings, required_key, None))
                if _is_blank(value):
                    errors[required_key] = message

            for section_key in ("PLEX_MOVIE_SECTION_ID", "PLEX_TV_SECTION_ID"):
                value = validated.get(section_key, getattr(settings, section_key, None))
                if _is_blank(value):
                    continue
                try:
                    if int(value) <= 0:
                        errors[section_key] = "must be a positive integer"
                except Exception:
                    errors[section_key] = "must be a positive integer"

        enable_jellyfin = bool(validated.get("ENABLE_JELLYFIN", getattr(settings, "ENABLE_JELLYFIN", False)))
        if enable_jellyfin:
            jf_required = {
                "JELLYFIN_URL": "is required when Jellyfin is enabled",
                "JELLYFIN_TOKEN": "is required when Jellyfin is enabled",
            }
            ctx = context if isinstance(context, dict) else {}
            step_key = str(ctx.get("stepKey") or "").strip().lower()
            touching_jf_libraries = any(
                not _is_blank(values.get(key))
                for key in ("JELLYFIN_MOVIE_LIBRARY_ID", "JELLYFIN_TV_LIBRARY_ID")
                if key in values
            )
            require_jf_libraries = step_key == "paths" or touching_jf_libraries
            if require_jf_libraries:
                jf_required["JELLYFIN_MOVIE_LIBRARY_ID"] = "is required when Jellyfin is enabled"
                jf_required["JELLYFIN_TV_LIBRARY_ID"] = "is required when Jellyfin is enabled"
            for required_key, message in jf_required.items():
                value = validated.get(required_key, getattr(settings, required_key, None))
                if _is_blank(value):
                    errors[required_key] = message

        enable_emby = bool(validated.get("ENABLE_EMBY", getattr(settings, "ENABLE_EMBY", False)))
        if enable_emby:
            emby_required = {
                "EMBY_URL": "is required when Emby is enabled",
                "EMBY_TOKEN": "is required when Emby is enabled",
            }
            ctx = context if isinstance(context, dict) else {}
            step_key = str(ctx.get("stepKey") or "").strip().lower()
            touching_emby_libraries = any(
                not _is_blank(values.get(key))
                for key in ("EMBY_MOVIE_LIBRARY_ID", "EMBY_TV_LIBRARY_ID")
                if key in values
            )
            require_emby_libraries = step_key == "paths" or touching_emby_libraries
            if require_emby_libraries:
                emby_required["EMBY_MOVIE_LIBRARY_ID"] = "is required when Emby is enabled"
                emby_required["EMBY_TV_LIBRARY_ID"] = "is required when Emby is enabled"
            for required_key, message in emby_required.items():
                value = validated.get(required_key, getattr(settings, required_key, None))
                if _is_blank(value):
                    errors[required_key] = message

        def _setting_value_changed(key: str) -> bool:
            """Compare with normalized types so bool false is not treated as blank."""
            prev_row = _get_row(session, key)
            prev_raw = None if not prev_row else prev_row.value
            return _normalized_stored_setting_value(key, prev_raw) != _normalized_stored_setting_value(
                key, validated.get(key)
            )

        nfo_backfill_keys_changed: list[str] = []
        for key in NFO_BACKFILL_SETTING_KEYS:
            if key not in validated:
                continue
            if _setting_value_changed(key):
                nfo_backfill_keys_changed.append(key)

        art_backfill_keys_changed: list[str] = []
        for key in ART_BACKFILL_SETTING_KEYS:
            if key not in validated:
                continue
            if _setting_value_changed(key):
                art_backfill_keys_changed.append(key)

        destination_rematerialize_keys_changed: list[str] = []
        for key in DESTINATION_REMATERIALIZE_SETTING_KEYS:
            if key not in validated:
                continue
            if _setting_value_changed(key):
                destination_rematerialize_keys_changed.append(key)

        tv_density_rematerialize_keys_changed: list[str] = []
        for key in TV_DENSITY_REMATERIALIZE_SETTING_KEYS:
            if key not in validated:
                continue
            if _setting_value_changed(key):
                tv_density_rematerialize_keys_changed.append(key)

        calendar_lifecycle_rematerialize_keys_changed: list[str] = []
        for key in CALENDAR_LIFECYCLE_REMATERIALIZE_SETTING_KEYS:
            if key not in validated:
                continue
            if _setting_value_changed(key):
                calendar_lifecycle_rematerialize_keys_changed.append(key)

        if "LIBRARY_DESTINATION_MAP_JSON" in validated:
            raw_map = str(validated.get("LIBRARY_DESTINATION_MAP_JSON") or "").strip()
            if raw_map:
                try:
                    from services.library_destinations import (
                        parse_library_destination_map,
                        validate_library_destination_map_unique,
                    )

                    # Round-trip normalize so invalid JSON fails loudly at save.
                    import json as _json

                    payload = _json.loads(raw_map)
                    if not isinstance(payload, list):
                        errors["LIBRARY_DESTINATION_MAP_JSON"] = "must be a JSON array"
                    else:
                        normalized_rows = parse_library_destination_map(raw_map)
                        dup_err = validate_library_destination_map_unique(normalized_rows)
                        if dup_err:
                            errors["LIBRARY_DESTINATION_MAP_JSON"] = dup_err
                        else:
                            validated["LIBRARY_DESTINATION_MAP_JSON"] = _json.dumps(
                                normalized_rows,
                                separators=(",", ":"),
                            )
                except Exception as exc:
                    errors["LIBRARY_DESTINATION_MAP_JSON"] = f"invalid JSON: {exc}"

        if "MEDIA_SERVER_PATH_MAPPINGS_JSON" in validated:
            raw_maps = str(validated.get("MEDIA_SERVER_PATH_MAPPINGS_JSON") or "").strip()
            if raw_maps:
                try:
                    from services.media_path_mappings import (
                        parse_media_server_path_mappings,
                        validate_media_server_path_mappings,
                    )
                    import json as _json

                    payload = _json.loads(raw_maps)
                    if not isinstance(payload, list):
                        errors["MEDIA_SERVER_PATH_MAPPINGS_JSON"] = "must be a JSON array"
                    else:
                        map_err = validate_media_server_path_mappings(payload)
                        if map_err:
                            errors["MEDIA_SERVER_PATH_MAPPINGS_JSON"] = map_err
                        else:
                            normalized_maps = parse_media_server_path_mappings(raw_maps)
                            validated["MEDIA_SERVER_PATH_MAPPINGS_JSON"] = _json.dumps(
                                normalized_maps,
                                separators=(",", ":"),
                            )
                except Exception as exc:
                    errors["MEDIA_SERVER_PATH_MAPPINGS_JSON"] = f"invalid JSON: {exc}"
            else:
                validated["MEDIA_SERVER_PATH_MAPPINGS_JSON"] = ""

        if "ARR_INSTANCES_JSON" in validated:
            prev_row = _get_row(session, "ARR_INSTANCES_JSON")
            prev_raw = str(prev_row.value if prev_row and prev_row.value is not None else "") or ""
            arr_instances_previous_json = prev_raw
            incoming_raw = str(validated.get("ARR_INSTANCES_JSON") or "")
            merged = _merge_arr_instances_for_stable_webhooks(prev_raw, incoming_raw)
            # Soft guard: empty overwrite of a populated config is almost always a
            # client bug (redacted keys filtered out of form state). Keep the
            # previous value and log loudly. Intentional full clear is rare; users
            # can still clear by disconnecting slots then saving once this path is
            # revisited with an explicit clear flag if needed.
            try:
                prev_list = json.loads(prev_raw) if str(prev_raw or "").strip() else []
            except Exception:
                prev_list = []
            try:
                merged_list = json.loads(merged) if str(merged or "").strip() else []
            except Exception:
                merged_list = []
            if (
                isinstance(prev_list, list)
                and isinstance(merged_list, list)
                and len(prev_list) > 0
                and len(merged_list) == 0
            ):
                logger.error(
                    "Refusing accidental ARR_INSTANCES_JSON wipe (client sent empty list; "
                    f"keeping {len(prev_list)} previous instance(s))",
                    extra={"emoji_type": "error"},
                )
                validated["ARR_INSTANCES_JSON"] = prev_raw
            else:
                validated["ARR_INSTANCES_JSON"] = merged
                # Defer catalog transplants/renames until after validation succeeds so a
                # rejected save (for example over the instance limit) cannot leave the
                # catalog rewritten while ARR_INSTANCES_JSON stays unchanged.
                arr_rewrite_prev = prev_raw
                arr_rewrite_incoming = incoming_raw
                arr_rewrite_merged = merged

        arr_instances_json = str(validated.get("ARR_INSTANCES_JSON", getattr(settings, "ARR_INSTANCES_JSON", "")) or "").strip()
        arr_limit = max(1, int(getattr(settings, "ARR_MAX_INSTANCES_PER_TYPE", 4) or 4))
        allowed_instance_keys: dict[str, set[str]] = {"radarr": set(), "sonarr": set()}

        if arr_instances_json:
            try:
                payload = json.loads(arr_instances_json)
                if not isinstance(payload, list):
                    raise ValueError("must be a JSON array")
                counts: dict[str, int] = {"radarr": 0, "sonarr": 0}
                seen_keys: set[str] = set()
                seen_instance_ids: set[str] = set()
                reserved_tokens: set[str] = set()
                for index, item in enumerate(payload):
                    if not isinstance(item, dict):
                        raise ValueError(f"item {index + 1} must be an object")
                    arr_type = str(item.get("arr_type") or item.get("type") or "").strip().lower()
                    if arr_type not in {"radarr", "sonarr"}:
                        raise ValueError(f"item {index + 1} requires arr_type of 'radarr' or 'sonarr'")
                    instance_key = _normalize_instance_key(item.get("instance_key") or item.get("key") or item.get("name") or "")
                    if not instance_key:
                        raise ValueError(f"item {index + 1} requires instance_key (or key/name)")
                    if instance_key in _RESERVED_ARR_INSTANCE_KEYS:
                        raise ValueError(
                            f"item {index + 1} instance_key '{instance_key}' is reserved; "
                            "choose a different name (for example sonarr_4k or sonarr2)"
                        )
                    if instance_key in seen_keys:
                        raise ValueError(f"item {index + 1} has duplicate instance_key '{instance_key}'")
                    seen_keys.add(instance_key)
                    instance_id = str(item.get("instance_id") or "").strip().lower()
                    if not instance_id:
                        raise ValueError(f"item {index + 1} requires instance_id (stable webhook identity)")
                    if instance_id in seen_instance_ids:
                        raise ValueError(f"item {index + 1} has duplicate instance_id '{instance_id}'")
                    seen_instance_ids.add(instance_id)
                    tokens = [instance_key]
                    for a in item.get("instance_key_aliases") or []:
                        ak = _normalize_instance_key(a)
                        if ak:
                            if ak in _RESERVED_ARR_INSTANCE_KEYS:
                                raise ValueError(
                                    f"item {index + 1} alias '{ak}' is reserved; remove or rename the alias"
                                )
                            tokens.append(ak)
                    for t in tokens:
                        if t in reserved_tokens:
                            raise ValueError(
                                f"item {index + 1} instance_key or alias '{t}' conflicts with another instance row"
                            )
                        reserved_tokens.add(t)
                    url = str(item.get("url") or "").strip()
                    api_key = str(item.get("api_key") or item.get("apikey") or "").strip()
                    label = str(item.get("label") or instance_key or f"item {index + 1}").strip()
                    if not url:
                        raise ValueError(f"{label}: url is required")
                    # Blank api_key is allowed after merge when the client sent a redacted
                    # value and no prior secret exists (URL-only shell), or while the user is
                    # still pasting keys. Runtime configured_arr_instances skips unkeyed rows.
                    if not api_key:
                        logger.warning(
                            f"ARR_INSTANCES_JSON: '{label}' has no api_key after merge; "
                            "saving as inactive until a key is provided",
                            extra={"emoji_type": "warning"},
                        )
                    counts[arr_type] += 1
                    if counts[arr_type] > arr_limit:
                        raise ValueError(f"{arr_type} supports up to {arr_limit} instances per deployment")
                    allowed_instance_keys[arr_type].add(instance_key)
                    for a in item.get("instance_key_aliases") or []:
                        ak = _normalize_instance_key(a)
                        if ak:
                            allowed_instance_keys[arr_type].add(ak)
            except Exception as exc:
                errors["ARR_INSTANCES_JSON"] = str(exc)
        else:
            for item in getattr(settings, "configured_arr_instances", []) or []:
                arr_type = str(item.get("arr_type") or "").strip().lower()
                if arr_type not in {"radarr", "sonarr"}:
                    continue
                instance_key = _normalize_instance_key(item.get("instance_key") or "")
                if instance_key:
                    allowed_instance_keys[arr_type].add(instance_key)

        # Legacy JSON ranking fields removed: MOVIE_INSTANCE_RANKING and TV_INSTANCE_RANKING
        # Rankings are derived from configured ARR instances instead.

        if errors:
            logger.warning(
                f"Settings save rejected: partial={partial} context={context or {}} errors={errors}",
                extra={"emoji_type": "warning"},
            )
            return {"ok": False, "errors": errors}

        if arr_rewrite_merged is not None:
            # Release the request session before transplant/rename catalog work
            # (those helpers open their own short sessions).
            if owns_session:
                try:
                    session.rollback()
                except Exception:
                    pass
                session.close()
                session = None
            else:
                try:
                    session.commit()
                except Exception:
                    pass
            try:
                from services.source_of_truth.arr_instance_key_rewrite import (
                    apply_instance_key_renames,
                    prepare_url_transplants,
                )

                dest_for_rewrite = None
                if "LIBRARY_DESTINATION_MAP_JSON" in validated:
                    dest_for_rewrite = str(validated.get("LIBRARY_DESTINATION_MAP_JSON") or "")
                transplant_prep = prepare_url_transplants(
                    arr_rewrite_prev or "",
                    arr_rewrite_incoming or "",
                    destination_map_json=dest_for_rewrite,
                )
                arr_transplant_movie_ids = list(transplant_prep.get("movie_ids") or [])
                arr_transplant_episode_ids = list(transplant_prep.get("episode_ids") or [])
                rewritten_dest = transplant_prep.get("destination_map_json")
                if (
                    transplant_prep.get("ok")
                    and rewritten_dest is not None
                    and "LIBRARY_DESTINATION_MAP_JSON" in validated
                    and str(rewritten_dest) != str(validated.get("LIBRARY_DESTINATION_MAP_JSON") or "")
                ):
                    validated["LIBRARY_DESTINATION_MAP_JSON"] = rewritten_dest
                    dest_for_rewrite = str(rewritten_dest)
                rewrite = apply_instance_key_renames(
                    arr_rewrite_prev or "",
                    arr_rewrite_merged,
                    destination_map_json=dest_for_rewrite,
                )
                rewritten_dest = rewrite.get("destination_map_json")
                if (
                    rewrite.get("ok")
                    and rewritten_dest is not None
                    and "LIBRARY_DESTINATION_MAP_JSON" in validated
                    and str(rewritten_dest) != str(validated.get("LIBRARY_DESTINATION_MAP_JSON") or "")
                ):
                    validated["LIBRARY_DESTINATION_MAP_JSON"] = rewritten_dest
            except Exception as rewrite_exc:
                logger.error(
                    f"ARR instance_key rename rewrite after settings save failed: {rewrite_exc}",
                    extra={"emoji_type": "error"},
                )
            if owns_session and session is None:
                session = get_session()

        restart_required_keys: list[str] = []
        saved_keys: list[str] = []
        schedule_keys = {
            "FULL_SYNC_SCHEDULE",
            "LITE_SYNC_SCHEDULE",
            "COLLECTIONS_SYNC_SCHEDULE",
            "OVERLAYS_SYNC_SCHEDULE",
            "CALENDAR_SYNC_SCHEDULE",
        }
        schedule_keys_changed: set[str] = set()
        watchlist_enable_changed = False
        if session is None:
            session = get_session()
        for key, value in validated.items():
            meta = SETTINGS_SCHEMA[key]
            row = _get_row(session, key)
            prev_value = row.value if row else None
            value_changed = _normalized_stored_setting_value(
                key, prev_value
            ) != _normalized_stored_setting_value(key, value)
            if key == "ENABLE_PLEX_WATCHLIST_SYNC" and value_changed:
                watchlist_enable_changed = True
            if key == "INCLUDE_SPECIALS":
                if row is not None:
                    specials_before = _coerce_bool(row.value)
                else:
                    specials_before = _coerce_bool(getattr(settings, "INCLUDE_SPECIALS", False))
                specials_after = _coerce_bool(value)
            if not row:
                row = AppConfig(
                    key=key,
                    value=value,
                    value_type=meta["type"],
                    restart_required=bool(meta.get("restart_required", False)),
                    description=meta["description"],
                )
                session.add(row)
            else:
                row.value = value
                row.value_type = meta["type"]
                row.restart_required = bool(meta.get("restart_required", False))
                row.description = meta["description"]
                session.add(row)
            _set_runtime_value(key, value)
            saved_keys.append(key)
            if key in schedule_keys and value_changed:
                schedule_keys_changed.add(key)
            if bool(meta.get("restart_required", False)) and value_changed:
                restart_required_keys.append(key)

        # Only mark onboarding as completed when this is not a partial save.
        if not partial:
            setup_row = _get_row(session, SETUP_COMPLETED_KEY)
            setup_value = datetime.now(timezone.utc).isoformat()
            if not setup_row:
                setup_row = AppConfig(
                    key=SETUP_COMPLETED_KEY,
                    value=setup_value,
                    value_type="string",
                    restart_required=False,
                    description="Marks completion of first-run settings setup.",
                )
                session.add(setup_row)
            else:
                setup_row.value = setup_value
                session.add(setup_row)

        session.commit()
        # Settings rows are persisted. Release before nested reconcile / poster /
        # placeholder-refresh work so those paths are not nested under this request.
        if owns_session:
            session.close()
            session = None
        path_keys_for_playback_migrate = {
            "LIBRARY_ROOT",
            "MOVIE_LIBRARY_FOLDER",
            "TV_LIBRARY_FOLDER",
            "LIBRARY_DESTINATION_MAP_JSON",
        }
        if path_keys_for_playback_migrate.intersection(saved_keys) or derived_library_paths:
            # Folders may have just appeared (play-first onboarding). Re-run so deferred
            # or empty-seed dest-list migration can seed search-monitored to all dests.
            try:
                migrate_playback_filters_to_dest_lists()
            except Exception as migrate_exc:
                logger.warning(
                    f"Playback dest-filter migrate after path settings save failed: {migrate_exc}",
                    extra={"emoji_type": "warning"},
                )
        plex_location_cache_keys = {
            "ENABLE_PLEX",
            "PLEX_URL",
            "PLEX_TOKEN",
            "PLEX_MOVIE_SECTION_ID",
            "PLEX_TV_SECTION_ID",
            "LIBRARY_ROOT",
        }
        if plex_location_cache_keys.intersection(saved_keys):
            try:
                from services.media_servers.plex import clear_plex_section_location_cache

                clear_plex_section_location_cache()
            except Exception:
                pass
        if specials_before is not None and specials_after is not None and specials_before != specials_after:
            try:
                from services.source_of_truth.lite_reconcile import mark_specials_backfill_pending

                mark_specials_backfill_pending(enabled=bool(specials_after))
                logger.info(
                    f"Settings change detected: INCLUDE_SPECIALS {specials_before} -> {specials_after}; "
                    f"specials_backfill_pending={bool(specials_after)}",
                    extra={"emoji_type": "info"},
                )
            except Exception as exc:
                logger.warning(
                    f"Failed to persist specials backfill marker after INCLUDE_SPECIALS change: {exc}",
                    extra={"emoji_type": "warning"},
                )
        arr_instance_reconcile: dict[str, Any] | None = None
        if not partial and "ARR_INSTANCES_JSON" in validated:
            try:
                from services.source_of_truth.arr_instance_reconcile import reconcile_after_arr_settings_save

                arr_instance_reconcile = reconcile_after_arr_settings_save(
                    str(validated.get("ARR_INSTANCES_JSON") or ""),
                    extra_movie_ids=arr_transplant_movie_ids,
                    extra_episode_ids=arr_transplant_episode_ids,
                    previous_arr_instances_json=arr_instances_previous_json,
                )
            except Exception as exc:
                logger.error(
                    f"ARR instance reconcile after settings save failed: {exc}",
                    extra={"emoji_type": "error"},
                )
        _set_runtime_value("PLACEHOLDER_CREATE_NFO", True)
        if schedule_keys_changed or watchlist_enable_changed:
            try:
                from services.source_of_truth.scheduler import refresh_all_schedules

                task_by_key = {
                    "FULL_SYNC_SCHEDULE": "full_sync",
                    "LITE_SYNC_SCHEDULE": "lite_sync",
                    "COLLECTIONS_SYNC_SCHEDULE": "collections_sync",
                    "OVERLAYS_SYNC_SCHEDULE": "overlays_sync",
                    "CALENDAR_SYNC_SCHEDULE": "calendar_sync",
                }
                # Rebuild jobs; clear persisted next-run only for schedules
                # whose JSON actually changed so the new cadence applies immediately.
                # Watchlist enable toggles the RSS loop (started from refresh_all_schedules).
                reset_keys = {
                    task_by_key[config_key]
                    for config_key in schedule_keys_changed
                    if config_key in task_by_key
                }
                refresh_all_schedules(reset_next_run_for=reset_keys)
                logger.info(
                    "Refreshed APScheduler jobs after schedule settings save "
                    f"(changed={sorted(schedule_keys_changed)}; "
                    f"watchlist_enable_changed={watchlist_enable_changed})",
                    extra={"emoji_type": "info"},
                )
            except Exception as exc:
                logger.warning(
                    f"Failed to refresh schedules after settings save: {exc}",
                    extra={"emoji_type": "warning"},
                )
        backfill_summary: dict[str, Any] | None = None
        art_backfill_summary: dict[str, Any] | None = None
        language_poster_cleanup_needed = bool(
            {
                "POSTER_PRIMARY_SOURCE",
                "ENABLE_PREFERRED_POSTER_LANGUAGE",
                "PREFERRED_POSTER_LANGUAGE",
                "PREFER_ORIGINAL_POSTER_LANGUAGE",
            }.intersection(art_backfill_keys_changed)
        )
        if language_poster_cleanup_needed and apply_scope != "now":
            # Apply now defers this with the enqueue work so the save response stays fast.
            try:
                from services.postgres.db import session_scope
                from services.poster_language import clear_stale_localized_posters

                with session_scope() as cleanup_session:
                    clear_stale_localized_posters(cleanup_session)
                    cleanup_session.commit()
            except Exception as exc:
                logger.warning(
                    f"Failed to clear stale localized posters after language change: {exc}",
                    extra={"emoji_type": "warning"},
                )
        pending_art = False
        pending_metadata = False
        pending_art_scope = "all"
        if apply_scope == "now":
            # A prior "next full sync" save may still be waiting. Apply now should consume it
            # even when this save did not change overlay keys again.
            try:
                from services.source_of_truth.placeholder_refresh import get_pending_intent

                intent = get_pending_intent()
                pending_metadata = bool(intent.get("metadata") or intent.get("templates"))
                pending_art = bool(intent.get("art"))
                pending_art_scope = str(intent.get("art_scope") or "all").strip().lower() or "all"
            except Exception:
                pass

        if (
            nfo_backfill_keys_changed
            or art_backfill_keys_changed
            or (apply_scope == "now" and (pending_art or pending_metadata))
        ) and apply_scope:
            from services.source_of_truth.placeholder_refresh import execute_placeholder_refresh_apply_scope

            # Poster language must apply to existing placeholders too; never leave them on a stale language.
            language_keys_changed = bool(
                {
                    "POSTER_PRIMARY_SOURCE",
                    "ENABLE_PREFERRED_POSTER_LANGUAGE",
                    "PREFERRED_POSTER_LANGUAGE",
                    "PREFER_ORIGINAL_POSTER_LANGUAGE",
                }.intersection(art_backfill_keys_changed)
            )
            effective_scope = str(apply_scope)
            if language_keys_changed and effective_scope == "future":
                effective_scope = "next_full_sync"

            # Narrow Coming Soon toggle also refreshes series/season New Ep. posters.
            changed_art = set(art_backfill_keys_changed)
            art_scope = "all"
            if changed_art and changed_art <= NARROW_ART_BACKFILL_SETTING_KEYS:
                art_scope = "coming_soon_and_tv"
            elif not changed_art and pending_art and pending_art_scope in {
                "all",
                "coming_soon",
                "tv_new_ep",
                "coming_soon_and_tv",
            }:
                art_scope = pending_art_scope

            do_metadata = bool(nfo_backfill_keys_changed) or (effective_scope == "now" and pending_metadata)
            do_art = bool(art_backfill_keys_changed) or (effective_scope == "now" and pending_art)
            if effective_scope == "now":
                # Settings rows are already committed. Enqueue / determination can take a long time
                # on large libraries; run Apply now off the request so the UI can leave immediately.
                def _apply_now_placeholder_refresh(
                    *,
                    _art_scope: str = art_scope,
                    _do_metadata: bool = do_metadata,
                    _do_art: bool = do_art,
                    _do_lang: bool = language_keys_changed,
                    _meta_keys: list[str] = list(nfo_backfill_keys_changed),
                    _art_keys: list[str] = list(art_backfill_keys_changed),
                ) -> None:
                    if _do_lang:
                        try:
                            from services.postgres.db import session_scope
                            from services.poster_language import clear_stale_localized_posters

                            with session_scope() as cleanup_session:
                                clear_stale_localized_posters(cleanup_session)
                                cleanup_session.commit()
                        except Exception as cleanup_exc:
                            logger.warning(
                                f"Failed to clear stale localized posters after language change: {cleanup_exc}",
                                extra={"emoji_type": "warning"},
                            )
                    refresh_out = execute_placeholder_refresh_apply_scope(
                        apply_scope="now",
                        metadata=_do_metadata,
                        art=_do_art,
                        templates=False,
                        art_scope=_art_scope,
                        source="settings_save",
                        task_run_trigger="settings_change",
                    )
                    if _do_lang:
                        try:
                            from services.source_of_truth.poster_language_job import (
                                enqueue_poster_language_resolve_stale,
                            )

                            enqueue_poster_language_resolve_stale(source="settings_save:poster_language")
                        except Exception as lang_exc:
                            logger.warning(
                                f"Poster language resolve enqueue after settings save failed: {lang_exc}",
                                extra={"emoji_type": "warning"},
                            )
                    logger.info(
                        f"Placeholder refresh after settings save (deferred) scope=now "
                        f"metadata_keys={_meta_keys} art_keys={_art_keys} "
                        f"enqueued={bool(refresh_out.get('enqueued'))}",
                        extra={"emoji_type": "processing"},
                    )

                _defer_settings_post_save_work("placeholder-refresh", _apply_now_placeholder_refresh)
                deferred_summary = {
                    "ok": True,
                    "scope": "now",
                    "enqueued": True,
                    "deferred": True,
                    "pending": True,
                }
                if do_metadata:
                    backfill_summary = dict(deferred_summary)
                if do_art:
                    art_backfill_summary = dict(deferred_summary)
                logger.info(
                    f"Placeholder refresh after settings save deferred scope=now "
                    f"metadata_keys={nfo_backfill_keys_changed} art_keys={art_backfill_keys_changed}",
                    extra={"emoji_type": "processing"},
                )
            else:
                refresh_out = execute_placeholder_refresh_apply_scope(
                    apply_scope=effective_scope,
                    metadata=do_metadata,
                    art=do_art,
                    templates=False,
                    art_scope=art_scope,
                    source="settings_save",
                    task_run_trigger=None,
                )
                if isinstance(refresh_out.get("nfo_backfill"), dict):
                    backfill_summary = dict(refresh_out["nfo_backfill"])
                else:
                    backfill_summary = {
                        "ok": bool(refresh_out.get("ok", True)),
                        "scope": str(refresh_out.get("scope") or ""),
                        "enqueued": bool(refresh_out.get("enqueued")),
                    }
                if isinstance(refresh_out.get("art_backfill"), dict):
                    art_backfill_summary = dict(refresh_out["art_backfill"])
                else:
                    art_backfill_summary = {
                        "ok": bool(refresh_out.get("ok", True)),
                        "scope": str(refresh_out.get("scope") or ""),
                        "enqueued": bool(refresh_out.get("enqueued")),
                        "pending": bool(refresh_out.get("pending")),
                    }
                logger.info(
                    f"Placeholder refresh after settings save scope={effective_scope} "
                    f"metadata_keys={nfo_backfill_keys_changed} art_keys={art_backfill_keys_changed}",
                    extra={"emoji_type": "processing"},
                )

        destination_rematerialize_summary: dict[str, Any] | None = None
        if destination_rematerialize_keys_changed and apply_scope:
            effective_dest_scope = str(apply_scope)
            if effective_dest_scope == "future":
                effective_dest_scope = "next_full_sync"
            if effective_dest_scope == "now":
                def _apply_now_destination() -> None:
                    from services.library_destination_rematerialize import enqueue_destination_rematerialize

                    out = enqueue_destination_rematerialize(
                        source="settings_save:destination_map",
                        apply_now=True,
                    )
                    logger.info(
                        f"Destination rematerialize after settings save (deferred) scope=now "
                        f"keys={destination_rematerialize_keys_changed} out={out}",
                        extra={"emoji_type": "processing"},
                    )

                _defer_settings_post_save_work("destination-rematerialize", _apply_now_destination)
                destination_rematerialize_summary = {
                    "ok": True,
                    "scope": "now",
                    "enqueued": True,
                    "deferred": True,
                    "pending": True,
                }
            else:
                try:
                    from services.library_destination_rematerialize import enqueue_destination_rematerialize

                    destination_rematerialize_summary = enqueue_destination_rematerialize(
                        source="settings_save:destination_map",
                        apply_now=False,
                    )
                    logger.info(
                        f"Destination rematerialize after settings save scope={effective_dest_scope} "
                        f"keys={destination_rematerialize_keys_changed}",
                        extra={"emoji_type": "processing"},
                    )
                except Exception as dest_exc:
                    logger.warning(
                        f"Destination rematerialize after settings save failed: {dest_exc}",
                        extra={"emoji_type": "warning"},
                    )
                    destination_rematerialize_summary = {"ok": False, "error": str(dest_exc)}

        tv_density_rematerialize_summary: dict[str, Any] | None = None
        if tv_density_rematerialize_keys_changed and apply_scope:
            effective_density_scope = str(apply_scope)
            if effective_density_scope == "future":
                effective_density_scope = "next_full_sync"
            if effective_density_scope == "now":
                def _apply_now_density() -> None:
                    from services.source_of_truth.tv_density_rematerialize import (
                        execute_tv_density_rematerialize_apply_scope,
                    )

                    out = execute_tv_density_rematerialize_apply_scope(
                        "now",
                        source="settings_save:tv_density",
                    )
                    logger.info(
                        f"TV density rematerialize after settings save (deferred) scope=now "
                        f"keys={tv_density_rematerialize_keys_changed} out={out}",
                        extra={"emoji_type": "processing"},
                    )

                _defer_settings_post_save_work("tv-density-rematerialize", _apply_now_density)
                tv_density_rematerialize_summary = {
                    "ok": True,
                    "scope": "now",
                    "enqueued": True,
                    "deferred": True,
                    "pending": True,
                }
            else:
                try:
                    from services.source_of_truth.tv_density_rematerialize import (
                        execute_tv_density_rematerialize_apply_scope,
                    )

                    tv_density_rematerialize_summary = execute_tv_density_rematerialize_apply_scope(
                        effective_density_scope,
                        source="settings_save:tv_density",
                    )
                    logger.info(
                        f"TV density rematerialize after settings save scope={effective_density_scope} "
                        f"keys={tv_density_rematerialize_keys_changed}",
                        extra={"emoji_type": "processing"},
                    )
                except Exception as dens_exc:
                    logger.warning(
                        f"TV density rematerialize after settings save failed: {dens_exc}",
                        extra={"emoji_type": "warning"},
                    )
                    tv_density_rematerialize_summary = {"ok": False, "error": str(dens_exc)}

        calendar_lifecycle_rematerialize_summary: dict[str, Any] | None = None
        if calendar_lifecycle_rematerialize_keys_changed and apply_scope:
            effective_cal_scope = str(apply_scope)
            if effective_cal_scope == "future":
                effective_cal_scope = "next_full_sync"
            if effective_cal_scope == "now":
                def _apply_now_calendar_lifecycle() -> None:
                    from services.source_of_truth.calendar_lifecycle_rematerialize import (
                        execute_calendar_lifecycle_rematerialize_apply_scope,
                    )

                    out = execute_calendar_lifecycle_rematerialize_apply_scope(
                        "now",
                        source="settings_save:calendar_lifecycle",
                    )
                    logger.info(
                        f"Calendar lifecycle rematerialize after settings save (deferred) scope=now "
                        f"keys={calendar_lifecycle_rematerialize_keys_changed} out={out}",
                        extra={"emoji_type": "processing"},
                    )

                _defer_settings_post_save_work("calendar-lifecycle-rematerialize", _apply_now_calendar_lifecycle)
                calendar_lifecycle_rematerialize_summary = {
                    "ok": True,
                    "scope": "now",
                    "enqueued": True,
                    "deferred": True,
                    "pending": True,
                }
            else:
                try:
                    from services.source_of_truth.calendar_lifecycle_rematerialize import (
                        execute_calendar_lifecycle_rematerialize_apply_scope,
                    )

                    calendar_lifecycle_rematerialize_summary = execute_calendar_lifecycle_rematerialize_apply_scope(
                        effective_cal_scope,
                        source="settings_save:calendar_lifecycle",
                    )
                    logger.info(
                        f"Calendar lifecycle rematerialize after settings save scope={effective_cal_scope} "
                        f"keys={calendar_lifecycle_rematerialize_keys_changed}",
                        extra={"emoji_type": "processing"},
                    )
                except Exception as cal_exc:
                    logger.warning(
                        f"Calendar lifecycle rematerialize after settings save failed: {cal_exc}",
                        extra={"emoji_type": "warning"},
                    )
                    calendar_lifecycle_rematerialize_summary = {"ok": False, "error": str(cal_exc)}

        logger.info(
            "Settings saved"
            f" partial={partial}"
            f" context={context or {}}"
            f" saved_keys={saved_keys}"
            f" derived_library_paths={derived_library_paths}"
            f" created_paths={created_paths}",
            extra={"emoji_type": "update" if partial else "success"},
        )
        if session is None:
            session = get_session()
        return {
            "ok": True,
            "saved_keys": saved_keys,
            "restart_required_keys": restart_required_keys,
            "status": get_onboarding_status(session=session),
            "arr_instance_reconcile": arr_instance_reconcile,
            "nfo_backfill_keys_changed": nfo_backfill_keys_changed,
            "nfo_backfill": backfill_summary,
            "art_backfill_keys_changed": art_backfill_keys_changed,
            "art_backfill": art_backfill_summary,
            "destination_rematerialize_keys_changed": destination_rematerialize_keys_changed,
            "destination_rematerialize": destination_rematerialize_summary,
            "tv_density_rematerialize_keys_changed": tv_density_rematerialize_keys_changed,
            "tv_density_rematerialize": tv_density_rematerialize_summary,
            "calendar_lifecycle_rematerialize_keys_changed": calendar_lifecycle_rematerialize_keys_changed,
            "calendar_lifecycle_rematerialize": calendar_lifecycle_rematerialize_summary,
        }
    except Exception as exc:
        if session is not None:
            try:
                session.rollback()
            except Exception:
                pass
        return {"ok": False, "errors": {"__all__": str(exc)}}
    finally:
        if owns_session and session is not None:
            session.close()


def reset_onboarding(session=None) -> dict[str, Any]:
    """Clear persisted onboarding/settings state so setup can run fresh."""
    owns_session = session is None
    session = session or get_session()
    try:
        target_keys = set(SETTINGS_SCHEMA.keys())
        target_keys.add(SETUP_COMPLETED_KEY)
        deleted = session.query(AppConfig).filter(AppConfig.key.in_(tuple(target_keys))).delete(synchronize_session=False)
        session.commit()
        return {
            "ok": True,
            "deleted_keys": int(deleted or 0),
            "status": get_onboarding_status(session=session),
        }
    except Exception as exc:
        session.rollback()
        return {"ok": False, "errors": {"__all__": str(exc)}}
    finally:
        if owns_session:
            session.close()