"""Real-library poster overlay settings and manual refresh."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from services.real_art_library_catalog import list_selectable_real_libraries
from services.real_art_config import get_real_overlay_settings_payload, save_real_overlay_settings
from services.source_of_truth.real_art_reconciler import (
    enqueue_real_art_refresh,
    enqueue_real_art_revert,
    execute_real_art_apply_scope,
)
from services.poster_layouts import layout_art_targets_from_changed_profiles

router = APIRouter(prefix="/api/settings/real-art", tags=["real-art"])


@router.get("")
async def get_real_art_settings():
    libs = list_selectable_real_libraries()
    return JSONResponse(
        content={
            **get_real_overlay_settings_payload(),
            "available_libraries": libs,
        }
    )


@router.put("")
async def put_real_art_settings(request: Request):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    enabled = bool(body.get("enabled"))
    overwrite_manual = bool(body.get("overwrite_manual"))
    overlay_scope = str(body.get("overlay_scope") or "").strip().lower() or None
    libraries = body.get("libraries")
    if not isinstance(libraries, list):
        raise HTTPException(status_code=400, detail="libraries must be a list")
    await asyncio.to_thread(
        save_real_overlay_settings,
        enabled=enabled,
        libraries=libraries,
        overwrite_manual=overwrite_manual,
        overlay_scope=overlay_scope,
    )
    return JSONResponse(content={"ok": True, **get_real_overlay_settings_payload()})


@router.post("/refresh")
async def post_real_art_refresh(request: Request):
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    if not isinstance(body, dict):
        body = {}
    apply_scope = str(body.get("apply_scope") or "now").strip().lower()
    section_id = body.get("section_id")
    server_type = str(body.get("server_type") or "").strip().lower() or None
    layout_art = body.get("layout_art")
    if not isinstance(layout_art, dict):
        layout_art = {
            "kinds": ["movie", "tv"],
            "variants": ["default"],
            "full": True,
        }

    def _run() -> dict[str, Any]:
        if apply_scope == "now":
            if section_id is not None:
                from services.task_run_history import begin_task_run, finish_task_run
                from services.task_live_progress import publish_real_art_live

                sid: int | str = int(section_id) if str(section_id).isdigit() else str(section_id).strip()
                task_run_id = begin_task_run(task_key="real_art_refresh", trigger="manual")
                out = enqueue_real_art_refresh(
                    layout_art=layout_art,
                    section_id=sid,
                    server_type=server_type,
                    source="manual",
                    task_run_id=task_run_id,
                    async_collect=True,
                )
                if out.get("async_collect"):
                    publish_real_art_live(task_run_id, phase="scanning", scanned=0, queued=0, batches_total=0)
                elif not out.get("enqueued"):
                    finish_task_run(
                        task_run_id,
                        status="done" if out.get("ok") else "failed",
                        summary={"real_art": out},
                    )
                return {**out, "task_run_id": task_run_id}
            return execute_real_art_apply_scope(
                apply_scope="now",
                layout_art=layout_art,
                source="manual",
            )
        return execute_real_art_apply_scope(
            apply_scope=apply_scope,
            layout_art=layout_art,
            source="manual",
        )

    out = await asyncio.to_thread(_run)
    return JSONResponse(content=out)


@router.post("/revert")
async def post_real_art_revert(request: Request):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    if body.get("section_id") is None or str(body.get("section_id")).strip() == "":
        raise HTTPException(status_code=400, detail="section_id is required")
    section_id_raw = body.get("section_id")
    section_id: int | str = int(section_id_raw) if str(section_id_raw).isdigit() else str(section_id_raw).strip()
    server_type = str(body.get("server_type") or "plex").strip().lower()
    def _run() -> dict[str, Any]:
        from services.task_run_history import begin_task_run, finish_task_run
        from services.task_live_progress import publish_real_art_live

        task_run_id = begin_task_run(task_key="real_art_refresh", trigger="manual_revert")
        publish_real_art_live(
            task_run_id,
            phase="reverting",
            queued=0,
            batches_done=0,
            batches_total=0,
            reverted=0,
        )
        out = enqueue_real_art_revert(
            section_id=section_id,
            server_type=server_type,
            task_run_id=task_run_id,
        )
        if out.get("enqueued"):
            publish_real_art_live(
                task_run_id,
                phase="reverting",
                scanned=0,
                queued=int(out.get("target_count") or 0),
                batches_done=0,
                batches_total=int(out.get("jobs_created") or 0),
                reverted=0,
            )
        else:
            publish_real_art_live(
                task_run_id,
                phase="done",
                queued=0,
                batches_done=0,
                batches_total=0,
                reverted=0,
                failed=0 if out.get("ok") else 1,
            )
            finish_task_run(
                task_run_id,
                status="done" if out.get("ok") else "failed",
                summary={"real_art": {**out, "mode": "revert"}},
            )
        return {**out, "task_run_id": task_run_id}

    out = await asyncio.to_thread(_run)
    return JSONResponse(content=out)


@router.post("/layout-changed")
async def post_real_art_layout_changed(request: Request):
    """Enqueue real overlay refresh after Real profile saves from the designer."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    changed = body.get("changed_profiles") or []
    apply_scope = str(body.get("apply_scope") or "now").strip().lower()
    layout_art = layout_art_targets_from_changed_profiles(changed, availability="real")

    def _run() -> dict[str, Any]:
        return execute_real_art_apply_scope(
            apply_scope=apply_scope,
            layout_art=layout_art,
            source="settings_save:real_poster_layouts",
        )

    out = await asyncio.to_thread(_run)
    return JSONResponse(content=out)