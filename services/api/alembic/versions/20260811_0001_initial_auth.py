"""Initial application cloudway_users and opaque cloudway_sessions."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20260811_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.create_table(
        "cloudway_users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column("password_hash", sa.String(length=512), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cloudway_users")),
        sa.UniqueConstraint("email", name=op.f("uq_cloudway_users_email")),
    )
    op.create_index(op.f("ix_cloudway_users_email"), "cloudway_users", ["email"], unique=False)
    op.create_index(op.f("ix_cloudway_users_status"), "cloudway_users", ["status"], unique=False)
    op.create_table(
        "cloudway_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["cloudway_users.id"],
            name=op.f("fk_cloudway_sessions_user_id_cloudway_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cloudway_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_cloudway_sessions_token_hash")),
    )
    op.create_index(
        op.f("ix_cloudway_sessions_expires_at"), "cloudway_sessions", ["expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_cloudway_sessions_token_hash"), "cloudway_sessions", ["token_hash"], unique=False
    )
    op.create_index(
        op.f("ix_cloudway_sessions_user_id"), "cloudway_sessions", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_table("cloudway_sessions")
    op.drop_table("cloudway_users")
