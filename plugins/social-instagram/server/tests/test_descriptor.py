# SPDX-License-Identifier: Apache-2.0
"""`servers/social-instagram.yaml`, the profile and the server agree; the configuration reaches Instagram and one store,
and each member gives their own access token, required."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from tranibor_social_instagram.app import TOKEN_HEADER
from tranibor_social_instagram.config import API_URL
from tranibor_social_instagram.media import FILE_PATTERN

from .conftest import Mcp, profile

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "social-instagram.yaml"
CONFIG: dict[str, Any] = {
    "api_url": "https://graph.instagram.com",
    "media_endpoint": "https://s3.eu-west-3.amazonaws.com",
    "media_bucket": "boreal-instagram",
    "media_access_key": "sealed:media_access_key",
    "media_secret_key": "sealed:media_secret_key",
    "entity": "Boréal Conseil",
}
WRITES = {"publish_post", "publish_media_post", "delete_post"}
OWN = {"publish_media_post"}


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


def test_a_publication_promises_no_way_back() -> None:
    """Instagram deletes nothing for this API: a compensation would tell the approver what is not so."""
    assert "compensation" not in operations()["publish_media_post"]


def test_a_file_is_asked_for_in_the_words_the_platform_and_the_server_read(mcp: Mcp) -> None:
    """The platform puts a file only where a `pattern` starts with `^data:` (core ADR 0397)."""
    own = operations()["publish_media_post"]
    assert own["output_schema"] == operations()["publish_post"]["output_schema"]
    declared = own["input_schema"]["properties"]["media"]["items"]["properties"]["file"]["pattern"]
    [tool] = [t for t in mcp.rpc("tools/list", {})["tools"] if t["name"] == "publish_media_post"]
    assert declared == FILE_PATTERN == tool["inputSchema"]["$defs"]["MediaFile"]["properties"]["file"]["pattern"]


def test_no_tool_engages_on_someone_else_s_content() -> None:
    engaging = re.compile(r"(^|_)(like|react|follow|comment|reply|repost|share|message|invite|connect)(_|$)")
    assert not [name for name in operations() if engaging.search(name) and name != "list_comments"]


def test_the_only_hosts_are_instagram_and_the_configured_store() -> None:
    assert descriptor()["egress"] == {"from_fields": ["api_url", "media_endpoint"]}
    assert descriptor()["config_schema"]["properties"]["api_url"]["const"] == API_URL
    assert {"api_url", "media_endpoint"} <= set(descriptor()["config_schema"]["required"])


def test_each_member_gives_their_own_token_and_nothing_answers_instead() -> None:
    fields = {f["name"]: f for f in descriptor()["member_secret_fields"]}
    assert set(fields) == {"access_token"} and fields["access_token"]["required"] is True
    assert set(descriptor()["secret_fields"]) == {"media_access_key", "media_secret_key"}


def test_the_header_the_server_reads_is_the_one_the_platform_sends() -> None:
    """The core sends `X-Tranibor-Member-Secret-<name>`, underscores written as hyphens (ADR 0278)."""
    sent = {f"X-Tranibor-Member-Secret-{f['name'].replace('_', '-')}" for f in descriptor()["member_secret_fields"]}
    assert sent == {TOKEN_HEADER}


def test_a_complete_configuration_is_accepted() -> None:
    assert errors(CONFIG) == []


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("api_url", "https://graph.instagram.com.evil.example"),
        ("media_endpoint", "http://s3.eu-west-3.amazonaws.com"),
        ("media_endpoint", "https://s3.eu-west-3.amazonaws.com/a-bucket"),
        ("api_version", "latest"),
        ("daily_post_limit", 1000),
        ("access_token", "a-token"),
    ],
)
def test_the_configuration_cannot_widen_the_server(key: str, value: Any) -> None:
    assert errors({**CONFIG, key: value}), (key, value)


def test_the_fake_is_switched_by_no_configuration_field() -> None:
    fake_env = set(descriptor()["fake"]["env"])
    configured = {p.get("x-env") for p in descriptor()["config_schema"]["properties"].values()}
    assert fake_env == {"INSTAGRAM_FAKE"} and not fake_env & configured
