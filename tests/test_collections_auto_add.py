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


def test_preview_prune_count_respects_grace():
    from datetime import datetime, timedelta, timezone

    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    summary = {
        "auto_add": {
            "members": {
                "tmdb:1": {"missing_since": old, "title": "A"},
                "tmdb:2": {"title": "Still on cut"},
            }
        }
    }
    assert auto_add.preview_prune_count(summary, ["tmdb:2"], prune_days=7) == 1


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
    assert out["lineup_summary"]["arr"] == 1
    assert out["lineup_summary"]["pending"] == 1
    assert [item["state"] for item in out["lineup"]] == ["arr", "pending"]
    assert out["lineup"][1]["title"] == "Will Add"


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


def test_tmdb_collection_sets_region_and_language_routing():
    from services.collections import collection_sets as sets_mod

    charts = sets_mod.validate_collection_set_block(
        {
            "category": "tmdb_charts",
            "selection_mode": "include",
            "values": ["trending_day", "trending_week", "popular", "top_rated", "upcoming"],
            "title_pattern": "{value}",
            "limit": 20,
            "region": "us",
            "original_language": "EN",
            "upcoming_days": 45,
            "upcoming_release_type": "digital",
        },
        section_type="movie",
    )
    assert charts["region"] == "US"
    assert charts["original_language"] == "en"
    assert charts["upcoming_days"] == 45
    assert charts["upcoming_release_type"] == "digital"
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

    # Upcoming routes through tmdb_upcoming (which calls Discover with lookahead + release type).
    assert expanded["upcoming"]["type"] == "tmdb_upcoming"
    assert expanded["upcoming"]["region"] == "US"
    assert expanded["upcoming"]["original_language"] == "en"
    assert expanded["upcoming"]["days"] == 45
    assert expanded["upcoming"]["release_type"] == "digital"

    # TV upcoming passes through tmdb_upcoming with original_language + days.
    tv_expanded = {c["value_id"]: c["definition"]["sources"][0] for c in sets_mod.expand_collection_set(charts, "show")}
    assert tv_expanded["upcoming"]["type"] == "tmdb_upcoming"
    assert tv_expanded["upcoming"]["original_language"] == "en"
    assert tv_expanded["upcoming"]["days"] == 45


def test_tmdb_fetch_upcoming_uses_discover_and_lookahead(monkeypatch):
    from datetime import date, timedelta
    from services import tmdb_client

    calls = []

    def fake_fetch_paged(path, params, media_type, limit):
        calls.append((path, dict(params), media_type, limit))
        return []

    monkeypatch.setattr(tmdb_client, "_fetch_paged", fake_fetch_paged)
    monkeypatch.setattr(tmdb_client, "default_upcoming_days", lambda: 30)

    today = date.today()
    tomorrow = (today + timedelta(days=1)).isoformat()
    end_30 = (today + timedelta(days=30)).isoformat()
    end_60 = (today + timedelta(days=60)).isoformat()

    # Global theatrical movie defaults to CALENDAR_LOOKAHEAD_DAYS (30d) + primary_release_date + type 2|3.
    tmdb_client.fetch_upcoming("movie", limit=20)
    path, params, mt, lim = calls[-1]
    assert path == "/discover/movie"
    assert params["primary_release_date.gte"] == tomorrow
    assert params["primary_release_date.lte"] == end_30
    assert params["with_release_type"] == "2|3"

    # Digital movie with region US and custom 60d lookahead uses release_date + type 4 + 1y primary floor.
    tmdb_client.fetch_upcoming("movie", limit=20, region="US", original_language="en", days=60, release_type="digital")
    path, params, mt, lim = calls[-1]
    assert path == "/discover/movie"
    assert params["region"] == "US"
    assert params["with_original_language"] == "en"
    assert params["release_date.gte"] == tomorrow
    assert params["release_date.lte"] == end_60
    assert params["with_release_type"] == "4"
    assert params["primary_release_date.gte"] == (today - timedelta(days=365)).isoformat()

    # TV airing episodes uses /discover/tv + air_date.
    tmdb_client.fetch_upcoming("tv", limit=20, days=14, release_type="air_date")
    path, params, mt, lim = calls[-1]
    assert path == "/discover/tv"
    assert params["air_date.gte"] == today.isoformat()
    assert params["air_date.lte"] == (today + timedelta(days=14)).isoformat()

    # TV series premiere uses /discover/tv + first_air_date.
    tmdb_client.fetch_upcoming("tv", limit=20, days=30, release_type="premiered")
    path, params, mt, lim = calls[-1]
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
        monitored=False,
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
        monitored=False,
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


