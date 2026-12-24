"""End-to-end tests for serving playback from the media cache.

The cache may answer a range request with fewer bytes than asked for, which is
legal for a 206 and is how a browser's media element is fed. The core check
therefore mimics the browser: follow each Content-Range until the whole file is
read, and compare the result byte-for-byte with the source.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_mega_provider
from app.api.v1 import files as files_api
from app.core.config import get_settings
from app.main import app
from app.services import media_cache, media_filler, throughput
from app.services.media_cache import MediaCache
from tests.test_cloud_accounts import APP_PASSWORD
from tests.test_files import ReadProvider, setup_account

SIZE = 5_000


class CachingProvider(ReadProvider):
    """Serves real offsets of a larger file, with optional latency."""

    def __init__(self) -> None:
        super().__init__()
        self.source = bytes((index * 7 + 3) % 256 for index in range(SIZE))
        self.tree["/Media"][0] = replace(self.tree["/Media"][0], size_bytes=SIZE)
        self.first_chunk_delay = 0.0
        self.chunk_delay = 0.0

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
        end = SIZE if length is None else offset + length
        data = self.source[offset:end]

        async def chunks() -> AsyncIterator[bytes]:
            await asyncio.sleep(self.first_chunk_delay)
            for index in range(0, len(data), 97):
                await asyncio.sleep(self.chunk_delay)
                yield data[index : index + 97]

        yield chunks()


@pytest.fixture
async def provider() -> AsyncIterator[CachingProvider]:
    value = CachingProvider()
    app.dependency_overrides[get_mega_provider] = lambda: value
    yield value
    app.dependency_overrides.pop(get_mega_provider, None)


@pytest.fixture
async def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MediaCache]:
    # Small windows and chunks so a 5 KB file exercises every boundary.
    value = MediaCache(tmp_path, max_bytes=1_000_000, chunk_bytes=64, idle_seconds=600)
    monkeypatch.setattr(media_cache, "_cache", value)
    monkeypatch.setattr(get_settings(), "media_cache_enabled", True)
    monkeypatch.setattr(media_filler, "FETCH_WINDOW_BYTES", 1_000)
    monkeypatch.setattr(media_filler, "FETCH_SPAN_BYTES", 3_000)
    monkeypatch.setattr(media_filler, "RETARGET_SLACK_BYTES", 200)
    monkeypatch.setattr(files_api, "CACHE_SERVE_MAX_BYTES", 1_500)
    yield value
    await media_filler.stop_all_fillers()


async def video(client: AsyncClient) -> tuple[str, str]:
    csrf, account_id = await setup_account(client)
    await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf})
    found = await client.get(
        "/api/v1/files", params={"account_id": account_id, "q": "video", "media_type": "video"}
    )
    return csrf, found.json()["items"][0]["id"]


async def eventually(condition: Callable[[], bool], timeout_polls: int = 250) -> None:
    """Polls state owned by a background filler, 20 ms per poll."""
    for _ in range(timeout_polls):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition was not met in time")


async def read_like_a_browser(client: AsyncClient, video_id: str, start: int = 0) -> bytes:
    received = b""
    position = start
    while position < SIZE:
        response = await client.get(
            f"/api/v1/files/{video_id}/stream", headers={"Range": f"bytes={position}-"}
        )
        assert response.status_code == 206
        assert response.headers["x-cloudway-cache"] == "hit"
        first, last = response.headers["content-range"].split(" ")[1].split("/")[0].split("-")
        assert int(first) == position
        # The declared length must match the body exactly: this is the promise
        # the direct proxy could break when its upstream fell short.
        assert int(response.headers["content-length"]) == len(response.content)
        assert int(last) - int(first) + 1 == len(response.content)
        received += response.content
        position = int(last) + 1
    return received


async def test_a_browser_reading_through_the_cache_gets_the_exact_file(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)

    assert await read_like_a_browser(client, video_id) == provider.source


async def test_responses_never_exceed_the_serve_window(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    first = await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-"})
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)
    again = await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-"})

    assert 0 < len(first.content) <= 1_500
    assert len(again.content) == 1_500


async def test_a_bounded_range_is_answered_exactly(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    response = await client.get(
        f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=130-199"}
    )

    assert response.status_code == 206
    assert response.content == provider.source[130:200]
    assert response.headers["content-range"] == f"bytes 130-199/{SIZE}"


async def test_registered_viewer_shares_opening_bytes_with_descriptor(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider.source = b"\x00\x00\x00\x20ftypisom" + provider.source[12:]
    monkeypatch.setattr(files_api, "schedule_background_probe", lambda *_: None)
    csrf, video_id = await video(client)
    url = f"/api/v1/files/{video_id}"
    await client.post(f"{url}/cache/open", headers={"X-CSRF-Token": csrf})
    first = await client.get(f"{url}/playback")
    assert first.json()["provisional"]
    assert (await client.get(f"{url}/playback")).json()["provisional"]
    response = await client.get(f"{url}/stream", headers={"Range": "bytes=0-11"})
    assert response.content == provider.source[:12]
    assert response.headers["x-cloudway-cache"] == "hit"
    assert [offset for offset, _ in provider.stream_calls].count(0) == 1


async def test_duplicate_requests_during_setup_do_not_restart_download(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    provider.first_chunk_delay = 0.15
    csrf, video_id = await video(client)
    url = f"/api/v1/files/{video_id}"
    await client.post(f"{url}/cache/prefetch", json={"offset": 0}, headers={"X-CSRF-Token": csrf})
    await eventually(lambda: bool(provider.stream_calls))
    response = await client.get(f"{url}/stream", headers={"Range": "bytes=0-9"})
    assert response.content == provider.source[:10]
    await eventually(lambda: cache.entries()[0].cached_bytes >= 1000)
    assert provider.stream_calls[0] == (0, 3000)
    assert all(offset >= 3000 for offset, _ in provider.stream_calls[1:])


async def test_far_seek_interrupts_pending_provider_read(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    provider.first_chunk_delay = 60
    csrf, video_id = await video(client)
    url = f"/api/v1/files/{video_id}"
    await client.post(f"{url}/cache/prefetch", json={"offset": 0}, headers={"X-CSRF-Token": csrf})
    await eventually(lambda: bool(provider.stream_calls))
    provider.first_chunk_delay = 0
    async with asyncio.timeout(3):
        response = await client.get(f"{url}/stream", headers={"Range": "bytes=4200-4210"})
    assert response.content == provider.source[4200:4211]
    assert response.headers["x-cloudway-cache"] == "hit"
    assert provider.stream_calls[1][0] == 4200


async def test_prefetch_resumes_at_first_hole_after_cached_target(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    url = f"/api/v1/files/{video_id}"
    headers = {"X-CSRF-Token": csrf}
    await client.post(f"{url}/cache/open", headers=headers)
    await cache.write(cache.entries()[0], 1000, provider.source[1000:1500])
    await client.post(f"{url}/cache/prefetch", json={"offset": 1100}, headers=headers)
    await eventually(lambda: bool(provider.stream_calls))
    assert provider.stream_calls[0][0] == 1500


async def test_a_seek_retargets_the_filler_to_the_new_position(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    provider.chunk_delay = 0.01
    _, video_id = await video(client)
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-99"})

    seek = await client.get(
        f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=4200-4299"}
    )

    # While the filler is still arriving, the answer may be a prefix of the
    # range (legal for a 206; the browser asks for the rest). It must still be
    # the right bytes at the right offset.
    assert seek.headers["content-range"].startswith("bytes 4200-")
    assert 0 < len(seek.content) <= 100
    assert seek.content == provider.source[4200 : 4200 + len(seek.content)]
    # A fetch was started at the seek target rather than the filler grinding
    # through everything before it.
    assert any(offset == 4200 for offset, _ in provider.stream_calls)


async def test_a_fully_cached_file_plays_without_touching_the_provider(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-9"})
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)
    calls = len(provider.stream_calls)

    assert await read_like_a_browser(client, video_id) == provider.source
    assert await read_like_a_browser(client, video_id, start=3_333) == provider.source[3_333:]
    assert len(provider.stream_calls) == calls


async def test_the_filler_wraps_to_cache_what_lies_behind_the_playhead(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=3000-3009"})

    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)
    assert cache.entries()[0].extents == [(0, SIZE)]


async def test_a_slow_filler_falls_back_to_the_direct_proxy(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(files_api, "CACHE_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(files_api, "CACHE_MAX_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(files_api, "CACHE_WAIT_POLL_SECONDS", 0.05)
    provider.first_chunk_delay = 0.6
    _, video_id = await video(client)

    response = await client.get(
        f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=10-19"}
    )

    # Correct bytes, just not from the cache: playback is never blocked on it.
    assert response.status_code == 206
    assert response.content == provider.source[10:20]
    assert "x-cloudway-cache" not in response.headers


async def test_releasing_the_last_viewer_deletes_the_cached_media(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    headers = {"X-CSRF-Token": csrf}
    opened = await client.post(f"/api/v1/files/{video_id}/cache/open", headers=headers)
    assert opened.status_code == 200
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-9"})
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)
    directory = cache.entries()[0].directory

    released = await client.post(f"/api/v1/files/{video_id}/cache/release", headers=headers)

    assert released.status_code == 204
    assert cache.entries() == []
    assert not directory.exists()
    status = (await client.get(f"/api/v1/files/{video_id}/cache")).json()
    assert status["cached_bytes"] == 0 and status["filling"] is False


async def test_range_requests_do_not_count_as_viewers(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    # A player issues dozens of range requests; if each held a reference, the
    # single release on close could never bring the count to zero.
    csrf, video_id = await video(client)
    headers = {"X-CSRF-Token": csrf}
    await client.post(f"/api/v1/files/{video_id}/cache/open", headers=headers)
    for start in (0, 100, 200, 300):
        await client.get(
            f"/api/v1/files/{video_id}/stream", headers={"Range": f"bytes={start}-{start + 9}"}
        )

    assert cache.entries()[0].refcount == 1
    await client.post(f"/api/v1/files/{video_id}/cache/release", headers=headers)
    assert cache.entries() == []


async def test_keep_offline_caches_the_whole_file_and_survives_close(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    headers = {"X-CSRF-Token": csrf}

    pinned = await client.post(f"/api/v1/files/{video_id}/cache/pin", headers=headers)
    assert pinned.status_code == 200 and pinned.json()["pinned"] is True
    # No playback at all: pinning alone must fetch the file.
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)

    await client.post(f"/api/v1/files/{video_id}/cache/open", headers=headers)
    await client.post(f"/api/v1/files/{video_id}/cache/release", headers=headers)
    status = (await client.get(f"/api/v1/files/{video_id}/cache")).json()
    assert status["pinned"] is True and status["cached_bytes"] == SIZE
    assert status["extents"] == [[0, SIZE]]

    unpinned = await client.delete(f"/api/v1/files/{video_id}/cache/pin", headers=headers)
    assert unpinned.json()["cached_bytes"] == 0
    assert cache.entries() == []


async def test_summary_and_clear_respect_pins(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    headers = {"X-CSRF-Token": csrf}
    await client.post(f"/api/v1/files/{video_id}/cache/pin", headers=headers)
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)

    summary = (await client.get("/api/v1/cache")).json()
    assert summary["max_bytes"] == 1_000_000
    assert [entry["file_id"] for entry in summary["entries"]] == [video_id]
    assert summary["total_bytes"] >= SIZE

    await client.delete("/api/v1/cache", headers=headers)
    assert len(cache.entries()) == 1, "a plain clear must spare Keep offline files"
    await client.delete("/api/v1/cache", headers=headers, params={"include_pinned": "true"})
    assert cache.entries() == []


async def test_cache_endpoints_are_scoped_to_the_owner(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    await client.post(f"/api/v1/files/{video_id}/cache/pin", headers={"X-CSRF-Token": csrf})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        registered = await other.post(
            "/api/v1/auth/register",
            json={
                "email": "cache-intruder@example.test",
                "password": APP_PASSWORD,
                "display_name": "Intruder",
            },
        )
        other_headers = {"X-CSRF-Token": registered.cookies["multi_csrf"]}
        assert (await other.get(f"/api/v1/files/{video_id}/cache")).status_code == 404
        for method, suffix in (
            ("POST", "/open"),
            ("POST", "/release"),
            ("POST", "/pin"),
            ("POST", "/prefetch"),
            ("DELETE", "/pin"),
            ("DELETE", ""),
        ):
            response = await other.request(
                method,
                f"/api/v1/files/{video_id}/cache{suffix}",
                headers=other_headers,
                json={"offset": 0},
            )
            assert response.status_code == 404, f"{method} cache{suffix} leaked"
        # The cache is process-wide; another user's summary must not list it.
        assert (await other.get("/api/v1/cache")).json()["entries"] == []
        await other.delete(
            "/api/v1/cache", headers=other_headers, params={"include_pinned": "true"}
        )

    assert len(cache.entries()) == 1, "another user's clear removed this user's media"


async def test_prefetch_fills_from_the_resume_position_before_playback(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf, video_id = await video(client)
    # Capture the first committed extent before the filler can wrap to byte 0.
    write = cache.write
    first_start: int | None = None

    async def record_write(entry: media_cache.CacheEntry, offset: int, data: bytes) -> None:
        nonlocal first_start
        await write(entry, offset, data)
        if first_start is None:
            first_start = entry.extents[0][0]

    monkeypatch.setattr(cache, "write", record_write)

    response = await client.post(
        f"/api/v1/files/{video_id}/cache/prefetch",
        headers={"X-CSRF-Token": csrf},
        json={"offset": 3_000},
    )

    assert response.status_code == 200
    await eventually(lambda: bool(provider.stream_calls))
    assert provider.stream_calls[0][0] == 3_000, "the first fetch must start at the resume point"
    await eventually(lambda: cache.entries()[0].cached_bytes >= 500)
    assert first_start == 3_000
    assert await cache.read(cache.entries()[0], 3_000, 3_500) == provider.source[3_000:3_500]


async def test_the_filler_returns_to_the_playback_anchor_after_a_detour(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    # A non-faststart MP4 keeps its index at the end, so the browser reads the
    # tail before it can play. After that detour the filler must go back to the
    # viewer's position, not to byte 0.
    provider.chunk_delay = 0.01
    csrf, video_id = await video(client)
    await client.post(
        f"/api/v1/files/{video_id}/cache/prefetch",
        headers={"X-CSRF-Token": csrf},
        json={"offset": 2_000},
    )
    await eventually(lambda: bool(provider.stream_calls))
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=4900-"})
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE, timeout_polls=1000)

    tail = next(i for i, (offset, _) in enumerate(provider.stream_calls) if offset == 4_900)
    after = provider.stream_calls[tail + 1][0]
    assert 2_000 <= after < 4_900, f"after the tail the filler went to {after}, not the anchor"


async def test_throughput_is_sampled_before_the_first_window_completes(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The player plans its start from this figure within seconds of opening; a
    # figure that only appeared once a whole window finished would be too late.
    monkeypatch.setattr(media_filler, "THROUGHPUT_SAMPLE_BYTES", 300)
    monkeypatch.setattr(throughput, "MIN_SAMPLE_BYTES", 0)
    monkeypatch.setattr(throughput, "MIN_SAMPLE_SECONDS", 0)
    provider.chunk_delay = 0.1
    _, video_id = await video(client)
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-9"})

    for _ in range(250):
        status = (await client.get(f"/api/v1/files/{video_id}/cache")).json()
        if status["throughput_bytes_per_second"] is not None:
            break
        await asyncio.sleep(0.02)

    assert status["throughput_bytes_per_second"] is not None
    assert status["cached_bytes"] < 1_000, "the figure only appeared after the window ended"


async def test_prefetch_beyond_the_end_is_refused(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    response = await client.post(
        f"/api/v1/files/{video_id}/cache/prefetch",
        headers={"X-CSRF-Token": csrf},
        json={"offset": SIZE},
    )
    assert response.status_code == 416


async def test_cache_mutations_require_csrf(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    for suffix in ("/open", "/release", "/pin", "/prefetch"):
        response = await client.post(f"/api/v1/files/{video_id}/cache{suffix}", json={"offset": 0})
        assert response.status_code == 403


async def test_opening_is_refused_while_the_cache_is_disabled(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "media_cache_enabled", False)
    csrf, video_id = await video(client)

    response = await client.post(
        f"/api/v1/files/{video_id}/cache/open", headers={"X-CSRF-Token": csrf}
    )

    assert response.status_code == 503


async def test_opening_the_player_starts_filling_before_the_first_range(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)

    playback = await client.get(f"/api/v1/files/{video_id}/playback")

    assert playback.status_code == 200
    assert playback.json()["mode"] == "native"
    # The filler is already running, so the media element's first range does
    # not pay a second provider setup after the descriptor's own.
    await eventually(lambda: bool(cache.entries()) and cache.entries()[0].cached_bytes > 0)
    assert cache.entries()[0].refcount == 0


async def test_a_repeated_descriptor_poll_does_not_drag_the_filler_back(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    await client.get(f"/api/v1/files/{video_id}/playback")
    await client.post(
        f"/api/v1/files/{video_id}/cache/prefetch",
        json={"offset": 3_000},
        headers={"X-CSRF-Token": csrf},
    )
    filler = media_filler.filler_for(cache.entries()[0].file_id)
    assert filler is not None and filler.anchor == 3_000

    await client.get(f"/api/v1/files/{video_id}/playback")

    assert filler.target == 3_000
    assert filler.anchor == 3_000


async def test_a_failed_descriptor_abandons_the_warm_start(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    from app.providers.base import ProviderUnavailableError

    _, video_id = await video(client)

    async def failing_probe(session: str, account_key: str, path: str) -> object:
        raise ProviderUnavailableError

    provider.probe_media = failing_probe  # type: ignore[assignment,method-assign]

    response = await client.get(f"/api/v1/files/{video_id}/playback")

    assert response.status_code == 503
    assert cache.entries() == []


async def test_a_kept_offline_file_downloads_from_disk(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    await client.post(f"/api/v1/files/{video_id}/cache/pin", headers={"X-CSRF-Token": csrf})
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)
    provider.stream_calls.clear()

    full = await client.get(f"/api/v1/files/{video_id}/download")
    ranged = await client.get(
        f"/api/v1/files/{video_id}/download", headers={"Range": "bytes=100-199"}
    )

    assert full.status_code == 200
    assert full.content == provider.source
    assert full.headers["x-cloudway-cache"] == "hit"
    assert ranged.status_code == 206
    assert ranged.content == provider.source[100:200]
    assert provider.stream_calls == []


async def test_a_partly_cached_download_still_reads_from_the_provider(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    provider.chunk_delay = 0.05
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-99"})
    await media_filler.stop_all_fillers()
    assert 0 < cache.entries()[0].cached_bytes < SIZE
    provider.chunk_delay = 0.0
    provider.stream_calls.clear()

    response = await client.get(f"/api/v1/files/{video_id}/download")

    assert response.content == provider.source
    assert "x-cloudway-cache" not in response.headers
    assert provider.stream_calls == [(0, None)]


async def test_a_filler_heading_for_the_offset_is_waited_for_past_the_soft_limit(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A direct proxy would compete with the filler for the account's capped
    # throughput, so a filler already fetching towards the offset is preferred.
    monkeypatch.setattr(files_api, "CACHE_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(files_api, "CACHE_WAIT_POLL_SECONDS", 0.05)
    provider.first_chunk_delay = 0.4
    _, video_id = await video(client)

    response = await client.get(
        f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=10-19"}
    )

    assert response.headers["x-cloudway-cache"] == "hit"
    assert response.content == provider.source[10:20]
    assert len(provider.stream_calls) == 1, "no competing direct request was opened"


async def test_a_full_cache_falls_back_without_waiting(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cache, "_max_bytes", 10)
    monkeypatch.setattr(files_api, "CACHE_WAIT_POLL_SECONDS", 0.05)
    _, video_id = await video(client)

    started = asyncio.get_running_loop().time()
    response = await client.get(
        f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=10-19"}
    )

    assert response.content == provider.source[10:20]
    assert "x-cloudway-cache" not in response.headers
    assert asyncio.get_running_loop().time() - started < 5, "waited for a filler that cannot run"


async def test_one_provider_request_spans_several_admission_windows(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    await client.get(f"/api/v1/files/{video_id}/stream", headers={"Range": "bytes=0-9"})
    await eventually(lambda: cache.entries()[0].cached_bytes == SIZE)

    # Span 3,000 with 1,000-byte admission windows: 5,000 bytes take two
    # requests, not five, so the provider's setup delay is paid twice.
    assert provider.stream_calls[:2] == [(0, 3_000), (3_000, 2_000)]
