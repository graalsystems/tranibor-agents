# SPDX-License-Identifier: Apache-2.0
"""The fake desk serves the golden definitions, and the golden keeps the contract the plugin relies on."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from .fake_trica_desk import KEY, Desk, golden_tools, serve

EIGHT = {
    "desk_whoami",
    "desk_list_request_types",
    "desk_describe_request_type",
    "desk_lookup_options",
    "desk_search_tickets",
    "desk_get_ticket",
    "desk_open_ticket",
    "desk_add_comment",
}
WRITES = {"desk_open_ticket", "desk_add_comment"}


@pytest.fixture
def door() -> Iterator[tuple[str, Desk]]:
    desk = Desk()
    server = serve(token="t", desk=desk)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/mcp/desk", desk
    server.shutdown()
    server.server_close()


def rpc(url: str, method: str, params: dict[str, Any] | None = None, token: str = "t") -> dict[str, Any]:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
    request = urllib.request.Request(url, body, {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return dict(json.loads(response.read())["result"])


def call(url: str, name: str, **arguments: Any) -> dict[str, Any]:
    return rpc(url, "tools/call", {"name": name, "arguments": arguments})


def test_the_eight_tools_and_their_hints() -> None:
    tools = {t["name"]: t for t in golden_tools()}
    assert set(tools) == EIGHT
    for name, tool in tools.items():
        assert tool["annotations"]["readOnlyHint"] is (name not in WRITES), name
    opening = tools["desk_open_ticket"]["inputSchema"]
    assert opening["properties"]["confirm"]["type"] == "boolean" and "confirm" in opening["required"]
    for name in WRITES:
        assert "action_key" in tools[name]["inputSchema"]["properties"], name
    assert "confirm" not in tools["desk_add_comment"]["inputSchema"]["properties"]


def test_no_tool_decides_or_sends() -> None:
    for name in (t["name"] for t in golden_tools()):
        assert not {"approve", "reject", "decide", "send", "cancel", "close", "delete"} & set(name.split("_"))


NOTE = {"ticket": KEY, "body": "n", "expected_version": 1, "action_key": "w:note", "purpose": "decision_brief"}
OPEN = {"type": "non-standard-hardware", "answers": {"description": "a screen"}}


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("desk_whoami", {}),
        ("desk_list_request_types", {}),
        ("desk_describe_request_type", {"type": "non-standard-hardware"}),
        ("desk_lookup_options", {"type": "non-standard-hardware", "field": "item"}),
        ("desk_search_tickets", {}),
        ("desk_get_ticket", {"ticket": KEY}),
        ("desk_open_ticket", {**OPEN, "confirm": False}),
        ("desk_open_ticket", {**OPEN, "confirm": True, "action_key": "k"}),
        ("desk_add_comment", NOTE),
    ],
)
def test_every_answer_holds_to_its_output_schema(name: str, arguments: dict[str, Any]) -> None:
    jsonschema = pytest.importorskip("jsonschema", reason="run from a core checkout")
    desk = Desk()
    tool = next(t for t in golden_tools() if t["name"] == name)
    jsonschema.validate(arguments, tool["inputSchema"])
    jsonschema.validate(desk.call(name, arguments), tool["outputSchema"])


def test_the_door_lists_the_golden_unchanged(door: tuple[str, Desk]) -> None:
    url, _ = door
    assert rpc(url, "initialize")["capabilities"] == {"tools": {}}
    assert rpc(url, "tools/list")["tools"] == golden_tools()


def test_the_door_wants_its_token(door: tuple[str, Desk]) -> None:
    with pytest.raises(urllib.error.HTTPError) as refused:
        rpc(door[0], "tools/list", token="other")
    assert refused.value.code == 401


def test_a_preview_files_nothing_and_a_replay_files_once(door: tuple[str, Desk]) -> None:
    url, desk = door
    preview = call(url, "desk_open_ticket", **OPEN, confirm=False)
    assert preview["structuredContent"]["preview"] is True and not desk.filed
    first = call(url, "desk_open_ticket", **OPEN, confirm=True, action_key="a")["structuredContent"]
    again = call(url, "desk_open_ticket", **OPEN, confirm=True, action_key="a")["structuredContent"]
    assert again["ticket"]["key"] == first["ticket"]["key"]
    assert again["created"] is False and len(desk.filed) == 1


def test_a_note_needs_the_current_version(door: tuple[str, Desk]) -> None:
    url, desk = door
    assert call(url, "desk_add_comment", **{**NOTE, "expected_version": 9})["isError"] is True
    assert call(url, "desk_add_comment", **NOTE)["isError"] is False
    assert [c["visibility"] for c in desk.comments] == ["internal"]


def test_ticket_text_comes_wrapped(door: tuple[str, Desk]) -> None:
    ticket = call(door[0], "desk_get_ticket", ticket=KEY)["structuredContent"]
    assert ticket["answers"][0]["text"]["untrusted"] is True
