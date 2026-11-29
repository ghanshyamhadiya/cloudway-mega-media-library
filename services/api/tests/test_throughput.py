"""The throughput estimator the start plan trusts to promise smooth playback."""

import uuid

import pytest

from app.services import throughput

MiB = 1024 * 1024


def test_a_fetch_with_setup_time_is_measured_as_bytes_over_total_time() -> None:
    # One 32 MiB fetch sampled every 4 MiB: the first sample carries a 6 s
    # request setup, the other seven arrive at 3.5 MiB/s. The link really
    # delivered 32 MiB in about 15 s, and that is the figure to plan with.
    account = uuid.uuid4()
    fast = 4 / 3.5
    moment = 1_000.0
    throughput.record(account, 4 * MiB, 6 + fast, now=moment)
    for _ in range(7):
        moment += fast
        throughput.record(account, 4 * MiB, fast, now=moment)

    sample = throughput.get(account)
    assert sample is not None
    true_rate = 32 / (6 + 8 * fast)
    # Recency weighting shifts it only slightly within one fetch.
    assert sample.bytes_per_second / MiB == pytest.approx(true_rate, rel=0.05)
    # The old average of per-sample rates would have reported about 3.1 MiB/s,
    # promising half again the speed the link could sustain.
    assert sample.bytes_per_second / MiB < 2.3


def test_old_transfers_fade_so_the_figure_follows_the_provider() -> None:
    account = uuid.uuid4()
    throughput.record(account, 40 * MiB, 10, now=0)  # 4 MiB/s
    throughput.record(account, 4 * MiB, 4, now=600)  # 1 MiB/s, ten half-lives on

    sample = throughput.get(account)
    assert sample is not None
    assert sample.bytes_per_second / MiB == pytest.approx(1.0, rel=0.02)


def test_small_or_instant_transfers_are_ignored() -> None:
    account = uuid.uuid4()
    throughput.record(account, MiB - 1, 5, now=0)
    throughput.record(account, 10 * MiB, 0.1, now=1)
    assert throughput.get(account) is None
