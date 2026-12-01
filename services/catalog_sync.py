"""Catalog source sync: TMDB seed, exact top-N membership, prune, movie stubs.

Phase 2a/2b runner. Movies only in v1.
"""

from __future__ import annotations

import os
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any

from core.config import settings
from core.logger import logger
from services.catalog_identity import (
    CATALOG_SOURCED_INSTANCE_KEY,
    apply_sourced_instance_identity,
    is_reserved_instance_key,
    reserved_instance_keys_for_sql,
)
from services.postgres.db import get_session
from services.postgres.models import CatalogDismiss, CatalogSource, CatalogSourceMember, Movie
from services.source_of_truth.sync_runner import _movie_folder_name, _upsert_movie

_SYNC_LOCK = threading.Lock()
_SYNC_RUNNING = False


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _poster_url(poster_path: Any) -> str | None:
    try:
        from services.tmdb_client import poster_image_url

        return poster_image_url(poster_path, size="w500")
    except Exception:
        return None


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


def _config_int_list(raw: Any, *, limit: int = 40) -> list[int]:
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


def _config_optional_int(raw: Any, *, lo: int, hi: int) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
    except Exception:
        return None
    if value < lo or value > hi:
        return None
    return value


def _config_optional_float(raw: Any, *, lo: float, hi: float) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except Exception:
        return None
    if value < lo or value > hi:
        return None
    return value


def _prune_days(config: Any) -> int:
    try:
        days = int((config or {}).get("prune_days", 7))
    except Exception:
        days = 7
    return max(1, min(90, days))


def fetch_tmdb_items_for_params(
    *,
    source_type: str,
    cap_n: int,
    config: dict[str, Any] | None = None,
    media_type: str = "movie",
) -> list[dict[str, Any]]:
    """Return normalized TMDB items (may be longer than cap; caller slices). No DB writes."""
    from services import tmdb_client

    if not tmdb_client.tmdb_configured():
        raise RuntimeError("TMDB is not configured")

    mt = str(media_type or "movie").strip().lower()
    if mt != "movie":
        raise RuntimeError("Only movie sources are supported in v1")

    cfg = config if isinstance(config, dict) else {}
    cap = max(1, min(int(cap_n or 50), 500))
    # Over-fetch a bit for headroom; locale filters use Discover with_original_language
    # so exact top-N stays honest without client-side language post-filter.
    fetch_limit = min(500, max(cap * 3, cap + 40))
    region = str(cfg.get("region") or "ALL").strip().upper() or "ALL"
    lang = str(cfg.get("original_language") or "").strip().lower()
    region_arg = None if region == "ALL" else region
    lang_arg = lang or None

    from services.catalog_sources import canonicalize_source_type

    st = canonicalize_source_type(source_type)

    if st == "tmdb_trending_day":
        # Pure TMDB /trending/.../day feed. No region or original-language filter.
        return tmdb_client.fetch_trending("movie", window="day", limit=fetch_limit)

    if st == "tmdb_trending_week":
        # Pure TMDB /trending/.../week feed. No region or original-language filter.
        return tmdb_client.fetch_trending("movie", window="week", limit=fetch_limit)

    if st == "tmdb_popular":
        # Popular via Discover so region + with_original_language keep exact top-N honest
        # (same spirit as Seerr Popular; TMDB documents /movie/popular as Discover-like).
        return tmdb_client.fetch_discover(
            "movie",
            region=region_arg,
            original_language=lang_arg,
            sort_by="popularity.desc",
            limit=fetch_limit,
        )

    if st == "tmdb_discover":
        genre_ids = _config_int_list(cfg.get("genre_ids"))
        provider_ids = _config_int_list(cfg.get("provider_ids"))
        year_from = _config_optional_int(cfg.get("year_from"), lo=1900, hi=2100)
        year_to = _config_optional_int(cfg.get("year_to"), lo=1900, hi=2100)
        min_vote = _config_optional_float(cfg.get("min_vote_average"), lo=0.0, hi=10.0)
        sort_by = tmdb_client.normalize_tmdb_sort_by(
            str(cfg.get("sort_by") or "popularity.desc"),
            "movie",
        )
        return tmdb_client.fetch_discover(
            "movie",
            region=region_arg,
            watch_region=region_arg,
            original_language=lang_arg,
            sort_by=sort_by,
            genre_ids=genre_ids or None,
            provider_ids=provider_ids or None,
            year_from=year_from,
            year_to=year_to,
            min_vote_average=min_vote,
            limit=fetch_limit,
        )

    raise RuntimeError(f"Unsupported source_type: {st}")


def _fetch_source_items(source: CatalogSource) -> list[dict[str, Any]]:
    cfg = source.config if isinstance(source.config, dict) else {}
    return fetch_tmdb_items_for_params(
        source_type=str(source.source_type or "tmdb_trending_week"),
        cap_n=int(source.cap_n or 50),
        config=cfg,
        media_type=str(source.media_type or "movie"),
    )


def preview_catalog_list(
    *,
    source_type: str,
    cap_n: int = 50,
    config: dict[str, Any] | None = None,
    source_id: int | None = None,
    limit: int | None = None,
    media_type: str = "movie",
) -> dict[str, Any]:
    """Dry-run ranked preview (TMDB). Optionally annotate with DB membership/Arr state."""
    cfg = config if isinstance(config, dict) else {}
    cap = max(1, min(int(cap_n or 50), 500))
    lim = max(1, min(int(limit if limit is not None else cap), 500))
    try:
        raw = fetch_tmdb_items_for_params(
            source_type=source_type,
            cap_n=cap,
            config=cfg,
            media_type=media_type,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc), "items": [], "count": 0, "source": "tmdb"}

    window = raw[:cap][:lim]
    ignore_lookahead = _list_ignores_lookahead(cfg)
    dismissed: set[str] = set()
    arr_owned: set[int] = set()
    sourced: set[int] = set()
    member_by_cid: dict[str, Any] = {}
    session = get_session()
    try:
        dismissed = _dismissed_ids(session, "movie")
        tmdb_ids = {int(it.get("tmdb_id") or 0) for it in window if int(it.get("tmdb_id") or 0)}
        if tmdb_ids:
            arr_owned = _arr_owns_tmdb_ids(session, tmdb_ids)
            reserved = reserved_instance_keys_for_sql()
            for tid, key in (
                session.query(Movie.tmdbid, Movie.instance_key)
                .filter(
                    Movie.tmdbid.in_(tuple(tmdb_ids)),
                    Movie.is_deleted == False,  # noqa: E712
                    Movie.instance_key.in_(reserved),
                )
                .all()
            ):
                sourced.add(int(tid))
        if source_id is not None:
            for mem in (
                session.query(CatalogSourceMember)
                .filter(CatalogSourceMember.source_id == int(source_id))
                .all()
            ):
                member_by_cid[str(mem.canonical_id)] = mem
    finally:
        session.close()

    items: list[dict[str, Any]] = []
    for idx, item in enumerate(window, start=1):
        tid = int(item.get("tmdb_id") or 0)
        if not tid:
            continue
        cid = str(tid)
        year = item.get("year")
        try:
            year_i = int(year) if year is not None else None
        except Exception:
            year_i = None
        reason = None
        if cid in dismissed:
            reason = "dismissed"
        else:
            reason = not_stubbed_reason_for_item(item, ignore_lookahead=ignore_lookahead)
        mem = member_by_cid.get(cid)
        # Prefer live eligibility for preview; membership reason only if still dismissed-style.
        if mem is not None and mem.not_stubbed_reason == "dismissed" and cid in dismissed:
            reason = "dismissed"
        if reason:
            stub_state = "not_stubbed"
        elif tid in arr_owned:
            stub_state = "arr"
        elif tid in sourced:
            stub_state = "sourced"
        elif mem is not None and mem.missing_since is not None:
            stub_state = "leaving"
        else:
            stub_state = "pending"
        release = _item_release_date(item)
        items.append(
            {
                "rank": idx,
                "tmdb_id": tid,
                "canonical_id": cid,
                "title": str(item.get("title") or "Unknown"),
                "year": year_i,
                "poster_url": _poster_url(item.get("poster_path")),
                "not_stubbed_reason": reason,
                "stub_state": stub_state,
                "release_date": release.isoformat() if release else None,
                "missing_since": mem.missing_since.isoformat() if mem and mem.missing_since else None,
            }
        )
    return {
        "ok": True,
        "error": None,
        "items": items,
        "count": len(items),
        "cap_n": cap,
        "source": "tmdb",
        "source_id": int(source_id) if source_id is not None else None,
        "ignore_lookahead": ignore_lookahead,
        "lookahead_days": _calendar_lookahead_days(),
    }


def _item_release_date(item: dict[str, Any]) -> date | None:
    raw_date = item.get("date")
    if raw_date and isinstance(raw_date, str) and len(raw_date) >= 10:
        try:
            return date.fromisoformat(raw_date[:10])
        except Exception:
            return None
    return None


def _is_future_release(item: dict[str, Any], *, today: date | None = None) -> bool:
    """True when TMDB date/year is still in the future."""
    eff = today or date.today()
    release = _item_release_date(item)
    if release is not None:
        return release > eff
    year = item.get("year")
    try:
        y = int(year) if year is not None else 0
    except Exception:
        y = 0
    return bool(y and y > eff.year)


def _calendar_lookahead_days() -> int:
    try:
        return int(settings.calendar_lookahead_days)
    except Exception:
        return 30


def _release_in_lookahead_window(release: date | None, *, today: date | None = None) -> bool:
    """Match calendar Coming Soon window: 0=off, <0=unlimited, >0=bounded days."""
    eff = today or date.today()
    lookahead = _calendar_lookahead_days()
    if lookahead == 0:
        return False
    if release is None:
        # Unknown date: only stub under unlimited lookahead (same spirit as determiner
        # for non-released unknown dates under strict modes → not stubbed).
        return lookahead < 0
    if release <= eff:
        return True
    if lookahead < 0:
        return True
    return release <= (eff + timedelta(days=lookahead))


def _list_ignores_lookahead(config: Any) -> bool:
    if not isinstance(config, dict):
        return False
    return bool(config.get("ignore_lookahead"))


def sourced_movie_ignores_lookahead(session, *, tmdbid: int | None) -> bool:
    """True when any active membership for this TMDB id is on a list that ignores lookahead."""
    if not tmdbid:
        return False
    rows = (
        session.query(CatalogSource.config)
        .join(CatalogSourceMember, CatalogSourceMember.source_id == CatalogSource.id)
        .filter(
            CatalogSource.enabled == True,  # noqa: E712
            CatalogSourceMember.media_type == "movie",
            CatalogSourceMember.canonical_id == str(int(tmdbid)),
            CatalogSourceMember.missing_since.is_(None),
            CatalogSourceMember.not_stubbed_reason.is_(None),
        )
        .all()
    )
    for (cfg,) in rows:
        if _list_ignores_lookahead(cfg):
            return True
    return False


def not_stubbed_reason_for_item(
    item: dict[str, Any],
    *,
    ignore_lookahead: bool = False,
    today: date | None = None,
) -> str | None:
    """Return not_stubbed reason or None when a sourced stub is allowed.

    Future titles stub when inside Coming Soon lookahead, or when the list
    ignores lookahead. Outside the window → ``outside_lookahead``.
    """
    year = item.get("year")
    try:
        year_i = int(year) if year is not None else None
    except Exception:
        year_i = None
    if not year_i:
        return "no_year"
    if not _is_future_release(item, today=today):
        return None
    if ignore_lookahead:
        return None
    release = _item_release_date(item)
    if _release_in_lookahead_window(release, today=today):
        return None
    return "outside_lookahead"


# Back-compat alias used by older tests / callers.
def _is_unreleased(item: dict[str, Any]) -> bool:
    return _is_future_release(item)


def _dismissed_ids(session, media_type: str = "movie") -> set[str]:
    rows = (
        session.query(CatalogDismiss.canonical_id)
        .filter(
            CatalogDismiss.media_type == media_type,
            CatalogDismiss.undone_at.is_(None),
        )
        .all()
    )
    return {str(r[0]) for r in rows if r[0]}


def _arr_owns_tmdb_ids(session, tmdb_ids: set[int]) -> set[int]:
    if not tmdb_ids:
        return set()
    reserved = reserved_instance_keys_for_sql()
    rows = (
        session.query(Movie.tmdbid)
        .filter(
            Movie.tmdbid.in_(tuple(tmdb_ids)),
            Movie.is_deleted == False,  # noqa: E712
            ~Movie.instance_key.in_(reserved),
        )
        .distinct()
        .all()
    )
    return {int(r[0]) for r in rows if r[0]}


def _active_membership_canonical_ids(session, *, exclude_source_id: int | None = None) -> set[str]:
    q = session.query(CatalogSourceMember.canonical_id).filter(
        CatalogSourceMember.media_type == "movie",
        CatalogSourceMember.missing_since.is_(None),
    )
    if exclude_source_id is not None:
        q = q.filter(CatalogSourceMember.source_id != int(exclude_source_id))
    return {str(r[0]) for r in q.all() if r[0]}


def _placeholder_folder_for_sourced(*, title: str, year: int, tmdbid: int) -> str:
    from services.library_destinations import dest_folder_for_instance

    root = dest_folder_for_instance(
        arr_type="radarr",
        instance_key=CATALOG_SOURCED_INSTANCE_KEY,
        arr_path=None,
    ) or str(getattr(settings, "CATALOG_SOURCED_DEST_FOLDER", "") or "").strip()
    if not root:
        root = str(getattr(settings, "MOVIE_LIBRARY_FOLDER", "") or "").strip() or "/tmp/catalog_sourced"
    folder_name = _movie_folder_name(title, int(year or 0), int(tmdbid))
    return os.path.join(root, folder_name)


def _find_sourced_movie(session, tmdbid: int) -> Movie | None:
    return (
        session.query(Movie)
        .filter(
            Movie.tmdbid == int(tmdbid),
            Movie.instance_key == CATALOG_SOURCED_INSTANCE_KEY,
        )
        .first()
    )


def _retire_sourced_movie(session, movie: Movie, *, reason: str) -> bool:
    """Mark sourced row deleted and clear placeholder flags. Disk cleanup via materialization."""
    if movie is None or not is_reserved_instance_key(movie.instance_key):
        return False
    if bool(movie.is_deleted):
        return False
    paths: list[str] = []
    fp = str(getattr(movie, "placeholder_filepath", "") or "").strip()
    if fp:
        paths.append(fp)
    folder = str(getattr(movie, "placeholder_folder", "") or "").strip()
    if folder and folder not in paths:
        # Prefer folder for cleanup candidates when filepath unknown
        pass
    try:
        from services.source_of_truth.arr_share_guard import filter_movie_disk_cleanup_paths

        safe_paths = filter_movie_disk_cleanup_paths(session, movie, paths)
    except Exception:
        safe_paths = paths
    if safe_paths:
        try:
            from services.source_of_truth.placeholder_cleanup import cleanup_movie_placeholder_files

            cleanup_movie_placeholder_files(candidate_paths=safe_paths, defer_empty_folder_delete=False)
        except Exception as exc:
            logger.warning(
                f"catalog_sync: stub disk cleanup failed movie_id={movie.id}: {exc}",
                extra={"emoji_type": "warning"},
            )
    movie.is_deleted = True
    movie.has_placeholder = False
    movie.placeholder_filepath = None
    movie.determination = "obsolete_placeholder"
    movie.determination_updated_at = _utcnow()
    session.add(movie)
    logger.info(
        f"catalog_sync: retired sourced stub tmdb={movie.tmdbid} movie_id={movie.id} reason={reason}",
        extra={"emoji_type": "info"},
    )
    return True


def _tmdb_ratings_payload(vote_average: Any, vote_count: Any) -> dict[str, Any] | None:
    try:
        value = float(vote_average) if vote_average is not None else None
    except (TypeError, ValueError):
        value = None
    try:
        votes = int(vote_count) if vote_count is not None else None
    except (TypeError, ValueError):
        votes = None
    if value is None and votes is None:
        return None
    return {"tmdb": {"value": value, "votes": votes}}


def enrichment_from_list_item(item: dict[str, Any] | None) -> dict[str, Any]:
    """Build Arr-shaped Movie fields from a normalized TMDB list/discover item."""
    from services import tmdb_client

    raw = item if isinstance(item, dict) else {}
    overview = str(raw.get("overview") or "").strip() or None
    genres = tmdb_client.genre_names_for_ids("movie", raw.get("genre_ids") or [])
    fanart = _poster_url(raw.get("backdrop_path"))
    ratings = _tmdb_ratings_payload(raw.get("vote_average"), raw.get("vote_count"))
    out: dict[str, Any] = {}
    if overview:
        out["radarr_overview"] = overview
    if genres:
        out["radarr_genres"] = genres
    if fanart:
        out["remote_fanart"] = fanart
    if ratings:
        out["radarr_ratings"] = ratings
    return out


def enrichment_from_tmdb_details(tmdbid: int) -> dict[str, Any]:
    """Fetch and map TMDB movie details onto Arr-shaped Movie fields."""
    from services import tmdb_client

    try:
        details = tmdb_client.fetch_movie_details(int(tmdbid))
    except Exception as exc:
        logger.debug(
            f"catalog_sync: TMDB detail enrich failed tmdb={tmdbid}: {exc}",
            extra={"emoji_type": "debug"},
        )
        return {}
    out: dict[str, Any] = {}
    overview = str(details.get("overview") or "").strip() or None
    genres = details.get("genres") if isinstance(details.get("genres"), list) else []
    genres = [str(g).strip() for g in genres if str(g).strip()]
    try:
        runtime = int(details.get("runtime") or 0) or None
    except (TypeError, ValueError):
        runtime = None
    imdb = str(details.get("imdb_id") or "").strip() or None
    cert = str(details.get("certification") or "").strip() or None
    fanart = _poster_url(details.get("backdrop_path"))
    ratings = _tmdb_ratings_payload(details.get("vote_average"), details.get("vote_count"))
    if overview:
        out["radarr_overview"] = overview
    if genres:
        out["radarr_genres"] = genres
    if runtime:
        out["radarr_runtime"] = runtime
    if imdb:
        out["imdbid"] = imdb
    if cert:
        out["radarr_certification"] = cert
    if fanart:
        out["remote_fanart"] = fanart
    if ratings:
        out["radarr_ratings"] = ratings
    return out


def _merge_enrichment(*parts: dict[str, Any] | None) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for part in parts:
        if not isinstance(part, dict):
            continue
        for key, value in part.items():
            if value in (None, "", [], {}):
                continue
            merged[key] = value
    return merged


def _apply_enrichment_fields(row: Movie, enrichment: dict[str, Any] | None) -> bool:
    """Write enrichment onto a Movie row. Returns True if anything changed."""
    if not enrichment:
        return False
    changed = False
    for key, value in enrichment.items():
        if value in (None, "", [], {}):
            continue
        if not hasattr(row, key):
            continue
        current = getattr(row, key)
        if current != value:
            setattr(row, key, value)
            changed = True
    return changed


def _needs_detail_enrichment(row: Movie | None, enrichment: dict[str, Any] | None) -> bool:
    """Detail fetch when runtime/imdb (or genres/overview) are still missing."""
    enrich = enrichment if isinstance(enrichment, dict) else {}
    if row is None or bool(getattr(row, "is_deleted", False)):
        return not (
            enrich.get("radarr_runtime")
            and enrich.get("imdbid")
            and enrich.get("radarr_genres")
            and enrich.get("radarr_overview")
        )
    if not getattr(row, "radarr_runtime", None) and not enrich.get("radarr_runtime"):
        return True
    if not getattr(row, "imdbid", None) and not enrich.get("imdbid"):
        return True
    if not getattr(row, "radarr_genres", None) and not enrich.get("radarr_genres"):
        return True
    if not getattr(row, "radarr_overview", None) and not enrich.get("radarr_overview"):
        return True
    return False


def _ensure_sourced_stub(
    session,
    *,
    tmdbid: int,
    title: str,
    year: int | None,
    poster_url: str | None,
    overview: str | None = None,
    release_date: date | None = None,
    enrichment: dict[str, Any] | None = None,
    fetch_details: bool = True,
) -> tuple[Movie | None, str]:
    """Create or revive a catalog_sourced Movie. Returns (movie, status).

    Soft global stub cap is retired (Phase 5a): new stubs are never blocked by a ceiling.
    """
    existing = _find_sourced_movie(session, tmdbid)
    release_status = None
    if release_date is not None:
        release_status = "released" if release_date <= date.today() else "inCinemas"

    base_enrich = dict(enrichment) if isinstance(enrichment, dict) else {}
    if overview and not base_enrich.get("radarr_overview"):
        base_enrich["radarr_overview"] = overview
    if fetch_details and _needs_detail_enrichment(existing, base_enrich):
        base_enrich = _merge_enrichment(base_enrich, enrichment_from_tmdb_details(tmdbid))

    def _apply_release_fields(row: Movie) -> bool:
        changed = False
        if release_date is not None and getattr(row, "theater_release_date", None) != release_date:
            row.theater_release_date = release_date
            changed = True
        if release_status and getattr(row, "radarr_release_status", None) != release_status:
            row.radarr_release_status = release_status
            changed = True
        return changed

    if existing and not bool(existing.is_deleted):
        # Refresh light metadata + enrichment
        changed = False
        if title and existing.title != title:
            existing.title = title
            changed = True
        if year and int(existing.year or 0) != int(year):
            existing.year = int(year)
            changed = True
        if poster_url and existing.remote_poster != poster_url:
            existing.remote_poster = poster_url
            changed = True
        # Pin/Never are Arr-only; clear any exploration leftovers on sourced rows.
        if bool(getattr(existing, "force_placeholder", False)):
            existing.force_placeholder = False
            changed = True
        if bool(getattr(existing, "force_placeholder_despite_sibling", False)):
            existing.force_placeholder_despite_sibling = False
            changed = True
        if bool(getattr(existing, "block_placeholder", False)):
            existing.block_placeholder = False
            changed = True
        if getattr(existing, "placeholder_policy_source", None) is not None:
            existing.placeholder_policy_source = None
            changed = True
        changed = _apply_release_fields(existing) or changed
        changed = _apply_enrichment_fields(existing, base_enrich) or changed
        if changed:
            session.add(existing)
        return existing, "exists"

    y = int(year or 0)
    folder = _placeholder_folder_for_sourced(title=title or "Unknown", year=y, tmdbid=tmdbid)
    fields: dict[str, Any] = {
        "title": title or "Unknown",
        "year": y,
        "tmdbid": int(tmdbid),
        "placeholder_folder": folder,
        "has_file": False,
        "radarr_monitored": False,
        "remote_poster": poster_url,
        "radarr_overview": base_enrich.get("radarr_overview") or overview,
        "is_deleted": False,
        "has_placeholder": False,
        "status": "PENDING",
        "theater_release_date": release_date,
        "radarr_release_status": release_status,
    }
    for key in (
        "radarr_genres",
        "radarr_runtime",
        "imdbid",
        "radarr_certification",
        "remote_fanart",
        "radarr_ratings",
    ):
        if key in base_enrich:
            fields[key] = base_enrich[key]
    apply_sourced_instance_identity(fields)

    if existing and bool(existing.is_deleted):
        for k, v in fields.items():
            if hasattr(existing, k):
                setattr(existing, k, v)
        session.add(existing)
        session.flush()
        return existing, "revived"

    movie, _created, _changed = _upsert_movie(session, fields)
    return movie, "created" if _created else "exists"


def _materialize_movie_ids(movie_ids: list[int]) -> None:
    ids = [int(x) for x in movie_ids if x]
    if not ids:
        return
    try:
        from services.source_of_truth.determiner import run_determination_for_entities
        from services.source_of_truth.entity_materialization_job import enqueue_entity_materialization_job

        run_determination_for_entities(movie_ids=ids)
        session = get_session()
        try:
            enqueue_entity_materialization_job(
                session,
                movie_ids=ids,
                episode_ids=[],
                observation_source="catalog_sync",
            )
            session.commit()
        finally:
            session.close()
    except Exception as exc:
        logger.warning(f"catalog_sync: materialize enqueue failed: {exc}", extra={"emoji_type": "warning"})


def sync_is_running() -> bool:
    return bool(_SYNC_RUNNING)


def run_catalog_sync(
    *,
    source_id: int | None = None,
    trigger: str = "manual",
) -> dict[str, Any]:
    """Sync one or all enabled catalog sources. Movies only."""
    global _SYNC_RUNNING
    if not bool(getattr(settings, "ENABLE_CATALOG_SOURCING", False)):
        return {"ok": False, "error": "Catalog sourcing is disabled"}
    dest = str(getattr(settings, "CATALOG_SOURCED_DEST_FOLDER", "") or "").strip()
    if not dest:
        return {"ok": False, "error": "Set a destination folder for sourced placeholders"}

    if not _SYNC_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "Catalog sync already running", "skipped": True}
    _SYNC_RUNNING = True
    try:
        return _run_catalog_sync_unlocked(source_id=source_id, trigger=trigger)
    finally:
        _SYNC_RUNNING = False
        _SYNC_LOCK.release()


def _run_catalog_sync_unlocked(*, source_id: int | None, trigger: str) -> dict[str, Any]:
    session = get_session()
    summaries: list[dict[str, Any]] = []
    materialize_ids: list[int] = []
    plex_source_ids: list[int] = []
    try:
        q = session.query(CatalogSource).filter(CatalogSource.enabled == True)  # noqa: E712
        if source_id is not None:
            q = q.filter(CatalogSource.id == int(source_id))
        sources = q.order_by(CatalogSource.id.asc()).all()
        if not sources:
            return {"ok": True, "sources": 0, "message": "No enabled lists to sync", "summaries": []}

        dismissed = _dismissed_ids(session)
        for source in sources:
            summary = _sync_one_source(
                session,
                source,
                dismissed=dismissed,
                materialize_ids=materialize_ids,
                trigger=trigger,
            )
            summaries.append(summary)
        session.commit()
        plex_source_ids = [
            int(s.get("source_id"))
            for s in summaries
            if s.get("ok") and s.get("source_id") is not None
        ]
    except Exception as exc:
        session.rollback()
        logger.error(f"catalog_sync failed: {exc}", extra={"emoji_type": "error"})
        return {"ok": False, "error": str(exc), "summaries": summaries}
    finally:
        session.close()

    _materialize_movie_ids(list(dict.fromkeys(materialize_ids)))

    plex_results: list[dict[str, Any]] = []
    if plex_source_ids:
        try:
            from services.catalog_plex_collection import sync_plex_collections_for_sources

            plex_results = sync_plex_collections_for_sources(plex_source_ids)
            by_id = {int(r["source_id"]): r for r in plex_results if r.get("source_id") is not None}
            for summary in summaries:
                sid = summary.get("source_id")
                if sid is None:
                    continue
                plex = by_id.get(int(sid))
                if plex is not None:
                    summary["plex_collection"] = plex
        except Exception as exc:
            logger.warning(
                f"catalog_sync plex collection follow-up failed: {exc}",
                extra={"emoji_type": "warning"},
            )

    return {
        "ok": True,
        "sources": len(summaries),
        "summaries": summaries,
        "materialize_queued": len(set(materialize_ids)),
        "trigger": trigger,
        "plex_collections": plex_results,
    }


def _sync_one_source(
    session,
    source: CatalogSource,
    *,
    dismissed: set[str],
    materialize_ids: list[int],
    trigger: str,
) -> dict[str, Any]:
    cfg = source.config if isinstance(source.config, dict) else {}
    cap = max(1, min(int(source.cap_n or 50), 500))
    prune_days = _prune_days(cfg)
    ignore_lookahead = _list_ignores_lookahead(cfg)
    summary: dict[str, Any] = {
        "source_id": int(source.id),
        "name": source.name,
        "ok": False,
        "fetch_count": 0,
        "members": 0,
        "created_stubs": 0,
        "revived_stubs": 0,
        "retired_stubs": 0,
        "pruned_members": 0,
        "not_stubbed": 0,
        "covered_by_arr": 0,
        "fetch_trusted": False,
        "error": None,
    }

    if not _list_has_arr_target(cfg):
        summary["error"] = "List needs a Radarr instance, quality profile, and root folder"
        source.last_run_at = _utcnow()
        source.last_run_summary = summary
        session.add(source)
        return summary

    try:
        raw_items = _fetch_source_items(source)
    except Exception as exc:
        summary["error"] = str(exc)
        source.last_run_at = _utcnow()
        source.last_run_summary = summary
        session.add(source)
        return summary

    window = raw_items[:cap]
    summary["fetch_count"] = len(window)

    prev = source.last_run_summary if isinstance(source.last_run_summary, dict) else {}
    prev_good = int(prev.get("fetch_count") or 0) if prev.get("fetch_trusted") else 0
    # Truncated / sharply smaller fetches must not advance prune.
    fetch_trusted = True
    if prev_good > 0 and len(window) < max(1, prev_good // 2):
        fetch_trusted = False
        summary["error"] = (
            f"Fetch returned {len(window)} titles (previous good was {prev_good}); "
            "membership unchanged and prune not advanced"
        )
        summary["fetch_trusted"] = False
        source.last_run_at = _utcnow()
        source.last_run_summary = {**summary, "miss_streak": prev.get("miss_streak") or {}}
        session.add(source)
        return summary

    summary["fetch_trusted"] = fetch_trusted
    miss_streak: dict[str, int] = {}
    if isinstance(prev.get("miss_streak"), dict):
        miss_streak = {str(k): int(v or 0) for k, v in prev["miss_streak"].items()}

    seen_ids: set[str] = set()
    tmdb_ints: set[int] = set()
    ranked: list[dict[str, Any]] = []
    for idx, item in enumerate(window, start=1):
        tid = int(item.get("tmdb_id") or 0)
        if not tid:
            continue
        cid = str(tid)
        seen_ids.add(cid)
        tmdb_ints.add(tid)
        ranked.append({"rank": idx, "item": item, "canonical_id": cid, "tmdb_id": tid})

    arr_owned = _arr_owns_tmdb_ids(session, tmdb_ints)
    now = _utcnow()

    # Cap shrink: drop ranks beyond new cap immediately.
    stale_high = (
        session.query(CatalogSourceMember)
        .filter(
            CatalogSourceMember.source_id == int(source.id),
            CatalogSourceMember.rank > cap,
        )
        .all()
    )
    for mem in stale_high:
        session.delete(mem)
        summary["pruned_members"] += 1

    for entry in ranked:
        item = entry["item"]
        cid = entry["canonical_id"]
        tid = entry["tmdb_id"]
        rank = entry["rank"]
        title = str(item.get("title") or "Unknown")
        year = item.get("year")
        try:
            year_i = int(year) if year is not None else None
        except Exception:
            year_i = None
        poster = _poster_url(item.get("poster_path"))

        reason = None
        if cid in dismissed:
            reason = "dismissed"
        else:
            reason = not_stubbed_reason_for_item(item, ignore_lookahead=ignore_lookahead)

        mem = (
            session.query(CatalogSourceMember)
            .filter(
                CatalogSourceMember.source_id == int(source.id),
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.canonical_id == cid,
            )
            .first()
        )
        if mem is None:
            mem = CatalogSourceMember(
                source_id=int(source.id),
                media_type="movie",
                canonical_id=cid,
                rank=rank,
            )
            session.add(mem)
        mem.rank = rank
        mem.title = title
        mem.year = year_i
        mem.poster_url = poster
        mem.last_seen_at = now
        mem.missing_since = None
        mem.not_stubbed_reason = reason
        miss_streak.pop(cid, None)
        session.add(mem)

        if reason:
            summary["not_stubbed"] += 1
            # Outside lookahead / dismissed / no year: retire stub if we had one and
            # no other list still wants it stubbed.
            if tid and reason in ("outside_lookahead", "no_year", "dismissed"):
                sourced = _find_sourced_movie(session, tid)
                if sourced and not bool(sourced.is_deleted):
                    others_want = (
                        session.query(CatalogSourceMember.id)
                        .join(CatalogSource, CatalogSource.id == CatalogSourceMember.source_id)
                        .filter(
                            CatalogSourceMember.media_type == "movie",
                            CatalogSourceMember.canonical_id == cid,
                            CatalogSourceMember.source_id != int(source.id),
                            CatalogSourceMember.missing_since.is_(None),
                            CatalogSourceMember.not_stubbed_reason.is_(None),
                        )
                        .first()
                    )
                    if not others_want:
                        if _retire_sourced_movie(session, sourced, reason=reason):
                            summary["retired_stubs"] += 1
                            materialize_ids.append(int(sourced.id))
            continue

        if tid in arr_owned:
            summary["covered_by_arr"] += 1
            # Retire sourced stub if Arr now owns
            sourced = _find_sourced_movie(session, tid)
            if sourced and not bool(sourced.is_deleted):
                if _retire_sourced_movie(session, sourced, reason="arr_owns"):
                    summary["retired_stubs"] += 1
                    materialize_ids.append(int(sourced.id))
            continue

        movie, status = _ensure_sourced_stub(
            session,
            tmdbid=tid,
            title=title,
            year=year_i,
            poster_url=poster,
            overview=str(item.get("overview") or "").strip() or None,
            release_date=_item_release_date(item),
            enrichment=enrichment_from_list_item(item),
            fetch_details=True,
        )
        if status == "created":
            summary["created_stubs"] += 1
            if movie:
                materialize_ids.append(int(movie.id))
        elif status == "revived":
            summary["revived_stubs"] += 1
            if movie:
                materialize_ids.append(int(movie.id))

    # Drift: members not in this fetch
    existing_members = (
        session.query(CatalogSourceMember)
        .filter(CatalogSourceMember.source_id == int(source.id))
        .all()
    )
    for mem in existing_members:
        if mem.canonical_id in seen_ids:
            continue
        if mem.missing_since is None:
            mem.missing_since = now
        cid = str(mem.canonical_id)
        miss_streak[cid] = int(miss_streak.get(cid) or 0) + 1
        session.add(mem)

        age_ok = False
        if mem.missing_since is not None:
            age_ok = (now - mem.missing_since) >= timedelta(days=prune_days)
        if miss_streak.get(cid, 0) >= 2 and age_ok:
            # Prune membership; retire stub if no other active membership
            tid = int(cid) if cid.isdigit() else 0
            session.delete(mem)
            summary["pruned_members"] += 1
            miss_streak.pop(cid, None)
            others = (
                session.query(CatalogSourceMember.id)
                .filter(
                    CatalogSourceMember.media_type == "movie",
                    CatalogSourceMember.canonical_id == cid,
                    CatalogSourceMember.source_id != int(source.id),
                    CatalogSourceMember.missing_since.is_(None),
                )
                .first()
            )
            if not others and tid:
                sourced = _find_sourced_movie(session, tid)
                if sourced and not bool(sourced.is_deleted):
                    if _retire_sourced_movie(session, sourced, reason="pruned"):
                        summary["retired_stubs"] += 1
                        materialize_ids.append(int(sourced.id))

    summary["members"] = (
        session.query(CatalogSourceMember)
        .filter(CatalogSourceMember.source_id == int(source.id))
        .count()
    )
    summary["ok"] = True
    summary["miss_streak"] = miss_streak
    summary["trigger"] = trigger
    source.last_run_at = now
    source.last_run_summary = summary
    session.add(source)
    logger.info(
        f"catalog_sync: source={source.id} ({source.name}) members={summary['members']} "
        f"created={summary['created_stubs']} retired={summary['retired_stubs']} "
        f"pruned={summary['pruned_members']}",
        extra={"emoji_type": "success"},
    )
    return summary


# ---------------------------------------------------------------------------
# Arr ownership hooks
# ---------------------------------------------------------------------------

def on_arr_movie_created(*, tmdbid: int | None) -> dict[str, Any]:
    """Retire sourced stub when Arr creates a row for the same TMDB id."""
    if not tmdbid:
        return {"ok": True, "retired": False}
    session = get_session()
    try:
        movie = _find_sourced_movie(session, int(tmdbid))
        if not movie or bool(movie.is_deleted):
            return {"ok": True, "retired": False}
        retired = _retire_sourced_movie(session, movie, reason="arr_created")
        session.commit()
        mid = int(movie.id)
    except Exception as exc:
        session.rollback()
        logger.warning(f"catalog_sync on_arr_movie_created: {exc}", extra={"emoji_type": "warning"})
        return {"ok": False, "error": str(exc)}
    finally:
        session.close()
    if retired:
        _materialize_movie_ids([mid])
    return {"ok": True, "retired": retired, "movie_id": mid if retired else None}


def on_arr_movie_deleted(*, tmdbid: int | None) -> dict[str, Any]:
    """Recreate sourced stub if title still has an active membership."""
    if not tmdbid:
        return {"ok": True, "recreated": False}
    tid = int(tmdbid)
    cid = str(tid)
    session = get_session()
    materialize_id = None
    try:
        # Still owned by another Arr instance?
        if tid in _arr_owns_tmdb_ids(session, {tid}):
            return {"ok": True, "recreated": False, "still_arr_owned": True}
        dismissed = _dismissed_ids(session)
        if cid in dismissed:
            return {"ok": True, "recreated": False, "dismissed": True}
        mem = (
            session.query(CatalogSourceMember)
            .filter(
                CatalogSourceMember.media_type == "movie",
                CatalogSourceMember.canonical_id == cid,
                CatalogSourceMember.missing_since.is_(None),
                CatalogSourceMember.not_stubbed_reason.is_(None),
            )
            .order_by(CatalogSourceMember.rank.asc())
            .first()
        )
        if mem is None:
            return {"ok": True, "recreated": False, "no_membership": True}
        movie, status = _ensure_sourced_stub(
            session,
            tmdbid=tid,
            title=str(mem.title or "Unknown"),
            year=mem.year,
            poster_url=mem.poster_url,
            enrichment=enrichment_from_tmdb_details(tid),
            fetch_details=True,
        )
        session.commit()
        if movie and status in ("created", "revived"):
            materialize_id = int(movie.id)
        return {"ok": True, "recreated": status in ("created", "revived"), "status": status}
    except Exception as exc:
        session.rollback()
        logger.warning(f"catalog_sync on_arr_movie_deleted: {exc}", extra={"emoji_type": "warning"})
        return {"ok": False, "error": str(exc)}
    finally:
        session.close()
        if materialize_id:
            _materialize_movie_ids([materialize_id])


def cleanup_orphaned_sourced_stubs(*, confirm: bool = False) -> dict[str, Any]:
    """Remove sourced stubs with no active (non-missing) membership. Used by remove-all and delete source."""
    session = get_session()
    try:
        active = _active_membership_canonical_ids(session)
        stubs = (
            session.query(Movie)
            .filter(
                Movie.instance_key == CATALOG_SOURCED_INSTANCE_KEY,
                Movie.is_deleted == False,  # noqa: E712
            )
            .all()
        )
        candidates = [m for m in stubs if str(int(m.tmdbid or 0)) not in active]
        if not confirm:
            return {
                "ok": False,
                "needs_confirm": True,
                "sourced_stubs": len(stubs),
                "would_remove": len(candidates),
            }
        removed = 0
        ids: list[int] = []
        for m in candidates:
            if _retire_sourced_movie(session, m, reason="remove_all"):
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
        "sourced_stubs_before": len(stubs),
        "message": f"Removed {removed} sourced placeholder(s).",
        "dismissals_cleared": False,
    }


def cleanup_after_source_deleted(source_id: int, orphan_canonical_ids: list[str]) -> int:
    """Retire sourced stubs for canonical ids that no longer have any membership."""
    session = get_session()
    removed = 0
    ids: list[int] = []
    try:
        remaining = {
            str(r[0])
            for r in session.query(CatalogSourceMember.canonical_id)
            .filter(CatalogSourceMember.media_type == "movie")
            .all()
            if r[0]
        }
        for cid in orphan_canonical_ids:
            if cid in remaining:
                continue
            if not cid.isdigit():
                continue
            movie = _find_sourced_movie(session, int(cid))
            if movie and not bool(movie.is_deleted):
                if _retire_sourced_movie(session, movie, reason=f"source_deleted:{source_id}"):
                    removed += 1
                    ids.append(int(movie.id))
        session.commit()
    except Exception as exc:
        session.rollback()
        logger.warning(f"cleanup_after_source_deleted: {exc}", extra={"emoji_type": "warning"})
        return 0
    finally:
        session.close()
    _materialize_movie_ids(ids)
    return removed
