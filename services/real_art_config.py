"""Settings and enabled Plex libraries for real-media poster API overlays."""

from __future__ import annotations

import json
from typing import Any

from services.postgres.db import get_session
from services.postgres.models import AppConfig

ENABLED_KEY = "REAL_POSTER_OVERLAYS_ENABLED"
LIBRARIES_KEY = "REAL_POSTER_OVERLAY_LIBRARIES_JSON"
OVERWRITE_MANUAL_KEY = "REAL_POSTER_OVERWRITE_MANUAL"
SCOPE_KEY = "REAL_POSTER_OVERLAY_SCOPE"

# arr_catalog: Radarr/Sonarr rows with files on disk, matched in the library section.
# full_library: every item in the enabled section (Plex today; Jellyfin/Emby when adapters ship).
REAL_POSTER_SCOPE_ARR_CATALOG = "arr_catalog"
REAL_POSTER_SCOPE_FULL_LIBRARY = "full_library"
VALID_REAL_POSTER_SCOPES = frozenset(
    {REAL_POSTER_SCOPE_ARR_CATALOG, REAL_POSTER_SCOPE_FULL_LIBRARY}
)
VALID_REAL_OVERLAY_SERVERS = frozenset({"plex", "jellyfin", "emby"})


def _get_config_str(key: str, default: str = "") -> str:
    session = get_session()
    try:
        row = session.query(AppConfig).filter(AppConfig.key == key).first()
        if not row or row.value is None:
            return default
        return str(row.value)
    finally:
        session.close()


def _get_config_bool(key: str, default: bool = False) -> bool:
    raw = _get_config_str(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def real_overlays_enabled() -> bool:
    try:
        from services.overlay_recipes import any_real_overlay_recipe_enabled

        if any_real_overlay_recipe_enabled():
            return True
    except Exception:
        pass
    return _get_config_bool(ENABLED_KEY, False)


def real_overwrite_manual_posters() -> bool:
    return _get_config_bool(OVERWRITE_MANUAL_KEY, False)


def real_overlay_scope(raw: str | None = None) -> str:
    text = str(raw if raw is not None else _get_config_str(SCOPE_KEY, REAL_POSTER_SCOPE_ARR_CATALOG)).strip().lower()
    if text in VALID_REAL_POSTER_SCOPES:
        return text
    return REAL_POSTER_SCOPE_ARR_CATALOG


def real_overlay_full_library() -> bool:
    return real_overlay_scope() == REAL_POSTER_SCOPE_FULL_LIBRARY


def parse_real_overlay_libraries(raw: str | None = None) -> list[dict[str, Any]]:
    text = str(raw if raw is not None else _get_config_str(LIBRARIES_KEY, "[]")).strip() or "[]"
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, list):
        return []
    out: list[dict[str, Any]] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        if not row.get("enabled", True):
            continue
        server = str(row.get("server_type") or "plex").strip().lower()
        if server not in VALID_REAL_OVERLAY_SERVERS:
            continue
        raw_sid = row.get("section_id")
        if raw_sid is None or str(raw_sid).strip() == "":
            continue
        if server == "plex":
            try:
                section_id: int | str = int(raw_sid)
            except (TypeError, ValueError):
                continue
            if int(section_id) < 1:
                continue
        else:
            section_id = str(raw_sid).strip()
        out.append(
            {
                "server_type": server,
                "section_id": section_id,
                "section_type": str(row.get("section_type") or "movie").strip().lower(),
                "title": str(row.get("title") or "").strip(),
                "enabled": True,
                "include_seasons": bool(row.get("include_seasons")),
            }
        )
    return out


def _is_placeholder_overlay_library(server_type: str, section_id: Any) -> bool:
    from services.library_destinations import all_placeholder_library_ids

    st = str(server_type or "plex").strip().lower()
    configured = all_placeholder_library_ids(st)
    if not configured:
        return False
    if st == "plex":
        try:
            return int(section_id) in configured  # type: ignore[operator]
        except (TypeError, ValueError):
            return False
    return str(section_id).strip().lower() in {str(x).strip().lower() for x in configured}  # type: ignore[union-attr]


def save_real_overlay_settings(
    *,
    enabled: bool,
    libraries: list[dict[str, Any]],
    overwrite_manual: bool,
    overlay_scope: str | None = None,
) -> None:
    scope = real_overlay_scope(overlay_scope)
    cleaned_libraries: list[dict[str, Any]] = []
    for row in libraries:
        if not isinstance(row, dict):
            continue
        if _is_placeholder_overlay_library(str(row.get("server_type") or "plex"), row.get("section_id")):
            continue
        cleaned_libraries.append(row)
    session = get_session()
    try:
        for key, value, vtype in (
            (ENABLED_KEY, "true" if enabled else "false", "bool"),
            (LIBRARIES_KEY, json.dumps(cleaned_libraries), "json"),
            (OVERWRITE_MANUAL_KEY, "true" if overwrite_manual else "false", "bool"),
            (SCOPE_KEY, scope, "string"),
        ):
            row = session.query(AppConfig).filter(AppConfig.key == key).first()
            if row is None:
                row = AppConfig(key=key, value=value, value_type=vtype, restart_required=False)
                session.add(row)
            else:
                row.value = value
                row.value_type = vtype
                row.restart_required = False
                session.add(row)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def enabled_plex_real_libraries() -> list[dict[str, Any]]:
    """Enabled Plex libraries only (legacy name)."""
    return [row for row in enabled_real_libraries() if row.get("server_type") == "plex"]


def enabled_real_libraries() -> list[dict[str, Any]]:
    if not real_overlays_enabled():
        return []
    try:
        from services.overlay_recipes import enabled_real_libraries_from_recipes

        recipe_libs = enabled_real_libraries_from_recipes()
        if recipe_libs:
            return recipe_libs
    except Exception:
        pass
    from services.library_destinations import all_placeholder_library_ids

    out: list[dict[str, Any]] = []
    for row in parse_real_overlay_libraries():
        st = str(row.get("server_type") or "plex").strip().lower()
        sid = row.get("section_id")
        configured = all_placeholder_library_ids(st)
        if configured:
            if st == "plex":
                try:
                    if int(sid) in configured:  # type: ignore[operator]
                        continue
                except (TypeError, ValueError):
                    pass
            elif str(sid).strip().lower() in {str(x).strip().lower() for x in configured}:  # type: ignore[union-attr]
                continue
        out.append(row)
    return out


def get_real_overlay_settings_payload() -> dict[str, Any]:
    return {
        "enabled": real_overlays_enabled(),
        "overwrite_manual": real_overwrite_manual_posters(),
        "overlay_scope": real_overlay_scope(),
        "libraries": parse_real_overlay_libraries(),
    }