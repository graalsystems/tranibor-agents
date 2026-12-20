# SPDX-License-Identifier: Apache-2.0
"""`servers/community-watch.yaml` and the server agree: every served tool is declared, every one is a read, and the
server reaches two public hosts only."""

from __future__ import annotations

import re
from pathlib import Path

import jsonschema
import pytest
import yaml

from .conftest import Mcp, descriptor

AGENT = Path(__file__).resolve().parents[2] / "agents" / "community-watcher.yaml"


def test_every_served_tool_is_declared_with_both_schemas(mcp: Mcp) -> None:
    served = {tool["name"]: tool for tool in mcp.rpc("tools/list", {})["tools"]}
    declared = {op["name"]: op for op in descriptor()["operations"]}
    assert set(served) == set(declared)
    for name, op in declared.items():
        jsonschema.Draft202012Validator.check_schema(op["input_schema"])
        jsonschema.Draft202012Validator.check_schema(op["output_schema"])
        assert set(op["input_schema"]["properties"]) == set(served[name]["inputSchema"]["properties"]), name


def test_nothing_here_writes() -> None:
    """A write that sneaks in (a reply, a vote, a star) fails here: every operation is a read, with no approval or
    compensation to give it a way out."""
    for op in descriptor()["operations"]:
        assert op["access"] == "read", op["name"]
        assert not {"human_approval", "compensation", "platform_arguments"} & set(op), op["name"]
    writing = re.compile(r"(^|_)(post|reply|comment|vote|upvote|star|follow|create|update|delete|send)(_|$)")
    assert not [op["name"] for op in descriptor()["operations"] if writing.search(op["name"])]


def test_every_output_shape_is_closed() -> None:
    def objects(schema: object) -> list[dict[str, object]]:
        found: list[dict[str, object]] = []
        if isinstance(schema, dict):
            if isinstance(schema.get("properties"), dict):
                found.append(schema)
            for value in schema.values():
                found.extend(objects(value))
        elif isinstance(schema, list):
            for item in schema:
                found.extend(objects(item))
        return found

    for op in descriptor()["operations"]:
        for shape in objects(op["output_schema"]):
            assert shape.get("additionalProperties") is False, op["name"]


def test_the_only_hosts_are_the_two_public_apis() -> None:
    assert descriptor()["egress"] == {"hosts": ["hn.algolia.com", "api.github.com"]}


def test_the_github_token_is_sealed_and_the_fake_is_switched_by_no_field() -> None:
    assert descriptor()["secret_fields"] == ["github_token"]
    configured = {p["x-env"] for p in descriptor()["config_schema"]["properties"].values()}
    assert set(descriptor()["fake"]["env"]) == {"COMMUNITY_WATCH_FAKE"}
    assert not set(descriptor()["fake"]["env"]) & configured


@pytest.mark.parametrize("value", ["boreal-conseil", "boreal-conseil,atlas-labs"])
def test_own_organisations_accepts_a_list(value: str) -> None:
    schema = descriptor()["config_schema"]
    assert not list(jsonschema.Draft202012Validator(schema).iter_errors({"own_organisations": value}))


def test_the_agent_reaches_the_four_reads_and_nothing_else() -> None:
    agent = yaml.safe_load(AGENT.read_text())["agent"]["spec"]
    [server] = agent["mcp_servers"]
    assert server["connector"] == "community-watch"
    assert set(server["tools"]) == {op["name"] for op in descriptor()["operations"]}
    assert agent["tools"] == {"catalogue": [], "extensions": [], "web": []}
