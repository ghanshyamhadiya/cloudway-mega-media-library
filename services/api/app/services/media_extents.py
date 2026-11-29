"""Byte-range arithmetic for the media cache.

Every function here is pure, so the part of the cache most able to corrupt video
silently can be tested exhaustively without touching the disk.

Extents are half-open ``[start, end)`` byte ranges over the whole file. A list of
extents is always kept *normalised*: sorted by start, each non-empty, and neither
overlapping nor touching. Touching ranges are merged, so a byte range that is
cached lies inside exactly one extent, which is what makes ``covers`` a single
lookup rather than a walk.
"""

from collections.abc import Iterable, Sequence

Extent = tuple[int, int]


def normalise(extents: Iterable[Extent]) -> list[Extent]:
    """Sorts, validates and merges extents into canonical form.

    Used on every mutation and when loading a sidecar from disk, so a corrupted
    or hand-edited sidecar is rejected rather than trusted.
    """
    items: list[Extent] = []
    for start, end in extents:
        if start < 0 or end < start:
            raise ValueError(f"invalid extent [{start}, {end})")
        if start < end:
            items.append((start, end))
    items.sort()
    merged: list[Extent] = []
    for start, end in items:
        if merged and start <= merged[-1][1]:
            previous_start, previous_end = merged[-1]
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return merged


def add(extents: Sequence[Extent], start: int, end: int) -> list[Extent]:
    """Returns the extents with ``[start, end)`` marked as cached."""
    if start < 0 or end < start:
        raise ValueError(f"invalid extent [{start}, {end})")
    if start == end:
        return list(extents)
    return normalise([*extents, (start, end)])


def covers(extents: Sequence[Extent], start: int, end: int) -> bool:
    """True when every byte in ``[start, end)`` is cached.

    Because touching extents are merged, a covered range always sits inside a
    single extent; finding the one holding ``start`` is enough.
    """
    if start >= end:
        return True
    for extent_start, extent_end in extents:
        if extent_start <= start < extent_end:
            return end <= extent_end
        if extent_start > start:
            break
    return False


def contiguous_end(extents: Sequence[Extent], offset: int) -> int:
    """How far the cached run starting at ``offset`` reaches.

    Returns ``offset`` itself when that byte is not cached. The stream route uses
    this to answer a range request with exactly the bytes it can serve from disk
    right now, so it never promises a ``Content-Length`` it cannot fulfil.
    """
    for extent_start, extent_end in extents:
        if extent_start <= offset < extent_end:
            return extent_end
        if extent_start > offset:
            break
    return offset


def first_gap(extents: Sequence[Extent], start: int, size: int) -> Extent | None:
    """The first uncovered ``[a, b)`` with ``start <= a < size``, or None.

    The filler asks this to decide what to download next, starting from the
    playhead rather than the beginning of the file.
    """
    if start < 0 or size < 0:
        raise ValueError("offsets must not be negative")
    if start >= size:
        return None
    cursor = start
    for extent_start, extent_end in extents:
        if extent_end <= cursor:
            continue
        if extent_start > cursor:
            return (cursor, min(extent_start, size))
        cursor = extent_end
        if cursor >= size:
            return None
    return (cursor, size)


def covered_bytes(extents: Sequence[Extent]) -> int:
    return sum(end - start for start, end in extents)


def chunk_spans(start: int, end: int, chunk_size: int) -> list[tuple[int, int, int]]:
    """Splits an absolute byte range into ``(chunk_index, local_start, local_end)``.

    Storage is one file per fixed-size chunk, so every read and write crossing a
    chunk boundary goes through this. The local offsets are relative to that
    chunk file and are themselves half-open.
    """
    if start < 0 or end < start:
        raise ValueError(f"invalid range [{start}, {end})")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    spans: list[tuple[int, int, int]] = []
    position = start
    while position < end:
        index = position // chunk_size
        chunk_start = index * chunk_size
        piece_end = min(end, chunk_start + chunk_size)
        spans.append((index, position - chunk_start, piece_end - chunk_start))
        position = piece_end
    return spans
