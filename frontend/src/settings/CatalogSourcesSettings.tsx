import { useCallback, useEffect, useRef, useState } from "react";
import {
  createCatalogSource,
  deleteCatalogSource,
  getCatalogSourcesMeta,
  listCatalogSources,
  previewCatalogSource,
  removeAllCatalogSourcedStubs,
  runCatalogSourcesSync,
  updateCatalogSource,
  type CatalogLocaleOption,
  type CatalogPreviewItem,
  type CatalogSourceRow,
  type CatalogSourceTotals,
  type CatalogSourceTypeOption,
} from "../api/catalogSources";
import { getCollectionArrAddOptions } from "../api/collections";
import type { CollectionArrAddInstanceOptions } from "../types/api";
import {
  CatalogSourceEditor,
  defaultArrTagForName,
  listArrComplete,
  parseListConfig,
} from "./CatalogSourceEditor";
import { CatalogListRowFilmstrip } from "./CatalogListRowFilmstrip";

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

function TotalsStrip(props: { totals: CatalogSourceTotals | null }) {
  const t = props.totals;
  const cells = [
    { label: "On lists", value: t?.members ?? 0 },
    { label: "In Radarr", value: t?.covered_by_arr ?? 0 },
    { label: "Skipped", value: t?.not_stubbed ?? 0 },
    { label: "Placeholders", value: t?.sourced_stubs ?? 0 },
    { label: "Leaving soon", value: t?.leaving ?? 0 },
    {
      label: "Cap used",
      value: t ? `${t.global_cap_used} / ${t.global_cap}` : "0 / —",
    },
  ];
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
      {cells.map((c) => (
        <div
          key={c.label}
          className="rounded-lg border border-[#424753]/35 bg-[#0f1419]/80 px-3 py-2"
        >
          <div className="text-[11px] uppercase tracking-widest text-slate-500">{c.label}</div>
          <div className="text-[16px] font-medium text-slate-100 mt-0.5">{c.value}</div>
        </div>
      ))}
    </div>
  );
}

const btnSecondaryClass =
  "rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/70 hover:text-white disabled:cursor-not-allowed disabled:opacity-50";

function listSummaryLine(s: CatalogSourceRow): string {
  const cfg = parseListConfig(s.config, s.name);
  const bits = [
    s.source_type,
    `top ${s.cap_n}`,
    s.enabled ? "on" : "off",
    cfg.region === "ALL" ? "all regions" : cfg.region,
  ];
  if (cfg.original_language) bits.push(cfg.original_language);
  if (cfg.arr_instance_key) bits.push(cfg.arr_instance_key);
  if (cfg.arr_tag) bits.push(cfg.arr_tag);
  bits.push(`${cfg.prune_days}d`);
  if (cfg.ignore_lookahead) bits.push("ignore lookahead");
  bits.push("movies");
  return bits.join(" · ");
}

function CatalogSourceListRow(props: {
  source: CatalogSourceRow;
  enabled: boolean;
  busy: boolean;
  syncRunning: boolean;
  /** Extra gate for Run (e.g. missing dest folder). Edit/Delete stay on `enabled`. */
  runDisabled?: boolean;
  onEdit: () => void;
  onRun: () => void;
  onDelete: () => void;
}) {
  const s = props.source;
  const cfg = parseListConfig(s.config, s.name);
  const incomplete = !listArrComplete(cfg);
  const membership = s.preview_items || [];
  const [liveItems, setLiveItems] = useState<CatalogPreviewItem[]>([]);
  const [liveLoading, setLiveLoading] = useState(false);
  const needLive = membership.length === 0;
  const region = cfg.region;
  const originalLanguage = cfg.original_language;

  useEffect(() => {
    if (!needLive) {
      setLiveItems([]);
      return;
    }
    let cancelled = false;
    setLiveLoading(true);
    void previewCatalogSource({
      source_type: s.source_type,
      cap_n: s.cap_n,
      config: {
        region,
        original_language: originalLanguage,
      },
      source_id: s.id,
      limit: 12,
    })
      .then((res) => {
        if (cancelled) return;
        setLiveItems(res.ok ? res.items || [] : []);
      })
      .catch(() => {
        if (!cancelled) setLiveItems([]);
      })
      .finally(() => {
        if (!cancelled) setLiveLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [needLive, s.id, s.source_type, s.cap_n, region, originalLanguage]);

  const filmstripItems = membership.length ? membership : liveItems;

  return (
    <div className="rounded-lg border border-[#424753]/35 bg-[#0f1419]/80 px-4 py-3 space-y-2">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <button
            type="button"
            className="text-left text-[15px] text-slate-100 font-medium truncate hover:text-white"
            disabled={!props.enabled || props.busy}
            onClick={props.onEdit}
          >
            {s.name}
          </button>
          <div className="text-[12px] text-slate-500 mt-0.5 truncate">{listSummaryLine(s)}</div>
          {s.last_run_at ? (
            <div className="text-[12px] text-slate-500 mt-0.5">
              Last sync {new Date(s.last_run_at).toLocaleString()}
              {s.last_run_summary && typeof s.last_run_summary.members === "number"
                ? ` · ${s.last_run_summary.members} on list`
                : ""}
            </div>
          ) : null}
          {incomplete ? (
            <div className="text-[12px] text-yellow-300/90 mt-1">
              Needs a Radarr instance, quality profile, and root folder.
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={!props.enabled || props.busy}
            onClick={props.onEdit}
          >
            Edit
          </button>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={
              !props.enabled || props.busy || props.syncRunning || props.runDisabled || incomplete
            }
            onClick={props.onRun}
          >
            Run
          </button>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={!props.enabled || props.busy}
            onClick={props.onDelete}
          >
            Delete
          </button>
        </div>
      </div>
      <CatalogListRowFilmstrip
        items={filmstripItems}
        loading={needLive && liveLoading}
        emptyHint={
          needLive && !liveLoading
            ? "No preview yet. Open the list or run sync after TMDB is configured."
            : undefined
        }
        posterWidth={40}
        maxItems={12}
      />
      {!needLive ? (
        <p className="text-[11px] text-slate-600">From last sync · solid green = in Radarr · dashed = skipped / leaving</p>
      ) : liveItems.length ? (
        <p className="text-[11px] text-slate-600">Live TMDB preview until the first sync</p>
      ) : null}
    </div>
  );
}

export function CatalogSourcesSettings(props: {
  values: Record<string, unknown>;
  accentHex?: string;
  onChange: (key: string, value: unknown) => void;
  fieldsSlot?: React.ReactNode;
}) {
  const enabled = Boolean(props.values.ENABLE_CATALOG_SOURCING);
  const dest = String(props.values.CATALOG_SOURCED_DEST_FOLDER ?? "").trim();
  const destWarn = destLooksLikeRealLibrary(dest, props.values);

  const [sources, setSources] = useState<CatalogSourceRow[]>([]);
  const [totals, setTotals] = useState<CatalogSourceTotals | null>(null);
  const [sourceTypes, setSourceTypes] = useState<CatalogSourceTypeOption[]>([]);
  const [regionOptions, setRegionOptions] = useState<CatalogLocaleOption[]>([]);
  const [languageOptions, setLanguageOptions] = useState<CatalogLocaleOption[]>([]);
  const [instances, setInstances] = useState<CollectionArrAddInstanceOptions[]>([]);
  const [instancesLoading, setInstancesLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<"add" | CatalogSourceRow | null>(null);
  const [syncRunning, setSyncRunning] = useState(false);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const destSeededRef = useRef(false);
  const onChangeRef = useRef(props.onChange);
  onChangeRef.current = props.onChange;
  const valuesRef = useRef(props.values);
  valuesRef.current = props.values;

  const refresh = useCallback(async () => {
    setLoadError(null);
    try {
      const [meta, list] = await Promise.all([getCatalogSourcesMeta(), listCatalogSources()]);
      setSourceTypes(meta.source_types || []);
      setTotals(list.totals || meta.totals);
      setSources(list.sources || []);
      setRegionOptions(meta.region_options || meta.readiness?.region_options || []);
      setLanguageOptions(meta.language_options || meta.readiness?.language_options || []);
      setSyncRunning(Boolean(meta.readiness?.sync_running));

      if (!destSeededRef.current) {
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
      }
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : "Failed to load catalog sources");
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Refresh lists/totals when enable/dest change (e.g. after Save Settings).
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void refresh();
    }, 350);
    return () => window.clearTimeout(timer);
  }, [enabled, dest, refresh]);

  useEffect(() => {
    let cancelled = false;
    setInstancesLoading(true);
    getCollectionArrAddOptions("movie")
      .then((data) => {
        if (!cancelled) setInstances(data.instances || []);
      })
      .catch(() => {
        if (!cancelled) setInstances([]);
      })
      .finally(() => {
        if (!cancelled) setInstancesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (destSeededRef.current) return;
    const currentDest = String(props.values.CATALOG_SOURCED_DEST_FOLDER ?? "").trim();
    const movieFolder = String(props.values.MOVIE_LIBRARY_FOLDER ?? "").trim();
    if (!currentDest && movieFolder) {
      destSeededRef.current = true;
      props.onChange("CATALOG_SOURCED_DEST_FOLDER", movieFolder);
    }
  }, [props.values.CATALOG_SOURCED_DEST_FOLDER, props.values.MOVIE_LIBRARY_FOLDER, props.onChange]);

  // Keep editing row fresh after refresh
  useEffect(() => {
    if (editing && typeof editing === "object") {
      const next = sources.find((s) => s.id === editing.id);
      if (next) setEditing(next);
    }
  }, [sources]); // eslint-disable-line react-hooks/exhaustive-deps

  const hasArrList = sources.some((s) => listArrComplete(parseListConfig(s.config, s.name)));
  // Match server readiness using current form values so Save Settings unlocks Run without a reload.
  const formRunAvailable = enabled && Boolean(dest) && (sources.length === 0 || hasArrList);
  const canRunOverview = formRunAvailable && sources.length > 0 && !busy && !syncRunning;

  if (editing !== null) {
    const initial = editing === "add" ? null : editing;
    return (
      <div className={`space-y-4 ${enabled ? "" : "opacity-90"}`}>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setEditing(null)}
            className="material-symbols-outlined text-slate-400 hover:text-white transition-colors"
            style={{ fontSize: 22 }}
            title="Back to catalog sources"
            disabled={busy}
          >
            arrow_back
          </button>
          <div>
            <h2 className="text-[24px] font-black tracking-tight font-headline text-white">
              {editing === "add" ? "New list" : `Edit: ${editing.name}`}
            </h2>
            <p className="text-[13px] text-slate-500 mt-0.5">
              Set the TMDB list and Radarr target. Preview updates as you change filters.
            </p>
          </div>
        </div>
        {actionMsg ? <p className="text-[13px] text-slate-300">{actionMsg}</p> : null}
        <CatalogSourceEditor
          sourceTypes={sourceTypes.length ? sourceTypes : [{ value: "tmdb_trending", label: "TMDB Trending" }]}
          regionOptions={regionOptions}
          languageOptions={languageOptions}
          instances={instances}
          instancesLoading={instancesLoading}
          initial={initial}
          busy={busy}
          accentHex={props.accentHex}
          runDisabled={syncRunning || !formRunAvailable}
          onCancel={() => setEditing(null)}
          onRun={
            initial
              ? async () => {
                  setBusy(true);
                  setActionMsg(null);
                  try {
                    await runCatalogSourcesSync(initial.id);
                    setActionMsg(`Sync started for ${initial.name}.`);
                    window.setTimeout(() => {
                      void refresh();
                    }, 4000);
                  } catch (e) {
                    setActionMsg(e instanceof Error ? e.message : "Sync failed to start");
                  } finally {
                    setBusy(false);
                  }
                }
              : undefined
          }
          onSave={async (payload) => {
            setBusy(true);
            setActionMsg(null);
            try {
              if (editing === "add") {
                await createCatalogSource(payload);
                setActionMsg("List added.");
              } else if (editing && typeof editing === "object") {
                await updateCatalogSource(editing.id, payload);
                setActionMsg("List saved.");
              }
              setEditing(null);
              await refresh();
            } catch (e) {
              setActionMsg(e instanceof Error ? e.message : "Save failed");
            } finally {
              setBusy(false);
            }
          }}
        />
      </div>
    );
  }

  return (
    <div className={`space-y-6 ${enabled ? "" : "opacity-90"}`}>
      {props.fieldsSlot}

      {destWarn ? (
        <div className="rounded-lg border border-yellow-500/40 bg-yellow-500/10 px-4 py-3 text-[14px] text-yellow-200">
          This folder matches a Radarr library root from Paths. Prefer a separate placeholder library so real downloads
          and placeholders stay apart.
        </div>
      ) : null}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-[13px] font-headline uppercase tracking-widest text-slate-400">Overview</div>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={!canRunOverview}
            onClick={async () => {
              setBusy(true);
              setActionMsg(null);
              try {
                await runCatalogSourcesSync();
                setSyncRunning(true);
                setActionMsg("Sync started. Refresh in a moment to see updated counts.");
                window.setTimeout(() => {
                  void refresh().finally(() => setSyncRunning(false));
                }, 4000);
              } catch (e) {
                setActionMsg(e instanceof Error ? e.message : "Sync failed to start");
              } finally {
                setBusy(false);
              }
            }}
          >
            {syncRunning ? "Syncing…" : "Run sync now"}
          </button>
        </div>
        <TotalsStrip totals={totals} />
        <p className="text-[12px] text-slate-500">
          Cap used is active placeholders plus titles waiting to be removed. Run sync after saving lists.
        </p>
      </div>

      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-[13px] font-headline uppercase tracking-widest text-slate-400">Lists</div>
            <p className="text-[13px] text-slate-500 mt-1">
              Each list keeps its true top N titles (including ones already in Radarr). Open a list to edit filters and
              see a live poster preview.
            </p>
          </div>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={!enabled || busy}
            onClick={() => setEditing("add")}
          >
            Add list
          </button>
        </div>

        {loadError ? <p className="text-[13px] text-red-400">{loadError}</p> : null}
        {actionMsg ? <p className="text-[13px] text-slate-300">{actionMsg}</p> : null}

        {sources.length === 0 ? (
          <div className="rounded-xl border border-dashed border-[#424753]/50 bg-[#0f1419]/50 px-4 py-8 text-center text-[14px] text-slate-500">
            No lists yet. Add TMDB Trending or Popular to get started.
          </div>
        ) : (
          <div className="space-y-3">
            {sources.map((s) => (
              <CatalogSourceListRow
                key={s.id}
                source={s}
                enabled={enabled}
                busy={busy}
                syncRunning={syncRunning}
                runDisabled={!formRunAvailable}
                onEdit={() => setEditing(s)}
                onRun={async () => {
                  setBusy(true);
                  setActionMsg(null);
                  try {
                    await runCatalogSourcesSync(s.id);
                    setActionMsg(`Sync started for ${s.name}.`);
                    window.setTimeout(() => {
                      void refresh();
                    }, 4000);
                  } catch (e) {
                    setActionMsg(e instanceof Error ? e.message : "Sync failed to start");
                  } finally {
                    setBusy(false);
                  }
                }}
                onDelete={async () => {
                  if (
                    !window.confirm(
                      `Delete “${s.name}”? Titles that only belonged to this list will leave the overview.`,
                    )
                  ) {
                    return;
                  }
                  setBusy(true);
                  try {
                    await deleteCatalogSource(s.id);
                    setActionMsg(`Deleted ${s.name}.`);
                    await refresh();
                  } catch (e) {
                    setActionMsg(e instanceof Error ? e.message : "Delete failed");
                  } finally {
                    setBusy(false);
                  }
                }}
              />
            ))}
          </div>
        )}
      </div>

      <div className="rounded-xl border border-[#424753]/40 bg-[#12161c] px-4 py-4 space-y-2">
        <div className="text-[13px] font-headline uppercase tracking-widest text-slate-400">
          Remove all sourced placeholders
        </div>
        <p className="text-[13px] text-slate-500">
          Clears placeholders created by catalog sources only. Radarr titles and hidden titles are left alone.
        </p>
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
              await refresh();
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

// Re-export for any callers that imported slug helper from this module
export { defaultArrTagForName };
