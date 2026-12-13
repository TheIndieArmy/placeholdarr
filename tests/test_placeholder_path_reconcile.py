from types import SimpleNamespace

import pytest

from services.source_of_truth import placeholder_path_reconcile as rec


@pytest.fixture(autouse=True)
def _clear_cache():
    rec.clear_directory_listing_cache()
    yield
    rec.clear_directory_listing_cache()


def _touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return str(path)


def _episode(*, stored=None, has_placeholder=False):
    return SimpleNamespace(
        id=1,
        episode_number=1,
        has_file=False,
        is_deleted=False,
        has_placeholder=has_placeholder,
        placeholder_filepath=stored,
    )


def _wire(monkeypatch, canonical):
    monkeypatch.setattr(rec, "episode_placeholder_path", lambda e, s, r: canonical)
    season = SimpleNamespace(season_number=1)
    series = SimpleNamespace(is_deleted=False)
    return season, series


def test_episode_marker_is_exact_not_substring():
    assert rec._name_is_episode("Show - s01e01 - Pilot.mp4", 1, 1)
    assert not rec._name_is_episode("Show - s01e01e02 - Two.mp4", 1, 1)
    assert not rec._name_is_episode("Show - s01e10 - Ten.mp4", 1, 1)


def test_tv_placeholder_filename_allows_empty_title_segment():
    from services.source_of_truth.placeholder_cleanup import (
        _looks_like_materialized_tv_placeholder_filename,
    )

    assert _looks_like_materialized_tv_placeholder_filename(
        "Show (2000) - s01e01 - Pilot.mp4"
    )
    assert _looks_like_materialized_tv_placeholder_filename("Show (2000) - s01e01.mp4")
    assert not _looks_like_materialized_tv_placeholder_filename("Show (2000).mp4")
    assert not _looks_like_materialized_tv_placeholder_filename("random-video.mp4")


def test_empty_title_placeholder_is_found_on_disk(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    path = _touch(season_dir / "Show (2000) - s01e01.mp4")
    season, series = _wire(monkeypatch, path)
    ep = _episode(stored=path, has_placeholder=True)

    found = rec.episode_placeholder_media_on_disk(ep, season, series)
    assert found == [rec.normalize_placeholder_path(path)]
    assert rec.episode_placeholder_path_obsolete_due(ep, season, series) is False


def test_title_change_flags_obsolete_and_collects_old_file(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    old = _touch(season_dir / "Show - s01e01 - TBA.mp4")
    new = str(season_dir / "Show - s01e01 - Real Title.mp4")
    season, series = _wire(monkeypatch, new)
    ep = _episode(stored=old, has_placeholder=True)

    assert rec.episode_placeholder_path_obsolete_due(ep, season, series) is True
    paths = rec.collect_episode_placeholder_cleanup_paths(ep, season, series, [old])
    assert paths == [rec.normalize_placeholder_path(old)]


def test_canonical_only_is_not_obsolete(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    canonical = _touch(season_dir / "Show - s01e01 - Real Title.mp4")
    season, series = _wire(monkeypatch, canonical)
    ep = _episode(stored=canonical, has_placeholder=True)
    assert rec.episode_placeholder_path_obsolete_due(ep, season, series) is False


def test_duplicate_alongside_canonical_is_obsolete(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    canonical = _touch(season_dir / "Show - s01e01 - Real Title.mp4")
    _touch(season_dir / "Show - s01e01 - TBA.mp4")
    season, series = _wire(monkeypatch, canonical)
    ep = _episode(stored=canonical, has_placeholder=True)
    assert rec.episode_placeholder_path_obsolete_due(ep, season, series) is True


def test_density_stub_is_never_collected(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    stub = _touch(season_dir / "Show - s01e01 - Placeholdarr Placeholder.mp4")
    season, series = _wire(monkeypatch, str(season_dir / "Show - s01e01 - Real.mp4"))
    ep = _episode(stored=None, has_placeholder=False)

    assert rec.episode_placeholder_media_on_disk(ep, season, series) == []
    assert rec.episode_placeholder_path_obsolete_due(ep, season, series) is False
    assert stub not in rec.collect_episode_placeholder_cleanup_paths(ep, season, series, [])


def test_no_db_placeholder_skips_directory_scan(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    _touch(season_dir / "Show - s01e01 - TBA.mp4")
    season, series = _wire(monkeypatch, str(season_dir / "Show - s01e01 - Real.mp4"))
    ep = _episode(stored=None, has_placeholder=False)
    assert rec.episode_placeholder_path_obsolete_due(ep, season, series) is False


def test_presence_keeps_prior_path_when_canonical_missing(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    old = _touch(season_dir / "Show - s01e01 - TBA.mp4")
    new = str(season_dir / "Show - s01e01 - Real Title.mp4")
    season, series = _wire(monkeypatch, new)
    ep = _episode(stored=old, has_placeholder=True)

    has, path = rec.resolve_episode_placeholder_presence(ep, season, series)
    assert has is True
    assert path == rec.normalize_placeholder_path(old)


def test_presence_cleared_when_nothing_on_disk(tmp_path, monkeypatch):
    season_dir = tmp_path / "Show" / "Season 01"
    season_dir.mkdir(parents=True)
    season, series = _wire(monkeypatch, str(season_dir / "Show - s01e01 - Real.mp4"))
    ep = _episode(stored=str(season_dir / "gone.mp4"), has_placeholder=True)
    assert rec.resolve_episode_placeholder_presence(ep, season, series) == (False, None)


def test_movie_rename_flags_obsolete(tmp_path, monkeypatch):
    folder = tmp_path / "Movie (2020) {tmdb-1}"
    old = _touch(folder / "Movie (2020) {tmdb-1} old.mp4")
    new = str(folder / "Movie (2020) {tmdb-1}.mp4")
    monkeypatch.setattr(rec, "movie_placeholder_path", lambda m: new)
    movie = SimpleNamespace(
        has_file=False, is_deleted=False, has_placeholder=True, placeholder_filepath=old
    )
    assert rec.movie_placeholder_path_obsolete_due(movie) is True
    has, path = rec.resolve_movie_placeholder_presence(movie)
    assert has is True and path == rec.normalize_placeholder_path(old)
