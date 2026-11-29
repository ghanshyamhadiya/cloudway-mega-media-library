"""Exhaustive checks for the cache's byte-range arithmetic.

The reference model is a plain list of booleans, one per byte: too simple to be
wrong. Every extent operation is compared against it across thousands of random
histories, because an off-by-one here serves the wrong bytes as video.
"""

import random

import pytest

from app.services.media_extents import (
    add,
    chunk_spans,
    contiguous_end,
    covered_bytes,
    covers,
    first_gap,
    normalise,
)

SIZE = 32


def model_add(bitmap: list[bool], start: int, end: int) -> None:
    for index in range(start, end):
        bitmap[index] = True


def model_covers(bitmap: list[bool], start: int, end: int) -> bool:
    return all(bitmap[start:end])


def model_contiguous_end(bitmap: list[bool], offset: int) -> int:
    position = offset
    while position < len(bitmap) and bitmap[position]:
        position += 1
    return position


def model_first_gap(bitmap: list[bool], start: int) -> tuple[int, int] | None:
    position = start
    while position < len(bitmap) and bitmap[position]:
        position += 1
    if position >= len(bitmap):
        return None
    gap_end = position
    while gap_end < len(bitmap) and not bitmap[gap_end]:
        gap_end += 1
    return (position, gap_end)


def assert_normalised(extents: list[tuple[int, int]]) -> None:
    for start, end in extents:
        assert start < end, "empty extent survived"
    for (_, previous_end), (next_start, _) in zip(extents, extents[1:], strict=False):
        # Strictly greater: touching extents must have been merged.
        assert next_start > previous_end, f"unmerged extents in {extents}"


@pytest.mark.parametrize("seed", range(400))
def test_extents_match_a_bitmap_model_across_random_histories(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311 - seeded for reproducible test data, not crypto
    extents: list[tuple[int, int]] = []
    bitmap = [False] * SIZE

    for _ in range(rng.randint(1, 12)):
        start = rng.randint(0, SIZE)
        end = rng.randint(start, SIZE)
        extents = add(extents, start, end)
        model_add(bitmap, start, end)
        assert_normalised(extents)

    assert covered_bytes(extents) == sum(bitmap)
    for start in range(SIZE + 1):
        assert contiguous_end(extents, start) == model_contiguous_end(bitmap, start), (
            f"contiguous_end({start}) disagrees for {extents}"
        )
        assert first_gap(extents, start, SIZE) == model_first_gap(bitmap, start), (
            f"first_gap({start}) disagrees for {extents}"
        )
        for end in range(start, SIZE + 1):
            assert covers(extents, start, end) == model_covers(bitmap, start, end), (
                f"covers({start}, {end}) disagrees for {extents}"
            )


def test_touching_ranges_merge_into_one_extent() -> None:
    # Sequential filling produces exactly this pattern, so it must collapse,
    # otherwise a contiguous download looks fragmented and covers() fails.
    assert add([(0, 10)], 10, 20) == [(0, 20)]
    assert add([(10, 20)], 0, 10) == [(0, 20)]


def test_overlapping_and_contained_ranges_merge() -> None:
    assert add([(0, 10)], 5, 15) == [(0, 15)]
    assert add([(0, 20)], 5, 10) == [(0, 20)]
    assert add([(0, 5), (10, 15), (20, 25)], 3, 22) == [(0, 25)]


def test_disjoint_ranges_stay_separate_and_sorted() -> None:
    assert add([(20, 30)], 0, 10) == [(0, 10), (20, 30)]


def test_empty_range_is_a_no_op() -> None:
    assert add([(0, 10)], 5, 5) == [(0, 10)]
    assert covers([], 5, 5) is True


def test_covers_requires_every_byte_including_the_last() -> None:
    assert covers([(0, 10)], 0, 10) is True
    assert covers([(0, 10)], 0, 11) is False
    # A gap of a single byte must be detected.
    assert covers([(0, 10), (11, 20)], 0, 20) is False


def test_contiguous_end_reports_the_uncached_offset_unchanged() -> None:
    assert contiguous_end([(10, 20)], 5) == 5
    assert contiguous_end([(10, 20)], 10) == 20
    assert contiguous_end([(10, 20)], 20) == 20


def test_first_gap_starts_from_the_playhead_not_the_file_start() -> None:
    extents = [(0, 10), (20, 30)]
    assert first_gap(extents, 0, 40) == (10, 20)
    assert first_gap(extents, 25, 40) == (30, 40)
    assert first_gap([(0, 40)], 0, 40) is None
    assert first_gap(extents, 40, 40) is None


def test_first_gap_is_clipped_to_the_file_size() -> None:
    assert first_gap([(0, 10)], 0, 15) == (10, 15)


def test_normalise_rejects_corrupt_sidecar_data() -> None:
    with pytest.raises(ValueError):
        normalise([(-1, 5)])
    with pytest.raises(ValueError):
        normalise([(10, 5)])
    assert normalise([(5, 5), (8, 12), (0, 6)]) == [(0, 6), (8, 12)]


@pytest.mark.parametrize("seed", range(200))
def test_chunk_spans_tile_the_range_exactly(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311 - seeded for reproducible test data, not crypto
    chunk_size = rng.choice([1, 3, 7, 16, 64])
    start = rng.randint(0, 500)
    end = rng.randint(start, start + 500)

    spans = chunk_spans(start, end, chunk_size)

    # Reassembling the local spans must reproduce every byte exactly once.
    covered: list[int] = []
    for index, local_start, local_end in spans:
        assert 0 <= local_start < local_end <= chunk_size
        chunk_start = index * chunk_size
        covered.extend(range(chunk_start + local_start, chunk_start + local_end))
    assert covered == list(range(start, end))
    # Pieces are in chunk order with no repeated chunk.
    indices = [index for index, _, _ in spans]
    assert indices == sorted(set(indices))


def test_chunk_spans_split_exactly_on_a_boundary() -> None:
    assert chunk_spans(0, 16, 16) == [(0, 0, 16)]
    assert chunk_spans(0, 17, 16) == [(0, 0, 16), (1, 0, 1)]
    assert chunk_spans(15, 17, 16) == [(0, 15, 16), (1, 0, 1)]
    assert chunk_spans(16, 32, 16) == [(1, 0, 16)]
    assert chunk_spans(5, 5, 16) == []


def test_chunk_spans_validate_arguments() -> None:
    with pytest.raises(ValueError):
        chunk_spans(10, 5, 16)
    with pytest.raises(ValueError):
        chunk_spans(0, 5, 0)
