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
        assert tool["inputSchema"]["type"] == "object" and tool["outputSchema"]["type"] == "object"
    opening = tools["desk_open_ticket"]["inputSchema"]["properties"]
    assert opening["confirm"] == {"type": "boolean", "default": False}
    for name in WRITES:
        assert "action_key" in tools[name]["inputSchema"]["properties"], name
    assert "confirm" not in tools["desk_add_comment"]["inputSchema"]["properties"]


def test_no_tool_decides_or_sends() -> None:
    for name in (t["name"] for t in golden_tools()):
        assert not {"approve", "reject", "decide", "send", "cancel", "close", "delete"} & set(name.split("_"))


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
    preview = call(url, "desk_open_ticket", type="t", fields={}, confirm=False, action_key="a")
    assert "key" not in preview["structuredContent"] and not desk.filed
    first = call(url, "desk_open_ticket", type="t", fields={}, confirm=True, action_key="a")
    again = call(url, "desk_open_ticket", type="t", fields={}, confirm=True, action_key="a")
    assert again["structuredContent"]["key"] == first["structuredContent"]["key"]
    assert again["structuredContent"]["replayed"] is True and len(desk.filed) == 1


def test_a_note_needs_the_current_version(door: tuple[str, Desk]) -> None:
    url, desk = door
    assert call(url, "desk_add_comment", key=KEY, text="n", expected_version=9)["isError"] is True
    assert call(url, "desk_add_comment", key=KEY, text="n", expected_version=1)["isError"] is False
    assert [c["visibility"] for c in desk.tickets[KEY]["comments"]] == ["internal"]


def test_ticket_text_comes_wrapped(door: tuple[str, Desk]) -> None:
    ticket = call(door[0], "desk_get_ticket", key=KEY)["structuredContent"]
    assert ticket["title"]["untrusted"] is True
    assert ticket["fields"]["description"]["untrusted"] is True
