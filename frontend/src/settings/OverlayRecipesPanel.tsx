import { useCallback, useEffect, useState } from "react";
import type { ThemeMode } from "../brandTypes";
import {
  attachLibraries,
  detachOverlayLibrary,
  getAttachableLibraries,
  getOverlayRecipes,
  revertOverlayRecipe,
  runOverlayRecipe,
  updateOverlayRecipe,
  type AttachableLibrary,
  type OverlayRecipe,
} from "../api/overlayRecipes";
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
  const [busyId, setBusyId] = useState<number | null>(null);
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
    try {
      await runOverlayRecipe(recipeId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  };

  const onRevert = async (recipeId: number) => {
    setBusyId(recipeId);
    try {
      await revertOverlayRecipe(recipeId);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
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

  return (
    <div className="space-y-4">
      {error ? <p className="text-sm text-red-500">{error}</p> : null}
      <p className="text-sm opacity-80">
        Each recipe is a saved layout plus the libraries it applies to. Design layouts in Poster overlays above, then
        attach libraries here and use Run now. Global timing is under Settings → Library sync → Overlay recipes sync
        schedule.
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
                  {recipe.lane === "real" ? (
                    <button
                      type="button"
                      className="text-sm px-3 py-1.5 rounded-md border border-white/15 hover:bg-white/5 disabled:opacity-50"
                      disabled={isBusy || attachments.length === 0}
                      onClick={() => void onRevert(recipe.id)}
                    >
                      Revert
                    </button>
                  ) : null}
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