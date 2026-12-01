"""Phase 6 M1: asset/lifecycle preview groups and Leaving soon stub-survival counts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from services.catalog_sources import _member_preview_dict, _prune_hint_for_member


def test_member_preview_dict_splits_asset_and_lifecycle():
    m = MagicMock()
    m.canonical_id = "42"
    m.rank = 7
    m.title = "Test"
    m.year = 2024
    m.poster_url = None
    m.not_stubbed_reason = None
    m.missing_since = datetime.now(timezone.utc) - timedelta(days=2)

    item = _member_preview_dict(m, arr_owned=set(), sourced={42}, prune_days=7)
    assert item["lifecycle"] == "leaving"
    assert item["asset"] == "sourced"
    assert item["rank"] is None
    assert item["last_rank"] == 7
    assert item["stub_state"] == "sourced"  # deprecated: asset wins
    assert item["prune_hint"]


def test_prune_hint_waiting_when_days_elapsed():
    m = MagicMock()
    m.missing_since = datetime.now(timezone.utc) - timedelta(days=10)
    assert _prune_hint_for_member(m, prune_days=7) == "waiting on sync"


def test_member_preview_active_has_rank():
    m = MagicMock()
    m.canonical_id = "9"
    m.rank = 3
    m.title = "Active"
    m.year = 2020
    m.poster_url = None
    m.not_stubbed_reason = None
    m.missing_since = None
    item = _member_preview_dict(m, arr_owned={9}, sourced=set(), prune_days=7)
    assert item["lifecycle"] == "active"
    assert item["asset"] == "arr"
    assert item["rank"] == 3
    assert item["last_rank"] is None
