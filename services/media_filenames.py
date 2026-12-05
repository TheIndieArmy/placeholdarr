from __future__ import annotations

import os
import re
from typing import Any

# Single path component limit on common Linux filesystems (UTF-8 bytes).
PATH_COMPONENT_MAX_BYTES = 255

_RESERVED_RE = re.compile(r'[<>:"/\\|?*]')
_WS_RE = re.compile(r"\s+")


def sanitize_media_name(value: str | None) -> str:
    text = (value or "unknown").strip()
    text = _RESERVED_RE.sub("", text)
    text = _WS_RE.sub(" ", text).strip()
    text = text.lstrip(".")
    return text or "unknown"


def truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    """Truncate text so its UTF-8 encoding is at most max_bytes without splitting code points."""
    if max_bytes <= 0:
        return ""
    while text:
        if len(text.encode("utf-8")) <= max_bytes:
            return text
        text = text[:-1]
    return ""


def fit_utf8_segment(segment: str, *, max_bytes: int = PATH_COMPONENT_MAX_BYTES) -> str:
    segment = segment.strip()
    if not segment:
        return segment
    if len(segment.encode("utf-8")) <= max_bytes:
        return segment
    return truncate_utf8_bytes(segment, max_bytes)


def fit_segment_with_suffix(
    prefix: str,
    suffix: str,
    *,
    max_bytes: int = PATH_COMPONENT_MAX_BYTES,
) -> str:
    """Fit prefix + suffix within max_bytes by truncating prefix only."""
    suffix = suffix or ""
    prefix = prefix or ""
    combined = prefix + suffix
    if len(combined.encode("utf-8")) <= max_bytes:
        return combined
    suffix_bytes = len(suffix.encode("utf-8"))
    if suffix_bytes >= max_bytes:
        return fit_utf8_segment(suffix, max_bytes=max_bytes)
    max_prefix_bytes = max_bytes - suffix_bytes
    return truncate_utf8_bytes(prefix, max_prefix_bytes) + suffix


def fit_basename(filename: str, *, max_bytes: int = PATH_COMPONENT_MAX_BYTES) -> str:
    """Fit a file basename (stem + extension) within max_bytes UTF-8."""
    base = os.path.basename(filename)
    name, ext = os.path.splitext(base)
    if not ext:
        return fit_utf8_segment(base, max_bytes=max_bytes)
    return fit_segment_with_suffix(name, ext, max_bytes=max_bytes)


def fit_path_basename(path: str, *, max_bytes: int = PATH_COMPONENT_MAX_BYTES) -> str:
    parent = os.path.dirname(path)
    base = fit_basename(path, max_bytes=max_bytes)
    return os.path.join(parent, base) if parent else base


def movie_folder_segment(title: str | None, year: Any, tmdb_or_id: Any) -> str:
    clean = sanitize_media_name(title)
    if year:
        suffix = f" ({year}) {{tmdb-{tmdb_or_id}}}"
    else:
        suffix = f" {{tmdb-{tmdb_or_id}}}"
    return fit_segment_with_suffix(clean, suffix)


def series_folder_segment(title: str | None, year: Any, tvdb_or_id: Any) -> str:
    clean = sanitize_media_name(title)
    if year:
        suffix = f" ({year}) {{tvdb-{tvdb_or_id}}}"
    else:
        suffix = f" {{tvdb-{tvdb_or_id}}}"
    return fit_segment_with_suffix(clean, suffix)


def movie_file_basename(title: str | None, year: Any) -> str:
    clean = sanitize_media_name(title)
    year_part = f" ({year})" if year else ""
    return fit_basename(f"{clean}{year_part}.mp4")


def episode_file_basename(
    series_title: str | None,
    year: Any,
    season_number: int,
    episode_number: int,
    episode_title: str | None,
) -> str:
    series = sanitize_media_name(series_title)
    episode = sanitize_media_name(episode_title)
    year_part = f" ({year})" if year else ""
    seasonal = f"s{int(season_number):02d}e{int(episode_number):02d}"
    return fit_basename(f"{series}{year_part} - {seasonal} - {episode}.mp4")
