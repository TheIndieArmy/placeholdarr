"""Catalog sourcing tables: sources, members, dismiss.

Revision ID: 0039_catalog_sourcing
Revises: 0038_watchlist_excluded_at

Idempotent enough to upgrade a leftover experiment ``catalog_source`` shape
(filters_json / last_run_stats) to the Phase 1a columns (cap_n / config / last_run_summary).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "0039_catalog_sourcing"
down_revision = "0038_watchlist_excluded_at"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return name in inspect(bind).get_table_names()


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    return any(c["name"] == column for c in inspect(bind).get_columns(table))


def upgrade() -> None:
    if not _has_table("catalog_source"):
        op.create_table(
            "catalog_source",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("name", sa.String(length=200), nullable=False),
            sa.Column("source_type", sa.String(length=64), nullable=False, server_default="tmdb_trending"),
            sa.Column("media_type", sa.String(length=16), nullable=False, server_default="movie"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("cap_n", sa.Integer(), nullable=False, server_default="50"),
            sa.Column("config", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
            sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_run_summary", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_catalog_source_enabled", "catalog_source", ["enabled"])
        op.create_index("ix_catalog_source_type", "catalog_source", ["source_type"])
    else:
        if not _has_column("catalog_source", "cap_n"):
            op.add_column(
                "catalog_source",
                sa.Column("cap_n", sa.Integer(), nullable=False, server_default="50"),
            )
        if not _has_column("catalog_source", "config"):
            op.add_column("catalog_source", sa.Column("config", sa.JSON(), nullable=True))
            if _has_column("catalog_source", "filters_json"):
                op.execute(
                    sa.text(
                        "UPDATE catalog_source SET config = COALESCE(filters_json, '{}'::json) WHERE config IS NULL"
                    )
                )
            op.execute(sa.text("UPDATE catalog_source SET config = '{}'::json WHERE config IS NULL"))
            op.alter_column("catalog_source", "config", nullable=False, server_default=sa.text("'{}'::json"))
        if not _has_column("catalog_source", "last_run_summary"):
            op.add_column("catalog_source", sa.Column("last_run_summary", sa.JSON(), nullable=True))
            if _has_column("catalog_source", "last_run_stats"):
                op.execute(
                    sa.text(
                        "UPDATE catalog_source SET last_run_summary = last_run_stats "
                        "WHERE last_run_summary IS NULL AND last_run_stats IS NOT NULL"
                    )
                )

    if not _has_table("catalog_source_member"):
        op.create_table(
            "catalog_source_member",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("source_id", sa.Integer(), nullable=False),
            sa.Column("media_type", sa.String(length=16), nullable=False, server_default="movie"),
            sa.Column("canonical_id", sa.String(length=64), nullable=False),
            sa.Column("rank", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("title", sa.String(length=500), nullable=True),
            sa.Column("year", sa.Integer(), nullable=True),
            sa.Column("poster_url", sa.String(length=1000), nullable=True),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
            sa.Column("not_stubbed_reason", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.ForeignKeyConstraint(
                ["source_id"],
                ["catalog_source.id"],
                name="fk_catalog_source_member_source",
                ondelete="CASCADE",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ux_catalog_source_member_source_canonical",
            "catalog_source_member",
            ["source_id", "media_type", "canonical_id"],
            unique=True,
        )
        op.create_index("ix_catalog_source_member_rank", "catalog_source_member", ["source_id", "rank"])
        op.create_index("ix_catalog_source_member_missing", "catalog_source_member", ["missing_since"])
    else:
        if not _has_column("catalog_source_member", "not_stubbed_reason"):
            op.add_column(
                "catalog_source_member",
                sa.Column("not_stubbed_reason", sa.String(length=64), nullable=True),
            )

    if not _has_table("catalog_dismiss"):
        op.create_table(
            "catalog_dismiss",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("media_type", sa.String(length=16), nullable=False, server_default="movie"),
            sa.Column("canonical_id", sa.String(length=64), nullable=False),
            sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ux_catalog_dismiss_media_canonical",
            "catalog_dismiss",
            ["media_type", "canonical_id"],
            unique=True,
        )


def downgrade() -> None:
    # Do not drop leftover experiment columns; only remove Phase 1a-created objects when safe.
    if _has_table("catalog_dismiss") and _has_column("catalog_dismiss", "undone_at"):
        # Only drop if we created a fresh table in upgrade; keep data otherwise.
        pass
    # Prefer leaving tables in place on downgrade for this mixed-history revision.
