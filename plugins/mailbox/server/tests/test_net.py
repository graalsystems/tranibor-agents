# SPDX-License-Identifier: Apache-2.0
"""Where this server connects: three address forms, a public address only, TLS verified, nothing in clear."""

from __future__ import annotations

import dataclasses
import socket
import ssl
import threading
from typing import Any

import pytest

from tranibor_mailbox import net as netmod
from tranibor_mailbox.errors import Refused
from tranibor_mailbox.net import Dialer, is_public, parse_address

from .conftest import Net, mcp_of, send
from .servers import HOST, PASSWORD


@pytest.mark.parametrize(
    ("value", "port"),
    [
        ("imaps://imap.example.com", 993),
        ("imaps://imap.example.com:993", 993),
        ("smtps://s.example.com", 465),
        ("smtp://s.example.com:587", 587),
    ],
)
def test_the_three_address_forms(value: str, port: int) -> None:
    assert parse_address(value, ("imaps", "smtps", "smtp"), "X").port == port


@pytest.mark.parametrize(
    "value",
    [
        "smtp://s.example.com",
        "smtp://s.example.com:25",
        "imaps://h.example.com:143",
        "imap://h.example.com",
        "https://h.example.com",
        "imaps://user:pw@h.example.com",
        "imaps://h.example.com/x",
        "h.example.com",
        "",
    ],
)
def test_any_other_form_is_refused_without_repeating_it(value: str) -> None:
    with pytest.raises(ValueError, match="MAILBOX_X") as refused:
        parse_address(value, ("imaps", "smtps", "smtp"), "MAILBOX_X")
    assert "pw@" not in str(refused.value)


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.5",
        "127.0.0.1",
        "169.254.169.254",
        "192.168.1.1",
        "172.16.3.4",
        "100.64.0.1",
        "0.0.0.0",  # noqa: S104
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:10.0.0.5",
        "2002:0a00:0005::1",
        "64:ff9b::a00:5",
        "nonsense",
    ],
)
def test_what_is_not_public(address: str) -> None:
    assert not is_public(address)


def test_what_is_public() -> None:
    assert is_public("93.184.216.34") and is_public("2606:2800:220:1:248:1893:25c8:1946")


@pytest.mark.parametrize("answers", [["10.1.2.3"], ["93.184.216.34", "127.0.0.1"], ["169.254.169.254"]])
async def test_a_private_address_is_refused(monkeypatch: pytest.MonkeyPatch, net: Net, answers: list[str]) -> None:
    """With the server's own rule, whatever the resolver says, and before any socket is opened."""
    opened: list[Any] = []
    monkeypatch.setattr(netmod.socket, "create_connection", lambda *a, **k: opened.append(a))
    dialer = Dialer(resolver=lambda host, port: answers, context=net.dialer.context)
    with pytest.raises(Refused, match="private"):
        dialer.connect(HOST, 993)
    mcp = mcp_of(net.runtime(dialer=dialer))
    assert "private" in await mcp.error("list_messages")
    assert "private" in await mcp.error("send_message", **send())
    assert not opened


async def test_the_checked_address_is_the_one_dialled(net: Net) -> None:
    """One resolution a connection: what answers the second time is never asked for it."""
    asked: list[str] = []

    def resolver(host: str, port: int) -> list[str]:
        asked.append(host)
        return ["127.0.0.1"]

    dialer = dataclasses.replace(net.dialer, resolver=resolver)
    await mcp_of(net.runtime(dialer=dialer)).call("list_messages", latest=True)
    assert asked == [HOST]


async def test_no_clear_text(net: Net) -> None:
    """587 without STARTTLS says nothing that matters; on 993 the first byte is TLS's."""
    net.smtp.offers_starttls = False
    message = await mcp_of(net.runtime("smtp")).error("send_message", **send())
    assert "STARTTLS" in message
    assert [c.split(" ")[0].upper() for c, _ in net.smtp.commands if c.upper() != "QUIT"] == ["EHLO"]
    assert not net.smtp.accepted

    heard: list[bytes] = []
    listener = socket.create_server(("127.0.0.1", 0))

    def listen() -> None:
        connection, _ = listener.accept()
        heard.append(connection.recv(4096))
        connection.sendall(b"* OK plain greeting\r\n")
        connection.close()

    thread = threading.Thread(target=listen)
    thread.start()
    dialer = dataclasses.replace(net.dialer, port_map=lambda port: listener.getsockname()[1])
    assert "TLS" in await mcp_of(net.runtime(dialer=dialer)).unreachable("list_messages", {})
    thread.join()
    listener.close()
    assert heard[0][0] == 0x16  # a TLS handshake record
    assert b"LOGIN" not in heard[0] and PASSWORD.encode() not in heard[0]


async def test_starttls_comes_before_the_password(net: Net) -> None:
    await mcp_of(net.runtime("smtp")).call("send_message", **send())
    verbs = [(c.split(" ")[0].upper(), secure) for c, secure in net.smtp.commands]
    assert verbs[:2] == [("EHLO", False), ("STARTTLS", False)]
    assert all(secure for verb, secure in verbs[2:])
    assert ("AUTH", True) in verbs and len(net.smtp.accepted) == 1


@pytest.mark.parametrize("smtp", ["smtps", "smtp"])
async def test_an_untrusted_certificate_is_refused(net: Net, smtp: str) -> None:
    dialer = dataclasses.replace(net.dialer, context=ssl.create_default_context())
    mcp = mcp_of(net.runtime(smtp, dialer=dialer))
    assert "certificate" in await mcp.error("list_messages")
    assert not net.imap.commands
    assert await mcp.error("send_message", **send())
    assert not net.smtps.accepted and not net.smtp.accepted
    assert not [c for c, _ in (*net.smtps.commands, *net.smtp.commands) if c.startswith("AUTH")]
