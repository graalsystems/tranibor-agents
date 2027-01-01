# SPDX-License-Identifier: Apache-2.0
"""SMTP with TLS from the first byte (465) or `STARTTLS` before anything else (587). Never in clear.

The message is handed over command by command, because what a failure means depends on when it happens: until
the server has the whole message, nothing was sent; after, a lost answer is a doubt, never a failure.
"""

from __future__ import annotations

import re
import smtplib
import socket
import ssl

from pydantic import SecretStr

from .errors import InDoubt, Refused, Unreachable
from .net import TIMEOUT, Dialer, MailServerAddress

#: What this server calls itself in `EHLO`: not the pod's name.
HELO = "[127.0.0.1]"


class _Client(smtplib.SMTP):
    """`smtplib` over a socket the dialer opened to a checked address."""

    def __init__(self, dialer: Dialer, address: MailServerAddress) -> None:
        self._dialer = dialer
        self._address = address
        super().__init__(local_hostname=HELO, timeout=TIMEOUT)
        # What `starttls` verifies the certificate against.
        self._host = address.host

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        raw = self._dialer.connect(self._address.host, self._address.port, timeout)
        if self._address.scheme == "smtps":
            return self._dialer.wrap(raw, self._address.host)
        return raw


def _answer(code: int, what: str) -> None:
    """Raises for a negative answer given while nothing is sent yet."""
    if 400 <= code < 500:
        raise Unreachable(f"the server asks to try later: {what} ({code})")
    raise Refused(f"the server refused {what} ({code})")


def _wire(raw: bytes) -> bytes:
    """The message as `DATA` carries it: CRLF lines, dots doubled, the final dot."""
    body = re.sub(rb"\r\n|\r|\n", b"\r\n", raw)
    body = re.sub(rb"(?m)^\.", b"..", body)
    if not body.endswith(b"\r\n"):
        body += b"\r\n"
    return body + b".\r\n"


class SmtpOutbox:
    def __init__(self, dialer: Dialer, address: MailServerAddress, user: str, password: SecretStr) -> None:
        self.dialer = dialer
        self.address = address
        self.user = user
        self.password = password

    def _open(self, client: _Client) -> None:
        code, _ = client.connect(self.address.host, self.address.port)
        if code != 220:
            _answer(code, "the connection")
        client.ehlo_or_helo_if_needed()
        if self.address.scheme == "smtp":
            if not client.has_extn("starttls"):
                raise Refused(f"{self.address.host} offers no STARTTLS: nothing is said to it in clear")
            try:
                code, _ = client.starttls(context=self.dialer.tls())
            except ssl.SSLCertVerificationError as error:
                raise Refused(f"the certificate of {self.address.host} is not trusted") from error
            if code != 220:
                raise Refused(f"{self.address.host} refused STARTTLS: nothing is said to it in clear")
            client.ehlo()
        if not isinstance(client.sock, ssl.SSLSocket):
            raise Refused("the connection is not encrypted: nothing is sent")
        try:
            client.login(self.user, self.password.get_secret_value())
        except smtplib.SMTPServerDisconnected:
            raise
        except smtplib.SMTPException:
            raise Refused(
                "the mail server refused to sign in: check the address and the application password"
            ) from None

    def send(self, sender: str, recipients: list[str], raw: bytes) -> None:
        client = _Client(self.dialer, self.address)
        try:
            try:
                self._open(client)
                code, _ = client.mail(sender)
                if code != 250:
                    _answer(code, "the sender")
                for recipient in recipients:
                    code, _ = client.rcpt(recipient)
                    if code not in (250, 251):
                        client.rset()
                        _answer(code, "a recipient; nothing was sent to anybody")
                code, _ = client.docmd("DATA")
                if code != 354:
                    _answer(code, "the message")
            except (smtplib.SMTPException, OSError) as error:
                raise Unreachable(f"the connection to {self.address.host} failed before the message left") from error
            # From here the server may have the message.
            try:
                client.send(_wire(raw))
                code, _ = client.getreply()
            except (smtplib.SMTPException, OSError) as error:
                raise InDoubt("the connection was lost after the message was handed to the mail server") from error
            if code == 250:
                return
            if 400 <= code < 600:
                _answer(code, "the message")
            raise InDoubt("the mail server's answer to the message cannot be read")
        finally:
            try:
                client.quit()
            except (smtplib.SMTPException, OSError):
                client.close()
