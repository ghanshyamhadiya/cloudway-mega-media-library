import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, LargeBinary, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.cloud_account import CloudAccount
    from app.models.user import User


class OAuthState(Base):
    """One-use, expiring provider authorization state.

    Only a digest of the browser-visible state is stored. A PKCE verifier, when
    required by the approved provider contract, is encrypted before persistence.
    """

    __tablename__ = "cloudway_oauth_states"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), index=True)
    state_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    requested_alias: Mapped[str] = mapped_column(String(120))
    reconnect_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("cloudway_cloud_accounts.id", ondelete="SET NULL")
    )
    redirect_uri: Mapped[str] = mapped_column(String(2048))
    encrypted_code_verifier: Mapped[bytes | None] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship()
    reconnect_account: Mapped["CloudAccount | None"] = relationship()
