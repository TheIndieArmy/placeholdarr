"""Real overlay library scope settings."""

import json

from services.real_art_config import (
    REAL_POSTER_SCOPE_ARR_CATALOG,
    REAL_POSTER_SCOPE_FULL_LIBRARY,
    parse_real_overlay_libraries,
    real_overlay_scope,
)


def test_real_overlay_scope_defaults_to_arr_catalog():
    assert real_overlay_scope("") == REAL_POSTER_SCOPE_ARR_CATALOG
    assert real_overlay_scope("bogus") == REAL_POSTER_SCOPE_ARR_CATALOG


def test_real_overlay_scope_accepts_full_library():
    assert real_overlay_scope(REAL_POSTER_SCOPE_FULL_LIBRARY) == REAL_POSTER_SCOPE_FULL_LIBRARY


def test_parse_libraries_accepts_jellyfin_section_uuid():
    payload = json.dumps(
        [
            {
                "server_type": "jellyfin",
                "section_id": "f3c2e8e1-uuid",
                "section_type": "show",
                "enabled": True,
                "include_seasons": True,
            }
        ]
    )
    rows = parse_real_overlay_libraries(payload)
    assert len(rows) == 1
    assert rows[0]["server_type"] == "jellyfin"
    assert rows[0]["section_id"] == "f3c2e8e1-uuid"
    assert rows[0]["include_seasons"] is True