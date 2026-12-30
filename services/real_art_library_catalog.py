"""Selectable real-overlay libraries across Plex, Jellyfin, and Emby."""

from __future__ import annotations

from typing import Any

from services.library_destinations import all_placeholder_library_ids
from services.media_servers.emby_real_art import list_selectable_emby_libraries
from services.media_servers.jellyfin_real_art import list_selectable_jellyfin_libraries
from services.media_servers.plex_real_art import list_selectable_plex_libraries
from services.source_of_truth.real_art_reconciler import placeholder_section_id_set


def list_selectable_real_libraries() -> list[dict[str, Any]]:
    plex_skip = placeholder_section_id_set()
    jf_skip = {str(x) for x in all_placeholder_library_ids("jellyfin")}
    emby_skip = {str(x) for x in all_placeholder_library_ids("emby")}
    plex = list_selectable_plex_libraries(placeholder_section_ids=plex_skip)
    jf = list_selectable_jellyfin_libraries(placeholder_library_ids=jf_skip)
    emby = list_selectable_emby_libraries(placeholder_library_ids=emby_skip)
    return plex + jf + emby