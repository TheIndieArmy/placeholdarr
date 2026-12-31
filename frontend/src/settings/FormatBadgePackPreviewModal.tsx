import type { PosterLayoutCatalog } from "./PosterLayoutDesigner";

type PackRow = NonNullable<PosterLayoutCatalog["format_badges"]>["packs"][number];

type Props = {
  open: boolean;
  packId: string;
  catalog: PosterLayoutCatalog | null;
  onClose: () => void;
};

const FAMILY_LABELS: Record<string, string> = {
  resolution: "Resolution",
  hdr: "HDR",
  audio: "Audio",
  edition: "Edition",
};

function assetUrl(packId: string, family: string, key: string): string {
  return `/api/settings/poster-layouts/format-badge-packs/${encodeURIComponent(packId)}/${encodeURIComponent(family)}/${encodeURIComponent(key)}.png`;
}

export default function FormatBadgePackPreviewModal({ open, packId, catalog, onClose }: Props) {
  if (!open) return null;
  const packs = catalog?.format_badges?.packs || [];
  const pack: PackRow | undefined = packs.find((p) => p.id === packId);
  const display = pack?.display_name || packId;
  const families = catalog?.format_badges?.families || ["resolution", "hdr", "audio", "edition"];
  const displayByKey = catalog?.format_badges?.display_by_key || {};

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4 py-8"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-[#424753]/40 bg-[#171c22]">
        <div className="flex items-center justify-between gap-3 border-b border-[#424753]/30 px-5 py-4">
          <div>
            <h3 className="text-[18px] font-bold text-white font-headline">Badge pack preview</h3>
            <p className="text-[13px] text-slate-400 mt-0.5">{display}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-[#424753]/55 px-3 py-1.5 text-[13px] text-slate-300 hover:text-white"
          >
            Close
          </button>
        </div>
        <div className="overflow-y-auto px-5 py-4 space-y-6">
          {!pack ? (
            <p className="text-sm text-slate-400">Pack not found.</p>
          ) : (
            families.map((family) => {
              const keys: string[] = pack.keys?.[family] || [];
              return (
                <div key={family}>
                  <h4 className="text-[13px] font-semibold text-slate-200 mb-2">
                    {FAMILY_LABELS[family] || family}
                  </h4>
                  {keys.length === 0 ? (
                    <p className="text-[12px] text-slate-500">No badges in this pack.</p>
                  ) : (
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {keys.map((key) => (
                        <div
                          key={key}
                          className="flex items-center gap-3 rounded-lg border border-[#424753]/40 bg-[#0b111b]/60 px-3 py-2"
                        >
                          <div
                            className="flex h-14 min-w-[120px] flex-1 items-center justify-center rounded checker p-1"
                            style={{
                              backgroundImage:
                                "linear-gradient(45deg,#2a2f38 25%,transparent 25%),linear-gradient(-45deg,#2a2f38 25%,transparent 25%),linear-gradient(45deg,transparent 75%,#2a2f38 75%),linear-gradient(-45deg,transparent 75%,#2a2f38 75%)",
                              backgroundSize: "12px 12px",
                              backgroundPosition: "0 0, 0 6px, 6px -6px, -6px 0",
                            }}
                          >
                            <img
                              src={assetUrl(packId, family, key)}
                              alt={displayByKey[key] || key}
                              className="max-h-12 max-w-full object-contain"
                            />
                          </div>
                          <div className="min-w-0 text-[11px] text-slate-400">
                            <div className="font-mono text-slate-200">{key}</div>
                            <div className="truncate">{displayByKey[key] || key}</div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}