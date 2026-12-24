"""Session-scoped disk cache for streamed media.

MEGA delivers roughly 0.5 MB/s for these accounts while the local link does
8 MB/s, so proxying every browser range request straight to the provider makes
each stall a live provider fetch. This cache lets the browser read from disk
while a single background filler (see the stream route) pulls from the provider
sequentially, which is the access pattern it serves best.

Storage is one directory per file holding fixed-size chunk files plus a
``meta.json`` sidecar. Chunk files rather than one sparse file, because NTFS does
not create sparse files by default: extending a 22 GB file would reserve 22 GB
of disk immediately. Writing mid-chunk zero-fills at most one chunk, a bounded
cost. Which bytes are real is decided solely by the extents in the sidecar,
never by the presence of a file, so zero padding is never served as video.

Entries are session-only by default: released entries are deleted unless pinned
("Keep offline"). An idle sweep reclaims entries whose viewer vanished without
releasing, such as a closed tab.
"""

import asyncio
import json
import logging
import os
import shutil
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

import anyio

from app.core.config import get_settings
from app.services import media_extents
from app.services.media_extents import Extent

logger = logging.getLogger("app.media_cache")

SIDECAR = "meta.json"
SIDECAR_VERSION = 1
# Persisting the sidecar on every write would mean a disk write per 64 KiB. A
# crash inside the interval only loses the record of recent bytes, never claims
# bytes that are not there, because extents are persisted after the data.
PERSIST_INTERVAL_SECONDS = 1.0


class CacheError(Exception):
    """Base class for cache failures the stream route falls back from."""


class CacheEntryClosedError(CacheError):
    """The entry was released or evicted while a writer still held it."""


class CacheCorruptionError(CacheError):
    """A chunk file holds fewer bytes than the extents claim."""


class CacheOwnedElsewhereError(RuntimeError):
    """Another process already owns this cache directory."""


LOCK_FILE = ".owner.lock"


class DirectoryLock:
    """An exclusive, process-lifetime lock on the cache directory.

    Cache state (entries, reference counts, fillers) lives in one process's
    memory, and startup purges every unpinned entry. A second API process on the
    same directory would delete media the first is still serving, so it must
    refuse to start instead. The operating system drops the lock when the
    process dies, so a crash never leaves it stuck.
    """

    def __init__(self, directory: Path) -> None:
        self._path = directory / LOCK_FILE
        self._handle: IO[bytes] | None = None

    def acquire(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = self._path.open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise CacheOwnedElsewhereError(
                f"another process owns the media cache at {self._path.parent}; "
                "run a single API process (stop stale --reload servers)"
            ) from exc
        self._handle = handle

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()


@dataclass
class CacheEntry:
    file_id: uuid.UUID
    fingerprint: str
    size: int
    directory: Path
    extents: list[Extent] = field(default_factory=list)
    pinned: bool = False
    last_access: float = 0.0
    refcount: int = 0
    closed: bool = False
    chunk_sizes: dict[int, int] = field(default_factory=dict)
    last_persist: float = 0.0
    # Notified whenever extents grow, so a request waiting on bytes the filler
    # has not written yet can wake as soon as they land.
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def disk_bytes(self) -> int:
        """Real disk usage, including any zero padding inside chunk files."""
        return sum(self.chunk_sizes.values())

    @property
    def cached_bytes(self) -> int:
        return media_extents.covered_bytes(self.extents)


def chunk_path(directory: Path, index: int) -> Path:
    return directory / f"{index:06d}.bin"


def _write_piece(path: Path, local_start: int, data: bytes) -> int:
    # "r+b" keeps existing bytes; a new chunk file is created on first write.
    mode = "r+b" if path.exists() else "w+b"
    with path.open(mode) as handle:
        handle.seek(local_start)
        handle.write(data)
    return path.stat().st_size


def _read_piece(path: Path, local_start: int, local_end: int) -> bytes:
    wanted = local_end - local_start
    try:
        with path.open("rb") as handle:
            handle.seek(local_start)
            data = handle.read(wanted)
    except FileNotFoundError as exc:
        raise CacheCorruptionError(f"chunk {path.name} is missing") from exc
    if len(data) != wanted:
        raise CacheCorruptionError(f"chunk {path.name} is shorter than its extents claim")
    return data


def _persist(entry: CacheEntry) -> None:
    payload = {
        "version": SIDECAR_VERSION,
        "fingerprint": entry.fingerprint,
        "size": entry.size,
        "extents": [list(extent) for extent in entry.extents],
        "pinned": entry.pinned,
        "last_access": entry.last_access,
    }
    temporary = entry.directory / f"{SIDECAR}.tmp"
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    # Atomic on the same volume, so a reader never sees a half-written sidecar.
    os.replace(temporary, entry.directory / SIDECAR)


def _scan_chunks(directory: Path) -> dict[int, int]:
    sizes: dict[int, int] = {}
    for path in directory.glob("*.bin"):
        try:
            sizes[int(path.stem)] = path.stat().st_size
        except (ValueError, OSError):
            continue
    return sizes


def _load(directory: Path, file_id: uuid.UUID, chunk_bytes: int) -> CacheEntry | None:
    """Loads an entry, or None if anything about it is untrustworthy.

    Beyond parsing the sidecar, every claimed extent is checked against the chunk
    files actually on disk. An entry claiming bytes that are not there would
    serve garbage as video, so it is discarded instead.
    """
    try:
        raw = json.loads((directory / SIDECAR).read_text(encoding="utf-8"))
        if raw.get("version") != SIDECAR_VERSION:
            return None
        size = int(raw["size"])
        extents = media_extents.normalise((int(start), int(end)) for start, end in raw["extents"])
        fingerprint = str(raw["fingerprint"])
        pinned = bool(raw.get("pinned", False))
        last_access = float(raw.get("last_access", 0.0))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if size < 0 or any(end > size for _, end in extents):
        return None
    chunk_sizes = _scan_chunks(directory)
    for start, end in extents:
        for index, _, local_end in media_extents.chunk_spans(start, end, chunk_bytes):
            if chunk_sizes.get(index, 0) < local_end:
                return None
    return CacheEntry(
        file_id=file_id,
        fingerprint=fingerprint,
        size=size,
        directory=directory,
        extents=extents,
        pinned=pinned,
        last_access=last_access,
        chunk_sizes=chunk_sizes,
    )


class MediaCache:
    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int,
        chunk_bytes: int,
        idle_seconds: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._root = root
        self._max_bytes = max_bytes
        self._chunk_bytes = chunk_bytes
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._entries: dict[uuid.UUID, CacheEntry] = {}
        self._pending_removals: dict[Path, int] = {}
        # Guards structural changes: opening, releasing, evicting, deleting.
        self._lock = asyncio.Lock()
        self._owner = DirectoryLock(root)

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    @property
    def chunk_bytes(self) -> int:
        return self._chunk_bytes

    def get(self, file_id: uuid.UUID) -> CacheEntry | None:
        return self._entries.get(file_id)

    def entries(self) -> list[CacheEntry]:
        return list(self._entries.values())

    def total_bytes(self) -> int:
        # Reserve the previous size until a deferred delete actually succeeds.
        return sum(entry.disk_bytes for entry in self._entries.values()) + sum(
            self._pending_removals.values()
        )

    async def open(self, file_id: uuid.UUID, fingerprint: str, size: int) -> CacheEntry:
        """Registers a viewer, creating the entry if needed.

        Called once when a player mounts, and paired with ``release`` when it
        closes. The reference count is what keeps an unpinned entry alive.
        """
        async with self._lock:
            entry = await self._get_or_create_unlocked(file_id, fingerprint, size)
            entry.refcount += 1
            return entry

    async def touch_or_create(self, file_id: uuid.UUID, fingerprint: str, size: int) -> CacheEntry:
        """Returns the entry without registering a viewer.

        Range requests use this. A player issues many of them, so counting each
        as a viewer would leak a reference per request and the entry could never
        be released.
        """
        async with self._lock:
            return await self._get_or_create_unlocked(file_id, fingerprint, size)

    async def _get_or_create_unlocked(
        self, file_id: uuid.UUID, fingerprint: str, size: int
    ) -> CacheEntry:
        # A different fingerprint means the remote file changed, so the stale
        # bytes are discarded rather than served.
        entry = self._entries.get(file_id)
        if entry is not None and (entry.fingerprint != fingerprint or entry.size != size):
            await self._delete_unlocked(file_id)
            entry = None
        if entry is None:
            directory = self._root / str(file_id)
            if directory in self._pending_removals:
                await self._remove_directory(directory)
                if directory in self._pending_removals:
                    raise CacheError("Previous cache data is still in use")
            await anyio.to_thread.run_sync(lambda: directory.mkdir(parents=True, exist_ok=True))
            entry = CacheEntry(
                file_id=file_id,
                fingerprint=fingerprint,
                size=size,
                directory=directory,
                last_access=self._clock(),
            )
            await anyio.to_thread.run_sync(_persist, entry)
            self._entries[file_id] = entry
        entry.last_access = self._clock()
        return entry

    async def release(self, file_id: uuid.UUID) -> None:
        """Drops one viewer. The last viewer of an unpinned entry deletes it."""
        async with self._lock:
            entry = self._entries.get(file_id)
            if entry is None:
                return
            entry.refcount = max(0, entry.refcount - 1)
            if entry.refcount > 0:
                return
            if entry.pinned:
                await self.flush(entry)
            else:
                await self._delete_unlocked(file_id)

    async def write(self, entry: CacheEntry, offset: int, data: bytes) -> None:
        if not data:
            return
        end = offset + len(data)
        if offset < 0 or end > entry.size:
            raise ValueError(f"write [{offset}, {end}) outside file of {entry.size} bytes")
        async with entry.write_lock:
            if entry.closed:
                raise CacheEntryClosedError(str(entry.file_id))
            position = 0
            for index, local_start, local_end in media_extents.chunk_spans(
                offset, end, self._chunk_bytes
            ):
                piece = data[position : position + (local_end - local_start)]
                position += len(piece)
                path = chunk_path(entry.directory, index)
                entry.chunk_sizes[index] = await anyio.to_thread.run_sync(
                    _write_piece, path, local_start, piece
                )
            # Only after the bytes are on disk may the extents claim them.
            entry.extents = media_extents.add(entry.extents, offset, end)
            entry.last_access = self._clock()
            if self._clock() - entry.last_persist >= PERSIST_INTERVAL_SECONDS:
                await self._flush_locked(entry)
        async with entry.changed:
            entry.changed.notify_all()

    async def read(self, entry: CacheEntry, start: int, end: int) -> bytes:
        if not media_extents.covers(entry.extents, start, end):
            raise ValueError(f"[{start}, {end}) is not fully cached")
        parts: list[bytes] = []
        for index, local_start, local_end in media_extents.chunk_spans(
            start, end, self._chunk_bytes
        ):
            parts.append(
                await anyio.to_thread.run_sync(
                    _read_piece, chunk_path(entry.directory, index), local_start, local_end
                )
            )
        entry.last_access = self._clock()
        return b"".join(parts)

    async def pin(self, file_id: uuid.UUID, pinned: bool) -> CacheEntry | None:
        async with self._lock:
            entry = self._entries.get(file_id)
            if entry is None:
                return None
            entry.pinned = pinned
            await self.flush(entry)
            return entry

    async def delete(self, file_id: uuid.UUID, *, expected: CacheEntry | None = None) -> bool:
        async with self._lock:
            if expected is not None and self.get(file_id) is not expected:
                return False
            return await self._delete_unlocked(file_id)

    async def clear(self, *, include_pinned: bool) -> int:
        async with self._lock:
            doomed = [
                entry.file_id
                for entry in self._entries.values()
                if include_pinned or not entry.pinned
            ]
            for file_id in doomed:
                await self._delete_unlocked(file_id)
            return len(doomed)

    async def ensure_space(self, needed: int, keep: frozenset[uuid.UUID]) -> bool:
        """Evicts least-recently-used entries until ``needed`` bytes fit.

        Never evicts a pinned entry, one with an active viewer, or one in
        ``keep`` (the file currently being filled). Returns whether the space is
        now available; if pinned and open data alone exceed the cap, it is not.
        """
        async with self._lock:
            total = self.total_bytes()
            if total + needed <= self._max_bytes:
                return True
            candidates = sorted(
                (
                    entry
                    for entry in self._entries.values()
                    if not entry.pinned and entry.refcount == 0 and entry.file_id not in keep
                ),
                key=lambda entry: entry.last_access,
            )
            for entry in candidates:
                await self._delete_unlocked(entry.file_id)
                if entry.directory not in self._pending_removals:
                    total -= entry.disk_bytes
                if total + needed <= self._max_bytes:
                    return True
            return total + needed <= self._max_bytes

    async def sweep_idle(self) -> int:
        """Deletes unpinned entries nobody has touched within the idle window.

        Deliberately ignores the reference count: a closed tab never calls
        release, so its count would otherwise leak forever. A viewer who is
        really watching keeps ``last_access`` fresh with every read.
        """
        async with self._lock:
            for directory in tuple(self._pending_removals):
                await self._remove_directory(directory)
            cutoff = self._clock() - self._idle_seconds
            doomed = [
                entry.file_id
                for entry in self._entries.values()
                if not entry.pinned and entry.last_access < cutoff
            ]
            for file_id in doomed:
                await self._delete_unlocked(file_id)
            return len(doomed)

    def claim_ownership(self) -> None:
        """Takes the directory lock; must precede ``purge_on_startup``."""
        self._owner.acquire()

    def release_ownership(self) -> None:
        self._owner.release()

    async def purge_on_startup(self) -> None:
        """Keeps only valid pinned entries; everything else is session data.

        Also removes directories the cache does not recognise, so a crash can
        never leave media lingering on disk indefinitely.
        """
        async with self._lock:
            self._entries.clear()
            await anyio.to_thread.run_sync(lambda: self._root.mkdir(parents=True, exist_ok=True))
            for directory in await anyio.to_thread.run_sync(lambda: list(self._root.iterdir())):
                if not directory.is_dir():
                    continue
                try:
                    file_id = uuid.UUID(directory.name)
                except ValueError:
                    await self._remove_directory(directory)
                    continue
                entry = await anyio.to_thread.run_sync(_load, directory, file_id, self._chunk_bytes)
                if entry is None or not entry.pinned:
                    await self._remove_directory(directory)
                    continue
                self._entries[file_id] = entry

    # Lock order is always the cache lock, then an entry's write lock, never the
    # reverse: writers take only the entry lock, so this ordering cannot cycle.

    async def flush(self, entry: CacheEntry) -> None:
        async with entry.write_lock:
            await self._flush_locked(entry)

    async def _flush_locked(self, entry: CacheEntry) -> None:
        """Persists the sidecar. Caller must hold ``entry.write_lock``, which is
        what stops two persists racing on the same temporary file."""
        if entry.closed:
            return
        await anyio.to_thread.run_sync(_persist, entry)
        entry.last_persist = self._clock()

    async def _remove_directory(self, directory: Path) -> None:
        """Called under the cache lock. Windows readers may still hold a chunk open."""
        self._pending_removals.setdefault(directory, 0)
        try:
            await anyio.to_thread.run_sync(shutil.rmtree, directory)
        except FileNotFoundError:
            if await anyio.to_thread.run_sync(directory.exists):
                return
        except OSError:
            logger.warning("cache_removal_deferred", exc_info=True)
            return
        self._pending_removals.pop(directory, None)

    async def _delete_unlocked(self, file_id: uuid.UUID) -> bool:
        entry = self._entries.pop(file_id, None)
        if entry is None:
            return False
        # Closed first, so a writer that acquires the lock next stops at its
        # check; then wait out any write already in progress before removing
        # the directory underneath it.
        entry.closed = True
        self._pending_removals[entry.directory] = entry.disk_bytes
        async with entry.write_lock:
            self._pending_removals[entry.directory] = entry.disk_bytes
            await self._remove_directory(entry.directory)
        async with entry.changed:
            entry.changed.notify_all()
        return True


_cache: MediaCache | None = None


def get_media_cache() -> MediaCache:
    global _cache  # noqa: PLW0603 - one cache per process, built lazily from settings
    if _cache is None:
        settings = get_settings()
        _cache = MediaCache(
            settings.media_cache_dir,
            max_bytes=settings.media_cache_max_bytes,
            chunk_bytes=settings.media_cache_chunk_bytes,
            idle_seconds=settings.media_cache_idle_seconds,
        )
    return _cache
