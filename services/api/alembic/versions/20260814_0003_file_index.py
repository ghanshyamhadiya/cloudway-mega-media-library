"""Add read-only folder and file metadata index."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20260814_0003"
down_revision: str | None = "20260811_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column("provider_modified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "cloudway_folders",
        sa.Column("id", UUID, nullable=False),
        sa.Column("account_id", UUID, nullable=False),
        sa.Column("provider_folder_id", sa.String(512), nullable=False),
        sa.Column("parent_id", UUID, nullable=True),
        sa.Column("name", sa.String(1024), nullable=False),
        sa.Column("path_display", sa.String(4096), nullable=False),
        *timestamps(),
        sa.ForeignKeyConstraint(["account_id"], ["cloudway_cloud_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_id"], ["cloudway_folders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "provider_folder_id", name="uq_folder_provider_identity"),
    )
    op.create_index(
        "ix_cloudway_folders_account_parent_deleted",
        "cloudway_folders",
        ["account_id", "parent_id", "deleted_at"],
    )
    op.create_table(
        "cloudway_files",
        sa.Column("id", UUID, nullable=False),
        sa.Column("account_id", UUID, nullable=False),
        sa.Column("provider_file_id", sa.String(512), nullable=False),
        sa.Column("parent_folder_id", UUID, nullable=True),
        sa.Column("name", sa.String(1024), nullable=False),
        sa.Column("path_display", sa.String(4096), nullable=False),
        sa.Column("mime_type", sa.String(255), nullable=True),
        sa.Column("extension", sa.String(32), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(16), nullable=True),
        *timestamps(),
        sa.CheckConstraint("size_bytes >= 0", name="ck_file_size_nonnegative"),
        sa.ForeignKeyConstraint(["account_id"], ["cloudway_cloud_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_folder_id"], ["cloudway_folders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", "provider_file_id", name="uq_file_provider_identity"),
    )
    op.create_index(
        "ix_cloudway_files_account_parent_deleted",
        "cloudway_files",
        ["account_id", "parent_folder_id", "deleted_at"],
    )
    op.create_index("ix_cloudway_files_name", "cloudway_files", ["name"])
    op.create_index("ix_cloudway_files_media_type", "cloudway_files", ["media_type"])


def downgrade() -> None:
    op.drop_table("cloudway_files")
    op.drop_table("cloudway_folders")
