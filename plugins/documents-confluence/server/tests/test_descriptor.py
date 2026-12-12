# SPDX-License-Identifier: Apache-2.0
"""`servers/documents-confluence.yaml` and the server agree: what is served is declared, reads only, repeats the
profile's schemas, and each person's credentials are the member's own."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from .conftest import Mcp

PLUGIN = Path(__file__).resolve().parents[2]
DESCRIPTOR = PLUGIN / "servers" / "documents-confluence.yaml"
PROFILE = PLUGIN.parent / "documents" / "profiles" / "documents.yaml"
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
        assert len(op["description"]) <= 500, name


def test_the_operations_are_the_profiles_tools_with_the_profiles_schemas() -> None:
    """The descriptor repeats each tool's input and output schema (the core compares them with the profile's)."""
    defs = profile()["$defs"]
    for tool in profile()["tools"]:
        op = operations()[tool["name"]]
        assert op["input_schema"] == tool["input"], tool["name"]
        output = dict(op["output_schema"])
        used = output.pop("$defs", {})
        assert output == tool["output"], tool["name"]
        assert all(defs[k] == v for k, v in used.items()), tool["name"]


def test_the_served_input_schemas_accept_what_the_descriptor_accepts(mcp: Mcp) -> None:
    served = {t["name"]: t["inputSchema"] for t in mcp.rpc("tools/list", {})["tools"]}
    for name, op in operations().items():
        assert set(served[name].get("properties", {})) == set(op["input_schema"].get("properties", {})), name
        assert set(served[name].get("required", [])) == set(op["input_schema"].get("required", [])), name


def test_the_rest_of_the_descriptor() -> None:
    d = descriptor()
    assert d["implements"] == ["documents/documents@1"]
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/documents-confluence-mcp@sha256:0{64}", d["image"]), (
        "the digest is CI's to fill: a zero digest is never pullable"
    )
    assert (d["name"], d["port"], d["protocol"], d["paths"]) == (
        "documents-confluence",
        8080,
        "mcp-http",
        {"mcp": "/mcp", "health": "/healthz"},
    )
    assert d["egress"] == {"from_fields": ["base_url"]}
    assert d["fake"] == {"env": {"DOCUMENTS_CONFLUENCE_FAKE": "1"}, "scenes": ["default"]}


def test_the_identity_is_the_members_own_credentials_and_there_is_no_shared_secret() -> None:
    d = descriptor()
    assert "secret_fields" not in d, "no organisation-level credential"
    assert [f["name"] for f in d["member_secret_fields"]] == ["email", "api_token"]
    assert all(f["title"] for f in d["member_secret_fields"])
    assert "identity_modes" not in d["config_schema"]["properties"], (
        "no connected account: the secrets are the identity"
    )
    assert "webhook" not in d


def test_the_headers_the_server_reads_are_the_ones_the_platform_sends_for_those_fields() -> None:
    from tranibor_documents_confluence.member import EMAIL_HEADER, TOKEN_HEADER

    expected = {
        "X-Tranibor-Member-Secret-" + f["name"].replace("_", "-").title() for f in descriptor()["member_secret_fields"]
    }
    assert {EMAIL_HEADER, TOKEN_HEADER} == expected


def test_the_manifest_requires_the_profile_plugin_lists_the_server_and_needs_member_secrets() -> None:
    manifest = yaml.safe_load((PLUGIN / "plugin.yaml").read_text())
    assert manifest["requires"]["plugins"] == [{"name": "documents", "version": ">=0.1.0,<1.0.0"}]
    assert manifest["contents"] == {
        "procedures": ["procedures/*.md"],
        "servers": ["servers/documents-confluence.yaml"],
    }
    assert manifest["metadata"]["core"] == ">=0.31.7,<1.0.0", "member_secret_fields arrived with core 0.31.7"


@pytest.mark.parametrize(
    "url",
    [
        "https://contoso.atlassian.net/wiki",
        "https://contoso.atlassian.net",
        "https://contoso.atlassian.net/",
        "https://a.atlassian.net/wiki/",
        "https://my-site-1.atlassian.net/wiki",
    ],
)
def test_the_base_url_accepts_an_atlassian_cloud_site(url: str) -> None:
    assert errors({"base_url": url}) == []


@pytest.mark.parametrize(
    "url",
    [
        "http://contoso.atlassian.net/wiki",
        "https://contoso.atlassian.net:8443/wiki",
        "https://user@contoso.atlassian.net/wiki",
        "https://contoso.atlassian.net/other",
        "https://contoso.atlassian.net.evil.example/wiki",
        "https://evil.example/contoso.atlassian.net/wiki",
        "https://contoso.jira.com/wiki",
        "https://*.atlassian.net/wiki",
        "contoso.atlassian.net",
        "",
        ["https://contoso.atlassian.net/wiki"],
    ],
)
def test_the_base_url_refuses_anything_else(url: object) -> None:
    assert errors({"base_url": url})


def test_the_base_url_is_required_and_nothing_else_is_accepted() -> None:
    assert errors({}) == ["'base_url' is a required property"]
    assert errors({"base_url": "https://contoso.atlassian.net/wiki", "extra": 1})
