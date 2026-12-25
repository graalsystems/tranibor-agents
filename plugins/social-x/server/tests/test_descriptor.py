# SPDX-License-Identifier: Apache-2.0
"""`servers/social-x.yaml`, the profile and the server agree; the connector's configuration cannot widen what a
person consents to, nor point their token anywhere but X."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from .conftest import Mcp, profile

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "social-x.yaml"
CONFIG: dict[str, Any] = {
    "identity_modes": ["user_consent"],
    "user_consent": {
        "authorization_endpoint": "https://x.com/i/oauth2/authorize",
        "token_endpoint": "https://api.x.com/2/oauth2/token",
        "revocation_endpoint": "https://api.x.com/2/oauth2/revoke",
        "client_id": "bm90LWEtcmVhbC1jbGllbnQtaWQ6MTpjaQ",  # gitleaks:allow
        "scopes": ["tweet.read", "tweet.write", "users.read", "offline.access"],
    },
}
WRITES = {"publish_post", "delete_post"}


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def operations() -> dict[str, dict[str, Any]]:
    return {op["name"]: op for op in descriptor()["operations"]}


def errors(config: dict[str, Any]) -> list[str]:
    validator = jsonschema.Draft202012Validator(descriptor()["config_schema"])
    return [e.message for e in validator.iter_errors(config)]


def test_the_server_serves_the_profile_and_declares_every_tool(mcp: Mcp) -> None:
    served = {tool["name"] for tool in mcp.rpc("tools/list", {})["tools"]}
    assert served == set(operations()) == {t["name"] for t in profile()["tools"]}
    assert descriptor()["implements"] == ["social/social@1"]


def test_every_operation_keeps_the_profile_s_access_and_schemas() -> None:
    """The same shapes as the profile, so the core's comparison has nothing to widen (`--profiles-from` proves it
    too, in CI). A server field the profile does not list fails here."""
    for tool in profile()["tools"]:
        op = operations()[tool["name"]]
        assert op["access"] == tool["access"], tool["name"]
        for side, key in (("input", "input_schema"), ("output", "output_schema")):
            body = {k: v for k, v in op[key].items() if k != "$defs"}
            assert body == tool[side], (tool["name"], side)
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
    for name in set(operations()) - WRITES:
        assert operations()[name]["access"] == "read", name
        assert not {"human_approval", "compensation", "platform_arguments"} & set(operations()[name]), name


def test_the_compensation_of_a_publication_reads_what_it_returns() -> None:
    compensation = operations()["publish_post"]["compensation"]
    assert compensation["operation"] == "delete_post"
    for value in compensation["arguments"].values():
        for field in re.findall(r"\{\{\s*result\.(\w+)\s*\}\}", value):
            assert field in operations()["publish_post"]["output_schema"]["required"], field


def test_no_tool_engages_on_someone_else_s_content() -> None:
    engaging = re.compile(r"(^|_)(like|react|follow|comment|reply|repost|share|message|invite|connect)(_|$)")
    assert not [name for name in operations() if engaging.search(name) and name != "list_comments"]


def test_the_only_host_is_x_s_api() -> None:
    assert descriptor()["egress"] == {"hosts": ["api.x.com"]}


def test_a_complete_configuration_is_accepted() -> None:
    assert errors(CONFIG) == []


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("identity_modes",), ["service_account"]),
        (("user_consent", "authorization_endpoint"), "https://evil.example/i/oauth2/authorize"),
        (("user_consent", "token_endpoint"), "https://api.x.com.evil.example/2/oauth2/token"),
        (("user_consent", "scopes"), ["tweet.read", "tweet.write", "users.read", "offline.access", "dm.write"]),
        (("user_consent", "scopes"), ["tweet.read", "tweet.write", "users.read"]),
        (("user_consent", "client_secret_ref"), "env:CONNECTOR_SOCIAL_X_CLIENT_SECRET"),
        (("daily_post_limit",), 1000),
        (("max_length",), 100_000),
    ],
)
def test_the_configuration_cannot_widen_the_consent(path: tuple[str, ...], value: Any) -> None:
    config = copy.deepcopy(CONFIG)
    target = config
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert errors(config), (path, value)


def test_the_fake_is_switched_by_no_configuration_field() -> None:
    fake_env = set(descriptor()["fake"]["env"])
    configured = {p.get("x-env") for p in descriptor()["config_schema"]["properties"].values()}
    assert fake_env == {"X_FAKE"} and not fake_env & configured
