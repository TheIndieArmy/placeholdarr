from __future__ import annotations

import os
import re
from typing import Any

# Single path component limit on common Linux filesystems (UTF-8 bytes).
PATH_COMPONENT_MAX_BYTES = 255

# Longest derived sidecar suffix relative to the media stem (without ``.mp4``).
# ``episode_thumb_filename`` builds ``{stem}-thumb.jpg``; that is 6 bytes longer
# than ``{stem}.mp4``, so truncation must reserve this budget or thumbs hit ENAMETOOLONG.
PLACEHOLDER_THUMB_SUFFIX = "-thumb.jpg"

# Plex treats hyphen/underscore-glued split tokens (e.g. ``Title-pt1``, ``Title-part-2``)
# as multi-part stacks and fails local thumb association. Spaced forms (``Title pt1``,
# ``Title part 2``, ``Pt.1``) are fine. Rewrite separators before the keyword and
# between keyword and digits when those separators are ``-`` / ``_``; leave periods
# alone so known-good ``Pt.1`` stays intact. See #227.
PLEX_SPLIT_KEYWORDS = ("cd", "disc", "disk", "dvd", "part", "pt")
_PLEX_SPLIT_BEFORE_RE = re.compile(
    r"(?i)[-_]+(?=(?:cd|disc|disk|dvd|part|pt)(?:[-_]+\d+|\d+)\b)"
)
# Keyword then hyphen/underscore then digits → keep keyword, respace before digits.
_PLEX_SPLIT_BETWEEN_RE = re.compile(
    r"(?i)\b((?:cd|disc|disk|dvd|part|pt))[-_]+(?=\d+\b)"
)

_RESERVED_RE = re.compile(r'[<>:"/\\|?*]')
_WS_RE = re.compile(r"\s+")


def sanitize_media_name(value: str | None) -> str:
    text = clean_media_name(value)
    return text or "unknown"


def clean_media_name(value: str | None) -> str:
    """Sanitize a path segment without substituting a fallback for empty results."""
    text = (value or "").strip()
    text = _RESERVED_RE.sub("", text)
    text = _WS_RE.sub(" ", text).strip()
    text = text.lstrip(".")
    return text


def neutralize_plex_split_tokens(text: str | None) -> str:
    """Respace hyphen/underscore glued Plex split tokens anywhere in the text (#227).

    ``Title-pt1`` / ``Title_pt1`` become ``Title pt1``. ``Title-part-2`` becomes
    ``Title part 2``. ``Pt.1`` and ``Title pt1`` are unchanged. Idempotent.
    """
    value = text or ""
    while True:
        updated = _PLEX_SPLIT_BEFORE_RE.sub(" ", value)
        updated = _PLEX_SPLIT_BETWEEN_RE.sub(r"\1 ", updated)
        updated = _WS_RE.sub(" ", updated).strip()
        if updated == value:
            return updated
        value = updated


def media_file_basename(stem: str, *, ext: str = ".mp4") -> str:
    """Build a media basename that fits with room for ``{stem}-thumb.jpg`` (#227)."""
    prefix = (stem or "").strip() or "unknown"
    prefix = neutralize_plex_split_tokens(prefix) or "unknown"
    if not ext.startswith("."):
        ext = f".{ext}"
    # Fit as if the thumb name were the final component, then swap the thumb
    # suffix for the media extension so both stay within PATH_COMPONENT_MAX_BYTES.
    fitted_thumb = fit_segment_with_suffix(prefix, PLACEHOLDER_THUMB_SUFFIX)
    if not fitted_thumb.endswith(PLACEHOLDER_THUMB_SUFFIX):
        return fit_segment_with_suffix("unknown", ext)
    media_stem = fitted_thumb[: -len(PLACEHOLDER_THUMB_SUFFIX)].rstrip(" .")
    # Truncation can cut mid-token; neutralize again on the final stem.
    media_stem = neutralize_plex_split_tokens(media_stem) or "unknown"
    return f"{media_stem}{ext}"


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
    truncated = truncate_utf8_bytes(prefix, max_prefix_bytes).rstrip(" .")
    return truncated + suffix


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
    clean = neutralize_plex_split_tokens(sanitize_media_name(title))
    year_part = f" ({year})" if year else ""
    return media_file_basename(f"{clean}{year_part}")


def episode_file_basename(
    series_title: str | None,
    year: Any,
    season_number: int,
    episode_number: int,
    episode_title: str | None,
) -> str:
    series = neutralize_plex_split_tokens(sanitize_media_name(series_title))
    episode = neutralize_plex_split_tokens(clean_media_name(episode_title))
    year_part = f" ({year})" if year else ""
    seasonal = f"s{int(season_number):02d}e{int(episode_number):02d}"
    if episode:
        stem = f"{series}{year_part} - {seasonal} - {episode}"
    else:
        # Avoid a dangling " - " when the title sanitizes to empty (#227 review).
        stem = f"{series}{year_part} - {seasonal}"
    return media_file_basename(stem)
