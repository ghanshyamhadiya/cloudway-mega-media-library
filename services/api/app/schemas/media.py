import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.file_index import IndexedItemResponse


class SubtitleTrackResponse(BaseModel):
    track_key: str
    source: Literal["embedded", "sidecar"]
    language: str | None
    label: str
    codec: str
    text_based: bool
    available: bool


class PlaybackProgressResponse(BaseModel):
    position_ms: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    completed: bool
    updated_at: datetime


class PlaybackProgressUpdate(BaseModel):
    position_ms: int = Field(ge=0, le=604_800_000)
    duration_ms: int = Field(ge=0, le=604_800_000)
    completed: bool = False


class MediaDiagnosticResponse(BaseModel):
    format_name: str | None
    duration_ms: int | None
    width: int | None
    height: int | None
    video_codec: str | None
    audio_codec: str | None
    bit_rate: int | None
    frame_rate: float | None


class PlaybackResponse(BaseModel):
    file_id: uuid.UUID
    mode: Literal["native", "transcode", "unsupported"]
    seekable: bool
    provisional: bool = False
    diagnostic: MediaDiagnosticResponse
    subtitles: list[SubtitleTrackResponse]
    progress: PlaybackProgressResponse | None


class PlaybackNeighborsResponse(BaseModel):
    previous: IndexedItemResponse | None
    next: IndexedItemResponse | None


class CacheStatusResponse(BaseModel):
    file_id: uuid.UUID
    size_bytes: int = Field(ge=0)
    cached_bytes: int = Field(ge=0)
    disk_bytes: int = Field(ge=0)
    # Half-open [start, end) byte ranges already on disk, for scrub-bar markers.
    extents: list[tuple[int, int]]
    pinned: bool
    filling: bool
    failed: bool
    stalled_on_space: bool
    throughput_bytes_per_second: float | None


class CachePrefetchRequest(BaseModel):
    offset: int = Field(ge=0)


class CachedFileSummary(CacheStatusResponse):
    name: str


class CacheSummaryResponse(BaseModel):
    total_bytes: int = Field(ge=0)
    max_bytes: int = Field(ge=0)
    entries: list[CachedFileSummary]
