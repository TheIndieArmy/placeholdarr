"""Selectable real-overlay libraries across Plex, Jellyfin, and Emby."""

from __future__ import annotations

from typing import Any

from core.config import settings
from services.media_servers.emby_real_art import list_selectable_emby_libraries
from services.media_servers.jellyfin_real_art import list_selectable_jellyfin_libraries
from services.media_servers.plex_real_art import list_selectable_plex_libraries
from services.source_of_truth.real_art_reconciler import placeholder_section_id_set


def _placeholder_roots() -> set[str]:
    roots: set[str] = set()
    for key in ("DUMMY_FILE_PATH", "COMING_SOON_DUMMY_FILE_PATH"):
        raw = str(getattr(settings, key, "") or "").strip()
        if raw:
            roots.add(raw.rsplit("/", 1)[0] if "/" in raw else raw)
    return roots


def list_selectable_real_libraries() -> list[dict[str, Any]]:
    plex = list_selectable_plex_libraries(placeholder_section_ids=placeholder_section_id_set())
    jf = list_selectable_jellyfin_libraries(placeholder_roots=_placeholder_roots())
    emby = list_selectable_emby_libraries(placeholder_roots=_placeholder_roots())
    return plex + jf + emby