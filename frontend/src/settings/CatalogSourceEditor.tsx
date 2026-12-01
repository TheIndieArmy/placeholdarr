import { useEffect, useRef, useState } from "react";
import {
  previewCatalogSource,
  type CatalogLocaleOption,
  type CatalogPreviewItem,
  type CatalogSourceRow,
  type CatalogSourceTypeOption,
} from "../api/catalogSources";
import { getCollectionPlexSections } from "../api/collections";
import { BrandCheckbox } from "../BrandCheckbox";
import { BrandSelect } from "../BrandSelect";
import type { CollectionArrAddInstanceOptions, PlexSectionOption } from "../types/api";
import { CatalogPreviewDock } from "./CatalogPreviewDock";

export type CatalogPlexCollectionConfig = {
  enabled: boolean;
  /** Empty uses the list name. */
  title: string;
  /** 0 uses the Catalog sourced Plex section from Settings. */
  plex_section_id: number;
  adopt_existing: boolean;
  visible_on: { library: boolean; home: boolean; shared: boolean };
  delete_on_disable: boolean;
};

export type CatalogListConfig = {
  region: string;
  original_language: string;
  arr_instance_key: string;
  quality_profile_id: number;
  root_folder_path: string;
  arr_tag: string;
  prune_days: number;
  /** When true, stub future titles even outside Coming Soon lookahead. */
  ignore_lookahead: boolean;
  plex_collection: CatalogPlexCollectionConfig;
};

export function defaultPlexCollectionConfig(): CatalogPlexCollectionConfig {
  return {
    enabled: false,
    title: "",
    plex_section_id: 0,
    adopt_existing: false,
    visible_on: { library: false, home: false, shared: false },
    delete_on_disable: true,
  };
}

function parsePlexCollectionConfig(raw: unknown): CatalogPlexCollectionConfig {
  const base = defaultPlexCollectionConfig();
  if (!raw || typeof raw !== "object") return base;
  const cfg = raw as Record<string, unknown>;
  const visible =
    cfg.visible_on && typeof cfg.visible_on === "object"
      ? (cfg.visible_on as Record<string, unknown>)
      : {};
  let sectionId = 0;
  try {
    sectionId = Number(cfg.plex_section_id ?? 0);
  } catch {
    sectionId = 0;
  }
  if (!Number.isFinite(sectionId) || sectionId < 0) sectionId = 0;
  return {
    enabled: Boolean(cfg.enabled),
    title: String(cfg.title ?? "").trim(),
    plex_section_id: Math.trunc(sectionId),
    adopt_existing: Boolean(cfg.adopt_existing),
    visible_on: {
      library: Boolean(visible.library),
      home: Boolean(visible.home),
      shared: Boolean(visible.shared),
    },
    delete_on_disable: cfg.delete_on_disable === undefined ? true : Boolean(cfg.delete_on_disable),
  };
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

export function defaultArrTagForName(name: string): string {
  return `placeholdarr-${slugifyListName(name)}`;
}

export function parseListConfig(
  raw: Record<string, unknown> | undefined | null,
  fallbackName = "",
): CatalogListConfig {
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
    ignore_lookahead: Boolean(cfg.ignore_lookahead),
    plex_collection: parsePlexCollectionConfig(cfg.plex_collection),
  };
}

export function listArrComplete(cfg: CatalogListConfig): boolean {
  return Boolean(cfg.arr_instance_key) && cfg.quality_profile_id > 0 && Boolean(cfg.root_folder_path);
}

const inputClass =
  "w-full rounded-lg border border-[#424753]/55 bg-[#0b111b] px-3 py-2 text-[14px] text-slate-200 outline-none focus:border-[color:var(--brand-accent)]";
const btnSecondaryClass =
  "rounded-lg border border-[#424753]/60 px-3 py-2 text-[13px] font-headline uppercase tracking-wider text-white/70 hover:text-white disabled:cursor-not-allowed disabled:opacity-50";

export function CatalogSourceEditor(props: {
  sourceTypes: CatalogSourceTypeOption[];
  regionOptions: CatalogLocaleOption[];
  languageOptions: CatalogLocaleOption[];
  instances: CollectionArrAddInstanceOptions[];
  instancesLoading?: boolean;
  /** Catalog sourced Plex section from Settings (0 = unset). */
  defaultPlexSectionId?: number;
  initial?: CatalogSourceRow | null;
  busy?: boolean;
  accentHex?: string;
  onCancel: () => void;
  onSave: (payload: {
    name: string;
    source_type: string;
    enabled: boolean;
    cap_n: number;
    config: CatalogListConfig;
  }) => void;
  onRun?: () => void;
  runDisabled?: boolean;
}) {
  const accent = props.accentHex || "var(--brand-accent)";
  const initialCfg = parseListConfig(props.initial?.config, props.initial?.name || "");
  const [name, setName] = useState(props.initial?.name ?? "");
  const [sourceType, setSourceType] = useState(props.initial?.source_type ?? "tmdb_trending_week");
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
  const [ignoreLookahead, setIgnoreLookahead] = useState(initialCfg.ignore_lookahead);
  const [plexCollection, setPlexCollection] = useState(initialCfg.plex_collection);
  const [plexSections, setPlexSections] = useState<PlexSectionOption[]>([]);
  const [plexSectionsError, setPlexSectionsError] = useState<string | null>(null);

  const [previewItems, setPreviewItems] = useState<CatalogPreviewItem[]>([]);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const previewSeq = useRef(0);

  useEffect(() => {
    let cancelled = false;
    getCollectionPlexSections()
      .then((payload) => {
        if (cancelled) return;
        setPlexSections((payload.sections || []).filter((s) => s.type === "movie"));
        setPlexSectionsError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setPlexSections([]);
        setPlexSectionsError(err instanceof Error ? err.message : "Plex libraries unavailable");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const selectedInstance = props.instances.find((i) => i.instance_key === instanceKey);
  const draftConfig: CatalogListConfig = {
    region: region || "ALL",
    original_language: language,
    arr_instance_key: instanceKey,
    quality_profile_id: qualityProfileId,
    root_folder_path: rootFolder,
    arr_tag: arrTag.trim() || defaultArrTagForName(name),
    prune_days: Math.max(1, Math.min(90, Number(pruneDays) || 7)),
    ignore_lookahead: ignoreLookahead,
    plex_collection: {
      ...plexCollection,
      title: plexCollection.title.trim(),
      plex_section_id: Math.max(0, Math.trunc(Number(plexCollection.plex_section_id) || 0)),
    },
  };
  const canSave = Boolean(name.trim()) && listArrComplete(draftConfig);
  const capNum = Math.max(1, Math.min(500, Number(capN) || 50));
  const defaultPlexSectionId = Math.max(0, Math.trunc(Number(props.defaultPlexSectionId) || 0));
  const movieSectionOptions = [
    {
      value: "0",
      label: defaultPlexSectionId
        ? `Same as Catalog sourced section (${defaultPlexSectionId})`
        : "Same as Catalog sourced section (set in Settings)",
    },
    ...plexSections.map((s) => ({
      value: String(s.id),
      label: `${s.title} (${s.id})`,
    })),
  ];

  const isTrending =
    sourceType === "tmdb_trending" ||
    sourceType === "tmdb_trending_day" ||
    sourceType === "tmdb_trending_week";
  const supportsLocaleFilters = sourceType === "tmdb_popular" || sourceType === "tmdb_discover";

  useEffect(() => {
    const seq = ++previewSeq.current;
    setPreviewLoading(true);
    setPreviewError(null);
    const timer = window.setTimeout(() => {
      const previewConfig: Record<string, unknown> = {
        ignore_lookahead: ignoreLookahead,
      };
      if (supportsLocaleFilters) {
        previewConfig.region = draftConfig.region;
        previewConfig.original_language = draftConfig.original_language;
      }
      void previewCatalogSource({
        source_type: sourceType,
        cap_n: capNum,
        config: previewConfig,
        source_id: props.initial?.id ?? null,
        limit: capNum,
      })
        .then((res) => {
          if (previewSeq.current !== seq) return;
          if (!res.ok) {
            setPreviewError(res.error || "Preview failed");
            setPreviewItems([]);
            return;
          }
          setPreviewItems(res.items || []);
          setPreviewError(null);
        })
        .catch((e) => {
          if (previewSeq.current !== seq) return;
          setPreviewError(e instanceof Error ? e.message : "Preview failed");
          setPreviewItems([]);
        })
        .finally(() => {
          if (previewSeq.current === seq) setPreviewLoading(false);
        });
    }, 400);
    return () => window.clearTimeout(timer);
    // Intentionally keyed on preview-relevant fields only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceType, capNum, region, language, ignoreLookahead, props.initial?.id, supportsLocaleFilters]);

  return (
    <div className="relative space-y-6 pb-56">
      <div className="mx-auto w-full max-w-3xl space-y-3 rounded-xl border border-[#424753]/40 bg-[#12161c] px-4 py-4">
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

          {isTrending ? (
            <p className="text-[12px] text-slate-500">
              {sourceType === "tmdb_trending_day"
                ? "Trending (today) is TMDB's global day feed."
                : "Trending (this week) is TMDB's global week feed."}{" "}
              Region and original language are not applied here; use Popular or Discover when you need locale filters.
            </p>
          ) : (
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
          )}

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

          <label className="flex items-start gap-2 text-[14px] text-slate-200">
            <BrandCheckbox
              checked={ignoreLookahead}
              size="sm"
              disabled={props.busy}
              ariaLabel="Ignore Coming Soon lookahead"
              onChange={(checked) => setIgnoreLookahead(checked)}
            />
            <span>
              <span className="block">Ignore Coming Soon lookahead</span>
              <span className="block text-[12px] text-slate-500 mt-0.5">
                By default, future titles only get a sourced placeholder when their release is inside your Calendar
                lookahead window. Turn this on to stub every future title on this list (still keeps exact top N).
              </span>
            </span>
          </label>

          <div className="rounded-lg border border-[#424753]/35 bg-[#0f1419]/60 px-3 py-3 space-y-3">
            <div>
              <div className="text-[12px] uppercase tracking-widest text-slate-500">Plex collection</div>
              <p className="text-[12px] text-slate-500 mt-1">
                Optional Recommended shelf for this list. Membership sync puts playable titles from this Plex
                section into the collection in list order. Complex TMDB shelves still belong in Collections
                recipes. If placeholders and downloads live in different Plex libraries, titles may leave this
                shelf after download even while they stay on the list.
              </p>
            </div>
            <label className="flex items-start gap-2 text-[14px] text-slate-200">
              <BrandCheckbox
                checked={plexCollection.enabled}
                size="sm"
                disabled={props.busy}
                ariaLabel="Maintain Plex collection"
                onChange={(checked) => setPlexCollection((prev) => ({ ...prev, enabled: checked }))}
              />
              <span>
                <span className="block">Maintain Plex collection</span>
                <span className="block text-[12px] text-slate-500 mt-0.5">
                  Create and update a collection after each successful sync of this list.
                </span>
              </span>
            </label>
            {plexCollection.enabled ? (
              <>
                <label className="block space-y-1">
                  <span className="text-[12px] uppercase tracking-widest text-slate-500">
                    Collection title (optional)
                  </span>
                  <input
                    className={inputClass}
                    value={plexCollection.title}
                    disabled={props.busy}
                    onChange={(e) => setPlexCollection((prev) => ({ ...prev, title: e.target.value }))}
                    placeholder={name.trim() || "Same as list name"}
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-[12px] uppercase tracking-widest text-slate-500">Plex movie library</span>
                  <BrandSelect
                    fullWidth
                    disabled={props.busy}
                    value={String(plexCollection.plex_section_id || 0)}
                    options={movieSectionOptions}
                    onChange={(value) =>
                      setPlexCollection((prev) => ({
                        ...prev,
                        plex_section_id: value ? Number(value) : 0,
                      }))
                    }
                    ariaLabel="Plex movie library for collection"
                  />
                  {plexSectionsError ? (
                    <span className="text-[12px] text-amber-400">{plexSectionsError}</span>
                  ) : null}
                </label>
                <div>
                  <div className="text-[12px] uppercase tracking-widest text-slate-500 mb-1">
                    Visible On at creation
                  </div>
                  <p className="text-[12px] text-slate-500 mb-2">
                    Applied only when Placeholdarr first creates the collection. Later hub changes stay in Plex.
                    Plex Pass required for hub promotion.
                  </p>
                  <div className="flex flex-wrap gap-3">
                    {(
                      [
                        { key: "library" as const, label: "Library Recommended" },
                        { key: "home" as const, label: "Home" },
                        { key: "shared" as const, label: "Shared Home" },
                      ] as const
                    ).map((opt) => (
                      <label key={opt.key} className="flex items-center gap-2 text-[13px] text-slate-200">
                        <BrandCheckbox
                          checked={Boolean(plexCollection.visible_on[opt.key])}
                          size="sm"
                          disabled={props.busy}
                          ariaLabel={opt.label}
                          onChange={(checked) =>
                            setPlexCollection((prev) => ({
                              ...prev,
                              visible_on: { ...prev.visible_on, [opt.key]: checked },
                            }))
                          }
                        />
                        {opt.label}
                      </label>
                    ))}
                  </div>
                </div>
                <label className="flex items-start gap-2 text-[14px] text-slate-200">
                  <BrandCheckbox
                    checked={plexCollection.adopt_existing}
                    size="sm"
                    disabled={props.busy}
                    ariaLabel="Adopt existing same-title collection"
                    onChange={(checked) =>
                      setPlexCollection((prev) => ({ ...prev, adopt_existing: checked }))
                    }
                  />
                  <span>
                    <span className="block">Adopt existing same-title collection</span>
                    <span className="block text-[12px] text-slate-500 mt-0.5">
                      If Plex already has an unlabeled collection with this title, take it over and sync
                      membership to this list.
                    </span>
                  </span>
                </label>
                <label className="flex items-start gap-2 text-[14px] text-slate-200">
                  <BrandCheckbox
                    checked={plexCollection.delete_on_disable}
                    size="sm"
                    disabled={props.busy}
                    ariaLabel="Delete collection when Maintain is turned off"
                    onChange={(checked) =>
                      setPlexCollection((prev) => ({ ...prev, delete_on_disable: checked }))
                    }
                  />
                  <span>
                    <span className="block">Delete collection when Maintain or this list is turned off</span>
                    <span className="block text-[12px] text-slate-500 mt-0.5">
                      Deleting the list always removes the owned collection. Unlabeled handmade shelves are
                      left alone.
                    </span>
                  </span>
                </label>
              </>
            ) : null}
          </div>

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

      <CatalogPreviewDock
        accentHex={accent}
        items={previewItems}
        loading={previewLoading}
        error={previewError}
        capN={capNum}
        actions={
          <>
            <button type="button" className={btnSecondaryClass} disabled={props.busy} onClick={props.onCancel}>
              Back
            </button>
            {props.initial && props.onRun ? (
              <button
                type="button"
                className={btnSecondaryClass}
                disabled={props.busy || props.runDisabled || !canSave}
                onClick={props.onRun}
              >
                Run sync
              </button>
            ) : null}
            <button
              type="button"
              className="rounded-lg px-4 py-2 text-[13px] font-headline uppercase tracking-wider text-white/90 disabled:cursor-not-allowed disabled:opacity-50"
              style={{ backgroundColor: `${accent}26`, border: `1px solid ${accent}66` }}
              disabled={props.busy || !canSave}
              onClick={() => {
                const config: CatalogListConfig = isTrending
                  ? {
                      ...draftConfig,
                      region: "ALL",
                      original_language: "",
                    }
                  : draftConfig;
                props.onSave({
                  name: name.trim(),
                  source_type: sourceType,
                  enabled,
                  cap_n: capNum,
                  config,
                });
              }}
            >
              {props.initial ? "Save list" : "Add list"}
            </button>
          </>
        }
      />
    </div>
  );
}
