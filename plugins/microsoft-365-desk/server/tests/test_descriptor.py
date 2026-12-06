# SPDX-License-Identifier: Apache-2.0
"""`servers/desk.yaml` and the server agree: what is served is declared, with its governance."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from mcp import Client
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from tranibor_m365_desk.app import build_app
from tranibor_m365_desk.config import SERVICE_HOSTS, Settings

PLUGIN = Path(__file__).resolve().parents[2]
DESCRIPTOR = PLUGIN / "servers" / "desk.yaml"
READS = {"tracker_fetch_item", "tracker_list_candidates", "tracker_parse_event", "classify_attachments"}
#: The writes of a finance mailbox, each floored to a person's approval.
FINANCE_WRITES = {"forward", "flag_fraud_risk"}
WRITES = {
    "tracker_create_item",
    "tracker_set_state",
    "tracker_comment",
    "tracker_upsert_status",
    "tracker_close",
    "reply",
    *FINANCE_WRITES,
}
#: The arguments the platform fills, never the agent.
PLATFORM_ARGUMENTS = {
    "tracker_comment": {"action_key"},
    "reply": {"action_key", "work_item_key"},
    "forward": {"action_key", "work_item_key"},
    "flag_fraud_risk": {"action_key"},
}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def operations() -> dict[str, dict[str, Any]]:
    return {op["name"]: op for op in descriptor()["operations"]}


def test_exactly_the_tracker_profile_and_reply_with_their_access() -> None:
    access = {name: op["access"] for name, op in operations().items()}
    assert access == {**dict.fromkeys(READS, "read"), **dict.fromkeys(WRITES, "write")}
    assert len(descriptor()["operations"]) == len(access)  # none declared twice


def test_only_the_finance_writes_are_floored_to_a_person() -> None:
    """`reply` waits for approval by default (a write); the organisation's policy may lower or raise it. The
    two writes of a finance mailbox are a floor no policy lowers: a forward leaves the mailbox, and a flag is
    the person's own sign that a message is a fraud."""
    floored = {name for name, op in operations().items() if op.get("human_approval") is True}
    assert floored == FINANCE_WRITES
    assert not [name for name, op in operations().items() if "human_approval" in op and name not in FINANCE_WRITES]
    assert not [name for name, op in operations().items() if "compensation" in op]


def test_every_finance_tool_declares_its_schemas_inside_the_profile_subset() -> None:
    """The core's validator reads `input_schema` and `output_schema` in the closed subset of JSON Schema its
    profiles use: any other keyword (oneOf, anyOf, uniqueItems, minItems…) makes it refuse the plugin."""
    allowed = {
        "type", "properties", "required", "additionalProperties", "items", "enum", "const", "minimum",
        "maximum", "minLength", "maxLength", "pattern", "format", "$ref", "$defs", "description", "title",
    }  # fmt: skip

    def outside(schema: Any, path: str) -> list[str]:
        if not isinstance(schema, dict):
            return []
        found = [f"{path}: {k}" for k in schema if k not in allowed]
        for container in ("properties", "$defs"):
            for name, sub in (schema.get(container) or {}).items():
                found += outside(sub, f"{path}/{name}")
        for single in ("items", "additionalProperties"):
            found += outside(schema.get(single), f"{path}/{single}")
        return found

    for name in ("classify_attachments", *FINANCE_WRITES):
        op = operations()[name]
        assert {"input_schema", "output_schema"} <= set(op), name
        assert not outside(op["input_schema"], f"{name}/input"), name
        assert not outside(op["output_schema"], f"{name}/output"), name
        schema = op["input_schema"]
        assert schema["additionalProperties"] is False
        # The agent never passes the platform's arguments.
        assert not set(op.get("platform_arguments", [])) & set(schema["properties"]), name


async def test_every_served_tool_is_declared_with_its_platform_arguments(server: MCPServer) -> None:
    async with Client(server) as client:
        served = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(served) == set(operations())
    for name, op in operations().items():
        assert set(op.get("platform_arguments", [])) == PLATFORM_ARGUMENTS.get(name, set()), name
        schema = served[name].input_schema
        for argument in op.get("platform_arguments", []):
            # Served, and optional: the platform validates the agent's arguments before it fills its own.
            assert argument in schema.get("properties", {}), name
            assert argument not in schema.get("required", []), name


def test_the_rest_of_the_descriptor() -> None:
    d = descriptor()
    assert d["name"] == "desk"
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/microsoft-365-desk-mcp@sha256:0{64}", d["image"])
    assert (d["port"], d["protocol"], d["paths"], d["implements"]) == (
        8080,
        "mcp-http",
        {"mcp": "/mcp", "health": "/healthz"},
        ["tracker"],
    )
    # The Bot Connector's JWT reaches tracker_parse_event (the core's ADR 0198).
    assert d["webhook"] == {"path": "/events", "forward_authorization": True}
    assert d["secret_fields"] == ["client_secret"]
    properties = d["config_schema"]["properties"]
    assert {p["x-env"] for p in properties.values()} == {
        "M365_DESK_TENANT_ID",
        "M365_DESK_CLIENT_ID",
        "M365_DESK_CLIENT_SECRET",
        "M365_DESK_MAILBOX",
        "M365_DESK_TEAMS",
        "M365_DESK_CATEGORIES",
        "M365_DESK_FORWARD_TARGETS",
        "M365_DESK_BOT_APP_ID",
        "M365_DESK_BOT_TENANT_ID",
        "M365_DESK_SERVICE_URL",
        "M365_DESK_START_LABEL",
    }
    assert d["config_schema"]["required"] == ["tenant_id", "client_id", "client_secret"]


def test_egress_is_microsoft_and_nothing_else() -> None:
    hosts = descriptor()["egress"]["hosts"]
    assert hosts == ["graph.microsoft.com", "login.microsoftonline.com", "login.botframework.com", *SERVICE_HOSTS]
    # The configured service URL can only name an allowed host: the schema's pattern says so too.
    assert descriptor()["config_schema"]["properties"]["service_url"]["pattern"].startswith(
        r"^https://smba\.trafficmanager\.net/"
    )


def test_bot_tenant_id_has_no_default_so_an_empty_one_is_a_single_tenant_bot() -> None:
    """A default `botframework.com` would make every new bot (single-tenant, Azure Bot's default type) ask
    the wrong tenant for its token; empty means `tenant_id`, and `botframework.com` is said explicitly."""
    field = descriptor()["config_schema"]["properties"]["bot_tenant_id"]
    assert "default" not in field
    pattern = re.compile(field["pattern"])
    for accepted in ("", "botframework.com", "0f6f2f1c-1111-4222-8333-444455556666"):
        assert pattern.match(accepted), accepted
    assert not pattern.match("common")


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    """`fake` (core #1372): the platform runs an eval instance with exactly these variables and its own
    token, nothing of the configuration. They switch the server to its seeded tenant; none is the
    platform's (`CHOREGOS_*`) nor one a configuration field reaches."""
    d = descriptor()
    assert d["fake"] == {"env": {"M365_DESK_FAKE": "1"}, "scenes": ["default"]}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("CHOREGOS_", "TRANIBOR_"))}
    assert not variables & {p["x-env"] for p in d["config_schema"]["properties"].values()}
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True
    # Without them, the same environment is a real tenant nobody configured: it refuses to start.
    with pytest.raises(ValueError, match="M365_DESK_TENANT_ID"):
        build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}))


def test_the_plugin_requires_the_first_core_that_forwards_authorization() -> None:
    manifest = yaml.safe_load((PLUGIN / "plugin.yaml").read_text())
    assert manifest["metadata"]["core"] == ">=0.30.0,<1.0.0"
    assert manifest["contents"]["servers"] == ["servers/desk.yaml"]


def test_tracker_comment_says_it_writes_nothing() -> None:
    """The platform's comments are for its own readers: neither the declaration nor the tool may promise a
    reply to the requester."""
    description = operations()["tracker_comment"]["description"].lower()
    assert "reply" not in description and "requester" in description and "nothing" in description
    from tranibor_m365_desk import app

    source = Path(app.__file__).read_text()
    docstring = source.split("async def tracker_comment", 1)[1].split('"""')[1].lower()
    assert "reply" not in docstring.replace("`reply`", "") and "nothing" in docstring
