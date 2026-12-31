import type { OverlayRecipe } from "../api/overlayRecipes";

/** Human scope for confirm copy (Released vs Coming soon, media, lane). */
export function overlayRecipeRevertScopeLabel(recipe: OverlayRecipe): string {
  const variant = recipe.variant === "coming_soon" ? "Coming soon" : "Released";
  const media =
    recipe.media_type === "episode"
      ? "episodes"
      : recipe.media_type === "tv"
        ? "TV shows"
        : "movies";
  const lane = recipe.lane === "real" ? "real library" : "placeholder";
  return `${variant} ${media} (${lane})`;
}

export function overlayRecipeDeleteConfirmMessage(recipe: OverlayRecipe): string {
  const name = recipe.name.trim() || `Overlay ${recipe.id}`;
  const scope = overlayRecipeRevertScopeLabel(recipe);
  const attached = (recipe.attachments ?? []).length;
  if (attached > 0) {
    return (
      `Remove "${name}" from Placeholdarr? This will revert ${scope} overlays on attached libraries ` +
      `to restore poster art for affected titles, then delete the overlay recipe. This cannot be undone.`
    );
  }
  return `Remove "${name}" from Placeholdarr? This deletes the overlay recipe. This cannot be undone.`;
}

export function overlayRecipeRevertConfirmMessage(recipe: OverlayRecipe): string {
  const name = recipe.name.trim() || `Overlay ${recipe.id}`;
  const scope = overlayRecipeRevertScopeLabel(recipe);
  return (
    `Remove Placeholdarr overlays from the libraries attached to "${name}" ` +
    `and restore poster art for titles that had this recipe applied. ` +
    `Only ${scope} overlays from this recipe are reverted; other items and other recipes in those libraries are not changed.`
  );
}