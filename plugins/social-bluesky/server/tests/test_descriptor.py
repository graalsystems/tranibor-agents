# SPDX-License-Identifier: Apache-2.0
"""`servers/social-bluesky.yaml`, the profile and the server agree; the configuration reaches one host, and each member
gives their own handle and app password, required."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from .conftest import Mcp, profile

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "social-bluesky.yaml"
CONFIG: dict[str, Any] = {"pds_url": "https://bsky.social", "entity": "Boréal Conseil"}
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


def test_the_only_host_is_the_configured_pds() -> None:
    assert descriptor()["egress"] == {"from_fields": ["pds_url"]}
    assert "pds_url" in descriptor()["config_schema"]["required"]


def test_each_member_gives_their_own_handle_and_app_password_and_nothing_answers_instead() -> None:
    fields = {f["name"]: f for f in descriptor()["member_secret_fields"]}
    assert set(fields) == {"handle", "app_password"} and all(f["required"] is True for f in fields.values())
    assert "secret_fields" not in descriptor()
    assert not set(fields) & set(descriptor()["config_schema"]["properties"])


def test_the_headers_the_server_reads_are_the_ones_the_platform_sends() -> None:
    """The core sends `X-Tranibor-Member-Secret-<name>`, underscores written as hyphens (ADR 0278)."""
    from tranibor_social_bluesky.app import HANDLE_HEADER, PASSWORD_HEADER

    sent = {f"X-Tranibor-Member-Secret-{f['name'].replace('_', '-')}" for f in descriptor()["member_secret_fields"]}
    assert sent == {HANDLE_HEADER, PASSWORD_HEADER}


def test_a_complete_configuration_is_accepted() -> None:
    assert errors(CONFIG) == []


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("pds_url", "http://bsky.social"),
        ("pds_url", "https://bsky.social/xrpc/com.atproto.server.createSession"),
        ("daily_post_limit", 1000),
        ("app_password", "abcd-efgh-ijkl-mnop"),
    ],
)
def test_the_configuration_cannot_widen_the_server(key: str, value: Any) -> None:
    assert errors({**CONFIG, key: value}), (key, value)


def test_the_pds_is_required() -> None:
    assert errors({"entity": "Boréal Conseil"})


def test_the_fake_is_switched_by_no_configuration_field() -> None:
    fake_env = set(descriptor()["fake"]["env"])
    configured = {p.get("x-env") for p in descriptor()["config_schema"]["properties"].values()}
    assert fake_env == {"BLUESKY_FAKE"} and not fake_env & configured
