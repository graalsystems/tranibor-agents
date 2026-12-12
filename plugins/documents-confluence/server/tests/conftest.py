# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from starlette.testclient import TestClient
from tranibor_documents_conformance import Target, ToolFailed

from tranibor_documents_confluence import ids
from tranibor_documents_confluence.app import build_app
from tranibor_documents_confluence.config import Settings
from tranibor_documents_confluence.confluence import Confluence
from tranibor_documents_confluence.fake import EXPIRED, PERSON, SAM_PERSON, FakeConfluence
from tranibor_documents_confluence.member import EMAIL_HEADER, TOKEN_HEADER, Credentials
from tranibor_documents_confluence.tools import Tools

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "documents-confluence.yaml"
TOKEN = "platform-token-for-tests"
ALEX_PERSON = "alex.durand@example.test:alex-token"
#: The Host the platform's Service gives the server: not localhost, and accepted.
BASE = "http://documents-confluence.tranibor-plugins.svc:8080"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}


def member_headers(person: str | None) -> dict[str, str]:
    """A test's `<email>:<token>` as the two headers the platform sends for a member's secrets."""
    if person is None:
        return {}
    email, _, token = person.partition(":")
    return {EMAIL_HEADER: email, TOKEN_HEADER: token}


def creds(person: str = PERSON) -> Credentials:
    email, _, token = person.partition(":")
    return Credentials(email=email, token=token)


class Mcp:
    """Calls the server over HTTP as the platform does: its bearer token, and the person's own credentials."""

    def __init__(self, http: TestClient) -> None:
        self.http = http
        self.ids = 0

    @property
    def fake(self) -> FakeConfluence:
        fake = self.http.app.state.runtime.fake  # type: ignore[attr-defined]
        assert isinstance(fake, FakeConfluence)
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
        return self.rpc("tools/call", {"name": tool, "arguments": arguments}, member_headers(person))

    def call(self, tool: str, /, person: str | None = PERSON, **arguments: Any) -> dict[str, Any]:
        result = self.raw(tool, arguments, person)
        assert not result.get("isError"), result["content"]
        structured = result["structuredContent"]
        assert isinstance(structured, dict)
        return structured

    def error(self, tool: str, /, person: str | None = PERSON, **arguments: Any) -> str:
        """The typed error, `<code>: <why>`, without the SDK's `Error executing tool <tool>: `."""
        result = self.raw(tool, arguments, person)
        assert result.get("isError"), result
        text = str(result["content"][0]["text"])
        prefix = f"Error executing tool {tool}: "
        assert text.startswith(prefix), text
        return text.removeprefix(prefix)


@pytest.fixture
def http() -> Iterator[TestClient]:
    env = {"DOCUMENTS_CONFLUENCE_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
    app = build_app(Settings.from_env(env))
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


@pytest.fixture
def mcp(http: TestClient) -> Mcp:
    return Mcp(http)


def make_target(mcp: Mcp) -> Target:
    """What the profile's conformance suite drives: this server, over HTTP as the platform calls it, on the fake
    site. Camille and Alex are two people whose rights differ (see `fake.py`)."""

    async def call(tool: str, arguments: dict[str, Any], person: str | None) -> dict[str, Any]:
        result = mcp.raw(tool, arguments, person)
        if result.get("isError"):
            raise ToolFailed(str(result["content"][0]["text"]))
        structured = result["structuredContent"]
        assert isinstance(structured, dict)
        return structured

    async def served() -> dict[str, dict[str, Any]]:
        return {str(t["name"]): dict(t["inputSchema"]) for t in mcp.rpc("tools/list", {})["tools"]}

    unknown = ids.encode("page", "999999999")
    assert unknown is not None
    return Target(
        call=call,
        served=served,
        descriptor=yaml.safe_load(DESCRIPTOR.read_text()),
        person_a=PERSON,
        person_b=ALEX_PERSON,
        shared_term="lighthouse",
        private_a_term="tangerine",
        private_b_term="graphite",
        long_term="marathon",
        unknown_id=unknown,
        expired_person=EXPIRED,
    )


@pytest.fixture
def documents_target(mcp: Mcp) -> Target:
    return make_target(mcp)


def tools_over(transport: httpx.AsyncBaseTransport, base_url: str = "https://example.atlassian.net/wiki") -> Tools:
    return Tools(Confluence(transport, base_url))


__all__ = ["ALEX_PERSON", "EXPIRED", "PERSON", "SAM_PERSON"]
