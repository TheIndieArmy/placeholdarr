import { useEffect, useMemo, useState } from "react";
import {
  createOverlayRecipe,
  getOverlayRecipes,
  type OverlayRecipe,
  updateOverlayRecipe,
} from "../api/overlayRecipes";
import { BrandCheckbox } from "../BrandCheckbox";
import { accentFilledStyle, FG_ON_ACCENT_TEXT_CLASS } from "../brandAccentUi";
import type { ThemeMode } from "../brandTypes";

export type CopyMediaKind = "movie" | "tv" | "episode";
export type CopyLane = "placeholder" | "real";
export type CopyVariant = "default" | "coming_soon";

export type CopyEvalResult = {
  profile: { labels: unknown[]; grayscale: boolean };
  droppedNames: string[];
};

type Props = {
  open: boolean;
  onClose: () => void;
  accentHex: string;
  themeMode?: ThemeMode;
  currentRecipeId?: number;
  currentRecipeName?: string;
  sourceLabelCount: number;
  evaluateCopy: (destProfileKey: string, destKind: CopyMediaKind) => CopyEvalResult;
  onCopied: (message: string) => void;
};

function mediaLabel(kind: string): string {
  if (kind === "tv") return "TV";
  if (kind === "episode") return "Episode";
  return "Movie";
}

function laneLabel(lane: string): string {
  return lane === "real" ? "Real" : "Placeholder";
}

function variantLabel(variant: string): string {
  return variant === "coming_soon" ? "Coming soon" : "Released";
}

function profileSummary(media: string, lane: string, variant: string): string {
  return `${mediaLabel(media)} · ${laneLabel(lane)} · ${variantLabel(lane === "real" ? "default" : variant)}`;
}

const COPY_COMPAT_SHELL_CLASS =
  "rounded-lg px-3.5 py-2.5 flex flex-col gap-1.5 min-h-[7.5rem]";

const COPY_TEAL_CALLOUT_CLASS =
  "border border-[color:color-mix(in_srgb,var(--brand-accent-3)_42%,transparent)] bg-[color:color-mix(in_srgb,var(--brand-surface-panel)_88%,var(--brand-accent-3)_12%)]";

const COPY_COMPAT_CALLOUT_SHELL = `${COPY_COMPAT_SHELL_CLASS} ${COPY_TEAL_CALLOUT_CLASS}`;

const COPY_SKIPPED_CHIP_ROW_CLASS =
  "h-[3.25rem] overflow-hidden flex flex-wrap gap-1.5 items-start content-start";

const COPY_SKIPPED_CHIP_CLASS =
  "inline-flex items-center rounded-md border border-[color:color-mix(in_srgb,var(--brand-accent-3)_45%,transparent)] bg-[color:color-mix(in_srgb,var(--brand-accent-3)_16%,transparent)] px-2 py-0.5 text-[11px] font-headline uppercase tracking-wide text-slate-200";

function recipeLabelCount(recipe: OverlayRecipe): number {
  const raw = recipe.layout_json;
  if (raw && typeof raw === "object" && Array.isArray((raw as { labels?: unknown[] }).labels)) {
    return (raw as { labels: unknown[] }).labels.length;
  }
  return 0;
}

export default function CopyRecipeLayoutModal(props: Props) {
  const {
    open,
    onClose,
    accentHex,
    themeMode = "dark",
    currentRecipeId,
    currentRecipeName,
    sourceLabelCount,
    evaluateCopy,
    onCopied,
  } = props;

  const [mode, setMode] = useState<"existing" | "new">("existing");
  const [replaceAcknowledged, setReplaceAcknowledged] = useState(false);
  const [recipes, setRecipes] = useState<OverlayRecipe[]>([]);
  const [loadingRecipes, setLoadingRecipes] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedRecipeId, setSelectedRecipeId] = useState<number | null>(null);

  const [newName, setNewName] = useState("");
  const [newMedia, setNewMedia] = useState<CopyMediaKind>("movie");
  const [newLane, setNewLane] = useState<CopyLane>("placeholder");
  const [newVariant, setNewVariant] = useState<CopyVariant>("default");

  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setSaveError(null);
    setLoadError(null);
    setNewName(currentRecipeName ? `${currentRecipeName} (copy)` : "");
    let cancelled = false;
    setLoadingRecipes(true);
    void getOverlayRecipes()
      .then((list) => {
        if (cancelled) return;
        const others = list.filter((r) => (currentRecipeId != null ? r.id !== currentRecipeId : true));
        setRecipes(others);
        if (others.length > 0) {
          setSelectedRecipeId((prev) => (prev != null && others.some((r) => r.id === prev) ? prev : others[0].id));
        } else {
          setSelectedRecipeId(null);
          setMode("new");
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setLoadError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoadingRecipes(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, currentRecipeId, currentRecipeName]);

  useEffect(() => {
    setReplaceAcknowledged(false);
  }, [mode, selectedRecipeId, newMedia, newLane, newVariant]);

  const effectiveNewVariant: CopyVariant = newLane === "real" ? "default" : newVariant;
  const selectedRecipe = useMemo(
    () => recipes.find((r) => r.id === selectedRecipeId) ?? null,
    [recipes, selectedRecipeId],
  );

  const targetMeta = useMemo(() => {
    if (mode === "existing") {
      if (!selectedRecipe) return null;
      const destKind = (
        selectedRecipe.media_type === "tv" || selectedRecipe.media_type === "episode"
          ? selectedRecipe.media_type
          : "movie"
      ) as CopyMediaKind;
      return {
        profileKey: selectedRecipe.profile_key,
        kind: destKind,
        label: profileSummary(selectedRecipe.media_type, selectedRecipe.lane, selectedRecipe.variant),
        existingCount: recipeLabelCount(selectedRecipe),
        targetName: selectedRecipe.name,
      };
    }
    const profileKey = `${newMedia}.${newLane}.${effectiveNewVariant}`;
    return {
      profileKey,
      kind: newMedia,
      label: profileSummary(newMedia, newLane, effectiveNewVariant),
      existingCount: 0,
      targetName: newName.trim() || "New recipe",
    };
  }, [mode, selectedRecipe, newMedia, newLane, effectiveNewVariant, newName]);

  const preview = useMemo(() => {
    if (!targetMeta) return null;
    return evaluateCopy(targetMeta.profileKey, targetMeta.kind);
  }, [targetMeta, evaluateCopy]);

  if (!open) return null;

  async function handleSubmit() {
    if (!targetMeta || !preview) return;
    setSaving(true);
    setSaveError(null);
    try {
      if (mode === "existing") {
        if (!selectedRecipe) return;
        await updateOverlayRecipe(selectedRecipe, {
          layout_json: preview.profile as unknown as Record<string, unknown>,
        });
        const droppedNote =
          preview.droppedNames.length > 0
            ? ` (${preview.droppedNames.length} unsupported element${preview.droppedNames.length === 1 ? "" : "s"} removed)`
            : "";
        onCopied(`Copied layout to "${selectedRecipe.name}"${droppedNote}.`);
        onClose();
      } else {
        const trimmedName = newName.trim();
        if (!trimmedName) {
          setSaveError("Enter a name for the new recipe.");
          setSaving(false);
          return;
        }
        const created = await createOverlayRecipe({
          name: trimmedName,
          lane: newLane,
          media_type: newMedia,
          variant: effectiveNewVariant,
          enabled: true,
          layout_json: preview.profile as unknown as Record<string, unknown>,
        });
        const droppedNote =
          preview.droppedNames.length > 0
            ? ` (${preview.droppedNames.length} unsupported element${preview.droppedNames.length === 1 ? "" : "s"} removed)`
            : "";
        onCopied(`Created "${created.name}" (${targetMeta.label}) with copied layout${droppedNote}.`);
        onClose();
      }
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  const keptCount = preview ? preview.profile.labels.length : 0;
  const droppedNames = preview ? preview.droppedNames : [];
  const needsReplaceAck =
    mode === "existing" && Boolean(targetMeta) && (targetMeta?.existingCount ?? 0) > 0;
  const canSubmit =
    !saving &&
    Boolean(targetMeta) &&
    Boolean(preview) &&
    (mode === "existing" ? Boolean(selectedRecipe) : newName.trim().length > 0) &&
    (!needsReplaceAck || replaceAcknowledged);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm px-4"
      onClick={(e) => {
        if (e.target === e.currentTarget && !saving) onClose();
      }}
    >
      <div className="w-full max-w-lg rounded-2xl border border-[#424753]/40 bg-[#171c22] overflow-hidden shadow-2xl">
        <div className="px-5 py-4 border-b border-[#424753]/30">
          <h3 className="text-[18px] font-bold text-white font-headline">Copy layout to</h3>
          <p className="ui-field-description mt-1">
            Copy this recipe&apos;s elements and grayscale setting to another recipe or create a new recipe from it.
          </p>
        </div>

        <div className="px-5 py-4 space-y-4 max-h-[75vh] overflow-y-auto">
          <div className="inline-flex rounded-lg border border-[#424753]/40 bg-[#0b111b] p-0.5">
            <button
              type="button"
              onClick={() => setMode("existing")}
              className={`px-3 py-1.5 rounded-md text-[13px] font-headline uppercase tracking-wider transition-colors ${
                mode === "existing" ? "bg-white/10 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Existing recipe
            </button>
            <button
              type="button"
              onClick={() => setMode("new")}
              className={`px-3 py-1.5 rounded-md text-[13px] font-headline uppercase tracking-wider transition-colors ${
                mode === "new" ? "bg-white/10 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              New recipe
            </button>
          </div>

          {mode === "existing" ? (
            <div className="space-y-2">
              <label className="block text-[12px] font-headline uppercase tracking-wider text-slate-400">
                Destination recipe
              </label>
              {loadingRecipes ? (
                <p className="text-[13px] text-slate-400">Loading recipes…</p>
              ) : loadError ? (
                <p className="text-[13px] text-red-400">{loadError}</p>
              ) : recipes.length === 0 ? (
                <p className="text-[13px] text-slate-400">
                  No other overlay recipes exist yet. Switch to <strong>New recipe</strong> to create one.
                </p>
              ) : (
                <div className="max-h-52 overflow-y-auto rounded-lg border border-[#424753]/40 divide-y divide-[#424753]/25 bg-[#0b111b]">
                  {recipes.map((r) => {
                    const active = r.id === selectedRecipeId;
                    return (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => setSelectedRecipeId(r.id)}
                        className={`w-full px-3 py-2 text-left transition-colors ${
                          active ? "bg-white/10 text-white" : "text-slate-300 hover:bg-white/5"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="text-[13px] font-medium truncate">{r.name}</div>
                          <div className="text-[11px] text-slate-400">
                            {profileSummary(r.media_type, r.lane, r.variant)}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              <div>
                <label className="block text-[12px] font-headline uppercase tracking-wider text-slate-400 mb-1">
                  Recipe name
                </label>
                <input
                  type="text"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="e.g. Placeholder movies (coming soon)"
                  className="w-full rounded-lg border border-[#424753]/50 bg-[#0b111b] px-3 py-2 text-[13px] text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-[var(--brand-accent)]"
                />
              </div>

              <div className="space-y-2">
                <div className="text-[12px] font-headline uppercase tracking-wider text-slate-400">Profile</div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {(["movie", "tv", "episode"] as CopyMediaKind[]).map((k) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setNewMedia(k)}
                      className={`px-2.5 py-1 rounded-md text-[12px] font-headline uppercase tracking-wider border ${
                        newMedia === k
                          ? "border-[var(--brand-accent)] text-[var(--brand-accent)] bg-white/5"
                          : "border-[#424753]/40 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {mediaLabel(k)}
                    </button>
                  ))}
                  <span className="text-slate-600 px-1">·</span>
                  {(["placeholder", "real"] as CopyLane[]).map((l) => (
                    <button
                      key={l}
                      type="button"
                      onClick={() => setNewLane(l)}
                      className={`px-2.5 py-1 rounded-md text-[12px] font-headline uppercase tracking-wider border ${
                        newLane === l
                          ? "border-[var(--brand-accent)] text-[var(--brand-accent)] bg-white/5"
                          : "border-[#424753]/40 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {laneLabel(l)}
                    </button>
                  ))}
                  <span className="text-slate-600 px-1">·</span>
                  {(["default", "coming_soon"] as CopyVariant[]).map((v) => {
                    const disabled = newLane === "real" && v === "coming_soon";
                    const active = effectiveNewVariant === v;
                    return (
                      <button
                        key={v}
                        type="button"
                        disabled={disabled}
                        onClick={() => setNewVariant(v)}
                        className={`px-2.5 py-1 rounded-md text-[12px] font-headline uppercase tracking-wider border disabled:opacity-35 ${
                          active
                            ? "border-[var(--brand-accent)] text-[var(--brand-accent)] bg-white/5"
                            : "border-[#424753]/40 text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {variantLabel(v)}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          {targetMeta && preview ? (
            <div className="space-y-2">
              {droppedNames.length > 0 ? (
                <div className={COPY_COMPAT_CALLOUT_SHELL}>
                  <p className="min-h-[2.75rem] text-[13px] leading-snug text-slate-200">
                    <span className="font-semibold text-[color:var(--brand-accent-3)]">
                      {droppedNames.length} element{droppedNames.length === 1 ? " is" : "s are"} not supported
                    </span>{" "}
                    on {targetMeta.label} and will be removed:
                  </p>
                  <div className={COPY_SKIPPED_CHIP_ROW_CLASS}>
                    {droppedNames.map((name, idx) => (
                      <span key={`${name}-${idx}`} className={COPY_SKIPPED_CHIP_CLASS}>
                        {name}
                      </span>
                    ))}
                  </div>
                  <p className="ui-field-description-compact text-[12px]">
                    {keptCount} of {sourceLabelCount} element{sourceLabelCount === 1 ? "" : "s"} will be copied, plus
                    the grayscale setting.
                  </p>
                </div>
              ) : (
                <div className={COPY_COMPAT_CALLOUT_SHELL}>
                  <p className="min-h-[2.75rem] text-[13px] leading-snug text-slate-200">
                    <span className="font-semibold text-[color:var(--brand-accent-3)]">
                      All {sourceLabelCount} element{sourceLabelCount === 1 ? "" : "s"} are supported
                    </span>{" "}
                    on {targetMeta.label}, plus the grayscale setting.
                  </p>
                  <div className={COPY_SKIPPED_CHIP_ROW_CLASS} aria-hidden />
                  <p className="ui-field-description-compact text-[12px]">No elements will be removed.</p>
                </div>
              )}

              {mode === "existing" ? (
                <div className="min-h-[5.75rem]">
                  {targetMeta.existingCount > 0 ? (
                    <label
                      className={`flex cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2.5 ${COPY_TEAL_CALLOUT_CLASS}`}
                    >
                      <BrandCheckbox
                        checked={replaceAcknowledged}
                        onChange={setReplaceAcknowledged}
                        disabled={saving}
                        accentHex={accentHex}
                        themeMode={themeMode}
                        uncheckedSurface="accent3"
                        size="md"
                        ariaLabel="Confirm overwriting the destination overlay"
                      />
                      <span className="min-w-0 space-y-0.5">
                        <span className="block text-[13px] leading-snug font-semibold text-slate-100">
                          Overwrite{" "}
                          <span className="text-[color:var(--brand-accent-3)]">{targetMeta.targetName}</span> with the
                          overlay from{" "}
                          <span className="text-[color:var(--brand-accent-3)]">
                            {currentRecipeName?.trim() || "this recipe"}
                          </span>
                          .
                        </span>
                        <span className="block ui-field-description-compact text-[12px]">
                          <span className="font-semibold text-[var(--brand-accent)]">This cannot be undone.</span> Use
                          Export on the Overlays list to save an importable copy first.
                        </span>
                      </span>
                    </label>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}

          {saveError ? <p className="text-[13px] text-red-400">{saveError}</p> : null}
        </div>

        <div className="px-5 py-3 border-t border-[#424753]/30 flex justify-end gap-3">
          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            className="text-[14px] font-headline uppercase tracking-wider text-slate-400 hover:text-slate-200 disabled:opacity-40"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={!canSubmit}
            onClick={() => void handleSubmit()}
            className={`px-4 py-2 rounded-lg text-[14px] font-headline uppercase tracking-wider disabled:opacity-40 ${FG_ON_ACCENT_TEXT_CLASS}`}
            style={accentFilledStyle(accentHex)}
          >
            {saving ? "Copying…" : mode === "existing" ? "Copy to recipe" : "Create & copy"}
          </button>
        </div>
      </div>
    </div>
  );
}
