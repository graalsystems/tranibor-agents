# SPDX-License-Identifier: Apache-2.0
"""Whether a request is one BoondManager's public OpenAPI documents.

`boond_api.json` holds, for each route this server calls, the names that page gives (https://doc.boondmanager.com/api/,
read 2026-12-24): the query parameters, the fields and links of a body, the keys of the lines of a list, and which are
required. Its generator hides the names `id`, `title` and `description` everywhere but among the required ones: they
are accepted here, and asked for where they are required.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

API: dict[str, dict[str, Any]] = json.loads((Path(__file__).parent / "boond_api.json").read_text())
HIDDEN = {"id", "title", "description"}
#: Where this server knowingly does otherwise.
KNOWN = {
    # The page names the type of a new payment `positioning`, which no other route does.
    ("POST /payments", "type payment"),
    # A supplier invoice needs a `typeOf` the page does not describe.
    ("POST /provider-invoices", "without typeOf"),
    # The agency of an expense or of an advantage, when the caller names none.
    ("*", "a line of expensesDetails without agency"),
    ("*", "a line of advantageTypes without agency"),
}


def route_of(method: str, path: str) -> str | None:
    """The documented route a path is one of."""
    named = re.sub(r"/\d+(_[a-z]+)?(?=/|$)", "/{id}", path)
    return f"{method} {named}" if f"{method} {named}" in API else None


def _lines(name: str, value: Any, variants: list[dict[str, Any]]) -> list[str]:
    out = []
    for row in value if isinstance(value, list) else [value]:
        if not isinstance(row, dict):
            continue
        best: list[str] | None = None
        for variant in variants:
            unknown = set(row) - set(variant["keys"]) - HIDDEN
            missing = set(variant["required"]) - set(row) - {"id"}
            found = [f"a line of {name} with {key}" for key in unknown]
            found += [f"a line of {name} without {key}" for key in missing]
            best = found if best is None or len(found) < len(best) else best
        out.extend(best or [])
    return out


def _body(told: dict[str, Any], data: dict[str, Any], creating: bool) -> list[str]:
    if "data" in told:
        return [f"without {name}" for name in told["data_required"] if name not in data]
    attributes, links = data.get("attributes") or {}, data.get("relationships") or {}
    out = [] if data.get("type") in (told["type"] or []) else [f"type {data.get('type')}"]
    out += [f"with {name}" for name in attributes if name not in {*told["attributes"], *HIDDEN}]
    out += [f"with the link {name}" for name in links if name not in told["relationships"]]
    out += [
        f"with the link {name} to a {one['type']}"
        for name, link in links.items()
        for one in [link["data"]]
        if one and (kinds := told["relationships"].get(name)) and one["type"] not in kinds
    ]
    if creating:
        out += [f"without {name}" for name in told["required"] if name not in attributes]
        out += [f"without the link {name}" for name in told["required_relationships"] if name not in links]
    for name, value in attributes.items():
        if name in told["rows"]:
            out += _lines(name, value, told["rows"][name])
    return out


def _taken(told: Any, value: Any) -> bool:
    """Whether a parameter takes a value: one of the words, a whole number, or one up to a most."""
    if isinstance(value, list):
        return all(_taken(told, item) for item in value)
    if isinstance(told, list):
        return str(value) in told
    return str(value).isdigit() and (told == "integer" or int(value) <= told)


def problems(method: str, path: str, params: dict[str, Any] | None, body: dict[str, Any] | None) -> list[str]:
    route = route_of(method, path)
    if route is None:
        return [f"{method} {path} is not documented"]
    told, given = API[route], {name.removesuffix("[]") for name in params or {}}
    known = {name.removesuffix("[]") for name in told["params"]}
    out = [f"with the parameter {name}" for name in given - known]
    out += [f"without the parameter {name}" for name in told["required"] if name.removesuffix("[]") not in given]
    takes = {name.removesuffix("[]"): told for name, told in told.get("takes", {}).items()}
    for name, value in (params or {}).items():
        if (bare := name.removesuffix("[]")) in takes and not _taken(takes[bare], value):
            out.append(f"with {bare} {value}")
    if body is not None and (named := re.search(r"/(\d+)(/|$)", path)) and body["data"].get("id", named[1]) != named[1]:
        out.append("with a body of another record")
    if body is not None:
        out += _body(told["body"], body["data"], method == "POST") if "body" in told else ["with a body"]
    return [f"{route}: {one}" for one in out if (route, one) not in KNOWN and ("*", one) not in KNOWN]
