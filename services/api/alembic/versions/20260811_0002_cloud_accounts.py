"""Add provider-neutral cloud accounts and encrypted credentials."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20260811_0002"
down_revision: str | None = "20260811_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cloudway_cloud_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("provider_account_id", sa.String(length=320), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="connected", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["cloudway_users.id"],
            name=op.f("fk_cloudway_cloud_accounts_user_id_cloudway_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cloudway_cloud_accounts")),
        sa.UniqueConstraint(
            "user_id", "provider", "provider_account_id", name="uq_cloud_account_identity"
        ),
    )
    op.create_index(
        op.f("ix_cloudway_cloud_accounts_provider"),
        "cloudway_cloud_accounts",
        ["provider"],
        unique=False,
    )
    op.create_index(
        op.f("ix_cloudway_cloud_accounts_status"),
        "cloudway_cloud_accounts",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_cloudway_cloud_accounts_user_id"),
        "cloudway_cloud_accounts",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "cloudway_cloud_credentials",
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("credential_type", sa.String(length=32), nullable=False),
        sa.Column("encrypted_payload", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("credential_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["cloudway_cloud_accounts.id"],
            name=op.f("fk_cloudway_cloud_credentials_account_id_cloudway_cloud_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", name=op.f("pk_cloudway_cloud_credentials")),
    )


def downgrade() -> None:
    op.drop_table("cloudway_cloud_credentials")
    op.drop_index(op.f("ix_cloudway_cloud_accounts_user_id"), table_name="cloudway_cloud_accounts")
    op.drop_index(op.f("ix_cloudway_cloud_accounts_status"), table_name="cloudway_cloud_accounts")
    op.drop_index(op.f("ix_cloudway_cloud_accounts_provider"), table_name="cloudway_cloud_accounts")
    op.drop_table("cloudway_cloud_accounts")
