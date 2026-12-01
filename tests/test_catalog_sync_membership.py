"""Phase 2a: catalog sync membership / prune / Arr-owns helpers."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services.catalog_identity import CATALOG_SOURCED_INSTANCE_KEY


def test_is_unreleased_future_date():
    from services.catalog_sync import _is_unreleased

    assert _is_unreleased({"date": "2099-01-01", "year": 2099}) is True
    assert _is_unreleased({"date": "2000-01-01", "year": 2000}) is False


def test_fetch_trusted_rejects_sharp_drop():
    """Sharply smaller fetch must not advance prune (lock sentence 9)."""
    from services.catalog_sync import _sync_one_source

    source = SimpleNamespace(
        id=1,
        name="Trending",
        media_type="movie",
        source_type="tmdb_trending",
        cap_n=50,
        config={
            "arr_instance_key": "radarr_primary",
            "quality_profile_id": 1,
            "root_folder_path": "/movies",
            "prune_days": 7,
        },
        last_run_summary={"fetch_count": 50, "fetch_trusted": True, "miss_streak": {"1": 1}},
        last_run_at=None,
    )
    session = MagicMock()
    session.query.return_value.filter.return_value.all.return_value = []
    materialize_ids: list[int] = []

    with patch("services.catalog_sync._fetch_source_items", return_value=[{"tmdb_id": i} for i in range(1, 11)]):
        summary = _sync_one_source(
            session,
            source,
            dismissed=set(),
            materialize_ids=materialize_ids,
            trigger="test",
        )

    assert summary["ok"] is False
    assert summary["fetch_trusted"] is False
    assert "previous good" in (summary.get("error") or "")
    # miss_streak preserved from prior summary
    assert source.last_run_summary.get("miss_streak") == {"1": 1}


def test_on_arr_movie_created_retires_sourced_stub():
    from services import catalog_sync as cs

    movie = SimpleNamespace(
        id=42,
        tmdbid=99,
        instance_key=CATALOG_SOURCED_INSTANCE_KEY,
        is_deleted=False,
        placeholder_filepath=None,
        placeholder_folder=None,
        has_placeholder=True,
    )
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = movie

    with (
        patch.object(cs, "get_session", return_value=session),
        patch.object(cs, "_retire_sourced_movie", return_value=True) as retire,
        patch.object(cs, "_materialize_movie_ids") as mat,
    ):
        out = cs.on_arr_movie_created(tmdbid=99)

    assert out["retired"] is True
    retire.assert_called_once()
    mat.assert_called_once_with([42])


def test_prune_days_clamped():
    from services.catalog_sync import _prune_days

    assert _prune_days({"prune_days": 7}) == 7
    assert _prune_days({"prune_days": 0}) == 1
    assert _prune_days({"prune_days": 999}) == 90
