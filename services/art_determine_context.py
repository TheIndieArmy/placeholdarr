"""Run-scoped caches for Coming Soon / art determination (#233).

Bulk-loads display_status and next-air dates once per determine pass so
``*_art_needs_refresh`` does not open nested sessions per placeholder.
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from core.logger import logger

_BAKE_ART_CTX: ContextVar[ArtDetermineContext | None] = ContextVar(
    "placeholdarr_bake_art_ctx",
    default=None,
)


def get_bake_art_ctx() -> ArtDetermineContext | None:
    """Run-scoped stamp cache for placeholder bake jobs."""
    return _BAKE_ART_CTX.get()


def set_bake_art_ctx(ctx: ArtDetermineContext | None):
    return _BAKE_ART_CTX.set(ctx)


def reset_bake_art_ctx(token) -> None:
    _BAKE_ART_CTX.reset(token)


@dataclass
class ArtDetermineContext:
    """Optional context threaded through art needs-refresh helpers.

    When omitted (``None``), helpers keep their historical nested-session behavior.
    """

    today: date
    movie_status: dict[int, str | None] = field(default_factory=dict)
    episode_status: dict[int, str | None] = field(default_factory=dict)
    # Key present (including None) means "bulk answered"; missing means fallback.
    next_air_by_series: dict[int, date | None] = field(default_factory=dict)
    next_air_by_season: dict[int, date | None] = field(default_factory=dict)
    layouts_ensured: bool = False
    layout_doc: Any | None = None
    _stamp_cache: dict[tuple[Any, ...], dict[str, Any]] = field(default_factory=dict)

    status_hits: int = 0
    status_fallbacks: int = 0
    status_fallback_s: float = 0.0
    next_air_hits: int = 0
    next_air_fallbacks: int = 0
    next_air_fallback_s: float = 0.0
    layout_ensure_calls: int = 0
    layout_ensure_s: float = 0.0
    bulk_status_s: float = 0.0
    bulk_next_air_s: float = 0.0
    stamp_cache_hits: int = 0
    stamp_cache_misses: int = 0
    disk_stat_calls: int = 0
    disk_meta_reads: int = 0
    meta_cache_hits: int = 0
    stat_cache_hits: int = 0
    cached_meta_by_path: dict[str, dict[str, Any]] = field(default_factory=dict)
    disk_meta_backfills: dict[str, dict[str, Any]] = field(default_factory=dict)
    valid_art_file_cache: dict[str, bool] = field(default_factory=dict)
    started_monotonic: float = field(default_factory=time.monotonic)
    overlay_recipe_id: int | None = None
    overlay_profile_key: str | None = None
    overlay_profile_body: dict[str, Any] | None = None
    _poster_overlay_enabled: bool | None = None

    def is_poster_overlay_enabled(self) -> bool:
        if self._poster_overlay_enabled is None:
            from services.poster_overlay import poster_overlay_enabled

            self._poster_overlay_enabled = bool(poster_overlay_enabled())
        return self._poster_overlay_enabled

    def movie_display_status(self, movie_id: int) -> tuple[str | None, bool]:
        """Return (status, from_cache). from_cache False means caller should fallback."""
        mid = int(movie_id)
        if mid in self.movie_status:
            self.status_hits += 1
            return self.movie_status[mid], True
        return None, False

    def episode_display_status(self, episode_id: int) -> tuple[str | None, bool]:
        eid = int(episode_id)
        if eid in self.episode_status:
            self.status_hits += 1
            return self.episode_status[eid], True
        return None, False

    def next_air(
        self,
        *,
        series_id: int,
        season_id: int | None = None,
    ) -> tuple[date | None, bool]:
        """Return (air_date, from_cache)."""
        if season_id is not None:
            sid = int(season_id)
            if sid in self.next_air_by_season:
                self.next_air_hits += 1
                return self.next_air_by_season[sid], True
            return None, False
        ssid = int(series_id)
        if ssid in self.next_air_by_series:
            self.next_air_hits += 1
            return self.next_air_by_series[ssid], True
        return None, False

    def note_status_fallback(self, elapsed_s: float) -> None:
        self.status_fallbacks += 1
        self.status_fallback_s += float(elapsed_s or 0.0)

    def note_next_air_fallback(self, elapsed_s: float) -> None:
        self.next_air_fallbacks += 1
        self.next_air_fallback_s += float(elapsed_s or 0.0)

    def ensure_layouts(self) -> dict[str, Any]:
        """Ensure layout doc once per determine run."""
        if self.layouts_ensured and isinstance(self.layout_doc, dict):
            return self.layout_doc
        self.layout_ensure_calls += 1
        t0 = time.monotonic()
        from services.poster_layouts import ensure_layouts_persisted_uncached

        doc = ensure_layouts_persisted_uncached()
        self.layout_ensure_s += time.monotonic() - t0
        self.layout_doc = doc if isinstance(doc, dict) else {}
        self.layouts_ensured = True
        return self.layout_doc

    def bind_overlay_recipe(self, recipe_id: int | None) -> None:
        if recipe_id is None:
            self.overlay_recipe_id = None
            self.overlay_profile_key = None
            self.overlay_profile_body = None
            return
        from services.overlay_recipes import get_recipe, profile_body_for_recipe, recipe_profile_key

        recipe = get_recipe(int(recipe_id))
        if recipe is None:
            self.overlay_recipe_id = None
            self.overlay_profile_key = None
            self.overlay_profile_body = None
            return
        self.overlay_recipe_id = int(recipe.id)
        self.overlay_profile_key = recipe_profile_key(recipe)
        body = profile_body_for_recipe(recipe)
        self.overlay_profile_body = dict(body) if isinstance(body, dict) else {"labels": [], "grayscale": False}

    def layers_stamp(
        self,
        *,
        grayscale: bool | None = None,
        profile_key: str | None = None,
    ) -> dict[str, Any]:
        effective_key = str(profile_key or "").strip()
        if self.overlay_profile_key:
            effective_key = str(self.overlay_profile_key)
        locale = "en"
        try:
            from services.layout_locale import get_layout_locale

            locale = str(get_layout_locale() or "en")
        except Exception:
            locale = "en"
        key = (grayscale, effective_key, self.overlay_recipe_id, locale)
        cached = self._stamp_cache.get(key)
        if cached is not None:
            self.stamp_cache_hits += 1
            return dict(cached)
        self.stamp_cache_misses += 1
        from services.poster_overlay import logo_asset_stamp, overlay_layer_fingerprint
        from services.poster_overlay import poster_banner_position

        if self.overlay_profile_body is not None and self.overlay_profile_key:
            from services.poster_layouts import profile_layout_fingerprint_for_body

            profile = self.overlay_profile_body
            layout_hash = profile_layout_fingerprint_for_body(self.overlay_profile_key, profile)
            stamp_grayscale = bool(profile.get("grayscale")) if grayscale is None else bool(grayscale)
            layers = overlay_layer_fingerprint(profile_key=self.overlay_profile_key)
        else:
            self.ensure_layouts()
            layers = overlay_layer_fingerprint(profile_key=profile_key)
            layout_hash = str(layers.get("layout_hash") or "")
            stamp_grayscale = bool(layers.get("grayscale")) if grayscale is None else bool(grayscale)
        stamp = {
            "grayscale": stamp_grayscale,
            "badge": bool(layers.get("badge")),
            "badge_position": str(layers.get("badge_position") or "bottom_right"),
            "placeholder_banner": bool(layers.get("placeholder_banner")),
            "banner_position": str(layers.get("banner_position") or poster_banner_position()),
            "logo_stamp": logo_asset_stamp(),
            "layout_hash": layout_hash,
            "layout_locale": str(layers.get("layout_locale") or "en"),
            "layout_profile": effective_key,
        }
        self._stamp_cache[key] = dict(stamp)
        return dict(stamp)

    def log_summary(self, *, scanned: int, needed: int, candidates: int | None = None) -> None:
        elapsed = time.monotonic() - self.started_monotonic
        cand = candidates if candidates is not None else scanned
        unchanged = max(0, int(cand) - int(needed))
        recipe_suffix = ""
        if self.overlay_recipe_id is not None:
            recipe_suffix = f" recipe_id={int(self.overlay_recipe_id)}"
        logger.info(
            f"Placeholder art determine done: scanned={scanned} needed={needed} unchanged={unchanged} "
            f"elapsed_s={elapsed:.1f}{recipe_suffix}",
            extra={"emoji_type": "info"},
        )
        logger.debug(
            "Placeholder art determine details: "
            f"candidates={cand} bulk_status_s={self.bulk_status_s:.3f} bulk_next_air_s={self.bulk_next_air_s:.3f} "
            f"status_hits={self.status_hits} status_fallbacks={self.status_fallbacks} "
            f"status_fallback_s={self.status_fallback_s:.3f} "
            f"next_air_hits={self.next_air_hits} next_air_fallbacks={self.next_air_fallbacks} "
            f"next_air_fallback_s={self.next_air_fallback_s:.3f} "
            f"layout_ensure_calls={self.layout_ensure_calls} layout_ensure_s={self.layout_ensure_s:.3f} "
            f"stamp_hits={self.stamp_cache_hits} stamp_misses={self.stamp_cache_misses} "
            f"disk_stat_calls={self.disk_stat_calls} disk_meta_reads={self.disk_meta_reads} "
            f"meta_cache_hits={self.meta_cache_hits} stat_cache_hits={self.stat_cache_hits}",
            extra={"emoji_type": "debug"},
        )


def build_art_determine_context(session, placeholders: list[Any]) -> ArtDetermineContext:
    """Bulk-load status and next-air maps for a determine pass."""
    from datetime import date as date_cls

    from sqlalchemy import func

    from services.app_timezone import local_today
    from services.postgres.models import Episode, Placeholder, Season

    today = local_today()
    if not isinstance(today, date_cls):
        today = date_cls.today()

    ctx = ArtDetermineContext(today=today)
    for ph in placeholders:
        extra = getattr(ph, "extra", None)
        if not isinstance(extra, dict):
            continue
        art_meta = extra.get("art_meta")
        if not isinstance(art_meta, dict):
            continue
        for mp, md in art_meta.items():
            if isinstance(mp, str) and isinstance(md, dict) and mp not in ctx.cached_meta_by_path:
                ctx.cached_meta_by_path[mp] = md
    movie_ids = sorted(
        {int(ph.movie_id) for ph in placeholders if getattr(ph, "movie_id", None) is not None}
    )
    episode_ids = sorted(
        {
            int(ph.episode_id)
            for ph in placeholders
            if getattr(ph, "episode_id", None) is not None
        }
    )
    series_ids = sorted(
        {
            int(ph.series_id)
            for ph in placeholders
            if getattr(ph, "series_id", None) is not None
        }
    )
    # Series linked via episode rows (Coming Soon episode thumbs).
    # Bulk next-air still needs those series ids.
    if episode_ids:
        ep_series = (
            session.query(Season.series_id)
            .join(Episode, Episode.season_id == Season.id)
            .filter(Episode.id.in_(episode_ids))
            .distinct()
            .all()
        )
        for (sid,) in ep_series:
            if sid is not None:
                series_ids.append(int(sid))
        series_ids = sorted(set(series_ids))

    t0 = time.monotonic()
    # Same semantics as lookup_active_placeholder_display_status: active row,
    # highest placeholder id wins when multiples exist.
    if movie_ids:
        rows = (
            session.query(Placeholder.movie_id, Placeholder.display_status, Placeholder.id)
            .filter(
                Placeholder.has_placeholder == True,  # noqa: E712
                Placeholder.movie_id.in_(movie_ids),
            )
            .order_by(Placeholder.movie_id.asc(), Placeholder.id.desc())
            .all()
        )
        seen: set[int] = set()
        for mid, status, _pid in rows:
            if mid is None:
                continue
            mid_i = int(mid)
            if mid_i in seen:
                continue
            seen.add(mid_i)
            ctx.movie_status[mid_i] = str(status) if status else None
        for mid in movie_ids:
            ctx.movie_status.setdefault(int(mid), None)

    if episode_ids:
        rows = (
            session.query(Placeholder.episode_id, Placeholder.display_status, Placeholder.id)
            .filter(
                Placeholder.has_placeholder == True,  # noqa: E712
                Placeholder.episode_id.in_(episode_ids),
            )
            .order_by(Placeholder.episode_id.asc(), Placeholder.id.desc())
            .all()
        )
        seen_e: set[int] = set()
        for eid, status, _pid in rows:
            if eid is None:
                continue
            eid_i = int(eid)
            if eid_i in seen_e:
                continue
            seen_e.add(eid_i)
            ctx.episode_status[eid_i] = str(status) if status else None
        for eid in episode_ids:
            ctx.episode_status.setdefault(int(eid), None)
    ctx.bulk_status_s = time.monotonic() - t0

    t1 = time.monotonic()
    # Seed None for every series so "no next episode" does not fall back to SQL.
    for sid in series_ids:
        ctx.next_air_by_series[int(sid)] = None

    if series_ids:
        rows = (
            session.query(
                Season.series_id,
                Episode.season_id,
                func.min(Episode.air_date),
            )
            .join(Season, Season.id == Episode.season_id)
            .filter(
                Season.series_id.in_(series_ids),
                Season.is_deleted == False,  # noqa: E712
                Episode.is_deleted == False,  # noqa: E712
                Episode.has_file == False,  # noqa: E712
                Episode.air_date.isnot(None),
                Episode.air_date >= today,
            )
            .group_by(Season.series_id, Episode.season_id)
            .all()
        )
        series_min: dict[int, date] = {}
        for series_id, season_id, air in rows:
            if series_id is None or season_id is None or air is None:
                continue
            sid_i = int(series_id)
            season_i = int(season_id)
            air_d = air if isinstance(air, date_cls) else None
            if air_d is None:
                try:
                    air_d = date_cls.fromisoformat(str(air)[:10])
                except Exception:
                    continue
            ctx.next_air_by_season[season_i] = air_d
            prev = series_min.get(sid_i)
            if prev is None or air_d < prev:
                series_min[sid_i] = air_d
        for sid_i, air_d in series_min.items():
            ctx.next_air_by_series[sid_i] = air_d

        # Seasons under candidate series with no future unaired ep: cache None.
        season_rows = (
            session.query(Season.id)
            .filter(
                Season.series_id.in_(series_ids),
                Season.is_deleted == False,  # noqa: E712
            )
            .all()
        )
        for (season_id,) in season_rows:
            if season_id is not None:
                ctx.next_air_by_season.setdefault(int(season_id), None)
    ctx.bulk_next_air_s = time.monotonic() - t1

    # Layouts + stamps once up front so the first needs_refresh is not special.
    try:
        ctx.ensure_layouts()
    except Exception as exc:
        logger.debug(
            f"art determine layout ensure skipped: {exc}",
            extra={"emoji_type": "debug"},
        )

    return ctx
