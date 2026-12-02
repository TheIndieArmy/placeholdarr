import { useEffect, useMemo, useState } from "react";
import type { CatalogLocaleOption, CatalogSourceRow } from "../api/catalogSources";
import { getCollectionTmdbMeta } from "../api/collections";
import { BrandCheckbox } from "../BrandCheckbox";
import { BrandSelect } from "../BrandSelect";
import type { ThemeMode } from "../brandTypes";
import { CollectionValueMultiSelect } from "../collections/CollectionValueMultiSelect";
import type { CollectionArrAddInstanceOptions, CollectionTmdbMeta } from "../types/api";
import {
  defaultArrTagForName,
  defaultPlexCollectionConfig,
  listArrComplete,
  type CatalogListConfig,
} from "../settings/CatalogSourceEditor";
import { CatalogSetSyncConfirm, type CatalogSetSyncChoice } from "./CatalogSetSyncConfirm";

const inputClass =
  "w-full rounded-lg border border-[#424753]/55 bg-[#0b111b] px-3 py-2 text-[14px] text-slate-200 outline-none focus:border-[color:var(--brand-accent)]";
const btnSecondaryClass =
  "rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/70 hover:text-white disabled:cursor-not-allowed disabled:opacity-50";

const GENRE_STARTERS = ["Horror", "Comedy", "Action", "Drama", "Documentary"];

export type CatalogSetCreateItem = {
  name: string;
  source_type: "tmdb_discover";
  enabled: boolean;
  cap_n: number;
  config: CatalogListConfig;
  skipped?: boolean;
  skipReason?: string;
};

function applyTitlePattern(pattern: string, value: string): string {
  const trimmed = pattern.trim() || "Top {value} Movies";
  if (trimmed.includes("{value}")) {
    return trimmed.split("{value}").join(value).replace(/\s+/g, " ").trim();
  }
  return `${trimmed} ${value}`.replace(/\s+/g, " ").trim();
}

function existingGenreDiscoverIds(sources: CatalogSourceRow[]): Map<number, string> {
  const map = new Map<number, string>();
  for (const s of sources) {
    if (s.source_type !== "tmdb_discover") continue;
    const cfg = s.config || {};
    const raw = cfg.genre_ids;
    if (!Array.isArray(raw) || raw.length !== 1) continue;
    const id = Number(raw[0]);
    if (!Number.isFinite(id) || id <= 0) continue;
    // Only treat as duplicate when it is a single-genre Discover list.
    const providers = cfg.provider_ids;
    if (Array.isArray(providers) && providers.length > 0) continue;
    map.set(Math.trunc(id), s.name);
  }
  return map;
}

export function CatalogSetWizard(props: {
  accentHex?: string;
  themeMode?: ThemeMode;
  busy?: boolean;
  regionOptions: CatalogLocaleOption[];
  languageOptions: CatalogLocaleOption[];
  instances: CollectionArrAddInstanceOptions[];
  instancesLoading?: boolean;
  existingSources: CatalogSourceRow[];
  defaultPlexSectionId?: number;
  onCancel: () => void;
  onCreate: (items: CatalogSetCreateItem[], sync: CatalogSetSyncChoice) => Promise<void>;
}) {
  const accent = props.accentHex || "var(--brand-accent)";
  const themeMode: ThemeMode = props.themeMode === "light" ? "light" : "dark";
  const firstInstance = props.instances[0];

  const [category, setCategory] = useState<"genre" | "studio">("genre");
  const [titlePattern, setTitlePattern] = useState("Top {value} Movies");
  const [capN, setCapN] = useState("50");
  const [region, setRegion] = useState("ALL");
  const [language, setLanguage] = useState("");
  const [genreNames, setGenreNames] = useState<string[]>([]);
  const [maintainOn, setMaintainOn] = useState(true);
  const [instanceKey, setInstanceKey] = useState(firstInstance?.instance_key ?? "");
  const [qualityProfileId, setQualityProfileId] = useState(0);
  const [rootFolder, setRootFolder] = useState("");
  const [pruneDays, setPruneDays] = useState("7");
  const [tmdbMeta, setTmdbMeta] = useState<CollectionTmdbMeta | null>(null);
  const [tmdbMetaLoading, setTmdbMetaLoading] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!instanceKey && firstInstance?.instance_key) {
      setInstanceKey(firstInstance.instance_key);
    }
  }, [firstInstance?.instance_key, instanceKey]);

  const selectedInstance = props.instances.find((i) => i.instance_key === instanceKey);

  useEffect(() => {
    if (!selectedInstance) return;
    if (!qualityProfileId && selectedInstance.quality_profiles?.[0]?.id) {
      setQualityProfileId(Number(selectedInstance.quality_profiles[0].id));
    }
    if (!rootFolder && selectedInstance.root_folders?.[0]?.path) {
      setRootFolder(String(selectedInstance.root_folders[0].path));
    }
  }, [selectedInstance, qualityProfileId, rootFolder]);

  useEffect(() => {
    let cancelled = false;
    setTmdbMetaLoading(true);
    const metaRegion = region && region !== "ALL" ? region : "US";
    getCollectionTmdbMeta("movie", metaRegion)
      .then((meta) => {
        if (!cancelled) setTmdbMeta(meta);
      })
      .catch(() => {
        if (!cancelled) setTmdbMeta(null);
      })
      .finally(() => {
        if (!cancelled) setTmdbMetaLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [region]);

  const genres = tmdbMeta?.genres ?? [];
  const genreByName = useMemo(() => {
    const map = new Map<string, number>();
    for (const g of genres) map.set(g.name.toLowerCase(), g.id);
    return map;
  }, [genres]);

  const existingByGenre = useMemo(
    () => existingGenreDiscoverIds(props.existingSources),
    [props.existingSources],
  );

  const capNum = Math.max(1, Math.min(500, Number(capN) || 50));
  const pruneNum = Math.max(1, Math.min(90, Number(pruneDays) || 7));

  const planned = useMemo(() => {
    const items: CatalogSetCreateItem[] = [];
    for (const label of genreNames) {
      const id = genreByName.get(label.toLowerCase());
      if (id == null) continue;
      const name = applyTitlePattern(titlePattern, label);
      const existingName = existingByGenre.get(id);
      const plex = defaultPlexCollectionConfig();
      plex.enabled = maintainOn;
      plex.plex_section_id = Math.max(0, Math.trunc(Number(props.defaultPlexSectionId) || 0));
      const config: CatalogListConfig = {
        region: region || "ALL",
        original_language: language,
        sort_by: "popularity.desc",
        genre_ids: [id],
        provider_ids: [],
        year_from: null,
        year_to: null,
        min_vote_average: null,
        arr_instance_key: instanceKey,
        quality_profile_id: qualityProfileId,
        root_folder_path: rootFolder,
        arr_tag: defaultArrTagForName(name),
        prune_days: pruneNum,
        ignore_lookahead: false,
        plex_collection: plex,
      };
      items.push({
        name,
        source_type: "tmdb_discover",
        enabled: true,
        cap_n: capNum,
        config,
        skipped: Boolean(existingName),
        skipReason: existingName ? `Already exists as “${existingName}”` : undefined,
      });
    }
    return items;
  }, [
    genreNames,
    genreByName,
    titlePattern,
    existingByGenre,
    maintainOn,
    props.defaultPlexSectionId,
    region,
    language,
    instanceKey,
    qualityProfileId,
    rootFolder,
    pruneNum,
    capNum,
  ]);

  const toCreate = planned.filter((p) => !p.skipped);
  const draftArrOk = listArrComplete({
    region,
    original_language: language,
    sort_by: "popularity.desc",
    genre_ids: [],
    provider_ids: [],
    year_from: null,
    year_to: null,
    min_vote_average: null,
    arr_instance_key: instanceKey,
    quality_profile_id: qualityProfileId,
    root_folder_path: rootFolder,
    arr_tag: "x",
    prune_days: pruneNum,
    ignore_lookahead: false,
    plex_collection: defaultPlexCollectionConfig(),
  });
  const canOpenConfirm =
    category === "genre" && toCreate.length > 0 && draftArrOk && Boolean(titlePattern.trim());

  // Meta already includes All regions / All languages; do not prepend again.
  const regionSelectOptions = props.regionOptions.length
    ? props.regionOptions.map((o) => ({ value: o.value, label: o.label }))
    : [{ value: "ALL", label: "All regions" }];
  const languageSelectOptions = props.languageOptions.length
    ? props.languageOptions.map((o) => ({ value: o.value, label: o.label }))
    : [{ value: "", label: "All languages" }];
  const instanceOptions = props.instances.map((i) => ({
    value: i.instance_key,
    label: i.label || i.instance_key,
  }));
  const profileOptions = (selectedInstance?.quality_profiles || []).map((p) => ({
    value: String(p.id),
    label: p.name || `Profile ${p.id}`,
  }));
  const rootOptions = (selectedInstance?.root_folders || []).map((r) => ({
    value: r.path,
    label: r.path,
  }));

  return (
    <div className="relative space-y-6 pb-8">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={props.onCancel}
          className="material-symbols-outlined text-slate-400 hover:text-white transition-colors"
          style={{ fontSize: 22 }}
          title="Back to Catalog"
          disabled={props.busy || creating}
        >
          arrow_back
        </button>
        <div>
          <h2 className="text-[24px] font-black tracking-tight font-headline text-white">New set</h2>
          <p className="text-[13px] text-slate-500 mt-0.5">
            Creates several separate Catalog lists. Each keeps its own top N, Radarr target, and settings.
          </p>
        </div>
      </div>

      <div className="mx-auto w-full max-w-3xl space-y-4 rounded-xl border border-[#424753]/40 bg-[#12161c] px-4 py-4">
        <div>
          <div className="text-[12px] uppercase tracking-widest text-slate-500">Category</div>
          <div className="mt-2 flex flex-wrap gap-2">
            <button
              type="button"
              className="rounded-lg px-3 py-2 text-[13px] font-headline uppercase tracking-wider"
              style={{
                backgroundColor: category === "genre" ? `${accent}26` : "transparent",
                border: `1px solid ${category === "genre" ? `${accent}66` : "#42475399"}`,
                color: category === "genre" ? "#fff" : "#94a3b8",
              }}
              onClick={() => setCategory("genre")}
              disabled={creating}
            >
              By genre
            </button>
            <button
              type="button"
              className="rounded-lg border border-[#424753]/50 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-slate-500 cursor-not-allowed"
              disabled
              title="Studio lists come next in this wizard"
            >
              By studio (soon)
            </button>
          </div>
        </div>

        {category === "genre" ? (
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">Genres</span>
            {tmdbMetaLoading && !genres.length ? (
              <span className="text-[12px] text-slate-500">Loading genres…</span>
            ) : !genres.length ? (
              <span className="text-[12px] text-slate-500">
                Could not load genres. Check TMDB API key under Optional APIs.
              </span>
            ) : (
              <CollectionValueMultiSelect
                themeMode={themeMode}
                accentHex={accent}
                options={genres.map((g) => g.name)}
                selected={genreNames}
                suggestions={GENRE_STARTERS.filter((s) =>
                  genres.some((g) => g.name.toLowerCase() === s.toLowerCase()),
                )}
                inset={false}
                bulkActions={false}
                allowCustom={false}
                searchPlaceholder="Search genres…"
                addLabel="More genres"
                onChange={setGenreNames}
              />
            )}
          </label>
        ) : null}

        <label className="block space-y-1">
          <span className="text-[12px] uppercase tracking-widest text-slate-500">Title pattern</span>
          <input
            className={inputClass}
            value={titlePattern}
            disabled={creating}
            onChange={(e) => setTitlePattern(e.target.value)}
            placeholder="Top {value} Movies"
          />
          <span className="text-[12px] text-slate-500">
            {"{value}"} becomes each genre name. Cap is not part of the name.
          </span>
        </label>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">Top N (each list)</span>
            <input
              className={inputClass}
              value={capN}
              disabled={creating}
              onChange={(e) => setCapN(e.target.value)}
              inputMode="numeric"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">Prune days</span>
            <input
              className={inputClass}
              value={pruneDays}
              disabled={creating}
              onChange={(e) => setPruneDays(e.target.value)}
              inputMode="numeric"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">Region</span>
            <BrandSelect
              value={region || "ALL"}
              options={regionSelectOptions}
              onChange={setRegion}
              disabled={creating}
              ariaLabel="Region"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-[12px] uppercase tracking-widest text-slate-500">Original language</span>
            <BrandSelect
              value={language}
              options={languageSelectOptions}
              onChange={setLanguage}
              disabled={creating}
              ariaLabel="Original language"
            />
          </label>
        </div>

        <div className="space-y-2 border-t border-[#424753]/35 pt-4">
          <div className="text-[12px] uppercase tracking-widest text-slate-500">Shared Radarr target</div>
          {props.instancesLoading ? (
            <p className="text-[13px] text-slate-500">Loading Radarr instances…</p>
          ) : !props.instances.length ? (
            <p className="text-[13px] text-yellow-300/90">Add a Radarr instance under Settings first.</p>
          ) : (
            <div className="grid gap-3 sm:grid-cols-1">
              <BrandSelect
                value={instanceKey}
                options={instanceOptions}
                onChange={(v) => {
                  setInstanceKey(v);
                  setQualityProfileId(0);
                  setRootFolder("");
                }}
                disabled={creating}
                ariaLabel="Radarr instance"
              />
              <BrandSelect
                value={qualityProfileId ? String(qualityProfileId) : ""}
                options={[{ value: "", label: "Quality profile…" }, ...profileOptions]}
                onChange={(v) => setQualityProfileId(Number(v) || 0)}
                disabled={creating || !selectedInstance}
                ariaLabel="Quality profile"
              />
              <BrandSelect
                value={rootFolder}
                options={[{ value: "", label: "Root folder…" }, ...rootOptions]}
                onChange={setRootFolder}
                disabled={creating || !selectedInstance}
                ariaLabel="Root folder"
              />
            </div>
          )}
        </div>

        <label className="flex items-start gap-2 text-[14px] text-slate-200 pt-1">
          <BrandCheckbox
            checked={maintainOn}
            size="sm"
            disabled={creating}
            ariaLabel="Maintain Plex collection for each list"
            onChange={setMaintainOn}
          />
          <span>
            <span className="block">Maintain Plex collection for each list</span>
            <span className="block text-[12px] text-slate-500 mt-0.5">
              On by default so each list gets a Recommended shelf. Turn off for stubs only.
            </span>
          </span>
        </label>
      </div>

      <div className="mx-auto w-full max-w-3xl space-y-2 rounded-xl border border-[#424753]/40 bg-[#0f1419]/80 px-4 py-3">
        <div className="text-[12px] uppercase tracking-widest text-slate-500">Preview</div>
        <p className="text-[13px] text-slate-400">
          {toCreate.length} new list{toCreate.length === 1 ? "" : "s"}
          {planned.length - toCreate.length > 0
            ? ` · ${planned.length - toCreate.length} already exist`
            : ""}
          {" · "}
          up to {(toCreate.length * capNum).toLocaleString()} titles
        </p>
        {planned.length ? (
          <ul className="space-y-1 max-h-48 overflow-y-auto text-[13px]">
            {planned.map((item) => (
              <li
                key={`${item.config.genre_ids[0]}-${item.name}`}
                className={item.skipped ? "text-slate-500" : "text-slate-200"}
              >
                {item.name}
                {item.skipped && item.skipReason ? (
                  <span className="text-slate-500"> · {item.skipReason}</span>
                ) : (
                  <span className="text-slate-500"> · top {item.cap_n}</span>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[13px] text-slate-500">Pick one or more genres to preview list names.</p>
        )}
        {genreNames.length > 10 ? (
          <p className="text-[12px] text-amber-300/90">
            Large set ({genreNames.length} genres). Confirm carefully before creating.
          </p>
        ) : null}
      </div>

      {error ? <p className="mx-auto max-w-3xl text-[13px] text-red-400">{error}</p> : null}

      <div className="mx-auto flex max-w-3xl justify-end gap-2">
        <button type="button" className={btnSecondaryClass} disabled={creating} onClick={props.onCancel}>
          Back
        </button>
        <button
          type="button"
          className="rounded-lg px-4 py-2 text-[13px] font-headline uppercase tracking-wider text-white/90 disabled:cursor-not-allowed disabled:opacity-50"
          style={{ backgroundColor: `${accent}26`, border: `1px solid ${accent}66` }}
          disabled={!canOpenConfirm || creating || props.busy}
          onClick={() => {
            setError(null);
            setConfirmOpen(true);
          }}
        >
          Review and create
        </button>
      </div>

      {confirmOpen ? (
        <CatalogSetSyncConfirm
          accentHex={accent}
          busy={creating}
          listCount={toCreate.length}
          titleSlots={toCreate.length * capNum}
          maintainOn={maintainOn}
          onCancel={() => {
            if (!creating) setConfirmOpen(false);
          }}
          onConfirm={(choice) => {
            void (async () => {
              setCreating(true);
              setError(null);
              try {
                await props.onCreate(toCreate, choice);
                setConfirmOpen(false);
              } catch (e) {
                setError(e instanceof Error ? e.message : "Create failed");
              } finally {
                setCreating(false);
              }
            })();
          }}
        />
      ) : null}
    </div>
  );
}
