"""Rule engine for the Collections builder.

Pipeline per recipe:
  source blocks (TMDB / catalog) -> match to Placeholdarr catalog by TMDB/TVDB id
  -> filter blocks (metadata AND) -> sort/limit -> resolve ratingKeys in the
  target Plex section -> create/update the Plex collection.

`preview_definition()` runs the same pipeline without touching the Plex
collection so the builder UI can show live staged counts.
"""
from __future__ import annotations

import re
import threading
import time
from services.app_timezone import local_today
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, or_

from core.logger import logger
from services import list_sources, tmdb_client
from services.collections import collection_sets as sets_mod
from services.collections import auto_add as auto_add_mod
from services.media_servers import plex_collections
from services.postgres.db import session_scope
from services.postgres.models import CollectionRecipe, Episode, Movie, Season, Series
from services.poster_language import effective_poster_url

SOURCE_TYPES = (
    "catalog",
    "tmdb",
    "tmdb_trending",
    "tmdb_popular",
    "tmdb_top_rated",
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
    "genre",  # Catalog names in values; TMDB ids in tmdb_values (one Genre UI)
    "tmdb_genre",  # Legacy; normalized to genre.tmdb_values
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
SORT_OPTIONS = ("popularity", "release_date", "latest_aired", "title", "rating")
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
TMDB_SOURCE_SORTS = (
    "popularity.desc",
    "popularity.asc",
    "vote_average.desc",
    "vote_average.asc",
    "vote_count.desc",
    "vote_count.asc",
    "primary_release_date.desc",
    "primary_release_date.asc",
    "title.asc",
    "title.desc",
)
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
    # Legacy standalone tmdb_genre -> one Genre rule with tmdb_values.
    if rule.get("field") == "tmdb_genre":
        out = dict(rule)
        out["field"] = "genre"
        out["tmdb_values"] = [str(v) for v in (rule.get("values") or []) if v is not None and str(v).strip()]
        out["values"] = []
        return out
    if rule.get("field") == "genre" and rule.get("tmdb_values") is not None:
        out = dict(rule)
        out["tmdb_values"] = [str(v) for v in (rule.get("tmdb_values") or []) if v is not None and str(v).strip()]
        return out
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


def _source_is_tmdb_upcoming(source: Any) -> bool:
    if not isinstance(source, dict):
        return False
    stype = str(source.get("type") or "").strip().lower()
    if stype == "tmdb_upcoming":
        return True
    if stype == "tmdb":
        return str(source.get("subtype") or "").strip().lower() == "upcoming"
    return False


def _definition_is_upcoming_only(definition: Any) -> bool:
    if not isinstance(definition, dict):
        return False
    sources = definition.get("sources") or []
    return bool(sources) and all(_source_is_tmdb_upcoming(s) for s in sources)


def validate_definition(
    definition: dict[str, Any],
    *,
    section_type: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize a recipe definition. Raises RecipeValidationError.

    Pass section_type (movie|show) when known so Collection Set release_timing
    bases are checked against the right library type.
    """
    if not isinstance(definition, dict):
        raise RecipeValidationError("definition must be an object")

    ignore_lookahead = bool(definition.get("ignore_lookahead"))

    if sets_mod.is_collection_set_definition(definition):
        try:
            set_cfg = sets_mod.validate_collection_set_block(
                definition.get("collection_set") or {},
                section_type=section_type,
                ignore_lookahead=ignore_lookahead,
            )
        except sets_mod.CollectionSetValidationError as exc:
            raise RecipeValidationError(str(exc)) from exc
        sort = set_cfg.get("sort") or ("popularity" if sets_mod.is_tmdb_category(set_cfg["category"]) else "title")
        if sort not in SORT_OPTIONS:
            raise RecipeValidationError(f"unknown sort option: {sort!r}")
        limit = set_cfg.get("limit")
        if limit is not None:
            limit = min(int(limit), MAX_COLLECTION_ITEMS)
            set_cfg["limit"] = limit
        sources = [{"type": "catalog"}]
        out_set: dict[str, Any] = {
            "mode": "collection_set",
            "collection_set": set_cfg,
            "sources": sources,
            "filters": [],
            "limit": limit,
            "sort": sort,
            "sort_provider": None,
            "pins": {"include": [], "exclude": []},
            "adopt_existing": bool(definition.get("adopt_existing")),
            "ignore_lookahead": ignore_lookahead,
            "visible_on": _normalize_visible_on(definition.get("visible_on")),
        }
        auto_add = auto_add_mod.normalize_block(definition.get("auto_add"))
        if auto_add is not None:
            if not sets_mod.is_tmdb_category(set_cfg["category"]):
                auto_add = {**auto_add, "enabled": False}
            elif auto_add["enabled"]:
                targets = [t for t in (auto_add.get("targets") or []) if isinstance(t, dict)]
                complete = [
                    t for t in targets
                    if t.get("arr_instance_key")
                    and int(t.get("quality_profile_id") or 0) > 0
                    and t.get("root_folder_path")
                ]
                if not complete:
                    raise RecipeValidationError(
                        "Auto Add to Arr needs at least one Arr instance, quality profile, and root folder."
                    )
            out_set["auto_add"] = auto_add
        return out_set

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
        if _source_is_tmdb_upcoming(source):
            source = dict(source)
            raw_days = source.get("days")
            if raw_days is None or str(raw_days).strip() == "":
                source.pop("days", None)
            else:
                try:
                    days_val = int(raw_days)
                except (TypeError, ValueError) as exc:
                    raise RecipeValidationError("upcoming days must be an integer") from exc
                if days_val < 1 or days_val > 3650:
                    raise RecipeValidationError("upcoming days must be between 1 and 3650")
                global_lookahead = tmdb_client.global_upcoming_lookahead_days()
                if not ignore_lookahead and global_lookahead > 0 and days_val >= global_lookahead:
                    source.pop("days", None)
                else:
                    source["days"] = days_val
            if section_type == "show":
                raw_rtype = str(source.get("release_type") or "").strip().lower()
                if raw_rtype in ("air_date", "premiered"):
                    source["release_type"] = raw_rtype
                else:
                    source.pop("release_type", None)
            elif section_type == "movie":
                # Movies derive TMDB with_release_type strictly from global PREFERRED_MOVIE_DATE_TYPE.
                source.pop("release_type", None)
        normalized_sources.append(source)

    filters = _normalize_filters(definition.get("filters"))

    limit = definition.get("limit")
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise RecipeValidationError("limit must be an integer")
        if limit < 1:
            raise RecipeValidationError("limit must be >= 1")
        limit = min(limit, MAX_COLLECTION_ITEMS)

    sort = definition.get("sort")
    if sort is not None and sort not in SORT_OPTIONS:
        raise RecipeValidationError(f"unknown sort option: {sort!r}")
    sort_provider = definition.get("sort_provider")
    if sort_provider is not None:
        if sort_provider not in MOVIE_RATING_PROVIDERS:
            raise RecipeValidationError(f"unknown sort_provider: {sort_provider!r}")
        if sort != "rating":
            sort_provider = None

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

    result: dict[str, Any] = {
        "sources": normalized_sources,
        "filters": filters,
        "limit": limit,
        "sort": sort,
        "sort_provider": sort_provider,
        "pins": normalized_pins,
        "adopt_existing": bool(definition.get("adopt_existing")),
        "ignore_lookahead": ignore_lookahead,
        "visible_on": _normalize_visible_on(definition.get("visible_on")),
    }

    # Phase AA: Auto Add to Arr.
    auto_add = auto_add_mod.normalize_block(definition.get("auto_add"))
    if auto_add is not None:
        if auto_add["enabled"]:
            targets = [t for t in (auto_add.get("targets") or []) if isinstance(t, dict)]
            complete = [
                t
                for t in targets
                if t.get("arr_instance_key")
                and int(t.get("quality_profile_id") or 0) > 0
                and t.get("root_folder_path")
            ]
            if not complete:
                raise RecipeValidationError(
                    "Auto Add to Arr needs at least one Arr instance, quality profile, and root folder."
                )
        result["auto_add"] = auto_add
    return result


def titles_for_conflict_check(
    *,
    collection_title: str,
    definition: dict[str, Any],
    section_type: str,
) -> list[str]:
    """Titles that would be created/synced for conflict detection."""
    if sets_mod.is_collection_set_definition(definition):
        normalized = validate_definition(definition, section_type=section_type)
        set_cfg = normalized["collection_set"]
        children = sets_mod.expand_collection_set(set_cfg, section_type)
        return [str(child.get("title") or "").strip() for child in children if child.get("title")]
    title = str(collection_title or "").strip()
    return [title] if title else []

def _media_type_for_section(section_type: str) -> str:
    return "movie" if section_type == "movie" else "tv"


def _fetch_source_items(
    source: dict[str, Any],
    media_type: str,
    *,
    ignore_lookahead: bool = False,
) -> list[dict[str, Any]]:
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
                region=source.get("region"),
                original_language=source.get("original_language"),
                days=source.get("days"),
                release_type=source.get("release_type"),
                ignore_lookahead=ignore_lookahead,
            )
        if subtype == "discover":
            return tmdb_client.fetch_discover(
                media_type,
                genre_ids=[int(g) for g in (source.get("genre_ids") or [])],
                year_from=source.get("year_from"),
                year_to=source.get("year_to"),
                provider_ids=[int(p) for p in (source.get("provider_ids") or [])],
                watch_region=source.get("watch_region"),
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
    if source_type == "tmdb_top_rated":
        return tmdb_client.fetch_top_rated(media_type, limit)
    if source_type == "tmdb_upcoming":
        return tmdb_client.fetch_upcoming(
            media_type,
            limit,
            region=source.get("region"),
            original_language=source.get("original_language"),
            days=source.get("days"),
            release_type=source.get("release_type"),
            ignore_lookahead=ignore_lookahead,
        )
    if source_type == "tmdb_discover":
        return tmdb_client.fetch_discover(
            media_type,
            genre_ids=[int(g) for g in (source.get("genre_ids") or [])],
            company_ids=[int(c) for c in (source.get("company_ids") or [])],
            network_ids=[int(n) for n in (source.get("network_ids") or [])],
            year_from=source.get("year_from"),
            year_to=source.get("year_to"),
            primary_release_date_gte=source.get("primary_release_date_gte"),
            primary_release_date_lte=source.get("primary_release_date_lte"),
            release_date_gte=source.get("release_date_gte"),
            release_date_lte=source.get("release_date_lte"),
            with_release_type=source.get("with_release_type"),
            first_air_date_gte=source.get("first_air_date_gte"),
            first_air_date_lte=source.get("first_air_date_lte"),
            air_date_gte=source.get("air_date_gte"),
            air_date_lte=source.get("air_date_lte"),
            provider_ids=[int(p) for p in (source.get("provider_ids") or [])],
            watch_region=source.get("watch_region"),
            region=source.get("region"),
            original_language=source.get("original_language"),
            min_vote_average=source.get("min_vote_average"),
            min_vote_count=source.get("min_vote_count"),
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


def _gather_source_candidates(
    sources: list[dict[str, Any]],
    media_type: str,
    *,
    tmdb_genre_ids: Optional[list[int]] = None,
    ignore_lookahead: bool = False,
) -> Optional[list[dict[str, Any]]]:
    """Union all external source blocks (TMDB / MDBList / Trakt) into one candidate list.

    Returns None when the catalog itself is the candidate pool (a catalog block
    present, or no external sources at all). Candidates carry tmdb/imdb/tvdb ids
    so catalog matching can fall back when a TMDB id is missing.

    ``tmdb_genre_ids`` from Refine are merged into Discover ``genre_ids`` so filtering
    happens server-side when possible.
    """
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    has_external_source = False
    has_catalog_source = False
    extra_genres = [int(g) for g in (tmdb_genre_ids or []) if g]

    for source in sources:
        if source.get("type") == "catalog":
            has_catalog_source = True
            continue
        has_external_source = True
        fetch_source = dict(source)
        source_type = str(fetch_source.get("type") or "")
        subtype = str(fetch_source.get("subtype") or "")
        is_discover = source_type == "tmdb_discover" or (
            source_type == "tmdb" and subtype == "discover"
        )
        if is_discover and extra_genres:
            merged = [int(g) for g in (fetch_source.get("genre_ids") or []) if g]
            for gid in extra_genres:
                if gid not in merged:
                    merged.append(gid)
            fetch_source["genre_ids"] = merged
        items = _fetch_source_items(fetch_source, media_type, ignore_lookahead=ignore_lookahead)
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
    if has_catalog_source:
        # Catalog block alongside external blocks widens the pool to the whole catalog.
        return None
    return candidates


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
    kept = _sort_candidates(kept, sort, sort_provider)
    items = [
        {
            "title": candidate.get("title") or "Untitled",
            "year": candidate.get("year"),
            "tmdb_id": candidate.get("tmdb_id"),
            "tvdb_id": candidate.get("tvdb_id"),
            "imdb_id": candidate.get("imdb_id"),
            "poster": _candidate_poster_url(candidate),
        }
        for candidate in kept[:cap]
    ]
    return items, len(kept), prefilter, gaps


def _candidate_cut(
    candidates: Optional[list[dict[str, Any]]],
    section_type: str,
    *,
    filters: Any = None,
    pins: Any = None,
    genre_map: Optional[dict[int, str]] = None,
    cap: int = MISSING_FROM_ARR_CAP,
    sort: Optional[str] = None,
    sort_provider: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Ordered recipe cut (in-catalog or not), capped at ``cap``."""
    if candidates is None:
        return []
    tree = _filters_tree(filters)
    raw: list[dict[str, Any]] = []
    for candidate in candidates:
        if _candidate_excluded_by_pins(candidate, pins):
            continue
        raw.append(candidate)
    kept = [c for c in raw if tree is None or _candidate_node_passes(c, tree, section_type, genre_map or {})]
    kept = _sort_candidates(kept, sort, sort_provider)
    return kept[:cap]


def _candidate_cut_keys(
    candidates: Optional[list[dict[str, Any]]],
    section_type: str,
    *,
    filters: Any = None,
    pins: Any = None,
    genre_map: Optional[dict[int, str]] = None,
    cap: int = MISSING_FROM_ARR_CAP,
    sort: Optional[str] = None,
    sort_provider: Optional[str] = None,
) -> list[str]:
    """Identity keys for the recipe's ordered candidate cut (in-catalog or not)."""
    cut = _candidate_cut(
        candidates,
        section_type,
        filters=filters,
        pins=pins,
        genre_map=genre_map,
        cap=cap,
        sort=sort,
        sort_provider=sort_provider,
    )
    return _missing_identity_keys(
        [
            {
                "tmdb_id": c.get("tmdb_id"),
                "tvdb_id": c.get("tvdb_id"),
                "imdb_id": c.get("imdb_id"),
            }
            for c in cut
        ]
    )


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
                label = "Genre (catalog)"
            elif field == "genre" and (node.get("tmdb_values") or []):
                # TMDB ids are available on candidates; not a gap for missing-from-arr.
                label = None
            elif field == "tmdb_genre" and (node.get("values") or []):
                label = None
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
        catalog_values = {str(v).strip().lower() for v in (rule.get("values") or []) if v}
        tmdb_raw = [str(v).strip() for v in (rule.get("tmdb_values") or []) if v is not None and str(v).strip()]
        want_ids: set[int] = set()
        want_tmdb_names: set[str] = set()
        for raw in tmdb_raw:
            try:
                want_ids.add(int(raw))
            except ValueError:
                want_tmdb_names.add(raw.lower())
        for gid in want_ids:
            name = genre_map.get(gid)
            if name:
                want_tmdb_names.add(str(name).strip().lower())
        if not catalog_values and not want_ids and not want_tmdb_names:
            return True
        have_ids: set[int] = set()
        for gid in candidate.get("genre_ids") or []:
            try:
                have_ids.add(int(gid))
            except (TypeError, ValueError):
                pass
        have_names = _candidate_genre_names(candidate, genre_map)
        if not have_ids and not have_names:
            return True
        hit = False
        if catalog_values and (have_names & catalog_values):
            hit = True
        if want_ids and (have_ids & want_ids):
            hit = True
        if want_tmdb_names and (have_names & want_tmdb_names):
            hit = True
        if op == "excludes":
            return not hit
        return hit

    if field == "tmdb_genre":
        return _candidate_passes_filter(
            candidate,
            {"field": "genre", "op": op, "values": [], "tmdb_values": rule.get("values") or []},
            section_type,
            genre_map,
        )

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
        if basis not in {"premiered", "theater"}:
            return True
        release = _candidate_release_dt(candidate)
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


def tmdb_genre_ids_from_filters(filters: Any) -> list[int]:
    """TMDB genre ids on Genre refine rules (``tmdb_values``) for Discover ``with_genres``."""
    tree = _filters_tree(filters)
    if tree is None:
        return []
    ids: list[int] = []
    seen: set[int] = set()

    def add_raw(raw: Any) -> None:
        try:
            gid = int(raw)
        except (TypeError, ValueError):
            return
        if gid not in seen:
            seen.add(gid)
            ids.append(gid)

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        field = node.get("field")
        if field == "genre":
            for raw in node.get("tmdb_values") or []:
                add_raw(raw)
            return
        if field == "tmdb_genre":
            for raw in node.get("values") or []:
                add_raw(raw)
            return
        for child in node.get("children") or []:
            walk(child)

    walk(tree)
    return ids


def filters_are_library_shaped(filters: Any) -> bool:
    """True when Refine has rules that need Arr/catalog fields (not TMDB-feed vocabulary)."""
    tree = _filters_tree(filters)
    if tree is None:
        return False

    def walk(node: Any) -> bool:
        if not isinstance(node, dict):
            return False
        if "field" in node:
            field = str(node.get("field") or "")
            if field == "tmdb_genre":
                return False
            if field == "genre":
                # Catalog name chips are library-shaped; TMDB-only genre picks are not.
                catalog_values = [v for v in (node.get("values") or []) if v is not None and str(v).strip()]
                return bool(catalog_values)
            return True
        return any(walk(child) for child in (node.get("children") or []))

    return walk(tree)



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
        if not key:
            # Rows without the primary id (IMDB-only, partially synced) must not collapse into
            # one another; fall back to the next best identity, then the row itself.
            imdb = str(getattr(row, "imdbid", None) or "").strip()
            key = ("imdb", imdb) if imdb else ("row", getattr(row, "id", None) or id(row))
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
    if basis in MOVIE_RELEASE_BASES:
        column = {
            "theater": "theater_release_date",
            "digital": "digital_release_date",
            "physical": "physical_release_date",
        }[basis]
        return _coerce_utc_datetime(getattr(row, column, None))
    # premiered / omitted: first available release date (back-compat with flat movie dates).
    return _row_release_date(row, "movie")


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
        catalog_values = {str(v).strip().lower() for v in (rule.get("values") or []) if v}
        tmdb_raw = [str(v).strip() for v in (rule.get("tmdb_values") or []) if v is not None and str(v).strip()]
        genre_map = _tmdb_genre_map(_media_type_for_section(section_type))
        want_names = set()
        for raw in tmdb_raw:
            try:
                gid = int(raw)
            except ValueError:
                want_names.add(raw.lower())
                continue
            name = genre_map.get(gid)
            if name:
                want_names.add(str(name).strip().lower())
        if not catalog_values and not want_names:
            return True
        genres = set(_row_genres(row, section_type))
        hit = bool(catalog_values and (genres & catalog_values)) or bool(want_names and (genres & want_names))
        if op == "excludes":
            return not hit
        return hit

    if field == "tmdb_genre":
        return _passes_filter(
            row,
            {"field": "genre", "op": op, "values": [], "tmdb_values": rule.get("values") or []},
            section_type,
            air_dates,
        )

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
) -> list[Any]:
    if sort == "title":
        return sorted(rows, key=lambda r: _title_sort_key(getattr(r, "title", None)))
    if sort == "release_date":
        epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)
        return sorted(rows, key=lambda r: _row_release_date(r, section_type) or epoch, reverse=True)
    if sort == "latest_aired":
        # Shows: latest aired episode; movies (or shows missing episode data): release date.
        epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)

        def aired_key(row: Any) -> datetime:
            value = _row_basis_date(row, section_type, "latest_episode", air_dates)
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
) -> list[dict[str, Any]]:
    """Apply the recipe Arrange sort to missing-from-ARR candidates (stable)."""
    if not sort:
        return candidates
    indexed = list(enumerate(candidates))
    epoch = datetime(1900, 1, 1, tzinfo=timezone.utc)

    def keyed(item: tuple[int, dict[str, Any]]) -> tuple:
        index, candidate = item
        if sort == "title":
            return (_title_sort_key(candidate.get("title")), index)
        if sort in ("release_date", "latest_aired"):
            dt = _candidate_release_dt(candidate) or epoch
            return (-dt.timestamp(), index)
        if sort == "rating":
            score = _candidate_rating_score(candidate, sort_provider)
            return (-score, index)
        # popularity / list rank (missing popularity keeps source order)
        try:
            pop = float(candidate.get("popularity") or 0)
        except (TypeError, ValueError):
            pop = 0.0
        return (-pop, index)

    indexed.sort(key=keyed)
    return [candidate for _index, candidate in indexed]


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

def _evaluate(
    definition: dict[str, Any],
    section_id: int,
    section_type: str,
    *,
    resolve: bool,
    candidates_override: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    normalized = validate_definition(definition, section_type=section_type)
    media_type = _media_type_for_section(section_type)

    # Placeholder recipes build the shelf from the membership their Catalog job produced
    # instead of fetching the source a second time.
    if candidates_override is not None:
        candidates = candidates_override
    else:
        candidates = _gather_source_candidates(
            normalized["sources"],
            media_type,
            tmdb_genre_ids=tmdb_genre_ids_from_filters(normalized["filters"]),
            ignore_lookahead=bool(normalized.get("ignore_lookahead")),
        )
    id_sets = _candidate_id_sets(candidates) if candidates is not None else None

    rows = _load_catalog_rows(section_type, id_sets)
    matched_count = len(_dedupe_rows(rows, section_type))
    file_state = _catalog_file_state(rows, section_type)
    missing_cap = MISSING_FROM_ARR_CAP
    if normalized.get("limit"):
        try:
            missing_cap = max(1, min(int(normalized["limit"]), MISSING_FROM_ARR_CAP))
        except (TypeError, ValueError):
            missing_cap = MISSING_FROM_ARR_CAP
    missing_items, missing_count, missing_prefilter, missing_gaps = _missing_from_arr_items(
        candidates,
        rows,
        section_type,
        filters=normalized["filters"],
        pins=normalized["pins"],
        genre_map=_tmdb_genre_map(media_type),
        cap=missing_cap,
        sort=normalized["sort"],
        sort_provider=normalized.get("sort_provider"),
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

    rows = _sort_rows(
        rows,
        normalized["sort"],
        section_type,
        _candidate_index(candidates),
        air_dates,
        normalized.get("sort_provider"),
    )
    explicit_limit = normalized["limit"]
    if explicit_limit is None:
        # Unset limit means no per-collection cap (Collection Sets / open-ended recipes).
        rows, pinned_in = rows, 0
        if normalized["pins"].get("include"):
            include_ids = _pin_id_sets(normalized["pins"]["include"])
            pinned_in = sum(1 for row in rows if _row_matches_ids(row, section_type, include_ids))
    else:
        limit = min(int(explicit_limit), MAX_COLLECTION_ITEMS)
        rows, pinned_in = _apply_limit_with_pins(rows, normalized["pins"], section_type, limit)

    result: dict[str, Any] = {
        "tmdb_candidates": len(candidates) if candidates is not None else None,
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
    }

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


def _row_preview_state(row: Any, section_type: str, state_map: dict[str, str]) -> Optional[str]:
    tid = getattr(row, "tmdbid", None) or getattr(row, "sonarr_tmdbid", None)
    vid = getattr(row, "tvdbid", None)
    imdb = str(getattr(row, "imdbid", None) or "").strip()
    if tid and f"tmdb:{int(tid)}" in state_map:
        return state_map[f"tmdb:{int(tid)}"]
    if section_type == "show" and vid and f"tvdb:{int(vid)}" in state_map:
        return state_map[f"tvdb:{int(vid)}"]
    if imdb and f"imdb:{imdb}" in state_map:
        return state_map[f"imdb:{imdb}"]
    return None


def _row_membership_identity(row: Any, section_type: str) -> Optional[dict[str, Any]]:
    tid = getattr(row, "tmdbid", None) or getattr(row, "sonarr_tmdbid", None)
    vid = getattr(row, "tvdbid", None) if section_type == "show" else None
    if not tid and not vid:
        return None
    return {"tmdb_id": tid, "tvdb_id": vid}


def preview_definition(
    definition: dict[str, Any],
    section_id: int,
    section_type: str,
    *,
    sample_size: int = PREVIEW_SAMPLE_SIZE,
    extra_section_ids: Any = None,
    auto_add_active: bool = False,
    recipe_id: Optional[int] = None,
) -> dict[str, Any]:
    """Evaluate a definition without writing to Plex. Returns staged counts + sample items."""
    from services.collections.membership import classify_catalog_rows_for_preview

    normalized = validate_definition(definition, section_type=section_type)
    if sets_mod.is_collection_set_definition(normalized):
        return preview_collection_set_definition(
            normalized,
            section_id,
            section_type,
            sample_size=sample_size,
            extra_section_ids=extra_section_ids,
            auto_add_active=auto_add_active,
            recipe_id=recipe_id,
        )
    section_ids = normalize_section_ids(section_id, extra_section_ids)
    primary = _evaluate(normalized, section_ids[0], section_type, resolve=True)
    all_rows = primary["rows"] or []
    sample_rows = all_rows[:sample_size]
    file_state = primary.get("file_state") or {}

    ignore_lookahead = bool(normalized.get("ignore_lookahead"))
    state_map: dict[str, str] = {}
    if all_rows:
        with session_scope() as session:
            state_map = classify_catalog_rows_for_preview(
                session,
                section_type,
                all_rows,
                ignore_lookahead=ignore_lookahead,
                exclude_recipe_id=recipe_id,
            )
    outside_lookahead_count = sum(
        1 for r in all_rows if _row_preview_state(r, section_type, state_map) == "outside_lookahead"
    )

    sample = []
    for row in sample_rows:
        item = _row_summary(row, section_type, file_state)
        pstate = _row_preview_state(row, section_type, state_map)
        if pstate:
            item["preview_state"] = pstate
        sample.append(item)
    libraries: list[dict[str, Any]] = []
    plex_errors: list[str] = []
    key_groups = _provider_key_groups(sample_rows, section_type)
    for sid in section_ids:
        outcome = primary if sid == section_ids[0] else _evaluate(normalized, sid, section_type, resolve=True)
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
        "outside_lookahead_count": outside_lookahead_count,
        "missing_from_arr": primary.get("missing_from_arr") or [],
        "missing_from_arr_count": int(primary.get("missing_from_arr_count") or 0),
        "missing_from_arr_prefilter_count": int(primary.get("missing_from_arr_prefilter_count") or 0),
        "missing_from_arr_filter_gaps": primary.get("missing_from_arr_filter_gaps") or [],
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
    normalized = validate_definition(definition, section_type=section_type)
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
        candidates = _gather_source_candidates(
            normalized["sources"],
            media_type,
            tmdb_genre_ids=tmdb_genre_ids_from_filters(normalized["filters"]),
        )
        id_sets = _candidate_id_sets(candidates) if candidates is not None else None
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




def _round_robin_unique_missing(
    per_child_missing: list[list[dict[str, Any]]],
    section_type: str,
    *,
    max_items: int | None = None,
) -> list[dict[str, Any]]:
    """Interleave missing titles across Set children (rank #1 from each, then #2, ...) deduplicated by id."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    max_len = max((len(items) for items in per_child_missing), default=0)
    for idx in range(max_len):
        for items in per_child_missing:
            if idx >= len(items):
                continue
            item = items[idx]
            key = auto_add_mod._item_key(item, section_type)
            if not key:
                key = f"title:{str(item.get('title') or '').strip().lower()}:{item.get('year') or ''}"
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
            if max_items is not None and len(out) >= max_items:
                return out
    return out


def _identities_from_cut_keys(cut_keys: list[str]) -> list[dict[str, Any]]:
    identities: list[dict[str, Any]] = []
    for key in cut_keys or []:
        text = str(key or "").strip()
        if text.startswith("tmdb:"):
            try:
                identities.append({"tmdb_id": int(text.split(":", 1)[1])})
            except ValueError:
                pass
        elif text.startswith("tvdb:"):
            try:
                identities.append({"tvdb_id": int(text.split(":", 1)[1])})
            except ValueError:
                pass
    return identities


def _child_tmdb_cut_and_missing(
    child_def: dict[str, Any],
    section_type: str,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Return (cut_keys, missing_in_cut) for one TMDB-backed child definition."""
    media_type = _media_type_for_section(section_type)
    normalized = validate_definition(child_def, section_type=section_type)
    candidates = _gather_source_candidates(
        normalized["sources"],
        media_type,
        tmdb_genre_ids=tmdb_genre_ids_from_filters(normalized["filters"]),
        ignore_lookahead=bool(normalized.get("ignore_lookahead")),
    )
    if not candidates:
        return [], []
    limit = normalized.get("limit")
    cap = min(int(limit), MAX_COLLECTION_ITEMS, MISSING_FROM_ARR_CAP) if limit else MISSING_FROM_ARR_CAP
    genre_map = _tmdb_genre_map(media_type)
    cut = _candidate_cut(
        candidates,
        section_type,
        filters=normalized["filters"],
        pins=normalized["pins"],
        genre_map=genre_map,
        cap=cap,
        sort=normalized["sort"],
        sort_provider=normalized.get("sort_provider"),
    )
    if not cut:
        return [], []
    id_sets = _candidate_id_sets(cut)
    rows = _load_catalog_rows(section_type, id_sets)
    catalog_ids = _catalog_id_sets(rows, section_type)
    cut_keys = _missing_identity_keys(
        [
            {
                "tmdb_id": c.get("tmdb_id"),
                "tvdb_id": c.get("tvdb_id"),
                "imdb_id": c.get("imdb_id"),
            }
            for c in cut
        ]
    )
    missing: list[dict[str, Any]] = []
    for c in cut:
        if _candidate_in_catalog(c, catalog_ids):
            continue
        missing.append(
            {
                "title": c.get("title") or "Untitled",
                "year": c.get("year"),
                "tmdb_id": c.get("tmdb_id"),
                "tvdb_id": c.get("tvdb_id"),
                "imdb_id": c.get("imdb_id"),
                "poster": _candidate_poster_url(c),
            }
        )
    return cut_keys, missing


def preview_collection_set_definition(
    definition: dict[str, Any],
    section_id: int,
    section_type: str,
    *,
    sample_size: int = PREVIEW_SAMPLE_SIZE,
    extra_section_ids: Any = None,
    auto_add_active: bool = False,
    recipe_id: Optional[int] = None,
) -> dict[str, Any]:
    """Preview a Collection Set across all selected Plex libraries.

    Evaluates every expanded child before applying the ``min_items`` Plex gate so
    TMDB sets still surface ``would_add`` and deduplicated missing totals even when
    a collection has zero items in Plex yet.
    """
    from services.collections.membership import classify_catalog_rows_for_preview

    normalized = validate_definition(definition, section_type=section_type)
    ignore_lookahead = bool(normalized.get("ignore_lookahead"))
    set_cfg = sets_mod.validate_collection_set_block(
        normalized["collection_set"],
        section_type=section_type,
        ignore_lookahead=ignore_lookahead,
    )
    section_ids = normalize_section_ids(section_id, extra_section_ids)
    children = sets_mod.expand_collection_set(
        set_cfg, section_type, ignore_lookahead=ignore_lookahead
    )
    min_items = int(set_cfg.get("min_items") or 0)
    is_tmdb_set = sets_mod.is_tmdb_category(set_cfg["category"])
    use_auto_add = is_tmdb_set and (auto_add_active or auto_add_mod.auto_add_enabled(normalized))

    collections: list[dict[str, Any]] = []
    catalog_total = 0
    unique_total = 0
    built_count = 0
    # Titles in several children (e.g. Trending and Top Rated) must count once in set totals.
    built_catalog_ids: set[Any] = set()
    built_present_ids: set[Any] = set()
    outside_lookahead_unique: set[Any] = set()
    per_library_totals: dict[int, int] = {sid: 0 for sid in section_ids}
    plex_error: str | None = None
    sample: list[dict[str, Any]] = []
    per_child_missing: list[list[dict[str, Any]]] = []

    coming_soon_off = (not ignore_lookahead) and tmdb_client.global_upcoming_lookahead_days() == 0
    for child in children:
        if coming_soon_off and _definition_is_upcoming_only(child["definition"]):
            collections.append(
                {
                    "value": child["value_label"],
                    "value_id": child.get("value_id"),
                    "title": child["title"],
                    "source": "tmdb",
                    "selected": 0,
                    "matched_in_catalog": 0,
                    "after_filters": 0,
                    "in_target_library": 0,
                    "by_library": {str(sid): 0 for sid in section_ids},
                    "missing_from_arr_count": 0,
                    "outside_lookahead_count": 0,
                    "would_add": 0,
                    "skipped": "coming_soon_disabled",
                    "min_items": min_items,
                    "definition": child["definition"],
                }
            )
            continue
        # Catalog selection is library-agnostic; membership is checked per section.
        outcome = _evaluate(child["definition"], section_ids[0], section_type, resolve=False)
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
            if lib_count > 0:
                per_library_totals[sid] = per_library_totals.get(sid, 0) + lib_count
            for index, hit in enumerate(mask):
                if hit:
                    present_any[index] = True

        unique_count = sum(1 for hit in present_any if hit)
        below_min = unique_count < min_items

        child_missing: list[dict[str, Any]] = []
        child_cut_count = int(outcome["after_filters"] or 0)
        child_cut_ids: list[dict[str, Any]] = []
        if is_tmdb_set:
            cut_keys, child_missing = _child_tmdb_cut_and_missing(
                child["definition"], section_type
            )
            child_cut_ids = _identities_from_cut_keys(cut_keys)
            child_cut_count = len(cut_keys)
            per_child_missing.append(child_missing)

        child_state_map: dict[str, str] = {}
        if rows:
            with session_scope() as session:
                child_state_map = classify_catalog_rows_for_preview(
                    session,
                    section_type,
                    rows,
                    ignore_lookahead=ignore_lookahead,
                    exclude_recipe_id=recipe_id,
                    cut_identities=child_cut_ids or None,
                )
        child_outside = 0
        for r in rows:
            if _row_preview_state(r, section_type, child_state_map) == "outside_lookahead":
                child_outside += 1
                outside_lookahead_unique.add(_row_identity(r, section_type))

        if not below_min:
            built_count += 1
            for row_index, row in enumerate(rows):
                row_id = _row_identity(row, section_type) or ("row", getattr(row, "id", None) or id(row))
                built_catalog_ids.add(row_id)
                if row_index < len(present_any) and present_any[row_index]:
                    built_present_ids.add(row_id)
            catalog_total = len(built_catalog_ids)
            unique_total = len(built_present_ids)

        collections.append(
            {
                "value": child["value_label"],
                "value_id": child.get("value_id"),
                "title": child["title"],
                "source": "tmdb" if is_tmdb_set else ("arr_tag" if set_cfg["category"] == "tag" else "library"),
                "selected": unique_count,
                "matched_in_catalog": outcome["matched_in_catalog"],
                "after_filters": child_cut_count,
                "in_target_library": unique_count,
                "by_library": by_library,
                "missing_from_arr_count": len(child_missing),
                "outside_lookahead_count": child_outside,
                "would_add": len(child_missing) if use_auto_add else 0,
                "skipped": "below_min" if below_min else None,
                "min_items": min_items,
                "definition": child["definition"],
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
                pstate = _row_preview_state(row, section_type, child_state_map)
                if pstate:
                    summary["preview_state"] = pstate
                summary["set_value"] = child["value_label"]
                summary["set_title"] = child["title"]
                sample.append(summary)

    unique_missing = _round_robin_unique_missing(per_child_missing, section_type) if is_tmdb_set else []
    would_add_total = min(len(unique_missing), auto_add_mod.MAX_BATCH) if use_auto_add else 0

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
        "set_collection_count": len(collections),
        "set_built_count": built_count,
        "would_add_total": would_add_total,
        "outside_lookahead_count": len(outside_lookahead_unique),
        "tmdb_candidates": None,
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
        "missing_from_arr": unique_missing[:MISSING_FROM_ARR_CAP],
        "missing_from_arr_count": len(unique_missing),
        "missing_from_arr_prefilter_count": len(unique_missing),
        "missing_from_arr_filter_gaps": [],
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
    post_mat_followup: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Fan out one Collection Set into N Plex collections and sync each."""
    from services.collections.membership import (
        materialize_exempt_cut_titles,
        sync_recipe_memberships,
    )

    normalized = validate_definition(definition, section_type=section_type)
    ignore_lookahead = bool(normalized.get("ignore_lookahead"))
    set_cfg = sets_mod.validate_collection_set_block(
        normalized["collection_set"],
        section_type=section_type,
        ignore_lookahead=ignore_lookahead,
    )
    children = sets_mod.expand_collection_set(
        set_cfg, section_type, ignore_lookahead=ignore_lookahead
    )
    min_items = int(set_cfg.get("min_items") or 0)
    is_tmdb_set = sets_mod.is_tmdb_category(set_cfg["category"])
    use_auto_add = is_tmdb_set and auto_add_mod.auto_add_enabled(normalized)

    coming_soon_off = (not ignore_lookahead) and tmdb_client.global_upcoming_lookahead_days() == 0
    paused_upcoming_children = (
        [c for c in children if _definition_is_upcoming_only(c["definition"])]
        if coming_soon_off
        else []
    )
    active_children = (
        [c for c in children if not _definition_is_upcoming_only(c["definition"])]
        if paused_upcoming_children
        else children
    )
    paused_upcoming_titles = {str(c.get("title") or "") for c in paused_upcoming_children if c.get("title")}

    if paused_upcoming_children and not active_children:
        paused_auto_add = (
            auto_add_mod.run_job(
                recipe_id=recipe_id,
                definition=normalized,
                section_type=section_type,
                missing_items=[],
                cut_keys=[],
                previous_summary=previous_summary,
                paused=True,
            )
            if use_auto_add
            else None
        )
        paused_summary: dict[str, Any] = {
            "status": "paused",
            "reason": "coming_soon_disabled",
            "mode": "collection_set",
            "collection_set": {
                "category": set_cfg["category"],
                "collection_count": 0,
                "paused_upcoming_count": len(paused_upcoming_children),
                "collections": [],
                "removed_titles": [],
            },
        }
        if paused_auto_add is not None:
            paused_summary["auto_add"] = paused_auto_add
        logger.info(
            f"Collections set #{recipe_id} ({recipe_name}) paused: Coming Soon lookahead is off",
            extra={"emoji_type": "info"},
        )
        return paused_summary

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

    # Step 1: Collect TMDB cuts & deduplicated missing items BEFORE min_items Plex gate.
    auto_add_summary: Optional[dict[str, Any]] = None
    unique_missing: list[dict[str, Any]] = []
    union_identities: list[dict[str, Any]] = []
    if is_tmdb_set:
        union_cut_keys: list[str] = []
        seen_cut: set[str] = set()
        per_child_missing: list[list[dict[str, Any]]] = []
        for child in active_children:
            c_keys, c_missing = _child_tmdb_cut_and_missing(child["definition"], section_type)
            for k in c_keys:
                if k not in seen_cut:
                    seen_cut.add(k)
                    union_cut_keys.append(k)
            union_identities.extend(_identities_from_cut_keys(c_keys))
            per_child_missing.append(c_missing)
        unique_missing = _round_robin_unique_missing(per_child_missing, section_type)
        if use_auto_add:
            missing_for_add = unique_missing[: auto_add_mod.MAX_BATCH]
            try:
                auto_add_mod.validate_enabled_block(
                    auto_add_mod.block_from_definition(normalized) or {},
                    section_type=section_type,
                )
                auto_add_summary = auto_add_mod.run_job(
                    recipe_id=recipe_id,
                    definition=normalized,
                    section_type=section_type,
                    missing_items=missing_for_add,
                    cut_keys=union_cut_keys,
                    previous_summary=previous_summary,
                    paused=False,
                    skip_prune=bool(paused_upcoming_children),
                )
            except auto_add_mod.AutoAddConfigError as exc:
                raise RecipeValidationError(str(exc)) from exc
    else:
        for child in active_children:
            base = _evaluate(child["definition"], section_ids[0], section_type, resolve=False)
            for row in base.get("rows") or []:
                ident = _row_membership_identity(row, section_type)
                if ident:
                    union_identities.append(ident)

    # Step 1b: Sync lookahead-exemption memberships and immediately materialize exempt Arr titles.
    aa_block = auto_add_mod.block_from_definition(normalized)
    prune_days = int(aa_block.get("prune_days") or 0) if (aa_block and aa_block.get("enabled")) else 0
    fetch_untrusted = bool(
        isinstance(auto_add_summary, dict) and auto_add_summary.get("fetch_untrusted")
    ) or bool(is_tmdb_set and active_children and not union_cut_keys)
    # Membership grace is held for paused children and Auto Add's untrusted fetch. An empty TMDB
    # union is covered by the time-bounded truncation guard inside sync_recipe_memberships, so a
    # list that truly became empty is not held forever (Plex cleanup above still stays guarded).
    auto_add_untrusted = bool(
        isinstance(auto_add_summary, dict) and auto_add_summary.get("fetch_untrusted")
    )
    hold_grace = bool(paused_upcoming_children) or auto_add_untrusted
    with session_scope() as session:
        sync_recipe_memberships(
            session,
            recipe_id=recipe_id,
            media_type=section_type,
            active_identities=union_identities,
            prune_days=prune_days,
            ignore_lookahead=ignore_lookahead,
            hold_grace=hold_grace,
        )
        session.commit()
    mat_result: Optional[dict[str, Any]] = None
    if ignore_lookahead and union_identities:
        mat_result = materialize_exempt_cut_titles(
            section_type,
            active_identities=union_identities,
            recipe_name=recipe_name,
        )

    # Step 2: Apply min_items Plex gate for building collections.
    evaluated: list[dict[str, Any]] = []
    for child in active_children:
        base = _evaluate(child["definition"], section_ids[0], section_type, resolve=False)
        if int(base["selected"] or 0) < min_items:
            continue
        evaluated.append(child)

    for sid in section_ids:
        previous = set(sets_mod.previous_managed_titles(set_cfg, previous_summary, sid))
        # Keep existing paused Upcoming collections untouched when Coming Soon is off.
        current_titles: set[str] = set(previous & paused_upcoming_titles)
        for child in evaluated:
            title = child["title"]
            value_label = str(child.get("value_label") or child.get("value") or "")
            current_titles.add(title)
            outcome = _evaluate(child["definition"], sid, section_type, resolve=True)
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
        if fetch_untrusted and stale:
            logger.warning(
                f"Collections: set {recipe_name!r} skipped stale Plex collection cleanup "
                f"(section={sid}, kept={len(stale)}) because TMDB fetch looked incomplete",
                extra={"emoji_type": "warning"},
            )
            active_titles_by_section[str(sid)] = sorted(current_titles | previous)
        else:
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
                    "limit": set_cfg.get("limit"),
                    "min_items": set_cfg.get("min_items"),
                    "instance_key": set_cfg.get("instance_key"),
                    "release_basis": set_cfg.get("release_basis"),
                    "region": set_cfg.get("region"),
                    "original_language": set_cfg.get("original_language"),
                    "upcoming_days": set_cfg.get("upcoming_days"),
                    "upcoming_release_type": set_cfg.get("upcoming_release_type"),
                    "managed_by_section": active_titles_by_section,
                }
            )
            stored["mode"] = "collection_set"
            stored["collection_set"] = stored_set
            stored["ignore_lookahead"] = ignore_lookahead
            stored["sources"] = [{"type": "catalog"}]
            recipe.definition = stored
            recipe.plex_collection_keys = keys_map
            session.commit()

    missing_keys = _missing_identity_keys(unique_missing) if unique_missing else []
    summary: dict[str, Any] = {
        "status": "ok",
        "mode": "collection_set",
        "tmdb_candidates": None,
        "matched_in_catalog": selected_total,
        "after_filters": selected_total,
        "pinned_in": 0,
        "pinned_out": 0,
        "selected": selected_total,
        "in_target_library": in_library_total,
        "unresolved": unresolved_total,
        "missing_from_arr_count": len(unique_missing),
        "missing_from_arr_new": _new_missing_count(missing_keys, previous_summary) if unique_missing else None,
        "missing_from_arr_keys": missing_keys,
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
    }
    if auto_add_summary is not None:
        summary["auto_add"] = auto_add_summary
    if (
        post_mat_followup is not None
        and isinstance(mat_result, dict)
        and int(mat_result.get("created") or 0) > 0
        and unresolved_total > 0
        and mat_result.get("expected_provider_key_groups")
        and mat_result.get("since_epoch") is not None
    ):
        post_mat_followup["expected_provider_key_groups"] = list(
            mat_result["expected_provider_key_groups"]
        )
        post_mat_followup["since_epoch"] = int(mat_result["since_epoch"])
    logger.info(
        f"Collections: set {recipe_name!r} synced "
        f"(category={set_cfg['category']}, collections={len(evaluated)}, "
        f"libraries={len(section_ids)}, selected={selected_total}, "
        f"added={synced_added}, removed={synced_removed}, stale_deleted={len(removed_titles)})",
        extra={"emoji_type": "info"},
    )
    return summary


_POST_MAT_INITIAL_DELAY_SECONDS = 3.0
_POST_MAT_POLL_INTERVAL_SECONDS = 4.0
_POST_MAT_MAX_WAIT_SECONDS = 75.0
_post_mat_waiters_lock = threading.Lock()
_post_mat_waiters: dict[int, threading.Event] = {}


def _cancel_post_materialization_waiter(recipe_id: int) -> None:
    """Cancel any pending post-materialization follow-up waiter for ``recipe_id``."""
    with _post_mat_waiters_lock:
        ev = _post_mat_waiters.pop(int(recipe_id), None)
    if ev is not None:
        ev.set()


def _count_matched_provider_groups(groups: list[list[str]], found_keys: set[str]) -> int:
    matched = 0
    for group in groups:
        if any(k in found_keys for k in group):
            matched += 1
    return matched


def _run_post_materialization_followup_loop(
    recipe_id: int,
    *,
    section_ids: list[int],
    section_type: str,
    expected_provider_key_groups: list[list[str]],
    since_epoch: int,
    recipe_name: str,
    cancel_event: threading.Event,
) -> str:
    """Wait until Plex indexes newly created placeholders (via addedAt>=), then re-sync once."""
    started = time.monotonic()
    total_expected = len(expected_provider_key_groups)
    if total_expected <= 0 or not section_ids:
        return "noop"

    if cancel_event.wait(_POST_MAT_INITIAL_DELAY_SECONDS):
        return "cancelled"

    deadline = started + _POST_MAT_MAX_WAIT_SECONDS
    best_found = 0
    try:
        while not cancel_event.is_set():
            # Union across all target sections so multi-library recipes (e.g. Movies +
            # Placeholder Movies) complete as soon as every new placeholder appears in at
            # least one library instead of waiting for the full timeout.
            union_found_keys: set[str] = set()
            for sid in section_ids:
                try:
                    found_keys = plex_collections.find_provider_keys_added_since(
                        int(sid), section_type, int(since_epoch)
                    )
                except Exception as exc:
                    logger.debug(
                        f"Collections: post-materialization Plex poll failed recipe={recipe_id} section={sid}: {exc}",
                        extra={"emoji_type": "debug"},
                    )
                    continue
                union_found_keys.update(found_keys)

            matched = _count_matched_provider_groups(expected_provider_key_groups, union_found_keys)
            if matched > best_found:
                best_found = matched
            if matched >= total_expected:
                break

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if cancel_event.wait(min(_POST_MAT_POLL_INTERVAL_SECONDS, remaining)):
                return "cancelled"
    finally:
        with _post_mat_waiters_lock:
            if _post_mat_waiters.get(int(recipe_id)) is cancel_event:
                _post_mat_waiters.pop(int(recipe_id), None)

    if cancel_event.is_set():
        return "cancelled"

    elapsed = time.monotonic() - started
    if best_found > 0:
        logger.info(
            f"Collections: post-materialization follow-up sync for {recipe_name!r} "
            f"(recipe={recipe_id}, visible={best_found}/{total_expected}, elapsed={elapsed:.1f}s)",
            extra={"emoji_type": "info"},
        )
        try:
            run_recipe(int(recipe_id), allow_post_materialization_followup=False)
            return "synced"
        except Exception as exc:
            logger.warning(
                f"Collections: post-materialization follow-up sync failed for {recipe_name!r} (recipe={recipe_id}): {exc}",
                extra={"emoji_type": "warning"},
            )
            return "error"

    logger.info(
        f"Collections: post-materialization follow-up for {recipe_name!r} "
        f"(recipe={recipe_id}) timed out after {elapsed:.1f}s with 0/{total_expected} "
        f"new items visible in Plex; next sync will pick them up",
        extra={"emoji_type": "info"},
    )
    return "timeout"


def _schedule_post_materialization_followup(
    recipe_id: int,
    *,
    section_ids: list[int],
    section_type: str,
    expected_provider_key_groups: list[list[str]],
    since_epoch: int,
    recipe_name: str,
) -> None:
    """Spawn a deduplicated background waiter that re-syncs once Plex scans new placeholders."""
    cancel_event = threading.Event()
    with _post_mat_waiters_lock:
        prev = _post_mat_waiters.get(int(recipe_id))
        if prev is not None:
            prev.set()
        _post_mat_waiters[int(recipe_id)] = cancel_event

    logger.info(
        f"Collections: waiting for Plex to index {len(expected_provider_key_groups)} new placeholder(s) "
        f"before follow-up sync of {recipe_name!r} (recipe={recipe_id})",
        extra={"emoji_type": "info"},
    )
    t = threading.Thread(
        target=_run_post_materialization_followup_loop,
        args=(int(recipe_id),),
        kwargs={
            "section_ids": [int(s) for s in section_ids],
            "section_type": str(section_type),
            "expected_provider_key_groups": list(expected_provider_key_groups),
            "since_epoch": int(since_epoch),
            "recipe_name": str(recipe_name),
            "cancel_event": cancel_event,
        },
        name=f"collection-post-mat-{int(recipe_id)}",
        daemon=True,
    )
    t.start()


_RECIPE_RUN_LOCKS: dict[int, threading.Lock] = {}
_RECIPE_RUN_LOCKS_GUARD = threading.Lock()


def _recipe_run_lock(recipe_id: int) -> threading.Lock:
    with _RECIPE_RUN_LOCKS_GUARD:
        lock = _RECIPE_RUN_LOCKS.get(int(recipe_id))
        if lock is None:
            lock = threading.Lock()
            _RECIPE_RUN_LOCKS[int(recipe_id)] = lock
        return lock


def run_recipe(
    recipe_id: int,
    *,
    allow_post_materialization_followup: bool = True,
) -> dict[str, Any]:
    """Execute one recipe end-to-end and persist its run summary.

    Only one run per recipe at a time: a manual Run now that overlaps a scheduled run (or a
    second click) returns ``skipped`` instead of racing the same Plex collection and ledger.
    """
    lock = _recipe_run_lock(int(recipe_id))
    if not lock.acquire(blocking=False):
        logger.info(
            f"Collections: recipe #{recipe_id} is already running; skipping overlapping run",
            extra={"emoji_type": "info"},
        )
        return {"status": "skipped", "reason": "already_running"}
    try:
        return _run_recipe_locked(
            int(recipe_id),
            allow_post_materialization_followup=allow_post_materialization_followup,
        )
    finally:
        lock.release()


def _run_recipe_locked(
    recipe_id: int,
    *,
    allow_post_materialization_followup: bool = True,
) -> dict[str, Any]:
    _cancel_post_materialization_waiter(int(recipe_id))
    # Clear stale Plex section listing/index caches at the start of every recipe run so a new
    # Run now or scheduled run always sees recently scanned items, while sub-collections inside
    # a single Collection Set run still share one fresh section listing.
    try:
        plex_collections.invalidate_plex_collection_caches()
    except Exception:
        pass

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
    post_mat_followup: dict[str, Any] = {}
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
                post_mat_followup=post_mat_followup,
            )
        elif (
            not bool(definition.get("ignore_lookahead"))
            and tmdb_client.global_upcoming_lookahead_days() == 0
            and _definition_is_upcoming_only(definition)
        ):
            use_auto_add = auto_add_mod.auto_add_enabled(definition)
            paused_auto_add = (
                auto_add_mod.run_job(
                    recipe_id=recipe_id,
                    definition=definition,
                    section_type=section_type,
                    missing_items=[],
                    cut_keys=[],
                    previous_summary=previous_summary,
                    paused=True,
                )
                if use_auto_add
                else None
            )
            summary = {
                "status": "paused",
                "reason": "coming_soon_disabled",
            }
            if paused_auto_add is not None:
                summary["auto_add"] = paused_auto_add
            logger.info(
                f"Collections recipe #{recipe_id} ({recipe_name}) paused: Coming Soon lookahead is off",
                extra={"emoji_type": "info"},
            )
        else:
            from services.collections.membership import (
                materialize_exempt_cut_titles,
                sync_recipe_memberships,
            )

            placeholders_summary: Optional[dict[str, Any]] = None
            auto_add_summary: Optional[dict[str, Any]] = None
            candidates_override: Optional[list[dict[str, Any]]] = None
            normalized = validate_definition(definition, section_type=section_type)
            ignore_lookahead = bool(normalized.get("ignore_lookahead"))
            use_auto_add = auto_add_mod.auto_add_enabled(normalized)
            media_type = _media_type_for_section(section_type)
            external_candidates = _gather_source_candidates(
                normalized["sources"],
                media_type,
                tmdb_genre_ids=tmdb_genre_ids_from_filters(normalized["filters"]),
                ignore_lookahead=ignore_lookahead,
            )
            if external_candidates is not None:
                candidates_override = external_candidates

            # Build active cut identities for lookahead-exemption membership before materializing.
            active_identities: list[dict[str, Any]] = []
            cut_keys: list[str] = []
            if external_candidates is not None:
                limit = normalized.get("limit")
                cap = min(int(limit), MAX_COLLECTION_ITEMS) if limit else MISSING_FROM_ARR_CAP
                genre_map = _tmdb_genre_map(media_type)
                cut_items = _candidate_cut(
                    external_candidates,
                    section_type,
                    filters=normalized["filters"],
                    pins=normalized["pins"],
                    genre_map=genre_map,
                    cap=cap,
                    sort=normalized["sort"],
                    sort_provider=normalized.get("sort_provider"),
                )
                active_identities = [
                    {
                        "tmdb_id": c.get("tmdb_id"),
                        "tvdb_id": c.get("tvdb_id"),
                        "imdb_id": c.get("imdb_id"),
                    }
                    for c in cut_items
                ]
                cut_keys = _missing_identity_keys(active_identities)
            else:
                pre_eval = _evaluate(
                    normalized,
                    section_ids[0],
                    section_type,
                    resolve=False,
                    candidates_override=candidates_override,
                )
                for row in pre_eval.get("rows") or []:
                    ident = _row_membership_identity(row, section_type)
                    if ident:
                        active_identities.append(ident)
                # Catalog-backed cut: Auto Add needs the real cut keys too, otherwise titles
                # still on the list look "missing" and can be pruned after the grace period.
                cut_keys = _missing_identity_keys(active_identities)

            if use_auto_add:
                pre_primary = _evaluate(
                    normalized,
                    section_ids[0],
                    section_type,
                    resolve=False,
                    candidates_override=candidates_override,
                )
                limit = normalized.get("limit")
                cap = min(int(limit), MAX_COLLECTION_ITEMS) if limit else MISSING_FROM_ARR_CAP
                missing_for_add = list(pre_primary.get("missing_from_arr") or [])[: min(cap, auto_add_mod.MAX_BATCH)]
                try:
                    auto_add_mod.validate_enabled_block(
                        auto_add_mod.block_from_definition(normalized) or {},
                        section_type=section_type,
                    )
                    auto_add_summary = auto_add_mod.run_job(
                        recipe_id=recipe_id,
                        definition=normalized,
                        section_type=section_type,
                        missing_items=missing_for_add,
                        cut_keys=cut_keys,
                        previous_summary=previous_summary,
                        paused=False,
                    )
                except auto_add_mod.AutoAddConfigError as exc:
                    raise RecipeValidationError(str(exc)) from exc

            aa_block = auto_add_mod.block_from_definition(normalized)
            prune_days = int(aa_block.get("prune_days") or 0) if (aa_block and aa_block.get("enabled")) else 0
            hold_grace = bool(
                isinstance(auto_add_summary, dict) and auto_add_summary.get("fetch_untrusted")
            )
            with session_scope() as session:
                sync_recipe_memberships(
                    session,
                    recipe_id=recipe_id,
                    media_type=section_type,
                    active_identities=active_identities,
                    prune_days=prune_days,
                    ignore_lookahead=ignore_lookahead,
                    hold_grace=hold_grace,
                )
                session.commit()
            mat_result: Optional[dict[str, Any]] = None
            if ignore_lookahead and active_identities:
                mat_result = materialize_exempt_cut_titles(
                    section_type,
                    active_identities=active_identities,
                    recipe_name=recipe_name,
                )

            primary = _evaluate(
                normalized,
                section_ids[0],
                section_type,
                resolve=True,
                candidates_override=candidates_override,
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
                        candidates_override=candidates_override,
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
                "matched_in_catalog": primary["matched_in_catalog"],
                "after_filters": primary["after_filters"],
                "pinned_in": primary["pinned_in"],
                "pinned_out": primary["pinned_out"],
                "selected": primary["selected"],
                "in_target_library": in_library_total,
                "unresolved": unresolved_total,
                "missing_from_arr_count": missing_count,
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
            if auto_add_summary is not None:
                summary["auto_add"] = auto_add_summary
            if placeholders_summary is not None:
                summary["placeholders"] = placeholders_summary
                logger.info(
                    f"Collections: recipe {recipe_name!r} placeholders "
                    f"(created={placeholders_summary.get('created', 0)}, "
                    f"removed={placeholders_summary.get('removed', 0)}, "
                    f"members={placeholders_summary.get('members', 0)})",
                    extra={"emoji_type": "info"},
                )
            if (
                isinstance(mat_result, dict)
                and int(mat_result.get("created") or 0) > 0
                and unresolved_total > 0
                and mat_result.get("expected_provider_key_groups")
                and mat_result.get("since_epoch") is not None
            ):
                post_mat_followup["expected_provider_key_groups"] = list(
                    mat_result["expected_provider_key_groups"]
                )
                post_mat_followup["since_epoch"] = int(mat_result["since_epoch"])
            logger.info(
                f"Collections: recipe {recipe_name!r} synced "
                f"(selected={primary['selected']}, libraries={len(section_ids)}, "
                f"in_library={in_library_total}, added={synced_added}, removed={synced_removed})",
                extra={"emoji_type": "info"},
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
            if summary.get("status") != "paused":
                # A paused run did no work; stamping last_run_at would push the next real
                # run out by a full interval once Coming Soon is turned back on.
                recipe.last_run_at = datetime.now(timezone.utc)
            summary = _carry_auto_add_ledger(recipe.last_run_summary, summary)
            recipe.last_run_summary = summary
            if summary.get("status") == "ok" and not sets_mod.is_collection_set_definition(definition):
                recipe.plex_collection_keys = keys_map
            session.commit()

    if (
        allow_post_materialization_followup
        and summary.get("status") == "ok"
        and post_mat_followup.get("expected_provider_key_groups")
        and post_mat_followup.get("since_epoch") is not None
    ):
        _schedule_post_materialization_followup(
            recipe_id,
            section_ids=section_ids,
            section_type=section_type,
            expected_provider_key_groups=list(post_mat_followup["expected_provider_key_groups"]),
            since_epoch=int(post_mat_followup["since_epoch"]),
            recipe_name=recipe_name,
        )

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


def _carry_auto_add_ledger(previous_summary: Any, summary: dict[str, Any]) -> dict[str, Any]:
    """Keep the prior Auto Add ledger when a run/inactive pass writes a summary without one.

    Failed runs, seasonal keep/clear/delete and Auto Add being switched off all replace
    ``last_run_summary``. Dropping ``auto_add`` would erase the ledger (grace clocks,
    owned titles) and the active cut that sibling recipes read for prune protection.
    """
    if not isinstance(summary, dict) or isinstance(summary.get("auto_add"), dict):
        return summary
    if isinstance(previous_summary, dict) and isinstance(previous_summary.get("auto_add"), dict):
        summary["auto_add"] = dict(previous_summary["auto_add"])
    return summary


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
            summary = _carry_auto_add_ledger(recipe.last_run_summary, summary)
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
            summary = _carry_auto_add_ledger(recipe.last_run_summary, summary)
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
        status = summary.get("status")
        if status == "ok":
            results["ok"] += 1
        elif status in ("paused", "skipped"):
            # Paused (Coming Soon off) or an overlapping run: intentional, not a failure.
            results["skipped"] += 1
        else:
            results["failed"] += 1
    return results
