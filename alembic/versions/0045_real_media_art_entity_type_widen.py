"""Widen real_media_art_state.entity_type for placeholder_* API rows.

Revision ID: 0045_real_media_art_entity_type_widen
Revises: 0044_overlay_metadata_recheck
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0045_real_media_art_entity_type_widen"
down_revision = "0044_overlay_metadata_recheck"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "real_media_art_state",
        "entity_type",
        existing_type=sa.String(16),
        type_=sa.String(32),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "real_media_art_state",
        "entity_type",
        existing_type=sa.String(32),
        type_=sa.String(16),
        existing_nullable=False,
    )