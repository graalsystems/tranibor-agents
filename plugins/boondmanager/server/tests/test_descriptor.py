# SPDX-License-Identifier: Apache-2.0
"""`servers/boondmanager.yaml` and the server agree, and both keep the `time-billing` profile."""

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

from tranibor_boondmanager.app import build_app
from tranibor_boondmanager.config import ALLOWED_HOSTS, DEFAULT_URL, Settings

from .conftest import Mcp

ROOT = Path(__file__).resolve().parents[2]
DESCRIPTOR = ROOT / "servers" / "boondmanager.yaml"
PROFILE = ROOT.parent / "time-billing" / "profiles" / "time-billing.yaml"
PROCEDURE = ROOT / "procedures" / "connector.mcp.boondmanager.md"


def _yaml(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_the_descriptor_implements_the_profile_and_the_plugin_requires_it() -> None:
    assert _yaml(DESCRIPTOR)["implements"] == ["time-billing/time-billing@1"]
    plugin = _yaml(ROOT / "plugin.yaml")
    assert [p["name"] for p in plugin["requires"]["plugins"]] == ["time-billing"]
    assert plugin["contents"]["servers"] == ["servers/boondmanager.yaml"]


def test_the_rest_of_the_descriptor() -> None:
    d = _yaml(DESCRIPTOR)
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/boondmanager-mcp@sha256:0{64}", d["image"])
    assert (d["port"], d["protocol"], d["paths"]) == (8080, "mcp-http", {"mcp": "/mcp", "health": "/healthz"})
    properties = d["config_schema"]["properties"]
    assert (
        set(d["secret_fields"]) == {"user_token", "client_token", "client_key"} == set(d["config_schema"]["required"])
    )
    assert {p["x-env"] for p in properties.values()} == {
        "BOONDMANAGER_URL",
        "BOONDMANAGER_USER_TOKEN",
        "BOONDMANAGER_CLIENT_TOKEN",
        "BOONDMANAGER_CLIENT_KEY",
        "BOONDMANAGER_ENTITIES",
        "BOONDMANAGER_TAX_RATE_ID",
    }
    assert all(p.get("x-help") for p in properties.values())
    assert all(p["type"] in ("string", "array") for p in properties.values())


def test_the_egress_host_is_the_only_one_the_client_may_call() -> None:
    d = _yaml(DESCRIPTOR)
    assert d["egress"] == {"hosts": list(ALLOWED_HOSTS)}
    assert d["config_schema"]["properties"]["url"]["enum"] == [DEFAULT_URL]
    assert urlparse(DEFAULT_URL).hostname in ALLOWED_HOSTS


def test_the_procedure_describes_every_field() -> None:
    front = yaml.safe_load(PROCEDURE.read_text().split("---")[1])
    d = _yaml(DESCRIPTOR)
    assert set(d["secret_fields"]) <= set(front["fields"]) <= set(d["config_schema"]["properties"])


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    d = _yaml(DESCRIPTOR)
    assert d["fake"] == {"env": {"BOONDMANAGER_FAKE": "1"}, "scenes": ["default"]}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("TRANIBOR_", "CHOREGOS_"))}
    assert not variables & {p["x-env"] for p in d["config_schema"]["properties"].values()}
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True
    with pytest.raises(ValueError, match="BOONDMANAGER_"):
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


def test_every_operation_keeps_the_profiles_schemas_and_governance() -> None:
    profile = _yaml(PROFILE)
    tools = {t["name"]: t for t in profile["tools"]}
    operations = {o["name"]: o for o in _yaml(DESCRIPTOR)["operations"]}
    assert set(operations) == set(tools)
    for name, operation in operations.items():
        tool = tools[name]
        assert operation["access"] == tool["access"], name
        assert operation.get("human_approval", False) >= tool.get("human_approval", False), name
        assert set(tool.get("platform_arguments", [])) <= set(operation.get("platform_arguments", [])), name
        assert operation["input_schema"] == _with_defs(tool["input"], profile["$defs"]), name
        assert operation["output_schema"] == _with_defs(tool["output"], profile["$defs"]), name
    compensation = operations["create_invoice_draft"]["compensation"]
    assert compensation["operation"] == "delete_invoice_draft"
    assert compensation["arguments"]["invoice_id"] == "{{ result.invoice_id }}"


async def test_the_served_tools_take_what_the_profile_takes(server: MCPServer) -> None:
    profile = _yaml(PROFILE)
    async with Client(server) as client:
        served = {t.name: t.input_schema for t in (await client.list_tools()).tools}
    assert set(served) == {t["name"] for t in profile["tools"]}
    for tool in profile["tools"]:
        given = served[tool["name"]]
        allowed = set(given.get("properties", {})) - set(tool.get("platform_arguments", []))
        assert set(tool["input"].get("properties", {})) == allowed, tool["name"]
        assert set(given.get("required", [])) <= set(tool["input"].get("required", [])), tool["name"]


async def test_what_the_tools_return_matches_the_declared_output_schemas(mcp: Mcp) -> None:
    schemas = {o["name"]: o["output_schema"] for o in _yaml(DESCRIPTOR)["operations"]}

    async def checked(tool: str, **arguments: Any) -> dict[str, Any]:
        result = await mcp.call(tool, **arguments)
        errors = [e.message for e in Draft202012Validator(schemas[tool]).iter_errors(result)]
        assert not errors, (tool, errors, result)
        return result

    await checked("get_provider")
    await checked("list_people", include_inactive=True)
    await checked("get_person", person_id="3")
    await checked("list_clients")
    await checked("get_client", client_id="10")
    await checked("list_projects")
    await checked("get_project", project_id="30")
    await checked("list_orders")
    await checked("get_order", order_id="41")
    await checked("list_timesheets", period="2026-11")
    await checked("get_timesheet", timesheet_id="60")
    await checked("list_deliveries", active_in="2026-11")
    await checked("list_invoices")
    await checked("get_invoice", invoice_id="70")
    await checked("list_absences", period="2026-11")
    await checked("list_expense_lines", period="2026-11")
    lines = [{"description": "Consulting", "quantity": "1.5", "unit_price": "850.00"}]
    created = await checked("create_invoice_draft", order_id="40", lines=lines, action_key="k-1")
    await checked("get_invoice", invoice_id=created["invoice_id"])
    await checked("delete_invoice_draft", invoice_id=created["invoice_id"], reason="Creation undone.", action_key="k-2")
    await checked("validate_expense_report", report_id="90", action_key="k-3")
