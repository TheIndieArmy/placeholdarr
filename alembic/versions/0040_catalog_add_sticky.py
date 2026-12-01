"""Catalog add sticky (in-flight / failed Keep+play adds).

Revision ID: 0040_catalog_add_sticky
Revises: 0039_catalog_sourcing
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "0040_catalog_add_sticky"
down_revision = "0039_catalog_sourcing"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return name in inspect(bind).get_table_names()


def upgrade() -> None:
    if _has_table("catalog_add_sticky"):
        return
    op.create_table(
        "catalog_add_sticky",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("media_type", sa.String(length=16), nullable=False, server_default="movie"),
        sa.Column("canonical_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="failed"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("trigger", sa.String(length=32), nullable=True),
        sa.Column("instance_key", sa.String(length=128), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("media_type", "canonical_id", name="ux_catalog_add_sticky_media_canonical"),
    )
    op.create_index("ix_catalog_add_sticky_expires", "catalog_add_sticky", ["expires_at"])


def downgrade() -> None:
    if not _has_table("catalog_add_sticky"):
        return
    op.drop_index("ix_catalog_add_sticky_expires", table_name="catalog_add_sticky")
    op.drop_table("catalog_add_sticky")
