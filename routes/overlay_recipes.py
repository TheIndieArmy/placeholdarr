"""Overlay recipe CRUD, library attachments, and manual runs."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.logger import logger
from services.overlay_recipes import (
    attach_libraries,
    create_recipe,
    detach_library,
    get_recipe,
    list_attachable_libraries,
    list_recipes,
    remove_overlay_recipe,
    revert_overlay_recipe,
    sync_recipe_layout_to_legacy_doc,
    sync_recipe_libraries,
    update_recipe,
)
from services.postgres.models import OverlayRecipe
from services.postgres.db import session_scope

router = APIRouter()


class RecipePayload(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    lane: str = "placeholder"
    media_type: str = "movie"
    variant: str = "default"
    layout_json: dict[str, Any] = Field(default_factory=dict)
    overlay_scope: str = "arr_catalog"
    overwrite_manual: bool = False
    include_seasons: bool = False


class AttachPayload(BaseModel):
    libraries: list[dict[str, Any]] = Field(default_factory=list)
    replace: bool = True


class SyncLibrariesPayload(BaseModel):
    libraries: list[dict[str, Any]] = Field(default_factory=list)


@router.get("/api/overlay-recipes")
async def get_overlay_recipes(lane: str | None = None):
    return {"ok": True, "recipes": list_recipes(lane=lane)}


@router.post("/api/overlay-recipes")
async def post_overlay_recipe(body: RecipePayload):
    payload = body.model_dump()
    try:
        recipe = create_recipe(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "recipe": recipe}


@router.post("/api/overlay-recipes/export")
async def post_export_overlays(body: dict):
    ids = body.get("ids") if isinstance(body, dict) else None
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail="Select at least one overlay to export")
    try:
        from services.overlay_recipes import build_overlay_export_bundle

        return build_overlay_export_bundle([int(x) for x in ids])
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/overlay-recipes/import")
async def post_import_overlays(body: dict):
    payload = body.get("payload") if isinstance(body, dict) else body
    try:
        from services.overlay_recipes import import_overlay_bundle

        return import_overlay_bundle(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/overlay-recipes/{recipe_id}")
async def get_overlay_recipe(recipe_id: int):
    row = get_recipe(recipe_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Overlay recipe {recipe_id} not found")
    recipes = [r for r in list_recipes() if int(r["id"]) == int(recipe_id)]
    if not recipes:
        raise HTTPException(status_code=404, detail=f"Overlay recipe {recipe_id} not found")
    return {"ok": True, "recipe": recipes[0]}


@router.put("/api/overlay-recipes/{recipe_id}")
async def put_overlay_recipe(recipe_id: int, body: RecipePayload):
    try:
        recipe = update_recipe(recipe_id, body.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with session_scope() as session:
        row = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if row is not None:
            sync_recipe_layout_to_legacy_doc(row)
    return {"ok": True, "recipe": recipe}


@router.delete("/api/overlay-recipes/{recipe_id}")
async def delete_overlay_recipe_route(recipe_id: int, request: Request):
    body: dict[str, Any] = {}
    try:
        raw = await request.json()
        if isinstance(raw, dict):
            body = raw
    except Exception:
        body = {}
    revert_overlays = body.get("revert_overlays", True)
    if isinstance(revert_overlays, str):
        revert_overlays = revert_overlays.strip().lower() not in {"0", "false", "no"}
    else:
        revert_overlays = bool(revert_overlays)
    try:
        out = remove_overlay_recipe(recipe_id, revert_overlays=revert_overlays)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"overlay recipe remove failed id={recipe_id}: {exc}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Overlay recipe removal failed. Check server logs for details.",
        ) from exc
    if not out.get("ok"):
        reason = str(out.get("reason") or "not_found")
        if reason == "not_found":
            raise HTTPException(status_code=404, detail=f"Overlay recipe {recipe_id} not found")
        raise HTTPException(status_code=400, detail=reason)
    return out


@router.get("/api/overlay-recipes/{recipe_id}/attachable-libraries")
async def get_attachable_libraries(recipe_id: int):
    try:
        libs = list_attachable_libraries(recipe_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "libraries": libs}


@router.put("/api/overlay-recipes/{recipe_id}/libraries")
async def put_sync_recipe_libraries(recipe_id: int, body: SyncLibrariesPayload):
    try:
        recipe = sync_recipe_libraries(recipe_id, body.libraries)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        from sqlalchemy.exc import IntegrityError

        if isinstance(exc, IntegrityError):
            logger.warning(f"sync_recipe_libraries integrity error: {exc}", extra={"emoji_type": "warning"})
            raise HTTPException(
                status_code=409,
                detail=(
                    "That library is already linked to another overlay on this server. "
                    "If you use both released and coming soon on the same library, restart Placeholdarr "
                    "so the database slot migration can finish, then try again."
                ),
            ) from exc
        raise
    return {"ok": True, "recipe": recipe}


@router.post("/api/overlay-recipes/{recipe_id}/attach")
async def post_attach_libraries(recipe_id: int, body: AttachPayload):
    try:
        recipe = attach_libraries(recipe_id, body.libraries, replace=body.replace)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "recipe": recipe}


@router.post("/api/overlay-recipes/detach")
async def post_detach_library(server_type: str, section_id: str, recipe_id: int | None = None):
    try:
        detached = detach_library(server_type, section_id, recipe_id=recipe_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not detached:
        raise HTTPException(status_code=404, detail="No attachment for that library")
    return {"ok": True}


@router.post("/api/overlay-recipes/{recipe_id}/run")
async def post_run_overlay_recipe(recipe_id: int):
    with session_scope() as session:
        row = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Overlay recipe {recipe_id} not found")
        name = str(row.name)

    def _runner() -> None:
        from services.postgres.db import bind_worker_pool_role

        bind_worker_pool_role()
        try:
            from services.overlays.scheduled import run_overlays_sync

            run_overlays_sync(trigger="manual", recipe_ids=[int(recipe_id)])
        except Exception as exc:
            logger.error(
                f"Manual overlay recipe run failed id={recipe_id}: {exc}",
                extra={"emoji_type": "error"},
            )

    threading.Thread(target=_runner, name=f"overlay-recipe-{recipe_id}", daemon=True).start()
    return {
        "ok": True,
        "recipe_id": recipe_id,
        "message": f"Running overlay sync for recipe {name!r}",
    }


@router.post("/api/overlay-recipes/{recipe_id}/revert")
async def post_revert_overlay_recipe(recipe_id: int, request: Request):
    body: dict[str, Any] = {}
    try:
        raw = await request.json()
        if isinstance(raw, dict):
            body = raw
    except Exception:
        body = {}
    disable_recipe = bool(body.get("disable_recipe"))
    with session_scope() as session:
        row = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Overlay recipe {recipe_id} not found")
    try:
        out = revert_overlay_recipe(recipe_id, disable_recipe=disable_recipe)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"overlay recipe revert failed id={recipe_id}: {exc}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Overlay recipe revert failed. Check server logs for details.",
        ) from exc
    return out