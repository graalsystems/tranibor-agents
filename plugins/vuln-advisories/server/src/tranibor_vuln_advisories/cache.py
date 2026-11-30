# SPDX-License-Identifier: Apache-2.0
"""An in-memory cache with a time to live: a source's answer (or its "not found") is reused for
`cache_minutes`; an error is never cached, so the next call asks again."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

Monotonic = Callable[[], float]
#: Entries kept at most; the oldest go first. Bounded, so a flood of distinct ids cannot grow the process.
MAX_ENTRIES = 5000


class TtlCache:
    def __init__(self, ttl_seconds: float, clock: Monotonic = time.monotonic) -> None:
        self.ttl = ttl_seconds
        self._clock = clock
        self._entries: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> tuple[bool, Any]:
        """(found, value): a value may itself be None (a source that does not know the id)."""
        entry = self._entries.get(key)
        if entry is None:
            return False, None
        stored, value = entry
        if self._clock() - stored >= self.ttl:
            del self._entries[key]
            return False, None
        return True, value

    def put(self, key: str, value: Any) -> None:
        if self.ttl <= 0:
            return
        if len(self._entries) >= MAX_ENTRIES:
            del self._entries[next(iter(self._entries))]
        self._entries[key] = (self._clock(), value)
