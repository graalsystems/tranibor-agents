# SPDX-License-Identifier: Apache-2.0
"""Loads the profiles the suites check against: the plugin's own `profiles/<name>.yaml`."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path
from typing import Any

import yaml

#: Overrides the directory of the profiles (a checkout laid out differently, or a profile under review).
ENV = "TRANIBOR_INFRASTRUCTURE_PROFILES"


def profile_path(name: str) -> Path:
    # <plugin>/conformance/src/tranibor_infrastructure_conformance/profile.py -> <plugin>/profiles
    default = Path(__file__).resolve().parents[3] / "profiles"
    return Path(os.environ.get(ENV) or default) / f"{name}.yaml"


@cache
def load_profile(name: str) -> dict[str, Any]:
    path = profile_path(name)
    if not path.is_file():
        raise FileNotFoundError(
            f"the {name} profile is not at {path}: install this package from the repository's "
            f"plugins/infrastructure/conformance (editable), or set {ENV}"
        )
    loaded = yaml.safe_load(path.read_text())
    assert isinstance(loaded, dict) and loaded["name"] == name and loaded["version"] == 1
    return loaded


def tools(name: str) -> dict[str, dict[str, Any]]:
    return {t["name"]: t for t in load_profile(name)["tools"]}


def output_schema(name: str, tool: str) -> dict[str, Any]:
    return {**tools(name)[tool]["output"], "$defs": load_profile(name).get("$defs", {})}
