import { useCallback, useEffect, useState } from "react";
import type { ThemeMode } from "../brandTypes";
import {
  attachLibraries,
  deleteOverlayRecipe,
  detachOverlayLibrary,
  getAttachableLibraries,
  getOverlayRecipes,
  revertOverlayRecipe,
  runOverlayRecipe,
  updateOverlayRecipe,
  type AttachableLibrary,
  type OverlayRecipe,
} from "../api/overlayRecipes";
import { ConfirmModal } from "../ConfirmModal";
import {
  overlayRecipeDeleteConfirmMessage,
  overlayRecipeRevertConfirmMessage,
} from "../overlays/overlayRecipeRevertMessage";
import { ToggleSwitch } from "../ToggleSwitch";

function laneLabel(lane: string): string {
  return lane === "real" ? "Real library" : "Placeholder";
}

function typeLabel(recipe: OverlayRecipe): string {
  const media = recipe.media_type === "episode" ? "Episodes" : recipe.media_type === "tv" ? "TV" : "Movies";
  const variant = recipe.variant === "coming_soon" ? "Coming soon" : "Released";
  return `${media} · ${variant}`;
}

export function OverlayRecipesPanel(props: { accentHex: string; theme?: ThemeMode }) {
  const accentHex = props.accentHex;
  const [recipes, setRecipes] = useState<OverlayRecipe[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [revertConfirm, setRevertConfirm] = useState<OverlayRecipe | null>(null);
  const [revertConfirmError, setRevertConfirmError] = useState<string | null>(null);
  const [revertDisableRecipe, setRevertDisableRecipe] = useState(false);
  const [reverting, setReverting] = useState(false);
  const [deleteConfirm, setDeleteConfirm] = useState<OverlayRecipe | null>(null);
  const [deleteConfirmError, setDeleteConfirmError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [attachOptions, setAttachOptions] = useState<Record<number, AttachableLibrary[]>>({});

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRecipes(await getOverlayRecipes());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const onToggle = async (recipe: OverlayRecipe, enabled: boolean) => {
    setBusyId(recipe.id);
    try {
      await updateOverlayRecipe(recipe, { enabled });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onRun = async (recipeId: number) => {
    setBusyId(recipeId);
    setStatus(null);
    setError(null);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await runOverlayRecipe(recipeId);
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      const taskRunId = out.task_run_id ?? out.summary?.task_run_id;
      if (taskRunId) {
        setStatus("Run queued. Watch the sidebar pill or Activity → Tasks for progress.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const confirmDelete = async () => {
    if (!deleteConfirm) return;
    const recipeId = deleteConfirm.id;
    setDeleting(true);
    setBusyId(recipeId);
    setStatus(null);
    setError(null);
    setDeleteConfirmError(null);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await deleteOverlayRecipe(recipeId);
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      setDeleteConfirm(null);
      if (out.task_run_id && (deleteConfirm.attachments ?? []).length > 0) {
        setStatus(
          `Overlay removed. Revert queued for ${out.target_count ?? "attached"} item(s). Watch Activity → Tasks.`,
        );
      } else {
        setStatus("Overlay removed.");
      }
      await reload();
    } catch (e) {
      setDeleteConfirmError(e instanceof Error ? e.message : String(e));
    } finally {
      setDeleting(false);
      setBusyId(null);
    }
  };

  const confirmRevert = async () => {
    if (!revertConfirm) return;
    const recipeId = revertConfirm.id;
    setReverting(true);
    setBusyId(recipeId);
    setStatus(null);
    setError(null);
    setRevertConfirmError(null);
    window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
    try {
      const out = await revertOverlayRecipe(recipeId, { disable_recipe: revertDisableRecipe });
      window.dispatchEvent(new Event("placeholdarr:tasks-poke"));
      setRevertConfirm(null);
      setRevertConfirmError(null);
      setRevertDisableRecipe(false);
      if (out.recipe_disabled) {
        await reload();
      }
      if (out.task_run_id) {
        setStatus(
          out.enqueued
            ? `Revert queued for ${out.target_count ?? "attached"} item(s). Watch the sidebar pill or Activity → Tasks.`
            : "Revert finished (nothing to remove).",
        );
      }
    } catch (e) {
      setRevertConfirmError(e instanceof Error ? e.message : String(e));
    } finally {
      setReverting(false);
      setBusyId(null);
    }
  };

  const loadAttachOptions = async (recipeId: number) => {
    setBusyId(recipeId);
    try {
      const libs = await getAttachableLibraries(recipeId);
      setAttachOptions((prev) => ({ ...prev, [recipeId]: libs }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onAttach = async (recipeId: number, lib: AttachableLibrary) => {
    setBusyId(recipeId);
    try {
      await attachLibraries(recipeId, [lib]);
      await reload();
      setAttachOptions((prev) => {
        const next = { ...prev };
        delete next[recipeId];
        return next;
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onDetach = async (recipeId: number, serverType: string, sectionId: string | number) => {
    setBusyId(-1);
    try {
      await detachOverlayLibrary(serverType, sectionId, recipeId);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  if (loading) {
    return <p className="text-sm opacity-70">Loading overlay recipes…</p>;
  }

  const themeMode = props.theme ?? "dark";

  return (
    <div className="space-y-4">
      {deleteConfirm ? (
        <ConfirmModal
          title="Remove overlay?"
          message={overlayRecipeDeleteConfirmMessage(deleteConfirm)}
          error={deleteConfirmError}
          confirmLabel={deleting ? "Removing…" : "Remove"}
          cancelLabel="Cancel"
          accentHex={accentHex}
          themeMode={themeMode}
          onCancel={() => {
            if (deleting) return;
            setDeleteConfirm(null);
            setDeleteConfirmError(null);
          }}
          onConfirm={() => {
            if (deleting) return;
            void confirmDelete();
          }}
        />
      ) : null}
      {revertConfirm ? (
        <ConfirmModal
          title="Revert overlays?"
          message={overlayRecipeRevertConfirmMessage(revertConfirm)}
          error={revertConfirmError}
          confirmLabel={reverting ? "Reverting…" : "Revert"}
          cancelLabel="Cancel"
          accentHex={accentHex}
          themeMode={themeMode}
          onCancel={() => {
            if (reverting) return;
            setRevertConfirm(null);
            setRevertConfirmError(null);
            setRevertDisableRecipe(false);
          }}
          onConfirm={() => {
            if (reverting) return;
            void confirmRevert();
          }}
        >
          <label className="mt-3 flex cursor-pointer items-start gap-2 text-[14px] text-neutral-400">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={revertDisableRecipe}
              disabled={reverting}
              onChange={(e) => setRevertDisableRecipe(e.target.checked)}
            />
            <span>Also disable this overlay so scheduled syncs do not re-apply it</span>
          </label>
        </ConfirmModal>
      ) : null}
      {status ? <p className="mb-2 text-sm text-neutral-500 dark:text-neutral-400">{status}</p> : null}
      {error ? <p className="text-sm text-red-500">{error}</p> : null}
      <p className="text-sm opacity-80">
        Each recipe is a saved layout plus the libraries it applies to. Design layouts in Poster overlays above, then
        attach libraries here and use Run now. Global timing is under Settings → Library sync → Overlay recipes sync
        schedule.
      </p>
      <p className="text-sm opacity-70">
        Placeholder delivery: Plex Coming Soon uses folder posters (sidecar) to limit Plex upload growth. Jellyfin, Emby,
        and all Released placeholders upload the composited image to the server API so each player sees its own poster on
        shared folders. Emby or Jellyfin library refresh with replace images can overwrite API posters.
      </p>
      <ul className="divide-y divide-white/10 rounded-lg border border-white/10">
        {recipes.map((recipe) => {
          const attachments = recipe.attachments ?? [];
          const isBusy = busyId === recipe.id;
          return (
            <li key={recipe.id} className="px-4 py-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="font-medium">{recipe.name}</p>
                  <p className="text-xs opacity-70">
                    {laneLabel(recipe.lane)} · {typeLabel(recipe)} · {recipe.profile_key}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <ToggleSwitch
                    checked={recipe.enabled}
                    onChange={(v) => void onToggle(recipe, v)}
                    disabled={isBusy}
                    accentHex={accentHex}
                  />
                  <button
                    type="button"
                    className="text-sm px-3 py-1.5 rounded-md border border-white/15 hover:bg-white/5 disabled:opacity-50"
                    disabled={isBusy || !recipe.enabled || attachments.length === 0}
                    onClick={() => void onRun(recipe.id)}
                  >
                    Run now
                  </button>
                  <button
                    type="button"
                    className="text-sm px-3 py-1.5 rounded-md border border-white/15 hover:bg-white/5 disabled:opacity-50"
                    disabled={isBusy || attachments.length === 0}
                    onClick={() => {
                      setRevertDisableRecipe(false);
                      setRevertConfirm(recipe);
                    }}
                  >
                    Revert
                  </button>
                  <button
                    type="button"
                    className="text-sm px-3 py-1.5 rounded-md border border-red-500/40 text-red-400 hover:bg-red-500/10 disabled:opacity-50"
                    disabled={isBusy}
                    onClick={() => {
                      setDeleteConfirmError(null);
                      setDeleteConfirm(recipe);
                    }}
                  >
                    Remove
                  </button>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  className="text-xs px-2 py-1 rounded border border-white/15 hover:bg-white/5 disabled:opacity-50"
                  disabled={isBusy}
                  onClick={() => void loadAttachOptions(recipe.id)}
                >
                  Attach library…
                </button>
                {attachOptions[recipe.id]?.length ? (
                  <select
                    className="text-xs rounded border border-white/15 bg-transparent px-2 py-1 max-w-xs"
                    defaultValue=""
                    onChange={(e) => {
                      const idx = Number(e.target.value);
                      const lib = attachOptions[recipe.id]?.[idx];
                      if (lib) void onAttach(recipe.id, lib);
                      e.target.value = "";
                    }}
                  >
                    <option value="" disabled>
                      Choose library
                    </option>
                    {attachOptions[recipe.id].map((lib, i) => (
                      <option key={`${lib.server_type}-${lib.section_id}`} value={String(i)}>
                        {(lib.title || lib.library_title || lib.section_id) + ` (${lib.server_type})`}
                      </option>
                    ))}
                  </select>
                ) : null}
              </div>
              {attachments.length === 0 ? (
                <p className="text-xs opacity-60">No libraries attached.</p>
              ) : (
                <ul className="flex flex-wrap gap-2">
                  {attachments.map((att) => (
                    <li
                      key={att.id}
                      className="text-xs rounded-full px-2 py-1 bg-white/10 flex items-center gap-2"
                    >
                      <span>
                        {att.library_title || att.section_id} ({att.server_type})
                      </span>
                      <button
                        type="button"
                        className="opacity-70 hover:opacity-100"
                        title="Detach library"
                        disabled={busyId !== null}
                        onClick={() => void onDetach(recipe.id, att.server_type, att.section_id)}
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ul>
      {recipes.length === 0 ? <p className="text-sm opacity-70">No overlay recipes yet.</p> : null}
    </div>
  );
}