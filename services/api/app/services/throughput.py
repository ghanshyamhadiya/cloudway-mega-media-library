"""Per-account provider throughput, measured from real streaming transfers.

In-memory only: the figure is diagnostic, so a restart simply means the next
transfer measures it again. Small reads are dominated by request latency rather
than the link, so samples below a minimum size and duration are ignored.

The estimate is a ratio of time-decayed sums, bytes over seconds, never an
average of per-sample rates. Averaging rates is biased high: a fetch yields one
slow sample carrying its 5-7 s request setup and several fast ones, and the
fast samples dominate an average even though the slow one holds most of the
time. Measured on 2026-09-23, the rate average reported ~3 MiB/s while the
cache actually grew at ~1.2 MiB/s; the start plan trusts this figure, so the
bias would have promised smooth playback that could not happen.
"""

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

MIN_SAMPLE_BYTES = 1024 * 1024
MIN_SAMPLE_SECONDS = 0.5
# Older transfers fade with this half-life, so the figure follows the provider
# within a minute or two without swinging on every sample.
HALF_LIFE_SECONDS = 60.0


@dataclass(frozen=True)
class ThroughputSample:
    bytes_per_second: float
    sampled_at: datetime


@dataclass(frozen=True)
class _Sums:
    weighted_bytes: float
    weighted_seconds: float
    updated: float


_sums: dict[uuid.UUID, _Sums] = {}
_samples: dict[uuid.UUID, ThroughputSample] = {}


def record(
    account_id: uuid.UUID, byte_count: int, seconds: float, *, now: float | None = None
) -> None:
    if byte_count < MIN_SAMPLE_BYTES or seconds < MIN_SAMPLE_SECONDS:
        return
    moment = time.monotonic() if now is None else now
    previous = _sums.get(account_id)
    decay = 0.0 if previous is None else 0.5 ** ((moment - previous.updated) / HALF_LIFE_SECONDS)
    sums = _Sums(
        weighted_bytes=(previous.weighted_bytes * decay if previous else 0.0) + byte_count,
        weighted_seconds=(previous.weighted_seconds * decay if previous else 0.0) + seconds,
        updated=moment,
    )
    _sums[account_id] = sums
    _samples[account_id] = ThroughputSample(
        sums.weighted_bytes / sums.weighted_seconds, datetime.now(UTC)
    )


def get(account_id: uuid.UUID) -> ThroughputSample | None:
    return _samples.get(account_id)


def forget(account_id: uuid.UUID) -> None:
    _sums.pop(account_id, None)
    _samples.pop(account_id, None)


def snapshot() -> dict[uuid.UUID, ThroughputSample]:
    return dict(_samples)
