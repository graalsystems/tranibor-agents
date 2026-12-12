# SPDX-License-Identifier: Apache-2.0
"""Loads the profile the suite checks against: the plugin's own `profiles/documents.yaml`."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path
from typing import Any

import yaml

PROFILE_ID = "documents/documents@1"
#: Overrides the location (for a checkout laid out differently, or a profile under review).
ENV = "TRANIBOR_DOCUMENTS_PROFILE"


def profile_path() -> Path:
    if os.environ.get(ENV):
        return Path(os.environ[ENV])
    # <plugin>/conformance/src/tranibor_documents_conformance/profile.py -> <plugin>/profiles/documents.yaml
    return Path(__file__).resolve().parents[3] / "profiles" / "documents.yaml"


@cache
def load_profile() -> dict[str, Any]:
    path = profile_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"the documents profile is not at {path}: install this package from the repository's "
            f"plugins/documents/conformance (editable), or set {ENV}"
        )
    loaded = yaml.safe_load(path.read_text())
    assert isinstance(loaded, dict) and loaded["name"] == "documents" and loaded["version"] == 1
    return loaded


def tools() -> dict[str, dict[str, Any]]:
    return {t["name"]: t for t in load_profile()["tools"]}


def with_defs(schema: dict[str, Any]) -> dict[str, Any]:
    return {**schema, "$defs": load_profile().get("$defs", {})}


def input_schema(tool: str) -> dict[str, Any]:
    return with_defs(tools()[tool]["input"])


def output_schema(tool: str) -> dict[str, Any]:
    return with_defs(tools()[tool]["output"])
