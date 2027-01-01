# SPDX-License-Identifier: Apache-2.0
"""IMAP over TLS (port 993), with the standard library's client on a socket this server opened itself."""

from __future__ import annotations

import base64
import imaplib
import re
import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime

from pydantic import SecretStr

from .errors import InDoubt, Refused, Unreachable
from .net import TIMEOUT, Dialer, MailServerAddress
from .store import Selected, Stored

#: The bytes of one message's headers that are read in a listing.
HEADER_BYTES = 65_536
_UID = re.compile(rb"\bUID (\d+)")
_DATE = re.compile(rb'INTERNALDATE "([^"]+)"')


def utf7(name: str) -> str:
    """A folder's name in IMAP's modified UTF-7 (RFC 3501 5.1.3)."""
    out: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if pending:
            encoded = base64.b64encode("".join(pending).encode("utf-16-be")).decode("ascii")
            out.append("&" + encoded.rstrip("=").replace("/", ",") + "-")
            pending.clear()

    for char in name:
        if " " <= char <= "~":
            flush()
            out.append("&-" if char == "&" else char)
        else:
            pending.append(char)
    flush()
    return "".join(out)


def quoted(name: str) -> str:
    if any(c in name for c in "\r\n\0"):
        raise Refused("a folder's name holds no line break")
    return '"' + utf7(name).replace("\\", "\\\\").replace('"', '\\"') + '"'


class _Client(imaplib.IMAP4):
    """`imaplib` over a socket the dialer opened to a checked address, wrapped before the greeting: not one
    byte goes in clear."""

    def __init__(self, dialer: Dialer, address: MailServerAddress) -> None:
        self._dialer = dialer
        self._address = address
        super().__init__(address.host, address.port, timeout=TIMEOUT)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        raw = self._dialer.connect(self._address.host, self._address.port, timeout or TIMEOUT)
        return self._dialer.wrap(raw, self._address.host)


class ImapSession:
    def __init__(self, client: _Client) -> None:
        self.client = client

    def select(self, folder: str, *, write: bool = False) -> Selected:
        status, _ = self.client.select(quoted(folder), readonly=not write)
        if status != "OK":
            raise Refused(f"the mailbox has no folder named {folder!r}")
        validity = self._response("UIDVALIDITY")
        following = self._response("UIDNEXT")
        if validity is None:
            raise Refused("the server gives no UIDVALIDITY: its message numbers cannot be kept")
        if following is None:
            uids = self._search("ALL")
            return Selected(validity, max(uids, default=0))
        return Selected(validity, max(int(following) - 1, 0))

    def _response(self, code: str) -> str | None:
        _, data = self.client.response(code)
        last = data[-1] if data else None
        return last.decode("ascii", "replace") if isinstance(last, bytes) and last.isdigit() else None

    def _search(self, *criteria: str) -> list[int]:
        status, data = self.client.uid("SEARCH", *criteria)
        if status != "OK":
            raise Refused("the server refused the search")
        return sorted(int(n) for part in data if isinstance(part, bytes) for n in part.split())

    def uids_after(self, uid: int, limit: int) -> list[int]:
        # `n:*` answers the last message even when its uid is below n.
        return [n for n in self._search("UID", f"{uid + 1}:*") if n > uid][:limit]

    def _fetch(self, uids: str, items: str) -> list[tuple[bytes, bytes | None]]:
        """Each answer's attributes (before and after its literal) and its literal."""
        status, data = self.client.uid("FETCH", uids, items)
        if status != "OK":
            raise Refused("the server refused the fetch")
        found: list[tuple[bytes, bytes | None]] = []
        literal_open = False
        for part in data:
            if isinstance(part, tuple):
                found.append((bytes(part[0]), bytes(part[1])))
                literal_open = True
            elif isinstance(part, bytes):
                if literal_open:
                    meta, literal = found[-1]
                    found[-1] = (meta + b" " + part, literal)
                    literal_open = False
                else:
                    found.append((part, None))
        return found

    def _stored(self, uids: str, items: str) -> list[Stored]:
        out: list[Stored] = []
        for meta, literal in self._fetch(uids, items):
            uid = _UID.search(meta)
            if uid is None or literal is None:
                continue
            date = _DATE.search(meta)
            received = None
            if date is not None:
                try:
                    received = datetime.strptime(date.group(1).decode("ascii").strip(), "%d-%b-%Y %H:%M:%S %z")
                except ValueError:
                    received = None
            out.append(Stored(int(uid.group(1)), received, literal))
        return out

    def headers(self, uids: list[int]) -> list[Stored]:
        if not uids:
            return []
        joined = ",".join(str(u) for u in uids)
        return self._stored(joined, f"(UID INTERNALDATE BODY.PEEK[HEADER]<0.{HEADER_BYTES}>)")

    def size(self, uid: int) -> int | None:
        for meta, _ in self._fetch(str(uid), "(UID RFC822.SIZE)"):
            size = re.search(rb"RFC822\.SIZE (\d+)", meta)
            found = _UID.search(meta)
            if size and found and int(found.group(1)) == uid:
                return int(size.group(1))
        return None

    def fetch(self, uid: int) -> Stored | None:
        found = self._stored(str(uid), "(UID INTERNALDATE BODY.PEEK[])")
        return next((s for s in found if s.uid == uid), None)

    def find(self, message_id: str) -> int | None:
        if not message_id.isascii() or any(c in message_id for c in '"\\\r\n'):
            return None
        found = self._search("HEADER", "Message-ID", f'"{message_id}"')
        return found[-1] if found else None

    def append(self, folder: str, raw: bytes) -> None:
        status, _ = self.client.append(quoted(folder), "(\\Seen)", None, raw)
        if status != "OK":
            raise Refused(f"the server did not keep the copy in {folder!r}")

    def move(self, uid: int, folder: str) -> None:
        capabilities = self.client.capabilities
        target = quoted(folder)
        atomic = "MOVE" in capabilities
        if not atomic and "UIDPLUS" not in capabilities:
            raise Refused("the server can neither MOVE nor expunge one message: nothing was moved")
        try:
            if atomic:
                status, _ = self.client.uid("MOVE", str(uid), target)
            else:
                status, _ = self.client.uid("COPY", str(uid), target)
            if status != "OK":
                raise Refused(f"the server did not move the message: is there a folder named {folder!r}?")
        except (imaplib.IMAP4.abort, OSError) as error:
            raise InDoubt("the connection was lost while the message was being moved") from error
        if atomic:
            return
        try:
            self.client.uid("STORE", str(uid), "+FLAGS.SILENT", "(\\Deleted)")
            self.client.uid("EXPUNGE", str(uid))
        except (imaplib.IMAP4.error, OSError) as error:
            raise InDoubt("the message was copied; whether the original was removed is not known") from error

    def sent_folder(self) -> str:
        status, data = self.client.list()
        if status == "OK":
            for part in data:
                line = part if isinstance(part, bytes) else None
                if line is None:
                    continue
                found = re.match(rb'\(([^)]*)\) (?:"[^"]*"|NIL) (.+)$', line)
                if found and rb"\sent" in found.group(1).lower().split():
                    name = found.group(2).decode("ascii", "replace").strip()
                    if name.startswith('"') and name.endswith('"'):
                        name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                    return _from_utf7(name)
        return "Sent"


def _from_utf7(name: str) -> str:
    def decode(match: re.Match[str]) -> str:
        body = match.group(1)
        if not body:
            return "&"
        padded = body.replace(",", "/") + "=" * (-len(body) % 4)
        return base64.b64decode(padded).decode("utf-16-be", "replace")

    return re.sub(r"&([A-Za-z0-9+,]*)-", decode, name)


class ImapStore:
    def __init__(self, dialer: Dialer, address: MailServerAddress, user: str, password: SecretStr) -> None:
        self.dialer = dialer
        self.address = address
        self.user = user
        self.password = password

    @contextmanager
    def session(self) -> Iterator[ImapSession]:
        """One connection, signed in, closed at the end. Every failure comes out as this server's own, with
        none of the server's words: a server may repeat what it was sent."""
        client: _Client | None = None
        try:
            client = _Client(self.dialer, self.address)
            try:
                client.login(self.user, self.password.get_secret_value())
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error:
                raise Refused(
                    "the mailbox refused to sign in: check the address and the application password, "
                    "and that IMAP is on"
                ) from None
            # What the server can do is often said only once signed in.
            status, data = client.capability()
            if status == "OK" and isinstance(data[-1], bytes):
                client.capabilities = tuple(data[-1].decode("ascii", "replace").upper().split())
            yield ImapSession(client)
        except (imaplib.IMAP4.abort, ssl.SSLError, OSError) as error:
            raise Unreachable(f"the connection to {self.address.host} was lost") from error
        except imaplib.IMAP4.error:
            raise Refused("the mailbox refused a command") from None
        finally:
            if client is not None:
                with suppress(imaplib.IMAP4.error, OSError):
                    client.logout()
