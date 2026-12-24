# SPDX-License-Identifier: Apache-2.0
"""The call counter: a daily ceiling on what this server sends to BoondManager.

The infrastructure allows fewer than 2,000 BoondManager calls a day for the whole deployment. Every HTTP request
this server sends (a read, a write, a retry) is counted BEFORE it leaves: `reserve()` raises
`RateLimited` once the day's count has reached the limit, and nothing is sent. The day is the UTC day. The count
is kept in the process; with a `path` it also survives a restart (a small JSON file written atomically), without
one a restart starts the day's count again, so the limit must then leave a margin.

With a `share` (a percentage of the limit), one person cannot spend more than that part of the day: the others keep
the rest. The share is a ceiling, not a reservation. A person is counted under `who`, a digest of their own token,
never the token.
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
    def __init__(
        self, limit: int, path: str | None = None, today: Callable[[], str] = _today, *, share: int | None = None
    ) -> None:
        if limit < 1:
            raise ValueError("the daily call limit is at least 1")
        self.limit = limit
        #: The calls one person may make in a day; `None`: no share, only the common limit.
        self.per_person = None if share is None else max(1, limit * share // 100)
        self._people: dict[str, int] = {}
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
                people = saved.get("people")
                if isinstance(people, dict):
                    self._people = {str(k): v for k, v in people.items() if isinstance(v, int)}
        except (OSError, ValueError):
            return  # an unreadable file is a fresh day: the limit's margin covers it

    def _save(self) -> None:
        if self._path is None:
            return
        temporary = self._path.with_suffix(".tmp")
        try:
            saved: dict[str, object] = {"day": self._day, "count": self._count}
            if self._people:
                saved["people"] = self._people
            temporary.write_text(json.dumps(saved))
            os.replace(temporary, self._path)
        except OSError:
            return  # the counter still counts in memory

    def _roll(self) -> None:
        today = self._today()
        if today != self._day:
            self._day, self._count, self._people = today, 0, {}

    @property
    def used(self) -> int:
        with self._lock:
            self._roll()
            return self._count

    def reserve(self, who: str | None = None) -> int:
        """Count one call, or raise `RateLimited` (nothing is sent) when the day's limit, or the person's share of
        it, is reached."""
        with self._lock:
            self._roll()
            if self._count >= self.limit:
                raise RateLimited(
                    f"the daily budget of BoondManager calls is spent ({self._count} of {self.limit} today, UTC); "
                    "nothing was sent; retry after 00:00 UTC"
                )
            if self.per_person is not None and who is not None:
                spent = self._people.get(who, 0)
                if spent >= self.per_person:
                    raise RateLimited(
                        f"your share of the day's BoondManager calls is spent ({spent} of {self.per_person} today, "
                        "UTC; the rest is kept for others); nothing was sent; retry after 00:00 UTC"
                    )
                self._people[who] = spent + 1
            self._count += 1
            self._save()
            return self._count

    def left(self, who: str | None = None) -> int:
        """The calls that may still be made today, by `who` when a share applies."""
        with self._lock:
            self._roll()
            left = self.limit - self._count
            if self.per_person is not None and who is not None:
                left = min(left, self.per_person - self._people.get(who, 0))
            return max(0, left)

    def snapshot(self) -> dict[str, int | str]:
        with self._lock:
            self._roll()
            found: dict[str, int | str] = {"day": self._day, "used": self._count, "limit": self.limit}
            if self.per_person is not None:
                found["per_person"] = self.per_person
            return found
