import type {
  CollectionLineupState,
  CollectionPreviewResponse,
  CollectionPreviewSampleItem,
} from "../../types/api";

export type FilmstripItem = {
  key: string;
  title: string;
  year?: number | null;
  poster: string | null;
  fileState?: CollectionPreviewSampleItem["file_state"];
  /** Plex section ids where this catalog title currently resolves. */
  inLibraries?: number[];
  /** True when ``inLibraries`` was actually read from Plex (lineup titles only). */
  libraryKnown?: boolean;
  /** Matched in the catalog but not present in the Plex library being previewed. */
  outsideLibrary?: boolean;
  /** Create placeholders / Auto Add lineup: what the next sync does with this title. */
  lineupState?: CollectionLineupState;
  /** Why a skipped title keeps its slot without a placeholder. */
  lineupReason?: string | null;
  /** Which feature produced this lineup slot. */
  lineupMode?: "placeholders" | "auto_add";
};

export const LINEUP_REASON_LABELS: Record<string, string> = {
  dismissed: "Hidden from sources",
  no_year: "No release year",
  outside_lookahead: "Releases outside the Coming Soon window",
};

/**
 * Final row order. With Create placeholders or Auto Add on this is the ranked top N from the
 * list, each title tagged with what the next sync does; otherwise the library sample.
 */
export function buildFilmstrip(preview: CollectionPreviewResponse | null | undefined): FilmstripItem[] {
  const lineup = preview?.lineup;
  if (lineup?.length) {
    const mode = preview?.lineup_mode;
    return lineup.map((item, order) => ({
      key: `lineup:${order}:${item.tmdb_id ?? ""}:${item.title}`,
      title: item.title,
      year: item.year,
      poster: item.poster ?? null,
      lineupState: item.state,
      inLibraries: item.in_libraries ?? undefined,
      libraryKnown: item.in_libraries != null,
      lineupReason: item.reason,
      lineupMode: mode,
    }));
  }
  return (preview?.sample ?? []).map((item) => ({
    key: `lib:${item.id}`,
    title: item.title,
    year: item.year,
    poster: item.poster ?? null,
    fileState: item.file_state,
    lineupState:
      item.preview_state &&
      (item.preview_state === "outside_lookahead" ||
        item.preview_state === "queued" ||
        item.preview_state === "never" ||
        item.preview_state === "suppressed")
        ? item.preview_state
        : undefined,
    inLibraries: item.in_libraries ?? [],
  }));
}

/**
 * Titles in list order for one Plex library. Titles the library does not hold stay in the strip
 * but are flagged ``outsideLibrary`` so the dock can dim them. Lineup titles are library-agnostic.
 * When sectionId is null, return the combined strip.
 */
export function filmstripForLibrary(
  items: FilmstripItem[],
  sectionId: number | null | undefined,
  /** With no focused library (All libraries), a title is dimmed when none of these libraries hold it. */
  selectedIds?: number[],
): FilmstripItem[] {
  const wanted = sectionId != null ? [sectionId] : (selectedIds ?? []);
  if (!wanted.length) return items;
  const inWanted = (item: FilmstripItem) => (item.inLibraries ?? []).some((id) => wanted.includes(id));
  return items.map((item) => {
    if (item.lineupState != null) {
      // Slots without a Plex file/placeholder yet stay visible in the strip rather than being hidden as outsideLibrary.
      const needsPlexCopy =
        item.lineupState !== "pending" &&
        item.lineupState !== "skipped" &&
        item.lineupState !== "outside_lookahead" &&
        item.lineupState !== "queued" &&
        item.lineupState !== "never" &&
        item.lineupState !== "suppressed";
      if (needsPlexCopy && item.libraryKnown && !inWanted(item)) {
        return { ...item, outsideLibrary: true };
      }
      return item;
    }
    return inWanted(item) ? item : { ...item, outsideLibrary: true };
  });
}

/** What the Plex collection would actually hold: no skipped lineup slots, no titles outside the library. */
export function filmstripInCollection(items: FilmstripItem[]): FilmstripItem[] {
  return items.filter((item) => item.lineupState !== "skipped" && !item.outsideLibrary);
}
