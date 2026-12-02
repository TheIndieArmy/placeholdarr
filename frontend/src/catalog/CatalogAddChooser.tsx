/** Modal: choose one Catalog list vs a Set (many ordinary lists). */

export function CatalogAddChooser(props: {
  accentHex?: string;
  busy?: boolean;
  onCancel: () => void;
  onChooseList: () => void;
  onChooseSet: () => void;
}) {
  const accent = props.accentHex || "var(--brand-accent)";
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !props.busy) props.onCancel();
      }}
    >
      <div className="w-full max-w-xl rounded-xl border border-[#424753]/50 bg-[#171c22] overflow-hidden shadow-2xl">
        <div className="px-5 py-4 border-b border-[#424753]/30">
          <h3 className="text-[18px] font-bold text-white font-headline">Add to Catalog</h3>
          <p className="text-[13px] text-slate-500 mt-1">
            Lists invent sourced placeholders from TMDB. Sets create several separate lists at once.
          </p>
        </div>
        <div className="px-5 py-4 grid gap-3 sm:grid-cols-2">
          <button
            type="button"
            disabled={props.busy}
            onClick={props.onChooseList}
            className="rounded-xl border border-[#424753]/50 bg-[#0f1419]/80 px-4 py-4 text-left hover:border-slate-400/50 disabled:opacity-50 transition-colors"
          >
            <span className="material-symbols-outlined text-slate-300" style={{ fontSize: 28 }}>
              view_list
            </span>
            <div className="mt-2 text-[15px] font-medium text-slate-100">List</div>
            <p className="mt-1 text-[13px] text-slate-500 leading-snug">
              One list with its own top titles (Trending, Popular, or Discover with custom filters).
            </p>
          </button>
          <button
            type="button"
            disabled={props.busy}
            onClick={props.onChooseSet}
            className="rounded-xl border border-[#424753]/50 bg-[#0f1419]/80 px-4 py-4 text-left hover:border-slate-400/50 disabled:opacity-50 transition-colors"
            style={{ borderColor: `${accent}55` }}
          >
            <span className="material-symbols-outlined text-slate-300" style={{ fontSize: 28 }}>
              grid_view
            </span>
            <div className="mt-2 text-[15px] font-medium text-slate-100">Set</div>
            <p className="mt-1 text-[13px] text-slate-500 leading-snug">
              Several separate lists at once, for example one per genre. Each can be edited on its own afterward.
            </p>
          </button>
        </div>
        <div className="px-5 py-3 border-t border-[#424753]/30 flex justify-end">
          <button
            type="button"
            className="rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/70 hover:text-white disabled:opacity-50"
            disabled={props.busy}
            onClick={props.onCancel}
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
