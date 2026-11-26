"""Genre label to TMDB Discover: movie 1:1 aliases; TV broad bridges reserved for later tiers."""

from __future__ import annotations

from services.collections.tvdb_genres import is_tvdb_genre_name, tvdb_genre_id_for_name

# Sonarr often uses TVDB names; TMDB TV uses a smaller, differently named set.
# Values are TMDB TV genre *names* (must match genre/list for tv).
TVDB_OR_PICKER_TO_TMDB_TV: dict[str, str] = {
    "action": "Action & Adventure",
    "adventure": "Action & Adventure",
    "science fiction": "Sci-Fi & Fantasy",
    "sci-fi": "Sci-Fi & Fantasy",
    "sci fi": "Sci-Fi & Fantasy",
    "sci-fi & fantasy": "Sci-Fi & Fantasy",
    "fantasy": "Sci-Fi & Fantasy",
    "anime": "Sci-Fi & Fantasy",
    "children": "Kids",
    "child": "Kids",
    "kids": "Kids",
    "talk show": "Talk",
    "war": "War & Politics",
    "mini-series": "Sci-Fi & Fantasy",
    "sport": "Reality",
    "game show": "Reality",
    "suspense": "Drama",
    "thriller": "Drama",
    "mystery": "Drama",
    "romance": "Drama",
    "musical": "Drama",
    "martial arts": "Action & Adventure",
}

# Radarr / picker spelling variants -> one official TMDB movie genre (1:1, not broad buckets).
MOVIE_LABEL_TO_TMDB: dict[str, str] = {
    "sci fi": "Science Fiction",
    "sci-fi": "Science Fiction",
    "scifi": "Science Fiction",
    "science-fiction": "Science Fiction",
}


def resolve_tmdb_movie_genre_name(label: str) -> str | None:
    """Return the single TMDB movie genre name for this label, or None."""
    text = str(label or "").strip()
    if not text:
        return None
    return MOVIE_LABEL_TO_TMDB.get(text.casefold())


def resolve_tmdb_genre_name(section_type: str, label: str) -> str | None:
    """Return TMDB official genre name for this label, or None if unmapped."""
    text = str(label or "").strip()
    if not text:
        return None
    key = text.casefold()

    if section_type == "movie":
        return resolve_tmdb_movie_genre_name(text)

    # TV: if it is a TVDB genre, apply bridge when TMDB name differs
    if is_tvdb_genre_name(text):
        bridged = TVDB_OR_PICKER_TO_TMDB_TV.get(key)
        if bridged:
            return bridged
        # Many TVDB names match TMDB TV exactly (Comedy, Drama, Documentary, …)
        return text

    return TVDB_OR_PICKER_TO_TMDB_TV.get(key)


def tmdb_genre_lookup_notes(section_type: str, label: str) -> str | None:
    """User-facing hint when TMDB auto-add cannot resolve a TV genre (e.g. Horror)."""
    if section_type != "show":
        return None
    text = str(label or "").strip()
    if not text:
        return None
    if tvdb_genre_id_for_name(text) == 6:  # Horror
        return (
            "TMDB does not expose a TV Horror genre for Discover. "
            "Library titles still work; auto-add from TMDB is not available for this label."
        )
    return None