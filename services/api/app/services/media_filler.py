"""Background filler: pulls a file from the provider into the media cache.

One filler per file makes one long sequential request at a time, rather than the
browser's thousands of small ranges. That is both faster and gentler on MEGAcmd,
and it is what lets playback read from disk instead of waiting on the provider.

The filler fills forward from the playhead. When it reaches the end of the file
it wraps round to fill what lies behind, so seeking backwards becomes instant
too. A seek outside the region being fetched retargets it; a request just ahead
of the fetch position simply waits, because those bytes are about to arrive.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable

from app.providers.base import ProviderError, ReadContentProvider
from app.services import media_extents, throughput
from app.services.media_cache import CacheEntry, CacheEntryClosedError, MediaCache

logger = logging.getLogger("app.media_filler")

# Disk space is admitted against the cache cap in steps of this size, so a fill
# never overshoots the cap by more than one window.
FETCH_WINDOW_BYTES = 32 * 1024 * 1024
# One provider request covers at most this much. Every request pays a provider
# setup delay (0.3-7 s measured) before its first byte, during which nothing is
# cached, so one long request per gap beats a new request per window. A retarget
# still abandons it promptly: the fetch loop checks for one after every chunk.
FETCH_SPAN_BYTES = 256 * 1024 * 1024
# A request this close ahead of the fetch position just waits; the bytes are on
# their way, and restarting the request would only cost a new connection.
RETARGET_SLACK_BYTES = 8 * 1024 * 1024
MAX_BACKOFF_SECONDS = 30.0
MAX_CONSECUTIVE_FAILURES = 6
# How often an idle filler re-checks whether its entry was closed.
IDLE_POLL_SECONDS = 5.0
THROUGHPUT_SAMPLE_BYTES = 4 * 1024 * 1024

SessionFactory = Callable[[], str]


class Filler:
    def __init__(
        self,
        cache: MediaCache,
        entry: CacheEntry,
        provider: ReadContentProvider,
        account_id: uuid.UUID,
        path: str,
        session_factory: SessionFactory,
    ) -> None:
        self.cache = cache
        self.entry = entry
        self._provider = provider
        self._account_id = account_id
        self._path = path
        self._session_factory = session_factory
        self.target = 0
        # Where the viewer intends to play. Range requests retarget the filler
        # for whatever the browser needs right now, which includes the MP4 index
        # at the tail of a non-faststart file; the anchor makes sure that after
        # such a detour the filler returns to the playback position, not byte 0.
        self.anchor = 0
        # Where the active fetch is currently writing, or None between fetches.
        self.position: int | None = None
        self.failed = False
        self.stalled_on_space = False
        self._retarget = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._fetch_task: asyncio.Task[int] | None = None
        self._reading = False

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.active:
            return
        self.failed = False
        self._task = asyncio.create_task(self._run(), name=f"media-filler-{self.entry.file_id}")

    def request(self, offset: int) -> None:
        """Asks for bytes from ``offset``; a no-op when they are already cached."""
        if media_extents.covers(self.entry.extents, offset, offset + 1):
            return
        self.target = offset
        position = self.position
        if position is None or not position <= offset < position + RETARGET_SLACK_BYTES:
            self._retarget.set()
            # A seek should not wait for a stalled, obsolete network read.
            # Let disk writes and provider teardown finish normally.
            if self._reading and self._fetch_task and not self._fetch_task.cancelling():
                self._fetch_task.cancel()
        # A filler that finished or gave up can be revived by a new request, so
        # a transient provider outage heals as soon as playback asks again.
        if not self.active:
            self.start()

    def prioritise(self, offset: int) -> None:
        """Marks ``offset`` as the playback position and fills from it."""
        self.anchor = offset
        # A cached resume point can still have a hole immediately ahead.
        gap = media_extents.first_gap(self.entry.extents, offset, self.entry.size)
        if gap is not None:
            self.request(gap[0])

    async def stop(self) -> None:
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _run(self) -> None:
        failures = 0
        cursor = self.target
        entry = self.entry
        while not entry.closed:
            if self._retarget.is_set():
                self._retarget.clear()
                cursor = self.target
            gap = media_extents.first_gap(entry.extents, cursor, entry.size)
            if gap is None:
                # Everything ahead of the cursor is cached. The playback anchor
                # comes next; only then what lies behind it, so seeking
                # backwards becomes instant too. An anchor gap implies the
                # anchor is behind the cursor, so this cannot loop.
                if media_extents.first_gap(entry.extents, self.anchor, entry.size) is not None:
                    cursor = self.anchor
                    continue
                if cursor > 0:
                    cursor = 0
                    continue
                return
            start, end = gap
            fetch_end = min(end, start + FETCH_SPAN_BYTES)
            if not await self._admit(min(fetch_end - start, FETCH_WINDOW_BYTES)):
                # Full of pinned or in-use data. Wait for a seek or a release
                # rather than spinning; the stream route falls back meanwhile.
                self.stalled_on_space = True
                await self._wait_for_retarget(IDLE_POLL_SECONDS)
                continue
            self.stalled_on_space = False
            if self._retarget.is_set():
                continue
            code: str | None = None
            self.position = start
            self._fetch_task = asyncio.create_task(self._fetch(start, fetch_end))
            try:
                written = await self._fetch_task
            except asyncio.CancelledError:
                # Only an explicitly superseded fetch can be retried. Shutdown
                # and cache release cancel the parent too and must propagate.
                if not self._retarget.is_set() or (self._task and self._task.cancelling()):
                    raise
                failures = 0
                continue
            except CacheEntryClosedError:
                return
            except ProviderError as exc:
                written = 0
                code = exc.code
            finally:
                self._fetch_task = None
                self.position = None
                self._reading = False
            # An empty answer with no error would otherwise re-request the same
            # range forever, so it counts as a failure and backs off too.
            if code is not None or (written == 0 and not self._retarget.is_set()):
                failures += 1
                logger.warning(
                    "media_filler_fetch_failed",
                    extra={
                        "provider_code": code or "EMPTY_RESPONSE",
                        "file_id": str(entry.file_id),
                        "failures": failures,
                    },
                )
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    self.failed = True
                    return
                await self._wait_for_retarget(min(2.0**failures, MAX_BACKOFF_SECONDS))
                continue
            failures = 0
            if not self._retarget.is_set():
                cursor = start + written

    async def _admit(self, byte_count: int) -> bool:
        return await self.cache.ensure_space(byte_count, frozenset({self.entry.file_id}))

    async def _wait_for_retarget(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._retarget.wait(), timeout=seconds)
        except TimeoutError:
            pass

    async def _fetch(self, start: int, end: int) -> int:
        if self._retarget.is_set():
            return 0
        entry = self.entry
        session = self._session_factory()
        # Throughput is sampled every few MiB, not once per window: a window
        # takes 10-25 s at MEGA's rate, and the player needs a figure to plan
        # its start within seconds of opening. The first sample of each fetch
        # carries that request's setup time, so the figure stays realistic.
        mark_time = time.monotonic()
        mark_bytes = 0
        written = 0
        # The caller admitted the first window; each later one is admitted as
        # the fetch reaches it. Ending early when the cap is full is safe: the
        # run loop sees the remaining gap and waits for space.
        admitted = min(end, start + FETCH_WINDOW_BYTES)
        try:
            self._reading = True
            async with self._provider.content_stream(
                session, str(self._account_id), self._path, start, end - start
            ) as chunks:
                async for chunk in chunks:
                    self._reading = False
                    if entry.closed:
                        raise CacheEntryClosedError(str(entry.file_id))
                    # Never write past the window, whatever the provider sends.
                    piece = chunk[: end - (start + written)]
                    if piece:
                        await self.cache.write(entry, start + written, piece)
                        written += len(piece)
                        self.position = start + written
                    if written - mark_bytes >= THROUGHPUT_SAMPLE_BYTES:
                        now = time.monotonic()
                        throughput.record(self._account_id, written - mark_bytes, now - mark_time)
                        mark_time, mark_bytes = now, written
                    if start + written >= end or self._retarget.is_set():
                        break
                    if start + written >= admitted:
                        step = min(end, admitted + FETCH_WINDOW_BYTES) - admitted
                        if not await self._admit(step):
                            break
                        admitted += step
                    if self._retarget.is_set():
                        break
                    self._reading = True
                self._reading = False
        finally:
            session = ""
            self.position = None
            throughput.record(self._account_id, written - mark_bytes, time.monotonic() - mark_time)
        return written


_fillers: dict[uuid.UUID, Filler] = {}


def filler_for(file_id: uuid.UUID) -> Filler | None:
    return _fillers.get(file_id)


def active_count() -> int:
    return sum(1 for filler in _fillers.values() if filler.active)


def ensure_filler(
    cache: MediaCache,
    entry: CacheEntry,
    provider: ReadContentProvider,
    account_id: uuid.UUID,
    path: str,
    session_factory: SessionFactory,
) -> Filler:
    """Returns the running filler for an entry, starting one if needed.

    An entry replaced by a fingerprint change gets a fresh filler; the old one
    notices its entry is closed and exits on its own.
    """
    existing = _fillers.get(entry.file_id)
    if existing is not None and existing.entry is entry:
        return existing
    filler = Filler(cache, entry, provider, account_id, path, session_factory)
    _fillers[entry.file_id] = filler
    return filler


async def stop_filler(file_id: uuid.UUID) -> None:
    filler = _fillers.pop(file_id, None)
    if filler is not None:
        await filler.stop()


async def stop_all_fillers() -> None:
    for file_id in list(_fillers):
        await stop_filler(file_id)


async def reap_closed_fillers() -> None:
    """Drops fillers whose entry was evicted, released or swept."""
    for file_id, filler in list(_fillers.items()):
        if filler.entry.closed:
            await stop_filler(file_id)
