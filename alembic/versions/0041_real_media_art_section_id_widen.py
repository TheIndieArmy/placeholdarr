"""Widen real_media_art_state.section_id for Jellyfin/Emby library UUIDs.

Revision ID: 0041_real_media_art_section_id_widen
Revises: 0040_real_media_metadata_cache
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0041_real_media_art_section_id_widen"
down_revision = "0040_real_media_metadata_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "real_media_art_state",
        "section_id",
        existing_type=sa.String(32),
        type_=sa.String(64),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "real_media_art_state",
        "section_id",
        existing_type=sa.String(64),
        type_=sa.String(32),
        existing_nullable=False,
    )