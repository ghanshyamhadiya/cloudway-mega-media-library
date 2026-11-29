"""A streaming response must not hold a database connection for its duration.

Streams, downloads and live conversion can run for hours. If the request's
session stayed open while the body was sent, a few concurrent viewers would
exhaust the connection pool and stall every other request.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_mega_provider
from app.db.session import get_db
from app.main import app
from tests.conftest import SessionFactory
from tests.test_files import ReadProvider, setup_account


class RecordingProvider(ReadProvider):
    def __init__(self, sessions_open: Callable[[], int]) -> None:
        super().__init__()
        self._sessions_open = sessions_open
        self.open_while_streaming: list[int] = []

    @asynccontextmanager
    async def content_stream(
        self,
        session: str,
        account_key: str,
        path: str,
        offset: int = 0,
        length: int | None = None,
    ) -> AsyncIterator[AsyncIterator[bytes]]:
        async def chunks() -> AsyncIterator[bytes]:
            self.open_while_streaming.append(self._sessions_open())
            yield b"x" * (length or 4)

        yield chunks()


@pytest.fixture
async def tracked() -> AsyncIterator[RecordingProvider]:
    open_sessions = 0

    async def counting_db() -> AsyncIterator[AsyncSession]:
        nonlocal open_sessions
        async with SessionFactory() as session:
            open_sessions += 1
            try:
                yield session
            finally:
                open_sessions -= 1

    provider = RecordingProvider(lambda: open_sessions)
    previous = app.dependency_overrides[get_db]
    app.dependency_overrides[get_db] = counting_db
    app.dependency_overrides[get_mega_provider] = lambda: provider
    yield provider
    app.dependency_overrides[get_db] = previous
    app.dependency_overrides.pop(get_mega_provider, None)


async def test_the_session_is_closed_before_a_stream_body_is_sent(
    client: AsyncClient, tracked: RecordingProvider
) -> None:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    listing = await client.get(
        "/api/v1/files", params={"account_id": account_id, "flat": "true", "media_type": "video"}
    )
    video_id = listing.json()["items"][0]["id"]

    stream = await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-3"})
    download = await client.get(f"/api/v1/files/{video_id}/download")

    assert stream.status_code == 206
    assert download.status_code == 200
    assert tracked.open_while_streaming == [0, 0]
