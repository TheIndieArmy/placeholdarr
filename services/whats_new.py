"""Version-gated dashboard notices (What's new / breaking upgrade prompts)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from core.version import APP_VERSION
from services.auth import _get_config_value, _set_config_value

LAST_SEEN_APP_VERSION_KEY = "LAST_SEEN_APP_VERSION"
DISMISSED_WHATS_NEW_IDS_KEY = "DISMISSED_WHATS_NEW_IDS"


@dataclass(frozen=True)
class WhatsNewNotice:
    id: str
    since_version: str
    title: str
    body: str
    cta_label: str | None = None
    cta_path: str | None = None
    callout: str | None = None
    callout_path: str | None = None
    ctas: tuple[tuple[str, str], ...] = ()
    # When True, unmatched upgrades open the startup modal until acknowledged.
    requires_ack: bool = False


# Show when last_seen < since_version (skip-version upgrades still match).
# New installs stamp last_seen to APP_VERSION before setup completes, so they
# never see upgrade-only notices.
# Titles omit the version — the UI groups notices under a version header.
NOTICES: tuple[WhatsNewNotice, ...] = (
    WhatsNewNotice(
        id="overlays-0-15-0",
        since_version="0.15.0",
        title="New Year, New Overlays: Jellyfin/Emby, real files, overhauled UX",
        callout=(
            "Emby and Jellyfin users must now set their default placeholder libraries "
            "in Settings → Paths."
        ),
        callout_path="/settings/paths",
        body=(
            "The new version of Poster Overlays is here. Overlays can now be applied to real files, "
            "including content not managed through Arrs. Support for Emby and Jellyfin has also been "
            "added. Overlays have moved out of Settings and into their own menu. The new UX gives you "
            "more control over which overlays are applied where.\n\n"
            "• Overlays can now be applied to real content files. Placeholdarr scans media server "
            "libraries, so titles not managed by Placeholdarr or Arrs can be included.\n"
            "  • Studio now offers dynamic Resolution, HDR, Audio, and Edition elements that "
            "read file information. Use basic text, or choose one of the three included art styles.\n"
            "• Jellyfin and Emby support has also been added.\n"
            "• The overhauled UX offers greater flexibility. The overlays you want, where you want them.\n"
            "  • You can create as many overlays as you like per profile and attach different "
            "libraries to each.\n"
            "  • That lets you create different looks for different libraries. Give your 4K "
            "library its own overlay, or leave a library out to keep those posters clean.\n"
            "• A new Overlay Sync task keeps everything updated.\n"
            "  • The first sync after updating may take some time while overlays are re-established. "
            "Thereafter, syncs only update what's needed.\n"
            "  • Like other syncs, you can adjust the cadence in Settings → Library Sync.\n"
            "    • Adjust Metadata recheck to control how long overlays stay valid before they are "
            "checked for needed updates. This is especially helpful for content not managed by "
            "Placeholdarr or Arrs.\n\n"
            "Check the README for full details. As always, report issues and feedback on GitHub."
        ),
        ctas=(
            ("Open Paths", "/settings/paths"),
            ("Open Posters", "/posters"),
            ("Open Library Sync", "/settings/library-sync"),
        ),
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="webhook-apikey",
        since_version="0.9.16",
        title="Action required: update webhook URLs",
        body=(
            "Action is required. Placeholdarr now requires an API key on every webhook URL "
            "so Radarr, Sonarr, Tautulli, Jellyfin, and Emby can still call /webhook after "
            "dashboard login. Existing notification URLs without ?apikey= will be rejected "
            "until you copy the updated URL from Settings → Security → Webhook URLs and paste "
            "it into each of those services."
        ),
        cta_label="Open Security",
        cta_path="/settings/security",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="collections-beta",
        since_version="0.9.16",
        title="Collections",
        body=(
            "Build Plex collections from saved recipes. Pull titles from TMDB, MDBList, Trakt, "
            "or your Placeholdarr catalog, filter and sort them, then sync membership into a "
            "Plex collection on a schedule. Open the Collections tab to create a recipe, preview "
            "matches, and run or schedule updates."
        ),
        cta_label="Open Collections",
        cta_path="/collections",
    ),
    WhatsNewNotice(
        id="collections-title-adopt",
        since_version="0.9.18",
        title="Action required: reconnect Collections",
        body=(
            "Action is required. Placeholdarr now tracks Plex collection ownership internally, "
            "rather than matching by name. Open each affected recipe and save it: you will be prompted "
            "to adopt the matching collection or rename the recipe. Until you do, scheduled runs for "
            "that recipe will fail and leave the Plex collection unchanged.\n\n"
            "Prefer adopt for collections Placeholdarr already created. If you built the collection "
            "in Plex or another tool, rename instead so Placeholdarr doesn't claim it. Adopting syncs "
            "the collection to the Placeholdarr recipe, so non-matching items will be removed."
        ),
        cta_label="Open Collections",
        cta_path="/collections",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="library-detail-0-9-21",
        since_version="0.9.21",
        title="Redesigned library detail",
        body=(
            "Movie and TV detail pages are redesigned: overview and meta up front, Arr status tiles, "
            "score cards with provider icons, cast, and a franchise collection strip for movies "
            "(including titles not yet in your catalog when a TMDB key is configured). "
            "Library shelves also gain year / release-type sorts for movies and premiere / last-aired "
            "sorts for TV. Open any title from Movies or TV to try the new layout."
        ),
        cta_label="Open Movies",
        cta_path="/library",
    ),
    WhatsNewNotice(
        id="tracearr-playback-0-9-22",
        since_version="0.9.22",
        title="Tracearr playback support",
        body=(
            "Placeholdarr can now hear playback from Tracearr on Plex, Jellyfin, and Emby (Tracearr v2.2.4 or newer). "
            "Each media player chooses its own notifier: Tautulli or Tracearr for Plex, native webhook "
            "or Tracearr for Jellyfin and Emby. Tracearr uses one JSON webhook URL for every player. "
            "On Jellyfin and Emby, Tracearr SSE on the media server is required so short placeholder plays are not missed between poll cycles. "
            "Combined with Tracearr, Emby users hear playback without Emby Premiere, which native Emby webhooks require. "
            "Open Playback setup on a media card in Settings → Media Integrations to choose Tracearr "
            "and follow the setup steps (or select Tracearr and Save if Tracearr is already configured). "
            "When a player is set to Tracearr, leftover Tautulli or native webhooks for that player are ignored."
        ),
        cta_label="Open Media Integrations",
        cta_path="/settings/media-integrations",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="placeholder-policy-0-9-23",
        since_version="0.9.23",
        title="Pin to Always/Never placeholder; Season search uses Lookahead",
        body=(
            "Movies and episodes now support Auto, Never, and Pinned placeholder policy from library detail. "
            "Pinned keeps a placeholder even when calendar or monitored rules would skip the title; "
            "Never blocks creation and can remove an existing placeholder. "
            "Changes apply immediately after you save (Creating… / Removing… feedback on the row). "
            "Open Why? on any title for a step-by-step determination audit showing why it does or does not have a placeholder.\n\n"
            "Pinned placeholders show Coming Soon countdowns outside the calendar window. "
            "When the preferred release or air date is still unknown, status shows TBD/TBA "
            "(for example, Theatrical TBD for movies). Calendar tasks keep countdown text updated.\n\n"
            "Season search mode now uses Lookahead range too: the current season is always included, "
            "and the next season is monitored and searched when its first episode enters your configured window."
        ),
        cta_label="Open Movies",
        cta_path="/library",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="series-season-policy-boot-0-9-24",
        since_version="0.9.24",
        title="Series and season pins; smarter startup sync",
        body=(
            "TV detail now has Auto / Never / Pinned on the series and on each season. "
            "Series Never or Pinned locks season and episode chips (they stay visible but are not clickable) without wiping the choices stored underneath. "
            "When the series is Auto, a season chip bulk-stamps every episode in that season, and new synced episodes inherit Never or Pinned season stamps.\n\n"
            "Startup sync is one decision: your Startup ARR sync setting plus any overdue lite or full schedules. "
            "If anything needs a full sync, Placeholdarr runs one full; otherwise it may run lite; Off skips a sync only when nothing is overdue. "
            "Scheduled sync jobs start after that boot decision finishes so overdue work does not pile on startup."
        ),
        cta_label="Open TV",
        cta_path="/library/tv",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="arr-tag-policies-0-9-25",
        since_version="0.9.25",
        title="Arr tags for Never and Pinned placeholders",
        body=(
            "You can now drive Never and Pinned from Radarr and Sonarr tags.\n\n"
            "In Settings → Library sync, set which Arr tags mean Never and which mean Pinned "
            "(defaults: placeholdarr-never and placeholdarr-pinned). "
            "When a movie or series has one of those tags, Placeholdarr applies that policy on sync.\n\n"
            "If a title has both kinds of tags, Never wins. "
            "Arr tags always beat the Auto / Never / Pinned chip in Placeholdarr. "
            "To use the chip again, remove the tag in Arr, or click the yellow tag (or red !) on the chip and clear it from there.\n\n"
            "Movie and series detail also show the title's Arr tags under In Radarr / In Sonarr."
        ),
        cta_label="Open Library sync",
        cta_path="/settings/library-sync",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="preferred-poster-language-0-9-26",
        since_version="0.9.26",
        title="Poster language",
        body=(
            "You can now choose TMDB poster languages for Placeholdarr and your placeholders in Plex, "
            "Jellyfin, or Emby.\n\n"
            "Leave Fetch from TMDB off to keep the Radarr/Sonarr posters you already get from sync. Turn it on to "
            "look up TMDB art: optionally Original language first (great for anime and foreign titles), then your "
            "selected Language, then the Arr poster if neither is available. Episode stills are unchanged.\n\n"
            "This needs a TMDB API key under Optional APIs."
        ),
        cta_label="Open Posters",
        cta_path="/posters",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="jellyfin-12-support-0-9-27",
        since_version="0.9.27",
        title="Jellyfin 12 support",
        body="Added support for Jellyfin 12's new API authorization method. No action required.",
        cta_label="Open Media Integrations",
        cta_path="/settings/media-integrations",
    ),
    WhatsNewNotice(
        id="multilibrary-0-10-0",
        since_version="0.10.0",
        title="More Arrs, more libraries",
        body=(
            "You can now connect up to four Radarr and four Sonarr instances. "
            "Path mapping lets you control where placeholders and library output land based on each Arr "
            "instance and root folder. Playback search settings cover the extra instances, including "
            "preferring the matched library path or falling back in the order you set.\n\n"
            "This feature changes how a lot of the app functions. You can view everything in the changelog. "
            "Please do not hesitate to report issues on GitHub.\n\n"
            "⚠️ If you encounter webhook errors, you may need to recopy them."
        ),
        cta_label="Open Paths",
        cta_path="/settings/paths",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="placeholder-look-0-10-2",
        since_version="0.10.2",
        title="Placeholder look settings",
        body=(
            "Status text, poster overlays, and placeholder videos are now separate Settings pages: "
            "Status Updates, Poster Overlay, and Dummy Video.\n\n"
            "On Dummy Video you can upload your own standard and Coming Soon placeholder videos, or reset to the defaults. "
            "If a settings save requires a restart, use Restart Placeholdarr in the Settings header (Docker with a restart policy)."
        ),
        cta_label="Open Dummy Video",
        cta_path="/settings/dummy-video",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="tv-density-play-first-0-11-0",
        since_version="0.11.0",
        title="More options to keep you in control",
        body=(
            "Choose episode, season, or series density to decide what placeholders represent in your "
            "media library. Match them to what you care about most, and show fewer than before. "
            "That means less to scan and rematerialize, so full syncs go faster and media player "
            "scans stay lighter. Or keep things just the way they have been with episode density "
            "to continue getting the full picture in media players.\n\n"
            "Playback filters expand beyond just TV. Apply monitor-only, re-search monitored, or "
            "search unreleased to movies as well, and set them per destination folder.\n\n"
            "Multi-instance Arr targeting is clearer too. The older playback mode toggles are "
            "replaced by Play Actions under Settings → Playback: Off / Always / Fallback per Arr "
            "for placeholder plays, and Off / Always for real-file plays. Path match still runs "
            "first. Existing installs keep equivalent behavior; open Playback and confirm the "
            "matrix still matches what you want.\n\n"
            "Please don't hesitate to report any issues on GitHub."
        ),
        cta_label="Open Density & Lookahead",
        cta_path="/settings/density-lookahead",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="real-library-refresh-0-11-2",
        since_version="0.11.2",
        title="Refresh real libraries on Arr import/delete",
        body=(
            "Placeholdarr can now path-refresh your real Plex, Jellyfin, and Emby libraries when "
            "Radarr or Sonarr reports a file import or file delete. On file delete, Plex also empties "
            "trash after the scan finishes.\n\n"
            "Placeholder libraries are always refreshed for these events, whether this is on or off. "
            "This is on by default. Turn it off under Settings → Paths "
            "(Refresh real libraries on Arr import/delete)."
        ),
        cta_label="Open Paths",
        cta_path="/settings/paths",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="layered-poster-overlays-0-11-3",
        since_version="0.11.3",
        title="Release date banners on posters",
        body=(
            "New placeholder poster banner options let you show release dates for upcoming content. "
            "Movies show the date for your preferred movie release type. Series posters show the next "
            "airing episode's date. Episode thumb art shows the air date for that episode.\n\n"
            "Poster overlays are now more flexible: apply grayscale, Placeholdarr badging, and banners "
            "independently so you can mix the elements to your liking. Find these settings on the "
            "updated Posters page."
        ),
        cta_label="Open Posters",
        cta_path="/posters",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="collections-visible-on-delete-plex-0-11-4",
        since_version="0.11.4",
        title="Collections: Visible On At Creation and delete from Plex",
        body=(
            "Recipe and Collection Set editors include Visible On At Creation "
            "(Library Recommended, Home, and Shared users' Home).\n\n"
            "These choices apply only when Placeholdarr creates a collection in Plex:\n"
            "- first-time creation\n"
            "- when a Collection Set adds a new child\n"
            "- when a seasonal delete brings it back next season (only if Delete is selected "
            "for when the window is inactive)\n\n"
            "Saving or syncing does not change Visible On for a collection that already "
            "exists. Post-creation changes still belong in Plex.\n\n"
            "Plex Pass required to use this feature. With all off, the collection still "
            "appears under the library's Collections list.\n\n"
            "When you delete a recipe, the confirm dialog can also remove Placeholdarr-owned "
            "Plex collection(s). Unlabeled same-title shelves in Plex are left unchanged."
        ),
        cta_label="Open Collections",
        cta_path="/collections",
    ),
    WhatsNewNotice(
        id="schedules-calendar-startup-0-11-6",
        since_version="0.11.6",
        title="Timezone, schedules, and Calendar sync",
        body=(
            "You can set a timezone with the TZ environment variable in Docker Compose, "
            "and Placeholdarr will respect it throughout. If TZ is not set, Placeholdarr "
            "continues to use UTC.\n\n"
            "Task scheduling is more flexible. Tasks can now use Interval, Daily, Weekly, "
            "Monthly, or Cron in Settings → Library sync.\n\n"
            "Calendar sync is now its own task for Coming Soon dates and countdowns "
            "(with a Tasks row). Lite stays focused on Arr catalog changes; full sync still "
            "includes calendar work.\n\n"
            "Startup ARR sync mode is gone. Tasks follow the schedules you set, and if the "
            "app was offline past a scheduled time, that work runs automatically on startup."
        ),
        cta_label="Open Library sync",
        cta_path="/settings/library-sync",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="plex-watchlist-0-12-0",
        since_version="0.12.0",
        title="Plex Watchlist",
        body=(
            "Your Plex watchlists finally have a home in Placeholdarr.\n\n"
            "Pull in titles you and your friends want to watch, triage them in Activity → Watchlist, "
            "and Accept into Arr when you're ready. Or let Placeholdarr's flexible settings handle "
            "it all. You can even adjust settings per user for fine-tuned content control.\n\n"
            "Sign in with Plex is also available now, so you can get connected quickly. Current "
            "users can redo the connection under Settings → Media Integrations.\n\n"
            "Please report issues and feature requests on GitHub."
        ),
        cta_label="Open Watchlist settings",
        cta_path="/settings/watchlist",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="poster-layout-designer-0-13-0",
        since_version="0.13.0",
        title="Poster layout designer",
        body=(
            "Placeholder poster overlays are yours to design. Build separate Released and Coming Soon overlays "
            "for Movie, TV, and Episode: fill rectangles, Text templates, ratings, and the Placeholdarr badge. "
            "Drag elements on the live preview to place them. Copy a layout across profiles, or import and "
            "export JSON to share a look. Series with a known unaired episode use Coming Soon; otherwise "
            "they use Released.\n\n"
            "Text and Status Updates date tokens open a format picker. Arted ratings can put the logo left, "
            "right, above, below, or as a fill. Chip size is a continuous slider with S / M / L presets. "
            "Calendar sync rebakes Coming Soon and New Ep. art when labels go stale after a day rollover or "
            "status flip.\n\n"
            "Support for overlays on real file posters is coming in a future update."
        ),
        cta_label="Open Posters",
        cta_path="/posters",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="art-refresh-performance-0-13-10",
        since_version="0.13.10",
        title="Performance and edge case improvements to Art Refresh",
        body=(
            "- Failed episode stills and posters fall back through series fanart, then branded Placeholdarr art, "
            "so thumbs and posters still bake with your overlay.\n"
            "- Coming Soon art checks are much faster: status and next-air lookups load once per run instead of per title.\n"
            "- Calendar Coming Soon rebakes show Updating on a sibling Art refresh task, and that progress stays visible after a restart.\n"
            "- After local posters are rewritten, Plex force-refreshes metadata so it does not keep the old image.\n"
            "- Episode and movie file names like Title-pt1 are spaced out (for example Title pt1) so Plex keeps matching the local thumb."
        ),
    ),
    WhatsNewNotice(
        id="placeholder-titles-and-schedules-0-13-9",
        since_version="0.13.9",
        title="Placeholder titles and steadier schedules",
        body=(
            "When Sonarr replaces a TBA or TBD episode title, the old placeholder file is now removed and a new one "
            "is created with the real title. Scheduled syncs no longer stop silently after a database hiccup, "
            "and Collections no longer wakes every 2 minutes for seasonal recipes that are out of season."
        ),
    ),
    WhatsNewNotice(
        id="placeholder-naming-0-13-8",
        since_version="0.13.8",
        title="Placeholder naming fixes",
        body=(
            "Titles that start with dots no longer create hidden folders Plex can miss. "
            "Very long episode names no longer fail when sidecar metadata files are written."
        ),
    ),
    WhatsNewNotice(
        id="collections-schedules-0-13-7",
        since_version="0.13.7",
        title="Honest Collections schedules",
        body=(
            "Collections sync follows your Daily/Weekly time instead of polling every hour. "
            "Series Never teardown is kinder to the database pool while placeholders are removed."
        ),
    ),
    WhatsNewNotice(
        id="never-pinned-density-stubs-0-13-6",
        since_version="0.13.6",
        title="TV Never/Pinned modes now respect density settings",
        body=(
            "Series and season pins now create or remove density stubs to match your TV density mode."
        ),
    ),
    WhatsNewNotice(
        id="playback-search-calendar-0-13-5",
        since_version="0.13.5",
        title="Clearer playback search and calendar fixes",
        body=(
            "Single-Arr placeholder play no longer skips search when the path is unclear. Not-found waits "
            "until Arr's search command is done and checks queue or grab history, so the post-search grace "
            "can stay short (default 5 seconds) and still be raised in Advanced if needed. Import blocked "
            "is a clear terminal status. Fixed calendar lookahead 0 creating all future placeholders; "
            "Apply now or Next full sync on save re-checks existing titles. Expanded sidebar Last play "
            "shows the newest playback webhook age and detail."
        ),
    ),
    WhatsNewNotice(
        id="integration-boot-readiness-0-13-4",
        since_version="0.13.4",
        title="Ongoing connection checks",
        body=(
            "If Placeholdarr starts before Radarr or Sonarr are reachable, boot sync now waits for those "
            "instances (up to about 10 minutes) instead of running an empty pass. If they never come up "
            "in time, that boot sync is skipped and the normal schedule can catch up later.\n\n"
            "Settings connection warnings also clear on their own when probes succeed again. Wrong API "
            "keys (401/403) still stay marked until you Test. Connection checks keep running after "
            "startup, and speed back up if something drops offline later."
        ),
    ),
    WhatsNewNotice(
        id="sync-overhaul-0-13-3",
        since_version="0.13.3",
        title="A calmer, more reliable sync",
        body=(
            "Syncs should feel more reliable and finish faster. The sync system was entirely overhauled "
            "for this release. Placeholdarr used to keep the database busy across long Arr and art work, "
            "which could stall other jobs and make syncs drag or get stuck. Those paths now release locks "
            "sooner, commit in smaller bites, and batch art more cleanly so the run can keep moving.\n\n"
            "Your media players stay quieter too: only changed folders refresh instead of scanning whole "
            "libraries while placeholders are created or updated.\n\n"
            "This is a major sync change and hard to test every setup thoroughly. Please do not hesitate "
            "to report issues on GitHub."
        ),
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="layout-designer-board-tools-0-13-2",
        since_version="0.13.2",
        title="Layout designer board tools",
        body=(
            "Fill rectangles and chips can rotate with angle presets or a free slider. Shape width and height "
            "size the rectangle before angle, and can go past the poster edge so a diagonal band covers corner "
            "to corner.\n\n"
            "Fills support a full-frame border (color, opacity, thickness) and per-edge fade. A faded edge "
            "drops its border automatically. Custom text can stack vertically.\n\n"
            "Open Posters to try the new controls on your placeholder layouts."
        ),
        cta_label="Open Posters",
        cta_path="/posters",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="sync-worker-reliability-0-13-2",
        since_version="0.13.2",
        title="Sync and worker reliability",
        body=(
            "Library materialization commits in smaller chunks with shorter lock windows so import-grace and "
            "webhooks can finish between bites. Stall heartbeats name the phase and title when a mat hangs. "
            "Wedged PENDING, CLAIMED, or WORKING jobs can be failed from Advanced Settings, then Placeholdarr "
            "restarts so handler threads drop locks.\n\n"
            "Lite sync no longer self-blocks on localized poster resolve during scoped materialization. Tasks "
            "live polling, claim finish after lock timeout, and several webhook/import race fixes are included "
            "in this release."
        ),
        cta_label="Open Advanced Settings",
        cta_path="/settings/advanced",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="sonarr-season-playback-search-0-13-1",
        since_version="0.13.1",
        title="Season playback search with Sonarr",
        body=(
            "Season and series play modes now mark the series (and the seasons being searched) monitored in "
            "Sonarr before a season search. Sonarr rejects season searches when the series is unmonitored, "
            "even if individual episodes are monitored; that left some plays with zero grabs.\n\n"
            "Playback also re-checks monitored and has-file from Arr before deciding what to search. In season "
            "mode, a fully missing season can season-search (packs), while a partial list episode-searches. "
            "Reached the end of known episodes still turns on monitoring for newly discovered seasons."
        ),
    ),
    WhatsNewNotice(
        id="series-stats-lock-stall-0-12-6",
        since_version="0.12.6",
        title="ARR sync lock stall fixed",
        body=(
            "A bug could leave full ARR sync and episode-delete handling stuck for a long time after "
            "series were added. Series episode-stats refresh was re-queueing itself and pinning "
            "Postgres locks. That loop is fixed so sync and webhooks can finish."
        ),
    ),
    WhatsNewNotice(
        id="premiere-date-override-0-12-5",
        since_version="0.12.5",
        title="Premiere date override",
        body=(
            "Choose theatrical, digital, or physical for the movie date written to NFO as premiered. "
            "Theatrical stays the default so the film's release year stays correct, independent of "
            "Movie release date type."
        ),
        cta_label="Open Calendar",
        cta_path="/settings/calendar",
    ),
    WhatsNewNotice(
        id="request-templates-dates-0-12-5",
        since_version="0.12.5",
        title="Movie and TV request templates",
        body=(
            "Request status lines are now separate for movies and TV. Token picker includes "
            "theatrical / digital / physical dates and TV series premiere, season premiere, and "
            "episode air date."
        ),
        cta_label="Open Status Updates",
        cta_path="/settings/status-updates",
    ),
    WhatsNewNotice(
        id="watchlist-rss-targeted-0-12-4",
        since_version="0.12.4",
        title="Faster Plex watchlist sync",
        body=(
            "With Plex Pass, Placeholdarr checks Plex watchlist RSS about every 10 seconds and only "
            "syncs the people who changed. If friends RSS is missing, a ~5-minute API poll still "
            "updates friends and Home. Full reconcile still catches removals and Home-only profiles."
        ),
        cta_label="Open Watchlist settings",
        cta_path="/settings/watchlist",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="home-switch-token-cache-0-12-4",
        since_version="0.12.4",
        title="Remember Home switch tokens",
        body=(
            "Optional Settings → Watchlist toggle (under Home sync) stores each Home user's switch "
            "token and reuses it until Plex rejects it, then switches again. Speeds up syncing and "
            "helps with rate limits. Off by default."
        ),
        cta_label="Open Watchlist settings",
        cta_path="/settings/watchlist",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="watchlist-task-changes-0-12-4",
        since_version="0.12.4",
        title="Watchlist changes in Tasks",
        body=(
            "Expand a Watchlist sync run in Activity → Tasks to see which titles were added or "
            "removed and for whom, plus summary counts."
        ),
        cta_label="Open Tasks",
        cta_path="/activity/tasks",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="friend-home-watchlist-sync-0-12-3",
        since_version="0.12.3",
        title="Faster Friend+Home watchlist sync",
        body=(
            "When the setting to sync Home users is enabled, Friend+Home users sync through Plex Home "
            "instead of the slower friend path. We utilize switching users at a rate-limit-safe pace "
            "to accomplish this."
        ),
        cta_label="Open Watchlist settings",
        cta_path="/settings/watchlist",
    ),
    WhatsNewNotice(
        id="watchlist-roster-not-found-0-12-3",
        since_version="0.12.3",
        title="Remove people who left Plex",
        body=(
            "Unfriended users, or users no longer part of your Plex Home, show as not found. "
            "Remove them from the roster to clear them and any titles only they had on a watchlist."
        ),
        cta_label="Open Watchlist",
        cta_path="/activity/watchlist",
    ),
    WhatsNewNotice(
        id="tasks-history-fair-0-12-3",
        since_version="0.12.3",
        title="Tasks history that stays useful",
        body=(
            "Filter by task type so watchlists don't bury other task types; each task keeps its own "
            "recent runs; finished runs older than 30 days are pruned."
        ),
        cta_label="Open Tasks",
        cta_path="/activity/tasks",
    ),
    WhatsNewNotice(
        id="path-mappings-playback-0-12-2",
        since_version="0.12.2",
        title="Path mappings and playback fixes",
        body=(
            "If Plex (or another player) sees library paths that Placeholdarr does not — "
            "common with Windows Plex and Docker — you can now add media-server path mappings "
            "under Settings → Paths. Placeholdarr translates those paths before deciding whether "
            "playback is a placeholder or a real file, so search can start correctly.\n\n"
            "This release also improves movie placeholder cleanup in Plex after import, "
            "keeps import-grace and playback jobs ahead of large NFO/art batches, "
            "relaxes onboarding so Plex can connect before library section IDs are filled in, "
            "and clarifies boot logs when a full sync does not run on restart."
        ),
        cta_label="Open Paths settings",
        cta_path="/settings/paths",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="collections-auto-add-ordering-0-14-0",
        since_version="0.14.0",
        title="Collections: Auto Add, TMDB Sets, and Plex Hub Ordering",
        body=(
            "Turn your Plex placeholder libraries into a live streaming-style discovery feed that "
            "keeps itself fresh. New TMDB Collection Sets let you quickly create collections that "
            "follow live TMDB charts, genres, and studios or networks. Pair them (or any external "
            "list) with the new Auto Add feature to automatically add missing titles to Radarr and "
            "Sonarr and keep those lists updated in Plex. Choose whether each collection follows "
            "your Coming Soon lookahead settings or matches the list to pull in beyond-lookahead "
            "titles too, then add and reorder your rows in Plex right from Placeholdarr's new "
            "Ordering page.\n\n"
            "- TMDB Collection Sets: create live TMDB Charts, Genres, or Studios and Networks "
            "collections together on one schedule with shared Auto Add settings.\n"
            "- Auto Add and cleanup: any external-source recipe (TMDB, Trakt, MDBList, and more) "
            "can add missing titles to Radarr or Sonarr on a schedule, cap adds, and prune titles "
            "that cycle off the list (remove from Arr or set to Never, with automatic restore if "
            "they return).\n"
            "- Per-collection lookahead: follow your global Coming Soon lookahead or switch a "
            "collection to match its list so beyond-lookahead titles still get placeholders in "
            "Plex, with clear preview badges for each title's status.\n"
            "- Plex Hub Ordering: reorder Recommended rows and control Home and Shared Home "
            "visibility per library from the Ordering page. Changes stay pending until applied "
            "and are never overwritten by collection sync. (Requires a Plex Pass; without one, "
            "collections still appear in each library's Collections tab.)\n"
            "- Refreshed Collections workspace: roomier full-width layout with clearer scheduling "
            "and run summaries."
        ),
        cta_label="Open Collections",
        cta_path="/collections",
        requires_ack=True,
    ),
    WhatsNewNotice(
        id="collections-polish-0-14-1",
        since_version="0.14.1",
        title="Collections Auto Add and ordering polish",
        body=(
            "Auto Add Never prunes and re-entry restores now materialize TV placeholders cleanly, "
            "pruning pauses if a sibling Auto Add recipe has not run within the grace window, and "
            "Collection Sets skip stale Plex cleanup when a TMDB fetch is empty or incomplete. "
            "Plex Hub Ordering matches collection titles case-insensitively, multi-library "
            "follow-up syncs complete faster, and the Preview Dock keeps animations enabled without "
            "an extra options popover."
        ),
        cta_label="Open Collections",
        cta_path="/collections",
    ),
    WhatsNewNotice(
        id="auto-add-safety-0-14-2",
        since_version="0.14.2",
        title="Safer Auto Add pruning",
        body=(
            "Auto Add no longer removes or sets to Never a title you've monitored in Radarr or "
            "Sonarr, or one that already has files. It also waits longer before pruning when a "
            "list looks incomplete, and keeps its records after a failed or out-of-season run."
        ),
        cta_label="Open Collections",
        cta_path="/collections",
    ),
)


def parse_semver(value: str) -> tuple[int, int, int]:
    text = str(value or "").strip().lstrip("vV").split("+", 1)[0].split("-", 1)[0]
    parts = text.split(".")
    nums: list[int] = []
    for part in parts[:3]:
        try:
            nums.append(int(part))
        except ValueError:
            nums.append(0)
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def version_less(left: str, right: str) -> bool:
    return parse_semver(left) < parse_semver(right)


def _dismissed_ids(session=None) -> list[str]:
    raw = _get_config_value(DISMISSED_WHATS_NEW_IDS_KEY, session=session)
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except Exception:
            return []
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    return []


def _store_dismissed_ids(ids: list[str], session=None) -> None:
    _set_config_value(
        DISMISSED_WHATS_NEW_IDS_KEY,
        ids,
        value_type="json",
        description="Dismissed What's new notice ids",
        session=session,
    )


def get_last_seen_app_version(session=None) -> str | None:
    value = _get_config_value(LAST_SEEN_APP_VERSION_KEY, session=session)
    text = str(value or "").strip()
    return text or None


def set_last_seen_app_version(version: str, session=None) -> None:
    _set_config_value(
        LAST_SEEN_APP_VERSION_KEY,
        version,
        description="Last Placeholdarr version whose What's new notices were acknowledged",
        session=session,
    )


def _notice_payload(notice: WhatsNewNotice) -> dict[str, Any]:
    return {
        "id": notice.id,
        "since_version": notice.since_version,
        "title": notice.title,
        "body": notice.body,
        "cta_label": notice.cta_label,
        "cta_path": notice.cta_path,
        "callout": notice.callout,
        "callout_path": notice.callout_path,
        "ctas": [{"label": label, "path": path} for label, path in notice.ctas],
        "requires_ack": bool(notice.requires_ack),
    }


def _notices_newest_update_first(notices: tuple[WhatsNewNotice, ...] | list[WhatsNewNotice]) -> list[WhatsNewNotice]:
    """Newest since_version first; within one version, keep NOTICES declaration order."""
    # Negate semver parts so we can sort ascending on index within a version.
    return sorted(
        notices,
        key=lambda notice: (
            tuple(-part for part in parse_semver(notice.since_version)),
            NOTICES.index(notice),
        ),
    )


def _matched_undismissed(*, last_seen: str | None, session=None) -> list[WhatsNewNotice]:
    dismissed = set(_dismissed_ids(session=session))
    effective_last = last_seen if last_seen else "0.0.0"
    return [
        notice
        for notice in NOTICES
        if version_less(effective_last, notice.since_version) and notice.id not in dismissed
    ]


def pending_notices(*, setup_complete: bool, session=None) -> dict[str, Any]:
    """Return action-required notices for this install; silent-ack informational upgrades."""
    last_seen = get_last_seen_app_version(session=session)

    if not setup_complete:
        if last_seen != APP_VERSION:
            set_last_seen_app_version(APP_VERSION, session=session)
        return {
            "app_version": APP_VERSION,
            "last_seen_app_version": APP_VERSION,
            "notices": [],
        }

    matched = _matched_undismissed(last_seen=last_seen, session=session)
    action = [notice for notice in matched if notice.requires_ack]
    if not action:
        # Informational-only upgrades (e.g. 0.9.21 library detail) stay in the
        # version-chip catalog without blocking startup.
        if last_seen != APP_VERSION:
            set_last_seen_app_version(APP_VERSION, session=session)
            last_seen = APP_VERSION
        return {
            "app_version": APP_VERSION,
            "last_seen_app_version": last_seen,
            "notices": [],
        }

    return {
        "app_version": APP_VERSION,
        "last_seen_app_version": last_seen,
        "notices": [_notice_payload(notice) for notice in _notices_newest_update_first(action)],
    }


def catalog_notices(session=None) -> dict[str, Any]:
    """Full What's new list for the sidebar version chip (newest update first)."""
    return {
        "app_version": APP_VERSION,
        "last_seen_app_version": get_last_seen_app_version(session=session),
        "notices": [
            _notice_payload(notice) for notice in _notices_newest_update_first(NOTICES)
        ],
    }


def dismiss_notices(ids: list[str], *, setup_complete: bool, session=None) -> dict[str, Any]:
    wanted = {str(item).strip() for item in ids if str(item).strip()}
    known = {notice.id for notice in NOTICES}
    merged = list(dict.fromkeys([*(_dismissed_ids(session=session)), *sorted(wanted & known)]))
    _store_dismissed_ids(merged, session=session)
    remaining = pending_notices(setup_complete=setup_complete, session=session)
    if not remaining["notices"]:
        set_last_seen_app_version(APP_VERSION, session=session)
        remaining["last_seen_app_version"] = APP_VERSION
    return remaining
