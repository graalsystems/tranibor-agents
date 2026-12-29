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

from tranibor_social_youtube.app import USER_TOKEN_HEADER, build_app
from tranibor_social_youtube.config import Settings
from tranibor_social_youtube.fake import FakeYouTube

NOW = datetime(2026, 12, 18, 9, 30, tzinfo=UTC)
TOKEN = "platform-token-for-tests"
PERSON = "a-persons-youtube-token"
BASE = "http://social-youtube.tranibor-plugins.svc:8080"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "social-youtube.yaml"
PROFILE = Path(__file__).resolve().parents[3] / "social" / "profiles" / "social.yaml"


async def no_wait(_: float) -> None:
    """The waits of an upload and of YouTube's reading, not lived through."""


def clock() -> datetime:
    return NOW


def profile() -> dict[str, Any]:
    loaded = yaml.safe_load(PROFILE.read_text())
    assert isinstance(loaded, dict)
    return loaded


def conforms(tool: str, result: dict[str, Any]) -> None:
    """The result is valid under the profile's own output schema for `tool`."""
    if tool == "publish_video":  # this provider's own: its schema is the descriptor's
        schema = next(
            op["output_schema"] for op in yaml.safe_load(DESCRIPTOR.read_text())["operations"] if op["name"] == tool
        )
    else:
        doc = profile()
        schema = {**next(t["output"] for t in doc["tools"] if t["name"] == tool), "$defs": doc["$defs"]}
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(result)


class Mcp:
    """Calls the server over HTTP as the platform does: its bearer token, and the person's token."""

    def __init__(self, http: TestClient) -> None:
        self.http = http
        self.ids = 0

    @property
    def fake(self) -> FakeYouTube:
        fake = self.http.app.state.runtime.fake  # type: ignore[attr-defined]
        assert isinstance(fake, FakeYouTube)
        return fake

    def rpc(self, method: str, params: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]:
        self.ids += 1
        body = {"jsonrpc": "2.0", "id": self.ids, "method": method, "params": params}
        response = self.http.post("/mcp", headers={**MCP_HEADERS, **(headers or {})}, json=body)
        assert response.status_code == 200, response.text
        answer = response.json()
        assert "result" in answer, answer
        result = answer["result"]
        assert isinstance(result, dict)
        return result

    def raw(self, tool: str, arguments: dict[str, Any], person: str | None = PERSON) -> dict[str, Any]:
        headers = {USER_TOKEN_HEADER: person} if person is not None else {}
        return self.rpc("tools/call", {"name": tool, "arguments": arguments}, headers)

    def call(self, tool: str, /, person: str | None = PERSON, **arguments: Any) -> dict[str, Any]:
        result = self.raw(tool, arguments, person)
        assert not result.get("isError"), result["content"]
        structured = result["structuredContent"]
        assert isinstance(structured, dict)
        conforms(tool, structured)
        return structured

    def error(self, tool: str, /, person: str | None = PERSON, **arguments: Any) -> str:
        """The typed error, `<code>: <why>`, without the SDK's `Error executing tool <tool>: `."""
        result = self.raw(tool, arguments, person)
        assert result.get("isError"), result
        text = str(result["content"][0]["text"])
        prefix = f"Error executing tool {tool}: "
        assert text.startswith(prefix), text
        return text.removeprefix(prefix)


def client(env: dict[str, str] | None = None) -> TestClient:
    settings = Settings.from_env({"YOUTUBE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN, **(env or {})})
    app = build_app(settings, clock=clock)
    app.state.runtime.social.youtube.sleep = no_wait
    return TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"})


@pytest.fixture
def http() -> Iterator[TestClient]:
    with client() as c:
        yield c


@pytest.fixture
def mcp(http: TestClient) -> Mcp:
    return Mcp(http)
