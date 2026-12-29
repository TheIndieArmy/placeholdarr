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
    overlay_sha256: str | None = None,
) -> str | None:
    """Download current media-server Primary/thumb once; return absolute path or None."""
    url = str(poster_fetch_url or "").strip()
    prior = str(existing_path or "").strip()
    if prior and os.path.isfile(prior):
        if backup_matches_overlay_sha(prior, overlay_sha256):
            try:
                Path(prior).unlink(missing_ok=True)
            except OSError:
                pass
        else:
            return prior
    dest = original_backup_path(server_type=server_type, section_id=section_id, item_id=item_id)
    if dest.is_file():
        if backup_matches_overlay_sha(str(dest), overlay_sha256):
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
        elif prior:
            return str(dest)
        elif url:
            try:
                from services.real_art_compose import jpeg_sha256

                on_disk = dest.read_bytes()
            except OSError:
                on_disk = None
            fresh = download_poster_bytes(url)
            if fresh and on_disk and jpeg_sha256(fresh) == jpeg_sha256(on_disk):
                return str(dest)
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
        elif not url:
            return str(dest)
    if not url:
        return None
    data = download_poster_bytes(url)
    if not data:
        return None
    if bytes_match_overlay_sha(data, overlay_sha256):
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return str(dest)


def bytes_match_overlay_sha(data: bytes | None, overlay_sha256: str | None) -> bool:
    from services.real_art_compose import jpeg_sha256

    overlay = str(overlay_sha256 or "").strip()
    if not overlay or not data:
        return False
    return jpeg_sha256(data) == overlay


def backup_matches_overlay_sha(backup_path: str | None, overlay_sha256: str | None) -> bool:
    """True when the archived file is the same bytes as the applied overlay (bad snapshot)."""
    p = Path(str(backup_path or "").strip())
    if not p.is_file():
        return False
    try:
        return bytes_match_overlay_sha(p.read_bytes(), overlay_sha256)
    except OSError:
        return False


def backup_file_url(path: str | None) -> str | None:
    """Turn a local backup path into a file:// URL for compose download."""
    p = str(path or "").strip()
    if not p or not os.path.isfile(p):
        return None
    return Path(p).resolve().as_uri()