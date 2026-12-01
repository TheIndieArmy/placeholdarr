import type { CatalogPreviewItem } from "../api/catalogSources";

function notStubbedLabel(reason?: string | null): string | null {
  if (!reason) return null;
  if (reason === "outside_lookahead") return "Outside lookahead";
  if (reason === "no_year") return "No year";
  if (reason === "dismissed") return "Hidden";
  return reason.replace(/_/g, " ");
}

function assetOutlineClass(item: CatalogPreviewItem): string {
  const asset = item.asset || null;
  const reason = item.asset_reason || item.not_stubbed_reason;
  const lifecycle = item.lifecycle || (item.stub_state === "leaving" ? "leaving" : "active");
  const dropped = lifecycle === "leaving";

  if ((asset === "none" || item.stub_state === "not_stubbed") && reason === "outside_lookahead") {
    return "opacity-55 outline outline-2 outline-dashed outline-offset-[-2px] outline-violet-400/80";
  }
  if (asset === "arr" || item.stub_state === "arr") {
    return `${dropped ? "opacity-60 " : ""}outline outline-2 outline-offset-[-2px] outline-emerald-400/80`;
  }
  if (asset === "sourced" || item.stub_state === "sourced") {
    return `${dropped ? "opacity-60 " : ""}outline outline-1 outline-offset-[-1px] outline-sky-400/50`;
  }
  if (asset === "none" || item.stub_state === "not_stubbed") {
    return "opacity-50 outline outline-2 outline-dashed outline-offset-[-2px] outline-slate-500/80";
  }
  if (dropped || item.stub_state === "leaving") {
    return "opacity-55 outline outline-2 outline-dashed outline-offset-[-2px] outline-amber-400/70";
  }
  if (item.stub_state === "pending") {
    return "opacity-70 outline outline-1 outline-dashed outline-offset-[-1px] outline-slate-500/60";
  }
  return "outline outline-1 outline-offset-[-1px] outline-[#424753]/50";
}

function posterTooltip(item: CatalogPreviewItem): string {
  const title = item.title || "Untitled";
  const year = item.year ? ` (${item.year})` : "";
  const lifecycle = item.lifecycle || (item.stub_state === "leaving" ? "leaving" : "active");
  if (lifecycle === "leaving") {
    const was = item.last_rank != null ? `was #${item.last_rank}` : "dropped off";
    const hint = item.prune_hint ? ` · ${item.prune_hint}` : "";
    return `Dropped off · ${was} · ${title}${year}${hint}`;
  }
  const rank = item.rank != null ? `#${item.rank} ` : "";
  const skipped = notStubbedLabel(item.asset_reason || item.not_stubbed_reason);
  return `${rank}${title}${year}${skipped ? ` · ${skipped}` : ""}`;
}

function PosterTile(props: {
  item: CatalogPreviewItem;
  width: number;
  index: number;
  showRank: boolean;
}) {
  const { item, width, index, showRank } = props;
  const key = item.tmdb_id ?? item.canonical_id ?? `${item.last_rank ?? item.rank}-${index}`;
  const title = item.title || (item.rank != null ? `Rank ${item.rank}` : "Title");
  const lifecycle = item.lifecycle || (item.stub_state === "leaving" ? "leaving" : "active");
  return (
    <div
      key={String(key)}
      title={posterTooltip(item)}
      className={`catalog-poster-in relative shrink-0 overflow-hidden rounded-md bg-[#1e2430] ${assetOutlineClass(item)}`}
      style={{ width, aspectRatio: "2 / 3", animationDelay: `${Math.min(index, 11) * 28}ms` }}
    >
      {item.poster_url ? (
        <img src={item.poster_url} alt="" loading="lazy" className="h-full w-full object-cover" />
      ) : (
        <div className="flex h-full w-full items-center justify-center px-0.5 text-center text-[8px] leading-tight text-slate-500">
          {title}
        </div>
      )}
      {(item.asset_reason || item.not_stubbed_reason) === "outside_lookahead" ? (
        <span className="absolute left-0 right-0 top-0 bg-violet-950/80 px-0.5 text-[7px] font-headline leading-tight text-violet-100">
          Future
        </span>
      ) : null}
      {lifecycle === "leaving" ? (
        <span className="absolute bottom-0 left-0 right-0 bg-amber-950/80 px-0.5 text-[7px] font-headline leading-tight text-amber-100">
          Dropped
        </span>
      ) : showRank && item.rank != null ? (
        <span className="absolute bottom-0 left-0 right-0 bg-black/65 px-0.5 text-[8px] font-headline tabular-nums text-white/90">
          #{item.rank}
        </span>
      ) : null}
    </div>
  );
}

export function CatalogListRowFilmstrip(props: {
  items: CatalogPreviewItem[];
  droppedOff?: CatalogPreviewItem[];
  activeTotal?: number;
  droppedOffTotal?: number;
  loading?: boolean;
  emptyHint?: string;
  posterWidth?: number;
  maxItems?: number;
  maxDropped?: number;
}) {
  const width = props.posterWidth ?? 36;
  const max = props.maxItems ?? 20;
  const maxDropped = props.maxDropped ?? 12;
  const active = (props.items || []).slice(0, max);
  const dropped = (props.droppedOff || []).slice(0, maxDropped);
  const activeTotal = props.activeTotal ?? active.length;
  const droppedTotal = props.droppedOffTotal ?? dropped.length;
  const droppedMore = Math.max(0, droppedTotal - dropped.length);

  if (props.loading) {
    return (
      <div className="flex gap-1.5 overflow-hidden py-1" aria-busy="true" aria-label="Refreshing list">
        {Array.from({ length: 8 }).map((_, i) => (
          <div
            key={i}
            className="shrink-0 animate-pulse rounded-md bg-[#1e2430] border border-[#424753]/30"
            style={{ width, aspectRatio: "2 / 3", animationDelay: `${i * 40}ms` }}
          />
        ))}
      </div>
    );
  }

  if (!active.length && !dropped.length) {
    return props.emptyHint ? (
      <p className="text-[12px] text-slate-500 py-1">{props.emptyHint}</p>
    ) : null;
  }

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] uppercase tracking-wider text-slate-500">
        <span>
          On list now · {Math.min(active.length, activeTotal)} of {activeTotal}
        </span>
        {droppedTotal > 0 ? (
          <span className="text-amber-400/80">
            Dropped off · {dropped.length}
            {droppedMore > 0 ? ` (+${droppedMore} more)` : ""}
          </span>
        ) : null}
      </div>
      <div className="flex gap-1.5 overflow-x-auto overflow-y-hidden py-1 scrollbar-thin">
        {active.map((item, index) => (
          <PosterTile key={`a-${item.tmdb_id ?? item.canonical_id ?? index}`} item={item} width={width} index={index} showRank />
        ))}
        {dropped.length ? (
          <div
            className="mx-1 w-px shrink-0 self-stretch bg-[#424753]/70"
            aria-hidden
            title="Dropped off this list"
          />
        ) : null}
        {dropped.map((item, index) => (
          <PosterTile
            key={`d-${item.tmdb_id ?? item.canonical_id ?? index}`}
            item={item}
            width={width}
            index={active.length + index}
            showRank={false}
          />
        ))}
      </div>
    </div>
  );
}
