"""HTTP routes for catalog sourcing Settings (Phase 1b + 2b)."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from services import catalog_sources as svc

router = APIRouter(prefix="/api/catalog-sources", tags=["catalog-sources"])


class CatalogSourceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    source_type: str = "tmdb_trending_week"
    media_type: str = "movie"
    enabled: bool = True
    cap_n: int = 50
    config: dict[str, Any] = Field(default_factory=dict)


class CatalogSourceUpdate(BaseModel):
    name: str | None = None
    source_type: str | None = None
    media_type: str | None = None
    enabled: bool | None = None
    cap_n: int | None = None
    config: dict[str, Any] | None = None


class CatalogDismissBody(BaseModel):
    media_type: str = "movie"
    canonical_id: str = Field(..., min_length=1)


class CatalogAddBody(BaseModel):
    """Keep (UI) or retry add. Defaults: unmonitored, no search."""

    tmdb_id: int = Field(..., ge=1)
    monitored: bool = False
    search: bool = False
    clear_sticky: bool = False
    title: str | None = None
    year: int | None = None


class CatalogSyncBody(BaseModel):
    source_id: int | None = None


class CatalogPreviewBody(BaseModel):
    source_type: str = "tmdb_trending_week"
    media_type: str = "movie"
    cap_n: int = 50
    config: dict[str, Any] = Field(default_factory=dict)
    source_id: int | None = None
    limit: int | None = None


@router.get("/meta")
def catalog_sources_meta():
    ready = svc.readiness()
    return JSONResponse(
        content={
            "source_types": svc.list_source_type_options(),
            "media_types": [{"value": "movie", "label": "Movies"}],
            "readiness": ready,
            "totals": svc.stub_totals(),
            "suggested_dest": ready.get("suggested_dest") or svc.suggested_dest(),
            "region_options": ready.get("region_options") or [],
            "language_options": ready.get("language_options") or [],
        }
    )


@router.get("/totals")
def catalog_sources_totals():
    return JSONResponse(content=svc.stub_totals())


@router.post("/remove-all-stubs")
def catalog_sources_remove_all_stubs(confirm: bool = False):
    return JSONResponse(content=svc.remove_all_sourced_stubs(confirm=bool(confirm)))


@router.post("/run")
def catalog_sources_run(body: CatalogSyncBody | None = None):
    """Kick off catalog sync in a background thread; returns immediately."""
    ready = svc.readiness()
    if not ready.get("enabled"):
        raise HTTPException(status_code=400, detail="Catalog sourcing is disabled")
    if not ready.get("run_available"):
        raise HTTPException(status_code=400, detail=ready.get("run_note") or "Not ready to run")
    if ready.get("sync_running"):
        raise HTTPException(status_code=409, detail="Catalog sync already running")

    source_id = body.source_id if body else None

    def _runner():
        from services.postgres.db import bind_worker_pool_role
        from services.catalog_sync import run_catalog_sync

        try:
            bind_worker_pool_role()
        except Exception:
            pass
        run_catalog_sync(source_id=source_id, trigger="manual")

    threading.Thread(target=_runner, name="catalog-sync-manual", daemon=True).start()
    return JSONResponse(
        content={
            "ok": True,
            "started": True,
            "source_id": source_id,
            "message": "Catalog sync started",
        }
    )


@router.post("/preview")
def catalog_sources_preview(body: CatalogPreviewBody):
    try:
        result = svc.preview_list(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=result)


@router.post("/dismiss")
def catalog_sources_dismiss(body: CatalogDismissBody):
    try:
        result = svc.dismiss_title(media_type=body.media_type, canonical_id=body.canonical_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=result)


@router.post("/dismiss/undo")
def catalog_sources_undo_dismiss(body: CatalogDismissBody):
    try:
        result = svc.undo_dismiss(media_type=body.media_type, canonical_id=body.canonical_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=result)


@router.post("/add")
def catalog_sources_add(body: CatalogAddBody):
    """Keep: add sourced title to the list Radarr target (default unmonitored, no search)."""
    from services.catalog_add import add_sourced_movie_to_arr

    result = add_sourced_movie_to_arr(
        tmdb_id=int(body.tmdb_id),
        monitored=bool(body.monitored),
        search=bool(body.search),
        trigger="ui",
        clear_sticky_first=bool(body.clear_sticky),
        title=body.title,
        year=body.year,
    )
    # Always 200 with ok/status so the UI can show sticky / in-flight without fetchJson throw.
    return JSONResponse(content=result)


@router.get("")
def catalog_sources_list():
    return JSONResponse(content={"sources": svc.list_sources(), "totals": svc.stub_totals()})


@router.post("")
def catalog_sources_create(body: CatalogSourceCreate):
    try:
        row = svc.create_source(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"source": row}, status_code=201)


@router.get("/{source_id}/members")
def catalog_sources_members(source_id: int, limit: int = 200):
    try:
        result = svc.list_source_members(source_id, limit=limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(content=result)


@router.get("/{source_id}")
def catalog_sources_get(source_id: int):
    row = svc.get_source(source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="source not found")
    return JSONResponse(content={"source": row})


@router.patch("/{source_id}")
def catalog_sources_update(source_id: int, body: CatalogSourceUpdate):
    payload = {k: v for k, v in body.model_dump().items() if v is not None}
    if not payload:
        raise HTTPException(status_code=400, detail="no fields to update")
    try:
        row = svc.update_source(source_id, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"source": row})


@router.delete("/{source_id}")
def catalog_sources_delete(source_id: int):
    try:
        result = svc.delete_source(source_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(content=result)


@router.post("/{source_id}/run")
def catalog_sources_run_one(source_id: int):
    ready = svc.readiness()
    if not ready.get("enabled"):
        raise HTTPException(status_code=400, detail="Catalog sourcing is disabled")
    if ready.get("sync_running"):
        raise HTTPException(status_code=409, detail="Catalog sync already running")
    if svc.get_source(source_id) is None:
        raise HTTPException(status_code=404, detail="source not found")

    def _runner():
        from services.postgres.db import bind_worker_pool_role
        from services.catalog_sync import run_catalog_sync

        try:
            bind_worker_pool_role()
        except Exception:
            pass
        run_catalog_sync(source_id=int(source_id), trigger="manual")

    threading.Thread(target=_runner, name=f"catalog-sync-{source_id}", daemon=True).start()
    return JSONResponse(
        content={"ok": True, "started": True, "source_id": int(source_id), "message": "Catalog sync started"}
    )
