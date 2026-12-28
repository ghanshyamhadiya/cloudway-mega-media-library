import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LibrarySync(Base):
    __tablename__ = "cloudway_library_sync"

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cloudway_cloud_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    run_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(String(20), default="idle")
    attempt: Mapped[int] = mapped_column(default=0)
    files_seen: Mapped[int] = mapped_column(default=0)
    folders_seen: Mapped[int] = mapped_column(default=0)
    interval_minutes: Mapped[int | None]
    run_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(500))
