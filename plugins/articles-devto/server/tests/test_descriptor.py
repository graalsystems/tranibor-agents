# SPDX-License-Identifier: Apache-2.0
"""`servers/articles-devto.yaml`, the profile and the server agree; the key goes to dev.to only."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from .conftest import Mcp, profile

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "articles-devto.yaml"
WRITES = {"create_draft", "publish_article", "unpublish_article"}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def operations() -> dict[str, dict[str, Any]]:
    return {op["name"]: op for op in descriptor()["operations"]}


def test_the_server_serves_the_profile_and_declares_every_tool(mcp: Mcp) -> None:
    served = {tool["name"] for tool in mcp.rpc("tools/list", {})["tools"]}
    assert served == set(operations()) == {t["name"] for t in profile()["tools"]}
    assert descriptor()["implements"] == ["articles/articles@1"]


def test_every_operation_keeps_the_profile_s_access_and_schemas() -> None:
    for tool in profile()["tools"]:
        op = operations()[tool["name"]]
        assert op["access"] == tool["access"], tool["name"]
        for side, key in (("input", "input_schema"), ("output", "output_schema")):
            assert {k: v for k, v in op[key].items() if k != "$defs"} == tool[side], (tool["name"], side)
            for name, definition in (op[key].get("$defs") or {}).items():
                assert definition == profile()["$defs"][name], (tool["name"], name)


def test_every_write_is_under_the_human_approval_floor_and_takes_the_platform_s_key(mcp: Mcp) -> None:
    for name in WRITES:
        op = operations()[name]
        assert op["access"] == "write" and op["human_approval"] is True, name
        assert op["platform_arguments"] == ["action_key"], name
    for tool in mcp.rpc("tools/list", {})["tools"]:
        if tool["name"] in WRITES:
            assert "action_key" in tool["inputSchema"]["required"], tool["name"]


def test_a_publication_is_undone_by_a_withdrawal_that_reads_what_it_returns() -> None:
    compensation = operations()["publish_article"]["compensation"]
    assert compensation["operation"] == "unpublish_article"
    for value in compensation["arguments"].values():
        for field in re.findall(r"\{\{\s*result\.(\w+)\s*\}\}", value):
            assert field in operations()["publish_article"]["output_schema"]["required"], field
    # dev.to cannot delete: a draft has no compensation, and the profile's page says so
    assert "compensation" not in operations()["create_draft"]


def test_the_key_is_a_sealed_secret_sent_to_dev_to_only() -> None:
    assert descriptor()["secret_fields"] == ["api_key"]
    assert descriptor()["egress"] == {"hosts": ["dev.to"]}
    schema = descriptor()["config_schema"]
    api_key = "devto-key-for-tests-only"  # gitleaks:allow - a fixture, accepted by nothing real
    assert jsonschema.Draft202012Validator(schema).is_valid({"api_key": api_key})
    assert not jsonschema.Draft202012Validator(schema).is_valid({"api_key": "k", "base_url": "https://evil.example"})


def test_the_fake_is_switched_by_no_configuration_field() -> None:
    fake_env = set(descriptor()["fake"]["env"])
    configured = {p.get("x-env") for p in descriptor()["config_schema"]["properties"].values()}
    assert fake_env == {"DEVTO_FAKE"} and not fake_env & configured
