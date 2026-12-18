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
