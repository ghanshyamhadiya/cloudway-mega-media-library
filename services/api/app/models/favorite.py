import uuid

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Favorite(Base):
    __tablename__ = "cloudway_favorites"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cloudway_users.id", ondelete="CASCADE"), primary_key=True
    )
    file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cloudway_files.id", ondelete="CASCADE"), primary_key=True, index=True
    )
