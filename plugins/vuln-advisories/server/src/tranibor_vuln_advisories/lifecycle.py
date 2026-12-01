# SPDX-License-Identifier: Apache-2.0
"""Whether a product's release is still supported, from endoflife.date's cycles.

A version belongs to the cycle that is its longest prefix (`1.30.4` is in `1.30`, `24.04.1` in `24.04`); a
leading `v` is ignored, and a release named by its codename's first word (`noble`) matches it too. A version
no cycle matches is `known: false`, as is a product the source does not know.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .util import parse_date


def match_cycle(version: str, cycles: list[dict[str, Any]]) -> dict[str, Any] | None:
    text = version.strip().lower().removeprefix("v")
    best: dict[str, Any] | None = None
    for cycle in cycles:
        name = str(cycle["cycle"]).lower()
        codename = str(cycle.get("codename") or "").lower().split(" ")[0] or None
        matches = text in (name, codename) or text.startswith((f"{name}.", f"{name}-", f"{name}+"))
        if matches and (best is None or len(name) > len(str(best["cycle"]))):
            best = cycle
    return best


def _ended(cycle: dict[str, Any], today: date) -> tuple[bool, date | None]:
    """(past its end of life, the date it ends when the source gives one)."""
    eol = cycle["eol"]
    if isinstance(eol, bool):
        return eol, None
    when = parse_date(eol)
    return (when is not None and when <= today), when


def lifecycle(product: str, version: str, cycles: list[dict[str, Any]] | None, today: date) -> dict[str, Any]:
    out: dict[str, Any] = {"product": product, "version": version, "known": False}
    if not cycles:
        return out
    cycle = match_cycle(version, cycles)
    supported = [c for c in cycles if not _ended(c, today)[0]]
    newest = max(supported, key=lambda c: c.get("release_date") or "", default=None)
    if cycle is None:
        return out
    ended, when = _ended(cycle, today)
    out.update({"known": True, "cycle": cycle["cycle"], "eol": ended})
    if when is not None:
        out["eol_date"] = when.isoformat()
        out["days_remaining"] = (when - today).days
    if cycle.get("latest"):
        out["latest_in_cycle"] = cycle["latest"]
    if newest is not None and newest.get("latest"):
        out["latest_supported"] = newest["latest"]
    return out
