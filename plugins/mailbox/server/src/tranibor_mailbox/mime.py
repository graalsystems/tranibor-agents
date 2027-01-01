# SPDX-License-Identifier: Apache-2.0
"""A received message as the platform reads it: identifiers, thread, marks of an automatic answer, plain text.

Everything here was written by a stranger. HTML becomes text with the standard library's parser, which fetches
nothing; charsets that lie are survived; every field is bounded by what `mailbox-message.schema.json` allows.
"""

from __future__ import annotations

import email
import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from email import policy
from email.header import decode_header
from email.message import Message
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any

MAX_TEXT_BYTES = 200 * 1024
MAX_TEXT_CHARS = 200_000
MAX_ATTACHMENTS = 20
#: How much HTML is parsed: far more than the text kept, and a bound on the time it takes.
MAX_HTML_CHARS = 2_000_000
MAX_PARTS = 200
QUOTE_MARK = "[quoted history cut]"
CUT_MARK = "[message cut at 200 KiB]"
_ID = re.compile(r"<[^<>\s]+@?[^<>\s]*>")


# ───────────────────────────── Bytes and headers ─────────────────────────────


def decode_bytes(data: bytes, declared: str | None) -> str:
    """The text of `data`, whatever its label says: UTF-8 when the bytes are UTF-8, else the declared charset,
    else Windows-1252, else byte for byte."""
    name = (declared or "").strip().lower()
    stateful = name.startswith(("utf-16", "utf-32", "iso-2022", "utf-7", "hz"))
    for charset in ([name, "utf-8"] if stateful else ["utf-8", name]) + ["cp1252"]:
        if not charset or charset in ("us-ascii", "ascii", "unknown-8bit"):
            continue
        try:
            return data.decode(charset)
        except (LookupError, ValueError):
            continue
    return data.decode("latin-1")


def _raw_bytes(value: str) -> bytes:
    return value.encode("ascii", "surrogateescape") if not _has_wide(value) else value.encode("utf-8", "replace")


def _has_wide(value: str) -> bool:
    return any(ord(c) > 127 and not 0xDC80 <= ord(c) <= 0xDCFF for c in value)


def header_text(value: Any) -> str:
    """One header as text: encoded words and raw 8-bit bytes decoded, control characters out, one line."""
    if value is None:
        return ""
    try:
        chunks = decode_header(value)
    except (ValueError, LookupError, email.errors.HeaderParseError):
        chunks = [(str(value), None)]
    parts = [chunk if isinstance(chunk, str) else decode_bytes(chunk, charset) for chunk, charset in chunks]
    text = "".join(parts)
    if any(0xDC80 <= ord(c) <= 0xDCFF for c in text):
        text = decode_bytes(_raw_bytes(text), None)
    return one_line(text)


def one_line(text: str) -> str:
    return " ".join("".join(" " if unicodedata.category(c).startswith("C") else c for c in text).split())


def addresses(message: Message, name: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    # Parsed before the names are decoded: an encoded name may hold `<` or a comma.
    values = [str(v) for v in message.get_all(name, [])]
    for display, address in getaddresses(values):
        address = one_line(address).replace(" ", "")[:320]
        if "@" not in address:
            continue
        entry = {"email": address}
        if shown := header_text(display)[:200]:
            entry["name"] = shown
        found.append(entry)
        if len(found) == 50:
            break
    return found


def identifiers(value: Any) -> list[str]:
    return [m for m in _ID.findall(str(value or "")) if len(m) <= 998 and m.isascii() and m.isprintable()]


def message_identifier(value: Any) -> str:
    found = identifiers(value)
    if found:
        return found[0]
    text = header_text(value)
    if not text:
        return ""
    return text[:998] if text.isascii() else hashlib.sha256(text.encode()).hexdigest()


def is_automatic(message: Message, sender: str, own_address: str) -> bool:
    """A machine wrote it, it went to a list, or the mailbox wrote it itself: never a request (RFC 3834)."""
    if sender.casefold() == own_address.casefold():
        return True
    submitted = str(message.get("Auto-Submitted", "")).strip().lower()
    if submitted and submitted.split(";")[0].strip() != "no":
        return True
    if message.get("X-Auto-Response-Suppress") is not None:
        return True
    if str(message.get("Precedence", "")).strip().lower() in ("bulk", "list", "junk"):
        return True
    if message.get("List-Id") is not None or message.get("List-Unsubscribe") is not None:
        return True
    returned = message.get("Return-Path")
    if returned is not None and str(returned).strip() in ("<>", ""):
        return True
    return str(message.get_content_type()) == "multipart/report"


def authentication_note(message: Message) -> str:
    """What the topmost `Authentication-Results` says of the sender. It is the message's word: this server
    cannot tell a provider's header from one the sender wrote."""
    header = str(message.get("Authentication-Results", ""))
    results = []
    for method in ("spf", "dkim", "dmarc"):
        if found := re.search(rf"(?<![\w.-]){method}\s*=\s*([a-z]+)", header, re.I):
            results.append(f"{method}={found.group(1).lower()}")
    if not results:
        return ""
    return f"[sender authentication, as the message's headers report it, not verified here: {', '.join(results)}]"


# ───────────────────────────── HTML to text ─────────────────────────────

_BLOCKS = frozenset(
    {
        "address",
        "article",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tr",
        "ul",
    }
)
_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
_UNSEEN = frozenset({"head", "script", "style", "template", "title", "noscript", "svg", "iframe", "object"})
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        #: The open elements, each with whether it hides what it holds, and how many of them do.
        self.open: list[tuple[str, bool]] = []
        self.counts: dict[str, int] = {}
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCKS:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" ")
        if tag in _VOID:
            return
        given = dict(attrs)
        hides = tag in _UNSEEN or "hidden" in given or _HIDDEN.search(given.get("style") or "") is not None
        self.open.append((tag, hides))
        self.counts[tag] = self.counts.get(tag, 0) + 1
        self.hidden += hides

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCKS:
            self.out.append("\n")
        if not self.counts.get(tag):
            return
        while self.open:
            name, hides = self.open.pop()
            self.counts[name] -= 1
            self.hidden -= hides
            if name == tag:
                return

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.out.append(data)


def html_to_text(html: str) -> str:
    parser = _Text()
    try:
        parser.feed(html[:MAX_HTML_CHARS])
        parser.close()
    except (AssertionError, ValueError):
        pass  # what was read before the markup broke
    lines = [" ".join(line.split()) for line in "".join(parser.out).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ───────────────────────────── Text ─────────────────────────────

_INTRO = re.compile(
    r"^\s*(-{2,}\s*(original message|message d'origine|ursprüngliche nachricht|mensaje original)\s*-{2,}"
    r"|(on|le|am|el)\b.{0,300}\b(wrote|a écrit|schrieb|escribió)\s*:)\s*$",
    re.I,
)
_OUTLOOK = re.compile(r"^\s*(_{20,}|(from|de|von)\s*:.+)\s*$", re.I)
_SENT = re.compile(r"^\s*(sent|envoyé|date|gesendet|enviado)\s*:", re.I)


def cut_quoted(text: str) -> str:
    """The message without the history quoted under it, which is marked. Answers written between quoted lines
    stay, and so does a message that is nothing but a quotation or a forward."""
    lines = text.split("\n")
    cut: int | None = None
    for at, line in enumerate(lines):
        joined = f"{line} {lines[at + 1]}" if at + 1 < len(lines) else line
        if _INTRO.match(line) or (line.lstrip().lower().startswith(("on ", "le ")) and _INTRO.match(joined)):
            cut = at
            break
        if _OUTLOOK.match(line):
            following = lines[at + 1 : at + 5]
            start = [line, *following] if not line.strip().startswith("_") else following
            if any(x.lstrip().lower().startswith(("from:", "de :", "de:", "von:")) for x in start[:2]) and any(
                _SENT.match(x) for x in following
            ):
                cut = at
                break
    if cut is None:
        cut = len(lines)
        while cut and (not lines[cut - 1].strip() or lines[cut - 1].lstrip().startswith(">")):
            cut -= 1
        if not any(line.lstrip().startswith(">") for line in lines[cut:]):
            return text.strip()
    kept = "\n".join(lines[:cut]).strip()
    return f"{kept}\n\n{QUOTE_MARK}" if kept else text.strip()


def bound(text: str, tail: str = "") -> str:
    """`text`, then `tail`, within the 200 KiB a message may weigh."""
    text = "".join(c for c in text.replace("\r\n", "\n").replace("\r", "\n") if c in "\n\t" or c >= " ")
    room = MAX_TEXT_BYTES - len(tail.encode()) - 64
    encoded = text.encode("utf-8", "replace")[: MAX_TEXT_CHARS * 4]
    if len(encoded) > room or len(text) > MAX_TEXT_CHARS - len(tail) - 64:
        text = encoded[:room].decode("utf-8", "ignore")[: MAX_TEXT_CHARS - len(tail) - 64]
        text = f"{text}\n{CUT_MARK}"
    return f"{text}\n\n{tail}".strip() if tail else text.strip()


# ───────────────────────────── Parts ─────────────────────────────


@dataclass(frozen=True, slots=True)
class Part:
    part: str
    name: str
    media_type: str
    data: bytes


def _payload(part: Message) -> bytes:
    if part.get_content_type() == "message/rfc822":
        inner = part.get_payload()
        first = inner[0] if isinstance(inner, list) and inner else None
        return first.as_bytes() if isinstance(first, Message) else b""
    data = part.get_payload(decode=True)
    return data if isinstance(data, bytes) else b""


def _walk(message: Message) -> list[tuple[str, Message]]:
    """The leaves, numbered as IMAP numbers parts. An attached message is one leaf."""
    leaves: list[tuple[str, Message]] = []

    def visit(part: Message, number: str, depth: int) -> None:
        if len(leaves) >= MAX_PARTS or depth > 8:
            return
        payload = part.get_payload()
        if part.get_content_maintype() == "multipart" and isinstance(payload, list):
            for index, child in enumerate((c for c in payload if isinstance(c, Message)), 1):
                visit(child, f"{number}.{index}" if number else str(index), depth + 1)
        else:
            leaves.append((number or "1", part))

    visit(message, "", 0)
    return leaves


def _filename(part: Message) -> str:
    try:
        name = part.get_filename()
    except (ValueError, LookupError, TypeError):
        name = None
    return header_text(name).replace("\\", "/").rsplit("/", 1)[-1] if name else ""


def parts_of(message: Message) -> tuple[str, list[Part]]:
    """The message's own text (plain, else its HTML as text) and its attachments."""
    plain: list[str] = []
    html: list[str] = []
    files: list[Part] = []
    for number, part in _walk(message):
        media = part.get_content_type().lower()
        name = _filename(part)
        attached = part.get_content_disposition() == "attachment" or bool(name)
        if not attached and media in ("text/plain", "text/html"):
            text = decode_bytes(_payload(part), str(part.get_param("charset") or ""))
            (plain if media == "text/plain" else html).append(text)
            continue
        data = _payload(part)
        if not name and not attached and not data:
            continue
        kind = media if media.isascii() and len(media) <= 127 else "application/octet-stream"
        files.append(Part(number, name[-255:] or f"attachment-{number}", kind, data))
    body = "\n\n".join(t for t in plain if t.strip())
    if not body.strip():
        body = "\n\n".join(filter(None, (html_to_text(t) for t in html)))
    return body, files


# ───────────────────────────── The message ─────────────────────────────


def parse(raw: bytes) -> Message:
    return email.message_from_bytes(raw, policy=policy.compat32)


def when(message: Message, received: datetime | None) -> str:
    """When the server received it; the sender's own date only when the server says none."""
    moment = received
    if moment is None:
        try:
            moment = parsedate_to_datetime(str(message.get("Date")))
        except (TypeError, ValueError, OverflowError):
            moment = datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.isoformat()


def summary(uid: int, uid_validity: str, raw: bytes, received: datetime | None, own: str) -> dict[str, Any]:
    """What a listing says of a message. It never fails: a message left out would be passed by for good."""
    try:
        message = parse(raw)
        senders = addresses(message, "From")
        sender = senders[0] if senders else {"email": ""}
        own_id = message_identifier(message.get("Message-ID")) or f"<no-id.{uid_validity}.{uid}@mailbox>"
        thread = identifiers(message.get("References")) or identifiers(message.get("In-Reply-To"))
        return {
            "uid": uid,
            "message_id": own_id,
            "thread_id": thread[0] if thread else own_id,
            "from": sender,
            "to": addresses(message, "To"),
            "subject": header_text(message.get("Subject"))[:998],
            "at": when(message, received),
            "automatic": is_automatic(message, sender["email"], own),
        }
    except Exception:  # a hostile header must not stop the mailbox
        unread = f"<unreadable.{uid_validity}.{uid}@mailbox>"
        return {
            "uid": uid,
            "message_id": unread,
            "thread_id": unread,
            "from": {"email": ""},
            "to": [],
            "subject": "(this message could not be read)",
            "at": (received or datetime.now(UTC)).isoformat(),
            "automatic": False,
        }


def whole(uid: int, uid_validity: str, raw: bytes, received: datetime | None, own: str) -> dict[str, Any]:
    found = summary(uid, uid_validity, raw, received, own)
    try:
        message = parse(raw)
        body, files = parts_of(message)
        found["text"] = bound(cut_quoted(body.replace("\r\n", "\n")), authentication_note(message))
        found["attachments"] = [
            {"part": f.part, "name": f.name, "media_type": f.media_type, "bytes": len(f.data)}
            for f in files[:MAX_ATTACHMENTS]
        ]
    except Exception:  # as above
        found["text"] = "(This message could not be read. Open it in the mailbox.)"
        found["attachments"] = []
    return found
