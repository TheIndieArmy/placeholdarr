"""Archive server posters before first non-Arr overlay (fallback when TMDB art unavailable)."""

from __future__ import annotations

import os
from pathlib import Path

from services.poster_overlay import download_poster_bytes

_ORIGINALS_ROOT = os.environ.get("REAL_ART_ORIGINALS_ROOT", "/config/real-art-cache/originals")


def original_backup_path(
    *,
    server_type: str,
    section_id: int | str,
    item_id: str,
) -> Path:
    safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(item_id or ""))
    safe_sec = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(section_id).strip() or "0")
    return Path(_ORIGINALS_ROOT) / str(server_type) / safe_sec / f"{safe_id}.jpg"


def ensure_original_poster_backup(
    *,
    server_type: str,
    section_id: int | str,
    item_id: str,
    poster_fetch_url: str,
    existing_path: str | None = None,
) -> str | None:
    """Download current server poster once; return absolute path or None."""
    prior = str(existing_path or "").strip()
    if prior and os.path.isfile(prior):
        return prior
    url = str(poster_fetch_url or "").strip()
    if not url:
        return None
    dest = original_backup_path(server_type=server_type, section_id=section_id, item_id=item_id)
    if dest.is_file():
        return str(dest)
    data = download_poster_bytes(url)
    if not data:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return str(dest)


def backup_file_url(path: str | None) -> str | None:
    """Turn a local backup path into a file:// URL for compose download."""
    p = str(path or "").strip()
    if not p or not os.path.isfile(p):
        return None
    return Path(p).resolve().as_uri()