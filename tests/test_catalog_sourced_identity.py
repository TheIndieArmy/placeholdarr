"""Phase 0: reserved catalog_sourced key must not resolve to Arr or be tombstoned."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services.catalog_identity import (
    CATALOG_SOURCED_INSTANCE_KEY,
    is_reserved_instance_key,
)
from tests.test_multi_instance_4k_gaps import THREE_RADARR, _FakeSettings


def test_is_reserved_instance_key_accepts_canonical_and_aliases():
    assert is_reserved_instance_key(CATALOG_SOURCED_INSTANCE_KEY) is True
    assert is_reserved_instance_key("catalog:sourced") is True
    assert is_reserved_instance_key("tmdb:discover") is True
    assert is_reserved_instance_key("tmdb_discover") is True
    assert is_reserved_instance_key("radarr_primary") is False
    assert is_reserved_instance_key("") is False
    assert is_reserved_instance_key(None) is False


def test_resolve_arr_instance_returns_none_for_reserved_not_primary():
    fake = _FakeSettings()
    assert fake.resolve_arr_instance("radarr", instance_key=CATALOG_SOURCED_INSTANCE_KEY) is None
    assert fake.resolve_arr_instance("radarr", instance_id=CATALOG_SOURCED_INSTANCE_KEY) is None
    assert fake.resolve_arr_endpoint("radarr", instance_key=CATALOG_SOURCED_INSTANCE_KEY) == ("", "")
    # Unknown non-reserved keys still fall through to primary (legacy behavior).
    primary = fake.resolve_arr_instance("radarr", instance_key="no_such_instance")
    assert primary is not None
    assert primary["instance_key"] == "radarr_primary"


def test_resolve_arr_instance_still_matches_real_keys():
    fake = _FakeSettings()
    assert (
        fake.resolve_arr_instance("radarr", instance_key="radarr_secondary")["instance_key"]
        == "radarr_secondary"
    )


def test_sync_resolve_instance_identity_keeps_reserved_key():
    from services.source_of_truth.sync_runner import _resolve_instance_identity

    with patch("services.source_of_truth.sync_runner.settings", _FakeSettings()):
        iid, key = _resolve_instance_identity("radarr", CATALOG_SOURCED_INSTANCE_KEY)
    assert key == CATALOG_SOURCED_INSTANCE_KEY
    assert iid == CATALOG_SOURCED_INSTANCE_KEY


def test_row_instance_key_does_not_canonicalize_reserved_to_primary():
    from services.source_of_truth import event_playback

    with patch.object(event_playback, "settings", _FakeSettings()):
        row = SimpleNamespace(instance_key=CATALOG_SOURCED_INSTANCE_KEY, tmdbid=1)
        assert event_playback._row_instance_key(row) == CATALOG_SOURCED_INSTANCE_KEY


def test_queue_monitor_skips_reserved_movie():
    from services.source_of_truth.queue_monitor_producer import _queue_monitor_arr_target

    movie = SimpleNamespace(id=9, instance_key=CATALOG_SOURCED_INSTANCE_KEY)
    assert _queue_monitor_arr_target(movie=movie) is None
    movie_ok = SimpleNamespace(id=10, instance_key="radarr_primary")
    assert _queue_monitor_arr_target(movie=movie_ok) == ("radarr", "radarr_primary")


def test_entity_reconcile_sourced_movie_skips_arr():
    from services.source_of_truth import entity_reconcile

    session = MagicMock()
    movie = SimpleNamespace(
        id=1,
        instance_key=CATALOG_SOURCED_INSTANCE_KEY,
        radarrid=None,
        title="Sourced",
        is_deleted=False,
    )
    session.query.return_value.filter.return_value.first.return_value = movie
    targets = entity_reconcile._resolve_targets(session, "movie", 1)
    assert targets.skip_arr is True
    assert targets.movie_row_ids == [1]
    assert targets.arr_label == "Catalog"


def test_apply_sourced_identity_clears_pin_never_flags():
    from services.catalog_identity import apply_sourced_instance_identity

    fields = {
        "title": "X",
        "force_placeholder": True,
        "force_placeholder_despite_sibling": True,
        "block_placeholder": True,
        "placeholder_policy_source": "manual",
    }
    apply_sourced_instance_identity(fields)
    assert fields["instance_key"] == CATALOG_SOURCED_INSTANCE_KEY
    assert fields["force_placeholder"] is False
    assert fields["force_placeholder_despite_sibling"] is False
    assert fields["block_placeholder"] is False
    assert fields["placeholder_policy_source"] is None


def test_ensure_arr_remote_poster_skips_reserved():
    from services import poster_language

    movie = SimpleNamespace(
        remote_poster="",
        instance_key=CATALOG_SOURCED_INSTANCE_KEY,
        radarrid=99,
        __tablename__="movie",
    )
    # Duck-type as movie without importing ORM.
    assert poster_language.ensure_arr_remote_poster_current(movie) is False


def _tombstone_filter_session():
    """Session stub that records SQLAlchemy filter clauses (query may pass columns)."""
    session = MagicMock()
    filter_args: list = []

    class _Q:
        def filter(self, *args, **kwargs):
            filter_args.extend(args)
            return self

        def all(self):
            return []

        def update(self, *args, **kwargs):
            return 0

        def join(self, *args, **kwargs):
            return self

    session.query.side_effect = lambda *a, **k: _Q()
    return session, filter_args


def test_tombstone_unconfigured_uses_reserved_keys_with_arr_configured():
    """Reserved key helper is consulted so catalog_sourced is excluded from tombstone."""
    from services.source_of_truth import arr_instance_reconcile as reconcile

    arr_json = __import__("json").dumps(THREE_RADARR)
    session, filter_args = _tombstone_filter_session()
    with (
        patch.object(reconcile, "get_session", return_value=session),
        patch(
            "services.catalog_identity.reserved_instance_keys_for_sql",
            return_value=(CATALOG_SOURCED_INSTANCE_KEY,),
        ) as spy,
    ):
        stats = reconcile.tombstone_unconfigured_arr_rows(arr_json)
    assert stats["movies_tombstoned"] == 0
    spy.assert_called()
    # Movies: is_deleted + reserved NOT IN + configured NOT IN
    not_in = [a for a in filter_args if "NOT IN" in str(a)]
    assert len(not_in) >= 2


def test_tombstone_unconfigured_uses_reserved_keys_with_zero_arr():
    """Empty Arr config still applies reserved exclusion (does not wipe all movies)."""
    from services.source_of_truth import arr_instance_reconcile as reconcile

    session, filter_args = _tombstone_filter_session()
    with (
        patch.object(reconcile, "get_session", return_value=session),
        patch(
            "services.catalog_identity.reserved_instance_keys_for_sql",
            return_value=(CATALOG_SOURCED_INSTANCE_KEY,),
        ) as spy,
    ):
        stats = reconcile.tombstone_unconfigured_arr_rows("[]")
    assert stats["movies_tombstoned"] == 0
    assert stats["series_tombstoned"] == 0
    spy.assert_called()
    # With no Arr keys, movies still get reserved NOT IN (not an unfiltered wipe).
    not_in = [a for a in filter_args if "NOT IN" in str(a) and "movie.instance_key" in str(a)]
    assert len(not_in) >= 1, filter_args


def test_disk_cleanup_instance_keys_include_reserved():
    from services.source_of_truth.arr_share_guard import disk_cleanup_instance_keys

    with patch(
        "services.source_of_truth.arr_share_guard.settings",
        _FakeSettings(),
    ):
        keys = disk_cleanup_instance_keys("radarr")
    assert CATALOG_SOURCED_INSTANCE_KEY in keys
    assert "radarr_primary" in keys


def test_filter_movie_disk_cleanup_protects_arr_sibling_from_sourced_teardown():
    """Retiring a catalog_sourced stub must not delete a path still on an Arr sibling."""
    from services.source_of_truth import arr_share_guard as guard

    shared = "/data/placeholders/Movie (2020)/Movie (2020).mp4"
    sourced = SimpleNamespace(
        id=1,
        tmdbid=42,
        instance_key=CATALOG_SOURCED_INSTANCE_KEY,
        placeholder_filepath=shared,
    )
    arr_sib = SimpleNamespace(
        id=2,
        tmdbid=42,
        instance_key="radarr_primary",
        placeholder_filepath=shared,
        is_deleted=False,
    )

    class _Q:
        def __init__(self, rows):
            self._rows = rows

        def filter(self, *a, **k):
            return self

        def all(self):
            return self._rows

    session = MagicMock()

    def _query(model, *a, **k):
        # First query is Movie siblings; Placeholder query returns empty.
        name = getattr(model, "__name__", str(model))
        if name == "Movie" or model is guard.Movie:
            return _Q([arr_sib])
        return _Q([])

    session.query.side_effect = _query

    with (
        patch.object(guard, "protect_shared_placeholder_disk_paths", return_value=True),
        patch.object(
            guard,
            "disk_cleanup_instance_keys",
            return_value={CATALOG_SOURCED_INSTANCE_KEY, "radarr_primary"},
        ),
    ):
        kept = guard.filter_movie_disk_cleanup_paths(session, sourced, [shared])
    assert kept == []


def test_movie_repo_add_keeps_reserved_identity():
    from services.catalog_identity import CATALOG_SOURCED_INSTANCE_ID
    from services.postgres.movie_repo import MovieRepository

    session = MagicMock()
    captured: dict = {}

    def _add(obj):
        captured["instance_id"] = getattr(obj, "instance_id", None)
        captured["instance_key"] = getattr(obj, "instance_key", None)

    session.add.side_effect = _add
    repo = MovieRepository(session)
    with patch("services.postgres.movie_repo.settings", _FakeSettings()), patch(
        "services.postgres.movie_repo.Movie",
        side_effect=lambda **kw: SimpleNamespace(**kw),
    ):
        repo.add(tmdbid=1, title="X", year=2020, instance_key=CATALOG_SOURCED_INSTANCE_KEY)
    assert captured["instance_id"] == CATALOG_SOURCED_INSTANCE_ID
    assert captured["instance_key"] == CATALOG_SOURCED_INSTANCE_KEY

