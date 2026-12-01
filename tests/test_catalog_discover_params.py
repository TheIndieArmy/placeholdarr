"""Phase 5b: Catalog Discover config reaches TMDB fetch_discover server-side."""

from __future__ import annotations

from unittest.mock import patch

from services.catalog_sources import _normalize_config_object
from services.catalog_sync import fetch_tmdb_items_for_params


def test_normalize_config_object_clamps_discover_fields():
    cfg = _normalize_config_object(
        {
            "sort_by": "vote_average.desc",
            "genre_ids": [28, "12", 28, -1, "x"],
            "provider_ids": ["8", 9],
            "year_from": 2020,
            "year_to": 2018,
            "min_vote_average": "7.55",
            "region": "US",
        }
    )
    assert cfg["sort_by"] == "vote_average.desc"
    assert cfg["genre_ids"] == [28, 12]
    assert cfg["provider_ids"] == [8, 9]
    assert cfg["year_from"] == 2018
    assert cfg["year_to"] == 2020
    assert cfg["min_vote_average"] == 7.55


def test_normalize_config_object_drops_bad_years_and_votes():
    cfg = _normalize_config_object(
        {
            "year_from": 1800,
            "year_to": "",
            "min_vote_average": 99,
            "sort_by": "not-a-real-sort",
        }
    )
    assert "year_from" not in cfg
    assert "year_to" not in cfg
    assert "min_vote_average" not in cfg
    assert cfg["sort_by"] == "popularity.desc"


def test_fetch_tmdb_discover_passes_server_side_filters():
    captured: dict = {}

    def fake_discover(media_type, **kwargs):
        captured["media_type"] = media_type
        captured.update(kwargs)
        return [{"id": 1, "title": "Test", "media_type": "movie"}]

    with (
        patch("services.tmdb_client.tmdb_configured", return_value=True),
        patch("services.tmdb_client.fetch_discover", side_effect=fake_discover),
    ):
        items = fetch_tmdb_items_for_params(
            source_type="tmdb_discover",
            cap_n=10,
            config={
                "region": "US",
                "original_language": "en",
                "sort_by": "primary_release_date.desc",
                "genre_ids": [28, 12],
                "provider_ids": [8],
                "year_from": 2015,
                "year_to": 2024,
                "min_vote_average": 7.0,
            },
        )

    assert len(items) == 1
    assert captured["media_type"] == "movie"
    assert captured["region"] == "US"
    assert captured["watch_region"] == "US"
    assert captured["original_language"] == "en"
    assert captured["sort_by"] == "primary_release_date.desc"
    assert captured["genre_ids"] == [28, 12]
    assert captured["provider_ids"] == [8]
    assert captured["year_from"] == 2015
    assert captured["year_to"] == 2024
    assert captured["min_vote_average"] == 7.0


def test_fetch_tmdb_popular_ignores_discover_extra_filters():
    captured: dict = {}

    def fake_discover(media_type, **kwargs):
        captured.update(kwargs)
        return []

    with (
        patch("services.tmdb_client.tmdb_configured", return_value=True),
        patch("services.tmdb_client.fetch_discover", side_effect=fake_discover),
    ):
        fetch_tmdb_items_for_params(
            source_type="tmdb_popular",
            cap_n=5,
            config={
                "region": "GB",
                "original_language": "en",
                "sort_by": "vote_average.desc",
                "genre_ids": [28],
                "year_from": 2020,
            },
        )

    assert captured["region"] == "GB"
    assert captured["original_language"] == "en"
    assert captured["sort_by"] == "popularity.desc"
    assert "genre_ids" not in captured
    assert "year_from" not in captured
