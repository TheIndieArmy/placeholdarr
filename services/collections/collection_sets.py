"""Collection Sets: one config → N catalog-driven Plex collections.

Categories (v1):
- genre, decade, content_rating — catalog metadata shelves
- tag — one collection per Radarr/Sonarr tag (browsing buckets)
- release_timing — Upcoming / released this week|month|year|decade (shared release-date basis)
"""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import text

from services import list_sources
from services.postgres.db import session_scope

SET_CATEGORIES = (
    "genre",
    "decade",
    "content_rating",
    "tag",
    "release_timing",
    "tmdb_charts",
    "tmdb_genre",
    "tmdb_studio",
)
TMDB_SET_CATEGORIES = ("tmdb_charts", "tmdb_genre", "tmdb_studio")
# Back-compat alias for older imports / call sites.
SET_DIMENSIONS = SET_CATEGORIES
SET_SELECTION_MODES = ("all", "include", "exclude")

DEFAULT_TITLE_PATTERNS = {
    "genre": "Genre · {value}",
    "decade": "Decade · {value}",
    "content_rating": "Rated · {value}",
    "tag": "Tag · {value}",
    "release_timing": "{value}",
    "tmdb_charts": "{value}",
    "tmdb_genre": "{value}",
    "tmdb_studio": "{value}",
}

CATEGORY_LABELS = {
    "genre": "Genre",
    "decade": "Decade",
    "content_rating": "Content rating",
    "tag": "Tag",
    "release_timing": "Release timing",
    "tmdb_charts": "TMDB Charts",
    "tmdb_genre": "TMDB Genre",
    "tmdb_studio": "TMDB Studio / Network",
}
DIMENSION_LABELS = CATEGORY_LABELS

TMDB_CHART_PRESETS_MOVIE = (
    ("trending_day", "Trending Today"),
    ("trending_week", "Trending This Week"),
    ("popular", "Popular Movies"),
    ("top_rated", "Top Rated Movies"),
    ("upcoming", "Upcoming Movies"),
)
TMDB_CHART_PRESETS_SHOW = (
    ("trending_day", "Trending Today"),
    ("trending_week", "Trending This Week"),
    ("popular", "Popular TV"),
    ("top_rated", "Top Rated TV"),
    ("upcoming", "On the Air"),
)
TMDB_CHART_IDS = ("trending_day", "trending_week", "popular", "top_rated", "upcoming")

CURATED_TMDB_STUDIOS: tuple[tuple[int, str], ...] = (
    (41077, "A24"),
    (3, "Pixar"),
    (420, "Marvel Studios"),
    (2, "Walt Disney Pictures"),
    (174, "Warner Bros. Pictures"),
    (33, "Universal Pictures"),
    (5, "Columbia Pictures"),
    (4, "Paramount Pictures"),
    (1632, "Lionsgate"),
    (3172, "Blumhouse Productions"),
    (521, "DreamWorks Animation"),
    (10342, "Studio Ghibli"),
    (90733, "Neon"),
    (127928, "20th Century Studios"),
    (127929, "Searchlight Pictures"),
    (14, "Miramax"),
    (12, "New Line Cinema"),
    (34, "Sony Pictures"),
)

CURATED_TMDB_NETWORKS: tuple[tuple[int, str], ...] = (
    (49, "HBO"),
    (213, "Netflix"),
    (2552, "Apple TV+"),
    (2739, "Disney+"),
    (1024, "Prime Video"),
    (453, "Hulu"),
    (88, "FX"),
    (174, "AMC"),
    (67, "Showtime"),
    (3353, "Peacock"),
    (4330, "Paramount+"),
    (6783, "Max"),
    (318, "Starz"),
    (6, "NBC"),
    (16, "CBS"),
    (2, "ABC"),
    (19, "Fox"),
    (4, "BBC One"),
    (80, "Adult Swim"),
    (1112, "Crunchyroll"),
)


def is_tmdb_category(category: str | None) -> bool:
    return str(category or "").strip().lower() in TMDB_SET_CATEGORIES


def tmdb_chart_presets(section_type: str | None) -> tuple[tuple[str, str], ...]:
    return TMDB_CHART_PRESETS_SHOW if section_type == "show" else TMDB_CHART_PRESETS_MOVIE


def parse_studio_value(raw: str) -> tuple[int, str]:
    """Parse '41077:A24' (or curated id/name) into (tmdb_id, display_name)."""
    text_val = str(raw or "").strip()
    if ":" in text_val:
        head, tail = text_val.split(":", 1)
        try:
            cid = int(head.strip())
            label = tail.strip()
            if cid > 0 and label:
                return cid, label
        except ValueError:
            pass
    low = text_val.lower()
    for cid, name in (*CURATED_TMDB_STUDIOS, *CURATED_TMDB_NETWORKS):
        if low == str(cid) or low == name.lower():
            return cid, name
    raise CollectionSetValidationError(f"invalid TMDB studio/network value: {raw!r}")

# Preset time windows (not discovered from the catalog).
RELEASE_TIMING_PRESETS = (
    ("upcoming", "Upcoming"),
    ("this_week", "Released this week"),
    ("this_month", "Released this month"),
    ("this_year", "Released this year"),
    ("this_decade", "Released this decade"),
)

MOVIE_RELEASE_BASES = ("theater", "digital", "physical")
SHOW_RELEASE_BASES = ("premiered", "latest_episode", "latest_season")
RELEASE_TIMING_DAYS = {
    "this_week": 7,
    "this_month": 30,
    "this_year": 365,
    "this_decade": 3650,
}


class CollectionSetValidationError(ValueError):
    pass


def _read_category(raw: dict[str, Any]) -> str:
    """Canonical field is category; accept legacy dimension / facet keys."""
    return str(raw.get("category") or raw.get("dimension") or raw.get("facet") or "").strip().lower()


def is_collection_set_definition(definition: Any) -> bool:
    if not isinstance(definition, dict):
        return False
    mode = str(definition.get("mode") or "").strip().lower()
    if mode in ("collection_set", "set"):
        return True
    block = definition.get("collection_set")
    return isinstance(block, dict) and bool(_read_category(block))


def default_title_pattern(category: str) -> str:
    return DEFAULT_TITLE_PATTERNS.get(category, "{value}")


def format_collection_title(pattern: str, *, category: str, value: str, dimension: str | None = None) -> str:
    cat = category or (dimension or "")
    cat_label = CATEGORY_LABELS.get(cat, cat)
    text_pat = (pattern or default_title_pattern(cat)).strip() or default_title_pattern(cat)
    return (
        text_pat.replace("{value}", value)
        .replace("{category}", cat_label)
        .replace("{dimension}", cat_label)  # legacy title-pattern token
        .strip()
    )


def decade_label(year: int) -> str:
    start = (int(year) // 10) * 10
    return f"{start}s"


def decade_bounds(label: str) -> tuple[int, int]:
    """Parse '1990s' → (1990, 1999)."""
    raw = str(label or "").strip().lower().rstrip("s")
    try:
        start = int(raw)
    except ValueError as exc:
        raise CollectionSetValidationError(f"invalid decade value: {label!r}") from exc
    if start < 1800 or start > 2100:
        raise CollectionSetValidationError(f"decade out of range: {label!r}")
    return start, start + 9


def default_release_basis(section_type: str | None) -> str:
    return "premiered" if section_type == "show" else "theater"


def allowed_release_bases(section_type: str | None) -> tuple[str, ...]:
    if section_type == "show":
        return SHOW_RELEASE_BASES
    if section_type == "movie":
        return MOVIE_RELEASE_BASES
    # Untyped validation (definition-only) accepts either library's bases.
    return (*MOVIE_RELEASE_BASES, *SHOW_RELEASE_BASES)


def validate_collection_set_block(
    raw: Any,
    *,
    section_type: str | None = None,
    ignore_lookahead: bool = False,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CollectionSetValidationError("collection_set config must be an object")

    category = _read_category(raw)
    if category == "certification":
        category = "content_rating"
    if category == "release_lane":
        category = "release_timing"
    if category not in SET_CATEGORIES:
        raise CollectionSetValidationError(
            f"collection_set category must be one of {', '.join(SET_CATEGORIES)}"
        )

    selection_mode = str(raw.get("selection_mode") or "all").strip().lower()
    if selection_mode not in SET_SELECTION_MODES:
        raise CollectionSetValidationError(
            f"collection_set selection_mode must be one of {', '.join(SET_SELECTION_MODES)}"
        )

    values_raw = raw.get("values") or []
    if not isinstance(values_raw, list):
        raise CollectionSetValidationError("collection_set values must be a list")
    values: list[str] = []
    seen: set[str] = set()
    preset_ids = {key for key, _ in RELEASE_TIMING_PRESETS}
    preset_labels = {label.lower(): key for key, label in RELEASE_TIMING_PRESETS}
    chart_ids = set(TMDB_CHART_IDS)
    chart_labels = {
        label.lower(): key
        for key, label in (*TMDB_CHART_PRESETS_MOVIE, *TMDB_CHART_PRESETS_SHOW)
    }
    for entry in values_raw:
        label = str(entry or "").strip()
        if not label:
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        if category == "decade":
            label = decade_label(decade_bounds(label)[0])
        elif category == "release_timing":
            if key in preset_ids:
                label = key
            elif key in preset_labels:
                label = preset_labels[key]
            else:
                raise CollectionSetValidationError(f"unknown release timing preset: {entry!r}")
        elif category == "tmdb_charts":
            if key in chart_ids:
                label = key
            elif key in chart_labels:
                label = chart_labels[key]
            else:
                raise CollectionSetValidationError(f"unknown TMDB chart preset: {entry!r}")
        elif category == "tmdb_studio":
            cid, cname = parse_studio_value(label)
            label = f"{cid}:{cname}"
        values.append(label)
    if selection_mode == "include" and not values:
        raise CollectionSetValidationError("include mode requires at least one value")

    title_pattern = str(raw.get("title_pattern") or default_title_pattern(category)).strip()
    if "{value}" not in title_pattern:
        raise CollectionSetValidationError("title_pattern must include {value}")

    sort = raw.get("sort")
    if sort is not None and str(sort).strip():
        sort = str(sort).strip()
    else:
        sort = "popularity" if is_tmdb_category(category) else "title"

    limit = raw.get("limit")
    if limit is not None:
        try:
            limit = int(limit)
        except (TypeError, ValueError) as exc:
            raise CollectionSetValidationError("collection_set limit must be an integer") from exc
        if limit < 1:
            raise CollectionSetValidationError("collection_set limit must be >= 1")

    min_items = raw.get("min_items", 1)
    try:
        min_items = int(min_items)
    except (TypeError, ValueError) as exc:
        raise CollectionSetValidationError("min_items must be an integer") from exc
    if min_items < 0:
        raise CollectionSetValidationError("min_items must be >= 0")

    instance_key = str(raw.get("instance_key") or "").strip()
    if category == "tag" and not instance_key:
        raise CollectionSetValidationError("tag category requires an instance_key")

    release_basis = str(raw.get("release_basis") or "").strip().lower() or None
    if category == "release_timing":
        allowed = allowed_release_bases(section_type)
        if not release_basis:
            release_basis = default_release_basis(section_type)
        if release_basis not in allowed:
            raise CollectionSetValidationError(
                f"release_basis must be one of {', '.join(allowed)} for this library type"
            )
    else:
        release_basis = None

    region: str | None = None
    original_language: str | None = None
    upcoming_days: int | None = None
    upcoming_release_type: str | None = None
    if is_tmdb_category(category):
        raw_reg = str(raw.get("region") or "").strip().upper()
        if raw_reg and raw_reg != "ALL":
            if len(raw_reg) != 2 or not raw_reg.isalpha():
                raise CollectionSetValidationError("region must be a two-letter ISO code or ALL")
            region = raw_reg
        raw_lang = str(raw.get("original_language") or "").strip().lower()
        if raw_lang and raw_lang != "all":
            if len(raw_lang) != 2 or not raw_lang.isalpha():
                raise CollectionSetValidationError("original_language must be a two-letter ISO code or empty")
            original_language = raw_lang
    if category == "tmdb_charts":
        from services import tmdb_client

        raw_days = raw.get("upcoming_days")
        if raw_days is not None and str(raw_days).strip() != "":
            try:
                upcoming_days = int(raw_days)
            except (TypeError, ValueError) as exc:
                raise CollectionSetValidationError("upcoming_days must be an integer") from exc
            if upcoming_days < 1 or upcoming_days > 3650:
                raise CollectionSetValidationError("upcoming_days must be between 1 and 3650")
            if not ignore_lookahead:
                global_lookahead = tmdb_client.global_upcoming_lookahead_days()
                if global_lookahead > 0 and upcoming_days >= global_lookahead:
                    # Only persist a narrowing override; values >= global follow global.
                    upcoming_days = None
        if section_type == "show":
            raw_rtype = str(raw.get("upcoming_release_type") or "").strip().lower()
            if raw_rtype in ("air_date", "premiered"):
                upcoming_release_type = raw_rtype
            elif raw_rtype:
                upcoming_release_type = "air_date"
        else:
            # Movies always derive TMDB with_release_type from global PREFERRED_MOVIE_DATE_TYPE.
            upcoming_release_type = None

    managed = raw.get("managed_by_section")
    managed_by_section: dict[str, list[str]] = {}
    if isinstance(managed, dict):
        for sid, titles in managed.items():
            if not isinstance(titles, list):
                continue
            cleaned = [str(t).strip() for t in titles if str(t or "").strip()]
            if cleaned:
                managed_by_section[str(sid)] = cleaned

    return {
        "category": category,
        "selection_mode": selection_mode,
        "values": values,
        "title_pattern": title_pattern,
        "sort": sort,
        "limit": limit,
        "min_items": min_items,
        "instance_key": instance_key or None,
        "release_basis": release_basis,
        "region": region,
        "original_language": original_language,
        "upcoming_days": upcoming_days,
        "upcoming_release_type": upcoming_release_type,
        "managed_by_section": managed_by_section,
    }


def discover_category_values(
    section_type: str,
    category: str,
    *,
    instance_key: str | None = None,
) -> list[dict[str, str]]:
    """Return [{id, label}] for picker / expand. id is what we store in values."""
    if section_type not in ("movie", "show"):
        raise CollectionSetValidationError(f"unknown section type: {section_type!r}")

    if category == "genre":
        if section_type == "movie":
            sql = text(
                "SELECT DISTINCT genre "
                "FROM movie, jsonb_array_elements_text(radarr_genres::jsonb) AS genre "
                "WHERE is_deleted = false AND radarr_genres IS NOT NULL "
                "ORDER BY genre"
            )
        else:
            sql = text(
                "SELECT DISTINCT genre "
                "FROM series, jsonb_array_elements_text(sonarr_genres::jsonb) AS genre "
                "WHERE is_deleted = false AND sonarr_genres IS NOT NULL "
                "ORDER BY genre"
            )
        with session_scope() as session:
            return [{"id": str(row[0]), "label": str(row[0])} for row in session.execute(sql) if row[0]]

    if category == "content_rating":
        if section_type == "movie":
            sql = text(
                "SELECT DISTINCT radarr_certification AS cert "
                "FROM movie WHERE is_deleted = false "
                "AND radarr_certification IS NOT NULL AND TRIM(radarr_certification) <> '' "
                "ORDER BY cert"
            )
        else:
            sql = text(
                "SELECT DISTINCT sonarr_certification AS cert "
                "FROM series WHERE is_deleted = false "
                "AND sonarr_certification IS NOT NULL AND TRIM(sonarr_certification) <> '' "
                "ORDER BY cert"
            )
        with session_scope() as session:
            out = []
            for row in session.execute(sql):
                if not row[0] or not str(row[0]).strip():
                    continue
                label = str(row[0]).strip()
                out.append({"id": label, "label": label})
            return out

    if category == "decade":
        if section_type == "movie":
            sql = text(
                "SELECT DISTINCT year FROM movie "
                "WHERE is_deleted = false AND year IS NOT NULL AND year >= 1800 AND year <= 2100 "
                "ORDER BY year"
            )
        else:
            sql = text(
                "SELECT DISTINCT year FROM series "
                "WHERE is_deleted = false AND year IS NOT NULL AND year >= 1800 AND year <= 2100 "
                "ORDER BY year"
            )
        with session_scope() as session:
            years = [int(row[0]) for row in session.execute(sql) if row[0] is not None]
        labels = sorted({decade_label(y) for y in years}, key=lambda s: int(s.rstrip("s")))
        return [{"id": lab, "label": lab} for lab in labels]

    if category == "tag":
        if not instance_key:
            raise CollectionSetValidationError("tag category requires an instance_key")
        arr_type = "radarr" if section_type == "movie" else "sonarr"
        try:
            tags = list_sources.fetch_arr_tags(instance_key, arr_type)
        except list_sources.ListSourceError as exc:
            raise CollectionSetValidationError(str(exc)) from exc
        return [{"id": str(t["id"]), "label": str(t["label"])} for t in tags]

    if category == "release_timing":
        return [{"id": key, "label": label} for key, label in RELEASE_TIMING_PRESETS]

    if category == "tmdb_charts":
        return [{"id": key, "label": label} for key, label in tmdb_chart_presets(section_type)]

    if category == "tmdb_genre":
        from services import tmdb_client

        if not tmdb_client.tmdb_configured():
            return []
        media_type = "movie" if section_type == "movie" else "tv"
        try:
            genres = tmdb_client.fetch_genres(media_type)
        except tmdb_client.TmdbError:
            return []
        return [{"id": str(g["id"]), "label": str(g["name"])} for g in genres if g.get("id") and g.get("name")]

    if category == "tmdb_studio":
        curated = CURATED_TMDB_STUDIOS if section_type == "movie" else CURATED_TMDB_NETWORKS
        return [{"id": f"{cid}:{name}", "label": name} for cid, name in curated]

    raise CollectionSetValidationError(f"unknown collection_set category: {category!r}")


# Back-compat alias.
discover_dimension_values = discover_category_values


def select_active_values(
    discovered: list[dict[str, str]],
    *,
    selection_mode: str,
    values: list[str],
    category: str = "",
) -> list[dict[str, str]]:
    by_id = {d["id"].lower(): d for d in discovered}
    by_label = {d["label"].lower(): d for d in discovered}
    selected_keys = {v.lower() for v in values}

    if selection_mode == "all":
        return list(discovered)

    if selection_mode == "include":
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        # Preserve discovered order for preset charts; custom values follow.
        order_index = {d["id"].lower(): idx for idx, d in enumerate(discovered)}
        for raw in values:
            key = raw.lower()
            hit = by_id.get(key) or by_label.get(key)
            if hit and hit["id"].lower() not in seen:
                out.append(hit)
                seen.add(hit["id"].lower())
            elif key not in seen:
                if category == "tmdb_studio" and ":" in raw:
                    cid, cname = parse_studio_value(raw)
                    out.append({"id": f"{cid}:{cname}", "label": cname})
                else:
                    out.append({"id": raw, "label": raw})
                seen.add(key)
        if category == "tmdb_charts":
            return sorted(out, key=lambda d: order_index.get(d["id"].lower(), 999))
        return sorted(out, key=lambda d: d["label"].lower())

    return [
        d
        for d in discovered
        if d["id"].lower() not in selected_keys and d["label"].lower() not in selected_keys
    ]


def _release_timing_filter(value_id: str, release_basis: str) -> dict[str, Any]:
    if value_id == "upcoming":
        return {"field": "release_window", "op": "upcoming", "basis": release_basis}
    days = RELEASE_TIMING_DAYS.get(value_id)
    if days is None:
        raise CollectionSetValidationError(f"unknown release timing preset: {value_id!r}")
    return {"field": "release_window", "op": "within_past", "value": days, "basis": release_basis}


def _tmdb_source_limit(limit: int | None) -> int:
    eff = int(limit) if limit and int(limit) > 0 else 20
    return max(40, min(eff * 2, 200))


def category_filter_or_source(
    category: str,
    value_id: str,
    value_label: str,
    *,
    section_type: str,
    instance_key: str | None,
    limit: int | None,
    sort: str,
    release_basis: str | None = None,
    region: str | None = None,
    original_language: str | None = None,
    upcoming_days: int | None = None,
    upcoming_release_type: str | None = None,
) -> dict[str, Any]:
    """Build a child recipe definition for one category value."""
    if category == "tag":
        try:
            tag_id = int(value_id)
        except (TypeError, ValueError) as exc:
            raise CollectionSetValidationError(f"invalid tag id: {value_id!r}") from exc
        if not instance_key:
            raise CollectionSetValidationError("tag category requires an instance_key")
        return {
            "sources": [
                {
                    "type": "arr_tag",
                    "instance_key": instance_key,
                    "tag_id": tag_id,
                    "limit": limit or 500,
                }
            ],
            "filters": [],
            "limit": limit,
            "sort": sort or "title",
            "sort_provider": None,
            "pins": {"include": [], "exclude": []},
        }

    reg_arg = str(region or "").strip().upper()
    if reg_arg == "ALL":
        reg_arg = ""
    lang_arg = str(original_language or "").strip().lower()
    if lang_arg == "all":
        lang_arg = ""
    has_locale = bool(reg_arg or lang_arg)

    if category == "tmdb_charts":
        from datetime import date

        eff_limit = int(limit) if limit and int(limit) > 0 else 20
        fetch_lim = _tmdb_source_limit(eff_limit)
        chart_id = str(value_id or "").strip().lower()
        if chart_id == "trending_day":
            # TMDB /trending/.../day is strictly global (no region or original-language param).
            source: dict[str, Any] = {"type": "tmdb_trending", "window": "day", "limit": fetch_lim}
        elif chart_id == "trending_week":
            # TMDB /trending/.../week is strictly global.
            source = {"type": "tmdb_trending", "window": "week", "limit": fetch_lim}
        elif chart_id == "popular":
            if has_locale:
                source = {
                    "type": "tmdb_discover",
                    "sort_by": "popularity.desc",
                    "limit": fetch_lim,
                    **({"region": reg_arg} if reg_arg else {}),
                    **({"original_language": lang_arg} if lang_arg else {}),
                }
            else:
                source = {"type": "tmdb_popular", "limit": fetch_lim}
        elif chart_id == "top_rated":
            if has_locale:
                source = {
                    "type": "tmdb_discover",
                    "sort_by": "vote_average.desc",
                    "min_vote_count": 200,
                    "limit": fetch_lim,
                    **({"region": reg_arg} if reg_arg else {}),
                    **({"original_language": lang_arg} if lang_arg else {}),
                }
            else:
                source = {"type": "tmdb_top_rated", "limit": fetch_lim}
        elif chart_id == "upcoming":
            source = {
                "type": "tmdb_upcoming",
                "limit": fetch_lim,
                **({"region": reg_arg} if reg_arg else {}),
                **({"original_language": lang_arg} if lang_arg else {}),
                **({"days": int(upcoming_days)} if upcoming_days is not None else {}),
                **(
                    {"release_type": upcoming_release_type}
                    if section_type == "show" and upcoming_release_type
                    else {}
                ),
            }
        else:
            raise CollectionSetValidationError(f"unknown TMDB chart preset: {value_id!r}")
        return {
            "sources": [source],
            "filters": [],
            "limit": eff_limit,
            "sort": sort or "popularity",
            "sort_provider": None,
            "pins": {"include": [], "exclude": []},
        }

    if category == "tmdb_genre":
        eff_limit = int(limit) if limit and int(limit) > 0 else 20
        fetch_lim = _tmdb_source_limit(eff_limit)
        try:
            gid = int(value_id)
        except (TypeError, ValueError) as exc:
            raise CollectionSetValidationError(f"invalid TMDB genre id: {value_id!r}") from exc
        return {
            "sources": [
                {
                    "type": "tmdb_discover",
                    "genre_ids": [gid],
                    "sort_by": "popularity.desc",
                    "limit": fetch_lim,
                    **({"region": reg_arg} if reg_arg else {}),
                    **({"original_language": lang_arg} if lang_arg else {}),
                }
            ],
            "filters": [],
            "limit": eff_limit,
            "sort": sort or "popularity",
            "sort_provider": None,
            "pins": {"include": [], "exclude": []},
        }

    if category == "tmdb_studio":
        eff_limit = int(limit) if limit and int(limit) > 0 else 20
        fetch_lim = _tmdb_source_limit(eff_limit)
        cid, _cname = parse_studio_value(value_id)
        source_block: dict[str, Any] = {
            "type": "tmdb_discover",
            "sort_by": "popularity.desc",
            "limit": fetch_lim,
            **({"region": reg_arg} if reg_arg else {}),
            **({"original_language": lang_arg} if lang_arg else {}),
        }
        if section_type == "movie":
            source_block["company_ids"] = [cid]
        else:
            source_block["network_ids"] = [cid]
        return {
            "sources": [source_block],
            "filters": [],
            "limit": eff_limit,
            "sort": sort or "popularity",
            "sort_provider": None,
            "pins": {"include": [], "exclude": []},
        }

    if category == "genre":
        rule = {"field": "genre", "op": "includes_any", "values": [value_label]}
    elif category == "content_rating":
        rule = {"field": "certification", "op": "in", "values": [value_label]}
    elif category == "decade":
        start, end = decade_bounds(value_id)
        rule = {"field": "year", "op": "between", "value": start, "value_to": end, "basis": "premiered"}
    elif category == "release_timing":
        basis = release_basis or default_release_basis(section_type)
        rule = _release_timing_filter(value_id, basis)
    else:
        raise CollectionSetValidationError(f"unknown collection_set category: {category!r}")

    return {
        "sources": [{"type": "catalog"}],
        "filters": [rule],
        "limit": limit,
        "sort": sort or "title",
        "sort_provider": None,
        "pins": {"include": [], "exclude": []},
    }


# Back-compat alias.
dimension_filter_or_source = category_filter_or_source


def expand_collection_set(
    config: dict[str, Any],
    section_type: str,
    *,
    ignore_lookahead: bool = False,
) -> list[dict[str, Any]]:
    """Return [{value_id, value_label, title, definition}, ...]."""
    category = str(config.get("category") or config.get("dimension") or "")
    discovered = discover_category_values(
        section_type,
        category,
        instance_key=config.get("instance_key"),
    )
    active = select_active_values(
        discovered,
        selection_mode=config["selection_mode"],
        values=config.get("values") or [],
        category=category,
    )
    pattern = config.get("title_pattern") or default_title_pattern(category)
    out: list[dict[str, Any]] = []
    for item in active:
        title = format_collection_title(pattern, category=category, value=item["label"])
        child_def = category_filter_or_source(
            category,
            item["id"],
            item["label"],
            section_type=section_type,
            instance_key=config.get("instance_key"),
            limit=config.get("limit"),
            sort=config.get("sort") or ("popularity" if is_tmdb_category(category) else "title"),
            release_basis=config.get("release_basis"),
            region=config.get("region"),
            original_language=config.get("original_language"),
            upcoming_days=config.get("upcoming_days"),
            upcoming_release_type=config.get("upcoming_release_type"),
        )
        if ignore_lookahead:
            child_def = {**child_def, "ignore_lookahead": True}
        out.append(
            {
                "value_id": item["id"],
                "value_label": item["label"],
                "value": item["label"],
                "title": title,
                "definition": child_def,
            }
        )
    return out


def previous_managed_titles(
    config: dict[str, Any],
    previous_summary: Optional[dict[str, Any]],
    section_id: int,
) -> list[str]:
    managed = config.get("managed_by_section") or {}
    from_def = managed.get(str(section_id)) if isinstance(managed, dict) else None
    if isinstance(from_def, list) and from_def:
        return [str(t) for t in from_def if str(t or "").strip()]
    if isinstance(previous_summary, dict):
        block = previous_summary.get("collection_set") or {}
        by_section = block.get("managed_titles") if isinstance(block, dict) else None
        if isinstance(by_section, dict):
            titles = by_section.get(str(section_id)) or []
            if isinstance(titles, list):
                return [str(t) for t in titles if str(t or "").strip()]
    return []
