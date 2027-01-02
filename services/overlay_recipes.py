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
EPISODE_PLACEHOLDER_ATTACH_KEY = "OVERLAY_EPISODE_PLACEHOLDER_ATTACH_V1"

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


def recipe_has_overlay_content(recipe: OverlayRecipe) -> bool:
    """True when a recipe layout has labels/grayscale worth applying (episode slots need this)."""
    pk = str(recipe.legacy_profile_key or recipe_profile_key(recipe)).strip()
    body = profile_body_for_recipe(recipe)
    return should_migrate_profile_to_overlay(pk, body)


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


def _recipe_index_by_profile_key(session) -> dict[str, OverlayRecipe]:
    out: dict[str, OverlayRecipe] = {}
    for row in session.query(OverlayRecipe).all():
        legacy = str(row.legacy_profile_key or "").strip()
        pk = legacy or recipe_profile_key(row)
        if pk and pk not in out:
            out[pk] = row
    return out


def _recipe_has_library_attachments(session, recipe_id: int) -> bool:
    n = (
        session.query(OverlayLibraryAttachment)
        .filter(OverlayLibraryAttachment.recipe_id == int(recipe_id))
        .count()
    )
    return n > 0


def _prune_unmigrated_profile_seed(session, recipe: OverlayRecipe, profile_key: str) -> bool:
    """Remove auto-seeded empty slot rows (no labels, grayscale off) with no library attachments."""
    if _recipe_has_library_attachments(session, int(recipe.id)):
        return False
    body = recipe.layout_json if isinstance(recipe.layout_json, dict) else {}
    labels = body.get("labels") if isinstance(body.get("labels"), list) else []
    if labels or bool(body.get("grayscale")):
        return False
    legacy = str(recipe.legacy_profile_key or "").strip()
    if legacy != profile_key:
        return False
    session.query(OverlayLibraryAttachment).filter(
        OverlayLibraryAttachment.recipe_id == int(recipe.id)
    ).delete()
    session.delete(recipe)
    return True


def ensure_overlay_recipes_migrated() -> dict[str, Any]:
    """Idempotent: seed overlays from layout doc and auto-attach placeholder libraries."""
    session = get_session()
    try:
        if _flag_is_true(session, MIGRATED_KEY):
            recipe_by_key = _recipe_index_by_profile_key(session)
            episode_attached = 0
            if not _flag_is_true(session, EPISODE_PLACEHOLDER_ATTACH_KEY):
                episode_attached = _sync_episode_placeholder_attachments_from_tv(session, recipe_by_key)
                _set_flag(session, EPISODE_PLACEHOLDER_ATTACH_KEY, True)
                session.commit()
            count = session.query(OverlayRecipe).count()
            out = {"ok": True, "migrated": False, "recipe_count": count}
            if episode_attached:
                out["episode_placeholder_attachments_added"] = episode_attached
            return out
        doc = get_layout_doc()
        profiles = doc.get("profiles") if isinstance(doc.get("profiles"), dict) else {}
        created = 0
        updated = 0
        skipped = 0
        pruned = 0
        recipe_by_key: dict[str, OverlayRecipe] = _recipe_index_by_profile_key(session)
        for key in PROFILE_KEYS:
            media, lane, variant = parse_profile_key(key)
            prof = profiles.get(key) if isinstance(profiles.get(key), dict) else {"labels": [], "grayscale": False}
            existing = recipe_by_key.get(key)
            if not should_migrate_profile_to_overlay(key, prof):
                if existing is not None and _prune_unmigrated_profile_seed(session, existing, key):
                    pruned += 1
                    recipe_by_key.pop(key, None)
                skipped += 1
                continue
            name = _DEFAULT_RECIPE_NAMES.get(key, f"{lane} {media} {variant}")
            if existing is not None:
                existing.layout_json = dict(prof)
                existing.lane = lane
                existing.media_type = media
                existing.variant = variant
                existing.legacy_profile_key = key
                if not str(existing.name or "").strip():
                    existing.name = name
                session.add(existing)
                recipe_by_key[key] = existing
                updated += 1
                continue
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
            f"Overlays migrated V2: created={created} updated={updated} pruned_empty={pruned} "
            f"skipped_empty_slots={skipped} from PLACEHOLDER_POSTER_LAYOUTS",
            extra={"emoji_type": "info"},
        )
        return {
            "ok": True,
            "migrated": True,
            "recipe_count": session.query(OverlayRecipe).count(),
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "pruned": pruned,
        }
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
            if media == "tv":
                _attach_episode_placeholder_for_tv_section(
                    session, recipe_by_key, variant, st, sid, stype, title, replace=True
                )


def _attach_episode_placeholder_for_tv_section(
    session,
    recipe_by_key: dict[str, OverlayRecipe],
    variant: str,
    server_type: str,
    section_id: str,
    section_type: str,
    library_title: str,
    *,
    replace: bool,
) -> bool:
    ep_key = f"episode.placeholder.{variant}"
    ep_recipe = recipe_by_key.get(ep_key)
    if ep_recipe is None or not recipe_has_overlay_content(ep_recipe):
        return False
    _attach_library_row(
        session,
        ep_recipe,
        server_type,
        section_id,
        section_type,
        library_title,
        replace=replace,
    )
    return True


def _sync_episode_placeholder_attachments_from_tv(
    session,
    recipe_by_key: dict[str, OverlayRecipe],
) -> int:
    """Mirror episode.placeholder attachments onto every TV placeholder library slot that has tv.placeholder."""
    added = 0
    tv_attachments = (
        session.query(OverlayLibraryAttachment)
        .filter(
            OverlayLibraryAttachment.lane == "placeholder",
            OverlayLibraryAttachment.media_type == "tv",
        )
        .all()
    )
    for att in tv_attachments:
        variant = str(att.variant or "default").strip().lower()
        if variant not in {"default", "coming_soon"}:
            continue
        before = (
            session.query(OverlayLibraryAttachment)
            .filter(
                OverlayLibraryAttachment.lane == "placeholder",
                OverlayLibraryAttachment.media_type == "episode",
                OverlayLibraryAttachment.variant == variant,
                OverlayLibraryAttachment.server_type == att.server_type,
                OverlayLibraryAttachment.section_id == att.section_id,
            )
            .count()
        )
        if _attach_episode_placeholder_for_tv_section(
            session,
            recipe_by_key,
            variant,
            str(att.server_type or "plex").strip().lower(),
            _section_id_str(att.section_id),
            str(att.section_type or "show").strip().lower(),
            str(att.library_title or ""),
            replace=False,
        ):
            after = (
                session.query(OverlayLibraryAttachment)
                .filter(
                    OverlayLibraryAttachment.lane == "placeholder",
                    OverlayLibraryAttachment.media_type == "episode",
                    OverlayLibraryAttachment.variant == variant,
                    OverlayLibraryAttachment.server_type == att.server_type,
                    OverlayLibraryAttachment.section_id == att.section_id,
                )
                .count()
            )
            if after > before:
                added += 1
    if added:
        logger.info(
            f"Episode placeholder overlay attachments mirrored from TV slots: added={added}",
            extra={"emoji_type": "info"},
        )
    return added


def _mirror_episode_attachments_after_tv_recipe_change(
    session,
    recipe: OverlayRecipe,
    libraries: list[dict[str, Any]],
    *,
    replace: bool,
) -> None:
    if str(recipe.lane or "").strip().lower() != "placeholder":
        return
    if str(recipe.media_type or "").strip().lower() != "tv":
        return
    variant = str(recipe.variant or "default").strip().lower()
    recipe_by_key = _recipe_index_by_profile_key(session)
    for lib in libraries:
        if not isinstance(lib, dict):
            continue
        enriched = _enrich_library_payload(lib)
        st = str(enriched.get("server_type") or "plex").strip().lower()
        sid = _section_id_str(enriched.get("section_id"))
        stype = str(enriched.get("section_type") or "show").strip().lower()
        title = str(enriched.get("title") or enriched.get("library_title") or sid)
        _attach_episode_placeholder_for_tv_section(
            session, recipe_by_key, variant, st, sid, stype, title, replace=replace
        )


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
    slot_lane = str(recipe.lane or "").strip().lower()
    slot_media = str(recipe.media_type or "movie").strip().lower()
    slot_variant = str(recipe.variant or "default").strip().lower()
    existing = (
        session.query(OverlayLibraryAttachment)
        .filter(
            OverlayLibraryAttachment.server_type == server_type,
            OverlayLibraryAttachment.section_id == section_id,
            OverlayLibraryAttachment.lane == slot_lane,
            OverlayLibraryAttachment.media_type == slot_media,
            OverlayLibraryAttachment.variant == slot_variant,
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
        lane=slot_lane,
        media_type=slot_media,
        variant=slot_variant,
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


def remove_overlay_recipe(recipe_id: int, *, revert_overlays: bool = True) -> dict[str, Any]:
    """Revert overlays on attached libraries (when requested), then delete the recipe row."""
    ensure_overlay_recipes_migrated()
    if not _recipe_has_attachments(int(recipe_id)):
        if not delete_recipe(int(recipe_id)):
            return {"ok": False, "recipe_id": int(recipe_id), "reason": "not_found"}
        return {"ok": True, "recipe_id": int(recipe_id), "deleted": True, "revert": None}

    revert_out: dict[str, Any] | None = None
    if revert_overlays:
        revert_out = revert_overlay_recipe(int(recipe_id))
        if not revert_out.get("ok"):
            return {
                "ok": False,
                "recipe_id": int(recipe_id),
                "reason": str(revert_out.get("reason") or "revert_failed"),
                "revert": revert_out,
            }

    if not delete_recipe(int(recipe_id)):
        return {
            "ok": False,
            "recipe_id": int(recipe_id),
            "reason": "not_found",
            "revert": revert_out,
        }
    out: dict[str, Any] = {
        "ok": True,
        "recipe_id": int(recipe_id),
        "deleted": True,
        "revert": revert_out,
    }
    if isinstance(revert_out, dict) and revert_out.get("task_run_id") is not None:
        out["task_run_id"] = int(revert_out["task_run_id"])
        out["target_count"] = int(revert_out.get("target_count") or 0)
        out["enqueued"] = bool(revert_out.get("enqueued"))
    return out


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
            enriched = _enrich_library_payload(lib)
            ok, err = _library_matches_recipe(recipe, enriched)
            if not ok:
                raise ValueError(err or "library does not match recipe type")
            att = _attach_library_row(
                session,
                recipe,
                str(enriched.get("server_type") or "plex").strip().lower(),
                _section_id_str(enriched.get("section_id")),
                str(enriched.get("section_type") or "movie").strip().lower(),
                str(enriched.get("title") or enriched.get("library_title") or ""),
                replace=replace,
            )
            attached.append(_serialize_attachment(att))
        _mirror_episode_attachments_after_tv_recipe_change(
            session, recipe, libraries, replace=replace
        )
        session.commit()
        return _serialize_recipe(recipe, attached)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def sync_recipe_libraries(recipe_id: int, libraries: list[dict[str, Any]]) -> dict[str, Any]:
    """Set this recipe's library attachments to exactly ``libraries`` (validate + slot replace)."""
    session = get_session()
    try:
        recipe = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(recipe_id)).first()
        if recipe is None:
            raise KeyError(recipe_id)

        def _lib_key(lib: dict[str, Any]) -> tuple[str, str]:
            return (
                str(lib.get("server_type") or "plex").strip().lower(),
                _section_id_str(lib.get("section_id")),
            )

        validated: list[dict[str, Any]] = []
        desired_keys: set[tuple[str, str]] = set()
        for lib in libraries:
            if not isinstance(lib, dict):
                continue
            enriched = _enrich_library_payload(lib)
            ok, err = _library_matches_recipe(recipe, enriched)
            if not ok:
                raise ValueError(err or "library does not match recipe type")
            key = _lib_key(enriched)
            if key in desired_keys:
                continue
            desired_keys.add(key)
            validated.append(enriched)

        current = (
            session.query(OverlayLibraryAttachment)
            .filter(OverlayLibraryAttachment.recipe_id == int(recipe_id))
            .all()
        )
        for att in current:
            key = (str(att.server_type or "").strip().lower(), _section_id_str(att.section_id))
            if key not in desired_keys:
                session.delete(att)

        for lib in validated:
            st, sid = _lib_key(lib)
            _attach_library_row(
                session,
                recipe,
                st,
                sid,
                str(lib.get("section_type") or "movie").strip().lower(),
                str(lib.get("title") or lib.get("library_title") or ""),
                replace=True,
            )

        attachments = (
            session.query(OverlayLibraryAttachment)
            .filter(OverlayLibraryAttachment.recipe_id == int(recipe_id))
            .all()
        )
        _mirror_episode_attachments_after_tv_recipe_change(
            session, recipe, validated, replace=True
        )
        session.commit()
        return _serialize_recipe(recipe, [_serialize_attachment(a) for a in attachments])
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def detach_library(
    server_type: str,
    section_id: int | str,
    *,
    recipe_id: int | None = None,
) -> bool:
    session = get_session()
    try:
        sid = _section_id_str(section_id)
        st = str(server_type or "plex").strip().lower()
        q = session.query(OverlayLibraryAttachment).filter(
            OverlayLibraryAttachment.server_type == st,
            OverlayLibraryAttachment.section_id == sid,
        )
        if recipe_id is None:
            matches = q.all()
            if len(matches) > 1:
                raise ValueError(
                    "recipe_id is required when multiple overlay slots are attached to this library"
                )
            row = matches[0] if matches else None
        else:
            row = q.filter(OverlayLibraryAttachment.recipe_id == int(recipe_id)).first()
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
                    "media_type": str(recipe.media_type or "movie"),
                    "variant": str(recipe.variant or "default"),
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


def _catalog_library_row(server_type: str, section_id: int | str) -> dict[str, Any] | None:
    from services.real_art_library_catalog import list_selectable_real_libraries

    st = str(server_type or "plex").strip().lower()
    sid = _section_id_str(section_id)
    for row in list_selectable_real_libraries():
        if str(row.get("server_type") or "").strip().lower() != st:
            continue
        if _section_id_str(row.get("section_id")) == sid:
            return dict(row)
    return None


def _enrich_library_payload(lib: dict[str, Any]) -> dict[str, Any]:
    """Merge catalog flags (e.g. placeholder section) when the UI omits them."""
    if "is_placeholder_section" in lib:
        return lib
    row = _catalog_library_row(
        str(lib.get("server_type") or "plex"),
        lib.get("section_id"),
    )
    if row is None:
        return lib
    merged = dict(row)
    merged.update(lib)
    return merged


def _library_matches_recipe(recipe: OverlayRecipe, lib: dict[str, Any]) -> tuple[bool, str | None]:
    lib = _enrich_library_payload(lib)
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
    media = str(recipe.media_type or "movie").strip().lower()
    if media == "movie":
        kinds = ["movie"]
    elif media == "episode":
        kinds = ["episode"]
    else:
        kinds = ["tv"]
    return {
        "full": False,
        "kinds": kinds,
        "variants": [str(recipe.variant or "default")],
        "recipe_id": int(recipe.id),
    }


def _overlay_recipe_task_trigger(kind: str, recipe_id: int) -> str:
    """``scheduled_task_run.trigger`` is ``varchar(16)``; keep triggers short."""
    prefix = str(kind).strip().lower()
    rid = int(recipe_id)
    trigger = f"{prefix}:{rid}"
    if len(trigger) <= 16:
        return trigger
    # ``or_run`` + 10-digit id overflows; use minimal prefixes that still fit 12-digit ids.
    short = {"or_run": "or_r", "or_rev": "or_v"}.get(prefix, prefix[:5])
    trigger = f"{short}:{rid}"
    return trigger if len(trigger) <= 16 else f"{short}:{rid % 10 ** (16 - len(short) - 1)}"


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


def run_overlay_recipe(
    recipe_id: int,
    *,
    trigger: str = "manual",
    overlay_sync_task_run_id: int | None = None,
) -> dict[str, Any]:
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
        layout_art = placeholder_layout_art_for_recipe(recipe)
        from services.source_of_truth.placeholder_art_reconciler import enqueue_placeholder_art_backfill_all

        summary["placeholder"] = enqueue_placeholder_art_backfill_all(
            source=f"overlay_recipe:{recipe_id}",
            layout_art=layout_art,
            skip_determination=False,
            art_scope="all",
            recipe_attachments=attachments,
            task_run_id=overlay_sync_task_run_id,
        )
    else:
        from services.source_of_truth.real_art_reconciler import enqueue_real_art_refresh
        from services.task_live_progress import publish_real_art_live
        from services.task_run_history import begin_task_run, finish_task_run

        layout_art = real_layout_art_for_recipe(recipe)
        source = f"overlay_recipe:{recipe_id}"
        parent_sync_id = int(overlay_sync_task_run_id) if overlay_sync_task_run_id is not None else None
        standalone_tid: int | None = None
        if parent_sync_id is not None:
            task_run_id = parent_sync_id
        else:
            task_run_id = begin_task_run(task_key="real_art_refresh", trigger="manual")
            standalone_tid = int(task_run_id)
        publish_real_art_live(
            int(task_run_id),
            recipe_id=int(recipe_id) if parent_sync_id is not None else None,
            phase="scanning",
            scanned=0,
            queued=0,
            batches_total=0,
        )
        real_runs: list[dict[str, Any]] = []
        any_work = False
        targets = 0
        for att in attachments:
            sid: int | str = (
                int(att.section_id) if str(att.section_id).isdigit() else str(att.section_id).strip()
            )
            out = enqueue_real_art_refresh(
                layout_art=layout_art,
                section_id=sid,
                server_type=str(att.server_type or "plex"),
                source=source,
                task_run_id=int(task_run_id),
                recipe_id=int(recipe_id),
                async_collect=True,
            )
            if isinstance(out, dict) and out.get("enqueued"):
                any_work = True
                targets += int(out.get("target_count") or 0)
            real_runs.append(
                {
                    "server_type": att.server_type,
                    "section_id": sid,
                    **(out if isinstance(out, dict) else {}),
                }
            )
        if parent_sync_id is not None and any_work:
            publish_real_art_live(
                parent_sync_id,
                recipe_id=int(recipe_id),
                phase="uploading",
                scanned=0,
                queued=targets,
                batches_total=0,
            )
        elif parent_sync_id is None and not any_work:
            publish_real_art_live(
                int(task_run_id),
                phase="done",
                scanned=0,
                queued=0,
                batches_done=0,
                batches_total=0,
                failed=0,
            )
            finish_task_run(
                int(task_run_id),
                status="done",
                summary={"real_art": {"real_runs": real_runs, "mode": "apply"}, "overlay_recipe_id": int(recipe_id)},
            )
        summary["real"] = real_runs
        if standalone_tid is not None:
            summary["task_run_id"] = standalone_tid
        elif parent_sync_id is not None:
            summary["overlay_sync_task_run_id"] = parent_sync_id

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

    out: dict[str, Any] = {"ok": True, "recipe_id": int(recipe_id), "trigger": trigger, "summary": summary}
    tid = summary.get("task_run_id")
    if isinstance(tid, int):
        out["task_run_id"] = tid
    return out


def _real_revert_entity_types(recipe: OverlayRecipe) -> tuple[str, ...]:
    media = str(recipe.media_type or "movie").strip().lower()
    if media == "movie":
        return ("movie",)
    if media == "episode":
        return ("episode",)
    return ("series", "season")


def _placeholder_api_entity_types(recipe: OverlayRecipe) -> tuple[str, ...] | None:
    media = str(recipe.media_type or "movie").strip().lower()
    if media == "movie":
        return ("placeholder_movie",)
    if media == "tv":
        return ("placeholder_series",)
    return None


def revert_overlay_recipe(recipe_id: int, *, disable_recipe: bool = False) -> dict[str, Any]:
    """Revert overlays for one recipe on its attached libraries (real API and placeholder sidecar/API)."""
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
        if disable_recipe and recipe is not None:
            recipe.enabled = False
            session.add(recipe)
            session.commit()
    finally:
        session.close()
    if not attachments:
        return {"ok": False, "recipe_id": int(recipe_id), "reason": "no_libraries_attached"}

    from services.source_of_truth.real_art_reconciler import enqueue_real_art_revert
    from services.task_live_progress import publish_real_art_live
    from services.task_run_history import begin_task_run, finish_task_run, mutate_task_run_summary

    profile_key = recipe_profile_key(recipe)
    lane = str(recipe.lane or "").strip().lower()
    source = f"overlay_recipe_revert:{recipe_id}"
    task_run_id = begin_task_run(
        task_key="real_art_refresh", trigger=_overlay_recipe_task_trigger("or_rev", recipe_id)
    )
    publish_real_art_live(
        int(task_run_id),
        phase="reverting",
        queued=0,
        batches_done=0,
        batches_total=0,
        reverted=0,
    )

    api_results: list[dict[str, Any]] = []
    sidecar_result: dict[str, Any] = {}
    any_enqueued = False
    total_targets = 0
    total_jobs = 0

    api_entity_types: tuple[str, ...] | None
    if lane == "real":
        api_entity_types = _real_revert_entity_types(recipe)
    else:
        api_entity_types = _placeholder_api_entity_types(recipe)

    if api_entity_types:
        for att in attachments:
            sid: int | str = (
                int(att.section_id) if str(att.section_id).isdigit() else str(att.section_id).strip()
            )
            out = enqueue_real_art_revert(
                section_id=sid,
                server_type=str(att.server_type or "plex"),
                source=source,
                task_run_id=int(task_run_id),
                recipe_id=int(recipe_id),
                profile_key=profile_key,
                entity_types=api_entity_types,
            )
            api_results.append(
                {"server_type": att.server_type, "section_id": sid, **(out if isinstance(out, dict) else {})}
            )
            if isinstance(out, dict) and out.get("enqueued"):
                any_enqueued = True
                total_targets += int(out.get("target_count") or 0)
                total_jobs += int(out.get("jobs_created") or 0)

    if lane == "placeholder":
        from services.source_of_truth.placeholder_art_revert import enqueue_placeholder_art_revert

        sidecar_result = enqueue_placeholder_art_revert(
            recipe=recipe,
            attachments=attachments,
            task_run_id=int(task_run_id),
            source=source,
        )
        if isinstance(sidecar_result, dict) and sidecar_result.get("enqueued"):
            any_enqueued = True
            total_targets += int(sidecar_result.get("target_count") or 0)
            total_jobs += int(sidecar_result.get("jobs_created") or 0)

    if any_enqueued:
        publish_real_art_live(
            int(task_run_id),
            phase="reverting",
            scanned=0,
            queued=total_targets,
            batches_done=0,
            batches_total=total_jobs,
            reverted=0,
        )
        try:

            def _mutator(summary: dict[str, Any]) -> dict[str, Any]:
                summary["real_art"] = {
                    **(summary.get("real_art") if isinstance(summary.get("real_art"), dict) else {}),
                    "queued": total_targets,
                    "batches_total": total_jobs,
                    "jobs_created": total_jobs,
                    "mode": "revert",
                    "overlay_recipe_id": int(recipe_id),
                }
                return summary

            mutate_task_run_summary(int(task_run_id), _mutator)
        except Exception:
            pass
    else:
        ok = all(isinstance(r, dict) and r.get("ok") for r in api_results) and (
            not sidecar_result or bool(sidecar_result.get("ok"))
        )
        publish_real_art_live(
            int(task_run_id),
            phase="done",
            queued=0,
            batches_done=0,
            batches_total=0,
            reverted=0,
            failed=0 if ok else 1,
        )
        finish_task_run(
            int(task_run_id),
            status="done" if ok else "failed",
            summary={
                "real_art": {
                    "reverts": api_results,
                    "placeholder_sidecar": sidecar_result,
                    "mode": "revert",
                },
                "overlay_recipe_id": int(recipe_id),
            },
        )

    out: dict[str, Any] = {
        "ok": True,
        "recipe_id": int(recipe_id),
        "enqueued": any_enqueued,
        "target_count": total_targets,
        "task_run_id": int(task_run_id),
        "reverts": api_results,
        "placeholder_sidecar": sidecar_result,
        "recipe_disabled": bool(disable_recipe),
    }
    return out


def _overlay_phase_metrics(succeeded: int, failed: int) -> list[dict[str, Any]]:
    return [
        {"label": "Succeeded", "value": int(succeeded)},
        {"label": "Failed", "value": int(failed)},
    ]


def _json_safe_overlay_run_results(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip in-memory scan payloads before persisting on scheduled_task_run.summary."""
    safe: dict[str, Any] = {
        "total": int(payload.get("total") or 0),
        "ran": int(payload.get("ran") or 0),
        "failed": int(payload.get("failed") or 0),
        "skipped": int(payload.get("skipped") or 0),
    }
    plan = payload.get("plan")
    if isinstance(plan, dict):
        safe["plan"] = dict(plan)
    rows: list[dict[str, Any]] = []
    for item in list(payload.get("results") or []):
        if not isinstance(item, dict):
            continue
        row: dict[str, Any] = {
            "ok": bool(item.get("ok")),
            "recipe_id": int(item.get("recipe_id") or 0),
        }
        if item.get("error"):
            row["error"] = str(item.get("error"))
        if item.get("update_error"):
            row["update_error"] = str(item.get("update_error"))
        scan = item.get("scan_summary")
        if isinstance(scan, dict):
            row["scan_summary"] = dict(scan)
        update = item.get("update")
        if isinstance(update, dict):
            row["update"] = {
                k: update[k]
                for k in (
                    "ok",
                    "enqueued",
                    "batch_count",
                    "jobs_created",
                    "placeholder_count",
                    "target_count",
                    "reason",
                )
                if k in update
            }
        rows.append(row)
    safe["results"] = rows
    return safe


def _scan_summary_from_hold(hold: dict[str, Any]) -> dict[str, Any]:
    lane = str(hold.get("lane") or "").strip().lower()
    rid = int(hold.get("recipe_id") or 0)
    if lane == "placeholder":
        needed = len(hold.get("needed_ids") or [])
        return {
            "recipe_id": rid,
            "lane": lane,
            "scan_total": int(hold.get("scan_total") or 0),
            "needed_count": needed,
        }
    targets = len(hold.get("targets") or [])
    return {
        "recipe_id": rid,
        "lane": lane,
        "scan_total": int(hold.get("scan_total") or 0),
        "needed_count": targets,
    }


def _placeholder_batch_count(placeholder_count: int) -> int:
    from services.source_of_truth.placeholder_art_reconciler import art_refresh_job_batch_size

    n = max(0, int(placeholder_count))
    if n <= 0:
        return 0
    size = max(1, int(art_refresh_job_batch_size()))
    return (n + size - 1) // size


def _real_batch_count(target_count: int) -> int:
    from services.source_of_truth.real_art_reconciler import _REAL_ART_BATCH_SIZE

    n = max(0, int(target_count))
    if n <= 0:
        return 0
    return (n + _REAL_ART_BATCH_SIZE - 1) // _REAL_ART_BATCH_SIZE


def _collect_placeholder_ids_for_recipe(
    session,
    *,
    recipe: OverlayRecipe,
    attachments: list[OverlayLibraryAttachment],
) -> tuple[dict[str, Any], list[int]]:
    from services.placeholder_overlay_recipe import filter_placeholder_ids_for_recipe_attachments

    layout_art, ids = _placeholder_layout_ids_for_recipe(session, recipe)
    if attachments and ids:
        ids = filter_placeholder_ids_for_recipe_attachments(session, ids, list(attachments))
    return layout_art, ids


def _placeholder_layout_ids_for_recipe(session, recipe: OverlayRecipe) -> tuple[dict[str, Any], list[int]]:
    from services.source_of_truth.placeholder_art_reconciler import (
        collect_placeholder_ids_for_art_scope,
        collect_placeholder_ids_for_layout_art,
    )

    layout_art = placeholder_layout_art_for_recipe(recipe)
    if layout_art and not bool(layout_art.get("full")):
        ids = collect_placeholder_ids_for_layout_art(
            session,
            kinds=layout_art.get("kinds") or [],
            variants=layout_art.get("variants") or [],
        )
    else:
        ids = collect_placeholder_ids_for_art_scope(session, "all")
    return layout_art, ids


def _scan_placeholder_overlay_recipe(
    sync_task_run_id: int | None,
    row: dict[str, Any],
    *,
    recipe: OverlayRecipe,
    attachments: list[OverlayLibraryAttachment],
    preloaded_ids: list[int] | None = None,
) -> dict[str, Any]:
    from services.overlay_sync_live import (
        finish_overlay_recipe_scan,
        publish_overlay_recipe_determine_live,
        publish_overlay_sync_live,
    )
    from services.source_of_truth.placeholder_art_reconciler import determine_art_refresh_ids
    from services.task_run_history import mutate_task_run_summary

    rid = int(row["id"])
    layout_art = placeholder_layout_art_for_recipe(recipe)
    session = get_session()
    try:
        if preloaded_ids is not None:
            ids = list(preloaded_ids)
        else:
            layout_art, ids = _collect_placeholder_ids_for_recipe(
                session, recipe=recipe, attachments=attachments
            )
        total = len(ids)

        def on_progress(scanned: int, scan_total: int, needed: int) -> None:
            if sync_task_run_id is None:
                return
            publish_overlay_recipe_determine_live(
                int(sync_task_run_id),
                recipe_id=rid,
                scanned=int(scanned),
                total=int(scan_total),
                needed=int(needed),
            )

        if sync_task_run_id is not None:
            on_progress(0, total, 0)
        needed_ids = determine_art_refresh_ids(
            session,
            ids,
            art_scope="all",
            recipe_id=rid,
            on_progress=on_progress,
        )
        skipped = max(0, total - len(needed_ids))
        scanned_done = total

        def _finish(summary: dict[str, Any]) -> dict[str, Any]:
            return finish_overlay_recipe_scan(
                summary,
                recipe_id=rid,
                scan_done=scanned_done,
                scan_total=total,
                scan_needed=len(needed_ids),
                scan_skipped=skipped,
                failed=False,
            )

        if sync_task_run_id is not None:
            mutate_task_run_summary(int(sync_task_run_id), _finish)
            publish_overlay_sync_live(int(sync_task_run_id))
        return {
            "recipe_id": rid,
            "lane": "placeholder",
            "needed_ids": needed_ids,
            "layout_art": layout_art,
            "scan_total": total,
        }
    finally:
        session.close()


def _scan_real_overlay_recipe(
    sync_task_run_id: int | None,
    row: dict[str, Any],
    *,
    recipe: OverlayRecipe,
    attachments: list[OverlayLibraryAttachment],
    preloaded_indexes: dict[tuple[str, str], dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    from services.overlay_sync_live import finish_overlay_recipe_scan, publish_overlay_sync_live
    from services.source_of_truth.real_art_reconciler import collect_real_art_targets
    from services.task_run_history import mutate_task_run_summary

    rid = int(row["id"])
    layout_art = real_layout_art_for_recipe(recipe)
    source = f"overlay_recipe:{rid}"
    session = get_session()
    try:
        targets: list[dict[str, Any]] = []
        collect_stats: dict[str, int] = {
            "scanned": 0,
            "queued": 0,
            "unchanged": 0,
            "skipped_other": 0,
            "scan_total": 0,
        }
        jobs_created = [0]
        for att in attachments:
            sid: int | str = (
                int(att.section_id) if str(att.section_id).isdigit() else str(att.section_id).strip()
            )
            chunk = collect_real_art_targets(
                session,
                layout_art=layout_art,
                section_id=sid,
                server_type=str(att.server_type or "plex"),
                fingerprint_only=True,
                stream_batches=False,
                task_run_id=int(sync_task_run_id) if sync_task_run_id is not None else None,
                source=source,
                jobs_created=jobs_created,
                collect_stats=collect_stats,
                preloaded_indexes=preloaded_indexes,
            )
            targets.extend(chunk)
        scanned = int(collect_stats.get("scanned") or 0)
        scan_total = int(collect_stats.get("scan_total") or 0) or scanned
        needed = len(targets)
        skipped = max(0, int(collect_stats.get("unchanged") or 0) + int(collect_stats.get("skipped_other") or 0))

        def _finish(summary: dict[str, Any]) -> dict[str, Any]:
            return finish_overlay_recipe_scan(
                summary,
                recipe_id=rid,
                scan_done=scanned,
                scan_total=scan_total,
                scan_needed=needed,
                scan_skipped=skipped,
                failed=False,
            )

        if sync_task_run_id is not None:
            mutate_task_run_summary(int(sync_task_run_id), _finish)
            publish_overlay_sync_live(int(sync_task_run_id))
        return {
            "recipe_id": rid,
            "lane": "real",
            "targets": targets,
            "layout_art": layout_art,
            "scan_total": scan_total,
        }
    finally:
        session.close()


def _enqueue_placeholder_overlay_updates(
    sync_task_run_id: int,
    *,
    recipe_id: int,
    needed_ids: list[int],
    layout_art: dict[str, Any] | None,
    source: str,
    art_backfill_started: list[bool],
) -> dict[str, Any]:
    if not needed_ids:
        return {"ok": True, "enqueued": False, "batch_count": 0, "placeholder_count": 0}
    from services.source_of_truth.placeholder_art_reconciler import (
        ART_BACKFILL_REFRESH_ON_COMPLETION_KEY,
        ART_BACKFILL_RUN_ID_KEY,
        ART_BACKFILL_TASK_RUN_ID_KEY,
        art_scope_uses_section_completion_refresh,
        enqueue_placeholder_art_refresh,
    )
    from services.task_run_phases import FULL_SYNC_TASK_RUN_ID_KEY
    from services.task_run_phases import begin_art_backfill_phase, note_art_backfill_jobs_enqueued
    import uuid

    session = get_session()
    try:
        run_id = uuid.uuid4().hex
        batch_index_base = 0
        reuse_existing = False
        try:
            from services.task_run_phases import _load_summary

            summary = _load_summary(int(sync_task_run_id))
            art = summary.get("art_backfill") if isinstance(summary.get("art_backfill"), dict) else {}
            existing_id = str(art.get("run_id") or "").strip()
            if existing_id and str(art.get("status") or "").strip().lower() == "working":
                run_id = existing_id
                batch_index_base = max(0, int(art.get("batch_count") or 0))
                reuse_existing = True
        except Exception:
            pass
        extras: dict[str, Any] = {
            ART_BACKFILL_RUN_ID_KEY: run_id,
            ART_BACKFILL_REFRESH_ON_COMPLETION_KEY: art_scope_uses_section_completion_refresh("all"),
            "art_backfill_source": source,
            "art_scope": "all",
            "coming_soon_only": False,
            "batch_index_base": int(batch_index_base),
            FULL_SYNC_TASK_RUN_ID_KEY: int(sync_task_run_id),
            ART_BACKFILL_TASK_RUN_ID_KEY: int(sync_task_run_id),
        }
        if layout_art:
            extras["layout_art"] = dict(layout_art)
        out = enqueue_placeholder_art_refresh(
            list(needed_ids),
            session=session,
            merge_into_pending=False,
            payload_extras=extras,
            skip_determination=True,
        )
        batch_count = int(out.get("jobs_created") or 0)
        if batch_count > 0:
            if reuse_existing or art_backfill_started[0]:
                note_art_backfill_jobs_enqueued(
                    int(sync_task_run_id),
                    art_run_id=run_id,
                    placeholder_count=len(needed_ids),
                    batch_count=batch_count,
                    source=source,
                )
            else:
                begin_art_backfill_phase(
                    int(sync_task_run_id),
                    art_run_id=run_id,
                    placeholder_count=len(needed_ids),
                    batch_count=batch_count,
                    source=source,
                    determination_skipped=True,
                )
                art_backfill_started[0] = True
        session.commit()
        out["batch_count"] = batch_count
        out["enqueued"] = bool(out.get("ok")) and batch_count > 0
        return out
    finally:
        session.close()


def run_all_enabled_overlay_recipes(
    *,
    force: bool = False,
    phases: Any | None = None,
    task_run_id: int | None = None,
    recipe_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Two-phase overlay sync: scan all recipes, then enqueue all updates."""
    recipes = list_recipes()
    scope: set[int] | None = None
    if recipe_ids:
        scope = {int(x) for x in recipe_ids if int(x) >= 1}
    disabled = 0
    no_libraries = 0
    out_of_scope = 0
    eligible: list[dict[str, Any]] = []
    for row in recipes:
        rid = int(row.get("id") or 0)
        if scope is not None and rid not in scope:
            out_of_scope += 1
            continue
        if not row.get("enabled"):
            disabled += 1
            continue
        if not row.get("attachments"):
            no_libraries += 1
            continue
        eligible.append(row)
    eligible.sort(key=lambda r: int(r.get("id") or 0))
    skipped = disabled + no_libraries + out_of_scope

    plan_metrics = {
        "overlays_to_run": len(eligible),
        "disabled": disabled,
        "no_libraries_attached": no_libraries,
    }

    sync_task_run_id: int | None = None
    if task_run_id is not None:
        sync_task_run_id = int(task_run_id)
    elif phases is not None:
        sync_task_run_id = int(phases.task_run_id)

    scan_holds: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0
    results: list[dict[str, Any]] = []

    preloaded_ph_ids: dict[int, list[int]] = {}
    preloaded_real_indexes: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    initial_scan_totals: dict[int, int] = {}

    if sync_task_run_id is not None and eligible:
        from services.overlay_sync_live import seed_overlay_sync_recipes

        seed_overlay_sync_recipes(int(sync_task_run_id), eligible)

    if phases is not None and eligible:
        phases.begin("scanning", "Scanning")

    if eligible:
        from services.source_of_truth.real_art_reconciler import estimate_real_recipe_scan_total
        from services.task_run_cancel import ensure_task_run_not_cancelled

        pre_sess = get_session()
        try:
            placeholder_layout_ids: dict[int, set[int]] = {}
            union_placeholder_ids: set[int] = set()
            for row in eligible:
                if sync_task_run_id is not None:
                    ensure_task_run_not_cancelled(int(sync_task_run_id))
                rid = int(row["id"])
                recipe = pre_sess.query(OverlayRecipe).filter(OverlayRecipe.id == int(rid)).first()
                attachments = (
                    pre_sess.query(OverlayLibraryAttachment)
                    .filter(OverlayLibraryAttachment.recipe_id == int(rid))
                    .all()
                )
                if recipe is None or not attachments:
                    continue
                lane = str(recipe.lane or "").strip().lower()
                try:
                    if lane == "placeholder":
                        _, ids = _placeholder_layout_ids_for_recipe(pre_sess, recipe)
                        placeholder_layout_ids[rid] = set(ids)
                        union_placeholder_ids.update(ids)
                    else:
                        layout_art = real_layout_art_for_recipe(recipe)
                        initial_scan_totals[rid] = estimate_real_recipe_scan_total(
                            layout_art=layout_art,
                            attachments=attachments,
                            preloaded_indexes=preloaded_real_indexes,
                        )
                except Exception as exc:
                    logger.debug(
                        f"Overlay sync pre-count skipped recipe_id={rid}: {exc}",
                        extra={"emoji_type": "debug"},
                    )
            if union_placeholder_ids:
                from services.placeholder_overlay_recipe import assign_placeholder_ids_to_recipes

                assigned = assign_placeholder_ids_to_recipes(pre_sess, sorted(union_placeholder_ids))
                for rid, layout_ids in placeholder_layout_ids.items():
                    ids = [pid for pid in assigned.get(int(rid), []) if pid in layout_ids]
                    preloaded_ph_ids[rid] = ids
                    initial_scan_totals[rid] = len(ids)
        finally:
            pre_sess.close()

        if sync_task_run_id is not None:
            from services.overlay_sync_live import apply_overlay_recipe_scan_totals

            apply_overlay_recipe_scan_totals(int(sync_task_run_id), initial_scan_totals)

    from services.task_run_cancel import ensure_task_run_not_cancelled

    for row in eligible:
        if sync_task_run_id is not None:
            ensure_task_run_not_cancelled(int(sync_task_run_id))
        rid = int(row["id"])
        session = get_session()
        try:
            recipe = session.query(OverlayRecipe).filter(OverlayRecipe.id == int(rid)).first()
            attachments = (
                session.query(OverlayLibraryAttachment)
                .filter(OverlayLibraryAttachment.recipe_id == int(rid))
                .all()
            )
        finally:
            session.close()
        if recipe is None or not attachments:
            failed += 1
            results.append({"ok": False, "recipe_id": rid, "error": "recipe_unavailable"})
            continue
        lane = str(recipe.lane or "").strip().lower()
        try:
            if lane == "placeholder":
                hold = _scan_placeholder_overlay_recipe(
                    sync_task_run_id,
                    row,
                    recipe=recipe,
                    attachments=attachments,
                    preloaded_ids=preloaded_ph_ids.get(rid),
                )
            else:
                hold = _scan_real_overlay_recipe(
                    sync_task_run_id,
                    row,
                    recipe=recipe,
                    attachments=attachments,
                    preloaded_indexes=preloaded_real_indexes,
                )
            scan_holds.append(hold)
            succeeded += 1
            results.append(
                {"ok": True, "recipe_id": rid, "scan_summary": _scan_summary_from_hold(hold)}
            )
        except Exception as exc:
            from services.task_run_cancel import TaskRunCancelled

            if isinstance(exc, TaskRunCancelled):
                raise
            logger.error(
                f"Overlay sync scan failed recipe_id={rid} name={row.get('name')!r}: {exc}",
                exc_info=True,
                extra={"emoji_type": "error"},
            )
            failed += 1
            results.append({"ok": False, "recipe_id": rid, "error": str(exc)})
            if sync_task_run_id is not None:
                from services.overlay_sync_live import finish_overlay_recipe_scan
                from services.task_run_history import mutate_task_run_summary

                def _fail(summary: dict[str, Any]) -> dict[str, Any]:
                    return finish_overlay_recipe_scan(
                        summary,
                        recipe_id=rid,
                        scan_done=0,
                        scan_total=0,
                        scan_needed=0,
                        failed=True,
                    )

                try:
                    mutate_task_run_summary(int(sync_task_run_id), _fail)
                except Exception:
                    pass

    if phases is not None:
        phases.end(
            "scanning",
            status="failed" if failed and succeeded == 0 else "done",
            done=max(succeeded, 0),
            total=max(len(eligible), 1),
            metrics=_overlay_phase_metrics(succeeded, failed),
        )

    updating_totals: dict[int, dict[str, int]] = {}
    for hold in scan_holds:
        rid = int(hold["recipe_id"])
        if str(hold.get("lane") or "") == "placeholder":
            n = len(hold.get("needed_ids") or [])
            updating_totals[rid] = {
                "update_total": n,
                "batches_total": _placeholder_batch_count(n),
            }
        else:
            n = len(hold.get("targets") or [])
            updating_totals[rid] = {
                "update_total": n,
                "batches_total": _real_batch_count(n),
            }

    if sync_task_run_id is not None:
        from services.overlay_sync_live import begin_overlay_updating_phase, publish_overlay_sync_live

        begin_overlay_updating_phase(int(sync_task_run_id), per_recipe=updating_totals)

    if phases is not None:
        phases.begin("updating", "Updating")

    art_backfill_started = [False]
    any_update_work = False
    for hold in scan_holds:
        if sync_task_run_id is not None:
            from services.task_run_cancel import ensure_task_run_not_cancelled

            ensure_task_run_not_cancelled(int(sync_task_run_id))
        rid = int(hold["recipe_id"])
        source = f"overlay_recipe:{rid}"
        out: dict[str, Any] = {"enqueued": False}
        try:
            if str(hold.get("lane") or "") == "placeholder":
                if sync_task_run_id is None:
                    continue
                out = _enqueue_placeholder_overlay_updates(
                    int(sync_task_run_id),
                    recipe_id=rid,
                    needed_ids=list(hold.get("needed_ids") or []),
                    layout_art=hold.get("layout_art") if isinstance(hold.get("layout_art"), dict) else None,
                    source=source,
                    art_backfill_started=art_backfill_started,
                )
                any_update_work = any_update_work or bool(out.get("enqueued"))
            elif sync_task_run_id is not None:
                targets = list(hold.get("targets") or [])
                if targets:
                    from services.source_of_truth.real_art_reconciler import enqueue_real_art_refresh_targets

                    session = get_session()
                    try:
                        out = enqueue_real_art_refresh_targets(
                            session,
                            targets,
                            task_run_id=int(sync_task_run_id),
                            recipe_id=rid,
                            source=source,
                            update_summary=False,
                        )
                        session.commit()
                        any_update_work = True
                    finally:
                        session.close()
                else:
                    out = {"enqueued": False}
            for item in results:
                if int(item.get("recipe_id") or 0) == rid and item.get("ok"):
                    item["update"] = out
        except Exception as exc:
            failed += 1
            for item in results:
                if int(item.get("recipe_id") or 0) == rid:
                    item["ok"] = False
                    item["update_error"] = str(exc)

    if sync_task_run_id is not None:
        publish_overlay_sync_live(int(sync_task_run_id))

    if phases is not None:
        upd_done = 0
        upd_total = 0
        if sync_task_run_id is not None:
            from services.task_run_phases import _load_summary
            from services.overlay_sync_live import OVERLAY_SYNC_RECIPES_KEY

            snap = _load_summary(int(sync_task_run_id))
            raw_recipes = snap.get(OVERLAY_SYNC_RECIPES_KEY)
            recipe_rows = raw_recipes.values() if isinstance(raw_recipes, dict) else []
            for row in recipe_rows:
                if not isinstance(row, dict):
                    continue
                ut = int(row.get("update_total") or 0)
                if ut <= 0:
                    continue
                upd_total += ut
                upd_done += int(row.get("update_done") or 0)
        end_status = "working" if any_update_work else "skipped"
        if upd_total <= 0 and not any_update_work:
            end_status = "skipped"
        phases.end(
            "updating",
            status=end_status,
            done=upd_done,
            total=max(upd_total, 1) if upd_total else 0,
            metrics=_overlay_phase_metrics(succeeded, failed),
        )

    ran = succeeded
    return _json_safe_overlay_run_results(
        {
            "total": ran + failed,
            "ran": ran,
            "failed": failed,
            "skipped": skipped,
            "plan": plan_metrics,
            "results": results,
        }
    )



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