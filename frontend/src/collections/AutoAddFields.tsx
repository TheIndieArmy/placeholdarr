import { useEffect, useMemo, useState } from "react";
import { BrandSelect } from "../BrandSelect";
import { ToggleSwitch } from "../ToggleSwitch";
import { getCollectionArrAddOptions } from "../api/collections";
import { useCollectionTheme } from "./collectionTheme";
import type {
  CollectionArrAddInstanceOptions,
  CollectionAutoAdd,
  CollectionAutoAddTarget,
  CollectionDefinition,
} from "../types/api";

export const DEFAULT_AUTO_ADD_PRUNE_DAYS = 7;

function emptyTarget(): CollectionAutoAddTarget {
  return { arr_instance_key: "", quality_profile_id: 0, root_folder_path: "" };
}

function migrateTargets(block: CollectionAutoAdd): CollectionAutoAddTarget[] {
  if (Array.isArray(block.targets) && block.targets.length > 0) {
    return block.targets.map((t) => ({
      arr_instance_key: t.arr_instance_key || "",
      quality_profile_id: Number(t.quality_profile_id) || 0,
      root_folder_path: t.root_folder_path || "",
    }));
  }
  if (block.arr_instance_key || block.quality_profile_id || block.root_folder_path) {
    return [
      {
        arr_instance_key: block.arr_instance_key || "",
        quality_profile_id: Number(block.quality_profile_id) || 0,
        root_folder_path: block.root_folder_path || "",
      },
    ];
  }
  return [emptyTarget()];
}

function emptyBlock(): CollectionAutoAdd {
  return {
    enabled: false,
    targets: [emptyTarget()],
    prune_days: DEFAULT_AUTO_ADD_PRUNE_DAYS,
    prune_mode: "remove",
  };
}

function targetComplete(t: CollectionAutoAddTarget): boolean {
  return Boolean(t.arr_instance_key) && Number(t.quality_profile_id) > 0 && Boolean(t.root_folder_path);
}

const TMDB_SET_CATEGORIES = new Set(["tmdb_charts", "tmdb_genre", "tmdb_studio"]);

/** Why Auto Add cannot be turned on yet, or null when it can. */
export function autoAddBlocker(
  definition: CollectionDefinition,
  _sectionType: "movie" | "show",
): string | null {
  if (definition.mode === "collection_set") {
    const cat = definition.collection_set?.category || definition.collection_set?.dimension || "";
    if (!TMDB_SET_CATEGORIES.has(cat)) {
      return "Auto Add to Arr is available on TMDB collection sets (TMDB Charts, TMDB Genre, TMDB Studio / Network).";
    }
    const setLimit = definition.collection_set?.limit ?? definition.limit;
    if (!setLimit || setLimit < 1) {
      return "Set Max items per collection so Auto Add knows how many titles to include.";
    }
    return null;
  }
  if (!definition.limit || definition.limit < 1) {
    return "Set Max items under Arrange so Auto Add knows how many titles to include.";
  }
  return null;
}

export function autoAddTargetsReady(block: CollectionAutoAdd | null | undefined): boolean {
  if (!block?.enabled) return true;
  const targets = migrateTargets(block);
  return targets.some(targetComplete);
}

export function AutoAddFields(props: {
  definition: CollectionDefinition;
  sectionType: "movie" | "show";
  accentHex: string;
  onChange: (next: CollectionAutoAdd) => void;
}) {
  const theme = useCollectionTheme();
  const raw = props.definition.auto_add ?? emptyBlock();
  const targets = migrateTargets(raw);
  const block: CollectionAutoAdd = { ...raw, targets };
  const blocker = useMemo(
    () => autoAddBlocker(props.definition, props.sectionType),
    [props.definition, props.sectionType],
  );

  const [instances, setInstances] = useState<CollectionArrAddInstanceOptions[] | null>(null);
  const [optionsError, setOptionsError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getCollectionArrAddOptions(props.sectionType)
      .then((payload) => {
        if (!cancelled) {
          setInstances(payload.instances ?? []);
          setOptionsError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setInstances([]);
          setOptionsError(err instanceof Error ? err.message : "Could not load Arr instances");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [props.sectionType]);

  const arrLabel = props.sectionType === "movie" ? "Radarr" : "Sonarr";
  const usedKeys = new Set(targets.map((t) => t.arr_instance_key).filter(Boolean));

  const commit = (next: CollectionAutoAdd) => {
    const nextTargets = migrateTargets(next);
    const first = nextTargets.find(targetComplete) ?? nextTargets[0] ?? emptyTarget();
    props.onChange({
      ...next,
      targets: nextTargets,
      arr_instance_key: first.arr_instance_key,
      quality_profile_id: first.quality_profile_id,
      root_folder_path: first.root_folder_path,
    });
  };

  const patch = (partial: Partial<CollectionAutoAdd>) => {
    commit({ ...block, ...partial });
  };

  const setTarget = (index: number, partial: Partial<CollectionAutoAddTarget>) => {
    const next = targets.map((t, i) => (i === index ? { ...t, ...partial } : t));
    commit({ ...block, targets: next });
  };

  const addTarget = () => {
    commit({ ...block, targets: [...targets, emptyTarget()] });
  };

  const removeTarget = (index: number) => {
    const next = targets.filter((_, i) => i !== index);
    commit({ ...block, targets: next.length ? next : [emptyTarget()] });
  };

  const toggle = (enabled: boolean) => {
    if (enabled && blocker) return;
    commit({ ...block, enabled });
  };

  useEffect(() => {
    if (!block.enabled || !instances || instances.length !== 1) return;
    if (targets.some((t) => t.arr_instance_key)) return;
    const only = instances[0];
    commit({
      ...block,
      targets: [
        {
          arr_instance_key: only.instance_key,
          quality_profile_id: only.quality_profiles[0]?.id ?? 0,
          root_folder_path: only.root_folders[0]?.path ?? "",
        },
      ],
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instances, block.enabled]);

  const switchDisabled = !block.enabled && blocker !== null;
  const targetsReady = targets.some(targetComplete);
  const canAddMore = (instances?.length ?? 0) > targets.filter((t) => t.arr_instance_key).length;

  return (
    <div className="flex flex-col gap-4">
      <label className="flex items-center justify-between gap-3">
        <span className="flex flex-col">
          <span className={theme.label}>Auto Add to Arr</span>
          <span className={theme.muted}>
            On each sync, add titles from this recipe&apos;s result list that are not in {arrLabel} yet
            (unmonitored, no search). When a title drops off every Auto Add list, after the grace period below it is
            either removed from Arr or set to Never (keep in Arr, remove placeholder).
          </span>
        </span>
        <ToggleSwitch
          checked={block.enabled}
          disabled={switchDisabled}
          onChange={toggle}
          accentHex={props.accentHex}
          ariaLabel="Auto Add to Arr"
        />
      </label>

      {!block.enabled && blocker ? <p className={theme.muted}>{blocker}</p> : null}
      {block.enabled && blocker ? <p className="text-[13px] text-amber-400">{blocker}</p> : null}

      {block.enabled ? (
        <>
          <div className="flex flex-col gap-3">
            <div className={theme.sectionLabel}>Add missing titles to</div>
            {optionsError ? <p className="text-[13px] text-red-400">{optionsError}</p> : null}
            {instances && instances.length === 0 ? (
              <p className={theme.muted}>No {arrLabel} instances configured.</p>
            ) : null}

            {targets.map((target, index) => {
              const selected = instances?.find((row) => row.instance_key === target.arr_instance_key) ?? null;
              const instanceOptions = (instances ?? []).filter(
                (row) => row.instance_key === target.arr_instance_key || !usedKeys.has(row.instance_key),
              );
              return (
                <div
                  key={`target-${index}`}
                  className={`flex flex-col gap-2 rounded-lg border p-3 ${theme.divider}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className={`text-[12px] font-headline uppercase tracking-wider ${theme.muted}`}>
                      {arrLabel} target {targets.length > 1 ? index + 1 : ""}
                    </span>
                    {targets.length > 1 ? (
                      <button
                        type="button"
                        onClick={() => removeTarget(index)}
                        className={`material-symbols-outlined ${theme.iconAction}`}
                        style={{ fontSize: 18 }}
                        title="Remove target"
                      >
                        close
                      </button>
                    ) : null}
                  </div>
                  <div className="grid gap-3 sm:grid-cols-3">
                    <label className={`flex flex-col gap-1 ${theme.label}`}>
                      Instance
                      <BrandSelect
                        fullWidth
                        triggerClassName="min-w-[8rem] shrink-0"
                        value={target.arr_instance_key}
                        options={[
                          { value: "", label: instances ? "Select instance" : "Loading..." },
                          ...instanceOptions.map((row) => ({ value: row.instance_key, label: row.label })),
                        ]}
                        onChange={(value) => {
                          const row = instances?.find((r) => r.instance_key === value);
                          setTarget(index, {
                            arr_instance_key: value,
                            quality_profile_id: row?.quality_profiles[0]?.id ?? 0,
                            root_folder_path: row?.root_folders[0]?.path ?? "",
                          });
                        }}
                        ariaLabel={`${arrLabel} instance ${index + 1}`}
                      />
                    </label>
                    <label className={`flex flex-col gap-1 ${theme.label}`}>
                      Quality profile
                      <BrandSelect
                        fullWidth
                        triggerClassName="min-w-[8rem] shrink-0"
                        value={target.quality_profile_id ? String(target.quality_profile_id) : ""}
                        options={[
                          { value: "", label: "Select profile" },
                          ...(selected?.quality_profiles ?? []).map((p) => ({
                            value: String(p.id),
                            label: p.name,
                          })),
                        ]}
                        onChange={(value) => setTarget(index, { quality_profile_id: Number(value) || 0 })}
                        ariaLabel={`Quality profile ${index + 1}`}
                      />
                    </label>
                    <label className={`flex flex-col gap-1 ${theme.label}`}>
                      Root folder
                      <BrandSelect
                        fullWidth
                        triggerClassName="min-w-[8rem] shrink-0"
                        value={target.root_folder_path}
                        options={[
                          { value: "", label: "Select folder" },
                          ...(selected?.root_folders ?? []).map((f) => ({ value: f.path, label: f.path })),
                        ]}
                        onChange={(value) => setTarget(index, { root_folder_path: value })}
                        ariaLabel={`Root folder ${index + 1}`}
                      />
                    </label>
                  </div>
                </div>
              );
            })}

            <button
              type="button"
              disabled={!canAddMore || !instances?.length}
              onClick={addTarget}
              className={`inline-flex w-fit items-center gap-1 rounded-lg border px-3 py-1.5 text-[12px] font-headline uppercase tracking-wider disabled:opacity-40 ${theme.chipInactive}`}
            >
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                add
              </span>
              Add {arrLabel} instance
            </button>

            {block.enabled && !targetsReady ? (
              <p className="text-[13px] text-amber-400">
                Finish at least one instance, profile, and root folder.
              </p>
            ) : null}
          </div>

          <label className={`flex flex-wrap items-center gap-2 ${theme.label}`}>
            After
            <input
              type="number"
              className={theme.field}
              style={{ width: 70 }}
              min={1}
              max={90}
              value={block.prune_days}
              onChange={(e) => {
                const parsed = Number(e.target.value);
                patch({
                  prune_days: Number.isFinite(parsed) && parsed >= 1 ? Math.min(90, Math.round(parsed)) : 1,
                });
              }}
            />
            days no longer on the result list
          </label>

          <label className={`flex flex-col gap-1 ${theme.label}`}>
            Then
            <BrandSelect
              fullWidth
              triggerClassName="min-w-[14rem] shrink-0"
              value={block.prune_mode ?? "remove"}
              options={[
                { value: "remove", label: "Remove from Arr" },
                {
                  value: "never",
                  label: "Set placeholder policy to Never (keep in Arr, remove placeholder)",
                },
              ]}
              onChange={(value) => patch({ prune_mode: value as CollectionAutoAdd["prune_mode"] })}
              ariaLabel="What to do after a title leaves the result list"
            />
          </label>

          <p className={theme.muted}>
            Prune countdowns start only after a title has left every Auto Add recipe and set, and reset if it returns.
            Either way, if a pruned title later re-enters an Auto Add list, its placeholder returns automatically (Never
            policies or tags set outside Auto Add are not overridden).
          </p>
        </>
      ) : null}
    </div>
  );
}
