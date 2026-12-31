"""HTTP routes for the poster / thumb grid layout designer."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from services.poster_layouts import (
    PROFILE_KEYS,
    changed_profile_keys,
    ensure_layouts_persisted,
    get_layout_doc,
    layout_art_targets_from_changed_profiles,
    layout_fingerprint,
    normalize_doc,
    reload_layout_cache,
    reset_profile_to_seed,
    save_layout_doc,
    serialize_layout_catalog,
)

router = APIRouter(prefix="/api/settings/poster-layouts", tags=["poster-layouts"])

_VALID_APPLY_SCOPES = {"now", "next_full_sync", "future"}
_DEFAULT_APPLY_SCOPE = "next_full_sync"


@router.get("")
async def get_poster_layouts():
    """Return layout catalog (profiles, tokens, grids) for the designer."""
    ensure_layouts_persisted()
    return JSONResponse(content={"ok": True, **serialize_layout_catalog()})


@router.put("")
async def put_poster_layouts(request: Request):
    """Persist layout profiles and optionally enqueue a full-library art refresh."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")

    profiles_in = body.get("profiles")
    if profiles_in is None and isinstance(body.get("doc"), dict):
        profiles_in = (body.get("doc") or {}).get("profiles")
    if not isinstance(profiles_in, dict):
        raise HTTPException(status_code=400, detail="profiles is required")

    apply_scope_raw = body.get("apply_scope", _DEFAULT_APPLY_SCOPE)
    apply_scope = (
        str(apply_scope_raw).strip().lower()
        if isinstance(apply_scope_raw, str)
        else _DEFAULT_APPLY_SCOPE
    )
    if apply_scope not in _VALID_APPLY_SCOPES:
        apply_scope = _DEFAULT_APPLY_SCOPE

    def _persist_and_apply() -> dict[str, Any]:
        prior = get_layout_doc()
        prior_fp = layout_fingerprint(prior)
        normalized = normalize_doc(
            {
                "version": body.get("version"),
                "profiles": profiles_in,
                "format_badge_pack": body.get("format_badge_pack"),
                "art_library_synced": body.get("art_library_synced"),
            },
            seed_if_empty=False,
        )
        # Preserve migration flag across designer saves (not part of the PUT body).
        normalized["art_library_synced"] = bool(prior.get("art_library_synced"))
        saved = save_layout_doc(normalized)
        changed_keys = changed_profile_keys(prior, saved)
        changed = bool(changed_keys) or layout_fingerprint(saved) != prior_fp
        layout_art = layout_art_targets_from_changed_profiles(
            changed_keys, doc=saved, availability="placeholder"
        )
        real_layout_art = layout_art_targets_from_changed_profiles(
            changed_keys, doc=saved, availability="real"
        )

        backfill: dict[str, Any] = {"ok": True, "enqueued": False, "scope": apply_scope}
        real_backfill: dict[str, Any] = {"ok": True, "enqueued": False}
        if changed and real_layout_art.get("kinds"):
            from services.source_of_truth.real_art_reconciler import execute_real_art_apply_scope

            real_out = execute_real_art_apply_scope(
                apply_scope=apply_scope,
                layout_art=real_layout_art,
                source="settings_save:poster_layouts",
            )
            real_backfill = dict(real_out)
        if changed and layout_art.get("kinds"):
            from services.overlay_recipes import ensure_overlay_recipes_migrated, list_recipes, run_overlay_recipe

            ensure_overlay_recipes_migrated()
            changed_set = {str(k) for k in changed_keys}
            recipe_runs: list[dict[str, Any]] = []
            for row in list_recipes(lane="placeholder"):
                if not row.get("enabled") or not row.get("attachments"):
                    continue
                legacy = str(row.get("legacy_profile_key") or "").strip()
                if legacy and legacy not in changed_set:
                    continue
                if apply_scope == "future":
                    continue
                if apply_scope == "next_full_sync":
                    from services.source_of_truth.placeholder_refresh import merge_pending_intent

                    merge_pending_intent(art=True, art_scope="all", layout_art=layout_art, source="settings_save:poster_layouts")
                    backfill = {
                        "ok": True,
                        "enqueued": False,
                        "scope": apply_scope,
                        "pending": True,
                        "changed_profiles": changed_keys,
                        "layout_art": layout_art,
                    }
                    break
                recipe_runs.append(run_overlay_recipe(int(row["id"]), trigger="scheduled"))
            else:
                backfill = {
                    "ok": True,
                    "enqueued": bool(recipe_runs),
                    "scope": apply_scope,
                    "pending": apply_scope == "next_full_sync",
                    "changed_profiles": changed_keys,
                    "layout_art": layout_art,
                    "recipe_runs": recipe_runs,
                }

        return {
            "ok": True,
            "changed": changed,
            "changed_profiles": changed_keys,
            "apply_scope": apply_scope,
            "backfill": backfill,
            "real_backfill": real_backfill,
            **serialize_layout_catalog(),
        }

    # Sync DB + enqueue must not block the uvicorn event loop (one worker).
    payload = await asyncio.to_thread(_persist_and_apply)
    return JSONResponse(content=payload)


@router.get("/preview-art")
async def poster_layout_preview_art(
    kind: str = "movie",
    tmdb_id: int | None = None,
    random: bool = False,
):
    """Resolve designer board art from a TMDB id or a random library title.

    ``kind`` is ``movie``, ``series``/``tv``, or ``episode`` (episode uses stills).
    """
    from services.poster_layout_preview_art import resolve_from_tmdb, resolve_random_from_library

    want = str(kind or "movie").strip().lower()
    if want in {"tv", "show"}:
        want = "series"
    if random:
        result = resolve_random_from_library(kind=want)
    elif tmdb_id is not None:
        result = resolve_from_tmdb(kind=want, tmdb_id=int(tmdb_id))
    else:
        return JSONResponse(
            {"ok": False, "message": "Provide tmdb_id or set random=true"},
            status_code=400,
        )
    status = 200 if result.get("ok") else 404
    if result.get("message") and "not configured" in str(result.get("message")).lower():
        status = 400
    return JSONResponse(content=result, status_code=status)


@router.post("/reset/{profile_key}")
async def reset_poster_layout_profile(profile_key: str):
    """Reset one profile to the legacy-seeded default layout."""
    from services.poster_layouts import _LEGACY_PROFILE_KEY_MAP

    key = _LEGACY_PROFILE_KEY_MAP.get(str(profile_key or "").strip(), str(profile_key or "").strip())
    if key not in PROFILE_KEYS:
        raise HTTPException(status_code=404, detail=f"Unknown profile: {key}")
    try:
        reset_profile_to_seed(key)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown profile: {key}") from None
    return JSONResponse(content={"ok": True, **serialize_layout_catalog()})


@router.post("/reload")
async def reload_poster_layouts():
    """Force cache reload (tests / ops)."""
    reload_layout_cache()
    return JSONResponse(content={"ok": True, **serialize_layout_catalog()})


@router.get("/format-badge-packs")
async def list_format_badge_packs():
    from services.format_badge_packs import serialize_packs_catalog

    return JSONResponse(content={"ok": True, **serialize_packs_catalog()})


@router.get("/format-badge-packs/{pack_id}/{family}/{filename}")
async def get_format_badge_pack_asset(pack_id: str, family: str, filename: str):
    from services.format_badge_keys import KEYS_BY_FAMILY
    from services.format_badge_packs import resolve_badge_asset_path

    fam = str(family or "").strip().lower()
    if fam not in KEYS_BY_FAMILY:
        raise HTTPException(status_code=404, detail="Unknown family")
    name = str(filename or "").strip()
    if not name.endswith(".png") or "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="Invalid filename")
    key = name[:-4]
    if key.endswith("_custom"):
        key = key[: -len("_custom")]
    path = resolve_badge_asset_path(pack_id, fam, key)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Asset not found")
    return FileResponse(path, media_type="image/png")
