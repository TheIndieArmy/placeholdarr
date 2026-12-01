import { useEffect, useState, type ReactNode } from "react";
import type { CatalogPreviewItem } from "../api/catalogSources";
import { CatalogListRowFilmstrip } from "./CatalogListRowFilmstrip";

/** Bottom filmstrip dock + expandable full-preview sheet (201 PreviewDock pattern). */
export function CatalogPreviewDock(props: {
  accentHex: string;
  items: CatalogPreviewItem[];
  loading: boolean;
  error?: string | null;
  capN: number;
  actions: ReactNode;
}) {
  const [minimized, setMinimized] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const accent = props.accentHex || "var(--brand-accent)";

  useEffect(() => {
    if (!sheetOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSheetOpen(false);
    };
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [sheetOpen]);

  const countLabel = props.loading
    ? "Updating…"
    : `${props.items.length} title${props.items.length === 1 ? "" : "s"}`;

  return (
    <>
      <div className="fixed inset-x-0 bottom-0 z-40 border-t border-[#424753]/50 bg-[#0f1419]/95 backdrop-blur-sm md:left-16 lg:left-64">
        <button
          type="button"
          onClick={() => setSheetOpen(true)}
          className="absolute left-1/2 top-0 flex -translate-x-1/2 -translate-y-1/2 items-center gap-1.5 rounded-full border border-[#4b5563] bg-[#1a2029] px-4 py-1.5 text-[12px] font-headline uppercase tracking-wider text-slate-100 shadow-lg transition-colors hover:bg-[#222a35]"
        >
          <span className="material-symbols-outlined" style={{ fontSize: 18, color: accent }}>
            open_in_full
          </span>
          Full preview
        </button>

        <div className="mx-auto flex max-w-[90rem] flex-col gap-2 px-4 pb-3 pt-4">
          <div className="flex flex-wrap items-center gap-3">
            <div className="min-w-0 flex-1">
              <div className="text-[12px] font-headline uppercase tracking-widest text-slate-400">Live preview</div>
              <p className="truncate text-[12px] text-slate-500">
                Exact top {props.capN} from TMDB · {countLabel}
              </p>
            </div>
            <div
              className={`flex h-5 items-center gap-1.5 transition-opacity ${
                props.loading ? "opacity-100" : "pointer-events-none opacity-0"
              }`}
              aria-live="polite"
            >
              <span className="h-2 w-2 shrink-0 animate-pulse rounded-full" style={{ backgroundColor: accent }} />
              <span
                className="text-[11px] font-headline uppercase tracking-wider"
                style={{ color: accent }}
              >
                Updating…
              </span>
            </div>
            <div className="ml-auto flex items-center gap-2">
              {props.actions}
              <button
                type="button"
                onClick={() => setMinimized((v) => !v)}
                className="material-symbols-outlined rounded p-1 text-slate-400 hover:bg-[#1e2430] hover:text-white"
                style={{ fontSize: 18 }}
                title={minimized ? "Show posters" : "Hide posters"}
                aria-label={minimized ? "Show posters" : "Hide posters"}
              >
                {minimized ? "expand_less" : "expand_more"}
              </button>
            </div>
          </div>

          {!minimized ? (
            <div className="space-y-2">
              {props.error ? <p className="text-[13px] text-amber-400">{props.error}</p> : null}
              <CatalogListRowFilmstrip
                items={props.items}
                loading={props.loading && props.items.length === 0}
                emptyHint={
                  props.loading ? undefined : "No titles yet. Check TMDB and your filters."
                }
                posterWidth={56}
                maxItems={props.capN}
              />
              <CatalogPreviewLegend />
            </div>
          ) : null}
        </div>
      </div>

      {sheetOpen ? (
        <div className="fixed inset-0 z-[70] md:left-16 lg:left-64">
          <button
            type="button"
            className="absolute inset-0 bg-black/60 backdrop-blur-[2px]"
            aria-label="Close full preview"
            onClick={() => setSheetOpen(false)}
          />
          <div
            role="dialog"
            aria-modal="true"
            className="absolute inset-x-0 bottom-0 flex h-[88vh] flex-col rounded-t-2xl border-t border-[#424753]/60 bg-[#12161d] shadow-2xl"
          >
            <div className="flex items-center gap-3 border-b border-[#424753]/40 px-5 py-3">
              <div className="min-w-0 flex-1">
                <div className="truncate text-[16px] font-headline font-bold text-white">
                  Live preview · top {props.capN}
                </div>
                <p className="text-[12px] text-slate-500">{countLabel}</p>
              </div>
              <button
                type="button"
                onClick={() => setSheetOpen(false)}
                className="flex items-center gap-1 rounded-lg border border-[#424753] px-3 py-1.5 text-[12px] font-headline uppercase tracking-wider text-slate-200 hover:bg-[#1e2430]"
              >
                <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                  close_fullscreen
                </span>
                Close
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
              <div className="mb-4">
                <CatalogPreviewLegend />
              </div>
              {props.error ? <p className="mb-3 text-[13px] text-amber-400">{props.error}</p> : null}
              {props.items.length ? (
                <div className="grid grid-cols-[repeat(auto-fill,minmax(6.5rem,1fr))] gap-3">
                  {props.items.map((item) => (
                    <CatalogSheetPoster key={`${item.rank}-${item.tmdb_id}`} item={item} />
                  ))}
                </div>
              ) : props.loading ? (
                <div className="grid grid-cols-[repeat(auto-fill,minmax(6.5rem,1fr))] gap-3">
                  {Array.from({ length: 12 }).map((_, i) => (
                    <div
                      key={i}
                      className="aspect-[2/3] animate-pulse rounded-md bg-[#1e2430] border border-[#424753]/30"
                    />
                  ))}
                </div>
              ) : (
                <p className="text-[13px] text-slate-500">No titles to show.</p>
              )}
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}

export function CatalogPreviewLegend(props?: { prefix?: string }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
      {props?.prefix ? <span className="text-slate-600">{props.prefix}</span> : null}
      <span className="inline-flex items-center gap-1">
        <span className="inline-block h-2.5 w-2.5 rounded-sm outline outline-2 outline-emerald-400/80" /> In Radarr
      </span>
      <span className="inline-flex items-center gap-1">
        <span className="inline-block h-2.5 w-2.5 rounded-sm outline outline-1 outline-sky-400/50" /> Sourced stub
      </span>
      <span className="inline-flex items-center gap-1">
        <span className="inline-block h-2.5 w-2.5 rounded-sm outline outline-2 outline-dashed outline-violet-400/80" />{" "}
        Outside lookahead
      </span>
      <span className="inline-flex items-center gap-1">
        <span className="inline-block h-2.5 w-2.5 rounded-sm outline outline-2 outline-dashed outline-slate-500/80" />{" "}
        Skipped
      </span>
      <span className="text-slate-600">Dropped off is a separate strip group, not an outline color.</span>
    </div>
  );
}

function stubOutlineClass(state: string, reason?: string | null): string {
  if (state === "not_stubbed" && reason === "outside_lookahead") {
    return "opacity-55 outline outline-2 outline-dashed outline-offset-[-2px] outline-violet-400/80";
  }
  switch (state) {
    case "arr":
      return "outline outline-2 outline-offset-[-2px] outline-emerald-400/80";
    case "sourced":
      return "outline outline-1 outline-offset-[-1px] outline-sky-400/50";
    case "not_stubbed":
      return "opacity-50 outline outline-2 outline-dashed outline-offset-[-2px] outline-slate-500/80";
    case "leaving":
      return "opacity-55 outline outline-2 outline-dashed outline-offset-[-2px] outline-amber-400/80";
    case "pending":
      return "opacity-70 outline outline-1 outline-dashed outline-offset-[-1px] outline-slate-500/60";
    default:
      return "outline outline-1 outline-offset-[-1px] outline-[#424753]/50";
  }
}

function notStubbedLabel(reason?: string | null): string | null {
  if (!reason) return null;
  if (reason === "outside_lookahead") return "Outside lookahead";
  if (reason === "no_year") return "No year";
  if (reason === "dismissed") return "Hidden";
  return reason.replace(/_/g, " ");
}

function CatalogSheetPoster(props: { item: CatalogPreviewItem }) {
  const item = props.item;
  const title = item.title || (item.rank != null ? `Rank ${item.rank}` : "Title");
  const skipLabel = notStubbedLabel(item.not_stubbed_reason);
  const rankLabel = item.rank != null ? `#${item.rank}` : item.last_rank != null ? `was #${item.last_rank}` : "";
  return (
    <div className="min-w-0">
      <div
        className={`relative aspect-[2/3] w-full overflow-hidden rounded-md bg-[#1e2430] ${stubOutlineClass(item.stub_state || "pending", item.not_stubbed_reason)}`}
        title={`${rankLabel ? `${rankLabel} ` : ""}${title}${item.year ? ` (${item.year})` : ""}${skipLabel ? ` · ${skipLabel}` : ""}`}
      >
        {item.poster_url ? (
          <img src={item.poster_url} alt="" loading="lazy" className="h-full w-full object-cover" />
        ) : (
          <div className="flex h-full w-full items-center justify-center px-1 text-center text-[10px] text-slate-500">
            {title}
          </div>
        )}
        {item.not_stubbed_reason === "outside_lookahead" ? (
          <span className="absolute left-0 right-0 top-0 bg-violet-950/80 px-1 py-0.5 text-[9px] font-headline text-violet-100">
            Outside lookahead
          </span>
        ) : null}
        {rankLabel ? (
          <span className="absolute bottom-0 left-0 right-0 bg-black/65 px-1 py-0.5 text-[10px] font-headline tabular-nums text-white/90">
            {rankLabel}
          </span>
        ) : null}
      </div>
      <p className="mt-1 truncate text-[11px] text-slate-400">{title}</p>
    </div>
  );
}
