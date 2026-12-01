import type { CatalogPreviewItem } from "../api/catalogSources";

function notStubbedLabel(reason?: string | null): string | null {
  if (!reason) return null;
  if (reason === "outside_lookahead") return "Outside lookahead";
  if (reason === "no_year") return "No year";
  if (reason === "dismissed") return "Hidden";
  return reason.replace(/_/g, " ");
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

export function CatalogListRowFilmstrip(props: {
  items: CatalogPreviewItem[];
  loading?: boolean;
  emptyHint?: string;
  posterWidth?: number;
  maxItems?: number;
}) {
  const width = props.posterWidth ?? 36;
  const max = props.maxItems ?? 20;
  const items = (props.items || []).slice(0, max);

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

  if (!items.length) {
    return props.emptyHint ? (
      <p className="text-[12px] text-slate-500 py-1">{props.emptyHint}</p>
    ) : null;
  }

  return (
    <div className="flex gap-1.5 overflow-x-auto overflow-y-hidden py-1 scrollbar-thin">
      {items.map((item, index) => {
        const key = item.tmdb_id ?? item.canonical_id ?? item.rank;
        const title = item.title || `Rank ${item.rank}`;
        const year = item.year ? ` (${item.year})` : "";
        return (
          <div
            key={String(key)}
            title={`#${item.rank} ${title}${year}${notStubbedLabel(item.not_stubbed_reason) ? ` · ${notStubbedLabel(item.not_stubbed_reason)}` : item.stub_state ? ` · ${item.stub_state}` : ""}`}
            className={`catalog-poster-in relative shrink-0 overflow-hidden rounded-md bg-[#1e2430] ${stubOutlineClass(item.stub_state || "pending", item.not_stubbed_reason)}`}
            style={{ width, aspectRatio: "2 / 3", animationDelay: `${Math.min(index, 11) * 28}ms` }}
          >
            {item.poster_url ? (
              <img
                src={item.poster_url}
                alt=""
                loading="lazy"
                className="h-full w-full object-cover"
              />
            ) : (
              <div className="flex h-full w-full items-center justify-center px-0.5 text-center text-[8px] leading-tight text-slate-500">
                {title}
              </div>
            )}
            {item.not_stubbed_reason === "outside_lookahead" ? (
              <span className="absolute left-0 right-0 top-0 bg-violet-950/80 px-0.5 text-[7px] font-headline leading-tight text-violet-100">
                Future
              </span>
            ) : null}
            <span className="absolute bottom-0 left-0 right-0 bg-black/65 px-0.5 text-[8px] font-headline tabular-nums text-white/90">
              #{item.rank}
            </span>
          </div>
        );
      })}
    </div>
  );
}
