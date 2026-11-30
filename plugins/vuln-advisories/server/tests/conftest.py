# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult
from tranibor_vulnerability_conformance import McpTarget

from tranibor_vuln_advisories.app import Runtime, build_server
from tranibor_vuln_advisories.config import Settings
from tranibor_vuln_advisories.fake import FakeUpstream

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "vuln-advisories.yaml"
#: The fake's lifecycle answers are computed against this day.
TODAY = date(2026, 11, 30)


@pytest.fixture
def settings() -> Settings:
    return Settings.from_env({"VULN_ADVISORIES_FAKE": "1"})


@pytest.fixture
def runtime(settings: Settings) -> Runtime:
    return Runtime(settings, today=lambda: TODAY)


@pytest.fixture
def fake(runtime: Runtime) -> FakeUpstream:
    assert runtime.fake is not None
    return runtime.fake


@pytest.fixture
def server(runtime: Runtime) -> MCPServer:
    return build_server(runtime)


@pytest.fixture
def advisories_target(server: MCPServer, fake: FakeUpstream) -> McpTarget:
    """What the profile's conformance suite drives: this server over the seeded sources."""
    return McpTarget(
        server,
        descriptor_path=DESCRIPTOR,
        unknown_id="CVE-1999-99999",
        upstream_calls=lambda: fake.calls,
        scored_id="CVE-2024-6387",
        kev_id="CVE-2024-3400",
        lifecycle=("kubernetes", "1.36.2"),
        unknown_product="no-such-product",
    )


class Mcp:
    """Calls a tool in-process through the MCP protocol and returns its structured result."""

    def __init__(self, server: MCPServer) -> None:
        self.server = server

    async def raw(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        async with Client(self.server) as client:
            return await client.call_tool(name, arguments)

    async def call(self, tool: str, /, **arguments: Any) -> dict[str, Any]:
        result = await self.raw(tool, arguments)
        assert not result.is_error, result.content
        assert result.structured_content is not None
        return dict(result.structured_content)

    async def error(self, tool: str, /, **arguments: Any) -> str:
        result = await self.raw(tool, arguments)
        assert result.is_error, result.structured_content
        text = result.content[0]
        return str(getattr(text, "text", text))


@pytest.fixture
def mcp(server: MCPServer) -> Mcp:
    return Mcp(server)
