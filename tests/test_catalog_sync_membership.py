"""Phase 2a: catalog sync membership / prune / Arr-owns helpers."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services.catalog_identity import CATALOG_SOURCED_INSTANCE_KEY


def test_is_unreleased_future_date():
    from services.catalog_sync import _is_unreleased

    assert _is_unreleased({"date": "2099-01-01", "year": 2099}) is True
    assert _is_unreleased({"date": "2000-01-01", "year": 2000}) is False


def test_not_stubbed_reason_respects_lookahead_and_ignore():
    from datetime import date

    from services.catalog_sync import not_stubbed_reason_for_item

    today = date(2026, 3, 28)
    past = {"date": "2020-01-01", "year": 2020}
    inside = {"date": "2026-04-10", "year": 2026}  # 13 days ahead
    outside = {"date": "2026-12-16", "year": 2026}  # far future
    no_year = {"date": None, "year": None}

    with patch("services.catalog_sync._calendar_lookahead_days", return_value=30):
        assert not_stubbed_reason_for_item(past, today=today) is None
        assert not_stubbed_reason_for_item(inside, today=today) is None
        assert not_stubbed_reason_for_item(outside, today=today) == "outside_lookahead"
        assert not_stubbed_reason_for_item(outside, ignore_lookahead=True, today=today) is None
        assert not_stubbed_reason_for_item(no_year, today=today) == "no_year"

    with patch("services.catalog_sync._calendar_lookahead_days", return_value=0):
        assert not_stubbed_reason_for_item(inside, today=today) == "outside_lookahead"
        assert not_stubbed_reason_for_item(inside, ignore_lookahead=True, today=today) is None

    with patch("services.catalog_sync._calendar_lookahead_days", return_value=-1):
        assert not_stubbed_reason_for_item(outside, today=today) is None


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


def test_preview_catalog_list_dry_run_no_db_writes():
    from services import catalog_sync as cs

    fake_items = [
        {"tmdb_id": 10, "title": "A", "year": 2020, "poster_path": "/a.jpg", "date": "2020-01-01"},
        {"tmdb_id": 11, "title": "B", "year": 2021, "poster_path": "/b.jpg", "date": "2021-01-01"},
    ]
    session = MagicMock()
    session.query.return_value.filter.return_value.all.return_value = []
    session.query.return_value.filter.return_value.distinct.return_value.all.return_value = []

    with (
        patch.object(cs, "fetch_tmdb_items_for_params", return_value=fake_items),
        patch.object(cs, "get_session", return_value=session),
        patch.object(cs, "_poster_url", side_effect=lambda p: f"https://img{p}"),
        patch.object(cs, "_dismissed_ids", return_value=set()),
        patch.object(cs, "_arr_owns_tmdb_ids", return_value={10}),
    ):
        out = cs.preview_catalog_list(source_type="tmdb_trending", cap_n=50, limit=12)

    assert out["ok"] is True
    assert out["count"] == 2
    assert out["items"][0]["stub_state"] == "arr"
    assert out["items"][1]["stub_state"] == "pending"
    session.commit.assert_not_called()
    session.add.assert_not_called()


def test_enrichment_from_list_item_maps_genres_and_overview():
    from services import catalog_sync as cs

    item = {
        "tmdb_id": 1,
        "overview": "Scary stuff",
        "genre_ids": [27, 53],
        "backdrop_path": "/b.jpg",
        "vote_average": 7.5,
        "vote_count": 100,
    }
    with (
        patch("services.tmdb_client.genre_names_for_ids", return_value=["Horror", "Thriller"]),
        patch.object(cs, "_poster_url", return_value="https://img/b.jpg"),
    ):
        out = cs.enrichment_from_list_item(item)

    assert out["radarr_overview"] == "Scary stuff"
    assert out["radarr_genres"] == ["Horror", "Thriller"]
    assert out["remote_fanart"] == "https://img/b.jpg"
    assert out["radarr_ratings"]["tmdb"]["value"] == 7.5


def test_ensure_sourced_stub_never_cap_blocked():
    """Phase 5a: soft global stub cap no longer blocks creates."""
    from services import catalog_sync as cs

    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = None
    created = SimpleNamespace(id=7, tmdbid=55, is_deleted=False)

    with (
        patch.object(cs, "_find_sourced_movie", return_value=None),
        patch.object(cs, "_placeholder_folder_for_sourced", return_value="/tmp/x"),
        patch.object(cs, "_upsert_movie", return_value=(created, True, True)),
        patch.object(cs, "enrichment_from_tmdb_details", return_value={"radarr_runtime": 99, "imdbid": "tt1"}),
        patch.object(cs, "apply_sourced_instance_identity", side_effect=lambda fields: fields),
    ):
        movie, status = cs._ensure_sourced_stub(
            session,
            tmdbid=55,
            title="Test",
            year=2020,
            poster_url=None,
            enrichment={"radarr_overview": "Hi", "radarr_genres": ["Drama"]},
            fetch_details=True,
        )

    assert status == "created"
    assert movie is created
    assert status != "cap_blocked"


def test_stub_totals_omit_global_cap():
    from services import catalog_sources as svc

    session = MagicMock()
    session.query.return_value.count.return_value = 0
    session.query.return_value.filter.return_value.count.return_value = 0
    session.query.return_value.filter.return_value.distinct.return_value.all.return_value = []
    session.query.return_value.filter.return_value.distinct.return_value.count.return_value = 0

    with patch.object(svc, "get_session", return_value=session):
        totals = svc.stub_totals()

    assert "sourced_stubs" in totals
    assert "leaving" in totals
    assert "global_cap" not in totals
    assert "global_cap_used" not in totals
