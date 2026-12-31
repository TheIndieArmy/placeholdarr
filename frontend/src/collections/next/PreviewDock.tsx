import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { ThemeMode } from "../../brandTypes";
import type { CollectionPreviewResponse } from "../../types/api";
import { fileStateOutline, PosterTitleFallback } from "../collectionPreviewPosters";
import { getCollectionTheme } from "../collectionTheme";
import type { PlexSectionOption } from "../../types/api";
import { useDockPrefs } from "./dockPrefs";
import { buildFilmstrip, filmstripForLibrary, LINEUP_REASON_LABELS, type FilmstripItem } from "./filmstrip";
import { PreviewLibraryChips } from "./PreviewLibraryChips";

/** Border and caption for a Create placeholders / Auto Add lineup slot. */
export const LINEUP_STYLE: Record<
  string,
  { outline: string; label: string | null; badgeClass?: string; caption: string }
> = {
  in_library: {
    outline: "outline outline-2 outline-offset-[-2px] outline-emerald-400",
    label: null,
    caption: "In library",
  },
  in_plex: {
    outline: "outline outline-2 outline-offset-[-2px] outline-emerald-400",
    label: null,
    caption: "In Plex (placeholder)",
  },
  queued: {
    outline: "opacity-80 outline outline-2 outline-dashed outline-offset-[-2px] outline-amber-400",
    label: "Queued",
    badgeClass: "bg-amber-500/90 text-black",
    caption: "Placeholder queued (created on next sync)",
  },
  outside_lookahead: {
    outline: "opacity-75 outline outline-2 outline-dashed outline-offset-[-2px] outline-violet-400",
    label: "Future",
    badgeClass: "bg-violet-500/95 text-white",
    caption: "Outside lookahead: in Arr, but no placeholder unless Match list is enabled",
  },
  suppressed: {
    outline: "opacity-45 outline outline-1 outline-dashed outline-offset-[-1px] outline-slate-400/80",
    label: null,
    caption: "Monitored, no placeholder",
  },
  never: {
    outline: "opacity-40 outline outline-1 outline-dashed outline-offset-[-1px] outline-slate-500/80",
    label: "Never",
    badgeClass: "bg-slate-700/95 text-slate-100",
    caption: "Never policy: blocked from placeholder creation",
  },
  arr: { outline: "outline outline-2 outline-offset-[-2px] outline-emerald-400", label: null, caption: "In Plex" },
  sourced: {
    outline: "outline outline-2 outline-dashed outline-offset-[-2px] outline-cyan-400",
    label: null,
    caption: "Placeholder exists",
  },
  pending: {
    outline: "opacity-60 outline outline-2 outline-dashed outline-offset-[-2px] outline-amber-400",
    label: "New",
    badgeClass: "bg-amber-500/90 text-black",
    caption: "Placeholder created on the next sync",
  },
  leaving: {
    outline: "opacity-60 outline outline-2 outline-dashed outline-offset-[-2px] outline-cyan-400",
    label: "Off list",
    badgeClass: "bg-cyan-500/90 text-black",
    caption: "Dropped off the list; placeholder stays until grace days pass",
  },
  skipped: {
    outline: "opacity-40 outline outline-1 outline-dashed outline-offset-[-1px] outline-slate-500/80",
    label: null,
    caption: "Keeps its slot, no placeholder",
  },
};

const AUTO_ADD_PENDING = {
  outline: LINEUP_STYLE.pending.outline,
  label: "Will add",
  badgeClass: "bg-amber-500/90 text-black",
  caption: "Added to Arr on the next sync",
};

export function FilmstripPoster(props: {
  item: FilmstripItem;
  animate: boolean;
  width: number | string;
  isLight: boolean;
  /** When set (All libraries view), a tick strip shows which of these libraries hold the title. */
  tickLibraries?: PlexSectionOption[];
}) {
  const { item } = props;
  const theme = getCollectionTheme(props.isLight);
  const lineup =
    item.lineupState === "pending" && item.lineupMode === "auto_add"
      ? AUTO_ADD_PENDING
      : item.lineupState
        ? LINEUP_STYLE[item.lineupState]
        : null;
  const detail = item.outsideLibrary
    ? "Matched, but not in this Plex library yet"
    : lineup
    ? item.lineupState === "skipped" && item.lineupReason
      ? `${lineup.caption} (${LINEUP_REASON_LABELS[item.lineupReason] ?? item.lineupReason})`
      : lineup.caption
    : null;
  return (
    <div
      title={`${item.title}${item.year ? ` (${item.year})` : ""}${detail ? ` · ${detail}` : ""}`}
      className={`relative shrink-0 overflow-hidden rounded-md ${theme.posterFallback} ${
        item.outsideLibrary
          ? "opacity-40 outline outline-1 outline-dashed outline-offset-[-1px] outline-slate-500/80"
          : lineup
            ? lineup.outline
            : fileStateOutline(item.fileState)
      } ${props.animate ? "dock-poster-in" : ""}`}
      style={{ width: props.width, aspectRatio: "2 / 3" }}
    >
      {item.poster ? (
        <img
          src={item.poster}
          alt={item.title}
          className={`h-full w-full object-cover ${item.lineupState === "pending" ? "grayscale-[50%]" : ""}`}
          loading="lazy"
        />
      ) : (
        <PosterTitleFallback title={item.title} className={theme.sampleFallback} />
      )}
      {lineup?.label ? (
        <span
          className={`absolute left-0.5 top-0.5 rounded px-1 text-[8px] font-headline uppercase tracking-wider ${
            lineup.badgeClass ?? "bg-amber-500/90 text-black"
          }`}
        >
          {lineup.label}
        </span>
      ) : null}
      {props.tickLibraries?.length && item.inLibraries !== undefined ? (
        <span className="absolute inset-x-0 bottom-0 flex flex-wrap gap-x-0.5 bg-black/60 px-0.5 py-px">
          {props.tickLibraries.map((lib) => (
            <span
              key={lib.id}
              title={`${lib.title}: ${item.inLibraries?.includes(lib.id) ? "in library" : "not in library"}`}
              className={`text-[7px] font-headline uppercase leading-none ${
                item.inLibraries?.includes(lib.id) ? "text-white" : "text-white/30"
              }`}
            >
              {lib.title.slice(0, 3)}
            </span>
          ))}
        </span>
      ) : null}
    </div>
  );
}

/** Legend for the placeholder / Auto Add lineup borders. */
export function LineupLegend(props: {
  mutedClass: string;
  summary: Partial<Record<string, number>>;
  /** Titles dimmed because the Plex library does not hold them. */
  outside?: number;
  outsideLabel?: string;
  mode?: "placeholders" | "auto_add";
}) {
  const pendingLabel = props.mode === "auto_add" ? "Will add on next sync" : "New on next sync";
  const hasHonestStates =
    (props.summary.in_library ?? 0) > 0 ||
    (props.summary.in_plex ?? 0) > 0 ||
    (props.summary.queued ?? 0) > 0 ||
    (props.summary.outside_lookahead ?? 0) > 0 ||
    (props.summary.suppressed ?? 0) > 0 ||
    (props.summary.never ?? 0) > 0;
  const rows: { key: string; label: string; swatch: string }[] = [
    // Plain library sample (no lineup): what each title is in the catalog.
    { key: "file", label: "File", swatch: "outline outline-2 outline-emerald-400" },
    { key: "placeholder_file", label: "Placeholder", swatch: "outline outline-2 outline-dashed outline-cyan-400" },
    { key: "mixed", label: "File + placeholder", swatch: "outline outline-2 outline-dashed outline-violet-400" },
    { key: "in_library", label: "In library", swatch: "outline outline-2 outline-emerald-400" },
    { key: "in_plex", label: "In Plex", swatch: "outline outline-2 outline-emerald-400" },
    { key: "queued", label: "Placeholder queued", swatch: "outline outline-2 outline-dashed outline-amber-400" },
    {
      key: "outside_lookahead",
      label: "Outside lookahead",
      swatch: "outline outline-2 outline-dashed outline-violet-400",
    },
    {
      key: "suppressed",
      label: "Monitored, no placeholder",
      swatch: "outline outline-1 outline-dashed outline-slate-400",
    },
    { key: "never", label: "Never", swatch: "outline outline-1 outline-dashed outline-slate-500" },
    ...(!hasHonestStates
      ? [{ key: "arr", label: "In Plex", swatch: "outline outline-2 outline-emerald-400" }]
      : []),
    { key: "sourced", label: "Placeholder", swatch: "outline outline-2 outline-dashed outline-cyan-400" },
    { key: "pending", label: pendingLabel, swatch: "outline outline-2 outline-dashed outline-amber-400" },
    { key: "leaving", label: "Off list (grace)", swatch: "outline outline-2 outline-dashed outline-cyan-400 opacity-60" },
    { key: "skipped", label: "No placeholder", swatch: "outline outline-1 outline-dashed outline-slate-500" },
  ];
  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] ${props.mutedClass}`}>
      {rows
        .filter((row) => (props.summary[row.key] ?? 0) > 0)
        .map((row) => (
          <span key={row.key} className="inline-flex items-center gap-1">
            <span className={`inline-block h-2.5 w-2.5 rounded-sm ${row.swatch}`} />
            {row.label} {props.summary[row.key]}
          </span>
        ))}
      {props.outside ? (
        <span className="inline-flex items-center gap-1">
          <span className="inline-block h-2.5 w-2.5 rounded-sm opacity-40 outline outline-1 outline-dashed outline-slate-500" />
          {props.outsideLabel ?? "Not in this Plex library"} {props.outside}
        </span>
      ) : null}
    </div>
  );
}

/** Frozen bottom dock: the collection as one Plex row, live counts, and the save or apply actions. */
export function PreviewDock(props: {
  themeMode: ThemeMode;
  accentHex: string;
  preview: CollectionPreviewResponse | null;
  loading: boolean;
  error?: string | null;
  emptyMessage?: string | null;
  /** Shown above the row when the placeholder lineup could not be built. */
  notice?: string | null;
  /** Target libraries for this recipe/set (for In-this-library dock filter). */
  libraries?: PlexSectionOption[];
  /** Required for In Plex row: which library's membership to show. */
  focusLibraryId?: number | null;
  onFocusLibraryChange?: (sectionId: number | null) => void;
  /** Extra set-level summary stat appended to the dock stats line (e.g. unique missing count). */
  summaryExtra?: string | null;
  /** Whether Ignore global lookahead is currently enabled on this recipe/set. */
  ignoreLookahead?: boolean;
  /** Optional override for outside-lookahead count on the currently shown list. */
  outsideLookaheadCount?: number;
  /** Optional unique outside-lookahead count across all collections in a Collection Set. */
  setOutsideLookaheadCount?: number;
  /** One-click action to enable Ignore global lookahead when items are outside the lookahead window. */
  onEnableIgnoreLookahead?: () => void;
  switcher?: ReactNode;
  onExpand: () => void;
  actions: ReactNode;
}) {
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);
  const [prefs, setPrefs] = useDockPrefs();
  const libraries = props.libraries ?? [];
  // null = All libraries (only when several are selected); one library is always that library.
  const focusLibraryId =
    libraries.length === 1
      ? libraries[0].id
      : props.focusLibraryId != null && libraries.some((lib) => lib.id === props.focusLibraryId)
        ? props.focusLibraryId
        : null;
  const libraryIds = useMemo(() => libraries.map((lib) => lib.id), [libraries]);
  // The full list stays visible; titles the focused library(ies) lack render dimmed.
  const allItems = useMemo(
    () => filmstripForLibrary(buildFilmstrip(props.preview), focusLibraryId, libraryIds),
    [props.preview, focusLibraryId, libraryIds],
  );
  // What the collection would actually hold (dimmed titles are not in it).
  const items = useMemo(() => allItems.filter((item) => !item.outsideLibrary), [allItems]);
  const outsideCount = allItems.length - items.length;
  const allLibrariesView = libraries.length > 1 && focusLibraryId == null;

  const prevKeys = useRef<Set<string> | null>(null);
  const [delta, setDelta] = useState<{ added: number; removed: number; tick: number } | null>(null);
  const signature = items.map((i) => i.key).join("|");
  useEffect(() => {
    const next = new Set(items.map((i) => i.key));
    const prev = prevKeys.current;
    prevKeys.current = next;
    if (!prev) return;
    let added = 0;
    let removed = 0;
    next.forEach((k) => {
      if (!prev.has(k)) added += 1;
    });
    prev.forEach((k) => {
      if (!next.has(k)) removed += 1;
    });
    if (added || removed) setDelta((d) => ({ added, removed, tick: (d?.tick ?? 0) + 1 }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);

  const p = props.preview;
  const libSummary =
    focusLibraryId != null
      ? (p?.libraries ?? []).find((lib) => lib.plex_section_id === focusLibraryId)
      : null;
  const inThisLibrary =
    libSummary?.in_target_library != null
      ? libSummary.in_target_library
      : p?.in_target_library ?? items.length;
  const lineupSummary = p?.lineup?.length ? p.lineup_summary : null;
  // Plain library sample (no lineup): count what each poster's border means so the legend is always there.
  const sampleLegendSummary = useMemo(() => {
    if (lineupSummary || !allItems.length) return null;
    const counts: Record<string, number> = {};
    const bump = (key: string) => {
      counts[key] = (counts[key] ?? 0) + 1;
    };
    allItems.forEach((item) => {
      if (item.outsideLibrary) return;
      if (item.lineupState) bump(item.lineupState);
      else if (item.fileState === "file") bump("file");
      else if (item.fileState === "placeholder") bump("placeholder_file");
      else if (item.fileState === "mixed") bump("mixed");
    });
    return counts;
  }, [lineupSummary, allItems]);
  const lineupMode = p?.lineup_mode;
  const pendingCount = lineupSummary?.pending ?? 0;
  const queuedCount = lineupSummary?.queued ?? 0;
  const stats = [
    ...(lineupSummary
      ? [
          `${p?.lineup?.length ?? 0} on the list`,
          lineupMode === "auto_add"
            ? pendingCount > 0
              ? `${pendingCount} will add to Arr`
              : "All in Arr"
            : `${pendingCount} placeholders to create`,
          queuedCount > 0 ? `${queuedCount} placeholder${queuedCount === 1 ? "" : "s"} queued` : null,
        ]
      : [
          focusLibraryId != null
            ? `${inThisLibrary} in this library`
            : allLibrariesView
              ? `${p?.in_target_library ?? items.length} in your selected libraries`
              : p?.selected != null
                ? `${p.selected} in collection`
                : null,
          (p?.missing_from_arr_count ?? 0) > 0
            ? `${p?.missing_from_arr_count} not in your catalog${
                libraries.length > 1 ? " (same on every library, added to Arr once)" : ""
              }`
            : null,
        ]),
    props.summaryExtra || null,
  ].filter(Boolean);

  const previewUpdating = (
    <div
      className={`flex h-5 w-[8.25rem] shrink-0 items-center gap-1.5 overflow-hidden transition-opacity duration-150 ${
        props.loading ? "opacity-100" : "pointer-events-none opacity-0"
      }`}
      aria-live="polite"
      aria-hidden={!props.loading}
    >
      <span
        className="h-2 w-2 shrink-0 animate-pulse rounded-full"
        style={{ backgroundColor: props.accentHex }}
        aria-hidden
      />
      <span
        className="truncate text-[11px] font-headline uppercase tracking-wider"
        style={{ color: props.accentHex }}
      >
        Updating preview…
      </span>
    </div>
  );

  return (
    <div
      className={`fixed inset-x-0 bottom-0 z-40 border-t backdrop-blur-sm lg:left-64 ${
        isLight ? "border-slate-200 bg-white/95" : "border-[#424753]/50 bg-[#0f1419]/95"
      }`}
    >
      <button
        type="button"
        onClick={props.onExpand}
        className={`absolute left-1/2 top-0 flex -translate-x-1/2 -translate-y-1/2 items-center gap-1.5 rounded-full border px-4 py-1.5 text-[12px] font-headline uppercase tracking-wider shadow-lg transition-colors ${
          isLight ? "border-slate-300 bg-white text-slate-800 hover:bg-slate-50" : "border-[#4b5563] bg-[#1a2029] text-slate-100 hover:bg-[#222a35]"
        }`}
      >
        <span className="material-symbols-outlined" style={{ fontSize: 18, color: props.accentHex }}>
          open_in_full
        </span>
        Full preview
      </button>

      <div className="mx-auto flex max-w-[90rem] flex-col gap-2 px-4 pb-3 pt-4">
        {props.switcher ? <div className="flex min-h-8 min-w-0 items-center">{props.switcher}</div> : null}
        <div className="flex flex-wrap items-center gap-3">
          {!props.switcher ? (
            <div className="flex min-w-0 items-center gap-1">{previewUpdating}</div>
          ) : null}
          <div className={`flex min-w-0 flex-1 items-center gap-2 text-[12px] ${theme.muted}`}>
            <span className={props.switcher ? "min-w-0" : "min-w-0 truncate"}>
              {stats.length ? stats.join(" · ") : ""}
            </span>
            {delta ? (
              <span key={delta.tick} className="dock-delta-fade shrink-0 font-mono">
                {delta.added ? <span className="text-emerald-400">+{delta.added}</span> : null}
                {delta.added && delta.removed ? " " : null}
                {delta.removed ? <span className="text-red-400">−{delta.removed}</span> : null}
              </span>
            ) : null}
          </div>
          <div className="ml-auto flex items-center gap-3">
            {props.switcher ? previewUpdating : null}
            {props.actions}
          </div>
          <div className="flex items-center">
            <button
              type="button"
              onClick={() => setPrefs({ minimized: !prefs.minimized })}
              className={`material-symbols-outlined rounded p-1 ${theme.iconAction}`}
              style={{ fontSize: 18 }}
              title={prefs.minimized ? "Show posters" : "Hide posters"}
              aria-label={prefs.minimized ? "Show posters" : "Hide posters"}
            >
              {prefs.minimized ? "expand_less" : "expand_more"}
            </button>
          </div>
        </div>

        {props.notice ? <p className="text-[12px] text-amber-300/90">{props.notice}</p> : null}
        {(() => {
          const listOutside =
            props.outsideLookaheadCount ??
            (p?.lineup_summary?.outside_lookahead ?? p?.outside_lookahead_count ?? 0);
          const setOutside = props.setOutsideLookaheadCount ?? 0;
          const totalOutside = Math.max(listOutside, setOutside);
          if (!props.ignoreLookahead && totalOutside > 0 && props.onEnableIgnoreLookahead) {
            const label =
              setOutside > listOutside && listOutside > 0
                ? `${listOutside} on this list (${setOutside} unique across set) outside your global lookahead window (will not appear in Plex yet).`
                : setOutside > 0 && listOutside === 0
                  ? `${setOutside} unique title${setOutside === 1 ? "" : "s"} across this set outside your global lookahead window (will not appear in Plex yet).`
                  : `${listOutside} title${listOutside === 1 ? "" : "s"} outside your global lookahead window (will not appear in Plex yet).`;
            return (
              <div
                className={`flex flex-wrap items-center gap-2 text-[12px] ${
                  isLight ? "text-violet-700" : "text-violet-300"
                }`}
              >
                <span>{label}</span>
                <button
                  type="button"
                  onClick={props.onEnableIgnoreLookahead}
                  className={`rounded border px-2 py-0.5 text-[11px] font-headline uppercase tracking-wider transition-colors ${
                    isLight
                      ? "border-violet-400 bg-violet-50 text-violet-800 hover:bg-violet-100"
                      : "border-violet-400/60 bg-violet-500/15 text-violet-200 hover:bg-violet-500/25"
                  }`}
                >
                  Switch to Match list
                </button>
              </div>
            );
          }
          return null;
        })()}
        {lineupSummary ? (
          <LineupLegend
            mutedClass={theme.muted}
            summary={lineupSummary}
            mode={lineupMode}
            outside={outsideCount}
            outsideLabel={allLibrariesView ? "Not in any selected library" : undefined}
          />
        ) : sampleLegendSummary ? (
          <LineupLegend
            mutedClass={theme.muted}
            summary={sampleLegendSummary}
            outside={outsideCount}
            outsideLabel={allLibrariesView ? "Not in any selected library" : undefined}
          />
        ) : null}

        {libraries.length > 1 && props.onFocusLibraryChange ? (
          <PreviewLibraryChips
            themeMode={props.themeMode}
            accentHex={props.accentHex}
            libraries={libraries}
            value={focusLibraryId}
            onChange={(id) => props.onFocusLibraryChange?.(id)}
          />
        ) : null}

        {!prefs.minimized ? (
          <div className="dock-filmstrip-outer">
            <div className="dock-filmstrip-row">
            {props.emptyMessage ? (
              <p className={`text-[13px] ${theme.muted}`}>{props.emptyMessage}</p>
            ) : props.error ? (
              <p className="text-[13px] text-red-400">{props.error}</p>
            ) : allItems.length ? (
              <>
                {allItems.map((item) => (
                  <FilmstripPoster
                    key={item.key}
                    item={item}
                    animate
                    width={64}
                    isLight={isLight}
                    tickLibraries={allLibrariesView ? libraries : undefined}
                  />
                ))}
              </>
            ) : props.loading ? (
              Array.from({ length: 10 }).map((_, i) => (
                <div
                  key={i}
                  className={`shrink-0 animate-pulse rounded-md ${theme.posterFallback}`}
                  style={{ width: 64, aspectRatio: "2 / 3" }}
                />
              ))
            ) : p ? (
              <p className={`text-[13px] ${theme.muted}`}>Nothing in your catalog matches yet.</p>
            ) : null}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
