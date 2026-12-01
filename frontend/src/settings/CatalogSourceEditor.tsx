import { useEffect, useRef, useState } from "react";
import {
  previewCatalogSource,
  type CatalogLocaleOption,
  type CatalogPreviewItem,
  type CatalogSourceRow,
  type CatalogSourceTypeOption,
} from "../api/catalogSources";
import { BrandCheckbox } from "../BrandCheckbox";
import { BrandSelect } from "../BrandSelect";
import type { CollectionArrAddInstanceOptions } from "../types/api";
import { CatalogPreviewDock } from "./CatalogPreviewDock";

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
};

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
  const [ignoreLookahead, setIgnoreLookahead] = useState(initialCfg.ignore_lookahead);

  const [previewItems, setPreviewItems] = useState<CatalogPreviewItem[]>([]);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const previewSeq = useRef(0);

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
  };
  const canSave = Boolean(name.trim()) && listArrComplete(draftConfig);
  const capNum = Math.max(1, Math.min(500, Number(capN) || 50));

  useEffect(() => {
    const seq = ++previewSeq.current;
    setPreviewLoading(true);
    setPreviewError(null);
    const timer = window.setTimeout(() => {
      void previewCatalogSource({
        source_type: sourceType,
        cap_n: capNum,
        config: {
          region: draftConfig.region,
          original_language: draftConfig.original_language,
          ignore_lookahead: ignoreLookahead,
        },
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
  }, [sourceType, capNum, region, language, ignoreLookahead, props.initial?.id]);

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
              onClick={() =>
                props.onSave({
                  name: name.trim(),
                  source_type: sourceType,
                  enabled,
                  cap_n: capNum,
                  config: draftConfig,
                })
              }
            >
              {props.initial ? "Save list" : "Add list"}
            </button>
          </>
        }
      />
    </div>
  );
}
