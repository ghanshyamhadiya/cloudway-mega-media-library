"""Add provider OAuth state and expiring credential metadata."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20260819_0006"
down_revision: str | None = "20260818_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.add_column(
        "cloudway_cloud_credentials",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "cloudway_cloud_credentials",
        sa.Column("provider_metadata", sa.JSON(), nullable=True),
    )
    op.create_table(
        "cloudway_oauth_states",
        sa.Column("id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("state_hash", sa.String(128), nullable=False),
        sa.Column("requested_alias", sa.String(120), nullable=False),
        sa.Column("reconnect_account_id", UUID, nullable=True),
        sa.Column("redirect_uri", sa.String(2048), nullable=False),
        sa.Column("encrypted_code_verifier", sa.LargeBinary(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["cloudway_users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["reconnect_account_id"], ["cloudway_cloud_accounts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cloudway_oauth_states_user_id", "cloudway_oauth_states", ["user_id"])
    op.create_index("ix_cloudway_oauth_states_provider", "cloudway_oauth_states", ["provider"])
    op.create_index(
        "ix_cloudway_oauth_states_state_hash", "cloudway_oauth_states", ["state_hash"], unique=True
    )
    op.create_index("ix_cloudway_oauth_states_expires_at", "cloudway_oauth_states", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_cloudway_oauth_states_expires_at", table_name="cloudway_oauth_states")
    op.drop_index("ix_cloudway_oauth_states_state_hash", table_name="cloudway_oauth_states")
    op.drop_index("ix_cloudway_oauth_states_provider", table_name="cloudway_oauth_states")
    op.drop_index("ix_cloudway_oauth_states_user_id", table_name="cloudway_oauth_states")
    op.drop_table("cloudway_oauth_states")
    op.drop_column("cloudway_cloud_credentials", "provider_metadata")
    op.drop_column("cloudway_cloud_credentials", "expires_at")
