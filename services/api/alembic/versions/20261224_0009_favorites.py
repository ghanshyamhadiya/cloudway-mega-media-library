"""Add per-user library favorites."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261224_0009"
down_revision: str | None = "20261224_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cloudway_favorites",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["cloudway_users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["file_id"], ["cloudway_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "file_id"),
    )
    op.create_index("ix_cloudway_favorites_file_id", "cloudway_favorites", ["file_id"])


def downgrade() -> None:
    op.drop_table("cloudway_favorites")
