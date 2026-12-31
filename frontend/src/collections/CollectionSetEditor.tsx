import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ThemeMode } from "../brandTypes";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "../brandAccentUi";
import { BrandCheckbox } from "../BrandCheckbox";
import { BrandSelect } from "../BrandSelect";
import {
  checkCollectionTitleConflicts,
  getCollectionBuilderMeta,
  getCollectionTmdbMeta,
  previewCollectionDefinition,
  searchTmdbCompanies,
  type CollectionTitleConflict,
  type RecipeWritePayload,
} from "../api/collections";
import type {
  CollectionActiveWindow,
  CollectionAutoAdd,
  CollectionBuilderMeta,
  CollectionDefinition,
  CollectionPreviewResponse,
  CollectionRecipe,
  CollectionSetCategory,
  CollectionSetConfig,
  CollectionSortOption,
  CollectionTmdbMeta,
  CollectionVisibleOn,
  PlexSectionOption,
} from "../types/api";
import {
  parseTaskSchedule,
  scheduleFromLegacyHours,
  TaskScheduleEditor,
  type TaskScheduleValue,
} from "../settings/TaskScheduleEditor";
import { ToggleSwitch } from "../ToggleSwitch";
import { AutoAddFields, autoAddTargetsReady } from "./AutoAddFields";
import { CollectionThemeProvider, getCollectionTheme } from "./collectionTheme";
import { BuilderShell } from "./next/BuilderShell";
import { ChildCollectionList } from "./next/ChildCollectionList";
import { ChildSwitcher } from "./next/ChildSwitcher";
import { FilmstripPoster, LineupLegend, PreviewDock } from "./next/PreviewDock";
import { PreviewSheet } from "./next/PreviewSheet";
import { buildFilmstrip, filmstripForLibrary } from "./next/filmstrip";

type SetCategory = CollectionSetCategory;

const TMDB_CATEGORIES = new Set<SetCategory>(["tmdb_charts", "tmdb_genre", "tmdb_studio"]);

function isTmdbCategory(cat: SetCategory | null | undefined): boolean {
  return Boolean(cat && TMDB_CATEGORIES.has(cat));
}

const CATALOG_CATEGORY_OPTIONS: {
  value: SetCategory;
  label: string;
  description: string;
  defaultPattern: string;
}[] = [
  {
    value: "genre",
    label: "Genre",
    description: "One collection per genre in your catalog (Radarr / Sonarr genres).",
    defaultPattern: "Genre · {value}",
  },
  {
    value: "decade",
    label: "Decade",
    description: "One collection per decade from title years (1990s, 2000s, …).",
    defaultPattern: "Decade · {value}",
  },
  {
    value: "content_rating",
    label: "Content rating",
    description: "One collection per certification / age rating (PG-13, TV-MA, …). Not critic scores.",
    defaultPattern: "Rated · {value}",
  },
  {
    value: "tag",
    label: "Tag",
    description: "One collection per Radarr/Sonarr tag. Use tags as browsing buckets (Kids, Christmas, …).",
    defaultPattern: "Tag · {value}",
  },
  {
    value: "release_timing",
    label: "Release timing",
    description: "Upcoming and recently released shelves. Pick which release date to base them on.",
    defaultPattern: "{value}",
  },
];

const TMDB_CATEGORY_OPTIONS: {
  value: SetCategory;
  label: string;
  description: string;
  defaultPattern: string;
}[] = [
  {
    value: "tmdb_charts",
    label: "TMDB Charts",
    description: "Live TMDB chart shelves: Trending Today, Trending This Week, Popular, Top Rated, and Upcoming.",
    defaultPattern: "{value}",
  },
  {
    value: "tmdb_genre",
    label: "TMDB Genre",
    description: "One TMDB Discover collection per TMDB genre (uses TMDB TV/movie genres directly, with optional Auto Add).",
    defaultPattern: "{value}",
  },
  {
    value: "tmdb_studio",
    label: "TMDB Studio / Network",
    description: "One TMDB Discover collection per movie studio or TV network, with optional Auto Add to Arr.",
    defaultPattern: "{value}",
  },
];

const ALL_CATEGORY_OPTIONS = [...CATALOG_CATEGORY_OPTIONS, ...TMDB_CATEGORY_OPTIONS];

const RELEASE_TIMING_PRESETS = [
  { id: "upcoming", label: "Upcoming" },
  { id: "this_week", label: "Released this week" },
  { id: "this_month", label: "Released this month" },
  { id: "this_year", label: "Released this year" },
  { id: "this_decade", label: "Released this decade" },
];

const TMDB_CHART_PRESETS_MOVIE = [
  { id: "trending_day", label: "Trending Today" },
  { id: "trending_week", label: "Trending This Week" },
  { id: "popular", label: "Popular Movies" },
  { id: "top_rated", label: "Top Rated Movies" },
  { id: "upcoming", label: "Upcoming Movies" },
];

const TMDB_CHART_PRESETS_SHOW = [
  { id: "trending_day", label: "Trending Today" },
  { id: "trending_week", label: "Trending This Week" },
  { id: "popular", label: "Popular TV" },
  { id: "top_rated", label: "Top Rated TV" },
  { id: "upcoming", label: "On the Air" },
];

const MOVIE_RELEASE_BASES: { value: string; label: string }[] = [
  { value: "theater", label: "Theatrical" },
  { value: "digital", label: "Digital" },
  { value: "physical", label: "Physical" },
];

const SHOW_RELEASE_BASES: { value: string; label: string }[] = [
  { value: "premiered", label: "Series premiere" },
  { value: "latest_episode", label: "Latest episode" },
  { value: "latest_season", label: "Latest season premiere" },
];

const ORIGINAL_LANGUAGE_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "All languages" },
  { value: "en", label: "English (en)" },
  { value: "es", label: "Spanish (es)" },
  { value: "fr", label: "French (fr)" },
  { value: "de", label: "German (de)" },
  { value: "it", label: "Italian (it)" },
  { value: "ja", label: "Japanese (ja)" },
  { value: "ko", label: "Korean (ko)" },
  { value: "zh", label: "Chinese (zh)" },
  { value: "hi", label: "Hindi (hi)" },
  { value: "pt", label: "Portuguese (pt)" },
  { value: "ru", label: "Russian (ru)" },
  { value: "ar", label: "Arabic (ar)" },
  { value: "tr", label: "Turkish (tr)" },
  { value: "sv", label: "Swedish (sv)" },
  { value: "da", label: "Danish (da)" },
  { value: "no", label: "Norwegian (no)" },
  { value: "pl", label: "Polish (pl)" },
  { value: "nl", label: "Dutch (nl)" },
  { value: "th", label: "Thai (th)" },
];

const POPULAR_REGION_CODES = ["US", "GB", "CA", "AU", "DE", "FR", "ES", "IT", "JP", "KR"];

const SORT_OPTIONS_CATALOG: { value: CollectionSortOption; label: string }[] = [
  { value: "title", label: "Title (A-Z)" },
  { value: "release_date", label: "Release date" },
  { value: "latest_aired", label: "Latest aired" },
  { value: "rating", label: "Highest rated" },
  { value: "popularity", label: "Popularity" },
];

const SORT_OPTIONS_TMDB: { value: CollectionSortOption; label: string }[] = [
  { value: "popularity", label: "TMDB popularity / list order" },
  { value: "rating", label: "Highest rated" },
  { value: "release_date", label: "Release date" },
  { value: "title", label: "Title (A-Z)" },
];

function defaultSetConfig(category: SetCategory = "genre"): CollectionSetConfig {
  const meta = ALL_CATEGORY_OPTIONS.find((d) => d.value === category) ?? ALL_CATEGORY_OPTIONS[0];
  const tmdb = isTmdbCategory(category);
  return {
    category: meta.value,
    selection_mode: tmdb ? "include" : "all",
    values: category === "tmdb_charts" ? ["trending_week", "popular", "upcoming"] : [],
    title_pattern: meta.defaultPattern,
    sort: tmdb ? "popularity" : "title",
    limit: tmdb ? 20 : null,
    min_items: 1,
    instance_key: null,
    release_basis: category === "release_timing" ? "theater" : null,
    region: null,
    original_language: null,
    upcoming_days: null,
    upcoming_release_type: null,
  };
}

function setDefinition(
  config: CollectionSetConfig,
  adoptExisting = false,
  visibleOn: CollectionVisibleOn | null = null,
  autoAdd: CollectionAutoAdd | null = null,
  ignoreLookahead = false,
): CollectionDefinition {
  const tmdb = isTmdbCategory(config.category);
  return {
    mode: "collection_set",
    collection_set: config,
    sources: [{ type: "catalog" }],
    filters: [],
    limit: config.limit ?? null,
    sort: config.sort ?? (tmdb ? "popularity" : "title"),
    pins: { include: [], exclude: [] },
    ...(adoptExisting ? { adopt_existing: true } : {}),
    ...(ignoreLookahead ? { ignore_lookahead: true } : {}),
    visible_on: {
      library: Boolean(visibleOn?.library),
      home: Boolean(visibleOn?.home),
      shared: Boolean(visibleOn?.shared),
    },
    ...(tmdb && autoAdd ? { auto_add: autoAdd } : {}),
  };
}

function setCategoryOf(config: CollectionSetConfig | null | undefined): SetCategory | null {
  const raw = config?.category || config?.dimension;
  return raw || null;
}

function isCollectionSetRecipe(recipe: CollectionRecipe | null | undefined): boolean {
  if (!recipe?.definition) return false;
  return (
    recipe.definition.mode === "collection_set" || Boolean(setCategoryOf(recipe.definition.collection_set))
  );
}

export { isCollectionSetRecipe };

export function CollectionSetEditor(props: {
  recipe: CollectionRecipe | null;
  sections: PlexSectionOption[];
  accent: { hex: string; icon: string };
  themeMode: ThemeMode;
  saving: boolean;
  saveError: string | null;
  onSave: (payload: RecipeWritePayload) => void;
  onCancel: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  clockFormat?: string | null;
}) {
  const accentHex = props.accent.hex;
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);
  const existing = props.recipe?.definition?.collection_set;

  const [name, setName] = useState(props.recipe?.name ?? "");
  const [enabled, setEnabled] = useState(props.recipe?.enabled ?? true);
  const [sectionIds, setSectionIds] = useState<number[]>(() => {
    const extras = props.recipe?.plex_section_ids?.filter((id) => Number.isFinite(id) && id >= 1) ?? [];
    if (extras.length) return extras;
    return props.recipe?.plex_section_id ? [props.recipe.plex_section_id] : [];
  });
  const [followGlobalSchedule, setFollowGlobalSchedule] = useState(
    () => props.recipe?.run_schedule == null && props.recipe?.run_interval_hours == null,
  );
  const [runSchedule, setRunSchedule] = useState<TaskScheduleValue>(() => {
    if (props.recipe?.run_schedule && typeof props.recipe.run_schedule === "object") {
      return parseTaskSchedule(props.recipe.run_schedule, 24);
    }
    if (props.recipe?.run_interval_hours != null) {
      return scheduleFromLegacyHours(props.recipe.run_interval_hours);
    }
    return parseTaskSchedule({ enabled: true, mode: "daily", time: "03:00" }, 24);
  });
  const [activeWindow, setActiveWindow] = useState<CollectionActiveWindow | null>(
    props.recipe?.active_window ?? null,
  );
  const [adoptExisting, setAdoptExisting] = useState(Boolean(props.recipe?.definition?.adopt_existing));
  const visibleOn = useMemo<CollectionVisibleOn>(
    () => ({
      library: Boolean(props.recipe?.definition?.visible_on?.library),
      home: Boolean(props.recipe?.definition?.visible_on?.home),
      shared: Boolean(props.recipe?.definition?.visible_on?.shared),
    }),
    [props.recipe?.definition?.visible_on],
  );
  const [autoAdd, setAutoAdd] = useState<CollectionAutoAdd | null>(
    () => props.recipe?.definition?.auto_add ?? null,
  );
  const [ignoreLookahead, setIgnoreLookahead] = useState<boolean>(
    () => Boolean(props.recipe?.definition?.ignore_lookahead),
  );
  const lookaheadTouchedRef = useRef(Boolean(props.recipe));
  const [nameCheck, setNameCheck] = useState<
    | { status: "idle" }
    | { status: "loading" }
    | { status: "ok" }
    | { status: "conflict"; conflicts: CollectionTitleConflict[] }
    | { status: "error"; message: string }
  >({ status: "idle" });
  const [setConfig, setSetConfig] = useState<CollectionSetConfig>(() => {
    const cat = setCategoryOf(existing);
    if (!cat) return defaultSetConfig("genre");
    const { dimension: _legacyDim, ...rest } = existing as CollectionSetConfig;
    return { ...defaultSetConfig(cat), ...rest, category: cat, values: existing?.values ?? [] };
  });

  // Live TMDB company search (movies only, for tmdb_studio).
  const [studioQuery, setStudioQuery] = useState("");
  const [studioResults, setStudioResults] = useState<{ id: number; name: string }[]>([]);
  const [studioSearching, setStudioSearching] = useState(false);

  const tmdbCategory = isTmdbCategory(setConfig.category);

  const snapshot = useMemo(
    () =>
      JSON.stringify({
        name,
        enabled,
        sectionIds,
        runSchedule: followGlobalSchedule ? null : runSchedule,
        activeWindow,
        adoptExisting,
        visibleOn,
        ignoreLookahead,
        autoAdd: tmdbCategory ? autoAdd : null,
        setConfig: {
          category: setConfig.category,
          selection_mode: setConfig.selection_mode,
          values: setConfig.values,
          title_pattern: setConfig.title_pattern,
          sort: setConfig.sort,
          limit: setConfig.limit,
          min_items: setConfig.min_items,
          instance_key: setConfig.instance_key,
          release_basis: setConfig.release_basis,
          region: setConfig.region,
          original_language: setConfig.original_language,
          upcoming_days: setConfig.upcoming_days,
          upcoming_release_type: setConfig.upcoming_release_type,
        },
      }),
    [
      name,
      enabled,
      sectionIds,
      followGlobalSchedule,
      runSchedule,
      activeWindow,
      adoptExisting,
      visibleOn,
      ignoreLookahead,
      autoAdd,
      tmdbCategory,
      setConfig,
    ],
  );
  const initialRef = useRef(snapshot);
  const dirty = snapshot !== initialRef.current;
  useEffect(() => {
    props.onDirtyChange?.(dirty);
  }, [dirty, props.onDirtyChange]);
  useEffect(() => {
    return () => props.onDirtyChange?.(false);
  }, [props.onDirtyChange]);

  useEffect(() => {
    setNameCheck({ status: "idle" });
  }, [sectionIds, setConfig.title_pattern, setConfig.category, setConfig.selection_mode, setConfig.values]);

  const sectionId = sectionIds[0] ?? null;
  const section = useMemo(
    () => props.sections.find((s) => s.id === sectionId) ?? null,
    [props.sections, sectionId],
  );
  const hasLibrary = sectionIds.length > 0;
  const sectionType: "movie" | "show" = section?.type ?? props.recipe?.plex_section_type ?? "movie";
  const selectedLibraries = useMemo(
    () => props.sections.filter((s) => sectionIds.includes(s.id)),
    [props.sections, sectionIds],
  );

  const [builderMeta, setBuilderMeta] = useState<CollectionBuilderMeta | null>(null);
  const [tmdbMeta, setTmdbMeta] = useState<CollectionTmdbMeta | null>(null);
  useEffect(() => {
    if (!hasLibrary) {
      setBuilderMeta(null);
      return;
    }
    getCollectionBuilderMeta(sectionType)
      .then(setBuilderMeta)
      .catch(() => setBuilderMeta(null));
  }, [hasLibrary, sectionType]);
  // TMDB metadata (regions, genres, studios) does not depend on a Plex library, so load it
  // up front. Gating it on a library left the Region menu with only "All regions" and US.
  useEffect(() => {
    const mt = sectionType === "show" ? "tv" : "movie";
    const refreshTmdbMeta = () => {
      getCollectionTmdbMeta(mt, "US")
        .then(setTmdbMeta)
        .catch(() => setTmdbMeta(null));
    };
    refreshTmdbMeta();
    window.addEventListener("focus", refreshTmdbMeta);
    return () => window.removeEventListener("focus", refreshTmdbMeta);
  }, [sectionType]);

  // Debounced TMDB company search for movie studios.
  useEffect(() => {
    if (setConfig.category !== "tmdb_studio" || sectionType !== "movie") {
      setStudioResults([]);
      return;
    }
    const q = studioQuery.trim();
    if (q.length < 2) {
      setStudioResults([]);
      return;
    }
    let cancelled = false;
    setStudioSearching(true);
    const timer = window.setTimeout(() => {
      searchTmdbCompanies(q, 12)
        .then((res) => {
          if (!cancelled) setStudioResults(res.companies ?? []);
        })
        .catch(() => {
          if (!cancelled) setStudioResults([]);
        })
        .finally(() => {
          if (!cancelled) setStudioSearching(false);
        });
    }, 300);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [setConfig.category, sectionType, studioQuery]);

  const catalogOptions = useMemo(() => {
    if (setConfig.category === "genre") {
      return (builderMeta?.genres || []).map((g) => ({ id: g, label: g }));
    }
    if (setConfig.category === "content_rating") {
      return (builderMeta?.certifications || []).map((c) => ({ id: c, label: c }));
    }
    if (setConfig.category === "decade") {
      return (builderMeta?.decades || []).map((d) => ({ id: d, label: d }));
    }
    if (setConfig.category === "release_timing") {
      return RELEASE_TIMING_PRESETS;
    }
    if (setConfig.category === "tag") {
      if (!hasLibrary) return [] as { id: string; label: string }[];
      const key = setConfig.instance_key;
      return (builderMeta?.arr_tags || [])
        .filter((t) => !key || t.instance_key === key)
        .map((t) => ({ id: String(t.tag_id), label: t.label }));
    }
    if (setConfig.category === "tmdb_charts") {
      return sectionType === "show" ? TMDB_CHART_PRESETS_SHOW : TMDB_CHART_PRESETS_MOVIE;
    }
    if (setConfig.category === "tmdb_genre") {
      return (tmdbMeta?.genres || []).map((g) => ({ id: String(g.id), label: g.name }));
    }
    if (setConfig.category === "tmdb_studio") {
      const curated = (tmdbMeta?.studios || []).map((s) => ({
        id: `${s.id}:${s.name}`,
        label: s.name,
      }));
      const seen = new Set(curated.map((c) => c.id.toLowerCase()));
      // Keep any custom searched studios already selected visible as chips.
      const extras: { id: string; label: string }[] = [];
      for (const val of setConfig.values) {
        if (seen.has(val.toLowerCase())) continue;
        const colon = val.indexOf(":");
        if (colon > 0) {
          extras.push({ id: val, label: val.slice(colon + 1) });
          seen.add(val.toLowerCase());
        }
      }
      return [...extras, ...curated];
    }
    return [] as { id: string; label: string }[];
  }, [
    builderMeta,
    tmdbMeta,
    hasLibrary,
    sectionType,
    setConfig.category,
    setConfig.instance_key,
    setConfig.values,
  ]);

  const releaseBasisOptions = sectionType === "show" ? SHOW_RELEASE_BASES : MOVIE_RELEASE_BASES;

  const arrInstances = useMemo(() => {
    if (!hasLibrary) return [];
    const wanted = sectionType === "movie" ? "radarr" : "sonarr";
    return (builderMeta?.instances || []).filter((i) => i.arr_type === wanted);
  }, [builderMeta, hasLibrary, sectionType]);

  useEffect(() => {
    if (setConfig.category !== "tag") return;
    if (!hasLibrary) {
      if (setConfig.instance_key) {
        setSetConfig((prev) => ({ ...prev, instance_key: null, values: [] }));
      }
      return;
    }
    const stillValid = arrInstances.some((i) => i.instance_key === setConfig.instance_key);
    if (stillValid) return;
    setSetConfig((prev) => ({
      ...prev,
      instance_key: arrInstances[0]?.instance_key ?? null,
      values: [],
    }));
  }, [setConfig.category, setConfig.instance_key, arrInstances, hasLibrary]);

  useEffect(() => {
    if (setConfig.category !== "release_timing") return;
    const allowed = new Set(releaseBasisOptions.map((o) => o.value));
    if (!setConfig.release_basis || !allowed.has(setConfig.release_basis)) {
      setSetConfig((prev) => ({
        ...prev,
        release_basis: sectionType === "show" ? "premiered" : "theater",
      }));
    }
  }, [setConfig.category, setConfig.release_basis, sectionType, releaseBasisOptions]);

  const currentDefinition = useMemo(
    () => setDefinition(setConfig, adoptExisting, visibleOn, tmdbCategory ? autoAdd : null, ignoreLookahead),
    [setConfig, adoptExisting, visibleOn, tmdbCategory, autoAdd, ignoreLookahead],
  );
  const autoAddEnabled = Boolean(tmdbCategory && autoAdd?.enabled);
  const previewAutoAdd = useMemo<CollectionAutoAdd | null>(
    () => (autoAddEnabled ? { enabled: true, targets: [], prune_days: 7 } : null),
    [autoAddEnabled],
  );
  const previewDefinition = useMemo(
    () => setDefinition(setConfig, adoptExisting, visibleOn, previewAutoAdd, ignoreLookahead),
    [setConfig, adoptExisting, visibleOn, previewAutoAdd, ignoreLookahead],
  );

  const runCheckNames = async () => {
    if (!sectionId || sectionIds.length === 0) return;
    const pattern = setConfig.title_pattern.trim() || defaultSetConfig(setConfig.category).title_pattern;
    if (!pattern.includes("{value}")) return;
    setNameCheck({ status: "loading" });
    try {
      const { dimension: _omit, ...rest } = setConfig;
      const config: CollectionSetConfig = {
        ...rest,
        category: setConfig.category,
        title_pattern: pattern,
        values: setConfig.selection_mode === "all" ? [] : setConfig.values,
        instance_key: setConfig.category === "tag" ? setConfig.instance_key : null,
        release_basis: setConfig.category === "release_timing" ? setConfig.release_basis : null,
      };
      const result = await checkCollectionTitleConflicts({
        plex_section_id: sectionId,
        plex_section_ids: sectionIds,
        plex_section_type: sectionType,
        collection_title: pattern,
        definition: setDefinition(config, adoptExisting, visibleOn, tmdbCategory ? autoAdd : null),
        recipe_id: props.recipe?.id ?? null,
      });
      const blocking = (result.conflicts || []).filter((c) => c.reason !== "ours");
      if (blocking.length === 0) {
        setNameCheck({ status: "ok" });
        return;
      }
      setNameCheck({ status: "conflict", conflicts: blocking });
    } catch (err) {
      setNameCheck({
        status: "error",
        message: err instanceof Error ? err.message : "Could not check those names",
      });
    }
  };

  // --- Live Set Preview + Selected Child Preview for PreviewDock & PreviewSheet ---
  const [preview, setPreview] = useState<CollectionPreviewResponse | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  const [selectedChildTitle, setSelectedChildTitle] = useState<string | null>(null);
  const [childPreview, setChildPreview] = useState<CollectionPreviewResponse | null>(null);
  const [childPreviewLoading, setChildPreviewLoading] = useState(false);
  const [childPreviewError, setChildPreviewError] = useState<string | null>(null);
  const [focusLibraryId, setFocusLibraryId] = useState<number | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);

  useEffect(() => {
    if (!sectionIds.length) {
      setFocusLibraryId(null);
      return;
    }
    // null means All libraries. A focused library that was deselected falls back to All.
    if (focusLibraryId != null && !sectionIds.includes(focusLibraryId)) {
      setFocusLibraryId(null);
    }
  }, [sectionIds, focusLibraryId]);

  const runPreview = useCallback(async () => {
    if (!sectionId) {
      setPreview(null);
      setPreviewError("Select at least one Plex library");
      return;
    }
    if (setConfig.category === "tag" && !setConfig.instance_key) {
      setPreview(null);
      setPreviewError("Pick a Radarr/Sonarr instance for tag sets");
      return;
    }
    if (setConfig.selection_mode === "include" && setConfig.values.length === 0) {
      setPreview(null);
      setPreviewError(null);
      return;
    }
    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const result = await previewCollectionDefinition({
        plex_section_id: sectionId,
        plex_section_ids: sectionIds,
        plex_section_type: sectionType,
        definition: previewDefinition,
        recipe_id: props.recipe?.id ?? null,
      });
      setPreview(result);
    } catch (err) {
      setPreview(null);
      setPreviewError(err instanceof Error ? err.message : "Preview failed");
    } finally {
      setPreviewLoading(false);
    }
  }, [sectionId, sectionIds, sectionType, setConfig.category, setConfig.instance_key, setConfig.selection_mode, setConfig.values.length, previewDefinition]);

  useEffect(() => {
    if (!sectionId) return;
    const timer = window.setTimeout(() => {
      void runPreview();
    }, 450);
    return () => window.clearTimeout(timer);
  }, [
    sectionId,
    sectionIds,
    setConfig.category,
    setConfig.selection_mode,
    setConfig.values,
    setConfig.title_pattern,
    setConfig.limit,
    setConfig.sort,
    setConfig.min_items,
    setConfig.instance_key,
    setConfig.release_basis,
    setConfig.region,
    setConfig.original_language,
    setConfig.upcoming_days,
    setConfig.upcoming_release_type,
    autoAddEnabled,
    ignoreLookahead,
    runPreview,
  ]);

  const childRows = useMemo(() => preview?.set_collections ?? [], [preview?.set_collections]);

  useEffect(() => {
    if (!childRows.length) {
      setSelectedChildTitle(null);
      return;
    }
    if (!selectedChildTitle || !childRows.some((r) => r.title === selectedChildTitle)) {
      setSelectedChildTitle(childRows[0].title);
    }
  }, [childRows, selectedChildTitle]);

  const selectedChild = useMemo(
    () => childRows.find((r) => r.title === selectedChildTitle) ?? childRows[0] ?? null,
    [childRows, selectedChildTitle],
  );

  // Preview the selected child collection so PreviewDock renders its poster filmstrip + Auto Add lineup.
  useEffect(() => {
    if (!sectionId || !selectedChild?.definition) {
      setChildPreview(null);
      setChildPreviewError(null);
      return;
    }
    let cancelled = false;
    setChildPreviewLoading(true);
    setChildPreviewError(null);
    const childDef: CollectionDefinition = {
      ...selectedChild.definition,
      ...(ignoreLookahead ? { ignore_lookahead: true } : {}),
      ...(previewAutoAdd ? { auto_add: previewAutoAdd } : {}),
    };
    previewCollectionDefinition({
      plex_section_id: sectionId,
      plex_section_ids: sectionIds,
      plex_section_type: sectionType,
      definition: childDef,
      recipe_id: props.recipe?.id ?? null,
    })
      .then((res) => {
        if (!cancelled) setChildPreview(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setChildPreview(null);
          setChildPreviewError(err instanceof Error ? err.message : "Child preview failed");
        }
      })
      .finally(() => {
        if (!cancelled) setChildPreviewLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sectionId, sectionIds, sectionType, selectedChild, previewAutoAdd, ignoreLookahead, props.recipe?.id]);

  const toggleValue = (id: string) => {
    setSetConfig((prev) => {
      const has = prev.values.some((v) => v.toLowerCase() === id.toLowerCase());
      const values = has
        ? prev.values.filter((v) => v.toLowerCase() !== id.toLowerCase())
        : [...prev.values, id];
      return { ...prev, values };
    });
  };

  const addCustomStudio = (company: { id: number; name: string }) => {
    const val = `${company.id}:${company.name}`;
    setSetConfig((prev) => {
      if (prev.values.some((v) => v.toLowerCase() === val.toLowerCase() || v.startsWith(`${company.id}:`))) {
        return prev;
      }
      return {
        ...prev,
        selection_mode: prev.selection_mode === "all" ? "include" : prev.selection_mode,
        values: [...prev.values, val],
      };
    });
    setStudioQuery("");
    setStudioResults([]);
  };

  const autoAddReady = !tmdbCategory || autoAddTargetsReady(autoAdd);
  const canSave =
    name.trim().length > 0 &&
    sectionIds.length > 0 &&
    setConfig.title_pattern.includes("{value}") &&
    (setConfig.selection_mode !== "include" || setConfig.values.length > 0) &&
    (setConfig.category !== "tag" || Boolean(setConfig.instance_key)) &&
    autoAddReady;

  const handleSave = () => {
    if (!canSave || !sectionId) return;
    const pattern = setConfig.title_pattern.trim() || defaultSetConfig(setConfig.category).title_pattern;
    const { dimension: _omitLegacy, ...rest } = setConfig;
    const config: CollectionSetConfig = {
      ...rest,
      category: setConfig.category,
      title_pattern: pattern,
      values: setConfig.selection_mode === "all" ? [] : setConfig.values,
      instance_key: setConfig.category === "tag" ? setConfig.instance_key : null,
      release_basis: setConfig.category === "release_timing" ? setConfig.release_basis : null,
      region: tmdbCategory ? (setConfig.region || null) : null,
      original_language: tmdbCategory ? (setConfig.original_language || null) : null,
    };
    props.onSave({
      name: name.trim(),
      enabled,
      plex_section_id: sectionId,
      plex_section_ids: sectionIds,
      plex_section_type: sectionType,
      collection_title: pattern,
      definition: setDefinition(config, adoptExisting, visibleOn, tmdbCategory ? autoAdd : null, ignoreLookahead),
      run_interval_hours: followGlobalSchedule
        ? null
        : runSchedule.mode === "interval"
          ? runSchedule.interval_hours
          : null,
      run_schedule: followGlobalSchedule ? null : runSchedule,
      active_window: activeWindow,
    });
  };

  const categoryMeta =
    ALL_CATEGORY_OPTIONS.find((d) => d.value === setConfig.category) ?? ALL_CATEGORY_OPTIONS[0];
  const sortOptions = tmdbCategory ? SORT_OPTIONS_TMDB : SORT_OPTIONS_CATALOG;

  const regionSelectOptions = useMemo(() => {
    const raw = tmdbMeta?.regions ?? [];
    const byCode = new Map<string, string>();
    for (const r of raw) {
      const code = String(r.code || "").trim().toUpperCase();
      if (code) byCode.set(code, String(r.name || code));
    }
    const pinned: { value: string; label: string }[] = [];
    const pinnedSet = new Set<string>();
    for (const code of POPULAR_REGION_CODES) {
      const name = byCode.get(code);
      if (name) {
        pinned.push({ value: code, label: `${name} (${code})` });
        pinnedSet.add(code);
      }
    }
    const rest = Array.from(byCode.entries())
      .filter(([code]) => !pinnedSet.has(code))
      .sort((a, b) => a[1].localeCompare(b[1]))
      .map(([code, name]) => ({ value: code, label: `${name} (${code})` }));
    if (!pinned.length && !rest.length) {
      return [
        { value: "", label: "All regions" },
        { value: "US", label: "United States (US)" },
      ];
    }
    return [{ value: "", label: "All regions" }, ...pinned, ...rest];
  }, [tmdbMeta?.regions]);

  const selectCategory = (cat: SetCategory) => {
    setSetConfig((prev) => {
      const defaults = defaultSetConfig(cat);
      return {
        ...defaults,
        selection_mode: isTmdbCategory(cat) ? "include" : prev.selection_mode === "all" ? "all" : prev.selection_mode,
        values: defaults.values,
        instance_key: cat === "tag" ? prev.instance_key || arrInstances[0]?.instance_key || null : null,
        release_basis:
          cat === "release_timing" ? (sectionType === "show" ? "premiered" : "theater") : null,
        region: isTmdbCategory(cat) ? prev.region ?? null : null,
        original_language: isTmdbCategory(cat) ? prev.original_language ?? null : null,
        upcoming_days: cat === "tmdb_charts" ? prev.upcoming_days ?? null : null,
        upcoming_release_type: cat === "tmdb_charts" ? prev.upcoming_release_type ?? null : null,
        managed_by_section: prev.managed_by_section,
      };
    });
  };

  const calendarLookaheadDays = tmdbMeta?.calendar_lookahead_days ?? 30;
  const comingSoonOff = !ignoreLookahead && calendarLookaheadDays === 0;
  const comingSoonUnlimited = ignoreLookahead || calendarLookaheadDays < 0;
  const maxUpcomingDays = comingSoonUnlimited ? 3650 : Math.max(1, calendarLookaheadDays);
  const defaultUpcomingDays =
    calendarLookaheadDays < 0 ? 365 : calendarLookaheadDays === 0 ? 30 : calendarLookaheadDays;
  const preferredMovieReleaseLabel = tmdbMeta?.preferred_movie_release_label ?? "Theater release";
  const storedUpcomingExceedsGlobal =
    !ignoreLookahead &&
    !comingSoonOff &&
    !comingSoonUnlimited &&
    typeof setConfig.upcoming_days === "number" &&
    setConfig.upcoming_days > calendarLookaheadDays;
  const upcomingChartSelected = useMemo(() => {
    if (setConfig.category !== "tmdb_charts") return false;
    if (setConfig.selection_mode === "all") return true;
    const hasUpcoming = setConfig.values.some((v) => v.toLowerCase() === "upcoming");
    return setConfig.selection_mode === "include" ? hasUpcoming : !hasUpcoming;
  }, [setConfig.category, setConfig.selection_mode, setConfig.values]);
  const upcomingTvReleaseTypeOptions = useMemo(
    () => [
      { value: "air_date", label: "Airing episodes" },
      { value: "premiered", label: "Series premiere" },
    ],
    [],
  );

  const uniqueMissingTotal = preview?.missing_from_arr_count ?? 0;
  const wouldAddTotal = preview?.would_add_total ?? 0;
  const dockSummaryExtra = useMemo(() => {
    if (!preview || !childRows.length) return null;
    if (tmdbCategory && autoAdd?.enabled && wouldAddTotal > 0) {
      return `Set total: ${wouldAddTotal} unique to add across ${childRows.length} collection${
        childRows.length === 1 ? "" : "s"
      }`;
    }
    if (tmdbCategory && uniqueMissingTotal > 0) {
      return `Set total: ${uniqueMissingTotal} unique not in catalog`;
    }
    return `${preview.set_built_count ?? childRows.length} of ${childRows.length} collections built`;
  }, [preview, childRows.length, tmdbCategory, autoAdd?.enabled, wouldAddTotal, uniqueMissingTotal]);

  const dockEmptyMessage = !hasLibrary
    ? "Select a Plex library to preview this set."
    : setConfig.selection_mode === "include" && setConfig.values.length === 0
      ? `Pick one or more ${categoryMeta.label.toLowerCase()} values to preview.`
      : preview && !childRows.length
        ? "No collections match these settings yet."
        : null;

  const sheetFilmstripItems = useMemo(
    () => filmstripForLibrary(buildFilmstrip(childPreview), focusLibraryId, sectionIds),
    [childPreview, focusLibraryId, sectionIds],
  );

  const actionButtons = (
    <>
      <button type="button" className={theme.cancelButton} onClick={props.onCancel}>
        Cancel
      </button>
      <button
        type="button"
        disabled={!canSave || props.saving}
        onClick={handleSave}
        className={`rounded-lg px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS} disabled:opacity-40`}
        style={accentFilledStyle(accentHex)}
      >
        {props.saving ? "Saving…" : "Save"}
      </button>
    </>
  );

  const configContent = (
    <div className="flex flex-col gap-4 pb-6">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className={`text-[22px] font-headline uppercase tracking-wider ${theme.heading}`}>
            Collection Set
          </h2>
          <p className={`mt-1 text-[14px] max-w-2xl ${theme.muted}`}>
            Build many Plex collections from one Collection Set. Pick a catalog category or a live TMDB category,
            then sync all selected collections without writing a recipe for each.
          </p>
        </div>
        <div className="flex items-center gap-2">{actionButtons}</div>
      </div>

      {props.saveError ? (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-2.5 text-[14px] text-red-300">
          {props.saveError}
        </div>
      ) : null}

      <div className={`${theme.identityCard} flex flex-col gap-4`}>
        <div className="flex flex-wrap items-start gap-4">
          <div className="flex flex-col gap-1.5 min-w-[16rem]">
            <span className={theme.label}>Plex libraries</span>
            <div className="flex flex-col gap-1 max-h-40 overflow-y-auto pr-1">
              {props.sections.map((s) => {
                const selected = sectionIds.includes(s.id);
                const typeLocked = sectionType && s.type !== sectionType && sectionIds.length > 0;
                return (
                  <label
                    key={s.id}
                    className={`flex items-center gap-2 text-[13px] ${typeLocked ? "opacity-40 pointer-events-none" : "cursor-pointer"} ${theme.label}`}
                  >
                    <BrandCheckbox
                      checked={selected}
                      disabled={typeLocked}
                      size="sm"
                      accentHex={accentHex}
                      ariaLabel={`${s.title} library`}
                      onChange={(next) => {
                        setSectionIds((prev) => {
                          if (!next) return prev.filter((id) => id !== s.id);
                          if (prev.includes(s.id)) return prev;
                          if (prev.length && s.type !== sectionType) return prev;
                          return [...prev, s.id];
                        });
                      }}
                    />
                    <span>
                      {s.title}{" "}
                      <span className="opacity-70">
                        ({s.type === "movie" ? "Movies" : "TV"}, {s.item_count})
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>
          </div>
          <label className={`flex items-center gap-2 ${theme.label}`}>
            Config name
            <input
              className={theme.field}
              style={{ width: 240 }}
              value={name}
              placeholder="e.g. TMDB Charts"
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label className={`flex items-center gap-2 ${theme.label} cursor-pointer select-none`}>
            <span>Enabled (runs on schedule)</span>
            <ToggleSwitch
              checked={enabled}
              onChange={setEnabled}
              accentHex={accentHex}
              ariaLabel="Enable scheduled runs"
            />
          </label>
        </div>
        <p className={`text-[12px] ${theme.muted}`}>
          New collections appear in the library&apos;s Collections tab. To show them on Recommended, Home, or Shared
          Home, use the Ordering page after you create the set.
        </p>
        <div className="space-y-3">
          <div className={`text-[12px] font-headline uppercase tracking-wider ${theme.muted}`}>Schedule</div>
          <TaskScheduleEditor
            value={runSchedule}
            allowFollowGlobal
            followGlobal={followGlobalSchedule}
            onFollowGlobalChange={setFollowGlobalSchedule}
            accentHex={accentHex}
            fallbackHours={24}
            clockFormat={props.clockFormat}
            onChange={setRunSchedule}
          />
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <label className={`flex items-center gap-2 ${theme.label} cursor-pointer select-none`}>
            <span>Seasonal window</span>
            <ToggleSwitch
              checked={activeWindow !== null}
              onChange={(on) =>
                setActiveWindow(on ? { start: "12-01", end: "01-05", when_inactive: "keep" } : null)
              }
              accentHex={accentHex}
              ariaLabel="Seasonal active window"
            />
          </label>
          {activeWindow ? (
            <>
              <label className={`flex items-center gap-2 ${theme.label}`}>
                Start
                <input
                  className={theme.field}
                  style={{ width: 100 }}
                  value={activeWindow.start}
                  placeholder="MM-DD"
                  onChange={(e) => setActiveWindow({ ...activeWindow, start: e.target.value })}
                />
              </label>
              <label className={`flex items-center gap-2 ${theme.label}`}>
                End
                <input
                  className={theme.field}
                  style={{ width: 100 }}
                  value={activeWindow.end}
                  placeholder="MM-DD"
                  onChange={(e) => setActiveWindow({ ...activeWindow, end: e.target.value })}
                />
              </label>
              <label className={`flex items-center gap-2 ${theme.label}`}>
                When inactive
                <BrandSelect
                  triggerClassName="min-w-[8rem] shrink-0"
                  value={activeWindow.when_inactive}
                  options={[
                    { value: "keep", label: "Keep collection as-is" },
                    { value: "clear", label: "Empty the collection" },
                    { value: "delete", label: "Delete the collection" },
                  ]}
                  onChange={(value) =>
                    setActiveWindow({
                      ...activeWindow,
                      when_inactive:
                        value === "delete" ? "delete" : value === "clear" ? "clear" : "keep",
                    })
                  }
                  ariaLabel="When inactive"
                />
              </label>
              {activeWindow.when_inactive === "delete" ? (
                <span className={`text-[12px] font-normal normal-case tracking-normal ${theme.muted}`}>
                  Only collections Placeholdarr owns are deleted.
                </span>
              ) : null}
            </>
          ) : null}
        </div>
      </div>

      <div className={`${theme.blockCard} space-y-3 overflow-hidden p-4`}>
        <div className={theme.blockHeader}>
          <span className="material-symbols-outlined mt-0.5 shrink-0" style={{ fontSize: 16, color: accentHex }} aria-hidden>
            category
          </span>
          <div className="min-w-0 flex-1 space-y-1">
            <div className={theme.blockTitle}>Category</div>
            <div className={theme.blockSubtitle}>{categoryMeta.description}</div>
          </div>
        </div>
        <div className="flex flex-col gap-3">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className={`w-16 shrink-0 text-[11px] font-headline uppercase tracking-wider ${theme.muted}`}>
                Catalog
              </span>
              {CATALOG_CATEGORY_OPTIONS.map((opt) => {
                const active = setConfig.category === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => selectCategory(opt.value)}
                    className={`rounded-lg px-3 py-1.5 text-[13px] border transition-colors ${
                      active ? `${FG_ON_ACCENT_TEXT_CLASS} border-transparent` : theme.chipInactive
                    }`}
                    style={active ? accentFilledStyle(accentHex) : undefined}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span className={`w-16 shrink-0 text-[11px] font-headline uppercase tracking-wider ${theme.muted}`}>
                TMDB
              </span>
              {TMDB_CATEGORY_OPTIONS.map((opt) => {
                const active = setConfig.category === opt.value;
                const label =
                  opt.value === "tmdb_studio"
                    ? sectionType === "show"
                      ? "TMDB Network"
                      : "TMDB Studio"
                    : opt.label;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => selectCategory(opt.value)}
                    className={`rounded-lg px-3 py-1.5 text-[13px] border transition-colors ${
                      active ? `${FG_ON_ACCENT_TEXT_CLASS} border-transparent` : theme.chipInactive
                    }`}
                    style={active ? accentFilledStyle(accentHex) : undefined}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </div>

          {tmdbCategory && tmdbMeta && !tmdbMeta.configured ? (
            <p className="text-[13px] text-amber-300/90">
              TMDB API key is not configured yet. Add one under Settings to use TMDB collection sets.
            </p>
          ) : null}

          {setConfig.category === "tag" ? (
            hasLibrary ? (
              <label className={`flex items-center gap-2 ${theme.label}`}>
                *arr instance
                <BrandSelect
                  triggerClassName="min-w-[8rem] shrink-0"
                  value={setConfig.instance_key ?? ""}
                  options={[
                    { value: "", label: "Select instance…" },
                    ...arrInstances.map((inst) => ({
                      value: inst.instance_key,
                      label: inst.label || inst.instance_key,
                    })),
                  ]}
                  onChange={(value) =>
                    setSetConfig((prev) => ({ ...prev, instance_key: value || null, values: [] }))
                  }
                  ariaLabel="Arr instance"
                />
              </label>
            ) : (
              <p className={`text-[13px] ${theme.muted}`}>
                Select a Plex library first to choose a matching Radarr or Sonarr instance.
              </p>
            )
          ) : null}

          {setConfig.category === "release_timing" ? (
            <label className={`flex items-center gap-2 ${theme.label}`}>
              Based on
              <BrandSelect
                value={setConfig.release_basis ?? (sectionType === "show" ? "premiered" : "theater")}
                options={releaseBasisOptions.map((opt) => ({
                  value: opt.value,
                  label: opt.label,
                }))}
                onChange={(value) => setSetConfig((prev) => ({ ...prev, release_basis: value }))}
                ariaLabel="Based on"
              />
            </label>
          ) : null}

          <div className="flex flex-col gap-1.5">
            <label className={`flex flex-wrap items-center gap-2 ${theme.label}`}>
              Title pattern
              <input
                className={`${theme.field} flex-1`}
                style={{ minWidth: 220 }}
                value={setConfig.title_pattern}
                onChange={(e) => {
                  setSetConfig((prev) => ({ ...prev, title_pattern: e.target.value }));
                  if (adoptExisting) setAdoptExisting(false);
                }}
              />
              <button
                type="button"
                className={theme.cancelButton}
                disabled={
                  sectionIds.length === 0 ||
                  !setConfig.title_pattern.includes("{value}") ||
                  nameCheck.status === "loading"
                }
                onClick={() => void runCheckNames()}
              >
                {nameCheck.status === "loading" ? "Checking…" : "Check names"}
              </button>
            </label>
            {adoptExisting ? (
              <p className="text-[13px] text-amber-300/90 max-w-xl">
                Will adopt existing Plex collections when names match. That reconnects previous Placeholdarr
                collections, or takes over non-Placeholdarr ones. Items that do not match this set will be removed on
                sync.
              </p>
            ) : null}
            {nameCheck.status === "ok" ? (
              <p className="text-[13px] text-emerald-400">Those names are available in the selected libraries.</p>
            ) : null}
            {nameCheck.status === "error" ? (
              <p className="text-[13px] text-red-400">{nameCheck.message}</p>
            ) : null}
            {nameCheck.status === "conflict" ? (
              <div className={`text-[13px] space-y-2 max-w-xl ${theme.muted}`}>
                {nameCheck.conflicts.some((c) => c.reason === "other_recipe") ? (
                  <p className={isLight ? "text-amber-800" : "text-amber-200"}>
                    One or more generated names are already used by another Placeholdarr recipe. Change the pattern or
                    values, or rename the other recipe&apos;s collection first.
                  </p>
                ) : (
                  <p className={isLight ? "text-amber-800" : "text-amber-200"}>
                    One or more generated names are already used. Change the pattern or values, or adopt when you save
                    to reconnect previous Placeholdarr collections (or take over non-Placeholdarr ones). Items that do
                    not match are removed on sync.
                  </p>
                )}
                <ul className="space-y-1 max-h-36 overflow-y-auto">
                  {nameCheck.conflicts.map((c) => (
                    <li key={`${c.section_id}:${c.title}:${c.rating_key || ""}`}>
                      <span className={isLight ? "text-slate-800 font-semibold" : "text-slate-200 font-semibold"}>
                        {c.title}
                      </span>
                      {" · "}
                      {c.section_title}
                      {c.reason === "other_recipe"
                        ? " (owned by another Placeholdarr recipe)"
                        : ` (${c.item_count} item${c.item_count === 1 ? "" : "s"})`}
                    </li>
                  ))}
                </ul>
                {nameCheck.conflicts.every((c) => c.reason !== "other_recipe") ? (
                  <button
                    type="button"
                    className={`px-3 py-1.5 rounded-md text-[12px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
                    style={accentFilledStyle(accentHex)}
                    onClick={() => {
                      setAdoptExisting(true);
                      setNameCheck({ status: "idle" });
                    }}
                  >
                    Adopt when saving
                  </button>
                ) : null}
              </div>
            ) : null}
          </div>
          <p className={`text-[12px] ${theme.muted}`}>
            Use <code className="font-mono">{"{value}"}</code> for the value label. Optional:{" "}
            <code className="font-mono">{"{category}"}</code>.
          </p>

          <label className={`flex items-center gap-2 ${theme.label}`}>
            Values
            <BrandSelect
              triggerClassName="min-w-[8rem] shrink-0"
              value={setConfig.selection_mode}
              options={[
                { value: "all", label: "All values" },
                { value: "include", label: "Only selected values" },
                { value: "exclude", label: "All except selected values" },
              ]}
              onChange={(value) =>
                setSetConfig((prev) => ({
                  ...prev,
                  selection_mode: value as CollectionSetConfig["selection_mode"],
                }))
              }
              ariaLabel="Values"
            />
          </label>

          {setConfig.category === "tmdb_studio" && sectionType === "movie" && setConfig.selection_mode !== "all" ? (
            <div className="space-y-2 max-w-md">
              <div className="flex items-center gap-2">
                <input
                  className={`${theme.field} flex-1`}
                  value={studioQuery}
                  placeholder="Search any TMDB studio (e.g. A24, Pixar, Blumhouse)…"
                  onChange={(e) => setStudioQuery(e.target.value)}
                />
                {studioSearching ? <span className={`text-[12px] ${theme.muted}`}>Searching…</span> : null}
              </div>
              {studioResults.length > 0 ? (
                <div className="flex flex-wrap gap-1.5">
                  {studioResults.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => addCustomStudio(c)}
                      className={`rounded-md px-2.5 py-1 text-[12px] border ${theme.chipInactive}`}
                    >
                      + {c.name}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          {setConfig.selection_mode !== "all" ? (
            <div className="space-y-1.5">
              <div className="flex flex-wrap gap-1.5">
                {catalogOptions.length ? (
                  catalogOptions.map((opt) => {
                    const active = setConfig.values.some((v) => v.toLowerCase() === opt.id.toLowerCase());
                    const isDisabledUpcoming =
                      setConfig.category === "tmdb_charts" &&
                      opt.id.toLowerCase() === "upcoming" &&
                      comingSoonOff;
                    const lockDisabled = isDisabledUpcoming && !active;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        disabled={lockDisabled}
                        title={isDisabledUpcoming ? "Coming Soon is off in Calendar settings" : undefined}
                        onClick={() => toggleValue(opt.id)}
                        className={`rounded-md px-2.5 py-1 text-[12px] border ${
                          lockDisabled
                            ? "opacity-45 cursor-not-allowed " + theme.chipInactive
                            : active
                              ? `${FG_ON_ACCENT_TEXT_CLASS} border-transparent`
                              : theme.chipInactive
                        }`}
                        style={!lockDisabled && active ? accentFilledStyle(accentHex) : undefined}
                      >
                        {opt.label}
                        {isDisabledUpcoming ? " (Coming Soon off)" : ""}
                      </button>
                    );
                  })
                ) : (
                  <span className={`text-[13px] ${theme.muted}`}>
                    No {categoryMeta.label.toLowerCase()} values available yet.
                  </span>
                )}
              </div>
              {setConfig.category === "tmdb_charts" && comingSoonOff ? (
                <p className={`text-[12px] ${theme.muted}`}>
                  Upcoming is unavailable while Coming Soon is off.{" "}
                  <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                    Enable it in Calendar settings
                  </a>
                  .
                </p>
              ) : null}
            </div>
          ) : (
            <div className="space-y-1">
              <p className={`text-[13px] ${theme.muted}`}>
                Will create a collection for each of {catalogOptions.length || "—"}{" "}
                {categoryMeta.label.toLowerCase()}
                {catalogOptions.length === 1 ? "" : "s"}.
              </p>
              {setConfig.category === "tmdb_charts" && comingSoonOff ? (
                <p className={`text-[12px] ${theme.muted}`}>
                  Upcoming is paused while Coming Soon is off.{" "}
                  <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                    Change this in Calendar settings
                  </a>
                  .
                </p>
              ) : null}
            </div>
          )}

          {tmdbCategory ? (
            <div className="space-y-3 pt-1">
              <div className="flex flex-wrap items-center gap-4">
                <label className={`flex items-center gap-2 ${theme.label}`}>
                  Region
                  <BrandSelect
                    triggerClassName="min-w-[11rem] shrink-0"
                    value={setConfig.region ?? ""}
                    options={regionSelectOptions}
                    onChange={(value) =>
                      setSetConfig((prev) => ({ ...prev, region: value || null }))
                    }
                    ariaLabel="TMDB region"
                  />
                </label>
                <label className={`flex items-center gap-2 ${theme.label}`}>
                  Original language
                  <BrandSelect
                    triggerClassName="min-w-[10rem] shrink-0"
                    value={setConfig.original_language ?? ""}
                    options={ORIGINAL_LANGUAGE_OPTIONS}
                    onChange={(value) =>
                      setSetConfig((prev) => ({ ...prev, original_language: value || null }))
                    }
                    ariaLabel="TMDB original language"
                  />
                </label>
              </div>
              <p className={`text-[12px] ${theme.muted}`}>
                {setConfig.category === "tmdb_charts"
                  ? "Region and language apply to Popular, Top Rated, and Upcoming via TMDB Discover. Trending Today and Trending This Week are always global on TMDB."
                  : "Narrows TMDB Discover results by release region and original language."}
              </p>
            </div>
          ) : null}

          <div className={`space-y-2.5 border-t pt-3 ${theme.divider}`}>
            <div className="flex flex-wrap items-center gap-2">
              <span className={theme.label}>Placeholder lookahead</span>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => {
                    lookaheadTouchedRef.current = true;
                    setIgnoreLookahead(false);
                  }}
                  className={`rounded-md border px-2.5 py-1 text-[12px] transition-colors ${
                    !ignoreLookahead
                      ? `${FG_ON_ACCENT_TEXT_CLASS} border-transparent`
                      : theme.chipInactive
                  }`}
                  style={!ignoreLookahead ? accentFilledStyle(accentHex) : undefined}
                >
                  Follow global (
                  {calendarLookaheadDays === 0
                    ? "Off"
                    : calendarLookaheadDays < 0
                      ? "Unlimited"
                      : `${calendarLookaheadDays}d`}
                  )
                </button>
                <button
                  type="button"
                  onClick={() => {
                    lookaheadTouchedRef.current = true;
                    setIgnoreLookahead(true);
                  }}
                  className={`rounded-md border px-2.5 py-1 text-[12px] transition-colors ${
                    ignoreLookahead
                      ? `${FG_ON_ACCENT_TEXT_CLASS} border-transparent`
                      : theme.chipInactive
                  }`}
                  style={ignoreLookahead ? accentFilledStyle(accentHex) : undefined}
                >
                  Match list (ignore global)
                </button>
              </div>
            </div>
            <p className={`text-[12px] ${theme.muted}`}>
              {ignoreLookahead ? (
                "Every title in this set gets a placeholder even outside your global lookahead window (or without a preferred release date yet). Never and monitored rules still apply; TV shows only create the next unaired episode."
              ) : calendarLookaheadDays === 0 ? (
                <>
                  Global Coming Soon is off in{" "}
                  <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                    Calendar settings
                  </a>
                  . Upcoming is paused, and future titles without files stay hidden from Plex.
                </>
              ) : calendarLookaheadDays < 0 ? (
                <>
                  Following global lookahead (unlimited in{" "}
                  <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                    Calendar settings
                  </a>
                  ).
                </>
              ) : (
                <>
                  Only titles releasing within your global {calendarLookaheadDays}-day Coming Soon window get
                  placeholders (
                  <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                    Calendar settings
                  </a>
                  ).
                </>
              )}
            </p>

            {tmdbCategory && upcomingChartSelected ? (
              comingSoonOff ? (
                <p className={`text-[12px] ${theme.muted}`}>
                  Upcoming is paused while Following global (Off). Switch to{" "}
                  <button
                    type="button"
                    className="underline hover:opacity-80"
                    onClick={() => {
                      lookaheadTouchedRef.current = true;
                      setIgnoreLookahead(true);
                    }}
                  >
                    Match list (ignore global)
                  </button>{" "}
                  or enable Coming Soon in{" "}
                  <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                    Calendar settings
                  </a>
                  .
                </p>
              ) : (
                <div className="space-y-1 pt-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={theme.label}>Look at next</span>
                    <input
                      type="number"
                      className={theme.field}
                      style={{ width: 78 }}
                      min={1}
                      max={maxUpcomingDays}
                      placeholder={String(defaultUpcomingDays)}
                      value={setConfig.upcoming_days ?? ""}
                      aria-label="Upcoming lookahead days"
                      onChange={(e) => {
                        const raw = e.target.value.trim();
                        if (!raw) {
                          setSetConfig((prev) => ({ ...prev, upcoming_days: null }));
                          return;
                        }
                        const n = Number(raw);
                        if (Number.isFinite(n) && n >= 1) {
                          setSetConfig((prev) => ({
                            ...prev,
                            upcoming_days: Math.min(maxUpcomingDays, Math.round(n)),
                          }));
                        }
                      }}
                      onBlur={() => {
                        if (
                          !comingSoonUnlimited &&
                          typeof setConfig.upcoming_days === "number" &&
                          setConfig.upcoming_days >= calendarLookaheadDays
                        ) {
                          setSetConfig((prev) => ({ ...prev, upcoming_days: null }));
                        }
                      }}
                    />
                    {sectionType === "show" ? (
                      <>
                        <span className={theme.label}>days based on</span>
                        <BrandSelect
                          triggerClassName="min-w-[10.5rem] shrink-0"
                          value={setConfig.upcoming_release_type ?? "air_date"}
                          options={upcomingTvReleaseTypeOptions}
                          onChange={(value) =>
                            setSetConfig((prev) => ({ ...prev, upcoming_release_type: value || null }))
                          }
                          ariaLabel="Upcoming TV release basis"
                        />
                        <span className={theme.label}>for upcoming titles</span>
                      </>
                    ) : (
                      <>
                        <span className={theme.label}>days for upcoming titles</span>
                        <span className={`text-[12px] ${theme.muted}`}>
                          · Based on {preferredMovieReleaseLabel} (
                          <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                            Settings
                          </a>
                          )
                        </span>
                      </>
                    )}
                  </div>
                  <p className={`text-[12px] ${theme.muted}`}>
                    {ignoreLookahead ? (
                      `Upcoming query window (1 to 3650 days). Leave blank for ${defaultUpcomingDays} days.`
                    ) : storedUpcomingExceedsGlobal ? (
                      <>
                        Effective: {calendarLookaheadDays} days (global). Max {calendarLookaheadDays} days (set in{" "}
                        <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                          Settings
                        </a>
                        ).
                      </>
                    ) : comingSoonUnlimited ? (
                      "Leave blank for 365 days. With Auto Add on, all titles in this window will be added to Arr."
                    ) : (
                      <>
                        Max {calendarLookaheadDays} days while following global (
                        <a href="/settings/calendar" target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80">
                          Settings
                        </a>
                        ). Leave blank to follow global.
                      </>
                    )}
                  </p>
                </div>
              )
            ) : null}
          </div>

          <div className={`flex flex-wrap items-center gap-4 border-t pt-3 ${theme.divider}`}>
            <label className={`flex items-center gap-2 ${theme.label}`}>
              Sort
              <BrandSelect
                value={(setConfig.sort ?? (tmdbCategory ? "popularity" : "title")) as string}
                options={sortOptions}
                onChange={(value) =>
                  setSetConfig((prev) => ({ ...prev, sort: value as CollectionSortOption }))
                }
                ariaLabel="Sort order"
              />
            </label>
            <label className={`flex items-center gap-2 ${theme.label}`}>
              Max items per collection
              <input
                type="number"
                className={theme.field}
                style={{ width: 82 }}
                min={1}
                max={500}
                placeholder={tmdbCategory ? "20" : "All"}
                value={setConfig.limit ?? ""}
                onChange={(e) => {
                  const raw = e.target.value.trim();
                  if (!raw) {
                    setSetConfig((prev) => ({ ...prev, limit: null }));
                    return;
                  }
                  const n = Number(raw);
                  if (Number.isFinite(n) && n >= 1) {
                    setSetConfig((prev) => ({ ...prev, limit: Math.min(500, Math.round(n)) }));
                  }
                }}
              />
            </label>
            <label className={`flex items-center gap-2 ${theme.label}`}>
              Min in Plex
              <input
                type="number"
                className={theme.field}
                style={{ width: 70 }}
                min={0}
                max={100}
                value={setConfig.min_items ?? 1}
                onChange={(e) => {
                  const n = Number(e.target.value);
                  setSetConfig((prev) => ({
                    ...prev,
                    min_items: Number.isFinite(n) && n >= 0 ? Math.min(100, Math.round(n)) : 1,
                  }));
                }}
              />
            </label>
          </div>
        </div>
      </div>

      {tmdbCategory ? (
        <div className={`${theme.blockCard} space-y-3 overflow-hidden p-4`}>
          <div className={theme.blockHeader}>
            <span className="material-symbols-outlined mt-0.5 shrink-0" style={{ fontSize: 16, color: accentHex }} aria-hidden>
              playlist_add
            </span>
            <div className="min-w-0 flex-1 space-y-1">
              <div className={theme.blockTitle}>Auto Add to Arr</div>
              <div className={theme.blockSubtitle}>
                Automatically send missing titles across all selected collections to{" "}
                {sectionType === "movie" ? "Radarr" : "Sonarr"} (deduplicated across the set).
              </div>
            </div>
          </div>
          <AutoAddFields
            definition={currentDefinition}
            sectionType={sectionType}
            accentHex={accentHex}
            onChange={(next) => {
              const turningOn = Boolean(next.enabled) && !autoAdd?.enabled;
              if (turningOn && !lookaheadTouchedRef.current) {
                setIgnoreLookahead(true);
              }
              setAutoAdd(next);
            }}
          />
          {autoAddEnabled && preview && uniqueMissingTotal > 0 ? (
            wouldAddTotal > 0 ? (
              <p className="text-[12px] text-amber-300/90">
                Next sync will add up to {wouldAddTotal} unique missing title{wouldAddTotal === 1 ? "" : "s"} across{" "}
                {childRows.length} collection{childRows.length === 1 ? "" : "s"} (titles shared across multiple
                collections are counted once).
              </p>
            ) : previewLoading ? (
              <p className="text-[12px] text-amber-300/70">
                Calculating unique missing titles across {childRows.length} collection
                {childRows.length === 1 ? "" : "s"}…
              </p>
            ) : null
          ) : null}
        </div>
      ) : null}
    </div>
  );

  return (
    <CollectionThemeProvider value={theme}>
      <BuilderShell
        config={configContent}
        dock={
          <PreviewDock
            themeMode={props.themeMode}
            accentHex={accentHex}
            preview={childPreview}
            loading={previewLoading || childPreviewLoading}
            error={previewError || childPreviewError || preview?.plex_error}
            emptyMessage={dockEmptyMessage}
            notice={childPreview?.placeholders_notice ?? null}
            libraries={selectedLibraries}
            focusLibraryId={focusLibraryId}
            onFocusLibraryChange={setFocusLibraryId}
            summaryExtra={dockSummaryExtra}
            ignoreLookahead={ignoreLookahead}
            outsideLookaheadCount={
              childPreview?.lineup_summary?.outside_lookahead ?? childPreview?.outside_lookahead_count ?? 0
            }
            setOutsideLookaheadCount={preview?.outside_lookahead_count ?? 0}
            onEnableIgnoreLookahead={() => {
              lookaheadTouchedRef.current = true;
              setIgnoreLookahead(true);
            }}
            switcher={
              <ChildSwitcher
                themeMode={props.themeMode}
                rows={childRows}
                selectedTitle={selectedChild?.title ?? null}
                onSelect={setSelectedChildTitle}
                emptyPlaceholder={
                  previewLoading ? "Loading collections…" : "No collections to preview yet"
                }
              />
            }
            onExpand={() => setSheetOpen(true)}
            actions={actionButtons}
          />
        }
        sheet={
          <PreviewSheet
            open={sheetOpen}
            onClose={() => setSheetOpen(false)}
            themeMode={props.themeMode}
            title={name.trim() || "Collection Set preview"}
            headerExtra={
              <button
                type="button"
                className={theme.cancelButton}
                onClick={() => void runPreview()}
                disabled={previewLoading}
              >
                {previewLoading ? "Refreshing…" : "Refresh"}
              </button>
            }
          >
            <div className="grid gap-5 lg:grid-cols-[minmax(18rem,23rem)_minmax(0,1fr)]">
              <div className="flex flex-col gap-3">
                {previewError ? <p className="text-[13px] text-red-400">{previewError}</p> : null}
                <ChildCollectionList
                  themeMode={props.themeMode}
                  accentHex={accentHex}
                  rows={childRows}
                  selectedTitle={selectedChild?.title ?? null}
                  onSelect={setSelectedChildTitle}
                  loading={previewLoading && !childRows.length}
                  isTmdbSet={tmdbCategory}
                  autoAddEnabled={Boolean(tmdbCategory && autoAdd?.enabled)}
                  uniqueMissingTotal={uniqueMissingTotal}
                  wouldAddTotal={wouldAddTotal}
                />
              </div>
              <div className="min-w-0 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className={`text-[16px] font-headline font-bold ${isLight ? "text-slate-900" : "text-white"}`}>
                      {selectedChild?.title ?? "Select a collection"}
                    </div>
                    {selectedChild ? (
                      <div className={`text-[12px] ${theme.muted}`}>
                        In Plex {selectedChild.in_target_library ?? selectedChild.selected}
                        {tmdbCategory && selectedChild.after_filters != null
                          ? ` · Top ${selectedChild.after_filters}`
                          : ""}
                        {tmdbCategory && (selectedChild.missing_from_arr_count ?? 0) > 0
                          ? autoAdd?.enabled
                            ? ` · Will add ${selectedChild.would_add ?? selectedChild.missing_from_arr_count}`
                            : ` · ${selectedChild.missing_from_arr_count} not in catalog`
                          : ""}
                      </div>
                    ) : null}
                  </div>
                </div>
                {childPreview?.lineup?.length && childPreview.lineup_summary ? (
                  <LineupLegend
                    mutedClass={theme.muted}
                    summary={childPreview.lineup_summary}
                    mode={childPreview.lineup_mode}
                  />
                ) : null}
                {childPreviewError ? <p className="text-[13px] text-red-400">{childPreviewError}</p> : null}
                {childPreviewLoading && !sheetFilmstripItems.length ? (
                  <div className="grid grid-cols-[repeat(auto-fill,minmax(6.5rem,1fr))] gap-3">
                    {Array.from({ length: 12 }).map((_, i) => (
                      <div
                        key={i}
                        className={`aspect-[2/3] animate-pulse rounded-md ${theme.posterFallback}`}
                      />
                    ))}
                  </div>
                ) : sheetFilmstripItems.length ? (
                  <div className="grid grid-cols-[repeat(auto-fill,minmax(6.5rem,1fr))] gap-3">
                    {sheetFilmstripItems.map((item) => (
                      <div key={item.key} className="min-w-0">
                        <FilmstripPoster item={item} animate={false} width="100%" isLight={isLight} />
                        <p className={`mt-1 truncate text-[11px] ${theme.muted}`} title={item.title}>
                          {item.title}
                        </p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className={`text-[13px] ${theme.muted}`}>
                    {selectedChild
                      ? "No titles to preview for this collection yet."
                      : "Pick a collection on the left to inspect its titles."}
                  </p>
                )}
              </div>
            </div>
          </PreviewSheet>
        }
      />
    </CollectionThemeProvider>
  );
}
