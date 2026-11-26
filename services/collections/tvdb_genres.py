"""TVDB v4 genre taxonomy (series/movies). Used to align Sonarr/catalog labels with TMDB.

Official list: GET https://api4.thetvdb.com/v4/genres
Ids 1–36 (no id 20 in TVDB v4).
"""

from __future__ import annotations

# id -> canonical display name (TheTVDB.com)
TVDB_GENRES: dict[int, str] = {
    1: "Soap",
    2: "Science Fiction",
    3: "Reality",
    4: "News",
    5: "Mini-Series",
    6: "Horror",
    7: "Home and Garden",
    8: "Game Show",
    9: "Food",
    10: "Fantasy",
    11: "Family",
    12: "Drama",
    13: "Documentary",
    14: "Crime",
    15: "Comedy",
    16: "Children",
    17: "Animation",
    18: "Adventure",
    19: "Action",
    21: "Sport",
    22: "Suspense",
    23: "Talk Show",
    24: "Thriller",
    25: "Travel",
    26: "Western",
    27: "Anime",
    28: "Romance",
    29: "Musical",
    30: "Podcast",
    31: "Mystery",
    32: "Indie",
    33: "History",
    34: "War",
    35: "Martial Arts",
    36: "Awards Show",
}

_NAME_TO_ID: dict[str, int] = {name.casefold(): gid for gid, name in TVDB_GENRES.items()}


def tvdb_genre_names() -> list[str]:
    return sorted(TVDB_GENRES.values(), key=lambda s: s.casefold())


def tvdb_genre_id_for_name(name: str) -> int | None:
    key = str(name or "").strip().casefold()
    if not key:
        return None
    return _NAME_TO_ID.get(key)


def is_tvdb_genre_name(name: str) -> bool:
    return tvdb_genre_id_for_name(name) is not None