import { fetchJson, postJson, putJson } from "./client";

export type OverlayRecipeRemoveResult = {
  ok?: boolean;
  recipe_id?: number;
  deleted?: boolean;
  task_run_id?: number;
  target_count?: number;
  enqueued?: boolean;
  reason?: string;
};

export type OverlayLibraryAttachment = {
  id: number;
  recipe_id: number;
  server_type: string;
  section_id: number | string;
  section_type: string;
  library_title: string | null;
};

export type OverlayRecipe = {
  id: number;
  name: string;
  enabled: boolean;
  lane: "placeholder" | "real";
  media_type: string;
  variant: string;
  profile_key: string;
  layout_json: Record<string, unknown>;
  overlay_scope: string;
  overwrite_manual: boolean;
  include_seasons: boolean;
  legacy_profile_key: string | null;
  last_run_at: string | null;
  last_run_summary: Record<string, unknown> | null;
  attachments: OverlayLibraryAttachment[];
};

export async function createOverlayRecipe(payload: {
  name: string;
  lane: string;
  media_type: string;
  variant: string;
  enabled?: boolean;
  layout_json?: Record<string, unknown>;
  overlay_scope?: string;
}): Promise<OverlayRecipe> {
  const res = await fetchJson<{ recipe: OverlayRecipe }>("/api/overlay-recipes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      enabled: true,
      overwrite_manual: false,
      include_seasons: false,
      ...payload,
    }),
  });
  return res.recipe;
}

export async function fetchOverlayRecipe(recipeId: number): Promise<OverlayRecipe> {
  const data = await fetchJson<{ recipe: OverlayRecipe }>(`/api/overlay-recipes/${recipeId}`);
  return data.recipe;
}

export async function getOverlayRecipes(lane?: string): Promise<OverlayRecipe[]> {
  const qs = lane ? `?lane=${encodeURIComponent(lane)}` : "";
  const data = await fetchJson<{ recipes?: OverlayRecipe[] }>(`/api/overlay-recipes${qs}`);
  return data.recipes ?? [];
}

export type OverlayRecipeRunResult = {
  ok?: boolean;
  task_run_id?: number;
  summary?: { task_run_id?: number };
};

export type OverlayRecipeRevertResult = {
  ok?: boolean;
  task_run_id?: number;
  target_count?: number;
  enqueued?: boolean;
  skipped?: boolean;
  reason?: string;
  recipe_disabled?: boolean;
};

export async function runOverlayRecipe(recipeId: number): Promise<OverlayRecipeRunResult> {
  return postJson<OverlayRecipeRunResult>(`/api/overlay-recipes/${recipeId}/run`, {});
}

export async function deleteOverlayRecipe(recipeId: number): Promise<OverlayRecipeRemoveResult> {
  return fetchJson<OverlayRecipeRemoveResult>(`/api/overlay-recipes/${recipeId}`, {
    method: "DELETE",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ revert_overlays: true }),
  });
}

export async function revertOverlayRecipe(
  recipeId: number,
  options?: { disable_recipe?: boolean },
): Promise<OverlayRecipeRevertResult> {
  return postJson<OverlayRecipeRevertResult>(`/api/overlay-recipes/${recipeId}/revert`, {
    disable_recipe: Boolean(options?.disable_recipe),
  });
}

export async function updateOverlayRecipe(
  recipe: OverlayRecipe,
  patch: Partial<Pick<OverlayRecipe, "name" | "enabled" | "layout_json" | "overlay_scope" | "overwrite_manual" | "include_seasons">>,
): Promise<OverlayRecipe> {
  const data = await putJson<{ recipe: OverlayRecipe }>(`/api/overlay-recipes/${recipe.id}`, {
    name: patch.name ?? recipe.name,
    enabled: patch.enabled ?? recipe.enabled,
    lane: recipe.lane,
    media_type: recipe.media_type,
    variant: recipe.variant,
    layout_json: patch.layout_json ?? recipe.layout_json ?? { labels: [], grayscale: false },
    overlay_scope: patch.overlay_scope ?? recipe.overlay_scope,
    overwrite_manual: patch.overwrite_manual ?? recipe.overwrite_manual,
    include_seasons: patch.include_seasons ?? recipe.include_seasons,
  });
  return data.recipe;
}

export type OverlayExportBundle = {
  format: string;
  format_version: number;
  exported_at: string;
  overlays: Array<Record<string, unknown>>;
};

export async function exportOverlays(ids: number[]): Promise<OverlayExportBundle> {
  return fetchJson<OverlayExportBundle>("/api/overlay-recipes/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
}

export async function importOverlays(
  payload: unknown,
): Promise<{ created_count: number; errors: Array<{ name: string; error: string }> }> {
  const data = await fetchJson<{
    created_count: number;
    errors: Array<{ name: string; error: string }>;
  }>("/api/overlay-recipes/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ payload }),
  });
  return { created_count: data.created_count ?? 0, errors: data.errors ?? [] };
}

export async function detachOverlayLibrary(
  serverType: string,
  sectionId: string | number,
  recipeId?: number,
): Promise<void> {
  const params = new URLSearchParams({
    server_type: serverType,
    section_id: String(sectionId),
  });
  if (recipeId != null) {
    params.set("recipe_id", String(recipeId));
  }
  await postJson(`/api/overlay-recipes/detach?${params.toString()}`, {});
}

export type AttachableLibrary = {
  server_type: string;
  section_id: number | string;
  section_type: string;
  title?: string;
  library_title?: string;
};

export async function getAttachableLibraries(recipeId: number): Promise<AttachableLibrary[]> {
  const data = await fetchJson<{ libraries?: AttachableLibrary[] }>(
    `/api/overlay-recipes/${recipeId}/attachable-libraries`,
  );
  return data.libraries ?? [];
}

export function overlayLibraryKey(lib: { server_type: string; section_id: string | number }): string {
  const st = String(lib.server_type || "plex")
    .trim()
    .toLowerCase();
  const raw = String(lib.section_id ?? "").trim();
  const sid = /^\d+$/.test(raw) ? String(parseInt(raw, 10)) : raw;
  return `${st}:${sid}`;
}

export async function attachLibraries(
  recipeId: number,
  libraries: AttachableLibrary[],
  options?: { replace?: boolean },
): Promise<OverlayRecipe> {
  const data = await postJson<{ recipe: OverlayRecipe }>(`/api/overlay-recipes/${recipeId}/attach`, {
    libraries: libraries.map((lib) => ({
      server_type: lib.server_type,
      section_id: lib.section_id,
      section_type: lib.section_type,
      title: lib.title ?? lib.library_title,
    })),
    replace: options?.replace ?? false,
  });
  return data.recipe;
}

function attachableLibraryPayload(lib: AttachableLibrary): AttachableLibrary {
  return {
    server_type: lib.server_type,
    section_id: lib.section_id,
    section_type: lib.section_type,
    title: lib.title ?? lib.library_title,
    library_title: lib.library_title ?? lib.title,
  };
}

/** Set attachments to exactly the selected libraries (one validated API sync). */
export async function setOverlayLibraries(
  recipe: OverlayRecipe,
  libraries: AttachableLibrary[],
): Promise<OverlayRecipe> {
  const data = await putJson<{ recipe: OverlayRecipe }>(`/api/overlay-recipes/${recipe.id}/libraries`, {
    libraries: libraries.map(attachableLibraryPayload),
  });
  return data.recipe;
}