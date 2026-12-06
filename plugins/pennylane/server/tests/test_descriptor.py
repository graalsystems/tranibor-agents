# SPDX-License-Identifier: Apache-2.0
"""`servers/pennylane.yaml` and the server agree, and both keep the `accounting` profile."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
import yaml
from jsonschema import Draft202012Validator
from mcp import Client
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from tranibor_pennylane.app import build_app
from tranibor_pennylane.config import API_HOST, API_URL, Settings

from .conftest import Mcp

ROOT = Path(__file__).resolve().parents[2]
DESCRIPTOR = ROOT / "servers" / "pennylane.yaml"
PROFILE = ROOT.parent / "accounting" / "profiles" / "accounting.yaml"
PROCEDURE = ROOT / "procedures" / "connector.mcp.pennylane.md"


def _yaml(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_the_descriptor_implements_the_profile_and_the_plugin_requires_it() -> None:
    assert _yaml(DESCRIPTOR)["implements"] == ["accounting/accounting@1"]
    plugin = _yaml(ROOT / "plugin.yaml")
    assert [p["name"] for p in plugin["requires"]["plugins"]] == ["accounting"]
    assert plugin["contents"]["servers"] == ["servers/pennylane.yaml"]


def test_the_rest_of_the_descriptor() -> None:
    d = _yaml(DESCRIPTOR)
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/pennylane-mcp@sha256:0{64}", d["image"])
    assert (d["port"], d["protocol"], d["paths"]) == (8080, "mcp-http", {"mcp": "/mcp", "health": "/healthz"})
    properties = d["config_schema"]["properties"]
    assert set(properties) == set(d["config_schema"]["required"]) == set(d["secret_fields"]) == {"api_token"}
    assert properties["api_token"]["x-env"] == "PENNYLANE_API_TOKEN" and properties["api_token"]["x-help"]
    assert d["egress"] == {"hosts": [API_HOST]} and urlparse(API_URL).hostname == API_HOST


def test_the_procedure_describes_every_field_and_asks_for_read_scopes_only() -> None:
    text = PROCEDURE.read_text()
    front = yaml.safe_load(text.split("---")[1])
    assert set(front["fields"]) == set(_yaml(DESCRIPTOR)["config_schema"]["properties"])
    scopes = set(re.findall(r"`([a-z_]+:[a-z]+)`", text))
    assert scopes == {
        "customer_invoices:readonly",
        "customers:readonly",
        "supplier_invoices:readonly",
        "suppliers:readonly",
        "transactions:readonly",
    }


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    d = _yaml(DESCRIPTOR)
    assert d["fake"] == {"env": {"PENNYLANE_FAKE": "1"}, "scenes": ["default"]}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("TRANIBOR_", "CHOREGOS_"))}
    assert not variables & {p["x-env"] for p in d["config_schema"]["properties"].values()}
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True
    with pytest.raises(ValueError, match="PENNYLANE_"):
        build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}))


def _with_defs(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    """The profile's schema as an operation carries it: with the `$defs` it points to, and only those."""
    wanted: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.rsplit("/", 1)[-1] not in wanted:
                wanted.add(ref.rsplit("/", 1)[-1])
                walk(defs[ref.rsplit("/", 1)[-1]])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    out = copy.deepcopy(schema)
    walk(out)
    if wanted:
        out["$defs"] = {name: copy.deepcopy(defs[name]) for name in sorted(wanted)}
    return out


def test_every_operation_is_a_read_with_the_profiles_schemas() -> None:
    profile = _yaml(PROFILE)
    tools = {t["name"]: t for t in profile["tools"]}
    operations = {o["name"]: o for o in _yaml(DESCRIPTOR)["operations"]}
    assert set(operations) == set(tools)
    for name, operation in operations.items():
        assert operation["access"] == tools[name]["access"] == "read", name
        assert operation["input_schema"] == _with_defs(tools[name]["input"], profile["$defs"]), name
        assert operation["output_schema"] == _with_defs(tools[name]["output"], profile["$defs"]), name


async def test_the_served_tools_take_what_the_profile_takes(server: MCPServer) -> None:
    profile = _yaml(PROFILE)
    async with Client(server) as client:
        served = {t.name: t.input_schema for t in (await client.list_tools()).tools}
    assert set(served) == {t["name"] for t in profile["tools"]}
    for tool in profile["tools"]:
        given = served[tool["name"]]
        assert set(tool["input"].get("properties", {})) == set(given.get("properties", {})), tool["name"]
        assert set(given.get("required", [])) == set(tool["input"].get("required", [])), tool["name"]


async def test_what_the_tools_return_matches_the_declared_output_schemas(mcp: Mcp) -> None:
    schemas = {o["name"]: o["output_schema"] for o in _yaml(DESCRIPTOR)["operations"]}

    async def checked(tool: str, **arguments: Any) -> dict[str, Any]:
        result = await mcp.call(tool, **arguments)
        errors = [e.message for e in Draft202012Validator(schemas[tool]).iter_errors(result)]
        assert not errors, (tool, errors, result)
        return result

    await checked("get_provider")
    await checked("list_customer_invoices")
    await checked("get_customer_invoice", invoice_id="103")
    await checked("get_customer_invoice", invoice_id="107")
    await checked("list_payments_received", received_from="2026-01-01", received_to="2026-12-31")
    await checked("list_unreconciled_transactions", **{"from": "2026-01-01", "to": "2026-12-31"})
    await checked("list_supplier_invoices")
    await checked("get_supplier_invoice", invoice_id="303")
    await checked("list_suppliers", include_archived=True)
    await checked("get_supplier", supplier_id="32")
