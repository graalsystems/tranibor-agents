# SPDX-License-Identifier: Apache-2.0
"""The profiles the server implements as a test oracle: `time-billing/time-billing@1`, `hr-admin/hr-admin@1`,
`crm/crm@1`, `expenses/expenses@1` and `purchases/purchases@1`.

`validate_output(tool, value)` checks a tool's answer against the output schema of EVERY profile that declares the
tool, `validate_input` does the same for arguments, and `descriptor_schema(tool, "input")` is the schema a server
descriptor must carry (the profile's, with the `$defs` it reaches written at its root: the form the core's validator
compares).

Two tools are in several profiles. `get_provider` has the same shape in all five. `list_absences` differs, and the
server must keep both (the core checks, per profile, that the server's input accepts what the profile's does and that
its output is accepted by the profile's): its input is the hr-admin one, which is the wider (`email`, `parental`), and
its output is the hr-admin shape (closed, with the work e-mail) with time-billing's narrower `kind`, so no absence is
ever answered `parental`, which time-billing's closed enum refuses (`served_tool`).
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

PLUGINS = Path(__file__).resolve().parents[3]
PROFILES = {
    "time-billing": PLUGINS / "time-billing" / "profiles" / "time-billing.yaml",
    "hr-admin": PLUGINS / "hr-admin" / "profiles" / "hr-admin.yaml",
    "crm": PLUGINS / "crm" / "profiles" / "crm.yaml",
    "expenses": PLUGINS / "expenses" / "profiles" / "expenses.yaml",
    "purchases": PLUGINS / "purchases" / "profiles" / "purchases.yaml",
}
#: The tools more than one profile declares (`get_provider` is in the five).
SHARED = ("get_provider", "list_absences")


def profile(name: str = "time-billing") -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(PROFILES[name].read_text())
    assert isinstance(loaded, dict)
    return loaded


def declared_by(name: str) -> list[str]:
    """The profiles that declare the tool `name`."""
    return [p for p in PROFILES if any(t["name"] == name for t in profile(p)["tools"])]


def served_tools() -> list[str]:
    """Every tool the server serves: the union of the profiles' tools, in the order of the profiles."""
    seen: list[str] = []
    for p in PROFILES:
        seen.extend(t["name"] for t in profile(p)["tools"] if t["name"] not in seen)
    return seen


def tool(name: str, owner: str | None = None) -> dict[str, Any]:
    """The tool as one profile declares it (`owner`), by default the first profile that does."""
    owner = owner or declared_by(name)[0]
    found = next(t for t in profile(owner)["tools"] if t["name"] == name)
    assert isinstance(found, dict)
    return found


def served_tool(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """`(tool, $defs)` as the server declares and serves it: the profile's, or for `list_absences` the merge."""
    owners = declared_by(name)
    if len(owners) == 1:
        return tool(name, owners[0]), profile(owners[0])["$defs"]
    hr = copy.deepcopy(tool(name, "hr-admin"))
    defs = copy.deepcopy(profile("hr-admin")["$defs"])
    if name == "list_absences":
        narrow = profile("time-billing")["$defs"]["absence"]["properties"]["kind"]["enum"]
        assert set(narrow) < set(defs["absence"]["properties"]["kind"]["enum"])
        defs["absence"]["properties"]["kind"] = {"type": "string", "enum": list(narrow)}
    return hr, defs


def _reaches(schema: Any, defs: dict[str, Any], seen: set[str]) -> None:
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str):
            match = re.fullmatch(r"#/\$defs/([A-Za-z_][A-Za-z0-9_-]*)", ref)
            assert match, ref
            name = match.group(1)
            if name not in seen:
                seen.add(name)
                _reaches(defs[name], defs, seen)
        for value in schema.values():
            _reaches(value, defs, seen)
    elif isinstance(schema, list):
        for value in schema:
            _reaches(value, defs, seen)


def descriptor_schema(name: str, which: str) -> dict[str, Any]:
    """The `input` or `output` of a tool as the server serves it, with the `$defs` it reaches at its root."""
    served, defs = served_tool(name)
    schema: dict[str, Any] = copy.deepcopy(served[which])
    seen: set[str] = set()
    _reaches(schema, defs, seen)
    if seen:
        schema["$defs"] = {key: copy.deepcopy(defs[key]) for key in sorted(seen)}
    return schema


def _validate(schema: dict[str, Any], value: Any, where: str) -> None:
    errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: list(map(str, e.path)))
    assert not errors, where + ": " + "; ".join(f"{'/'.join(map(str, e.path))}: {e.message}" for e in errors[:5])


def _as_declared(name: str, owner: str, which: str) -> dict[str, Any]:
    """A tool's schema as ONE profile declares it, with its `$defs` at the root."""
    defs = profile(owner)["$defs"]
    schema: dict[str, Any] = copy.deepcopy(tool(name, owner)[which])
    seen: set[str] = set()
    _reaches(schema, defs, seen)
    if seen:
        schema["$defs"] = {key: copy.deepcopy(defs[key]) for key in sorted(seen)}
    return schema


def validate_output(name: str, value: Any) -> None:
    """The answer fits the output of every profile that declares the tool."""
    for owner in declared_by(name):
        _validate(_as_declared(name, owner, "output"), value, f"{name} output ({owner})")


def validate_input(name: str, value: Any) -> None:
    """The arguments fit the input of at least one profile that declares the tool (the server takes the wider)."""
    _validate(descriptor_schema(name, "input"), value, f"{name} input")
