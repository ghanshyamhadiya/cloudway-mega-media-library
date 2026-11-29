import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.file_index import File
    from app.models.user import User


class FileMediaDiagnostic(Base):
    """Normalized, safe-to-return media probe results for a file fingerprint."""

    __tablename__ = "cloudway_file_media_diagnostics"
    __table_args__ = (
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="media_duration_nonnegative"
        ),
        CheckConstraint("width IS NULL OR width > 0", name="media_width_positive"),
        CheckConstraint("height IS NULL OR height > 0", name="media_height_positive"),
        CheckConstraint("bit_rate IS NULL OR bit_rate >= 0", name="media_bit_rate_nonnegative"),
        CheckConstraint(
            "frame_rate IS NULL OR frame_rate >= 0", name="media_frame_rate_nonnegative"
        ),
        CheckConstraint("length(fingerprint) > 0", name="media_fingerprint_nonempty"),
        CheckConstraint("length(playback_mode) > 0", name="media_playback_mode_nonempty"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_files.id", ondelete="CASCADE"), primary_key=True
    )
    fingerprint: Mapped[str] = mapped_column(String(512))
    probed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    format_name: Mapped[str | None] = mapped_column(String(128))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    video_codec: Mapped[str | None] = mapped_column(String(128))
    audio_codec: Mapped[str | None] = mapped_column(String(128))
    bit_rate: Mapped[int | None] = mapped_column(BigInteger)
    frame_rate: Mapped[float | None] = mapped_column(Float)
    playback_mode: Mapped[str] = mapped_column(String(32))
    seekable: Mapped[bool] = mapped_column(Boolean)
    subtitle_tracks: Mapped[list[dict[str, object]]] = mapped_column(JSON, default=list)

    file: Mapped["File"] = relationship(back_populates="media_diagnostic")


class PlaybackProgress(Base):
    """Per-user resume position for a media file."""

    __tablename__ = "cloudway_playback_progress"
    __table_args__ = (
        CheckConstraint("position_ms >= 0", name="playback_position_nonnegative"),
        CheckConstraint("duration_ms >= 0", name="playback_duration_nonnegative"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_users.id", ondelete="CASCADE"), primary_key=True
    )
    file_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_files.id", ondelete="CASCADE"), primary_key=True
    )
    position_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    duration_ms: Mapped[int] = mapped_column(BigInteger)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="playback_progress")
    file: Mapped["File"] = relationship(back_populates="playback_progress")


class FileSubtitleCache(Base):
    """Cached WebVTT subtitle content for one stable provider track key."""

    __tablename__ = "cloudway_file_subtitle_cache"
    __table_args__ = (
        CheckConstraint("length(track_key) > 0", name="subtitle_track_key_nonempty"),
        CheckConstraint("length(source) > 0", name="subtitle_source_nonempty"),
        CheckConstraint("length(vtt_data) > 0", name="subtitle_vtt_nonempty"),
        CheckConstraint(
            "length(source_fingerprint) > 0", name="subtitle_source_fingerprint_nonempty"
        ),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("cloudway_files.id", ondelete="CASCADE"), primary_key=True
    )
    track_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    language: Mapped[str | None] = mapped_column(String(64))
    label: Mapped[str | None] = mapped_column(String(255))
    vtt_data: Mapped[bytes] = mapped_column(LargeBinary)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    source_fingerprint: Mapped[str] = mapped_column(String(512))

    file: Mapped["File"] = relationship(back_populates="subtitle_cache")
