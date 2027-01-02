# Real Media Poster Overlays

Design reference for placeholder disk art, real-library API overlays, and overlay recipes on `feature/real-library-overlays` (and follow-on releases).

Earlier phases (1 to 4) shipped player-first real overlays, Jellyfin/Emby parity, Horizon 1 placeholder library IDs, and the overlay recipe Control/Studio split. This document records **Phase 5 (completed)** and **Phase 6 (next)**.

---

## Phase 5: Recipe-ID unification, primary poster source, and smart sync (completed)

Goal: retire the legacy 12-slot `PLACEHOLDER_POSTER_LAYOUTS` matrix on hot paths, run placeholder and real overlays through the same `recipe_id` + library-attachment model, and align base poster sourcing between placeholders and real libraries.

### 5a: Multi-slot library attachments

- Migration [`0043_overlay_attachment_slot_uniqueness.py`](../../alembic/versions/0043_overlay_attachment_slot_uniqueness.py): unique slot `(server_type, section_id, lane, media_type, variant)` on `overlay_library_attachment`.
- One placeholder library can attach **Released**, **Coming Soon**, and **Episode** recipes at the same time; real libraries can attach multiple real recipes per section when slots differ.
- Attach/detach in [`services/overlay_recipes.py`](../../services/overlay_recipes.py) scopes conflicts to the matching slot.

### 5b: Recipe-ID compose, determination, and scoped enqueue

- [`services/placeholder_overlay_recipe.py`](../../services/placeholder_overlay_recipe.py): resolve `recipe_id` per placeholder from folder + slot (media type + default vs coming soon), `bind_recipe_context_for_placeholder`, and `enqueue_placeholder_overlays_for_ids` (group by recipe).
- [`services/art_determine_context.py`](../../services/art_determine_context.py): `bind_overlay_recipe` so fingerprints use `profile_body_for_recipe` instead of the global layout doc alone.
- [`services/source_of_truth/placeholder_art_reconciler.py`](../../services/source_of_truth/placeholder_art_reconciler.py): determination binds per-placeholder recipe when no global `recipe_id` is passed; bake jobs carry `layout_art.recipe_id`.
- Real collect: [`_merge_real_library_attachments`](../../services/source_of_truth/real_art_reconciler.py) keeps **all** recipes per section; `_pick_real_recipe_attachment` / `_real_lib_recipe_context` choose recipe + variant per title (movie vs tv).
- Overlay migration V2: selective upsert from `PLACEHOLDER_POSTER_LAYOUTS` via `should_migrate_profile_to_overlay`; prune empty auto-seeds without wiping user recipes.

### 5c: Smart bulk overlay sync

- Manual and scheduled **Overlay sync** runs with determination enabled (`skip_determination=False`) so unchanged sidecars and unchanged real fingerprints are skipped.
- Per-recipe **Run now** in Control uses the same determination path.

### 5d: Legacy refresh art removal and single-title refresh

- Standalone **Refresh art** task/phase and UI entry points removed; overlay sync is the bulk art path.
- Library **Refresh placeholder** ([`entity_reconcile.py`](../../services/source_of_truth/entity_reconcile.py)) runs recipe-scoped overlay enqueue via attached `recipe_id` (delivery routing deferred to Phase 6).

### 5e: Rewired legacy art hooks

- Materializer, policy, calendar Coming Soon art, full sync tail, status orchestrator, and layout save paths enqueue **recipe-scoped** overlay jobs instead of blind global `layout_art.kinds` sweeps.
- Calendar Coming Soon: `determine_art_refresh_ids` with per-placeholder recipe binding; enqueue via `enqueue_placeholder_overlays_for_ids` so each batch carries the correct `layout_art`.
- New episode materialization binds overlay recipe context before inline `ensure_series_art` / `ensure_episode_still_art`.

### 5f: Global primary poster source (same branch)

- Setting `POSTER_PRIMARY_SOURCE` (`arr` | `tmdb` | `player`) on [`/posters/language`](../../frontend/src/App.tsx) with startup migration in [`services/app_config.py`](../../services/app_config.py).
- [`services/poster_primary_source.py`](../../services/poster_primary_source.py): shared fallback order for placeholders, real non-Arr resolve, episode stills, and season copy logic (`iter_catalog_primary_poster_urls` / `append_primary_poster_candidates`).
- Real revert: snapshot original, then restore base art using **current** primary-source order (not a frozen historical URL list).

### 5g: Real overlay hardening (same branch)

- Apply path passes `recipe_id` and `overwrite_manual` on targets; fingerprints include profile body via [`real_art_compose.py`](../../services/real_art_compose.py).
- Revert refactor: `iter_clean_revert_source_candidates` walks policy-order sources and skips overlay-hash matches.

### Tests (Phase 5)

- [`tests/test_phase5_poster_primary_and_recipes.py`](../../tests/test_phase5_poster_primary_and_recipes.py): primary-source order, multi-recipe library merge, recipe pick per slot, season source chain.
- Existing overlay and Horizon 1 tests remain; migration test updated for V2 `created` counter.

### Explicitly not in Phase 5

- Post-compose **delivery split** (Plex CS sidecar vs Emby/JF API): Phase 6.
- JF/Emby post-upload library refresh after real overlay upload: tracked separately (#258).
- Real-library Coming Soon overlays in UI: still disabled (real lane uses released-only profiles).

---

## Phase 6: Placeholder delivery split (sidecar vs API) (shipped on branch)

Today, **all** placeholder overlay output is written to **disk sidecars** (`poster.jpg`, `folder.jpg`, season/episode thumbs) with `.meta` fingerprints, regardless of server type. Real libraries already use **API upload** with `real_media_art_state`.

Phase 6 keeps a **single compose step** (`recipe_id` → Pillow JPEG) and adds a **delivery router** after compose.

```mermaid
flowchart LR
    Compose["Recipe compose (recipe_id)"] --> Router{"Delivery router"}
    Router -->|"Plex + Coming Soon"| Sidecar["Disk sidecar + metadata refresh"]
    Router -->|"Emby/JF + Coming Soon"| ApiCS["Server API upload"]
    Router -->|"Released placeholders (all players)"| ApiRel["API upload + optional sidecar hygiene"]
```

### 6a: Delivery router and per-server state

- **Plex Coming Soon**: continue sidecar-only delivery to avoid cumulative Plex `Metadata/Uploads` bloat; keep existing `.meta` skip logic.
- **Emby and Jellyfin Coming Soon**: upload composited JPEG via existing JF/Emby real-art adapters (shared folders, per-server poster on the item).
- **Released placeholders (Plex, Jellyfin, Emby)**: API upload with fingerprint state keyed by `(server_type, section_id, rating_key or path key, recipe_id)` analogous to `real_media_art_state`, skipping unchanged uploads.
- Implementation: [`services/placeholder_art_delivery.py`](../../services/placeholder_art_delivery.py) routes delivery; API path reuses `upload_poster_jpeg` and `real_media_art_state` (`entity_type` `placeholder_movie` / `placeholder_series`) for fingerprint skip.
- Wired after compose in [`placeholder_art_reconciler.py`](../../services/source_of_truth/placeholder_art_reconciler.py) bake jobs and [`entity_reconcile.py`](../../services/source_of_truth/entity_reconcile.py) single-title refresh (fresh DB session for API delivery).

### 6b: Coming Soon to Released transitions and ordering

- On status transition from Coming Soon to Released: remove or replace stale CS sidecar art on disk; trigger Released API delivery where configured.
- When one folder serves Plex and Emby/JF for Coming Soon: write Plex sidecar **before** Emby/JF API upload to avoid races on shared paths.
- Short Control copy on placeholder recipes explaining Plex CS vs API delivery (no extra user toggle required in v1).

### 6c: Tests and frontend build

- Unit tests: router table (server × variant × released/CS), CS→Released cleanup, fingerprint skip on API path, ordering when multiple servers share a folder.
- Rebuild `frontend/dist` after any Phase 6 UI copy.

---

## Phase 7: Universal overlay revert (all lanes and variants)

Recipe-scoped revert for real libraries (API) and placeholders (disk sidecars plus Emby/JF/Plex API rows in `real_media_art_state`). Coming Soon vs Released are gated by calendar state and recipe `variant`. One `real_art_refresh` task run (`or_rev:{id}`) coordinates `real_art_revert` and `placeholder_art_revert` worker jobs. UI: Revert on every overlay row, scope-aware confirm copy, optional disable recipe on revert.

## Phase 8 (later)

- Opt-in real episode thumbs (`episode.real.*`), arted 4K/HDR badges, optional library map lens, expanded TV ratings.
- Combined libraries (#243) remain out of scope.