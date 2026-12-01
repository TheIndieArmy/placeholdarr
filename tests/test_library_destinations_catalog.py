"""Catalog sourced dest appears in movie playback dest roots."""

from __future__ import annotations

from unittest.mock import patch


def test_all_movie_dest_roots_includes_catalog_sourced_folder():
    from services import library_destinations as ld

    with (
        patch.object(ld, "default_movie_dest_folder", return_value="/movies"),
        patch.object(ld, "parse_library_destination_map", return_value=[]),
        patch.object(ld.settings, "CATALOG_SOURCED_DEST_FOLDER", "/placeholders/catalog"),
    ):
        roots = ld.all_movie_dest_roots()

    assert "/movies" in roots
    assert "/placeholders/catalog" in roots


def test_all_movie_dest_roots_dedupes_catalog_when_same_as_default():
    from services import library_destinations as ld

    with (
        patch.object(ld, "default_movie_dest_folder", return_value="/movies"),
        patch.object(ld, "parse_library_destination_map", return_value=[]),
        patch.object(ld.settings, "CATALOG_SOURCED_DEST_FOLDER", "/movies/"),
    ):
        roots = ld.all_movie_dest_roots()

    assert roots.count("/movies") + roots.count("/movies/") == 1
    assert len(roots) == 1
