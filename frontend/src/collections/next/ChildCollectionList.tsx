import type { ThemeMode } from "../../brandTypes";
import type { CollectionPreviewSetRow } from "../../types/api";
import { getCollectionTheme } from "../collectionTheme";

const SOURCE_LABELS: Record<string, string> = {
  tmdb: "TMDB",
  library: "Catalog",
  arr_tag: "Arr tag",
};

export function ChildCollectionList(props: {
  themeMode: ThemeMode;
  accentHex: string;
  rows: CollectionPreviewSetRow[];
  selectedTitle: string | null;
  onSelect: (title: string) => void;
  loading?: boolean;
  isTmdbSet?: boolean;
  autoAddEnabled?: boolean;
  uniqueMissingTotal?: number;
  wouldAddTotal?: number;
}) {
  const isLight = props.themeMode === "light";
  const theme = getCollectionTheme(isLight);
  const belowMinCount = props.rows.filter((r) => r.skipped === "below_min").length;
  const builtCount = props.rows.length - belowMinCount;

  return (
    <div className={`${theme.blockCard} overflow-hidden`}>
      <div className={`border-b px-4 py-3 space-y-1 ${theme.divider}`}>
        <div className="flex items-center gap-2">
          <div className={`flex-1 ${theme.blockTitle}`}>Collections in this set</div>
          {props.rows.length ? (
            <span className={`text-[12px] font-mono ${theme.muted}`}>
              {builtCount} built
              {belowMinCount ? ` · ${belowMinCount} below min` : ""}
            </span>
          ) : null}
        </div>
        {props.isTmdbSet && (props.uniqueMissingTotal ?? 0) > 0 ? (
          <div className={`text-[12px] ${props.autoAddEnabled ? "text-amber-300/90" : theme.muted}`}>
            {props.autoAddEnabled
              ? `Will add ${props.wouldAddTotal ?? props.uniqueMissingTotal} unique missing title${
                  (props.wouldAddTotal ?? props.uniqueMissingTotal) === 1 ? "" : "s"
                } across all collections`
              : `${props.uniqueMissingTotal} unique title${
                  props.uniqueMissingTotal === 1 ? "" : "s"
                } not in your catalog yet`}
          </div>
        ) : (
          <div className={`text-[12px] ${theme.muted}`}>
            Pick any collection to inspect its titles. Below min only affects building the Plex shelf.
          </div>
        )}
      </div>
      {props.loading ? (
        <p className={`p-4 text-[13px] ${theme.muted}`}>Loading…</p>
      ) : !props.rows.length ? (
        <p className={`p-4 text-[13px] ${theme.muted}`}>No collections match yet.</p>
      ) : (
        <ul className={`max-h-[60vh] divide-y overflow-y-auto ${isLight ? "divide-slate-200" : "divide-[#424753]/25"}`}>
          {props.rows.map((row) => {
            const active = props.selectedTitle === row.title;
            const belowMin = row.skipped === "below_min";
            return (
              <li key={row.title}>
                <button
                  type="button"
                  onClick={() => props.onSelect(row.title)}
                  className={`flex w-full flex-col gap-1 px-4 py-2.5 text-left transition ${
                    active
                      ? isLight
                        ? "bg-sky-50"
                        : "bg-[#1e2430]"
                      : isLight
                        ? "hover:bg-slate-50"
                        : "hover:bg-[#1a2028]"
                  } ${belowMin ? "opacity-65" : ""}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={`truncate text-[14px] font-medium ${isLight ? "text-slate-900" : "text-slate-100"}`}
                      style={active ? { color: props.accentHex } : undefined}
                    >
                      {row.title}
                    </span>
                    <span className={`shrink-0 text-[11px] ${theme.muted}`}>
                      {SOURCE_LABELS[row.source ?? "library"] ?? row.source}
                    </span>
                  </div>
                  <div className={`flex flex-wrap gap-x-3 text-[11px] font-mono ${theme.muted}`}>
                    <span>In Plex {row.in_target_library ?? row.selected}</span>
                    {props.isTmdbSet && row.after_filters != null ? (
                      <span>Top {row.after_filters}</span>
                    ) : null}
                    {props.isTmdbSet && (row.missing_from_arr_count ?? 0) > 0 ? (
                      <span className={props.autoAddEnabled ? "text-amber-300/90" : undefined}>
                        {props.autoAddEnabled
                          ? `Will add ${row.would_add ?? row.missing_from_arr_count}`
                          : `Missing ${row.missing_from_arr_count}`}
                      </span>
                    ) : null}
                    {belowMin ? (
                      <span
                        className={isLight ? "text-amber-800" : "text-amber-300"}
                        title={`Needs at least ${row.min_items ?? "?"} titles in Plex to build this collection`}
                      >
                        Below min ({row.min_items ?? "?"})
                      </span>
                    ) : null}
                  </div>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
