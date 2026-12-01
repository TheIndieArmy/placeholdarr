"""Phase 3a: shared catalog Keep / play-to-add helpers."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch


def test_resolve_movie_add_target_prefers_list_config():
    from services import catalog_add as ca

    mem = SimpleNamespace(rank=1, canonical_id="99")
    src = SimpleNamespace(
        id=2,
        name="Trending",
        config={
            "arr_instance_key": "radarr_secondary",
            "quality_profile_id": 4,
            "root_folder_path": "/movies",
            "arr_tag": "placeholdarr-trending",
        },
    )
    session = MagicMock()
    session.query.return_value.join.return_value.filter.return_value.order_by.return_value.all.return_value = [
        (mem, src)
    ]

    with patch.object(ca, "get_session", return_value=session):
        target = ca.resolve_movie_add_target(tmdb_id=99)

    assert target is not None
    assert target["arr_instance_key"] == "radarr_secondary"
    assert target["quality_profile_id"] == 4
    assert target["arr_tag"] == "placeholdarr-trending"
    assert target["source_id"] == 2


def test_add_sourced_movie_already_in_arr_retires():
    from services import catalog_add as ca

    arr_row = SimpleNamespace(id=10, instance_key="radarr_secondary")
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = arr_row

    with (
        patch.object(ca, "get_session", return_value=session),
        patch.object(ca, "get_add_sticky", return_value=None),
        patch.object(ca, "is_reserved_instance_key", return_value=False),
        patch.object(ca, "clear_add_sticky") as clear,
        patch("services.catalog_sync.on_arr_movie_created", return_value={"retired": True}) as retire,
    ):
        out = ca.add_sourced_movie_to_arr(tmdb_id=42, monitored=False, search=False, trigger="ui")

    assert out["ok"] is True
    assert out["status"] == "already_in_arr"
    retire.assert_called_once_with(tmdbid=42)
    clear.assert_called_once()


def test_add_sourced_movie_sticky_failed_blocks_without_clear():
    from services import catalog_add as ca

    with patch.object(
        ca,
        "get_add_sticky",
        return_value={"status": "failed", "error": "Radarr down"},
    ):
        out = ca.add_sourced_movie_to_arr(tmdb_id=7, monitored=True, search=True, trigger="playback")

    assert out["ok"] is False
    assert out["status"] == "sticky_failed"
