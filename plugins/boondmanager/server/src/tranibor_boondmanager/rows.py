# SPDX-License-Identifier: Apache-2.0
"""The row form both reading engines map from: what the mirror holds, and what the REST API is turned into.

BoondManager answers JSON:API items (`{id, type, attributes, relationships}`). The mirror is that same data
loaded by dlt: `attributes` lifted to columns, each relationship `<rel>` as `<rel>_id` and `<rel>_type`, every
name in snake_case, a nested object flattened with `__` (`expensesReport.resource.id` is
`expenses_report__resource__id`), a list dropped from the row (dlt moves it to a child table). `normalise_item`
produces that form from an API item, so `mapping.py` reads one shape whatever the engine is.
"""

from __future__ import annotations

import re
from typing import Any

_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")


def snake(name: str) -> str:
    """dlt's snake_case for the names Boond uses: `startDate` is `start_date`, `email1` stays `email1`."""
    return _CAMEL.sub("_", name).lower()


def _flatten(prefix: str, value: Any, out: dict[str, Any]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(f"{prefix}__{snake(key)}" if prefix else snake(key), item, out)
    elif isinstance(value, list):
        return  # a child table in the mirror, no column
    else:
        out[prefix] = value


def normalise_item(item: dict[str, Any]) -> dict[str, Any]:
    """A JSON:API item as the row the mirror holds for it."""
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
