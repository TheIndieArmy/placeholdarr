"""Track Plex/Jellyfin/Emby API poster overlays on real libraries.

Revision ID: 0039_real_media_art_state
Revises: 0038_watchlist_excluded_at
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0039_real_media_art_state"
down_revision = "0038_watchlist_excluded_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "real_media_art_state",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("server_type", sa.String(16), nullable=False),
        sa.Column("section_id", sa.String(32), nullable=False),
        sa.Column("server_item_id", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(16), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("profile_key", sa.String(64), nullable=False),
        sa.Column("layout_hash", sa.String(32), nullable=False, server_default=""),
        sa.Column("source_art_url", sa.String(2048), nullable=True),
        sa.Column("desired_fingerprint", sa.String(64), nullable=False, server_default=""),
        sa.Column("uploaded_jpeg_sha256", sa.String(64), nullable=True),
        sa.Column("uploaded_thumb_token", sa.String(512), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="applied"),
        sa.Column("last_error", sa.String(1024), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_real_media_art_state_fingerprint",
        "real_media_art_state",
        ["desired_fingerprint"],
    )
    op.create_index(
        "ux_real_media_art_state_server_item",
        "real_media_art_state",
        ["server_type", "section_id", "server_item_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_real_media_art_state_server_item", table_name="real_media_art_state")
    op.drop_index("ix_real_media_art_state_fingerprint", table_name="real_media_art_state")
    op.drop_table("real_media_art_state")