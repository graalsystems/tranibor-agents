# SPDX-License-Identifier: Apache-2.0
"""`servers/documents-sharepoint.yaml` and the server agree: what is served is declared, reads only, repeats the
profile's schemas, and the connector's configuration cannot widen what the person consents to."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from starlette.testclient import TestClient

from tranibor_documents_sharepoint.app import build_app
from tranibor_documents_sharepoint.config import Settings

from .conftest import Mcp

PLUGIN = Path(__file__).resolve().parents[2]
DESCRIPTOR = PLUGIN / "servers" / "documents-sharepoint.yaml"
PROFILE = PLUGIN.parent / "documents" / "profiles" / "documents.yaml"
TENANT = "0b1c2d3e-4f50-4617-8293-a4b5c6d7e8f9"
CLIENT = "11111111-2222-4333-8444-555555555555"
SCOPES = ["offline_access", "Files.Read.All", "Sites.Read.All"]
CONFIG: dict[str, Any] = {
    "graph_url": "https://graph.microsoft.com",
    "identity_modes": ["user_consent"],
    "user_consent": {
        "authorization_endpoint": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize",
        "token_endpoint": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token",
        "client_id": CLIENT,
        "client_secret_ref": "env:CONNECTOR_DOCUMENTS_SHAREPOINT_CLIENT_SECRET",
        "scopes": SCOPES,
    },
}
TOOLS = {"get_provider", "search_documents", "read_document", "list_containers"}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def profile() -> dict[str, Any]:
    loaded = yaml.safe_load(PROFILE.read_text())
    assert isinstance(loaded, dict)
    return loaded


def operations() -> dict[str, dict[str, Any]]:
    return {op["name"]: op for op in descriptor()["operations"]}


def errors(config: dict[str, Any]) -> list[str]:
    validator = jsonschema.Draft202012Validator(descriptor()["config_schema"])
    return [e.message for e in validator.iter_errors(config)]


def test_every_served_tool_is_declared_and_is_a_read(mcp: Mcp) -> None:
    served = {tool["name"] for tool in mcp.rpc("tools/list", {})["tools"]}
    assert served == set(operations()) == TOOLS
    for name, op in operations().items():
        assert op["access"] == "read", name
        assert not {"human_approval", "compensation", "platform_arguments", "effects"} & set(op), name


def test_the_operations_are_the_profiles_tools_with_the_profiles_schemas() -> None:
    """The descriptor repeats each tool's input and output schema (the core compares them with the profile's);
    this fails when a copy drifts from the profile, whatever the comparison would say."""
    defs = profile()["$defs"]
    for tool in profile()["tools"]:
        op = operations()[tool["name"]]
        assert op["input_schema"] == tool["input"], tool["name"]
        output = dict(op["output_schema"])
        used = output.pop("$defs", {})
        assert output == tool["output"], tool["name"]
        assert all(defs[k] == v for k, v in used.items()), tool["name"]


def test_the_rest_of_the_descriptor() -> None:
    d = descriptor()
    assert d["implements"] == ["documents/documents@1"]
    assert re.fullmatch(
        r"ghcr\.io/graalsystems/tranibor-agents/documents-sharepoint-mcp@sha256:[0-9a-f]{64}", d["image"]
    )
    assert (d["name"], d["port"], d["protocol"], d["paths"]) == (
        "documents-sharepoint",
        8080,
        "mcp-http",
        {"mcp": "/mcp", "health": "/healthz"},
    )
    # `hosts` and `from_fields` are exclusive in the core's schema, and a field gives one https address: Graph is a
    # fixed field (an enum of one value), and the tenant's two hosts are optional fields of their own.
    assert d["egress"] == {"from_fields": ["graph_url", "sharepoint_url", "onedrive_url"]}
    properties = d["config_schema"]["properties"]
    assert properties["graph_url"]["enum"] == ["https://graph.microsoft.com"]
    assert d["config_schema"]["required"] == ["graph_url"], "Graph is the one host that is never optional"
    assert (
        "sharepoint_url" not in d["config_schema"]["required"] and "onedrive_url" not in d["config_schema"]["required"]
    )
    assert "secret_fields" not in d  # the server holds no credential
    assert "member_secret_fields" not in d and "webhook" not in d


def test_the_manifest_requires_the_profile_plugin_and_lists_the_server() -> None:
    manifest = yaml.safe_load((PLUGIN / "plugin.yaml").read_text())
    assert manifest["requires"]["plugins"] == [{"name": "documents", "version": ">=0.1.0,<1.0.0"}]
    assert manifest["contents"] == {
        "procedures": ["procedures/*.md"],
        "servers": ["servers/documents-sharepoint.yaml"],
    }


def test_the_consent_configuration_is_accepted() -> None:
    assert errors(CONFIG) == []
    assert errors({}) == ["'graph_url' is a required property"], "Graph's address is the one thing that is required"
    reordered = copy.deepcopy(CONFIG)
    reordered["user_consent"]["scopes"] = list(reversed(SCOPES))
    assert errors(reordered) == []


HOSTS_SET = {"sharepoint_url": "https://contoso.sharepoint.com", "onedrive_url": "https://contoso-my.sharepoint.com"}


def test_the_tenants_hosts_are_optional_and_are_accepted_as_urls_of_the_tenant() -> None:
    assert errors({**CONFIG, **HOSTS_SET}) == []
    assert errors({**CONFIG, "sharepoint_url": "https://contoso.sharepoint.com/"}) == []
    assert errors({**CONFIG, "sharepoint_url": "https://contoso.sharepoint.com"}) == []  # one without the other


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sharepoint_url", "http://contoso.sharepoint.com"),
        ("sharepoint_url", "https://contoso.sharepoint.com/sites/team"),
        ("sharepoint_url", "https://contoso.sharepoint.com:8443"),
        ("sharepoint_url", "https://user@contoso.sharepoint.com"),
        ("sharepoint_url", "https://sharepoint.com.evil.example"),
        ("sharepoint_url", "https://evil.example"),
        ("sharepoint_url", "https://*.sharepoint.com"),
        ("sharepoint_url", "https://graph.microsoft.com"),
        ("sharepoint_url", ["https://contoso.sharepoint.com"]),
        ("sharepoint_url", "contoso.sharepoint.com"),
        ("onedrive_url", "https://contoso.sharepoint.com"),
        ("onedrive_url", "https://contoso-my.sharepoint.com.evil.example"),
        ("onedrive_url", "https://evil.example/-my.sharepoint.com"),
        ("graph_url", "https://graph.microsoft.us"),
        ("graph_url", "https://evil.example"),
        ("graph_url", "http://graph.microsoft.com"),
    ],
)
def test_a_tenant_host_cannot_be_anything_but_a_sharepoint_one(field: str, value: Any) -> None:
    assert errors({**CONFIG, field: value}), (field, value)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("identity_modes",), ["service"]),
        (("identity_modes",), ["user_consent", "service"]),
        # exactly the three scopes search and read need: none missing, none more
        (("user_consent", "scopes"), ["offline_access", "Files.Read.All"]),
        (("user_consent", "scopes"), ["offline_access", "Sites.Read.All"]),
        (("user_consent", "scopes"), ["Files.Read.All", "Sites.Read.All"]),
        (("user_consent", "scopes"), [*SCOPES, "Files.ReadWrite.All"]),
        (("user_consent", "scopes"), [*SCOPES, "Sites.ReadWrite.All"]),
        (("user_consent", "scopes"), [*SCOPES, "Sites.Selected"]),
        (("user_consent", "scopes"), [*SCOPES, "Mail.Read"]),
        (("user_consent", "scopes"), [*SCOPES, "User.Read"]),
        (("user_consent", "scopes"), [*SCOPES, "https://graph.microsoft.com/.default"]),
        (("user_consent", "scopes"), [*SCOPES, "Files.Read.All"]),
        (("user_consent", "authorization_endpoint"), "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"),
        (("user_consent", "token_endpoint"), "https://login.microsoftonline.com/organizations/oauth2/v2.0/token"),
        (("user_consent", "token_endpoint"), f"https://login.evil.example/{TENANT}/oauth2/v2.0/token"),
        (("user_consent", "client_secret_ref"), "a-secret-in-clear"),
        (("user_consent", "revocation_endpoint"), "https://login.microsoftonline.com/x"),
        (("url",), "https://graph.microsoft.com"),
        (("delegations",), {"camille.martin@example.test": ["desk@example.test"]}),
    ],
)
def test_the_configuration_cannot_widen_the_consent(path: tuple[str, ...], value: Any) -> None:
    config = copy.deepcopy(CONFIG)
    target = config
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert errors(config), path


def test_the_server_reads_the_two_tenant_hosts_from_the_variables_the_descriptor_names() -> None:
    from tranibor_documents_sharepoint.config import DOWNLOAD_HOST_ENVS

    properties = descriptor()["config_schema"]["properties"]
    assert (properties["sharepoint_url"]["x-env"], properties["onedrive_url"]["x-env"]) == DOWNLOAD_HOST_ENVS
    settings = Settings.from_env(
        {
            properties["sharepoint_url"]["x-env"]: HOSTS_SET["sharepoint_url"],
            properties["onedrive_url"]["x-env"]: HOSTS_SET["onedrive_url"],
        }
    )
    assert settings.download_hosts == {"contoso.sharepoint.com", "contoso-my.sharepoint.com"}


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    """`fake` (core #1372): the platform runs an eval instance with exactly these variables and its own
    token. They switch the server to its seeded tenant; none is the platform's nor one a field reaches."""
    d = descriptor()
    assert d["fake"] == {"env": {"DOCUMENTS_SHAREPOINT_FAKE": "1"}, "scenes": ["default"]}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("TRANIBOR_", "CHOREGOS_"))}
    reached = {p.get("x-env", name.upper()) for name, p in d["config_schema"]["properties"].items()}
    assert not variables & reached
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True


# What the profile accepts, the served tool accepts, and what it refuses, the served tool refuses: the bounds of
# the arguments in the schema the SDK serves are the profile's (the SDK validates before the server runs).
VALID: list[tuple[str, dict[str, Any]]] = [
    ("search_documents", {"query": "a"}),
    ("search_documents", {"query": "x" * 500, "limit": 20, "container": "c", "modified_after": "2026-01-01T00:00:00Z"}),
    ("search_documents", {"query": "a", "limit": 1}),
    ("read_document", {"id": "i"}),
    ("read_document", {"id": "i", "max_chars": 1000, "offset": 0}),
    ("read_document", {"id": "i", "max_chars": 60000, "offset": 123456}),
    ("list_containers", {}),
    ("list_containers", {"query": "q", "limit": 50}),
    ("list_containers", {"limit": 1}),
    ("get_provider", {}),
]
INVALID: list[tuple[str, dict[str, Any]]] = [
    ("search_documents", {"query": ""}),
    ("search_documents", {"query": "x" * 501}),
    ("search_documents", {"query": "a", "limit": 0}),
    ("search_documents", {"query": "a", "limit": 21}),
    ("search_documents", {"query": "a", "container": ""}),
    ("search_documents", {}),
    ("read_document", {"id": ""}),
    ("read_document", {"id": "i", "max_chars": 999}),
    ("read_document", {"id": "i", "max_chars": 60001}),
    ("read_document", {"id": "i", "offset": -1}),
    ("read_document", {}),
    ("list_containers", {"limit": 0}),
    ("list_containers", {"limit": 51}),
    ("list_containers", {"query": ""}),
]


def served_schemas(mcp: Mcp) -> dict[str, dict[str, Any]]:
    return {t["name"]: t["inputSchema"] for t in mcp.rpc("tools/list", {})["tools"]}


@pytest.mark.parametrize(("tool", "arguments"), VALID)
def test_the_served_schema_accepts_what_the_profile_accepts(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    jsonschema.validate(arguments, profile_input(tool))  # the profile accepts it
    jsonschema.validate(arguments, served_schemas(mcp)[tool])


@pytest.mark.parametrize(("tool", "arguments"), INVALID)
def test_the_served_schema_refuses_what_the_profile_refuses(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    assert not jsonschema.Draft202012Validator(profile_input(tool)).is_valid(arguments)
    assert not jsonschema.Draft202012Validator(served_schemas(mcp)[tool]).is_valid(arguments)


def profile_input(tool: str) -> dict[str, Any]:
    return next(t["input"] for t in profile()["tools"] if t["name"] == tool)


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_what_a_tool_answers_is_what_its_declared_output_schema_says(mcp: Mcp, tool: str) -> None:
    arguments: dict[str, Any] = {"search_documents": {"query": "lighthouse"}}.get(tool, {})
    if tool == "read_document":
        arguments = {"id": mcp.call("search_documents", query="lighthouse")["items"][0]["id"]}
    answer = mcp.call(tool, **arguments)
    schema = operations()[tool]["output_schema"]
    jsonschema.validate(answer, schema)
