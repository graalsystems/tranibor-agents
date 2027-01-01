# SPDX-License-Identifier: Apache-2.0
"""IMAP and SMTP servers on the loopback, with TLS, over the fake mailbox. They speak what the client of this
server speaks and no more, and keep a record of every command they were sent."""

from __future__ import annotations

import base64
import datetime as dt
import re
import socket
import socketserver
import ssl
import tempfile
import threading
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from tranibor_mailbox.fake import FakeMailbox, head
from tranibor_mailbox.mime import identifiers, parse

HOST = "mail.example.test"
USER = "office@mailbox.example"
PASSWORD = "app-password-s3cret"


def certificates() -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """A throwaway authority and a certificate for `HOST`: the servers' context and the client's."""
    now = dt.datetime.now(dt.UTC)

    def name(value: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])

    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())

    def build(subject: str, public: Any, ca: bool, extensions: list[tuple[Any, bool]]) -> x509.Certificate:
        builder = (
            x509.CertificateBuilder()
            .subject_name(name(subject))
            .issuer_name(name("test authority"))
            .public_key(public)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
        )
        for extension, critical in extensions:
            builder = builder.add_extension(extension, critical)
        return builder.sign(ca_key, hashes.SHA256())

    usage = x509.KeyUsage(False, False, False, False, False, True, True, False, False)
    ca = build("test authority", ca_key.public_key(), True, [(usage, True)])
    leaf = build(HOST, key.public_key(), False, [(x509.SubjectAlternativeName([x509.DNSName(HOST)]), False)])
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "pem"
        path.write_bytes(
            leaf.public_bytes(serialization.Encoding.PEM)
            + key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        server.load_cert_chain(path)
    client = ssl.create_default_context(cadata=ca.public_bytes(serialization.Encoding.PEM).decode())
    return server, client


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, handler: type[socketserver.BaseRequestHandler]) -> None:
        super().__init__(("127.0.0.1", 0), handler)
        self.port = self.server_address[1]
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        self.shutdown()
        self.server_close()

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass  # a client that hangs up is part of the tests


class _Lines:
    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.file = sock.makefile("rb")

    def send(self, data: str | bytes) -> None:
        self.sock.sendall(data.encode() if isinstance(data, str) else data)

    def line(self) -> str:
        return self.file.readline().decode("utf-8", "replace").rstrip("\r\n")


# ───────────────────────────── IMAP ─────────────────────────────


class ImapServer(_Server):
    def __init__(self, box: FakeMailbox, context: ssl.SSLContext) -> None:
        self.box = box
        self.context = context
        self.commands: list[str] = []
        self.capabilities = "IMAP4rev1 MOVE UIDPLUS"
        super().__init__(_Imap)


class _Imap(socketserver.BaseRequestHandler):
    server: ImapServer

    def handle(self) -> None:
        io = _Lines(self.server.context.wrap_socket(self.request, server_side=True))
        io.send("* OK ready\r\n")
        selected, writable = "", False
        box = self.server.box
        while line := io.line():
            tag, _, rest = line.partition(" ")
            self.server.commands.append(rest)
            command, _, args = rest.partition(" ")
            command = command.upper()
            if command == "CAPABILITY":
                io.send(f"* CAPABILITY {self.server.capabilities}\r\n")
            elif command == "LOGIN":
                user, password = re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', args)[:2]
                if (user[0] or user[1], password[0] or password[1]) != (USER, PASSWORD):
                    io.send(f"{tag} NO [AUTHENTICATIONFAILED] wrong {args}\r\n")
                    continue
            elif command in ("SELECT", "EXAMINE"):
                name = args.strip('"')
                if name not in box.folders:
                    io.send(f"{tag} NO no such folder\r\n")
                    continue
                selected, writable = name, command == "SELECT"
                folder = box.folders[name]
                io.send(f"* {len(folder.messages)} EXISTS\r\n* OK [UIDVALIDITY {folder.validity}] ok\r\n")
                io.send(f"* OK [UIDNEXT {folder.next_uid}] ok\r\n")
                io.send(f"{tag} OK [{'READ-WRITE' if writable else 'READ-ONLY'}] done\r\n")
                continue
            elif command == "LIST":
                io.send('* LIST (\\HasNoChildren) "/" "INBOX"\r\n* LIST (\\HasNoChildren \\Sent) "/" "Sent"\r\n')
            elif command == "UID":
                if not self.uid(io, tag, args, selected, writable):
                    continue
            elif command == "APPEND":
                name = args.split('"')[1]
                size = int(re.search(r"\{(\d+)\}$", args).group(1))  # type: ignore[union-attr]
                if name not in box.folders:
                    io.send(f"{tag} NO [TRYCREATE] no such folder\r\n")
                    continue
                io.send("+ go\r\n")
                box.folders[name].add(io.file.read(size))
                io.line()
            elif command == "LOGOUT":
                io.send(f"* BYE\r\n{tag} OK bye\r\n")
                return
            else:
                io.send(f"{tag} BAD unknown\r\n")
                continue
            io.send(f"{tag} OK done\r\n")

    def uid(self, io: _Lines, tag: str, args: str, selected: str, writable: bool) -> bool:
        box = self.server.box
        folder = box.folders[selected]
        verb, _, rest = args.partition(" ")
        verb = verb.upper()
        if verb == "SEARCH":
            uids = sorted(folder.messages)
            if found := re.fullmatch(r"UID (\d+):\*", rest):
                low = int(found.group(1))
                # As real servers do: `n:*` holds the last message even below n.
                uids = [u for u in uids if u >= low] or uids[-1:]
            elif found := re.fullmatch(r'HEADER Message-ID "(.*)"', rest):
                uids = [
                    u
                    for u in uids
                    if found.group(1) in identifiers(parse(head(folder.messages[u][0])).get("Message-ID"))
                ]
            io.send("* SEARCH " + " ".join(map(str, uids)) + "\r\n")
        elif verb == "FETCH":
            wanted, _, items = rest.partition(" ")
            for seq, uid in enumerate((int(u) for u in wanted.split(",")), 1):
                if uid not in folder.messages:
                    continue
                raw, received = folder.messages[uid]
                if "RFC822.SIZE" in items:
                    io.send(f"* {seq} FETCH (UID {uid} RFC822.SIZE {len(raw)})\r\n")
                    continue
                body = head(raw) if "HEADER" in items else raw
                section = "BODY[HEADER]<0>" if "HEADER" in items else "BODY[]"
                date = received.strftime("%d-%b-%Y %H:%M:%S +0000")
                io.send(f'* {seq} FETCH (INTERNALDATE "{date}" {section} {{{len(body)}}}\r\n')
                io.send(body)
                io.send(f" UID {uid})\r\n")
        elif verb in ("MOVE", "COPY"):
            uid_text, _, name = rest.partition(" ")
            name = name.strip('"')
            if not writable or name not in box.folders:
                io.send(f"{tag} NO [TRYCREATE] no\r\n")
                return False
            uid = int(uid_text)
            box.folders[name].add(*folder.messages[uid])
            if verb == "MOVE":
                del folder.messages[uid]
        elif verb == "EXPUNGE":
            folder.messages.pop(int(rest), None)
        return True


# ───────────────────────────── SMTP ─────────────────────────────


class SmtpServer(_Server):
    """`starttls`: in clear until `STARTTLS`; else TLS from the first byte.

    `drop_after_data`: takes the message, then hangs up without answering. `files_sent`: keeps a copy in Sent
    itself. `replies`: the answer to a command (`MAIL`, `RCPT`, `DATA`, `.`) instead of the normal one."""

    def __init__(self, box: FakeMailbox, context: ssl.SSLContext, *, starttls: bool = False) -> None:
        self.box = box
        self.context = context
        self.starttls = starttls
        self.offers_starttls = True
        self.drop_after_data = False
        self.files_sent = False
        self.replies: dict[str, str] = {}
        #: (command, was it received over TLS)
        self.commands: list[tuple[str, bool]] = []
        self.accepted: list[tuple[list[str], bytes]] = []
        super().__init__(_Smtp)


class _Smtp(socketserver.BaseRequestHandler):
    server: SmtpServer

    def handle(self) -> None:
        server = self.server
        secure = not server.starttls
        sock = server.context.wrap_socket(self.request, server_side=True) if secure else self.request
        io = _Lines(sock)
        io.send("220 ready\r\n")
        recipients: list[str] = []
        while line := io.line():
            server.commands.append((line, secure))
            verb = line.split(" ")[0].upper()
            if verb in ("EHLO", "HELO"):
                extra = "250-STARTTLS\r\n" if not secure and server.offers_starttls else ""
                io.send(f"250-{HOST}\r\n{extra}250 AUTH PLAIN\r\n")
            elif verb == "STARTTLS":
                io.send("220 go\r\n")
                io = _Lines(server.context.wrap_socket(sock, server_side=True))
                secure = True
            elif verb == "AUTH":
                given = base64.b64decode(line.split(" ")[2]).split(b"\0")[1:]
                ok = given == [USER.encode(), PASSWORD.encode()]
                io.send("235 welcome\r\n" if ok else f"535 refused {line}\r\n")
            elif verb in ("MAIL", "RCPT"):
                reply = server.replies.get(verb, "250 ok")
                if verb == "RCPT" and reply.startswith("250"):
                    recipients.append(line.split("<")[1].split(">")[0])
                io.send(reply + "\r\n")
            elif verb == "DATA":
                reply = server.replies.get("DATA", "354 go")
                io.send(reply + "\r\n")
                if not reply.startswith("354"):
                    continue
                data = b""
                while (chunk := io.file.readline()) not in (b".\r\n", b""):
                    data += chunk[1:] if chunk.startswith(b"..") else chunk
                reply = server.replies.get(".", "250 kept")
                if reply.startswith("250"):
                    server.accepted.append((recipients, data))
                    if server.files_sent:
                        server.box.folders["Sent"].add(data)
                if server.drop_after_data:
                    io.sock.shutdown(socket.SHUT_RDWR)
                    return
                io.send(reply + "\r\n")
            elif verb == "QUIT":
                io.send("221 bye\r\n")
                return
            else:
                io.send("250 ok\r\n")
