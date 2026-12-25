# SPDX-License-Identifier: Apache-2.0
"""The person's own mailbox: list or search their messages, read one (the connector's `mailbox_reads`).

Unlike the reads of `tools.py`, which keep what the person shares with one other person, these two return the
person's own mail: a listing with snippets, and one message with its text. They are off until an
administrator turns `mailbox_reads` on, and need no other permission than `Mail.Read`.

Bounded here, whatever Graph returns: at most 20 messages a listing; a body as plain text (HTML is converted,
its scripts and styles dropped), at most `MAX_CHARS` characters a call, the rest by `offset`; attachments are
named with their type and size, and their content is never asked for nor returned. Only the signed-in
person's mailbox: no shared or delegated one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel

from .errors import Failure, invalid
from .graph import Graph
from .tools import (
    MAX_PAGES,
    PAGE,
    SOURCE,
    Person,
    _limit,
    _list,
    _person,
    graph_moment,
    iso,
    parse_moment,
    snippet,
)

#: The folders a listing reads: Graph's well-known names.
FOLDERS = {"inbox": "inbox", "sent": "sentitems", "archive": "archive"}
MAX_CHARS = 20_000
DEFAULT_CHARS = 8_000
MAX_RECIPIENTS = 50
MAX_ATTACHMENTS = 20
MAX_QUERY = 200
#: The oldest date a listing filters on when none is given: Graph sorts by date only what it filters on.
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MESSAGE_ID = re.compile(r"^[A-Za-z0-9._=+-]{1,1024}$")
_LIST_SELECT = "id,subject,receivedDateTime,from,sender,isRead,isDraft,importance,hasAttachments,bodyPreview"
_READ_SELECT = "id,subject,receivedDateTime,from,sender,toRecipients,ccRecipients,isRead,hasAttachments,body"
TEXT_PREFERENCE = {"Prefer": 'outlook.body-content-type="text"'}


class Listed(BaseModel):
    id: str
    subject: str | None
    date: str | None
    sender: Person | None
    is_read: bool
    importance: str | None
    #: Attachments other than pictures inside the text.
    has_attachments: bool
    snippet: str


class Messages(BaseModel):
    source: str = SOURCE
    as_of: str
    folder: str
    messages: list[Listed]
    truncated: bool


class Attachment(BaseModel):
    name: str | None
    content_type: str | None
    size: int | None
    #: A picture inside the text, not a file the sender attached.
    inline: bool


class Message(BaseModel):
    source: str = SOURCE
    as_of: str
    id: str
    subject: str | None
    date: str | None
    sender: Person | None
    to: list[Person]
    cc: list[Person]
    is_read: bool
    #: The message's text from `offset`, plain.
    body: str
    body_chars: int
    #: Where to read on, when the text goes further.
    next_offset: int | None
    attachments: list[Attachment]


class _Text(HTMLParser):
    """The text a reader sees: blocks as line breaks, scripts, styles and the head dropped."""

    HIDDEN = frozenset({"script", "style", "head", "title"})
    BLOCKS = frozenset({"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.HIDDEN:
            self.hidden += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.HIDDEN and self.hidden:
            self.hidden -= 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def plain_text(body: Any) -> str:
    """A Graph `itemBody` as plain text. Graph is asked for text; HTML it sends anyway is converted."""
    if not isinstance(body, dict):
        return ""
    content = body.get("content")
    if not isinstance(content, str):
        return ""
    if str(body.get("contentType", "")).lower() == "html":
        parser = _Text()
        parser.feed(content)
        parser.close()
        content = "".join(parser.parts).replace("\xa0", " ")
    content = re.sub(r"[ \t]*\r?\n[ \t]*", "\n", content)
    return re.sub(r"\n{3,}", "\n\n", content).strip()


def _words(query: str) -> str:
    """The query as one quoted `$search` phrase: quotes, backslashes and control characters taken out."""
    text = " ".join("".join(c if c.isprintable() and c not in '"\\' else " " for c in query).split())
    if not text or len(text) > MAX_QUERY:
        raise invalid(f"`query` is 1 to {MAX_QUERY} characters of words")
    return f'"{text}"'


def _text(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    return value if isinstance(value, str) else None


def _sender_of(raw: dict[str, Any]) -> Person | None:
    return _person(raw.get("from")) or _person(raw.get("sender"))


class Mailbox:
    def __init__(self, graph: Graph, enabled: bool, clock: Callable[[], datetime] | None = None) -> None:
        self.graph = graph
        self.enabled = enabled
        self.clock = clock or (lambda: datetime.now(UTC))

    def _allowed(self) -> None:
        if not self.enabled:
            raise Failure(
                "forbidden",
                "reading the mailbox is off on this connector: an administrator turns `mailbox_reads` on",
            )

    async def list_messages(
        self,
        token: str,
        folder: Literal["inbox", "sent", "archive"] = "inbox",
        since: str | None = None,
        unread_only: bool = False,
        query: str | None = None,
        limit: int = 10,
    ) -> Messages:
        self._allowed()
        if folder not in FOLDERS:
            raise invalid(f"`folder` is one of {', '.join(FOLDERS)}")
        limit = _limit(limit)
        floor = parse_moment(since, "since") if since else EPOCH
        params = {"$select": _LIST_SELECT, "$top": str(PAGE)}
        if query is not None:
            # Graph takes no $filter nor $orderby beside $search: `since` and `unread_only` are applied here.
            params["$search"] = _words(query)
        else:
            unread = " and isRead eq false" if unread_only else ""
            params["$filter"] = f"receivedDateTime ge {iso(floor)}{unread}"
            params["$orderby"] = "receivedDateTime desc"
        found: list[tuple[datetime, Listed]] = []
        more = False
        async for page in self.graph.pages(
            token, f"/me/mailFolders/{FOLDERS[folder]}/messages", params, max_pages=MAX_PAGES
        ):
            for raw in page:
                message_id, received = _text(raw, "id"), graph_moment(raw.get("receivedDateTime"))
                if not message_id or received is None or received < floor:
                    continue
                if unread_only and raw.get("isRead") is True:
                    continue
                found.append(
                    (
                        received,
                        Listed(
                            id=message_id,
                            subject=_text(raw, "subject"),
                            date=iso(received),
                            sender=_sender_of(raw),
                            is_read=raw.get("isRead") is True,
                            importance=_text(raw, "importance"),
                            has_attachments=raw.get("hasAttachments") is True,
                            snippet=snippet(raw.get("bodyPreview")),
                        ),
                    )
                )
            if len(found) > limit:
                more = True
                break
        found.sort(key=lambda item: item[0], reverse=True)
        return Messages(
            as_of=iso(self.clock()),
            folder=folder,
            messages=[m for _, m in found[:limit]],
            truncated=more or len(found) > limit,
        )

    async def read_message(
        self, token: str, message_id: str, offset: int = 0, max_chars: int = DEFAULT_CHARS
    ) -> Message:
        self._allowed()
        if not _MESSAGE_ID.match(message_id):
            raise invalid("`message_id` is the id `list_messages` returned")
        if offset < 0:
            raise invalid("`offset` is zero or more")
        if not 500 <= max_chars <= MAX_CHARS:
            raise invalid(f"`max_chars` is between 500 and {MAX_CHARS}")
        path = f"/me/messages/{quote(message_id, safe='')}"
        raw = await self.graph.get(token, path, {"$select": _READ_SELECT}, TEXT_PREFERENCE)
        attachments: list[Attachment] = []
        if raw.get("hasAttachments") is True:
            # Never `contentBytes`: the names, types and sizes only.
            listed = await self.graph.get(token, f"{path}/attachments", {"$select": "name,contentType,size,isInline"})
            for item in _list(listed, "value")[:MAX_ATTACHMENTS]:
                if isinstance(item, dict):
                    size = item.get("size")
                    attachments.append(
                        Attachment(
                            name=_text(item, "name"),
                            content_type=_text(item, "contentType"),
                            size=size if isinstance(size, int) else None,
                            inline=item.get("isInline") is True,
                        )
                    )
        body = plain_text(raw.get("body"))
        end = offset + max_chars
        received = graph_moment(raw.get("receivedDateTime"))

        def people(key: str) -> list[Person]:
            return [p for p in (_person(r) for r in _list(raw, key)[:MAX_RECIPIENTS]) if p is not None]

        return Message(
            as_of=iso(self.clock()),
            id=message_id,
            subject=_text(raw, "subject"),
            date=iso(received) if received else None,
            sender=_sender_of(raw),
            to=people("toRecipients"),
            cc=people("ccRecipients"),
            is_read=raw.get("isRead") is True,
            body=body[offset:end],
            body_chars=len(body),
            next_offset=end if end < len(body) else None,
            attachments=attachments,
        )
