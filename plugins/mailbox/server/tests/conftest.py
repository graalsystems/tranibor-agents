# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult
from pydantic import SecretStr

from tranibor_mailbox.app import Runtime, build_server
from tranibor_mailbox.config import Settings
from tranibor_mailbox.fake import FakeMailbox
from tranibor_mailbox.net import Dialer, MailServerAddress

from .servers import HOST, PASSWORD, USER, ImapServer, SmtpServer, certificates

KEY = "0123456789abcdef01234567"  # gitleaks:allow - a fixture, accepted by nothing real


@pytest.fixture(scope="session")
def tls() -> Any:
    return certificates()


def settings_for(smtp: str = "smtps", password: str = PASSWORD) -> Settings:
    port = 465 if smtp == "smtps" else 587
    return Settings(
        instance="mailbox",
        address=USER,
        imap=MailServerAddress("imaps", HOST, 993),
        smtp=MailServerAddress(smtp, HOST, port),
        password=SecretStr(password),
    )


@dataclass
class Net:
    """The mail servers of one test and the dialer that reaches them: the loopback, allowed for the tests
    only, with their own authority."""

    box: FakeMailbox
    imap: ImapServer
    smtps: SmtpServer
    smtp: SmtpServer
    dialer: Dialer

    def runtime(self, smtp: str = "smtps", password: str = PASSWORD, dialer: Dialer | None = None) -> Runtime:
        return Runtime(settings_for(smtp, password), dialer=dialer or self.dialer)


@pytest.fixture
def net(tls: Any) -> Iterator[Net]:
    server, client = tls
    box = FakeMailbox()
    imap = ImapServer(box, server)
    smtps = SmtpServer(box, server)
    smtp = SmtpServer(box, server, starttls=True)
    ports = {993: imap.port, 465: smtps.port, 587: smtp.port}
    dialer = Dialer(
        resolver=lambda host, port: ["127.0.0.1"],
        allowed=lambda address: True,
        context=client,
        port_map=ports.__getitem__,
    )
    yield Net(box, imap, smtps, smtp, dialer)
    for each in (imap, smtps, smtp):
        each.close()


class Mcp:
    """Calls a tool in-process through the MCP protocol."""

    def __init__(self, server: MCPServer) -> None:
        self.server = server

    async def raw(self, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        async with Client(self.server) as client:
            return await client.call_tool(tool, arguments)

    async def unreachable(self, tool: str, arguments: dict[str, Any]) -> str:
        """The protocol error a call ends with when the mail server does not answer."""
        try:
            await self.raw(tool, arguments)
        except Exception as error:  # the in-process client wraps it in an exception group
            said: list[BaseException] = [error]
            while isinstance(said[0], BaseExceptionGroup):
                said = list(said[0].exceptions)
            assert "unreachable" in str(said[0]), said[0]
            return str(said[0])
        raise AssertionError("the call did not fail at the protocol level")

    async def call(self, tool: str, /, **arguments: Any) -> dict[str, Any]:
        result = await self.raw(tool, arguments)
        assert not result.is_error, result.content
        assert result.structured_content is not None
        return dict(result.structured_content)

    async def error(self, tool: str, /, **arguments: Any) -> str:
        result = await self.raw(tool, arguments)
        assert result.is_error, result.structured_content
        return str(getattr(result.content[0], "text", ""))


def mcp_of(runtime: Runtime) -> Mcp:
    return Mcp(build_server(runtime))


@pytest.fixture
def fake_runtime() -> Runtime:
    return Runtime(Settings.from_env({"MAILBOX_FAKE": "1"}))


@pytest.fixture
def fake_mcp(fake_runtime: Runtime) -> Mcp:
    return mcp_of(fake_runtime)


def send(**more: Any) -> dict[str, Any]:
    return {
        "to": "Nora Vale <nora.vale@client.example>",
        "subject": "Your shelf",
        "text": "It is ready.",
        "action_key": KEY,
        **more,
    }
