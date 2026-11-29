"""In-memory sliding-window rate limiting for authentication.

The API runs as a single process by design (the media cache and its fillers live
in memory), so process memory is the right store here too. Memory is bounded:
each key keeps at most ``limit`` timestamps, and the least recently used keys
are dropped beyond ``max_keys``.
"""

import time
from collections import OrderedDict, deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._max_keys = max_keys
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def _recent(self, key: str) -> deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            return deque()
        cutoff = self._clock() - self.window_seconds
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if not hits:
            del self._hits[key]
        return hits

    def retry_after(self, key: str) -> float | None:
        """Seconds until ``key`` may try again, or None when it is allowed now."""
        hits = self._recent(key)
        if len(hits) < self.limit:
            return None
        return max(1.0, hits[0] + self.window_seconds - self._clock())

    def hit(self, key: str) -> None:
        hits = self._recent(key)
        hits.append(self._clock())
        while len(hits) > self.limit:
            hits.popleft()
        self._hits[key] = hits
        self._hits.move_to_end(key)
        while len(self._hits) > self._max_keys:
            self._hits.popitem(last=False)

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)

    def clear(self) -> None:
        self._hits.clear()


# Failed logins per account email and per client address, and registrations per
# client address. The per-email limit stops guessing one password from many
# addresses; the per-address one stops spraying many emails from one address.
login_failures_by_email = SlidingWindowLimiter(limit=10, window_seconds=15 * 60)
login_failures_by_ip = SlidingWindowLimiter(limit=50, window_seconds=15 * 60)
registrations_by_ip = SlidingWindowLimiter(limit=10, window_seconds=60 * 60)


def reset_all() -> None:
    for limiter in (login_failures_by_email, login_failures_by_ip, registrations_by_ip):
        limiter.clear()
