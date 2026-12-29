# SPDX-License-Identifier: Apache-2.0
"""`servers/social-youtube.yaml`, the profile and the server agree; the connector's configuration cannot widen what a
person consents to, nor point their token anywhere but YouTube."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest
import yaml

from tranibor_social_youtube.config import API_URL, UPLOAD_HOSTS
from tranibor_social_youtube.tools import FILE_PATTERN

from .conftest import Mcp, profile

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "social-youtube.yaml"
CONFIG: dict[str, Any] = {
    "identity_modes": ["user_consent"],
    "user_consent": {
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth?access_type=offline&prompt=consent",
        "token_endpoint": "https://oauth2.googleapis.com/token",
        "revocation_endpoint": "https://oauth2.googleapis.com/revoke",
        "client_id": "1234567890-abc123def456.apps.googleusercontent.com",
        "client_secret_ref": "env:CONNECTOR_SOCIAL_YOUTUBE_CLIENT_SECRET",
        "scopes": ["https://www.googleapis.com/auth/youtube.force-ssl"],
    },
}
WRITES = {"publish_post", "publish_video", "delete_post"}
OWN = {"publish_video"}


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
    assert served == set(operations()) == {t["name"] for t in profile()["tools"]} | OWN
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
    for name in ("publish_post", "publish_video"):
        compensation = operations()[name]["compensation"]
        assert compensation["operation"] == "delete_post"
        for value in compensation["arguments"].values():
            for field in re.findall(r"\{\{\s*result\.(\w+)\s*\}\}", value):
                assert field in operations()[name]["output_schema"]["required"], field


def test_a_file_is_asked_for_in_the_words_the_platform_and_the_server_read(mcp: Mcp) -> None:
    """The platform puts a file only where a `pattern` starts with `^data:` (core ADR 0397)."""
    declared = operations()["publish_video"]["input_schema"]["properties"]
    [tool] = [t for t in mcp.rpc("tools/list", {})["tools"] if t["name"] == "publish_video"]
    assert declared["video"]["pattern"] == FILE_PATTERN == tool["inputSchema"]["properties"]["video"]["pattern"]
    assert set(declared) | {"action_key"} == set(tool["inputSchema"]["properties"])
    for name, field in declared.items():
        assert field.get("default") == tool["inputSchema"]["properties"][name].get("default") or name in (
            "description",
            "tags",
        ), name


def test_no_tool_engages_on_someone_else_s_content() -> None:
    engaging = re.compile(
        r"(^|_)(like|react|follow|comment|reply|repost|share|message|invite|connect|subscribe|rate)(_|$)"
    )
    assert not [name for name in operations() if engaging.search(name) and name != "list_comments"]


def test_the_only_hosts_are_youtube_s() -> None:
    assert set(descriptor()["egress"]["hosts"]) == {httpx.URL(API_URL).host} | UPLOAD_HOSTS


def test_a_complete_configuration_is_accepted() -> None:
    assert errors(CONFIG) == []


def test_what_the_console_proposes_is_enough() -> None:
    fields = descriptor()["config_schema"]["properties"]["user_consent"]["properties"]
    config = copy.deepcopy(CONFIG)
    config["user_consent"] |= {name: fields[name]["default"] for name in ("client_secret_ref", "scopes", "pkce")}
    assert errors(config) == []


def test_the_sign_in_asks_google_for_a_token_that_lasts() -> None:
    """Without these two, the person would have to connect again every hour. The core keeps an address's query."""
    address = descriptor()["config_schema"]["properties"]["user_consent"]["properties"]["authorization_endpoint"][
        "const"
    ]
    assert dict(httpx.URL(address).params) == {"access_type": "offline", "prompt": "consent"}


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("identity_modes",), ["service_account"]),
        (("user_consent", "authorization_endpoint"), "https://accounts.google.com/o/oauth2/v2/auth"),
        (("user_consent", "token_endpoint"), "https://oauth2.googleapis.com.evil.example/token"),
        (("user_consent", "scopes"), []),
        (("user_consent", "scopes"), ["https://www.googleapis.com/auth/youtube.upload"]),
        (("user_consent", "scopes"), ["https://www.googleapis.com/auth/youtube.force-ssl", "https://mail.google.com/"]),
        (("user_consent", "client_id"), "not-a-google-client"),
        (("user_consent", "client_secret_ref"), "the-secret-itself"),
        (("daily_post_limit",), 1000),
        (("category_id",), "news"),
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
    assert fake_env == {"YOUTUBE_FAKE"} and not fake_env & configured
