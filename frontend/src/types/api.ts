export type DashboardTab =
  | "activity"
  | "library"
  | "collections"
  | "posters"
  | "calendar"
  | "logs"
  | "settings"
  | "setup";

export type ActivitySubPage = "placeholders" | "tasks" | "operations" | "watchlist";

export type TaskKey =
  | "full_sync"
  | "lite_sync"
  | "calendar_sync"
  | "calendar_only"
  | "placeholder_refresh"
  | "collections_sync"
  | "overlays_sync"
  | "watchlist_sync";

export interface ScheduledTaskRow {
  task_key: TaskKey;
  label: string;
  enabled: boolean;
  interval_hours: number;
  interval_label: string;
  schedule_label?: string;
  timezone?: string;
  /** Dashboard clock format for absolute next-run display. */
  clock_format?: "12h" | "24h" | string;
  next_run: string | null;
  running: boolean;
  last_run: string | null;
  last_duration_seconds: number | null;
  last_status: string | null;
}

/** Generic live progress blob from ``scheduled_task_run.summary.live``. */
export interface TaskRunLiveProgress {
  seq?: number;
  updated_at?: string;
  kind?: string;
  label?: string;
  /** e.g. determining | updating (current headline stage; bars live under ``phases``). */
  stage?: string;
  stage_label?: string;
  overall_pct?: number;
  units_done?: number;
  units_total?: number;
  unit_label?: string;
  /** Durable per-pipeline-step bars; completed phases stay for the whole run. */
  phases?: Array<{
    key: string;
    label?: string;
    done?: number;
    total?: number;
    status?: string;
    /** Count cards shown when the phase bar is expanded. */
    metrics?: Array<{ label?: string; value?: string | number }>;
    /** Nested bars (e.g. one per ARR instance under ARR catalog sync). */
    units?: Array<{
      key?: string;
      label?: string;
      done?: number;
      total?: number;
      status?: string;
    }>;
  }>;
  active_units?: Array<{
    index: number;
    done?: number;
    total?: number;
    status?: string;
    label?: string;
    reason?: string;
    finished_at?: string;
  }>;
  detail_sections?: Array<{
    name?: string;
    status?: string;
    metrics?: Array<{ label?: string; value?: string | number }>;
  }>;
}

export interface TaskRunRow {
  id: number;
  task_key: TaskKey | string;
  task_label: string;
  trigger: string;
  /** working | done | failed | stopped | skipped */
  status: string;
  started_at: string | null;
  ended_at: string | null;
  duration_seconds: number | null;
  sync_duration_seconds?: number | null;
  wall_clock_duration_seconds?: number | null;
  art_backfill_pending?: boolean;
  error_message?: string | null;
  skip_reason?: string | null;
  details?: string | null;
  progress?: ActivityRow["progress"];
  live?: TaskRunLiveProgress | null;
  /** Real overlay run outcomes when ``summary.live`` is missing (revert / refresh). */
  real_art?: Record<string, unknown> | null;
}

export interface TaskRunStatusResponse {
  working: boolean;
  run: TaskRunRow | null;
  /** All WORKING runs so Activity can update live bars when several tasks overlap. */
  working_runs?: TaskRunRow[];
}

export interface StatsResponse {
  movies: {
    total: number;
    placeholders: number;
    downloaded: number;
    future_outside_lookahead: number;
  };
  series: {
    total: number;
  };
  episodes: {
    total: number;
    placeholders: number;
    downloaded: number;
    future_outside_lookahead: number;
  };
  placeholders_on_disk: number;
  jobs: {
    pending: number;
    failed: number;
    done: number;
  };
  last_sync: string | null;
}

export interface ActivityRow {
  id?: string | number;
  type: "job" | "event";
  source?: string | null;
  event_type?: string | null;
  job_type?: string | null;
  display_name?: string | null;
  status?: string | null;
  error?: string | null;
  details?: string | null;
  time?: string | null;
  progress?: {
    running?: boolean;
    sections?: Array<{
      name: string;
      status: "pending" | "working" | "done" | "failed" | "skipped" | string;
      started_at?: string | null;
      ended_at?: string | null;
      duration_seconds?: number | null;
      metrics?: Array<{ label: string; value: string | number | null | undefined; tooltip?: string }>;
    }>;
    log_file?: string;
    /** Batched queue-monitor titles (Radarr/Sonarr download emulation). */
    queue_items?: Array<{
      kind?: string;
      title?: string;
      subtitle?: string;
      instance?: string;
      line?: string;
      arr_percent?: number | null;
    }>;
    /** Grouped event rows (collapsed summary expands to per-event lines). */
    grouped_events?: Array<{
      id?: number | string;
      display_name?: string;
      status?: string;
      source?: string | null;
      details?: string | null;
      error?: string | null;
      time?: string | null;
    }>;
  };
}

export interface PlaceholderActivityRow {
  id: number | string;
  type: "placeholder";
  action: "Created" | "Deleted" | "Status";
  item_type: "movie" | "episode" | "batch" | "series";
  item_title: string;
  series_title?: string | null;
  path: string;
  reason: string;
  status: string;
  time?: string | null;
  /** Server-side batch (calendar status sync or series-add creates); expands in the UI. */
  group_kind?: "calendar_status_sync" | "series_create_batch" | "series_added_create" | "series_bulk_delete" | string;
  children?: PlaceholderActivityChildRow[];
}

export interface PlaceholderActivityChildRow {
  id: number | string;
  type?: "placeholder";
  action?: string;
  item_type?: "movie" | "episode" | "series" | "batch";
  item_title?: string;
  series_title?: string | null;
  path?: string;
  reason?: string;
  status?: string;
  time?: string | null;
}

export type LibraryItemType = "movie" | "series";

export interface LibraryItemStats {
  downloaded?: number;
  placeholders?: number;
  future?: number;
  missing?: number;
  episode_total?: number;
  episode_files?: number;
  episode_placeholders?: number;
  episode_future?: number;
  episode_missing?: number;
}

export interface LibraryItem {
  id: string;
  item_id: number;
  type: LibraryItemType;
  title: string;
  year: number;
  tmdb_id?: number | null;
  tvdb_id?: number | null;
  imdb_id?: string | null;
  /** Series network (Sonarr). */
  network?: string | null;
  poster_url?: string | null;
  backdrop_url?: string | null;
  /** @deprecated Prefer instance_key / instance_label; backend may omit. */
  is_4k?: boolean;
  instance_key?: string | null;
  instance_id?: string | null;
  instance_label?: string | null;
  arr_link?: string | null;
  determination?: string | null;
  status?: string | null;
  has_file: boolean;
  has_placeholder: boolean;
  is_future: boolean;
  has_missing: boolean;
  overview?: string | null;
  /** Movie: theatrical release (in cinemas), ISO date. */
  theater_release_date?: string | null;
  /** Movie: digital release, ISO date. */
  digital_release_date?: string | null;
  /** Movie: physical release, ISO date. */
  physical_release_date?: string | null;
  /** Series: Sonarr first-aired / premiere (ISO date). */
  premiere_date?: string | null;
  /** Series: latest episode air date on or before today (ISO date). */
  last_aired_date?: string | null;
  /** When this title was first indexed in Placeholdarr (ISO 8601). */
  created_at?: string | null;
  /** Last catalog/metadata update for this row (ISO 8601). */
  updated_at?: string | null;
  stats: LibraryItemStats;
}

export interface LibraryResponse {
  items: LibraryItem[];
  count: number;
  total: number;
  version: number | string;
}

export interface LibraryVersionResponse {
  movies_version: number;
  series_version: number;
}

/** Deep link to an ARR instance (Radarr / Sonarr) from detail views. */
export interface ArrInstanceOpenLink {
  label: string;
  url: string;
  movie_id?: number;
  series_id?: number;
  has_file?: boolean;
  has_placeholder?: boolean;
  /** When false, this ARR instance does not have this title/show; UI shows "-" for the status line. */
  present?: boolean;
  /** Monitored flag for this title on this ARR instance (when known). */
  monitored?: boolean;
  episode_files?: number;
  episode_placeholders?: number;
  /** Episodes tracked for this show on this Sonarr instance (for ``files/total`` on series detail). */
  episode_total?: number;
}

export interface DetailRatingDisplay {
  source: string;
  value: string;
  votes?: string | null;
  is_default?: boolean;
}

export interface DetailActorDisplay {
  name: string;
  role?: string | null;
}

export interface DetailCollectionMember {
  /** Placeholdarr movie id when this title is in the catalog; null for TMDB-only. */
  id?: number | null;
  tmdbid?: number | null;
  title: string;
  year?: number | null;
  poster_url?: string | null;
  /** downloaded | placeholder | missing | not_in_library */
  status: "downloaded" | "placeholder" | "missing" | "not_in_library";
  /** Highlight the title currently being viewed. */
  is_current?: boolean;
}

export interface PolicyTagControl {
  source?: "manual" | "tag" | null;
  matching_never_tags: string[];
  matching_pinned_tags: string[];
  conflict: boolean;
  controlled_by_tag: boolean;
  desired_from_tags: "auto" | "never" | "pinned";
}

export interface MovieDetailResponse {
  ok: true;
  type: "movie";
  id: number;
  title: string;
  year: number;
  overview?: string | null;
  poster_url?: string | null;
  backdrop_url?: string | null;
  runtime?: number | null;
  certification?: string | null;
  genres?: string[] | null;
  studio?: string | null;
  ratings?: Record<string, unknown> | null;
  ratings_display?: DetailRatingDisplay[];
  collection?: Record<string, unknown> | null;
  collection_title?: string | null;
  collection_tmdb_id?: number | null;
  collection_members?: DetailCollectionMember[];
  collection_total?: number | null;
  actors?: DetailActorDisplay[];
  directors?: DetailActorDisplay[];
  trailer_url?: string | null;
  /** @deprecated Prefer instance_key / instance_label; backend may omit. */
  is_4k?: boolean;
  instance_key?: string | null;
  instance_id?: string | null;
  instance_label?: string | null;
  arr_link?: string | null;
  /** One entry per configured instance that has this title (same TMDB id). */
  arr_instance_links?: ArrInstanceOpenLink[];
  imdbid?: string | null;
  tmdbid?: number | null;
  status?: string | null;
  /** Placeholder display status (REQUEST, SEARCHING, …) — not legacy movie.status. */
  display_status?: string | null;
  determination?: string | null;
  placeholder_policy?: "auto" | "never" | "pinned";
  force_placeholder?: boolean;
  block_placeholder?: boolean;
  force_placeholder_despite_sibling?: boolean;
  placeholder_policy_source?: "manual" | "tag" | "auto_add" | null;
  policy_tag_control?: PolicyTagControl | null;
  has_file: boolean;
  has_placeholder: boolean;
  placeholder_filepath?: string | null;
  file_path?: string | null;
  file_size_bytes?: number | null;
  library_path?: string | null;
  placeholder_folder?: string | null;
  radarr_id?: number | null;
  last_found_in_arr?: string | null;
  radarr_quality?: string | null;
  radarr_monitored?: boolean;
  radarr_release_status?: string | null;
  /** Resolved Radarr tag labels for this title (from payload tag ids). */
  radarr_tags?: string[];
  theater_release_date?: string | null;
  digital_release_date?: string | null;
  physical_release_date?: string | null;
  last_search?: string | null;
  updated_at?: string | null;
  created_at?: string | null;
  watchlist?: LibraryWatchlistSection | null;
}

export interface LibraryWatchlistUser {
  plex_user_id: string;
  title: string;
  username?: string | null;
  thumb_url?: string | null;
  is_admin?: boolean;
  watchlisted_as?: string | null;
}

export interface LibraryWatchlistEntry {
  watchlist_item_id: number;
  watchlist_title: string;
  watchlist_year?: number | null;
  status?: string | null;
  alias_of_library?: string | null;
  remapped?: boolean;
  users: LibraryWatchlistUser[];
}

export interface LibraryWatchlistSection {
  entries: LibraryWatchlistEntry[];
  users: LibraryWatchlistUser[];
  alias_titles: string[];
}

export interface SeriesEpisodeDetail {
  id: number;
  episode_number: number;
  title: string;
  air_date?: string | null;
  overview?: string | null;
  still_url?: string | null;
  has_file: boolean;
  has_placeholder: boolean;
  determination?: string | null;
  placeholder_policy?: "auto" | "never" | "pinned";
  force_placeholder?: boolean;
  block_placeholder?: boolean;
  force_placeholder_despite_sibling?: boolean;
  /** True when series Never/Pinned locks this chip (Option A). */
  policy_locked?: boolean;
  status?: string | null;
  display_status?: string | null;
  sonarr_quality?: string | null;
  sonarr_monitored?: boolean;
  placeholder_filepath?: string | null;
  file_size_bytes?: number | null;
  runtime?: number | null;
}

export interface SeriesSeasonDetail {
  id: number;
  season_number: number;
  title?: string | null;
  overview?: string | null;
  has_files: boolean;
  episode_total: number;
  episode_files: number;
  episode_placeholders: number;
  episode_missing?: number;
  episode_future?: number;
  monitored?: boolean;
  poster_url?: string | null;
  placeholder_policy?: "auto" | "never" | "pinned";
  force_placeholder?: boolean;
  block_placeholder?: boolean;
  policy_locked?: boolean;
  episodes: SeriesEpisodeDetail[];
}

export interface SeriesDetailResponse {
  ok: true;
  type: "series";
  id: number;
  title: string;
  year: number;
  overview?: string | null;
  poster_url?: string | null;
  backdrop_url?: string | null;
  runtime?: number | null;
  certification?: string | null;
  genres?: string[] | null;
  network?: string | null;
  network_logo_url?: string | null;
  ratings?: Record<string, unknown> | null;
  ratings_display?: DetailRatingDisplay[];
  actors?: DetailActorDisplay[];
  /** @deprecated Prefer instance_key / instance_label; backend may omit. */
  is_4k?: boolean;
  instance_key?: string | null;
  instance_id?: string | null;
  instance_label?: string | null;
  arr_link?: string | null;
  /** One entry per configured instance that has this show (same TVDB id). */
  arr_instance_links?: ArrInstanceOpenLink[];
  imdbid?: string | null;
  tvdbid?: number | null;
  tmdb_id?: number | null;
  status?: string | null;
  sonarr_status?: string | null;
  sonarr_monitored?: boolean;
  /** Resolved Sonarr series tag labels (from payload tag ids). */
  sonarr_tags?: string[];
  placeholder_policy?: "auto" | "never" | "pinned";
  force_placeholder?: boolean;
  block_placeholder?: boolean;
  /** Current TV placeholder density setting (episode | season | series). */
  tv_placeholder_density?: "episode" | "season" | "series" | string | null;
  placeholder_policy_source?: "manual" | "tag" | "auto_add" | null;
  policy_tag_control?: PolicyTagControl | null;
  first_aired?: string | null;
  last_aired_date?: string | null;
  episode_stats?: {
    total: number;
    files: number;
    placeholders: number;
    future: number;
    missing: number;
  };
  updated_at?: string | null;
  created_at?: string | null;
  seasons: SeriesSeasonDetail[];
  watchlist?: LibraryWatchlistSection | null;
}

export interface DetailErrorResponse {
  ok: false;
  message: string;
}

export type DetailResponse = MovieDetailResponse | SeriesDetailResponse | DetailErrorResponse;

export interface LogsResponse {
  lines: string[];
  file?: string | null;
  /** Log files capture full verbosity (VERBOSE/DEBUG and above); console stays INFO-only. */
  capture_level?: string | null;
  /** Monotonic line id for incremental live streaming; 0 when tail came from the log file. */
  latest_id?: number;
  /** `live` when served from the in-process buffer; `file` on cold start fallback. */
  source?: "live" | "file" | string | null;
}

export interface CalendarLegendItem {
  key: string;
  label: string;
  icon?: string;
}

export interface CalendarItem {
  id: string;
  item_id: number;
  series_id?: number;
  season_number?: number | null;
  episode_number?: number | null;
  /** Same calendar day + series; spotlight uses first `item_id`. */
  group_episode_ids?: number[];
  group_episode_count?: number;
  media_type: "movie" | "episode";
  title: string;
  subtitle?: string;
  release_date: string;
  in_lookahead_window: boolean;
  days_until?: number | null;
  status?: string | null;
  reason?: string | null;
  has_file: boolean;
  has_placeholder: boolean;
  /** @deprecated Prefer instance_key; backend may omit. */
  is_4k?: boolean;
  instance_key?: string | null;
  arr_link?: string | null;
  release_type?: "inCinemas" | "digitalRelease" | "physicalRelease";
  release_type_label?: string;
  release_type_preferred?: boolean;
}

export interface CalendarDay {
  iso_date: string;
  day_number: number;
  is_current_month: boolean;
  is_today: boolean;
  in_lookahead_window: boolean;
  item_count: number;
  items: CalendarItem[];
}

export interface CalendarResponse {
  ok: true;
  month: string;
  month_label: string;
  today_month: string;
  previous_month: string;
  next_month: string;
  weekday_labels: string[];
  lookahead: {
    days: number;
    mode: string;
    start_date: string;
    end_date?: string | null;
    label: string;
  };
  legend: {
    movie_release_types: CalendarLegendItem[];
    media_types: CalendarLegendItem[];
  };
  summary: {
    movie_count: number;
    episode_count: number;
    total_count: number;
    in_window_count: number;
  };
  weeks: CalendarDay[][];
}

export interface CalendarErrorResponse {
  ok: false;
  message: string;
}

export interface SettingsFieldOption {
  value: string;
  label: string;
}

export interface SettingsField {
  key: string;
  section: string;
  label: string;
  description: string;
  type: "bool" | "int" | "url" | "path" | "string" | "choice" | "string_list" | "task_schedule";
  required: boolean;
  secret: boolean;
  restart_required: boolean;
  value: unknown;
  saved_value?: unknown;
  has_saved_value?: boolean;
  options?: SettingsFieldOption[];
  /** Default chip values for string_list settings. */
  default?: string[];
  /** When set, the field is only interactive if the parent setting is enabled (bool). */
  depends_on?: string;
  /** When set, the field is non-interactive while the parent bool setting is enabled. */
  disabled_when?: string;
  /** When true, the UI toggle is the opposite of the stored bool (store still uses the schema key semantics). */
  invert_bool?: boolean;
  /** Indent under the parent setting in the settings UI. */
  nested?: boolean;
  /** When true, Settings/Play render destination multi-select instead of freeform chips. */
  playback_dest_filter?: boolean;
  /** Inclusive bounds for `type: "int"` fields (enforced on save and in the UI). */
  min?: number;
  max?: number;
}

export interface SettingsSection {
  name: string;
  fields: SettingsField[];
}

export interface HealthResponse {
  ok: boolean;
  app_version?: string;
  frontend_build?: string;
}

export interface ReadyResponse {
  ok: boolean;
  startup_sync_complete: boolean;
}

export type DashboardEvent =
  | { type: "ping"; ts: number }
  | { type: "startup_sync_complete"; value: boolean }
  | { type: "library_version"; movies_version: number; series_version: number }
  | { type: "task_runs_version"; version: string };

export interface SettingsStatus {
  setup_complete: boolean;
  setup_completed_at?: string | null;
  configured_settings: number;
  available_settings: number;
  /** False while the background startup ARR sync is still running (workers may be gated). */
  startup_sync_complete?: boolean;
}

export interface SettingsPayload {
  status: SettingsStatus;
  sections: SettingsSection[];
  /** IANA timezone from container/process ``TZ`` (unset → UTC). */
  timezone?: string | null;
  /** Not a settings field — used to display webhook URLs Radarr/Sonarr/etc. need. */
  webhook_api_key?: string | null;
  /** Library dest folders for Playback filter multi-select (Movies / TV). */
  playback_dest_options?: { movies: string[]; tv: string[] };
}

export interface SaveSettingsResponse {
  ok: boolean;
  errors?: Record<string, string>;
  saved_keys?: string[];
  restart_required_keys?: string[];
  status?: SettingsStatus;
  nfo_backfill_keys_changed?: string[];
  nfo_backfill?: { ok?: boolean; enqueued?: boolean; scope?: string };
  art_backfill_keys_changed?: string[];
  art_backfill?: { ok?: boolean; enqueued?: boolean; scope?: string; pending?: boolean };
}

export interface IntegrationTestResponse {
  ok: boolean;
  message: string;
}

export interface IntegrationStatusEntry {
  ok: boolean;
  message: string;
  checked_at?: string;
  source?: string;
  sticky_failure?: boolean;
  service?: string;
  instance_id?: string;
  arr_type?: string;
  instance_key?: string;
  label?: string;
}

/** Newest playback_start webhook summary for sidebar last-play chrome. */
export interface LastPlaybackSummary {
  id?: number | null;
  at: string;
  source?: string | null;
  source_label?: string | null;
  title?: string | null;
  subtitle?: string | null;
  media_type?: string | null;
  player?: string | null;
  year?: number | null;
}

export interface IntegrationsStatusResponse {
  checked_at: string | null;
  media: Record<string, IntegrationStatusEntry>;
  arr: Record<string, IntegrationStatusEntry>;
  media_has_failure: boolean;
  arr_has_failure: boolean;
  settings_has_failure: boolean;
  /** Newest playback_start webhook time (UTC ISO), when any exist. */
  last_playback_at?: string | null;
  /** Detail for expandable sidebar last-play row. */
  last_playback?: LastPlaybackSummary | null;
}

// ---------------------------------------------------------------------------
// Collections (rule-based Plex collection builder)
// ---------------------------------------------------------------------------

export type CollectionSourceType =
  | "catalog"
  | "tmdb"
  | "tmdb_trending"
  | "tmdb_popular"
  | "tmdb_upcoming"
  | "tmdb_discover"
  | "tmdb_url"
  | "tmdb_list"
  | "tmdb_person"
  | "tmdb_company"
  | "tmdb_keyword"
  | "tmdb_collection"
  | "mdblist"
  | "trakt"
  | "trakt_list"
  | "trakt_chart"
  | "stevenlu"
  | "anilist"
  | "tautulli"
  | "arr_tag";

export interface CollectionSourceBlock {
  type: CollectionSourceType;
  /** tmdb / tmdb_trending */
  window?: "day" | "week";
  /** tmdb discover / tmdb_discover */
  genre_ids?: number[];
  year_from?: number | null;
  year_to?: number | null;
  provider_ids?: number[];
  watch_region?: string;
  min_vote_average?: number | null;
  /** tmdb discover|page / tmdb_discover / tmdb_url / legacy tmdb company|keyword URL pages */
  sort_by?: string | null;
  /** tmdb_list / tmdb_person / tmdb_company / tmdb_keyword / tmdb_collection — id or TMDB URL */
  list_id?: string;
  tmdb_ref?: string;
  /** mdblist / trakt list / anilist / stevenlu — pasted URL or user/slug */
  list_ref?: string;
  /** tmdb / trakt / tautulli / legacy trakt_chart subtype */
  subtype?: string;
  /** trakt chart period for watched/played/collected */
  period?: string;
  /** tautulli / tmdb upcoming lookahead window in days */
  days?: number | null;
  minimum_plays?: number;
  /** tmdb upcoming: release type (theater|digital|physical|all for movies; air_date|premiered for TV) */
  release_type?: string | null;
  /** tmdb upcoming/discover: optional ISO 3166-1 release region */
  region?: string | null;
  /** tmdb upcoming/discover: optional ISO 639-1 original language */
  original_language?: string | null;
  /** arr_tag */
  instance_key?: string;
  tag_id?: number | null;
  /** per-source candidate cap */
  limit?: number;
}

export type CollectionFilterField =
  | "genre"
  /** @deprecated Legacy; normalized to genre.tmdb_values on save/load. */
  | "tmdb_genre"
  | "year"
  | "certification"
  | "studio_network"
  | "monitored"
  | "quality_profile"
  | "original_language"
  | "instance"
  | "release_window"
  | "rating";

export type CollectionReleaseWindowBasis =
  | "premiered"
  | "latest_episode"
  | "latest_season"
  | "theater"
  | "digital"
  | "physical";

/** Year filter: premiere/release year vs TV first–last air overlap. */
export type CollectionYearBasis = "premiered" | "aired_during";

/** Radarr nested rating providers for movie rating filters. TV uses Sonarr's flat score. */
export type CollectionRatingProvider =
  | "imdb"
  | "tmdb"
  | "trakt"
  | "metacritic"
  | "rottenTomatoes";

export interface CollectionFilterBlock {
  field: CollectionFilterField;
  op?: string;
  value?: string | number | boolean | null;
  value_to?: number | null;
  /** Genre: catalog/Arr genre names. Other multi-value fields: their chip keys. */
  values?: string[];
  /** Genre only: TMDB genre ids as strings (TV dual-list / movie unified list). */
  tmdb_values?: string[];
  /** release_window: TV air-date mode or movie release type. year: premiere vs was-airing-during. */
  basis?: CollectionReleaseWindowBasis | CollectionYearBasis | null;
  /** rating only (movies): which Radarr ratings.* key to use. */
  provider?: CollectionRatingProvider | null;
  /** rating only: require at least this many votes on the chosen score. */
  min_votes?: number | null;
}

export type CollectionSortOption = "popularity" | "release_date" | "latest_aired" | "title" | "rating";

/** Boolean filter tree: groups carry and/or and may nest rules or sub-groups (depth ≤ 3). */
export interface CollectionFilterGroup {
  op: "and" | "or";
  children: CollectionFilterNode[];
}

export type CollectionFilterNode = CollectionFilterBlock | CollectionFilterGroup;

/** Legacy recipes store a flat rule list (implicit single AND group). */
export type CollectionFilters = CollectionFilterBlock[] | CollectionFilterGroup;

export interface CollectionPinnedItem {
  tmdb_id?: number | null;
  tvdb_id?: number | null;
  imdb_id?: string | null;
  title: string;
  year?: number | null;
  poster?: string | null;
}

export interface CollectionPins {
  include?: CollectionPinnedItem[];
  exclude?: CollectionPinnedItem[];
}

export type CollectionSetCategory =
  | "genre"
  | "decade"
  | "content_rating"
  | "tag"
  | "release_timing"
  | "tmdb_charts"
  | "tmdb_genre"
  | "tmdb_studio";

export interface CollectionSetConfig {
  category: CollectionSetCategory;
  /** @deprecated Legacy alias; prefer category. Still accepted when loading older recipes. */
  dimension?: CollectionSetCategory;
  selection_mode: "all" | "include" | "exclude";
  values: string[];
  title_pattern: string;
  sort?: CollectionSortOption | null;
  limit?: number | null;
  min_items?: number;
  /** Required when category is tag. */
  instance_key?: string | null;
  /** release_timing: which release date to use (theater/digital/physical or TV premiere modes). */
  release_basis?: string | null;
  /** TMDB categories: optional ISO 3166-1 release region (e.g. "US"). Null/empty = all regions. */
  region?: string | null;
  /** TMDB categories: optional ISO 639-1 original language (e.g. "en"). Null/empty = all languages. */
  original_language?: string | null;
  /** tmdb_charts Upcoming: lookahead window in days override (null = follow global Coming Soon lookahead). */
  upcoming_days?: number | null;
  /** tmdb_charts Upcoming (TV only): air_date | premiered. Movies follow global PREFERRED_MOVIE_DATE_TYPE. */
  upcoming_release_type?: string | null;
  /** Titles previously synced per Plex section id (server-managed). */
  managed_by_section?: Record<string, string[]>;
}

/** Plex Visible On hub promotion (Library Recommended / Home / Shared users' Home). */
export interface CollectionVisibleOn {
  /** Library Recommended row. */
  library?: boolean;
  /** Server owner Home. */
  home?: boolean;
  /** Shared users' / friends' Home. */
  shared?: boolean;
}

export interface CollectionDefinition {
  /** "collection_set" for one-config → many Plex collections; omit / "recipe" for normal recipes. */
  mode?: "recipe" | "collection_set";
  collection_set?: CollectionSetConfig;
  sources: CollectionSourceBlock[];
  filters: CollectionFilters;
  limit?: number | null;
  sort?: CollectionSortOption | null;
  /** When sort is rating (movies): which Radarr ratings.* key to order by. */
  sort_provider?: CollectionRatingProvider | null;
  pins?: CollectionPins;
  /**
   * When true, sync may claim an existing unlabeled Plex collection with the same
   * title (per library) instead of refusing. Membership then follows the recipe.
   */
  adopt_existing?: boolean;
  /**
   * When true, titles on this collection bypass the global Coming Soon lookahead window
   * during placeholder determination (still respecting Never and monitored suppression),
   * and Upcoming window days are no longer capped to the global lookahead.
   */
  ignore_lookahead?: boolean;
  /** Promote the collection as a Plex hub row (Plex Pass). Defaults all off. */
  visible_on?: CollectionVisibleOn | null;
  /**
   * @deprecated Phase U1 sourced stubs. Prefer ``auto_add``. Kept for legacy recipes on this branch.
   */
  placeholders?: CollectionPlaceholders | null;
  /** Auto Add missing titles from the recipe cut to Arr, with prune. */
  auto_add?: CollectionAutoAdd | null;
}

/** One Arr destination for Auto Add. */
export interface CollectionAutoAddTarget {
  arr_instance_key: string;
  quality_profile_id: number;
  root_folder_path: string;
}

/** Recipe Auto Add to Arr (Phase AA). */
export interface CollectionAutoAdd {
  enabled: boolean;
  /** One or more Arr instances to add missing titles to. */
  targets: CollectionAutoAddTarget[];
  /**
   * @deprecated Prefer ``targets``. Still accepted on load for single-target recipes.
   */
  arr_instance_key?: string;
  /** @deprecated Prefer ``targets``. */
  quality_profile_id?: number;
  /** @deprecated Prefer ``targets``. */
  root_folder_path?: string;
  /** Days a title must be off the cut before prune (1 to 90). */
  prune_days: number;
  /** remove = delete Arr row; never = set placeholder policy to Never (auto-restores on re-entry) and keep the Arr row. */
  prune_mode?: "remove" | "never";
  /** Optional Arr tag override; default placeholdarr-auto-{recipeId}. */
  arr_tag?: string;
}

/** @deprecated Sourced placeholder settings (demoted; use CollectionAutoAdd). */
export interface CollectionPlaceholders {
  enabled: boolean;
  /** Where a played or kept placeholder is added (play-to-add target). */
  arr_instance_key: string;
  quality_profile_id: number;
  root_folder_path: string;
  /** Days a title must be off the list before its placeholder is removed (1 to 90). */
  prune_days: number;
  /** Create placeholders for future titles even outside the Coming Soon lookahead window. */
  ignore_lookahead?: boolean;
}

/** Counts from the last placeholder sync for a recipe. */
export interface CollectionPlaceholderRunSummary {
  skipped?: "disabled";
  created?: number;
  revived?: number;
  removed?: number;
  pruned_members?: number;
  members?: number;
  covered_by_arr?: number;
  not_stubbed?: number;
}

export interface CollectionAutoAddRunSummary {
  skipped?: "disabled" | "paused";
  added?: number;
  add_errors?: number;
  restored?: number;
  pruned?: number;
  soft_never?: number;
  prune_skipped?: number;
  members?: Record<string, unknown>;
  tag?: string;
  prune_mode?: string;
  cut_count?: number;
}

export interface CollectionRunSummary {
  status: "ok" | "error" | "cleared" | "removed" | "skipped" | "dormant" | "paused";
  mode?: "collection_set" | string;
  error?: string;
  reason?: string;
  window_cleared?: boolean;
  when_inactive_applied?: "keep" | "clear" | "delete";
  pinned_in?: number;
  pinned_out?: number;
  tmdb_candidates?: number | null;
  matched_in_catalog?: number;
  after_filters?: number;
  selected?: number;
  in_target_library?: number | null;
  unresolved?: number | null;
  /** Source titles not in ARR (last run). Pre-filter; not Plex unresolved. */
  missing_from_arr_count?: number;
  /** Titles missing now that were not in the previous run's missing set. Null = no baseline yet. */
  missing_from_arr_new?: number | null;
  missing_from_arr_keys?: string[];
  synced?: { added: number; removed: number; total: number; created: boolean };
  placeholders?: CollectionPlaceholderRunSummary;
  auto_add?: CollectionAutoAddRunSummary;
  libraries?: CollectionLibrarySyncSummary[];
  collection_set?: {
    category?: string;
    dimension?: string;
    collection_count?: number;
    collections?: {
      value: string;
      title: string;
      plex_section_id?: number;
      selected?: number;
      synced?: { added: number; removed: number; total: number; created: boolean };
    }[];
    managed_titles?: Record<string, string[]>;
    removed_titles?: string[];
  };
}

export interface CollectionLibrarySyncSummary {
  plex_section_id: number;
  in_target_library?: number | null;
  unresolved?: number | null;
  plex_error?: string | null;
  synced?: { added: number; removed: number; total: number; created: boolean };
}

export interface CollectionActiveWindow {
  /** MM-DD, annually recurring; wrap-around (start > end) spans the new year. */
  start: string;
  end: string;
  when_inactive: "keep" | "clear" | "delete";
}

export interface CollectionRecipe {
  id: number;
  name: string;
  enabled: boolean;
  plex_section_id: number;
  /** Extra + primary Plex section ids (same type). First id matches plex_section_id. */
  plex_section_ids?: number[];
  plex_section_type: "movie" | "show";
  collection_title: string;
  /** Owned Plex collection ratingKeys per section: { sectionId: { title: ratingKey } }. Read-only. */
  plex_collection_keys?: Record<string, Record<string, string>>;
  definition: CollectionDefinition;
  /** Null = follow the global collections schedule. Legacy hour interval. */
  run_interval_hours: number | null;
  /** Null = follow global; otherwise Interval/Daily/Weekly/Monthly/Cron. */
  run_schedule?: Record<string, unknown> | null;
  active_window: CollectionActiveWindow | null;
  /** Whether today falls inside the active window (always true without one). */
  window_active: boolean;
  last_run_at: string | null;
  last_run_summary: CollectionRunSummary | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface CollectionRecipesResponse {
  recipes: CollectionRecipe[];
  tmdb_configured: boolean;
  trakt_configured: boolean;
  tautulli_configured?: boolean;
}

export interface PlexSectionOption {
  id: number;
  title: string;
  type: "movie" | "show";
  item_count: number;
}

export interface CollectionTmdbMeta {
  configured: boolean;
  genres: { id: number; name: string }[];
  providers: { id: number; name: string; priority?: number | null }[];
  regions: { code: string; name: string }[];
  studios?: { id: number; name: string }[];
  calendar_lookahead_days?: number;
  default_upcoming_days?: number;
  preferred_movie_date_type?: "inCinemas" | "digitalRelease" | "physicalRelease" | string;
  preferred_movie_release_label?: string;
}

export interface CollectionBuilderMeta {
  instances: { instance_key: string; label: string; arr_type: string }[];
  /** key is "{instance_key}:{profile_id}" — matches engine filter values. */
  quality_profiles: { key: string; name: string; instance_key: string; instance_label: string }[];
  languages: string[];
  /** Distinct Radarr/Sonarr genre names present in the catalog (matches filter evaluation). */
  genres: string[];
  /** Distinct Radarr/Sonarr certifications present in the catalog (matches filter evaluation). */
  certifications: string[];
  /** Decade labels (e.g. 1990s) derived from catalog years. */
  decades?: string[];
  /** Tags from configured *arr instances for arr_tag sources. */
  arr_tags?: { instance_key: string; instance_label: string; tag_id: number; label: string }[];
  tautulli_configured?: boolean;
}

export interface DeterminationExplainStep {
  key: string;
  label: string;
  status: "pass" | "fail" | "skip" | "applied";
  detail?: string | null;
  outcome?: string | null;
}

export interface DeterminationExplainResponse {
  ok: true;
  media_type: "movie" | "episode";
  title: string;
  determination: string;
  deciding_step_key: string;
  summary?: string | null;
  steps: DeterminationExplainStep[];
}

export interface PlaceholderPolicySetResponse {
  ok: boolean;
  placeholder_policy?: "auto" | "never" | "pinned";
  force_placeholder?: boolean;
  block_placeholder?: boolean;
  force_placeholder_despite_sibling?: boolean;
  has_file?: boolean;
  has_placeholder?: boolean;
  action?: string | null;
  job_id?: number | null;
  followup_job_id?: number | null;
  step_label?: string;
  reused?: boolean;
  message?: string;
}

export type CollectionExplainStatus = "pass" | "fail" | "skip";

export interface CollectionExplainCheck {
  status: CollectionExplainStatus;
  detail?: string | null;
  /** Source checks */
  type?: string;
  list_ref?: string | null;
  /** Filter rule checks */
  field?: string;
  op?: string | null;
  value?: string | number | boolean | null;
  value_to?: number | null;
  values?: string[] | null;
  basis?: CollectionReleaseWindowBasis | CollectionYearBasis | null;
  provider?: CollectionRatingProvider | null;
  min_votes?: number | null;
}

export interface CollectionExplainRuleNode extends CollectionExplainCheck {
  kind: "rule";
}

export interface CollectionExplainGroupNode {
  kind: "group";
  op: "and" | "or";
  status: CollectionExplainStatus;
  children: CollectionExplainNode[];
}

export type CollectionExplainNode = CollectionExplainRuleNode | CollectionExplainGroupNode;

export interface CollectionExplainStage {
  key: "sources" | "catalog" | "filters" | "pins" | "limit" | "library";
  status: CollectionExplainStatus;
  detail: string | null;
  checks: CollectionExplainCheck[];
  /** Filters stage only: verdict tree mirroring the filter structure. */
  tree?: CollectionExplainGroupNode | null;
}

export interface CollectionExplainResponse {
  in_collection: boolean;
  stages: CollectionExplainStage[];
}

export interface CollectionPreviewSampleItem {
  id: number;
  title: string;
  year: number | null;
  tmdb_id: number | null;
  tvdb_id: number | null;
  poster: string | null;
  has_file?: boolean;
  has_placeholder?: boolean;
  file_state?: "file" | "placeholder" | "mixed" | "none";
  /** Dry-run determination state for honest preview badges. */
  preview_state?: CollectionLineupState;
  in_libraries?: number[];
}

export interface CollectionMissingFromArrItem {
  title: string;
  year: number | null;
  tmdb_id?: number | null;
  tvdb_id?: number | null;
  imdb_id?: string | null;
  poster: string | null;
}

export interface CollectionPreviewSetRow {
  value: string;
  value_id?: string | null;
  title: string;
  source?: string;
  selected: number;
  matched_in_catalog?: number;
  after_filters?: number;
  in_target_library?: number | null;
  by_library?: Record<string, number>;
  missing_from_arr_count?: number;
  outside_lookahead_count?: number;
  would_add?: number;
  skipped?: "below_min" | string | null;
  min_items?: number;
  definition?: CollectionDefinition;
}

export interface CollectionPreviewResponse {
  mode?: "collection_set" | string;
  set_category?: string;
  /** @deprecated Prefer set_category. */
  set_dimension?: string;
  set_collections?: CollectionPreviewSetRow[];
  set_collection_count?: number;
  set_built_count?: number;
  would_add_total?: number;
  outside_lookahead_count?: number;
  tmdb_candidates: number | null;
  matched_in_catalog: number;
  after_filters: number;
  pinned_in: number;
  pinned_out: number;
  selected: number;
  in_target_library: number | null;
  unresolved: number | null;
  plex_error: string | null;
  libraries?: CollectionLibrarySyncSummary[];
  sample: CollectionPreviewSampleItem[];
  missing_from_arr?: CollectionMissingFromArrItem[];
  missing_from_arr_count?: number;
  missing_from_arr_prefilter_count?: number;
  missing_from_arr_filter_gaps?: string[];
  /** Create placeholders / Auto Add on: the ranked top N and what the next sync does with each title. */
  lineup?: CollectionLineupItem[];
  lineup_summary?: Partial<Record<CollectionLineupState, number>>;
  /** Which feature produced ``lineup`` (dock copy differs). */
  lineup_mode?: "placeholders" | "auto_add";
  /** Why the placeholder / Auto Add lineup could not be built (the shelf preview still renders). */
  placeholders_notice?: string;
}

export type CollectionLineupState =
  | "in_library"
  | "in_plex"
  | "queued"
  | "outside_lookahead"
  | "suppressed"
  | "never"
  | "arr"
  | "sourced"
  | "pending"
  | "leaving"
  | "skipped";

export interface CollectionLineupItem {
  rank: number | null;
  tmdb_id: number | null;
  title: string;
  year?: number | null;
  poster?: string | null;
  state: CollectionLineupState;
  /** dismissed, no_year, or outside_lookahead when state is skipped. */
  reason?: string | null;
  /** Plex sections that already hold this title. Null when Plex could not be read. */
  in_libraries?: number[] | null;
}

export interface CollectionArrAddInstanceOptions {
  instance_key: string;
  label: string;
  arr_type: string;
  quality_profiles: { id: number; name: string }[];
  root_folders: { id?: number | null; path: string }[];
}

export interface CollectionArrAddOptionsResponse {
  instances: CollectionArrAddInstanceOptions[];
}

export interface CollectionArrAddItem {
  title: string;
  year?: number | null;
  tmdb_id?: number | null;
  tvdb_id?: number | null;
  imdb_id?: string | null;
}

export interface CollectionArrAddResult {
  title: string;
  instance_key: string;
  status: "ok" | "skipped" | "error";
  error?: string | null;
}

export interface CollectionArrAddResponse {
  ok: boolean;
  added: number;
  skipped: number;
  errors: number;
  results: CollectionArrAddResult[];
  warnings?: string[];
  message: string;
}
