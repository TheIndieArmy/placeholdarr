"""Overlay recipes and library attachments.

Revision ID: 0042_overlay_recipes
Revises: 0041_real_media_art_section_id_widen
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0042_overlay_recipes"
down_revision = "0041_real_media_art_section_id_widen"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "overlay_recipe",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("lane", sa.String(length=16), nullable=False),
        sa.Column("media_type", sa.String(length=16), nullable=False),
        sa.Column("variant", sa.String(length=32), server_default="default", nullable=False),
        sa.Column("layout_json", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column("overlay_scope", sa.String(length=32), server_default="arr_catalog", nullable=False),
        sa.Column("overwrite_manual", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("include_seasons", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("legacy_profile_key", sa.String(length=64), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_summary", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_overlay_recipe_lane_enabled", "overlay_recipe", ["lane", "enabled"])

    op.create_table(
        "overlay_library_attachment",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("recipe_id", sa.Integer(), nullable=False),
        sa.Column("server_type", sa.String(length=16), nullable=False),
        sa.Column("section_id", sa.String(length=64), nullable=False),
        sa.Column("section_type", sa.String(length=16), nullable=False),
        sa.Column("library_title", sa.String(length=256), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
        sa.ForeignKeyConstraint(["recipe_id"], ["overlay_recipe.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ux_overlay_library_attachment_server_section",
        "overlay_library_attachment",
        ["server_type", "section_id"],
        unique=True,
    )
    op.create_index(
        "ix_overlay_library_attachment_recipe_id",
        "overlay_library_attachment",
        ["recipe_id"],
    )

    op.add_column("real_media_art_state", sa.Column("recipe_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_real_media_art_state_recipe_id",
        "real_media_art_state",
        "overlay_recipe",
        ["recipe_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_real_media_art_state_recipe_id", "real_media_art_state", type_="foreignkey")
    op.drop_column("real_media_art_state", "recipe_id")
    op.drop_index("ix_overlay_library_attachment_recipe_id", table_name="overlay_library_attachment")
    op.drop_index("ux_overlay_library_attachment_server_section", table_name="overlay_library_attachment")
    op.drop_table("overlay_library_attachment")
    op.drop_index("ix_overlay_recipe_lane_enabled", table_name="overlay_recipe")
    op.drop_table("overlay_recipe")