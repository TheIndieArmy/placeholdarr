"""Coming Soon art determine must reuse ArtDetermineContext without nested SQL (#233)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from services.art_determine_context import ArtDetermineContext
from services.poster_layouts import _coming_soon_or_new_ep_date_iso, resolve_label_tokens


def _ctx_with_next_air() -> ArtDetermineContext:
    ctx = ArtDetermineContext(today=date(2026, 12, 12))
    ctx.layouts_ensured = True
    ctx.layout_doc = {}
    # Series-level and season-level maps (None is a hit, not a miss).
    ctx.next_air_by_series[1] = date(2026, 12, 20)
    ctx.next_air_by_season[10] = date(2026, 12, 15)
    ctx.next_air_by_season[11] = None
    return ctx


def test_layout_date_token_uses_series_and_season_maps_without_sql():
    ctx = _ctx_with_next_air()
    series = SimpleNamespace(id=1, title="Show")
    season = SimpleNamespace(id=10, season_number=1)
    season_none = SimpleNamespace(id=11, season_number=2)

    with patch("services.postgres.db.session_scope") as mock_scope:
        mock_scope.side_effect = AssertionError("unexpected nested session_scope")

        assert (
            _coming_soon_or_new_ep_date_iso(
                media_kind="tv",
                series=series,
                art_ctx=ctx,
            )
            == "2026-12-20"
        )
        assert (
            _coming_soon_or_new_ep_date_iso(
                media_kind="tv",
                series=series,
                season=season,
                art_ctx=ctx,
            )
            == "2026-12-15"
        )
        # Cached None must remain a hit (empty token), not fall back to SQL.
        assert (
            _coming_soon_or_new_ep_date_iso(
                media_kind="tv",
                series=series,
                season=season_none,
                art_ctx=ctx,
            )
            == ""
        )
        tokens = resolve_label_tokens(
            media_kind="tv",
            series=series,
            season=season,
            coming_soon_label="New Ep. - Dec 15",
            art_ctx=ctx,
        )
        assert tokens["ComingSoonOrNewEpDate"] == "2026-12-15"
        assert tokens["ComingSoonOrNewEp"] == "New Ep. - Dec 15"
        mock_scope.assert_not_called()

    assert ctx.next_air_hits >= 3
    assert ctx.next_air_fallbacks == 0


def test_layout_compose_kwargs_passes_art_ctx_into_token_resolve():
    """Regression for the missed stack: _layout_compose_kwargs → resolve_label_tokens."""
    from services import placeholder_poster_art as art

    ctx = _ctx_with_next_air()
    series = SimpleNamespace(id=1, title="Show")
    season = SimpleNamespace(id=10, season_number=1)

    with patch("services.postgres.db.session_scope") as mock_scope:
        mock_scope.side_effect = AssertionError("unexpected nested session_scope")
        with patch("services.poster_layouts.ensure_layouts_persisted", return_value={}):
            with patch(
                "services.poster_layouts.pick_profile_key",
                return_value="tv.placeholder.coming_soon",
            ):
                with patch(
                    "services.poster_layouts.get_profile",
                    return_value={"labels": [], "grayscale": False},
                ):
                    with patch("services.poster_layouts.grid_size_for_profile", return_value=(1, 1)):
                        kw = art._layout_compose_kwargs(
                            "tv",
                            coming_soon=True,
                            coming_soon_label="New Ep. - Dec 15",
                            series=series,
                            season=season,
                            art_ctx=ctx,
                        )
        mock_scope.assert_not_called()

    assert kw["layout_tokens"]["ComingSoonOrNewEpDate"] == "2026-12-15"
    assert ctx.next_air_fallbacks == 0
    assert ctx.next_air_hits >= 1


def test_missing_map_entry_falls_back_to_sql_and_counts():
    ctx = ArtDetermineContext(today=date(2026, 12, 12))
    ctx.layouts_ensured = True
    ctx.layout_doc = {}
    series = SimpleNamespace(id=99, title="Missing")

    class _Sess:
        def query(self, *_a, **_k):
            return self

        def join(self, *_a, **_k):
            return self

        def filter(self, *_a, **_k):
            return self

        def order_by(self, *_a, **_k):
            return self

        def first(self):
            return (date(2027, 1, 1),)

    with patch("services.postgres.db.session_scope") as mock_scope:
        mock_scope.return_value.__enter__ = lambda s: _Sess()
        mock_scope.return_value.__exit__ = lambda *a: False

        iso = _coming_soon_or_new_ep_date_iso(
            media_kind="tv",
            series=series,
            art_ctx=ctx,
        )
        assert iso == "2027-01-01"
        assert ctx.next_air_fallbacks == 1
        assert mock_scope.called
