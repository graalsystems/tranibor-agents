# SPDX-License-Identifier: Apache-2.0
"""The tenant's dictionary: what each code means (`GET /application/dictionary`, one object, no page).

States, types and most lists are configured by each BoondManager's administrator, so a code means nothing without it.
It is read once an hour at most and is the same for everyone.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Final

from .registry import ACTION_PARENTS, CODE_LISTS, CODE_LISTS_OF, FORBIDDEN, TYPES

TTL: Final = 3600.0
PATH: Final = "/application/dictionary"


Code = int | str


def _entries(value: Any) -> dict[Code, str] | None:
    """`[{"id": 1, "value": "Client"}, …]` by code; `None` when it is not such a list."""
    if not isinstance(value, list) or not value:
        return None
    out: dict[Code, str] = {}
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("id"), int | str):
            return None
        raw = str(item["id"])
        out[int(raw) if raw.lstrip("-").isdigit() else raw] = str(item.get("value") or raw)
    return out


class Dictionary:
    """Every list of the tenant's settings, by its path (`state.company`, `typeOf.project`, `civility`)."""

    def __init__(self, setting: dict[str, Any]) -> None:
        self.lists: dict[str, dict[Code, str]] = {}
        self._walk(setting, "")

    def _walk(self, value: Any, path: str) -> None:
        if FORBIDDEN.search(path):
            return
        found = _entries(value)
        if found is not None:
            self.lists[path] = found
        elif isinstance(value, dict):
            for key, item in value.items():
                self._walk(item, f"{path}.{key}" if path else str(key))

    def codes(self, record_type: str, name: str) -> dict[Code, str] | None:
        """The codes a field of a record type may hold; `None` when the dictionary does not say."""
        if record_type == "action" and name == "typeOf":
            merged = dict(self.lists.get("action", {}))
            for parent in ACTION_PARENTS:
                merged.update(self.lists.get(f"action.{parent}", {}))
            return merged or None
        paths = CODE_LISTS_OF.get((record_type, name)) or CODE_LISTS.get(name, ())
        wire = TYPES[record_type].wire
        return next((self.lists[p] for p in (path.format(wire) for path in paths) if p in self.lists), None)

    def label(self, record_type: str, name: str, code: Any) -> str | None:
        codes = self.codes(record_type, name)
        return codes.get(code) if codes and isinstance(code, int | str) else None


class DictionaryCache:
    def __init__(self, client: Any, *, ttl: float = TTL, clock: Callable[[], float] = time.monotonic) -> None:
        self._client = client
        self._ttl = ttl
        self._clock = clock
        self._held: tuple[float, Dictionary] | None = None

    async def get(self) -> Dictionary:
        now = self._clock()
        if self._held is None or now - self._held[0] >= self._ttl:
            body = await self._client.get(PATH)
            data = body.get("data")
            setting = data.get("setting") if isinstance(data, dict) else None
            self._held = (now, Dictionary(setting if isinstance(setting, dict) else {}))
        return self._held[1]
