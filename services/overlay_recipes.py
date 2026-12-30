"""Overlay recipes: CRUD, library attachments, migration from PLACEHOLDER_POSTER_LAYOUTS."""

from __future__ import annotations

import json
from typing import Any

from core.logger import logger
from services.postgres.db import get_session
from services.postgres.models import AppConfig, OverlayLibraryAttachment, OverlayRecipe
from services.poster_layouts import CONFIG_KEY, PROFILE_KEYS, get_layout_doc, parse_profile_key

MIGRATED_KEY_V1 = "OVERLAY_RECIPES_MIGRATED_V1"
MIGRATED_KEY = "OVERLAY_RECIPES_MIGRATED_V2"

OVERLAY_EXPORT_FORMAT = "placeholdarr.overlays"
OVERLAY_EXPORT_FORMAT_VERSION = 1

_DEFAULT_RECIPE_NAMES: dict[str, str] = {
    "movie.placeholder.default": "Placeholder movies (released)",
    "movie.placeholder.coming_soon": "Placeholder movies (coming soon)",
    "tv.placeholder.default": "Placeholder TV (released)",
    "tv.placeholder.coming_soon": "Placeholder TV (coming soon)",
    "episode.placeholder.default": "Placeholder episodes (released)",
    "episode.placeholder.coming_soon": "Placeholder episodes (coming soon)",
    "movie.real.default": "Real movies (released)",
    "movie.real.coming_soon": "Real movies (coming soon)",
    "tv.real.default": "Real TV (released)",
    "tv.real.coming_soon": "Real TV (coming soon)",
    "episode.real.default": "Real episodes (released)",
    "episode.real.coming_soon": "Real episodes (coming soon)",
}


def recipe_profile_key(recipe: OverlayRecipe) -> str:
    return f"{recipe.media_type}.{recipe.lane}.{recipe.variant}"


def profile_body_for_recipe(recipe: OverlayRecipe | None, profile_key: str | None = None) -> dict[str, Any]:
    if recipe is not None:
        body = recipe.layout_json if isinstance(recipe.layout_json, dict) else {}
        return dict(body or {"labels": [], "grayscale": False})
    from services.poster_layouts import get_profile

    pk = str(profile_key or "").strip() or "movie.placeholder.default"
    return dict(get_profile(pk))


def _section_id_str(section_id: int | str) -> str:
    return str(int(section_id)) if str(section_id).strip().isdigit() else str(section_id).strip()


def _flag_is_true(session, key: str) -> bool:
    row = session.query(AppConfig).filter(AppConfig.key == key).first()
    return bool(row and str(row.value or "").strip().lower() in {"1", "true", "yes"})


def _set_flag(session, key: str, value: bool = True) -> None:
    row = session.query(AppConfig).filter(AppConfig.key == key).first()
    if row is None:
        row = AppConfig(key=key, value="true" if value else "false", value_type="bool", restart_required=False)
        session.add(row)
    else:
        row.value = "true" if value else "false"
        row.value_type = "bool"
    session.add(row)


def should_migrate_profile_to_overlay(profile_key: str, prof: dict[str, Any] | None) -> bool:
    """Whether to create an overlay row for a layout profile during migration."""
    _media, lane, variant = parse_profile_key(profile_key)
    body = prof if isinstance(prof, dict) else {}
    labels = body.get("labels") if isinstance(body.get("labels"), list) else []
    grayscale = bool(body.get("grayscale"))
    if labels or grayscale:
        return True
    if lane == "placeholder" and variant == "default" and _media in {"movie", "tv"}:
        return True
    return False


def _wipe_overlay_recipes(session) -> None:
    session.query(OverlayLibraryAttachment).delete()
    session.query(OverlayRecipe).delete()
    session.flush()


def ensure_overlay_recipes_migrated() -> dict[str, Any]:
    """Idempotent: seed overlays from layout doc and auto-attach placeholder libraries."""
    session = get_session()
    try:
        if _flag_is_true(session, MIGRATED_KEY):
            count = session.query(OverlayRecipe).count()
            return {"ok": True, "migrated": False, "recipe_count": count}
        prior_v1 = _flag_is_true(session, MIGRATED_KEY_V1)
        if prior_v1 or session.query(OverlayRecipe).count() > 0:
            logger.info(
                "Overlay migration V2: clearing prior overlay rows for selective re-migration",
                extra={"emoji_type": "info"},
            )
            _wipe_overlay_recipes(session)
        doc = get_layout_doc()
        profiles = doc.get("profiles") if isinstance(doc.get("profiles"), dict) else {}
        created = 0
        skipped = 0
        recipe_by_key: dict[str, OverlayRecipe] = {}
        for key in PROFILE_KEYS:
            media, lane, variant = parse_profile_key(key)
            prof = profiles.get(key) if isinstance(profiles.get(key), dict) else {"labels": [], "grayscale": False}
            if not should_migrate_profile_to_overlay(key, prof):
                skipped += 1
                continue
            name = _DEFAULT_RECIPE_NAMES.get(key, f"{lane} {media} {variant}")
            row = OverlayRecipe(
                name=name,
                enabled=True,
                lane=lane,
                media_type=media,
                variant=variant,
                layout_json=dict(prof),
                overlay_scope="full_library" if lane == "real" else "arr_catalog",
                overwrite_manual=False,
                include_seasons=False,
                legacy_profile_key=key,
            )
            session.add(row)
            session.flush()
            recipe_by_key[key] = row
            created += 1
        _auto_attach_placeholder_libraries(session, recipe_by_key)
        _migrate_legacy_real_library_attachments(session, recipe_by_key)
        _set_flag(session, MIGRATED_KEY, True)
        _set_flag(session, MIGRATED_KEY_V1, True)
        session.commit()
        logger.info(
            f"Overlays migrated: created={created} skipped_empty_slots={skipped} from PLACEHOLDER_POSTER_LAYOUTS",
            extra={"emoji_type": "info"},
        )
        return {"ok": True, "migrated": True, "recipe_count": created, "skipped": skipped}
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _auto_attach_placeholder_libraries(session, recipe_by_key: dict[str, OverlayRecipe]) -> None:
    from services.real_art_library_catalog import list_selectable_real_libraries

    libs = list_selectable_real_libraries()
    for lib in libs:
        if not lib.get("is_placeholder_section"):
            continue
        st = str(lib.get("server_type") or "plex").strip().lower()
        sid = _section_id_str(lib.get("section_id"))
        stype = str(lib.get("section_type") or "movie").strip().lower()
        title = str(lib.get("title") or sid)
        media = "tv" if stype in {"show", "tv"} else "movie"
        for variant in ("default", "coming_soon"):
            key = f"{media}.placeholder.{variant}"
            recipe = recipe_by_key.get(key)
            if recipe is None:
                continue
            if media == "movie" and stype not in {"movie"}:
                continue
            if media == "tv" and stype not in {"show", "tv"}:
                continue
            _attach_library_row(session, recipe, st, sid, stype, title, replace=True)


def _migrate_legacy_real_library_attachments(session, recipe_by_key: dict[str, OverlayRecipe]) -> None:
    from services.real_art_config import parse_real_overlay_libraries

    for lib in parse_real_overlay_libraries():
        st = str(lib.get("server_type") or "plex").strip().lower()
        sid = _section_id_str(lib.get("section_id"))
        stype = str(lib.get("section_type") or "movie").strip().lower()
        title = str(lib.get("title") or sid)
        media = "tv" if stype in {"show", "tv"} else "movie"
        recipe = recipe_by_key.get(f"{media}.real.default")
        if recipe is None:
            continue
        if lib.get("include_seasons"):
            recipe.include_seasons = True
            session.add(recipe)
        _attach_library_row(session, recipe, st, sid, stype, title, replace=True)


def _attach_library_row(
    session,
    recipe: OverlayRecipe,
    server_type: str,
    section_id: str,
    section_type: str,
    library_title: str,
    *,
    replace: bool,
) -> OverlayLibraryAttachment:
    existing = (
        session.query(OverlayLibraryAttachment)
        .filter(
            OverlayLibraryAttachment.server_type == server_type,
            OverlayLibraryAttachment.section_id == section_id,
        )
        .first()
    )
    if existing and not replace:
        return existing
    if existing and int(existing.recipe_id) != int(recipe.id):
        session.delete(existing)
        session.flush()
    if existing and int(existing.recipe_id) == int(recipe.id):
        return existing
    row = OverlayLibraryAttachment(
        recipe_id=int(recipe.id),
        server_type=server_type,
        section_id=section_id,
        section_type=section_type,
        library_title=str(library_title or "")[:256],
    )
    session.add(row)
    session.flush()
    return row


def list_recipes(*, lane: str | None = None) -> list[dict[str, Any]]:
    ensure_overlay_recipes_migrated()
    session = get_session()
    try:
        q = session.query(OverlayRecipe).order_by(OverlayRecipe.lane, OverlayRecipe.media_type, OverlayRecipe.id)
        if lane:
            q = q.filter(OverlayRecipe.lane == str(lane).strip().lower())
        rows = q.all()
        attachments = session.query(OverlayLibraryAttachment).all()
        by_recipe: dict[int, list[dict[str, Any]]] = {}
        for att in attachments:
            by_recipe.setdefault(int(att.recipe_id), []).append(_serialize_attachment(att))
        return [_serialize_recipe(r, by_recipe.get(int(r.id), [])) for r in rows]
    finally:
        session.close()


def get_recipe(recipe_id: int) -> OverlayRecipe | None:
    session = get_session()
    try:
        return session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
    finally:
        session.close()


def create_recipe(payload: dict[str, Any]) -> dict[str, Any]:
    session = get_session()
    try:
        row = _recipe_from_payload(payload)
        pk = f"{row.media_type}.{row.lane}.{row.variant}"
        if pk in PROFILE_KEYS:
            row.legacy_profile_key = pk
        session.add(row)
        session.commit()
        session.refresh(row)
        return _serialize_recipe(row, [])
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def update_recipe(recipe_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    session = get_session()
    try:
        row = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if row is None:
            raise KeyError(recipe_id)
        _apply_payload_to_recipe(row, payload)
        session.add(row)
        session.commit()
        attachments = (
            session.query(OverlayLibraryAttachment).filter(OverlayLibraryAttachment.recipe_id == int(recipe_id)).all()
        )
        return _serialize_recipe(row, [_serialize_attachment(a) for a in attachments])
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def delete_recipe(recipe_id: int) -> bool:
    session = get_session()
    try:
        row = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if row is None:
            return False
        session.delete(row)
        session.commit()
        return True
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def attach_libraries(recipe_id: int, libraries: list[dict[str, Any]], *, replace: bool = True) -> dict[str, Any]:
    session = get_session()
    try:
        recipe = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if recipe is None:
            raise KeyError(recipe_id)
        attached: list[dict[str, Any]] = []
        for lib in libraries:
            if not isinstance(lib, dict):
                continue
            ok, err = _library_matches_recipe(recipe, lib)
            if not ok:
                raise ValueError(err or "library does not match recipe type")
            att = _attach_library_row(
                session,
                recipe,
                str(lib.get("server_type") or "plex").strip().lower(),
                _section_id_str(lib.get("section_id")),
                str(lib.get("section_type") or "movie").strip().lower(),
                str(lib.get("title") or lib.get("library_title") or ""),
                replace=replace,
            )
            attached.append(_serialize_attachment(att))
        session.commit()
        return _serialize_recipe(recipe, attached)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def detach_library(server_type: str, section_id: int | str) -> bool:
    session = get_session()
    try:
        sid = _section_id_str(section_id)
        st = str(server_type or "plex").strip().lower()
        row = (
            session.query(OverlayLibraryAttachment)
            .filter(
                OverlayLibraryAttachment.server_type == st,
                OverlayLibraryAttachment.section_id == sid,
            )
            .first()
        )
        if row is None:
            return False
        session.delete(row)
        session.commit()
        return True
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def list_attachable_libraries(recipe_id: int) -> list[dict[str, Any]]:
    recipe = get_recipe(recipe_id)
    if recipe is None:
        raise KeyError(recipe_id)
    from services.real_art_library_catalog import list_selectable_real_libraries

    out: list[dict[str, Any]] = []
    for lib in list_selectable_real_libraries():
        ok, _ = _library_matches_recipe(recipe, lib)
        if ok:
            out.append(dict(lib))
    return out


def enabled_real_libraries_from_recipes() -> list[dict[str, Any]]:
    ensure_overlay_recipes_migrated()
    session = get_session()
    try:
        rows = (
            session.query(OverlayLibraryAttachment, OverlayRecipe)
            .join(OverlayRecipe, OverlayRecipe.id == OverlayLibraryAttachment.recipe_id)
            .filter(OverlayRecipe.lane == "real", OverlayRecipe.enabled == True)  # noqa: E712
            .all()
        )
        out: list[dict[str, Any]] = []
        for att, recipe in rows:
            out.append(
                {
                    "server_type": att.server_type,
                    "section_id": int(att.section_id) if str(att.section_id).isdigit() else att.section_id,
                    "section_type": att.section_type,
                    "title": att.library_title or f"section_{att.section_id}",
                    "enabled": True,
                    "include_seasons": bool(recipe.include_seasons),
                    "recipe_id": int(recipe.id),
                    "overlay_scope": str(recipe.overlay_scope or "arr_catalog"),
                    "overwrite_manual": bool(recipe.overwrite_manual),
                    "profile_key": recipe_profile_key(recipe),
                }
            )
        return out
    finally:
        session.close()


def any_real_overlay_recipe_enabled() -> bool:
    ensure_overlay_recipes_migrated()
    session = get_session()
    try:
        n = (
            session.query(OverlayLibraryAttachment)
            .join(OverlayRecipe, OverlayRecipe.id == OverlayLibraryAttachment.recipe_id)
            .filter(OverlayRecipe.lane == "real", OverlayRecipe.enabled == True)  # noqa: E712
            .count()
        )
        return n > 0
    finally:
        session.close()


def placeholder_layout_art_for_recipe(recipe: OverlayRecipe) -> dict[str, Any]:
    media = str(recipe.media_type or "movie")
    kinds = [media]
    if media == "tv":
        kinds = ["tv", "episode"]
    variants = [str(recipe.variant or "default")]
    return {
        "full": False,
        "kinds": kinds,
        "variants": variants,
        "recipe_id": int(recipe.id),
        "availability": "placeholder",
    }


def _library_matches_recipe(recipe: OverlayRecipe, lib: dict[str, Any]) -> tuple[bool, str | None]:
    lane = str(recipe.lane or "").strip().lower()
    is_ph = bool(lib.get("is_placeholder_section"))
    if lane == "real" and is_ph:
        return False, "Real recipes cannot attach to placeholder libraries"
    if lane == "placeholder" and not is_ph:
        return False, "Placeholder recipes cannot attach to real libraries"
    stype = str(lib.get("section_type") or "movie").strip().lower()
    media = str(recipe.media_type or "movie").strip().lower()
    if media == "movie" and stype != "movie":
        return False, "Recipe is for movie libraries"
    if media in {"tv", "episode"} and stype not in {"show", "tv"}:
        return False, "Recipe is for TV libraries"
    if media == "episode" and stype not in {"show", "tv"}:
        return False, "Episode recipes attach to TV libraries only"
    return True, None


def _recipe_from_payload(payload: dict[str, Any]) -> OverlayRecipe:
    row = OverlayRecipe(
        name=str(payload.get("name") or "Untitled overlay").strip()[:200],
        enabled=bool(payload.get("enabled", True)),
        lane=str(payload.get("lane") or "placeholder").strip().lower(),
        media_type=str(payload.get("media_type") or "movie").strip().lower(),
        variant=str(payload.get("variant") or "default").strip().lower(),
        layout_json=dict(payload.get("layout_json") or {"labels": [], "grayscale": False}),
        overlay_scope=str(payload.get("overlay_scope") or "arr_catalog").strip().lower(),
        overwrite_manual=bool(payload.get("overwrite_manual")),
        include_seasons=bool(payload.get("include_seasons")),
    )
    if row.lane not in {"placeholder", "real"}:
        row.lane = "placeholder"
    if row.media_type not in {"movie", "tv", "episode"}:
        row.media_type = "movie"
    if row.variant not in {"default", "coming_soon"}:
        row.variant = "default"
    return row


def _apply_payload_to_recipe(row: OverlayRecipe, payload: dict[str, Any]) -> None:
    if "name" in payload:
        row.name = str(payload.get("name") or row.name).strip()[:200]
    if "enabled" in payload:
        row.enabled = bool(payload.get("enabled"))
    if "layout_json" in payload and isinstance(payload.get("layout_json"), dict):
        row.layout_json = dict(payload["layout_json"])
    if "overlay_scope" in payload:
        row.overlay_scope = str(payload.get("overlay_scope") or row.overlay_scope).strip().lower()
    if "overwrite_manual" in payload:
        row.overwrite_manual = bool(payload.get("overwrite_manual"))
    if "include_seasons" in payload:
        row.include_seasons = bool(payload.get("include_seasons"))


def _serialize_attachment(att: OverlayLibraryAttachment) -> dict[str, Any]:
    sid: int | str = int(att.section_id) if str(att.section_id).isdigit() else str(att.section_id)
    return {
        "id": int(att.id),
        "recipe_id": int(att.recipe_id),
        "server_type": att.server_type,
        "section_id": sid,
        "section_type": att.section_type,
        "library_title": att.library_title,
    }


def _serialize_recipe(row: OverlayRecipe, attachments: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "name": row.name,
        "enabled": bool(row.enabled),
        "lane": row.lane,
        "media_type": row.media_type,
        "variant": row.variant,
        "profile_key": recipe_profile_key(row),
        "layout_json": row.layout_json if isinstance(row.layout_json, dict) else {},
        "overlay_scope": row.overlay_scope,
        "overwrite_manual": bool(row.overwrite_manual),
        "include_seasons": bool(row.include_seasons),
        "legacy_profile_key": row.legacy_profile_key,
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
        "last_run_summary": row.last_run_summary,
        "attachments": attachments,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def real_layout_art_for_recipe(recipe: OverlayRecipe) -> dict[str, Any]:
    media = str(recipe.media_type or "movie")
    kinds = ["movie"] if media == "movie" else ["tv"]
    return {
        "full": False,
        "kinds": kinds,
        "variants": [str(recipe.variant or "default")],
        "recipe_id": int(recipe.id),
    }


def _recipe_has_attachments(recipe_id: int) -> bool:
    session = get_session()
    try:
        n = (
            session.query(OverlayLibraryAttachment)
            .filter(OverlayLibraryAttachment.recipe_id == int(recipe_id))
            .count()
        )
        return n > 0
    finally:
        session.close()


def run_overlay_recipe(recipe_id: int, *, trigger: str = "manual") -> dict[str, Any]:
    """Run one enabled recipe against its attached libraries."""
    from datetime import datetime, timezone

    ensure_overlay_recipes_migrated()
    session = get_session()
    try:
        recipe = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if recipe is None:
            raise KeyError(recipe_id)
        attachments = (
            session.query(OverlayLibraryAttachment)
            .filter(OverlayLibraryAttachment.recipe_id == int(recipe_id))
            .all()
        )
    finally:
        session.close()

    if not bool(recipe.enabled):
        return {"ok": False, "recipe_id": int(recipe_id), "reason": "recipe_disabled"}
    if not attachments:
        return {"ok": False, "recipe_id": int(recipe_id), "reason": "no_libraries_attached"}

    summary: dict[str, Any] = {"attachments": len(attachments), "lane": recipe.lane}
    if str(recipe.lane or "").strip().lower() == "placeholder":
        sync_recipe_layout_to_legacy_doc(recipe)
        layout_art = placeholder_layout_art_for_recipe(recipe)
        from services.source_of_truth.placeholder_art_reconciler import enqueue_placeholder_art_backfill_all

        summary["placeholder"] = enqueue_placeholder_art_backfill_all(
            source=f"overlay_recipe:{recipe_id}",
            layout_art=layout_art,
            skip_determination=(trigger == "manual"),
            art_scope="all",
        )
    else:
        from services.source_of_truth.real_art_reconciler import enqueue_real_art_refresh

        layout_art = real_layout_art_for_recipe(recipe)
        real_runs: list[dict[str, Any]] = []
        for att in attachments:
            sid: int | str = (
                int(att.section_id) if str(att.section_id).isdigit() else str(att.section_id).strip()
            )
            out = enqueue_real_art_refresh(
                layout_art=layout_art,
                section_id=sid,
                server_type=str(att.server_type or "plex"),
                source=f"overlay_recipe:{recipe_id}",
                async_collect=True,
            )
            real_runs.append(
                {
                    "server_type": att.server_type,
                    "section_id": sid,
                    **(out if isinstance(out, dict) else {}),
                }
            )
        summary["real"] = real_runs

    session = get_session()
    try:
        row = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if row is not None:
            row.last_run_at = datetime.now(timezone.utc)
            row.last_run_summary = summary
            session.add(row)
            session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    return {"ok": True, "recipe_id": int(recipe_id), "trigger": trigger, "summary": summary}


def revert_overlay_recipe(recipe_id: int) -> dict[str, Any]:
    """Revert real-library overlays for attached sections (placeholder lane is a no-op)."""
    ensure_overlay_recipes_migrated()
    session = get_session()
    try:
        recipe = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if recipe is None:
            raise KeyError(recipe_id)
        if str(recipe.lane or "").strip().lower() != "real":
            return {"ok": True, "recipe_id": int(recipe_id), "skipped": True, "reason": "placeholder_lane"}
        attachments = (
            session.query(OverlayLibraryAttachment)
            .filter(OverlayLibraryAttachment.recipe_id == int(recipe_id))
            .all()
        )
    finally:
        session.close()
    if not attachments:
        return {"ok": False, "recipe_id": int(recipe_id), "reason": "no_libraries_attached"}

    from services.source_of_truth.real_art_reconciler import enqueue_real_art_revert

    results: list[dict[str, Any]] = []
    for att in attachments:
        sid: int | str = int(att.section_id) if str(att.section_id).isdigit() else str(att.section_id).strip()
        out = enqueue_real_art_revert(
            section_id=sid,
            server_type=str(att.server_type or "plex"),
            source=f"overlay_recipe_revert:{recipe_id}",
        )
        results.append({"server_type": att.server_type, "section_id": sid, **(out if isinstance(out, dict) else {})})
    return {"ok": True, "recipe_id": int(recipe_id), "reverts": results}


def run_all_enabled_overlay_recipes(*, force: bool = False) -> dict[str, Any]:
    """Run every enabled recipe that has library attachments."""
    recipes = list_recipes()
    ran = 0
    failed = 0
    skipped = 0
    results: list[dict[str, Any]] = []
    for row in recipes:
        if not row.get("enabled"):
            skipped += 1
            continue
        if not row.get("attachments"):
            skipped += 1
            continue
        rid = int(row["id"])
        try:
            out = run_overlay_recipe(rid, trigger="manual" if force else "scheduled")
            results.append(out)
            if not out.get("ok"):
                failed += 1
            else:
                ran += 1
        except Exception as exc:
            failed += 1
            results.append({"ok": False, "recipe_id": rid, "error": str(exc)})
    return {
        "total": ran + failed,
        "ran": ran,
        "failed": failed,
        "skipped": skipped,
        "results": results,
    }


def build_overlay_export_bundle(recipe_ids: list[int]) -> dict[str, Any]:
    """Export selected overlays (layout + metadata). Library attachments are informational only."""
    from datetime import datetime, timezone

    ids = [int(x) for x in recipe_ids if int(x) >= 1]
    if not ids:
        raise ValueError("Select at least one overlay to export")
    session = get_session()
    try:
        rows = session.query(OverlayRecipe).filter(OverlayRecipe.id.in_(ids)).order_by(OverlayRecipe.id).all()
        by_id = {int(r.id): r for r in rows}
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise KeyError(f"Overlay(s) not found: {missing}")
        out_overlays: list[dict[str, Any]] = []
        for rid in ids:
            row = by_id[rid]
            atts = (
                session.query(OverlayLibraryAttachment)
                .filter(OverlayLibraryAttachment.recipe_id == int(rid))
                .all()
            )
            out_overlays.append(
                {
                    "name": row.name,
                    "enabled": bool(row.enabled),
                    "lane": row.lane,
                    "media_type": row.media_type,
                    "variant": row.variant,
                    "profile_key": recipe_profile_key(row),
                    "layout_json": row.layout_json if isinstance(row.layout_json, dict) else {},
                    "overlay_scope": row.overlay_scope,
                    "overwrite_manual": bool(row.overwrite_manual),
                    "include_seasons": bool(row.include_seasons),
                    "attachments": [_serialize_attachment(a) for a in atts],
                }
            )
    finally:
        session.close()
    return {
        "format": OVERLAY_EXPORT_FORMAT,
        "format_version": OVERLAY_EXPORT_FORMAT_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "overlays": out_overlays,
    }


def import_overlay_bundle(payload: Any) -> dict[str, Any]:
    """Import overlays as new rows only (never replaces existing). Attachments are not restored."""
    if not isinstance(payload, dict):
        raise ValueError("Import payload must be a JSON object")
    fmt = str(payload.get("format") or "").strip()
    if fmt not in {OVERLAY_EXPORT_FORMAT, "placeholdarr.overlay_recipes"}:
        raise ValueError("Unrecognized overlay export format")
    raw_list = payload.get("overlays") or payload.get("recipes") or []
    if not isinstance(raw_list, list):
        raise ValueError("overlays must be a list")
    created: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "Imported overlay").strip()[:200] or "Imported overlay"
        try:
            body = {
                "name": name,
                "enabled": bool(raw.get("enabled", True)),
                "lane": str(raw.get("lane") or "placeholder").strip().lower(),
                "media_type": str(raw.get("media_type") or "movie").strip().lower(),
                "variant": str(raw.get("variant") or "default").strip().lower(),
                "layout_json": dict(raw.get("layout_json") or {"labels": [], "grayscale": False}),
                "overlay_scope": str(raw.get("overlay_scope") or "arr_catalog").strip().lower(),
                "overwrite_manual": bool(raw.get("overwrite_manual")),
                "include_seasons": bool(raw.get("include_seasons")),
            }
            if body["lane"] == "real":
                body["variant"] = "default"
            created.append(create_recipe(body))
        except Exception as exc:
            errors.append({"name": name, "error": str(exc)})
    return {"ok": True, "created_count": len(created), "created": created, "errors": errors}


def sync_recipe_layout_to_legacy_doc(recipe: OverlayRecipe) -> None:
    """Keep PLACEHOLDER_POSTER_LAYOUTS in sync for designer back-compat."""
    key = recipe.legacy_profile_key or recipe_profile_key(recipe)
    if key not in PROFILE_KEYS:
        return
    from services.poster_layouts import get_layout_doc, save_layout_doc

    doc = get_layout_doc()
    profiles = dict(doc.get("profiles") or {})
    profiles[key] = dict(recipe.layout_json or {"labels": [], "grayscale": False})
    doc["profiles"] = profiles
    save_layout_doc(doc)