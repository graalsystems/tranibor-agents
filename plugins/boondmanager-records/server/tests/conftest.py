# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult

from tranibor_boondmanager_records.app import Runtime, build_server
from tranibor_boondmanager_records.config import Settings
from tranibor_boondmanager_records.fake import FakeBoond
from tranibor_boondmanager_records.registry import FAMILIES

from . import contract


def assert_whole(arguments: dict[str, Any], card: dict[str, Any]) -> None:
    """The platform's card is where the write goes, its arguments (and its key) and the preview (and its status). It
    shows twenty lines and five hundred characters of each."""
    shown = {name: value for name, value in arguments.items() if value is not None}
    assert 3 + len(shown) + len(card) <= 20, list(card)
    for name, value in card.items():
        text = ", ".join(value) if isinstance(value, list) else str(value)
        assert len(text) <= 500, (name, len(text))
        assert not isinstance(value, dict), name


def told(card: dict[str, Any]) -> str:
    """What the card says is changed, its lines put together."""
    return " ".join(str(value) for value in card.values())


class Mcp:
    """Calls a tool in-process through the MCP protocol, one client session per call."""

    def __init__(self, server: MCPServer) -> None:
        self.server = server

    async def raw(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        async with Client(self.server) as client:
            return await client.call_tool(name, arguments)

    async def tools(self) -> dict[str, Any]:
        async with Client(self.server) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    async def call(self, tool: str, /, **arguments: Any) -> dict[str, Any]:
        result = await self.raw(tool, arguments)
        assert not result.is_error, result.content
        assert result.structured_content is not None
        out = dict(result.structured_content)
        if tool.endswith("_preview"):
            assert_whole(arguments, out)
        return out

    async def error(self, tool: str, /, **arguments: Any) -> str:
        result = await self.raw(tool, arguments)
        assert result.is_error, result.structured_content
        text = result.content[0]
        return re.sub(r"^Error executing tool \w+: ", "", str(getattr(text, "text", text)))


#: Every request a test makes that BoondManager's OpenAPI does not document (`contract.py`).
_undocumented: list[str] = []


@pytest.fixture(autouse=True)
def only_what_boondmanager_documents() -> Iterator[None]:
    _undocumented.clear()
    yield
    assert _undocumented == []


class Checked(FakeBoond):
    """The fake, which also reads each request against the API's own description."""

    async def request(self, method: str, path: str, **given: Any) -> dict[str, Any]:
        _undocumented.extend(contract.problems(method, path, given.get("params"), given.get("json_body")))
        return await super().request(method, path, **given)


class World:
    """One process of the server on the fake: every type opened to writing and no sensitive family, unless said."""

    def __init__(self, **changed: Any) -> None:
        settings = Settings.from_env({"BOOND_FAKE": "1"}).model_copy(update={"sensitive_data": (), **changed})
        self.fake = Checked()
        self.runtime = Runtime(settings, self.fake)
        self.mcp = Mcp(build_server(self.runtime))

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [call for call in self.fake.calls if call[0] != "GET"]


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def opened() -> World:
    """Every sensitive family opened too."""
    return World(sensitive_data=tuple(FAMILIES))


@pytest.fixture
def mcp(world: World) -> Mcp:
    return world.mcp
