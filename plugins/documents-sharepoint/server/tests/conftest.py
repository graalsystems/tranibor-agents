# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient
from tranibor_documents_conformance import Target, ToolFailed

from tranibor_documents_sharepoint.app import USER_TOKEN_HEADER, build_app
from tranibor_documents_sharepoint.config import Settings
from tranibor_documents_sharepoint.fake import ALEX, CAMILLE, EXPIRED, FakeGraph
from tranibor_documents_sharepoint.graph import Graph
from tranibor_documents_sharepoint.tools import Tools

DESCRIPTOR = Path(__file__).resolve().parents[2] / "servers" / "documents-sharepoint.yaml"
TOKEN = "platform-token-for-tests"
#: The fake tenant's people, as the platform would hand their tokens to the server.
PERSON = f"fake:{CAMILLE}"
ALEX_TOKEN = f"fake:{ALEX}"
#: The Host the platform's Service gives the server: not localhost, and accepted.
BASE = "http://documents-sharepoint.tranibor-plugins.svc:8080"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}


class Mcp:
    """Calls the server over HTTP as the platform does: its bearer token, and the person's token."""

    def __init__(self, http: TestClient) -> None:
        self.http = http
        self.ids = 0

    @property
    def fake(self) -> FakeGraph:
        fake = self.http.app.state.runtime.fake  # type: ignore[attr-defined]
        assert isinstance(fake, FakeGraph)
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
    env = {"DOCUMENTS_SHAREPOINT_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN}
    app = build_app(Settings.from_env(env))
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


@pytest.fixture
def mcp(http: TestClient) -> Mcp:
    return Mcp(http)


def make_target(mcp: Mcp) -> Target:
    """What the profile's conformance suite drives: this server, over HTTP as the platform calls it, on the
    fake tenant. Camille and Alex are two people whose rights differ (see `fake.py`)."""
    import yaml

    from tranibor_documents_sharepoint import ids
    from tranibor_documents_sharepoint.fake import ALEX, CAMILLE, TEAM, TEAM_DRIVE, FakeFile

    from . import documents as make

    async def call(tool: str, arguments: dict[str, Any], person: str | None) -> dict[str, Any]:
        result = mcp.raw(tool, arguments, person)
        if result.get("isError"):
            raise ToolFailed(str(result["content"][0]["text"]))
        structured = result["structuredContent"]
        assert isinstance(structured, dict)
        return structured

    async def served() -> dict[str, dict[str, Any]]:
        return {str(t["name"]): dict(t["inputSchema"]) for t in mcp.rpc("tools/list", {})["tools"]}

    # A scanned PDF that Camille and Alex may see: reading it answers `no_text_layer` (the profile names it).
    mcp.fake.files.append(
        FakeFile(
            "scanform",
            TEAM,
            "Scanned form.pdf",
            frozenset({CAMILLE, ALEX}),
            "2026-11-05T10:00:00Z",
            mime=make.PDF_MIME,
            content=make.pdf(None, drawing_only=True),
            extra_text="scanword",
        )
    )
    unknown = ids.encode(TEAM_DRIVE, "01NOSUCHITEMFAKEITEM")
    assert unknown is not None
    return Target(
        call=call,
        served=served,
        descriptor=yaml.safe_load(DESCRIPTOR.read_text()),
        person_a=PERSON,
        person_b=ALEX_TOKEN,
        shared_term="lighthouse",
        private_a_term="tangerine",
        private_b_term="graphite",
        long_term="marathon",
        unknown_id=unknown,
        unreadable={"sandstone": "unsupported_format", "obsidian": "too_large", "scanword": "no_text_layer"},
        expired_person=EXPIRED,
    )


@pytest.fixture
def documents_target(mcp: Mcp) -> Target:
    return make_target(mcp)


def tools_over(transport: httpx.AsyncBaseTransport) -> Tools:
    return Tools(Graph(transport))
