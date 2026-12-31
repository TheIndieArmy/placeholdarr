"""Allow multiple overlay recipes per placeholder library (per slot).

Revision ID: 0043_overlay_attachment_slot
Revises: 0042_overlay_recipes
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0043_overlay_attachment_slot"
down_revision = "0042_overlay_recipes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "overlay_library_attachment",
        sa.Column("lane", sa.String(length=16), server_default="placeholder", nullable=False),
    )
    op.add_column(
        "overlay_library_attachment",
        sa.Column("media_type", sa.String(length=16), server_default="movie", nullable=False),
    )
    op.add_column(
        "overlay_library_attachment",
        sa.Column("variant", sa.String(length=32), server_default="default", nullable=False),
    )

    op.execute(
        """
        UPDATE overlay_library_attachment AS att
        SET
            lane = r.lane,
            media_type = r.media_type,
            variant = r.variant
        FROM overlay_recipe AS r
        WHERE r.id = att.recipe_id
        """
    )

    op.drop_index("ux_overlay_library_attachment_server_section", table_name="overlay_library_attachment")
    op.create_index(
        "ux_overlay_library_attachment_slot",
        "overlay_library_attachment",
        ["server_type", "section_id", "lane", "media_type", "variant"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_overlay_library_attachment_slot", table_name="overlay_library_attachment")
    op.create_index(
        "ux_overlay_library_attachment_server_section",
        "overlay_library_attachment",
        ["server_type", "section_id"],
        unique=True,
    )
    op.drop_column("overlay_library_attachment", "variant")
    op.drop_column("overlay_library_attachment", "media_type")
    op.drop_column("overlay_library_attachment", "lane")