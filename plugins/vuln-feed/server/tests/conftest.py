# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult
from tranibor_vulnerability_conformance import McpTarget

from tranibor_vuln_feed.app import Runtime, build_server
from tranibor_vuln_feed.config import Settings
from tranibor_vuln_feed.fake import GONE_ID, FakeFeed

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "vuln-feed.yaml"
#: The wall clock of the tests: the fake observed one hour before it.
NOW = datetime(2026, 12, 2, 6, 14, 2, tzinfo=UTC)


class Clock:
    """A wall clock a test moves (`clock.now = ...`)."""

    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def env() -> dict[str, str]:
    """The configuration a test starts its runtime with (the fake's, by default)."""
    return {"VULN_FEED_FAKE": "1"}


@pytest.fixture
def settings(env: dict[str, str]) -> Settings:
    return Settings.from_env(env)


@pytest.fixture
def runtime(settings: Settings, clock: Clock) -> Runtime:
    """The tools read `clock`; the fake observes at NOW whatever `clock` says, so a test makes it stale (or an
    exception expire) by moving `clock` alone."""
    runtime = Runtime(settings, now=clock)
    if runtime.fake is not None:
        runtime.fake.now = lambda: NOW
    return runtime


@pytest.fixture
def fake(runtime: Runtime) -> FakeFeed:
    assert runtime.fake is not None
    return runtime.fake


@pytest.fixture
def server(runtime: Runtime) -> MCPServer:
    return build_server(runtime)


def _target(server: MCPServer, fake: FakeFeed, **extra: Any) -> McpTarget:
    return McpTarget(
        server,
        descriptor_path=DESCRIPTOR,
        unknown_id="no-such-id",
        upstream_calls=lambda: fake.calls,
        **extra,
    )


@pytest.fixture
def inventory_target(server: MCPServer, fake: FakeFeed) -> McpTarget:
    """What the inventory profile's conformance suite drives: this server over the seeded feed."""
    return _target(server, fake)


@pytest.fixture
def exposure_target(server: MCPServer, fake: FakeFeed) -> McpTarget:
    """What the exposure profile's conformance suite drives: this server over the seeded feed."""
    return _target(server, fake, component_asset="host:db-1", gone_id=GONE_ID)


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
