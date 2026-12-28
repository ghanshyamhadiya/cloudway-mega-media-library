"""Persist background library sync and per-account schedules."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261224_0007"
down_revision: str | None = "20260819_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cloudway_library_sync",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("files_seen", sa.Integer(), nullable=False),
        sa.Column("folders_seen", sa.Integer(), nullable=False),
        sa.Column("interval_minutes", sa.Integer()),
        sa.Column("run_after", sa.DateTime(timezone=True)),
        sa.Column("next_sync_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.String(500)),
        sa.ForeignKeyConstraint(["account_id"], ["cloudway_cloud_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("account_id"),
    )


def downgrade() -> None:
    op.drop_table("cloudway_library_sync")
