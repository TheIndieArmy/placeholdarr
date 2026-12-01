"""Optional Plex collection linked to a Catalog source list (Phase 4).

Catalog owns membership and stubs. The collection is only a Recommended view of
playable members in one Plex section (rank order). Complex TMDB shelves stay in
the Collections recipe creator.
"""

from __future__ import annotations

from typing import Any

from core.config import settings
from core.logger import logger
from services.media_servers import plex_collections as pc
from services.postgres.db import get_session
from services.postgres.models import CatalogSource, CatalogSourceMember


def normalize_plex_collection_config(raw: Any) -> dict[str, Any]:
    """Normalize config.plex_collection prefs (user-facing; no ratingKeys)."""
    cfg = raw if isinstance(raw, dict) else {}
    visible_raw = cfg.get("visible_on") if isinstance(cfg.get("visible_on"), dict) else {}
    title = cfg.get("title")
    title_text = str(title).strip() if title is not None else ""
    section_raw = cfg.get("plex_section_id")
    try:
        section_id = int(section_raw) if section_raw not in (None, "", False) else 0
    except (TypeError, ValueError):
        section_id = 0
    return {
        "enabled": bool(cfg.get("enabled")),
        "title": title_text or None,
        "plex_section_id": section_id if section_id > 0 else None,
        "adopt_existing": bool(cfg.get("adopt_existing")),
        "visible_on": {
            "library": bool(visible_raw.get("library")),
            "home": bool(visible_raw.get("home")),
            "shared": bool(visible_raw.get("shared")),
        },
        "delete_on_disable": True if "delete_on_disable" not in cfg else bool(cfg.get("delete_on_disable")),
    }


def plex_collection_prefs(source_config: Any) -> dict[str, Any]:
    cfg = source_config if isinstance(source_config, dict) else {}
    return normalize_plex_collection_config(cfg.get("plex_collection"))


def collection_title_for_source(source: CatalogSource, prefs: dict[str, Any] | None = None) -> str:
    prefs = prefs or plex_collection_prefs(source.config)
    override = str(prefs.get("title") or "").strip()
    if override:
        return override
    return str(source.name or "").strip() or f"Catalog list {int(source.id)}"


def resolve_collection_section_id(prefs: dict[str, Any]) -> int | None:
    configured = prefs.get("plex_section_id")
    if configured:
        try:
            sid = int(configured)
            if sid > 0:
                return sid
        except (TypeError, ValueError):
            pass
    fallback = int(getattr(settings, "CATALOG_SOURCED_PLEX_SECTION_ID", 0) or 0)
    return fallback if fallback > 0 else None


def _active_member_key_groups(session, source_id: int) -> list[list[str]]:
    rows = (
        session.query(CatalogSourceMember)
        .filter(
            CatalogSourceMember.source_id == int(source_id),
            CatalogSourceMember.media_type == "movie",
            CatalogSourceMember.missing_since.is_(None),
        )
        .order_by(CatalogSourceMember.rank.asc())
        .all()
    )
    groups: list[list[str]] = []
    for row in rows:
        cid = str(row.canonical_id or "").strip()
        if not cid.isdigit():
            continue
        groups.append([f"tmdb:{int(cid)}"])
    return groups


def sync_catalog_source_plex_collection(source_id: int) -> dict[str, Any]:
    """Sync playable membership into the linked Plex collection (no-op if disabled)."""
    session = get_session()
    try:
        source = session.get(CatalogSource, int(source_id))
        if source is None:
            return {"ok": False, "skipped": True, "reason": "source_not_found"}
        prefs = plex_collection_prefs(source.config)
        if not prefs.get("enabled"):
            return {"ok": True, "skipped": True, "reason": "plex_collection_disabled"}
        if not bool(source.enabled):
            return {"ok": True, "skipped": True, "reason": "source_disabled"}

        section_id = resolve_collection_section_id(prefs)
        if not section_id:
            result = {
                "ok": False,
                "error": "Set a Plex section for this collection (or Catalog sourced Plex section).",
                "enabled": True,
            }
            _merge_plex_summary(session, source, result)
            session.commit()
            return result

        title = collection_title_for_source(source, prefs)
        key_groups = _active_member_key_groups(session, int(source.id))
        try:
            items, missing = pc.resolve_items_in_section(int(section_id), "movie", key_groups)
        except pc.PlexCollectionsError as exc:
            result = {"ok": False, "error": str(exc), "enabled": True, "section_id": int(section_id)}
            _merge_plex_summary(session, source, result)
            session.commit()
            return result
        except Exception as exc:
            logger.warning(
                f"catalog_plex_collection resolve failed for source {source_id}: {exc}",
                extra={"emoji_type": "warning"},
            )
            result = {"ok": False, "error": str(exc), "enabled": True, "section_id": int(section_id)}
            _merge_plex_summary(session, source, result)
            session.commit()
            return result

        known = pc.lookup_stored_key(source.plex_collection_keys, int(section_id), title)
        try:
            stats = pc.sync_collection(
                int(section_id),
                "movie",
                title,
                items,
                catalog_source_id=int(source.id),
                known_rating_key=known,
                adopt_unlabeled=bool(prefs.get("adopt_existing")),
                visible_on=prefs.get("visible_on"),
            )
        except pc.CollectionTitleConflict as exc:
            result = {
                "ok": False,
                "error": str(exc),
                "conflicts": list(exc.conflicts or []),
                "enabled": True,
                "section_id": int(section_id),
                "title": title,
                "unresolved": len(missing),
                "resolved": len(items),
            }
            _merge_plex_summary(session, source, result)
            session.commit()
            return result
        except pc.PlexCollectionsError as exc:
            result = {
                "ok": False,
                "error": str(exc),
                "enabled": True,
                "section_id": int(section_id),
                "title": title,
            }
            _merge_plex_summary(session, source, result)
            session.commit()
            return result

        source.plex_collection_keys = pc.set_stored_key(
            source.plex_collection_keys if isinstance(source.plex_collection_keys, dict) else {},
            int(section_id),
            title,
            stats.get("rating_key"),
        )
        result = {
            "ok": True,
            "enabled": True,
            "section_id": int(section_id),
            "title": title,
            "added": int(stats.get("added") or 0),
            "removed": int(stats.get("removed") or 0),
            "total": int(stats.get("total") or 0),
            "created": bool(stats.get("created")),
            "adopted": bool(stats.get("adopted")),
            "rating_key": stats.get("rating_key"),
            "resolved": len(items),
            "unresolved": len(missing),
        }
        _merge_plex_summary(session, source, result)
        session.add(source)
        session.commit()
        return result
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"catalog_plex_collection sync failed for source {source_id}: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "error": str(exc)}
    finally:
        session.close()


def teardown_catalog_source_plex_collection(
    source_id: int,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Remove the owned Plex collection when configured (or always when ``force``).

    ``force`` is used on source delete. Otherwise respects ``delete_on_disable``.
    """
    session = get_session()
    try:
        source = session.get(CatalogSource, int(source_id))
        if source is None:
            return {"ok": True, "skipped": True, "reason": "source_not_found"}
        prefs = plex_collection_prefs(source.config)
        if not force and not prefs.get("delete_on_disable"):
            return {"ok": True, "skipped": True, "reason": "delete_on_disable_false"}

        section_id = resolve_collection_section_id(prefs)
        title = collection_title_for_source(source, prefs)
        known = None
        if section_id:
            known = pc.lookup_stored_key(source.plex_collection_keys, int(section_id), title)

        deleted = False
        error = None
        if section_id:
            try:
                stats = pc.delete_collection(
                    int(section_id),
                    "movie",
                    title,
                    catalog_source_id=int(source.id),
                    known_rating_key=known,
                )
                deleted = bool(stats.get("deleted"))
            except Exception as exc:
                error = str(exc)
                logger.warning(
                    f"catalog_plex_collection teardown failed for source {source_id}: {exc}",
                    extra={"emoji_type": "warning"},
                )

        source.plex_collection_keys = {}
        result = {
            "ok": error is None,
            "deleted": deleted,
            "title": title,
            "section_id": section_id,
            "error": error,
        }
        _merge_plex_summary(session, source, {**result, "enabled": False, "teardown": True})
        session.add(source)
        session.commit()
        return result
    except Exception as exc:
        session.rollback()
        logger.warning(
            f"catalog_plex_collection teardown failed for source {source_id}: {exc}",
            extra={"emoji_type": "warning"},
        )
        return {"ok": False, "error": str(exc)}
    finally:
        session.close()


def sync_plex_collections_for_sources(source_ids: list[int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sid in source_ids:
        try:
            out.append({"source_id": int(sid), **sync_catalog_source_plex_collection(int(sid))})
        except Exception as exc:
            out.append({"source_id": int(sid), "ok": False, "error": str(exc)})
    return out


def _merge_plex_summary(session, source: CatalogSource, plex_result: dict[str, Any]) -> None:
    summary = dict(source.last_run_summary or {}) if isinstance(source.last_run_summary, dict) else {}
    summary["plex_collection"] = plex_result
    source.last_run_summary = summary
    session.add(source)
