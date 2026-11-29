from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class ProviderCapabilities:
    check_connection: bool
    disconnect: bool
    list_root: bool
    list_folder: bool = False
    download: bool = False
    streaming: bool = False


@dataclass(frozen=True)
class ConnectedIdentity:
    provider_account_id: str
    session: str


@dataclass(frozen=True)
class ConnectionHealth:
    healthy: bool


@dataclass(frozen=True)
class ProviderImage:
    data: bytes
    content_type: str


@dataclass(frozen=True)
class ProviderSubtitleTrack:
    index: int
    codec: str
    language: str | None
    label: str | None
    text_based: bool


@dataclass(frozen=True)
class ProviderMediaInfo:
    format_name: str | None
    duration_ms: int | None
    width: int | None
    height: int | None
    video_codec: str | None
    audio_codec: str | None
    bit_rate: int | None
    frame_rate: float | None
    subtitle_tracks: tuple[ProviderSubtitleTrack, ...]


@dataclass(frozen=True)
class ProviderSubtitle:
    data: bytes
    content_type: str = "text/vtt; charset=utf-8"


@dataclass(frozen=True)
class ProviderItem:
    provider_id: str
    name: str
    path: str
    parent_path: str | None
    is_folder: bool
    size_bytes: int | None
    modified_at: datetime | None
    mime_type: str | None


# Backwards-compatible name for the original root-only contract.
RootItem = ProviderItem


class ProviderError(Exception):
    code = "PROVIDER_ERROR"
    safe_message = "The cloud provider operation failed"


class ProviderUnavailableError(ProviderError):
    code = "PROVIDER_UNAVAILABLE"
    safe_message = "The cloud provider is unavailable"


class ProviderAuthenticationError(ProviderError):
    code = "AUTH_FAILED"
    safe_message = "Cloud provider authentication failed"


class ProviderTimeoutError(ProviderError):
    code = "PROVIDER_TIMEOUT"
    safe_message = "The cloud provider did not respond in time"


class ProviderSessionError(ProviderError):
    code = "REAUTH_REQUIRED"
    safe_message = "The cloud account must be reconnected"


class ProviderNotFoundError(ProviderError):
    code = "NOT_FOUND"
    safe_message = "The provider item was not found"


class ProviderRateLimitError(ProviderError):
    code = "RATE_LIMITED"
    safe_message = "The cloud provider rate limit was reached"


class ProviderUnsupportedMediaError(ProviderError):
    code = "UNSUPPORTED_MEDIA"
    safe_message = "This media format is not supported"


class ProviderTranscodeUnavailableError(ProviderError):
    code = "TRANSCODE_UNAVAILABLE"
    safe_message = "Live media conversion is unavailable"


class CloudProvider(Protocol):
    provider: str
    capabilities: ProviderCapabilities

    async def import_current_session(self, account_key: str) -> ConnectedIdentity: ...

    async def check_connection(self, session: str, account_key: str) -> ConnectionHealth: ...

    async def disconnect(self, session: str, account_key: str) -> None: ...

    async def list_root(self, session: str, account_key: str) -> list[ProviderItem]: ...


class ReadContentProvider(Protocol):
    async def list_folder(
        self, session: str, account_key: str, path: str
    ) -> list[ProviderItem]: ...

    def content_stream(
        self,
        session: str,
        account_key: str,
        path: str,
        offset: int = 0,
        length: int | None = None,
    ) -> AbstractAsyncContextManager[AsyncIterator[bytes]]: ...


class ThumbnailProvider(Protocol):
    async def fetch_image(
        self, session: str, account_key: str, path: str, prefer_preview: bool = False
    ) -> ProviderImage | None: ...


class MediaProvider(Protocol):
    async def probe_media(self, session: str, account_key: str, path: str) -> ProviderMediaInfo: ...

    def transcode_stream(
        self,
        session: str,
        account_key: str,
        path: str,
        operation_id: str,
    ) -> AbstractAsyncContextManager[AsyncIterator[bytes]]: ...

    async def cancel_transcode(self, session: str, account_key: str, operation_id: str) -> None: ...

    async def extract_subtitle(
        self,
        session: str,
        account_key: str,
        path: str,
        *,
        stream_index: int | None = None,
    ) -> ProviderSubtitle: ...


class PasswordLoginProvider(Protocol):
    """Providers whose official mechanism is a direct email/password login.

    Kept separate from CloudProvider so adapters that only import an externally
    established session stay valid.
    """

    async def connect_with_password(
        self, email: str, password: str, account_key: str
    ) -> ConnectedIdentity: ...


def supports_password_login(provider: object) -> bool:
    return callable(getattr(provider, "connect_with_password", None))


def supports_thumbnails(provider: object) -> bool:
    return callable(getattr(provider, "fetch_image", None))


def supports_media(provider: object) -> bool:
    return (
        callable(getattr(provider, "probe_media", None))
        and callable(getattr(provider, "transcode_stream", None))
        and callable(getattr(provider, "cancel_transcode", None))
        and callable(getattr(provider, "extract_subtitle", None))
    )


def supports_read_content(provider: object) -> bool:
    return callable(getattr(provider, "list_folder", None)) and callable(
        getattr(provider, "content_stream", None)
    )
