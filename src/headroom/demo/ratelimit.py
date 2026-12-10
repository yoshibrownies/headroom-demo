"""A small per-visitor limit for the demo's `/api/*` routes: at most `limit` calls in any `window` seconds.

In memory only, never written. Old visitors are forgotten, and the table is capped (`max_keys`), so a
flood of made-up addresses cannot grow it without end.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable


class RateLimiter:
    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000) -> None:
        self.limit = limit
        self.window = window
        self.max_keys = max_keys
        self._clock = clock
        self._seen: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._seen)

    def allow(self, key: str) -> bool:
        """Counts a call from `key` and says whether it is within the limit."""
        now = self._clock()
        with self._lock:
            calls = self._seen.pop(key, None) or deque()
            while calls and now - calls[0] >= self.window:
                calls.popleft()
            allowed = len(calls) < self.limit
            if allowed:
                calls.append(now)
            self._seen[key] = calls  # most recently used goes last
            while len(self._seen) > self.max_keys:
                self._seen.popitem(last=False)  # the visitor not seen for longest
            return allowed
