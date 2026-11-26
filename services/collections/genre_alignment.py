"""Sonarr/TVDB vs TMDB TV genre alignment (1:1 rows only; no broad bridges)."""

from __future__ import annotations

from typing import Literal

GenreBadge = Literal["both", "library", "auto_add"]

# Sonarr label -> TMDB TV genre name (renamed pairs only).
TV_SONARR_TO_TMDB_NAME: dict[str, str] = {
    "children": "Kids",
    "talk show": "Talk",
}

# Same name on Sonarr and TMDB TV.
TV_SHARED_GENRE_NAMES: frozenset[str] = frozenset(
    {
        "animation",
        "comedy",
        "crime",
        "documentary",
        "drama",
        "family",
        "mystery",
        "news",
        "reality",
        "soap",
        "western",
    }
)

# TMDB TV genres with no Sonarr row in our alignment table.
TV_TMDB_ONLY_NAMES: frozenset[str] = frozenset(
    {
        "action & adventure",
        "sci-fi & fantasy",
        "war & politics",
    }
)

# All TMDB names that appear in an aligned row (shared + renamed values).
_TV_TMDB_ALIGNED_NAMES: frozenset[str] = TV_SHARED_GENRE_NAMES | frozenset(
    v.casefold() for v in TV_SONARR_TO_TMDB_NAME.values()
)

# TMDB-only plus aligned TMDB names (for picker / badge).
TV_TMDB_PICKER_NAMES: tuple[str, ...] = (
    "Action & Adventure",
    "Sci-Fi & Fantasy",
    "War & Politics",
    "Kids",
    "Talk",
    "Animation",
    "Comedy",
    "Crime",
    "Documentary",
    "Drama",
    "Family",
    "Mystery",
    "News",
    "Reality",
    "Soap",
    "Western",
)


def _norm(label: str) -> str:
    return str(label or "").strip().casefold()


def resolve_tmdb_tv_genre_name(label: str) -> str | None:
    """TMDB TV genre name for Discover, or None when Sonarr-only (library shelf)."""
    text = str(label or "").strip()
    if not text:
        return None
    key = _norm(text)

    if key in TV_SONARR_TO_TMDB_NAME:
        return TV_SONARR_TO_TMDB_NAME[key]
    if key in TV_SHARED_GENRE_NAMES:
        return text
    if key in TV_TMDB_ONLY_NAMES:
        return text
    # Picker may use TMDB canonical names on the aligned side (Kids, Talk).
    if key in _TV_TMDB_ALIGNED_NAMES:
        return text
    return None


def genre_shelf_badge(section_type: str, label: str) -> GenreBadge:
    """UI badge: both, library, or auto_add."""
    text = str(label or "").strip()
    if not text:
        return "library"
    if section_type == "movie":
        from services.collections.discover_defaults import tmdb_genre_id_for_label

        return "both" if tmdb_genre_id_for_label("movie", text) is not None else "library"

    key = _norm(text)
    if key in TV_TMDB_ONLY_NAMES:
        return "auto_add"
    if resolve_tmdb_tv_genre_name(text) is not None:
        return "both"
    return "library"


def genre_labels_badges(section_type: str, labels: list[str]) -> dict[str, GenreBadge]:
    out: dict[str, GenreBadge] = {}
    for raw in labels:
        text = str(raw or "").strip()
        if not text:
            continue
        out[text] = genre_shelf_badge(section_type, text)
    return out