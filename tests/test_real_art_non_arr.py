"""Non-Arr real overlay guards and stream token helpers."""

from services.media_info_tokens import media_info_aggregate_streams, media_info_from_stream_dict
from services.media_servers.real_art_adapter import NormalizedStreamInfo
from services.source_of_truth.real_art_reconciler import _poster_change_block_reason
from services.tmdb_client import TmdbError


def test_poster_change_block_preexisting_locked():
    reason = _poster_change_block_reason(None, "thumb-1", poster_locked=True)
    assert reason == "preexisting_locked_poster"


def test_poster_change_block_unchanged_when_no_state_and_unlocked():
    assert _poster_change_block_reason(None, "thumb-1", poster_locked=False) is None


class _FakeState:
    uploaded_thumb_token = "/library/metadata/1/thumb/100"
    status = "applied"


def test_poster_change_block_manual_thumb_change():
    reason = _poster_change_block_reason(_FakeState(), "/library/metadata/1/thumb/200", poster_locked=False)
    assert reason == "manual_plex_poster_changed"


def test_media_info_from_stream_dict_hdr_and_resolution():
    mi = {
        "width": 3840,
        "height": 2160,
        "videoDynamicRange": "HDR10",
        "audioCodec": "truehd",
        "audioProfile": "dolby atmos",
        "audioChannels": 8,
    }
    out = media_info_from_stream_dict(mi, edition="Director's Cut")
    assert out["Resolution"] == "4K"
    assert out["HDR"] == "HDR10"
    assert out["Edition"] == "Director's Cut"


def test_media_info_aggregate_streams_prefers_4k():
    streams = [
        NormalizedStreamInfo(height=1080, video_dynamic_range="HDR10"),
        NormalizedStreamInfo(height=2160, video_dynamic_range="DV"),
    ]
    agg = media_info_aggregate_streams(streams)
    assert agg["Resolution"] == "4K"
    assert agg["HDR"] in {"HDR10", "DV"}


def test_season_poster_url_from_tmdb_falls_back_to_show_on_tmdb_404(monkeypatch):
    from services.real_art_metadata_cache import season_poster_url_from_tmdb

    def _raise_season(*_args, **_kwargs):
        raise TmdbError("TMDB resource not found: /tv/90669/season/0/images")

    monkeypatch.setattr("services.real_art_metadata_cache.tmdb_configured", lambda: True)
    monkeypatch.setattr(
        "services.real_art_metadata_cache._sought_languages_for_tmdb_id",
        lambda *_a, **_k: ["en"],
    )
    monkeypatch.setattr("services.real_art_metadata_cache.fetch_tv_season_images", _raise_season)
    monkeypatch.setattr(
        "services.real_art_metadata_cache._localized_poster_url",
        lambda _mt, _tid: ("https://image.tmdb.org/t/p/w500/show-fallback.jpg", "en"),
    )
    assert season_poster_url_from_tmdb(90669, 0) == "https://image.tmdb.org/t/p/w500/show-fallback.jpg"


def test_season_token_in_tv_and_episode_profiles():
    from types import SimpleNamespace
    from services.poster_layouts import custom_template_tokens_for_profile, resolve_label_tokens

    assert "Season" in custom_template_tokens_for_profile("tv.real.default")
    assert "Season" in custom_template_tokens_for_profile("episode.placeholder.default")
    assert "Season" not in custom_template_tokens_for_profile("movie.real.default")

    s2 = SimpleNamespace(season_number=2)
    s0 = SimpleNamespace(season_number=0)
    show = SimpleNamespace(title="Breaking Bad", year=2008)
    assert resolve_label_tokens(media_kind="tv", series=show, season=s2)["Season"] == "Season 2"
    assert resolve_label_tokens(media_kind="tv", series=show, season=s0)["Season"] == "Specials"
    assert resolve_label_tokens(media_kind="tv", series=show)["Season"] == ""


def test_server_season_compose_inherits_show_metadata_and_ratings(monkeypatch):
    from services.media_servers.real_art_adapter import ServerLibraryItem
    from services.real_art_compose import compose_real_poster_jpeg_for_server_item

    monkeypatch.setattr("services.real_art_compose.ensure_layouts_persisted", lambda: None)
    monkeypatch.setattr(
        "services.real_art_compose.composite_poster_to_jpeg_bytes",
        lambda *_a, **_k: b"fake-jpeg",
    )
    parent = ServerLibraryItem(
        server_type="emby",
        section_id="1",
        item_id="100",
        entity_type="series",
        title="The Office",
        year=2005,
        certification="TV-14",
        genres=["Comedy"],
        runtime_minutes=22,
        ratings={"imdb": 9.0, "rottentomatoes": 81.0},
        stream_info=NormalizedStreamInfo(width=1920, height=1080, audio_codec="eac3", audio_channels=6),
    )
    season_item = ServerLibraryItem(
        server_type="emby",
        section_id="1",
        item_id="101",
        entity_type="season",
        title="Season 2",
        season_number=2,
    )
    jpeg, _pk, _src, tokens, _fp = compose_real_poster_jpeg_for_server_item(
        entity_type="season",
        source_url="https://example.test/s2.jpg",
        title="The Office S2",
        server_item=season_item,
        parent_show_item=parent,
        season_number=2,
        metadata_json={"vote_average": 8.6},
    )
    assert jpeg == b"fake-jpeg"
    assert tokens["Title"] == "The Office"
    assert tokens["Season"] == "Season 2"
    assert tokens["Year"] == "2005"
    assert tokens["Certification"] == "TV-14"
    assert tokens["Rating:imdb"] == "9.0"
    assert tokens["Rating:tmdb"] == "8.6"
    assert tokens["Resolution"] == "1080p"