"""Cache provider-generated file thumbnails."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20260818_0004"
down_revision: str | None = "20260814_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "cloudway_file_thumbnails",
        sa.Column("file_id", UUID, nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=True),
        sa.Column("content_type", sa.String(64), nullable=True),
        sa.Column(
            "fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["file_id"], ["cloudway_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id"),
        sa.CheckConstraint(
            "(data IS NULL) = (content_type IS NULL)", name="ck_thumbnail_data_type_together"
        ),
    )


def downgrade() -> None:
    op.drop_table("cloudway_file_thumbnails")
