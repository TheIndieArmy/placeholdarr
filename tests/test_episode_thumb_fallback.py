"""Episode thumbs cascade still → fanart → branded when URLs miss or downloads fail (#226)."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from services import placeholder_poster_art as art
from services.poster_overlay import (
    BRANDED_FALLBACK_SOURCE_URL,
    branded_fallback_source_url,
    is_branded_fallback_source_url,
)


def _episode_entities(*, still: str | None = None, fanart: str | None = None):
    episode = SimpleNamespace(sonarr_episode_still=still, air_date=None, title="Ep")
    season = SimpleNamespace(season_number=1)
    series = SimpleNamespace(remote_fanart=fanart, title="Show")
    return episode, season, series


@contextmanager
def _art_mode_off():
    with (
        patch.object(art, "poster_overlay_mode", return_value="off"),
        patch.object(art, "poster_overlay_enabled", return_value=False),
        patch.object(art, "_movie_or_episode_banner_state", return_value=(None, False, None)),
        patch.object(
            art,
            "_layout_compose_kwargs",
            return_value={
                "layout_labels": None,
                "layout_tokens": None,
                "layout_cols": None,
                "layout_rows": None,
                "grayscale": False,
                "profile_key": "episode.released",
            },
        ),
    ):
        yield


def test_episode_thumb_candidates_order_still_fanart_branded():
    episode, _season, series = _episode_entities(
        still="https://example.com/still.jpg",
        fanart="https://example.com/fanart.jpg",
    )
    candidates = art._episode_thumb_candidates(episode, series)
    assert [kind for _url, kind in candidates] == ["still", "fanart", "branded_fallback"]
    assert is_branded_fallback_source_url(candidates[-1][0])
    assert candidates[-1][0].startswith(BRANDED_FALLBACK_SOURCE_URL)


def test_episode_thumb_candidates_always_include_branded():
    episode, _season, series = _episode_entities(still=None, fanart=None)
    candidates = art._episode_thumb_candidates(episode, series)
    assert len(candidates) == 1
    assert candidates[0][1] == "branded_fallback"
    assert candidates[0][0] == branded_fallback_source_url(landscape=True)


def test_ensure_episode_still_falls_back_when_still_download_fails(tmp_path):
    folder = tmp_path / "Show" / "Season 01"
    folder.mkdir(parents=True)
    media = str(folder / "Show - s01e01 - Ep.mp4")
    open(media, "w").close()
    episode, season, series = _episode_entities(
        still="https://example.com/still.jpg",
        fanart="https://example.com/fanart.jpg",
    )

    def _save(path, url, **_kwargs):
        if "still" in str(url):
            return False
        open(path, "wb").write(b"jpeg")
        return True

    with patch.object(art, "_save_image_to_path", side_effect=_save) as mock_save, _art_mode_off():
        result = art.ensure_episode_still_art(episode, season, series, media)

    assert result.wrote_any is True
    assert mock_save.call_count == 2
    assert mock_save.call_args_list[0].args[1] == "https://example.com/still.jpg"
    assert mock_save.call_args_list[1].args[1] == "https://example.com/fanart.jpg"
    meta = art._read_meta(art._meta_path_for_output(str(folder / "Show - s01e01 - Ep-thumb.jpg")))
    entry = art._output_entry(meta, art.episode_thumb_meta_key("Show - s01e01 - Ep-thumb.jpg"))
    assert entry is not None
    assert entry.get("source_kind") == "fanart"
    assert entry.get("preferred_source_url") == "https://example.com/still.jpg"


def test_ensure_episode_still_uses_branded_when_remote_sources_fail(tmp_path):
    folder = tmp_path / "Show" / "Season 01"
    folder.mkdir(parents=True)
    media = str(folder / "Show - s01e02 - Ep.mp4")
    open(media, "w").close()
    episode, season, series = _episode_entities(
        still="https://example.com/still.jpg",
        fanart="https://example.com/fanart.jpg",
    )

    def _save(path, url, **_kwargs):
        if str(url).startswith("http"):
            return False
        open(path, "wb").write(b"jpeg")
        return True

    with patch.object(art, "_save_image_to_path", side_effect=_save) as mock_save, _art_mode_off():
        result = art.ensure_episode_still_art(episode, season, series, media)

    assert result.wrote_any is True
    assert mock_save.call_count == 3
    assert is_branded_fallback_source_url(mock_save.call_args_list[-1].args[1])
    meta = art._read_meta(art._meta_path_for_output(str(folder / "Show - s01e02 - Ep-thumb.jpg")))
    entry = art._output_entry(meta, art.episode_thumb_meta_key("Show - s01e02 - Ep-thumb.jpg"))
    assert entry is not None
    assert entry.get("source_kind") == "branded_fallback"
    assert entry.get("preferred_source_url") == "https://example.com/still.jpg"


def test_ensure_episode_still_branded_only_when_no_remote_urls(tmp_path):
    folder = tmp_path / "Show" / "Season 01"
    folder.mkdir(parents=True)
    media = str(folder / "Show - s01e03 - Ep.mp4")
    open(media, "w").close()
    episode, season, series = _episode_entities(still=None, fanart=None)

    with patch.object(art, "_save_image_to_path", return_value=True) as mock_save, _art_mode_off():
        result = art.ensure_episode_still_art(episode, season, series, media)

    assert result.wrote_any is True
    assert mock_save.call_count == 1
    assert is_branded_fallback_source_url(mock_save.call_args.args[1])


def test_episode_thumb_skips_upgrade_retry_when_preferred_unchanged(tmp_path):
    folder = tmp_path / "Show" / "Season 01"
    folder.mkdir(parents=True)
    media = str(folder / "Show - s01e04 - Ep.mp4")
    open(media, "w").close()
    episode, season, series = _episode_entities(
        still="https://example.com/still.jpg",
        fanart="https://example.com/fanart.jpg",
    )

    def _save(path, url, **_kwargs):
        if "still" in str(url):
            return False
        open(path, "wb").write(b"jpeg")
        return True

    with patch.object(art, "_save_image_to_path", side_effect=_save) as mock_save, _art_mode_off():
        first = art.ensure_episode_still_art(episode, season, series, media)
        mock_save.reset_mock()
        second = art.ensure_episode_still_art(episode, season, series, media)
        needs = art.episode_still_art_needs_refresh(episode, season, series, media)

    assert first.wrote_any is True
    assert second.wrote_any is False
    mock_save.assert_not_called()
    assert needs is False


def test_episode_thumb_retries_upgrade_when_preferred_url_changes(tmp_path):
    folder = tmp_path / "Show" / "Season 01"
    folder.mkdir(parents=True)
    media = str(folder / "Show - s01e05 - Ep.mp4")
    open(media, "w").close()
    episode, season, series = _episode_entities(
        still="https://example.com/still-old.jpg",
        fanart="https://example.com/fanart.jpg",
    )

    def _save(path, url, **_kwargs):
        if "still" in str(url):
            return False
        open(path, "wb").write(b"jpeg")
        return True

    with patch.object(art, "_save_image_to_path", side_effect=_save) as mock_save, _art_mode_off():
        art.ensure_episode_still_art(episode, season, series, media)
        episode.sonarr_episode_still = "https://example.com/still-new.jpg"
        mock_save.reset_mock()
        # New still still fails; fanart already on disk should short-circuit after one still attempt.
        result = art.ensure_episode_still_art(episode, season, series, media)

    assert result.wrote_any is False
    assert mock_save.call_count == 1
    assert mock_save.call_args.args[1] == "https://example.com/still-new.jpg"


def test_episode_thumb_regenerates_zero_byte_file(tmp_path):
    folder = tmp_path / "Show" / "Season 01"
    folder.mkdir(parents=True)
    media = str(folder / "Show - s01e06 - Ep.mp4")
    open(media, "w").close()
    thumb = folder / "Show - s01e06 - Ep-thumb.jpg"
    thumb.write_bytes(b"")
    episode, season, series = _episode_entities(still=None, fanart=None)

    with _art_mode_off():
        assert art.episode_still_art_needs_refresh(episode, season, series, media) is True

    with patch.object(art, "_save_image_to_path", return_value=True) as mock_save, _art_mode_off():
        result = art.ensure_episode_still_art(episode, season, series, media)

    assert result.wrote_any is True
    assert mock_save.call_count == 1
