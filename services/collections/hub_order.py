"""Plex library Recommended hub order and visibility (#201 Ordering).

Collections sync never calls these helpers. Apply is explicit from the Ordering UI.
"""

from __future__ import annotations

from typing import Any

from core.logger import logger
from services.collections import collection_sets as sets_mod
from services.collections.engine import recipe_section_ids
from services.media_servers import plex_collections
from services.media_servers.plex_lookup import get_plex_server
from services.postgres.db import session_scope
from services.postgres.models import CollectionRecipe


class HubOrderError(Exception):
    """Raised when hub list/apply fails (Plex Pass / connectivity)."""


def collection_titles_for_recipe(recipe: CollectionRecipe, *, section_id: int) -> list[str]:
    definition = recipe.definition if isinstance(recipe.definition, dict) else {}
    if sets_mod.is_collection_set_definition(definition):
        set_cfg = definition.get("collection_set") or {}
        if isinstance(set_cfg, dict):
            managed = set_cfg.get("managed_by_section") or {}
            titles = managed.get(str(section_id)) if isinstance(managed, dict) else None
            if isinstance(titles, list) and titles:
                return [str(t) for t in titles if str(t or "").strip()]
        children = sets_mod.expand_collection_set(set_cfg, str(recipe.plex_section_type))
        return [str(c.get("title") or "").strip() for c in children if str(c.get("title") or "").strip()]
    title = str(recipe.collection_title or recipe.name or "").strip()
    return [title] if title else []


def _section_or_raise(section_id: int):
    plex = get_plex_server()
    if not plex:
        raise HubOrderError("Plex is not configured or unreachable")
    try:
        return plex, plex.library.sectionByID(int(section_id))
    except Exception as exc:
        raise HubOrderError(f"Unknown Plex section {section_id}: {exc}") from exc


def _rating_key_from_hub_identifier(identifier: str | None) -> str | None:
    text = str(identifier or "").strip()
    if not text:
        return None
    # custom.collection.{sectionId}.{ratingKey}
    parts = text.split(".")
    if len(parts) >= 4 and parts[0] == "custom" and parts[1] == "collection":
        return parts[-1] or None
    if text.isdigit():
        return text
    return None


def _placeholdarr_ownership_index(section_id: int) -> dict[str, dict[str, Any]]:
    """Map lowercased title and ratingKey → recipe ownership hints."""
    by_key: dict[str, dict[str, Any]] = {}
    with session_scope() as session:
        for row in session.query(CollectionRecipe).order_by(CollectionRecipe.id).all():
            sids = recipe_section_ids(row)
            if int(section_id) not in sids:
                continue
            keys_map = row.plex_collection_keys if isinstance(row.plex_collection_keys, dict) else {}
            for title in collection_titles_for_recipe(row, section_id=int(section_id)):
                hint = {
                    "placeholdarr_owned": True,
                    "recipe_id": int(row.id),
                    "recipe_name": str(row.name or ""),
                }
                by_key[f"title:{title.strip().lower()}"] = hint
            stored = plex_collections.lookup_stored_key(keys_map, int(section_id), str(row.collection_title or ""))
            if stored:
                by_key[f"rk:{stored}"] = {
                    "placeholdarr_owned": True,
                    "recipe_id": int(row.id),
                    "recipe_name": str(row.name or ""),
                }
            # Set recipes store keys under child titles via set_stored_key; scan values.
            for value in keys_map.values():
                if isinstance(value, dict):
                    for rk in value.values():
                        if rk:
                            by_key[f"rk:{rk}"] = {
                                "placeholdarr_owned": True,
                                "recipe_id": int(row.id),
                                "recipe_name": str(row.name or ""),
                            }
                elif value:
                    by_key[f"rk:{value}"] = {
                        "placeholdarr_owned": True,
                        "recipe_id": int(row.id),
                        "recipe_name": str(row.name or ""),
                    }
    return by_key


def _serialize_hub(hub, ownership: dict[str, dict[str, Any]]) -> dict[str, Any]:
    identifier = str(getattr(hub, "identifier", "") or "")
    title = str(getattr(hub, "title", "") or "").strip()
    rk = _rating_key_from_hub_identifier(identifier)
    hint = ownership.get(f"rk:{rk}") if rk else None
    if hint is None and title:
        hint = ownership.get(f"title:{title.lower()}")
    owned = bool(hint and hint.get("placeholdarr_owned"))
    # Fall back to label check when we have a live collection later; hubs alone use recipe map.
    return {
        "identifier": identifier,
        "title": title,
        "rating_key": rk,
        "promoted_to_recommended": bool(getattr(hub, "promotedToRecommended", False)),
        "promoted_to_home": bool(getattr(hub, "promotedToOwnHome", False)),
        "promoted_to_shared": bool(getattr(hub, "promotedToSharedHome", False)),
        "deletable": bool(getattr(hub, "deletable", True)),
        "placeholdarr_owned": owned,
        "recipe_id": hint.get("recipe_id") if hint else None,
        "recipe_name": hint.get("recipe_name") if hint else None,
    }


def list_managed_hubs(section_id: int) -> list[dict[str, Any]]:
    _plex, section = _section_or_raise(section_id)
    try:
        hubs = section.managedHubs()
    except Exception as exc:
        raise HubOrderError(
            f"Could not list managed hubs (Plex Pass required): {exc}"
        ) from exc
    ownership = _placeholdarr_ownership_index(int(section_id))
    return [_serialize_hub(hub, ownership) for hub in hubs]


def list_section_collections(section_id: int) -> list[dict[str, Any]]:
    _plex, section = _section_or_raise(section_id)
    ownership = _placeholdarr_ownership_index(int(section_id))
    managed_ids: set[str] = set()
    try:
        for hub in section.managedHubs():
            rk = _rating_key_from_hub_identifier(getattr(hub, "identifier", None))
            if rk:
                managed_ids.add(str(rk))
    except Exception:
        pass

    out: list[dict[str, Any]] = []
    try:
        collections = list(section.collections())
    except Exception as exc:
        raise HubOrderError(f"Could not list collections for section {section_id}: {exc}") from exc

    for collection in collections:
        title = str(getattr(collection, "title", "") or "").strip()
        rk = str(getattr(collection, "ratingKey", "") or "") or None
        if not title or not rk:
            continue
        hint = ownership.get(f"rk:{rk}") or ownership.get(f"title:{title.lower()}")
        owned = plex_collections.is_owned_collection(collection) or bool(
            hint and hint.get("placeholdarr_owned")
        )
        out.append(
            {
                "rating_key": rk,
                "title": title,
                "item_count": plex_collections._collection_item_count(collection),
                "on_hubs": rk in managed_ids,
                "placeholdarr_owned": owned,
                "recipe_id": hint.get("recipe_id") if hint else None,
                "recipe_name": hint.get("recipe_name") if hint else None,
            }
        )
    out.sort(key=lambda row: str(row.get("title") or "").lower())
    return out


def get_hubs_snapshot(section_id: int) -> dict[str, Any]:
    hubs = list_managed_hubs(section_id)
    collections = list_section_collections(section_id)
    promote = [c for c in collections if not c.get("on_hubs")]
    return {
        "plex_section_id": int(section_id),
        "hubs": hubs,
        "collections": collections,
        "promote_candidates": promote,
    }


def _find_hub_by_identifier(section, identifier: str):
    needle = str(identifier or "").strip()
    if not needle:
        return None
    for hub in section.managedHubs():
        if str(getattr(hub, "identifier", "") or "") == needle:
            return hub
    return None


def _collection_by_rating_key(plex, rating_key: str):
    try:
        return plex.fetchItem(int(rating_key))
    except Exception:
        try:
            return plex.fetchItem(f"/library/metadata/{rating_key}")
        except Exception:
            return None


def set_hub_visibility(
    section_id: int,
    *,
    identifier: str | None = None,
    rating_key: str | None = None,
    library: bool | None = None,
    home: bool | None = None,
    shared: bool | None = None,
) -> dict[str, Any]:
    plex, section = _section_or_raise(section_id)
    hub = _find_hub_by_identifier(section, identifier) if identifier else None
    if hub is None and rating_key:
        # Promote via collection.visibility() when not yet managed.
        collection = _collection_by_rating_key(plex, str(rating_key))
        if collection is None:
            raise HubOrderError(f"Collection ratingKey {rating_key} not found")
        try:
            hub = collection.visibility()
        except Exception as exc:
            raise HubOrderError(f"Could not load hub visibility: {exc}") from exc
    if hub is None:
        raise HubOrderError("Hub identifier or rating_key is required")
    try:
        hub.updateVisibility(
            recommended=library if library is not None else None,
            home=home if home is not None else None,
            shared=shared if shared is not None else None,
        )
        hub.reload()
    except Exception as exc:
        raise HubOrderError(f"Failed to update hub visibility: {exc}") from exc
    ownership = _placeholdarr_ownership_index(int(section_id))
    return _serialize_hub(hub, ownership)


def remove_managed_hub(section_id: int, identifier: str) -> dict[str, Any]:
    _plex, section = _section_or_raise(section_id)
    hub = _find_hub_by_identifier(section, identifier)
    if hub is None:
        raise HubOrderError(f"Managed hub not found: {identifier}")
    if not bool(getattr(hub, "deletable", True)):
        raise HubOrderError(f"Hub {getattr(hub, 'title', identifier)!r} cannot be removed from recommendations")
    try:
        hub.remove()
    except Exception as exc:
        raise HubOrderError(f"Failed to remove hub: {exc}") from exc
    return {"ok": True, "removed": identifier}


def reorder_managed_hubs(section_id: int, ordered_identifiers: list[str]) -> dict[str, Any]:
    _plex, section = _section_or_raise(section_id)
    try:
        managed = list(section.managedHubs())
    except Exception as exc:
        raise HubOrderError(f"Could not list managed hubs: {exc}") from exc
    by_id = {str(getattr(h, "identifier", "") or ""): h for h in managed}
    prev = None
    moved = 0
    missing: list[str] = []
    for identifier in ordered_identifiers:
        key = str(identifier or "").strip()
        hub = by_id.get(key)
        if hub is None:
            missing.append(key)
            continue
        try:
            if not getattr(hub, "_promoted", False):
                hub.promoteRecommended().reload()
            if prev is not None and hub.identifier != prev.identifier:
                hub.move(after=prev)
                hub.reload()
            prev = hub
            moved += 1
        except Exception as exc:
            logger.warning(
                f"Collections: hub move failed for {key!r} in section {section_id}: {exc}",
                extra={"emoji_type": "warning"},
            )
    return {
        "ok": True,
        "moved": moved,
        "missing_identifiers": missing,
        "requested": len(ordered_identifiers),
    }


def apply_hubs_draft(
    section_id: int,
    *,
    ordered_identifiers: list[str] | None = None,
    visibility: list[dict[str, Any]] | None = None,
    promote_rating_keys: list[str] | None = None,
    demote_identifiers: list[str] | None = None,
) -> dict[str, Any]:
    """Apply Ordering UI draft: promote, visibility, demote, then reorder."""
    promoted: list[str] = []
    demoted: list[str] = []
    visibility_updated: list[str] = []
    errors: list[str] = []
    rk_to_identifier: dict[str, str] = {}

    for rk in promote_rating_keys or []:
        try:
            row = set_hub_visibility(
                section_id,
                rating_key=str(rk),
                library=True,
                home=False,
                shared=False,
            )
            identifier = str(row.get("identifier") or rk)
            promoted.append(identifier)
            rk_to_identifier[str(rk)] = identifier
        except HubOrderError as exc:
            errors.append(str(exc))

    for patch in visibility or []:
        if not isinstance(patch, dict):
            continue
        try:
            row = set_hub_visibility(
                section_id,
                identifier=str(patch.get("identifier") or "") or None,
                rating_key=str(patch.get("rating_key") or "") or None,
                library=patch.get("library"),
                home=patch.get("home"),
                shared=patch.get("shared"),
            )
            visibility_updated.append(str(row.get("identifier") or ""))
        except HubOrderError as exc:
            errors.append(str(exc))

    for identifier in demote_identifiers or []:
        try:
            remove_managed_hub(section_id, str(identifier))
            demoted.append(str(identifier))
        except HubOrderError as exc:
            errors.append(str(exc))

    reorder_result: dict[str, Any] = {"ok": True, "moved": 0, "skipped": True}
    if ordered_identifiers is not None:
        remapped: list[str] = []
        for item in ordered_identifiers:
            key = str(item or "").strip()
            if not key:
                continue
            if key in rk_to_identifier:
                remapped.append(rk_to_identifier[key])
            elif key.startswith("rk:") and key[3:] in rk_to_identifier:
                remapped.append(rk_to_identifier[key[3:]])
            else:
                remapped.append(key)
        try:
            reorder_result = reorder_managed_hubs(section_id, remapped)
        except HubOrderError as exc:
            errors.append(str(exc))
            reorder_result = {"ok": False, "error": str(exc)}

    snapshot = get_hubs_snapshot(section_id)
    return {
        "ok": len(errors) == 0 and bool(reorder_result.get("ok", True)),
        "promoted": promoted,
        "demoted": demoted,
        "visibility_updated": [v for v in visibility_updated if v],
        "reorder": reorder_result,
        "errors": errors,
        "hubs": snapshot["hubs"],
        "promote_candidates": snapshot["promote_candidates"],
    }


def apply_hub_row_order(
    section_id: int,
    *,
    recipe_ids: list[int] | None = None,
    collection_titles: list[str] | None = None,
) -> dict[str, Any]:
    """Move managed collection hubs on a library Recommended row (Plex Pass)."""
    plex = get_plex_server()
    if not plex:
        return {"ok": False, "error": "Plex is not configured"}
    try:
        section = plex.library.sectionByID(int(section_id))
    except Exception as exc:
        return {"ok": False, "error": f"Unknown Plex section {section_id}: {exc}"}

    if collection_titles is None:
        titles: list[str] = []
        with session_scope() as session:
            for rid in recipe_ids or []:
                row = session.query(CollectionRecipe).filter(CollectionRecipe.id == int(rid)).first()
                if row is None:
                    continue
                sids = recipe_section_ids(row)
                if int(section_id) not in sids:
                    continue
                titles.extend(collection_titles_for_recipe(row, section_id=int(section_id)))
    else:
        titles = [str(t).strip() for t in collection_titles if str(t or "").strip()]

    if not titles:
        return {"ok": True, "moved": 0, "skipped": True}

    try:
        managed = section.managedHubs()
    except Exception as exc:
        return {"ok": False, "error": f"Could not list managed hubs: {exc}"}

    by_title = {}
    by_title_ci = {}
    for hub in managed:
        name = str(getattr(hub, "title", "") or "").strip()
        if name:
            by_title[name] = hub
            by_title_ci.setdefault(name.casefold(), hub)

    identifiers: list[str] = []
    missing: list[str] = []
    for title in titles:
        clean = str(title or "").strip()
        hub = by_title.get(clean) or by_title_ci.get(clean.casefold())
        if hub is None:
            missing.append(title)
            continue
        identifiers.append(str(getattr(hub, "identifier", "") or ""))
    try:
        result = reorder_managed_hubs(section_id, identifiers)
    except HubOrderError as exc:
        return {"ok": False, "error": str(exc), "missing_titles": missing}
    return {
        "ok": True,
        "moved": result.get("moved", 0),
        "missing_titles": missing,
        "requested": len(titles),
    }


def _cap_limit(limit: int) -> int:
    return max(1, min(int(limit or 20), 100))


def _plex_art_proxy_url(plex_rating_key: Any) -> str | None:
    try:
        rk = int(str(plex_rating_key).strip())
    except (TypeError, ValueError):
        return None
    if rk < 1:
        return None
    return f"/api/collections/plex-art/{rk}"


def _library_poster_api_url(item_type: str, item_id: int) -> str:
    return f"/api/library/poster/{item_type}/{int(item_id)}"


def _attach_posters(staged: list[dict[str, Any]], *, section_type: str) -> list[dict[str, Any]]:
    """Prefer catalog ``/api/library/poster``; otherwise Plex thumb proxy by rating key."""
    from services.postgres.db import get_session
    from services.postgres.models import Movie, Series

    tmdb_ids = [int(row["tmdb_id"]) for row in staged if row.get("tmdb_id")]
    tvdb_ids = [int(row["tvdb_id"]) for row in staged if row.get("tvdb_id")]
    catalog: dict[tuple[str, int], str] = {}
    session = get_session()
    try:
        if section_type == "movie" and tmdb_ids:
            for row in (
                session.query(Movie.id, Movie.tmdbid)
                .filter(Movie.tmdbid.in_(tuple(set(tmdb_ids))), Movie.is_deleted == False)  # noqa: E712
                .all()
            ):
                if row.tmdbid and row.id:
                    catalog[("tmdb", int(row.tmdbid))] = _library_poster_api_url("movie", int(row.id))
        elif section_type == "show" and (tvdb_ids or tmdb_ids):
            q = session.query(Series.id, Series.tvdbid, Series.sonarr_tmdbid).filter(
                Series.is_deleted == False  # noqa: E712
            )
            if tvdb_ids:
                for row in q.filter(Series.tvdbid.in_(tuple(set(tvdb_ids)))).all():
                    if row.tvdbid and row.id:
                        catalog[("tvdb", int(row.tvdbid))] = _library_poster_api_url("series", int(row.id))
            if tmdb_ids:
                for row in q.filter(Series.sonarr_tmdbid.in_(tuple(set(tmdb_ids)))).all():
                    if row.sonarr_tmdbid and row.id:
                        catalog[("tmdb", int(row.sonarr_tmdbid))] = _library_poster_api_url(
                            "series", int(row.id)
                        )
    finally:
        session.close()

    items: list[dict[str, Any]] = []
    for row in staged:
        poster = None
        if row.get("tmdb_id") and ("tmdb", int(row["tmdb_id"])) in catalog:
            poster = catalog[("tmdb", int(row["tmdb_id"]))]
        elif row.get("tvdb_id") and ("tvdb", int(row["tvdb_id"])) in catalog:
            poster = catalog[("tvdb", int(row["tvdb_id"]))]
        if not poster:
            poster = _plex_art_proxy_url(row.get("plex_rating_key"))
        items.append(
            {
                "title": row["title"],
                "year": row.get("year"),
                "poster": poster,
                "tmdb_id": row.get("tmdb_id"),
                "tvdb_id": row.get("tvdb_id"),
                "plex_rating_key": row.get("plex_rating_key"),
            }
        )
    return items


def _stage_from_plexapi_items(children: list[Any], *, section_type: str, limit: int) -> list[dict[str, Any]]:
    from services.media_servers.plex_collections import _extract_guid_numeric

    capped = children[:_cap_limit(limit)]
    staged: list[dict[str, Any]] = []
    for item in capped:
        title = str(getattr(item, "title", "") or "Untitled")
        year = getattr(item, "year", None)
        try:
            year_i = int(year) if year is not None else None
        except (TypeError, ValueError):
            year_i = None
        tmdb = _extract_guid_numeric(item, "tmdb")
        tvdb = _extract_guid_numeric(item, "tvdb") if section_type == "show" else None
        plex_rk = getattr(item, "ratingKey", None)
        try:
            plex_rk_i = int(plex_rk) if plex_rk is not None else None
        except (TypeError, ValueError):
            plex_rk_i = None
        staged.append(
            {
                "title": title,
                "year": year_i,
                "tmdb_id": int(tmdb) if tmdb else None,
                "tvdb_id": int(tvdb) if tvdb else None,
                "plex_rating_key": plex_rk_i,
            }
        )
    return staged


def _guid_id_from_xml(el: Any, provider: str) -> int | None:
    prefix = f"{provider}://"
    for guid in list(el.findall("Guid") or []):
        raw = str(guid.attrib.get("id") or "")
        if not raw.startswith(prefix):
            continue
        tail = raw[len(prefix) :].split("?")[0].strip()
        try:
            return int(tail)
        except (TypeError, ValueError):
            continue
    return None


def _stage_from_hub_xml(elements: list[Any], *, section_type: str, limit: int) -> list[dict[str, Any]]:
    staged: list[dict[str, Any]] = []
    for el in elements[: _cap_limit(limit)]:
        title = str(el.attrib.get("title") or "Untitled")
        year_raw = el.attrib.get("year")
        try:
            year_i = int(year_raw) if year_raw not in (None, "") else None
        except (TypeError, ValueError):
            year_i = None
        tmdb = _guid_id_from_xml(el, "tmdb")
        tvdb = _guid_id_from_xml(el, "tvdb") if section_type == "show" else None
        rk_raw = el.attrib.get("ratingKey")
        try:
            plex_rk_i = int(rk_raw) if rk_raw not in (None, "") else None
        except (TypeError, ValueError):
            plex_rk_i = None
        staged.append(
            {
                "title": title,
                "year": year_i,
                "tmdb_id": tmdb,
                "tvdb_id": tvdb,
                "plex_rating_key": plex_rk_i,
            }
        )
    return staged


def _hub_key_with_limit(key: str, limit: int) -> str:
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(str(key or "").strip())
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["X-Plex-Container-Start"] = "0"
    query["X-Plex-Container-Size"] = str(_cap_limit(limit))
    path = parts.path or key
    if not path.startswith("/"):
        path = f"/{path}"
    return urlunsplit(("", "", path, urlencode(query), ""))


def _match_section_hub(plex, section_id: int, identifier: str):
    """Find the live Recommended hub whose hubIdentifier matches a managed hub id."""
    needle = str(identifier or "").strip()
    if not needle:
        return None
    try:
        root = plex.query(f"/hubs/sections/{int(section_id)}?count=20")
    except Exception as exc:
        raise HubOrderError(f"Could not read Plex hubs for section {section_id}: {exc}") from exc
    hubs = list(root.findall("Hub") or [])
    exact = None
    prefix = None
    for hub in hubs:
        hub_id = str(hub.attrib.get("hubIdentifier") or "")
        if hub_id == needle:
            exact = hub
            break
        if hub_id.startswith(f"{needle}."):
            prefix = prefix or hub
    return exact or prefix


def hub_collection_items(
    section_id: int,
    rating_key: str,
    *,
    limit: int = 40,
) -> dict[str, Any]:
    """Titles currently in a Plex collection, with catalog posters when we can match them."""
    plex, section = _section_or_raise(int(section_id))
    section_type = "movie" if str(getattr(section, "type", "")).lower() in ("movie", "movies") else "show"
    try:
        collection = plex.fetchItem(int(str(rating_key).strip()))
    except Exception as exc:
        raise HubOrderError(f"Could not open collection {rating_key}: {exc}") from exc
    try:
        children = list(collection.items())
    except Exception as exc:
        raise HubOrderError(f"Could not list items in collection {rating_key}: {exc}") from exc

    staged = _stage_from_plexapi_items(children, section_type=section_type, limit=limit)
    items = _attach_posters(staged, section_type=section_type)
    return {
        "plex_section_id": int(section_id),
        "rating_key": str(rating_key),
        "identifier": None,
        "section_type": section_type,
        "total": len(children),
        "items": items,
    }


def hub_row_items(
    section_id: int,
    *,
    identifier: str | None = None,
    rating_key: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Poster strip for one Ordering row: custom collection or built-in Plex hub."""
    ident = str(identifier or "").strip() or None
    rk = str(rating_key or "").strip() or _rating_key_from_hub_identifier(ident)
    if rk:
        out = hub_collection_items(section_id, rk, limit=limit)
        out["identifier"] = ident
        return out

    if not ident:
        raise HubOrderError("Hub identifier or collection rating key is required")

    plex, section = _section_or_raise(int(section_id))
    section_type = "movie" if str(getattr(section, "type", "")).lower() in ("movie", "movies") else "show"
    hub = _match_section_hub(plex, int(section_id), ident)
    if hub is None:
        return {
            "plex_section_id": int(section_id),
            "rating_key": None,
            "identifier": ident,
            "section_type": section_type,
            "total": 0,
            "items": [],
            "notice": "This Plex row has no previewable titles right now.",
        }

    key = str(hub.attrib.get("key") or "").strip()
    if not key:
        return {
            "plex_section_id": int(section_id),
            "rating_key": None,
            "identifier": ident,
            "section_type": section_type,
            "total": 0,
            "items": [],
            "notice": "This Plex row has no previewable titles right now.",
        }

    try:
        detail = plex.query(_hub_key_with_limit(key, limit))
    except Exception as exc:
        raise HubOrderError(f"Could not list titles for hub {ident}: {exc}") from exc

    elements = list(detail.findall("Video") or []) + list(detail.findall("Directory") or [])
    # Some hub keys already embed the first page as children on the Hub element.
    if not elements:
        elements = list(hub.findall("Video") or []) + list(hub.findall("Directory") or [])

    total_raw = detail.attrib.get("totalSize") or detail.attrib.get("size") or hub.attrib.get("size")
    try:
        total = int(total_raw) if total_raw not in (None, "") else len(elements)
    except (TypeError, ValueError):
        total = len(elements)

    staged = _stage_from_hub_xml(elements, section_type=section_type, limit=limit)
    items = _attach_posters(staged, section_type=section_type)
    return {
        "plex_section_id": int(section_id),
        "rating_key": None,
        "identifier": ident,
        "section_type": section_type,
        "total": total,
        "items": items,
    }

