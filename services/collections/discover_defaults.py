"""Curated defaults for Discover-style Collection Sets (issue #201)."""

from __future__ import annotations

# Common Radarr studio strings (include mode when catalog is still sparse).
MAJOR_MOVIE_STUDIOS: tuple[str, ...] = (
    "Warner Bros. Pictures",
    "Universal Pictures",
    "Paramount Pictures",
    "Walt Disney Pictures",
    "Sony Pictures",
    "20th Century Studios",
    "Lionsgate",
    "A24",
    "Metro-Goldwyn-Mayer",
    "DreamWorks Pictures",
)

# Common Sonarr network strings.
MAJOR_TV_NETWORKS: tuple[str, ...] = (
    "HBO",
    "Netflix",
    "Apple TV+",
    "Amazon",
    "Prime Video",
    "Disney+",
    "Hulu",
    "Paramount+",
    "Peacock",
    "AMC",
    "FX",
    "BBC One",
    "BBC",
    "National Geographic",
)

DISCOVER_AUTO_ADD_TAG = "placeholdarr-discover"
DISCOVER_PRESET_DEFAULT_LIMIT = 20

# TMDB-aligned genre starter sets (names must match TMDB genre/list).
DISCOVER_GENRE_PRESETS_MOVIE: dict[str, tuple[str, ...]] = {
    "popular": ("Action", "Comedy", "Drama", "Horror", "Science Fiction"),
    "latest": ("Thriller", "Romance", "Animation", "Action", "Science Fiction"),
    "upcoming": ("Family", "Animation", "Science Fiction", "Fantasy", "Adventure"),
    "all_time_greats": ("Drama", "History", "War", "Mystery", "Adventure", "Crime"),
}

DISCOVER_GENRE_PRESETS_SHOW: dict[str, tuple[str, ...]] = {
    "popular": ("Drama", "Comedy", "Documentary", "Crime", "Sci-Fi & Fantasy"),
    "latest": ("Reality", "Animation", "Mystery", "Drama", "Comedy"),
    "upcoming": ("Drama", "Comedy", "Sci-Fi & Fantasy", "Animation", "Mystery"),
    "all_time_greats": ("Drama", "Crime", "Mystery", "War & Politics", "Western"),
}

DISCOVER_NETWORK_PRESETS_SHOW: dict[str, tuple[str, ...]] = {
    "popular": MAJOR_TV_NETWORKS[:5],
    "latest": ("Apple TV+", "Max", "Peacock", "Paramount+", "FX"),
    "upcoming": ("Netflix", "HBO", "Disney+", "Amazon", "Hulu"),
    "all_time_greats": ("HBO", "BBC One", "AMC", "FX", "Showtime"),
}

DISCOVER_STUDIO_PRESETS_MOVIE: dict[str, tuple[str, ...]] = {
    "popular": MAJOR_MOVIE_STUDIOS[:3],
    "latest": ("A24", "Neon", "Annapurna Pictures", "Legendary Pictures", "Blumhouse Productions"),
    "upcoming": ("Marvel Studios", "Lucasfilm", "Pixar", "Legendary Pictures", "Universal Pictures"),
    "all_time_greats": (
        "Warner Bros. Pictures",
        "Metro-Goldwyn-Mayer",
        "Universal Pictures",
        "Sony Pictures",
        "Walt Disney Pictures",
    ),
}

# Picker pools beyond catalog (TMDB-style company and network names).
EXPANDED_MOVIE_STUDIOS: tuple[str, ...] = MAJOR_MOVIE_STUDIOS + (
    "Columbia Pictures",
    "New Line Cinema",
    "Marvel Studios",
    "Lucasfilm",
    "Pixar",
    "Regency Enterprises",
    "Legendary Pictures",
    "Blumhouse Productions",
    "Studio Ghibli",
    "Focus Features",
    "Searchlight Pictures",
    "Annapurna Pictures",
    "Miramax",
    "Bron Studios",
    "Neon",
    "STX Entertainment",
    "Open Road Films",
)

EXPANDED_TV_NETWORKS: tuple[str, ...] = MAJOR_TV_NETWORKS + (
    "Showtime",
    "Starz",
    "Adult Swim",
    "Cartoon Network",
    "NBC",
    "CBS",
    "ABC",
    "FOX",
    "The CW",
    "ITV",
    "Sky",
    "Channel 4",
    "Crunchyroll",
    "Syfy",
    "TNT",
    "TBS",
    "Comedy Central",
    "MTV",
    "Nickelodeon",
    "Discovery Channel",
)


def merge_picker_values(*lists: list[str]) -> list[str]:
    """Union catalog values with curated/TMDB lists; case-insensitive dedupe, sorted for UI."""
    seen: set[str] = set()
    out: list[str] = []
    for lst in lists:
        for raw in lst:
            text = str(raw or "").strip()
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(text)
    return sorted(out, key=lambda s: s.casefold())


def tmdb_genre_id_for_label(section_type: str, label: str) -> int | None:
    """Map a label to a TMDB genre id for Discover.

    Movies: official TMDB name (case-insensitive) or a 1:1 alias (e.g. Sci-Fi -> Science Fiction).
    TV: Sonarr/TMDB alignment table only (no broad bridges).
    """
    from services import tmdb_client
    from services.collections.genre_alignment import resolve_tmdb_tv_genre_name
    from services.collections.genre_mapping import resolve_tmdb_movie_genre_name

    text = str(label or "").strip()
    if not text or not tmdb_client.tmdb_configured():
        return None
    try:
        kind = "movie" if section_type == "movie" else "tv"
        rows = tmdb_client.fetch_genres(kind)
        name_to_id = {
            str(row.get("name") or "").strip().casefold(): int(row["id"])
            for row in rows
            if row.get("id") is not None and str(row.get("name") or "").strip()
        }
        if section_type == "show":
            tmdb_name = resolve_tmdb_tv_genre_name(text)
            if not tmdb_name:
                return None
            return name_to_id.get(tmdb_name.casefold())
        direct = name_to_id.get(text.casefold())
        if direct is not None:
            return direct
        bridged = resolve_tmdb_movie_genre_name(text)
        if bridged:
            return name_to_id.get(bridged.casefold())
    except (tmdb_client.TmdbError, TypeError, ValueError):
        return None
    return None


def partition_genres_for_tmdb_discover(
    section_type: str,
    labels: list[str],
) -> dict[str, list[str]]:
    """Split labels into TMDB Discover vs library-only (alignment table on TV)."""
    from services.collections.genre_alignment import genre_labels_badges

    with_tmdb: list[str] = []
    without_tmdb: list[str] = []
    badges = genre_labels_badges(section_type, labels)
    seen: set[str] = set()
    for raw in labels:
        text = str(raw or "").strip()
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        badge = badges.get(text, "library")
        if badge in ("both", "auto_add") and tmdb_genre_id_for_label(section_type, text) is not None:
            with_tmdb.append(text)
        else:
            without_tmdb.append(text)
    return {"with_tmdb": with_tmdb, "without_tmdb": without_tmdb, "badges": badges}


def picker_genre_names(section_type: str) -> list[str]:
    """Genre names for pickers: Sonarr/TVDB plus alignment-table TMDB names on TV."""
    from services import tmdb_client
    from services.collections.genre_alignment import TV_TMDB_PICKER_NAMES
    from services.collections.tvdb_genres import tvdb_genre_names

    names: list[str] = []
    if section_type == "show":
        names.extend(tvdb_genre_names())
        names.extend(TV_TMDB_PICKER_NAMES)
    if section_type == "movie" and tmdb_client.tmdb_configured():
        try:
            names.extend(
                str(g.get("name") or "").strip()
                for g in tmdb_client.fetch_genres("movie")
                if str(g.get("name") or "").strip()
            )
        except tmdb_client.TmdbError:
            pass
    return merge_picker_values(names)


def discover_picker_studios() -> list[str]:
    return list(EXPANDED_MOVIE_STUDIOS)


def discover_picker_networks() -> list[str]:
    return list(EXPANDED_TV_NETWORKS)


def discover_genre_presets(section_type: str) -> dict[str, list[str]]:
    raw = DISCOVER_GENRE_PRESETS_SHOW if section_type == "show" else DISCOVER_GENRE_PRESETS_MOVIE
    return {key: list(names) for key, names in raw.items()}


def discover_studio_presets() -> dict[str, list[str]]:
    return {key: list(names) for key, names in DISCOVER_STUDIO_PRESETS_MOVIE.items()}


def discover_network_presets() -> dict[str, list[str]]:
    return {key: list(names) for key, names in DISCOVER_NETWORK_PRESETS_SHOW.items()}