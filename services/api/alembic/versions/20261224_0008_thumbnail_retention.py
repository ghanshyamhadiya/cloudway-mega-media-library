"""Index thumbnail expiry for the scheduled cache cleanup."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261224_0008"
down_revision: str | None = "20261224_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_cloudway_file_thumbnails_fetched_at", "cloudway_file_thumbnails", ["fetched_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_cloudway_file_thumbnails_fetched_at", table_name="cloudway_file_thumbnails")
