"""Collection lookahead-exemption membership storage and query helpers.

Keeps a lightweight table of titles currently on enabled collections with
``ignore_lookahead=True`` (plus titles within their prune grace window).
Determination, Why? Explain, Calendar status, and Preview dry-runs all load
from this single helper so behavior never drifts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import or_

from core.config import settings
from core.logger import logger
from services.app_timezone import local_today


def definition_ignores_lookahead(definition: Any) -> bool:
    """True when a recipe/set definition explicitly enables ignore_lookahead."""
    if not isinstance(definition, dict):
        return False
    return bool(definition.get("ignore_lookahead"))


def _add_recipe_name(mapping: dict[int, list[str]], key: int, name: str) -> None:
    bucket = mapping.setdefault(int(key), [])
    if name and name not in bucket:
        bucket.append(name)


def _norm_int(raw: Any) -> Optional[int]:
    if raw is None or raw == "":
        return None
    try:
        val = int(raw)
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


@dataclass
class LookaheadExemptSets:
    movie_tmdb_ids: set[int] = field(default_factory=set)
    show_tmdb_ids: set[int] = field(default_factory=set)
    show_tvdb_ids: set[int] = field(default_factory=set)
    movie_recipes_by_tmdb: dict[int, list[str]] = field(default_factory=dict)
    show_recipes_by_tmdb: dict[int, list[str]] = field(default_factory=dict)
    show_recipes_by_tvdb: dict[int, list[str]] = field(default_factory=dict)

    def is_empty(self) -> bool:
        return not (self.movie_tmdb_ids or self.show_tmdb_ids or self.show_tvdb_ids)

    def add_identity(
        self,
        *,
        media_type: str,
        tmdb_id: Any = None,
        tvdb_id: Any = None,
        recipe_name: str = "",
    ) -> None:
        mt = "show" if str(media_type or "").strip().lower() in ("show", "tv") else "movie"
        tid = _norm_int(tmdb_id)
        vid = _norm_int(tvdb_id)
        if mt == "movie":
            if tid is not None:
                self.movie_tmdb_ids.add(tid)
                _add_recipe_name(self.movie_recipes_by_tmdb, tid, recipe_name)
        else:
            if tid is not None:
                self.show_tmdb_ids.add(tid)
                _add_recipe_name(self.show_recipes_by_tmdb, tid, recipe_name)
            if vid is not None:
                self.show_tvdb_ids.add(vid)
                _add_recipe_name(self.show_recipes_by_tvdb, vid, recipe_name)

    def is_movie_exempt(self, movie: Any) -> bool:
        if not self.movie_tmdb_ids or movie is None:
            return False
        tid = _norm_int(getattr(movie, "tmdbid", None))
        return tid is not None and tid in self.movie_tmdb_ids

    def movie_exempt_recipes(self, movie: Any) -> list[str]:
        if not self.movie_tmdb_ids or movie is None:
            return []
        tid = _norm_int(getattr(movie, "tmdbid", None))
        if tid is None:
            return []
        return list(self.movie_recipes_by_tmdb.get(tid) or [])

    def is_series_exempt(self, series: Any) -> bool:
        if series is None or not (self.show_tmdb_ids or self.show_tvdb_ids):
            return False
        vid = _norm_int(getattr(series, "tvdbid", None))
        if vid is not None and vid in self.show_tvdb_ids:
            return True
        tid = _norm_int(getattr(series, "sonarr_tmdbid", None))
        return tid is not None and tid in self.show_tmdb_ids

    def series_exempt_recipes(self, series: Any) -> list[str]:
        if series is None or not (self.show_tmdb_ids or self.show_tvdb_ids):
            return []
        names: list[str] = []
        vid = _norm_int(getattr(series, "tvdbid", None))
        if vid is not None:
            for n in self.show_recipes_by_tvdb.get(vid) or []:
                if n not in names:
                    names.append(n)
        tid = _norm_int(getattr(series, "sonarr_tmdbid", None))
        if tid is not None:
            for n in self.show_recipes_by_tmdb.get(tid) or []:
                if n not in names:
                    names.append(n)
        return names

    def next_unaired_episode_ids_for_series(
        self,
        session,
        series_ids: Iterable[int],
        *,
        now_date: Optional[date] = None,
        include_specials: Optional[bool] = None,
    ) -> set[int]:
        """Return the single next-unaired episode id for each given exempt series.

        Exempting only the next unaired episode per series prevents flooding 10+
        future episode placeholders in Episode density while still ensuring
        Series/Season/Episode density produces a placeholder for the show.
        """
        sids = sorted({int(s) for s in series_ids if s is not None})
        if not sids or session is None:
            return set()

        from services.postgres.models import Episode, Season

        eff_now = now_date or local_today()
        inc_spec = bool(getattr(settings, "INCLUDE_SPECIALS", False)) if include_specials is None else bool(include_specials)

        q = (
            session.query(Episode.id, Season.series_id, Season.season_number, Episode.episode_number)
            .join(Season, Episode.season_id == Season.id)
            .filter(
                Season.series_id.in_(sids),
                Episode.is_deleted.is_(False),  # noqa: E712
                Episode.has_file.is_(False),  # noqa: E712
                or_(Episode.air_date.is_(None), Episode.air_date > eff_now),
            )
            .order_by(Season.series_id.asc(), Season.season_number.asc(), Episode.episode_number.asc())
        )
        if not inc_spec:
            q = q.filter(Season.season_number > 0)

        picked: dict[int, int] = {}
        for ep_id, sid, _sn, _en in q.all():
            sid_i = int(sid)
            if sid_i not in picked:
                picked[sid_i] = int(ep_id)
        return set(picked.values())


def load_lookahead_exempt_sets(
    session,
    *,
    now: Optional[datetime] = None,
    exclude_recipe_id: Optional[int] = None,
    extra_recipe: Optional[tuple[str, str, Iterable[dict[str, Any]]]] = None,
) -> LookaheadExemptSets:
    """Load all currently lookahead-exempt identities from ``collection_membership``.

    Parameters
    ----------
    exclude_recipe_id:
        Omit persisted rows for one recipe (used by Preview dry-run when toggling
        ``ignore_lookahead`` off on an existing recipe).
    extra_recipe:
        Optional ``(recipe_name, media_type, items)`` to fold in for Preview dry-run
        when previewing ``ignore_lookahead=True`` before saving.
    """
    exempt = LookaheadExemptSets()
    eff_now = now or datetime.now(timezone.utc)

    if session is not None:
        try:
            from services.postgres.models import CollectionMembership, CollectionRecipe

            q = (
                session.query(
                    CollectionMembership.media_type,
                    CollectionMembership.tmdb_id,
                    CollectionMembership.tvdb_id,
                    CollectionRecipe.id,
                    CollectionRecipe.name,
                    CollectionRecipe.definition,
                )
                .join(CollectionRecipe, CollectionMembership.recipe_id == CollectionRecipe.id)
                .filter(
                    CollectionRecipe.enabled.is_(True),  # noqa: E712
                    or_(
                        CollectionMembership.in_active_cut.is_(True),  # noqa: E712
                        CollectionMembership.grace_until > eff_now,
                    ),
                )
            )
            if exclude_recipe_id is not None:
                q = q.filter(CollectionRecipe.id != int(exclude_recipe_id))
            for media_type, tmdb_id, tvdb_id, _rid, rname, defn in q.all():
                if not definition_ignores_lookahead(defn):
                    continue
                exempt.add_identity(
                    media_type=media_type,
                    tmdb_id=tmdb_id,
                    tvdb_id=tvdb_id,
                    recipe_name=str(rname or ""),
                )
        except Exception as exc:
            # Lightweight unit-test fake sessions or pre-migration DBs fall back cleanly.
            logger.debug(
                f"Collections membership exempt lookup skipped: {exc}",
                extra={"emoji_type": "debug"},
            )

    if extra_recipe is not None:
        rname, mt, items = extra_recipe
        for item in items or []:
            if not isinstance(item, dict):
                continue
            exempt.add_identity(
                media_type=mt,
                tmdb_id=item.get("tmdb_id") or item.get("tmdbid") or item.get("sonarr_tmdbid"),
                tvdb_id=item.get("tvdb_id") or item.get("tvdbid"),
                recipe_name=str(rname or "This collection"),
            )

    return exempt


MIN_TRUNCATION_BASELINE = 3
TRUNCATION_ACCEPT_AFTER = timedelta(days=3)


def _aware(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.min.replace(tzinfo=timezone.utc)


def _identity_key(tmdb_id: Optional[int], tvdb_id: Optional[int]) -> Optional[tuple[Optional[int], Optional[int]]]:
    if tmdb_id is None and tvdb_id is None:
        return None
    return (tmdb_id, tvdb_id)


def sync_recipe_memberships(
    session,
    *,
    recipe_id: int,
    media_type: str,
    active_identities: Iterable[dict[str, Any]],
    prune_days: int = 0,
    ignore_lookahead: bool = True,
    hold_grace: bool = False,
    now: Optional[datetime] = None,
) -> dict[str, int]:
    """Reconcile ``collection_membership`` rows for one recipe.

    - Active cut items are upserted with ``in_active_cut=True, grace_until=None``.
    - Items that left the cut enter grace (``grace_until = now + prune_days``)
      when ``prune_days > 0``, and are deleted once grace expires.
    - When ``ignore_lookahead=False``, all rows for the recipe are deleted.
    - When ``hold_grace=True`` (e.g. truncated fetch or paused child), departing
      rows are kept untouched without starting or expiring grace.
    """
    from services.postgres.models import CollectionMembership

    mt = "show" if str(media_type or "").strip().lower() in ("show", "tv") else "movie"
    eff_now = now or datetime.now(timezone.utc)

    existing_rows = (
        session.query(CollectionMembership)
        .filter(CollectionMembership.recipe_id == int(recipe_id))
        .all()
    )

    if not ignore_lookahead:
        removed = 0
        for row in existing_rows:
            session.delete(row)
            removed += 1
        return {"active": 0, "grace": 0, "removed": removed}

    # Deduplicate active identities.
    active_map: dict[tuple[Optional[int], Optional[int]], tuple[Optional[int], Optional[int]]] = {}
    for item in active_identities or []:
        if not isinstance(item, dict):
            continue
        tid = _norm_int(item.get("tmdb_id") or item.get("tmdbid") or item.get("sonarr_tmdbid"))
        vid = _norm_int(item.get("tvdb_id") or item.get("tvdbid")) if mt == "show" else None
        key = _identity_key(tid, vid)
        if key is not None:
            active_map[key] = (tid, vid)

    by_key: dict[tuple[Optional[int], Optional[int]], CollectionMembership] = {}
    for row in existing_rows:
        rkey = _identity_key(_norm_int(row.tmdb_id), _norm_int(row.tvdb_id) if mt == "show" else None)
        if row.media_type != mt or rkey is None or rkey in by_key:
            session.delete(row)
            continue
        by_key[rkey] = row

    # Truncation guard (independent of Auto Add): a sharply smaller cut than the last known
    # one is most likely a short or failed fetch, so keep departing rows untouched instead of
    # starting grace. A real shrink is accepted once the stalest in-cut row has gone unseen
    # for TRUNCATION_ACCEPT_AFTER, so exemptions can never be held forever.
    truncation_held = False
    if not hold_grace:
        prev_in_cut = [r for r in by_key.values() if r.in_active_cut]
        if len(prev_in_cut) >= MIN_TRUNCATION_BASELINE and len(active_map) < max(1, len(prev_in_cut) // 2):
            stalest = min(_aware(r.last_seen_in_cut) for r in prev_in_cut)
            if eff_now - stalest < TRUNCATION_ACCEPT_AFTER:
                hold_grace = True
                truncation_held = True

    active_count = 0
    grace_count = 0
    removed_count = 0

    for key, (tid, vid) in active_map.items():
        row = by_key.pop(key, None)
        if row is None:
            row = CollectionMembership(
                recipe_id=int(recipe_id),
                media_type=mt,
                tmdb_id=tid,
                tvdb_id=vid,
                in_active_cut=True,
                last_seen_in_cut=eff_now,
                grace_until=None,
            )
            session.add(row)
        else:
            row.in_active_cut = True
            row.last_seen_in_cut = eff_now
            row.grace_until = None
            session.add(row)
        active_count += 1

    grace_days = max(0, int(prune_days or 0))
    for _key, row in by_key.items():
        if hold_grace:
            if row.in_active_cut:
                active_count += 1
            else:
                grace_count += 1
            continue
        if grace_days <= 0:
            session.delete(row)
            removed_count += 1
            continue
        if row.in_active_cut:
            row.in_active_cut = False
            row.grace_until = eff_now + timedelta(days=grace_days)
            session.add(row)
            grace_count += 1
        elif row.grace_until is None or row.grace_until <= eff_now:
            session.delete(row)
            removed_count += 1
        else:
            grace_count += 1

    result = {"active": active_count, "grace": grace_count, "removed": removed_count}
    if truncation_held:
        result["held"] = True
    return result


def clear_recipe_memberships(session, recipe_id: int) -> int:
    """Delete all ``collection_membership`` rows for one recipe."""
    from services.postgres.models import CollectionMembership

    deleted = (
        session.query(CollectionMembership)
        .filter(CollectionMembership.recipe_id == int(recipe_id))
        .delete(synchronize_session=False)
    )
    return int(deleted or 0)


PREVIEW_STATE_PRIORITY: dict[str, int] = {
    "in_library": 6,
    "in_plex": 5,
    "queued": 4,
    "outside_lookahead": 3,
    "suppressed": 2,
    "never": 1,
}


def _better_preview_state(current: Optional[str], candidate: str) -> str:
    if current is None:
        return candidate
    if PREVIEW_STATE_PRIORITY.get(candidate, 0) > PREVIEW_STATE_PRIORITY.get(current, 0):
        return candidate
    return current


def classify_catalog_rows_for_preview(
    session,
    section_type: str,
    rows: list[Any],
    *,
    ignore_lookahead: bool = False,
    exclude_recipe_id: Optional[int] = None,
    cut_identities: Optional[Iterable[dict[str, Any]]] = None,
    now_date: Optional[date] = None,
) -> dict[str, str]:
    """Dry-run determination classifier for Collection Preview items.

    Returns a mapping from identity keys (``"tmdb:<id>"``, ``"tvdb:<id>"``,
    ``"imdb:<id>"``) to honest preview states:
    - ``in_library``: real media file exists
    - ``in_plex``: active placeholder exists
    - ``queued``: determination produces ``needs_placeholder`` (not yet materialized)
    - ``outside_lookahead``: blocked only by calendar lookahead window
    - ``suppressed``: blocked by non-lookahead rules (e.g. monitored suppression,
      sibling suppression, no unaired episodes)
    - ``never``: blocked by ``block_placeholder`` (Never policy)
    """
    from core.config import settings
    from services.postgres.models import Episode, Placeholder, Season
    from services.source_of_truth.determiner import (
        _resolve_movie_determination,
        episode_contributes_to_density_stub,
        local_today,
    )
    from services.source_of_truth.placeholder_policy import policy_from_entity

    if not rows:
        return {}

    today = now_date or local_today()
    placeholders_enabled = bool(settings.coming_soon_placeholders_enabled)
    lookahead_days = int(settings.calendar_lookahead_days)

    extra_recipe = None
    if ignore_lookahead:
        extra_items: list[dict[str, Any]] = []
        for item in cut_identities or []:
            if isinstance(item, dict):
                extra_items.append(item)
        for row in rows:
            extra_items.append(
                {
                    "tmdb_id": _norm_int(getattr(row, "tmdbid", None) or getattr(row, "sonarr_tmdbid", None)),
                    "tvdb_id": _norm_int(getattr(row, "tvdbid", None)),
                }
            )
        extra_recipe = ("Preview", section_type, extra_items)

    exempt_sets = load_lookahead_exempt_sets(
        session,
        exclude_recipe_id=exclude_recipe_id,
        extra_recipe=extra_recipe,
    )

    states: dict[str, str] = {}

    def _record(row_obj: Any, state: str) -> None:
        tid = _norm_int(getattr(row_obj, "tmdbid", None) or getattr(row_obj, "sonarr_tmdbid", None))
        vid = _norm_int(getattr(row_obj, "tvdbid", None))
        imdb = str(getattr(row_obj, "imdbid", None) or "").strip()
        if tid:
            k = f"tmdb:{tid}"
            states[k] = _better_preview_state(states.get(k), state)
        if vid:
            k = f"tvdb:{vid}"
            states[k] = _better_preview_state(states.get(k), state)
        if imdb:
            k = f"imdb:{imdb}"
            states[k] = _better_preview_state(states.get(k), state)

    if section_type == "movie":
        for movie in rows:
            if bool(getattr(movie, "has_file", False)):
                _record(movie, "in_library")
                continue
            if bool(getattr(movie, "has_placeholder", False)):
                _record(movie, "in_plex")
                continue
            if bool(getattr(movie, "block_placeholder", False)):
                _record(movie, "never")
                continue
            is_exempt = exempt_sets.is_movie_exempt(movie)
            outcome, _drift = _resolve_movie_determination(
                session,
                movie,
                placeholders_enabled=placeholders_enabled,
                lookahead_days=lookahead_days,
                now_date=today,
                lookahead_exempt=is_exempt,
            )
            if outcome == "needs_placeholder":
                _record(movie, "queued")
                continue
            if not is_exempt:
                what_if, _drift2 = _resolve_movie_determination(
                    session,
                    movie,
                    placeholders_enabled=placeholders_enabled,
                    lookahead_days=lookahead_days,
                    now_date=today,
                    lookahead_exempt=True,
                )
                if what_if == "needs_placeholder":
                    _record(movie, "outside_lookahead")
                    continue
            _record(movie, "suppressed")
        return states

    # TV series classification.
    series_ids = [int(r.id) for r in rows if getattr(r, "id", None) is not None]
    if not series_ids:
        return states

    seasons_by_series: dict[int, dict[int, Season]] = {sid: {} for sid in series_ids}
    season_rows = session.query(Season).filter(Season.series_id.in_(series_ids)).all()
    season_id_to_series: dict[int, tuple[int, int]] = {}
    for sn in season_rows:
        seasons_by_series.setdefault(int(sn.series_id), {})[int(sn.id)] = sn
        season_id_to_series[int(sn.id)] = (int(sn.series_id), int(sn.season_number or 0))

    episodes_by_series: dict[int, list[Episode]] = {sid: [] for sid in series_ids}
    if season_id_to_series:
        ep_rows = (
            session.query(Episode)
            .filter(
                Episode.season_id.in_(list(season_id_to_series.keys())),
                Episode.is_deleted.is_(False),  # noqa: E712
            )
            .all()
        )
        for ep in ep_rows:
            pair = season_id_to_series.get(int(ep.season_id))
            if pair:
                episodes_by_series.setdefault(pair[0], []).append(ep)

    placeholder_series_ids: set[int] = set()
    ph_rows = (
        session.query(Placeholder.series_id)
        .filter(
            Placeholder.series_id.in_(series_ids),
            Placeholder.has_placeholder.is_(True),  # noqa: E712
        )
        .distinct()
        .all()
    )
    for (psid,) in ph_rows:
        if psid is not None:
            placeholder_series_ids.add(int(psid))

    exempt_series_ids = [int(s.id) for s in rows if getattr(s, "id", None) is not None and exempt_sets.is_series_exempt(s)]
    exempt_ep_ids = (
        exempt_sets.next_unaired_episode_ids_for_series(session, exempt_series_ids, now_date=today)
        if exempt_series_ids
        else set()
    )
    # Also compute the single next unaired episode per non-exempt series for what-if lookahead detection.
    non_exempt_series_ids = [sid for sid in series_ids if sid not in set(exempt_series_ids)]
    what_if_sets = LookaheadExemptSets()
    what_if_ep_ids = (
        what_if_sets.next_unaired_episode_ids_for_series(session, non_exempt_series_ids, now_date=today)
        if non_exempt_series_ids
        else set()
    )

    for series in rows:
        sid = int(series.id)
        eps = episodes_by_series.get(sid, [])
        if any(bool(getattr(ep, "has_file", False)) for ep in eps):
            _record(series, "in_library")
            continue
        if sid in placeholder_series_ids or any(bool(getattr(ep, "has_placeholder", False)) for ep in eps):
            _record(series, "in_plex")
            continue
        if bool(getattr(series, "block_placeholder", False)):
            _record(series, "never")
            continue

        s_policy = policy_from_entity(series)
        is_exempt = sid in set(exempt_series_ids)
        any_queued = False
        any_outside = False
        for ep in eps:
            pair = season_id_to_series.get(int(ep.season_id))
            snum = pair[1] if pair else 0
            meta = (sid, snum, int(getattr(ep, "episode_number", 0) or 0))
            ep_exempt = int(ep.id) in exempt_ep_ids
            if episode_contributes_to_density_stub(
                session,
                ep,
                placeholders_enabled=placeholders_enabled,
                lookahead_days=lookahead_days,
                now_date=today,
                episode_order_meta=meta,
                series_policy=s_policy,
                lookahead_exempt=ep_exempt,
            ):
                any_queued = True
                break
            if not is_exempt and int(ep.id) in what_if_ep_ids:
                if episode_contributes_to_density_stub(
                    session,
                    ep,
                    placeholders_enabled=placeholders_enabled,
                    lookahead_days=lookahead_days,
                    now_date=today,
                    episode_order_meta=meta,
                    series_policy=s_policy,
                    lookahead_exempt=True,
                ):
                    any_outside = True
        if any_queued:
            _record(series, "queued")
        elif any_outside:
            _record(series, "outside_lookahead")
        else:
            _record(series, "suppressed")

    return states


def materialize_exempt_cut_titles(
    section_type: str,
    *,
    active_identities: Iterable[dict[str, Any]],
    recipe_name: str = "",
) -> dict[str, Any]:
    """Immediately determine + materialize catalog titles in a lookahead-exempt cut missing placeholders."""
    import time

    from sqlalchemy import or_
    from services.postgres.db import session_scope
    from services.postgres.models import Episode, Movie, Placeholder, Season, Series
    from services.source_of_truth.determiner import local_today, run_determination_for_entities
    from services.source_of_truth.materializer import run_materialization_for_entities

    tmdb_ids: set[int] = set()
    tvdb_ids: set[int] = set()
    for item in active_identities or []:
        if not isinstance(item, dict):
            continue
        tid = _norm_int(item.get("tmdb_id") or item.get("tmdbid") or item.get("sonarr_tmdbid"))
        vid = _norm_int(item.get("tvdb_id") or item.get("tvdbid"))
        if tid:
            tmdb_ids.add(tid)
        if vid:
            tvdb_ids.add(vid)

    if not tmdb_ids and not tvdb_ids:
        return {
            "movies": 0,
            "episodes": 0,
            "created": 0,
            "expected_provider_key_groups": [],
            "since_epoch": None,
        }

    movie_ids: list[int] = []
    episode_ids: list[int] = []
    expected_groups: list[list[str]] = []
    today = local_today()

    with session_scope() as session:
        if section_type == "movie":
            if tmdb_ids:
                m_rows = (
                    session.query(Movie.id, Movie.tmdbid)
                    .filter(
                        Movie.tmdbid.in_(list(tmdb_ids)),
                        Movie.is_deleted.is_(False),  # noqa: E712
                        Movie.has_file.is_(False),  # noqa: E712
                        Movie.has_placeholder.is_(False),  # noqa: E712
                        Movie.block_placeholder.is_(False),  # noqa: E712
                    )
                    .all()
                )
                seen_movie_tmdbs: set[int] = set()
                for row in m_rows:
                    mid = row[0]
                    mtid = row[1] if len(row) > 1 else None
                    if mid is not None:
                        movie_ids.append(int(mid))
                    if mtid is not None and int(mtid) not in seen_movie_tmdbs:
                        seen_movie_tmdbs.add(int(mtid))
                        expected_groups.append([f"tmdb:{int(mtid)}"])
        else:
            clauses = []
            if tvdb_ids:
                clauses.append(Series.tvdbid.in_(list(tvdb_ids)))
            if tmdb_ids:
                clauses.append(Series.sonarr_tmdbid.in_(list(tmdb_ids)))
            if clauses:
                s_rows = (
                    session.query(Series.id, Series.tvdbid, Series.sonarr_tmdbid)
                    .filter(
                        or_(*clauses),
                        Series.is_deleted.is_(False),  # noqa: E712
                        Series.block_placeholder.is_(False),  # noqa: E712
                    )
                    .all()
                )
                series_providers: dict[int, list[str]] = {}
                s_ids: list[int] = []
                for row in s_rows:
                    sid = row[0]
                    if sid is None:
                        continue
                    sid_i = int(sid)
                    s_ids.append(sid_i)
                    keys: list[str] = []
                    stvdb = row[1] if len(row) > 1 else None
                    stmdb = row[2] if len(row) > 2 else None
                    if stvdb:
                        keys.append(f"tvdb:{int(stvdb)}")
                    if stmdb:
                        keys.append(f"tmdb:{int(stmdb)}")
                    if keys:
                        series_providers[sid_i] = keys
                if s_ids:
                    active_ph = {
                        int(psid)
                        for (psid,) in session.query(Placeholder.series_id)
                        .filter(
                            Placeholder.series_id.in_(s_ids),
                            Placeholder.has_placeholder.is_(True),  # noqa: E712
                        )
                        .distinct()
                        .all()
                        if psid is not None
                    }
                    missing_s_ids = [sid for sid in s_ids if sid not in active_ph]
                    if missing_s_ids:
                        exempt_sets = load_lookahead_exempt_sets(session)
                        ep_id_set = exempt_sets.next_unaired_episode_ids_for_series(
                            session, missing_s_ids, now_date=today
                        )
                        if ep_id_set:
                            ep_rows = (
                                session.query(Episode.id, Season.series_id)
                                .join(Season, Episode.season_id == Season.id)
                                .filter(
                                    Episode.id.in_(list(ep_id_set)),
                                    Episode.is_deleted.is_(False),  # noqa: E712
                                    Episode.has_file.is_(False),  # noqa: E712
                                    Episode.has_placeholder.is_(False),  # noqa: E712
                                    Episode.block_placeholder.is_(False),  # noqa: E712
                                )
                                .all()
                            )
                            seen_sids: set[int] = set()
                            for row in ep_rows:
                                eid = row[0]
                                esid = row[1] if len(row) > 1 else None
                                if eid is not None:
                                    episode_ids.append(int(eid))
                                if esid is not None and int(esid) not in seen_sids:
                                    seen_sids.add(int(esid))
                                    grp = series_providers.get(int(esid))
                                    if grp:
                                        expected_groups.append(grp)

    if not movie_ids and not episode_ids:
        return {
            "movies": 0,
            "episodes": 0,
            "created": 0,
            "expected_provider_key_groups": [],
            "since_epoch": None,
        }

    # Subtract a small clock-skew buffer so Plex's addedAt >= since_epoch query catches all
    # items created during this materialization pass even if Plex and host clocks drift slightly.
    since_epoch = max(0, int(time.time()) - 60)
    created_count = 0
    label = f"Collection {recipe_name}" if recipe_name else "Collection lookahead exemption"
    try:
        run_determination_for_entities(
            movie_ids=movie_ids or None,
            episode_ids=episode_ids or None,
        )
        mat_stats = run_materialization_for_entities(
            movie_ids=movie_ids or None,
            episode_ids=episode_ids or None,
            observation_source="collection_lookahead_exempt",
            log_subject=label,
        )
        if isinstance(mat_stats, dict):
            created_count = int(mat_stats.get("created") or 0)
        # Invalidate Plex section listing/index caches so the immediately following
        # collection sync resolves placeholders that were just materialized and scanned.
        try:
            from services.media_servers.plex_collections import invalidate_plex_collection_caches

            invalidate_plex_collection_caches()
        except Exception:
            pass
    except Exception as exc:
        logger.warning(
            f"Collections: immediate materialization for {label} failed: {exc}",
            extra={"emoji_type": "warning"},
        )
    return {
        "movies": len(movie_ids),
        "episodes": len(episode_ids),
        "created": created_count,
        "expected_provider_key_groups": expected_groups if created_count > 0 else [],
        "since_epoch": since_epoch if created_count > 0 else None,
    }

