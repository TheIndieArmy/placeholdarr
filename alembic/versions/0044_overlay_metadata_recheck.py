"""Rolling overlay metadata recheck columns.

Revision ID: 0044_overlay_metadata_recheck
Revises: 0043_overlay_attachment_slot
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044_overlay_metadata_recheck"
down_revision = "0043_overlay_attachment_slot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "real_media_art_state",
        sa.Column("content_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "real_media_art_state",
        sa.Column("recheck_due", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "movie",
        sa.Column("overlay_recheck_due", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "series",
        sa.Column("overlay_recheck_due", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("series", "overlay_recheck_due")
    op.drop_column("movie", "overlay_recheck_due")
    op.drop_column("real_media_art_state", "recheck_due")
    op.drop_column("real_media_art_state", "content_checked_at")