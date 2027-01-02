# Changelog

All notable changes to this project will be documented in this file.

The format is based on Keep a Changelog,
and this project follows Semantic Versioning while in pre-1.0 stabilization.

Sections appear in order: **Unreleased**, **Pre-release** (betas), then **Released**.

## [Unreleased]

## Pre-release

## Released

## [0.15.1] - 2027-01-02

### Summary

Overlay sync runs no longer hang at 99% when all worker jobs have finished but recipe progress counters never closed.

### Fixed

- **Overlay sync stuck at 99%**: When every batch finished but item counts lagged, or overlay jobs were idle with empty in-flight work, recipe rows now close and the parent task can finish. Loading **Tasks** history runs the same reconciler used for full sync art backfill (`reconcile_stuck_overlay_sync_tasks`). Batch completion also marks a recipe done when all batches are accounted for even if `update_done` is slightly short.

## [0.15.0] - 2027-01-01

### Summary

Overlays is now a first-class workspace: recipe-based layouts for placeholder and real libraries, per-recipe Studio, and baking on Plex, Jellyfin, and Emby. The new Overlays home ties recipes to libraries, run/revert/export, and overlay sync progress users can trust.

### Added

- **Overlay recipes**: Database-backed recipes for placeholder and real lanes (movie, TV, episode; Released and Coming Soon where applicable), with library attachments, enable/disable, and scheduled overlay sync (#259).
- **Overlays home**: Dedicated **Overlays** page lists recipes, lane filters, bulk run and enable, import/export bundles, and links into Studio (#259).
- **Layout Studio**: Edit one recipe layout in isolation (sticky preview, save to the recipe only), with library-style back navigation and leave confirmation when edits are unsaved.
- **Real-library overlays**: Bake composed layouts onto finished posters on **Plex**, **Jellyfin**, and **Emby** from player-linked art, with parallel upload batches and live queued progress (#259).
- **Jellyfin and Emby real libraries**: Full-library real overlay support with ratings and format metadata on baked posters; post-upload refresh behavior tuned for non-Plex servers (#259).
- **Format badges on real files**: Real-library overlay compose uses configurable format badge packs (resolution, HDR, audio, edition) on finished posters (#259).
- **Custom format badge packs**: Backend support for user-supplied real-file format badge packs is in place for future pack-management UI. Studio ships three bundled styles (Placeholdarr Rail, Nature Canopy, Forge Ember). Power users can drop a pack folder now and pick it in Studio: create `format_badge_packs/<pack_id>/` under appdata (`/config/format_badge_packs/<pack_id>/` in Docker, or `{APPDATA_PATH}/format_badge_packs/<pack_id>/` on a host install). The folder name is the pack id. Optional `manifest.json` may set `display_name`. Put transparent PNGs in `resolution/`, `hdr/`, `audio/`, and `edition/` named with the canonical keys (`4k.png`, `dv_hdr10.png`, `truehd_atmos.png`, `directors_cut.png`, and so on). `<key>_custom.png` wins over `<key>.png`. A pack needs at least one family PNG to appear. Reload Overlay Studio after adding files. On a real-library Resolution, HDR, Audio, or Edition label, enable art and choose the pack under **Badge pack**. A new pack id falls back to bundled Placeholdarr Rail for any missing key. A user folder that reuses a bundled id (`placeholdarr-rail`, `nature-canopy`, or `forge-ember`) replaces that pack, so include every key you still need. Save the recipe, then run the overlay so bakes pick up the new art.
- **Real episode thumbs**: Landscape episode overlay thumbs upload per episode for attached TV libraries on real recipes (#259).
- **Copy layout between recipes**: Copy a recipe layout to another recipe or create a new recipe from Studio or the Overlays list, with compatibility preview and overwrite confirmation (#262).
- **Preview bake from Overlays list**: Open a JPEG preview bake for any recipe without entering Studio (#262).
- **Revert overlays**: Revert a recipe to remove baked overlays from attached libraries, with optional disable (#259).
- **Recipe-scoped placeholder overlays**: Placeholder bakes select layout by attached overlay recipe (including multiple placeholder recipes per profile) (#259).
- **Placeholder delivery router**: After compose, placeholders upload via the correct path (sidecar vs media-server API) per server type (#259).
- **Overlay metadata maintenance**: Rolling recheck of overlay-related metadata, Arr invalidation hooks, and orphan overlay cleanup (#259).
- **Overlay sync live progress**: Placeholder determination during overlay sync reports scanning progress on the task run (#261).
- **Stop overlay sync**: Working overlay sync runs show Stop in Tasks and the sidebar pill.
- **Calendar-scoped Coming Soon art**: Calendar sync enqueues art refresh only for placeholder IDs in the calendar window (plus status-changed), reducing unrelated TV series art work (#261).

### Changed

- **Posters settings → Overlays**: Poster layout work centers on the **Overlays** tab and per-recipe Studio; global layout designer remains available where still wired (#259).
- **Real art source order**: Real overlay targets prefer the active player's poster source before falling back through the existing art chain (#259).
- **Emby/Jellyfin overlay UX**: Skip redundant post-upload library refresh where it hurt perceived progress; live batch labels improved (#259).
- **Copy layout callouts**: Recipe copy modal uses teal accent panels, compatibility chip rows, and acknowledged overwrite before replacing an existing layout (#262).

### Fixed

- **Calendar sync status updates**: Restored TV calendar chunks that failed with a missing `Season` import (regression since 0.14.0); release-window status and poster updates run again (#261).
- **Calendar art backfill stuck runs**: Art backfill phases open only when jobs enqueue; calendar candidates respect attached recipes; stuck `art_backfill` reconciles on calendar/lite sync (#261).
- **Real episode overlay attach**: Episode overlay recipes attach and bake correctly; Plex API art state stays consistent after placeholder delivery (#260).
- **Overlays list copy layout**: Success toast after copy no longer throws a missing handler error (#262).
- **Overlay sync large libraries**: Overlay sync placeholder pre-count no longer stalls for a long time on large libraries.
- **Overlay sync Scanning**: Overlay sync shows Scanning as working during placeholder pre-count instead of leaving the phase pending.
- **Overlay sync sidebar start**: Overlay sync sidebar stays at 0% until scan totals are known, instead of flashing 99% at 0/0.
- **Overlay sync after image updates**: Layout fingerprints hash format badge pack file contents instead of timestamps. A new Docker image no longer rebakes every overlay. The first overlay sync after this update still rebakes once.
- **Unused format badge packs**: Layouts that do not draw arted Resolution, HDR, Audio, or Edition labels leave those pack files out of the fingerprint.
- **Overlay bake stamp reuse**: Placeholder bake reuses one layout stamp per recipe, matching the scan path.

## [0.14.4] - 2026-12-20

### Summary

Fixes the calendar sync skipping every status and poster update, which left titles on their Coming Soon posters after release day. Also keeps pinned titles on Coming Soon while they wait for a digital date, and fixes a duplicate filter chip on the Maintenance runs page.

### Fixed

- **Calendar sync skipped status updates**: A missing import made every release-window chunk that included TV episodes fail with `name 'Season' is not defined`. Coming Soon countdowns, release-day status changes, and the poster rebakes that follow them did not run. This was introduced in 0.14.0.
- **Pinned titles flipped to Request while still in theaters**: Titles kept on Coming Soon by a collection (such as a trending list) fell back to their theatrical date when the preferred digital or physical date was missing. Once that theatrical date passed, they switched to the standard poster. Past dates are no longer used as a fallback, so they stay on Coming Soon with a TBD label until the preferred date is known.
- **Duplicate "Art refresh" chip on Maintenance runs**: Art-only placeholder refresh runs were labeled "Art refresh", so two filter chips read the same. Each task type now has a fixed label, and placeholder refresh reads "Placeholder refresh".

## [0.14.3] - 2026-12-20

### Summary

Fixes checkboxes that could not be unchecked in Firefox-based browsers, and makes TMDB options in the Collection Set editor available before a Plex library is picked.

### Fixed

- **Checkboxes in Firefox-based browsers**: Clicking a checked box inside a label (for example the Plex library list when creating a collection) no longer toggles twice, so it deselects instead of snapping back.
- **Collection Set TMDB options without a library**: Region and other TMDB choices now load before a Plex library is selected, instead of showing only US.

## [0.14.2] - 2026-12-20

### Summary

Fixes Collections Auto Add so it can no longer prune or set to Never titles you monitored or already have files for, and tightens the safeguards that decide when Auto Add and Match list membership are allowed to remove anything.

### Fixed

- **Auto Add prune ignored Arr monitoring**: Prune read a field that does not exist, so titles you monitored in Radarr or Sonarr could still be pruned. It now reads `radarr_monitored` / `sonarr_monitored`.
- **Auto Add prune ignored downloaded TV episodes**: Prune read the wrong file-count fields, so a show with downloaded episodes could still be removed or set to Never. It now reads `has_files` / `episode_files`.
- **Auto Add grace clock ran during a sibling hold**: While prune was held for a stale sibling recipe, titles still collected a "missing since" date, so prune could fire as soon as the hold lifted. The clock now waits for the hold.
- **Auto Add truncated-fetch guard reset after one run**: A second short TMDB fetch in a row could prune. The last trusted list size is now kept, and a real shrink is accepted after three held runs.
- **Auto Add on catalog-backed recipes**: The current list was not passed to Auto Add, so titles still on the list could be pruned after the grace period. It now receives the real list.
- **Auto Add matching across ID types**: A title kept under a TVDB id no longer looks missing when the list uses its TMDB id (and the reverse).
- **Failed and out-of-season runs kept the Auto Add ledger**: A failed run, or a seasonal keep, clear or delete, no longer erases the Auto Add ledger that sibling recipes use for prune protection.
- **Auto Add ledger survives turning Auto Add off**: Running a recipe with Auto Add off no longer drops the ledger needed if you turn it back on.
- **Paused and off-season sibling recipes**: Their last list still protects titles from being pruned by another recipe.
- **Sibling recipe with no Auto Add data**: A sibling that ran recently but recorded no Auto Add list now holds prune instead of being ignored.
- **Unreadable sibling recipes**: A database error while reading sibling recipes now holds prune instead of running with no protection.
- **Catalog rows without a TMDB/TVDB id**: Rows missing the primary id are no longer collapsed into one entry.
- **Paused recipes no longer count as failed**: A recipe paused because Coming Soon is off is reported as skipped, and it no longer resets its schedule timer.
- **Overlapping recipe runs**: A manual Run now that overlaps a running recipe is skipped instead of racing it.
- **Match list membership and short fetches**: A sharply smaller list than last time no longer starts the grace countdown for the missing titles, even with Auto Add off. A real shrink is accepted after 3 days.
- **Empty TMDB Collection Set**: A set whose lists really became empty no longer holds Match list membership forever.
- **Collection Set preview totals**: Titles that appear in several children are counted once in the set totals.
- **Match list membership uniqueness**: `collection_membership` now has a unique index per recipe and title. Existing duplicate rows are collapsed on startup.

## [0.14.1] - 2026-12-18

### Summary

Hardens Collections Auto Add policy restores and pruning safeguards, makes Plex Hub Ordering title matching case-insensitive, improves multi-library post-materialization collection sync, and tidies up the Preview Dock controls.

### Changed

- **Collections Preview Dock options**: Removed the Dock options popover and Animate changes toggle; poster entrance animations and count delta badges now stay enabled by default while continuing to respect `prefers-reduced-motion`.

### Fixed

- **Auto Add policy restore and Never prune**: Fixed broken database session and TV gate imports so Auto Add Never prunes and re-entry restores materialize placeholders cleanly.
- **Collection Set stale Plex cleanup**: Prevented stale Plex collections from being deleted when TMDB fetch results are untrusted or empty.
- **Cross-recipe Auto Add prune guard**: Held Auto Add pruning when an enabled, in-window sibling Auto Add recipe of the same media type has never run or has not run within the grace window.
- **Multi-library post-materialization Plex waiter**: Unioned newly indexed Plex matches across all target libraries so multi-library collections trigger their follow-up sync as soon as every new placeholder appears in at least one target library.
- **Case-insensitive Plex hub matching**: Added case-insensitive fallback when matching Plex hub titles in Hub Ordering.

## [0.14.0] - 2026-12-18

### Summary

Collections gains live TMDB Collection Sets, scheduled Auto Add to Radarr and Sonarr with cross-recipe prune protection, per-collection Coming Soon lookahead control with honest preview states, and a dedicated Plex Hub Ordering screen. This release also prevents Plex status projection from locking titles on real-library items and keeps newly materialized placeholders synced into Plex collections automatically.

### Added

- **Collections Auto Add to Arr**: Send missing titles from external-source recipes (TMDB, Trakt, MDBList, and more) and TMDB Collection Sets to one or more Radarr/Sonarr instances unmonitored with no search, with grace-period pruning (remove from Arr or set placeholder policy to Never).
- **Cross-recipe Auto Add prune protection**: Prune countdowns start only after a title leaves every enabled Auto Add recipe and set of the same media type, pause on truncated TMDB fetches, and reset if the title returns.
- **Reversible Auto Add Never prune**: Titles pruned with Never policy use a dedicated `auto_add` policy source so Arr tag sync does not unwind them and re-entering an Auto Add list restores their placeholder automatically without overriding manual or Arr Never tags.
- **TMDB Collection Sets**: Added live TMDB Charts, TMDB Genres, and TMDB Studios / Networks (with live movie studio search) categories to Collection Sets, with optional release region and original language filters and round-robin deduplicated Auto Add across set children.
- **TMDB Upcoming lookahead alignment**: TMDB Upcoming / On Air in both Recipe Builder and Collection Sets routes through TMDB Discover, aligns movie release types to global `PREFERRED_MOVIE_DATE_TYPE`, defaults movie region to `US`, and pauses Upcoming recipes when global lookahead is off unless the recipe ignores global lookahead.
- **Collection lookahead exemption**: Added `collection_membership` tracking and a per-recipe Placeholder lookahead toggle (`Follow global` vs `Match list (ignore global)`) so exempt recipes bypass only the global lookahead window while preserving `Never`, monitored suppression, sibling file checks, and single-next-episode TV caps.
- **Immediate exempt materialization**: Running a lookahead-exempt collection immediately runs scoped determination and materialization for catalog titles in the cut that do not yet have placeholders.
- **Determination explain attribution**: `determination_explain` reports `lookahead_bypassed_by_collection` naming the collection(s) responsible when a title's placeholder passes via collection exemption.
- **Honest preview states**: Dry-run previews classify items into `in_library`, `in_plex`, `queued`, `outside_lookahead` (`FUTURE` badge), `suppressed`, `never`, and `pending`, with deduplicated Collection Set counts in the Preview Dock.
- **Verified Plex post-materialization follow-up sync**: When a collection run creates new placeholders that are not yet indexed in Plex, a deduplicated background waiter checks Plex's time-filtered `addedAt>=` library endpoint and runs one follow-up collection sync as soon as Plex indexes them.
- **Plex Hub Ordering**: Dedicated Ordering screen under Collections to manage Library Recommended, Home, and Shared Home visibility and row order per Plex library with pending changes and explicit Apply (managing Recommended and Home rows requires a Plex Pass).

### Changed

- **Collections builder UI**: Replaced the single-page form with a step-based Recipe Builder, grouped recipe list, sticky live Preview Dock and full Preview Sheet, and a post-create prompt to jump to Ordering (removing the per-recipe Display / Visible On card).
- **Collection Set preview**: Upgraded Collection Set Editor with the live Preview Dock, child collection switcher, and full Preview Sheet showing per-child Plex counts and deduplicated Auto Add totals.
- **Exempt calendar display fallback**: Lookahead-exempt movies missing their preferred release date fall back for display only to physical or theatrical release dates, or generic Coming Soon/TBD.

### Fixed

- **Plex status projection real-library guard**: Status projection no longer falls back from `plex_dummy_id` to `plex_id`, and `update_plex_item_text` refuses to lock titles or summaries on Plex items outside configured placeholder library sections (#241).
- **Stale Plex collection index cache**: Invalidated both the 90s Plex section listing cache and the 5-minute `plex_collections` provider-ID index cache after Plex refresh jobs complete and at the start of every collection run.
- **Frontend Vite security update**: Upgraded `vite` in `frontend/` to `8.4.4` to resolve the critical dev-server remote code execution advisory (`CVE-2026-140097` / `GHSA-p4f5-76q4-ffq7`, #242).

## [0.13.10] - 2026-12-12

### Summary

Art Refresh is faster and more resilient: Coming Soon determine uses bulk lookups, calendar Updating runs on a sibling Art refresh task, failed stills and posters fall back through fanart and branded art, Plex force-refreshes after local rewrites, and glued split-token filenames keep matching local thumbs.

### Added

- **Branded episode thumb fallback**: Bundled navy Placeholdarr poster and landscape thumb (yellow logo, Sora wordmark) as the last episode thumb source after still and series fanart (#226).

### Changed

- **Calendar Coming Soon art follow-up task**: After calendar sync determines which posters need a rebake, Updating progress runs on a sibling Art refresh task row instead of rewriting the finished Calendar sync row. Overlapping calendar runs reuse one working Art refresh. Full sync still merges art Updating into the parent pipeline task (#226).
- **Calendar art follow-up queue**: Sibling Art refresh batches take priority over leftover calendar-linked art jobs, and PENDING jobs from finished Calendar sync runs are retargeted onto the working sibling so Updating is not stuck behind a silent backlog (#226).
- **Art refresh across restart**: Calendar Art refresh follow-up tasks stay WORKING after a process restart (CLAIMED batches return to PENDING) instead of being abandoned and wiping the queue (#226).
- **Tasks status pill**: When multiple maintenance tasks are WORKING, ``/api/tasks/status`` prefers the run that already has live progress so the sidebar tracks Art refresh Updating instead of a quieter sibling (#226).
- **Tasks history filter**: WORKING runs stay visible even when a saved history filter omits that task type (#226).
- **Coming Soon art determination bulk lookups**: Art determine bulk-loads display status and next-air dates once per run, ensures Layout Studio stamps once, and logs a per-run summary so nested per-item DB sessions no longer dominate calendar Coming Soon art checks (#233).
- **Coming Soon art layout token next-air**: Layout token resolution (`ComingSoonOrNewEpDate`) reuses the same run-scoped next-air maps instead of a second nested query per series/season during determine (#233).
- **Coming Soon art determination progress**: Calendar sync logs scanned/needed while deciding which posters to rebake and publishes live progress to Tasks and the sidebar; full sync uses the same determination live path when a task run is attached (#226).
- **Plex split-token filenames**: Episode and movie placeholder media basenames respace hyphen or underscore glued Plex split tokens (for example `Title-pt1` becomes `Title pt1`) so Plex keeps associating local thumbs. Spaced and dotted forms such as `Pt.1` are left alone. Truncation reserves room for the `{stem}-thumb.jpg` sidecar; empty episode titles omit the dangling title segment. TV placeholder filename guards recognize both `… - s01e01 - Title.mp4` and `… - s01e01.mp4`. Folders and NFO titles are unchanged; existing paths rematerialize via the normal obsolete-path reconcile (#227).
- **Plex split-token hyphenated part/disc**: Also respace `Title-part-2` / `Title-disc-1` style tokens (separator between keyword and digits) to `Title part 2` / `Title disc 1` (#227).

### Fixed

- **Plex stale posters after local art rewrite**: Item metadata refresh after poster rebake uses ``force=1`` so Plex reloads local artwork instead of skipping titles it still treats as up to date (#225).
- **Episode thumb download failures**: When an episode still or fanart URL is missing or the download fails (for example HTTP 403), Placeholdarr tries the next source and still writes a local `*-thumb.jpg` with the configured overlay (#226).
- **Episode thumb upgrade retry**: After settling on fanart or branded art, syncs do not re-fetch the same broken preferred still until that URL changes (#226).
- **Branded thumb asset stamp**: Bundled fallback JPEG (and Sora) digests are part of the branded `source_url`, so asset updates rewrite existing branded thumbs (#226).
- **Empty episode thumbs**: Zero-byte or missing `*-thumb.jpg` files regenerate even when overlay meta looks current (#226).
- **Series/season/movie poster download failures**: When the preferred remote poster fails (for example HTTP 403), Placeholdarr tries the next source (series poster, fanart, on-disk art, then branded) and rebakes with the current Layout Studio profile instead of leaving an old JPEG untouched (#226).

## [0.13.9] - 2026-12-11

### Summary

Placeholder files now follow episode title changes, and scheduled syncs no longer stop silently or wake Collections every 2 minutes.

### Fixed

- **Stale TV placeholder files after title changes**: When an episode title or path changes (TBA to real title, dot-prefix strip), the old placeholder is now treated as obsolete and removed, then recreated at the new path (#219).
- **Duplicate episode placeholders**: Leftover per-episode placeholder files for the same season and episode are cleaned up during the obsolete pass; season and series density stubs are never touched (#219).
- **Movie placeholder rename**: Movie placeholders at a superseded path follow the same obsolete and recreate flow (#219).
- **Placeholder presence sync**: Webhook and startup presence checks no longer clear the tracked path while the old file still exists (#219).
- **Scheduler stopped silently after a database error**: A failure while Collections planned its next run (for example a brief DNS outage) could kill the scheduler thread, so Full, Lite, Calendar and Collections syncs never fired again until a restart. The planner now catches those errors and retries in 5 minutes (#221).
- **Scheduler watchdog**: A background check every minute detects a dead scheduler thread, logs an error, and rebuilds the scheduler with all jobs (#221).
- **Collections woke every 2 minutes**: Seasonal recipes outside their active window (already handled by keep, clear or delete) no longer count as due, so Collections sleeps until the window opens instead of logging hundreds of empty runs a day (#221).
- **Collections idle re-arm**: A scheduled Collections run that did no work cannot be scheduled again for at least 15 minutes (#221).
- **Collections failed or overlapping runs**: A failed run, or a scheduled run skipped because another is still going, now re-arms with the 15 minute floor instead of retrying every 30 seconds. Scheduled overlaps no longer log skipped task rows (#221).
- **Collections with an invalid global schedule**: Recipes with their own valid schedule keep running when the global Collections schedule is malformed (#221).
- **Collections database errors**: A transient database error no longer removes the Collections job or breaks the Tasks page and post-run reschedule (#221).
- **Tasks next-run display**: Viewing Tasks no longer overwrites the saved Collections next-run with the live job time (#221).
- **Monthly schedule planning**: An unexpected error while planning a monthly run no longer kills the scheduler thread (#221).
- **Scheduler rebuild safety**: Saving schedules and a watchdog restart no longer race, a failed rebuild is cleaned up and retried after 10 seconds, and the watchdog re-adds a dropped Collections job (#221).

## [0.13.8] - 2026-12-05

### Summary

Placeholder paths behave better on Linux: dot-prefixed titles stay visible to Plex, and very long TV names no longer break metadata writes.

### Changed

- **Frontend lockfile**: Bump transitive `postcss-selector-parser` to 6.1.6 (Dependabot #27).

### Fixed

- **Leading-dot titles**: Strip leading dots from sanitized placeholder folder and file names so Linux and Plex treat them as visible media (#214).
- **Long episode titles**: Cap generated path components to the filesystem UTF-8 byte limit and use short temp files for NFO atomic writes (#215).

## [0.13.7] - 2026-12-02

### Summary

- **Collections sync schedule**: Daily/Weekly times drive the real next run instead of an hourly parent poll (#207).
- **Never/Pinned pool holds**: Series Never teardown releases DB connections before disk work and stops locking the series row across episodes (#208).
- **Large collection create**: Oversized Plex collection create/add requests are chunked so shelves no longer 400 (#202).
- **Density pack imports**: Season/series density skips empty import-grace and coalesces rematerialize (#199).
- **Session-release follow-ups**: Import grace and SeriesAdd no longer hit DetachedInstanceError after releasing the worker session (#204).

### Changed

- **Collections sync schedule**: The collections job wakes at the soonest recipe due time instead of an hourly parent poll, so Daily/Weekly times match Settings like other syncs (#207).
- **Frontend react-router**: Bump `react-router-dom` from 7.18.2 to 7.18.7 (#206).

### Fixed

- **Collections Tasks label**: Activity → Tasks shows the configured Collections sync schedule (and recipe override count) instead of “Every hour” when Settings is Daily/Weekly (#207).
- **Collections empty ticks**: Scheduled wakes with no due recipes finish as skipped instead of DONE / 0:00 history rows (#207).
- **Never/Pinned policy-fast DB holds**: Library Never/Pinned apply uses short determination sessions and materialization that releases the pool connection before FS create/teardown (#208).
- **Episode obsolete series lock**: Episode placeholder teardown no longer `FOR UPDATE`s the series row, so series Never no longer convoys other API checkouts onto long pool holds (#208).
- **Import grace DetachedInstanceError**: Countdown ticks no longer fail after updating status because the worker reads `job.id` on a session the handler already released (#204).
- **Series-added DetachedInstanceError**: Episode IDs are captured before the poster-language session close so Sonarr SeriesAdd no longer retries on detached Episode rows (#204).
- **Large collection create**: First-time Plex collection create (and membership adds) send rating keys in chunks of 150 so oversized `uri` query strings no longer 400 (#202).
- **Season/series density pack imports**: Episodes with no linked placeholders skip the import-grace countdown and coalesce one density rematerialize per series instead of per-episode finalize (#199).

## [0.13.6] - 2026-11-23

### Summary

- **Never/Pinned density stubs**: The series Never pin (and season Never/Pinned pins) again remove or create season/series density stubs instead of saying Done while they stay (#196).

### Fixed

- **Never/Pinned density stubs**: Series gate and season stamp rematerialize season/series density stubs so Never removes them and Pinned creates them (#196).

## [0.13.5] - 2026-11-17

### Summary

- **Single-Arr placeholder play**: One Radarr/Sonarr no longer skips search when the path is unclear and Play Actions is hidden (#186).
- **Playback path mappings**: Media-server path mappings apply when matching a played path to an Arr (#186).
- **Post-search queue grace**: Empty-queue NOT_FOUND waits until Arr search commands finish, then a short grace (default 5s) for queue or grab history (#142).
- **Import blocked status**: Queue `importBlocked` becomes a terminal placeholder status with clear copy (#142).
- **Last play in sidebar**: Expanded sidebar shows time since the newest playback webhook; expand for source, title, episode, player, and exact time (#142).

### Added

- **IMPORT_BLOCKED status**: When Arr reports `trackedDownloadState=importBlocked`, show “Download finished, import blocked” and stop queue monitoring (#142).
- **Last play in sidebar**: Expanded sidebar shows time since the newest playback webhook; expand for source, title, episode, player, and exact time. Silence is informational, not a health check (#142).

### Fixed

- **Calendar lookahead days = 0**: Suppresses future movie/episode placeholders instead of creating them all; stored `0` is no longer coerced to 30 (#189).
- **Library Future with window off**: Titles outside a disabled Coming Soon window still classify as Future, not Missing (#189).
- **Single-Arr placeholder play**: When path match is unclear and Always/Fallback are Off (Play Actions N/A with one Arr), use the only qualifying instance instead of skipping (#186).
- **Playback path mappings**: Instance path match applies media-server remote→local mappings before destination/library folder checks (#186).
- **False not-found while Arr still searching**: Queue monitor no longer starts the empty-queue timeout until playback search command(s) are terminal; also checks grab history (#142).
- **Post-search command poll hang**: Repeated Arr command-status or endpoint resolve failures no longer leave placeholders stuck on Searching (#142).
- **Grab history without a time bound**: History checks require a search timestamp so old grabs cannot block NOT_FOUND (#142).
- **Grab history without a queue row**: After search commands finish, a grab in history without a matching queue item is capped by the same post-search grace instead of Searching forever (#142).

### Changed

- **Queue monitor post-search grace**: `QUEUE_MONITOR_SEARCH_TIMEOUT_SECONDS` defaults to 5 (was 120) and applies after search commands finish, not during the search itself (#142).
- **Post-search grace Settings copy**: Clarifies the timer starts after the Arr search command finishes and can be raised for slow grab-to-queue stacks (#142).
- **Coming Soon window save**: Changing Calendar lookahead days or Movie release date type offers Apply now / Next full sync so existing titles are re-checked for create/retire (#189).

## [0.13.4] - 2026-11-16

### Summary

- **Boot sync waits for Arr**: Startup sync holds until configured Arr instances with URL + API key are reachable (up to ~10 minutes), then skips a hollow pass if they never answer (#184).
- **Integration ! heals on recovery**: Connectivity probe successes clear Settings warnings; auth failures (401/403) stay sticky until Test (#184).
- **Fail-active restart reconnect**: Fail active jobs uses the same health reconnect poll as Restart and notes that a container restart policy is required (#184).
- **Collections Plex sections**: Settings no longer 500 when loading Plex library sections for Collections (#184).

### Fixed

- **Integration ! after recovery**: Connectivity probe successes clear Settings warnings again; only auth failures (401/403) stay sticky until Test (#184).
- **Boot sync before Arr ready**: Startup sync waits for configured Arr instances (up to ~10 minutes) and skips a hollow pass if they never answer (#184).
- **Fail-active restart reconnect**: Fail active jobs uses the same health reconnect poll as Restart and notes that a container restart policy is required (#184).
- **Collections Plex sections 500**: `/api/collections/plex-sections` no longer passes `refresh` positionally into keyword-only `list_plex_sections` (#184).

### Changed

- **Integration probe loop**: Connection checks keep running after boot (60s until all-green, then every 5 minutes) so late recovery updates badges without a restart (#184).
- **Integration probe after disconnect**: An unhealthy probe returns the loop to the 60s cadence until all-green again (#184).
- **Integration connect error copy**: Probe failures show ``Error while connecting to …`` instead of ``ConnectionError while connecting to …`` (#184).

## [0.13.3] - 2026-11-15

### Summary

- **Execution contract (session holds)**: Long Arr, player, FS, and density work no longer keeps a DB session open the whole time, so lite sync / season density should stop wedging other writers behind lock timeouts.
- **Tasks live poll after Run**: Starting a sync on an already-open page switches onto the 1s live status poll so phase bars mid-fill without a full page reload.
- **Density stub player status**: Season/series density placeholders project status into Plex/Jellyfin/Emby like movies (#175).
- **TV density path refresh**: Existing stubs no longer queue player path refreshes (#181).
- **Lite density once per request**: Density is not re-run on every materialization chunk (#181).
- **Event/lite bulk section skip**: Scoped mats rely on path refresh instead of `bulk_initial` section scans (#181).
- **Full sync path refreshes**: Progressive path batches replace phase and 5-minute section scans (#181).
- **Section fallback default off**: `MEDIA_REFRESH_SECTION_FALLBACK_ENABLED` defaults to false (#181).
- **Projection path fallback**: Misses path-refresh known title folders only; no library-root scan (#181).
- **Art backfill**: No force full-section metadata refresh on completion (#181).
- **NFO backfill**: No force full-section metadata refresh on completion (#181).
- **media_refresh coalesce retry**: UniqueViolation retries coalesce instead of Timer bypass (#181).
- **media_refresh coalesce savepoint**: Coalesce races no longer roll back shared webhook sessions (#181).

### Fixed

- **Tasks live poll after Run**: Starting a sync on an already-open page switches onto the 1s live status poll (via Run click, SSE lifecycle, or a 5s idle status probe). Without that, idle stayed on the 60s history timer so bars only mid-filled after a full page reload.
- **Live pill while sync phases open**: Overall % no longer forces 100% when ``units_total`` is still unknown (FS walk / Arr begin) but phases are working.
- **Full sync early task complete**: Mat-linked art/NFO no longer marks the task done while Arr→calendar phases are still open.
- **Projection fallback without paths**: Status push misses with no title folder no-op (no library-root scan); create-time path refresh and later status passes cover discovery (#181).
- **media_refresh coalesce savepoint**: UniqueViolation during coalesce uses a savepoint so Arr webhook sessions keep unrelated work (#181).
- **media_refresh coalesce retries**: Enqueue races retry up to three times with a short backoff before Timer fallback (#181).
- **Density stub player status**: Season/series density placeholders project status into Plex/Jellyfin/Emby episode title/summary via the on-disk SxxE01 anchor (#175).
- **Full sync Arr progress cadence**: Restore pre-#152 live emits (every batch or ~1.5s) and drop the extra scheduled_sync 3s throttle so instance bars fill during catalog upserts again.
- **Full sync art live timing**: Mat-enqueued art no longer takes over Tasks live while Arr→calendar bars are still open, so Never-off recreate no longer snaps those bars to 100% before Updating.
- **Never obsolete teardown**: Never (and other live-title obsolete reasons) remove placeholders again; the stale-obsolete guard only skips Arr delete-then-quick-readd (#177).
- **Series stats after Never/Pinned**: Series gate apply refreshes `episode_placeholders` so Seasons & Episodes matches season PH chips (#177).
- **Rotated chip edge clip**: Corner chips draw on an offscreen tile before rotate/paste so bake keeps leading glyphs and matches desk placement (off-edge parks still clip).
- **Art refresh DB hold**: `placeholder_art_refresh` loads rows then closes the worker session before HTTP/image I/O so long art batches no longer pin pool connections.
- **Event mat needs locks**: Event-scoped needs-placeholder commits every 10 items, batches art enqueue after the loop, and reports episode/movie progress in stall phases.
- **Mat handler idle session**: `entity_materialization` releases the worker handler connection up front; chunk work uses its own short sessions.
- **Art refresh stuck WORKING**: Watchdog-failed art/NFO batches bump `batches_failed` and close the parent Maintenance run so it does not sit WORKING after the queue drains.
- **Layout studio art determination**: After layout migrate, legacy PLACEHOLDER banner toggles no longer alone mark sidecars stale when `layout_hash` already matches.
- **NFO refresh DB hold**: `nfo_refresh` loads entities then closes before NFO FS and player metadata HTTP.
- **Player metadata batch hold**: Batch projection releases the parent session and uses a short session per placeholder.
- **Watchlist Arr auto-add hold**: Snapshot and enrich, then Arr HTTP with no pooled connection; short write-back afterward.
- **Full/lite mat poster hold**: Needs loops mid-commit and batch-enqueue art instead of poster/TMDB inside the chunk transaction.
- **Watchlist list remap hold**: List load snapshots rows, remaps Arr with no API session, then short-writes `extra`.
- **Entity reconcile session**: Title Refresh releases before Arr wait/sync and before sidecar FS/art; short sessions for status steps.
- **Poster language job hold**: Load IDs, close, TMDB, then short persist per entity.
- **Webhook handler session**: Snapshot EventLog, close, dispatch nested handlers, short finish session.
- **Playback start hold**: Snapshot context, close, then Plex/JF/Arr HTTP with short write-back.
- **Import grace Arr hold**: Probe then release before Arr hasFile HTTP and nested mat finalize.
- **Calendar date refresh hold**: Fetch Arr calendars with no session; short write session for upserts.
- **Series-add episode fetch**: Pull Sonarr episodes before opening the handler session.
- **Queue monitor nudge hold**: Close before RefreshMonitoredDownloads HTTP.
- **Full sync Arr catalog hold**: Catalog and per-series episode GETs run outside the DB txn; writebacks commit per series/batch.
- **Targeted Arr sync hold**: `sync_*_by_ids` and specials backfill fetch Arr first, then short DB write sessions.
- **Lite/startup catalog hold**: Release before Arr catalog GETs; nested targeted syncs use their own short sessions.
- **Orphan cleanup refresh hold**: Close before folder prune FS and player library refresh.
- **Settings save nested sessions**: Release the request session before Arr transplants/reconcile and post-save refresh work.
- **Apply-now enqueue hold**: Snapshot placeholder ids, close, then enqueue NFO/art in short sessions.
- **Density once + short sessions**: Lite/reconcile/tag mats run TV density once after all placeholder chunks, in per-series short sessions with art deferred.
- **Art-needs pure check**: `*_art_needs_refresh` reads sidecars/fingerprints only; no Arr/TMDB localize on the caller session.
- **Policy-fast art defer**: Never/Pinned fast paths call materialization with `ensure_art=False`, then enqueue art with `skip_determination=True`.
- **Lite snapshot session**: Startup lite commits/closes after diff SELECTs before monitored-drift Arr fetches and nested targeted syncs.
- **Targeted sync commit order**: Per-title Arr GET never runs while a prior title's upsert txn is still open.
- **FS scan chunking**: Full and incremental placeholder root scans walk with no session, then upsert/touch in short DB chunks.
- **Calendar dummy swap**: Calendar phase plans variants in a short read, swaps files with no session, then writes status/extra without inline art enqueue.
- **Import grace mat session**: Finalize releases the handler session before nested entity materialization.
- **Playback Arr release**: Live flag refresh, monitor PUTs, and search POSTs commit before Arr HTTP.
- **Episode playback Arr hold**: Episode search matches movie: short plan/write sessions with Sonarr HTTP only while no checkout is held.
- **Playback fallback Arr hold**: Fallback jobs release the claim session before preferred hasFile checks and Arr search; requeue uses a short write session.
- **Series-add detail prefetch**: Episode still/file detail and series art-fill HTTP run before the write session opens.
- **Route to_thread**: Collections meta/preview/explain, Plex OAuth, Arr root/test, and detail Arr tags/TMDB collection leave the event loop.
- **Tag clear Arr PUT**: Policy tag clear closes the read session before Radarr/Sonarr tag updates.
- **Obsolete FS mid-commit**: Obsolete teardown commits (releases FOR UPDATE) before placeholder file cleanup.
- **Orphan prune FS**: Orphan cleanup plans rows, deletes files with no session, then short-writes row deletes before empty-folder prune.
- **TV-only layout art**: Saving a TV poster profile no longer rebakes episode stills (layout filter used to force `art_scope=all`).
- **Episode-only layout art**: Saving an Episode profile skips series/season poster bakes for that refresh.
- **Season poster copy**: When a season uses the series poster and the same overlay, copy `poster.jpg` instead of rebaking every season.
- **Art refresh batch size**: All art refresh jobs use `ART_REFRESH_BATCH_SIZE` (default 25; `LAYOUT_ART_BATCH_SIZE` still honored) so studio bakes finish under the handler watchdog. NFO/status keep `STATUS_JOB_BATCH_SIZE`.
- **Art batch numbering**: Worker claim locks one PENDING job at a time so parallel workers no longer jump by 20 (`1` / `21` / `41`) under `SKIP LOCKED`.
- **Timed-out art batches**: Tasks details mark failed/timed-out art batches amber with a note instead of leaving them as stuck blue working bars.
- **Layout desk preview tokens**: Real-time desk chips refresh with randomize / TMDB preview art (Title, ratings, runtime, and other tokens). Sprite cache was keyed only on chip style, so the poster swapped while Breaking Bad sample text stayed.
- **Layout preview demo ratings**: Preview art drops catalog demo scores (for example Metacritic 78) and uses the selected title’s Arr/TMDB values; sources with no score for that title show —.
- **Layout preview library ratings**: Entering a TMDB id that exists in the library merges Arr ratings onto the desk tokens so rating chips match that title when Arr has them.
- **TV/Episode rating sources**: Designer only offers IMDb for TV and Episode (Sonarr bake data); Movie keeps the full Radarr provider list.
- **TV rating source coerce**: Copy/import onto TV or Episode (and load/normalize) remaps non-IMDb Rating chips to IMDb.

### Changed
- **TV density path refresh**: Existing season/series stubs are not added to `created_paths` unless newly created or relocated (#181).
- **Lite/scoped density once**: TV density runs once after entity chunks, not on every commit chunk (#181).
- **Bulk section skip list**: Event, lite, destination remap, and Arr detach mats skip `bulk_initial` section scans and rely on path refresh (#181).
- **Full sync player refresh**: Progressive path overlap + delayed_final; removed phase initial/final and 5-minute section scans (#181).
- **Section fallback default**: `MEDIA_REFRESH_SECTION_FALLBACK_ENABLED` defaults to false and gates projection miss + optional full-sync end section (#181).
- **Projection fallback**: Unresolved titles path-refresh known title folders only; no library-root escalation; section scan only when the fallback flag is on (#181).
- **Art backfill completion**: Last-batch force full-section metadata refresh removed; batches always path/item refresh rewritten titles (#181).
- **NFO backfill completion**: Last-batch force full-section metadata refresh removed (#181).
- **media_refresh coalesce race**: UniqueViolation on coalesce retries with short backoff instead of immediately falling back to `threading.Timer` (#181).
- **Full-sync art live progress**: Materialization-enqueued art jobs link to the parent full sync (shared Updating bar / completion gate) so create waves no longer sit at 100% with a frozen 0/0 Updating bar until the run snaps done.
- **Arr tag policy on lite/full sync**: Sync stamps Never/Pinned/Auto from Arr tags only; create/delete runs in the normal determination and materialization phases (no mid-sync tag materialize wave). Library tag-clear still applies placeholders immediately.
- **Auto pin sidebar progress**: After the pin debounce, Auto marks Saved on the chip and shows title refresh progress in the library sidebar instead of holding Saving… until reconcile finishes.
- **Never/Pinned sidebar progress**: Fast create/remove also flashes Creating…/Removing… then Done in the library sidebar, even when no reconcile job is queued.
- **DB dual pools**: Separate API and worker SQLAlchemy pools so UI checkouts are not starved by long worker holds.
- **Entity mat claim caps**: Cap concurrent `entity_materialization` jobs, with a tighter cap for `event_series_add`.
- **Background thread pool role**: Maintenance/Settings/watchlist route-spawned daemons bind the worker DB pool so syncs do not starve the API pool.

## [0.13.2] - 2026-11-11

### Summary

- **Layout designer rotation**: Angle presets and a free slider for fills and chips.
- **Fill shape size**: Center plus Shape width/height before angle; oversized shapes for full diagonals.
- **Fill frame border**: Color, opacity, and thickness on all four sides.
- **Fill edge fade**: Per-edge fade depth; faded edges skip their border.
- **Custom text vertical**: Stack characters for vertical chip orientation.
- **Layout chip size scale**: S/M/L presets and max scale are more compact so Large type stays on-poster for typical Text chips.
- **Preview bake sizes**: Mosaic Large / Medium / Small views sized for media-player poster tiles.
- **Vertical chip text clip**: Stacked Custom text uses font metrics and a poster height budget so glyphs no longer clip inside the plate.
- **Vertical chip end pad**: Vertical stacks size and draw from glyph ink boxes so ascent/descent no longer inflate top/bottom fill.
- **Preview bake after tab switch**: Preview bake uses the active Movie/TV/Episode profile instead of a stale header closure.
- **Layout chip text fit**: Same size scale keeps preferred type until the plate would leave the poster, then shrinks so copy never clips.
- **Fill bake opacity**: Translucent fill rectangles match the desk; bake no longer doubles alpha on paste.
- **Fill edge fade hard edge**: Edge fades use a smoothstep ramp on bake and desk so the onset no longer reads as a hard shelf.
- **Fail active jobs and restart**: Advanced Settings control to fail wedged jobs and restart Placeholdarr.
- **Materialization lock fairness**: Chunked mats, shorter lock windows, and stall heartbeats so import/webhooks can finish (#152).
- **Lite sync localized poster lock**: Scoped/lite mat defers TMDB localized poster resolve so art ensure cannot self-block (#170).

### Added

- **Fail active jobs and restart**: Advanced Settings confirmed control and `POST /api/system/jobs/fail-active` mark every PENDING/CLAIMED/WORKING worker job FAILED, then restart Placeholdarr so wedged handler threads drop locks.
- **Layout designer rotation**: Angle presets and a free slider (−180…180) for fills and chips; bake and desk stay in sync.
- **Fill shape size**: Center plus Shape width/height before angle; size can exceed the poster so diagonals cover corner to corner.
- **Fill frame border**: Color, opacity, and thickness on all four sides of the unrotated shape.
- **Fill edge fade**: Per-edge fade depth; a faded edge skips its border automatically.
- **Custom text vertical**: Stack characters for vertical chip orientation.
- **Preview bake sizes**: Mosaic Large / Medium / Small views sized for media-player poster tiles.
- **Layout label sprite API**: Bake-accurate cropped PNG for desk chip ghosts.

### Changed

- **Layout chip size scale**: S/M/L presets and max scale are more compact so Large type stays on-poster for typical Text chips.
- **Handler watchdog timeout**: When `JOB_HANDLER_TIMEOUT_SECONDS` fires, the claim is marked FAILED (not log-only) so the stale-CLAIMED reaper cannot recycle that hang forever.
- **Event-scoped TV density**: Import-grace and other event mats finish core placeholders, then run series/season density in per-series short sessions so filesystem/art work cannot hold `library_catalog_version` / series row locks.
- **Import/event mats skip poster ensure**: Webhook and import-grace materialization keep/retire placeholders and density stubs without `ensure_*_art`; poster work stays on full/lite mat, calendar Coming Soon art, and art refresh.
- **Scoped mat stall heartbeats**: Heartbeats include `last_phase` plus series/episode/movie ids so hangs self-identify without a full log dump.
- **Full-sync materialization chunks**: Library-wide mat commits in batches with lock timeouts so import-grace and webhooks can finish between chunks.
- **Materialization commit size**: Default `MATERIALIZATION_COMMIT_CHUNK_SIZE` is 50 (was 200) for shorter lock windows between bites.
- **Live materialization progress**: Full/lite/startup mat and calendar phases publish running counts during each commit chunk (~3s), not only after each batch finishes.
- **Title Refresh Arr wait**: Polls Arr briefly then defers the worker instead of holding a claim for up to 300s.
- **Worker claim capacity**: Per-type caps, an interactive reserved lane, and higher playback priority over bulk Arr webhooks.
- **Media-server refresh broker**: Coalesces and rate-limits full-section scans; single-title reconcile uses path refresh only.
- **Event-loop offload**: Never/policy/tag-clear and manual Tasks run off the FastAPI loop via `asyncio.to_thread`.

### Fixed

- **Vertical chip text clip**: Stacked Custom text uses font metrics and a poster height budget so glyphs no longer clip inside the plate.
- **Vertical chip end pad**: Vertical stacks size and draw from glyph ink boxes so ascent/descent no longer inflate top/bottom fill.
- **Layout chip text fit**: Same size scale keeps preferred type until the plate would leave the poster, then shrinks so copy never clips.
- **Fill bake opacity**: Translucent fill rectangles match the desk; bake no longer doubles alpha on paste.
- **Fill edge fade hard edge**: Edge fades use a smoothstep ramp on bake and desk so the onset no longer reads as a hard shelf.
- **Preview bake after tab switch**: Preview bake uses the active Movie/TV/Episode profile instead of a stale header closure.
- **Lite sync localized poster lock**: Scoped/lite materialization defers TMDB `localized_poster` resolve until after commits (then the existing poster-language job), so art ensure cannot self-block on `UPDATE series` while idle-in-transaction (#170).
- **Tasks live poll**: Active tasks poll `/api/tasks/status` every 1s again (no 5s mat slowdown); SSE start/finish uses the status patch path; status stays off the stuck-task reconcile hot path.
- **Lite catalog discovery bars**: Discovery publishes progress during Arr catalog fetch heartbeats and targeted title sync so bars move without a manual refresh.
- **Chunked mat stats merge**: Merging per-chunk materialization stats no longer crashes when a prior chunk left a numeric field as `None` (lite sync TypeError mid-run).
- **Worker finish after lock timeout**: DONE/FAILED/deferred is retried after finish-commit `lock_timeout` instead of leaving the row CLAIMED until the stale reaper.
- **Import before catalog row**: Movie/episode import webhooks defer ~30s when the Arr row is not in DB yet, instead of failing 10 times in a tight loop during full sync.
- **Job failure backoff**: Retriable job failures set `run_after` with exponential backoff instead of immediate PENDING reclaim.
- **ARR live progress writes**: Mid-phase progress updates live only (no durable phases persist per tick) and ARR emits are throttled to ~3s so catalog sync is not paced by task_run row locks.
- **Nav during live tasks**: Sidebar/task live ticks no longer full-refetch Activity on every progress seq, which could leave the URL on Logs while the UI stayed on Tasks.
- **Router transitions**: `BrowserRouter` uses `useTransitions={false}` so always-on task polls cannot interrupt SPA navigations (URL change with stuck page body).
- **Live progress cadence**: Tasks UI polls ~1s for short sync phases and ~5s during materialization/calendar, instead of on every SSE seq tick.
- **Stopped sync stats**: Stopping a full/lite sync keeps partial materialization counts on the stopped phase instead of zeros.
- **Never cancels Title Refresh**: Setting Never fails in-flight reconcile jobs for that title and skips new refreshes while Never is set.
- **Import-grace under sync**: Finalize fails fast on row locks and requeues in seconds instead of staying CLAIMED for hours.
- **Claim lifecycle**: Revoke is claim-token scoped; deferrals do not burn `max_attempts`; long handlers heartbeat `updated_at`.
- **Lite/calendar pipeline leak**: Pipeline lock is always released; skipped runs queue a one-shot rerun after full sync.
- **Startup full sync coordination**: Uses the same full-sync flag and pipeline contract as scheduled full sync.
- **Idempotency retries**: Failed media/art/NFO jobs release processed keys so retries are not skipped.
- **Webhook accept**: Persist ingest before returning 200 (off the event loop).

## [0.13.1] - 2026-11-08

### Summary

- **Sonarr season playback search**: Series (and target seasons) are marked monitored before season search so Sonarr no longer rejects with series unmonitored (#141).
- **Live Arr flags on play**: Monitored and has-file are refreshed from Radarr/Sonarr before playback monitor/search decisions.
- **Season mode search choice**: Per season, full missing seasons use SeasonSearch; partial lists use EpisodeSearch (#73, #141).
- **Library reconcile pipeline lock**: Title Refresh defers when lite/full sync holds the shared pipeline.
- **Arted Rating display**: Missing scores show an em dash; 0-10 scores keep one decimal (`5.0`).

### Fixed

- **SeasonSearch series gate**: Season/series play mode turns the series and involved seasons On (and sets monitor-new-seasons to all) before search; reached-end still sets monitor-new-seasons to all (#141).
- **Stale playback Arr flags**: Playback live-refreshes series/season/episode monitored and has-file (and movie monitored/has-file) so suppress and search targets match Sonarr/Radarr.
- **Season mode boundary searches**: End-of-season plays that pull the next season season-search fully missing seasons and episode-search partial current seasons instead of one bulk episode dump (#141).
- **Episode monitor sync**: Local episode monitored is only set for Sonarr ids that accept the monitor PUT; season/series search is skipped if ensuring series monitored fails (#141).
- **Library reconcile pipeline lock**: Title Refresh defers when lite/full sync holds the shared pipeline instead of rematerializing on top of it.
- **Arted Rating missing source**: Missing provider scores show an em dash instead of falling back to IMDb.
- **Arted Rating decimals**: 0-10 scores keep one decimal (`5.0`); a perfect `10` stays `10`.

### Changed

- **Search already-monitored on playback**: Remains episode/movie scoped; setting copy notes that season play mode still chooses season vs episode search from what remains after that filter.

## [0.13.0] - 2026-11-08

### Summary

- **Poster layout designer**: Design placeholder overlays per Movie / TV / Episode and Released / Coming Soon profile.
- **Fill rectangle and placement**: Free bake-px fills, sticky preview guides, and drag-to-place chips.
- **Share layouts**: Copy across profiles; import and export layout JSON.
- **Text date formats**: `{Token:format}` picker for layout Text and Status Updates (including preferred ReleaseDate and Coming Soon stamps).
- **Arted Rating and size**: Logo left/right/above/below/fill; continuous chip size with S/M/L.
- **Calendar Coming Soon art**: Day-rollover and status-flip rebakes for stale CS / New Ep. stamps.
- **Materialization batching**: Webhook deletes/adds queue coalesced jobs; large lite mats commit in chunks (#152).

### Added

- **Poster layout designer**: Settings → Poster Art grid editor for badge, fill rectangles, Text templates, and Rating.
- **Layout profiles**: Twelve keys (`placeholder` / `real` × Released / Coming Soon); bake uses Placeholder; Real is reserved and disabled in the UI.
- **Preview art**: TMDB id or random library pick with live sample tokens for the designer.
- **SeriesStatus label**: Airing / Ended / Canceled / Returning from Sonarr status on TV and episode profiles.
- **Layout import / export**: Download current or all layout JSON; import either file type into the draft (confirm before overwrite).
- **Copy layout to**: Copy the current draft to another timing or media profile (or All); confirm before overwriting a non-empty destination.
- **Text presets**: Quick fills for smart release / next episode, title+year, and media-specific date labels.
- **Custom date formats**: Date tokens and date presets open a format picker (`iso` / `short` / `medium` / `long` / `mdy` / `dmy` / `ymd`) and insert `{Token:format}`. Numeric choices show `MM/DD/YYYY`, `DD/MM/YYYY`, and `YYYY/MM/DD`.
- **Status Updates date formats**: Date tokens in the Status Message Tokens modal use the same format picker and `{Token:format}` rendering.
- **ReleaseDate formats**: `{ReleaseDate:format}` uses the preferred movie release date (or TV air date) with the shared date format picker.
- **Coming Soon stamp formats**: Layout `{ComingSoonOrNewEp:format}` keeps the label (`Theatrical` / `Airing` / `New Ep.`) and reformats the date half.
- **Layout locale framework**: Setting-owned `PLACEHOLDER_LAYOUT_LOCALE` (English at launch) drives overlay/date stamp language; layout JSON stays locale-agnostic for sharing. Settings UI and more locales come later (#161).

### Changed

- **Poster overlays**: Grayscale can be per profile; badge and banner toggles move into layout profiles (seeded from prior settings).
- **Poster layout grid**: Odd snap grids (portrait 25×37, landscape 33×21) so a cell center sits at exact 50%.
- **Art refresh**: Per-profile `layout_hash` / `layout_profile` so unrelated profiles keep their baked art.
- **Layout fingerprints**: Saving a profile only invalidates matching placeholder art sidecars.
- **Layout doc version**: Collapsed to shipped version `1` (interim pre-release docs 2–5 migrate once).
- **Fill rectangle**: Free x/y fill boxes (Horizontal + Vertical bake-px ranges); multiple per profile; replaces Banner / edge / orientation models with migration on load.
- **Layout art refresh scope**: First Apply migrates all placeholder art once; later saves enqueue only changed media kinds (and Coming Soon vs Released where cheap).
- **Layout designer placement**: Drag the selected chip on the sticky bake preview (or keep using bake-px X/Y); crosshair guides follow the chip.
- **Fill rectangle guides**: Sticky preview outlines the selected fill before bake.
- **Fill rectangle drag**: Drag the selected fill on the sticky preview to slide it; width and height stay fixed.
- **Coming Soon chip**: Removed as a placeable element; use Custom text with `{ComingSoonOrNewEp}` (legacy chips migrate on load).
- **Released layout tab**: Designer Default tab renamed to Released (profile key stays `default`).
- **Layout when-to-use**: Centered amber note and tab hover titles explain Released vs Coming Soon (TV uses next unaired episode).
- **Layout placeables**: Add menu is Text, Fill rectangle, Badge, and Rating; other metadata chips become Text templates (`{Title}`, dates, and so on).
- **Layout Text editor**: Token chips move into a Status Updates-style modal; presets stay on the designer panel.
- **Calendar sync Coming Soon art**: After date/status work, rebakes Coming Soon / New Ep. posters whose stamped label is stale (day rollover and status flips), not only ARR date diffs.
- **Layout chip size**: Continuous size slider with S / M / L presets (same row pattern as Center on position).
- **Arted Rating logo**: Left, right, above, below, or fill background; fill opacity fades the logo and fill color only paints the margin around it.

### Fixed

- **Poster layout preview**: Chip labels no longer crash the live preview (RGBA composite).
- **Poster layout designer UI**: Dark-themed selects/color fields and no overflow from the style editors.
- **Poster layout save**: Saving no longer remaps chip positions as if they were on the old 6×9 grid.
- **Discard unsaved**: Designer discard restores the last saved layout instead of wiping to factory seed.
- **Webhook materialization**: Episode/movie file deletes and series/movie adds enqueue coalesced `entity_materialization` jobs instead of holding the webhook worker through a long commit (#152).
- **Lite materialization lock windows**: Large scoped mats commit every `MATERIALIZATION_COMMIT_CHUNK_SIZE` ids and use a short persist `lock_timeout` (#152).
- **Calendar Coming Soon episode thumbs**: Status flips that leave Coming Soon rebake episode stills (no longer dropped by the narrow art-scope still gate).
- **Coming Soon + TV art stills**: Narrow `coming_soon_and_tv` jobs rewrite episode thumbs for ids already in the job (including CS exit), not only while status is still Coming Soon.
- **Status Updates separator preview**: Empty tokens collapse `{Sep}` the same way as live rendering (no stray separator in the modal preview).

## [0.12.6] - 2026-11-06

### Summary

- **Series stats lock stall**: Episode-stats refresh no longer re-triggers itself after commit (was pinning Postgres locks and blocking ARR sync) (#138).

### Fixed

- **Series stats refresh loop**: Updating materialized episode counters no longer re-queues itself via ORM after_commit (that loop held locks on `series` / `library_catalog_version` and stalled ARR sync and episode-delete materialization) (#138).

## [0.12.5] - 2026-11-06

### Summary

- **Premiere date override**: Choose theatrical, digital, or physical for movie NFO `<premiered>` (theatrical default) (#131).
- **Movie and TV request lines**: Separate Request status templates for movies and TV.
- **Status date tokens**: Typed movie release dates and TV series / season / episode dates in the token picker.

### Added

- **Premiere date override**: Nested under Settings → Calendar → Movie release date type; theatrical / digital / physical for NFO `<premiered>`, independent of Coming Soon date type (#131).
- **Movie and TV request lines**: Separate `line.request.movie` and `line.request.tv` templates; legacy shared overrides migrate to both.
- **Status date tokens**: `{TheatricalDate}`, `{DigitalDate}`, `{PhysicalDate}`, `{SeriesPremiereDate}`, `{SeasonPremiereDate}`, and `{AirDate}` available outside Coming Soon-only templates.

### Changed

- **TV token picker**: Groups Series / Season / Episode under TV (series title and premiere, season number and premiere, episode fields plus air date).
- **Advanced message templates**: Always visible on Status Updates (no expand/collapse).

## [0.12.4] - 2026-11-06

### Summary

- **Faster watchlist updates**: RSS is polled about every 10 seconds; only people who changed are fetched (#129).
- **Remember Home switch tokens**: Optional Settings toggle reuses Home switch tokens until Plex rejects them (#128).
- **Watchlist task change detail**: Expand a Watchlist sync run to see titles added/removed and who (#130).
- **Owner-only RSS fallback**: Without friends RSS, a ~5-minute API poll still updates friends and Home (#132).

### Added

- **Remember Home switch tokens**: Optional Settings → Watchlist toggle (under Home sync) stores each Home user's switch token and reuses it until Plex rejects it, then switches again (#128).
- **Watchlist RSS author targeting**: With Plex Pass, friends RSS `author` UUIDs drive a fetch for only those people (Home token/switch when usable, else GraphQL) instead of pulling every watchlist on a feed change.
- **Watchlist task change detail**: Maintenance runs for Watchlist sync list titles added/removed (and who), plus summary counts, when you expand the run.

### Changed

- **Watchlist poll cadence**: Replaces the every-5-minutes schedule with a dedicated ~10s RSS loop; full roster pulls stay on reconcile hours (default 2h), manual, and startup. Without Pass, falls back to a ~5-minute API poll. The Watchlist poll schedule setting is removed.
- **Watchlist sync logging**: Logs RSS change authors, per-user fetch counts, and title-level add/remove lines instead of only coarse start/finish messages.
- **Owner-only RSS fallback**: If owner RSS works but friends RSS does not, keep the 10s owner path and still run the ~5-minute API poll so friends and Home are not stuck waiting on reconcile.

### Fixed

- **Owner RSS false syncs**: Owner watchlist is only fetched when the RSS feed has new item ids, not when the feed file changes without new titles.

## [0.12.3] - 2026-11-05

### Summary

- **Faster Friend+Home watchlist sync**: When the setting to sync Home users is enabled, Friend+Home users sync through Plex Home instead of the slower friend path, at a rate-limit-safe pace (#124).
- **Remove people who left Plex**: Unfriended users, or users no longer part of your Plex Home, show as not found; remove them from the roster to clear them and any titles only they had on a watchlist.
- **Tasks history that stays useful**: Filter by task type so watchlists do not bury other task types; each task keeps its own recent runs; finished runs older than 30 days are pruned.
- **Watchlist orphan titles**: Titles with no remaining watchlist memberships leave the watchlist table on sync (#123).
- **Arr title lookup**: No year appended to search; Skyhook can confirm series aliases when Sonarr is ambiguous (#122).

### Changed

- **Maintenance runs filter**: Activity → Tasks history toggles which task types to show (multi-select, persisted); avoids Watchlist sync flooding the list.
- **Maintenance runs history**: Loads last 30 runs per task type so Watchlist cannot push Full/Lite/Calendar out of the window.
- **Task run retention**: Finished scheduled task runs older than 30 days are pruned (working rows kept).
- **Watchlist roster not found**: People missing from Plex friends/Home on roster refresh are marked not found with a Remove action (confirm warns about titles only they have on a watchlist).
- **Home watchlist setting copy**: Shorter copy; speed vs GraphQL, Home members need not be friends, Pass only to invite regular accounts into Home; still off by default.
- **Home switch rate limit**: Pace Home switches ~8s apart (under the ~10-per-60s window) so a full 15-member Home fits; on HTTP 429 wait until 60s after the oldest switch in that window.
- **Friend+Home fetch**: Unlocked Friend+Home uses Home switch when that setting is on (GraphQL fallback if off, PIN, or no numeric id).
- **Watchlist fetch order**: Friend+Home switches, then Friend GraphQL, then Home switches so GraphQL time refreshes the switch window.

### Fixed

- **Home switch id**: Account switch uses the numeric Plex Home user id, not the hex uuid roster key (fixes HTTP 404 “could not be found in your home” for managed profiles like VBKids).
- **Arr title lookup year**: Movie/series title search no longer appends the release year to the query (year still prefers among exact/alias matches).
- **Series alias lookup (Skyhook)**: When Sonarr title search has no exact/alias hit, Skyhook title search confirms TVDB alternativeTitles (e.g. Physical: Asia → Physical: 100) before falling back to the first Sonarr result.
- **Watchlist orphan titles**: Titles with no remaining watchlist memberships are removed from the watchlist table on sync; Arr catalog and placeholders are unchanged.

## [0.12.2] - 2026-11-04

### Summary

- **Media-server path mappings**: Map remote Plex/player paths to Placeholdarr paths so playback search works across Docker/Windows mounts (#113).
- **Onboarding Plex connect**: Library section IDs are no longer required before connecting Plex on the Players step (#112).
- **Movie placeholder Plex cleanup**: Retiring a movie placeholder clears Plex like series (refresh + empty trash) (#114).
- **Job priority / batches**: Import grace matches interactive priority; smaller NFO/art batches so playback is less starved (#115).
- **Boot sync logging**: Clearer startup-gate messages and guidance when full sync does not run on boot (#116).

### Added

- **Media-server path mappings**: Settings → Paths mappings (Radarr-style remote→local) applied before placeholder-root checks on playback and related paths (#113).

### Fixed

- **Onboarding Plex connect**: Players step can save/connect without Plex library section IDs that only appear on Folders (#112).
- **Movie placeholder leave Plex**: After Arr import retires a movie placeholder folder, Plex is refreshed and empty-trashed like the series path (#114).
- **Playback vs bulk NFO/art**: Import grace jobs use interactive priority; default `STATUS_JOB_BATCH_SIZE` is 100 so workers free sooner for playback (#115).
- **Boot sync messaging**: Quiet boots no longer look like a stuck sync; logs explain missing stub files need Library refresh or a manual full sync (#116).

### Changed

- **Worker startup gate logs**: “Waiting for startup gate” / “gate open” instead of implying a long sync is always running (#116).

## [0.12.1] - 2026-11-03

### Summary

- **Mobile viewport mode**: Framework for mobile-only UI at Tailwind md without changing desktop.
- **Watchlist Arr remaps**: Alias titles need Accept confirm; auto-add leaves them in Queue.
- **Watchlist Library identity**: Presence and links follow the Arr catalog title.
- **Library Watchlist section**: Detail pages show members and alias titles.
- **Arr add placeholder ingest**: Wait for the real *arr webhook instead of a synthetic add job.
- **Watchlist Activity when sync is off**: Empty state with Settings CTA when nothing has synced yet.
- **Watchlist timing columns**: Synced, Accepted, and Rejected timestamps with sort.
- **Watchlist filter roster**: Filter avatars grouped by account type.
- **Watchlist Library cell**: Real / PH / Miss / Future counts with per-instance breakdown.
- **Watchlist By cell**: Full cell opens the watchlisted-by dialog.
- **Watchlist Activity table scroll**: Horizontal scrollbar stays on the visible table panel.
- **Collapsible sidebar**: Icon rail, hover expand, pin.

### Added

- **Mobile viewport mode**: Shared `useViewportMode` / `data-viewport` at 768px so mobile chrome can diverge from desktop.
- **Mobile navigation**: Header menu opens the sidebar as a drawer below md.

### Fixed

- **Arr add placeholder ingest**: Watchlist/Collections adds no longer invent a SeriesAdd/MovieAdded job; placeholders wait for the real *arr webhook so episode lists are not pulled mid-refresh.

### Changed

- **Watchlist Activity when sync is off**: Empty state with Settings CTA if nothing has synced yet; banner and Accept/Reject kept when history exists.
- **Watchlist timing columns**: Synced, Accepted, and Rejected timestamps on Activity tables, with clickable column sort.
- **Watchlist filter roster**: Activity filter avatars grouped by account type (Owner, Home, Friend, and so on).
- **Watchlist Library Future**: Titles with no file/placeholder that are outside the Coming Soon window show as Future instead of Missing.
- **Watchlist Library cell**: Color-coded Real / PH / Miss / Future counts; click for per-Arr-instance breakdown.
- **Watchlist By cell**: Full cell opens the watchlisted-by dialog (not only the avatar stack).
- **Collapsible sidebar**: Icon rail when collapsed; hover expands; pin keeps it open (persisted). Task and reconcile progress stay visible as compact indicators.
- **Watchlist Arr remaps**: Alias titles that Arr maps to a different series/movie need Accept confirm; auto-add leaves them in Queue.
- **Watchlist Library identity**: Presence and Library links use the Arr catalog title (including alternate-title matches).
- **Library Watchlist section**: Movie and series detail show who watchlisted the title and alias names when they differ.
- **Watchlist Activity table scroll**: Horizontal scrollbar stays on the visible table panel instead of only at the page bottom.

## [0.12.0] - 2026-11-01

### Summary

- **Plex Watchlist**: Owner and friends sync into Activity Queue / Accepted / Blocklist.
- **Sign in with Plex**: OAuth Media connection to pick account and server (manual URL/token still works).
- **Watchlist roster**: Friends ∩ server ∩ Home with per-person sync toggles.
- **Watchlist Arr targets**: Per-instance profile/root; Default Arr behavior with per-person overrides.
- **Watchlist settings**: Settings → Watchlist; Plex-only gate like Collections.
- **Watchlist TV monitor**: Accept/episode scope keeps Sonarr flags aligned with density so RSS cannot over-fetch.

### Added

- **Plex Watchlist**: OAuth Media connection, scheduled owner + friends sync, and Activity Watchlist with Queue / Accepted / Blocklist.
- **Watchlist friends sync**: Community GraphQL friends list and per-friend watchlists (default on).
- **Watchlist RSS hints**: Auto-ensure owner + friendsWatchlist RSS (Plex Pass); unchanged feeds skip full pulls until reconcile.
- **Watchlist Home switch (optional)**: Opt-in Home managed-user switch with rate-limit backoff; Home list still overlays avatars.
- **Watchlist Arr targets**: Per-instance profile/root; Accept fans out Will add vs Already on with coverage none / partial / complete.
- **Watchlist roster**: Friends ∩ server shares ∩ Home classification (`owner` / `friend` / `friend_only` / `server_only` / `home`) with unsyncable rows kept visible.
- **Watchlist per-user sync**: Activity → Watchlist People toggles (`PATCH` sync_enabled) and roster refresh without a full title pull.
- **Watchlist Default Arr behavior**: Settings → Watchlist sets the account default; People can override per person (`on_new`).
- **Watchlist friend_only policy**: Settings → Watchlist toggle to include friends without server access (default on).
- **What's New (0.12.0)**: Ack notice for Plex Watchlist and Sign in with Plex.
- **DaysUntilPlusOne token**: Calendar Coming Soon templates can use `{DaysUntilPlusOne}` (DaysUntil + 1) for day-later countdowns when Arr dates are treated as US release days.

### Changed

- **Plex connection change**: Confirm warns to re-select Paths movie/TV library sections when replacing a server (OAuth pick or manual URL change).
- **Watchlist Refresh**: Stays disabled while `watchlist_sync` is running; sidebar shows a live Watchlist sync pill.
- **Watchlist fetch methods**: Owner Discover, friends GraphQL, optional unlocked Home switch; PIN-protected Home and server_only stay blocked in Phase 1.
- **Watchlist settings section**: Settings → Watchlist; sidebar slug `/settings/watchlist` (legacy `/settings/watching` still opens it).
- **Watchlist Plex gate**: Activity Watchlist and Settings → Watchlist stay inactive until Plex is connected (same idea as Collections).
- **Watchlist settings copy**: Global policies only; points admins to Activity → Watchlist for the roster.

### Fixed

- **Watchlist TV monitor vs density**: Episode/season Accept no longer leaves Sonarr seasons fully monitored from lookup defaults; episode scope keeps only the lookahead window monitored so indexer RSS cannot grab the rest of the series.
- **Watchlist roster identity merge**: Friends (GraphQL hex uuid), server shares (numeric id + avatar uuid), and Home users now collapse to one row (`friend` when both friend and on server); owner Home numeric id aliases are pruned.
- **Watchlist Home vs server-only**: Home means on the Plex Home quick-switch list (not a friend); Server only means library share without Home. Home rows show managed / PIN / unlocked.
- **Watchlist TV episode scope**: Accept uses Sonarr pilot, then monitors and searches the first `EPISODES_LOOKAHEAD` episodes (no longer first-season missing search).
- **Watchlist Activity Plex gate**: Empty state follows Settings readiness (`ENABLE_PLEX` + URL), not a leftover retained token after disconnect.
- **Watchlist auto-add overrides**: Disabled or policy-blocked roster people no longer steer Arr behavior for shared titles.
- **Arr add_missing_titles result order**: Results stay aligned with input items so bulk Accept does not mis-pair titles.
- **Corrupt DB bootstrap**: `check_db` only auto-creates when Postgres reports the database does not exist (SQLSTATE `3D000`). Catalog corruption (missing `base/…` files) fails fast with a clear FATAL and holds the process so `restart: unless-stopped` does not CREATE/restart-storm the host.
- **Exists but unusable DB**: If CREATE reports already exists but connect still fails, treat as unrecoverable (no 30x CREATE retry loop).
- **Startup “running” log**: Logged only after the database is reachable, not before bootstrap/`check_db`.
- **Calendar message tokens**: `{ReleaseDate}` and media/episode tokens listed in Status Updates are now populated when Coming Soon messages render (they were allowed in the picker but empty at runtime).
- **Queue Monitor token picker**: Allowed tokens trimmed to `{Sep}` and `{Progress}`; media/episode chips that never had render data are no longer offered.

## [0.11.6] - 2026-10-27

### Summary

- **Task schedules**: Full, lite, calendar, and collections use Interval, Daily, Weekly, Monthly, or Cron.
- **Calendar sync task**: Coming Soon date/status maintenance is scheduled separately from lite sync.
- **Startup**: Dropped Startup ARR sync mode; boot runs overdue full, then lite, then calendar (plus first-full safety).
- **Timezone**: Compose/env `TZ`; Coming Soon and seasonal windows use local civil date.
- **Settings save**: Changing schedules rebuilds APScheduler jobs immediately (no restart).
- **Clock format**: Settings Library sync 12-hour / 24-hour choice drives schedule pickers and next-run clocks.
- **Title refresh countdown**: Single-item library refresh re-applies Coming Soon status after Arr dates sync.

### Added

- **Task schedule modes**: Interval (every N hours), Daily at HH:MM, Weekly on weekdays, Monthly on day-of-month (clamped on short months), and 5-field Cron.
- **Compose/env TZ**: Documented `TZ` for Docker (commented) and local `.env.example`; schedules and “today” use that zone (UTC if unset).
- **Settings timezone note**: Library sync Schedule shows `Timezone: <IANA name>`.
- **Per-recipe run_schedule**: Collection recipes can override the global collections schedule with the same modes (or follow global).
- **What's New (0.11.6)**: Ack notice for compose TZ, flexible schedules, Calendar sync as its own task, and startup overdue catch-up.
- **Clock format setting**: `UI_CLOCK_FORMAT` (12h / 24h) in Library sync for schedule times and Tasks next-run display.
- **Calendar sync schedule**: `CALENDAR_SYNC_SCHEDULE` in Library sync; Tasks row for Calendar sync (default every 12 hours).
- **Cron help**: Click-to-open symbols and examples next to the cron expression field (APScheduler Monday=0).

### Changed

- **Hour-interval migration**: Legacy `*_INTERVAL_HOURS` values migrate into JSON Interval schedules with the same hour count (0 → off).
- **Tasks scheduled table**: Shows schedule label plus absolute next-run clock (app TZ; no zone name suffix).
- **Civil date helpers**: Determination, calendar, overlays, and seasonal windows use app-local today instead of UTC midnight.
- **Branded time picker**: Schedule “At” control matches the chosen 12h or 24h clock format.
- **Library sync settings layout**: Schedule, Placeholder rules, then Tag policies (Settings and onboarding).
- **Tasks collections label**: Shows the effective parent tick (often hourly) when recipes use calendar cadences.
- **Schedule field copy**: Shorter full/lite/collections/calendar descriptions.
- **Lite sync scope**: No longer embeds calendar date refresh / calendar phase (use Calendar sync).
- **Removed Startup ARR sync mode**: Boot catch-up is overdue schedules only (plus first full when needed).
- **Removed Calendar sync interval (hours)**: Replaced by Calendar sync schedule under Library sync.

### Fixed

- **Schedule save lag**: Saving Library sync schedules applies the new cadence without requiring a process restart.
- **Next-run clock zone**: Tasks absolute next-run uses the app `TZ`, not the browser zone.
- **Disabled recipe schedule**: Explicit Disabled overrides stay off the global collections tick (no longer treated as Follow global).
- **Collections schedule column**: Shows Daily / Weekly / Monthly / Cron / Disabled from `run_schedule` instead of always “App default”.
- **Stale collections next-run**: Recipe or settings cadence changes clear the persisted next-run so the new parent tick applies immediately.
- **Monthly short months**: Monthly APScheduler fires use clamped day-of-month (same as next-run math), not raw cron `day=N`.
- **Recipe schedules without global**: Enabled per-recipe schedules still tick when Collections sync schedule is disabled; follow-global recipes stay manual-only then.
- **Title refresh Coming Soon**: Single-item refresh re-evaluates calendar status after Arr date sync so countdown text updates before NFO/player refresh.
- **Calendar history alias**: Latest-run / working lookups treat legacy `calendar_only` rows as `calendar_sync` so overdue and catch-up stay honest after the rename.
- **Calendar sync live phases**: Phase bars mark done after the `calendar_sync` rename (were stuck pending).
- **Schedule migrate keeps Interval**: Legacy hour settings stay Interval every N hours (e.g. 168 stays every 168 hours). A one-shot repair undoes installs that were auto-remapped to Daily/Weekly.

## [0.11.5] - 2026-10-22

### Summary

- **Live sync progress**: Full, lite, calendar-only, and startup runs show phase bars in Tasks and the sidebar pill (same live model as art refresh).
- **Expandable phase counts**: Each phase expands to its own count cards from run start (seeded zeros / —); no separate last-phase-only strip.
- **Real phase totals**: ARR, filesystem, and determination publish real done/total instead of coarse 1/1.
- **ARR instance bars**: Full sync ARR catalog and lite Catalog discovery nest one bar per Radarr/Sonarr instance.
- **Catalog tombstone purge**: Soft-deleted catalog rows are hard-removed after placeholders clear (scoped materialization plus full-sync Catalog cleanup).
- **Stop sync tasks**: Working full and lite sync runs can be stopped from Tasks or the sidebar pill.
- **Delete / re-add hardening**: Tombstone purge and obsolete teardown survive quick Arr delete-then-readd without losing revived titles.
- **Title refresh pill**: Manual single-item refresh keeps live phase bars across reloads, retries poll blips, and continues into follow-up jobs.
- **Collections Visible on**: Create-time stamp only; Collection sync no longer overwrites Plex Visible On.

### Added

- **Live task progress (full/lite/calendar/startup)**: Full sync, lite sync, calendar-only, and startup publish phase bars on `summary.live` (sidebar pill + Tasks). Startup lite reuses the lite live pipeline; startup full seeds the same bar chrome. Art follow-up on a full sync keeps sync bars and merges Determining/Updating instead of replacing live. Collections sync stays off live.
- **Expandable phase counts**: Each live phase bar expands to show that phase’s count cards.
- **Live phase count cards**: Full/lite/calendar sync phases seed zeroed expandable count cards at run start so every phase can be opened before the first progress tick. Phases stay collapsed until expanded.
- **ARR sync instance bars**: Full sync ARR catalog progress shows one nested bar per Radarr/Sonarr instance.
- **Lite ARR instance bars**: Catalog discovery nests one bar per Radarr/Sonarr instance.
- **Catalog tombstone purge**: Soft-deleted movies/series/seasons/episodes are hard-removed after placeholders are cleared (scoped materialization and a full-sync Catalog cleanup phase).
- **Stop full sync**: Working full sync runs show Stop in Tasks and the sidebar pill (same abandon path as art refresh; stops at the next cancel checkpoint).
- **Stop lite sync**: Working lite sync runs show Stop in Tasks and the sidebar pill.
- **Art Updating count cards**: Art refresh seeds Updating count cards from run start (zeroed / —) like other live phases.
- **Title refresh phase bars**: Manual single-item refresh publishes per-phase live bars (Arr, catalog, placeholders, artwork, players) with expandable sidebar progress like other tasks.

### Changed

- **Sync phase bar counts**: Full sync ARR / filesystem / determination publish real done/total (and finished metrics drive the bar) instead of coarse 1/1.
- **Lite sync live progress**: Lite sync uses the same phase tracker as full sync (seeded expandable cards, real done/total, Stop).
- **Shared determination cards**: Full and lite Status determination use the same count cards (evaluated, placeholder exists, not yet aired, air date unknown, tombstones skipped).
- **Determination skip cleaned tombstones**: Full determination no longer walks soft-deleted movies/episodes that have no placeholder left (and are not stuck on obsolete). Delete-path scoped determination is unchanged.
- **Restart vs Stop task reason**: Both stay ``stopped``. Restart shows ``interrupted_by_restart`` under the badge; user Stop omits the redundant ``stopped_by_user`` line.
- **Tasks history row contrast**: Main run rows use a raised surface; expanded phase detail sits on a darker inset so open rows stay easy to collapse.
- **Compact ARR unit labels**: Sidebar instance bars show the instance name on the first line; Arr type and counts share the second line.
- **Metric tile layout**: Count cards reserve two lines for labels and pin the value on the third line so wrapped and short labels align.
- **Collections Visible on**: Visible On applies only when Placeholdarr creates a Plex collection (first create, new Set child, or seasonal delete recreate). Routine Collection sync no longer overwrites it; editor copy spells out those ground rules.

### Fixed

- **Duplicate phase count footer**: Progress sections already shown on expandable live phases (for example Status determination) no longer repeat under the bars.
- **Movie delete activity vs purge**: Movie-deleted result history is written before catalog tombstone purge so the activity row can keep its movie FK.
- **Series delete after purge**: Series delete no longer fails (and retries) when materialization hard-purges the series before the webhook return; already-absent deletes complete as done.
- **Title refresh sidebar pill**: Manual single-item refresh keeps the sidebar progress pill across page reloads (resumes polling the in-flight job).
- **Delete then quick re-add**: Pending movie-deleted materialization is superseded when the same title is re-added; stale obsolete teardown skips live rows; series bulk cleanup skips when the series is no longer soft-deleted.
- **Catalog purge vs re-add**: Tombstone purge locks catalog rows and only hard-deletes when still soft-deleted, so a re-add mid-purge cannot lose the revived row.
- **Series bulk skip fallback**: When series bulk tombstone cleanup skips a revived series, episodes fall back to per-episode materialization instead of being left untouched.
- **Title refresh poll blips**: Transient status poll failures retry before clearing the sidebar pill; follow-up reconcile jobs stay visible after the first job finishes (including across page reload).
- **Obsolete teardown vs re-add**: Movie/episode obsolete cleanup locks the catalog row and re-checks soft-delete before removing placeholders; claimed delete mats can be superseded on re-add.
- **Task live clobber**: Full-sync / placeholder-refresh summary merges no longer overwrite a newer ``summary.live`` from an unlocked stale read.
- **Movie-removed history after re-add**: Delete activity finalize skips writing a removed row when the movie is no longer soft-deleted.
- **Stop during ARR catalog sync**: Full sync honors cancel between Arr titles and committed batches so Stop does not leave a long catalog fetch running after the task is marked STOPPED.
- **Overlapping full sync after Stop**: A new full sync cannot start while another full sync process is still active (even if the Tasks row already shows STOPPED).
- **Stopped phase bars**: Interrupted live phases keep a partial bar from frozen done/total instead of filling to 100%.

## [0.11.4] - 2026-10-20

### Summary

- **Collections**: Leaves Beta with Plex hub Visible on, optional owned-collection delete when removing a recipe, Density-style recipe editor, and list/empty-state polish.
- **Manual title refresh**: After art rewrite, players get an item metadata refresh; the reconcile sidebar uses the same live progress pill as Tasks.

### Added

- **Collections delete from Plex**: Recipe delete confirm can also remove owned Plex collection(s) via `DELETE /api/collections/{id}?delete_plex=true`.
- **Collections Visible on**: Per-recipe (and Collection Set) checkboxes for Plex Visible On; applied on sync via hub promotion. Plex Pass required tip in the UI.
- **What's new (Collections)**: Version-chip notice for Display Visible on and optional delete from Plex when removing a recipe (`since_version` 0.11.4).

### Fixed

- **Manual title refresh posters**: Entity reconcile now calls `refresh_players_after_local_art_rewrite` after rewriting art (path folder scans alone do not update Plex posters).

### Changed

- **Manual title refresh sidebar**: Library reconcile status uses the live-task pill chrome (title, stage, progress bar) instead of the plain footer message.
- **Collections Arrange → Display**: Last recipe card is Display (Arrange plus Visible on).
- **Collections without Plex**: Empty state instead of a disabled recipe list when Plex is not configured.
- **Collections recipe chrome**: Editor blocks use Settings Density framing (shared accent panel, micro-legend titles); major then-filter/pin/display connectors removed.
- **Section legends**: Nested control-group headers (Arrange, Visible on, Settings frame legends) use white instead of muted slate.
- **Collections list Run now**: Last Run keeps the prior timestamp while a run is in progress; the play control shows a spinner instead of replacing the date with Running….
- **Collections list actions**: Play, edit, and delete use the same bordered icon-button chrome as Arr integration slots.
- **Collections delete confirm**: Recipe delete opens ConfirmModal with an optional Also delete from Plex checkbox.
- **Collections list narrow width**: List uses full main width with a fluid table; main scrolls horizontally when content exceeds the viewport (no fixed min-width canvas).
- **Collections Beta label**: Removed from sidebar nav and Collections page header; What's New intro copy no longer calls the feature Beta.

## [0.11.3] - 2026-10-17

### Summary

- **Layered poster overlays**: Grayscale, badge, and banner compose independently (replaces exclusive overlay mode).
- **Poster Art**: Language and overlay settings on one page, with live Movie / TV / Episode previews.
- **Coming Soon drives New Ep.**: One banner toggle for date strips and series/season New Ep. text.
- **Settings Density framing**: Settings pages use stacked accent framed groups.
- **Smarter art refresh**: Skip matching posters; refresh on calendar dates and Coming Soon toggles without always scanning the whole library.
- **Faster art determination**: One catalog load and one overlay check per movie/show before episode stills.
- **Settings Apply now**: Save returns immediately; art work queues in the background and Tasks shows progress.
- **Live task progress**: Art refresh shows determination and updating progress in Tasks and a sidebar pill while the run is working.
- **Stop task**: Stop a working placeholder refresh from the run row or sidebar pill; status shows STOPPED.
- **Art-only refresh premature DONE**: Parent task stays working until art batches actually finish.
- **Missing Arr poster on art refresh**: Empty `remote_poster` re-fetches from Radarr/Sonarr before writing.
- **Stop failure feedback**: Failed Stop keeps the confirm open and shows why it failed.
- **Clear pending intent**: Also clears legacy template/art backfill AppConfig flags.
- **Apply now overlap**: Tracked Apply now refuses to start while a placeholder refresh or full sync is already working.
- **Art needs-refresh localization**: Determination uses the same Arr + TMDB localized poster resolve as the write path.

### Added

- **Layered poster overlays**: Independent grayscale, badge (+ corner), PLACEHOLDER banner, and Coming Soon banner settings. Legacy exclusive overlay mode migrates on startup.
- **Live overlay preview**: Settings and onboarding show the composed Movie / TV / Episode stack.
- **Banner position**: Top or bottom text bars (default top). Badge corners stay independent.
- **Poster Art**: TMDB language and overlays under Settings → Poster Art.
- **Live task progress**: Working art refresh publishes shared live progress (determination, then updating) for Tasks and an expand-up sidebar pill.
- **Stop task**: Stop a working placeholder refresh (art/metadata) from the run row or sidebar pill, with confirm.
- **What's new (0.11.3)**: Startup ack for layered overlays pointing at Poster Art.

### Changed

- **Coming Soon drives New Ep.**: Enabling Coming Soon also shows New Ep. on series/season posters.
- **Settings Density framing**: Paths, Media, Arr, Optional APIs, Playback, Library sync, Calendar, Status Updates, Poster Art, Dummy Video, Advanced, and Security use Density-style framed groups.
- **Art determination**: Art enqueue skips placeholders whose on-disk overlay already matches.
- **Art determination scan**: Bulk-loads catalog rows and checks each movie/show overlay once per pass.
- **Date-driven and toggle art**: Calendar date changes and Coming Soon toggles refresh the affected posters (narrow path refresh when possible).
- **Materializer art after status**: Initial Coming Soon status is applied before the first local poster write.
- **Local art player refresh**: After rewriting posters, refresh those titles on Plex/Jellyfin/Emby.
- **Settings Apply now**: Overlay Apply now returns after save, queues batches quickly, consumes a pending next-full-sync refresh, and keeps Tasks metrics updating.

### Fixed

- **Plex item metadata refresh**: Use PUT for `/library/metadata/{id}/refresh` (GET was 404ing).
- **Settings art-change detection**: Saving an unchanged off bool no longer forces a full art refresh.
- **NFO batch player push**: Mixed rewrite/no-op NFO batches still project every active placeholder in the batch.
- **Art refresh empty Updating**: Updating totals use enqueued placeholders (not the full scan); 0 needed finishes at 100% with Determination kept.
- **Live phase bars**: Task live progress shows a durable bar per pipeline phase (not only the current stage); completed bars stay green at 100%.
- **Art phase skip states**: Settings Apply skips Determining; a full scan with nothing to rewrite skips Updating (`—% · —/—`).
- **Art refresh queued**: While batches wait on workers (e.g. during startup sync), live progress shows Queued instead of a stuck Updating bar.
- **Stop shows STOPPED**: Manual and settings-apply Stop both end as STOPPED (not DONE or FAILED); cancelled art determination no longer finishes as done.
- **Stop freezes live progress**: Clearing batch bars and keeping phase counts at the stop moment; cancelled art batches no longer publish as 100% done.
- **Art live progress races**: Task-run summary updates take a row lock; batch completion increments counters and marks the live bar done in one write.
- **Art progress honesty**: Updating stays below 100% while any batch is working; working bars no longer round 249/250 to a full green bar.
- **Shared overlay meta poison**: Per-poster `layers` stamps in `.poster-overlay.json` so rewriting series art cannot mark season/episode files current without rewriting them.
- **Art-only refresh premature DONE**: Placeholder refresh no longer finishes while art batches are still open when linked jobs are not visible yet.
- **Missing Arr poster on art refresh**: When `remote_poster` is empty, art refresh re-fetches the poster from Radarr/Sonarr before writing (covers titles that gained Arr art after the last sync, including TVDB-only shows with no TMDB id).
- **Stop failure feedback**: If Stop fails, the confirm dialog stays open and shows the error reason (Tasks and sidebar pill).
- **Clear pending intent**: Clearing the unified pending refresh intent also clears legacy template/art backfill AppConfig flags (previously unreachable after the early return).
- **Apply now overlap**: Tracked Apply now / placeholder refresh returns `task_already_running` instead of starting a second run while a refresh or full sync is working.
- **Art needs-refresh localization**: Movie/series/season art determination calls `ensure_localized_poster_current` (Arr fill + language resolve) before comparing on-disk sidecars, matching the write path.

## [0.11.2] - 2026-10-15

### Summary

- **Real library refresh on Arr import**: Path-refresh real Plex/Jellyfin/Emby libraries when Arr reports a file import (on by default).
- **Real library refresh + Plex empty trash on Arr file delete**: Path-refresh on file delete; Plex empties trash after the scan (on by default).
- **What's new (0.11.2)**: Startup ack for real-library refresh (Paths CTA).
- **Import grace vs file delete**: Cancel grace on Arr file delete; abort ticks/finalize when Arr no longer reports hasFile.
- **Import grace interrupt (keep placeholder)**: Mid-grace file delete keeps the placeholder and restores REQUEST (no rematerialize).
- **Playback re-search queue monitor**: Playing an earlier episode no longer stamps NOT_FOUND on a later title mid-download.
- **Rescan libraries**: Forces a fresh Plex section list after libraries are added or removed.
- **Plex edit logs**: Per-item title/summary DEBUG and WARNING lines include series SxxExx or movie title.

### Added

- **Real library refresh on Arr import**: With `REFRESH_REAL_LIBRARIES_ON_ARR_EVENTS` (default on), Arr import webhooks schedule a path-scoped refresh of real media libraries (Plex location match, Jellyfin/Emby Media/Updated) in parallel with placeholder import grace.
- **Real library refresh + Plex empty trash on Arr file delete**: The same setting path-refreshes real libraries on file delete and, for Plex, waits for the section scan then empties trash.
- **What's new (0.11.2)**: Startup ack pointing at Settings → Paths to turn the toggle off if needed.

### Fixed

- **Import grace vs file delete**: Arr file-delete cancels pending import-grace jobs for that title. Grace ticks and finalize abort when Arr no longer reports hasFile (not a local filesystem check), so a mid-grace delete cannot leave `has_file=true` with no placeholder.
- **Import grace interrupt (keep placeholder)**: During import grace, file delete no longer clears `has_placeholder` or rematerializes; it cancels grace and restores REQUEST with player projection on the existing placeholder.
- **Playback re-search queue monitor**: A new playback-triggered Arr search clears stale left-queue / empty-search timers before the queue monitor polls, so an earlier episode play cannot immediately mark a later downloading episode as no qualifying release found.
- **NFO follow-up player push**: When a status job requests player metadata refresh, projection still runs if the sidecar write was a no-op.
- **Rescan libraries**: Reloads the cached Plex client so the library dropdown picks up new/removed Plex sections without restarting Placeholdarr.
- **Plex edit logs**: `update_plex_item_text` DEBUG/WARNING lines include an `item=` label (movie title or `Series SxxExx`) so truncated batch INFO summaries are not the only way to identify a TBA/placeholder edit.

## [0.11.1] - 2026-10-08

### Summary

- **Real-file import-grace plays**: Playing the Arr file during import grace no longer locks placeholder status onto the real Plex library item.
- **Queue monitor wake**: DOWNLOAD / progress status polling starts after playback search commits, so short Usenet grabs are not skipped.

### Fixed

- **Import-grace real path as placeholder**: Paths outside Placeholdarr library roots are treated as real even while `has_file` is still false during import grace, so playback does not re-search or stamp the real Movies/TV rating key as the dummy id.
- **Plex status projection target**: Direct title/summary updates prefer `plex_dummy_id` so a real-library `plex_id` from playback stamping cannot receive locked placeholder status text.
- **Playback Plex id stamp**: Real plays update only `plex_id`; placeholder plays set `plex_dummy_id` (and mirror `plex_id` for legacy readers).
- **Queue monitor NOTIFY race**: `placeholdarr_queue_monitor_signal` fires after the transaction that sets `queue_monitor_active` commits, so the producer no longer wakes into an empty probe and sleeps through the download window.

## [0.11.0] - 2026-10-03

### Summary

- **TV placeholder density**: Episode, season, or series placeholder files, with retire-when and rematerialize prompts.
- **Play-first setup**: Welcome → Profile → Players → Arr → Folders → Playback → More → Appearance; `/setup/preview` mirrors live without saving.
- **Playback filters**: Monitor/search filters apply per library destination (Movies/TV folder paths) under Settings → Playback.
- **Play Actions matrix**: Replaces older multi-instance playback mode toggles with Off / Always / Fallback (placeholder) and Off / Always (real file) per Arr.
- **Lookahead default**: New installs default to 3 episodes ahead (was 5).
- **What's new (0.11.0)**: Startup ack for density, playback filters, and Play Actions (Density & Lookahead CTA; confirm Play Actions under Playback).
- **GHCR latest tag**: Pre-release version tags no longer move `:latest`.
- **Postgres startup**: Images stay on SQLAlchemy 2.0 and the shipped psycopg2 driver.

### Added

- **Play-first onboarding**: Unfinished `/setup` uses Welcome → Profile → Players → Arr → Folders → Playback → More → Appearance.
- **Setup preview**: `/setup/preview` mirrors live Play-first setup with current settings and does not save.
- **What's new (0.11.0)**: Startup ack for TV placeholder density, playback filters, and Play Actions (Density & Lookahead CTA; nudges upgrades to confirm the migrated matrix under Settings → Playback).
- **TV placeholder density**: Settings for how many TV placeholder files to write (episode, season, or series), with retire-when options for season/series placeholders. Series density creates one playable S01E01 placeholder per show; season density creates one sNNe01 placeholder per season that still needs content.
- **TV density apply scope**: Changing density or retire-when prompts Apply now or next full sync; consolidating to Season/Series warns that per-episode placeholders will be deleted.
- **Tracearr thin playback fallbacks**: When a stream webhook has a Plex `ratingKey` but missing path/ids, Placeholdarr asks Plex for Guids and path; series/season density placeholders also resolve via title/path markers and active density rows when catalog kind would stay unknown.
- **DOWNLOAD_UNAVAILABLE status**: When Arr reports `downloadClientUnavailable` or a queue warning/error/failed, Placeholdarr sets a terminal status with a Status Updates message and stops queue monitoring for that title.

### Changed

- **Play Actions matrix**: Replaces the older multi-instance playback mode toggles and Search Behavior controls with one Off / Always / Fallback (placeholder) and Off / Always (real file) matrix per Arr instance. Path match is tried first; Fallback timeout stays under the matrix; ambiguous plays follow Placeholder play.
- **Play Actions placement**: Multi-instance targeting and Shared Placeholder Cleanup sit under Settings → Playback next to dest filters (not Paths), so monitor-only destinations and Arr targeting read as one Playback story.
- **Play Actions upgrades**: Existing installs map the old fallback enable flag and TV real-file / cross-instance modes into the new Always / Fallback lists (movie Real Always stays empty; that path was a noop).
- **Playback dest filters**: Destinations already under Monitor only are greyed out in the search lists so the two filters cannot contradict each other.
- **Density & Lookahead / setup copy**: Points to Play Actions for which Arr instances also search on play; onboarding stacks the Movies and TV matrix columns for readable controls.
- **GHCR latest tag**: Version tags that look like pre-releases (`beta`, `rc`, `alpha`) publish only the version tag; `:latest` is reserved for stable semver tags.
- **Settings section rename**: Former Lookahead settings page is Density & Lookahead (slug `density-lookahead`; `/settings/lookahead` still resolves).
- **Lookahead range default**: New installs default to 3 episodes ahead (was 5). Existing saved values are unchanged.
- **Playback step**: Dest-scoped monitor/search filters sit on Playback after Folders; multi-instance Arr routing nests under them only when a second instance is configured.
- **Retire-when on Profile**: Season/series placeholder retire-when sits below Customize profile; greyed out for episode density. Settings → Density & Lookahead matches.
- **Playback section**: Monitor-only and search filters moved out of Density & Lookahead into Settings → Playback.
- **Playback filters by destination**: Monitor only, search already-monitored, and search future are destination multi-selects (Movies/TV folder paths) instead of global toggles. Existing bool settings migrate after library paths are loaded; dest-list writes defer until folders exist. New destinations stay off until selected.
- **Movie playback filters**: The same destination-scoped Playback filters apply to Radarr plays (movie future uses the preferred Calendar release date).
- **TV play profiles**: Profile step and Settings → Density & Lookahead offer play profiles that pair density with Search mode; Customize profile still edits each setting.
- **Episode density star**: Star says most flexible requesting only when Search mode is Episode; otherwise mostly informational detail.
- **Search future titles on playback**: Destination list for searching not-yet-released titles; default empty (off). Finished installs without a saved suppress value are grandfathered so upgrades do not flip them before dest migration.
- **Search already-monitored titles on playback**: Destination list for re-searching already-monitored titles (migrated from the former suppress toggle).
- **TV density sync detail GETs**: Season/series density skips per-episode Sonarr still and episode-file detail requests; bulk `has_file` / air dates still sync.
- **TV density determination**: Season/series density uses a fast path that marks leftover episode placeholders obsolete and otherwise `not_needed`, without full per-episode placeholder evaluation.
- **Determination Why? order**: Episode explain is Specials → Density → File → Unknown air date → Calendar → Path → Monitored → Shared-instance → Policy. Season/series density or path drift decides early and marks later steps skip. Movie explain is File → Calendar → Path → Monitored → Shared-instance → Policy.
- **Determination Why? deciding step**: Highlight prefers the last step whose outcome matches the final determination, including pass (file state), not only fail/applied.
- **Determination Why? gate icons**: Open or satisfied conditions use pass (green check). Skip (empty circle) is only for steps not evaluated after an earlier decision.
- **Episode status chip**: Rows with no file and no placeholder show Not needed when determination is `not_needed` (density, calendar, monitored, and similar rules); Missing stays for titles that still need a placeholder.
- **Episode status Why?**: The status chip opens the determination explain modal (tip: Why this status?). The separate Why? link next to the pin is removed.
- **Tracearr webhook flatten**: Copies Plex `ratingKey` into `media.ids` so playback resolve can use it.
- **Density pin hover copy**: Under Season density, episode pins are greyed with a tip to pin the season or series instead. Under Series density, episode and season pins are greyed with a tip to pin the series instead.
- **Density wording**: User-facing copy uses episode / season / series placeholder (not stub) in Settings, Lookahead help, rematerialize prompts, pin tips, queue-monitor activity, density filenames, and NFO titles.

### Fixed

- **Density stub path moves**: Changing Library Root or destinations under season/series density removes the previous stub file/NFO before writing the new path so media servers do not keep duplicates.
- **Density stub library counts**: Creating or retiring a density stub refreshes cached series placeholder counts used by library cards.
- **Density stub media refresh**: Scoped materialization that creates or deletes a density stub schedules a TV library path refresh even when episode rows are `NOT_NEEDED`.
- **Postgres startup on SQLAlchemy 2.1**: Pin SQLAlchemy to 2.0.x and use the psycopg2 driver URL so images that resolve newer SQLAlchemy still start with the shipped driver.
- **Playback dest-filter migrate**: Defers writing destination lists until library folders exist, and reseeds search-already-monitored during unfinished setup if a first boot froze empty lists.
- **TV density Apply now pending**: Keeps the rematerialize-pending flag set until the background Apply now run finishes so a crash mid-job can still retry on the next full sync.
- **TV density Apply now pipeline lock**: Apply now rematerialize takes the same pipeline lock as full sync so it cannot run determination/materialization alongside a scheduled sync.
- **TV density apply estimate**: The Apply now count for density changes includes only TV placeholders (movies are excluded).
- **TV density placeholders**: Season/series placeholder creation uses the same dummy video resolution as episode placeholders (`/config/dummy.mp4` fallback), so Apply now no longer fails with `DUMMY_FILE_PATH missing`.
- **Density stub playback status**: Season/series stub plays only project SEARCHING when an Arr search was actually triggered (monitor-only / future suppress no longer flip the stub to SEARCHING).
- **Season detail density stubs**: Season PH counts and policy chips use season stub Placeholder rows under season density (not episode `has_placeholder`).
- **Gated density stub SEARCH_QUEUED**: While startup sync is gated, playing a season/series density stub sets SEARCH_QUEUED on the stub Placeholder (not only episode rows).
- **Gated playback series resolve**: SEARCH_QUEUED falls back to `path_info.series_id` when `_find_series_rows` misses (episode-level TVDB / density stub).
- **Density stub detection respects density**: Season/series stub path helpers ignore leftover stub rows/filenames when `TV_PLACEHOLDER_DENSITY` is no longer season/series.
- **Season density stub path match**: When the played path does not exactly match a stub row, resolve by season from the filename/folder (or webhook season). Do not fall back to the first stub for the show.
- **Playback catalog TVDB**: Episode-level TVDB Guids from Plex/Tracearr match Sonarr episode ids, not only series TVDB.
- **Density placeholder NFO refresh**: Series/season density status changes rewrite the placeholder NFO (and push player metadata); previously only movie/episode placeholders were refreshed, so density files could keep showing REQUEST.

## [0.10.3] - 2026-09-28

### Summary

- **DB_PASS_FILE**: Docker/GitOps secrets for the Postgres password (literal `DB_PASS` still wins).
- **What's New CTA**: Open… dismisses the notice before navigate.
- **Placeholder Sync errors**: Failed art/metadata batches show the real job reason.
- **Dummy Video leave prompt**: Upload no longer trips leave-without-saving from an unrelated field.
- **Art refresh last batch**: No DetachedInstanceError when the final art batch completes.

### Added

- **DB_PASS_FILE**: Read the Postgres password from a file path (Docker/GitOps secrets). Non-empty `DB_PASS` still wins.

### Fixed

- **What's New CTA**: Open… links dismiss the notice (same as Got it) then navigate.
- **Placeholder Sync errors**: Failed metadata/art batches surface their job reason instead of opaque `linked_refresh_job_failed`.
- **Dummy Video leave prompt**: Uploading a video no longer trips leave-without-saving from an unrelated playback-fallback auto-clear.
- **Art refresh last batch**: Capture job id before closing the worker session so completion no longer fails with DetachedInstanceError.

## [0.10.2] - 2026-09-23

### Summary

- **Status Updates / Poster Overlay / Dummy Video**: Placeholder look settings split into three Settings sections.
- **Dummy Video upload**: Upload or reset standard and Coming Soon placeholder videos from Settings.
- **Settings restart**: Restart Placeholdarr from Settings when a save requires it (Docker restart policy).
- **What's new placeholder look (0.10.2)**: Startup ack for the Settings split and Dummy Video upload.

### Added

- **Dummy Video**: Upload or reset standard and Coming Soon placeholder videos under Settings → Dummy Video.
- **Settings restart**: After a save that requires restart, restart Placeholdarr from the Settings header (needs a container restart policy).
- **What's new placeholder look (0.10.2)**: Startup ack for Status Updates / Poster Overlay / Dummy Video.

### Changed

- **Status Updates / Poster Overlay / Dummy Video**: Split status text, poster look, and placeholder videos into three Settings sections.

## [0.10.1] - 2026-09-23

### Summary

- **Arr save validation order**: Catalog transplants/renames wait until Arr settings validation succeeds.
- **Shared destination rematerialize**: Sibling-owned placeholder files are no longer unlinked on dest moves.
- **Playback media ID seeding**: Plex/Jellyfin ids stamp only the path-matched Arr row.
- **Plex lookup sections**: Movie and show lookups scan only matching Plex library types.

### Fixed

- **Arr save validation order**: URL transplants and instance-key renames run only after Arr settings validation succeeds, so a rejected save cannot leave the catalog rewritten.
- **Shared destination rematerialize**: Destination moves no longer unlink placeholder files still referenced by a sibling Arr instance.
- **Playback media ID seeding**: Plex/Jellyfin item ids from playback stamp only the path-matched Arr row, not every TMDB/IMDb sibling.
- **Plex lookup sections**: Movie and show fallback lookups scan only matching movie or TV Plex sections.

## [0.10.0] - 2026-09-23

### Summary

- **More Arrs**: Up to four Radarr and four Sonarr instances; Slot seats with your names; list order sets search priority.
- **Paths destinations**: Optional Arr root → Placeholdarr dest folder + Plex section for separate libraries.
- **Arr identity**: `instance_key` and stable UUID ids; renames and URL transplants keep catalog continuity.
- **Playback search**: Prefer matched library path or fall back through configured instances in list order.
- **Docker PLACEHOLDARR_PORT**: Container listen port honors the env var (#89).
- **What's new**: Startup ack for multilibrary; points to the changelog, invites GitHub issue reports, and notes webhook recopy if errors.

### Added

- **Library destination map**: Optional Arr instance + root folder → Placeholdarr dest folder + Plex section for Movies and TV; empty map keeps single `{LIBRARY_ROOT}/movies` and `tv`.
- **Destination rematerialize**: Saving Library Root or the destination map offers Apply now or Next full sync to relocate existing placeholders.
- **Additional Arr instances**: Default cap raised to 4 per type; webhook stable ids for additional instances use `{type}_{instance_key}`.
- **Destination uniqueness**: Each Arr instance + root folder maps to at most one Placeholdarr destination.
- **Create dest folders**: Saving Paths can create missing Placeholdarr destination folders.
- **Plex section defaults**: Paths can store default Plex library section IDs per destination.
- **Match-by-path search defaults**: Placeholder and real-file search preference defaults to All instances, with an optional Prefer matched library path override.
- **Collections dest tip**: Collections editor notes that Settings → Paths destinations each need their Plex libraries selected explicitly.
- **Instance-key playback search**: Placeholder and TV real-file search/fallback select Arr instances by `instance_key` and walk remaining active keys in config priority order.
- **Arr instance reorder**: Up/down controls on ARR Integrations set search and fallback priority (slot order).
- **Named instance search options**: Placeholder and real-file search preference can target any configured Arr instance using the name you gave it.
- **Prefer matched library path**: Toggle to override the search preference when the played path maps to exactly one library destination.
- **Full sync completion log**: Closing a full sync task run writes an INFO line with duration and placeholder create/remove counts.
- **What's new multilibrary (0.10.0)**: Startup ack for up to four Arrs, Paths destinations, path-aware search fallback, changelog pointer, GitHub issue invite, and webhook recopy if errors.

### Changed

- **Default destinations from Library Root**: Movie and TV folders under Library Root are the default Placeholdarr destinations; the optional dest map only overrides specific Arr roots.
- **Arr identity is instance key**: Catalog, sync, playback, queue, and webhooks route by `instance_key` and list order; persisted `role` / `is_4k` on Arr rows are dropped on save.
- **Stable Arr instance ids**: New Arr slots get a UUID `instance_id` that does not change on rename; existing ids are preserved.
- **Arr rename rewrite**: Saving a renamed Arr instance updates catalog keys (swap-safe), dest map rows, and matching search prefs immediately.
- **Arr URL transplant**: Removing one Arr slot and painting another with that server's URL adopts the removed instance identity (catalog kept); the displaced slot is tombstoned instead of rewritten onto the surviving key.
- **Arr remove by stable id**: Settings save tombstones catalog rows for ``instance_id`` values that left the config, even when an old key alias would have kept them.
- **Long ARR-change sync**: Gate-busy reclaim defers instead of marking the job done; sync heartbeats keep the job claim fresh so a mid-run reclaim is less likely.
- **Arr detach save**: After removing or transplanting an Arr slot, Settings save tombstones catalog rows then enqueues determination and placeholder cleanup so the UI is not stuck on Saving while tens of thousands of episodes are processed.
- **Arr slot name uniqueness**: Distinct server names (and derived keys/aliases) are required per Arr type, with the same inline block pattern as duplicate URLs.
- **Webhook instance ids**: Existing `*_primary` / `*_secondary` (and other saved) ids stay stable; brand-new slots use a UUID `instance_id`.
- **Shared cleanup gating**: Shared cleanup options apply only when two or more instances share a Placeholdarr destination folder.
- **ARR instance copy**: Settings and webhook helpers say up to 4 instances per type; Arr cards use Slot N with your server names; fallback copy describes remaining configured instances in priority order.
- **Import grace cadence**: Accelerated 5-second ticks are off by default; the countdown uses 60-second steps unless `ENABLE_IMPORT_GRACE_ACCELERATED` is set.
- **Full sync follow-up phases**: Art and metadata refresh cards appear on a full sync only when those refreshes were actually requested.

### Fixed

- **Docker PLACEHOLDARR_PORT**: Container listen port honors `PLACEHOLDARR_PORT` / `PLACEHOLDARR_HOST` instead of ignoring them for the hardcoded uvicorn `--port 8000` (#89).
- **Import / queue status labels**: NFO and Plex projection use the Message Center queue lines (including customized `IMPORT_IN_PROGRESS` text) instead of the raw enum token.
- **Multi-instance Arr routing**: Ambiguous legacy `is_4k` no longer selects an Arr endpoint; use `instance_key` (legacy `primary`/`secondary` still map to list slots 1 and 2).
- **Instance-aware dest folders**: Unmapped Arr instances use the default movie/TV destinations from Library Root; extra trees require the dest map.
- **Legacy 4K library folders removed**: `MOVIE_LIBRARY_4K_FOLDER` / `TV_LIBRARY_4K_FOLDER` are dropped on upgrade; use Library destinations for separate trees.
- **Arr instances JSON cleanup**: On boot, strip retired `role` / `is_4k` fields from saved `ARR_INSTANCES_JSON` while keeping keys, ids, and credentials.
- **Reserved Arr instance keys**: Bare names like `primary`, `secondary`, `4k`, and `standard` are rejected so they cannot collide with legacy routing tokens.
- **Legacy 4K Plex section IDs removed**: `PLEX_MOVIE_4K_SECTION_ID` / `PLEX_TV_4K_SECTION_ID` are ignored; sections come from default Paths fields and the dest map.
- **Plex section refresh**: Bulk metadata refresh includes dest-map section IDs and default movie/TV libraries.
- **Bare full sync coverage**: `run_full_sync` without `instance_key` syncs every configured Arr instance and passes per-instance role into folder fields.
- **Arr API key retention**: Saving Arr instances keeps stored API keys when the UI omits them; an empty instance list no longer wipes a non-empty saved config.
- **Plex cache stampede**: Concurrent section list lookups share an in-flight request per section key instead of issuing parallel full scans.
- **Plex ratingKey cache seeding**: Playback webhooks seed Plex and Jellyfin item IDs directly into movie and episode records so player metadata updates bypass library scans.
- **Batched placeholder job deduplication**: Coalesce duplicate `nfo_refresh` requests for the same placeholder within the debounce window.
- **DB pool connection release**: Release database pool connections before Plex, Jellyfin, and Arr network calls during status and art refresh.
- **Instance key self-healing**: Auto-resolve legacy `4k` and `standard` labels to canonical configured instance keys during sync and playback routing.
- **Dynamic queue monitor instances**: Poll download queues and trigger monitored refreshes using each title's Arr `instance_key` rather than the legacy 4K/HD pair.
- **Plex status projection lock**: Title and summary edits lock those fields so Plex agents cannot revert them; a failed reload logs before/after values.
- **Import grace countdown labels**: Accelerated cadence still uses the configured 5/4/3/2/1-minute templates so each tick is a distinct status.

## [0.9.27] - 2026-09-15

### Summary

- **Jellyfin 12 auth**: Modern ``Authorization: MediaBrowser Token=...`` for connection tests and all Jellyfin API calls.
- **Integration warning !**: Client timeouts no longer sticky the Media/ARR Settings badge.
- **Integration warning ! (cancelled setup)**: A failed Test no longer leaves the badge after Cancel.
- **Playback setup modal**: Intro explains why a playback webhook is needed; unchanged selection shows Done.
- **Playback setup footer**: Stable primary button so Cancel does not flash accent yellow when switching sources.
- **Arr catalog timeout**: Full movie/series pulls use the 120s bulk timeout; failed fetches skip removed-from-Arr diffs.

### Changed

- **Playback setup modal**: Intro explains why a playback webhook is needed; unchanged selection shows Done instead of a disabled Save.
- **Playback setup footer**: Keep one stable primary button so Cancel does not flash accent yellow when switching sources.

### Fixed

- **Jellyfin 12 auth**: Send ``Authorization: MediaBrowser Token=...`` instead of legacy ``X-Emby-Token`` (connection test and all Jellyfin API calls).
- **Integration warning !**: Client request timeouts no longer sticky the Media/ARR Settings warning; only connection errors and auth/gateway HTTP failures do.
- **Integration warning ! (cancelled setup)**: A failed connection Test no longer sticky the Settings warning, so Cancel after a bad Test leaves no !.
- **Arr catalog timeout**: Full movie/series pulls use the 120s bulk timeout (not 30s); a failed catalog fetch returns None and skips removed-from-Arr diffs so startup lite cannot treat a timeout as an empty library.

### Added

- **What's new (0.9.27)**: Non-ack catalog notice for Jellyfin 12 auth, quieter connection warnings, and clearer playback setup.

## [0.9.26] - 2026-09-10

### Summary

- **Fetch from TMDB**: Opt-in gate; off keeps Arr posters for faster sync and art refresh.
- **Language**: Fixed TMDB language for library and placeholder posters; exact match only.
- **Original language first**: Optional; original wins over Language, then Arr if neither is available.
- **Localized poster stamps**: `localized_poster` beside Arr `remote_poster` when an exact sought-language hit exists.
- **Poster language backfill**: Setting changes clear stamps and refresh existing art now or at next full sync.
- **Optional APIs**: Collection Sources renamed; TMDB also powers poster language.
- **Integration connection status**: Red ! on Media / ARR settings when a connection fails until Test succeeds.
- **Apply to existing placeholders**: Apply now or Next full sync only (Future only removed).
- **Library posters after art refresh**: Shelf cache and poster ``?v=`` bust when art backfill finishes.
- **Secondary Arr / ARR nav**: Multi-instance controls stay unlocked when a second Arr is saved; ARR Integrations section follows the URL.

### Added

- **Fetch from TMDB**: Opt-in Status Updates / Look and feel gate; off keeps Radarr/Sonarr posters for faster sync and art refresh.
- **Language**: When the gate is on, picks a fixed TMDB poster language; only an exact language match is stored, otherwise Arr stays the fallback so full sync can retry empties later.
- **Original language first**: Optional toggle (when the gate is on) tries each title's TMDB original language before Language, then Arr if neither is available.
- **Localized poster resolve**: Movie/series/season store `localized_poster` beside Arr `remote_poster` when an exact sought-language hit exists; art download and overlays use that URL when present.
- **Poster language backfill**: Changing the gate or language settings clears stamps and refreshes existing placeholder art now or at next full sync; full/lite sync enqueue resolve for empty catalog stamps.
- **Series add season posters**: Series add applies Sonarr season images and resolves poster language before materialization.
- **Integration connection status**: Media and ARR connectivity failures (startup, runtime, or Test) show a red circle ! on Settings / Media / ARR nav and on the failing cards until a successful Test clears them.
- **What's new (0.9.26)**: Startup ack notice for poster language (TMDB key under Optional APIs).

### Changed

- **Optional APIs**: Settings → Collection Sources is renamed; TMDB covers poster language as well as Collections lists, with Trakt and Tautulli grouped under the same page.
- **Apply to existing placeholders**: Save prompt offers Apply now or Next full sync only; Future only is removed so existing placeholders stay aligned with the new settings.

### Fixed

- **Library posters after art refresh**: Art backfill completion busts poster path memo and shelf versions; art writes bump list ``?v=`` so the UI reloads new language posters instead of keeping cached images.
- **Secondary Arr settings unlock**: Shared cleanup / search / playback multi-instance controls stay available when a second Radarr or Sonarr is already saved (no re-Test required each session).
- **ARR Integrations navigation**: Leaving ARR Integrations follows the URL immediately (section no longer stuck until refresh).

## [0.9.25] - 2026-09-09

### Summary

- **Arr tag policies**: Library sync Never/Pinned tag chip lists (defaults `placeholdarr-never` / `placeholdarr-pinned`) drive movie and series placeholder policy on full and lite sync; matching Arr tags always override library chips; when both match, Placeholdarr defaults to Never.
- **Policy tag indicators**: Yellow tag glyph when Arr tags control Never/Pinned; red ! when both match; click opens a modal to clear tags in Arr.
- **Library Arr tags**: Movie and series detail show Arr tags under In Radarr / In Sonarr.
- **Tag policy reliability**: Lite detects tag-only catalog changes; cache bypass, drift apply, entity reconcile, task create/delete counts, and media refresh keep tags honest end to end.
- **Placeholder activity**: Reviving a deleted placeholder logs Created with wall-clock time (not a missed or stale history row).

### Added

- **Arr tag policies**: Library sync Never/Pinned tag chip lists (defaults `placeholdarr-never` / `placeholdarr-pinned`) apply movie and series placeholder policy on full and lite sync; lite detects tag-only catalog changes; matching Arr tags always override library chips; when both match, Placeholdarr defaults to Never.
- **Policy tag indicators**: Yellow tag glyph when Arr tags control Never/Pinned; red ! when Never and Pinned tags both match; click opens a modal to clear one or both tags in Arr.
- **Library Arr tags**: Movie and series detail show Arr tags under In Radarr / In Sonarr.
- **What's new (0.9.25)**: Startup ack notice for Arr tag Never/Pinned policies and library indicators.

### Fixed

- **Lite/full Arr catalog freshness**: Library sync catalog and targeted movie/series fetches bypass the short Arr HTTP cache so tag-only (and other) edits are not missed for up to two minutes.
- **Worker startup**: Restored `set_radarr_movie_monitored` after Arr tag helpers accidentally replaced it, which stopped workers and left Auto policy reconcile jobs hanging.
- **Tag clear follow-up**: Clearing Never/Pinned Arr tags runs determination and materialization immediately instead of only queuing a library reconcile job.
- **Arr tag policy drift**: Lite/full sync also apply Never/Pinned when tags already match in the DB but policy does not (e.g. concurrent library reconcile synced tags without applying policy); entity reconcile applies tag policies after catalog sync.
- **Placeholder activity on revive**: Re-creating a placeholder by reusing a deleted Placeholder row now logs Created in activity history (not only true INSERTs).
- **Placeholder activity timestamps**: Create/delete activity always uses wall-clock action time (not stale ORM ``updated_at``), so a revive after Never is not stamped with the delete time.
- **Placeholder activity on revive**: History inserts are queued until after flush (mapper ``session.add`` mid-flush could drop Created when reusing a deleted Placeholder row).
- **Tag/policy media refresh**: Never/Pinned fast paths (Arr tags and library chips) schedule the same delayed Created/Deleted path refresh as scoped materialization.
- **Lite/full task counts**: Placeholders created/removed from Arr tag policy apply are included in Tasks sync summaries (not only the later materialization pass).

## [0.9.24] - 2026-09-09

### Summary

- **Series placeholder policy**: Auto / Never / Pinned on the series detail meta strip; Never and Pinned gate season and episode chips without rewriting stored child flags.
- **Season placeholder policy**: Auto / Never / Pinned bulk-stamp every episode in that season when the series is Auto; new synced episodes inherit Never/Pinned stamps.
- **Unified boot sync**: One boot decision combines Startup ARR sync mode with overdue lite/full schedules (any full demand wins); the sync scheduler starts only after that finishes.
- **Activity and pin cleanup**: Removed leftover proposed Activity helpers and unused pin preview APIs; library detail uses policy apply only.
- **Build dependency CVEs**: postcss-selector-parser and browserslist lockfile bumps (Tailwind/PostCSS build only).

### Added

- **Series placeholder policy**: Auto / Never / Pinned on the series detail meta strip. Never and Pinned act as a gate: season and episode chips stay visible but locked, and stored child flags are not rewritten.
- **Season placeholder policy**: Auto / Never / Pinned on each season row. All three bulk-stamp every episode in that season when the series is Auto; new synced episodes inherit Never/Pinned stamps.
- **What's new (0.9.24)**: Startup ack notice for series/season placeholder policy and unified boot sync.

### Changed

- **Episode policy under series gate**: Episode chips are greyed and not clickable while the series is Never or Pinned (change the series chip to unlock).
- **Effective episode policy**: Determination, Why?, specials pin bypass, and pinned Coming Soon use the series gate plus episode flags (series Never vetoes; series Pinned still honors episode Never).
- **Season Auto stamp**: Setting a season to Auto bulk-writes Auto onto every episode in that season (same wipe as Never/Pinned), then reconciles.
- **Activity proposed cleanup**: Removed leftover `/activity/proposed` path helpers; old proposed and Operations URLs still redirect to Placeholders or Tasks.
- **Pin API cleanup**: Removed unused force-placeholder and placeholder-policy preview endpoints and the old pin-only set routes; library detail uses Auto / Never / Pinned policy apply only.
- **Unified boot sync**: One boot decision combines Startup ARR sync mode with overdue lite/full schedules (any full demand wins); the sync scheduler starts only after that decision finishes.
- **Startup sync setting copy**: Settings and onboarding describe Startup ARR sync mode as one input to boot alongside overdue schedules (Off does not ignore overdue work).
- **Full sync subsumes lite schedule**: A successful full sync advances both full and lite next-run times.
- **Run now conflicts**: Starting a full sync while lite is already working returns 409 (same as lite while full is working).

### Fixed

- **Overdue schedule clock**: A persisted next-run in the past counts as overdue for boot; it is not cleared by a recent last-run plus interval.
- **postcss-selector-parser**: Lockfile 6.1.2 to 6.1.4 (CVE-2026-9358 / Dependabot #14). Tailwind/PostCSS build only.
- **browserslist**: Lockfile 4.28.2 to 4.28.9 (CVE-2026-73088). Autoprefixer build only.

## [0.9.23] - 2026-09-04

### Summary

- **Placeholder policy**: Auto, Never, and Pinned on movies and episodes; save applies immediately with Creating… / Removing… feedback.
- **Determination explain**: Why? on movie detail and episode rows opens a step-by-step placeholder audit.
- **Pinned Coming Soon**: Pinned titles show countdowns outside the calendar window; missing dates show TBD/TBA; calendar phase keeps days updated.
- **Full sync performance**: Bounded ARR cache, chunked determination and reconcile, bulk Sonarr episode sync, and phase RSS/timing logs.
- **Season mode lookahead**: Lookahead range triggers next-season monitor and search when the first next-season episode enters the window.
- **Playback future episodes**: Suppress-on-playback skips any not-yet-aired episode, not only titles outside calendar lookahead.

### Added

- **Never placeholder**: Block placeholder creation per title; existing placeholders can be removed on sync.
- **Pinned placeholder**: Pin movies and episodes to create a placeholder despite calendar/monitored/specials rules. Does not create a placeholder when a real file exists.
- **Pinned vs shared instances**: Multi-instance sibling behavior follows Shared Placeholder Cleanup settings (no per-title override in the UI).
- **Determination explain**: "Why?" on movie detail and episode rows opens a step-by-step audit of placeholder determination.
- **What's new (0.9.23)**: Startup ack notice for placeholder policy, pinned Coming Soon/TBD, and Season mode lookahead.

### Changed

- **ARR HTTP cache**: Cap size with LRU eviction (512 entries); phase logs report entry count.
- **Determination pass**: Episode full scan runs in 2000-row chunks with commit/expunge; progress logs rows/sec.
- **Placeholder reconcile**: Stream active placeholder rows; chunk movie/episode link updates.
- **Placeholder reconcile cursor**: Validate pass uses ID-chunked queries instead of server-side cursors so mid-pass commits are safe.
- **Sonarr episode sync**: Bulk `/episode?seriesId=` requests use `includeEpisodeFile` and `includeImages` (one call per series); per-id GET only when still art is missing.
- **media_refresh coalesce**: Merge pending delayed_final and overlap_path_batch jobs into one path batch.
- **Phase metric logs**: RSS, ARR cache size, elapsed_s, and rows/sec at phase start/end.
- **Season mode lookahead**: Lookahead range controls when the next season is monitored and searched; the current season is always included.
- **Lookahead settings copy**: Settings and onboarding describe lookahead for Episode and Season modes.
- **Determination explain**: When a title is pinned but a real file is on disk, summary and the policy step explain that calendar, monitored, and sibling rules would be overridden, but no placeholder is needed.
- **Determination explain (policy)**: Why? uses one Placeholder policy step (Auto / Never / Pinned) instead of separate Never and Pin rows.
- **Placeholder policy cycle**: Movie meta strip and episode rows use Auto / Never / Pinned; save after a short pause; sync immediately; no confirm modals.
- **Placeholder policy feedback**: Episodes show Creating… / Removing… on the status chip; movies show the same text beside the pin.
- **Pinned / Never apply**: Create or remove the placeholder immediately from the stated policy (no full Arr reconcile). Auto still runs a full title sync.
- **Pinned placeholder status**: Pinned titles show Coming Soon countdowns outside the calendar window; missing dates show TBD/TBA (e.g. Theatrical TBD).
- **Pinned status refresh**: Saving pin on an existing placeholder updates status immediately; calendar phase includes pinned rows for daily countdown updates.

### Fixed

- **Obsolete settle**: After a placeholder is removed, determination settles to `not needed` instead of staying on `obsolete placeholder`.
- **Playback future-episode suppress**: "Do not search future episodes on playback" now skips any episode whose air date is still in the future, instead of only episodes beyond the calendar lookahead window.

## [0.9.22] - 2026-08-31

### Summary

- **Tracearr playback**: Accept Tracearr JSON webhooks (`instance=tracearr`) for stream start on Plex, Jellyfin, and Emby.
- **Per-player playback notifier**: Each media player chooses Tautulli/native webhook or Tracearr.
- **Tracearr on Emby**: Combined with Tracearr, Emby users hear playback without Emby Premiere (native Emby webhooks require Premiere).
- **Tracearr Jellyfin/Emby SSE**: Tracearr SSE on the media server is required so short placeholder plays are not missed between poll cycles.
- **Playback setup modal**: Media cards open a chooser plus setup steps (Settings and onboarding).
- **Tracearr Automations setup**: Instructions use Automations → Start from scratch, When “A stream is first seen”, Then Send Notification.
- **Plex playback copy**: Playback needs Tautulli or Tracearr (not Tautulli only).

### Added

- **Tracearr playback ingest**: `POST /webhook?instance=tracearr` accepts Tracearr `stream_started` JSON (IDs + subtitle S/E) and drives placeholder search. Requires Tracearr v2.2.4+.
- **Tracearr Automations setup**: Playback setup (Settings and onboarding): JSON destination, Start from scratch, When “A stream is first seen”, Then “Send Notification”.
- **Tracearr setup intro**: One shared message (one webhook for every player); full steps on first Tracearr player, shortened path with expandable steps when Tracearr is already saved on any player.
- **Per-player playback notifier**: Settings keys `PLEX_PLAYBACK_NOTIFIER`, `JELLYFIN_PLAYBACK_NOTIFIER`, and `EMBY_PLAYBACK_NOTIFIER` (defaults keep Tautulli/native).
- **Playback setup modal**: Per-player native vs Tracearr chooser with shared Tracearr URL instructions.

### Changed

- **Plex media card copy**: Playback needs Tautulli or Tracearr; card action is Playback setup (not Webhook URL).
- **Security webhook destinations**: Lists Tracearr once when any player uses it; native URLs only for players on native/Tautulli.
- **Playback setup modal**: Save is disabled when the selected notifier already matches settings; Close dismisses without saving.
- **Media Integrations cards**: Remove connection asks for confirmation before clearing URL and credentials (Settings and onboarding).
- **Playback notifier gating**: When a player is set to Tracearr, leftover Tautulli/native webhooks for that player are ignored.
- **Tracearr setup (Jellyfin/Emby)**: Copy states Tracearr SSE on the media server is required.
- **Tracearr setup (Emby)**: Copy notes combined with Tracearr, Emby users hear playback without Emby Premiere.
- **Tracearr webhook notes**: Document Jellyfin/Emby SSE requirement and Emby without Premiere.

## [0.9.21] - 2026-08-31

### Summary

- **Library detail (Movies)**: Redesigned detail page with overview-first layout, meta facts, Arr status tiles, cast, franchise collection strip, and full-width technical details.
- **Library detail (TV)**: Redesigned detail page with episode progress under Seasons & Episodes, enhanced season/episode rows, and Arr status tiles (`files/total` / Downloaded).
- **Detail API**: Movie and series detail payloads add ratings_display, actors, display_status, paths, episode_stats, season fields, per-instance monitored, and collection_members.
- **Collection strip**: Franchise members from the library plus TMDB-only titles when a Collection Sources key is set.
- **Library sort**: Movies gain year and release-type sorts; TV gains premiere and last-aired sorts.
- **Yellow accent buttons**: Active pills and primary actions on brand yellow use dark on-accent text.

### Added

- **Library detail (Movies)**: Redesigned detail page with overview-first layout, meta facts, Arr status tiles, cast, franchise collection strip, and full-width technical details.
- **Library detail (TV)**: Redesigned detail page with episode progress under Seasons & Episodes, enhanced season/episode rows, and Arr status tiles (`files/total` / Downloaded).
- **Detail API**: Movie and series detail payloads add ratings_display, actors, display_status, paths, episode_stats, season fields, per-instance monitored, and collection_members (DB siblings).
- **Collection strip**: Movie detail shows franchise members from the library plus TMDB-only titles when a Collection Sources key is set (downloaded / placeholder / missing / not in library).
- **Collection strip links**: Library siblings open their movie detail pages; titles not in the catalog open TMDB.
- **Detail ratings**: Scores sit in a mini-card row with IMDb / TMDB / Rotten Tomatoes / Metacritic / Trakt icons; TMDB/Trakt/IMDB values round to one decimal.
- **Library sort (Movies)**: **Year (newest/oldest)** matches *arr-style year + title ordering; **Theatrical**, **Digital**, and **Physical** release date sorts.
- **Library sort (TV)**: **Premiere** and **Last aired** (episodes on or before today) newest/oldest options.

### Changed

- **Library shelf cache**: Refetches when movie rows lack theatrical dates; library list fetches bypass browser HTTP cache (`no-store`) so release-type sort does not stick on title A–Z after API upgrades.
- **Library detail back**: Grid stays mounted while viewing an item so returning from movie/TV detail is instant instead of rebuilding the full shelf.
- **Detail Arr tiles (light)**: Placeholdarr / Radarr / Sonarr status cards use light surfaces and dark text like score cards; icon wells stay dark for contrast.
- **Detail Arr tile titles**: Instance names reserve two lines so status labels align across the row.
- **Yellow accent buttons**: Active pills and primary actions on brand yellow use dark slate text (`--brand-fg-on-accent`) across library, settings, collections, modals, and onboarding.
- **What's new modal**: Notices group under version headers; Got it stays pinned at the top; informational releases (no action required) no longer block startup.

### Fixed

- **Detail trailer**: Radarr YouTube trailer ids open YouTube instead of a relative library URL.
- **Detail API errors**: FastAPI validation payloads no longer surface as `[object Object]` in the detail banner.

### Removed

- **Library card style preview page**: `/library/card-styles` and **Compare all styles** removed; style pills on Movies/TV remain.

## [0.9.20] - 2026-08-30

### Summary

- **Playback setup modal**: Media cards open setup steps for Tautulli / Jellyfin / Emby webhooks (Settings and onboarding).
- **Webhook copy confirmation**: Copy buttons show a checkmark for a couple seconds after a successful copy.
- **Onboarding Look and feel**: Status / poster overlay fields live only on Look and feel, not again on Behavior.
- **Activity layout**: Placeholders + Tasks (infinite scroll, filters, series batches, Active searches); Operations removed from Activity.
- **Activity series-add batches**: Burst “Series added” creates collapse into one expandable row.
- **Activity series create batches**: Same-series Created rows within a few minutes group (sync or SeriesAdd).
- **Activity series delete title**: Tombstone bulk-delete rows show the series name once (not duplicated).
- **Activity reason prose**: Long placeholder reasons stay intact instead of snake_case flattening.
- **Errors page removed**: Mock Diagnostics shell dropped; failed jobs stay on Activity → Tasks, live logs on Logs.
- **Errors API removed**: Unused `GET /api/errors` dropped with the Diagnostics shell.
- **Shared placeholder tombstone**: Deleted-instance Placeholder rows clear path; FS scan will not revive them when a sibling still owns the file.
- **Series stats vs full sync**: Stats refresh waits until full sync ends, then retries with backoff.
- **Full sync row locks**: Series sync fetches Sonarr episode payloads first, then commits after each show.
- **Full sync autoflush**: Season/episode lookups no longer flush a pending series UPDATE.
- **Full sync deadlock retry**: Scheduled full sync retries once after a Postgres deadlock.
- **Library shelf lock wait**: Library payload queries abort after 30s instead of holding a pool slot.
- **Media Integrations configure**: Connect and Configure open an ARR-style modal (Cancel / Test / Save).
- **Collection Sources**: TMDB, Trakt, and Tautulli collection APIs move to Settings → Collection Sources.
- **Media/ARR Test button**: Closing and reopening Configure clears the success check; Save still works when details are already complete.
- **Collection poster titles**: Long titles on collection posters scale down so more of the name stays readable.

### Added

- **Playback setup modal**: Per-player Tautulli / Jellyfin / Emby webhook instructions from media cards.
- **Webhook copy confirmation**: Copy controls swap to a check icon briefly after copying.
- **Activity layout**: Placeholders and Tasks under Activity (filters, day groups, Active searches on Tasks).
- **Activity scroll**: Placeholders append older history on scroll (cursor `before_time` / `before_id`).
- **Activity series-add batches**: Consecutive “Series added” episode creates group into one expandable row.
- **Activity series create batches**: Same-series Created rows within ~5 minutes group regardless of reason (lite/full sync, SeriesAdd, etc.).
- **Activity Active searches**: Tasks shows Placeholdarr-monitored titles above Scheduled (`GET /api/activity/active-searches`).
- **Collection Sources**: Settings sidebar page (after ARR Integrations) for TMDB API key, Trakt Client ID, and Tautulli URL / API key used by collection list sources.

### Changed

- **Plex media card copy**: Playback needs Tautulli; card action is Playback setup (not Webhook URL).
- **Onboarding Behavior step**: Look and feel fields (status updates, projection, poster overlay) no longer appear under Behavior.
- **Activity feed APIs**: `/api/activity/placeholders` and `/api/activity/operations` return `{ items, has_more, next_before_time, next_before_id }`.
- **Activity promoted**: Proposed Placeholders / Tasks replace the old Activity tabs; `/activity/proposed/*` and `/activity/operations` redirect.
- **Activity series delete title**: Series tombstone bulk-delete rows use a single series title; multi-episode bursts expand like create batches.
- **Activity reason prose**: Placeholder Created/Deleted reasons that are already sentences are not snake_case-humanized.
- **Media Integrations configure**: Connect and Configure open a modal with Cancel, Test, and Save instead of expanding a form under the cards.
- **Collection poster titles**: Poster title fallback uses dynamic font sizing so longer names fit better.

### Removed

- **Errors page**: Sidebar Diagnostics shell removed; `/errors` redirects to Logs. Failed jobs remain on Activity → Tasks.
- **Errors API**: Unused `GET /api/errors` removed after the Diagnostics shell was dropped.

### Fixed

- **Shared placeholder tombstone**: Tombstoned Placeholder rows clear `path`; FS scan prefers active siblings and will not revive deleted-instance rows.
- **Refresh all placeholders contrast**: Accent button uses dark on-accent text instead of white on yellow.
- **Activity series delete title**: Tombstone bulk-delete no longer shows `Series • Series` when both title fields are the series name.
- **Activity reason prose**: Long tombstone reasons keep punctuation instead of flattening to spaced words.
- **Media/ARR Test button**: Closing and reopening Configure clears the success check; Save still works when connection details are already complete.
- **Series stats vs full sync**: Episode-stats refresh skips while a full sync is running, fails lock waits in 3s, and backs off up to 60s instead of retrying the same row every couple of seconds.
- **Full sync row locks**: Sonarr full sync fetches episode payloads first, then commits after each series so other queries are not blocked for the whole library pass.
- **Full sync autoflush**: Series/season/episode lookups use `no_autoflush` so a pending series UPDATE cannot deadlock with another writer.
- **Full sync deadlock retry**: Scheduled full sync retries the instance once after a Postgres deadlock.
- **Library shelf lock wait**: `/api/library` sets a 30s lock timeout so a blocked shelf load cannot pin a pool connection for tens of minutes.

## [0.9.19] - 2026-08-26

### Summary

- **Add to Radarr/Sonarr**: Chunks of 20, then **library poll** after a silent *arr import.
- **Add modal progress**: Live per-title status in the add modal.
- **Add tags**: Chips (Enter to add, spaces become dashes); a failed tag no longer aborts the add.
- **Webhook ingest**: Persist is serialized so import-list floods cannot exhaust the DB pool.
- **Seasonal Run now**: Out-of-window runs follow keep / empty / delete instead of filling the collection.
- **Seasonal delete**: Dormant recipes can delete Placeholdarr-owned Plex collections (Sets delete managed children).
- **Missing from catalog**: Preview and recipe list copy (the check is catalog membership).
- **Sidebar**: Selected-tab and hover styling.
- **MDBList ids**: Public JSON `id` is treated as TMDB id.
- **ARR lookup**: Tries TMDB/TVDB/IMDb then a title search.

### Added

- **Add modal progress**: After submit, the form is replaced by a per-title list that flips **Adding…** to a green **Added** (or an error) as each title is found.
- **Seasonal window: delete**: When dormant, a recipe can **delete** Placeholdarr-owned Plex collections (in addition to keep as-is or empty). Collection Sets delete the child collections they manage. Unlabeled same-title shelves are left alone.

### Changed

- **Add to Radarr/Sonarr**: Import chunks of 20. *arr often never returns `movie/import` / `series/import`, so Placeholdarr waits briefly then **polls the library** until titles appear.
- **Placeholder ingest**: Already-in-*arr and reconciled titles still enqueue placeholder ingest.
- **Add tags**: Tags are chips (Enter to add, spaces become dashes); a failed tag no longer aborts the add. API accepts `tags: string[]` (legacy `tag` still works).
- **Webhook ingest**: Persist is serialized (`WEBHOOK_INGEST_CONCURRENCY`, default 1) so import-list `MovieAdded` floods cannot exhaust the DB pool.
- **Collections missing list**: Preview and recipe list describe titles **missing from catalog**, not “not in Radarr/Sonarr” (the check is catalog membership).
- **Sidebar**: New selected-tab and hover styling.
- **Manual Run now (seasonal)**: Out-of-window Run now follows the same keep / empty / delete policy as scheduled sync instead of creating or filling the collection. Last run shows **Kept**, **Cleared**, or **Removed (out of window)**.

### Fixed

- **MDBList ids**: Public JSON `id` is treated as TMDB id.
- **ARR lookup**: Radarr/Sonarr lookup tries TMDB/TVDB/IMDb then a title search (so a bad or missing id does not fail a title Radarr can find by name).

## [0.9.18] - 2026-08-24

### Summary

Collections (Beta) expands with unified **TMDB/Trakt** source cards plus **Tautulli** and **\*arr tags**, **Collection Sets** (one config → many Plex shelves), **ownership-safe** Plex sync (summary footer + ratingKeys), **Validate** for pasted list/page URLs, and portable **export/import** of recipes between installs.

### Action required

**Reconnect existing Collections:** Placeholdarr now tracks Plex collection ownership internally, rather than matching by name. Open each affected recipe and **save** it: you will be prompted to **adopt** the matching collection or rename the recipe. Until you do, scheduled runs for that recipe will fail and leave the Plex collection unchanged. Prefer adopt for collections Placeholdarr already created. If you built the collection in Plex or another tool, rename instead so Placeholdarr does not claim it. Adopting syncs the collection to the recipe, so non-matching items will be removed.

### Added

- **Collection sources**: Unified **TMDB** and **Trakt** source cards with cascading subtypes; Tautulli most popular / most watched (optional `TAUTULLI_URL` + `TAUTULLI_API_KEY`); Radarr/Sonarr tag mirrors (`arr_tag`). Trakt Settings copy notes that creating a Trakt API Client ID currently requires **Trakt VIP**.
- **Collection Sets**: One config fans out to many Plex collections by **genre**, **decade**, **content rating** (age certification — not critic scores), **\*arr tag**, or **release timing** (Upcoming / released this week|month|year|decade, with a shared release-date basis like recipe filters). Include/exclude value selection, title patterns, live preview, and cleanup of stale child collections this set previously managed.
- **Collection ownership**: Synced collections are tracked behind the scenes (labels, summary footer **Managed by Placeholdarr.**, and ratingKeys). Placeholdarr only edits collections it owns. If a same-named collection already exists in a selected library, save asks you to **rename** or **adopt**. Prefer adopt for collections Placeholdarr already created; rename if the shelf was built in Plex or another tool. Adopting syncs membership to the recipe, so non-matching items may be removed.
- **Collection source Validate**: URL/list source cards (TMDB Page, MDBList, Trakt list, AniList, StevenLu, legacy TMDB link types) gain a **Validate** button that resolves the pasted link and shows the title/kind or an error before you run preview. If the collection title is still blank, a successful validate can fill it in.
- **Collection export/import**: Export selected recipes (or Collection Sets) to a portable JSON file, or import a bundle into this install. Runtime fields (ids, last-run stats, Plex ratingKeys) are stripped on export; import rebinds to your Plex libraries and creates new recipes.

### Fixed

- **Tautulli collection source**: Home-stats rows that only expose modern `plex://` (or episode-level agent) guids no longer yield an empty candidate list. Placeholdarr resolves TMDB/IMDb/TVDB ids via Tautulli `get_metadata` and strips a trailing `(Placeholder)` from titles.
- **Collection same-title twins**: Sync no longer creates a second Plex collection with the same name in a library (which produced 0-item counts and linked deletes). Conflicts require rename or explicit adopt.

## [0.9.17] - 2026-08-18

### Summary

Collections (Beta) gains new source types, a unified **TMDB Page** card, explicit **source-level sort**, a TV-specific **Was airing during** year filter, an **unsaved recipe** guard, improved **Plex path refresh** for Docker, and a better **preview** and **Missing-from-ARR** workflow.

### Added

- **Collection sources**: StevenLu (default popular-movies JSON or a custom URL), AniList public user anime lists (GraphQL, throttled), and TMDB person / company / keyword / collection. Paste a TMDB page URL (or numeric id); no in-app search picker.
- **TMDB Page source card**: One unified source block replaces the separate TMDB Person / Company / Keyword / Collection cards. Paste any TMDB page URL and the card detects the type. Company and keyword pages get a **Sort from TMDB** dropdown that controls which TMDB Discover order the fetch uses (popularity, rating, release date, title). Legacy recipes using the older separate types still work.
- **Collection year filter (TV)**: New **Was airing during** mode matches shows whose first–last air years overlap the window (unknown last air = still running). Movies and the default **Premiere year** still use release / first-air year.
- **Unsaved collection recipe prompt**: Leaving the recipe editor (Back, Cancel, Library, or another dashboard page) shows an in-app confirm modal. Closing the browser tab still uses the browser's native leave prompt (not available in all embedded browsers).

### Changed

- **Collection title sort**: Arrange by Title (A–Z) ignores leading *a* / *an* / *the*, matching Library A–Z.
- **Plex collection order**: Synced collections use Plex custom sort and item order from the recipe (Plex previously kept default release-date order, which looked random vs preview).
- **Collection preview**: Catalog sample shows up to 200 selected titles with file vs placeholder outlines. Multi-library recipes mark which Plex libraries each poster is in (filter chips dim the rest). Missing-from-ARR uses the same Arrange sort; **Select first N** matches the recipe max (capped at the add batch).
- **Missing-from-ARR add**: Lookups stay per title; Radarr/Sonarr adds go through `movie/import` / `series/import` (chunks of 100) with a **90s** timeout. Timeouts say the *arr may still add the title. Result titles include year.
- **Plex path refresh**: Path-scoped library scans rewrite Placeholdarr folders onto Plex's library locations (cached in memory from `/library/sections`, filled on connection test or first refresh). Docker mounts like `/placeholdarr/movies` no longer get skipped as unknown paths.
- **TMDB keyword/company sort**: Source fetches now send `sort_by` to TMDB Discover (default `popularity.desc`). Previously this was ignored, so the pool of titles could miss popular items and Arrange by popularity only reordered whatever unsorted pages came back.
- **TMDB source cards simplified**: The Add Source menu now shows **TMDB Page** instead of 4 separate link-type entries. Existing recipes are unaffected.

## [0.9.16] - 2026-08-14

### Action required

**Webhook URLs must be updated.** `POST /webhook` now requires `?apikey=` unless `AUTH_MODE=disabled`. Existing Radarr, Sonarr, Tautulli, Jellyfin, and Emby notification URLs **without** that query parameter will be rejected.

1. Open Settings → Security (or the in-app **What's new** prompt).
2. Use **Webhook URLs** to copy each destination (API key is masked until you reveal).
3. Paste the URL into that service and save.
4. Regenerating the key invalidates every previous URL until you recopy.

Follows **[#61](https://github.com/TheIndieArmy/placeholdarr/pull/61)**.

### Summary

This release makes **dashboard-authenticated webhooks** work: *arr and playback sources are not browser sessions, so they send a dedicated webhook API key. Setup and Security copy buttons include it; the key is hidden in the UI until you reveal. Existing installs get an **Action required** What's new notice; new setup stamps the current version so upgrade-only prompts are skipped.

Collections (Beta) gains **Missing from ARR** add-to-*arr, **rating filter providers**, **sort by rating**, and **multi-library recipes**. Dashboard HTML is no longer cached so a refresh actually loads this UI.

### Security

- **Webhook API key (breaking):** `POST /webhook` requires `?apikey=` (skipped only when `AUTH_MODE=disabled`). View, copy, and regenerate under Settings → Security. Cookie/CSRF login does not replace this key.
- **Masked webhook URLs:** Setup modals and the Security **Webhook URLs** modal hide `apikey=` until Reveal; Copy still places the full URL on the clipboard.

### Added

- **Webhook API key**: `AUTH_WEBHOOK_API_KEY` / Settings payload `webhook_api_key`; `GET/POST /api/auth/webhook-key`. Copy URLs in onboarding, ARR, and playback setup append `&apikey=`.
- **What's new notices**: Tracks `LAST_SEEN_APP_VERSION` and dismissed notice ids. Upgrade messages after a version jump (including skipped releases). Sidebar version chip reopens the catalog. Webhook recopy prompt, then Collections (Beta) intro.
- **Add missing list titles to Radarr/Sonarr**: Live preview **Missing from ARR** (source candidates not in the Placeholdarr catalog, after filters that can run off the list). Year, TMDB genre/language/date, and TMDB/MDBList scores when present. ARR instance/profile/monitored/quality **include** rules treat missing titles as a miss; **exclude** rules treat them as a match. A notice lists filters that cannot be fully applied (certification, studio, non-TMDB ratings, non-premiere release windows). Multi-select add with monitor, search (default off), tag, quality profile, root folder, and one or more instances. Recipe list shows last-run **N not in Radarr/Sonarr** and **+N new**.
- **Rating filter sources**: Movie recipes choose Radarr provider (`imdb` default, `tmdb`, `trakt`, `metacritic`, `rottenTomatoes`) with native scales (0–10 or 0–100); TV recipes use Sonarr’s flat Skyhook score. Optional `min_votes`. Legacy movie rules without `provider` keep the previous best-effort fallback.
- **Sort by rating**: Arrange option `rating` with optional `sort_provider` (movies); missing scores sort last. Independent of the rating filter.
- **Multi-library recipes**: `plex_section_ids` JSON (Alembic `0024`); editor multi-select (same movie/TV type); preview and last-run show per-library in-library counts. `plex_section_id` remains the first target for compatibility. Same collection title is created/updated in each selected library (membership is per library).

### Changed

- **Rating filter defaults**: New movie rating filters default to **IMDb** on a 0–10 scale; editing a legacy rating rule stamps `provider: imdb` when saved from the UI.
- **Dashboard HTML is not cached**: SPA `index.html` is served with `Cache-Control: no-store` so a refresh on `/library`, `/collections`, or Settings loads the current UI. After reconnect, an already-open tab reloads if the JS bundle on disk is newer.
- **Playback webhooks**: Only **Playback Started** is documented and processed. Stop/Resume are not listed in setup.
- **Webhook URL inventory**: Settings → Security **Webhook URLs** opens a modal listing every connected Radarr/Sonarr/Tautulli/Jellyfin/Emby URL for recopy after key rotation.

### Fixed

- **Seasonal window dates**: Month/day pickers clamp invalid days before save; backend accepts `MM-DD` and `YYYY-MM-DD` and reports which of `start`/`end` failed validation.

## [0.9.15] - 2026-08-13

### Summary

This release adds **Plex Collections automation (Beta)**: saved recipes pull titles from TMDB, MDBList, Trakt, or your Placeholdarr catalog, filter and sort them, then sync membership into a Plex collection on a schedule. A new **Collections** dashboard tab provides a block-based editor with **live preview**, per-title **explain**, manual runs, and integration with Activity → Tasks.

It also closes **[#58](https://github.com/TheIndieArmy/placeholdarr/issues/58)** with **dashboard authentication on by default** (stronger than a bare *arr-style login): Argon2id passwords, signed sessions, CSRF, rate limits, and optional reverse-proxy **forward auth**. ARR instance **API keys are redacted** in settings responses. Media Integrations cards gain an **enable/pause toggle** while keeping **Remove connection**.

Also included: **favicon** assets, a shared **toggle switch** component, and **TMDB attribution** in Settings.

### Security

- **Dashboard auth (default on):** first-run / post-upgrade admin account with Argon2id password hashing, signed session cookies (14-day lifetime), CSRF protection on mutating `/api` calls, and login rate limiting.
- **Auth modes:** `builtin` (default), `forward_auth` (trust `Remote-User` / `X-Forwarded-User` only from `AUTH_TRUSTED_PROXIES`), and `disabled` (explicit opt-out; documented as unsafe if the port is exposed).
- **Secret redaction:** `ARR_INSTANCES_JSON` no longer returns plaintext `api_key` values to the browser; blank keys retain the saved server value on save (same UX as other secret fields).
- **Docs:** README Security section and docker-compose port warning for trusted-network / reverse-proxy deployments.
- **Fixes [#58](https://github.com/TheIndieArmy/placeholdarr/issues/58):** unauthenticated dashboard/API credential exposure.

### Collections — overview

Collections let you maintain Plex collections from rules instead of hand-picking titles. Each recipe targets a **Plex movie or TV library**, defines where candidate titles come from, which metadata rules they must pass, how results are ordered and capped, and optional **include/exclude pins**. On each run, Placeholdarr matches candidates to catalog rows, resolves Plex `ratingKey`s, and **creates or updates** the collection (add/remove to match the recipe). Only titles **already in that Plex library** are added; unmatched rows are reported as unresolved.

Typical use: a “Trending this week” or “Recently aired” collection in a placeholder library that stays in sync as your catalog and external lists change.

**Collections feature set:**

- **Sources**: TMDB trending (day/week), popular, upcoming, discover (genres, year, providers, ratings), public TMDB lists; public MDBList lists (no API key); public Trakt user lists; full Placeholdarr catalog pool. Multiple sources union and dedupe by id.
- **Release window**: *Has been released*, *not yet released*, *released in the past*, and *releasing in the next* — with a **based on** date: movies use theatrical / digital / physical release; TV uses series premiere, latest aired episode, or latest season premiere.
- **Filter logic**: Simple mode — AND within a group, OR between groups. **Advanced filtering** — nested AND/OR groups up to three levels deep; single-group recipes flatten to a top-level AND when switching modes.
- **Arrange**: Sort by popularity, release date, latest aired, or title; item limit (up to 500); include pins survive the limit, exclude pins always drop.
- **Pins**: Force-include or force-exclude specific catalog titles via library search (TMDB/TVDB/IMDB ids).
- **Live preview**: Staged pipeline counts (candidates → catalog match → filters → pins → selected → in library) plus a sample poster grid; debounced as you edit.
- **Explain**: Per-title debugger with pass/fail/skip at each stage and a recursive filter verdict tree.
- **Scheduling**: Global `collections_sync` interval (Settings) plus per-recipe override (hourly through weekly). Seasonal **active windows** (`MM-DD` ranges, including wrap-around) with *keep* or *clear collection when inactive*.
- **Tasks**: `collections_sync` in Activity → Tasks (Run now, history); per-recipe Run now from the list.
- **Plex required**: When Plex is not configured or unreachable, Collections shows a banner with a Settings shortcut; **New Collection** and **Run now** are disabled. Existing recipes remain listed.

### Added

- **Dashboard authentication**: Admin setup/login UI, `/api/auth/*` routes, session middleware, CSRF + rate limits, Settings → Security (`AUTH_MODE`, trusted proxies, change password, logout).
- **Collections builder (end-to-end)**: Recipe CRUD API, rule engine, Plex collection sync, TMDB/MDBList/Trakt list clients, `collection_recipe` DB table (Alembic `0022`), and Collections dashboard tab with list view + block editor pipeline (Sources → Filters → Pins → Arrange).
- **Collections Beta label**: Sidebar nav and Collections page header show a Beta chip while the feature stabilizes.
- **Collections API**: `GET/POST /api/collections`, `GET/PUT/DELETE /api/collections/{id}`, toggle, manual run, `plex-sections`, `tmdb-meta`, `builder-meta`, `POST /api/collections/preview`, and `POST /api/collections/explain`.
- **Source blocks**: `tmdb_trending`, `tmdb_popular`, `tmdb_upcoming`, `tmdb_discover`, `tmdb_list`, `mdblist`, `trakt_list`, and `catalog` with per-source limits and multi-source union/dedupe.
- **Filter blocks**: Genre, year, certification, studio/network, monitored, quality profile, original language, instance, release window, and rating — backed by ARR metadata and catalog fields.
- **Advanced filter nesting**: Boolean AND/OR filter trees (depth ≤ 3) with simple/advanced editor modes, recursive explain verdict tree, and validation in the engine.
- **Release window filters**: `has_released`, `not_yet_released`, `within_past`, and `within_next`; movie bases (theatrical, digital, physical); TV bases (series premiere, latest aired episode, latest season premiere) with air-date aggregation for ongoing shows.
- **Pins**: Include (bypass sources/filters, survive limit) and exclude (always removed) with catalog typeahead from the shared library cache.
- **Live preview & explain**: Debounced preview rail with pipeline stage counts, sample posters, and per-title stage-by-stage explain popover.
- **Collections scheduling**: `COLLECTIONS_SYNC_INTERVAL_HOURS` setting; `collections_sync` scheduled task; per-recipe `run_interval_hours` with scheduler tick at the minimum enabled override (`0023` migration).
- **Seasonal active windows**: Per-recipe `active_window` (`start`/`end` as `MM-DD`, `when_inactive`: keep or clear); dormant badge in UI; clear runs once when leaving the window.
- **Plex collection sync** (`plex_collections.py`): Section provider index (cached), ratingKey resolution, create-or-diff membership, last-run summary on each recipe.
- **Settings**: `TMDB_API_KEY`, `TRAKT_CLIENT_ID`, and `COLLECTIONS_SYNC_INTERVAL_HOURS` in the Settings UI; TMDB attribution block under the TMDB API key field.
- **Collections UI theming**: `collectionTheme.ts` with light/dark tokens; responsive editor layout with preview rail.
- **Shared `ToggleSwitch`**: Reusable toggle used in Collections and across Settings/other dashboard controls.
- **Favicon**: `favicon.ico`, 16×16 and 32×32 PNGs, and `apple-touch-icon.png`; served from the dashboard static routes; link tags in `index.html`.
- **Dependencies**: `argon2-cffi`, `itsdangerous`, and `httpx` for auth sessions and tests.

### Changed

- **Collections editor UX**: Advanced filtering toggle; simple mode stores single AND groups as flat rule lists; converting to advanced flattens redundant OR/AND wrappers so rules sit at top-level AND when appropriate.
- **Release window defaults**: New movie release-window filters default to **theatrical** release; dropdown order is theatrical → digital → physical.
- **Dashboard navigation**: New Collections tab; library catalog cache passed through for pin search and explain typeahead.
- **Task scheduler**: Collections sync job respects per-recipe interval overrides; recipe CRUD/toggle refreshes the collections schedule.
- **Media Integrations cards**: Enable/pause toggle on connected Plex/Jellyfin/Emby cards (Settings and onboarding) without opening Configure; **Remove connection** still clears card fields and returns to Connect.
- **Collections without Plex**: Banner + Settings shortcut; New Collection and Run now disabled until Plex libraries are available.

### Fixed

- **Collections preview validation**: Engine accepts movie release-window bases (theatrical, digital, physical) for live preview and saved recipes.
- **Advanced filter toggle**: Empty or linear filter trees no longer grey out the Advanced filtering switch incorrectly.
- **Auth mode dropdown**: `AUTH_MODE` options use `{value, label}` objects so the Security settings select is not blank.
- **Collections nav label**: Beta chip no longer truncates “Collections” in the sidebar.

## [0.9.14] - 2026-06-09

### Summary

This release makes the dashboard **feel live** without hammering the API: **server-sent events** push library version changes and startup-sync status, the **Logs** tab streams new lines in real time, and background polling backs off when SSE is connected. **Library poster requests** stay read-only on the hot path — `poster-grid.jpg` is materialized in a background thread instead of during browser loads.

Large *arr libraries also get more headroom: bulk Radarr/Sonarr HTTP reads now use a **120s timeout** (was 30s) so full sync and catalog fetches are less likely to fail on slow user-share I/O.

### Added

- **Live log streaming**: In-process ring buffer captures formatted log lines; `GET /api/logs` supports `since_id` for incremental tailing and level filtering; `GET /api/logs/stream` pushes new lines over SSE. Cold start falls back to the on-disk log file until the buffer has entries.
- **Dashboard SSE (`GET /api/events`)**: Pushes `startup_sync_complete`, `library_version` (movies/series counters), and periodic pings so the UI can react without polling every tab on a fixed interval.
- **Health and readiness probes**: `GET /api/health` (liveness, no DB) and `GET /api/ready` (includes startup sync gate) for browser reconnect logic and startup UI.
- **Frontend data hooks**: Extracted `useLogsStream`, `useDashboardEvents`, `useApiHealthCheck`, `useActivityFeed`, `useActivityTasks`, `useCalendarData`, `useErrorsFeed`, `useSetupStatusPoll`, and `useStartupReadyPoll` so `App.tsx` owns routing/layout and each tab manages its own fetch/stream lifecycle.
- **Library poster grid backfill**: Background thread creates missing `poster-grid.jpg` beside existing `poster.jpg` for placeholder rows; `GET /api/library/poster` serves pre-materialized files only (no art download on request).

### Changed

- **Dashboard polling strategy**: When SSE is connected, library version checks skip the 60s poll loop (events drive refetch); health and startup-ready probes use exponential backoff and idle when the event stream is up. Tab visibility still triggers catch-up refreshes.
- **Library poster resolution**: Poster path lookup and cache-busting tokens live in `services/library_poster_paths.py`; list/grid `poster_url` values point at the dedicated poster API with stable cache tokens.
- **ARR HTTP timeout**: Shared `ARR_HTTP_TIMEOUT_SECONDS` raised to **120** for bulk movie/series catalog reads, queue-monitor ARR calls, and command polling — reduces read timeouts on large libraries over mergerfs/user shares.

### Fixed

- **CI / Docker frontend build**: `.gitignore` `logs/` no longer ignores `frontend/src/logs/`; `useLogsStream.ts` is tracked so Vite can resolve the import in release builds.
- **TypeScript build**: Setup wizard null-guard for settings payload, Status Updates behavior-wizard section typing, status-messages save-flow scope promise resolution, and minor unused-import / narrowing fixes in library card modules.

## [0.9.13] - 2026-05-29

### Summary

This release makes **large Movies and TV libraries usable in the dashboard**: shelves load on demand, stay cached until the catalog version changes, and no longer block app startup while episode stats backfill runs. You can **sort** by title, year, when a title was added, or last update; header search matches **titles only** for a faster, clearer jump list.

**Spotlight** cards get a cleaner caption (year above title, aligned posters). Changing **calendar lookahead** or specials policy now refreshes **both** movie and TV shelves so Future/Missing filters stay accurate.

### Added

- **Library performance**: Materialized per-series episode stats (`episode_total`, files, placeholders, missing, future) refresh on sync and placeholder changes instead of aggregating all episodes on every `/api/library` request. Library catalog version counters power `GET /api/library/version` and conditional `If-None-Match` responses (304 when unchanged).
- **Per-shelf library cache**: Movies and TV shelves cache independently in the dashboard so switching shelves can show the last loaded catalog immediately when the shelf version has not changed.
- **Library panel extraction**: `LibraryPanel` component for Movies/TV shelves with alphabet sections and card style controls. Removed the 1000-item API cap (full shelf load up to 50,000 rows).
- **Library sort (Movies / TV)**: Toolbar sort control with title (A–Z / Z–A), year, **Added** (newest / oldest), and recently updated. Movies and TV remember their own sort in the browser session. Title sorts keep A–Z section headers and the letter jump rail; other sorts use a flat list.
- **Library catalog timestamps**: `/api/library` rows include `created_at` and `updated_at` (ISO) so the dashboard can sort by when Placeholdarr first indexed a title and when it last changed.

### Changed

- **Series stats backfill no longer blocks HTTP startup**: Materialized episode stats backfill runs in a background thread after DB init so the dashboard can accept requests immediately. Library reads use a bulk SQL aggregation for series that are not backfilled yet, so the TV shelf can load from existing catalog data while backfill continues.
- **Library load on navigation**: Movies and TV shelves fetch when you open that page (or on hard refresh), not on the global 5s dashboard poll. Returning to a shelf uses the in-memory cache when `movies_version` / `series_version` are unchanged. Tab focus and a 60s version check call `GET /api/library/version` and refetch the catalog body only when a version counter changes; on the Library tab the 5s loop is limited to `GET /api/settings/status`. The cache is invalidated after sync tasks and settings saves that affect the catalog.
- **`GET /api/library`**: Returns `total` and `version` alongside `items`; TV loads read precomputed series stats instead of scanning every episode row.
- **Header library search**: Matches **titles only** (movies and series names). Shelves always load the summary catalog (no full overview payload while typing in search).
- **Spotlight library cards**: Year is centered above the title; the Film/Series line under the title is removed. Titles use the same shrink-to-fit band as Stack cards so caption height is fixed and posters align across a row.
- **Added sort semantics**: **Added** uses Placeholdarr `created_at` at full timestamp resolution, with database `item_id` as a tiebreaker when two titles share the same second. Merged standard/4K rows use the earliest `created_at` across instances.

### Fixed

- **Added sort on dual-instance titles**: Merged movie/series grid rows now sort by the earliest Placeholdarr insert time across Radarr/Sonarr instances, not only the canonical instance row.
- **Library version after lookahead settings**: Changing calendar lookahead or include-specials policy now bumps both movie and series catalog versions so Movies filters (Future/Missing) refetch instead of serving a cached shelf with stale flags.
- **Stats refresh under lock contention**: When series stats refresh cannot acquire the advisory lock, pending series updates and shelf version bumps are queued and retried instead of being dropped after commit.

## [0.9.12] - 2026-05-28

### Summary

This release makes the **Library** the center of the dashboard: browse movies and TV with new card layouts, optional list view, and clearer posters while placeholder art work runs in the background. You can **refresh a single title** from its detail page without kicking off a full-library sync, and **full/lite sync runs** now show step-by-step progress in Activity so long jobs are easier to follow.

**Placeholder art** is split from metadata refresh. Choose how posters look in Plex (raw, grayscale, banner, or badge); art files are written beside placeholders and players pick them up after a library scan. **Status message and overlay changes** can apply immediately or on the next sync, with dedicated task rows when you choose Apply now.

If you run large libraries, you should see fewer redundant poster rewrites, full-sync tasks that actually finish when art batches complete, and settings that survive restarts as expected.

### Added

- **Library card layouts and controls**: Five grid styles (Polaroid, Framed, Reveal, Spotlight, Stack) plus list view, adjustable card size, and a **Card styles** preview page. Library opens at **Movies** by default after setup; Movies and TV use separate shelves with saved filters.
- **Library poster serving**: Dashboard grids prefer raw catalog art (`poster-grid.jpg`) when composited overlay posters are enabled, so library tiles stay clean while Plex/Jellyfin/Emby keep using `poster.jpg`.
- **Library entity reconcile (scan & refresh)**: Movie, series, and episode detail **Refresh placeholder** enqueues a forced `entity_reconcile` job: Radarr/Sonarr **Refresh** (with command polling), syncs that title from *arr, then runs scoped placeholder truth, determination, materialization, NFO/art sidecars, path-scoped media-server refresh, and per-item player metadata — without requiring an existing placeholder or triggering a full-library Plex `force=1` scan. The UI polls `GET /api/library/reconcile-jobs/{job_id}` and shows live `step_label` text beside the button.
- **Unified placeholder refresh intent and tasking**: Added `PLACEHOLDER_REFRESH_PENDING` (JSON) to merge metadata/art/template refresh intent across settings and message saves, with `future`/`next_full_sync`/`now` apply-scope handling routed through one backend entry point.
- **Manual and scoped placeholder refresh actions**: Manual `placeholder_refresh` task runs (`metadata`, `art`, or both) plus library-scoped POST actions for movie/series/episode detail views to queue targeted refreshes without forcing a full sync.
- **Placeholder art refresh (decoupled from NFO)**: Batched `placeholder_art_refresh` jobs write local `poster.jpg`, `folder.jpg`, `seasonNN-poster.jpg`, and episode `*-thumb.jpg` beside placeholders. Overlay mode controls compositing vs raw download; files are still written when overlay is off. Full sync and overlay setting changes queue a bulk backfill; lite sync scopes art to touched rows; materialization writes art inline on create. When the last bulk batch finishes, Plex TV/movie libraries refresh with forced metadata (`force=1`); Jellyfin and Emby run library scans.
- **Placeholder poster overlay setting**: `off`, grayscale, top banner, or corner Placeholdarr badge — downloads poster/still art, composites the chosen treatment, and writes local JPEGs beside placeholders.
- **TV season poster art for placeholders**: Sonarr sync requests `includeSeasonImages` and stores per-season `remote_poster` URLs. Art refresh writes Sonarr-style `seasonNN-poster.jpg` (and `season-specials-poster.jpg`) at the series root, with series-poster fallback when a season has no dedicated image.
- **Full sync phased task runs** (`services/task_run_phases.py`): Full sync records explicit phases — ARR catalog sync, filesystem scan, status determination, placeholder materialization, calendar status, art refresh, and metadata refresh (when template backfill is pending) — with per-phase timings and metrics in `scheduled_task_run.summary`. The task row stays **WORKING** until art (and any NFO backfill) jobs finish, then closes with a single wall-clock end time.
- **Tasks UI — expandable phase detail**: Queue/history rows expand to show each phase with start/end times, duration, status badge, and metrics (including art batch `N / M` and poster/still counts). In-progress runs show a live elapsed duration; finished runs can show wall-clock duration when art ran after the main sync steps.
- **Filesystem scan phase metrics**: Show files walked and placeholder media files found (not only “new paths indexed”), with a human **Status** instead of raw `ok`.
- **ARR catalog sync phase metrics**: Radarr rows show movie counts only; Sonarr rows show series/episode counts only (no misleading zeroes for the other type).
- **Interrupted task runs**: On app restart, any `scheduled_task_run` left `working` is marked **failed** (`interrupted_by_restart`) so manual sync is not blocked. `POST /api/tasks/abandon` abandons stuck runs without another restart.
- **Activity — Tasks, Operations, Placeholders**: Activity splits into three sidebar pages (Placeholders default, Tasks, Operations). Tasks shows scheduled full/lite sync (defaults weekly / 12h), run history with startup/manual/scheduled triggers, and Run now confirmations. Lite sync copy notes it includes calendar date refresh and Coming Soon updates. Operations is the live event feed without scheduled sync noise.
- **Poster overlay style previews**: Settings → Status Updates includes an expandable **Overlay style examples** panel (sample TMDB poster with grayscale, top banner, and corner-badge treatments) so you can compare modes before triggering refresh.
- **Onboarding — Look and feel**: New wizard step for placeholder status updates, projection mode, and poster overlay mode (with the same overlay previews). Defaults: status updates **All**, project status into **Both**.

### Changed

- **Library entity reconcile · *arr step**: Reconcile now triggers only Radarr/Sonarr **Refresh** (`RefreshMovie` / `RefreshSeries`), matching the in-app entity refresh button. The previous explicit **Rescan** command is no longer queued (that matched **Refresh & Scan** and forced disk I/O even when *arr is set to rescan manually or never). If your instance is configured to rescan after refresh, *arr may still run a scan on its own schedule.
- **Library entity reconcile logs**: Reconcile jobs now log with the title in view (`Library reconcile · Movie · …`) at each step, and scoped determination/materialization lines include the same subject when triggered from library refresh.
- **Full sync follow-up policy**: Full sync now consumes unified pending placeholder refresh intent instead of always forcing art refresh plus separate metadata flag paths, reducing duplicate backfill trees and keeping follow-up behavior consistent.
- **NFO sidecars are metadata-only**: Movie, TV show, and episode NFOs no longer include `<thumb>`, `<art>`, `<poster>`, `<fanart>`, or `<banner>` tags. Plex/Jellyfin/Emby pick up local JPEGs via library refresh and Sonarr-style filenames, not NFO art references. Run **Metadata Refresh** only when status templates or text fields change; **Full sync** queues art reconcile separately.
- **Placeholder poster overlay setting**: Description updated — local art files are always written when remote URLs exist; overlay mode only changes treatment (grayscale/banner/badge vs raw download).
- **Full sync pipeline layout**: Calendar date refresh, filesystem scan, determination, materialization, and calendar/orphan cleanup run as separate tracked phases instead of one opaque “self-healing” block. Template/NFO backfill on full sync is optional (pending flag only); art backfill is always queued when active placeholders exist.
- **Art skip / regen stability**: `.poster-overlay.json` tracks per-artifact `source_url` and `source_kind` (still vs fanart, season vs series fallback) so episode stills are not regenerated when only the DB URL field changes from fanart to still. Logo overlay stamp uses a **content hash** of the SVG (not file mtime) so container restarts do not force a full poster rewrite.
- **Top banner overlay typography**: Bundles **Space Grotesk Bold** (same family as onboarding `font-headline`) in the image so top-banner “PLACEHOLDER” text renders at the requested size instead of Pillow’s tiny default bitmap font on slim Python images. Banner proportions are slightly larger for legibility in Plex grids; changing the font or layout bumps the overlay stamp so art refresh can regenerate posters.
- **Art bulk completion order**: Last art batch marks the full-sync task **DONE** before firing Plex/Jellyfin/Emby section refresh HTTP (refresh is fire-and-forget; we do not wait for Plex library scans to finish).
- **ARR Integrations — shared placeholder cleanup**: Split the shared-folder cleanup setting into separate Radarr and Sonarr controls (two-column layout, first under behavior options). Legacy `MULTI_INSTANCE_SHARED_PLACEHOLDER_CLEANUP` values still apply when the new keys are unset.
- **Shared placeholder cleanup (aggressive mode)**: “Remove when any instance has a real file” now applies across sync and materialization, not only on-disk delete: when a sibling instance has `has_file` for the same TMDB id or TVDB+season+episode, other instances are marked `not_needed` and stale placeholders are cleaned up instead of recreated on the next sync.
- **Task schedule persistence**: Next run times for full/lite sync are stored in AppConfig and survive restarts; manual and scheduled completions reset the interval from completion time (no boot-time stagger).
- **Task queue progress**: Task history rows expand to show phased progress sections (nested `progress.progress.sections` supported). Scheduled-task cards show elapsed time while a run is still working.

### Fixed

- **Playback search suppression toggles**: “Do not search already-monitored episodes” only applies when that setting is enabled (default off searches the full target set again). Lookahead settings are reordered (Monitor only first); the two filters grey out while monitor-only is on and restore their prior on/off state when monitor-only is turned off.
- **Startup task abandon**: Orphaned working runs were not cleared on restart because `Job` was missing from `task_run_history` imports (`name 'Job' is not defined`).
- **Episode art skip**: Episode stills in the same season folder shared one `episode_thumb` entry in `.poster-overlay.json`, so each run rewrote ~10k thumbs; meta keys are now per file (`episode_thumb:<basename>-thumb.jpg`).
- **Full sync stuck WORKING after art finished**: Art completion now calls `finalize_art_backfill_phase` (was missing in the art reconciler’s “run complete” path). Follow-up job checks count only **PENDING** / **CLAIMED** jobs, not **WORKING**, so the last art batch no longer blocks itself when closing the task. `accumulate_art_backfill_counts` and `reconcile_stuck_art_backfill_tasks` (on Tasks API load) repair runs where all batches finished but the parent row stayed open, including when the art phase is already **Done** but the task is still **Working**.
- **Corner badge overlay**: Uses the real Placeholdarr mark exported from `Placeholdarr_yellow.svg` (replacing the temporary block-letter asset) and places the badge in the **bottom-right** corner (avoids Plex’s unwatched-episode count on TV posters). Poster regeneration runs automatically when the logo asset or layout stamp changes.
- **Placeholder refresh intent**: Template-only future saves no longer clear unrelated pending metadata work; partial Apply-now enqueues clear committed domains correctly; full intent clear also resets legacy template/art pending flags on upgraded installs.
- **Library poster refresh in UI**: Library polling digest includes `poster_url` so poster token updates apply without a full page reload; stale `poster-grid.jpg` files are ignored when overlay mode is off.

## [0.9.11] - 2026-05-18

### Added

- **Status message live preview API**: `POST /api/messages/preview` returns dual movie/episode sample lines (title + synopsis), honors draft projection mode and status-update scope, and reports empty tokens for the REQUEST synopsis template.
- **Unified projection context for NFOs and players**: Media tokens (movie/episode/season/series) plus runtime flow through the same helper so REQUEST lines and title suffixes match between sidecar NFOs and direct player projection.
- **Template apply-now coalescing**: Repeated “Apply now” supersedes pending template `nfo_refresh` jobs and tracks an active run id so only the latest sweep triggers the one-shot Plex library refresh when the final batch finishes.
- **DB pool checkout telemetry**: Optional instrumentation (`services/postgres/pool_telemetry.py`) registers on the SQLAlchemy engine to log near-exhaustion snapshots (active thread + hold time), warn on slow check-ins, and set Postgres `application_name` to `ph_*` on checkout for correlation with `pg_stat_activity`. Tunable via `DB_POOL_TELEMETRY_ENABLED`, `DB_POOL_SLOW_CHECKIN_LOG_SECONDS`, `DB_POOL_NEAR_FULL_LOG_COOLDOWN_SECONDS`, and `DB_POOL_NEAR_FULL_FREE_SLOTS`.

### Changed

- **Settings → Status Updates** now includes the customizable status message templates (the old **Status Messages** tab is removed; `/settings/status-messages` redirects to Status Updates). Save blocks when templates have validation errors; saving persists field-backed settings first, then templates, so workers do not mix stale projection mode with new template text.
- **Message registry (labels)**: Per-stage `status.label.*` and legacy bracket keys are dropped from the user-facing list; REQUEST uses **Request line (synopsis)** with expanded tokens (including TV fields). Title projection uses separate **title suffix** strings per surface (`movie`, `series`, `season`, `episode`) instead of `{Title}` / `{Bracket}` formatting.
- **Status projection**: Projection mode maps to title and/or summary surfaces explicitly; stripping removes both square and angle bracket prefixes/suffixes where applicable.
- **Docker entrypoint**: Creates `passwd`/`group` entries for `PUID`/`PGID` when missing so `setpriv` and `chown` work on slim base images.

### Fixed

- **Worker NFO backfill completion query**: Job payload run-id filters use SQLAlchemy JSON `.as_string()` (generic `JSON` columns), fixing `astext` crashes when completing coordinated backfill batches.
- **Dashboard stats snapshot refresh**: Refreshes that recompute `/api/stats` materialized counters now take a Postgres session advisory lock (`pg_try_advisory_lock`) so only one `UPDATE dashboard_stats_snapshot` runs at a time—concurrent hooks skip instead of stacking many sessions on the singleton row. The refresh transaction also uses `SET LOCAL lock_timeout = '15s'` so a stray blocker fails fast instead of wedging the pool for hours (mitigates `idle in transaction` + `transactionid` / `tuple` wait chains that could surface as repeated worker claim `lock_timeout` warnings).
- **Queue monitor NOTIFY wake race on idle sleep**: The producer no longer calls `_wake_event.clear()` before waiting when the idle probe finds no active placeholders. A playback-triggered NOTIFY between that probe and `clear()` could be erased and delay SEARCHING/DOWNLOADING updates until the safety poll (default 300s); the idle path now waits only when the event is unset and clears after wake (aligned with the worker drain-race fix).

### Summary

Placeholdarr used to wake background workers on a fixed timer and ask the database “is there work?” over and over. That was simple and predictable, but under load it meant many threads hitting Postgres even when nothing had changed, and work could sit in the queue until the next poll interval.

The app now uses Postgres **LISTEN / NOTIFY**: when a job is created or becomes runnable, the database signals the workers immediately so they **react as soon as something happens**—webhooks, refreshes, and queue activity feel snappier instead of waiting on a polling cadence. You should see **less idle database chatter** (fewer round-trips when the system is quiet) and **better responsiveness when many things happen at once**, because workers are napped until there is actually work.

Alongside that switch, this release tightens **how long the app holds database connections** during slow steps (Plex, Radarr/Sonarr, disk). That reduces the “everyone waiting on everyone else” stalls and connection-pool exhaustion that showed up once NOTIFY made work arrive in bursts instead of dribbling in over time. Net effect: similar or lower steady-state DB load when idle, and **smoother behavior under spikes**—assuming Postgres is sized normally for your library.

Operators: job NOTIFY uses modern Postgres trigger syntax; **Postgres 11+** is recommended (older servers fall back automatically where possible). Details below for tuning and diagnostics.

### Job queue, NOTIFY, and workers

- **Claim / finish model:** claim uses its own session and returns a detached `ClaimedJobDescriptor`; handlers no longer mark jobs DONE. Finish uses `_mark_descriptor_done` / `_mark_descriptor_failed` with conditional updates on `claim_token` (`StaleJobClaimError` on races). `WORKER_CLAIM_LOCK_TIMEOUT_SECONDS` and clearer stall heartbeats for lock contention on claim and finish.
- **Reaper and wakeups:** `claim_token` on claims; reaper clears token and wakeups via `RETURNING` + `_drain_event.set()`. `WORKER_MAX_JOBS_PER_DRAIN` limits burst work per pass.
- **NOTIFY behavior:** `_drain_event.clear()` before each drain. `WORKER_NOTIFY_ENABLED` and `WORKER_FALLBACK_POLL_SECONDS` to bypass LISTEN; `WORKER_SAFETY_POLL_SECONDS` (15) and `WORKER_STALE_CLAIMED_RESET_SECONDS` (900) as tighter defaults. Notifier `healthy()` / `get_shared_notifier_health()` for ops.
- **Idempotency and priority:** `Job.priority` with `job_priority` defaults; `processed_job_key` and helpers for NFO / media side effects; `mark_claim_revoked` / `is_claim_revoked` for long handlers. `class_singleton` gate on `run_calendar_phase`.
- **LISTEN/NOTIFY stack:** dedicated `Notifier` with DB triggers on `job`; worker threads + safety poll + stale-CLAIMED reaper. `DisplayStatus.SEARCH_QUEUED` during startup gate. Durable `media_refresh` and `startup_sync_runner` jobs (env to fall back to Timers / threads). Queue monitor uses `queue_monitor_active`, NOTIFY `placeholdarr_queue_monitor_signal`, and safety poll. Legacy interval-polling worker and `USE_NOTIFY_*` toggles removed. Lifespan startup-gate watchdog for wedged sync.
- **Logging:** per-job `job_done … elapsed_s=…` and optional `queue_wait_s=…` when `enqueued_at` is present; removed redundant `job_slow` line.

### Database, pool, and schema

- **Pool env:** `DB_POOL_SIZE`, `DB_POOL_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `DB_POOL_RECYCLE_SECONDS` (replaces hardcoded pool in `db.py`). `session_scope()`; fix for `StatusOrchestrator._get_session` session leak.
- **Pool telemetry env:** `DB_POOL_TELEMETRY_ENABLED` (default on), `DB_POOL_SLOW_CHECKIN_LOG_SECONDS`, `DB_POOL_NEAR_FULL_LOG_COOLDOWN_SECONDS`, `DB_POOL_NEAR_FULL_FREE_SLOTS`; hooks registered from `get_engine()` when enabled.
- **Dashboard stats snapshot:** single-flight advisory lock + bounded `lock_timeout` on the post-commit refresh path (`dashboard_stats_snapshot_hooks`) to prevent many pooled connections blocking on one row.
- **Ops:** `GET /api/diagnostics/db` (pool, `pg_stat_activity` / blockers, long xacts, notifier snapshot).
- **Startup migrations:** blocking `pg_advisory_lock` with `lock_timeout` and `RUNTIME_SCHEMA_LOCK_WAIT_SECONDS` (replaces short `pg_try` retries and spurious warnings); unlock in `finally`. Engine log line uses real pool numbers (f-string). Job NOTIFY triggers: `EXECUTE FUNCTION` vs `EXECUTE PROCEDURE` by server version.

### Handlers, sync, and long I/O

- **Session boundaries:** `media_refresh` and NFO / `refresh_all_sections` paths release the DB before long HTTP; `queue_monitor_producer._poll_once` is scan → ARR HTTP → apply. `startup_sync_runner` uses a row `app_config` gate and heartbeat (not a long-held session advisory lock).

### Calendar and status

- **Scope:** `run_calendar_phase` uses a release-date window (with TBA / coming-soon handling) instead of scanning all on-disk placeholders; **`CALENDAR_PHASE_BATCH_SIZE`** commits per batch with per-chunk logging and `chunks_committed` in stats.

### Reliability fixes

- **Plex metadata:** skip heavy `find_movie_by_id` when the expected placeholder file is missing on disk.

## [0.9.10] - 2026-05-05

### Changed

- **Radarr/Sonarr webhooks**: `Grab` is recognized as informational (`movie_grab` / `episode_grab`) and skipped without warnings; `movie_imported` uses the same ARR instance resolution as `movie_added` and can **self-heal** by upserting from the Radarr API when the DB row is missing (e.g. after a failed `MovieAdded` job).
- **Library "Future" matches calendar lookahead (not plain `not_needed`)**
  - Movies/TV library filters and `/api/stats` "future outside lookahead" use the same air/release date vs `CALENDAR_LOOKAHEAD_DAYS` rules as `_compute_determination`. Policy-only `not_needed` rows (e.g. season 0 specials when `INCLUDE_SPECIALS` is false) no longer count as Future.
- **REQUEST NFO backfill now runs in bulk NFO-only mode**
  - Startup REQUEST backfill enqueues `nfo_refresh` jobs with direct player projection disabled so large libraries are not bottlenecked by per-item Plex/Jellyfin/Emby metadata writes during catch-up.
- **Backfill completion now triggers one library refresh**
  - Backfill jobs are tagged with a run id; when the last job in that run completes, the app triggers a single section refresh (`movies + episodes`) so players pick up updated NFO text in one pass.
- **Backfill queue isolation**
  - REQUEST backfill enqueues with pending-job merge disabled to avoid inheriting older mixed payloads and to keep backfill behavior deterministic.
- **Persisted projected display status in DB**
  - Added `placeholder.display_status_projected` so the user-facing status text is stored persistently (including REQUEST runtime bracket text like `[1h 43m · REQUEST]`) whenever status is written by orchestrator/materializer/import-grace paths.
- **Plex force metadata refresh for REQUEST backfill completion**
  - The one-time REQUEST NFO backfill completion refresh now calls Plex section refresh with `force=1` so existing library items are re-read for metadata changes from NFOs; normal status update paths continue to use direct projection behavior.
- **Docker**: example compose sets `PUID`/`PGID` and bind mounts for appdata plus a placeholder/media root; startup entrypoint `chown`s `/config` and `/app`, then runs the app non-root via `setpriv`.

### Documentation

- **README**: Plex playback automation typically uses **Tautulli** (or similar) with Placeholdarr’s webhook URL.

### Fixed

- **`movie_added` webhook crash on first-time movie ingest (`int(None)`)**
  - New `Movie` rows from `_upsert_movie` had no database primary key until a later `flush`, but `process_movie_add_event` called `_sync_linked_placeholder_presence(..., movie_id=int(movie_row.id), ...)` first — so brand-new titles (no prior DB row) raised `TypeError` and left `movie_imported` follow-ups without a catalog row.
  - `_upsert_movie` and `_upsert_episode` now `flush()` immediately after inserting a new row (aligned with `_upsert_series` / `_upsert_season`) so `.id` is valid before any code reads it.

## [0.9.9] - 2026-04-30

### Summary

- REQUEST placeholders now have a one-time startup NFO refresh backfill so summary/runtime projection catches up without waiting for status transitions.
- REQUEST summary projection now includes duration in the same status bracket for clearer at-a-glance metadata. Done through a one-time startup NFO refresh backfill to add runtime to all "[REQUEST]" status summaries.
- Placeholder presence drift between `Episode`/`Movie` and linked `Placeholder` rows is now corrected in runtime refresh paths, preventing large libraries from being skipped by NFO refresh jobs.
- Webhook setup instructions can now be forced to a specific externally reachable base URL.

### Added

- **Webhook base URL override for setup instructions**
  - Added `WEBHOOK_BASE_URL` support so generated webhook guidance can use a fixed external URL instead of relying only on request-origin inference.
- **REQUEST status NFO backfill on startup**
  - After materialization, the app can run a one-time backfill (tracked in `app_config`) that enqueues `nfo_refresh` jobs for active placeholders with `display_status` = `REQUEST`. Once successfully queued, it marks complete and does not rerun on later startups. This refreshes sidecar NFOs to pick up new summary/runtime wording without waiting for a status transition.

### Changed

- **REQUEST placeholder summaries show duration in the status bracket**
  - For `REQUEST` only, the summary prefix includes rounded runtime from Radarr/Sonarr minutes inside the same brackets, e.g. `[1h 5m · REQUEST] …`. Legacy `~45m · [REQUEST]` and `[1h 5m - REQUEST]` text is still stripped when re-projecting. Plex/Jellyfin/Emby direct projection uses the same rule when the projected status is `REQUEST`. Episodes fall back to series runtime when episode runtime is missing.

### Fixed

- **Placeholder presence drift that could skip TV NFO refreshes**
  - Presence-refresh paths now mirror canonical `Episode`/`Movie` placeholder truth back into linked `Placeholder` rows (including path realignment), reducing long-lived drift where episodes existed on disk but `Placeholder.has_placeholder` stayed false.
  - NFO refresh processing now self-heals presence drift by honoring linked entity placeholder truth when deciding whether a queued placeholder should be refreshed.

## [0.9.8] - 2026-04-29

### Summary

- Lite startup activity is now easier to read at a glance, with user-focused sections (`Scope Checked`, `What Changed`, `Why Items Were Skipped`) and less technical noise.
- Skipped placeholder reasons are clearer, with separate buckets for `Not yet aired` and `Air date unknown`, plus tooltip context explaining the Sonarr-based future assumption behavior.
- Missing-air-date episode handling is more practical: null-date “middle” episodes can now become eligible when later episodes in the same series have known dates inside the lookahead window.
- Targeted Sonarr sync now reconciles episodes removed upstream by soft-deleting missing DB episode rows, preventing repeated “changed series” churn from episode-count mismatch drift.
- Dashboard and shared UI text are slightly larger for readability; primary movie/series hero titles and the calendar spotlight headline keep their previous display scale.

### Changed

- **Startup lite activity card UX (user-focused)**
  - Reworked startup activity sections from technical pipeline labels to user-facing summaries:
    - `Scope Checked`
    - `What Changed`
    - `Why Items Were Skipped`
    - conditional `Issues & Alerts`
  - Updated summary copy to emphasize outcomes (created/removed/up-to-date) instead of internals.
  - Removed file-level counters from the lite sync activity card details (kept for placeholder history workflows).
  - “Scope Checked” counts now use the larger of catalog-seen totals and determination totals so scoped lite runs do not show zero scope when skip-reason metrics are non-zero.
- **Skipped-reason clarity for lite sync**
  - Split skipped not-needed counts into separate buckets:
    - `Not yet aired`
    - `Air date unknown`
  - Added tooltip support for activity metrics (custom “?” control; avoids duplicate native browser tooltips) and included non-technical context for unknown air dates:
    - “If Sonarr has no date for an episode, Placeholdarr checks later episodes. If all later dated episodes are still in the future, this episode is treated as not yet aired.”
- **Lite sync activity layout**
  - Progress detail grid uses responsive columns with a sensible max width so cards use wide screens better without overstretching.
- **Missing-air-date determination refinement**
  - Added a “middle episode” heuristic for episodes with no air date: if a later episode in the same series has a known date within the configured lookahead horizon, the null-date episode is treated as in-window for placeholder lifecycle decisions.
  - Applied this behavior in both full-scan and scoped determination paths.
- **Startup/worker logging clarity**
  - Materialization now emits user-facing INFO lines for actual placeholder creation events.
  - NFO follow-up processing logs were downgraded from prominent INFO phrasing to technical DEBUG phrasing to reduce operator confusion during create-heavy runs.
  - End-of-batch materialization INFO summary text now prioritizes user outcomes (`placeholders_created`, `already_present`, `deleted`, `errors`).
- **Dashboard typography**
  - Increased typical UI text sizes by 2px across the dashboard (Tailwind utilities and shared CSS helpers such as `ui-field-description`), excluding primary detail-page hero titles (`h1` on movie/series) and the calendar spotlight title so large display type stays unchanged.

### Fixed

- **Targeted Sonarr sync now reconciles removed episodes**
  - During `sync_sonarr_series_by_ids`, episodes that remain active in DB but are missing from Sonarr’s current episode list for that series are now soft-deleted (`is_deleted=true`).
  - This resolves repeated lite startup recataloging of unchanged series caused by persistent `total_episodes_vs_DB` mismatches after upstream Sonarr/TVDB episode-list churn.
- **npm audit (frontend)**
  - Addressed the moderate-severity `postcss` advisory by updating the dashboard dependency pin (`frontend/package.json` / lockfile).

## [0.9.7] - 2026-04-28

### Summary for users

- **Startup lite logs are clearer at high row counts.** Reconciliation output now calls out capped query behavior and gives better visibility into what was actually selected.
- **Specials backfill is more efficient and less noisy.** Sonarr episode fetch/filtering for season 0 backfill was tightened, and progress logging was tuned for long runs.
- **Operational logging controls were refined.** Logging configuration and capture behavior were updated to improve diagnostics.

### Changed

- **Specials backfill Sonarr fetch path**
  - Season-scoped Sonarr episode fetching/filtering for specials backfill was improved to reduce unnecessary episode processing.
  - Backfill sync stats now include clearer season 0 progress accounting.
- **Specials backfill logging cadence**
  - Progress logging for long specials backfill runs was reworked (including interval-based/conditional progress output) to reduce log spam while keeping useful checkpoints.
- **Lite reconciliation observability**
  - Startup lite reconciliation logs now include better capped-row messaging and summary detail when per-query limits are reached.
- **Logging/config capture updates**
  - Logging-related config and capture surfaces were refined (`core/logger.py`, `core/config.py`, dashboard log API/types, and related startup/runtime logging touchpoints).

### Fixed

- **Specials backfill progress signal quality**
  - Reduced misleading or overly chatty progress lines during long season 0 backfill operations, making run state easier to interpret.

## [0.9.6.1] - 2026-04-27 [HOTFIX]

### Summary for users

- **Settings works again after refresh.** Opening or reloading **Settings** no longer leaves you on a blank/black main panel while the page loads your configuration.

### Fixed

- **Dashboard Settings blank screen on refresh**: `SettingsPanel` called `useMemo` for `allSettingsFieldsByKey` only after the settings payload arrived, but returned early when `payload` was still `null`. That violated the Rules of Hooks when the first fetch completed, crashed the React tree, and showed an empty/black content area on `/settings`. The field map memo now runs on every render (empty until sections exist). (`frontend/src/App.tsx`)

## [0.9.6] - 2026-04-27

### Summary

- **Restarts feel lighter.** After an update or restart, Placeholdarr spends less time “touching everything” and focuses on what actually changed in your Radarr/Sonarr libraries.
- **Title pages are more helpful.** On a movie or show, you get a clearer picture of what’s on disk vs placeholder, and quick links to open the right Radarr or Sonarr when you have more than one.
- **Removals match reality.** If something vanishes from Sonarr or files get deleted, placeholders and activity history line up better so you’re not left with stale clutter.
- **Turning on specials can catch up once.** If you enable specials, the next lite run can bring older special episodes into line without you micromanaging it.

### Added

- **Library list summary mode**: `GET /api/library` accepts `summary=true` to omit large `overview` and `backdrop_url` fields for smaller JSON on periodic refresh.
- **Dashboard library IA**: Sidebar **Library** opens **Movies** at `/library`; **TV** lives at `/library/tv` with nested nav (same pattern as Settings). Per-shelf filters persist in `sessionStorage` (`placeholdarr:library-shelf-filter:movies` / `:tv`); legacy `placeholdarr:library-filter` is migrated once on load.
- **Detail ARR deep links**: Movie and series detail APIs include `**arr_instance_links`** (label + URL per Radarr/Sonarr instance that holds the same TMDB/TVDB title). `**arr_instance_links`** now also carries `**has_file` / `has_placeholder`** per movie row and `**episode_files` / `episode_placeholders**` per series row (Sonarr episode aggregates). The dashboard shows a bottom **launch row** with the service logo and configured instance name; the calendar spotlight can open multiple instance links when present.
- **Settings → Media Integrations**: **Webhook URL** on each connected Plex/Jellyfin/Emby card opens the same playback webhook setup modal as onboarding (shared `PlaybackWebhookSetupModal`).
- **Lite sync catalog tombstones**: Startup lite compares DB rows to the live Radarr/Sonarr catalogs and targets IDs missing from the API for tombstoning (`movies_catalog_removed` / `series_catalog_removed`), alongside path-drift discovery.
- **Series tombstone bulk cleanup path**: Deleted Sonarr series use a series-level placeholder cleanup routine with progress logs, safe full-tree deletion checks, and aggregate history metadata for grouped placeholder activity UI rows.
- **Webhook placeholder activity outcomes**: Radarr/Sonarr webhook handlers append `PlaceholderActivityHistory` rows for series add, movie/episode import (grace scheduling), movie file delete, movie delete, and episode file delete (with aggregate materialization stats), alongside the existing movie-add outcome row. Series delete webhooks continue to rely on the materializer’s aggregate bulk-delete history row to avoid duplicates. Import grace **finalize** jobs record one outcome row per movie/episode after deferred materialization.
- **Lite pre-discovery reconciliation** (`lite_reconcile.py`): Bounded DB queries seed scoped determination/materialization for placeholder/path mismatches and triple-false rows before ARR catalog work; counts surface on `startup_sync_stats.lite_reconciliation_pre`.
- **Specials retroactive backfill trigger**: When `INCLUDE_SPECIALS` is enabled, settings persist a one-time startup marker so the next startup lite run can refresh specials broadly and seed scoped determination for season 0.

### Changed

- **Startup lite is catalog-diff + targeted sync (less churn, faster restarts).**
  - Per-instance snapshot diff against live Radarr/Sonarr (`/movie` + `/series`) vs DB; targeted `sync_radarr_movies_by_ids` / `sync_sonarr_series_by_ids` for changed IDs only.
  - Lite mode skips full filesystem scan and global placeholder reconcile; runs per-entity placeholder truth refresh before scoped determination.
  - Targeted sync returns `touched_movie_row_ids` / `touched_episode_row_ids` merged with reconciliation seeds; upsert helpers return created/changed signals to avoid no-op churn.
- **Startup and activity progress UX**
  - Early `system_activity_history` snapshots during lite discovery; richer catalog logs (title groupings + refresh summaries); Sonarr targeted sync logs `Series i/N` with episode counters and elapsed time.
  - Determination completion anchors standardized to `Determination · full_scan · complete` / `Determination · scoped · complete`; dashboard determination metrics clarified.
  - Startup sync mode copy describes catalog diff + targeted sync; activity feed collapses duplicate startup progress snapshots per run.
  - Startup snapshots include explicit `fs_scan` and pre-determination phases where applicable; determination logs steady progress; lite/full materialization rows show deleted/files_deleted; calendar sync activity uses persisted marker snapshots only; startup marker payloads slimmed for dashboard backfill when logs truncate.
- **Series tombstone cleanup**: Prefer safe whole-folder removal when checks pass; per-file/prune fallback when not.
- **Specials model**: Sonarr sync/events always ingest season 0 episode rows; `INCLUDE_SPECIALS` gates determination/materialization, not capture.
- **Movie & series detail API**: When **ARR_INSTANCES_JSON** lists Radarr / Sonarr instances, `arr_instance_links` includes **every configured slot** for that type in priority order; absent slots use `present: false` and a **base ARR UI** URL so the dashboard can show **"-"**. **Movies** pad Radarr; **series** pad Sonarr and add `episode_total` per row. Rows match slots by **instance_key**, **instance_id**, and **instance_key_aliases**; extra local rows for the same TMDB/TVDB are **appended** when not already emitted.
- **Dashboard polling**: Slower polling in background tabs, refetch on focus, `/api/stats` only on Activity tab, **summary** library payloads by default, debounced full library fetch when header search may match overview text.
- **Detail ARR instance buttons**: Dedicated surface so light mode keeps a **deep navy** fill on instance chips.
- **Library API & grid**: `/api/library` merges rows sharing the same **TMDB** (movies) or **TVDB** (series) across instances; `**instance_label`** cleared on list rows; grid styling updates (year accent, no type pill, no instance badges in grid).
- **Movie & series detail (dashboard)**: Hero refresh (year accent, stronger fade), navy instance tiles with per-slot Radarr/Sonarr counts, redundant stat tiles removed, `arr_instance_links` always returned as an array (no silent fallback to a single `arr_link`).
- **API-offline UX**: Full-body reconnect panel while API is unreachable.

### Fixed

- **Lite Sonarr catalog diff**: Compare DB episode totals to Sonarr `statistics.totalEpisodeCount`; exclude `Episode.is_deleted` from aggregate counts; fix ArrState variable shadowing so `last_history_checked_at` persists after catalog diagnostics; reduce season 0 triple-flag reconciliation noise when `INCLUDE_SPECIALS` is disabled.
- **Settings first paint**: Fetch `/api/settings/current` immediately; show explicit empty-state when `sections` is empty.
- **ARR file-delete webhooks**: On `movie_file_deleted` / `episode_file_deleted`, clear denormalized `has_placeholder` / `placeholder_filepath` and mark linked `Placeholder` rows inactive before determination so materialization can recreate dummies when needed.
- **Lite Sonarr delete convergence**: Targeted `sync_sonarr_series_by_ids` cascades not-found tombstones to seasons/episodes (parity with full sync).
- **Placeholder reconcile path drift**: `canonical_path_realigned` realignment to reduce obsolete/needs churn after folder moves.
- **Materializer path-row ownership**: Avoid stealing path rows across instances (same-path contention).
- **FS startup scan**: Incremental scan with canonical remap safeguards so path-only rows are not mass-marked missing during startup lite.

### Removed

- Unused ARR history pagination helpers in `arr_api.py` (startup lite no longer reads `/history` for discovery).
- Obsolete dashboard log scrapers for deprecated `Startup lite targeted …` JSON progress lines.

## [0.9.5] - 2026-04-21

### Added

- **Theme preference persistence**: The dashboard remembers **light** vs **dark** via `localStorage` (`placeholdarr:studio-theme-mode`) across reloads and new tabs.
- **Settings subsection deep links (server)**: `GET /settings/{path:path}` serves the React shell so bookmarks, refresh, and direct URLs under `/settings/...` load the app (same pattern as `/setup/*`).

### Changed

- **Placeholdarr studio shell (dashboard)**: Refined **light** chrome as the deliberate inverse of dark mode—navy sidebar brand row with yellow mark, **blue → yellow** main header band, and a header **theme toggle** that sits flush on the yellow band (no separate white chip or sky “rail”).
- **Settings navigation & layout**: Settings live under `**/settings/<slug>`** with redirect from `/settings` to the first section; the old in-page settings sidebar was removed in favor of **nested entries in the main app sidebar** while on settings routes.
- **Settings vs onboarding parity**: **Media Integrations** and **ARR Integrations** reuse the same **card / slot grid** patterns as onboarding; other sections use the same framed, onboarding-style section treatment where appropriate.
- **Integration logo tiles**: Plex/Jellyfin/Emby and Radarr/Sonarr icon wells use a **solid studio navy** (`#1e2430`) in both themes so tiles match the intended dark-blue look instead of washed translucent fills.
- **Brand logo rendering**: Sidebar mark uses a single `**BrandLogo`** path with a `**variant`** switch (blue vs yellow asset) so light and dark placement stay consistent.
- **Dashboard document title**: Browser tab title is now **Placeholdarr** instead of “Placeholdarr Dashboard Next.”
- **Branding type surface**: The TypeScript `**Brand`** union is now **Placeholdarr-only**, matching the shipped Studio product chrome.
- **Semantic / global CSS**: `brandSemanticTheme.ts`, `styles.css`, and Tailwind font-map comments were tightened so new UI prefers `**--brand-*` tokens** over legacy hard-coded slate aliases.

### Fixed

- **Light-mode main header**: The top bar now applies the intended **blue → yellow gradient** in light mode as well (it was only wired for dark mode before, so the strip read as a flat pastel).
- **Settings routing guard**: Settings URL normalization waits on `**settingsPayload`** instead of an empty derived section list, avoiding edge cases where `/settings` would not redirect after load.

### Dependencies

- **SQLAlchemy**: Declared as `**sqlalchemy>=2.0.44`** in `requirements.txt` for consistent installs across environments.

## [0.9.4.1] - 2026-04-21 [HOTFIX]

### Fixed

- **Playback resolution hotfix**: Enhanced playback context resolution by merging path-based info with catalog IDs (TVDB, TMDB, IMDB, Sonarr series, season/episode). This improves detection of real vs placeholder media when file paths differ (e.g., Docker, root changes), reducing unknown/ambiguous playback cases. (see `event_playback.py`)

## [0.9.4] - 2026-04-20

### Added

- **Setup boot shell (first paint)**: Added a branded setup loading shell with shimmer bars and animated status text so `/setup` has a polished boot experience while settings/status are being resolved.
- **Onboarding hero art system**: Added a TMDB poster collage hero with slot-aware center-art replacement for the `yellowBlue` variant, plus unique poster assignments across all 16 grid cells.
- **Hero logo assets**: Added dedicated Placeholdarr SVG variants (`blue`, `yellow`, and opposite-border versions) so hero lockups can use authored assets instead of only CSS recolor/filter approaches.
- **Primary Placeholdarr logo asset swap**: Replaced runtime usage of `Placeholdarr1.svg` with `Placeholdarr_blue.svg` and removed the legacy `Placeholdarr1.svg` file from the frontend asset set.
- **Simularr spectral cyan constant**: Added `SIMULARR_SPECTRAL_CYAN_HEX` in semantic theme tokens as the canonical style-guide cyan reference.
- **Brand tertiary UI utilities**: Added `--brand-accent-tertiary` CSS variable mapping and a reusable `.btn-brand-tertiary` style for actions that should use accent-3 (e.g. Simularr cyan).

### Changed

- **Wizard IA / step flow**: Setup now uses a streamlined step sequence with webhook guidance integrated into ARR and playback modals rather than a dedicated standalone Webhook step.
- **Setup routing/loading behavior**: `/setup` now prefers a setup-first landing/default path until completion is known, avoids duplicate settings fetches on first setup load, and uses lighter status polling after the initial payload to reduce latency and avoid clobbering in-progress edits.
- **Onboarding hero branding and contrast**: Reworked hero treatment to support blue/yellow duotone variants, centered lockup scaling, stronger logo/wordmark outlines, and bottom blending back into the wizard shell background.
- **Placeholdarr mark rendering**: Replaced path-built logo mark usage with SVG asset-based rendering for Placeholdarr/Simularr lockups.
- **Simularr dark token tuning**: Refined accent-3/label/border/glass/nav-hover color relationships to align with the Spectral Data palette and improve cross-surface consistency.
- **Settings copy clarity**: Updated several settings labels/descriptions for startup sync and calendar/status controls to be more direct and easier to scan.
- **ARR instance identity generation**: New ARR rows now default to deterministic instance ids (e.g. `radarr_primary`, `sonarr_secondary`) while preserving existing UUID ids and alias continuity.
- **Media-server connection validation**: Jellyfin/Emby tests now parse and validate JSON signatures so cross-wiring one server type into the other form returns explicit corrective guidance.
- **Font loading behavior**: Material Symbols now loads with `display=block` to reduce icon FOIT/FOUT flashes.

### Fixed

- **Startup lite Radarr duplicate warning**: Fixed targeted movie upsert identity to match `(tmdbid, instance_key)` uniqueness (with legacy `instance_id` fallback), preventing duplicate-key warnings during startup lite history sync.
- **Series upsert identity parity**: Updated series targeted/full upsert matching to follow `instance_key` identity consistently, reducing cross-instance collision risk under multi-instance ARR configs.

### Removed

- **Legacy logo path helper**: Removed `frontend/src/assets/logoMarkPaths.ts` after migrating to asset-based logo rendering.

## [0.9.3] - 2026-04-19

### Added

- **Setup URLs on the server**: `GET /setup` and `GET /setup/{path}` return the same SPA shell as the dashboard so `/setup` bookmarks, refresh, and deep links load the app instead of a blank or wrong page.
- **First-run routing**: Incomplete setup uses `/setup` as the default landing path; other routes redirect there until you finish; visiting `/setup` after completion sends you to **Activity**.
- **Onboarding wizard overhaul**: A dedicated, full-screen **Setup** experience with a five-step journey—**Paths**, **Media Servers**, **ARR Services**, **Webhook Setup**, and **Behavior**—including a stepper, scroll-to-top when changing steps, a **connection warning** when any test in the step failed, and **Continue** gates (library root required; at least one enabled media server with a successful **Test** or saved credentials; Radarr/Sonarr **primary** test success or already-saved primary; webhook step requires at least one configured ARR instance before showing instructions).
- **Paths step (wizard)**: Library root, folder profiles, and optional per-library overrides use a wizard-specific layout—grouped panels and overrides folded behind an expandable **Custom folder per library** section so the first screen stays approachable.
- **Media servers step (wizard)**: Card-style integration chooser with **slide-over** detail panels, per-field **Test**, and **Cancel** behavior that reverts or clears fields when you opened **Add** and leave without committing.
- **ARR step (wizard)**: **Slot / slide-over** editor (Overseerr-style) with primary vs secondary toggles (secondary locked until primary **Test** passes), **Disconnect** confirmation, **webhook helper** modal, duplicate-instance-key prevention, stable `**instance_id`** on new slots, and messaging when labels or keys change.
- **Webhook setup step**: Per-instance Radarr/Sonarr instructions with stable `**instance_id`** webhook URLs, required events listed, and **copy** actions (including a path that works on **plain HTTP** where the Clipboard API is limited). When Plex, Jellyfin, or Emby is enabled, adds **playback webhook** walkthroughs (e.g. Tautulli, Jellyfin Webhook plugin, Emby) with **JSON payload templates** and copy buttons.
- **Behavior step (wizard)**: Walks **Library sync**, **Calendar**, **Lookahead**, **Status updates**, and related options across subsections; includes **long-form onboarding copy** for lookahead and status projection (separate from the shorter blurbs in **Settings**) and wizard-specific explanations for **startup sync** (lite vs full vs auto, restart vs wizard, media-server scan caveats).
- **Branding and theme across setup and dashboard**: New and updated fonts, semantic theme tokens, logos and service marks, and scoped **brand** styling so first-run setup and the main app read as one product.
- **Local development quality-of-life**: The Vite dev server can be opened from another device on your LAN, which makes phone or second-machine testing less painful.
- **Reconcile after ARR edits**: Removing or reshuffling Radarr/Sonarr instances triggers cleanup of orphaned database rows tied to old instance keys, then a focused reconcile so the library view matches what you actually configured.
- **Safer cleanup with multiple Radarr/Sonarr instances**: On-disk placeholder removal checks whether another configured instance still “owns” the same movie or series before deleting files, so a second copy on another server does not get wiped by accident.
- **Orphan placeholder maintenance**: Startup and scheduled passes can remove stray placeholder files and rows that lost their links (scoped to your library roots and basic safety rules) and nudge a library refresh when something real was deleted.

### Changed

- **Wizard vs settings use the same components**: Library paths and ARR **slot** editing reuse shared building blocks with `**wizard`** vs `**settings`** layouts (and onboarding vs settings intros where it matters) so what you learned during setup matches what you edit later.
- **Radarr vs Sonarr connection tests**: The “test connection” action reads the remote app’s JSON status so mismatched app types fail with a clear message instead of looking like a mysterious network error.
- **Saving ARR instances**: Each slot keeps a stable identity for webhooks; renames can carry old keys as aliases so existing URLs and history keep working; saves can return a short summary when background reconcile ran.
- **Webhook routing**: Instance targeting accepts stable ids, legacy keys, and aliases; invalid combinations fail early with a clear HTTP error instead of misrouting silently.
- **Advanced settings noise**: Several expert-only knobs (poll intervals, always-on NFO creation, deprecated calendar dummy toggle, and similar) are no longer surfaced in the dashboard settings schema—use environment variables when you truly need them.
- **Help text in settings**: Clearer explanations for startup sync modes (lite vs full vs auto), preferred Radarr release-date behavior, TV lookahead, and how status text is projected into placeholders.
- **NFO generation**: Movie and episode NFO sidecars are always written during materialization, matching the enforced “NFOs on” product default.
- **Coming Soon dummy artwork**: Selection no longer depends on a deprecated primary-vs-coming-soon switch; Coming Soon uses the dedicated dummy when you configured one.
- **Playback at the end of what we know about a show**: When you finish the last episode of the highest season Placeholdarr has modeled, playback metadata can signal end-of-stored-range so Sonarr whole-series behavior (including future seasons) lines up with Episode-mode expectations (includes `bfd3875`).
- **Placeholder status history**: Fewer chatty history rows from calendar countdown churn; the flip from Coming Soon to Request on release day stays visible with an explicit reason.
- **Status projection mode**: Legacy `off` is treated as `summary`; the UI only offers summary, title, or both.
- **Startup robustness**: Tighter import ordering for clean shutdown in edge cases; if the HTTP port is already taken, the process exits with guidance to set `PLACEHOLDARR_PORT` instead of trying to kill the other process automatically.

### Removed

- **Dashboard-only exposure of expert env knobs**: Removed several advanced keys from the dashboard settings schema (deprecated calendar lookahead dummy mode, placeholder NFO toggle, generic check interval, queue monitor poll/refresh tuning); configure via environment variables when required.

### Fixed

- **Webhook test events**: Sonarr/Radarr connectivity tests are recognized end-to-end instead of being treated like unknown webhook traffic.
- **Materialization hygiene**: Removed a duplicate unreachable return in the materialization path so stats and flow stay honest.

## [0.9.2] - 2026-04-16

### Changed

- **Placeholder path drift reconciliation (movies + TV)**:
  - Lite sync includes ARR path-drift ID discovery (Radarr/Sonarr API path vs stored DB path), then runs targeted ID refresh for drifted content even when history does not carry a usable rename signal.
  - Determination classifies path-drifted placeholders as `obsolete_placeholder`, and materialization applies obsolete-first then needs so relocation completes within one lifecycle pass.
  - Drift evaluation includes rows with stored placeholder paths even when `has_placeholder` is transiently false.
  - TV relocation cleanup prunes empty old season/series directories from deleted candidate paths so obsolete trees are removed after migration.

## [0.9.1] - 2026-04-15

### Added

- **Internal activity markers**: Added `services/activity_markers.py` to persist authoritative startup and calendar sync timestamps into `EventLog` (`internal_dashboard_startup_source_of_truth`, `internal_dashboard_calendar_date_refresh`) so activity timing survives restarts without fragile log parsing anchors.
- **Placeholder status history rows**: Added `placeholder_status_changed` event logging from status orchestration and surfaced those transitions in `/api/activity/placeholders` with user-facing status text.
- **Grouped activity expansion**: Grouped webhook activity rows now carry expandable `grouped_events` details in API payloads and UI rendering.
- **Queue monitor timeout setting in UI**: Exposed `QUEUE_MONITOR_SEARCH_TIMEOUT_SECONDS` in Advanced settings metadata.

### Changed

- **Jellyfin ID resolution (movies + TV)**: Replaced legacy provider-id query assumptions with documented Jellyfin `GetItems` filters (`SearchTerm`, `IncludeItemTypes`, `Years`, `Fields=ProviderIds,...`) plus exact client-side `ProviderIds` matching; hardened series/episode resolution to fail-safe matching; and removed permissive/fuzzy fallback paths that could target unrelated items.
- **Jellyfin TV episode lookup finalization**: Normalized Jellyfin `/Items` query parameter casing to documented form and aligned episode resolution to a deterministic `parentId + recursive` query with strict in-code series/season/episode filtering, preferring exact TVDB provider matches and failing safe on ambiguity.
- **TV projection scope tightening**: Status projection for TV now updates **episode** metadata only (not series-level projection text writes) across direct player projection paths.
- **Series NFO status projection removal**: `tvshow.nfo` generation no longer writes status-projected title/plot or status tag text; episode NFO status projection remains intact and still follows projection config mode/scope.
- **Jellyfin cache validation**: Movie/series cached Jellyfin IDs are validated before reuse; mismatches trigger re-resolution instead of persistent wrong-item updates.
- **Direct player projection logging**: Added per-player outcome lines plus a batch summary (`ProjectionBatchSummary`) so projection behavior is diagnosable per run without requiring deep trace logs.
- **Queue monitor semantics**: Empty Arr queue no longer clears activity snapshot; UI row now reflects ongoing search monitoring and timeout-driven terminal handling.
- **Queue monitor terminal behavior**: Searches that never enter queue now timeout to `NOT_FOUND` with user-facing reason `NO QUALIFYING RELEASE FOUND`, and stop active queue-refresh nudging once terminal.
- **Status naming alignment**: Canonicalized `NOT_FOUND` handling across orchestration, projection, and dashboard humanization to display `NO QUALIFYING RELEASE FOUND`.
- **Activity history persistence**: Dashboard activity now includes historical internal sync/calendar marker rows (one row per `EventLog` marker) while preserving rich details for the latest startup sync row.
- **Calendar card density/UI**: Reduced card sizing/padding and removed redundant date/year/countdown metadata; movie cards now emphasize release type and TV cards emphasize episode identity.

### Fixed

- **Post-restart activity timestamps**: Fixed stale "hours ago" startup/calendar times by preferring DB-backed marker timestamps and hardening log-file fallback selection.
- **Lite sync details regression**: Restored rich lite/full sync stats on the latest run while still showing historical rows.
- **Jellyfin/Emby direct update method handling**: Hardened direct item text update attempts with method/payload fallback order and clearer failure diagnostics.

## [0.9.0] - 2026-04-14

### Added

- **Direct player metadata projection**: After placeholder NFO sidecars are rewritten, optionally push **projected title and summary** (bracketed status per `PLACEHOLDER_STATUS_PROJECTION_MODE`) straight to **Plex, Jellyfin, and Emby** via their item-update APIs. Uses cached server item ids when present, otherwise resolves items by TMDB (movies) or TVDB + season/episode (TV). This is **targeted text updates**, not “wait for a full library refresh to re-read NFOs” as the only fast path for UI text.
- `**services/media_servers/player_metadata_refresh.py`**: Implements the above batch push and identity persistence helpers used from the NFO refresh job path.
- `**PLACEHOLDER_STATUS_UPDATES`**: New scope for **which** statuses receive bracket projection in title/summary (`OFF`, `REQUEST`, or `ALL`), evaluated in `services/status_projection.py` alongside the existing projection mode; exposed in Advanced settings.
- **Queue monitor**: Optional `**QUEUE_MONITOR_POLL_INTERVAL_SECONDS`** override (separate from `CHECK_INTERVAL`); periodic **Radarr/Sonarr `RefreshMonitoredDownloads`** while queue-like placeholders exist (`QUEUE_MONITOR_REFRESH_MONITORED_DOWNLOADS_INTERVAL_SECONDS`, staggered first run via `QUEUE_MONITOR_REFRESH_STAGGER_SECONDS`); shared poll context; ARR API trigger helpers.
- **Activity snapshot** (`services/activity_snapshot.py`): In-memory queue download snapshot for richer **Activity** dashboard rows.
- **Calendar API**: Episodes that share the same air date and series merge into one item with `SxxEyy (+N)` subtitles; payloads include `season_number`, `episode_number`, and optional `group_episode_ids` / `group_episode_count`.
- **Calendar UI**: Hero **calendar-style** date (month + day); TV spotlight uses **series** synopsis, then **per-episode** rows (code + title) expandable to still + episode overview; **single-episode** days start expanded.
- **Dashboard**: Lite sync startup card shows **“Checking…”** for library refresh until materialization completes; refresh lines also honor `movie_refresh_triggered` / `tv_refresh_triggered` from materialization stats; expanded activity parsing (e.g. calendar sync row with lookahead stats).
- **Episode Runtime**: Added `sonarr_runtime` field to episodes, populated from Sonarr API for richer metadata.
- **Detailed Episode Info**: Now capture detailed episode information from Sonarr, including extended metadata and screenshots.
- **NFO Screenshot Art**: Added support for embedding episode screenshot art in generated NFO files for richer Plex display.
- **Refresh Throttle**: Introduced `library_refresh_throttle` table and new refresh throttling logic to prevent excessive section refreshes.
- **Jellyfin helper**: Add `get_jellyfin_file_path()` in `services/media_servers/jellyfin.py` and use it to resolve file paths during playback fallback when payloads lack an explicit path.

### Changed

- **Status intent → player push**: `StatusIntent.wants_player_metadata_refresh_after_nfo()` skips direct projection for **initial** materialization that ends on plain **REQUEST** (NFO already reflects REQUEST; broad discovery stays on library refresh). Other NFO-driving intents request the direct player-metadata pass.
- **NFO refresh jobs**: Payload supports `**player_metadata_refresh`** (per job / per placeholder merge) so batches can run **NFO-only** or **NFO + direct projection** as needed (`status_reconciler`).
- **Queue monitor producer**: Refactored polling context, integration with activity snapshot and ARR queue nudges, and related orchestration tweaks.
- **Media server clients**: Plex / Jellyfin / Emby additions for **search-by-provider-id** and **item text updates** used by direct projection; Plex lookup/identity helpers extended for resolution paths.
- **Materialization stats**: `created_or_exists` with **no write** (`already_present`) increments `**noop`** instead of `**created`**, so logs and dashboards match real file creates.

### Removed

- **Observation System**: All observation, hybrid, and trail job code, database tables, and config settings.
- **Primer Observation/Projection**: Primer no longer runs observation or status projection for seeded placeholders.
- **Status Projection Jobs**: Status projection job and reconciliation logic removed; status projection is now handled inline or skipped.

### Fixed

- **Materialization metrics**: Correct `created` vs `noop` accounting when placeholder files already exist on disk.
- **Refresh Lease Handling**: Improved error handling and atomicity in refresh throttle logic.
- **Startup/Shutdown**: Minor fixes to startup/shutdown signal handling and Compose dependency ordering.
- **NFO/Metadata Consistency**: Improved NFO generation and metadata consistency for new episode fields and art.

## [0.8.5] - 2026-04-09

### Added

- Default dummy media files provisioning at startup to ensure onboarding has files to work with.
- Schema resilience checks via `_ensure_core_tables()` with Alembic fallback to prevent startup crashes from migration gaps.
- Centralized, idempotent background service initialization (`start_runtime_background_services()`) for consistent worker/scheduler startup timing.
- Webhook accept-but-ignore gate during onboarding to prevent job queue noise from pre-setup events; senders receive `{"status":"accepted","ignored":true,"reason":"onboarding_incomplete"}`.
- New ARR instance helper functions (`_arr_instance_maps()`, `_arr_instance_meta()`) for cleaner instance metadata lookups in dashboard routes.

### Changed

- Post-onboarding settings completion now triggers worker/scheduler startup immediately (no app restart required).
- Refactored `_arr_base_url()` to delegate instance resolution to `settings.resolve_arr_endpoint()` for centralized routing logic.
- Startup gate (`startup_sync_complete`) is now guaranteed to be set during onboarding scenario (via post-onboarding sync) allowing workers to process queued jobs.
- Updated onboarding status logging to report "onboarding-incomplete" by default on read failures (defensive behavior).

### Fixed

- Fixed worker and scheduler startup deferral bug: services were never started after onboarding completion without app restart.
- Fixed queued->pending status migration to be fault-tolerant; if movie/series/episode tables unavailable, migration is skipped with warning instead of crashing.

## [0.8.4] - 2026-04-09

### Changed

- Simplified onboarding paths to a single `LIBRARY_ROOT` flow with derived `movies` and `tv` folders instead of separate placeholder path/profile branches.
- Reworked onboarding progression so `Save & Continue` stays blocked until each key step has meaningful configured input, including confirmed media-server and ARR connection tests where applicable.
- Updated ARR setup to support optional primary Radarr/Sonarr usage, with secondary instance toggles unlocking only after a successful primary connection test.
- Refined ARR playback/placeholder routing controls so fallback messaging, timeout visibility, and disabled states better reflect real routing behavior.
- Moved Plex library creation guidance out of the onboarding flow and into the Plex library ID fields where it is actually needed.
- Updated ARR webhook guidance in UI and docs to use per-instance setup instructions and current required Radarr/Sonarr webhook event names.

### Added

- Added runtime creation of derived `movies` and `tv` folders when `LIBRARY_ROOT` is saved, including open-permission handling based on configured directory mode.
- Added default dummy media provisioning to `/config` in the container image, with placeholder dummy-path resolution falling back through `/config` and in-image defaults.
- Added contextual logging for settings saves and onboarding partial-save requests to improve onboarding diagnostics.

### Fixed

- Fixed webhook setup rendering so all enabled ARR instances, including primary instances, appear in setup instructions instead of only secondary entries.
- Fixed ARR primary instance labeling so the UI consistently uses `Primary` instead of mixing `Primary` and `Standard`.
- Fixed fallback controls to disable automatically when they are not applicable, when fallback is turned off, or when all unlocked search behaviors already target both instances.
- Fixed onboarding/settings guidance mismatches around ARR webhook triggers, fallback behavior, and Plex library ID setup.

## [0.8.3] - 2026-04-09

### Changed

- Split settings into `Media Integrations` and `ARR Integrations` for clearer setup flow and onboarding parity.
- Reworked ARR instance management to a slot-based model (primary/secondary) with explicit limits of up to 2 Radarr and 2 Sonarr instances per deployment.
- Replaced playback ranking/search-all controls with explicit dropdown routing modes for placeholder playback and real-file playback.
- Updated fallback behavior messaging and handling so missing/deleted preferred-instance rows fall back immediately, while delayed fallback remains timeout-based after attempted searches.
- Enforced standard placeholder profile as always enabled in the simplified path model.
- Updated frontend toolchain to Vite 6 and `@vitejs/plugin-react` 5.
- Updated default Postgres image in compose from `postgres:15-alpine` to `postgres:18`.

### Removed

- Removed legacy playback/ranking configuration fields (`MOVIE_INSTANCE_RANKING`, `TV_INSTANCE_RANKING`, `MOVIE_PLAYBACK_SEARCH_ALL_INSTANCES`, `TV_PLAYBACK_SEARCH_ALL_INSTANCES`, `PLAYBACK_SEARCH_PREFERENCE`) from settings flows and backend parsing.
- Removed the user-facing `Enable playback event handlers` setting; playback event handling is now treated as core always-on behavior.
- Removed legacy anime profile/path fields from the simplified paths experience.

### Fixed

- Fixed ARR instance editor input remount/focus loss by using deterministic row IDs.
- Fixed secondary ARR slot behavior to prevent incorrect value promotion into primary slots.
- Prevented stale/legacy internal playback keys from leaking into settings wizard and ARR sections.

## [0.8.2] - 2026-04-08

### Changed

- Updated GHCR workflow to publish semver tags on git tag pushes (`*.*.`*) and continue publishing branch `-latest` tags.
- Updated Docker compose defaults to make `.env` optional by removing the required `env_file` dependency.
- Simplified `.env.example` to focused infrastructure/advanced overrides instead of onboarding-managed behavior settings.
- Updated README configuration guidance to reflect optional `.env` usage and current override variables.
- Expanded Logs UI filter levels from `all/warn/error` to `all/debug/info/warn/error/critical`.
- Expanded `/api/logs` filtering to support threshold-based level filtering for `debug`, `info`, `warn`, `error`, and `critical`.

## [0.8.1] - 2026-04-08

### Changed

- Simplified Docker defaults to a `/config`-first model by removing redundant `APPDATA_PATH`/`LOG_DIR` environment entries from `docker-compose.yml`; `/config` remains the canonical in-container appdata path.
- Updated `docker-compose.yml` volume guidance to map one host appdata root to `/config` and one placeholder/media root for onboarding path selection.
- Removed optional dummy-file bind mount examples from `docker-compose.yml`; onboarding/settings now default to `/config/dummy.mp4` and `/config/coming_soon_dummy.mp4` without extra mounts.
- Updated onboarding and settings path guidance (`services/app_config.py`, `frontend/src/App.tsx`) to emphasize container-visible mounted paths for Library Root and overrides.
- Updated README Docker/setup docs to describe `APPDATA_PATH` and `LOG_DIR` as advanced overrides and document the no-extra-dummy-mount workflow.
- Removed obsolete top-level `version` from `docker-compose.yml` to match modern Compose behavior.

### Removed

- Removed `PLACEHOLDARR_WEBHOOK_URL` from `.env.example` because current webhook URL generation uses UI origin and does not consume this env override.

## [0.8.0] - 2026-04-08

### Added

- Initial structured changelog and release tracking baseline.
- Dedicated development compose file `docker-compose.dev.yml` for local source builds.
- Playback routing guidance UX improvements with clearer grouped controls in settings and onboarding.
- Playback routing summary visibility in Integrations.

### Changed

- Docker runtime defaults are now image-first in `docker-compose.yml`.
- Default Placeholdarr runtime image switched to GHCR: `ghcr.io/theindiearmy/placeholdarr:main-db-latest`.
- Postgres image reference normalized to `docker.io/library/postgres:15-alpine`.
- `docker-compose.override.yml` now focuses on machine-specific overrides and keeps build behavior opt-in.
- Playback fallback timeout configuration was consolidated into the Search Scope flow to reduce redundant controls.

### Fixed

- Prevented internal playback ranking/fallback implementation fields from leaking as raw JSON or low-level fields in UI flows.
- Ensured production compose path stays image-based unless an explicit dev compose merge is used.

