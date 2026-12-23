"""file analysis background comparison and scope

Revision ID: d2e3f4a5b6c7
Revises: c7d8e9f0a1b2
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d2e3f4a5b6c7"
down_revision: str | Sequence[str] | None = "c7d8e9f0a1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = {
        column["name"]
        for column in sa.inspect(bind).get_columns("file_scans")
    }

    def add_column(name: str, column: sa.Column) -> None:
        if name not in existing:
            op.add_column("file_scans", column)

    add_column(
        "progress_current", sa.Column("progress_current", sa.Text(), nullable=False, server_default="")
    )
    add_column(
        "mode", sa.Column("mode", sa.String(length=20), nullable=False, server_default="full")
    )
    add_column(
        "scope_root",
        sa.Column("scope_root", sa.String(length=180), nullable=False, server_default=""),
    )
    add_column(
        "scope_folder", sa.Column("scope_folder", sa.Text(), nullable=False, server_default="")
    )
    add_column(
        "previous_scan_id", sa.Column("previous_scan_id", sa.Uuid(as_uuid=True), nullable=True)
    )
    add_column("added_files", sa.Column("added_files", sa.Integer(), nullable=False, server_default="0"))
    add_column("added_size", sa.Column("added_size", sa.BigInteger(), nullable=False, server_default="0"))
    add_column(
        "modified_files",
        sa.Column("modified_files", sa.Integer(), nullable=False, server_default="0"),
    )
    add_column(
        "modified_size",
        sa.Column("modified_size", sa.BigInteger(), nullable=False, server_default="0"),
    )
    add_column(
        "deleted_files", sa.Column("deleted_files", sa.Integer(), nullable=False, server_default="0")
    )
    add_column(
        "deleted_size", sa.Column("deleted_size", sa.BigInteger(), nullable=False, server_default="0")
    )

    # Un délai de 10 minutes était trop court pour une première analyse complète :
    # le délai ne s'applique désormais qu'en l'absence de progression.
    op.execute(
        sa.text(
            "UPDATE settings SET value_json = '120' "
            "WHERE key = 'file_analysis.timeout_minutes' AND value_json = '10'"
        )
    )


def downgrade() -> None:
    for name in (
        "deleted_size",
        "deleted_files",
        "modified_size",
        "modified_files",
        "added_size",
        "added_files",
        "previous_scan_id",
        "scope_folder",
        "scope_root",
        "mode",
        "progress_current",
    ):
        op.drop_column("file_scans", name)
