# SPDX-License-Identifier: Apache-2.0
"""`servers/vuln-advisories.yaml` and the server agree. The profile's own checks (read-only, every tool declared)
are in the conformance suite; this is what is specific to this descriptor."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from tranibor_vuln_advisories import sources
from tranibor_vuln_advisories.app import build_app
from tranibor_vuln_advisories.config import SOURCES, Settings

ROOT = Path(__file__).resolve().parents[2]
DESCRIPTOR = ROOT / "servers" / "vuln-advisories.yaml"
PROCEDURE = ROOT / "procedures" / "connector.mcp.vuln-advisories.md"
PROFILE = ROOT.parent / "vulnerability" / "profiles" / "advisories.yaml"


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_the_descriptor_implements_the_profile_and_the_plugin_requires_it() -> None:
    assert descriptor()["implements"] == ["vulnerability/advisories@1"]
    plugin = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert [r["name"] for r in plugin["requires"]["plugins"]] == ["vulnerability"]
    assert plugin["metadata"]["name"] == "vuln-advisories" and plugin["contents"]["servers"] == [
        "servers/vuln-advisories.yaml"
    ]


def test_the_rest_of_the_descriptor() -> None:
    d = descriptor()
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/vuln-advisories-mcp@sha256:0{64}", d["image"])
    assert (d["port"], d["protocol"], d["paths"]) == (8080, "mcp-http", {"mcp": "/mcp", "health": "/healthz"})
    properties = d["config_schema"]["properties"]
    assert set(properties) == {"sources", "nvd_api_key", "sla_days_p1", "sla_days_p2", "sla_days_p3",
                               "sla_days_p4", "cache_minutes"}  # fmt: skip
    assert not d["config_schema"].get("required"), "every field has a default"
    assert d["secret_fields"] == ["nvd_api_key"]
    assert properties["sources"]["items"]["enum"] == list(SOURCES) == properties["sources"]["default"]
    # Every field tells the administrator where to find the value (ADR 0224 section 5).
    assert all(p.get("x-help") and p.get("x-link") and p.get("title") for p in properties.values())


def test_each_field_reaches_the_server_under_its_x_env() -> None:
    properties = descriptor()["config_schema"]["properties"]
    env = {
        properties["sources"]["x-env"]: "osv,kev",
        properties["nvd_api_key"]["x-env"]: "k",
        properties["sla_days_p1"]["x-env"]: "1",
        properties["sla_days_p2"]["x-env"]: "2",
        properties["sla_days_p3"]["x-env"]: "3",
        properties["sla_days_p4"]["x-env"]: "4",
        properties["cache_minutes"]["x-env"]: "5",
    }
    settings = Settings.from_env(env)
    assert settings.sources == ("osv", "kev") and settings.nvd_api_key is not None
    assert settings.sla_days == {"P1": 1, "P2": 2, "P3": 3, "P4": 4} and settings.cache_minutes == 5
    defaults = Settings.from_env({})
    assert [properties[f"sla_days_p{n}"]["default"] for n in range(1, 5)] == list(defaults.sla_days.values())
    assert properties["cache_minutes"]["default"] == defaults.cache_minutes


def test_egress_is_exactly_the_hosts_the_code_calls_over_https() -> None:
    called = {urlsplit(url).hostname for url in sources.URLS.values()}
    assert all(urlsplit(url).scheme == "https" and urlsplit(url).port is None for url in sources.URLS.values())
    assert set(sources.URLS) == set(SOURCES)
    assert descriptor()["egress"] == {"hosts": sorted(called, key=descriptor()["egress"]["hosts"].index)}
    assert set(descriptor()["egress"]["hosts"]) == called
    # No other URL is written anywhere in the server's code.
    source_dir = ROOT / "server" / "src" / "tranibor_vuln_advisories"
    written = {
        urlsplit(m).hostname
        for path in source_dir.glob("*.py")
        if path.name != "fake.py"  # the fake's records carry the references the sources publish
        for m in re.findall(r"https://[^\s\"'{}]+", path.read_text())
    }
    assert written <= called, f"URLs outside egress: {written - called}"


def test_the_procedure_describes_the_fields_and_the_egress() -> None:
    front = yaml.safe_load(PROCEDURE.read_text().split("---")[1])
    d = descriptor()
    assert set(front["fields"]) == set(d["config_schema"]["properties"])
    assert set(d["secret_fields"]) <= set(front["fields"])
    assert [line.split(" ")[0] for line in front["egress"]] == d["egress"]["hosts"]


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    d = descriptor()
    assert d["fake"] == {"env": {"VULN_ADVISORIES_FAKE": "1"}, "scenes": ["default"]}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("TRANIBOR_", "CHOREGOS_"))}
    assert not variables & {p["x-env"] for p in d["config_schema"]["properties"].values()}
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True
    with TestClient(build_app(Settings.from_env({"TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}))) as client:
        assert client.get("/healthz").json()["fake"] is False


def _defs(schema: dict[str, Any]) -> set[str]:
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str):
                found.add(ref.removeprefix("#/$defs/"))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return found


def test_the_descriptor_s_schemas_are_the_profile_s() -> None:
    """The server declares what the profile declares, so the core's comparison finds them equal (the schemas are
    copied, each with the profile's definitions it points to, transitively, at its root)."""
    profile = yaml.safe_load(PROFILE.read_text())
    declared = {op["name"]: op for op in descriptor()["operations"]}
    assert list(declared) == [t["name"] for t in profile["tools"]]
    for tool in profile["tools"]:
        op = declared[tool["name"]]
        assert op["access"] == tool["access"] == "read"
        assert op["input_schema"] == tool["input"], f"{tool['name']}: input_schema"
        served = dict(op["output_schema"])
        defs = served.pop("$defs", {})
        assert served == tool["output"], f"{tool['name']}: output_schema"
        assert defs == {name: profile["$defs"][name] for name in defs}, f"{tool['name']}: $defs"
        assert _defs(served) | _defs(defs) == set(defs), f"{tool['name']}: a $ref without its definition"


async def test_the_served_tools_are_the_declared_operations(server: MCPServer) -> None:
    from mcp import Client

    async with Client(server) as client:
        served = {t.name for t in (await client.list_tools()).tools}
    assert served == {op["name"] for op in descriptor()["operations"]}
