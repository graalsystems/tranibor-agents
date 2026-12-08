# SPDX-License-Identifier: Apache-2.0
"""The call counter: a daily ceiling on what this server sends to BoondManager.

The infrastructure allows fewer than 2,000 BoondManager calls a day for the whole deployment. Every HTTP request
this server sends (a read of the `api` engine, a write, a retry) is counted BEFORE it leaves: `reserve()` raises
`RateLimited` once the day's count has reached the limit, and nothing is sent. The day is the UTC day. The count
is kept in the process; with a `path` it also survives a restart (a small JSON file written atomically), without
one a restart starts the day's count again, so the limit must then leave a margin. The reading engine `postgres`
sends nothing: only its writes are counted.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from .errors import RateLimited


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


class CallCounter:
    def __init__(self, limit: int, path: str | None = None, today: Callable[[], str] = _today) -> None:
        if limit < 1:
            raise ValueError("the daily call limit is at least 1")
        self.limit = limit
        self._path = Path(path) if path else None
        self._today = today
        self._lock = threading.Lock()
        self._day = today()
        self._count = 0
        self._load()

    def _load(self) -> None:
        if self._path is None or not self._path.is_file():
            return
        try:
            saved = json.loads(self._path.read_text())
            if saved.get("day") == self._day and isinstance(saved.get("count"), int):
                self._count = saved["count"]
        except (OSError, ValueError):
            return  # an unreadable file is a fresh day: the limit's margin covers it

    def _save(self) -> None:
        if self._path is None:
            return
        temporary = self._path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps({"day": self._day, "count": self._count}))
            os.replace(temporary, self._path)
        except OSError:
            return  # the counter still counts in memory

    def _roll(self) -> None:
        today = self._today()
        if today != self._day:
            self._day, self._count = today, 0

    @property
    def used(self) -> int:
        with self._lock:
            self._roll()
            return self._count

    def reserve(self) -> int:
        """Count one call, or raise `RateLimited` (nothing is sent) when the day's limit is reached."""
        with self._lock:
            self._roll()
            if self._count >= self.limit:
                raise RateLimited(
                    f"the daily budget of BoondManager calls is spent ({self._count} of {self.limit} today, UTC); "
                    "nothing was sent; retry after 00:00 UTC"
                )
            self._count += 1
            self._save()
            return self._count

    def snapshot(self) -> dict[str, int | str]:
        with self._lock:
            self._roll()
            return {"day": self._day, "used": self._count, "limit": self.limit}
