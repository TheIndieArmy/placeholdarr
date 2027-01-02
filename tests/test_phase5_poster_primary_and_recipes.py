"""Phase 5: poster primary source, multi-recipe real library merge, season source chain."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from services.poster_primary_source import (
    POSTER_PRIMARY_ARR,
    POSTER_PRIMARY_PLAYER,
    POSTER_PRIMARY_TMDB,
    arr_catalog_url_entries,
    normalize_poster_primary_source,
    primary_poster_fallback_kinds,
)
from services.placeholder_poster_art import _season_poster_source
from services.source_of_truth.real_art_reconciler import (
    _merge_real_library_attachments,
    _pick_real_recipe_attachment,
    _real_lib_recipe_context,
)


def test_normalize_poster_primary_source_valid_and_legacy():
    assert normalize_poster_primary_source("arr") == POSTER_PRIMARY_ARR
    assert normalize_poster_primary_source("TMDB") == POSTER_PRIMARY_TMDB
    assert normalize_poster_primary_source("player") == POSTER_PRIMARY_PLAYER
    with patch("services.poster_primary_source._legacy_tmdb_fetch_enabled", return_value=True):
        assert normalize_poster_primary_source("bogus") == POSTER_PRIMARY_TMDB
    with patch("services.poster_primary_source._legacy_tmdb_fetch_enabled", return_value=False):
        assert normalize_poster_primary_source("") == POSTER_PRIMARY_ARR


def test_primary_poster_fallback_kinds_order():
    assert primary_poster_fallback_kinds(POSTER_PRIMARY_ARR) == ("arr", "player", "tmdb")
    assert primary_poster_fallback_kinds(POSTER_PRIMARY_TMDB) == ("tmdb", "arr", "player")
    assert primary_poster_fallback_kinds(POSTER_PRIMARY_PLAYER) == ("player", "arr", "tmdb")


def test_arr_season_url_entries_season_before_series_fallback():
    season = SimpleNamespace(remote_poster="https://example/season.jpg")
    series = SimpleNamespace(remote_poster="https://example/series.jpg")
    entries = arr_catalog_url_entries(season=season, series=series)
    assert entries[0] == ("https://example/season.jpg", "season")
    assert ("https://example/series.jpg", "series_fallback") in entries


def test_merge_real_library_attachments_keeps_all_recipes():
    libs = [
        {
            "server_type": "plex",
            "section_id": 1,
            "section_type": "movie",
            "title": "Movies",
            "recipe_id": 10,
            "profile_key": "movie.real.default",
            "overwrite_manual": False,
            "include_seasons": False,
        },
        {
            "server_type": "plex",
            "section_id": 1,
            "section_type": "movie",
            "title": "Movies",
            "recipe_id": 11,
            "profile_key": "movie.real.coming_soon",
            "overwrite_manual": True,
            "include_seasons": False,
        },
    ]
    merged = _merge_real_library_attachments(libs)
    assert len(merged) == 1
    row = merged[0]
    assert len(row["recipe_attachments"]) == 2
    rids = {int(a["recipe_id"]) for a in row["recipe_attachments"]}
    assert rids == {10, 11}
    assert row.get("overwrite_manual") is True


def test_pick_real_recipe_attachment_by_media_and_variant():
    attachments = [
        {"recipe_id": 1, "media_type": "movie", "variant": "default", "profile_key": "movie.real.default"},
        {"recipe_id": 2, "media_type": "movie", "variant": "coming_soon", "profile_key": "movie.real.coming_soon"},
        {"recipe_id": 3, "media_type": "tv", "variant": "default", "profile_key": "tv.real.default"},
    ]
    default_movie = _pick_real_recipe_attachment(attachments, media_type="movie", coming_soon=False)
    assert default_movie and int(default_movie["recipe_id"]) == 1
    cs_movie = _pick_real_recipe_attachment(attachments, media_type="movie", coming_soon=True)
    assert cs_movie and int(cs_movie["recipe_id"]) == 2
    tv = _pick_real_recipe_attachment(attachments, media_type="tv", coming_soon=False)
    assert tv and int(tv["recipe_id"]) == 3


def test_real_lib_recipe_context_from_merged_row():
    lib = {
        "server_type": "plex",
        "section_id": 1,
        "recipe_attachments": [
            {"recipe_id": 5, "profile_key": "tv.real.default", "media_type": "tv", "variant": "default"},
            {"recipe_id": 6, "profile_key": "tv.real.coming_soon", "media_type": "tv", "variant": "coming_soon"},
        ],
    }
    ctx = _real_lib_recipe_context(lib, media_type="tv", coming_soon=False)
    assert ctx.recipe_id == 5
    assert "default" in ctx.variants
    cs_ctx = _real_lib_recipe_context(lib, media_type="tv", coming_soon=True)
    assert cs_ctx.recipe_id == 6


@patch("services.poster_primary_source.iter_catalog_primary_poster_urls")
def test_season_poster_source_uses_primary_chain(mock_iter):
    mock_iter.return_value = [("https://cdn/season.png", "season")]
    url, kind = _season_poster_source(SimpleNamespace(), SimpleNamespace())
    assert url == "https://cdn/season.png"
    assert kind == "season"
    mock_iter.assert_called_once()