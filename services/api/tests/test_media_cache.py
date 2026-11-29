"""Storage-layer tests for the media cache.

A deliberately tiny chunk size (16 bytes) makes almost every operation cross a
chunk boundary, which is where storage bugs hide.
"""

import asyncio
import json
import os
import random
import uuid
from pathlib import Path

import pytest

from app.services.media_cache import (
    SIDECAR,
    CacheEntryClosedError,
    MediaCache,
    chunk_path,
)

CHUNK = 16


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def make_cache(root: Path, clock: Clock, *, max_bytes: int = 10_000) -> MediaCache:
    return MediaCache(root, max_bytes=max_bytes, chunk_bytes=CHUNK, idle_seconds=60, clock=clock)


def payload(size: int, seed: int = 0) -> bytes:
    rng = random.Random(seed)  # noqa: S311 - seeded for reproducible test data, not crypto
    return bytes(rng.randrange(256) for _ in range(size))


async def test_bytes_round_trip_exactly_across_chunk_boundaries(tmp_path: Path) -> None:
    # Written in shuffled, unaligned pieces, as a filler retargeted by seeks
    # would. Every read must return exactly the source bytes.
    cache = make_cache(tmp_path, Clock())
    source = payload(333, seed=7)
    entry = await cache.open(uuid.uuid4(), "fp", len(source))

    rng = random.Random(3)  # noqa: S311 - seeded for reproducible test data, not crypto
    cuts = sorted({0, len(source), *rng.sample(range(1, len(source)), 20)})
    pieces = list(zip(cuts, cuts[1:], strict=False))
    rng.shuffle(pieces)
    for start, end in pieces:
        await cache.write(entry, start, source[start:end])

    assert entry.extents == [(0, len(source))]
    for _ in range(200):
        start = rng.randrange(len(source))
        end = rng.randrange(start, len(source) + 1)
        assert await cache.read(entry, start, end) == source[start:end]


async def test_reading_uncached_bytes_is_refused(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    entry = await cache.open(uuid.uuid4(), "fp", 100)
    await cache.write(entry, 0, b"x" * 10)

    with pytest.raises(ValueError):
        await cache.read(entry, 0, 11)
    # Zero padding inside a chunk file must never pass for real data.
    await cache.write(entry, 40, b"y" * 4)
    with pytest.raises(ValueError):
        await cache.read(entry, 30, 44)


async def test_writes_outside_the_file_are_rejected(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    entry = await cache.open(uuid.uuid4(), "fp", 20)
    with pytest.raises(ValueError):
        await cache.write(entry, 15, b"x" * 10)
    with pytest.raises(ValueError):
        await cache.write(entry, -1, b"x")


async def test_disk_usage_counts_zero_padding_inside_a_chunk(tmp_path: Path) -> None:
    # A seek lands mid-chunk, so the chunk file is zero-filled up to that point.
    # The cap must count that real disk usage, not just the useful bytes.
    cache = make_cache(tmp_path, Clock())
    entry = await cache.open(uuid.uuid4(), "fp", 100)
    await cache.write(entry, 10, b"z" * 4)

    assert entry.cached_bytes == 4
    assert entry.disk_bytes == 14
    assert cache.total_bytes() == 14


async def test_a_changed_remote_file_invalidates_the_cached_bytes(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "old", 50)
    await cache.write(entry, 0, b"a" * 50)

    fresh = await cache.open(file_id, "new", 50)

    assert fresh is not entry
    assert entry.closed is True
    assert fresh.extents == []


async def test_releasing_the_last_viewer_deletes_an_unpinned_entry(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", 20)
    await cache.write(entry, 0, b"a" * 20)

    await cache.release(file_id)

    assert cache.get(file_id) is None
    assert not entry.directory.exists()


async def test_a_second_viewer_keeps_the_entry_alive(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    await cache.open(file_id, "fp", 20)
    await cache.open(file_id, "fp", 20)

    await cache.release(file_id)

    assert cache.get(file_id) is not None


async def test_a_pinned_entry_survives_release(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", 20)
    await cache.write(entry, 0, b"a" * 20)
    await cache.pin(file_id, True)

    await cache.release(file_id)

    assert cache.get(file_id) is entry
    assert entry.directory.exists()


async def test_writing_into_a_released_entry_is_refused(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", 20)
    await cache.release(file_id)

    with pytest.raises(CacheEntryClosedError):
        await cache.write(entry, 0, b"a")


async def idle_entry(cache: MediaCache, size: int) -> uuid.UUID:
    """An unpinned entry still on disk with no viewer: the only evictable kind.

    Releasing an unpinned entry deletes it immediately, so it is pinned across
    the release and unpinned afterwards to leave it idle but present.
    """
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", size)
    await cache.write(entry, 0, b"a" * size)
    await cache.pin(file_id, True)
    await cache.release(file_id)
    await cache.pin(file_id, False)
    return file_id


async def test_eviction_never_touches_pinned_or_open_entries(tmp_path: Path) -> None:
    # The protected entries are deliberately the oldest, so plain LRU would
    # pick them first. Only the youngest, idle one may go.
    clock = Clock()
    cache = make_cache(tmp_path, clock, max_bytes=48)

    pinned = uuid.uuid4()
    entry = await cache.open(pinned, "fp", 16)
    await cache.write(entry, 0, b"a" * 16)
    await cache.pin(pinned, True)
    await cache.release(pinned)
    clock.now += 10

    open_now = uuid.uuid4()
    entry = await cache.open(open_now, "fp", 16)
    await cache.write(entry, 0, b"a" * 16)
    clock.now += 10

    idle = await idle_entry(cache, 16)

    assert await cache.ensure_space(16, keep=frozenset()) is True
    assert cache.get(idle) is None
    assert cache.get(pinned) is not None, "a pinned entry was evicted"
    assert cache.get(open_now) is not None, "an entry with a viewer was evicted"


async def test_eviction_orders_strictly_by_last_access(tmp_path: Path) -> None:
    clock = Clock()
    cache = make_cache(tmp_path, clock, max_bytes=48)
    ids = []
    for _ in range(3):
        ids.append(await idle_entry(cache, 16))
        clock.now += 10

    assert await cache.ensure_space(16, keep=frozenset()) is True
    assert cache.get(ids[0]) is None, "the oldest entry should go first"
    assert cache.get(ids[1]) is not None
    assert cache.get(ids[2]) is not None


async def test_the_file_being_filled_is_never_evicted(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock(), max_bytes=16)
    file_id = await idle_entry(cache, 16)

    assert await cache.ensure_space(16, keep=frozenset({file_id})) is False
    assert cache.get(file_id) is not None


async def test_space_is_refused_when_pinned_data_alone_exceeds_the_cap(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock(), max_bytes=16)
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", 16)
    await cache.write(entry, 0, b"a" * 16)
    await cache.pin(file_id, True)

    assert await cache.ensure_space(1, keep=frozenset()) is False
    assert cache.get(file_id) is not None


async def test_startup_keeps_only_valid_pinned_entries(tmp_path: Path) -> None:
    clock = Clock()
    cache = make_cache(tmp_path, clock)
    source = payload(40, seed=1)

    kept_id = uuid.uuid4()
    kept = await cache.open(kept_id, "fp", len(source))
    await cache.write(kept, 0, source)
    await cache.pin(kept_id, True)

    session_id = uuid.uuid4()
    session = await cache.open(session_id, "fp", 10)
    await cache.write(session, 0, b"s" * 10)
    await cache.flush(session)

    (tmp_path / "not-a-uuid").mkdir()

    restarted = make_cache(tmp_path, clock)
    await restarted.purge_on_startup()

    restored = restarted.get(kept_id)
    assert restored is not None and restored.pinned
    assert restored.extents == [(0, len(source))]
    assert await restarted.read(restored, 0, len(source)) == source
    assert restarted.get(session_id) is None
    assert not (tmp_path / str(session_id)).exists()
    assert not (tmp_path / "not-a-uuid").exists()


async def test_a_corrupt_sidecar_is_discarded_rather_than_trusted(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", 20)
    await cache.write(entry, 0, b"a" * 20)
    await cache.pin(file_id, True)
    (entry.directory / SIDECAR).write_text("{not json", encoding="utf-8")

    restarted = make_cache(tmp_path, Clock())
    await restarted.purge_on_startup()

    assert restarted.get(file_id) is None
    assert not entry.directory.exists()


async def test_extents_claiming_missing_bytes_are_discarded(tmp_path: Path) -> None:
    # The dangerous corruption: a sidecar that promises bytes the chunk files do
    # not hold. Trusting it would serve zeros or garbage as video.
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", 40)
    await cache.write(entry, 0, b"a" * 40)
    await cache.pin(file_id, True)
    os.remove(chunk_path(entry.directory, 1))

    restarted = make_cache(tmp_path, Clock())
    await restarted.purge_on_startup()

    assert restarted.get(file_id) is None


async def test_a_sidecar_with_extents_beyond_the_file_is_discarded(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    file_id = uuid.uuid4()
    entry = await cache.open(file_id, "fp", 20)
    await cache.write(entry, 0, b"a" * 20)
    await cache.pin(file_id, True)
    sidecar = entry.directory / SIDECAR
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    data["extents"] = [[0, 999]]
    sidecar.write_text(json.dumps(data), encoding="utf-8")

    restarted = make_cache(tmp_path, Clock())
    await restarted.purge_on_startup()

    assert restarted.get(file_id) is None


async def test_idle_sweep_reclaims_entries_even_with_a_leaked_viewer(tmp_path: Path) -> None:
    # A closed tab never calls release, so its reference count leaks. The sweep
    # must reclaim by age alone or that media would sit on disk indefinitely.
    clock = Clock()
    cache = make_cache(tmp_path, clock)
    leaked = uuid.uuid4()
    await cache.open(leaked, "fp", 10)
    pinned = uuid.uuid4()
    await cache.open(pinned, "fp", 10)
    await cache.pin(pinned, True)

    clock.now += 30
    fresh = uuid.uuid4()
    await cache.open(fresh, "fp", 10)
    clock.now += 45  # leaked and pinned are now 75 s old; fresh is 45 s old

    assert await cache.sweep_idle() == 1
    assert cache.get(leaked) is None
    assert cache.get(pinned) is not None
    assert cache.get(fresh) is not None


async def test_a_waiter_wakes_when_its_bytes_are_written(tmp_path: Path) -> None:
    # The stream route waits on this for bytes the filler has not produced yet.
    cache = make_cache(tmp_path, Clock())
    entry = await cache.open(uuid.uuid4(), "fp", 32)

    async def wait_for_bytes() -> None:
        async with entry.changed:
            await entry.changed.wait_for(lambda: bool(entry.extents))

    waiter = asyncio.create_task(wait_for_bytes())
    await asyncio.sleep(0)
    assert not waiter.done()
    await cache.write(entry, 0, b"a" * 8)
    await asyncio.wait_for(waiter, timeout=2)


async def test_clear_can_spare_pinned_entries(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, Clock())
    pinned = uuid.uuid4()
    await cache.open(pinned, "fp", 10)
    await cache.pin(pinned, True)
    session = uuid.uuid4()
    await cache.open(session, "fp", 10)

    assert await cache.clear(include_pinned=False) == 1
    assert cache.get(pinned) is not None
    assert await cache.clear(include_pinned=True) == 1
    assert cache.entries() == []


def test_a_second_owner_of_the_cache_directory_is_refused(tmp_path: Path) -> None:
    from app.services.media_cache import CacheOwnedElsewhereError, DirectoryLock

    first = DirectoryLock(tmp_path)
    first.acquire()
    try:
        with pytest.raises(CacheOwnedElsewhereError):
            DirectoryLock(tmp_path).acquire()
    finally:
        first.release()
    # Released (or crashed) owners free the directory for the next process.
    second = DirectoryLock(tmp_path)
    second.acquire()
    second.release()
