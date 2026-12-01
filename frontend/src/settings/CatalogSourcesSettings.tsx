import { useCallback, useEffect, useRef, useState } from "react";
import {
  createCatalogSource,
  deleteCatalogSource,
  dismissCatalogTitle,
  getCatalogSourceMembers,
  getCatalogSourcesMeta,
  listCatalogSources,
  removeAllCatalogSourcedStubs,
  runCatalogSourcesSync,
  undoDismissCatalogTitle,
  updateCatalogSource,
  type CatalogLocaleOption,
  type CatalogMemberRow,
  type CatalogSourceRow,
  type CatalogSourceTotals,
  type CatalogSourceTypeOption,
} from "../api/catalogSources";
import { getCollectionArrAddOptions } from "../api/collections";
import { BrandCheckbox } from "../BrandCheckbox";
import { BrandSelect } from "../BrandSelect";
import type { CollectionArrAddInstanceOptions } from "../types/api";

export const CATALOG_SOURCES_ARR_JSON_KEYS = [
  "CATALOG_RADARR_ADD_TARGET_JSON",
  "CATALOG_SONARR_ADD_TARGET_JSON",
] as const;

export const CATALOG_SOURCES_CUSTOM_PANEL_KEYS = new Set<string>([
  ...CATALOG_SOURCES_ARR_JSON_KEYS,
  "CATALOG_SOURCING_TAG",
  "CATALOG_PRUNE_HYSTERESIS_DAYS",
]);

type ListConfig = {
  region: string;
  original_language: string;
  arr_instance_key: string;
  quality_profile_id: number;
  root_folder_path: string;
  arr_tag: string;
  prune_days: number;
};

function normalizePath(path: string): string {
  return path.trim().replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

function slugifyListName(name: string): string {
  const slug = name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return slug || "list";
}

function defaultArrTagForName(name: string): string {
  return `placeholdarr-${slugifyListName(name)}`;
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

function parseListConfig(
  raw: Record<string, unknown> | undefined | null,
  fallbackName = "",
): ListConfig {
  const cfg = raw && typeof raw === "object" ? raw : {};
  const qpRaw = cfg.quality_profile_id;
  const qp =
    qpRaw === null || qpRaw === undefined || qpRaw === "" || qpRaw === 0 || qpRaw === "0"
      ? 0
      : Number(qpRaw);
  let prune = 7;
  try {
    prune = Number(cfg.prune_days ?? 7);
  } catch {
    prune = 7;
  }
  if (!Number.isFinite(prune)) prune = 7;
  prune = Math.max(1, Math.min(90, Math.trunc(prune)));
  const tag = String(cfg.arr_tag ?? "").trim() || defaultArrTagForName(fallbackName);
  return {
    region: String(cfg.region ?? "ALL").trim().toUpperCase() || "ALL",
    original_language: String(cfg.original_language ?? "").trim().toLowerCase(),
    arr_instance_key: String(cfg.arr_instance_key ?? "").trim(),
    quality_profile_id: Number.isFinite(qp) && qp > 0 ? Math.trunc(qp) : 0,
    root_folder_path: String(cfg.root_folder_path ?? "").trim(),
    arr_tag: tag,
    prune_days: prune,
  };
}

function listArrComplete(cfg: ListConfig): boolean {
  return Boolean(cfg.arr_instance_key) && cfg.quality_profile_id > 0 && Boolean(cfg.root_folder_path);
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

const inputClass =
  "w-full rounded-lg border border-[#424753]/55 bg-[#0b111b] px-3 py-2 text-[14px] text-slate-200 outline-none focus:border-[color:var(--brand-accent)]";
const btnSecondaryClass =
  "rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/70 hover:text-white disabled:cursor-not-allowed disabled:opacity-50";

function ListEditorModal(props: {
  sourceTypes: CatalogSourceTypeOption[];
  regionOptions: CatalogLocaleOption[];
  languageOptions: CatalogLocaleOption[];
  instances: CollectionArrAddInstanceOptions[];
  instancesLoading?: boolean;
  initial?: CatalogSourceRow | null;
  busy?: boolean;
  accentHex?: string;
  onCancel: () => void;
  onSave: (payload: {
    name: string;
    source_type: string;
    enabled: boolean;
    cap_n: number;
    config: ListConfig;
  }) => void;
}) {
  const accent = props.accentHex || "var(--brand-accent)";
  const initialCfg = parseListConfig(props.initial?.config, props.initial?.name || "");
  const [name, setName] = useState(props.initial?.name ?? "");
  const [sourceType, setSourceType] = useState(props.initial?.source_type ?? "tmdb_trending");
  const [enabled, setEnabled] = useState(props.initial?.enabled ?? true);
  const [capN, setCapN] = useState(String(props.initial?.cap_n ?? 50));
  const [region, setRegion] = useState(initialCfg.region);
  const [language, setLanguage] = useState(initialCfg.original_language);
  const [instanceKey, setInstanceKey] = useState(initialCfg.arr_instance_key);
  const [qualityProfileId, setQualityProfileId] = useState(initialCfg.quality_profile_id);
  const [rootFolder, setRootFolder] = useState(initialCfg.root_folder_path);
  const [arrTag, setArrTag] = useState(initialCfg.arr_tag);
  const [tagTouched, setTagTouched] = useState(Boolean(props.initial));
  const [pruneDays, setPruneDays] = useState(String(initialCfg.prune_days));

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !props.busy) props.onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [props.busy, props.onCancel]);

  const selectedInstance = props.instances.find((i) => i.instance_key === instanceKey);
  const draftConfig: ListConfig = {
    region: region || "ALL",
    original_language: language,
    arr_instance_key: instanceKey,
    quality_profile_id: qualityProfileId,
    root_folder_path: rootFolder,
    arr_tag: arrTag.trim() || defaultArrTagForName(name),
    prune_days: Math.max(1, Math.min(90, Number(pruneDays) || 7)),
  };
  const canSave = Boolean(name.trim()) && listArrComplete(draftConfig);

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/70 backdrop-blur-sm px-4 py-6"
      onClick={(event) => {
        if (event.target === event.currentTarget && !props.busy) props.onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="catalog-list-editor-title"
        className="w-full max-w-lg max-h-[min(90vh,760px)] overflow-y-auto rounded-xl border border-[#424753]/40 bg-[#171c22] shadow-lg shadow-black/30"
      >
        <div className="px-5 py-4 border-b border-[#424753]/30">
          <h3 id="catalog-list-editor-title" className="text-[18px] font-bold font-headline text-white">
            {props.initial ? "Edit list" : "Add list"}
          </h3>
          <p className="mt-1 text-[14px] text-slate-400">
            Set the TMDB list, how many titles to keep, region and language, and which Radarr instance receives adds
            from this list.
          </p>
        </div>

        <div className="px-5 py-4 space-y-3">
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">List type</span>
            <BrandSelect
              fullWidth
              disabled={props.busy}
              value={sourceType}
              options={props.sourceTypes.map((t) => ({ value: t.value, label: t.label }))}
              onChange={setSourceType}
              ariaLabel="List type"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">Name</span>
            <input
              className={inputClass}
              value={name}
              disabled={props.busy}
              onChange={(e) => {
                const next = e.target.value;
                setName(next);
                if (!tagTouched) setArrTag(defaultArrTagForName(next));
              }}
              placeholder="e.g. Trending movies"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">How many titles</span>
            <input
              className={inputClass}
              type="number"
              min={1}
              max={500}
              value={capN}
              disabled={props.busy}
              onChange={(e) => setCapN(e.target.value)}
            />
          </label>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block space-y-1">
              <span className="text-[12px] uppercase tracking-widest text-slate-500">Region</span>
              <BrandSelect
                fullWidth
                disabled={props.busy}
                value={region}
                options={
                  props.regionOptions.length
                    ? props.regionOptions
                    : [
                        { value: "ALL", label: "All regions" },
                        { value: "US", label: "United States (US)" },
                      ]
                }
                onChange={setRegion}
                ariaLabel="TMDB region"
              />
            </label>
            <label className="block space-y-1">
              <span className="text-[12px] uppercase tracking-widest text-slate-500">Original language</span>
              <BrandSelect
                fullWidth
                disabled={props.busy}
                value={language}
                options={
                  props.languageOptions.length
                    ? props.languageOptions
                    : [{ value: "", label: "All languages" }]
                }
                onChange={setLanguage}
                ariaLabel="Original language"
              />
            </label>
          </div>

          <div className="rounded-lg border border-[#424753]/35 bg-[#0f1419]/60 px-3 py-3 space-y-3">
            <div>
              <div className="text-[12px] uppercase tracking-widest text-slate-500">Radarr for this list</div>
              <p className="text-[12px] text-slate-500 mt-1">
                Required. Playing a title from this list monitors it on this instance and starts a search. Adding from
                the Library uses the same instance unmonitored, without searching, unless you choose otherwise.
              </p>
            </div>
            {props.instancesLoading ? (
              <p className="text-[13px] text-slate-500">Loading Radarr options…</p>
            ) : props.instances.length === 0 ? (
              <p className="text-[13px] text-red-400">
                No Radarr instances configured. Add one under ARR Integrations before saving this list.
              </p>
            ) : (
              <>
                <label className="block space-y-1">
                  <span className="text-[12px] uppercase tracking-widest text-slate-500">Instance</span>
                  <BrandSelect
                    fullWidth
                    disabled={props.busy}
                    value={instanceKey}
                    options={props.instances.map((i) => ({
                      value: i.instance_key,
                      label: i.label || i.instance_key,
                    }))}
                    onChange={(value) => {
                      setInstanceKey(value);
                      setQualityProfileId(0);
                      setRootFolder("");
                    }}
                    ariaLabel="List Radarr instance"
                  />
                </label>
                {instanceKey && selectedInstance ? (
                  <>
                    <label className="block space-y-1">
                      <span className="text-[12px] uppercase tracking-widest text-slate-500">Quality profile</span>
                      <BrandSelect
                        fullWidth
                        disabled={props.busy}
                        value={qualityProfileId > 0 ? String(qualityProfileId) : ""}
                        options={selectedInstance.quality_profiles.map((p) => ({
                          value: String(p.id),
                          label: p.name,
                        }))}
                        onChange={(value) => setQualityProfileId(value ? Number(value) : 0)}
                        ariaLabel="List Radarr quality profile"
                      />
                    </label>
                    <label className="block space-y-1">
                      <span className="text-[12px] uppercase tracking-widest text-slate-500">Root folder</span>
                      <BrandSelect
                        fullWidth
                        disabled={props.busy}
                        value={rootFolder}
                        options={selectedInstance.root_folders.map((r) => ({
                          value: r.path,
                          label: r.path,
                        }))}
                        onChange={setRootFolder}
                        ariaLabel="List Radarr root folder"
                      />
                    </label>
                  </>
                ) : null}
              </>
            )}
          </div>

          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">Radarr tag on add</span>
            <input
              className={inputClass}
              value={arrTag}
              disabled={props.busy}
              onChange={(e) => {
                setTagTouched(true);
                setArrTag(e.target.value);
              }}
              placeholder={defaultArrTagForName(name || "list")}
            />
            <span className="text-[12px] text-slate-500">
              Applied in Radarr when titles from this list are added. Defaults to placeholdarr- plus the list name.
            </span>
          </label>

          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">
              Keep leftover titles for (days)
            </span>
            <input
              className={inputClass}
              type="number"
              min={1}
              max={90}
              value={pruneDays}
              disabled={props.busy}
              onChange={(e) => setPruneDays(e.target.value)}
            />
            <span className="text-[12px] text-slate-500">
              When a title drops off this list, wait this many days (and at least two successful syncs) before removing
              its sourced placeholder. Turning the list off or hiding a title still cleans up right away.
            </span>
          </label>

          <label className="flex items-center gap-2 text-[14px] text-slate-200">
            <BrandCheckbox
              checked={enabled}
              size="sm"
              disabled={props.busy}
              ariaLabel="List enabled"
              onChange={(checked) => setEnabled(checked)}
            />
            Enabled
          </label>
        </div>

        <div className="px-5 py-4 flex flex-wrap justify-end gap-3 border-t border-[#424753]/30">
          <button type="button" className={btnSecondaryClass} disabled={props.busy} onClick={props.onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="rounded-lg px-4 py-2 text-[13px] font-headline uppercase tracking-wider text-white/90 disabled:cursor-not-allowed disabled:opacity-50"
            style={{ backgroundColor: `${accent}26`, border: `1px solid ${accent}66` }}
            disabled={props.busy || !canSave}
            onClick={() =>
              props.onSave({
                name: name.trim(),
                source_type: sourceType,
                enabled,
                cap_n: Math.max(1, Math.min(500, Number(capN) || 50)),
                config: draftConfig,
              })
            }
          >
            {props.initial ? "Save list" : "Add list"}
          </button>
        </div>
      </div>
    </div>
  );
}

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
  bits.push("movies");
  return bits.join(" · ");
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
  const [editor, setEditor] = useState<"add" | CatalogSourceRow | null>(null);
  const [previewSource, setPreviewSource] = useState<CatalogSourceRow | null>(null);
  const [previewMembers, setPreviewMembers] = useState<CatalogMemberRow[]>([]);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [runAvailable, setRunAvailable] = useState(false);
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
      setRunAvailable(Boolean(meta.readiness?.run_available));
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
            disabled={!enabled || !runAvailable || busy || syncRunning || sources.length === 0}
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
              Each list keeps its true top N titles (including ones already in Radarr). Pick a Radarr instance, tag, and
              leftover days per list.
            </p>
          </div>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={!enabled || busy}
            onClick={() => setEditor("add")}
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
          <div className="space-y-2">
            {sources.map((s) => {
              const cfg = parseListConfig(s.config, s.name);
              const incomplete = !listArrComplete(cfg);
              return (
                <div
                  key={s.id}
                  className="rounded-lg border border-[#424753]/35 bg-[#0f1419]/80 px-4 py-3 flex flex-wrap items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="text-[15px] text-slate-100 font-medium truncate">{s.name}</div>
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
                      disabled={!enabled || busy}
                      onClick={() => setEditor(s)}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className={btnSecondaryClass}
                      disabled={!enabled || busy}
                      onClick={async () => {
                        setPreviewSource(s);
                        setPreviewLoading(true);
                        setPreviewMembers([]);
                        try {
                          const data = await getCatalogSourceMembers(s.id);
                          setPreviewMembers(data.members || []);
                        } catch (e) {
                          setActionMsg(e instanceof Error ? e.message : "Could not load membership");
                          setPreviewSource(null);
                        } finally {
                          setPreviewLoading(false);
                        }
                      }}
                    >
                      Preview
                    </button>
                    <button
                      type="button"
                      className={btnSecondaryClass}
                      disabled={!enabled || busy || syncRunning || incomplete}
                      onClick={async () => {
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
                    >
                      Run
                    </button>
                    <button
                      type="button"
                      className={btnSecondaryClass}
                      disabled={!enabled || busy}
                      onClick={async () => {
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
                    >
                      Delete
                    </button>
                  </div>
                </div>
              );
            })}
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

      {previewSource ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <div className="w-full max-w-2xl max-h-[85vh] overflow-hidden rounded-xl border border-[#424753]/50 bg-[#12161c] shadow-xl flex flex-col">
            <div className="px-4 py-3 border-b border-[#424753]/40 flex items-center justify-between gap-2">
              <div>
                <div className="text-[15px] font-medium text-slate-100">{previewSource.name}</div>
                <div className="text-[12px] text-slate-500">Membership preview (exact top N)</div>
              </div>
              <button
                type="button"
                className={btnSecondaryClass}
                onClick={() => {
                  setPreviewSource(null);
                  setPreviewMembers([]);
                }}
              >
                Close
              </button>
            </div>
            <div className="overflow-y-auto px-4 py-3 space-y-2">
              {previewLoading ? (
                <p className="text-[13px] text-slate-500">Loading…</p>
              ) : previewMembers.length === 0 ? (
                <p className="text-[13px] text-slate-500">No membership yet. Run sync for this list first.</p>
              ) : (
                previewMembers.map((m) => {
                  const stateLabel =
                    m.stub_state === "arr"
                      ? "In Radarr"
                      : m.stub_state === "sourced"
                        ? "Placeholder"
                        : m.stub_state === "not_stubbed"
                          ? m.not_stubbed_reason || "Skipped"
                          : m.stub_state === "leaving"
                            ? "Leaving"
                            : m.stub_state;
                  return (
                    <div
                      key={m.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#424753]/30 px-3 py-2"
                    >
                      <div className="min-w-0">
                        <div className="text-[14px] text-slate-100 truncate">
                          #{m.rank} {m.title || m.canonical_id}
                          {m.year ? ` (${m.year})` : ""}
                        </div>
                        <div className="text-[12px] text-slate-500">{stateLabel}</div>
                      </div>
                      <div className="flex gap-2">
                        {m.not_stubbed_reason === "dismissed" ? (
                          <button
                            type="button"
                            className={btnSecondaryClass}
                            disabled={busy}
                            onClick={async () => {
                              setBusy(true);
                              try {
                                await undoDismissCatalogTitle(m.canonical_id);
                                const data = await getCatalogSourceMembers(previewSource.id);
                                setPreviewMembers(data.members || []);
                                setActionMsg("Unhid title. Run sync to restore a placeholder if needed.");
                              } catch (e) {
                                setActionMsg(e instanceof Error ? e.message : "Undo failed");
                              } finally {
                                setBusy(false);
                              }
                            }}
                          >
                            Undo hide
                          </button>
                        ) : (
                          <button
                            type="button"
                            className={btnSecondaryClass}
                            disabled={busy}
                            onClick={async () => {
                              if (!window.confirm(`Hide “${m.title || m.canonical_id}” from all catalog lists?`)) {
                                return;
                              }
                              setBusy(true);
                              try {
                                await dismissCatalogTitle(m.canonical_id);
                                const data = await getCatalogSourceMembers(previewSource.id);
                                setPreviewMembers(data.members || []);
                                await refresh();
                              } catch (e) {
                                setActionMsg(e instanceof Error ? e.message : "Hide failed");
                              } finally {
                                setBusy(false);
                              }
                            }}
                          >
                            Hide
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>
      ) : null}

      {editor === "add" || (editor && typeof editor === "object") ? (
        <ListEditorModal
          sourceTypes={sourceTypes.length ? sourceTypes : [{ value: "tmdb_trending", label: "TMDB Trending" }]}
          regionOptions={regionOptions}
          languageOptions={languageOptions}
          instances={instances}
          instancesLoading={instancesLoading}
          initial={editor === "add" ? null : editor}
          busy={busy}
          accentHex={props.accentHex}
          onCancel={() => setEditor(null)}
          onSave={async (payload) => {
            setBusy(true);
            setActionMsg(null);
            try {
              if (editor === "add") {
                await createCatalogSource(payload);
                setActionMsg("List added.");
              } else if (editor && typeof editor === "object") {
                await updateCatalogSource(editor.id, payload);
                setActionMsg("List saved.");
              }
              setEditor(null);
              await refresh();
            } catch (e) {
              setActionMsg(e instanceof Error ? e.message : "Save failed");
            } finally {
              setBusy(false);
            }
          }}
        />
      ) : null}
    </div>
  );
}
