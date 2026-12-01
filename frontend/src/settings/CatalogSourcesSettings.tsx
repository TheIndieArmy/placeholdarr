import { useCallback, useEffect, useRef, useState } from "react";
import {
  getCatalogSourcesMeta,
  removeAllCatalogSourcedStubs,
} from "../api/catalogSources";
import { defaultArrTagForName } from "./CatalogSourceEditor";

export const CATALOG_SOURCES_ARR_JSON_KEYS = [
  "CATALOG_RADARR_ADD_TARGET_JSON",
  "CATALOG_SONARR_ADD_TARGET_JSON",
] as const;

export const CATALOG_SOURCES_CUSTOM_PANEL_KEYS = new Set<string>([
  ...CATALOG_SOURCES_ARR_JSON_KEYS,
  "CATALOG_SOURCING_TAG",
  "CATALOG_PRUNE_HYSTERESIS_DAYS",
]);

function normalizePath(path: string): string {
  return path.trim().replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

function destLooksLikeRealLibrary(dest: string, values: Record<string, unknown>): boolean {
  const d = normalizePath(dest);
  if (!d) return false;
  const rawMap = String(values.LIBRARY_DESTINATION_MAP_JSON ?? "").trim();
  if (!rawMap) return false;
  try {
    const rows = JSON.parse(rawMap) as unknown;
    if (!Array.isArray(rows)) return false;
    for (const row of rows) {
      if (!row || typeof row !== "object") continue;
      const arrRoot = normalizePath(String((row as { arr_root_path?: string }).arr_root_path ?? ""));
      if (arrRoot && d === arrRoot) return true;
    }
  } catch {
    return false;
  }
  return false;
}

const btnSecondaryClass =
  "rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/70 hover:text-white disabled:cursor-not-allowed disabled:opacity-50";

/** Settings plumbing for Catalog sourcing (lists live on the Catalog page). */
export function CatalogSourcesSettings(props: {
  values: Record<string, unknown>;
  accentHex?: string;
  onChange: (key: string, value: unknown) => void;
  fieldsSlot?: React.ReactNode;
  onOpenCatalog?: () => void;
}) {
  const dest = String(props.values.CATALOG_SOURCED_DEST_FOLDER ?? "").trim();
  const destWarn = destLooksLikeRealLibrary(dest, props.values);

  const [busy, setBusy] = useState(false);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const destSeededRef = useRef(false);
  const onChangeRef = useRef(props.onChange);
  onChangeRef.current = props.onChange;
  const valuesRef = useRef(props.values);
  valuesRef.current = props.values;

  const seedSuggestedDest = useCallback(async () => {
    if (destSeededRef.current) return;
    try {
      const meta = await getCatalogSourcesMeta();
      destSeededRef.current = true;
      const suggested = meta.suggested_dest || meta.readiness?.suggested_dest;
      const movieFolder = String(
        suggested?.dest_folder || valuesRef.current.MOVIE_LIBRARY_FOLDER || "",
      ).trim();
      const currentDest = String(valuesRef.current.CATALOG_SOURCED_DEST_FOLDER ?? "").trim();
      if (!currentDest && movieFolder) {
        onChangeRef.current("CATALOG_SOURCED_DEST_FOLDER", movieFolder);
      }
      const currentPlex = Number(valuesRef.current.CATALOG_SOURCED_PLEX_SECTION_ID ?? 0) || 0;
      const suggestedPlex =
        Number(suggested?.plex_section_id ?? valuesRef.current.PLEX_MOVIE_SECTION_ID ?? 0) || 0;
      if (!currentPlex && suggestedPlex) {
        onChangeRef.current("CATALOG_SOURCED_PLEX_SECTION_ID", suggestedPlex);
      }
    } catch {
      // Prefill is best-effort; Settings fields still work without meta.
    }
  }, []);

  useEffect(() => {
    void seedSuggestedDest();
  }, [seedSuggestedDest]);

  useEffect(() => {
    if (destSeededRef.current) return;
    const currentDest = String(props.values.CATALOG_SOURCED_DEST_FOLDER ?? "").trim();
    const movieFolder = String(props.values.MOVIE_LIBRARY_FOLDER ?? "").trim();
    if (!currentDest && movieFolder) {
      destSeededRef.current = true;
      props.onChange("CATALOG_SOURCED_DEST_FOLDER", movieFolder);
    }
  }, [props.values.CATALOG_SOURCED_DEST_FOLDER, props.values.MOVIE_LIBRARY_FOLDER, props.onChange]);

  return (
    <div className="space-y-6">
      {props.fieldsSlot}

      {destWarn ? (
        <div className="rounded-lg border border-yellow-500/40 bg-yellow-500/10 px-4 py-3 text-[14px] text-yellow-200">
          This folder matches a Radarr library root from Paths. Prefer a separate placeholder library so real downloads
          and placeholders stay apart.
        </div>
      ) : null}

      <div className="rounded-xl border border-[#424753]/40 bg-[#12161c] px-4 py-4 space-y-2">
        <div className="text-[13px] font-headline uppercase tracking-widest text-slate-400">Catalog lists</div>
        <p className="text-[13px] text-slate-500">
          Create TMDB lists, run sync, and maintain Plex shelves from the Catalog page. This Settings section only
          controls enablement, destination, Plex section, and the global placeholder cap.
        </p>
        {props.onOpenCatalog ? (
          <button type="button" className={btnSecondaryClass} onClick={props.onOpenCatalog}>
            Open Catalog
          </button>
        ) : null}
      </div>

      <div className="rounded-xl border border-[#424753]/40 bg-[#12161c] px-4 py-4 space-y-2">
        <div className="text-[13px] font-headline uppercase tracking-widest text-slate-400">
          Remove all sourced placeholders
        </div>
        <p className="text-[13px] text-slate-500">
          Clears placeholders created by catalog sources only. Radarr titles and hidden titles are left alone.
        </p>
        {actionMsg ? <p className="text-[13px] text-slate-300">{actionMsg}</p> : null}
        <button
          type="button"
          className={btnSecondaryClass}
          disabled={busy}
          onClick={async () => {
            const preview = await removeAllCatalogSourcedStubs(false);
            const count = preview.sourced_stubs ?? 0;
            if (
              !window.confirm(
                count
                  ? `Remove ${count} sourced placeholder(s)? Radarr titles are not touched.`
                  : "There are no sourced placeholders to remove.",
              )
            ) {
              return;
            }
            if (!count) return;
            setBusy(true);
            try {
              const result = await removeAllCatalogSourcedStubs(true);
              setActionMsg(result.message || "Done.");
            } catch (e) {
              setActionMsg(e instanceof Error ? e.message : "Remove failed");
            } finally {
              setBusy(false);
            }
          }}
        >
          Remove all sourced placeholders…
        </button>
      </div>
    </div>
  );
}

export { defaultArrTagForName };
