import os
import re
import tempfile

import pytest

from services.media_filenames import (
    PATH_COMPONENT_MAX_BYTES,
    PLACEHOLDER_THUMB_SUFFIX,
    clean_media_name,
    episode_file_basename,
    fit_basename,
    media_file_basename,
    movie_file_basename,
    neutralize_plex_split_tokens,
    sanitize_media_name,
)
from services.placeholder_poster_art import episode_thumb_filename
from services.source_of_truth.tv_density import DENSITY_PLACEHOLDER_TITLE

_GLUED_SPLIT_RE = re.compile(r"(?i)[-_](?:cd|disc|disk|dvd|part|pt)\d+\b")


def _thumb_name_for_media(basename: str) -> str:
    return episode_thumb_filename(basename)


def test_episode_basename_within_limit():
    episode_title = "x" * 400
    basename = episode_file_basename("Clerks: The Animated Series", 2000, 1, 5, episode_title)
    assert len(basename.encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES
    assert basename.endswith(".mp4")
    assert " - s01e05 - " in basename
    thumb = _thumb_name_for_media(basename)
    assert len(thumb.encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES


def test_fit_basename_keeps_utf8_valid():
    title = "é" * 200
    fitted = fit_basename(f"{title}.nfo")
    assert fitted.endswith(".nfo")
    fitted.encode("utf-8")


def test_atomic_write_long_nfo_basename():
    from services.placeholders import _atomic_write_text

    long_stem = "a" * 249
    final_name = f"{long_stem}.nfo"
    assert len(final_name.encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, final_name)
        wrote = _atomic_write_text(path, "<movie></movie>")
        assert wrote is True
        assert os.path.isfile(path)


def test_sanitize_strips_leading_dots():
    assert sanitize_media_name("...And Justice for All") == "And Justice for All"


def test_clean_media_name_empty_stays_empty():
    assert clean_media_name("") == ""
    assert clean_media_name("   ") == ""
    assert clean_media_name("...") == ""
    assert sanitize_media_name("") == "unknown"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Some Title-pt1", "Some Title pt1"),
        ("Some Title_pt1", "Some Title pt1"),
        ("Some Title-Part1", "Some Title Part1"),
        ("Some Title-cd2", "Some Title cd2"),
        ("Some Title-disc1", "Some Title disc1"),
        ("Some Title-disk2", "Some Title disk2"),
        ("Some Title-dvd3", "Some Title dvd3"),
        ("TITLE-PT1", "TITLE PT1"),
        ("Mid-pt1 more text", "Mid pt1 more text"),
        ("Some Title-part-2", "Some Title part 2"),
        ("Some Title-disc-1", "Some Title disc 1"),
        ("Some Title_part_2", "Some Title part 2"),
        ("Already pt1", "Already pt1"),
        ("Speak Pt.1", "Speak Pt.1"),
        ("Part 1", "Part 1"),
        ("Part One", "Part One"),
        ("Apartment", "Apartment"),
    ],
)
def test_neutralize_respaces_glued_split_tokens(raw, expected):
    assert neutralize_plex_split_tokens(raw) == expected


def test_neutralize_is_idempotent():
    once = neutralize_plex_split_tokens("Show-pt1-cd2")
    twice = neutralize_plex_split_tokens(once)
    assert once == twice == "Show pt1 cd2"


def test_episode_basename_respaces_glued_pt1():
    basename = episode_file_basename("Example Show", 2000, 1, 1, "Some Title-pt1")
    assert basename == "Example Show (2000) - s01e01 - Some Title pt1.mp4"
    assert not _GLUED_SPLIT_RE.search(basename)


def test_episode_basename_preserves_spaced_and_dotted_forms():
    assert episode_file_basename("Show", 2000, 1, 1, "Speak Pt.1") == (
        "Show (2000) - s01e01 - Speak Pt.1.mp4"
    )
    assert episode_file_basename("Show", 2000, 1, 1, "Speak pt1") == (
        "Show (2000) - s01e01 - Speak pt1.mp4"
    )
    assert episode_file_basename("Show", 2000, 1, 1, "Part 1") == (
        "Show (2000) - s01e01 - Part 1.mp4"
    )


def test_episode_basename_omits_empty_title_segment():
    basename = episode_file_basename("Example Show", 2000, 1, 1, "")
    assert basename == "Example Show (2000) - s01e01.mp4"
    assert " - s01e01 - " not in basename


def test_series_segment_in_media_name_is_neutralized():
    basename = episode_file_basename("Show-pt1", 2000, 1, 1, "Pilot")
    assert basename.startswith("Show pt1 (2000) - s01e01 - Pilot")
    assert not _GLUED_SPLIT_RE.search(basename)


def test_movie_basename_respaces_glued_token():
    assert movie_file_basename("Example-pt1", 2010) == "Example pt1 (2010).mp4"


def test_folders_are_not_neutralized():
    from services.media_filenames import movie_folder_segment, series_folder_segment

    # Neutralize is media-basename only; folders keep glued tokens from sanitize.
    assert movie_folder_segment("Title-pt1", 2010, 1).startswith("Title-pt1 ")
    assert series_folder_segment("Title-pt1", 2010, 99).startswith("Title-pt1 ")


def test_thumb_budget_with_long_and_multibyte_titles():
    basename = media_file_basename("y" * 400)
    assert len(basename.encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES
    thumb = _thumb_name_for_media(basename)
    assert len(thumb.encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES
    assert thumb.endswith(PLACEHOLDER_THUMB_SUFFIX)

    title = ("影" * 80) + "🎬" + ("集" * 80)
    basename = episode_file_basename("示", 2020, 1, 1, title)
    assert len(basename.encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES
    thumb = _thumb_name_for_media(basename)
    assert len(thumb.encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES
    basename.encode("utf-8").decode("utf-8")
    thumb.encode("utf-8").decode("utf-8")


def test_truncation_then_neutralize_clears_glued_token_at_cut():
    # Force a long title ending in a glued token so truncation + second neutralize run.
    title = ("word " * 60) + "End-pt1"
    basename = episode_file_basename("Show", 2000, 1, 1, title)
    assert not _GLUED_SPLIT_RE.search(basename)
    assert len(_thumb_name_for_media(basename).encode("utf-8")) <= PATH_COMPONENT_MAX_BYTES


def test_density_stub_uses_same_basename_helper():
    basename = episode_file_basename("Show", 2000, 1, 1, DENSITY_PLACEHOLDER_TITLE)
    assert basename.endswith(".mp4")
    assert DENSITY_PLACEHOLDER_TITLE in basename


def test_media_file_basename_idempotent():
    once = media_file_basename("Show (2000) - s01e01 - Title-pt1")
    twice = media_file_basename(once[: -len(".mp4")])
    assert once == twice
