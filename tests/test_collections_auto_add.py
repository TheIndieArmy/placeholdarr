"""Phase AA: Auto Add to Arr definition + prune helpers."""

import pytest

from services.collections import auto_add
from services.collections.engine import RecipeValidationError, validate_definition


def test_normalize_auto_add_defaults():
    block = auto_add.normalize_block({"enabled": True})
    assert block is not None
    assert block["enabled"] is True
    assert block["prune_days"] == 7
    assert block["prune_mode"] == "remove"
    assert block["targets"] == []


def test_normalize_migrates_legacy_single_target():
    block = auto_add.normalize_block(
        {
            "enabled": True,
            "arr_instance_key": "sonarr",
            "quality_profile_id": 2,
            "root_folder_path": "/tv",
        }
    )
    assert block is not None
    assert block["targets"] == [
        {"arr_instance_key": "sonarr", "quality_profile_id": 2, "root_folder_path": "/tv"}
    ]


def test_normalize_multi_targets_dedupes_instance():
    block = auto_add.normalize_block(
        {
            "enabled": True,
            "targets": [
                {"arr_instance_key": "a", "quality_profile_id": 1, "root_folder_path": "/1"},
                {"arr_instance_key": "a", "quality_profile_id": 2, "root_folder_path": "/2"},
                {"arr_instance_key": "b", "quality_profile_id": 3, "root_folder_path": "/3"},
            ],
        }
    )
    assert block is not None
    assert len(block["targets"]) == 2
    assert block["targets"][0]["arr_instance_key"] == "a"
    assert block["targets"][1]["arr_instance_key"] == "b"


def test_validate_auto_add_requires_targets():
    with pytest.raises(RecipeValidationError, match="Auto Add"):
        validate_definition(
            {
                "sources": [{"type": "catalog"}],
                "filters": [],
                "auto_add": {"enabled": True},
            }
        )


def test_validate_auto_add_ok():
    out = validate_definition(
        {
            "sources": [{"type": "tmdb", "subtype": "trending", "window": "week"}],
            "filters": [],
            "limit": 25,
            "sort": "popularity",
            "auto_add": {
                "enabled": True,
                "targets": [
                    {
                        "arr_instance_key": "radarr",
                        "quality_profile_id": 4,
                        "root_folder_path": "/movies",
                    },
                    {
                        "arr_instance_key": "radarr-4k",
                        "quality_profile_id": 5,
                        "root_folder_path": "/movies-4k",
                    },
                ],
                "prune_days": 14,
                "prune_mode": "never",
            },
        }
    )
    assert out["auto_add"]["prune_mode"] == "never"
    assert out["auto_add"]["prune_days"] == 14
    assert len(out["auto_add"]["targets"]) == 2


def test_auto_add_ignores_unknown_placeholders_block():
    out = validate_definition(
        {
            "sources": [{"type": "tmdb", "subtype": "discover", "watch_region": "US"}],
            "filters": [],
            "limit": 20,
            "sort": "popularity",
            "auto_add": {
                "enabled": True,
                "arr_instance_key": "radarr",
                "quality_profile_id": 1,
                "root_folder_path": "/movies",
            },
            "placeholders": {
                "enabled": True,
                "arr_instance_key": "radarr",
                "quality_profile_id": 1,
                "root_folder_path": "/movies",
                "prune_days": 7,
            },
        }
    )
    assert out["auto_add"]["enabled"] is True
    assert "placeholders" not in out


def test_default_tag():
    assert auto_add.default_tag(12) == "placeholdarr-auto-12"


def test_preview_lineup_tags_arr_and_pending(monkeypatch):
    candidates = [
        {"title": "In Arr", "year": 2020, "tmdb_id": 1, "poster_path": "/a.jpg"},
        {"title": "Will Add", "year": 2021, "tmdb_id": 2, "poster_path": "/b.jpg"},
    ]

    class _Row:
        tmdb_id = 1
        imdb_id = None
        tvdb_id = None

    monkeypatch.setattr(
        "services.collections.engine._gather_source_candidates",
        lambda *a, **k: candidates,
    )
    monkeypatch.setattr(
        "services.collections.engine._load_catalog_rows",
        lambda *a, **k: [_Row()],
    )
    monkeypatch.setattr(
        "services.collections.engine._catalog_id_sets",
        lambda rows, section_type: {"tmdb": {1}, "imdb": set(), "tvdb": set()},
    )
    monkeypatch.setattr("services.collections.engine._tmdb_genre_map", lambda *a, **k: {})
    monkeypatch.setattr(
        "services.collections.engine._candidate_poster_url",
        lambda c: f"https://img{c.get('tmdb_id')}",
    )
    monkeypatch.setattr(
        "services.collections.membership.classify_catalog_rows_for_preview",
        lambda *a, **k: {"tmdb:1": "in_plex"},
    )

    out = auto_add.preview_lineup(
        {
            "sources": [{"type": "tmdb", "subtype": "trending", "window": "week"}],
            "filters": [],
            "limit": 10,
            "sort": "popularity",
        },
        section_type="show",
    )
    assert out["lineup_mode"] == "auto_add"
    assert out["lineup_summary"]["in_plex"] == 1
    assert out["lineup_summary"]["pending"] == 1
    assert [item["state"] for item in out["lineup"]] == ["in_plex", "pending"]
    assert out["lineup"][1]["title"] == "Will Add"


def _patch_lineup(monkeypatch, candidates):
    class _Row:
        tmdb_id = 1
        imdb_id = None
        tvdb_id = None

    monkeypatch.setattr("services.collections.engine._gather_source_candidates", lambda *a, **k: candidates)
    monkeypatch.setattr("services.collections.engine._load_catalog_rows", lambda *a, **k: [_Row()])
    monkeypatch.setattr(
        "services.collections.engine._catalog_id_sets",
        lambda rows, section_type: {"tmdb": {1}, "imdb": set(), "tvdb": set()},
    )
    monkeypatch.setattr("services.collections.engine._tmdb_genre_map", lambda *a, **k: {})
    monkeypatch.setattr("services.collections.engine._candidate_poster_url", lambda c: None)
    monkeypatch.setattr(
        "services.collections.membership.classify_catalog_rows_for_preview",
        lambda *a, **k: {"tmdb:1": "in_plex"},
    )


_LINEUP_DEF = {
    "sources": [{"type": "tmdb", "subtype": "trending", "window": "week"}],
    "filters": [],
    "limit": 10,
    "sort": "popularity",
}


def test_preview_lineup_reports_which_selected_libraries_hold_each_title(monkeypatch):
    candidates = [
        {"title": "In Arr", "year": 2020, "tmdb_id": 1},
        {"title": "Will Add", "year": 2021, "tmdb_id": 2},
    ]
    _patch_lineup(monkeypatch, candidates)
    from services.media_servers import plex_collections

    def _mask(section_id, section_type, groups):
        # Only the first title exists, and only in library 5.
        return [section_id == 5 and group == ["tmdb:1"] for group in groups]

    monkeypatch.setattr(plex_collections, "membership_mask", _mask)

    out = auto_add.preview_lineup(_LINEUP_DEF, section_type="movie", section_ids=[5, 1])

    assert out["lineup"][0]["in_libraries"] == [5]
    assert out["lineup"][1]["in_libraries"] == []


def test_preview_lineup_libraries_unknown_when_plex_unreadable(monkeypatch):
    _patch_lineup(monkeypatch, [{"title": "In Arr", "year": 2020, "tmdb_id": 1}])
    from services.media_servers import plex_collections

    def _boom(*a, **k):
        raise plex_collections.PlexCollectionsError("down")

    monkeypatch.setattr(plex_collections, "membership_mask", _boom)

    out = auto_add.preview_lineup(_LINEUP_DEF, section_type="movie", section_ids=[5])

    assert out["lineup"][0]["in_libraries"] is None


def test_preview_lineup_needs_max_items():
    out = auto_add.preview_lineup(
        {
            "sources": [{"type": "tmdb", "subtype": "trending", "window": "week"}],
            "filters": [],
            "sort": "popularity",
        },
        section_type="show",
    )
    assert "placeholders_notice" in out
    assert out["lineup_mode"] == "auto_add"


def _stub_run_job_deps(monkeypatch):
    from core.config import settings
    from services.source_of_truth import arr_api

    monkeypatch.setattr(
        type(settings),
        "resolve_arr_instance",
        lambda self, arr_type, instance_key=None: {"url": "http://radarr", "api_key": "k"},
    )
    monkeypatch.setattr(arr_api, "ensure_arr_tag", lambda **k: 7)
    monkeypatch.setattr(arr_api, "add_missing_titles", lambda **k: [])
    pruned_calls = []

    def _fake_prune(**kwargs):
        pruned_calls.append(kwargs["entry"])
        return True, "removed"

    monkeypatch.setattr(auto_add, "_prune_one", _fake_prune)
    monkeypatch.setattr(auto_add, "_restore_pruned_members", lambda **k: 0)
    return pruned_calls


def test_cross_recipe_prune_protected_until_off_all_lists(monkeypatch):
    from datetime import datetime, timedelta, timezone

    pruned_calls = _stub_run_job_deps(monkeypatch)
    defn = {
        "auto_add": {
            "enabled": True,
            "targets": [{"arr_instance_key": "radarr", "quality_profile_id": 1, "root_folder_path": "/m"}],
            "prune_days": 7,
            "prune_mode": "remove",
        }
    }
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    prev = {
        "auto_add": {
            "cut_count": 2,
            "members": {
                "tmdb:100@radarr": {"tmdb_id": 100, "instance_key": "radarr", "missing_since": old},
                "tmdb:200@radarr": {"tmdb_id": 200, "instance_key": "radarr", "missing_since": old},
            },
        }
    }

    # tmdb:100 is off this recipe's cut, but still on another recipe -> countdown clears, not pruned.
    # tmdb:200 is off ALL lists and past grace -> pruned.
    out = auto_add.run_job(
        recipe_id=1,
        definition=defn,
        section_type="movie",
        missing_items=[],
        cut_keys=["tmdb:300"],
        previous_summary=prev,
        other_active_keys={"tmdb:100"},
    )
    assert out["protected_by_other_recipes"] == 1
    assert "missing_since" not in out["members"]["tmdb:100@radarr"]
    assert "tmdb:200@radarr" not in out["members"]
    assert out["pruned"] == 1
    assert [c["tmdb_id"] for c in pruned_calls] == [200]
    assert "tmdb:300" in out["active_cut"]


def test_fetch_untrusted_does_not_start_or_run_prune(monkeypatch):
    from datetime import datetime, timedelta, timezone

    pruned_calls = _stub_run_job_deps(monkeypatch)
    defn = {
        "auto_add": {
            "enabled": True,
            "targets": [{"arr_instance_key": "radarr", "quality_profile_id": 1, "root_folder_path": "/m"}],
            "prune_days": 7,
            "prune_mode": "remove",
        }
    }
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    prev = {
        "auto_add": {
            "cut_count": 20,
            "active_cut": [f"tmdb:{i}" for i in range(1, 21)],
            "members": {
                "tmdb:1@radarr": {"tmdb_id": 1, "instance_key": "radarr"},
                "tmdb:2@radarr": {"tmdb_id": 2, "instance_key": "radarr", "missing_since": old},
            },
        }
    }

    # Glitched fetch returns only 2 titles vs previous 20 -> untrusted!
    out = auto_add.run_job(
        recipe_id=1,
        definition=defn,
        section_type="movie",
        missing_items=[],
        cut_keys=["tmdb:99", "tmdb:98"],
        previous_summary=prev,
        other_active_keys=set(),
    )
    assert out["fetch_untrusted"] is True
    assert out["pruned"] == 0
    assert pruned_calls == []
    assert "missing_since" not in out["members"]["tmdb:1@radarr"]
    assert out["members"]["tmdb:2@radarr"]["missing_since"] == old


def test_tmdb_collection_sets_expand_and_validate():
    from services.collections import collection_sets as sets_mod
    from services.collections.engine import _round_robin_unique_missing

    charts = sets_mod.validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["upcoming", "trending_day", "top_rated"],
            "title_pattern": "{value}",
            "limit": 15,
        },
        section_type="movie",
    )
    expanded = sets_mod.expand_collection_set(charts, "movie")
    assert [c["value_id"] for c in expanded] == ["trending_day", "top_rated", "upcoming"]
    assert expanded[0]["definition"]["sources"][0]["type"] == "tmdb_trending"
    assert expanded[1]["definition"]["sources"][0]["type"] == "tmdb_top_rated"
    assert expanded[2]["definition"]["sources"][0]["type"] == "tmdb_upcoming"

    studios = sets_mod.validate_collection_set_block(
        {
            "category": "tmdb_studio",
            "selection_mode": "include",
            "values": ["41077:A24", "3:Pixar"],
            "title_pattern": "{value}",
            "limit": 20,
        },
        section_type="movie",
    )
    s_expanded = sets_mod.expand_collection_set(studios, "movie")
    assert len(s_expanded) == 2
    assert s_expanded[0]["definition"]["sources"][0]["company_ids"] == [41077]

    # Auto Add allowed on TMDB sets, forced off on catalog sets.
    out_tmdb = validate_definition(
        {
            "mode": "collection_set",
            "collection_set": charts,
            "auto_add": {
                "enabled": True,
                "targets": [{"arr_instance_key": "radarr", "quality_profile_id": 1, "root_folder_path": "/m"}],
            },
        },
        section_type="movie",
    )
    assert out_tmdb["auto_add"]["enabled"] is True

    out_cat = validate_definition(
        {
            "mode": "collection_set",
            "collection_set": {"category": "genre", "selection_mode": "all", "title_pattern": "Genre · {value}"},
            "auto_add": {
                "enabled": True,
                "targets": [{"arr_instance_key": "radarr", "quality_profile_id": 1, "root_folder_path": "/m"}],
            },
        },
        section_type="movie",
    )
    assert out_cat["auto_add"]["enabled"] is False

    # Round-robin deduplication across children.
    deduped = _round_robin_unique_missing(
        [
            [{"tmdb_id": 1, "title": "A1"}, {"tmdb_id": 2, "title": "A2"}],
            [{"tmdb_id": 2, "title": "A2 dup"}, {"tmdb_id": 3, "title": "B2"}],
        ],
        "movie",
    )
    assert [m["tmdb_id"] for m in deduped] == [1, 2, 3]


def test_tmdb_collection_sets_region_and_language_routing(monkeypatch):
    from core.config import settings
    from services.collections import collection_sets as sets_mod

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)

    charts = sets_mod.validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["trending_day", "trending_week", "popular", "top_rated", "upcoming"],
            "title_pattern": "{value}",
            "limit": 20,
            "region": "us",
            "original_language": "EN",
            "upcoming_days": 14,
            "upcoming_release_type": "digital",
        },
        section_type="movie",
    )
    assert charts["region"] == "US"
    assert charts["original_language"] == "en"
    assert charts["upcoming_days"] == 14
    # Movie release type is always derived from global PREFERRED_MOVIE_DATE_TYPE.
    assert charts["upcoming_release_type"] is None
    expanded = {c["value_id"]: c["definition"]["sources"][0] for c in sets_mod.expand_collection_set(charts, "movie")}

    # Trending stays global (no region or original_language).
    assert expanded["trending_day"]["type"] == "tmdb_trending"
    assert "region" not in expanded["trending_day"]
    assert expanded["trending_week"]["type"] == "tmdb_trending"
    assert "original_language" not in expanded["trending_week"]

    # Popular and Top Rated route through Discover with region + original_language.
    assert expanded["popular"]["type"] == "tmdb_discover"
    assert expanded["popular"]["region"] == "US"
    assert expanded["popular"]["original_language"] == "en"

    assert expanded["top_rated"]["type"] == "tmdb_discover"
    assert expanded["top_rated"]["sort_by"] == "vote_average.desc"
    assert expanded["top_rated"]["min_vote_count"] == 200
    assert expanded["top_rated"]["region"] == "US"

    # Upcoming routes through tmdb_upcoming with narrowed days and no movie release_type.
    assert expanded["upcoming"]["type"] == "tmdb_upcoming"
    assert expanded["upcoming"]["region"] == "US"
    assert expanded["upcoming"]["original_language"] == "en"
    assert expanded["upcoming"]["days"] == 14
    assert "release_type" not in expanded["upcoming"]

    # TV upcoming passes through tmdb_upcoming with original_language + days + release_type.
    tv_charts = sets_mod.validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["upcoming"],
            "title_pattern": "{value}",
            "limit": 20,
            "original_language": "en",
            "upcoming_days": 14,
            "upcoming_release_type": "premiered",
        },
        section_type="show",
    )
    tv_expanded = {c["value_id"]: c["definition"]["sources"][0] for c in sets_mod.expand_collection_set(tv_charts, "show")}
    assert tv_expanded["upcoming"]["type"] == "tmdb_upcoming"
    assert tv_expanded["upcoming"]["original_language"] == "en"
    assert tv_expanded["upcoming"]["days"] == 14
    assert tv_expanded["upcoming"]["release_type"] == "premiered"


def test_tmdb_fetch_upcoming_uses_discover_and_lookahead(monkeypatch):
    from datetime import date, timedelta
    from core.config import settings
    from services import tmdb_client

    calls = []

    def fake_fetch_paged(path, params, media_type, limit, *, min_date=None):
        calls.append((path, dict(params), media_type, limit, min_date))
        return []

    monkeypatch.setattr(tmdb_client, "_fetch_paged", fake_fetch_paged)
    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)
    monkeypatch.setattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "inCinemas")

    today = date.today()
    tomorrow = (today + timedelta(days=1)).isoformat()
    end_30 = (today + timedelta(days=30)).isoformat()

    # Global theatrical movie defaults to CALENDAR_LOOKAHEAD_DAYS (30d), region=US, type 2|3, min_date=tomorrow.
    tmdb_client.fetch_upcoming("movie", limit=20)
    path, params, mt, lim, min_d = calls[-1]
    assert path == "/discover/movie"
    assert params["region"] == "US"
    assert params["release_date.gte"] == tomorrow
    assert params["release_date.lte"] == end_30
    assert params["with_release_type"] == "2|3"
    assert min_d == tomorrow

    # Digital movie follows global PREFERRED_MOVIE_DATE_TYPE=digitalRelease and clamps days=60 to global 30d.
    monkeypatch.setattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "digitalRelease")
    tmdb_client.fetch_upcoming("movie", limit=20, region="GB", original_language="en", days=60, release_type="theater")
    path, params, mt, lim, min_d = calls[-1]
    assert path == "/discover/movie"
    assert params["region"] == "GB"
    assert params["with_original_language"] == "en"
    assert params["release_date.gte"] == tomorrow
    assert params["release_date.lte"] == end_30
    assert params["with_release_type"] == "4"
    assert params["primary_release_date.gte"] == (today - timedelta(days=365)).isoformat()
    assert min_d == tomorrow

    # TV airing episodes uses /discover/tv + air_date (clamped to global 30d).
    tmdb_client.fetch_upcoming("tv", limit=20, days=14, release_type="air_date")
    path, params, mt, lim, min_d = calls[-1]
    assert path == "/discover/tv"
    assert params["air_date.gte"] == today.isoformat()
    assert params["air_date.lte"] == (today + timedelta(days=14)).isoformat()

    # TV series premiere uses /discover/tv + first_air_date.
    tmdb_client.fetch_upcoming("tv", limit=20, days=30, release_type="premiered")
    path, params, mt, lim, min_d = calls[-1]
    assert path == "/discover/tv"
    assert params["first_air_date.gte"] == tomorrow
    assert params["first_air_date.lte"] == end_30


def test_tmdb_collection_set_preview_counts_would_add_when_auto_add_active(monkeypatch):
    from services.collections import engine

    monkeypatch.setattr(
        engine,
        "_evaluate",
        lambda definition, section_id, section_type, resolve=False: {
            "rows": [],
            "selected": 0,
            "matched_in_catalog": 0,
            "after_filters": 0,
            "file_state": {},
        },
    )
    monkeypatch.setattr(engine.plex_collections, "membership_mask", lambda sid, stype, kg: [])

    fake_missing = {
        "tmdb_trending": [
            {"tmdb_id": 101, "title": "Shared Hit"},
            {"tmdb_id": 102, "title": "Trending Only"},
        ],
        "tmdb_popular": [
            {"tmdb_id": 101, "title": "Shared Hit"},
            {"tmdb_id": 103, "title": "Popular Only"},
        ],
    }

    def fake_cut_and_missing(child_def, section_type):
        src_type = child_def["sources"][0]["type"]
        items = fake_missing.get(src_type, [])
        return [f"tmdb:{m['tmdb_id']}" for m in items], items

    monkeypatch.setattr(engine, "_child_tmdb_cut_and_missing", fake_cut_and_missing)

    # Definition has no auto_add block (matching /api/collections/preview which strips it).
    definition = {
        "mode": "collection_set",
        "collection_set": {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["trending_week", "popular"],
            "title_pattern": "{value}",
            "limit": 20,
            "min_items": 1,
        },
        "sources": [{"type": "catalog"}],
    }

    off_res = engine.preview_definition(definition, 1, "movie", auto_add_active=False)
    assert off_res["missing_from_arr_count"] == 3
    assert off_res["would_add_total"] == 0
    assert [c["would_add"] for c in off_res["set_collections"]] == [0, 0]

    on_res = engine.preview_definition(definition, 1, "movie", auto_add_active=True)
    assert on_res["missing_from_arr_count"] == 3
    assert on_res["would_add_total"] == 3
    assert [c["would_add"] for c in on_res["set_collections"]] == [2, 2]


def test_never_prune_uses_auto_add_source_and_preserves_manual_never(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from services.source_of_truth import placeholder_policy
    from services.source_of_truth.tag_placeholder_policy import _entity_needs_tag_policy_apply

    materialized = []
    monkeypatch.setattr(
        auto_add,
        "_materialize_policy_change",
        lambda section_type, row_id, policy: materialized.append((section_type, row_id, policy)),
    )

    row = SimpleNamespace(
        id=42,
        radarrid=99,
        instance_key="radarr",
        radarr_monitored=False,
        has_file=False,
        block_placeholder=False,
        force_placeholder=False,
        force_placeholder_despite_sibling=False,
        placeholder_policy_source=None,
        radarr_payload_raw={"tags": [7]},
    )

    class _FakeSession:
        def add(self, obj):
            pass

        def commit(self):
            pass

    @contextmanager
    def _scope():
        yield _FakeSession()

    monkeypatch.setattr(auto_add, "_find_row", lambda *a, **k: row)

    ok, action = auto_add._prune_one(
        section_type="movie",
        instance_key="radarr",
        url="http://radarr",
        api_key="k",
        tag_id=7,
        entry={"tmdb_id": 100},
        prune_mode="never",
        placeholder_policy=placeholder_policy,
        arr_api=SimpleNamespace(),
        Movie=object,
        Series=object,
        session_scope=_scope,
    )
    assert (ok, action) == (True, "never")
    assert row.block_placeholder is True
    assert row.placeholder_policy_source == "auto_add"
    assert materialized == [("movie", 42, "never")]

    # Tag policy sync must NOT unwind source="auto_add" when Arr has no policy tags,
    # while an explicit Arr Never tag still takes precedence.
    assert _entity_needs_tag_policy_apply(row, "auto") is False
    assert _entity_needs_tag_policy_apply(row, "never") is True

    # If the user manually set Never, Auto Add prune must skip rather than overwriting source.
    manual_row = SimpleNamespace(
        id=43,
        radarrid=100,
        instance_key="radarr",
        radarr_monitored=False,
        has_file=False,
        block_placeholder=True,
        force_placeholder=False,
        force_placeholder_despite_sibling=False,
        placeholder_policy_source="manual",
        radarr_payload_raw={"tags": [7]},
    )
    monkeypatch.setattr(auto_add, "_find_row", lambda *a, **k: manual_row)
    ok2, action2 = auto_add._prune_one(
        section_type="movie",
        instance_key="radarr",
        url="http://radarr",
        api_key="k",
        tag_id=7,
        entry={"tmdb_id": 101},
        prune_mode="never",
        placeholder_policy=placeholder_policy,
        arr_api=SimpleNamespace(),
        Movie=object,
        Series=object,
        session_scope=_scope,
    )
    assert (ok2, action2) == (False, "skipped")
    assert manual_row.placeholder_policy_source == "manual"


def test_restore_pruned_members_on_reentry_only_restores_auto_add_source(monkeypatch):
    from contextlib import contextmanager
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from services.source_of_truth import placeholder_policy

    materialized = []
    monkeypatch.setattr(
        auto_add,
        "_materialize_policy_change",
        lambda section_type, row_id, policy: materialized.append((section_type, row_id, policy)),
    )

    pruned_returning = SimpleNamespace(
        id=10,
        radarrid=501,
        instance_key="radarr",
        tmdbid=555,
        imdbid="tt0000555",
        title="Returning Hit",
        is_deleted=False,
        block_placeholder=True,
        force_placeholder=False,
        force_placeholder_despite_sibling=False,
        placeholder_policy_source="auto_add",
        radarr_payload_raw={"tags": [7]},
    )
    pruned_still_off = SimpleNamespace(
        id=11,
        radarrid=502,
        instance_key="radarr",
        tmdbid=666,
        imdbid=None,
        title="Still Off Cut",
        is_deleted=False,
        block_placeholder=True,
        force_placeholder=False,
        force_placeholder_despite_sibling=False,
        placeholder_policy_source="auto_add",
        radarr_payload_raw={"tags": [7]},
    )

    class _FakeCol:
        def in_(self, values):
            return ("in", values)

        def is_(self, val):
            return ("is", val)

        def __eq__(self, other):
            return ("eq", other)

    class _FakeMovieModel:
        instance_key = _FakeCol()
        is_deleted = _FakeCol()
        block_placeholder = _FakeCol()
        placeholder_policy_source = _FakeCol()

    class _FakeQuery:
        def filter(self, *args):
            return self

        def all(self):
            return [pruned_returning, pruned_still_off]

    class _FakeSession:
        committed = False

        def query(self, model):
            return _FakeQuery()

        def add(self, obj):
            pass

        def commit(self):
            self.committed = True

    fake_session = _FakeSession()

    @contextmanager
    def _scope():
        yield fake_session

    members = {}
    restored = auto_add._restore_pruned_members(
        section_type="movie",
        cut_set={"tmdb:555"},
        dest_by_key={"radarr": {"arr_instance_key": "radarr", "url": "http://radarr", "api_key": "k", "tag_id": 7}},
        members=members,
        now=datetime.now(timezone.utc),
        placeholder_policy=placeholder_policy,
        arr_api=SimpleNamespace(),
        Movie=_FakeMovieModel,
        Series=object,
        session_scope=_scope,
    )

    assert restored == 1
    assert fake_session.committed is True
    assert pruned_returning.block_placeholder is False
    assert pruned_returning.placeholder_policy_source is None
    assert "tmdb:555@radarr" in members
    assert materialized == [("movie", 10, "auto")]
    # Still off cut remains Never.
    assert pruned_still_off.block_placeholder is True
    assert pruned_still_off.placeholder_policy_source == "auto_add"


def test_effective_upcoming_days_follows_global_authority(monkeypatch):
    from core.config import settings
    from services import tmdb_client

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)
    assert tmdb_client.effective_upcoming_days(None) == 30
    assert tmdb_client.effective_upcoming_days(14) == 14
    assert tmdb_client.effective_upcoming_days(60) == 30

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", -1)
    assert tmdb_client.effective_upcoming_days(None) == 365
    assert tmdb_client.effective_upcoming_days(90) == 90

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 0)
    assert tmdb_client.effective_upcoming_days(None) == 0
    assert tmdb_client.effective_upcoming_days(14) == 0


def test_upcoming_validation_clamps_days_and_drops_movie_release_type(monkeypatch):
    from core.config import settings
    from services.collections.collection_sets import validate_collection_set_block

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)

    # Collection Set (movie): narrowing preserved, >= global normalized to None, release_type dropped.
    narrowed = validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["upcoming"],
            "upcoming_days": 14,
            "upcoming_release_type": "digital",
        },
        section_type="movie",
    )
    assert narrowed["upcoming_days"] == 14
    assert narrowed["upcoming_release_type"] is None

    widened = validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["upcoming"],
            "upcoming_days": 60,
            "upcoming_release_type": "all",
        },
        section_type="movie",
    )
    assert widened["upcoming_days"] is None
    assert widened["upcoming_release_type"] is None

    # Collection Set (show): TV keeps air_date / premiered.
    tv_cfg = validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["upcoming"],
            "upcoming_days": 10,
            "upcoming_release_type": "premiered",
        },
        section_type="show",
    )
    assert tv_cfg["upcoming_days"] == 10
    assert tv_cfg["upcoming_release_type"] == "premiered"

    # Single recipe (movie): days >= global dropped, release_type dropped.
    norm_movie = validate_definition(
        {
            "sources": [{"type": "tmdb", "subtype": "upcoming", "days": 90, "release_type": "digital"}],
            "filters": [],
        },
        section_type="movie",
    )
    assert "days" not in norm_movie["sources"][0]
    assert "release_type" not in norm_movie["sources"][0]

    # Single recipe (show): keeps narrowed days and premiered.
    norm_tv = validate_definition(
        {
            "sources": [{"type": "tmdb", "subtype": "upcoming", "days": 7, "release_type": "premiered"}],
            "filters": [],
        },
        section_type="show",
    )
    assert norm_tv["sources"][0]["days"] == 7
    assert norm_tv["sources"][0]["release_type"] == "premiered"


def test_fetch_upcoming_movie_derives_type_and_filters_already_released(monkeypatch):
    from datetime import date, timedelta
    from core.config import settings
    from services import tmdb_client

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)
    monkeypatch.setattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "digitalRelease")
    tmdb_client.clear_cache()

    captured = {}

    def _fake_request(path, params):
        captured["path"] = path
        captured["params"] = dict(params)
        today = date.today()
        return {
            "total_pages": 1,
            "results": [
                {
                    "id": 101,
                    "title": "Already Released SVOD",
                    "release_date": (today - timedelta(days=30)).isoformat(),
                    "popularity": 200.0,
                },
                {
                    "id": 102,
                    "title": "True Upcoming Digital",
                    "release_date": (today + timedelta(days=10)).isoformat(),
                    "popularity": 50.0,
                },
            ],
        }

    monkeypatch.setattr(tmdb_client, "_request", _fake_request)
    items = tmdb_client.fetch_upcoming("movie", limit=20, region=None, days=60, release_type="theater")

    assert captured["path"] == "/discover/movie"
    assert captured["params"]["with_release_type"] == "4"
    assert captured["params"]["region"] == "US"
    # Even though days=60 was passed, clamped to global 30.
    assert captured["params"]["release_date.lte"] == (date.today() + timedelta(days=30)).isoformat()
    # Already-released second-window SVOD title is filtered out.
    assert [m["tmdb_id"] for m in items] == [102]

    # Global 0 returns empty without calling TMDB.
    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 0)
    called = []
    monkeypatch.setattr(tmdb_client, "_request", lambda *a, **kw: called.append(a))
    assert tmdb_client.fetch_upcoming("movie", limit=20) == []
    assert called == []


def test_auto_add_paused_preserves_members_and_active_cut():
    prev = {
        "auto_add": {
            "members": {"tmdb:100@radarr": {"tmdb_id": 100, "since": "2026-12-01T00:00:00+00:00"}},
            "active_cut": ["tmdb:100"],
            "cut_count": 10,
            "tag": "placeholdarr-auto-add",
        }
    }
    res = auto_add.run_job(
        recipe_id=5,
        definition={
            "auto_add": {
                "enabled": True,
                "targets": [{"arr_instance_key": "radarr", "quality_profile_id": 1, "root_folder_path": "/movies"}],
            }
        },
        section_type="movie",
        missing_items=[],
        cut_keys=[],
        previous_summary=prev,
        paused=True,
    )
    assert res["skipped"] == "paused"
    assert "tmdb:100@radarr" in res["members"]
    assert res["active_cut"] == ["tmdb:100"]
    assert res["cut_count"] == 10


def test_ignore_lookahead_relaxes_upcoming_days_and_global_zero(monkeypatch):
    from core.config import settings
    from services import tmdb_client
    from services.collections.collection_sets import validate_collection_set_block
    from services.collections.engine import validate_definition

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)
    assert tmdb_client.effective_upcoming_days(180, ignore_lookahead=False) == 30
    assert tmdb_client.effective_upcoming_days(180, ignore_lookahead=True) == 180

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 0)
    assert tmdb_client.effective_upcoming_days(None, ignore_lookahead=False) == 0
    assert tmdb_client.effective_upcoming_days(None, ignore_lookahead=True) == 30
    assert tmdb_client.effective_upcoming_days(90, ignore_lookahead=True) == 90

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)
    set_cfg = validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["upcoming"],
            "upcoming_days": 180,
        },
        section_type="movie",
        ignore_lookahead=True,
    )
    assert set_cfg["upcoming_days"] == 180

    norm_single = validate_definition(
        {
            "sources": [{"type": "tmdb", "subtype": "upcoming", "days": 120}],
            "filters": [],
            "limit": 10,
            "sort": "popularity",
            "ignore_lookahead": True,
        },
        section_type="movie",
    )
    assert norm_single["ignore_lookahead"] is True
    assert norm_single["sources"][0]["days"] == 120


def test_determination_lookahead_exempt_bypasses_only_lookahead_and_respects_never(monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from services.source_of_truth.determiner import (
        _compute_determination,
        _resolve_movie_determination,
    )

    today = date(2026, 12, 18)

    # Without exemption, missing preferred date (e.g. digital_release_date=None) is not_needed.
    assert (
        _compute_determination(
            has_placeholder=False,
            has_file=False,
            is_deleted=False,
            target_date=None,
            release_status="announced",
            lookahead_days=30,
            placeholders_enabled=True,
            now_date=today,
            lookahead_exempt=False,
        )
        == "not_needed"
    )
    # With lookahead_exempt=True, missing preferred date -> needs_placeholder!
    assert (
        _compute_determination(
            has_placeholder=False,
            has_file=False,
            is_deleted=False,
            target_date=None,
            release_status="announced",
            lookahead_days=30,
            placeholders_enabled=True,
            now_date=today,
            lookahead_exempt=True,
        )
        == "needs_placeholder"
    )
    # Even when Coming Soon global lookahead is off (0), lookahead_exempt=True creates placeholder.
    assert (
        _compute_determination(
            has_placeholder=False,
            has_file=False,
            is_deleted=False,
            target_date=date(2027, 6, 1),
            release_status="announced",
            lookahead_days=0,
            placeholders_enabled=False,
            now_date=today,
            lookahead_exempt=True,
        )
        == "needs_placeholder"
    )

    # Full movie resolver: Never (block_placeholder=True) STILL wins over lookahead_exempt=True.
    monkeypatch.setattr("services.source_of_truth.determiner._movie_placeholder_path_drifts", lambda *a, **k: False)
    monkeypatch.setattr(
        "services.source_of_truth.determiner._apply_monitored_placeholder_suppression",
        lambda session, *, base, entity, **kw: "not_needed" if not getattr(entity, "monitored", True) else base,
    )
    monkeypatch.setattr("services.source_of_truth.determiner.sibling_movie_has_file", lambda *a, **k: False)

    hot_movie = SimpleNamespace(
        id=1,
        has_placeholder=False,
        has_file=False,
        is_deleted=False,
        block_placeholder=False,
        force_placeholder=False,
        monitored=True,
        radarr_release_status="announced",
        theater_release_date=date(2026, 12, 25),
        digital_release_date=None,
        physical_release_date=None,
    )
    from core.config import settings

    monkeypatch.setattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "digitalRelease")

    assert (
        _resolve_movie_determination(
            None,
            hot_movie,
            placeholders_enabled=True,
            lookahead_days=30,
            now_date=today,
            lookahead_exempt=False,
        )[0]
        == "not_needed"
    )
    assert (
        _resolve_movie_determination(
            None,
            hot_movie,
            placeholders_enabled=True,
            lookahead_days=30,
            now_date=today,
            lookahead_exempt=True,
        )[0]
        == "needs_placeholder"
    )

    # Never policy wins even when lookahead_exempt=True.
    hot_movie.block_placeholder = True
    assert (
        _resolve_movie_determination(
            None,
            hot_movie,
            placeholders_enabled=True,
            lookahead_days=30,
            now_date=today,
            lookahead_exempt=True,
        )[0]
        == "not_needed"
    )

    # Monitored suppression wins even when lookahead_exempt=True.
    hot_movie.block_placeholder = False
    hot_movie.monitored = False
    assert (
        _resolve_movie_determination(
            None,
            hot_movie,
            placeholders_enabled=True,
            lookahead_days=30,
            now_date=today,
            lookahead_exempt=True,
        )[0]
        == "not_needed"
    )


def test_explain_calendar_guard_reports_collection_lookahead_bypass():
    from datetime import date
    from services.source_of_truth.determination_explain import _calendar_guard_result

    outcome, step = _calendar_guard_result(
        has_placeholder=False,
        has_file=False,
        is_deleted=False,
        target_date=None,
        release_status="announced",
        lookahead_days=30,
        placeholders_enabled=True,
        now_date=date(2026, 12, 18),
        date_label="Digital release date",
        lookahead_exempt=True,
        exempt_recipes=["Popular Movies", "Trending This Week"],
    )
    assert outcome is None
    assert step["status"] == "pass"
    assert step["reason_code"] == "lookahead_bypassed_by_collection"
    assert "Popular Movies" in step["detail"]
    assert "Trending This Week" in step["detail"]


def test_calendar_fallback_display_date_for_exempt_movies(monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from core.config import settings
    from services.source_of_truth.calendar_phase import _fallback_movie_display_release_date

    monkeypatch.setattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "digitalRelease")
    m = SimpleNamespace(
        digital_release_date=None,
        physical_release_date=None,
        theater_release_date=date(2026, 12, 25),
    )
    d, rtype, is_pref = _fallback_movie_display_release_date(m, now_date=date(2026, 12, 20))
    assert d == date(2026, 12, 25)
    assert rtype == "inCinemas"
    assert is_pref is False

    # Theatrical date already passed and no digital date yet: do not use the past date
    # (that flipped pinned titles to Request); report "unknown" so the TBA label shows.
    d_past, rtype_past, pref_past = _fallback_movie_display_release_date(m, now_date=date(2026, 12, 26))
    assert d_past is None
    assert rtype_past == "digitalRelease"
    assert pref_past is True

    # No dates at all -> (None, "digitalRelease", True) without fabricating a date.
    m_empty = SimpleNamespace(
        digital_release_date=None,
        physical_release_date=None,
        theater_release_date=None,
    )
    d2, rtype2, _ = _fallback_movie_display_release_date(m_empty)
    assert d2 is None
    assert rtype2 == "digitalRelease"


def test_sync_recipe_memberships_active_grace_expiry_and_clear():
    from datetime import datetime, timedelta, timezone
    from services.collections.membership import sync_recipe_memberships
    from services.postgres.models import CollectionMembership

    class _FakeQuery:
        def __init__(self, rows):
            self._rows = rows

        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return list(self._rows)

    class _FakeSession:
        def __init__(self):
            self.rows: list[CollectionMembership] = []

        def query(self, model):
            return _FakeQuery(self.rows)

        def add(self, obj):
            if obj not in self.rows:
                self.rows.append(obj)

        def delete(self, obj):
            if obj in self.rows:
                self.rows.remove(obj)

    sess = _FakeSession()
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

    # First sync: 2 active titles.
    r1 = sync_recipe_memberships(
        sess,
        recipe_id=7,
        media_type="movie",
        active_identities=[{"tmdb_id": 100}, {"tmdb_id": 200}],
        prune_days=7,
        ignore_lookahead=True,
        now=t0,
    )
    assert r1 == {"active": 2, "grace": 0, "removed": 0}
    assert len(sess.rows) == 2

    # Second sync: 200 leaves the cut -> enters 7-day grace window.
    t1 = t0 + timedelta(days=1)
    r2 = sync_recipe_memberships(
        sess,
        recipe_id=7,
        media_type="movie",
        active_identities=[{"tmdb_id": 100}],
        prune_days=7,
        ignore_lookahead=True,
        now=t1,
    )
    assert r2 == {"active": 1, "grace": 1, "removed": 0}
    row_200 = [r for r in sess.rows if r.tmdb_id == 200][0]
    assert row_200.in_active_cut is False
    assert row_200.grace_until == t1 + timedelta(days=7)

    # Truncated fetch (hold_grace=True) does NOT expire grace even after 10 days.
    t2 = t1 + timedelta(days=10)
    r3 = sync_recipe_memberships(
        sess,
        recipe_id=7,
        media_type="movie",
        active_identities=[{"tmdb_id": 100}],
        prune_days=7,
        ignore_lookahead=True,
        hold_grace=True,
        now=t2,
    )
    assert r3 == {"active": 1, "grace": 1, "removed": 0}

    # Normal sync after grace expired deletes 200.
    r4 = sync_recipe_memberships(
        sess,
        recipe_id=7,
        media_type="movie",
        active_identities=[{"tmdb_id": 100}],
        prune_days=7,
        ignore_lookahead=True,
        hold_grace=False,
        now=t2,
    )
    assert r4 == {"active": 1, "grace": 0, "removed": 1}
    assert [r.tmdb_id for r in sess.rows] == [100]

    # Disabling ignore_lookahead clears all rows.
    r5 = sync_recipe_memberships(
        sess,
        recipe_id=7,
        media_type="movie",
        active_identities=[{"tmdb_id": 100}],
        prune_days=7,
        ignore_lookahead=False,
        now=t2,
    )
    assert r5 == {"active": 0, "grace": 0, "removed": 1}
    assert sess.rows == []


def test_preview_classifier_distinguishes_honest_states(monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from core.config import settings
    from services.collections.membership import (
        LookaheadExemptSets,
        classify_catalog_rows_for_preview,
    )

    monkeypatch.setattr(settings, "CALENDAR_LOOKAHEAD_DAYS", 30)
    monkeypatch.setattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "digitalRelease")
    monkeypatch.setattr("services.source_of_truth.determiner._movie_placeholder_path_drifts", lambda *a, **k: False)
    monkeypatch.setattr(
        "services.source_of_truth.determiner._apply_monitored_placeholder_suppression",
        lambda session, *, base, entity, **kw: "not_needed" if not getattr(entity, "monitored", True) else base,
    )
    monkeypatch.setattr("services.source_of_truth.determiner.sibling_movie_has_file", lambda *a, **k: False)

    today = date(2026, 12, 18)
    m_lib = SimpleNamespace(
        id=1, tmdbid=1, imdbid=None, has_file=True, has_placeholder=False, block_placeholder=False,
        force_placeholder=False, monitored=True, is_deleted=False, radarr_release_status="released",
        digital_release_date=None, physical_release_date=None, theater_release_date=None,
    )
    m_plex = SimpleNamespace(
        id=2, tmdbid=2, imdbid=None, has_file=False, has_placeholder=True, block_placeholder=False,
        force_placeholder=False, monitored=True, is_deleted=False, radarr_release_status="announced",
        digital_release_date=None, physical_release_date=None, theater_release_date=None,
    )
    m_outside = SimpleNamespace(
        id=3, tmdbid=3, imdbid=None, has_file=False, has_placeholder=False, block_placeholder=False,
        force_placeholder=False, monitored=True, is_deleted=False, radarr_release_status="announced",
        digital_release_date=None, physical_release_date=None, theater_release_date=date(2026, 12, 25),
    )
    m_never = SimpleNamespace(
        id=4, tmdbid=4, imdbid=None, has_file=False, has_placeholder=False, block_placeholder=True,
        force_placeholder=False, monitored=True, is_deleted=False, radarr_release_status="announced",
        digital_release_date=None, physical_release_date=None, theater_release_date=None,
    )
    m_suppressed = SimpleNamespace(
        id=5, tmdbid=5, imdbid=None, has_file=False, has_placeholder=False, block_placeholder=False,
        force_placeholder=False, monitored=False, is_deleted=False, radarr_release_status="announced",
        digital_release_date=None, physical_release_date=None, theater_release_date=None,
    )

    # Exercises real load_lookahead_exempt_sets(None, extra_recipe=...) end-to-end.
    off = classify_catalog_rows_for_preview(
        None, "movie", [m_lib, m_plex, m_outside, m_never, m_suppressed], ignore_lookahead=False, now_date=today
    )
    assert off == {
        "tmdb:1": "in_library",
        "tmdb:2": "in_plex",
        "tmdb:3": "outside_lookahead",
        "tmdb:4": "never",
        "tmdb:5": "suppressed",
    }

    # With ignore_lookahead=True: m_outside flips to queued; Never and monitored stay never/suppressed!
    on = classify_catalog_rows_for_preview(
        None, "movie", [m_lib, m_plex, m_outside, m_never, m_suppressed], ignore_lookahead=True, now_date=today
    )
    assert on == {
        "tmdb:1": "in_library",
        "tmdb:2": "in_plex",
        "tmdb:3": "queued",
        "tmdb:4": "never",
        "tmdb:5": "suppressed",
    }


def test_materialize_exempt_cut_titles_uses_valid_determiner_and_materializer_signatures(monkeypatch):
    import inspect
    from contextlib import contextmanager
    from services.collections import membership
    from services.source_of_truth import determiner, materializer

    det_sig = inspect.signature(determiner.run_determination_for_entities)
    mat_sig = inspect.signature(materializer.run_materialization_for_entities)
    det_calls = []
    mat_calls = []
    cache_clears = []

    class _FakeQuery:
        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return [(101, 1003596), (202, 1170608)]

    class _FakeSession:
        def query(self, *args, **kwargs):
            return _FakeQuery()

    @contextmanager
    def _fake_scope():
        yield _FakeSession()

    def _fake_det(*args, **kwargs):
        det_sig.bind(*args, **kwargs)
        det_calls.append(kwargs)
        return {}

    def _fake_mat(*args, **kwargs):
        mat_sig.bind(*args, **kwargs)
        mat_calls.append(kwargs)
        return {"created": 2}

    monkeypatch.setattr("services.postgres.db.session_scope", _fake_scope)
    monkeypatch.setattr(determiner, "run_determination_for_entities", _fake_det)
    monkeypatch.setattr(materializer, "run_materialization_for_entities", _fake_mat)
    monkeypatch.setattr(
        "services.media_servers.plex_collections.clear_plex_section_list_cache",
        lambda: cache_clears.append("plex_lookup"),
    )
    monkeypatch.setattr(
        "services.media_servers.plex_collections.clear_section_index_cache",
        lambda: cache_clears.append("plex_collections"),
    )

    out = membership.materialize_exempt_cut_titles(
        section_type="movie",
        active_identities=[{"tmdb_id": 1003596}, {"tmdb_id": 1170608}],
        recipe_name="test TMDB set",
    )
    assert out["movies"] == 2
    assert out["episodes"] == 0
    assert out["created"] == 2
    assert out["expected_provider_key_groups"] == [["tmdb:1003596"], ["tmdb:1170608"]]
    assert isinstance(out["since_epoch"], int) and out["since_epoch"] > 0
    assert det_calls == [{"movie_ids": [101, 202], "episode_ids": None}]
    assert mat_calls == [
        {
            "movie_ids": [101, 202],
            "episode_ids": None,
            "observation_source": "collection_lookahead_exempt",
            "log_subject": "Collection test TMDB set",
        }
    ]
    assert cache_clears == ["plex_lookup", "plex_collections"]


def test_find_provider_keys_added_since_parses_movie_and_tv_guids(monkeypatch):
    import xml.etree.ElementTree as ET
    from services.media_servers import plex_collections

    queries = []

    class _FakePlex:
        def query(self, path):
            queries.append(path)
            if "type=1" in path:
                return ET.fromstring(
                    """<MediaContainer>
                        <Video ratingKey="480506" title="Avengers">
                            <Guid id="tmdb://1003596"/>
                            <Guid id="imdb://tt21357150"/>
                        </Video>
                        <Video ratingKey="480507" title="Fallback">
                            <Media><Part file="/movies/Dune {tmdb-1170608}/Dune.mp4"/></Media>
                        </Video>
                    </MediaContainer>"""
                )
            return ET.fromstring(
                """<MediaContainer>
                    <Directory ratingKey="480481" title="Marshals">
                        <Guid id="tvdb://463433"/>
                        <Guid id="tmdb://290856"/>
                    </Directory>
                </MediaContainer>"""
            )

    monkeypatch.setattr(plex_collections, "get_plex_server", lambda: _FakePlex())

    movie_keys = plex_collections.find_provider_keys_added_since(12, "movie", 1797646500)
    assert movie_keys == {"tmdb:1003596", "tmdb:1170608"}
    assert queries[0] == "/library/sections/12/all?type=1&addedAt>=1797646500&includeGuids=1"

    tv_keys = plex_collections.find_provider_keys_added_since(6, "show", 1797646500)
    assert tv_keys == {"tvdb:463433", "tmdb:290856"}
    assert queries[1] == "/library/sections/6/all?type=2&addedAt>=1797646500&includeGuids=1"


def test_post_materialization_followup_loop_verifies_plex_and_syncs_once(monkeypatch):
    import threading
    from services.collections import engine
    from services.media_servers import plex_collections

    monkeypatch.setattr(engine, "_POST_MAT_INITIAL_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(engine, "_POST_MAT_POLL_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(engine, "_POST_MAT_MAX_WAIT_SECONDS", 0.5)

    # 1. Appears on 2nd poll -> runs follow-up sync once with recursion disabled.
    polls = iter([{"tmdb:1003596"}, {"tmdb:1003596", "tmdb:1170608"}])
    synced = []
    monkeypatch.setattr(
        plex_collections,
        "find_provider_keys_added_since",
        lambda sid, stype, since: next(polls, {"tmdb:1003596", "tmdb:1170608"}),
    )
    monkeypatch.setattr(
        engine,
        "run_recipe",
        lambda rid, *, allow_post_materialization_followup=True: synced.append(
            (rid, allow_post_materialization_followup)
        )
        or {"status": "ok"},
    )

    outcome = engine._run_post_materialization_followup_loop(
        16,
        section_ids=[12],
        section_type="movie",
        expected_provider_key_groups=[["tmdb:1003596"], ["tmdb:1170608"]],
        since_epoch=1797646500,
        recipe_name="test TMDB set",
        cancel_event=threading.Event(),
    )
    assert outcome == "synced"
    assert synced == [(16, False)]

    # 2. Cancelled waiter never calls run_recipe.
    synced.clear()
    cancelled = threading.Event()
    cancelled.set()
    outcome2 = engine._run_post_materialization_followup_loop(
        16,
        section_ids=[12],
        section_type="movie",
        expected_provider_key_groups=[["tmdb:1003596"]],
        since_epoch=1797646500,
        recipe_name="test TMDB set",
        cancel_event=cancelled,
    )
    assert outcome2 == "cancelled"
    assert synced == []

    # 3. Timeout with 0 items found does not call run_recipe.
    synced.clear()
    monkeypatch.setattr(engine, "_POST_MAT_MAX_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(
        plex_collections,
        "find_provider_keys_added_since",
        lambda sid, stype, since: set(),
    )
    outcome3 = engine._run_post_materialization_followup_loop(
        16,
        section_ids=[12],
        section_type="movie",
        expected_provider_key_groups=[["tmdb:1003596"]],
        since_epoch=1797646500,
        recipe_name="test TMDB set",
        cancel_event=threading.Event(),
    )
    assert outcome3 == "timeout"
    assert synced == []


def test_tv_preview_classifier_and_materializer_use_valid_orm_columns(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from services.collections import membership
    from services.source_of_truth import determiner, materializer

    # 1. TV classify_catalog_rows_for_preview: exercises Placeholder.has_placeholder (not is_active).
    class _FakePreviewQuery:
        def __init__(self, entities):
            self.entities = entities

        def filter(self, *args, **kwargs):
            return self

        def join(self, *args, **kwargs):
            return self

        def order_by(self, *args, **kwargs):
            return self

        def distinct(self):
            return self

        def all(self):
            names = [getattr(e, "__name__", getattr(e, "key", str(e))) for e in self.entities]
            if names == ["Season"]:
                return [SimpleNamespace(id=10, series_id=1, season_number=1)]
            if names == ["Episode"]:
                return [
                    SimpleNamespace(
                        id=100,
                        season_id=10,
                        episode_number=1,
                        has_file=False,
                        has_placeholder=False,
                        block_placeholder=False,
                        is_deleted=False,
                        air_date=None,
                    )
                ]
            if names == ["series_id"]:
                return [(1,)]
            return []

    class _FakePreviewSession:
        def query(self, *entities):
            return _FakePreviewQuery(entities)

    monkeypatch.setattr(
        membership,
        "load_lookahead_exempt_sets",
        lambda session, **kw: membership.LookaheadExemptSets(),
    )
    series_row = SimpleNamespace(
        id=1, tvdbid=463433, sonarr_tmdbid=290856, imdbid=None, block_placeholder=False
    )
    states = membership.classify_catalog_rows_for_preview(
        _FakePreviewSession(), "show", [series_row], ignore_lookahead=False
    )
    assert states["tvdb:463433"] == "in_plex"

    # 2. TV materialize_exempt_cut_titles: exercises Placeholder.has_placeholder + Season.series_id join.
    class _FakeMatQuery:
        def __init__(self, entities):
            self.entities = entities
            self.joined = False

        def join(self, *args, **kwargs):
            self.joined = True
            return self

        def filter(self, *args, **kwargs):
            return self

        def distinct(self):
            return self

        def all(self):
            keys = [getattr(e, "key", str(e)) for e in self.entities]
            if keys == ["id", "tvdbid", "sonarr_tmdbid"]:
                return [(1, 463433, 290856)]
            if keys == ["series_id"]:
                return []
            if keys == ["id", "series_id"]:
                assert self.joined is True
                return [(100, 1)]
            return []

    class _FakeMatSession:
        def query(self, *entities):
            return _FakeMatQuery(entities)

    @contextmanager
    def _fake_scope():
        yield _FakeMatSession()

    class _FakeExemptSets(membership.LookaheadExemptSets):
        def next_unaired_episode_ids_for_series(self, session, series_ids, *, now_date=None):
            return {100}

    monkeypatch.setattr("services.postgres.db.session_scope", _fake_scope)
    monkeypatch.setattr(membership, "load_lookahead_exempt_sets", lambda s: _FakeExemptSets())
    monkeypatch.setattr(determiner, "run_determination_for_entities", lambda **kw: {})
    monkeypatch.setattr(materializer, "run_materialization_for_entities", lambda **kw: {"created": 1})
    monkeypatch.setattr(
        "services.media_servers.plex_collections.invalidate_plex_collection_caches",
        lambda: None,
    )

    out = membership.materialize_exempt_cut_titles(
        section_type="show",
        active_identities=[{"tvdb_id": 463433, "tmdb_id": 290856}],
        recipe_name="TV Test",
    )
    assert out["episodes"] == 1
    assert out["created"] == 1
    assert out["expected_provider_key_groups"] == [["tvdb:463433", "tmdb:290856"]]


def test_tv_auto_add_policy_restore_uses_valid_db_session_scope(monkeypatch):
    from contextlib import contextmanager
    from services.source_of_truth import determiner, materializer

    det_calls = []
    mat_calls = []

    class _FakeQuery:
        def join(self, *args, **kwargs):
            return self

        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return [(501,), (502,)]

    class _FakeSession:
        def query(self, *args, **kwargs):
            return _FakeQuery()

    @contextmanager
    def _fake_scope():
        yield _FakeSession()

    monkeypatch.setattr("services.postgres.db.session_scope", _fake_scope)
    monkeypatch.setattr(
        determiner,
        "run_determination_for_entities",
        lambda **kw: det_calls.append(kw) or {},
    )
    monkeypatch.setattr(
        materializer,
        "run_materialization_for_entities",
        lambda **kw: mat_calls.append(kw) or {},
    )

    auto_add._materialize_policy_change(section_type="show", row_id=42, policy="auto")
    assert det_calls == [{"movie_ids": [], "episode_ids": [501, 502]}]
    assert mat_calls == [
        {
            "movie_ids": [],
            "episode_ids": [501, 502],
            "observation_source": "auto_add_restore_series:42",
        }
    ]

    # Also verify policy="never" calls real apply_series_gate_fast (not missing apply_series_placeholder_policy_fast).
    never_calls = []
    monkeypatch.setattr(
        "services.source_of_truth.placeholder_policy.apply_series_gate_fast",
        lambda sid, *, policy: never_calls.append((sid, policy)) or {},
    )
    auto_add._materialize_policy_change(section_type="show", row_id=42, policy="never")
    assert never_calls == [(42, "never")]


def test_post_materialization_followup_completes_when_placeholder_appears_in_any_target_library(monkeypatch):
    import threading
    from services.collections import engine
    from services.media_servers import plex_collections

    monkeypatch.setattr(engine, "_POST_MAT_INITIAL_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(engine, "_POST_MAT_POLL_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(engine, "_POST_MAT_MAX_WAIT_SECONDS", 0.5)

    poll_calls = []
    synced = []

    def _fake_added_since(sid, stype, since):
        poll_calls.append(sid)
        # Section 1 (real Movies) never gets placeholders; Section 12 (Placeholder Movies) has both.
        if sid == 12:
            return {"tmdb:1003596", "tmdb:1170608"}
        return set()

    monkeypatch.setattr(plex_collections, "find_provider_keys_added_since", _fake_added_since)
    monkeypatch.setattr(
        engine,
        "run_recipe",
        lambda rid, *, allow_post_materialization_followup=True: synced.append(
            (rid, allow_post_materialization_followup)
        )
        or {"status": "ok"},
    )

    outcome = engine._run_post_materialization_followup_loop(
        16,
        section_ids=[1, 12],
        section_type="movie",
        expected_provider_key_groups=[["tmdb:1003596"], ["tmdb:1170608"]],
        since_epoch=1797646500,
        recipe_name="Multi-lib Set",
        cancel_event=threading.Event(),
    )
    assert outcome == "synced"
    assert synced == [(16, False)]
    # Completed on the very first poll round (one call per section), not looping until timeout!
    assert poll_calls == [1, 12]


def test_other_recipes_active_state_flags_stale_and_never_run_siblings():
    from contextlib import contextmanager
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    now = datetime(2026, 12, 18, 22, 0, tzinfo=timezone.utc)
    enabled_aa = {"auto_add": {"enabled": True, "targets": [{"arr_instance_key": "radarr:main"}]}}
    rows = [
        SimpleNamespace(
            id=2,
            name="Fresh Sibling",
            definition=enabled_aa,
            active_window=None,
            last_run_at=now - timedelta(hours=6),
            last_run_summary={"auto_add": {"active_cut": ["tmdb:100"]}},
        ),
        SimpleNamespace(
            id=3,
            name="Stale Sibling",
            definition=enabled_aa,
            active_window=None,
            last_run_at=now - timedelta(days=10),
            last_run_summary={"auto_add": {"active_cut": ["tmdb:200"]}},
        ),
        SimpleNamespace(
            id=4,
            name="Never Run Sibling",
            definition=enabled_aa,
            active_window=None,
            last_run_at=None,
            last_run_summary=None,
        ),
        SimpleNamespace(
            id=5,
            name="Paused Sibling",
            definition=enabled_aa,
            active_window=None,
            last_run_at=None,
            last_run_summary={"auto_add": {"skipped": "paused"}},
        ),
    ]

    class _FakeQuery:
        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return rows

    class _FakeSession:
        def query(self, *args, **kwargs):
            return _FakeQuery()

    @contextmanager
    def _fake_scope():
        yield _FakeSession()

    active, stale = auto_add._other_recipes_active_state(
        _fake_scope,
        exclude_recipe_id=1,
        section_type="movie",
        now=now,
        stale_after=timedelta(days=7),
    )
    assert active == {"tmdb:100", "tmdb:200"}
    assert stale == ["Stale Sibling", "Never Run Sibling"]











# ---------------------------------------------------------------------------
# 0.14.2: prune guards must read the REAL ORM column names (Movie/Series),
# not mock attributes. These tests build real in-memory model instances.
# ---------------------------------------------------------------------------


def _prune_with_real_row(monkeypatch, section_type, row, *, prune_mode="never"):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from services.postgres.models import Movie, Series
    from services.source_of_truth import placeholder_policy

    monkeypatch.setattr(auto_add, "_materialize_policy_change", lambda *a, **k: None)
    monkeypatch.setattr(auto_add, "_find_row", lambda *a, **k: row)
    monkeypatch.setattr(auto_add, "_row_has_tag", lambda *a, **k: True)

    class _Session:
        def add(self, obj):
            pass

        def commit(self):
            pass

    @contextmanager
    def _scope():
        yield _Session()

    return auto_add._prune_one(
        section_type=section_type,
        instance_key="inst",
        url="http://arr",
        api_key="k",
        tag_id=7,
        entry={"tmdb_id": 1, "tvdb_id": 1},
        prune_mode=prune_mode,
        placeholder_policy=placeholder_policy,
        arr_api=SimpleNamespace(),
        Movie=Movie,
        Series=Series,
        session_scope=_scope,
    )


def _real_movie(**kw):
    from services.postgres.models import Movie

    base = dict(id=1, radarrid=11, instance_key="inst", has_file=False, radarr_monitored=False,
                block_placeholder=False, is_deleted=False)
    base.update(kw)
    return Movie(**base)


def _real_series(**kw):
    from services.postgres.models import Series

    base = dict(id=2, sonarrid=22, instance_key="inst", has_files=False, episode_files=0,
                sonarr_monitored=False, block_placeholder=False, is_deleted=False)
    base.update(kw)
    return Series(**base)


def test_prune_skips_movie_monitored_in_radarr(monkeypatch):
    row = _real_movie(radarr_monitored=True)
    assert _prune_with_real_row(monkeypatch, "movie", row) == (False, "skipped")


def test_prune_skips_series_monitored_in_sonarr(monkeypatch):
    row = _real_series(sonarr_monitored=True)
    assert _prune_with_real_row(monkeypatch, "show", row) == (False, "skipped")


def test_prune_skips_series_with_downloaded_episodes(monkeypatch):
    assert _prune_with_real_row(monkeypatch, "show", _real_series(has_files=True)) == (False, "skipped")
    assert _prune_with_real_row(monkeypatch, "show", _real_series(episode_files=3)) == (False, "skipped")


def test_prune_skips_movie_with_file(monkeypatch):
    assert _prune_with_real_row(monkeypatch, "movie", _real_movie(has_file=True)) == (False, "skipped")


def test_prune_never_applies_to_unmonitored_fileless_series(monkeypatch):
    row = _real_series()
    ok, action = _prune_with_real_row(monkeypatch, "show", row)
    assert (ok, action) == (True, "never")
    assert row.block_placeholder is True


def _auto_add_defn(prune_days=7):
    return {
        "auto_add": {
            "enabled": True,
            "targets": [{"arr_instance_key": "radarr", "quality_profile_id": 1, "root_folder_path": "/m"}],
            "prune_days": prune_days,
            "prune_mode": "remove",
        }
    }


def test_stale_sibling_hold_does_not_start_grace_clock(monkeypatch):
    pruned_calls = _stub_run_job_deps(monkeypatch)
    monkeypatch.setattr(
        auto_add,
        "_other_recipes_active_state",
        lambda *a, **k: (set(), ["Slow sibling"]),
    )
    prev = {
        "auto_add": {
            "cut_count": 1,
            "members": {"tmdb:1@radarr": {"tmdb_id": 1, "instance_key": "radarr"}},
        }
    }
    out = auto_add.run_job(
        recipe_id=1,
        definition=_auto_add_defn(),
        section_type="movie",
        missing_items=[],
        cut_keys=["tmdb:99"],
        previous_summary=prev,
    )
    assert out["prune_held_stale_siblings"] == ["Slow sibling"]
    assert "missing_since" not in out["members"]["tmdb:1@radarr"]
    assert pruned_calls == []


def _truncated_prev(cut_count=20, **extra):
    block = {
        "cut_count": cut_count,
        "members": {"tmdb:1@radarr": {"tmdb_id": 1, "instance_key": "radarr"}},
        "active_cut": [f"tmdb:{i}" for i in range(1, cut_count + 1)],
    }
    block.update(extra)
    return {"auto_add": block}


def test_consecutive_truncated_fetches_stay_untrusted(monkeypatch):
    _stub_run_job_deps(monkeypatch)
    prev = _truncated_prev()
    for expected_streak in (1, 2, 3):
        out = auto_add.run_job(
            recipe_id=1,
            definition=_auto_add_defn(),
            section_type="movie",
            missing_items=[],
            cut_keys=["tmdb:98", "tmdb:99"],
            previous_summary=prev,
            other_active_keys=set(),
        )
        assert out["fetch_untrusted"] is True
        assert out["cut_count"] == 20  # last trusted baseline is preserved, never zeroed
        assert out["untrusted_streak"] == expected_streak
        assert out["pruned"] == 0
        prev = {"auto_add": out}


def test_real_shrink_is_accepted_after_streak_limit(monkeypatch):
    _stub_run_job_deps(monkeypatch)
    prev = _truncated_prev(fetch_untrusted=True, untrusted_streak=auto_add.MAX_UNTRUSTED_STREAK)
    out = auto_add.run_job(
        recipe_id=1,
        definition=_auto_add_defn(),
        section_type="movie",
        missing_items=[],
        cut_keys=["tmdb:98", "tmdb:99"],
        previous_summary=prev,
        other_active_keys=set(),
    )
    assert out["fetch_untrusted"] is False
    assert out["cut_count"] == 2
    assert out["untrusted_streak"] == 0


def test_ledger_entry_protected_when_cut_uses_other_id_type(monkeypatch):
    """Ledger keys are tvdb-first for shows; the engine cut is tmdb-first. Same title must match."""
    from datetime import datetime, timedelta, timezone

    pruned_calls = _stub_run_job_deps(monkeypatch)
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    prev = {
        "auto_add": {
            "cut_count": 1,
            "members": {
                "tvdb:555@sonarr": {
                    "tvdb_id": 555,
                    "tmdb_id": 9001,
                    "instance_key": "sonarr",
                    "missing_since": old,
                },
            },
        }
    }
    defn = _auto_add_defn()
    defn["auto_add"]["targets"][0]["arr_instance_key"] = "sonarr"
    out = auto_add.run_job(
        recipe_id=1,
        definition=defn,
        section_type="show",
        missing_items=[],
        cut_keys=["tmdb:9001"],  # still on the list, keyed by tmdb
        previous_summary=prev,
        other_active_keys=set(),
    )
    assert pruned_calls == []
    assert "missing_since" not in out["members"]["tvdb:555@sonarr"]


def test_carry_auto_add_ledger_keeps_prior_ledger_on_failed_or_inactive_summary():
    from services.collections import engine

    prior = {"status": "ok", "auto_add": {"members": {"tmdb:1@radarr": {}}, "active_cut": ["tmdb:1"], "cut_count": 1}}

    failed = engine._carry_auto_add_ledger(prior, {"status": "error", "error": "boom"})
    assert failed["auto_add"]["active_cut"] == ["tmdb:1"]
    assert failed["auto_add"]["members"] == {"tmdb:1@radarr": {}}

    # A fresh Auto Add block from the current run always wins.
    fresh = engine._carry_auto_add_ledger(prior, {"status": "ok", "auto_add": {"active_cut": ["tmdb:2"]}})
    assert fresh["auto_add"]["active_cut"] == ["tmdb:2"]

    # No prior ledger: nothing is invented.
    assert "auto_add" not in engine._carry_auto_add_ledger(None, {"status": "cleared"})
    assert "auto_add" not in engine._carry_auto_add_ledger({"status": "ok"}, {"status": "cleared"})


def _fake_sibling_scope(recipes):
    from contextlib import contextmanager

    class _Query:
        def filter(self, *a, **k):
            return self

        def all(self):
            return recipes

    class _Session:
        def query(self, *a, **k):
            return _Query()

    @contextmanager
    def _scope():
        yield _Session()

    return _scope


def _sibling(name, *, last_run_at, summary, window=None, enabled=True):
    from types import SimpleNamespace

    return SimpleNamespace(
        id=hash(name) % 1000,
        name=name,
        definition={"auto_add": {"enabled": enabled}},
        last_run_at=last_run_at,
        last_run_summary=summary,
        active_window=window,
    )


def test_sibling_state_protects_paused_sibling_without_marking_it_stale():
    from datetime import datetime, timedelta, timezone

    old = datetime.now(timezone.utc) - timedelta(days=30)
    paused = _sibling(
        "Paused",
        last_run_at=old,
        summary={"auto_add": {"skipped": "paused", "active_cut": ["tmdb:1"], "members": {}}},
    )
    active, stale = auto_add._other_recipes_active_state(
        _fake_sibling_scope([paused]),
        exclude_recipe_id=99,
        section_type="movie",
        now=datetime.now(timezone.utc),
        stale_after=timedelta(days=7),
    )
    assert "tmdb:1" in active
    assert stale == []


def test_sibling_state_recent_run_without_auto_add_block_is_stale():
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    nobody = _sibling("No ledger", last_run_at=now - timedelta(hours=1), summary={"status": "error"})
    active, stale = auto_add._other_recipes_active_state(
        _fake_sibling_scope([nobody]),
        exclude_recipe_id=99,
        section_type="movie",
        now=now,
        stale_after=timedelta(days=7),
    )
    assert stale == ["No ledger"]


def test_sibling_state_database_error_holds_prune():
    from contextlib import contextmanager
    from datetime import datetime, timedelta, timezone

    @contextmanager
    def _broken_scope():
        raise RuntimeError("db down")
        yield

    active, stale = auto_add._other_recipes_active_state(
        _broken_scope,
        exclude_recipe_id=99,
        section_type="movie",
        now=datetime.now(timezone.utc),
        stale_after=timedelta(days=7),
    )
    assert active == set()
    assert stale  # run_job holds prune when sibling state is unreadable


def test_dedupe_rows_does_not_collapse_rows_missing_primary_id():
    from types import SimpleNamespace

    from services.collections import engine

    rows = [
        SimpleNamespace(id=1, tmdbid=None, tvdbid=None, imdbid="tt1"),
        SimpleNamespace(id=2, tmdbid=None, tvdbid=None, imdbid="tt2"),
        SimpleNamespace(id=3, tmdbid=None, tvdbid=None, imdbid="tt2"),  # same title, other instance
        SimpleNamespace(id=4, tmdbid=None, tvdbid=None, imdbid=None),
        SimpleNamespace(id=5, tmdbid=7, tvdbid=None, imdbid=None),
        SimpleNamespace(id=6, tmdbid=7, tvdbid=None, imdbid=None),
    ]
    kept = engine._dedupe_rows(rows, "movie")
    assert [r.id for r in kept] == [1, 2, 4, 5]


def test_run_recipe_skips_overlapping_run_for_same_recipe(monkeypatch):
    import threading

    from services.collections import engine

    started = threading.Event()
    release = threading.Event()
    calls = []

    def _slow(recipe_id, *, allow_post_materialization_followup=True):
        calls.append(recipe_id)
        started.set()
        release.wait(timeout=5)
        return {"status": "ok"}

    monkeypatch.setattr(engine, "_run_recipe_locked", _slow)
    first = {}
    t = threading.Thread(target=lambda: first.update(engine.run_recipe(424242)))
    t.start()
    assert started.wait(timeout=5)
    assert engine.run_recipe(424242) == {"status": "skipped", "reason": "already_running"}
    # A different recipe is not blocked.
    started.clear()
    other = engine.run_recipe(424243)
    assert other == {"status": "ok"}
    release.set()
    t.join(timeout=5)
    assert first == {"status": "ok"}
    # Lock is released afterwards.
    assert engine.run_recipe(424242) == {"status": "ok"}


class _MembershipSession:
    def __init__(self, rows):
        self.rows = list(rows)
        self.deleted = []

    def query(self, *a, **k):
        return self

    def filter(self, *a, **k):
        return self

    def all(self):
        return list(self.rows)

    def add(self, obj):
        if obj not in self.rows:
            self.rows.append(obj)

    def delete(self, obj):
        self.deleted.append(obj)
        if obj in self.rows:
            self.rows.remove(obj)


def _member_rows(n, *, seen):
    from services.postgres.models import CollectionMembership

    return [
        CollectionMembership(
            id=i, recipe_id=1, media_type="movie", tmdb_id=1000 + i, tvdb_id=None,
            in_active_cut=True, last_seen_in_cut=seen, grace_until=None,
        )
        for i in range(1, n + 1)
    ]


def test_membership_truncated_cut_does_not_start_grace_when_auto_add_is_off():
    from datetime import datetime, timedelta, timezone

    from services.collections.membership import sync_recipe_memberships

    now = datetime.now(timezone.utc)
    session = _MembershipSession(_member_rows(10, seen=now - timedelta(hours=2)))
    out = sync_recipe_memberships(
        session,
        recipe_id=1,
        media_type="movie",
        active_identities=[{"tmdb_id": 1001}],  # short fetch: 1 of 10
        prune_days=2,
        ignore_lookahead=True,
        hold_grace=False,
        now=now,
    )
    assert out["held"] is True
    assert out["removed"] == 0
    # Departing rows were left untouched (still in the active cut, no grace window started).
    departing = [r for r in session.rows if r.tmdb_id != 1001]
    assert departing and all(r.in_active_cut and r.grace_until is None for r in departing)


def test_membership_real_shrink_is_accepted_after_hold_window():
    from datetime import datetime, timedelta, timezone

    from services.collections.membership import TRUNCATION_ACCEPT_AFTER, sync_recipe_memberships

    now = datetime.now(timezone.utc)
    session = _MembershipSession(_member_rows(10, seen=now - TRUNCATION_ACCEPT_AFTER - timedelta(hours=1)))
    out = sync_recipe_memberships(
        session,
        recipe_id=1,
        media_type="movie",
        active_identities=[{"tmdb_id": 1001}],
        prune_days=2,
        ignore_lookahead=True,
        now=now,
    )
    assert not out.get("held")
    departing = [r for r in session.rows if r.tmdb_id != 1001]
    assert departing and all((not r.in_active_cut) and r.grace_until is not None for r in departing)


def test_membership_small_normal_change_is_not_held():
    from datetime import datetime, timedelta, timezone

    from services.collections.membership import sync_recipe_memberships

    now = datetime.now(timezone.utc)
    session = _MembershipSession(_member_rows(10, seen=now - timedelta(hours=1)))
    out = sync_recipe_memberships(
        session,
        recipe_id=1,
        media_type="movie",
        active_identities=[{"tmdb_id": 1000 + i} for i in range(1, 9)],  # 8 of 10
        prune_days=2,
        ignore_lookahead=True,
        now=now,
    )
    assert not out.get("held")
    assert out["grace"] == 2



def test_pinned_movie_in_theaters_without_digital_date_stays_coming_soon(monkeypatch):
    """Trending-list titles already in theaters but with no digital date must not flip to Request."""
    from datetime import date
    from types import SimpleNamespace
    from core.config import settings
    from services.source_of_truth import calendar_phase

    monkeypatch.setattr(settings, "PREFERRED_MOVIE_DATE_TYPE", "digitalRelease")
    movie = SimpleNamespace(
        title="Avengers: Doomsday",
        has_file=False,
        force_placeholder=False,
        digital_release_date=None,
        physical_release_date=None,
        theater_release_date=date(2026, 12, 16),
    )
    target, rtype, preferred = calendar_phase._fallback_movie_display_release_date(
        movie, now_date=date(2026, 12, 20)
    )
    decision = calendar_phase._compute_calendar_decision(
        target_date=target,
        has_file=False,
        media_type="movie",
        lookahead_days=30,
        countdown_enabled=True,
        placeholders_enabled=True,
        now_date=date(2026, 12, 20),
        release_type=rtype,
        release_type_preferred=preferred,
        force_pinned=True,
        movie=movie,
    )
    assert decision.status == "COMING_SOON"
