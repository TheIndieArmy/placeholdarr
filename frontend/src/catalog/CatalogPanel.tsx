import { useCallback, useEffect, useRef, useState } from "react";
import {
  createCatalogSource,
  deleteCatalogSource,
  getCatalogSourcesMeta,
  listCatalogSources,
  previewCatalogSource,
  runCatalogSourcesSync,
  updateCatalogSource,
  type CatalogLocaleOption,
  type CatalogPreviewItem,
  type CatalogSourceReadiness,
  type CatalogSourceRow,
  type CatalogSourceTotals,
  type CatalogSourceTypeOption,
} from "../api/catalogSources";
import { getCollectionArrAddOptions } from "../api/collections";
import type { CollectionArrAddInstanceOptions } from "../types/api";
import {
  CatalogSourceEditor,
  discoverPreviewConfig,
  listArrComplete,
  parseListConfig,
} from "../settings/CatalogSourceEditor";
import { CatalogListRowFilmstrip } from "../settings/CatalogListRowFilmstrip";
import { CatalogPreviewLegend } from "../settings/CatalogPreviewDock";
import { CatalogAddChooser } from "./CatalogAddChooser";
import { CatalogSetWizard } from "./CatalogSetWizard";

function TotalsStrip(props: { totals: CatalogSourceTotals | null }) {
  const t = props.totals;
  const cells = [
    { label: "On lists now", value: t?.on_lists_now ?? t?.members ?? 0 },
    { label: "In Radarr", value: t?.covered_by_arr ?? 0 },
    { label: "Skipped", value: t?.not_stubbed ?? 0 },
    { label: "Sourced stubs", value: t?.sourced_stubs ?? 0 },
    { label: "Leaving soon", value: t?.leaving_soon ?? t?.leaving ?? 0 },
  ];
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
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
  const isTrending =
    s.source_type === "tmdb_trending" ||
    s.source_type === "tmdb_trending_day" ||
    s.source_type === "tmdb_trending_week";
  const bits = [s.source_type, `top ${s.cap_n}`, s.enabled ? "on" : "off"];
  if (!isTrending) {
    bits.push(cfg.region === "ALL" ? "all regions" : cfg.region);
    if (cfg.original_language) bits.push(cfg.original_language);
  }
  if (s.source_type === "tmdb_discover") {
    if (cfg.sort_by && cfg.sort_by !== "popularity.desc") bits.push(cfg.sort_by);
    if (cfg.year_from != null || cfg.year_to != null) {
      bits.push(`${cfg.year_from ?? "…"}-${cfg.year_to ?? "…"}`);
    }
    if (cfg.min_vote_average != null) bits.push(`≥${cfg.min_vote_average}`);
    if (cfg.genre_ids.length) bits.push(`${cfg.genre_ids.length} genres`);
    if (cfg.provider_ids.length) bits.push(`${cfg.provider_ids.length} providers`);
  }
  if (cfg.arr_instance_key) bits.push(cfg.arr_instance_key);
  if (cfg.arr_tag) bits.push(cfg.arr_tag);
  bits.push(`${cfg.prune_days}d`);
  if (cfg.ignore_lookahead) bits.push("ignore lookahead");
  if (cfg.plex_collection?.enabled) bits.push("Plex collection");
  bits.push("movies");
  return bits.join(" · ");
}

function CatalogSourceListRow(props: {
  source: CatalogSourceRow;
  enabled: boolean;
  busy: boolean;
  syncRunning: boolean;
  /** True while this row's posters should show the refresh skeleton. */
  refreshing: boolean;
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
  const needLive = membership.length === 0 && !props.refreshing;
  const region = cfg.region;
  const originalLanguage = cfg.original_language;
  const discoverConfigKey =
    s.source_type === "tmdb_discover"
      ? JSON.stringify(discoverPreviewConfig(cfg))
      : "";

  useEffect(() => {
    if (!needLive) {
      setLiveItems([]);
      return;
    }
    let cancelled = false;
    setLiveLoading(true);
    const liveConfig: Record<string, unknown> = {};
    const isTrending =
      s.source_type === "tmdb_trending" ||
      s.source_type === "tmdb_trending_day" ||
      s.source_type === "tmdb_trending_week";
    if (!isTrending) {
      liveConfig.region = region;
      liveConfig.original_language = originalLanguage;
    }
    if (s.source_type === "tmdb_discover" && discoverConfigKey) {
      Object.assign(liveConfig, JSON.parse(discoverConfigKey) as Record<string, unknown>);
    }
    void previewCatalogSource({
      source_type: s.source_type,
      cap_n: s.cap_n,
      config: liveConfig,
      source_id: s.id,
      limit: 20,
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
  }, [needLive, s.id, s.source_type, s.cap_n, region, originalLanguage, discoverConfigKey]);

  const filmstripItems = membership.length ? membership : liveItems;
  const filmstripDropped = membership.length ? s.preview_dropped_off || [] : [];
  const filmstripLoading = props.refreshing || (needLive && liveLoading);
  const activeTotal = membership.length
    ? (s.preview_active_total ?? membership.length)
    : liveItems.length;
  const droppedTotal = membership.length ? (s.preview_dropped_off_total ?? filmstripDropped.length) : 0;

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
              {` · ${activeTotal} on list`}
              {droppedTotal > 0 ? ` · ${droppedTotal} dropped off` : ""}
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
            disabled={!props.enabled || props.busy || props.syncRunning}
            onClick={props.onEdit}
          >
            Edit
          </button>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={
              !props.enabled ||
              props.busy ||
              props.syncRunning ||
              props.runDisabled ||
              incomplete
            }
            onClick={props.onRun}
          >
            Run
          </button>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={!props.enabled || props.busy || props.syncRunning}
            onClick={props.onDelete}
          >
            Delete
          </button>
        </div>
      </div>
      <CatalogListRowFilmstrip
        items={filmstripItems}
        droppedOff={filmstripDropped}
        activeTotal={activeTotal}
        droppedOffTotal={droppedTotal}
        loading={filmstripLoading}
        emptyHint={
          !filmstripLoading && needLive && !liveLoading
            ? "No preview yet. Open the list or run sync after TMDB is configured."
            : undefined
        }
        posterWidth={64}
        maxItems={20}
      />
      {props.refreshing ? null : !needLive && membership.length ? (
        <CatalogPreviewLegend prefix="From last sync" />
      ) : liveItems.length ? (
        <CatalogPreviewLegend prefix="Live TMDB preview until the first sync" />
      ) : null}
    </div>
  );
}

export function CatalogPanel(props: {
  /** Live settings values (enable / dest / plex section). */
  values: Record<string, unknown>;
  accentHex?: string;
  onOpenCatalogSettings?: () => void;
}) {
  const accent = props.accentHex || "var(--brand-accent)";
  // Prefer live settings draft when present; meta readiness is authoritative after hard refresh
  // (Settings fieldValues may still be empty until Settings has loaded once).
  const settingsEnabled = props.values.ENABLE_CATALOG_SOURCING;
  const settingsDest = String(props.values.CATALOG_SOURCED_DEST_FOLDER ?? "").trim();

  const [sources, setSources] = useState<CatalogSourceRow[]>([]);
  const [totals, setTotals] = useState<CatalogSourceTotals | null>(null);
  const [sourceTypes, setSourceTypes] = useState<CatalogSourceTypeOption[]>([]);
  const [regionOptions, setRegionOptions] = useState<CatalogLocaleOption[]>([]);
  const [languageOptions, setLanguageOptions] = useState<CatalogLocaleOption[]>([]);
  const [readiness, setReadiness] = useState<CatalogSourceReadiness | null>(null);
  const [instances, setInstances] = useState<CollectionArrAddInstanceOptions[]>([]);
  const [instancesLoading, setInstancesLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** null = list view; chooser = Add modal; add = one list; add-set = set wizard; row = edit. */
  const [editing, setEditing] = useState<"chooser" | "add" | "add-set" | CatalogSourceRow | null>(null);
  const [syncRunning, setSyncRunning] = useState(false);
  /** null = idle; "all" = overview sync; number = one list. */
  const [syncScope, setSyncScope] = useState<"all" | number | null>(null);
  const syncScopeRef = useRef<"all" | number | null>(null);
  syncScopeRef.current = syncScope;
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const syncPollRef = useRef<number | null>(null);

  const enabled =
    settingsEnabled !== undefined
      ? Boolean(settingsEnabled)
      : Boolean(readiness?.enabled);
  const hasDest =
    settingsDest.length > 0 ||
    (settingsEnabled === undefined && Boolean(readiness?.has_dest));
  const defaultPlexSectionId =
    Number(props.values.CATALOG_SOURCED_PLEX_SECTION_ID ?? 0) ||
    Number(readiness?.suggested_dest?.plex_section_id ?? 0) ||
    0;

  const clearSyncPoll = useCallback(() => {
    if (syncPollRef.current != null) {
      window.clearTimeout(syncPollRef.current);
      syncPollRef.current = null;
    }
  }, []);

  const refresh = useCallback(async () => {
    setLoadError(null);
    try {
      const [meta, list] = await Promise.all([getCatalogSourcesMeta(), listCatalogSources()]);
      setSourceTypes(meta.source_types || []);
      setTotals(list.totals || meta.totals);
      setSources(list.sources || []);
      setReadiness(meta.readiness || null);
      setRegionOptions(meta.region_options || meta.readiness?.region_options || []);
      setLanguageOptions(meta.language_options || meta.readiness?.language_options || []);
      const running = Boolean(meta.readiness?.sync_running);
      // Keep Syncing UI while a manual run we started is still waiting on the worker.
      setSyncRunning(running || syncScopeRef.current != null);
      return running;
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : "Failed to load catalog lists");
      return false;
    }
  }, []);

  const waitForSyncIdle = useCallback(async () => {
    clearSyncPoll();
    const started = Date.now();
    const maxMs = 10 * 60 * 1000;
    let sawRunning = false;
    // Kickoff is async on the server; wait briefly so we do not treat "not started yet" as done.
    await new Promise<void>((resolve) => {
      syncPollRef.current = window.setTimeout(() => resolve(), 600);
    });
    for (;;) {
      const running = await refresh();
      if (running) sawRunning = true;
      const elapsed = Date.now() - started;
      if (!running && (sawRunning || elapsed >= 2000)) {
        setSyncRunning(false);
        setSyncScope(null);
        return;
      }
      if (elapsed > maxMs) {
        setSyncRunning(false);
        setSyncScope(null);
        setActionMsg("Sync is still running in the background. Counts will update when it finishes.");
        return;
      }
      await new Promise<void>((resolve) => {
        syncPollRef.current = window.setTimeout(() => resolve(), 1500);
      });
    }
  }, [clearSyncPoll, refresh]);

  const startSync = useCallback(
    async (sourceId?: number) => {
      setActionMsg(null);
      setSyncScope(sourceId == null ? "all" : sourceId);
      setSyncRunning(true);
      setBusy(true);
      try {
        await runCatalogSourcesSync(sourceId);
        setBusy(false);
        await waitForSyncIdle();
      } catch (e) {
        setSyncRunning(false);
        setSyncScope(null);
        setActionMsg(e instanceof Error ? e.message : "Sync failed to start");
        setBusy(false);
      }
    },
    [waitForSyncIdle],
  );

  useEffect(() => {
    void refresh();
    return () => clearSyncPoll();
  }, [refresh, clearSyncPoll]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void refresh();
    }, 350);
    return () => window.clearTimeout(timer);
  }, [settingsEnabled, settingsDest, refresh]);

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
    if (editing && typeof editing === "object") {
      const next = sources.find((s) => s.id === editing.id);
      if (next) setEditing(next);
    }
  }, [sources]); // eslint-disable-line react-hooks/exhaustive-deps

  const hasArrList = sources.some((s) => listArrComplete(parseListConfig(s.config, s.name)));
  const formRunAvailable = enabled && hasDest && (sources.length === 0 || hasArrList);
  const canRunOverview = formRunAvailable && sources.length > 0 && !busy && !syncRunning;
  const plumbingKnown = readiness != null || settingsEnabled !== undefined;
  const missingPlumbing: string[] = [];
  if (plumbingKnown) {
    if (!enabled) missingPlumbing.push("Catalog sourcing is off");
    if (!hasDest) missingPlumbing.push("Destination folder is not set");
  }

  if (editing === "add-set") {
    return (
      <div className={enabled ? "" : "opacity-90"}>
        {actionMsg ? <p className="mb-3 text-[13px] text-slate-300">{actionMsg}</p> : null}
        <CatalogSetWizard
          accentHex={props.accentHex}
          busy={busy || syncRunning}
          regionOptions={regionOptions}
          languageOptions={languageOptions}
          instances={instances}
          instancesLoading={instancesLoading}
          existingSources={sources}
          defaultPlexSectionId={defaultPlexSectionId}
          onCancel={() => setEditing(null)}
          onCreate={async (items, syncChoice) => {
            setBusy(true);
            setActionMsg(null);
            try {
              for (const item of items) {
                await createCatalogSource({
                  name: item.name,
                  source_type: item.source_type,
                  enabled: item.enabled,
                  cap_n: item.cap_n,
                  config: item.config as unknown as Record<string, unknown>,
                });
              }
              setEditing(null);
              await refresh();
              if (syncChoice === "now") {
                setActionMsg(
                  `Created ${items.length} list${items.length === 1 ? "" : "s"}. Syncing…`,
                );
                await startSync();
              } else {
                setActionMsg(
                  `Created ${items.length} list${items.length === 1 ? "" : "s"}. Run sync when you are ready.`,
                );
              }
            } finally {
              setBusy(false);
            }
          }}
        />
      </div>
    );
  }

  if (editing === "add" || (editing !== null && editing !== "chooser")) {
    const initial = editing === "add" ? null : editing;
    return (
      <div className={`space-y-4 ${enabled ? "" : "opacity-90"}`}>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setEditing(null)}
            className="material-symbols-outlined text-slate-400 hover:text-white transition-colors"
            style={{ fontSize: 22 }}
            title="Back to Catalog"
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
          sourceTypes={
            sourceTypes.length
              ? sourceTypes
              : [
                  { value: "tmdb_trending_day", label: "TMDB Trending (today)" },
                  { value: "tmdb_trending_week", label: "TMDB Trending (this week)" },
                  { value: "tmdb_popular", label: "TMDB Popular" },
                  { value: "tmdb_discover", label: "Discover (custom filters)" },
                ]
          }
          regionOptions={regionOptions}
          languageOptions={languageOptions}
          instances={instances}
          instancesLoading={instancesLoading}
          defaultPlexSectionId={defaultPlexSectionId}
          initial={initial}
          busy={busy}
          accentHex={props.accentHex}
          runDisabled={syncRunning || !formRunAvailable}
          onCancel={() => setEditing(null)}
          onRun={initial ? () => void startSync(initial.id) : undefined}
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
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-[28px] font-black tracking-tight font-headline text-white">Catalog</h1>
          <p className="text-[14px] text-slate-500 mt-1 max-w-2xl">
            TMDB lists that seed sourced placeholders and can drive Plex shelves. Titles already in Radarr stay on the
            list and keep their Radarr placeholder.
          </p>
        </div>
        {props.onOpenCatalogSettings ? (
          <button type="button" className={btnSecondaryClass} onClick={props.onOpenCatalogSettings}>
            Catalog settings
          </button>
        ) : null}
      </div>

      {missingPlumbing.length ? (
        <div className="rounded-lg border border-yellow-500/40 bg-yellow-500/10 px-4 py-3 text-[14px] text-yellow-200 space-y-2">
          <p>
            {missingPlumbing.join(". ")}. Turn on Catalog sourcing and set the destination folder under Settings before
            lists can sync.
          </p>
          {props.onOpenCatalogSettings ? (
            <button type="button" className={btnSecondaryClass} onClick={props.onOpenCatalogSettings}>
              Open Catalog settings
            </button>
          ) : null}
        </div>
      ) : null}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-[13px] font-headline uppercase tracking-widest text-slate-400">Overview</div>
          <button
            type="button"
            className={btnSecondaryClass}
            disabled={!canRunOverview}
            onClick={() => void startSync()}
          >
            Run sync now
          </button>
        </div>
        <TotalsStrip totals={totals} />
        <p className="text-[12px] text-slate-500">
          Sourced stubs are Catalog-made placeholders. Leaving soon means the stub will be removed after prune (not
          in Arr, not still on another list). Per-list strips use dropped off for titles that fell out of that list&apos;s
          top N. Run sync after saving lists.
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
            className="rounded-lg px-4 py-2 text-[13px] font-headline uppercase tracking-wider text-white/90 disabled:cursor-not-allowed disabled:opacity-50"
            style={{ backgroundColor: `${accent}26`, border: `1px solid ${accent}66` }}
            disabled={!enabled || busy}
            onClick={() => setEditing("chooser")}
          >
            Add
          </button>
        </div>

        {loadError ? <p className="text-[13px] text-red-400">{loadError}</p> : null}
        {actionMsg ? (
          <p className={`text-[13px] ${actionMsg.toLowerCase().includes("fail") ? "text-red-300" : "text-slate-300"}`}>
            {actionMsg}
          </p>
        ) : null}

        {editing === "chooser" ? (
          <CatalogAddChooser
            accentHex={props.accentHex}
            busy={busy}
            onCancel={() => setEditing(null)}
            onChooseList={() => setEditing("add")}
            onChooseSet={() => setEditing("add-set")}
          />
        ) : null}

        {sources.length === 0 ? (
          <div className="rounded-xl border border-dashed border-[#424753]/50 bg-[#0f1419]/50 px-4 py-8 text-center text-[14px] text-slate-500">
            No lists yet. Add a list or a genre set to get started.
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
                refreshing={syncScope === "all" || syncScope === s.id}
                runDisabled={!formRunAvailable}
                onEdit={() => setEditing(s)}
                onRun={() => void startSync(s.id)}
                onDelete={async () => {
                  if (
                    !window.confirm(
                      `Delete “${s.name}”? Titles that only belonged to this list will leave the overview.`,
                    )
                  ) {
                    return;
                  }
                  setBusy(true);
                  setActionMsg(null);
                  try {
                    await deleteCatalogSource(s.id);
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
    </div>
  );
}
