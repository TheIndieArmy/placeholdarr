"""Rule engine for the Collections builder.

Pipeline per recipe:
  source blocks (TMDB / catalog) -> match to Placeholdarr catalog by TMDB/TVDB id
  -> filter blocks (metadata AND) -> sort/limit -> resolve ratingKeys in the
  target Plex section -> create/update the Plex collection.

`preview_definition()` runs the same pipeline without touching the Plex
collection so the builder UI can show live staged counts.
"""
from __future__ import annotations

import random
import re
from services.app_timezone import local_today
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, or_

from core.logger import logger
from services import list_sources, tmdb_client
from services.collections import collection_sets as sets_mod
from services.media_servers import plex_collections
from services.postgres.db import session_scope
from services.postgres.models import CollectionRecipe, Episode, Movie, Season, Series
from services.poster_language import effective_poster_url

SOURCE_TYPES = (
    "catalog",
    "tmdb",
    "tmdb_trending",
    "tmdb_popular",
    "tmdb_upcoming",
    "tmdb_discover",
    "tmdb_url",
    "tmdb_list",
    "tmdb_person",
    "tmdb_company",
    "tmdb_keyword",
    "tmdb_collection",
    "mdblist",
    "trakt",
    "trakt_list",
    "trakt_chart",
    "stevenlu",
    "anilist",
    "tautulli",
    "arr_tag",
)
TMDB_SOURCE_SUBTYPES = ("trending", "popular", "upcoming", "discover", "page")
TRAKT_SOURCE_SUBTYPES = ("list", "trending", "popular", "watched", "played", "collected")
TRAKT_CHART_SUBTYPES = ("trending", "popular", "watched", "played", "collected")
TRAKT_CHART_PERIODS = ("daily", "weekly", "monthly", "yearly", "all")
TAUTULLI_SOURCE_SUBTYPES = ("most_popular", "most_watched")
FILTER_FIELDS = (
    "genre",
    "year",
    "certification",
    "studio_network",
    "monitored",
    # "quality" is legacy (matched downloaded-file quality); superseded by quality_profile.
    "quality",
    "quality_profile",
    "original_language",
    "instance",
    "release_window",
    "rating",
)
SORT_OPTIONS = (
    "source_order",
    "popularity",
    "release_date",
    "latest_aired",
    "title",
    "rating",
    "random",
    "recent",
)
# release_window basis: TV air-date modes + per-type movie release dates.
RELEASE_WINDOW_BASES = (
    "premiered",
    "latest_episode",
    "latest_season",
    "theater",
    "digital",
    "physical",
)
MOVIE_RELEASE_BASES = ("theater", "digital", "physical")
# Year filter: premiere (series/movie year) vs TV first–last air overlap.
YEAR_BASES = ("premiered", "aired_during")
# Radarr nested rating providers (Sonarr is a single flat value/votes).
MOVIE_RATING_PROVIDERS = ("imdb", "tmdb", "trakt", "metacritic", "rottenTomatoes")
TMDB_SOURCE_SORTS = tmdb_client.TMDB_DISCOVER_SORTS
DEFAULT_SOURCE_LIMIT = 100
MAX_COLLECTION_ITEMS = 500
MISSING_FROM_ARR_CAP = 200
PREVIEW_SAMPLE_SIZE = 200
TMDB_POSTER_BASE = "https://image.tmdb.org/t/p/w185"


class RecipeValidationError(Exception):
    """Raised when a recipe definition is structurally invalid."""


# ---------------------------------------------------------------------------
# Definition validation
# ---------------------------------------------------------------------------

def _validate_filter_rule(rule: Any) -> dict[str, Any]:
    if not isinstance(rule, dict):
        raise RecipeValidationError("each filter block must be an object")
    if rule.get("field") not in FILTER_FIELDS:
        raise RecipeValidationError(f"unknown filter field: {rule.get('field')!r}")
    if rule.get("field") == "release_window" and rule.get("basis") is not None:
        if rule["basis"] not in RELEASE_WINDOW_BASES:
            raise RecipeValidationError(f"unknown release_window basis: {rule['basis']!r}")
    if rule.get("field") == "year" and rule.get("basis") is not None:
        if rule["basis"] not in YEAR_BASES:
            raise RecipeValidationError(f"unknown year basis: {rule['basis']!r}")
    if rule.get("field") == "rating":
        provider = rule.get("provider")
        if provider is not None and provider not in MOVIE_RATING_PROVIDERS:
            raise RecipeValidationError(f"unknown rating provider: {provider!r}")
        min_votes = rule.get("min_votes")
        if min_votes is not None:
            try:
                if int(min_votes) < 0:
                    raise RecipeValidationError("rating min_votes must be >= 0")
            except (TypeError, ValueError) as exc:
                raise RecipeValidationError("rating min_votes must be an integer") from exc
    return rule


MAX_FILTER_DEPTH = 3


def _normalize_filter_node(node: Any, depth: int) -> Optional[dict[str, Any]]:
    """Validate one tree node (rule or and/or group). Empty groups are dropped."""
    if isinstance(node, dict) and "field" in node:
        return _validate_filter_rule(node)
    if isinstance(node, dict) and node.get("op") in ("and", "or"):
        if depth > MAX_FILTER_DEPTH:
            raise RecipeValidationError(f"filter groups can nest at most {MAX_FILTER_DEPTH} levels deep")
        raw_children = node.get("children")
        if not isinstance(raw_children, list):
            raise RecipeValidationError("each filter group needs a children list")
        children = []
        for child in raw_children:
            normalized = _normalize_filter_node(child, depth + 1)
            if normalized is not None:
                children.append(normalized)
        if not children:
            return None
        return {"op": node["op"], "children": children}
    raise RecipeValidationError("filter nodes must be rules or groups with op 'and'/'or'")


def _normalize_filters(filters: Any) -> dict[str, Any]:
    """Normalize filters to a boolean tree of and/or groups over rules.

    Shapes accepted:
      - legacy flat rule list (implicit AND): [rule, ...]
      - linear OR groups: {"op": "or", "children": [{"op": "and", "children": [rule...]}, ...]}
      - full nesting (Advanced): arbitrary and/or tree, depth-capped at MAX_FILTER_DEPTH.

    Empty groups are dropped; an empty tree means "everything passes".
    """
    if filters is None:
        filters = []
    if isinstance(filters, list):
        rules = [_validate_filter_rule(rule) for rule in filters]
        groups = [{"op": "and", "children": rules}] if rules else []
        return {"op": "or", "children": groups}
    if isinstance(filters, dict):
        if filters.get("op") not in ("and", "or"):
            raise RecipeValidationError("filters root must be a group with op 'and' or 'or'")
        root = _normalize_filter_node(filters, 1)
        return root if root is not None else {"op": str(filters["op"]), "children": []}
    raise RecipeValidationError("filters must be a list of rules or a group object")


def _normalize_visible_on(raw: Any) -> dict[str, bool]:
    """Plex Visible On hub flags (Library Recommended / Home / Shared Home)."""
    flags = raw if isinstance(raw, dict) else {}
    return {
        "library": bool(flags.get("library")),
        "home": bool(flags.get("home")),
        "shared": bool(flags.get("shared")),
    }


def _normalize_auto_add(raw: Any, *, section_type: str | None = None) -> dict[str, Any] | None:
    _ = section_type  # per-recipe config only; no global fallback
    if not isinstance(raw, dict) or not bool(raw.get("enabled")):
        return None
    try:
        missing_limit = int(
            raw.get("missing_limit") if raw.get("missing_limit") is not None else raw.get("max_per_run") or 20
        )
    except (TypeError, ValueError):
        missing_limit = 20
    missing_limit = max(1, min(missing_limit, 100))
    prune_raw = raw.get("prune") if isinstance(raw.get("prune"), dict) else {}
    from core.config import settings as app_settings

    prune_enabled = bool(prune_raw.get("enabled")) if prune_raw else bool(
        getattr(app_settings, "COLLECTIONS_DISCOVER_PRUNE_ENABLED", False)
    )
    try:
        grace_days = int(
            prune_raw.get("grace_days")
            if prune_raw.get("grace_days") is not None
            else getattr(app_settings, "COLLECTIONS_DISCOVER_PRUNE_GRACE_DAYS", 14) or 14
        )
    except (TypeError, ValueError):
        grace_days = 14
    grace_days = max(1, min(grace_days, 365))
    keys_raw = raw.get("instance_keys") or []
    instance_keys = [str(k).strip() for k in keys_raw if str(k).strip()] if isinstance(keys_raw, list) else []
    tags_raw = raw.get("tags") or []
    tags = [str(t).strip() for t in tags_raw if str(t).strip()] if isinstance(tags_raw, list) else []
    from services.collections.discover_defaults import DISCOVER_AUTO_ADD_TAG

    if DISCOVER_AUTO_ADD_TAG not in [t.lower() for t in tags]:
        tags.insert(0, DISCOVER_AUTO_ADD_TAG)
    try:
        quality_profile_id = int(raw.get("quality_profile_id") or 0)
    except (TypeError, ValueError):
        quality_profile_id = 0
    root = str(raw.get("root_folder_path") or "").strip()

    instance_options: dict[str, dict[str, Any]] = {}
    options_raw = raw.get("instance_options")
    if isinstance(options_raw, dict) and options_raw:
        for key in instance_keys:
            opt = options_raw.get(key)
            if not isinstance(opt, dict):
                continue
            try:
                qp = int(opt.get("quality_profile_id") or 0)
            except (TypeError, ValueError):
                qp = 0
            root_path = str(opt.get("root_folder_path") or "").strip()
            if qp >= 1 and root_path:
                instance_options[key] = {
                    "quality_profile_id": qp,
                    "root_folder_path": root_path,
                }
        instance_keys = [k for k in instance_keys if k in instance_options]
    elif instance_keys and quality_profile_id >= 1 and root:
        for key in instance_keys:
            instance_options[key] = {
                "quality_profile_id": quality_profile_id,
                "root_folder_path": root,
            }

    if not instance_keys or not instance_options:
        return None

    first = instance_options[instance_keys[0]]
    return {
        "enabled": True,
        "instance_keys": instance_keys,
        "instance_options": instance_options,
        "quality_profile_id": int(first["quality_profile_id"]),
        "root_folder_path": str(first["root_folder_path"]),
        "monitored": bool(raw.get("monitored", True)),
        "search": bool(raw.get("search", False)),
        "tags": tags,
        "missing_limit": missing_limit,
        "max_per_run": missing_limit,
        "prune": {"enabled": prune_enabled, "grace_days": grace_days},
    }


def _stored_auto_add(raw: Any) -> dict[str, Any] | None:
    """Persistable auto_add block (fully valid or enabled stub for later resolve)."""
    normalized = _normalize_auto_add(raw)
    if normalized:
        return normalized
    if isinstance(raw, dict) and raw.get("enabled"):
        return raw
    return None


def _effective_auto_add(definition: dict[str, Any], section_type: str) -> dict[str, Any] | None:
    """Resolved auto_add for a recipe run (must be configured on the recipe)."""
    _ = section_type
    raw = definition.get("auto_add")
    if not isinstance(raw, dict) or not bool(raw.get("enabled")):
        return None
    return _normalize_auto_add(raw)


def validate_definition(definition: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a recipe definition. Raises RecipeValidationError."""
    if not isinstance(definition, dict):
        raise RecipeValidationError("definition must be an object")

    if sets_mod.is_collection_set_definition(definition):
        try:
            set_cfg = sets_mod.validate_collection_set_block(definition.get("collection_set") or {})
        except sets_mod.CollectionSetValidationError as exc:
            raise RecipeValidationError(str(exc)) from exc
        sort = set_cfg.get("sort") or "title"
        if sort not in SORT_OPTIONS:
            raise RecipeValidationError(f"unknown sort option: {sort!r}")
        limit = set_cfg.get("limit")
        if limit is not None:
            limit = min(int(limit), MAX_COLLECTION_ITEMS)
            set_cfg["limit"] = limit
        include_library = bool(set_cfg.get("include_library", True))
        if include_library:
            set_cfg["include_library"] = True
            stored_auto_add = None
        else:
            stored_auto_add = _stored_auto_add(definition.get("auto_add"))
        sources = [{"type": "catalog"}]
        return {
            "mode": "collection_set",
            "collection_set": set_cfg,
            "sources": sources,
            "filters": [],
            "limit": limit,
            "include_library": include_library,
            "sort": sort,
            "sort_provider": None,
            "pins": {"include": [], "exclude": []},
            "adopt_existing": bool(definition.get("adopt_existing")),
            "visible_on": _normalize_visible_on(definition.get("visible_on")),
            "auto_add": stored_auto_add,
        }

    sources = definition.get("sources") or []
    if not isinstance(sources, list) or not sources:
        raise RecipeValidationError("definition needs at least one source block")
    normalized_sources = []
    for source in sources:
        if not isinstance(source, dict):
            raise RecipeValidationError("each source block must be an object")
        source_type = source.get("type")
        if source_type not in SOURCE_TYPES:
            raise RecipeValidationError(f"unknown source type: {source_type!r}")
        if source_type == "tmdb_list" and not str(source.get("list_id") or source.get("tmdb_ref") or "").strip():
            raise RecipeValidationError("tmdb_list source requires a list id or TMDB list URL")
        if source_type == "tmdb_url" and not str(source.get("tmdb_ref") or "").strip():
            raise RecipeValidationError("tmdb_url source requires a TMDB page URL")
        if source_type == "tmdb":
            subtype = str(source.get("subtype") or "trending").strip().lower()
            if subtype not in TMDB_SOURCE_SUBTYPES:
                raise RecipeValidationError(f"unknown tmdb subtype: {subtype!r}")
            if subtype == "page" and not str(source.get("tmdb_ref") or "").strip():
                raise RecipeValidationError("tmdb page source requires a TMDB page URL")
        if source_type in ("tmdb_person", "tmdb_company", "tmdb_keyword", "tmdb_collection") and not str(
            source.get("tmdb_ref") or ""
        ).strip():
            raise RecipeValidationError(f"{source_type} source requires a TMDB URL or numeric id")
        sort_by = source.get("sort_by")
        if sort_by is not None and str(sort_by).strip() and str(sort_by) not in TMDB_SOURCE_SORTS:
            raise RecipeValidationError(f"unknown TMDB source sort: {sort_by!r}")
        if source_type in ("mdblist", "trakt_list", "anilist") and not str(
            source.get("list_ref") or ""
        ).strip():
            raise RecipeValidationError(f"{source_type} source requires a list URL or user/slug")
        if source_type == "trakt":
            subtype = str(source.get("subtype") or "trending").strip().lower()
            if subtype not in TRAKT_SOURCE_SUBTYPES:
                raise RecipeValidationError(f"unknown trakt subtype: {subtype!r}")
            if subtype == "list" and not str(source.get("list_ref") or "").strip():
                raise RecipeValidationError("trakt list source requires a list URL or user/slug")
            if subtype in ("watched", "played", "collected"):
                period = str(source.get("period") or "weekly").strip().lower()
                if period not in TRAKT_CHART_PERIODS:
                    raise RecipeValidationError(f"unknown trakt chart period: {period!r}")
        if source_type == "trakt_chart":
            subtype = str(source.get("subtype") or "trending").strip().lower()
            if subtype not in TRAKT_CHART_SUBTYPES:
                raise RecipeValidationError(f"unknown trakt_chart subtype: {subtype!r}")
            period = str(source.get("period") or "weekly").strip().lower()
            if period not in TRAKT_CHART_PERIODS:
                raise RecipeValidationError(f"unknown trakt_chart period: {period!r}")
        if source_type == "tautulli":
            subtype = str(source.get("subtype") or "most_popular").strip().lower()
            if subtype not in TAUTULLI_SOURCE_SUBTYPES:
                raise RecipeValidationError(f"unknown tautulli subtype: {subtype!r}")
        if source_type == "arr_tag":
            if not str(source.get("instance_key") or "").strip():
                raise RecipeValidationError("arr_tag source requires an instance_key")
            try:
                if int(source.get("tag_id")) < 1:
                    raise RecipeValidationError("arr_tag source requires a tag_id")
            except (TypeError, ValueError) as exc:
                raise RecipeValidationError("arr_tag source requires a numeric tag_id") from exc
        normalized_sources.append(source)

    filters = _normalize_filters(definition.get("filters"))

    include_library = definition.get("include_library")
    if include_library is None:
        include_library = True
    else:
        include_library = bool(include_library)

    limit = definition.get("limit")
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise RecipeValidationError("limit must be an integer")
        if include_library and limit < 1:
            raise RecipeValidationError("limit must be >= 1 when library titles are enabled")
        limit = min(limit, MAX_COLLECTION_ITEMS)

    sort = definition.get("sort")
    if sort is not None and sort not in SORT_OPTIONS:
        raise RecipeValidationError(f"unknown sort option: {sort!r}")
    if sort is None:
        sort = _default_recipe_sort(normalized_sources)
    sort_provider = definition.get("sort_provider")
    if sort_provider is not None:
        if sort_provider not in MOVIE_RATING_PROVIDERS:
            raise RecipeValidationError(f"unknown sort_provider: {sort_provider!r}")
        if sort != "rating":
            sort_provider = None

    release_basis = definition.get("release_basis")
    if release_basis is not None and str(release_basis).strip():
        release_basis = str(release_basis).strip().lower()
        if release_basis not in RELEASE_WINDOW_BASES:
            raise RecipeValidationError(f"unknown release_basis: {release_basis!r}")
    else:
        release_basis = None

    pins = definition.get("pins") or {}
    if not isinstance(pins, dict):
        raise RecipeValidationError("pins must be an object")
    normalized_pins: dict[str, list[dict[str, Any]]] = {"include": [], "exclude": []}
    for bucket in ("include", "exclude"):
        entries = pins.get(bucket) or []
        if not isinstance(entries, list):
            raise RecipeValidationError(f"pins.{bucket} must be a list")
        for entry in entries:
            if not isinstance(entry, dict):
                raise RecipeValidationError(f"each pins.{bucket} item must be an object")
            if not (entry.get("tmdb_id") or entry.get("tvdb_id") or entry.get("imdb_id")):
                raise RecipeValidationError(f"each pins.{bucket} item needs a tmdb/tvdb/imdb id")
            normalized_pins[bucket].append(entry)

    return {
        "sources": normalized_sources,
        "filters": filters,
        "limit": limit,
        "include_library": include_library,
        "sort": sort,
        "sort_provider": sort_provider,
        "release_basis": release_basis,
        "pins": normalized_pins,
        "adopt_existing": bool(definition.get("adopt_existing")),
        "visible_on": _normalize_visible_on(definition.get("visible_on")),
        "auto_add": _stored_auto_add(definition.get("auto_add")),
    }


def titles_for_conflict_check(
    *,
    collection_title: str,
    definition: dict[str, Any],
    section_type: str,
) -> list[str]:
    """Titles that would be created/synced for conflict detection."""
    if sets_mod.is_collection_set_definition(definition):
        normalized = validate_definition(definition)
        set_cfg = normalized["collection_set"]
        children = sets_mod.expand_collection_set(set_cfg, section_type)
        return [str(child.get("title") or "").strip() for child in children if child.get("title")]
    title = str(collection_title or "").strip()
    return [title] if title else []

def _media_type_for_section(section_type: str) -> str:
    return "movie" if section_type == "movie" else "tv"


def _fetch_source_items(source: dict[str, Any], media_type: str) -> list[dict[str, Any]]:
    """Fetch candidates for one external source block (cached by the underlying clients)."""
    source_type = source.get("type")
    limit = int(source.get("limit") or DEFAULT_SOURCE_LIMIT)
    source_sort = tmdb_client.normalize_tmdb_sort_by(source.get("sort_by"), media_type)
    if source_type == "tmdb":
        subtype = str(source.get("subtype") or "trending").strip().lower()
        if subtype == "trending":
            return tmdb_client.fetch_trending(media_type, str(source.get("window") or "week"), limit)
        if subtype == "popular":
            return tmdb_client.fetch_popular(media_type, limit)
        if subtype == "upcoming":
            return tmdb_client.fetch_upcoming(
                media_type,
                limit,
                region=str(source.get("region") or "").strip() or None,
            )
        if subtype == "discover":
            return tmdb_client.fetch_discover(
                media_type,
                genre_ids=[int(g) for g in (source.get("genre_ids") or [])],
                genre_match=str(source.get("genre_match") or "any"),
                year_from=source.get("year_from"),
                year_to=source.get("year_to"),
                provider_ids=[int(p) for p in (source.get("provider_ids") or [])],
                watch_region=source.get("watch_region"),
                region=str(source.get("region") or "").strip() or None,
                original_language=str(source.get("original_language") or "").strip() or None,
                min_vote_average=source.get("min_vote_average"),
                sort_by=source_sort,
                limit=limit,
            )
        if subtype == "page":
            tmdb_ref = str(source.get("tmdb_ref") or "")
            kind = tmdb_client.parse_tmdb_resource_kind(tmdb_ref)
            if kind == "list":
                return tmdb_client.fetch_list(tmdb_ref, media_type, limit)
            if kind == "person":
                return tmdb_client.fetch_person_credits(tmdb_ref, media_type, limit)
            if kind == "company":
                return tmdb_client.fetch_company(tmdb_ref, media_type, limit, source_sort)
            if kind == "keyword":
                return tmdb_client.fetch_keyword(tmdb_ref, media_type, limit, source_sort)
            if kind == "collection":
                return tmdb_client.fetch_collection(tmdb_ref, media_type, limit)
            raise tmdb_client.TmdbError(
                "TMDB page source needs a TMDB list, person, company, keyword, or collection URL"
            )
        raise RecipeValidationError(f"unknown tmdb subtype: {subtype!r}")
    if source_type == "tmdb_trending":
        return tmdb_client.fetch_trending(media_type, str(source.get("window") or "week"), limit)
    if source_type == "tmdb_popular":
        return tmdb_client.fetch_popular(media_type, limit)
    if source_type == "tmdb_upcoming":
        return tmdb_client.fetch_upcoming(
            media_type,
            limit,
            region=str(source.get("region") or "").strip() or None,
        )
    if source_type == "tmdb_discover":
        return tmdb_client.fetch_discover(
            media_type,
            genre_ids=[int(g) for g in (source.get("genre_ids") or [])],
            genre_match=str(source.get("genre_match") or "any"),
            company_ids=[int(c) for c in (source.get("company_ids") or [])],
            network_ids=[int(n) for n in (source.get("network_ids") or [])],
            year_from=source.get("year_from"),
            year_to=source.get("year_to"),
            primary_release_date_gte=source.get("primary_release_date_gte"),
            primary_release_date_lte=source.get("primary_release_date_lte"),
            first_air_date_gte=source.get("first_air_date_gte"),
            first_air_date_lte=source.get("first_air_date_lte"),
            certification=str(source.get("certification") or "").strip() or None,
            certification_country=source.get("certification_country"),
            provider_ids=[int(p) for p in (source.get("provider_ids") or [])],
            watch_region=source.get("watch_region"),
            region=str(source.get("region") or "").strip() or None,
            original_language=str(source.get("original_language") or "").strip() or None,
            min_vote_average=source.get("min_vote_average"),
            sort_by=source_sort,
            limit=limit,
        )
    if source_type == "tmdb_url":
        tmdb_ref = str(source.get("tmdb_ref") or "")
        kind = tmdb_client.parse_tmdb_resource_kind(tmdb_ref)
        if kind == "list":
            return tmdb_client.fetch_list(tmdb_ref, media_type, limit)
        if kind == "person":
            return tmdb_client.fetch_person_credits(tmdb_ref, media_type, limit)
        if kind == "company":
            return tmdb_client.fetch_company(tmdb_ref, media_type, limit, source_sort)
        if kind == "keyword":
            return tmdb_client.fetch_keyword(tmdb_ref, media_type, limit, source_sort)
        if kind == "collection":
            return tmdb_client.fetch_collection(tmdb_ref, media_type, limit)
        raise tmdb_client.TmdbError("TMDB URL source needs a TMDB list, person, company, keyword, or collection URL")
    if source_type == "tmdb_list":
        return tmdb_client.fetch_list(str(source.get("list_id") or source.get("tmdb_ref") or ""), media_type, limit)
    if source_type == "tmdb_person":
        return tmdb_client.fetch_person_credits(str(source.get("tmdb_ref") or ""), media_type, limit)
    if source_type == "tmdb_company":
        return tmdb_client.fetch_company(str(source.get("tmdb_ref") or ""), media_type, limit, source_sort)
    if source_type == "tmdb_keyword":
        return tmdb_client.fetch_keyword(str(source.get("tmdb_ref") or ""), media_type, limit, source_sort)
    if source_type == "tmdb_collection":
        return tmdb_client.fetch_collection(str(source.get("tmdb_ref") or ""), media_type, limit)
    if source_type == "mdblist":
        return list_sources.fetch_mdblist(str(source.get("list_ref")), media_type, limit)
    if source_type == "trakt":
        subtype = str(source.get("subtype") or "trending").strip().lower()
        if subtype == "list":
            return list_sources.fetch_trakt_list(str(source.get("list_ref")), media_type, limit)
        return list_sources.fetch_trakt_chart(
            media_type,
            subtype,
            period=str(source.get("period") or "weekly"),
            limit=limit,
        )
    if source_type == "trakt_list":
        return list_sources.fetch_trakt_list(str(source.get("list_ref")), media_type, limit)
    if source_type == "trakt_chart":
        return list_sources.fetch_trakt_chart(
            media_type,
            str(source.get("subtype") or "trending"),
            period=str(source.get("period") or "weekly"),
            limit=limit,
        )
    if source_type == "stevenlu":
        return list_sources.fetch_stevenlu(str(source.get("list_ref") or ""), media_type, limit)
    if source_type == "anilist":
        return list_sources.fetch_anilist(str(source.get("list_ref")), media_type, limit)
    if source_type == "tautulli":
        return list_sources.fetch_tautulli(
            media_type,
            str(source.get("subtype") or "most_popular"),
            days=int(source.get("days") or 30),
            minimum_plays=int(source.get("minimum_plays") or 1),
            limit=limit,
        )
    if source_type == "arr_tag":
        return list_sources.fetch_arr_tag_items(
            media_type,
            instance_key=str(source.get("instance_key") or ""),
            tag_id=int(source.get("tag_id")),
            limit=limit,
        )
    return []


def _gather_source_candidates(sources: list[dict[str, Any]], media_type: str) -> Optional[list[dict[str, Any]]]:
    """Union all external source blocks (TMDB / MDBList / Trakt) into one candidate list.

    Returns None when there are no external sources. A catalog block does not
    discard these candidates: they still supply missing titles and sort data,
    while `_catalog_id_filter` widens catalog rows to every tracked title.
    Candidates carry tmdb/imdb/tvdb ids so catalog matching can fall back when a
    TMDB id is missing.
    """
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    has_external_source = False

    for source in sources:
        if source.get("type") == "catalog":
            continue
        has_external_source = True
        items = _fetch_source_items(source, media_type)
        for item in items:
            key = (
                f"tmdb:{item.get('tmdb_id')}"
                if item.get("tmdb_id")
                else f"imdb:{item.get('imdb_id')}"
                if item.get("imdb_id")
                else f"tvdb:{item.get('tvdb_id')}"
            )
            if key in seen:
                continue
            seen.add(key)
            candidates.append(item)

    if not has_external_source:
        return None
    return candidates


def _catalog_id_filter(
    sources: list[dict[str, Any]], candidates: Optional[list[dict[str, Any]]]
) -> Optional[dict[str, set]]:
    """Catalog rows to load: every tracked title with a catalog source, else only source matches."""
    if candidates is None or any(source.get("type") == "catalog" for source in sources):
        return None
    return _candidate_id_sets(candidates)


def _candidate_id_sets(candidates: list[dict[str, Any]]) -> dict[str, set]:
    return {
        "tmdb": {int(c["tmdb_id"]) for c in candidates if c.get("tmdb_id")},
        "imdb": {str(c["imdb_id"]) for c in candidates if c.get("imdb_id")},
        "tvdb": {int(c["tvdb_id"]) for c in candidates if c.get("tvdb_id")},
    }


def _candidate_index(candidates: Optional[list[dict[str, Any]]]) -> dict[tuple[str, Any], dict[str, Any]]:
    """Index candidates by every provider id they carry, for popularity lookups."""
    index: dict[tuple[str, Any], dict[str, Any]] = {}
    for c in candidates or []:
        if c.get("tmdb_id"):
            index.setdefault(("tmdb", int(c["tmdb_id"])), c)
        if c.get("imdb_id"):
            index.setdefault(("imdb", str(c["imdb_id"])), c)
        if c.get("tvdb_id"):
            index.setdefault(("tvdb", int(c["tvdb_id"])), c)
    return index


def _candidate_source_rank(candidates: Optional[list[dict[str, Any]]]) -> dict[tuple[str, Any], int]:
    """First-seen gather order for each provider id (for source_order arrange)."""
    ranks: dict[tuple[str, Any], int] = {}
    for index, candidate in enumerate(candidates or []):
        if candidate.get("tmdb_id"):
            ranks.setdefault(("tmdb", int(candidate["tmdb_id"])), index)
        if candidate.get("imdb_id"):
            ranks.setdefault(("imdb", str(candidate["imdb_id"])), index)
        if candidate.get("tvdb_id"):
            ranks.setdefault(("tvdb", int(candidate["tvdb_id"])), index)
    return ranks


_TMDB_RANKED_SUBTYPES = frozenset({"trending", "popular", "upcoming", "page"})


def _source_preserves_fetch_order(source: dict[str, Any]) -> bool:
    source_type = source.get("type")
    if source_type == "catalog":
        return False
    if source_type in (
        "tmdb_trending",
        "tmdb_popular",
        "tmdb_upcoming",
        "tmdb_discover",
        "tmdb_list",
        "tmdb_url",
        "tmdb_person",
        "tmdb_company",
        "tmdb_keyword",
        "tmdb_collection",
        "mdblist",
        "trakt_list",
        "trakt_chart",
        "stevenlu",
        "anilist",
        "tautulli",
        "arr_tag",
    ):
        return True
    if source_type == "tmdb":
        subtype = str(source.get("subtype") or "trending").strip().lower()
        return subtype in _TMDB_RANKED_SUBTYPES
    if source_type == "trakt":
        return True
    return False


def _default_recipe_sort(sources: list[dict[str, Any]]) -> str:
    if any(s.get("type") == "catalog" for s in sources):
        return "popularity"
    if sources and all(_source_preserves_fetch_order(s) for s in sources):
        return "source_order"
    return "popularity"


# ---------------------------------------------------------------------------
# Catalog matching
# ---------------------------------------------------------------------------

def _load_catalog_rows(section_type: str, id_sets: Optional[dict[str, set]]) -> list[Any]:
    """Load active catalog rows, optionally restricted to candidate ids (any provider matches)."""
    with session_scope() as session:
        if section_type == "movie":
            query = session.query(Movie).filter(Movie.is_deleted.is_(False))
            if id_sets is not None:
                clauses = []
                if id_sets.get("tmdb"):
                    clauses.append(Movie.tmdbid.in_(id_sets["tmdb"]))
                if id_sets.get("imdb"):
                    clauses.append(Movie.imdbid.in_(id_sets["imdb"]))
                if not clauses:
                    return []
                query = query.filter(or_(*clauses))
            rows = query.all()
        else:
            query = session.query(Series).filter(Series.is_deleted.is_(False))
            if id_sets is not None:
                clauses = []
                if id_sets.get("tmdb"):
                    clauses.append(Series.sonarr_tmdbid.in_(id_sets["tmdb"]))
                if id_sets.get("tvdb"):
                    clauses.append(Series.tvdbid.in_(id_sets["tvdb"]))
                if id_sets.get("imdb"):
                    clauses.append(Series.imdbid.in_(id_sets["imdb"]))
                if not clauses:
                    return []
                query = query.filter(or_(*clauses))
            rows = query.all()
        session.expunge_all()
    return rows


def _catalog_id_sets(rows: list[Any], section_type: str) -> dict[str, set]:
    tmdb: set[int] = set()
    imdb: set[str] = set()
    tvdb: set[int] = set()
    for row in rows:
        if section_type == "movie":
            if row.tmdbid:
                tmdb.add(int(row.tmdbid))
            if getattr(row, "imdbid", None):
                imdb.add(str(row.imdbid))
        else:
            if getattr(row, "sonarr_tmdbid", None):
                tmdb.add(int(row.sonarr_tmdbid))
            if getattr(row, "tvdbid", None):
                tvdb.add(int(row.tvdbid))
            if getattr(row, "imdbid", None):
                imdb.add(str(row.imdbid))
    return {"tmdb": tmdb, "imdb": imdb, "tvdb": tvdb}


def _is_discover_source_definition(definition: dict[str, Any], *, candidates: Optional[list[dict[str, Any]]]) -> bool:
    """TMDB fetch order drives the row when arrange is source order and library is off."""
    if candidates is None:
        return False
    if bool(definition.get("include_library", True)):
        return False
    sort = str(definition.get("sort") or "").strip().lower()
    return sort in ("", "source_order")


def _row_id_sets_for_match(row: Any, section_type: str) -> dict[str, set]:
    if section_type == "movie":
        return {
            "tmdb": {int(row.tmdbid)} if getattr(row, "tmdbid", None) else set(),
            "imdb": {str(row.imdbid)} if getattr(row, "imdbid", None) else set(),
            "tvdb": set(),
        }
    return {
        "tmdb": {int(row.sonarr_tmdbid)} if getattr(row, "sonarr_tmdbid", None) else set(),
        "imdb": {str(row.imdbid)} if getattr(row, "imdbid", None) else set(),
        "tvdb": {int(row.tvdbid)} if getattr(row, "tvdbid", None) else set(),
    }


def _row_for_candidate(candidate: dict[str, Any], rows: list[Any], section_type: str) -> Any | None:
    for row in rows:
        if _candidate_matches_ids(candidate, _row_id_sets_for_match(row, section_type)):
            return row
    return None


def _rows_in_candidate_source_order(
    candidates: list[dict[str, Any]],
    catalog_rows: list[Any],
    section_type: str,
    limit: int | None,
    pins: dict[str, Any],
) -> tuple[list[Any], int]:
    """Pick catalog rows that appear on the external list, in TMDB fetch order."""
    ordered: list[Any] = []
    seen: set[Any] = set()
    cap = min(int(limit), MAX_COLLECTION_ITEMS) if limit is not None else MAX_COLLECTION_ITEMS
    for candidate in candidates:
        if len(ordered) >= cap:
            break
        row = _row_for_candidate(candidate, catalog_rows, section_type)
        if row is None:
            continue
        ident = _row_identity(row, section_type)
        if ident in seen:
            continue
        seen.add(ident)
        ordered.append(row)
    return _apply_limit_with_pins(ordered, pins, section_type, cap)


def _build_source_lineup(
    candidates: list[dict[str, Any]],
    catalog_rows: list[Any],
    section_type: str,
    *,
    limit: int | None,
    file_state: dict[Any, tuple[bool, bool]],
    to_add_keys: set[str],
) -> list[dict[str, Any]]:
    cap = min(int(limit), MAX_COLLECTION_ITEMS) if limit is not None else len(candidates)
    lineup: list[dict[str, Any]] = []
    for candidate in candidates[:cap]:
        row = _row_for_candidate(candidate, catalog_rows, section_type)
        if row is not None:
            item = _row_summary(row, section_type, file_state)
            item["lineup_kind"] = "library"
            item["would_auto_add"] = False
            lineup.append(item)
            continue
        key = _missing_identity_key(candidate)
        lineup.append(
            {
                "title": candidate.get("title") or "Untitled",
                "year": candidate.get("year"),
                "tmdb_id": candidate.get("tmdb_id"),
                "tvdb_id": candidate.get("tvdb_id"),
                "imdb_id": candidate.get("imdb_id"),
                "poster": _candidate_poster_url(candidate),
                "file_state": "missing",
                "lineup_kind": "discover",
                "would_auto_add": bool(key and key in to_add_keys),
            }
        )
    return lineup


def _candidate_in_catalog(candidate: dict[str, Any], catalog_ids: dict[str, set]) -> bool:
    tmdb = candidate.get("tmdb_id")
    if tmdb and int(tmdb) in catalog_ids.get("tmdb", set()):
        return True
    imdb = candidate.get("imdb_id")
    if imdb and str(imdb) in catalog_ids.get("imdb", set()):
        return True
    tvdb = candidate.get("tvdb_id")
    if tvdb and int(tvdb) in catalog_ids.get("tvdb", set()):
        return True
    return False


def _candidate_poster_url(candidate: dict[str, Any]) -> Optional[str]:
    path = candidate.get("poster_path") or candidate.get("poster")
    if not path:
        return None
    text = str(path).strip()
    if not text:
        return None
    if text.startswith("http://") or text.startswith("https://"):
        return text
    if not text.startswith("/"):
        text = f"/{text}"
    return f"{TMDB_POSTER_BASE}{text}"


def _missing_from_arr_items(
    candidates: Optional[list[dict[str, Any]]],
    rows: list[Any],
    section_type: str,
    *,
    filters: Any = None,
    pins: Any = None,
    genre_map: Optional[dict[int, str]] = None,
    cap: int = MISSING_FROM_ARR_CAP,
    sort: Optional[str] = None,
    sort_provider: Optional[str] = None,
    release_basis: Optional[str] = None,
    preserve_source_order: bool = False,
) -> tuple[list[dict[str, Any]], int, int, list[str]]:
    """Source candidates not in the catalog, after recipe filters that can run off-list.

    Returns (items, filtered_count, prefilter_count, gap_labels).
    """
    if candidates is None:
        return [], 0, 0, []
    catalog_ids = _catalog_id_sets(rows, section_type)
    tree = _filters_tree(filters)
    gaps = _missing_filter_gap_labels(tree, section_type)
    raw: list[dict[str, Any]] = []
    for candidate in candidates:
        if _candidate_in_catalog(candidate, catalog_ids):
            continue
        if _candidate_excluded_by_pins(candidate, pins):
            continue
        raw.append(candidate)
    prefilter = len(raw)
    kept = [c for c in raw if tree is None or _candidate_node_passes(c, tree, section_type, genre_map or {})]
    if not preserve_source_order:
        kept = _sort_candidates(
            kept,
            sort,
            sort_provider,
            section_type=section_type,
            release_basis=release_basis,
        )
    items = [
        {
            "title": candidate.get("title") or "Untitled",
            "year": candidate.get("year"),
            "tmdb_id": candidate.get("tmdb_id"),
            "tvdb_id": candidate.get("tvdb_id"),
            "imdb_id": candidate.get("imdb_id"),
            "date": candidate.get("date"),
            "poster": _candidate_poster_url(candidate),
        }
        for candidate in kept[:cap]
    ]
    return items, len(kept), prefilter, gaps


_ISO639_ENGLISH = {
    "en": "english",
    "es": "spanish",
    "fr": "french",
    "de": "german",
    "it": "italian",
    "ja": "japanese",
    "ko": "korean",
    "zh": "chinese",
    "hi": "hindi",
    "pt": "portuguese",
    "ru": "russian",
    "ar": "arabic",
    "nl": "dutch",
    "sv": "swedish",
    "no": "norwegian",
    "da": "danish",
    "fi": "finnish",
    "pl": "polish",
    "tr": "turkish",
    "th": "thai",
    "cs": "czech",
    "hu": "hungarian",
    "el": "greek",
    "he": "hebrew",
    "id": "indonesian",
    "vi": "vietnamese",
    "uk": "ukrainian",
    "ro": "romanian",
    "ta": "tamil",
    "te": "telugu",
    "fa": "persian",
    "ms": "malay",
    "cn": "chinese",
}


def _candidate_genre_names(candidate: dict[str, Any], genre_map: dict[int, str]) -> set[str]:
    names = {str(n).strip().lower() for n in (candidate.get("genre_names") or []) if n}
    for gid in candidate.get("genre_ids") or []:
        try:
            mapped = genre_map.get(int(gid))
        except (TypeError, ValueError):
            mapped = None
        if mapped:
            names.add(str(mapped).strip().lower())
    return names


def _candidate_language_names(candidate: dict[str, Any]) -> set[str]:
    raw = candidate.get("original_language")
    if not raw:
        return set()
    text = str(raw).strip().lower()
    names = {text}
    if len(text) <= 3:
        mapped = _ISO639_ENGLISH.get(text)
        if mapped:
            names.add(mapped)
    return names


def _year_window_bounds(rule: dict[str, Any]) -> tuple[int, int]:
    op = str(rule.get("op") or "")
    if op == "gte":
        return int(rule.get("value") or 0), 9999
    if op == "lte":
        return 0, int(rule.get("value") or 9999)
    if op == "between":
        return int(rule.get("value") or 0), int(rule.get("value_to") or 9999)
    value = int(rule.get("value") or 0)
    return value, value


def _year_span_matches(start: Optional[int], end: Optional[int], rule: dict[str, Any]) -> bool:
    """True when [start, end] overlaps the rule window. ``end is None`` means still running."""
    if not start:
        return False
    low, high = _year_window_bounds(rule)
    last = int(end) if end else 9999
    return int(start) <= high and last >= low


def _year_from_date_value(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return int(raw.year)
    if hasattr(raw, "year") and not isinstance(raw, str):
        try:
            return int(raw.year)
        except (TypeError, ValueError):
            pass
    text = str(raw).strip()
    if len(text) >= 4 and text[:4].isdigit():
        year = int(text[:4])
        return year if year > 0 else None
    try:
        year = int(text)
    except (TypeError, ValueError):
        return None
    return year if year > 0 else None


def _candidate_year(candidate: dict[str, Any]) -> Optional[int]:
    try:
        year = int(candidate.get("year") or 0)
    except (TypeError, ValueError):
        year = 0
    if year:
        return year
    return _year_from_date_value(candidate.get("date"))


def _candidate_last_year(candidate: dict[str, Any]) -> Optional[int]:
    try:
        year = int(candidate.get("last_year") or 0)
    except (TypeError, ValueError):
        year = 0
    if year:
        return year
    return _year_from_date_value(candidate.get("last_air_date") or candidate.get("last_aired"))


def _row_premiere_year(row: Any) -> Optional[int]:
    try:
        year = int(row.year or 0)
    except (TypeError, ValueError):
        year = 0
    return year or None


def _row_year_span(
    row: Any,
    section_type: str,
    rule: dict[str, Any],
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]] = None,
) -> tuple[Optional[int], Optional[int]]:
    premiere = _row_premiere_year(row)
    basis = str(rule.get("basis") or "premiered")
    if section_type != "show" or basis != "aired_during":
        return premiere, premiere
    entry = (air_dates or {}).get(int(getattr(row, "id", 0) or 0)) or {}
    start_dt = entry.get("aired_start")
    end_dt = entry.get("aired_end")
    start = int(start_dt.year) if start_dt is not None else premiere
    if end_dt is not None:
        return start, int(end_dt.year)
    if start_dt is None:
        return premiere, premiere
    return start, None


def _candidate_basis_release_dt(
    candidate: dict[str, Any],
    section_type: str,
    basis: str,
) -> Optional[datetime]:
    text = str(basis or "").strip().lower()
    if section_type == "movie" and text in MOVIE_RELEASE_BASES:
        keyed = str(candidate.get(f"{text}_date") or "").strip()
        if len(keyed) >= 10:
            return _candidate_release_dt({**candidate, "date": keyed[:10]})
        if text == "theater":
            return _candidate_release_dt(candidate)
        return None
    return _candidate_release_dt(candidate)


def _candidate_release_dt(candidate: dict[str, Any]) -> Optional[datetime]:
    date = str(candidate.get("date") or "").strip()
    if date:
        try:
            parsed = datetime.fromisoformat(date.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        except ValueError:
            if len(date) >= 10 and date[4] == "-" and date[7] == "-":
                try:
                    return datetime(int(date[0:4]), int(date[5:7]), int(date[8:10]), tzinfo=timezone.utc)
                except ValueError:
                    pass
    year = _candidate_year(candidate)
    if year:
        return datetime(year, 1, 1, tzinfo=timezone.utc)
    return None


def _candidate_rating(candidate: dict[str, Any], section_type: str, provider: Optional[str]) -> Optional[tuple[float, int]]:
    ratings = candidate.get("ratings") if isinstance(candidate.get("ratings"), dict) else {}
    key = None
    if section_type == "movie" and provider:
        key = {"imdb": "imdb", "tmdb": "tmdb", "trakt": "trakt", "metacritic": "metacritic", "rottenTomatoes": "rottentomatoes"}.get(
            provider, str(provider).lower()
        )
        if key == "rottentomatoes":
            for alias in ("rottentomatoes", "rotten_tomatoes", "rt"):
                if alias in ratings:
                    key = alias
                    break
        hit = ratings.get(key) if key else None
        if isinstance(hit, dict) and hit.get("value") is not None:
            try:
                return float(hit["value"]), int(hit.get("votes") or 0)
            except (TypeError, ValueError):
                return None
        if provider == "tmdb" and candidate.get("vote_average") is not None:
            try:
                return float(candidate["vote_average"]), int(candidate.get("vote_count") or 0)
            except (TypeError, ValueError):
                return None
        return None
    if section_type != "movie":
        hit = ratings.get("imdb") or ratings.get("tmdb") or ratings.get("trakt")
        if isinstance(hit, dict) and hit.get("value") is not None:
            try:
                return float(hit["value"]), int(hit.get("votes") or 0)
            except (TypeError, ValueError):
                return None
        if candidate.get("vote_average") is not None:
            try:
                return float(candidate["vote_average"]), int(candidate.get("vote_count") or 0)
            except (TypeError, ValueError):
                return None
    return None


def _missing_filter_gap_labels(tree: Optional[dict[str, Any]], section_type: str) -> list[str]:
    if tree is None:
        return []
    labels: list[str] = []
    seen: set[str] = set()

    def walk(node: dict[str, Any]) -> None:
        if "field" in node:
            field = str(node.get("field") or "")
            label = None
            if field == "certification" and (node.get("values") or []):
                label = "Certification"
            elif field == "studio_network" and str(node.get("value") or "").strip():
                label = "Studio / network"
            elif field == "genre" and (node.get("values") or []):
                label = "Genre"
            elif field == "original_language" and (node.get("values") or []):
                label = "Original language"
            elif field == "rating":
                provider = node.get("provider")
                if section_type != "movie" or (provider and str(provider) != "tmdb") or not provider:
                    label = "Rating"
            elif field == "release_window":
                basis = str(node.get("basis") or "premiered")
                if basis not in {"premiered", "theater"}:
                    label = {
                        "digital": "Digital release",
                        "physical": "Physical release",
                        "latest_episode": "Latest episode air date",
                        "latest_season": "Latest season",
                    }.get(basis, "Release window")
            if label and label not in seen:
                seen.add(label)
                labels.append(label)
            return
        for child in node.get("children") or []:
            if isinstance(child, dict):
                walk(child)

    walk(tree)
    return labels


def _candidate_excluded_by_pins(candidate: dict[str, Any], pins: Any) -> bool:
    if not isinstance(pins, dict):
        return False
    for pin in pins.get("exclude") or []:
        if isinstance(pin, dict) and _candidate_matches_ids(candidate, _item_id_sets(pin)):
            return True
    return False


def _candidate_passes_filter(
    candidate: dict[str, Any],
    rule: dict[str, Any],
    section_type: str,
    genre_map: dict[int, str],
) -> bool:
    field = rule.get("field")
    op = str(rule.get("op") or "")

    if field == "year":
        start = _candidate_year(candidate)
        basis = str(rule.get("basis") or "premiered")
        if section_type == "show" and basis == "aired_during":
            return _year_span_matches(start, _candidate_last_year(candidate), rule)
        return _year_span_matches(start, start, rule)

    if field == "genre":
        values = {str(v).strip().lower() for v in (rule.get("values") or []) if v}
        if not values:
            return True
        genres = _candidate_genre_names(candidate, genre_map)
        if op == "excludes":
            if not genres:
                return True
            return not (genres & values)
        if not genres:
            return True
        return bool(genres & values)

    if field == "original_language":
        values = {str(v).strip().lower() for v in (rule.get("values") or []) if v}
        if not values:
            return True
        languages = _candidate_language_names(candidate)
        if op == "not_in":
            if not languages:
                return True
            return not (languages & values)
        if not languages:
            return True
        return bool(languages & values)

    if field == "certification":
        return True

    if field == "studio_network":
        return True

    if field == "monitored":
        expected = bool(rule.get("value", True))
        return not expected

    if field == "quality":
        needle = str(rule.get("value") or "").strip().lower()
        if not needle:
            return True
        return op == "not_contains"

    if field == "quality_profile":
        values = {str(v).strip() for v in (rule.get("values") or []) if v}
        if not values:
            return True
        return op == "not_in"

    if field == "instance":
        expected = str(rule.get("value") or "").strip()
        if not expected:
            return True
        return False

    if field == "release_window":
        basis = str(rule.get("basis") or "premiered")
        release = _candidate_basis_release_dt(candidate, section_type, basis)
        now = datetime.now(timezone.utc)
        if op in ("has_released", "not_yet_released"):
            if release is None:
                return False
            released = release <= now
            return released if op == "has_released" else not released
        days = int(rule.get("value") or 0)
        if days <= 0:
            return True
        if release is None:
            return False
        if op == "within_next":
            return now <= release <= now + timedelta(days=days)
        return now - timedelta(days=days) <= release <= now

    if field == "rating":
        threshold = float(rule.get("value") or 0)
        provider = rule.get("provider")
        if provider is not None:
            provider = str(provider)
        detail = _candidate_rating(candidate, section_type, provider)
        if detail is None:
            return True
        rating, votes = detail
        min_votes = rule.get("min_votes")
        if min_votes is not None:
            try:
                if votes < int(min_votes):
                    return False
            except (TypeError, ValueError):
                return False
        if op == "lte":
            return rating <= threshold
        return rating >= threshold

    return True


def _candidate_node_passes(
    candidate: dict[str, Any],
    node: dict[str, Any],
    section_type: str,
    genre_map: dict[int, str],
) -> bool:
    if "field" in node:
        return _candidate_passes_filter(candidate, node, section_type, genre_map)
    children = node.get("children") or []
    if not children:
        return True
    if node.get("op") == "or":
        return any(_candidate_node_passes(candidate, child, section_type, genre_map) for child in children)
    return all(_candidate_node_passes(candidate, child, section_type, genre_map) for child in children)


def _tmdb_genre_map(media_type: str) -> dict[int, str]:
    try:
        return {int(g["id"]): str(g.get("name") or "").strip().lower() for g in tmdb_client.fetch_genres(media_type) if g.get("id")}
    except Exception:
        return {}


def _missing_identity_key(item: dict[str, Any]) -> Optional[str]:
    if item.get("tmdb_id"):
        return f"tmdb:{int(item['tmdb_id'])}"
    if item.get("tvdb_id"):
        return f"tvdb:{int(item['tvdb_id'])}"
    if item.get("imdb_id"):
        return f"imdb:{item['imdb_id']}"
    return None


def _missing_identity_keys(items: list[dict[str, Any]]) -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()
    for item in items:
        key = _missing_identity_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        keys.append(key)
    return keys


def _new_missing_count(current_keys: list[str], previous_summary: Any) -> Optional[int]:
    """Titles missing now that were not missing on the last successful keyed run.

    Returns None when there is no prior baseline (first run or legacy summaries).
    """
    if not isinstance(previous_summary, dict) or "missing_from_arr_keys" not in previous_summary:
        return None
    previous = {str(k) for k in (previous_summary.get("missing_from_arr_keys") or []) if k}
    return sum(1 for key in current_keys if key not in previous)


def _dedupe_rows(rows: list[Any], section_type: str) -> list[Any]:
    """Collapse multi-instance rows for the same title into one entry."""
    seen: set[Any] = set()
    deduped = []
    for row in rows:
        key = row.tmdbid if section_type == "movie" else row.tvdbid
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


# ---------------------------------------------------------------------------
# Filter blocks
# ---------------------------------------------------------------------------

def _row_genres(row: Any, section_type: str) -> list[str]:
    raw = row.radarr_genres if section_type == "movie" else row.sonarr_genres
    if not isinstance(raw, list):
        return []
    return [str(g).strip().lower() for g in raw if g]


def _row_certification(row: Any, section_type: str) -> str:
    raw = row.radarr_certification if section_type == "movie" else row.sonarr_certification
    return str(raw or "").strip().upper()


def _row_studio_network(row: Any, section_type: str) -> str:
    raw = row.radarr_studio if section_type == "movie" else row.sonarr_network
    return str(raw or "").strip().lower()


def _row_monitored(row: Any, section_type: str) -> bool:
    return bool(row.radarr_monitored if section_type == "movie" else row.sonarr_monitored)


def _row_quality(row: Any, section_type: str) -> str:
    raw = row.radarr_quality if section_type == "movie" else row.sonarr_quality
    return str(raw or "").strip().lower()


def _row_payload(row: Any, section_type: str) -> dict[str, Any]:
    raw = row.radarr_payload_raw if section_type == "movie" else row.sonarr_payload_raw
    return raw if isinstance(raw, dict) else {}


def _row_original_language(row: Any, section_type: str) -> str:
    lang = _row_payload(row, section_type).get("originalLanguage")
    if isinstance(lang, dict):
        return str(lang.get("name") or "").strip().lower()
    return str(lang or "").strip().lower()


def _row_quality_profile_key(row: Any, section_type: str) -> str:
    """Composite '{instance_key}:{qualityProfileId}' matching builder-meta option keys."""
    profile_id = _row_payload(row, section_type).get("qualityProfileId")
    if profile_id is None:
        return ""
    return f"{str(row.instance_key or '')}:{profile_id}"


def _nested_rating_entry(raw: dict[str, Any], provider: str) -> Optional[tuple[float, int]]:
    nested = raw.get(provider)
    if not isinstance(nested, dict):
        return None
    value = nested.get("value")
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    votes_raw = nested.get("votes")
    try:
        votes = int(votes_raw or 0)
    except (TypeError, ValueError):
        votes = 0
    return float(value), max(0, votes)


def _row_rating_detail(
    row: Any,
    section_type: str,
    provider: Optional[str] = None,
) -> Optional[tuple[float, int]]:
    """Return (value, votes) from ARR ratings JSON.

    Movies (Radarr): ``provider`` selects imdb/tmdb/trakt/metacritic/rottenTomatoes on
    that provider's native scale. When ``provider`` is omitted, keep the legacy
    best-effort fallback (IMDb → TMDB → Metacritic → RT), with RT scaled to ~0–10
    so older recipes that assume a /10 threshold keep working.

    Shows (Sonarr): single flat ``value`` / ``votes`` from Skyhook (typically IMDb
    when mapped); ``provider`` is ignored.
    """
    raw = row.radarr_ratings if section_type == "movie" else row.sonarr_ratings
    if not isinstance(raw, dict):
        return None

    if section_type != "movie":
        direct = raw.get("value")
        if not isinstance(direct, (int, float)) or direct <= 0:
            return None
        try:
            votes = int(raw.get("votes") or 0)
        except (TypeError, ValueError):
            votes = 0
        return float(direct), max(0, votes)

    if provider:
        return _nested_rating_entry(raw, str(provider))

    # Legacy movie path (no provider on the rule).
    for key in ("imdb", "tmdb", "metacritic", "rottenTomatoes", "trakt"):
        entry = _nested_rating_entry(raw, key)
        if entry is None:
            continue
        value, votes = entry
        if key == "rottenTomatoes" and value > 10:
            value = value / 10.0
        elif key == "metacritic" and value > 10:
            value = value / 10.0
        return value, votes
    return None


def _row_rating(row: Any, section_type: str, provider: Optional[str] = None) -> Optional[float]:
    detail = _row_rating_detail(row, section_type, provider)
    return detail[0] if detail else None


def _row_release_date(row: Any, section_type: str) -> Optional[datetime]:
    """Legacy fallback: movies prefer digital → physical → theater; shows use series premiere."""
    if section_type == "movie":
        raw = row.digital_release_date or row.physical_release_date or row.theater_release_date
    else:
        raw = row.sonarr_first_aired
    return _coerce_utc_datetime(raw)


def _row_movie_basis_date(row: Any, basis: str) -> Optional[datetime]:
    """Movie release date for a chosen type, with calendar-style fallback to other types."""
    if basis not in MOVIE_RELEASE_BASES:
        return _row_release_date(row, "movie")
    basis_to_type = {
        "theater": "inCinemas",
        "digital": "digitalRelease",
        "physical": "physicalRelease",
    }
    type_to_column = {
        "inCinemas": "theater_release_date",
        "digitalRelease": "digital_release_date",
        "physicalRelease": "physical_release_date",
    }
    start_type = basis_to_type.get(basis, "inCinemas")
    order = [start_type] + [t for t in basis_to_type.values() if t != start_type]
    for release_type in order:
        col = type_to_column[release_type]
        raw = getattr(row, col, None)
        if raw:
            return _coerce_utc_datetime(raw)
    return None


def _coerce_utc_datetime(raw: Any) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    try:
        return datetime(raw.year, raw.month, raw.day, tzinfo=timezone.utc)
    except Exception:
        return None


def _iter_filter_rules(filters: Any):
    """Yield every leaf rule from a flat rule list or an and/or tree."""
    if isinstance(filters, list):
        for rule in filters:
            if isinstance(rule, dict) and "field" in rule:
                yield rule
        return
    if isinstance(filters, dict):
        if "field" in filters:
            yield filters
            return
        for child in filters.get("children") or []:
            yield from _iter_filter_rules(child)


def _definition_needs_air_dates(normalized: dict[str, Any], section_type: str) -> bool:
    if section_type == "movie":
        return False
    if normalized.get("sort") == "latest_aired":
        return True
    for rule in _iter_filter_rules(normalized["filters"]):
        if rule.get("field") == "release_window" and rule.get("basis") in ("latest_episode", "latest_season"):
            return True
        if rule.get("field") == "year" and str(rule.get("basis") or "") == "aired_during":
            return True
    return False


def _load_air_date_lookup(series_row_ids: list[int]) -> dict[int, dict[str, Optional[datetime]]]:
    """Per catalog Series row: latest aired episode date + premiere date of the newest aired season.

    Closes the "Seerr gap": a 2015 series with a season that aired last week counts
    as recent under latest_episode/latest_season, unlike the premiere-based date.
    """
    if not series_row_ids:
        return {}
    today = local_today()
    lookup: dict[int, dict[str, Optional[datetime]]] = {}
    with session_scope() as session:
        latest_episode_rows = (
            session.query(Season.series_id, func.max(Episode.air_date))
            .join(Episode, Episode.season_id == Season.id)
            .filter(
                Season.series_id.in_(series_row_ids),
                Season.is_deleted.is_(False),
                Episode.is_deleted.is_(False),
                Episode.air_date.isnot(None),
                Episode.air_date <= today,
            )
            .group_by(Season.series_id)
            .all()
        )
        for series_id, latest in latest_episode_rows:
            lookup.setdefault(int(series_id), {})["latest_episode"] = _coerce_utc_datetime(latest)

        aired_span_rows = (
            session.query(Season.series_id, func.min(Episode.air_date), func.max(Episode.air_date))
            .join(Episode, Episode.season_id == Season.id)
            .filter(
                Season.series_id.in_(series_row_ids),
                Season.is_deleted.is_(False),
                Episode.is_deleted.is_(False),
                Episode.air_date.isnot(None),
            )
            .group_by(Season.series_id)
            .all()
        )
        for series_id, earliest, latest in aired_span_rows:
            entry = lookup.setdefault(int(series_id), {})
            entry["aired_start"] = _coerce_utc_datetime(earliest)
            entry["aired_end"] = _coerce_utc_datetime(latest)

        # Season premieres: MIN(air_date) per season, then the newest premiere that has
        # already aired. Season 0 (specials) excluded so a one-off special doesn't count
        # as a "new season".
        premiere_sub = (
            session.query(
                Season.series_id.label("series_id"),
                func.min(Episode.air_date).label("premiere"),
            )
            .join(Episode, Episode.season_id == Season.id)
            .filter(
                Season.series_id.in_(series_row_ids),
                Season.is_deleted.is_(False),
                Season.season_number > 0,
                Episode.is_deleted.is_(False),
                Episode.air_date.isnot(None),
            )
            .group_by(Season.series_id, Season.id)
            .subquery()
        )
        latest_season_rows = (
            session.query(premiere_sub.c.series_id, func.max(premiere_sub.c.premiere))
            .filter(premiere_sub.c.premiere <= today)
            .group_by(premiere_sub.c.series_id)
            .all()
        )
        for series_id, premiere in latest_season_rows:
            lookup.setdefault(int(series_id), {})["latest_season"] = _coerce_utc_datetime(premiere)
    return lookup


def _row_basis_date(
    row: Any,
    section_type: str,
    basis: str,
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]],
) -> Optional[datetime]:
    if section_type == "movie":
        return _row_movie_basis_date(row, basis)
    if basis == "premiered":
        return _coerce_utc_datetime(row.sonarr_first_aired)
    if basis not in ("latest_episode", "latest_season"):
        return _row_release_date(row, section_type)
    if air_dates is None:
        return None
    return (air_dates.get(int(row.id)) or {}).get(basis)


def _passes_filter(
    row: Any,
    rule: dict[str, Any],
    section_type: str,
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]] = None,
) -> bool:
    field = rule.get("field")
    op = str(rule.get("op") or "")

    if field == "genre":
        values = {str(v).strip().lower() for v in (rule.get("values") or []) if v}
        if not values:
            return True
        genres = set(_row_genres(row, section_type))
        if op == "excludes":
            return not (genres & values)
        return bool(genres & values)

    if field == "year":
        start, end = _row_year_span(row, section_type, rule, air_dates)
        return _year_span_matches(start, end, rule)

    if field == "certification":
        values = {str(v).strip().upper() for v in (rule.get("values") or []) if v}
        if not values:
            return True
        cert = _row_certification(row, section_type)
        if op == "not_in":
            return cert not in values
        return cert in values

    if field == "studio_network":
        needle = str(rule.get("value") or "").strip().lower()
        if not needle:
            return True
        haystack = _row_studio_network(row, section_type)
        if op == "not_contains":
            return needle not in haystack
        return needle in haystack

    if field == "monitored":
        expected = bool(rule.get("value", True))
        return _row_monitored(row, section_type) == expected

    if field == "quality":
        needle = str(rule.get("value") or "").strip().lower()
        if not needle:
            return True
        haystack = _row_quality(row, section_type)
        if op == "not_contains":
            return needle not in haystack
        return needle in haystack

    if field == "quality_profile":
        values = {str(v).strip() for v in (rule.get("values") or []) if v}
        if not values:
            return True
        profile_key = _row_quality_profile_key(row, section_type)
        if op == "not_in":
            return profile_key not in values
        return profile_key in values

    if field == "original_language":
        values = {str(v).strip().lower() for v in (rule.get("values") or []) if v}
        if not values:
            return True
        language = _row_original_language(row, section_type)
        if op == "not_in":
            return language not in values
        return language in values

    if field == "instance":
        expected = str(rule.get("value") or "").strip()
        if not expected:
            return True
        return str(row.instance_key or "") == expected

    if field == "release_window":
        basis = str(rule.get("basis") or "premiered")
        release = _row_basis_date(row, section_type, basis, air_dates)
        now = datetime.now(timezone.utc)
        if op in ("has_released", "not_yet_released"):
            if release is None:
                return False
            released = release <= now
            return released if op == "has_released" else not released
        days = int(rule.get("value") or 0)
        if days <= 0:
            return True
        if release is None:
            return False
        if op == "within_next":
            return now <= release <= now + timedelta(days=days)
        return now - timedelta(days=days) <= release <= now

    if field == "rating":
        threshold = float(rule.get("value") or 0)
        provider = rule.get("provider")
        if provider is not None:
            provider = str(provider)
        detail = _row_rating_detail(row, section_type, provider)
        if detail is None:
            return False
        rating, votes = detail
        min_votes = rule.get("min_votes")
        if min_votes is not None:
            try:
                if votes < int(min_votes):
                    return False
            except (TypeError, ValueError):
                return False
        if op == "lte":
            return rating <= threshold
        return rating >= threshold

    return True


def _node_passes(
    row: Any,
    node: dict[str, Any],
    section_type: str,
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]] = None,
) -> bool:
    """Recursive and/or tree evaluation with short-circuiting; empty groups pass."""
    if "field" in node:
        return _passes_filter(row, node, section_type, air_dates)
    children = node.get("children") or []
    if not children:
        return True
    if node.get("op") == "or":
        return any(_node_passes(row, child, section_type, air_dates) for child in children)
    return all(_node_passes(row, child, section_type, air_dates) for child in children)


def _filters_tree(filters: Any) -> Optional[dict[str, Any]]:
    """Coerce a (possibly legacy) filters value to a tree root, or None when empty."""
    if not filters:
        return None
    if isinstance(filters, list):
        return {"op": "and", "children": [rule for rule in filters if isinstance(rule, dict)]}
    if isinstance(filters, dict) and (filters.get("children") or "field" in filters):
        return filters
    return None


def _apply_filters(
    rows: list[Any],
    filters: Any,
    section_type: str,
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]] = None,
) -> list[Any]:
    tree = _filters_tree(filters)
    if tree is None:
        return rows
    return [row for row in rows if _node_passes(row, tree, section_type, air_dates)]


# ---------------------------------------------------------------------------
# Sort / limit
# ---------------------------------------------------------------------------

_LEADING_NON_ALNUM = re.compile(r"^[^a-z0-9]+", re.IGNORECASE)
_LEADING_ARTICLE = re.compile(r"^(the|an|a)\s+", re.IGNORECASE)


def _title_sort_key(title: str | None) -> str:
    """Same rules as frontend `titleSortKey`: drop leading punctuation and a/an/the."""
    raw = str(title or "").strip().lower()
    raw = _LEADING_NON_ALNUM.sub("", raw)
    raw = _LEADING_ARTICLE.sub("", raw)
    raw = _LEADING_NON_ALNUM.sub("", raw)
    return raw


def _sort_rows(
    rows: list[Any],
    sort: Optional[str],
    section_type: str,
    candidate_index: dict[tuple[str, Any], dict[str, Any]],
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]] = None,
    sort_provider: Optional[str] = None,
    release_basis: Optional[str] = None,
    candidate_rank: Optional[dict[tuple[str, Any], int]] = None,
) -> list[Any]:
    if sort == "source_order" and candidate_rank:
        tail = len(candidate_rank) + 1

        def source_order_key(row: Any) -> int:
            tmdb_id = row.tmdbid if section_type == "movie" else row.sonarr_tmdbid
            if tmdb_id:
                rank = candidate_rank.get(("tmdb", int(tmdb_id)))
                if rank is not None:
                    return rank
            imdb = getattr(row, "imdbid", None)
            if imdb:
                rank = candidate_rank.get(("imdb", str(imdb)))
                if rank is not None:
                    return rank
            if section_type != "movie":
                tvdb = getattr(row, "tvdbid", None)
                if tvdb:
                    rank = candidate_rank.get(("tvdb", int(tvdb)))
                    if rank is not None:
                        return rank
            return tail

        return sorted(rows, key=source_order_key)
    if sort == "title":
        return sorted(rows, key=lambda r: _title_sort_key(getattr(r, "title", None)))
    if sort == "release_date":
        epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)
        basis = release_basis
        if section_type == "movie" and basis in MOVIE_RELEASE_BASES:

            def movie_release_key(row: Any) -> datetime:
                return _row_basis_date(row, section_type, str(basis), air_dates) or epoch

            return sorted(rows, key=movie_release_key, reverse=True)
        if section_type != "movie" and basis in ("premiered", "latest_episode", "latest_season"):

            def show_release_key(row: Any) -> datetime:
                return _row_basis_date(row, section_type, str(basis), air_dates) or epoch

            return sorted(rows, key=show_release_key, reverse=True)
        return sorted(rows, key=lambda r: _row_release_date(r, section_type) or epoch, reverse=True)
    if sort == "latest_aired":
        # Shows: latest aired episode; movies (or shows missing episode data): release date.
        epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)
        aired_basis = release_basis if release_basis in ("latest_episode", "latest_season", "premiered") else "latest_episode"

        def aired_key(row: Any) -> datetime:
            value = _row_basis_date(row, section_type, aired_basis, air_dates)
            return value or _row_release_date(row, section_type) or epoch

        return sorted(rows, key=aired_key, reverse=True)
    if sort == "rating":
        provider = sort_provider if section_type == "movie" else None
        if section_type == "movie" and not provider:
            provider = "imdb"

        def rating_key(row: Any) -> float:
            detail = _row_rating_detail(row, section_type, provider)
            if detail is None:
                return float("-inf")
            return detail[0]

        return sorted(rows, key=rating_key, reverse=True)
    if sort == "popularity" and candidate_index:
        def popularity(row: Any) -> float:
            tmdb_id = row.tmdbid if section_type == "movie" else row.sonarr_tmdbid
            item = candidate_index.get(("tmdb", int(tmdb_id or 0)))
            if item is None and getattr(row, "imdbid", None):
                item = candidate_index.get(("imdb", str(row.imdbid)))
            if item is None and section_type != "movie" and getattr(row, "tvdbid", None):
                item = candidate_index.get(("tvdb", int(row.tvdbid)))
            return float(item.get("popularity") or 0) if item else 0.0
        return sorted(rows, key=popularity, reverse=True)
    if sort == "recent":
        epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)

        def added_key(row: Any) -> datetime:
            value = getattr(row, "radarr_added_at", None) if section_type == "movie" else getattr(row, "sonarr_added_at", None)
            if value is None:
                value = getattr(row, "created_at", None)
            if isinstance(value, datetime):
                if value.tzinfo is None:
                    return value.replace(tzinfo=timezone.utc)
                return value
            return epoch

        return sorted(rows, key=added_key, reverse=True)
    if sort == "random":
        seed = int(datetime.now(timezone.utc).strftime("%Y%m%d%H"))
        rng = random.Random(seed)
        out = list(rows)
        rng.shuffle(out)
        return out
    return rows


def _candidate_rating_score(candidate: dict[str, Any], sort_provider: Optional[str]) -> float:
    ratings = candidate.get("ratings") if isinstance(candidate.get("ratings"), dict) else {}
    if sort_provider and ratings:
        raw = ratings.get(sort_provider) or ratings.get(str(sort_provider).lower())
        if isinstance(raw, dict):
            raw = raw.get("value")
        try:
            if raw is not None:
                return float(raw)
        except (TypeError, ValueError):
            pass
    try:
        return float(candidate.get("vote_average"))
    except (TypeError, ValueError):
        return float("-inf")


def _sort_candidates(
    candidates: list[dict[str, Any]],
    sort: Optional[str],
    sort_provider: Optional[str] = None,
    *,
    section_type: str = "movie",
    release_basis: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Apply the recipe Arrange sort to missing-from-ARR candidates (stable)."""
    if not sort or sort == "source_order":
        return candidates
    indexed = list(enumerate(candidates))
    epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)

    def keyed(item: tuple[int, dict[str, Any]]) -> tuple:
        index, candidate = item
        if sort == "title":
            return (_title_sort_key(candidate.get("title")), index)
        if sort in ("release_date", "latest_aired"):
            basis = (
                release_basis
                if release_basis in ("latest_episode", "latest_season", "premiered")
                else (release_basis if sort == "release_date" else "latest_episode")
            )
            dt = _candidate_basis_release_dt(candidate, section_type, str(basis or "theater")) or epoch
            return (-dt.timestamp(), index)
        if sort == "rating":
            score = _candidate_rating_score(candidate, sort_provider)
            return (-score, index)
        if sort == "random":
            return (index,)
        if sort == "recent":
            return (index,)
        # popularity score (stable tie-break by gather index)
        try:
            pop = float(candidate.get("popularity") or 0)
        except (TypeError, ValueError):
            pop = 0.0
        return (-pop, index)

    indexed.sort(key=keyed)
    return [candidate for _index, candidate in indexed]


def _landing_indexes(
    rows: list[Any],
    items: list[dict[str, Any]],
    sort: Optional[str],
    section_type: str,
    candidate_index: dict[tuple[str, Any], dict[str, Any]],
    candidate_rank: dict[tuple[str, Any], int],
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]] = None,
    sort_provider: Optional[str] = None,
    release_basis: Optional[str] = None,
) -> list[Optional[int]]:
    """Slot in the sorted ``rows`` where each missing candidate would land once added.

    Returns ``None`` per item when the arrange has no comparable key (random, recently added).
    """
    if not items:
        return []

    def row_ids(row: Any) -> list[tuple[str, Any]]:
        ids: list[tuple[str, Any]] = []
        tmdb_id = row.tmdbid if section_type == "movie" else row.sonarr_tmdbid
        if tmdb_id:
            ids.append(("tmdb", int(tmdb_id)))
        if getattr(row, "imdbid", None):
            ids.append(("imdb", str(row.imdbid)))
        if section_type != "movie" and getattr(row, "tvdbid", None):
            ids.append(("tvdb", int(row.tvdbid)))
        return ids

    def item_ids(item: dict[str, Any]) -> list[tuple[str, Any]]:
        ids: list[tuple[str, Any]] = []
        if item.get("tmdb_id"):
            ids.append(("tmdb", int(item["tmdb_id"])))
        if item.get("imdb_id"):
            ids.append(("imdb", str(item["imdb_id"])))
        if item.get("tvdb_id"):
            ids.append(("tvdb", int(item["tvdb_id"])))
        return ids

    epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)
    tail = len(candidate_rank) + 1
    # Keys ascend in display order (descending sorts are negated).
    row_key: Any
    item_key: Any
    if sort == "source_order":
        row_key = lambda r: min((candidate_rank[k] for k in row_ids(r) if k in candidate_rank), default=tail)
        item_key = lambda it: min((candidate_rank[k] for k in item_ids(it) if k in candidate_rank), default=tail)
    elif sort == "popularity":

        def pop_of(ids: list[tuple[str, Any]], fallback: Any = None) -> float:
            for k in ids:
                if k in candidate_index:
                    return float(candidate_index[k].get("popularity") or 0)
            return float(fallback or 0)

        row_key = lambda r: -pop_of(row_ids(r))
        item_key = lambda it: -pop_of(item_ids(it), it.get("popularity"))
    elif sort == "title":
        row_key = lambda r: _title_sort_key(getattr(r, "title", None))
        item_key = lambda it: _title_sort_key(it.get("title"))
    elif sort in ("release_date", "latest_aired"):

        def row_dt(r: Any) -> datetime:
            if sort == "latest_aired":
                basis = release_basis if release_basis in ("latest_episode", "latest_season", "premiered") else "latest_episode"
                return _row_basis_date(r, section_type, basis, air_dates) or _row_release_date(r, section_type) or epoch
            if release_basis:
                return _row_basis_date(r, section_type, str(release_basis), air_dates) or epoch
            return _row_release_date(r, section_type) or epoch

        row_key = lambda r: -row_dt(r).timestamp()
        item_key = lambda it: -(
            _candidate_basis_release_dt(
                it,
                section_type,
                str(release_basis or ("latest_episode" if sort == "latest_aired" else "theater")),
            )
            or epoch
        ).timestamp()
    elif sort == "rating":
        provider = sort_provider if section_type == "movie" else None
        if section_type == "movie" and not provider:
            provider = "imdb"

        def row_rating(r: Any) -> float:
            detail = _row_rating_detail(r, section_type, provider)
            return detail[0] if detail else float("-inf")

        row_key = lambda r: -row_rating(r)
        item_key = lambda it: -_candidate_rating_score(it, provider)
    else:
        return [None] * len(items)

    keys = [row_key(r) for r in rows]
    out: list[Optional[int]] = []
    for item in items:
        k = item_key(item)
        out.append(sum(1 for rk in keys if rk <= k))
    return out


# ---------------------------------------------------------------------------
# Pins (always include / always exclude)
# ---------------------------------------------------------------------------

def _pin_id_sets(entries: list[dict[str, Any]]) -> dict[str, set]:
    return {
        "tmdb": {int(e["tmdb_id"]) for e in entries if e.get("tmdb_id")},
        "imdb": {str(e["imdb_id"]) for e in entries if e.get("imdb_id")},
        "tvdb": {int(e["tvdb_id"]) for e in entries if e.get("tvdb_id")},
    }


def _row_matches_ids(row: Any, section_type: str, id_sets: dict[str, set]) -> bool:
    if section_type == "movie":
        if id_sets["tmdb"] and int(row.tmdbid or 0) in id_sets["tmdb"]:
            return True
    else:
        if id_sets["tmdb"] and int(row.sonarr_tmdbid or 0) in id_sets["tmdb"]:
            return True
        if id_sets["tvdb"] and int(row.tvdbid or 0) in id_sets["tvdb"]:
            return True
    if id_sets["imdb"] and str(getattr(row, "imdbid", "") or "") in id_sets["imdb"]:
        return True
    return False


def _row_identity(row: Any, section_type: str) -> Any:
    return row.tmdbid if section_type == "movie" else row.tvdbid


def _apply_exclude_pins(
    rows: list[Any],
    pins: dict[str, list[dict[str, Any]]],
    section_type: str,
) -> tuple[list[Any], int]:
    """Drop excluded titles regardless of source/filters. Runs before the item limit."""
    exclude_entries = pins.get("exclude") or []
    if not exclude_entries:
        return rows, 0
    exclude_ids = _pin_id_sets(exclude_entries)
    kept = [row for row in rows if not _row_matches_ids(row, section_type, exclude_ids)]
    return kept, len(rows) - len(kept)


def _merge_include_pins(
    rows: list[Any],
    pins: dict[str, list[dict[str, Any]]],
    section_type: str,
) -> list[Any]:
    """Force-add pinned catalog rows (bypassing sources/filters) so they sort with everything else."""
    include_entries = pins.get("include") or []
    if not include_entries:
        return rows
    include_ids = _pin_id_sets(include_entries)
    present = {_row_identity(row, section_type) for row in rows}
    pin_rows = _dedupe_rows(_load_catalog_rows(section_type, include_ids), section_type)
    for row in pin_rows:
        if _row_identity(row, section_type) in present:
            continue
        present.add(_row_identity(row, section_type))
        rows.append(row)
    return rows


def _apply_limit_with_pins(
    rows: list[Any],
    pins: dict[str, list[dict[str, Any]]],
    section_type: str,
    limit: int,
) -> tuple[list[Any], int]:
    """Cap the sorted selection while guaranteeing include-pinned rows survive.

    Pinned rows keep their sorted position and count toward the limit; non-pinned
    rows fill the remaining slots in sort order. Returns (rows, pinned_in_count).
    """
    include_entries = pins.get("include") or []
    if not include_entries:
        return rows[:limit], 0
    include_ids = _pin_id_sets(include_entries)
    pinned_total = sum(1 for row in rows if _row_matches_ids(row, section_type, include_ids))
    nonpinned_budget = max(limit - pinned_total, 0)
    selected: list[Any] = []
    pinned_in = 0
    for row in rows:
        if _row_matches_ids(row, section_type, include_ids):
            selected.append(row)
            pinned_in += 1
        elif nonpinned_budget > 0:
            selected.append(row)
            nonpinned_budget -= 1
    return selected, pinned_in


# ---------------------------------------------------------------------------
# Provider keys for Plex resolution
# ---------------------------------------------------------------------------

def _provider_key_groups(rows: list[Any], section_type: str) -> list[list[str]]:
    groups = []
    for row in rows:
        if section_type == "movie":
            groups.append([f"tmdb:{row.tmdbid}"])
        else:
            keys = []
            if row.tvdbid:
                keys.append(f"tvdb:{row.tvdbid}")
            if row.sonarr_tmdbid:
                keys.append(f"tmdb:{row.sonarr_tmdbid}")
            groups.append(keys or ["tvdb:0"])
    return groups


def _row_has_file_placeholder(row: Any, section_type: str) -> tuple[bool, bool]:
    if section_type == "movie":
        return bool(getattr(row, "has_file", False)), bool(getattr(row, "has_placeholder", False))
    has_file = bool(getattr(row, "has_files", False) or int(getattr(row, "episode_files", 0) or 0))
    has_placeholder = bool(
        int(getattr(row, "episode_placeholders", 0) or 0) or getattr(row, "has_placeholder", False)
    )
    return has_file, has_placeholder


def _catalog_file_state(rows: list[Any], section_type: str) -> dict[Any, tuple[bool, bool]]:
    """OR file/placeholder flags across ARR instances for the same title."""
    acc: dict[Any, tuple[bool, bool]] = {}
    for row in rows:
        ident = _row_identity(row, section_type)
        if ident in (None, 0):
            continue
        has_file, has_placeholder = _row_has_file_placeholder(row, section_type)
        prev = acc.get(ident, (False, False))
        acc[ident] = (prev[0] or has_file, prev[1] or has_placeholder)
    return acc


def _row_summary(
    row: Any,
    section_type: str,
    file_state: Optional[dict[Any, tuple[bool, bool]]] = None,
) -> dict[str, Any]:
    ident = _row_identity(row, section_type)
    has_file, has_placeholder = (file_state or {}).get(ident, _row_has_file_placeholder(row, section_type))
    if has_file and has_placeholder:
        state = "mixed"
    elif has_file:
        state = "file"
    elif has_placeholder:
        state = "placeholder"
    else:
        state = "none"
    return {
        "id": row.id,
        "title": row.title,
        "year": row.year,
        "tmdb_id": int(row.tmdbid if section_type == "movie" else (row.sonarr_tmdbid or 0)) or None,
        "tvdb_id": int(getattr(row, "tvdbid", 0) or 0) or None,
        "poster": effective_poster_url(row),
        "has_file": has_file,
        "has_placeholder": has_placeholder,
        "file_state": state,
        "in_libraries": [],
    }


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def _row_catalog_signature(row: Any, section_type: str) -> tuple[int | None, int | None]:
    if section_type == "movie":
        try:
            tmdb = int(row.tmdbid or 0) or None
        except (TypeError, ValueError):
            tmdb = None
        return (tmdb, None)
    try:
        tmdb = int(getattr(row, "sonarr_tmdbid", 0) or 0) or None
    except (TypeError, ValueError):
        tmdb = None
    try:
        tvdb = int(getattr(row, "tvdbid", 0) or 0) or None
    except (TypeError, ValueError):
        tvdb = None
    return (tmdb, tvdb)


def _definition_is_upcoming(definition: dict[str, Any]) -> bool:
    for src in definition.get("sources") or []:
        if not isinstance(src, dict):
            continue
        if str(src.get("type") or "") == "tmdb_upcoming":
            return True
        if str(src.get("type") or "") == "tmdb_discover" and (
            str(src.get("primary_release_date_gte") or "").strip()
            or str(src.get("first_air_date_gte") or "").strip()
        ):
            from datetime import date

            today = date.today().isoformat()
            if str(src.get("primary_release_date_gte") or "").strip() >= today:
                return True
            if str(src.get("first_air_date_gte") or "").strip() >= today:
                return True

    def walk(node: Any) -> bool:
        if isinstance(node, dict):
            op = str(node.get("op") or "").strip().lower()
            if str(node.get("field") or "") == "release_window" and op in ("upcoming", "not_yet_released"):
                return True
            for child in node.get("children") or []:
                if walk(child):
                    return True
            return False
        if isinstance(node, list):
            return any(walk(item) for item in node)
        return False

    return walk(definition.get("filters"))


def _needs_movie_release_enrichment(definition: dict[str, Any], section_type: str) -> bool:
    if section_type != "movie":
        return False
    basis = str(definition.get("release_basis") or "").strip().lower()
    if basis in MOVIE_RELEASE_BASES:
        return True

    def walk(node: Any) -> bool:
        if isinstance(node, dict):
            if str(node.get("field") or "") == "release_window":
                rule_basis = str(node.get("basis") or "").strip().lower()
                if rule_basis in MOVIE_RELEASE_BASES:
                    return True
            for child in node.get("children") or []:
                if walk(child):
                    return True
        elif isinstance(node, list):
            return any(walk(item) for item in node)
        return False

    return walk(definition.get("filters"))


def _maybe_enrich_movie_candidates(
    candidates: Optional[list[dict[str, Any]]],
    definition: dict[str, Any],
    section_type: str,
) -> Optional[list[dict[str, Any]]]:
    if candidates is None or not _needs_movie_release_enrichment(definition, section_type):
        return candidates
    from services import tmdb_client

    if not tmdb_client.tmdb_configured():
        return candidates
    return tmdb_client.enrich_movie_candidates_with_release_types(candidates)


def _candidate_unreleased(
    candidate: dict[str, Any],
    *,
    section_type: str = "movie",
    release_basis: Optional[str] = None,
) -> bool:
    from datetime import date

    basis = str(release_basis or "theater").strip().lower()
    if section_type == "movie" and basis in MOVIE_RELEASE_BASES:
        dt = _candidate_basis_release_dt(candidate, section_type, basis)
        if dt is None:
            return False
        return dt.date() > date.today()
    raw = str(candidate.get("date") or "").strip()
    if len(raw) < 10:
        return False
    try:
        return date(int(raw[:4]), int(raw[5:7]), int(raw[8:10])) > date.today()
    except (TypeError, ValueError):
        return False


def _evaluate(
    definition: dict[str, Any],
    section_id: int,
    section_type: str,
    *,
    resolve: bool,
    collection_key: str | None = None,
    auto_add: dict[str, Any] | None = None,
    missing_preview_detail: bool = False,
) -> dict[str, Any]:
    normalized = validate_definition(definition)
    media_type = _media_type_for_section(section_type)
    cap_split = bool(auto_add and collection_key)

    candidates = _gather_source_candidates(normalized["sources"], media_type)
    candidates = _maybe_enrich_movie_candidates(candidates, normalized, section_type)
    discover_mode = _is_discover_source_definition(normalized, candidates=candidates)
    id_sets = _catalog_id_filter(normalized["sources"], candidates)

    rows = _load_catalog_rows(section_type, id_sets)
    matched_count = len(_dedupe_rows(rows, section_type))
    file_state = _catalog_file_state(rows, section_type)
    missing_cap = MISSING_FROM_ARR_CAP if not cap_split else max(MISSING_FROM_ARR_CAP, 200)
    missing_items, missing_count, missing_prefilter, missing_gaps = _missing_from_arr_items(
        candidates,
        rows,
        section_type,
        filters=normalized["filters"],
        pins=normalized["pins"],
        genre_map=_tmdb_genre_map(media_type),
        sort=normalized["sort"],
        sort_provider=normalized.get("sort_provider"),
        release_basis=normalized.get("release_basis"),
        cap=missing_cap,
        preserve_source_order=discover_mode,
    )

    air_dates = (
        _load_air_date_lookup([int(r.id) for r in rows])
        if _definition_needs_air_dates(normalized, section_type)
        else None
    )

    # Filter before dedupe so instance-scoped rules (instance, quality_profile) can
    # match any instance row for a title; dedupe then keeps the first passing row.
    rows = _apply_filters(rows, normalized["filters"], section_type, air_dates)
    rows = _dedupe_rows(rows, section_type)
    filtered_count = len(rows)

    rows, pinned_out = _apply_exclude_pins(rows, normalized["pins"], section_type)
    rows = _merge_include_pins(rows, normalized["pins"], section_type)
    catalog_rows = rows

    owned_selected = None
    held_count = 0
    to_add_count = 0
    to_add_items: list[dict[str, Any]] = []
    missing_limit = int(auto_add.get("missing_limit") or 20) if cap_split else 0
    result_extra_preview: dict[str, Any] = {}

    to_add_keys: set[str] = set()
    if cap_split:
        from services.collections.auto_add import held_placeholders

        held_sigs = held_placeholders(collection_key=collection_key or "", media_type=media_type)
        include_library = bool(normalized.get("include_library", True))
        library_limit = normalized["limit"]
        list_cap = (
            min(int(library_limit), MAX_COLLECTION_ITEMS)
            if library_limit is not None
            else MAX_COLLECTION_ITEMS
        )
        held_cap = min(missing_limit, MAX_COLLECTION_ITEMS)

        if discover_mode and candidates is not None:
            rows, pinned_in = _rows_in_candidate_source_order(
                candidates,
                rows,
                section_type,
                list_cap,
                normalized["pins"],
            )
            held_count = sum(
                1 for row in rows if _row_catalog_signature(row, section_type) in held_sigs
            )
            owned_selected = len(rows) - held_count
        else:
            owned_rows = [r for r in rows if _row_catalog_signature(r, section_type) not in held_sigs]
            held_rows = [r for r in rows if _row_catalog_signature(r, section_type) in held_sigs]
            if not include_library:
                library_cap = 0
            elif library_limit is None:
                library_cap = MAX_COLLECTION_ITEMS
            else:
                library_cap = min(int(library_limit), MAX_COLLECTION_ITEMS)

            cand_idx = _candidate_index(candidates)
            cand_rank = _candidate_source_rank(candidates)
            owned_rows = _sort_rows(
                owned_rows,
                normalized["sort"],
                section_type,
                cand_idx,
                air_dates,
                normalized.get("sort_provider"),
                normalized.get("release_basis"),
                cand_rank,
            )
            held_rows = _sort_rows(
                held_rows,
                normalized["sort"],
                section_type,
                cand_idx,
                air_dates,
                normalized.get("sort_provider"),
                normalized.get("release_basis"),
                cand_rank,
            )
            owned_rows, pinned_in_owned = _apply_limit_with_pins(
                owned_rows, normalized["pins"], section_type, library_cap
            )
            held_rows, pinned_in_held = _apply_limit_with_pins(
                held_rows, normalized["pins"], section_type, held_cap
            )
            pinned_in = pinned_in_owned + pinned_in_held
            held_count = len(held_rows)
            owned_selected = len(owned_rows)
            rows = _sort_rows(
                owned_rows + held_rows,
                normalized["sort"],
                section_type,
                cand_idx,
                air_dates,
                normalized.get("sort_provider"),
                normalized.get("release_basis"),
                cand_rank,
            )

        upcoming = _definition_is_upcoming(normalized)
        eligible_missing = [
            it
            for it in missing_items
            if upcoming
            or not _candidate_unreleased(
                it,
                section_type=section_type,
                release_basis=normalized.get("release_basis"),
            )
        ]
        add_budget = max(0, missing_limit - held_count)
        to_add_items = eligible_missing[:add_budget]
        to_add_count = len(to_add_items)
        to_add_keys = {
            key
            for it in to_add_items
            if (key := _missing_identity_key(it))
        }
        if missing_preview_detail and discover_mode and candidates is not None:
            lineup = _build_source_lineup(
                candidates,
                catalog_rows,
                section_type,
                limit=normalized["limit"],
                file_state=file_state,
                to_add_keys=to_add_keys,
            )
            result_extra_preview = {
                "source_lineup": lineup,
                "source_lineup_count": len(lineup),
            }
        elif missing_preview_detail:
            preview_rows: list[dict[str, Any]] = []
            preview_source = eligible_missing[:missing_cap]
            cand_idx = _candidate_index(candidates)
            cand_rank = _candidate_source_rank(candidates)
            landing = _landing_indexes(
                rows,
                preview_source,
                normalized["sort"],
                section_type,
                cand_idx,
                cand_rank,
                air_dates,
                normalized.get("sort_provider"),
                normalized.get("release_basis"),
            )
            for it, slot in zip(preview_source, landing):
                row = dict(it)
                key = _missing_identity_key(it)
                row["would_auto_add"] = bool(key and key in to_add_keys)
                row["landing_index"] = slot
                preview_rows.append(row)
            result_extra_preview = {
                "missing_from_arr_preview": preview_rows,
                "missing_from_arr_preview_count": len(preview_rows),
            }
        missing_items = to_add_items
        missing_count = to_add_count
    else:
        cand_rank = _candidate_source_rank(candidates)
        rows = _sort_rows(
            rows,
            normalized["sort"],
            section_type,
            _candidate_index(candidates),
            air_dates,
            normalized.get("sort_provider"),
            normalized.get("release_basis"),
            cand_rank,
        )
        include_library = bool(normalized.get("include_library", True))
        if discover_mode and candidates is not None:
            rows, pinned_in = _rows_in_candidate_source_order(
                candidates,
                rows,
                section_type,
                normalized["limit"],
                normalized["pins"],
            )
        elif not include_library:
            rows, pinned_in = [], 0
        else:
            explicit_limit = normalized["limit"]
            if explicit_limit is None:
                rows, pinned_in = rows, 0
                if normalized["pins"].get("include"):
                    include_ids = _pin_id_sets(normalized["pins"]["include"])
                    pinned_in = sum(1 for row in rows if _row_matches_ids(row, section_type, include_ids))
            else:
                limit = min(int(explicit_limit), MAX_COLLECTION_ITEMS)
                rows, pinned_in = _apply_limit_with_pins(rows, normalized["pins"], section_type, limit)

    # Pooled titles from all sources before Refine: catalog matches + external titles not in catalog.
    if candidates is None:
        source_pool = matched_count
    else:
        source_pool = matched_count + int(missing_prefilter or 0)

    result: dict[str, Any] = {
        "tmdb_candidates": len(candidates) if candidates is not None else None,
        "source_pool": source_pool,
        "matched_in_catalog": matched_count,
        "after_filters": filtered_count,
        "pinned_in": pinned_in,
        "pinned_out": pinned_out,
        "selected": len(rows),
        "rows": rows,
        "resolved_items": None,
        "in_target_library": None,
        "unresolved": None,
        "plex_error": None,
        "missing_from_arr": missing_items,
        "missing_from_arr_count": missing_count,
        "missing_from_arr_prefilter_count": missing_prefilter,
        "missing_from_arr_filter_gaps": missing_gaps,
        "file_state": file_state,
        "owned_selected": owned_selected,
        "held_count": held_count if cap_split else 0,
        "to_add_count": to_add_count,
        "missing_limit": missing_limit if cap_split else None,
        **result_extra_preview,
    }
    if discover_mode and candidates is not None and "source_lineup" not in result:
        preview_keys = to_add_keys if cap_split else set(_missing_identity_keys(missing_items))
        result["source_lineup"] = _build_source_lineup(
            candidates,
            catalog_rows,
            section_type,
            limit=normalized["limit"],
            file_state=file_state,
            to_add_keys=preview_keys,
        )
        result["source_lineup_count"] = len(result["source_lineup"])

    if resolve:
        try:
            resolved_items, missing = plex_collections.resolve_items_in_section(
                section_id, section_type, _provider_key_groups(rows, section_type)
            )
            result["resolved_items"] = resolved_items
            result["in_target_library"] = len(resolved_items)
            result["unresolved"] = len(missing)
        except plex_collections.PlexCollectionsError as exc:
            result["plex_error"] = str(exc)

    return result


def recipe_section_ids(recipe: Any, extra_ids: Any = None) -> list[int]:
    """Ordered unique Plex section ids for a recipe (primary first)."""
    ids: list[int] = []
    raw = extra_ids if extra_ids is not None else getattr(recipe, "plex_section_ids", None)
    if isinstance(raw, list):
        for value in raw:
            try:
                sid = int(value)
            except (TypeError, ValueError):
                continue
            if sid >= 1 and sid not in ids:
                ids.append(sid)
    try:
        primary = int(getattr(recipe, "plex_section_id"))
    except (TypeError, ValueError, AttributeError):
        primary = 0
    if primary >= 1 and primary not in ids:
        ids.insert(0, primary)
    elif primary >= 1 and ids and ids[0] != primary:
        ids = [primary] + [sid for sid in ids if sid != primary]
    return ids


def normalize_section_ids(section_id: int, extra_ids: Any = None) -> list[int]:
    class _Shim:
        plex_section_id = section_id
        plex_section_ids = extra_ids

    ids = recipe_section_ids(_Shim())
    if not ids:
        raise RecipeValidationError("at least one Plex library is required")
    return ids


def preview_definition(
    definition: dict[str, Any],
    section_id: int,
    section_type: str,
    *,
    sample_size: int = PREVIEW_SAMPLE_SIZE,
    extra_section_ids: Any = None,
) -> dict[str, Any]:
    """Evaluate a definition without writing to Plex. Returns staged counts + sample items."""
    normalized = validate_definition(definition)
    if sets_mod.is_collection_set_definition(normalized):
        return preview_collection_set_definition(
            normalized,
            section_id,
            section_type,
            sample_size=sample_size,
            extra_section_ids=extra_section_ids,
        )
    section_ids = normalize_section_ids(section_id, extra_section_ids)
    media_type = _media_type_for_section(section_type)
    preview_candidates = _gather_source_candidates(normalized["sources"], media_type)
    discover_preview = _is_discover_source_definition(normalized, candidates=preview_candidates)
    auto_add_effective = _effective_auto_add(normalized, section_type)
    preview_key = "preview:single" if auto_add_effective else None
    primary = _evaluate(
        normalized,
        section_ids[0],
        section_type,
        resolve=True,
        collection_key=preview_key,
        auto_add=auto_add_effective,
        missing_preview_detail=bool(auto_add_effective) or discover_preview,
    )
    sample_rows = primary["rows"][:sample_size]
    file_state = primary.get("file_state") or {}
    sample = [_row_summary(row, section_type, file_state) for row in sample_rows]
    libraries: list[dict[str, Any]] = []
    plex_errors: list[str] = []
    key_groups = _provider_key_groups(sample_rows, section_type)
    for sid in section_ids:
        outcome = (
            primary
            if sid == section_ids[0]
            else _evaluate(
                normalized,
                sid,
                section_type,
                resolve=True,
                collection_key=preview_key,
                auto_add=auto_add_effective,
                missing_preview_detail=False,
            )
        )
        libraries.append(
            {
                "plex_section_id": sid,
                "in_target_library": outcome["in_target_library"],
                "unresolved": outcome["unresolved"],
                "plex_error": outcome["plex_error"],
            }
        )
        if outcome["plex_error"]:
            plex_errors.append(str(outcome["plex_error"]))
        try:
            mask = plex_collections.membership_mask(sid, section_type, key_groups)
        except plex_collections.PlexCollectionsError:
            mask = [False] * len(sample)
        for index, present in enumerate(mask):
            if present and index < len(sample):
                sample[index]["in_libraries"].append(sid)
    in_library_total = sum(int(lib["in_target_library"] or 0) for lib in libraries)
    unresolved_total = sum(int(lib["unresolved"] or 0) for lib in libraries)
    return {
        "tmdb_candidates": primary["tmdb_candidates"],
        "source_pool": primary.get("source_pool"),
        "matched_in_catalog": primary["matched_in_catalog"],
        "after_filters": primary["after_filters"],
        "pinned_in": primary["pinned_in"],
        "pinned_out": primary["pinned_out"],
        "selected": primary["selected"],
        "in_target_library": in_library_total if len(section_ids) == 1 else in_library_total,
        "unresolved": unresolved_total if any(lib["unresolved"] is not None for lib in libraries) else None,
        "plex_error": plex_errors[0] if plex_errors else None,
        "libraries": libraries,
        "sample": sample,
        "missing_from_arr": primary.get("missing_from_arr") or [],
        "missing_from_arr_count": int(primary.get("missing_from_arr_count") or 0),
        "missing_from_arr_prefilter_count": int(primary.get("missing_from_arr_prefilter_count") or 0),
        "missing_from_arr_filter_gaps": primary.get("missing_from_arr_filter_gaps") or [],
        "owned_selected": primary.get("owned_selected"),
        "held_count": primary.get("held_count"),
        "to_add_count": primary.get("to_add_count"),
        "would_add_total": int(primary.get("to_add_count") or 0),
        "missing_from_arr_preview": primary.get("missing_from_arr_preview") or [],
        "missing_from_arr_preview_count": int(primary.get("missing_from_arr_preview_count") or 0),
        "source_lineup": primary.get("source_lineup") or [],
        "source_lineup_count": int(primary.get("source_lineup_count") or 0),
    }


def _item_id_sets(item: dict[str, Any]) -> dict[str, set]:
    return {
        "tmdb": {int(item["tmdb_id"])} if item.get("tmdb_id") else set(),
        "imdb": {str(item["imdb_id"])} if item.get("imdb_id") else set(),
        "tvdb": {int(item["tvdb_id"])} if item.get("tvdb_id") else set(),
    }


def _candidate_matches_ids(candidate: dict[str, Any], target: dict[str, set]) -> bool:
    if candidate.get("tmdb_id") and int(candidate["tmdb_id"]) in target["tmdb"]:
        return True
    if candidate.get("imdb_id") and str(candidate["imdb_id"]) in target["imdb"]:
        return True
    if candidate.get("tvdb_id") and int(candidate["tvdb_id"]) in target["tvdb"]:
        return True
    return False


def _verdict_tree(
    row: Any,
    node: dict[str, Any],
    section_type: str,
    air_dates: Optional[dict[int, dict[str, Optional[datetime]]]],
) -> dict[str, Any]:
    """Mirror the filter tree with a pass/fail verdict on every node for one row."""
    if "field" in node:
        passed = _passes_filter(row, node, section_type, air_dates)
        return {
            "kind": "rule",
            "field": node.get("field"),
            "op": node.get("op"),
            "value": node.get("value"),
            "value_to": node.get("value_to"),
            "values": node.get("values"),
            "basis": node.get("basis"),
            "provider": node.get("provider"),
            "min_votes": node.get("min_votes"),
            "status": "pass" if passed else "fail",
        }
    children = [_verdict_tree(row, child, section_type, air_dates) for child in (node.get("children") or [])]
    if not children:
        passed = True
    elif node.get("op") == "or":
        passed = any(child["status"] == "pass" for child in children)
    else:
        passed = all(child["status"] == "pass" for child in children)
    return {"kind": "group", "op": node.get("op"), "status": "pass" if passed else "fail", "children": children}


def _count_passing_rules(verdict: dict[str, Any]) -> int:
    if verdict["kind"] == "rule":
        return 1 if verdict["status"] == "pass" else 0
    return sum(_count_passing_rules(child) for child in verdict["children"])


def _mark_verdict_skipped(verdict: dict[str, Any]) -> None:
    verdict["status"] = "skip"
    for child in verdict.get("children") or []:
        _mark_verdict_skipped(child)


def _neutralize_verdicts(verdict: dict[str, Any]) -> None:
    """Grey out branches that didn't matter: failing children of a passing OR group."""
    if verdict["kind"] != "group":
        return
    if verdict["op"] == "or" and verdict["status"] == "pass":
        for child in verdict["children"]:
            if child["status"] == "fail":
                _mark_verdict_skipped(child)
            else:
                _neutralize_verdicts(child)
        return
    for child in verdict["children"]:
        _neutralize_verdicts(child)


def explain_definition_item(
    definition: dict[str, Any],
    section_id: int,
    section_type: str,
    item: dict[str, Any],
) -> dict[str, Any]:
    """Trace one title through the pipeline and report a per-stage pass/fail verdict.

    Stage statuses: "pass" | "fail" | "skip" (not reached after an earlier failure).
    """
    normalized = validate_definition(definition)
    media_type = _media_type_for_section(section_type)
    target = _item_id_sets(item)
    if not (target["tmdb"] or target["imdb"] or target["tvdb"]):
        raise RecipeValidationError("explain item needs a tmdb/tvdb/imdb id")

    pins = normalized["pins"]
    pinned_include = any(_candidate_matches_ids(p, target) for p in pins.get("include") or [])
    pinned_exclude = any(_candidate_matches_ids(p, target) for p in pins.get("exclude") or [])
    # Mirrors engine order: excludes drop rows, then include-merge re-adds them.
    effective_exclude = pinned_exclude and not pinned_include

    stages: list[dict[str, Any]] = []
    failed = False

    # --- Stage 1: sources -------------------------------------------------
    source_checks: list[dict[str, Any]] = []
    any_source_hit = False
    for source in normalized["sources"]:
        source_type = str(source.get("type"))
        check: dict[str, Any] = {"type": source_type, "list_ref": source.get("list_ref") or source.get("list_id")}
        if source_type == "catalog":
            check["status"] = "pass"
            check["detail"] = "Catalog pool includes every tracked title"
            any_source_hit = True
        else:
            try:
                items = _fetch_source_items(source, media_type)
                hit = any(_candidate_matches_ids(c, target) for c in items)
                check["status"] = "pass" if hit else "fail"
                if hit:
                    any_source_hit = True
            except (tmdb_client.TmdbError, list_sources.ListSourceError) as exc:
                check["status"] = "fail"
                check["detail"] = str(exc)
        source_checks.append(check)
    sources_status = "pass" if any_source_hit else "fail"
    sources_detail = None
    if not any_source_hit and pinned_include:
        sources_status = "pass"
        sources_detail = "Not produced by any source — bypassed by include pin"
    if sources_status == "fail":
        failed = True
    stages.append({"key": "sources", "status": sources_status, "detail": sources_detail, "checks": source_checks})

    # --- Stage 2: catalog match -------------------------------------------
    item_rows: list[Any] = []
    if failed:
        stages.append({"key": "catalog", "status": "skip", "detail": None, "checks": []})
    else:
        item_rows = _load_catalog_rows(section_type, target)
        status = "pass" if item_rows else "fail"
        if not item_rows:
            failed = True
        stages.append(
            {
                "key": "catalog",
                "status": status,
                "detail": None if item_rows else "Not tracked by any Radarr/Sonarr instance",
                "checks": [],
            }
        )

    # --- Stage 3: filters ---------------------------------------------------
    if failed:
        stages.append({"key": "filters", "status": "skip", "detail": None, "checks": []})
    else:
        tree = _filters_tree(normalized["filters"])
        item_air_dates = (
            _load_air_date_lookup([int(r.id) for r in item_rows])
            if _definition_needs_air_dates(normalized, section_type)
            else None
        )
        # A title passes when any single instance row satisfies the tree; report the
        # verdict tree from the row that does best (overall pass first, then most
        # individual rules passed).
        best_verdict: Optional[dict[str, Any]] = None
        best_pass = False
        best_key = (-1, -1)
        for row in item_rows:
            verdict = _verdict_tree(row, tree, section_type, item_air_dates) if tree else None
            row_pass = verdict is None or verdict["status"] == "pass"
            count = _count_passing_rules(verdict) if verdict else 0
            key = (1 if row_pass else 0, count)
            if key > best_key:
                best_key = key
                best_verdict = verdict
                best_pass = row_pass
        filters_pass = bool(item_rows) and best_pass
        if best_verdict is not None:
            _neutralize_verdicts(best_verdict)

        status = "pass" if filters_pass else "fail"
        detail = None
        if not filters_pass and pinned_include:
            status = "pass"
            detail = "Filter failures bypassed by include pin"
        if status == "fail":
            failed = True
        stages.append(
            {
                "key": "filters",
                "status": status,
                "detail": detail,
                "checks": [],
                "tree": best_verdict,
            }
        )

    # --- Stage 4: pins -------------------------------------------------------
    if failed:
        stages.append({"key": "pins", "status": "skip", "detail": None, "checks": []})
    elif effective_exclude:
        failed = True
        stages.append({"key": "pins", "status": "fail", "detail": "Excluded by pin", "checks": []})
    elif pinned_include:
        stages.append({"key": "pins", "status": "pass", "detail": "Force-included by pin", "checks": []})
    else:
        stages.append({"key": "pins", "status": "pass", "detail": "No pins affect this title", "checks": []})

    # --- Stage 5: sort + limit ------------------------------------------------
    if failed:
        stages.append({"key": "limit", "status": "skip", "detail": None, "checks": []})
        in_selection = False
    else:
        candidates = _gather_source_candidates(normalized["sources"], media_type)
        id_sets = _catalog_id_filter(normalized["sources"], candidates)
        rows = _load_catalog_rows(section_type, id_sets)
        full_air_dates = (
            _load_air_date_lookup([int(r.id) for r in rows])
            if _definition_needs_air_dates(normalized, section_type)
            else None
        )
        rows = _apply_filters(rows, normalized["filters"], section_type, full_air_dates)
        rows = _dedupe_rows(rows, section_type)
        rows, _ = _apply_exclude_pins(rows, pins, section_type)
        rows = _merge_include_pins(rows, pins, section_type)
        rows = _sort_rows(
            rows,
            normalized["sort"],
            section_type,
            _candidate_index(candidates),
            full_air_dates,
            normalized.get("sort_provider"),
            normalized.get("release_basis"),
            _candidate_source_rank(candidates),
        )
        limit = normalized["limit"] or MAX_COLLECTION_ITEMS
        selected, _ = _apply_limit_with_pins(rows, pins, section_type, limit)

        rank = next(
            (i + 1 for i, row in enumerate(rows) if _row_matches_ids(row, section_type, target)),
            None,
        )
        in_selection = any(_row_matches_ids(row, section_type, target) for row in selected)
        if in_selection:
            detail = f"Ranked {rank} of {len(rows)} (limit {limit})" if rank else None
            stages.append({"key": "limit", "status": "pass", "detail": detail, "checks": []})
        else:
            failed = True
            detail = (
                f"Cut by the item limit — ranked {rank} of {len(rows)} (limit {limit})"
                if rank
                else "Not present in the evaluated selection"
            )
            stages.append({"key": "limit", "status": "fail", "detail": detail, "checks": []})

    # --- Stage 6: target library ------------------------------------------------
    if failed:
        stages.append({"key": "library", "status": "skip", "detail": None, "checks": []})
        resolved_ok = False
    else:
        keys = [f"tmdb:{i}" for i in target["tmdb"]] + [f"tvdb:{i}" for i in target["tvdb"]]
        try:
            resolved, _missing = plex_collections.resolve_items_in_section(section_id, section_type, [keys])
            resolved_ok = bool(resolved)
        except plex_collections.PlexCollectionsError as exc:
            stages.append({"key": "library", "status": "fail", "detail": str(exc), "checks": []})
            return {"in_collection": False, "stages": stages}
        if resolved_ok:
            stages.append({"key": "library", "status": "pass", "detail": None, "checks": []})
        else:
            stages.append(
                {
                    "key": "library",
                    "status": "fail",
                    "detail": "Not present in the target Plex library",
                    "checks": [],
                }
            )

    return {"in_collection": bool(in_selection and resolved_ok), "stages": stages}




def preview_collection_set_definition(
    definition: dict[str, Any],
    section_id: int,
    section_type: str,
    *,
    sample_size: int = PREVIEW_SAMPLE_SIZE,
    extra_section_ids: Any = None,
) -> dict[str, Any]:
    """Preview a Collection Set across all selected Plex libraries.

    Per child collection we count catalog matches that resolve in each library,
    plus a deduped unique count (present in ≥1 selected library).
    """
    normalized = validate_definition(definition)
    set_cfg = normalized["collection_set"]
    set_cfg = sets_mod.validate_collection_set_block(set_cfg, section_type=section_type)
    section_ids = normalize_section_ids(section_id, extra_section_ids)
    auto_add = normalized.get("auto_add")
    auto_add_effective = _effective_auto_add(normalized, section_type)
    children = sets_mod.expand_collection_set(set_cfg, section_type, auto_add=auto_add)
    min_items = int(set_cfg.get("min_items") or 0)

    collections: list[dict[str, Any]] = []
    catalog_total = 0
    unique_total = 0
    would_add_total = 0
    per_library_totals: dict[int, int] = {sid: 0 for sid in section_ids}
    plex_error: str | None = None
    sample: list[dict[str, Any]] = []

    for child in children:
        # Catalog selection is library-agnostic; membership is checked per section.
        child_def = child["definition"]
        child_media = _media_type_for_section(section_type)
        child_candidates = _gather_source_candidates(child_def.get("sources") or [], child_media)
        child_discover = _is_discover_source_definition(child_def, candidates=child_candidates)
        child_preview_key = f"preview:{child['title']}" if auto_add_effective else None
        outcome = _evaluate(
            child_def,
            section_ids[0],
            section_type,
            resolve=False,
            collection_key=child_preview_key,
            auto_add=auto_add_effective,
            missing_preview_detail=bool(auto_add_effective) or child_discover,
        )
        rows = outcome.get("rows") or []
        catalog_count = int(outcome["selected"] or 0)
        key_groups = _provider_key_groups(rows, section_type)
        present_any = [False] * len(key_groups)
        by_library: dict[str, int] = {}

        for sid in section_ids:
            try:
                mask = plex_collections.membership_mask(sid, section_type, key_groups)
            except plex_collections.PlexCollectionsError as exc:
                if not plex_error:
                    plex_error = str(exc)
                mask = [False] * len(key_groups)
            lib_count = sum(1 for hit in mask if hit)
            by_library[str(sid)] = lib_count
            per_library_totals[sid] = per_library_totals.get(sid, 0) + lib_count
            for index, hit in enumerate(mask):
                if hit:
                    present_any[index] = True

        unique_count = sum(1 for hit in present_any if hit)
        below_min = unique_count < min_items
        would_add = int(outcome.get("to_add_count") or 0)

        file_state = outcome.get("file_state") or {}
        catalog_placeholder_count = sum(
            1
            for row in rows
            if _row_summary(row, section_type, file_state).get("file_state") in ("placeholder", "mixed")
        )
        held_reported = int(outcome.get("held_count") or 0)
        if not held_reported:
            held_reported = catalog_placeholder_count

        if not below_min:
            catalog_total += catalog_count
            unique_total += unique_count
            would_add_total += would_add

        collections.append(
            {
                "value": child["value_label"],
                "title": child["title"],
                "source": child.get("source") or "library",
                "selected": unique_count,
                "owned_selected": outcome.get("owned_selected"),
                "held_count": held_reported,
                "would_add": would_add,
                "matched_in_catalog": outcome["matched_in_catalog"],
                "after_filters": outcome["after_filters"],
                "in_target_library": unique_count,
                "by_library": by_library,
                "definition": child.get("definition"),
                "skipped": "below_min" if below_min else None,
                "min_items": min_items,
            }
        )
        if not below_min and len(sample) < sample_size and rows:
            file_state = outcome.get("file_state") or {}
            for row_index, row in enumerate(rows):
                if len(sample) >= sample_size:
                    break
                if row_index < len(present_any) and not present_any[row_index]:
                    continue
                summary = _row_summary(row, section_type, file_state)
                summary["set_value"] = child["value_label"]
                summary["set_title"] = child["title"]
                sample.append(summary)

    libraries_payload = [
        {
            "plex_section_id": sid,
            "in_target_library": per_library_totals.get(sid, 0),
            "unresolved": None,
            "plex_error": None,
        }
        for sid in section_ids
    ]
    return {
        "mode": "collection_set",
        "set_category": set_cfg["category"],
        "set_dimension": set_cfg["category"],  # legacy alias
        "set_collections": collections,
        "set_collection_count": sum(1 for c in collections if not c.get("skipped")),
        "set_collection_count_total": len(collections),
        "tmdb_candidates": None,
        "source_pool": catalog_total,
        "matched_in_catalog": catalog_total,
        "after_filters": catalog_total,
        "pinned_in": 0,
        "pinned_out": 0,
        "selected": unique_total,
        "in_target_library": unique_total,
        "unresolved": None,
        "plex_error": plex_error,
        "libraries": libraries_payload,
        "sample": sample,
        "missing_from_arr": [],
        "missing_from_arr_count": 0,
        "missing_from_arr_prefilter_count": 0,
        "missing_from_arr_filter_gaps": [],
        "would_add_total": would_add_total,
    }


def run_collection_set_recipe(
    recipe_id: int,
    *,
    definition: dict[str, Any],
    section_ids: list[int],
    section_type: str,
    recipe_name: str,
    previous_summary: Optional[dict[str, Any]],
    plex_collection_keys: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Fan out one Collection Set into N Plex collections and sync each."""
    normalized = validate_definition(definition)
    set_cfg = sets_mod.validate_collection_set_block(
        normalized["collection_set"], section_type=section_type
    )
    auto_add_cfg = normalized.get("auto_add")
    children = sets_mod.expand_collection_set(set_cfg, section_type, auto_add=auto_add_cfg)
    min_items = int(set_cfg.get("min_items") or 0)

    active_titles_by_section: dict[str, list[str]] = {str(sid): [] for sid in section_ids}
    keys_map: dict[str, Any] = dict(plex_collection_keys or {})
    collection_rows: list[dict[str, Any]] = []
    synced_added = 0
    synced_removed = 0
    synced_total = 0
    created_any = False
    selected_total = 0
    in_library_total = 0
    unresolved_total = 0
    removed_titles: list[str] = []
    missing_aggregate: list[dict[str, Any]] = []
    missing_seen: set[str] = set()
    auto_add_effective = _effective_auto_add(normalized, section_type)
    auto_add_runs: list[dict[str, Any]] = []

    evaluated: list[dict[str, Any]] = []
    for child in children:
        child_key = f"{recipe_id}:{child['title']}" if auto_add_effective else None
        base = _evaluate(
            child["definition"],
            section_ids[0],
            section_type,
            resolve=False,
            collection_key=child_key,
            auto_add=auto_add_effective,
        )
        if int(base["selected"] or 0) < min_items:
            continue
        evaluated.append(child)

    for sid in section_ids:
        previous = set(sets_mod.previous_managed_titles(set_cfg, previous_summary, sid))
        current_titles: set[str] = set()
        for child in evaluated:
            title = child["title"]
            value_label = str(child.get("value_label") or child.get("value") or "")
            current_titles.add(title)
            child_key = f"{recipe_id}:{title}" if auto_add_effective else None
            outcome = _evaluate(
                child["definition"],
                sid,
                section_type,
                resolve=True,
                collection_key=child_key,
                auto_add=auto_add_effective,
            )
            if outcome["plex_error"]:
                raise plex_collections.PlexCollectionsError(outcome["plex_error"])
            known_key = plex_collections.lookup_stored_key(keys_map, sid, title)
            adopt = bool(normalized.get("adopt_existing"))
            sync_stats = plex_collections.sync_collection(
                sid,
                section_type,
                title,
                outcome["resolved_items"] or [],
                recipe_id=recipe_id,
                set_value=value_label,
                known_rating_key=known_key,
                adopt_unlabeled=adopt,
                visible_on=normalized.get("visible_on"),
            )
            keys_map = plex_collections.set_stored_key(
                keys_map, sid, title, sync_stats.get("rating_key")
            )
            if sid == section_ids[0]:
                selected_total += int(outcome["selected"] or 0)
                for item in outcome.get("missing_from_arr") or []:
                    if not isinstance(item, dict):
                        continue
                    mkey = _missing_identity_key(item)
                    if mkey and mkey in missing_seen:
                        continue
                    if mkey:
                        missing_seen.add(mkey)
                    missing_aggregate.append(item)
                if auto_add_effective and child_key and (outcome.get("missing_from_arr") or []):
                    from services.collections.auto_add import run_recipe_auto_add, touch_ledger_seen

                    media_type = "movie" if section_type == "movie" else "show"
                    to_add = outcome.get("missing_from_arr") or []
                    touch_ledger_seen(
                        recipe_id=recipe_id,
                        media_type=media_type,
                        missing_items=to_add,
                        collection_key=child_key,
                    )
                    auto_add_runs.append(
                        run_recipe_auto_add(
                            recipe_id=recipe_id,
                            section_type=section_type,
                            auto_add=auto_add_effective,
                            missing_items=to_add,
                            collection_key=child_key,
                        )
                    )
            in_library_total += int(outcome["in_target_library"] or 0)
            unresolved_total += int(outcome["unresolved"] or 0)
            synced_added += int(sync_stats.get("added") or 0)
            synced_removed += int(sync_stats.get("removed") or 0)
            synced_total += int(sync_stats.get("total") or 0)
            created_any = created_any or bool(sync_stats.get("created"))
            collection_rows.append(
                {
                    "value": child["value_label"],
                    "title": title,
                    "plex_section_id": sid,
                    "selected": outcome["selected"],
                    "in_target_library": outcome["in_target_library"],
                    "unresolved": outcome["unresolved"],
                    "synced": sync_stats,
                }
            )
        stale = previous - current_titles
        for stale_title in sorted(stale):
            known_key = plex_collections.lookup_stored_key(keys_map, sid, stale_title)
            plex_collections.delete_collection(
                sid,
                section_type,
                stale_title,
                recipe_id=recipe_id,
                known_rating_key=known_key,
            )
            keys_map = plex_collections.set_stored_key(keys_map, sid, stale_title, None)
            removed_titles.append(stale_title)
        active_titles_by_section[str(sid)] = sorted(current_titles)

    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is not None:
            stored = dict(recipe.definition or {})
            stored_set = dict(stored.get("collection_set") or {})
            stored_set.pop("dimension", None)
            stored_set.pop("facet", None)
            stored_set.update(
                {
                    "category": set_cfg["category"],
                    "selection_mode": set_cfg["selection_mode"],
                    "values": set_cfg.get("values") or [],
                    "title_pattern": set_cfg.get("title_pattern"),
                    "sort": set_cfg.get("sort"),
                    "include_library": set_cfg.get("include_library", True),
                    "limit": set_cfg.get("limit"),
                    "min_items": set_cfg.get("min_items"),
                    "instance_key": set_cfg.get("instance_key"),
                    "release_basis": set_cfg.get("release_basis"),
                    "managed_by_section": active_titles_by_section,
                }
            )
            stored["mode"] = "collection_set"
            stored["collection_set"] = stored_set
            stored["sources"] = [{"type": "catalog"}]
            aa = definition.get("auto_add")
            if isinstance(aa, dict):
                stored["auto_add"] = aa
            recipe.definition = stored
            recipe.plex_collection_keys = keys_map
            session.commit()

    summary = {
        "status": "ok",
        "mode": "collection_set",
        "tmdb_candidates": None,
        "source_pool": selected_total,
        "matched_in_catalog": selected_total,
        "after_filters": selected_total,
        "pinned_in": 0,
        "pinned_out": 0,
        "selected": selected_total,
        "in_target_library": in_library_total,
        "unresolved": unresolved_total,
        "missing_from_arr_count": len(missing_aggregate),
        "missing_from_arr": missing_aggregate,
        "missing_from_arr_new": _new_missing_count(_missing_identity_keys(missing_aggregate), previous_summary),
        "missing_from_arr_keys": _missing_identity_keys(missing_aggregate),
        "synced": {
            "added": synced_added,
            "removed": synced_removed,
            "total": synced_total,
            "created": created_any,
        },
        "collection_set": {
            "category": set_cfg["category"],
            "collection_count": len(evaluated),
            "collections": collection_rows,
            "managed_titles": active_titles_by_section,
            "removed_titles": removed_titles,
        },
        "auto_add": auto_add_runs if auto_add_runs else None,
    }
    logger.info(
        f"Collections: set {recipe_name!r} synced "
        f"(category={set_cfg['category']}, collections={len(evaluated)}, "
        f"libraries={len(section_ids)}, selected={selected_total}, "
        f"added={synced_added}, removed={synced_removed}, stale_deleted={len(removed_titles)})",
        extra={"emoji_type": "info"},
    )
    return summary


def run_recipe(recipe_id: int) -> dict[str, Any]:
    """Execute one recipe end-to-end and persist its run summary."""
    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is None:
            raise RecipeValidationError(f"collection recipe {recipe_id} not found")
        definition = dict(recipe.definition or {})
        section_ids = recipe_section_ids(recipe)
        section_type = str(recipe.plex_section_type)
        collection_title = str(recipe.collection_title)
        recipe_name = str(recipe.name)
        previous_summary = recipe.last_run_summary if isinstance(recipe.last_run_summary, dict) else None
        keys_map: dict[str, Any] = (
            dict(recipe.plex_collection_keys)
            if isinstance(recipe.plex_collection_keys, dict)
            else {}
        )
        active_window = recipe.active_window if isinstance(recipe.active_window, dict) else None

    if not window_is_active(active_window):
        return _apply_inactive_window(recipe_id)

    summary: dict[str, Any]
    try:
        if not section_ids:
            raise RecipeValidationError("recipe has no Plex libraries")
        if sets_mod.is_collection_set_definition(definition):
            summary = run_collection_set_recipe(
                recipe_id,
                definition=definition,
                section_ids=section_ids,
                section_type=section_type,
                recipe_name=recipe_name,
                previous_summary=previous_summary,
                plex_collection_keys=keys_map,
            )
        else:
            auto_add_cfg = _effective_auto_add(definition, section_type)
            coll_key = str(recipe_id) if auto_add_cfg else None
            primary = _evaluate(
                definition,
                section_ids[0],
                section_type,
                resolve=True,
                collection_key=coll_key,
                auto_add=auto_add_cfg,
            )
            libraries: list[dict[str, Any]] = []
            synced_added = 0
            synced_removed = 0
            synced_total = 0
            created_any = False
            in_library_total = 0
            unresolved_total = 0
            for sid in section_ids:
                outcome = (
                    primary
                    if sid == section_ids[0]
                    else _evaluate(
                        definition,
                        sid,
                        section_type,
                        resolve=True,
                        collection_key=coll_key,
                        auto_add=auto_add_cfg,
                    )
                )
                if outcome["plex_error"]:
                    raise plex_collections.PlexCollectionsError(outcome["plex_error"])
                known_key = plex_collections.lookup_stored_key(keys_map, sid, collection_title)
                adopt = bool(definition.get("adopt_existing"))
                sync_stats = plex_collections.sync_collection(
                    sid,
                    section_type,
                    collection_title,
                    outcome["resolved_items"] or [],
                    recipe_id=recipe_id,
                    known_rating_key=known_key,
                    adopt_unlabeled=adopt,
                    visible_on=definition.get("visible_on"),
                )
                keys_map = plex_collections.set_stored_key(
                    keys_map, sid, collection_title, sync_stats.get("rating_key")
                )
                libraries.append(
                    {
                        "plex_section_id": sid,
                        "in_target_library": outcome["in_target_library"],
                        "unresolved": outcome["unresolved"],
                        "synced": sync_stats,
                    }
                )
                in_library_total += int(outcome["in_target_library"] or 0)
                unresolved_total += int(outcome["unresolved"] or 0)
                synced_added += int(sync_stats.get("added") or 0)
                synced_removed += int(sync_stats.get("removed") or 0)
                synced_total += int(sync_stats.get("total") or 0)
                created_any = created_any or bool(sync_stats.get("created"))
            missing_items = primary.get("missing_from_arr") or []
            missing_keys = _missing_identity_keys(missing_items)
            missing_count = int(primary.get("missing_from_arr_count") or 0)
            summary = {
                "status": "ok",
                "tmdb_candidates": primary["tmdb_candidates"],
                "source_pool": primary.get("source_pool"),
                "matched_in_catalog": primary["matched_in_catalog"],
                "after_filters": primary["after_filters"],
                "pinned_in": primary["pinned_in"],
                "pinned_out": primary["pinned_out"],
                "selected": primary["selected"],
                "in_target_library": in_library_total,
                "unresolved": unresolved_total,
                "missing_from_arr_count": missing_count,
                "missing_from_arr": missing_items,
                "missing_from_arr_new": _new_missing_count(missing_keys, previous_summary),
                "missing_from_arr_keys": missing_keys,
                "synced": {
                    "added": synced_added,
                    "removed": synced_removed,
                    "total": synced_total,
                    "created": created_any,
                },
                "libraries": libraries,
            }
            logger.info(
                f"Collections: recipe {recipe_name!r} synced "
                f"(selected={primary['selected']}, libraries={len(section_ids)}, "
                f"in_library={in_library_total}, added={synced_added}, removed={synced_removed})",
                extra={"emoji_type": "info"},
            )
        if summary.get("status") == "ok" and not sets_mod.is_collection_set_definition(definition):
            auto_add_cfg = _effective_auto_add(definition, section_type)
            if auto_add_cfg:
                from services.collections.auto_add import run_recipe_auto_add, touch_ledger_seen

                media_type = "movie" if section_type == "movie" else "show"
                missing_items = summary.get("missing_from_arr")
                if not isinstance(missing_items, list):
                    missing_items = []
                touch_ledger_seen(
                    recipe_id=recipe_id,
                    media_type=media_type,
                    missing_items=missing_items,
                    collection_key=str(recipe_id),
                )
                summary["auto_add"] = run_recipe_auto_add(
                    recipe_id=recipe_id,
                    section_type=section_type,
                    auto_add=auto_add_cfg,
                    missing_items=missing_items,
                    collection_key=str(recipe_id),
                )
    except (
        tmdb_client.TmdbError,
        list_sources.ListSourceError,
        plex_collections.PlexCollectionsError,
        RecipeValidationError,
    ) as exc:
        summary = {"status": "error", "error": str(exc)}
        logger.error(
            f"Collections: recipe {recipe_name!r} failed: {exc}",
            extra={"emoji_type": "error"},
        )

    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is not None:
            recipe.last_run_at = datetime.now(timezone.utc)
            recipe.last_run_summary = summary
            if summary.get("status") == "ok" and not sets_mod.is_collection_set_definition(definition):
                recipe.plex_collection_keys = keys_map
            session.commit()

    return summary


# ---------------------------------------------------------------------------
# Per-recipe schedules + seasonal active windows
# ---------------------------------------------------------------------------

def _parse_month_day(raw: Any) -> Optional[tuple[int, int]]:
    """Parse MM-DD (or YYYY-MM-DD) into (month, day). Invalid calendar values → None."""
    text = str(raw or "").strip()
    if not text:
        return None
    parts = text.split("-")
    try:
        if len(parts) == 2:
            month, day = int(parts[0]), int(parts[1])
        elif len(parts) == 3:
            # Accept full dates from <input type="date"> and keep month/day.
            month, day = int(parts[1]), int(parts[2])
        else:
            return None
    except (TypeError, ValueError):
        return None
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return (month, day)


def validate_active_window(window: Any) -> Optional[dict[str, Any]]:
    """Normalize an active_window payload; raises RecipeValidationError on bad input."""
    if window is None:
        return None
    if not isinstance(window, dict):
        raise RecipeValidationError("active_window must be an object")
    start_raw = window.get("start")
    end_raw = window.get("end")
    start = _parse_month_day(start_raw)
    end = _parse_month_day(end_raw)
    if start is None or end is None:
        bad = []
        if start is None:
            bad.append(f"start={start_raw!r}")
        if end is None:
            bad.append(f"end={end_raw!r}")
        raise RecipeValidationError(
            "active_window needs start and end as MM-DD (month 01–12, day 01–31); "
            + ", ".join(bad)
        )
    when_inactive = str(window.get("when_inactive") or "keep")
    if when_inactive not in ("keep", "clear", "delete"):
        raise RecipeValidationError("active_window when_inactive must be 'keep', 'clear', or 'delete'")
    return {
        "start": f"{start[0]:02d}-{start[1]:02d}",
        "end": f"{end[0]:02d}-{end[1]:02d}",
        "when_inactive": when_inactive,
    }


def window_is_active(window: Optional[dict[str, Any]], when: Optional[datetime] = None) -> bool:
    """True when `when` falls inside the annually recurring window (inclusive).

    Wrap-around windows (start > end, e.g. 12-15 -> 01-06) span the year boundary.
    """
    if not window:
        return True
    start = _parse_month_day(window.get("start"))
    end = _parse_month_day(window.get("end"))
    if start is None or end is None:
        return True
    if when is None:
        today_date = local_today()
    else:
        from services.app_timezone import to_app_zone

        aware = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        today_date = to_app_zone(aware).date()
    today = (today_date.month, today_date.day)
    if start <= end:
        return start <= today <= end
    return today >= start or today <= end


def _inactive_action(window: Optional[dict[str, Any]]) -> str:
    action = str((window or {}).get("when_inactive") or "keep")
    return action if action in ("keep", "clear", "delete") else "keep"


def _applied_inactive_action(summary: Optional[dict[str, Any]]) -> Optional[str]:
    if not isinstance(summary, dict):
        return None
    applied = summary.get("when_inactive_applied")
    if applied in ("keep", "clear", "delete"):
        return applied
    if summary.get("window_cleared") or summary.get("status") == "cleared":
        return "clear"
    if summary.get("status") == "removed":
        return "delete"
    if summary.get("status") == "dormant":
        return "keep"
    return None


def _persist_inactive_summary(
    recipe_id: int,
    summary: dict[str, Any],
    *,
    keys_map: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is not None:
            recipe.last_run_at = datetime.now(timezone.utc)
            recipe.last_run_summary = summary
            if keys_map is not None and summary.get("status") in ("cleared", "removed"):
                recipe.plex_collection_keys = keys_map
            session.commit()
    return summary


def _apply_inactive_window(recipe_id: int) -> dict[str, Any]:
    """Apply keep / clear / delete for a recipe that is outside its seasonal window."""
    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is None:
            raise RecipeValidationError(f"collection recipe {recipe_id} not found")
        window = recipe.active_window if isinstance(recipe.active_window, dict) else None
        recipe_name = str(recipe.name)
    action = _inactive_action(window)
    if action == "clear":
        return _clear_recipe_collection(recipe_id)
    if action == "delete":
        return _delete_recipe_collection(recipe_id)
    logger.info(
        f"Collections: recipe {recipe_name!r} is outside its active window — keeping collection as-is",
        extra={"emoji_type": "info"},
    )
    return _persist_inactive_summary(
        recipe_id,
        {"status": "dormant", "when_inactive_applied": "keep"},
    )


def enabled_recipe_schedules() -> list[dict[str, Any] | None]:
    """Per-recipe schedule overrides for enabled recipes (None = follow global)."""
    from services.task_schedule import normalize_schedule, recipe_schedule_from_legacy_hours

    out: list[dict[str, Any] | None] = []
    try:
        with session_scope() as session:
            rows = (
                session.query(CollectionRecipe.run_schedule, CollectionRecipe.run_interval_hours)
                .filter(CollectionRecipe.enabled.is_(True))
                .all()
            )
    except Exception:
        return out
    for run_schedule, hours in rows:
        if isinstance(run_schedule, dict) and run_schedule:
            try:
                out.append(normalize_schedule(run_schedule))
            except ValueError:
                out.append(recipe_schedule_from_legacy_hours(hours))
        else:
            out.append(recipe_schedule_from_legacy_hours(hours))
    return out


def _clear_recipe_collection(recipe_id: int) -> dict[str, Any]:
    """Empty the Plex collection for a recipe leaving its active window (when_inactive=clear)."""
    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is None:
            raise RecipeValidationError(f"recipe {recipe_id} not found")
        section_ids = recipe_section_ids(recipe)
        section_type = str(recipe.plex_section_type)
        collection_title = str(recipe.collection_title)
        recipe_name = str(recipe.name)
        definition = dict(recipe.definition or {})
        previous_summary = recipe.last_run_summary if isinstance(recipe.last_run_summary, dict) else None
        keys_map: dict[str, Any] = (
            dict(recipe.plex_collection_keys)
            if isinstance(recipe.plex_collection_keys, dict)
            else {}
        )

    try:
        libraries: list[dict[str, Any]] = []
        removed = 0
        last_stats: dict[str, Any] | None = None
        if sets_mod.is_collection_set_definition(definition):
            set_cfg = (definition.get("collection_set") or {}) if isinstance(definition.get("collection_set"), dict) else {}
            for sid in section_ids:
                titles = sets_mod.previous_managed_titles(set_cfg, previous_summary, sid)
                section_removed = 0
                for title in titles:
                    known_key = plex_collections.lookup_stored_key(keys_map, sid, title)
                    sync_stats = plex_collections.sync_collection(
                        sid,
                        section_type,
                        title,
                        [],
                        recipe_id=recipe_id,
                        known_rating_key=known_key,
                        adopt_unlabeled=bool(definition.get("adopt_existing")),
                        visible_on=definition.get("visible_on"),
                    )
                    keys_map = plex_collections.set_stored_key(
                        keys_map, sid, title, sync_stats.get("rating_key")
                    )
                    section_removed += int(sync_stats.get("removed") or 0)
                    last_stats = sync_stats
                libraries.append({"plex_section_id": sid, "cleared_titles": titles, "removed": section_removed})
                removed += section_removed
            summary = {
                "status": "cleared",
                "mode": "collection_set",
                "synced": last_stats
                or {"added": 0, "removed": removed, "total": 0, "created": False},
                "libraries": libraries,
                "window_cleared": True,
                "when_inactive_applied": "clear",
            }
        else:
            for sid in section_ids:
                known_key = plex_collections.lookup_stored_key(keys_map, sid, collection_title)
                sync_stats = plex_collections.sync_collection(
                    sid,
                    section_type,
                    collection_title,
                    [],
                    recipe_id=recipe_id,
                    known_rating_key=known_key,
                    adopt_unlabeled=bool(definition.get("adopt_existing")),
                    visible_on=definition.get("visible_on"),
                )
                keys_map = plex_collections.set_stored_key(
                    keys_map, sid, collection_title, sync_stats.get("rating_key")
                )
                libraries.append({"plex_section_id": sid, "synced": sync_stats})
                removed += int(sync_stats.get("removed") or 0)
                last_stats = sync_stats
            summary = {
                "status": "cleared",
                "synced": last_stats
                or {"added": 0, "removed": removed, "total": 0, "created": False},
                "libraries": libraries,
                "window_cleared": True,
                "when_inactive_applied": "clear",
            }
        logger.info(
            f"Collections: recipe {recipe_name!r} left its active window — collection cleared "
            f"(libraries={len(section_ids)}, removed={removed})",
            extra={"emoji_type": "info"},
        )
    except plex_collections.PlexCollectionsError as exc:
        summary = {"status": "error", "error": str(exc)}
        logger.error(
            f"Collections: failed to clear collection for dormant recipe {recipe_name!r}: {exc}",
            extra={"emoji_type": "error"},
        )

    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is not None:
            recipe.last_run_at = datetime.now(timezone.utc)
            recipe.last_run_summary = summary
            if summary.get("status") == "cleared":
                recipe.plex_collection_keys = keys_map
            session.commit()
    return summary


def delete_owned_plex_collections_for_recipe(
    recipe_id: int,
) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    """Delete Placeholdarr-owned Plex collections for a recipe.

    Does not modify or delete the recipe row. Returns ``(summary, keys_map)`` where
    ``keys_map`` is the cleared ownership map when status is ``removed``, else None.
    Unlabeled same-title Plex collections are left alone.
    """
    with session_scope() as session:
        recipe = session.query(CollectionRecipe).filter(CollectionRecipe.id == recipe_id).first()
        if recipe is None:
            raise RecipeValidationError(f"recipe {recipe_id} not found")
        section_ids = recipe_section_ids(recipe)
        section_type = str(recipe.plex_section_type)
        collection_title = str(recipe.collection_title)
        recipe_name = str(recipe.name)
        definition = dict(recipe.definition or {})
        previous_summary = recipe.last_run_summary if isinstance(recipe.last_run_summary, dict) else None
        keys_map: dict[str, Any] = (
            dict(recipe.plex_collection_keys)
            if isinstance(recipe.plex_collection_keys, dict)
            else {}
        )

    try:
        libraries: list[dict[str, Any]] = []
        deleted = 0
        if sets_mod.is_collection_set_definition(definition):
            set_cfg = (definition.get("collection_set") or {}) if isinstance(definition.get("collection_set"), dict) else {}
            for sid in section_ids:
                titles = sets_mod.previous_managed_titles(set_cfg, previous_summary, sid)
                section_deleted = 0
                for title in titles:
                    known_key = plex_collections.lookup_stored_key(keys_map, sid, title)
                    stats = plex_collections.delete_collection(
                        sid,
                        section_type,
                        title,
                        recipe_id=recipe_id,
                        known_rating_key=known_key,
                    )
                    keys_map = plex_collections.set_stored_key(keys_map, sid, title, None)
                    if stats.get("deleted"):
                        section_deleted += 1
                libraries.append({"plex_section_id": sid, "deleted_titles": titles, "deleted": section_deleted})
                deleted += section_deleted
            summary: dict[str, Any] = {
                "status": "removed",
                "mode": "collection_set",
                "libraries": libraries,
                "deleted": deleted,
            }
        else:
            for sid in section_ids:
                known_key = plex_collections.lookup_stored_key(keys_map, sid, collection_title)
                stats = plex_collections.delete_collection(
                    sid,
                    section_type,
                    collection_title,
                    recipe_id=recipe_id,
                    known_rating_key=known_key,
                )
                keys_map = plex_collections.set_stored_key(keys_map, sid, collection_title, None)
                libraries.append({"plex_section_id": sid, "deleted": bool(stats.get("deleted"))})
                if stats.get("deleted"):
                    deleted += 1
            summary = {
                "status": "removed",
                "libraries": libraries,
                "deleted": deleted,
            }
        logger.info(
            f"Collections: deleted Plex collection(s) for recipe {recipe_name!r} "
            f"(libraries={len(section_ids)}, deleted={deleted})",
            extra={"emoji_type": "info"},
        )
        return summary, keys_map
    except plex_collections.PlexCollectionsError as exc:
        logger.error(
            f"Collections: failed to delete Plex collection(s) for recipe {recipe_name!r}: {exc}",
            extra={"emoji_type": "error"},
        )
        return {"status": "error", "error": str(exc)}, None


def _delete_recipe_collection(recipe_id: int) -> dict[str, Any]:
    """Delete Placeholdarr-owned Plex collections for a recipe leaving its window."""
    summary, keys_map = delete_owned_plex_collections_for_recipe(recipe_id)
    if summary.get("status") == "removed":
        summary = {**summary, "when_inactive_applied": "delete"}
    return _persist_inactive_summary(recipe_id, summary, keys_map=keys_map)


def run_all_enabled_recipes(*, force: bool = False, default_interval_hours: int = 24) -> dict[str, Any]:
    """Run enabled recipes that are due and inside their active window.

    `force=True` (manual task trigger) ignores due-ness but still respects
    seasonal windows; dormant recipes apply keep/clear/delete once per policy.
    """
    from services.task_schedule import (
        get_schedule_for_task,
        recipe_is_due,
        recipe_schedule_from_legacy_hours,
        schedule_from_legacy_hours,
    )

    now = datetime.now(timezone.utc)
    try:
        global_schedule = get_schedule_for_task("collections_sync")
    except Exception:
        global_schedule = schedule_from_legacy_hours(default_interval_hours)

    with session_scope() as session:
        recipe_rows = [
            {
                "id": row.id,
                "run_interval_hours": row.run_interval_hours,
                "run_schedule": row.run_schedule,
                "active_window": row.active_window,
                "last_run_at": row.last_run_at,
                "last_run_summary": row.last_run_summary,
            }
            for row in session.query(CollectionRecipe)
            .filter(CollectionRecipe.enabled.is_(True))
            .order_by(CollectionRecipe.id)
            .all()
        ]

    results: dict[str, Any] = {
        "total": len(recipe_rows),
        "ok": 0,
        "failed": 0,
        "skipped": 0,
        "dormant": 0,
        "recipes": {},
    }
    for row in recipe_rows:
        recipe_id = int(row["id"])
        window = row["active_window"] if isinstance(row["active_window"], dict) else None

        if not window_is_active(window, now):
            action = _inactive_action(window)
            applied = _applied_inactive_action(
                row["last_run_summary"] if isinstance(row["last_run_summary"], dict) else None
            )
            if action == "keep" or applied == action:
                results["recipes"][str(recipe_id)] = {"status": "dormant"}
                results["dormant"] += 1
            else:
                summary = _apply_inactive_window(recipe_id)
                results["recipes"][str(recipe_id)] = summary
                if summary.get("status") == "error":
                    results["failed"] += 1
                else:
                    results["dormant"] += 1
            continue

        recipe_sched = row["run_schedule"] if isinstance(row["run_schedule"], dict) else None
        if not recipe_sched:
            recipe_sched = recipe_schedule_from_legacy_hours(row["run_interval_hours"])
        if not force and not recipe_is_due(
            schedule=recipe_sched,
            global_schedule=global_schedule,
            last_run_at=row["last_run_at"],
            now=now,
        ):
            results["recipes"][str(recipe_id)] = {"status": "skipped", "reason": "not due"}
            results["skipped"] += 1
            continue

        try:
            summary = run_recipe(recipe_id)
        except RecipeValidationError as exc:
            summary = {"status": "error", "error": str(exc)}
        results["recipes"][str(recipe_id)] = summary
        if summary.get("status") == "ok":
            results["ok"] += 1
        else:
            results["failed"] += 1
    return results
