import { useState } from "react";

/** Sync now vs wait (poster-overlay / Coming Soon style) after creating a Catalog Set. */

export type CatalogSetSyncChoice = "now" | "wait";

export function CatalogSetSyncConfirm(props: {
  accentHex?: string;
  busy?: boolean;
  listCount: number;
  titleSlots: number;
  maintainOn: boolean;
  onCancel: () => void;
  onConfirm: (choice: CatalogSetSyncChoice) => void;
}) {
  const accent = props.accentHex || "var(--brand-accent)";
  const [choice, setChoice] = useState<CatalogSetSyncChoice>("wait");
  const listLabel = props.listCount === 1 ? "1 list" : `${props.listCount} lists`;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !props.busy) props.onCancel();
      }}
    >
      <div className="w-full max-w-xl rounded-xl border border-[#424753]/50 bg-[#171c22] overflow-hidden shadow-2xl">
        <div className="px-5 py-4 border-b border-[#424753]/30">
          <h3 className="text-[18px] font-bold text-white font-headline">Create {listLabel}?</h3>
          <p className="text-[13px] text-slate-500 mt-1">
            Up to {props.titleSlots.toLocaleString()} titles ({listLabel} × top N). Fewer after overlap and titles
            already in Radarr.
            {props.maintainOn
              ? " Maintain Plex collection is on for each new list."
              : " Maintain Plex collection is off for each new list."}
          </p>
        </div>
        <div className="px-5 py-4 space-y-3">
          {(
            [
              {
                value: "now" as const,
                title: "Sync now",
                body: "Create the lists and run Catalog sync immediately so stubs (and collections, if Maintain is on) update right away.",
              },
              {
                value: "wait" as const,
                title: "Wait for next sync",
                body: "Create the lists only. They sync on the next scheduled or manual Catalog Run.",
              },
            ] as const
          ).map((opt) => {
            const selected = choice === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                disabled={props.busy}
                onClick={() => setChoice(opt.value)}
                className={`w-full rounded-xl border px-4 py-3 text-left transition-colors disabled:opacity-50 ${
                  selected ? "bg-[#0f1419]" : "border-[#424753]/40 bg-transparent hover:border-[#424753]/70"
                }`}
                style={selected ? { borderColor: `${accent}88` } : undefined}
              >
                <div className="text-[14px] font-medium text-slate-100">{opt.title}</div>
                <p className="mt-1 text-[13px] text-slate-500 leading-snug">{opt.body}</p>
              </button>
            );
          })}
        </div>
        <div className="px-5 py-3 border-t border-[#424753]/30 flex justify-end gap-2">
          <button
            type="button"
            className="rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/70 hover:text-white disabled:opacity-50"
            disabled={props.busy}
            onClick={props.onCancel}
          >
            Cancel
          </button>
          <button
            type="button"
            className="rounded-lg px-4 py-2 text-[13px] font-headline uppercase tracking-wider text-white/90 disabled:opacity-50"
            style={{ backgroundColor: `${accent}26`, border: `1px solid ${accent}66` }}
            disabled={props.busy}
            onClick={() => props.onConfirm(choice)}
          >
            {props.busy ? "Creating…" : "Create"}
          </button>
        </div>
      </div>
    </div>
  );
}
