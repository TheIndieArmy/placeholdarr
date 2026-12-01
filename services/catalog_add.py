"""Shared catalog Keep / play-to-add path (Phase 3a).

Play: monitored + search. UI Keep: unmonitored, no search (default).
Resolves Arr target from the best active list membership, then global
``CATALOG_RADARR_ADD_TARGET_JSON`` fallback. Uses a canonical advisory lock and
sticky failed-add rows with expiry.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from core.config import settings
from core.logger import logger
from services.catalog_identity import CATALOG_SOURCED_INSTANCE_KEY, is_reserved_instance_key
from services.postgres.db import get_session
from services.postgres.models import CatalogAddSticky, CatalogSource, CatalogSourceMember, Movie
from services.source_of_truth.entity_locks import canonical_lock

STICKY_IN_FLIGHT_SECONDS = 120
STICKY_FAILED_SECONDS = 15 * 60


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _list_has_arr_target(config: Any) -> bool:
    if not isinstance(config, dict):
        return False
    key = str(config.get("arr_instance_key") or "").strip()
    if not key:
        return False
    try:
        qp = int(config.get("quality_profile_id") or 0)
    except Exception:
        qp = 0
    root = str(config.get("root_folder_path") or "").strip()
    return qp > 0 and bool(root)


def _parse_global_radarr_targets() -> list[dict[str, Any]]:
    raw = str(getattr(settings, "CATALOG_RADARR_ADD_TARGET_JSON", "") or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        key = str(row.get("instance_key") or "").strip()
        try:
            qp = int(row.get("quality_profile_id") or 0)
        except Exception:
            qp = 0
        root = str(row.get("root_folder_path") or "").strip()
        if key and qp > 0 and root:
            out.append(
                {
                    "arr_instance_key": key,
                    "quality_profile_id": qp,
                    "root_folder_path": root,
                    "arr_tag": str(row.get("tag") or row.get("arr_tag") or "").strip(),
                    "source_id": None,
                    "source_name": None,
                }
            )
    return out


def resolve_movie_add_target(*, tmdb_id: int) -> dict[str, Any] | None:
    """Pick Arr target from an active membership with complete config, else global JSON."""
    cid = str(int(tmdb_id))
    session = get_session()
    try:
        rows = (
            session.query(CatalogSourceMember, CatalogSource)
            .join(CatalogSource, CatalogSource.id == CatalogSourceMember.source_id)
            .filter(
                CatalogSource.enabled == True,  # noqa: E712
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.canonical_id == cid,
                CatalogSourceMember.missing_since.is_(None),
            )
            .order_by(CatalogSourceMember.rank.asc())
            .all()
        )
        for mem, src in rows:
            cfg = src.config if isinstance(src.config, dict) else {}
            if not _list_has_arr_target(cfg):
                continue
            return {
                "arr_instance_key": str(cfg.get("arr_instance_key") or "").strip(),
                "quality_profile_id": int(cfg.get("quality_profile_id") or 0),
                "root_folder_path": str(cfg.get("root_folder_path") or "").strip(),
                "arr_tag": str(cfg.get("arr_tag") or "").strip(),
                "source_id": int(src.id),
                "source_name": str(src.name or ""),
                "rank": int(mem.rank or 0),
            }
    finally:
        session.close()
    fallbacks = _parse_global_radarr_targets()
    return fallbacks[0] if fallbacks else None


def get_add_sticky(*, media_type: str = "movie", canonical_id: str) -> dict[str, Any] | None:
    mt = str(media_type or "movie").strip().lower() or "movie"
    cid = str(canonical_id or "").strip()
    if not cid:
        return None
    session = get_session()
    try:
        row = (
            session.query(CatalogAddSticky)
            .filter(CatalogAddSticky.media_type == mt, CatalogAddSticky.canonical_id == cid)
            .first()
        )
        if row is None:
            return None
        expires = row.expires_at
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires is not None and expires <= _utcnow():
            session.delete(row)
            session.commit()
            return None
        return {
            "status": str(row.status or ""),
            "error": row.error,
            "trigger": row.trigger,
            "instance_key": row.instance_key,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        }
    finally:
        session.close()


def clear_add_sticky(*, media_type: str = "movie", canonical_id: str) -> None:
    mt = str(media_type or "movie").strip().lower() or "movie"
    cid = str(canonical_id or "").strip()
    if not cid:
        return
    session = get_session()
    try:
        (
            session.query(CatalogAddSticky)
            .filter(CatalogAddSticky.media_type == mt, CatalogAddSticky.canonical_id == cid)
            .delete(synchronize_session=False)
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _set_add_sticky(
    *,
    media_type: str,
    canonical_id: str,
    status: str,
    error: str | None,
    trigger: str | None,
    instance_key: str | None,
    ttl_seconds: int,
) -> None:
    session = get_session()
    try:
        now = _utcnow()
        row = (
            session.query(CatalogAddSticky)
            .filter(
                CatalogAddSticky.media_type == media_type,
                CatalogAddSticky.canonical_id == canonical_id,
            )
            .first()
        )
        if row is None:
            row = CatalogAddSticky(
                media_type=media_type,
                canonical_id=canonical_id,
                status=status,
                error=error,
                trigger=trigger,
                instance_key=instance_key,
                updated_at=now,
                expires_at=now + timedelta(seconds=ttl_seconds),
            )
        else:
            row.status = status
            row.error = error
            row.trigger = trigger
            row.instance_key = instance_key
            row.updated_at = now
            row.expires_at = now + timedelta(seconds=ttl_seconds)
        session.add(row)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _tag_labels_for_target(target: dict[str, Any]) -> list[str]:
    from services.source_of_truth import arr_api

    labels: list[str] = []
    seen: set[str] = set()
    for raw in (
        target.get("arr_tag"),
        getattr(settings, "CATALOG_SOURCING_TAG", None) or "placeholdarr-sourced",
    ):
        label = arr_api.normalize_arr_tag_label(str(raw or ""))
        key = label.lower()
        if not label or key in seen:
            continue
        seen.add(key)
        labels.append(label)
    return labels


def add_sourced_movie_to_arr(
    *,
    tmdb_id: int,
    monitored: bool,
    search: bool,
    trigger: str = "ui",
    clear_sticky_first: bool = False,
    title: str | None = None,
    year: int | None = None,
) -> dict[str, Any]:
    """Add one TMDB movie to the list Arr target. Shared by Keep and play-to-add."""
    from services.source_of_truth import arr_api

    tid = int(tmdb_id)
    cid = str(tid)
    if clear_sticky_first:
        clear_add_sticky(media_type="movie", canonical_id=cid)

    sticky = get_add_sticky(media_type="movie", canonical_id=cid)
    if sticky and sticky.get("status") == "failed" and not clear_sticky_first:
        return {
            "ok": False,
            "status": "sticky_failed",
            "error": sticky.get("error") or "Previous add failed; retry to try again",
            "sticky": sticky,
            "tmdb_id": tid,
        }
    if sticky and sticky.get("status") == "in_flight":
        return {
            "ok": False,
            "status": "in_flight",
            "error": "Add already in progress",
            "sticky": sticky,
            "tmdb_id": tid,
        }

    # Already Arr-owned: treat as success and retire sourced stub if present.
    session = get_session()
    try:
        arr_row = (
            session.query(Movie)
            .filter(
                Movie.tmdbid == tid,
                Movie.is_deleted == False,  # noqa: E712
                Movie.instance_key != CATALOG_SOURCED_INSTANCE_KEY,
            )
            .first()
        )
        if arr_row is not None and not is_reserved_instance_key(arr_row.instance_key):
            arr_movie_id = int(arr_row.id)
            arr_key = str(arr_row.instance_key or "")
        else:
            arr_movie_id = 0
            arr_key = ""
    finally:
        session.close()
    if arr_movie_id:
        from services.catalog_sync import on_arr_movie_created

        retire = on_arr_movie_created(tmdbid=tid)
        clear_add_sticky(media_type="movie", canonical_id=cid)
        return {
            "ok": True,
            "status": "already_in_arr",
            "tmdb_id": tid,
            "instance_key": arr_key,
            "movie_id": arr_movie_id,
            "retired": retire,
        }

    target = resolve_movie_add_target(tmdb_id=tid)
    if not target:
        return {
            "ok": False,
            "status": "error",
            "error": "No Radarr target on any list for this title (and no global catalog target)",
            "tmdb_id": tid,
        }

    instance_key = str(target["arr_instance_key"])
    instance = settings.resolve_arr_instance("radarr", instance_key=instance_key)
    if not instance:
        err = f"Unknown Radarr instance {instance_key!r}"
        _set_add_sticky(
            media_type="movie",
            canonical_id=cid,
            status="failed",
            error=err,
            trigger=trigger,
            instance_key=instance_key,
            ttl_seconds=STICKY_FAILED_SECONDS,
        )
        return {"ok": False, "status": "error", "error": err, "tmdb_id": tid, "instance_key": instance_key}

    url = str(instance.get("url") or "")
    api_key = str(instance.get("api_key") or "")
    if not url or not api_key:
        err = f"Radarr instance {instance_key!r} is missing URL or API key"
        _set_add_sticky(
            media_type="movie",
            canonical_id=cid,
            status="failed",
            error=err,
            trigger=trigger,
            instance_key=instance_key,
            ttl_seconds=STICKY_FAILED_SECONDS,
        )
        return {"ok": False, "status": "error", "error": err, "tmdb_id": tid, "instance_key": instance_key}

    lock_session = get_session()
    try:
        with canonical_lock(
            lock_session, media_type="movie", canonical_id=cid, blocking=False
        ) as held:
            if not held:
                return {
                    "ok": False,
                    "status": "in_flight",
                    "error": "Add already in progress",
                    "tmdb_id": tid,
                }
            _set_add_sticky(
                media_type="movie",
                canonical_id=cid,
                status="in_flight",
                error=None,
                trigger=trigger,
                instance_key=instance_key,
                ttl_seconds=STICKY_IN_FLIGHT_SECONDS,
            )

            tag_ids: list[int] = []
            warnings: list[str] = []
            for label in _tag_labels_for_target(target):
                tag_id = arr_api.ensure_arr_tag(url=url, api_key=api_key, label=label)
                if tag_id is None:
                    warnings.append(f"Could not create or find tag {label!r} on {instance_key}")
                    continue
                if tag_id not in tag_ids:
                    tag_ids.append(tag_id)

            item = SimpleNamespace(tmdb_id=tid, imdb_id=None, title=title, year=year)
            results = arr_api.add_missing_titles(
                media_type="movie",
                url=url,
                api_key=api_key,
                items=[item],
                quality_profile_id=int(target["quality_profile_id"]),
                root_folder_path=str(target["root_folder_path"]),
                monitored=bool(monitored),
                search=bool(search),
                tag_ids=tag_ids,
                instance_key=instance_key,
            )
            row = results[0] if results else {"status": "error", "error": "No Arr result"}
            status = str(row.get("status") or "error")
            error = row.get("error")

            if status in ("ok", "skipped"):
                clear_add_sticky(media_type="movie", canonical_id=cid)
                # Retire sourced stub when Arr already had it (skipped) or webhook will
                # follow for a fresh add. Also try immediate retire for skipped.
                if status == "skipped":
                    try:
                        from services.catalog_sync import on_arr_movie_created

                        on_arr_movie_created(tmdbid=tid)
                    except Exception as exc:
                        logger.debug(
                            f"catalog_add: retire after skipped add failed tmdb={tid}: {exc}",
                            extra={"emoji_type": "debug"},
                        )
                logger.info(
                    f"catalog_add: tmdb={tid} status={status} instance={instance_key} "
                    f"monitored={monitored} search={search} trigger={trigger}",
                    extra={"emoji_type": "success"},
                )
                return {
                    "ok": True,
                    "status": status,
                    "tmdb_id": tid,
                    "instance_key": instance_key,
                    "source_id": target.get("source_id"),
                    "source_name": target.get("source_name"),
                    "monitored": bool(monitored),
                    "search": bool(search),
                    "trigger": trigger,
                    "warnings": warnings,
                    "arr_id": row.get("arr_id"),
                    "title": row.get("title"),
                }

            err = str(error or "Arr add failed")
            _set_add_sticky(
                media_type="movie",
                canonical_id=cid,
                status="failed",
                error=err,
                trigger=trigger,
                instance_key=instance_key,
                ttl_seconds=STICKY_FAILED_SECONDS,
            )
            logger.warning(
                f"catalog_add: tmdb={tid} failed instance={instance_key}: {err}",
                extra={"emoji_type": "warning"},
            )
            return {
                "ok": False,
                "status": "error",
                "error": err,
                "tmdb_id": tid,
                "instance_key": instance_key,
                "warnings": warnings,
                "trigger": trigger,
            }
    finally:
        lock_session.close()
