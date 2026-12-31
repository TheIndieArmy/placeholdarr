"""Discover format badge theme packs and resolve PNG assets."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from core.config import settings
from services.format_badge_keys import (
    DEFAULT_FORMAT_BADGE_PACK,
    FORMAT_FAMILIES,
    KEYS_BY_FAMILY,
    display_for_key,
)

_BUNDLED_PACKS_ROOT = Path(__file__).resolve().parent / "assets" / "format_badges" / "packs"
_PACK_MANIFEST_NAME = "manifest.json"

_PACK_DISPLAY_NAMES: dict[str, str] = {
    "placeholdarr-rail": "Placeholdarr Rail",
    "nature-canopy": "Nature Canopy",
    "forge-ember": "Forge Ember",
}


def bundled_packs_root() -> Path:
    return _BUNDLED_PACKS_ROOT


def user_packs_root() -> Path:
    base = str(getattr(settings, "APPDATA_PATH", "/config") or "/config").strip() or "/config"
    return Path(base) / "format_badge_packs"


def _safe_pack_id(pack_id: str) -> str:
    text = str(pack_id or "").strip()
    if not text or "/" in text or "\\" in text or ".." in text:
        return ""
    return text


def _pack_dir(pack_id: str, *, source: str | None = None) -> Path | None:
    pid = _safe_pack_id(pack_id)
    if not pid:
        return None
    roots: list[tuple[str, Path]] = []
    if source == "bundled":
        roots.append(("bundled", bundled_packs_root()))
    elif source == "user":
        roots.append(("user", user_packs_root()))
    else:
        roots.append(("user", user_packs_root()))
        roots.append(("bundled", bundled_packs_root()))
    for _src, root in roots:
        candidate = (root / pid).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            continue
        if candidate.is_dir():
            return candidate
    return None


def _read_manifest(pack_dir: Path) -> dict[str, Any]:
    path = pack_dir / _PACK_MANIFEST_NAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _pack_has_family_pngs(pack_dir: Path) -> bool:
    for family in FORMAT_FAMILIES:
        fam_dir = pack_dir / family
        if fam_dir.is_dir() and any(fam_dir.glob("*.png")):
            return True
    return False


def _pack_entry(pack_id: str, pack_dir: Path, source: str) -> dict[str, Any]:
    manifest = _read_manifest(pack_dir)
    name = str(manifest.get("display_name") or _PACK_DISPLAY_NAMES.get(pack_id) or pack_id)
    keys: dict[str, list[str]] = {}
    for family in FORMAT_FAMILIES:
        fam_dir = pack_dir / family
        found: list[str] = []
        if fam_dir.is_dir():
            for key in KEYS_BY_FAMILY[family]:
                if _resolve_asset_path_in_dir(fam_dir, key) is not None:
                    found.append(key)
        keys[family] = found
    return {
        "id": pack_id,
        "display_name": name,
        "source": source,
        "default": pack_id == DEFAULT_FORMAT_BADGE_PACK,
        "keys": keys,
    }


def _resolve_asset_path_in_dir(family_dir: Path, key: str) -> Path | None:
    k = str(key or "").strip().lower()
    if not k:
        return None
    custom = family_dir / f"{k}_custom.png"
    base = family_dir / f"{k}.png"
    if custom.is_file():
        return custom
    if base.is_file():
        return base
    return None


def list_packs(*, include_user: bool = True) -> list[dict[str, Any]]:
    packs: dict[str, dict[str, Any]] = {}
    for source, root in (("bundled", bundled_packs_root()), ("user", user_packs_root())):
        if source == "user" and not include_user:
            continue
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            pack_id = child.name
            if not _safe_pack_id(pack_id):
                continue
            if not _pack_has_family_pngs(child):
                continue
            prev = packs.get(pack_id)
            entry = _pack_entry(pack_id, child, source)
            if prev is None or source == "user":
                packs[pack_id] = entry
    out = list(packs.values())
    out.sort(key=lambda row: (not row.get("default"), str(row.get("display_name") or "")))
    return out


def default_pack_id() -> str:
    return DEFAULT_FORMAT_BADGE_PACK


def resolve_badge_asset_path(pack_id: str | None, family: str, key: str) -> Path | None:
    pid = _safe_pack_id(pack_id or "") or default_pack_id()
    fam = str(family or "").strip().lower()
    if fam not in KEYS_BY_FAMILY:
        return None
    pack_dir = _pack_dir(pid)
    if pack_dir is None:
        pack_dir = _pack_dir(default_pack_id(), source="bundled")
    if pack_dir is None:
        return None
    path = _resolve_asset_path_in_dir(pack_dir / fam, key)
    if path is not None:
        return path
    if pid != default_pack_id():
        fallback_dir = _pack_dir(default_pack_id(), source="bundled")
        if fallback_dir is not None:
            return _resolve_asset_path_in_dir(fallback_dir / fam, key)
    return None


def pack_asset_digest(pack_id: str | None) -> str:
    """Stable digest of pack PNG mtimes/sizes for layout fingerprints."""
    pid = _safe_pack_id(pack_id or "") or default_pack_id()
    pack_dir = _pack_dir(pid)
    if pack_dir is None:
        return ""
    parts: list[str] = [pid]
    for family in FORMAT_FAMILIES:
        fam_dir = pack_dir / family
        if not fam_dir.is_dir():
            continue
        for path in sorted(fam_dir.glob("*.png")):
            try:
                stat = path.stat()
                rel = path.relative_to(pack_dir).as_posix()
                parts.append(f"{rel}:{stat.st_size}:{int(stat.st_mtime)}")
            except OSError:
                continue
    if len(parts) == 1:
        return ""
    blob = "|".join(parts)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def serialize_packs_catalog() -> dict[str, Any]:
    packs = list_packs()
    return {
        "default_pack_id": default_pack_id(),
        "packs": packs,
        "families": list(FORMAT_FAMILIES),
        "display_by_key": {k: display_for_key(k) for fam in FORMAT_FAMILIES for k in KEYS_BY_FAMILY[fam]},
    }