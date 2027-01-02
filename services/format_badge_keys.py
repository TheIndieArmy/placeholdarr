"""Canonical format badge keys, display strings, and resolution ladders."""

from __future__ import annotations

import re
from typing import Any

FORMAT_FAMILIES: tuple[str, ...] = ("resolution", "hdr", "audio", "edition")
FORMAT_ARTED_TOKENS: frozenset[str] = frozenset({"Resolution", "HDR", "Audio", "Edition"})
TOKEN_TO_FAMILY: dict[str, str] = {
    "Resolution": "resolution",
    "HDR": "hdr",
    "Audio": "audio",
    "Edition": "edition",
}

RESOLUTION_KEYS: tuple[str, ...] = ("4k", "1080p", "720p", "576p", "480p", "sd")
HDR_KEYS: tuple[str, ...] = ("dv_hdr10plus", "dv_hdr10", "dv", "hdr10plus", "hdr10", "hlg", "hdr")
AUDIO_KEYS: tuple[str, ...] = (
    "truehd_atmos",
    "dtsx",
    "ddp_atmos",
    "atmos",
    "truehd",
    "dts_hd_ma",
    "dts_hd_hra",
    "dts_es",
    "dts",
    "ddp",
    "dd",
    "flac",
    "pcm",
    "aac",
    "opus",
)
EDITION_KEYS: tuple[str, ...] = (
    "imax",
    "remastered",
    "directors_cut",
    "extended",
    "unrated",
    "theatrical",
    "criterion",
)

KEYS_BY_FAMILY: dict[str, tuple[str, ...]] = {
    "resolution": RESOLUTION_KEYS,
    "hdr": HDR_KEYS,
    "audio": AUDIO_KEYS,
    "edition": EDITION_KEYS,
}

DISPLAY_BY_KEY: dict[str, str] = {
    "4k": "4K UHD",
    "1080p": "1080P",
    "720p": "720P",
    "576p": "576P",
    "480p": "480P",
    "sd": "SD",
    "dv_hdr10plus": "DV HDR10+",
    "dv_hdr10": "DV HDR10",
    "dv": "DV",
    "hdr10plus": "HDR10+",
    "hdr10": "HDR10",
    "hlg": "HLG",
    "hdr": "HDR",
    "truehd_atmos": "TRUEHD · ATMOS",
    "dtsx": "DTS:X",
    "ddp_atmos": "DD+ ATMOS",
    "atmos": "ATMOS",
    "truehd": "TRUEHD",
    "dts_hd_ma": "DTS-HD MA",
    "dts_hd_hra": "DTS-HD HRA",
    "dts_es": "DTS-ES",
    "dts": "DTS",
    "ddp": "DD+",
    "dd": "DD",
    "flac": "FLAC",
    "pcm": "PCM",
    "aac": "AAC",
    "opus": "OPUS",
    "imax": "IMAX",
    "remastered": "REMASTERED",
    "directors_cut": "DIRECTOR'S CUT",
    "extended": "EXTENDED",
    "unrated": "UNRATED",
    "theatrical": "THEATRICAL",
    "criterion": "CRITERION",
}

DEFAULT_FORMAT_BADGE_PACK = "placeholdarr-rail"

_EDITION_FILENAME_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bimax\b"), "imax"),
    (re.compile(r"(?i)\bcriterion\b"), "criterion"),
    (re.compile(r"(?i)\bdirector'?s\s*cut\b"), "directors_cut"),
    (re.compile(r"(?i)\bextended\b"), "extended"),
    (re.compile(r"(?i)\bunrated\b"), "unrated"),
    (re.compile(r"(?i)\btheatrical\b"), "theatrical"),
    (re.compile(r"(?i)\bremastered\b"), "remastered"),
)


def display_for_key(key: str) -> str:
    k = str(key or "").strip().lower()
    return DISPLAY_BY_KEY.get(k, k.upper().replace("_", " ") if k else "")


def _mi_dict(mi: Any) -> dict[str, Any]:
    return mi if isinstance(mi, dict) else {}


def resolve_resolution_key(mi: dict[str, Any] | None) -> str:
    mi = _mi_dict(mi)
    height = mi.get("height")
    width = mi.get("width")
    try:
        h = int(height)
    except (TypeError, ValueError):
        h = 0
    try:
        w = int(width)
    except (TypeError, ValueError):
        w = 0
    if h >= 2160 or w >= 3840:
        return "4k"
    if h >= 1080 or w >= 1920:
        return "1080p"
    if h >= 720 or w >= 1280:
        return "720p"
    if h >= 576:
        return "576p"
    if h >= 480:
        return "480p"
    if h > 0 or w > 0:
        return "sd"
    return ""


def resolve_hdr_key(mi: dict[str, Any] | None) -> str:
    mi = _mi_dict(mi)
    raw = str(mi.get("videoDynamicRange") or mi.get("videoDynamicRangeType") or "").strip()
    low = raw.lower()
    if not low:
        return ""
    has_dv = "dolby vision" in low or low == "dv" or " dv" in low
    has_plus = "hdr10+" in low or "hdr10plus" in low
    has_hdr10 = "hdr10" in low
    has_hlg = "hlg" in low
    if has_dv and has_plus:
        return "dv_hdr10plus"
    if has_dv and has_hdr10:
        return "dv_hdr10"
    if has_dv:
        return "dv"
    if has_plus:
        return "hdr10plus"
    if has_hdr10:
        return "hdr10"
    if has_hlg:
        return "hlg"
    if "hdr" in low:
        return "hdr"
    return ""


def resolve_audio_key(mi: dict[str, Any] | None, *, filepath: str = "") -> str:
    mi = _mi_dict(mi)
    codec = str(mi.get("audioCodec") or "").strip().lower()
    profile = str(mi.get("audioProfile") or "").strip().lower()
    path = str(filepath or "").lower()
    if "truehd" in codec and "atmos" in profile:
        return "truehd_atmos"
    if "truehd" in codec and re.search(r"(?i)\batmos\b", path):
        return "truehd_atmos"
    if "truehd" in codec:
        return "truehd"
    if "dts" in codec and ("x" in codec or "dtsx" in codec):
        return "dtsx"
    if re.search(r"(?i)\bdts[\s.-]?x\b", path):
        return "dtsx"
    if "ma" in codec and "dts" in codec:
        return "dts_hd_ma"
    if "hra" in codec and "dts" in codec:
        return "dts_hd_hra"
    if "es" in codec and "dts" in codec:
        return "dts_es"
    if "dts" in codec:
        return "dts"
    if ("eac3" in codec or "e-ac3" in codec or "ddp" in codec) and "atmos" in profile:
        return "ddp_atmos"
    if re.search(r"(?i)\bddp[\s.]*atmos\b|\bdd\+[\s.]*atmos\b|\be-?ac-?3.*atmos\b", path):
        return "ddp_atmos"
    if "eac3" in codec or "e-ac3" in codec:
        return "ddp"
    if "ac3" in codec:
        return "dd"
    if "flac" in codec:
        return "flac"
    if "pcm" in codec or "lpcm" in codec:
        return "pcm"
    if "aac" in codec:
        return "aac"
    if "opus" in codec:
        return "opus"
    if re.search(r"(?i)\batmos\b", path) and not codec:
        return "atmos"
    return ""


def resolve_edition_key(*, edition: str = "", filepath: str = "") -> str:
    text = f"{edition} {filepath}".strip()
    if not text:
        return ""
    for pattern, key in _EDITION_FILENAME_PATTERNS:
        if pattern.search(text):
            return key
    return ""


def resolve_format_keys(
    mi: dict[str, Any] | None,
    *,
    edition: str = "",
    filepath: str = "",
) -> dict[str, str]:
    """Return ``ResolutionKey``, ``HDRKey``, ``AudioKey``, ``EditionKey`` (may be empty)."""
    return {
        "ResolutionKey": resolve_resolution_key(mi),
        "HDRKey": resolve_hdr_key(mi),
        "AudioKey": resolve_audio_key(mi, filepath=filepath),
        "EditionKey": resolve_edition_key(edition=edition, filepath=filepath),
    }


def attach_format_badge_token_fields(tokens: dict[str, str], keys: dict[str, str]) -> dict[str, str]:
    out = dict(tokens)
    for token in FORMAT_ARTED_TOKENS:
        key_name = f"{token}Key"
        key = str(keys.get(key_name) or "").strip().lower()
        out[key_name] = key
        if key:
            out[token] = display_for_key(key)
        else:
            out[token] = ""
    return out


def keys_for_family(family: str) -> tuple[str, ...]:
    return KEYS_BY_FAMILY.get(str(family or "").strip().lower(), ())