# SPDX-License-Identifier: Apache-2.0
"""How a mail server is reached: one of three address forms, a public address only, TLS verified.

The host is resolved once for a connection, every address it resolves to must be public, and the socket is
opened to one of those checked addresses. TLS is then verified against the host's **name**, so a second answer
of the resolver changes nothing.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass

from .errors import Refused, Unreachable

TIMEOUT = 20.0
#: Each scheme and its one port. Nothing else is dialled, and never 25.
PORTS = {"imaps": 993, "smtps": 465, "smtp": 587}
_ADDRESS = re.compile(r"(imaps|smtps|smtp)://(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::([0-9]+))?")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

#: `(host, port)` to the addresses it resolves to.
Resolver = Callable[[str, int], list[str]]


@dataclass(frozen=True, slots=True)
class MailServerAddress:
    scheme: str
    host: str
    port: int


def parse_address(value: str, schemes: tuple[str, ...], name: str) -> MailServerAddress:
    """`imaps://host[:993]`, `smtps://host[:465]` or `smtp://host:587`, as the platform's network rule reads
    them. The value is never repeated: somebody may have typed a password in it."""
    wanted = " or ".join(f"{s}://host:{PORTS[s]}" for s in schemes)
    found = _ADDRESS.fullmatch(value)
    if found is None or found.group(1) not in schemes:
        raise ValueError(f"{name} is required, as {wanted}, in lower case, with no user, password or path")
    scheme, host, written = found.groups()
    port = PORTS[scheme]
    if (written is None and scheme == "smtp") or (written is not None and written != str(port)):
        raise ValueError(f"{name}: the port of {scheme} is {port}; write {wanted}")
    return MailServerAddress(scheme, host.strip("[]"), port)


def system_resolver(host: str, port: int) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def is_public(address: str) -> bool:
    """A unicast address of the public internet: not private, loopback, link-local (cloud metadata),
    carrier-grade or reserved, nor an IPv6 form that carries one of those."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is None and ip in _NAT64:
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return is_public(str(inner))
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


@dataclass(frozen=True)
class Dialer:
    """The one way this server opens a socket. The defaults are the only ones it runs with: the parameters
    exist for the tests, which speak to servers on the loopback."""

    resolver: Resolver = system_resolver
    allowed: Callable[[str], bool] = is_public
    context: ssl.SSLContext | None = None
    #: The port actually dialled, for tests that cannot listen on the mail ports.
    port_map: Callable[[int], int] = lambda port: port

    def tls(self) -> ssl.SSLContext:
        context = self.context or ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context

    def connect(self, host: str, port: int, timeout: float = TIMEOUT) -> socket.socket:
        try:
            addresses = self.resolver(host, port)
        except OSError as error:
            raise Unreachable(f"the name {host} does not resolve") from error
        if not addresses:
            raise Unreachable(f"the name {host} does not resolve")
        if not all(self.allowed(a) for a in addresses):
            raise Refused(f"{host} resolves to a private or reserved address: it is not dialled")
        last: OSError | None = None
        for address in addresses[:4]:
            try:
                return socket.create_connection((address, self.port_map(port)), timeout=timeout)
            except OSError as error:
                last = error
        raise Unreachable(f"{host}:{port} does not answer") from last

    def wrap(self, raw: socket.socket, host: str) -> ssl.SSLSocket:
        """TLS over `raw`, verified against `host`."""
        try:
            return self.tls().wrap_socket(raw, server_hostname=host)
        except ssl.SSLCertVerificationError as error:
            raw.close()
            raise Refused(f"the certificate of {host} is not trusted: {error.verify_message}") from error
        except OSError as error:
            raw.close()
            raise Unreachable(f"the TLS handshake with {host} failed") from error
