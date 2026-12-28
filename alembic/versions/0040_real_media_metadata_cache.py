"""Rolling TMDB/metadata cache and original poster backup path for real overlays.

Revision ID: 0040_real_media_metadata_cache
Revises: 0039_real_media_art_state
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0040_real_media_metadata_cache"
down_revision = "0039_real_media_art_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "real_media_art_state",
        sa.Column("original_backup_path", sa.String(1024), nullable=True),
    )
    op.create_table(
        "real_media_metadata_cache",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("media_type", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("provider_id", sa.String(32), nullable=False),
        sa.Column("tmdb_id", sa.Integer(), nullable=True),
        sa.Column("tvdb_id", sa.Integer(), nullable=True),
        sa.Column("imdb_id", sa.String(32), nullable=True),
        sa.Column("poster_url", sa.String(2048), nullable=True),
        sa.Column("localized_poster_url", sa.String(2048), nullable=True),
        sa.Column("localized_poster_lang", sa.String(8), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ux_real_media_metadata_cache_key",
        "real_media_metadata_cache",
        ["media_type", "provider", "provider_id"],
        unique=True,
    )
    op.create_index(
        "ix_real_media_metadata_cache_expires",
        "real_media_metadata_cache",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_real_media_metadata_cache_expires", table_name="real_media_metadata_cache")
    op.drop_index("ux_real_media_metadata_cache_key", table_name="real_media_metadata_cache")
    op.drop_table("real_media_metadata_cache")
    op.drop_column("real_media_art_state", "original_backup_path")