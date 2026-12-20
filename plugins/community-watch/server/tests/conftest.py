# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from starlette.testclient import TestClient

from tranibor_community_watch.app import build_app
from tranibor_community_watch.config import Settings
from tranibor_community_watch.fake import FakeSources

NOW = datetime(2026, 12, 18, 9, 30, tzinfo=UTC)
TOKEN = "platform-token-for-tests"
BASE = "http://community-watch.tranibor-plugins.svc:8080"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "community-watch.yaml"


def clock() -> datetime:
    return NOW


def descriptor() -> dict[str, Any]:
    loaded = yaml.safe_load(DESCRIPTOR.read_text())
    assert isinstance(loaded, dict)
    return loaded


def conforms(tool: str, result: dict[str, Any]) -> None:
    """The result is valid under the output schema the descriptor declares for `tool`."""
    schema = next(op["output_schema"] for op in descriptor()["operations"] if op["name"] == tool)
    jsonschema.Draft202012Validator(schema).validate(result)


class Mcp:
    """Calls the server over HTTP as the platform does, with its bearer token."""

    def __init__(self, http: TestClient) -> None:
        self.http = http
        self.ids = 0

    @property
    def fake(self) -> FakeSources:
        fake = self.http.app.state.runtime.fake  # type: ignore[attr-defined]
        assert isinstance(fake, FakeSources)
        return fake

    def rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.ids += 1
        body = {"jsonrpc": "2.0", "id": self.ids, "method": method, "params": params}
        response = self.http.post("/mcp", headers=MCP_HEADERS, json=body)
        assert response.status_code == 200, response.text
        answer = response.json()
        assert "result" in answer, answer
        result = answer["result"]
        assert isinstance(result, dict)
        return result

    def call(self, tool: str, /, **arguments: Any) -> dict[str, Any]:
        result = self.rpc("tools/call", {"name": tool, "arguments": arguments})
        assert not result.get("isError"), result["content"]
        structured = result["structuredContent"]
        assert isinstance(structured, dict)
        conforms(tool, structured)
        return structured

    def error(self, tool: str, /, **arguments: Any) -> str:
        result = self.rpc("tools/call", {"name": tool, "arguments": arguments})
        assert result.get("isError"), result
        text = str(result["content"][0]["text"])
        return text.removeprefix(f"Error executing tool {tool}: ")


def client(env: dict[str, str] | None = None) -> TestClient:
    settings = Settings.from_env({"COMMUNITY_WATCH_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN, **(env or {})})
    return TestClient(build_app(settings, clock=clock), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"})


@pytest.fixture
def http() -> Iterator[TestClient]:
    with client() as c:
        yield c


@pytest.fixture
def mcp(http: TestClient) -> Mcp:
    return Mcp(http)
