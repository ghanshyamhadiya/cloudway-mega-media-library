import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.cloud_account import CloudAccount
    from app.models.media import FileMediaDiagnostic, FileSubtitleCache, PlaybackProgress


class Folder(Base):
    __tablename__ = "cloudway_folders"
    __table_args__ = (
        UniqueConstraint("account_id", "provider_folder_id", name="uq_folder_provider_identity"),
        Index(
            "ix_cloudway_folders_account_parent_deleted",
            "account_id",
            "parent_id",
            "deleted_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_cloud_accounts.id", ondelete="CASCADE")
    )
    provider_folder_id: Mapped[str] = mapped_column(String(512))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("cloudway_folders.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(1024))
    path_display: Mapped[str] = mapped_column(String(4096))
    provider_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    account: Mapped["CloudAccount"] = relationship(back_populates="folders")
    parent: Mapped["Folder | None"] = relationship(
        remote_side="Folder.id", back_populates="children"
    )
    children: Mapped[list["Folder"]] = relationship(back_populates="parent")
    files: Mapped[list["File"]] = relationship(back_populates="parent_folder")


class File(Base):
    __tablename__ = "cloudway_files"
    __table_args__ = (
        UniqueConstraint("account_id", "provider_file_id", name="uq_file_provider_identity"),
        CheckConstraint("size_bytes >= 0", name="ck_file_size_nonnegative"),
        Index(
            "ix_cloudway_files_account_parent_deleted",
            "account_id",
            "parent_folder_id",
            "deleted_at",
        ),
        Index("ix_cloudway_files_name", "name"),
        Index("ix_cloudway_files_media_type", "media_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_cloud_accounts.id", ondelete="CASCADE")
    )
    provider_file_id: Mapped[str] = mapped_column(String(512))
    parent_folder_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("cloudway_folders.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(1024))
    path_display: Mapped[str] = mapped_column(String(4096))
    mime_type: Mapped[str | None] = mapped_column(String(255))
    extension: Mapped[str | None] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    media_type: Mapped[str | None] = mapped_column(String(16))
    provider_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    account: Mapped["CloudAccount"] = relationship(back_populates="files")
    parent_folder: Mapped[Folder | None] = relationship(back_populates="files")
    thumbnails: Mapped[list["FileThumbnail"]] = relationship(
        back_populates="file", cascade="all, delete-orphan"
    )
    media_diagnostic: Mapped["FileMediaDiagnostic | None"] = relationship(
        back_populates="file", cascade="all, delete-orphan", uselist=False
    )
    playback_progress: Mapped[list["PlaybackProgress"]] = relationship(
        back_populates="file", cascade="all, delete-orphan"
    )
    subtitle_cache: Mapped[list["FileSubtitleCache"]] = relationship(
        back_populates="file", cascade="all, delete-orphan"
    )


class FileThumbnail(Base):
    """Cache for provider-generated thumbnails.

    MEGA stores these itself, so rows hold small images (a few KB). A row with
    ``data is None`` records that the provider has no image, which stops repeated
    lookups for files that will never have one.
    """

    __tablename__ = "cloudway_file_thumbnails"
    __table_args__ = (
        CheckConstraint(
            "(data IS NULL) = (content_type IS NULL)", name="ck_thumbnail_data_type_together"
        ),
        CheckConstraint("variant IN ('small', 'large')", name="ck_thumbnail_variant"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_files.id", ondelete="CASCADE"), primary_key=True
    )
    variant: Mapped[str] = mapped_column(String(8), primary_key=True, default="small")
    data: Mapped[bytes | None] = mapped_column(LargeBinary)
    content_type: Mapped[str | None] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    file: Mapped[File] = relationship(back_populates="thumbnails")
