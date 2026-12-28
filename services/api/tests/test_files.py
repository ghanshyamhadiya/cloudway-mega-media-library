import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.api.deps import get_mega_provider
from app.api.v1 import files as files_api
from app.api.v1.files import parse_range
from app.main import app
from app.models.cloud_account import CloudAccount
from app.models.file_index import File, FileThumbnail, Folder
from app.models.media import FileMediaDiagnostic
from app.models.user import User
from app.providers.base import (
    ConnectedIdentity,
    ConnectionHealth,
    ProviderCapabilities,
    ProviderError,
    ProviderImage,
    ProviderItem,
    ProviderMediaInfo,
    ProviderNotFoundError,
    ProviderRateLimitError,
    ProviderSessionError,
    ProviderSubtitle,
    ProviderSubtitleTrack,
    ProviderUnavailableError,
    ProviderUnsupportedMediaError,
)
from tests.conftest import SessionFactory
from tests.test_cloud_accounts import APP_PASSWORD


class ReadProvider:
    provider = "mega"
    capabilities = ProviderCapabilities(True, True, True, True, True, True)

    def __init__(self) -> None:
        now = datetime(2026, 8, 14, tzinfo=UTC)
        self.tree = {
            "/": [ProviderItem("folder", "Media", "/Media", None, True, None, now, None)],
            "/Media": [
                ProviderItem(
                    "video",
                    "My video.mp4",
                    "/Media/My video.mp4",
                    "/Media",
                    False,
                    10,
                    now,
                    "video/mp4",
                ),
                ProviderItem(
                    "text", "Notes.txt", "/Media/Notes.txt", "/Media", False, 4, now, "text/plain"
                ),
            ],
        }
        self.fail_path: str | None = None
        self.content_error: ProviderError | None = None
        self.payload: bytes | None = None
        self.stream_calls: list[tuple[int, int | None]] = []
        self.image_calls: list[tuple[str, bool]] = []
        self.images: dict[str, ProviderImage | None] = {
            "/Media/My video.mp4": ProviderImage(b"RIFF0000WEBPfake", "image/webp"),
            "/Media/Notes.txt": None,
        }
        self.probe_calls: list[str] = []
        self.transcode_calls: list[str] = []
        self.subtitle_calls: list[tuple[str, int | None]] = []

    async def import_current_session(self, account_key: str) -> ConnectedIdentity:
        del account_key
        return ConnectedIdentity("files@example.test", "mock-session")

    async def check_connection(self, session: str, account_key: str) -> ConnectionHealth:
        del session, account_key
        return ConnectionHealth(True)

    async def disconnect(self, session: str, account_key: str) -> None:
        del session, account_key

    async def list_root(self, session: str, account_key: str) -> list[ProviderItem]:
        return await self.list_folder(session, account_key, "/")

    async def list_folder(self, session: str, account_key: str, path: str) -> list[ProviderItem]:
        assert session == "mock-session"
        del account_key
        if self.fail_path == path:
            raise ProviderUnavailableError
        return self.tree[path]

    async def fetch_image(
        self, session: str, account_key: str, path: str, prefer_preview: bool = False
    ) -> ProviderImage | None:
        assert session == "mock-session"
        del account_key
        self.image_calls.append((path, prefer_preview))
        return self.images.get(path)

    async def probe_media(self, session: str, account_key: str, path: str) -> ProviderMediaInfo:
        assert session == "mock-session"
        del account_key
        self.probe_calls.append(path)
        if path.endswith(".wmv"):
            return ProviderMediaInfo(
                "asf",
                120_000,
                1280,
                720,
                "wmv3",
                "wmav2",
                2_000_000,
                25.0,
                (ProviderSubtitleTrack(2, "subrip", "en", "English", True),),
            )
        return ProviderMediaInfo("mov,mp4", 120_000, 1920, 1080, "h264", "aac", 3_000_000, 30.0, ())

    @asynccontextmanager
    async def transcode_stream(
        self, session: str, account_key: str, path: str, operation_id: str
    ) -> AsyncIterator[AsyncIterator[bytes]]:
        assert session == "mock-session"
        del account_key, operation_id
        self.transcode_calls.append(path)

        async def chunks() -> AsyncIterator[bytes]:
            yield b"fragmented-mp4"

        yield chunks()

    async def cancel_transcode(self, session: str, account_key: str, operation_id: str) -> None:
        assert session == "mock-session"
        del account_key, operation_id

    async def extract_subtitle(
        self,
        session: str,
        account_key: str,
        path: str,
        *,
        stream_index: int | None = None,
    ) -> ProviderSubtitle:
        assert session == "mock-session"
        del account_key
        self.subtitle_calls.append((path, stream_index))
        return ProviderSubtitle(b"WEBVTT\n\n00:00.000 --> 00:01.000\nHello\n")

    @asynccontextmanager
    async def content_stream(
        self,
        session: str,
        account_key: str,
        path: str,
        offset: int = 0,
        length: int | None = None,
    ) -> AsyncIterator[AsyncIterator[bytes]]:
        assert session == "mock-session"
        del account_key, path
        if self.content_error is not None:
            raise self.content_error
        self.stream_calls.append((offset, length))
        data = (
            self.payload
            if self.payload is not None
            else b"0123456789"[offset : offset + length if length is not None else None]
        )

        async def chunks() -> AsyncIterator[bytes]:
            if self.payload is not None:
                # A real wait so the transfer measures as throughput, not latency.
                await asyncio.sleep(0.6)
            for index in range(0, len(data), 3):
                yield data[index : index + 3]

        yield chunks()


@pytest.fixture
async def read_provider() -> AsyncIterator[ReadProvider]:
    provider = ReadProvider()
    app.dependency_overrides[get_mega_provider] = lambda: provider
    yield provider
    app.dependency_overrides.pop(get_mega_provider, None)


async def setup_account(client: AsyncClient) -> tuple[str, str]:
    registered = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "files-owner@example.test",
            "password": APP_PASSWORD,
            "display_name": "Owner",
        },
    )
    csrf = registered.cookies["multi_csrf"]
    connected = await client.post(
        "/api/v1/cloud-accounts/mega/connect",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "MEGA"},
    )
    return csrf, connected.json()["id"]


def test_range_parser_supports_standard_forms_and_rejects_invalid() -> None:
    assert parse_range("bytes=0-4", 10) == (0, 5)
    assert parse_range("bytes=5-", 10) == (5, 5)
    assert parse_range("bytes=-3", 10) == (7, 3)
    assert parse_range("bytes=0-99", 10) == (0, 10)
    for value in ("bytes=", "bytes=5-2", "bytes=10-", "bytes=0-1,3-4", "items=0-1"):
        with pytest.raises(ValueError):
            parse_range(value, 10)


async def test_sync_is_idempotent_links_parents_and_tombstones_only_complete_scan(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    url = f"/api/v1/cloud-accounts/{account_id}/sync"
    first = await client.post(url, headers={"X-CSRF-Token": csrf})
    second = await client.post(url, headers={"X-CSRF-Token": csrf})
    assert first.status_code == second.status_code == 200
    async with SessionFactory() as db:
        folder = (await db.execute(select(Folder))).scalar_one()
        files = list((await db.execute(select(File))).scalars())
        assert len(files) == 2 and all(file.parent_folder_id == folder.id for file in files)
        assert await db.scalar(select(func.count()).select_from(Folder)) == 1

    read_provider.fail_path = "/Media"
    assert (await client.post(url, headers={"X-CSRF-Token": csrf})).status_code == 503
    async with SessionFactory() as db:
        tombstones = await db.scalar(
            select(func.count()).select_from(File).where(File.deleted_at.is_not(None))
        )
        assert tombstones == 0

    read_provider.fail_path = None
    read_provider.tree["/Media"] = []
    completed = await client.post(url, headers={"X-CSRF-Token": csrf})
    assert completed.status_code == 200 and completed.json()["files_tombstoned"] == 2


async def test_browse_search_download_stream_headers_and_ownership(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    root = await client.get("/api/v1/files", params={"account_id": account_id})
    assert root.status_code == 200 and root.json()["items"][0]["kind"] == "folder"
    folder_id = root.json()["items"][0]["id"]
    children = await client.get(f"/api/v1/folders/{folder_id}/children")
    assert children.json()["total"] == 2
    search = await client.get(
        "/api/v1/files", params={"account_id": account_id, "q": "VIDEO", "media_type": "video"}
    )
    video_id = search.json()["items"][0]["id"]

    metadata = await client.get(f"/api/v1/files/{video_id}")
    assert metadata.json()["mime_type"] == "video/mp4"
    download = await client.get(f"/api/v1/files/{video_id}/download")
    assert download.content == b"0123456789"
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["cache-control"] == "private, no-store"
    assert download.headers["accept-ranges"] == "bytes"
    resumed = await client.get(f"/api/v1/files/{video_id}/download", headers={"Range": "bytes=3-6"})
    assert resumed.status_code == 206 and resumed.content == b"3456"
    assert resumed.headers["content-range"] == "bytes 3-6/10"
    partial = await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=2-5"})
    assert partial.status_code == 206 and partial.content == b"2345"
    assert partial.headers["content-range"] == "bytes 2-5/10"
    assert read_provider.stream_calls[-1] == (2, 4)
    calls = len(read_provider.stream_calls)
    head = await client.head(f"/api/v1/files/{video_id}/stream")
    assert head.status_code == 200 and len(read_provider.stream_calls) == calls
    invalid = await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=99-"})
    assert invalid.status_code == 416

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        await other.post(
            "/api/v1/auth/register",
            json={
                "email": "other-files@example.test",
                "password": APP_PASSWORD,
                "display_name": "Other",
            },
        )
        assert (await other.get(f"/api/v1/files/{video_id}")).status_code == 404
        assert (await other.get(f"/api/v1/files/{video_id}/download")).status_code == 404
        assert (await other.get(f"/api/v1/files/{video_id}/stream")).status_code == 404
        assert (await other.get(f"/api/v1/files/{video_id}/thumbnail")).status_code == 404
        assert (await other.get(f"/api/v1/folders/{folder_id}/children")).status_code == 404


async def test_download_records_account_throughput_and_ignores_tiny_transfers(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]

    # Tiny transfers are dominated by latency and must not become a sample.
    small = await client.get(f"/api/v1/files/{video_id}/download")
    assert small.status_code == 200
    account = (await client.get("/api/v1/cloud-accounts")).json()[0]
    assert account["throughput_bytes_per_sec"] is None
    assert account["throughput_sampled_at"] is None

    read_provider.payload = b"x" * (2 * 1024 * 1024)
    download = await client.get(f"/api/v1/files/{video_id}/download")
    assert download.status_code == 200 and len(download.content) == 2 * 1024 * 1024

    account = (await client.get("/api/v1/cloud-accounts")).json()[0]
    # The provider stalled ~0.6 s mid-transfer, so the measured rate must be
    # positive and no faster than the payload over that minimum duration.
    assert 0 < account["throughput_bytes_per_sec"] <= 2 * 1024 * 1024 / 0.6
    assert account["throughput_sampled_at"] is not None


MP4_HEADER = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 128


async def test_playback_descriptor_answers_optimistically_then_resolves(
    client: AsyncClient, read_provider: ReadProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A confirmed MP4 header starts playback before the slow ffprobe finishes."""
    # The background task opens its own session; point it at the test database.
    monkeypatch.setattr(files_api, "AsyncSessionFactory", SessionFactory)
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]
    read_provider.payload = MP4_HEADER

    first = await client.get(f"/api/v1/files/{video_id}/playback")
    assert first.status_code == 200
    body = first.json()
    assert body["provisional"] is True
    assert body["mode"] == "native" and body["seekable"] is True
    assert body["diagnostic"]["duration_ms"] is None
    assert body["diagnostic"]["video_codec"] is None
    # The probe did not run inline, and nothing provisional reached the table.
    assert read_provider.probe_calls == []
    async with SessionFactory() as db:
        assert await db.scalar(select(func.count()).select_from(FileMediaDiagnostic)) == 0

    # The background probe persists the real diagnostic on its own session.
    await asyncio.gather(*list(files_api._probe_tasks))
    assert UUID(video_id) not in files_api._probe_in_flight
    async with SessionFactory() as db:
        stored = await db.get(FileMediaDiagnostic, UUID(video_id))
        assert stored is not None and stored.video_codec == "h264"

    second = await client.get(f"/api/v1/files/{video_id}/playback")
    resolved = second.json()
    assert resolved["provisional"] is False
    assert resolved["mode"] == "native"
    assert resolved["diagnostic"]["duration_ms"] == 120_000
    assert read_provider.probe_calls == ["/Media/My video.mp4"]


async def test_playback_descriptor_falls_back_to_blocking_probe_for_unconfirmed_header(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]
    read_provider.payload = b"not a media container" * 8

    response = await client.get(f"/api/v1/files/{video_id}/playback")
    body = response.json()
    assert response.status_code == 200
    assert body["provisional"] is False
    assert body["mode"] == "native" and body["diagnostic"]["video_codec"] == "h264"
    assert read_provider.probe_calls == ["/Media/My video.mp4"]
    assert not files_api._probe_in_flight


async def test_failed_background_probe_clears_the_guard_so_a_retry_can_run(
    client: AsyncClient, read_provider: ReadProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(files_api, "AsyncSessionFactory", SessionFactory)
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]
    read_provider.payload = MP4_HEADER

    attempts = 0

    async def flaky_probe(session: str, account_key: str, path: str) -> ProviderMediaInfo:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ProviderUnavailableError
        return await ReadProvider.probe_media(read_provider, session, account_key, path)

    read_provider.probe_media = flaky_probe  # type: ignore[method-assign]

    first = await client.get(f"/api/v1/files/{video_id}/playback")
    assert first.json()["provisional"] is True
    await asyncio.gather(*list(files_api._probe_tasks))
    assert UUID(video_id) not in files_api._probe_in_flight
    async with SessionFactory() as db:
        assert await db.scalar(select(func.count()).select_from(FileMediaDiagnostic)) == 0

    # The next request must be allowed to schedule a fresh probe.
    second = await client.get(f"/api/v1/files/{video_id}/playback")
    assert second.json()["provisional"] is True
    await asyncio.gather(*list(files_api._probe_tasks))
    third = await client.get(f"/api/v1/files/{video_id}/playback")
    assert third.json()["provisional"] is False
    assert third.json()["diagnostic"]["video_codec"] == "h264"
    assert attempts == 2


async def test_service_outage_does_not_degrade_the_account(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    """A stopped MEGA bridge is not the account's fault.

    Degrading it made every file show "account needs reconnecting", and the
    state stuck around after the service came back, even though reconnecting
    could never have fixed it.
    """
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]

    read_provider.content_error = ProviderUnavailableError()
    outage = await client.get(f"/api/v1/files/{video_id}/stream/probe")
    assert outage.status_code == 503
    assert outage.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"

    account = (await client.get("/api/v1/cloud-accounts")).json()[0]
    assert account["status"] == "connected"
    assert account["last_error_code"] is None

    # A sync during the outage must leave the account alone too.
    read_provider.fail_path = "/"
    sync = await client.post(
        f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf}
    )
    assert sync.status_code == 503
    assert (await client.get("/api/v1/cloud-accounts")).json()[0]["status"] == "connected"

    # An expired session, by contrast, is genuinely the account's problem.
    read_provider.fail_path = None
    read_provider.content_error = ProviderSessionError()
    expired = await client.get(f"/api/v1/files/{video_id}/stream/probe")
    assert expired.status_code == 401
    assert (await client.get("/api/v1/cloud-accounts")).json()[0]["status"] == "reauth_required"


async def test_stream_ends_cleanly_when_the_provider_dies_mid_body(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    """Headers are already sent once the body starts.

    Raising from the body cannot become an error status; Starlette reports
    "response already started" and logs a stack trace. The stream must simply
    end so the client can fall back to the probe endpoint.
    """
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]

    read_provider.content_error = ProviderUnavailableError()
    response = await client.get(f"/api/v1/files/{video_id}/stream")

    # The status was already committed before the provider failed.
    assert response.status_code == 200
    assert response.content == b""


async def test_stream_probe_classifies_provider_failures_and_tracks_account_health(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]

    healthy = await client.get(f"/api/v1/files/{video_id}/stream/probe")
    assert healthy.status_code == 204

    # An expired session must be reported as its own failure so the player can
    # offer a reconnect, and the account must be flagged for the library.
    read_provider.content_error = ProviderSessionError()
    expired = await client.get(f"/api/v1/files/{video_id}/stream/probe")
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "REAUTH_REQUIRED"
    accounts = await client.get("/api/v1/cloud-accounts")
    assert accounts.json()[0]["status"] == "reauth_required"
    assert accounts.json()[0]["last_error_code"] == "REAUTH_REQUIRED"

    read_provider.content_error = ProviderRateLimitError()
    throttled = await client.get(f"/api/v1/files/{video_id}/stream/probe")
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "RATE_LIMITED"
    assert (await client.get("/api/v1/cloud-accounts")).json()[0]["status"] == "degraded"

    # Recovering clears the flag so the library stops marking files unavailable.
    read_provider.content_error = None
    recovered = await client.get(f"/api/v1/files/{video_id}/stream/probe")
    assert recovered.status_code == 204
    restored = (await client.get("/api/v1/cloud-accounts")).json()[0]
    assert restored["status"] == "connected" and restored["last_error_code"] is None


async def test_playback_descriptor_reports_expired_session_instead_of_generic_failure(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]

    async def expired_probe(session: str, account_key: str, path: str) -> ProviderMediaInfo:
        del session, account_key, path
        raise ProviderSessionError

    read_provider.probe_media = expired_probe  # type: ignore[method-assign]
    response = await client.get(f"/api/v1/files/{video_id}/playback")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "REAUTH_REQUIRED"
    assert (await client.get("/api/v1/cloud-accounts")).json()[0]["status"] == "reauth_required"


async def test_thumbnail_is_cached_including_absence_and_supports_conditional_requests(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "kind": "file"}
    )
    items = {item["name"]: item["id"] for item in listing.json()["items"]}
    video_id, notes_id = items["My video.mp4"], items["Notes.txt"]

    first = await client.get(f"/api/v1/files/{video_id}/thumbnail")
    assert first.status_code == 200
    assert first.headers["content-type"] == "image/webp"
    assert first.headers["cache-control"] == "private, max-age=300, must-revalidate"
    assert "cookie" in first.headers["vary"].lower()
    assert first.headers["x-content-type-options"] == "nosniff"
    assert first.content == b"RIFF0000WEBPfake"
    assert read_provider.image_calls == [("/Media/My video.mp4", False)]

    # A second request must be served from cache without touching the provider.
    again = await client.get(f"/api/v1/files/{video_id}/thumbnail")
    assert again.status_code == 200 and len(read_provider.image_calls) == 1

    conditional = await client.get(
        f"/api/v1/files/{video_id}/thumbnail",
        headers={"If-None-Match": first.headers["etag"]},
    )
    assert conditional.status_code == 304 and conditional.content == b""

    # Files without a provider image return 404 and are not requested twice.
    missing = await client.get(f"/api/v1/files/{notes_id}/thumbnail")
    assert missing.status_code == 404
    assert await client.get(f"/api/v1/files/{notes_id}/thumbnail")
    assert read_provider.image_calls == [
        ("/Media/My video.mp4", False),
        ("/Media/Notes.txt", False),
    ]

    large = await client.get(f"/api/v1/files/{video_id}/thumbnail", params={"size": "large"})
    assert large.status_code == 200


async def test_playback_descriptor_progress_transcode_neighbors_and_subtitles(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    now = datetime(2026, 8, 14, tzinfo=UTC)
    read_provider.tree["/Media"].extend(
        [
            ProviderItem(
                "wmv-video",
                "Legacy.wmv",
                "/Media/Legacy.wmv",
                "/Media",
                False,
                20,
                now,
                "video/x-ms-wmv",
            ),
            ProviderItem(
                "second-video",
                "Zebra.mp4",
                "/Media/Zebra.mp4",
                "/Media",
                False,
                30,
                now,
                "video/mp4",
            ),
            ProviderItem(
                "sidecar",
                "Legacy.en.srt",
                "/Media/Legacy.en.srt",
                "/Media",
                False,
                40,
                now,
                "text/plain",
            ),
        ]
    )
    csrf, account_id = await setup_account(client)
    synced = await client.post(
        f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf}
    )
    assert synced.status_code == 200
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "kind": "file"}
    )
    items = {item["name"]: item for item in listing.json()["items"]}
    native_id = items["My video.mp4"]["id"]
    wmv_id = items["Legacy.wmv"]["id"]

    native = await client.get(f"/api/v1/files/{native_id}/playback")
    assert native.status_code == 200
    assert native.json()["mode"] == "native" and native.json()["seekable"] is True
    assert native.json()["diagnostic"]["video_codec"] == "h264"
    assert read_provider.probe_calls == ["/Media/My video.mp4"]
    assert (await client.get(f"/api/v1/files/{native_id}/playback")).status_code == 200
    assert read_provider.probe_calls == ["/Media/My video.mp4"]

    saved = await client.put(
        f"/api/v1/files/{native_id}/progress",
        headers={"X-CSRF-Token": csrf},
        json={"position_ms": 30_000, "duration_ms": 120_000, "completed": False},
    )
    assert saved.status_code == 204
    progress = await client.get(f"/api/v1/files/{native_id}/progress")
    assert progress.json()["position_ms"] == 30_000
    assert (await client.get(f"/api/v1/files/{native_id}/playback")).json()["progress"][
        "position_ms"
    ] == 30_000

    converted = await client.get(f"/api/v1/files/{wmv_id}/playback")
    assert converted.status_code == 200
    assert converted.json()["mode"] == "transcode" and converted.json()["seekable"] is False
    assert {track["source"] for track in converted.json()["subtitles"]} == {
        "embedded",
        "sidecar",
    }
    operation_id = "11111111-1111-1111-1111-111111111111"
    ranged = await client.get(
        f"/api/v1/files/{wmv_id}/transcode",
        params={"operation_id": operation_id},
        headers={"Range": "bytes=0-99"},
    )
    assert ranged.status_code == 416
    stream = await client.get(
        f"/api/v1/files/{wmv_id}/transcode", params={"operation_id": operation_id}
    )
    assert stream.status_code == 200 and stream.content == b"fragmented-mp4"
    assert "accept-ranges" not in stream.headers
    assert read_provider.transcode_calls == ["/Media/Legacy.wmv"]

    neighbors = await client.get(f"/api/v1/files/{wmv_id}/neighbors")
    assert neighbors.status_code == 200
    assert neighbors.json()["previous"] is None
    assert neighbors.json()["next"]["name"] == "My video.mp4"

    embedded = await client.get(f"/api/v1/files/{wmv_id}/subtitles/embedded:2")
    assert embedded.status_code == 200 and embedded.content.startswith(b"WEBVTT")
    sidecar_track = next(
        track for track in converted.json()["subtitles"] if track["source"] == "sidecar"
    )
    sidecar = await client.get(f"/api/v1/files/{wmv_id}/subtitles/{sidecar_track['track_key']}")
    assert sidecar.status_code == 200 and sidecar.content.startswith(b"WEBVTT")
    assert read_provider.subtitle_calls == [
        ("/Media/Legacy.wmv", 2),
        ("/Media/Legacy.en.srt", None),
    ]


async def test_unified_multi_account_listing_filters_and_validation(client: AsyncClient) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "unified-owner@example.test",
            "password": APP_PASSWORD,
            "display_name": "Unified owner",
        },
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        await other.post(
            "/api/v1/auth/register",
            json={
                "email": "unified-other@example.test",
                "password": APP_PASSWORD,
                "display_name": "Other owner",
            },
        )

    now = datetime.now(UTC)
    async with SessionFactory() as db:
        owner = await db.scalar(select(User).where(User.email == "unified-owner@example.test"))
        other_owner = await db.scalar(
            select(User).where(User.email == "unified-other@example.test")
        )
        assert owner is not None and other_owner is not None
        accounts = [
            CloudAccount(
                user_id=owner.id,
                provider="mega",
                display_name="Primary",
                provider_account_id="primary@example.test",
                status="connected",
                enabled=True,
            ),
            CloudAccount(
                user_id=owner.id,
                provider="mega",
                display_name="Archive",
                provider_account_id="archive@example.test",
                status="connected",
                enabled=True,
            ),
            CloudAccount(
                user_id=other_owner.id,
                provider="mega",
                display_name="Private",
                provider_account_id="private@example.test",
                status="connected",
                enabled=True,
            ),
        ]
        db.add_all(accounts)
        await db.flush()
        folders = [
            Folder(
                account_id=account.id,
                provider_folder_id=f"/{account.display_name}",
                parent_id=None,
                name=f"{account.display_name} folder",
                path_display=f"/{account.display_name}",
                provider_modified_at=now,
                last_seen_at=now,
                deleted_at=None,
            )
            for account in accounts
        ]
        db.add_all(folders)
        await db.flush()
        for index, (account, folder) in enumerate(zip(accounts, folders, strict=True)):
            for file_index in range(2):
                name = f"account-{index}-file-{file_index}.txt"
                db.add(
                    File(
                        account_id=account.id,
                        provider_file_id=f"/{folder.name}/{name}",
                        parent_folder_id=folder.id,
                        name=name,
                        path_display=f"/{folder.name}/{name}",
                        mime_type="text/plain",
                        extension="txt",
                        size_bytes=10,
                        media_type=None,
                        provider_modified_at=now,
                        last_seen_at=now,
                        deleted_at=None,
                    )
                )
        await db.commit()
        owner_ids = [str(accounts[0].id), str(accounts[1].id)]
        other_id = str(accounts[2].id)
        folder_id = str(folders[0].id)

    selected = await client.get(
        "/api/v1/files",
        params={"account_ids": ",".join(owner_ids), "flat": "true"},
    )
    assert selected.status_code == 200
    assert selected.json()["total"] == 6
    assert {item["account_display_name"] for item in selected.json()["items"]} == {
        "Primary",
        "Archive",
    }

    all_owned = await client.get("/api/v1/files", params={"flat": "true"})
    assert all_owned.status_code == 200 and all_owned.json()["total"] == 6
    assert all(item["account_id"] != other_id for item in all_owned.json()["items"])

    files_only = await client.get(
        "/api/v1/files",
        params={"account_ids": ",".join(owner_ids), "flat": "true", "kind": "file"},
    )
    assert files_only.json()["total"] == 4
    assert all(item["kind"] == "file" for item in files_only.json()["items"])
    folders_only = await client.get(
        "/api/v1/files",
        params={"account_ids": ",".join(owner_ids), "flat": "true", "kind": "folder"},
    )
    assert folders_only.json()["total"] == 2
    assert all(item["kind"] == "folder" for item in folders_only.json()["items"])

    search = await client.get(
        "/api/v1/files",
        params={"account_ids": ",".join(owner_ids), "q": "account-1-file"},
    )
    assert search.status_code == 200 and search.json()["total"] == 2
    assert {item["account_id"] for item in search.json()["items"]} == {owner_ids[1]}

    invalid_params = [
        {"account_ids": "not-a-uuid"},
        {"account_ids": f"{owner_ids[0]},{owner_ids[0]}"},
        {"account_id": owner_ids[0], "account_ids": owner_ids[1]},
        {"account_id": owner_ids[0], "flat": "true", "folder_id": folder_id},
    ]
    for params in invalid_params:
        assert (await client.get("/api/v1/files", params=params)).status_code == 422
    assert (
        await client.get("/api/v1/files", params={"account_ids": f"{owner_ids[0]},{other_id}"})
    ).status_code == 404


async def test_progress_cors_preflight_allows_put(client: AsyncClient) -> None:
    response = await client.options(
        "/api/v1/files/00000000-0000-0000-0000-000000000001/progress",
        headers={
            "Origin": "http://testserver",
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "content-type,x-csrf-token",
        },
    )
    assert response.status_code == 200
    assert "PUT" in response.headers["access-control-allow-methods"]


@pytest.mark.parametrize("name", ["वीडियो.mp4", "日本語.mp4", "café 🎬.mp4"])
async def test_unicode_download_names(
    client: AsyncClient, read_provider: ReadProvider, name: str
) -> None:
    csrf, account_id = await setup_account(client)
    read_provider.tree["/Media"][0] = replace(read_provider.tree["/Media"][0], name=name)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = (await client.get("/api/v1/files?flat=true&media_type=video")).json()
    response = await client.get(f"/api/v1/files/{listing['items'][0]['id']}/download")
    assert response.status_code == 200
    assert response.content == b"0123456789"
    assert "filename*=UTF-8''" in response.headers["content-disposition"]
    assert response.headers["content-disposition"].isascii()


@pytest.mark.parametrize("error", [ProviderNotFoundError(), ProviderUnsupportedMediaError()])
async def test_file_failure_does_not_degrade_account(
    client: AsyncClient,
    read_provider: ReadProvider,
    error: ProviderError,
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    video_id = (await client.get("/api/v1/files?flat=true&media_type=video")).json()["items"][0][
        "id"
    ]
    read_provider.content_error = error
    response = await client.get(f"/api/v1/files/{video_id}/stream/probe")
    assert response.json()["error"]["code"] == error.code
    assert (await client.get("/api/v1/cloud-accounts")).json()[0]["status"] == "connected"
    read_provider.content_error = None
    assert (await client.get(f"/api/v1/files/{video_id}/stream/probe")).status_code == 204


async def test_large_index_pagination_totals_newest_and_account_search(
    client: AsyncClient,
    read_provider: ReadProvider,
) -> None:
    _, account_id = await setup_account(client)
    now = datetime.now(UTC)
    async with SessionFactory() as db:
        db.add_all(
            [
                Folder(
                    account_id=UUID(account_id),
                    provider_folder_id=str(i),
                    name=f"Folder {i:04}",
                    path_display=f"/Folder {i}",
                    last_seen_at=now,
                )
                for i in range(501)
            ]
        )
        db.add_all(
            [
                File(
                    account_id=UUID(account_id),
                    provider_file_id=str(i),
                    name=f"File_{i:04}.mp4",
                    path_display=f"/File_{i:04}.mp4",
                    size_bytes=10,
                    media_type="video",
                    last_seen_at=now,
                    provider_modified_at=now + timedelta(seconds=i),
                )
                for i in range(501)
            ]
        )
        await db.commit()
    first = (await client.get("/api/v1/files?flat=true&limit=500")).json()
    second = (await client.get("/api/v1/files?flat=true&limit=500&offset=500")).json()
    last = (await client.get("/api/v1/files?flat=true&limit=500&offset=1000")).json()
    assert first["total"] == 1002 and first["total_bytes"] == 5010
    assert len({item["id"] for page in (first, second, last) for item in page["items"]}) == 1002
    assert second["items"][0]["kind"] == "folder" and second["items"][1]["kind"] == "file"
    newest = (await client.get("/api/v1/files?flat=true&kind=file&sort=newest&limit=1")).json()
    assert newest["items"][0]["name"] == "File_0500.mp4"
    account_search = (
        await client.get("/api/v1/files?flat=true&kind=file&q=MEGA&search_accounts=true")
    ).json()
    assert account_search["total"] == 501
    assert (await client.get("/api/v1/files?flat=true&q=%25")).json()["total"] == 0


async def test_thumbnail_refreshes_absence_and_changed_content(
    client: AsyncClient,
    read_provider: ReadProvider,
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    items = (await client.get("/api/v1/files?flat=true&kind=file")).json()["items"]
    notes_id = next(item["id"] for item in items if item["name"] == "Notes.txt")
    video_id = next(item["id"] for item in items if item["media_type"] == "video")
    assert (await client.get(f"/api/v1/files/{notes_id}/thumbnail")).status_code == 404
    async with SessionFactory() as db:
        cached = await db.get(FileThumbnail, (UUID(notes_id), "small"))
        assert cached is not None
        cached.fetched_at = datetime.now(UTC) - timedelta(minutes=6)
        await db.commit()
    read_provider.images["/Media/Notes.txt"] = ProviderImage(b"new-image", "image/png")
    assert (await client.get(f"/api/v1/files/{notes_id}/thumbnail")).content == b"new-image"
    original = await client.get(f"/api/v1/files/{video_id}/thumbnail")
    read_provider.tree["/Media"][0] = replace(read_provider.tree["/Media"][0], size_bytes=11)
    read_provider.images["/Media/My video.mp4"] = ProviderImage(b"RIFF0000WEBPnext", "image/webp")
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    refreshed = await client.get(
        f"/api/v1/files/{video_id}/thumbnail", headers={"If-None-Match": original.headers["etag"]}
    )
    assert refreshed.status_code == 200 and refreshed.headers["etag"] != original.headers["etag"]
