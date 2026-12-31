"""Prune real overlay state and backups for titles confirmed gone from a library section."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Literal

import requests

from core.config import settings
from services.overlay_metadata_recheck import overlay_metadata_recheck_days
from services.postgres.models import RealMediaArtState
from services.real_art_original_backup import original_backup_path
from services.real_art_server_ops import normalize_server_type

logger = logging.getLogger(__name__)

ItemAbsenceResult = Literal["present", "not_found", "transient_error"]


def originals_root() -> Path:
    return Path(os.environ.get("REAL_ART_ORIGINALS_ROOT", "/config/real-art-cache/originals")).resolve()


def backup_path_under_originals_root(path: str | None) -> bool:
    raw = str(path or "").strip()
    if not raw:
        return False
    try:
        resolved = Path(raw).resolve()
        root = originals_root()
        return resolved == root or root in resolved.parents
    except OSError:
        return False


def safe_unlink_original_backup(path: str | None) -> bool:
    """Unlink backup only when it lives under REAL_ART_ORIGINALS_ROOT."""
    if not backup_path_under_originals_root(path):
        return False
    try:
        Path(str(path)).unlink(missing_ok=True)
        return True
    except OSError:
        return False


def confirm_server_item_absent(
    server_type: str,
    section_id: int | str,
    rating_key: str,
) -> ItemAbsenceResult:
    """Strict absence check; distinguish 404 from transient errors."""
    st = normalize_server_type(server_type)
    rk = str(rating_key or "").strip()
    if not rk:
        return "transient_error"
    if st == "plex":
        return _plex_item_absence(rk)
    if st in {"jellyfin", "emby"}:
        return _jf_emby_item_absence(st, rk)
    return "transient_error"


def _plex_item_absence(rating_key: str) -> ItemAbsenceResult:
    if not getattr(settings, "plex_enabled", False):
        return "transient_error"
    from services.media_servers.plex import _plex_base_and_token

    plex_url, plex_token = _plex_base_and_token()
    if not plex_url or not plex_token:
        return "transient_error"
    try:
        resp = requests.get(
            f"{plex_url}/library/metadata/{rating_key}",
            headers={"Accept": "application/json", "X-Plex-Token": plex_token},
            timeout=15,
        )
        if resp.status_code == 404:
            return "not_found"
        if resp.status_code >= 500:
            return "transient_error"
        resp.raise_for_status()
        meta_list = (resp.json().get("MediaContainer") or {}).get("Metadata") or []
        if not meta_list:
            return "not_found"
        return "present"
    except requests.RequestException:
        return "transient_error"


def _jf_emby_item_absence(server_type: str, item_id: str) -> ItemAbsenceResult:
    if server_type == "jellyfin":
        from services.media_servers.jellyfin import _build_url, _session
    else:
        from services.media_servers.emby import _build_url, _session

    try:
        sess = _session()
    except Exception:
        return "transient_error"
    try:
        resp = sess.get(_build_url(f"Items/{item_id}"), timeout=15)
        if resp.status_code == 404:
            return "not_found"
        if resp.status_code >= 500:
            return "transient_error"
        if resp.status_code == 200:
            return "present"
        return "transient_error"
    except requests.RequestException:
        return "transient_error"


def prune_orphaned_real_art_for_section(
    session,
    *,
    server_type: str,
    section_id: int | str,
    seen_rating_keys: set[str],
    collect_stats: dict[str, int] | None = None,
) -> dict[str, int]:
    """Drop state rows (and safe originals) for items no longer in the section index."""
    st = normalize_server_type(server_type)
    sid_key = str(section_id).strip()
    seen = {str(k).strip() for k in (seen_rating_keys or set()) if str(k).strip()}
    pruned_rows = 0
    pruned_backups = 0
    skipped_transient = 0

    rows = (
        session.query(RealMediaArtState)
        .filter(
            RealMediaArtState.server_type == st,
            RealMediaArtState.section_id == sid_key,
        )
        .all()
    )
    for row in rows:
        rk = str(row.server_item_id or "").strip()
        if not rk or rk in seen:
            continue
        absence = confirm_server_item_absent(st, section_id, rk)
        if absence == "present":
            continue
        if absence == "transient_error":
            skipped_transient += 1
            continue
        backup = str(row.original_backup_path or "").strip()
        if not backup:
            backup = str(
                original_backup_path(server_type=st, section_id=section_id, item_id=rk)
            )
        if safe_unlink_original_backup(backup):
            pruned_backups += 1
        session.delete(row)
        pruned_rows += 1

    if collect_stats is not None:
        collect_stats["pruned_state_rows"] = int(collect_stats.get("pruned_state_rows") or 0) + pruned_rows
        collect_stats["pruned_backup_files"] = int(
            collect_stats.get("pruned_backup_files") or 0
        ) + pruned_backups
        collect_stats["prune_skipped_transient"] = int(
            collect_stats.get("prune_skipped_transient") or 0
        ) + skipped_transient

    if pruned_rows:
        logger.info(
            f"Real art orphan prune: server={st} section={sid_key} "
            f"pruned_rows={pruned_rows} pruned_backups={pruned_backups} skipped_transient={skipped_transient}",
            extra={"emoji_type": "refresh"},
        )
    return {
        "pruned_state_rows": pruned_rows,
        "pruned_backup_files": pruned_backups,
        "prune_skipped_transient": skipped_transient,
    }


def prune_stale_real_metadata_cache(session, *, collect_stats: dict[str, int] | None = None) -> int:
    """Remove expired metadata cache rows with no remaining art state references."""
    from datetime import datetime, timedelta, timezone

    from services.postgres.models import RealMediaMetadataCache

    days = overlay_metadata_recheck_days()
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, days) * 2)
    stale_rows = (
        session.query(RealMediaMetadataCache)
        .filter(RealMediaMetadataCache.expires_at.isnot(None))
        .filter(RealMediaMetadataCache.expires_at < cutoff)
        .all()
    )
    if not stale_rows:
        return 0
    # Art state does not FK metadata cache; periodic hygiene deletes only expired rows.
    removed = 0
    for row in stale_rows:
        session.delete(row)
        removed += 1
    if collect_stats is not None:
        collect_stats["pruned_metadata_cache_rows"] = int(
            collect_stats.get("pruned_metadata_cache_rows") or 0
        ) + removed
    return removed