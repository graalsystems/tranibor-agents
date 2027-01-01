# SPDX-License-Identifier: Apache-2.0
"""`servers/boondmanager.yaml`, the profile and the server agree: what is served is declared, with its governance."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from starlette.testclient import TestClient

from tranibor_boondmanager.app import build_app
from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.engines.fake import SCENES
from tranibor_boondmanager.profile import OPERATIONS, READS, WRITES

from .conftest import World
from .profile_schema import PROFILES, SHARED, declared_by, descriptor_schema, profile, served_tools, tool

PLUGIN = Path(__file__).resolve().parents[2]
DESCRIPTOR = PLUGIN / "servers" / "boondmanager.yaml"
WRITTEN = (
    "create_record",
    "update_records",
    "delete_record",
    "bulk_create_records",
    "bulk_update_records",
    "bulk_delete_records",
    "decide_reports",
    "set_flag",
    "attach_document",
    "delete_document",
)
RECORD_OPERATIONS = {
    "describe_record_types", "get_dictionary", "search_records", "get_record", "get_record_rights", "get_my_account",
    "run_report", "read_document", *WRITTEN, *(f"{name}_preview" for name in WRITTEN),
}  # fmt: skip
COMPENSATIONS = {
    "create_invoice_draft": "discard_invoice_draft",
    "validate_expense_line": "reopen_expense_line",
    "reject_expense_line": "reopen_expense_line",
    "log_activity": "delete_activity",
}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def operations() -> dict[str, dict[str, Any]]:
    """Those of the five profiles; `records/test_records_descriptor.py` reads the generic ones."""
    return {op["name"]: op for op in descriptor()["operations"] if op["name"] not in RECORD_OPERATIONS}


async def test_every_served_tool_is_declared_and_is_the_profiles(world: World) -> None:
    served = await world.mcp.tools()
    every_tool = set(served_tools())
    assert set(served) == {op["name"] for op in descriptor()["operations"]}
    assert set(served) - RECORD_OPERATIONS == set(operations()) == set(OPERATIONS) == every_tool
    # time-billing 19, hr-admin 5 (two shared with time-billing), crm 11, expenses 3 and purchases 5 (`get_provider`
    # shared)
    assert len(served) - 28 == 38 == 19 + 5 - len(SHARED) + 11 - 1 + 3 - 1 + 5 - 1
    for name, op in operations().items():
        for owner in declared_by(name):
            assert op["access"] == tool(name, owner)["access"] == ("read" if name in READS else "write"), name


def test_the_descriptor_implements_exactly_the_five_profiles_and_carries_their_schemas() -> None:
    assert descriptor()["implements"] == [
        "time-billing/time-billing@1",
        "hr-admin/hr-admin@1",
        "crm/crm@1",
        "expenses/expenses@1",
        "purchases/purchases@1",
    ]
    for owner in PROFILES:
        assert profile(owner)["name"] == owner and profile(owner)["version"] == 1
    for name, op in operations().items():
        assert op["input_schema"] == descriptor_schema(name, "input"), name
        assert op["output_schema"] == descriptor_schema(name, "output"), name


async def test_the_live_tools_accept_every_argument_the_profile_does(world: World) -> None:
    """A caller writes the profile's argument names; the live schema (`from`, not `from_`) takes them."""
    served = await world.mcp.tools()
    for name in served_tools():
        live = set(served[name].input_schema.get("properties", {}))
        wanted: set[str] = set()
        for owner in declared_by(name):
            declared = tool(name, owner)
            wanted |= set(declared["input"]["properties"]) | set(declared.get("platform_arguments") or [])
        assert wanted <= live, (name, sorted(wanted - live))
        assert live <= wanted, (name, sorted(live - wanted))


def test_every_write_needs_a_person_and_carries_the_idempotency_key_and_reads_do_not() -> None:
    for name, op in operations().items():
        if name in WRITES:
            assert op.get("human_approval") is True, name
            assert op.get("platform_arguments") == ["action_key"] == tool(name)["platform_arguments"], name
        else:
            assert not op.get("human_approval"), name
            assert "platform_arguments" not in op and "compensation" not in op, name


async def test_the_declared_compensations_fit_their_targets(world: World) -> None:
    declared = {name: op["compensation"] for name, op in operations().items() if "compensation" in op}
    assert {name: c["operation"] for name, c in declared.items()} == COMPENSATIONS
    served = await world.mcp.tools()
    for name, compensation in declared.items():
        schema = served[compensation["operation"]].input_schema
        given = set(compensation["arguments"])
        assert operations()[compensation["operation"]]["access"] == "write", name
        assert given <= set(schema["properties"]), name
        assert set(schema.get("required", [])) <= given | {"action_key"}, name
        assert "action_key" not in given, name


def _field_names(schema: Any) -> set[str]:
    """Every property name a schema declares, at any depth (descriptions are prose, not names)."""
    found: set[str] = set()
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                found |= set(value)
            found |= _field_names(value)
    elif isinstance(schema, list):
        for value in schema:
            found |= _field_names(value)
    return found


def test_no_schema_names_a_bank_detail_a_salary_or_a_payment() -> None:
    names = set(operations())
    for op in operations().values():
        names |= _field_names(op["input_schema"]) | _field_names(op["output_schema"])
    assert not [n for n in names if re.search(r"iban|\bbic\b|swift|bank|account_number|routing|sort_code", n, re.I)]
    assert not [
        n for n in names if re.search(r"salary|wage|gross|brut|remuneration|daily_?cost|charge_?factor", n, re.I)
    ]
    assert not [name for name in operations() if re.search(r"^(pay|transfer|wire|send|issue)(_|$)", name)]


def test_the_rest_of_the_descriptor() -> None:
    d = descriptor()
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/boondmanager-mcp@sha256:0{64}", d["image"])
    assert (d["name"], d["port"], d["protocol"], d["paths"]) == (
        "boondmanager",
        8080,
        "mcp-http",
        {"mcp": "/mcp", "health": "/healthz"},
    )
    assert "webhook" not in d
    properties = d["config_schema"]["properties"]
    assert set(d["secret_fields"]) == {"client_token", "client_key"} <= set(properties)
    assert properties["daily_call_limit"]["maximum"] == 1999 and properties["daily_call_limit"]["default"] == 1000
    assert set(d["config_schema"]["required"]) <= set(properties)
    assert set(d["egress"]["from_fields"]) == {"base_url"} <= set(properties)
    assert {p["x-env"] for p in properties.values()} == {
        "BOOND_BASE_URL", "BOOND_CLIENT_TOKEN", "BOOND_CLIENT_KEY", "BOOND_VALIDATOR_RESOURCE_ID",
        "BOOND_DAILY_CALL_LIMIT", "BOOND_DAILY_CALL_SHARE_PER_PERSON", "BOOND_INACTIVE_RESOURCE_STATES",
        "BOOND_INSTANCE", "BOOND_ENTITY", "BOOND_PAY_KINDS",
        "BOOND_INVOICE_STATES", "BOOND_ORDER_STATES", "BOOND_OPPORTUNITY_OUTCOMES", "BOOND_VERIFY_MEMBER_IDENTITY",
        "BOOND_SERVE_PAY_VARIABLES", "BOOND_WRITABLE_RECORD_TYPES", "BOOND_SENSITIVE_DATA", "BOOND_ALLOW_DELETE",
        "BOOND_CONFIRM_ARGUMENT",
    }  # fmt: skip
    # The check of a member's token (core ADR 0339): off unless an administrator turns it on, and the platform
    # sends the person's address with their token.
    assert properties["verify_member_identity"] == {**properties["verify_member_identity"], "type": "boolean"}
    assert properties["verify_member_identity"]["default"] is False
    assert d["member_email"] is True


def test_a_configuration_saved_before_0_4_0_is_still_accepted_and_nothing_else_unknown_is() -> None:
    """The console sends back the settings it stored: a removed field must not make every save a refusal."""
    schema = descriptor()["config_schema"]
    assert not [name for name in schema["properties"] if name == "read_engine" or name.startswith("postgres")]
    saved = {
        "base_url": "https://ui.boondmanager.example/api",
        "client_token": "c",
        "client_key": "k",
    }
    validator = jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(saved)
    assert validator.is_valid({**saved, "read_engine": "api", "postgres_schema": "raw"})
    assert not validator.is_valid({**saved, "user_token": "x"})


def test_every_field_of_the_form_is_one_the_settings_read_and_the_other_way_round() -> None:
    """A real configuration, built from the form's own names, starts; a limit the form refuses, the server refuses."""
    env = {
        "BOOND_BASE_URL": "https://ui.boondmanager.example/api",
        "BOOND_CLIENT_TOKEN": "c",
        "BOOND_CLIENT_KEY": "k",
        "BOOND_VALIDATOR_RESOURCE_ID": "7",
        "TRANIBOR_SERVER_TOKEN": "t",
    }
    settings = Settings.from_env(env)
    assert settings.daily_call_limit == 1000 and settings.validator_resource_id == 7
    with pytest.raises(ValueError, match="BOOND_DAILY_CALL_LIMIT"):
        Settings.from_env({**env, "BOOND_DAILY_CALL_LIMIT": "2000"})


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    d = descriptor()
    assert d["fake"] == {"env": {"BOOND_FAKE": "1"}, "scenes": list(SCENES)}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("TRANIBOR_", "CHOREGOS_"))}
    envs = {p["x-env"] for p in d["config_schema"]["properties"].values()}
    assert not variables & envs and "BOOND_FAKE_SCENE" not in envs
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True
    # Without them, the same environment is a real instance nobody configured: it refuses to start.
    with pytest.raises(ValueError, match="BOOND_BASE_URL"):
        build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}))


@pytest.mark.parametrize("scene", SCENES)
def test_every_declared_scene_starts_on_exactly_the_fake_env_plus_the_token(scene: str) -> None:
    env = {**descriptor()["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "t", "BOOND_FAKE_SCENE": scene}
    assert Settings.from_env(env).scene == scene
