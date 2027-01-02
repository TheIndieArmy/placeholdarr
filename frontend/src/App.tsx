import {
  Fragment,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type FocusEventHandler,
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { Navigate, Route, Routes, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { copyTextToClipboard } from "./copyToClipboard";
import { ARR_WEBHOOK_SERVICES, PLAYBACK_WEBHOOK_SERVICES } from "./webhookConfig";
import {
  getHealth,
  getIntegrationsStatus,
  getMovieDetail,
  getSeriesDetail,
  getSettingsCurrent,
  getSettingsStatus,
  restartApp,
  failActiveJobs,
  saveSettings,
  testIntegrationConnection,
  type NfoBackfillApplyScope,
  ensureDestFolder,
} from "./api/dashboard";
import { getCollectionPlexSections } from "./api/collections";
import { getMediaServerLibraries, type MediaServerLibraryOption } from "./api/mediaServerLibraries";
import { DestinationMapEditor } from "./settings/DestinationMapEditor";
import { PathMappingsEditor } from "./settings/PathMappingsEditor";
import type { IntegrationsStatusResponse, LastPlaybackSummary, PlexSectionOption } from "./types/api";
import { postTaskAbandon, postTaskRun } from "./api/tasks";
import { fetchJson, postJson, setUnauthorizedHandler, getCsrfToken } from "./api/client";
import { changePassword, getAuthStatus, getWebhookApiKey, logoutAuth, regenerateWebhookApiKey, type AuthStatus } from "./api/auth";
import { dismissWhatsNew, getWhatsNew, groupWhatsNewByVersion, type WhatsNewNotice } from "./api/whatsNew";
import { AuthGate } from "./auth/AuthGate";
import { useViewportMode } from "./viewport/useViewportMode";
import {
  ONBOARDING_STEP_GUIDES,
  ONBOARDING_WIZARD_STEPS,
  DensitySearchIdeasStep,
  StepGuide,
  WelcomeStep,
  type TvDensityChoice,
  type TvDensityRetireWhen,
} from "./onboarding";
import embyIcon from "./assets/services/emby.svg";
import jellyfinIcon from "./assets/services/jellyfin.svg";
import plexIcon from "./assets/services/plex.svg";
import radarrIcon from "./assets/services/radarr.svg";
import sonarrIcon from "./assets/services/sonarr.svg";
import placeholdarrLogoBlue from "./assets/Placeholdarr_blue.svg";
import placeholdarrLogoYellow from "./assets/Placeholdarr_yellow.svg";
import type { Brand, ThemeMode } from "./brandTypes";
import { ToggleSwitch } from "./ToggleSwitch";
import { BrandSelect } from "./BrandSelect";
import { BrandCheckbox } from "./BrandCheckbox";
import { SettingsStringListChips } from "./SettingsStringListChips";
import {
  PlaybackDestFilterControls,
  PLAYBACK_DEST_FILTER_KEYS,
  isPlaybackDestFilterKey,
  playbackDestOptionsFromValues,
} from "./settings/PlaybackDestFilterControls";
import { ScheduleTimezoneNote, TaskScheduleEditor } from "./settings/TaskScheduleEditor";
import { UI_SECTION_FRAME_CLASS, UI_SECTION_LEGEND_CLASS } from "./uiSectionFrame";

import { TmdbAttribution } from "./TmdbAttribution";
import {
  getBrandSemanticTokens,
  PLACEHOLDARR_SPECTRAL_CYAN_HEX,
  semanticTokensToCssVars,
  type BrandSemanticTokens,
} from "./brandSemanticTheme";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "./brandAccentUi";
import {
  DATE_FORMAT_OPTIONS,
  STATUS_AND_LAYOUT_DATE_TOKENS,
  formatDateToken,
  normalizeDateFormat,
} from "./dateFormats";
import type {
  ActivityRow,
  ActivitySubPage,
  ArrInstanceOpenLink,
  ScheduledTaskRow,
  TaskRunRow,
  CalendarDay,
  CalendarResponse,
  DashboardTab,
  MovieDetailResponse,
  SeriesDetailResponse,
  SeriesSeasonDetail,
  SeriesEpisodeDetail,
  SettingsField,
  SettingsPayload,
  SettingsStatus,
  StatsResponse,
} from "./types/api";
import { LibraryPanel } from "./library/LibraryPanel";
import {
  LibraryReconcileProvider,
  LibraryReconcileSidebarFooter,
} from "./library/LibraryReconcileContext";
import { DetailRoutePage } from "./library/detail/DetailRoutePage";
import { titleSortKey, type LibrarySortKey } from "./library/librarySort";
import {
  LIBRARY_MOVIES_SORT_KEY,
  LIBRARY_TV_SORT_KEY,
  librarySortOptionsForShelf,
  readStoredLibrarySort,
} from "./library/librarySortSettings";
import { useLibraryShelves } from "./library/useLibraryShelves";
import { ConfirmModal } from "./ConfirmModal";
import { CollectionsPanel } from "./collections/CollectionsPanel";
import { OrderingNext } from "./collections/next/OrderingNext";
import DummyMediaSettings from "./DummyMediaSettings";
import PosterLayoutDesigner, { type RecipeStudioLayout } from "./settings/PosterLayoutDesigner";
import { OverlaysControlPanel } from "./overlays/OverlaysControlPanel";
import { fetchOverlayRecipe, updateOverlayRecipe, type OverlayRecipe } from "./api/overlayRecipes";
import { useActivityTasks } from "./activity/useActivityTasks";
import { useActivityFeed } from "./activity/useActivityFeed";
import { PlaceholdersPanel } from "./activity/PlaceholdersPanel";
import { TasksPanel } from "./activity/TasksPanel";
import { WatchlistPanel } from "./activity/WatchlistPanel";
import { TaskStatusPillPrototype } from "./activity/TaskStatusPillPrototype";
import { useScheduledTaskSidebarPill } from "./activity/useScheduledTaskSidebarPill";
import { useActiveSearches } from "./activity/useActiveSearches";
import {
  PLEX_OAUTH_META_KEYS,
  PlexMediaConnect,
  plexConnectedSummary,
  plexConnectionChangeSectionsWarning,
} from "./settings/PlexMediaConnect";
import {
  WATCHLIST_ARR_SECTION_KEYS,
  WatchlistArrDefaultsEditor,
  watchlistArrTargetsIncomplete,
} from "./settings/WatchlistArrDefaultsEditor";
import { useCalendarData } from "./calendar/useCalendarData";
import { useLogsStream } from "./logs/useLogsStream";
import { useApiHealthCheck } from "./dashboard/useApiHealthCheck";
import { useDashboardEvents } from "./dashboard/useDashboardEvents";
import { useSetupStatusPoll } from "./dashboard/useSetupStatusPoll";
import { useStartupReadyPoll } from "./dashboard/useStartupReadyPoll";
import {
  clearSetupCompleteInSession,
  markSetupCompleteInSession,
} from "./dashboard/setupSession";

/** Post-save banner only — never shown while the form still has unsaved edits. */
function formatSettingsSaveSuccessMessage(restartRequiredKeys?: string[] | null): string {
  if (restartRequiredKeys && restartRequiredKeys.length > 0) {
    return "Saved · restart recommended";
  }
  return "Saved";
}
const LIBRARY_MOVIES_PATH = "/library";
const LIBRARY_TV_PATH = "/library/tv";
const LIBRARY_SHELF_LABEL_MOVIES = "Movie Library";
const LIBRARY_SHELF_LABEL_TV = "TV Library";
const ACTIVITY_PLACEHOLDERS_PATH = "/activity/placeholders";
const ACTIVITY_TASKS_PATH = "/activity/tasks";
const ACTIVITY_WATCHLIST_PATH = "/activity/watchlist";
const ACTIVITY_OPERATIONS_PATH = "/activity/operations";
const ACTIVITY_DEFAULT_PATH = ACTIVITY_PLACEHOLDERS_PATH;
/** Default home after onboarding / root redirect. */
const HOME_PATH = LIBRARY_MOVIES_PATH;
const LIBRARY_MOVIES_FILTER_KEY = "placeholdarr:library-shelf-filter:movies";
const LIBRARY_TV_FILTER_KEY = "placeholdarr:library-shelf-filter:tv";
/** Legacy single key (pre split movies / TV pages). */
const LIBRARY_FILTER_STORAGE_KEY_LEGACY = "placeholdarr:library-filter";

export type LibraryShelfFilter = "all" | "placeholders" | "future" | "missing";

function isLibraryShelfFilter(v: string | null): v is LibraryShelfFilter {
  return v === "all" || v === "placeholders" || v === "future" || v === "missing";
}

function readStoredShelfFilter(storageKey: string): LibraryShelfFilter {
  try {
    const v = sessionStorage.getItem(storageKey);
    if (isLibraryShelfFilter(v)) return v;
  } catch {
    /* private / blocked storage */
  }
  return "all";
}

/** One-time read of legacy `placeholdarr:library-filter` into shelf filters; clears legacy key when consumed. */
function readLegacyLibraryFilterMigration(): { movies: LibraryShelfFilter; tv: LibraryShelfFilter } | null {
  try {
    const v = sessionStorage.getItem(LIBRARY_FILTER_STORAGE_KEY_LEGACY);
    if (v == null) return null;
    sessionStorage.removeItem(LIBRARY_FILTER_STORAGE_KEY_LEGACY);
    if (v === "movie") return { movies: "all", tv: "all" };
    if (v === "series") return { movies: "all", tv: "all" };
    if (isLibraryShelfFilter(v)) return { movies: v, tv: v };
  } catch {
    /* ignore */
  }
  return null;
}

function getLibraryListShelf(pathname: string): "movies" | "tv" | null {
  const p = pathname.replace(/\/$/, "") || "/";
  if (p === LIBRARY_TV_PATH) return "tv";
  if (p === LIBRARY_MOVIES_PATH) return "movies";
  return null;
}

/** List shelf or infer from detail route so library cache + grid stay warm while viewing an item. */
function getLibraryShelfKey(pathname: string): "movies" | "tv" | null {
  const list = getLibraryListShelf(pathname);
  if (list) return list;
  const p = pathname.replace(/\/$/, "") || "/";
  if (p.startsWith("/library/movie/")) return "movies";
  if (p.startsWith("/library/series/")) return "tv";
  return null;
}

function formatDashboardDataAge(msAgo: number): string {
  const s = Math.floor(msAgo / 1000);
  if (s < 12) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  return `${h}h ago`;
}

/** Relative age for sidebar last-playback (supports multi-day silence). */
function formatLastPlaybackAge(msAgo: number): string {
  const s = Math.floor(Math.max(0, msAgo) / 1000);
  if (s < 12) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ago`;
  const d = Math.floor(h / 24);
  if (d < 14) return `${d}d ago`;
  const w = Math.floor(d / 7);
  return `${w}w ago`;
}

function formatLastPlaybackExact(iso: string): string {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return iso;
  try {
    return new Date(t).toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "medium",
    });
  } catch {
    return new Date(t).toLocaleString();
  }
}

function LastPlaybackSidebarFooter(props: {
  isStudioGlass: boolean;
  summary: LastPlaybackSummary | null | undefined;
  statusLoaded: boolean;
  ageTick: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const glass = props.isStudioGlass;
  const summary = props.summary ?? null;
  const iso = summary?.at ?? null;
  const parsed = iso ? Date.parse(iso) : NaN;
  const hasPlay = Number.isFinite(parsed);
  void props.ageTick;
  const relative = hasPlay
    ? formatLastPlaybackAge(Date.now() - parsed)
    : props.statusLoaded
      ? "never"
      : "…";
  const exact = hasPlay && iso ? formatLastPlaybackExact(iso) : null;

  useEffect(() => {
    if (!hasPlay) setExpanded(false);
  }, [hasPlay]);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setExpanded(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded]);

  const muted = glass ? "text-slate-500" : "text-slate-500";
  const panelClass = glass
    ? "border-[#424753]/50 bg-[#141a24] text-slate-100"
    : "border-[#c5d0de] bg-[#eef3f8] text-slate-900";
  const rowLabel = glass ? "text-slate-500" : "text-slate-500";
  const rowValue = glass ? "text-slate-200" : "text-slate-800";

  const detailRows: Array<{ label: string; value: string }> = [];
  if (exact) detailRows.push({ label: "When", value: exact });
  if (summary?.source_label) detailRows.push({ label: "Source", value: summary.source_label });
  if (summary?.title) {
    const withYear =
      summary.year != null && !String(summary.title).includes(String(summary.year))
        ? `${summary.title} (${summary.year})`
        : summary.title;
    detailRows.push({ label: "Title", value: withYear });
  }
  if (summary?.subtitle) detailRows.push({ label: "Episode", value: summary.subtitle });
  if (summary?.media_type) {
    detailRows.push({
      label: "Type",
      value: summary.media_type.replace(/_/g, " "),
    });
  }
  if (summary?.player) detailRows.push({ label: "Player", value: summary.player });

  return (
    <div className="relative mx-4 mb-1.5 min-w-0">
      <button
        type="button"
        disabled={!hasPlay}
        aria-expanded={hasPlay ? expanded : undefined}
        onClick={() => {
          if (!hasPlay) return;
          setExpanded((v) => !v);
        }}
        title={
          hasPlay
            ? expanded
              ? "Hide last playback details"
              : exact
                ? `Last playback webhook: ${exact}`
                : "Show last playback details"
            : props.statusLoaded
              ? "No playback webhook received yet"
              : "Loading last playback…"
        }
        className={`flex w-full min-w-0 items-center gap-1 text-left text-[11px] font-headline uppercase tracking-wider transition-colors ${muted} ${
          hasPlay ? (glass ? "hover:text-slate-300" : "hover:text-slate-700") : "cursor-default opacity-80"
        }`}
      >
        <span className="min-w-0 flex-1 truncate">Last play · {relative}</span>
        {hasPlay ? (
          <span className="material-symbols-outlined shrink-0 opacity-70" style={{ fontSize: 14 }}>
            {expanded ? "expand_less" : "expand_more"}
          </span>
        ) : null}
      </button>
      {expanded && hasPlay ? (
        <div className={`mt-1.5 overflow-hidden rounded-xl border p-2.5 ${panelClass}`}>
          <div className="mb-2 flex items-start justify-between gap-2">
            <p className={`text-[10px] font-headline uppercase tracking-widest ${rowLabel}`}>
              Last playback
            </p>
            <button
              type="button"
              onClick={() => setExpanded(false)}
              className={`rounded-md p-0.5 ${
                glass
                  ? "text-slate-400 hover:bg-white/10 hover:text-white"
                  : "text-slate-500 hover:bg-black/5 hover:text-slate-800"
              }`}
              aria-label="Collapse last playback details"
            >
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                close
              </span>
            </button>
          </div>
          {detailRows.length ? (
            <dl className="space-y-1.5">
              {detailRows.map((row) => (
                <div key={row.label} className="min-w-0">
                  <dt className={`text-[9px] font-headline uppercase tracking-widest ${rowLabel}`}>{row.label}</dt>
                  <dd className={`mt-0.5 break-words text-[12px] leading-snug normal-case tracking-normal ${rowValue}`}>
                    {row.value}
                  </dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className={`text-[12px] normal-case tracking-normal ${rowValue}`}>
              Playback webhook received{exact ? ` at ${exact}` : ""}.
            </p>
          )}
        </div>
      ) : null}
    </div>
  );
}
const LOG_TAIL_LINES = 2000;
const STUDIO_THEME_MODE_STORAGE_KEY = "placeholdarr:studio-theme-mode";
const SIDEBAR_PINNED_STORAGE_KEY = "placeholdarr:sidebar-pinned";

function readStoredSidebarPinned(): boolean {
  try {
    const v = localStorage.getItem(SIDEBAR_PINNED_STORAGE_KEY);
    // Default expanded (pinned) so existing layouts stay familiar until the user collapses.
    if (v == null) return true;
    return v === "1" || v === "true";
  } catch {
    return true;
  }
}

function readStoredThemeMode(): ThemeMode {
  try {
    const v = localStorage.getItem(STUDIO_THEME_MODE_STORAGE_KEY);
    if (v === "light" || v === "dark") return v;
  } catch {
    /* private / blocked storage */
  }
  return "dark";
}
const SETTINGS_SECTION_ORDER = [
  "Paths",
  "Media Integrations",
  "ARR Integrations",
  "Optional APIs",
  "Density & Lookahead",
  "Playback",
  "Watchlist",
  "Library sync",
  "Calendar",
  "Status Updates",
  "Dummy Video",
  "Advanced",
  "Security",
];

const SETTINGS_SECTION_ICONS: Record<string, string> = {
  Security: "shield_lock",
  "Media Integrations": "hub",
  "ARR Integrations": "dns",
  "Optional APIs": "key",
  Paths: "folder",
  "Library sync": "sync",
  Calendar: "calendar_month",
  "Density & Lookahead": "fast_forward",
  Playback: "play_circle",
  Watchlist: "playlist_add_check",
  "Status Updates": "edit_notifications",
  Posters: "image",
  "Dummy Video": "movie",
  Advanced: "tune",
};
const SETTINGS_SECTION_SLUGS: Record<string, string> = {
  Security: "security",
  "Media Integrations": "media-integrations",
  "ARR Integrations": "arr-integrations",
  "Optional APIs": "optional-apis",
  Paths: "paths",
  "Library sync": "library-sync",
  Calendar: "calendar",
  "Density & Lookahead": "density-lookahead",
  Playback: "playback",
  Watchlist: "watchlist",
  "Status Updates": "status-updates",
  Posters: "posters",
  "Dummy Video": "dummy-video",
  Advanced: "advanced",
};

const POSTER_LANGUAGE_FIELD_KEYS = [
  "POSTER_PRIMARY_SOURCE",
  "PREFER_ORIGINAL_POSTER_LANGUAGE",
  "PREFERRED_POSTER_LANGUAGE",
] as const;

function settingsFieldInteractionDisabled(field: SettingsField, values: Record<string, unknown>): boolean {
  const disabledWhen = field.disabled_when;
  if (disabledWhen) {
    return Boolean(values[disabledWhen]);
  }
  const parentKey = field.depends_on;
  if (!parentKey) return false;
  return !Boolean(values[parentKey]);
}

/** UI checked state for bool settings (honors invert_bool display polarity). */
function settingsBoolUiChecked(field: Pick<SettingsField, "invert_bool">, stored: unknown): boolean {
  const on = Boolean(stored);
  return field.invert_bool ? !on : on;
}

function settingsBoolStoredFromUi(field: Pick<SettingsField, "invert_bool">, uiChecked: boolean): boolean {
  return field.invert_bool ? !uiChecked : uiChecked;
}

function settingsFieldParentDisabled(field: SettingsField, values: Record<string, unknown>): boolean {
  return settingsFieldInteractionDisabled(field, values);
}

function isPosterLanguageGateKey(key: string): boolean {
  return key === "POSTER_PRIMARY_SOURCE";
}

function posterPrimarySourceValue(values: Record<string, unknown>): string {
  return String(values.POSTER_PRIMARY_SOURCE ?? "arr")
    .trim()
    .toLowerCase();
}

function posterLanguageFieldsEnabled(values: Record<string, unknown>): boolean {
  return posterPrimarySourceValue(values) === "tmdb";
}

function isPosterLanguageDetailKey(key: string): boolean {
  return key === "PREFER_ORIGINAL_POSTER_LANGUAGE" || key === "PREFERRED_POSTER_LANGUAGE";
}

function isPosterLanguageFieldKey(key: string): boolean {
  return isPosterLanguageGateKey(key) || isPosterLanguageDetailKey(key);
}

function tmdbApiKeyConfiguredFromSettings(
  payload: SettingsPayload | null | undefined,
  values: Record<string, unknown>,
): boolean {
  if (String(values.TMDB_API_KEY ?? "").trim()) return true;
  for (const section of payload?.sections || []) {
    for (const field of section.fields || []) {
      if (field.key === "TMDB_API_KEY" && field.has_saved_value) return true;
    }
  }
  return false;
}

function settingsFieldIsNested(field: SettingsField): boolean {
  return Boolean(field.nested);
}

/** `min` / `max` / blur clamp for integer settings fields. */
function settingsIntInputProps(
  field: SettingsField,
  onValueChange: (key: string, value: unknown) => void,
): { min?: number; max?: number; step: number; onBlur: FocusEventHandler<HTMLInputElement> } | Record<string, never> {
  if (field.type !== "int") {
    return {};
  }
  const props: {
    min?: number;
    max?: number;
    step: number;
    onBlur: FocusEventHandler<HTMLInputElement>;
  } = { step: 1, onBlur: () => {} };
  if (typeof field.min === "number") {
    props.min = field.min;
  }
  if (typeof field.max === "number") {
    props.max = field.max;
  }
  props.onBlur = (e) => {
    const raw = e.target.value.trim();
    if (raw === "") {
      return;
    }
    const n = Number(raw);
    if (!Number.isFinite(n)) {
      return;
    }
    let v = n;
    if (typeof field.min === "number" && v < field.min) {
      v = field.min;
    }
    if (typeof field.max === "number" && v > field.max) {
      v = field.max;
    }
    const next = String(v);
    if (next !== raw) {
      onValueChange(field.key, next);
    }
  };
  return props;
}

/** Virtual settings sections backed by their own API endpoint, not `/api/settings/current`. */
const VIRTUAL_SETTINGS_SECTIONS = new Set<string>(["Dummy Video"]);

function resolveSettingsSectionFromSlug(slug: string): string | undefined {
  if (!slug.trim()) return undefined;
  if (slug === "status-messages") return "Status Updates";
  // Former Collection Sources URL (bookmarks / old CTAs).
  if (slug === "collection-sources") return "Optional APIs";
  // Former Lookahead settings URL (bookmarks / What's New CTAs).
  if (slug === "lookahead") return "Density & Lookahead";
  // Former Poster Overlay / Poster Language URLs.
  if (slug === "poster-overlay" || slug === "poster-language") return "Posters";
  // Former Watching settings URL (bookmarks / old CTAs).
  if (slug === "watching") return "Watchlist";
  return SETTINGS_SECTION_ORDER.find((name) => SETTINGS_SECTION_SLUGS[name] === slug);
}
const BEHAVIOR_WIZARD_SECTIONS = [
  "ARR Integrations",
  "Library sync",
  "Calendar",
  "Density & Lookahead",
  "Playback",
  "Advanced",
] as const;

/** Shared onboarding section heading (behavior wizard, paths). */
const ONBOARDING_SECTION_TITLE_CLASS =
  "mb-3 pb-2 border-b border-[#424753]/40 text-[18px] font-headline font-bold uppercase tracking-wide text-white";

/**
 * Grouped settings / onboarding section surface: see {@link UI_SECTION_FRAME_CLASS} in uiSectionFrame.ts.
 */

/** Density & Lookahead micro-heading used on stacked framed groups. */
const SETTINGS_DENSITY_LEGEND_CLASS = UI_SECTION_LEGEND_CLASS;

/**
 * Media / ARR service tiles (wizard + settings grids): same accent rail and surface fill as
 * {@link UI_SECTION_FRAME_CLASS}, with the taller rounded-2xl silhouette.
 */
const UI_INTEGRATION_CARD_SURFACE_CLASS =
  "rounded-2xl border border-[var(--brand-accent-3)] bg-[color:color-mix(in_srgb,var(--brand-surface-panel)_92%,var(--brand-accent-3)_8%)] shadow-lg shadow-black/15 backdrop-blur-md transition hover:shadow-[0_0_36px_-14px_color-mix(in_srgb,var(--brand-accent-3)_28%,transparent)]";

/** Stacked topic panel matching Density & Lookahead framing. */
function SettingsDensityFrame(props: {
  legend: string;
  /** Optional controls on the legend row (right-aligned). */
  legendEnd?: ReactNode;
  intro?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <div className={`${UI_SECTION_FRAME_CLASS} space-y-3 p-4 ${props.className ?? ""}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <p className={`${SETTINGS_DENSITY_LEGEND_CLASS} mb-0`}>{props.legend}</p>
        {props.legendEnd ? <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-3">{props.legendEnd}</div> : null}
      </div>
      {props.intro ? <div className="text-[14px] leading-relaxed text-slate-300">{props.intro}</div> : null}
      {props.children ? <div className="space-y-5">{props.children}</div> : null}
    </div>
  );
}

/** Red circle with ! for Media/ARR connectivity failures (nav + cards). */
function IntegrationFailureBadge(props: { title?: string; size?: "sm" | "md" }) {
  const size = props.size ?? "md";
  const dim = size === "sm" ? "h-4 w-4 text-[10px]" : "h-5 w-5 text-[11px]";
  return (
    <span
      className={`inline-flex ${dim} shrink-0 items-center justify-center rounded-full bg-red-600 font-bold leading-none`}
      style={{ color: "#ffffff" }}
      title={props.title || "Connection problem"}
      aria-label={props.title || "Connection problem"}
    >
      !
    </span>
  );
}

/** Wizard stacked section bodies (bottom margin between sections). */
const WIZARD_ONBOARDING_SECTION_SURFACE_CLASS = `mb-4 ${UI_SECTION_FRAME_CLASS} px-4 py-4 sm:px-5`;

const WIZARD_STEPS = [
  { key: "media", name: "Media Servers" },
  { key: "arr", name: "ARR Services" },
  { key: "paths", name: "Paths" },
  { key: "behavior", name: "Behavior" },
  { key: "look_and_feel", name: "Look and feel" },
] as const;

/** Density fields chosen on the Profile step; omitted from More when using play-first onboarding. */
const PLAY_STEP_DENSITY_FIELD_KEYS = new Set([
  "TV_PLACEHOLDER_DENSITY",
  "TV_DENSITY_RETIRE_WHEN",
]);
/** Playback dest filters saved on the Playback step; omit Playback section from More when using play-first onboarding. */
const PLAY_STEP_PLAYBACK_MODIFIER_KEYS = new Set<string>([...PLAYBACK_DEST_FILTER_KEYS]);
/** Keys saved on the Profile (density_search) step. */
const DENSITY_SEARCH_STEP_KEYS = [
  "TV_PLACEHOLDER_DENSITY",
  "TV_PLAY_MODE",
  "EPISODES_LOOKAHEAD",
  "TV_DENSITY_RETIRE_WHEN",
] as const;

type WizardStepDef = { key: string; name: string };

/** Onboarding Look and feel step — status messaging + poster overlay previews. */
const LOOK_AND_FEEL_FIELD_KEYS = [
  "PLACEHOLDER_STATUS_UPDATES",
  "PLACEHOLDER_STATUS_PROJECTION_MODE",
  "POSTER_PRIMARY_SOURCE",
  "PREFER_ORIGINAL_POSTER_LANGUAGE",
  "PREFERRED_POSTER_LANGUAGE",
] as const;

const TMDB_POSTER_IMG_BASE = "https://image.tmdb.org/t/p/w300";

/** `poster_path` values (TMDB) — onboarding hero only; decorative collage (16 unique slots). */
const WIZARD_HEADER_POSTER_PATHS: readonly string[] = [
  "/qJ2tW6WMUDux911r6m7haRef0WH.jpg", // The Dark Knight
  "/pB8BM7pdSp6B6Ih7QZ4DrQ3PmJK.jpg", // Fight Club
  "/ggFHVNu6YYI5L9pCfOacjizRGt.jpg", // Inception
  "/49WJfeN0moxb9IPfGn8AIqMGskD.jpg", // The Shawshank Redemption
  "/u3bZgnGQ9T01sWNhyveQz0wH0Hl.jpg", // Breaking Bad (miniseries key art)
  "/9gk7adHYeDvHkCSEqAvQNLV5Uge.jpg", // Django Unchained
  "/aKuFiU82s5ISJpGZp7YkIr3kCUd.jpg", // The Lord of the Rings: The Fellowship of the Ring
  "/q6y0Go1tsGEsmtFryDOJo3dEmqu.jpg", // Pulp Fiction
  "/6oom5QYQ2yQTMJIbnvbkBL9cHo6.jpg", // Interstellar
  "/zSqJ1qFq8NXFfi7JeIYMlzyR0dx.jpg", // The Matrix
  "/vL5LR6WdxWPjLPFRLe133jXWsh5.jpg", // Goodfellas
  "/63N9uy8nd9j7Eog2axPQ8lbr3Wj.jpg", // Star Wars
  "/sF1U4EUQS8YHUYjNl3pMGNIQyr0.jpg", // Blade Runner
  "/hek3koDUyRQk7FIhPXsa6mT2Zc3.jpg", // The Godfather Part II
  "/vZloFAK7NmvMGKE7VkF5UHaz0I.jpg", // Spider-Man: Into the Spider-Verse
  "/7WsyChQLEftFiDOVTGkv3hFpyyt.jpg", // Avengers: Infinity War
];

/** Light / high-key art for the hero center 2×2 when `yellowBlue` — reads better under yellow multiply + slate lockup. */
const ONBOARDING_HERO_LIGHT_CENTER_POSTERS: readonly [string, string, string, string] = [
  "/itAKcobTYGpYT8Phwjd8c9hleTo.jpg", // Frozen (2013)
  "/uDO8zWDhfWwoFdKS4fzkUJt0Rf0.jpg", // La La Land (2016)
  "/pZn87R7gtmMCGGO8KeaAfZDhXLg.jpg", // Soul (2020)
  "/iuFNMS8U5cb6xfzi51Dbkovj7vM.jpg", // Barbie (2023)
];
/** Center cell indices for `grid-cols-4` / `grid-rows-4` (matches `min-[520px]:` breakpoint below). */
const ONBOARDING_HERO_LIGHT_CENTER_SLOTS_NARROW = [5, 6, 9, 10] as const;
/** Center cell indices for `grid-cols-8` / `grid-rows-2`. */
const ONBOARDING_HERO_LIGHT_CENTER_SLOTS_WIDE = [3, 4, 11, 12] as const;

const PATH_LIBRARY_ROOT_KEY = "LIBRARY_ROOT";
const PATH_DESTINATION_MAP_KEY = "LIBRARY_DESTINATION_MAP_JSON";
const PATH_MEDIA_PATH_MAPPINGS_KEY = "MEDIA_SERVER_PATH_MAPPINGS_JSON";
const PATH_PLEX_DEFAULT_SECTION_KEYS = ["PLEX_MOVIE_SECTION_ID", "PLEX_TV_SECTION_ID"] as const;
const PATH_JELLYFIN_DEFAULT_LIBRARY_KEYS = ["JELLYFIN_MOVIE_LIBRARY_ID", "JELLYFIN_TV_LIBRARY_ID"] as const;
const PATH_EMBY_DEFAULT_LIBRARY_KEYS = ["EMBY_MOVIE_LIBRARY_ID", "EMBY_TV_LIBRARY_ID"] as const;
const PATH_DEFAULT_PLACEHOLDER_LIBRARY_KEYS = [
  ...PATH_PLEX_DEFAULT_SECTION_KEYS,
  ...PATH_JELLYFIN_DEFAULT_LIBRARY_KEYS,
  ...PATH_EMBY_DEFAULT_LIBRARY_KEYS,
] as const;
const PATH_PROFILE_KEYS = [] as const;
const PATH_PER_LIBRARY_OVERRIDE_KEYS = [] as const;

const HIDDEN_PLAYBACK_INTERNAL_KEYS = new Set<string>([]);

/** Shown in API/config but omitted from dashboard UI (onboarding + settings). */
const SETTINGS_UI_HIDDEN_FIELD_KEYS = new Set<string>([
  "WORKER_COUNT",
  "RADARR_SHARED_PLACEHOLDER_CLEANUP",
  "SONARR_SHARED_PLACEHOLDER_CLEANUP",
  "PLEX_PLAYBACK_NOTIFIER",
  "JELLYFIN_PLAYBACK_NOTIFIER",
  "EMBY_PLAYBACK_NOTIFIER",
  "ENABLE_PREFERRED_POSTER_LANGUAGE",
  // Generated / filled by Sign in with Plex; not edited by hand.
  "PLEX_OAUTH_CLIENT_ID",
  "PLEX_AUTH_METHOD",
  "PLEX_ACCOUNT_USERNAME",
  "PLEX_SERVER_NAME",
  "PLEX_SERVER_MACHINE_ID",
  // Legacy multi-instance modes; Play Actions lists own runtime behavior.
  "MOVIE_PLACEHOLDER_SEARCH_MODE",
  "TV_PLACEHOLDER_SEARCH_MODE",
  "MOVIE_PLACEHOLDER_PREFER_PATH_MATCH",
  "TV_PLACEHOLDER_PREFER_PATH_MATCH",
  "MOVIE_PLAYBACK_INSTANCE_MODE",
  "TV_PLAYBACK_INSTANCE_MODE",
  "MOVIE_PLAYBACK_PREFER_PATH_MATCH",
  "TV_PLAYBACK_PREFER_PATH_MATCH",
  "TV_CROSS_INSTANCE_LOOKAHEAD",
  // Derived from Play Actions "Fallback" selections; not shown as its own toggle.
  "ENABLE_PLAYBACK_FALLBACK_SEARCH",
  // Superseded by ALWAYS + FALLBACK lists.
  "MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES",
  "TV_PLAY_PLACEHOLDER_ALSO_INSTANCES",
  // Layout designer owns badge / banners; positions were inlined beside those toggles.
  "PLACEHOLDER_POSTER_BADGE",
  "PLACEHOLDER_POSTER_BADGE_POSITION",
  "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER",
  "PLACEHOLDER_POSTER_COMING_SOON_BANNER",
  "PLACEHOLDER_POSTER_BANNER_POSITION",
  // Legacy single watchlist Arr defaults (migrated into *_TARGETS_JSON).
  "WATCHLIST_RADARR_INSTANCE_KEY",
  "WATCHLIST_RADARR_QUALITY_PROFILE_ID",
  "WATCHLIST_RADARR_ROOT_FOLDER",
  "WATCHLIST_SONARR_INSTANCE_KEY",
  "WATCHLIST_SONARR_QUALITY_PROFILE_ID",
  "WATCHLIST_SONARR_ROOT_FOLDER",
  // Watchlist RSS / poll meta (filled by sync; not edited by hand).
  "WATCHLIST_RSS_SELF_URL",
  "WATCHLIST_RSS_FRIENDS_URL",
  "WATCHLIST_RSS_SELF_ETAG",
  "WATCHLIST_RSS_FRIENDS_ETAG",
  "WATCHLIST_RSS_SELF_HASH",
  "WATCHLIST_RSS_FRIENDS_HASH",
  "WATCHLIST_RSS_SELF_GUIDS",
  "WATCHLIST_RSS_FRIENDS_GUIDS",
  "WATCHLIST_LAST_FULL_FETCH_AT",
  "WATCHLIST_LAST_POLL_AT",
  "WATCHLIST_LAST_ERROR",
  // Retired: replaced by 10s RSS loop + reconcile hours.
  "WATCHLIST_SYNC_SCHEDULE",
]);

const POSTER_BADGE_POSITION_OPTIONS = [
  { value: "bottom_right", label: "Bottom right" },
  { value: "bottom_left", label: "Bottom left" },
  { value: "top_right", label: "Top right" },
  { value: "top_left", label: "Top left" },
] as const;

const POSTER_BANNER_POSITION_OPTIONS = [
  { value: "top", label: "Top" },
  { value: "bottom", label: "Bottom" },
] as const;

const ARR_CONFIGURATION_KEYS = new Set<string>([
  "ARR_INSTANCES_JSON",
]);

/** Play Actions matrix keys (path match is always on). */
const ARR_PLAY_ACTIONS_KEYS = new Set<string>([
  "MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES",
  "MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES",
  "MOVIE_PLAY_REAL_ALSO_INSTANCES",
  "TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES",
  "TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES",
  "TV_PLAY_REAL_ALSO_INSTANCES",
  "PLAYBACK_FALLBACK_TIMEOUT_MINUTES",
]);

const ARR_SHARED_PLACEHOLDER_CLEANUP_KEYS = new Set<string>([
  "RADARR_SHARED_PLACEHOLDER_CLEANUP",
  "SONARR_SHARED_PLACEHOLDER_CLEANUP",
]);

const ARR_BEHAVIOR_KEYS = new Set<string>([
  ...ARR_PLAY_ACTIONS_KEYS,
  ...ARR_SHARED_PLACEHOLDER_CLEANUP_KEYS,
]);

function partitionLibraryPathFields(fields: SettingsField[]) {
  const profileSet = new Set<string>(PATH_PROFILE_KEYS as unknown as string[]);
  const overrideSet = new Set<string>(PATH_PER_LIBRARY_OVERRIDE_KEYS as unknown as string[]);
  const plexDefaultSet = new Set<string>(PATH_PLEX_DEFAULT_SECTION_KEYS as unknown as string[]);
  const jfDefaultSet = new Set<string>(PATH_JELLYFIN_DEFAULT_LIBRARY_KEYS as unknown as string[]);
  const embyDefaultSet = new Set<string>(PATH_EMBY_DEFAULT_LIBRARY_KEYS as unknown as string[]);
  const byKey = new Map(fields.map((f) => [f.key, f]));
  const root = byKey.get(PATH_LIBRARY_ROOT_KEY);
  const destinationMap = byKey.get(PATH_DESTINATION_MAP_KEY);
  const pathMappings = byKey.get(PATH_MEDIA_PATH_MAPPINGS_KEY);
  const plexDefaults = PATH_PLEX_DEFAULT_SECTION_KEYS.map((k) => byKey.get(k)).filter(Boolean) as SettingsField[];
  const jellyfinDefaults = PATH_JELLYFIN_DEFAULT_LIBRARY_KEYS.map((k) => byKey.get(k)).filter(Boolean) as SettingsField[];
  const embyDefaults = PATH_EMBY_DEFAULT_LIBRARY_KEYS.map((k) => byKey.get(k)).filter(Boolean) as SettingsField[];
  const profiles = PATH_PROFILE_KEYS.map((k) => byKey.get(k)).filter(Boolean) as SettingsField[];
  const overrides = PATH_PER_LIBRARY_OVERRIDE_KEYS.map((k) => byKey.get(k)).filter(Boolean) as SettingsField[];
  const rest = fields.filter(
    (f) =>
      f.key !== PATH_LIBRARY_ROOT_KEY &&
      f.key !== PATH_DESTINATION_MAP_KEY &&
      f.key !== PATH_MEDIA_PATH_MAPPINGS_KEY &&
      !plexDefaultSet.has(f.key) &&
      !jfDefaultSet.has(f.key) &&
      !embyDefaultSet.has(f.key) &&
      !profileSet.has(f.key) &&
      !overrideSet.has(f.key)
  );
  return { root, plexDefaults, jellyfinDefaults, embyDefaults, destinationMap, pathMappings, profiles, overrides, rest };
}

const URL_TEST_TARGET: Record<string, { service: "plex" | "jellyfin" | "emby" | "radarr" | "sonarr"; credentialKey: string }> = {
  PLEX_URL: { service: "plex", credentialKey: "PLEX_TOKEN" },
  JELLYFIN_URL: { service: "jellyfin", credentialKey: "JELLYFIN_TOKEN" },
  EMBY_URL: { service: "emby", credentialKey: "EMBY_TOKEN" },
};

/** Activity stat cards still route with movie/series distinction; list pages use {@link LibraryShelfFilter}. */
type LibraryFilter = "all" | "movie" | "series" | "placeholders" | "future" | "missing";

type FieldValueMap = Record<string, unknown>;

/**
 * Dummy onboarding tour — `/setup/preview` (and `/setup?preview=1` if a proxy strips nested SPA paths).
 */
function isOnboardingPreviewRoute(pathname: string, search: string): boolean {
  const parts = pathname.split("/").filter(Boolean);
  if (parts.length >= 2 && parts[0] === "setup" && parts[1] === "preview") {
    return true;
  }
  try {
    const q = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
    return q.get("preview") === "1" && parts.length === 1 && parts[0] === "setup";
  } catch {
    return false;
  }
}

declare global {
  interface Window {
    /** Set by FastAPI when serving `/setup/preview` HTML (survives stale bundles reading path wrong once). */
    __PLACEHOLDARR_SETUP_PREVIEW__?: boolean;
  }
}

/** Prefer URL path; when the server injected {@link Window.__PLACEHOLDARR_SETUP_PREVIEW__}, trust `window.location` for that full navigation. */
function isActiveSetupPreviewRoute(pathname: string, search: string): boolean {
  if (typeof window !== "undefined" && window.__PLACEHOLDARR_SETUP_PREVIEW__) {
    return isOnboardingPreviewRoute(window.location.pathname, window.location.search);
  }
  return isOnboardingPreviewRoute(pathname, search);
}

function fieldValuesFromSettingsPayload(payload: SettingsPayload): FieldValueMap {
  const next: FieldValueMap = {};
  payload.sections.forEach((section) => {
    section.fields.forEach((field) => {
      next[field.key] = field.value;
    });
  });
  next.WEBHOOK_API_KEY = payload.webhook_api_key ?? "";
  return next;
}


type CalendarFilters = {
  mediaTypes: Record<string, boolean>;
  releaseTypes: Record<string, boolean>;
};

type BrandAccent = {
  label: string;
  hex: string;
  text: string;
  icon: string;
  hoverHex: string;
};

/** Product name is Placeholdarr; `Brand` is the single official dashboard token set. */
const BRAND: Brand = "placeholdarr";

const BRAND_META: { label: string; tagline: string } = {
  label: "Placeholdarr",
  tagline: "High fidelity simulation: your library as a living spec sheet.",
};

/** Branded first paint for /setup while settings load (Seerr-style splash: motion masks wait). */
function SetupBootShell(props: {
  setupShellClass: string;
  surfaceStyle: CSSProperties;
  brand: Brand;
  accentHex: string;
  appLabel: string;
  errorMessage?: string | null;
  statusMessage?: string;
}) {
  const err = props.errorMessage?.trim();
  return (
    <div className={`${props.setupShellClass} setup-boot-shell`} style={props.surfaceStyle}>
      <div className="setup-boot-shell__content flex w-full max-w-[min(92vw,22rem)] flex-col items-center gap-7">
        <div className="flex flex-col items-center gap-3 opacity-90">
          <BrandLogo brand={props.brand} accentHex={props.accentHex} className="h-14 w-auto max-w-[11rem] object-contain" />
          <div className="text-center text-[13px] font-headline font-bold uppercase tracking-[0.22em] text-slate-500">
            {props.appLabel}
          </div>
        </div>
        <div className="w-full space-y-2.5" aria-hidden={Boolean(err)}>
          <div className="setup-boot-shell__bar setup-boot-shell__bar--lg" />
          <div className="setup-boot-shell__bar setup-boot-shell__bar--md" />
          <div className="setup-boot-shell__bar setup-boot-shell__bar--sm" />
        </div>
        {err ? (
          <p className="max-w-full text-center text-[14px] leading-relaxed text-red-400/95" role="alert">
            {err}
          </p>
        ) : (
          <div className="flex items-center gap-2 text-[13px] font-headline uppercase tracking-widest text-slate-500">
            <span className="material-symbols-outlined animate-spin text-slate-500" style={{ fontSize: 16 }}>
              progress_activity
            </span>
            <span className="animate-pulse">{props.statusMessage ?? "Preparing setup…"}</span>
          </div>
        )}
      </div>
    </div>
  );
}

const BRAND_ACCENTS: Record<`${Brand}-${ThemeMode}`, BrandAccent> = {
  "placeholdarr-light": {
    label: "Placeholdarr",
    /** Primary stat / hero yellow (matches dark top bar band), not ochre. */
    hex: "#FBBF24",
    text: "#0f172a",
    /** Cyan rail / secondary chrome on light panels */
    icon: "#0284C7",
    hoverHex: "#D97706",
  },
  "placeholdarr-dark": {
    label: "Placeholdarr",
    hex: "#FBBF24",
    text: "#E2E8F0",
    icon: "#CBD5E1",
    hoverHex: "#d97706",
  },
};

function getStudioDarkBackdrop(_brand: Brand, _accent: BrandAccent, semantic: BrandSemanticTokens): string {
  return `radial-gradient(1000px 540px at 6% -14%, ${alphaColor(semantic.accent, 0.28)}, transparent 58%), radial-gradient(860px 480px at 96% 108%, ${alphaColor(semantic.accentIce, 0.22)}, transparent 54%), radial-gradient(720px 420px at 44% 96%, ${alphaColor(semantic.accent3, 0.14)}, transparent 56%), linear-gradient(172deg, ${semantic.chromeSidebar} 0%, ${semantic.surfaceMuted} 46%, ${semantic.surfacePanel} 100%)`;
}

function alphaColor(hex: string, alpha: number) {
  const normalized = hex.replace("#", "");
  const expanded = normalized.length === 3
    ? normalized.split("").map((char) => `${char}${char}`).join("")
    : normalized;
  const value = Number.parseInt(expanded, 16);
  const red = (value >> 16) & 255;
  const green = (value >> 8) & 255;
  const blue = value & 255;
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}

function getBrandAccent(brand: Brand, theme: ThemeMode) {
  const key = `${brand}-${theme}` as const;
  return BRAND_ACCENTS[key];
}

function BrandLogo(props: { brand: Brand; accentHex: string; className?: string; variant?: "blue" | "yellow" }) {
  void props.accentHex;
  const src = props.variant === "yellow" ? placeholdarrLogoYellow : placeholdarrLogoBlue;
  return (
    <img
      src={src}
      alt=""
      className={`block object-contain object-left select-none ${props.className ?? ""}`}
      draggable={false}
      aria-hidden
    />
  );
}

function getBrandFocusClass(brand: Brand, theme: ThemeMode) {
  const accent = getBrandAccent(brand, theme);
  const hex = accent.hex.replace("#", "");
  return `focus:border-[#${hex}]/70`;
}

function getBrandSelectionClass(brand: Brand, theme: ThemeMode) {
  const accent = getBrandAccent(brand, theme);
  const hex = accent.hex.replace("#", "");
  return `bg-[#${hex}]/20`;
}

export function App() {
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const contentScrollRef = useRef<HTMLElement | null>(null);
  const { mode: viewportMode, isMobile, isDesktop } = useViewportMode();
  const viewportClass = viewportMode === "mobile" ? "viewport-mobile" : "viewport-desktop";

  const brand = BRAND;
  const [themeMode, setThemeMode] = useState<ThemeMode>(() => readStoredThemeMode());
  const [sidebarPinned, setSidebarPinned] = useState<boolean>(() => readStoredSidebarPinned());
  const [sidebarHover, setSidebarHover] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const sidebarHoverLeaveTimer = useRef<number | null>(null);
  const sidebarExpanded = sidebarPinned || sidebarHover || mobileNavOpen;

  const [logLevel, setLogLevel] = useState<"all" | "debug" | "info" | "warn" | "error" | "critical">("all");
  const [logFilter, setLogFilter] = useState("");
  const [taskRunModal, setTaskRunModal] = useState<null | "full" | "lite" | "calendar">(null);
  const [whatsNewNotices, setWhatsNewNotices] = useState<WhatsNewNotice[]>([]);
  const [whatsNewBusy, setWhatsNewBusy] = useState(false);
  const [appVersionLabel, setAppVersionLabel] = useState("");
  const whatsNewDismissedRef = useRef(false);
  const whatsNewCatalogOpenRef = useRef(false);
  const [taskRunPending, setTaskRunPending] = useState(false);
  const [taskRunError, setTaskRunError] = useState<string | null>(null);

  const [libraryShelfFilters, setLibraryShelfFilters] = useState<{ movies: LibraryShelfFilter; tv: LibraryShelfFilter }>(() => {
    const migrated = readLegacyLibraryFilterMigration();
    if (migrated) return migrated;
    return {
      movies: readStoredShelfFilter(LIBRARY_MOVIES_FILTER_KEY),
      tv: readStoredShelfFilter(LIBRARY_TV_FILTER_KEY),
    };
  });
  const [libraryShelfSort, setLibraryShelfSort] = useState<{ movies: LibrarySortKey; tv: LibrarySortKey }>(() => ({
    movies: readStoredLibrarySort(LIBRARY_MOVIES_SORT_KEY, "movies"),
    tv: readStoredLibrarySort(LIBRARY_TV_SORT_KEY, "tv"),
  }));
  const [calendarMonth, setCalendarMonth] = useState(getCurrentMonthToken());
  const [calendarFilters, setCalendarFilters] = useState<CalendarFilters>({
    mediaTypes: { movie: true, episode: true },
    releaseTypes: { inCinemas: true, digitalRelease: true, physicalRelease: true },
  });
  const [calendarSelectedId, setCalendarSelectedId] = useState<string | null>(null);
  const [calendarSpotlightOpen, setCalendarSpotlightOpen] = useState(false);
  const [calendarSpotlight, setCalendarSpotlight] = useState<MovieDetailResponse | SeriesDetailResponse | null>(null);
  const [calendarSpotlightLoading, setCalendarSpotlightLoading] = useState(false);
  const [calendarSpotlightCache, setCalendarSpotlightCache] = useState<Record<string, MovieDetailResponse | SeriesDetailResponse>>({});

  const [titleSearch, setTitleSearch] = useState("");
  const [titleSearchOpen, setTitleSearchOpen] = useState(false);
  const [titleSearchIndex, setTitleSearchIndex] = useState(0);

  const [settingsPayload, setSettingsPayload] = useState<SettingsPayload | null>(null);
  const settingsPayloadRef = useRef<SettingsPayload | null>(null);
  useEffect(() => {
    settingsPayloadRef.current = settingsPayload;
  }, [settingsPayload]);
  const [fieldValues, setFieldValues] = useState<FieldValueMap>({});
  const [baselineValues, setBaselineValues] = useState<FieldValueMap>({});
  const [settingsFeedback, setSettingsFeedback] = useState("");
  const [settingsFeedbackKind, setSettingsFeedbackKind] = useState<"" | "success" | "error">("");
  const [restartAvailable, setRestartAvailable] = useState(false);
  const [restartPhase, setRestartPhase] = useState<"" | "restarting" | "reconnecting" | "failed">("");
  const [integrationsStatus, setIntegrationsStatus] = useState<IntegrationsStatusResponse | null>(null);
  /** Status message templates (Settings → Status Updates) — separate API from fieldValues. */
  const [statusMessagesMeta, setStatusMessagesMeta] = useState({ dirty: false, hasValidationErrors: false });
  const statusMessagesSaveRef = useRef<((preselectedScope?: NfoBackfillApplyScope) => Promise<void>) | null>(null);
  const [nfoBackfillScopeModal, setNfoBackfillScopeModal] = useState<null | {
    placeholderCount: number;
    pending: boolean;
    title: string;
    description: string;
    /** When set, Apply now copy says "TV placeholders" instead of all placeholders. */
    countMedia?: "tv";
    resolve: (scope: NfoBackfillApplyScope) => void;
    reject: (reason: unknown) => void;
  }>(null);

  const [setupStatus, setSetupStatus] = useState<SettingsStatus | null>(null);
  const setupCompleteRef = useRef<boolean | undefined>(undefined);
  useEffect(() => {
    setupCompleteRef.current = setupStatus?.setup_complete;
  }, [setupStatus]);

  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [authBootError, setAuthBootError] = useState<string | null>(null);
  const authReady = Boolean(authStatus?.authenticated);

  const [onboardingVisible, setOnboardingVisible] = useState(false);
  const [onboardingStepIndex, setOnboardingStepIndex] = useState(0);

  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [dashboardRefreshing, setDashboardRefreshing] = useState(false);
  const [lastDashboardSuccessAt, setLastDashboardSuccessAt] = useState<number | null>(null);
  /** Re-render header “Live · … ago” without waiting for the next poll. */
  const [dashboardAgeTick, setDashboardAgeTick] = useState(0);

  const titleSearchRef = useRef(titleSearch);
  useEffect(() => {
    titleSearchRef.current = titleSearch;
  }, [titleSearch]);

  const currentTab = getTabFromPath(location.pathname);
  const collectionsSubPage = getCollectionsSubPage(location.pathname);
  const libraryListShelf = getLibraryListShelf(location.pathname);
  const libraryShelfKey = getLibraryShelfKey(location.pathname);
  const currentTabRef = useRef(currentTab);
  currentTabRef.current = currentTab;

  const markTabDataFresh = useCallback(() => {
    setErrorMessage(null);
    setLoading(false);
    setLastDashboardSuccessAt(Date.now());
  }, []);

  const markTabDataError = useCallback((message: string) => {
    setErrorMessage(message);
    setLoading(false);
  }, []);

  const clearReconnectError = useCallback(() => {
    setErrorMessage((prev) =>
      prev && /Cannot reach the Placeholdarr API/i.test(prev) ? null : prev,
    );
  }, []);

  const markApiUnhealthy = useCallback((message: string) => {
    setErrorMessage(message);
    setLoading(false);
  }, []);

  const refreshLibraryShelvesRef = useRef<(options?: { force?: boolean }) => Promise<void>>(async () => {});
  const invalidateLibraryShelvesRef = useRef<() => void>(() => {});
  const refreshTasksRef = useRef<() => Promise<void>>(async () => {});
  const refreshWorkingLiveRef = useRef<() => Promise<void>>(async () => {});

  const { eventsConnected } = useDashboardEvents({
    enabled: authReady,
    onConnected: clearReconnectError,
    onDisconnected: () => {
      /* health fallback hook takes over */
    },
    onStartupSyncComplete: (value) => {
      setSetupStatus((prev) => (prev ? { ...prev, startup_sync_complete: value } : prev));
    },
    onLibraryVersion: () => {
      invalidateLibraryShelvesRef.current();
      if (currentTabRef.current === "library") {
        void refreshLibraryShelvesRef.current({ force: true });
      }
    },
    onTaskRunsVersion: () => {
      // Lifecycle only (SSE excludes live seq). Prefer status patch over a heavy history reload.
      void refreshWorkingLiveRef.current();
    },
  });

  useApiHealthCheck({
    enabled: authReady && !eventsConnected,
    onHealthy: clearReconnectError,
    onUnhealthy: markApiUnhealthy,
  });

  const {
    libraryCache,
    libraryLoading,
    invalidateLibraryShelves,
    refreshLibraryShelves,
  } = useLibraryShelves({
    listShelf: libraryShelfKey,
    enabled: authReady && currentTab === "library" && libraryShelfKey !== null,
    liveVersionSync: eventsConnected,
    onSuccess: () => setLastDashboardSuccessAt(Date.now()),
    onError: (message) => setErrorMessage(message),
  });

  useEffect(() => {
    refreshLibraryShelvesRef.current = refreshLibraryShelves;
  }, [refreshLibraryShelves]);

  useEffect(() => {
    invalidateLibraryShelvesRef.current = invalidateLibraryShelves;
  }, [invalidateLibraryShelves]);

  const invalidateLibraryAfterCatalogChange = useCallback(() => {
    invalidateLibraryShelves();
    void refreshLibraryShelves({ force: true });
  }, [invalidateLibraryShelves, refreshLibraryShelves]);

  /** Lazily warm the shelf cache when something other than the Library tab needs it (title search, pins picker). */
  const libraryCacheEmptyRef = useRef(true);
  libraryCacheEmptyRef.current = !(libraryCache.movies?.items.length || libraryCache.tv?.items.length);
  const ensureLibraryLoaded = useCallback(() => {
    if (libraryCacheEmptyRef.current) {
      void refreshLibraryShelvesRef.current();
    }
  }, []);

  const activitySubPage = getActivitySubPage(location.pathname);

  const {
    scheduledTasks,
    taskHistory,
    refreshTasks,
    refreshWorkingLive,
  } = useActivityTasks({
    // Always on when authed so sidebar live pills update outside /activity/tasks.
    enabled: authReady,
    chromeOnRefresh: currentTab === "activity" && activitySubPage === "tasks",
    onSuccess: markTabDataFresh,
    onError: markTabDataError,
    onRefreshing: setDashboardRefreshing,
  });

  const scheduledTaskSidebarPill = useScheduledTaskSidebarPill(taskHistory);

  useEffect(() => {
    refreshTasksRef.current = async () => {
      await refreshTasks();
    };
  }, [refreshTasks]);

  useEffect(() => {
    refreshWorkingLiveRef.current = async () => {
      await refreshWorkingLive();
    };
  }, [refreshWorkingLive]);

  const { placeholderActivity, hasMore, loadingOlder, loadOlder } = useActivityFeed({
    subPage: activitySubPage === "operations" ? "placeholders" : activitySubPage,
    enabled:
      authReady &&
      currentTab === "activity" &&
      activitySubPage !== "tasks" &&
      activitySubPage !== "watchlist",
    onSuccess: markTabDataFresh,
    onError: markTabDataError,
  });

  const { snapshot: activeSearches } = useActiveSearches({
    enabled: authReady && currentTab === "activity" && activitySubPage === "tasks",
  });

  const { calendar } = useCalendarData({
    enabled: authReady && currentTab === "calendar",
    month: calendarMonth,
    onMonthResolved: setCalendarMonth,
    onSuccess: markTabDataFresh,
    onError: markTabDataError,
  });

  const { logs, logFile, logCaptureLevel } = useLogsStream({
    enabled: authReady && currentTab === "logs",
    level: logLevel,
    tailLines: LOG_TAIL_LINES,
    onSuccess: markTabDataFresh,
    onError: markTabDataError,
  });

  useSetupStatusPoll({
    enabled: authReady && (currentTab !== "setup" || setupStatus?.setup_complete === true),
    onStatus: (status) => {
      setSetupStatus(status);
      setOnboardingVisible(!status.setup_complete);
      if (status.setup_complete) {
        setLoading(false);
      }
    },
  });

  useStartupReadyPoll({
    enabled:
      authReady &&
      setupStatus?.setup_complete === true &&
      setupStatus.startup_sync_complete === false &&
      !eventsConnected,
    onStartupSyncComplete: (value) => {
      setSetupStatus((prev) => (prev ? { ...prev, startup_sync_complete: value } : prev));
    },
  });

  const onboardingPreviewRoute = isActiveSetupPreviewRoute(location.pathname, location.search);
  /** Preview is the non-saving mirror of live unfinished `/setup`. */
  const onboardingTourRoute = onboardingPreviewRoute;
  const usePlayFirstOnboarding =
    onboardingPreviewRoute || setupStatus?.setup_complete === false;
  const onboardingTourRouteRef = useRef(false);
  onboardingTourRouteRef.current = onboardingTourRoute;
  const wizardSteps: readonly WizardStepDef[] = useMemo(() => {
    if (!usePlayFirstOnboarding) return WIZARD_STEPS;
    // Playback step is always shown (dest filters). Multi-instance Arr actions nest under it when needed.
    return ONBOARDING_WIZARD_STEPS;
  }, [usePlayFirstOnboarding]);
  const onboardingStepKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    if (!isOnboardingPreviewRoute(window.location.pathname, window.location.search)) {
      delete window.__PLACEHOLDARR_SETUP_PREVIEW__;
    }
  }, [location.pathname, location.search]);
  const settingsSectionNames = useMemo(() => {
    if (!settingsPayload) return [];
    const apiSections = settingsPayload.sections ?? [];
    return SETTINGS_SECTION_ORDER.filter(
      (name) => VIRTUAL_SETTINGS_SECTIONS.has(name) || apiSections.some((s) => s.name === name),
    );
  }, [settingsPayload]);
  const firstSettingsSection = settingsSectionNames[0] ?? SETTINGS_SECTION_ORDER[0];
  const firstSettingsPath = `/settings/${SETTINGS_SECTION_SLUGS[firstSettingsSection] ?? "media-integrations"}`;
  /** Single source of truth for which Settings pane is shown (must track the URL, not a separate useState). */
  const activeSettingsSection = useMemo(() => {
    if (currentTab !== "settings") return firstSettingsSection;
    const slug = location.pathname.split("/")[2] || "";
    return resolveSettingsSectionFromSlug(slug) ?? firstSettingsSection;
  }, [currentTab, firstSettingsSection, location.pathname]);
  const homeRedirectPath =
    setupStatus == null ? null : setupStatus.setup_complete ? HOME_PATH : "/setup";
  const showReconnectPanel = !!errorMessage && /Cannot reach the Placeholdarr API/i.test(errorMessage);

  const refreshIntegrationsStatus = useCallback(async () => {
    try {
      const status = await getIntegrationsStatus();
      setIntegrationsStatus(status);
    } catch {
      /* Keep last known status; transient API errors should not clear badges. */
    }
  }, []);

  useEffect(() => {
    if (!authReady || setupStatus?.setup_complete !== true) return;
    let cancelled = false;
    const tick = () => {
      if (cancelled) return;
      void refreshIntegrationsStatus();
    };
    tick();
    const id = window.setInterval(tick, 15000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [authReady, setupStatus?.setup_complete, refreshIntegrationsStatus]);

  useEffect(() => {
    if (!authReady || whatsNewDismissedRef.current) return;
    if (showReconnectPanel) return;
    if (whatsNewCatalogOpenRef.current) return;
    let cancelled = false;
    void getWhatsNew()
      .then((payload) => {
        if (!cancelled && !whatsNewDismissedRef.current && !whatsNewCatalogOpenRef.current) {
          if (payload.app_version) setAppVersionLabel(payload.app_version);
          setWhatsNewNotices(payload.notices || []);
        }
      })
      .catch(() => {
        /* Retry when the API is reachable again (eventsConnected / reconnect). */
      });
    return () => {
      cancelled = true;
    };
  }, [authReady, setupStatus?.setup_complete, eventsConnected, showReconnectPanel]);

  const brandAccent = getBrandAccent(brand, themeMode);
  const brandSemantic = getBrandSemanticTokens(brand, themeMode, brandAccent);
  const brandMeta = BRAND_META;
  /** Flat shell for setup-route “Loading…” only — avoids multi-layer backdrop paint before the wizard mounts. */
  const setupLoadingShellStyle = useMemo(
    () =>
      ({
        ...(semanticTokensToCssVars(brandSemantic) as CSSProperties),
        backgroundColor: brandSemantic.chromePage,
      }) as CSSProperties,
    [brandSemantic],
  );
  const hasUnsavedChanges = useMemo(
    () => settingsValuesDirty(fieldValues, baselineValues, settingsPayload),
    [fieldValues, baselineValues, settingsPayload],
  );
  const combinedSettingsDirty = hasUnsavedChanges || statusMessagesMeta.dirty;
  const [collectionsDraftDirty, setCollectionsDraftDirty] = useState(false);
  const [collectionsExitToken, setCollectionsExitToken] = useState(0);
  const [leaveConfirm, setLeaveConfirm] = useState<null | {
    path: string;
    kind: "settings" | "recipe";
  }>(null);
  const hasUnsavedChangesRef = useRef(false);
  useEffect(() => {
    if (!combinedSettingsDirty) return;
    if (settingsFeedbackKind !== "success") return;
    setSettingsFeedback("");
    setSettingsFeedbackKind("");
  }, [combinedSettingsDirty, settingsFeedbackKind]);

  useEffect(() => {
    if (currentTab === "settings") return;
    setSettingsFeedback("");
    setSettingsFeedbackKind("");
  }, [currentTab]);
  const registerStatusMessagesSaveFlow = useCallback(
    (fn: ((preselectedScope?: NfoBackfillApplyScope) => Promise<void>) | null) => {
      statusMessagesSaveRef.current = fn;
    },
    [],
  );

  const requestNfoBackfillApplyScopeChoice = useCallback(
    (copy: { title: string; description: string; countMedia?: "tv" }) =>
      new Promise<NfoBackfillApplyScope | null>((resolve, reject) => {
        void (async () => {
          let data: { placeholder_count?: number; pending_full_sync_backfill?: boolean };
          const estimatePath =
            copy.countMedia === "tv"
              ? "/api/messages/templates/apply_estimate?media=tv"
              : "/api/messages/templates/apply_estimate";
          try {
            data = await fetchJson(estimatePath, { credentials: "same-origin" });
          } catch {
            data = { placeholder_count: 0, pending_full_sync_backfill: false };
          }
          setNfoBackfillScopeModal({
            placeholderCount: Number(data?.placeholder_count ?? 0),
            pending: !!data?.pending_full_sync_backfill,
            title: copy.title,
            description: copy.description,
            countMedia: copy.countMedia,
            resolve: (scope) => {
              setNfoBackfillScopeModal(null);
              resolve(scope);
            },
            reject: (reason) => {
              setNfoBackfillScopeModal(null);
              reject(reason);
            },
          });
        })();
      }),
    [],
  );
  const handleStatusMessagesMetaChange = useCallback((meta: { dirty: boolean; hasValidationErrors: boolean }) => {
    setStatusMessagesMeta(meta);
  }, []);
  const selectedCalendarItem = useMemo(
    () => findCalendarItem(calendar, calendarSelectedId),
    [calendar, calendarSelectedId],
  );
  const selectedCalendarDetailKey = useMemo(() => {
    if (!selectedCalendarItem) return null;
    if (selectedCalendarItem.media_type === "movie") {
      return `movie:${selectedCalendarItem.item_id}`;
    }
    if (selectedCalendarItem.series_id) {
      return `series:${selectedCalendarItem.series_id}`;
    }
    return `episode:${selectedCalendarItem.item_id}`;
  }, [selectedCalendarItem]);
  const allLibraryItems = useMemo(
    () => [...(libraryCache.movies?.items ?? []), ...(libraryCache.tv?.items ?? [])],
    [libraryCache],
  );
  const titleSearchResults = useMemo(() => {
    const query = titleSearch.trim().toLowerCase();
    if (!query) return [];

    return [...allLibraryItems]
      .filter((item) => item.title.toLowerCase().includes(query))
      .sort((left, right) => {
        const leftTitle = titleSortKey(left.title);
        const rightTitle = titleSortKey(right.title);
        const leftStarts = leftTitle.startsWith(query) ? 0 : 1;
        const rightStarts = rightTitle.startsWith(query) ? 0 : 1;
        if (leftStarts !== rightStarts) return leftStarts - rightStarts;
        return leftTitle.localeCompare(rightTitle);
      })
      .slice(0, 8);
  }, [allLibraryItems, titleSearch]);

  useEffect(() => {
    hasUnsavedChangesRef.current = combinedSettingsDirty;
  }, [combinedSettingsDirty]);

  useEffect(() => {
    try {
      sessionStorage.setItem(LIBRARY_MOVIES_FILTER_KEY, libraryShelfFilters.movies);
      sessionStorage.setItem(LIBRARY_TV_FILTER_KEY, libraryShelfFilters.tv);
    } catch {
      /* ignore */
    }
  }, [libraryShelfFilters]);

  useEffect(() => {
    try {
      sessionStorage.setItem(LIBRARY_MOVIES_SORT_KEY, libraryShelfSort.movies);
      sessionStorage.setItem(LIBRARY_TV_SORT_KEY, libraryShelfSort.tv);
    } catch {
      /* ignore */
    }
  }, [libraryShelfSort]);

  useEffect(() => {
    if (lastDashboardSuccessAt == null && !integrationsStatus?.last_playback_at) return;
    const id = window.setInterval(() => setDashboardAgeTick((n) => n + 1), 5000);
    return () => window.clearInterval(id);
  }, [lastDashboardSuccessAt, integrationsStatus?.last_playback_at]);

  useEffect(() => {
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!combinedSettingsDirty && !collectionsDraftDirty) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [combinedSettingsDirty, collectionsDraftDirty]);

  /** Setup wizard — load on tab enter and tab focus only (no periodic 5s poll). */
  useEffect(() => {
    if (!authReady) return;
    if (currentTab !== "setup") return;

    let stopped = false;

    async function runSetupRefresh() {
      const setupPreviewPath = isActiveSetupPreviewRoute(location.pathname, location.search);
      try {
        if (setupPreviewPath) {
          if (settingsPayloadRef.current) {
            const status = await getSettingsStatus();
            if (!stopped) {
              setSetupStatus(status);
            }
          }
        } else if (setupCompleteRef.current === true) {
          const status = await getSettingsStatus();
          if (!stopped) {
            setSetupStatus(status);
            setOnboardingVisible(false);
          }
        } else if (!settingsPayloadRef.current) {
          await loadSettings(stopped);
        } else {
          const status = await getSettingsStatus();
          if (!stopped) {
            setSetupStatus(status);
            setOnboardingVisible(!status.setup_complete);
          }
        }
        if (!stopped) {
          setErrorMessage(null);
        }
      } catch (err) {
        if (!stopped) {
          setErrorMessage(err instanceof Error ? err.message : "Unable to load setup. Check the API and try again.");
        }
      }
      if (!stopped && !setupPreviewPath) {
        setLoading(false);
      }
    }

    void runSetupRefresh();

    const onVisibility = () => {
      if (stopped) return;
      if (typeof document !== "undefined" && document.visibilityState === "visible") {
        void runSetupRefresh();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [authReady, currentTab, location.pathname, location.search]);

  /** Settings: reload on tab focus when there are no unsaved edits (no periodic 5s poll). */
  useEffect(() => {
    if (!authReady) return;
    if (currentTab !== "settings" && currentTab !== "posters") return;

    let stopped = false;

    const reload = () => {
      if (stopped || hasUnsavedChangesRef.current) return;
      void loadSettings(stopped)
        .then(() => {
          if (!stopped) {
            markTabDataFresh();
          }
        })
        .catch((err) => {
          if (!stopped) {
            markTabDataError(err instanceof Error ? err.message : "Settings refresh failed");
          }
        });
    };

    const onVisibility = () => {
      if (typeof document !== "undefined" && document.visibilityState === "visible") {
        reload();
      }
    };

    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [currentTab, markTabDataError, markTabDataFresh]);

  useEffect(() => {
    if (currentTab !== "calendar") return;

    const visibleItems = flattenVisibleCalendarItems(calendar, calendarFilters);
    if (!visibleItems.length) {
      setCalendarSelectedId(null);
      setCalendarSpotlight(null);
      setCalendarSpotlightLoading(false);
      return;
    }

    if (!calendarSelectedId || !visibleItems.some((item) => item.id === calendarSelectedId)) {
      setCalendarSelectedId(visibleItems[0].id);
    }
  }, [calendar, calendarFilters, calendarSelectedId, currentTab]);

  useEffect(() => {
    if (currentTab !== "calendar" || !selectedCalendarItem) {
      setCalendarSpotlightLoading(false);
      return;
    }

    if (!selectedCalendarDetailKey) {
      setCalendarSpotlight(null);
      setCalendarSpotlightLoading(false);
      return;
    }

    const cachedSpotlight = calendarSpotlightCache[selectedCalendarDetailKey];
    if (cachedSpotlight) {
      setCalendarSpotlight(cachedSpotlight);
      setCalendarSpotlightLoading(false);
      return;
    }

    let stopped = false;
    const item = selectedCalendarItem;
    const detailKey = selectedCalendarDetailKey;

    async function loadCalendarSpotlight() {
      setCalendarSpotlight(null);
      setCalendarSpotlightLoading(true);
      try {
        if (item.media_type === "movie") {
          const result = await getMovieDetail(item.item_id);
          if (!stopped && result.ok) {
            setCalendarSpotlightCache((prev) => ({ ...prev, [detailKey]: result }));
            setCalendarSpotlight(result);
          } else if (!stopped) {
            setCalendarSpotlight(null);
          }
          return;
        }

        const seriesId = item.series_id;
        if (!seriesId) {
          if (!stopped) setCalendarSpotlight(null);
          return;
        }

        const result = await getSeriesDetail(seriesId);
        if (!stopped && result.ok) {
          setCalendarSpotlightCache((prev) => ({ ...prev, [detailKey]: result }));
          setCalendarSpotlight(result);
        } else if (!stopped) {
            setCalendarSpotlight(result.ok ? result : null);
          }
      } catch {
        if (!stopped) {
          setCalendarSpotlight(null);
        }
      } finally {
        if (!stopped) {
          setCalendarSpotlightLoading(false);
        }
      }
    }

    loadCalendarSpotlight();
    return () => {
      stopped = true;
    };
  }, [calendarSpotlightCache, currentTab, selectedCalendarDetailKey, selectedCalendarItem]);

  useEffect(() => {
    setTitleSearchOpen(false);
    setTitleSearchIndex(0);
  }, [location.pathname]);

  /** Non-persisting walk-through at `/setup/preview` (mirrors live setup with current settings). */
  useEffect(() => {
    if (!isActiveSetupPreviewRoute(location.pathname, location.search)) return;
    let cancelled = false;
    setLoading(true);
    void (async () => {
      try {
        const payload = await getSettingsCurrent();
        if (cancelled) return;
        setSettingsPayload(payload);
        setSetupStatus(payload.status);
        const values = fieldValuesFromSettingsPayload(payload);
        setFieldValues(values);
        setBaselineValues(values);
        setOnboardingStepIndex(0);
        setErrorMessage(null);
      } catch (e) {
        if (!cancelled) {
          setErrorMessage(e instanceof Error ? e.message : "Unable to load onboarding preview.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [location.pathname, location.search]);

  useEffect(() => {
    if (titleSearchIndex >= titleSearchResults.length) {
      setTitleSearchIndex(0);
    }
  }, [titleSearchIndex, titleSearchResults.length]);

  useEffect(() => {
    // Track by step key so Arr routing insert/remove can remap index without jumping steps.
    // Do not depend on wizardSteps here: that would overwrite the key before remapping runs.
    const step = wizardSteps[onboardingStepIndex];
    if (step) onboardingStepKeyRef.current = step.key;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- index-driven key only
  }, [onboardingStepIndex]);

  useEffect(() => {
    if (!onboardingVisible && !onboardingTourRoute) return;
    const key = onboardingStepKeyRef.current;
    if (key) {
      const idx = wizardSteps.findIndex((step) => step.key === key);
      if (idx >= 0) {
        setOnboardingStepIndex((prev) => (prev === idx ? prev : idx));
        return;
      }
    }
    setOnboardingStepIndex((i) => Math.min(i, Math.max(0, wizardSteps.length - 1)));
  }, [onboardingVisible, onboardingTourRoute, wizardSteps]);

  useEffect(() => {
    if (!authReady) return;
    if (setupStatus?.setup_complete !== false) return;
    if (settingsPayload) return;
    // `/setup` bootstrap uses `loadSettings` from the tab refresh loop — avoid a duplicate first fetch.
    if (location.pathname === "/setup" || location.pathname.startsWith("/setup/")) return;

    let stopped = false;
    loadSettings(stopped).catch(() => {
      // Keep the current page visible; periodic refresh will retry loading settings.
    });

    return () => {
      stopped = true;
    };
  }, [authReady, settingsPayload, setupStatus?.setup_complete, location.pathname]);

  useEffect(() => {
    if (loading || !setupStatus) return;
    if (setupStatus.setup_complete) return;
    if (location.pathname === "/setup" || location.pathname.startsWith("/setup/")) return;
    navigate("/setup", { replace: true });
  }, [loading, setupStatus, location.pathname, navigate]);

  useEffect(() => {
    if (location.pathname.startsWith("/poster-art")) {
      navigate(`${POSTERS_PATH}${location.pathname.slice("/poster-art".length)}`, { replace: true });
    }
  }, [location.pathname, navigate]);

  useEffect(() => {
    if (currentTab !== "settings") return;
    if (location.pathname === "/settings" || location.pathname === "/settings/") {
      navigate(firstSettingsPath, { replace: true });
      return;
    }
    const slug = location.pathname.split("/")[2] || "";
    if (slug === "poster-art" || slug === "posters" || slug === "poster-overlay" || slug === "poster-language") {
      navigate(POSTERS_LANGUAGE_PATH, { replace: true });
      return;
    }
    if (slug === "collection-sources") {
      navigate("/settings/optional-apis", { replace: true });
      return;
    }
    const matched = resolveSettingsSectionFromSlug(slug);
    if (!matched) {
      navigate(firstSettingsPath, { replace: true });
      return;
    }
    if (VIRTUAL_SETTINGS_SECTIONS.has(matched)) return;
    if (!settingsPayload) return;
    const apiSections = settingsPayload.sections ?? [];
    if (!apiSections.some((s) => s.name === matched)) {
      navigate(firstSettingsPath, { replace: true });
    }
  }, [currentTab, firstSettingsPath, location.pathname, navigate, settingsPayload]);

  const activeShelfCache =
    libraryShelfKey === "movies" ? libraryCache.movies : libraryShelfKey === "tv" ? libraryCache.tv : undefined;

  const filteredLibrary = useMemo(() => {
    if (!libraryShelfKey) return [];
    const shelfItems = activeShelfCache?.items ?? [];
    const shelfFilter = libraryShelfKey === "tv" ? libraryShelfFilters.tv : libraryShelfFilters.movies;
    return shelfItems
      .filter((item) => {
        if (libraryShelfKey === "movies" && item.type !== "movie") return false;
        if (libraryShelfKey === "tv" && item.type !== "series") return false;
        if (shelfFilter === "placeholders") return item.has_placeholder;
        if (shelfFilter === "future") return item.is_future;
        if (shelfFilter === "missing") return item.has_missing;
        return true;
      });
  }, [activeShelfCache?.items, libraryShelfKey, libraryShelfFilters]);

  const visibleLogs = useMemo(() => {
    const filter = logFilter.trim().toLowerCase();
    if (!filter) return logs;
    return logs.filter((line) => line.toLowerCase().includes(filter));
  }, [logFilter, logs]);

  const calendarSummary = useMemo(() => {
    if (!calendar) {
      return { movieCount: 0, episodeCount: 0, inWindowCount: 0 };
    }

    let movieCount = 0;
    let episodeCount = 0;
    let inWindowCount = 0;

    calendar.weeks.forEach((week) => {
      week.forEach((day) => {
        day.items.filter((item) => isCalendarItemVisible(item, calendarFilters)).forEach((item) => {
          if (item.media_type === "movie") movieCount += 1;
          else episodeCount += 1;
          if (item.in_lookahead_window) inWindowCount += 1;
        });
      });
    });

    return { movieCount, episodeCount, inWindowCount };
  }, [calendar, calendarFilters]);

  async function loadSettings(stopped: boolean) {
    const payload = await getSettingsCurrent();
    if (stopped) return;

    setSettingsPayload(payload);
    setSetupStatus(payload.status);
    setOnboardingVisible(!payload.status.setup_complete);
    if (payload.status.setup_complete) {
      markSetupCompleteInSession();
    } else {
      clearSetupCompleteInSession();
    }

    const nextValues = fieldValuesFromSettingsPayload(payload);
    setFieldValues(nextValues);
    setBaselineValues(nextValues);

    // Must match `settingsSectionNames`: include any virtual tabs not returned by `/api/settings/current`.
    // Active section follows the URL; invalid slugs are redirected by the settings-route effect.
  }

  const prevTourRouteRef = useRef<boolean | null>(null);
  /** Leaving preview for real `/setup` must reload persisted values (tour may hold non-persisted edits). */
  useEffect(() => {
    const prev = prevTourRouteRef.current;
    prevTourRouteRef.current = onboardingTourRoute;
    if (prev === null) return;
    const leftTour = prev && !onboardingTourRoute;
    if (!leftTour) return;
    const realSetup =
      location.pathname === "/setup" ||
      (location.pathname.startsWith("/setup/") &&
        !isOnboardingPreviewRoute(location.pathname, location.search));
    if (!realSetup) return;
    let cancelled = false;
    void loadSettings(cancelled).catch(() => {
      /* Errors surface via setup refresh */
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- loadSettings identity changes each render; pathname transition is the trigger.
  }, [onboardingTourRoute, location.pathname, location.search]);

  /** Load `/api/settings/current` when opening Settings. Re-fetch even if a payload
   * was already cached so DB restores (e.g. Arr instances) are not stuck behind a
   * stale empty form state from an earlier session in this tab. */
  useEffect(() => {
    if (currentTab !== "settings" && currentTab !== "posters") return;
    if (hasUnsavedChangesRef.current) {
      // Heal empty Arr form state from the server without discarding other dirty fields.
      const localArr = String(fieldValues.ARR_INSTANCES_JSON ?? "").trim();
      if (localArr && localArr !== "[]") return;
      void (async () => {
        try {
          const payload = await getSettingsCurrent();
          const arrField = payload.sections
            .flatMap((section) => section.fields)
            .find((field) => field.key === "ARR_INSTANCES_JSON");
          if (!arrField) return;
          const serverArr = String(arrField.value ?? "").trim();
          if (!serverArr || serverArr === "[]") return;
          setFieldValues((prev) => ({ ...prev, ARR_INSTANCES_JSON: arrField.value }));
          setBaselineValues((prev) => ({ ...prev, ARR_INSTANCES_JSON: arrField.value }));
          setSettingsPayload(payload);
        } catch {
          /* ignore; full load path / poll can retry */
        }
      })();
      return;
    }
    void loadSettings(false).catch(() => {
      /* Errors surface via dashboard refresh / error banner; poll will retry. */
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- loadSettings omitted: new function identity each render would retrigger.
  }, [currentTab]);

  async function handlePartialSave(result: any, partialValues: Record<string, unknown>) {
    if (onboardingTourRouteRef.current) return;
    if (!result) return;
    if (!result.ok) {
      const first = Object.entries(result.errors || {})[0];
      setSettingsFeedback(first ? `${first[0]}: ${first[1]}` : "Unable to save settings");
      setSettingsFeedbackKind("error");
      return;
    }
    // Merge partial values into baseline so UI no longer flags them as unsaved
    setBaselineValues((prev) => ({ ...prev, ...partialValues }));
    setSettingsFeedback(formatSettingsSaveSuccessMessage(result.restart_required_keys));
    setSettingsFeedbackKind("success");
    if (result.restart_required_keys && result.restart_required_keys.length > 0) {
      setRestartAvailable(true);
    }
    void getSettingsCurrent()
      .then((payload) => {
        setSettingsPayload(payload);
        setSetupStatus(payload.status);
      })
      .catch(() => {
        /* Keep the saved draft; next Settings visit reloads current. */
      });
  }

  async function handleRestartNow() {
    setRestartPhase("restarting");
    try {
      await restartApp();
    } catch {
      // The process may terminate before the HTTP response flushes; treat that as expected.
    }
    setRestartPhase("reconnecting");

    const deadline = Date.now() + 120_000; // give the container up to 2 minutes to come back
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      try {
        await getHealth();
        window.location.reload();
        return;
      } catch {
        /* keep polling until the app answers again */
      }
    }
    setRestartPhase("failed");
  }

  function tryNavigate(path: string): boolean {
    const stayingWithinSettings = currentTab === "settings" && path.startsWith("/settings");
    const onPostersTab = currentTab === "posters";
    const stayingOnPosters = onPostersTab && path.startsWith(POSTERS_PATH);
    if (
      combinedSettingsDirty &&
      (currentTab === "settings" || onPostersTab) &&
      !stayingWithinSettings &&
      !stayingOnPosters
    ) {
      setLeaveConfirm({ path, kind: "settings" });
      return false;
    }
    // Recipe/set editor is a draft on the Collections page. Switching tabs, going to Ordering,
    // or clicking Collections in the sidebar to return to the list should confirm first.
    if (collectionsDraftDirty) {
      const current = (location.pathname.replace(/\/$/, "") || "/");
      const next = (path.replace(/\/$/, "") || "/");
      if (next !== current || next === COLLECTIONS_RECIPES_PATH) {
        setLeaveConfirm({ path, kind: "recipe" });
        return false;
      }
    }
    setMobileNavOpen(false);
    navigate(path);
    return true;
  }

  async function openWhatsNewCatalog() {
    whatsNewCatalogOpenRef.current = true;
    try {
      const payload = await getWhatsNew({ catalog: true });
      if (payload.app_version) setAppVersionLabel(payload.app_version);
      setWhatsNewNotices(payload.notices || []);
    } catch {
      whatsNewCatalogOpenRef.current = false;
    }
  }

  /** Dismiss all visible notices (Got it). Optional path runs after dismiss so CTAs close the modal too. */
  async function acknowledgeWhatsNew(ctaPath?: string) {
    const ids = whatsNewNotices.map((n) => n.id);
    if (!ids.length) {
      if (ctaPath) tryNavigate(ctaPath);
      return;
    }
    setWhatsNewBusy(true);
    try {
      const next = await dismissWhatsNew(ids);
      whatsNewDismissedRef.current = (next.notices || []).length === 0;
      whatsNewCatalogOpenRef.current = false;
      setWhatsNewNotices(next.notices || []);
      if (ctaPath) tryNavigate(ctaPath);
    } catch {
      /* Keep the dialog so they can retry. */
    } finally {
      setWhatsNewBusy(false);
    }
  }

  function getActiveScrollTop() {
    const container = contentScrollRef.current;
    if (container) return container.scrollTop;
    return window.scrollY || 0;
  }

  function setActiveScrollTop(top: number) {
    const nextTop = Number.isFinite(top) ? Math.max(0, top) : 0;
    const container = contentScrollRef.current;
    if (container) {
      container.scrollTop = nextTop;
      return;
    }
    window.scrollTo(0, nextTop);
  }

  function openLibraryDetail(item: { type: "movie" | "series"; item_id: number; title?: string }) {
    if (getLibraryListShelf(location.pathname) !== null) {
      const currentScrollTop = getActiveScrollTop();
      sessionStorage.setItem("libraryScrollTop", String(currentScrollTop));
      sessionStorage.setItem("libraryScrollRestorePending", "1");
    }
    if (!tryNavigate(`/library/${item.type}/${item.item_id}`)) return;
    setTitleSearchOpen(false);
  }

  function openCalendarItemDetail(item: CalendarDay["items"][number]) {
    if (item.media_type === "movie") {
      openLibraryDetail({ type: "movie", item_id: item.item_id, title: item.title });
      return;
    }

    const seriesId = item.series_id;
    if (!seriesId) return;
    openLibraryDetail({ type: "series", item_id: seriesId, title: item.title });
  }

  function handleCalendarSelect(itemId: string) {
    setCalendarSelectedId(itemId);
    // Open the inline overlay by default (not the full side pane)
    setCalendarSpotlightOpen(false);
  }

  function selectSearchResult(index: number) {
    const result = titleSearchResults[index];
    if (!result) return;
    openLibraryDetail({ type: result.type, item_id: result.item_id, title: result.title });
  }

  useEffect(() => {
    if (getLibraryListShelf(location.pathname) === null) return;
    if (sessionStorage.getItem("libraryScrollRestorePending") !== "1") return;

    const rawTop = sessionStorage.getItem("libraryScrollTop");
    const savedTop = rawTop == null ? 0 : Number(rawTop);

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        setActiveScrollTop(savedTop);
      });
    });

    sessionStorage.removeItem("libraryScrollRestorePending");
  }, [location.pathname, filteredLibrary.length]);

  useEffect(() => {
    const isDetailRoute = location.pathname.startsWith("/library/") && (location.pathname.includes("/movie/") || location.pathname.includes("/series/"));
    if (!isDetailRoute) return;

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        const container = contentScrollRef.current;
        if (container) container.scrollTop = 0;
        window.scrollTo(0, 0);
        document.documentElement.scrollTop = 0;
        document.body.scrollTop = 0;
      });
    });
  }, [location.pathname]);

  function renderTabBody() {
    const isLibraryDetailRoute =
      location.pathname.startsWith("/library/") &&
      (location.pathname.includes("/movie/") || location.pathname.includes("/series/"));

    // Settings has its own loading UI (`SettingsPanel` when payload is null). Do not gate it on the global
    // bootstrap flag — otherwise cold loads on `/settings/...` or slow first refresh can show an empty main area.
    if ((loading || (libraryLoading && currentTab === "library" && libraryListShelf)) && currentTab !== "settings") {
      return (
        <div
          className={`min-h-[40vh] flex items-center justify-center text-[16px] font-headline uppercase tracking-widest ${
            themeMode === "light" ? "text-slate-600" : "text-slate-400"
          }`}
        >
          Loading dashboard data...
        </div>
      );
    }

    if (currentTab === "library") {
      const shelf = libraryShelfKey;
      if (shelf === "movies" || shelf === "tv") {
        const libraryPanel = (
          <LibraryPanel
            shelf={shelf}
            shelfTitle={shelf === "tv" ? LIBRARY_SHELF_LABEL_TV : LIBRARY_SHELF_LABEL_MOVIES}
            items={filteredLibrary}
            catalogTotal={activeShelfCache?.total ?? filteredLibrary.length}
            activeFilter={shelf === "tv" ? libraryShelfFilters.tv : libraryShelfFilters.movies}
            onFilterChange={(value) => {
              if (shelf === "tv") {
                setLibraryShelfFilters((prev) => ({ ...prev, tv: value }));
              } else {
                setLibraryShelfFilters((prev) => ({ ...prev, movies: value }));
              }
            }}
            sortKey={shelf === "tv" ? libraryShelfSort.tv : libraryShelfSort.movies}
            sortOptions={librarySortOptionsForShelf(shelf === "tv" ? "tv" : "movies")}
            onSortChange={(value) => {
              if (shelf === "tv") {
                setLibraryShelfSort((prev) => ({ ...prev, tv: value }));
              } else {
                setLibraryShelfSort((prev) => ({ ...prev, movies: value }));
              }
            }}
            onOpenDetail={(item) => openLibraryDetail({ type: item.type, item_id: item.item_id, title: item.title })}
            accent={{ hex: brandAccent.hex, icon: brandAccent.icon }}
            themeMode={themeMode}
          />
        );
        return (
          <>
            <div hidden={isLibraryDetailRoute} aria-hidden={isLibraryDetailRoute}>
              {libraryPanel}
            </div>
            {isLibraryDetailRoute ? (
              <DetailRoutePage
                brand={brand}
                themeMode={themeMode}
                accent={{ hex: brandAccent.hex, icon: brandAccent.icon, label: brandAccent.label }}
                scrollContainerRef={contentScrollRef}
              />
            ) : null}
          </>
        );
      }
      return <Navigate to={LIBRARY_MOVIES_PATH} replace />;
    }

    if (currentTab === "activity") {
      if (location.pathname === "/activity" || location.pathname === "/activity/") {
        return <Navigate to={ACTIVITY_DEFAULT_PATH} replace />;
      }
      if (
        location.pathname === ACTIVITY_OPERATIONS_PATH ||
        location.pathname.startsWith(`${ACTIVITY_OPERATIONS_PATH}/`)
      ) {
        return <Navigate to={ACTIVITY_TASKS_PATH} replace />;
      }
      if (location.pathname === "/activity/proposed" || location.pathname.startsWith("/activity/proposed/")) {
        const rest = location.pathname.replace(/\/$/, "").slice("/activity/proposed".length) || "/";
        const toTasks = rest === "/tasks" || rest.startsWith("/tasks/") || rest === "/operations" || rest.startsWith("/operations/");
        return <Navigate to={toTasks ? ACTIVITY_TASKS_PATH : ACTIVITY_PLACEHOLDERS_PATH} replace />;
      }

      const activityChrome = {
        brand,
        themeMode,
        accent: brandAccent,
      };

      if (activitySubPage === "tasks") {
        return (
          <TasksPanel
            {...activityChrome}
            scheduled={scheduledTasks}
            history={taskHistory}
            activeSearches={activeSearches}
            onRequestRun={(kind) => {
              setTaskRunError(null);
              setTaskRunModal(kind);
            }}
            onRunCollections={async () => {
              setTaskRunError(null);
              try {
                await postTaskRun("collections_sync");
                void refreshWorkingLive();
              } catch (e) {
                setTaskRunError(e instanceof Error ? e.message : "Failed to start collections sync");
              }
            }}
            onRunWatchlist={async () => {
              setTaskRunError(null);
              try {
                await postTaskRun("watchlist_sync");
                void refreshWorkingLive();
              } catch (e) {
                setTaskRunError(e instanceof Error ? e.message : "Failed to start watchlist sync");
              }
            }}
            onRunOverlays={async () => {
              setTaskRunError(null);
              try {
                await postTaskRun("overlays_sync");
                void refreshWorkingLive();
              } catch (e) {
                setTaskRunError(e instanceof Error ? e.message : "Failed to start overlay sync");
              }
            }}
            onRequestRefresh={async () => {
              setTaskRunError(null);
              setTaskRunPending(true);
              try {
                await postTaskRun("placeholder_refresh", { metadata: true, art: false });
                invalidateLibraryAfterCatalogChange();
                void refreshWorkingLive();
              } catch (e) {
                setTaskRunError(e instanceof Error ? e.message : "Failed to start placeholder refresh");
              } finally {
                setTaskRunPending(false);
              }
            }}
            onStopRun={async (runId) => {
              setTaskRunError(null);
              try {
                await postTaskAbandon({ runId, reason: "stopped_by_user" });
                void refreshWorkingLive();
              } catch (e) {
                setTaskRunError(e instanceof Error ? e.message : "Failed to stop task");
                throw e;
              }
            }}
          />
        );
      }
      if (activitySubPage === "watchlist") {
        const plexCard = ONBOARDING_MEDIA_CARDS.find((card) => card.id === "plex");
        const settingsFieldsByKey = new Map<string, SettingsField>();
        for (const section of settingsPayload?.sections || []) {
          for (const field of section.fields || []) {
            settingsFieldsByKey.set(field.key, field);
          }
        }
        // Only force a boolean when settings are loaded. Secrets are blank after refresh, so
        // "details complete" can false-negative until has_saved_value is known; leave
        // undefined so WatchlistPanel can trust summary.plex_ready from the API.
        const settingsLoaded = Boolean(settingsPayload);
        const plexEnabled = Boolean(fieldValues.ENABLE_PLEX);
        const detailsComplete = Boolean(
          plexCard && mediaCardConnectionDetailsComplete(plexCard, fieldValues, settingsFieldsByKey),
        );
        let plexReadyForWatchlist: boolean | undefined;
        if (settingsLoaded && !plexEnabled) {
          plexReadyForWatchlist = false;
        } else if (settingsLoaded && plexEnabled && detailsComplete) {
          plexReadyForWatchlist = true;
        } else {
          plexReadyForWatchlist = undefined;
        }
        return (
          <WatchlistPanel
            {...activityChrome}
            plexReady={plexReadyForWatchlist}
            syncRunning={Boolean(
              scheduledTasks.find((t) => t.task_key === "watchlist_sync")?.running,
            )}
            onRefreshTasks={() => {
              void refreshTasks();
            }}
            onOpenPlexSettings={() => tryNavigate("/settings/media-integrations")}
            onOpenWatchlistSettings={() => tryNavigate("/settings/watchlist")}
          />
        );
      }
      return (
        <PlaceholdersPanel
          {...activityChrome}
          rows={placeholderActivity}
          hasMore={hasMore}
          loadingOlder={loadingOlder}
          onLoadOlder={loadOlder}
        />
      );
    }

    if (currentTab === "collections") {
      // Option A nav: Collections sidebar is the next Recipes list; Ordering is a drill-in.
      if (collectionsSubPage === "ordering") {
        return (
          <OrderingNext
            key="ordering"
            accent={{ hex: brandAccent.hex, icon: brandAccent.icon }}
            themeMode={themeMode}
            onOpenPlexSettings={() => tryNavigate("/settings/media-integrations")}
            onBack={() => tryNavigate(COLLECTIONS_RECIPES_PATH)}
            onOpenRecipes={() => tryNavigate(COLLECTIONS_RECIPES_PATH)}
          />
        );
      }
      return (
        <CollectionsPanel
          key="recipes"
          accent={{ hex: brandAccent.hex, icon: brandAccent.icon }}
          themeMode={themeMode}
          libraryItems={allLibraryItems}
          libraryLoading={libraryLoading}
          onEnsureLibrary={ensureLibraryLoaded}
          onOpenPlexSettings={() => tryNavigate("/settings/media-integrations")}
          onOpenOptionalApis={() => tryNavigate("/settings/optional-apis")}
          onOpenOrdering={() => tryNavigate(COLLECTIONS_ORDERING_PATH)}
          useNextUi
          onDraftDirty={setCollectionsDraftDirty}
          exitEditorToken={collectionsExitToken}
          clockFormat={fieldValues.UI_CLOCK_FORMAT ?? settingsPayload?.sections
            ?.flatMap((s) => s.fields)
            .find((f) => f.key === "UI_CLOCK_FORMAT")?.value}
        />
      );
    }

    if (currentTab === "calendar") {
      return (
        <CalendarPanel
          payload={calendar}
          month={calendarMonth}
          summary={calendarSummary}
          filters={calendarFilters}
          selectedItem={selectedCalendarItem}
          spotlight={calendarSpotlight}
          spotlightOpen={calendarSpotlightOpen}
          spotlightLoading={calendarSpotlightLoading}
          brand={brand}
          themeMode={themeMode}
          onMonthChange={setCalendarMonth}
          onSelectItem={handleCalendarSelect}
          onOpenSpotlightDetail={openCalendarItemDetail}
          onToggleSpotlight={setCalendarSpotlightOpen}
          onToggleFilter={(group, key) => {
            setCalendarFilters((prev) => ({
              ...prev,
              [group]: {
                ...prev[group],
                [key]: !prev[group][key],
              },
            }));
          }}
        />
      );
    }

    if (location.pathname === "/errors" || location.pathname.startsWith("/errors/")) {
      return <Navigate to="/logs" replace />;
    }

    if (currentTab === "logs") {
      return (
        <LogsPanel
          lines={visibleLogs}
          logFile={logFile}
          captureLevel={logCaptureLevel}
          logLevel={logLevel}
          logFilter={logFilter}
          brand={brand}
          themeMode={themeMode}
          onLevelChange={setLogLevel}
          onFilterChange={setLogFilter}
        />
      );
    }

    if (currentTab === "setup") {
      return <div className="empty">Setup is handled on the /setup route.</div>;
    }

    const isPosterLanguageRoute = /^\/posters\/language(?:\/|$)/.test(location.pathname);

    if (currentTab === "posters" && !isPosterLanguageRoute) {
      const studioMatch = location.pathname.match(/^\/posters\/studio\/(\d+)(?:\/|$)/);
      if (studioMatch) {
        const recipeId = Number(studioMatch[1]);
        return (
          <div className="px-6 py-6 min-h-0 overflow-auto">
            <OverlayRecipeStudioRoute
              recipeId={recipeId}
              fieldValues={fieldValues}
              accentHex={brandAccent.hex}
              themeMode={themeMode}
              onBack={() => tryNavigate(POSTERS_PATH)}
            />
          </div>
        );
      }
      return (
        <div className="px-6 py-6 min-h-0 overflow-auto">
          <OverlaysControlPanel
            accentHex={brandAccent.hex}
            themeMode={themeMode}
            onEditStudio={(id) => tryNavigate(`${POSTERS_PATH}/studio/${id}`)}
            onOpenPosterLanguageSettings={() => tryNavigate(POSTERS_LANGUAGE_PATH)}
          />
        </div>
      );
    }

    if (currentTab === "settings" || isPosterLanguageRoute) {
      return (
        <SettingsPanel
          payload={settingsPayload}
          posterArtStandalone={isPosterLanguageRoute}
          posterArtStandaloneTitle={isPosterLanguageRoute ? "Poster language" : undefined}
          onPosterArtBack={isPosterLanguageRoute ? () => tryNavigate(POSTERS_PATH) : undefined}
          activeSection={isPosterLanguageRoute ? "Posters" : activeSettingsSection}
          values={fieldValues}
          hasUnsavedChanges={combinedSettingsDirty}
          messagesSaveBlocked={
            (statusMessagesMeta.dirty && statusMessagesMeta.hasValidationErrors) ||
            watchlistArrTargetsIncomplete(fieldValues)
          }
          feedback={settingsFeedback}
          feedbackKind={settingsFeedbackKind}
          restartAvailable={restartAvailable}
          restartPhase={restartPhase}
          onConfirmRestart={handleRestartNow}
          brand={brand}
          themeMode={themeMode}
          authStatus={authStatus}
          integrationsStatus={integrationsStatus}
          onIntegrationsStatusRefresh={refreshIntegrationsStatus}
          onOpenOptionalApis={() => tryNavigate("/settings/optional-apis")}
          onOpenArrIntegrations={() => tryNavigate("/settings/arr-integrations")}
          onOpenPlayback={() => tryNavigate("/settings/playback")}
          onOpenMediaIntegrations={() => tryNavigate("/settings/media-integrations")}
          onLogout={async () => {
            const status = await logoutAuth();
            setAuthStatus(status);
          }}
          onValueChange={(key, value) => setFieldValues((prev) => ({ ...prev, [key]: value }))}
          onCoerceFieldValues={(partial) => {
            // Keep draft and baseline in sync for automatic UI corrections so opening
            // Settings (including Dummy Video) does not trip the leave-without-saving prompt.
            setFieldValues((prev) => ({ ...prev, ...partial }));
            setBaselineValues((prev) => ({ ...prev, ...partial }));
          }}
          onPartialPersist={async (partial) => {
            const result = await saveSettings(partial, true);
            if (!result.ok) {
              const first = Object.entries(result.errors || {})[0];
              throw new Error(first ? `${first[0]}: ${first[1]}` : "Unable to save playback notifier");
            }
            setFieldValues((prev) => ({ ...prev, ...partial }));
            setBaselineValues((prev) => ({ ...prev, ...partial }));
          }}
          onReloadSettings={() => {
            void loadSettings(false).catch(() => {});
          }}
          onStatusMessagesMetaChange={handleStatusMessagesMetaChange}
          registerStatusMessagesSaveFlow={registerStatusMessagesSaveFlow}
          onSave={async () => {
            setSettingsFeedback("Saving...");
            setSettingsFeedbackKind("");
            if (statusMessagesMeta.dirty && statusMessagesMeta.hasValidationErrors) {
              setSettingsFeedback("Fix status message template errors before saving.");
              setSettingsFeedbackKind("error");
              return;
            }
            if (watchlistArrTargetsIncomplete(fieldValues)) {
              setSettingsFeedback(
                "Choose a quality profile and root folder for each enabled watchlist Arr target.",
              );
              setSettingsFeedbackKind("error");
              return;
            }
            const statusKeysChanged =
              hasUnsavedChanges && statusUpdateSettingsChanged(baselineValues, fieldValues);
            const posterLanguageChanged =
              hasUnsavedChanges && posterLanguageSettingsChanged(baselineValues, fieldValues);
            const destinationChanged =
              hasUnsavedChanges && destinationRematerializeSettingsChanged(baselineValues, fieldValues);
            const densityChanged =
              hasUnsavedChanges && tvDensityRematerializeSettingsChanged(baselineValues, fieldValues);
            const calendarLifecycleChanged =
              hasUnsavedChanges && calendarLifecycleRematerializeSettingsChanged(baselineValues, fieldValues);
            const densityConsolidating =
              densityChanged && tvDensityChangeIsConsolidating(baselineValues, fieldValues);
            const messagesDirty = statusMessagesMeta.dirty;
            const needsBackfillPrompt =
              statusKeysChanged ||
              messagesDirty ||
              destinationChanged ||
              densityChanged ||
              calendarLifecycleChanged;
            let applyScope: NfoBackfillApplyScope | undefined;
            try {
              if (needsBackfillPrompt) {
                const densityOnly =
                  densityChanged &&
                  !statusKeysChanged &&
                  !messagesDirty &&
                  !destinationChanged &&
                  !calendarLifecycleChanged;
                const calendarOnly =
                  calendarLifecycleChanged &&
                  !statusKeysChanged &&
                  !messagesDirty &&
                  !destinationChanged &&
                  !densityChanged;
                const modalCopy =
                  densityOnly
                    ? {
                        title: "Apply TV placeholder density to existing files",
                        description: densityConsolidating
                          ? "Moving to Season or Series density deletes many per-episode placeholder files and replaces them with fewer season or series placeholders. Choose Apply now or wait for the next full sync."
                          : "Changing TV placeholder density or retire-when rematerializes existing TV placeholders on disk. Choose Apply now or wait for the next full sync.",
                        countMedia: "tv" as const,
                      }
                    : calendarOnly
                      ? {
                          title: "Apply Coming Soon window to existing titles",
                          description:
                            "Changing the Coming Soon window or movie release date type re-checks which titles should have placeholders. Choose Apply now or wait for the next full sync.",
                        }
                  : destinationChanged &&
                      !statusKeysChanged &&
                      !messagesDirty &&
                      !densityChanged &&
                      !calendarLifecycleChanged
                    ? {
                        title: "Apply library destinations to existing placeholders",
                        description:
                          "Library Root or destination map changes move placeholders on disk. Choose Apply now or wait for the next full sync.",
                      }
                    : posterLanguageChanged &&
                        !messagesDirty &&
                        !destinationChanged &&
                        !densityChanged &&
                        !calendarLifecycleChanged
                    ? {
                        title: "Apply poster language to existing placeholders",
                        description:
                          "Language settings apply to the whole library, including placeholders already on disk. Choose when to refresh their art.",
                      }
                    : statusKeysChanged && messagesDirty
                    ? {
                        title: "Apply changes to existing placeholders",
                        description: posterLanguageChanged
                          ? "Choose when status display, poster language, overlays, and message template updates should affect placeholders already on disk."
                          : calendarLifecycleChanged
                            ? "Choose when status, Coming Soon window, poster overlays, and message template updates should affect placeholders already on disk."
                            : "Choose when status display, poster overlays, and message template updates should affect placeholders already on disk.",
                      }
                    : statusKeysChanged
                      ? {
                          title: "Apply status & poster changes",
                          description: calendarLifecycleChanged
                            ? "Choose when updates to status visibility, Coming Soon window, poster overlays, or NFO premiere date should affect existing placeholders."
                            : "Choose when updates to placeholder status visibility, projection targets, poster overlays, or NFO premiere date should affect existing placeholders.",
                        }
                      : destinationChanged
                        ? {
                            title: "Apply library destinations to existing placeholders",
                            description:
                              "Library Root or destination map changes move placeholders on disk. Choose Apply now or wait for the next full sync.",
                          }
                        : densityChanged
                          ? {
                              title: "Apply TV placeholder density to existing files",
                              description: densityConsolidating
                                ? "Moving to Season or Series density deletes many per-episode placeholder files and replaces them with fewer season or series placeholders. Choose Apply now or wait for the next full sync."
                                : "Changing TV placeholder density or retire-when rematerializes existing TV placeholders on disk. Choose Apply now or wait for the next full sync.",
                              countMedia: "tv" as const,
                        }
                      : calendarLifecycleChanged
                        ? {
                            title: "Apply Coming Soon window to existing titles",
                            description:
                              "Changing the Coming Soon window or movie release date type re-checks which titles should have placeholders. Choose Apply now or wait for the next full sync.",
                          }
                      : {
                          title: "Apply template changes",
                          description:
                            "Choose when these template updates should affect existing placeholders. New placeholders always use the saved templates.",
                        };
                const chosen = await requestNfoBackfillApplyScopeChoice(modalCopy);
                if (chosen === null) {
                  setSettingsFeedback("");
                  setSettingsFeedbackKind("");
                  return;
                }
                applyScope = chosen;
              }

              /* Persist field-backed settings before saving templates + enqueueing nfo_refresh jobs. */
              if (hasUnsavedChanges) {
                const settingsBackfillScope =
                  statusKeysChanged || destinationChanged || densityChanged || calendarLifecycleChanged
                    ? applyScope
                    : undefined;
                const result = await saveSettings(
                  buildPersistableSettingsValues(fieldValues, settingsPayload),
                  false,
                  undefined,
                  settingsBackfillScope,
                );
                if (!result.ok) {
                  const first = Object.entries(result.errors || {})[0];
                  setSettingsFeedback(first ? `${first[0]}: ${first[1]}` : "Unable to save settings");
                  setSettingsFeedbackKind("error");
                  return;
                }
                setBaselineValues(fieldValues);
                const saveMsg = formatSettingsSaveSuccessMessage(result.restart_required_keys);
                if (result.restart_required_keys && result.restart_required_keys.length > 0) {
                  setRestartAvailable(true);
                }
                if (messagesDirty && statusMessagesSaveRef.current) {
                  await statusMessagesSaveRef.current(applyScope);
                  setSettingsFeedback(saveMsg);
                } else {
                  setSettingsFeedback(saveMsg);
                }
                setSettingsFeedbackKind("success");
                // Leave-without-saving is clear once baseline matches. Refresh payload/tasks in the
                // background so a slow library reload does not keep the user stuck on Settings.
                // Always refresh tasks so schedule next-run times update after Library sync saves.
                void refreshTasks();
                invalidateLibraryAfterCatalogChange();
                void getSettingsCurrent()
                  .then((payload) => {
                setSettingsPayload(payload);
                setSetupStatus(payload.status);
                setOnboardingVisible(!payload.status.setup_complete);
                    const arrField = payload.sections
                      .flatMap((section) => section.fields)
                      .find((field) => field.key === "ARR_INSTANCES_JSON");
                    if (arrField) {
                      setFieldValues((prev) => ({ ...prev, ARR_INSTANCES_JSON: arrField.value }));
                      setBaselineValues((prev) => ({ ...prev, ARR_INSTANCES_JSON: arrField.value }));
                    }
                  })
                  .catch(() => {
                    /* Keep the saved draft; next Settings visit reloads current. */
                  });
              } else if (messagesDirty && statusMessagesSaveRef.current) {
                await statusMessagesSaveRef.current(applyScope);
                setSettingsFeedback("Saved");
                setSettingsFeedbackKind("success");
                if (applyScope === "now") {
                  void refreshTasks();
                }
                invalidateLibraryAfterCatalogChange();
              } else {
                setSettingsFeedback("");
                setSettingsFeedbackKind("");
              }
            } catch (err: unknown) {
              const code =
                err && typeof err === "object" && "code" in err ? String((err as { code?: unknown }).code) : "";
              if (code === "MESSAGES_SAVE_CANCELLED") {
                setSettingsFeedback("");
                setSettingsFeedbackKind("");
                return;
              }
              setSettingsFeedback(err instanceof Error ? err.message : "Save failed");
              setSettingsFeedbackKind("error");
            }
          }}
          onTestConnection={async ({ service, urlKey, credentialKey }) => {
            const url = String(fieldValues[urlKey] || "").trim();
            const credential = String(fieldValues[credentialKey] || "").trim();
            return testIntegrationConnection({
              service,
              url,
              credential,
              credential_key: credentialKey,
            });
          }}
        />
      );
    }

    return <div className="empty">Unknown route.</div>;
  }

  // Body class for global studio chrome (Placeholdarr light/dark)
  useEffect(() => {
    document.body.className = themeMode === "light" ? "theme-studio-light" : "theme-studio-dark";
  }, [themeMode]);

  useEffect(() => {
    try {
      localStorage.setItem(STUDIO_THEME_MODE_STORAGE_KEY, themeMode);
    } catch {
      /* ignore */
    }
  }, [themeMode]);

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_PINNED_STORAGE_KEY, sidebarPinned ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [sidebarPinned]);

  useEffect(() => {
    setMobileNavOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (isDesktop) setMobileNavOpen(false);
  }, [isDesktop]);

  useEffect(() => {
    if (!mobileNavOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileNavOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mobileNavOpen]);

  useEffect(() => {
    return () => {
      if (sidebarHoverLeaveTimer.current != null) {
        window.clearTimeout(sidebarHoverLeaveTimer.current);
      }
    };
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setAuthStatus((prev) =>
        prev
          ? {
              ...prev,
              authenticated: false,
              username: null,
            }
          : prev,
      );
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const status = await getAuthStatus();
        if (!cancelled) {
          setAuthStatus(status);
          setAuthBootError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setAuthBootError(err instanceof Error ? err.message : "Unable to load authentication status.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const authShellClass = `brand-theme-scope theme-${themeMode} layout-${brand}-${themeMode} ${viewportClass} min-h-screen flex items-center justify-center font-brand-body text-[16px] font-headline tracking-wide ${themeMode === "light" ? "text-slate-700" : "text-slate-300"}`;

  if (authStatus == null) {
    return (
      <SetupBootShell
        setupShellClass={authShellClass}
        surfaceStyle={setupLoadingShellStyle}
        brand={brand}
        accentHex={brandAccent.hex}
        appLabel={brandMeta.label}
        errorMessage={authBootError || errorMessage}
        statusMessage={authBootError ? "Authentication unavailable" : "Checking authentication…"}
      />
    );
  }

  if (!authStatus.authenticated) {
    return (
      <AuthGate
        status={authStatus}
        shellClass={authShellClass}
        surfaceStyle={setupLoadingShellStyle}
        accentHex={brandAccent.hex}
        appLabel={brandMeta.label}
        onAuthenticated={(status) => {
          setAuthStatus(status);
          setAuthBootError(null);
          setErrorMessage(null);
        }}
      />
    );
  }

  const setupRouteActive = location.pathname === "/setup" || location.pathname.startsWith("/setup/");
  if (setupRouteActive) {
    const setupShellClass = `brand-theme-scope theme-${themeMode} layout-${brand}-${themeMode} ${viewportClass} min-h-screen flex items-center justify-center font-brand-body text-[16px] font-headline tracking-wide ${themeMode === "light" ? "text-slate-700" : "text-slate-300"}`;
    if (setupStatus?.setup_complete && !onboardingTourRoute) {
      return <Navigate to={HOME_PATH} replace />;
    }
    const needsSetupWizard = setupStatus != null && !setupStatus.setup_complete;
    if (!setupStatus || !settingsPayload || (needsSetupWizard && loading)) {
      return (
        <SetupBootShell
          setupShellClass={setupShellClass}
          surfaceStyle={setupLoadingShellStyle}
          brand={brand}
          accentHex={brandAccent.hex}
          appLabel={brandMeta.label}
          errorMessage={errorMessage}
          statusMessage={setupStatus == null ? "Loading…" : "Preparing setup…"}
        />
      );
    }
    return (
      <OnboardingWizard
        payload={settingsPayload}
        steps={wizardSteps}
        stepIndex={onboardingStepIndex}
        values={fieldValues}
        hasUnsavedChanges={onboardingTourRoute ? false : hasUnsavedChanges}
        previewMode={onboardingTourRoute}
        playFirstMode={usePlayFirstOnboarding}
        brand={brand}
        themeMode={themeMode}
        onBack={() => setOnboardingStepIndex((i) => Math.max(0, i - 1))}
        onNext={() => setOnboardingStepIndex((i) => Math.min(wizardSteps.length - 1, i + 1))}
        onGoToStep={(index) =>
          setOnboardingStepIndex((i) => {
            const max = wizardSteps.length - 1;
            const target = Math.max(0, Math.min(max, index));
            // Only allow revisiting completed steps (not skipping ahead).
            return target < i ? target : i;
          })
        }
        onPartialSave={handlePartialSave}
        onChange={(key, value) => setFieldValues((prev) => ({ ...prev, [key]: value }))}
        onTestConnection={
          onboardingTourRoute
            ? async () => ({
                ok: true,
                message: "Preview mode: connection not tested.",
              })
            : async ({ service, urlKey, credentialKey }) => {
                const url = String(fieldValues[urlKey] || "").trim();
                const credential = String(fieldValues[credentialKey] || "").trim();
                return testIntegrationConnection({
                  service,
                  url,
                  credential,
                  credential_key: credentialKey,
                });
              }
        }
        onExitPreview={onboardingTourRoute ? () => navigate(HOME_PATH, { replace: true }) : undefined}
        onSave={
          onboardingTourRoute
            ? undefined
            : async () => {
                setSettingsFeedback("Saving...");
                setSettingsFeedbackKind("");
                const result = await saveSettings(buildPersistableSettingsValues(fieldValues, settingsPayload));
                if (!result.ok) {
                  const first = Object.entries(result.errors || {})[0];
                  setSettingsFeedback(first ? `${first[0]}: ${first[1]}` : "Unable to save settings");
                  setSettingsFeedbackKind("error");
                  return;
                }
                setBaselineValues(fieldValues);
                setSettingsFeedback(formatSettingsSaveSuccessMessage(result.restart_required_keys));
                setSettingsFeedbackKind("success");
                if (result.restart_required_keys && result.restart_required_keys.length > 0) {
                  setRestartAvailable(true);
                }
                void getSettingsCurrent()
                  .then((payload) => {
                setSettingsPayload(payload);
                setSetupStatus(payload.status);
                setOnboardingVisible(!payload.status.setup_complete);
                  })
                  .catch(() => {
                    /* Keep the saved draft; next Settings visit reloads current. */
                  });
              }
        }
      />
    );
  }

  // Studio shell (Placeholdarr layout; light vs dark via themeMode only)
  const isActive = (path: string) =>
    location.pathname === path || location.pathname.startsWith(`${path}/`);
  const isStudioGlass = themeMode !== "light";
  const studioLightChrome = {
    page: brandSemantic.chromePage,
    sidebar: brandSemantic.chromeSidebar,
    header: brandSemantic.chromeHeader,
    main: brandSemantic.chromeMain,
    border: brandSemantic.border,
  };
  const brandVarStyle = semanticTokensToCssVars(brandSemantic) as CSSProperties;
  const topBarDivider = isStudioGlass
    ? alphaColor("#0f172a", 0.22)
    : alphaColor("#94a3b8", 0.45);
  /** Matches Studio top-bar search/dropdown strip. */
  const studioTopBarBlue = "#1e2430";
  const studioHeaderBackground = isStudioGlass
    ? `linear-gradient(to right, ${brandSemantic.topBarBand} 0%, ${brandSemantic.topBarBand} 50%, ${studioTopBarBlue} 80%, ${studioTopBarBlue} 100%)`
    : `linear-gradient(to right, ${studioTopBarBlue} 0%, ${studioTopBarBlue} 52%, ${brandSemantic.topBarBand} 84%, ${brandSemantic.topBarBand} 100%)`;

  return (
    <LibraryReconcileProvider>
      <div
        data-viewport={viewportMode}
        className={`brand-theme-scope theme-${themeMode} layout-${brand}-${themeMode} ${viewportClass} flex h-screen overflow-hidden font-brand-body ${isStudioGlass ? "text-slate-100" : "text-slate-900"}`}
        style={{
          ...brandVarStyle,
          ...(isStudioGlass ? {
            backgroundImage: getStudioDarkBackdrop(brand, brandAccent, brandSemantic),
          } : { backgroundColor: studioLightChrome.page }),
        }}
      >
        {/* Mobile nav scrim (below header so the menu button stays usable). */}
        {mobileNavOpen ? (
          <button
            type="button"
            className="fixed bottom-0 left-0 right-0 top-16 z-40 bg-black/50 md:hidden"
            aria-label="Close navigation menu"
            onClick={() => setMobileNavOpen(false)}
          />
        ) : null}

        {/* Sidebar: mobile drawer under the header; desktop icon rail with hover/pin expand. */}
        <div
          className={`fixed bottom-0 left-0 top-16 z-50 w-64 shrink-0 transition-[transform,width] duration-200 ease-out md:relative md:inset-auto md:top-auto md:z-40 md:h-full md:translate-x-0 ${
            mobileNavOpen ? "translate-x-0 pointer-events-auto" : "-translate-x-full pointer-events-none"
          } md:pointer-events-auto ${sidebarPinned ? "md:w-64" : "md:w-16"}`}
        >
          <aside
            id="placeholdarr-sidebar-nav"
            className={`absolute inset-y-0 left-0 z-40 flex h-full w-64 flex-col overflow-hidden pb-0 pt-0 transition-[width,box-shadow] duration-200 ease-out ${
              sidebarExpanded ? "md:w-64" : "md:w-16"
            } ${
              (!sidebarPinned && sidebarExpanded) || (isMobile && mobileNavOpen)
                ? isStudioGlass
                  ? "shadow-[16px_0_40px_rgba(0,0,0,0.45)]"
                  : "shadow-[16px_0_40px_rgba(40,42,48,0.18)]"
                : ""
            } ${isStudioGlass ? "bg-white/8 backdrop-blur-2xl border-r" : ""}`}
            style={
              isStudioGlass
                ? {
                    borderRightWidth: 1,
                    borderRightStyle: "solid",
                    borderRightColor: brandSemantic.glassBorder,
                  }
                : {
                    backgroundColor: studioLightChrome.sidebar,
                    borderRightWidth: 1,
                    borderRightStyle: "solid",
                    borderRightColor: studioLightChrome.border,
                  }
            }
            onMouseEnter={() => {
              if (isMobile) return;
              if (sidebarHoverLeaveTimer.current != null) {
                window.clearTimeout(sidebarHoverLeaveTimer.current);
                sidebarHoverLeaveTimer.current = null;
              }
              if (!sidebarPinned) setSidebarHover(true);
            }}
            onMouseLeave={() => {
              if (isMobile || sidebarPinned) return;
              if (sidebarHoverLeaveTimer.current != null) {
                window.clearTimeout(sidebarHoverLeaveTimer.current);
              }
              sidebarHoverLeaveTimer.current = window.setTimeout(() => {
                setSidebarHover(false);
                sidebarHoverLeaveTimer.current = null;
              }, 180);
            }}
          >
            <div
              className="flex h-16 w-full shrink-0 items-center overflow-hidden border-b"
              style={{
                backgroundColor: isStudioGlass ? brandSemantic.topBarBand : studioTopBarBlue,
                borderBottomColor: topBarDivider,
              }}
            >
              {/* Logo stays left-anchored; collapsed rail clips the wordmark. */}
              <BrandLogo
                brand={brand}
                accentHex={brandAccent.hex}
                variant={isStudioGlass ? "blue" : "yellow"}
                className="ml-3 h-10 w-[13.5rem] max-w-none shrink-0 object-contain object-left"
              />
            </div>

            {/* Nav (scrolls above sticky bottom chrome / task progress) */}
            <nav className="min-h-0 flex-1 space-y-1.5 overflow-x-hidden overflow-y-auto font-brand-label pt-4 pb-6">
              {(() => {
                // Icon gutter = collapsed button content width (aside 64px - 8px margins),
                // so icons stay put while the rail width animates.
                const navItemBase =
                  "nav-item flex items-center w-full gap-0 py-3 font-brand-label text-[16px] uppercase tracking-widest transition-colors duration-200";
                const navInactiveClass =
                  `${navItemBase} group ` +
                  (isStudioGlass
                    ? "text-slate-400 hover:text-slate-100 hover:bg-[color:var(--brand-nav-hover)]"
                    : "text-slate-600 hover:text-slate-900 hover:bg-[color:var(--brand-nav-hover)]");
                const navActiveClass = `${navItemBase} nav-sel-pill`;
                const librarySectionActive = isActive("/library");
                const moviesSubActive =
                  location.pathname === LIBRARY_MOVIES_PATH ||
                  location.pathname === `${LIBRARY_MOVIES_PATH}/` ||
                  location.pathname.startsWith("/library/movie/");
                const tvSubActive =
                  location.pathname === LIBRARY_TV_PATH || location.pathname.startsWith("/library/series/");
                // Fixed row height + same icon gutter in both rail states.
                const subBase =
                  "mx-2 flex h-8 w-[calc(100%-1rem)] items-center gap-0 rounded-md text-left text-[13px] font-headline uppercase tracking-wider transition-colors ";
                const subActiveClass = isStudioGlass
                  ? "bg-[#1e2430] text-slate-100"
                  : "bg-[color:var(--brand-fg)] text-[color:var(--brand-accent)]";
                const subInactiveClass = isStudioGlass
                  ? "text-slate-400 hover:bg-[#1e2430]/50 hover:text-slate-200"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900";
                const subWrapClass = "mt-1 space-y-0.5";
                const navIcon = (name: string) => (
                  <span className="flex h-6 w-12 shrink-0 items-center justify-center">
                    <span className="material-symbols-outlined">{name}</span>
                  </span>
                );
                const subIcon = (name: string) => (
                  <span className="flex h-6 w-12 shrink-0 items-center justify-center">
                    <span className="material-symbols-outlined" style={{ fontSize: 14 }}>
                      {name}
                    </span>
                  </span>
                );
                const navLabel = (text: ReactNode) => (
                  <span
                    className={`min-w-0 overflow-hidden whitespace-nowrap transition-[opacity,max-width] duration-200 ease-out ${
                      sidebarExpanded ? "max-w-[12rem] opacity-100" : "max-w-0 opacity-0"
                    }`}
                  >
                    {text}
                  </span>
                );
                const subLabel = (text: string) => (
                  <span
                    className={`min-w-0 overflow-hidden whitespace-nowrap leading-none transition-[opacity,max-width] duration-200 ease-out ${
                      sidebarExpanded ? "max-w-[12rem] opacity-100" : "max-w-0 opacity-0"
                    }`}
                  >
                    {text}
                  </span>
                );

                return (
                  <>
                    {librarySectionActive ? (
                      <button
                        type="button"
                        onClick={() => tryNavigate(LIBRARY_MOVIES_PATH)}
                        className={navActiveClass}
                        title="Library"
                      >
                        {navIcon("movie_filter")}
                        {navLabel("Library")}
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => tryNavigate(LIBRARY_MOVIES_PATH)}
                        className={navInactiveClass}
                        title="Library"
                      >
                        {navIcon("movie_filter")}
                        {navLabel("Library")}
                      </button>
                    )}
                    {currentTab === "library" ? (
                      <div className={subWrapClass}>
                        <button
                          type="button"
                          onClick={() => tryNavigate(LIBRARY_MOVIES_PATH)}
                          className={subBase + (moviesSubActive ? subActiveClass : subInactiveClass)}
                          title={LIBRARY_SHELF_LABEL_MOVIES}
                        >
                          {subIcon("movie")}
                          {subLabel(LIBRARY_SHELF_LABEL_MOVIES)}
                        </button>
                        <button
                          type="button"
                          onClick={() => tryNavigate(LIBRARY_TV_PATH)}
                          className={subBase + (tvSubActive ? subActiveClass : subInactiveClass)}
                          title={LIBRARY_SHELF_LABEL_TV}
                        >
                          {subIcon("tv_gen")}
                          {subLabel(LIBRARY_SHELF_LABEL_TV)}
                        </button>
                      </div>
                    ) : null}

                    {isActive("/activity") ? (
                      <button
                        type="button"
                        onClick={() => tryNavigate(ACTIVITY_DEFAULT_PATH)}
                        className={navActiveClass}
                        title="Activity"
                      >
                        {navIcon("analytics")}
                        {navLabel("Activity")}
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => tryNavigate(ACTIVITY_DEFAULT_PATH)}
                        className={navInactiveClass}
                        title="Activity"
                      >
                        {navIcon("analytics")}
                        {navLabel("Activity")}
                      </button>
                    )}
                    {currentTab === "activity" ? (
                      <div className={subWrapClass}>
                        {(
                          [
                            { label: "Placeholders", path: ACTIVITY_PLACEHOLDERS_PATH, icon: "history" },
                            { label: "Watchlist", path: ACTIVITY_WATCHLIST_PATH, icon: "playlist_add_check" },
                            { label: "Tasks", path: ACTIVITY_TASKS_PATH, icon: "schedule" },
                          ] as const
                        ).map(({ label, path, icon }) => {
                          const isSubActive =
                            location.pathname === path || location.pathname.startsWith(`${path}/`);
                          return (
                            <button
                              key={path}
                              type="button"
                              onClick={() => tryNavigate(path)}
                              className={subBase + (isSubActive ? subActiveClass : subInactiveClass)}
                              title={label}
                            >
                              {subIcon(icon)}
                              {subLabel(label)}
                            </button>
                          );
                        })}
                      </div>
                    ) : null}

                    {[
                      { icon: "video_library", label: "Collections", path: "/collections", beta: false },
                      { icon: "image", label: "Posters", path: POSTERS_PATH, beta: false },
                      { icon: "calendar_month", label: "Calendar", path: "/calendar", beta: false },
                      { icon: "terminal", label: "Logs", path: "/logs", beta: false },
                      { icon: "settings", label: "Settings", path: "/settings", beta: false },
                    ].map(({ icon, label, path, beta }) => {
                      const settingsFail =
                        path === "/settings" &&
                        (Boolean(integrationsStatus?.settings_has_failure) ||
                          arrInstancesHaveMissingApiKey(fieldValues));
                      const navTarget =
                        path === "/settings"
                          ? firstSettingsPath
                          : path === "/collections"
                            ? COLLECTIONS_RECIPES_PATH
                            : path;
                      const navButton = isActive(path) ? (
                        <button
                          key={path}
                          type="button"
                          onClick={() => tryNavigate(navTarget)}
                          className={navActiveClass + (!sidebarExpanded ? " relative" : "")}
                          title={label}
                        >
                          {navIcon(icon)}
                          {navLabel(
                            <span className="flex items-center gap-1.5">
                              <span>{label}</span>
                              {settingsFail ? (
                                <IntegrationFailureBadge
                                  title={
                                    arrInstancesHaveMissingApiKey(fieldValues)
                                      ? "ARR API key missing"
                                      : "Media or ARR connection problem"
                                  }
                                />
                              ) : null}
                              {beta ? (
                                <span className="shrink-0 px-1.5 py-0.5 rounded text-[10px] font-bold font-headline uppercase bg-orange-600/30 text-orange-300">
                                  Beta
                                </span>
                              ) : null}
                            </span>,
                          )}
                          {!sidebarExpanded && settingsFail ? (
                            <span className="absolute right-1 top-1">
                              <IntegrationFailureBadge
                                size="sm"
                                title={
                                  arrInstancesHaveMissingApiKey(fieldValues)
                                    ? "ARR API key missing"
                                    : "Media or ARR connection problem"
                                }
                              />
                            </span>
                          ) : null}
                        </button>
                      ) : (
                        <button
                          key={path}
                          type="button"
                          onClick={() => tryNavigate(navTarget)}
                          className={navInactiveClass + (!sidebarExpanded ? " relative" : "")}
                          title={label}
                        >
                          {navIcon(icon)}
                          {navLabel(
                            <span className="flex items-center gap-1.5">
                              <span>{label}</span>
                              {settingsFail ? (
                                <IntegrationFailureBadge
                                  title={
                                    arrInstancesHaveMissingApiKey(fieldValues)
                                      ? "ARR API key missing"
                                      : "Media or ARR connection problem"
                                  }
                                />
                              ) : null}
                              {beta ? (
                                <span className="shrink-0 px-1.5 py-0.5 rounded text-[10px] font-bold font-headline uppercase bg-orange-600/30 text-orange-300">
                                  Beta
                                </span>
                              ) : null}
                            </span>,
                          )}
                          {!sidebarExpanded && settingsFail ? (
                            <span className="absolute right-1 top-1">
                              <IntegrationFailureBadge
                                size="sm"
                                title={
                                  arrInstancesHaveMissingApiKey(fieldValues)
                                    ? "ARR API key missing"
                                    : "Media or ARR connection problem"
                                }
                              />
                            </span>
                          ) : null}
                        </button>
                      );
                      return <Fragment key={path}>{navButton}</Fragment>;
                    })}
                  </>
                );
              })()}
              {currentTab === "settings" && settingsSectionNames.length ? (
                <div className="mt-1 space-y-0.5">
                  {settingsSectionNames.map((name) => {
                    const subPath = `/settings/${SETTINGS_SECTION_SLUGS[name] ?? ""}`;
                    const isSubActive = location.pathname === subPath;
                    const sectionFail =
                      (name === "Media Integrations" && Boolean(integrationsStatus?.media_has_failure)) ||
                      (name === "ARR Integrations" &&
                        (Boolean(integrationsStatus?.arr_has_failure) ||
                          arrInstancesHaveMissingApiKey(fieldValues)));
                    const settingsSubBase =
                      "relative mx-2 flex h-8 w-[calc(100%-1rem)] items-center gap-0 rounded-md text-left text-[13px] font-headline uppercase tracking-wide transition-colors ";
                    const subActiveClass = isStudioGlass
                      ? "bg-[#1e2430] text-slate-100"
                      : "bg-[color:var(--brand-fg)] text-[color:var(--brand-accent)]";
                    const subInactiveClass = isStudioGlass
                      ? "text-slate-400 hover:bg-[#1e2430]/50 hover:text-slate-200"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900";
                    return (
                      <button
                        key={name}
                        type="button"
                        onClick={() => tryNavigate(subPath)}
                        className={`${settingsSubBase}${isSubActive ? subActiveClass : subInactiveClass}`}
                        title={name}
                      >
                        <span className="flex h-6 w-12 shrink-0 items-center justify-center">
                          <span className="material-symbols-outlined" style={{ fontSize: 14 }}>
                            {SETTINGS_SECTION_ICONS[name] || "settings"}
                          </span>
                        </span>
                        <span
                          className={`min-w-0 overflow-hidden whitespace-nowrap leading-none transition-[opacity,max-width] duration-200 ease-out ${
                            sidebarExpanded ? "max-w-[12rem] flex-1 opacity-100" : "max-w-0 opacity-0"
                          }`}
                        >
                          {name}
                        </span>
                        {sectionFail ? (
                          sidebarExpanded ? (
                            <IntegrationFailureBadge
                              size="sm"
                              title={
                                name === "Media Integrations"
                                  ? "Media connection problem"
                                  : arrInstancesHaveMissingApiKey(fieldValues)
                                    ? "ARR API key missing"
                                    : "ARR connection problem"
                              }
                            />
                          ) : (
                            <span className="absolute right-0.5 top-0.5">
                              <IntegrationFailureBadge
                                size="sm"
                                title={
                                  name === "Media Integrations"
                                    ? "Media connection problem"
                                    : arrInstancesHaveMissingApiKey(fieldValues)
                                      ? "ARR API key missing"
                                      : "ARR connection problem"
                                }
                              />
                            </span>
                          )
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              ) : null}
            </nav>

            <div className="mt-auto w-full shrink-0">
              <TaskStatusPillPrototype
                isStudioGlass={isStudioGlass}
                themeMode={themeMode}
                accentHex={brandAccent.hex}
                compact={!sidebarExpanded}
                pill={scheduledTaskSidebarPill}
                onStopRun={async (runId) => {
                  setTaskRunError(null);
                  try {
                    await postTaskAbandon({ runId, reason: "stopped_by_user" });
                    void refreshWorkingLive();
                  } catch (e) {
                    setTaskRunError(e instanceof Error ? e.message : "Failed to stop task");
                    throw e;
                  }
                }}
              />
              <LibraryReconcileSidebarFooter
                isStudioGlass={isStudioGlass}
                compact={!sidebarExpanded}
                yieldToTaskLive={scheduledTaskSidebarPill.isVisible}
              />
              {sidebarExpanded ? (
                <>
                  <LastPlaybackSidebarFooter
                    isStudioGlass={isStudioGlass}
                    summary={integrationsStatus?.last_playback}
                    statusLoaded={integrationsStatus != null}
                    ageTick={dashboardAgeTick}
                  />
                  <div className="mx-4 mb-3 flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setSidebarPinned((prev) => {
                          const next = !prev;
                          if (next) {
                            setSidebarHover(false);
                          } else {
                            // Stay expanded under the cursor; collapse when the pointer leaves.
                            if (sidebarHoverLeaveTimer.current != null) {
                              window.clearTimeout(sidebarHoverLeaveTimer.current);
                              sidebarHoverLeaveTimer.current = null;
                            }
                            setSidebarHover(true);
                          }
                          return next;
                        });
                      }}
                      title={sidebarPinned ? "Collapse sidebar" : "Pin sidebar open"}
                      aria-pressed={sidebarPinned}
                      className={`hidden h-8 w-8 shrink-0 items-center justify-center rounded-full border transition-colors md:flex ${
                        isStudioGlass
                          ? "border-[#424753]/55 bg-[#1e2430]/80 text-slate-300 hover:border-[#424753]/80 hover:text-white"
                          : "border-[#c5d0de] bg-white/80 text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                        {sidebarPinned ? "keyboard_double_arrow_left" : "keep"}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setMobileNavOpen(false);
                        void openWhatsNewCatalog();
                      }}
                      title="What's new"
                      className={`flex min-w-0 flex-1 items-center justify-center rounded-full border px-3 py-1.5 font-headline text-[12px] uppercase tracking-widest transition-colors ${
                        isStudioGlass
                          ? "border-[#424753]/55 bg-[#1e2430]/80 text-slate-300 hover:border-[#424753]/80 hover:text-white"
                          : "border-[#c5d0de] bg-white/80 text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      v{appVersionLabel || "…"}
                    </button>
                  </div>
                </>
              ) : null}
            </div>
          </aside>
        </div>

        {/* Main area (z-0 so hover-expanded sidebar stays above range thumbs / controls). */}
        <div className="relative z-0 flex-1 flex flex-col min-w-0 overflow-hidden">
          {/* Topbar */}
          <header
            className="relative z-[60] flex h-16 w-full flex-shrink-0 items-center justify-between border-b px-4 py-3 sm:px-6"
            style={{ backgroundImage: studioHeaderBackground, borderBottomColor: topBarDivider }}
          >
            <div className="flex max-w-xl flex-1 items-center gap-2">
              <button
                type="button"
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border outline-none transition-colors md:hidden ${
                  isStudioGlass
                    ? `border-[#2a3444] bg-[#1e2430] text-slate-100 hover:bg-[#252e3a] ${getBrandFocusClass(brand, themeMode)}`
                    : `border-transparent text-slate-900 hover:brightness-[0.97] ${getBrandFocusClass(brand, themeMode)}`
                }`}
                style={!isStudioGlass ? { backgroundColor: brandSemantic.topBarBand } : undefined}
                aria-label={mobileNavOpen ? "Close navigation menu" : "Open navigation menu"}
                aria-expanded={mobileNavOpen}
                aria-controls="placeholdarr-sidebar-nav"
                onClick={() => setMobileNavOpen((open) => !open)}
              >
                <span className="material-symbols-outlined" style={{ fontSize: 22 }}>
                  {mobileNavOpen ? "close" : "menu"}
                </span>
              </button>
              <div
                className="relative w-full max-w-lg"
                onBlur={() => {
                  window.setTimeout(() => setTitleSearchOpen(false), 120);
                }}
              >
                <span className={`material-symbols-outlined absolute left-3 top-1/2 -translate-y-1/2 text-[20px] pointer-events-none ${isStudioGlass ? "text-slate-400" : "text-slate-400"}`}>search</span>
                <input
                  value={titleSearch}
                  onChange={(e) => {
                    setTitleSearch(e.target.value);
                    setTitleSearchIndex(0);
                    setTitleSearchOpen(true);
                  }}
                  onFocus={() => {
                    setTitleSearchOpen(true);
                    ensureLibraryLoaded();
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "ArrowDown") {
                      event.preventDefault();
                      if (titleSearchResults.length > 0) {
                        setTitleSearchOpen(true);
                        setTitleSearchIndex((prev) => (prev + 1) % titleSearchResults.length);
                      }
                    } else if (event.key === "ArrowUp") {
                      event.preventDefault();
                      if (titleSearchResults.length > 0) {
                        setTitleSearchOpen(true);
                        setTitleSearchIndex((prev) => (prev - 1 + titleSearchResults.length) % titleSearchResults.length);
                      }
                    } else if (event.key === "Enter") {
                      const index = titleSearchResults.length ? titleSearchIndex : 0;
                      if (titleSearchResults[index]) {
                        event.preventDefault();
                        selectSearchResult(index);
                      }
                    } else if (event.key === "Escape") {
                      setTitleSearchOpen(false);
                    }
                  }}
                  className={`w-full rounded-lg py-2 pl-10 pr-4 text-[16px] border focus:outline-none placeholder-slate-500 ${isStudioGlass ? `border-[#2a3444] bg-[#1e2430] text-slate-100 ${getBrandFocusClass(brand, themeMode)}` : `bg-white text-slate-900 border-[#cddbeb] ${getBrandFocusClass(brand, themeMode)}`}`}
                  placeholder="Search titles, series, and movies..."
                />
                {titleSearchOpen && titleSearch.trim() ? (
                  <div className={`absolute top-[calc(100%+0.5rem)] left-0 right-0 overflow-hidden rounded-xl border shadow-2xl ${isStudioGlass ? "bg-[#0f1726]/90 border-white/15 backdrop-blur-2xl" : "border-[#cddbeb] bg-white"}`}>
                    {titleSearchResults.length ? (
                      <div className="max-h-96 overflow-y-auto p-2">
                        {titleSearchResults.map((item, index) => (
                          <button
                            key={item.id}
                            type="button"
                            onMouseDown={() => selectSearchResult(index)}
                            className={`flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left transition-colors ${
                              index === titleSearchIndex ? (isStudioGlass ? getBrandSelectionClass(brand, themeMode) : "") : (isStudioGlass ? "hover:bg-[#1e2430]" : "hover:bg-[#f2f7ff]")
                            }`}
                            style={index === titleSearchIndex && !isStudioGlass ? { backgroundColor: alphaColor(brandAccent.hex, 0.15) } : undefined}
                          >
                            <div className={`flex h-11 w-8 flex-none overflow-hidden rounded-md border ${isStudioGlass ? "bg-[#1e2430] border-[#424753]/30" : "bg-[#eef4fb] border-[#d7e2f0]"}`}>
                              {item.poster_url ? (
                                <img src={item.poster_url} alt="" className="h-full w-full object-cover" />
                              ) : (
                                <div className="flex h-full w-full items-center justify-center text-[12px] font-headline uppercase text-slate-500">
                                  {item.type === "movie" ? "MOV" : "SER"}
                                </div>
                              )}
                            </div>
                            <div className="min-w-0 flex-1">
                              <div className={`truncate text-[16px] font-semibold ${isStudioGlass ? "text-white" : "text-slate-900"}`}>{item.title}</div>
                              <div className={`mt-0.5 flex items-center gap-2 text-[13px] ${isStudioGlass ? "text-slate-400" : "text-slate-500"}`}>
                                <span className="font-headline uppercase tracking-wider">{item.type}</span>
                                <span>{item.year || "--"}</span>
                                {item.has_placeholder ? <span className="text-teal-300">Placeholder</span> : null}
                                {item.has_missing ? <span className="text-red-300">Missing</span> : null}
                              </div>
                            </div>
                            <span className="material-symbols-outlined text-slate-500" style={{ fontSize: 16 }}>north_west</span>
                          </button>
                        ))}
                      </div>
                    ) : (
                      <div className="px-4 py-3 text-[16px] text-slate-500">No matching titles found.</div>
                    )}
                  </div>
                ) : null}
              </div>
            </div>
            <div className="flex min-w-0 flex-1 items-center justify-end gap-3 ml-4">
              <div
                className={`hidden min-w-0 truncate text-right text-[12px] font-headline uppercase tracking-widest sm:block ${isStudioGlass ? "text-slate-500" : "text-slate-500"}`}
                title="Dashboard poll status (slower when the tab is in the background)"
                aria-live="polite"
              >
                {dashboardRefreshing ? (
                  <span className="inline-flex items-center gap-1.5">
                    <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full" style={{ backgroundColor: brandAccent.hex }} />
                    Syncing
                  </span>
                ) : lastDashboardSuccessAt != null ? (
                  <span>
                    Live ·{" "}
                    {(() => {
                      void dashboardAgeTick;
                      return formatDashboardDataAge(Date.now() - lastDashboardSuccessAt);
                    })()}
                  </span>
                ) : null}
              </div>
              <button
                type="button"
                onClick={() => setThemeMode((m) => (m === "dark" ? "light" : "dark"))}
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border outline-none transition-colors ${isStudioGlass ? `border-[#2a3444] bg-[#1e2430] text-amber-200/95 hover:bg-[#252e3a] ${getBrandFocusClass(brand, themeMode)}` : `border-transparent text-slate-900 hover:brightness-[0.97] ${getBrandFocusClass(brand, themeMode)}`}`}
                style={!isStudioGlass ? { backgroundColor: brandSemantic.topBarBand } : undefined}
                aria-label={themeMode === "dark" ? "Switch to light mode" : "Switch to dark mode"}
                title={themeMode === "dark" ? "Light mode" : "Dark mode"}
              >
                <span className="material-symbols-outlined" style={{ fontSize: 22 }}>
                  {themeMode === "dark" ? "light_mode" : "dark_mode"}
                </span>
              </button>
            </div>
          </header>

          {/* Setup banner */}
          {!setupStatus?.setup_complete && !showReconnectPanel ? (
            <div className="border-b border-l-4 px-6 py-3 text-[16px]"
              style={{
                backgroundColor: alphaColor(brandSemantic.accent2, isStudioGlass ? 0.14 : 0.1),
                borderColor: alphaColor(brandSemantic.accent, isStudioGlass ? 0.38 : 0.28),
                borderLeftColor: brandSemantic.accent,
                color: isStudioGlass ? brandSemantic.fg : brandSemantic.fgMuted,
              }}
            >
              Onboarding required. Complete the setup wizard to unlock the full dashboard flow.
            </div>
          ) : null}

          {/* Startup source-of-truth sync still running (workers gated); API is up — not the same as “Reconnecting”. */}
          {setupStatus?.setup_complete &&
          setupStatus.startup_sync_complete === false &&
          !showReconnectPanel ? (
            <div
              className="border-b border-l-4 px-6 py-3 text-[15px]"
              style={{
                backgroundColor: alphaColor(brandSemantic.accent2, isStudioGlass ? 0.1 : 0.08),
                borderColor: alphaColor(brandSemantic.accent, isStudioGlass ? 0.28 : 0.2),
                borderLeftColor: brandAccent.hex,
                color: isStudioGlass ? brandSemantic.fgMuted : brandSemantic.fgMuted,
              }}
            >
              Initial ARR/library sync is still running. Background jobs stay paused until it finishes; refresh activity
              after you see &quot;Startup source-of-truth completed&quot; in logs.
            </div>
          ) : null}

          {/* Content — Settings owns its own scroll so the Save header can stay pinned */}
          <main
            ref={(el) => { contentScrollRef.current = el; }}
            className={`min-h-0 min-w-0 flex-1 ${
              currentTab === "settings" ||
              (currentTab === "posters" && /^\/posters\/language(?:\/|$)/.test(location.pathname))
                ? "flex flex-col overflow-hidden p-0"
                : currentTab === "posters"
                  ? "flex flex-col overflow-auto p-0"
                : currentTab === "activity" && activitySubPage === "watchlist"
                  ? "flex flex-col overflow-hidden p-6"
                  : "overflow-auto p-6"
            } ${isStudioGlass ? "bg-transparent" : ""}`}
            style={!isStudioGlass ? { backgroundColor: studioLightChrome.main } : undefined}
          >
            {showReconnectPanel ? (
              <section
                className={`rounded-xl border p-8 md:p-12 ${
                  isStudioGlass
                    ? "border-cyan-500/30 bg-[#0f1520]/80 text-slate-100"
                    : "border-cyan-200 bg-cyan-50 text-slate-900"
                }`}
              >
                <div className="flex min-h-[360px] flex-col items-center justify-center text-center">
                  <div className="relative mb-6 h-16 w-16">
                    <div
                      className={`absolute inset-0 rounded-full border-2 ${
                        isStudioGlass ? "border-cyan-400/30" : "border-cyan-400/40"
                      }`}
                    />
                    <div
                      className={`absolute inset-0 rounded-full border-2 border-t-transparent animate-spin ${
                        isStudioGlass ? "border-cyan-300" : "border-cyan-600"
                      }`}
                    />
                  </div>
                  <h2 className="text-[22px] font-semibold md:text-[26px]">Reconnecting to Placeholdarr</h2>
                  <p className={`mt-3 max-w-2xl text-[16px] md:text-[18px] ${isStudioGlass ? "text-slate-300" : "text-slate-700"}`}>
                    Live dashboard data is temporarily unavailable. We are automatically retrying the API connection.
                  </p>
                  <div className="mt-6 flex items-center gap-2">
                    <span className={`inline-block h-2.5 w-2.5 rounded-full animate-pulse ${isStudioGlass ? "bg-cyan-300" : "bg-cyan-600"}`} />
                    <span className={`inline-block h-2.5 w-2.5 rounded-full animate-pulse [animation-delay:150ms] ${isStudioGlass ? "bg-cyan-300/80" : "bg-cyan-600/80"}`} />
                    <span className={`inline-block h-2.5 w-2.5 rounded-full animate-pulse [animation-delay:300ms] ${isStudioGlass ? "bg-cyan-300/60" : "bg-cyan-600/60"}`} />
                  </div>
                  <p className={`mt-6 text-[14px] ${isStudioGlass ? "text-slate-400" : "text-slate-500"}`}>
                    This panel will close automatically once the connection is restored.
                  </p>
                </div>
              </section>
            ) : (
              renderTabBody()
            )}
          </main>

          {errorMessage && !showReconnectPanel ? (
            <div
              className={`mx-6 mb-4 rounded-lg border p-3 text-[16px] ${
                isStudioGlass
                  ? "border-red-500/40 bg-red-900/30 text-red-300"
                  : "border-red-200 bg-red-50 text-red-800"
              }`}
            >
              {errorMessage}
            </div>
          ) : null}
        </div>

        <Routes>
          <Route
            path="/"
            element={
              homeRedirectPath ? (
                <Navigate to={homeRedirectPath} replace />
              ) : (
                <SetupBootShell
                  setupShellClass={`brand-theme-scope theme-${themeMode} layout-${brand}-${themeMode} min-h-screen flex items-center justify-center font-brand-body text-[16px] font-headline tracking-wide ${themeMode === "light" ? "text-slate-700" : "text-slate-300"}`}
                  surfaceStyle={setupLoadingShellStyle}
                  brand={brand}
                  accentHex={brandAccent.hex}
                  appLabel={brandMeta.label}
                  errorMessage={errorMessage}
                  statusMessage="Loading…"
                />
              )
            }
          />
          <Route path="*" element={null} />
        </Routes>

        {leaveConfirm ? (
          <ConfirmModal
            title={leaveConfirm.kind === "recipe" ? "Leave without saving?" : "Unsaved settings"}
            message={
              leaveConfirm.kind === "recipe"
                ? "You have an unsaved collection recipe. If you leave now, this draft will be lost."
                : "You have unsaved settings changes. Leave this section without saving?"
            }
            confirmLabel="Leave"
            cancelLabel="Stay"
            accentHex={brandAccent.hex}
            themeMode={themeMode}
            onCancel={() => setLeaveConfirm(null)}
            onConfirm={() => {
              const path = leaveConfirm.path;
              const kind = leaveConfirm.kind;
              setLeaveConfirm(null);
              if (kind === "recipe") {
                setCollectionsDraftDirty(false);
                if ((path.replace(/\/$/, "") || "/") === COLLECTIONS_RECIPES_PATH) {
                  setCollectionsExitToken((n) => n + 1);
                }
              } else {
                // Discard draft field values back to the last saved baseline so
                // returning to Settings does not keep removals/edits that were never saved.
                setFieldValues(baselineValues);
                setStatusMessagesMeta({ dirty: false, hasValidationErrors: false });
              }
              navigate(path);
            }}
          />
        ) : null}

        <TaskRunConfirmModals
          modal={taskRunModal}
          pending={taskRunPending}
          error={taskRunError}
          brand={brand}
          themeMode={themeMode}
          onClose={() => {
            if (!taskRunPending) setTaskRunModal(null);
          }}
          onConfirmFull={async () => {
            setTaskRunPending(true);
            setTaskRunError(null);
            try {
              await postTaskRun("full_sync");
              setTaskRunModal(null);
              invalidateLibraryAfterCatalogChange();
              void refreshWorkingLive();
            } catch (e) {
              setTaskRunError(e instanceof Error ? e.message : "Failed to start task");
            } finally {
              setTaskRunPending(false);
            }
          }}
          onConfirmLite={async () => {
            setTaskRunPending(true);
            setTaskRunError(null);
            try {
              await postTaskRun("lite_sync");
              setTaskRunModal(null);
              invalidateLibraryAfterCatalogChange();
              void refreshWorkingLive();
            } catch (e) {
              setTaskRunError(e instanceof Error ? e.message : "Failed to start task");
            } finally {
              setTaskRunPending(false);
            }
          }}
          onConfirmCalendar={async () => {
            setTaskRunPending(true);
            setTaskRunError(null);
            try {
              await postTaskRun("calendar_sync");
              setTaskRunModal(null);
              invalidateLibraryAfterCatalogChange();
              void refreshWorkingLive();
            } catch (e) {
              setTaskRunError(e instanceof Error ? e.message : "Failed to start task");
            } finally {
              setTaskRunPending(false);
            }
          }}
        />

        {nfoBackfillScopeModal ? (
          <NfoBackfillApplyScopeModal
            placeholderCount={nfoBackfillScopeModal.placeholderCount}
            alreadyPending={nfoBackfillScopeModal.pending}
            saving={false}
            title={nfoBackfillScopeModal.title}
            description={nfoBackfillScopeModal.description}
            countMedia={nfoBackfillScopeModal.countMedia}
            onCancel={() => {
              nfoBackfillScopeModal.reject(Object.assign(new Error("cancelled"), { code: "MESSAGES_SAVE_CANCELLED" }));
            }}
            onConfirm={(scope) => nfoBackfillScopeModal.resolve(scope)}
            brand={brand}
            themeMode={themeMode}
          />
        ) : null}

        {whatsNewNotices.length > 0 ? (
          <div className="fixed inset-0 z-[90] flex items-center justify-center bg-[#0f1419]/85 backdrop-blur-sm p-6">
            <div className="w-full max-w-2xl max-h-[min(90vh,720px)] flex flex-col overflow-hidden rounded-2xl border border-[#424753]/40 bg-[#171c22] shadow-2xl">
              <div className="shrink-0 flex items-center justify-between gap-3 border-b border-[#424753]/40 bg-[#171c22] px-6 py-4">
                <p className="text-[13px] font-headline uppercase tracking-widest text-slate-400">What&apos;s new</p>
                <button
                  type="button"
                  disabled={whatsNewBusy}
                  className={`px-4 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS} disabled:opacity-50`}
                  style={accentFilledStyle(brandAccent.hex)}
                  onClick={() => {
                    void acknowledgeWhatsNew();
                  }}
                >
                  Got it
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5 space-y-6">
                {groupWhatsNewByVersion(whatsNewNotices).map((group) => (
                  <section key={group.version} className="space-y-4">
                    <h2 className="text-[13px] font-headline uppercase tracking-widest text-slate-400 border-b border-[#424753]/35 pb-2">
                      {group.version}
                    </h2>
                    <div className="space-y-5">
                      {group.notices.map((notice) => (
                        <div key={notice.id} className="space-y-2">
                          <h3 className="text-[20px] font-headline font-bold text-white">{notice.title}</h3>
                          {notice.callout ? (
                            <div className="rounded-lg border border-amber-400/45 bg-amber-400/10 px-3 py-2 text-[15px] font-semibold text-amber-100 leading-relaxed">
                              {notice.callout_path ? (
                                <button
                                  type="button"
                                  disabled={whatsNewBusy}
                                  className="text-left font-semibold text-amber-100 underline decoration-amber-200/70 underline-offset-4 hover:text-white disabled:opacity-50"
                                  onClick={() => {
                                    void acknowledgeWhatsNew(notice.callout_path as string);
                                  }}
                                >
                                  {notice.callout}
                                </button>
                              ) : (
                                notice.callout
                              )}
                            </div>
                          ) : null}
                          <WhatsNewNoticeBody body={notice.body} />
                          {whatsNewNoticeCtas(notice).length ? (
                            <div className="flex flex-wrap gap-x-4 gap-y-2 pt-1">
                              {whatsNewNoticeCtas(notice).map((cta, idx) => (
                                <button
                                  key={`${notice.id}-${cta.path}`}
                                  type="button"
                                  disabled={whatsNewBusy}
                                  className={
                                    idx === 0 && notice.callout
                                      ? "text-[14px] font-headline uppercase tracking-wider text-amber-200 underline decoration-amber-300/70 underline-offset-4 hover:text-white disabled:opacity-50"
                                      : "text-[14px] font-headline uppercase tracking-wider text-slate-200 underline decoration-slate-500 underline-offset-4 hover:text-white disabled:opacity-50"
                                  }
                                  onClick={() => {
                                    void acknowledgeWhatsNew(cta.path);
                                  }}
                                >
                                  {cta.label}
                                </button>
                              ))}
                            </div>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </LibraryReconcileProvider>
  );
}

function TaskRunConfirmModals(props: {
  modal: null | "full" | "lite" | "calendar";
  pending: boolean;
  error: string | null;
  brand: Brand;
  themeMode: ThemeMode;
  onClose: () => void;
  onConfirmFull: () => void;
  onConfirmLite: () => void;
  onConfirmCalendar: () => void;
}) {
  if (!props.modal) return null;
  const accent = getBrandAccent(props.brand, props.themeMode);
  const title =
    props.modal === "full"
      ? "Run full ARR sync now?"
      : props.modal === "calendar"
        ? "Run calendar sync now?"
        : "Run lite sync now?";
  const body =
    props.modal === "full" ? (
      <p className="ui-field-description mt-2 leading-relaxed">
        Full sync pulls complete Radarr and Sonarr catalogs into Placeholdarr, then runs filesystem scan, placeholder
        reconciliation, determination, materialization, and calendar status updates. Large libraries can take a long
        time and use significant CPU, disk I/O, and ARR API quota.
      </p>
    ) : props.modal === "calendar" ? (
      <p className="ui-field-description mt-2 leading-relaxed">
        Calendar sync refreshes release dates from ARR, updates Coming Soon / countdown placeholder status, and rebakes
        Coming Soon / New Ep. posters when their stamped date label is stale (including day rollover). It does not pull
        full Arr catalogs.
      </p>
    ) : (
      <p className="ui-field-description mt-2 leading-relaxed">
        Lite sync checks ARR for catalog changes (targeted sync only), then updates placeholders for changed titles. It
        does not run calendar date refresh; use Calendar sync for Coming Soon status.
      </p>
    );
  const confirmLabel =
    props.modal === "full" ? "Run full sync" : props.modal === "calendar" ? "Run calendar sync" : "Run lite sync";
  const onConfirm =
    props.modal === "full"
      ? props.onConfirmFull
      : props.modal === "calendar"
        ? props.onConfirmCalendar
        : props.onConfirmLite;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !props.pending) props.onClose();
      }}
    >
      <div className={`w-full max-w-xl ${UI_SECTION_FRAME_CLASS} bg-[#171c22] flex flex-col overflow-hidden`}>
        <div className="px-5 py-4 border-b border-[#424753]/30">
          <h3 className="text-[18px] font-bold text-white font-headline">{title}</h3>
          {body}
          {props.error ? <p className="text-[13px] text-red-400 mt-2">{props.error}</p> : null}
        </div>
        <div className="px-5 py-4 flex flex-wrap justify-end gap-3 border-t border-[#424753]/30">
          <button
            type="button"
            disabled={props.pending}
            onClick={props.onClose}
            className="text-[14px] font-headline uppercase tracking-wider text-slate-400 hover:text-slate-200 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={props.pending}
            onClick={onConfirm}
            className={`px-4 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS} disabled:opacity-50`}
            style={accentFilledStyle(accent.hex)}
          >
            {props.pending ? "Starting…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

function CalendarPanel(props: {
  payload: CalendarResponse | null;
  month: string;
  summary: { movieCount: number; episodeCount: number; inWindowCount: number };
  filters: CalendarFilters;
  selectedItem: CalendarDay["items"][number] | null;
  spotlight: MovieDetailResponse | SeriesDetailResponse | null;
  spotlightOpen: boolean;
  spotlightLoading: boolean;
  brand: Brand; themeMode: ThemeMode;
  onMonthChange: (month: string) => void;
  onSelectItem: (itemId: string) => void;
  onOpenSpotlightDetail: (item: CalendarDay["items"][number]) => void;
  onToggleSpotlight: (open: boolean) => void;
  onToggleFilter: (group: "mediaTypes" | "releaseTypes", key: string) => void;
}) {
  const payload = props.payload;
  const accent = getBrandAccent(props.brand, props.themeMode);

  const calendarGridRef = useRef<HTMLDivElement>(null);
  const overlayContainerRef = useRef<HTMLDivElement>(null);
  const releaseMenuRef = useRef<HTMLDivElement>(null);
  const [overlayOpen, setOverlayOpen] = useState(false);
  const [overlayExpanded, setOverlayExpanded] = useState(false);
  const [overlayAnchor, setOverlayAnchor] = useState({ x: 0, y: 0 });
  const [overlayPosition, setOverlayPosition] = useState({ top: 12, left: 12, width: 680 });
  const [releaseMenuOpen, setReleaseMenuOpen] = useState(false);
  const [calendarSpotlightExpandedEpisodeIds, setCalendarSpotlightExpandedEpisodeIds] = useState<number[]>([]);

  function calculateOverlayPosition(anchorX: number, anchorY: number) {
    const container = overlayContainerRef.current;
    if (!container) {
      return { top: 12, left: 12, width: 680 };
    }
    const rect = container.getBoundingClientRect();
    const maxWidth = Math.max(320, Math.min(760, rect.width - 24));
    const estimatedHeight = Math.min(Math.max(420, rect.height * 0.72), 620);

    let left = anchorX + 18;
    if (left + maxWidth > rect.width - 12) {
      left = anchorX - maxWidth - 18;
    }
    left = Math.max(12, Math.min(left, rect.width - maxWidth - 12));

    let top = anchorY - estimatedHeight * 0.35;
    top = Math.max(12, Math.min(top, rect.height - estimatedHeight - 12));

    return { top, left, width: maxWidth };
  }

  useEffect(() => {
    if (!overlayOpen || !props.selectedItem) {
      return;
    }
    setOverlayPosition(calculateOverlayPosition(overlayAnchor.x, overlayAnchor.y));
    setOverlayExpanded(false);
    // Wait for selected-item render so the card animates from click origin reliably.
    requestAnimationFrame(() => requestAnimationFrame(() => setOverlayExpanded(true)));
  }, [overlayOpen, props.selectedItem?.id, overlayAnchor.x, overlayAnchor.y]);

  useEffect(() => {
    if (!overlayOpen) {
      return;
    }
    const onResize = () => {
      setOverlayPosition(calculateOverlayPosition(overlayAnchor.x, overlayAnchor.y));
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [overlayOpen, overlayAnchor.x, overlayAnchor.y]);

  useEffect(() => {
    if (!releaseMenuOpen) {
      return;
    }
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (releaseMenuRef.current && target && !releaseMenuRef.current.contains(target)) {
        setReleaseMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [releaseMenuOpen]);

  const calendarSpotlightEpisodeIds = useMemo(() => {
    if (!props.selectedItem || props.selectedItem.media_type !== "episode") return [] as number[];
    const grouped = props.selectedItem.group_episode_ids;
    if (grouped && grouped.length) return [...grouped];
    return [props.selectedItem.item_id];
  }, [props.selectedItem]);

  useEffect(() => {
    const item = props.selectedItem;
    if (!item || item.media_type !== "episode") {
      setCalendarSpotlightExpandedEpisodeIds([]);
      return;
    }
    const grouped = item.group_episode_ids;
    const ids = grouped && grouped.length ? [...grouped] : [item.item_id];
    setCalendarSpotlightExpandedEpisodeIds(ids.length === 1 ? ids : []);
  }, [props.selectedItem?.id]);

  function handleLocalSelectItem(itemId: string, e: React.MouseEvent) {
    const container = overlayContainerRef.current;
    if (container) {
      const containerRect = container.getBoundingClientRect();
      const targetRect = (e.currentTarget as HTMLElement).getBoundingClientRect();
      const anchorX = targetRect.left - containerRect.left + targetRect.width / 2;
      const anchorY = targetRect.top - containerRect.top + targetRect.height / 2;
      setOverlayAnchor({ x: anchorX, y: anchorY });
      setOverlayPosition(calculateOverlayPosition(anchorX, anchorY));
    }
    setOverlayExpanded(false);
    setOverlayOpen(true);
    props.onSelectItem(itemId);
  }

  function closeOverlay() {
    setOverlayExpanded(false);
    setTimeout(() => setOverlayOpen(false), 320);
  }

  function shiftMonth(delta: number) {
    const [y, m] = (payload?.month || props.month).split("-").map(Number);
    const d = new Date(y, m - 1 + delta, 1);
    props.onMonthChange(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`);
  }

  if (!payload) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="flex items-center gap-3 text-slate-400">
          <div className="w-2 h-2 rounded-full animate-pulse" style={{ backgroundColor: accent.hex }} />
          <span className="text-[16px] font-headline uppercase tracking-widest">Loading calendar...</span>
        </div>
      </div>
    );
  }

  const spotlightImage = props.spotlight
    ? (props.spotlight.backdrop_url || props.spotlight.poster_url)
    : null;

  const spotlightSeries = props.spotlight && "seasons" in props.spotlight ? (props.spotlight as SeriesDetailResponse) : null;
  const spotlightMovie = props.spotlight && !("seasons" in props.spotlight) ? (props.spotlight as MovieDetailResponse) : null;

  const spotlightDescription = (() => {
    if (props.spotlightLoading) return "Loading metadata...";
    if (!props.selectedItem) return "Select a release on the calendar to inspect it here.";
    if (props.selectedItem.media_type === "episode") {
      const text = spotlightSeries?.overview?.trim();
      return text || "No series synopsis available.";
    }
    const movieText = spotlightMovie?.overview?.trim();
    return movieText || props.selectedItem.reason || "Select a release on the calendar to inspect it here.";
  })();

  const spotlightArrLinks: { label: string; url: string }[] = (() => {
    const sp = props.spotlight;
    if (sp && Array.isArray(sp.arr_instance_links) && sp.arr_instance_links.length) {
      return sp.arr_instance_links.map((x) => ({ label: x.label, url: x.url }));
    }
    const single = sp?.arr_link || props.selectedItem?.arr_link;
    return single ? [{ label: spotlightMovie ? "Radarr" : spotlightSeries ? "Sonarr" : "Open app", url: single }] : [];
  })();
  const spotlightPoster = props.spotlight?.poster_url || null;
  const spotlightMeta = props.selectedItem ? formatCalendarSpotlightMeta(props.selectedItem) : [];
  const heroDateParts = props.selectedItem ? formatCalendarHeroDateParts(props.selectedItem.release_date) : null;
  const calendarSpotlightEpisodeRows =
    props.selectedItem?.media_type === "episode"
      ? collectEpisodesForCalendarDay(spotlightSeries, calendarSpotlightEpisodeIds)
      : [];
  const activeMediaFilters = Object.values(props.filters.mediaTypes).filter(Boolean).length;
  const activeReleaseFilters = Object.values(props.filters.releaseTypes).filter(Boolean).length;
  const totalVisible = props.summary.movieCount + props.summary.episodeCount;

  return (
    <div>
      {/* Header */}
      <div className="flex items-center gap-2 mb-1">
        <div className="w-2 h-2 rounded-full" style={{ backgroundColor: accent.hex }} />
        <span className="text-[12px] font-headline uppercase tracking-widest text-slate-400">Upcoming Releases</span>
      </div>
      <div className="flex justify-between items-center mb-5">
        <h1 className="text-[32px] font-black text-white tracking-tight font-headline">Release Calendar</h1>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => shiftMonth(-1)}
            className="w-8 h-8 flex items-center justify-center bg-[#1e2430] border border-[#424753]/40 rounded-lg text-slate-400 hover:text-white hover:border-slate-400 transition-colors">
            <span className="material-symbols-outlined" style={{ fontSize: 18 }}>chevron_left</span>
          </button>
          <span className="text-[16px] font-bold text-white font-headline px-3 min-w-36 text-center">{payload.month_label}</span>
          <button type="button" onClick={() => shiftMonth(1)}
            className="w-8 h-8 flex items-center justify-center bg-[#1e2430] border border-[#424753]/40 rounded-lg text-slate-400 hover:text-white hover:border-slate-400 transition-colors">
            <span className="material-symbols-outlined" style={{ fontSize: 18 }}>chevron_right</span>
          </button>
          <button type="button" onClick={() => props.onMonthChange(getCurrentMonthToken())}
            className="ml-1 px-3 py-1.5 bg-[#1e2430] border border-[#424753]/40 rounded-lg text-[14px] text-slate-400 hover:text-white font-headline uppercase tracking-wider transition-colors">
            Today
          </button>
        </div>
      </div>

      {/* Filter legend */}
      <div className="flex flex-wrap gap-2 mb-5 p-3 bg-[#171c22] border border-[#424753]/40 rounded-xl">
        <span className="text-[12px] font-headline uppercase tracking-widest text-slate-500 self-center mr-2">Filter by</span>
        {payload.legend.media_types.map(item => {
          const active = props.filters.mediaTypes[item.key] !== false;
          const mediaIcon = item.key === "movie" ? "movie" : "tv";
          return (
            <button key={`media-${item.key}`} type="button" onClick={() => props.onToggleFilter("mediaTypes", item.key)}
              className={`flex items-center gap-1.5 px-3 py-1 rounded-md text-[14px] font-headline uppercase tracking-wider border transition-colors ${active ? "" : "bg-[#252e3a] border-[#424753]/40 text-slate-500 hover:text-slate-300"}`}
              style={active ? { backgroundColor: alphaColor(accent.hex, 0.18), borderColor: alphaColor(accent.hex, 0.45), color: accent.text } : undefined}>
              <span className="material-symbols-outlined" style={{ fontSize: 14 }}>{mediaIcon}</span>
              {item.label}
            </button>
          );
        })}
        <div className="relative" ref={releaseMenuRef}>
          <button
            type="button"
            onClick={() => setReleaseMenuOpen((prev) => !prev)}
            className={`flex items-center gap-1.5 px-3 py-1 rounded-md text-[14px] font-headline uppercase tracking-wider border transition-colors ${releaseMenuOpen ? "bg-teal-600/20 border-teal-500/50 text-teal-300" : "bg-[#252e3a] border-[#424753]/40 text-slate-300 hover:text-white"}`}
          >
            <span className="material-symbols-outlined" style={{ fontSize: 14 }}>tune</span>
            Movie release types
            <span className="material-symbols-outlined" style={{ fontSize: 14 }}>expand_more</span>
          </button>
          {releaseMenuOpen ? (
            <div className="absolute left-0 mt-2 w-64 rounded-xl border border-[#424753]/40 bg-[#111722] shadow-2xl z-20 p-2">
              {payload.legend.movie_release_types.map((item) => {
                const active = props.filters.releaseTypes[item.key] !== false;
                return (
                  <label
                    key={`rel-menu-${item.key}`}
                    className="flex items-center gap-2 px-2 py-2 rounded-md text-[14px] text-slate-300 hover:bg-[#1b2433] cursor-pointer"
                  >
                    <BrandCheckbox
                      checked={active}
                      onChange={() => props.onToggleFilter("releaseTypes", item.key)}
                      size="sm"
                      ariaLabel={item.label}
                    />
                    <span className="font-headline uppercase tracking-wider">{item.label}</span>
                  </label>
                );
              })}
            </div>
          ) : null}
        </div>
        <span className="ml-auto text-[12px] font-headline text-slate-500 self-center">
          {props.summary.movieCount} movies · {props.summary.episodeCount} TV episodes
        </span>
      </div>

      <div className="mb-5 flex flex-wrap items-center gap-3 rounded-xl border border-[#424753]/40 bg-[#171c22] px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="text-[12px] font-headline uppercase tracking-widest text-slate-500">Calendar Health</div>
          <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-2 text-[16px] text-slate-300">
            <span><span className="text-white font-semibold">{totalVisible}</span> visible releases</span>
            <span><span className="text-white font-semibold">{props.summary.inWindowCount}</span> in lookahead</span>
            <span><span className="text-white font-semibold">{activeMediaFilters}</span> media filters active</span>
            <span><span className="text-white font-semibold">{activeReleaseFilters}</span> release filters active</span>
          </div>
          <div className="ui-field-description mt-1">{payload.lookahead.label}</div>
        </div>
      </div>

      {/* Calendar grid — full width, overlay hovers above it */}
      <div className="relative" ref={overlayContainerRef}>
        <div className="overflow-x-auto rounded-xl border border-[#424753]/40 bg-[#171c22]" ref={calendarGridRef}>
          <div className="min-w-[980px] overflow-hidden rounded-xl">
            <div className="grid grid-cols-7 border-b border-[#424753]/30">
              {payload.weekday_labels.map(w => (
                <div key={w} className="px-3 py-3 text-center text-[12px] font-headline uppercase tracking-widest text-slate-500">{w}</div>
              ))}
            </div>
            {payload.weeks.map((week, idx) => (
              <div key={idx} className="grid grid-cols-7 border-b border-[#424753]/20 last:border-b-0">
                {week.map(day => (
                  <CalendarDayCell
                    key={day.iso_date}
                    day={day}
                    filters={props.filters}
                    brand={props.brand}
                    themeMode={props.themeMode}
                    selectedItemId={props.selectedItem?.id || null}
                    onSelectItem={handleLocalSelectItem}
                  />
                ))}
              </div>
            ))}
          </div>
        </div>

        {/* Animated floating overlay — replaces the old side pane */}
        {overlayOpen && props.selectedItem ? (
          <>
            {/* Backdrop */}
            <div
              className="absolute inset-0 rounded-xl"
              style={{ background: "rgba(5,8,14,0.55)", zIndex: 45, backdropFilter: "blur(2px)" }}
              onClick={closeOverlay}
            />
            {/* Card */}
            <div
              className="absolute pointer-events-auto calendar-spotlight-overlay"
              style={{
                top: overlayPosition.top,
                left: overlayPosition.left,
                width: overlayPosition.width,
                maxWidth: "calc(100% - 24px)",
                zIndex: 50,
                borderRadius: 20,
                overflow: "hidden",
                background: "#0b1017",
                border: `1px solid ${alphaColor(accent.hex, 0.3)}`,
                boxShadow: `0 32px 80px rgba(0,0,0,0.6), 0 0 0 1px ${alphaColor(accent.hex, 0.15)}`,
                transformOrigin: `${Math.max(0, Math.min(100, ((overlayAnchor.x - overlayPosition.left) / Math.max(overlayPosition.width, 1)) * 100))}% ${Math.max(0, Math.min(100, ((overlayAnchor.y - overlayPosition.top) / 560) * 100))}%`,
                transform: overlayExpanded ? "scale(1)" : "scale(0.84)",
                opacity: overlayExpanded ? 1 : 0,
                transition: "transform 0.34s cubic-bezier(0.2,0.9,0.2,1), opacity 0.2s ease",
              }}
            >
              {/* Hero image */}
              <div className="relative h-64 md:h-72 bg-[#0a0e14]">
                {spotlightImage ? (
                  <div
                    className="absolute inset-0 bg-cover bg-center"
                    style={{ backgroundImage: `linear-gradient(180deg, rgba(5,8,14,0.06) 0%, rgba(5,8,14,0.7) 64%, rgba(5,8,14,1) 100%), url(${spotlightImage})` }}
                  />
                ) : (
                  <div className="absolute inset-0" style={{ background: `linear-gradient(135deg, ${alphaColor(accent.hex, 0.18)}, rgba(5,8,14,0.9))` }} />
                )}
                {heroDateParts ? (
                  <div
                    className="absolute top-3 left-3 z-[2] flex w-[3.25rem] flex-col items-center rounded-lg border border-white/25 bg-black/60 px-1.5 py-2 shadow-lg backdrop-blur-sm"
                    aria-hidden
                  >
                    <span className="text-[11px] font-headline font-bold uppercase tracking-[0.12em] text-orange-100/90">
                      {heroDateParts.month}
                    </span>
                    <span className="mt-0.5 text-[1.775rem] font-black leading-none text-white font-headline tabular-nums">
                      {heroDateParts.day}
                    </span>
                  </div>
                ) : null}
                {/* Close button */}
                <button
                  type="button"
                  onClick={closeOverlay}
                  className="absolute top-3 right-3 z-[2] flex h-8 w-8 items-center justify-center rounded-full bg-black/50 text-slate-300 hover:text-white hover:bg-black/70 transition-colors calendar-spotlight-close"
                >
                  <span className="material-symbols-outlined" style={{ fontSize: 18 }}>close</span>
                </button>
                <div className="absolute inset-x-0 bottom-0 z-[1] p-5 md:p-6">
                  <div className="flex items-end gap-4 md:gap-5">
                    <div className="hidden md:block flex-none w-24 h-36 rounded-xl overflow-hidden border border-white/20 shadow-2xl bg-[#151b25]">
                      {spotlightPoster ? (
                        <img src={spotlightPoster} alt="" className="h-full w-full object-cover" />
                      ) : (
                        <div className="h-full w-full flex items-center justify-center text-slate-500 font-headline text-[14px] uppercase">
                          {props.selectedItem.media_type === "movie" ? "MOV" : "TV"}
                        </div>
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="mb-2 flex flex-wrap items-center gap-2">
                        <span
                          className={
                            props.selectedItem.media_type === "movie"
                              ? "rounded border border-teal-500/40 bg-teal-600/25 px-2.5 py-1 text-[12px] font-bold font-headline uppercase tracking-wider text-teal-100"
                              : "rounded border border-orange-500/40 bg-orange-600/25 px-2.5 py-1 text-[12px] font-bold font-headline uppercase tracking-wider text-orange-100"
                          }
                        >
                          {props.selectedItem.media_type === "movie" ? "Movie" : "TV"}
                        </span>
                        {props.selectedItem.release_type_label ? (
                          <span className="rounded border border-teal-500/30 bg-teal-600/20 px-2.5 py-1 text-[12px] font-bold font-headline uppercase tracking-wider text-teal-200">
                            {props.selectedItem.release_type_label}
                          </span>
                        ) : null}
                      </div>
                      <h3 className="text-2xl md:text-3xl font-black tracking-tight text-white font-headline leading-tight">
                        {props.selectedItem.title}
                      </h3>
                      {props.selectedItem.media_type === "movie" && props.selectedItem.subtitle ? (
                        <p className="mt-1 text-[16px] text-slate-300 truncate">{props.selectedItem.subtitle}</p>
                      ) : null}
                    </div>
                  </div>
                </div>
              </div>

              {/* Body */}
              <div className="space-y-5 p-5 md:p-6">
                <p className="text-[18px] leading-relaxed text-slate-200">
                  {spotlightDescription}
                </p>

                {props.selectedItem.media_type === "episode" ? (
                  props.spotlightLoading ? (
                    <div className="text-[16px] text-slate-500">Loading episodes…</div>
                  ) : calendarSpotlightEpisodeRows.length ? (
                    <div className="overflow-hidden rounded-xl border border-[#424753]/30 bg-black/25">
                      {calendarSpotlightEpisodeRows.map((ep, idx) => {
                        const expanded = calendarSpotlightExpandedEpisodeIds.includes(ep.id);
                        const code = `S${String(ep.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")}`;
                        const epTitle = ep.title?.trim() || `Episode ${ep.episode_number}`;
                        return (
                          <div
                            key={ep.id}
                            className={idx > 0 ? "border-t border-[#424753]/25" : undefined}
                          >
                            <button
                              type="button"
                              onClick={() => {
                                setCalendarSpotlightExpandedEpisodeIds((prev) =>
                                  prev.includes(ep.id) ? prev.filter((x) => x !== ep.id) : [...prev, ep.id],
                                );
                              }}
                              className="flex w-full items-center gap-2 px-3 py-2.5 text-left transition-colors hover:bg-white/[0.04]"
                            >
                              <span className="flex-none font-mono text-[13px] font-semibold text-orange-200/95">{code}</span>
                              <span className="min-w-0 flex-1 text-[15px] font-medium leading-snug text-slate-100">{epTitle}</span>
                              <span
                                className={`material-symbols-outlined flex-none text-slate-500 transition-transform ${expanded ? "rotate-180" : ""}`}
                                style={{ fontSize: 20 }}
                              >
                                expand_more
                              </span>
                            </button>
                            {expanded ? (
                              <div className="border-t border-[#424753]/20 bg-black/20 px-3 pb-3 pt-2">
                                {ep.still_url ? (
                                  <div className="mb-3 overflow-hidden rounded-lg border border-[#424753]/35 bg-[#0a0e14]">
                                    <img
                                      src={ep.still_url}
                                      alt=""
                                      className="max-h-48 w-full object-cover object-center"
                                    />
                                  </div>
                                ) : null}
                                <p className="text-[16px] leading-relaxed text-slate-300">
                                  {ep.overview?.trim() || "No episode synopsis available."}
                                </p>
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <div className="text-[16px] text-slate-500">Episode details not available.</div>
                  )
                ) : null}

                {spotlightMeta.length ? (
                  <div className="grid grid-cols-2 gap-2 rounded-xl border border-[#424753]/30 bg-black/30 p-3 calendar-spotlight-meta">
                    {spotlightMeta.map((bit) => (
                      <div key={bit.label} className="text-[14px]">
                        <div className="font-headline uppercase tracking-widest text-slate-500 mb-0.5">{bit.label}</div>
                        <div className="text-slate-300">{bit.value}</div>
                      </div>
                    ))}
                  </div>
                ) : null}

                <div className="flex flex-wrap gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => { closeOverlay(); props.onOpenSpotlightDetail(props.selectedItem!); }}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS} transition-colors`}
                    style={accentFilledStyle(accent.hex)}
                  >
                    <span className="material-symbols-outlined" style={{ fontSize: 14 }}>open_in_new</span>
                    Full Detail
                  </button>
                  {spotlightArrLinks.map((lnk) => (
                    <a
                      key={lnk.url}
                      href={lnk.url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#424753]/40 bg-[#1e2430] px-4 py-2 text-[14px] font-headline uppercase tracking-wider text-slate-300 transition-colors hover:text-white"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 14 }}>north_east</span>
                      {lnk.label}
                    </a>
                  ))}
                </div>
              </div>
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}

function CalendarDayCell(props: {
  day: CalendarDay;
  filters: CalendarFilters;
  selectedItemId: string | null;
  brand: Brand; themeMode: ThemeMode;
  onSelectItem: (itemId: string, e: React.MouseEvent) => void;
}) {
  const visibleItems = props.day.items.filter(item => isCalendarItemVisible(item, props.filters));
  const { day } = props;
  const accent = getBrandAccent(props.brand, props.themeMode);
  const lookaheadFillOpacity = props.themeMode === "light" ? 0.16 : 0.08;
  const dayCellStyle = day.is_today
    ? { backgroundColor: alphaColor(accent.hex, 0.1) }
    : day.in_lookahead_window
      ? { backgroundColor: alphaColor(accent.hex, lookaheadFillOpacity) }
      : undefined;
  return (
    <div className={`min-h-[124px] p-2.5 border-r border-[#424753]/20 last:border-r-0 transition-colors ${
      !day.is_current_month ? "opacity-35" : ""
    } ${day.is_today ? "" : "hover:bg-[#1e2430]/50"}`} style={dayCellStyle}>
      {/* Day number */}
      <div className="flex items-center justify-between mb-1">
        <span className={`text-[14px] font-bold font-headline leading-none ${
          day.is_today ? `w-5 h-5 flex items-center justify-center rounded-full ${FG_ON_ACCENT_TEXT_CLASS} text-[12px]` : "text-slate-400"
        }`} style={day.is_today ? accentFilledStyle(accent.hex) : undefined}>
          {day.day_number}
        </span>
      </div>
      {/* Items */}
      <div className="space-y-1">
        {visibleItems.map(item => {
          const metaBits = formatCalendarItemMeta(item);
          // Movies: one fixed teal/green accent for every release type (matches prior "digital" look).
          // TV: fixed orange, independent of app theme — same idea as movies.
          const releaseColor = item.media_type === "movie" ? "border-l-teal-400" : "border-l-orange-400";
          const isSelected = props.selectedItemId === item.id;

          return (
            <button
              key={item.id}
              type="button"
              onClick={(e) => props.onSelectItem(item.id, e)}
              className={`w-full rounded-md border border-[#424753]/30 border-l-[3px] ${releaseColor} px-2 py-1.5 text-left transition-colors ${
                isSelected ? "bg-[#2a3344]" : "bg-[#252c38]/80 hover:bg-[#2a3344]"
              }`}
            >
              <div className="flex items-start gap-1.5">
                <span
                  className={`material-symbols-outlined mt-0.5 text-[14px] ${
                    item.media_type === "movie" ? "text-teal-400" : "text-orange-300"
                  }`}
                >
                  {item.media_type === "movie" ? "movie" : "tv"}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="text-[13.5px] font-semibold leading-snug text-white" title={item.title}>{item.title}</div>
                  {item.media_type === "episode" && item.subtitle ? (
                    <div className="mt-0.5 text-[12px] leading-snug text-slate-400">{item.subtitle}</div>
                  ) : null}
                  {metaBits.length ? <div className="mt-0.5 text-[12px] leading-snug text-slate-500">{metaBits.map((bit) => bit.value).join(" • ")}</div> : null}
                </div>
              </div>
            </button>
          );
        })}
        {day.item_count > visibleItems.length ? (
          <div className="px-1 text-[12px] text-slate-500">+{day.item_count - visibleItems.length} hidden by filters</div>
        ) : null}
      </div>
    </div>
  );
}

function LogsPanel(props: {
  lines: string[];
  logFile: string;
  captureLevel?: string;
  logLevel: "all" | "debug" | "info" | "warn" | "error" | "critical";
  logFilter: string;
  brand: Brand;
  themeMode: ThemeMode;
  onLevelChange: (value: "all" | "debug" | "info" | "warn" | "error" | "critical") => void;
  onFilterChange: (value: string) => void;
}) {
  const accent = getBrandAccent(props.brand, props.themeMode);
  const streamRef = useRef<HTMLDivElement | null>(null);
  const shouldAutoFollowRef = useRef(true);
  const [paused, setPaused] = useState(false);
  const [frozenLines, setFrozenLines] = useState<string[] | null>(null);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const copyResetRef = useRef(0);

  const displayLines = frozenLines ?? props.lines;

  const pauseStream = useCallback((snapshot?: string[]) => {
    setPaused(true);
    shouldAutoFollowRef.current = false;
    setFrozenLines((prev) => prev ?? [...(snapshot ?? props.lines)]);
  }, [props.lines]);

  const scrollStreamToBottom = useCallback(() => {
    const el = streamRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, []);

  const resumeStream = useCallback(() => {
    setPaused(false);
    setFrozenLines(null);
    shouldAutoFollowRef.current = true;
    // Layout after unfreeze: follow the live buffer.
    requestAnimationFrame(() => {
      scrollStreamToBottom();
    });
  }, [scrollStreamToBottom]);

  useLayoutEffect(() => {
    if (paused) return;
    if (!shouldAutoFollowRef.current) return;
    scrollStreamToBottom();
  }, [props.lines, paused, scrollStreamToBottom]);

  useEffect(() => {
    return () => {
      window.clearTimeout(copyResetRef.current);
    };
  }, []);

  const handleStreamScroll = () => {
    const el = streamRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - (el.scrollTop + el.clientHeight);
    // Treat near-bottom as "follow mode" to avoid jitter from fractional pixels.
    const nearBottom = distanceFromBottom <= 24;
    if (paused) {
      // Stay frozen while reading; Jump to latest clears the snapshot.
      return;
    }
    if (!nearBottom) {
      pauseStream();
      return;
    }
    shouldAutoFollowRef.current = true;
  };

  const handleStreamPointerDown = () => {
    // Selecting/copying mid-stream: freeze so live trim does not yank the selection.
    if (!paused) {
      pauseStream();
    }
  };

  const handleCopyVisible = async () => {
    const text = displayLines.join("\n");
    const ok = await copyTextToClipboard(text);
    setCopyState(ok ? "copied" : "failed");
    window.clearTimeout(copyResetRef.current);
    copyResetRef.current = window.setTimeout(() => setCopyState("idle"), 1600);
  };

  return (
    <div>
      {/* Title row */}
      <div className="flex items-center gap-2 mb-1">
        <div
          className="w-2 h-2 rounded-full"
          style={{ backgroundColor: paused ? "#94a3b8" : accent.hex }}
        />
        <span className="text-[12px] font-headline uppercase tracking-widest text-slate-400">
          {paused ? "Paused" : "Live"}
        </span>
      </div>
      <div className="flex justify-between items-center mb-5">
        <h1 className="text-[32px] font-black text-white tracking-tight font-headline">System Logs</h1>
        <span className="text-[14px] text-slate-500 font-mono">{props.logFile}</span>
      </div>

      <p className="text-[14px] text-slate-500 mb-4 leading-relaxed max-w-3xl">
        Log files record <span className="text-slate-400">everything</span>
        {props.captureLevel ? (
          <>
            {" "}
            (<span className="font-mono text-slate-300">{props.captureLevel}</span>)
          </>
        ) : null}
        . The dropdown below only narrows what you browse;{" "}
        <span className="text-slate-400">&quot;All captured levels&quot;</span> shows the full tail from disk. Container stdout stays INFO-only.
        {" "}
        Scroll up, click in the stream, or press Pause to freeze the view for reading and copying.
      </p>

      {/* Filter bar */}
      <div className="flex gap-3 mb-4 flex-wrap">
        <div className="flex-1 min-w-48 relative">
          <span className="material-symbols-outlined absolute left-3 top-1/2 -translate-y-1/2 text-slate-500 pointer-events-none" style={{ fontSize: 16 }}>search</span>
          <input value={props.logFilter} onChange={e => props.onFilterChange(e.target.value)}
            className={`w-full bg-[#1e2430] border border-[#424753]/40 rounded-lg pl-9 pr-3 py-2 text-[16px] text-slate-300 placeholder-slate-500 outline-none ${getBrandFocusClass(props.brand, props.themeMode)}`}
            placeholder="Search log output..." />
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[12px] font-headline uppercase tracking-widest text-slate-500 whitespace-nowrap">Display filter</span>
          <BrandSelect
            value={props.logLevel}
            onChange={(v) => props.onLevelChange(v as "all" | "debug" | "info" | "warn" | "error" | "critical")}
            ariaLabel="Display filter"
            options={[
              { value: "all", label: "All captured levels" },
              { value: "debug", label: "Debug + Above" },
              { value: "info", label: "Info + Above" },
              { value: "warn", label: "Warnings + Above" },
              { value: "error", label: "Errors + Above" },
              { value: "critical", label: "Critical Only" },
            ]}
          />
        </div>
      </div>

      {/* Log terminal */}
      <div className="bg-[#0a0e14] rounded-xl border border-[#424753]/40 p-5">
        <div className="flex justify-between items-center gap-3 pb-3 mb-3 border-b border-[#424753]/30 flex-wrap">
          <div className="flex items-center gap-2 min-w-0">
            <span className="material-symbols-outlined text-slate-500" style={{ fontSize: 18 }}>terminal</span>
            <span className="text-[12px] font-headline uppercase tracking-widest text-slate-400">Output Stream</span>
            <span className="text-[12px] font-headline uppercase tracking-widest text-slate-500">
              {displayLines.length} lines
              {paused ? " · frozen" : ""}
            </span>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            {paused ? (
              <span className="text-[12px] text-slate-500">Frozen for reading / copy</span>
            ) : null}
            <button
              type="button"
              onClick={() => void handleCopyVisible()}
              className={`inline-flex items-center gap-1.5 rounded-lg border border-[#424753]/50 bg-[#1e2430] px-2.5 py-1.5 text-[12px] font-headline uppercase tracking-widest text-slate-300 hover:bg-[#252e3a] outline-none ${getBrandFocusClass(props.brand, props.themeMode)}`}
            >
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>content_copy</span>
              {copyState === "copied" ? "Copied" : copyState === "failed" ? "Copy failed" : "Copy view"}
            </button>
            {paused ? (
              <button
                type="button"
                onClick={resumeStream}
                className={`inline-flex items-center gap-1.5 rounded-lg border border-[#424753]/50 bg-[#1e2430] px-2.5 py-1.5 text-[12px] font-headline uppercase tracking-widest text-slate-300 hover:bg-[#252e3a] outline-none ${getBrandFocusClass(props.brand, props.themeMode)}`}
              >
                <span className="material-symbols-outlined" style={{ fontSize: 16 }}>vertical_align_bottom</span>
                Jump to latest
              </button>
            ) : (
              <button
                type="button"
                onClick={() => pauseStream()}
                className={`inline-flex items-center gap-1.5 rounded-lg border border-[#424753]/50 bg-[#1e2430] px-2.5 py-1.5 text-[12px] font-headline uppercase tracking-widest text-slate-300 hover:bg-[#252e3a] outline-none ${getBrandFocusClass(props.brand, props.themeMode)}`}
              >
                <span className="material-symbols-outlined" style={{ fontSize: 16 }}>pause</span>
                Pause
              </button>
            )}
          </div>
        </div>
        <div
          ref={streamRef}
          onScroll={handleStreamScroll}
          onPointerDown={handleStreamPointerDown}
          className="font-mono text-[14px] space-y-1 max-h-[60vh] overflow-y-auto"
        >
          {!displayLines.length && <div className="text-slate-600 p-2">No log lines to display.</div>}
          {displayLines.map((line, idx) => {
            const isError = line.includes("ERROR") || line.includes("CRITICAL");
            const isWarn = line.includes("WARNING") || line.includes("WARN");
            const isInfo = line.includes("INFO");
            const colorClass = isError ? "text-red-400" : isWarn ? "text-yellow-400" : isInfo ? "text-slate-400" : "text-slate-500";
            const prefixClass = isError ? "text-red-500" : isWarn ? "text-yellow-500" : isInfo ? "" : "text-slate-600";
            return (
              <div key={idx} className={`${colorClass} leading-relaxed whitespace-pre-wrap break-all`}>
                <span className={`${prefixClass} select-none`} style={isInfo ? { color: accent.icon } : undefined}>{String(idx + 1).padStart(4, "\u00a0")} </span>
                {line}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

type ArrInstanceDraft = {
  id: string;
  instance_id: string;
  label: string;
  arr_type: "radarr" | "sonarr";
  instance_key: string;
  instance_key_aliases?: string[];
  url: string;
  api_key: string;
  api_key_saved?: boolean;
  priority: number;
};

const ARR_INSTANCE_LIMIT_PER_TYPE = 4;

function normalizeInstanceKey(input: string) {
  return String(input || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^[_-]+|[_-]+$/g, "");
}

/** True when `instance_id` is a UUID, matching backend stable-id checks. */
function arrInstanceIdEmbedsUuid(instanceId: string): boolean {
  const text = String(instanceId || "").trim();
  if (!text) return false;
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(text);
}

function newArrInstanceId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  // Fallback for older browsers: RFC4122-ish random id.
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (ch) => {
    const n = (Math.random() * 16) | 0;
    const v = ch === "x" ? n : (n & 0x3) | 0x8;
    return v.toString(16);
  });
}

function defaultInstanceKeyForSlot(arrType: "radarr" | "sonarr", slotIndex: number) {
  return `${arrType}${slotIndex + 1}`;
}

/**
 * Resolve the origin used in webhook setup instructions.
 * Prefers the user-configured WEBHOOK_BASE_URL (when ARR/Tautulli/etc. reach
 * Placeholdarr at a different address than the dashboard origin — e.g. an
 * internal Docker name behind a public reverse proxy), otherwise falls back
 * to the current window origin.
 */
function resolveWebhookDisplayOrigin(values: FieldValueMap): string {
  const override = String(values.WEBHOOK_BASE_URL ?? "").trim().replace(/\/+$/, "");
  if (override) return override;
  return typeof window !== "undefined" ? window.location.origin : "";
}

/** /webhook requires ?apikey= — populated from settings payload webhook_api_key. */
function resolveWebhookApiKey(values: FieldValueMap): string {
  return String(values.WEBHOOK_API_KEY ?? "").trim();
}

function appendWebhookApiKey(url: string, apiKey: string): string {
  if (!url || !apiKey) return url;
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}apikey=${encodeURIComponent(apiKey)}`;
}

function maskWebhookApiKeyInUrl(url: string): string {
  return url.replace(/([?&]apikey=)([^&]*)/i, (_match, prefix: string, value: string) => {
    let decoded = value;
    try {
      decoded = decodeURIComponent(value);
    } catch {
      decoded = value;
    }
    const bullets = "•".repeat(Math.min(40, Math.max(8, decoded.length || 8)));
    return `${prefix}${bullets}`;
  });
}

function buildArrInstanceWebhookUrls(origin: string, instance_id: string, instance_key: string, apiKey: string) {
  const id = String(instance_id || "").trim().toLowerCase();
  const key = normalizeInstanceKey(String(instance_key || ""));
  const byId = id ? appendWebhookApiKey(`${origin}/webhook?instance_id=${encodeURIComponent(id)}`, apiKey) : "";
  const byKey = appendWebhookApiKey(`${origin}/webhook?instance=${encodeURIComponent(key)}`, apiKey);
  const uuidLike = id.length > 0 && arrInstanceIdEmbedsUuid(id);
  const primary = id ? byId : byKey;
  return { primary, byId: id ? byId : "", byKey, uuidLike };
}

function inferDefaultKey(label: string, arrType: "radarr" | "sonarr") {
  const slug = normalizeInstanceKey(label);
  return slug || `${arrType}_instance`;
}

function getPlexLibraryIdPathHint(fieldKey: string): string | null {
  if (fieldKey === "PLEX_MOVIE_SECTION_ID") {
    return "Pick the placeholder Movies library that points at your Library Root movies path (defaults for unmapped Arr roots).";
  }
  if (fieldKey === "PLEX_TV_SECTION_ID") {
    return "Pick the placeholder TV library that points at your Library Root tv path (defaults for unmapped Arr roots).";
  }
  return null;
}

/** Folder / library advice for Plex Paths defaults (no em dashes; kept short for disclosure). */
function getPlexLibraryTips(fieldKey: string = "setup"): string[] {
  const pathHint = getPlexLibraryIdPathHint(fieldKey);
  const tips: string[] = [];
  if (pathHint) {
    tips.push(pathHint);
  } else {
    tips.push(
      "Create separate placeholder Movies and TV libraries in Plex that point at your Library Root movies and tv paths.",
    );
  }
  tips.push(
    "Keep placeholders in separate Plex libraries from real media for clearer requests and fewer scanner or trash cleanup issues.",
  );
  tips.push(
    "In each placeholder library's metadata agents, enable local NFO / Local Media Assets (wording varies by Plex version) so Placeholdarr sidecar .nfo files show in the UI.",
  );
  return tips;
}

function PlexLibraryTipsDisclosure(props: { fieldKey?: string; className?: string; defaultOpen?: boolean }) {
  const tips = getPlexLibraryTips(props.fieldKey ?? "setup");
  const [open, setOpen] = useState(Boolean(props.defaultOpen));
  return (
    <div className={props.className ?? "mb-1.5"}>
      <button
        type="button"
        className="inline-flex items-center gap-1 text-[12px] font-headline uppercase tracking-wider text-slate-400 transition hover:text-slate-200"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="material-symbols-outlined" style={{ fontSize: 16 }} aria-hidden>
          {open ? "expand_less" : "expand_more"}
        </span>
        Library tips
      </button>
      {open ? (
        <ul className="mt-1.5 max-w-full list-disc space-y-1.5 break-words pl-5 text-left text-[13px] leading-snug text-slate-400">
          {tips.map((tip) => (
            <li key={tip}>{tip}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function PlexLibraryTipsModal(props: { open: boolean; onClose: () => void; accent: BrandAccent }) {
  if (!props.open) return null;
  const tips = getPlexLibraryTips("setup");
  return (
    <div className="fixed inset-0 z-[85] flex items-center justify-center bg-[#0f1419]/85 backdrop-blur-sm p-6">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Plex library tips"
        className="flex w-full max-w-lg max-h-[min(90vh,560px)] flex-col overflow-hidden rounded-2xl border border-[#424753]/40 bg-[#171c22] shadow-2xl"
      >
        <div className="flex items-start justify-between gap-3 border-b border-[#424753]/40 px-5 py-4">
          <h3 className="text-[18px] font-headline font-bold text-white">Plex library tips</h3>
          <button
            type="button"
            onClick={props.onClose}
            className="rounded-lg p-2 text-slate-400 transition hover:bg-[#252e3a]/80 hover:text-white"
            aria-label="Close"
          >
            <span className="material-symbols-outlined" style={{ fontSize: 22 }}>
              close
            </span>
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <ul className="list-disc space-y-3 pl-5 text-[15px] leading-relaxed text-slate-300">
            {tips.map((tip) => (
              <li key={tip}>{tip}</li>
            ))}
          </ul>
        </div>
        <div className="flex shrink-0 justify-end border-t border-[#424753]/40 px-5 py-4">
          <button
            type="button"
            onClick={props.onClose}
            className={`rounded-lg px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
            style={accentFilledStyle(props.accent.hex)}
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}

function parseArrInstancesFromValues(values: FieldValueMap): ArrInstanceDraft[] {
  const raw = String(values.ARR_INSTANCES_JSON || "").trim();
  if (raw) {
    try {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        const rough = parsed
          .filter((item) => item && typeof item === "object")
          .map((item, index) => {
            const obj = item as Record<string, unknown>;
            const arrType = String(obj.arr_type || obj.type || "").toLowerCase() === "sonarr" ? "sonarr" : "radarr";
            const label = String(obj.label || obj.instance_key || obj.key || obj.name || `${arrType} ${index + 1}`);
            const priorityRaw = Number(obj.priority);
            return {
              obj,
              index,
              arrType,
              label,
              priority: Number.isFinite(priorityRaw) ? priorityRaw : index,
            };
          })
          .sort((a, b) => {
            if (a.arrType !== b.arrType) return a.arrType.localeCompare(b.arrType);
            if (a.priority !== b.priority) return a.priority - b.priority;
            return a.index - b.index;
          });
        const rankByType: Record<"radarr" | "sonarr", number> = { radarr: 0, sonarr: 0 };
        const items = rough.map(({ obj, index, arrType, label }) => {
            const rank = rankByType[arrType];
            rankByType[arrType] = rank + 1;
          const instanceKey =
            normalizeInstanceKey(String(obj.instance_key || obj.key || obj.name || "")) ||
            defaultInstanceKeyForSlot(arrType, rank);
            const rawInstanceId = String(obj.instance_id || obj.id || "").trim().toLowerCase();
          const instanceId = rawInstanceId || newArrInstanceId();
            const aliasRaw = Array.isArray(obj.instance_key_aliases) ? obj.instance_key_aliases : [];
            const instance_key_aliases = aliasRaw
              .map((a) => normalizeInstanceKey(String(a)))
              .filter((a) => a && a !== instanceKey);
            return {
            id: instanceId,
            instance_id: instanceId,
              label,
              arr_type: arrType,
              instance_key: instanceKey,
              instance_key_aliases,
              url: String(obj.url || ""),
              api_key: String(obj.api_key || obj.apikey || ""),
              api_key_saved: Boolean(obj.api_key_saved) || Boolean(String(obj.api_key || obj.apikey || "").trim()),
            priority: rank,
            } satisfies ArrInstanceDraft;
          });
        if (items.length) return items;
      }
    } catch {
      return [];
    }
  }
  return [];
}

function isPlexSectionIdField(fieldKey: string) {
  return fieldKey === "PLEX_MOVIE_SECTION_ID" || fieldKey === "PLEX_TV_SECTION_ID";
}

function isPathsPlaceholderLibraryField(fieldKey: string) {
  return (PATH_DEFAULT_PLACEHOLDER_LIBRARY_KEYS as readonly string[]).includes(fieldKey);
}

const ARR_MISSING_API_KEY_MESSAGE = "API key missing. Open Configure and paste a key.";

/** URL present but no typed key and no saved-key marker (redacted shell). */
function arrInstanceMissingApiKey(item: {
  url?: string;
  api_key?: string;
  api_key_saved?: boolean;
}): boolean {
  if (!String(item.url || "").trim()) return false;
  if (String(item.api_key || "").trim()) return false;
  if (item.api_key_saved) return false;
  return true;
}

function arrInstancesHaveMissingApiKey(values: FieldValueMap): boolean {
  return parseArrInstancesFromValues(values).some((row) => arrInstanceMissingApiKey(row));
}

function serializeArrInstances(instances: ArrInstanceDraft[]) {
  const rankByType: Record<"radarr" | "sonarr", number> = { radarr: 0, sonarr: 0 };
  const clean = instances
    .map((row) => {
      const label = String(row.label || "").trim();
      const rank = rankByType[row.arr_type];
      rankByType[row.arr_type] = rank + 1;
      const existingKey = normalizeInstanceKey(String(row.instance_key || ""));
      const inferredKey = existingKey || defaultInstanceKeyForSlot(row.arr_type, rank);
      const instanceId =
        String(row.instance_id || "").trim().toLowerCase() || newArrInstanceId();
      const aliasList = (row.instance_key_aliases || [])
        .map((a) => normalizeInstanceKey(String(a)))
        .filter((a) => a && a !== inferredKey);
      const apiKey = String(row.api_key || "").trim();
      const out: Record<string, unknown> = {
        instance_id: instanceId,
        arr_type: row.arr_type,
        instance_key: inferredKey,
        label,
        url: String(row.url || "").trim(),
        api_key: apiKey,
        priority: rank,
      };
      // Keep the client-only redaction flag in form state. Without it, remounting
      // ArrInstancesEditor (e.g. leaving ARR Integrations and coming back) parses a
      // blank api_key with no saved marker and forces re-entry before Test/Save.
      // The server strips this flag on persist; merge still retains the real key.
      if (!apiKey && row.api_key_saved) {
        out.api_key_saved = true;
      }
      if (aliasList.length) {
        out.instance_key_aliases = aliasList;
      }
      return out;
    })
    .filter((row) => {
      // Keep any fully addressed slot (key + URL). Blank api_key is intentional
      // after redaction; the server merge retains the saved secret. Requiring
      // api_key_saved here previously dropped every instance from form state and
      // a later Settings save wrote [] into the DB.
      return Boolean(row.instance_key && row.url);
    });
  return JSON.stringify(clean);
}

/** Normalize URL for duplicate detection across Radarr/Sonarr instances (host, port, path). */
function normalizeArrInstanceUrlForDedupe(url: string): string {
  const t = url.trim();
  if (!t) return "";
  const href = t.includes("://") ? t : `http://${t}`;
  try {
    const u = new URL(href);
    const host = u.hostname.toLowerCase();
    const port = u.port || (u.protocol === "https:" ? "443" : u.protocol === "http:" ? "80" : "");
    const path = u.pathname.replace(/\/+$/, "") || "";
    return `${host}:${port}${path}`;
  } catch {
    return t.toLowerCase().replace(/\/+$/, "");
  }
}

/** If candidateUrl matches another row's URL, return that row (excluding self by draft id). */
function findDuplicateArrInstanceUrl(
  instances: ArrInstanceDraft[],
  selfId: string,
  candidateUrl: string,
): ArrInstanceDraft | null {
  const n = normalizeArrInstanceUrlForDedupe(candidateUrl);
  if (!n) return null;
  for (const row of instances) {
    if (row.id === selfId) continue;
    const other = normalizeArrInstanceUrlForDedupe(String(row.url || ""));
    if (!other) continue;
    if (other === n) return row;
  }
  return null;
}

/** Same-type display name clash (case-insensitive), mirroring URL uniqueness. */
function findDuplicateArrInstanceLabel(
  instances: ArrInstanceDraft[],
  selfId: string,
  arrType: "radarr" | "sonarr",
  candidateLabel: string,
): ArrInstanceDraft | null {
  const n = String(candidateLabel || "").trim().toLowerCase();
  if (!n) return null;
  for (const row of instances) {
    if (row.id === selfId) continue;
    if (row.arr_type !== arrType) continue;
    const other = String(row.label || "").trim().toLowerCase();
    if (!other) continue;
    if (other === n) return row;
  }
  return null;
}

/** Key or alias token clash with another row of the same type. */
function findDuplicateArrInstanceKeyToken(
  instances: ArrInstanceDraft[],
  selfId: string,
  arrType: "radarr" | "sonarr",
  candidateKey: string,
  candidateAliases: string[] = [],
): ArrInstanceDraft | null {
  const tokens = new Set<string>();
  const primary = normalizeInstanceKey(candidateKey);
  if (primary) tokens.add(primary);
  for (const a of candidateAliases) {
    const ak = normalizeInstanceKey(a);
    if (ak) tokens.add(ak);
  }
  if (!tokens.size) return null;
  for (const row of instances) {
    if (row.id === selfId) continue;
    if (row.arr_type !== arrType) continue;
    const otherTokens = new Set<string>();
    const ok = normalizeInstanceKey(String(row.instance_key || inferDefaultKey(row.label, row.arr_type)));
    if (ok) otherTokens.add(ok);
    for (const a of row.instance_key_aliases || []) {
      const ak = normalizeInstanceKey(String(a || ""));
      if (ak) otherTokens.add(ak);
    }
    for (const t of tokens) {
      if (otherTokens.has(t)) return row;
    }
  }
  return null;
}

/** Primary row has URL + API key in persisted settings (e.g. after refresh or step save). */
function arrPrimaryPersistedWithCredentials(values: FieldValueMap, arrType: "radarr" | "sonarr"): boolean {
  const instances = parseArrInstancesFromValues(values);
  const first = instances.find((row) => row.arr_type === arrType);
  if (!first) return false;
  return (
    String(first.url || "").trim().length > 0 &&
    (String(first.api_key || "").trim().length > 0 || Boolean(first.api_key_saved))
  );
}

function arrSecondaryPersistedWithCredentials(values: FieldValueMap, arrType: "radarr" | "sonarr"): boolean {
  // Two or more instances with a URL count as multi-instance configured (API keys may be redacted client-side).
  return (
    parseArrInstancesFromValues(values).filter(
      (row) => row.arr_type === arrType && String(row.url || "").trim().length > 0,
    ).length > 1
  );
}

/** Arr routing step: only when a second Radarr and/or Sonarr is enabled or already configured. */
function needsArrRoutingStep(values: FieldValueMap): boolean {
  return (
    arrSecondaryPersistedWithCredentials(values, "radarr") ||
    arrSecondaryPersistedWithCredentials(values, "sonarr") ||
    Boolean(values.WIZARD_RADARR_SECONDARY_ENABLED) ||
    Boolean(values.WIZARD_SONARR_SECONDARY_ENABLED)
  );
}

function arrMultiInstanceBehaviorUnlocked(
  values: FieldValueMap,
  arrType: "radarr" | "sonarr",
  sessionTestOk: boolean,
): boolean {
  return sessionTestOk || arrSecondaryPersistedWithCredentials(values, arrType);
}

function settingBool(value: unknown, defaultValue = false): boolean {
  if (value === undefined || value === null || value === "") return defaultValue;
  if (typeof value === "boolean") return value;
  const text = String(value).trim().toLowerCase();
  if (["1", "true", "yes", "on"].includes(text)) return true;
  if (["0", "false", "no", "off"].includes(text)) return false;
  return defaultValue;
}

function asPlayAlsoInstanceKeyList(value: unknown): string[] {
  if (typeof value === "boolean" || value == null) return [];
  if (Array.isArray(value)) {
    return value.map((item) => String(item || "").trim().toLowerCase()).filter(Boolean);
  }
  const text = String(value).trim();
  if (!text) return [];
  try {
    const parsed = JSON.parse(text) as unknown;
    if (typeof parsed === "boolean") return [];
    if (Array.isArray(parsed)) {
      return parsed.map((item) => String(item || "").trim().toLowerCase()).filter(Boolean);
    }
  } catch {
    /* comma-separated fallback */
  }
  return text
    .split(",")
    .map((part) => part.trim().toLowerCase())
    .filter(Boolean);
}

function arrInstanceKeys(instances: ArrInstanceDraft[]): string[] {
  const keys: string[] = [];
  for (const inst of instances) {
    const key = normalizeInstanceKey(String(inst.instance_key || ""));
    if (key && !keys.includes(key)) keys.push(key);
  }
  return keys;
}

function resolveAlsoInstanceKeysForUi(value: unknown, instances: ArrInstanceDraft[]): string[] {
  const allowed = new Set(arrInstanceKeys(instances));
  return asPlayAlsoInstanceKeyList(value).filter((key) => allowed.has(key));
}

function toggleAlsoInstanceKey(keys: string[], key: string, on: boolean): string[] {
  if (on) {
    return keys.includes(key) ? keys : [...keys, key];
  }
  return keys.filter((item) => item !== key);
}

type PlaceholderPlayMode = "off" | "fallback" | "always";

const PLACEHOLDER_PLAY_MODE_OPTIONS: { value: PlaceholderPlayMode; label: string }[] = [
  { value: "off", label: "Off" },
  { value: "fallback", label: "Fallback" },
  { value: "always", label: "Always" },
];

type RealFilePlayMode = "off" | "always";

const REAL_FILE_PLAY_MODE_OPTIONS: { value: RealFilePlayMode; label: string }[] = [
  { value: "off", label: "Off" },
  { value: "always", label: "Always" },
];

function placeholderPlayModeForKey(
  key: string,
  alwaysKeys: string[],
  fallbackKeys: string[],
): PlaceholderPlayMode {
  if (alwaysKeys.includes(key)) return "always";
  if (fallbackKeys.includes(key)) return "fallback";
  return "off";
}

function applyPlaceholderPlayMode(
  key: string,
  mode: PlaceholderPlayMode,
  alwaysKeys: string[],
  fallbackKeys: string[],
): { alwaysKeys: string[]; fallbackKeys: string[] } {
  const withoutAlways = alwaysKeys.filter((item) => item !== key);
  const withoutFallback = fallbackKeys.filter((item) => item !== key);
  if (mode === "always") {
    return { alwaysKeys: [...withoutAlways, key], fallbackKeys: withoutFallback };
  }
  if (mode === "fallback") {
    return { alwaysKeys: withoutAlways, fallbackKeys: [...withoutFallback, key] };
  }
  return { alwaysKeys: withoutAlways, fallbackKeys: withoutFallback };
}

/** True when a Play Actions list key is present in form/API values (including an intentional empty list). */
function isPlayActionsListPresent(raw: unknown): boolean {
  return raw !== undefined && raw !== null;
}

/**
 * Resolve placeholder Always list.
 *
 * Once Always or Fallback has been persisted (including `[]`), trust Always so all-Off stays Off.
 * Only when both keys are still unset, fall back to the legacy ALSO list for pre-migration upgrades.
 */
function resolvePlaceholderAlwaysKeysForUi(
  alwaysRaw: unknown,
  legacyAlsoRaw: unknown,
  instances: ArrInstanceDraft[],
  fallbackRaw?: unknown,
): string[] {
  if (isPlayActionsListPresent(alwaysRaw) || isPlayActionsListPresent(fallbackRaw)) {
    return resolveAlsoInstanceKeysForUi(alwaysRaw, instances);
  }
  return resolveAlsoInstanceKeysForUi(legacyAlsoRaw, instances);
}

function PlayActionsInstanceMatrix(props: {
  title: string;
  instances: ArrInstanceDraft[];
  enabled: boolean;
  brand: Brand;
  themeMode: ThemeMode;
  placeholderAlwaysKeys: string[];
  placeholderFallbackKeys: string[];
  realKeys: string[];
  onPlaceholderModesChange: (next: { alwaysKeys: string[]; fallbackKeys: string[] }) => void;
  onRealKeysChange: (keys: string[]) => void;
  realColumnNote?: string;
}) {
  if (!props.enabled || props.instances.length < 2) {
    return (
      <div className="min-w-0 flex h-full flex-col gap-2">
        <h4 className="text-[14px] font-semibold text-slate-300">{props.title}</h4>
        <p className="ui-field-description-compact">Not applicable, no second instance set up.</p>
      </div>
    );
  }

  const idPrefix = props.title.toLowerCase().includes("movie") ? "movie" : "tv";

  function setMode(key: string, mode: PlaceholderPlayMode) {
    props.onPlaceholderModesChange(
      applyPlaceholderPlayMode(key, mode, props.placeholderAlwaysKeys, props.placeholderFallbackKeys),
    );
  }

  function setRealMode(key: string, mode: RealFilePlayMode) {
    props.onRealKeysChange(toggleAlsoInstanceKey(props.realKeys, key, mode === "always"));
  }

  return (
    <div className="min-w-0 flex h-full flex-col gap-3">
      <h4 className="text-[14px] font-semibold text-slate-300">{props.title}</h4>
      <div className="hidden min-w-0 sm:block">
        {/* table-fixed + shared header height keep Movies/TV matrices aligned side-by-side */}
        <table className="w-full table-fixed border-collapse text-[13px]">
          <colgroup>
            <col />
            <col className="w-[7.5rem]" />
            <col className="w-[7.5rem]" />
          </colgroup>
          <thead>
            <tr className="border-b border-[#424753]/35 text-slate-400">
              <th scope="col" className="h-12 py-2 pr-3 text-left align-bottom font-semibold">
                Instance
              </th>
              <th scope="col" className="h-12 w-[7.5rem] px-1 py-2 text-center align-bottom font-semibold leading-snug">
                Placeholder
                <br />
                play
              </th>
              <th scope="col" className="h-12 w-[7.5rem] px-1 py-2 text-center align-bottom font-semibold leading-snug">
                Real
                <br />
                file
              </th>
            </tr>
          </thead>
          <tbody>
            {props.instances.map((inst) => {
              const key = normalizeInstanceKey(String(inst.instance_key || ""));
              if (!key) return null;
              const label = String(inst.label || key).trim() || key;
              const phMode = placeholderPlayModeForKey(
                key,
                props.placeholderAlwaysKeys,
                props.placeholderFallbackKeys,
              );
              const realMode: RealFilePlayMode = props.realKeys.includes(key) ? "always" : "off";
              return (
                <tr key={key} className="border-b border-[#424753]/20 last:border-0">
                  <td className="min-w-0 truncate py-2.5 pr-3 text-left font-medium text-slate-200" title={label}>
                    {label}
                  </td>
                  <td className="w-[8.25rem] px-1 py-2 text-center">
                    <BrandSelect
                      id={`${idPrefix}-ph-mode-${key}`}
                      ariaLabel={`Placeholder play for ${label}`}
                      fullWidth
                      size="sm"
                      value={phMode}
                      onChange={(v) => setMode(key, v as PlaceholderPlayMode)}
                      options={PLACEHOLDER_PLAY_MODE_OPTIONS}
                    />
                  </td>
                  <td className="w-[8.25rem] px-1 py-2 text-center">
                    <BrandSelect
                      id={`${idPrefix}-real-mode-${key}`}
                      ariaLabel={`Real file play for ${label}`}
                      fullWidth
                      size="sm"
                      value={realMode}
                      onChange={(v) => setRealMode(key, v as RealFilePlayMode)}
                      options={REAL_FILE_PLAY_MODE_OPTIONS}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <ul className="space-y-2 sm:hidden">
        {props.instances.map((inst) => {
          const key = normalizeInstanceKey(String(inst.instance_key || ""));
          if (!key) return null;
          const label = String(inst.label || key).trim() || key;
          const phMode = placeholderPlayModeForKey(
            key,
            props.placeholderAlwaysKeys,
            props.placeholderFallbackKeys,
          );
          const realMode: RealFilePlayMode = props.realKeys.includes(key) ? "always" : "off";
          return (
            <li
              key={key}
              className="rounded-lg border border-[#424753]/35 bg-[#0b111b]/40 px-3 py-2.5 space-y-2"
            >
              <div className="text-[14px] font-semibold text-slate-200">{label}</div>
              <label className="block text-[13px] text-slate-300">
                <span className="mb-1 block font-semibold text-slate-400">Placeholder play</span>
                <BrandSelect
                  fullWidth
                  size="sm"
                  ariaLabel={`Placeholder play for ${label}`}
                  value={phMode}
                  onChange={(v) => setMode(key, v as PlaceholderPlayMode)}
                  options={PLACEHOLDER_PLAY_MODE_OPTIONS}
                />
              </label>
              <label className="block text-[13px] text-slate-300">
                <span className="mb-1 block font-semibold text-slate-400">Real file</span>
                <BrandSelect
                  fullWidth
                  size="sm"
                  ariaLabel={`Real file play for ${label}`}
                  value={realMode}
                  onChange={(v) => setRealMode(key, v as RealFilePlayMode)}
                  options={REAL_FILE_PLAY_MODE_OPTIONS}
                />
              </label>
            </li>
          );
        })}
      </ul>
      {props.realColumnNote ? (
        <p className="ui-field-description-compact mt-auto min-h-[3.25rem]">{props.realColumnNote}</p>
      ) : (
        <div className="mt-auto min-h-[3.25rem]" aria-hidden />
      )}
    </div>
  );
}

const SHARED_PLACEHOLDER_CLEANUP_VALUES = new Set(["protect_siblings", "any_instance_has_file"]);

const SHARED_PLACEHOLDER_CLEANUP_HELP_RADARR: Record<string, string> = {
  protect_siblings:
    "When multiple Radarr instances share the same movie folder, placeholder files stay until every configured instance has a real file (or no longer needs the placeholder).",
  any_instance_has_file:
    "Once any Radarr instance has a real file for this movie, other instances will not recreate placeholders on sync, and stale placeholder files are removed from disk.",
};

const SHARED_PLACEHOLDER_CLEANUP_HELP_SONARR: Record<string, string> = {
  protect_siblings:
    "When multiple Sonarr instances share the same series folder, placeholder files stay until every configured instance has a real file (or no longer needs the placeholder).",
  any_instance_has_file:
    "Once any Sonarr instance has a real file for this episode, other instances will not recreate placeholders on sync, and stale placeholder files are removed from disk.",
};

/** Normalize dest paths the same way as destination map uniqueness checks. */
function normalizeSharedDestPath(path: string): string {
  let text = String(path || "")
    .trim()
    .replace(/\\/g, "/");
  while (text.includes("//")) {
    text = text.replace(/\/\//g, "/");
  }
  if (text.length > 1 && text.endsWith("/")) {
    text = text.replace(/\/+$/, "");
  }
  return text;
}

/**
 * True when shared placeholder cleanup is relevant for this Arr type.
 * No destination map rows: both instances share Library Root defaults.
 * With a map: only when two distinct instance keys map to the same dest folder.
 */
function arrInstancesSharePlaceholderFolder(values: FieldValueMap, arrType: "radarr" | "sonarr"): boolean {
  const raw = String(values.LIBRARY_DESTINATION_MAP_JSON || "").trim();
  let rows: Array<Record<string, unknown>> = [];
  if (raw) {
    try {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        rows = parsed.filter(
          (item) =>
            item &&
            typeof item === "object" &&
            String((item as Record<string, unknown>).arr_type || "")
              .trim()
              .toLowerCase() === arrType,
        ) as Array<Record<string, unknown>>;
      }
    } catch {
      rows = [];
    }
  }
  if (!rows.length) return true;
  const byDest = new Map<string, Set<string>>();
  for (const row of rows) {
    const dest = normalizeSharedDestPath(String(row.dest_folder || row.dest || "")).toLowerCase();
    const key = String(row.instance_key || "")
      .trim()
      .toLowerCase();
    if (!dest || !key) continue;
    const set = byDest.get(dest) || new Set<string>();
    set.add(key);
    byDest.set(dest, set);
  }
  for (const keys of byDest.values()) {
    if (keys.size >= 2) return true;
  }
  return false;
}

function sharedPlaceholderCleanupMode(values: FieldValueMap, key: string): string {
  const raw = String(values[key] ?? "protect_siblings").trim().toLowerCase();
  return SHARED_PLACEHOLDER_CLEANUP_VALUES.has(raw) ? raw : "protect_siblings";
}

function SharedPlaceholderCleanupColumn(props: {
  label: string;
  settingKey: string;
  enabled: boolean;
  values: FieldValueMap;
  onChange: (key: string, value: unknown) => void;
  brand: Brand;
  themeMode: ThemeMode;
  helpByMode: Record<string, string>;
  disabledHint: string;
}) {
  const mode = sharedPlaceholderCleanupMode(props.values, props.settingKey);
  return (
    <div className="min-w-0">
      <label className="block text-[14px] font-semibold text-slate-300 mb-1.5">{props.label}</label>
      <BrandSelect
        fullWidth
        className={props.enabled ? "" : "opacity-60"}
        value={props.enabled ? mode : "na"}
        onChange={(v) => props.onChange(props.settingKey, v)}
        disabled={!props.enabled}
        options={
          props.enabled
            ? [
                { value: "protect_siblings", label: "Remove when all instances have a real file" },
                { value: "any_instance_has_file", label: "Remove when any instance has a real file" },
              ]
            : [{ value: "na", label: "Not applicable" }]
        }
      />
      <p className="ui-field-description-compact mt-1.5">
        {props.enabled ? (props.helpByMode[mode] ?? props.helpByMode.protect_siblings) : props.disabledHint}
      </p>
    </div>
  );
}

function SharedPlaceholderCleanupPanel(props: {
  values: FieldValueMap;
  onChange: (key: string, value: unknown) => void;
  brand: Brand;
  themeMode: ThemeMode;
  canUseRadarrSecondaryBehavior: boolean;
  canUseSonarrSecondaryBehavior: boolean;
  /** Onboarding: always stack Movies/TV for readable select labels. Settings keeps side-by-side from sm. */
  stackColumns?: boolean;
}) {
  const columnsClass = props.stackColumns
    ? "grid grid-cols-1 gap-4"
    : "grid grid-cols-1 gap-4 sm:grid-cols-2 sm:gap-5";
  return (
    <div className={`${UI_SECTION_FRAME_CLASS} p-4 space-y-4`}>
      <div className="space-y-2">
        <p className="text-[12px] font-headline font-semibold uppercase tracking-wider text-white">
          Shared Placeholder Cleanup
        </p>
        <p className="ui-field-description leading-relaxed">
          When two instances share the same Placeholdarr folder (Library Root, or the same custom Library
          destination), pick when those placeholders are removed after a real file lands. If each instance has its
          own Library destination, this setting is unused; each folder is cleaned up on its own.
        </p>
      </div>
      <div className={columnsClass}>
        <SharedPlaceholderCleanupColumn
          label="Movies (Radarr)"
          settingKey="RADARR_SHARED_PLACEHOLDER_CLEANUP"
          enabled={props.canUseRadarrSecondaryBehavior && arrInstancesSharePlaceholderFolder(props.values, "radarr")}
          values={props.values}
          onChange={props.onChange}
          brand={props.brand}
          themeMode={props.themeMode}
          helpByMode={SHARED_PLACEHOLDER_CLEANUP_HELP_RADARR}
          disabledHint={
            !props.canUseRadarrSecondaryBehavior
              ? "Not applicable, no second Radarr instance set up."
              : "Not applicable. Your Radarr destinations do not share a Placeholdarr folder."
          }
        />
        <SharedPlaceholderCleanupColumn
          label="TV Shows (Sonarr)"
          settingKey="SONARR_SHARED_PLACEHOLDER_CLEANUP"
          enabled={props.canUseSonarrSecondaryBehavior && arrInstancesSharePlaceholderFolder(props.values, "sonarr")}
          values={props.values}
          onChange={props.onChange}
          brand={props.brand}
          themeMode={props.themeMode}
          helpByMode={SHARED_PLACEHOLDER_CLEANUP_HELP_SONARR}
          disabledHint={
            !props.canUseSonarrSecondaryBehavior
              ? "Not applicable, no second Sonarr instance set up."
              : "Not applicable. Your Sonarr destinations do not share a Placeholdarr folder."
          }
        />
      </div>
    </div>
  );
}


function ArrMultiInstanceBehaviorStack(props: {
  values: FieldValueMap;
  onChange: (key: string, value: unknown) => void;
  brand: Brand;
  themeMode: ThemeMode;
  accent: BrandAccent;
  canUseRadarrSecondaryBehavior: boolean;
  canUseSonarrSecondaryBehavior: boolean;
  canUseAnySecondaryBehavior: boolean;
  radarrInstances: ArrInstanceDraft[];
  sonarrInstances: ArrInstanceDraft[];
  /** Settings only: jump to ARR Integrations to reorder Fallback tries. */
  onOpenArrIntegrations?: () => void;
  /** Onboarding: stack Movies/TV columns for readable controls. Settings keeps side-by-side from sm. */
  stackColumns?: boolean;
}) {
  const {
    canUseRadarrSecondaryBehavior,
    canUseSonarrSecondaryBehavior,
    canUseAnySecondaryBehavior,
    radarrInstances,
    sonarrInstances,
  } = props;
  const matrixColumnsClass = props.stackColumns
    ? "grid grid-cols-1 items-start gap-4"
    : "grid grid-cols-1 items-start gap-4 sm:grid-cols-2 sm:items-stretch sm:gap-5";
  const movieAlwaysKeys = resolvePlaceholderAlwaysKeysForUi(
    props.values.MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES,
    props.values.MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES,
    radarrInstances,
    props.values.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
  );
  const movieFallbackKeys = canUseRadarrSecondaryBehavior
    ? resolveAlsoInstanceKeysForUi(props.values.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES, radarrInstances).filter(
        (key) => !movieAlwaysKeys.includes(key),
      )
    : [];
  const movieRealKeys = resolveAlsoInstanceKeysForUi(
    props.values.MOVIE_PLAY_REAL_ALSO_INSTANCES,
    radarrInstances,
  );
  const tvAlwaysKeys = resolvePlaceholderAlwaysKeysForUi(
    props.values.TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES,
    props.values.TV_PLAY_PLACEHOLDER_ALSO_INSTANCES,
    sonarrInstances,
    props.values.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
  );
  const tvFallbackKeys = canUseSonarrSecondaryBehavior
    ? resolveAlsoInstanceKeysForUi(props.values.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES, sonarrInstances).filter(
        (key) => !tvAlwaysKeys.includes(key),
      )
    : [];
  const tvRealKeys = resolveAlsoInstanceKeysForUi(
    props.values.TV_PLAY_REAL_ALSO_INSTANCES,
    sonarrInstances,
  );
  const hasFallback =
    (canUseRadarrSecondaryBehavior && movieFallbackKeys.length > 0) ||
    (canUseSonarrSecondaryBehavior && tvFallbackKeys.length > 0);

  return (
    <div className="space-y-6">
      <div className={`${UI_SECTION_FRAME_CLASS} p-4 space-y-4`}>
        <div className="space-y-2">
          <p className="text-[12px] font-headline font-semibold uppercase tracking-wider text-white">
            Play Actions
          </p>
          <div className="ui-field-description leading-relaxed">
            <p className="mb-2">
              When the library path is clear, the path-matched Arr is always included. Each control chooses whether that
              instance is also actioned (monitor and/or search, per your destination filters). Ambiguous plays follow
              Placeholder play.
            </p>
            <ul className="list-disc space-y-1.5 pl-5">
              <li>
                <span className="font-semibold text-slate-300">Off</span>: do not action this instance in addition to the
                path-matched Arr.
              </li>
              <li>
                <span className="font-semibold text-slate-300">Always</span>: also action this instance in addition to the
                path-matched Arr.
              </li>
              <li>
                <span className="font-semibold text-slate-300">Fallback</span>: also action this instance only when the
                path-matched Arr does not have the title, or its action does not resolve within the timeout. Multiple
                Fallback instances are tried in the order shown in the matrix (same as order set in{" "}
                {props.onOpenArrIntegrations ? (
                  <button
                    type="button"
                    onClick={props.onOpenArrIntegrations}
                    className="font-medium text-slate-200 underline underline-offset-2 transition hover:text-white"
                  >
                    ARR Integrations
                  </button>
                ) : (
                  "ARR Integrations"
                )}
                ).
              </li>
            </ul>
          </div>
        </div>
        <div className={matrixColumnsClass}>
          <PlayActionsInstanceMatrix
            title="Movies (Radarr)"
            instances={[...radarrInstances].sort((a, b) => a.priority - b.priority)}
            enabled={canUseRadarrSecondaryBehavior}
            brand={props.brand}
            themeMode={props.themeMode}
            placeholderAlwaysKeys={movieAlwaysKeys}
            placeholderFallbackKeys={movieFallbackKeys}
            realKeys={movieRealKeys}
            onPlaceholderModesChange={({ alwaysKeys, fallbackKeys }) => {
              props.onChange("MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES", alwaysKeys);
              props.onChange("MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES", fallbackKeys);
            }}
            onRealKeysChange={(keys) => props.onChange("MOVIE_PLAY_REAL_ALSO_INSTANCES", keys)}
            realColumnNote="Movies: Real file · Always is only useful when another Radarr still needs the title."
          />
          <PlayActionsInstanceMatrix
            title="TV Shows (Sonarr)"
            instances={[...sonarrInstances].sort((a, b) => a.priority - b.priority)}
            enabled={canUseSonarrSecondaryBehavior}
            brand={props.brand}
            themeMode={props.themeMode}
            placeholderAlwaysKeys={tvAlwaysKeys}
            placeholderFallbackKeys={tvFallbackKeys}
            realKeys={tvRealKeys}
            onPlaceholderModesChange={({ alwaysKeys, fallbackKeys }) => {
              props.onChange("TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES", alwaysKeys);
              props.onChange("TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES", fallbackKeys);
            }}
            onRealKeysChange={(keys) => props.onChange("TV_PLAY_REAL_ALSO_INSTANCES", keys)}
            realColumnNote="TV: Real file · Always also runs Lookahead on that Sonarr (Search mode and range still apply)."
          />
        </div>
        {canUseAnySecondaryBehavior ? (
          <div
            className={`space-y-2 rounded-xl border px-4 py-4 ${
              hasFallback
                ? "border-[#424753]/50 bg-[#0b111b]/45"
                : "border-[#424753]/30 bg-[#0b111b]/40 opacity-60"
            }`}
          >
            <p className="text-[12px] font-headline font-semibold uppercase tracking-wider text-white">
              Fallback timeout
            </p>
            <p className="ui-field-description-compact">
              After actioning the path-matched Arr, wait this long before trying instances set to Fallback. Immediate try
              still happens when the preferred Arr does not have the title. Adjust this based on how long typical Arr
              jobs take in your environment for quicker fallback.
            </p>
            <label className="block text-[14px] font-semibold text-slate-200" htmlFor="playback-fallback-timeout">
              Minutes
              <input
                id="playback-fallback-timeout"
                className={`mt-2 block w-24 bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[15px] tabular-nums tracking-tight text-slate-200 outline-none transition-colors disabled:cursor-not-allowed ${getBrandFocusClass(props.brand, props.themeMode)}`}
                type="text"
                inputMode="numeric"
                maxLength={3}
                autoComplete="off"
                disabled={!hasFallback}
                title={
                  hasFallback
                    ? undefined
                    : "Set at least one instance to Fallback to edit this timeout"
                }
                value={(() => {
                  const raw = props.values.PLAYBACK_FALLBACK_TIMEOUT_MINUTES;
                  const digits = String(raw ?? "").replace(/\D/g, "").slice(0, 3);
                  if (digits.length > 0) return digits;
                  return raw === undefined || raw === null || String(raw).trim() === "" ? "30" : "";
                })()}
                onChange={(e) => {
                  const d = e.target.value.replace(/\D/g, "").slice(0, 3);
                  props.onChange("PLAYBACK_FALLBACK_TIMEOUT_MINUTES", d);
                }}
              />
            </label>
          </div>
        ) : null}
      </div>
      <SharedPlaceholderCleanupPanel
        values={props.values}
        onChange={props.onChange}
        brand={props.brand}
        themeMode={props.themeMode}
        canUseRadarrSecondaryBehavior={canUseRadarrSecondaryBehavior}
        canUseSonarrSecondaryBehavior={canUseSonarrSecondaryBehavior}
        stackColumns={props.stackColumns}
      />
    </div>
  );
}

function buildPersistableSettingsValues(values: FieldValueMap, payload: SettingsPayload | null) {
  const allowedKeys = new Set<string>(
    payload ? payload.sections.flatMap((section) => section.fields.map((field) => field.key)) : Object.keys(values),
  );
  const cleaned: FieldValueMap = {};

  Object.entries(values).forEach(([key, value]) => {
    if (allowedKeys.has(key) && !key.startsWith("WIZARD_")) {
      cleaned[key] = value;
    }
  });

  const instances = parseArrInstancesFromValues(cleaned);
  const radarrInstances = instances.filter((item) => item.arr_type === "radarr");
  const sonarrInstances = instances.filter((item) => item.arr_type === "sonarr");
  const hasRadarrSecondary = radarrInstances.length > 1;
  const hasSonarrSecondary = sonarrInstances.length > 1;

  // Only normalize Play Actions when multi-instance applies. Single-instance saves must not
  // persist empty lists (or flip ENABLE off), or adding a second Arr later looks intentionally Off.
  let movieFallbackForEnable: string[] | null = null;
  let tvFallbackForEnable: string[] | null = null;
  if (hasRadarrSecondary) {
    const movieAlways = resolvePlaceholderAlwaysKeysForUi(
      cleaned.MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES,
      cleaned.MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES,
      radarrInstances,
      cleaned.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
    );
    const movieFallback = resolveAlsoInstanceKeysForUi(
      cleaned.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
      radarrInstances,
    ).filter((key) => !movieAlways.includes(key));
    const movieRealAlso = resolveAlsoInstanceKeysForUi(
      cleaned.MOVIE_PLAY_REAL_ALSO_INSTANCES,
      radarrInstances,
    );
    cleaned.MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES = movieAlways;
    cleaned.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES = movieFallback;
    cleaned.MOVIE_PLAY_REAL_ALSO_INSTANCES = movieRealAlso;
    cleaned.MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES = movieAlways;
    movieFallbackForEnable = movieFallback;
  } else {
    delete cleaned.MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES;
    delete cleaned.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES;
    delete cleaned.MOVIE_PLAY_REAL_ALSO_INSTANCES;
    delete cleaned.MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES;
  }
  if (hasSonarrSecondary) {
    const tvAlways = resolvePlaceholderAlwaysKeysForUi(
      cleaned.TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES,
      cleaned.TV_PLAY_PLACEHOLDER_ALSO_INSTANCES,
      sonarrInstances,
      cleaned.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
    );
    const tvFallback = resolveAlsoInstanceKeysForUi(
      cleaned.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
      sonarrInstances,
    ).filter((key) => !tvAlways.includes(key));
    const tvRealAlso = resolveAlsoInstanceKeysForUi(cleaned.TV_PLAY_REAL_ALSO_INSTANCES, sonarrInstances);
    cleaned.TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES = tvAlways;
    cleaned.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES = tvFallback;
    cleaned.TV_PLAY_REAL_ALSO_INSTANCES = tvRealAlso;
    cleaned.TV_PLAY_PLACEHOLDER_ALSO_INSTANCES = tvAlways;
    cleaned.TV_CROSS_INSTANCE_LOOKAHEAD = tvRealAlso;
    tvFallbackForEnable = tvFallback;
  } else {
    delete cleaned.TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES;
    delete cleaned.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES;
    delete cleaned.TV_PLAY_REAL_ALSO_INSTANCES;
    delete cleaned.TV_PLAY_PLACEHOLDER_ALSO_INSTANCES;
    delete cleaned.TV_CROSS_INSTANCE_LOOKAHEAD;
  }
  if (hasRadarrSecondary || hasSonarrSecondary) {
    const movieFb =
      movieFallbackForEnable ??
      resolveAlsoInstanceKeysForUi(values.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES, radarrInstances);
    const tvFb =
      tvFallbackForEnable ??
      resolveAlsoInstanceKeysForUi(values.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES, sonarrInstances);
    cleaned.ENABLE_PLAYBACK_FALLBACK_SEARCH = movieFb.length > 0 || tvFb.length > 0;
  } else {
    delete cleaned.ENABLE_PLAYBACK_FALLBACK_SEARCH;
  }
  const radarrSharedCleanupMode = String(cleaned.RADARR_SHARED_PLACEHOLDER_CLEANUP ?? "protect_siblings")
    .trim()
    .toLowerCase();
  const sonarrSharedCleanupMode = String(cleaned.SONARR_SHARED_PLACEHOLDER_CLEANUP ?? "protect_siblings")
    .trim()
    .toLowerCase();
  cleaned.RADARR_SHARED_PLACEHOLDER_CLEANUP = hasRadarrSecondary
    ? SHARED_PLACEHOLDER_CLEANUP_VALUES.has(radarrSharedCleanupMode)
      ? radarrSharedCleanupMode
      : "protect_siblings"
    : "protect_siblings";
  cleaned.SONARR_SHARED_PLACEHOLDER_CLEANUP = hasSonarrSecondary
    ? SHARED_PLACEHOLDER_CLEANUP_VALUES.has(sonarrSharedCleanupMode)
      ? sonarrSharedCleanupMode
      : "protect_siblings"
    : "protect_siblings";

  if ("PLACEHOLDER_STATUS_PROJECTION_MODE" in cleaned) {
    const pm = String(cleaned.PLACEHOLDER_STATUS_PROJECTION_MODE ?? "both").trim().toLowerCase();
    if (pm === "off" || !["summary", "title", "both"].includes(pm)) {
      cleaned.PLACEHOLDER_STATUS_PROJECTION_MODE = "both";
    }
  }

  if ("PLACEHOLDER_POSTER_BANNER_POSITION" in cleaned) {
    const pos = String(cleaned.PLACEHOLDER_POSTER_BANNER_POSITION ?? "top").trim().toLowerCase();
    cleaned.PLACEHOLDER_POSTER_BANNER_POSITION = pos === "bottom" ? "bottom" : "top";
  }

  if ("PLACEHOLDER_POSTER_BADGE_POSITION" in cleaned) {
    const pos = String(cleaned.PLACEHOLDER_POSTER_BADGE_POSITION ?? "bottom_right")
      .trim()
      .toLowerCase()
      .replace(/-/g, "_");
    cleaned.PLACEHOLDER_POSTER_BADGE_POSITION = [
      "bottom_right",
      "bottom_left",
      "top_right",
      "top_left",
    ].includes(pos)
      ? pos
      : "bottom_right";
  }

  return cleaned;
}

function ArrInstancesEditor(props: {
  values: FieldValueMap;
  onValueChange: (key: string, value: unknown) => void;
  accent: BrandAccent;
  onPrimaryTestStatusChange?: (arrType: "radarr" | "sonarr", ok: boolean) => void;
  onSecondaryTestStatusChange?: (arrType: "radarr" | "sonarr", ok: boolean) => void;
  integrationsStatus?: IntegrationsStatusResponse | null;
  onIntegrationsStatusRefresh?: () => Promise<void> | void;
  /** "slots" = Overseerr-style dashed placeholders + slide-over editor (onboarding). */
  layout?: "cards" | "slots";
}) {
  const layout = props.layout ?? "cards";
  const [instances, setInstances] = useState<ArrInstanceDraft[]>(() => parseArrInstancesFromValues(props.values));
  const [testState, setTestState] = useState<Record<string, { ok: boolean; message: string }>>({});
  const [instanceKeyConflict, setInstanceKeyConflict] = useState<string | null>(null);
  const [primaryCache, setPrimaryCache] = useState<{ radarr: ArrInstanceDraft | null; sonarr: ArrInstanceDraft | null }>(() => {
    const parsed = parseArrInstancesFromValues(props.values);
    return {
      radarr: parsed.filter((item) => item.arr_type === "radarr")[0] || null,
      sonarr: parsed.filter((item) => item.arr_type === "sonarr")[0] || null,
    };
  });
  const [secondaryCache, setSecondaryCache] = useState<{ radarr: ArrInstanceDraft | null; sonarr: ArrInstanceDraft | null }>(() => {
    const parsed = parseArrInstancesFromValues(props.values);
    return {
      radarr: parsed.filter((item) => item.arr_type === "radarr")[1] || null,
      sonarr: parsed.filter((item) => item.arr_type === "sonarr")[1] || null,
    };
  });
  const [primaryEnabled, setPrimaryEnabled] = useState<{ radarr: boolean; sonarr: boolean }>(() => {
    const parsed = parseArrInstancesFromValues(props.values);
    return {
      radarr: parsed.filter((item) => item.arr_type === "radarr").length > 0,
      sonarr: parsed.filter((item) => item.arr_type === "sonarr").length > 0,
    };
  });
  const [secondaryEnabled, setSecondaryEnabled] = useState<{ radarr: boolean; sonarr: boolean }>(() => {
    const parsed = parseArrInstancesFromValues(props.values);
    return {
      radarr: parsed.filter((item) => item.arr_type === "radarr").length > 1,
      sonarr: parsed.filter((item) => item.arr_type === "sonarr").length > 1,
    };
  });

  const [primaryConnectionOk, setPrimaryConnectionOk] = useState<{ radarr: boolean; sonarr: boolean }>({
    radarr: false,
    sonarr: false,
  });
  const primaryGateOk = useMemo(
    () => ({
      radarr: primaryConnectionOk.radarr || arrPrimaryPersistedWithCredentials(props.values, "radarr"),
      sonarr: primaryConnectionOk.sonarr || arrPrimaryPersistedWithCredentials(props.values, "sonarr"),
    }),
    [primaryConnectionOk.radarr, primaryConnectionOk.sonarr, props.values],
  );
  const [slotPanel, setSlotPanel] = useState<{ arrType: "radarr" | "sonarr"; slotIndex: number; isNew?: boolean } | null>(null);
  const [disconnectDialog, setDisconnectDialog] = useState<{
    arrType: "radarr" | "sonarr";
    slotIndex: number;
    label: string;
  } | null>(null);
  const [slotMotion, setSlotMotion] = useState<null | {
    arrType: "radarr" | "sonarr";
    phase: "exiting" | "promoting";
    exitingSlot: number;
    promotedId: string;
    promotedLabel: string;
  }>(null);
  const slotMotionTimersRef = useRef<number[]>([]);
  const [webhookSetupDialog, setWebhookSetupDialog] = useState<{
    arrType: "radarr" | "sonarr";
    instance_key: string;
    instance_id: string;
    label: string;
  } | null>(null);
  const slotPanelSnapshotRef = useRef<string | null>(null);
  const slotPanelCaptureKeyRef = useRef<string>("");
  const [slotFooterTestBusy, setSlotFooterTestBusy] = useState(false);
  const [slotPanelTestPassed, setSlotPanelTestPassed] = useState(false);

  useEffect(() => {
    return () => {
      for (const id of slotMotionTimersRef.current) window.clearTimeout(id);
      slotMotionTimersRef.current = [];
    };
  }, []);

  // Keep editor slots in sync with form/server JSON whenever it changes and the
  // slide-over is closed. Stale primaryEnabled=false with empty local instances
  // was showing "Connect" even when ARR_INSTANCES_JSON still had saved rows.
  useEffect(() => {
    if (slotPanel) return;
    if (slotMotion) return;
    const parsed = parseArrInstancesFromValues(props.values);
    const radRows = parsed.filter((item) => item.arr_type === "radarr");
    const sonRows = parsed.filter((item) => item.arr_type === "sonarr");
    setInstances(parsed);
    setPrimaryEnabled({
      radarr: radRows.length > 0,
      sonarr: sonRows.length > 0,
    });
    setSecondaryEnabled({
      radarr: radRows.length > 1,
      sonarr: sonRows.length > 1,
    });
    setPrimaryCache((prev) => ({
      radarr: radRows[0] || prev.radarr,
      sonarr: sonRows[0] || prev.sonarr,
    }));
    setSecondaryCache((prev) => ({
      radarr: radRows[1] || prev.radarr,
      sonarr: sonRows[1] || prev.sonarr,
    }));
  }, [props.values.ARR_INSTANCES_JSON, slotPanel, slotMotion]);

  useEffect(() => {
    const rad = Boolean(secondaryEnabled.radarr);
    const son = Boolean(secondaryEnabled.sonarr);
    if (Boolean(props.values.WIZARD_RADARR_SECONDARY_ENABLED) !== rad) {
      props.onValueChange("WIZARD_RADARR_SECONDARY_ENABLED", rad);
    }
    if (Boolean(props.values.WIZARD_SONARR_SECONDARY_ENABLED) !== son) {
      props.onValueChange("WIZARD_SONARR_SECONDARY_ENABLED", son);
    }
    // Only re-sync when the secondary toggles change (or the stored wizard flags drift).
    // Do not depend on the whole `props` object: parent re-renders would rewrite flags every frame
    // and can starve Settings section switches while ARR Integrations is open.
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onValueChange identity changes every render
  }, [
    secondaryEnabled.radarr,
    secondaryEnabled.sonarr,
    props.values.WIZARD_RADARR_SECONDARY_ENABLED,
    props.values.WIZARD_SONARR_SECONDARY_ENABLED,
  ]);

  function update(next: ArrInstanceDraft[]) {
    const radarr = next.filter((item) => item.arr_type === "radarr").slice(0, ARR_INSTANCE_LIMIT_PER_TYPE);
    const sonarr = next.filter((item) => item.arr_type === "sonarr").slice(0, ARR_INSTANCE_LIMIT_PER_TYPE);
    const trimmed = [...radarr, ...sonarr];

    const labelClash = (rows: ArrInstanceDraft[], typeLabel: string) => {
      const seen = new Set<string>();
      for (const row of rows) {
        const label = String(row.label || "").trim().toLowerCase();
        if (!label) continue;
        if (seen.has(label)) {
          return `Two ${typeLabel} rows cannot share the same name. Give each instance a distinct name.`;
        }
        seen.add(label);
      }
      return null;
    };
    const tokenClash = (rows: ArrInstanceDraft[], typeLabel: string) => {
      const seen = new Set<string>();
      for (const row of rows) {
        const tokens = [
          normalizeInstanceKey(String(row.instance_key || inferDefaultKey(row.label, row.arr_type))),
          ...(row.instance_key_aliases || []).map((a) => normalizeInstanceKey(String(a || ""))),
        ].filter(Boolean);
        for (const t of tokens) {
          if (seen.has(t)) {
            return `Two ${typeLabel} rows cannot share the same instance key or alias (derived from the name). Give each instance a distinct name.`;
          }
          seen.add(t);
        }
      }
      return null;
    };

    const conflict =
      labelClash(radarr, "Radarr") ||
      labelClash(sonarr, "Sonarr") ||
      tokenClash(radarr, "Radarr") ||
      tokenClash(sonarr, "Sonarr");
    setInstanceKeyConflict(conflict);

    setInstances(trimmed);
    props.onValueChange("ARR_INSTANCES_JSON", serializeArrInstances(trimmed));
  }

  function defaultSlot(arrType: "radarr" | "sonarr", slotIndex: number): ArrInstanceDraft {
    const serviceName = arrType === "radarr" ? "Radarr" : "Sonarr";
    const label = slotIndex === 0 ? serviceName : `${serviceName} ${slotIndex + 1}`;
    const instanceKey = defaultInstanceKeyForSlot(arrType, slotIndex);
    return {
      id: `slot-${arrType}-${slotIndex}`,
      instance_id: newArrInstanceId(),
      label,
      arr_type: arrType,
      instance_key: instanceKey,
      url: "",
      api_key: "",
      api_key_saved: false,
      priority: slotIndex,
    };
  }

  function getTypeRows(arrType: "radarr" | "sonarr"): ArrInstanceDraft[] {
    return instances.filter((item) => item.arr_type === arrType).slice(0, ARR_INSTANCE_LIMIT_PER_TYPE);
  }

  function upsertSlot(arrType: "radarr" | "sonarr", slotIndex: number, patch: Partial<ArrInstanceDraft>) {
    const typeRows = getTypeRows(arrType);
    const otherRows = instances.filter((item) => item.arr_type !== arrType);
    while (typeRows.length <= slotIndex) {
      typeRows.push(defaultSlot(arrType, typeRows.length));
    }
    const target = typeRows[slotIndex] || defaultSlot(arrType, slotIndex);
    const merged = { ...target, ...patch };
    if (Object.prototype.hasOwnProperty.call(patch, "label") || Object.prototype.hasOwnProperty.call(patch, "instance_key")) {
      // Label edits must re-slug the key (do not keep the prior key via `old || fromLabel`).
      // Explicit instance_key edits win when both are present.
      const keySource = Object.prototype.hasOwnProperty.call(patch, "instance_key")
        ? String(patch.instance_key || merged.label || "")
        : String(inferDefaultKey(merged.label, arrType) || "");
      const key =
        normalizeInstanceKey(keySource) ||
        defaultInstanceKeyForSlot(arrType, slotIndex);
      merged.instance_key = key;
      // Keep instance_id forever once assigned; rename must not mint a new identity.
      if (!String(merged.instance_id || "").trim()) {
        merged.instance_id = newArrInstanceId();
      }
    }
    typeRows[slotIndex] = merged;
    if (Object.prototype.hasOwnProperty.call(patch, "url") || Object.prototype.hasOwnProperty.call(patch, "api_key")) {
      setTestState((prev) => {
        const next = { ...prev };
        delete next[merged.id];
        return next;
      });
    }
    if (slotIndex === 0 && (Object.prototype.hasOwnProperty.call(patch, "url") || Object.prototype.hasOwnProperty.call(patch, "api_key"))) {
      setPrimaryConnectionOk((prev) => ({ ...prev, [arrType]: false }));
      props.onPrimaryTestStatusChange?.(arrType, false);
      props.onSecondaryTestStatusChange?.(arrType, false);
    }
    if (slotIndex === 1 && (Object.prototype.hasOwnProperty.call(patch, "url") || Object.prototype.hasOwnProperty.call(patch, "api_key"))) {
      props.onSecondaryTestStatusChange?.(arrType, false);
    }
    update([...otherRows, ...typeRows]);
  }

  function setPrimary(arrType: "radarr" | "sonarr", enabled: boolean) {
    const typeRows = getTypeRows(arrType);
    const otherRows = instances.filter((item) => item.arr_type !== arrType);
    if (!enabled) {
      // Removing Slot 1 must not wipe Slot 2+. Promote remaining rows upward so
      // disconnecting primary leaves the other servers intact (still unsaved until Save).
      setPrimaryCache((prev) => ({ ...prev, [arrType]: typeRows[0] || prev[arrType] }));
      const remaining = typeRows.slice(1).map((row, idx) => ({
        ...row,
        priority: idx,
        id: `slot-${arrType}-${idx}`,
      }));
      setSecondaryCache((prev) => ({ ...prev, [arrType]: remaining[1] || typeRows[1] || prev[arrType] }));
      setPrimaryEnabled((prev) => ({ ...prev, [arrType]: remaining.length > 0 }));
      setSecondaryEnabled((prev) => ({ ...prev, [arrType]: remaining.length > 1 }));
      setPrimaryConnectionOk((prev) => ({ ...prev, [arrType]: false }));
      props.onPrimaryTestStatusChange?.(arrType, false);
      if (remaining.length <= 1) {
      props.onSecondaryTestStatusChange?.(arrType, false);
      }
      update([...otherRows, ...remaining]);
      return;
    }

    const primary = withFreshInstanceIdIfNeeded(
      typeRows[0] ?? primaryCache[arrType] ?? defaultSlot(arrType, 0),
      typeRows,
    );
    setPrimaryEnabled((prev) => ({ ...prev, [arrType]: true }));
    update([...otherRows, { ...primary }]);
  }

  function setSecondary(arrType: "radarr" | "sonarr", enabled: boolean) {
    if (enabled && (!primaryEnabled[arrType] || !primaryGateOk[arrType])) return;
    const typeRows = getTypeRows(arrType);
    const otherRows = instances.filter((item) => item.arr_type !== arrType);
    if (!enabled) {
      // Removing Slot 2 keeps Slot 3+ and shifts them up (do not wipe overflow seats).
      setSecondaryCache((prev) => ({ ...prev, [arrType]: typeRows[1] || prev[arrType] }));
      const kept = [typeRows[0], ...typeRows.slice(2)]
        .filter(Boolean)
        .map((row, idx) => ({
          ...row!,
          priority: idx,
          id: `slot-${arrType}-${idx}`,
        }));
      setSecondaryEnabled((prev) => ({ ...prev, [arrType]: kept.length > 1 }));
      props.onSecondaryTestStatusChange?.(arrType, false);
      update([...otherRows, ...kept]);
      return;
    }
    // Ensure primary exists before adding secondary
    const primary = typeRows[0] ?? defaultSlot(arrType, 0);
    // Prefer a fresh UUID when cache still holds a removed row whose instance_id
    // was later adopted by the surviving slot (URL transplant / remove+re-add).
    const secondary = withFreshInstanceIdIfNeeded(
      typeRows[1] ?? secondaryCache[arrType] ?? defaultSlot(arrType, 1),
      [primary, ...typeRows],
    );
    setSecondaryEnabled((prev) => ({ ...prev, [arrType]: true }));
    update([...otherRows, primary, { ...secondary }]);
  }

  /** If a restored draft reuses an instance_id already on another row, mint a new UUID. */
  function withFreshInstanceIdIfNeeded(
    draft: ArrInstanceDraft,
    occupied: ArrInstanceDraft[],
  ): ArrInstanceDraft {
    const id = String(draft.instance_id || "").trim().toLowerCase();
    if (!id) {
      return { ...draft, instance_id: newArrInstanceId() };
    }
    const clash = occupied.some(
      (row) =>
        row !== draft &&
        String(row.instance_id || "").trim().toLowerCase() === id &&
        String(row.id || "") !== String(draft.id || ""),
    );
    if (!clash) return draft;
    return {
      ...draft,
      instance_id: newArrInstanceId(),
      instance_key_aliases: [],
    };
  }

  function beginAddAtSlot(arrType: "radarr" | "sonarr", slotIndex: number) {
    if (slotMotion) return;
    const existing = getTypeRows(arrType);
    if (slotIndex !== existing.length || slotIndex >= ARR_INSTANCE_LIMIT_PER_TYPE) return;
    if (slotIndex >= 1 && (!primaryEnabled[arrType] || !primaryGateOk[arrType])) return;
    if (slotIndex === 0) {
      setPrimary(arrType, true);
      openSlotPanel({ arrType, slotIndex: 0, isNew: true });
      return;
    }
    if (slotIndex === 1) {
      setSecondary(arrType, true);
      openSlotPanel({ arrType, slotIndex: 1, isNew: true });
      return;
    }
    const draft = withFreshInstanceIdIfNeeded(defaultSlot(arrType, slotIndex), existing);
    setInstances([...instances.filter((item) => item.arr_type !== arrType), ...existing, draft]);
    openSlotPanel({ arrType, slotIndex, isNew: true });
  }

  function gridShiftClass(fromIndex: number): string {
    // Vertical rails: every lower occupied seat steps up one row.
    if (fromIndex >= 1) return "arr-slot-shift-up";
    return "";
  }

  function moveInstanceSlot(arrType: "radarr" | "sonarr", fromIndex: number, direction: -1 | 1) {
    const typeRows = [...getTypeRows(arrType)];
    const toIndex = fromIndex + direction;
    if (fromIndex < 0 || toIndex < 0 || toIndex >= typeRows.length || fromIndex >= typeRows.length) return;
    const [moved] = typeRows.splice(fromIndex, 1);
    typeRows.splice(toIndex, 0, moved);
    const remapped = typeRows.map((row, idx) => ({
      ...row,
      priority: idx,
    }));
    setPrimaryEnabled((prev) => ({ ...prev, [arrType]: remapped.length >= 1 }));
    setSecondaryEnabled((prev) => ({ ...prev, [arrType]: remapped.length >= 2 }));
    setSlotPanel((panel) => {
      if (!panel || panel.arrType !== arrType) return panel;
      if (panel.slotIndex === fromIndex) return { ...panel, slotIndex: toIndex, isNew: false };
      if (panel.slotIndex === toIndex) return { ...panel, slotIndex: fromIndex, isNew: false };
      return panel;
    });
    update([...instances.filter((item) => item.arr_type !== arrType), ...remapped]);
  }

  function instanceReorderControls(arrType: "radarr" | "sonarr", slotIndex: number, connectedCount: number) {
    // Always render the control column so filled cards keep a stable width/height
    // whether one or many instances are connected.
    const canReorder = connectedCount >= 2;
    const canUp = canReorder && slotIndex > 0;
    const canDown = canReorder && slotIndex < connectedCount - 1;
    return (
      <div className="flex shrink-0 flex-col justify-center gap-1" role="group" aria-label="Change search priority">
        <button
          type="button"
          disabled={!canUp}
          onClick={() => moveInstanceSlot(arrType, slotIndex, -1)}
          className={`relative z-10 inline-flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-md border transition ${
            canUp
              ? "border-white/15 bg-white/[0.05] text-slate-200 hover:border-white/25 hover:bg-white/[0.09]"
              : "cursor-not-allowed border-white/[0.06] bg-transparent text-slate-600"
          }`}
          title={canReorder ? "Move earlier in search/fallback order" : "Connect another instance to reorder"}
          aria-label="Move earlier in search priority"
        >
          <span className="material-symbols-outlined leading-none" style={{ fontSize: 18 }}>
            keyboard_arrow_up
          </span>
        </button>
        <button
          type="button"
          disabled={!canDown}
          onClick={() => moveInstanceSlot(arrType, slotIndex, 1)}
          className={`relative z-10 inline-flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-md border transition ${
            canDown
              ? "border-white/15 bg-white/[0.05] text-slate-200 hover:border-white/25 hover:bg-white/[0.09]"
              : "cursor-not-allowed border-white/[0.06] bg-transparent text-slate-600"
          }`}
          title={canReorder ? "Move later in search/fallback order" : "Connect another instance to reorder"}
          aria-label="Move later in search priority"
        >
          <span className="material-symbols-outlined leading-none" style={{ fontSize: 18 }}>
            keyboard_arrow_down
          </span>
        </button>
      </div>
    );
  }

  function arrSlotWarning(item: ArrInstanceDraft): { title: string; message: string } | null {
    if (arrInstanceMissingApiKey(item)) {
      return { title: ARR_MISSING_API_KEY_MESSAGE, message: ARR_MISSING_API_KEY_MESSAGE };
    }
    const statusId = String(item.instance_id || item.id || "").toLowerCase();
    const remote = props.integrationsStatus?.arr?.[statusId];
    if (remote?.ok === false) {
      const message = remote.message || "Connection failed. Open Configure and Test to clear.";
      return { title: message, message };
    }
    const local = testState[item.id];
    if (local && !local.ok && local.message !== "Testing...") {
      return { title: local.message, message: local.message };
    }
    return null;
  }

  async function runTest(item: ArrInstanceDraft, arrType: "radarr" | "sonarr", slotIndex: number) {
    setTestState((prev) => ({ ...prev, [item.id]: { ok: true, message: "Testing..." } }));
    let result: { ok: boolean; message: string };
    try {
      result = await testIntegrationConnection({
        service: item.arr_type,
        url: String(item.url || ""),
        credential: String(item.api_key || ""),
        instance_id: String(item.instance_id || item.id || ""),
      });
    } catch (err) {
      result = {
        ok: false,
        message: err instanceof Error ? err.message : String(err),
      };
    }
    setTestState((prev) => ({ ...prev, [item.id]: result }));
    void props.onIntegrationsStatusRefresh?.();
    if (slotIndex === 0 && primaryEnabled[arrType]) {
      setPrimaryConnectionOk((prev) => ({ ...prev, [arrType]: Boolean(result.ok) }));
      props.onPrimaryTestStatusChange?.(arrType, Boolean(result.ok));
      if (!result.ok) props.onSecondaryTestStatusChange?.(arrType, false);
    }
    if (slotIndex === 1 && secondaryEnabled[arrType]) {
      props.onSecondaryTestStatusChange?.(arrType, Boolean(result.ok));
    }
    return result;
  }

  const byType = {
    radarr: getTypeRows("radarr"),
    sonarr: getTypeRows("sonarr"),
  };

  function slotFor(arrType: "radarr" | "sonarr", slotIndex: number): ArrInstanceDraft {
    return byType[arrType][slotIndex] || defaultSlot(arrType, slotIndex);
  }

  function openSlotPanel(next: { arrType: "radarr" | "sonarr"; slotIndex: number; isNew?: boolean }) {
    setSlotPanelTestPassed(false);
    setSlotFooterTestBusy(false);
    const item = slotFor(next.arrType, next.slotIndex);
    setTestState((prev) => {
      if (!prev[item.id]) return prev;
      const nextState = { ...prev };
      delete nextState[item.id];
      return nextState;
    });
    setSlotPanel({ ...next, isNew: Boolean(next.isNew) });
  }

  function instanceWebhookUrls(instance_id: string, instance_key: string) {
    const origin = resolveWebhookDisplayOrigin(props.values);
    return buildArrInstanceWebhookUrls(origin, instance_id, instance_key, resolveWebhookApiKey(props.values));
  }

  function onSlotPanelSaveClick() {
    if (!slotPanel) return;
    const snap = slotFor(slotPanel.arrType, slotPanel.slotIndex);
    const credsOk = Boolean(
      String(snap.url || "").trim() && (String(snap.api_key || "").trim() || snap.api_key_saved),
    );
    const rawSnap = slotPanelSnapshotRef.current;
    let prevNorm = "";
    if (rawSnap != null) {
      try {
        const parsed = JSON.parse(rawSnap) as ArrInstanceDraft[];
        if (Array.isArray(parsed)) {
          const typeRows = parsed.filter((item) => item.arr_type === slotPanel.arrType).slice(0, ARR_INSTANCE_LIMIT_PER_TYPE);
          const prevUrl = String(typeRows[slotPanel.slotIndex]?.url || "").trim();
          prevNorm = normalizeArrInstanceUrlForDedupe(prevUrl);
        }
      } catch {
        prevNorm = "";
      }
    } else if (!slotPanel.isNew) {
      prevNorm = normalizeArrInstanceUrlForDedupe(String(snap.url || "").trim());
    }
    const currNorm = normalizeArrInstanceUrlForDedupe(String(snap.url || "").trim());
    const urlChanged = prevNorm !== currNorm;
    handleSlotPanelSave();
    if (credsOk && urlChanged) {
      setWebhookSetupDialog({
        arrType: snap.arr_type,
        instance_key: normalizeInstanceKey(String(snap.instance_key || "")),
        instance_id: String(snap.instance_id || ""),
        label: String(snap.label || ""),
      });
    }
  }

  function clearSlotMotionTimers() {
    for (const id of slotMotionTimersRef.current) window.clearTimeout(id);
    slotMotionTimersRef.current = [];
  }

  function applyDisconnectInstance(arrType: "radarr" | "sonarr", slotIndex: number) {
    if (slotIndex === 0) {
      setPrimary(arrType, false);
    } else {
      const previous = getTypeRows(arrType);
      const typeRows = previous
        .filter((_, idx) => idx !== slotIndex)
        .map((row, idx) => ({
          ...row,
          priority: idx,
          id: `slot-${arrType}-${idx}`,
        }));
      if (slotIndex === 1) {
        setSecondaryCache((prev) => ({ ...prev, [arrType]: previous[1] || prev[arrType] }));
        props.onSecondaryTestStatusChange?.(arrType, false);
      }
      setSecondaryEnabled((prev) => ({ ...prev, [arrType]: typeRows.length > 1 }));
      update([...instances.filter((item) => item.arr_type !== arrType), ...typeRows]);
    }
    setSlotPanel((p) => {
      if (p?.arrType === arrType && p.slotIndex === slotIndex) {
        slotPanelSnapshotRef.current = null;
        slotPanelCaptureKeyRef.current = "";
        setSlotFooterTestBusy(false);
        return null;
      }
      return p;
    });
  }

  function confirmDisconnectInstance() {
    if (!disconnectDialog || slotMotion) return;
    const { arrType, slotIndex } = disconnectDialog;
    const typeRows = getTypeRows(arrType);
    const willPromote = slotIndex === 0 && typeRows.length > 1;
    const promoted = willPromote ? typeRows[1] : null;
    setDisconnectDialog(null);

    if (willPromote && promoted) {
      const promotedId = String(promoted.instance_id || promoted.id || "");
      const promotedLabel = String(promoted.label || "Slot 2").trim() || "Slot 2";
      clearSlotMotionTimers();
      setSlotMotion({
        arrType,
        phase: "exiting",
        exitingSlot: 0,
        promotedId,
        promotedLabel,
      });
      const exitMs = 380;
      const settleMs = 900;
      const t1 = window.setTimeout(() => {
        applyDisconnectInstance(arrType, 0);
        setSlotMotion({
          arrType,
          phase: "promoting",
          exitingSlot: 0,
          promotedId,
          promotedLabel,
        });
        const t2 = window.setTimeout(() => {
          setSlotMotion(null);
        }, settleMs);
        slotMotionTimersRef.current.push(t2);
      }, exitMs);
      slotMotionTimersRef.current.push(t1);
      return;
    }

    applyDisconnectInstance(arrType, slotIndex);
  }

  function restoreSlotPanelSnapshot() {
    const raw = slotPanelSnapshotRef.current;
    slotPanelSnapshotRef.current = null;
    if (raw == null) return;
    try {
      const parsed = JSON.parse(raw) as ArrInstanceDraft[];
      if (!Array.isArray(parsed)) return;
      setInstanceKeyConflict(null);
      setInstances(parsed);
      props.onValueChange("ARR_INSTANCES_JSON", serializeArrInstances(parsed));
    } catch {
      // ignore corrupt snapshot
    }
  }

  function handleSlotPanelCancel() {
    const panel = slotPanel;
    slotPanelCaptureKeyRef.current = "";
    setSlotFooterTestBusy(false);
    setSlotPanel(null);
    // "Connect …" enables primary/secondary and opens the editor with `isNew`. Closing without Save should
    // return to the dashed Connect card, not a half-added slot shell. Do not run `restoreSlotPanelSnapshot`
    // here for primary/secondary: the captured JSON can still include the empty row, which would fight
    // setPrimary(false) / setSecondary(false).
    if (panel?.isNew) {
      slotPanelSnapshotRef.current = null;
      if (panel.slotIndex === 0) {
        setPrimary(panel.arrType, false);
        return;
      }
      if (panel.slotIndex === 1) {
        setSecondary(panel.arrType, false);
        return;
      }
      // New additional instance: remove only that draft. Never call setSecondary(false) here; that used
      // to wipe an existing secondary when cancelling "Add another … instance".
      const typeRows = getTypeRows(panel.arrType).filter((_, idx) => idx !== panel.slotIndex);
      const otherRows = instances.filter((item) => item.arr_type !== panel.arrType);
      update([...otherRows, ...typeRows]);
      return;
    }
    restoreSlotPanelSnapshot();
  }

  function handleSlotPanelSave() {
    slotPanelSnapshotRef.current = null;
    slotPanelCaptureKeyRef.current = "";
    setSlotFooterTestBusy(false);
    setSlotPanel(null);
  }

  function card(
    item: ArrInstanceDraft,
    arrType: "radarr" | "sonarr",
    slotIndex: number,
    required: boolean,
    opts?: {
      showToggle?: boolean;
      enabled?: boolean;
      onToggle?: (enabled: boolean) => void;
      toggleDisabled?: boolean;
      toggleHint?: string;
      statusHint?: string;
    },
  ) {
    const status = testState[item.id];
    const isEnabled = opts?.enabled ?? true;
    const isDisabled = !isEnabled;
    const dupPeer = findDuplicateArrInstanceUrl(instances, item.id, String(item.url || ""));
    const namePeer = findDuplicateArrInstanceLabel(
      instances,
      item.id,
      arrType,
      String(item.label || ""),
    );
    const keyPeer = findDuplicateArrInstanceKeyToken(
      instances,
      item.id,
      arrType,
      String(item.instance_key || inferDefaultKey(item.label, arrType)),
      item.instance_key_aliases || [],
    );
    const identityBlocks = Boolean(dupPeer || namePeer || keyPeer);
    return (
      <div
        key={item.id}
        className={`rounded-xl border border-[var(--brand-accent-3)] bg-[color:color-mix(in_srgb,var(--brand-surface-panel)_92%,var(--brand-accent-3)_8%)] shadow-md shadow-black/15 overflow-hidden ${isDisabled ? "opacity-60" : ""}`}
      >
        <div className="p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex-1 min-w-0">
              <div className="flex items-center justify-between gap-2">
              <input
                  className="bg-transparent text-[16px] font-semibold text-white font-headline outline-none w-full min-w-0"
                value={item.label}
                onChange={(e) => {
                  const value = e.target.value;
                  upsertSlot(arrType, slotIndex, { label: value });
                }}
                  placeholder="Instance name (e.g. Sonarr, Sonarr 2)"
                disabled={isDisabled}
              />
                {(namePeer || keyPeer) && !isDisabled ? (
                  <span className="shrink-0 text-[12px] font-medium text-red-400">Name already in use</span>
                ) : null}
              </div>
              <div className="text-[13px] text-slate-400 mt-1">
                {item.arr_type.toUpperCase()} · Slot {slotIndex + 1}
              </div>
              {opts?.statusHint ? <div className="ui-field-description-compact mt-1">{opts.statusHint}</div> : null}
            </div>
            {opts?.showToggle ? (
              <label className={`flex items-center gap-2 select-none shrink-0 ${opts.toggleDisabled ? "cursor-not-allowed opacity-60" : "cursor-pointer"}`}>
                <span className="text-[13px] text-slate-300">Enabled</span>
                <ToggleSwitch
                  checked={isEnabled}
                  onChange={(v) => opts.onToggle?.(v)}
                  accentHex={props.accent.hex}
                  disabled={opts.toggleDisabled}
                  ariaLabel="Enabled"
                  size="sm"
                />
              </label>
            ) : null}
          </div>
          {opts?.toggleHint && opts.toggleDisabled ? <div className="ui-field-description-compact">{opts.toggleHint}</div> : null}
          <div>
            <div className="mb-1 flex items-baseline justify-between gap-2">
              <label className="block text-[13px] font-semibold text-slate-400">URL &amp; port</label>
              {dupPeer && !isDisabled ? (
                <span className="shrink-0 text-[12px] font-medium text-red-400">URL already in use</span>
              ) : null}
            </div>
            <input
              className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[14px] text-slate-200"
              value={item.url}
              onChange={(e) => upsertSlot(arrType, slotIndex, { url: e.target.value })}
              placeholder={arrType === "sonarr" ? "https://host:8989" : "https://host:7878"}
              disabled={isDisabled}
            />
          </div>
          <input
            className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[14px] text-slate-200"
            value={item.api_key}
            onChange={(e) => upsertSlot(arrType, slotIndex, { api_key: e.target.value })}
            placeholder={item.api_key_saved ? "Saved value retained unless overwritten" : "API key"}
            type="password"
            disabled={isDisabled}
          />
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void runTest(item, arrType, slotIndex)}
              className="px-3 py-1.5 rounded-md text-[14px] bg-[#252e3a] border border-[#424753]/40 text-slate-300"
              disabled={isDisabled || identityBlocks}
            >
              Test
            </button>
          </div>
          <div className="min-h-[2.25rem] text-[14px]" aria-live="polite">
            {status && status.message !== "Testing..." ? (
              <div className={`mt-1.5 ${status.ok ? "text-green-400" : "text-red-400"}`}>{status.message}</div>
            ) : status && status.message === "Testing..." ? (
              <div className="mt-1.5 flex items-center gap-1.5 text-slate-400">
                <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 14 }}>progress_activity</span>
                <span>Testing…</span>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  const slotPanelDupPeer = useMemo(() => {
    if (!slotPanel) return null;
    const it = slotFor(slotPanel.arrType, slotPanel.slotIndex);
    return findDuplicateArrInstanceUrl(instances, it.id, String(it.url || ""));
  }, [instances, slotPanel]);

  const slotPanelNamePeer = useMemo(() => {
    if (!slotPanel) return null;
    const it = slotFor(slotPanel.arrType, slotPanel.slotIndex);
    return findDuplicateArrInstanceLabel(
      instances,
      it.id,
      slotPanel.arrType,
      String(it.label || ""),
    );
  }, [instances, slotPanel]);

  const slotPanelKeyPeer = useMemo(() => {
    if (!slotPanel) return null;
    const it = slotFor(slotPanel.arrType, slotPanel.slotIndex);
    return findDuplicateArrInstanceKeyToken(
      instances,
      it.id,
      slotPanel.arrType,
      String(it.instance_key || inferDefaultKey(it.label, it.arr_type)),
      it.instance_key_aliases || [],
    );
  }, [instances, slotPanel]);

  const slotPanelItemForEffect = slotPanel ? slotFor(slotPanel.arrType, slotPanel.slotIndex) : null;
  const slotPanelConnectionKey = slotPanelItemForEffect
    ? `${slotPanelItemForEffect.id}:${String(slotPanelItemForEffect.url)}:${String(slotPanelItemForEffect.api_key)}`
    : "";

  useEffect(() => {
    if (!slotPanel) return;
    setSlotPanelTestPassed(false);
  }, [slotPanel?.arrType, slotPanel?.slotIndex, slotPanelConnectionKey]);

  useEffect(() => {
    if (!slotPanel) {
      setSlotFooterTestBusy(false);
      setSlotPanelTestPassed(false);
      slotPanelCaptureKeyRef.current = "";
    }
  }, [slotPanel]);

  useLayoutEffect(() => {
    if (!slotPanel) {
      return;
    }
    const key = `${slotPanel.arrType}-${slotPanel.slotIndex}`;
    if (slotPanelCaptureKeyRef.current === key) return;
    slotPanelCaptureKeyRef.current = key;
    slotPanelSnapshotRef.current = JSON.stringify(instances);
    // Intentionally omit `instances` from deps: capture baseline only when the panel opens or switches slots.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slotPanel]);

  return (
    <div className="space-y-5">
      {instanceKeyConflict ? (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-3 text-[16px] text-red-200">{instanceKeyConflict}</div>
      ) : null}
      {disconnectDialog ? (
        <div className="fixed inset-0 z-[65] flex items-center justify-center bg-[#0f1419]/80 backdrop-blur-sm p-6">
          <div className="w-full max-w-md rounded-2xl border border-[#424753]/40 bg-[#171c22] p-6 shadow-2xl space-y-4">
            <h3 className="text-[20px] font-headline font-bold text-white">Disconnect this instance?</h3>
            <p className="text-[16px] text-slate-300 leading-relaxed">
              This removes &quot;{disconnectDialog.label}&quot; from Placeholdarr. When you save settings, movies or
              shows that were tracked only on this instance will be marked removed and their placeholders cleaned up.
              {disconnectDialog.slotIndex === 0 && getTypeRows(disconnectDialog.arrType).length > 1 ? (
                <>
                  {" "}
                  Later slots will move up to fill Slot 1 (you will see that shift after you confirm).
                </>
              ) : null}
              {String(
                props.values[
                  disconnectDialog.arrType === "radarr"
                    ? "RADARR_SHARED_PLACEHOLDER_CLEANUP"
                    : "SONARR_SHARED_PLACEHOLDER_CLEANUP"
                ] ?? "protect_siblings",
              ).trim().toLowerCase() === "any_instance_has_file"
                ? ` If another configured ${disconnectDialog.arrType === "radarr" ? "Radarr" : "Sonarr"} instance still lists the same title, shared on-disk placeholders may still be removed when that instance has a real file (see Shared placeholder cleanup).`
                : ` If another configured ${disconnectDialog.arrType === "radarr" ? "Radarr" : "Sonarr"} instance still lists the same title (same TMDB or TVDB id), shared on-disk placeholders are left in place.`}
            </p>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                className="px-4 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider border border-[#424753]/50 text-slate-300 hover:bg-[#252e3a]"
                onClick={() => setDisconnectDialog(null)}
                disabled={Boolean(slotMotion)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="px-4 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider bg-red-600 text-white hover:bg-red-500 border border-red-500/80 disabled:opacity-50"
                onClick={confirmDisconnectInstance}
                disabled={Boolean(slotMotion)}
              >
                Disconnect
              </button>
            </div>
          </div>
        </div>
      ) : null}
      {webhookSetupDialog ? (() => {
        const wh = webhookSetupDialog;
        const service = ARR_WEBHOOK_SERVICES.services.find((s) => s.id === wh.arrType);
        const urls = instanceWebhookUrls(wh.instance_id, wh.instance_key);
        const webhookUrl = urls.primary;
        const serviceLabel = service?.name || (wh.arrType === "radarr" ? "Radarr" : "Sonarr");
        return (
          <div className="fixed inset-0 z-[80] flex items-center justify-center bg-[#0f1419]/85 backdrop-blur-sm p-6">
            <div className="w-full max-w-lg max-h-[min(90vh,720px)] overflow-y-auto rounded-2xl border border-[#424753]/40 bg-[#171c22] p-6 shadow-2xl space-y-4">
              <h3 className="text-[20px] font-headline font-bold text-white">Configure webhooks in {serviceLabel}</h3>
              <p className="text-[16px] text-slate-300">
                {serviceLabel} must call Placeholdarr using this URL so imports, deletes, and searches stay in sync
                {wh.label ? ` (${wh.label})` : ""}.
              </p>
              <ol className="ui-field-description space-y-2 list-decimal list-inside text-[16px] text-slate-300">
                <li>Go to Settings → Webhooks → Add (+)</li>
                <li>
                  <span className="text-slate-200">Webhook URL</span>
                  <MaskedWebhookUrlField url={webhookUrl} ariaLabel={`Copy ${serviceLabel} webhook URL`} />
                </li>
                <li>Enable these events (required):</li>
              </ol>
              <div className="ml-4 space-y-1">
                {(service?.triggers || [])
                  .filter((t) => t.required)
                  .map((trigger) => (
                    <div key={`wh-${wh.instance_id}-${trigger.event}`} className="text-[14px] text-slate-300">
                      {trigger.displayName}
                    </div>
                  ))}
              </div>
              <div className="flex justify-end pt-2">
                <button
                  type="button"
                  className={`px-5 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
                  style={accentFilledStyle(props.accent.hex)}
                  onClick={() => setWebhookSetupDialog(null)}
                >
                  Done
                </button>
              </div>
            </div>
          </div>
        );
      })() : null}
      {layout === "slots" ? (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:items-stretch sm:gap-5">
          {(["radarr", "sonarr"] as const).map((arrType) => {
            const secondaryAddLocked = !primaryEnabled[arrType] || !primaryGateOk[arrType];
            const av = ONBOARDING_ARR_VISUAL[arrType];
            const serviceName = arrType === "radarr" ? "Radarr" : "Sonarr";
            return (
              <div key={arrType} className={`min-w-0 ${UI_INTEGRATION_CARD_SURFACE_CLASS} p-5`}>
                <div className="mb-5 flex flex-col items-center gap-3 text-center">
                  <div
                    className="flex h-20 w-20 shrink-0 items-center justify-center rounded-2xl"
                    style={av.well}
                    aria-hidden
                  >
                    <img src={av.iconSrc} alt="" decoding="async" className="h-12 w-12 object-contain" aria-hidden />
                  </div>
                  <h3 className="text-[20px] font-bold tracking-tight text-white font-headline">{serviceName}</h3>
                </div>
                <div className="mb-3 flex min-h-[1.5rem] items-center justify-center">
                  {slotMotion?.arrType === arrType && slotMotion.phase === "promoting" ? (
                    <span className="arr-slot-promote-chip rounded-md border border-[color:color-mix(in_srgb,var(--brand-accent-3)_45%,transparent)] bg-[color:color-mix(in_srgb,var(--brand-accent-3)_16%,transparent)] px-2 py-0.5 text-[11px] font-semibold normal-case tracking-wide text-slate-200">
                      {slotMotion.promotedLabel} moved into Slot 1
                    </span>
                  ) : null}
                </div>
                <div className="flex flex-col gap-3">
                  {[0, 1, 2, 3].map((slotIndex) => {
                    const typeRows = getTypeRows(arrType);
                    const item = typeRows[slotIndex] || null;
                    const connectedCount = typeRows.length;
                    const busy = Boolean(slotMotion && slotMotion.arrType === arrType);
                    const isNextEmpty = !item && slotIndex === connectedCount;
                    const gateBlocks = slotIndex >= 1 && secondaryAddLocked;
                    const canFill = isNextEmpty && !gateBlocks && !busy;
                    const motionExiting =
                      slotMotion?.arrType === arrType &&
                      slotMotion.phase === "exiting" &&
                      slotMotion.exitingSlot === 0;
                    const motionClass = item
                      ? motionExiting && slotIndex === 0
                        ? "arr-slot-exit-fade"
                        : motionExiting && slotIndex > 0
                          ? gridShiftClass(slotIndex)
                          : slotMotion?.arrType === arrType &&
                              slotMotion.phase === "promoting" &&
                              slotIndex === 0 &&
                              String(item.instance_id || item.id || "") === slotMotion.promotedId
                            ? "arr-slot-promote-settle"
                            : ""
                      : "";

                    if (item) {
                      const warn = arrSlotWarning(item);
                      return (
                        <div key={`${arrType}-seat-${slotIndex}`} className="flex min-h-0 flex-col">
                          <div className={`mb-2 ${SETTINGS_DENSITY_LEGEND_CLASS}`}>
                            Slot {slotIndex + 1}
                          </div>
                          <div
                            className={`flex h-[8.25rem] items-stretch gap-2 overflow-hidden rounded-xl border border-white/[0.08] bg-[#0a0f18]/95 px-4 py-2.5 ${motionClass}`}
                          >
                            <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2">
                        <div className="min-w-0">
                                <div className="flex min-w-0 items-center gap-2">
                                  <div className="truncate text-[15px] font-semibold text-white font-headline">{item.label}</div>
                                  {warn ? <IntegrationFailureBadge size="sm" title={warn.title} /> : null}
                          </div>
                                <div className="truncate font-mono text-[12px] text-slate-500">{String(item.url || "").trim() || "—"}</div>
                                <div
                                  className={`mt-0.5 min-h-[1rem] truncate text-[12px] ${warn ? "text-red-300" : "text-transparent"}`}
                                  title={warn?.message || undefined}
                                >
                                  {warn?.message || "—"}
                            </div>
                        </div>
                              <div className="mt-auto flex items-center gap-1.5">
                            <button
                              type="button"
                                  onClick={() => openSlotPanel({ arrType, slotIndex, isNew: false })}
                                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-white/15 bg-white/[0.05] text-slate-200 transition hover:border-white/25 hover:bg-white/[0.09] disabled:opacity-40"
                                  disabled={busy}
                                  title="Configure"
                                  aria-label="Configure"
                                >
                                  <span className="material-symbols-outlined leading-none" style={{ fontSize: 18 }}>
                                    settings
                                  </span>
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setWebhookSetupDialog({
                                  arrType,
                                      instance_key: normalizeInstanceKey(String(item.instance_key || "")),
                                      instance_id: String(item.instance_id || ""),
                                      label: String(item.label || ""),
                                });
                              }}
                                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-white/10 bg-transparent text-slate-400 transition hover:border-white/20 hover:text-slate-200 disabled:opacity-40"
                                  disabled={busy}
                                  title="Webhook"
                                  aria-label="Webhook"
                            >
                                  <span className="material-symbols-outlined leading-none" style={{ fontSize: 18 }}>
                                    webhook
                                  </span>
                            </button>
                          <button
                            type="button"
                            onClick={() =>
                              setDisconnectDialog({
                                arrType,
                                      slotIndex,
                                      label: String(item.label || arrType),
                              })
                            }
                                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-red-400/20 bg-transparent text-red-400 transition hover:border-red-400/35 hover:bg-red-500/10 hover:text-red-300 disabled:opacity-40"
                                  disabled={busy}
                                  title="Remove"
                                  aria-label="Remove"
                          >
                                  <span className="material-symbols-outlined leading-none" style={{ fontSize: 18 }}>
                                    delete
                                  </span>
                          </button>
                        </div>
                      </div>
                            {instanceReorderControls(arrType, slotIndex, connectedCount)}
                  </div>
                        </div>
                      );
                    }

                    return (
                      <div key={`${arrType}-seat-${slotIndex}`} className="flex min-h-0 flex-col">
                        <div className={`mb-2 ${SETTINGS_DENSITY_LEGEND_CLASS}`}>
                          Slot {slotIndex + 1}
                        </div>
                        {canFill ? (
                          <button
                            type="button"
                            onClick={() => beginAddAtSlot(arrType, slotIndex)}
                            className="flex h-[8.25rem] w-full flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-white/15 bg-black/25 px-3 py-3 text-center text-slate-300 transition hover:border-white/30 hover:bg-white/[0.04]"
                          >
                            <span className="material-symbols-outlined" style={{ fontSize: 24 }}>add</span>
                            <span className="text-[14px] font-headline tracking-wide">
                              {slotIndex === 0 ? `Connect ${serviceName}` : `Add Slot ${slotIndex + 1}`}
                            </span>
                          </button>
                        ) : (
                          <div className="flex h-[8.25rem] flex-col items-center justify-center rounded-xl border border-dashed border-white/[0.07] bg-black/20 px-3 py-3 text-center text-slate-600">
                            {isNextEmpty && gateBlocks ? (
                              <>
                                <span className="material-symbols-outlined opacity-35" style={{ fontSize: 22 }}>
                              lock
                            </span>
                                <p className="ui-field-description-compact mt-2 text-center text-slate-600">
                                  Pass a Slot 1 connection test to unlock.
                            </p>
                          </>
                        ) : (
                              <p className="ui-field-description-compact text-center text-slate-600">Reserved</p>
                        )}
                      </div>
                    )}
                  </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
          </div>
          {slotPanel ? (() => {
            const { arrType, slotIndex, isNew } = slotPanel;
            const item = slotFor(arrType, slotIndex);
            const status = testState[item.id];
            const serviceLabel = arrType === "radarr" ? "Radarr" : "Sonarr";
            const slotTitle = `Slot ${slotIndex + 1}`;
            const slotCommitLabel = isNew ? `Add ${serviceLabel}` : `Save ${serviceLabel}`;
            const detailsComplete =
              String(item.url || "").trim().length > 0 &&
              (String(item.api_key || "").trim().length > 0 || Boolean(item.api_key_saved));
            const dupBlocks = Boolean(slotPanelDupPeer || slotPanelNamePeer || slotPanelKeyPeer);
            const testDisabled = !detailsComplete || dupBlocks || slotFooterTestBusy;
            const retainedKeyOk = Boolean(!isNew && item.api_key_saved && detailsComplete);
            const saveDisabled = (!(slotPanelTestPassed || retainedKeyOk)) || dupBlocks || slotFooterTestBusy;
            return (
              <div className="fixed inset-0 z-[70] flex items-center justify-center overflow-y-auto p-4 sm:p-6">
                <button
                  type="button"
                  aria-label="Close panel"
                  className="absolute inset-0 bg-black/70 backdrop-blur-sm"
                  onClick={handleSlotPanelCancel}
                />
                <div
                  role="dialog"
                  aria-modal="true"
                  aria-label={`${serviceLabel} ${slotTitle}`}
                  className="relative z-10 my-auto flex w-full max-w-lg max-h-[min(90vh,720px)] flex-col overflow-hidden rounded-2xl border border-[#424753]/50 bg-[#171c22] shadow-2xl"
                >
                  <div className="flex items-start justify-between gap-3 px-5 py-4 border-b border-[#424753]/40 shrink-0">
                    <div>
                      <div className="text-[12px] font-headline uppercase tracking-widest text-slate-500">{slotTitle}</div>
                      <h2 className="text-[20px] font-headline font-bold text-white mt-0.5" style={{ color: props.accent.text }}>
                        {String(item.label || serviceLabel).trim() || serviceLabel}
                      </h2>
                    </div>
                    <button
                      type="button"
                      onClick={handleSlotPanelCancel}
                      className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-[#252e3a]/80"
                      aria-label="Close"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 22 }}>close</span>
                    </button>
                  </div>
                  <div className="flex-1 min-h-0 overflow-y-auto p-5 space-y-4">
                    <div>
                      <div className="mb-1 flex items-baseline justify-between gap-2">
                        <label className="block text-[14px] font-semibold text-slate-300">Server name</label>
                        {slotPanelNamePeer || slotPanelKeyPeer ? (
                          <span className="shrink-0 text-[12px] font-medium text-red-400">Name already in use</span>
                        ) : null}
                      </div>
                      <input
                        className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[16px] text-slate-200 outline-none focus:ring-2 focus:ring-offset-0 focus:ring-[color:color-mix(in_srgb,var(--brand-accent-tertiary)_42%,transparent)]"
                        value={item.label}
                        onChange={(e) => upsertSlot(arrType, slotIndex, { label: e.target.value })}
                        placeholder="Instance name (e.g. Radarr 2)"
                      />
                    </div>
                    <div>
                      <div className="mb-1 flex items-baseline justify-between gap-2">
                        <label className="block text-[14px] font-semibold text-slate-300">URL &amp; port</label>
                        {slotPanelDupPeer ? (
                          <span className="shrink-0 text-[12px] font-medium text-red-400">URL already in use</span>
                        ) : null}
                      </div>
                      <input
                        className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[16px] text-slate-200 outline-none focus:ring-2 focus:ring-offset-0 focus:ring-[color:color-mix(in_srgb,var(--brand-accent-tertiary)_42%,transparent)]"
                        value={item.url}
                        onChange={(e) => upsertSlot(arrType, slotIndex, { url: e.target.value })}
                        placeholder={arrType === "sonarr" ? "https://host:8989" : "https://host:7878"}
                      />
                    </div>
                    <div>
                      <label className="block text-[14px] font-semibold text-slate-300 mb-1">API key</label>
                      <input
                        className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[16px] text-slate-200 outline-none focus:ring-2 focus:ring-offset-0 focus:ring-[color:color-mix(in_srgb,var(--brand-accent-tertiary)_42%,transparent)]"
                        value={item.api_key}
                        onChange={(e) => upsertSlot(arrType, slotIndex, { api_key: e.target.value })}
                        placeholder={item.api_key_saved ? "Saved value retained unless overwritten" : "API key"}
                        type="password"
                      />
                    </div>
                  </div>
                  <div className="shrink-0 border-t border-[#424753]/40 bg-[#141a24]">
                    <div
                      className="flex min-h-[2.75rem] items-center gap-2 px-4 pt-3 text-[14px] text-red-400"
                      aria-live="polite"
                    >
                      {status && !slotFooterTestBusy && status.message !== "Testing..." && !status.ok ? (
                        <>
                          <span className="material-symbols-outlined shrink-0" style={{ fontSize: 16 }}>error</span>
                          <span className="line-clamp-2 leading-snug">{status.message}</span>
                        </>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap items-stretch justify-between gap-2 px-4 pb-4 pt-1">
                    <button
                      type="button"
                      onClick={handleSlotPanelCancel}
                      className="min-w-[5.5rem] flex-1 sm:flex-none px-4 py-2.5 rounded-lg text-[14px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80 hover:border-[#424753]/80 transition-colors"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={testDisabled}
                      title={
                        status?.ok && !slotFooterTestBusy && status.message !== "Testing..."
                          ? status.message
                          : "Run connection test"
                      }
                      onClick={() => {
                        void (async () => {
                          setSlotFooterTestBusy(true);
                          try {
                            const r = await runTest(item, arrType, slotIndex);
                            setSlotPanelTestPassed(Boolean(r?.ok));
                          } catch {
                            setSlotPanelTestPassed(false);
                          } finally {
                            setSlotFooterTestBusy(false);
                          }
                        })();
                      }}
                      className={`flex h-11 w-[9rem] shrink-0 basis-[9rem] items-center justify-center gap-1.5 rounded-lg px-2 text-[14px] font-headline uppercase tracking-wider font-semibold border transition-colors duration-200 ease-out disabled:cursor-not-allowed disabled:opacity-40 ${
                        status?.ok && !slotFooterTestBusy && status.message !== "Testing..."
                          ? "border-emerald-500/70 bg-emerald-600/15 text-emerald-300 hover:border-emerald-400/90 hover:bg-emerald-600/25"
                          : "border-amber-400/80 bg-amber-500 text-slate-900 hover:bg-amber-400 disabled:hover:bg-amber-500"
                      }`}
                    >
                      {slotFooterTestBusy ? (
                        <>
                          <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 18 }}>
                            progress_activity
                          </span>
                          <span>Testing…</span>
                        </>
                      ) : status?.ok && status.message !== "Testing..." ? (
                        <span className="material-symbols-outlined shrink-0" style={{ fontSize: 22 }}>
                          check_circle
                        </span>
                      ) : (
                        <>
                          <span className="material-symbols-outlined shrink-0" style={{ fontSize: 16 }}>wifi</span>
                          <span>Test</span>
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      disabled={saveDisabled}
                      onClick={onSlotPanelSaveClick}
                      aria-label={slotCommitLabel}
                      className="btn-brand-tertiary min-w-[6.5rem] flex-1 sm:flex-none px-4 py-2.5 rounded-lg text-[14px] font-headline uppercase tracking-wider font-semibold border transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      {slotCommitLabel}
                    </button>
                  </div>
                  </div>
                </div>
              </div>
            );
          })() : null}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:gap-5">
        {(["radarr", "sonarr"] as const).map((arrType) => (
          <div key={arrType} className="min-w-0">
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-[16px] font-semibold text-white font-headline">{arrType === "radarr" ? "Radarr Settings" : "Sonarr Settings"}</h3>

            </div>
            <div className="flex flex-col gap-3">
              {card(slotFor(arrType, 0), arrType, 0, true, {
                showToggle: true,
                enabled: primaryEnabled[arrType],
                onToggle: (enabled) => setPrimary(arrType, enabled),
                statusHint: primaryConnectionOk[arrType]
                  ? "Connection test confirmed."
                  : primaryGateOk[arrType]
                    ? "Slot 1 is saved with URL and API key. Run Test again if you change either."
                    : "Run a successful Slot 1 connection test to unlock Slot 2.",
              })}
              {card(slotFor(arrType, 1), arrType, 1, false, {
                showToggle: true,
                enabled: secondaryEnabled[arrType],
                onToggle: (enabled) => setSecondary(arrType, enabled),
                toggleDisabled: !primaryEnabled[arrType] || !primaryGateOk[arrType],
                toggleHint: !primaryEnabled[arrType]
                  ? "Enable and configure Slot 1 first."
                  : (!primaryGateOk[arrType] ? "Run a successful Slot 1 connection test first." : undefined),
              })}
            </div>

          </div>
        ))}
        </div>
      )}
    </div>
  );
}

function LibraryPathsForm(props: {
  fields: SettingsField[];
  values: FieldValueMap;
  brand: Brand;
  themeMode: ThemeMode;
  accent: BrandAccent;
  layout: "settings" | "wizard";
  /** When true, skip the wizard "Library paths" heading (step guide already titles the step). */
  hideSectionTitle?: boolean;
  onValueChange: (key: string, value: unknown) => void;
  runTest?: (field: SettingsField) => void;
  testResults?: Record<string, { ok: boolean; message: string }>;
}) {
  const { root, plexDefaults, jellyfinDefaults, embyDefaults, destinationMap, pathMappings, profiles, overrides, rest } =
    useMemo(() => partitionLibraryPathFields(props.fields), [props.fields]);
  const plexActive = Boolean(props.values.ENABLE_PLEX);
  const jellyfinActive = Boolean(props.values.ENABLE_JELLYFIN);
  const embyActive = Boolean(props.values.ENABLE_EMBY);
  const [plexSections, setPlexSections] = useState<PlexSectionOption[]>([]);
  const [jellyfinLibraries, setJellyfinLibraries] = useState<MediaServerLibraryOption[]>([]);
  const [embyLibraries, setEmbyLibraries] = useState<MediaServerLibraryOption[]>([]);
  const [plexSectionsLoading, setPlexSectionsLoading] = useState(false);
  const [plexSectionsError, setPlexSectionsError] = useState<string | null>(null);
  const [jfLibrariesLoading, setJfLibrariesLoading] = useState(false);
  const [embyLibrariesLoading, setEmbyLibrariesLoading] = useState(false);
  const [jfLibrariesError, setJfLibrariesError] = useState<string | null>(null);
  const [embyLibrariesError, setEmbyLibrariesError] = useState<string | null>(null);
  const [overridesOpen, setOverridesOpen] = useState(() => {
    if (props.layout === "wizard") return false;
    return overrides.some((f) => String(props.values[f.key] ?? "").trim() !== "");
  });
  const [libraryRootFolderBusy, setLibraryRootFolderBusy] = useState(false);
  const [libraryRootFolderStatus, setLibraryRootFolderStatus] = useState<null | {
    kind: "created" | "exists" | "error";
    message: string;
  }>(null);
  const [plexTipsOpen, setPlexTipsOpen] = useState(false);
  const focus = getBrandFocusClass(props.brand, props.themeMode);

  const loadPlexSections = useCallback((opts?: { refresh?: boolean }) => {
    if (!plexActive || plexDefaults.length === 0) {
      setPlexSections([]);
      setPlexSectionsError(null);
      setPlexSectionsLoading(false);
      return;
    }
    setPlexSectionsLoading(true);
    getCollectionPlexSections({ refresh: opts?.refresh })
      .then((payload) => {
        setPlexSections(payload.sections || []);
        setPlexSectionsError(null);
      })
      .catch((err) => {
        setPlexSections([]);
        setPlexSectionsError(err instanceof Error ? err.message : "Could not load Plex libraries");
      })
      .finally(() => {
        setPlexSectionsLoading(false);
      });
  }, [plexActive, plexDefaults.length]);

  const loadJellyfinLibraries = useCallback((opts?: { refresh?: boolean }) => {
    if (!jellyfinActive || jellyfinDefaults.length === 0) {
      setJellyfinLibraries([]);
      setJfLibrariesError(null);
      setJfLibrariesLoading(false);
      return;
    }
    setJfLibrariesLoading(true);
    getMediaServerLibraries("jellyfin", {
      refresh: opts?.refresh,
      url: String(props.values.JELLYFIN_URL ?? "").trim(),
      credentialKey: "JELLYFIN_TOKEN",
    })
      .then((payload) => {
        setJellyfinLibraries(payload.libraries || []);
        setJfLibrariesError(null);
      })
      .catch((err) => {
        setJellyfinLibraries([]);
        setJfLibrariesError(err instanceof Error ? err.message : "Could not load Jellyfin libraries");
      })
      .finally(() => setJfLibrariesLoading(false));
  }, [jellyfinActive, jellyfinDefaults.length, props.values.JELLYFIN_URL]);

  const loadEmbyLibraries = useCallback((opts?: { refresh?: boolean }) => {
    if (!embyActive || embyDefaults.length === 0) {
      setEmbyLibraries([]);
      setEmbyLibrariesError(null);
      setEmbyLibrariesLoading(false);
      return;
    }
    setEmbyLibrariesLoading(true);
    getMediaServerLibraries("emby", {
      refresh: opts?.refresh,
      url: String(props.values.EMBY_URL ?? "").trim(),
      credentialKey: "EMBY_TOKEN",
    })
      .then((payload) => {
        setEmbyLibraries(payload.libraries || []);
        setEmbyLibrariesError(null);
      })
      .catch((err) => {
        setEmbyLibraries([]);
        setEmbyLibrariesError(err instanceof Error ? err.message : "Could not load Emby libraries");
      })
      .finally(() => setEmbyLibrariesLoading(false));
  }, [embyActive, embyDefaults.length, props.values.EMBY_URL]);

  useEffect(() => {
    loadPlexSections();
    loadJellyfinLibraries();
    loadEmbyLibraries();
  }, [loadPlexSections, loadJellyfinLibraries, loadEmbyLibraries]);

  useEffect(() => {
    if (!plexActive || plexDefaults.length === 0) return;
    const onFocus = () => loadPlexSections();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [plexActive, plexDefaults.length, loadPlexSections]);

  useEffect(() => {
    if (!jellyfinActive || jellyfinDefaults.length === 0) return;
    const onFocus = () => loadJellyfinLibraries();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [jellyfinActive, jellyfinDefaults.length, loadJellyfinLibraries]);

  useEffect(() => {
    if (!embyActive || embyDefaults.length === 0) return;
    const onFocus = () => loadEmbyLibraries();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [embyActive, embyDefaults.length, loadEmbyLibraries]);

  function renderBool(field: SettingsField, compact?: boolean) {
    const uiChecked = settingsBoolUiChecked(field, props.values[field.key]);
    return (
      <label className="flex items-center gap-3 cursor-pointer select-none w-fit">
        <ToggleSwitch
          checked={uiChecked}
          onChange={() => props.onValueChange(field.key, settingsBoolStoredFromUi(field, !uiChecked))}
          accentHex={props.accent.hex}
          ariaLabel={field.label}
        />
        <span className={compact ? "text-[14px] text-slate-400" : "text-[16px] text-slate-300"}>{uiChecked ? "Enabled" : "Disabled"}</span>
      </label>
    );
  }

  function renderTextInput(field: SettingsField, opts?: { compact?: boolean; muted?: boolean; disabled?: boolean }) {
    const border = opts?.muted || opts?.disabled ? "border-[#424753]/25" : "border-[#424753]/40";
    const ph = field.secret && field.has_saved_value ? "Saved value retained unless overwritten" : `Enter ${field.label.toLowerCase()}...`;
    return (
      <input
        className={`w-full bg-[#0f1419] border ${border} rounded-lg px-3 py-2 text-[16px] text-slate-200 placeholder-slate-600 outline-none transition-colors ${focus} ${opts?.compact ? "text-[14px] py-1.5" : ""} ${opts?.disabled ? "opacity-50 cursor-not-allowed text-slate-500" : ""}`}
        type={field.type === "int" ? "number" : field.secret ? "password" : "text"}
        value={String(props.values[field.key] ?? "")}
        placeholder={ph}
        disabled={opts?.disabled}
        onChange={(e) => props.onValueChange(field.key, e.target.value)}
        {...settingsIntInputProps(field, props.onValueChange)}
      />
    );
  }

  function renderChoice(field: SettingsField, opts?: { compact?: boolean; muted?: boolean }) {
    return (
      <BrandSelect
        fullWidth
        size={opts?.compact ? "sm" : "md"}
        className={opts?.muted ? "opacity-90" : undefined}
        value={String(props.values[field.key] ?? field.options?.[0]?.value ?? "")}
        onChange={(v) => props.onValueChange(field.key, v)}
        options={(field.options || []).map((opt) => ({ value: opt.value, label: opt.label }))}
      />
    );
  }

  function renderPlexSectionSelect(field: SettingsField) {
    if (!plexActive) {
      return renderTextInput(field, { disabled: true });
    }
    const wantType: "movie" | "show" = field.key === "PLEX_MOVIE_SECTION_ID" ? "movie" : "show";
    const options = plexSections.filter((s) => s.type === wantType);
    const raw = String(props.values[field.key] ?? "").trim();
    const currentInList = options.some((s) => String(s.id) === raw);
    if (plexSectionsLoading) {
      return (
        <p className="flex min-h-[2.5rem] items-center gap-1.5 text-[14px] text-slate-400" aria-live="polite">
          <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 16 }}>
            progress_activity
          </span>
          Loading libraries…
        </p>
      );
    }
    if (!options.length) {
      return (
        <div>
          {plexSectionsError ? (
            <p className="ui-field-description-compact mb-1.5 text-amber-300/90">{plexSectionsError}</p>
          ) : (
            <p className="ui-field-description-compact mb-1.5">
              No {wantType === "movie" ? "movie" : "TV"} libraries found. Create one in Plex, or enter a section ID.
            </p>
          )}
          {renderTextInput(field)}
        </div>
      );
    }
    return (
      <BrandSelect
        fullWidth
        value={raw}
        onChange={(v) => props.onValueChange(field.key, v)}
        ariaLabel={field.label}
        options={[
          { value: "", label: "Select a library…" },
          ...(!currentInList && raw ? [{ value: raw, label: `Current ID #${raw}` }] : []),
          ...options.map((s) => ({ value: String(s.id), label: `${s.title} (#${s.id})` })),
        ]}
      />
    );
  }

  function renderMediaServerLibrarySelect(
    field: SettingsField,
    opts: {
      active: boolean;
      wantType: "movie" | "show";
      libraries: MediaServerLibraryOption[];
      loading: boolean;
      error: string | null;
    },
  ) {
    if (!opts.active) {
      return renderTextInput(field, { disabled: true });
    }
    const options = opts.libraries.filter((s) => s.section_type === opts.wantType);
    const raw = String(props.values[field.key] ?? "").trim();
    const currentInList = options.some((s) => String(s.section_id) === raw);
    if (opts.loading) {
      return (
        <p className="flex min-h-[2.5rem] items-center gap-1.5 text-[14px] text-slate-400" aria-live="polite">
          <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 16 }}>
            progress_activity
          </span>
          Loading libraries…
        </p>
      );
    }
    if (!options.length) {
      return (
        <div>
          {opts.error ? (
            <p className="ui-field-description-compact mb-1.5 text-amber-300/90">{opts.error}</p>
          ) : (
            <p className="ui-field-description-compact mb-1.5">
              No {opts.wantType === "movie" ? "movie" : "TV"} libraries found. Create one in your media server, then use
              Rescan libraries.
            </p>
          )}
          {renderTextInput(field)}
        </div>
      );
    }
    return (
      <BrandSelect
        fullWidth
        value={raw}
        onChange={(v) => props.onValueChange(field.key, v)}
        ariaLabel={field.label}
        options={[
          { value: "", label: "Select a library…" },
          ...(!currentInList && raw ? [{ value: raw, label: `Current library (${raw.slice(0, 8)}…)` }] : []),
          ...options.map((s) => ({ value: String(s.section_id), label: s.title || String(s.section_id) })),
        ]}
      />
    );
  }

  function renderSettingsRestField(field: SettingsField) {
    const value = props.values[field.key];
    const test = props.testResults?.[field.key];
    const testTarget = URL_TEST_TARGET[field.key];
    return (
      <div key={field.key} className="space-y-2">
        <div className="flex items-start gap-3 mb-2">
          <div className="flex-1">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[16px] font-semibold text-white font-headline">{field.label}</span>
              {field.required && (
                <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase" style={{ backgroundColor: alphaColor(props.accent.hex, 0.3), color: props.accent.text }}>Required</span>
              )}
              {field.secret && <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase bg-[#252e3a] text-slate-400">Secret</span>}
              {field.restart_required && <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase bg-orange-600/30 text-orange-300">Restart Required</span>}
            </div>
            {field.description ? <p className="ui-field-description mt-1">{field.description}</p> : null}
          </div>
        </div>
        {field.type === "bool" ? (
          renderBool(field)
        ) : field.type === "choice" && field.options?.length ? (
          <BrandSelect
            fullWidth
            className="max-w-xl"
            value={String(value ?? field.options[0]?.value ?? "")}
            onChange={(v) => props.onValueChange(field.key, v)}
            options={field.options.map((opt) => ({ value: opt.value, label: opt.label }))}
          />
        ) : (
          <div className="flex gap-2">
            <input
              className={`flex-1 bg-[#0f1419] border border-[#424753]/40 rounded-lg px-3 py-2 text-[16px] text-slate-200 placeholder-slate-600 outline-none transition-colors ${focus}`}
              type={field.type === "int" ? "number" : field.secret ? "password" : "text"}
              value={String(value ?? "")}
              placeholder={field.secret && field.has_saved_value ? "Saved value retained unless overwritten" : `Enter ${field.label.toLowerCase()}...`}
              onChange={(e) => props.onValueChange(field.key, e.target.value)}
              {...settingsIntInputProps(field, props.onValueChange)}
            />
            {testTarget && props.runTest && (
              <button type="button" onClick={() => props.runTest!(field)}
                className="flex items-center gap-1.5 px-3 py-2 bg-[#252e3a] hover:bg-[#30353b] border border-[#424753]/40 rounded-lg text-[14px] text-slate-300 font-headline uppercase tracking-wider transition-colors whitespace-nowrap">
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>wifi</span>
                Test
              </button>
            )}
          </div>
        )}
        {testTarget ? (
          <div
            className={`mt-2 flex min-h-[2.25rem] items-start gap-1.5 text-[14px] ${
              test && test.message !== "Testing..." ? (test.ok ? "text-green-400" : "text-red-400") : "text-slate-400"
            }`}
            aria-live="polite"
          >
            {test && test.message === "Testing..." ? (
              <>
                <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 14 }}>progress_activity</span>
                <span>Testing…</span>
              </>
            ) : test ? (
              <>
                <span className="material-symbols-outlined shrink-0" style={{ fontSize: 14 }}>{test.ok ? "check_circle" : "error"}</span>
                <span className="leading-snug">{test.message}</span>
              </>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  }

  const rootCardClass = "rounded-xl border px-4 py-4";
  const rootCardStyle =
    props.layout === "wizard"
      ? undefined
      : {
          borderColor: alphaColor(props.accent.hex, 0.4),
          backgroundColor: alphaColor(props.accent.hex, 0.07),
        };

  async function createLibraryRootFolders() {
    const rootPath = String(props.values.LIBRARY_ROOT ?? "").trim().replace(/[\\/]+$/, "");
    if (!rootPath) return;
    setLibraryRootFolderBusy(true);
    setLibraryRootFolderStatus(null);
    try {
      const moviePath = `${rootPath}/movies`;
      const tvPath = `${rootPath}/tv`;
      const results = await Promise.all([ensureDestFolder(moviePath), ensureDestFolder(tvPath)]);
      const failed = results.find((r) => !r.ok);
      if (failed) {
        setLibraryRootFolderStatus({
          kind: "error",
          message: failed.message || "Could not create folders",
        });
        return;
      }
      const createdAny = results.some((r) => r.created);
      setLibraryRootFolderStatus({
        kind: createdAny ? "created" : "exists",
        message: createdAny
          ? "Created movies and tv folders under Library Root."
          : "Movies and tv folders already exist under Library Root.",
      });
    } catch (err) {
      setLibraryRootFolderStatus({
        kind: "error",
        message: err instanceof Error ? err.message : "Could not create folders",
      });
    } finally {
      setLibraryRootFolderBusy(false);
    }
  }

  const libraryRootValue = String(props.values.LIBRARY_ROOT ?? "").trim();

  const rootBlock = root ? (
    <div
      className={props.layout === "wizard" ? undefined : rootCardClass}
      style={props.layout === "wizard" ? undefined : rootCardStyle}
    >
      <label className="block text-[16px] font-semibold text-white font-headline mb-1">{root.label}</label>
      {root.description && <p className="ui-field-description mb-3 leading-relaxed">{root.description}</p>}
      {root.type === "bool" ? (
        renderBool(root)
      ) : (
        <div className="space-y-2">
          <div
            className={`flex min-h-[1.25rem] items-start gap-1.5 text-[13px] ${
              libraryRootFolderStatus
                ? libraryRootFolderStatus.kind === "error"
                  ? "text-red-400"
                  : "text-emerald-300/90"
                : "text-transparent"
            }`}
            aria-live="polite"
            aria-hidden={!libraryRootFolderStatus}
          >
            {libraryRootFolderStatus ? (
              <>
                <span className="material-symbols-outlined shrink-0" style={{ fontSize: 16 }}>
                  {libraryRootFolderStatus.kind === "error"
                    ? "error"
                    : libraryRootFolderStatus.kind === "exists"
                      ? "folder"
                      : "check_circle"}
                </span>
                <span className="leading-snug">{libraryRootFolderStatus.message}</span>
              </>
            ) : (
              <span>Folders created</span>
            )}
          </div>
          <div className="flex gap-2">
            <div className="min-w-0 flex-1">{renderTextInput(root)}</div>
            <button
              type="button"
              disabled={libraryRootFolderBusy || !libraryRootValue}
              onClick={() => void createLibraryRootFolders()}
              className="shrink-0 rounded-lg border border-[#424753]/55 bg-[#0f1419] px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-slate-200 transition hover:bg-[#151b24] disabled:cursor-not-allowed disabled:opacity-40"
            >
              {libraryRootFolderBusy ? "Creating…" : "Create folders"}
            </button>
          </div>
        </div>
      )}
    </div>
  ) : null;

  const plexDefaultsBlock =
    plexDefaults.length > 0 ? (
      <div
        className={
          props.layout === "wizard"
            ? undefined
            : `${UI_SECTION_FRAME_CLASS} px-4 py-4 ${plexActive ? "" : "opacity-60"}`
        }
      >
        <div className="flex items-center gap-2 flex-wrap mb-1">
          <label className="block text-[16px] font-semibold text-white font-headline">Default Plex libraries</label>
          {plexActive ? (
            <span
              className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase"
              style={{ backgroundColor: alphaColor(props.accent.hex, 0.3), color: props.accent.text }}
            >
              Required for Plex
            </span>
          ) : (
            <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase bg-[#252e3a] text-slate-500">
              Plex only
            </span>
          )}
          {plexActive ? (
            <button
              type="button"
              disabled={plexSectionsLoading}
              onClick={() => loadPlexSections({ refresh: true })}
              className="ml-auto inline-flex items-center gap-1 rounded-lg border border-[#424753]/55 bg-[#0f1419] px-2.5 py-1 text-[12px] font-headline uppercase tracking-wider text-slate-300 transition hover:bg-[#151b24] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span
                className={`material-symbols-outlined ${plexSectionsLoading ? "animate-spin" : ""}`}
                style={{ fontSize: 16 }}
                aria-hidden
              >
                {plexSectionsLoading ? "progress_activity" : "refresh"}
              </span>
              Rescan libraries
            </button>
          ) : null}
        </div>
        <p className="ui-field-description mb-3 leading-relaxed">
          {plexActive ? (
            <>
              After creating movies and tv folders under Library Root, create matching placeholder libraries in Plex that
              point at those paths (please see{" "}
              <button
                type="button"
                onClick={() => setPlexTipsOpen(true)}
                className="font-medium text-slate-200 underline decoration-slate-500 underline-offset-2 transition hover:text-white hover:decoration-slate-300"
              >
                these tips
              </button>{" "}
              for the best experience with Plex libraries). Come back here, use Rescan libraries to pick up what Plex
              added, and select them from the list.
            </>
          ) : (
            "Enable Plex under Media Integrations to edit these."
          )}
        </p>
        <div className={`grid grid-cols-1 sm:grid-cols-2 gap-4 ${plexActive ? "" : "pointer-events-none"}`}>
          {plexDefaults.map((field) => (
            <div key={field.key}>
              <label className="mb-1 block text-[14px] font-medium text-slate-300">{field.label}</label>
              {renderPlexSectionSelect(field)}
            </div>
          ))}
        </div>
        <PlexLibraryTipsModal open={plexTipsOpen} onClose={() => setPlexTipsOpen(false)} accent={props.accent} />
      </div>
    ) : null;

  const jellyfinDefaultsBlock =
    jellyfinDefaults.length > 0 ? (
      <div
        className={
          props.layout === "wizard"
            ? undefined
            : `${UI_SECTION_FRAME_CLASS} px-4 py-4 ${jellyfinActive ? "" : "opacity-60"}`
        }
      >
        <div className="mb-1 flex flex-wrap items-center gap-2">
          <label className="block text-[16px] font-semibold text-white font-headline">Default Jellyfin libraries</label>
          {jellyfinActive ? (
            <span
              className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase"
              style={{ backgroundColor: alphaColor(props.accent.hex, 0.3), color: props.accent.text }}
            >
              Required for Jellyfin
            </span>
          ) : (
            <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase bg-[#252e3a] text-slate-500">
              Jellyfin only
            </span>
          )}
          {jellyfinActive ? (
            <button
              type="button"
              disabled={jfLibrariesLoading}
              onClick={() => loadJellyfinLibraries({ refresh: true })}
              className="ml-auto inline-flex items-center gap-1 rounded-lg border border-[#424753]/55 bg-[#0f1419] px-2.5 py-1 text-[12px] font-headline uppercase tracking-wider text-slate-300 transition hover:bg-[#151b24] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span
                className={`material-symbols-outlined ${jfLibrariesLoading ? "animate-spin" : ""}`}
                style={{ fontSize: 16 }}
                aria-hidden
              >
                {jfLibrariesLoading ? "progress_activity" : "refresh"}
              </span>
              Rescan libraries
            </button>
          ) : null}
        </div>
        <p className="ui-field-description mb-3 leading-relaxed">
          {jellyfinActive
            ? "Select the Jellyfin movie and TV libraries that point at your placeholder folders under Library Root (or your custom destination paths)."
            : "Enable Jellyfin under Media Integrations to edit these."}
        </p>
        <div className={`grid grid-cols-1 gap-4 sm:grid-cols-2 ${jellyfinActive ? "" : "pointer-events-none"}`}>
          {jellyfinDefaults.map((field) => (
            <div key={field.key}>
              <label className="mb-1 block text-[14px] font-medium text-slate-300">{field.label}</label>
              {renderMediaServerLibrarySelect(field, {
                active: jellyfinActive,
                wantType: field.key === "JELLYFIN_MOVIE_LIBRARY_ID" ? "movie" : "show",
                libraries: jellyfinLibraries,
                loading: jfLibrariesLoading,
                error: jfLibrariesError,
              })}
            </div>
          ))}
        </div>
      </div>
    ) : null;

  const embyDefaultsBlock =
    embyDefaults.length > 0 ? (
      <div
        className={
          props.layout === "wizard"
            ? undefined
            : `${UI_SECTION_FRAME_CLASS} px-4 py-4 ${embyActive ? "" : "opacity-60"}`
        }
      >
        <div className="mb-1 flex flex-wrap items-center gap-2">
          <label className="block text-[16px] font-semibold text-white font-headline">Default Emby libraries</label>
          {embyActive ? (
            <span
              className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase"
              style={{ backgroundColor: alphaColor(props.accent.hex, 0.3), color: props.accent.text }}
            >
              Required for Emby
            </span>
          ) : (
            <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase bg-[#252e3a] text-slate-500">
              Emby only
            </span>
          )}
          {embyActive ? (
            <button
              type="button"
              disabled={embyLibrariesLoading}
              onClick={() => loadEmbyLibraries({ refresh: true })}
              className="ml-auto inline-flex items-center gap-1 rounded-lg border border-[#424753]/55 bg-[#0f1419] px-2.5 py-1 text-[12px] font-headline uppercase tracking-wider text-slate-300 transition hover:bg-[#151b24] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span
                className={`material-symbols-outlined ${embyLibrariesLoading ? "animate-spin" : ""}`}
                style={{ fontSize: 16 }}
                aria-hidden
              >
                {embyLibrariesLoading ? "progress_activity" : "refresh"}
              </span>
              Rescan libraries
            </button>
          ) : null}
        </div>
        <p className="ui-field-description mb-3 leading-relaxed">
          {embyActive
            ? "Select the Emby movie and TV libraries that point at your placeholder folders under Library Root (or your custom destination paths)."
            : "Enable Emby under Media Integrations to edit these."}
        </p>
        <div className={`grid grid-cols-1 gap-4 sm:grid-cols-2 ${embyActive ? "" : "pointer-events-none"}`}>
          {embyDefaults.map((field) => (
            <div key={field.key}>
              <label className="mb-1 block text-[14px] font-medium text-slate-300">{field.label}</label>
              {renderMediaServerLibrarySelect(field, {
                active: embyActive,
                wantType: field.key === "EMBY_MOVIE_LIBRARY_ID" ? "movie" : "show",
                libraries: embyLibraries,
                loading: embyLibrariesLoading,
                error: embyLibrariesError,
              })}
            </div>
          ))}
        </div>
      </div>
    ) : null;

  const destinationMapBlock = destinationMap ? (
    <div className={props.layout === "settings" ? `${UI_SECTION_FRAME_CLASS} px-4 py-4` : undefined}>
      <label className="block text-[16px] font-semibold text-white font-headline mb-1">Library destinations</label>
      <DestinationMapEditor
        value={String(props.values[destinationMap.key] ?? "")}
        onChange={(json) => props.onValueChange(destinationMap.key, json)}
        focusClass={focus}
        layout={props.layout}
        plexActive={plexActive}
        jellyfinActive={jellyfinActive}
        embyActive={embyActive}
        jellyfinUrl={String(props.values.JELLYFIN_URL ?? "")}
        embyUrl={String(props.values.EMBY_URL ?? "")}
        libraryRoot={String(props.values.LIBRARY_ROOT ?? "")}
      />
    </div>
  ) : null;

  const pathMappingsBlock = pathMappings ? (
    <div className={props.layout === "settings" ? `${UI_SECTION_FRAME_CLASS} px-4 py-4` : undefined}>
      <label className="block text-[16px] font-semibold text-white font-headline mb-1">
        Media server path mappings
      </label>
      <PathMappingsEditor
        value={String(props.values[pathMappings.key] ?? "")}
        onChange={(json) => props.onValueChange(pathMappings.key, json)}
        focusClass={focus}
        layout={props.layout}
      />
    </div>
  ) : null;

  const profileBlock = profiles.length ? (
    <div className={`${UI_SECTION_FRAME_CLASS} px-4 py-4`}>
      <div className={`${SETTINGS_DENSITY_LEGEND_CLASS} mb-2`}>Folder Profiles</div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {profiles.map((field) => (
          <div key={field.key} className="rounded-lg border border-[#424753]/35 bg-[#0b111b] px-3 py-2">
            <div className="text-[14px] text-slate-300 font-medium mb-2">{field.label}</div>
            {field.key === "ENABLE_STANDARD_PROFILE" ? (
              <span className="text-[14px] text-emerald-300">Always enabled</span>
            ) : renderBool(field, true)}
            {field.description ? <p className="ui-field-description-compact mt-2">{field.description}</p> : null}
          </div>
        ))}
      </div>
    </div>
  ) : null;

  const overridesBlock = overrides.length ? (
    <div className={props.layout === "settings" ? `${UI_SECTION_FRAME_CLASS} px-4 py-3` : `${UI_SECTION_FRAME_CLASS} px-3 py-3`}>
      <button
        type="button"
        onClick={() => setOverridesOpen((o) => !o)}
        className="flex w-full items-start justify-between gap-3 text-left rounded-md outline-none focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:ring-offset-[#171c22] focus-visible:ring-emerald-500/40"
      >
        <div className="min-w-0">
          <div className={`${SETTINGS_DENSITY_LEGEND_CLASS} mb-0.5`}>Optional overrides</div>
          <div className="text-[16px] font-medium text-slate-400 font-headline">Custom folder per library</div>
          <p className="ui-field-description mt-1">
            Use when a library path is not under Library Root (or you use no root and set each path manually).
          </p>
        </div>
        <span
          className="material-symbols-outlined shrink-0 text-slate-500 transition-transform duration-200"
          style={{ fontSize: 22, transform: overridesOpen ? "rotate(180deg)" : undefined }}
        >
          expand_more
        </span>
      </button>
      {overridesOpen && (
        <div className="mt-4 ml-1 space-y-4 pl-4 border-l-2 border-[#424753]/60">
          {overrides.map((field) => (
            <div key={field.key}>
              <label className="block text-[14px] font-medium text-slate-400 font-headline mb-1">{field.label}</label>
              {field.description && <p className="ui-field-description-compact mb-2">{field.description}</p>}
              {field.type === "bool" ? renderBool(field, true) : field.type === "choice" ? renderChoice(field, { compact: true, muted: true }) : renderTextInput(field, { compact: true, muted: true })}
            </div>
          ))}
        </div>
      )}
    </div>
  ) : null;

  if (props.layout === "wizard") {
    return (
      <div className="space-y-6">
        {props.hideSectionTitle ? null : <h2 className={ONBOARDING_SECTION_TITLE_CLASS}>Library paths</h2>}
        <div className={WIZARD_ONBOARDING_SECTION_SURFACE_CLASS}>
          <div className="space-y-5">
            {rootBlock}
            {plexDefaultsBlock}
            {jellyfinDefaultsBlock}
            {embyDefaultsBlock}
            {destinationMapBlock}
            {pathMappingsBlock}
            {profileBlock}
            {overridesBlock}
            {rest.map((field) => (
              <div key={field.key}>
                <label className="block text-[16px] font-semibold text-white font-headline mb-1">{field.label}</label>
                {field.description && <p className="ui-field-description mb-2 leading-relaxed">{field.description}</p>}
                {field.type === "bool" ? renderBool(field) : field.type === "choice" ? renderChoice(field) : renderTextInput(field)}
              </div>
            ))}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="px-6 py-5 space-y-6">
      {root ? rootBlock : null}
      {plexDefaults.length ? plexDefaultsBlock : null}
      {jellyfinDefaults.length ? jellyfinDefaultsBlock : null}
      {embyDefaults.length ? embyDefaultsBlock : null}
      {destinationMap ? destinationMapBlock : null}
      {pathMappings ? pathMappingsBlock : null}
      {profiles.length ? profileBlock : null}
      {overrides.length ? overridesBlock : null}
      {rest.length ? (
        <SettingsDensityFrame legend="Other paths">
          {rest.map((field) => (
            <Fragment key={field.key}>{renderSettingsRestField(field)}</Fragment>
          ))}
        </SettingsDensityFrame>
      ) : null}
    </div>
  );
}


function lookaheadDensityFromValues(values: FieldValueMap): TvDensityChoice {
  const raw = String(values.TV_PLACEHOLDER_DENSITY ?? "episode").trim().toLowerCase();
  return (["episode", "season", "series"].includes(raw) ? raw : "episode") as TvDensityChoice;
}

function lookaheadSearchFromValues(values: FieldValueMap): TvDensityChoice {
  const raw = String(values.TV_PLAY_MODE ?? "episode").trim().toLowerCase();
  return (["episode", "season", "series"].includes(raw) ? raw : "episode") as TvDensityChoice;
}

function lookaheadRetireFromValues(values: FieldValueMap): TvDensityRetireWhen {
  return String(values.TV_DENSITY_RETIRE_WHEN ?? "") === "when_any_episode_has_file"
    ? "when_any_episode_has_file"
    : "when_no_episode_needs_placeholder";
}

function LookaheadDensityPanel(props: {
  variant: "wizard" | "settings";
  values: FieldValueMap;
  onChange: (key: string, value: unknown) => void;
  guide?: ReactNode;
  accentHex?: string;
}) {
  void props.accentHex;
  return (
    <DensitySearchIdeasStep
      variant={props.variant}
      guide={props.guide}
      density={lookaheadDensityFromValues(props.values)}
      searchMode={lookaheadSearchFromValues(props.values)}
      lookahead={Math.max(1, Number(props.values.EPISODES_LOOKAHEAD) || 3)}
      retireWhen={lookaheadRetireFromValues(props.values)}
      onDensityChange={(value) => props.onChange("TV_PLACEHOLDER_DENSITY", value)}
      onSearchModeChange={(value) => props.onChange("TV_PLAY_MODE", value)}
      onLookaheadChange={(value) => props.onChange("EPISODES_LOOKAHEAD", value)}
      onRetireWhenChange={(value) => props.onChange("TV_DENSITY_RETIRE_WHEN", value)}
    />
  );
}

type PlaybackIntroVariant = "settings" | "onboarding";

function PlaybackSectionIntro(props: { variant: PlaybackIntroVariant; embedded?: boolean }) {
  const wrapClass =
    props.variant === "settings"
      ? "px-6 py-5 border-b border-[#424753]/20 space-y-2"
      : props.embedded
        ? "space-y-2"
        : `${WIZARD_ONBOARDING_SECTION_SURFACE_CLASS} space-y-2`;
  return (
    <div className={wrapClass}>
      <p className="text-[12px] font-headline font-semibold uppercase tracking-wider text-white">
        Playback monitoring and searching
      </p>
      <p className="ui-field-description leading-relaxed text-slate-300">
        When a placeholder or real file is played, choose which library destinations each filter applies to. Use them to
        monitor only, allow re-searching already-monitored episodes or movies, or search titles that are not released
        yet (TV air dates; movie preferred release date from Calendar). Destinations are listed under Movies and TV by
        folder path.
      </p>
    </div>
  );
}

type StatusUpdatesIntroVariant = "settings" | "onboarding";

function StatusUpdatesSectionIntro(props: { variant: StatusUpdatesIntroVariant; embedded?: boolean }) {
  const wrapClass =
    props.variant === "settings"
      ? "px-6 py-5 border-b border-[#424753]/20"
      : props.embedded
        ? "space-y-3"
        : WIZARD_ONBOARDING_SECTION_SURFACE_CLASS;
  return (
    <div className={wrapClass}>
      <p className="ui-field-description text-slate-300 leading-relaxed">
        Use these settings to adjust how Placeholdarr updates content so users can track request progress right from
        media players. Plex typically updates automatically while Emby and Jellyfin typically require page refreshes.
      </p>
    </div>
  );
}

type CalendarIntroVariant = "settings" | "onboarding";

function CalendarSectionIntro(props: { variant: CalendarIntroVariant; embedded?: boolean }) {
  const wrapClass =
    props.variant === "settings"
      ? "px-6 py-5 border-b border-[#424753]/20"
      : props.embedded
        ? "space-y-3"
        : WIZARD_ONBOARDING_SECTION_SURFACE_CLASS;
  return (
    <div className={wrapClass}>
      <p className="ui-field-description text-slate-300 leading-relaxed">
        Calendar controls Coming Soon placeholders for titles that are not available yet. Choose how far ahead to show
        them, which movie release date Radarr should use, and whether placeholders show a countdown to release.
      </p>
      <p className="ui-field-description mt-3 text-slate-400 leading-relaxed">
        Defaults are fine for most setups. Set the Coming Soon window to 0 if you do not want future titles in the
        library until they are eligible.
      </p>
    </div>
  );
}

/** Status Updates projection target; copy lives here (schema description left empty). */
function ProjectStatusIntoDescription(props: { spacing: "settings" | "wizard" }) {
  const top = props.spacing === "settings" ? "mt-1" : "mb-2";
  return (
    <p className={`ui-field-description leading-relaxed ${top}`}>
      Choose where bracketed placeholder status appears in media library metadata.
      {props.spacing === "settings"
        ? " Changing this can trigger a metadata placeholder refresh (now or next full sync)."
        : ""}
    </p>
  );
}

/** Status Updates choice: copy lives here; `PLACEHOLDER_STATUS_UPDATES.description` in app_config is intentionally empty. */
function PlaceholderStatusUpdatesDescription(props: { spacing: "settings" | "wizard" }) {
  const top = props.spacing === "settings" ? "mt-1" : "mb-2";
  return (
    <ul className={`list-disc space-y-2 pl-5 text-[14px] text-slate-400 leading-relaxed ${top}`}>
      <li>
        <span className="font-medium text-slate-200">All</span>
        {": "}When a placeholder plays, show search and download progress in the player.
      </li>
      <li>
        <span className="font-medium text-slate-200">Request only</span>
        {": "}Keep player text simple; show &quot;Request&quot; so placeholders are easy to spot.
      </li>
      <li>
        <span className="font-medium text-slate-200">Off</span>
        {": "}Do not show placeholder status in media players.
      </li>
    </ul>
  );
}

function LookAndFeelSectionIntro(props: { embedded?: boolean }) {
  const wrapClass = props.embedded ? "space-y-3" : WIZARD_ONBOARDING_SECTION_SURFACE_CLASS;
  return (
    <div className={wrapClass}>
      <p className="ui-field-description text-slate-300 leading-relaxed">
        Choose how placeholders look in Plex, Jellyfin, and Emby: status text in the player, optional TMDB poster
        language, grayscale, and the poster layout designer for badge and label chips. Previews update as you change
        those options.
      </p>
    </div>
  );
}

/** Board tools for the layout designer sticky bake preview (Marquee / Quickstart-style). */
type LayoutGuideColor = "yellow" | "blue" | "teal";

type LayoutBoardTools = {
  pan: boolean;
  grid: boolean;
  snap: boolean;
  /** Bake-canvas pixels between grid lines / snap points. */
  snapStep: number;
  /** Color for grid, midlines, alignment, and spacing guides. */
  guideColor: LayoutGuideColor;
};

const LAYOUT_GUIDE_COLOR_HEX: Record<LayoutGuideColor, string> = {
  yellow: "#FBBF24",
  /** Placeholdarr logo / wordmark slate navy (same as dark ``surfacePanel``). */
  blue: "#0F172A",
  teal: PLACEHOLDARR_SPECTRAL_CYAN_HEX,
};

const LAYOUT_GUIDE_COLOR_OPTIONS: Array<{ id: LayoutGuideColor; label: string }> = [
  { id: "yellow", label: "Yellow" },
  { id: "blue", label: "Blue" },
  { id: "teal", label: "Teal" },
];

function layoutGuideHex(tools: LayoutBoardTools | null | undefined, fallback = "#FBBF24"): string {
  const key = tools?.guideColor;
  if (key && LAYOUT_GUIDE_COLOR_HEX[key]) return LAYOUT_GUIDE_COLOR_HEX[key];
  return fallback;
}

const DEFAULT_LAYOUT_BOARD_TOOLS: LayoutBoardTools = {
  pan: false,
  grid: false,
  snap: false,
  snapStep: 25,
  guideColor: "yellow",
};

function LayoutBoardToolsToolbar(props: {
  tools: LayoutBoardTools;
  onChange: (next: LayoutBoardTools) => void;
  accentHex: string;
}) {
  const guideHex = layoutGuideHex(props.tools, props.accentHex);
  const toggle = (key: "pan" | "grid" | "snap") => {
    props.onChange({ ...props.tools, [key]: !props.tools[key] });
  };
  const btn = (key: "pan" | "grid" | "snap", label: string, title: string) => {
    const active = props.tools[key];
    return (
      <button
        type="button"
        title={title}
        aria-pressed={active}
        onClick={() => toggle(key)}
        className={`rounded-md border px-2 py-1 text-[11px] font-headline uppercase tracking-wider ${
          active
            ? "text-slate-100"
            : "border-[#424753]/55 text-slate-400 hover:border-[#424753] hover:text-slate-200"
        }`}
        style={
          active
            ? {
                borderColor: guideHex,
                backgroundColor: `color-mix(in srgb, ${guideHex} 18%, transparent)`,
              }
            : undefined
        }
      >
        {label}
      </button>
    );
  };
  return (
    <div className="mb-2 flex flex-wrap items-center gap-1.5">
      {btn("pan", "Pan", "Pan: drag the preview without moving labels (H)")}
      {btn("grid", "Grid", "Grid: show bake-pixel alignment grid")}
      {btn("snap", "Snap", "Snap: stick placement to the grid size while dragging")}
      <select
        aria-label="Snap step"
        title="Grid / snap size in bake pixels"
        value={props.tools.snapStep}
        onChange={(e) => props.onChange({ ...props.tools, snapStep: Number(e.target.value) || 25 })}
        className="rounded-md border border-[#424753]/55 bg-[#0b111b] px-1.5 py-1 text-[11px] font-mono text-slate-300 outline-none focus:border-[color:var(--brand-accent)]"
      >
        {[10, 25, 50, 100].map((n) => (
          <option key={n} value={n}>
            {n}px
          </option>
        ))}
      </select>
      <div
        className="ml-0.5 flex items-center gap-1 rounded-md border border-[#424753]/55 bg-[#0b111b] px-1 py-0.5"
        role="group"
        aria-label="Guide color"
        title="Guide line color"
      >
        {LAYOUT_GUIDE_COLOR_OPTIONS.map((opt) => {
          const hex = LAYOUT_GUIDE_COLOR_HEX[opt.id];
          const active = props.tools.guideColor === opt.id;
          return (
            <button
              key={opt.id}
              type="button"
              title={`${opt.label} guides`}
              aria-label={`${opt.label} guide color`}
              aria-pressed={active}
              onClick={() => props.onChange({ ...props.tools, guideColor: opt.id })}
              className={`h-5 w-5 rounded-full transition ${
                active ? "scale-110" : "opacity-85 hover:opacity-100"
              }`}
              style={{
                backgroundColor: hex,
                border: active ? "3px solid #e2e8f0" : "3px solid rgba(148,163,184,0.65)",
                boxShadow: active ? `0 0 0 1px ${hex}, 0 0 8px ${hex}88` : undefined,
              }}
            />
          );
        })}
      </div>
    </div>
  );
}

/** Overlay controls on the left; live previews on the right (aspect ratios preserved). */
function PosterOverlayControlsWithPreview(props: {
  values: FieldValueMap;
  controls: ReactNode;
  compact?: boolean;
  accentHex?: string;
  /** Extra frames under the primary controls. */
  belowControls?: ReactNode;
  /** Extra content under the sticky bake preview (e.g. Preview art picker). */
  belowPreview?: ReactNode;
  layoutPreview?: {
    profileKey: string;
    labelsJson?: string;
    grayscale?: boolean;
    baseUrl?: string | null;
    sampleTokens?: Record<string, string> | null;
    sampleTokensJson?: string;
    guide?: LayoutPreviewGuide | null;
    markers?: Array<{ id: string; n: number; x: number; y: number }> | null;
    listHovering?: boolean;
    hoveredId?: string | null;
    selectedId?: string | null;
    placementControlsHot?: boolean;
  } | null;
  /** Drag-update label x/y from the desk (optional labelId when grabbing a layer). */
  onPlacementDrag?: (x: number, y: number, labelId?: string) => void;
  onSelectLabel?: (id: string | null) => void;
  boardTools?: LayoutBoardTools;
  onBoardToolsChange?: (next: LayoutBoardTools) => void;
}) {
  return (
    <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:gap-8">
      <div className="min-w-0 flex-1 space-y-6">
        {props.controls}
        {props.belowControls}
      </div>
      {/* Wider aside so the 2:3 poster + Preview art bottom roughly meets the designer Plex tip. */}
      <aside className="w-full shrink-0 lg:sticky lg:top-4 lg:w-[28rem]">
        <div className={`mb-3 ${SETTINGS_DENSITY_LEGEND_CLASS}`}>Preview</div>
        {props.boardTools && props.onBoardToolsChange ? (
          <LayoutBoardToolsToolbar
            tools={props.boardTools}
            onChange={props.onBoardToolsChange}
            accentHex={props.accentHex || "#38bdf8"}
          />
        ) : null}
        <PosterOverlayLivePreview
          values={props.values}
          compact={props.compact}
          layout="focus"
          accentHex={props.accentHex}
          layoutPreview={props.layoutPreview}
          onPlacementDrag={props.onPlacementDrag}
          onSelectLabel={props.onSelectLabel}
          boardTools={props.boardTools}
        />
        {props.belowPreview ? <div className="mt-3">{props.belowPreview}</div> : null}
      </aside>
    </div>
  );
}

/** Sticky-preview placement guides from the layout designer. */
type LayoutPreviewGuide =
  | {
      kind: "chip";
      x: number;
      y: number;
      token?: string;
    }
  | {
      kind: "banner";
      xStart: number;
      xEnd: number;
      yStart: number;
      yEnd: number;
      fill_color?: string;
      fill_opacity?: number;
      border_color?: string;
      border_opacity?: number;
      border_thickness?: number;
      fade_top?: number;
      fade_right?: number;
      fade_bottom?: number;
      fade_left?: number;
      rotation?: number;
    };

function normalizeLayoutRotation(raw: unknown): number {
  const deg = Number(raw);
  if (!Number.isFinite(deg)) return 0;
  let snapped = Math.round(deg / 45) * 45;
  snapped = ((snapped % 360) + 360) % 360;
  if (snapped >= 180) snapped -= 360;
  return snapped;
}

/** Match fill shape max (2.5× axis); half hangs past 0..1 when the center sits on an edge. */
const DESK_SPAN_FRAC_PAD = 1.25;

/** Centers stay on the poster so shapes can hang off, but not fly away. */
function clampCenterPlacementFrac(raw: unknown, fallback = 0.5): number {
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(0, Math.min(1, n));
}

/** Fill span edges (derived from center + size); allow half-size overhang. */
function clampSpanPlacementFrac(raw: unknown, fallback = 0.5): number {
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(-DESK_SPAN_FRAC_PAD, Math.min(1 + DESK_SPAN_FRAC_PAD, n));
}

/** Clamp fill edge fade depth to ``[0, 0.5]`` of the local shape axis. */
function normalizeDeskFadeEdge(raw: unknown): number {
  const n = Number(raw);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(0.5, n));
}

/** Approximate Pillow ``_fill_fade_ramp_alpha`` smoothstep as CSS mask stops. */
function deskFillFadeGradient(direction: string, fadeFrac: number): string {
  const p = Math.max(0, Math.min(50, fadeFrac * 100));
  // Sample Hermite smoothstep at a few points inside the fade band.
  const stop = (t: number, alpha: number) => {
    const pct = (p * Math.max(0, Math.min(1, t))).toFixed(2);
    const a = Math.max(0, Math.min(1, alpha)).toFixed(3);
    return `rgba(0,0,0,${a}) ${pct}%`;
  };
  // t^2*(3-2t) at 0, 0.2, 0.4, 0.6, 0.8, 1
  const body = [
    stop(0, 0),
    stop(0.2, 0.104),
    stop(0.4, 0.352),
    stop(0.6, 0.648),
    stop(0.8, 0.896),
    stop(1, 1),
    `#000 ${p.toFixed(2)}%`,
    "#000 100%",
  ].join(", ");
  return `linear-gradient(${direction}, ${body})`;
}

/** CSS mask ramps matching Pillow edge fades (intersected). */
function deskFillFadeMaskStyle(fades: {
  top: number;
  right: number;
  bottom: number;
  left: number;
}): CSSProperties | null {
  const layers: string[] = [];
  if (fades.top > 0) layers.push(deskFillFadeGradient("to bottom", fades.top));
  if (fades.bottom > 0) layers.push(deskFillFadeGradient("to top", fades.bottom));
  if (fades.left > 0) layers.push(deskFillFadeGradient("to right", fades.left));
  if (fades.right > 0) layers.push(deskFillFadeGradient("to left", fades.right));
  if (!layers.length) return null;
  const joined = layers.join(", ");
  const multi = layers.length > 1;
  return {
    WebkitMaskImage: joined,
    maskImage: joined,
    ...(multi
      ? {
          // WebKit: each successive layer is source-in'd against the prior result.
          WebkitMaskComposite: "source-in",
          maskComposite: "intersect" as const,
        }
      : null),
    WebkitMaskSize: "100% 100%",
    maskSize: "100% 100%",
    WebkitMaskRepeat: "no-repeat",
    maskRepeat: "no-repeat",
  };
}

/** Desk/sticky fill: local width×height box, then CSS-clockwise rotate (matches bake). */
function deskFillBandStyle(
  x0: number,
  x1: number,
  y0: number,
  y1: number,
  fill: string,
  rotation: unknown,
  extra?: CSSProperties,
  border?: { color: string; opacity: number; thicknessPx: number } | null,
  fades?: { top?: number; right?: number; bottom?: number; left?: number } | null,
): CSSProperties {
  const xa = clampSpanPlacementFrac(x0, 0);
  const xb = clampSpanPlacementFrac(x1, 1);
  const ya = clampSpanPlacementFrac(y0, 0);
  const yb = clampSpanPlacementFrac(y1, 0.12);
  const widthFrac = Math.abs(xb - xa);
  const heightFrac = Math.abs(yb - ya);
  const left = Math.min(xa, xb) * 100;
  const top = Math.min(ya, yb) * 100;
  const width = widthFrac * 100;
  const height = heightFrac * 100;
  const rot = normalizeLayoutRotation(rotation);
  const fade = {
    top: normalizeDeskFadeEdge(fades?.top),
    right: normalizeDeskFadeEdge(fades?.right),
    bottom: normalizeDeskFadeEdge(fades?.bottom),
    left: normalizeDeskFadeEdge(fades?.left),
  };
  const borderOn =
    border &&
    border.opacity > 0 &&
    border.thicknessPx > 0 &&
    Number.isFinite(border.thicknessPx);
  const stroke = borderOn
    ? `${Math.max(1, Math.round(border.thicknessPx))}px solid ${hexToRgba(border.color, border.opacity)}`
    : undefined;
  // Faded edges skip their border; use per-side when any fade is on.
  const anyFade = fade.top > 0 || fade.right > 0 || fade.bottom > 0 || fade.left > 0;
  const borderStyle: CSSProperties = stroke
    ? anyFade
      ? {
          borderTop: fade.top > 0 ? "none" : stroke,
          borderRight: fade.right > 0 ? "none" : stroke,
          borderBottom: fade.bottom > 0 ? "none" : stroke,
          borderLeft: fade.left > 0 ? "none" : stroke,
        }
      : { border: stroke }
    : {};
  const maskStyle = deskFillFadeMaskStyle(fade);
  return {
    left: `${left}%`,
    top: `${top}%`,
    width: `${Math.max(0.5, width)}%`,
    height: `${Math.max(0.5, height)}%`,
    backgroundColor: fill,
    boxSizing: "border-box",
    ...borderStyle,
    ...(maskStyle || null),
    ...(rot % 360 !== 0
      ? { transform: `rotate(${rot}deg)`, transformOrigin: "center center" }
      : null),
    ...extra,
  };
}

function layoutGuideKey(guide: LayoutPreviewGuide | null | undefined): string {
  if (!guide) return "";
  if (guide.kind === "banner") {
    return `b:${guide.xStart}:${guide.xEnd}:${guide.yStart}:${guide.yEnd}:${guide.fill_color || ""}:${guide.fill_opacity ?? ""}:${guide.border_color || ""}:${guide.border_opacity ?? ""}:${guide.border_thickness ?? ""}:${guide.fade_top ?? 0}:${guide.fade_right ?? 0}:${guide.fade_bottom ?? 0}:${guide.fade_left ?? 0}:${guide.rotation ?? 0}`;
  }
  return `c:${guide.x}:${guide.y}:${guide.token || ""}`;
}

/** Parse #RRGGBB into an rgba() string. */
function hexToRgba(hex: string, alpha: number): string {
  const raw = String(hex || "").trim();
  const m = /^#?([0-9a-f]{6})$/i.exec(raw);
  const a = Math.max(0, Math.min(1, alpha));
  if (!m) return `rgba(15, 23, 42, ${a})`;
  const n = parseInt(m[1], 16);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

/** Match Pillow ``_clamp_box_to_image`` / badge edge inset (margin 8 bake-px). */
function clampBoxBakePx(
  ax: number,
  ay: number,
  boxW: number,
  boxH: number,
  bakeW: number,
  bakeH: number,
  margin = 8,
): { x0: number; y0: number } {
  const w = Math.max(1, Math.round(boxW));
  const h = Math.max(1, Math.round(boxH));
  const maxX = Math.max(margin, bakeW - w - margin);
  const maxY = Math.max(margin, bakeH - h - margin);
  // Python uses ``ax - w // 2`` (floor toward -inf for positives = trunc).
  let x0 = Math.floor(ax) - Math.floor(w / 2);
  let y0 = Math.floor(ay) - Math.floor(h / 2);
  x0 = Math.max(margin, Math.min(maxX, x0));
  y0 = Math.max(margin, Math.min(maxY, y0));
  return { x0, y0 };
}

/** Convert a pointer frac into the clamped visual center (matches bake). */
function clampedPlacementFrac(
  frac: { x: number; y: number },
  boxW: number,
  boxH: number,
  bakeW: number,
  bakeH: number,
): { x: number; y: number } {
  const w = Math.max(1, Math.round(boxW));
  const h = Math.max(1, Math.round(boxH));
  const { x0, y0 } = clampBoxBakePx(frac.x * bakeW, frac.y * bakeH, w, h, bakeW, bakeH);
  // Match Pillow ``mid = origin + size // 2`` so odd boxes land on exact mid bake-px
  // (e.g. 750 on a 1500 canvas), not 750.5 → 751 after Math.round.
  return {
    x: (x0 + Math.floor(w / 2)) / Math.max(1, bakeW),
    y: (y0 + Math.floor(h / 2)) / Math.max(1, bakeH),
  };
}

/** Bake-pixel AABB for desk alignment guides (edges + centers). */
type DeskAlignBox = {
  id: string;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  cx: number;
  cy: number;
};

type DeskAlignGuides = { xs: number[]; ys: number[] };

/** Gap segment drawn while equal-spacing is active. */
type DeskSpacingSegment = {
  axis: "x" | "y";
  start: number;
  end: number;
  /** Perpendicular bake-px center for the marker. */
  cross: number;
};

type DeskSpacingGuides = { segments: DeskSpacingSegment[] };

function deskAlignBoxFromChip(
  id: string,
  fx: number,
  fy: number,
  boxW: number,
  boxH: number,
  bakeW: number,
  bakeH: number,
): DeskAlignBox {
  const w = Math.max(1, Math.round(boxW));
  const h = Math.max(1, Math.round(boxH));
  const { x0, y0, x1, y1 } = deskChipBoxFromCenter(fx, fy, w, h, bakeW, bakeH);
  return {
    id,
    x0,
    y0,
    x1,
    y1,
    cx: x0 + Math.floor(w / 2),
    cy: y0 + Math.floor(h / 2),
  };
}

function deskAlignBoxFromFill(
  id: string,
  lab: Record<string, unknown>,
  bakeW: number,
  bakeH: number,
): DeskAlignBox {
  const xa = clampSpanPlacementFrac(Number(lab.x_start) || 0, 0);
  const xb = clampSpanPlacementFrac(Number(lab.x_end) || 1, 1);
  const ya = clampSpanPlacementFrac(Number(lab.y_start) || 0, 0);
  const yb = clampSpanPlacementFrac(Number(lab.y_end) || 0.12, 0.12);
  const x0 = Math.round(Math.min(xa, xb) * bakeW);
  const x1 = Math.max(x0 + 1, Math.round(Math.max(xa, xb) * bakeW));
  const y0 = Math.round(Math.min(ya, yb) * bakeH);
  const y1 = Math.max(y0 + 1, Math.round(Math.max(ya, yb) * bakeH));
  return {
    id,
    x0,
    y0,
    x1,
    y1,
    cx: x0 + Math.floor((x1 - x0) / 2),
    cy: y0 + Math.floor((y1 - y0) / 2),
  };
}

/** Chip AABB from center frac without forcing the box fully on-canvas. */
function deskChipBoxFromCenter(
  fx: number,
  fy: number,
  boxW: number,
  boxH: number,
  bakeW: number,
  bakeH: number,
): { x0: number; y0: number; x1: number; y1: number } {
  const w = Math.max(1, Math.round(boxW));
  const h = Math.max(1, Math.round(boxH));
  const ax = clampCenterPlacementFrac(fx, 0.5) * bakeW;
  const ay = clampCenterPlacementFrac(fy, 0.5) * bakeH;
  const x0 = Math.floor(ax) - Math.floor(w / 2);
  const y0 = Math.floor(ay) - Math.floor(h / 2);
  return { x0, y0, x1: x0 + w, y1: y0 + h };
}

function deskAlignBoxesForLabels(
  labels: Record<string, unknown>[],
  sprites: Record<string, { w: number; h: number }>,
  bakeW: number,
  bakeH: number,
  excludeId?: string | null,
): DeskAlignBox[] {
  const out: DeskAlignBox[] = [];
  for (const lab of labels) {
    const id = String(lab.id || "");
    if (!id || (excludeId && id === excludeId)) continue;
    const token = String(lab.token || "").trim();
    const style = String(lab.style || "").trim().toLowerCase();
    const isFill = token === "FillRectangle" || token === "Banner" || style === "banner";
    if (isFill) {
      out.push(deskAlignBoxFromFill(id, lab, bakeW, bakeH));
      continue;
    }
    const sprite = sprites[id];
    if (!sprite || !(sprite.w > 0) || !(sprite.h > 0)) continue;
    const ax = Number(lab.x);
    const ay = Number(lab.y);
    const fx = Number.isFinite(ax) ? Math.max(0, Math.min(1, ax)) : 0.5;
    const fy = Number.isFinite(ay) ? Math.max(0, Math.min(1, ay)) : 0.5;
    out.push(deskAlignBoxFromChip(id, fx, fy, sprite.w, sprite.h, bakeW, bakeH));
  }
  return out;
}

/**
 * Magnetize a moving box to other labels' edges/centers within ``thresholdPx``.
 * Returns bake-pixel delta for the box origin/center and guide line positions.
 */
function snapDeskBoxToAlignments(
  moving: DeskAlignBox,
  targets: DeskAlignBox[],
  thresholdPx = 3,
): { dx: number; dy: number; guides: DeskAlignGuides } {
  const thresh = Math.max(0, Math.round(thresholdPx));
  const movingX = [moving.x0, moving.cx, moving.x1];
  const movingY = [moving.y0, moving.cy, moving.y1];

  let bestDx = 0;
  let bestDxDist = thresh + 1;
  let bestDy = 0;
  let bestDyDist = thresh + 1;

  for (const t of targets) {
    const tx = [t.x0, t.cx, t.x1];
    const ty = [t.y0, t.cy, t.y1];
    for (const ml of movingX) {
      for (const tl of tx) {
        const d = tl - ml;
        const dist = Math.abs(d);
        if (dist <= thresh && dist < bestDxDist) {
          bestDxDist = dist;
          bestDx = d;
        }
      }
    }
    for (const ml of movingY) {
      for (const tl of ty) {
        const d = tl - ml;
        const dist = Math.abs(d);
        if (dist <= thresh && dist < bestDyDist) {
          bestDyDist = dist;
          bestDy = d;
        }
      }
    }
  }

  const dx = bestDxDist <= thresh ? bestDx : 0;
  const dy = bestDyDist <= thresh ? bestDy : 0;
  const shifted: DeskAlignBox = {
    ...moving,
    x0: moving.x0 + dx,
    x1: moving.x1 + dx,
    cx: moving.cx + dx,
    y0: moving.y0 + dy,
    y1: moving.y1 + dy,
    cy: moving.cy + dy,
  };
  const xs = new Set<number>();
  const ys = new Set<number>();
  const sx = [shifted.x0, shifted.cx, shifted.x1];
  const sy = [shifted.y0, shifted.cy, shifted.y1];
  for (const t of targets) {
    for (const ml of sx) {
      for (const tl of [t.x0, t.cx, t.x1]) {
        if (Math.abs(ml - tl) <= 0.5) xs.add(tl);
      }
    }
    for (const ml of sy) {
      for (const tl of [t.y0, t.cy, t.y1]) {
        if (Math.abs(ml - tl) <= 0.5) ys.add(tl);
      }
    }
  }
  return {
    dx,
    dy,
    guides: { xs: [...xs].sort((a, b) => a - b), ys: [...ys].sort((a, b) => a - b) },
  };
}

function deskBoxesOverlapY(a: DeskAlignBox, b: DeskAlignBox): boolean {
  return a.y0 < b.y1 && b.y0 < a.y1;
}

function deskBoxesOverlapX(a: DeskAlignBox, b: DeskAlignBox): boolean {
  return a.x0 < b.x1 && b.x0 < a.x1;
}

function deskConsecutiveGapsX(
  boxes: DeskAlignBox[],
): Array<{ gap: number; left: DeskAlignBox; right: DeskAlignBox }> {
  const sorted = [...boxes].sort((a, b) => a.x0 - b.x0 || a.cx - b.cx);
  const out: Array<{ gap: number; left: DeskAlignBox; right: DeskAlignBox }> = [];
  for (let i = 0; i < sorted.length - 1; i++) {
    const left = sorted[i];
    const right = sorted[i + 1];
    if (!deskBoxesOverlapY(left, right)) continue;
    const gap = right.x0 - left.x1;
    if (gap > 0) out.push({ gap, left, right });
  }
  return out;
}

function deskConsecutiveGapsY(
  boxes: DeskAlignBox[],
): Array<{ gap: number; top: DeskAlignBox; bottom: DeskAlignBox }> {
  const sorted = [...boxes].sort((a, b) => a.y0 - b.y0 || a.cy - b.cy);
  const out: Array<{ gap: number; top: DeskAlignBox; bottom: DeskAlignBox }> = [];
  for (let i = 0; i < sorted.length - 1; i++) {
    const top = sorted[i];
    const bottom = sorted[i + 1];
    if (!deskBoxesOverlapX(top, bottom)) continue;
    const gap = bottom.y0 - top.y1;
    if (gap > 0) out.push({ gap, top, bottom });
  }
  return out;
}

/**
 * Magnetize so gaps to nearest neighbors match an existing same-row/column gap.
 * Also equalizes when the moving box sits between two neighbors.
 */
function snapDeskBoxToEqualSpacing(
  moving: DeskAlignBox,
  targets: DeskAlignBox[],
  thresholdPx = 3,
): { dx: number; dy: number; guides: DeskSpacingGuides } {
  const thresh = Math.max(0, Math.round(thresholdPx));
  let bestDx = 0;
  let bestDxDist = thresh + 1;
  let bestDy = 0;
  let bestDyDist = thresh + 1;
  let bestXSegments: DeskSpacingSegment[] = [];
  let bestYSegments: DeskSpacingSegment[] = [];

  const considerX = (dx: number, segments: DeskSpacingSegment[]) => {
    const dist = Math.abs(dx);
    if (dist <= thresh && dist < bestDxDist) {
      bestDxDist = dist;
      bestDx = dx;
      bestXSegments = segments;
    }
  };
  const considerY = (dy: number, segments: DeskSpacingSegment[]) => {
    const dist = Math.abs(dy);
    if (dist <= thresh && dist < bestDyDist) {
      bestDyDist = dist;
      bestDy = dy;
      bestYSegments = segments;
    }
  };

  const peersX = targets.filter((t) => deskBoxesOverlapY(moving, t));
  const peersY = targets.filter((t) => deskBoxesOverlapX(moving, t));
  const gapsX = deskConsecutiveGapsX(peersX);
  const gapsY = deskConsecutiveGapsY(peersY);
  const w = moving.x1 - moving.x0;
  const h = moving.y1 - moving.y0;

  let left: DeskAlignBox | null = null;
  let right: DeskAlignBox | null = null;
  let leftDist = Infinity;
  let rightDist = Infinity;
  for (const p of peersX) {
    if (p.x1 <= moving.x0) {
      const d = moving.x0 - p.x1;
      if (d < leftDist) {
        leftDist = d;
        left = p;
      }
    }
    if (p.x0 >= moving.x1) {
      const d = p.x0 - moving.x1;
      if (d < rightDist) {
        rightDist = d;
        right = p;
      }
    }
  }

  // Between two neighbors: equalize left/right gaps.
  if (left && right) {
    const inner = right.x0 - left.x1 - w;
    if (inner >= 0) {
      const idealX0 = left.x1 + Math.floor(inner / 2);
      considerX(idealX0 - moving.x0, [
        { axis: "x", start: left.x1, end: idealX0, cross: moving.cy },
        { axis: "x", start: idealX0 + w, end: right.x0, cross: moving.cy },
      ]);
    }
  } else {
    // Outside a pair: match nearest-neighbor gap to any existing row gap.
    if (left) {
      for (const pair of gapsX) {
        const idealX0 = left.x1 + pair.gap;
        considerX(idealX0 - moving.x0, [
          { axis: "x", start: left.x1, end: idealX0, cross: moving.cy },
          {
            axis: "x",
            start: pair.left.x1,
            end: pair.right.x0,
            cross: Math.round((pair.left.cy + pair.right.cy) / 2),
          },
        ]);
      }
    }
    if (right) {
      for (const pair of gapsX) {
        const idealX0 = right.x0 - pair.gap - w;
        considerX(idealX0 - moving.x0, [
          { axis: "x", start: idealX0 + w, end: right.x0, cross: moving.cy },
          {
            axis: "x",
            start: pair.left.x1,
            end: pair.right.x0,
            cross: Math.round((pair.left.cy + pair.right.cy) / 2),
          },
        ]);
      }
    }
  }

  let above: DeskAlignBox | null = null;
  let below: DeskAlignBox | null = null;
  let aboveDist = Infinity;
  let belowDist = Infinity;
  for (const p of peersY) {
    if (p.y1 <= moving.y0) {
      const d = moving.y0 - p.y1;
      if (d < aboveDist) {
        aboveDist = d;
        above = p;
      }
    }
    if (p.y0 >= moving.y1) {
      const d = p.y0 - moving.y1;
      if (d < belowDist) {
        belowDist = d;
        below = p;
      }
    }
  }

  if (above && below) {
    const inner = below.y0 - above.y1 - h;
    if (inner >= 0) {
      const idealY0 = above.y1 + Math.floor(inner / 2);
      considerY(idealY0 - moving.y0, [
        { axis: "y", start: above.y1, end: idealY0, cross: moving.cx },
        { axis: "y", start: idealY0 + h, end: below.y0, cross: moving.cx },
      ]);
    }
  } else {
    if (above) {
      for (const pair of gapsY) {
        const idealY0 = above.y1 + pair.gap;
        considerY(idealY0 - moving.y0, [
          { axis: "y", start: above.y1, end: idealY0, cross: moving.cx },
          {
            axis: "y",
            start: pair.top.y1,
            end: pair.bottom.y0,
            cross: Math.round((pair.top.cx + pair.bottom.cx) / 2),
          },
        ]);
      }
    }
    if (below) {
      for (const pair of gapsY) {
        const idealY0 = below.y0 - pair.gap - h;
        considerY(idealY0 - moving.y0, [
          { axis: "y", start: idealY0 + h, end: below.y0, cross: moving.cx },
          {
            axis: "y",
            start: pair.top.y1,
            end: pair.bottom.y0,
            cross: Math.round((pair.top.cx + pair.bottom.cx) / 2),
          },
        ]);
      }
    }
  }

  return {
    dx: bestDxDist <= thresh ? bestDx : 0,
    dy: bestDyDist <= thresh ? bestDy : 0,
    guides: {
      segments: [
        ...(bestDxDist <= thresh ? bestXSegments : []),
        ...(bestDyDist <= thresh ? bestYSegments : []),
      ],
    },
  };
}

/** Equal-spacing markers for a placed box (segments only when within threshold). */
function collectDeskEqualSpacingGuides(
  moving: DeskAlignBox,
  targets: DeskAlignBox[],
  thresholdPx = 0.5,
): DeskSpacingGuides {
  return snapDeskBoxToEqualSpacing(moving, targets, thresholdPx).guides;
}

/** Shared glow styles for poster midlines (horizontal hairlines need extra weight). */
function midlineGlowStyle(axis: "v" | "h", lit: boolean, accent: string): CSSProperties {
  if (!lit) {
    return { backgroundColor: "rgba(148,163,184,0.35)" };
  }
  if (axis === "h") {
    return {
      backgroundColor: accent,
      height: 2,
      boxShadow: `0 0 0 1px ${accent}66, 0 0 12px ${accent}, 0 0 22px ${accent}aa`,
    };
  }
  return {
    backgroundColor: accent,
    boxShadow: `0 0 0 1px ${accent}55, 0 0 10px ${accent}, 0 0 18px ${accent}88`,
  };
}

/** Style fingerprint for sprite refetch (ignores placement). */
function layoutLabelSpriteStyleKey(label: Record<string, unknown> | null | undefined): string {
  if (!label) return "";
  const {
    x: _x,
    y: _y,
    row: _row,
    col: _col,
    id: _id,
    ...style
  } = label;
  return JSON.stringify(style);
}

/** Layout designer with shared sticky preview (Settings + onboarding). */
function PosterArtOverlaysBlock(props: {
  values: FieldValueMap;
  accentHex: string;
  compact?: boolean;
  recipeStudio?: {
    profileKey: string;
    layoutJson: RecipeStudioLayout;
    onSave: (layout: RecipeStudioLayout) => Promise<void>;
  };
  onStudioDirtyChange?: (dirty: boolean) => void;
}) {
  const [layoutPreview, setLayoutPreview] = useState<{
    profileKey: string;
    labelsJson?: string;
    grayscale: boolean;
    baseUrl?: string | null;
    sampleTokens?: Record<string, string> | null;
    sampleTokensJson?: string;
    guide?: LayoutPreviewGuide | null;
    markers?: Array<{ id: string; n: number; x: number; y: number }> | null;
    listHovering?: boolean;
    hoveredId?: string | null;
    selectedId?: string | null;
    placementControlsHot?: boolean;
  } | null>(null);
  const [previewArtControls, setPreviewArtControls] = useState<ReactNode>(null);
  const [layoutHeaderActions, setLayoutHeaderActions] = useState<ReactNode>(null);
  const [boardTools, setBoardTools] = useState<LayoutBoardTools>(DEFAULT_LAYOUT_BOARD_TOOLS);
  const placementDragRef = useRef<((x: number, y: number, labelId?: string) => void) | null>(null);
  const selectLabelRef = useRef<((id: string | null) => void) | null>(null);
  const registerPlacementDrag = useCallback(
    (handler: ((x: number, y: number, labelId?: string) => void) | null) => {
      placementDragRef.current = handler;
    },
    [],
  );
  const registerSelectLabel = useCallback((handler: ((id: string | null) => void) | null) => {
    selectLabelRef.current = handler;
  }, []);
  const handlePlacementDrag = useCallback((x: number, y: number, labelId?: string) => {
    placementDragRef.current?.(x, y, labelId);
  }, []);
  const handleSelectLabel = useCallback((id: string | null) => {
    selectLabelRef.current?.(id);
  }, []);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable) return;
      if (event.key === "h" || event.key === "H") {
        event.preventDefault();
        setBoardTools((prev) => ({ ...prev, pan: !prev.pan }));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const handleLayoutPreviewChange = useCallback(
    (state: {
      profileKey: string;
      labels: unknown[];
      grayscale: boolean;
      baseUrl?: string | null;
      sampleTokens?: Record<string, string> | null;
      guide?: LayoutPreviewGuide | null;
      markers?: Array<{ id: string; n: number; x: number; y: number }> | null;
      listHovering?: boolean;
      hoveredId?: string | null;
      selectedId?: string | null;
      placementControlsHot?: boolean;
    }) => {
      const labelsJson = JSON.stringify(state.labels);
      const baseUrl = state.baseUrl || null;
      const sampleTokens = state.sampleTokens || null;
      const sampleTokensJson = JSON.stringify(sampleTokens || {});
      const guide = state.guide || null;
      const guideKey = layoutGuideKey(guide);
      const markers = state.markers || null;
      const markersKey = (markers || []).map((m) => `${m.id}:${m.n}:${m.x}:${m.y}`).join("|");
      const listHovering = Boolean(state.listHovering);
      const hoveredId = state.hoveredId || null;
      const selectedId = state.selectedId || null;
      const placementControlsHot = Boolean(state.placementControlsHot);
      setLayoutPreview((prev) => {
        const prevGuideKey = layoutGuideKey(prev?.guide);
        const prevMarkersKey = (prev?.markers || []).map((m) => `${m.id}:${m.n}:${m.x}:${m.y}`).join("|");
        if (
          prev &&
          prev.profileKey === state.profileKey &&
          prev.labelsJson === labelsJson &&
          prev.grayscale === state.grayscale &&
          (prev.baseUrl || null) === baseUrl &&
          (prev.sampleTokensJson || "{}") === sampleTokensJson &&
          prevGuideKey === guideKey &&
          prevMarkersKey === markersKey &&
          Boolean(prev.listHovering) === listHovering &&
          (prev.hoveredId || null) === hoveredId &&
          (prev.selectedId || null) === selectedId &&
          Boolean(prev.placementControlsHot) === placementControlsHot
        ) {
          return prev;
        }
        return {
          profileKey: state.profileKey,
          labelsJson,
          grayscale: state.grayscale,
          baseUrl,
          sampleTokens,
          sampleTokensJson,
          guide,
          markers,
          listHovering,
          hoveredId,
          selectedId,
          placementControlsHot,
        };
      });
    },
    [],
  );
  return (
    <PosterOverlayControlsWithPreview
      values={props.values}
      compact={props.compact}
      accentHex={props.accentHex}
      layoutPreview={layoutPreview}
      belowPreview={previewArtControls}
      onPlacementDrag={handlePlacementDrag}
      onSelectLabel={handleSelectLabel}
      boardTools={boardTools}
      onBoardToolsChange={setBoardTools}
      controls={
        <SettingsDensityFrame legend="Layout designer" legendEnd={layoutHeaderActions}>
          <PosterLayoutDesigner
            accentHex={props.accentHex}
            compact={props.compact}
            recipeStudio={props.recipeStudio}
            onPreviewChange={handleLayoutPreviewChange}
            onPreviewArtControlsChange={setPreviewArtControls}
            onHeaderActionsChange={setLayoutHeaderActions}
            onDirtyChange={props.recipeStudio ? props.onStudioDirtyChange : undefined}
            onRegisterPlacementDrag={registerPlacementDrag}
            onRegisterSelectLabel={registerSelectLabel}
          />
        </SettingsDensityFrame>
      }
    />
  );
}

/** Shared copy for TMDB poster language (shown once above the master gate). */
function PosterLanguageSettingsDescription(props: {
  spacing: "settings" | "wizard";
  /** When true, omit the inner heading (Density frame already provides the legend). */
  omitHeading?: boolean;
}) {
  const top = props.omitHeading ? "" : props.spacing === "settings" ? "mt-2" : "mb-2";
  return (
    <div className={top}>
      {props.omitHeading ? null : (
        <div className={SETTINGS_DENSITY_LEGEND_CLASS}>Poster sources</div>
      )}
      <p
        className={`ui-field-description leading-relaxed ${
          props.omitHeading ? "" : props.spacing === "settings" ? "mt-1" : "mt-1 mb-0"
        }`}
      >
        Choose the clean poster to composite before overlays. Radarr/Sonarr uses posters from sync. TMDB (language)
        looks up posters by language. Media server uses what Plex, Jellyfin, or Emby show today (good if you manually
        pick posters in media players).
      </p>
      <p className={`ui-field-description leading-relaxed mt-2 text-slate-400 ${props.spacing === "wizard" ? "mb-0" : ""}`}>
        When Radarr / Sonarr is selected, titles in libraries not managed by Radarr or Sonarr use the poster already on
        the media server.
      </p>
    </div>
  );
}

function PosterLanguageTmdbOrderDescription(props: { spacing: "settings" | "wizard" }) {
  return (
    <p
      className={`ui-field-description leading-relaxed ${
        props.spacing === "settings" ? "mb-2" : "mb-2"
      }`}
    >
      TMDB language order: original language (optional), then Language below, then Arr poster if no exact TMDB hit.
      {props.spacing === "settings"
        ? " When saving language changes, you can refresh now or wait for the next sync."
        : ""}
    </p>
  );
}

function PosterGrayscaleDescription(props: { spacing: "settings" | "wizard" }) {
  const top = props.spacing === "settings" ? "mt-1" : "mb-2";
  return (
    <p className={`ui-field-description leading-relaxed ${top}`}>
      Dim the poster so placeholders stand out in the library grid.
    </p>
  );
}

function PosterBadgeDescription(props: { spacing: "settings" | "wizard" }) {
  const top = props.spacing === "settings" ? "mt-1" : "mb-2";
  return (
    <p className={`ui-field-description leading-relaxed ${top}`}>
      Placeholdarr logo badge on the poster. Prefer the layout designer Badge label instead.
    </p>
  );
}

function PosterPlaceholderBannerDescription(props: { spacing: "settings" | "wizard" }) {
  const top = props.spacing === "settings" ? "mt-1" : "mb-2";
    return (
      <p className={`ui-field-description leading-relaxed ${top}`}>
        Legacy PLACEHOLDER banner toggle. New installs should place a PLACEHOLDER label in the layout designer instead.
      </p>
    );
  }

function ComingSoonPosterBannerDescription(props: { spacing: "settings" | "wizard" }) {
  const top = props.spacing === "settings" ? "mt-1" : "mb-2";
    return (
      <p className={`ui-field-description leading-relaxed ${top}`}>
        Legacy Coming Soon banner toggle. Unreleased titles already use the Coming Soon layout profile; place a
        Coming Soon / New Ep. label there in the designer.
      </p>
    );
  }

function posterOverlaySettingOn(value: unknown): boolean {
  if (typeof value === "boolean") return value;
  const raw = String(value ?? "").trim().toLowerCase();
  return raw === "1" || raw === "true" || raw === "yes" || raw === "on";
}

function snapFracToBakeGrid(frac: number, dim: number, step: number): number {
  const d = Math.max(1, dim);
  const s = Math.max(1, Math.round(step));
  const px = Math.round(Math.max(0, Math.min(1, frac)) * d);
  const snapped = Math.round(px / s) * s;
  return Math.max(0, Math.min(1, snapped / d));
}

/** Magnetic pull to poster center when within ``thresholdPx`` bake pixels on an axis. */
function snapFracToBakeCenter(
  frac: { x: number; y: number },
  bakeW: number,
  bakeH: number,
  thresholdPx = 3,
): { x: number; y: number } {
  const w = Math.max(1, bakeW);
  const h = Math.max(1, bakeH);
  const cx = w / 2;
  const cy = h / 2;
  const px = Math.round(Math.max(0, Math.min(1, frac.x)) * w);
  const py = Math.round(Math.max(0, Math.min(1, frac.y)) * h);
  return {
    x: Math.abs(px - cx) <= thresholdPx ? cx / w : frac.x,
    y: Math.abs(py - cy) <= thresholdPx ? cy / h : frac.y,
  };
}

function PosterOverlayPreviewTile(props: {
  src: string;
  label: string;
  aspect: string;
  /** Fixed width class (e.g. ``w-[14rem]``). Required so absolute-fit images do not collapse. */
  widthClass: string;
  /** Optional placement guides for the layout designer selection. */
  guide?: (LayoutPreviewGuide & { accentHex?: string; bakeW?: number; bakeH?: number }) | null;
  /** Number badges while hovering the designer asset list. */
  markers?: Array<{ id: string; n: number; x: number; y: number }> | null;
  hoveredMarkerId?: string | null;
  accentHex?: string;
  /** When set with a chip guide, the selected chip can be dragged on the bake preview. */
  onPlacementDrag?: (x: number, y: number) => void;
  /** Keep the drag handle visible while X/Y bake-px controls are in use. */
  placementControlsHot?: boolean;
  boardTools?: LayoutBoardTools;
  /** Bake-accurate PNG ghost for the selected chip/badge. */
  spriteUrl?: string | null;
  spriteW?: number;
  spriteH?: number;
}) {
  const [currentSrc, setCurrentSrc] = useState(props.src);
  const [nextSrc, setNextSrc] = useState<string | null>(null);
  const [nextVisible, setNextVisible] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [previewHovering, setPreviewHovering] = useState(false);
  const [handleOpaque, setHandleOpaque] = useState(true);
  const [panOffset, setPanOffset] = useState({ x: 0, y: 0 });
  const currentSrcRef = useRef(props.src);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const dragActiveRef = useRef(false);
  const panActiveRef = useRef<{ startX: number; startY: number; originX: number; originY: number } | null>(null);
  /** Pointer minus banner center at grab (keeps strip from jumping under the cursor). */
  const bannerGrabOffsetRef = useRef<{ dx: number; dy: number } | null>(null);
  const boardTools = props.boardTools || DEFAULT_LAYOUT_BOARD_TOOLS;
  const boardToolsRef = useRef(boardTools);
  boardToolsRef.current = boardTools;
  const bakeSizeRef = useRef({ bakeW: 1000, bakeH: 1500 });
  const spriteSizeRef = useRef({ w: 0, h: 0 });
  const panOffsetRef = useRef(panOffset);
  panOffsetRef.current = panOffset;

  useEffect(() => {
    currentSrcRef.current = currentSrc;
  }, [currentSrc]);

  useEffect(() => {
    if (props.src === currentSrcRef.current) return;
    let cancelled = false;
    let timer: number | null = null;
    const preload = new Image();
    preload.onload = () => {
      if (cancelled) return;
      setNextSrc(props.src);
      setNextVisible(false);
      requestAnimationFrame(() => {
        if (cancelled) return;
        setNextVisible(true);
        timer = window.setTimeout(() => {
          if (cancelled) return;
          currentSrcRef.current = props.src;
          setCurrentSrc(props.src);
          setNextSrc(null);
          setNextVisible(false);
        }, 280);
      });
    };
    preload.onerror = () => {
      if (cancelled) return;
      currentSrcRef.current = props.src;
      setCurrentSrc(props.src);
      setNextSrc(null);
      setNextVisible(false);
    };
    preload.src = props.src;
    return () => {
      cancelled = true;
      if (timer != null) window.clearTimeout(timer);
      preload.onload = null;
      preload.onerror = null;
    };
  }, [props.src]);

  const guide = props.guide;
  const boardToolsForColor = props.boardTools || DEFAULT_LAYOUT_BOARD_TOOLS;
  const accent = layoutGuideHex(
    boardToolsForColor,
    guide?.accentHex || props.accentHex || "#FBBF24",
  );
  const bakeW = Math.max(1, guide?.bakeW || 1000);
  const bakeH = Math.max(1, guide?.bakeH || 1500);
  bakeSizeRef.current = { bakeW, bakeH };
  const spriteW = Math.max(0, Math.round(props.spriteW || 0));
  const spriteH = Math.max(0, Math.round(props.spriteH || 0));
  const hasSprite = Boolean(props.spriteUrl && spriteW > 0 && spriteH > 0);
  spriteSizeRef.current = { w: spriteW, h: spriteH };
  const chipGuide = guide?.kind === "chip" ? guide : null;
  const bannerGuide = guide?.kind === "banner" ? guide : null;
  const chipBox =
    chipGuide && hasSprite
      ? deskChipBoxFromCenter(chipGuide.x, chipGuide.y, spriteW, spriteH, bakeW, bakeH)
      : null;
  const chipVisual = chipBox
    ? {
        x: (chipBox.x0 + Math.floor(spriteW / 2)) / bakeW,
        y: (chipBox.y0 + Math.floor(spriteH / 2)) / bakeH,
        leftPct: (chipBox.x0 / bakeW) * 100,
        topPct: (chipBox.y0 / bakeH) * 100,
        widthPct: (spriteW / bakeW) * 100,
        heightPct: (spriteH / bakeH) * 100,
      }
    : chipGuide
      ? { x: chipGuide.x, y: chipGuide.y, leftPct: chipGuide.x * 100, topPct: chipGuide.y * 100, widthPct: 0, heightPct: 0 }
      : null;
  // Glow only at the exact bake-canvas midpoint (e.g. 500/750 or 960/540).
  const glowX = Boolean(chipVisual && Math.round(chipVisual.x * bakeW) === bakeW / 2);
  const glowY = Boolean(chipVisual && Math.round(chipVisual.y * bakeH) === bakeH / 2);
  const panMode = boardTools.pan;
  const canDrag = Boolean((chipGuide || bannerGuide) && props.onPlacementDrag && !panMode);
  const wantHandleVisible = Boolean(
    canDrag && (previewHovering || dragging || props.placementControlsHot),
  );
  const bannerCenter = bannerGuide
    ? {
        x: (bannerGuide.xStart + bannerGuide.xEnd) / 2,
        y: (bannerGuide.yStart + bannerGuide.yEnd) / 2,
      }
    : null;

  useEffect(() => {
    if (!canDrag) {
      setHandleOpaque(false);
      return;
    }
    if (wantHandleVisible) {
      setHandleOpaque(true);
      return;
    }
    const timer = window.setTimeout(() => setHandleOpaque(false), 1000);
    return () => window.clearTimeout(timer);
  }, [canDrag, wantHandleVisible]);

  const fracFromClient = useCallback((clientX: number, clientY: number) => {
    const el = stageRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    // Pointer may leave the stage; finalize clamps centers to the poster.
    const x = (clientX - rect.left) / rect.width;
    const y = (clientY - rect.top) / rect.height;
    return { x, y };
  }, []);

  const snapPlacementFrac = useCallback((frac: { x: number; y: number }) => {
    const size = bakeSizeRef.current;
    const t = boardToolsRef.current;
    let next = {
      x: clampCenterPlacementFrac(frac.x, 0.5),
      y: clampCenterPlacementFrac(frac.y, 0.5),
    };
    if (t.snap && t.snapStep > 1) {
      next = {
        x: snapFracToBakeGrid(next.x, size.bakeW, t.snapStep),
        y: snapFracToBakeGrid(next.y, size.bakeH, t.snapStep),
      };
    }
    // Always magnet to midlines within 3 bake-px (independent of Grid Snap).
    return snapFracToBakeCenter(next, size.bakeW, size.bakeH, 3);
  }, []);

  const finalizeChipPlacementFrac = useCallback((frac: { x: number; y: number }) => {
    return snapPlacementFrac(frac);
  }, [snapPlacementFrac]);

  useEffect(() => {
    if (!dragging) return;
    const onMove = (event: PointerEvent) => {
      if (panActiveRef.current) {
        const pan = panActiveRef.current;
        setPanOffset({
          x: pan.originX + (event.clientX - pan.startX),
          y: pan.originY + (event.clientY - pan.startY),
        });
        return;
      }
      if (!dragActiveRef.current || !props.onPlacementDrag) return;
      const next = fracFromClient(event.clientX, event.clientY);
      if (!next) return;
      const off = bannerGrabOffsetRef.current;
      const raw = off ? { x: next.x - off.dx, y: next.y - off.dy } : next;
      if (off) {
        const snapped = snapPlacementFrac(raw);
        props.onPlacementDrag(snapped.x, snapped.y);
      } else {
        const placed = finalizeChipPlacementFrac(raw);
        props.onPlacementDrag(placed.x, placed.y);
      }
    };
    const onUp = () => {
      panActiveRef.current = null;
      dragActiveRef.current = false;
      bannerGrabOffsetRef.current = null;
      setDragging(false);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [dragging, finalizeChipPlacementFrac, fracFromClient, props.onPlacementDrag, snapPlacementFrac]);

  const beginDrag = (event: ReactPointerEvent<HTMLElement>) => {
    if (panMode || !canDrag || !props.onPlacementDrag) return;
    event.preventDefault();
    event.stopPropagation();
    dragActiveRef.current = true;
    setDragging(true);
    const next = fracFromClient(event.clientX, event.clientY);
    if (bannerGuide && bannerCenter && next) {
      bannerGrabOffsetRef.current = { dx: next.x - bannerCenter.x, dy: next.y - bannerCenter.y };
      const snapped = snapPlacementFrac(bannerCenter);
      props.onPlacementDrag(snapped.x, snapped.y);
    } else {
      bannerGrabOffsetRef.current = null;
      if (next) {
        const placed = finalizeChipPlacementFrac(next);
        props.onPlacementDrag(placed.x, placed.y);
      }
    }
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
  };

  const beginPan = (event: ReactPointerEvent<HTMLElement>) => {
    if (!panMode) return;
    event.preventDefault();
    panActiveRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      originX: panOffsetRef.current.x,
      originY: panOffsetRef.current.y,
    };
    setDragging(true);
  };

  const stageCursor = panMode
    ? dragging
      ? "cursor-grabbing select-none"
      : "cursor-grab select-none"
    : canDrag && dragging
      ? "cursor-grabbing select-none"
      : "";

  return (
    <figure
      className={`shrink-0 rounded-lg overflow-hidden border border-[#424753]/40 bg-[#0f1419]/80 ${props.widthClass}`}
    >
      <div
        onPointerEnter={() => setPreviewHovering(true)}
        onPointerLeave={() => setPreviewHovering(false)}
        className={`relative w-full overflow-hidden bg-[#0b111b] ${props.aspect}`}
      >
        <div
          ref={stageRef}
          onPointerDown={panMode ? beginPan : undefined}
          className={`absolute inset-0 touch-none ${stageCursor}`}
          style={{ transform: `translate(${panOffset.x}px, ${panOffset.y}px)` }}
        >
        <img
          src={currentSrc}
          alt={`${props.label} overlay preview`}
          draggable={false}
          className="pointer-events-none absolute inset-0 h-full w-full object-cover"
        />
        {nextSrc ? (
          <img
            src={nextSrc}
            alt=""
            aria-hidden
            draggable={false}
            className={`pointer-events-none absolute inset-0 h-full w-full object-cover transition-opacity duration-300 ease-out ${
              nextVisible ? "opacity-100" : "opacity-0"
            }`}
          />
        ) : null}
        {boardTools.grid ? (
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 z-[3] opacity-50"
            style={{
              backgroundImage: `linear-gradient(to right, ${accent}55 1px, transparent 1px), linear-gradient(to bottom, ${accent}55 1px, transparent 1px)`,
              backgroundSize: `${(boardTools.snapStep / bakeW) * 100}% ${(boardTools.snapStep / bakeH) * 100}%`,
            }}
          />
        ) : null}
        {chipGuide ? (
          <>
            {/* Poster midlines (glow when the chip sits on the bake midpoint). */}
            <div
              aria-hidden
              className="pointer-events-none absolute inset-y-0 z-[4] w-px -translate-x-1/2"
              style={{ left: "50%", ...midlineGlowStyle("v", glowX, accent) }}
            />
            <div
              aria-hidden
              className="pointer-events-none absolute inset-x-0 z-[4] h-px -translate-y-1/2"
              style={{ top: "50%", ...midlineGlowStyle("h", glowY, accent) }}
            />
            {/* Chip position guides follow the clamped visual center (matches bake). */}
            {chipVisual ? (
              <>
                <div
                  aria-hidden
                  className="pointer-events-none absolute inset-y-0 z-[5] w-px -translate-x-1/2"
                  style={{
                    left: `${Math.max(0, Math.min(1, chipVisual.x)) * 100}%`,
                    backgroundColor: `${accent}66`,
                    opacity: wantHandleVisible || dragging ? 1 : 0.45,
                  }}
                />
                <div
                  aria-hidden
                  className="pointer-events-none absolute inset-x-0 z-[5] h-px -translate-y-1/2"
                  style={{
                    top: `${Math.max(0, Math.min(1, chipVisual.y)) * 100}%`,
                    backgroundColor: `${accent}66`,
                    opacity: wantHandleVisible || dragging ? 1 : 0.45,
                  }}
                />
              </>
            ) : null}
            {hasSprite && chipVisual && props.spriteUrl ? (
              <button
                type="button"
                title={canDrag ? "Drag to place" : undefined}
                aria-label={canDrag ? "Drag label position" : "Selected label"}
                tabIndex={canDrag ? 0 : -1}
                onPointerDown={canDrag ? beginDrag : undefined}
                className={`absolute z-[9] overflow-hidden p-0 ${
                  canDrag
                    ? `touch-none ${dragging ? "cursor-grabbing" : "cursor-grab"}`
                    : "pointer-events-none"
                }`}
                style={{
                  left: `${chipVisual.leftPct}%`,
                  top: `${chipVisual.topPct}%`,
                  width: `${chipVisual.widthPct}%`,
                  height: `${chipVisual.heightPct}%`,
                  boxShadow: dragging
                    ? `0 0 0 1px ${accent}, 0 0 14px ${accent}88`
                    : `0 0 0 1px ${accent}55`,
                  background: "transparent",
                }}
              >
                <img
                  src={props.spriteUrl}
                  alt=""
                  draggable={false}
                  className="pointer-events-none h-full w-full select-none object-fill"
                />
              </button>
            ) : null}
          </>
        ) : null}
        {bannerGuide
          ? (() => {
              const x0 = clampSpanPlacementFrac(bannerGuide.xStart, 0);
              const x1 = clampSpanPlacementFrac(bannerGuide.xEnd, 1);
              const y0 = clampSpanPlacementFrac(bannerGuide.yStart, 0);
              const y1 = clampSpanPlacementFrac(bannerGuide.yEnd, 0.12);
              const left = Math.min(x0, x1) * 100;
              const top = Math.min(y0, y1) * 100;
              const width = Math.abs(x1 - x0) * 100;
              const height = Math.abs(y1 - y0) * 100;
              const right = left + width;
              const bottom = top + height;
              const fill = hexToRgba(bannerGuide.fill_color || "#000000", bannerGuide.fill_opacity ?? 0.65);
              const borderSpec = {
                color: bannerGuide.border_color || "#ffffff",
                opacity: Number(bannerGuide.border_opacity ?? 0),
                thicknessPx: Math.max(0, Math.round(Number(bannerGuide.border_thickness ?? 3))),
              };
              const line = (style: CSSProperties, strong = false) => (
                <div
                  aria-hidden
                  className="pointer-events-none absolute z-[5]"
                  style={{
                    ...style,
                    backgroundColor: strong ? accent : `${accent}aa`,
                    boxShadow: strong ? `0 0 0 1px ${accent}55, 0 0 8px ${accent}66` : undefined,
                  }}
                />
              );
              const fillRot = normalizeLayoutRotation(bannerGuide.rotation);
              return (
                <>
                  <div
                    role={canDrag ? "button" : undefined}
                    aria-label={canDrag ? "Drag fill rectangle" : "Selected fill rectangle"}
                    tabIndex={canDrag ? 0 : -1}
                    onPointerDown={canDrag ? beginDrag : undefined}
                    className={`absolute z-[4] ${
                      canDrag
                        ? `touch-none ${dragging ? "cursor-grabbing" : "cursor-grab"}`
                        : "pointer-events-none"
                    }`}
                    style={deskFillBandStyle(
                      x0,
                      x1,
                      y0,
                      y1,
                      fill,
                      fillRot,
                      {
                        boxShadow: dragging
                          ? `0 0 0 1px ${accent}, 0 0 12px ${accent}66`
                          : `0 0 0 1px ${accent}44`,
                      },
                      borderSpec,
                      {
                        top: bannerGuide.fade_top,
                        right: bannerGuide.fade_right,
                        bottom: bannerGuide.fade_bottom,
                        left: bannerGuide.fade_left,
                      },
                    )}
                  />
                  {/* AABB edges mark the thickness box (band center) even when the fill is diagonal. */}
                  {line({ left: `${left}%`, top: `${top}%`, width: 1, height: `${height}%` })}
                  {line(
                    {
                      left: `${right}%`,
                      top: `${top}%`,
                      width: 1,
                      height: `${height}%`,
                      transform: "translateX(-100%)",
                    },
                    true,
                  )}
                  {line({ left: `${left}%`, top: `${top}%`, width: `${width}%`, height: 1 })}
                  {line(
                    {
                      left: `${left}%`,
                      top: `${bottom}%`,
                      width: `${width}%`,
                      height: 1,
                      transform: "translateY(-100%)",
                    },
                    true,
                  )}
                </>
              );
            })()
          : null}
        {props.markers && props.markers.length > 0
          ? [...props.markers]
              .sort((a, b) => {
                // Paint the hovered marker last so it stays above overlapping siblings.
                if (a.id === props.hoveredMarkerId) return 1;
                if (b.id === props.hoveredMarkerId) return -1;
                return 0;
              })
              .map((marker) => {
              const hot = marker.id === props.hoveredMarkerId;
              const markAccent = props.accentHex || accent;
              // Keep the ~20px badge fully inside the frame (edge anchors used to clip).
              const pad = 0.045;
              const x = Math.max(pad, Math.min(1 - pad, marker.x));
              const y = Math.max(pad, Math.min(1 - pad, marker.y));
              return (
                <div
                  key={marker.id}
                  aria-hidden
                  className={`pointer-events-none absolute flex h-5 min-w-[1.25rem] -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-md px-1 font-mono text-[11px] font-semibold shadow-sm ${
                    hot ? "z-[8]" : "z-[5]"
                  }`}
                  style={{
                    left: `${x * 100}%`,
                    top: `${y * 100}%`,
                    backgroundColor: hot ? markAccent : "rgba(11, 17, 27, 0.88)",
                    color: hot ? "#0b111b" : "#e2e8f0",
                    boxShadow: hot ? `0 0 0 1px ${markAccent}, 0 0 10px ${markAccent}88` : "0 0 0 1px rgba(148,163,184,0.35)",
                  }}
                >
                  {marker.n}
                </div>
              );
            })
          : null}
        </div>
      </div>
      <figcaption className="px-2 py-1.5 text-[11px] text-slate-400 leading-snug">
        {props.label}
        {panMode ? <span className="text-slate-500"> · Pan mode (drag preview)</span> : null}
        {!panMode && chipGuide && canDrag ? (
          <span className="text-slate-500"> · Drag the selected label to place</span>
        ) : null}
        {!panMode && bannerGuide && canDrag ? (
          <span className="text-slate-500"> · Drag the fill to slide (size stays fixed)</span>
        ) : null}
        {boardTools.grid ? (
          <span className="text-slate-500"> · grid {boardTools.snapStep}px</span>
        ) : null}
        {boardTools.snap ? <span className="text-slate-500"> · snap on</span> : null}
      </figcaption>
    </figure>
  );
}

function posterPreviewMetaForProfile(profileKey: string | null | undefined): {
  kind: string;
  label: string;
  aspect: string;
} {
  const key = String(profileKey || "movie.placeholder.default");
  const parts = key.split(".");
  const media = parts[0] || "movie";
  const availability = parts.length >= 3 ? parts[1] : "placeholder";
  const coming = key.endsWith(".coming_soon");
  const availLabel = availability === "real" ? "Real" : "Placeholder";
  const timing = coming ? "Coming Soon" : "Released";
  if (media === "episode") {
    return {
      kind: "episode",
      label: `Episode · ${availLabel} · ${timing}`,
      aspect: "aspect-video",
    };
  }
  if (media === "tv") {
    return {
      kind: "series",
      label: `TV title · ${availLabel} · ${timing}`,
      aspect: "aspect-[2/3]",
    };
  }
  return {
    kind: "movie",
    label: `Movie · ${availLabel} · ${timing}`,
    aspect: "aspect-[2/3]",
  };
}

/** Move selected chip/badge to the end so the bake draws it last (on top). Banners stay put. */
function labelsWithSelectedOnTop(labels: unknown[], selectedId: string | null | undefined): unknown[] {
  if (!selectedId || !Array.isArray(labels) || labels.length < 2) return labels;
  const idx = labels.findIndex(
    (lab) => lab && typeof lab === "object" && String((lab as { id?: unknown }).id || "") === selectedId,
  );
  if (idx < 0 || idx === labels.length - 1) return labels;
  const picked = labels[idx];
  if (!picked || typeof picked !== "object") return labels;
  const token = String((picked as { token?: unknown }).token || "").trim();
  const style = String((picked as { style?: unknown }).style || "").trim().toLowerCase();
  // Fill rectangles always bake under chips; never promote a selected fill.
  if (token === "FillRectangle" || token === "Banner" || style === "banner") return labels;
  const next = labels.slice();
  next.splice(idx, 1);
  next.push(picked);
  return next;
}

function isDeskBannerLabel(lab: Record<string, unknown>): boolean {
  const token = String(lab.token || "").trim();
  const style = String(lab.style || "").trim().toLowerCase();
  return token === "FillRectangle" || token === "Banner" || style === "banner";
}

type DeskSprite = { url: string; w: number; h: number; styleKey: string };

/** Desk stage: unlabeled base bake + live bake-accurate label layers. */
function PosterOverlayDeskStage(props: {
  src: string;
  label: string;
  aspect: string;
  widthClass: string;
  bakeW: number;
  bakeH: number;
  labels: Record<string, unknown>[];
  sprites: Record<string, DeskSprite>;
  selectedId?: string | null;
  accentHex?: string;
  boardTools?: LayoutBoardTools;
  markers?: Array<{ id: string; n: number; x: number; y: number }> | null;
  hoveredMarkerId?: string | null;
  placementControlsHot?: boolean;
  onPlacementDrag?: (x: number, y: number, labelId?: string) => void;
  onSelectLabel?: (id: string | null) => void;
}) {
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [panOffset, setPanOffset] = useState({ x: 0, y: 0 });
  const [alignGuides, setAlignGuides] = useState<DeskAlignGuides>({ xs: [], ys: [] });
  const [spacingGuides, setSpacingGuides] = useState<DeskSpacingGuides>({ segments: [] });
  const stageRef = useRef<HTMLDivElement | null>(null);
  const dragActiveRef = useRef<{ id: string; kind: "chip" | "banner"; grabDx: number; grabDy: number } | null>(
    null,
  );
  const panActiveRef = useRef<{ startX: number; startY: number; originX: number; originY: number } | null>(null);
  const panOffsetRef = useRef(panOffset);
  panOffsetRef.current = panOffset;
  const boardTools = props.boardTools || DEFAULT_LAYOUT_BOARD_TOOLS;
  const boardToolsRef = useRef(boardTools);
  boardToolsRef.current = boardTools;
  const bakeSizeRef = useRef({ bakeW: props.bakeW, bakeH: props.bakeH });
  bakeSizeRef.current = { bakeW: props.bakeW, bakeH: props.bakeH };
  const spritesRef = useRef(props.sprites);
  spritesRef.current = props.sprites;
  const labelsRef = useRef(props.labels);
  labelsRef.current = props.labels;
  const accent = layoutGuideHex(boardTools, props.accentHex || "#FBBF24");
  const panMode = boardTools.pan;
  const bakeW = Math.max(1, props.bakeW);
  const bakeH = Math.max(1, props.bakeH);

  const fracFromClient = useCallback((clientX: number, clientY: number) => {
    const el = stageRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return {
      x: (clientX - rect.left) / rect.width,
      y: (clientY - rect.top) / rect.height,
    };
  }, []);

  const buildMovingBox = useCallback(
    (
      frac: { x: number; y: number },
      labelId: string,
      kind: "chip" | "banner",
      bakeW: number,
      bakeH: number,
    ): DeskAlignBox | null => {
      if (kind === "chip") {
        const sprite = spritesRef.current[labelId];
        if (!sprite || !(sprite.w > 0) || !(sprite.h > 0)) return null;
        return deskAlignBoxFromChip(labelId, frac.x, frac.y, sprite.w, sprite.h, bakeW, bakeH);
      }
      const lab = labelsRef.current.find((l) => String(l.id || "") === labelId);
      if (!lab) return null;
      const geom = deskAlignBoxFromFill(labelId, lab, bakeW, bakeH);
      const width = geom.x1 - geom.x0;
      const height = geom.y1 - geom.y0;
      const x0 = Math.round(frac.x * bakeW) - Math.floor(width / 2);
      const y0 = Math.round(frac.y * bakeH) - Math.floor(height / 2);
      return {
        id: labelId,
        x0,
        y0,
        x1: x0 + width,
        y1: y0 + height,
        cx: x0 + Math.floor(width / 2),
        cy: y0 + Math.floor(height / 2),
      };
    },
    [],
  );

  const finalizePlacement = useCallback(
    (frac: { x: number; y: number }, labelId: string, kind: "chip" | "banner") => {
      const size = bakeSizeRef.current;
      const t = boardToolsRef.current;
      let next = frac;
      if (t.snap && t.snapStep > 1) {
        next = {
          x: snapFracToBakeGrid(next.x, size.bakeW, t.snapStep),
          y: snapFracToBakeGrid(next.y, size.bakeH, t.snapStep),
        };
      }

      const targets = deskAlignBoxesForLabels(
        labelsRef.current,
        spritesRef.current,
        size.bakeW,
        size.bakeH,
        labelId,
      );
      let guides: DeskAlignGuides = { xs: [], ys: [] };
      let spacing: DeskSpacingGuides = { segments: [] };

      if (targets.length > 0) {
        const moving = buildMovingBox(next, labelId, kind, size.bakeW, size.bakeH);
        if (moving) {
          const aligned = snapDeskBoxToAlignments(moving, targets, 3);
          if (aligned.dx !== 0 || aligned.dy !== 0) {
            next = {
              x: (moving.cx + aligned.dx) / size.bakeW,
              y: (moving.cy + aligned.dy) / size.bakeH,
            };
          }
          const afterAlign = buildMovingBox(next, labelId, kind, size.bakeW, size.bakeH);
          if (afterAlign) {
            const spaced = snapDeskBoxToEqualSpacing(afterAlign, targets, 3);
            if (spaced.dx !== 0 || spaced.dy !== 0) {
              next = {
                x: (afterAlign.cx + spaced.dx) / size.bakeW,
                y: (afterAlign.cy + spaced.dy) / size.bakeH,
              };
            }
          }
        }
      }

      next = snapFracToBakeCenter(next, size.bakeW, size.bakeH, 3);
      next = {
        x: clampCenterPlacementFrac(next.x, 0.5),
        y: clampCenterPlacementFrac(next.y, 0.5),
      };

      // Guides from the final placed box so center/clamp do not leave stale lines.
      if (targets.length > 0) {
        const finalBox = buildMovingBox(next, labelId, kind, size.bakeW, size.bakeH);
        if (finalBox) {
          guides = snapDeskBoxToAlignments(finalBox, targets, 0.5).guides;
          spacing = collectDeskEqualSpacingGuides(finalBox, targets, 0.5);
        }
      }
      setAlignGuides(guides);
      setSpacingGuides(spacing);
      return next;
    },
    [buildMovingBox],
  );

  useEffect(() => {
    if (!draggingId && !panActiveRef.current) return;
    const onMove = (event: PointerEvent) => {
      if (panActiveRef.current) {
        const pan = panActiveRef.current;
        setPanOffset({
          x: pan.originX + (event.clientX - pan.startX),
          y: pan.originY + (event.clientY - pan.startY),
        });
        return;
      }
      const drag = dragActiveRef.current;
      if (!drag || !props.onPlacementDrag) return;
      const next = fracFromClient(event.clientX, event.clientY);
      if (!next) return;
      const raw = { x: next.x - drag.grabDx, y: next.y - drag.grabDy };
      const placed = finalizePlacement(raw, drag.id, drag.kind);
      props.onPlacementDrag(placed.x, placed.y, drag.id);
    };
    const onUp = () => {
      panActiveRef.current = null;
      dragActiveRef.current = null;
      setDraggingId(null);
      setAlignGuides({ xs: [], ys: [] });
      setSpacingGuides({ segments: [] });
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [draggingId, finalizePlacement, fracFromClient, props.onPlacementDrag]);

  const beginPan = (event: ReactPointerEvent<HTMLElement>) => {
    if (!panMode) return;
    event.preventDefault();
    panActiveRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      originX: panOffsetRef.current.x,
      originY: panOffsetRef.current.y,
    };
    setDraggingId("__pan__");
  };

  const beginLayerDrag = (
    event: ReactPointerEvent<HTMLElement>,
    lab: Record<string, unknown>,
    kind: "chip" | "banner",
    center: { x: number; y: number },
  ) => {
    if (panMode || !props.onPlacementDrag) return;
    event.preventDefault();
    event.stopPropagation();
    const id = String(lab.id || "");
    if (!id) return;
    props.onSelectLabel?.(id);
    const next = fracFromClient(event.clientX, event.clientY);
    const grabDx = next ? next.x - center.x : 0;
    const grabDy = next ? next.y - center.y : 0;
    dragActiveRef.current = { id, kind, grabDx, grabDy };
    setDraggingId(id);
    const placed = finalizePlacement(center, id, kind);
    props.onPlacementDrag(placed.x, placed.y, id);
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
  };

  const selected = props.labels.find((l) => String(l.id || "") === props.selectedId) || null;
  const selectedChipCenter = (() => {
    if (!selected || isDeskBannerLabel(selected)) return null;
    const id = String(selected.id || "");
    const sprite = props.sprites[id];
    const ax = Number(selected.x);
    const ay = Number(selected.y);
    const fx = Number.isFinite(ax) ? clampCenterPlacementFrac(ax, 0.5) : 0.5;
    const fy = Number.isFinite(ay) ? clampCenterPlacementFrac(ay, 0.5) : 0.5;
    if (sprite && sprite.w > 0 && sprite.h > 0) {
      const box = deskChipBoxFromCenter(fx, fy, sprite.w, sprite.h, bakeW, bakeH);
      return {
        x: (box.x0 + Math.floor(sprite.w / 2)) / bakeW,
        y: (box.y0 + Math.floor(sprite.h / 2)) / bakeH,
      };
    }
    return { x: fx, y: fy };
  })();
  const glowX = Boolean(selectedChipCenter && Math.round(selectedChipCenter.x * bakeW) === bakeW / 2);
  const glowY = Boolean(selectedChipCenter && Math.round(selectedChipCenter.y * bakeH) === bakeH / 2);

  const fills = props.labels.filter((l) => isDeskBannerLabel(l));
  const chips = props.labels.filter((l) => !isDeskBannerLabel(l));

  return (
    <figure
      className={`shrink-0 rounded-lg overflow-hidden border border-[#424753]/40 bg-[#0f1419]/80 ${props.widthClass}`}
    >
      <div className={`relative w-full overflow-hidden bg-[#0b111b] ${props.aspect}`}>
        <div
          ref={stageRef}
          onPointerDown={(e) => {
            if (panMode) {
              beginPan(e);
              return;
            }
            if (e.target === e.currentTarget) props.onSelectLabel?.(null);
          }}
          className={`absolute inset-0 touch-none ${
            panMode ? (draggingId === "__pan__" ? "cursor-grabbing" : "cursor-grab") : ""
          }`}
          style={{ transform: `translate(${panOffset.x}px, ${panOffset.y}px)` }}
        >
          <img
            src={props.src}
            alt={`${props.label} desk backdrop`}
            draggable={false}
            className="pointer-events-none absolute inset-0 h-full w-full object-cover"
          />
          {boardTools.grid ? (
            <div
              aria-hidden
              className="pointer-events-none absolute inset-0 z-[3] opacity-50"
              style={{
                backgroundImage: `linear-gradient(to right, ${accent}55 1px, transparent 1px), linear-gradient(to bottom, ${accent}55 1px, transparent 1px)`,
                backgroundSize: `${(boardTools.snapStep / bakeW) * 100}% ${(boardTools.snapStep / bakeH) * 100}%`,
              }}
            />
          ) : null}
          <div
            aria-hidden
            className="pointer-events-none absolute inset-y-0 z-[4] w-px -translate-x-1/2"
            style={{ left: "50%", ...midlineGlowStyle("v", glowX, accent) }}
          />
          <div
            aria-hidden
            className="pointer-events-none absolute inset-x-0 z-[4] h-px -translate-y-1/2"
            style={{ top: "50%", ...midlineGlowStyle("h", glowY, accent) }}
          />
          {selectedChipCenter ? (
            <>
              <div
                aria-hidden
                className="pointer-events-none absolute inset-y-0 z-[5] w-px -translate-x-1/2"
                style={{ left: `${selectedChipCenter.x * 100}%`, backgroundColor: `${accent}66` }}
              />
              <div
                aria-hidden
                className="pointer-events-none absolute inset-x-0 z-[5] h-px -translate-y-1/2"
                style={{ top: `${selectedChipCenter.y * 100}%`, backgroundColor: `${accent}66` }}
              />
            </>
          ) : null}
          {alignGuides.xs.map((px) => (
            <div
              key={`align-x-${px}`}
              aria-hidden
              className="pointer-events-none absolute inset-y-0 z-[8] w-px -translate-x-1/2"
              style={{
                left: `${(px / bakeW) * 100}%`,
                backgroundColor: accent,
                boxShadow: `0 0 0 1px ${accent}44, 0 0 10px ${accent}99`,
              }}
            />
          ))}
          {alignGuides.ys.map((px) => (
            <div
              key={`align-y-${px}`}
              aria-hidden
              className="pointer-events-none absolute inset-x-0 z-[8] h-px -translate-y-1/2"
              style={{
                top: `${(px / bakeH) * 100}%`,
                height: 2,
                backgroundColor: accent,
                boxShadow: `0 0 0 1px ${accent}44, 0 0 12px ${accent}aa`,
              }}
            />
          ))}
          {spacingGuides.segments.map((seg, i) => {
            const span = Math.max(0, seg.end - seg.start);
            if (span <= 0) return null;
            const cap = 6;
            if (seg.axis === "x") {
              return (
                <div
                  key={`space-x-${i}-${seg.start}-${seg.end}`}
                  aria-hidden
                  className="pointer-events-none absolute z-[9]"
                  style={{
                    left: `${(seg.start / bakeW) * 100}%`,
                    width: `${(span / bakeW) * 100}%`,
                    top: `${(seg.cross / bakeH) * 100}%`,
                    height: 0,
                  }}
                >
                  <div
                    className="absolute left-0 right-0 top-0 -translate-y-1/2"
                    style={{
                      height: 2,
                      backgroundColor: accent,
                      boxShadow: `0 0 8px ${accent}aa`,
                    }}
                  />
                  <div
                    className="absolute left-0 top-1/2 -translate-y-1/2"
                    style={{ width: 2, height: cap, backgroundColor: accent }}
                  />
                  <div
                    className="absolute right-0 top-1/2 -translate-y-1/2"
                    style={{ width: 2, height: cap, backgroundColor: accent }}
                  />
                </div>
              );
            }
            return (
              <div
                key={`space-y-${i}-${seg.start}-${seg.end}`}
                aria-hidden
                className="pointer-events-none absolute z-[9]"
                style={{
                  top: `${(seg.start / bakeH) * 100}%`,
                  height: `${(span / bakeH) * 100}%`,
                  left: `${(seg.cross / bakeW) * 100}%`,
                  width: 0,
                }}
              >
                <div
                  className="absolute top-0 bottom-0 left-0 -translate-x-1/2"
                  style={{
                    width: 2,
                    backgroundColor: accent,
                    boxShadow: `0 0 8px ${accent}aa`,
                  }}
                />
                <div
                  className="absolute top-0 left-1/2 -translate-x-1/2"
                  style={{ height: 2, width: cap, backgroundColor: accent }}
                />
                <div
                  className="absolute bottom-0 left-1/2 -translate-x-1/2"
                  style={{ height: 2, width: cap, backgroundColor: accent }}
                />
              </div>
            );
          })}
          {fills.map((lab) => {
            const id = String(lab.id || "");
            const x0 = clampSpanPlacementFrac(Number(lab.x_start) || 0, 0);
            const x1 = clampSpanPlacementFrac(Number(lab.x_end) || 1, 1);
            const y0 = clampSpanPlacementFrac(Number(lab.y_start) || 0, 0);
            const y1 = clampSpanPlacementFrac(Number(lab.y_end) || 0.12, 0.12);
            const left = Math.min(x0, x1) * 100;
            const top = Math.min(y0, y1) * 100;
            const center = { x: (x0 + x1) / 2, y: (y0 + y1) / 2 };
            const selected = id === props.selectedId;
            const fill = hexToRgba(String(lab.fill_color || "#000000"), Number(lab.fill_opacity ?? 0.65));
            const borderSpec = {
              color: String(lab.border_color || "#ffffff"),
              opacity: Number(lab.border_opacity ?? 0),
              thicknessPx: Math.max(0, Math.round(Number(lab.border_thickness ?? 3))),
            };
            return (
              <button
                key={id || `fill-${left}-${top}`}
                type="button"
                aria-label={selected ? "Selected fill rectangle" : "Select fill rectangle"}
                aria-pressed={selected}
                onPointerDown={(e) => beginLayerDrag(e, lab, "banner", center)}
                className={`absolute z-[6] p-0 ${
                  panMode
                    ? "pointer-events-none"
                    : draggingId === id
                      ? "cursor-grabbing touch-none"
                      : "cursor-grab touch-none"
                }`}
                style={deskFillBandStyle(
                  x0,
                  x1,
                  y0,
                  y1,
                  fill,
                  lab.rotation,
                  {
                    boxShadow: selected
                      ? `0 0 0 1px ${accent}, 0 0 12px ${accent}66`
                      : `0 0 0 1px ${accent}33`,
                  },
                  borderSpec,
                  {
                    top: Number((lab as { fade_top?: number }).fade_top ?? 0),
                    right: Number((lab as { fade_right?: number }).fade_right ?? 0),
                    bottom: Number((lab as { fade_bottom?: number }).fade_bottom ?? 0),
                    left: Number((lab as { fade_left?: number }).fade_left ?? 0),
                  },
                )}
              />
            );
          })}
          {chips.map((lab) => {
            const id = String(lab.id || "");
            const sprite = props.sprites[id];
            if (!sprite) return null;
            const ax = Number(lab.x);
            const ay = Number(lab.y);
            const fx = Number.isFinite(ax) ? clampCenterPlacementFrac(ax, 0.5) : 0.5;
            const fy = Number.isFinite(ay) ? clampCenterPlacementFrac(ay, 0.5) : 0.5;
            const box = deskChipBoxFromCenter(fx, fy, sprite.w, sprite.h, bakeW, bakeH);
            const center = {
              x: (box.x0 + Math.floor(sprite.w / 2)) / bakeW,
              y: (box.y0 + Math.floor(sprite.h / 2)) / bakeH,
            };
            const selected = id === props.selectedId;
            return (
              <button
                key={id || sprite.url}
                type="button"
                aria-label={selected ? "Selected label" : "Select label"}
                aria-pressed={selected}
                onPointerDown={(e) => beginLayerDrag(e, lab, "chip", center)}
                className={`absolute z-[7] overflow-hidden p-0 ${
                  panMode
                    ? "pointer-events-none"
                    : draggingId === id
                      ? "cursor-grabbing touch-none"
                      : "cursor-grab touch-none"
                }`}
                style={{
                  left: `${(box.x0 / bakeW) * 100}%`,
                  top: `${(box.y0 / bakeH) * 100}%`,
                  width: `${(sprite.w / bakeW) * 100}%`,
                  height: `${(sprite.h / bakeH) * 100}%`,
                  boxShadow: selected
                    ? `0 0 0 1px ${accent}, 0 0 14px ${accent}88`
                    : "0 0 0 1px rgba(148,163,184,0.25)",
                  background: "transparent",
                }}
              >
                <img
                  src={sprite.url}
                  alt=""
                  draggable={false}
                  className="pointer-events-none h-full w-full select-none object-fill"
                />
              </button>
            );
          })}
          {props.markers && props.markers.length > 0
            ? [...props.markers]
                .sort((a, b) => {
                  if (a.id === props.hoveredMarkerId) return 1;
                  if (b.id === props.hoveredMarkerId) return -1;
                  return 0;
                })
                .map((marker) => {
                  const hot = marker.id === props.hoveredMarkerId;
                  const pad = 0.045;
                  const x = Math.max(pad, Math.min(1 - pad, marker.x));
                  const y = Math.max(pad, Math.min(1 - pad, marker.y));
                  return (
                    <div
                      key={marker.id}
                      aria-hidden
                      className={`pointer-events-none absolute flex h-5 min-w-[1.25rem] -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-md px-1 font-mono text-[11px] font-semibold shadow-sm ${
                        hot ? "z-[8]" : "z-[5]"
                      }`}
                      style={{
                        left: `${x * 100}%`,
                        top: `${y * 100}%`,
                        backgroundColor: hot ? accent : "rgba(11, 17, 27, 0.88)",
                        color: hot ? "#0b111b" : "#e2e8f0",
                        boxShadow: hot
                          ? `0 0 0 1px ${accent}, 0 0 10px ${accent}88`
                          : "0 0 0 1px rgba(148,163,184,0.35)",
                      }}
                    >
                      {marker.n}
                    </div>
                  );
                })
            : null}
        </div>
      </div>
      <figcaption className="px-2 py-1.5 text-[11px] text-slate-400 leading-snug">
        {props.label}
        {panMode ? <span className="text-slate-500"> · Pan mode (drag preview)</span> : null}
        {!panMode ? <span className="text-slate-500"> · Click a label to select · Drag to place</span> : null}
        {boardTools.grid ? <span className="text-slate-500"> · grid {boardTools.snapStep}px</span> : null}
        {boardTools.snap ? <span className="text-slate-500"> · snap on</span> : null}
      </figcaption>
    </figure>
  );
}

/** Sticky desk: base bake (no labels) + live Pillow sprites for every chip/badge. */
function PosterOverlayFocusPreview(props: {
  values: FieldValueMap;
  accentHex?: string;
  layoutPreview: {
    profileKey: string;
    labelsJson?: string;
    grayscale?: boolean;
    baseUrl?: string | null;
    sampleTokens?: Record<string, string> | null;
    sampleTokensJson?: string;
    guide?: LayoutPreviewGuide | null;
    markers?: Array<{ id: string; n: number; x: number; y: number }> | null;
    listHovering?: boolean;
    hoveredId?: string | null;
    selectedId?: string | null;
    placementControlsHot?: boolean;
  };
  onPlacementDrag?: (x: number, y: number, labelId?: string) => void;
  onSelectLabel?: (id: string | null) => void;
  boardTools?: LayoutBoardTools;
}) {
  const grayscale = Boolean(props.layoutPreview.grayscale);
  const baseUrl = props.layoutPreview.baseUrl || null;
  const sampleTokens = props.layoutPreview.sampleTokens || null;
  const sampleTokensJson = props.layoutPreview.sampleTokensJson || "{}";
  const selectedId = props.layoutPreview.selectedId || null;
  const meta = posterPreviewMetaForProfile(props.layoutPreview.profileKey);
  const [src, setSrc] = useState<string | null>(null);
  const [sprites, setSprites] = useState<Record<string, DeskSprite>>({});
  const blobRef = useRef<string | null>(null);
  const spriteUrlSetRef = useRef<Set<string>>(new Set());
  const spritesRef = useRef(sprites);
  spritesRef.current = sprites;
  const labelsJson = props.layoutPreview.labelsJson || "[]";
  const labels = (() => {
    try {
      const parsed = JSON.parse(labelsJson) as unknown[];
      return Array.isArray(parsed)
        ? parsed.filter((l): l is Record<string, unknown> => Boolean(l && typeof l === "object"))
        : [];
    } catch {
      return [] as Record<string, unknown>[];
    }
  })();
  // Fold sampleTokensJson into styleKey so randomize/TMDB preview art invalidates
  // cached chips (Title, ratings, runtime, …). Style-only keys reused Breaking Bad text.
  const chipSpriteNeeds = labels
    .filter((l) => !isDeskBannerLabel(l) && String(l.id || ""))
    .map((l) => ({
      id: String(l.id),
      styleKey: `${layoutLabelSpriteStyleKey(l)}::${sampleTokensJson}`,
      label: l,
    }));
  const chipNeedsKey = chipSpriteNeeds.map((c) => `${c.id}:${c.styleKey}`).join("|");

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const csrf = getCsrfToken();
          const response = await fetch("/api/settings/poster-overlay-preview", {
            method: "POST",
            credentials: "same-origin",
            headers: {
              Accept: "image/jpeg",
              "Content-Type": "application/json",
              ...(csrf ? { "X-CSRF-Token": csrf } : {}),
            },
            body: JSON.stringify({
              kind: meta.kind,
              grayscale,
              profile_key: props.layoutPreview.profileKey,
              labels: [],
              dim_base: false,
              base_url: baseUrl || undefined,
              sample_tokens: sampleTokens || undefined,
            }),
          });
          if (!response.ok) throw new Error(`Preview failed (${response.status})`);
          const blob = await response.blob();
          if (cancelled) return;
          const url = URL.createObjectURL(blob);
          if (blobRef.current) URL.revokeObjectURL(blobRef.current);
          blobRef.current = url;
          setSrc(url);
        } catch {
          if (!cancelled) setSrc(null);
        }
      })();
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [baseUrl, grayscale, meta.kind, props.layoutPreview.profileKey, sampleTokens, sampleTokensJson]);

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        const prevSprites = spritesRef.current;
        const nextMap: Record<string, DeskSprite> = {};
        const keepUrls = new Set<string>();
        await Promise.all(
          chipSpriteNeeds.map(async (need) => {
            const existing = prevSprites[need.id];
            if (existing && existing.styleKey === need.styleKey) {
              nextMap[need.id] = existing;
              keepUrls.add(existing.url);
              return;
            }
            try {
              const csrf = getCsrfToken();
              const response = await fetch("/api/settings/poster-overlay-label-sprite", {
                method: "POST",
                credentials: "same-origin",
                headers: {
                  Accept: "image/png",
                  "Content-Type": "application/json",
                  ...(csrf ? { "X-CSRF-Token": csrf } : {}),
                },
                body: JSON.stringify({
                  kind: meta.kind,
                  profile_key: props.layoutPreview.profileKey,
                  label: need.label,
                  sample_tokens: sampleTokens || undefined,
                }),
              });
              if (!response.ok) throw new Error(`Sprite failed (${response.status})`);
              const w = Number(response.headers.get("X-Sprite-Width") || 0);
              const h = Number(response.headers.get("X-Sprite-Height") || 0);
              const blob = await response.blob();
              if (cancelled || !(w > 0 && h > 0)) return;
              const url = URL.createObjectURL(blob);
              keepUrls.add(url);
              nextMap[need.id] = { url, w, h, styleKey: need.styleKey };
            } catch {
              /* skip failed sprite */
            }
          }),
        );
        if (cancelled) {
          keepUrls.forEach((url) => {
            if (![...Object.values(prevSprites)].some((s) => s.url === url)) URL.revokeObjectURL(url);
          });
          return;
        }
        for (const prev of Object.values(prevSprites)) {
          if (!keepUrls.has(prev.url)) URL.revokeObjectURL(prev.url);
        }
        spriteUrlSetRef.current = keepUrls;
        setSprites(nextMap);
      })();
    }, 80);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // chipNeedsKey encodes ids+style; avoid refetch on x/y-only label changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chipNeedsKey, meta.kind, props.layoutPreview.profileKey, sampleTokensJson]);

  useEffect(() => {
    return () => {
      if (blobRef.current) URL.revokeObjectURL(blobRef.current);
      spriteUrlSetRef.current.forEach((url) => URL.revokeObjectURL(url));
      spriteUrlSetRef.current.clear();
    };
  }, []);

  const widthClass = "w-full";
  const bakeSize = meta.kind === "episode" ? { bakeW: 1920, bakeH: 1080 } : { bakeW: 1000, bakeH: 1500 };
  const showMarkers = Boolean(props.layoutPreview.listHovering);
  const markers = showMarkers ? props.layoutPreview.markers || null : null;
  if (!src) {
    return (
      <div
        className={`relative flex ${widthClass} ${meta.aspect} items-center justify-center overflow-hidden rounded-lg border border-[#424753]/40 bg-[#0b111b]`}
      >
        <span className="text-[12px] text-slate-500">Loading desk…</span>
      </div>
    );
  }
  return (
    <PosterOverlayDeskStage
      src={src}
      label={meta.label}
      aspect={meta.aspect}
      widthClass={widthClass}
      bakeW={bakeSize.bakeW}
      bakeH={bakeSize.bakeH}
      labels={labels}
      sprites={sprites}
      selectedId={selectedId}
      accentHex={props.accentHex}
      boardTools={props.boardTools}
      markers={markers}
      hoveredMarkerId={props.layoutPreview.hoveredId || null}
      placementControlsHot={Boolean(props.layoutPreview.placementControlsHot)}
      onPlacementDrag={props.onPlacementDrag}
      onSelectLabel={props.onSelectLabel}
    />
  );
}

function PosterOverlayLivePreview(props: {
  values: FieldValueMap;
  compact?: boolean;
  accentHex?: string;
  /** ``gallery``: posters side-by-side then episode; ``rail`` stacks; ``row`` wraps; ``focus``: active profile only. */
  layout?: "row" | "rail" | "gallery" | "focus";
  /** When set, all tiles use this layout draft (designer sticky preview). */
  layoutPreview?: {
    profileKey: string;
    labelsJson?: string;
    grayscale?: boolean;
    baseUrl?: string | null;
    sampleTokens?: Record<string, string> | null;
    sampleTokensJson?: string;
    guide?: LayoutPreviewGuide | null;
    markers?: Array<{ id: string; n: number; x: number; y: number }> | null;
    listHovering?: boolean;
    hoveredId?: string | null;
    selectedId?: string | null;
    placementControlsHot?: boolean;
  } | null;
  onPlacementDrag?: (x: number, y: number, labelId?: string) => void;
  onSelectLabel?: (id: string | null) => void;
  boardTools?: LayoutBoardTools;
}) {
  const draftGrayscale = props.layoutPreview?.grayscale;
  const layerQs = new URLSearchParams({
    // Prefer draft grayscale when present; otherwise the preview endpoint uses the saved profile.
    ...(typeof draftGrayscale === "boolean"
      ? { grayscale: draftGrayscale ? "true" : "false" }
      : {}),
  });
  const focus = props.layout === "focus";
  const gallery = props.layout === "gallery";
  const rail = props.layout === "rail";

  if (focus && props.layoutPreview?.profileKey) {
    return (
      <PosterOverlayFocusPreview
        values={props.values}
        accentHex={props.accentHex}
        layoutPreview={props.layoutPreview}
        onPlacementDrag={props.onPlacementDrag}
        onSelectLabel={props.onSelectLabel}
        boardTools={props.boardTools}
      />
    );
  }

  const posterW = gallery
    ? "w-[10.5rem]"
    : rail
      ? "w-full"
      : props.compact
        ? "w-[11rem]"
        : "w-[14rem]";
  const episodeW = gallery
    ? "w-full max-w-[22rem]"
    : rail
      ? "w-full"
      : props.compact
        ? "w-[16rem]"
        : "w-[20rem]";
  const items: Array<{ kind: string; profileKey: string; label: string; aspect: string; widthClass: string }> = [
    {
      kind: "movie",
      profileKey: "movie.placeholder.default",
      label: "Movie",
      aspect: "aspect-[2/3]",
      widthClass: posterW,
    },
    {
      kind: "series",
      profileKey: "tv.placeholder.default",
      label: "TV title",
      aspect: "aspect-[2/3]",
      widthClass: posterW,
    },
    {
      kind: "episode",
      profileKey: "episode.placeholder.default",
      label: "Episode",
      aspect: "aspect-video",
      widthClass: episodeW,
    },
  ];
  const tile = (item: (typeof items)[number]) => {
    const qs = new URLSearchParams(layerQs);
    qs.set("kind", item.kind);
    const draft = props.layoutPreview;
    if (draft?.profileKey) {
      qs.set("profile_key", draft.profileKey);
      if (draft.labelsJson) qs.set("layout", draft.labelsJson);
      const draftKind = draft.profileKey.startsWith("episode.")
        ? "episode"
        : draft.profileKey.startsWith("tv.")
          ? "series"
          : "movie";
      if (draftKind !== item.kind && gallery) {
        qs.set("profile_key", item.profileKey);
        qs.delete("layout");
      } else if (draftKind === item.kind) {
        qs.set("kind", draftKind);
      }
    } else {
      qs.set("profile_key", item.profileKey);
    }
    const src = `/api/settings/poster-overlay-preview?${qs.toString()}`;
    return (
      <PosterOverlayPreviewTile
        key={item.kind}
        src={src}
        label={item.label}
        aspect={item.aspect}
        widthClass={item.widthClass}
      />
    );
  };
  if (focus) {
    // No draft yet: fall back to movie default.
    const item = items[0];
    return <div className="flex w-full flex-col gap-3">{tile(item)}</div>;
  }
  if (gallery) {
    const posters = items.filter((i) => i.kind !== "episode");
    const episode = items.find((i) => i.kind === "episode");
    return (
      <div className="flex w-full flex-col gap-3">
        <div className="flex flex-wrap items-end gap-3">{posters.map((item) => tile(item))}</div>
        {episode ? tile(episode) : null}
      </div>
    );
  }
  return (
    <div className={rail ? "flex flex-col gap-3" : "flex flex-wrap items-end gap-4"}>
      {items.map((item) => tile(item))}
    </div>
  );
}

const LIBRARY_SYNC_SCHEDULE_KEYS = [
  "UI_CLOCK_FORMAT",
  "FULL_SYNC_SCHEDULE",
  "LITE_SYNC_SCHEDULE",
  "CALENDAR_SYNC_SCHEDULE",
  "COLLECTIONS_SYNC_SCHEDULE",
  "OVERLAYS_SYNC_SCHEDULE",
  "OVERLAY_METADATA_RECHECK_DAYS",
] as const;

const LIBRARY_SYNC_PLACEHOLDER_RULE_KEYS = [
  "INCLUDE_SPECIALS",
  "SKIP_PLACEHOLDERS_WHEN_MONITORED",
  "SKIP_PLACEHOLDERS_WHEN_SERIES_MONITORED",
] as const;

const LIBRARY_SYNC_TAG_POLICY_KEYS = [
  "PLACEHOLDER_POLICY_NEVER_TAGS",
  "PLACEHOLDER_POLICY_PINNED_TAGS",
] as const;

const LIBRARY_SYNC_PLACEHOLDER_RULES_INTRO =
  "Rules for which titles get placeholders on sync, aside from Arr tags. Matching Never or Pinned tags still override these.";

const LIBRARY_SYNC_TAG_POLICIES_INTRO =
  "Use Radarr movie tags or Sonarr series tags to control placeholders on sync: never create them for a title, or always keep them. Matching tags override every other create or delete rule for that title. Defaults are included below; you can add any tags you already use in Arr.";

function partitionLibrarySyncFields(fields: SettingsField[]) {
  const byKey = new Map(fields.map((f) => [f.key, f]));
  const pick = (keys: readonly string[]) =>
    keys.map((key) => byKey.get(key)).filter(Boolean) as SettingsField[];
  const known = new Set<string>([
    ...LIBRARY_SYNC_SCHEDULE_KEYS,
    ...LIBRARY_SYNC_PLACEHOLDER_RULE_KEYS,
    ...LIBRARY_SYNC_TAG_POLICY_KEYS,
  ]);
  return {
    schedule: [
      ...pick(LIBRARY_SYNC_SCHEDULE_KEYS),
      ...fields.filter((f) => !known.has(f.key)),
    ],
    placeholderRules: pick(LIBRARY_SYNC_PLACEHOLDER_RULE_KEYS),
    tagPolicies: pick(LIBRARY_SYNC_TAG_POLICY_KEYS),
  };
}

/** Shared intro for placeholder create rules (Settings + onboarding). */
function PlaceholderRulesIntro(props: { spacing: "settings" | "wizard" }) {
  const wrap =
    props.spacing === "settings"
      ? "space-y-2 px-6 py-5"
      : "space-y-2 border-t border-[#424753]/25 pt-4 first:border-t-0 first:pt-0";
  return (
    <div className={wrap}>
      <h3 className="text-[14px] font-semibold text-white font-headline uppercase tracking-wider">
        Placeholder rules
      </h3>
      <p className="ui-field-description leading-relaxed">{LIBRARY_SYNC_PLACEHOLDER_RULES_INTRO}</p>
    </div>
  );
}

/** Shared intro for Arr tag policy settings (Settings + onboarding). */
function TagPoliciesIntro(props: { spacing: "settings" | "wizard" }) {
  const wrap =
    props.spacing === "settings"
      ? "space-y-2 px-6 py-5"
      : "space-y-2 border-t border-[#424753]/25 pt-4 first:border-t-0 first:pt-0";
  return (
    <div className={wrap}>
      <h3 className="text-[14px] font-semibold text-white font-headline uppercase tracking-wider">Tag policies</h3>
      <p className="ui-field-description leading-relaxed">{LIBRARY_SYNC_TAG_POLICIES_INTRO}</p>
    </div>
  );
}

/** Calendar toggle: copy lives here; `ENABLE_COMING_SOON_COUNTDOWN.description` in app_config is intentionally empty. */
function ComingSoonCountdownDescription(props: { spacing: "settings" | "wizard" }) {
  const top = props.spacing === "settings" ? "mt-1" : "mb-2";
  return (
    <ul className={`list-disc space-y-2 pl-5 text-[14px] text-slate-400 leading-relaxed ${top}`}>
      <li>
        <span className="font-medium text-slate-200">Enabled</span>
        {": "}Placeholders show a countdown until release (for example, &quot;Airing in 12 days&quot;).
      </li>
      <li>
        <span className="font-medium text-slate-200">Disabled</span>
        {": "}Future placeholders always show &quot;Coming soon&quot;.
      </li>
      <li>
        Does not create or remove placeholders. Run Calendar sync (or wait for the next one) to refresh
        countdown text on titles that already have placeholders.
      </li>
    </ul>
  );
}

function SecurityAccountControls(props: {
  authStatus: AuthStatus | null;
  accentHex: string;
  onLogout: () => Promise<void>;
  webhookApiKey: string;
  onWebhookApiKeyChange: (key: string) => void;
  values: FieldValueMap;
}) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mode = props.authStatus?.mode || "builtin";
  const username = props.authStatus?.username;

  const [webhookKey, setWebhookKey] = useState(props.webhookApiKey);
  useEffect(() => setWebhookKey(props.webhookApiKey), [props.webhookApiKey]);
  const [webhookKeyRevealed, setWebhookKeyRevealed] = useState(false);
  const [webhookUrlsRevealed, setWebhookUrlsRevealed] = useState(false);
  const [webhookUrlsModalOpen, setWebhookUrlsModalOpen] = useState(false);
  const [webhookRegenConfirming, setWebhookRegenConfirming] = useState(false);
  const [webhookRegenBusy, setWebhookRegenBusy] = useState(false);
  const [webhookRegenMessage, setWebhookRegenMessage] = useState<string | null>(null);
  const [webhookRegenError, setWebhookRegenError] = useState<string | null>(null);

  async function onRegenerateWebhookKey() {
    setWebhookRegenBusy(true);
    setWebhookRegenError(null);
    setWebhookRegenMessage(null);
    try {
      const result = await regenerateWebhookApiKey();
      setWebhookKey(result.webhook_api_key);
      props.onWebhookApiKeyChange(result.webhook_api_key);
      setWebhookKeyRevealed(true);
      setWebhookUrlsRevealed(true);
      setWebhookUrlsModalOpen(true);
      setWebhookRegenConfirming(false);
      setWebhookRegenMessage(
        "Webhook key regenerated. Update the URL in every Radarr/Sonarr/Tautulli/Jellyfin/Emby webhook.",
      );
    } catch (err) {
      setWebhookRegenError(err instanceof Error ? err.message : String(err));
    } finally {
      setWebhookRegenBusy(false);
    }
  }

  async function onChangePassword(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setMessage(null);
    if (newPassword !== confirmPassword) {
      setError("New passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      await changePassword(currentPassword, newPassword);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setMessage("Password updated.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const webhookDestinations = collectWebhookDestinations(props.values);

  return (
    <div className="px-6 py-5 space-y-6">
      <SettingsDensityFrame legend="Account">
      <div>
        <p className="text-[13px] font-semibold text-slate-400 mb-1">Signed in</p>
        <p className="text-[16px] text-white font-headline">
          {mode === "disabled"
            ? "Authentication disabled"
            : mode === "forward_auth"
              ? username
                ? `Proxy user: ${username}`
                : "Forward-auth mode"
              : username
                ? `Admin: ${username}`
                : "Admin account"}
        </p>
      </div>
      </SettingsDensityFrame>
      {mode !== "disabled" ? (
        <SettingsDensityFrame
          legend="Webhook API key"
          intro={
            <p>
              Required as <span className="font-mono text-slate-200">?apikey=</span> on every
              Radarr/Sonarr/Tautulli/Jellyfin/Emby webhook URL; those services are not browser sessions and cannot log
              in. Setup screens include it automatically and hide it until you reveal.
            </p>
          }
        >
          <div className="space-y-3 max-w-xl">
          <div className="flex flex-wrap items-center gap-2">
            <code className="min-w-0 flex-1 break-all rounded-lg border border-[#424753]/40 bg-[#0b111b] px-3 py-2 font-mono text-[13px] text-slate-300">
              {webhookKeyRevealed ? webhookKey || "(none yet)" : "•".repeat(Math.min(40, webhookKey.length || 40))}
            </code>
            <button
              type="button"
              className="px-3 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80"
              onClick={() => setWebhookKeyRevealed((v) => !v)}
            >
              {webhookKeyRevealed ? "Hide" : "Reveal"}
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            {!webhookRegenConfirming ? (
              <button
                type="button"
                className="px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80"
                onClick={() => setWebhookRegenConfirming(true)}
              >
                Regenerate
              </button>
            ) : null}
            <button
              type="button"
              className="px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80"
              onClick={() => setWebhookUrlsModalOpen(true)}
            >
              Webhook URLs
            </button>
          </div>
          {webhookRegenConfirming ? (
            <div className="space-y-2 rounded-lg border border-amber-500/40 bg-amber-950/30 p-3">
              <p className="text-[14px] text-amber-200 leading-relaxed">
                This immediately invalidates the current key. Every already-configured Radarr/Sonarr/Tautulli/Jellyfin/Emby
                webhook will start failing until you re-paste the updated URL from Webhook URLs into each of them.
              </p>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={webhookRegenBusy}
                  className={`px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS} disabled:opacity-50`}
                  style={accentFilledStyle(props.accentHex)}
                  onClick={() => void onRegenerateWebhookKey()}
                >
                  {webhookRegenBusy ? "Regenerating…" : "Yes, regenerate"}
                </button>
                <button
                  type="button"
                  className="px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80"
                  onClick={() => setWebhookRegenConfirming(false)}
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : null}
          {webhookRegenError ? <p className="text-[14px] text-red-400">{webhookRegenError}</p> : null}
          {webhookRegenMessage ? <p className="text-[14px] text-emerald-400">{webhookRegenMessage}</p> : null}
        </div>
        </SettingsDensityFrame>
      ) : null}
      {mode === "builtin" ? (
        <SettingsDensityFrame legend="Password">
        <form onSubmit={(e) => void onChangePassword(e)} className="space-y-3 max-w-md">
          <input
            type="password"
            className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[14px] text-slate-200"
            placeholder="Current password"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            required
            disabled={busy}
          />
          <input
            type="password"
            className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[14px] text-slate-200"
            placeholder="New password (min 8 characters)"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            required
            minLength={8}
            disabled={busy}
          />
          <input
            type="password"
            className="w-full bg-[#0b111b] border border-[#424753]/40 rounded-lg px-3 py-2 text-[14px] text-slate-200"
            placeholder="Confirm new password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
            minLength={8}
            disabled={busy}
          />
          {error ? <p className="text-[14px] text-red-400">{error}</p> : null}
          {message ? <p className="text-[14px] text-emerald-400">{message}</p> : null}
            <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={busy}
            className={`px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS} disabled:opacity-50`}
            style={accentFilledStyle(props.accentHex)}
          >
            {busy ? "Updating…" : "Update password"}
          </button>
          <button
            type="button"
            className="px-4 py-2 rounded-lg text-[13px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80"
            onClick={() => void props.onLogout()}
          >
            Log out
          </button>
        </div>
          </form>
        </SettingsDensityFrame>
      ) : null}
      {mode === "disabled" ? (
        <SettingsDensityFrame legend="Authentication">
        <p className="text-[14px] text-amber-300">
            Authentication is disabled. Anyone who can reach this port has full access. Prefer builtin or forward_auth
            unless the instance is on a private network with no published port.
        </p>
        </SettingsDensityFrame>
      ) : null}
      {webhookUrlsModalOpen ? (
        <div className="fixed inset-0 z-[85] flex items-center justify-center bg-[#0f1419]/85 backdrop-blur-sm p-6">
          <div className="w-full max-w-lg max-h-[min(90vh,720px)] overflow-y-auto rounded-2xl border border-[#424753]/40 bg-[#171c22] p-6 shadow-2xl space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <h3 className="text-[20px] font-headline font-bold text-white">Webhook URLs</h3>
              {webhookDestinations.length ? (
                <button
                  type="button"
                  className="px-3 py-1.5 rounded-lg text-[13px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80"
                  onClick={() => setWebhookUrlsRevealed((v) => !v)}
                >
                  {webhookUrlsRevealed ? "Hide URLs" : "Reveal URLs"}
                </button>
              ) : null}
            </div>
            <p className="text-[16px] text-slate-300">
              Copy into each connected service after you rotate the key. The API key stays hidden until you reveal.
            </p>
            {webhookDestinations.length ? (
              <ul className="space-y-3">
                {webhookDestinations.map((dest) => (
                  <li key={dest.id} className="space-y-1">
                    <div className="text-[13px] font-medium text-slate-300">{dest.label}</div>
                    <MaskedWebhookUrlField
                      url={dest.url}
                      ariaLabel={`Copy ${dest.label} webhook URL`}
                      revealed={webhookUrlsRevealed}
                      showRevealButton={false}
                    />
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-[14px] text-slate-500">
                Connect Radarr, Sonarr, or a playback source to see copyable webhook URLs here.
              </p>
            )}
            <div className="flex justify-end pt-2">
              <button
                type="button"
                className={`px-5 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
                style={accentFilledStyle(props.accentHex)}
                onClick={() => setWebhookUrlsModalOpen(false)}
              >
                Done
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function SettingsPanel(props: {
  payload: SettingsPayload | null;
  activeSection: string;
  /** Top-level Posters page (not under Settings sidebar). */
  posterArtStandalone?: boolean;
  posterArtStandaloneTitle?: string;
  onPosterArtBack?: () => void;
  values: FieldValueMap;
  hasUnsavedChanges: boolean;
  /** When message templates are dirty but invalid, top Save stays disabled. */
  messagesSaveBlocked: boolean;
  feedback: string;
  feedbackKind: "" | "success" | "error";
  restartAvailable: boolean;
  restartPhase: "" | "restarting" | "reconnecting" | "failed";
  onConfirmRestart: () => void | Promise<void>;
  brand: Brand;
  themeMode: ThemeMode;
  authStatus: AuthStatus | null;
  integrationsStatus?: IntegrationsStatusResponse | null;
  onIntegrationsStatusRefresh?: () => Promise<void> | void;
  onLogout: () => Promise<void>;
  onValueChange: (key: string, value: unknown) => void;
  /** Apply values to draft + baseline together (auto-heal; does not mark unsaved). */
  onCoerceFieldValues?: (partial: Record<string, unknown>) => void;
  onSave: () => Promise<void>;
  onStatusMessagesMetaChange: (meta: { dirty: boolean; hasValidationErrors: boolean }) => void;
  registerStatusMessagesSaveFlow: (fn: ((preselectedScope?: ApplyScope) => Promise<void>) | null) => void;
  onTestConnection: (input: { service: "plex" | "jellyfin" | "emby" | "radarr" | "sonarr"; urlKey: string; credentialKey: string }) => Promise<{ ok: boolean; message: string }>;
  onPartialPersist?: (partial: Record<string, unknown>) => Promise<void>;
  onReloadSettings?: () => void | Promise<void>;
  onOpenOptionalApis?: () => void;
  onOpenArrIntegrations?: () => void;
  onOpenPlayback?: () => void;
  onOpenMediaIntegrations?: () => void;
}) {
  const [testResults, setTestResults] = useState<Record<string, { ok: boolean; message: string }>>({});
  const [restartConfirmOpen, setRestartConfirmOpen] = useState(false);
  const [failActiveConfirmOpen, setFailActiveConfirmOpen] = useState(false);
  const [failActivePending, setFailActivePending] = useState(false);
  const [failActiveError, setFailActiveError] = useState<string | null>(null);
  const [failActiveFeedback, setFailActiveFeedback] = useState<string | null>(null);
  const [arrSecondaryTestStatus, setArrSecondaryTestStatus] = useState<{ radarr: boolean; sonarr: boolean }>({ radarr: false, sonarr: false });
  const [mediaPanel, setMediaPanel] = useState<null | (typeof ONBOARDING_MEDIA_CARDS)[number]["id"]>(null);
  const [mediaPanelTestPassed, setMediaPanelTestPassed] = useState(false);
  const [mediaFooterTestBusy, setMediaFooterTestBusy] = useState(false);
  const [playbackWebhookDialog, setPlaybackWebhookDialog] = useState<MediaCardId | null>(null);
  const [mediaRemoveConfirmId, setMediaRemoveConfirmId] = useState<MediaCardId | null>(null);
  const mediaPanelOpenedViaAddRef = useRef(false);
  const mediaPanelSnapshotRef = useRef<Record<string, unknown>>({});
  const mediaPanelCancelRef = useRef<() => void>(() => {});
  const handleSettingsValueChange = props.onValueChange;
  const accent = getBrandAccent(props.brand, props.themeMode);

  useEffect(() => {
    if (props.activeSection !== "Media Integrations") {
      mediaPanelCancelRef.current();
    }
  }, [props.activeSection]);

  const arrInstances = parseArrInstancesFromValues(props.values);
  const radarrInstances = arrInstances.filter((item) => item.arr_type === "radarr");
  const sonarrInstances = arrInstances.filter((item) => item.arr_type === "sonarr");
  const canUseRadarrSecondaryBehavior = arrMultiInstanceBehaviorUnlocked(
    props.values,
    "radarr",
    arrSecondaryTestStatus.radarr,
  );
  const canUseSonarrSecondaryBehavior = arrMultiInstanceBehaviorUnlocked(
    props.values,
    "sonarr",
    arrSecondaryTestStatus.sonarr,
  );
  /** Must run before any conditional return — hook order must match when payload transitions null → loaded. */
  const allSettingsFieldsByKey = useMemo(() => {
    const m = new Map<string, SettingsField>();
    const sections = props.payload?.sections;
    if (!sections?.length) return m;
    for (const section of sections) {
      for (const f of section.fields) {
        m.set(f.key, f);
      }
    }
    return m;
  }, [props.payload]);

  if (!props.payload) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="flex items-center gap-3 text-slate-400">
          <div className="w-2 h-2 rounded-full animate-pulse" style={{ backgroundColor: accent.hex }} />
          <span className="text-[16px] font-headline uppercase tracking-widest">Loading settings...</span>
        </div>
      </div>
    );
  }

  const payload = props.payload;
  const settingsApiSections = payload.sections ?? [];
  const viewingVirtualSettings =
    !props.posterArtStandalone && VIRTUAL_SETTINGS_SECTIONS.has(props.activeSection);
  if (!viewingVirtualSettings && settingsApiSections.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 min-h-[40vh] px-6 text-center">
        <p className={`text-[16px] font-headline uppercase tracking-widest ${props.themeMode === "light" ? "text-slate-600" : "text-slate-400"}`}>
          No settings sections were returned from the API.
        </p>
        <p className={`text-[14px] max-w-md ${props.themeMode === "light" ? "text-slate-500" : "text-slate-500"}`}>
          Refresh the page or check server logs. If the problem persists, verify `/api/settings/current` returns a non-empty `sections` list.
        </p>
      </div>
    );
  }
  const isVirtualActive = viewingVirtualSettings;
  const virtualActive = isVirtualActive ? { name: props.activeSection, fields: [] as SettingsField[] } : null;
  const posterArtSection = settingsApiSections.find((s) => s.name === "Posters");
  const active = props.posterArtStandalone
    ? (posterArtSection ?? { name: "Posters", fields: [] as SettingsField[] })
    : virtualActive ?? settingsApiSections.find((s) => s.name === props.activeSection) ?? settingsApiSections[0];
  if (props.posterArtStandalone && !posterArtSection) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 min-h-[40vh] px-6 text-center">
        <p className="text-[16px] font-headline uppercase tracking-widest text-slate-400">
          Posters settings were not returned from the API.
        </p>
      </div>
    );
  }
  const canUseAnySecondaryBehavior = canUseRadarrSecondaryBehavior || canUseSonarrSecondaryBehavior;

  async function runTest(field: SettingsField): Promise<{ ok: boolean; message: string } | undefined> {
    const target = URL_TEST_TARGET[field.key];
    if (!target) return;
    setTestResults((prev) => ({ ...prev, [field.key]: { ok: true, message: "Testing..." } }));
    try {
      const result = await props.onTestConnection({
        service: target.service,
        urlKey: field.key,
        credentialKey: target.credentialKey,
      });
      setTestResults((prev) => ({ ...prev, [field.key]: result }));
      void props.onIntegrationsStatusRefresh?.();
      return result;
    } catch (err) {
      const result = {
        ok: false,
        message: err instanceof Error ? err.message : String(err),
      };
      setTestResults((prev) => ({ ...prev, [field.key]: result }));
      void props.onIntegrationsStatusRefresh?.();
      return result;
    }
  }

  function handleMediaPanelFieldChange(key: string, value: unknown) {
    setMediaPanelTestPassed(false);
    if (mediaPanel) {
      const c = ONBOARDING_MEDIA_CARDS.find((x) => x.id === mediaPanel);
      const conn = c ? mediaCardConnectionKeys(c) : null;
      if (conn && (key === conn.urlKey || key === conn.credentialKey)) {
        setTestResults((prev) => {
          const next = { ...prev };
          delete next[conn.urlKey];
          return next;
        });
      }
    }
    props.onValueChange(key, value);
  }

  function handleMediaPanelCancel() {
    if (!mediaPanel) {
      setMediaPanel(null);
      return;
    }
    const card = ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaPanel);
    if (!card) {
      setMediaPanel(null);
      return;
    }
    if (mediaPanelOpenedViaAddRef.current) {
      props.onValueChange(card.enabledKey, false);
      for (const k of card.keys) {
        props.onValueChange(k, "");
      }
    } else {
      const snap = mediaPanelSnapshotRef.current;
      for (const [k, v] of Object.entries(snap)) {
        props.onValueChange(k, v);
      }
    }
    setMediaPanelTestPassed(false);
    setMediaFooterTestBusy(false);
    setMediaPanel(null);
  }
  mediaPanelCancelRef.current = handleMediaPanelCancel;

  function commitMediaPanel() {
    const panelId = mediaPanel;
    const card = panelId ? ONBOARDING_MEDIA_CARDS.find((c) => c.id === panelId) : undefined;
    const conn = card ? mediaCardConnectionKeys(card) : null;
    const cfg = panelId ? mediaCardPlaybackWebhookConfig(panelId) : null;
    const prevUrl = conn ? String(mediaPanelSnapshotRef.current[conn.urlKey] ?? "").trim() : "";
    const newUrl = conn ? String(props.values[conn.urlKey] ?? "").trim() : "";
    const urlChanged = normalizeArrInstanceUrlForDedupe(prevUrl) !== normalizeArrInstanceUrlForDedupe(newUrl);
    setMediaPanel(null);
    setMediaPanelTestPassed(false);
    setMediaFooterTestBusy(false);
    if (cfg && panelId && urlChanged) {
      setPlaybackWebhookDialog(panelId);
    }
  }

  function renderStandardField(field: SettingsField, opts?: { density?: boolean }) {
    if (HIDDEN_PLAYBACK_INTERNAL_KEYS.has(field.key) || SETTINGS_UI_HIDDEN_FIELD_KEYS.has(field.key)) return null;
    const density = Boolean(opts?.density);
    const value = props.values[field.key];
    const test = testResults[field.key];
    const testTarget = URL_TEST_TARGET[field.key];
    const statusUpdatesOff = String(props.values.PLACEHOLDER_STATUS_UPDATES ?? "").toUpperCase() === "OFF";
    const projectionFieldLocked = field.key === "PLACEHOLDER_STATUS_PROJECTION_MODE" && statusUpdatesOff;
    const tvPlayMode = String(props.values.TV_PLAY_MODE ?? "episode").trim().toLowerCase();
    const tvDensity = String(props.values.TV_PLACEHOLDER_DENSITY ?? "episode").trim().toLowerCase();
    const lookaheadRangeLocked = field.key === "EPISODES_LOOKAHEAD" && tvPlayMode === "series";
    const densityRetireLocked = field.key === "TV_DENSITY_RETIRE_WHEN" && tvDensity === "episode";
    const parentDisabled = settingsFieldParentDisabled(field, props.values);
    const tmdbConfigured = tmdbApiKeyConfiguredFromSettings(props.payload, props.values);
    const posterLangFeatureOn = posterLanguageFieldsEnabled(props.values);
    const languageFieldLocked = isPosterLanguageDetailKey(field.key) && !posterLangFeatureOn;
    const tmdbKeyMissing =
      (field.key === "POSTER_PRIMARY_SOURCE" && posterLangFeatureOn) ||
      (isPosterLanguageDetailKey(field.key) && posterLangFeatureOn)
        ? !tmdbConfigured
        : false;
    const rowMuted =
      projectionFieldLocked ||
      lookaheadRangeLocked ||
      densityRetireLocked ||
      parentDisabled ||
      languageFieldLocked ||
      tmdbKeyMissing;
    const isNested = settingsFieldIsNested(field);
    const interactionLocked =
      projectionFieldLocked ||
      lookaheadRangeLocked ||
      densityRetireLocked ||
      parentDisabled ||
      languageFieldLocked ||
      tmdbKeyMissing;
    const rowPad = density
      ? isNested
        ? "pl-4 border-l border-[#424753]/40 space-y-2"
        : "space-y-2"
      : isNested
        ? "pl-10 pr-6 py-4 ml-6 border-l border-[#424753]/40"
        : "px-6 py-5";

    return (
      <div key={field.key} className={`${rowPad} ${rowMuted ? "opacity-50" : ""}`}>
        {field.key === "POSTER_PRIMARY_SOURCE" && !density ? (
          <PosterLanguageSettingsDescription spacing="settings" />
        ) : null}
        {field.key === "PREFER_ORIGINAL_POSTER_LANGUAGE" ? (
          <div className={density ? "pt-4 mt-2 border-t border-[var(--brand-accent-3)]/30" : "mt-4 pt-4 border-t border-[var(--brand-accent-3)]/30"}>
            <PosterLanguageTmdbOrderDescription spacing="settings" />
          </div>
        ) : null}
        {languageFieldLocked && isPosterLanguageDetailKey(field.key) ? (
          <p className="ui-field-description leading-relaxed mt-1 text-slate-500">
            TMDB language options apply when primary source is TMDB (language).
          </p>
        ) : null}
        {tmdbKeyMissing && field.key === "POSTER_PRIMARY_SOURCE" ? (
          <div className="mt-2 space-y-2">
            <p className="ui-field-description leading-relaxed text-yellow-300/90">
              Needs a TMDB API key before TMDB (language) can be used. Choose Radarr/Sonarr or media server, or add a
              key under Optional APIs.
            </p>
            {props.onOpenOptionalApis ? (
              <button
                type="button"
                onClick={() => props.onOpenOptionalApis?.()}
                className="inline-flex items-center gap-1.5 rounded-md border border-yellow-500/40 bg-yellow-500/15 px-3 py-1.5 text-[13px] font-headline uppercase tracking-wider text-yellow-100 hover:bg-yellow-500/25 transition-colors"
              >
                <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                  settings
                </span>
                Open Optional APIs
              </button>
            ) : (
              <p className="ui-field-description text-yellow-200/80">
                Add a key under Settings → Optional APIs.
              </p>
            )}
          </div>
        ) : null}
        <div
          className={`flex items-start gap-3 mb-2 ${
            field.key === "POSTER_PRIMARY_SOURCE" && !density ? "mt-4" : ""
          }`}
        >
          <div className="flex-1">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[16px] font-semibold text-white font-headline">{field.label}</span>
              {field.required && <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase" style={{ backgroundColor: alphaColor(accent.hex, 0.3), color: accent.text }}>Required</span>}
              {field.secret && <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase bg-[#252e3a] text-slate-400">Secret</span>}
              {field.restart_required && <span className="px-1.5 py-0.5 rounded text-[12px] font-bold font-headline uppercase bg-orange-600/30 text-orange-300">Restart Required</span>}
            </div>
            {isPlexSectionIdField(field.key) ? <PlexLibraryTipsDisclosure fieldKey={field.key} className="mt-1" /> : null}
            {!(lookaheadRangeLocked && field.key === "EPISODES_LOOKAHEAD") &&
              (field.key === "PLACEHOLDER_STATUS_UPDATES" ? (
                <PlaceholderStatusUpdatesDescription spacing="settings" />
              ) : field.key === "PLACEHOLDER_STATUS_PROJECTION_MODE" ? (
                <ProjectStatusIntoDescription spacing="settings" />
              ) : field.key === "PLACEHOLDER_POSTER_GRAYSCALE" ? (
                <PosterGrayscaleDescription spacing="settings" />
              ) : field.key === "PLACEHOLDER_POSTER_BADGE" ? (
                <PosterBadgeDescription spacing="settings" />
              ) : field.key === "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER" ? (
                <PosterPlaceholderBannerDescription spacing="settings" />
              ) : field.key === "PLACEHOLDER_POSTER_COMING_SOON_BANNER" ? (
                <ComingSoonPosterBannerDescription spacing="settings" />
              ) : field.key === "ENABLE_COMING_SOON_COUNTDOWN" ? (
                <ComingSoonCountdownDescription spacing="settings" />
              ) : field.description && !isPlexSectionIdField(field.key) && !isPosterLanguageFieldKey(field.key) ? (
                field.description.includes("\n\n") ? (
                  <div className="mt-1 space-y-3">
                    {field.description.split("\n\n").map((para, i) => (
                      <p key={`${field.key}-desc-${i}`} className="ui-field-description">
                        {para}
                      </p>
                    ))}
                  </div>
                ) : (
                  <p className="ui-field-description mt-1">{field.description}</p>
                )
              ) : null)}
          </div>
        </div>

        {field.type === "task_schedule" ? (
          <TaskScheduleEditor
            value={value}
            disabled={interactionLocked}
            accentHex={accent.hex}
            clockFormat={props.values.UI_CLOCK_FORMAT}
            fallbackHours={
              field.key === "FULL_SYNC_SCHEDULE"
                ? 168
                : field.key === "LITE_SYNC_SCHEDULE"
                  ? 12
                  : field.key === "CALENDAR_SYNC_SCHEDULE"
                    ? 12
                    : 24
            }
            onChange={(next) => handleSettingsValueChange(field.key, next)}
          />
        ) : field.type === "bool" ? (
          <div className="flex flex-wrap items-center gap-3">
          <label className={`flex items-center gap-3 select-none w-fit ${interactionLocked ? "cursor-not-allowed" : "cursor-pointer"}`}>
            <ToggleSwitch
                checked={settingsBoolUiChecked(field, value)}
                onChange={(v) => handleSettingsValueChange(field.key, settingsBoolStoredFromUi(field, v))}
              accentHex={accent.hex}
              disabled={interactionLocked}
              ariaLabel={field.label}
            />
              <span
                className={`inline-block min-w-[4.75rem] text-[16px] ${interactionLocked ? "text-slate-500" : "text-slate-300"}`}
              >
                {settingsBoolUiChecked(field, value) ? "Enabled" : "Disabled"}
              </span>
          </label>
            {field.key === "PLACEHOLDER_POSTER_BADGE" ? (
              <BrandSelect
                className="min-w-[9.5rem]"
                size="sm"
                ariaLabel="Badge position"
                disabled={interactionLocked || !settingsBoolUiChecked(field, value)}
                value={(() => {
                  const raw = String(props.values.PLACEHOLDER_POSTER_BADGE_POSITION ?? "bottom_right")
                    .trim()
                    .toLowerCase()
                    .replace(/-/g, "_");
                  return POSTER_BADGE_POSITION_OPTIONS.some((o) => o.value === raw) ? raw : "bottom_right";
                })()}
                onChange={(v) => handleSettingsValueChange("PLACEHOLDER_POSTER_BADGE_POSITION", v)}
                options={POSTER_BADGE_POSITION_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
              />
            ) : null}
          </div>
        ) : field.type === "choice" && field.options?.length ? (
          <BrandSelect
            fullWidth
            className="max-w-xl"
            disabled={interactionLocked}
            value={(() => {
              const raw = String(value ?? field.options[0]?.value ?? "");
              if (field.key === "PLACEHOLDER_STATUS_PROJECTION_MODE" && raw.toLowerCase() === "off") return "summary";
              return raw;
            })()}
            onChange={(v) => handleSettingsValueChange(field.key, v)}
            options={field.options.map((opt) => ({ value: opt.value, label: opt.label }))}
          />
        ) : field.type === "string_list" ? (
          <SettingsStringListChips
            value={value}
            disabled={interactionLocked}
            focusClass={getBrandFocusClass(props.brand, props.themeMode)}
            onChange={(next) => handleSettingsValueChange(field.key, next)}
          />
        ) : (
          <div className="flex gap-2">
            <input
              className={`flex-1 bg-[#0f1419] border border-[#424753]/40 rounded-lg px-3 py-2 text-[16px] text-slate-200 placeholder-slate-600 outline-none transition-colors ${getBrandFocusClass(props.brand, props.themeMode)} ${interactionLocked ? "cursor-not-allowed" : ""}`}
              type={field.type === "int" ? "number" : field.secret ? "password" : "text"}
              disabled={interactionLocked}
              value={String(value ?? "")}
              placeholder={field.secret && field.has_saved_value ? "Saved value retained unless overwritten" : `Enter ${field.label.toLowerCase()}...`}
              onChange={e => handleSettingsValueChange(field.key, e.target.value)}
              {...settingsIntInputProps(field, handleSettingsValueChange)}
            />
            {testTarget && (
              <button type="button" onClick={() => runTest(field)}
                className="flex items-center gap-1.5 px-3 py-2 bg-[#252e3a] hover:bg-[#30353b] border border-[#424753]/40 rounded-lg text-[14px] text-slate-300 font-headline uppercase tracking-wider transition-colors whitespace-nowrap">
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>wifi</span>
                Test
              </button>
            )}
          </div>
        )}

        {field.key === "PLACEHOLDER_POSTER_COMING_SOON_BANNER" ? (
          (() => {
            const bannerPositionActive =
              posterOverlaySettingOn(props.values.PLACEHOLDER_POSTER_PLACEHOLDER_BANNER) ||
              posterOverlaySettingOn(props.values.PLACEHOLDER_POSTER_COMING_SOON_BANNER);
            return (
              <div className={`mt-4 ${bannerPositionActive ? "" : "opacity-50"}`}>
                <div className="mb-2 text-[16px] font-semibold text-white font-headline">Position</div>
                <BrandSelect
                  className="min-w-[6.5rem]"
                  size="sm"
                  ariaLabel="Banner position"
                  disabled={!bannerPositionActive}
                  value={String(props.values.PLACEHOLDER_POSTER_BANNER_POSITION ?? "top") === "bottom" ? "bottom" : "top"}
                  onChange={(v) => handleSettingsValueChange("PLACEHOLDER_POSTER_BANNER_POSITION", v)}
                  options={POSTER_BANNER_POSITION_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
                />
              </div>
            );
          })()
        ) : null}

        {field.key === "TMDB_API_KEY" ? (
          <TmdbAttribution api posters mutedClass="text-slate-500" className="mt-4 max-w-xl" />
        ) : null}

        {testTarget ? (
          <div
            className={`mt-2 flex min-h-[2.25rem] items-start gap-1.5 text-[14px] ${
              test && test.message !== "Testing..." ? (test.ok ? "text-green-400" : "text-red-400") : "text-slate-400"
            }`}
            aria-live="polite"
          >
            {test && test.message === "Testing..." ? (
              <>
                <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 14 }}>progress_activity</span>
                <span>Testing…</span>
              </>
            ) : test ? (
              <>
                <span className="material-symbols-outlined shrink-0" style={{ fontSize: 14 }}>{test.ok ? "check_circle" : "error"}</span>
                <span className="leading-snug">{test.message}</span>
              </>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  }

  function renderOnboardingStyleSectionRows(
    fields: SettingsField[],
    opts?: { intro?: ReactNode; legend?: string },
  ) {
    return (
      <div className="px-6 py-5 space-y-6">
        <SettingsDensityFrame legend={opts?.legend ?? "Settings"} intro={opts?.intro}>
          {fields.map((field) => (
            <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
          ))}
        </SettingsDensityFrame>
      </div>
    );
  }

  function renderLibrarySyncSection(fields: SettingsField[], timezoneName?: string | null) {
    const { schedule, placeholderRules, tagPolicies } = partitionLibrarySyncFields(fields);
    return (
      <div className="px-6 py-5 space-y-6">
        {schedule.length ? (
          <SettingsDensityFrame
            legend="Schedule"
            intro={<ScheduleTimezoneNote name={timezoneName} />}
          >
            {schedule.map((field) => (
              <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
            ))}
          </SettingsDensityFrame>
        ) : null}
        {placeholderRules.length ? (
          <SettingsDensityFrame legend="Placeholder rules" intro={<p>{LIBRARY_SYNC_PLACEHOLDER_RULES_INTRO}</p>}>
            {placeholderRules.map((field) => (
              <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
            ))}
          </SettingsDensityFrame>
        ) : null}
        {tagPolicies.length ? (
          <SettingsDensityFrame legend="Tag policies" intro={<p>{LIBRARY_SYNC_TAG_POLICIES_INTRO}</p>}>
            {tagPolicies.map((field) => (
              <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
            ))}
          </SettingsDensityFrame>
        ) : null}
      </div>
    );
  }

  return (
    <>
    <div className="flex h-full min-h-0 flex-col">
      {/* Pinned title/save bar — sibling scroll body below (not sticky inside padded main) */}
      <div className="flex shrink-0 items-center justify-between border-b border-[#424753]/30 bg-[#12161c] px-6 py-4">
        <div>
          {!props.posterArtStandalone ? (
            <div className="flex items-center gap-2 mb-1">
              <div className="w-2 h-2 rounded-full" style={{ backgroundColor: accent.hex }} />
              <span className="text-[12px] font-headline uppercase tracking-widest text-slate-400">Configuration</span>
            </div>
          ) : props.onPosterArtBack ? (
            <button
              type="button"
              onClick={props.onPosterArtBack}
              className="mb-2 flex items-center gap-1.5 text-[12px] font-headline uppercase tracking-widest text-slate-400 hover:text-slate-200"
            >
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                arrow_back
              </span>
              Overlays
            </button>
          ) : null}
          <h1 className="text-[32px] font-black text-white tracking-tight font-headline">
            {props.posterArtStandalone
              ? String(props.posterArtStandaloneTitle || "Posters").trim() || "Posters"
              : "Settings"}
          </h1>
        </div>
        <div className="flex items-center gap-3">
          {props.hasUnsavedChanges && !isVirtualActive && (
            <span className="flex items-center gap-1.5 text-[14px] text-yellow-400 font-headline uppercase tracking-wider">
              <div className="w-1.5 h-1.5 rounded-full bg-yellow-400" />
              Unsaved changes
            </span>
          )}
          {props.feedback &&
            !isVirtualActive &&
            !(props.hasUnsavedChanges && props.feedbackKind === "success") && (
            <span className={`text-[14px] font-headline uppercase tracking-wider ${props.feedbackKind === "success" ? "text-green-400" : "text-red-400"}`}>
              {props.feedback}
            </span>
          )}
          {props.restartAvailable && !isVirtualActive && !props.hasUnsavedChanges && (
            <button
              type="button"
              onClick={() => setRestartConfirmOpen(true)}
              disabled={props.restartPhase === "restarting" || props.restartPhase === "reconnecting"}
              className="flex items-center gap-1.5 rounded-lg border border-orange-500/50 bg-orange-500/15 px-3 py-1.5 text-[13px] font-headline uppercase tracking-wider text-orange-300 hover:bg-orange-500/25 disabled:cursor-not-allowed disabled:opacity-70"
              title="Some changed settings require a restart to take effect"
            >
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                {props.restartPhase === "restarting" || props.restartPhase === "reconnecting" ? "sync" : "restart_alt"}
              </span>
              {props.restartPhase === "restarting"
                ? "Restarting…"
                : props.restartPhase === "reconnecting"
                ? "Reconnecting…"
                : props.restartPhase === "failed"
                ? "Restart failed; retry"
                : "Restart Placeholdarr"}
            </button>
          )}
          {!isVirtualActive && (
            <button
              type="button"
              onClick={() => props.onSave()}
              disabled={!props.hasUnsavedChanges || props.messagesSaveBlocked}
              title={
                props.messagesSaveBlocked
                  ? "Fix required fields before saving"
                  : undefined
              }
              className={`flex items-center gap-2 px-5 py-2 ${FG_ON_ACCENT_TEXT_CLASS} text-[14px] font-headline uppercase tracking-wider rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed`}
              style={accentFilledStyle(accent.hex)}
            >
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>save</span>
              {props.posterArtStandalone ? "Save changes" : "Save settings"}
            </button>
          )}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-6">
      <div className="w-full min-w-0">
        {/* Active section fields */}
        <div className="w-full min-w-0">
          <div
            className={
              props.posterArtStandalone
                ? "w-full min-w-0"
                : "bg-[#171c22] rounded-xl border border-[#424753]/40 overflow-hidden"
            }
          >
            {!props.posterArtStandalone ? (
              <div className="px-6 py-4 border-b border-[#424753]/30">
                <h2 className="text-[18px] font-bold text-white font-headline">{active.name}</h2>
              </div>
            ) : null}
            <div className={props.posterArtStandalone ? "space-y-6" : "divide-y divide-[#424753]/20"}>
              {active.name === "Security" ? (
                <SecurityAccountControls
                  authStatus={props.authStatus}
                  accentHex={accent.hex}
                  onLogout={props.onLogout}
                  webhookApiKey={resolveWebhookApiKey(props.values)}
                  onWebhookApiKeyChange={(key) => props.onValueChange("WEBHOOK_API_KEY", key)}
                  values={props.values}
                />
              ) : null}
              {active.name === "Paths" ? (
                <LibraryPathsForm
                  fields={[
                    ...active.fields,
                    ...PATH_DEFAULT_PLACEHOLDER_LIBRARY_KEYS.map((key) => allSettingsFieldsByKey.get(key)).filter(
                      (field): field is SettingsField =>
                        Boolean(field) && !active.fields.some((existing) => existing.key === field!.key),
                    ),
                  ]}
                  values={props.values}
                  brand={props.brand}
                  themeMode={props.themeMode}
                  accent={accent}
                  layout="settings"
                  onValueChange={props.onValueChange}
                  runTest={runTest}
                  testResults={testResults}
                />
              ) : active.name === "Media Integrations" ? (
                (() => {
                  const fieldByKey = new Map(active.fields.map((f) => [f.key, f]));
                  return (
                    <div className="space-y-6 px-6 py-5">
                      <SettingsDensityFrame
                        legend="Media players"
                        intro={
                          <p>
                            Connect Plex, Jellyfin, or Emby so Placeholdarr can place titles in your libraries and hear
                            playback. Configure each service after connecting.
                          </p>
                        }
                      >
                      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                        {ONBOARDING_MEDIA_CARDS.map((card) => {
                          const enabled = Boolean(props.values[card.enabledKey]);
                          const hasConnection = mediaCardHasStoredConnection(card, props.values);
                          const availableFields = card.keys.map((key) => fieldByKey.get(key)).filter(Boolean) as SettingsField[];
                          const urlField = availableFields.find((f) => URL_TEST_TARGET[f.key]);
                          const urlTest = urlField ? testResults[urlField.key] : undefined;
                          const vis = ONBOARDING_MEDIA_VISUAL[card.id];
                          const address = urlField ? String(props.values[urlField.key] ?? "").trim() : "";
                          const mediaDetailsComplete = mediaCardConnectionDetailsComplete(card, props.values, allSettingsFieldsByKey);
                          return (
                            <div
                              key={card.id}
                              className={`group relative flex min-h-[250px] flex-col ${UI_INTEGRATION_CARD_SURFACE_CLASS} p-6 duration-200 ${hasConnection && !enabled ? "opacity-75" : ""}`}
                            >
                              <div className="flex h-[5.25rem] w-full shrink-0 items-center justify-center" aria-hidden>
                                <div
                                  className="flex h-[5.25rem] w-[5.25rem] items-center justify-center rounded-2xl px-2"
                                  style={vis.well}
                                >
                                  <img
                                    src={vis.iconSrc}
                                    alt=""
                                    decoding="async"
                                    className={
                                      card.id === "plex"
                                        ? "h-8 w-auto max-h-8 max-w-full object-contain"
                                        : "h-10 w-10 object-contain"
                                    }
                                    aria-hidden
                                  />
                                    </div>
                              </div>
                              <h4 className="mt-5 flex w-full items-center justify-center gap-2 text-center text-[20px] font-bold tracking-tight text-white font-headline">
                                <span>{card.title}</span>
                                {props.integrationsStatus?.media?.[card.id]?.ok === false ? (
                                  <IntegrationFailureBadge
                                    size="sm"
                                    title={
                                      props.integrationsStatus?.media?.[card.id]?.message ||
                                      "Connection failed. Open Configure and Test to clear."
                                    }
                                  />
                                ) : null}
                              </h4>
                              <div className="mt-2 flex min-h-[2.75rem] items-start justify-center">
                                {"note" in card && card.note ? (
                                  <p className="text-center text-[13px] leading-snug text-slate-400">{card.note}</p>
                              ) : null}
                              </div>
                              {!hasConnection ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    mediaPanelOpenedViaAddRef.current = true;
                                    mediaPanelSnapshotRef.current = snapshotMediaCardValues(card, props.values);
                                    props.onValueChange(card.enabledKey, true);
                                    setMediaPanelTestPassed(false);
                                    setMediaPanel(card.id);
                                  }}
                                  className="mt-6 w-full rounded-xl border border-white/20 bg-white/[0.04] py-2.5 text-[16px] font-semibold tracking-wide text-white/95 transition hover:border-white/35 hover:bg-white/[0.09]"
                                >
                                  Connect
                                </button>
                              ) : (
                                <div className="mt-5 flex min-h-0 flex-1 flex-col text-left">
                                  <label className="mb-3 flex items-center justify-between gap-3 select-none">
                                    <span className="text-[14px] font-semibold text-slate-300">
                                      {enabled ? "Enabled" : "Paused"}
                                    </span>
                                    <ToggleSwitch
                                      checked={enabled}
                                      onChange={(v) => props.onValueChange(card.enabledKey, v)}
                                      accentHex={accent.hex}
                                      size="sm"
                                      ariaLabel={`${card.title} ${enabled ? "enabled" : "paused"}`}
                                    />
                                  </label>
                                  <div className="min-w-0 rounded-xl border border-white/[0.06] bg-black/20 p-3 text-[13px] leading-snug">
                                    {(() => {
                                      const line = mediaCardConnectionSummaryLine(card, props.values, address);
                                      return (
                                        <>
                                          <p
                                            className={`truncate text-slate-200 ${card.id === "plex" && plexConnectedSummary(props.values).method === "oauth" ? "font-medium" : "font-mono"}`}
                                            title={line.title}
                                          >
                                            {line.primary}
                                          </p>
                                          {line.secondary ? (
                                            <p className="mt-1 truncate font-mono text-[11px] text-slate-500" title={line.secondary}>
                                              {line.secondary}
                                            </p>
                                          ) : null}
                                        </>
                                      );
                                    })()}
                                    </div>
                                  <div className="mt-2 flex min-h-[2.5rem] flex-col justify-center text-[14px]">
                                    {!enabled ? (
                                      <p className="ui-field-description">Integration paused. Placeholdarr will not sync to {card.title} until re-enabled.</p>
                                    ) : (props.integrationsStatus?.media?.[card.id]?.ok === false) ? (
                                      <p className="text-red-300">
                                        {props.integrationsStatus?.media?.[card.id]?.message ||
                                          "Connection failed. Open Configure and Test to clear."}
                                      </p>
                                    ) : urlTest && !urlTest.ok ? (
                                      <p className="text-red-400">{urlTest.message}</p>
                                    ) : !mediaDetailsComplete ? (
                                      <p className="ui-field-description">
                                        {card.id === "plex"
                                          ? "Sign in with Plex (or add URL and token) in Configure."
                                          : "Add URL and credentials in Configure."}
                                      </p>
                                    ) : null}
                                  </div>
                                  <div className="mt-auto flex flex-col gap-2 pt-4">
                                    <button
                                      type="button"
                                      onClick={() => {
                                        mediaPanelOpenedViaAddRef.current = false;
                                        mediaPanelSnapshotRef.current = snapshotMediaCardValues(card, props.values);
                                        const uk = mediaCardConnectionKeys(card)?.urlKey;
                                        if (uk) {
                                          setTestResults((prev) => {
                                            if (!prev[uk]) return prev;
                                            const next = { ...prev };
                                            delete next[uk];
                                            return next;
                                          });
                                        }
                                        setMediaPanelTestPassed(false);
                                        setMediaFooterTestBusy(false);
                                        setMediaPanel(card.id);
                                      }}
                                      className="w-full rounded-xl border border-white/20 bg-white/[0.04] py-2.5 text-[14px] font-headline font-semibold uppercase tracking-wider text-slate-100 transition hover:border-white/30 hover:bg-white/[0.08]"
                                    >
                                      Configure
                                    </button>
                                    {mediaCardPlaybackWebhookConfig(card.id) ? (
                                      <button
                                        type="button"
                                        onClick={() => setPlaybackWebhookDialog(card.id)}
                                        className="w-full rounded-xl border border-white/10 bg-transparent py-2.5 text-[14px] font-headline font-semibold uppercase tracking-wider text-slate-400 transition hover:border-white/20 hover:text-slate-200"
                                      >
                                        Playback setup
                                      </button>
                                    ) : null}
                                    <p className="text-center text-[12px] text-slate-500">
                                      Playback: {mediaCardPlaybackNotifierLabel(card.id, props.values)}
                                    </p>
                                    <button
                                      type="button"
                                      onClick={() => setMediaRemoveConfirmId(card.id)}
                                      className="text-center text-[13px] font-medium text-slate-500 underline-offset-2 transition hover:text-red-300 hover:underline"
                                    >
                                      Remove connection
                                    </button>
                                  </div>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                      </SettingsDensityFrame>
                      {(() => {
                        const remaining = active.fields.filter(
                          (field) =>
                            !SETTINGS_UI_HIDDEN_FIELD_KEYS.has(field.key) &&
                            !HIDDEN_PLAYBACK_INTERNAL_KEYS.has(field.key) &&
                            !isPlexSectionIdField(field.key) &&
                            !ONBOARDING_MEDIA_CARDS.some((card) =>
                              [card.enabledKey, ...card.keys].includes(field.key),
                            ),
                        );
                        return remaining.length
                          ? renderOnboardingStyleSectionRows(remaining, { legend: "More media settings" })
                          : null;
                      })()}
                    </div>
                  );
                })()
              ) : active.name === "ARR Integrations" ? (
                <div className="px-6 py-5 space-y-6">
                  {active.fields
                    .filter(
                      (field) =>
                        !ARR_CONFIGURATION_KEYS.has(field.key) &&
                        !ARR_BEHAVIOR_KEYS.has(field.key) &&
                        !HIDDEN_PLAYBACK_INTERNAL_KEYS.has(field.key),
                    )
                    .map((field) => (
                      <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
                    ))}
                  <SettingsDensityFrame
                    legend="ARR instances"
                    intro={
                      <p>
                        Configure up to 4 Radarr and 4 Sonarr instances. Use the arrows to set list order. On{" "}
                        {props.onOpenPlayback ? (
                          <button
                            type="button"
                            onClick={props.onOpenPlayback}
                            className="font-medium text-slate-200 underline underline-offset-2 transition hover:text-white"
                          >
                            Playback
                          </button>
                        ) : (
                          "Playback"
                        )}
                        , instances set to Fallback are tried in this order when the path-matched Arr does not resolve
                        in time. These entries also power webhook labels and instance-aware routing.
                      </p>
                    }
                  >
                    <ArrInstancesEditor
                      layout="slots"
                      values={props.values}
                      onValueChange={props.onValueChange}
                      accent={accent}
                      integrationsStatus={props.integrationsStatus}
                      onIntegrationsStatusRefresh={props.onIntegrationsStatusRefresh}
                      onSecondaryTestStatusChange={(arrType, ok) => {
                        setArrSecondaryTestStatus((prev) => ({ ...prev, [arrType]: ok }));
                      }}
                    />
                  </SettingsDensityFrame>
                  </div>
              ) : active.name === "Density & Lookahead" ? (
                <div className="px-6 py-5">
                  <LookaheadDensityPanel
                    variant="settings"
                      values={props.values}
                      onChange={props.onValueChange}
                    accentHex={accent.hex}
                  />
                  {(() => {
                    const remaining = active.fields.filter(
                      (field) =>
                        !(DENSITY_SEARCH_STEP_KEYS as readonly string[]).includes(field.key) &&
                        !SETTINGS_UI_HIDDEN_FIELD_KEYS.has(field.key) &&
                        !HIDDEN_PLAYBACK_INTERNAL_KEYS.has(field.key),
                    );
                    return remaining.length ? (
                      <div className="mt-6 border-t border-[#424753]/25 pt-4">
                        {renderOnboardingStyleSectionRows(remaining, { legend: "More density settings" })}
                      </div>
                    ) : null;
                  })()}
                        </div>
              ) : active.name === "Playback" ? (
                <div className="px-6 py-5 space-y-6">
                  <SettingsDensityFrame
                    legend="Playback monitoring and searching"
                    intro={
                      <p>
                        When a placeholder or real file is played, choose which library destinations each filter applies
                        to. Use them to monitor only, allow re-searching already-monitored episodes or movies, or search
                        titles that are not released yet (TV air dates; movie preferred release date from Calendar).
                        Destinations are listed under Movies and TV by folder path.
                      </p>
                    }
                  >
                    <PlaybackDestFilterControls
                      values={props.values}
                      options={
                        props.payload?.playback_dest_options ||
                        playbackDestOptionsFromValues(props.values)
                      }
                      onChange={(key, next) => props.onValueChange(key, next)}
                      hideHeading
                    />
                    {active.fields
                      .filter((field) => !isPlaybackDestFilterKey(field.key))
                      .map((field) => (
                        <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
                      ))}
                  </SettingsDensityFrame>
                  {canUseAnySecondaryBehavior ? (
                    <ArrMultiInstanceBehaviorStack
                      values={props.values}
                      onChange={props.onValueChange}
                      brand={props.brand}
                      themeMode={props.themeMode}
                      accent={accent}
                      canUseRadarrSecondaryBehavior={canUseRadarrSecondaryBehavior}
                      canUseSonarrSecondaryBehavior={canUseSonarrSecondaryBehavior}
                      canUseAnySecondaryBehavior={canUseAnySecondaryBehavior}
                      radarrInstances={radarrInstances}
                      sonarrInstances={sonarrInstances}
                      onOpenArrIntegrations={props.onOpenArrIntegrations}
                    />
                  ) : null}
                          </div>
              ) : active.name === "Status Updates" ? (
                <div className="px-6 py-5 space-y-6">
                  <SettingsDensityFrame
                    legend="Player status"
                    intro={
                      <p>
                        Use these settings to adjust how Placeholdarr updates content so users can track request progress
                        right from media players. Plex typically updates automatically while Emby and Jellyfin typically
                        require page refreshes.
                      </p>
                    }
                  >
                    {active.fields.map((field) => (
                      <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
                    ))}
                  </SettingsDensityFrame>
                  <StatusMessagesPanel
                    brand={props.brand}
                    themeMode={props.themeMode}
                    statusUpdatesScope={String(props.values.PLACEHOLDER_STATUS_UPDATES ?? "ALL")}
                    projectionDraft={{
                      placeholder_status_updates: String(props.values.PLACEHOLDER_STATUS_UPDATES ?? "ALL"),
                      projection_mode: String(props.values.PLACEHOLDER_STATUS_PROJECTION_MODE ?? "both"),
                    }}
                    onMetaChange={props.onStatusMessagesMetaChange}
                    registerSaveFlow={props.registerStatusMessagesSaveFlow}
                    embedded
                  />
                </div>
              ) : active.name === "Posters" ? (
                <div className={props.posterArtStandalone ? "space-y-6" : "px-6 py-5 space-y-6"}>
                  <SettingsDensityFrame
                    legend="Poster sources"
                    intro={<PosterLanguageSettingsDescription spacing="settings" omitHeading />}
                  >
                    {POSTER_LANGUAGE_FIELD_KEYS.map((key) => {
                      const field = active.fields.find((f) => f.key === key);
                      return field ? (
                        <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
                      ) : null;
                    })}
                  </SettingsDensityFrame>
                  {props.onPosterArtBack ? (
                    <p className="text-sm text-slate-400 leading-relaxed">
                      Needs a TMDB API key under Settings → Optional APIs before Fetch from TMDB can stay on.
                      Without one, Placeholdarr keeps using Radarr and Sonarr poster URLs from sync.
                    </p>
                  ) : (
                    <p className="text-sm text-slate-400 leading-relaxed">
                      Layout recipes, Studio, library attachments, and Run now live on the{" "}
                      <a href={POSTERS_PATH} className="underline text-slate-200 hover:text-white">
                        Posters
                      </a>{" "}
                      tab (Overlays home). Use that page to edit designs in Studio and deploy overlays.
                    </p>
                  )}
                </div>
              ) : active.name === "Dummy Video" ? (
                <div className="px-6 py-5 space-y-6">
                  <SettingsDensityFrame
                    legend="Placeholder videos"
                    intro={
                      <p>
                        Replace the video files placeholders link to when a title is browsed or scrubbed before it is
                        downloaded.
                      </p>
                    }
                  >
                    <DummyMediaSettings accentHex={accent.hex} embedded />
                  </SettingsDensityFrame>
                </div>
              ) : active.name === "Library sync" ? (
                renderLibrarySyncSection(active.fields, props.payload?.timezone)
              ) : active.name === "Calendar" ? (
                renderOnboardingStyleSectionRows(active.fields, {
                  legend: "Calendar",
                  intro: (
                    <p>
                      Calendar controls Coming Soon placeholders for titles that are not available yet. Choose how far
                      ahead to show future titles and related countdown options.
                    </p>
                  ),
                })
              ) : active.name === "Watchlist" ? (
                (() => {
                  const watchlistArrKeySet = new Set<string>(WATCHLIST_ARR_SECTION_KEYS);
                  const fieldByKey = new Map(active.fields.map((f) => [f.key, f]));
                  const syncFields = active.fields.filter(
                    (field) =>
                      !watchlistArrKeySet.has(field.key) && !SETTINGS_UI_HIDDEN_FIELD_KEYS.has(field.key),
                  );
                  const tagsField = fieldByKey.get("WATCHLIST_ARR_TAGS");
                  const tvScopeField = fieldByKey.get("WATCHLIST_TV_REQUEST_SCOPE");
                  const onNewField = fieldByKey.get("WATCHLIST_ON_NEW");
                  const watchlistEnabled = Boolean(props.values.ENABLE_PLEX_WATCHLIST_SYNC);
                  const plexCard = ONBOARDING_MEDIA_CARDS.find((card) => card.id === "plex");
                  const plexReadyForWatchlist = Boolean(
                    plexCard &&
                      props.values.ENABLE_PLEX &&
                      mediaCardConnectionDetailsComplete(plexCard, props.values, allSettingsFieldsByKey),
                  );
                  return (
                    <div className="px-6 py-5 space-y-6">
                      {!plexReadyForWatchlist ? (
                        <div className="rounded-lg border border-yellow-500/40 bg-yellow-500/10 px-4 py-3 text-[14px] text-yellow-300">
                          <p>
                            Watchlist is Plex only. Connect Plex under{" "}
                            <span className="font-semibold text-yellow-200">Settings → Media Integrations</span>{" "}
                            before enabling sync or Arr targets. Controls below stay visible but inactive until Plex is
                            ready.
                          </p>
                          {props.onOpenMediaIntegrations ? (
                            <button
                              type="button"
                              onClick={props.onOpenMediaIntegrations}
                              className="mt-2 inline-flex items-center gap-1.5 rounded-md border border-yellow-500/40 bg-yellow-500/15 px-3 py-1.5 text-[13px] font-headline uppercase tracking-wider text-yellow-100 hover:bg-yellow-500/25 transition-colors"
                            >
                              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                                settings
                              </span>
                              Connect Plex
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                      <div
                        className={
                          plexReadyForWatchlist ? "space-y-6" : "space-y-6 opacity-50 pointer-events-none select-none"
                        }
                        aria-disabled={!plexReadyForWatchlist}
                      >
                        <SettingsDensityFrame
                          legend="Plex Watchlist"
                          intro={
                            <p>
                              Global watchlist sync policies live here. Manage who is on the roster and per-person sync
                              on Activity → Watchlist. Connect Plex under Media Integrations (Sign in with Plex). With
                              Plex Pass, RSS change hints skip full pulls when nothing changed. Arr auto-add behavior and
                              targets are below.
                            </p>
                          }
                        >
                          {syncFields.map((field) => (
                            <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
                          ))}
                        </SettingsDensityFrame>
                        <SettingsDensityFrame legend="Arr targets">
                          <div
                            className={
                              plexReadyForWatchlist && watchlistEnabled ? "" : "opacity-50 pointer-events-none"
                            }
                          >
                            <WatchlistArrDefaultsEditor
                              values={props.values}
                              disabled={!plexReadyForWatchlist || !watchlistEnabled}
                              accentHex={accent.hex}
                              onChange={(key, value) => handleSettingsValueChange(key, value)}
                              behaviorSlot={
                                onNewField ? (
                                  <Fragment key={onNewField.key}>
                                    {renderStandardField(onNewField, { density: true })}
                                  </Fragment>
                                ) : null
                              }
                              tagsSlot={
                                tagsField ? (
                                  <Fragment key={tagsField.key}>
                                    {renderStandardField(tagsField, { density: true })}
                                  </Fragment>
                                ) : null
                              }
                              tvScopeSlot={
                                tvScopeField ? (
                                  <Fragment key={tvScopeField.key}>
                                    {renderStandardField(tvScopeField, { density: true })}
                                  </Fragment>
                                ) : null
                              }
                            />
                          </div>
                        </SettingsDensityFrame>
                      </div>
                    </div>
                  );
                })()
              ) : active.name === "Optional APIs" ? (
                (() => {
                  const fieldByKey = new Map(active.fields.map((f) => [f.key, f]));
                  const groups: Array<{ title: string; blurb: string; keys: string[] }> = [
                    {
                      title: "TMDB",
                      blurb:
                        "TMDB poster language and Collections list sources (trending, popular, upcoming, discover).",
                      keys: ["TMDB_API_KEY"],
                    },
                    {
                      title: "Trakt",
                      blurb: "Collections public lists and charts. Creating a Trakt API app currently requires Trakt VIP.",
                      keys: ["TRAKT_CLIENT_ID"],
                    },
                    {
                      title: "Tautulli",
                      blurb:
                        "Collections most-popular / most-watched sources. Separate from playback webhooks.",
                      keys: ["TAUTULLI_URL", "TAUTULLI_API_KEY"],
                    },
                  ];
                  return (
                    <div className="space-y-6 px-6 py-5">
                      <p className="text-[14px] leading-relaxed text-slate-300">
                        Optional credentials for TMDB poster language and Collections list sources (TMDB, Trakt,
                        Tautulli). Separate from media player connections and playback webhooks.
                      </p>
                      {groups.map((group) => {
                        const groupFields = group.keys
                          .map((key) => fieldByKey.get(key))
                          .filter(Boolean) as SettingsField[];
                        if (!groupFields.length) return null;
                        return (
                          <SettingsDensityFrame key={group.title} legend={group.title} intro={<p>{group.blurb}</p>}>
                            {groupFields.map((field) => (
                              <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
                            ))}
                          </SettingsDensityFrame>
                        );
                      })}
                    </div>
                  );
                })()
              ) : active.name === "Advanced" ? (
                <div className="space-y-6 px-6 py-5">
                  {active.fields.length ? (
                    <SettingsDensityFrame legend="Advanced">
                      {active.fields.map((field) => (
                        <Fragment key={field.key}>{renderStandardField(field, { density: true })}</Fragment>
                      ))}
                    </SettingsDensityFrame>
                  ) : null}
                  <SettingsDensityFrame
                    legend="Job queue recovery"
                    intro={
                      <p>
                        Fail every queued or in-flight worker job (imports, webhooks, reconcile, materialization jobs),
                        then restart Placeholdarr so any thread stuck in disk I/O drops its locks. Titles involved in
                        those failed jobs can be briefly out of sync until a later import, webhook, or library sync
                        catches them up. Use this when a hung job is blocking sync. The container must use a restart
                        policy such as unless-stopped (or equivalent); without one the process exits and stays down.
                        The UI waits for the app to answer again, same as Restart.
                      </p>
                    }
                  >
                    <div className="space-y-3">
                      {failActiveFeedback ? (
                        <p className="text-[14px] text-green-400 font-headline uppercase tracking-wider">
                          {failActiveFeedback}
                        </p>
                      ) : null}
                      {failActiveError ? (
                        <p className="text-[14px] text-red-400 font-headline uppercase tracking-wider">
                          {failActiveError}
                        </p>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => {
                          setFailActiveError(null);
                          setFailActiveFeedback(null);
                          setFailActiveConfirmOpen(true);
                        }}
                        disabled={failActivePending}
                        className="inline-flex items-center gap-2 rounded-lg border border-red-500/50 bg-red-500/15 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-red-300 hover:bg-red-500/25 disabled:cursor-not-allowed disabled:opacity-70"
                      >
                        <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                          dangerous
                        </span>
                        {failActivePending ? "Failing and restarting…" : "Fail active jobs and restart"}
                      </button>
                    </div>
                  </SettingsDensityFrame>
                </div>
              ) : (
                renderOnboardingStyleSectionRows(active.fields, { legend: active.name })
              )}
            </div>
          </div>
        </div>
      </div>
      </div>
    </div>
    {mediaPanel && props.activeSection === "Media Integrations" ? (() => {
      const card = ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaPanel);
      if (!card || !Boolean(props.values[card.enabledKey])) return null;
      const panelFields = card.keys
        .map((key) => allSettingsFieldsByKey.get(key))
        .filter(Boolean) as SettingsField[];
      return (
        <MediaServerConfigModal
          card={card}
          fields={panelFields}
          values={props.values}
          accent={accent}
          focusClass={getBrandFocusClass(props.brand, props.themeMode)}
          themeMode={props.themeMode}
          isNew={mediaPanelOpenedViaAddRef.current}
          testResults={testResults}
          testBusy={mediaFooterTestBusy}
          testPassed={mediaPanelTestPassed}
          fieldsByKey={allSettingsFieldsByKey}
          onFieldChange={handleMediaPanelFieldChange}
          onCancel={handleMediaPanelCancel}
          onTest={runTest}
          onSave={commitMediaPanel}
          onTestBusyChange={setMediaFooterTestBusy}
          onTestPassedChange={setMediaPanelTestPassed}
          onReloadSettings={props.onReloadSettings}
        />
      );
    })() : null}
    {playbackWebhookDialog ? (
      <PlaybackWebhookSetupModal
        cardId={playbackWebhookDialog}
        values={props.values}
        onValueChange={props.onValueChange}
        onPersistNotifier={props.onPartialPersist}
        onClose={() => setPlaybackWebhookDialog(null)}
        accent={accent}
        displayOrigin={resolveWebhookDisplayOrigin(props.values)}
        webhookApiKey={resolveWebhookApiKey(props.values)}
      />
    ) : null}
    {mediaRemoveConfirmId ? (
      <ConfirmModal
        title={`Remove ${ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaRemoveConfirmId)?.title ?? "media"} connection?`}
        message={mediaCardRemoveConnectionMessage(
          ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaRemoveConfirmId)?.title ?? "This media player",
        )}
        confirmLabel="Remove"
        cancelLabel="Cancel"
        accentHex={accent.hex}
        themeMode={props.themeMode}
        onCancel={() => setMediaRemoveConfirmId(null)}
        onConfirm={() => {
          const card = ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaRemoveConfirmId);
          if (!card) {
            setMediaRemoveConfirmId(null);
            return;
          }
          clearMediaCardConnection(card, props.onValueChange);
          setMediaPanel((p) => (p === card.id ? null : p));
          setMediaRemoveConfirmId(null);
        }}
      />
    ) : null}
    {restartConfirmOpen ? (
      <ConfirmModal
        title="Restart Placeholdarr?"
        message="Some settings you changed only take effect after a restart. The app will be unreachable for a few seconds while it comes back up."
        confirmLabel="Restart now"
        cancelLabel="Not now"
        accentHex={accent.hex}
        themeMode={props.themeMode}
        onCancel={() => setRestartConfirmOpen(false)}
        onConfirm={() => {
          setRestartConfirmOpen(false);
          props.onConfirmRestart();
        }}
      />
    ) : null}
    {failActiveConfirmOpen ? (
      <ConfirmModal
        title="Fail active jobs and restart?"
        message="This marks every queued or in-flight worker job as failed (imports, webhooks, reconcile, materialization), then restarts Placeholdarr so wedged handler threads drop their locks. Titles involved in those jobs can be briefly out of sync until a later import, webhook, or library sync. Requires a container restart policy (unless-stopped or equivalent); without one the process exits and stays down. The UI will wait for Placeholdarr to come back."
        confirmLabel="Fail and restart"
        cancelLabel="Cancel"
        accentHex={accent.hex}
        themeMode={props.themeMode}
        onCancel={() => {
          if (failActivePending) return;
          setFailActiveConfirmOpen(false);
        }}
        onConfirm={() => {
          if (failActivePending) return;
          setFailActivePending(true);
          setFailActiveError(null);
          setFailActiveFeedback(null);
          void (async () => {
            let failPart = "Fail-active requested.";
            try {
              const res = await failActiveJobs();
              const n = Number(res.failed_count || 0);
              failPart =
                n === 0 ? "No active jobs to fail." : `Failed ${n} active job${n === 1 ? "" : "s"}.`;
            } catch {
              // Process may terminate before the HTTP response flushes; treat like Restart.
            }
            setFailActiveFeedback(`${failPart} Restarting…`);
            setFailActiveConfirmOpen(false);
            // Same reconnect poll as Settings Restart.
            const deadline = Date.now() + 120_000;
            while (Date.now() < deadline) {
              await new Promise((resolve) => setTimeout(resolve, 1500));
              try {
                await getHealth();
                window.location.reload();
                return;
              } catch {
                /* keep polling until the app answers again */
              }
            }
            setFailActiveError(
              "Placeholdarr did not come back within 2 minutes. Check that the container has a restart policy (unless-stopped or equivalent), then start it again.",
            );
            setFailActiveFeedback(null);
            setFailActivePending(false);
          })();
        }}
      />
    ) : null}
    </>
  );
}

// ---------- Status Messages panel ----------

type StatusMessageRow = {
  key: string;
  label: string;
  group: string;
  subgroup: string | null;
  tooltip: string;
  default: string;
  value: string;
  has_override: boolean;
  allowed_tokens: string[];
  sample_render: string;
  muted_under_request_scope?: boolean;
};

type StatusMessageTokenSpec = {
  name: string;
  label: string;
  group: string;
  subgroup?: string | null;
  description: string;
  sample: string;
  placeholder: string;
};

type StatusMessageWrapperPreset = { value: string; label: string; open: string; close: string };

type StatusMessagePayload = {
  registry: StatusMessageRow[];
  tokens: StatusMessageTokenSpec[];
  separator: string;
  case: string;
  wrapper_preset: string;
  wrapper_open: string;
  wrapper_close: string;
  overrides: Record<string, string>;
  separator_presets: Array<{ value: string; label: string }>;
  case_options: Array<{ value: string; label: string }>;
  wrapper_presets: StatusMessageWrapperPreset[];
  max_template_length: number;
  pending_full_sync_backfill?: boolean;
};

type ApplyScope = NfoBackfillApplyScope;

const NFO_BACKFILL_SETTING_KEYS = [
  "PLACEHOLDER_STATUS_UPDATES",
  "PLACEHOLDER_STATUS_PROJECTION_MODE",
  "PLACEHOLDER_POSTER_GRAYSCALE",
  "PLACEHOLDER_POSTER_BADGE",
  "PLACEHOLDER_POSTER_BADGE_POSITION",
  "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER",
  "PLACEHOLDER_POSTER_BANNER_POSITION",
  "PLACEHOLDER_POSTER_COMING_SOON_BANNER",
  "POSTER_PRIMARY_SOURCE",
  "PREFERRED_POSTER_LANGUAGE",
  "PREFER_ORIGINAL_POSTER_LANGUAGE",
  "MOVIE_PREMIERE_DATE_OVERRIDE",
] as const;

const POSTER_LANGUAGE_SETTING_KEYS = [
  "POSTER_PRIMARY_SOURCE",
  "PREFERRED_POSTER_LANGUAGE",
  "PREFER_ORIGINAL_POSTER_LANGUAGE",
] as const;

function statusUpdateSettingsChanged(baseline: FieldValueMap, current: FieldValueMap): boolean {
  return NFO_BACKFILL_SETTING_KEYS.some((key) => String(baseline[key] ?? "") !== String(current[key] ?? ""));
}

function posterLanguageSettingsChanged(baseline: FieldValueMap, current: FieldValueMap): boolean {
  return POSTER_LANGUAGE_SETTING_KEYS.some((key) => String(baseline[key] ?? "") !== String(current[key] ?? ""));
}

function destinationRematerializeSettingsChanged(baseline: FieldValueMap, current: FieldValueMap): boolean {
  return [PATH_LIBRARY_ROOT_KEY, PATH_DESTINATION_MAP_KEY].some(
    (key) => String(baseline[key] ?? "") !== String(current[key] ?? "")
  );
}

const TV_DENSITY_REMATERIALIZE_SETTING_KEYS = ["TV_PLACEHOLDER_DENSITY", "TV_DENSITY_RETIRE_WHEN"] as const;

const CALENDAR_LIFECYCLE_REMATERIALIZE_SETTING_KEYS = [
  "CALENDAR_LOOKAHEAD_DAYS",
  "PREFERRED_MOVIE_DATE_TYPE",
] as const;

const TV_DENSITY_RANK: Record<string, number> = { episode: 0, season: 1, series: 2 };

function tvDensityRematerializeSettingsChanged(baseline: FieldValueMap, current: FieldValueMap): boolean {
  return TV_DENSITY_REMATERIALIZE_SETTING_KEYS.some(
    (key) => String(baseline[key] ?? "") !== String(current[key] ?? ""),
  );
}

function calendarLifecycleRematerializeSettingsChanged(
  baseline: FieldValueMap,
  current: FieldValueMap,
): boolean {
  return CALENDAR_LIFECYCLE_REMATERIALIZE_SETTING_KEYS.some(
    (key) => String(baseline[key] ?? "") !== String(current[key] ?? ""),
  );
}

function tvDensityChangeIsConsolidating(baseline: FieldValueMap, current: FieldValueMap): boolean {
  const before = String(baseline.TV_PLACEHOLDER_DENSITY ?? "episode").trim().toLowerCase();
  const after = String(current.TV_PLACEHOLDER_DENSITY ?? "episode").trim().toLowerCase();
  return (TV_DENSITY_RANK[after] ?? 0) > (TV_DENSITY_RANK[before] ?? 0);
}

const STATUS_MESSAGE_GROUP_ORDER = [
  "Title Suffix",
  "Request",
  "Calendar Coming Soon",
  "Queue Monitor",
  "Import Grace",
];

/** Resolve the (open, close) chrome from a wrapper preset + custom open/close fallback. */
function resolveWrapperPair(
  preset: string,
  open: string,
  close: string,
  presets: StatusMessageWrapperPreset[],
): { open: string; close: string } {
  const lower = (preset || "").trim().toLowerCase();
  if (lower === "custom") return { open: open || "", close: close || "" };
  for (const entry of presets) {
    if (entry.value === lower) return { open: entry.open, close: entry.close };
  }
  return { open: "[", close: "]" };
}

/** Extract `{Token}` / `{DateToken:format}` names without ``matchAll`` (older WebViews). */
function collectStatusTemplateTokenNames(template: string): string[] {
  const out: string[] = [];
  const re = /\{([A-Za-z][A-Za-z0-9_]*)(?::[A-Za-z0-9_-]+)?\}/g;
  const text = typeof template === "string" ? template : "";
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) out.push(m[1]);
  return out;
}

const TITLE_SUFFIX_ROW_KEYS = new Set([
  "title.suffix.movie",
  "title.suffix.series",
  "title.suffix.season",
  "title.suffix.episode",
]);

function isTitleSuffixRowKey(key: string): boolean {
  return TITLE_SUFFIX_ROW_KEYS.has(key);
}

function normalizeTitleSuffixTemplate(rowKey: string, value: string): string {
  const text = typeof value === "string" ? value : "";
  const stripByKey: Record<string, RegExp> = {
    "title.suffix.movie": /\{Title\}\s*/gi,
    "title.suffix.series": /\{SeriesTitle\}\s*/gi,
    "title.suffix.season": /\{Title\}\s*/gi,
    "title.suffix.episode": /\{EpisodeTitle\}\s*/gi,
  };
  const re = stripByKey[rowKey];
  const stripped = re ? text.replace(re, "") : text;
  const withPlaceholderLiteral = stripped.replace(/\{Bracket\}/g, "(Placeholder)");
  return withPlaceholderLiteral.replace(/^\+\s*/, "");
}

/** Normalize API default/override text to the suffix-only string shown in the UI input. */
function titleSuffixUiValue(rowKey: string, raw: string): string {
  return normalizeTitleSuffixTemplate(rowKey, raw);
}

function titleSuffixHardPrefix(rowKey: string): string {
  const m: Record<string, string> = {
    "title.suffix.movie": "{Title}",
    "title.suffix.series": "{SeriesTitle}",
    "title.suffix.season": "{Title}",
    "title.suffix.episode": "{EpisodeTitle}",
  };
  return m[rowKey] ?? "{Title}";
}

function titleSuffixPreviewBase(rowKey: string): string {
  const m: Record<string, string> = {
    "title.suffix.movie": "Inception",
    "title.suffix.series": "Breaking Bad",
    "title.suffix.season": "Breaking Bad S01",
    "title.suffix.episode": "Cat's in the Bag...",
  };
  return m[rowKey] ?? "";
}

function validateStatusMessageTemplate(
  template: string,
  rowKey: string,
  allowedTokens: Set<string>,
  knownTokens: Set<string>,
  maxLength: number,
): { error: string | null; warnings: string[] } {
  if (template.length > maxLength) return { error: `Template exceeds ${maxLength} characters`, warnings: [] };
  const stripped = template.replace(/\{[A-Za-z][A-Za-z0-9_]*(?::[A-Za-z0-9_-]+)?\}/g, "");
  if (stripped.includes("{") || stripped.includes("}")) {
    return { error: "Unbalanced or stray braces", warnings: [] };
  }
  const used = collectStatusTemplateTokenNames(template);
  const unknown = used.filter((t) => !knownTokens.has(t));
  const disallowed = used.filter((t) => knownTokens.has(t) && !allowedTokens.has(t));
  if (unknown.length) return { error: `Unknown tokens: ${unknown.join(", ")}`, warnings: [] };
  if (disallowed.length) return { error: `Tokens not allowed here: ${disallowed.join(", ")}`, warnings: [] };

  const warnings: string[] = [];
  if (rowKey.endsWith(".plural") && !template.includes("{DaysUntil}")) {
    warnings.push("Consider including {DaysUntil} so users see the day count.");
  }
  if (rowKey === "queue.downloading" && !template.includes("{Progress}")) {
    warnings.push("Consider including {Progress} so users see the download progress.");
  }
  if (rowKey === "import_grace.countdown" && !template.includes("{MinutesRemaining}")) {
    warnings.push("Consider including {MinutesRemaining} so the countdown shows the remaining minutes.");
  }
  return { error: null, warnings };
}

function clientRenderStatusMessage(template: string, ctx: Record<string, string>, separator: string, caseMode: string, allTokenSamples: Record<string, string>): string {
  const sep = separator || "·";
  const sentinel = "\u001e";
  const filled = template.replace(
    /\{([A-Za-z][A-Za-z0-9_]*)(?::([A-Za-z0-9_-]+))?\}/g,
    (_match, name: string, fmt: string | undefined) => {
      if (name === "Sep") return sentinel;
      const raw = name in ctx ? (ctx[name] ?? "") : name in allTokenSamples ? allTokenSamples[name] : "";
      if (!raw) return "";
      if (fmt && STATUS_AND_LAYOUT_DATE_TOKENS.has(name)) return formatDateToken(raw, fmt);
      return raw;
    },
  );
  let rendered = filled;
  if (filled.includes(sentinel)) {
    const parts = filled
      .split(sentinel)
      .map((p) => p.trim())
      .filter(Boolean);
    rendered = parts.join(` ${sep} `);
  }
  const collapsed = rendered
    .replace(/[ \t]+/g, " ")
    .replace(/\(\s+/g, "(")
    .replace(/\s+\)/g, ")")
    .replace(/\(\s*\)/g, "")
    .replace(/\[\s*\]/g, "")
    .replace(/\s+([,.;:!?])/g, "$1")
    .replace(/[ \t]+/g, " ")
    .trim();
  if (caseMode === "upper") return collapsed.toUpperCase();
  if (caseMode === "lower") return collapsed.toLowerCase();
  if (caseMode === "title") return collapsed.replace(/\w\S*/g, (w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase());
  return collapsed;
}

type StatusProjectionDraft = {
  placeholder_status_updates: string;
  projection_mode: string;
};

function deriveProjectionSurfacesFromDraft(d: StatusProjectionDraft | undefined): {
  project_title: boolean;
  project_summary: boolean;
} {
  const mode = String(d?.projection_mode ?? "both").trim().toLowerCase();
  if (mode === "both") return { project_title: true, project_summary: true };
  if (mode === "title") return { project_title: true, project_summary: false };
  return { project_title: false, project_summary: true };
}

type LineRequestPreviewResp = {
  title_line: string;
  summary_line: string;
  empty_tokens: string[];
  projection_title_enabled?: boolean;
  projection_summary_enabled?: boolean;
  projection_blocked?: boolean;
};

function LineRequestLivePreview(props: {
  movieSynopsisTemplate: string;
  tvSynopsisTemplate: string;
  projectionDraft?: StatusProjectionDraft;
  brand: Brand;
  themeMode: ThemeMode;
}) {
  const [movie, setMovie] = useState<LineRequestPreviewResp | null>(null);
  const [episode, setEpisode] = useState<LineRequestPreviewResp | null>(null);
  const { project_title: draftTitle, project_summary: draftSummary } = deriveProjectionSurfacesFromDraft(
    props.projectionDraft,
  );
  const scope = String(props.projectionDraft?.placeholder_status_updates ?? "ALL").trim().toUpperCase();

  useEffect(() => {
    let cancelled = false;
    const movieSyn = props.movieSynopsisTemplate ?? "";
    const tvSyn = props.tvSynopsisTemplate ?? "";
    void (async () => {
      try {
        const base = {
          projection_mode: String(props.projectionDraft?.projection_mode ?? "both"),
          placeholder_status_updates: scope,
        };
        const [m, e] = await Promise.all([
          postJson<LineRequestPreviewResp>("/api/messages/preview", {
            ...base,
            media: "movie",
            template_synopsis: movieSyn,
          }),
          postJson<LineRequestPreviewResp>("/api/messages/preview", {
            ...base,
            media: "episode",
            template_synopsis: tvSyn,
          }),
        ]);
        if (!cancelled) {
          setMovie(m);
          setEpisode(e);
        }
      } catch {
        if (!cancelled) {
          setMovie(null);
          setEpisode(null);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [props.movieSynopsisTemplate, props.tvSynopsisTemplate, draftTitle, draftSummary, scope]);

  function renderSampleColumn(label: string, data: LineRequestPreviewResp | null) {
    return (
      <div>
        <p className="text-slate-500 font-headline uppercase tracking-wider mb-1">{label}</p>
        {data ? (
          <>
            {data.projection_blocked && (
              <p className="text-amber-300/90 text-[12px] mb-2">Status updates Off. Placeholders would not decorate text.</p>
            )}
            <p className={`text-slate-300 ${!data.projection_title_enabled ? "opacity-50" : ""}`}>
              <span className="text-slate-500">Title:</span> {data.title_line}
              {!data.projection_title_enabled && (
                <span className="text-slate-500 text-[11px] ml-1"> (title projection off)</span>
              )}
            </p>
            <p className={`text-slate-300 mt-1 ${!data.projection_summary_enabled ? "opacity-50" : ""}`}>
              <span className="text-slate-500">Synopsis lead:</span> {data.summary_line}
              {!data.projection_summary_enabled && (
                <span className="text-slate-500 text-[11px] ml-1"> (synopsis projection off)</span>
              )}
            </p>
            {(data.empty_tokens?.length ?? 0) > 0 && (
              <p className="text-slate-500 mt-1">
                Empty on synopsis sample: {(data.empty_tokens ?? []).map((t) => `{${t}}`).join(", ")}
              </p>
            )}
          </>
        ) : (
          <p className="text-slate-500">…</p>
        )}
      </div>
    );
  }

  return (
    <div className={`${UI_SECTION_FRAME_CLASS} space-y-3 p-4`}>
      <p className={SETTINGS_DENSITY_LEGEND_CLASS}>Live preview (sample data)</p>
      <p className="text-[14px] leading-relaxed text-slate-300">
        Reflects projection targets and status-update scope from the section above (including unsaved changes). REQUEST
        text comes from the Movie / TV request lines; samples also use Movie / Episode title suffix templates.
      </p>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-[13px]">
        {renderSampleColumn("Movie", movie)}
        {renderSampleColumn("TV episode", episode)}
      </div>
    </div>
  );
}

function StatusMessagesPanel(props: {
  brand: Brand;
  themeMode: ThemeMode;
  statusUpdatesScope?: string;
  projectionDraft?: StatusProjectionDraft;
  embedded?: boolean;
  onMetaChange?: (meta: { dirty: boolean; hasValidationErrors: boolean }) => void;
  registerSaveFlow?: (fn: ((preselectedScope?: ApplyScope) => Promise<void>) | null) => void;
}) {
  const accent = getBrandAccent(props.brand, props.themeMode);
  const [payload, setPayload] = useState<StatusMessagePayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>("");
  const [feedback, setFeedback] = useState<{ kind: "success" | "error"; message: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [separator, setSeparator] = useState<string>("·");
  const [caseMode, setCaseMode] = useState<string>("default");
  const [wrapperPreset, setWrapperPreset] = useState<string>("brackets");
  const [wrapperOpen, setWrapperOpen] = useState<string>("");
  const [wrapperClose, setWrapperClose] = useState<string>("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [defaults, setDefaults] = useState<Record<string, string>>({});
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const [tokenModal, setTokenModal] = useState<null | { rowKey: string }>(null);
  const [scopeModal, setScopeModal] = useState<null | {
    placeholderCount: number;
    pending: boolean;
  }>(null);
  const scopeFlowWaitersRef = useRef<{ resolve: (scope: ApplyScope) => void; reject: (e: unknown) => void } | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await fetchJson<StatusMessagePayload>("/api/messages/templates", { credentials: "same-origin" });
      if (!Array.isArray(data.registry) || !Array.isArray(data.tokens)) {
        throw new Error("Invalid messages API response (missing registry or tokens)");
      }
      setPayload(data);
      setSeparator(data.separator || "·");
      setCaseMode(data.case || "default");
      setWrapperPreset(data.wrapper_preset || "brackets");
      setWrapperOpen(data.wrapper_open || "");
      setWrapperClose(data.wrapper_close || "");
      const next: Record<string, string> = {};
      const def: Record<string, string> = {};
      for (const row of data.registry) {
        const currentRaw = row.has_override ? row.value : row.default;
        const defaultRaw = row.default;
        next[row.key] = isTitleSuffixRowKey(row.key) ? titleSuffixUiValue(row.key, currentRaw) : currentRaw;
        def[row.key] = isTitleSuffixRowKey(row.key) ? titleSuffixUiValue(row.key, defaultRaw) : defaultRaw;
      }
      setValues(next);
      setDefaults(def);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to load message templates");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const tokenSamplesByName = useMemo(() => {
    const m: Record<string, string> = {};
    if (!payload) return m;
    for (const t of payload.tokens ?? []) m[t.name] = t.sample;
    return m;
  }, [payload]);

  const knownTokenSet = useMemo(() => new Set((payload?.tokens ?? []).map((t) => t.name)), [payload]);

  const orderedGroups = useMemo(() => {
    if (!payload) return [] as Array<{ name: string; rows: StatusMessageRow[] }>;
    const grouped = new Map<string, StatusMessageRow[]>();
    for (const row of payload.registry ?? []) {
      const arr = grouped.get(row.group) ?? [];
      arr.push(row);
      grouped.set(row.group, arr);
    }
    const orderedNames = [
      ...STATUS_MESSAGE_GROUP_ORDER.filter((n) => grouped.has(n)),
      ...Array.from(grouped.keys()).filter((n) => !STATUS_MESSAGE_GROUP_ORDER.includes(n)),
    ];
    return orderedNames.map((name) => ({ name, rows: grouped.get(name) ?? [] }));
  }, [payload]);

  const dirty = useMemo(() => {
    if (!payload) return false;
    if ((payload.separator || "·") !== separator) return true;
    if ((payload.case || "default") !== caseMode) return true;
    if ((payload.wrapper_preset || "brackets") !== wrapperPreset) return true;
    if ((payload.wrapper_open ?? "") !== wrapperOpen) return true;
    if ((payload.wrapper_close ?? "") !== wrapperClose) return true;
    for (const row of payload.registry ?? []) {
      const current = values[row.key] ?? "";
      const initialRaw = row.has_override ? row.value : row.default;
      const initial = isTitleSuffixRowKey(row.key) ? titleSuffixUiValue(row.key, initialRaw) : initialRaw;
      if (current !== initial) return true;
    }
    return false;
  }, [payload, separator, caseMode, wrapperPreset, wrapperOpen, wrapperClose, values]);

  const wrapperPair = useMemo(() => {
    return resolveWrapperPair(wrapperPreset, wrapperOpen, wrapperClose, payload?.wrapper_presets ?? []);
  }, [wrapperPreset, wrapperOpen, wrapperClose, payload]);

  const hasValidationErrors = useMemo(() => {
    if (!payload) return false;
    for (const row of payload.registry ?? []) {
      const value = values[row.key] ?? "";
      if (!value.trim()) continue;
      const result = validateStatusMessageTemplate(
        value,
        row.key,
        new Set(row.allowed_tokens ?? []),
        knownTokenSet,
        payload.max_template_length ?? 400,
      );
      if (result.error) return true;
    }
    return false;
  }, [payload, values, knownTokenSet]);

  useEffect(() => {
    props.onMetaChange?.({ dirty, hasValidationErrors });
  }, [props.onMetaChange, dirty, hasValidationErrors]);

  useEffect(() => {
    return () => {
      props.onMetaChange?.({ dirty: false, hasValidationErrors: false });
      const w = scopeFlowWaitersRef.current;
      scopeFlowWaitersRef.current = null;
      w?.reject(Object.assign(new Error("cancelled"), { code: "MESSAGES_SAVE_CANCELLED" }));
    };
  }, [props.onMetaChange]);

  function setRowValue(key: string, value: string) {
    const nextValue = isTitleSuffixRowKey(key) ? normalizeTitleSuffixTemplate(key, value) : value;
    setValues((prev) => ({ ...prev, [key]: nextValue }));
  }

  function resetRow(key: string) {
    setValues((prev) => ({ ...prev, [key]: defaults[key] ?? "" }));
  }

  const handleSave = useCallback(
    async (applyScope: ApplyScope) => {
    if (!payload) return;
    setSaving(true);
    setFeedback(null);
    try {
      const overrides: Record<string, string> = {};
      for (const row of payload.registry ?? []) {
        const raw = values[row.key] ?? "";
        const v = isTitleSuffixRowKey(row.key) ? normalizeTitleSuffixTemplate(row.key, raw) : raw;
        const defaultNorm = isTitleSuffixRowKey(row.key)
          ? titleSuffixUiValue(row.key, row.default)
          : row.default;
        if (v.trim() && v !== defaultNorm) overrides[row.key] = v;
      }
      const resp = await fetch("/api/messages/templates", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(getCsrfToken() ? { "X-CSRF-Token": getCsrfToken() as string } : {}),
        },
        credentials: "same-origin",
        body: JSON.stringify({
          separator,
          case: caseMode,
          wrapper_preset: wrapperPreset,
          wrapper_open: wrapperOpen,
          wrapper_close: wrapperClose,
          overrides,
          apply_scope: applyScope,
        }),
      });
      if (!resp.ok) {
        let detail: unknown = null;
        try {
          detail = await resp.json();
        } catch {
          /* swallow */
        }
        const errors =
          detail && typeof detail === "object" && "detail" in detail && typeof (detail as { detail?: unknown }).detail === "object"
            ? ((detail as { detail: { errors?: Record<string, string> } }).detail.errors ?? {})
            : {};
        const firstKey = Object.keys(errors)[0];
        const msg = firstKey ? `${firstKey}: ${errors[firstKey]}` : `Save failed (HTTP ${resp.status})`;
        setFeedback({ kind: "error", message: msg });
        const w = scopeFlowWaitersRef.current;
        scopeFlowWaitersRef.current = null;
        w?.reject(new Error(msg));
        return;
      }
      let savedMsg = "Status messages saved";
      if (applyScope === "now") savedMsg = "Saved · backfill queued for the current library";
      else if (applyScope === "next_full_sync") savedMsg = "Saved · backfill scheduled for the next full sync";
      else savedMsg = "Saved · only future placeholders use the new templates";
      setFeedback({ kind: "success", message: savedMsg });
      setScopeModal(null);
      await reload();
    } catch (e: unknown) {
      setFeedback({ kind: "error", message: e instanceof Error ? e.message : "Save failed" });
      const w = scopeFlowWaitersRef.current;
      scopeFlowWaitersRef.current = null;
      w?.reject(e);
    } finally {
      setSaving(false);
    }
  },
    [payload, values, separator, caseMode, wrapperPreset, wrapperOpen, wrapperClose],
  );

  const runMessagesSaveFlow = useCallback(
    async (preselectedScope?: ApplyScope) => {
      if (!payload) return;
      if (!dirty) return;
      if (hasValidationErrors) {
        throw new Error("Fix status message template validation errors before saving.");
      }
      let scope = preselectedScope;
      if (!scope) {
        setFeedback(null);
        let data: { placeholder_count?: number; pending_full_sync_backfill?: boolean };
        try {
          data = await fetchJson("/api/messages/templates/apply_estimate", { credentials: "same-origin" });
        } catch {
          data = { placeholder_count: 0, pending_full_sync_backfill: false };
        }
        scope = await new Promise<ApplyScope>((resolve, reject) => {
          scopeFlowWaitersRef.current = { resolve, reject };
          setScopeModal({
            placeholderCount: Number(data?.placeholder_count ?? 0),
            pending: !!data?.pending_full_sync_backfill,
          });
        });
      }
      await handleSave(scope);
    },
    [payload, dirty, hasValidationErrors, handleSave],
  );

  useEffect(() => {
    if (!props.registerSaveFlow) return;
    props.registerSaveFlow(runMessagesSaveFlow);
    return () => props.registerSaveFlow?.(null);
  }, [props.registerSaveFlow, runMessagesSaveFlow]);

  async function handleResetAll() {
    if (!payload) return;
    if (typeof window !== "undefined" && !window.confirm("Reset every status message to its default?")) return;
    setSaving(true);
    setFeedback(null);
    try {
      const resp = await fetch("/api/messages/templates/reset", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(getCsrfToken() ? { "X-CSRF-Token": getCsrfToken() as string } : {}),
        },
        credentials: "same-origin",
        body: JSON.stringify({ all: true }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      setFeedback({ kind: "success", message: "All status messages reset to defaults" });
      await reload();
    } catch (e: unknown) {
      setFeedback({ kind: "error", message: e instanceof Error ? e.message : "Reset failed" });
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center h-48">
        <div className="flex items-center gap-3 text-slate-400">
          <div className="w-2 h-2 rounded-full animate-pulse" style={{ backgroundColor: accent.hex }} />
          <span className="text-[16px] font-headline uppercase tracking-widest">Loading messages…</span>
        </div>
      </div>
    );
  }

  if (error || !payload) {
    return (
      <div className="px-6 py-5 text-[14px] text-red-300">{error || "Failed to load message templates."}</div>
    );
  }

  const scopeUpper = String(props.statusUpdatesScope ?? "").toUpperCase();
  const panelInner = (
    <div className={props.embedded ? "min-h-[40vh] space-y-6" : "min-h-[40vh] px-6 py-5 space-y-6"}>
      <LineRequestLivePreview
        movieSynopsisTemplate={values["line.request.movie"] ?? ""}
        tvSynopsisTemplate={values["line.request.tv"] ?? ""}
        projectionDraft={props.projectionDraft}
        brand={props.brand}
        themeMode={props.themeMode}
      />
      {/* Top toolbar: separator + case + wrapper + status + reset (one row, wraps on narrow viewports) */}
      <div className={`${UI_SECTION_FRAME_CLASS} space-y-3 p-4`}>
        <p className={SETTINGS_DENSITY_LEGEND_CLASS}>Message templates</p>
        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
            <div className="flex flex-col gap-1">
              <label className="text-[12px] font-headline uppercase tracking-wider text-slate-400">Separator</label>
              <div className="flex items-center gap-2">
                <BrandSelect
                  className="min-w-0 max-w-[13rem] shrink-0"
                  ariaLabel="Separator preset"
                  value={payload.separator_presets.some((p) => p.value === separator) ? separator : "__custom__"}
                  onChange={(v) => {
                    if (v === "__custom__") return;
                    setSeparator(v);
                  }}
                  options={[
                    ...payload.separator_presets.map((p) => ({ value: p.value, label: p.label })),
                    { value: "__custom__", label: "Custom…" },
                  ]}
                />
                <input
                  className={`w-24 shrink-0 rounded-lg border border-[#424753]/40 bg-[#0f1419] px-3 py-2 font-mono text-[15px] text-slate-200 outline-none ${getBrandFocusClass(props.brand, props.themeMode)}`}
                  value={separator}
                  onChange={(e) => setSeparator(e.target.value)}
                  maxLength={6}
                  title="Custom separator character"
                />
              </div>
            </div>
            <div className="flex flex-col gap-1">
              <label className="text-[12px] font-headline uppercase tracking-wider text-slate-400">Default Case</label>
              <BrandSelect
                className="min-w-0 max-w-[13rem] shrink-0"
                ariaLabel="Default case for rendered messages"
                value={caseMode}
                onChange={setCaseMode}
                options={payload.case_options.map((opt) => ({ value: opt.value, label: opt.label }))}
              />
            </div>
            <div className="flex flex-col gap-1">
              <label className="text-[12px] font-headline uppercase tracking-wider text-slate-400">Wrapper</label>
              <div className="flex flex-wrap items-center gap-2">
                <BrandSelect
                  className="min-w-0 max-w-[13rem] shrink-0"
                  ariaLabel="Status bracket wrapper preset"
                  value={wrapperPreset}
                  onChange={setWrapperPreset}
                  options={(payload.wrapper_presets ?? []).map((p) => ({ value: p.value, label: p.label }))}
                />
                {wrapperPreset === "custom" && (
                  <>
                    <input
                      className={`w-16 rounded-lg border border-[#424753]/40 bg-[#0f1419] px-3 py-2 font-mono text-[15px] text-slate-200 outline-none ${getBrandFocusClass(props.brand, props.themeMode)}`}
                      value={wrapperOpen}
                      onChange={(e) => setWrapperOpen(e.target.value)}
                      maxLength={8}
                      placeholder="open"
                      title="Custom open text"
                    />
                    <input
                      className={`w-16 rounded-lg border border-[#424753]/40 bg-[#0f1419] px-3 py-2 font-mono text-[15px] text-slate-200 outline-none ${getBrandFocusClass(props.brand, props.themeMode)}`}
                      value={wrapperClose}
                      onChange={(e) => setWrapperClose(e.target.value)}
                      maxLength={8}
                      placeholder="close"
                      title="Custom close text"
                    />
                  </>
                )}
              </div>
            </div>
            {payload.pending_full_sync_backfill && (
              <span className="flex shrink-0 items-center gap-1.5 whitespace-nowrap text-[13px] font-headline uppercase tracking-wider text-amber-300" title="Earlier save chose Next full sync; the backfill runs at the next full sync.">
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>schedule</span>
                Backfill pending
              </span>
            )}
            {feedback && (
              <span className={`max-w-[14rem] shrink text-[14px] font-headline uppercase tracking-wider sm:max-w-xs ${feedback.kind === "success" ? "text-green-400" : "text-red-400"}`}>
                {feedback.message}
              </span>
            )}
            <button
              type="button"
              onClick={handleResetAll}
              disabled={saving}
              className="shrink-0 whitespace-nowrap text-[13px] font-headline uppercase tracking-wider text-slate-400 underline-offset-2 hover:text-slate-200 hover:underline disabled:opacity-50"
            >
              Reset all to defaults
            </button>
        </div>
        <p className="mt-2 font-mono text-[11px] text-slate-500">
          Preview: {wrapperPair.open || ""}REQUEST{wrapperPair.close || ""}
        </p>
        <p className="ui-field-description mt-3">
          Customize the lines Placeholdarr writes into NFOs / projects to your media player. Use <span className="font-semibold">Save Settings</span> at the top of this page to persist templates and choose backfill timing. Each row is the inner text; the global <span className="font-mono">Wrapper</span> applies <span className="font-mono">{wrapperPair.open || "·"}{wrapperPair.close || "·"}</span> around it. Missing tokens auto-collapse so optional metadata is safe to include. Click a row's <span className="font-mono">{`{ }`}</span> button to browse tokens.
        </p>
      </div>

      {orderedGroups.map((group) => {
        const collapsed = !!collapsedGroups[group.name];
        // Order rows: stable, plus sub-grouping by `subgroup` if present.
        const groupedBySubgroup = new Map<string, StatusMessageRow[]>();
        for (const row of group.rows) {
          const sub = row.subgroup || "";
          const list = groupedBySubgroup.get(sub) ?? [];
          list.push(row);
          groupedBySubgroup.set(sub, list);
        }
        return (
          <div key={group.name} className={`${UI_SECTION_FRAME_CLASS} overflow-hidden`}>
            <button
              type="button"
              className="w-full flex items-center justify-between px-4 py-3 border-b border-[#424753]/30 text-left"
              onClick={() => setCollapsedGroups((p) => ({ ...p, [group.name]: !p[group.name] }))}
            >
              <h3 className={SETTINGS_DENSITY_LEGEND_CLASS}>{group.name}</h3>
              <span className="material-symbols-outlined text-slate-400" style={{ fontSize: 18 }}>
                {collapsed ? "expand_more" : "expand_less"}
              </span>
            </button>
            {!collapsed && (
              <div className="divide-y divide-[#424753]/20">
                {Array.from(groupedBySubgroup.entries()).map(([sub, rows]) => (
                  <div key={sub || "_"} className="px-4 py-4 space-y-4">
                    {sub && <h4 className="text-[13px] font-headline uppercase tracking-wider text-slate-400">{sub}</h4>}
                    {rows.map((row) => {
                      const value = values[row.key] ?? "";
                      const isOverride = isTitleSuffixRowKey(row.key)
                        ? value !== titleSuffixUiValue(row.key, row.default)
                        : value !== row.default;
                      const sampleCtx: Record<string, string> = {};
                      for (const t of row.allowed_tokens ?? []) {
                        if (t in tokenSamplesByName) sampleCtx[t] = tokenSamplesByName[t];
                      }
                      const validation = validateStatusMessageTemplate(
                        value,
                        row.key,
                        new Set(row.allowed_tokens ?? []),
                        knownTokenSet,
                        payload.max_template_length ?? 400,
                      );
                      const innerPreview = validation.error
                        ? ""
                        : isTitleSuffixRowKey(row.key)
                          ? (value || row.default)
                          : clientRenderStatusMessage(value || row.default, sampleCtx, separator, caseMode, tokenSamplesByName);
                      // Rows whose final Plex/NFO line is wrapped by the global preset show the wrapped form here too.
                      const isWrappedSituation =
                        row.key.startsWith("line.request") ||
                        row.key.startsWith("queue.") ||
                        row.key.startsWith("calendar.") ||
                        row.key.startsWith("import_grace.");
                      const wrappedPreview = innerPreview && isWrappedSituation
                        ? `${wrapperPair.open}${innerPreview}${wrapperPair.close}`
                        : innerPreview;
                      const preview = isTitleSuffixRowKey(row.key)
                        ? `${titleSuffixPreviewBase(row.key)}${innerPreview || ""}`
                        : wrappedPreview;
                      const rowMuted = scopeUpper === "REQUEST" && !!row.muted_under_request_scope;
                      return (
                        <div
                          key={row.key}
                          className={`space-y-2 ${rowMuted ? "opacity-40" : ""}`}
                          title={rowMuted ? "Not used while placeholder status updates are limited to REQUEST." : undefined}
                        >
                          <div className="flex items-baseline gap-2 flex-wrap">
                            <label className="text-[15px] font-semibold text-slate-100">{row.label}</label>
                            {isOverride && (
                              <span className="px-1.5 py-0.5 rounded text-[11px] font-bold font-headline uppercase" style={{ backgroundColor: alphaColor(accent.hex, 0.25), color: accent.text }}>
                                Customized
                              </span>
                            )}
                            <span title={row.tooltip} className="material-symbols-outlined text-slate-500 cursor-help" style={{ fontSize: 16 }}>info</span>
                            <span className="ml-auto font-mono text-[12px] text-slate-500">{row.key}</span>
                          </div>
                          <div className="flex gap-2">
                            {isTitleSuffixRowKey(row.key) ? (
                              <div className="flex-1 flex items-center bg-[#0f1419] border border-[#424753]/40 rounded-lg px-3 py-2 gap-2">
                                <span className="text-[13px] font-mono text-slate-400 whitespace-nowrap">
                                  {titleSuffixHardPrefix(row.key)}
                                </span>
                                <input
                                  className={`flex-1 bg-transparent border-0 px-0 py-0 text-[15px] text-slate-200 placeholder-slate-600 outline-none transition-colors ${getBrandFocusClass(props.brand, props.themeMode)}`}
                                  value={value}
                                  maxLength={payload.max_template_length ?? 400}
                                  placeholder={row.default}
                                  onChange={(e) => setRowValue(row.key, e.target.value)}
                                />
                              </div>
                            ) : (
                              <input
                                className={`flex-1 bg-[#0f1419] border border-[#424753]/40 rounded-lg px-3 py-2 text-[15px] text-slate-200 placeholder-slate-600 outline-none transition-colors ${getBrandFocusClass(props.brand, props.themeMode)}`}
                                value={value}
                                maxLength={payload.max_template_length ?? 400}
                                placeholder={row.default}
                                onChange={(e) => setRowValue(row.key, e.target.value)}
                              />
                            )}
                            {(row.allowed_tokens?.length ?? 0) > 0 && (
                              <button
                                type="button"
                                onClick={() => setTokenModal({ rowKey: row.key })}
                                className="px-3 py-2 bg-[#252e3a] hover:bg-[#30353b] border border-[#424753]/40 rounded-lg text-[14px] text-slate-300 font-mono transition-colors"
                                title="Insert a token"
                              >
                                {`{ }`}
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => resetRow(row.key)}
                              disabled={!isOverride}
                              className="px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-slate-400 hover:text-slate-200 disabled:opacity-30 disabled:cursor-not-allowed"
                              title="Reset to default"
                            >
                              Reset
                            </button>
                          </div>
                          <div className="flex items-center gap-2 text-[13px]">
                            <span className="text-slate-500 font-headline uppercase tracking-wider">Preview:</span>
                            <span className="text-slate-200 font-mono">{preview || "—"}</span>
                          </div>
                          {validation.error && (
                            <p className="text-[12px] text-red-400 flex items-center gap-1.5">
                              <span className="material-symbols-outlined" style={{ fontSize: 14 }}>error</span>
                              {validation.error}
                            </p>
                          )}
                          {!validation.error && validation.warnings.length > 0 && value.trim() && (
                            <p className="text-[12px] text-amber-300 flex items-center gap-1.5">
                              <span className="material-symbols-outlined" style={{ fontSize: 14 }}>warning</span>
                              {validation.warnings[0]}
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ))}
              </div>
            )}
          </div>
        );
      })}

      {tokenModal && (
        <StatusMessagesTokenModal
          payload={payload}
          rowKey={tokenModal.rowKey}
          currentValue={values[tokenModal.rowKey] ?? ""}
          separator={separator}
          caseMode={caseMode}
          tokenSamplesByName={tokenSamplesByName}
          onClose={() => setTokenModal(null)}
          onChangeValue={(v) => setRowValue(tokenModal.rowKey, v)}
          onChangeSeparator={setSeparator}
          onChangeCase={setCaseMode}
          brand={props.brand}
          themeMode={props.themeMode}
        />
      )}

      {scopeModal && (
        <NfoBackfillApplyScopeModal
          placeholderCount={scopeModal.placeholderCount}
          alreadyPending={scopeModal.pending}
          saving={saving}
          onCancel={() => {
            setScopeModal(null);
            const w = scopeFlowWaitersRef.current;
            scopeFlowWaitersRef.current = null;
            w?.reject(Object.assign(new Error("cancelled"), { code: "MESSAGES_SAVE_CANCELLED" }));
          }}
          onConfirm={(scope) => {
            setScopeModal(null);
            const w = scopeFlowWaitersRef.current;
            scopeFlowWaitersRef.current = null;
            w?.resolve(scope);
          }}
          brand={props.brand}
          themeMode={props.themeMode}
        />
      )}
    </div>
  );

  if (props.embedded) {
    return (
      <div className="mt-2 space-y-3 rounded-lg border border-[#424753]/50 bg-[#0b111b]/60 px-0 pb-2 pt-3">
        <p className="px-4 text-[14px] font-headline uppercase tracking-wider text-slate-200">
          Advanced: message templates
        </p>
        {panelInner}
      </div>
    );
  }

  return panelInner;
}

function NfoBackfillApplyScopeModal(props: {
  placeholderCount: number;
  alreadyPending: boolean;
  saving: boolean;
  title?: string;
  description?: string;
  /** TV density apply: count (and copy) exclude movies. */
  countMedia?: "tv";
  onCancel: () => void;
  onConfirm: (scope: ApplyScope) => void;
  brand: Brand;
  themeMode: ThemeMode;
}) {
  const accent = getBrandAccent(props.brand, props.themeMode);
  const [scope, setScope] = useState<ApplyScope>("next_full_sync");
  const count = props.placeholderCount;
  const entity = props.countMedia === "tv" ? "TV placeholder" : "placeholder";
  const countLabel = count === 1 ? `1 ${entity}` : `${count.toLocaleString()} ${entity}s`;
  const options: Array<{ value: ApplyScope; title: string; body: string }> = [
    {
      value: "now",
      title: "Apply now",
      body: `Apply these changes to ${countLabel} immediately. Best when the library is small or you want to see updates right away.`,
    },
    {
      value: "next_full_sync",
      title: "Next full sync (recommended)",
      body: props.alreadyPending
        ? "Already queued. Saving here will keep the next full sync as the apply point."
        : "Defer applying these changes to the next scheduled or manual full sync. Spreads media-server load and avoids a sudden refresh storm.",
    },
  ];
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !props.saving) props.onCancel();
      }}
    >
      <div className={`w-full max-w-xl ${UI_SECTION_FRAME_CLASS} bg-[#171c22] flex flex-col overflow-hidden`}>
        <div className="px-5 py-4 border-b border-[#424753]/30">
          <h3 className="text-[18px] font-bold text-white font-headline">
            {props.title ?? "Apply template changes"}
          </h3>
          <p className="ui-field-description mt-1">
            {props.description ??
              "Choose when these updates should affect existing placeholders. New placeholders always use the saved settings."}
          </p>
        </div>
        <div className="px-5 py-4 space-y-3">
          {options.map((opt) => {
            const selected = scope === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                onClick={() => setScope(opt.value)}
                className={`w-full text-left px-4 py-3 rounded-lg border transition-colors ${
                  selected ? "" : "border-[#424753]/40 hover:border-[#5b6473]/60"
                }`}
                style={selected ? { borderColor: accent.hex, backgroundColor: alphaColor(accent.hex, 0.08) } : undefined}
              >
                <div className="flex items-center gap-2">
                  <span
                    className="w-3 h-3 rounded-full inline-block"
                    style={{ backgroundColor: selected ? accent.hex : "#3b424d" }}
                  />
                  <span className="text-[15px] font-semibold text-slate-100">{opt.title}</span>
                </div>
                <p className="text-[13px] text-slate-400 mt-1">{opt.body}</p>
              </button>
            );
          })}
        </div>
        <div className="px-5 py-3 border-t border-[#424753]/30 flex items-center justify-between gap-3">
          <p className="text-[12px] text-slate-500">
            Large libraries may take a while to finish backfill and media-server refresh.
          </p>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={props.onCancel}
              disabled={props.saving}
              className="text-[14px] font-headline uppercase tracking-wider text-slate-400 hover:text-slate-200 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => props.onConfirm(scope)}
              disabled={props.saving}
              className={`flex items-center gap-2 px-4 py-2 ${FG_ON_ACCENT_TEXT_CLASS} text-[14px] font-headline uppercase tracking-wider rounded-lg disabled:opacity-50`}
              style={accentFilledStyle(accent.hex)}
            >
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>save</span>
              {props.saving ? "Saving…" : "Save"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

const STATUS_MESSAGE_TOKEN_GROUP_ORDER = [
  "General",
  "Status",
  "Calendar",
  "Queue",
  "Import Grace",
  "Media",
  "Movie",
  "TV",
];

const STATUS_MESSAGE_TOKEN_SUBGROUP_ORDER: Record<string, string[]> = {
  TV: ["Series", "Season", "Episode"],
};

function StatusMessagesTokenModal(props: {
  payload: StatusMessagePayload;
  rowKey: string;
  currentValue: string;
  separator: string;
  caseMode: string;
  tokenSamplesByName: Record<string, string>;
  onClose: () => void;
  onChangeValue: (next: string) => void;
  onChangeSeparator: (next: string) => void;
  onChangeCase: (next: string) => void;
  brand: Brand;
  themeMode: ThemeMode;
}) {
  const accent = getBrandAccent(props.brand, props.themeMode);
  const row = (props.payload.registry ?? []).find((r) => r.key === props.rowKey);
  const [draft, setDraft] = useState(props.currentValue);
  const [pendingDateToken, setPendingDateToken] = useState<string | null>(null);
  const editorRef = useRef<HTMLInputElement | null>(null);
  const cursorRef = useRef<number>(props.currentValue.length);

  useEffect(() => {
    setDraft(props.currentValue);
    cursorRef.current = props.currentValue.length;
    setPendingDateToken(null);
  }, [props.currentValue, props.rowKey]);

  if (!row) return null;

  const allowed = new Set(row.allowed_tokens ?? []);
  const groupedTokens = new Map<string, StatusMessageTokenSpec[]>();
  for (const token of props.payload.tokens ?? []) {
    const arr = groupedTokens.get(token.group) ?? [];
    arr.push(token);
    groupedTokens.set(token.group, arr);
  }
  const orderedTokenGroups = [
    ...STATUS_MESSAGE_TOKEN_GROUP_ORDER.filter((g) => groupedTokens.has(g)),
    ...Array.from(groupedTokens.keys()).filter((g) => !STATUS_MESSAGE_TOKEN_GROUP_ORDER.includes(g)),
  ];

  const sampleCtx: Record<string, string> = {};
  for (const t of row.allowed_tokens ?? []) {
    if (t in props.tokenSamplesByName) sampleCtx[t] = props.tokenSamplesByName[t];
  }
  const knownTokens = new Set((props.payload.tokens ?? []).map((t) => t.name));
  const validation = validateStatusMessageTemplate(
    draft,
    row.key,
    new Set(row.allowed_tokens ?? []),
    knownTokens,
    props.payload.max_template_length ?? 400,
  );
  const preview = validation.error
    ? ""
    : clientRenderStatusMessage(draft || row.default, sampleCtx, props.separator, props.caseMode, props.tokenSamplesByName);

  function insert(placeholder: string) {
    const cursor = cursorRef.current;
    const next = draft.slice(0, cursor) + placeholder + draft.slice(cursor);
    setDraft(next);
    cursorRef.current = cursor + placeholder.length;
    requestAnimationFrame(() => {
      const el = editorRef.current;
      if (el) {
        el.focus();
        el.setSelectionRange(cursorRef.current, cursorRef.current);
      }
    });
  }

  function insertToken(token: StatusMessageTokenSpec) {
    if (STATUS_AND_LAYOUT_DATE_TOKENS.has(token.name)) {
      setPendingDateToken(token.name);
      return;
    }
    insert(token.placeholder || `{${token.name}}`);
  }

  function applyDateFormat(formatId: string) {
    if (!pendingDateToken) return;
    const fmt = normalizeDateFormat(formatId);
    insert(`{${pendingDateToken}:${fmt}}`);
    setPendingDateToken(null);
  }

  function commitAndClose() {
    props.onChangeValue(draft);
    props.onClose();
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) commitAndClose();
      }}
    >
      <div className={`w-full max-w-3xl ${UI_SECTION_FRAME_CLASS} bg-[#171c22] max-h-[85vh] flex flex-col overflow-hidden`}>
        <div className="flex items-center justify-between px-5 py-4 border-b border-[#424753]/30">
          <div>
            <h3 className="text-[18px] font-bold text-white font-headline">Status Message Tokens</h3>
            <p className="ui-field-description mt-1">Editing <span className="text-slate-300">{row.label}</span> · <span className="font-mono text-[12px] text-slate-500">{row.key}</span></p>
          </div>
          <button type="button" onClick={commitAndClose} className="text-slate-400 hover:text-slate-100">
            <span className="material-symbols-outlined" style={{ fontSize: 22 }}>close</span>
          </button>
        </div>

        {/* Top controls: separator + case (mirrors section header) */}
        <div className="flex flex-wrap items-end gap-4 px-5 py-3 border-b border-[#424753]/30">
          <div>
            <label className="block text-[12px] font-headline uppercase tracking-wider text-slate-400 mb-1">Separator</label>
            <input
              className={`w-24 bg-[#0f1419] border border-[#424753]/40 rounded-lg px-3 py-2 text-[14px] text-slate-200 outline-none font-mono ${getBrandFocusClass(props.brand, props.themeMode)}`}
              value={props.separator}
              onChange={(e) => props.onChangeSeparator(e.target.value)}
              maxLength={6}
            />
          </div>
          <div>
            <label className="block text-[12px] font-headline uppercase tracking-wider text-slate-400 mb-1">Default Case</label>
            <BrandSelect
              size="sm"
              ariaLabel="Default Case"
              value={props.caseMode}
              onChange={props.onChangeCase}
              options={props.payload.case_options.map((opt) => ({ value: opt.value, label: opt.label }))}
            />
          </div>
        </div>

        {/* Token grid */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {orderedTokenGroups.map((groupName) => {
            const tokens = groupedTokens.get(groupName) ?? [];
            const bySubgroup = new Map<string, StatusMessageTokenSpec[]>();
            let hasSubgroups = false;
            for (const token of tokens) {
              const sub = String(token.subgroup || "").trim();
              if (sub) hasSubgroups = true;
              const key = sub || "";
              const arr = bySubgroup.get(key) ?? [];
              arr.push(token);
              bySubgroup.set(key, arr);
            }
            const preferredSubs = STATUS_MESSAGE_TOKEN_SUBGROUP_ORDER[groupName] ?? [];
            const orderedSubs = hasSubgroups
              ? [
                  ...preferredSubs.filter((s) => bySubgroup.has(s)),
                  ...Array.from(bySubgroup.keys()).filter((s) => s && !preferredSubs.includes(s)),
                  ...(bySubgroup.has("") ? [""] : []),
                ]
              : [""];

            const renderTokenChip = (token: StatusMessageTokenSpec) => {
              const isAllowed = allowed.has(token.name);
              const isDate = STATUS_AND_LAYOUT_DATE_TOKENS.has(token.name);
              const tooltip = isAllowed
                ? isDate
                  ? `${token.description}\n\nOpens a date format picker.`
                  : token.description
                : `${token.description}\n\nNot available for this message.`;
              return (
                <button
                  key={token.name}
                  type="button"
                  title={tooltip}
                  disabled={!isAllowed}
                  onClick={() => isAllowed && insertToken(token)}
                  className={`flex flex-col items-start gap-0.5 rounded-lg border px-3 py-1.5 text-left transition-colors ${
                    isAllowed
                      ? "border-[#424753]/60 bg-[#1e2430] hover:bg-[#252e3a] text-slate-100"
                      : "border-[#424753]/30 bg-transparent text-slate-600 cursor-not-allowed"
                  }`}
                >
                  <span className="font-mono text-[13px]">{token.placeholder}</span>
                  <span className="text-[11px] text-slate-500">{token.label} · {token.sample}</span>
                </button>
              );
            };

            return (
              <div key={groupName}>
                <h4 className="text-[12px] font-headline uppercase tracking-widest text-slate-400 mb-2">{groupName}</h4>
                {hasSubgroups ? (
                  <div className="space-y-3">
                    {orderedSubs.map((sub) => {
                      const subTokens = bySubgroup.get(sub) ?? [];
                      if (!subTokens.length) return null;
                      return (
                        <div key={sub || "_"}>
                          {sub ? (
                            <h5 className="mb-1.5 text-[11px] font-headline uppercase tracking-wider text-slate-500">
                              {sub}
                            </h5>
                          ) : null}
                          <div className="flex flex-wrap gap-2">{subTokens.map(renderTokenChip)}</div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="flex flex-wrap gap-2">{tokens.map(renderTokenChip)}</div>
                )}
              </div>
            );
          })}
        </div>

        {/* Footer: editable value + preview */}
        <div className="px-5 py-4 border-t border-[#424753]/30 space-y-2">
          <label className="block text-[12px] font-headline uppercase tracking-wider text-slate-400 mb-1">Template</label>
          <input
            ref={editorRef}
            className={`w-full bg-[#0f1419] border border-[#424753]/40 rounded-lg px-3 py-2 text-[15px] text-slate-200 outline-none font-mono ${getBrandFocusClass(props.brand, props.themeMode)}`}
            value={draft}
            placeholder={row.default}
            maxLength={props.payload.max_template_length ?? 400}
            onChange={(e) => {
              setDraft(e.target.value);
              cursorRef.current = e.target.selectionStart ?? e.target.value.length;
            }}
            onKeyUp={(e) => {
              cursorRef.current = e.currentTarget.selectionStart ?? e.currentTarget.value.length;
            }}
            onClick={(e) => {
              cursorRef.current = e.currentTarget.selectionStart ?? e.currentTarget.value.length;
            }}
          />
          <div className="flex items-center gap-2 text-[13px]">
            <span className="text-slate-500 font-headline uppercase tracking-wider">Preview:</span>
            <span className="text-slate-200 font-mono">{preview || "—"}</span>
          </div>
          {validation.error && (
            <p className="text-[12px] text-red-400 flex items-center gap-1.5">
              <span className="material-symbols-outlined" style={{ fontSize: 14 }}>error</span>
              {validation.error}
            </p>
          )}
          {!validation.error && validation.warnings.length > 0 && draft.trim() && (
            <p className="text-[12px] text-amber-300 flex items-center gap-1.5">
              <span className="material-symbols-outlined" style={{ fontSize: 14 }}>warning</span>
              {validation.warnings[0]}
            </p>
          )}
          <div className="flex justify-end gap-3 pt-2">
            <button
              type="button"
              className="text-[14px] font-headline uppercase tracking-wider text-slate-400 hover:text-slate-200"
              onClick={() => {
                setDraft(row.default);
                cursorRef.current = row.default.length;
              }}
            >
              Reset to default
            </button>
            <button
              type="button"
              onClick={commitAndClose}
              className={`px-4 py-2 ${FG_ON_ACCENT_TEXT_CLASS} text-[14px] font-headline uppercase tracking-wider rounded-lg`}
              style={accentFilledStyle(accent.hex)}
            >
              Done
            </button>
          </div>
        </div>
      </div>

      {pendingDateToken ? (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) setPendingDateToken(null);
          }}
        >
          <div className="w-full max-w-md rounded-2xl border border-[#424753]/40 bg-[#171c22] overflow-hidden">
            <div className="px-5 py-4 border-b border-[#424753]/30">
              <h3 className="text-[18px] font-bold text-white font-headline">Date format</h3>
              <p className="ui-field-description mt-1">
                Choose a format for{" "}
                <span className="font-mono text-slate-300">{`{${pendingDateToken}}`}</span>. It will be inserted as{" "}
                <span className="font-mono text-slate-300">{`{${pendingDateToken}:format}`}</span>.
              </p>
            </div>
            <div className="px-5 py-4 space-y-2">
              {DATE_FORMAT_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => applyDateFormat(opt.id)}
                  className="flex w-full items-center justify-between gap-3 rounded-lg border border-[#424753]/55 px-3 py-2.5 text-left hover:border-[#424753] hover:bg-white/[0.03]"
                >
                  <span className="text-[13px] font-headline uppercase tracking-wider text-slate-200">
                    {opt.label}
                  </span>
                  <span className="font-mono text-[12px] text-slate-400">{opt.example}</span>
                </button>
              ))}
            </div>
            <div className="px-5 py-3 border-t border-[#424753]/30 flex justify-end">
              <button
                type="button"
                onClick={() => setPendingDateToken(null)}
                className="text-[14px] font-headline uppercase tracking-wider text-slate-400 hover:text-slate-200"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

const ONBOARDING_MEDIA_CARDS = [
  {
    id: "plex" as const,
    title: "Plex",
    enabledKey: "ENABLE_PLEX",
    note: "Requires Tautulli or Tracearr.",
    keys: ["PLEX_URL", "PLEX_TOKEN", "TAUTULLI_INSTANCE_KEY"],
    notifierKey: "PLEX_PLAYBACK_NOTIFIER",
    nativeNotifier: "tautulli" as const,
  },
  {
    id: "jellyfin" as const,
    title: "Jellyfin",
    enabledKey: "ENABLE_JELLYFIN",
    keys: ["JELLYFIN_URL", "JELLYFIN_TOKEN", "JELLYFIN_INSTANCE_KEY"],
    notifierKey: "JELLYFIN_PLAYBACK_NOTIFIER",
    nativeNotifier: "native" as const,
  },
  {
    id: "emby" as const,
    title: "Emby",
    enabledKey: "ENABLE_EMBY",
    keys: ["EMBY_URL", "EMBY_TOKEN", "EMBY_INSTANCE_KEY"],
    notifierKey: "EMBY_PLAYBACK_NOTIFIER",
    nativeNotifier: "native" as const,
  },
];

/** Logo tile fill — solid studio navy (sidebar brand strip / dark chrome wells). */
const INTEGRATION_LOGO_WELL_BG = "#1e2430";

const ONBOARDING_MEDIA_VISUAL: Record<
  (typeof ONBOARDING_MEDIA_CARDS)[number]["id"],
  { iconSrc: string; well: CSSProperties }
> = {
  /** Icon wells: solid navy + service-colored ring (light and dark). */
  plex: {
    iconSrc: plexIcon,
    well: {
      backgroundColor: INTEGRATION_LOGO_WELL_BG,
      border: "2px solid rgba(251, 191, 36, 0.75)",
      boxShadow: "inset 0 1px 0 rgba(255,255,255,0.06)",
    },
  },
  jellyfin: {
    iconSrc: jellyfinIcon,
    well: {
      backgroundColor: INTEGRATION_LOGO_WELL_BG,
      border: "2px solid rgba(34, 211, 238, 0.8)",
      boxShadow: "inset 0 1px 0 rgba(255,255,255,0.06)",
    },
  },
  emby: {
    iconSrc: embyIcon,
    well: {
      backgroundColor: INTEGRATION_LOGO_WELL_BG,
      border: "2px solid rgba(74, 222, 128, 0.78)",
      boxShadow: "inset 0 1px 0 rgba(255,255,255,0.06)",
    },
  },
};

const ONBOARDING_ARR_VISUAL: Record<"radarr" | "sonarr", { iconSrc: string; well: CSSProperties }> = {
  radarr: {
    iconSrc: radarrIcon,
    well: {
      backgroundColor: INTEGRATION_LOGO_WELL_BG,
      border: "2px solid rgba(250, 204, 21, 0.78)",
      boxShadow: "inset 0 1px 0 rgba(255,255,255,0.06)",
    },
  },
  sonarr: {
    iconSrc: sonarrIcon,
    well: {
      backgroundColor: INTEGRATION_LOGO_WELL_BG,
      border: "2px solid rgba(56, 189, 248, 0.8)",
      boxShadow: "inset 0 1px 0 rgba(255,255,255,0.06)",
    },
  },
};

const TAUTULLI_WEBHOOK_PAYLOAD_TEMPLATE = `{
    "event": "playback.start",
    "media": {
        "type": "{media_type}",
        "title": "{title}",
        "show_name": "{show_name}",
        "episode_name": "{episode_name}",
        "season_num": "{season_num}",
        "episode_num": "{episode_num}",
        "year": "{year}",
        "ids": {
            "plex": "{rating_key}",
            "tmdb": "{themoviedb_id}",
            "tvdb": "{thetvdb_id}",
            "imdb": "{imdb_id}"
        },
        "file_info": {
            "path": "{file}"
        }
    }
}`;

const JELLYFIN_WEBHOOK_PAYLOAD_TEMPLATE = `{
  "event": "playback.start",
  "ItemId": "{{ItemId}}",
  "UserId": "{{UserId}}",
  "Name": "{{Name}}",
  "ItemType": "{{ItemType}}",
  "SeriesName": "{{SeriesName}}",
  "SeasonNumber": "{{SeasonNumber}}",
  "EpisodeNumber": "{{EpisodeNumber}}",
  "Provider_tmdb": "{{Provider_tmdb}}",
  "Provider_tvdb": "{{Provider_tvdb}}",
  "Provider_imdb": "{{Provider_imdb}}",
  "Year": "{{Year}}",
  "NotificationType": "{{NotificationType}}"
}`;

type PlaybackWebhookServiceId = "tautulli" | "jellyfin" | "emby" | "tracearr";
type MediaCardId = (typeof ONBOARDING_MEDIA_CARDS)[number]["id"];

function mediaCardPlaybackWebhookConfig(cardId: MediaCardId): {
  serviceId: Exclude<PlaybackWebhookServiceId, "tracearr">;
  instanceKeyField: string;
  defaultKey: string;
  notifierKey: string;
  nativeNotifier: string;
} | null {
  if (cardId === "plex") {
    return {
      serviceId: "tautulli",
      instanceKeyField: "TAUTULLI_INSTANCE_KEY",
      defaultKey: "tautulli",
      notifierKey: "PLEX_PLAYBACK_NOTIFIER",
      nativeNotifier: "tautulli",
    };
  }
  if (cardId === "jellyfin") {
    return {
      serviceId: "jellyfin",
      instanceKeyField: "JELLYFIN_INSTANCE_KEY",
      defaultKey: "jellyfin",
      notifierKey: "JELLYFIN_PLAYBACK_NOTIFIER",
      nativeNotifier: "native",
    };
  }
  if (cardId === "emby") {
    return {
      serviceId: "emby",
      instanceKeyField: "EMBY_INSTANCE_KEY",
      defaultKey: "emby",
      notifierKey: "EMBY_PLAYBACK_NOTIFIER",
      nativeNotifier: "native",
    };
  }
  return null;
}

function mediaCardPlaybackNotifierValue(cardId: MediaCardId, values: FieldValueMap): "native" | "tautulli" | "tracearr" {
  const cfg = mediaCardPlaybackWebhookConfig(cardId);
  if (!cfg) return "native";
  const raw = String(values[cfg.notifierKey] ?? "").trim().toLowerCase();
  if (raw === "tracearr") return "tracearr";
  if (cardId === "plex") return "tautulli";
  return "native";
}

function mediaCardPlaybackNotifierLabel(cardId: MediaCardId, values: FieldValueMap): string {
  const notifier = mediaCardPlaybackNotifierValue(cardId, values);
  if (notifier === "tracearr") return "Tracearr";
  if (cardId === "plex") return "Tautulli";
  if (cardId === "jellyfin") return "Jellyfin webhook";
  return "Emby webhook";
}

function playersWithSavedTracearrNotifier(values: FieldValueMap): (typeof ONBOARDING_MEDIA_CARDS)[number][] {
  return ONBOARDING_MEDIA_CARDS.filter((card) => {
    if (!mediaCardHasStoredConnection(card, values)) return false;
    return mediaCardPlaybackNotifierValue(card.id, values) === "tracearr";
  });
}

function anyPlayerHasSavedTracearrNotifier(values: FieldValueMap): boolean {
  return playersWithSavedTracearrNotifier(values).length > 0;
}

function collectWebhookDestinations(values: FieldValueMap): { id: string; label: string; url: string }[] {
  const origin = resolveWebhookDisplayOrigin(values);
  const apiKey = resolveWebhookApiKey(values);
  const rows: { id: string; label: string; url: string }[] = [];
  for (const inst of parseArrInstancesFromValues(values)) {
    if (!String(inst.url || "").trim()) continue;
    const urls = buildArrInstanceWebhookUrls(origin, inst.instance_id, inst.instance_key, apiKey);
    const typeLabel = inst.arr_type === "sonarr" ? "Sonarr" : "Radarr";
    rows.push({
      id: `arr-${inst.instance_id || inst.id}`,
      label: `${typeLabel} · ${inst.label || inst.instance_key}`,
      url: urls.primary,
    });
  }
  let tracearrListed = false;
  for (const card of ONBOARDING_MEDIA_CARDS) {
    const cfg = mediaCardPlaybackWebhookConfig(card.id);
    if (!cfg || !mediaCardHasStoredConnection(card, values)) continue;
    if (!Boolean(values[card.enabledKey])) continue;
    const notifier = mediaCardPlaybackNotifierValue(card.id, values);
    if (notifier === "tracearr") {
      if (tracearrListed) continue;
      tracearrListed = true;
      rows.push({
        id: "pb-tracearr",
        label: "Tracearr",
        url: appendWebhookApiKey(`${origin}/webhook?instance=tracearr`, apiKey),
      });
      continue;
    }
    const instanceParam = String(values[cfg.instanceKeyField] ?? "").trim() || cfg.defaultKey;
    const name = cfg.serviceId === "tautulli" ? "Tautulli (Plex)" : cfg.serviceId === "jellyfin" ? "Jellyfin" : "Emby";
    rows.push({
      id: `pb-${cfg.serviceId}`,
      label: name,
      url: appendWebhookApiKey(`${origin}/webhook?instance=${encodeURIComponent(instanceParam)}`, apiKey),
    });
  }
  return rows;
}

function mediaCardConnectionKeys(card: (typeof ONBOARDING_MEDIA_CARDS)[number]): { urlKey: string; credentialKey: string } | null {
  const urlKey = card.keys.find((k) => Boolean(URL_TEST_TARGET[k]));
  if (!urlKey) return null;
  const target = URL_TEST_TARGET[urlKey];
  if (!target) return null;
  return { urlKey, credentialKey: target.credentialKey };
}

/** Connected-card summary line (Plex OAuth shows account · server; others show URL). */
function mediaCardConnectionSummaryLine(
  card: (typeof ONBOARDING_MEDIA_CARDS)[number],
  values: FieldValueMap,
  address: string,
): { primary: string; secondary?: string; title?: string } {
  if (card.id === "plex") {
    const plex = plexConnectedSummary(values);
    if (plex.method === "oauth" && (plex.username || plex.serverName)) {
      const primary = [plex.username || "Plex account", plex.serverName].filter(Boolean).join(" · ");
      return { primary, secondary: plex.url || address || undefined, title: plex.url || address || primary };
    }
  }
  return { primary: address || "—", title: address || undefined };
}

function WebhookStepCopyButton(props: { text: string; ariaLabel: string; variant?: "inline" | "header"; className?: string }) {
  const variant = props.variant ?? "inline";
  const iconSize = variant === "header" ? 16 : 14;
  const [copyHint, setCopyHint] = useState<"idle" | "ok" | "err">("idle");
  const resetTimerRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (resetTimerRef.current != null) window.clearTimeout(resetTimerRef.current);
    };
  }, []);
  const title =
    copyHint === "ok" ? "Copied" : copyHint === "err" ? "Copy failed; select URL text or use HTTPS" : "Copy to clipboard";
  const icon = copyHint === "ok" ? "check" : copyHint === "err" ? "error" : "content_copy";
  const ariaLabel = copyHint === "ok" ? "Copied" : copyHint === "err" ? "Copy failed" : props.ariaLabel;
  return (
    <button
      type="button"
      aria-label={ariaLabel}
      title={title}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        void (async () => {
          const ok = await copyTextToClipboard(props.text);
          setCopyHint(ok ? "ok" : "err");
          if (resetTimerRef.current != null) window.clearTimeout(resetTimerRef.current);
          resetTimerRef.current = window.setTimeout(() => setCopyHint("idle"), 2000);
        })();
      }}
      className={`inline-flex shrink-0 items-center justify-center rounded border bg-[#252e3a]/80 transition focus:outline-none focus-visible:ring-2 focus-visible:ring-white/20 ${
        copyHint === "ok"
          ? "border-emerald-500/60 text-emerald-400"
          : copyHint === "err"
            ? "border-rose-500/60 text-rose-400"
            : "border-[#424753]/50 text-slate-300 hover:border-[#424753]/80 hover:text-white"
      } ${variant === "header" ? "h-7 w-7" : "h-6 w-6"} ${props.className ?? ""}`}
    >
      <span className="material-symbols-outlined" style={{ fontSize: iconSize }} aria-hidden>
        {icon}
      </span>
    </button>
  );
}

function MaskedWebhookUrlField(props: {
  url: string;
  ariaLabel: string;
  revealed?: boolean;
  onRevealedChange?: (next: boolean) => void;
  showRevealButton?: boolean;
}) {
  const [localRevealed, setLocalRevealed] = useState(false);
  const controlled = props.revealed !== undefined;
  const revealed = controlled ? Boolean(props.revealed) : localRevealed;
  const hasKey = /[?&]apikey=/i.test(props.url);
  const display = hasKey && !revealed ? maskWebhookApiKeyInUrl(props.url) : props.url;
  const showReveal = (props.showRevealButton ?? true) && hasKey;

  function setRevealed(next: boolean) {
    props.onRevealedChange?.(next);
    if (!controlled) setLocalRevealed(next);
  }

  return (
    <div className="mt-1 flex items-start gap-2 pl-0">
      <span className="min-w-0 flex-1 break-all font-mono text-[14px] leading-snug text-slate-300">
        {display}
      </span>
      <WebhookStepCopyButton text={props.url} ariaLabel={props.ariaLabel} className="mt-0.5 shrink-0" />
      {showReveal ? (
        <button
          type="button"
          className="mt-0.5 inline-flex h-6 shrink-0 items-center justify-center rounded border border-[#424753]/50 bg-[#252e3a]/80 px-2 text-[11px] font-headline uppercase tracking-wider text-slate-300 transition hover:border-[#424753]/80 hover:text-white"
          onClick={() => setRevealed(!revealed)}
        >
          {revealed ? "Hide" : "Show"}
        </button>
      ) : null}
    </div>
  );
}

function SetupOptionLabel(props: { children: ReactNode }) {
  /** Inline chip for UI labels the user must find/click in another app. */
  return (
    <span className="mx-0.5 inline-flex max-w-full items-center rounded-md border border-[#5a6578]/55 bg-[#0a0d11] px-1.5 py-0.5 align-baseline text-[13px] font-semibold leading-snug text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]">
      {props.children}
    </span>
  );
}

function TracearrSetupIntro(props: {
  cardId: MediaCardId;
  cardTitle: string;
  selectionMatchesSaved: boolean;
  needsSsePlugin: boolean;
}) {
  return (
    <div className="space-y-2 text-[16px] text-slate-300">
      <p>
        Tracearr uses one webhook for every media player in Placeholdarr (Tracearr v2.2.4 or newer). On stream automations, keep
        <SetupOptionLabel>Who this applies to</SetupOptionLabel>
        on
        <SetupOptionLabel>Everyone</SetupOptionLabel>
        so every server is covered.
        {props.selectionMatchesSaved
          ? ` Tracearr is saved for ${props.cardTitle}.`
          : " If you already added this webhook URL and automation in Tracearr, select Tracearr and click Save. If you have not set up Tracearr yet, follow the steps below."}
      </p>
      {props.needsSsePlugin ? (
        <p>
          Tracearr SSE on {props.cardTitle} is required. Without it, Tracearr polls for sessions and can miss short placeholder plays that finish between polls.
          {props.cardId === "emby"
            ? " Combined with Tracearr, Emby users hear playback without Emby Premiere, which native Emby webhooks require."
            : null}
        </p>
      ) : null}
    </div>
  );
}

function TracearrAutomationStepsList(props: {
  tracearrWebhookUrl: string;
  webhookInSteps: boolean;
}) {
  return (
    <ol className="ui-field-description space-y-2 list-decimal list-inside text-[16px] text-slate-300">
      <li>
        In Tracearr, open Settings → Notifications and add a
        <SetupOptionLabel>JSON webhook</SetupOptionLabel>
        destination
        {props.webhookInSteps ? ", then paste the Webhook URL from the next step" : " using the Webhook URL above"}
        .
      </li>
      {props.webhookInSteps ? (
        <li>
          <span className="text-[12px] font-headline uppercase tracking-wider text-slate-500">Webhook URL</span>
          <MaskedWebhookUrlField url={props.tracearrWebhookUrl} ariaLabel="Copy Tracearr webhook URL" />
        </li>
      ) : null}
      <li>
        Open Automations → New automation, then choose
        <SetupOptionLabel>Start from scratch</SetupOptionLabel>
        (build it step by step).
      </li>
      <li>
        Under
        <SetupOptionLabel>When…</SetupOptionLabel>
        , choose
        <SetupOptionLabel>A stream is first seen</SetupOptionLabel>
        . Leave
        <SetupOptionLabel>Who this applies to</SetupOptionLabel>
        on
        <SetupOptionLabel>Everyone</SetupOptionLabel>
        . Leave
        <SetupOptionLabel>And only if…</SetupOptionLabel>
        empty.
      </li>
      <li>
        Under
        <SetupOptionLabel>Then do…</SetupOptionLabel>
        , add
        <SetupOptionLabel>Send Notification</SetupOptionLabel>
        and pick the Placeholdarr destination from step 1. Save and leave the automation active.
      </li>
    </ol>
  );
}

function PlaybackWebhookSetupModal(props: {
  cardId: MediaCardId;
  values: FieldValueMap;
  onValueChange: (key: string, value: unknown) => void;
  onClose: () => void;
  onPersistNotifier?: (partial: Record<string, unknown>) => Promise<void>;
  accent: { hex: string };
  displayOrigin: string;
  webhookApiKey: string;
}) {
  const cfg = mediaCardPlaybackWebhookConfig(props.cardId);
  const cardTitle = ONBOARDING_MEDIA_CARDS.find((c) => c.id === props.cardId)?.title ?? props.cardId;
  const initialNotifier = mediaCardPlaybackNotifierValue(props.cardId, props.values);
  const [notifier, setNotifier] = useState<"native" | "tautulli" | "tracearr">(initialNotifier);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [showFullTracearrSteps, setShowFullTracearrSteps] = useState(false);
  const [apiKey, setApiKey] = useState(() => String(props.webhookApiKey || "").trim());
  const savedNotifier = mediaCardPlaybackNotifierValue(props.cardId, props.values);

  useEffect(() => {
    setNotifier(savedNotifier);
    setError("");
    setShowFullTracearrSteps(false);
  }, [props.cardId, savedNotifier]);

  useEffect(() => {
    const fromProps = String(props.webhookApiKey || "").trim();
    if (fromProps) {
      setApiKey(fromProps);
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const res = await getWebhookApiKey();
        const key = String(res.webhook_api_key || "").trim();
        if (!cancelled && key) setApiKey(key);
      } catch {
        /* leave URL without apikey; Security page can show the real key */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [props.webhookApiKey]);

  if (!cfg) return null;

  const useTracearr = notifier === "tracearr";
  const nativeServiceId = cfg.serviceId;
  const nativeInstanceParam = String(props.values[cfg.instanceKeyField] ?? "").trim() || cfg.defaultKey;
  const nativeWebhookUrl = appendWebhookApiKey(
    `${props.displayOrigin}/webhook?instance=${encodeURIComponent(nativeInstanceParam)}`,
    apiKey,
  );
  const tracearrWebhookUrl = appendWebhookApiKey(
    `${props.displayOrigin}/webhook?instance=tracearr`,
    apiKey,
  );
  const svcMeta = PLAYBACK_WEBHOOK_SERVICES.services.find((s) => s.id === nativeServiceId);
  const nativeName = svcMeta?.name ?? nativeServiceId;
  const tracearrAlreadyInUse = anyPlayerHasSavedTracearrNotifier(props.values);
  const needsTracearrSsePlugin = props.cardId === "jellyfin" || props.cardId === "emby";
  const nativeOptionValue = props.cardId === "plex" ? "tautulli" : "native";
  const nativeOptionLabel =
    props.cardId === "plex" ? "Tautulli" : props.cardId === "jellyfin" ? "Jellyfin webhook" : "Emby webhook";
  const selectionMatchesSaved = notifier === savedNotifier;

  async function handleSave() {
    if (!cfg || selectionMatchesSaved) return;
    const nextValue = useTracearr ? "tracearr" : cfg.nativeNotifier;
    setBusy(true);
    setError("");
    try {
      props.onValueChange(cfg.notifierKey, nextValue);
      if (props.onPersistNotifier) {
        await props.onPersistNotifier({ [cfg.notifierKey]: nextValue });
      }
      props.onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-[85] flex items-center justify-center bg-[#0f1419]/85 backdrop-blur-sm p-6">
      <div className="flex w-full max-w-lg max-h-[min(90vh,720px)] flex-col overflow-hidden rounded-2xl border border-[#424753]/40 bg-[#171c22] shadow-2xl">
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-6">
        <h3 className="text-[20px] font-headline font-bold text-white">Playback setup · {cardTitle}</h3>
        <p className="text-[16px] text-slate-300">
          Placeholders only become real media when Placeholdarr knows someone started playback. A playback
          webhook tells us that moment so we can ask Radarr or Sonarr to action, based on your settings.
          Pick how we should get that signal from {cardTitle} playbacks.
        </p>

        <fieldset className="space-y-2">
          <legend className={SETTINGS_DENSITY_LEGEND_CLASS}>How we hear about playback</legend>
          <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-[#424753]/40 bg-[#0a0d11]/60 px-3 py-3 hover:border-[#424753]/70">
            <input
              type="radio"
              className="mt-1"
              name={`playback-notifier-${props.cardId}`}
              checked={!useTracearr}
              onChange={() => setNotifier(nativeOptionValue)}
            />
            <span>
              <span className="block text-[15px] font-semibold text-white">{nativeOptionLabel}</span>
              <span className="block text-[13px] text-slate-400">
                {props.cardId === "plex"
                  ? "Tautulli POSTs playback start to Placeholdarr."
                  : `${cardTitle} sends playback start directly to Placeholdarr.`}
              </span>
            </span>
          </label>
          <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-[#424753]/40 bg-[#0a0d11]/60 px-3 py-3 hover:border-[#424753]/70">
            <input
              type="radio"
              className="mt-1"
              name={`playback-notifier-${props.cardId}`}
              checked={useTracearr}
              onChange={() => setNotifier("tracearr")}
            />
            <span>
              <span className="block text-[15px] font-semibold text-white">Tracearr</span>
              <span className="block text-[13px] text-slate-400">
                {props.cardId === "plex"
                  ? "Tracearr monitors Plex and notifies Placeholdarr via an Automations → Send Notification webhook (one URL for every player on Tracearr)."
                  : props.cardId === "emby"
                    ? "Tracearr monitors Emby via Automations. Tracearr SSE on Emby is required. Combined with Tracearr, Emby users hear playback without Emby Premiere."
                    : `Tracearr monitors ${cardTitle} via Automations. Tracearr SSE on ${cardTitle} is required so short placeholder plays are not missed between poll cycles.`}
              </span>
            </span>
          </label>
        </fieldset>

        {useTracearr ? (
          tracearrAlreadyInUse ? (
            <div className="space-y-3">
              <TracearrSetupIntro
                cardId={props.cardId}
                cardTitle={cardTitle}
                selectionMatchesSaved={selectionMatchesSaved}
                needsSsePlugin={needsTracearrSsePlugin}
              />
              <div>
                <div className="text-[12px] font-headline uppercase tracking-wider text-slate-500">Webhook URL</div>
                <MaskedWebhookUrlField url={tracearrWebhookUrl} ariaLabel="Copy Tracearr webhook URL" />
              </div>
              <button
                type="button"
                className="text-[14px] font-headline uppercase tracking-wider text-slate-400 transition hover:text-slate-200"
                onClick={() => setShowFullTracearrSteps((open) => !open)}
              >
                {showFullTracearrSteps ? "Hide Tracearr setup steps" : "Show Tracearr setup steps"}
              </button>
              {showFullTracearrSteps ? (
                <TracearrAutomationStepsList
                  tracearrWebhookUrl={tracearrWebhookUrl}
                  webhookInSteps={false}
                />
              ) : null}
            </div>
          ) : (
            <div className="space-y-3">
              <TracearrSetupIntro
                cardId={props.cardId}
                cardTitle={cardTitle}
                selectionMatchesSaved={selectionMatchesSaved}
                needsSsePlugin={needsTracearrSsePlugin}
              />
              <TracearrAutomationStepsList
                tracearrWebhookUrl={tracearrWebhookUrl}
                webhookInSteps={true}
              />
            </div>
          )
        ) : nativeServiceId === "tautulli" ? (
          <ol className="ui-field-description space-y-2 list-decimal list-inside text-[16px] text-slate-300">
            <li>Open Tautulli and go to Settings → Notification Agents.</li>
            <li>Create a new Webhook notification agent.</li>
            <li>Set Trigger to Playback Start and Payload Format to JSON.</li>
            <li>
              <span className="text-slate-200">Webhook URL</span>
              <MaskedWebhookUrlField url={nativeWebhookUrl} ariaLabel={`Copy ${nativeName} webhook URL`} />
            </li>
            <li>Paste the JSON payload template below, then save.</li>
          </ol>
        ) : nativeServiceId === "jellyfin" ? (
          <ol className="ui-field-description space-y-2 list-decimal list-inside text-[16px] text-slate-300">
            <li>In Jellyfin, install the Webhook plugin (Dashboard → Plugins → Catalog) if needed.</li>
            <li>Go to Dashboard → Plugins → Webhook and click Add Webhook.</li>
            <li>Set Events to include Playback Start and Content Type to application/json.</li>
            <li>
              <span className="text-slate-200">Webhook URL</span>
              <MaskedWebhookUrlField url={nativeWebhookUrl} ariaLabel={`Copy ${nativeName} webhook URL`} />
            </li>
            <li>Paste the JSON payload template below, then save the webhook.</li>
          </ol>
        ) : (
          <ol className="ui-field-description space-y-2 list-decimal list-inside text-[16px] text-slate-300">
            <li>In Emby, go to Settings → Notifications.</li>
            <li>Add or edit a webhook notification.</li>
            <li>
              <span className="text-slate-200">Webhook URL</span>
              <MaskedWebhookUrlField url={nativeWebhookUrl} ariaLabel={`Copy ${nativeName} webhook URL`} />
            </li>
            <li>Enable Playback Start, then save.</li>
          </ol>
        )}

        {!useTracearr && (nativeServiceId === "tautulli" || nativeServiceId === "jellyfin") ? (
          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <div className="text-[12px] font-headline uppercase tracking-wider text-slate-500">JSON payload template</div>
              <WebhookStepCopyButton
                text={nativeServiceId === "tautulli" ? TAUTULLI_WEBHOOK_PAYLOAD_TEMPLATE : JELLYFIN_WEBHOOK_PAYLOAD_TEMPLATE}
                ariaLabel={`Copy ${nativeName} JSON payload template`}
                variant="header"
              />
            </div>
            <pre className="overflow-x-auto rounded border border-[#424753]/40 bg-[#0a0d11] p-3 text-[13px] font-mono leading-relaxed text-slate-300">
              <code>{nativeServiceId === "tautulli" ? TAUTULLI_WEBHOOK_PAYLOAD_TEMPLATE : JELLYFIN_WEBHOOK_PAYLOAD_TEMPLATE}</code>
            </pre>
          </div>
        ) : null}

        {!useTracearr && selectionMatchesSaved ? (
          <p className="text-[16px] text-slate-300">
            Using {nativeOptionLabel} for {cardTitle}. Follow the steps above, then Done.
          </p>
        ) : null}

        {error ? <p className="text-[14px] text-red-400">{error}</p> : null}
        </div>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-[#424753]/40 px-6 py-4">
          {!selectionMatchesSaved ? (
            <button
              key="playback-setup-cancel"
              type="button"
              className="text-[14px] font-headline uppercase tracking-wider text-slate-400 hover:text-slate-200"
              onClick={props.onClose}
            >
              Cancel
            </button>
          ) : (
            <span aria-hidden className="block w-0" />
          )}
          <button
            key="playback-setup-primary"
            type="button"
            disabled={busy && !selectionMatchesSaved}
            className={`ml-auto px-5 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider disabled:cursor-not-allowed disabled:opacity-60 ${FG_ON_ACCENT_TEXT_CLASS}`}
            style={accentFilledStyle(props.accent.hex)}
            onClick={() => {
              if (selectionMatchesSaved) {
                props.onClose();
                return;
              }
              void handleSave();
            }}
          >
            {selectionMatchesSaved ? "Done" : busy ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
    </div>
  );
}

function mediaCardConnectionDetailsComplete(
  card: (typeof ONBOARDING_MEDIA_CARDS)[number],
  values: FieldValueMap,
  fieldsByKey?: Map<string, SettingsField>,
): boolean {
  const keys = mediaCardConnectionKeys(card);
  if (!keys) return false;
  if (String(values[keys.urlKey] ?? "").trim().length === 0) return false;
  const cred = String(values[keys.credentialKey] ?? "").trim();
  if (cred.length > 0) return true;
  const credField = fieldsByKey?.get(keys.credentialKey);
  if (credField?.secret && credField.has_saved_value) return true;
  // Sign in with Plex also stores PLEX_WATCHLIST_TOKEN (account). Treat a saved
  // watchlist token + URL as complete when the server token field is redacted.
  if (card.id === "plex") {
    const watchlistTok = String(values.PLEX_WATCHLIST_TOKEN ?? "").trim();
    if (watchlistTok) return true;
    const wlField = fieldsByKey?.get("PLEX_WATCHLIST_TOKEN");
    if (wlField?.secret && wlField.has_saved_value) return true;
  }
  return false;
}

/** True when the card should show the connected shell (toggle / configure), not the empty Connect CTA. */
function mediaCardHasStoredConnection(
  card: (typeof ONBOARDING_MEDIA_CARDS)[number],
  values: FieldValueMap,
): boolean {
  if (Boolean(values[card.enabledKey])) return true;
  for (const key of card.keys) {
    if (String(values[key] ?? "").trim().length > 0) return true;
  }
  return false;
}

function clearMediaCardConnection(
  card: (typeof ONBOARDING_MEDIA_CARDS)[number],
  onValueChange: (key: string, value: unknown) => void,
) {
  onValueChange(card.enabledKey, false);
  for (const key of card.keys) {
    onValueChange(key, "");
  }
  if (card.id === "plex") {
    for (const key of PLEX_OAUTH_META_KEYS) {
      onValueChange(key, "");
    }
    onValueChange("PLEX_WATCHLIST_TOKEN", "");
    // Folders pickers; clear so a later Plex reconnect does not keep stale libraries.
    for (const key of PATH_PLEX_DEFAULT_SECTION_KEYS) {
      onValueChange(key, "");
    }
  }
}

function mediaCardRemoveConnectionMessage(cardTitle: string): string {
  return `This clears the ${cardTitle} URL, credentials, and related settings on this card. You can connect again later from Configure.`;
}

function snapshotMediaCardValues(
  card: (typeof ONBOARDING_MEDIA_CARDS)[number],
  values: FieldValueMap,
): Record<string, unknown> {
  const snap: Record<string, unknown> = {};
  for (const k of card.keys) snap[k] = values[k];
  return snap;
}

function MediaServerConfigModal(props: {
  card: (typeof ONBOARDING_MEDIA_CARDS)[number];
  fields: SettingsField[];
  values: FieldValueMap;
  accent: BrandAccent;
  focusClass: string;
  themeMode: ThemeMode;
  isNew: boolean;
  testResults: Record<string, { ok: boolean; message: string }>;
  testBusy: boolean;
  testPassed: boolean;
  fieldsByKey?: Map<string, SettingsField>;
  onFieldChange: (key: string, value: unknown) => void;
  onCancel: () => void;
  onTest: (field: SettingsField) => Promise<{ ok: boolean; message: string } | null | undefined>;
  onSave: () => void;
  onTestBusyChange: (busy: boolean) => void;
  onTestPassedChange: (passed: boolean) => void;
  onReloadSettings?: () => void | Promise<void>;
  overlayClassName?: string;
  overlayStyle?: CSSProperties;
}) {
  const { card } = props;
  const availableFields = props.fields.filter(
    (field) => !HIDDEN_PLAYBACK_INTERNAL_KEYS.has(field.key) && !SETTINGS_UI_HIDDEN_FIELD_KEYS.has(field.key),
  );
  const urlFieldForFooter = availableFields.find((f) => URL_TEST_TARGET[f.key]);
  const detailsComplete = mediaCardConnectionDetailsComplete(card, props.values, props.fieldsByKey);
  const commitLabel = props.isNew ? `Add ${card.title}` : `Save ${card.title}`;
  const retainedOk = !props.isNew && detailsComplete;
  const urlConnTest = urlFieldForFooter ? props.testResults[urlFieldForFooter.key] : undefined;
  const urlTestFailed =
    Boolean(urlConnTest && !props.testBusy && urlConnTest.message !== "Testing..." && !urlConnTest.ok);
  const urlTestSucceeded =
    Boolean(urlConnTest && !props.testBusy && urlConnTest.message !== "Testing..." && urlConnTest.ok);
  const openPlexUrlRef = useRef(String(props.values.PLEX_URL ?? "").trim());
  const [plexUrlChangeConfirmOpen, setPlexUrlChangeConfirmOpen] = useState(false);

  function requestSave() {
    if (card.id !== "plex") {
      props.onSave();
      return;
    }
    const prior = openPlexUrlRef.current;
    const next = String(props.values.PLEX_URL ?? "").trim();
    if (prior && next && normalizeArrInstanceUrlForDedupe(prior) !== normalizeArrInstanceUrlForDedupe(next)) {
      setPlexUrlChangeConfirmOpen(true);
      return;
    }
    props.onSave();
  }

  return (
    <div
      className={`fixed inset-0 z-[70] flex items-center justify-center overflow-y-auto p-4 sm:p-6 ${props.overlayClassName ?? ""}`}
      style={props.overlayStyle}
    >
      <button
        type="button"
        aria-label="Close panel"
        className="absolute inset-0 bg-black/70 backdrop-blur-sm"
        onClick={props.onCancel}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`${card.title} server`}
        className="relative z-10 my-auto flex w-full max-w-lg max-h-[min(90vh,720px)] flex-col overflow-hidden rounded-2xl border border-[#424753]/50 bg-[#171c22] shadow-2xl"
      >
        <div className="flex items-start justify-between gap-3 px-5 py-4 border-b border-[#424753]/40 shrink-0">
          <div>
            <div className="text-[12px] font-headline uppercase tracking-widest text-slate-500">Media server</div>
            <h2 className="text-[20px] font-headline font-bold text-white mt-0.5" style={{ color: props.accent.text }}>
              {card.title}
            </h2>
          </div>
          <button
            type="button"
            onClick={props.onCancel}
            className="p-2 rounded-lg text-slate-400 hover:text-white hover:bg-[#252e3a]/80"
            aria-label="Close"
          >
            <span className="material-symbols-outlined" style={{ fontSize: 22 }}>close</span>
          </button>
        </div>
        <div className="flex-1 min-h-0 overflow-y-auto p-5 space-y-4">
          {card.id === "plex" ? (
            <PlexMediaConnect
              values={props.values}
              accentHex={props.accent.hex}
              focusClass={props.focusClass}
              themeMode={props.themeMode}
              fields={availableFields}
              onFieldChange={props.onFieldChange}
              onConnected={async () => {
                props.onTestPassedChange(true);
                await props.onReloadSettings?.();
                // OAuth already persisted server-side; close like a successful Add.
                props.onSave();
              }}
            />
          ) : (
            availableFields.map((field) => {
              const value = props.values[field.key];
              const plexSection = isPlexSectionIdField(field.key);
              return (
                <div key={field.key}>
                  <label className="mb-1 block text-[14px] font-semibold text-slate-300">{field.label}</label>
                  {plexSection ? <PlexLibraryTipsDisclosure fieldKey={field.key} /> : null}
                  {!plexSection && field.description ? (
                    <p className="mb-1.5 text-[13px] text-slate-500">{field.description}</p>
                  ) : null}
                  {field.type === "bool" ? (
                    <label className="flex w-fit cursor-pointer select-none items-center gap-3">
                      <ToggleSwitch
                        checked={settingsBoolUiChecked(field, value)}
                        onChange={(v) => props.onFieldChange(field.key, settingsBoolStoredFromUi(field, v))}
                        accentHex={props.accent.hex}
                        ariaLabel={field.label}
                      />
                      <span className="text-[14px] text-slate-300">
                        {settingsBoolUiChecked(field, value) ? "Enabled" : "Disabled"}
                      </span>
                    </label>
                  ) : (
                    <input
                      className={`w-full rounded-lg border border-[#424753]/40 bg-[#0f1419] px-3 py-2 text-[16px] text-slate-200 placeholder-slate-600 outline-none transition-colors ${props.focusClass}`}
                      type={field.type === "int" ? "number" : field.secret ? "password" : "text"}
                      value={String(value ?? "")}
                      placeholder={
                        field.secret && field.has_saved_value
                          ? "Saved value retained unless overwritten"
                          : `Enter ${field.label.toLowerCase()}...`
                      }
                      onChange={(e) => props.onFieldChange(field.key, e.target.value)}
                      {...settingsIntInputProps(field, props.onFieldChange)}
                    />
                  )}
                </div>
              );
            })
          )}
        </div>
        <div className="shrink-0 border-t border-[#424753]/40 bg-[#141a24]">
          <div className="flex min-h-[2.75rem] items-center gap-2 px-4 pt-3 text-[14px] text-red-400" aria-live="polite">
            {urlTestFailed && urlConnTest ? (
              <>
                <span className="material-symbols-outlined shrink-0" style={{ fontSize: 16 }}>error</span>
                <span className="line-clamp-2 leading-snug">{urlConnTest.message}</span>
              </>
            ) : null}
          </div>
          <div className="flex flex-wrap items-stretch justify-between gap-2 px-4 pb-4 pt-1">
            <button
              type="button"
              onClick={props.onCancel}
              className="min-w-[5.5rem] flex-1 sm:flex-none px-4 py-2.5 rounded-lg text-[14px] font-headline uppercase tracking-wider border border-[#424753]/55 text-slate-300 hover:bg-[#252e3a]/80 hover:border-[#424753]/80 transition-colors"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!detailsComplete || !urlFieldForFooter || props.testBusy}
              title={urlTestSucceeded && urlConnTest ? urlConnTest.message : "Run connection test"}
              onClick={() => {
                if (!urlFieldForFooter) return;
                void (async () => {
                  props.onTestBusyChange(true);
                  try {
                    const result = await props.onTest(urlFieldForFooter);
                    props.onTestPassedChange(Boolean(result?.ok));
                  } catch {
                    props.onTestPassedChange(false);
                  } finally {
                    props.onTestBusyChange(false);
                  }
                })();
              }}
              className={`flex h-11 w-[9rem] shrink-0 basis-[9rem] items-center justify-center gap-1.5 rounded-lg px-2 text-[14px] font-headline uppercase tracking-wider font-semibold border transition-colors duration-200 ease-out disabled:cursor-not-allowed disabled:opacity-40 ${
                urlTestSucceeded
                  ? "border-emerald-500/70 bg-emerald-600/15 text-emerald-300 hover:border-emerald-400/90 hover:bg-emerald-600/25"
                  : "border-amber-400/80 bg-amber-500 text-slate-900 hover:bg-amber-400 disabled:hover:bg-amber-500"
              }`}
            >
              {props.testBusy ? (
                <>
                  <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 18 }}>
                    progress_activity
                  </span>
                  <span>Testing…</span>
                </>
              ) : urlTestSucceeded ? (
                <span className="material-symbols-outlined shrink-0" style={{ fontSize: 22 }}>
                  check_circle
                </span>
              ) : (
                <>
                  <span className="material-symbols-outlined shrink-0" style={{ fontSize: 16 }}>wifi</span>
                  <span>Test</span>
                </>
              )}
            </button>
            <button
              type="button"
              disabled={!(props.testPassed || retainedOk) || props.testBusy}
              onClick={requestSave}
              aria-label={commitLabel}
              className="btn-brand-tertiary min-w-[6.5rem] flex-1 sm:flex-none px-4 py-2.5 rounded-lg text-[14px] font-headline uppercase tracking-wider font-semibold border transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {commitLabel}
            </button>
          </div>
        </div>
      </div>
      {plexUrlChangeConfirmOpen ? (
        <ConfirmModal
          title="Update Plex connection?"
          message={plexConnectionChangeSectionsWarning()}
          confirmLabel="Continue"
          cancelLabel="Cancel"
          accentHex={props.accent.hex}
          themeMode={props.themeMode}
          onCancel={() => setPlexUrlChangeConfirmOpen(false)}
          onConfirm={() => {
            setPlexUrlChangeConfirmOpen(false);
            props.onSave();
          }}
        />
      ) : null}
    </div>
  );
}

/**
 * **Spectral Data** palette (marketing guide) — recorded for hero + future UI:
 * - **SLATE** (primary dark) `#0F172A` → token `surfacePanel`
 * - **CYBER YELLOW** (accent) `#FBBF24` → token `accent`
 * - **SURFACE** (void base) `#0B1326` → token `chromePage`
 * - **Spectral cyan** (marketing) → `PLACEHOLDARR_SPECTRAL_CYAN_HEX` in `brandSemanticTheme.ts` (`#22D3EE`; UI ice is `accentIce` `#7DD3FC`)
 *
 * Variants:
 * - `blueWhite` — horizontal multiply: **CYBER YELLOW** (`accent`) at L/R edges → **void** (`chromePage`) center; lockup **CYBER YELLOW** (`accent`).
 * - `yellowBlue` — yellow multiply (`accent`), lockup **SLATE** (`surfacePanel`) — original logo / wordmark blue.
 */
const ONBOARDING_HERO_BANNER_VARIANT: "blueWhite" | "yellowBlue" = "blueWhite";

/** Raster logo → slate `surfacePanel` (`#0F172A`). Outline: thin accent ring on wrapper (yellowBlue). */
const ONBOARDING_HERO_LOGO_FILTER_SLATE =
  "object-contain [filter:brightness(0)_saturate(100%)_invert(10%)_sepia(22%)_saturate(4200%)_hue-rotate(191deg)_brightness(0.96)_contrast(1.04)]";

function OnboardingWizardHeroBanner(props: { footerBlendHex: string }) {
  const simAccent = getBrandAccent("placeholdarr", "dark");
  const sim = getBrandSemanticTokens("placeholdarr", "dark", simAccent);
  const variant = ONBOARDING_HERO_BANNER_VARIANT;
  const isYellow = variant === "yellowBlue";

  const [wideHeroGrid, setWideHeroGrid] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia("(min-width: 520px)").matches : false,
  );
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 520px)");
    const onChange = () => setWideHeroGrid(mq.matches);
    onChange();
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const heroPosterSrc = (index: number) => {
    const base = WIZARD_HEADER_POSTER_PATHS[index];
    if (!isYellow) return base;
    const slots = wideHeroGrid ? ONBOARDING_HERO_LIGHT_CENTER_SLOTS_WIDE : ONBOARDING_HERO_LIGHT_CENTER_SLOTS_NARROW;
    const slotIndex = slots.findIndex((cell) => cell === index);
    if (slotIndex === -1) return base;
    return ONBOARDING_HERO_LIGHT_CENTER_POSTERS[slotIndex];
  };

  const posterImgClass = isYellow
    ? "h-full w-full object-cover grayscale contrast-[1.05] brightness-[1.08]"
    : "h-full w-full object-cover grayscale contrast-[1.06] brightness-[1.04]";
  const posterGridGapColor = sim.chromePage;
  const slateLogoBrandYellowOutlineStyle: CSSProperties | undefined = isYellow
    ? {
        filter: [
          `drop-shadow(1.5px 0 0 ${sim.accent})`,
          `drop-shadow(-1.5px 0 0 ${sim.accent})`,
          `drop-shadow(0 1.5px 0 ${sim.accent})`,
          `drop-shadow(0 -1.5px 0 ${sim.accent})`,
        ].join(' '),
      }
    : undefined;

  return (
    <div
      className="relative mb-5 flex min-h-[220px] shrink-0 flex-col overflow-x-hidden overflow-y-visible pb-4 pt-3 sm:mb-6 sm:min-h-[240px] sm:pb-5 sm:pt-4"
      style={{ width: "100vw", marginLeft: "calc(50% - 50vw)" }}
    >
      <div className="absolute inset-0" aria-hidden>
        <div
          className="absolute inset-0 grid grid-cols-4 grid-rows-4 min-[520px]:grid-cols-8 min-[520px]:grid-rows-2 gap-px"
          style={{ backgroundColor: posterGridGapColor }}
        >
          {WIZARD_HEADER_POSTER_PATHS.map((_path, i) => (
            <div key={`${i}-${heroPosterSrc(i)}`} className="relative min-h-0 min-w-0 overflow-hidden">
              <img
                src={`${TMDB_POSTER_IMG_BASE}${heroPosterSrc(i)}`}
                alt=""
                className={posterImgClass}
                loading="lazy"
                decoding="async"
              />
            </div>
          ))}
        </div>
        {isYellow ? (
          <div
            className="pointer-events-none absolute inset-0 mix-blend-multiply opacity-[0.58]"
            style={{ backgroundColor: sim.accent }}
            aria-hidden
          />
        ) : (
          <div
            className="pointer-events-none absolute inset-0 mix-blend-multiply opacity-[0.76]"
            style={{
              background: `linear-gradient(90deg,
                ${alphaColor(sim.accent, 1)} 0%,
                ${alphaColor(sim.accent, 0.95)} 25%,
                ${alphaColor(sim.chromePage, 1)} 30%,
                ${alphaColor(sim.chromePage, 1)} 70%,
                ${alphaColor(sim.accent, 0.95)} 75%,
                ${alphaColor(sim.accent, 1)} 100%)`,
            }}
            aria-hidden
          />
        )}
      </div>
      {isYellow ? (
        <>
          <div
            className="pointer-events-none absolute inset-0"
            style={{
              background: `linear-gradient(to bottom, ${alphaColor(simAccent.hoverHex, 0.42)}, ${alphaColor(sim.accent, 0.14)}, ${alphaColor(sim.chromePage, 0.68)})`,
            }}
            aria-hidden
          />
          <div
            className="pointer-events-none absolute inset-0"
            style={{
              background: `radial-gradient(ellipse 58% 70% at 50% 38%, transparent 0%, transparent 20%, ${alphaColor(simAccent.hoverHex, 0.32)} 52%, ${alphaColor(sim.chromePage, 0.78)} 100%)`,
            }}
            aria-hidden
          />
        </>
      ) : (
        <>
          <div
            className="pointer-events-none absolute inset-0"
            style={{
              background: `linear-gradient(to bottom, ${alphaColor(sim.chromePage, 0.22)}, ${alphaColor(sim.chromePage, 0.06)}, ${alphaColor(sim.chromePage, 0.26)})`,
            }}
            aria-hidden
          />
          <div
            className="pointer-events-none absolute inset-0"
            style={{
              background: `radial-gradient(ellipse 72% 88% at 50% 44%, transparent 0%, transparent 48%, ${alphaColor(sim.chromePage, 0.1)} 78%, ${alphaColor(sim.chromePage, 0.28)} 100%)`,
            }}
            aria-hidden
          />
        </>
      )}
      <div
        aria-hidden
        className="pointer-events-none absolute inset-x-0 bottom-0 z-[9] h-[5.25rem] sm:h-28"
        style={{
          background: `linear-gradient(to top, ${alphaColor(props.footerBlendHex, 0.97)} 0%, ${alphaColor(props.footerBlendHex, 0.65)} 28%, ${alphaColor(props.footerBlendHex, 0.22)} 62%, transparent 100%)`,
        }}
      />
      <div className="relative z-10 mx-auto flex w-full flex-col items-center justify-center overflow-visible px-4 py-10 sm:py-12">
        <div className="relative z-10 flex flex-col items-center justify-center gap-2.5 px-4 text-center sm:gap-3.5">
          <div className="inline-block" style={slateLogoBrandYellowOutlineStyle}>
            {isYellow ? (
              <BrandLogo
                brand="placeholdarr"
                accentHex={simAccent.hex}
                className={`h-16 w-auto max-w-[13rem] shrink-0 object-contain object-center sm:h-[5rem] sm:max-w-[15.5rem] ${ONBOARDING_HERO_LOGO_FILTER_SLATE}`}
              />
            ) : (
              <img
                src={placeholdarrLogoYellow}
                alt=""
                aria-hidden
                draggable={false}
                className="block h-16 w-auto max-w-[13rem] shrink-0 object-contain object-center select-none sm:h-[5rem] sm:max-w-[15.5rem]"
              />
            )}
          </div>
          <span
            className={`font-headline text-[26px] font-black tracking-tight sm:text-[32px] [paint-order:stroke_fill] ${
              isYellow
                ? "drop-shadow-[0_2px_6px_rgba(0,0,0,0.35)]"
                : "[-webkit-text-stroke:1.25px_rgba(15,23,42,0.55)] sm:[-webkit-text-stroke:1.5px_rgba(15,23,42,0.58)] drop-shadow-[0_1px_3px_rgba(0,0,0,0.45)]"
            }`}
            style={{
              color: isYellow ? sim.surfacePanel : sim.accent,
              ...(isYellow
                ? { WebkitTextStroke: `1.75px ${sim.accent}`, paintOrder: 'stroke fill' as const }
                : {}),
            }}
          >
            Placeholdarr
          </span>
        </div>
      </div>
    </div>
  );
}

function OnboardingWizard(props: {
  payload: SettingsPayload;
  steps?: readonly WizardStepDef[];
  stepIndex: number;
  values: FieldValueMap;
  hasUnsavedChanges: boolean;
  /** When true, Continue skips API saves and Finish exits without persisting. */
  previewMode?: boolean;
  /** Play-first onboarding chrome (live unfinished `/setup` or `/setup/preview`). */
  playFirstMode?: boolean;
  brand: Brand;
  themeMode: ThemeMode;
  onBack: () => void;
  onNext: () => void;
  /** Jump back to a completed step (stepper). Ignored for current/future steps. */
  onGoToStep?: (index: number) => void;
  onChange: (key: string, value: unknown) => void;
  onSave?: () => Promise<void>;
  onExitPreview?: () => void;
  onTestConnection: (input: { service: "plex" | "jellyfin" | "emby" | "radarr" | "sonarr"; urlKey: string; credentialKey: string }) => Promise<{ ok: boolean; message: string }>;
  onPartialSave?: (result: any, partialValues: Record<string, unknown>) => Promise<void> | void;
}) {
  const [testResults, setTestResults] = useState<Record<string, { ok: boolean; message: string }>>({});
  const [arrPrimaryTestStatus, setArrPrimaryTestStatus] = useState<{ radarr: boolean; sonarr: boolean }>({ radarr: false, sonarr: false });
  const [arrSecondaryTestStatus, setArrSecondaryTestStatus] = useState<{ radarr: boolean; sonarr: boolean }>({ radarr: false, sonarr: false });
  const stepContentRef = useRef<HTMLDivElement | null>(null);
  const wizardSteps = props.steps ?? WIZARD_STEPS;
  const step = wizardSteps[props.stepIndex] ?? wizardSteps[0];
  const playFirstMode = Boolean(props.playFirstMode);
  const stepGuides = ONBOARDING_STEP_GUIDES;
  /** Setup runs before theme toggle is exposed — keep wizard chrome and tokens on dark. */
  const wizardUiTheme: ThemeMode = "dark";
  const accent = getBrandAccent(props.brand, wizardUiTheme);
  const wizardSemantic = getBrandSemanticTokens(props.brand, wizardUiTheme, accent);
  const wizardShellStyle = {
    ...(semanticTokensToCssVars(wizardSemantic) as CSSProperties),
    backgroundImage: getStudioDarkBackdrop(props.brand, accent, wizardSemantic),
  } as CSSProperties;
  const arrInstances = parseArrInstancesFromValues(props.values);
  const radarrInstances = arrInstances.filter((item) => item.arr_type === "radarr");
  const sonarrInstances = arrInstances.filter((item) => item.arr_type === "sonarr");
  const hasRadarrSecondary = radarrInstances.length > 1;
  const hasSonarrSecondary = sonarrInstances.length > 1;
  const uiHasRadarrSecondary = hasRadarrSecondary || Boolean(props.values.WIZARD_RADARR_SECONDARY_ENABLED);
  const uiHasSonarrSecondary = hasSonarrSecondary || Boolean(props.values.WIZARD_SONARR_SECONDARY_ENABLED);
  const canUseRadarrSecondaryBehavior = arrMultiInstanceBehaviorUnlocked(
    props.values,
    "radarr",
    arrSecondaryTestStatus.radarr,
  );
  const canUseSonarrSecondaryBehavior = arrMultiInstanceBehaviorUnlocked(
    props.values,
    "sonarr",
    arrSecondaryTestStatus.sonarr,
  );
  const canUseAnySecondaryBehavior = canUseRadarrSecondaryBehavior || canUseSonarrSecondaryBehavior;
  const hasLibraryRoot = String(props.values.LIBRARY_ROOT ?? "").trim().length > 0;
  const plexEnabled = Boolean(props.values.ENABLE_PLEX);
  const jellyfinEnabled = Boolean(props.values.ENABLE_JELLYFIN);
  const embyEnabled = Boolean(props.values.ENABLE_EMBY);
  const hasPlexLibraryIds = PATH_PLEX_DEFAULT_SECTION_KEYS.every((key) => {
    const raw = props.values[key];
    if (raw === null || raw === undefined || String(raw).trim() === "") return false;
    const n = Number(raw);
    return Number.isFinite(n) && n > 0;
  });
  const hasJellyfinLibraryIds = PATH_JELLYFIN_DEFAULT_LIBRARY_KEYS.every((key) =>
    Boolean(String(props.values[key] ?? "").trim()),
  );
  const hasEmbyLibraryIds = PATH_EMBY_DEFAULT_LIBRARY_KEYS.every((key) =>
    Boolean(String(props.values[key] ?? "").trim()),
  );
  const allSettingsFieldsByKey = useMemo(() => {
    const m = new Map<string, SettingsField>();
    for (const section of props.payload.sections) {
      for (const f of section.fields) {
        m.set(f.key, f);
      }
    }
    return m;
  }, [props.payload]);
  const hasConfirmedMediaConnection = ONBOARDING_MEDIA_CARDS.some((card) => {
    if (!Boolean(props.values[card.enabledKey])) return false;
    const conn = mediaCardConnectionKeys(card);
    if (!conn) return false;
    return Boolean(testResults[conn.urlKey]?.ok) || mediaCardConnectionDetailsComplete(card, props.values, allSettingsFieldsByKey);
  });
  const hasConfirmedArrConnection =
    arrPrimaryTestStatus.radarr ||
    arrPrimaryTestStatus.sonarr ||
    arrPrimaryPersistedWithCredentials(props.values, "radarr") ||
    arrPrimaryPersistedWithCredentials(props.values, "sonarr");
  const keys = fieldsForWizardStep(step.key, props.payload.sections);
  const fields = props.payload.sections.flatMap((section) => section.fields).filter((f) => keys.includes(f.key));
  const [stepSaving, setStepSaving] = useState(false);
  const [stepError, setStepError] = useState<string | null>(null);
  const [mediaPanel, setMediaPanel] = useState<null | (typeof ONBOARDING_MEDIA_CARDS)[number]["id"]>(null);
  const [mediaPanelTestPassed, setMediaPanelTestPassed] = useState(false);
  const [mediaFooterTestBusy, setMediaFooterTestBusy] = useState(false);
  const [playbackWebhookDialog, setPlaybackWebhookDialog] = useState<MediaCardId | null>(null);
  const [mediaRemoveConfirmId, setMediaRemoveConfirmId] = useState<MediaCardId | null>(null);
  const mediaPanelOpenedViaAddRef = useRef(false);
  const mediaPanelSnapshotRef = useRef<Record<string, unknown>>({});
  const handleWizardValueChange = props.onChange;

  const previewMode = Boolean(props.previewMode);
  const canProceed = previewMode
    ? true
    : (() => {
        if (step.key === "welcome" || step.key === "density_search" || step.key === "arr_routing") return true;
        // Folders collects Plex library IDs after Players connects URL/token.
        if (step.key === "paths") {
          return (
            hasLibraryRoot &&
            (!plexEnabled || hasPlexLibraryIds) &&
            (!jellyfinEnabled || hasJellyfinLibraryIds) &&
            (!embyEnabled || hasEmbyLibraryIds)
          );
        }
        if (step.key === "media") return hasConfirmedMediaConnection;
        if (step.key === "arr") return hasConfirmedArrConnection;
        return true;
      })();

  useEffect(() => {
    if (step.key !== "media") {
      setMediaPanel(null);
      setMediaPanelTestPassed(false);
    }
  }, [step.key]);

  useEffect(() => {
    const container = stepContentRef.current;
    if (container) {
      container.scrollTop = 0;
      const inner = container.querySelector("[data-step-scroll]");
      if (inner instanceof HTMLElement) inner.scrollTop = 0;
    }
    window.scrollTo(0, 0);
    document.documentElement.scrollTop = 0;
    document.body.scrollTop = 0;
  }, [props.stepIndex]);

  async function runTest(field: SettingsField): Promise<{ ok: boolean; message: string } | null> {
    const target = URL_TEST_TARGET[field.key];
    if (!target) return null;
    setTestResults((prev) => ({ ...prev, [field.key]: { ok: true, message: "Testing..." } }));
    try {
      const result = await props.onTestConnection({
        service: target.service,
        urlKey: field.key,
        credentialKey: target.credentialKey,
      });
      setTestResults((prev) => ({ ...prev, [field.key]: result }));
      return result;
    } catch (err) {
      const result = {
        ok: false,
        message: err instanceof Error ? err.message : String(err),
      };
      setTestResults((prev) => ({ ...prev, [field.key]: result }));
      return result;
    }
  }

  function handleMediaPanelFieldChange(key: string, value: unknown) {
    setMediaPanelTestPassed(false);
    if (mediaPanel) {
      const c = ONBOARDING_MEDIA_CARDS.find((x) => x.id === mediaPanel);
      const conn = c ? mediaCardConnectionKeys(c) : null;
      if (conn && (key === conn.urlKey || key === conn.credentialKey)) {
        setTestResults((prev) => {
          const next = { ...prev };
          delete next[conn.urlKey];
          return next;
        });
      }
    }
    props.onChange(key, value);
  }

  function handleMediaPanelCancel() {
    if (!mediaPanel) {
      setMediaPanel(null);
      return;
    }
    const card = ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaPanel);
    if (!card) {
      setMediaPanel(null);
      return;
    }
    if (mediaPanelOpenedViaAddRef.current) {
      props.onChange(card.enabledKey, false);
      for (const k of card.keys) {
        props.onChange(k, "");
      }
    } else {
      const snap = mediaPanelSnapshotRef.current;
      for (const [k, v] of Object.entries(snap)) {
        props.onChange(k, v);
      }
    }
    setMediaPanelTestPassed(false);
    setMediaPanel(null);
  }

  function buildStepPartialValues(stepKeys: string[]) {
    const partial: Record<string, unknown> = {};
    for (const key of stepKeys) partial[key] = props.values[key];

    if (step.key === "arr" || step.key === "arr_routing") {
      let movieFallbackForEnable: string[] | null = null;
      let tvFallbackForEnable: string[] | null = null;
      if (canUseRadarrSecondaryBehavior) {
        const movieAlways = resolvePlaceholderAlwaysKeysForUi(
          props.values.MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES,
          props.values.MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES,
          radarrInstances,
          props.values.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
        );
        const movieFallback = resolveAlsoInstanceKeysForUi(
          props.values.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
          radarrInstances,
        ).filter((key) => !movieAlways.includes(key));
        const movieRealAlso = resolveAlsoInstanceKeysForUi(
          props.values.MOVIE_PLAY_REAL_ALSO_INSTANCES,
          radarrInstances,
        );
        partial.MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES = movieAlways;
        partial.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES = movieFallback;
        partial.MOVIE_PLAY_REAL_ALSO_INSTANCES = movieRealAlso;
        partial.MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES = movieAlways;
        movieFallbackForEnable = movieFallback;
      } else {
        delete partial.MOVIE_PLAY_PLACEHOLDER_ALWAYS_INSTANCES;
        delete partial.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES;
        delete partial.MOVIE_PLAY_REAL_ALSO_INSTANCES;
        delete partial.MOVIE_PLAY_PLACEHOLDER_ALSO_INSTANCES;
      }
      if (canUseSonarrSecondaryBehavior) {
        const tvAlways = resolvePlaceholderAlwaysKeysForUi(
          props.values.TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES,
          props.values.TV_PLAY_PLACEHOLDER_ALSO_INSTANCES,
          sonarrInstances,
          props.values.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
        );
        const tvFallback = resolveAlsoInstanceKeysForUi(
          props.values.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES,
          sonarrInstances,
        ).filter((key) => !tvAlways.includes(key));
        const tvRealAlso = resolveAlsoInstanceKeysForUi(
          props.values.TV_PLAY_REAL_ALSO_INSTANCES,
          sonarrInstances,
        );
        partial.TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES = tvAlways;
        partial.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES = tvFallback;
        partial.TV_PLAY_REAL_ALSO_INSTANCES = tvRealAlso;
        partial.TV_PLAY_PLACEHOLDER_ALSO_INSTANCES = tvAlways;
        partial.TV_CROSS_INSTANCE_LOOKAHEAD = tvRealAlso;
        tvFallbackForEnable = tvFallback;
      } else {
        delete partial.TV_PLAY_PLACEHOLDER_ALWAYS_INSTANCES;
        delete partial.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES;
        delete partial.TV_PLAY_REAL_ALSO_INSTANCES;
        delete partial.TV_PLAY_PLACEHOLDER_ALSO_INSTANCES;
        delete partial.TV_CROSS_INSTANCE_LOOKAHEAD;
      }
      if (canUseRadarrSecondaryBehavior || canUseSonarrSecondaryBehavior) {
        const movieFb =
          movieFallbackForEnable ??
          resolveAlsoInstanceKeysForUi(props.values.MOVIE_PLAY_PLACEHOLDER_FALLBACK_INSTANCES, radarrInstances);
        const tvFb =
          tvFallbackForEnable ??
          resolveAlsoInstanceKeysForUi(props.values.TV_PLAY_PLACEHOLDER_FALLBACK_INSTANCES, sonarrInstances);
        partial.ENABLE_PLAYBACK_FALLBACK_SEARCH = movieFb.length > 0 || tvFb.length > 0;
      } else {
        delete partial.ENABLE_PLAYBACK_FALLBACK_SEARCH;
      }
      partial.PLAYBACK_FALLBACK_TIMEOUT_MINUTES = String(props.values.PLAYBACK_FALLBACK_TIMEOUT_MINUTES ?? "").trim() || 30;
      partial.RADARR_SHARED_PLACEHOLDER_CLEANUP = canUseRadarrSecondaryBehavior
        ? sharedPlaceholderCleanupMode(props.values, "RADARR_SHARED_PLACEHOLDER_CLEANUP")
        : "protect_siblings";
      partial.SONARR_SHARED_PLACEHOLDER_CLEANUP = canUseSonarrSecondaryBehavior
        ? sharedPlaceholderCleanupMode(props.values, "SONARR_SHARED_PLACEHOLDER_CLEANUP")
        : "protect_siblings";
    }

    return partial;
  }

  function wizardFieldRow(field: SettingsField, opts?: { density?: boolean }) {
    if (HIDDEN_PLAYBACK_INTERNAL_KEYS.has(field.key) || SETTINGS_UI_HIDDEN_FIELD_KEYS.has(field.key)) return null;
    const density = Boolean(opts?.density);
    const displayValue = props.values[field.key];
    const test = testResults[field.key];
    const testTarget = URL_TEST_TARGET[field.key];
    const focus = getBrandFocusClass(props.brand, wizardUiTheme);
    const statusUpdatesOff = String(props.values.PLACEHOLDER_STATUS_UPDATES ?? "").toUpperCase() === "OFF";
    const projectionFieldLocked = field.key === "PLACEHOLDER_STATUS_PROJECTION_MODE" && statusUpdatesOff;
    const tvPlayMode = String(props.values.TV_PLAY_MODE ?? "episode").trim().toLowerCase();
    const tvDensity = String(props.values.TV_PLACEHOLDER_DENSITY ?? "episode").trim().toLowerCase();
    const lookaheadRangeLocked = field.key === "EPISODES_LOOKAHEAD" && tvPlayMode === "series";
    const densityRetireLocked = field.key === "TV_DENSITY_RETIRE_WHEN" && tvDensity === "episode";
    const parentDisabled = settingsFieldParentDisabled(field, props.values);
    const tmdbConfigured = tmdbApiKeyConfiguredFromSettings(props.payload, props.values);
    const posterLangFeatureOn = posterLanguageFieldsEnabled(props.values);
    const languageFieldLocked = isPosterLanguageDetailKey(field.key) && !posterLangFeatureOn;
    const tmdbKeyMissing =
      (field.key === "POSTER_PRIMARY_SOURCE" && posterLangFeatureOn) ||
      (isPosterLanguageDetailKey(field.key) && posterLangFeatureOn)
        ? !tmdbConfigured
        : false;
    const rowMuted =
      projectionFieldLocked ||
      lookaheadRangeLocked ||
      densityRetireLocked ||
      parentDisabled ||
      languageFieldLocked ||
      tmdbKeyMissing;
    const isNested = settingsFieldIsNested(field);
    const interactionLocked =
      projectionFieldLocked ||
      lookaheadRangeLocked ||
      densityRetireLocked ||
      parentDisabled ||
      languageFieldLocked ||
      tmdbKeyMissing;
    return (
      <div
        key={field.key}
        className={`${isNested ? "pl-8 ml-4 border-l border-[#424753]/40" : ""} ${rowMuted ? "opacity-50" : ""}`}
      >
        {field.key === "POSTER_PRIMARY_SOURCE" && !density ? (
          <PosterLanguageSettingsDescription spacing="wizard" />
        ) : null}
        {field.key === "PREFER_ORIGINAL_POSTER_LANGUAGE" ? (
          <div className="mt-4 pt-4 border-t border-[var(--brand-accent-3)]/30">
            <PosterLanguageTmdbOrderDescription spacing="wizard" />
          </div>
        ) : null}
        {tmdbKeyMissing && field.key === "POSTER_PRIMARY_SOURCE" ? (
          <p className="ui-field-description mb-2 leading-relaxed text-yellow-300/90">
            Needs a TMDB API key (add it under Optional APIs in Settings after setup). Without one,
            Placeholdarr keeps using Radarr/Sonarr posters.
          </p>
        ) : null}
        <label
          className={`block text-[16px] font-semibold text-white font-headline mb-1 ${
            field.key === "POSTER_PRIMARY_SOURCE" && !density ? "mt-3" : ""
          }`}
        >
          {field.label}
        </label>
        {!(lookaheadRangeLocked && field.key === "EPISODES_LOOKAHEAD") &&
          (field.key === "PLACEHOLDER_STATUS_UPDATES" ? (
            <PlaceholderStatusUpdatesDescription spacing="wizard" />
          ) : field.key === "PLACEHOLDER_STATUS_PROJECTION_MODE" ? (
            <ProjectStatusIntoDescription spacing="wizard" />
          ) : field.key === "PLACEHOLDER_POSTER_GRAYSCALE" ? (
            <PosterGrayscaleDescription spacing="wizard" />
          ) : field.key === "PLACEHOLDER_POSTER_BADGE" ? (
            <PosterBadgeDescription spacing="wizard" />
          ) : field.key === "PLACEHOLDER_POSTER_PLACEHOLDER_BANNER" ? (
            <PosterPlaceholderBannerDescription spacing="wizard" />
          ) : field.key === "PLACEHOLDER_POSTER_COMING_SOON_BANNER" ? (
            <ComingSoonPosterBannerDescription spacing="wizard" />
          ) : field.key === "ENABLE_COMING_SOON_COUNTDOWN" ? (
            <ComingSoonCountdownDescription spacing="wizard" />
          ) : field.description && !isPosterLanguageFieldKey(field.key) ? (
            <p className="ui-field-description mb-2 leading-relaxed">{field.description}</p>
          ) : null)}
        {field.type === "task_schedule" ? (
          <TaskScheduleEditor
            value={displayValue}
            disabled={interactionLocked}
            accentHex={accent.hex}
            clockFormat={props.values?.UI_CLOCK_FORMAT}
            fallbackHours={
              field.key === "FULL_SYNC_SCHEDULE"
                ? 168
                : field.key === "LITE_SYNC_SCHEDULE"
                  ? 12
                  : field.key === "CALENDAR_SYNC_SCHEDULE"
                    ? 12
                    : 24
            }
            onChange={(next) => handleWizardValueChange(field.key, next)}
          />
        ) : field.type === "bool" ? (
          <div className="flex flex-wrap items-center gap-3">
          <label className={`flex items-center gap-3 select-none w-fit ${interactionLocked ? "cursor-not-allowed" : "cursor-pointer"}`}>
            <ToggleSwitch
                checked={settingsBoolUiChecked(field, displayValue)}
                onChange={(v) => handleWizardValueChange(field.key, settingsBoolStoredFromUi(field, v))}
              accentHex={accent.hex}
              disabled={interactionLocked}
              ariaLabel={field.label}
            />
              <span
                className={`inline-block min-w-[4.75rem] text-[16px] ${interactionLocked ? "text-slate-500" : "text-slate-300"}`}
              >
                {settingsBoolUiChecked(field, displayValue) ? "Enabled" : "Disabled"}
              </span>
          </label>
            {field.key === "PLACEHOLDER_POSTER_BADGE" ? (
              <BrandSelect
                className="min-w-[9.5rem]"
                size="sm"
                ariaLabel="Badge position"
                disabled={interactionLocked || !settingsBoolUiChecked(field, displayValue)}
                value={(() => {
                  const raw = String(props.values.PLACEHOLDER_POSTER_BADGE_POSITION ?? "bottom_right")
                    .trim()
                    .toLowerCase()
                    .replace(/-/g, "_");
                  return POSTER_BADGE_POSITION_OPTIONS.some((o) => o.value === raw) ? raw : "bottom_right";
                })()}
                onChange={(v) => handleWizardValueChange("PLACEHOLDER_POSTER_BADGE_POSITION", v)}
                options={POSTER_BADGE_POSITION_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
              />
            ) : null}
          </div>
        ) : field.type === "choice" && field.options?.length ? (
          <BrandSelect
            fullWidth
            disabled={interactionLocked}
            value={(() => {
              const raw = String(displayValue ?? field.options[0]?.value ?? "");
              if (field.key === "PLACEHOLDER_STATUS_PROJECTION_MODE" && raw.toLowerCase() === "off") return "summary";
              return raw;
            })()}
            onChange={(v) => handleWizardValueChange(field.key, v)}
            options={field.options.map((opt) => ({ value: opt.value, label: opt.label }))}
          />
        ) : field.type === "string_list" ? (
          <SettingsStringListChips
            value={displayValue}
            disabled={interactionLocked}
            focusClass={focus}
            onChange={(next) => handleWizardValueChange(field.key, next)}
          />
        ) : (
          <div className="flex gap-2">
            <input
              className={`flex-1 min-w-0 bg-[#0f1419] border border-[#424753]/40 rounded-lg px-3 py-2 text-[16px] text-slate-200 placeholder-slate-600 outline-none transition-colors ${focus} ${interactionLocked ? "cursor-not-allowed" : ""}`}
              type={field.type === "int" ? "number" : field.secret ? "password" : "text"}
              disabled={interactionLocked}
              value={String(displayValue ?? "")}
              placeholder={field.secret && field.has_saved_value ? "Saved value retained unless overwritten" : `Enter ${field.label.toLowerCase()}...`}
              onChange={(e) => handleWizardValueChange(field.key, e.target.value)}
              {...settingsIntInputProps(field, handleWizardValueChange)}
            />
            {testTarget && (
              <button type="button" onClick={() => runTest(field)}
                className="flex items-center gap-1.5 px-3 py-2 bg-[#252e3a] hover:bg-[#30353b] border border-[#424753]/40 rounded-lg text-[14px] text-slate-300 font-headline uppercase tracking-wider transition-colors whitespace-nowrap shrink-0">
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>wifi</span>
                Test
              </button>
            )}
          </div>
        )}
        {field.key === "PLACEHOLDER_POSTER_COMING_SOON_BANNER" ? (
          (() => {
            const bannerPositionActive =
              posterOverlaySettingOn(props.values.PLACEHOLDER_POSTER_PLACEHOLDER_BANNER) ||
              posterOverlaySettingOn(props.values.PLACEHOLDER_POSTER_COMING_SOON_BANNER);
            return (
              <div className={`mt-3 ${bannerPositionActive ? "" : "opacity-50"}`}>
                <div className="mb-1 text-[16px] font-semibold text-white font-headline">Position</div>
                <BrandSelect
                  className="min-w-[6.5rem]"
                  size="sm"
                  ariaLabel="Banner position"
                  disabled={!bannerPositionActive}
                  value={String(props.values.PLACEHOLDER_POSTER_BANNER_POSITION ?? "top") === "bottom" ? "bottom" : "top"}
                  onChange={(v) => handleWizardValueChange("PLACEHOLDER_POSTER_BANNER_POSITION", v)}
                  options={POSTER_BANNER_POSITION_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
                />
              </div>
            );
          })()
        ) : null}
        {testTarget ? (
          <div
            className={`mt-2 flex min-h-[2.25rem] items-start gap-1.5 text-[14px] ${
              test && test.message !== "Testing..." ? (test.ok ? "text-green-400" : "text-red-400") : "text-slate-400"
            }`}
            aria-live="polite"
          >
            {test && test.message === "Testing..." ? (
              <>
                <span className="material-symbols-outlined shrink-0 animate-spin" style={{ fontSize: 14 }}>progress_activity</span>
                <span>Testing…</span>
              </>
            ) : test ? (
              <>
                <span className="material-symbols-outlined shrink-0" style={{ fontSize: 14 }}>{test.ok ? "check_circle" : "error"}</span>
                <span className="leading-snug">{test.message}</span>
              </>
            ) : null}
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <>
      <div
        className={`brand-theme-scope theme-dark layout-${props.brand}-dark min-h-screen flex flex-col relative overflow-x-hidden font-brand-body text-slate-200`}
        style={wizardShellStyle}
      >
        <div className="relative z-10 flex flex-1 min-h-0 w-full flex-col items-center pb-5 sm:pb-8">
          <OnboardingWizardHeroBanner footerBlendHex={wizardSemantic.chromePage} />
          {/* One shell width for every step (Appearance needs room for overlay previews). */}
          <div className="flex w-full max-w-5xl flex-1 min-h-0 flex-col px-3">
          <div className="flex flex-1 min-h-0 flex-col rounded-2xl border border-white/10 bg-[#121722]/93 backdrop-blur-md shadow-2xl overflow-hidden max-h-[min(900px,calc(100vh-7rem))]">
        <div className="px-6 sm:px-8 py-4 sm:py-5 border-b border-[#424753]/30 shrink-0">
          {previewMode ? (
            <div className="mb-4 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-[13px] leading-snug text-amber-100/95">
              Preview mode: nothing is saved. Same steps as live setup; your configuration is unchanged.
            </div>
          ) : null}
          <div className="flex w-full items-start">
            {wizardSteps.map((s, i) => {
              const done = i < props.stepIndex;
              const active = i === props.stepIndex;
              const canJumpBack = done && Boolean(props.onGoToStep);
              return (
                <div key={s.key} className="flex min-w-0 flex-1 items-center">
                  <button
                    type="button"
                    disabled={!canJumpBack}
                    onClick={() => props.onGoToStep?.(i)}
                    title={canJumpBack ? `Go back to ${s.name}` : undefined}
                    className={`flex w-full min-w-0 flex-col items-center gap-1 bg-transparent p-0 ${
                      active ? "text-slate-200" : done ? "text-slate-400" : "text-slate-600"
                    } ${canJumpBack ? "cursor-pointer hover:text-slate-200" : "cursor-default"}`}
                  >
                    <div
                      className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-[13px] font-bold font-headline transition-colors sm:h-8 sm:w-8 sm:text-[14px] ${
                        active
                          ? `${FG_ON_ACCENT_TEXT_CLASS} border-[color:color-mix(in_srgb,var(--brand-accent)_55%,#424753)]`
                          : done
                            ? "border-[#424753]/70 bg-[#252e3a] text-slate-300"
                            : "border-[#424753]/40 bg-[#1a2030] text-slate-600"
                      } ${canJumpBack ? "hover:border-slate-400" : ""}`}
                      style={
                        active
                          ? {
                              backgroundColor:
                                "color-mix(in srgb, var(--brand-accent) 78%, #121722)",
                              color: "var(--brand-fg-on-accent)",
                            }
                          : undefined
                      }
                    >
                      {done ? (
                        <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                          check
                        </span>
                      ) : (
                        i + 1
                      )}
                    </div>
                    <span className="w-full px-0.5 text-center text-[10px] font-headline uppercase leading-tight tracking-wide sm:text-[11px]">
                      {s.name}
                    </span>
                  </button>
                  {i < wizardSteps.length - 1 ? (
                    <div
                      className={`mx-1 mb-5 h-px min-w-[0.35rem] flex-1 rounded-full transition-colors sm:mx-2 ${
                        done ? "bg-[#424753]/80" : "bg-[#252e3a]"
                      }`}
                      aria-hidden
                    />
                  ) : null}
                </div>
              );
            })}
          </div>
        </div>

        {/* Fields */}
        <div
          ref={stepContentRef}
          className={
            step.key === "density_search"
              ? "flex flex-1 min-h-0 flex-col overflow-hidden px-6 pt-6 sm:px-8"
              : "px-6 sm:px-8 py-6 overflow-y-auto flex-1 min-h-0"
          }
        >
          {step.key === "density_search" ? (
            <LookaheadDensityPanel
              variant="wizard"
              values={props.values}
              onChange={props.onChange}
              accentHex={accent.hex}
              guide={
                playFirstMode && stepGuides.density_search ? (
                  <StepGuide guide={stepGuides.density_search} />
                ) : null
              }
            />
          ) : (
            <>
          {playFirstMode && step.key !== "welcome" && stepGuides[step.key as keyof typeof stepGuides] ? (
            <StepGuide guide={stepGuides[step.key as keyof typeof stepGuides]} />
          ) : null}
          {step.key === "welcome" ? (
            <WelcomeStep />
          ) : step.key === "paths" ? (
            playFirstMode ? (
            <LibraryPathsForm
              fields={fields}
              values={props.values}
              brand={props.brand}
              themeMode={wizardUiTheme}
              accent={accent}
              layout="wizard"
                hideSectionTitle
              onValueChange={props.onChange}
            />
            ) : (
              <LibraryPathsForm
                fields={fields}
                values={props.values}
                brand={props.brand}
                themeMode={wizardUiTheme}
                accent={accent}
                layout="wizard"
                onValueChange={props.onChange}
              />
            )
          ) : step.key === "arr_routing" ? (
            <div className="space-y-6">
              <div className={`${UI_SECTION_FRAME_CLASS} p-4 space-y-4`}>
                <PlaybackDestFilterControls
                  values={props.values}
                  options={
                    props.payload.playback_dest_options ||
                    playbackDestOptionsFromValues(props.values)
                  }
                  onChange={(key, next) => props.onChange(key, next)}
                />
              </div>
              {needsArrRoutingStep(props.values) ? (
                <ArrMultiInstanceBehaviorStack
                  values={props.values}
                  onChange={props.onChange}
                  brand={props.brand}
                  themeMode={wizardUiTheme}
                  accent={accent}
                  canUseRadarrSecondaryBehavior={canUseRadarrSecondaryBehavior}
                  canUseSonarrSecondaryBehavior={canUseSonarrSecondaryBehavior}
                  canUseAnySecondaryBehavior={canUseAnySecondaryBehavior}
                  radarrInstances={radarrInstances}
                  sonarrInstances={sonarrInstances}
                  stackColumns
                />
              ) : null}
            </div>
          ) : step.key === "media" ? (() => {
            const fieldByKey = new Map(fields.map((f) => [f.key, f]));

            return (
              <div className="space-y-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  {ONBOARDING_MEDIA_CARDS.map((card) => {
                    const enabled = Boolean(props.values[card.enabledKey]);
                    const hasConnection = mediaCardHasStoredConnection(card, props.values);
                    const availableFields = card.keys
                      .map((key) => fieldByKey.get(key))
                      .filter(Boolean) as SettingsField[];
                    const urlField = availableFields.find((f) => URL_TEST_TARGET[f.key]);
                    const urlTest = urlField ? testResults[urlField.key] : undefined;
                    const vis = ONBOARDING_MEDIA_VISUAL[card.id];
                    const address = urlField ? String(props.values[urlField.key] ?? "").trim() : "";
                    const mediaDetailsComplete = mediaCardConnectionDetailsComplete(card, props.values, allSettingsFieldsByKey);

                    return (
                      <div
                        key={card.id}
                        className={`group relative flex min-h-[260px] flex-col ${UI_INTEGRATION_CARD_SURFACE_CLASS} p-6 duration-200 ${hasConnection && !enabled ? "opacity-75" : ""}`}
                      >
                        <div className="flex h-[5.25rem] w-full shrink-0 items-center justify-center" aria-hidden>
                              <div
                            className="flex h-[5.25rem] w-[5.25rem] items-center justify-center rounded-2xl px-2"
                                style={vis.well}
                              >
                            <img
                              src={vis.iconSrc}
                              alt=""
                              decoding="async"
                              className={
                                card.id === "plex"
                                  ? "h-8 w-auto max-h-8 max-w-full object-contain"
                                  : "h-10 w-10 object-contain"
                              }
                              aria-hidden
                            />
                              </div>
                        </div>
                        <h4 className="mt-5 w-full text-center text-[20px] font-bold tracking-tight text-white font-headline">{card.title}</h4>
                        <div className="mt-2 flex min-h-[2.75rem] items-start justify-center">
                          {"note" in card && card.note ? (
                            <p className="text-center text-[13px] leading-snug text-slate-400">{card.note}</p>
                        ) : null}
                        </div>

                        {!hasConnection ? (
                          <button
                            type="button"
                            aria-label={`Connect ${card.title}`}
                            onClick={() => {
                              mediaPanelOpenedViaAddRef.current = true;
                              mediaPanelSnapshotRef.current = snapshotMediaCardValues(card, props.values);
                              props.onChange(card.enabledKey, true);
                              setMediaPanelTestPassed(false);
                              setMediaPanel(card.id);
                            }}
                            className="mt-6 w-full rounded-xl border border-white/20 bg-white/[0.04] py-2.5 text-[16px] font-semibold tracking-wide text-white/95 transition hover:border-white/35 hover:bg-white/[0.09] active:scale-[0.99]"
                          >
                            Connect
                          </button>
                        ) : (
                          <div className="mt-5 flex min-h-0 flex-1 flex-col text-left">
                            {playFirstMode ? null : (
                            <label className="mb-3 flex items-center justify-between gap-3 select-none">
                              <span className="text-[14px] font-semibold text-slate-300">
                                {enabled ? "Enabled" : "Paused"}
                              </span>
                              <ToggleSwitch
                                checked={enabled}
                                onChange={(v) => props.onChange(card.enabledKey, v)}
                                accentHex={accent.hex}
                                size="sm"
                                ariaLabel={`${card.title} ${enabled ? "enabled" : "paused"}`}
                              />
                            </label>
                            )}
                            <div className="min-w-0 rounded-xl border border-white/[0.06] bg-black/20 p-3 text-[13px] leading-snug">
                              {(() => {
                                const line = mediaCardConnectionSummaryLine(card, props.values, address);
                                return (
                                  <>
                                    <p
                                      className={`truncate text-slate-200 ${card.id === "plex" && plexConnectedSummary(props.values).method === "oauth" ? "font-medium" : "font-mono"}`}
                                      title={line.title}
                                    >
                                      {line.primary}
                                    </p>
                                    {line.secondary ? (
                                      <p className="mt-1 truncate font-mono text-[11px] text-slate-500" title={line.secondary}>
                                        {line.secondary}
                                      </p>
                                    ) : null}
                                  </>
                                );
                              })()}
                              </div>
                            <div className="mt-2 flex min-h-[2.5rem] flex-col justify-center text-[14px]">
                              {!playFirstMode && !enabled ? (
                                <p className="ui-field-description">Integration paused. Placeholdarr will not sync to {card.title} until re-enabled.</p>
                              ) : urlTest && !urlTest.ok ? (
                                <p className="text-red-400">{urlTest.message}</p>
                              ) : !mediaDetailsComplete ? (
                                <p className="ui-field-description">
                                  {card.id === "plex"
                                    ? "Sign in with Plex (or add URL and token) in Configure."
                                    : "Add URL and credentials in Configure."}
                                </p>
                              ) : null}
                            </div>
                            <div className="mt-auto flex flex-col gap-2 pt-4">
                              <button
                                type="button"
                                onClick={() => {
                                  mediaPanelOpenedViaAddRef.current = false;
                                  mediaPanelSnapshotRef.current = snapshotMediaCardValues(card, props.values);
                                  const uk = mediaCardConnectionKeys(card)?.urlKey;
                                  if (uk) {
                                    setTestResults((prev) => {
                                      if (!prev[uk]) return prev;
                                      const next = { ...prev };
                                      delete next[uk];
                                      return next;
                                    });
                                  }
                                  setMediaPanelTestPassed(false);
                                  setMediaFooterTestBusy(false);
                                  setMediaPanel(card.id);
                                }}
                                className="w-full rounded-xl border border-white/20 bg-white/[0.04] py-2.5 text-[14px] font-headline font-semibold uppercase tracking-wider text-slate-100 transition hover:border-white/30 hover:bg-white/[0.08]"
                              >
                                Configure
                              </button>
                              {mediaCardPlaybackWebhookConfig(card.id) ? (
                                <button
                                  type="button"
                                  onClick={() => setPlaybackWebhookDialog(card.id)}
                                  className="w-full rounded-xl border border-white/10 bg-transparent py-2.5 text-[14px] font-headline font-semibold uppercase tracking-wider text-slate-400 transition hover:border-white/20 hover:text-slate-200"
                                >
                                  Playback setup
                                </button>
                              ) : null}
                              <p className="text-center text-[12px] text-slate-500">
                                Playback: {mediaCardPlaybackNotifierLabel(card.id, props.values)}
                              </p>
                              <button
                                type="button"
                                onClick={() => setMediaRemoveConfirmId(card.id)}
                                className="text-center text-[13px] font-medium text-slate-500 underline-offset-2 transition hover:text-red-300 hover:underline"
                              >
                                Remove connection
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
              </div>
                {(() => {
                  const remaining = fields.filter(
                    (field) =>
                      !SETTINGS_UI_HIDDEN_FIELD_KEYS.has(field.key) &&
                      !HIDDEN_PLAYBACK_INTERNAL_KEYS.has(field.key) &&
                      !isPlexSectionIdField(field.key) &&
                      !ONBOARDING_MEDIA_CARDS.some((card) =>
                        [card.enabledKey, ...card.keys].includes(field.key),
                      ),
                  );
                  return remaining.length ? (
                    <div className="space-y-4">{remaining.map((field) => wizardFieldRow(field))}</div>
                  ) : null;
                })()}
              </div>
            );
          })() : step.key === "arr" ? (
            playFirstMode ? (
                <ArrInstancesEditor
                  layout="slots"
                  values={props.values}
                  onValueChange={props.onChange}
                  accent={accent}
                  onPrimaryTestStatusChange={(arrType, ok) => {
                    setArrPrimaryTestStatus((prev) => ({ ...prev, [arrType]: ok }));
                  }}
                  onSecondaryTestStatusChange={(arrType, ok) => {
                    setArrSecondaryTestStatus((prev) => ({ ...prev, [arrType]: ok }));
                  }}
                />
            ) : (
            <div className="space-y-6">
              <ArrInstancesEditor
                layout="slots"
                values={props.values}
                onValueChange={props.onChange}
                accent={accent}
                onPrimaryTestStatusChange={(arrType, ok) => {
                  setArrPrimaryTestStatus((prev) => ({ ...prev, [arrType]: ok }));
                }}
                onSecondaryTestStatusChange={(arrType, ok) => {
                  setArrSecondaryTestStatus((prev) => ({ ...prev, [arrType]: ok }));
                }}
              />
              <ArrMultiInstanceBehaviorStack
                values={props.values}
                onChange={props.onChange}
                brand={props.brand}
                themeMode={wizardUiTheme}
                accent={accent}
                canUseRadarrSecondaryBehavior={canUseRadarrSecondaryBehavior}
                canUseSonarrSecondaryBehavior={canUseSonarrSecondaryBehavior}
                canUseAnySecondaryBehavior={canUseAnySecondaryBehavior}
                radarrInstances={radarrInstances}
                sonarrInstances={sonarrInstances}
                stackColumns
              />
                </div>
            )
          ) : !fields.length ? (
            <div className="text-center text-slate-500 text-[16px] py-8">No fields for this step.</div>
          ) : step.key === "look_and_feel" ? (
            (() => {
              const fieldByKey = new Map(fields.map((f) => [f.key, f]));
              const statusFields = fields.filter(
                (f) => f.key === "PLACEHOLDER_STATUS_UPDATES" || f.key === "PLACEHOLDER_STATUS_PROJECTION_MODE",
              );
              const languageFields = POSTER_LANGUAGE_FIELD_KEYS.map((k) => fieldByKey.get(k)).filter(
                Boolean,
              ) as SettingsField[];
              return (
                <div className="space-y-6">
                  <LookAndFeelSectionIntro embedded />
                  {statusFields.length ? (
                    <SettingsDensityFrame
                      legend="Player status"
                      intro={
                        <p>
                          Choose how much request progress Placeholdarr shows in the player while Arr works.
                        </p>
                      }
                    >
                      {statusFields.map((field) => wizardFieldRow(field, { density: true }))}
                    </SettingsDensityFrame>
                  ) : null}
                  {languageFields.length ? (
                    <SettingsDensityFrame
                      legend="Poster language"
                      intro={<PosterLanguageSettingsDescription spacing="wizard" omitHeading />}
                    >
                      {languageFields.map((field) => wizardFieldRow(field, { density: true }))}
                    </SettingsDensityFrame>
                  ) : null}
                  <PosterArtOverlaysBlock values={props.values} accentHex={accent.hex} compact />
                    </div>
              );
            })()
          ) : step.key === "behavior" ? (
            <div className="space-y-6">
              {BEHAVIOR_WIZARD_SECTIONS.map((sectionName) => {
                // Play & search already covers density, search mode, lookahead range, and playback search toggles.
                if (playFirstMode && sectionName === "Density & Lookahead") return null;
                if (playFirstMode && sectionName === "Playback") return null;
                const secFields = fields.filter((f) => {
                  if (f.section !== sectionName) return false;
                  if (playFirstMode && PLAY_STEP_DENSITY_FIELD_KEYS.has(f.key)) return false;
                  if (playFirstMode && PLAY_STEP_PLAYBACK_MODIFIER_KEYS.has(f.key)) return false;
                  return true;
                });
                if (!secFields.length) return null;
                const surfaceClass = WIZARD_ONBOARDING_SECTION_SURFACE_CLASS;
                const fieldsBlock =
                  sectionName === "Library sync" ? (
                    (() => {
                      const { schedule, placeholderRules, tagPolicies } = partitionLibrarySyncFields(secFields);
                      return (
                        <div className="space-y-5">
                          <ScheduleTimezoneNote name={props.payload?.timezone} />
                          {schedule.map((field) => (
                            <Fragment key={field.key}>{wizardFieldRow(field)}</Fragment>
                          ))}
                          {placeholderRules.length ? (
                            <>
                              <PlaceholderRulesIntro spacing="wizard" />
                              {placeholderRules.map((field) => (
                                <Fragment key={field.key}>{wizardFieldRow(field)}</Fragment>
                              ))}
                            </>
                          ) : null}
                          {tagPolicies.length ? (
                            <>
                              <TagPoliciesIntro spacing="wizard" />
                              {tagPolicies.map((field) => (
                                <Fragment key={field.key}>{wizardFieldRow(field)}</Fragment>
                              ))}
                            </>
                          ) : null}
                        </div>
                      );
                    })()
                  ) : (
                    <div className="space-y-5">{secFields.map((field) => wizardFieldRow(field))}</div>
                  );
                return (
                  <div key={sectionName}>
                    <h2 className={ONBOARDING_SECTION_TITLE_CLASS}>{sectionName}</h2>
                    {sectionName === "Density & Lookahead" ? (
                      <div className={surfaceClass}>
                        <LookaheadDensityPanel
                          variant="settings"
                          values={props.values}
                          onChange={props.onChange}
                          accentHex={accent.hex}
                        />
                      </div>
                    ) : sectionName === "Playback" ? (
                      <div className={surfaceClass}>
                        <PlaybackSectionIntro variant="onboarding" embedded />
                        <div className="mt-4 border-t border-[#424753]/25 pt-4">
                          <PlaybackDestFilterControls
                            values={props.values}
                            options={
                              props.payload.playback_dest_options ||
                              playbackDestOptionsFromValues(props.values)
                            }
                            onChange={(key, next) => props.onChange(key, next)}
                            hideHeading
                          />
                          <div className="mt-4 space-y-5">
                            {secFields
                              .filter((field) => !isPlaybackDestFilterKey(field.key))
                              .map((field) => wizardFieldRow(field))}
                          </div>
                        </div>
                      </div>
                    ) : sectionName === "Calendar" ? (
                      <div className={surfaceClass}>
                        <CalendarSectionIntro variant="onboarding" embedded />
                        <div className="mt-4 border-t border-[#424753]/25 pt-4">{fieldsBlock}</div>
                      </div>
                    ) : (
                      <div className={surfaceClass}>{fieldsBlock}</div>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="space-y-5">{fields.map((field) => wizardFieldRow(field))}</div>
          )}
            </>
          )}
        </div>

        {/* Actions */}
        <div className="px-8 py-5 border-t border-[#424753]/30 flex items-center justify-between gap-4">
          <button
            type="button"
            disabled={props.stepIndex <= 0}
            onClick={() => props.onBack()}
            className="px-4 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider border border-[#424753]/50 text-slate-300 hover:bg-[#252e3a] hover:border-[#424753]/80 transition-colors disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-transparent"
          >
            Back
          </button>
          <div className="flex items-center gap-3">
            {props.hasUnsavedChanges && <span className="text-[14px] text-yellow-400 font-headline uppercase tracking-wider">Unsaved changes</span>}
            {props.stepIndex < wizardSteps.length - 1 ? (
              <button
                type="button"
                disabled={!canProceed || stepSaving}
                onClick={async () => {
                  setStepError(null);

                  const stepKeys = keys || [];
                  if (!stepKeys.length) {
                    props.onNext();
                    return;
                  }

                  if (previewMode) {
                    props.onNext();
                    return;
                  }

                  // Build partial payload for this step and save it
                  const partial = buildStepPartialValues(stepKeys);
                  try {
                    setStepSaving(true);
                    const result = await saveSettings(partial, true, {
                      source: "onboarding",
                      stepKey: step.key,
                      stepName: step.name,
                    });
                    if (!result.ok) {
                      const first = Object.entries(result.errors || {})[0];
                      setStepError(first ? `${first[0]}: ${first[1]}` : "Unable to save step settings");
                      setStepSaving(false);
                      return;
                    }
                    // Inform parent to merge baseline and refresh payload
                    await props.onPartialSave?.(result, partial);
                    setStepSaving(false);
                    props.onNext();
                  } catch (err) {
                    setStepSaving(false);
                    setStepError(err instanceof Error ? err.message : String(err));
                  }
                }}
                className={`flex items-center gap-2 px-5 py-2 ${FG_ON_ACCENT_TEXT_CLASS} rounded-lg text-[14px] font-headline uppercase tracking-wider transition-colors disabled:opacity-40 disabled:cursor-not-allowed`}
                style={accentFilledStyle(accent.hex)}
                >
                {previewMode
                  ? "Next"
                  : keys.length
                    ? stepSaving
                      ? "Saving..."
                      : "Save & Continue"
                    : "Continue"}
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>arrow_forward</span>
              </button>
            ) : previewMode ? (
              <button
                type="button"
                onClick={() => props.onExitPreview?.()}
                className="flex items-center gap-2 px-5 py-2 bg-green-600 hover:bg-green-500 text-white rounded-lg text-[14px] font-headline uppercase tracking-wider transition-colors"
              >
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>close</span>
                Exit preview
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void props.onSave?.()}
                className="flex items-center gap-2 px-5 py-2 bg-green-600 hover:bg-green-500 text-white rounded-lg text-[14px] font-headline uppercase tracking-wider transition-colors"
              >
                <span className="material-symbols-outlined" style={{ fontSize: 14 }}>check_circle</span>
                Save &amp; Finish
              </button>
            )}
          </div>
        </div>
        {stepError ? (
          <div className="px-8 pb-4 text-[16px] text-red-400">{stepError}</div>
        ) : null}
          </div>
        </div>
      </div>
      </div>
      {step.key === "media" && mediaPanel ? (() => {
        const card = ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaPanel);
        if (!card || !Boolean(props.values[card.enabledKey])) return null;
        const fieldByKey = new Map(fields.map((f) => [f.key, f]));
        const panelFields = card.keys.map((key) => fieldByKey.get(key)).filter(Boolean) as SettingsField[];
        return (
          <MediaServerConfigModal
            card={card}
            fields={panelFields}
            values={props.values}
            accent={accent}
            focusClass={getBrandFocusClass(props.brand, wizardUiTheme)}
            themeMode={wizardUiTheme}
            isNew={mediaPanelOpenedViaAddRef.current}
            testResults={testResults}
            testBusy={mediaFooterTestBusy}
            testPassed={mediaPanelTestPassed}
            fieldsByKey={allSettingsFieldsByKey}
            onFieldChange={handleMediaPanelFieldChange}
            onCancel={handleMediaPanelCancel}
            onTest={runTest}
            onSave={() => {
              const panelId = mediaPanel;
              const connected = panelId ? ONBOARDING_MEDIA_CARDS.find((c) => c.id === panelId) : undefined;
              const conn = connected ? mediaCardConnectionKeys(connected) : null;
              const cfg = panelId ? mediaCardPlaybackWebhookConfig(panelId) : null;
              const prevUrl = conn ? String(mediaPanelSnapshotRef.current[conn.urlKey] ?? "").trim() : "";
              const newUrl = conn ? String(props.values[conn.urlKey] ?? "").trim() : "";
              const urlChanged =
                normalizeArrInstanceUrlForDedupe(prevUrl) !== normalizeArrInstanceUrlForDedupe(newUrl);
              setMediaPanel(null);
              setMediaPanelTestPassed(false);
              if (cfg && panelId && urlChanged) {
                setPlaybackWebhookDialog(panelId);
              }
            }}
            onTestBusyChange={setMediaFooterTestBusy}
            onTestPassedChange={setMediaPanelTestPassed}
            onReloadSettings={async () => {
              // OAuth complete already persisted; refresh field baselines from server.
              try {
                const payload = await getSettingsCurrent();
                for (const section of payload.sections || []) {
                  for (const field of section.fields || []) {
                    props.onChange(field.key, field.value);
                  }
                }
              } catch {
                /* keep local oauth field writes */
              }
            }}
            overlayClassName={`brand-theme-scope theme-dark layout-${props.brand}-dark`}
            overlayStyle={semanticTokensToCssVars(wizardSemantic) as CSSProperties}
          />
        );
      })() : null}
      {playbackWebhookDialog ? (
        <PlaybackWebhookSetupModal
          cardId={playbackWebhookDialog}
          values={props.values}
          onValueChange={props.onChange}
          onClose={() => setPlaybackWebhookDialog(null)}
          accent={accent}
          displayOrigin={resolveWebhookDisplayOrigin(props.values)}
          webhookApiKey={resolveWebhookApiKey(props.values)}
        />
      ) : null}
      {mediaRemoveConfirmId ? (
        <ConfirmModal
          title={`Remove ${ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaRemoveConfirmId)?.title ?? "media"} connection?`}
          message={mediaCardRemoveConnectionMessage(
            ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaRemoveConfirmId)?.title ?? "This media player",
          )}
          confirmLabel="Remove"
          cancelLabel="Cancel"
          accentHex={accent.hex}
          themeMode={wizardUiTheme}
          onCancel={() => setMediaRemoveConfirmId(null)}
          onConfirm={() => {
            const card = ONBOARDING_MEDIA_CARDS.find((c) => c.id === mediaRemoveConfirmId);
            if (!card) {
              setMediaRemoveConfirmId(null);
              return;
            }
            clearMediaCardConnection(card, props.onChange);
            setMediaPanel((p) => (p === card.id ? null : p));
            setMediaRemoveConfirmId(null);
          }}
        />
      ) : null}
    </>
  );
}
function getActivitySubPage(pathname: string): ActivitySubPage {
  const p = pathname.replace(/\/$/, "") || "/";
  const rest = p.slice("/activity".length) || "/";
  if (rest === "/tasks" || rest.startsWith("/tasks/")) return "tasks";
  if (rest === "/watchlist" || rest.startsWith("/watchlist/")) return "watchlist";
  if (rest === "/operations" || rest.startsWith("/operations/")) return "operations";
  return "placeholders";
}

const COLLECTIONS_RECIPES_PATH = "/collections";
const COLLECTIONS_ORDERING_PATH = "/collections/ordering";
const POSTERS_PATH = "/posters";
const POSTERS_LANGUAGE_PATH = "/posters/language";

function whatsNewNoticeCtas(notice: WhatsNewNotice): { label: string; path: string }[] {
  if (Array.isArray(notice.ctas) && notice.ctas.length) {
    return notice.ctas.filter((cta) => cta.label && cta.path);
  }
  if (notice.cta_path && notice.cta_label) {
    return [{ label: notice.cta_label, path: notice.cta_path }];
  }
  return [];
}

function WhatsNewNoticeBody(props: { body: string }) {
  const blocks: ReactNode[] = [];
  const lines = String(props.body || "").split("\n");
  let listItems: { indent: number; text: string }[] = [];
  let prose: string[] = [];

  const flushProse = () => {
    const text = prose.join("\n").trim();
    prose = [];
    if (!text) return;
    blocks.push(
      <p key={`p-${blocks.length}`} className="text-[16px] text-slate-300 leading-relaxed whitespace-pre-wrap">
        {text}
      </p>,
    );
  };

  const flushList = () => {
    if (!listItems.length) return;
    const items = listItems;
    listItems = [];
    const renderLevel = (start: number, indent: number): { nodes: ReactNode[]; next: number } => {
      const nodes: ReactNode[] = [];
      let i = start;
      while (i < items.length && items[i].indent >= indent) {
        if (items[i].indent > indent) break;
        const text = items[i].text;
        const key = `li-${indent}-${i}`;
        i += 1;
        let nested: ReactNode = null;
        if (i < items.length && items[i].indent > indent) {
          const child = renderLevel(i, items[i].indent);
          nested = <ul className="list-disc pl-5 space-y-1 mt-1">{child.nodes}</ul>;
          i = child.next;
        }
        nodes.push(
          <li key={key} className="leading-relaxed">
            {text}
            {nested}
          </li>,
        );
      }
      return { nodes, next: i };
    };
    const tree = renderLevel(0, items[0].indent);
    blocks.push(
      <ul key={`ul-${blocks.length}`} className="list-disc pl-5 space-y-1 text-[16px] text-slate-300">
        {tree.nodes}
      </ul>,
    );
  };

  for (const line of lines) {
    const match = line.match(/^(\s*)(?:[•\-]|\*)\s+(.*)$/);
    if (match) {
      flushProse();
      listItems.push({ indent: match[1].length, text: match[2] });
      continue;
    }
    flushList();
    prose.push(line);
  }
  flushList();
  flushProse();
  return <div className="space-y-3">{blocks}</div>;
}

function OverlayRecipeStudioRoute(props: {
  recipeId: number;
  fieldValues: FieldValueMap;
  accentHex: string;
  themeMode: ThemeMode;
  onBack: () => void;
}) {
  const [recipe, setRecipe] = useState<OverlayRecipe | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [studioDirty, setStudioDirty] = useState(false);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const isLight = props.themeMode === "light";

  const reload = useCallback(async () => {
    try {
      setRecipe(await fetchOverlayRecipe(props.recipeId));
      setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : String(e));
    }
  }, [props.recipeId]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const layoutJson: RecipeStudioLayout = useMemo(() => {
    const raw = recipe?.layout_json;
    if (raw && typeof raw === "object" && Array.isArray((raw as RecipeStudioLayout).labels)) {
      return {
        labels: (raw as RecipeStudioLayout).labels,
        grayscale: Boolean((raw as RecipeStudioLayout).grayscale),
      };
    }
    return { labels: [], grayscale: false };
  }, [recipe?.layout_json]);

  const onSave = useCallback(
    async (layout: RecipeStudioLayout) => {
      if (!recipe) return;
      const updated = await updateOverlayRecipe(recipe, {
        layout_json: layout as unknown as Record<string, unknown>,
      });
      setRecipe(updated);
    },
    [recipe],
  );

  const requestBack = useCallback(() => {
    if (studioDirty) {
      setLeaveOpen(true);
      return;
    }
    props.onBack();
  }, [props.onBack, studioDirty]);

  const studioBreadcrumb = (currentLabel: string) => (
    <div
      className={`flex flex-wrap items-center gap-3 pb-4 border-b ${isLight ? "border-[#d7e2f0]" : "border-[#424753]/30"}`}
    >
      <button
        type="button"
        onClick={requestBack}
        className={`flex items-center gap-1.5 text-[14px] font-headline uppercase tracking-wider transition-colors ${
          isLight ? "text-slate-500 hover:text-slate-900" : "text-slate-400 hover:text-white"
        }`}
      >
        <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
          arrow_back
        </span>
        Overlays
      </button>
      <span className={isLight ? "text-slate-400" : "text-slate-600"}>/</span>
      <span
        className={`text-[14px] font-headline uppercase tracking-wider truncate max-w-[min(100%,42rem)] ${
          isLight ? "text-slate-700" : "text-slate-300"
        }`}
      >
        {currentLabel}
      </span>
    </div>
  );

  if (loadError) {
    return (
      <div className="space-y-4 min-w-0">
        {studioBreadcrumb("Studio")}
        <p className="text-red-400">{loadError}</p>
      </div>
    );
  }
  if (!recipe) {
    return (
      <div className="space-y-4 min-w-0">
        {studioBreadcrumb("Loading…")}
        <p className={`text-sm ${isLight ? "text-slate-600" : "text-slate-400"}`}>Loading studio…</p>
      </div>
    );
  }

  return (
    <div className="space-y-4 min-w-0">
      {studioBreadcrumb(`Studio · ${recipe.name}`)}
      <PosterArtOverlaysBlock
        values={props.fieldValues}
        accentHex={props.accentHex}
        onStudioDirtyChange={setStudioDirty}
        recipeStudio={{
          recipeId: recipe.id,
          recipeName: recipe.name,
          profileKey: recipe.profile_key,
          layoutJson,
          onSave,
        }}
      />
      {leaveOpen ? (
        <ConfirmModal
          title="Leave without saving?"
          message="You have unsaved layout changes. Leave Studio without saving?"
          confirmLabel="Leave"
          cancelLabel="Stay"
          accentHex={props.accentHex}
          themeMode={props.themeMode}
          onCancel={() => setLeaveOpen(false)}
          onConfirm={() => {
            setLeaveOpen(false);
            setStudioDirty(false);
            props.onBack();
          }}
        />
      ) : null}
    </div>
  );
}

function getCollectionsSubPage(pathname: string): "recipes" | "ordering" {
  const p = pathname.replace(/\/$/, "") || "/";
  const rest = p.slice("/collections".length) || "/";
  // Next Recipes/Ordering are the Collections UI. Legacy /collections/next/* still maps here.
  if (
    rest === "/ordering" ||
    rest.startsWith("/ordering/") ||
    rest === "/next/ordering" ||
    rest.startsWith("/next/ordering/")
  ) {
    return "ordering";
  }
  return "recipes";
}

function getTabFromPath(pathname: string): DashboardTab {
  if (pathname === "/setup" || pathname.startsWith("/setup/")) return "setup";
  if (pathname.startsWith("/library")) return "library";
  if (pathname.startsWith("/activity")) return "activity";
  if (pathname.startsWith("/collections")) return "collections";
  if (pathname.startsWith("/posters") || pathname.startsWith("/poster-art")) return "posters";
  if (pathname.startsWith("/calendar")) return "calendar";
  if (pathname.startsWith("/errors") || pathname.startsWith("/logs")) return "logs";
  if (pathname.startsWith("/settings")) return "settings";
  return "library";
}

function timeUntil(iso: string | null): string {
  if (!iso) return "--";
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return "--";
  const diffMs = t - Date.now();
  if (diffMs <= 0) return "now";
  const mins = Math.floor(diffMs / 60000);
  if (mins < 60) return `in ${mins} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 48) return `in ${hours} hr`;
  const days = Math.floor(hours / 24);
  return `in ${days} day${days === 1 ? "" : "s"}`;
}

function getCurrentMonthToken() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function flattenVisibleCalendarItems(payload: CalendarResponse | null, filters: CalendarFilters) {
  if (!payload) return [] as CalendarDay["items"];

  return payload.weeks.flatMap((week) =>
    week.flatMap((day) => day.items.filter((item) => isCalendarItemVisible(item, filters))),
  );
}

function findCalendarItem(payload: CalendarResponse | null, itemId: string | null) {
  if (!payload || !itemId) return null;

  for (const week of payload.weeks) {
    for (const day of week) {
      const item = day.items.find((entry) => entry.id === itemId);
      if (item) return item;
    }
  }

  return null;
}

function isCalendarItemVisible(item: CalendarDay["items"][number], filters: CalendarFilters) {
  const mediaType = item.media_type || "episode";
  if (!filters.mediaTypes[mediaType]) return false;
  if (mediaType === "movie") {
    const releaseType = item.release_type || "inCinemas";
    return !!filters.releaseTypes[releaseType];
  }
  return true;
}

/** Compare only keys the server persists — ignores client-only wizard keys (e.g. WIZARD_*). */
function settingsValuesDirty(fieldValues: FieldValueMap, baselineValues: FieldValueMap, payload: SettingsPayload | null): boolean {
  if (!payload) {
    return !deepEqualValues(fieldValues, baselineValues);
  }
  const keys = [...new Set(payload.sections.flatMap((section) => section.fields.map((f) => f.key)))];
  const pick = (src: FieldValueMap): FieldValueMap => {
    const out: FieldValueMap = {};
    for (const k of keys) {
      out[k] = src[k];
    }
    return out;
  };
  return !deepEqualValues(pick(fieldValues), pick(baselineValues));
}

function deepEqualValues(a: FieldValueMap, b: FieldValueMap) {
  const aKeys = Object.keys(a).sort();
  const bKeys = Object.keys(b).sort();
  if (aKeys.length !== bKeys.length) return false;
  for (let i = 0; i < aKeys.length; i += 1) {
    if (aKeys[i] !== bKeys[i]) return false;
    const av = normalizeComparable(a[aKeys[i]]);
    const bv = normalizeComparable(b[bKeys[i]]);
    if (av !== bv) return false;
  }
  return true;
}

function normalizeComparable(value: unknown) {
  if (typeof value === "boolean") return value ? "true" : "false";
  if (value === null || value === undefined) return "";
  // Objects (task schedules, etc.) must not use String(obj) → "[object Object]",
  // or dirty detection never sees schedule edits.
  if (typeof value === "object") return stableJsonStringify(value);
  return String(value).trim();
}

/** Deterministic JSON for dirty compares (sorted object keys). */
function stableJsonStringify(value: unknown): string {
  if (value === null || value === undefined) return "null";
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableJsonStringify(item)).join(",")}]`;
  }
  if (typeof value === "object") {
    const obj = value as Record<string, unknown>;
    const keys = Object.keys(obj).sort();
    return `{${keys.map((k) => `${JSON.stringify(k)}:${stableJsonStringify(obj[k])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function timeAgo(iso: string | null) {
  if (!iso) return "--";
  const d = new Date(iso);
  const now = new Date();
  const s = Math.floor((now.getTime() - d.getTime()) / 1000);
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function formatCalendarHeroDateParts(iso: string): { month: string; day: string } | null {
  if (!iso) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) {
    const [y, m, d] = iso.split("-").map(Number);
    const date = new Date(y, m - 1, d);
    return {
      month: date.toLocaleDateString(undefined, { month: "short" }).toUpperCase(),
      day: String(d),
    };
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return {
    month: date.toLocaleDateString(undefined, { month: "short" }).toUpperCase(),
    day: String(date.getDate()),
  };
}

/** Spotlight card: date lives on hero; omit status / reason / redundant counts. */
function formatCalendarSpotlightMeta(item: CalendarDay["items"][number]): Array<{ label: string; value: string }> {
  const bits: Array<{ label: string; value: string }> = [];
  if (item.media_type === "movie" && item.release_type_label) {
    bits.push({
      label: "Release",
      value: item.release_type_label,
    });
  }
  if (typeof item.days_until === "number") {
    const relative =
      item.days_until === 0 ? "Today" : item.days_until === 1 ? "1 day" : `${item.days_until} days`;
    bits.push({ label: "Countdown", value: relative });
  }
  return bits;
}

type CalendarSpotlightEpisodeRow = SeriesEpisodeDetail & { season_number: number };

function collectEpisodesForCalendarDay(
  series: SeriesDetailResponse | null,
  episodeIds: number[],
): CalendarSpotlightEpisodeRow[] {
  if (!series || !episodeIds.length) return [];
  const want = new Set(episodeIds);
  const out: CalendarSpotlightEpisodeRow[] = [];
  for (const season of series.seasons) {
    for (const ep of season.episodes) {
      if (want.has(ep.id)) {
        out.push({ ...ep, season_number: season.season_number });
      }
    }
  }
  out.sort(
    (a, b) => a.season_number - b.season_number || a.episode_number - b.episode_number,
  );
  return out;
}

function formatCalendarItemMeta(item: CalendarDay["items"][number]) {
  const bits: Array<{ label: string; value: string }> = [];
  // Keep day-cell cards intentionally lean: movie cards show only release type.
  if (item.media_type === "movie" && item.release_type_label) {
    bits.push({ label: "Release", value: item.release_type_label });
  }
  return bits;
}

function fieldsForWizardStep(stepKey: string, sections: { name: string; fields: SettingsField[] }[]) {
  if (stepKey === "welcome") {
    return [];
  }
  if (stepKey === "arr_routing") {
    const allKeys = new Set(sections.flatMap((section) => section.fields.map((f) => f.key)));
    const destKeys = PLAYBACK_DEST_FILTER_KEYS.filter((key) => allKeys.has(key));
    // When multi-instance routing UI is shown, persist those keys with this step too.
    const routingKeys = [...allKeys].filter((k) => ARR_BEHAVIOR_KEYS.has(k));
    return [...destKeys, ...routingKeys];
  }
  if (stepKey === "density_search") {
    const allKeys = new Set(sections.flatMap((section) => section.fields.map((f) => f.key)));
    return DENSITY_SEARCH_STEP_KEYS.filter((key) => allKeys.has(key));
  }
  const map: Record<string, string[]> = {};
  sections.forEach((section) => {
    map[section.name] = section.fields.map((f) => f.key);
  });

  const integrations = new Set(map.Integrations || []);
  const mediaIntegrations = new Set([
    ...(map["Media Integrations"] || []),
    ...[...integrations].filter(
      (k) =>
        !isPlexSectionIdField(k) &&
        (k.startsWith("PLEX") ||
          k.startsWith("JELLYFIN") ||
          k.startsWith("EMBY") ||
          k === "ENABLE_PLEX" ||
          k === "ENABLE_JELLYFIN" ||
          k === "ENABLE_EMBY"),
    ),
  ]);
  const arrIntegrations = new Set([
    ...(map["ARR Integrations"] || []),
    ...[...integrations].filter(
      (k) =>
        (k.startsWith("RADARR") || k.startsWith("SONARR") || k === "ARR_INSTANCES_JSON") &&
        !HIDDEN_PLAYBACK_INTERNAL_KEYS.has(k),
    ),
  ]);
  const paths = map.Paths || [];
  const librarySync = map["Library sync"] || [];
  const calendar = map.Calendar || [];
  const lookahead = map["Density & Lookahead"] || [];
  const playback = map.Playback || [];
  const statusUpdates = map["Status Updates"] || [];
  const advanced = map.Advanced || [];
  const arrBehaviorFromArrIntegrations = [...arrIntegrations].filter((k) => ARR_BEHAVIOR_KEYS.has(k));
  const arrBehaviorFromLookahead = lookahead.filter((k) => ARR_BEHAVIOR_KEYS.has(k));
  const arrBehavior = arrBehaviorFromArrIntegrations.length ? arrBehaviorFromArrIntegrations : arrBehaviorFromLookahead;
  const lookaheadNonArr = lookahead.filter((k) => !ARR_BEHAVIOR_KEYS.has(k));

  if (stepKey === "paths") {
    const pathKeys = [...paths];
    const allKeys = new Set(sections.flatMap((section) => section.fields.map((f) => f.key)));
    for (const key of PATH_DEFAULT_PLACEHOLDER_LIBRARY_KEYS) {
      if (allKeys.has(key) && !pathKeys.includes(key)) pathKeys.push(key);
    }
    return pathKeys;
  }
  if (stepKey === "arr") {
    return [
      ...[...arrIntegrations].filter((k) => k.startsWith("RADARR") || k.startsWith("SONARR") || k === "ARR_INSTANCES_JSON"),
      ...arrBehavior,
    ];
  }
  if (stepKey === "media") {
    return [...mediaIntegrations].filter((k) => !isPathsPlaceholderLibraryField(k));
  }
  if (stepKey === "look_and_feel") {
    return [...LOOK_AND_FEEL_FIELD_KEYS];
  }
  const lookAndFeelKeys = new Set<string>(LOOK_AND_FEEL_FIELD_KEYS);
  return [
    ...librarySync,
    ...calendar,
    ...lookaheadNonArr,
    ...playback,
    ...statusUpdates.filter((k) => !lookAndFeelKeys.has(k)),
    ...advanced.filter((k) => !SETTINGS_UI_HIDDEN_FIELD_KEYS.has(k) && !lookAndFeelKeys.has(k)),
  ];
}
