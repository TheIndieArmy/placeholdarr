"""Catalog source CRUD and stub totals for Settings / Phase 1b shell."""

from __future__ import annotations

from typing import Any

from core.config import settings
from services.catalog_identity import CATALOG_SOURCED_INSTANCE_KEY, is_reserved_instance_key
from services.postgres.db import get_session
from services.postgres.models import CatalogDismiss, CatalogSource, CatalogSourceMember, Movie


def is_reserved_key(key: Any) -> bool:
    return is_reserved_instance_key(key)

SOURCE_TYPES_V1 = (
    {"value": "tmdb_trending_day", "label": "TMDB Trending (today)"},
    {"value": "tmdb_trending_week", "label": "TMDB Trending (this week)"},
    {"value": "tmdb_popular", "label": "TMDB Popular"},
    {"value": "tmdb_discover", "label": "Discover (custom filters)"},
)

# Pre-split single Trending type → week feed.
_LEGACY_SOURCE_TYPE_ALIASES = {
    "tmdb_trending": "tmdb_trending_week",
}

DEFAULT_SOURCE_TYPE = "tmdb_trending_week"


def canonicalize_source_type(source_type: Any) -> str:
    st = str(source_type or DEFAULT_SOURCE_TYPE).strip().lower() or DEFAULT_SOURCE_TYPE
    return _LEGACY_SOURCE_TYPE_ALIASES.get(st, st)


MEDIA_TYPES_V1 = (
    {"value": "movie", "label": "Movies"},
)


def _normalize_int_id_list(raw: Any, *, limit: int = 40) -> list[int]:
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[int] = []
    seen: set[int] = set()
    for item in raw:
        try:
            value = int(item)
        except Exception:
            continue
        if value <= 0 or value in seen:
            continue
        seen.add(value)
        out.append(value)
        if len(out) >= limit:
            break
    return out


def _normalize_optional_year(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
    except Exception:
        return None
    if value < 1900 or value > 2100:
        return None
    return value


def _normalize_optional_vote(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except Exception:
        return None
    if value < 0 or value > 10:
        return None
    return round(value, 2)


def _normalize_config_object(cfg: dict[str, Any]) -> dict[str, Any]:
    """Normalize nested config keys we own; leave the rest intact."""
    out = dict(cfg)
    if "plex_collection" in out or out.get("plex_collection") is not None:
        from services.catalog_plex_collection import normalize_plex_collection_config

        out["plex_collection"] = normalize_plex_collection_config(out.get("plex_collection"))

    # Discover query controls (used when source_type is tmdb_discover).
    from services.tmdb_client import normalize_tmdb_sort_by

    if "sort_by" in out:
        out["sort_by"] = normalize_tmdb_sort_by(str(out.get("sort_by") or ""), "movie")
    if "genre_ids" in out:
        out["genre_ids"] = _normalize_int_id_list(out.get("genre_ids"))
    if "provider_ids" in out:
        out["provider_ids"] = _normalize_int_id_list(out.get("provider_ids"))
    if "year_from" in out:
        year_from = _normalize_optional_year(out.get("year_from"))
        if year_from is None:
            out.pop("year_from", None)
        else:
            out["year_from"] = year_from
    if "year_to" in out:
        year_to = _normalize_optional_year(out.get("year_to"))
        if year_to is None:
            out.pop("year_to", None)
        else:
            out["year_to"] = year_to
    if "min_vote_average" in out:
        min_vote = _normalize_optional_vote(out.get("min_vote_average"))
        if min_vote is None:
            out.pop("min_vote_average", None)
        else:
            out["min_vote_average"] = min_vote
    year_from = out.get("year_from")
    year_to = out.get("year_to")
    if isinstance(year_from, int) and isinstance(year_to, int) and year_from > year_to:
        out["year_from"], out["year_to"] = year_to, year_from
    return out


def _source_to_dict(row: CatalogSource) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "name": str(row.name or ""),
        "source_type": canonicalize_source_type(row.source_type),
        "media_type": str(row.media_type or "movie"),
        "enabled": bool(row.enabled),
        "cap_n": int(row.cap_n or 50),
        "config": dict(row.config or {}) if isinstance(row.config, dict) else {},
        "plex_collection_keys": (
            dict(row.plex_collection_keys)
            if isinstance(getattr(row, "plex_collection_keys", None), dict)
            else None
        ),
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
        "last_run_summary": row.last_run_summary if isinstance(row.last_run_summary, dict) else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_source_type_options() -> list[dict[str, str]]:
    return [dict(x) for x in SOURCE_TYPES_V1]


def _movie_ownership_sets(session, tmdb_ids: list[int]) -> tuple[set[int], set[int]]:
    """Return (arr_owned, sourced) tmdb id sets for live Movie rows."""
    arr_owned: set[int] = set()
    sourced: set[int] = set()
    if not tmdb_ids:
        return arr_owned, sourced
    for tid, key in (
        session.query(Movie.tmdbid, Movie.instance_key)
        .filter(
            Movie.tmdbid.in_(tuple(tmdb_ids)),
            Movie.is_deleted == False,  # noqa: E712
        )
        .all()
    ):
        tid_i = int(tid)
        if is_reserved_key(key):
            sourced.add(tid_i)
        else:
            arr_owned.add(tid_i)
    return arr_owned, sourced


def _prune_days_for_source(source: CatalogSource | None) -> int:
    cfg = source.config if source is not None and isinstance(source.config, dict) else {}
    try:
        days = int(cfg.get("prune_days") or 7)
    except Exception:
        days = 7
    return max(1, min(90, days))


def _prune_hint_for_member(m: CatalogSourceMember, prune_days: int) -> str | None:
    if m.missing_since is None:
        return None
    # Prune also needs enough successful syncs; avoid a hard countdown.
    try:
        from datetime import datetime, timezone

        since = m.missing_since
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - since).total_seconds() / 86400.0
        remaining = max(0, int(prune_days - elapsed + 0.999))
        if remaining <= 0:
            return "waiting on sync"
        return f"eligible in ~{remaining}d"
    except Exception:
        return "waiting on sync"


def _member_preview_dict(
    m: CatalogSourceMember,
    *,
    arr_owned: set[int],
    sourced: set[int],
    prune_days: int = 7,
) -> dict[str, Any]:
    """Asset + lifecycle fields; stub_state kept deprecated for one release."""
    tid = int(m.canonical_id) if str(m.canonical_id).isdigit() else 0
    lifecycle = "leaving" if m.missing_since is not None else "active"
    asset_reason = str(m.not_stubbed_reason) if m.not_stubbed_reason else None
    if asset_reason:
        asset = "none"
    elif tid in arr_owned:
        asset = "arr"
    elif tid in sourced:
        asset = "sourced"
    else:
        asset = "none"

    # Deprecated combined field (Leaving unreachable when stub exists — keep for old clients).
    if asset_reason:
        stub_state = "not_stubbed"
    elif asset == "arr":
        stub_state = "arr"
    elif asset == "sourced":
        stub_state = "sourced"
    elif lifecycle == "leaving":
        stub_state = "leaving"
    else:
        stub_state = "pending"

    last_rank = int(m.rank) if m.rank is not None else None
    return {
        "rank": None if lifecycle == "leaving" else last_rank,
        "last_rank": last_rank if lifecycle == "leaving" else None,
        "tmdb_id": tid or None,
        "canonical_id": str(m.canonical_id),
        "title": m.title,
        "year": m.year,
        "poster_url": m.poster_url,
        "not_stubbed_reason": m.not_stubbed_reason,
        "asset": asset,
        "asset_reason": asset_reason,
        "lifecycle": lifecycle,
        "leaving_since": m.missing_since.isoformat() if m.missing_since else None,
        "missing_since": m.missing_since.isoformat() if m.missing_since else None,
        "prune_hint": _prune_hint_for_member(m, prune_days),
        "stub_state": stub_state,
    }


def _preview_groups_from_members(
    session,
    source_id: int,
    *,
    active_limit: int = 20,
    dropped_limit: int = 12,
) -> dict[str, Any]:
    """Active (by rank) + dropped-off (by missing_since) groups for filmstrips."""
    act_lim = max(1, min(int(active_limit or 20), 24))
    drop_lim = max(0, min(int(dropped_limit or 12), 24))
    source = session.get(CatalogSource, int(source_id))
    prune_days = _prune_days_for_source(source)

    active_q = (
        session.query(CatalogSourceMember)
        .filter(
            CatalogSourceMember.source_id == int(source_id),
            CatalogSourceMember.missing_since.is_(None),
        )
        .order_by(CatalogSourceMember.rank.asc())
    )
    active_total = active_q.count()
    active_rows = active_q.limit(act_lim).all()

    dropped_q = (
        session.query(CatalogSourceMember)
        .filter(
            CatalogSourceMember.source_id == int(source_id),
            CatalogSourceMember.missing_since.isnot(None),
        )
        .order_by(CatalogSourceMember.missing_since.asc())
    )
    dropped_total = dropped_q.count()
    dropped_rows = dropped_q.limit(drop_lim).all() if drop_lim else []

    tmdb_ids = [
        int(m.canonical_id)
        for m in (*active_rows, *dropped_rows)
        if str(m.canonical_id).isdigit()
    ]
    arr_owned, sourced = _movie_ownership_sets(session, tmdb_ids)
    active_items = [
        _member_preview_dict(m, arr_owned=arr_owned, sourced=sourced, prune_days=prune_days)
        for m in active_rows
    ]
    dropped_items = [
        _member_preview_dict(m, arr_owned=arr_owned, sourced=sourced, prune_days=prune_days)
        for m in dropped_rows
    ]
    return {
        "preview_items": active_items,
        "preview_dropped_off": dropped_items,
        "preview_active_total": int(active_total),
        "preview_dropped_off_total": int(dropped_total),
    }


def _preview_items_from_members(
    session,
    source_id: int,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Backward-compatible: active membership sample only."""
    return _preview_groups_from_members(session, source_id, active_limit=limit, dropped_limit=0)[
        "preview_items"
    ]


def list_sources(*, include_preview: bool = True, preview_limit: int = 20) -> list[dict[str, Any]]:
    session = get_session()
    try:
        rows = session.query(CatalogSource).order_by(CatalogSource.id.asc()).all()
        rewritten = False
        out = []
        for r in rows:
            # Quietly rewrite pre-split tmdb_trending → tmdb_trending_week.
            raw_st = str(r.source_type or "").strip().lower()
            canon = canonicalize_source_type(raw_st)
            if raw_st and raw_st != canon:
                r.source_type = canon
                rewritten = True
            d = _source_to_dict(r)
            if include_preview:
                groups = _preview_groups_from_members(
                    session, int(r.id), active_limit=preview_limit, dropped_limit=12
                )
                d.update(groups)
                d["preview_source"] = (
                    "membership"
                    if (groups["preview_items"] or groups["preview_dropped_off"])
                    else "none"
                )
            out.append(d)
        if rewritten:
            session.commit()
        return out
    finally:
        session.close()


def preview_list(payload: dict[str, Any]) -> dict[str, Any]:
    """Dry-run TMDB preview for the editor / unsynced list rows."""
    from services.catalog_sync import preview_catalog_list

    source_type = canonicalize_source_type(payload.get("source_type"))
    try:
        cap_n = int(payload.get("cap_n") or 50)
    except Exception as exc:
        raise ValueError("cap_n must be an integer") from exc
    cfg = payload.get("config")
    if cfg is not None and not isinstance(cfg, dict):
        raise ValueError("config must be an object")
    source_id = payload.get("source_id")
    sid = int(source_id) if source_id is not None else None
    limit = payload.get("limit")
    lim = int(limit) if limit is not None else None
    return preview_catalog_list(
        source_type=source_type,
        cap_n=cap_n,
        config=cfg if isinstance(cfg, dict) else {},
        source_id=sid,
        limit=lim,
        media_type=str(payload.get("media_type") or "movie"),
    )


def get_source(source_id: int) -> dict[str, Any] | None:
    session = get_session()
    try:
        row = session.get(CatalogSource, int(source_id))
        return _source_to_dict(row) if row else None
    finally:
        session.close()


def _normalize_payload(payload: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not partial or "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("name is required")
        if len(name) > 200:
            raise ValueError("name must be 200 characters or fewer")
        out["name"] = name
    if not partial or "source_type" in payload:
        st = canonicalize_source_type(payload.get("source_type"))
        allowed = {x["value"] for x in SOURCE_TYPES_V1}
        if st not in allowed:
            raise ValueError(f"source_type must be one of {sorted(allowed)}")
        out["source_type"] = st
    if not partial or "media_type" in payload:
        mt = str(payload.get("media_type") or "movie").strip().lower()
        if mt != "movie":
            raise ValueError("Only movie media_type is supported in v1")
        out["media_type"] = mt
    if not partial or "enabled" in payload:
        out["enabled"] = bool(payload.get("enabled", True))
    if not partial or "cap_n" in payload:
        try:
            cap = int(payload.get("cap_n", 50))
        except Exception as exc:
            raise ValueError("cap_n must be an integer") from exc
        if cap < 1 or cap > 500:
            raise ValueError("cap_n must be between 1 and 500")
        out["cap_n"] = cap
    if not partial or "config" in payload:
        cfg = payload.get("config")
        if cfg is None:
            out["config"] = {}
        elif isinstance(cfg, dict):
            out["config"] = _normalize_config_object(cfg)
        else:
            raise ValueError("config must be an object")
    return out


def create_source(payload: dict[str, Any]) -> dict[str, Any]:
    data = _normalize_payload(payload, partial=False)
    session = get_session()
    try:
        row = CatalogSource(**data)
        session.add(row)
        session.commit()
        session.refresh(row)
        return _source_to_dict(row)
    finally:
        session.close()


def update_source(source_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    data = _normalize_payload(payload, partial=True)
    session = get_session()
    teardown = False
    try:
        row = session.get(CatalogSource, int(source_id))
        if row is None:
            raise LookupError("source not found")
        from services.catalog_plex_collection import plex_collection_prefs

        prev_enabled = bool(row.enabled)
        prev_plex = plex_collection_prefs(row.config)
        for k, v in data.items():
            setattr(row, k, v)
        session.add(row)
        session.commit()
        session.refresh(row)
        next_enabled = bool(row.enabled)
        next_plex = plex_collection_prefs(row.config)
        was_maintaining = prev_enabled and bool(prev_plex.get("enabled"))
        still_maintaining = next_enabled and bool(next_plex.get("enabled"))
        teardown = was_maintaining and not still_maintaining
        out = _source_to_dict(row)
    finally:
        session.close()

    if teardown:
        from services.catalog_plex_collection import teardown_catalog_source_plex_collection

        # Source row still exists; clear the shelf when Maintain / list enable turns off.
        teardown_catalog_source_plex_collection(int(source_id), force=False)
        refreshed = get_source(int(source_id))
        if refreshed is not None:
            out = refreshed
    return out


def delete_source(source_id: int) -> dict[str, Any]:
    """Delete a source and retire orphaned sourced stubs."""
    from services.catalog_plex_collection import teardown_catalog_source_plex_collection

    # Tear down owned Plex collection while ratingKeys / config still exist.
    plex_teardown = teardown_catalog_source_plex_collection(int(source_id), force=True)

    session = get_session()
    orphan_ids: list[str] = []
    try:
        row = session.get(CatalogSource, int(source_id))
        if row is None:
            raise LookupError("source not found")
        members = (
            session.query(CatalogSourceMember)
            .filter(CatalogSourceMember.source_id == int(source_id))
            .all()
        )
        member_count = len(members)
        orphan_ids = [str(m.canonical_id) for m in members if m.canonical_id]
        name = str(row.name or "")
        session.delete(row)
        session.commit()
    finally:
        session.close()

    from services.catalog_sync import cleanup_after_source_deleted

    stubs_removed = cleanup_after_source_deleted(int(source_id), orphan_ids)
    return {
        "ok": True,
        "deleted_id": int(source_id),
        "name": name,
        "memberships_removed": int(member_count),
        "sourced_stubs_removed": int(stubs_removed),
        "plex_collection": plex_teardown,
        "note": "List removed. Titles only on this list had their sourced placeholders cleared.",
    }


def _leaving_soon_tmdb_ids(session) -> set[int]:
    """Title-level Leaving soon: sourced stub will not survive list prune.

    Requires a live catalog_sourced stub, no Arr row, no active memberships,
    at least one dropped-off membership, and no sticky in-flight/failed add.
    """
    from datetime import datetime, timezone

    from services.catalog_identity import reserved_instance_keys_for_sql
    from services.postgres.models import CatalogAddSticky

    reserved = reserved_instance_keys_for_sql()
    sourced_ids = {
        int(tid)
        for (tid,) in session.query(Movie.tmdbid)
        .filter(
            Movie.instance_key == CATALOG_SOURCED_INSTANCE_KEY,
            Movie.is_deleted == False,  # noqa: E712
            Movie.tmdbid.isnot(None),
        )
        .all()
        if tid is not None
    }
    if not sourced_ids:
        return set()

    arr_ids = {
        int(tid)
        for (tid,) in session.query(Movie.tmdbid)
        .filter(
            Movie.tmdbid.in_(tuple(sourced_ids)),
            Movie.is_deleted == False,  # noqa: E712
            ~Movie.instance_key.in_(reserved),
        )
        .distinct()
        .all()
        if tid is not None
    }
    candidates = sourced_ids - arr_ids
    if not candidates:
        return set()

    active_ids = {
        int(cid)
        for (cid,) in session.query(CatalogSourceMember.canonical_id)
        .filter(
            CatalogSourceMember.media_type == "movie",
            CatalogSourceMember.canonical_id.in_(tuple(str(t) for t in candidates)),
            CatalogSourceMember.missing_since.is_(None),
        )
        .distinct()
        .all()
        if cid and str(cid).isdigit()
    }
    dropped_ids = {
        int(cid)
        for (cid,) in session.query(CatalogSourceMember.canonical_id)
        .filter(
            CatalogSourceMember.media_type == "movie",
            CatalogSourceMember.canonical_id.in_(tuple(str(t) for t in candidates)),
            CatalogSourceMember.missing_since.isnot(None),
        )
        .distinct()
        .all()
        if cid and str(cid).isdigit()
    }
    leaving = dropped_ids - active_ids
    if not leaving:
        return set()

    now = datetime.now(timezone.utc)
    sticky_ids = {
        int(cid)
        for (cid,) in session.query(CatalogAddSticky.canonical_id)
        .filter(
            CatalogAddSticky.media_type == "movie",
            CatalogAddSticky.canonical_id.in_(tuple(str(t) for t in leaving)),
            CatalogAddSticky.status.in_(("in_flight", "failed")),
            CatalogAddSticky.expires_at > now,
        )
        .all()
        if cid and str(cid).isdigit()
    }
    return leaving - sticky_ids


def stub_totals() -> dict[str, Any]:
    """Split counts for Catalog overview / Settings."""
    from services.catalog_identity import reserved_instance_keys_for_sql

    session = get_session()
    try:
        # Distinct titles with at least one active membership.
        on_lists_now = (
            session.query(CatalogSourceMember.canonical_id)
            .filter(
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.missing_since.is_(None),
            )
            .distinct()
            .count()
        )
        # Membership-scoped dropped-off rows (for diagnostics; UI prefers Leaving soon).
        dropped_off_memberships = (
            session.query(CatalogSourceMember)
            .filter(CatalogSourceMember.missing_since.isnot(None))
            .count()
        )
        not_stubbed = (
            session.query(CatalogSourceMember.canonical_id)
            .filter(
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.missing_since.is_(None),
                CatalogSourceMember.not_stubbed_reason.isnot(None),
            )
            .distinct()
            .count()
        )
        sourced_stubs = (
            session.query(Movie)
            .filter(
                Movie.instance_key == CATALOG_SOURCED_INSTANCE_KEY,
                Movie.is_deleted == False,  # noqa: E712
            )
            .count()
        )
        dismissed = (
            session.query(CatalogDismiss)
            .filter(CatalogDismiss.undone_at.is_(None))
            .count()
        )
        reserved = reserved_instance_keys_for_sql()
        active_member_tmdb = [
            int(r[0])
            for r in session.query(CatalogSourceMember.canonical_id)
            .filter(
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.missing_since.is_(None),
            )
            .distinct()
            .all()
            if r[0] and str(r[0]).isdigit()
        ]
        covered = 0
        if active_member_tmdb:
            covered = (
                session.query(Movie.tmdbid)
                .filter(
                    Movie.tmdbid.in_(tuple(active_member_tmdb)),
                    Movie.is_deleted == False,  # noqa: E712
                    ~Movie.instance_key.in_(reserved),
                )
                .distinct()
                .count()
            )
        leaving_soon = len(_leaving_soon_tmdb_ids(session))
        # Legacy key `members` kept as active distinct titles for older clients.
        members = int(on_lists_now)
    finally:
        session.close()

    return {
        "members": int(members),
        "on_lists_now": int(on_lists_now),
        "covered_by_arr": int(covered),
        "not_stubbed": int(not_stubbed),
        "sourced_stubs": int(sourced_stubs),
        # Stub-survival Leaving soon (Overview / Library filter).
        "leaving": int(leaving_soon),
        "leaving_soon": int(leaving_soon),
        "dropped_off_memberships": int(dropped_off_memberships),
        "dismissed": int(dismissed),
    }


def remove_all_sourced_stubs(*, confirm: bool = False) -> dict[str, Any]:
    """Remove every live catalog_sourced movie stub (does not clear dismissals)."""
    from services.catalog_sync import _materialize_movie_ids, _retire_sourced_movie

    session = get_session()
    count = 0
    removed = 0
    ids: list[int] = []
    try:
        stubs = (
            session.query(Movie)
            .filter(
                Movie.instance_key == CATALOG_SOURCED_INSTANCE_KEY,
                Movie.is_deleted == False,  # noqa: E712
            )
            .all()
        )
        count = len(stubs)
        if not confirm:
            return {
                "ok": False,
                "needs_confirm": True,
                "sourced_stubs": count,
                "message": "Confirm to remove all sourced placeholders. Hidden titles stay hidden.",
            }
        for m in stubs:
            if _retire_sourced_movie(session, m, reason="remove_all_user"):
                removed += 1
                ids.append(int(m.id))
        session.commit()
    except Exception as exc:
        session.rollback()
        return {"ok": False, "error": str(exc)}
    finally:
        session.close()
    _materialize_movie_ids(ids)
    return {
        "ok": True,
        "removed": removed,
        "sourced_stubs_before": count,
        "message": f"Removed {removed} sourced placeholder(s). Hidden titles were not cleared.",
        "dismissals_cleared": False,
    }


def list_source_members(source_id: int, *, limit: int = 200) -> dict[str, Any]:
    """Membership preview (asset + lifecycle; active then dropped-off)."""
    session = get_session()
    try:
        source = session.get(CatalogSource, int(source_id))
        if source is None:
            raise LookupError("source not found")
        lim = max(1, min(int(limit or 200), 500))
        prune_days = _prune_days_for_source(source)
        active_rows = (
            session.query(CatalogSourceMember)
            .filter(
                CatalogSourceMember.source_id == int(source_id),
                CatalogSourceMember.missing_since.is_(None),
            )
            .order_by(CatalogSourceMember.rank.asc())
            .limit(lim)
            .all()
        )
        remaining = max(0, lim - len(active_rows))
        dropped_rows = (
            session.query(CatalogSourceMember)
            .filter(
                CatalogSourceMember.source_id == int(source_id),
                CatalogSourceMember.missing_since.isnot(None),
            )
            .order_by(CatalogSourceMember.missing_since.asc())
            .limit(remaining)
            .all()
            if remaining
            else []
        )
        rows = [*active_rows, *dropped_rows]
        tmdb_ids = [int(m.canonical_id) for m in rows if str(m.canonical_id).isdigit()]
        arr_owned, sourced = _movie_ownership_sets(session, tmdb_ids)
        members = []
        for m in rows:
            item = _member_preview_dict(
                m, arr_owned=arr_owned, sourced=sourced, prune_days=prune_days
            )
            item["id"] = int(m.id)
            members.append(item)
        return {
            "source": _source_to_dict(source),
            "members": members,
            "count": len(members),
            "active_count": len(active_rows),
            "dropped_off_count": (
                session.query(CatalogSourceMember)
                .filter(
                    CatalogSourceMember.source_id == int(source_id),
                    CatalogSourceMember.missing_since.isnot(None),
                )
                .count()
            ),
        }
    finally:
        session.close()


def dismiss_title(*, media_type: str = "movie", canonical_id: str) -> dict[str, Any]:
    """Hide a title from all sources (keeps membership slot; retires sourced stub)."""
    mt = str(media_type or "movie").strip().lower() or "movie"
    cid = str(canonical_id or "").strip()
    if not cid:
        raise ValueError("canonical_id is required")
    session = get_session()
    retired_id = None
    try:
        row = (
            session.query(CatalogDismiss)
            .filter(CatalogDismiss.media_type == mt, CatalogDismiss.canonical_id == cid)
            .first()
        )
        now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        if row is None:
            row = CatalogDismiss(media_type=mt, canonical_id=cid, dismissed_at=now, undone_at=None)
        else:
            row.dismissed_at = now
            row.undone_at = None
        session.add(row)
        # Mark active memberships not_stubbed
        for mem in (
            session.query(CatalogSourceMember)
            .filter(
                CatalogSourceMember.media_type == mt,
                CatalogSourceMember.canonical_id == cid,
            )
            .all()
        ):
            mem.not_stubbed_reason = "dismissed"
            session.add(mem)
        if mt == "movie" and cid.isdigit():
            movie = (
                session.query(Movie)
                .filter(
                    Movie.tmdbid == int(cid),
                    Movie.instance_key == CATALOG_SOURCED_INSTANCE_KEY,
                    Movie.is_deleted == False,  # noqa: E712
                )
                .first()
            )
            if movie:
                from services.catalog_sync import _retire_sourced_movie

                if _retire_sourced_movie(session, movie, reason="dismissed"):
                    retired_id = int(movie.id)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    if retired_id:
        from services.catalog_sync import _materialize_movie_ids

        _materialize_movie_ids([retired_id])
    return {"ok": True, "media_type": mt, "canonical_id": cid, "dismissed": True}


def undo_dismiss(*, media_type: str = "movie", canonical_id: str) -> dict[str, Any]:
    mt = str(media_type or "movie").strip().lower() or "movie"
    cid = str(canonical_id or "").strip()
    if not cid:
        raise ValueError("canonical_id is required")
    session = get_session()
    try:
        row = (
            session.query(CatalogDismiss)
            .filter(CatalogDismiss.media_type == mt, CatalogDismiss.canonical_id == cid)
            .first()
        )
        if row is None:
            return {"ok": True, "media_type": mt, "canonical_id": cid, "undone": False}
        now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        row.undone_at = now
        session.add(row)
        for mem in (
            session.query(CatalogSourceMember)
            .filter(
                CatalogSourceMember.media_type == mt,
                CatalogSourceMember.canonical_id == cid,
                CatalogSourceMember.not_stubbed_reason == "dismissed",
            )
            .all()
        ):
            mem.not_stubbed_reason = None
            session.add(mem)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return {"ok": True, "media_type": mt, "canonical_id": cid, "undone": True}


def memberships_for_tmdb(tmdb_id: int) -> list[dict[str, Any]]:
    """Library chips: active and dropped-off memberships for a TMDB id.

    Active first (by source id / rank), then dropped-off (by missing_since).
    """
    session = get_session()
    try:
        rows = (
            session.query(CatalogSourceMember, CatalogSource)
            .join(CatalogSource, CatalogSource.id == CatalogSourceMember.source_id)
            .filter(
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.canonical_id == str(int(tmdb_id)),
            )
            .order_by(CatalogSource.id.asc(), CatalogSourceMember.rank.asc())
            .all()
        )
        active: list[dict[str, Any]] = []
        dropped: list[dict[str, Any]] = []
        for mem, src in rows:
            prune_days = _prune_days_for_source(src)
            lifecycle = "leaving" if mem.missing_since is not None else "active"
            last_rank = int(mem.rank) if mem.rank is not None else None
            entry = {
                "source_id": int(src.id),
                "source_name": str(src.name or ""),
                "source_type": str(src.source_type or ""),
                "lifecycle": lifecycle,
                "rank": None if lifecycle == "leaving" else last_rank,
                "last_rank": last_rank if lifecycle == "leaving" else None,
                "leaving_since": mem.missing_since.isoformat() if mem.missing_since else None,
                "prune_hint": _prune_hint_for_member(mem, prune_days),
                "not_stubbed_reason": mem.not_stubbed_reason,
            }
            if lifecycle == "leaving":
                dropped.append(entry)
            else:
                active.append(entry)
        dropped.sort(key=lambda e: e.get("leaving_since") or "")
        return [*active, *dropped]
    finally:
        session.close()


def title_catalog_flags_for_tmdb(tmdb_id: int) -> dict[str, Any]:
    """Title-level Catalog flags for Library list/detail payloads."""
    from services.catalog_identity import reserved_instance_keys_for_sql

    session = get_session()
    try:
        tid = int(tmdb_id)
        reserved = reserved_instance_keys_for_sql()
        has_sourced = (
            session.query(Movie.id)
            .filter(
                Movie.tmdbid == tid,
                Movie.instance_key == CATALOG_SOURCED_INSTANCE_KEY,
                Movie.is_deleted == False,  # noqa: E712
            )
            .first()
            is not None
        )
        has_arr = (
            session.query(Movie.id)
            .filter(
                Movie.tmdbid == tid,
                Movie.is_deleted == False,  # noqa: E712
                ~Movie.instance_key.in_(reserved),
            )
            .first()
            is not None
        )
        mems = (
            session.query(CatalogSourceMember.missing_since)
            .filter(
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.canonical_id == str(tid),
            )
            .all()
        )
        has_active = any(m[0] is None for m in mems)
        has_dropped = any(m[0] is not None for m in mems)
        leaving_soon_ids = _leaving_soon_tmdb_ids(session) if has_sourced and has_dropped else set()
        return {
            "not_in_arr": bool(has_sourced and not has_arr),
            "on_list_active": bool(has_active),
            "leaving_soon": tid in leaving_soon_ids,
            "has_dropped_off": bool(has_dropped),
        }
    finally:
        session.close()


def _region_options() -> list[dict[str, str]]:
    options = [{"value": "ALL", "label": "All regions"}]
    try:
        from services import tmdb_client

        if tmdb_client.tmdb_configured():
            for row in tmdb_client.fetch_regions():
                code = str(row.get("code") or "").strip().upper()
                name = str(row.get("name") or code).strip()
                if code:
                    options.append({"value": code, "label": f"{name} ({code})"})
    except Exception:
        pass
    seen = {o["value"] for o in options}
    for row in (
        {"value": "US", "label": "United States (US)"},
        {"value": "CA", "label": "Canada (CA)"},
        {"value": "GB", "label": "United Kingdom (GB)"},
    ):
        if row["value"] not in seen:
            options.append(row)
    return options


def _language_options() -> list[dict[str, str]]:
    return [
        {"value": "", "label": "All languages"},
        {"value": "en", "label": "English (en)"},
        {"value": "de", "label": "German (de)"},
        {"value": "fr", "label": "French (fr)"},
        {"value": "es", "label": "Spanish (es)"},
        {"value": "it", "label": "Italian (it)"},
        {"value": "pt", "label": "Portuguese (pt)"},
        {"value": "ja", "label": "Japanese (ja)"},
        {"value": "ko", "label": "Korean (ko)"},
        {"value": "zh", "label": "Chinese (zh)"},
    ]


def suggested_dest() -> dict[str, Any]:
    """Placeholder movie folder / Plex section used to prefill Settings."""
    folder = str(getattr(settings, "MOVIE_LIBRARY_FOLDER", "") or "").strip()
    plex_raw = getattr(settings, "PLEX_MOVIE_SECTION_ID", 0) or 0
    try:
        plex_id = int(plex_raw)
    except Exception:
        plex_id = 0
    return {"dest_folder": folder, "plex_section_id": plex_id if plex_id > 0 else 0}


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


def readiness() -> dict[str, Any]:
    """Whether sourcing can be enabled / Run with current settings."""
    from services.catalog_sync import sync_is_running

    enabled = bool(getattr(settings, "ENABLE_CATALOG_SOURCING", False))
    dest = str(getattr(settings, "CATALOG_SOURCED_DEST_FOLDER", "") or "").strip()
    sources = list_sources()
    lists_with_arr = sum(1 for s in sources if _list_has_arr_target(s.get("config")))
    missing: list[str] = []
    if not dest:
        missing.append("sourced_dest")
    if sources and lists_with_arr == 0:
        missing.append("list_arr_target")
    ready = bool(dest) and (not sources or lists_with_arr > 0)
    return {
        "enabled": enabled,
        "ready": ready,
        "missing": missing,
        "has_dest": bool(dest),
        "has_radarr_target": lists_with_arr > 0,
        "lists_with_arr_target": lists_with_arr,
        "source_count": len(sources),
        "run_available": ready and enabled,
        "run_note": (
            "Run sync to refresh list membership and create sourced placeholders."
            if ready
            else "Add a destination and at least one list with a Radarr target before running sync."
        ),
        "suggested_dest": suggested_dest(),
        "region_options": _region_options(),
        "language_options": _language_options(),
        "sync_running": sync_is_running(),
    }
