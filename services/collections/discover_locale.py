"""Discover TMDB region and original-language preferences (edited in Discover setup)."""

from __future__ import annotations

from typing import Any

from services.app_config import save_settings
from services.collections.engine import RecipeValidationError


def normalize_discover_region(raw: Any) -> str:
    text = str(raw or "US").strip().upper()
    if text in {"", "ALL"}:
        return "ALL"
    if len(text) == 2 and text.isalpha():
        return text
    raise RecipeValidationError("Discover region must be a two-letter code or All regions.")


def normalize_discover_original_language(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text or text == "all":
        return ""
    if len(text) == 2 and text.isalpha():
        return text
    raise RecipeValidationError("Discover language must be a two-letter ISO code or All languages.")


def save_discover_locale(*, region: str, original_language: str) -> dict[str, Any]:
    reg = normalize_discover_region(region)
    lang = normalize_discover_original_language(original_language)
    result = save_settings(
        {
            "DISCOVER_REGION": reg,
            "DISCOVER_ORIGINAL_LANGUAGE": lang,
        },
        partial=True,
    )
    if not result.get("ok"):
        raise RecipeValidationError(str(result.get("errors") or "Could not save discover locale"))
    return {
        "ok": True,
        "discover_region": reg,
        "discover_original_language": lang,
    }