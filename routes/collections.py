"""Collections API: recipe CRUD, preview, manual runs, and builder metadata."""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any

import requests
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.concurrency import iterate_in_threadpool

from core.config import settings
from core.logger import logger
from services import list_sources, tmdb_client
from services.collections.engine import (
    RecipeValidationError,
    delete_owned_plex_collections_for_recipe,
    explain_definition_item,
    normalize_section_ids,
    preview_definition,
    recipe_section_ids,
    run_recipe,
    titles_for_conflict_check,
    validate_active_window,
    validate_definition,
    window_is_active,
)
from services.media_servers import plex_collections
from services.postgres.db import session_scope
from services.postgres.models import CollectionRecipe

router = APIRouter()


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _serialize_recipe(row: CollectionRecipe) -> dict[str, Any]:
    window = row.active_window if isinstance(row.active_window, dict) else None
    section_ids = recipe_section_ids(row)
    return {
        "id": row.id,
        "name": row.name,
        "enabled": bool(row.enabled),
        "plex_section_id": section_ids[0] if section_ids else row.plex_section_id,
        "plex_section_ids": section_ids,
        "plex_section_type": row.plex_section_type,
        "collection_title": row.collection_title,
        "plex_collection_keys": row.plex_collection_keys
        if isinstance(row.plex_collection_keys, dict)
        else {},
        "definition": row.definition or {},
        "run_interval_hours": row.run_interval_hours,
        "run_schedule": row.run_schedule if isinstance(row.run_schedule, dict) else None,
        "active_window": window,
        "window_active": window_is_active(window),
        "last_run_at": _iso(row.last_run_at),
        "last_run_summary": row.last_run_summary,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _refresh_collections_schedule() -> None:
    """Re-apply the collections job tick after schedule overrides change."""
    try:
        from services.source_of_truth.scheduler import refresh_collections_schedule

        refresh_collections_schedule()
    except Exception as exc:
        logger.warning(
            f"Collections: failed to refresh schedule after recipe change: {exc}",
            extra={"emoji_type": "warning"},
        )


class RecipePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    enabled: bool = True
    plex_section_id: int = Field(..., ge=1)
    plex_section_ids: list[int] | None = None
    plex_section_type: str = Field(..., pattern="^(movie|show)$")
    collection_title: str = Field(..., min_length=1, max_length=200)
    definition: dict[str, Any]
    run_interval_hours: int | None = Field(None, ge=1, le=24 * 14)
    run_schedule: dict[str, Any] | None = None
    active_window: dict[str, Any] | None = None


class PreviewPayload(BaseModel):
    plex_section_id: int = Field(..., ge=1)
    plex_section_ids: list[int] | None = None
    plex_section_type: str = Field(..., pattern="^(movie|show)$")
    definition: dict[str, Any]


@router.get("/api/collections")
async def list_recipes():
    with session_scope() as session:
        rows = session.query(CollectionRecipe).order_by(CollectionRecipe.id).all()
        payload = [_serialize_recipe(row) for row in rows]
    return {
        "recipes": payload,
        "tmdb_configured": tmdb_client.tmdb_configured(),
        "trakt_configured": list_sources.trakt_configured(),
        "tautulli_configured": list_sources.tautulli_configured(),
    }


class ExportRecipesPayload(BaseModel):
    ids: list[int] = Field(default_factory=list)


class ImportRecipesPayload(BaseModel):
    """Import a previously exported collections bundle.

    ``plex_section_ids`` are applied to every recipe of matching type. If omitted,
    each recipe uses the first available Plex library of its media type.
    """

    payload: dict[str, Any] | list[Any]
    plex_section_ids: list[int] | None = None


@router.post("/api/collections/export")
async def export_recipes(body: ExportRecipesPayload):
    from services.collections.recipe_portability import build_export_bundle

    ids = [int(x) for x in (body.ids or []) if int(x) >= 1]
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one collection to export")
    with session_scope() as session:
        rows = (
            session.query(CollectionRecipe)
            .filter(CollectionRecipe.id.in_(ids))
            .order_by(CollectionRecipe.id)
            .all()
        )
        by_id = {r.id: _serialize_recipe(r) for r in rows}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"Collection recipe(s) not found: {missing}")
    ordered = [by_id[i] for i in ids if i in by_id]
    return build_export_bundle(ordered)


@router.post("/api/collections/import")
async def import_recipes(body: ImportRecipesPayload):
    from services.collections.recipe_portability import (
        parse_import_bundle,
        prepare_import_recipe,
        resolve_import_sections,
    )

    try:
        raw_recipes = parse_import_bundle(body.payload)
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        sections = plex_collections.list_plex_sections()
    except plex_collections.PlexCollectionsError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    preferred = [int(x) for x in (body.plex_section_ids or []) if int(x) >= 1]
    created: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for raw in raw_recipes:
        name = str(raw.get("name") or "recipe").strip() or "recipe"
        try:
            recipe_type = str(raw.get("plex_section_type") or "").strip().lower()
            if recipe_type not in ("movie", "show"):
                raise RecipeValidationError("plex_section_type must be movie or show")
            section_ids = resolve_import_sections(
                recipe_type=recipe_type,
                available=sections,
                preferred_ids=preferred or None,
            )
            prepared = prepare_import_recipe(
                raw,
                section_ids=section_ids,
                section_type=recipe_type,
            )
            with session_scope() as session:
                row = CollectionRecipe(
                    name=prepared["name"],
                    enabled=prepared["enabled"],
                    plex_section_id=prepared["plex_section_id"],
                    plex_section_ids=prepared["plex_section_ids"],
                    plex_section_type=prepared["plex_section_type"],
                    collection_title=prepared["collection_title"],
                    definition=prepared["definition"],
                    run_interval_hours=prepared["run_interval_hours"],
                    run_schedule=prepared.get("run_schedule"),
                    active_window=prepared["active_window"],
                    plex_collection_keys=None,
                )
                session.add(row)
                session.commit()
                session.refresh(row)
                created.append(_serialize_recipe(row))
        except RecipeValidationError as exc:
            errors.append({"name": name, "error": str(exc)})
        except Exception as exc:
            errors.append({"name": name, "error": str(exc)})

    if created:
        _refresh_collections_schedule()
    if not created and errors:
        raise HTTPException(status_code=400, detail=errors[0]["error"])
    return {"ok": True, "created": created, "errors": errors, "created_count": len(created)}


def _normalize_recipe_schedule(body: RecipePayload) -> tuple[dict[str, Any] | None, int | None]:
    """Return (run_schedule, run_interval_hours) for persistence.

    ``run_schedule`` null means follow the global collections schedule.
    An explicit disabled schedule is stored as-is so the recipe stays off the tick.
    """
    from services.task_schedule import normalize_schedule, schedule_interval_hours

    if body.run_schedule is not None:
        sched = normalize_schedule(body.run_schedule)
        if not sched.get("enabled"):
            return sched, None
        hours = schedule_interval_hours(sched) or None
        return sched, hours
    return None, body.run_interval_hours


@router.post("/api/collections")
async def create_recipe(body: RecipePayload):
    try:
        normalized = validate_definition(body.definition)
        window = validate_active_window(body.active_window)
        section_ids = normalize_section_ids(body.plex_section_id, body.plex_section_ids)
        run_schedule, run_hours = _normalize_recipe_schedule(body)
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with session_scope() as session:
        row = CollectionRecipe(
            name=body.name.strip(),
            enabled=body.enabled,
            plex_section_id=section_ids[0],
            plex_section_ids=section_ids,
            plex_section_type=body.plex_section_type,
            collection_title=body.collection_title.strip(),
            definition=normalized,
            run_interval_hours=run_hours,
            run_schedule=run_schedule,
            active_window=window,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        payload = _serialize_recipe(row)
    _refresh_collections_schedule()
    return {"ok": True, "recipe": payload}


@router.get("/api/collections/plex-sections")
async def plex_sections(refresh: bool = Query(False)):
    try:
        # list_plex_sections is keyword-only for refresh=; to_thread must not pass it positionally.
        sections = await asyncio.to_thread(
            lambda: plex_collections.list_plex_sections(refresh=refresh)
        )
    except plex_collections.PlexCollectionsError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"sections": sections}


@router.get("/api/collections/tmdb-meta")
async def tmdb_meta(
    media_type: str = Query("movie", pattern="^(movie|tv)$"),
    region: str = Query("US", min_length=2, max_length=2),
):
    def _work() -> dict[str, Any]:
        if not tmdb_client.tmdb_configured():
            return {
                "configured": False,
                "genres": [],
                "providers": [],
                "regions": [],
            }
        return {
            "configured": True,
            "genres": tmdb_client.fetch_genres(media_type),
            "providers": tmdb_client.fetch_watch_providers(media_type, region),
            "regions": tmdb_client.fetch_regions(),
        }

    try:
        return await asyncio.to_thread(_work)
    except tmdb_client.TmdbError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# Quality profile lists rarely change; cache per instance for 10 minutes.
_profile_cache_lock = threading.Lock()
_profile_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_PROFILE_CACHE_TTL_SECONDS = 600.0


def _fetch_instance_quality_profiles(instance: dict[str, Any]) -> list[dict[str, Any]]:
    identity = str(instance.get("instance_id") or instance.get("instance_key") or "")
    now = time.monotonic()
    with _profile_cache_lock:
        hit = _profile_cache.get(identity)
        if hit and (now - hit[0]) <= _PROFILE_CACHE_TTL_SECONDS:
            return hit[1]

    url = str(instance.get("url") or "").rstrip("/")
    api_key = str(instance.get("api_key") or "")
    profiles: list[dict[str, Any]] = []
    if url and api_key:
        try:
            resp = requests.get(
                f"{url}/api/v3/qualityprofile",
                headers={"X-Api-Key": api_key, "Accept": "application/json"},
                timeout=15,
            )
            if resp.status_code == 200:
                for raw in resp.json() or []:
                    if isinstance(raw, dict) and raw.get("id") is not None:
                        profiles.append({"id": int(raw["id"]), "name": str(raw.get("name") or f"Profile {raw['id']}")})
        except (requests.RequestException, ValueError) as exc:
            logger.warning(
                f"Collections: failed to fetch quality profiles from {instance.get('instance_key')}: {exc}",
                extra={"emoji_type": "warning"},
            )

    with _profile_cache_lock:
        _profile_cache[identity] = (now, profiles)
    return profiles


_root_cache_lock = threading.Lock()
_root_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_ROOT_CACHE_TTL_SECONDS = 600.0


def _fetch_instance_root_folders(instance: dict[str, Any]) -> list[dict[str, Any]]:
    identity = str(instance.get("instance_id") or instance.get("instance_key") or "")
    now = time.monotonic()
    with _root_cache_lock:
        hit = _root_cache.get(identity)
        if hit and (now - hit[0]) <= _ROOT_CACHE_TTL_SECONDS:
            return hit[1]

    url = str(instance.get("url") or "").rstrip("/")
    api_key = str(instance.get("api_key") or "")
    folders: list[dict[str, Any]] = []
    if url and api_key:
        try:
            resp = requests.get(
                f"{url}/api/v3/rootfolder",
                headers={"X-Api-Key": api_key, "Accept": "application/json"},
                timeout=15,
            )
            if resp.status_code == 200:
                for raw in resp.json() or []:
                    if isinstance(raw, dict) and raw.get("path"):
                        folders.append({"id": raw.get("id"), "path": str(raw["path"])})
        except (requests.RequestException, ValueError) as exc:
            logger.warning(
                f"Collections: failed to fetch root folders from {instance.get('instance_key')}: {exc}",
                extra={"emoji_type": "warning"},
            )

    with _root_cache_lock:
        _root_cache[identity] = (now, folders)
    return folders


def _arr_instances_for_media(media_type: str) -> list[dict[str, Any]]:
    arr_type = "radarr" if media_type == "movie" else "sonarr"
    return [
        item
        for item in (getattr(settings, "configured_arr_instances", []) or [])
        if str(item.get("arr_type") or "").lower() == arr_type
    ]


def _builder_meta_sync(media_type: str) -> dict[str, Any]:
    """Catalog-backed builder metadata for filter pickers and ARR-scoped options."""
    arr_type = "radarr" if media_type == "movie" else "sonarr"
    instances = [
        item
        for item in (getattr(settings, "configured_arr_instances", []) or [])
        if str(item.get("arr_type") or "").lower() == arr_type
    ]

    instance_options = [
        {
            "instance_key": item.get("instance_key"),
            "label": item.get("label") or item.get("instance_key"),
            "arr_type": item.get("arr_type"),
        }
        for item in instances
    ]

    profile_options: list[dict[str, Any]] = []
    for item in instances:
        for profile in _fetch_instance_quality_profiles(item):
            profile_options.append(
                {
                    "key": f"{item.get('instance_key')}:{profile['id']}",
                    "name": profile["name"],
                    "instance_key": item.get("instance_key"),
                    "instance_label": item.get("label") or item.get("instance_key"),
                }
            )

    if media_type == "movie":
        lang_sql = text(
            "SELECT DISTINCT radarr_payload_raw->'originalLanguage'->>'name' AS lang "
            "FROM movie WHERE is_deleted = false "
            "AND radarr_payload_raw->'originalLanguage'->>'name' IS NOT NULL ORDER BY lang"
        )
        genre_sql = text(
            "SELECT DISTINCT genre "
            "FROM movie, jsonb_array_elements_text(radarr_genres::jsonb) AS genre "
            "WHERE is_deleted = false AND radarr_genres IS NOT NULL "
            "ORDER BY genre"
        )
        cert_sql = text(
            "SELECT DISTINCT radarr_certification AS cert "
            "FROM movie WHERE is_deleted = false "
            "AND radarr_certification IS NOT NULL AND TRIM(radarr_certification) <> '' "
            "ORDER BY cert"
        )
        year_sql = text(
            "SELECT DISTINCT year FROM movie "
            "WHERE is_deleted = false AND year IS NOT NULL AND year >= 1800 AND year <= 2100 "
            "ORDER BY year"
        )
    else:
        lang_sql = text(
            "SELECT DISTINCT sonarr_payload_raw->'originalLanguage'->>'name' AS lang "
            "FROM series WHERE is_deleted = false "
            "AND sonarr_payload_raw->'originalLanguage'->>'name' IS NOT NULL ORDER BY lang"
        )
        genre_sql = text(
            "SELECT DISTINCT genre "
            "FROM series, jsonb_array_elements_text(sonarr_genres::jsonb) AS genre "
            "WHERE is_deleted = false AND sonarr_genres IS NOT NULL "
            "ORDER BY genre"
        )
        cert_sql = text(
            "SELECT DISTINCT sonarr_certification AS cert "
            "FROM series WHERE is_deleted = false "
            "AND sonarr_certification IS NOT NULL AND TRIM(sonarr_certification) <> '' "
            "ORDER BY cert"
        )
        year_sql = text(
            "SELECT DISTINCT year FROM series "
            "WHERE is_deleted = false AND year IS NOT NULL AND year >= 1800 AND year <= 2100 "
            "ORDER BY year"
        )
    with session_scope() as session:
        languages = [str(row[0]) for row in session.execute(lang_sql) if row[0]]
        genres = [str(row[0]) for row in session.execute(genre_sql) if row[0]]
        certifications = [str(row[0]).strip() for row in session.execute(cert_sql) if row[0] and str(row[0]).strip()]
        years = [int(row[0]) for row in session.execute(year_sql) if row[0] is not None]
        if media_type == "movie":
            studio_sql = text(
                "SELECT DISTINCT radarr_studio AS val "
                "FROM movie WHERE is_deleted = false "
                "AND radarr_studio IS NOT NULL AND TRIM(radarr_studio) <> '' "
                "ORDER BY val"
            )
            studios = [str(row[0]).strip() for row in session.execute(studio_sql) if row[0]]
            networks = []
        else:
            network_sql = text(
                "SELECT DISTINCT sonarr_network AS val "
                "FROM series WHERE is_deleted = false "
                "AND sonarr_network IS NOT NULL AND TRIM(sonarr_network) <> '' "
                "ORDER BY val"
            )
            networks = [str(row[0]).strip() for row in session.execute(network_sql) if row[0]]
            studios = []

    from services.collections.collection_sets import decade_label, sort_decade_labels

    decades = sort_decade_labels(decade_label(y) for y in years)

    arr_tags: list[dict[str, Any]] = []
    for item in instances:
        key = str(item.get("instance_key") or "")
        if not key:
            continue
        try:
            for tag in list_sources.fetch_arr_tags(key, arr_type):
                arr_tags.append(
                    {
                        "instance_key": key,
                        "instance_label": item.get("label") or key,
                        "tag_id": tag["id"],
                        "label": tag["label"],
                    }
                )
        except list_sources.ListSourceError:
            continue

    from services.collections.discover_defaults import (
        discover_picker_networks,
        discover_picker_studios,
        merge_picker_values,
        picker_genre_names,
    )

    section_type = "movie" if media_type == "movie" else "show"
    catalog_genres = list(genres)
    genres = merge_picker_values(genres, picker_genre_names(section_type))
    if media_type == "movie":
        studios = merge_picker_values(studios, discover_picker_studios())
    else:
        networks = merge_picker_values(networks, discover_picker_networks())

    from services.collections.discover_defaults import partition_genres_for_tmdb_discover

    genre_tmdb_aligned: list[str] = []
    if tmdb_client.tmdb_configured():
        try:
            genre_tmdb_aligned = partition_genres_for_tmdb_discover(section_type, genres)["with_tmdb"]
        except tmdb_client.TmdbError:
            genre_tmdb_aligned = []

    return {
        "instances": instance_options,
        "quality_profiles": profile_options,
        "languages": languages,
        "genres": genres,
        "catalog_genres": catalog_genres,
        "genre_tmdb_aligned": genre_tmdb_aligned,
        "certifications": certifications,
        "decades": decades,
        "studios": studios if media_type == "movie" else [],
        "networks": networks if media_type != "movie" else [],
        "arr_tags": arr_tags,
        "tautulli_configured": list_sources.tautulli_configured(),
        "tmdb_configured": bool(tmdb_client.tmdb_configured()),
    }


@router.get("/api/collections/builder-meta")
async def builder_meta(media_type: str = Query("movie", pattern="^(movie|show)$")):
    return await asyncio.to_thread(_builder_meta_sync, media_type)


class TitleConflictsPayload(BaseModel):
    plex_section_id: int = Field(..., ge=1)
    plex_section_ids: list[int] | None = None
    plex_section_type: str = Field(..., pattern="^(movie|show)$")
    collection_title: str = ""
    definition: dict[str, Any] = Field(default_factory=dict)
    recipe_id: int | None = None


@router.post("/api/collections/title-conflicts")
async def title_conflicts(body: TitleConflictsPayload):
    """Detect same-title Plex collections in any selected library (would create a twin)."""

    def _work() -> dict[str, Any]:
        section_ids = normalize_section_ids(body.plex_section_id, body.plex_section_ids)
        titles = titles_for_conflict_check(
            collection_title=body.collection_title,
            definition=body.definition or {},
            section_type=body.plex_section_type,
        )
        known_keys = None
        if body.recipe_id is not None:
            with session_scope() as session:
                row = session.query(CollectionRecipe).filter(CollectionRecipe.id == body.recipe_id).first()
                if row is not None and isinstance(row.plex_collection_keys, dict):
                    known_keys = dict(row.plex_collection_keys)
        conflicts = plex_collections.find_title_conflicts(
            section_ids,
            body.plex_section_type,
            titles,
            recipe_id=body.recipe_id,
            known_keys=known_keys,
        )
        return {"conflicts": conflicts, "titles_checked": titles}

    try:
        return await asyncio.to_thread(_work)
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except plex_collections.PlexCollectionsError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/api/collections/preview")
async def preview(body: PreviewPayload):
    def _work() -> Any:
        validate_definition(body.definition)
        return preview_definition(
            body.definition,
            body.plex_section_id,
            body.plex_section_type,
            extra_section_ids=body.plex_section_ids,
        )

    try:
        return await asyncio.to_thread(_work)
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (tmdb_client.TmdbError, list_sources.ListSourceError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class ValidateSourcePayload(BaseModel):
    source_type: str = Field(..., min_length=1)
    media_type: str = Field(..., pattern="^(movie|show)$")
    reference: str = ""
    subtype: str | None = None


@router.post("/api/collections/validate-source")
async def validate_source(body: ValidateSourcePayload):
    """Resolve a pasted source URL/ref without running a full recipe preview."""
    from services.collections.source_validate import validate_source_reference

    return await asyncio.to_thread(
        validate_source_reference,
        source_type=body.source_type,
        media_type=body.media_type,
        reference=body.reference,
        subtype=body.subtype,
    )


class GenreTmdbDiscoverPayload(BaseModel):
    media_type: str = Field(..., pattern="^(movie|show)$")
    labels: list[str] = Field(default_factory=list)


@router.post("/api/collections/genre-tmdb-discover")
async def genre_tmdb_discover(body: GenreTmdbDiscoverPayload):
    """Which genre labels have an exact TMDB genre id for Discover on this media type."""
    from services.collections.discover_defaults import partition_genres_for_tmdb_discover

    section_type = "movie" if body.media_type == "movie" else "show"
    configured = tmdb_client.tmdb_configured()

    def _work() -> dict[str, Any]:
        clean = list(dict.fromkeys(str(x or "").strip() for x in body.labels if str(x or "").strip()))
        if not configured:
            return {
                "configured": False,
                "with_tmdb": [],
                "without_tmdb": clean,
                "badges": {name: "library" for name in clean},
            }
        split = partition_genres_for_tmdb_discover(section_type, body.labels)
        return {"configured": True, **split}

    try:
        return await asyncio.to_thread(_work)
    except tmdb_client.TmdbError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class ArrAddItem(BaseModel):
    title: str = ""
    year: int | None = None
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None


class ArrAddInstanceOptions(BaseModel):
    quality_profile_id: int = Field(..., ge=1)
    root_folder_path: str = Field(..., min_length=1)


class ArrAddPayload(BaseModel):
    media_type: str = Field(..., pattern="^(movie|show)$")
    items: list[ArrAddItem]
    instance_keys: list[str]
    instance_options: dict[str, ArrAddInstanceOptions]
    monitored: bool = True
    search: bool = False
    tag: str = ""
    tags: list[str] = []


# Keep in sync with `ARR_ADD_BATCH_CAP` in frontend/src/api/collections.ts
ARR_ADD_BATCH_CAP = 100


@router.get("/api/collections/arr-add-options")
async def arr_add_options(media_type: str = Query("movie", pattern="^(movie|show)$")):
    def _work() -> list[dict[str, Any]]:
        instances = _arr_instances_for_media(media_type)
        payload = []
        for item in instances:
            payload.append(
                {
                    "instance_key": item.get("instance_key"),
                    "label": item.get("label") or item.get("instance_key"),
                    "arr_type": item.get("arr_type"),
                    "quality_profiles": _fetch_instance_quality_profiles(item),
                    "root_folders": _fetch_instance_root_folders(item),
                }
            )
        return payload

    payload = await asyncio.to_thread(_work)
    return {"instances": payload}


@router.post("/api/collections/arr-add")
async def arr_add(body: ArrAddPayload):
    from services.source_of_truth import arr_api

    if not body.items:
        raise HTTPException(status_code=400, detail="Select at least one title")
    if len(body.items) > ARR_ADD_BATCH_CAP:
        raise HTTPException(status_code=400, detail=f"Batch is capped at {ARR_ADD_BATCH_CAP} titles")
    keys = [str(k).strip() for k in body.instance_keys if str(k).strip()]
    if not keys:
        raise HTTPException(status_code=400, detail="Select at least one ARR instance")

    def ndjson_iter():
        events: queue.Queue = queue.Queue()
        sentinel = object()

        def on_progress(event: dict[str, Any]) -> None:
            events.put(event)

        def run() -> None:
            from services.postgres.db import bind_worker_pool_role

            bind_worker_pool_role()
            try:
                _run_arr_add(body, keys, on_progress)
            except Exception as exc:
                logger.error(f"ARR add stream failed: {exc}", extra={"emoji_type": "error"})
                events.put({"type": "fatal", "message": str(exc)})
            finally:
                events.put(sentinel)

        threading.Thread(target=run, name="collections-arr-add", daemon=True).start()
        while True:
            try:
                event = events.get(timeout=2.0)
            except queue.Empty:
                yield json.dumps({"type": "ping"}) + "\n"
                continue
            if event is sentinel:
                break
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(
        iterate_in_threadpool(ndjson_iter()),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


def _run_arr_add(body: ArrAddPayload, keys: list[str], on_progress) -> None:
    from services.source_of_truth import arr_api

    arr_type = "radarr" if body.media_type == "movie" else "sonarr"
    results: list[dict[str, Any]] = []
    warnings: list[str] = []
    tag_labels: list[str] = []
    seen_tags: set[str] = set()
    for raw in list(body.tags or []):
        label = arr_api.normalize_arr_tag_label(str(raw))
        key = label.lower()
        if not label or key in seen_tags:
            continue
        seen_tags.add(key)
        tag_labels.append(label)
    if not tag_labels and str(body.tag or "").strip():
        label = arr_api.normalize_arr_tag_label(body.tag)
        if label:
            tag_labels.append(label)

    for key in keys:
        instance = settings.resolve_arr_instance(arr_type, instance_key=key)
        if not instance:
            for item in body.items:
                title = item.title or "Untitled"
                on_progress(
                    {
                        "type": "item",
                        "item_key": arr_api._arr_add_item_key(item, key),
                        "title": title,
                        "instance_key": key,
                        "status": "error",
                        "error": f"Unknown {arr_type} instance {key!r}",
                    }
                )
                results.append(
                    {
                        "title": title,
                        "instance_key": key,
                        "status": "error",
                        "error": f"Unknown {arr_type} instance {key!r}",
                    }
                )
            continue
        opts = body.instance_options.get(key)
        if opts is None:
            for item in body.items:
                title = item.title or "Untitled"
                on_progress(
                    {
                        "type": "item",
                        "item_key": arr_api._arr_add_item_key(item, key),
                        "title": title,
                        "instance_key": key,
                        "status": "error",
                        "error": "Quality profile and root folder are required",
                    }
                )
                results.append(
                    {
                        "title": title,
                        "instance_key": key,
                        "status": "error",
                        "error": "Quality profile and root folder are required",
                    }
                )
            continue
        url = str(instance.get("url") or "")
        api_key = str(instance.get("api_key") or "")
        tag_ids: list[int] = []
        for label in tag_labels:
            tag_id = arr_api.ensure_arr_tag(url=url, api_key=api_key, label=label)
            if tag_id is None:
                warning = f"Could not create or find tag {label!r} on {key}"
                warnings.append(warning)
                on_progress({"type": "warning", "message": warning})
                continue
            if tag_id not in tag_ids:
                tag_ids.append(tag_id)
        results.extend(
            arr_api.add_missing_titles(
                media_type=body.media_type,
                url=url,
                api_key=api_key,
                items=body.items,
                quality_profile_id=opts.quality_profile_id,
                root_folder_path=opts.root_folder_path,
                monitored=body.monitored,
                search=body.search,
                tag_ids=tag_ids,
                instance_key=key,
                on_progress=on_progress,
            )
        )

    ok = sum(1 for row in results if row.get("status") == "ok")
    skipped = sum(1 for row in results if row.get("status") == "skipped")
    errors = sum(1 for row in results if row.get("status") == "error")
    on_progress(
        {
            "type": "done",
            "ok": errors == 0,
            "added": ok,
            "skipped": skipped,
            "errors": errors,
            "warnings": warnings,
            "message": "Titles are in ARR. Collection membership updates after sync and placeholders — not instantly in Plex.",
        }
    )


class ExplainPayload(BaseModel):
    plex_section_id: int = Field(..., ge=1)
    plex_section_type: str = Field(..., pattern="^(movie|show)$")
    definition: dict[str, Any]
    item: dict[str, Any]


@router.post("/api/collections/explain")
async def explain_item(body: ExplainPayload):
    """Trace one catalog title through a definition and report per-stage verdicts."""
    try:
        return await asyncio.to_thread(
            explain_definition_item,
            body.definition,
            body.plex_section_id,
            body.plex_section_type,
            body.item,
        )
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (tmdb_client.TmdbError, list_sources.ListSourceError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class DiscoverApplyPayload(BaseModel):
    movie_section_id: int | None = Field(None, ge=1)
    show_section_id: int | None = Field(None, ge=1)
    shelf_ids: list[str] = Field(default_factory=list)
    set_values: dict[str, list[str]] | None = None
    apply_row_order: bool = True
    auto_add: dict[str, Any] | None = None
    contents: dict[str, Any] | None = None
    visible_on: dict[str, Any] | None = None
    shelf_layout: dict[str, dict[str, Any]] | None = None


class DiscoverShelfPreviewPayload(BaseModel):
    shelf_id: str = Field(..., min_length=1)
    section_id: int = Field(..., ge=1)
    set_values: dict[str, list[str]] | None = None
    shelf_layout: dict[str, Any] | None = None
    auto_add: dict[str, Any] | None = None
    contents: dict[str, Any] | None = None


class DiscoverLocalePayload(BaseModel):
    region: str = Field(..., min_length=1, max_length=8)
    original_language: str = Field(default="", max_length=8)


class HubOrderPayload(BaseModel):
    plex_section_id: int = Field(..., ge=1)
    recipe_ids: list[int] | None = None


class HubsApplyPayload(BaseModel):
    plex_section_id: int = Field(..., ge=1)
    ordered_identifiers: list[str] | None = None
    visibility: list[dict[str, Any]] | None = None
    promote_rating_keys: list[str] | None = None
    demote_identifiers: list[str] | None = None


# Static /api/collections/... paths must be registered before /{recipe_id}
# or FastAPI treats "hubs" / "presets" as integer recipe ids.
@router.get("/api/collections/presets/discover")
async def discover_preset_preview():
    from services.collections.preset_discover import preset_preview

    return await asyncio.to_thread(preset_preview)


@router.post("/api/collections/presets/discover/locale")
async def discover_locale_save(body: DiscoverLocalePayload):
    from services.collections.discover_locale import save_discover_locale

    try:
        return await asyncio.to_thread(
            save_discover_locale,
            region=body.region,
            original_language=body.original_language,
        )
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/collections/presets/discover/apply")
async def discover_preset_apply(body: DiscoverApplyPayload):
    from services.collections.preset_discover import apply_discover_preset

    try:
        return await asyncio.to_thread(
            apply_discover_preset,
            movie_section_id=body.movie_section_id,
            show_section_id=body.show_section_id,
            shelf_ids=body.shelf_ids,
            set_values=body.set_values,
            auto_add=body.auto_add,
            contents=body.contents,
            visible_on=body.visible_on,
            apply_row_order=body.apply_row_order,
            shelf_layout=body.shelf_layout,
        )
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/collections/presets/discover/shelf-preview")
async def discover_shelf_preview(body: DiscoverShelfPreviewPayload):
    from services.collections.collection_sets import CollectionSetValidationError
    from services.collections.preset_discover import shelf_preview

    try:
        return await asyncio.to_thread(
            shelf_preview,
            body.shelf_id,
            body.section_id,
            set_values=body.set_values,
            shelf_layout=body.shelf_layout,
            auto_add=body.auto_add,
            contents=body.contents,
        )
    except (RecipeValidationError, CollectionSetValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/collections/hub-order/apply")
async def apply_hub_order(body: HubOrderPayload):
    from services.collections.hub_order import apply_hub_row_order

    return await asyncio.to_thread(
        apply_hub_row_order,
        body.plex_section_id,
        recipe_ids=body.recipe_ids,
    )


@router.get("/api/collections/hubs")
async def get_collection_hubs(plex_section_id: int = Query(..., ge=1)):
    from services.collections.hub_order import HubOrderError, get_hubs_snapshot

    try:
        return await asyncio.to_thread(get_hubs_snapshot, plex_section_id)
    except HubOrderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.put("/api/collections/hubs")
async def put_collection_hubs(body: HubsApplyPayload):
    from services.collections.hub_order import HubOrderError, apply_hubs_draft

    try:
        return await asyncio.to_thread(
            apply_hubs_draft,
            body.plex_section_id,
            ordered_identifiers=body.ordered_identifiers,
            visibility=body.visibility,
            promote_rating_keys=body.promote_rating_keys,
            demote_identifiers=body.demote_identifiers,
        )
    except HubOrderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/collections/discover/prune-preview")
async def discover_prune_preview():
    from services.collections.prune import count_prune_candidates

    return await asyncio.to_thread(count_prune_candidates, dry_run=True)


@router.get("/api/collections/{recipe_id}")
async def get_recipe(recipe_id: int):
    with session_scope() as session:
        row = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Collection recipe {recipe_id} not found")
        payload = _serialize_recipe(row)
    return {"recipe": payload}


@router.put("/api/collections/{recipe_id}")
async def update_recipe(recipe_id: int, body: RecipePayload):
    try:
        normalized = validate_definition(body.definition)
        window = validate_active_window(body.active_window)
        section_ids = normalize_section_ids(body.plex_section_id, body.plex_section_ids)
        run_schedule, run_hours = _normalize_recipe_schedule(body)
    except RecipeValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with session_scope() as session:
        row = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Collection recipe {recipe_id} not found")
        row.name = body.name.strip()
        row.enabled = body.enabled
        row.plex_section_id = section_ids[0]
        row.plex_section_ids = section_ids
        row.plex_section_type = body.plex_section_type
        row.collection_title = body.collection_title.strip()
        row.definition = normalized
        row.run_interval_hours = run_hours
        row.run_schedule = run_schedule
        row.active_window = window
        session.commit()
        session.refresh(row)
        payload = _serialize_recipe(row)
    _refresh_collections_schedule()
    return {"ok": True, "recipe": payload}


class RecipeToggleRequest(BaseModel):
    enabled: bool


@router.post("/api/collections/{recipe_id}/toggle")
async def toggle_recipe(recipe_id: int, body: RecipeToggleRequest):
    with session_scope() as session:
        row = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Collection recipe {recipe_id} not found")
        row.enabled = body.enabled
        session.commit()
        session.refresh(row)
        payload = _serialize_recipe(row)
    _refresh_collections_schedule()
    return {"ok": True, "recipe": payload}


@router.delete("/api/collections/{recipe_id}")
async def delete_recipe(
    recipe_id: int,
    delete_plex: bool = Query(
        False,
        description="Also delete Placeholdarr-owned Plex collection(s) for this recipe",
    ),
):
    plex_deleted = 0
    if delete_plex:
        try:
            summary, _keys = delete_owned_plex_collections_for_recipe(recipe_id)
        except RecipeValidationError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if summary.get("status") == "error":
            raise HTTPException(
                status_code=502,
                detail=str(summary.get("error") or "Failed to delete Plex collection(s)"),
            )
        plex_deleted = int(summary.get("deleted") or 0)

    with session_scope() as session:
        row = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Collection recipe {recipe_id} not found")
        session.delete(row)
        session.commit()
    _refresh_collections_schedule()
    return {"ok": True, "delete_plex": bool(delete_plex), "plex_deleted": plex_deleted}


@router.post("/api/collections/{recipe_id}/run")
async def run_recipe_now(recipe_id: int):
    with session_scope() as session:
        row = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Collection recipe {recipe_id} not found")
        name = str(row.name)

    def _runner():
        from services.postgres.db import bind_worker_pool_role

        bind_worker_pool_role()
        try:
            run_recipe(recipe_id)
        except Exception as exc:
            logger.error(
                f"Manual collection recipe run failed id={recipe_id}: {exc}",
                extra={"emoji_type": "error"},
            )

    threading.Thread(target=_runner, name=f"collection-recipe-{recipe_id}", daemon=True).start()
    return {"ok": True, "recipe_id": recipe_id, "message": f"Running collection recipe {name!r}"}
