# SPDX-License-Identifier: Apache-2.0
"""What the suites need to know about the implementation they check. The fixture gives a fresh fake to every test."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

Call = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
Served = Callable[[], Awaitable[dict[str, dict[str, Any]]]]


class ToolFailed(Exception):
    """A tool answered an error (the server refused, or the source did)."""


@dataclass(kw_only=True)
class _Target:
    """One implementation, seen through its MCP tools.

    - `call(tool, arguments)` returns the tool's structured result or raises `ToolFailed(message)`, as a caller
      who may use every tool the source serves.
    - `served()` returns {tool name: served input schema}.
    - `descriptor`: the server's `servers/<name>.yaml`, loaded.
    - `missing_id`: a well-formed id that exists nowhere.
    """

    call: Call
    served: Served
    descriptor: dict[str, Any]
    missing_id: str


@dataclass(kw_only=True)
class OverviewTarget(_Target):
    """- `env`: an environment of the source.
    - `upkeep_env`: an environment that runs, has no running problem and has things waiting for care.
    - `asset_id`: an asset of `env`.
    - `limited_call`: the same, as a caller who may not use at least one tool of the profile; `None` when the
      source gives every caller every read.
    """

    env: str
    upkeep_env: str
    asset_id: str
    limited_call: Call | None = None


@dataclass(kw_only=True)
class MaintenanceTarget(_Target):
    """- `env`: a healthy environment with no maintenance running, which `call` may maintain.
    - `unhealthy_env`: an environment that is not healthy, which `call` may otherwise maintain.
    - `limited_call`: the same, as a caller who may not use at least one tool (typically `start_maintenance`).
    - `started()`: how many maintenances the fake source has started so far.
    """

    env: str
    unhealthy_env: str
    limited_call: Call
    started: Callable[[], int]


def mcp_caller(server: Any) -> Call:
    """`call` over an in-process `mcp.server.mcpserver.MCPServer`."""
    from mcp import Client

    async def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with Client(server) as client:
            result = await client.call_tool(tool, arguments)
        if result.is_error:
            first = result.content[0] if result.content else ""
            raise ToolFailed(str(getattr(first, "text", first)))
        assert result.structured_content is not None, f"{tool} returned no structured content"
        return dict(result.structured_content)

    return call


def mcp_served(server: Any) -> Served:
    """`served` over an in-process `mcp.server.mcpserver.MCPServer`."""
    from mcp import Client

    async def served() -> dict[str, dict[str, Any]]:
        async with Client(server) as client:
            return {t.name: dict(t.input_schema) for t in (await client.list_tools()).tools}

    return served
