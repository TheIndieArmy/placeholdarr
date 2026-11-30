import { useCallback, useEffect, useMemo, useState } from "react";
import type { ThemeMode } from "../brandTypes";
import { FG_ON_ACCENT_TEXT_CLASS, accentFilledStyle } from "../brandAccentUi";
import { BrandCheckbox } from "../BrandCheckbox";
import { BrandSelect } from "../BrandSelect";
import {
  applyDiscoverPreset,
  getCollectionBuilderMeta,
  getCollectionPlexSections,
  getCollectionTmdbMeta,
  getDiscoverPresetPreview,
  saveDiscoverLocale,
  type DiscoverPresetShelf,
  type DiscoverShelfLayout,
} from "../api/collections";
import type { CollectionBuilderMeta, PlexSectionOption } from "../types/api";
import { CollectionValueMultiSelect, mergeUniqueSorted } from "./CollectionValueMultiSelect";
import {
  MOVIE_SHELF_ORDER,
  SHOW_SHELF_ORDER,
  sortShelvesByOrder,
  valuesFromStarterPresets,
  type DiscoverStarterPresetKey,
} from "./discoverStarterSets";
import { getCollectionTheme } from "./collectionTheme";
import { CollectionShelfContentsSection } from "./CollectionShelfContentsSection";
import {
  buildAutoAddPayload,
  DEFAULT_AUTO_ADD_MISSING_LIMIT,
  defaultDiscoverAutoAddConfig,
  isCollectionAutoAddReady,
} from "./collectionAutoAddUtils";
import type { CollectionAutoAddConfig } from "../types/api";
import { collectionArrangeSortOptions } from "./collectionArrangeOptions";
import { BuilderSection } from "./next/BuilderSection";
import { StickyActionBar } from "./next/StickyActionBar";
import { discoverDestinationSections, managedRoleLabel } from "./managedSections";
import { CollectionsPostCreatePrompt } from "./next/CollectionsPostCreatePrompt";
import { DiscoverInlineShelfPreview } from "./next/DiscoverInlineShelfPreview";

const LAYOUT_CLASS = "w-full min-w-[max(100%,52rem)] max-w-4xl mx-auto pb-16";

function discoverContentsSummary(
  includeLibrary: boolean,
  libraryLimit: number | null,
  autoAdd: CollectionAutoAddConfig | null,
): string {
  const nonLibraryOn = Boolean(autoAdd?.enabled);
  if (!includeLibrary && !nonLibraryOn) {
    return "Turn on at least one source";
  }
  const parts: string[] = [];
  if (includeLibrary) {
    parts.push(
      libraryLimit != null && libraryLimit > 0 ? `up to ${libraryLimit} in library` : "library titles",
    );
  }
  if (nonLibraryOn) {
    const missingCap = autoAdd?.missing_limit ?? autoAdd?.max_per_run ?? DEFAULT_AUTO_ADD_MISSING_LIMIT;
    parts.push(`up to ${missingCap} not in library`);
  }
  return parts.join(" + ");
}

function arrangeOptionsForShelf(shelf: DiscoverPresetShelf): { value: string; label: string }[] {
  return collectionArrangeSortOptions(shelf.plex_section_type === "show" ? "show" : "movie");
}

/** Prefer a placeholder destination library for Discover. */
function defaultPlaceholderSectionId(sections: PlexSectionOption[], type: "movie" | "show"): number | "" {
  const typed = discoverDestinationSections(sections, type);
  return typed[0]?.id ?? "";
}

function discoverLibraryLabel(
  sections: PlexSectionOption[],
  type: "movie" | "show",
  sectionId: number | "",
): string {
  const dests = discoverDestinationSections(sections, type, sectionId === "" ? [] : [Number(sectionId)]);
  const picked = dests.find((s) => s.id === sectionId) ?? dests[0];
  if (!picked) return "No placeholder library found";
  const role = managedRoleLabel(picked.managed_role);
  return role ? `${picked.title} (${role})` : picked.title;
}

function shelfLabel(shelf: DiscoverPresetShelf): string {
  return shelf.name || shelf.collection_title || shelf.shelf_id;
}

function isTmdbRowShelf(shelf: DiscoverPresetShelf): boolean {
  return shelf.kind !== "collection_set";
}

function shelfSubtext(shelf: DiscoverPresetShelf): string {
  const fromPreset = String(shelf.description || "").trim();
  if (fromPreset) return fromPreset;
  const isSet = shelf.kind === "collection_set";
  if (isSet && shelf.set_category === "genre") {
    return "Discover set: one Plex collection per genre (starter sets or your list).";
  }
  if (isSet && shelf.set_category === "studio") {
    return "Discover set: one Plex collection per studio.";
  }
  if (isSet && shelf.set_category === "network") {
    return "Discover set: one Plex collection per network.";
  }
  return "One TMDB-backed Plex collection synced on a schedule.";
}

const DISCOVER_MOVIE_RELEASE_BASES: { value: string; label: string }[] = [
  { value: "theater", label: "Theatrical" },
  { value: "digital", label: "Digital" },
  { value: "physical", label: "Physical" },
];

const DISCOVER_SHOW_RELEASE_BASES: { value: string; label: string }[] = [
  { value: "premiered", label: "Series premiere" },
  { value: "latest_episode", label: "Latest episode" },
  { value: "latest_season", label: "Latest season premiere" },
];

function releaseBasisOptionsForShelf(shelf: DiscoverPresetShelf): { value: string; label: string }[] {
  return shelf.plex_section_type === "show" ? DISCOVER_SHOW_RELEASE_BASES : DISCOVER_MOVIE_RELEASE_BASES;
}

function defaultReleaseBasisForShelf(
  shelf: DiscoverPresetShelf,
  previewMovieDefault: string | undefined,
): string {
  const fromShelf = String(shelf.default_release_basis || "").trim();
  if (fromShelf) return fromShelf;
  if (shelf.plex_section_type === "movie") {
    return previewMovieDefault || "theater";
  }
  return "premiered";
}

export function DiscoverSetupPanel(props: {
  accent: { hex: string; icon: string };
  themeMode: ThemeMode;
  onDone: () => void;
  onOpenPlexSettings?: () => void;
  onOpenOrdering?: () => void;
  uiVariant?: "classic" | "next";
}) {
  const useNextLayout = props.uiVariant === "next";
  const [previewShelfId, setPreviewShelfId] = useState<string | null>(null);
  const [setChildByShelf, setSetChildByShelf] = useState<Record<string, string>>({});
  const accentHex = props.accent.hex;
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);

  const [sections, setSections] = useState<PlexSectionOption[]>([]);
  const [sectionsError, setSectionsError] = useState<string | null>(null);
  const [sectionsLoaded, setSectionsLoaded] = useState(false);
  const [shelves, setShelves] = useState<DiscoverPresetShelf[]>([]);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [movieSectionId, setMovieSectionId] = useState<number | "">("");
  const [showSectionId, setShowSectionId] = useState<number | "">("");
  const [selectedShelfIds, setSelectedShelfIds] = useState<Set<string>>(new Set());
  const [activeMovieGenrePresets, setActiveMovieGenrePresets] = useState<Set<DiscoverStarterPresetKey>>(
    () => new Set(["popular"]),
  );
  const [activeShowGenrePresets, setActiveShowGenrePresets] = useState<Set<DiscoverStarterPresetKey>>(
    () => new Set(["popular"]),
  );
  const [movieGenreOverride, setMovieGenreOverride] = useState<string[] | null>(null);
  const [showGenreOverride, setShowGenreOverride] = useState<string[] | null>(null);
  const [movieBuilderMeta, setMovieBuilderMeta] = useState<CollectionBuilderMeta | null>(null);
  const [showBuilderMeta, setShowBuilderMeta] = useState<CollectionBuilderMeta | null>(null);
  const [previewTmdbMovieGenres, setPreviewTmdbMovieGenres] = useState<string[]>([]);
  const [previewTmdbShowGenres, setPreviewTmdbShowGenres] = useState<string[]>([]);
  const [genrePresetsMovie, setGenrePresetsMovie] = useState<Partial<Record<DiscoverStarterPresetKey, string[]>> | null>(
    null,
  );
  const [genrePresetsShow, setGenrePresetsShow] = useState<Partial<Record<DiscoverStarterPresetKey, string[]>> | null>(
    null,
  );
  const [postCreatePromptOpen, setPostCreatePromptOpen] = useState(false);
  const [defaultCollectionLimit, setDefaultCollectionLimit] = useState(20);
  const [shelfLayout, setShelfLayout] = useState<Record<string, DiscoverShelfLayout>>({});
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);
  const [autoAddMovie, setAutoAddMovie] = useState<CollectionAutoAddConfig | null>(null);
  const [autoAddShow, setAutoAddShow] = useState<CollectionAutoAddConfig | null>(null);
  const [movieIncludeLibrary, setMovieIncludeLibrary] = useState(false);
  const [movieLibraryLimit, setMovieLibraryLimit] = useState<number | null>(20);
  const [showIncludeLibrary, setShowIncludeLibrary] = useState(false);
  const [showLibraryLimit, setShowLibraryLimit] = useState<number | null>(20);
  const [studioPresetsMovie, setStudioPresetsMovie] = useState<Partial<Record<DiscoverStarterPresetKey, string[]>> | null>(
    null,
  );
  const [networkPresetsShow, setNetworkPresetsShow] = useState<Partial<Record<DiscoverStarterPresetKey, string[]>> | null>(
    null,
  );
  const [activeMovieStudioPresets, setActiveMovieStudioPresets] = useState<Set<DiscoverStarterPresetKey>>(
    () => new Set(["popular"]),
  );
  const [activeShowNetworkPresets, setActiveShowNetworkPresets] = useState<Set<DiscoverStarterPresetKey>>(
    () => new Set(["popular"]),
  );
  const [movieStudioOverride, setMovieStudioOverride] = useState<string[] | null>(null);
  const [showNetworkOverride, setShowNetworkOverride] = useState<string[] | null>(null);
  const [discoverRegion, setDiscoverRegion] = useState("US");
  const [discoverLanguage, setDiscoverLanguage] = useState("");
  const [discoverRegionOptions, setDiscoverRegionOptions] = useState<{ value: string; label: string }[]>([
    { value: "ALL", label: "All regions" },
    { value: "US", label: "United States (US)" },
  ]);
  const [discoverLanguageOptions, setDiscoverLanguageOptions] = useState<{ value: string; label: string }[]>([
    { value: "", label: "All languages" },
    { value: "en", label: "English (en)" },
  ]);
  const [discoverLocaleSaving, setDiscoverLocaleSaving] = useState(false);
  const [discoverLocaleError, setDiscoverLocaleError] = useState<string | null>(null);

  const discoverLocaleKey = `${discoverRegion}:${discoverLanguage}`;

  const discoverLocaleSummary = useMemo(() => {
    const regionLabel =
      discoverRegionOptions.find((o) => o.value === discoverRegion)?.label ??
      (discoverRegion === "ALL" ? "All regions" : discoverRegion);
    const languageLabel =
      discoverLanguageOptions.find((o) => o.value === discoverLanguage)?.label ??
      (discoverLanguage ? discoverLanguage : "All languages");
    return `${regionLabel} · ${languageLabel}`;
  }, [discoverRegion, discoverLanguage, discoverRegionOptions, discoverLanguageOptions]);

  const plexReady = sectionsLoaded && !sectionsError && sections.length > 0;
  const expandedShelfId = previewShelfId;

  const movieShelves = useMemo(
    () => sortShelvesByOrder(
      shelves.filter((s) => s.plex_section_type === "movie"),
      MOVIE_SHELF_ORDER,
    ),
    [shelves],
  );
  const showShelves = useMemo(
    () => sortShelvesByOrder(
      shelves.filter((s) => s.plex_section_type === "show"),
      SHOW_SHELF_ORDER,
    ),
    [shelves],
  );
  const movieRowShelves = useMemo(() => movieShelves.filter((s) => s.kind === "recipe"), [movieShelves]);
  const movieSetShelves = useMemo(() => movieShelves.filter((s) => s.kind === "collection_set"), [movieShelves]);
  const showRowShelves = useMemo(() => showShelves.filter((s) => s.kind === "recipe"), [showShelves]);
  const showSetShelves = useMemo(() => showShelves.filter((s) => s.kind === "collection_set"), [showShelves]);

  const movieGenresShelf = useMemo(
    () => movieShelves.find((s) => s.set_category === "genre"),
    [movieShelves],
  );
  const showGenresShelf = useMemo(
    () => showShelves.find((s) => s.set_category === "genre"),
    [showShelves],
  );
  const movieStudiosShelf = useMemo(
    () => movieShelves.find((s) => s.set_category === "studio"),
    [movieShelves],
  );
  const showNetworksShelf = useMemo(
    () => showShelves.find((s) => s.set_category === "network"),
    [showShelves],
  );

  const movieGenresSelected = movieGenresShelf ? selectedShelfIds.has(movieGenresShelf.shelf_id) : false;
  const showGenresSelected = showGenresShelf ? selectedShelfIds.has(showGenresShelf.shelf_id) : false;
  const movieStudiosSelected = movieStudiosShelf ? selectedShelfIds.has(movieStudiosShelf.shelf_id) : false;
  const showNetworksSelected = showNetworksShelf ? selectedShelfIds.has(showNetworksShelf.shelf_id) : false;

  const movieGenreOptions = useMemo(
    () => mergeUniqueSorted(previewTmdbMovieGenres, movieBuilderMeta?.genres),
    [previewTmdbMovieGenres, movieBuilderMeta?.genres],
  );
  const showGenreOptions = useMemo(
    () => mergeUniqueSorted(previewTmdbShowGenres, showBuilderMeta?.genres),
    [previewTmdbShowGenres, showBuilderMeta?.genres],
  );

  const movieGenreValues = useMemo(() => {
    if (movieGenreOverride) return movieGenreOverride;
    return valuesFromStarterPresets(activeMovieGenrePresets, genrePresetsMovie, movieGenreOptions, []);
  }, [movieGenreOverride, activeMovieGenrePresets, genrePresetsMovie, movieGenreOptions]);
  const showGenreValues = useMemo(() => {
    if (showGenreOverride) return showGenreOverride;
    return valuesFromStarterPresets(activeShowGenrePresets, genrePresetsShow, showGenreOptions, []);
  }, [showGenreOverride, activeShowGenrePresets, genrePresetsShow, showGenreOptions]);

  const movieStudioOptions = useMemo(() => movieStudiosShelf?.selectable_values ?? [], [movieStudiosShelf]);
  const showNetworkOptions = useMemo(() => showNetworksShelf?.selectable_values ?? [], [showNetworksShelf]);
  const movieStudioValues = useMemo(() => {
    if (movieStudioOverride) return movieStudioOverride;
    return valuesFromStarterPresets(activeMovieStudioPresets, studioPresetsMovie, movieStudioOptions, []);
  }, [movieStudioOverride, activeMovieStudioPresets, studioPresetsMovie, movieStudioOptions]);
  const showNetworkValues = useMemo(() => {
    if (showNetworkOverride) return showNetworkOverride;
    return valuesFromStarterPresets(activeShowNetworkPresets, networkPresetsShow, showNetworkOptions, []);
  }, [showNetworkOverride, activeShowNetworkPresets, networkPresetsShow, showNetworkOptions]);
  const movieShelfSelected = useMemo(
    () => movieShelves.some((s) => selectedShelfIds.has(s.shelf_id)),
    [movieShelves, selectedShelfIds],
  );
  const showShelfSelected = useMemo(
    () => showShelves.some((s) => selectedShelfIds.has(s.shelf_id)),
    [showShelves, selectedShelfIds],
  );

  useEffect(() => {
    if (!plexReady) return;
    if (autoAddMovie == null) {
      setAutoAddMovie(defaultDiscoverAutoAddConfig());
    }
    if (autoAddShow == null) {
      setAutoAddShow(defaultDiscoverAutoAddConfig());
    }
  }, [plexReady, autoAddMovie, autoAddShow]);

  const persistDiscoverLocale = useCallback(async (region: string, language: string) => {
    setDiscoverLocaleSaving(true);
    setDiscoverLocaleError(null);
    try {
      await saveDiscoverLocale({ region, original_language: language });
    } catch (err) {
      setDiscoverLocaleError(err instanceof Error ? err.message : "Could not save discover locale");
    } finally {
      setDiscoverLocaleSaving(false);
    }
  }, []);

  useEffect(() => {
    getCollectionPlexSections()
      .then((payload) => {
        setSections(payload.sections);
        setSectionsError(null);
      })
      .catch((err) => {
        setSections([]);
        setSectionsError(err instanceof Error ? err.message : "Plex libraries unavailable");
      })
      .finally(() => setSectionsLoaded(true));

    void getDiscoverPresetPreview()
      .then((preview) => {
        const list = preview.shelves?.length ? preview.shelves : [];
        setShelves(list);
        const layout: Record<string, DiscoverShelfLayout> = {};
        const capDefault = preview.default_limit ?? 20;
        const movieBasisDefault = preview.default_movie_release_basis;
        for (const s of list) {
          const setSort = s.kind === "collection_set" ? "popularity" : String(s.default_sort || "popularity");
          const row: DiscoverShelfLayout = {
            sort: setSort,
            limit: Number(s.default_limit ?? capDefault),
          };
          if (s.release_basis_configurable) {
            row.release_basis = defaultReleaseBasisForShelf(s, movieBasisDefault);
          }
          layout[s.shelf_id] = row;
        }
        setShelfLayout(layout);
        setPreviewError(null);
        if (preview.discover_region != null) {
          setDiscoverRegion(String(preview.discover_region).trim() || "US");
        }
        if (preview.discover_original_language != null) {
          setDiscoverLanguage(String(preview.discover_original_language).trim());
        }
        if (preview.discover_region_options?.length) {
          setDiscoverRegionOptions(preview.discover_region_options);
        }
        if (preview.discover_language_options?.length) {
          setDiscoverLanguageOptions(preview.discover_language_options);
        }
        const defaultSelected = new Set(
          list.filter((s) => s.kind !== "collection_set").map((s) => s.shelf_id),
        );
        setSelectedShelfIds(defaultSelected);
        setPreviewTmdbMovieGenres(preview.tmdb_genres?.movie || []);
        setPreviewTmdbShowGenres(preview.tmdb_genres?.show || []);
        setGenrePresetsMovie(preview.genre_presets?.movie || null);
        setGenrePresetsShow(preview.genre_presets?.show || null);
        setStudioPresetsMovie(preview.studio_presets || null);
        setNetworkPresetsShow(preview.network_presets || null);
        if (preview.default_limit) setDefaultCollectionLimit(preview.default_limit);
      })
      .catch((err) => {
        setPreviewError(err instanceof Error ? err.message : "Failed to load Discover preset");
      });
  }, []);

  useEffect(() => {
    if (!plexReady) return;
    void Promise.all([
      getCollectionBuilderMeta("movie"),
      getCollectionBuilderMeta("show"),
      getCollectionTmdbMeta("movie", "US").catch(() => null),
      getCollectionTmdbMeta("tv", "US").catch(() => null),
    ]).then(([movieMeta, showMeta, tmdbMovie, tmdbTv]) => {
      setMovieBuilderMeta(movieMeta);
      setShowBuilderMeta(showMeta);
      if (tmdbMovie?.genres?.length) {
        const names = tmdbMovie.genres.map((g) => g.name).filter(Boolean);
        setPreviewTmdbMovieGenres((prev) => mergeUniqueSorted(prev, names));
      }
      if (tmdbTv?.genres?.length) {
        const names = tmdbTv.genres.map((g) => g.name).filter(Boolean);
        setPreviewTmdbShowGenres((prev) => mergeUniqueSorted(prev, names));
      }
    });
  }, [plexReady]);

  useEffect(() => {
    if (movieSectionId === "" && sections.length) {
      setMovieSectionId(defaultPlaceholderSectionId(sections, "movie"));
    }
    if (showSectionId === "" && sections.length) {
      setShowSectionId(defaultPlaceholderSectionId(sections, "show"));
    }
  }, [sections, movieSectionId, showSectionId]);

  useEffect(() => {
    const movieDests = discoverDestinationSections(sections, "movie", movieSectionId === "" ? [] : [Number(movieSectionId)]);
    if (movieSectionId !== "" && movieDests.length && !movieDests.some((s) => s.id === movieSectionId)) {
      setMovieSectionId(movieDests[0]?.id ?? "");
    }
    const showDests = discoverDestinationSections(sections, "show", showSectionId === "" ? [] : [Number(showSectionId)]);
    if (showSectionId !== "" && showDests.length && !showDests.some((s) => s.id === showSectionId)) {
      setShowSectionId(showDests[0]?.id ?? "");
    }
  }, [sections, movieSectionId, showSectionId]);

  const toggleShelf = useCallback((shelfId: string) => {
    setSelectedShelfIds((prev) => {
      const next = new Set(prev);
      if (next.has(shelfId)) next.delete(shelfId);
      else next.add(shelfId);
      return next;
    });
  }, []);

  const toggleAllForType = useCallback((type: "movie" | "show", on: boolean) => {
    const ids = shelves.filter((s) => s.plex_section_type === type).map((s) => s.shelf_id);
    setSelectedShelfIds((prev) => {
      const next = new Set(prev);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }, [shelves]);

  const reviewMovieCount = movieShelves.filter((s) => selectedShelfIds.has(s.shelf_id)).length;
  const reviewShowCount = showShelves.filter((s) => selectedShelfIds.has(s.shelf_id)).length;

  const movieAutoAddOk = !movieShelfSelected || isCollectionAutoAddReady(autoAddMovie);
  const showAutoAddOk = !showShelfSelected || isCollectionAutoAddReady(autoAddShow);
  const movieContentsOk = true;
  const showContentsOk = true;

  const discoverContents = useMemo(() => {
    const out: Record<string, { include_library: boolean; library_limit: number | null }> = {};
    if (movieShelfSelected) {
      out.movie = { include_library: false, library_limit: null };
    }
    if (showShelfSelected) {
      out.show = { include_library: false, library_limit: null };
    }
    return Object.keys(out).length ? out : null;
  }, [
    movieShelfSelected,
    showShelfSelected,
    movieIncludeLibrary,
    movieLibraryLimit,
    showIncludeLibrary,
    showLibraryLimit,
  ]);

  const canApply =
    plexReady &&
    selectedShelfIds.size > 0 &&
    (!movieShelfSelected || movieSectionId !== "") &&
    (!showShelfSelected || showSectionId !== "") &&
    (!movieGenresSelected || movieGenreValues.length > 0) &&
    (!showGenresSelected || showGenreValues.length > 0) &&
    (!movieStudiosSelected || movieStudioValues.length > 0) &&
    (!showNetworksSelected || showNetworkValues.length > 0) &&
    movieAutoAddOk &&
    showAutoAddOk &&
    movieContentsOk &&
    showContentsOk;

  const handleApply = async () => {
    if (!canApply) return;
    setApplying(true);
    setApplyError(null);
    const set_values: Record<string, string[]> = {};
    if (movieGenresShelf && movieGenresSelected) {
      set_values[movieGenresShelf.shelf_id] = movieGenreValues;
    }
    if (showGenresShelf && showGenresSelected) {
      set_values[showGenresShelf.shelf_id] = showGenreValues;
    }
    if (movieStudiosShelf && movieStudiosSelected) {
      set_values[movieStudiosShelf.shelf_id] = movieStudioValues;
    }
    if (showNetworksShelf && showNetworksSelected) {
      set_values[showNetworksShelf.shelf_id] = showNetworkValues;
    }
    try {
      const auto_add: Record<string, unknown> = {};
      const moviePayload = buildAutoAddPayload(autoAddMovie);
      const showPayload = buildAutoAddPayload(autoAddShow);
      if (moviePayload) auto_add.movie = moviePayload;
      if (showPayload) auto_add.show = showPayload;

      await applyDiscoverPreset({
        movie_section_id: movieShelfSelected ? Number(movieSectionId) : null,
        show_section_id: showShelfSelected ? Number(showSectionId) : null,
        shelf_ids: [...selectedShelfIds],
        set_values: Object.keys(set_values).length ? set_values : undefined,
        apply_row_order: false,
        auto_add: Object.keys(auto_add).length ? auto_add : undefined,
        contents: discoverContents ?? undefined,
        shelf_layout: Object.fromEntries(
          [...selectedShelfIds].map((id) => {
            const row = shelfLayout[id];
            const shelf = shelves.find((s) => s.shelf_id === id);
            const presetSort = String(shelf?.default_sort || "source_order");
            const entry: DiscoverShelfLayout = {
              sort:
                shelf?.kind === "collection_set"
                  ? "popularity"
                  : isTmdbRowShelf(shelf!) && presetSort === "source_order"
                    ? "source_order"
                    : row?.sort || presetSort,
              limit: row?.limit ?? defaultCollectionLimit,
            };
            if (shelf?.release_basis_configurable && row?.release_basis) {
              entry.release_basis = row.release_basis;
            }
            return [id, entry];
          }),
        ),
      });
      setPostCreatePromptOpen(true);
    } catch (err) {
      setApplyError(err instanceof Error ? err.message : "Discover preset apply failed");
    } finally {
      setApplying(false);
    }
  };

  const setValuesForShelf = useCallback(
    (shelf: DiscoverPresetShelf): string[] | undefined => {
      if (shelf.kind !== "collection_set") return undefined;
      if (shelf.set_category === "genre") {
        return shelf.plex_section_type === "show" ? showGenreValues : movieGenreValues;
      }
      if (shelf.set_category === "studio") return movieStudioValues;
      if (shelf.set_category === "network") return showNetworkValues;
      return undefined;
    },
    [movieGenreValues, showGenreValues, movieStudioValues, showNetworkValues],
  );

  if (!sectionsLoaded) {
    return (
      <div className={LAYOUT_CLASS}>
        <p className={theme.muted}>Loading Discover setup…</p>
      </div>
    );
  }

  if (!plexReady) {
    return (
      <div className={LAYOUT_CLASS}>
        <h1 className={`text-[28px] font-black font-headline ${isLight ? "text-slate-900" : "text-white"}`}>
          Discover setup
        </h1>
        <p className={`mt-3 text-[14px] ${theme.muted}`}>
          Connect Plex before creating Discover collections.
        </p>
        {sectionsError ? <p className={`mt-2 text-[13px] text-amber-600`}>{sectionsError}</p> : null}
        {props.onOpenPlexSettings ? (
          <button
            type="button"
            className={`mt-4 rounded-lg px-4 py-2 text-[14px] font-headline uppercase tracking-wider ${FG_ON_ACCENT_TEXT_CLASS}`}
            style={accentFilledStyle(accentHex)}
            onClick={() => props.onOpenPlexSettings?.()}
          >
            Connect Plex
          </button>
        ) : null}
      </div>
    );
  }

  const selectClass = `rounded-lg border px-2 py-1.5 text-[14px] w-full max-w-md ${
    isLight ? "border-slate-200 bg-white" : "border-[#424753] bg-[#12161f]"
  }`;

  function renderShelfControls(shelf: DiscoverPresetShelf, className: string) {
    const releaseBasisConfigurable = Boolean(shelf.release_basis_configurable);
    const releaseBasisOptions = releaseBasisOptionsForShelf(shelf);
    const tmdbRow = isTmdbRowShelf(shelf);
    const discoverSet = shelf.kind === "collection_set";
    return (
            <div className={className}>
              {!tmdbRow && !discoverSet ? (
              <label className={`flex flex-col gap-0.5 text-[11px] ${theme.label}`}>
                Arrange by
                <BrandSelect
                  triggerClassName="min-w-[10rem]"
                  value={shelfLayout[shelf.shelf_id]?.sort ?? "popularity"}
                  options={arrangeOptionsForShelf(shelf)}
                  onChange={(value) =>
                    setShelfLayout((prev) => ({
                      ...prev,
                      [shelf.shelf_id]: {
                        ...prev[shelf.shelf_id],
                        sort: value,
                        limit: prev[shelf.shelf_id]?.limit ?? defaultCollectionLimit,
                      },
                    }))
                  }
                  ariaLabel={`Arrange by for ${shelfLabel(shelf)}`}
                />
              </label>
              ) : null}
              {releaseBasisConfigurable ? (
                <label className={`flex flex-col gap-0.5 text-[11px] ${theme.label}`}>
                  Sort aired dates by
                  <BrandSelect
                    triggerClassName="min-w-[9rem]"
                    value={
                      shelfLayout[shelf.shelf_id]?.release_basis ??
                      defaultReleaseBasisForShelf(shelf, undefined)
                    }
                    options={releaseBasisOptions}
                    onChange={(value) =>
                      setShelfLayout((prev) => ({
                        ...prev,
                        [shelf.shelf_id]: {
                          ...prev[shelf.shelf_id],
                          sort: prev[shelf.shelf_id]?.sort ?? String(shelf.default_sort || "popularity"),
                          limit: prev[shelf.shelf_id]?.limit ?? defaultCollectionLimit,
                          release_basis: value,
                        },
                      }))
                    }
                    ariaLabel={`Release date type for ${shelfLabel(shelf)}`}
                  />
                </label>
              ) : null}
              <label className={`flex flex-col gap-0.5 text-[11px] ${theme.label}`}>
                Items
                <input
                  type="number"
                  min={1}
                  max={500}
                  className={`${selectClass} max-w-[4.5rem] text-[13px] py-1`}
                  value={shelfLayout[shelf.shelf_id]?.limit ?? defaultCollectionLimit}
                  onChange={(e) => {
                    const next = Math.max(1, Math.min(500, Number(e.target.value) || 1));
                    setShelfLayout((prev) => ({
                      ...prev,
                      [shelf.shelf_id]: {
                        ...prev[shelf.shelf_id],
                        sort: prev[shelf.shelf_id]?.sort ?? String(shelf.default_sort || "popularity"),
                        limit: next,
                      },
                    }));
                  }}
                />
              </label>
            </div>
    );
  }

  function renderShelfRow(shelf: DiscoverPresetShelf) {
    const checked = selectedShelfIds.has(shelf.shelf_id);
    const titleClass = `text-[14px] font-semibold shrink-0 ${isLight ? "text-slate-900" : "text-slate-100"}`;
    return (
      <div
        key={shelf.shelf_id}
        className={`rounded-lg border p-2.5 ${isLight ? "border-slate-200 bg-white" : "border-[#424753]/60 bg-[#12161f]/40"}`}
      >
        <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
          <BrandCheckbox
            checked={checked}
            size="sm"
            accentHex={accentHex}
            themeMode={props.themeMode}
            align="center"
            ariaLabel={`Include ${shelfLabel(shelf)}`}
            onChange={() => toggleShelf(shelf.shelf_id)}
          />
          <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className={titleClass}>{shelfLabel(shelf)}</span>
            <span className={`text-[12px] ${theme.muted} min-w-0`}>{shelfSubtext(shelf)}</span>
          </div>
          {checked
            ? renderShelfControls(
                shelf,
                "flex w-full flex-wrap items-end gap-2 pl-7 sm:pl-0 sm:ml-auto sm:w-auto lg:flex-1 lg:justify-end",
              )
            : null}
        </div>
        {checked ? <div className="mt-2">{renderShelfExtras(shelf)}</div> : null}
      </div>
    );
  }

  function shelfSummary(shelf: DiscoverPresetShelf): string {
    const row = shelfLayout[shelf.shelf_id];
    const parts: string[] = [];
    if (!isTmdbRowShelf(shelf) && shelf.kind !== "collection_set") {
      const sortLabel =
        arrangeOptionsForShelf(shelf).find((o) => o.value === (row?.sort ?? shelf.default_sort))?.label ?? "";
      if (sortLabel) parts.push(sortLabel);
    }
    parts.push(`${row?.limit ?? defaultCollectionLimit} items`);
    if (shelf.set_category === "genre") {
      const count = shelf.plex_section_type === "show" ? showGenreValues.length : movieGenreValues.length;
      parts.unshift(`${count} genre${count === 1 ? "" : "s"}`);
    }
    if (shelf.set_category === "studio") {
      parts.unshift(`${movieStudioValues.length} studio${movieStudioValues.length === 1 ? "" : "s"}`);
    }
    if (shelf.set_category === "network") {
      parts.unshift(`${showNetworkValues.length} network${showNetworkValues.length === 1 ? "" : "s"}`);
    }
    return parts.filter(Boolean).join(" · ");
  }

  function renderDiscoverLocaleFields(className?: string) {
    return (
      <div className={className}>
        <p className={`text-[13px] ${theme.muted}`}>
          Narrow TMDB discover rows and set children by region and original language. Shelf previews refresh when you
          change these.
        </p>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <label className="flex flex-col gap-1.5">
            <span className={`text-[12px] font-medium ${theme.label}`}>Region</span>
            <BrandSelect
              value={discoverRegion}
              onChange={(next) => {
                setDiscoverRegion(next);
                void persistDiscoverLocale(next, discoverLanguage);
              }}
              options={discoverRegionOptions}
              disabled={discoverLocaleSaving}
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className={`text-[12px] font-medium ${theme.label}`}>Original language</span>
            <BrandSelect
              value={discoverLanguage}
              onChange={(next) => {
                setDiscoverLanguage(next);
                void persistDiscoverLocale(discoverRegion, next);
              }}
              options={discoverLanguageOptions}
              disabled={discoverLocaleSaving}
            />
          </label>
        </div>
        {discoverLocaleSaving ? <p className={`mt-2 text-[12px] ${theme.muted}`}>Saving…</p> : null}
        {discoverLocaleError ? <p className="mt-2 text-[12px] text-amber-600">{discoverLocaleError}</p> : null}
      </div>
    );
  }

  function renderNextRow(shelf: DiscoverPresetShelf) {
    const checked = selectedShelfIds.has(shelf.shelf_id);
    const expanded = expandedShelfId === shelf.shelf_id;
    const sectionType: "movie" | "show" = shelf.plex_section_type === "show" ? "show" : "movie";
    const sectionId = sectionType === "show" ? showSectionId : movieSectionId;
    const autoAdd = sectionType === "show" ? autoAddShow : autoAddMovie;
    const autoAddReady = Boolean(autoAdd?.enabled) && isCollectionAutoAddReady(autoAdd);
    const layoutForPreview = shelfLayout[shelf.shelf_id];
    const presetSort = String(shelf.default_sort || "source_order");
    let previewLayout =
      isTmdbRowShelf(shelf) && layoutForPreview && presetSort === "source_order"
        ? { ...layoutForPreview, sort: "source_order" }
        : shelf.kind === "collection_set" && layoutForPreview
          ? { ...layoutForPreview, sort: "popularity" }
          : layoutForPreview;
    if (previewLayout && shelf.release_basis_configurable) {
      previewLayout = {
        ...previewLayout,
        release_basis:
          previewLayout.release_basis ?? defaultReleaseBasisForShelf(shelf, undefined),
      };
    }
    const pickerOptionsForShelf =
      shelf.set_category === "studio"
        ? movieStudioOptions
        : shelf.set_category === "network"
          ? showNetworkOptions
          : undefined;
    return (
      <div
        key={shelf.shelf_id}
        className={`flex flex-col rounded-lg border px-2.5 py-2 transition-colors ${
          expanded
            ? isLight
              ? "border-sky-300 bg-sky-50"
              : "border-[#4b5a70] bg-[#1e2430]"
            : isLight
              ? "border-slate-200 bg-white hover:bg-slate-50"
              : "border-[#424753]/50 bg-[#12161f]/40 hover:bg-[#1a2028]"
        }`}
      >
        <div className="flex items-center gap-2">
        <BrandCheckbox
          checked={checked}
          size="sm"
          accentHex={accentHex}
          themeMode={props.themeMode}
          align="center"
          ariaLabel={`Include ${shelfLabel(shelf)}`}
          onChange={() => toggleShelf(shelf.shelf_id)}
        />
        <button
          type="button"
          onClick={() =>
            setPreviewShelfId((current) => (current === shelf.shelf_id ? null : shelf.shelf_id))
          }
          className={`flex min-w-0 flex-1 items-center gap-2 text-left ${checked ? "" : "opacity-60"}`}
          aria-expanded={expanded}
        >
          <span className={`min-w-0 truncate text-[14px] font-semibold ${isLight ? "text-slate-900" : "text-slate-100"}`}>
            {shelfLabel(shelf)}
          </span>
          <span className={`ml-auto shrink-0 text-[12px] ${theme.muted}`}>{checked ? shelfSummary(shelf) : "Not included"}</span>
          <span
            className={`material-symbols-outlined shrink-0 ${expanded ? "" : theme.iconMuted}`}
            style={{ fontSize: 18, color: expanded ? accentHex : undefined }}
            aria-hidden
          >
            {expanded && checked ? "expand_less" : "expand_more"}
          </span>
        </button>
        </div>
        {expanded && checked ? (
          <div className="mt-3 flex flex-col gap-3 border-t border-[#424753]/25 px-1 pt-3">
            <p className={`text-[12px] ${theme.muted}`}>{shelfSubtext(shelf)}</p>
            {renderShelfControls(shelf, "flex flex-wrap items-end gap-3")}
            {renderShelfExtras(shelf)}
          </div>
        ) : null}
        {checked ? (
          <div className="mt-2 pl-7 sm:pl-9">
            <DiscoverInlineShelfPreview
              discoverLocaleKey={discoverLocaleKey}
              themeMode={props.themeMode}
              accentHex={accentHex}
              shelf={shelf}
              enabled={
                shelf.kind !== "collection_set" || (setValuesForShelf(shelf)?.length ?? 0) > 0
              }
              sectionType={sectionType}
              sectionId={sectionId}
              layout={previewLayout}
              setValues={setValuesForShelf(shelf)}
              pickerOptions={pickerOptionsForShelf}
              autoAdd={autoAdd}
              autoAddReady={autoAddReady}
              contents={discoverContents}
              selectedChildTitle={setChildByShelf[shelf.shelf_id] ?? null}
              onSelectChild={(title) =>
                setSetChildByShelf((prev) => ({ ...prev, [shelf.shelf_id]: title }))
              }
            />
          </div>
        ) : null}
      </div>
    );
  }

  function renderValuePicker(
    options: string[],
    selected: string[],
    onChange: (next: string[]) => void,
    hint: string,
    searchPlaceholder: string,
    addLabel: string,
    emptyOptionsMessage?: string,
  ) {
    return (
      <CollectionValueMultiSelect
        themeMode={props.themeMode}
        accentHex={accentHex}
        options={options}
        selected={selected}
        onChange={onChange}
        hint={hint}
        searchPlaceholder={searchPlaceholder}
        addLabel={addLabel}
        emptyOptionsMessage={emptyOptionsMessage}
      />
    );
  }

  function renderShelfExtras(shelf: DiscoverPresetShelf) {
    if (!selectedShelfIds.has(shelf.shelf_id)) return null;
    if (shelf.set_category === "genre" && shelf.plex_section_type === "movie" && movieGenresShelf) {
      return (
        <>
          {renderValuePicker(
            movieGenreOptions,
            movieGenreValues,
            (next) => setMovieGenreOverride(next),
            "One Plex collection per selected genre. Pick from the Discover genre list.",
            "Search genres…",
            "Add genre",
            previewTmdbMovieGenres.length
              ? "No genres match your search."
              : "Configure a TMDB API key in Settings for the full genre list from TMDB.",
          )}
        </>
      );
    }
    if (shelf.set_category === "genre" && shelf.plex_section_type === "show" && showGenresShelf) {
      return (
        <>
          {renderValuePicker(
            showGenreOptions,
            showGenreValues,
            (next) => setShowGenreOverride(next),
            "One Plex collection per selected genre. Pick from the Discover genre list.",
            "Search genres…",
            "Add genre",
            previewTmdbShowGenres.length
              ? "No genres match your search."
              : "Configure a TMDB API key in Settings for the full genre list.",
          )}
        </>
      );
    }
    if (shelf.set_category === "studio" && shelf.plex_section_type === "movie" && movieStudiosShelf) {
      return (
        <>
          {renderValuePicker(
            movieStudioOptions,
            movieStudioValues,
            (next) => setMovieStudioOverride(next),
            "One Plex collection per selected studio.",
            "Search studios…",
            "Add studio",
            movieStudioOptions.length ? "No studios match your search." : "No studio list available.",
          )}
        </>
      );
    }
    if (shelf.set_category === "network" && shelf.plex_section_type === "show" && showNetworksShelf) {
      return (
        <>
          {renderValuePicker(
            showNetworkOptions,
            showNetworkValues,
            (next) => setShowNetworkOverride(next),
            "One Plex collection per selected network.",
            "Search networks…",
            "Add network",
            showNetworkOptions.length ? "No networks match your search." : "No network list available.",
          )}
        </>
      );
    }
    return null;
  }

  const discoverBody = (
    <div className={LAYOUT_CLASS}>
      <PresetBadge theme={theme} />
      <div className="mb-2 flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h1 className={`text-[32px] font-black tracking-tight font-headline ${isLight ? "text-slate-900" : "text-white"}`}>
            Discover setup
          </h1>
          <p className={`mt-1 text-[14px] max-w-2xl ${theme.muted}`}>
            Discover collections showcase trending, popular, upcoming, and genre rows on Plex, like a streaming app home.
            Pick trending rows and Discover sets (genres, studios, networks). Tune arrange-by and limits inline, then apply
            once.
          </p>
        </div>
        <button
          type="button"
          onClick={() => props.onDone()}
          className={`shrink-0 rounded-lg border px-3 py-2 text-[13px] font-headline uppercase tracking-wider ${
            isLight ? "border-slate-200 text-slate-700 hover:bg-slate-50" : "border-[#424753]/60 text-slate-200 hover:bg-[#1e2430]"
          }`}
        >
          Back to recipes
        </button>
      </div>

      {previewError ? (
        <p className={`mb-4 text-[13px] text-amber-600`}>{previewError}</p>
      ) : null}

      <section className={`mb-6 rounded-xl border p-5 ${theme.blockCard}`}>
        <h2 className={`text-[13px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>TMDB filters</h2>
        {renderDiscoverLocaleFields("mt-1")}
      </section>

      <section className={`mb-6 rounded-xl border p-5 ${theme.blockCard}`}>
        <h2 className={`text-[13px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>1 · Libraries</h2>
        <p className={`mt-1 text-[13px] ${theme.muted}`}>
          Rows go in your placeholder Plex libraries. Auto-add is on by default; pick Radarr or Sonarr targets below.
        </p>
        <div className="mt-4 grid gap-6 sm:grid-cols-2">
          <div className="flex flex-col gap-3">
            <div className={`flex flex-col gap-0.5 text-[13px] ${theme.label}`}>
              <span>Movie library</span>
              <span className={`text-[14px] font-semibold ${isLight ? "text-slate-900" : "text-slate-100"}`}>
                {discoverLibraryLabel(sections, "movie", movieSectionId)}
              </span>
            </div>
            {movieShelfSelected ? (
              <CollectionShelfContentsSection
                layout="panel"
                variant="discover"
                themeMode={props.themeMode}
                accentHex={accentHex}
                mediaType="movie"
                includeLibrary={false}
                libraryLimit={null}
                onIncludeLibraryChange={() => {}}
                onLibraryLimitChange={() => {}}
                autoAdd={autoAddMovie}
                onAutoAddChange={(next) => setAutoAddMovie(next ?? null)}
                scopeHint="Every movie row you tick below."
                arrTargetsReady={movieSectionId !== ""}
              />
            ) : null}
          </div>
          <div className="flex flex-col gap-3">
            <div className={`flex flex-col gap-0.5 text-[13px] ${theme.label}`}>
              <span>TV library</span>
              <span className={`text-[14px] font-semibold ${isLight ? "text-slate-900" : "text-slate-100"}`}>
                {discoverLibraryLabel(sections, "show", showSectionId)}
              </span>
            </div>
            {showShelfSelected ? (
              <CollectionShelfContentsSection
                layout="panel"
                variant="discover"
                themeMode={props.themeMode}
                accentHex={accentHex}
                mediaType="show"
                includeLibrary={false}
                libraryLimit={null}
                onIncludeLibraryChange={() => {}}
                onLibraryLimitChange={() => {}}
                autoAdd={autoAddShow}
                onAutoAddChange={(next) => setAutoAddShow(next ?? null)}
                scopeHint="Every TV row you tick below."
                arrTargetsReady={showSectionId !== ""}
              />
            ) : null}
          </div>
        </div>
      </section>

      <section className={`mb-6 rounded-xl border p-5 ${theme.blockCard}`}>
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <h2 className={`text-[13px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>2 · Movie collections</h2>
          <div className="flex gap-2">
            <button type="button" className={`text-[12px] underline ${theme.muted}`} onClick={() => toggleAllForType("movie", true)}>
              Select all
            </button>
            <button type="button" className={`text-[12px] underline ${theme.muted}`} onClick={() => toggleAllForType("movie", false)}>
              Select none
            </button>
          </div>
        </div>
        <LibrarySkipHint theme={theme} type="movie" selected={movieShelfSelected} />
        <p className={`mt-3 text-[12px] ${theme.muted}`}>
          Each trending row becomes one Plex collection. Discover sets below add one collection per genre or studio.
        </p>
        <p className={`mt-2 text-[12px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>TMDB rows</p>
        <div className="mt-2 flex flex-col gap-2">
          {movieRowShelves.map((shelf) => renderShelfRow(shelf))}
        </div>
        {movieSetShelves.length ? (
          <>
            <p className={`mt-4 text-[12px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>Discover sets</p>
            <div className="mt-2 flex flex-col gap-2">
              {movieSetShelves.map((shelf) => renderShelfRow(shelf))}
            </div>
          </>
        ) : null}
      </section>

      <section className={`mb-6 rounded-xl border p-5 ${theme.blockCard}`}>
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <h2 className={`text-[13px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>3 · TV collections</h2>
          <div className="flex gap-2">
            <button type="button" className={`text-[12px] underline ${theme.muted}`} onClick={() => toggleAllForType("show", true)}>
              Select all
            </button>
            <button type="button" className={`text-[12px] underline ${theme.muted}`} onClick={() => toggleAllForType("show", false)}>
              Select none
            </button>
          </div>
        </div>
        <LibrarySkipHint theme={theme} type="show" selected={showShelfSelected} />
        <p className={`mt-3 text-[12px] ${theme.muted}`}>
          Same layout as movies. Discover sets add per-genre and per-network shelves.
        </p>
        <p className={`mt-2 text-[12px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>TMDB rows</p>
        <div className="mt-2 flex flex-col gap-2">
          {showRowShelves.map((shelf) => renderShelfRow(shelf))}
        </div>
        {showSetShelves.length ? (
          <>
            <p className={`mt-4 text-[12px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>Discover sets</p>
            <div className="mt-2 flex flex-col gap-2">
              {showSetShelves.map((shelf) => renderShelfRow(shelf))}
            </div>
          </>
        ) : null}
      </section>

      <section className={`mb-8 rounded-xl border p-5 ${theme.blockCard}`}>
        <h2 className={`text-[13px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>4 · Review</h2>
        <ul className={`mt-3 text-[14px] space-y-1 ${isLight ? "text-slate-800" : "text-slate-200"}`}>
          <li>
            {reviewMovieCount} movie collection recipe{reviewMovieCount === 1 ? "" : "s"}
            {movieShelfSelected && movieSectionId !== ""
              ? ` → ${sections.find((s) => s.id === movieSectionId)?.title || "library"}`
              : " (skipped)"}
          </li>
          <li>
            {reviewShowCount} TV collection recipe{reviewShowCount === 1 ? "" : "s"}
            {showShelfSelected && showSectionId !== ""
              ? ` → ${sections.find((s) => s.id === showSectionId)?.title || "library"}`
              : " (skipped)"}
          </li>
          {movieGenresSelected ? (
            <li>
              Movie genres: {movieGenreValues.length} collection{movieGenreValues.length === 1 ? "" : "s"}
            </li>
          ) : null}
          {showGenresSelected ? (
            <li>
              TV genres: {showGenreValues.length} collection{showGenreValues.length === 1 ? "" : "s"}
            </li>
          ) : null}
          {movieStudiosSelected ? (
            <li>
              Movie studios: {movieStudioValues.length} collection{movieStudioValues.length === 1 ? "" : "s"}
            </li>
          ) : null}
          {showNetworksSelected ? (
            <li>
              TV networks: {showNetworkValues.length} collection{showNetworkValues.length === 1 ? "" : "s"}
            </li>
          ) : null}
        </ul>
        {applyError ? <p className={`mt-3 text-[13px] text-amber-600`}>{applyError}</p> : null}
        <button
          type="button"
          disabled={!canApply || applying}
          className={`mt-4 rounded-lg px-5 py-2.5 text-[14px] font-headline uppercase tracking-wider disabled:opacity-40 ${FG_ON_ACCENT_TEXT_CLASS}`}
          style={accentFilledStyle(accentHex)}
          onClick={() => void handleApply()}
        >
          {applying ? "Creating collections…" : "Apply Discover setup"}
        </button>
      </section>
    </div>
  );

  const postCreateOrderingPrompt = (
    <CollectionsPostCreatePrompt
      open={postCreatePromptOpen}
      themeMode={props.themeMode}
      accentHex={accentHex}
      onStay={() => setPostCreatePromptOpen(false)}
      onGoToOrdering={() => {
        setPostCreatePromptOpen(false);
        props.onOpenOrdering?.();
        props.onDone();
      }}
    />
  );

  if (useNextLayout) {
    const movieLibraryTitle = sections.find((s) => s.id === movieSectionId)?.title;
    const showLibraryTitle = sections.find((s) => s.id === showSectionId)?.title;
    const issues = [
      selectedShelfIds.size === 0 ? "Pick at least one row" : null,
      movieShelfSelected && movieSectionId === "" ? "Pick a movie library" : null,
      showShelfSelected && showSectionId === "" ? "Pick a TV library" : null,
      movieGenresSelected && !movieGenreValues.length ? "Pick movie genres" : null,
      showGenresSelected && !showGenreValues.length ? "Pick TV genres" : null,
      movieStudiosSelected && !movieStudioValues.length ? "Pick movie studios" : null,
      showNetworksSelected && !showNetworkValues.length ? "Pick TV networks" : null,
      !movieAutoAddOk ? "Finish Radarr targets" : null,
      !showAutoAddOk ? "Finish Sonarr targets" : null,
      !movieContentsOk ? "Turn on library or not-in-library for movies" : null,
      !showContentsOk ? "Turn on library or not-in-library for TV" : null,
    ].filter((v): v is string => Boolean(v));
    const readyLabel = [
      reviewMovieCount ? `${reviewMovieCount} movie row${reviewMovieCount === 1 ? "" : "s"}` : null,
      reviewShowCount ? `${reviewShowCount} TV row${reviewShowCount === 1 ? "" : "s"}` : null,
      movieGenresSelected ? `${movieGenreValues.length} movie genre collections` : null,
      showGenresSelected ? `${showGenreValues.length} TV genre collections` : null,
      movieStudiosSelected ? `${movieStudioValues.length} movie studio collections` : null,
      showNetworksSelected ? `${showNetworkValues.length} TV network collections` : null,
    ]
      .filter(Boolean)
      .join(" · ");

    const movieCollectionsLocked =
      Boolean(autoAddMovie?.enabled) && !isCollectionAutoAddReady(autoAddMovie);
    const showCollectionsLocked =
      Boolean(autoAddShow?.enabled) && !isCollectionAutoAddReady(autoAddShow);

    const renderTypeSection = (
      number: number,
      type: "movie" | "show",
      rowShelves: DiscoverPresetShelf[],
      setShelves: DiscoverPresetShelf[],
      count: number,
      total: number,
      arrLocked: boolean,
      arrLockedHint: string,
    ) => (
      <BuilderSection
        number={number}
        title={type === "movie" ? "Movie collections" : "TV collections"}
        themeMode={props.themeMode}
        summary={count ? `${count} of ${total} selected` : "Skipped"}
        locked={arrLocked}
        lockedHint={arrLockedHint}
        defaultOpen={!arrLocked}
      >
        <div className="flex flex-col gap-2">
          <div className="flex items-center gap-3">
            <span className={`flex-1 text-[12px] ${theme.muted}`}>
              Check the rows you want. Posters load live below each row. Solid borders are already in your library; dashed
              amber ones will sync on the next run.
            </span>
            <button type="button" className={`text-[12px] underline ${theme.muted}`} onClick={() => toggleAllForType(type, true)}>
              All
            </button>
            <button type="button" className={`text-[12px] underline ${theme.muted}`} onClick={() => toggleAllForType(type, false)}>
              None
            </button>
          </div>
          <p className={`mt-1 text-[11px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>TMDB rows</p>
          {rowShelves.map((shelf) => renderNextRow(shelf))}
          {setShelves.length ? (
            <>
              <p className={`mt-2 text-[11px] font-headline uppercase tracking-widest ${theme.sectionLabel}`}>
                Discover sets
              </p>
              {setShelves.map((shelf) => renderNextRow(shelf))}
            </>
          ) : null}
        </div>
      </BuilderSection>
    );

    const nextConfig = (
      <>
        <div className="mb-1 flex flex-wrap items-start justify-between gap-3">
          <div>
            <PresetBadge theme={theme} />
            <h1 className={`text-[32px] font-black tracking-tight font-headline ${isLight ? "text-slate-900" : "text-white"}`}>
              Discover setup
            </h1>
            <p className={`mt-1 max-w-2xl text-[14px] ${theme.muted}`}>
              Streaming-style rows for Plex plus Discover sets for genres, studios, and networks.
            </p>
          </div>
          <span className="rounded-full border border-sky-400/40 bg-sky-500/10 px-2 py-0.5 text-[11px] font-headline uppercase tracking-wider text-sky-300">
            New UX preview
          </span>
        </div>
        {previewError ? <p className="text-[13px] text-amber-600">{previewError}</p> : null}
        {applyError ? <p className="text-[13px] text-amber-600">{applyError}</p> : null}

        <BuilderSection
          number={1}
          title="Where"
          themeMode={props.themeMode}
          summary={[
            movieShelfSelected
              ? `Movies: ${movieLibraryTitle ?? "none"}${autoAddMovie?.enabled ? " · auto-add on" : ""}`
              : null,
            showShelfSelected
              ? `TV: ${showLibraryTitle ?? "none"}${autoAddShow?.enabled ? " · auto-add on" : ""}`
              : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        >
          <p className={`mb-3 text-[13px] ${theme.muted}`}>
            Discover rows land in your placeholder Plex libraries so Plex feels like a streaming home screen. Turn on
            auto-add and pick Radarr or Sonarr below so missing titles can fill in on sync. If you do not want movie or
            TV rows, leave that side unchecked in the sections below.
          </p>
          <div className="grid gap-6 sm:grid-cols-2 sm:items-start">
            <div className="flex flex-col gap-3">
              <div className={`flex flex-col gap-0.5 text-[13px] ${theme.label}`}>
                <span>Movie library</span>
                <span className={`text-[14px] font-semibold ${isLight ? "text-slate-900" : "text-slate-100"}`}>
                  {discoverLibraryLabel(sections, "movie", movieSectionId)}
                </span>
              </div>
              <CollectionShelfContentsSection
                layout="panel"
                variant="discover"
                themeMode={props.themeMode}
                accentHex={accentHex}
                mediaType="movie"
                includeLibrary={false}
                libraryLimit={null}
                onIncludeLibraryChange={() => {}}
                onLibraryLimitChange={() => {}}
                autoAdd={autoAddMovie}
                onAutoAddChange={(next) => setAutoAddMovie(next ?? null)}
                scopeHint="Required before you pick movie rows below."
                arrTargetsReady={movieSectionId !== ""}
              />
            </div>
            <div className="flex flex-col gap-3">
              <div className={`flex flex-col gap-0.5 text-[13px] ${theme.label}`}>
                <span>TV library</span>
                <span className={`text-[14px] font-semibold ${isLight ? "text-slate-900" : "text-slate-100"}`}>
                  {discoverLibraryLabel(sections, "show", showSectionId)}
                </span>
              </div>
              <CollectionShelfContentsSection
                layout="panel"
                variant="discover"
                themeMode={props.themeMode}
                accentHex={accentHex}
                mediaType="show"
                includeLibrary={false}
                libraryLimit={null}
                onIncludeLibraryChange={() => {}}
                onLibraryLimitChange={() => {}}
                autoAdd={autoAddShow}
                onAutoAddChange={(next) => setAutoAddShow(next ?? null)}
                scopeHint="Required before you pick TV rows below."
                arrTargetsReady={showSectionId !== ""}
              />
            </div>
          </div>
        </BuilderSection>

        <BuilderSection
          number={2}
          title="TMDB filters"
          themeMode={props.themeMode}
          summary={discoverLocaleSummary}
          defaultOpen
        >
          {renderDiscoverLocaleFields()}
        </BuilderSection>

        {renderTypeSection(
          3,
          "movie",
          movieRowShelves,
          movieSetShelves,
          reviewMovieCount,
          movieShelves.length,
          movieCollectionsLocked,
          "Finish Radarr targets in Where above.",
        )}
        {renderTypeSection(
          4,
          "show",
          showRowShelves,
          showSetShelves,
          reviewShowCount,
          showShelves.length,
          showCollectionsLocked,
          "Finish Sonarr targets in Where above.",
        )}
      </>
    );

    return (
      <>
        <div className="relative pb-28">
          <div className="mx-auto flex w-full max-w-5xl min-w-0 flex-col gap-3">{nextConfig}</div>
          <div
            className={`fixed inset-x-0 bottom-0 z-40 border-t backdrop-blur-sm lg:left-64 ${
              isLight ? "border-slate-200/80 bg-white/95" : "border-[#424753]/50 bg-[#0f1419]/95"
            }`}
          >
            <div className="mx-auto max-w-5xl px-4 py-3">
              <StickyActionBar
                accentHex={accentHex}
                issues={issues}
                readyLabel={readyLabel ? `Creates ${readyLabel}` : "Ready"}
                primaryLabel="Apply Discover setup"
                primaryBusyLabel="Creating collections…"
                primaryDisabled={!canApply}
                primaryLoading={applying}
                onPrimary={() => void handleApply()}
                onCancel={() => props.onDone()}
                cancelLabel="Back to recipes"
              />
            </div>
          </div>
        </div>
        {postCreateOrderingPrompt}
      </>
    );
  }

  return (
    <>
      {discoverBody}
      {postCreateOrderingPrompt}
    </>
  );
}

function PresetBadge({ theme }: { theme: ReturnType<typeof getCollectionTheme> }) {
  return (
    <div className="mb-1 flex items-center gap-2">
      <div className="w-2 h-2 rounded-full bg-green-500" />
      <span className={`text-[12px] font-headline uppercase tracking-widest ${theme.iconMuted}`}>Discover preset</span>
    </div>
  );
}

function LibrarySkipHint({
  theme,
  type,
  selected,
}: {
  theme: ReturnType<typeof getCollectionTheme>;
  type: "movie" | "show";
  selected: boolean;
}) {
  if (selected) return null;
  return (
    <p className={`mt-2 text-[12px] ${theme.muted}`}>
      No {type === "movie" ? "movie" : "TV"} collections selected. This side will be skipped.
    </p>
  );
}