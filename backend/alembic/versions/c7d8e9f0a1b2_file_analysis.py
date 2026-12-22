"""add network file analysis

Revision ID: c7d8e9f0a1b2
Revises: f5a6b7c8d9e0
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: str | Sequence[str] | None = "f5a6b7c8d9e0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "file_scans",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("total_files", sa.Integer(), nullable=False),
        sa.Column("total_size", sa.BigInteger(), nullable=False),
        sa.Column("duplicate_groups", sa.Integer(), nullable=False),
        sa.Column("duplicate_waste_size", sa.BigInteger(), nullable=False),
        sa.Column("unused_files", sa.Integer(), nullable=False),
        sa.Column("unused_size", sa.BigInteger(), nullable=False),
        sa.Column("progress_phase", sa.String(length=30), nullable=False),
        sa.Column("progress_root", sa.String(length=180), nullable=False),
        sa.Column("progress_files", sa.Integer(), nullable=False),
        sa.Column("roots_json", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("triggered_by_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["triggered_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_file_scans_status", "file_scans", ["status"])
    op.create_index("ix_file_scans_started_at", "file_scans", ["started_at"])
    op.create_index("ix_file_scans_triggered_by_id", "file_scans", ["triggered_by_id"])

    op.create_table(
        "file_entries",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("scan_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("root_label", sa.String(length=180), nullable=False),
        sa.Column("root_path", sa.String(length=512), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("folder", sa.Text(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("extension", sa.String(length=30), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("file_modified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("file_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("file_accessed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("creator", sa.String(length=255), nullable=True),
        sa.Column("hash", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["scan_id"], ["file_scans.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_file_entries_scan_id", "file_entries", ["scan_id"])
    op.create_index("ix_file_entries_name", "file_entries", ["name"])
    op.create_index(
        "ix_file_entries_scan_extension", "file_entries", ["scan_id", "extension"]
    )
    op.create_index("ix_file_entries_scan_size", "file_entries", ["scan_id", "size"])
    op.create_index("ix_file_entries_scan_hash", "file_entries", ["scan_id", "hash"])


def downgrade() -> None:
    op.drop_index("ix_file_entries_scan_hash", table_name="file_entries")
    op.drop_index("ix_file_entries_scan_size", table_name="file_entries")
    op.drop_index("ix_file_entries_scan_extension", table_name="file_entries")
    op.drop_index("ix_file_entries_name", table_name="file_entries")
    op.drop_index("ix_file_entries_scan_id", table_name="file_entries")
    op.drop_table("file_entries")
    op.drop_index("ix_file_scans_triggered_by_id", table_name="file_scans")
    op.drop_index("ix_file_scans_started_at", table_name="file_scans")
    op.drop_index("ix_file_scans_status", table_name="file_scans")
    op.drop_table("file_scans")
