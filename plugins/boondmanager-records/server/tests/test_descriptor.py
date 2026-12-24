# SPDX-License-Identifier: Apache-2.0
"""`servers/boondmanager-records.yaml` and the server agree: what is served is declared, with its governance."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
import yaml
from starlette.testclient import TestClient

from tranibor_boondmanager_records.app import build_app
from tranibor_boondmanager_records.config import DEFAULT_DAILY_CALL_LIMIT, MAX_DAILY_CALL_LIMIT, Settings
from tranibor_boondmanager_records.registry import FORBIDDEN, WRITABLE

PLUGIN = Path(__file__).resolve().parents[2]
DESCRIPTOR = PLUGIN / "servers" / "boondmanager-records.yaml"
WRITES = {"create_record", "update_records", "delete_record"}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def operations() -> dict[str, dict[str, Any]]:
    return {op["name"]: op for op in descriptor()["operations"]}


async def test_the_operations_are_the_ones_the_script_writes() -> None:
    spec = importlib.util.spec_from_file_location("render", PLUGIN / "server" / "scripts" / "render_descriptor.py")
    assert spec and spec.loader
    render = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render)
    text = DESCRIPTOR.read_text()
    assert render.render(text, await render.operations()) == text, "run scripts/render_descriptor.py"


def test_every_write_waits_for_a_person_and_has_its_preview() -> None:
    listed = operations()
    assert {name for name, op in listed.items() if op["access"] == "write"} == WRITES
    for name in WRITES:
        assert listed[name]["human_approval"] is True
        preview = listed[f"{name}_preview"]
        assert preview["access"] == "read" and "human_approval" not in preview
        assert preview["input_schema"]["properties"].keys() == listed[name]["input_schema"]["properties"].keys()
        assert preview["input_schema"]["required"] == listed[name]["input_schema"]["required"]
    assert listed["delete_record"]["effects"] == ["destructive"]
    assert [name for name, op in listed.items() if "platform_arguments" in op] == ["update_records"]
    assert "action_key" not in listed["update_records"]["input_schema"]["properties"]


def test_the_form_and_the_settings_know_the_same_fields() -> None:
    declared = descriptor()
    properties = declared["config_schema"]["properties"]
    env = {p["x-env"] for p in properties.values()}
    source = (PLUGIN / "server" / "src" / "tranibor_boondmanager_records" / "config.py").read_text()
    assert all(f'"{name}"' in source for name in env)
    limit = properties["daily_call_limit"]
    assert (limit["default"], limit["maximum"]) == (DEFAULT_DAILY_CALL_LIMIT, MAX_DAILY_CALL_LIMIT)
    assert properties["allow_delete"]["default"] is False
    assert properties["verify_member_identity"]["default"] is True and declared["member_email"] is True
    assert all(name in properties["writable_record_types"]["description"] for name in WRITABLE)
    assert set(declared["secret_fields"]) == {"client_token", "client_key"}
    assert not [name for name in properties if FORBIDDEN.search(name)]
    assert declared["image"].endswith("boondmanager-records-mcp@sha256:" + "0" * 64)


def test_the_declared_fake_starts_and_no_form_field_reaches_it() -> None:
    declared = descriptor()
    fake = declared["fake"]["env"]
    assert not set(fake) & {p["x-env"] for p in declared["config_schema"]["properties"].values()}
    with TestClient(build_app(Settings.from_env({**fake, "TRANIBOR_SERVER_TOKEN": "t"}))) as client:
        assert client.get("/healthz").json()["fake"] is True
    with pytest.raises(ValueError, match="BOOND_BASE_URL"):
        Settings.from_env({"TRANIBOR_SERVER_TOKEN": "t"})
