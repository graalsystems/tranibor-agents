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
from tranibor_boondmanager_records.registry import FAMILIES, FORBIDDEN, WRITABLE

PLUGIN = Path(__file__).resolve().parents[2]
DESCRIPTOR = PLUGIN / "servers" / "boondmanager-records.yaml"
RESENT = {"update_records", "decide_reports", "set_flag"}
WRITES = {"create_record", "delete_record", "attach_document", "delete_document", *RESENT}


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
        assert {*preview["input_schema"]["properties"], "confirm"} == {*listed[name]["input_schema"]["properties"]}
        assert listed[name]["input_schema"]["properties"]["confirm"]["type"] == "boolean"
        assert preview["input_schema"]["required"] == listed[name]["input_schema"]["required"]
    assert {n for n, op in listed.items() if "destructive" in op.get("effects", [])} == {
        "delete_record",
        "delete_document",
    }
    assert {name for name, op in listed.items() if "platform_arguments" in op} == RESENT
    assert all("action_key" not in listed[name]["input_schema"]["properties"] for name in RESENT)


def test_the_form_and_the_settings_know_the_same_fields() -> None:
    declared = descriptor()
    properties = declared["config_schema"]["properties"]
    # the platform reads that one: it is how it asks a write what it would do before it makes a card (core ADR 0284)
    asked_first = properties.pop("confirm_argument")
    # the platform stores no default of a schema: one here would look set and would not be
    assert asked_first["enum"] == ["confirm"] and "default" not in asked_first
    env = {p["x-env"] for p in (*properties.values(), asked_first)}
    source = (PLUGIN / "server" / "src" / "tranibor_boondmanager_records" / "config.py").read_text()
    assert all(f'"{name}"' in source for name in env)
    limit = properties["daily_call_limit"]
    assert (limit["default"], limit["maximum"]) == (DEFAULT_DAILY_CALL_LIMIT, MAX_DAILY_CALL_LIMIT)
    assert properties["allow_delete"]["default"] is False
    assert properties["verify_member_identity"]["default"] is True and declared["member_email"] is True
    assert all(name in properties["writable_record_types"]["description"] for name in WRITABLE)
    assert all(name in properties["sensitive_data"]["description"] for name in FAMILIES)
    assert "default" not in properties["sensitive_data"] and "default" not in properties["writable_record_types"]
    assert set(declared["secret_fields"]) == {"client_token", "client_key"}
    assert not [name for name in properties if FORBIDDEN.search(name)]
    assert declared["image"].endswith("boondmanager-records-mcp@sha256:" + "0" * 64)


def test_the_declared_fake_starts_and_no_form_field_reaches_it() -> None:
    declared = descriptor()
    fake = declared["fake"]["env"]
    assert not set(fake) & {p.get("x-env") for p in declared["config_schema"]["properties"].values()}
    with TestClient(build_app(Settings.from_env({**fake, "TRANIBOR_SERVER_TOKEN": "t"}))) as client:
        assert client.get("/healthz").json()["fake"] is True
    with pytest.raises(ValueError, match="BOOND_BASE_URL"):
        Settings.from_env({"TRANIBOR_SERVER_TOKEN": "t"})
