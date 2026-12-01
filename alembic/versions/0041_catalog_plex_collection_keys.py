"""Catalog source plex_collection_keys for linked Recommended shelves.

Revision ID: 0041_catalog_plex_collection_keys
Revises: 0040_catalog_add_sticky
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "0041_catalog_plex_collection_keys"
down_revision = "0040_catalog_add_sticky"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    cols = {c["name"] for c in inspect(bind).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("catalog_source", "plex_collection_keys"):
        op.add_column(
            "catalog_source",
            sa.Column("plex_collection_keys", sa.JSON(), nullable=True),
        )


def downgrade() -> None:
    if _has_column("catalog_source", "plex_collection_keys"):
        op.drop_column("catalog_source", "plex_collection_keys")
