import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.file_index import File, Folder
    from app.models.user import User


class CloudAccount(Base):
    __tablename__ = "cloudway_cloud_accounts"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "provider", "provider_account_id", name="uq_cloud_account_identity"
        ),
        UniqueConstraint("user_id", "display_name", name="uq_cloud_account_user_display_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    provider_account_id: Mapped[str] = mapped_column(String(320))
    status: Mapped[str] = mapped_column(String(32), default="connected", index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="cloud_accounts")
    credential: Mapped["CloudCredential | None"] = relationship(
        back_populates="account", cascade="all, delete-orphan", single_parent=True
    )
    folders: Mapped[list["Folder"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    files: Mapped[list["File"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )


class CloudCredential(Base):
    __tablename__ = "cloudway_cloud_credentials"

    account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("cloudway_cloud_accounts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    credential_type: Mapped[str] = mapped_column(String(32))
    encrypted_payload: Mapped[bytes] = mapped_column(LargeBinary)
    key_version: Mapped[int] = mapped_column(Integer, default=1)
    credential_version: Mapped[int] = mapped_column(Integer, default=1)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_metadata: Mapped[dict[str, object] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    account: Mapped[CloudAccount] = relationship(back_populates="credential")
