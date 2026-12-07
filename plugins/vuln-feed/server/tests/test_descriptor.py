# SPDX-License-Identifier: Apache-2.0
"""`servers/vuln-feed.yaml` and the server agree. The profiles' own checks (read-only, every tool declared) are
in the conformance suites; this is what is specific to this descriptor."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from mcp.server.mcpserver import MCPServer
from starlette.testclient import TestClient

from tranibor_vuln_feed.app import build_app
from tranibor_vuln_feed.config import DEFAULT_MAX_AGE_HOURS, DEFAULT_TIMEOUT_S, TIMEOUT_S_LIMIT, Settings

ROOT = Path(__file__).resolve().parents[2]
DESCRIPTOR = ROOT / "servers" / "vuln-feed.yaml"
PROCEDURE = ROOT / "procedures" / "connector.mcp.vuln-feed.md"
PROFILES = ROOT.parent / "vulnerability" / "profiles"
IMPLEMENTS = ["vulnerability/inventory@1", "vulnerability/exposure@1"]


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_the_descriptor_implements_both_profiles_and_the_plugin_requires_them() -> None:
    assert descriptor()["implements"] == IMPLEMENTS
    plugin = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert plugin["apiVersion"] == "tranibor/v1"
    assert (plugin["metadata"]["name"], plugin["metadata"]["version"]) == ("vuln-feed", "0.1.0")
    assert plugin["metadata"]["core"] == ">=0.30.0,<1.0.0"
    assert plugin["requires"]["plugins"] == [{"name": "vulnerability", "version": ">=0.1.1,<1.0.0"}]
    assert plugin["contents"] == {"procedures": ["procedures/*.md"], "servers": ["servers/vuln-feed.yaml"]}


def test_the_rest_of_the_descriptor() -> None:
    d = descriptor()
    assert re.fullmatch(r"ghcr\.io/graalsystems/tranibor-agents/vuln-feed-mcp@sha256:0{64}", d["image"])
    assert (d["port"], d["protocol"], d["paths"]) == (8080, "mcp-http", {"mcp": "/mcp", "health": "/healthz"})
    schema = d["config_schema"]
    properties = schema["properties"]
    assert set(properties) == {"feed_url", "token", "ca_cert", "max_age_hours", "timeout_s"}
    assert schema["required"] == ["feed_url"] and schema["additionalProperties"] is False
    assert properties["feed_url"]["pattern"] == "^https://"
    assert d["secret_fields"] == ["token"]
    assert d["egress"] == {"from_fields": ["feed_url"]}, "the server reaches the feed's host and no other"
    assert properties["max_age_hours"]["default"] == DEFAULT_MAX_AGE_HOURS
    assert properties["timeout_s"]["default"] == DEFAULT_TIMEOUT_S
    assert properties["timeout_s"]["maximum"] == TIMEOUT_S_LIMIT < 30, "the platform cuts a call at 30 s"
    # Every field tells the administrator where to find the value (ADR 0224 section 5).
    assert all(p.get("x-help") and p.get("x-link") and p.get("title") for p in properties.values())


def test_each_field_reaches_the_server_under_its_x_env() -> None:
    properties = descriptor()["config_schema"]["properties"]
    env = {
        properties["feed_url"]["x-env"]: "https://detector.example.com/feed",
        properties["token"]["x-env"]: "feed-token",
        properties["max_age_hours"]["x-env"]: "24",
        properties["timeout_s"]["x-env"]: "5",
    }
    settings = Settings.from_env(env)
    assert settings.feed_url == "https://detector.example.com/feed"
    assert settings.token is not None and settings.token.get_secret_value() == "feed-token"
    assert (settings.max_age_hours, settings.timeout_s) == (24, 5)
    assert properties["ca_cert"]["x-env"] == "VULN_FEED_CA_CERT"
    assert {p["x-env"] for p in properties.values()} == {
        "VULN_FEED_URL",
        "VULN_FEED_TOKEN",
        "VULN_FEED_CA_CERT",
        "VULN_FEED_MAX_AGE_HOURS",
        "VULN_FEED_TIMEOUT_S",
    }


def test_the_procedure_describes_every_field() -> None:
    front = yaml.safe_load(PROCEDURE.read_text().split("---")[1])
    d = descriptor()
    assert set(front["fields"]) == set(d["config_schema"]["properties"])
    assert set(d["secret_fields"]) <= set(front["fields"])
    assert front["applies_to"] == {"connector": "mcp/vuln-feed"}


def test_the_declared_fake_is_what_switches_the_server_to_its_fake_and_no_administrator_reaches_it() -> None:
    d = descriptor()
    assert d["fake"] == {"env": {"VULN_FEED_FAKE": "1"}, "scenes": ["default"]}
    variables = set(d["fake"]["env"])
    assert not {name for name in variables if name.startswith(("TRANIBOR_", "CHOREGOS_"))}
    assert not variables & {p["x-env"] for p in d["config_schema"]["properties"].values()}
    as_the_platform_runs_it = {**d["fake"]["env"], "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(as_the_platform_runs_it))) as client:
        assert client.get("/healthz").json()["fake"] is True
    real = {"VULN_FEED_URL": "https://detector.example.com/feed", "TRANIBOR_SERVER_TOKEN": "the-platform-s-token"}
    with TestClient(build_app(Settings.from_env(real))) as client:
        assert client.get("/healthz").json()["fake"] is False


def _defs(schema: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str):
            found.add(ref.removeprefix("#/$defs/"))
        for value in schema.values():
            found |= _defs(value)
    elif isinstance(schema, list):
        for value in schema:
            found |= _defs(value)
    return found


def test_the_descriptor_s_schemas_are_the_profiles() -> None:
    """The server declares what each profile declares, so the core's comparison finds them equal (the schemas are
    copied, each with the profile's definitions it points to, transitively, at its root). `get_provider` is the
    same in both profiles, and declared once."""
    declared = {op["name"]: op for op in descriptor()["operations"]}
    order: list[str] = []
    for name in ("inventory", "exposure"):
        profile = yaml.safe_load((PROFILES / f"{name}.yaml").read_text())
        order += [t["name"] for t in profile["tools"] if t["name"] not in order]
        for tool in profile["tools"]:
            op = declared[tool["name"]]
            assert op["access"] == tool["access"] == "read"
            assert op["input_schema"] == tool["input"], f"{tool['name']}: input_schema"
            served = dict(op["output_schema"])
            defs = served.pop("$defs", {})
            assert served == tool["output"], f"{tool['name']}: output_schema"
            assert defs == {n: profile["$defs"][n] for n in defs}, f"{tool['name']}: $defs"
            assert _defs(served) | _defs(defs) == set(defs), f"{tool['name']}: a $ref without its definition"
    assert list(declared) == order


async def test_the_served_tools_are_the_declared_operations(server: MCPServer) -> None:
    from mcp import Client

    async with Client(server) as client:
        served = {t.name: t.input_schema for t in (await client.list_tools()).tools}
    assert set(served) == {op["name"] for op in descriptor()["operations"]}
    assert "class" in served["list_findings"]["properties"], "the profile's argument is `class`, not `class_`"
