# SPDX-License-Identifier: Apache-2.0
"""Shared helpers: the app on its fake company, and a small MCP client that calls a tool as the platform does."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from starlette.testclient import TestClient

from tranibor_pennylane.app import Runtime, build_app
from tranibor_pennylane.config import Settings
from tranibor_pennylane.fake import FakePennylane

TOKEN = "platform-token-for-tests"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/json, text/event-stream"}
PLUGIN = Path(__file__).resolve().parents[2]
PROFILE = yaml.safe_load((PLUGIN.parent / "accounting" / "profiles" / "accounting.yaml").read_text())


class Refused(Exception):
    """A tool answered with an error: `str(error)` is `<code>: <message>`."""


class Mcp:
    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.runtime: Runtime = client.app.state.runtime  # type: ignore[attr-defined]
        self.fake: FakePennylane = self.runtime.fake  # type: ignore[assignment]
        self._id = 0

    def raw(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        response = self.client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}}
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        result = self.raw("tools/call", {"name": tool, "arguments": arguments})["result"]
        text = result["content"][0]["text"]
        if result.get("isError"):
            # The SDK writes `Error executing tool <tool>: ` before a tool's own error; the agent reads `<code>: <why>`.
            raise Refused(text.removeprefix(f"Error executing tool {tool}: "))
        assert result["structuredContent"] == json.loads(text)
        out: dict[str, Any] = result["structuredContent"]
        return out

    def error(self, tool: str, **arguments: Any) -> str:
        try:
            self.call(tool, **arguments)
        except Refused as refused:
            return str(refused)
        raise AssertionError(f"{tool}({arguments}) was served, an error was expected")

    def tools(self) -> list[dict[str, Any]]:
        listed: list[dict[str, Any]] = self.raw("tools/list")["result"]["tools"]
        return listed


def boot(**kwargs: Any) -> Iterator[Mcp]:
    env = {"PENNYLANE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN, "PENNYLANE_INSTANCE": "pennylane-boreal"}
    with TestClient(build_app(Settings.from_env(env), **kwargs), headers=HEADERS) as client:
        yield Mcp(client)


@pytest.fixture
def mcp() -> Iterator[Mcp]:
    yield from boot()
