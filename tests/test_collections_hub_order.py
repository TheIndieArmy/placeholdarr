"""Unit tests for Collections hub Ordering helpers."""

from __future__ import annotations

from services.collections.hub_order import _rating_key_from_hub_identifier, _serialize_hub


def test_rating_key_from_custom_collection_identifier():
    assert _rating_key_from_hub_identifier("custom.collection.1.98765") == "98765"
    assert _rating_key_from_hub_identifier("12345") == "12345"
    assert _rating_key_from_hub_identifier("") is None
    assert _rating_key_from_hub_identifier("movie.recentlyadded") is None


class _FakeHub:
    identifier = "custom.collection.3.42"
    title = "Popular Movies"
    promotedToRecommended = True
    promotedToOwnHome = False
    promotedToSharedHome = True
    deletable = True


def test_serialize_hub_attaches_recipe_hint():
    ownership = {
        "rk:42": {
            "placeholdarr_owned": True,
            "recipe_id": 9,
            "recipe_name": "Discover · Popular Movies",
        }
    }
    row = _serialize_hub(_FakeHub(), ownership)
    assert row["identifier"] == "custom.collection.3.42"
    assert row["rating_key"] == "42"
    assert row["promoted_to_recommended"] is True
    assert row["promoted_to_shared"] is True
    assert row["placeholdarr_owned"] is True
    assert row["recipe_id"] == 9


def test_reorder_hubs_by_titles_matches_case_insensitively(monkeypatch):
    from types import SimpleNamespace
    from services.collections import hub_order

    managed = [
        SimpleNamespace(title="Sci-Fi", identifier="custom.collection.1.101"),
        SimpleNamespace(title="Popular Movies", identifier="custom.collection.1.102"),
    ]
    fake_section = SimpleNamespace(managedHubs=lambda: managed)
    fake_plex = SimpleNamespace(library=SimpleNamespace(sectionByID=lambda sid: fake_section))
    reordered = []

    monkeypatch.setattr(hub_order, "get_plex_server", lambda: fake_plex)
    monkeypatch.setattr(
        hub_order,
        "reorder_managed_hubs",
        lambda sid, ids: reordered.append((sid, ids)) or {"moved": len(ids)},
    )

    out = hub_order.apply_hub_row_order(1, collection_titles=["popular movies", "sci-fi"])
    assert out["ok"] is True
    assert out["missing_titles"] == []
    assert reordered == [(1, ["custom.collection.1.102", "custom.collection.1.101"])]

