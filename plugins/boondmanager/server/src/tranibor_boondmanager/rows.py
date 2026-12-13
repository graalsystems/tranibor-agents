# SPDX-License-Identifier: Apache-2.0
"""The flat row `mapping.py` reads, built from what BoondManager's REST API answers.

BoondManager answers JSON:API items (`{id, type, attributes, relationships}`). `normalise_item` lifts `attributes` to
keys, each relationship `<rel>` to `<rel>_id` and `<rel>_type`, writes every name in snake_case and flattens a nested
object with `__` (`expensesReport.resource.id` is `expenses_report__resource__id`); a list is left out of the row.
"""

from __future__ import annotations

import re
from typing import Any

_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")


def snake(name: str) -> str:
    """snake_case for the names Boond uses: `startDate` is `start_date`, `email1` stays `email1`."""
    return _CAMEL.sub("_", name).lower()


def _flatten(prefix: str, value: Any, out: dict[str, Any]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(f"{prefix}__{snake(key)}" if prefix else snake(key), item, out)
    elif isinstance(value, list):
        return  # no list in a row
    else:
        out[prefix] = value


def normalise_item(item: dict[str, Any]) -> dict[str, Any]:
    """A JSON:API item as a flat row."""
    row: dict[str, Any] = {"id": item.get("id"), "type": item.get("type")}
    _flatten("", item.get("attributes") or {}, row)
    for name, relation in (item.get("relationships") or {}).items():
        data = (relation or {}).get("data")
        if isinstance(data, dict):
            row[f"{snake(name)}_id"] = data.get("id")
            row[f"{snake(name)}_type"] = data.get("type")
        elif data is None:
            row[f"{snake(name)}_id"] = None
            row[f"{snake(name)}_type"] = None
    return row
