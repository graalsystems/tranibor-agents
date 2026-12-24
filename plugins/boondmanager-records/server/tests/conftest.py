# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import re
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult

from tranibor_boondmanager_records.app import Runtime, build_server
from tranibor_boondmanager_records.config import Settings
from tranibor_boondmanager_records.fake import FakeBoond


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
        return dict(result.structured_content)

    async def error(self, tool: str, /, **arguments: Any) -> str:
        result = await self.raw(tool, arguments)
        assert result.is_error, result.structured_content
        text = result.content[0]
        return re.sub(r"^Error executing tool \w+: ", "", str(getattr(text, "text", text)))


class World:
    """One process of the server on the fake, everything opened to writing unless said otherwise."""

    def __init__(self, **changed: Any) -> None:
        settings = Settings.from_env({"BOOND_FAKE": "1"}).model_copy(update=changed)
        self.fake = FakeBoond()
        self.runtime = Runtime(settings, self.fake)
        self.mcp = Mcp(build_server(self.runtime))

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [call for call in self.fake.calls if call[0] != "GET"]


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def mcp(world: World) -> Mcp:
    return world.mcp
