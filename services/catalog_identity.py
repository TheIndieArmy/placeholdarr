"""Reserved catalog-sourcing instance identity (not a real Arr server).

Sourced titles may live on ``movie`` / ``series`` under ``catalog_sourced``.
Arr resolve and unconfigured-key tombstones must treat that key as sacred.
"""

from __future__ import annotations

import re
from typing import Any

# Letters, digits, underscores only so Arr key normalization is a no-op.
CATALOG_SOURCED_INSTANCE_KEY = "catalog_sourced"
CATALOG_SOURCED_INSTANCE_ID = "catalog_sourced"

# Accept a few aliases if older docs or migrations used a colon form.
_RESERVED_INSTANCE_KEY_ALIASES = frozenset(
    {
        CATALOG_SOURCED_INSTANCE_KEY,
        "catalog:sourced",
        "tmdb:discover",
        "tmdb_discover",
    }
)


def normalize_instance_key_token(value: Any) -> str:
    """Match Arr reconcile normalization (non [a-z0-9_-] -> underscore)."""
    key_raw = str(value or "").strip().lower()
    return re.sub(r"[^a-z0-9_-]+", "_", key_raw).strip("_-")


def is_reserved_instance_key(value: Any) -> bool:
    """True when this key/id must never resolve to a real Arr endpoint or be tombstoned as unconfigured."""
    raw = str(value or "").strip().lower()
    if not raw:
        return False
    if raw in _RESERVED_INSTANCE_KEY_ALIASES:
        return True
    normalized = normalize_instance_key_token(raw)
    if normalized in {normalize_instance_key_token(a) for a in _RESERVED_INSTANCE_KEY_ALIASES}:
        return True
    return False


def reserved_instance_keys_for_sql() -> tuple[str, ...]:
    """Concrete key strings that may appear on Movie/Series.instance_key for sourced rows."""
    keys = {CATALOG_SOURCED_INSTANCE_KEY}
    for alias in _RESERVED_INSTANCE_KEY_ALIASES:
        keys.add(normalize_instance_key_token(alias))
        keys.add(str(alias).strip().lower())
    return tuple(sorted(k for k in keys if k))


def sourced_instance_identity() -> tuple[str, str]:
    """Canonical ``(instance_id, instance_key)`` for catalog-sourced movie/series rows."""
    return CATALOG_SOURCED_INSTANCE_ID, CATALOG_SOURCED_INSTANCE_KEY


def apply_sourced_instance_identity(fields: dict[str, Any]) -> dict[str, Any]:
    """Force reserved identity on a create/update kwargs dict (mutates and returns ``fields``).

    Also clears Arr-only Pin/Never flags. Sourced titles use Keep / Hide from sources.
    """
    iid, key = sourced_instance_identity()
    fields["instance_id"] = iid
    fields["instance_key"] = key
    fields["force_placeholder"] = False
    fields["force_placeholder_despite_sibling"] = False
    fields["block_placeholder"] = False
    fields["placeholder_policy_source"] = None
    return fields
