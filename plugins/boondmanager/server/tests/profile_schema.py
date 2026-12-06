# SPDX-License-Identifier: Apache-2.0
"""The time-billing profile as a test oracle: `plugins/time-billing/profiles/time-billing.yaml`, read as it is.

`validate_output(tool, value)` checks a tool's answer against the profile's output schema, `validate_input`
does the same for arguments, and `descriptor_schema(tool, "input")` is the schema a server descriptor must carry
(the profile's, with the `$defs` it reaches written at its root: the form the core's validator compares).
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

PROFILE = Path(__file__).resolve().parents[3] / "time-billing" / "profiles" / "time-billing.yaml"


def profile() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(PROFILE.read_text())
    assert isinstance(loaded, dict)
    return loaded


def tool(name: str) -> dict[str, Any]:
    found = next(t for t in profile()["tools"] if t["name"] == name)
    assert isinstance(found, dict)
    return found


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
    """The profile's `input` or `output` of a tool, with the `$defs` it reaches at its root."""
    defs = profile()["$defs"]
    schema: dict[str, Any] = copy.deepcopy(tool(name)[which])
    seen: set[str] = set()
    _reaches(schema, defs, seen)
    if seen:
        schema["$defs"] = {key: copy.deepcopy(defs[key]) for key in sorted(seen)}
    return schema


def _validate(schema: dict[str, Any], value: Any, where: str) -> None:
    errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: list(map(str, e.path)))
    assert not errors, where + ": " + "; ".join(f"{'/'.join(map(str, e.path))}: {e.message}" for e in errors[:5])


def validate_output(name: str, value: Any) -> None:
    _validate(descriptor_schema(name, "output"), value, f"{name} output")


def validate_input(name: str, value: Any) -> None:
    _validate(descriptor_schema(name, "input"), value, f"{name} input")
