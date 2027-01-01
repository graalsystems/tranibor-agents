# SPDX-License-Identifier: Apache-2.0
"""`servers/microsoft-365.yaml` and the server agree: what is served is declared, reads only, and the
connector's configuration cannot widen what the person consents to."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from starlette.testclient import TestClient

from tranibor_microsoft_365.app import build_app
from tranibor_microsoft_365.config import Settings

from .conftest import Mcp

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "microsoft-365.yaml"
TENANT = "0b1c2d3e-4f50-4617-8293-a4b5c6d7e8f9"
CLIENT = "11111111-2222-4333-8444-555555555555"
CONFIG: dict[str, Any] = {
    "identity_modes": ["user_consent"],
    "user_consent": {
        "authorization_endpoint": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize",
        "token_endpoint": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token",
        "client_id": CLIENT,
        "client_secret_ref": "env:CONNECTOR_MICROSOFT_365_CLIENT_SECRET",
        "scopes": ["offline_access", "Calendars.Read"],
    },
}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def operations() -> dict[str, dict[str, Any]]:
    return {op["name"]: op for op in descriptor()["operations"]}


def errors(config: dict[str, Any]) -> list[str]:
    validator = jsonschema.Draft202012Validator(descriptor()["config_schema"])
    return [e.message for e in validator.iter_errors(config)]


READS = {"list_events_with", "search_mail_with", "search_chats_with", "list_messages", "read_message"}
WRITES = {
    "create_draft",
    "send_draft",
    "draft_reply",
    "send_reply",
    "create_event",
    "update_event",
    "save_attachment_to_site",
    "send_chat_message",
}


def test_every_served_tool_is_declared_and_the_reads_are_reads(mcp: Mcp) -> None:
    served = {tool["name"] for tool in mcp.rpc("tools/list", {})["tools"]}
    assert served == set(operations()) == READS | WRITES
    for name in READS:
        op = operations()[name]
        assert op["access"] == "read", name
        assert not {"human_approval", "compensation", "platform_arguments"} & set(op), name


def test_every_write_is_under_the_human_approval_floor_and_takes_the_platform_s_key() -> None:
    """The floor is the core's (`human_approval: true` is never lowered by an organisation); the key is the
    platform's, never the agent's. Remove either from a write and this fails."""
    for name in WRITES:
        op = operations()[name]
        assert op["access"] == "write", name
        assert op["human_approval"] is True, name
        assert op["platform_arguments"] == ["action_key"], name


def test_the_platform_s_key_is_an_argument_of_every_write(mcp: Mcp) -> None:
    for tool in mcp.rpc("tools/list", {})["tools"]:
        if tool["name"] in WRITES:
            assert "action_key" in tool["inputSchema"]["required"], tool["name"]


def test_the_rest_of_the_descriptor() -> None:
    d = descriptor()
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/microsoft-365-mcp@sha256:[0-9a-f]{64}", d["image"])
    assert (d["name"], d["port"], d["protocol"], d["paths"]) == (
        "microsoft-365",
        8080,
        "mcp-http",
        {"mcp": "/mcp", "health": "/healthz"},
    )
    assert d["egress"] == {"hosts": ["graph.microsoft.com"]}
    assert "secret_fields" not in d  # the server holds no credential
    assert not {"implements", "webhook"} & set(d)


def test_the_consent_configuration_is_accepted_for_both_stages() -> None:
    assert errors(CONFIG) == []
    stage_3 = copy.deepcopy(CONFIG)
    stage_3["user_consent"]["scopes"] = ["offline_access", "Calendars.Read", "Mail.Read", "Chat.Read"]
    assert errors(stage_3) == []
    stage_4 = copy.deepcopy(CONFIG)
    stage_4["user_consent"]["scopes"] = sorted(
        descriptor()["config_schema"]["properties"]["user_consent"]["properties"]["scopes"]["items"]["enum"]
    )
    assert errors(stage_4) == []
    stage_5 = copy.deepcopy(stage_4)
    assert {"Chat.Create", "ChatMessage.Send"} <= set(stage_5["user_consent"]["scopes"])
    assert errors(stage_5) == []
    assert errors({}) == []  # a connector nobody configured yet: the server still deploys, and serves no one


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("identity_modes",), ["service"]),
        (("identity_modes",), ["user_consent", "service"]),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "Mail.ReadWrite.All"]),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "Sites.ReadWrite.All"]),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "Files.ReadWrite.All"]),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "Mail.Send.All"]),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "Chat.ReadWrite"]),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "Chat.ReadWrite.All"]),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "ChannelMessage.Send"]),
        (("delegations",), ["a-list"]),
        (("delegations",), {"camille.martin@example.test": "desk@example.test"}),
        (("delegations",), {"camille.martin@example.test": ["not an address"]}),
        (("user_consent", "scopes"), ["offline_access", "Calendars.Read", "https://graph.microsoft.com/.default"]),
        (("user_consent", "scopes"), ["offline_access", "Mail.Read"]),
        (("user_consent", "scopes"), ["Calendars.Read"]),
        (("user_consent", "authorization_endpoint"), "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"),
        (("user_consent", "token_endpoint"), "https://login.microsoftonline.com/organizations/oauth2/v2.0/token"),
        (("user_consent", "token_endpoint"), f"https://login.evil.example/{TENANT}/oauth2/v2.0/token"),
        (("user_consent", "client_secret_ref"), "a-secret-in-clear"),
        (("user_consent", "revocation_endpoint"), "https://login.microsoftonline.com/x"),
        (("url",), "https://graph.microsoft.com"),
    ],
)
def test_the_configuration_cannot_widen_the_consent(path: tuple[str, ...], value: Any) -> None:
    config = copy.deepcopy(CONFIG)
    target = config
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert errors(config), path


def test_the_delegations_are_accepted_as_an_object_of_addresses() -> None:
    config = {
        **CONFIG,
        "delegations": {"camille.martin@example.test": ["desk@example.test", "jordan.leroy@example.test"]},
    }
    assert errors(config) == []


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    """`fake` (core #1372): the platform runs an eval instance with exactly these variables and its own
    token. They switch the server to its seeded tenant; none is the platform's nor one a field reaches."""
    d = descriptor()
    assert d["fake"] == {"env": {"M365_FAKE": "1"}, "scenes": ["default"]}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("TRANIBOR_", "CHOREGOS_"))}
    reached = {p.get("x-env", name.upper()) for name, p in d["config_schema"]["properties"].items()}
    assert not variables & reached
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True
