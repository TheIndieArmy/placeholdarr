"""Series/season/movie poster download fallbacks (#226)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from services.placeholder_poster_art import (
    _season_poster_candidates,
    _series_poster_candidates,
    _write_art_from_candidates,
    ensure_season_art,
)
from services.poster_overlay import (
    branded_fallback_source_url,
    local_file_source_url,
)


def test_season_candidates_prefer_series_then_local_then_branded(tmp_path):
    series_folder = tmp_path
    season_path = series_folder / "season01-poster.jpg"
    season_path.write_bytes(b"old-season")
    (series_folder / "poster-grid.jpg").write_bytes(b"grid")
    (series_folder / "poster.jpg").write_bytes(b"series")

    season = SimpleNamespace(remote_poster="https://example.test/season.jpg", localized_poster=None)
    series = SimpleNamespace(
        remote_poster="https://example.test/series.jpg",
        localized_poster=None,
        remote_fanart="https://example.test/fanart.jpg",
    )

    with patch(
        "services.poster_language.effective_poster_url",
        side_effect=lambda entity, **_kw: getattr(entity, "remote_poster", None),
    ):
        kinds = [kind for _url, kind in _season_poster_candidates(
            season,
            series,
            output_path=str(season_path),
            series_folder=str(series_folder),
        )]

    assert kinds[0] == "season"
    assert "series_fallback" in kinds
    assert "fanart" in kinds
    assert "local_grid" in kinds
    assert "local_existing" in kinds
    assert kinds[-1] == "branded_fallback"


def test_series_candidates_end_with_branded(tmp_path):
    out = tmp_path / "poster.jpg"
    out.write_bytes(b"x")
    series = SimpleNamespace(remote_poster=None, localized_poster=None, remote_fanart=None)
    with patch("services.poster_language.effective_poster_url", return_value=""):
        cands = _series_poster_candidates(series, output_path=str(out), series_folder=str(tmp_path))
    assert cands[-1] == (branded_fallback_source_url(landscape=False), "branded_fallback")
    assert any(kind == "local_existing" for _url, kind in cands)


def test_write_art_from_candidates_uses_next_source_after_failed_download(tmp_path):
    out = tmp_path / "season01-poster.jpg"
    out.write_bytes(b"keep-me")
    local_url = local_file_source_url(str(out))
    candidates = [
        ("https://example.test/403.jpg", "season"),
        (local_url, "local_existing"),
    ]

    def fake_attempt(output_path, source_url, **kwargs):
        if "403" in str(source_url):
            return False
        return True

    with patch(
        "services.placeholder_poster_art._needs_regenerate",
        return_value=True,
    ), patch(
        "services.placeholder_poster_art._attempt_write_art_file",
        side_effect=fake_attempt,
    ) as attempt:
        wrote, kind = _write_art_from_candidates(
            str(out),
            candidates,
            mode="compose",
            landscape=False,
            meta_key="season_poster_01",
            overlay_text="PLACEHOLDER",
            log_label="Season poster",
        )

    assert wrote is True
    assert kind == "local_existing"
    assert attempt.call_count == 2


def test_ensure_season_art_falls_back_when_preferred_download_fails(tmp_path):
    series_folder = tmp_path
    season_file = series_folder / "season01-poster.jpg"
    season_file.write_bytes(b"existing")
    series = SimpleNamespace(
        id=1,
        remote_poster="https://example.test/series.jpg",
        localized_poster=None,
        remote_fanart=None,
        placeholder_folder=str(series_folder),
    )
    season = SimpleNamespace(
        id=2,
        season_number=1,
        remote_poster="https://example.test/season-403.jpg",
        localized_poster=None,
    )

    with patch(
        "services.poster_language.ensure_localized_poster_current",
    ), patch(
        "services.poster_language.effective_poster_url",
        side_effect=lambda entity, **_kw: getattr(entity, "remote_poster", None),
    ), patch(
        "services.placeholder_poster_art._series_or_season_banner_state",
        return_value=("PLACEHOLDER", False, None),
    ), patch(
        "services.placeholder_poster_art._layout_compose_kwargs",
        return_value={
            "layout_labels": [],
            "layout_tokens": {},
            "layout_cols": 25,
            "layout_rows": 37,
            "grayscale": False,
            "profile_key": "tv.placeholder.default",
        },
    ), patch(
        "services.placeholder_poster_art._candidates_art_needs_refresh",
        return_value=True,
    ), patch(
        "services.placeholder_poster_art._write_art_from_candidates",
        return_value=(True, "series_fallback"),
    ) as write_cands:
        result = ensure_season_art(season, series, str(series_folder))

    assert result.wrote_any is True
    assert result.art_counts.get("season") == 1
    assert write_cands.called
    cands = write_cands.call_args.args[1]
    assert cands[0][1] == "season"
    assert any(kind == "series_fallback" for _url, kind in cands)
